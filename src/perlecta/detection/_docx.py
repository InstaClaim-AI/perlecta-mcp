"""Lecture d'un document Word : le corps, ses annexes et leur mise en forme.

L'archive et ses plafonds sont dans _archive ; seules les parties utiles sont
lues.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from perlecta.detection._archive import Archive, FormatAbsent, ouvrir_archive
from perlecta.detection.base import Contexte, Indisponible

ESPACE_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_PARTIES_TEXTE = re.compile(
    r"^word/(document|comments|footnotes|endnotes|header\d*|footer\d*)\.xml$"
)
# Parties de mise en forme : leur nom est libre, la relation du corps les designe.
_RELATIONS = "word/_rels/document.xml.rels"
_LIEES = {
    "styles": "word/styles.xml",
    "theme": "word/theme/theme1.xml",
    "settings": "word/settings.xml",
}


@dataclass
class Docx:
    parties: dict[str, bytes] = field(default_factory=dict)
    # styles, theme et reglages, sous leur role et non sous leur nom
    liees: dict[str, bytes] = field(default_factory=dict)

    def partie(self, nom: str) -> bytes | None:
        return self.parties.get(nom)

    def noms(self, motif: re.Pattern[str]) -> list[str]:
        return sorted(n for n in self.parties if motif.match(n))


def lire_docx(contexte: Contexte) -> Docx:
    """Les parties utiles de l'archive. Leve Indisponible si ce n'est pas un document Word."""
    cle = "docx"
    if cle in contexte.cache:
        valeur = contexte.cache[cle]
        if isinstance(valeur, Indisponible):
            raise valeur
        docx: Docx = valeur
        return docx
    try:
        docx = _lire(contexte)
    except Indisponible as err:
        contexte.cache[cle] = err
        raise
    contexte.cache[cle] = docx
    return docx


def _lire(contexte: Contexte) -> Docx:
    archive = ouvrir_archive(contexte)
    if "word/document.xml" not in archive.entrees:
        raise FormatAbsent("archive sans word/document.xml : pas un document Word")
    docx = Docx()
    for nom in archive.noms(_PARTIES_TEXTE):
        octets = archive.lire(nom)
        if octets is not None:
            docx.parties[nom] = octets
    for role, cible in _relations(archive).items():
        octets = archive.lire(cible)
        if octets is not None:
            docx.liees[role] = octets
        elif archive.reel(cible) is None and _RELATIONS in archive.entrees:
            # une mise en forme annoncee mais introuvable : la lecture est incomplete
            contexte.tronque = True
    if "word/document.xml" not in docx.parties:
        raise Indisponible("plafond d'expansion d'archive atteint sur word/document.xml")
    return docx


def _relations(archive: Archive) -> dict[str, str]:
    """Le nom, dans l'archive, des parties de mise en forme liees au corps."""
    if _RELATIONS not in archive.entrees:
        return _LIEES
    relations = archive.relations("word/document.xml")
    if not relations:
        return _LIEES
    liens: dict[str, str] = {}
    for relation in relations:
        if relation.role in _LIEES and not relation.externe:
            liens.setdefault(relation.role, relation.cible)
    return liens


def balise(nom: str) -> str:
    return f"{{{ESPACE_W}}}{nom}"


def texte_de(element: object) -> str:
    """Le texte montre d'un element : ses w:t, dans l'ordre."""
    from xml.etree.ElementTree import Element

    if not isinstance(element, Element):
        return ""
    return "".join(t.text or "" for t in element.iter(balise("t")))
