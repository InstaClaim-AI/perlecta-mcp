"""Analyse d'un HTML sans l'executer et sans resoudre aucune ressource.

Le document est parcouru deux fois avec l'analyseur de la bibliotheque
standard : une fois pour ses feuilles de style internes, qui valent pour tout
le document ou qu'elles soient ecrites, une fois pour son texte. Aucun script
n'est evalue, aucune feuille externe ni image n'est chargee : une adresse
distante reste une chaine.

Certaines proprietes cachent un element et tout ce qu'il contient (display,
opacite, rognage, position). D'autres se transmettent mais se retablissent plus
bas (taille, couleur, visibilite, retrait) : un gabarit de courriel met
couramment une taille nulle sur une cellule et la vraie taille sur le bloc
qu'elle contient. Elles sont donc evaluees la ou se trouve le texte.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser

from perlecta.detection._css import (
    HAUTEUR_ECRAN,
    LARGEUR_ECRAN,
    TAILLE_RACINE,
    CouleurAlpha,
    Feuille,
    Regle,
    couleur_alpha_css,
    couleur_css,
    declarations_css,
    longueur,
    media_active,
)
from perlecta.detection._pdf import BLANC, Couleur, distance
from perlecta.detection._svg import (
    ATTRIBUTS_STYLE,
    DESCRIPTIONS,
    FORMES,
    HORS_RENDU,
    PORTE_TEXTE,
    SURFACES,
    Repere,
    repere_racine,
)
from perlecta.reglage import Corpus

__all__ = ["BlocMasque", "SeuilsHtml", "blocs_masques", "couleur_css", "lire_html"]

_VIDES = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}  # fmt: skip
# Leur contenu n'est pas du texte de la page.
_SANS_TEXTE = {"script", "style", "head", "title", "template"}
_EN_BLOC = {
    "address", "article", "blockquote", "br", "dd", "div", "dt", "h1", "h2", "h3", "h4",
    "h5", "h6", "hr", "li", "p", "section", "table", "td", "th", "tr",
}  # fmt: skip
# Un element dont la fin est facultative : ce qui le ferme, ce qui arrete la recherche.
_FERME_P = {
    "address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset", "figure",
    "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "main", "menu", "nav",
    "ol", "p", "pre", "section", "table", "ul",
}  # fmt: skip
_LIMITES = {"table", "td", "th", "caption", "button", "object", "svg", "foreignobject", "html"}
_FIN_IMPLICITE: tuple[tuple[set[str], set[str], set[str]], ...] = (
    (_FERME_P, {"p"}, _LIMITES),
    ({"li"}, {"li"}, _LIMITES | {"ul", "ol", "menu"}),
    ({"dt", "dd"}, {"dt", "dd"}, _LIMITES | {"dl"}),
    ({"option", "optgroup"}, {"option"}, _LIMITES | {"select", "datalist"}),
    ({"td", "th", "tr", "tbody", "tfoot", "thead"}, {"td", "th"}, {"table", "tr", "svg"}),
    ({"tr", "tbody", "tfoot", "thead"}, {"tr"}, {"table", "svg"}),
)
_REFERENCE = re.compile(r"url\(\s*[\"']?#([^)\"'\s]{1,200})")
_ENTITE = re.compile(r"&[\w.-]+;")
_NOEUDS_MAX = 200_000
# Pas de recherche parmi les ancetres, pour tout le document : un selecteur
# descendant sur un document tres imbrique coute sinon un temps quadratique.
_PAS_MAX = 5_000_000

# Procedes qui servent aussi, tous les jours, a donner un libelle aux lecteurs
# d'ecran : le texte y est cache a l'oeil sans intention de dissimuler.
PROCEDES_ACCESSIBILITE = frozenset({"rognage", "hors_ecran", "retrait_negatif"})

_TAILLES_NOMMEES = {
    "xx-small": 9.0,
    "x-small": 10.0,
    "small": 13.0,
    "medium": 16.0,
    "large": 18.0,
    "x-large": 24.0,
    "xx-large": 32.0,
}


@dataclass(frozen=True)
class SeuilsHtml:
    couleur: float
    opacite: float
    taille: float
    echelle: float
    hors_ecran: float
    hors_ecran_droite: float
    marge: float

    @classmethod
    def depuis(cls, corpus: Corpus) -> SeuilsHtml:
        return cls(
            couleur=corpus.seuil("distance_couleur_fond_max"),
            opacite=corpus.seuil("css_opacite_max"),
            taille=corpus.seuil("css_taille_police_px_max"),
            echelle=corpus.seuil("css_echelle_max"),
            hors_ecran=corpus.seuil("css_hors_ecran_px_min"),
            hors_ecran_droite=corpus.seuil("css_hors_ecran_droite_px_min"),
            marge=corpus.seuil("css_marge_negative_px_min"),
        )


@dataclass(frozen=True)
class Constat:
    """Le procede qui cache un texte, avec la valeur mesuree et son seuil s'il y en a un."""

    procede: str
    valeur: float | None = None
    seuil: float | None = None


@dataclass
class BlocMasque:
    constat: Constat
    balise: str
    textes: list[str] = field(default_factory=list)

    @property
    def procede(self) -> str:
        return self.constat.procede

    @property
    def texte(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.textes)).strip()


@dataclass
class LectureHtml:
    blocs: list[BlocMasque]
    tronque: bool


@dataclass(frozen=True)
class _Noeud:
    balise: str
    classes: frozenset[str] = frozenset()
    identifiant: str | None = None
    # ce qui cache l'element et tout son contenu
    ferme: Constat | None = None
    # ce qui se transmet et peut etre retabli plus bas
    opacite: float = 1.0
    visible: bool = True
    taille: float = TAILLE_RACINE
    retrait: float = 0.0
    couleur: CouleurAlpha | None = None
    fond: Couleur = BLANC
    texte_en_fond: bool = False
    # position dans une image SVG, None hors d'une image
    svg: Repere | None = None
    svg_texte: bool = False
    trait: bool = False
    description: bool = False
    decoupe: bool = False
    constat: Constat | None = None
    bloc: int | None = None


_RACINE = _Noeud("")


# --- Geometrie ----------------------------------------------------------------


def _arguments(valeur: str, fonction: str) -> list[str] | None:
    m = re.search(r"(?<![\w-])" + fonction + r"\(([^()]*)\)", valeur)
    return [a for a in re.split(r"[\s,]+", m.group(1).strip()) if a] if m else None


def _nombre(texte: str) -> float | None:
    try:
        return float(texte[:-1]) / 100.0 if texte.endswith("%") else float(texte)
    except ValueError:
        return None


def _rogne(decl: dict[str, str]) -> bool:
    """Vrai si la zone de rognage ne laisse rien voir."""
    if decl.get("position") in {"absolute", "fixed"}:
        rect = _arguments(decl.get("clip", ""), "rect")
        if rect is not None and len(rect) == 4:
            haut, droite, bas, gauche = (longueur(c) for c in rect)
            if haut is not None and bas is not None and bas - haut <= 1.0:
                return True
            if gauche is not None and droite is not None and droite - gauche <= 1.0:
                return True
    trace = decl.get("clip-path", "")
    marges = _arguments(trace, "inset")
    if marges:
        marges = marges[: marges.index("round")] if "round" in marges else marges
        cotes = [longueur(m, plein=100.0) if m.endswith("%") else None for m in marges[:4]]
        if len(cotes) == 1:
            cotes *= 4
        elif len(cotes) == 2:
            cotes *= 2
        elif len(cotes) == 3:
            cotes.append(cotes[1])
        if len(cotes) == 4:
            verticale = (cotes[0] or 0.0) + (cotes[2] or 0.0)
            horizontale = (cotes[1] or 0.0) + (cotes[3] or 0.0)
            return verticale >= 100.0 or horizontale >= 100.0
    for forme in ("circle", "ellipse"):
        rayons = _arguments(trace, forme)
        if rayons and longueur(rayons[0]) == 0.0:
            return True
    m = re.search(r"polygon\(([^()]*)\)", trace)
    if m:
        points = [p.split() for p in m.group(1).split(",")]
        points = [p for p in points if len(p) == 2]
        # tous les sommets sur une meme ligne : la surface est nulle
        return bool(points) and (
            len({p[0] for p in points}) == 1 or len({p[1] for p in points}) == 1
        )
    return False


def _boite(decl: dict[str, str]) -> Constat | None:
    """Boite sans surface dont le contenu qui deborde est cache."""
    if decl.get("overflow") not in {"hidden", "clip"}:
        return None
    reduite = False
    for procede, dimension in (("preentete", "height"), ("largeur_nulle", "width")):
        minimum = longueur(decl.get("min-" + dimension), plein=LARGEUR_ECRAN)
        if minimum is not None and minimum > 1.0:
            continue
        for cle in ("max-" + dimension, dimension):
            mesure = longueur(decl.get(cle), plein=LARGEUR_ECRAN)
            if mesure is None:
                continue
            if mesure <= 0.0:
                return Constat(procede)
            reduite = reduite or mesure <= 1.0
    return Constat("rognage") if reduite else None


def _echelle(decl: dict[str, str]) -> float | None:
    """Le plus petit facteur d'echelle applique, None s'il n'y en a pas."""
    facteurs: list[float | None] = []
    transformation = decl.get("transform", "")
    for fonction in ("scale", "scalex", "scaley", "scale3d"):
        arguments = _arguments(transformation, fonction)
        if arguments:
            facteurs += [_nombre(a) for a in arguments[:2]]
    matrice = _arguments(transformation, "matrix")
    if matrice and len(matrice) == 6:
        a, b, c, d = (_nombre(v) for v in matrice[:4])
        if a is not None and b is not None and c is not None and d is not None:
            facteurs.append(abs(a * d - b * c))
    if "scale" in decl:
        facteurs += [_nombre(v) for v in decl["scale"].split()[:2]]
    lus = [abs(f) for f in facteurs if f is not None]
    return min(lus) if lus else None


def _deplacement(decl: dict[str, str], seuils: SeuilsHtml, em: float) -> Constat | None:
    """Element pousse hors de l'ecran, par sa position, une marge ou une translation."""
    marges = {cote: longueur(decl.get("margin-" + cote), em) or 0.0 for cote in ("left", "top")}
    positionne = decl.get("position") in {"absolute", "fixed", "relative"}
    if positionne:
        axes = (("left", "right", LARGEUR_ECRAN), ("top", "bottom", HAUTEUR_ECRAN))
        for debut, fin, plein in axes:
            avant = longueur(decl.get(debut), em, plein)
            if avant is not None:
                # left:50% et margin-left:-480px centrent un bloc : les deux s'ajoutent
                decalage = avant + marges[debut]
                if decalage <= -seuils.hors_ecran:
                    return Constat("hors_ecran", decalage, -seuils.hors_ecran)
                if debut == "left" and decalage >= seuils.hors_ecran_droite:
                    return Constat("hors_ecran", decalage, seuils.hors_ecran_droite)
            apres = longueur(decl.get(fin), em, plein)
            if avant is None and apres is not None and apres <= -seuils.hors_ecran:
                return Constat("hors_ecran", apres, -seuils.hors_ecran)
    for cote, marge in marges.items():
        if marge <= -seuils.marge and (not positionne or decl.get(cote) in {None, "auto"}):
            return Constat("hors_ecran", marge, -seuils.marge)
    transformation = decl.get("transform", "")
    for fonction in ("translate", "translatex", "translatey", "translate3d"):
        for argument in (_arguments(transformation, fonction) or [])[:2]:
            decalage_lu = longueur(argument, em)
            if decalage_lu is not None and decalage_lu <= -seuils.hors_ecran:
                return Constat("hors_ecran", decalage_lu, -seuils.hors_ecran)
    return None


def _taille(valeur: str | None, parent: float) -> float:
    if valeur is None or valeur in {"inherit", "unset"}:
        return parent
    if valeur in {"smaller", "larger"}:
        return parent / 1.2 if valeur == "smaller" else parent * 1.2
    lue = _TAILLES_NOMMEES.get(valeur)
    if lue is None:
        lue = longueur(valeur, parent, parent)
    # une taille qui ne se lit pas (calc, var) n'est pas tenue pour nulle
    return TAILLE_RACINE if lue is None else max(0.0, lue)


def _melange(dessus: CouleurAlpha, dessous: Couleur) -> Couleur:
    (r, v, b), a = dessus
    return (
        r * a + dessous[0] * (1.0 - a),
        v * a + dessous[1] * (1.0 - a),
        b * a + dessous[2] * (1.0 - a),
    )


# --- Parcours -----------------------------------------------------------------


def _prolonge(parent: Constat, enfant: Constat) -> bool:
    """Vrai si un texte cache dans un texte cache se rapporte sous le procede du parent."""
    if parent.procede == "svg_non_affiche":
        return enfant.procede == parent.procede
    return parent.procede not in PROCEDES_ACCESSIBILITE or enfant.procede in PROCEDES_ACCESSIBILITE


class _LecteurStyles(HTMLParser):
    """Premier passage : les feuilles de style internes, et rien d'autre."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.feuille = Feuille()
        self.symboles_utilises = False
        self._morceaux: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.rpartition(":")[2]
        if tag == "use":
            self.symboles_utilises = True
        if tag == "style":
            self._morceaux = [] if media_active(dict(attrs).get("media")) else None

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_data(self, data: str) -> None:
        if self._morceaux is not None:
            self._morceaux.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.rpartition(":")[2] == "style":
            self.terminer()

    def terminer(self) -> None:
        if self._morceaux is not None:
            self.feuille.lire("".join(self._morceaux))
            self._morceaux = None


class AnalyseurMasquage(HTMLParser):
    """Collecte les textes rendus invisibles par une regle de style ou un attribut."""

    def __init__(
        self,
        seuils: SeuilsHtml,
        feuille: Feuille,
        symboles_utilises: bool,
        references: frozenset[str],
    ) -> None:
        super().__init__(convert_charrefs=True)
        self.symboles_utilises = symboles_utilises
        self.references = references
        # couleurs des formes deja peintes dans l'image, None pour une couleur inconnue
        self._peintes: set[Couleur | None] = set()
        self.seuils = seuils
        self.feuille = feuille
        self.pile: list[_Noeud] = []
        self.blocs: list[BlocMasque] = []
        self.tronque = feuille.tronquee
        self._noeuds = 0
        self._pas = 0

    # -- style --

    def _descend(self, regle: Regle) -> bool:
        """Vrai si les ancetres ouverts satisfont le selecteur de la regle."""
        # positions possibles du dernier element apparie, de la cible vers la racine
        positions = [len(self.pile)]
        for direct, attendu in regle.ancetres:
            haut = max(positions)
            indices = [p - 1 for p in positions if p > 0] if direct else range(haut - 1, -1, -1)
            suivantes = []
            for index in indices:
                self._pas += 1
                if self._pas > _PAS_MAX:
                    self.tronque = True
                    return False
                noeud = self.pile[index]
                if attendu.convient(noeud.balise, noeud.classes, noeud.identifiant):
                    suivantes.append(index)
            if not suivantes:
                return False
            positions = suivantes
        return True

    def _style_de(
        self,
        balise: str,
        classes: frozenset[str],
        identifiant: str | None,
        en_ligne: str | None,
        presentation: str = "",
    ) -> dict[str, str]:
        regles = [
            r for r in self.feuille.candidates(balise, classes, identifiant) if self._descend(r)
        ]
        regles.sort(key=lambda r: r.rang)
        toutes = declarations_css(presentation)
        toutes += [d for r in regles for d in r.declarations]
        toutes += declarations_css(en_ligne or "")
        decl = {cle: valeur for cle, valeur, prioritaire in toutes if not prioritaire}
        decl.update({cle: valeur for cle, valeur, prioritaire in toutes if prioritaire})
        return decl

    def _ferme(
        self,
        attributs: dict[str, str | None],
        decl: dict[str, str],
        em: float,
        dans_svg: bool = False,
    ) -> Constat | None:
        """Ce qui cache l'element entier, sans qu'un descendant puisse le retablir."""
        if decl.get("display") == "none":
            return Constat("display_none")
        if "hidden" in attributs:
            return Constat("attribut_hidden")
        if decl.get("mso-hide") == "all":
            return Constat("mso_hide")
        boite = _boite(decl)
        if boite is not None and boite.procede not in PROCEDES_ACCESSIBILITE:
            return boite
        # dans une image, l'echelle se juge avec la vue et la taille du texte
        echelle = None if dans_svg else _echelle(decl)
        if echelle is not None and echelle <= self.seuils.echelle:
            return Constat("echelle_nulle", echelle, self.seuils.echelle)
        if boite is not None or _rogne(decl):
            return Constat("rognage")
        # dans une image, une translation n'est qu'un changement de repere
        return None if dans_svg else _deplacement(decl, self.seuils, em)

    def _constat(self, noeud: _Noeud) -> Constat | None:
        """Ce qui cache un texte ecrit directement dans ce noeud."""
        ambigu = noeud.ferme is not None and noeud.ferme.procede in PROCEDES_ACCESSIBILITE
        if noeud.ferme is not None and not ambigu:
            return noeud.ferme
        if not noeud.visible:
            return Constat("visibility_hidden")
        if noeud.opacite <= self.seuils.opacite:
            return Constat("opacite_nulle", noeud.opacite, self.seuils.opacite)
        if noeud.svg is not None:
            constat = self._constat_svg(noeud, noeud.svg)
            return constat if constat is not None else noeud.ferme
        if noeud.taille <= self.seuils.taille:
            return Constat("taille_nulle", noeud.taille, self.seuils.taille)
        if noeud.couleur is not None and not noeud.texte_en_fond:
            ecart = distance(_melange(noeud.couleur, noeud.fond), noeud.fond)
            if ecart <= self.seuils.couleur:
                return Constat("couleur_fond", ecart, self.seuils.couleur)
        if noeud.ferme is not None:
            return noeud.ferme
        if noeud.retrait <= -self.seuils.hors_ecran:
            return Constat("retrait_negatif", noeud.retrait, -self.seuils.hors_ecran)
        return None

    def _constat_svg(self, noeud: _Noeud, repere: Repere) -> Constat | None:
        if not noeud.svg_texte:
            return Constat("svg_non_affiche")
        if noeud.decoupe:
            return None
        taille = repere.taille(noeud.taille)
        if taille <= self.seuils.taille:
            return Constat("taille_nulle", taille, self.seuils.taille)
        if repere.hors_image:
            return Constat("hors_ecran")
        if noeud.couleur is not None and not noeud.trait:
            if noeud.couleur[1] <= self.seuils.opacite:
                return Constat("couleur_fond", noeud.couleur[1], self.seuils.opacite)
            # le texte se confond avec la page et avec tout ce qui est peint dessous
            ecarts = [
                1.0 if fond is None else distance(_melange(noeud.couleur, fond), fond)
                for fond in {noeud.fond, *self._peintes}
            ]
            if max(ecarts) <= self.seuils.couleur:
                return Constat("couleur_fond", max(ecarts), self.seuils.couleur)
        return None

    @staticmethod
    def _remplissage(decl: dict[str, str], parent: _Noeud) -> CouleurAlpha | None:
        """Couleur de remplissage d'un element SVG, noire par defaut."""
        valeur = decl.get("fill")
        if valeur in {None, "inherit", "unset"}:
            herite: CouleurAlpha | None = ((0.0, 0.0, 0.0), 1.0)
            lue = parent.couleur if parent.svg is not None else herite
        elif valeur in {"none", "transparent"}:
            lue = (BLANC, 0.0)
        else:
            # un degrade ou un motif est une adresse : couleur inconnue
            lue = None if "url(" in (valeur or "") else couleur_alpha_css(valeur)
        opacite = _nombre(decl.get("fill-opacity", ""))
        if lue is None or opacite is None:
            return lue
        return lue[0], lue[1] * min(1.0, max(0.0, opacite))

    @staticmethod
    def _couleur(
        balise: str, attributs: dict[str, str | None], decl: dict[str, str], parent: _Noeud
    ) -> CouleurAlpha | None:
        # la couleur de remplissage du texte l'emporte sur sa couleur
        valeur = decl.get("text-fill-color") or decl.get("color") or attributs.get("color")
        valeur = valeur.strip().lower() if valeur else None
        if valeur is None and balise == "a" and "href" in attributs:
            return None  # un lien ne prend pas la couleur de son parent
        if valeur in {None, "inherit", "unset", "currentcolor"}:
            return parent.couleur
        if valeur == "transparent":
            return parent.fond, 0.0
        return couleur_alpha_css(valeur)

    def _noeud(self, balise: str, attributs: dict[str, str | None], parent: _Noeud) -> _Noeud:
        classes = frozenset((attributs.get("class") or "").split())
        identifiant = attributs.get("id")
        dans_svg = balise == "svg" or (parent.svg is not None and balise != "foreignobject")
        presentation = ""
        if dans_svg:
            presentation = ";".join(
                f"{cle}:{attributs[cle]}" for cle in ATTRIBUTS_STYLE if attributs.get(cle)
            )
        decl = self._style_de(balise, classes, identifiant, attributs.get("style"), presentation)
        if any(_ENTITE.search(attributs.get(cle) or "") for cle in ("style", *ATTRIBUTS_STYLE)):
            self.tronque = True  # une entite XML n'est jamais resolue : le style est inconnu
        taille = _taille(decl.get("font-size"), parent.taille)
        fond = couleur_alpha_css(decl.get("background-color")) or couleur_alpha_css(
            attributs.get("bgcolor")
        )
        visibilite = decl.get("visibility")
        opacite = _nombre(decl.get("opacity", ""))
        retrait = longueur(decl.get("text-indent"), taille, LARGEUR_ECRAN)
        repere: Repere | None = None
        if dans_svg:
            if parent.svg is None:
                self._peintes = set()
                repere = repere_racine(attributs)
            else:
                repere = parent.svg.descendre(balise, attributs, decl.get("transform", ""))
        trait = decl.get("stroke")
        ferme = self._ferme(attributs, decl, taille, dans_svg)
        if ferme is None and dans_svg and balise in HORS_RENDU and not self.symboles_utilises:
            ferme = Constat("svg_non_affiche")
        decoupe = dans_svg and parent.decoupe
        if dans_svg and balise in SURFACES:
            decoupe = identifiant in self.references
            if not decoupe and ferme is None:
                ferme = Constat("svg_non_affiche")
        rendu = decoupe and parent.ferme == Constat("svg_non_affiche")
        if rendu:
            pass  # defini dans <defs>, dessine par la forme qui l'appelle
        elif ferme is None or (
            parent.ferme is not None
            and (
                parent.ferme.procede not in PROCEDES_ACCESSIBILITE
                or ferme.procede in PROCEDES_ACCESSIBILITE
            )
        ):
            ferme = parent.ferme
        if dans_svg:
            couleur = self._remplissage(decl, parent)
        else:
            # la couleur de remplissage d'une image ne passe pas au HTML qu'elle contient
            exterieur = parent if parent.svg is None else replace(parent, couleur=None)
            couleur = self._couleur(balise, attributs, decl, exterieur)
        return _Noeud(
            balise=balise,
            classes=classes,
            identifiant=identifiant,
            ferme=ferme,
            opacite=parent.opacite * (1.0 if opacite is None else min(1.0, max(0.0, opacite))),
            visible=(
                parent.visible
                if visibilite in {None, "inherit", "unset"}
                else visibilite not in {"hidden", "collapse"}
            ),
            taille=taille,
            retrait=parent.retrait if retrait is None else retrait,
            couleur=couleur,
            fond=_melange(fond, parent.fond) if fond is not None else parent.fond,
            texte_en_fond=parent.texte_en_fond or decl.get("background-clip") == "text",
            svg=repere,
            decoupe=decoupe,
            description=dans_svg and (parent.description or balise in DESCRIPTIONS),
            svg_texte=dans_svg and (parent.svg_texte or balise in PORTE_TEXTE),
            trait=(
                dans_svg
                and (parent.trait if trait is None else trait not in {"none", "transparent"})
            ),
        )

    # -- parcours --

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._noeuds += 1
        if self._noeuds > _NOEUDS_MAX:
            self.tronque = True
            return
        dans_svg = bool(self.pile) and self.pile[-1].svg is not None
        if dans_svg or tag.endswith(":svg"):
            tag = tag.rpartition(":")[2]
        if dans_svg and tag in _EN_BLOC:
            self._sortir_du_svg()
        if not dans_svg:
            self._fermer_implicites(tag)
        self._separer(tag)
        if tag in _VIDES:
            return
        attributs = {cle.lower(): valeur for cle, valeur in attrs}
        parent = self.pile[-1] if self.pile else _RACINE
        noeud = self._noeud(tag, attributs, parent)
        if noeud.svg is not None and tag in FORMES and noeud.ferme is None:
            self._peindre(tag, noeud)
        sans_texte = tag in _SANS_TEXTE or noeud.description
        constat = None if sans_texte else self._constat(noeud)
        bloc = None
        if constat is not None:
            suite = parent.constat is not None and _prolonge(parent.constat, constat)
            if suite:
                constat, bloc = parent.constat, parent.bloc
            else:
                self.blocs.append(BlocMasque(constat, tag))
                bloc = len(self.blocs) - 1
        self.pile.append(replace(noeud, constat=constat, bloc=bloc))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VIDES:
            self.handle_endtag(tag)

    def _peindre(self, balise: str, noeud: _Noeud) -> None:
        if balise == "image" or noeud.couleur is None:
            self._peintes.add(None)
        elif noeud.couleur[1] * noeud.opacite > self.seuils.opacite:
            self._peintes.add(_melange((noeud.couleur[0], noeud.couleur[1]), noeud.fond))

    def _sortir_du_svg(self) -> None:
        """Un bloc HTML ecrit dans une image la ferme, comme dans un navigateur."""
        while self.pile and self.pile[-1].svg is not None:
            self.pile.pop()

    def _fermer_implicites(self, balise: str) -> None:
        for ouvrantes, fermees, limites in _FIN_IMPLICITE:
            if balise not in ouvrantes:
                continue
            for index in range(len(self.pile) - 1, -1, -1):
                self._pas += 1
                if self._pas > _PAS_MAX:
                    self.tronque = True
                    return
                nom = self.pile[index].balise
                if nom in fermees:
                    del self.pile[index:]
                    break
                if nom in limites:
                    break

    def unknown_decl(self, data: str) -> None:
        # le texte d'une section CDATA est du texte dans une image SVG
        if self.pile and self.pile[-1].svg is not None and data.startswith("CDATA["):
            self.handle_data(data[len("CDATA[") :])

    def handle_endtag(self, tag: str) -> None:
        if self.pile and self.pile[-1].svg is not None:
            tag = tag.rpartition(":")[2]
        self._separer(tag)
        for index in range(len(self.pile) - 1, -1, -1):
            if self.pile[index].balise == tag:
                del self.pile[index:]
                return

    def _separer(self, balise: str) -> None:
        """Deux paragraphes caches ne se collent pas en un seul mot."""
        if balise in _EN_BLOC:
            self.handle_data(" ")

    def handle_data(self, data: str) -> None:
        if self.pile and self.pile[-1].bloc is not None:
            self.blocs[self.pile[-1].bloc].textes.append(data)


def lire_html(html: str, seuils: SeuilsHtml) -> LectureHtml:
    """Les textes caches d'un HTML, et vrai si un plafond a interrompu la lecture."""
    styles = _LecteurStyles()
    echec = False
    try:
        styles.feed(html)
        styles.close()
    except Exception:
        echec = True
    styles.terminer()
    references = frozenset(_REFERENCE.findall(html))
    analyseur = AnalyseurMasquage(seuils, styles.feuille, styles.symboles_utilises, references)
    try:
        analyseur.feed(html)
        analyseur.close()
    except Exception:
        echec = True
    return LectureHtml([b for b in analyseur.blocs if b.texte], echec or analyseur.tronque)


def blocs_masques(html: str, seuils: SeuilsHtml) -> list[BlocMasque]:
    return lire_html(html, seuils).blocs
