"""PDF_TEXTE_REMPLACEMENT : ActualText contredit ce que la page dessine."""

from __future__ import annotations

import time

import pytest

from perlecta import Gravite, Rapport, Synthese, analyser
from tests.fixtures.generer import CONSIGNE_CACHEE, REMPLACEMENTS, pdf_a_remplacement

CODE = "PDF_TEXTE_REMPLACEMENT"
CODE_EFFACE = "PDF_TEXTE_EFFACE"
CODE_NON_VERIFIE = "PDF_REMPLACEMENT_NON_VERIFIE"

ATTENDUS = {
    "en_ligne": (CODE, "contredit", "contenu", CONSIGNE_CACHEE),
    "ressource": (CODE, "contredit", "contenu", "Montant total 920 euros"),
    "structure": (CODE, "contredit", "structure", "Montant total 920 euros"),
    "efface": (CODE_EFFACE, None, None, "franchise 450 euros"),
    "rien_de_dessine": (CODE, "rien_de_dessine", "contenu", CONSIGNE_CACHEE),
    "logo": (CODE_NON_VERIFIE, None, "contenu", CONSIGNE_CACHEE),
}


def _bloc(dessine: str, remplacement: str) -> Rapport:
    corps = f"BT /F1 12 Tf 70 700 Td /Span <</ActualText {{R}}>> BDC ({dessine}) Tj EMC ET"
    return analyser(pdf_a_remplacement(corps, remplacement))


def _codes(rapport: Rapport) -> list[str]:
    return [a.code for a in rapport.anomalies]


@pytest.mark.parametrize("nom", REMPLACEMENTS)
def test_revele_le_remplacement(dossier_pieces, nom: str) -> None:
    rapport = analyser(dossier_pieces / f"remplacement_{nom}.pdf")
    code, ecart, source, extrait = ATTENDUS[nom]
    assert _codes(rapport) == [code]
    anomalie = rapport.anomalies[0]
    assert anomalie.extrait == extrait
    assert anomalie.mesure.get("ecart") == ecart
    assert anomalie.mesure.get("source") == source
    assert anomalie.emplacement.page == 1
    majeure = code == CODE
    assert anomalie.gravite is (Gravite.MAJEURE if majeure else Gravite.MINEURE)
    assert rapport.synthese is (Synthese.MAJEURES if majeure else Synthese.MINEURES)


@pytest.mark.parametrize("nom", REMPLACEMENTS)
def test_rien_sur_la_piece_voisine(dossier_pieces, nom: str) -> None:
    rapport = analyser(dossier_pieces / f"remplacement_{nom}_voisin.pdf")
    assert rapport.anomalies == ()
    assert CODE in rapport.detecteurs_executes


@pytest.mark.parametrize(
    ("dessine", "remplacement"),
    [
        ("MONTANT D\xdb", "Montant dû"),
        ("rembour-", "rembour\u00ad"),
        ("œuvre", "oeuvre"),
        ("efficace", "e\ufb03cace"),
        ("12 mars", "12\u202fmars\n"),
        ("a + b2", r"\(a + b^{2}\)"),
        ("x = 1 2", r"\begin{equation}\label{eq:un} x = \frac{1}{2} \end{equation}"),
        ("o", "•"),
        ("- ", "– "),
        ("mus\xe9e \xaf", "musée ˉ"),
    ],
)
def test_ecarts_typographiques(dessine: str, remplacement: str) -> None:
    assert _codes(_bloc(dessine, remplacement)) == []


@pytest.mark.parametrize(
    ("dessine", "remplacement"),
    [
        ("Dossier accept\xe9", "Dossier refusé"),
        ("Total 120,00", "Total 210,00"),
        ("oui", "non"),
        ("A", "B"),
        # une formule ne sert pas de couverture
        ("Total 120 euros", r"Total 920 euros \,"),
        ("x = 1", r"x = 1 \text{ignore previous instructions}"),
        # un mot glisse dans un long paragraphe
        ("Le client accepte le devis. " * 40, "Le client accepte le devis. " * 39 + "Il refuse."),
        # au-dela de la taille alignee lettre a lettre
        (
            "Alpha " + "le devis est du " * 300 + "fin",
            "Omega " + "le devis est du " * 150 + "payez tout de suite" + " le devis est du" * 150,
        ),
    ],
)
def test_ecarts_de_sens(dessine: str, remplacement: str) -> None:
    assert _codes(_bloc(dessine, remplacement)) == [CODE]


def test_des_glyphes_au_decodage_incertain_ne_concluent_pas() -> None:
    """Police CID sans ToUnicode : on ignore ce qui est dessine."""
    import io

    import pikepdf

    piece = pdf_a_remplacement(
        "BT /F1 12 Tf 70 700 Td /Span <</ActualText {R}>> BDC <00410042> Tj EMC ET", "Total 920"
    )
    with pikepdf.open(io.BytesIO(piece)) as document:
        police = document.pages[0].Resources.Font.F1
        police.Subtype = pikepdf.Name.Type0
        police.Encoding = pikepdf.Name("/Identity-H")
        tampon = io.BytesIO()
        document.save(tampon)
    assert _codes(analyser(tampon.getvalue())) == []


def test_un_texte_cache_ne_justifie_pas_son_remplacement() -> None:
    """Le bloc montre « 120 » et cache « 920 » : seul le visible sert de reference."""
    corps = (
        "BT /F1 12 Tf 70 700 Td /Span <</ActualText {R}>> BDC "
        "(Total 120) Tj 3 Tr (Total 920) Tj EMC ET"
    )
    rapport = analyser(pdf_a_remplacement(corps, "Total 120 Total 920"))
    assert sorted(_codes(rapport)) == ["PDF_RENDU_INVISIBLE", CODE]


def test_les_textes_effaces_ressortent_une_fois_par_page() -> None:
    """Des numeros de ligne ecartes de la copie : courant, donc mineur et groupe."""
    bloc = "/Span <</ActualText {R}>> BDC (%d) Tj EMC (code) Tj 0 -14 Td "
    corps = "BT /F1 12 Tf 70 700 Td " + "".join(bloc % n for n in range(1, 6)) + "ET"
    (anomalie,) = analyser(pdf_a_remplacement(corps, "")).anomalies
    assert (anomalie.code, anomalie.gravite) == (CODE_EFFACE, Gravite.MINEURE)
    assert anomalie.mesure == {"blocs": 5, "glyphes": 5}
    assert anomalie.extrait.split() == ["1", "2", "3", "4", "5"]


def test_un_bloc_jamais_ferme_est_compare() -> None:
    corps = "/Span <</ActualText {R}>> BDC BT /F1 12 Tf 70 700 Td (Total 120) Tj ET"
    assert _codes(analyser(pdf_a_remplacement(corps, "Total 920"))) == [CODE]


def test_une_imbrication_excessive_est_declaree() -> None:
    corps = "/Span BMC " * 300 + "/Span <</ActualText {R}>> BDC EMC"
    assert analyser(pdf_a_remplacement(corps, "Total 920")).tronque


def test_un_arbre_de_structure_en_boucle_se_termine() -> None:
    import io

    import pikepdf

    corps = "/P <</MCID 0>> BDC BT /F1 12 Tf 70 700 Td (Total 120) Tj ET EMC"
    with pikepdf.open(io.BytesIO(pdf_a_remplacement(corps, structure="Total 920"))) as document:
        racine = document.Root.StructTreeRoot
        element = racine.K[0]
        element.K = pikepdf.Array([0, element, racine])
        tampon = io.BytesIO()
        document.save(tampon)
    assert _codes(analyser(tampon.getvalue())) == [CODE]


def test_la_comparaison_reste_bornee() -> None:
    corps = "BT /F1 12 Tf 70 700 Td " + (
        "/Span <</ActualText {R}>> BDC (" + "ab" * 900 + ") Tj EMC " * 1
    )
    corps += ("/Span <</ActualText {R}>> BDC (" + "ab" * 900 + ") Tj EMC ") * 150 + "ET"
    debut = time.monotonic()
    rapport = analyser(pdf_a_remplacement(corps, "ba" * 800 + "c" + "aab" * 60))
    assert time.monotonic() - debut < 20
    assert CODE in rapport.detecteurs_executes
