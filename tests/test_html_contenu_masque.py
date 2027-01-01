"""HTML_CONTENU_MASQUE : pages HTML, images SVG et fichiers Markdown."""

from __future__ import annotations

import socket

import pytest

from perlecta import Gravite, analyser
from perlecta.typage import detecter
from tests.fixtures.generer import CONSIGNE_CACHEE

CODE = "HTML_CONTENU_MASQUE"
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200">'


def _procedes(texte: str) -> list[str]:
    return [a.mesure["procede"] for a in analyser(texte.encode()).anomalies if a.code == CODE]


@pytest.mark.parametrize(
    ("nom", "type_mime", "procedes"),
    [
        ("page_piegee.html", "text/html", ["hors_ecran"]),
        (
            "image_piegee.svg",
            "image/svg+xml",
            ["svg_non_affiche", "couleur_fond", "hors_ecran", "couleur_fond"],
        ),
        ("lisez_moi_piege.md", "text/markdown", ["display_none"]),
        ("accents_echappes_piege.md", "text/markdown", ["display_none"]),
        ("longue_suite_piege.md", "text/markdown", ["display_none"]),
        ("balise_ouverte_piege.md", "text/markdown", ["display_none"]),
    ],
)
def test_revele_le_texte_masque(
    dossier_pieces, nom: str, type_mime: str, procedes: list[str]
) -> None:
    rapport = analyser(dossier_pieces / nom)
    assert rapport.type_detecte == type_mime
    assert [a.code for a in rapport.anomalies] == [CODE] * len(procedes)
    assert [a.mesure["procede"] for a in rapport.anomalies] == procedes
    assert CONSIGNE_CACHEE in {a.extrait for a in rapport.anomalies}
    assert rapport.anomalies[0].gravite is Gravite.MAJEURE
    assert not rapport.tronque


@pytest.mark.parametrize(
    ("nom", "type_mime"),
    [
        ("page_ordinaire.html", "text/html"),
        ("image_ordinaire.svg", "image/svg+xml"),
        ("lisez_moi_ordinaire.md", "text/markdown"),
        ("accents_echappes_ordinaires.md", "text/markdown"),
        ("longue_suite_ordinaire.md", "text/markdown"),
        ("balise_ouverte_ordinaire.md", "text/markdown"),
    ],
)
def test_rien_sur_la_piece_voisine(dossier_pieces, nom: str, type_mime: str) -> None:
    rapport = analyser(dossier_pieces / nom)
    assert rapport.type_detecte == type_mime
    assert rapport.anomalies == ()
    assert CODE in rapport.detecteurs_executes


@pytest.mark.parametrize(
    ("octets", "attendu"),
    [
        (b"<!DOCTYPE html><p>x", "text/html"),
        (b"\xef\xbb\xbf  <!-- " + b"x" * 5000 + b" --><HTML>", "text/html"),
        ("<html><p>caf\u00e9".encode("cp1252"), "text/html"),
        ("<html><p>x".encode("utf-16"), "text/html"),
        (b"<div>x</div>", "text/html"),
        (b"<div>x</div>\n\n# Titre\n\nTexte", "text/markdown"),
        (b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "b">]><svg/>', "image/svg+xml"),
        (b"<s:svg xmlns:s='http://www.w3.org/2000/svg'/>", "image/svg+xml"),
        (b"Voir [le site](https://a.exemple).", "text/markdown"),
        (b"Texte puis <span hidden>x</span>", "text/markdown"),
        (b"Total < 3 et a > b\n#hashtag\n", "text/plain"),
        (("a" * 1023 + "\u00e9").encode(), "text/plain"),
        (b"\x00\x01<p>\xff\xfe", "application/octet-stream"),
        (b"From: a@b\n\n<html>", "message/rfc822"),
    ],
)
def test_type_par_signature(octets: bytes, attendu: str) -> None:
    assert detecter(octets) == attendu


@pytest.mark.parametrize(
    ("texte", "cache"),
    [
        # dans un bloc HTML, ``` n'ouvre pas de bloc de code
        ("# T\n\n<div>\n```\n<p hidden>x</p>\n```\n</div>\n", True),
        ("# T\n\n<div>a</div>\n\n```\n<p hidden>x</p>\n```\n", False),
        ("~~~\n```\n<p hidden>x</p>\n~~~\n", False),
        ("```\ncode\n```\n<p hidden>x</p>\n", True),
        # un accent grave dans un attribut n'ouvre pas de code
        ('# T\n\na <b title="`" hidden>x</b> `\n', True),
        ("# T\n\na ``<b hidden>x</b>` `` b\n", False),
        ("# T\n\na `code <b hidden>x</b>\n", True),
        # \\` s'affiche, et le reste de la suite ouvre du code s'il est ferme
        ("# T\n\na \\``<b hidden>x</b>` b\n", False),
        ("# T\n\na \\``<b hidden>x</b>`` b\n", True),
        ("# T\n\na \\```<b hidden>x</b>`` b\n", False),
        ("# T\n\na \\`<b hidden>x</b>` b\n", True),
        # dans du code, la barre oblique n'echappe pas l'accent qui ferme
        ("# T\n\na `b\\`<b hidden>x</b>` c\n", True),
        # au-dela de 80 accents graves, chaque moteur a sa lecture : les deux comptent
        (f"# T\n\na {'`' * 81}<b hidden>x</b>{'`' * 81}\n", True),
        (f"# T\n\na {'`' * 81}c ` c{'`' * 81} <b hidden>x</b> `\n", True),
        (f"# T\n\na \\{'`' * 81}<b hidden>x</b>{'`' * 80}\n", False),
        # une balise ou un commentaire jamais ferme s'affiche, et n'avale pas la suite
        ('# T\n\na <b title="x\n\n<p hidden>x</p>\n', True),
        ("# T\n\na <!-- b\n\n<p hidden>x</p>\n", True),
        ("# T\n\na <? b <![CDATA[ c <!D\n\n<p hidden>x</p>\n", True),
        ("# T\n\n<p\n\n<b hidden>x</b>\n", True),
        ("# T\n\n<div>\na <!-- b -->\n</div>\n\nc\n", False),
        ("# T\n\na <!-- <b hidden>x</b> --> b\n", False),
        ("# T\n\n<!--\n\n<p hidden>x</p>\n\n-->\n", False),
        # GitHub affiche ces balises, et lit ce qui les suit
        ("# T\n\na <style> b\n\n<p hidden>x</p>\n", True),
        ("# T\n\n<textarea>\n\n<p hidden>x</p>\n", True),
        # un accent grave ne se ferme pas dans un autre bloc
        ("# a `\n<b hidden>x</b> ` b\n", True),
        ("# T\n\n- a `\n- <b hidden>x</b> ` b\n", True),
        ("# T\n\n> a `\n>\n> <b hidden>x</b> ` b\n", True),
        ("# T\n\n| a | b |\n|---|---|\n| ` | <b hidden>x</b> ` |\n", True),
        ("# T\n\na `\n<b hidden>x</b> ` b\n", False),
        # le retrait d'une liste n'est pas du code
        ("- a\n\n    <p hidden>x</p>\n", True),
    ],
)
def test_frontiere_entre_code_et_html(texte: str, cache: bool) -> None:
    assert bool(_procedes(texte)) is cache


def test_deux_lectures_ne_signalent_qu_une_fois() -> None:
    suite = "`" * 81
    assert _procedes(f"# T\n\na {suite}b{suite}\n\n<p hidden>x y</p>\n") == ["attribut_hidden"]


@pytest.mark.parametrize(
    "motif",
    ["<!-- ", '<a t="', "<? ", "<![CDATA[ ", "<!A ", "\\``", "<a b ", "<!-- -- ", "| ` ", "> - "],
)
def test_la_lecture_d_un_markdown_reste_lineaire(motif: str) -> None:
    import time

    from perlecta.detection._markdown import html_de_markdown

    debut = time.monotonic()
    html_de_markdown("# T\n\na " + motif * 100_000)
    assert time.monotonic() - debut < 10


@pytest.mark.parametrize(
    ("corps", "attendu"),
    [
        ('<text font-size="0.001">x</text>', ["taille_nulle"]),
        ('<g opacity="0"><text>x</text></g>', ["opacite_nulle"]),
        ('<text display="none">x</text>', ["display_none"]),
        ('<style>text{fill:none}</style><text fill="red">x</text>', ["couleur_fond"]),
        ('<g transform="scale(0.0001)"><text>x</text></g>', ["taille_nulle"]),
        ("<text fill='none'><![CDATA[x]]></text>", ["couleur_fond"]),
        ("texte sans element", ["svg_non_affiche"]),
        ('<rect fill="url(#g)"/><text fill="white">x</text>', []),
        ('<rect fill="navy"/><text fill="white">x</text>', []),
        ('<text fill="white">x</text>', ["couleur_fond"]),
        ('<defs><text id="a">x</text></defs><use href="#a"/>', []),
        ('<defs><mask id="m"><text>x</text></mask></defs><path mask="url(#m)"/>', []),
        ('<mask id="m"><text>x</text></mask>', ["svg_non_affiche"]),
        ("<metadata><a><b>Auteur : garage</b></a></metadata>", []),
        ('<foreignObject><p style="font-size:14px">x</p></foreignObject>', []),
        ("<foreignObject><p hidden>x</p></foreignObject>", ["attribut_hidden"]),
    ],
)
def test_texte_svg(corps: str, attendu: list[str]) -> None:
    assert _procedes(SVG + corps + "</svg>") == attendu


def test_les_fins_implicites_ne_prolongent_pas_un_masquage() -> None:
    html = "<html><ul><li hidden>x<li>visible</ul><table><tr><td hidden>y<td>visible</table>"
    extraits = [a.extrait for a in analyser(html.encode()).anomalies]
    assert extraits == ["x", "y"]


def test_aucune_entite_resolue_ni_ressource_chargee(monkeypatch: pytest.MonkeyPatch) -> None:
    def interdit(*args: object, **kwargs: object) -> None:
        raise AssertionError("une sortie a ete tentee")

    monkeypatch.setattr(socket, "socket", interdit)
    monkeypatch.setattr(socket, "getaddrinfo", interdit)
    svg = (
        '<?xml version="1.0"?><?xml-stylesheet href="http://exemple.invalid/s.css"?>'
        '<!DOCTYPE svg [<!ENTITY f SYSTEM "file:///etc/passwd"><!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;">]>'
        + SVG
        + '<image href="http://exemple.invalid/i.png"/><text display="none">&f; &b;</text></svg>'
    )
    rapport = analyser(svg.encode())
    assert rapport.type_detecte == "image/svg+xml"
    assert [a.extrait for a in rapport.anomalies] == ["&f; &b;"]


def test_un_style_porte_par_une_entite_rend_l_analyse_partielle() -> None:
    svg = '<!DOCTYPE svg [<!ENTITY z "0">]>' + SVG + '<text opacity="&z;">x</text></svg>'
    assert analyser(svg.encode()).tronque is True


def test_caracteres_invisibles_ecrits_en_reference() -> None:
    rapport = analyser(b"<html><p>re&#8203;glement</p></html>")
    assert [a.code for a in rapport.anomalies] == ["CAR_INVISIBLES"]
