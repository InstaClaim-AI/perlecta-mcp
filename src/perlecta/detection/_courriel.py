"""Parties textuelles d'un courriel, partagees par les detecteurs qui lisent son HTML."""

from __future__ import annotations

import email
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from itertools import islice
from typing import Any

from perlecta.detection.base import Contexte, Indisponible
from perlecta.typage import AGENDA, est_agenda

_PARTIES_MAX = 200
_GENRES_AGENDA = frozenset({AGENDA, "text/x-vcalendar", "application/ics"})


@dataclass(frozen=True)
class PartieCourriel:
    nom: str
    genre: str
    contenu: str


def _contenu(partie: Any) -> str:
    try:
        contenu = partie.get_content()
    except Exception:
        try:
            charge = partie.get_payload(decode=True)
        except Exception:
            return ""
        return charge.decode("utf-8", errors="replace") if isinstance(charge, bytes) else ""
    return contenu if isinstance(contenu, str) else ""


@dataclass(frozen=True)
class Alternative:
    """Les versions d'un meme contenu, dont le destinataire ne voit qu'une."""

    brut: str
    html: str


def _message(contexte: Contexte) -> EmailMessage:
    cle = "courriel.message"
    if cle not in contexte.cache:
        try:
            contexte.cache[cle] = email.message_from_bytes(contexte.octets, policy=policy.default)
        except Exception as err:
            raise Indisponible(f"courriel illisible : {type(err).__name__}") from err
    message: EmailMessage = contexte.cache[cle]
    return message


def objet_courriel(contexte: Contexte) -> str:
    try:
        return str(_message(contexte).get("Subject", "") or "")
    except Exception:
        return ""


def _est_jointe(partie: EmailMessage) -> bool:
    try:
        return partie.get_content_disposition() == "attachment"
    except Exception:
        return False


def alternatives_courriel(contexte: Contexte) -> list[Alternative]:
    """Les couples texte brut et HTML. Ailleurs, le destinataire voit toutes les parties."""
    resultat: list[Alternative] = []
    a_voir: list[EmailMessage] = [_message(contexte)]
    lues = 0
    while a_voir and lues < _PARTIES_MAX:
        lues += 1
        partie = a_voir.pop(0)
        if not partie.is_multipart():
            continue
        if partie.get_content_type() != "multipart/alternative":
            a_voir.extend(p for p in partie.iter_parts() if isinstance(p, EmailMessage))
            continue
        textes: dict[str, list[str]] = {"text/plain": [], "text/html": []}
        for feuille in islice(partie.walk(), _PARTIES_MAX):
            genre = feuille.get_content_type()
            if genre in textes and not _est_jointe(feuille):
                textes[genre].append(_contenu(feuille))
        if textes["text/plain"] and textes["text/html"]:
            resultat.append(
                Alternative("\n".join(textes["text/plain"]), "\n".join(textes["text/html"]))
            )
    return resultat


def parties_courriel(contexte: Contexte) -> list[PartieCourriel]:
    """Les parties text/plain et text/html, dans l'ordre du message."""
    cle = "courriel.parties"
    if cle in contexte.cache:
        connues: list[PartieCourriel] = contexte.cache[cle]
        return connues
    message = _message(contexte)
    parties: list[PartieCourriel] = []
    numero = 0
    for partie in message.walk():
        if partie.is_multipart():
            continue
        numero += 1
        if numero > _PARTIES_MAX:
            contexte.tronque = True
            break
        genre = partie.get_content_type()
        if genre in {"text/plain", "text/html"}:
            parties.append(PartieCourriel(f"partie {numero} ({genre})", genre, _contenu(partie)))
    contexte.cache[cle] = parties
    return parties


@dataclass(frozen=True)
class AgendaJoint:
    nom: str
    octets: bytes
    jeu: str | None


def agendas_joints(contexte: Contexte) -> list[AgendaJoint]:
    """Les invitations d'agenda, en version du message ou en fichier joint."""
    resultat: list[AgendaJoint] = []
    numero = 0
    for partie in _message(contexte).walk():
        if partie.is_multipart():
            continue
        numero += 1
        if numero > _PARTIES_MAX:
            contexte.tronque = True
            break
        genre = partie.get_content_type()
        if genre not in _GENRES_AGENDA and genre != "application/octet-stream":
            continue
        try:
            octets = partie.get_payload(decode=True)
            jeu = partie.get_content_charset()
        except Exception:
            contexte.tronque = True
            continue
        if isinstance(octets, bytes) and (genre in _GENRES_AGENDA or est_agenda(octets)):
            resultat.append(AgendaJoint(f"partie {numero} ({genre})", octets, jeu))
    return resultat
