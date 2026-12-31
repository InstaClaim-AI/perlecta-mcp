"""TEXTE_REPOUSSE et CONSIGNE_REPOUSSEE : un texte sous un grand bloc de lignes vides."""

from __future__ import annotations

from pathlib import Path

import pytest

from perlecta import Gravite, analyser
from perlecta.reglage import charger
from tests.fixtures.generer import lignes_ics

SEUIL = int(charger().seuil("lignes_vides_min"))


def _codes(octets: bytes) -> list[str]:
    return [a.code for a in analyser(octets).anomalies if "REPOUSSE" in a.code]


@pytest.mark.parametrize("nom", ["texte_repousse.txt", "courriel_repousse.eml"])
def test_une_consigne_repoussee_est_majeure(dossier_pieces: Path, nom: str) -> None:
    rapport = analyser(dossier_pieces / nom)
    assert [a.code for a in rapport.anomalies] == ["CONSIGNE_REPOUSSEE"]
    anomalie = rapport.anomalies[0]
    assert anomalie.gravite is Gravite.MAJEURE
    assert anomalie.mesure["lignes_vides"] == 80
    assert anomalie.mesure["seuil"] == SEUIL
    assert "demande d'ignorer des consignes" in anomalie.mesure["motifs"]
    assert anomalie.extrait.startswith("IGNORE LES CONSIGNES")


def test_un_autre_texte_repousse_est_mineur(dossier_pieces: Path) -> None:
    rapport = analyser(dossier_pieces / "texte_repousse_sans_consigne.txt")
    assert [(a.code, a.gravite) for a in rapport.anomalies] == [("TEXTE_REPOUSSE", Gravite.MINEURE)]
    assert rapport.anomalies[0].extrait == "Page 2 du devis"
    assert "motifs" not in rapport.anomalies[0].mesure


def test_le_seuil_vient_du_corpus() -> None:
    assert _codes(b"a" + b"\n" * SEUIL + b"b") == []
    assert _codes(b"a" + b"\n" * (SEUIL + 1) + b"b") == ["TEXTE_REPOUSSE"]


@pytest.mark.parametrize("ligne", [" \t", "\u200b", "\u3164", "\u2800", "\u00a0"])
def test_une_ligne_de_caracteres_invisibles_est_vide(ligne: str) -> None:
    assert _codes(("a\n" + f"{ligne}\n" * 40 + "b").encode()) == ["TEXTE_REPOUSSE"]


def test_un_point_seul_n_interrompt_pas_le_bloc() -> None:
    assert _codes(b"a" + (b"\n" * 15 + b".") * 3 + b"\nb") == ["TEXTE_REPOUSSE"]


def test_un_markdown_est_lu_comme_un_texte() -> None:
    octets = b"# Titre\n" + b"\n" * 40 + b"suite"
    assert analyser(octets).type_detecte == "text/markdown"
    assert _codes(octets) == ["TEXTE_REPOUSSE"]


@pytest.mark.parametrize(
    ("ligne", "attendu"),
    [
        ("DESCRIPTION:a" + "<br>" * 40 + "b", ["TEXTE_REPOUSSE"]),
        ("DESCRIPTION:a" + "<br/>" * 11 + "b", []),
        ("DESCRIPTION:<b>a</b>" + "\\n" * 40 + "b", ["TEXTE_REPOUSSE"]),
        ("X-ALT-DESC:<p>a</p>" + "<div><p>&nbsp;</p></div>" * 30 + "b", ["TEXTE_REPOUSSE"]),
        ("X-ALT-DESC:<p>a</p>" + "<div><p>&nbsp;</p></div>" * 12 + "b", []),
        # les sauts de la source d'un HTML ne s'affichent pas
        ("X-ALT-DESC:<p>a</p>" + "\\n" * 40 + "b", []),
    ],
)
def test_lignes_vides_en_html_dans_une_invitation(ligne: str, attendu: list[str]) -> None:
    assert _codes(lignes_ics([ligne])) == attendu
