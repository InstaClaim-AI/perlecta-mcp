"""Parcours des actions d'un PDF, partage par les detecteurs qui les lisent.

Pure inspection du graphe d'objets avec pikepdf, a partir du catalogue. Rien
n'est execute, aucune adresse n'est resolue, aucun lien n'est suivi.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from perlecta.detection._liens import ADRESSE_MAX
from perlecta.detection._pdf import document_pdf
from perlecta.detection.base import Contexte

TYPES_ACTION = {
    "/JavaScript": "javascript",
    "/Launch": "lancement",
    "/URI": "uri",
    "/GoToR": "document_distant",
    "/GoToE": "document_embarque",
    "/SubmitForm": "envoi_formulaire",
    "/ImportData": "import_donnees",
    "/Rendition": "media",
    "/Movie": "media",
    "/Sound": "media",
}
_CLES_IGNOREES = {
    "/Parent",
    "/P",
    "/Prev",
    "/Last",
    "/Dest",
    "/Contents",
    "/Resources",
    "/Metadata",
}
DECLENCHEURS = {
    "/OpenAction": "ouverture_document",
    "/AA": "automatique",
    "/JavaScript": "ouverture_document",
    "/EmbeddedFiles": "fichier_joint",
    "/A": "clic",
    "/Next": "enchainement",
}
_OBJETS_MAX = 200_000


def _texte(valeur: Any, limite: int) -> str:
    """Rend une chaine ou un flux PDF en texte, tronque. Jamais d'exception."""
    import pikepdf

    try:
        if isinstance(valeur, pikepdf.Stream):
            octets: bytes = valeur.read_bytes()[:limite]
            return octets.decode("utf-8", errors="replace")
        if isinstance(valeur, pikepdf.String):
            return bytes(valeur)[:limite].decode("utf-8", errors="replace")
        if isinstance(valeur, bytes):
            return valeur[:limite].decode("utf-8", errors="replace")
        if isinstance(valeur, str):
            return valeur[:limite]
        return str(valeur)[:limite]
    except Exception:
        return ""


def _fichier(spec: Any, limite: int) -> str:
    """Nom de fichier d'une specification de fichier, chaine ou dictionnaire."""
    import pikepdf

    try:
        if isinstance(spec, pikepdf.Dictionary):
            for cle in ("/UF", "/F", "/DOS", "/Unix", "/Mac"):
                if cle in spec:
                    return _texte(spec[cle], limite)
            return ""
        return _texte(spec, limite)
    except Exception:
        return ""


def _objgen(obj: Any) -> tuple[int, int] | None:
    try:
        og = obj.objgen
    except Exception:
        return None
    return (int(og[0]), int(og[1])) if og and og[0] else None


@dataclass(frozen=True)
class ActionPdf:
    nature: str
    cible: str
    declencheur: str
    page: int | None

    @property
    def partie(self) -> str:
        return f"page {self.page}" if self.page else "catalogue"


def actions_pdf(contexte: Contexte) -> list[ActionPdf]:
    """Toutes les actions du document, sans doublon. Une adresse web est rendue entiere."""
    import pikepdf

    cle_cache = "pdf.actions"
    if cle_cache in contexte.cache:
        connues: list[ActionPdf] = contexte.cache[cle_cache]
        return connues
    document = document_pdf(contexte)
    limite = contexte.corpus.plafonds.extrait_caracteres_max
    pages: dict[tuple[int, int], int] = {}
    try:
        for numero, page_lue in enumerate(document.pages, start=1):
            og = _objgen(page_lue.obj)
            if og is not None:
                pages[og] = numero
    except Exception:
        contexte.tronque = True

    actions: dict[ActionPdf, None] = {}

    def signaler(nature: str, cible: str, declencheur: str, page: int | None) -> None:
        actions[ActionPdf(nature, cible, declencheur, page)] = None

    vus: set[tuple[int, int]] = set()
    pile: list[tuple[Any, str, int | None, int]] = [(document.Root, "catalogue", None, 0)]
    visites = 0
    while pile:
        obj, declencheur, page, profondeur = pile.pop()
        visites += 1
        if visites > _OBJETS_MAX or profondeur > 64:
            contexte.tronque = True
            break
        og = _objgen(obj)
        if og is not None:
            if og in vus:
                continue
            vus.add(og)
            page = pages.get(og, page)
        try:
            if isinstance(obj, pikepdf.Array):
                for element in list(obj)[:10_000]:
                    if isinstance(element, (pikepdf.Dictionary, pikepdf.Array, pikepdf.Stream)):
                        pile.append((element, declencheur, page, profondeur + 1))
                continue
            if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
                continue
            _inspecter(obj, declencheur, page, limite, signaler)
            for cle in sorted(obj.keys())[:10_000]:
                if cle in _CLES_IGNOREES:
                    continue
                valeur = obj[cle]
                if isinstance(valeur, (pikepdf.Dictionary, pikepdf.Array, pikepdf.Stream)):
                    suivant = DECLENCHEURS.get(cle, declencheur)
                    if cle == "/AA":
                        suivant = "automatique"
                    pile.append((valeur, suivant, page, profondeur + 1))
        except Exception:
            contexte.tronque = True
            continue
    contexte.cache[cle_cache] = list(actions)
    return list(actions)


def _inspecter(obj: Any, declencheur: str, page: int | None, limite: int, signaler: Any) -> None:
    genre = str(obj.get("/S", "")) if "/S" in obj else ""
    if genre in TYPES_ACTION:
        nature = TYPES_ACTION[genre]
        if genre == "/JavaScript":
            cible = _texte(obj.get("/JS", ""), limite)
        elif genre == "/URI":
            cible = _texte(obj.get("/URI", ""), ADRESSE_MAX + 1)
        elif genre in {"/Launch", "/GoToR", "/GoToE", "/SubmitForm", "/ImportData"}:
            cible = _fichier(obj.get("/F", ""), limite)
            if genre == "/Launch" and not cible and "/Win" in obj:
                cible = _fichier(obj["/Win"], limite)
        else:
            cible = ""
        signaler(nature, cible or genre, declencheur, page)
        return
    sous_type = str(obj.get("/Subtype", "")) if "/Subtype" in obj else ""
    if sous_type == "/FileAttachment":
        signaler("fichier_joint", _fichier(obj.get("/FS", ""), limite), "annotation", page)
    elif sous_type == "/RichMedia":
        signaler("media", "/RichMedia", "annotation", page)
    genre_objet = str(obj.get("/Type", "")) if "/Type" in obj else ""
    if genre_objet == "/Filespec" and "/EF" in obj:
        signaler("fichier_joint", _fichier(obj, limite), declencheur, page)
    elif "/JS" in obj and genre != "/JavaScript":
        signaler("javascript", _texte(obj["/JS"], limite), declencheur, page)
