"""Mise en forme des cellules Excel : polices, fonds et formats de nombre.

Une cellule nomme un style par son rang ; ce style designe une police, un fond
et un format. Le format peut tout changer a l'affichage sans toucher la valeur
stockee : « ;;; » n'affiche rien, « 0, » divise par mille, « "120 EUR" »
affiche 120 EUR quelle que soit la valeur.

Une couleur ou un fond qui ne peut pas etre etabli (motif, degrade, reference
inconnue) vaut INCONNU, et l'appelant ne conclut pas.
"""

from __future__ import annotations

import colorsys
import math
import operator
import re
from dataclasses import dataclass
from functools import lru_cache
from xml.etree.ElementTree import Element

from perlecta.detection._archive import nom_local
from perlecta.detection._docx_format import BLANC, NOIR, Fond, Palette, Teinte, hexa
from perlecta.detection._pdf import Couleur

# Les couleurs indexees par defaut, dans l'ordre du format ; 0 a 7 repetent 8 a 15.
_BASE = "000000 FFFFFF FF0000 00FF00 0000FF FFFF00 FF00FF 00FFFF"
_INDEXEES = (
    f"{_BASE} {_BASE} "
    "800000 008000 000080 808000 800080 008080 C0C0C0 808080 "
    "9999FF 993366 FFFFCC CCFFFF 660066 FF8080 0066CC CCCCFF "
    "000080 FF00FF FFFF00 00FFFF 800080 800000 008080 0000FF "
    "00CCFF CCFFFF CCFFCC FFFF99 99CCFF FF99CC CC99FF FFCC99 "
    "3366FF 33CCCC 99CC00 FFCC00 FF9900 FF6600 666699 969696 "
    "003366 339966 003300 333300 993300 993366 333399 333333"
).split()
_THEME = (
    *("light1", "dark1", "light2", "dark2"),
    *(f"accent{n}" for n in range(1, 7)),
    *("hyperlink", "followedHyperlink"),
)
_NOMMEES = {
    "black": "000000",
    "white": "FFFFFF",
    "red": "FF0000",
    "green": "00FF00",
    "blue": "0000FF",
    "yellow": "FFFF00",
    "magenta": "FF00FF",
    "cyan": "00FFFF",
}


def enfant(element: Element | None, nom: str) -> Element | None:
    """Le premier enfant de ce nom local, quel que soit l'espace de noms."""
    for candidat in element if element is not None else ():
        if nom_local(candidat.tag) == nom:
            return candidat
    return None


def enfants(element: Element | None, nom: str) -> list[Element]:
    return [e for e in (element if element is not None else ()) if nom_local(e.tag) == nom]


def entier(valeur: str | None, defaut: int = 0) -> int:
    """Un entier non negatif du document, borne ; le defaut s'il n'en est pas un."""
    if valeur is None or not valeur.isascii() or not valeur.isdigit() or len(valeur) > 9:
        return defaut
    return int(valeur)


def reel(valeur: str | None) -> float | None:
    try:
        nombre = float(valeur) if valeur is not None else math.nan
    except ValueError:
        return None
    return nombre if math.isfinite(nombre) else None


def vrai(valeur: str | None) -> bool:
    return valeur is not None and valeur.strip().lower() in {"1", "true", "on"}


@dataclass(frozen=True)
class Police:
    couleur: Teinte = NOIR
    taille: float | None = None


@dataclass(frozen=True)
class Style:
    police: Police = Police()
    fond: Teinte = Fond.TRANSPARENT
    format: str = ""


class Couleurs:
    def __init__(self, theme: Element | None, styles: Element | None) -> None:
        self.palette = Palette(theme, None)
        self.indexees = [hexa(c) for c in _INDEXEES]
        propres = enfant(enfant(styles, "colors"), "indexedColors")
        for rang, couleur in enumerate(enfants(propres, "rgbColor")[: len(self.indexees)]):
            self.indexees[rang] = hexa((couleur.get("rgb") or "")[-6:])

    def lire(self, element: Element | None) -> Teinte | None:
        """La couleur d'un element ; None si elle est absente ou automatique."""
        if element is None or vrai(element.get("auto")):
            return None
        couleur: Couleur | None = None
        if element.get("rgb") is not None:
            # le premier octet, l'opacite, est ignore par Excel
            couleur = hexa((element.get("rgb") or "")[-6:])
        elif element.get("theme") is not None:
            rang = entier(element.get("theme"), len(_THEME))
            couleur = self.palette.theme.get(_THEME[rang]) if rang < len(_THEME) else None
        elif element.get("indexed") is not None:
            rang = entier(element.get("indexed"), 65535)
            if rang >= 64:  # 64 et 65 : premier plan et fond du systeme
                return {64: NOIR, 65: BLANC}.get(rang)
            couleur = self.indexees[rang]
        else:
            return None
        if couleur is None:
            return Fond.INCONNU
        return _nuancer(couleur, reel(element.get("tint")) or 0.0)

    def police(self, element: Element | None) -> Police:
        """La police d'un style ou d'un passage : les deux ont les memes enfants."""
        taille = enfant(element, "sz")
        return Police(
            couleur=self.lire(enfant(element, "color")) or NOIR,
            taille=reel(taille.get("val")) if taille is not None else None,
        )

    def fond(self, element: Element | None) -> Teinte:
        if enfant(element, "gradientFill") is not None:
            return Fond.INCONNU
        motif = enfant(element, "patternFill")
        genre = (motif.get("patternType") if motif is not None else None) or "none"
        if genre == "none":
            return Fond.TRANSPARENT
        if genre != "solid":
            return Fond.INCONNU
        return self.lire(enfant(motif, "fgColor")) or Fond.INCONNU


def _nuancer(couleur: Couleur, nuance: float) -> Couleur:
    nuance = max(-1.0, min(1.0, nuance))
    if not nuance:
        return couleur
    teinte, lumiere, saturation = colorsys.rgb_to_hls(*couleur)
    lumiere = lumiere * (1 + nuance) if nuance < 0 else lumiere * (1 - nuance) + nuance
    return colorsys.hls_to_rgb(teinte, lumiere, saturation)


class Styles:
    def __init__(self, racine: Element | None, theme: Element | None) -> None:
        self.couleurs = Couleurs(theme, racine)
        polices = [self.couleurs.police(e) for e in enfants(enfant(racine, "fonts"), "font")]
        fonds = [self.couleurs.fond(e) for e in enfants(enfant(racine, "fills"), "fill")]
        formats = {
            entier(e.get("numFmtId"), -1): e.get("formatCode") or ""
            for e in enfants(enfant(racine, "numFmts"), "numFmt")
        }
        self.styles: list[Style] = []
        for xf in enfants(enfant(racine, "cellXfs"), "xf"):
            police, fond = entier(xf.get("fontId")), entier(xf.get("fillId"))
            self.styles.append(
                Style(
                    polices[police] if police < len(polices) else Police(),
                    fonds[fond] if fond < len(fonds) else Fond.TRANSPARENT,
                    formats.get(entier(xf.get("numFmtId")), ""),
                )
            )
        # les mises en forme conditionnelles qui changent une couleur
        self.colorantes = {
            rang
            for rang, dxf in enumerate(enfants(enfant(racine, "dxfs"), "dxf"))
            if enfant(dxf, "fill") is not None
            or enfant(enfant(dxf, "font"), "color") is not None
            or enfant(dxf, "numFmt") is not None
        }

    def style(self, rang: int) -> Style:
        return self.styles[rang] if rang < len(self.styles) else _ORDINAIRE

    def couleur_format(self, nom: str) -> Teinte | None:
        """La couleur imposee par un format : [White], [Color 2]."""
        if nom in _NOMMEES:
            return hexa(_NOMMEES[nom])
        rang = entier(nom.removeprefix("color").strip(), 0)
        return self.couleurs.indexees[rang + 7] if 1 <= rang <= 56 else None


_ORDINAIRE = Style()


# --- Formats de nombre --------------------------------------------------------

_JETON = re.compile(
    r'"(?P<cite>[^"]*)"?|\\(?P<echappe>.)|_.|\*.|\[(?P<crochet>[^\]]*)\]?'
    r"|(?P<general>general)|(?P<car>.)",
    re.IGNORECASE | re.DOTALL,
)
_CONDITION = re.compile(r"^(<=|>=|<>|<|>|=)\s*(-?\d{1,15}(?:\.\d{1,15})?)$")
_COMPARER = {
    "<": operator.lt,
    ">": operator.gt,
    "=": operator.eq,
    "<=": operator.le,
    ">=": operator.ge,
    "<>": operator.ne,
}
_ECHELLE = re.compile(r"[0#?],+(?![,0#?])")
_ACCOLE = re.compile(r"D,?[0#?]|[0#?][.,]?D")
_NOMBRE_ECRIT = re.compile(r"\d[\d\s.,\u00a0\u202f]*")
_SECTIONS_MAX = 4
_FORMAT_MAX = 1000

FORMAT_VIDE = "format_vide"
VALEUR_REMPLACEE = "valeur_remplacee"
VALEUR_BORNEE = "valeur_bornee"
ECHELLE = "echelle"
CHIFFRES_AJOUTES = "chiffres_ajoutes"


@dataclass(frozen=True)
class Section:
    litteral: str
    # le format sans ses textes : L pour un texte, D pour un chiffre ecrit en dur
    trame: str
    couleur: str
    condition: tuple[str, float] | None

    @property
    def montre(self) -> bool:
        """Vrai si la valeur elle-meme parait : chiffres, date, texte ou General."""
        return any(c in "0#?@GT" for c in self.trame)

    def remplie(self, valeur: float) -> bool:
        if self.condition is None:
            return True
        comparateur, borne = self.condition
        return bool(_COMPARER[comparateur](valeur, borne))


def _section(jetons: list[re.Match[str]]) -> Section:
    litteral: list[str] = []
    trame: list[str] = []
    couleur, condition = "", None

    def ecrire(texte: str) -> None:
        litteral.append(texte)
        trame.extend("D" if c.isdecimal() else "L" for c in texte)

    for jeton in jetons:
        cite = jeton["cite"] if jeton["cite"] is not None else jeton["echappe"]
        crochet, car = jeton["crochet"], jeton["car"]
        if cite is not None:
            ecrire(cite)
        elif crochet is not None:
            interieur = crochet.strip().lower()
            trouve = _CONDITION.match(interieur)
            if trouve:
                condition = (trouve.group(1), float(trouve.group(2)))
            elif crochet.startswith("$"):
                ecrire(crochet[1:].partition("-")[0])
            elif interieur in _NOMMEES or interieur.startswith("color"):
                couleur = interieur
            elif interieur and set(interieur) <= set("hms"):
                trame.append("T")
        elif jeton["general"]:
            trame.append("G")
        elif car is None:
            continue
        elif car in "0#?@,.%":
            trame.append(car)
        elif car.lower() in "ymdhsbge":
            trame.append("T")
        elif car.isdecimal() and "/" in trame:
            trame.append("L")  # denominateur d'une fraction : # ?/8
        elif car == "/":
            trame.append("/")
        else:
            ecrire(car)
    return Section("".join(litteral), "".join(trame), couleur, condition)


@lru_cache(maxsize=4096)
def sections(code: str) -> tuple[Section, ...]:
    groupes: list[list[re.Match[str]]] = [[]]
    for jeton in _JETON.finditer(code[:_FORMAT_MAX]):
        if jeton["car"] == ";":
            groupes.append([])
        else:
            groupes[-1].append(jeton)
    return tuple(_section(g) for g in groupes[:_SECTIONS_MAX])


def section_pour(code: str, valeur: float | None) -> Section | None:
    """La section qui affiche cette valeur, ou un texte si la valeur est nulle (None).

    None si le format ne change rien a l'affichage.
    """
    if not code:
        return None
    parts = sections(code)
    if valeur is None:
        if len(parts) == _SECTIONS_MAX:
            return parts[3]
        return parts[-1] if "@" in parts[-1].trame else None
    nombres = parts[:3]
    if any(p.condition for p in nombres):
        return next((p for p in nombres if p.remplie(valeur)), None)
    if len(nombres) == 1 or valeur > 0 or (valeur == 0 and len(nombres) == 2):
        return nombres[0]
    return nombres[1] if valeur < 0 else nombres[2]


def _memes_chiffres(ecrit: str, valeur: float) -> bool:
    voulus = f"{abs(valeur):.10f}".replace(".", "").strip("0")
    return "".join(c for c in ecrit if c.isdecimal()).strip("0") == voulus


def ecart_d_affichage(section: Section | None, valeur: float | None) -> str | None:
    """Ce que le format fait a la valeur : la taire, la remplacer, la reduire."""
    if section is None:
        return None
    if not section.montre:
        if not section.litteral.strip():
            # masquer les zeros est un reglage courant, et n'ote aucune information
            return None if valeur == 0 else FORMAT_VIDE
        if valeur is None:
            return VALEUR_REMPLACEE
        ecrits = _NOMBRE_ECRIT.findall(section.litteral)
        # « Oui » pour 1, « Niveau 2 » pour 2 : un libelle, pas une autre valeur
        if not ecrits or any(_memes_chiffres(e, valeur) for e in ecrits):
            return None
        if any(c in "<>≤≥" for c in section.litteral):
            return VALEUR_BORNEE
        return VALEUR_REMPLACEE
    if valeur is None or valeur == 0:
        return None
    if _ACCOLE.search(section.trame):
        return CHIFFRES_AJOUTES
    # une unite ecrite (k, M EUR) dit au lecteur que la valeur est reduite
    if _ECHELLE.search(section.trame) and not any(c.isalpha() for c in section.litteral):
        return ECHELLE
    return None
