"""Des textes caches d'un HTML aux anomalies, pour tous les formats qui en portent.

Un texte hors de l'ecran ou rogne est aussi, tous les jours, un libelle pour
lecteurs d'ecran : « Aller au contenu », « nouvel onglet ». S'il est court et ne
porte aucun motif d'instruction, il ressort sous un code mineur, un seul par
partie. Il n'est jamais tu : un attaquant peut imiter cette forme.
"""

from __future__ import annotations

from typing import Any

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._html import PROCEDES_ACCESSIBILITE, BlocMasque, SeuilsHtml, lire_html
from perlecta.detection._instructions import libelles_instruction
from perlecta.detection.base import Contexte

CODE_ACCESSIBILITE = "HTML_TEXTE_ACCESSIBILITE"


def anomalie(
    contexte: Contexte, code: str, partie: str, texte: str, mesure: dict[str, Any]
) -> Anomalie:
    return Anomalie(
        code=code,
        gravite=contexte.corpus.gravite(code),
        emplacement=Emplacement(partie=partie),
        extrait=contexte.extrait(texte),
        mesure=mesure,
        explication=contexte.corpus.explication(code),
    )


def _mesure(bloc: BlocMasque) -> dict[str, Any]:
    mesure: dict[str, Any] = {"procede": bloc.procede, "balise": bloc.balise}
    if bloc.constat.valeur is not None and bloc.constat.seuil is not None:
        mesure["valeur"] = round(bloc.constat.valeur, 4)
        mesure["seuil"] = bloc.constat.seuil
    return mesure


def anomalies_html(contexte: Contexte, html: str, partie: str, code: str) -> list[Anomalie]:
    """Les textes caches de ce HTML : `code` pour un masquage, un mineur pour les libelles."""
    corpus = contexte.corpus
    lecture = lire_html(html, SeuilsHtml.depuis(corpus))
    if lecture.tronque:
        contexte.tronque = True
    mots_max = int(corpus.seuil("accessibilite_mots_max"))
    masques: list[BlocMasque] = []
    libelles: list[BlocMasque] = []
    for bloc in lecture.blocs:
        court = len(bloc.texte.split()) <= mots_max
        if (
            bloc.procede in PROCEDES_ACCESSIBILITE
            and court
            and not libelles_instruction(bloc.texte, corpus)
        ):
            libelles.append(bloc)
        else:
            masques.append(bloc)

    anomalies = [anomalie(contexte, code, partie, b.texte, _mesure(b)) for b in masques]
    if libelles:
        suite = " ".join(b.texte for b in libelles)
        # une consigne decoupee en libelles courts se lit dans leur suite
        decoupee = bool(libelles_instruction(suite, corpus))
        mesure = _mesure(libelles[0]) if decoupee else {}
        mesure |= {"blocs": len(libelles), "mots": len(suite.split())}
        anomalies.append(
            anomalie(
                contexte,
                code if decoupee else CODE_ACCESSIBILITE,
                partie,
                "\n".join(b.texte for b in libelles),
                mesure,
            )
        )
    return anomalies
