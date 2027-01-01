"""LIEN_INSTRUCTION : l'adresse d'un lien porte une consigne pour un assistant.

Sont lus les liens d'un courriel HTML, d'une page, d'une image SVG, d'un
Markdown et d'une invitation d'agenda, et les liens a cliquer d'un PDF. Gravite
mineure : il faut un clic, ou un agent qui lit l'adresse, pour que la consigne
serve. Un lien de PDF rapporte ici ne l'est pas une seconde fois sous
PDF_LIEN_CLIQUABLE, d'ou l'inscription de ce detecteur avant PDF_ACTION.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._actions import actions_pdf
from perlecta.detection._agenda import adresses_agenda
from perlecta.detection._courriel import parties_courriel
from perlecta.detection._instructions import passage
from perlecta.detection._liens import ADRESSE_MAX, adresses_html, consigne_du_lien, liens_signales
from perlecta.detection._markdown import adresses_markdown, lectures_html, sans_code
from perlecta.detection._texte import decoder_texte
from perlecta.detection.base import Contexte, inscrire
from perlecta.typage import AGENDA, MARKDOWN, TYPES_BALISES

CODE = "LIEN_INSTRUCTION"
# caracteres d'adresse examines par document
_VOLUME_MAX = 5_000_000


def _liens_agenda(contexte: Contexte) -> Iterator[tuple[Emplacement, str]]:
    for partie, adresse in adresses_agenda(contexte):
        yield Emplacement(partie=partie), adresse


def _liens(contexte: Contexte) -> Iterator[tuple[Emplacement, str]]:
    if contexte.type_detecte == "application/pdf":
        for action in actions_pdf(contexte):
            if action.nature == "uri" and action.declencheur == "clic":
                yield Emplacement(page=action.page, partie=action.partie), action.cible
    elif contexte.type_detecte == "message/rfc822":
        for partie in parties_courriel(contexte):
            if partie.genre == "text/html":
                for adresse in adresses_html(partie.contenu):
                    yield Emplacement(partie=partie.nom), adresse
        yield from _liens_agenda(contexte)
    elif contexte.type_detecte == AGENDA:
        yield from _liens_agenda(contexte)
    else:
        texte = decoder_texte(contexte.octets)
        corps = Emplacement(partie="corps")
        if contexte.type_detecte == MARKDOWN:
            for lecture in sans_code(texte):
                for adresse in adresses_markdown(lecture):
                    yield corps, adresse
        for html in lectures_html(contexte):
            for adresse in adresses_html(html):
                yield corps, adresse


class LienInstruction:
    nom: str = CODE
    types: tuple[str, ...] = ("application/pdf", "message/rfc822", *TYPES_BALISES, AGENDA)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        corpus = contexte.corpus
        maximum = corpus.plafonds.extrait_caracteres_max
        signales = liens_signales(contexte)
        vus: set[tuple[Emplacement, str]] = set()
        anomalies: list[Anomalie] = []
        volume = 0
        for emplacement, adresse in _liens(contexte):
            volume += min(len(adresse), ADRESSE_MAX)
            if volume > _VOLUME_MAX:
                contexte.tronque = True
                break
            if (emplacement, adresse) in vus:
                continue
            vus.add((emplacement, adresse))
            consigne = consigne_du_lien(contexte, adresse)
            if consigne is None:
                continue
            if len(anomalies) >= corpus.plafonds.anomalies_max:
                contexte.tronque = True
                break
            mesure: dict[str, Any] = {
                "motifs": list(consigne.motifs),
                "vers_assistant": consigne.vers_assistant,
                "adresse": contexte.extrait(adresse[:maximum]),
            }
            if consigne.parametre:
                mesure["parametre"] = contexte.extrait(consigne.parametre[:maximum])
            anomalies.append(
                Anomalie(
                    code=CODE,
                    gravite=corpus.gravite(CODE),
                    emplacement=emplacement,
                    extrait=contexte.extrait(passage(contexte, consigne.texte, consigne.debut)),
                    mesure=mesure,
                    explication=corpus.explication(CODE),
                )
            )
            signales.add(adresse)
        return anomalies


inscrire(LienInstruction())
