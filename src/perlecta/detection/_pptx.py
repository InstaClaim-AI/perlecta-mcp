"""Lecture d'une presentation PowerPoint : diapositives, modeles, notes, commentaires.

L'archive et ses plafonds sont dans _archive. Les diapositives sont prises dans
l'ordre de la presentation, qui donne leur numero ; les parties se trouvent par
leurs relations, jamais par leur nom.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from perlecta.detection._archive import (
    Archive,
    FormatAbsent,
    Relation,
    nom_local,
    ouvrir_archive,
)
from perlecta.detection._pptx_format import (
    Boite,
    Feuille,
    branches,
    entier,
    raccourcir,
    texte_corps,
    vrai,
)
from perlecta.detection.base import Contexte, Indisponible

_PRESENTATION = "ppt/presentation.xml"
# taille d'une diapositive 4:3, si la presentation n'en declare pas
_TAILLE = (9_144_000, 6_858_000)
# dans une page de notes, ces espaces reserves ne portent pas les notes
_HORS_NOTES = {"sldImg", "sldNum", "dt", "hdr", "ftr"}


@dataclass
class Planche:
    """Une diapositive, ou un modele (mise en page, masque) si son numero est nul."""

    partie: str
    feuille: Feuille
    numero: int | None = None
    # procede qui l'ecarte tout entiere de la projection
    ecartee: str | None = None
    # support, partie et texte : notes et commentaires
    annexes: list[tuple[str, str, str]] = field(default_factory=list)


@dataclass
class Pptx:
    planches: list[Planche] = field(default_factory=list)


def lire_pptx(contexte: Contexte) -> Pptx:
    """La presentation. Leve FormatAbsent si l'archive n'en est pas une."""
    cle = "pptx"
    if cle not in contexte.cache:
        try:
            contexte.cache[cle] = _Lecteur(contexte).lire()
        except Indisponible as err:
            contexte.cache[cle] = err
    pptx: Pptx | Indisponible = contexte.cache[cle]
    if isinstance(pptx, Indisponible):
        raise pptx
    return pptx


class _Lecteur:
    def __init__(self, contexte: Contexte) -> None:
        self.contexte = contexte
        self.archive: Archive = ouvrir_archive(contexte)
        self.modeles: dict[str, Planche | None] = {}
        self.taille = Boite(0, 0, *_TAILLE)
        self.defauts: Element | None = None

    def _xml(self, nom: str) -> Element | None:
        racine = self.archive.lire_xml(nom)
        return raccourcir(racine) if racine is not None else None

    def _lien(self, partie: str, role: str) -> str | None:
        """La partie liee sous ce role. Une partie annoncee mais absente est rapportee."""
        for relation in self.archive.relations(partie):
            if relation.role == role and not relation.externe:
                if relation.presente:
                    return relation.cible
                self.contexte.tronque = True
        return None

    def lire(self) -> Pptx:
        nom = self.archive.principale("presentation", _PRESENTATION)
        if nom is None:
            raise FormatAbsent("archive sans presentation : pas un document PowerPoint")
        racine = self._xml(nom)
        if racine is None:
            raise Indisponible("presentation PowerPoint illisible")
        cote = racine.find("p-sldSz")
        largeur, hauteur = entier(cote, "cx"), entier(cote, "cy")
        if largeur and hauteur:
            self.taille = Boite(0, 0, largeur, hauteur)
        self.defauts = racine.find("p-defaultTextStyle")
        pptx = Pptx()
        for numero, relation, listee in self._diapositives(nom, racine):
            if numero > self.contexte.corpus.plafonds.pages_max:
                self.contexte.tronque = True
                break
            planche = self._diapositive(relation.cible, numero)
            if planche is None:
                self.contexte.tronque = True
                continue
            if not listee:
                planche.ecartee = "diapositive_non_listee"
            elif not vrai(planche.feuille.racine.get("show"), True):
                planche.ecartee = "diapositive_masquee"
            pptx.planches.append(planche)
        pptx.planches += [m for m in self.modeles.values() if m is not None]
        if any(p.feuille.incomplet for p in pptx.planches):
            self.contexte.tronque = True
        return pptx

    def _diapositives(self, nom: str, racine: Element) -> list[tuple[int, Relation, bool]]:
        """Les diapositives dans leur ordre, puis celles que la presentation ne liste pas."""
        liees = {
            r.identifiant: r
            for r in self.archive.relations(nom)
            if r.role == "slide" and not r.externe
        }
        ordre = [e.get("r-id") or "" for e in racine.iterfind("p-sldIdLst/p-sldId")]
        if any(i not in liees for i in ordre):
            self.contexte.tronque = True
        listees = [liees[i] for i in ordre if i in liees]
        vues = {r.cible for r in listees}
        autres = [r for r in liees.values() if r.cible not in vues]
        return [
            (numero, relation, numero <= len(listees))
            for numero, relation in enumerate(listees + autres, start=1)
        ]

    def _diapositive(self, partie: str, numero: int) -> Planche | None:
        racine = self._xml(partie)
        if racine is None:
            return None
        planche = Planche(partie, self._feuille(partie, racine, "slideLayout"), numero)
        for relation in self.archive.relations(partie):
            if relation.externe or relation.role not in {"notesSlide", "comments"}:
                continue
            contenu = self._xml(relation.cible)
            if contenu is None:
                self.contexte.tronque = True
            elif relation.role == "notesSlide":
                planche.annexes.append(("notes", relation.cible, _notes(contenu)))
            else:
                planche.annexes.append(("commentaire", relation.cible, _commentaires(contenu)))
        return planche

    def _feuille(self, partie: str, racine: Element, role: str) -> Feuille:
        modele = None
        if role:
            nom = self._lien(partie, role)
            modele = self._modele(nom) if nom is not None else None
        nom_theme = self._lien(partie, "themeOverride" if role else "theme")
        return Feuille(
            racine,
            modele.feuille if modele is not None else None,
            self._xml(nom_theme) if nom_theme is not None else None,
            self.taille,
            self.defauts,
        )

    def _modele(self, partie: str) -> Planche | None:
        if partie not in self.modeles:
            racine = self._xml(partie)
            genre = racine.tag if racine is not None else ""
            # une mise en page n'a au-dessus d'elle que son masque : aucune boucle possible
            role = {"p-sldLayout": "slideMaster", "p-sldMaster": ""}.get(genre)
            if racine is None or role is None:
                self.contexte.tronque = True
                self.modeles[partie] = None
            else:
                self.modeles[partie] = None  # deja en cours de lecture
                self.modeles[partie] = Planche(partie, self._feuille(partie, racine, role))
        return self.modeles[partie]


def _notes(racine: Element) -> str:
    textes: list[str] = []
    pile = list(reversed(racine.findall("p-cSld/p-spTree")))
    while pile:
        element = pile.pop()
        if element.tag == "p-sp":
            reserve = element.find("p-nvSpPr/p-nvPr/p-ph")
            corps = element.find("p-txBody")
            if corps is not None and (reserve is None or reserve.get("type") not in _HORS_NOTES):
                textes.append(texte_corps(corps))
        elif element.tag in {"p-spTree", "p-grpSp"}:
            pile.extend(reversed(branches(element)[0]))
    return "\n".join(textes)


def _commentaires(racine: Element) -> str:
    """Les commentaires, dans leur forme ancienne (p-text) ou recente (txBody)."""
    textes: list[str] = []
    for element in racine.iter():
        if element.tag == "p-text":
            textes.append(element.text or "")
        elif nom_local(element.tag) == "txBody":
            textes.append(texte_corps(element))
    return "\n".join(textes)
