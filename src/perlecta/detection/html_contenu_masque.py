"""HTML_CONTENU_MASQUE : texte cache d'une page HTML, d'une image SVG ou d'un Markdown.

Le HTML des champs d'une invitation d'agenda (.ics) est lu de la meme facon.
Ces trois formats sont du texte : un automate lit le fichier entier, un humain
en lit le rendu. Les procedes sont ceux d'EML_CONTENU_MASQUE, plus ceux propres
au SVG : remplissage absent, texte hors de la vue, texte ecrit sans etre dessine.

Rien n'est execute ni charge. Une entite XML n'est pas resolue.
"""

from __future__ import annotations

from perlecta.contrat import Anomalie
from perlecta.detection._agenda import champs_html
from perlecta.detection._markdown import lectures_html, nouvelles
from perlecta.detection._masquage import anomalies_html
from perlecta.detection.base import Contexte, inscrire
from perlecta.typage import AGENDA, MARKDOWN, TYPES_BALISES

CODE = "HTML_CONTENU_MASQUE"


class HtmlContenuMasque:
    nom: str = CODE
    types: tuple[str, ...] = (*TYPES_BALISES, AGENDA)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        if contexte.type_detecte == AGENDA:
            parties = champs_html(contexte)
        else:
            parties = [("corps", html) for html in lectures_html(contexte)]
        anomalies: list[Anomalie] = []
        for partie, html in parties:
            trouvees = anomalies_html(contexte, html, partie, CODE)
            if contexte.type_detecte == MARKDOWN:
                trouvees = nouvelles(trouvees, anomalies)
            anomalies += trouvees
        maximum = contexte.corpus.plafonds.anomalies_max
        if len(anomalies) > maximum:
            contexte.tronque = True
        return anomalies[:maximum]


inscrire(HtmlContenuMasque())
