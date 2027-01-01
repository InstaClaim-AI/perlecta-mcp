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
from dataclasses import dataclass
from html import escape, unescape

from perlecta.contrat import Anomalie
from perlecta.detection._liens import ADRESSE_MAX
from perlecta.detection._texte import decoder_texte
from perlecta.detection.base import Contexte
from perlecta.typage import MARKDOWN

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
_ELEMENT_DE_LISTE = re.compile(r"\s*(?:[-+*]|\d{1,9}[.)])(?:\s|$)")
# [//]: # (texte) : une definition de lien ne s'affiche pas, c'est le commentaire de Markdown
_DEFINITION = re.compile(r" {0,3}\[[^\[\]]{1,999}\]:(.*)")
_ADRESSE_DE_DEFINITION = re.compile(r"\A\s*(?:<[^<>\s:]{1,20}://[^<>]*>|[^<>\s:]{1,20}://\S*)")
_DESTINATION_DE_DEFINITION = re.compile(
    r"^[ >]{0,20}\[[^\[\]\n]{1,999}\]:\s*(<[^<>\n]*>|[^\s<]\S*)", re.MULTILINE
)
_JETON_DE_LIEN = re.compile(r"\\[!-/:-@\[-`{-~]|\]\(|[()]|\s+|<[^<>\n]*>")
_ECHAPPEMENT = re.compile(r"\\([!-/:-@\[-`{-~])")
_JETON = re.compile(r"\\.|<|`+", re.DOTALL)
# la balise exacte de CommonMark : mal formee ou jamais fermee, elle s'affiche
_BALISE = re.compile(
    r"</[a-z][a-z0-9-]*\s*>"
    r"|<[a-z][a-z0-9-]*"
    r"(?:\s+[a-z_:][a-z0-9_.:-]*(?:\s*=\s*(?:[^\s\"'=<>`]+|'[^']*'|\"[^\"]*\"))?)*"
    r"\s*/?>",
    re.IGNORECASE | re.ASCII,
)
# <?...?>, <![CDATA[...]]> et <!X...> : un navigateur y voit un commentaire, clos au premier >
_AUTRES_BALISAGES = (("<?", "?>"), ("<![CDATA[", "]]>"))
_DECLARATION = re.compile(r"<![a-z]", re.IGNORECASE | re.ASCII)
_DECLARATION_GITHUB = re.compile(r"<![A-Z]+\s")
# GitHub affiche ces balises au lieu de les appliquer
_BALISE_FILTREE = re.compile(
    r"<(?=/?(?:title|textarea|style|xmp|iframe|noembed|noframes|script|plaintext)(?:\s|/?>|$))",
    re.IGNORECASE,
)
_TITRE = re.compile(r" {0,3}#{1,6}(?:\s|$)")
_FILET = re.compile(r" {0,3}(?:=+|-+|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,}|(?:-[ \t]*){3,})\s*")
_ELEMENT = re.compile(r"\s*(?:[-+*]|(\d{1,9})[.)])\s+\S")
_CONTENEUR = re.compile(r"(?:[ \t]*(?:>|[-+*](?=\s|$)|\d{1,9}[.)](?=\s|$))[ \t]?)+")
# la ligne de tirets sous l'en-tete d'un tableau GitHub
_TABLEAU = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*")
_CELLULE = re.compile(r"(?<!\\)\|")
_CITATION = re.compile(r" {0,3}>[ \t]?")


@dataclass(frozen=True)
class _Moteur:
    """Ce qui separe les moteurs de rendu sur la frontiere entre texte, code et HTML."""

    github: bool

    @property
    def suite_max(self) -> int | None:
        # au-dela de 80 accents graves, cmark-gfm affiche la suite
        return 80 if self.github else None

    def fin_de_commentaire(self, texte: str, debut: int) -> int:
        """La fin du commentaire ouvert en `debut`, ou -1 s'il n'en est pas un."""
        ouvert = debut + len("<!--")
        if self.github:
            # un commentaire ne contient pas --, et ne commence ni par > ni par ->
            if texte.startswith((">", "->"), ouvert):
                return -1
            fin = texte.find("--", ouvert)
            return fin + 3 if fin >= 0 and texte.startswith(">", fin + 2) else -1
        for vide in (">", "->"):
            if texte.startswith(vide, ouvert):
                return ouvert + len(vide)
        fin = texte.find("-->", ouvert)
        return fin + 3 if fin >= 0 else -1


_COMMONMARK = _Moteur(github=False)
_GITHUB = _Moteur(github=True)


@dataclass(frozen=True)
class _Ecriture:
    """Comment ecrire ce qui n'est pas du HTML."""

    code: Callable[[str], str]
    definition: Callable[[re.Match[str]], str]
    chevron: str  # un < qui s'affiche
    # un moteur ecrit <p> : une balise laissee ouverte plus haut s'y arrete
    paragraphe: tuple[str, str] = ("", "")


def _balisage(texte: str, debut: int, moteur: _Moteur, absents: set[str]) -> tuple[str, int] | None:
    """Le HTML qui commence au < de `debut` et sa fin, ou rien si ce < s'affiche.

    `absents` retient les fins introuvables : elles le restent plus loin.
    """
    if balise := _BALISE.match(texte, debut):
        if moteur.github and _BALISE_FILTREE.match(texte, debut):
            return None
        return balise.group(), balise.end()
    if texte.startswith("<!--", debut):
        if "-->" in absents:
            return None
        fin = moteur.fin_de_commentaire(texte, debut)
        if fin < 0:
            if not moteur.github:
                absents.add("-->")
            return None
        contenu = texte[debut + len("<!--") : max(fin - len("-->"), debut + len("<!--"))]
        return f"<!--{contenu or ' '}-->", fin
    fermetures = [f for ouverture, f in _AUTRES_BALISAGES if texte.startswith(ouverture, debut)]
    declaration = _DECLARATION_GITHUB if moteur.github else _DECLARATION
    if not fermetures and declaration.match(texte, debut):
        fermetures = [">"]
    if not fermetures or fermetures[0] in absents:
        return None
    fin = texte.find(fermetures[0], debut + 2)
    if fin < 0:
        absents.add(fermetures[0])
        return None
    fin += len(fermetures[0])
    visible = texte.index(">", debut) + 1
    contenu = texte[debut + 1 : visible - 1].replace("--", "- -")
    return f"<!-- {contenu} -->{texte[visible:fin]}", fin


def _en_ligne(texte: str, ecriture: _Ecriture, moteur: _Moteur) -> str:
    """Reecrit un paragraphe : son code, et les < qui n'ouvrent pas de HTML."""
    if not any(c in texte for c in "`\\<"):
        return texte
    # positions des suites d'accents graves, par longueur, de la fin vers le debut
    suites: dict[int, list[int]] = {}
    for suite in re.finditer(r"`+", texte):
        suites.setdefault(len(suite.group()), []).append(suite.start())
    for positions in suites.values():
        positions.reverse()
    absents: set[str] = set()
    m: re.Match[str] | None
    morceaux: list[str] = []
    position = 0
    while m := _JETON.search(texte, position):
        morceaux.append(texte[position : m.start()])
        jeton, position = m.group(), m.end()
        if jeton == "<":
            html = _balisage(texte, m.start(), moteur, absents)
            if html:
                morceaux.append(html[0])
                position = html[1]
            else:
                morceaux.append(ecriture.chevron)
        elif jeton.startswith("\\"):
            # \< s'affiche, \` n'ouvre pas de code
            morceaux.append("&lt;" if jeton == "\\<" else jeton)
        else:
            # apres \`, le reste de la suite ouvre du code : sa longueur peut manquer a la table
            fermantes = suites.get(len(jeton), [])
            if moteur.suite_max is not None and len(jeton) > moteur.suite_max:
                fermantes = []
            while fermantes and fermantes[-1] < position:
                fermantes.pop()
            if fermantes:
                fin = fermantes[-1]
                morceaux.append(ecriture.code(texte[position:fin]))
                position = fin + len(jeton)
            else:
                morceaux.append(jeton)
    morceaux.append(texte[position:])
    return "".join(morceaux)


def _lectures(texte: str, ecriture: _Ecriture) -> tuple[str, ...]:
    commonmark = _reecrire(texte, ecriture, _COMMONMARK)
    github = _reecrire(texte, ecriture, _GITHUB)
    return (commonmark,) if commonmark == github else (commonmark, github)


def html_de_markdown(texte: str) -> tuple[str, ...]:
    """Le HTML que ce Markdown laisse passer, son code ecrit en texte.

    Une lecture, ou deux quand CommonMark et GitHub ne s'accordent pas : n'en
    garder qu'une ferait de l'autre une cachette.
    """
    return _lectures(texte, _Ecriture(escape, _definition_en_commentaire, "&lt;", ("<p>", "</p>")))


def lectures_html(contexte: Contexte) -> tuple[str, ...]:
    """Le HTML d'un fichier a balises : le sien, ou celui que son Markdown laisse passer."""
    lectures: tuple[str, ...] | None = contexte.cache.get("markdown.lectures")
    if lectures is None:
        texte = decoder_texte(contexte.octets)
        lectures = html_de_markdown(texte) if contexte.type_detecte == MARKDOWN else (texte,)
        contexte.cache["markdown.lectures"] = lectures
    return lectures


def nouvelles(trouvees: list[Anomalie], deja: list[Anomalie]) -> list[Anomalie]:
    """Ce qu'une seconde lecture du meme fichier ajoute a la premiere."""
    vues = {(a.extrait, str(a.mesure)) for a in deja}
    return [a for a in trouvees if (a.extrait, str(a.mesure)) not in vues]


def _definition_en_commentaire(definition: re.Match[str]) -> str:
    # une adresse web n'est pas un commentaire : elle se lit comme un lien
    reste = _ADRESSE_DE_DEFINITION.sub("", definition.group(1))
    return "<!--" + reste.replace("--", "- -") + "-->"


def sans_code(texte: str) -> tuple[str, ...]:
    """Les lectures de ce Markdown sans son code, ou une adresse n'est qu'un exemple."""
    return _lectures(texte, _Ecriture(lambda _: " ", lambda definition: definition.group(), "<"))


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


def _fin_de_bloc_html(
    ligne: str, conteneur: re.Match[str] | None, dans_paragraphe: bool
) -> str | None:
    """Ce qui ferme le bloc HTML ouvert par cette ligne, "" pour une ligne vide."""
    if conteneur:
        ligne, dans_paragraphe = ligne[conteneur.end() :], False
    nue = ligne.lstrip(" ")
    if len(ligne) - len(nue) > 3 or not nue.startswith("<"):
        return None
    if bloc_texte := _BLOC_TEXTE.match(ligne):
        return "</" + bloc_texte.group(1).lower() + ">"
    for ouverture, fermeture in (("<!--", "-->"), *_AUTRES_BALISAGES):
        if nue.startswith(ouverture):
            return fermeture.lower()
    if _DECLARATION.match(nue):
        return ">"
    seule = _BALISE.match(nue)
    if _BLOC_HTML.match(ligne):
        return ""
    return "" if not dans_paragraphe and seule and not nue[seule.end() :].strip() else None


def _nouveau_bloc(ligne: str, paragraphe: list[str], dans_liste: bool) -> bool:
    if not paragraphe:
        return False
    if _TITRE.match(ligne) or _FILET.fullmatch(ligne):
        return True
    citation = _CITATION.match(ligne)
    if citation:
        return not _CITATION.match(paragraphe[-1]) or not ligne[citation.end() :].strip()
    element = _ELEMENT.match(ligne)
    # hors d'une liste, seul le numero 1 interrompt un paragraphe
    return bool(element and (dans_liste or element.group(1) in (None, "1")))


def _reecrire(texte: str, ecriture: _Ecriture, moteur: _Moteur) -> str:
    sortie: list[str] = []
    paragraphe: list[str] = []
    cloture = ""  # la suite qui a ouvert le bloc de code
    fin_html: str | None = None  # ce qui ferme le bloc HTML ouvert, "" pour une ligne vide
    dans_liste = False
    precedente_vide = True
    en_tableau = False
    html_en_citation = html_en_liste = False

    def vider() -> None:
        if paragraphe:
            ouvrant, fermant = ecriture.paragraphe
            lu = _en_ligne("\n".join(paragraphe), ecriture, moteur)
            sortie.append(ouvrant + lu + fermant)
            paragraphe.clear()

    def cellules(rangee: str) -> None:
        for cellule in _CELLULE.split(rangee):
            paragraphe.append(cellule)
            vider()

    for ligne in texte.splitlines():
        vide = not ligne.strip()
        if cloture:
            fermante = _CLOTURE.fullmatch(ligne)
            if fermante and fermante.group(1).startswith(cloture) and not fermante.group(2).strip():
                cloture = ""
            else:
                sortie.append(ecriture.code(ligne))
            continue
        if (html_en_citation and not _CITATION.match(ligne)) or (
            html_en_liste and not vide and not ligne[0].isspace()
        ):
            # la citation ou l'element de liste finit, et le bloc HTML avec lui
            fin_html = None
            html_en_citation = html_en_liste = False
        if fin_html is None:
            en_retrait = ligne.startswith(("    ", "\t")) and not vide
            if en_retrait and precedente_vide and not dans_liste:
                vider()
                sortie.append(ecriture.code(ligne))
                continue  # la ligne suivante, si elle est en retrait, est encore du code
            ouvrante = _CLOTURE.fullmatch(ligne if not dans_liste else ligne.lstrip())
            if ouvrante and not ("`" in ouvrante.group(1) and "`" in ouvrante.group(2)):
                vider()
                cloture = ouvrante.group(1)
                precedente_vide = False
                continue
            conteneur = _CONTENEUR.match(ligne)
            if paragraphe and conteneur and not _nouveau_bloc(ligne, paragraphe, dans_liste):
                conteneur = None  # « 2. » au milieu d'un paragraphe n'ouvre pas de liste
            fin_html = _fin_de_bloc_html(ligne, conteneur, bool(paragraphe))
            if fin_html is not None:
                vider()
                html_en_citation = bool(conteneur and _CITATION.match(ligne))
                html_en_liste = bool(conteneur and not html_en_citation)
                dans_liste = dans_liste or html_en_liste
        if fin_html is not None:
            sortie.append(_BALISE_FILTREE.sub("&lt;", ligne) if moteur.github else ligne)
            if (fin_html and fin_html in ligne.lower()) or (not fin_html and vide):
                fin_html = None
                html_en_citation = html_en_liste = False
            precedente_vide = vide
            continue
        definie = _DEFINITION.match(ligne) if not paragraphe else None
        if vide:
            en_tableau = False
            vider()
            sortie.append("")
        elif definie:
            sortie.append(ecriture.definition(definie))
        else:
            # un nouveau bloc : rien d'ouvert dans le precedent ne s'y ferme
            en_tete = moteur.github and paragraphe and "|" in paragraphe[-1] + ligne
            if en_tete and _TABLEAU.fullmatch(ligne):
                en_tete_du_tableau = paragraphe.pop()
                vider()
                cellules(en_tete_du_tableau)
                en_tableau = True
                continue
            if en_tableau and not _nouveau_bloc(ligne, [""], dans_liste):
                cellules(ligne)
                continue
            en_tableau = False
            if _nouveau_bloc(ligne, paragraphe, dans_liste):
                vider()
            if _ELEMENT_DE_LISTE.match(ligne):
                dans_liste = True
            elif not ligne[0].isspace() and precedente_vide:
                dans_liste = False
            paragraphe.append(ligne)
            vide_en_conteneur = conteneur and not ligne[conteneur.end() :].strip()
            if vide_en_conteneur or _TITRE.match(ligne) or _FILET.fullmatch(ligne):
                vider()
        precedente_vide = vide
    vider()
    return "\n".join(sortie)
