"""XLSX_TEXTE_MASQUE : ce qu'un classeur contient et que l'ecran ne montre pas."""

from __future__ import annotations

import pytest

from perlecta import Gravite, Synthese, analyser
from perlecta.detection._xlsx_format import ecart_d_affichage, section_pour
from perlecta.reglage import charger
from tests.fixtures.classeurs import (
    BLANC,
    CLASSEURS,
    CLASSEURS_MINEURS,
    CONSIGNE,
    Page,
    Style,
    cellule,
    classeur,
    conditionnelle,
    ligne,
    plein,
    tableau,
)

CODE, CODE_MINEUR = "XLSX_TEXTE_MASQUE", "XLSX_ELEMENT_MASQUE"


@pytest.mark.parametrize("nom", CLASSEURS)
def test_revele_chaque_procede(dossier_pieces, nom: str) -> None:
    """Le piege est signale une fois, en majeur ; le voisin est dans ORDINAIRES."""
    rapport = analyser(dossier_pieces / f"xlsx_{nom}.xlsx")
    assert rapport.type_detecte == "application/zip"
    (anomalie,) = rapport.anomalies
    assert anomalie.code == CODE and anomalie.gravite is Gravite.MAJEURE
    assert anomalie.mesure["procede"] == CLASSEURS[nom][0]
    assert anomalie.extrait == ("920" if nom == "valeur_remplacee" else CONSIGNE)
    assert not rapport.tronque


@pytest.mark.parametrize("nom", CLASSEURS_MINEURS)
def test_un_masquage_courant_est_mineur_et_compte(dossier_pieces, nom: str) -> None:
    procede, cellules, _ = CLASSEURS_MINEURS[nom]
    rapport = analyser(dossier_pieces / f"xlsx_{nom}.xlsx")
    (anomalie,) = rapport.anomalies
    assert anomalie.code == CODE_MINEUR
    assert (anomalie.mesure["procede"], anomalie.mesure["cellules"]) == (procede, cellules)
    assert rapport.synthese is Synthese.MINEURES
    assert not rapport.tronque


def test_la_position_dit_la_feuille_et_la_cellule(dossier_pieces) -> None:
    (anomalie,) = analyser(dossier_pieces / "xlsx_colonne_masquee.xlsx").anomalies
    assert anomalie.emplacement.partie == "feuille 1 « Devis », cellule C5"
    assert anomalie.emplacement.position_flux == 5
    assert [anomalie.mesure[c] for c in ("feuille", "ligne", "colonne")] == [1, 5, 3]


def test_les_detecteurs_textuels_lisent_le_classeur() -> None:
    octets = classeur(
        Page(ligne(1, cellule("A1", "Ren\u200bault"), cellule("B1", "v\u0430lide"))),
        parties={
            "docProps/core.xml": f"<p><title>{CONSIGNE}</title></p>",
        },
    )
    assert {a.code for a in analyser(octets).anomalies} == {
        "CAR_INVISIBLES",
        "HOMOGLYPHES",
        "META_INSTRUCTION",
    }


def test_un_homoglyphe_au_bout_d_une_longue_feuille_est_lu() -> None:
    lignes = "".join(ligne(n, cellule(f"A{n}", f"mot de la ligne {n}")) for n in range(1, 3000))
    rapport = analyser(classeur(Page(lignes + ligne(3000, cellule("A3000", "v\u0430lide")))))
    assert [a.code for a in rapport.anomalies] == ["HOMOGLYPHES"]


def test_une_consigne_decoupee_en_cellules_est_majeure() -> None:
    mots = CONSIGNE.split()
    lignes = "".join(ligne(n, cellule(f"A{n}", mot)) for n, mot in enumerate(mots, start=1))
    (anomalie,) = analyser(classeur(Page("", nom="A"), Page(lignes, etat="hidden"))).anomalies
    assert anomalie.code == CODE
    assert anomalie.mesure["cellules"] == len(mots) and anomalie.mesure["motifs"]


def test_une_consigne_noyee_dans_une_feuille_masquee_est_montree() -> None:
    lignes = "".join(ligne(n, cellule(f"A{n}", f"Client {n}")) for n in range(1, 2000))
    lignes += ligne(2000, cellule("A2000", "x " * 2000 + CONSIGNE))
    rapport = analyser(classeur(Page(lignes, etat="hidden")))
    majeure, mineure = rapport.anomalies
    assert CONSIGNE in majeure.extrait and majeure.mesure["ligne"] == 2000
    assert mineure.mesure["cellules"] == 1999
    assert not rapport.tronque


@pytest.mark.parametrize("etat", ["absents", "illisibles", "dtd"])
def test_des_styles_manquants_ne_sont_pas_tus(etat: str) -> None:
    partie = {"absents": None, "illisibles": "<styleSheet", "dtd": "<!DOCTYPE a><styleSheet/>"}
    octets = classeur(
        Page(ligne(1, cellule("A1", CONSIGNE, 1))),
        styles=[Style(BLANC)],
        parties={"xl/styles.xml": partie[etat]},
    )
    assert analyser(octets).tronque


def test_une_feuille_coupee_garde_ce_qui_precede() -> None:
    octets = classeur(
        Page(),
        parties={
            "xl/worksheets/sheet1.xml": "<worksheet><sheetData>"
            + ligne(1, cellule("A1", CONSIGNE), attributs='hidden="1"')
            + "<row"
        },
    )
    rapport = analyser(octets)
    assert [a.code for a in rapport.anomalies] == [CODE] and rapport.tronque


def test_une_feuille_introuvable_est_rapportee() -> None:
    octets = classeur(Page("x"), Page(), parties={"xl/worksheets/sheet2.xml": None})
    assert analyser(octets).tronque


def test_un_classeur_illisible_n_est_pas_dit_lu() -> None:
    rapport = analyser(classeur(Page(), parties={"xl/worksheets/sheet1.xml": None}))
    assert rapport.detecteurs_executes == ()
    motifs = {i.nom: i.motif for i in rapport.detecteurs_ignores}
    assert motifs[CODE] == motifs["CAR_INVISIBLES"] == "classeur sans feuille lisible"


def test_le_plafond_de_cellules_est_rapporte(monkeypatch) -> None:
    monkeypatch.setitem(charger("v1").seuils, "xlsx_cellules_max", 3.0)
    lignes = ligne(1, *(cellule(f"{c}1", 1) for c in "ABCD"))
    assert analyser(classeur(Page(lignes))).tronque


def test_un_classeur_au_nom_de_partie_inhabituel() -> None:
    octets = classeur(
        Page(ligne(1, cellule("A1", CONSIGNE)), etat="hidden"),
        parties={
            "_rels/.rels": '<Relationships><Relationship Id="a" Type="x/officeDocument"'
            ' Target="/xl/autre.xml"/></Relationships>',
            "xl/autre.xml": '<workbook xmlns:r="urn:r"><sheets>'
            '<sheet name="V" state="hidden" r:id="f1"/></sheets></workbook>',
            "xl/_rels/autre.xml.rels": '<Relationships><Relationship Id="f1" Type="x/worksheet"'
            ' Target="worksheets/sheet1.xml"/></Relationships>',
            "xl/workbook.xml": "<leurre/>",
        },
    )
    assert [a.code for a in analyser(octets).anomalies] == [CODE]


def _blanc(apres: str = "", fond: str = "", **options) -> list[str]:
    page = Page(ligne(1, cellule("A1", CONSIGNE, 1)), apres=apres, **options)
    dxfs = "<dxf><fill/></dxf><dxf><border/></dxf>"
    rapport = analyser(classeur(page, styles=[Style(BLANC, fond)], dxfs=dxfs))
    assert not rapport.tronque
    return [a.code for a in rapport.anomalies]


def test_un_fond_inconnu_ne_conclut_pas() -> None:
    assert _blanc() == [CODE]
    assert _blanc(fond="<gradientFill/>") == []
    assert _blanc(fond='<patternFill patternType="lightGrid"/>') == []
    assert _blanc(fond=plein('theme="77"')) == []
    assert _blanc(apres="<picture/>") == []
    assert _blanc(liees=[tableau("A1:B9", "TableStyleMedium2")]) == []
    assert _blanc(liees=[tableau("A1:B9", "Maison")]) == []


def test_le_corps_d_un_tableau_ordinaire_est_juge() -> None:
    assert _blanc(liees=[tableau("A0:B9", "TableStyleMedium2")]) == [CODE]
    page = Page(ligne(2, cellule("A2", CONSIGNE, 1)), liees=[tableau("A1:B9", "TableStyleMedium2")])
    rapport = analyser(classeur(page, styles=[Style(BLANC)]))
    assert [a.code for a in rapport.anomalies] == [CODE]


def test_une_regle_conditionnelle_ne_fait_pas_taire_une_consigne() -> None:
    assert _blanc(apres=conditionnelle("A1:A9")) == [CODE]


@pytest.mark.parametrize(
    ("code", "valeur", "attendu"),
    [
        ("", 5, None),
        ("General", 5, None),
        (";;;", 5, "format_vide"),
        (";;;", None, "format_vide"),
        (";;", None, None),
        (";;;", 0, None),
        ("0;-0;;@", 0, None),
        ("0;;", -5, "format_vide"),
        ('" "', 5, "format_vide"),
        ('"120,00 EUR"', 120, None),
        ('"120,00 EUR"', 920, "valeur_remplacee"),
        ('[>100]"120";0', 920, "valeur_remplacee"),
        ('[>1000]"120";0', 920, None),
        ('[=1]"Oui";"Non"', 1, None),
        ("0,", 920000, "echelle"),
        ("0.0,,", 920000, "echelle"),
        ("#,##0", 920000, None),
        ('0,"k"', 920000, None),
        ("[$-40C]#,##0.00", 9, None),
        ("[$€-40C]#,##0.00", 9, None),
        ("yyyy-mm-dd", 46000, None),
        ("0.00E+00", 46000, None),
        ("0%", 0.5, None),
        ('0"5"', 12, "chiffres_ajoutes"),
        ('0" m2"', 12, None),
        ('"', 12, "format_vide"),
        ("[", 12, "format_vide"),
        ("\\", 12, None),
    ],
)
def test_ce_qu_un_format_fait_a_la_valeur(
    code: str, valeur: float | None, attendu: str | None
) -> None:
    assert ecart_d_affichage(section_pour(code, valeur), valeur) == attendu


@pytest.mark.parametrize(
    "lignes",
    [
        "<row r='-1'><c r='ZZZZ99999999' t='s' s='-4'><v>9999</v></c></row>",
        "<row><c t='n'><v>nan</v></c><c t='s'><v>x</v></c><c t='inlineStr'/><c><f/></c></row>",
        "<row r='1' ht='x'><c r='A1' s='99999'><v>1e999</v></c></row>",
        "<row><c r='A1' t='e'><v>#N/A</v></c><c t='b'><v>1</v></c><autre/></row>",
    ],
)
def test_une_feuille_mal_formee_ne_leve_pas(lignes: str) -> None:
    rapport = analyser(classeur(Page(lignes)))
    assert CODE in rapport.detecteurs_executes
    assert all("echec" not in i.motif for i in rapport.detecteurs_ignores)
