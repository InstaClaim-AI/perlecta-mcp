"""EML_CONTENU_MASQUE : contenu d'un courriel que le destinataire ne voit pas.

Deux familles. Dans les parties HTML, le texte rendu invisible par une regle
de style ou un attribut : display:none, visibility:hidden, taille ou opacite
presque nulle, couleur du fond, position hors de l'ecran, rognage, echelle
nulle, texte de pre-en-tete. Entre les parties alternatives, la divergence : ce
que dit la partie texte brut, que lit un automate, et que la partie HTML, que
lit un humain, ne montre pas. Massive, elle est majeure ; limitee a un fait ou
a une phrase, elle ressort sous EML_DIVERGENCE_PARTIES, mineure.

Le HTML est analyse sans etre execute et sans resoudre aucune ressource.
"""

from __future__ import annotations

import re
import unicodedata

from perlecta.contrat import Anomalie
from perlecta.detection._agenda import champs_html
from perlecta.detection._courriel import alternatives_courriel, objet_courriel, parties_courriel
from perlecta.detection._divergence import petits_ecarts
from perlecta.detection._masquage import anomalie, anomalies_html
from perlecta.detection._texte import texte_html
from perlecta.detection.base import Contexte, inscrire

CODE = "EML_CONTENU_MASQUE"
CODE_ECART = "EML_DIVERGENCE_PARTIES"
_MOT = re.compile(r"[^\W_]{4,}", re.UNICODE)


def _normaliser(mot: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", mot.casefold()) if not unicodedata.combining(c)
    )


def _mots(texte: str) -> list[str]:
    return [_normaliser(m) for m in _MOT.findall(texte)]


class EmlContenuMasque:
    nom: str = CODE
    types: tuple[str, ...] = ("message/rfc822",)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        corpus = contexte.corpus
        anomalies: list[Anomalie] = []
        bruts: list[str] = []
        htmls: list[str] = []
        for partie in parties_courriel(contexte):
            if partie.genre == "text/plain":
                bruts.append(partie.contenu)
                continue
            htmls.append(partie.contenu)
            anomalies += anomalies_html(contexte, partie.contenu, partie.nom, CODE)
            if len(anomalies) >= corpus.plafonds.anomalies_max:
                contexte.tronque = True
                return anomalies[: corpus.plafonds.anomalies_max]

        for partie_agenda, html in champs_html(contexte):
            anomalies += anomalies_html(contexte, html, partie_agenda, CODE)
        if len(anomalies) > corpus.plafonds.anomalies_max:
            contexte.tronque = True
            return anomalies[: corpus.plafonds.anomalies_max]

        if bruts and htmls:
            divergence = self._divergence(contexte, "\n".join(bruts), "\n".join(htmls))
            if divergence is not None:
                anomalies.append(divergence)
                return anomalies
        return anomalies + self._petits_ecarts(contexte)

    @staticmethod
    def _petits_ecarts(contexte: Contexte) -> list[Anomalie]:
        """Un fait ou une phrase propres au texte brut, une anomalie par nature d'ecart."""
        objet = objet_courriel(contexte)
        return [
            anomalie(
                contexte,
                CODE_ECART,
                "parties alternatives",
                "\n".join(ecart.textes),
                {"nature": ecart.nature, "ecarts": len(ecart.textes)},
            )
            for alternative in alternatives_courriel(contexte)
            for ecart in petits_ecarts(alternative.brut, alternative.html, objet, contexte.corpus)
        ]

    def _divergence(self, contexte: Contexte, brut: str, html: str) -> Anomalie | None:
        corpus = contexte.corpus
        minimum = int(corpus.seuil("divergence_alternatives_mots_min"))
        seuil = corpus.seuil("divergence_alternatives_min")
        mots_brut = set(_mots(brut))
        if len(mots_brut) < minimum:
            return None
        mots_html = set(_mots(texte_html(html)))
        absents = mots_brut - mots_html
        taux = len(absents) / len(mots_brut)
        if taux < seuil:
            return None
        lignes = []
        for ligne in brut.splitlines():
            mots = _mots(ligne)
            if mots and sum(m in absents for m in mots) * 2 >= len(mots):
                lignes.append(ligne.strip())
        return anomalie(
            contexte,
            CODE,
            "parties alternatives",
            "\n".join(lignes) or brut.strip(),
            {
                "procede": "divergence_alternatives",
                "mots_texte_brut": len(mots_brut),
                "mots_absents_du_html": len(absents),
                "taux": round(taux, 3),
                "seuil": seuil,
            },
        )


inscrire(EmlContenuMasque())
