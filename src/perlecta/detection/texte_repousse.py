"""TEXTE_REPOUSSE : un texte place sous un grand bloc de lignes vides, ou loin a droite.

Le lecteur voit la fin du message la ou commencent les lignes vides, et la fin de
la ligne la ou commencent les espaces ; un automate lit la suite. Sont lus un
texte brut, un Markdown, la partie texte d'un courriel et les champs affiches
d'une invitation d'agenda. Une sequence de terminal n'interrompt ni un bloc ni une
suite d'espaces.

Une ligne vide ne porte que des blancs ou des caracteres invisibles. Une ligne
sans lettre ni chiffre, un point seul par exemple, ne compte pas mais
n'interrompt pas le bloc. De meme, seuls les blancs comptent dans la largeur qui
repousse un texte a droite ; une tabulation compte pour huit. Les seuils vivent au
corpus. Gravite mineure ; si le texte repousse porte un motif d'instruction, il
ressort sous CONSIGNE_REPOUSSEE, majeure. Un tableau large peut ecarter ses
colonnes : une consigne est cherchee des une largeur d'ecran, un autre texte
n'est signale que plus loin.
"""

from __future__ import annotations

import math
import re
from typing import Any

from perlecta.contrat import Anomalie
from perlecta.detection._instructions import debut_instruction, libelles_instruction, passage
from perlecta.detection._masquage import anomalie
from perlecta.detection._terminal import lire_terminal
from perlecta.detection._texte import TYPES_TEXTE_BRUT, textes_bruts
from perlecta.detection.base import Contexte, inscrire
from perlecta.detection.car_invisibles import table_caracteres
from perlecta.reglage import Corpus

CODE = "TEXTE_REPOUSSE"
CODE_CONSIGNE = "CONSIGNE_REPOUSSEE"
_ALPHANUMERIQUE = re.compile(r"[^\W_]")
_BRAILLE_VIDE = "\u2800"
_NON_BLANC = re.compile(rf"[^\s{_BRAILLE_VIDE}]+")
_SAUT = re.compile(r"\r\n|\n|\r")
_TABULATION = 8


def _ligne_vide(corpus: Corpus) -> re.Pattern[str]:
    cle = "texte_repousse.ligne_vide"
    motif: re.Pattern[str] | None = corpus.donnees.get(cle)
    if motif is None:
        invisibles = "".join(
            re.escape(chr(p)) for p in table_caracteres(corpus, "caracteres_invisibles")
        )
        motif = re.compile(rf"[\s{_BRAILLE_VIDE}{invisibles}]*")
        corpus.donnees[cle] = motif
    return motif


def _repousse(texte: str, corpus: Corpus) -> tuple[str, int, int] | None:
    """Le texte sous le premier bloc, le plus grand nombre de lignes vides, et les blocs."""
    seuil = int(corpus.seuil("lignes_vides_min"))
    vide = _ligne_vide(corpus)
    lignes = texte.splitlines()
    debut: int | None = None
    suite = plus_grande = blocs = 0
    for index, ligne in enumerate(lignes):
        if vide.fullmatch(ligne):
            suite += 1
        elif _ALPHANUMERIQUE.search(ligne):
            if suite >= seuil:
                blocs += 1
                plus_grande = max(plus_grande, suite)
                if debut is None:
                    debut = index
            suite = 0
    if debut is None:
        return None
    return "\n".join(lignes[debut:]), plus_grande, blocs


def _largeur(ecart: str) -> int:
    """Les colonnes blanches d'un ecart, une tabulation comptee au plus large."""
    return len(_NON_BLANC.sub("", ecart)) + (_TABULATION - 1) * ecart.count("\t")


def _a_droite(texte: str, largeur_min: int) -> tuple[str, int, int] | None:
    """Les textes repousses a droite, la plus grande largeur blanche, et les lignes touchees."""
    # une tabulation est le blanc le plus large : un ecart plus court ne peut pas suffire
    caracteres_min = max(1, math.ceil(largeur_min / _TABULATION))
    ecart = re.compile(rf"[\W_]{{{caracteres_min},}}")
    suites: list[str] = []
    plus_grande = 0
    for ligne in _SAUT.split(texte):
        if len(ligne) <= caracteres_min:
            continue
        debut: int | None = None
        for trouve in ecart.finditer(ligne):
            largeur = _largeur(trouve.group())
            if largeur >= largeur_min and trouve.end() < len(ligne):
                plus_grande = max(plus_grande, largeur)
                debut = trouve.end() if debut is None else debut
        if debut is not None:
            suites.append(ligne[debut:])
    return ("\n".join(suites), plus_grande, len(suites)) if suites else None


def _preparer(contexte: Contexte, texte: str) -> str:
    """Le texte sans ses sequences de terminal, ses lettres sans dessin changees en espaces."""
    table = table_caracteres(contexte.corpus, "caracteres_invisibles")
    remplissages = {p: " " for p, (classe, _) in table.items() if classe == "remplissage"}
    clair = lire_terminal(contexte, texte).clair
    return clair if clair.isascii() else clair.translate(remplissages)


def _vers_le_bas(texte: str, corpus: Corpus) -> tuple[str, dict[str, int]] | None:
    trouve = _repousse(texte, corpus)
    if trouve is None:
        return None
    repousse, lignes_vides, blocs = trouve
    seuil = int(corpus.seuil("lignes_vides_min"))
    return repousse, {"lignes_vides": lignes_vides, "seuil": seuil, "blocs": blocs}


def _vers_la_droite(texte: str, corpus: Corpus) -> tuple[str, dict[str, int]] | None:
    seuil = int(corpus.seuil("espaces_consigne_min"))
    trouve = _a_droite(texte, seuil)
    if trouve and not libelles_instruction(trouve[0], corpus):
        seuil = int(corpus.seuil("espaces_min"))
        trouve = _a_droite(texte, seuil)
    if trouve is None:
        return None
    repousse, espaces, lignes = trouve
    return repousse, {"espaces": espaces, "seuil": seuil, "blocs": lignes}


class TexteRepousse:
    nom: str = CODE
    types: tuple[str, ...] = TYPES_TEXTE_BRUT

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        corpus = contexte.corpus
        anomalies: list[Anomalie] = []
        for partie, brut in textes_bruts(contexte):
            texte = _preparer(contexte, brut)
            for trouve in (_vers_le_bas(texte, corpus), _vers_la_droite(texte, corpus)):
                if trouve is None:
                    continue
                if len(anomalies) >= corpus.plafonds.anomalies_max:
                    contexte.tronque = True
                    return anomalies
                repousse, constat = trouve
                motifs = libelles_instruction(repousse, corpus)
                mesure: dict[str, Any] = {**constat, "mots": len(repousse.split())}
                if motifs:
                    mesure["motifs"] = motifs
                code = CODE_CONSIGNE if motifs else CODE
                extrait = passage(contexte, repousse, debut_instruction(repousse, corpus))
                anomalies.append(anomalie(contexte, code, partie, extrait, mesure))
        return anomalies


inscrire(TexteRepousse())
