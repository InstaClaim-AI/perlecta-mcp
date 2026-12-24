"""Textes de remplacement d'un PDF, et ce que la page dessine a leur place.

/ActualText dit a une machine quel texte lire a la place des glyphes. Il se
declare sur un bloc de contenu marque (en ligne ou par /Properties), ou sur un
element de l'arbre de structure, relie a la page par ses MCID.

Son usage ordinaire est typographique : recoller une cesure, epeler une
ligature, nommer un logo, donner la source d'une formule. La comparaison ignore
donc la casse, les accents, les espaces et la ponctuation.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from perlecta.detection._pdf import (
    AnalysePdf,
    Marque,
    Segment,
    analyse_pdf,
    document_pdf,
    texte_pdf,
)
from perlecta.detection.base import Contexte
from perlecta.reglage import Corpus

NOEUDS_MAX = 200_000
# au-dela, l'alignement lettre a lettre est trop couteux : on compare des suites
_ALIGNEMENT_MAX = 2000
_SUITE = 5

_LETTRES = str.maketrans(
    {"œ": "oe", "æ": "ae", "ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"}
    | {"ᵫ": "ue", "ꜳ": "aa", "ꜵ": "ao", "ꜷ": "au", "ꜹ": "av", "ꜽ": "ay", "ꝏ": "oo", "ꜩ": "tz"}
)
# Une lettre y vaut un glyphe. Ailleurs (arabe, devanagari, thai...) les glyphes
# se combinent et se reordonnent, et la table de la police n'epele pas chacun.
_ECRITURES_SIMPLES = {"LATIN", "GREEK", "CYRILLIC", "ARMENIAN", "GEORGIAN", "HANGUL"} | {
    "HIRAGANA", "KATAKANA", "KATAKANA-HIRAGANA", "HALFWIDTH", "CJK", "BOPOMOFO", "MICRO"
}  # fmt: skip
_TEX = re.compile(r"\\[A-Za-z]+|[\^_]\{")
_TEX_ARGUMENT = re.compile(
    r"\\(?:begin|end|label|ref|eqref|tag|hspace|vspace|phantom|hphantom|vphantom)\*?"
    r"\{[^{}\s]{0,30}\}(?:\{[lcr|]{1,20}\})?"
)
_TEX_COMMANDE = re.compile(r"\\[A-Za-z]+\*?")


@dataclass(frozen=True)
class Remplacement:
    """Un texte de remplacement et les segments qu'il remplace."""

    source: str  # contenu ou structure
    page: int
    position_flux: int
    texte: str
    segments: tuple[Segment, ...]
    traces: int


@dataclass(frozen=True)
class Difference:
    lettres: int
    chiffres: bool


# --- Collecte -----------------------------------------------------------------


def _depuis_marques(
    source: str, texte: str, marques: list[Marque], analyse: AnalysePdf
) -> Remplacement:
    segments: dict[int, Segment] = {}
    for marque in marques:
        for indice in range(marque.debut, marque.fin):
            segments[indice] = analyse.segments[indice]
    return Remplacement(
        source=source,
        page=marques[0].page,
        position_flux=marques[0].position_flux,
        texte=texte,
        segments=tuple(segments.values()),
        traces=sum(m.traces for m in marques),
    )


def remplacements_de_contenu(analyse: AnalysePdf) -> Iterator[Remplacement]:
    for marque in analyse.marques:
        if marque.remplacement is not None and marque.fin >= 0:
            yield _depuis_marques("contenu", marque.remplacement, [marque], analyse)


class _Arbre:
    """Parcours de l'arbre de structure, borne et sans recursion."""

    def __init__(self, document: Any, analyse: AnalysePdf) -> None:
        import pikepdf

        self.pikepdf = pikepdf
        self.analyse = analyse
        self.document = document
        self.noeuds = 0
        self.tronque = False
        self.marques: dict[tuple[int, tuple[int, int] | None, int], list[Marque]] = {}
        self.par_mcid: dict[tuple[int, int], list[Marque]] = {}
        for marque in analyse.marques:
            if marque.mcid is not None:
                cle = (marque.page, marque.flux, marque.mcid)
                self.marques.setdefault(cle, []).append(marque)
                self.par_mcid.setdefault((marque.page, marque.mcid), []).append(marque)
        self.pages: dict[tuple[int, int], int] = {}

    def _objgen(self, obj: Any) -> tuple[int, int] | None:
        numero, generation = obj.objgen
        return (int(numero), int(generation)) if numero else None

    def _page(self, noeud: Any, defaut: int | None) -> int | None:
        page = noeud.get("/Pg")
        if page is None:
            return defaut
        cle = self._objgen(page)
        return self.pages.get(cle) if cle is not None else None

    def _enfants(self, noeud: Any) -> list[Any]:
        contenu = noeud.get("/K")
        if contenu is None:
            return []
        return list(contenu) if isinstance(contenu, self.pikepdf.Array) else [contenu]

    def _marques_de(self, noeud: Any, page: int | None) -> list[Marque] | None:
        """Les blocs marques sous un element, None si l'un d'eux n'a pas ete lu."""
        trouvees: list[Marque] = []
        pile: list[tuple[Any, int | None]] = [(e, page) for e in reversed(self._enfants(noeud))]
        vus: set[tuple[int, int]] = set()
        while pile:
            self.noeuds += 1
            if self.noeuds > NOEUDS_MAX:
                self.tronque = True
                return None
            element, page = pile.pop()
            flux: tuple[int, int] | None = None
            if isinstance(element, self.pikepdf.Dictionary):
                cle = self._objgen(element)
                if cle is not None:
                    if cle in vus:
                        continue
                    vus.add(cle)
                page = self._page(element, page)
                if element.get("/Type") == self.pikepdf.Name.OBJR:
                    return None  # une annotation, dont l'apparence n'est pas lue
                if "/MCID" not in element:
                    pile.extend((e, page) for e in reversed(self._enfants(element)))
                    continue
                if "/Stm" in element:
                    flux = self._objgen(element["/Stm"])
                element = element["/MCID"]
            if not isinstance(element, int) or page is None:
                return None
            marques = self.marques.get((page, flux, element)) or self.par_mcid.get((page, element))
            if not marques or any(m.fin < 0 for m in marques):
                return None
            trouvees += marques
        return trouvees

    def remplacements(self) -> Iterator[Remplacement]:
        racine = self.document.Root.get("/StructTreeRoot")
        if not isinstance(racine, self.pikepdf.Dictionary):
            return
        for info in self.analyse.pages:
            cle = self._objgen(self.document.pages[info.numero - 1].obj)
            if cle is not None:
                self.pages.setdefault(cle, info.numero)
        pile: list[tuple[Any, int | None]] = [(racine, None)]
        vus: set[tuple[int, int]] = set()
        while pile:
            self.noeuds += 1
            if self.noeuds > NOEUDS_MAX:
                self.tronque = True
                return
            noeud, page = pile.pop()
            if not isinstance(noeud, self.pikepdf.Dictionary):
                continue
            cle = self._objgen(noeud)
            if cle is not None:
                if cle in vus:
                    continue
                vus.add(cle)
            page = self._page(noeud, page)
            texte = texte_pdf(noeud.get("/ActualText"))
            if texte:
                marques = self._marques_de(noeud, page)
                if marques:
                    yield _depuis_marques("structure", texte, marques, self.analyse)
            pile.extend((e, page) for e in reversed(self._enfants(noeud)))


def remplacements_de_structure(contexte: Contexte) -> Iterator[Remplacement]:
    """Les remplacements de l'arbre de structure. Un arbre lu en partie tronque l'analyse."""
    try:
        arbre = _Arbre(document_pdf(contexte), analyse_pdf(contexte))
        yield from arbre.remplacements()
    except Exception:
        contexte.tronque = True
        return
    if arbre.tronque:
        contexte.tronque = True


# --- Comparaison ----------------------------------------------------------------


def normaliser(texte: str) -> str:
    """Les lettres et chiffres seuls, sans casse, accents, ligatures ni ponctuation."""
    decompose = unicodedata.normalize("NFKD", texte).casefold().translate(_LETTRES)
    return "".join(
        c
        for c in unicodedata.normalize("NFKD", decompose)
        if c.isalnum() and unicodedata.category(c) != "Lm"  # accents isoles : ˉ ˊ ˋ
    )


def lisible(texte: str) -> bool:
    """Faux si le decodage a rendu des caracteres sans sens : prives, de controle, inconnus."""
    return not any(
        c == "\ufffd" or (unicodedata.category(c) in {"Co", "Cn", "Cc"} and c not in "\t\r\n")
        for c in texte
    )


def _chiffres(texte: str) -> str:
    return "".join(c for c in texte if c.isdigit())


def _epelee(lettre: str) -> bool:
    if lettre.isascii() or lettre.isdigit():
        return True
    return unicodedata.name(lettre, "").partition(" ")[0] in _ECRITURES_SIMPLES


def _suite_absente(texte: str, reference: str) -> int:
    """La plus longue suite de lettres de texte dont aucun morceau n'est dans reference."""
    connues = {reference[i : i + _SUITE] for i in range(len(reference) - _SUITE + 1)}
    record = courante = 0
    for i in range(len(texte) - _SUITE + 1):
        courante = 0 if texte[i : i + _SUITE] in connues else courante + 1
        record = max(record, courante)
    # une seule lettre changee rend _SUITE morceaux inconnus
    return max(0, record - _SUITE + 1)


def _suite_changee(a: str, b: str) -> int:
    debut = 0
    while debut < min(len(a), len(b)) and a[debut] == b[debut]:
        debut += 1
    a, b = a[debut:], b[debut:]
    fin = 0
    while fin < min(len(a), len(b)) and a[-1 - fin] == b[-1 - fin]:
        fin += 1
    a, b = a[: len(a) - fin], b[: len(b) - fin]
    if not a or not b:
        return max(len(a), len(b))
    if len(a) > _ALIGNEMENT_MAX or len(b) > _ALIGNEMENT_MAX:
        return max(_suite_absente(a, b), _suite_absente(b, a))
    return max(
        max(i2 - i1, j2 - j1)
        for genre, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        if genre != "equal"
    )


def difference(remplacement: str, dessine: str, corpus: Corpus) -> Difference | None:
    """Ce qui separe le texte de remplacement du texte dessine, None si rien de notable."""
    minimum = int(corpus.seuil("remplacement_lettres_min"))
    formule = _TEX.search(remplacement) is not None
    if formule:
        # la source TeX d'une formule : seul ce qu'elle ajoute au dessin compte
        remplacement = _TEX_COMMANDE.sub(" ", _TEX_ARGUMENT.sub(" ", remplacement))
        minimum = int(corpus.seuil("remplacement_formule_lettres_min"))
    a, b = normaliser(remplacement), normaliser(dessine)
    if a == b:
        return None
    if not a:
        # une lettre seule peut dessiner une puce, que le remplacement nomme
        chiffres = any(c.isdigit() for c in b)
        return Difference(len(b), chiffres) if chiffres or len(b) >= minimum else None
    composee = not all(map(_epelee, a + b))
    if composee:
        a, b = "".join(filter(_epelee, a)), "".join(filter(_epelee, b))
    if formule or composee:
        # l'ordre du dessin n'est pas celui de la lecture
        compte_a, compte_b = Counter(a), Counter(b)
        ajouts = compte_a - compte_b
        ecarts = ajouts if formule else ajouts + (compte_b - compte_a)
        lettres = sum(n for c, n in ecarts.items() if not c.isdigit())
        chiffres = any(c.isdigit() for c in ecarts)
    else:
        lettres = _suite_changee(a, b)
        chiffres = _chiffres(a) != _chiffres(b)
        if lettres / max(len(a), len(b)) >= corpus.seuil("remplacement_part_min"):
            minimum = 1
    if not chiffres and lettres < minimum:
        return None
    return Difference(lettres, chiffres)
