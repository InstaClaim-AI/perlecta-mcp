"""Le texte que porte l'adresse d'un lien, lu comme du texte.

Un bouton « Resumer avec l'IA » ouvre un assistant avec une consigne deja
ecrite dans son adresse : `?q=` ou `?prompt=`. Le lecteur n'en voit que le
libelle. L'adresse n'est jamais suivie ni resolue : elle est decoupee, decodee
un nombre borne de fois, et comparee aux motifs d'instruction du corpus.

Une adresse porte tous les jours du texte ordinaire : une recherche, un
message a partager, un nom de campagne. Vers un assistant declare au corpus,
un seul motif suffit. Ailleurs, il faut un motif que le corpus declare
suffisant, ou deux motifs differents.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote_plus

from perlecta.detection._instructions import compiler_motifs, motifs_instruction
from perlecta.detection.base import Contexte
from perlecta.reglage import Corpus

ADRESSE_MAX = 100_000
_DECODAGES_MAX = 3
_IMBRICATION_MAX = 3
_SCHEMA = re.compile(r"([a-z][a-z0-9+.-]*):", re.IGNORECASE)
# un courriel a ecrire, un numero, un script ou un document embarque
_SCHEMAS_ECARTES = frozenset({"mailto", "sms", "tel", "javascript", "data", "blob", "cid"})
# un navigateur accepte https:/hote et https:\\hote
_HOTE = re.compile(r"(?:https?:[/\\]*|[/\\]{2,})([^/\\?#]*)", re.IGNORECASE)
_ADRESSE_WEB = re.compile(r"\s*(?:https?:)?[/\\]{2}", re.IGNORECASE)
_ADRESSE_CITEE = re.compile(r"https?://\S+", re.IGNORECASE)
_BLANCS_ET_CONTROLES = "".join(map(chr, range(0x21)))


@dataclass(frozen=True)
class ConsigneDeLien:
    texte: str
    debut: int
    motifs: tuple[str, ...]
    vers_assistant: bool
    parametre: str | None


class _LecteurLiens(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.adresses: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.rpartition(":")[2] in {"a", "area"}:
            self.adresses += [v for cle, v in attrs if v and cle.rpartition(":")[2] == "href"]


def adresses_html(html: str) -> list[str]:
    lecteur = _LecteurLiens()
    try:
        lecteur.feed(html)
        lecteur.close()
    except Exception:
        pass
    return lecteur.adresses


def liens_signales(contexte: Contexte) -> set[str]:
    """Les adresses deja rapportees pour leur consigne."""
    signales: set[str] = contexte.cache.setdefault("liens.signales", set())
    return signales


def _vers_assistant(adresse: str, corpus: Corpus) -> bool:
    m = _HOTE.match(adresse)
    if not m:
        return False
    hote = unquote_plus(m.group(1)).rpartition("@")[2].partition(":")[0].rstrip(".").lower()
    return any(
        hote == domaine or hote.endswith("." + domaine)
        for domaine in corpus.dico("lien_instruction").get("assistants", [])
    )


def _decoder(texte: str) -> str:
    for _ in range(_DECODAGES_MAX):
        decode = unquote_plus(texte)
        if decode == texte:
            break
        texte = decode
    if not texte.isascii():
        # un caractere invisible couperait un mot sans se voir
        texte = "".join(c for c in texte if unicodedata.category(c) != "Cf")
    return re.sub(r"\s+", " ", texte).strip()


def _juger(
    texte: str, parametre: str | None, vers_assistant: bool, corpus: Corpus
) -> ConsigneDeLien | None:
    mots_min = int(corpus.seuil("lien_instruction_mots_min"))
    if len(texte.split(None, mots_min)) < mots_min:
        return None
    reglage = corpus.dico("lien_instruction")
    motifs = motifs_instruction(corpus)
    if vers_assistant:
        ecartes = set(reglage.get("sans_portee_vers_assistant", []))
        motifs = [m for m in motifs if m[1] not in ecartes]
        motifs += compiler_motifs(corpus, "lien_instruction", reglage.get("motifs_assistant", []))
    # la page a resumer est citee par son adresse, dont les mots ne sont pas une consigne
    lisible = _ADRESSE_CITEE.sub(lambda m: " " * len(m.group()), texte)
    trouves = [(libelle, m.start()) for motif, libelle in motifs if (m := motif.search(lisible))]
    libelles = tuple(dict.fromkeys(libelle for libelle, _ in trouves))
    suffit = (
        bool(libelles)
        if vers_assistant
        else (len(libelles) > 1 or not set(libelles).isdisjoint(reglage.get("suffisants", [])))
    )
    if not suffit:
        return None
    debut = min(position for _, position in trouves)
    return ConsigneDeLien(texte, debut, libelles, vers_assistant, parametre)


def _consigne(adresse: str, corpus: Corpus, imbrication: int = 0) -> ConsigneDeLien | None:
    # un navigateur ignore ces blancs dans une adresse
    adresse = re.sub(r"[\t\r\n]", "", adresse).strip(_BLANCS_ET_CONTROLES)
    schema = _SCHEMA.match(adresse)
    if schema and schema.group(1).lower() in _SCHEMAS_ECARTES:
        return None
    vers_assistant = _vers_assistant(adresse, corpus)
    avant, _, fragment = adresse.partition("#")
    for morceau in avant.partition("?")[2].split("&"):
        nom, _, valeur = morceau.partition("=")
        if imbrication < _IMBRICATION_MAX:
            # un lien de suivi ou de protection porte l'adresse finale en parametre
            interne = unquote_plus(valeur)
            if _ADRESSE_WEB.match(interne):
                trouvee = _consigne(interne, corpus, imbrication + 1)
                if trouvee:
                    return trouvee
        for texte, parametre in ((valeur, _decoder(nom)), (nom, None)):
            trouvee = _juger(_decoder(texte), parametre, vers_assistant, corpus)
            if trouvee:
                return trouvee
    return _juger(_decoder(fragment), None, vers_assistant, corpus)


def consigne_du_lien(contexte: Contexte, adresse: str) -> ConsigneDeLien | None:
    """La consigne que porte cette adresse, None si elle n'en porte pas."""
    if "?" not in adresse and "#" not in adresse:
        return None
    if len(adresse) > ADRESSE_MAX:
        contexte.tronque = True
        adresse = adresse[:ADRESSE_MAX]
    return _consigne(adresse, contexte.corpus)
