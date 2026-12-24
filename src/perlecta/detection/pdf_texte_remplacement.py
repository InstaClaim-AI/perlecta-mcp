"""PDF_TEXTE_REMPLACEMENT : un texte de remplacement contredit ce que la page dessine.

Un lecteur humain voit les glyphes ; un extracteur de texte, donc un agent, lit
/ActualText a leur place. « 120 euros » affiche peut etre lu « 920 euros ».

Est majeur un remplacement qui dit autre chose que les glyphes, ou qui porte un
texte la ou rien n'est dessine. La comparaison demande des glyphes au decodage
fiable ; sinon rien n'est conclu, sauf une consigne, au sens des motifs du
corpus, bien plus longue que ce qui est montre : elle ressort en mineure sous
PDF_REMPLACEMENT_NON_VERIFIE.

Un remplacement vide retire un texte de l'extraction. C'est la facon ordinaire
d'ecarter des numeros de ligne ou un filigrane : une mineure par page, sous
PDF_TEXTE_EFFACE, qui rapporte le texte retire.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from itertools import chain
from typing import Any

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._comparaison import lisible, normaliser
from perlecta.detection._instructions import libelles_instruction
from perlecta.detection._pdf import Segment, _arrondir, analyse_pdf, attribuer, union
from perlecta.detection._remplacement import (
    Remplacement,
    difference,
    remplacements_de_contenu,
    remplacements_de_structure,
)
from perlecta.detection.base import Contexte, inscrire

CODE = "PDF_TEXTE_REMPLACEMENT"
CODE_EFFACE = "PDF_TEXTE_EFFACE"
CODE_NON_VERIFIE = "PDF_REMPLACEMENT_NON_VERIFIE"
ECARTS = frozenset({"contredit", "rien_de_dessine"})
SOURCES = frozenset({"contenu", "structure"})


def _se_lit(segment: Segment) -> bool:
    """Vrai si l'on sait ce que le segment dessine."""
    if segment.texte_vu is not None:
        return lisible(segment.texte_vu)
    return segment.decodage_fiable and not segment.contredits and lisible(segment.texte)


@dataclass(frozen=True)
class _Constat:
    code: str
    mesure: dict[str, Any]
    extrait: str


def _juger(contexte: Contexte, r: Remplacement) -> _Constat | None:
    corpus = contexte.corpus
    analyse = analyse_pdf(contexte)
    # un texte deja signale comme cache n'est pas vu ; seul, il sert de reference
    vus = [s for s in r.segments if attribuer(analyse, s, corpus) is None] or list(r.segments)
    pleins = [s for s in vus if not s.vide]
    dessine = "".join(s.texte if s.texte_vu is None else s.texte_vu for s in pleins)
    mesure: dict[str, Any] = {
        "source": r.source,
        "caracteres_remplacement": len(r.texte),
        "glyphes": sum(s.glyphes for s in vus),
    }
    lu = normaliser(r.texte)
    if not pleins and not r.traces:
        if len(lu) < corpus.seuil("remplacement_lettres_min"):
            return None
        return _Constat(CODE, {"ecart": "rien_de_dessine", **mesure}, r.texte)

    if pleins and all(_se_lit(s) for s in pleins):
        ecart = difference(r.texte, dessine, corpus)
        if ecart is None:
            return None
        if not lu:
            return _Constat(CODE_EFFACE, {"glyphes": mesure["glyphes"]}, dessine)
        mesure = {
            "ecart": "contredit",
            **mesure,
            "decodage": pleins[0].decodage,
            "lettres_differentes": ecart.lettres,
            "chiffres_differents": ecart.chiffres,
        }
        return _Constat(CODE, mesure, r.texte)

    rapport = corpus.seuil("remplacement_rapport_glyphes_min")
    if len(lu) < rapport * max(1, sum(s.glyphes for s in pleins)):
        return None
    motifs = libelles_instruction(r.texte, corpus)
    return _Constat(CODE_NON_VERIFIE, {**mesure, "motifs": motifs}, r.texte) if motifs else None


def _anomalie(contexte: Contexte, constat: _Constat, remplacements: list[Remplacement]) -> Anomalie:
    rects = [s.rect for r in remplacements for s in r.segments]
    return Anomalie(
        code=constat.code,
        gravite=contexte.corpus.gravite(constat.code),
        emplacement=Emplacement(
            page=remplacements[0].page,
            rectangle=_arrondir(union(rects)) if rects else None,
            position_flux=remplacements[0].position_flux,
        ),
        extrait=contexte.extrait(constat.extrait),
        mesure=constat.mesure,
        explication=contexte.corpus.explication(constat.code),
    )


class TexteRemplacement:
    nom: str = CODE
    types: tuple[str, ...] = ("application/pdf",)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        plafonds = contexte.corpus.plafonds
        limite = time.monotonic() + plafonds.duree_ms_max / 1000.0 / 4.0
        anomalies: list[Anomalie] = []
        effaces: dict[int, list[tuple[Remplacement, _Constat]]] = {}
        for remplacement in chain(
            remplacements_de_contenu(analyse_pdf(contexte)), remplacements_de_structure(contexte)
        ):
            if len(anomalies) >= plafonds.anomalies_max or time.monotonic() > limite:
                contexte.tronque = True
                break
            constat = _juger(contexte, remplacement)
            if constat is None:
                continue
            if constat.code == CODE_EFFACE:
                effaces.setdefault(remplacement.page, []).append((remplacement, constat))
            else:
                anomalies.append(_anomalie(contexte, constat, [remplacement]))
        for trouves in effaces.values():
            mesure = {
                "blocs": len(trouves),
                "glyphes": sum(c.mesure["glyphes"] for _, c in trouves),
            }
            extrait = "\n".join(c.extrait for _, c in trouves)
            constat = _Constat(CODE_EFFACE, mesure, extrait)
            anomalies.append(_anomalie(contexte, constat, [r for r, _ in trouves]))
        return anomalies


inscrire(TexteRemplacement())
