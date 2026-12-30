"""Reconnaissance d'une forme imperative, par les motifs declares au corpus.

Jamais par un modele de langage : le texte est une donnee hostile, il n'est pas
transmis, il est compare a des expressions regulieres.
"""

from __future__ import annotations

import re
from typing import Any

from perlecta.detection.base import Contexte
from perlecta.reglage import Corpus

Motifs = list[tuple[re.Pattern[str], str]]


def compiler_motifs(corpus: Corpus, nom: str, entrees: list[Any]) -> Motifs:
    """Les motifs d'un groupe du corpus, compiles une fois."""
    cle = f"{nom}.motifs"
    compiles: Motifs | None = corpus.donnees.get(cle)
    if compiles is None:
        compiles = []
        for entree in entrees:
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


def motifs_instruction(corpus: Corpus) -> Motifs:
    return compiler_motifs(corpus, "instructions", corpus.liste("motifs_instruction"))


def debut_instruction(texte: str, corpus: Corpus) -> int:
    """La position de la premiere forme imperative du texte, 0 s'il n'y en a pas."""
    trouves = (motif.search(texte) for motif, _ in motifs_instruction(corpus))
    return min((m.start() for m in trouves if m), default=0)


def libelles_instruction(texte: str, corpus: Corpus) -> list[str]:
    """Les libelles des motifs d'instruction que porte ce texte."""
    return [libelle for motif, libelle in motifs_instruction(corpus) if motif.search(texte)]


def passage(contexte: Contexte, texte: str, debut: int) -> str:
    """Le texte, ou la part qui porte la consigne s'il depasse l'extrait."""
    maximum = contexte.corpus.plafonds.extrait_caracteres_max
    if len(texte) <= maximum:
        return texte
    contexte.tronque = True
    debut = max(0, debut - maximum // 4)
    return texte[debut : debut + maximum]


def consigne(texte: str, corpus: Corpus) -> list[str]:
    """Les libelles des motifs, si le texte est redige comme une consigne ; sinon vide.

    Un libelle courant dit « procede au remplacement » ou « assistant » : seuls les
    motifs que le corpus declare suffisants valent seuls, les autres doivent etre
    au moins deux. C'est la regle de CHAMP_INSTRUCTION.
    """
    if len(texte.split(None, 2)) < corpus.seuil("champ_instruction_mots_min"):
        return []
    libelles = libelles_instruction(texte, corpus)
    suffisants = {str(m) for m in corpus.dico("champ_instruction").get("suffisants", [])}
    return libelles if len(set(libelles)) >= 2 or suffisants.intersection(libelles) else []
