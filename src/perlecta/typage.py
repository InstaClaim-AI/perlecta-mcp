"""Detection du type par signature, jamais par extension."""

from __future__ import annotations

import codecs
import re

SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
    (b"\xd0\xcf\x11\xe0", "application/x-ole-storage"),
    (b"{\\rtf", "application/rtf"),
    (b"%!PS", "application/postscript"),
)

# Un CSV n'a pas de signature : ce type est demande par l'appelant, jamais devine.
TYPE_CSV = "text/csv"
FORMATS = ("auto", "csv")

HTML = "text/html"
SVG = "image/svg+xml"
MARKDOWN = "text/markdown"
TYPES_BALISES = (HTML, SVG, MARKDOWN)

AGENDA = "text/calendar"
_AGENDA = re.compile(rb"\s*BEGIN:VCALENDAR\s", re.IGNORECASE)

_ENTETES_COURRIEL = (b"from:", b"received:", b"return-path:", b"message-id:", b"mime-version:")

_DOCTYPE = re.compile(rb"<!doctype\s+([a-z:]+)[^\[>]*(?:\[[^\]]*\]\s*)?>?", re.IGNORECASE)
_PAGE = re.compile(rb"<(?:html|head|body)[\s>/]", re.IGNORECASE)
_IMAGE_SVG = re.compile(rb"<(?:[a-z][\w-]*:)?svg[\s>/]", re.IGNORECASE)
_BALISE = re.compile(
    rb"<(?:!--|/?(?:a|article|aside|b|blockquote|br|center|details|div|em|font|footer|form|h[1-6]"
    rb"|header|hr|i|img|kbd|li|link|main|meta|nav|ol|p|picture|pre|script|section|small|span"
    rb"|strong|style|sub|summary|sup|svg|table|tbody|td|template|th|thead|title|tr|u|ul)[\s>/])",
    re.IGNORECASE,
)
# Markdown n'a pas de signature : un titre suivi d'une ligne vide, un bloc de
# code, un lien ou une image. Les repetitions sont bornees.
_STRUCTURE_MARKDOWN = re.compile(
    rb"^\#{1,6}[ \t]+[^\s\#][^\r\n]*(?:\r?\n[ \t]*(?:\r?\n|\Z)|\Z)"
    rb"|^[ ]{0,3}(?:```|~~~)"
    rb"|\[[^\[\]\r\n]{0,200}\]\([^()\s]{1,500}[^()\r\n]{0,200}\)"
    rb"|^[ ]{0,3}\[[^\[\]\r\n]{1,200}\]:[ \t]+\S",
    re.MULTILINE,
)


def _apres_preambule(octets: bytes) -> bytes:
    """Le debut du balisage, une fois passes blancs, commentaires et instructions XML."""
    position = 0
    while True:
        while position < len(octets) and octets[position] in b" \t\r\n\f":
            position += 1
        for ouvrant, fermant in ((b"<!--", b"-->"), (b"<?", b"?>")):
            if octets.startswith(ouvrant, position):
                fin = octets.find(fermant, position + len(ouvrant))
                if fin < 0:
                    return b""
                position = fin + len(fermant)
                break
        else:
            return octets[position : position + 65536]


def _balisage(octets: bytes) -> str | None:
    """HTML, SVG ou Markdown, None pour un texte sans balisage."""
    debut = _apres_preambule(octets)
    doctype = _DOCTYPE.match(debut)
    if doctype:
        nom = doctype.group(1).lower()
        if nom == b"html":
            return HTML
        if nom.rpartition(b":")[2] == b"svg":
            return SVG
        debut = _apres_preambule(debut[doctype.end() :])
    if _PAGE.match(debut):
        return HTML
    if _IMAGE_SVG.match(debut):
        return SVG
    if _STRUCTURE_MARKDOWN.search(octets):
        return MARKDOWN
    # un fragment HTML seul se lit comme du HTML, une balise dans un texte
    # comme le HTML que Markdown laisse passer
    if _BALISE.match(debut):
        return HTML
    return MARKDOWN if _BALISE.search(octets) else None


def _est_utf8(debut: bytes) -> bool:
    try:
        # sans fin : le dernier caractere peut etre coupe par la limite de lecture
        codecs.getincrementaldecoder("utf-8")().decode(debut)
    except UnicodeDecodeError:
        return False
    return True


def est_agenda(octets: bytes) -> bool:
    return _AGENDA.match(octets) is not None


def detecter(octets: bytes) -> str:
    debut = octets[:1024]
    for signature, type_mime in SIGNATURES:
        if debut.startswith(signature):
            return type_mime
    # un PDF peut porter quelques octets de preambule avant %PDF-
    if b"%PDF-" in debut[:512]:
        return "application/pdf"
    minuscules = debut.lower()
    if any(minuscules.startswith(e) for e in _ENTETES_COURRIEL):
        return "message/rfc822"
    if octets.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        texte = octets.decode("utf-16", errors="replace").encode("utf-8", "replace")
        if est_agenda(texte):
            return AGENDA
        balisage = _balisage(texte)
        return balisage or "application/octet-stream"
    texte = octets.removeprefix(codecs.BOM_UTF8)
    if est_agenda(texte):
        return AGENDA
    if b"\x00" not in debut:
        balisage = _balisage(texte)
        # une page peut etre en cp1252 ; un binaire qui contient « <p> » n'est pas du Markdown
        if balisage in {HTML, SVG} or (balisage is not None and _est_utf8(debut)):
            return balisage
    return "text/plain" if _est_utf8(debut) else "application/octet-stream"


def type_demande(octets: bytes, format_demande: str) -> str | None:
    """Le type a imposer pour un format demande, ou None pour laisser la signature decider.

    Un fichier dont la signature dit autre chose qu'un texte est refuse : lire un
    PDF comme un CSV rendrait un rapport sans anomalie qui n'a rien regarde.
    """
    if format_demande == "auto":
        return None
    if format_demande != "csv":
        raise ValueError(f"unknown format, expected one of: {', '.join(FORMATS)}")
    detecte = detecter(octets)
    utf16 = octets.startswith((b"\xff\xfe", b"\xfe\xff"))
    # une cellule peut porter une balise ou un lien : le lot est alors detecte comme
    # du balisage, et reste un texte. Sans marque UTF-16, un octet nul trahit un binaire
    texte = detecte in {"text/plain", *TYPES_BALISES} or (
        detecte == "application/octet-stream" and (utf16 or b"\x00" not in octets[:1024])
    )
    if not texte:
        raise ValueError("this file cannot be read as CSV: its content is another format")
    return TYPE_CSV
