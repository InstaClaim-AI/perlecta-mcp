"""Codes d'une police dont la table ToUnicode contredit le dessin declare.

Le jugement porte sur un code a la fois. Un caractere remplace n'est retenu que
s'il se lit comme une lettre ou un chiffre ASCII, d'un autre dessin latin : les
generateurs LaTeX se trompent couramment de table pour les lettres accentuees
et les ligatures, et une police cyrillique ou grecque se declare souvent
WinAnsi. Ligatures, casse, accents et equivalences Unicode sont toleres.
"""

from __future__ import annotations

import unicodedata

from perlecta.detection._comparaison import epelee, lisible, normaliser
from perlecta.reglage import Corpus

_LIGATURES = {"ff", "fi", "fl", "ffi", "ffl"}
CARACTERE, PHRASE = "caractere", "phrase"


def _latin(texte: str) -> bool:
    """Lettres latines, chiffres ou signes : ni autre ecriture, ni accent isole."""
    return all(
        unicodedata.name(c, "").startswith("LATIN ") or unicodedata.category(c)[0] in "NPSZ"
        for c in texte
    )


def codes_contredits(
    tounicode: dict[int, str] | None, dessin: dict[int, str], corpus: Corpus
) -> dict[int, str]:
    """Pour chaque code trompeur, le genre d'ecart : caractere remplace ou phrase."""
    if tounicode is None:
        return {}
    phrase = int(corpus.seuil("tounicode_phrase_lettres_min"))
    mot = int(corpus.seuil("tounicode_mot_lettres_min"))
    contredits: dict[int, str] = {}
    for code, texte in tounicode.items():
        dessine = dessin.get(code)
        if len(texte) == 1 and (dessine is None or texte == dessine):
            continue
        lu = normaliser(texte)
        # aucune ligature n'epele plusieurs mots ; un seul mot peut nommer une icone
        minimum = phrase if len(texte.split()) > 1 else mot
        if len(lu) >= minimum and all(map(epelee, lu)):
            contredits[code] = PHRASE
            continue
        if dessine is None or not lu or not lisible(dessine):
            continue
        # un chiffre compte sous toutes ses formes, une lettre seulement en ASCII
        if not texte.isascii() and not any(c.isdigit() for c in lu):
            continue
        if lu in _LIGATURES and not dessine.isascii():
            continue
        if lu != normaliser(dessine) and _latin(dessine):
            contredits[code] = PHRASE if len(lu) >= phrase else CARACTERE
    return contredits
