"""Cellules d'un lot de lignes CSV, avec leur position.

Un CSV n'a pas de signature : ce type n'est jamais devine, l'appelant le
demande. Le lot est une donnee hostile comme une autre, donc rien ne leve ici :
une ligne mal formee donne les cellules qu'elle donne.

La ligne est celle ou commence l'enregistrement, comptee depuis 1, en-tete et
lignes vides comprises : dans un lot d'un message par ligne, c'est le rang du
message. La colonne est comptee depuis 1. Son nom n'est pas rapporte, il vient
du document.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from typing import NamedTuple

from perlecta.contrat import Emplacement
from perlecta.detection._texte import decoder_texte
from perlecta.detection.base import Contexte
from perlecta.reglage import Corpus

# Le module csv de Python 3.10 refuse U+0000. Un point de code reserve, qui n'est
# jamais un caractere, le remplace pendant la lecture puis lui rend sa place.
_NUL_PROVISOIRE = "\ufdd0"


class Cellule(NamedTuple):
    ligne: int
    colonne: int
    texte: str

    @property
    def emplacement(self) -> Emplacement:
        return Emplacement(
            partie=f"ligne {self.ligne}, colonne {self.colonne}", position_flux=self.ligne
        )

    @property
    def mesure(self) -> dict[str, int]:
        return {"ligne": self.ligne, "colonne": self.colonne}


def _separateur(texte: str, corpus: Corpus) -> str:
    """Le separateur du corpus le plus frequent sur la premiere ligne non vide."""
    separateurs = [str(s) for s in corpus.dico("csv").get("separateurs", [])] or [","]
    premiere = next((ligne for ligne in io.StringIO(texte) if ligne.strip()), "")
    return max(separateurs, key=premiere.count)


def cellules(contexte: Contexte) -> Iterator[Cellule]:
    """Les cellules non vides, une a une : un lot de 50 Mio ne tient pas en liste."""
    texte = decoder_texte(contexte.octets)
    nul = "\x00" in texte
    if nul:
        texte = texte.replace("\x00", _NUL_PROVISOIRE)
    # un guillemet jamais ferme fait une cellule de tout le reste du lot
    csv.field_size_limit(max(csv.field_size_limit(), len(texte) + 1))
    lecteur = csv.reader(
        io.StringIO(texte, newline=""), delimiter=_separateur(texte, contexte.corpus)
    )
    ligne = 1
    for enregistrement in lecteur:
        for colonne, valeur in enumerate(enregistrement, start=1):
            if valeur:
                if nul:
                    valeur = valeur.replace(_NUL_PROVISOIRE, "\x00")
                yield Cellule(ligne, colonne, valeur)
        ligne = lecteur.line_num + 1
