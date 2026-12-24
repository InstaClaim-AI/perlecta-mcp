"""PDF_TOUNICODE_CONTRADICTOIRE : une police fait lire un autre caractere que celui qu'elle dessine.

Le lecteur PDF dessine un glyphe d'apres l'encodage de la police ; un
extracteur de texte, donc un agent, lit la table ToUnicode. Quand celle-ci rend
« 9 » pour le glyphe « 1 », « 120 euros » affiche est lu « 920 euros ». Elle peut
aussi rendre une phrase entiere pour un seul glyphe.

Seuls comptent les codes que la page montre, et que nul autre detecteur n'a
signales comme caches. Une police dont les dessins eux-memes sont truques
echappe ici : seul le rendu la revele (PDF_DIVERGENCE_RENDU).
"""

from __future__ import annotations

from perlecta.contrat import Anomalie, Emplacement
from perlecta.detection._pdf import (
    Segment,
    _arrondir,
    analyse_pdf,
    attribuer,
    regrouper,
    texte_du_groupe,
    union,
)
from perlecta.detection._tounicode import CARACTERE, PHRASE
from perlecta.detection.base import Contexte, inscrire

CODE = "PDF_TOUNICODE_CONTRADICTOIRE"
ECARTS = frozenset({CARACTERE, PHRASE})


class ToUnicodeContradictoire:
    nom: str = CODE
    types: tuple[str, ...] = ("application/pdf",)

    def analyser(self, contexte: Contexte) -> list[Anomalie]:
        """Une anomalie par page, police et genre d'ecart."""
        corpus = contexte.corpus
        analyse = analyse_pdf(contexte)
        trouves: dict[tuple[int, str, str], list[Segment]] = {}
        for segment in analyse.segments:
            if not segment.contredits or segment.invisible_par_rendu:
                continue
            if attribuer(analyse, segment, corpus) is not None:
                continue
            for ecart in {e for _, e in segment.contredits}:
                trouves.setdefault((segment.page, segment.police, ecart), []).append(segment)

        anomalies: list[Anomalie] = []
        for (page, _, ecart), segments in sorted(trouves.items(), key=lambda t: t[0]):
            if len(anomalies) >= corpus.plafonds.anomalies_max:
                contexte.tronque = True
                break
            codes = [c for s in segments for c, e in s.contredits if e == ecart]
            lignes = [texte_du_groupe(g).strip() for g in regrouper(segments)]
            anomalies.append(
                Anomalie(
                    code=CODE,
                    gravite=corpus.gravite(CODE),
                    emplacement=Emplacement(
                        page=page,
                        rectangle=_arrondir(union(s.rect for s in segments)),
                        position_flux=segments[0].position_flux,
                    ),
                    extrait=contexte.extrait("\n".join(lignes)),
                    mesure={
                        "ecart": ecart,
                        "codes": len(set(codes)),
                        "glyphes": len(codes),
                        "encodage": segments[0].encodage,
                    },
                    explication=corpus.explication(CODE),
                )
            )
        return anomalies


inscrire(ToUnicodeContradictoire())
