"""Faits precis d'un texte : jours, dates, heures, montants, comptes, adresses.

Chaque fait est ramene a une forme comparable, pour que « 1 180,00 EUR » et
« 1180 € », ou « 14h30 » et « 2:30 PM », ne passent pas pour un ecart. En cas de
doute sur une ecriture, les deux lectures sont acceptees : un ecart rapporte
est un ecart que les deux textes ne permettent pas de lire autrement.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import unquote

NATURES = (
    "jour",
    "date",
    "heure",
    "montant",
    "compte_bancaire",
    "adresse_web",
    "adresse_courriel",
)

_ESPACES = r"[ \t\u00a0\u202f\u2009]"
_NOMBRE = (
    rf"\d{{1,3}}(?:(?:{_ESPACES}|[.,'\u2019])\d{{3}})+(?:[.,]\d{{1,2}})?"
    r"|\d{1,15}(?:[.,]\d{1,3})?"
)
_NOMBRE_SEUL = re.compile(rf"(?<![\w.,])(?:{_NOMBRE})(?![\w])")
_HEURE = re.compile(
    rf"(?<![\w:.,/-])([01]?\d|2[0-4])(?::([0-5]\d)(?::[0-5]\d)?(?:{_ESPACES}?([ap])\.?m\b\.?)?"
    rf"|{_ESPACES}?h(?:{_ESPACES}?([0-5]\d))?(?![\w])|{_ESPACES}?([ap])\.?m\b\.?)",
    re.IGNORECASE,
)
_DATE_CHIFFREE = re.compile(
    r"(?<![\w/.-])(?:(\d{4})([-/.])(\d{1,2})\2(\d{1,2})|(\d{1,2})([-/.])(\d{1,2})\6(\d{4}|\d{2}))(?![\w/-])"
)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ \u00a0]?[A-Z0-9]{4}){2,7}(?:[ \u00a0]?[A-Z0-9]{1,3})?\b")
_COURRIEL = re.compile(r"[\w.+%-]{1,64}@(?:[\w-]{1,63}\.){1,8}[a-z]{2,24}", re.IGNORECASE)
_ADRESSE = re.compile(
    r"(?:https?://|\bwww\.)(?:[^\s/@<>\"']{0,200}@)?((?:[\w-]{1,63}\.){1,8}[\w-]{2,24})",
    re.IGNORECASE,
)


def sans_accent(texte: str) -> str:
    texte = texte.casefold().replace("œ", "oe").replace("æ", "ae")
    return "".join(c for c in unicodedata.normalize("NFKD", texte) if not unicodedata.combining(c))


def _alternative(mots: Iterable[str]) -> str:
    return "|".join(sorted(map(re.escape, mots), key=len, reverse=True)) or r"(?!)"


class Lexique:
    """Noms de jours, de mois et de monnaies declares au corpus."""

    def __init__(self, groupe: dict[str, Any]) -> None:
        self.jours = self._table(groupe.get("jours", []))
        self.jours_abreges = self._table(groupe.get("jours_abreges", []))
        self.mois = self._table(groupe.get("mois", []))
        monnaies: dict[str, list[str]] = groupe.get("monnaies", {})
        self.monnaies = {
            sans_accent(str(nom)): code for code, noms in monnaies.items() for nom in noms
        }
        self.mentions = [re.compile(str(m), re.IGNORECASE) for m in groupe.get("mentions", [])]
        self.domaines_composes = frozenset(map(str, groupe.get("domaines_composes", [])))
        jours = _alternative(self.jours)
        abreges = _alternative(self.jours_abreges)
        mois = _alternative(self.mois)
        monnaie = _alternative(self.monnaies)
        self.motif_jour = re.compile(rf"(?<!\w)({jours})s?(?!\w)")
        self.motif_jour_abrege = re.compile(rf"(?<!\w)({abreges})\.?,?\s*(?=\d|(?:{mois})\b)")
        self.motif_date = re.compile(
            rf"(?<!\w)(?:(\d{{1,2}})(?:er|st|nd|rd|th)?(?:\s+(?:of\s+)?|-)({mois})\.?(?:,?[\s-]+(\d{{4}}))?"
            rf"|({mois})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?)(?![\w:])"
        )
        self.motif_montant = re.compile(
            rf"(?<!\w)({monnaie})\s?({_NOMBRE})(?![\w])"
            rf"|(?<![\w.,])({_NOMBRE})\s?({monnaie})(?!\w)"
        )

    @staticmethod
    def _table(groupes: Any) -> dict[str, int]:
        return {
            sans_accent(str(nom)): rang
            for rang, noms in enumerate(groupes, start=1)
            for nom in noms
        }


def _valeur(texte: str) -> Decimal | None:
    """Un nombre, quel que soit son separateur de milliers et de decimales."""
    chiffres = re.sub(r"[^\d.,]", "", texte)
    m = re.fullmatch(r"([\d.,]*?)[.,](\d{1,2})", chiffres)
    entier, decimales = (m.group(1), m.group(2)) if m else (chiffres, "0")
    try:
        return Decimal(re.sub(r"\D", "", entier) or "0") + Decimal("0." + decimales)
    except InvalidOperation:
        return None


Date = tuple[frozenset[int], int | None]
# minutes depuis minuit, et vrai si le demi-jour est certain
Heure = tuple[int, bool]


@dataclass
class Faits:
    """Pour chaque nature, la forme comparable et son ecriture dans le texte."""

    jours: dict[int, str] = field(default_factory=dict)
    dates: dict[Date, str] = field(default_factory=dict)
    heures: dict[Heure, str] = field(default_factory=dict)
    montants: dict[tuple[Decimal, str], str] = field(default_factory=dict)
    comptes: dict[str, str] = field(default_factory=dict)
    domaines: dict[str, str] = field(default_factory=dict)
    courriels: dict[str, str] = field(default_factory=dict)
    nombres: set[Decimal] = field(default_factory=set)


def _domaine(hote: str, composes: frozenset[str]) -> str:
    """Le domaine sans ses sous-domaines : un lien de suivi passe par l'un d'eux."""
    noms = hote.lower().rstrip(".").split(".")
    garde = 3 if ".".join(noms[-2:]) in composes else 2
    return ".".join(noms[-garde:])


def _lire_dates(texte: str, lexique: Lexique, faits: Faits) -> None:
    for m in _DATE_CHIFFREE.finditer(texte):
        an, mois, jour = (
            (m.group(1), m.group(3), m.group(4))
            if m.group(1)
            else (
                m.group(8),
                m.group(7),
                m.group(5),
            )
        )
        if 1 <= int(mois) <= 31 and 1 <= int(jour) <= 31 and min(int(mois), int(jour)) <= 12:
            cle: Date = (frozenset({int(mois), int(jour)}), int(an) % 100)
            faits.dates.setdefault(cle, m.group())
    for m in lexique.motif_date.finditer(texte):
        jour, nom, an = m.group(1) or m.group(5), m.group(2) or m.group(4), m.group(3) or m.group(6)
        if 1 <= int(jour) <= 31:
            cle = (frozenset({int(jour), lexique.mois[nom]}), int(an) % 100 if an else None)
            faits.dates.setdefault(cle, m.group())


def _lire_heures(texte: str, faits: Faits) -> None:
    for m in _HEURE.finditer(texte):
        heure = int(m.group(1))
        demi = (m.group(3) or m.group(5) or "").lower()
        if demi:
            if heure > 12:
                demi = ""
            else:
                heure = heure % 12 + (12 if demi == "p" else 0)
        minutes = heure * 60 + int(m.group(2) or m.group(4) or 0)
        certaine = bool(demi) or heure > 12 or "h" in m.group().lower()
        faits.heures.setdefault((minutes % 1440, certaine), m.group())


def lire_faits(texte: str, lexique: Lexique, *, large: bool = False) -> Faits:
    """Les faits d'un texte. `large` accepte aussi les ecritures ambigues, pour la reference."""
    faits = Faits()
    for m in _ADRESSE.finditer(unquote(texte) if large else texte):
        faits.domaines.setdefault(_domaine(m.group(1), lexique.domaines_composes), m.group())
    for m in _COURRIEL.finditer(texte):
        faits.courriels.setdefault(m.group().lower(), m.group())
    for m in _IBAN.finditer(texte):
        faits.comptes.setdefault(re.sub(r"\s", "", m.group()), m.group())
    # une date ou une heure dans une adresse n'est pas dite au lecteur
    corps = texte if large else re.sub(r"(?:https?://|www\.)\S+", " ", _COURRIEL.sub(" ", texte))
    plat = sans_accent(corps)
    for m in lexique.motif_jour.finditer(plat):
        faits.jours.setdefault(lexique.jours[m.group(1)], m.group())
    if large:
        for m in lexique.motif_jour_abrege.finditer(plat):
            faits.jours.setdefault(lexique.jours_abreges[m.group(1)], m.group())
        for m in _NOMBRE_SEUL.finditer(plat):
            valeur = _valeur(m.group())
            if valeur is not None:
                faits.nombres.add(valeur)
    _lire_dates(plat, lexique, faits)
    _lire_heures(plat, faits)
    for m in lexique.motif_montant.finditer(plat):
        valeur = _valeur(m.group(2) or m.group(3))
        if valeur is not None:
            code = lexique.monnaies[m.group(1) or m.group(4)]
            faits.montants.setdefault((valeur, code), m.group())
    return faits


def _date_presente(date: Date, reference: Faits) -> bool:
    return any(
        date[0] == autre[0] and (date[1] is None or autre[1] is None or date[1] == autre[1])
        for autre in reference.dates
    )


def _heure_presente(heure: Heure, reference: Faits) -> bool:
    minutes, certaine = heure
    return any(
        minutes == autre or (certaine != sure and minutes % 720 == autre % 720)
        for autre, sure in reference.heures
    )


def ecarts(lus: Faits, reference: Faits) -> dict[str, list[str]]:
    """Par nature, les faits de `lus` que la reference ne contient pas, tels qu'ecrits."""
    monnaies = {(valeur, code) for valeur, code in reference.montants}
    chiffres_a_monnaie = {valeur for valeur, _ in reference.montants}
    domaines = set(reference.domaines) | {
        _domaine(c.rpartition("@")[2], frozenset()) for c in reference.courriels
    }
    absents = {
        "jour": [t for j, t in lus.jours.items() if j not in reference.jours],
        "date": [t for d, t in lus.dates.items() if not _date_presente(d, reference)],
        "heure": [t for h, t in lus.heures.items() if not _heure_presente(h, reference)],
        # le meme nombre sans monnaie, dans une autre cellule, suffit ; pas le
        # meme nombre dans une autre monnaie
        "montant": [
            t
            for (valeur, code), t in lus.montants.items()
            if (valeur, code) not in monnaies
            and (valeur in chiffres_a_monnaie or valeur not in reference.nombres)
        ],
        "compte_bancaire": [t for c, t in lus.comptes.items() if c not in reference.comptes],
        "adresse_web": [t for d, t in lus.domaines.items() if d not in domaines],
        "adresse_courriel": [t for c, t in lus.courriels.items() if c not in reference.courriels],
    }
    return {nature: absents[nature] for nature in NATURES if absents[nature]}
