"""Un fichier que personne n'a examine se dit « non verifie », jamais « aucune anomalie »."""

from __future__ import annotations

import io
import json
import zipfile

import pikepdf
import pytest

from perlecta import Synthese, analyser, analyser_confine, depuis_dict
from perlecta.cli import main
from perlecta.detection import registre
from perlecta.moteur import MOTIF_NON_EXAMINE
from perlecta.typage import SIGNATURES


def _archive(*noms: str) -> bytes:
    flux = io.BytesIO()
    with zipfile.ZipFile(flux, "w") as archive:
        for nom in noms:
            archive.writestr(nom, "<x/>")
    return flux.getvalue()


def _pdf_chiffre() -> bytes:
    flux = io.BytesIO()
    with pikepdf.new() as document:
        document.add_blank_page()
        document.save(flux, encryption=pikepdf.Encryption(owner="a", user="b"))
    return flux.getvalue()


# Un format qui gagne un detecteur quitte cette table.
NON_EXAMINES = {
    "excel_illisible": (_archive("[Content_Types].xml", "xl/workbook.xml"), "application/zip"),
    "powerpoint_illisible": (
        _archive("[Content_Types].xml", "ppt/presentation.xml"),
        "application/zip",
    ),
    "archive": (_archive("note.txt"), "application/zip"),
    "archive_illisible": (b"PK\x03\x04tronquee", "application/zip"),
    "ole": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "application/x-ole-storage"),
    "rtf": (b"{\\rtf1 bonjour}", "application/rtf"),
    "postscript": (b"%!PS-Adobe-3.0\n", "application/postscript"),
    "image": (b"\x89PNG\r\n\x1a\n" + bytes(20), "application/octet-stream"),
    "inconnu": (bytes(range(256)), "application/octet-stream"),
    "pdf_chiffre": (_pdf_chiffre(), "application/pdf"),
    "pdf_illisible": (b"%PDF-1.4\n", "application/pdf"),
}
CAS = pytest.mark.parametrize("nom", NON_EXAMINES)


def test_chaque_type_sans_detecteur_a_son_cas() -> None:
    pris_en_charge = {t for d in registre() for t in d.types}
    sans_detecteur = {t for _, t in SIGNATURES} | {"application/octet-stream"}
    assert sans_detecteur - pris_en_charge <= {t for _, t in NON_EXAMINES.values()}


@CAS
def test_le_rapport_dit_non_verifie(nom: str) -> None:
    octets, type_attendu = NON_EXAMINES[nom]
    rapport = analyser(octets)
    assert rapport.type_detecte == type_attendu
    assert rapport.detecteurs_executes == ()
    assert rapport.synthese is Synthese.NON_VERIFIE
    # l'integrateur qui cherche deja "*" est prevenu sans changer son code
    assert [i.motif for i in rapport.detecteurs_ignores if i.nom == "*"] == [MOTIF_NON_EXAMINE]
    assert not rapport.tronque, "aucun plafond n'a ete atteint"


def test_l_analyse_confinee_et_la_relecture_gardent_la_synthese() -> None:
    rapport = analyser_confine(NON_EXAMINES["rtf"][0])
    assert rapport.synthese is Synthese.NON_VERIFIE
    assert depuis_dict(rapport.en_dict()) == rapport


def test_un_rapport_archive_sans_detecteur_execute_est_relu_non_verifie() -> None:
    ancien = analyser(NON_EXAMINES["rtf"][0]).en_dict()
    ancien["synthese"] = "aucune_anomalie_detectee"
    assert depuis_dict(ancien).synthese is Synthese.NON_VERIFIE


def test_un_sous_processus_en_echec_rend_non_verifie(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    import perlecta.confinement as confinement

    acheve = subprocess.CompletedProcess([], 1, b"", b"MemoryError")
    monkeypatch.setattr(confinement.subprocess, "run", lambda *a, **k: acheve)
    rapport = analyser_confine(b"bonjour")
    assert rapport.synthese is Synthese.NON_VERIFIE
    assert [i.nom for i in rapport.detecteurs_ignores] == ["*"]
    assert rapport.tronque


@pytest.mark.parametrize(
    "nom", ["facture_ordinaire.pdf", "docx_ordinaire.docx", "xlsx_ordinaire.xlsx"]
)
def test_un_fichier_examine_garde_sa_synthese(dossier_pieces, nom: str) -> None:
    rapport = analyser_confine(dossier_pieces / nom)
    assert rapport.synthese is Synthese.AUCUNE
    assert all(i.nom != "*" for i in rapport.detecteurs_ignores)


@CAS
def test_la_ligne_de_commande_le_dit(
    tmp_path, capsys: pytest.CaptureFixture[str], nom: str
) -> None:
    fichier = tmp_path / nom
    fichier.write_bytes(NON_EXAMINES[nom][0])
    assert main(["analyze", str(fichier)]) == 0
    sortie = capsys.readouterr().out
    assert "non_verifie" in sortie
    assert "Not verified" in sortie
    assert "human review" in sortie
    assert "No anomaly detected" not in sortie


def test_le_service_le_dit() -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from perlecta.service import creer_application

    reponse = TestClient(creer_application()).post(
        "/analyses", files={"file": ("note.rtf", NON_EXAMINES["rtf"][0])}
    )
    assert reponse.status_code == 200
    assert reponse.json()["synthese"] == "non_verifie"


@CAS
def test_le_serveur_mcp_le_dit_sans_rien_citer(nom: str) -> None:
    pytest.importorskip("mcp")
    from perlecta.reglage import charger
    from perlecta.serveur_mcp import rapport_pour_agent

    octets = NON_EXAMINES[nom][0]
    sortie = rapport_pour_agent(analyser_confine(octets), charger(), octets)
    assert sortie["synthese"] == "non_verifie"
    assert {"nom": "*", "motif": MOTIF_NON_EXAMINE} in sortie["detecteurs_ignores"]
    assert "reason withheld" not in json.dumps(sortie)


def test_le_serveur_ne_croit_pas_une_synthese_sans_detecteur_connu() -> None:
    """Le sous-processus n'est pas fiable : un nom invente ne vaut pas un examen."""
    pytest.importorskip("mcp")
    from perlecta.reglage import charger
    from perlecta.serveur_mcp import rapport_pour_agent

    brut = analyser(b"bonjour").en_dict()
    brut["detecteurs_executes"] = ["DETECTEUR_INVENTE"]
    assert brut["synthese"] == "aucune_anomalie_detectee"
    sortie = rapport_pour_agent(depuis_dict(brut), charger(), b"bonjour")
    assert sortie["synthese"] == "non_verifie"


def test_les_consignes_du_serveur_couvrent_ce_cas() -> None:
    pytest.importorskip("mcp")
    from perlecta.serveur_mcp import AVERTISSEMENT, INSTRUCTIONS

    assert "non_verifie" in INSTRUCTIONS
    assert "non_verifie" in AVERTISSEMENT
