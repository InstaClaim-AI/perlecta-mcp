"""Parties textuelles d'un courriel, partagees par les detecteurs qui lisent son HTML."""

from __future__ import annotations

import email
from dataclasses import dataclass
from email import policy
from typing import Any

from perlecta.detection.base import Contexte, Indisponible

_PARTIES_MAX = 200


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


def parties_courriel(contexte: Contexte) -> list[PartieCourriel]:
    """Les parties text/plain et text/html, dans l'ordre du message."""
    cle = "courriel.parties"
    if cle in contexte.cache:
        connues: list[PartieCourriel] = contexte.cache[cle]
        return connues
    try:
        message = email.message_from_bytes(contexte.octets, policy=policy.default)
    except Exception as err:
        raise Indisponible(f"courriel illisible : {type(err).__name__}") from err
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
