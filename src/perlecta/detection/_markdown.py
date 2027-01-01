"""Du Markdown au HTML qu'il laisse passer, sans en rendre la mise en forme.

Markdown recopie tel quel le HTML ecrit dans le texte. Seul le code ne l'est
pas : un exemple de balise cachee, dans un bloc ou entre accents graves, est
affiche au lecteur. Ce module ecrit donc le code en texte et laisse le reste.

La frontiere entre code et HTML est celle de CommonMark, parce qu'un ecart
serait une cachette : dans un bloc HTML, ``` n'ouvre pas de bloc de code.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from html import escape, unescape

from perlecta.detection._liens import ADRESSE_MAX

_CLOTURE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_BLOC_TEXTE = re.compile(r" {0,3}<(script|pre|style|textarea)(?=[\s>]|$)", re.IGNORECASE)
_BLOC_HTML = re.compile(
    r" {0,3}(?:</?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col"
    r"|colgroup|dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame"
    r"|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|nav"
    r"|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th"
    r"|thead|title|tr|track|ul)(?=[\s/>]|$))",
    re.IGNORECASE,
)
# une autre balise, seule sur sa ligne, n'ouvre un bloc qu'en dehors d'un paragraphe
_BALISE_SEULE = re.compile(r" {0,3}</?[a-z][^<>]*>\s*", re.IGNORECASE)
_ELEMENT_DE_LISTE = re.compile(r"\s*(?:[-+*]|\d{1,9}[.)])(?:\s|$)")
# [//]: # (texte) : une definition de lien ne s'affiche pas, c'est le commentaire de Markdown
_DEFINITION = re.compile(r" {0,3}\[[^\[\]]{1,999}\]:(.*)")
_ADRESSE_DE_DEFINITION = re.compile(r"\A\s*(?:<[^<>\s:]{1,20}://[^<>]*>|[^<>\s:]{1,20}://\S*)")
_DESTINATION_DE_DEFINITION = re.compile(
    r"^[ >]{0,20}\[[^\[\]\n]{1,999}\]:\s*(<[^<>\n]*>|[^\s<]\S*)", re.MULTILINE
)
_JETON_DE_LIEN = re.compile(r"\\[!-/:-@\[-`{-~]|\]\(|[()]|\s+|<[^<>\n]*>")
_ECHAPPEMENT = re.compile(r"\\([!-/:-@\[-`{-~])")
_JETON = re.compile(r"\\.|<!--.*?-->|</?[a-zA-Z][^<>]*>|`+", re.DOTALL)
# au-dela, cmark (GitHub) affiche la suite et lit le HTML qu'elle entoure ; CommonMark
# n'a pas de limite et y voit du code
_SUITE_MAX = 80


def _en_ligne(texte: str, code: Callable[[str], str]) -> str:
    """Reecrit par `code` les passages entre accents graves d'un paragraphe.

    Quand les moteurs de rendu ne s'accordent pas sur ce qui est du code, les deux
    lectures sont rendues : n'en garder qu'une ferait de l'autre une cachette.
    """
    if "`" not in texte and "\\" not in texte:
        return texte
    lecture = _lire_en_ligne(texte, code, len(texte))
    if "`" * (_SUITE_MAX + 1) not in texte:
        return lecture
    autre = _lire_en_ligne(texte, code, _SUITE_MAX)
    return lecture if autre == lecture else lecture + "\n\n" + autre


def _lire_en_ligne(texte: str, code: Callable[[str], str], suite_max: int) -> str:
    # positions des suites d'accents graves, par longueur, de la fin vers le debut
    suites: dict[int, list[int]] = {}
    for suite in re.finditer(r"`+", texte):
        suites.setdefault(len(suite.group()), []).append(suite.start())
    for positions in suites.values():
        positions.reverse()
    m: re.Match[str] | None
    morceaux: list[str] = []
    position = 0
    while m := _JETON.search(texte, position):
        morceaux.append(texte[position : m.start()])
        jeton, position = m.group(), m.end()
        if jeton.startswith("\\"):
            # \< s'affiche, \` n'ouvre pas de code
            morceaux.append("&lt;" if jeton == "\\<" else jeton)
        elif jeton.startswith("`"):
            # apres \`, le reste de la suite ouvre du code : sa longueur peut manquer a la table
            fermantes = suites.get(len(jeton), []) if len(jeton) <= suite_max else []
            while fermantes and fermantes[-1] < position:
                fermantes.pop()
            if fermantes:
                fin = fermantes[-1]
                morceaux.append(code(texte[position:fin]))
                position = fin + len(jeton)
            else:
                morceaux.append(jeton)
        else:
            morceaux.append(jeton)
    morceaux.append(texte[position:])
    return "".join(morceaux)


def html_de_markdown(texte: str) -> str:
    """Le HTML que ce Markdown laisse passer, son code ecrit en texte."""
    return _reecrire(texte, escape, _definition_en_commentaire)


def _definition_en_commentaire(definition: re.Match[str]) -> str:
    # une adresse web n'est pas un commentaire : elle se lit comme un lien
    reste = _ADRESSE_DE_DEFINITION.sub("", definition.group(1))
    return "<!--" + reste.replace("--", "- -") + "-->"


def sans_code(texte: str) -> str:
    """Ce Markdown sans son code, ou une adresse n'est qu'un exemple."""
    return _reecrire(texte, lambda _: " ", lambda definition: definition.group())


def adresses_markdown(texte: str) -> Iterator[str]:
    """Les destinations des liens et des images d'un Markdown deja prive de son code."""
    for definition in _DESTINATION_DE_DEFINITION.finditer(texte):
        yield _destination(definition.group(1))
    # debut de chaque destination ouverte, None pour une parenthese qu'elle contient
    ouvertes: list[int | None] = []
    for m in _JETON_DE_LIEN.finditer(texte):
        jeton = m.group()
        if jeton == "](":
            ouvertes.append(m.end())
        elif jeton == "(":
            ouvertes.append(None)
        elif jeton == ")":
            debut = ouvertes.pop() if ouvertes else None
            if debut is not None:
                yield _destination(texte[debut : min(m.start(), debut + ADRESSE_MAX + 1)])
        elif ouvertes and ouvertes[-1] == m.start() and jeton.isspace():
            ouvertes[-1] = m.end()
        elif jeton.isspace() or jeton.startswith("<"):
            if ouvertes and jeton.startswith("<") and ouvertes[-1] == m.start():
                yield _destination(jeton)
            elif ouvertes and (debut := ouvertes[-1]) is not None:
                # un titre peut suivre l'adresse
                yield _destination(texte[debut : min(m.start(), debut + ADRESSE_MAX + 1)])
            ouvertes.clear()


def _destination(brute: str) -> str:
    if brute.startswith("<") and brute.endswith(">"):
        brute = brute[1:-1]
    return unescape(_ECHAPPEMENT.sub(r"\1", brute))


def _reecrire(
    texte: str, code: Callable[[str], str], definition: Callable[[re.Match[str]], str]
) -> str:
    sortie: list[str] = []
    paragraphe: list[str] = []
    cloture = ""  # la suite qui a ouvert le bloc de code
    fin_html: str | None = None  # ce qui ferme le bloc HTML ouvert, "" pour une ligne vide
    dans_liste = False
    precedente_vide = True

    def vider() -> None:
        if paragraphe:
            sortie.append(_en_ligne("\n".join(paragraphe), code))
            paragraphe.clear()

    for ligne in texte.splitlines():
        vide = not ligne.strip()
        if cloture:
            fermante = _CLOTURE.fullmatch(ligne)
            if fermante and fermante.group(1).startswith(cloture) and not fermante.group(2).strip():
                cloture = ""
            else:
                sortie.append(code(ligne))
            continue
        if fin_html is None:
            en_retrait = ligne.startswith(("    ", "\t")) and not vide
            if en_retrait and precedente_vide and not dans_liste:
                vider()
                sortie.append(code(ligne))
                continue  # la ligne suivante, si elle est en retrait, est encore du code
            ouvrante = _CLOTURE.fullmatch(ligne if not dans_liste else ligne.lstrip())
            if ouvrante and not ("`" in ouvrante.group(1) and "`" in ouvrante.group(2)):
                vider()
                cloture = ouvrante.group(1)
                precedente_vide = False
                continue
            bloc_texte = _BLOC_TEXTE.match(ligne)
            if re.match(r" {0,3}<!--", ligne):
                fin_html = "-->"
            elif bloc_texte:
                fin_html = "</" + bloc_texte.group(1).lower() + ">"
            elif _BLOC_HTML.match(ligne) or (not paragraphe and _BALISE_SEULE.fullmatch(ligne)):
                fin_html = ""
            if fin_html is not None:
                vider()
        if fin_html is not None:
            sortie.append(ligne)
            if (fin_html and fin_html in ligne.lower()) or (not fin_html and vide):
                fin_html = None
            precedente_vide = vide
            continue
        definie = _DEFINITION.match(ligne) if not paragraphe else None
        if vide:
            vider()
            sortie.append("")
        elif definie:
            sortie.append(definition(definie))
        else:
            if _ELEMENT_DE_LISTE.match(ligne):
                dans_liste = True
            elif not ligne[0].isspace() and precedente_vide:
                dans_liste = False
            paragraphe.append(ligne)
        precedente_vide = vide
    vider()
    return "\n".join(sortie)
