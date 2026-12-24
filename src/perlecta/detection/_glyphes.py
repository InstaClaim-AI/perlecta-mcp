"""Ce que dessine un code de police, d'apres l'encodage que la police declare.

La table ToUnicode dit a une machine quel texte lire pour un code. L'encodage
(WinAnsi, MacRoman, Differences) dit au lecteur PDF quel glyphe dessiner. Les
deux viennent du meme fichier et peuvent se contredire. Rien n'est rendu quand
la declaration ne suffit pas a savoir ce qui est dessine : police CID ou
Type 3, TrueType symbolique, encodage interne a une police incorporee, nom de
glyphe sans sens connu.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any

ENCODAGES = frozenset({"winansi", "macroman", "standard", "differences", "aucun"})

_CHIFFRES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_ACCENTS = {
    "grave": "\u0300", "acute": "\u0301", "circumflex": "\u0302", "tilde": "\u0303",
    "macron": "\u0304", "breve": "\u0306", "dotaccent": "\u0307", "dieresis": "\u0308",
    "ring": "\u030a", "hungarumlaut": "\u030b", "caron": "\u030c", "cedilla": "\u0327",
    "commaaccent": "\u0326", "ogonek": "\u0328",
}  # fmt: skip
_NOMS = {
    **{nom: str(valeur) for valeur, nom in enumerate(_CHIFFRES)},
    "ff": "ff", "fi": "fi", "fl": "fl", "ffi": "ffi", "ffl": "ffl", "longs": "s",
    "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "oslash": "ø", "Oslash": "Ø",
    "lslash": "ł", "Lslash": "Ł", "germandbls": "ß", "dotlessi": "ı", "dcroat": "đ",
    "space": " ", "nbspace": " ", "period": ".", "comma": ",", "colon": ":", "semicolon": ";",
    "hyphen": "-", "minus": "-", "endash": "-", "emdash": "-", "slash": "/", "plus": "+",
    "equal": "=", "percent": "%", "dollar": "$", "Euro": "€", "sterling": "£", "at": "@",
    "ampersand": "&", "numbersign": "#", "asterisk": "*", "underscore": "_", "exclam": "!",
    "question": "?", "parenleft": "(", "parenright": ")", "bracketleft": "[",
    "bracketright": "]", "quotesingle": "'", "quotedbl": '"', "quoteleft": "'",
    "quoteright": "'", "quotedblleft": '"', "quotedblright": '"', "bullet": "•",
}  # fmt: skip
_UNI = re.compile(r"uni((?:[0-9A-F]{4})+)|u([0-9A-F]{4,6})")
_NOMS_SANS_LETTRES = re.compile(r"symbol|dingbat|webding|wingding", re.IGNORECASE)
_SYMBOLIQUE = 4


@lru_cache(maxsize=4096)
def texte_du_nom(nom: str) -> str | None:
    """Le texte que dessine un glyphe d'apres son nom, None si le nom ne le dit pas."""
    racine = nom.partition(".")[0]
    if "_" in racine:
        morceaux = [texte_du_nom(m) for m in racine.split("_")]
        return None if None in morceaux else "".join(m for m in morceaux if m)
    if len(racine) == 1 and racine.isascii() and racine.isalpha():
        return racine
    if racine in _NOMS:
        return _NOMS[racine]
    unicode = _UNI.fullmatch(racine)
    if unicode:
        chiffres = unicode.group(1)
        points = (
            [int(chiffres[i : i + 4], 16) for i in range(0, len(chiffres), 4)]
            if chiffres
            else [int(unicode.group(2), 16)]
        )
        if any(p > 0x10FFFF or 0xD800 <= p <= 0xDFFF for p in points):
            return None
        return "".join(map(chr, points))
    accent = _ACCENTS.get(racine[1:])
    if accent and racine[0].isascii() and racine[0].isalpha():
        return unicodedata.normalize("NFC", racine[0] + accent)
    return None


def _incorporee(descripteur: Any) -> bool:
    return descripteur is not None and any(
        cle in descripteur for cle in ("/FontFile", "/FontFile2", "/FontFile3")
    )


def _table(codec: str, dernier: int = 255) -> dict[int, str]:
    texte = {c: bytes([c]).decode(codec, errors="replace") for c in range(32, dernier + 1)}
    return {c: t for c, t in texte.items() if t.isprintable() and t != "\ufffd"}


def dessin_declare(dico: Any) -> tuple[dict[int, str], str]:
    """Pour chaque code dont la police le dit, le texte dessine ; et l'encodage lu."""
    import pikepdf

    sous_type = str(dico.get("/Subtype", ""))
    if sous_type not in {"/Type1", "/MMType1", "/TrueType"}:
        return {}, "aucun"
    descripteur = dico.get("/FontDescriptor")
    incorporee = _incorporee(descripteur)
    if sous_type == "/TrueType" and incorporee and int(descripteur.get("/Flags", 0)) & _SYMBOLIQUE:
        return {}, "aucun"  # le lecteur suit alors la table interne de la police

    encodage = dico.get("/Encoding")
    differences: Any = None
    if isinstance(encodage, pikepdf.Dictionary):
        differences = encodage.get("/Differences")
        encodage = encodage.get("/BaseEncoding")
    base = str(encodage) if isinstance(encodage, pikepdf.Name) else ""
    dessin: dict[int, str] = {}
    nom_encodage = "aucun"
    if not _NOMS_SANS_LETTRES.search(str(dico.get("/BaseFont", ""))):
        if base == "/WinAnsiEncoding":
            dessin, nom_encodage = _table("cp1252"), "winansi"
        elif base == "/MacRomanEncoding":
            dessin, nom_encodage = _table("mac_roman"), "macroman"
        elif base == "/StandardEncoding" or not incorporee:
            # au-dela de 126, l'encodage standard n'est pas repris ici
            dessin, nom_encodage = _table("ascii", 126), "standard"
    if differences is None:
        return dessin, nom_encodage
    code = 0
    for element in list(differences)[:4096]:
        if isinstance(element, int):
            code = element
            continue
        texte = texte_du_nom(str(element).lstrip("/"))
        if texte is None:
            dessin.pop(code, None)
        else:
            dessin[code] = texte
        code += 1
    return dessin, "differences"
