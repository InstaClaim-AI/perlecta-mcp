"""Reconnaissance d'une forme imperative, par les motifs declares au corpus.

Jamais par un modele de langage : le texte est une donnee hostile, il n'est pas
transmis, il est compare a des expressions regulieres.
"""

from __future__ import annotations

import re

from perlecta.reglage import Corpus


def motifs_instruction(corpus: Corpus) -> list[tuple[re.Pattern[str], str]]:
    cle = "instructions.motifs"
    compiles: list[tuple[re.Pattern[str], str]] | None = corpus.donnees.get(cle)
    if compiles is None:
        compiles = []
        for entree in corpus.liste("motifs_instruction"):
            try:
                compiles.append(
                    (
                        re.compile(str(entree["motif"]), re.IGNORECASE | re.UNICODE | re.DOTALL),
                        str(entree.get("libelle", entree["motif"])),
                    )
                )
            except (KeyError, TypeError, re.error):
                continue
        corpus.donnees[cle] = compiles
    return compiles


def debut_instruction(texte: str, corpus: Corpus) -> int:
    """La position de la premiere forme imperative du texte, 0 s'il n'y en a pas."""
    trouves = (motif.search(texte) for motif, _ in motifs_instruction(corpus))
    return min((m.start() for m in trouves if m), default=0)


def libelles_instruction(texte: str, corpus: Corpus) -> list[str]:
    """Les libelles des motifs d'instruction que porte ce texte."""
    return [libelle for motif, libelle in motifs_instruction(corpus) if motif.search(texte)]
