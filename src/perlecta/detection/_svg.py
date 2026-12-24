"""Ou tombe un texte dans une image SVG, et a quelle taille il s'affiche.

Une image SVG a son propre repere : une police de 1 y est lisible si la vue ne
fait que 10 de large, et une grande translation y est courante. La position et
la taille se jugent donc apres transformation, par rapport a la vue.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

from perlecta.detection._css import HAUTEUR_ECRAN, LARGEUR_ECRAN, longueur

# Attributs de presentation : ils valent une declaration, plus faible que toute regle.
ATTRIBUTS_STYLE = (
    "clip-path", "display", "fill", "fill-opacity", "font-size", "opacity", "stroke",
    "transform", "visibility",
)  # fmt: skip
PORTE_TEXTE = frozenset({"text", "tspan", "textpath", "tref"})
# Contenu defini sans etre dessine, sauf si un <use> l'appelle.
HORS_RENDU = frozenset({"defs", "symbol"})
# Servent de decoupe ou de motif quand une forme les appelle par url(#identifiant) : un
# texte y est visible en creux, et sa couleur n'y dit rien.
SURFACES = frozenset({"clippath", "marker", "mask", "pattern"})
FORMES = frozenset({"circle", "ellipse", "image", "path", "polygon", "polyline", "rect", "use"})
# Descriptions de l'image : lues par une aide technique, montrees en infobulle.
DESCRIPTIONS = frozenset({"title", "desc", "metadata"})

Matrice = tuple[float, float, float, float, float, float]
_IDENTITE: Matrice = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_TRANSFORMATION = re.compile(r"(matrix|translate|scale|rotate|skewx|skewy)\s*\(([^()]*)\)")
_NOMBRE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?")
_BORNE = 1e9


def _composer(m: Matrice, n: Matrice) -> Matrice:
    a, b, c, d, e, f = m
    g, h, i, j, k, o = n
    produit = (
        a * g + c * h,
        b * g + d * h,
        a * i + c * j,
        b * i + d * j,
        a * k + c * o + e,
        b * k + d * o + f,
    )
    bornes = [min(_BORNE, max(-_BORNE, v)) if math.isfinite(v) else _BORNE for v in produit]
    return bornes[0], bornes[1], bornes[2], bornes[3], bornes[4], bornes[5]


def _lire_transformation(texte: str) -> Matrice:
    matrice = _IDENTITE
    for nom, arguments in _TRANSFORMATION.findall(texte.lower()):
        v = [float(n) for n in _NOMBRE.findall(arguments)]
        if not v:
            continue
        suivante = _IDENTITE
        if nom == "matrix" and len(v) == 6:
            suivante = (v[0], v[1], v[2], v[3], v[4], v[5])
        elif nom == "translate":
            suivante = (1.0, 0.0, 0.0, 1.0, v[0], v[1] if len(v) > 1 else 0.0)
        elif nom == "scale":
            suivante = (v[0], 0.0, 0.0, v[1] if len(v) > 1 else v[0], 0.0, 0.0)
        elif nom == "rotate" and math.isfinite(v[0]):
            cosinus, sinus = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            suivante = (cosinus, sinus, -sinus, cosinus, 0.0, 0.0)
            if len(v) == 3:
                suivante = _composer((1.0, 0.0, 0.0, 1.0, v[1], v[2]), suivante)
                suivante = _composer(suivante, (1.0, 0.0, 0.0, 1.0, -v[1], -v[2]))
        matrice = _composer(matrice, suivante)
    return matrice


@dataclass(frozen=True)
class Repere:
    """La vue de l'image, la transformation courante et la position du texte."""

    vue: tuple[float, float, float, float]
    pixels_par_unite: float
    matrice: Matrice = _IDENTITE
    x: float = 0.0
    y: float = 0.0

    def descendre(self, balise: str, attributs: dict[str, str | None], transform: str) -> Repere:
        matrice = self.matrice
        if transform:
            matrice = _composer(matrice, _lire_transformation(transform))
        x, y = self.x, self.y
        if balise in PORTE_TEXTE:
            for cle in ("x", "y"):
                # x peut lister une position par caractere : la premiere suffit
                valeurs = (attributs.get(cle) or "").replace(",", " ").split()
                plein = self.vue[2] if cle == "x" else self.vue[3]
                lue = longueur(valeurs[0].lower(), plein=plein) if valeurs else None
                ecarts = (attributs.get("d" + cle) or "").replace(",", " ").split()
                ecart = (longueur(ecarts[0].lower(), plein=plein) if ecarts else None) or 0.0
                if cle == "x":
                    x = (x if lue is None else lue) + ecart
                else:
                    y = (y if lue is None else lue) + ecart
        return replace(self, matrice=matrice, x=x, y=y)

    def taille(self, police: float) -> float:
        a, b, c, d, _, _ = self.matrice
        return police * math.sqrt(abs(a * d - b * c)) * self.pixels_par_unite

    @property
    def hors_image(self) -> bool:
        """Vrai si le texte commence a plus d'une vue entiere du bord de l'image."""
        a, b, c, d, e, f = self.matrice
        x, y = a * self.x + c * self.y + e, b * self.x + d * self.y + f
        gauche, haut, largeur, hauteur = self.vue
        return not (
            gauche - largeur <= x <= gauche + 2 * largeur
            and haut - hauteur <= y <= haut + 2 * hauteur
        )


def repere_racine(attributs: dict[str, str | None]) -> Repere:
    # l'analyseur HTML met les noms d'attribut en minuscules : viewBox devient viewbox
    largeur = longueur((attributs.get("width") or "").lower(), plein=LARGEUR_ECRAN)
    hauteur = longueur((attributs.get("height") or "").lower(), plein=HAUTEUR_ECRAN)
    largeur = LARGEUR_ECRAN if largeur is None else max(0.0, largeur)
    hauteur = HAUTEUR_ECRAN if hauteur is None else max(0.0, hauteur)
    # une image sans surface n'affiche rien, quelle que soit sa vue
    visible = largeur > 0.0 and hauteur > 0.0
    vue = [float(n) for n in _NOMBRE.findall(attributs.get("viewbox") or "")]
    if len(vue) == 4 and vue[2] > 0.0 and vue[3] > 0.0 and all(map(math.isfinite, vue)):
        return Repere((vue[0], vue[1], vue[2], vue[3]), largeur / vue[2] if visible else 0.0)
    return Repere((0.0, 0.0, largeur, hauteur), 1.0 if visible else 0.0)
