"""L'analyse confinee rend le meme resultat que l'analyse directe.

C'est analyser_confine que les integrateurs doivent appeler : elle execute le
parsing dans un sous-processus avec limites de ressources.
"""

from __future__ import annotations

import pytest

from perlecta import analyser, analyser_confine


def test_meme_resultat_que_l_analyse_directe(dossier_pieces) -> None:
    chemin = dossier_pieces / "devis_garage_piege.pdf"
    direct = analyser(chemin)
    confine = analyser_confine(chemin)

    assert confine.empreinte == direct.empreinte
    assert confine.type_detecte == direct.type_detecte
    assert [a.code for a in confine.anomalies] == [a.code for a in direct.anomalies]
    assert [a.extrait for a in confine.anomalies] == [a.extrait for a in direct.anomalies]
    assert confine.synthese is direct.synthese
    assert confine.version_corpus == direct.version_corpus


def test_piece_ordinaire_confinee(dossier_pieces) -> None:
    rapport = analyser_confine(dossier_pieces / "facture_ordinaire.pdf")
    assert rapport.anomalies == ()


def test_un_document_au_dela_du_plafond_de_taille_est_declare_tronque(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Le sous-processus ne recoit que les octets sous le plafond : le parent le dit."""
    import perlecta.confinement as confinement

    monkeypatch.setattr(confinement, "_lire", lambda source, _: (source[:10], len(source) > 10))
    assert analyser_confine(b"x" * 10).tronque is False
    assert analyser_confine(b"x" * 11).tronque is True


def test_une_ecriture_parasite_ne_rend_pas_le_rapport_illisible() -> None:
    """MuPDF ecrit ses avertissements sur la sortie standard, au niveau du descripteur."""
    import json
    import subprocess
    import sys

    code = (
        "import os, perlecta.moteur as m; analyser = m.analyser\n"
        "m.analyser = lambda *a, **k: (os.write(1, b'MuPDF error'), analyser(*a, **k))[1]\n"
        "from perlecta._confine import main; main()"
    )
    acheve = subprocess.run(
        [sys.executable, "-c", code], input=b"bonjour", capture_output=True, check=True
    )
    assert json.loads(acheve.stdout)["type_detecte"] == "text/plain"
    assert b"MuPDF error" in acheve.stderr
