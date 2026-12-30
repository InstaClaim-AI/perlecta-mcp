"""Lecture plafonnee d'une archive OOXML, commune a tous les formats bureautiques.

Un document Office est une archive ZIP de parties XML reliees entre elles. Elle
est lue avec un plafond d'expansion, un refus des chemins traversants et une
profondeur nulle (aucune archive imbriquee n'est ouverte). Une partie n'est lue
que si un lecteur la demande, bornee par le taux d'expansion du corpus et par le
volume total deja lu, tous formats confondus.

Chaque format a son lecteur, qui leve FormatAbsent si l'archive n'est pas la
sienne. Une archive qui porte plusieurs formats est lue par chacun d'eux : le
genre annonce ne decide pas de ce qui est examine.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar
from urllib.parse import unquote
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from perlecta.detection.base import Contexte, Indisponible

TYPE_ARCHIVE = "application/zip"
_ENTREES_MAX = 10_000
_TETE_MAX = 65_536
_PARTIES_PROPRIETES = re.compile(r"^docProps/(core|app|custom)\.xml$", re.IGNORECASE)
_DOCTYPES = tuple("<!DOCTYPE".encode(e) for e in ("utf-8", "utf-16-le", "utf-16-be"))
T = TypeVar("T")


class FormatAbsent(Indisponible):
    """L'archive ne porte pas le format que ce lecteur cherche."""


@dataclass(frozen=True)
class Relation:
    identifiant: str
    role: str  # dernier segment du type : worksheet, styles, slideLayout...
    cible: str  # nom reel dans l'archive ; pour un lien externe, l'adresse, jamais suivie
    externe: bool
    presente: bool


def _chemin_traversant(nom: str) -> bool:
    normalise = nom.replace("\\", "/")
    if normalise.startswith("/") or re.match(r"^[A-Za-z]:", normalise):
        return True
    return any(morceau in {"..", ""} for morceau in normalise.split("/")[:-1]) or (
        normalise.split("/")[-1] == ".."
    )


def nom_local(etiquette: object) -> str:
    """Le nom d'une balise ou d'un attribut sans son espace de noms.

    Les variantes stricte et transitoire d'OOXML ne different que par la.
    """
    return etiquette.rpartition("}")[2] if isinstance(etiquette, str) else ""


class Archive:
    def __init__(self, contexte: Contexte) -> None:
        self.contexte = contexte
        self.refusees: list[str] = []
        self._relations: dict[str, list[Relation]] = {}
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(contexte.octets))
            entrees = self._zip.infolist()
        except Exception as err:
            raise Indisponible("archive illisible") from err
        if len(entrees) > _ENTREES_MAX:
            contexte.tronque = True
            entrees = entrees[:_ENTREES_MAX]
        if any(_chemin_traversant(info.filename) for info in entrees):
            raise Indisponible("archive refusee : chemin traversant")
        self.entrees = {info.filename: info for info in entrees}
        # les noms de parties se comparent sans la casse
        self._reels = {nom.lower(): nom for nom in self.entrees}
        plafonds = contexte.corpus.plafonds
        self._taux_max = plafonds.expansion_archive_max
        self._reste = plafonds.taille_octets_max * plafonds.expansion_archive_max

    def reel(self, nom: str) -> str | None:
        """Le nom exact de cette partie dans l'archive, None si elle n'y est pas."""
        return nom if nom in self.entrees else self._reels.get(nom.lower())

    def noms(self, motif: re.Pattern[str]) -> list[str]:
        return sorted(n for n in self.entrees if motif.match(n))

    def lire(self, nom: str) -> bytes | None:
        """Les octets d'une partie ; None si elle manque, ou si un plafond la refuse.

        Un refus est retenu dans `refusees` et met `tronque` a vrai.
        """
        reel = self.reel(nom)
        if reel is None:
            return None
        info = self.entrees[reel]
        octets = None
        if (
            info.file_size / max(info.compress_size, 1) <= self._taux_max
            and info.file_size <= self._reste
        ):
            try:
                with self._zip.open(info) as flux:
                    octets = flux.read(info.file_size + 1)
            except Exception:
                octets = None
        # un en-tete qui ment sur la taille : on ne lit pas plus loin
        if octets is None or len(octets) > info.file_size:
            self.refusees.append(reel)
            self.contexte.tronque = True
            return None
        self._reste -= len(octets)
        return octets

    def lire_xml(self, nom: str) -> Element | None:
        """La racine XML d'une partie ; None si elle manque ou ne se lit pas.

        Une partie OOXML n'a jamais de DTD : une partie qui en porte une est
        refusee, donc aucune entite declaree par le document n'est resolue.
        """
        octets = self.lire(nom)
        if octets is None:
            return None
        if porte_dtd(octets):
            self.contexte.tronque = True
            return None
        try:
            return ElementTree.fromstring(octets)
        except (ElementTree.ParseError, ValueError, LookupError):
            self.contexte.tronque = True
            return None

    def racine(self, nom: str) -> str:
        """Le nom local de la balise racine, lu sur le seul debut de la partie."""
        reel = self.reel(nom)
        if reel is None:
            return ""
        lecteur: ElementTree.XMLPullParser[Element] = ElementTree.XMLPullParser(["start"])
        try:
            with self._zip.open(self.entrees[reel]) as flux:
                lecteur.feed(flux.read(_TETE_MAX))
            for evenement in lecteur.read_events():
                element: object = evenement[-1]
                if isinstance(element, Element):
                    return nom_local(element.tag)
        except Exception:
            return ""
        return ""

    def relations(self, nom: str = "") -> list[Relation]:
        """Les liens d'une partie vers les autres ; sans nom, ceux de l'archive entiere."""
        if nom in self._relations:
            return self._relations[nom]
        dossier, _, fichier = nom.rpartition("/")
        racine = self.lire_xml(posixpath.join(dossier, "_rels", f"{fichier}.rels"))
        liens: list[Relation] = []
        for element in racine if racine is not None else ():
            cible = element.get("Target")
            if not cible:
                continue
            externe = (element.get("TargetMode") or "").lower() == "external"
            reel = None
            if not externe:
                # une cible relative part du dossier de la partie ; ".." ne sort
                # jamais de l'archive
                chemin = posixpath.join("/", dossier, unquote(cible.replace("\\", "/")))
                cible = posixpath.normpath(chemin).lstrip("/")
                reel = self.reel(cible)
            liens.append(
                Relation(
                    identifiant=element.get("Id") or "",
                    role=(element.get("Type") or "").rpartition("/")[2],
                    cible=reel or cible,
                    externe=externe,
                    presente=reel is not None,
                )
            )
        self._relations[nom] = liens
        return liens

    def principale(self, racine: str, defaut: str) -> str | None:
        """La partie principale d'un format, reconnue a sa balise racine.

        Son nom est libre : la relation officeDocument de l'archive la designe.
        Le nom habituel est essaye ensuite, pour une archive sans relations.
        """
        annoncees = [r.cible for r in self.relations() if r.role == "officeDocument" and r.presente]
        for nom in (*annoncees, defaut):
            if self.racine(nom) == racine:
                return self.reel(nom)
        return None

    def proprietes(self) -> list[tuple[str, bytes]]:
        """Les parties de proprietes du paquet (docProps), avec leurs octets."""
        lues = [(nom, self.lire(nom)) for nom in self.noms(_PARTIES_PROPRIETES)]
        return [(nom, octets) for nom, octets in lues if octets is not None]


def porte_dtd(octets: bytes) -> bool:
    return any(marque in octets for marque in _DOCTYPES)


def ouvrir_archive(contexte: Contexte) -> Archive:
    """L'archive du document, ouverte une fois par analyse. Leve Indisponible."""
    cle = "archive"
    if cle not in contexte.cache:
        try:
            contexte.cache[cle] = Archive(contexte)
        except Indisponible as err:
            contexte.cache[cle] = err
    archive: Archive | Indisponible = contexte.cache[cle]
    if isinstance(archive, Indisponible):
        raise archive
    return archive


def reunir_formats(contexte: Contexte, lecteurs: list[Callable[[Contexte], list[T]]]) -> list[T]:
    """Ce que rend le lecteur de chaque format present dans l'archive."""
    ouvrir_archive(contexte)
    resultat: list[T] = []
    lus = 0
    refus: Indisponible | None = None
    for lecteur in lecteurs:
        try:
            resultat.extend(lecteur(contexte))
            lus += 1
        except FormatAbsent:
            continue
        except Indisponible as err:
            refus = refus or err
    if refus is not None:
        if not lus:
            raise refus
        contexte.tronque = True
    if not lus:
        raise Indisponible("archive sans document bureautique reconnu")
    return resultat
