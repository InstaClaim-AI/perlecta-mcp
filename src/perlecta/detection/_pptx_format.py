"""Mise en forme effective d'une presentation PowerPoint : theme, masque, empilement.

Une diapositive ne porte presque jamais toute sa mise en forme. La couleur et la
taille d'un texte viennent, par priorite decroissante : du passage, de la forme,
de l'espace reserve de la mise en page puis du masque, du style de la forme, des
styles de texte du masque, des valeurs par defaut de la presentation.

Le fond d'un texte est le remplissage de sa forme, sinon la forme peinte juste en
dessous, sinon l'arriere-plan de la diapositive, de sa mise en page ou du masque.
Quand une couleur ou un fond ne peut pas etre etabli, l'appelant ne conclut pas.

Les noms de balises sont ramenes a un prefixe court (« a-solidFill »), pour que la
variante stricte du format, dont les espaces de noms different, se lise pareil.
"""

from __future__ import annotations

import colorsys
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element

from perlecta.detection._css import couleur_css
from perlecta.detection._docx_format import BLANC, NOIR, Fond, Teinte, hexa
from perlecta.detection._pdf import Couleur

_PREFIXES = {
    "http://schemas.openxmlformats.org/drawingml/2006/main": "a",
    "http://purl.oclc.org/ooxml/drawingml/main": "a",
    "http://schemas.openxmlformats.org/presentationml/2006/main": "p",
    "http://purl.oclc.org/ooxml/presentationml/main": "p",
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships": "r",
    "http://purl.oclc.org/ooxml/officeDocument/relationships": "r",
    "http://schemas.openxmlformats.org/markup-compatibility/2006": "mc",
    "http://schemas.microsoft.com/office/drawing/2018/hyperlinkcolor": "ahyp",
}
EMU_PAR_POINT = 12700
_VRAI = {"1", "true", "on"}
_IMBRICATION_MAX = 32
_REMPLISSAGES = ("a-solidFill", "a-noFill", "a-gradFill", "a-blipFill", "a-pattFill", "a-grpFill")
_RECTANGLES = {"rect", "roundRect", "round1Rect", "round2SameRect", "flowChartProcess"}
_ENTIER = re.compile(r"^-?\d{1,12}$")
_POURCENT = re.compile(r"^(-?\d{1,4}(?:\.\d{1,6})?)%$")
# styles de tableau qui ne posent ni fond ni couleur
_TABLEAUX_SANS_FOND = {
    "{2D5ABB26-0587-4C30-8999-92F81FD0307C}",
    "{5940675A-B579-460E-94D1-54222C63F5DA}",
}
_TITRES = {"title", "ctrTitle"}
_HORS_CORPS = {"dt", "ftr", "sldNum", "hdr"}


def raccourcir(racine: Element) -> Element:
    """Ramene les espaces de noms des balises et des attributs a leur prefixe court.

    Le tiret, et non les deux points, que les chemins d'ElementTree interpretent.
    """
    noms: dict[str, str] = {}

    def court(nom: str) -> str:
        if nom not in noms:
            espace, _, local = nom[1:].partition("}")
            prefixe = _PREFIXES.get(espace)
            noms[nom] = f"{prefixe}-{local}" if prefixe else nom
        return noms[nom]

    for element in racine.iter():
        if element.tag.startswith("{"):
            element.tag = court(element.tag)
        for cle in [c for c in element.attrib if c.startswith("{")]:
            element.attrib[court(cle)] = element.attrib.pop(cle)
    return racine


def vrai(valeur: str | None, defaut: bool = False) -> bool:
    return defaut if valeur is None else valeur.strip().lower() in _VRAI


def _enfants(element: Element, chemin: str) -> list[Element]:
    trouve = element.find(chemin)
    return list(trouve) if trouve is not None else []


def _fraction(valeur: str | None) -> float | None:
    """Une part : en milliemes de pour cent, ou en pour cent dans la variante stricte."""
    valeur = (valeur or "").strip()
    trouve = _POURCENT.match(valeur)
    if trouve:
        return float(trouve.group(1)) / 100
    return int(valeur) / 100_000 if _ENTIER.match(valeur) else None


def entier(element: Element | None, attribut: str) -> int | None:
    valeur = ((element.get(attribut) if element is not None else None) or "").strip()
    return int(valeur) if _ENTIER.match(valeur) else None


# --- Couleurs -----------------------------------------------------------------


@dataclass(frozen=True)
class Encre:
    """Une couleur, None si elle est inconnue, et son opacite."""

    couleur: Couleur | None
    alpha: float = 1.0


INCONNUE = Encre(None)


def _lineaire(part: float) -> float:
    part = min(1.0, max(0.0, part))
    return 12.92 * part if part <= 0.0031308 else 1.055 * part ** (1 / 2.4) - 0.055


class Palette:
    """Les couleurs du theme, vues a travers la table de correspondance du masque."""

    def __init__(self, theme: Element | None, correspondance: dict[str, str]) -> None:
        self.correspondance = correspondance
        self.couleurs: dict[str, Couleur] = {}
        self.fonds: list[Element] = []
        self.fonds_page: list[Element] = []
        if theme is None:
            return
        # une diapositive peut remplacer le theme : themeOverride n'a pas de themeElements
        elements = theme.find("a-themeElements")
        elements = elements if elements is not None else theme
        for entree in _enfants(elements, "a-clrScheme"):
            couleur = self.lire(entree).couleur
            if couleur is not None:
                self.couleurs[entree.tag.removeprefix("a-")] = couleur
        self.fonds = _enfants(elements, "a-fmtScheme/a-fillStyleLst")
        self.fonds_page = _enfants(elements, "a-fmtScheme/a-bgFillStyleLst")

    def nommee(self, nom: str) -> Couleur | None:
        return self.couleurs.get(self.correspondance.get(nom, nom))

    def lire(self, porteur: Element | None, substitut: Encre = INCONNUE) -> Encre:
        """La couleur portee par un element ; `substitut` remplace la couleur phClr."""
        element = next(iter(porteur), None) if porteur is not None else None
        if element is None:
            return INCONNUE
        valeur, alpha = element.get("val") or "", 1.0
        couleur: Couleur | None = None
        if element.tag == "a-srgbClr":
            couleur = hexa(valeur)
        elif element.tag == "a-sysClr":
            connue = {"window": BLANC, "windowText": NOIR}.get(valeur)
            couleur = connue or hexa(element.get("lastClr"))
        elif element.tag == "a-prstClr":
            couleur = couleur_css(re.sub("^(dk|lt|med)(?=[A-Z])", _long, valeur).lower())
        elif element.tag == "a-schemeClr":
            if valeur == "phClr":
                couleur, alpha = substitut.couleur, substitut.alpha
            else:
                couleur = self.nommee(valeur)
        elif element.tag == "a-scrgbClr":
            parts = [_fraction(element.get(c)) for c in "rgb"]
            if all(p is not None for p in parts):
                r, v, b = (_lineaire(p or 0.0) for p in parts)
                couleur = (r, v, b)
        elif element.tag == "a-hslClr":
            teinte = entier(element, "hue")
            saturation, lumiere = _fraction(element.get("sat")), _fraction(element.get("lum"))
            if teinte is not None and saturation is not None and lumiere is not None:
                couleur = colorsys.hls_to_rgb(
                    teinte / 21_600_000 % 1.0, min(1.0, lumiere), min(1.0, saturation)
                )
        return self._modifier(element, couleur, alpha)

    @staticmethod
    def _modifier(element: Element, couleur: Couleur | None, alpha: float) -> Encre:
        for reglage in element:
            part = _fraction(reglage.get("val"))
            if reglage.tag == "a-alpha" and part is not None:
                alpha = part
            elif reglage.tag in {"a-lumMod", "a-lumOff"} and part is not None and couleur:
                teinte, lumiere, saturation = colorsys.rgb_to_hls(*couleur)
                lumiere = lumiere * part if reglage.tag == "a-lumMod" else lumiere + part
                couleur = colorsys.hls_to_rgb(teinte, min(1.0, max(0.0, lumiere)), saturation)
            else:
                couleur = None  # nuance non evaluee
        return Encre(couleur, alpha)

    def remplissage(self, proprietes: Element | None, substitut: Encre = INCONNUE) -> Teinte | None:
        """Le remplissage declare par cet element, None s'il n'en declare pas."""
        for enfant in proprietes if proprietes is not None else ():
            if enfant.tag in _REMPLISSAGES:
                return self._peindre(enfant, substitut)
        return None

    def _peindre(self, remplissage: Element, substitut: Encre) -> Teinte:
        if remplissage.tag == "a-noFill":
            return Fond.TRANSPARENT
        if remplissage.tag != "a-solidFill":
            return Fond.INCONNU
        encre = self.lire(remplissage, substitut)
        if encre.alpha <= 0:
            return Fond.TRANSPARENT
        return encre.couleur if encre.couleur and encre.alpha >= 1 else Fond.INCONNU

    def par_reference(self, reference: Element | None) -> Teinte:
        """Le remplissage du theme que designe un fillRef ou un bgRef."""
        rang = entier(reference, "idx")
        if reference is None or rang in {0, 1000}:
            return Fond.TRANSPARENT
        if rang is None or rang < 0:
            return Fond.INCONNU
        liste, rang = (self.fonds_page, rang - 1001) if rang > 1000 else (self.fonds, rang - 1)
        if rang >= len(liste):
            return Fond.INCONNU
        return self._peindre(liste[rang], self.lire(reference))


def _long(trouve: re.Match[str]) -> str:
    return {"dk": "dark", "lt": "light", "med": "medium"}[trouve.group(1)]


# --- Geometrie ----------------------------------------------------------------


@dataclass(frozen=True)
class Boite:
    """Un rectangle en EMU, origine en haut a gauche de la diapositive."""

    x0: float
    y0: float
    x1: float
    y1: float

    def touche(self, autre: Boite) -> bool:
        return (
            self.x0 < autre.x1 and autre.x0 < self.x1 and self.y0 < autre.y1 and autre.y0 < self.y1
        )

    def commun(self, autre: Boite) -> Boite:
        return Boite(
            max(self.x0, autre.x0),
            max(self.y0, autre.y0),
            min(self.x1, autre.x1),
            min(self.y1, autre.y1),
        )

    def contient(self, autre: Boite) -> bool:
        return (
            self.x0 <= autre.x0
            and self.y0 <= autre.y0
            and self.x1 >= autre.x1
            and self.y1 >= autre.y1
        )

    def tournee(self, angle: float) -> Boite:
        """La boite droite qui contient celle-ci une fois tournee sur son centre."""
        if angle % 360 == 0:
            return self
        radians = math.radians(angle)
        cos, sin = abs(round(math.cos(radians), 9)), abs(round(math.sin(radians), 9))
        largeur, hauteur = self.x1 - self.x0, self.y1 - self.y0
        demi_l = (largeur * cos + hauteur * sin) / 2
        demi_h = (largeur * sin + hauteur * cos) / 2
        x, y = (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2
        return Boite(x - demi_l, y - demi_h, x + demi_l, y + demi_h)

    def en_points(self) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = (round(v / EMU_PAR_POINT, 2) for v in (self.x0, self.y0, self.x1, self.y1))
        return (x0, y0, x1, y1)


def _cadre(xfrm: Element | None, origine: str = "a-off", etendue: str = "a-ext") -> Boite | None:
    if xfrm is None:
        return None
    x, y = entier(xfrm.find(origine), "x"), entier(xfrm.find(origine), "y")
    largeur, hauteur = entier(xfrm.find(etendue), "cx"), entier(xfrm.find(etendue), "cy")
    if x is None or y is None or largeur is None or hauteur is None:
        return None
    return Boite(x, y, x + largeur, y + hauteur)


def _angle(xfrm: Element | None) -> float:
    return (entier(xfrm, "rot") or 0) / 60_000


@dataclass(frozen=True)
class _Repere:
    """Passage des coordonnees d'un groupe a celles de la diapositive."""

    ex: float = 1.0
    ey: float = 1.0
    dx: float = 0.0
    dy: float = 0.0
    # un groupe tourne : ses formes sont quelque part dans cette boite
    enceinte: Boite | None = None

    def placer(self, boite: Boite) -> Boite:
        if self.enceinte is not None:
            return self.enceinte
        return Boite(
            boite.x0 * self.ex + self.dx,
            boite.y0 * self.ey + self.dy,
            boite.x1 * self.ex + self.dx,
            boite.y1 * self.ey + self.dy,
        )

    def groupe(self, xfrm: Element | None) -> _Repere:
        dehors, dedans = _cadre(xfrm), _cadre(xfrm, "a-chOff", "a-chExt")
        if dehors is None or dedans is None or self.enceinte is not None:
            return self
        if _angle(xfrm) % 360:
            return _Repere(enceinte=self.placer(dehors.tournee(_angle(xfrm))))
        largeur, hauteur = dedans.x1 - dedans.x0, dedans.y1 - dedans.y0
        ex = (dehors.x1 - dehors.x0) / largeur if largeur else 1.0
        ey = (dehors.y1 - dehors.y0) / hauteur if hauteur else 1.0
        return _Repere(
            self.ex * ex,
            self.ey * ey,
            self.dx + self.ex * (dehors.x0 - dedans.x0 * ex),
            self.dy + self.ey * (dehors.y0 - dedans.y0 * ey),
        )


# --- Formes -------------------------------------------------------------------


@dataclass
class Forme:
    """Une forme placee : sa boite, son remplissage, ce dont elle herite."""

    element: Element
    boite: Boite | None
    teinte: Teinte
    # vrai si le remplissage couvre toute la boite
    pleine: bool
    masquee: bool
    # espaces reserves dont la forme herite : mise en page, puis masque
    modeles: list[Element] = field(default_factory=list)

    @property
    def reserve(self) -> Element | None:
        return _reserve(self.element)


def _reserve(element: Element) -> Element | None:
    """L'espace reserve (p-ph) que remplit cette forme."""
    for enfant in element:
        if enfant.tag.startswith("p-nv"):
            return enfant.find("p-nvPr/p-ph")
    return None


def identite(element: Element) -> Element | None:
    """p-cNvPr : nom, texte alternatif, masquage."""
    for enfant in element:
        if enfant.tag.startswith("p-nv"):
            return enfant.find("p-cNvPr")
    return None


def _genre(reserve: Element) -> str:
    genre = reserve.get("type") or "obj"
    if genre in _TITRES:
        return "title"
    return genre if genre in _HORS_CORPS else "body"


def _xfrm(element: Element) -> Element | None:
    trouve = element.find("p-spPr/a-xfrm")
    return trouve if trouve is not None else element.find("p-xfrm")


def branches(element: Element) -> tuple[list[Element], list[Element]]:
    """Les enfants a lire, puis ceux du repli que PowerPoint n'affiche pas."""
    lus: list[Element] = []
    replis: list[Element] = []
    for enfant in element:
        if enfant.tag != "mc-AlternateContent":
            lus.append(enfant)
            continue
        choix = enfant.find("mc-Choice")
        repli = enfant.find("mc-Fallback")
        if choix is not None:
            lus.extend(choix)
            replis.extend(repli if repli is not None else ())
        elif repli is not None:
            lus.extend(repli)
    return lus, replis


class Feuille:
    """Une diapositive, une mise en page ou un masque, et ce dont elle herite."""

    def __init__(
        self,
        racine: Element,
        parente: Feuille | None,
        theme: Element | None,
        taille: Boite,
        defauts: Element | None,
    ) -> None:
        self.racine = racine
        self.parente = parente
        self.taille = taille
        self.defauts = defauts
        self.incomplet = False
        self.replis: list[Element] = []
        self.masque: Feuille = parente.masque if parente is not None else self
        self.theme: Element | None = (
            theme if theme is not None or parente is None else parente.theme
        )
        self.palette = Palette(self.theme, self._correspondance())
        self.formes: list[Forme] = []
        self._pile: list[Forme] | None = None
        arbre = racine.find("p-cSld/p-spTree")
        if arbre is not None:
            self._parcourir(arbre, _Repere(), False, 0)
        self.fond = self._fond()

    def _correspondance(self) -> dict[str, str]:
        propre = self.racine.find("p-clrMapOvr/a-overrideClrMapping")
        if propre is None:
            propre = self.racine.find("p-clrMap")
        if propre is not None:
            return dict(propre.attrib)
        return self.parente._correspondance() if self.parente is not None else {}

    def _fond(self) -> Teinte:
        feuille: Feuille | None = self
        while feuille is not None:
            fond = feuille.racine.find("p-cSld/p-bg")
            if fond is not None:
                proprietes = fond.find("p-bgPr")
                teinte = (
                    self.palette.remplissage(proprietes)
                    if proprietes is not None
                    else self.palette.par_reference(fond.find("p-bgRef"))
                )
                return teinte if isinstance(teinte, tuple) else Fond.INCONNU
            feuille = feuille.parente
        return BLANC

    def _parcourir(self, arbre: Element, repere: _Repere, masquee: bool, profondeur: int) -> None:
        if profondeur > _IMBRICATION_MAX:
            self.incomplet = True
            return
        enfants, replis = branches(arbre)
        self.replis.extend(replis)
        for element in enfants:
            nom = identite(element)
            cachee = masquee or (nom is not None and vrai(nom.get("hidden")))
            if element.tag == "p-grpSp":
                xfrm = element.find("p-grpSpPr/a-xfrm")
                self._parcourir(element, repere.groupe(xfrm), cachee, profondeur + 1)
            elif element.tag in {"p-sp", "p-pic", "p-graphicFrame", "p-cxnSp"}:
                self.formes.append(self._placer(element, repere, cachee))

    def _placer(self, element: Element, repere: _Repere, masquee: bool) -> Forme:
        modeles = list(self._modeles(element))
        xfrm = next((x for e in (element, *modeles) if (x := _xfrm(e)) is not None), None)
        cadre = _cadre(xfrm)
        angle = _angle(xfrm)
        boite = repere.placer(cadre.tournee(angle)) if cadre is not None else None
        geometrie = element.find("p-spPr/a-prstGeom")
        droite = (
            angle % 90 == 0
            and repere.enceinte is None
            and element.find("p-spPr/a-custGeom") is None
            and (geometrie is None or geometrie.get("prst") in _RECTANGLES)
        )
        return Forme(element, boite, self._remplissage(element, modeles), droite, masquee, modeles)

    def _modeles(self, element: Element) -> Iterator[Element]:
        reserve = _reserve(element)
        feuille = self.parente
        while reserve is not None and feuille is not None:
            trouve = feuille._modele(reserve)
            if trouve is not None:
                yield trouve
                reserve = _reserve(trouve)
            feuille = feuille.parente

    def _modele(self, reserve: Element) -> Element | None:
        candidats = [(f.element, r) for f in self.formes if (r := f.reserve) is not None]
        if self.parente is not None:  # une mise en page se cherche par le rang
            for element, autre in candidats:
                if autre.get("idx", "0") == reserve.get("idx", "0"):
                    return element
        for element, autre in candidats:
            if _genre(autre) == _genre(reserve):
                return element
        return None

    def _remplissage(self, element: Element, modeles: list[Element]) -> Teinte:
        if element.tag == "p-cxnSp":
            return Fond.TRANSPARENT
        if element.tag != "p-sp":
            return Fond.INCONNU  # image, tableau, graphique
        for porteur in (element, *modeles):
            teinte = self.palette.remplissage(porteur.find("p-spPr"))
            if teinte is None:
                reference = porteur.find("p-style/a-fillRef")
                teinte = self.palette.par_reference(reference) if reference is not None else None
            if teinte is not None:
                return teinte
        return Fond.TRANSPARENT

    # --- fond d'un texte ------------------------------------------------------

    def _empilees(self) -> list[Forme]:
        """Les formes peintes, de la plus basse a la plus haute."""
        if self._pile is not None:
            return self._pile
        dessous: list[Forme] = []
        if self.parente is not None and vrai(self.racine.get("showMasterSp"), True):
            # un espace reserve d'un modele n'est pas dessine sur la diapositive
            dessous = [f for f in self.parente._empilees() if f.reserve is None]
        self._pile = dessous + [f for f in self.formes if not f.masquee]
        return self._pile

    def fond_sous(self, forme: Forme) -> Teinte:
        """La couleur derriere le texte d'une forme."""
        if forme.element.tag == "p-sp" and forme.teinte is not Fond.TRANSPARENT:
            return forme.teinte
        if forme.boite is None:
            return Fond.INCONNU
        visible = forme.boite.commun(self.taille)
        empilees = self._empilees()
        rang = next((n for n, f in enumerate(empilees) if f is forme), len(empilees))
        for autre in reversed(empilees[:rang]):
            if autre.boite is None or autre.teinte is Fond.TRANSPARENT:
                continue
            if not autre.boite.touche(visible):
                continue
            couvre = autre.pleine and autre.boite.contient(visible)
            return autre.teinte if couvre else Fond.INCONNU
        return self.fond


# --- Texte --------------------------------------------------------------------


@dataclass(frozen=True)
class Passage:
    texte: str
    # couleurs possibles du texte ; une couleur inconnue ne conclut pas
    encres: tuple[Encre, ...]
    taille: float | None
    fond: Teinte
    # contour ou effet, qui peut rendre lisible un texte de la couleur du fond
    effet: bool


def _corps(forme: Forme) -> Iterator[tuple[Element, Element | None]]:
    """Les corps de texte d'une forme, avec la cellule de tableau qui les porte."""
    if forme.element.tag == "p-sp":
        corps = forme.element.find("p-txBody")
        if corps is not None:
            yield corps, None
    elif forme.element.tag == "p-graphicFrame":
        for cellule in forme.element.iterfind("a-graphic/a-graphicData/a-tbl/a-tr/a-tc"):
            corps = cellule.find("a-txBody")
            if corps is not None:
                yield corps, cellule


def _runs(paragraphe: Element) -> Iterator[Element]:
    for enfant in branches(paragraphe)[0]:
        if enfant.tag in {"a-r", "a-fld"}:
            yield enfant


def texte_corps(corps: Element) -> str:
    """Le texte d'un corps, un paragraphe par ligne."""
    return "\n".join(
        "".join(
            "\n" if e.tag == "a-br" else (e.findtext("a-t") or "")
            for e in branches(p)[0]
            if e.tag in {"a-r", "a-fld", "a-br"}
        )
        for p in corps.iterfind("a-p")
    )


def texte_forme(forme: Forme) -> str:
    return "\n".join(texte_corps(corps) for corps, _ in _corps(forme)).strip()


def passages(feuille: Feuille, forme: Forme) -> Iterator[Passage]:
    """Les passages d'une forme, avec leur mise en forme effective."""
    fond_forme: Teinte | None = None
    for corps, cellule in _corps(forme):
        fond: Teinte | None = None
        if cellule is not None:
            fond = feuille.palette.remplissage(cellule.find("a-tcPr"))
            style = forme.element.findtext("a-graphic/a-graphicData/a-tbl/a-tblPr/a-tableStyleId")
            if fond is None and style and style.strip() not in _TABLEAUX_SANS_FOND:
                fond = Fond.INCONNU  # le style de tableau peut peindre la cellule
            elif fond is Fond.TRANSPARENT:
                fond = None
        if fond is None:
            if fond_forme is None:
                fond_forme = feuille.fond_sous(forme)
            fond = fond_forme
        yield from _passages(feuille, forme, corps, cellule is not None, fond)


def _passages(
    feuille: Feuille, forme: Forme, corps: Element, cellule: bool, fond: Teinte
) -> Iterator[Passage]:
    palette = feuille.palette
    reduction = 1.0
    ajustement = corps.find("a-bodyPr/a-normAutofit")
    if ajustement is not None:
        reduction = _fraction(ajustement.get("fontScale")) or 1.0
    niveaux: dict[int, list[Element]] = {}
    for paragraphe in corps.iterfind("a-p"):
        niveau = entier(paragraphe.find("a-pPr"), "lvl") or 0
        if niveau not in niveaux:
            niveaux[niveau] = list(_sources(feuille, forme, corps, niveau))
        herites = niveaux[niveau]
        for run in _runs(paragraphe):
            texte = run.findtext("a-t") or ""
            if not texte.strip():
                continue
            propre = run.find("a-rPr")
            sources = [propre, *herites] if propre is not None else herites
            taille = next((t for s in sources if (t := entier(s, "sz")) is not None), 1800)
            encre = _encre(palette, forme, propre, herites, cellule)
            encres: tuple[Encre, ...] = (encre,)
            lien = propre.find("a-hlinkClick") if propre is not None else None
            if lien is not None and not _garde_sa_couleur(lien):
                # selon la version, PowerPoint montre la couleur du texte ou celle des liens
                encres = (encre, Encre(palette.nommee("hlink")))
            surligne = propre.find("a-highlight") if propre is not None else None
            derriere = fond
            if surligne is not None:
                derriere = palette.lire(surligne).couleur or Fond.INCONNU
            yield Passage(
                texte,
                encres,
                taille / 100 * reduction,
                derriere,
                any(_effet(s) for s in sources),
            )


def _garde_sa_couleur(lien: Element) -> bool:
    return any(e.get("val") == "tx" for e in lien.iter("ahyp-hlinkClr"))


def _effet(source: Element) -> bool:
    """Vrai si un contour ou un effet dessine le texte autrement que par sa couleur."""
    contour = source.find("a-ln")
    if contour is not None and any(e.tag in _REMPLISSAGES and e.tag != "a-noFill" for e in contour):
        return True
    effets = source.find("a-effectLst")
    return source.find("a-effectDag") is not None or (effets is not None and len(effets) > 0)


def _sources(feuille: Feuille, forme: Forme, corps: Element, niveau: int) -> Iterator[Element]:
    """Les proprietes de texte heritees, de la plus proche a la plus lointaine."""
    reserve = forme.reserve
    listes = [corps.find("a-lstStyle")]
    listes += [m.find("p-txBody/a-lstStyle") for m in forme.modeles]
    styles = feuille.masque.racine.find("p-txStyles")
    if reserve is None:
        listes.append(feuille.defauts)
    if styles is not None:
        genre = _genre(reserve) if reserve is not None else ""
        listes.append(
            styles.find({"title": "p-titleStyle", "body": "p-bodyStyle"}.get(genre, "p-otherStyle"))
        )
    if reserve is not None:
        listes.append(feuille.defauts)
    for liste in listes:
        for nom in (f"a-lvl{niveau + 1}pPr", "a-defPPr"):
            trouve = liste.find(f"{nom}/a-defRPr") if liste is not None else None
            if trouve is not None:
                yield trouve


def _encre(
    palette: Palette,
    forme: Forme,
    propre: Element | None,
    herites: list[Element],
    cellule: bool,
) -> Encre:
    def lue(source: Element) -> Encre | None:
        for enfant in source:
            if enfant.tag == "a-noFill":
                return Encre(None, 0.0)
            if enfant.tag in _REMPLISSAGES:
                return palette.lire(enfant) if enfant.tag == "a-solidFill" else INCONNUE
        return None

    if propre is not None and (encre := lue(propre)) is not None:
        return encre
    if cellule:
        return INCONNUE  # le style de tableau peut fixer la couleur
    # le style de la forme passe apres les listes de la forme, avant les valeurs generales
    reference = forme.element.find("p-style/a-fontRef")
    locale = forme.element.find("p-txBody/a-lstStyle")
    siens = set(map(id, locale.iter())) if locale is not None else set()
    for source in herites:
        if reference is not None and len(reference) and id(source) not in siens:
            return palette.lire(reference)
        if (encre := lue(source)) is not None:
            return encre
    if reference is not None and len(reference):
        return palette.lire(reference)
    return Encre(palette.nommee("tx1"))
