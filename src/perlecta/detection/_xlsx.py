"""Lecture d'un classeur Excel : ses feuilles, cellule par cellule.

L'archive et ses plafonds sont dans _archive. Une feuille est lue au fil de
l'eau, sans la garder en memoire, et le nombre de cellules lues est plafonne au
corpus. Rien n'est calcule : une formule est un texte, sa valeur est celle que
le fichier a enregistree. Les liaisons externes et les macros ne sont pas lues.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import NamedTuple
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from perlecta.detection._archive import (
    Archive,
    FormatAbsent,
    Relation,
    nom_local,
    ouvrir_archive,
    porte_dtd,
)
from perlecta.detection._xlsx_format import (
    Police,
    Styles,
    enfant,
    enfants,
    entier,
    reel,
    vrai,
)
from perlecta.detection.base import Contexte, Indisponible

_REFERENCE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$")
_FEUILLES_MAX = 1000
_PLAGES_MAX = 10_000
_COLONNES = 16_384


class Chaine(NamedTuple):
    """Un texte de cellule. `passages` n'existe que si des passages ont leur police."""

    texte: str
    passages: tuple[tuple[str, Police | None], ...] = ()


class Cellule(NamedTuple):
    ligne: int
    colonne: int
    style: int
    chaine: Chaine
    nombre: float | None  # None pour un texte
    formule: str
    ligne_masquee: bool
    colonne_masquee: bool

    @property
    def reference(self) -> str:
        return reference(self.ligne, self.colonne)


class Plage(NamedTuple):
    ligne: int
    colonne: int
    ligne_fin: int
    colonne_fin: int

    def contient(self, ligne: int, colonne: int) -> bool:
        return self.ligne <= ligne <= self.ligne_fin and self.colonne <= colonne <= self.colonne_fin


class Commentaire(NamedTuple):
    ligne: int
    colonne: int
    texte: str


def reference(ligne: int, colonne: int) -> str:
    lettres = ""
    while colonne > 0:
        colonne, reste = divmod(colonne - 1, 26)
        lettres = chr(65 + reste) + lettres
    return f"{lettres}{ligne}"


def _position(ref: str | None) -> tuple[int, int] | None:
    trouve = _REFERENCE.match(ref or "")
    if trouve is None:
        return None
    colonne = 0
    for lettre in trouve.group(1).upper():
        colonne = colonne * 26 + ord(lettre) - 64
    return int(trouve.group(2)), colonne


def _plage(ref: str) -> Plage | None:
    debut, _, fin = ref.partition(":")
    haut, bas = _position(debut), _position(fin or debut)
    return Plage(*haut, *bas) if haut and bas else None


def plages(refs: str | None) -> list[Plage]:
    return [p for ref in (refs or "").split()[:_PLAGES_MAX] if (p := _plage(ref)) is not None]


@dataclass
class Feuille:
    rang: int
    nom: str
    etat: str  # visible, hidden ou veryHidden
    partie: str
    # Ce qui suit les cellules dans le fichier : connu une fois la feuille lue.
    conditionnelles: list[Plage] = field(default_factory=list)
    image_de_fond: bool = False

    @property
    def libelle(self) -> str:
        return f"feuille {self.rang} « {self.nom} »"


class Classeur:
    def __init__(self, archive: Archive, partie: str) -> None:
        self.archive = archive
        self.contexte = archive.contexte
        racine = archive.lire_xml(partie)
        if racine is None:
            raise Indisponible("classeur illisible")
        relations = archive.relations(partie)
        self.styles = Styles(
            self._liee(relations, "styles", "xl/styles.xml"),
            self._liee(relations, "theme", "xl/theme/theme1.xml"),
        )
        self.noms = enfants(enfant(racine, "definedNames"), "definedName")
        self.feuilles = self._feuilles(racine, relations)
        if not self.feuilles:
            raise Indisponible("classeur sans feuille lisible")
        self.chaines = self._chaines(relations)
        self._reste = max(1, int(self.contexte.corpus.seuil("xlsx_cellules_max")))
        self._commentaires: dict[str, list[Commentaire]] = {}
        self._hauteur_max = self.contexte.corpus.seuil("xlsx_hauteur_ligne_max")

    def _liee(self, relations: list[Relation], role: str, defaut: str) -> Element | None:
        for relation in relations:
            if relation.role == role and not relation.externe:
                if not relation.presente:
                    # une mise en forme annoncee mais introuvable : lecture incomplete
                    self.contexte.tronque = True
                    return None
                return self.archive.lire_xml(relation.cible)
        return None if relations else self.archive.lire_xml(defaut)

    def _feuilles(self, racine: Element, relations: list[Relation]) -> list[Feuille]:
        cibles = {r.identifiant: r for r in relations if not r.externe}
        feuilles: list[Feuille] = []
        declarees = enfants(enfant(racine, "sheets"), "sheet")
        if len(declarees) > _FEUILLES_MAX:
            self.contexte.tronque = True
        for rang, element in enumerate(declarees[:_FEUILLES_MAX], start=1):
            identifiant = next(
                (v for cle, v in element.attrib.items() if cle.endswith("}id")), None
            )
            relation = cibles.get(identifiant or "")
            if relation is None or not relation.presente:
                self.contexte.tronque = True
                continue
            etat = element.get("state") or "visible"
            feuilles.append(Feuille(rang, element.get("name") or "", etat, relation.cible))
        return feuilles

    def _elements(self, partie: str) -> Iterator[Element]:
        """Les elements d'une partie, a leur fermeture ; l'appelant libere les siens."""
        octets = self.archive.lire(partie)
        if octets is None:
            return
        if porte_dtd(octets):
            self.contexte.tronque = True
            return
        try:
            for _, element in ElementTree.iterparse(io.BytesIO(octets), events=("end",)):
                yield element
        except (ElementTree.ParseError, ValueError, LookupError):
            # ce qui precede l'erreur a ete lu : Excel sait aussi reparer un fichier
            self.contexte.tronque = True

    def _chaines(self, relations: list[Relation]) -> list[Chaine]:
        partie = next(
            (r.cible for r in relations if r.role == "sharedStrings" and not r.externe), None
        )
        if partie is None:
            return []
        if self.archive.reel(partie) is None:
            self.contexte.tronque = True
            return []
        chaines: list[Chaine] = []
        for element in self._elements(partie):
            if nom_local(element.tag) == "si":
                chaines.append(self._chaine(element))
                element.clear()
        return chaines

    def _chaine(self, element: Element | None) -> Chaine:
        """Le texte montre d'une chaine ; les indications phonetiques (rPh) n'en sont pas."""
        directs: list[str] = []
        passages: list[tuple[str, Police | None]] = []
        for morceau in element if element is not None else ():
            genre = nom_local(morceau.tag)
            if genre == "t":
                passages.append((morceau.text or "", None))
                directs.append(morceau.text or "")
            elif genre == "r":
                texte = "".join(t.text or "" for t in enfants(morceau, "t"))
                mise = enfant(morceau, "rPr")
                police = self.styles.couleurs.police(mise) if mise is not None else None
                passages.append((texte, police))
                directs.append(texte)
        riche = any(police is not None for _, police in passages)
        return Chaine("".join(directs), tuple(passages) if riche else ())

    def cellules(self, feuille: Feuille) -> Iterator[Cellule]:
        """Les cellules non vides d'une feuille, une a une."""
        masquees = bytearray(_COLONNES + 1)
        lignes_masquees = False
        feuille.conditionnelles = []
        ligne = 0
        for element in self._elements(feuille.partie):
            genre = nom_local(element.tag)
            if genre == "row":
                ligne = entier(element.get("r"), ligne + 1)
                hauteur = reel(element.get("ht"))
                masquee = (
                    vrai(element.get("hidden"))
                    or (hauteur is not None and hauteur <= self._hauteur_max)
                    or (lignes_masquees and hauteur is None)
                )
                colonne = 0
                for c in element:
                    if nom_local(c.tag) != "c":
                        continue
                    position = _position(c.get("r"))
                    colonne = position[1] if position else colonne + 1
                    if self._reste <= 0:
                        self.contexte.tronque = True
                        return
                    self._reste -= 1
                    lue = self._cellule(c)
                    if lue is None:
                        continue
                    chaine, nombre, formule = lue
                    yield Cellule(
                        ligne,
                        colonne,
                        entier(c.get("s")),
                        chaine,
                        nombre,
                        formule,
                        masquee,
                        colonne <= _COLONNES and bool(masquees[colonne]),
                    )
                element.clear()
            elif genre == "col":
                largeur = reel(element.get("width"))
                if vrai(element.get("hidden")) or largeur == 0:
                    debut = entier(element.get("min"), 1)
                    fin = min(entier(element.get("max"), debut), _COLONNES)
                    masquees[debut : fin + 1] = b"\x01" * max(0, fin + 1 - debut)
            elif genre == "sheetFormatPr":
                lignes_masquees = vrai(element.get("zeroHeight"))
            elif genre == "conditionalFormatting":
                if any(self._recolore(regle) for regle in enfants(element, "cfRule")):
                    # les regles etendues (x14) portent leur plage dans un element
                    etendue = enfant(element, "sqref")
                    refs = etendue.text if etendue is not None else element.get("sqref")
                    feuille.conditionnelles += plages(refs)
            elif genre == "picture":
                feuille.image_de_fond = True

    def _recolore(self, regle: Element) -> bool:
        if regle.get("type") in {"colorScale", "dataBar"} or enfant(regle, "dxf") is not None:
            return True
        return entier(regle.get("dxfId"), -1) in self.styles.colorantes

    def _cellule(self, c: Element) -> tuple[Chaine, float | None, str] | None:
        genre = c.get("t") or "n"
        valeur, formule = "", ""
        chaine: Chaine | None = None
        for morceau in c:
            nom = nom_local(morceau.tag)
            if nom == "v":
                valeur = morceau.text or ""
            elif nom == "f":
                formule = morceau.text or ""
            elif nom == "is" and genre == "inlineStr":
                chaine = self._chaine(morceau)
        nombre: float | None = None
        if chaine is None:
            if genre == "s":
                rang = entier(valeur.strip(), len(self.chaines))
                if rang < len(self.chaines):
                    chaine = self.chaines[rang]
            elif valeur:
                chaine = Chaine(valeur)
                if genre != "str":
                    # une erreur (#N/A) ou un booleen n'est pas un texte ecrit
                    nombre = reel(valeur) if genre != "e" else 0.0
        if chaine is None or not chaine.texte.strip():
            return (Chaine(""), 0.0, formule) if formule else None
        return chaine, nombre, formule

    def commentaires(self, feuille: Feuille) -> list[Commentaire]:
        """Les commentaires et les fils de discussion d'une feuille, lus une fois."""
        if feuille.partie not in self._commentaires:
            self._commentaires[feuille.partie] = self._lire_commentaires(feuille)
        return self._commentaires[feuille.partie]

    def _lire_commentaires(self, feuille: Feuille) -> list[Commentaire]:
        resultat: list[Commentaire] = []
        for relation in self.archive.relations(feuille.partie):
            if relation.role not in {"comments", "threadedComment"} or relation.externe:
                continue
            racine = self.archive.lire_xml(relation.cible)
            for element in racine.iter() if racine is not None else ():
                if nom_local(element.tag) not in {"comment", "threadedComment"}:
                    continue
                contenu = enfant(element, "text")
                if contenu is None:
                    continue
                texte = (contenu.text or "") + self._chaine(contenu).texte
                if texte.strip():
                    ligne, colonne = _position(element.get("ref")) or (1, 1)
                    resultat.append(Commentaire(ligne, colonne, texte))
        return resultat

    def fonds_stylises(self, feuille: Feuille) -> list[Plage]:
        """Les plages dont un style de tableau pose le fond, qui n'est pas evalue ici."""
        resultat: list[Plage] = []
        for relation in self.archive.relations(feuille.partie):
            if relation.role not in {"table", "pivotTable"} or not relation.presente:
                continue
            racine = self.archive.lire_xml(relation.cible)
            if racine is None:
                continue
            if relation.role == "pivotTable":
                lieu = enfant(racine, "location")
                resultat += plages(lieu.get("ref") if lieu is not None else None)
                continue
            style = enfant(racine, "tableStyleInfo")
            nom = (style.get("name") if style is not None else None) or ""
            plage = _plage(racine.get("ref") or "")
            if style is None or not nom or plage is None:
                continue
            haut, gauche, bas, droite = plage
            if not nom.startswith(("TableStyleLight", "TableStyleMedium")):
                resultat.append(plage)  # style sombre ou propre au classeur
                continue
            if entier(racine.get("headerRowCount"), 1):
                resultat.append(Plage(haut, gauche, haut, droite))
            if entier(racine.get("totalsRowCount")):
                resultat.append(Plage(bas, gauche, bas, droite))
            if vrai(style.get("showFirstColumn")):
                resultat.append(Plage(haut, gauche, bas, gauche))
            if vrai(style.get("showLastColumn")):
                resultat.append(Plage(haut, droite, bas, droite))
        return resultat


def lire_xlsx(contexte: Contexte) -> Classeur:
    """Le classeur du document. Leve Indisponible si ce n'est pas un classeur Excel lisible."""
    cle = "xlsx"
    if cle not in contexte.cache:
        try:
            archive = ouvrir_archive(contexte)
            partie = archive.principale("workbook", "xl/workbook.xml")
            if partie is None:
                raise FormatAbsent("archive sans classeur : pas un document Excel")
            contexte.cache[cle] = Classeur(archive, partie)
        except Indisponible as err:
            contexte.cache[cle] = err
    classeur: Classeur | Indisponible = contexte.cache[cle]
    if isinstance(classeur, Indisponible):
        raise classeur
    return classeur
