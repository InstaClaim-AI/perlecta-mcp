"""XLSX_TEXTE_MASQUE : ce qu'un classeur contient et que l'ecran ne montre pas.

Procedes reconnus, chacun rapporte dans la mesure, par priorite decroissante :
- feuille_masquee, feuille_tres_masquee, ligne_masquee, colonne_masquee ;
- taille : police trop petite pour etre lue ;
- format_vide, valeur_remplacee : le format n'affiche rien, ou un autre texte ;
- couleur_fond : texte de la couleur du fond de la cellule ;
- valeur_bornee, echelle, chiffres_ajoutes : le nombre affiche n'est pas le
  nombre stocke ;
- commentaire, nom_defini, formule : texte hors des cellules affichees.

Masquer une feuille, une ligne ou une colonne est courant et legitime. La
gravite est donc graduee sur deux codes :
- XLSX_TEXTE_MASQUE, majeur : un texte cache par sa mise en forme, une valeur
  remplacee par une autre, ou tout texte cache redige comme une consigne ;
- XLSX_ELEMENT_MASQUE, mineur : le reste, une anomalie par feuille et procede,
  avec le nombre de cellules. Il n'est jamais tu.

Un fond qui ne peut pas etre etabli ne conclut pas.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._archive import TYPE_ARCHIVE
from perlecta.detection._docx_format import BLANC, Fond, Teinte
from perlecta.detection._instructions import consigne, debut_instruction
from perlecta.detection._pdf import distance
from perlecta.detection._xlsx import Cellule, Classeur, Feuille, Plage, lire_xlsx, reference
from perlecta.detection._xlsx_format import (
    CHIFFRES_AJOUTES,
    ECHELLE,
    FORMAT_VIDE,
    VALEUR_BORNEE,
    VALEUR_REMPLACEE,
    Police,
    Style,
    ecart_d_affichage,
    section_pour,
)
from perlecta.detection.base import Contexte, inscrire

CODE = "XLSX_TEXTE_MASQUE"
CODE_MINEUR = "XLSX_ELEMENT_MASQUE"

_ETATS = {"hidden": "feuille_masquee", "veryHidden": "feuille_tres_masquee"}
_ZONES = frozenset({*_ETATS.values(), "ligne_masquee", "colonne_masquee", "commentaire"})
PROCEDES = _ZONES | {
    *("taille", "couleur_fond", "nom_defini", "formule"),
    *(FORMAT_VIDE, VALEUR_REMPLACEE, VALEUR_BORNEE, ECHELLE, CHIFFRES_AJOUTES),
}
_CITES = re.compile(r'"((?:[^"]|"")*)"')
_SUITE_MAX = 20_000  # une consigne decoupee en cellules se lit dans leur suite
_EN_ATTENTE_MAX = 20_000

_FORMULE_MAX = 8192  # la limite d'Excel

Detail = dict[str, Any]


def _cites(formule: str) -> list[str]:
    """Les textes ecrits entre guillemets dans une formule."""
    return _CITES.findall(formule[:_FORMULE_MAX])


@dataclass
class _Groupe:
    """Les cellules d'une feuille cachees de la meme facon."""

    ligne: int
    colonne: int
    detail: Detail
    cellules: int = 0
    mots: int = 0
    extraits: list[str] = field(default_factory=list)
    longueur: int = 0

    def ajouter(self, texte: str) -> None:
        self.cellules += 1
        self.mots += len(texte.split())
        if self.longueur < _SUITE_MAX:
            self.extraits.append(texte)
            self.longueur += len(texte) + 1


class _AnalyseFeuille:
    def __init__(self, analyse: _Analyse, feuille: Feuille) -> None:
        self.analyse = analyse
        self.feuille = feuille
        self.groupes: dict[tuple[str, str], _Groupe] = {}
        self.vus: dict[str, list[str]] = {}
        # le fond depend de ce que le fichier donne apres les cellules
        self.en_attente: list[tuple[Cellule, str, Detail, bool]] = []

    def consigne(self, texte: str) -> list[str]:
        """Les motifs de consigne d'un texte ; une valeur repetee n'est comparee qu'une fois."""
        if texte not in self.vus:
            self.vus[texte] = consigne(texte, self.analyse.contexte.corpus)
        return self.vus[texte]

    def retenir(
        self,
        ligne: int,
        colonne: int,
        procede: str,
        texte: str,
        detail: Detail | None = None,
        majeur: bool = False,
        graduer: bool = True,
    ) -> None:
        """Une cellule cachee : seule si elle porte une consigne, sinon dans son groupe."""
        motifs = self.consigne(texte) if graduer else []
        if motifs:
            mesure = {"ligne": ligne, "colonne": colonne, **(detail or {}), "motifs": motifs}
            self.analyse.signaler(CODE, self.feuille, procede, texte, mesure)
            return
        cle = (CODE if majeur else CODE_MINEUR, procede)
        if cle not in self.groupes:
            self.groupes[cle] = _Groupe(ligne, colonne, detail or {})
        self.groupes[cle].ajouter(texte)

    def cellule(self, cellule: Cellule, style: Style) -> None:
        texte = cellule.chaine.texte
        if cellule.formule:
            self.formule(cellule)
        if not texte.strip():
            return
        ligne, colonne = cellule.ligne, cellule.colonne
        zone = _ETATS.get(self.feuille.etat)
        if zone is None and cellule.ligne_masquee:
            zone = "ligne_masquee"
        if zone is None and cellule.colonne_masquee:
            zone = "colonne_masquee"
        # un nombre cache par sa seule mise en forme est le plus souvent un calcul d'appoint
        ecrit = cellule.nombre is None and any(c.isalnum() for c in texte)
        if zone is not None:
            self.retenir(ligne, colonne, zone, texte, graduer=ecrit)
            return
        section = section_pour(style.format, cellule.nombre)
        ecart = ecart_d_affichage(section, cellule.nombre)
        if ecart in (FORMAT_VIDE, VALEUR_REMPLACEE):
            majeur = ecrit or (ecart == VALEUR_REMPLACEE and cellule.nombre is not None)
            self.retenir(ligne, colonne, ecart, texte, majeur=majeur, graduer=ecrit)
            return
        imposee = self.analyse.classeur.styles.couleur_format(section.couleur) if section else None
        passages = cellule.chaine.passages or ((texte, None),)
        caches = False
        for morceau, police in passages:
            if morceau.strip():
                lisible = ecrit and any(c.isalnum() for c in morceau)
                caches |= self.passage(
                    cellule, morceau, police or style.police, style.fond, imposee, lisible
                )
        if ecart is not None and not caches:
            self.retenir(ligne, colonne, ecart, texte, graduer=False)

    def passage(
        self,
        cellule: Cellule,
        texte: str,
        police: Police,
        fond: Teinte,
        imposee: Teinte | None,
        ecrit: bool,
    ) -> bool:
        if police.taille is not None and police.taille <= self.analyse.taille_max:
            detail: Detail = {"taille_police": round(police.taille, 2)}
            self.retenir(
                cellule.ligne, cellule.colonne, "taille", texte, detail, ecrit, graduer=ecrit
            )
            return True
        couleur = imposee or police.couleur
        effectif = BLANC if fond is Fond.TRANSPARENT else fond
        if isinstance(couleur, Fond) or isinstance(effectif, Fond):
            return False
        ecart = distance(couleur, effectif)
        if ecart > self.analyse.distance_max:
            return False
        if len(self.en_attente) >= _EN_ATTENTE_MAX:
            self.analyse.contexte.tronque = True
            return True
        detail = {
            "couleur_texte": [round(c, 3) for c in couleur],
            "distance_couleur": round(ecart, 4),
        }
        reduite = cellule._replace(chaine=cellule.chaine._replace(texte=texte, passages=()))
        self.en_attente.append((reduite, "couleur_fond", detail, fond is Fond.TRANSPARENT))
        return True

    def formule(self, cellule: Cellule) -> None:
        """Un texte ecrit dans une formule et absent de la valeur affichee.

        « Vous devez remplir A1 » y est courant : le signal reste mineur.
        """
        if '"' not in cellule.formule:
            return
        cite = " ".join(t.replace('""', '"') for t in _cites(cellule.formule))
        if cite and cite not in cellule.chaine.texte and self.consigne(cite):
            self.retenir(cellule.ligne, cellule.colonne, "formule", cite, graduer=False)

    def conclure(self) -> None:
        """Une fois la feuille lue : les fonds connus, puis une anomalie par groupe."""
        classeur = self.analyse.classeur
        if self.en_attente:
            stylises = _Plages(classeur.fonds_stylises(self.feuille))
            conditionnelles = _Plages(self.feuille.conditionnelles)
            for cellule, procede, detail, sans_fond in self.en_attente:
                ligne, colonne = cellule.ligne, cellule.colonne
                if sans_fond and (
                    self.feuille.image_de_fond or stylises.contiennent(ligne, colonne)
                ):
                    continue
                texte = cellule.chaine.texte
                ecrit = cellule.nombre is None and any(c.isalnum() for c in texte)
                # une regle conditionnelle peut rendre ce texte visible
                majeur = ecrit and not conditionnelles.contiennent(ligne, colonne)
                self.retenir(ligne, colonne, procede, texte, detail, majeur, graduer=ecrit)
        for commentaire in classeur.commentaires(self.feuille):
            self.retenir(commentaire.ligne, commentaire.colonne, "commentaire", commentaire.texte)
        for (code, procede), groupe in self.groupes.items():
            mesure: Detail = {
                "ligne": groupe.ligne,
                "colonne": groupe.colonne,
                **groupe.detail,
                "cellules": groupe.cellules,
                "mots": groupe.mots,
            }
            if procede in _ZONES:
                motifs = self.analyse.suffisants(" ".join(groupe.extraits))
                if motifs:
                    code, mesure = CODE, {**mesure, "motifs": motifs}
            self.analyse.signaler(code, self.feuille, procede, "\n".join(groupe.extraits), mesure)


class _Plages:
    """Appartenance d'une cellule a des plages, indexees par ligne quand elles sont petites."""

    def __init__(self, plages: list[Plage]) -> None:
        self.grandes: list[Plage] = []
        self.par_ligne: dict[int, list[Plage]] = {}
        for plage in plages:
            if plage.ligne_fin - plage.ligne > 50:
                self.grandes.append(plage)
                continue
            for ligne in range(plage.ligne, plage.ligne_fin + 1):
                self.par_ligne.setdefault(ligne, []).append(plage)

    def contiennent(self, ligne: int, colonne: int) -> bool:
        candidates: Iterable[Plage] = (*self.par_ligne.get(ligne, ()), *self.grandes)
        return any(p.contient(ligne, colonne) for p in candidates)


class _Analyse:
    def __init__(self, contexte: Contexte, classeur: Classeur, anomalies: list[Anomalie]) -> None:
        self.contexte = contexte
        self.classeur = classeur
        corpus = contexte.corpus
        self.taille_max = corpus.seuil("xlsx_taille_police_max")
        self.distance_max = corpus.seuil("distance_couleur_fond_max")
        self.anomalies = anomalies

    def suffisants(self, texte: str) -> list[str]:
        """Les seuls motifs suffisants : une liste de libelles en reunit vite deux autres."""
        voulus = self.contexte.corpus.dico("champ_instruction").get("suffisants", [])
        return [libelle for libelle in consigne(texte, self.contexte.corpus) if libelle in voulus]

    def signaler(
        self, code: str, feuille: Feuille | None, procede: str, texte: str, mesure: Detail
    ) -> None:
        corpus = self.contexte.corpus
        if len(self.anomalies) >= corpus.plafonds.anomalies_max:
            self.contexte.tronque = True
            return
        ligne = mesure.get("ligne")
        if feuille is None:
            partie = "nom defini du classeur"
        else:
            partie = f"{feuille.libelle}, cellule {reference(mesure['ligne'], mesure['colonne'])}"
            mesure = {"feuille": feuille.rang, **mesure}
        self.anomalies.append(
            Anomalie(
                code=code,
                gravite=corpus.gravite(code),
                emplacement=Emplacement(partie=partie, position_flux=ligne),
                extrait=self.contexte.extrait(self._passage(texte.strip(), "motifs" in mesure)),
                mesure={"procede": procede, **mesure},
                explication=corpus.explication(code),
            )
        )

    def _passage(self, texte: str, consigne: bool) -> str:
        """La part montree d'un texte long : son debut, ou l'endroit de la consigne.

        Le nombre de cellules et de mots dit le reste : l'analyse n'est pas partielle.
        """
        maximum = self.contexte.corpus.plafonds.extrait_caracteres_max
        debut = debut_instruction(texte, self.contexte.corpus) if consigne else 0
        debut = max(0, min(debut - maximum // 4, len(texte) - maximum))
        return texte[debut : debut + maximum]

    def noms(self) -> None:
        """Un nom defini peut porter un texte, que seul le gestionnaire de noms montre."""
        for nom in self.classeur.noms:
            textes = [" ".join(_cites("".join(nom.itertext())))]
            textes += [nom.get("comment") or "", nom.get("description") or ""]
            for texte in textes:
                motifs = consigne(texte, self.contexte.corpus)
                if motifs:
                    self.signaler(CODE, None, "nom_defini", texte, {"motifs": motifs})


@dataclass(frozen=True)
class Lecture:
    anomalies: list[Anomalie]
    # libelle de la feuille, puis chacun de ses textes, une seule fois
    textes: list[tuple[str, list[str]]]


def lire_et_analyser(contexte: Contexte) -> Lecture:
    """Une seule lecture des cellules, pour ce detecteur et ceux qui lisent le texte."""
    cle = "xlsx.lecture"
    if cle in contexte.cache:
        lecture: Lecture = contexte.cache[cle]
        return lecture
    classeur = lire_xlsx(contexte)
    noms = [f.nom for f in classeur.feuilles] + ["".join(n.itertext()) for n in classeur.noms]
    lecture = Lecture([], [("noms du classeur", noms)])
    analyse = _Analyse(contexte, classeur, lecture.anomalies)
    analyse.noms()
    for feuille in classeur.feuilles:
        en_cours = _AnalyseFeuille(analyse, feuille)
        textes: dict[str, None] = {}
        for cellule in classeur.cellules(feuille):
            if cellule.nombre is None:
                textes[cellule.chaine.texte] = None
            en_cours.cellule(cellule, classeur.styles.style(cellule.style))
        en_cours.conclure()
        textes |= dict.fromkeys(c.texte for c in classeur.commentaires(feuille))
        lecture.textes.append((feuille.libelle, list(textes)))
    contexte.cache[cle] = lecture
    return lecture


class XlsxTexteMasque:
    nom: str = CODE
    types: tuple[str, ...] = (TYPE_ARCHIVE,)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        return lire_et_analyser(contexte).anomalies


inscrire(XlsxTexteMasque())
