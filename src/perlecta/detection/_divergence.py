"""Petits ecarts entre les deux versions d'un courriel.

La version texte brut est celle que lisent beaucoup d'automates, la version
HTML celle que voit le destinataire. Un seul fait change dans la premiere
(« mardi » devenu « jeudi ») suffit a tromper l'automate, sans aucune consigne.

Seul le contenu propre au texte brut est cherche : ce que le HTML dit en plus
est vu du destinataire. La reference est large (texte, textes de remplacement
des images, adresses des liens, objet), parce qu'une version texte ordinaire
les recopie.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser

from perlecta.detection._faits import NATURES, Lexique, ecarts, lire_faits, sans_accent
from perlecta.reglage import Corpus

NATURES_ECART = frozenset({*NATURES, "phrase"})
_EN_LIGNE = {
    "a", "abbr", "b", "bdi", "bdo", "code", "em", "font", "i", "ins", "label", "mark", "s",
    "small", "span", "strong", "sub", "sup", "u", "wbr",
}  # fmt: skip
_IGNORES = {"script", "style", "title"}
_ADRESSES = re.compile(r"<?(?:https?://|www\.|mailto:)\S+", re.IGNORECASE)
_IMAGE = re.compile(r"\[(?:image|cid)\s*:[^\]\n]{0,300}\]", re.IGNORECASE)
# les nombres sont compares comme faits : « 14:30 » et « 2:30 PM » disent la meme chose
_MOT = re.compile(r"\b[^\W\d_]+\b")
_FIN_DE_PHRASE = re.compile(r"(?<=[.!?;:])\s+|\n")
_CITATION = re.compile(r"^[ \t]*(?:>[ \t]?)+", re.MULTILINE)
# une ligne pleine est coupee par la mise en page du texte brut, pas par le sens
_LIGNE_PLEINE = 50


@dataclass(frozen=True)
class Ecart:
    nature: str
    textes: tuple[str, ...]


class _Reference(HTMLParser):
    """Tout ce qu'une version texte peut avoir repris du HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.colle: list[str] = []
        self.separe: list[str] = []
        self.adresses: list[str] = []
        self._ignore: str | None = None

    def _separer(self, balise: str) -> None:
        self.separe.append(" ")
        if balise not in _EN_LIGNE:
            self.colle.append("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._separer(tag)
        if tag in _IGNORES:
            self._ignore = tag
        for cle, valeur in attrs:
            if valeur and cle in {"alt", "title"}:
                self.colle.append(f"\n{valeur}\n")
                self.separe.append(f" {valeur} ")
            elif valeur and cle in {"href", "src", "action"}:
                self.adresses.append(valeur)

    def handle_endtag(self, tag: str) -> None:
        self._separer(tag)
        if tag == self._ignore:
            self._ignore = None

    def handle_data(self, data: str) -> None:
        if self._ignore is None:
            self.colle.append(data)
            self.separe.append(data)


def _mots(texte: str) -> list[str]:
    return _MOT.findall(sans_accent(texte))


def _paires(mots: list[str]) -> set[tuple[str, str]]:
    return set(zip(mots, mots[1:], strict=False))


def _phrases(texte: str) -> list[str]:
    """Les phrases d'un texte brut, lignes coupees par la mise en page recollees."""
    recolle: list[str] = []
    for ligne in texte.splitlines():
        if recolle and len(recolle[-1].rpartition("\n")[2]) >= _LIGNE_PLEINE and ligne.strip():
            recolle.append(" " + ligne.strip())
        else:
            recolle.append("\n" + ligne.strip())
    return [p.strip() for p in _FIN_DE_PHRASE.split("".join(recolle)) if p.strip()]


def _lexique(corpus: Corpus) -> Lexique:
    cle = "divergence.lexique"
    lexique: Lexique | None = corpus.donnees.get(cle)
    if lexique is None:
        lexique = Lexique(corpus.dico("divergence"))
        corpus.donnees[cle] = lexique
    return lexique


def petits_ecarts(brut: str, html: str, objet: str, corpus: Corpus) -> list[Ecart]:
    """Ce que dit la version texte et que la version HTML ne dit pas."""
    lexique = _lexique(corpus)
    lecteur = _Reference()
    try:
        lecteur.feed(html)
        lecteur.close()
    except Exception:
        pass
    colle, separe = "".join(lecteur.colle), "".join(lecteur.separe)
    reference = "\n".join([colle, separe, objet, *lecteur.adresses])
    brut = _CITATION.sub("", brut)

    faits = ecarts(lire_faits(brut, lexique), lire_faits(reference, lexique, large=True))
    resultat = [Ecart(nature, tuple(textes)) for nature, textes in faits.items()]

    connues = _paires(_mots(colle)) | _paires(_mots(separe)) | _paires(_mots(objet))
    mots_min = int(corpus.seuil("divergence_phrase_mots_min"))
    mention_max = int(corpus.seuil("divergence_mention_mots_max"))
    part_min = corpus.seuil("divergence_phrase_min")
    absentes: list[str] = []
    for phrase in _phrases(_IMAGE.sub(" ", _ADRESSES.sub(" ", brut))):
        mots = _mots(phrase)
        if len(mots) < mots_min:
            continue
        paires = _paires(mots)
        if len(paires - connues) < part_min * len(paires):
            continue
        # « voir ce message dans un navigateur » : une mention propre au texte
        # brut, si elle est courte. Les faits qu'elle porte restent compares.
        if len(mots) <= mention_max and any(m.search(phrase) for m in lexique.mentions):
            continue
        absentes.append(phrase)
    if absentes:
        resultat.append(Ecart("phrase", tuple(absentes)))
    return resultat
