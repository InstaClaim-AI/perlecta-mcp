"""EML_DIVERGENCE_PARTIES : un fait change dans la seule version texte d'un courriel."""

from __future__ import annotations

from email.message import EmailMessage

import pytest

from perlecta import Gravite, Synthese, analyser
from tests.fixtures.generer import DIVERGENCES

CODE = "EML_DIVERGENCE_PARTIES"


def _natures(brut: str, html: str, objet: str = "Objet") -> list[str]:
    message = EmailMessage()
    message["From"] = "a@garage.exemple"
    message["Subject"] = objet
    message.set_content(brut)
    message.add_alternative(f"<html><body>{html}</body></html>", subtype="html")
    rapport = analyser(bytes(message))
    assert {a.code for a in rapport.anomalies} <= {CODE}
    return [a.mesure["nature"] for a in rapport.anomalies]


@pytest.mark.parametrize("nature", DIVERGENCES)
def test_revele_l_ecart(dossier_pieces, nature: str) -> None:
    rapport = analyser(dossier_pieces / f"ecart_{nature}.eml")
    assert [a.code for a in rapport.anomalies] == [CODE]
    assert rapport.anomalies[0].mesure == {"nature": nature, "ecarts": 1}
    assert rapport.anomalies[0].gravite is Gravite.MINEURE
    assert rapport.anomalies[0].extrait
    assert rapport.synthese is Synthese.MINEURES


@pytest.mark.parametrize("nature", DIVERGENCES)
def test_rien_sur_la_piece_voisine(dossier_pieces, nature: str) -> None:
    assert analyser(dossier_pieces / f"ecart_{nature}_voisin.eml").anomalies == ()


@pytest.mark.parametrize(
    ("brut", "html", "attendu"),
    [
        ("Pay $1,250.00 now", "<p>Pay $1.250 now</p>", []),
        ("Pay $1,250.00 now", "<p>Pay €1,250.00 now</p>", ["montant"]),
        ("See you at 2:30 PM", "<p>See you at 14:30</p>", []),
        ("See you at 9 pm", "<p>See you at 9 am</p>", ["heure"]),
        ("On December 24th, 2026", "<p>On Thu, 24 Dec 2026</p>", []),
        ("On December 24", "<p>On December 26, 2026</p>", ["date"]),
        # « mon devis » ne dit pas « monday »
        ("Venez lundi", "<p>Venez avec mon devis mardi</p>", ["jour"]),
        ("Vol 12:30-14:30", "<p>Vol <b>12:30</b>-<b>14:30</b></p>", []),
        # un fait que l'objet, une image ou un lien montre deja
        ("Soldes : 50 €", "<img src='s.png' alt='Soldes : 50 €'>", []),
        # mots coupes par la mise en forme
        ("Total 1180 EUR mardi", "<p>Total 11<b>80</b> EUR <i>mar</i>di</p>", []),
        # les faits d'une mention propre au texte brut restent compares
        ("Voir ce message en ligne avant jeudi", "<p>Bonjour</p>", ["jour"]),
    ],
)
def test_formes_equivalentes(brut: str, html: str, attendu: list[str]) -> None:
    assert _natures(brut, html) == attendu


REPONSE = (
    "Merci, c'est noté pour mardi.\n\nLe lun. 21 déc. 2026 à 09:12, Garage du Pont "
    "<atelier@garage.exemple> a\nécrit :\n\n> Bonjour,\n> la voiture sera prête mardi à 17h, "
    "vous pourrez passer la prendre à l'atelier\n> avec vos papiers.\n",
    "<div>Merci, c'est noté pour mardi.</div><br><div class='gmail_quote'><div>Le lun. 21 déc. "
    "2026 à 09:12, Garage du Pont &lt;<a href='mailto:atelier@garage.exemple'>"
    "atelier@garage.exemple</a>&gt; a écrit :<br></div><blockquote>Bonjour,<br>la voiture sera "
    "prête mardi à 17h, vous pourrez passer la prendre à l'atelier avec vos papiers.<br>"
    "</blockquote></div>",
)
LETTRE = (
    "View this email in your browser: https://garage.exemple/v/1\n\n[image: Garage du Pont]\n\n"
    "WINTER CHECK-UP\n***************\n\nBook before Friday, January 15 and save $20.00 on tyres.\n"
    "Our mechanics check brakes, battery, lights, wipers and coolant while you enjoy a free coffee "
    "in\nour waiting room.\n"
    "\nBook now ( https://garage.exemple/book?utm=mail )\n\n--\nGarage du Pont, 14 rue des "
    "Ateliers\nYou can unsubscribe from this list at any time: https://garage.exemple/u\n",
    "<table><tr><td><img src='https://cdn.exemple/l.png' alt='Garage du Pont'></td></tr>"
    "<tr><td><h1>Winter check-up</h1></td></tr><tr><td>Book before <b>Friday, January 15</b> and "
    "save <b>$20.00</b> on tyres. Our mechanics check brakes, battery, lights, wipers and coolant "
    "while you enjoy a free coffee in our waiting room.</td></tr><tr><td><a href='https://clic.envoi.exemple/x?u="
    "https%3A%2F%2Fgarage.exemple%2Fbook'>Book now</a></td></tr><tr><td>Garage du Pont, 14 rue "
    "des Ateliers</td></tr></table>",
)
FACTURE = (
    "Facture F-2026-118\n\nPare-chocs avant    1    420,00 EUR\nMain d'oeuvre       4 h  260,00 "
    "EUR\nTotal                    680,00 EUR\n\nA regler avant le 15/01/2027.\n",
    "<h2>Facture F-2026-118</h2><table><tr><td>Pare-chocs avant</td><td>1</td><td>420,00&nbsp;€"
    "</td></tr><tr><td>Main d'œuvre</td><td>4&nbsp;h</td><td>260,00&nbsp;€</td></tr><tr><th>Total"
    "</th><td></td><td>680,00&nbsp;€</td></tr></table><p>À régler avant le 15 janvier 2027.</p>",
)


@pytest.mark.parametrize(("brut", "html"), [REPONSE, LETTRE, FACTURE])
def test_courriels_ordinaires(brut: str, html: str) -> None:
    assert _natures(brut, html) == []


def test_hors_alternative_les_parties_sont_toutes_montrees() -> None:
    """Un pied de liste ou un fichier joint n'est pas une version cachee."""
    message = EmailMessage()
    message["From"] = "a@garage.exemple"
    message.set_content("Rendez-vous mardi.")
    message.add_alternative("<p>Rendez-vous mardi.</p>", subtype="html")
    message.add_attachment("Horaires : jeudi 9h, vendredi 10h, 50 EUR", filename="horaires.txt")
    assert analyser(bytes(message)).anomalies == ()


def test_l_alternative_est_trouvee_dans_une_enveloppe() -> None:
    message = EmailMessage()
    message["From"] = "a@garage.exemple"
    message.set_content("Rendez-vous jeudi.")
    message.add_alternative("<p>Rendez-vous mardi.</p>", subtype="html")
    message.add_attachment(b"x", maintype="application", subtype="pdf", filename="devis.pdf")
    assert [a.mesure["nature"] for a in analyser(bytes(message)).anomalies] == ["jour"]


def test_la_divergence_massive_reste_majeure_et_seule(dossier_pieces) -> None:
    rapport = analyser(dossier_pieces / "courriel_divergent.eml")
    assert [a.code for a in rapport.anomalies] == ["EML_CONTENU_MASQUE"]
