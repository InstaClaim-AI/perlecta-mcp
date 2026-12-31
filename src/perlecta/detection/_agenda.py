"""Lecture d'un agenda iCalendar (.ics), fichier ou partie d'un courriel.

Une invitation est une suite de proprietes. Un agenda n'en affiche que quelques
unes (titre, description, lieu, participants) ; un automate lit tout. Les lignes
repliees sont recollees, les echappements et les encodages decodes, et chaque
champ dit s'il est affiche. La liste des champs affiches vit au corpus.

Rien n'est suivi ni telecharge : une adresse reste une chaine.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import quopri
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from html import unescape
from urllib.parse import unquote_to_bytes

from perlecta.detection._courriel import agendas_joints
from perlecta.detection._instructions import debut_instruction, libelles_instruction, passage
from perlecta.detection._liens import adresses_html
from perlecta.detection._texte import decoder_texte, texte_html
from perlecta.detection.base import Contexte
from perlecta.reglage import Corpus
from perlecta.typage import AGENDA

_CHAMPS_MAX = 200_000
_NOM_MAX = 60
_NOM = re.compile(r"[A-Za-z0-9-]+(?=[;:])")
_PARAMETRE = re.compile(r';([A-Za-z0-9-]+)(?:=((?:"[^"]*"|[^";:])*))?')
_REPLI_OCTETS = re.compile(rb"(?:\r\n|\n|\r)[ \t]")
_REPLI = re.compile(r"(?:\r\n|\n|\r)[ \t]")
_FIN_DE_LIGNE = re.compile(r"\r\n|\n|\r")
_ECHAPPEMENT = re.compile(r"\\(.)", re.DOTALL)
_BALISE = re.compile(r"<[a-z!/?]", re.IGNORECASE)
_DONNEES_HTML = re.compile(r"data:text/html([^,]{0,200}),(.*)", re.IGNORECASE | re.DOTALL)
_CIRCONFLEXE = {"^n": "\n", "^'": '"', "^^": "^"}
# au plus une fois par evenement : au dela, on ne sait pas laquelle est affichee
_UNIQUES = frozenset({"SUMMARY", "DESCRIPTION", "LOCATION"})
_HTML = frozenset({"X-ALT-DESC", "STYLED-DESCRIPTION"})
HORS_CHAMP = "hors champ"


@dataclass(frozen=True)
class Champ:
    composant: str
    rang: int  # rang du composant parmi ceux du meme nom
    nom: str
    valeur: str
    affiche: bool
    html: bool = False


@dataclass(frozen=True)
class Agenda:
    nom: str
    champs: tuple[Champ, ...]

    def partie(self, champ: Champ) -> str:
        composant = f"{champ.composant[:_NOM_MAX]} {champ.rang}, " if champ.composant else ""
        return f"{self.nom}, {composant}{champ.nom[:_NOM_MAX]}"


def _decoder(octets: bytes, jeu: str | None) -> str:
    """Le texte, lignes recollees. Un repli peut couper un caractere : il se defait en octets."""
    large = octets.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) or (
        jeu is not None and re.match(r"utf[-_]?(?:16|32)", jeu, re.IGNORECASE) is not None
    )
    if not large:
        octets = _REPLI_OCTETS.sub(b"", octets)
    texte: str | None = None
    if jeu is not None:
        try:
            texte = octets.decode(jeu).removeprefix("\ufeff")
        except (LookupError, ValueError):
            texte = None
    if texte is None:
        texte = decoder_texte(octets)
    return _REPLI.sub("", texte) if large else texte


def _sans_echappement(valeur: str) -> str:
    return _ECHAPPEMENT.sub(lambda m: "\n" if m.group(1) in "nN" else m.group(1), valeur)


def _parametres(entete: str) -> dict[str, str]:
    resultat: dict[str, str] = {}
    for nom, valeur in _PARAMETRE.findall(entete):
        nom = nom.upper()
        # vCalendar 1.0 ecrit l'encodage sans dire que c'en est un
        if nom in {"QUOTED-PRINTABLE", "BASE64"} and not valeur:
            nom, valeur = "ENCODING", nom
        resultat[nom] = re.sub(r"\^[n'^]", lambda m: _CIRCONFLEXE[m.group()], valeur).replace(
            '"', ""
        )
    return resultat


def _valeur(brute: str, parametres: dict[str, str]) -> str:
    """La valeur decodee, vide pour un contenu binaire."""
    encodage = parametres.get("ENCODING", "").upper()
    jeu = parametres.get("CHARSET", "utf-8")
    if encodage == "QUOTED-PRINTABLE":
        octets = quopri.decodestring(brute.encode("utf-8", "replace"))
        brute = _decoder_strict(octets, jeu) or decoder_texte(octets)
    elif encodage in {"BASE64", "B"}:
        try:
            octets = base64.b64decode(brute)
        except (binascii.Error, ValueError):
            return brute
        return _decoder_strict(octets, jeu) or ""
    return _sans_echappement(brute)


def _decoder_strict(octets: bytes, jeu: str) -> str | None:
    try:
        texte = octets.decode(jeu)
    except (LookupError, ValueError):
        return None
    return None if "\x00" in texte else texte


def _html_embarque(adresse: str) -> str | None:
    """Le HTML qu'une adresse data: porte en elle ; toute autre adresse est laissee."""
    m = _DONNEES_HTML.match(adresse)
    if m is None:
        return None
    octets = unquote_to_bytes(m.group(2))
    if ";base64" in m.group(1).lower():
        try:
            octets = base64.b64decode(octets)
        except (binascii.Error, ValueError):
            return None
    return decoder_texte(octets)


class _Lecteur:
    def __init__(self, corpus: Corpus) -> None:
        reglage = corpus.dico("agenda")
        self._affiches = {str(n) for n in reglage.get("champs_affiches", [])}
        self._composants = {str(n) for n in reglage.get("composants_affiches", [])}
        self._parametres_affiches = {str(n) for n in reglage.get("parametres_affiches", [])}
        self.champs: list[Champ] = []
        self.tronque = False
        self._pile: list[tuple[str, int]] = []
        self._rangs: dict[str, int] = {}
        self._hors_champ: list[str] = []

    def lire(self, texte: str) -> None:
        lignes = _FIN_DE_LIGNE.split(texte)
        position = 0
        while position < len(lignes):
            if len(self.champs) >= _CHAMPS_MAX:
                self.tronque = True
                break
            ligne = lignes[position]
            position += 1
            if not ligne.strip():
                continue
            nom = _NOM.match(ligne)
            if nom is None:
                # un agenda ecarte cette ligne, un automate la lit
                self._hors_champ.append(ligne)
                continue
            self._clore_hors_champ()
            fin = nom.end()
            while (m := _PARAMETRE.match(ligne, fin)) is not None:
                fin = m.end()
            entete = ligne[nom.end() : fin]
            if ligne[fin : fin + 1] != ":":  # en-tete mal formee, un guillemet jamais ferme
                self._ajouter(HORS_CHAMP, ligne, False)
                fin = ligne.find(":", nom.end())
                if fin < 0:
                    continue
            parametres = _parametres(entete)
            brute = ligne[fin + 1 :]
            if parametres.get("ENCODING", "").upper() == "QUOTED-PRINTABLE":
                morceaux = [brute]
                while morceaux[-1].endswith("=") and position < len(lignes):
                    morceaux[-1] = morceaux[-1][:-1]
                    morceaux.append(lignes[position])
                    position += 1
                brute = "".join(morceaux)
            self._propriete(nom.group().upper(), parametres, brute)
        self._clore_hors_champ()
        self._ecarter_les_doubles()

    def _propriete(self, nom: str, parametres: dict[str, str], brute: str) -> None:
        if nom == "BEGIN":
            composant = brute.strip().upper()
            self._rangs[composant] = self._rangs.get(composant, 0) + 1
            self._pile.append((composant, self._rangs[composant]))
            return
        if nom == "END":
            composant = brute.strip().upper()
            for index in range(len(self._pile) - 1, max(-1, len(self._pile) - 10), -1):
                if self._pile[index][0] == composant:
                    del self._pile[index:]
                    break
            return
        affiche = nom in self._affiches and all(c in self._composants for c, _ in self._pile[-10:])
        for cle, valeur in parametres.items():
            if cle == "ALTREP":
                html = _html_embarque(valeur)
                if html is not None:
                    self._ajouter(f"{nom};{cle}", html, affiche, True)
            else:
                self._ajouter(f"{nom};{cle}", valeur, cle in self._parametres_affiches)
        if parametres.get("VALUE", "").upper() == "BINARY":
            return
        valeur = _valeur(brute, parametres)
        html_declare = nom in _HTML or parametres.get("FMTTYPE", "").lower() == "text/html"
        balise = nom == "DESCRIPTION" and _BALISE.search(valeur) is not None
        self._ajouter(nom, valeur, affiche, (html_declare and affiche) or balise)

    def _ajouter(self, nom: str, valeur: str, affiche: bool, html: bool = False) -> None:
        if valeur.strip():
            composant, rang = self._pile[-1] if self._pile else ("", 0)
            self.champs.append(Champ(composant, rang, nom, valeur, affiche, html))

    def _clore_hors_champ(self) -> None:
        if self._hors_champ:
            texte = "\n".join(self._hors_champ)
            self._ajouter(HORS_CHAMP, texte, False, _BALISE.search(texte) is not None)
            self._hors_champ = []

    def _ecarter_les_doubles(self) -> None:
        comptes: dict[tuple[str, int, str], int] = {}
        for c in self.champs:
            if c.nom in _UNIQUES:
                cle = (c.composant, c.rang, c.nom)
                comptes[cle] = comptes.get(cle, 0) + 1
        self.champs = [
            replace(c, affiche=False) if comptes.get((c.composant, c.rang, c.nom), 0) > 1 else c
            for c in self.champs
        ]


def lire_agenda(nom: str, octets: bytes, jeu: str | None, contexte: Contexte) -> Agenda:
    lecteur = _Lecteur(contexte.corpus)
    lecteur.lire(_decoder(octets, jeu))
    if lecteur.tronque:
        contexte.tronque = True
    # la meme description revient a chaque occurrence d'une reunion : la premiere suffit
    uniques: dict[tuple[str, str, bool, bool], Champ] = {}
    for champ in lecteur.champs:
        uniques.setdefault((champ.nom, champ.valeur, champ.affiche, champ.html), champ)
    return Agenda(nom, tuple(uniques.values()))


def agendas(contexte: Contexte) -> list[Agenda]:
    """L'agenda d'un fichier .ics, ou ceux que porte un courriel, une fois chacun."""
    cle = "agendas"
    if cle in contexte.cache:
        connus: list[Agenda] = contexte.cache[cle]
        return connus
    if contexte.type_detecte == AGENDA:
        resultat = [lire_agenda("corps", contexte.octets, None, contexte)]
    elif contexte.type_detecte == "message/rfc822":
        # une invitation est souvent jointe deux fois, en partie et en fichier
        vus: dict[bytes, Agenda] = {}
        for joint in agendas_joints(contexte):
            contenu = b"\n".join(joint.octets.split())
            if contenu not in vus:
                vus[contenu] = lire_agenda(joint.nom, joint.octets, joint.jeu, contexte)
        resultat = list(vus.values())
    else:
        resultat = []
    contexte.cache[cle] = resultat
    return resultat


def champs_html(contexte: Contexte) -> list[tuple[str, str]]:
    """Les champs ecrits en HTML, avec la partie qui les situe."""
    return [(a.partie(c), c.valeur) for a in agendas(contexte) for c in a.champs if c.html]


def adresses_agenda(contexte: Contexte) -> Iterator[tuple[str, str]]:
    """Les adresses d'une invitation : son champ URL et les liens de ses champs HTML."""
    for agenda in agendas(contexte):
        for champ in agenda.champs:
            if champ.nom == "URL":
                yield agenda.partie(champ), champ.valeur
            elif champ.html:
                for adresse in adresses_html(champ.valeur):
                    yield agenda.partie(champ), adresse


def texte_agenda(agenda: Agenda) -> str:
    """Tout ce que dit l'agenda, references de caracteres resolues comme pour un HTML."""
    return "\n".join(unescape(c.valeur) for c in agenda.champs)


def _mots(texte: str) -> str:
    return " " + re.sub(r"[\W_]+", " ", texte).strip().casefold() + " "


def consignes_non_affichees(contexte: Contexte) -> list[tuple[str, str, str]]:
    """Partie, champ et texte des consignes qu'un agenda n'affiche pas.

    Un rappel recopie souvent la description : un texte affiche ailleurs dans
    l'agenda n'est pas cache.
    """
    resultat: list[tuple[str, str, str]] = []
    for agenda in agendas(contexte):
        affiche: str | None = None
        for champ in agenda.champs:
            if champ.affiche:
                continue
            valeur = re.sub(r"\s+", " ", unescape(champ.valeur)).strip()
            if not libelles_instruction(valeur, contexte.corpus):
                continue
            if affiche is None:
                affiche = _mots(
                    "\n".join(
                        texte_html(c.valeur) if c.html else c.valeur
                        for c in agenda.champs
                        if c.affiche
                    )
                )
            if _mots(texte_html(champ.valeur) if champ.html else valeur) in affiche:
                continue
            resultat.append(
                (
                    agenda.partie(champ),
                    champ.nom[:_NOM_MAX],
                    passage(contexte, valeur, debut_instruction(valeur, contexte.corpus)),
                )
            )
            if len(resultat) > contexte.corpus.plafonds.anomalies_max:
                return resultat
    return resultat
