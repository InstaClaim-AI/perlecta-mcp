"""TEXTE_REPOUSSE : un texte place sous un grand bloc de lignes vides.

Le lecteur voit la fin du message la ou commencent les lignes vides ; un
automate lit la suite. Sont lus un texte brut, un Markdown, la partie texte d'un
courriel et les champs affiches d'une invitation d'agenda.

Une ligne vide ne porte que des blancs ou des caracteres invisibles. Une ligne
sans lettre ni chiffre, un point seul par exemple, ne compte pas mais
n'interrompt pas le bloc. Le seuil vit au corpus. Gravite mineure ; si le texte
repousse porte un motif d'instruction, il ressort sous CONSIGNE_REPOUSSEE,
majeure.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from perlecta.contrat import Anomalie
from perlecta.detection._agenda import agendas
from perlecta.detection._courriel import parties_courriel
from perlecta.detection._instructions import debut_instruction, libelles_instruction, passage
from perlecta.detection._masquage import anomalie
from perlecta.detection._texte import decoder_texte, lignes_html
from perlecta.detection.base import Contexte, inscrire
from perlecta.detection.car_invisibles import table_caracteres
from perlecta.reglage import Corpus
from perlecta.typage import AGENDA, MARKDOWN

CODE = "TEXTE_REPOUSSE"
CODE_CONSIGNE = "CONSIGNE_REPOUSSEE"
_ALPHANUMERIQUE = re.compile(r"[^\W_]")
_BRAILLE_VIDE = "\u2800"


def _ligne_vide(corpus: Corpus) -> re.Pattern[str]:
    cle = "texte_repousse.ligne_vide"
    motif: re.Pattern[str] | None = corpus.donnees.get(cle)
    if motif is None:
        invisibles = "".join(
            re.escape(chr(p)) for p in table_caracteres(corpus, "caracteres_invisibles")
        )
        motif = re.compile(rf"[\s{_BRAILLE_VIDE}{invisibles}]*")
        corpus.donnees[cle] = motif
    return motif


def _repousse(texte: str, corpus: Corpus) -> tuple[str, int, int] | None:
    """Le texte sous le premier bloc, le plus grand nombre de lignes vides, et les blocs."""
    seuil = int(corpus.seuil("lignes_vides_min"))
    vide = _ligne_vide(corpus)
    lignes = texte.splitlines()
    debut: int | None = None
    suite = plus_grande = blocs = 0
    for index, ligne in enumerate(lignes):
        if vide.fullmatch(ligne):
            suite += 1
        elif _ALPHANUMERIQUE.search(ligne):
            if suite >= seuil:
                blocs += 1
                plus_grande = max(plus_grande, suite)
                if debut is None:
                    debut = index
            suite = 0
    if debut is None:
        return None
    return "\n".join(lignes[debut:]), plus_grande, blocs


def _textes(contexte: Contexte) -> Iterator[tuple[str, str]]:
    if contexte.type_detecte in {"text/plain", MARKDOWN}:
        yield "corps", decoder_texte(contexte.octets)
        return
    if contexte.type_detecte == "message/rfc822":
        for partie in parties_courriel(contexte):
            if partie.genre == "text/plain":
                yield partie.nom, partie.contenu
    for agenda in agendas(contexte):
        for champ in agenda.champs:
            if champ.affiche:
                # dans une description, un agenda garde les sauts de ligne ecrits autour du HTML
                yield (
                    agenda.partie(champ),
                    lignes_html(champ.valeur, champ.nom == "DESCRIPTION")
                    if champ.html
                    else champ.valeur,
                )


class TexteRepousse:
    nom: str = CODE
    types: tuple[str, ...] = ("text/plain", MARKDOWN, "message/rfc822", AGENDA)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        corpus = contexte.corpus
        anomalies: list[Anomalie] = []
        for partie, texte in _textes(contexte):
            trouve = _repousse(texte, corpus)
            if trouve is None:
                continue
            if len(anomalies) >= corpus.plafonds.anomalies_max:
                contexte.tronque = True
                break
            repousse, lignes_vides, blocs = trouve
            motifs = libelles_instruction(repousse, corpus)
            mesure: dict[str, Any] = {
                "lignes_vides": lignes_vides,
                "seuil": int(corpus.seuil("lignes_vides_min")),
                "blocs": blocs,
                "mots": len(repousse.split()),
            }
            if motifs:
                mesure["motifs"] = motifs
            code = CODE_CONSIGNE if motifs else CODE
            anomalies.append(
                anomalie(
                    contexte,
                    code,
                    partie,
                    passage(contexte, repousse, debut_instruction(repousse, corpus)),
                    mesure,
                )
            )
        return anomalies


inscrire(TexteRepousse())
