"""PDF_TOUNICODE_CONTRADICTOIRE : la police fait lire un autre caractere que celui dessine."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pikepdf
import pytest

from perlecta import Anomalie, Gravite, analyser
from perlecta.detection._glyphes import texte_du_nom
from tests.fixtures.generer import (
    CONSIGNE_CACHEE,
    TABLES_TOUNICODE,
    pdf_a_remplacement,
    pdf_a_tounicode,
)

CODE = "PDF_TOUNICODE_CONTRADICTOIRE"

ATTENDUS = {
    "chiffre": ("caractere", "winansi", "920 euros"),
    "differences": ("caractere", "differences", "nin conforme"),
    "phrase": ("phrase", "winansi", CONSIGNE_CACHEE),
    "phrase_cid": ("phrase", "aucun", CONSIGNE_CACHEE),
}


def _signalees(piece: Path | bytes) -> list[Anomalie]:
    """Les seules anomalies de ce detecteur.

    Quand tesseract est installe, la comparaison au rendu signale aussi, a
    juste titre, une page dont le texte extrait n'est pas celui affiche.
    """
    return [a for a in analyser(piece).anomalies if a.code == CODE]


def _codes(piece: bytes) -> list[str]:
    return [a.code for a in analyser(piece).anomalies]


@pytest.mark.parametrize("nom", TABLES_TOUNICODE)
def test_revele_la_table_trompeuse(dossier_pieces, nom: str) -> None:
    ecart, encodage, extrait = ATTENDUS[nom]
    (anomalie,) = _signalees(dossier_pieces / f"tounicode_{nom}.pdf")
    assert anomalie.gravite is Gravite.MAJEURE
    assert anomalie.mesure == {"ecart": ecart, "codes": 1, "glyphes": 1, "encodage": encodage}
    assert extrait in anomalie.extrait
    assert anomalie.emplacement.page == 1


@pytest.mark.parametrize("nom", TABLES_TOUNICODE)
def test_rien_sur_la_piece_voisine(dossier_pieces, nom: str) -> None:
    rapport = analyser(dossier_pieces / f"tounicode_{nom}_voisin.pdf")
    assert rapport.anomalies == ()
    assert CODE in rapport.detecteurs_executes


@pytest.mark.parametrize(
    "arguments",
    [
        # equivalences : petites capitales, chiffre en exposant, espace insecable
        {"lignes": ["Pont 2"], "lectures": {ord("n"): "N", 0x32: "\u00b2", 0x20: "\u00a0"}},
        # police cyrillique declaree WinAnsi
        {"lignes": ["\xcf\xf0\xe8"], "lectures": {0xCF: "П", 0xF0: "р", 0xE8: "и"}},
        # confusion de table des generateurs LaTeX sur les codes accentues
        {"lignes": ["\x01"], "lectures": {1: "\u0104"}, "differences": [1, "fi"]},
        {"lignes": ["\x01"], "lectures": {1: "ffl"}, "differences": [1, "lslash"]},
        # nom de glyphe sans sens connu, ou d'usage prive
        {
            "lignes": ["\x01\x02"],
            "lectures": {1: "7", 2: "8"},
            "differences": [1, "g12", "uniF640"],
        },
        # une icone nommee d'un mot
        {"lignes": ["\x01"], "lectures": {1: "Check-square"}, "differences": [1, "a12"]},
        # un code trompeur que la page ne montre pas
        {"lignes": ["Total"], "lectures": {ord("1"): "9"}},
        # police composite : on ignore ce que dessine le code
        {"lignes": ["Total 120"], "lectures": {ord("1"): "9"}, "cid": True},
    ],
)
def test_lectures_ordinaires(arguments: dict[str, Any]) -> None:
    assert _codes(pdf_a_tounicode(**arguments)) == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"lignes": ["Total 120"], "lectures": {ord("1"): "9"}, "encodage": "/MacRomanEncoding"},
        # police standard sans encodage declare
        {"lignes": ["Total 120"], "lectures": {ord("1"): "9"}, "encodage": ""},
        # un chiffre compte sous toutes ses formes
        {"lignes": ["Total 120"], "lectures": {ord("1"): "\uff19"}},
        # une espace lue comme un mot
        {"lignes": ["Accord donne"], "lectures": {ord(" "): " pas "}},
    ],
)
def test_lectures_trompeuses(arguments: dict[str, Any]) -> None:
    assert _codes(pdf_a_tounicode(**arguments)) == [CODE]


def _avec_descripteur(sous_type: str, drapeaux: int) -> bytes:
    piece = pdf_a_tounicode(["Total 120"], {ord("1"): "9"})
    with pikepdf.open(io.BytesIO(piece)) as document:
        police = document.pages[0].Resources.Font.F1
        police.Subtype = pikepdf.Name(sous_type)
        police.FontDescriptor = pikepdf.Dictionary(
            Flags=drapeaux, FontFile2=document.make_stream(b"")
        )
        tampon = io.BytesIO()
        document.save(tampon)
    return tampon.getvalue()


def test_une_truetype_symbolique_ne_conclut_pas() -> None:
    """Le lecteur PDF ignore alors l'encodage declare."""
    assert _codes(_avec_descripteur("/TrueType", 4)) == []
    assert _codes(_avec_descripteur("/TrueType", 32)) == [CODE]
    assert _codes(_avec_descripteur("/Type3", 32)) == []


def test_une_anomalie_par_page_et_par_genre() -> None:
    piece = pdf_a_tounicode(
        ["Total 120"] * 6, {ord("1"): "9", ord("2"): "8", ord("T"): CONSIGNE_CACHEE}
    )
    mesures = {a.mesure["ecart"]: a.mesure for a in _signalees(piece)}
    assert set(mesures) == {"caractere", "phrase"}
    assert (mesures["caractere"]["codes"], mesures["caractere"]["glyphes"]) == (2, 12)


def test_un_texte_deja_signale_comme_cache_ne_l_est_pas_deux_fois() -> None:
    piece = pdf_a_tounicode(["Total 120"], {ord("1"): "9"})
    with pikepdf.open(io.BytesIO(piece)) as document:
        page = document.pages[0]
        page.Contents = document.make_stream(b"3 Tr " + page.Contents.read_bytes())
        tampon = io.BytesIO()
        document.save(tampon)
    assert _codes(tampon.getvalue()) == ["PDF_RENDU_INVISIBLE"]


@pytest.mark.parametrize(
    ("dessine", "remplacement", "attendu"),
    [("Total 120", "Total 120", []), ("Total 120", "Total 920", ["PDF_TEXTE_REMPLACEMENT"])],
)
def test_actualtext_se_compare_a_l_encodage_declare(
    dessine: str, remplacement: str, attendu: list[str]
) -> None:
    """Retirer /Encoding d'une police standard ne suffit pas a eviter la comparaison."""
    corps = f"BT /F1 12 Tf 70 700 Td /Span <</ActualText {{R}}>> BDC ({dessine}) Tj EMC ET"
    with pikepdf.open(io.BytesIO(pdf_a_remplacement(corps, remplacement))) as document:
        del document.pages[0].Resources.Font.F1.Encoding
        tampon = io.BytesIO()
        document.save(tampon)
    assert _codes(tampon.getvalue()) == attendu


@pytest.mark.parametrize(
    ("nom", "texte"),
    [
        ("one", "1"),
        ("one.oldstyle", "1"),
        ("f_f_i", "ffi"),
        ("eacute", "é"),
        ("uni00410042", "AB"),
        ("u1F600", "\U0001f600"),
        ("uniD800", None),
        ("g12", None),
        ("a_g12", None),
        (".notdef", None),
        ("", None),
    ],
)
def test_texte_d_un_nom_de_glyphe(nom: str, texte: str | None) -> None:
    assert texte_du_nom(nom) == texte
