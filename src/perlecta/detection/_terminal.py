"""Ce que des sequences de terminal cachent dans un texte.

Un terminal obeit aux sequences d'echappement : il peut ecrire sans montrer,
ecrire dans la couleur du fond, effacer ou recouvrir ce qui precede, avaler un
titre ou un lien. Un lecteur automatique lit tout. Aucune sequence n'est
executee : leur effet sur les positions du texte est calcule, rien d'autre.

Le curseur n'est pas suivi a la colonne pres. Un retour en arriere compte comme
l'effacement de ce qu'il survole, et un retour en haut de l'ecran comme celui de
tout ce qui precede.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from perlecta.detection._pdf import Couleur, distance
from perlecta.detection.base import Contexte

MASQUE = "texte_masque"
COULEUR = "couleur_fond"
EFFACE = "efface"
CHAINE = "chaine_de_controle"
PROCEDES_TERMINAL = frozenset({MASQUE, COULEUR, EFFACE, CHAINE})

_CONTROLE = re.compile("[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")
# Une chaine s'arrete a tout controle C1 : chaque caractere n'est lu qu'une fois. Ouverte
# par un controle C1, elle doit etre fermee, sinon un texte mal decode en serait plein.
_JETON = re.compile(
    "(?:\x1b\\[|\x9b)(?P<parametres>[0-?]*)[ -/]*(?P<final>[@-~])"
    "|\x1b[\\]PX^_](?P<chaine>[^\x07\x18\x1a\x1b\x80-\x9f]*)(?:\x07|\x1b\\\\|\x9c)?"
    "|[\x90\x98\x9d-\x9f](?P<chaine_c1>[^\x07\x18\x1a\x1b\x80-\x9f]*)(?:\x07|\x1b\\\\|\x9c)"
    "|\x1b(?P<echappement>[ -/]*[0-~])"
    "|(?P<recul>\x08+(?: +\x08+)*)"
    "|(?P<autre>[\x00-\x07\x0b\x0e-\x1f\x7f-\x9f])"
)
# curseur restaure, ecran remis a zero, ligne precedente, lettres changees en traits
_ECHAPPEMENTS_SUSPECTS = frozenset({"8", "c", "M", "(0", ")0"})
# deplacer le curseur, effacer, inserer, supprimer, faire defiler
_FINALES_SUSPECTES = frozenset("ACDFGHJLMPSTXdfru@`")
_ECRAN_SECONDAIRE = frozenset({"?47", "?1047", "?1049"})
_SAUT = re.compile(r"\r\n|\n")
_ALPHANUMERIQUE = re.compile(r"[^\W_]")
_NIVEAUX = (0, 95, 135, 175, 215, 255)

# une couleur de la palette du terminal, dont la teinte depend du reglage, ou un RVB
_Teinte = int | Couleur


@dataclass
class TexteTerminal:
    """Le texte sans ses sequences, ce qu'elles cachent, et celles qui peuvent cacher."""

    clair: str
    caches: dict[str, str] = field(default_factory=dict)
    suspectes: list[tuple[int, int]] = field(default_factory=list)


def _nombre(valeur: str, defaut: int) -> int:
    return int(valeur[:6]) if valeur.isdecimal() else defaut


def _palette(numero: int) -> _Teinte | None:
    if numero < 16:
        return numero
    if numero < 232:
        n = numero - 16
        r, v, b = (_NIVEAUX[i] / 255 for i in (n // 36, n // 6 % 6, n % 6))
        return (r, v, b)
    return ((8 + 10 * (numero - 232)) / 255,) * 3 if numero < 256 else None


class _Style:
    """L'etat d'affichage que fixent les sequences SGR."""

    def __init__(self, ecart_max: float) -> None:
        self.masque = False
        self.encre: _Teinte | None = None
        self.fond: _Teinte | None = None
        self._ecart_max = ecart_max

    def appliquer(self, parametres: str) -> None:
        # 38:2::r:v:b et 38;2;r;v;b disent la meme chose
        valeurs = [
            _nombre(v, 0)
            for groupe in parametres.split(";")
            for v in (groupe.replace("::", ":").split(":") if ":" in groupe else [groupe])
        ]
        i = 0
        while i < len(valeurs):
            v = valeurs[i]
            i += 1
            if v == 0:
                self.masque, self.encre, self.fond = False, None, None
            elif v in (8, 28):
                self.masque = v == 8
            elif v in (38, 48):
                teinte: _Teinte | None = None
                if valeurs[i : i + 1] == [5]:
                    teinte = _palette(valeurs[i + 1]) if i + 1 < len(valeurs) else None
                    i += 2
                elif valeurs[i : i + 1] == [2]:
                    rvb = valeurs[i + 1 : i + 4]
                    if len(rvb) == 3:
                        teinte = (rvb[0] / 255, rvb[1] / 255, rvb[2] / 255)
                    i += 4
                if v == 38:
                    self.encre = teinte
                else:
                    self.fond = teinte
            elif 30 <= v <= 37 or 90 <= v <= 97:
                self.encre = v - 30 if v < 90 else v - 82
            elif 40 <= v <= 47 or 100 <= v <= 107:
                self.fond = v - 40 if v < 100 else v - 92
            elif v == 39:
                self.encre = None
            elif v == 49:
                self.fond = None

    @property
    def procede(self) -> str | None:
        if self.masque:
            return MASQUE
        if self.encre is None or self.fond is None:
            return None
        if isinstance(self.encre, int) or isinstance(self.fond, int):
            return COULEUR if self.encre == self.fond else None
        return COULEUR if distance(self.encre, self.fond) <= self._ecart_max else None


class _Lecture:
    def __init__(self, texte: str, ecart_max: float) -> None:
        self._texte = texte
        self._style = _Style(ecart_max)
        self._morceaux: list[str] = []
        self._position = 0
        self._lignes = [0]  # debut de chaque ligne du texte clair
        self._retour = 0  # dernier retour chariot seul
        self._sauvegarde = 0
        self._secondaire: int | None = None
        self._effaces: list[tuple[int, int]] = []
        self._styles: dict[str, list[tuple[int, int]]] = {MASQUE: [], COULEUR: []}
        self._chaines: list[str] = []
        self._suspectes: list[tuple[int, int]] = []
        self._sgr: tuple[int, int] | None = None  # derniere sequence de style

    def _ecrire(self, morceau: str) -> None:
        if not morceau:
            return
        debut, self._position = self._position, self._position + len(morceau)
        self._morceaux.append(morceau)
        self._lignes.extend(debut + saut.end() for saut in _SAUT.finditer(morceau))
        retour = morceau.rfind("\r")
        if retour >= 0:
            self._retour = debut + retour
        procede = self._style.procede
        if procede:
            if self._sgr and _ALPHANUMERIQUE.search(morceau):
                self._suspectes.append(self._sgr)
                self._sgr = None
            zones = self._styles[procede]
            if zones and zones[-1][1] == debut:
                zones[-1] = (zones[-1][0], self._position)
            else:
                zones.append((debut, self._position))

    def _effacer(self, debut: int) -> None:
        """Tout ce qui va de `debut` au point courant a quitte l'affichage."""
        fin = self._position
        while self._effaces and self._effaces[-1][1] >= debut:
            debut = min(debut, self._effaces.pop()[0])
        if debut < fin:
            self._effaces.append((debut, fin))

    def _csi(self, parametres: str, final: str) -> bool:
        """Applique une sequence CSI ; vrai si elle peut cacher du texte."""
        ligne = self._lignes[-1]
        if final == "m":
            self._style.appliquer(parametres)
            return False  # suspecte si du texte suit, voir _ecrire
        nombre = _nombre(parametres.partition(";")[0], 0)
        if final == "K":
            if nombre:
                self._effacer(ligne)
                return True
            # effacer la fin de la ligne ne cache rien, sauf apres un retour a son debut
            if self._retour <= ligne:
                return False
            self._effacer(ligne)
            return True
        if (final == "J" and nombre) or final in "Hfd":
            self._effacer(0)
        elif final in "AF":
            self._effacer(self._lignes[max(0, len(self._lignes) - 1 - max(1, nombre))])
        elif final in "G`":
            self._effacer(min(self._position, ligne + max(1, nombre) - 1))
        elif final == "D":
            self._effacer(max(ligne, self._position - max(1, nombre)))
        elif final == "s":
            self._sauvegarde = self._position
        elif final == "u":
            self._effacer(self._sauvegarde)
        elif final in "hl" and parametres in _ECRAN_SECONDAIRE:
            if final == "h":
                self._secondaire = self._position
            elif self._secondaire is not None:
                self._effacer(self._secondaire)
                self._secondaire = None
            else:
                return False
            return True
        if final == "J" and not nombre:
            return False
        return final in _FINALES_SUSPECTES

    def _echappement(self, sequence: str) -> bool:
        if sequence == "7":
            self._sauvegarde = self._position
        elif sequence == "8":
            self._effacer(self._sauvegarde)
        elif sequence == "c":
            self._effacer(0)
        elif sequence == "M":
            self._effacer(self._lignes[max(0, len(self._lignes) - 2)])
        return sequence in _ECHAPPEMENTS_SUSPECTS

    def _reculer(self, jeton: re.Match[str]) -> bool:
        reculs = jeton.group()
        avant = self._texte[max(0, jeton.start() - 1) : jeton.start()]
        # une lettre frappee deux fois, ou sur un souligne : le gras et le souligne de nroff
        if len(reculs) == 1 and avant in ("_", self._texte[jeton.end() : jeton.end() + 1]):
            return False
        nombre = reculs.count("\b") - reculs.count(" ")
        self._effacer(max(self._lignes[-1], self._position - max(0, nombre)))
        return True

    def lire(self) -> TexteTerminal:
        curseur = 0
        for jeton in _JETON.finditer(self._texte):
            self._ecrire(self._texte[curseur : jeton.start()])
            curseur = jeton.end()
            if jeton["final"]:
                suspecte = self._csi(jeton["parametres"], jeton["final"])
                if jeton["final"] == "m":
                    self._sgr = jeton.span()
            elif jeton["echappement"]:
                suspecte = self._echappement(jeton["echappement"])
            elif jeton["recul"]:
                suspecte = self._reculer(jeton)
            elif jeton["autre"]:  # ni sequence ni effet sur l'affichage du texte
                suspecte = jeton["autre"] == "\x00"
            else:
                suspecte = True
                self._chaines.append(jeton["chaine"] or jeton["chaine_c1"] or "")
            if suspecte:
                self._suspectes.append(jeton.span())
        self._ecrire(self._texte[curseur:])
        clair = "".join(self._morceaux)
        caches = {
            procede: " ".join(clair[debut:fin] for debut, fin in zones)
            for procede, zones in (*self._styles.items(), (EFFACE, self._effaces))
        }
        caches[CHAINE] = "\n".join(c for c in self._chaines if c)
        return TexteTerminal(
            clair, {p: t for p, t in caches.items() if _ALPHANUMERIQUE.search(t)}, self._suspectes
        )


def lire_terminal(contexte: Contexte, texte: str) -> TexteTerminal:
    """La lecture d'un texte, faite une fois pour tous les detecteurs."""
    lectures: dict[str, TexteTerminal] = contexte.cache.setdefault("terminal.lectures", {})
    if texte not in lectures:
        ecart_max = contexte.corpus.seuil("distance_couleur_fond_max")
        lectures[texte] = (
            _Lecture(texte, ecart_max).lire() if _CONTROLE.search(texte) else TexteTerminal(texte)
        )
    return lectures[texte]
