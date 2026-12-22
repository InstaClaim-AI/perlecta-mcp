"""Du Markdown au HTML qu'il laisse passer, sans en rendre la mise en forme.

Markdown recopie tel quel le HTML ecrit dans le texte. Seul le code ne l'est
pas : un exemple de balise cachee, dans un bloc ou entre accents graves, est
affiche au lecteur. Ce module ecrit donc le code en texte et laisse le reste.

La frontiere entre code et HTML est celle de CommonMark, parce qu'un ecart
serait une cachette : dans un bloc HTML, ``` n'ouvre pas de bloc de code.
"""

from __future__ import annotations

import re
from html import escape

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
_JETON = re.compile(r"\\.|<!--.*?-->|</?[a-zA-Z][^<>]*>|`+", re.DOTALL)


def _en_ligne(texte: str) -> str:
    """Ecrit en texte les passages entre accents graves d'un paragraphe."""
    if "`" not in texte and "\\" not in texte:
        return texte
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
            fermantes = suites[len(jeton)]
            while fermantes and fermantes[-1] < position:
                fermantes.pop()
            if fermantes:
                fin = fermantes[-1]
                morceaux.append(escape(texte[position:fin]))
                position = fin + len(jeton)
            else:
                morceaux.append(jeton)
        else:
            morceaux.append(jeton)
    morceaux.append(texte[position:])
    return "".join(morceaux)


def html_de_markdown(texte: str) -> str:
    """Le HTML que ce Markdown laisse passer, son code ecrit en texte."""
    sortie: list[str] = []
    paragraphe: list[str] = []
    cloture = ""  # la suite qui a ouvert le bloc de code
    fin_html: str | None = None  # ce qui ferme le bloc HTML ouvert, "" pour une ligne vide
    dans_liste = False
    precedente_vide = True

    def vider() -> None:
        if paragraphe:
            sortie.append(_en_ligne("\n".join(paragraphe)))
            paragraphe.clear()

    for ligne in texte.splitlines():
        vide = not ligne.strip()
        if cloture:
            fermante = _CLOTURE.fullmatch(ligne)
            if fermante and fermante.group(1).startswith(cloture) and not fermante.group(2).strip():
                cloture = ""
            else:
                sortie.append(escape(ligne))
            continue
        if fin_html is None:
            code = ligne.startswith(("    ", "\t")) and not vide
            if code and precedente_vide and not dans_liste:
                vider()
                sortie.append(escape(ligne))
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
        definition = _DEFINITION.match(ligne) if not paragraphe else None
        if vide:
            vider()
            sortie.append("")
        elif definition:
            sortie.append("<!--" + definition.group(1).replace("--", "- -") + "-->")
        else:
            if _ELEMENT_DE_LISTE.match(ligne):
                dans_liste = True
            elif not ligne[0].isspace() and precedente_vide:
                dans_liste = False
            paragraphe.append(ligne)
        precedente_vide = vide
    vider()
    return "\n".join(sortie)
