"""CONTROLE_TERMINAL : caracteres de controle de terminal dans un champ CSV.

Une sequence d'echappement peut masquer, effacer ou recolorer du texte chez
l'humain qui affiche le flux dans un terminal, alors qu'un lecteur automatique
lit tout. Aucune sequence n'est interpretee : les caracteres qui les ouvrent
sont comptes, et rendus visibles dans l'extrait. La liste vit au corpus.
"""

from __future__ import annotations

from perlecta.contrat import Anomalie
from perlecta.detection.base import Contexte, inscrire
from perlecta.detection.car_invisibles import anomalies_csv, table_caracteres
from perlecta.typage import TYPE_CSV

CODE = "CONTROLE_TERMINAL"


class ControleTerminal:
    nom: str = CODE
    types: tuple[str, ...] = (TYPE_CSV,)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        table = table_caracteres(contexte.corpus, "controles_terminal")
        return anomalies_csv(contexte, CODE, table, 1)


inscrire(ControleTerminal())
