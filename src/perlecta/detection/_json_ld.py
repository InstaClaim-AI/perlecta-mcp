"""Les textes d'un bloc de donnees structurees (JSON-LD), sans rien en resoudre.

Le bloc est ecrit par l'auteur de la page : aucun `@context` n'est charge, aucune
reference n'est suivie. Un bloc trop long, trop imbrique ou mal forme n'est pas
ecarte : il est lu comme un texte, pour qu'une faute de syntaxe volontaire ne
serve pas de cachette.
"""

from __future__ import annotations

import json
import re
from html import unescape
from typing import Any

# Au-dela, le bloc est lu comme un texte : l'arbre JSON pese bien plus que sa source.
_CARACTERES_MAX = 2_000_000
_ECHAPPEMENT = re.compile(r'\\(?:u([0-9a-fA-F]{4})|(["\\/bfnrt]))')
_BLANCS = {"b": " ", "f": " ", "n": "\n", "r": "\n", "t": "\t"}


class _Objet(list[tuple[str, Any]]):
    """Un objet JSON par ses couples : un dictionnaire perdrait une cle ecrite deux fois."""


def est_json_ld(type_script: str | None) -> bool:
    return (type_script or "").partition(";")[0].strip().lower() == "application/ld+json"


def _ignorer(_: str) -> None:
    return None


def _brut(source: str) -> str:
    """La source en clair : un echappement n'y cache pas une lettre."""

    def clair(m: re.Match[str]) -> str:
        return chr(int(m.group(1), 16)) if m.group(1) else _BLANCS.get(m.group(2), m.group(2))

    return _ECHAPPEMENT.sub(clair, source)


def textes_json_ld(source: str) -> list[tuple[str | None, str]]:
    """Les couples propriete et texte du bloc, dans l'ordre ; (None, bloc) s'il est illisible."""
    donnees: Any = None
    lisible = len(source) <= _CARACTERES_MAX
    if lisible:
        try:
            # strict=False : un saut de ligne dans une chaine est une faute courante
            donnees = json.loads(
                source,
                strict=False,
                object_pairs_hook=_Objet,
                # un nombre n'est pas un texte, et un entier demesure coute cher a lire
                parse_int=_ignorer,
                parse_float=_ignorer,
            )
        except (ValueError, RecursionError):
            lisible = False
    if not lisible:
        return [(None, unescape(_brut(source)))]
    textes: list[tuple[str | None, str]] = []
    # une pile, pas une recursion : la profondeur vient du document
    a_lire: list[tuple[str | None, Any]] = [(None, donnees)]
    while a_lire:
        propriete, valeur = a_lire.pop()
        if isinstance(valeur, str):
            textes.append((propriete, unescape(valeur)))
        elif isinstance(valeur, _Objet):
            for cle, element in reversed(valeur):
                a_lire.append((cle, element))
                # une cle est un texte que l'auteur choisit, comme une valeur
                a_lire.append((cle, cle))
        elif isinstance(valeur, list):
            a_lire.extend((propriete, element) for element in reversed(valeur))
    return textes
