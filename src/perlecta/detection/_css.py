"""Lecture d'une feuille de style, juste assez pour savoir ce qu'elle cache.

Rien n'est charge : une adresse reste une chaine, une regle @import est
ignoree. Les selecteurs lus sont les compositions de balises, classes et
identifiants reliees par la descendance ou la filiation. Les autres (attribut,
pseudo-classe, adjacence) sont ecartes : la regle ne s'applique pas, elle n'est
pas appliquee a tort.

Une condition @media se juge pour un ecran de bureau clair. Un courriel cache
couramment sur telephone un bloc qu'il montre sur ordinateur : l'appliquer sans
la lire signalerait du contenu que le lecteur voit.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from perlecta.detection._pdf import Couleur

LARGEUR_ECRAN = 1280.0
HAUTEUR_ECRAN = 800.0
TAILLE_RACINE = 16.0
_REGLES_MAX = 5000
_IMBRICATION_MAX = 32
_BORNE = 1e9

# --- Couleurs -----------------------------------------------------------------

# nom:rrvvbb, les noms de couleur de CSS
_TABLE_NOMS = """
aliceblue:f0f8ff antiquewhite:faebd7 aqua:00ffff aquamarine:7fffd4 azure:f0ffff beige:f5f5dc
bisque:ffe4c4 black:000000 blanchedalmond:ffebcd blue:0000ff blueviolet:8a2be2 brown:a52a2a
burlywood:deb887 cadetblue:5f9ea0 chartreuse:7fff00 chocolate:d2691e coral:ff7f50
cornflowerblue:6495ed cornsilk:fff8dc crimson:dc143c cyan:00ffff darkblue:00008b darkcyan:008b8b
darkgoldenrod:b8860b darkgray:a9a9a9 darkgreen:006400 darkgrey:a9a9a9 darkkhaki:bdb76b
darkmagenta:8b008b darkolivegreen:556b2f darkorange:ff8c00 darkorchid:9932cc darkred:8b0000
darksalmon:e9967a darkseagreen:8fbc8f darkslateblue:483d8b darkslategray:2f4f4f
darkslategrey:2f4f4f darkturquoise:00ced1 darkviolet:9400d3 deeppink:ff1493 deepskyblue:00bfff
dimgray:696969 dimgrey:696969 dodgerblue:1e90ff firebrick:b22222 floralwhite:fffaf0
forestgreen:228b22 fuchsia:ff00ff gainsboro:dcdcdc ghostwhite:f8f8ff gold:ffd700
goldenrod:daa520 gray:808080 green:008000 greenyellow:adff2f grey:808080 honeydew:f0fff0
hotpink:ff69b4 indianred:cd5c5c indigo:4b0082 ivory:fffff0 khaki:f0e68c lavender:e6e6fa
lavenderblush:fff0f5 lawngreen:7cfc00 lemonchiffon:fffacd lightblue:add8e6 lightcoral:f08080
lightcyan:e0ffff lightgoldenrodyellow:fafad2 lightgray:d3d3d3 lightgreen:90ee90 lightgrey:d3d3d3
lightpink:ffb6c1 lightsalmon:ffa07a lightseagreen:20b2aa lightskyblue:87cefa
lightslategray:778899 lightslategrey:778899 lightsteelblue:b0c4de lightyellow:ffffe0 lime:00ff00
limegreen:32cd32 linen:faf0e6 magenta:ff00ff maroon:800000 mediumaquamarine:66cdaa
mediumblue:0000cd mediumorchid:ba55d3 mediumpurple:9370db mediumseagreen:3cb371
mediumslateblue:7b68ee mediumspringgreen:00fa9a mediumturquoise:48d1cc mediumvioletred:c71585
midnightblue:191970 mintcream:f5fffa mistyrose:ffe4e1 moccasin:ffe4b5 navajowhite:ffdead
navy:000080 oldlace:fdf5e6 olive:808000 olivedrab:6b8e23 orange:ffa500 orangered:ff4500
orchid:da70d6 palegoldenrod:eee8aa palegreen:98fb98 paleturquoise:afeeee palevioletred:db7093
papayawhip:ffefd5 peachpuff:ffdab9 peru:cd853f pink:ffc0cb plum:dda0dd powderblue:b0e0e6
purple:800080 rebeccapurple:663399 red:ff0000 rosybrown:bc8f8f royalblue:4169e1
saddlebrown:8b4513 salmon:fa8072 sandybrown:f4a460 seagreen:2e8b57 seashell:fff5ee sienna:a0522d
silver:c0c0c0 skyblue:87ceeb slateblue:6a5acd slategray:708090 slategrey:708090 snow:fffafa
springgreen:00ff7f steelblue:4682b4 tan:d2b48c teal:008080 thistle:d8bfd8 tomato:ff6347
turquoise:40e0d0 violet:ee82ee wheat:f5deb3 white:ffffff whitesmoke:f5f5f5 yellow:ffff00
yellowgreen:9acd32
"""
_NOMS = dict(re.findall(r"(\w+):(\w{6})", _TABLE_NOMS))
_HEX = re.compile(r"#([0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})\b")
_FONCTION_COULEUR = re.compile(r"\b(rgb|hsl)a?\(([^()]*)\)")
_ADRESSE = re.compile(r"url\([^)]*\)")

# Une couleur et son opacite, de 0 a 1.
CouleurAlpha = tuple[Couleur, float]


def _hexa(chiffres: str) -> CouleurAlpha:
    if len(chiffres) <= 4:
        chiffres = "".join(c * 2 for c in chiffres)
    canaux = [int(chiffres[i : i + 2], 16) / 255.0 for i in range(0, len(chiffres), 2)]
    return (canaux[0], canaux[1], canaux[2]), canaux[3] if len(canaux) > 3 else 1.0


def _part(texte: str, plein: float) -> float | None:
    """Un nombre ou un pourcentage, ramene entre 0 et 1."""
    texte = texte.strip()
    try:
        valeur = float(texte[:-1]) / 100.0 if texte.endswith("%") else float(texte) / plein
    except ValueError:
        return 0.0 if texte == "none" else None
    return min(1.0, max(0.0, valeur)) if math.isfinite(valeur) else None


def _teinte(texte: str) -> float | None:
    try:
        valeur = float(texte.strip().removesuffix("deg"))
    except ValueError:
        return None
    return (valeur % 360.0) / 360.0 if math.isfinite(valeur) else None


def _fonction_couleur(nom: str, arguments: str) -> CouleurAlpha | None:
    import colorsys

    morceaux = [m for m in re.split(r"[\s,/]+", arguments.strip()) if m]
    if len(morceaux) not in (3, 4):
        return None
    alpha = _part(morceaux[3], 1.0) if len(morceaux) == 4 else 1.0
    if nom == "rgb":
        a, b, c = (_part(m, 255.0) for m in morceaux[:3])
    else:
        a, b, c = _teinte(morceaux[0]), _part(morceaux[1], 100.0), _part(morceaux[2], 100.0)
    if a is None or b is None or c is None or alpha is None:
        return None
    return ((a, b, c) if nom == "rgb" else colorsys.hls_to_rgb(a, c, b)), alpha


def couleur_alpha_css(valeur: str | None) -> CouleurAlpha | None:
    """Premiere couleur lisible d'une valeur CSS et son opacite, None s'il n'y en a pas."""
    if not valeur:
        return None
    valeur = _ADRESSE.sub(" ", valeur.strip().lower())
    m = _HEX.search(valeur)
    if m:
        return _hexa(m.group(1))
    m = _FONCTION_COULEUR.search(valeur)
    if m:
        return _fonction_couleur(m.group(1), m.group(2))
    for mot in re.findall(r"[a-z]+", valeur):
        if mot in _NOMS:
            return _hexa(_NOMS[mot])
    return None


def couleur_css(valeur: str | None) -> Couleur | None:
    """Couleur d'une valeur CSS, None si elle n'est pas lisible. 'transparent' rend None."""
    lue = couleur_alpha_css(valeur)
    return lue[0] if lue is not None else None


# --- Longueurs ----------------------------------------------------------------

_LONGUEUR = re.compile(r"([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)\s*([a-z]+|%)?")
_UNITES = {
    "px": 1.0,
    "pt": 96.0 / 72.0,
    "pc": 16.0,
    "in": 96.0,
    "cm": 96.0 / 2.54,
    "mm": 9.6 / 2.54,
    "q": 2.4 / 2.54,
    "rem": TAILLE_RACINE,
    "vw": LARGEUR_ECRAN / 100.0,
    "vh": HAUTEUR_ECRAN / 100.0,
    "vmin": HAUTEUR_ECRAN / 100.0,
    "vmax": LARGEUR_ECRAN / 100.0,
}


def longueur(
    valeur: str | None, em: float = TAILLE_RACINE, plein: float | None = None
) -> float | None:
    """Une longueur CSS en pixels, None si elle ne se lit pas. `plein` vaut 100 %."""
    m = _LONGUEUR.fullmatch(valeur.strip()) if valeur else None
    if m is None:
        return None
    nombre, unite = float(m.group(1)), m.group(2) or "px"
    if unite == "%":
        facteur = plein / 100.0 if plein is not None else None
    elif unite in {"em", "ex", "ch"}:
        facteur = em if unite == "em" else em / 2.0
    else:
        facteur = _UNITES.get(unite)
    if facteur is None:
        # zero vaut zero dans toutes les unites
        return 0.0 if nombre == 0.0 else None
    return min(_BORNE, max(-_BORNE, nombre * facteur))


# --- Declarations -------------------------------------------------------------

_COMMENTAIRE = re.compile(r"/\*.*?(?:\*/|\Z)", re.DOTALL)
_ECHAPPEMENT = re.compile(r"\\(?:([0-9a-fA-F]{1,6})\s?|([^\n]))")
_IMPORTANT = re.compile(r"!\s*important")
_PREFIXE = re.compile(r"^-(?:webkit|moz|ms|o)-")


def _sans_echappement(texte: str) -> str:
    """Ecrit en clair les echappements CSS : \\64 isplay se lit display."""

    def clair(m: re.Match[str]) -> str:
        if m.group(1) is None:
            return m.group(2)
        point = int(m.group(1), 16)
        return chr(point) if 0 < point < 0x110000 else "\ufffd"

    return _ECHAPPEMENT.sub(clair, texte) if "\\" in texte else texte


def _developper(cle: str, valeur: str) -> list[tuple[str, str]]:
    """Ecrit une propriete raccourcie sous la forme longue que lit l'analyse."""
    if cle == "background":
        return [("background-color", valeur)]
    if cle == "font":
        for mot in valeur.split():
            taille = mot.split("/", 1)[0]
            m = _LONGUEUR.fullmatch(taille)
            # un nombre sans unite est une graisse, sauf zero
            if m and (m.group(2) or float(m.group(1)) == 0.0):
                return [("font-size", taille)]
        return []
    if cle == "margin":
        cotes = valeur.split()
        if not cotes:
            return []
        gauche = cotes[3] if len(cotes) == 4 else cotes[1] if len(cotes) > 1 else cotes[0]
        return [("margin-top", cotes[0]), ("margin-left", gauche)]
    if cle in {"overflow-x", "overflow-y"}:
        return [("overflow", valeur)] if valeur in {"hidden", "clip"} else []
    return [(cle, valeur)]


Declaration = tuple[str, str, bool]


def declarations_css(texte: str) -> list[Declaration]:
    """Les declarations d'un bloc, dans l'ordre : propriete, valeur, priorite."""
    resultat: list[Declaration] = []
    for morceau in _COMMENTAIRE.sub("", texte).split(";"):
        if ":" not in morceau:
            continue
        cle, valeur = _sans_echappement(morceau).split(":", 1)
        valeur = valeur.strip().lower()
        prioritaire = _IMPORTANT.search(valeur) is not None
        valeur = _IMPORTANT.sub("", valeur).strip()
        cle = _PREFIXE.sub("", cle.strip().lower())
        resultat.extend((c, v, prioritaire) for c, v in _developper(cle, valeur))
    return resultat


# --- Selecteurs ---------------------------------------------------------------

_COMPOSE = re.compile(r"(\*|[a-zA-Z][\w-]*)?((?:[.#][\w-]+)*)")


@dataclass(frozen=True)
class Compose:
    """Ce qu'un selecteur demande a un seul element."""

    balise: str | None
    classes: frozenset[str]
    identifiants: frozenset[str]

    def convient(self, balise: str, classes: frozenset[str], identifiant: str | None) -> bool:
        return (
            (self.balise is None or self.balise == balise)
            and self.classes <= classes
            and all(i == identifiant for i in self.identifiants)
        )


@dataclass(frozen=True)
class Regle:
    cible: Compose
    # de la cible vers la racine : (vrai si parent direct, element attendu)
    ancetres: tuple[tuple[bool, Compose], ...]
    rang: tuple[int, int, int, int]
    declarations: list[Declaration]


def _compose(texte: str) -> Compose | None:
    m = _COMPOSE.fullmatch(texte)
    if m is None or not texte:
        return None
    balise = m.group(1).lower() if m.group(1) and m.group(1) != "*" else None
    marques = re.findall(r"([.#])([\w-]+)", m.group(2))
    return Compose(
        balise,
        frozenset(nom for signe, nom in marques if signe == "."),
        frozenset(nom for signe, nom in marques if signe == "#"),
    )


def _selecteur(
    texte: str,
) -> tuple[Compose, tuple[tuple[bool, Compose], ...], tuple[int, int, int]] | None:
    composes: list[Compose] = []
    directs: list[bool] = []
    direct = False
    for mot in _sans_echappement(texte).replace(">", " > ").split():
        if mot == ">":
            if direct or not composes:
                return None
            direct = True
            continue
        compose = _compose(mot)
        if compose is None:
            return None
        composes.append(compose)
        directs.append(direct)
        direct = False
    if not composes or direct:
        return None
    ancetres = tuple((directs[i + 1], composes[i]) for i in range(len(composes) - 2, -1, -1))
    poids = (
        sum(len(c.identifiants) for c in composes),
        sum(len(c.classes) for c in composes),
        sum(c.balise is not None for c in composes),
    )
    return composes[-1], ancetres, poids


# --- Feuille ------------------------------------------------------------------

_CONDITION = re.compile(r"\(\s*([\w-]+)\s*:\s*([^()]+)\)")
_INTERVALLE = re.compile(r"\(\s*(width|height)\s*([<>])=?\s*([^()<>]+)\)")
_CHAINE = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")


def _requete(texte: str) -> bool:
    mots = texte.split()
    negation = bool(mots) and mots[0] == "not"
    support = next((m for m in mots if m not in {"not", "only"}), "")
    vraie = support not in {"print", "speech", "tty", "tv", "projection", "handheld", "aural"}
    ecran = {"width": LARGEUR_ECRAN, "height": HAUTEUR_ECRAN}
    for nom, valeur in _CONDITION.findall(texte):
        valeur = valeur.strip()
        borne, _, dimension = nom.replace("-device", "").partition("-")
        mesure = longueur(valeur)
        if dimension in ecran and mesure is not None:
            if borne == "min":
                vraie = vraie and ecran[dimension] >= mesure
            elif borne == "max":
                vraie = vraie and ecran[dimension] <= mesure
        elif nom == "prefers-color-scheme":
            vraie = vraie and valeur == "light"
        elif nom == "prefers-reduced-motion":
            vraie = vraie and valeur == "no-preference"
        elif nom == "orientation":
            vraie = vraie and valeur == "landscape"
    for dimension, signe, valeur in _INTERVALLE.findall(texte):
        mesure = longueur(valeur)
        if mesure is not None:
            vraie = vraie and (ecran[dimension] < mesure) == (signe == "<")
    return vraie != negation


def media_active(requetes: str | None) -> bool:
    """Vrai si la condition vaut pour un ecran de bureau. Une condition inconnue vaut."""
    if not requetes or not requetes.strip():
        return True
    return any(_requete(r.strip()) for r in requetes.lower().split(","))


def _bloc_actif(prelude: str) -> bool:
    nom = prelude[1:].split("(", 1)[0].split(None, 1)[0].lower() if len(prelude) > 1 else ""
    if nom == "media":
        return media_active(prelude[len("@media") :])
    return nom in {"supports", "layer", "container", "document", "scope"}


@dataclass
class Feuille:
    """Les regles d'un document, rangees par ce que demande leur cible."""

    nombre: int = 0
    tronquee: bool = False
    _par_cle: dict[str, list[Regle]] = field(default_factory=dict)

    def _ajouter(self, selecteurs: str, corps: str) -> None:
        declarations = declarations_css(corps)
        if not declarations:
            return
        for texte in selecteurs.split(","):
            if self.nombre >= _REGLES_MAX:
                self.tronquee = True
                return
            lu = _selecteur(texte)
            if lu is None:
                continue
            cible, ancetres, poids = lu
            self.nombre += 1
            regle = Regle(cible, ancetres, (*poids, self.nombre), declarations)
            if cible.identifiants:
                cle = "#" + min(cible.identifiants)
            elif cible.classes:
                cle = "." + min(cible.classes)
            else:
                cle = cible.balise or "*"
            self._par_cle.setdefault(cle, []).append(regle)

    def lire(self, texte: str) -> None:
        """Ajoute les regles d'un texte de style, blocs conditionnels compris."""
        texte = _COMMENTAIRE.sub(" ", texte)
        for marque in ("<!--", "-->", "<![CDATA[", "]]>"):
            texte = texte.replace(marque, " ")
        texte = _CHAINE.sub('""', texte)
        # chaque bloc ouvert : son selecteur, None pour une regle @, et s'il s'applique
        pile: list[tuple[str | None, bool, list[str]]] = []
        debut = 0
        for m in re.finditer(r"[{};]", texte):
            morceau = texte[debut : m.start()]
            debut = m.end()
            if m.group() == "{":
                if len(pile) >= _IMBRICATION_MAX:
                    self.tronquee = True
                    return
                prelude = morceau.strip()
                actif = all(p[0] is None and p[1] for p in pile)
                if prelude.startswith("@"):
                    pile.append((None, actif and _bloc_actif(prelude), []))
                else:
                    pile.append((prelude, actif, []))
            elif m.group() == ";":
                if pile:
                    pile[-1][2].append(morceau)
            elif pile:
                selecteurs, actif, corps = pile.pop()
                if selecteurs is not None and actif:
                    self._ajouter(selecteurs, ";".join([*corps, morceau]))

    def candidates(
        self, balise: str, classes: frozenset[str], identifiant: str | None
    ) -> list[Regle]:
        """Les regles dont la cible convient a cet element, ancetres non verifies."""
        cles = ["*", balise, *("." + c for c in classes)]
        if identifiant is not None:
            cles.append("#" + identifiant)
        return [
            regle
            for cle in cles
            for regle in self._par_cle.get(cle, ())
            if regle.cible.convient(balise, classes, identifiant)
        ]
