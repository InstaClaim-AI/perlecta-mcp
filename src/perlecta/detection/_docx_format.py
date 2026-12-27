"""Mise en forme effective d'un passage Word : styles, theme, tableaux, trames.

Un passage ne porte presque jamais toute sa mise en forme. Sa couleur, sa
taille ou son masquage viennent, par priorite decroissante : du passage, du
style de caractere, du style de paragraphe, du style de tableau, des valeurs
par defaut du document. Chaque style herite de celui qu'il nomme (basedOn).

Quand une couleur ou un fond ne peut pas etre etabli, la valeur est INCONNU, et
l'appelant ne conclut pas. Quand plusieurs reponses restent possibles (l'ordre
de priorite de deux conditions de tableau, par exemple), toutes sont rendues :
un texte n'est masque que s'il l'est dans chacune.
"""

from __future__ import annotations

import colorsys
import re
from collections.abc import Iterator
from enum import Enum
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from perlecta.detection._docx import ESPACE_W, Docx, balise
from perlecta.detection._pdf import Couleur
from perlecta.detection.base import Contexte


class Fond(Enum):
    TRANSPARENT = "transparent"
    INCONNU = "inconnu"


Teinte = Couleur | Fond

BLANC: Couleur = (1.0, 1.0, 1.0)
NOIR: Couleur = (0.0, 0.0, 0.0)

_HERITAGE_MAX = 64
_FAUX = {"0", "false", "off"}
_HEX = re.compile(r"^[0-9A-Fa-f]{6}$")
_MESURE = re.compile(r"^(\d{1,9}(?:\.\d{1,9})?)(pt|mm|cm|in|pc|pi)?$")
_POINTS = {"pt": 1.0, "mm": 72 / 25.4, "cm": 72 / 2.54, "in": 72.0, "pc": 12.0, "pi": 12.0}
_POURCENT = re.compile(r"^(\d{1,4})%?$")
_TRAME_PCT = re.compile(r"^pct(\d{1,2})$")

_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_WPS = "{http://schemas.microsoft.com/office/word/2010/wordprocessingShape}"
_PIC = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_VML = "{urn:schemas-microsoft-com:vml}"
_FORMES_VML = {f"{_VML}{nom}" for nom in ("shape", "rect", "roundrect", "oval", "polyline", "line")}
_FORMES = _FORMES_VML | {f"{_WPS}wsp", f"{_PIC}pic"}
_REMPLISSAGES = {f"{_A}{nom}" for nom in ("gradFill", "blipFill", "pattFill", "grpFill")}

_SURLIGNAGES = {
    "black": "000000",
    "blue": "0000FF",
    "cyan": "00FFFF",
    "darkBlue": "000080",
    "darkCyan": "008080",
    "darkGray": "808080",
    "darkGreen": "008000",
    "darkMagenta": "800080",
    "darkRed": "800000",
    "darkYellow": "808000",
    "green": "00FF00",
    "lightGray": "C0C0C0",
    "magenta": "FF00FF",
    "red": "FF0000",
    "white": "FFFFFF",
    "yellow": "FFFF00",
}

# noms du document vers ceux de clrSchemeMapping, puis vers ceux du theme
_ALIAS = {
    "background1": "bg1",
    "text1": "t1",
    "background2": "bg2",
    "text2": "t2",
    "tx1": "t1",
    "tx2": "t2",
    "hlink": "hyperlink",
    "folHlink": "followedHyperlink",
}
_CORRESPONDANCE = {"bg1": "light1", "t1": "dark1", "bg2": "light2", "t2": "dark2"}
_THEME = {
    "dk1": "dark1",
    "lt1": "light1",
    "dk2": "dark2",
    "lt2": "light2",
    "hlink": "hyperlink",
    "folHlink": "followedHyperlink",
}


def val(element: Element | None, attribut: str = "val") -> str | None:
    if element is None:
        return None
    return element.get(f"{{{ESPACE_W}}}{attribut}") or element.get(attribut)


def actif(element: Element | None) -> bool:
    if element is None:
        return False
    valeur = val(element)
    return valeur is None or valeur.lower() not in _FAUX


def hexa(valeur: str | None) -> Couleur | None:
    if valeur is None or not _HEX.match(valeur):
        return None
    r, v, b = (int(valeur[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    return (r, v, b)


def en_hexa(couleur: Couleur) -> str:
    return "".join(f"{round(c * 255):02X}" for c in couleur)


def points(element: Element | None) -> float | None:
    """Une taille de police en points : demi-points, ou mesure avec son unite."""
    trouve = _MESURE.match((val(element) or "").strip())
    if trouve is None:
        return None
    unite = trouve.group(2)
    return float(trouve.group(1)) * (_POINTS[unite] if unite else 0.5)


def pourcentage(element: Element | None) -> int | None:
    trouve = _POURCENT.match((val(element) or "").strip())
    return int(trouve.group(1)) if trouve else None


def _octet(valeur: str | None) -> float | None:
    if valeur is None or not re.match(r"^[0-9A-Fa-f]{1,2}$", valeur):
        return None
    return int(valeur, 16) / 255.0


def _melange(dessus: Couleur, dessous: Couleur, part: float) -> Couleur:
    r, v, b = (d * part + f * (1 - part) for d, f in zip(dessus, dessous, strict=True))
    return (r, v, b)


class Palette:
    """Les couleurs du theme, et la lecture des couleurs qui y renvoient."""

    def __init__(self, theme: Element | None, reglages: Element | None) -> None:
        # Sans theme, seuls le noir et le blanc de base sont certains.
        self.theme: dict[str, Couleur] = {"dark1": NOIR, "light1": BLANC}
        self.correspondance = dict(_CORRESPONDANCE)
        schema = theme.find(f".//{_A}clrScheme") if theme is not None else None
        for entree in schema if schema is not None else ():
            nom = entree.tag.removeprefix(_A)
            couleur = self._couleur_theme(entree)
            if couleur is not None:
                self.theme[_THEME.get(nom, nom)] = couleur
        carte = reglages.find(balise("clrSchemeMapping")) if reglages is not None else None
        for cle, cible in (carte.attrib if carte is not None else {}).items():
            self.correspondance[cle.rpartition("}")[2]] = cible

    @staticmethod
    def _couleur_theme(entree: Element) -> Couleur | None:
        systeme = entree.find(f"{_A}sysClr")
        if systeme is not None:
            connue = {"window": BLANC, "windowText": NOIR}.get(systeme.get("val") or "")
            return connue or hexa(systeme.get("lastClr"))
        rvb = entree.find(f"{_A}srgbClr")
        return hexa(rvb.get("val")) if rvb is not None else None

    def nommee(self, nom: str) -> Couleur | None:
        nom = _ALIAS.get(nom, nom)
        return self.theme.get(self.correspondance.get(nom, nom))

    def lire(self, element: Element, valeur: str, theme: str) -> Couleur | None:
        """La couleur portee par un attribut ou par une reference au theme, qui l'emporte.

        None si elle est automatique : Word choisit alors une couleur lisible.
        """
        nom = val(element, theme)
        if nom is not None and nom != "none":
            couleur = self.nommee(nom)
            if couleur is not None:
                base = theme.removesuffix("Color")  # themeColor, mais themeTint
                return self._nuancer(
                    couleur,
                    _octet(val(element, f"{base}Tint")),
                    _octet(val(element, f"{base}Shade")),
                )
        return hexa(val(element, valeur))

    @staticmethod
    def _nuancer(couleur: Couleur, clair: float | None, sombre: float | None) -> Couleur:
        if clair is None and sombre is None:
            return couleur
        teinte, lumiere, saturation = colorsys.rgb_to_hls(*couleur)
        if sombre is not None:
            lumiere *= sombre
        if clair is not None:
            lumiere = lumiere * clair + 1 - clair
        return colorsys.hls_to_rgb(teinte, lumiere, saturation)

    def trame(self, element: Element) -> Teinte:
        """Le fond pose par un w:shd, motif compris."""
        motif = val(element) or "clear"
        if motif == "nil":
            return Fond.TRANSPARENT
        dessous = self.lire(element, "fill", "themeFill")
        if motif == "clear":
            return dessous or Fond.TRANSPARENT
        dessus = self.lire(element, "color", "themeColor") or NOIR
        if motif == "solid":
            return dessus
        part = _TRAME_PCT.match(motif)
        if part is None:
            return Fond.INCONNU
        return _melange(dessus, dessous or BLANC, int(part.group(1)) / 100)

    def forme(self, forme: Element) -> Teinte:
        """Le remplissage d'une zone de texte, DrawingML ou VML."""
        if forme.tag in _FORMES_VML:
            if (forme.get("filled") or "t").lower() in {"f", "false", "0"}:
                return Fond.TRANSPARENT
            if forme.find(f"{_VML}fill") is not None:
                return Fond.INCONNU
            brut = forme.get("fillcolor")
            if brut is None:
                return BLANC
            nom = brut.split(" ")[0]
            return hexa(nom.removeprefix("#")) or hexa(_SURLIGNAGES.get(nom)) or Fond.INCONNU
        proprietes = forme.find(f"{_WPS}spPr")
        if proprietes is None:
            return Fond.INCONNU
        if proprietes.find(f"{_A}noFill") is not None:
            return Fond.TRANSPARENT
        uni = proprietes.find(f"{_A}solidFill")
        if uni is None or len(uni) != 1:
            # sans remplissage declare, celui du style de la forme s'applique
            rempli = any(enfant.tag in _REMPLISSAGES for enfant in proprietes)
            stylee = forme.find(f"{_WPS}style") is not None
            return Fond.INCONNU if rempli or stylee else Fond.TRANSPARENT
        couleur = uni[0]
        if len(couleur):  # nuance ou transparence : non evaluee
            return Fond.INCONNU
        if couleur.tag == f"{_A}srgbClr":
            return hexa(couleur.get("val")) or Fond.INCONNU
        if couleur.tag == f"{_A}schemeClr":
            return self.nommee(couleur.get("val") or "") or Fond.INCONNU
        return Fond.INCONNU


class _Style:
    """Un style et ses ancetres, du plus proche au plus lointain."""

    def __init__(self, chaine: list[Element]) -> None:
        self.chaine = chaine
        self.cache: dict[tuple[str, str, str], Element | None] = {}

    def propriete(self, groupe: str, nom: str) -> Element | None:
        cle = ("", groupe, nom)
        if cle not in self.cache:
            self.cache[cle] = self._propriete(groupe, nom)
        return self.cache[cle]

    def conditionnelle(self, condition: str, groupe: str, nom: str) -> Element | None:
        """La propriete que le style pose sous une condition : premiere ligne, bande."""
        cle = (condition, groupe, nom)
        if cle not in self.cache:
            self.cache[cle] = self._conditionnelle(condition, groupe, nom)
        return self.cache[cle]

    def _propriete(self, groupe: str, nom: str) -> Element | None:
        for style in self.chaine:
            trouve = style.find(f"{balise(groupe)}/{balise(nom)}")
            if trouve is not None:
                return trouve
        return None

    def _conditionnelle(self, condition: str, groupe: str, nom: str) -> Element | None:
        for style in self.chaine:
            for bloc in style.findall(balise("tblStylePr")):
                if val(bloc, "type") == condition:
                    trouve = bloc.find(f"{balise(groupe)}/{balise(nom)}")
                    if trouve is not None:
                        return trouve
        return None


_SANS_STYLE = _Style([])


class Styles:
    def __init__(self, racine: Element | None, contexte: Contexte) -> None:
        self.contexte = contexte
        self.elements: dict[tuple[str, str], Element] = {}
        self.defauts: dict[str, str] = {}
        self.cache: dict[tuple[str, str], _Style] = {}
        self.defaut_document: Element | None = None
        if racine is None:
            return
        self.defaut_document = racine.find(
            f"{balise('docDefaults')}/{balise('rPrDefault')}/{balise('rPr')}"
        )
        for style in racine.findall(balise("style")):
            genre, identifiant = val(style, "type") or "paragraph", val(style, "styleId")
            if identifiant is None:
                continue
            self.elements[genre, identifiant] = style
            defaut = val(style, "default")
            if defaut is not None and defaut.lower() not in _FAUX:
                self.defauts[genre] = identifiant

    def style(self, genre: str, identifiant: str | None) -> _Style:
        """Le style nomme, ou celui par defaut du genre s'il est absent ou inconnu.

        Un style de caractere n'a pas de repli : sans lui, celui du paragraphe
        s'applique seul.
        """
        if identifiant is None or (genre, identifiant) not in self.elements:
            defaut = self.defauts.get(genre)
            if defaut is None or genre == "character":
                return _SANS_STYLE
            identifiant = defaut
        cle = (genre, identifiant)
        if cle not in self.cache:
            self.cache[cle] = _Style(self._chaine(genre, identifiant))
        return self.cache[cle]

    def _chaine(self, genre: str, identifiant: str) -> list[Element]:
        chaine: list[Element] = []
        vus: set[str] = set()
        suivant: str | None = identifiant
        while suivant is not None and suivant not in vus:
            element = self.elements.get((genre, suivant))
            if element is None:
                break
            if len(chaine) >= _HERITAGE_MAX:
                self.contexte.tronque = True
                break
            vus.add(suivant)
            chaine.append(element)
            suivant = val(element.find(balise("basedOn")))
        return chaine

    def par_defaut(self, nom: str) -> Element | None:
        return self.defaut_document.find(balise(nom)) if self.defaut_document is not None else None


class _Cellule:
    """La place d'une cellule dans son tableau, et les conditions qui s'y appliquent."""

    def __init__(
        self, cellule: Element, ligne: Element, tableau: Element, style: _Style, place: _Place
    ) -> None:
        self.cellule = cellule
        self.ligne = ligne
        self.tableau = tableau
        self.style = style
        # par priorite decroissante ; dans une meme couche, l'ordre n'est pas etabli
        self.couches = place.couches()

    def candidats(self, groupe: str, nom: str) -> list[Element | None]:
        """Les valeurs possibles d'une propriete du style de tableau ; None : aucune."""
        trouves: list[Element | None] = []
        for couche in self.couches:
            certain = False
            for condition, sur in couche:
                element = self.style.conditionnelle(condition, groupe, nom)
                if element is not None:
                    trouves.append(element)
                    certain = certain or sur
            if certain:
                return trouves
        base = self.style.propriete(groupe, nom)
        if base is None and groupe == "tcPr":
            base = self.style.propriete("tblPr", nom)
        return [*trouves, base]


class _Place:
    def __init__(
        self,
        options: dict[str, bool | None],
        rang: int,
        rangs: int,
        colonne: int,
        extremites: tuple[bool, bool],
        bandes: tuple[int, int],
    ) -> None:
        self.options = options
        self.rang = rang
        self.rangs = rangs
        self.colonne = colonne
        self.extremites = extremites
        self.bandes = bandes

    def couches(self) -> list[list[tuple[str, bool]]]:
        """Conditions remplies, avec leur certitude : tblLook absent, rien n'est certain."""
        premiere, derniere = self.extremites
        bords = {
            "firstRow": self.rang == 0,
            "lastRow": self.rang == self.rangs - 1,
            "firstCol": premiere,
            "lastCol": derniere,
        }
        # etat : None si l'option n'est pas declaree
        etats = {nom: self.options[nom] if ici else False for nom, ici in bords.items()}
        coins = []
        for coin, ligne, colonne in (
            ("nwCell", "firstRow", "firstCol"),
            ("neCell", "firstRow", "lastCol"),
            ("swCell", "lastRow", "firstCol"),
            ("seCell", "lastRow", "lastCol"),
        ):
            if etats[ligne] is not False and etats[colonne] is not False:
                coins.append((coin, bool(etats[ligne] and etats[colonne])))
        cotes = [(nom, bool(etat)) for nom, etat in etats.items() if etat is not False]
        rang = self.rang - (1 if self.options["firstRow"] else 0)
        rang_colonne = self.colonne - (1 if self.options["firstCol"] else 0)
        bandes = [
            [(f"band{index // taille % 2 + 1}{sens}", bool(self.options[sens]))]
            for sens, index, taille in (
                ("Horz", rang, self.bandes[0]),
                ("Vert", rang_colonne, self.bandes[1]),
            )
            if index >= 0 and self.options[sens] is not False
        ]
        return [coins, cotes, *bandes]


_BITS = {
    "firstRow": ("firstRow", 0x20, False),
    "lastRow": ("lastRow", 0x40, False),
    "firstCol": ("firstColumn", 0x80, False),
    "lastCol": ("lastColumn", 0x100, False),
    "Horz": ("noHBand", 0x200, True),
    "Vert": ("noVBand", 0x400, True),
}


def _options(tableau: Element) -> dict[str, bool | None]:
    """Les options de tblLook. None quand le document n'en dit rien."""
    element = tableau.find(f"{balise('tblPr')}/{balise('tblLook')}")
    brut = val(element) or ""
    masque = int(brut, 16) if re.match(r"^[0-9A-Fa-f]{1,4}$", brut) else None
    options: dict[str, bool | None] = {}
    for nom, (attribut, bit, inverse) in _BITS.items():
        dit = val(element, attribut)
        if dit is not None:
            options[nom] = (dit.lower() not in _FAUX) != inverse
        else:
            options[nom] = None if masque is None else bool(masque & bit) != inverse
    return options


def _directs(parent: Element, nom: str) -> Iterator[Element]:
    """Les lignes d'un tableau ou les cellules d'une ligne, controles de contenu traverses."""
    cible, arrets = balise(nom), {balise("tbl"), balise("tc"), balise("tr")}
    pile = list(reversed(parent))
    while pile:
        element = pile.pop()
        if element.tag == cible:
            yield element
        elif element.tag not in arrets:
            pile.extend(reversed(element))


def _entier(element: Element | None, defaut: int) -> int:
    brut = val(element) or ""
    return max(int(brut), 1) if re.match(r"^\d{1,4}$", brut) else defaut


class Mise:
    """La mise en forme effective des passages d'un document."""

    def __init__(self, docx: Docx, contexte: Contexte) -> None:
        self.contexte = contexte
        reglages = self._xml(docx.liees.get("settings"))
        self.palette = Palette(self._xml(docx.liees.get("theme")), reglages)
        self.styles = Styles(self._xml(docx.liees.get("styles")), contexte)
        self.fond_affiche = reglages is not None and actif(
            reglages.find(balise("displayBackgroundShape"))
        )

    def _xml(self, octets: bytes | None) -> Element | None:
        if octets is None:
            return None
        try:
            return ElementTree.fromstring(octets)
        except ElementTree.ParseError:
            self.contexte.tronque = True
            return None


class MisePartie:
    """La mise en forme dans une partie : corps, en-tete, notes."""

    def __init__(self, mise: Mise, racine: Element, parents: dict[Element, Element]) -> None:
        self.mise = mise
        self.parents = parents
        self.formes = [e for e in racine.iter() if e.tag in _FORMES]
        self.cellules: dict[Element, _Cellule] = {}
        self.fonds: dict[Element, list[Teinte]] = {}
        self.page: Couleur = BLANC
        # Word n'affiche le fond de page que si les reglages le demandent
        fond = racine.find(balise("background"))
        if fond is not None and mise.fond_affiche:
            self.page = mise.palette.lire(fond, "color", "themeColor") or BLANC

    # --- contenants ---------------------------------------------------------

    def _contenant(self, element: Element) -> Element | None:
        """La cellule ou la zone de texte la plus proche."""
        courant = self.parents.get(element)
        while courant is not None:
            if courant.tag in (balise("tc"), balise("txbxContent")):
                return courant
            courant = self.parents.get(courant)
        return None

    def _cellule(self, cellule: Element) -> _Cellule | None:
        if cellule in self.cellules:
            return self.cellules[cellule]
        tableau = self.parents.get(cellule)
        while tableau is not None and tableau.tag != balise("tbl"):
            tableau = self.parents.get(tableau)
        if tableau is None:
            return None
        style = self.mise.styles.style(
            "table", val(tableau.find(f"{balise('tblPr')}/{balise('tblStyle')}"))
        )
        options = _options(tableau)
        bandes = (
            _entier(style.propriete("tblPr", "tblStyleRowBandSize"), 1),
            _entier(style.propriete("tblPr", "tblStyleColBandSize"), 1),
        )
        lignes = list(_directs(tableau, "tr"))
        for rang, ligne in enumerate(lignes):
            avant = ligne.find(f"{balise('trPr')}/{balise('gridBefore')}")
            colonne = _entier(avant, 0) if avant is not None else 0
            cellules = list(_directs(ligne, "tc"))
            for numero, voisine in enumerate(cellules):
                extremites = (numero == 0, numero == len(cellules) - 1)
                place = _Place(options, rang, len(lignes), colonne, extremites, bandes)
                self.cellules[voisine] = _Cellule(voisine, ligne, tableau, style, place)
                colonne += _entier(voisine.find(f"{balise('tcPr')}/{balise('gridSpan')}"), 1)
        return self.cellules.get(cellule)

    def _fonds_contenant(self, element: Element) -> list[Teinte]:
        """Les fonds possibles sous un paragraphe : cellule, zone de texte, ou page."""
        chemin: list[Element] = []
        courant = self._contenant(element)
        while courant is not None and courant not in self.fonds:
            chemin.append(courant)
            courant = self._contenant(courant)
        dessous: list[Teinte] = [self.page] if courant is None else self.fonds[courant]
        for contenant in reversed(chemin):
            poses = (
                self._fonds_cellule(contenant)
                if contenant.tag == balise("tc")
                else [self._fond_zone(contenant)]
            )
            dessous = _empiler(poses, dessous)
            self.fonds[contenant] = dessous
        return dessous

    def _fonds_cellule(self, element: Element) -> list[Teinte]:
        trame = self.mise.palette.trame
        propre = element.find(f"{balise('tcPr')}/{balise('shd')}")
        if propre is not None:
            return [trame(propre)]
        cellule = self._cellule(element)
        if cellule is None:
            return [Fond.TRANSPARENT]
        fonds = [
            trame(e) if e is not None else Fond.TRANSPARENT
            for e in cellule.candidats("tcPr", "shd")
        ]
        # Trame posee sur tout le tableau : son affichage varie, elle reste une possibilite.
        for hote, groupe in ((cellule.ligne, "tblPrEx"), (cellule.tableau, "tblPr")):
            generale = hote.find(f"{balise(groupe)}/{balise('shd')}")
            if generale is not None:
                fonds.append(trame(generale))
        return fonds

    def _fond_zone(self, contenu: Element) -> Teinte:
        forme = self.parents.get(contenu)
        while forme is not None and forme.tag not in _FORMES:
            forme = self.parents.get(forme)
        if forme is None:
            return Fond.INCONNU
        fond = self.mise.palette.forme(forme)
        if fond is Fond.TRANSPARENT and self._autre_forme(forme):
            return Fond.INCONNU  # posee, peut-etre, sur un aplat ou une image
        return fond

    def _autre_forme(self, forme: Element) -> bool:
        """Vrai si la partie porte une autre forme que celle-ci et son double de repli."""
        bloc: Element = forme
        courant = self.parents.get(forme)
        while courant is not None and courant.tag != balise("p"):
            if courant.tag == f"{_MC}AlternateContent":
                bloc = courant
            courant = self.parents.get(courant)
        siennes = [e for e in bloc.iter() if e.tag in _FORMES]
        if len(siennes) < len(self.formes):
            return True
        return sum(1 for e in siennes if e.tag == forme.tag) > 1


def _empiler(poses: list[Teinte], dessous: list[Teinte]) -> list[Teinte]:
    fonds: list[Teinte] = []
    for pose in poses:
        for fond in dessous if pose is Fond.TRANSPARENT else [pose]:
            if fond not in fonds:
                fonds.append(fond)
    return fonds


class MiseParagraphe:
    """La mise en forme des passages d'un paragraphe."""

    def __init__(self, partie: MisePartie, paragraphe: Element) -> None:
        self.partie = partie
        self.mise = partie.mise
        ppr = paragraphe.find(balise("pPr"))
        nom = val(ppr.find(balise("pStyle"))) if ppr is not None else None
        self.style = self.mise.styles.style("paragraph", nom)
        self.style_par_defaut = self.style is self.mise.styles.style("paragraph", None)
        contenant = partie._contenant(paragraphe)
        self.cellule = (
            partie._cellule(contenant)
            if contenant is not None and contenant.tag == balise("tc")
            else None
        )
        self.fonds = partie._fonds_contenant(paragraphe)
        trame = ppr.find(balise("shd")) if ppr is not None else None
        if trame is None:
            trame = self.style.propriete("pPr", "shd")
        poses: list[Element | None] = [trame]
        if trame is None and self.cellule is not None:
            poses = self.cellule.candidats("pPr", "shd")
        self.fonds = _empiler([self._trame(e) for e in poses], self.fonds)

    def _trame(self, element: Element | None) -> Teinte:
        return self.mise.palette.trame(element) if element is not None else Fond.TRANSPARENT

    def passage(self, run: Element) -> MisePassage:
        return MisePassage(self, run.find(balise("rPr")))


class MisePassage:
    def __init__(self, paragraphe: MiseParagraphe, rpr: Element | None) -> None:
        self.paragraphe = paragraphe
        self.mise = paragraphe.mise
        self.rpr = rpr
        nom = val(rpr.find(balise("rStyle"))) if rpr is not None else None
        self.style = self.mise.styles.style("character", nom)

    def _direct(self, nom: str) -> Element | None:
        return self.rpr.find(balise(nom)) if self.rpr is not None else None

    def _candidats(self, nom: str) -> list[Element | None]:
        """Les valeurs possibles d'une propriete, None pour une propriete absente."""
        for element in (self._direct(nom), self.style.propriete("rPr", nom)):
            if element is not None:
                return [element]
        paragraphe = self.paragraphe
        propre = paragraphe.style.propriete("rPr", nom)
        if propre is not None and not paragraphe.style_par_defaut:
            return [propre]
        tableau = paragraphe.cellule.candidats("rPr", nom) if paragraphe.cellule else [None]
        if propre is not None:
            # Word laisse parfois le style de tableau l'emporter sur le style par defaut
            return [propre, *(e for e in tableau if e is not None)]
        return [e if e is not None else self.mise.styles.par_defaut(nom) for e in tableau]

    def _bascule(self, nom: str) -> bool:
        """Une propriete a bascule : deux niveaux de style qui la portent s'annulent."""
        direct = self._direct(nom)
        if direct is not None:
            return actif(direct)
        if actif(self.mise.styles.par_defaut(nom)):
            return True
        etats = [
            actif(self.style.propriete("rPr", nom)),
            actif(self.paragraphe.style.propriete("rPr", nom)),
        ]
        if self.paragraphe.cellule:
            etats.append(all(actif(e) for e in self.paragraphe.cellule.candidats("rPr", nom)))
        return sum(etats) % 2 == 1

    def masque(self) -> bool:
        return self._bascule("vanish")

    def masque_web(self) -> bool:
        return all(actif(e) for e in self._candidats("webHidden"))

    def taille(self) -> float | None:
        """La plus grande taille possible, en points. None si rien ne la fixe."""
        complexe = any(all(actif(e) for e in self._candidats(n)) for n in ("rtl", "cs"))
        tailles = [points(e) for e in self._candidats("szCs" if complexe else "sz")]
        connues = [t for t in tailles if t is not None]
        return max(connues) if connues and len(connues) == len(tailles) else None

    def largeur(self) -> int | None:
        """La plus grande echelle horizontale possible des caracteres, en pour cent."""
        largeurs = [pourcentage(e) for e in self._candidats("w")]
        connues = [v for v in largeurs if v is not None]
        return max(connues) if connues and len(connues) == len(largeurs) else None

    def couleurs(self) -> list[Couleur | None]:
        """Les couleurs possibles du texte ; None quand elle est automatique."""
        return [
            self.mise.palette.lire(e, "val", "themeColor") if e is not None else None
            for e in self._candidats("color")
        ]

    def fonds(self) -> list[Teinte]:
        """Les fonds possibles derriere le texte : surlignage, trame, paragraphe, contenant."""
        trames = [self.paragraphe._trame(e) for e in self._candidats("shd")]
        fonds = _empiler(trames, self.paragraphe.fonds)
        poses: list[Teinte] = [
            hexa(_SURLIGNAGES.get(val(e) or "")) or Fond.TRANSPARENT
            for e in self._candidats("highlight")
        ]
        return _empiler(poses, fonds)
