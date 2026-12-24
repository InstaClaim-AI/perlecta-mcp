"""Comparer deux textes par leurs seules lettres et leurs seuls chiffres."""

from __future__ import annotations

import unicodedata

_LETTRES = str.maketrans(
    {"œ": "oe", "æ": "ae", "ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ı": "i"}
    | {"ᵫ": "ue", "ꜳ": "aa", "ꜵ": "ao", "ꜷ": "au", "ꜹ": "av", "ꜽ": "ay", "ꝏ": "oo", "ꜩ": "tz"}
)
# Une lettre y vaut un glyphe. Ailleurs (arabe, devanagari, thai...) les glyphes
# se combinent et se reordonnent, et la table de la police n'epele pas chacun.
_ECRITURES_SIMPLES = {"LATIN", "GREEK", "CYRILLIC", "ARMENIAN", "GEORGIAN", "HANGUL"} | {
    "HIRAGANA", "KATAKANA", "KATAKANA-HIRAGANA", "HALFWIDTH", "CJK", "BOPOMOFO", "MICRO"
}  # fmt: skip


def normaliser(texte: str) -> str:
    """Les lettres et chiffres seuls, sans casse, accents, ligatures ni ponctuation.

    Un chiffre d'une autre ecriture (arabe, devanagari) vaut le chiffre ASCII.
    """
    decompose = unicodedata.normalize("NFKD", texte).casefold().translate(_LETTRES)
    return "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c
        for c in unicodedata.normalize("NFKD", decompose)
        if c.isalnum() and unicodedata.category(c) != "Lm"  # accents isoles : ˉ ˊ ˋ
    )


def lisible(texte: str) -> bool:
    """Faux si le decodage a rendu des caracteres sans sens : prives, de controle, inconnus."""
    return not any(
        c == "\ufffd" or (unicodedata.category(c) in {"Co", "Cn", "Cc"} and c not in "\t\r\n")
        for c in texte
    )


def epelee(lettre: str) -> bool:
    """Vrai pour une ecriture ou un glyphe vaut une lettre, et pour un chiffre."""
    if lettre.isascii() or lettre.isdigit():
        return True
    return unicodedata.name(lettre, "").partition(" ")[0] in _ECRITURES_SIMPLES
