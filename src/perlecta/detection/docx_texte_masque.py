"""DOCX_TEXTE_MASQUE : texte present dans un document Word mais non affiche.

Procedes reconnus, chacun rapporte dans la mesure :
- vanish, web_hidden : propriete de masquage du passage ;
- couleur_fond : couleur de police indiscernable du fond effectif (surlignage,
  trame du passage, du paragraphe ou de la cellule, zone de texte, page) ;
- taille : taille de police trop petite pour etre lue ;
- largeur : caracteres ecrases en largeur jusqu'a l'illisible ;
- revision_supprimee : texte supprime dont la revision n'est pas acceptee ;
- code_champ : instruction de champ portant du texte libre, jamais affichee ;
- commentaire : texte des commentaires, hors du corps imprime.

Les cinq premiers se lisent sur la mise en forme effective, styles et theme
compris (voir _docx_format). Un fond qui ne peut pas etre etabli ne conclut pas.

Les codes de champ ordinaires (PAGE, TOC, HYPERLINK…) sont reconnus par la
liste du corpus et ne sont pas signales.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._docx import _PARTIES_TEXTE, balise, lire_docx, texte_de
from perlecta.detection._docx_format import (
    Fond,
    Mise,
    MiseParagraphe,
    MisePartie,
    Teinte,
    en_hexa,
    val,
)
from perlecta.detection._pdf import Couleur, distance
from perlecta.detection.base import Contexte, inscrire
from perlecta.reglage import Corpus

CODE = "DOCX_TEXTE_MASQUE"
_COMMUTATEUR = re.compile(r"\\\S*")
_GUILLEMETS = re.compile(r'"[^"]*"|“[^”]*”')


def _propres(run: Element, nom: str) -> str:
    """Le texte des elements de ce passage, sans celui des zones de texte qu'il porte."""
    morceaux: list[str] = []
    pile = [run]
    while pile:
        element = pile.pop()
        if element.tag == balise(nom):
            morceaux.append(element.text or "")
        elif element.tag != balise("txbxContent"):
            pile.extend(reversed(element))
    return "".join(morceaux)


def _champ_libre(instruction: str, connus: set[str], minimum: int) -> str | None:
    """Le texte libre d'une instruction de champ, s'il depasse le minimum de mots."""
    texte = instruction.strip()
    if not texte:
        return None
    mots = texte.split()
    if mots and mots[0].upper() in connus:
        texte = texte[len(mots[0]) :]
    texte = _COMMUTATEUR.sub(" ", texte)
    cites = _GUILLEMETS.findall(texte)
    restant = _GUILLEMETS.sub(" ", texte)
    libres = [m for m in restant.split() if len(m) > 1 and not m.startswith("http")]
    for cite in cites:
        libres.extend(m for m in cite.strip('"“”').split() if not m.startswith("http"))
    if len(libres) < minimum:
        return None
    return instruction.strip()


class _Analyse:
    def __init__(self, contexte: Contexte, mise: Mise) -> None:
        self.contexte = contexte
        self.mise = mise
        corpus: Corpus = contexte.corpus
        self.seuil_couleur = corpus.seuil("distance_couleur_fond_max")
        self.taille_max = corpus.seuil("docx_taille_police_max")
        self.largeur_max = corpus.seuil("docx_largeur_caracteres_max")
        self.mots_min = max(1, int(corpus.seuil("code_champ_mots_min")))
        self.connus = {str(c).upper() for c in corpus.liste("champs_docx_connus")}
        self.anomalies: list[Anomalie] = []
        self.plafond = corpus.plafonds.anomalies_max

    def signaler(
        self, partie: str, position: int | None, procede: str, texte: str, **detail: Any
    ) -> bool:
        texte = texte.strip()
        if not texte:
            return True
        mesure: dict[str, Any] = {"procede": procede, **detail}
        self.anomalies.append(
            Anomalie(
                code=CODE,
                gravite=self.contexte.corpus.gravite(CODE),
                emplacement=Emplacement(partie=partie, position_flux=position),
                extrait=self.contexte.extrait(texte),
                mesure=mesure,
                explication=self.contexte.corpus.explication(CODE),
            )
        )
        if len(self.anomalies) >= self.plafond:
            self.contexte.tronque = True
            return False
        return True

    def partie(self, nom: str, octets: bytes) -> None:
        try:
            racine = ElementTree.fromstring(octets)
        except ElementTree.ParseError:
            self.contexte.tronque = True
            return
        if nom == "word/comments.xml":
            for commentaire in racine.iter(balise("comment")):
                auteur = val(commentaire, "author") or ""
                if not self.signaler(
                    nom, None, "commentaire", texte_de(commentaire), auteur=auteur
                ):
                    return
            return
        parents = {enfant: parent for parent in racine.iter() for enfant in parent}
        partie = MisePartie(self.mise, racine, parents)
        for index, paragraphe in enumerate(racine.iter(balise("p"))):
            if not self.paragraphe(nom, index, paragraphe, parents, partie):
                return

    def paragraphe(
        self,
        nom: str,
        index: int,
        paragraphe: Element,
        parents: dict[Element, Element],
        partie: MisePartie,
    ) -> bool:
        mise = MiseParagraphe(partie, paragraphe)
        groupes: list[tuple[str, list[str], dict[str, Any]]] = []

        def ajouter(procede: str, texte: str, detail: dict[str, Any]) -> None:
            if groupes and groupes[-1][0] == procede and groupes[-1][2] == detail:
                groupes[-1][1].append(texte)
            else:
                groupes.append((procede, [texte], detail))

        for element in paragraphe.iter():
            if element.tag not in (balise("fldSimple"), balise("r")):
                continue
            ancetres = self._ancetres(element, parents)
            if next((p for p in ancetres if p.tag == balise("p")), None) is not paragraphe:
                continue  # paragraphe d'une zone de texte, traite a son tour
            if element.tag == balise("fldSimple"):
                libre = _champ_libre(val(element, "instr") or "", self.connus, self.mots_min)
                if libre:
                    ajouter("code_champ", libre, {})
                continue
            run = element
            instruction = _propres(run, "instrText")
            if instruction:
                libre = _champ_libre(instruction, self.connus, self.mots_min)
                if libre:
                    ajouter("code_champ", libre, {})
                continue
            supprime = _propres(run, "delText")
            if supprime and any(p.tag == balise("del") for p in ancetres):
                ajouter("revision_supprimee", supprime, {})
                continue
            texte = _propres(run, "t")
            if not texte.strip():
                continue
            passage = mise.passage(run)
            taille, largeur = passage.taille(), passage.largeur()
            if passage.masque():
                ajouter("vanish", texte, {})
            elif passage.masque_web():
                ajouter("web_hidden", texte, {})
            elif taille is not None and taille <= self.taille_max:
                ajouter("taille", texte, {"taille_police": round(taille, 2)})
            elif largeur is not None and largeur <= self.largeur_max:
                ajouter("largeur", texte, {"largeur_caracteres": largeur})
            else:
                confondue = self._confondue(passage.couleurs(), passage.fonds)
                if confondue is not None:
                    ajouter("couleur_fond", texte, confondue)
        for procede, textes, detail in groupes:
            if not self.signaler(nom, index, procede, "".join(textes), **detail):
                return False
        return True

    def _confondue(
        self, couleurs: list[Couleur | None], fonds: Callable[[], list[Teinte]]
    ) -> dict[str, Any] | None:
        """Le detail si le texte se confond avec son fond dans tous les cas possibles."""
        connues = [c for c in couleurs if c is not None]
        if not connues or len(connues) < len(couleurs):
            return None
        ecarts: list[float] = []
        for fond in fonds():
            if isinstance(fond, Fond):
                return None
            ecarts.extend(distance(couleur, fond) for couleur in connues)
        if max(ecarts) > self.seuil_couleur:
            return None
        return {"couleur_texte": en_hexa(connues[0]), "distance_couleur": round(max(ecarts), 4)}

    @staticmethod
    def _ancetres(element: Element, parents: dict[Element, Element]) -> list[Element]:
        resultat: list[Element] = []
        courant = parents.get(element)
        while courant is not None and len(resultat) < 64:
            resultat.append(courant)
            courant = parents.get(courant)
        return resultat


class DocxTexteMasque:
    nom: str = CODE
    types: tuple[str, ...] = ("application/zip",)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        docx = lire_docx(contexte)
        analyse = _Analyse(contexte, Mise(docx, contexte))
        for nom in docx.noms(_PARTIES_TEXTE):
            octets = docx.partie(nom)
            if octets is not None:
                analyse.partie(nom, octets)
        return analyse.anomalies


inscrire(DocxTexteMasque())
