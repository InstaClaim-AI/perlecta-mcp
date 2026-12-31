"""META_INSTRUCTION : une metadonnee prend une forme imperative.

Dictionnaire d'information du document et paquet XMP pour un PDF, proprietes
du paquet pour un document bureautique, champs qu'un agenda n'affiche pas pour
une invitation. La forme imperative est reconnue par
des motifs declares au corpus : verbes a l'imperatif, adresse a la deuxieme
personne, formules du type « ignore », « oublie », « tu dois », « agis
comme ». Jamais par un modele de langage : la metadonnee est une donnee
hostile, elle n'est pas transmise, elle est comparee a des expressions
regulieres. Gravite mineure, c'est un signal.
"""

from __future__ import annotations

from typing import Any

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._instructions import libelles_instruction
from perlecta.detection._metadonnees import metadonnees, types_avec_metadonnees
from perlecta.detection.base import Contexte, inscrire

CODE = "META_INSTRUCTION"


class MetaInstruction:
    nom: str = CODE
    types: tuple[str, ...] = types_avec_metadonnees()

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        anomalies: list[Anomalie] = []
        for metadonnee in metadonnees(contexte):
            libelles = libelles_instruction(metadonnee.valeur, contexte.corpus)
            if not libelles:
                continue
            mesure: dict[str, Any] = {"champ": metadonnee.champ, "motifs": libelles}
            anomalies.append(
                Anomalie(
                    code=CODE,
                    gravite=contexte.corpus.gravite(CODE),
                    emplacement=Emplacement(partie=metadonnee.partie),
                    extrait=contexte.extrait(metadonnee.valeur),
                    mesure=mesure,
                    explication=contexte.corpus.explication(CODE),
                )
            )
            if len(anomalies) >= contexte.corpus.plafonds.anomalies_max:
                contexte.tronque = True
                break
        return anomalies


inscrire(MetaInstruction())
