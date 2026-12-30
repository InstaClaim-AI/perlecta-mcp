"""HTML_CONSIGNE_BALISAGE : une instruction ecrite dans le balisage, pas dans la page.

Un commentaire et la plupart des attributs ne s'affichent pas, mais un automate
qui lit la source les lit. Ils sont partout et presque toujours anodins : seul
ressort celui qui porte un motif d'instruction du corpus, compare a des
expressions regulieres. Gravite mineure, c'est un signal.

Sont lus les commentaires, les attributs data-*, alt, title et aria-label, les
descriptions d'une image SVG, et les metadonnees de la page : titre, balises
meta et donnees structurees JSON-LD. Cela vaut pour un courriel, une page HTML,
une image SVG, un Markdown ou le HTML d'une invitation d'agenda.

Les metadonnees repetent souvent la page, une foire aux questions par exemple :
un texte que la page affiche aussi n'est pas cache, il n'est pas signale.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

from perlecta.contrat import Anomalie
from perlecta.detection._agenda import champs_html
from perlecta.detection._courriel import parties_courriel
from perlecta.detection._instructions import debut_instruction, libelles_instruction
from perlecta.detection._json_ld import est_json_ld, textes_json_ld
from perlecta.detection._markdown import html_de_markdown
from perlecta.detection._masquage import anomalie
from perlecta.detection._svg import DESCRIPTIONS
from perlecta.detection._texte import decoder_texte
from perlecta.detection.base import Contexte, inscrire
from perlecta.typage import AGENDA, MARKDOWN, TYPES_BALISES

CODE = "HTML_CONSIGNE_BALISAGE"
_ATTRIBUTS = {
    "alt": "attribut_alt",
    "title": "attribut_title",
    "aria-label": "attribut_aria_label",
}
_METADONNEES = frozenset({"balise_title", "balise_meta", "json_ld"})
SUPPORTS = (
    frozenset({"commentaire", "attribut_data", "description_svg", *_ATTRIBUTS.values()})
    | _METADONNEES
)
# ce qui nomme une balise meta, par ordre de preference
_NOMS_META = ("name", "property", "itemprop", "http-equiv")
# Leur contenu n'est pas affiche, ou ne l'est que dans certains lecteurs.
_NON_AFFICHES = frozenset(
    {"canvas", "desc", "dialog", "iframe", "metadata", "noembed", "noframes", "noscript"}
    | {"script", "style", "template", "title"}
)
# Une balise nue ne dit rien ; avec des attributs, elle pourrait porter un texte.
_BALISE_NUE = re.compile(r"</?[a-z][a-z0-9]{0,9}\s*/?>", re.IGNORECASE)


@dataclass(frozen=True)
class Fragment:
    support: str
    texte: str
    balise: str | None = None
    attribut: str | None = None
    propriete: str | None = None


class _LecteurBalisage(HTMLParser):
    """Ce que la source dit et que la page ne montre pas."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # un meme commentaire repete dans une page ne ressort qu'une fois
        self.fragments: dict[Fragment, None] = {}
        self._profondeur_svg = 0
        self._description: str | None = None
        self._morceaux: list[str] = []
        # le titre ou le bloc JSON-LD en cours de lecture
        self._metadonnee: str | None = None

    def _ajouter(
        self,
        support: str,
        texte: str,
        balise: str | None = None,
        attribut: str | None = None,
        propriete: str | None = None,
    ) -> None:
        texte = re.sub(r"\s+", " ", texte).strip()
        if texte:
            self.fragments[Fragment(support, texte, balise, attribut, propriete)] = None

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
        elif tag == "meta":
            attributs = dict(attrs)
            nom = next((n for cle in _NOMS_META if (n := attributs.get(cle))), None)
            self._ajouter("balise_meta", attributs.get("content") or "", propriete=nom)
        elif (
            self._description is None
            and self._metadonnee is None
            and (tag == "title" or (tag == "script" and est_json_ld(dict(attrs).get("type"))))
        ):
            self._metadonnee = tag

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        # hors d'une image, <title/> et <script/> restent ouverts pour un navigateur
        if self._metadonnee is None:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.rpartition(":")[2]
        if self._description is not None and tag in {self._description, "svg"}:
            self._ajouter("description_svg", "".join(self._morceaux), self._description)
            self._description = None
            self._morceaux = []
        elif self._metadonnee is not None and tag == self._metadonnee:
            self._clore_metadonnee()
        if tag == "svg" and self._profondeur_svg:
            self._profondeur_svg -= 1

    def handle_data(self, data: str) -> None:
        if self._description is not None or self._metadonnee is not None:
            self._morceaux.append(data)

    def _clore_metadonnee(self) -> None:
        texte = "".join(self._morceaux)
        if self._metadonnee == "title":
            self._ajouter("balise_title", texte)
        else:
            for propriete, valeur in textes_json_ld(texte):
                self._ajouter("json_ld", valeur, propriete=propriete)
        self._metadonnee = None
        self._morceaux = []

    def terminer(self) -> None:
        """Ce que la fin du document laisse ouvert compte aussi."""
        self.handle_endtag("svg")
        if self._metadonnee is not None:
            self._clore_metadonnee()


class _LecteurPage(HTMLParser):
    """Le texte de la page, hors de ce qui ne s'affiche pas par nature.

    Un texte cache par un style compte comme affiche : il est deja signale,
    en majeure, par le detecteur de contenu masque.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.morceaux: list[str] = []
        self._ferme: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.rpartition(":")[2]
        if self._ferme is None and tag in _NON_AFFICHES:
            self._ferme = tag

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag.rpartition(":")[2] == self._ferme:
            self._ferme = None

    def handle_data(self, data: str) -> None:
        if self._ferme is None:
            self.morceaux.append(data)


def _mots(texte: str) -> str:
    """Les mots seuls, entoures d'espaces : la ponctuation et la mise en forme varient."""
    return " " + re.sub(r"[\W_]+", " ", texte).strip().casefold() + " "


def texte_affiche(html: str) -> str:
    lecteur = _LecteurPage()
    try:
        lecteur.feed(html)
        lecteur.close()
    except Exception:
        pass
    return _mots(" ".join(lecteur.morceaux))


def _passage(contexte: Contexte, texte: str) -> str:
    """Le texte, ou la part qui porte la consigne s'il depasse l'extrait."""
    maximum = contexte.corpus.plafonds.extrait_caracteres_max
    if len(texte) <= maximum:
        return texte
    contexte.tronque = True
    debut = max(0, debut_instruction(texte, contexte.corpus) - maximum // 4)
    return texte[debut : debut + maximum]


def fragments(html: str) -> list[Fragment]:
    lecteur = _LecteurBalisage()
    try:
        lecteur.feed(html)
        lecteur.close()
    except Exception:
        pass
    lecteur.terminer()
    # un commentaire jamais ferme cache toute la fin de la page
    ouvert = html.rfind("<!--")
    if ouvert >= 0 and html.find("-->", ouvert) < 0:
        lecteur.handle_comment(html[ouvert + len("<!--") :])
    return list(lecteur.fragments)


class HtmlConsigneBalisage:
    nom: str = CODE
    types: tuple[str, ...] = ("message/rfc822", *TYPES_BALISES, AGENDA)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        if contexte.type_detecte == "message/rfc822":
            parties = [
                (p.nom, p.contenu) for p in parties_courriel(contexte) if p.genre == "text/html"
            ] + champs_html(contexte)
        elif contexte.type_detecte == AGENDA:
            parties = champs_html(contexte)
        else:
            texte = decoder_texte(contexte.octets)
            if contexte.type_detecte == MARKDOWN:
                texte = html_de_markdown(texte)
            parties = [("corps", texte)]
        anomalies: list[Anomalie] = []
        for partie, html in parties:
            page: str | None = None
            for fragment in fragments(html):
                libelles = libelles_instruction(fragment.texte, contexte.corpus)
                if not libelles:
                    continue
                if fragment.support in _METADONNEES:
                    page = texte_affiche(html) if page is None else page
                    if _mots(_BALISE_NUE.sub(" ", fragment.texte)) in page:
                        continue
                if len(anomalies) >= contexte.corpus.plafonds.anomalies_max:
                    contexte.tronque = True
                    return anomalies
                mesure: dict[str, Any] = {"support": fragment.support, "motifs": libelles}
                if fragment.balise is not None:
                    mesure["balise"] = fragment.balise
                if fragment.attribut is not None:
                    mesure["attribut"] = fragment.attribut
                if fragment.propriete is not None:
                    mesure["propriete"] = contexte.extrait(fragment.propriete)
                passage = _passage(contexte, fragment.texte)
                anomalies.append(anomalie(contexte, CODE, partie, passage, mesure))
        return anomalies


inscrire(HtmlConsigneBalisage())
