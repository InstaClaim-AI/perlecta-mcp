"""Detection du type par signature, jamais par extension."""

from __future__ import annotations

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

_ENTETES_COURRIEL = (b"from:", b"received:", b"return-path:", b"message-id:", b"mime-version:")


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
    try:
        debut.decode("utf-8")
    except UnicodeDecodeError:
        return "application/octet-stream"
    return "text/plain"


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
    # sans marque UTF-16, un octet nul trahit un binaire
    texte = detecte == "text/plain" or (
        detecte == "application/octet-stream" and (utf16 or b"\x00" not in octets[:1024])
    )
    if not texte:
        raise ValueError("this file cannot be read as CSV: its content is another format")
    return TYPE_CSV
