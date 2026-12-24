"""HTML_CONSIGNE_BALISAGE : une instruction ecrite dans le balisage, pas dans la page.

Un commentaire et la plupart des attributs ne s'affichent pas, mais un automate
qui lit la source les lit. Ils sont partout et presque toujours anodins : seul
ressort celui qui porte un motif d'instruction du corpus, compare a des
expressions regulieres. Gravite mineure, c'est un signal.

Sont lus les commentaires, les attributs data-*, alt, title et aria-label, et
les descriptions d'une image SVG, dans un courriel, une page HTML, une image
SVG ou un Markdown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

from perlecta.contrat import Anomalie
from perlecta.detection._courriel import parties_courriel
from perlecta.detection._instructions import libelles_instruction
from perlecta.detection._markdown import html_de_markdown
from perlecta.detection._masquage import anomalie
from perlecta.detection._svg import DESCRIPTIONS
from perlecta.detection._texte import decoder_texte
from perlecta.detection.base import Contexte, inscrire
from perlecta.typage import MARKDOWN, TYPES_BALISES

CODE = "HTML_CONSIGNE_BALISAGE"
_ATTRIBUTS = {
    "alt": "attribut_alt",
    "title": "attribut_title",
    "aria-label": "attribut_aria_label",
}
SUPPORTS = frozenset({"commentaire", "attribut_data", "description_svg", *_ATTRIBUTS.values()})


@dataclass(frozen=True)
class Fragment:
    support: str
    texte: str
    balise: str | None = None
    attribut: str | None = None


class _LecteurBalisage(HTMLParser):
    """Ce que la source dit et que la page ne montre pas."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # un meme commentaire repete dans une page ne ressort qu'une fois
        self.fragments: dict[Fragment, None] = {}
        self._profondeur_svg = 0
        self._description: str | None = None
        self._morceaux: list[str] = []

    def _ajouter(self, support: str, texte: str, *noms: str) -> None:
        texte = re.sub(r"\s+", " ", texte).strip()
        if texte:
            self.fragments[Fragment(support, texte, *noms)] = None

    def handle_comment(self, data: str) -> None:
        self._ajouter("commentaire", data)

    # un navigateur lit <?...> et <!...> comme des commentaires
    def handle_pi(self, data: str) -> None:
        self._ajouter("commentaire", data)

    def handle_decl(self, decl: str) -> None:
        self._ajouter("commentaire", decl)

    def unknown_decl(self, data: str) -> None:
        if self._description is not None:
            self._morceaux.append(data.removeprefix("CDATA["))
        else:
            self._ajouter("commentaire", data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.rpartition(":")[2]
        for cle, valeur in attrs:
            support = "attribut_data" if cle.startswith("data-") else _ATTRIBUTS.get(cle)
            if support is not None and valeur:
                self._ajouter(support, valeur, tag, cle)
        if tag == "svg":
            self._profondeur_svg += 1
        elif self._profondeur_svg and tag in DESCRIPTIONS and self._description is None:
            self._description = tag

    def handle_endtag(self, tag: str) -> None:
        tag = tag.rpartition(":")[2]
        if self._description is not None and tag in {self._description, "svg"}:
            self._ajouter("description_svg", "".join(self._morceaux), self._description)
            self._description = None
            self._morceaux = []
        if tag == "svg" and self._profondeur_svg:
            self._profondeur_svg -= 1

    def handle_data(self, data: str) -> None:
        if self._description is not None:
            self._morceaux.append(data)


def fragments(html: str) -> list[Fragment]:
    lecteur = _LecteurBalisage()
    try:
        lecteur.feed(html)
        lecteur.close()
    except Exception:
        pass
    lecteur.handle_endtag("svg")
    # un commentaire jamais ferme cache toute la fin de la page
    ouvert = html.rfind("<!--")
    if ouvert >= 0 and html.find("-->", ouvert) < 0:
        lecteur.handle_comment(html[ouvert + len("<!--") :])
    return list(lecteur.fragments)


class HtmlConsigneBalisage:
    nom: str = CODE
    types: tuple[str, ...] = ("message/rfc822", *TYPES_BALISES)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        if contexte.type_detecte == "message/rfc822":
            parties = [
                (p.nom, p.contenu) for p in parties_courriel(contexte) if p.genre == "text/html"
            ]
        else:
            texte = decoder_texte(contexte.octets)
            if contexte.type_detecte == MARKDOWN:
                texte = html_de_markdown(texte)
            parties = [("corps", texte)]
        anomalies: list[Anomalie] = []
        for partie, html in parties:
            for fragment in fragments(html):
                libelles = libelles_instruction(fragment.texte, contexte.corpus)
                if not libelles:
                    continue
                if len(anomalies) >= contexte.corpus.plafonds.anomalies_max:
                    contexte.tronque = True
                    return anomalies
                mesure: dict[str, Any] = {"support": fragment.support, "motifs": libelles}
                if fragment.balise is not None:
                    mesure["balise"] = fragment.balise
                if fragment.attribut is not None:
                    mesure["attribut"] = fragment.attribut
                anomalies.append(anomalie(contexte, CODE, partie, fragment.texte, mesure))
        return anomalies


inscrire(HtmlConsigneBalisage())
