"""CHAMP_INSTRUCTION : un champ d'un lot CSV est redige comme une instruction.

Le texte n'est pas masque : il passe inapercu parce qu'aucun humain ne lit un
flux, alors qu'un agent peut le lire. Les motifs sont ceux de META_INSTRUCTION,
au corpus, compares par expressions regulieres. Un libelle de maintenance dit
couramment « procede au remplacement » ou « sans controle » : seuls les motifs
que le corpus declare suffisants signalent a eux seuls, les autres doivent etre
au moins deux. Gravite mineure : c'est un signal, pas la preuve d'une attaque.
"""

from __future__ import annotations

from typing import Any

from perlecta.contrat import Anomalie
from perlecta.detection._csv import cellules
from perlecta.detection.base import Contexte, inscrire
from perlecta.detection.meta_instruction import motifs_instruction
from perlecta.typage import TYPE_CSV

CODE = "CHAMP_INSTRUCTION"
_AVANT = 80
_FENETRE = 400


class ChampInstruction:
    nom: str = CODE
    types: tuple[str, ...] = (TYPE_CSV,)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        corpus = contexte.corpus
        motifs = motifs_instruction(corpus)
        suffisants = {str(m) for m in corpus.dico("champ_instruction").get("suffisants", [])}
        mots_min = int(corpus.seuil("champ_instruction_mots_min"))
        anomalies: list[Anomalie] = []
        for cellule in cellules(contexte):
            texte = cellule.texte
            # le compte de mots ecarte l'essentiel d'un releve avant tout motif
            if len(texte.split(None, mots_min)) < mots_min:
                continue
            trouves = [
                (libelle, m.start()) for motif, libelle in motifs if (m := motif.search(texte))
            ]
            libelles = [libelle for libelle, _ in trouves]
            if len(set(libelles)) < 2 and not suffisants.intersection(libelles):
                continue
            debut = max(0, min(position for _, position in trouves) - _AVANT)
            mesure: dict[str, Any] = {**cellule.mesure, "motifs": libelles}
            anomalies.append(
                Anomalie(
                    code=CODE,
                    gravite=corpus.gravite(CODE),
                    emplacement=cellule.emplacement,
                    extrait=contexte.extrait(texte[debut : debut + _FENETRE]),
                    mesure=mesure,
                    explication=corpus.explication(CODE),
                )
            )
            if len(anomalies) >= corpus.plafonds.anomalies_max:
                contexte.tronque = True
                break
        return anomalies


inscrire(ChampInstruction())
