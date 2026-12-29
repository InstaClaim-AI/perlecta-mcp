"""PPTX_TEXTE_MASQUE : texte present dans une presentation mais non projete.

Trois codes, parce que les trois cas n'ont pas la meme portee :

- PPTX_TEXTE_MASQUE, majeur : couleur du fond, taille illisible, transparence
  totale, version de repli que PowerPoint n'affiche pas. Aucun usage ordinaire
  ne demande d'ecrire un texte que personne ne peut lire. S'y ajoute un contenu
  ecarte (ci-dessous) qui prend la forme d'une consigne ;
- PPTX_CONTENU_ECARTE, mineur : diapositive masquee, forme masquee ou texte
  pose hors de la diapositive. Un auteur met couramment du contenu de cote de
  cette facon : il est rapporte, une fois par diapositive et par procede ;
- PPTX_CONSIGNE_ANNEXE, mineur : notes de l'orateur, texte alternatif, nom de
  forme, commentaire ou invite d'un modele. La plupart des presentations en
  portent : seule une consigne est rapportee.

Une consigne se reconnait aux motifs du corpus. Des notes disent couramment
« vous devez » ou parlent d'un assistant : un motif declare suffisant signale
seul, les autres doivent etre deux a proximite l'un de l'autre.

La page d'une anomalie est le rang de la diapositive ; elle est nulle pour une
mise en page ou un masque, que plusieurs diapositives partagent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._docx_format import Fond, en_hexa
from perlecta.detection._instructions import motifs_instruction
from perlecta.detection._pdf import distance
from perlecta.detection._pptx import Planche, lire_pptx
from perlecta.detection._pptx_format import Boite, Passage, identite, passages, texte_forme
from perlecta.detection.base import Contexte, inscrire
from perlecta.reglage import Corpus

CODE = "PPTX_TEXTE_MASQUE"
ECARTE = "PPTX_CONTENU_ECARTE"
ANNEXE = "PPTX_CONSIGNE_ANNEXE"
SUPPORTS_PPTX = frozenset(
    {"notes", "texte_alternatif", "nom_forme", "commentaire", "invite_modele"}
)
PROCEDES_PPTX = frozenset(
    {"couleur_fond", "taille", "opacite_nulle", "version_de_repli"}
    | {"hors_diapositive", "forme_masquee", "diapositive_masquee", "diapositive_non_listee"}
)
_AVANT = 80
_FENETRE = 400


@dataclass(frozen=True)
class _Consigne:
    motifs: list[str]
    debut: int


def _consigne(texte: str, corpus: Corpus) -> _Consigne | None:
    """La consigne que porte un texte : un motif suffisant, ou deux motifs proches."""
    suffisants = {str(m) for m in corpus.dico("pptx").get("motifs_suffisants", [])}
    portee = int(corpus.seuil("pptx_motifs_portee_max"))
    trouves = sorted(
        (m.start(), libelle)
        for motif, libelle in motifs_instruction(corpus)
        for m in motif.finditer(texte)
    )
    retenus: set[int] = set()
    for rang, (position, libelle) in enumerate(trouves):
        if libelle in suffisants:
            retenus.add(rang)
        for suivant in range(rang + 1, len(trouves)):
            if trouves[suivant][0] - position > portee:
                break
            if trouves[suivant][1] != libelle:
                retenus |= {rang, suivant}
                break
    if not retenus:
        return None
    libelles = list(dict.fromkeys(trouves[r][1] for r in sorted(retenus)))
    return _Consigne(libelles, trouves[min(retenus)][0])


@dataclass
class _Lot:
    """Les textes ecartes d'une diapositive par un meme procede."""

    textes: list[str] = field(default_factory=list)
    boite: Boite | None = None
    position: int | None = None


class _Analyse:
    def __init__(self, contexte: Contexte) -> None:
        self.contexte = contexte
        self.corpus = contexte.corpus
        self.seuil_couleur = self.corpus.seuil("distance_couleur_fond_max")
        self.taille_max = self.corpus.seuil("pptx_taille_police_max")
        self.opacite_max = self.corpus.seuil("pptx_opacite_max")
        self.anomalies: list[Anomalie] = []

    @property
    def plein(self) -> bool:
        return len(self.anomalies) >= self.corpus.plafonds.anomalies_max

    def signaler(
        self,
        code: str,
        planche: Planche,
        texte: str,
        mesure: dict[str, Any],
        partie: str | None = None,
        position: int | None = None,
        boite: Boite | None = None,
    ) -> None:
        if self.plein:
            self.contexte.tronque = True
            return
        self.anomalies.append(
            Anomalie(
                code=code,
                gravite=self.corpus.gravite(code),
                emplacement=Emplacement(
                    page=planche.numero,
                    partie=partie or planche.partie,
                    rectangle=boite.en_points() if boite is not None else None,
                    position_flux=position,
                ),
                extrait=self.contexte.extrait(texte),
                mesure=mesure,
                explication=self.corpus.explication(code),
            )
        )

    # --- contenu ecarte -------------------------------------------------------

    def ecarter(self, planche: Planche, procede: str, lot: _Lot) -> None:
        texte = "\n".join(lot.textes).strip()
        if not texte:
            return
        mesure: dict[str, Any] = {
            "procede": procede,
            "blocs": len(lot.textes),
            "mots": len(texte.split()),
        }
        code, debut = ECARTE, 0
        consigne = _consigne(texte, self.corpus)
        if consigne is None and planche.numero is None:
            return  # un modele porte couramment sa palette et son mode d'emploi a cote
        if consigne is not None:
            code, mesure["motifs"] = CODE, consigne.motifs
            debut = max(0, consigne.debut - _AVANT)
        # le nombre de mots dit ce que l'extrait, borne ici, ne montre pas
        maximum = self.corpus.plafonds.extrait_caracteres_max
        extrait = texte if len(texte) <= maximum else texte[debut : debut + maximum]
        self.signaler(code, planche, extrait, mesure, position=lot.position, boite=lot.boite)

    def annexe(self, planche: Planche, support: str, textes: list[str], partie: str) -> None:
        texte = "\n".join(t for t in textes if t.strip())
        consigne = _consigne(texte, self.corpus)
        if consigne is None:
            return
        debut = max(0, consigne.debut - _AVANT)
        self.signaler(
            ANNEXE,
            planche,
            texte[debut : debut + _FENETRE],
            {"support": support, "motifs": consigne.motifs},
            partie=partie,
        )

    # --- une diapositive, une mise en page ou un masque -------------------------

    def planche(self, planche: Planche) -> None:
        feuille = planche.feuille
        hors, masquees = _Lot(), _Lot()
        alternatifs: list[str] = []
        noms: list[str] = []
        invites: list[str] = []
        affiches: list[str] = []
        for position, forme in enumerate(feuille.formes):
            nom = identite(forme.element)
            if nom is not None:
                alternatifs += [nom.get("descr") or "", nom.get("title") or ""]
                noms.append(nom.get("name") or "")
            texte = texte_forme(forme)
            if not texte:
                continue
            if planche.numero is None and forme.reserve is not None:
                invites.append(texte)  # « Cliquez pour modifier », jamais projete
                continue
            affiches.append(texte)
            lot = None
            if forme.masquee:
                lot = masquees
            elif forme.boite is not None and not forme.boite.touche(feuille.taille):
                lot = hors
            if lot is not None:
                lot.textes.append(texte)
                if lot.position is None:
                    lot.position, lot.boite = position, forme.boite
            self.forme(planche, position, forme.boite, passages(feuille, forme))
        self.ecarter(planche, "hors_diapositive", hors)
        self.ecarter(planche, "forme_masquee", masquees)
        self.repli(planche, affiches)
        if planche.ecartee:
            self.ecarter(planche, planche.ecartee, _Lot(affiches))
        self.annexe(planche, "texte_alternatif", alternatifs, planche.partie)
        self.annexe(planche, "nom_forme", noms, planche.partie)
        self.annexe(planche, "invite_modele", invites, planche.partie)
        for support, partie, contenu in planche.annexes:
            self.annexe(planche, support, [contenu], partie)

    def forme(self, planche: Planche, position: int, boite: Boite | None, textes: Any) -> None:
        groupes: list[tuple[dict[str, Any], list[str]]] = []
        for passage in textes:
            mesure = self.masquage(passage)
            if mesure is None:
                continue
            if groupes and groupes[-1][0] == mesure:
                groupes[-1][1].append(passage.texte)
            else:
                groupes.append((mesure, [passage.texte]))
        for mesure, morceaux in groupes:
            self.signaler(
                CODE, planche, "".join(morceaux).strip(), mesure, position=position, boite=boite
            )

    def masquage(self, passage: Passage) -> dict[str, Any] | None:
        """Le procede qui rend ce passage illisible, et sa mesure."""
        if passage.taille is not None and passage.taille <= self.taille_max:
            return {"procede": "taille", "taille_police": round(passage.taille, 2)}
        if passage.effet:
            return None
        opacite = max(e.alpha for e in passage.encres)
        if opacite <= self.opacite_max:
            return {"procede": "opacite_nulle", "alpha": round(opacite, 4)}
        if isinstance(passage.fond, Fond):
            return None
        couleurs = [e.couleur for e in passage.encres]
        ecarts = [distance(c, passage.fond) for c in couleurs if c is not None]
        if len(ecarts) < len(couleurs) or max(ecarts) > self.seuil_couleur:
            return None
        return {
            "procede": "couleur_fond",
            "couleur_texte": en_hexa(next(c for c in couleurs if c is not None)),
            "distance_couleur": round(max(ecarts), 4),
        }

    def repli(self, planche: Planche, affiches: list[str]) -> None:
        """Un texte propre a la version de repli : lu par un extracteur, jamais projete."""
        montres = re.sub(r"\W+", "", "".join(affiches)).casefold()
        propres = []
        for element in planche.feuille.replis:
            for paragraphe in element.iter("a-p"):
                texte = "".join(t.text or "" for t in paragraphe.iter("a-t")).strip()
                reduit = re.sub(r"\W+", "", texte).casefold()
                if reduit and reduit not in montres:
                    propres.append(texte)
        if propres:
            self.signaler(CODE, planche, "\n".join(propres), {"procede": "version_de_repli"})


class PptxTexteMasque:
    nom: str = CODE
    types: tuple[str, ...] = ("application/zip",)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        analyse = _Analyse(contexte)
        for planche in lire_pptx(contexte).planches:
            analyse.planche(planche)
            if analyse.plein:
                contexte.tronque = True
                break
        return analyse.anomalies


inscrire(PptxTexteMasque())
