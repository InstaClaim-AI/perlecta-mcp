"""Lecture d'archive commune aux formats bureautiques : plafonds, relations, aiguillage."""

from __future__ import annotations

import io
import zipfile

import pytest

from perlecta import analyser
from perlecta.detection._archive import (
    TYPE_ARCHIVE,
    Archive,
    FormatAbsent,
    ouvrir_archive,
    reunir_formats,
)
from perlecta.detection.base import Contexte, Indisponible
from perlecta.reglage import charger

_RELS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    "{}</Relationships>"
)


def _zip(parties: dict[str, str]) -> bytes:
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as archive:
        for nom, contenu in parties.items():
            archive.writestr(nom, contenu)
    return tampon.getvalue()


def _contexte(parties: dict[str, str]) -> Contexte:
    return Contexte(octets=_zip(parties), type_detecte=TYPE_ARCHIVE, corpus=charger())


def test_relations_resolues_dans_l_archive() -> None:
    contexte = _contexte(
        {
            "a/b/c.xml": "<c/>",
            "a/Cible.xml": "<x/>",
            "a/b/_rels/c.xml.rels": _RELS.format(
                '<Relationship Id="r1" Type="http://x/theme" Target="../cible.XML"/>'
                '<Relationship Id="r2" Type="http://x/image" Target="/absente.png"/>'
                '<Relationship Id="r3" Type="http://x/lien" Target="http://exemple.fr/x"'
                ' TargetMode="External"/>'
                '<Relationship Id="r4" Type="http://x/autre" Target="../../../../etc/passwd"/>'
            ),
        }
    )
    liens = {r.identifiant: r for r in Archive(contexte).relations("a/b/c.xml")}
    assert (liens["r1"].role, liens["r1"].cible, liens["r1"].presente) == (
        "theme",
        "a/Cible.xml",
        True,
    )
    assert not liens["r2"].presente and not liens["r2"].externe
    assert liens["r3"].externe and not liens["r3"].presente
    assert liens["r4"].cible == "etc/passwd" and not liens["r4"].presente


def test_partie_principale_au_nom_libre() -> None:
    contexte = _contexte(
        {
            "_rels/.rels": _RELS.format(
                '<Relationship Id="r" Type="http://x/officeDocument" Target="libre/nom.xml"/>'
            ),
            "libre/nom.xml": '<?xml version="1.0"?><!-- x --><w:racine xmlns:w="urn:x"><a/>',
        }
    )
    archive = Archive(contexte)
    assert archive.principale("racine", "defaut.xml") == "libre/nom.xml"
    assert archive.principale("autre", "defaut.xml") is None


@pytest.mark.parametrize("encodage", ["utf-8", "utf-16"])
def test_une_dtd_est_refusee(encodage: str) -> None:
    """Aucune entite declaree par le document n'est resolue."""
    contexte = _contexte({})
    piege = f'<?xml version="1.0" encoding="{encodage}"?><!DOCTYPE a [<!ENTITY e "x">]><a>&e;</a>'
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as archive:
        archive.writestr("a.xml", piege.encode(encodage))
    contexte.octets = tampon.getvalue()
    assert Archive(contexte).lire_xml("a.xml") is None
    assert contexte.tronque


def test_plafond_d_expansion() -> None:
    contexte = _contexte({"gros.xml": " " * 5_000_000, "petit.xml": "<a/>"})
    archive = Archive(contexte)
    assert archive.lire("petit.xml") == b"<a/>"
    assert not contexte.tronque
    assert archive.lire("gros.xml") is None
    assert archive.refusees == ["gros.xml"] and contexte.tronque


def test_chaque_format_present_est_lu() -> None:
    def absent(_: Contexte) -> list[str]:
        raise FormatAbsent("pas ce format")

    def refuse(_: Contexte) -> list[str]:
        raise Indisponible("plafond")

    contexte = _contexte({"a": "b"})
    assert reunir_formats(contexte, [absent, lambda _: ["x"], lambda _: ["y"]]) == ["x", "y"]
    assert not contexte.tronque
    # un format present mais illisible n'est pas tu
    assert reunir_formats(contexte, [refuse, lambda _: ["x"]]) == ["x"]
    assert contexte.tronque
    with pytest.raises(Indisponible, match="plafond"):
        reunir_formats(contexte, [absent, refuse])
    with pytest.raises(Indisponible, match="sans document bureautique"):
        reunir_formats(contexte, [absent])


def test_archive_ouverte_une_fois() -> None:
    contexte = _contexte({"a": "b"})
    assert ouvrir_archive(contexte) is ouvrir_archive(contexte)
    contexte.octets, contexte.cache = b"PK\x03\x04illisible", {}
    for _ in range(2):
        with pytest.raises(Indisponible, match="archive illisible"):
            ouvrir_archive(contexte)


def test_une_archive_quelconque_n_est_pas_dite_lue() -> None:
    rapport = analyser(_zip({"notes.txt": "rien"}))
    assert rapport.detecteurs_executes == ()
    motifs = {i.nom: i.motif for i in rapport.detecteurs_ignores}
    for nom in ("CAR_INVISIBLES", "HOMOGLYPHES", "META_INSTRUCTION"):
        assert motifs[nom] == "archive sans document bureautique reconnu"
