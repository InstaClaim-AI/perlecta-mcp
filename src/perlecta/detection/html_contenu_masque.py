"""HTML_CONTENU_MASQUE : texte cache d'une page HTML, d'une image SVG ou d'un Markdown.

Ces trois formats sont du texte : un automate lit le fichier entier, un humain
en lit le rendu. Les procedes sont ceux d'EML_CONTENU_MASQUE, plus ceux propres
au SVG : remplissage absent, texte hors de la vue, texte ecrit sans etre dessine.

Rien n'est execute ni charge. Une entite XML n'est pas resolue.
"""

from __future__ import annotations

from perlecta.contrat import Anomalie
from perlecta.detection._markdown import html_de_markdown
from perlecta.detection._masquage import anomalies_html
from perlecta.detection._texte import decoder_texte
from perlecta.detection.base import Contexte, inscrire
from perlecta.typage import MARKDOWN, TYPES_BALISES

CODE = "HTML_CONTENU_MASQUE"


class HtmlContenuMasque:
    nom: str = CODE
    types: tuple[str, ...] = TYPES_BALISES

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        texte = decoder_texte(contexte.octets)
        if contexte.type_detecte == MARKDOWN:
            texte = html_de_markdown(texte)
        anomalies = anomalies_html(contexte, texte, "corps", CODE)
        maximum = contexte.corpus.plafonds.anomalies_max
        if len(anomalies) > maximum:
            contexte.tronque = True
        return anomalies[:maximum]


inscrire(HtmlContenuMasque())
