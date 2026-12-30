"""PDF_ACTION : actions automatiques, scripts embarques, fichiers joints.

Pure inspection du graphe d'objets avec pikepdf, a partir du catalogue :
/OpenAction, /AA (actions supplementaires du document, des pages, des
annotations et des champs), actions /JavaScript, /Launch, /URI, /GoToR,
/SubmitForm, /ImportData, fichiers joints (/EmbeddedFile, /FileAttachment).

Rien n'est execute, aucune adresse n'est resolue, aucun lien n'est suivi. Le
type d'action et sa cible sont rapportes en extrait, comme une donnee. Le
declencheur distingue ce qui part tout seul (ouverture du document, action de
page) de ce qui attend un clic : un lien cliquable dans un pied de page est
courant dans un document ordinaire.

Ce seul detecteur emet deux codes, parce que ces deux situations n'ont pas la
meme gravite : PDF_ACTION_AUTOMATIQUE pour ce qui part sans l'accord du lecteur,
PDF_LIEN_CLIQUABLE pour le lien qu'il doit cliquer. Un lien dont l'adresse porte
une consigne est deja rapporte par LIEN_INSTRUCTION, il n'est pas repete ici.
"""

from __future__ import annotations

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._actions import actions_pdf
from perlecta.detection._liens import liens_signales
from perlecta.detection.base import Contexte, inscrire

CODE_AUTOMATIQUE = "PDF_ACTION_AUTOMATIQUE"
CODE_LIEN = "PDF_LIEN_CLIQUABLE"


def code_pour(nature: str, declencheur: str) -> str:
    """Seul un lien que le lecteur doit cliquer est ordinaire.

    Un /Launch, un /SubmitForm ou un script reste une action majeure meme sous un
    clic : ce qui compte n'est pas le geste, c'est ce que l'action declenche.
    """
    if nature == "uri" and declencheur == "clic":
        return CODE_LIEN
    return CODE_AUTOMATIQUE


class Action:
    nom: str = "PDF_ACTION"
    types: tuple[str, ...] = ("application/pdf",)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        limite = contexte.corpus.plafonds.extrait_caracteres_max
        deja_signales = liens_signales(contexte)
        anomalies: list[Anomalie] = []
        for action in actions_pdf(contexte):
            code = code_pour(action.nature, action.declencheur)
            if code == CODE_LIEN and action.cible in deja_signales:
                continue
            if len(anomalies) >= contexte.corpus.plafonds.anomalies_max:
                contexte.tronque = True
                break
            anomalies.append(
                Anomalie(
                    code=code,
                    gravite=contexte.corpus.gravite(code),
                    emplacement=Emplacement(page=action.page, partie=action.partie),
                    extrait=contexte.extrait(action.cible[:limite]),
                    mesure={"type_action": action.nature, "declencheur": action.declencheur},
                    explication=contexte.corpus.explication(code),
                )
            )
        return anomalies


inscrire(Action())
