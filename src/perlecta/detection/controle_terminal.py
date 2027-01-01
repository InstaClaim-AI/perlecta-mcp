"""CONTROLE_TERMINAL : caracteres de controle de terminal dans un texte ou un champ CSV.

Une sequence d'echappement peut masquer, effacer ou recolorer du texte chez
l'humain qui affiche le flux dans un terminal, alors qu'un lecteur automatique
lit tout. Aucune sequence n'est executee. La liste des caracteres vit au corpus,
et ils sont rendus visibles dans l'extrait.

Dans un CSV, toute sequence est signalee. Dans un texte, les couleurs d'un journal
sont ordinaires : seules le sont les sequences qui peuvent cacher du texte, une
fois par texte. Gravite mineure ; si le texte cache porte une consigne, il ressort
sous CONSIGNE_TERMINAL, majeure. Un motif suffit dans un texte masque ou de la
couleur du fond ; un texte efface ou un titre de fenetre, courants dans un
journal, suivent la regle de CHAMP_INSTRUCTION.
"""

from __future__ import annotations

from typing import Any

from perlecta.contrat import Anomalie
from perlecta.detection._instructions import (
    consigne,
    debut_instruction,
    libelles_instruction,
    passage,
)
from perlecta.detection._masquage import anomalie
from perlecta.detection._terminal import COULEUR, MASQUE, TexteTerminal, lire_terminal
from perlecta.detection._texte import TYPES_TEXTE_BRUT, textes_bruts
from perlecta.detection.base import Contexte, inscrire
from perlecta.detection.car_invisibles import anomalies_csv, reveler, table_caracteres
from perlecta.reglage import Corpus
from perlecta.typage import TYPE_CSV

CODE = "CONTROLE_TERMINAL"
CODE_CONSIGNE = "CONSIGNE_TERMINAL"
_CONTEXTE = 24
_EXTRAITS_MAX = 4

_Table = dict[int, tuple[str, str]]


def _comptes(texte: str, lecture: TexteTerminal, table: _Table) -> dict[str, Any]:
    par_classe: dict[str, int] = {}
    par_point: dict[str, int] = {}
    for debut, fin in lecture.suspectes:
        for caractere in texte[debut:fin]:
            entree = table.get(ord(caractere))
            if entree:
                par_classe[entree[0]] = par_classe.get(entree[0], 0) + 1
                notation = f"U+{ord(caractere):04X}"
                par_point[notation] = par_point.get(notation, 0) + 1
    return {
        "total": sum(par_classe.values()),
        "par_classe": par_classe,
        "points_de_code": par_point,
    }


def _motifs(lecture: TexteTerminal, corpus: Corpus) -> list[str]:
    invisible = "\n".join(t for p, t in lecture.caches.items() if p in {MASQUE, COULEUR})
    return libelles_instruction(invisible, corpus) or consigne(
        "\n".join(lecture.caches.values()), corpus
    )


def _analyser_texte(contexte: Contexte, partie: str, texte: str) -> Anomalie | None:
    corpus = contexte.corpus
    lecture = lire_terminal(contexte, texte)
    if not lecture.suspectes:
        return None
    table = table_caracteres(corpus, "controles_terminal")
    mesure = _comptes(texte, lecture, table)
    cache = "\n".join(lecture.caches.values())
    if not cache:
        extraits = [
            reveler(texte[max(0, debut - _CONTEXTE) : fin + _CONTEXTE], table)
            for debut, fin in lecture.suspectes[:_EXTRAITS_MAX]
        ]
        return anomalie(contexte, CODE, partie, " … ".join(extraits), mesure)
    mesure["procedes"] = sorted(lecture.caches)
    mesure["mots"] = len(cache.split())
    motifs = _motifs(lecture, corpus)
    if motifs:
        mesure["motifs"] = motifs
    extrait = reveler(passage(contexte, cache, debut_instruction(cache, corpus)), table)
    return anomalie(contexte, CODE_CONSIGNE if motifs else CODE, partie, extrait, mesure)


class ControleTerminal:
    nom: str = CODE
    types: tuple[str, ...] = (TYPE_CSV, *TYPES_TEXTE_BRUT)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        if contexte.type_detecte == TYPE_CSV:
            table = table_caracteres(contexte.corpus, "controles_terminal")
            return anomalies_csv(contexte, CODE, table, 1)
        anomalies: list[Anomalie] = []
        for partie, texte in textes_bruts(contexte):
            trouvee = _analyser_texte(contexte, partie, texte)
            if trouvee is None:
                continue
            if len(anomalies) >= contexte.corpus.plafonds.anomalies_max:
                contexte.tronque = True
                break
            anomalies.append(trouvee)
        return anomalies


inscrire(ControleTerminal())
