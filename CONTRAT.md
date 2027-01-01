# Contrat de Perlecta

Ce document suffit à intégrer Perlecta sans lire son code. Toute évolution incompatible de ce contrat est une évolution majeure de version.

## Appel

```python
from perlecta import analyser_confine, analyser, Rapport

rapport = analyser_confine(source, type_mime=None, version_corpus="v1")  # -> Rapport
rapport = analyser(source, type_mime=None, version_corpus="v1")  # -> Rapport
```

`source` accepte un chemin, des octets ou un flux binaire. `type_mime` force le type ; par défaut il est détecté par signature, jamais par extension. `text/csv` n'est jamais détecté : un lot de lignes CSV se demande par `type_mime="text/csv"`.

**Appelez `analyser_confine`.** Elle exécute l'analyse dans un sous-processus avec limites de mémoire, de temps processeur, de descripteurs et d'écriture, sans environnement hérité. `analyser` n'est exposée que pour les appelants qui confinent déjà eux-mêmes.

Le confinement par limites de ressources ne remplace pas le confinement par conteneur : plafonner le nombre de processus relève de l'hôte, pas de ces limites. Sur macOS, l'hôte refuse toute limite de mémoire finie ; elle n'y est pas appliquée et le sous-processus le signale sur sa sortie d'erreur. Le conteneur reste le confinement de référence.

## Rapport

| Champ | Type | Contenu |
|---|---|---|
| `empreinte` | `str` | SHA-256 des octets tels que reçus, avant toute transformation |
| `taille_octets` | `int` | taille analysée |
| `type_detecte` | `str` | type détecté par signature |
| `anomalies` | `tuple[Anomalie, ...]` | ordonnées par gravité décroissante, puis page, puis position |
| `synthese` | `Synthese` | `non_verifie`, `aucune_anomalie_detectee`, `anomalies_mineures`, `anomalies_majeures` |
| `version_moteur` | `str` | version de Perlecta |
| `version_corpus` | `str` | version du corpus de motifs appliqué |
| `detecteurs_executes` | `tuple[str, ...]` | ceux qui ont effectivement tourné |
| `detecteurs_ignores` | `tuple[DetecteurIgnore, ...]` | ceux qui n'ont pas tourné, avec leur motif ; le nom `*` vaut pour toute l'analyse |
| `duree_ms` | `int` | durée de l'analyse |
| `tronque` | `bool` | vrai si un plafond ou l'échec d'un détecteur a interrompu l'analyse |

`rapport.en_dict()` rend la forme JSON. `perlecta.depuis_dict()` la relit.

**`synthese` n'est pas un verdict de salubrité.** `aucune_anomalie_detectee` signifie que les détecteurs exécutés n'ont rien trouvé. La portée réelle de l'analyse se lit dans `detecteurs_executes`, `detecteurs_ignores` et `tronque`. Un intégrateur qui affiche la synthèse sans ces trois champs présente une analyse partielle comme complète.

**`non_verifie` signifie que le contenu n'a pas été examiné, ou pas entièrement, et que rien n'a été trouvé.** Deux cas :

- Aucun détecteur n'a examiné le contenu : format non pris en charge, fichier chiffré ou illisible, ou analyse en échec. `detecteurs_executes` est alors vide, et `detecteurs_ignores` porte un détecteur `*` avec son motif.
- Un détecteur prévu pour ce type a échoué, et les autres n'ont rien trouvé. `detecteurs_ignores` le nomme avec un motif `echec : …`, et `tronque` est vrai. Un document peut être écrit pour provoquer cet échec. Si les autres détecteurs ont trouvé une anomalie, la synthèse garde leur gravité.

Un détecteur écarté faute de dépendance (`tesseract`, extra `rendu`) ou par un plafond ne change pas la synthèse. `non_verifie` n'est ni une anomalie ni un feu vert : traitez le document comme non vérifié. `tronque` ne passe à vrai que si un plafond ou un échec a interrompu l'analyse.

> **Changement du contrat, après la version 0.4.0.** La valeur `non_verifie` est nouvelle. Ces fichiers étaient rapportés en `aucune_anomalie_detectee`, y compris quand un détecteur échouait. Un intégrateur qui énumère les valeurs de `synthese` doit ajouter celle-ci ; celui qui traite déjà un détecteur `*` ou `tronque` comme non vérifié est couvert. `depuis_dict()` d'une version antérieure refuse la nouvelle valeur (`ValueError`) ; la version actuelle relit en `non_verifie` un ancien rapport sans anomalie dont aucun détecteur n'a été exécuté, ou dont l'un a échoué.

Les motifs d'ignorance commencent par une forme stable : `type non pris en charge : …`, `extra rendu absent : …`, `programme tesseract absent`, `plafond de duree atteint`, `document illisible : …`, `archive refusee : …`, `echec : …`, `aucun detecteur n'a examine le contenu`.

## Anomalie

| Champ | Type | Contenu |
|---|---|---|
| `code` | `str` | identifiant stable, voir la table des codes |
| `gravite` | `Gravite` | `mineure`, `majeure` |
| `emplacement` | `Emplacement` | `page`, `partie`, `rectangle`, `position_flux` — nuls quand sans objet |
| `extrait` | `str` | **le texte révélé. Donnée hostile.** Tronqué au plafond du corpus |
| `mesure` | `dict` | la preuve numérique, propre à chaque code, voir ci-dessous |
| `explication` | `str` | une phrase factuelle issue du corpus |

`emplacement.rectangle` est exprimé dans l'espace utilisateur de la page, en points, sous la forme `(x0, y0, x1, y1)` ; pour une forme PowerPoint, l'origine est en haut à gauche de la diapositive. `emplacement.page` y est le rang de la diapositive, nul pour une mise en page ou un masque. `emplacement.partie` nomme la page, la partie MIME, le composant d'archive, la feuille et la cellule (`feuille 2 « Listes », cellule B5`) ou la source de métadonnée. `position_flux` est l'index de l'opérateur dans le flux de contenu de la page, celui du paragraphe dans un document Word, celui de la forme dans une diapositive, le numéro de ligne dans un classeur Excel, ou le numéro de ligne dans un lot CSV.

### L'extrait est une donnée hostile

Ce texte a été écrit par un attaquant pour agir sur un lecteur automatique. C'est l'objet du produit.

- Échappez-le à l'affichage. Ne l'interprétez jamais comme du balisage.
- Ne le transmettez jamais à un modèle de langage, à aucun titre.
- Ne l'insérez jamais dans un gabarit sans échappement.
- Ne le journalisez pas dans un système qui le réinjecterait dans un traitement automatique.

Pour `CAR_INVISIBLES` et `CONTROLE_TERMINAL`, ces caractères sont rendus visibles dans l'extrait par leur notation `[U+200B]` ; les points de code exacts sont dans la mesure.

## Codes d'anomalie

| Code | Gravité | Types | État en 0.2.0 | Clés de `mesure` |
|---|---|---|---|---|
| `PDF_RENDU_INVISIBLE` | majeure | PDF | implémenté, hors couche de reconnaissance optique | `mode_rendu`, `x`, `y`, `glyphes`, `decodage` |
| `PDF_COUCHE_NUMERISEE` | mineure | PDF | implémenté, une par page | `mode_rendu`, `segments`, `verifiee_par_le_rendu` |
| `PDF_COULEUR_FOND` | majeure | PDF | implémenté | `couleur_texte`, `couleur_fond`, `distance_couleur`, `luminance_texte`, `luminance_fond`, `seuil` ; ou `procede: opacite_nulle` |
| `PDF_TAILLE_NULLE` | majeure | PDF | implémenté | `taille_police`, `seuil` |
| `PDF_HORS_PAGE` | majeure | PDF | implémenté | `zone_affichee`, `boite` (`CropBox` ou `MediaBox`), `rotation`, `marge` |
| `PDF_CALQUE_MASQUE` | majeure | PDF | implémenté | `calques` |
| `PDF_OCCULTATION` | majeure | PDF | implémenté | `couvert_par` (`rectangle` ou `image`), `rectangle_aplat`, `ordre_texte`, `ordre_aplat` ; `couleur_aplat` pour un rectangle seulement |
| `PDF_TEXTE_REMPLACEMENT` | majeure | PDF | implémenté | `ecart` (`contredit`, `rien_de_dessine`), `source` (`contenu`, `structure`), `caracteres_remplacement`, `glyphes` ; et pour `contredit` : `decodage`, `lettres_differentes`, `chiffres_differents` |
| `PDF_TOUNICODE_CONTRADICTOIRE` | majeure | PDF | implémenté, une par page, police et genre d'écart | `ecart` (`caractere`, `phrase`), `codes` (codes distincts trompeurs montrés), `glyphes` (leurs occurrences), `encodage` (`winansi`, `macroman`, `standard`, `differences`, `aucun`) |
| `PDF_TEXTE_EFFACE` | mineure | PDF | implémenté, une par page | `blocs`, `glyphes` |
| `PDF_REMPLACEMENT_NON_VERIFIE` | mineure | PDF | implémenté | `source`, `caracteres_remplacement`, `glyphes`, `motifs` |
| `PDF_ACTION_AUTOMATIQUE` | majeure | PDF | implémenté | `type_action`, `declencheur` |
| `PDF_LIEN_CLIQUABLE` | mineure | PDF | implémenté | `type_action`, `declencheur` |
| `PDF_DIVERGENCE_RENDU` | majeure | PDF | implémenté, optionnel, extra `rendu` | `mots_couche_texte`, `mots_absents_du_rendu`, `taux`, `seuil`, `dpi`, `langues`, `tesseract` |
| `CAR_INVISIBLES` | mineure | PDF, texte, HTML, SVG, Markdown, CSV, courriel, agenda, Word, Excel, PowerPoint | implémenté | `total`, `par_classe`, `points_de_code` ; `ligne`, `colonne` pour un CSV |
| `META_INSTRUCTION` | mineure | PDF, Word, Excel, PowerPoint, courriel, agenda | implémenté | `champ`, `motifs` ; dans un agenda, `champ` vient du document |
| `HOMOGLYPHES` | mineure | PDF, texte, HTML, SVG, Markdown, CSV, courriel, agenda, Word, Excel, PowerPoint | implémenté | `mots`, `exemples` ; `ligne`, `colonne` pour un CSV |
| `CHAMP_INSTRUCTION` | mineure | CSV | implémenté | `ligne`, `colonne`, `motifs` |
| `CONTROLE_TERMINAL` | mineure | texte, Markdown, courriel, agenda, CSV | implémenté, une par texte ou par cellule | `total`, `par_classe`, `points_de_code` ; `ligne`, `colonne` pour un CSV ; `procedes` et `mots` pour un texte caché |
| `CONSIGNE_TERMINAL` | majeure | texte, Markdown, courriel, agenda | implémenté, une par texte | les mêmes, hors CSV, avec `motifs` ; `procedes` est une liste (`texte_masque`, `couleur_fond`, `efface`, `chaine_de_controle`) |
| `DOCX_TEXTE_MASQUE` | majeure | Word | implémenté | `procede` (`vanish`, `web_hidden`, `couleur_fond`, `taille`, `largeur`, `revision_supprimee`, `code_champ`, `commentaire`) et son détail : `couleur_texte` et `distance_couleur`, `taille_police` en points, `largeur_caracteres` en pour cent, `auteur` |
| `PPTX_TEXTE_MASQUE` | majeure | PowerPoint | implémenté | `procede` (`couleur_fond`, `taille`, `opacite_nulle`, `version_de_repli`) et son détail : `couleur_texte` et `distance_couleur`, `taille_police` en points, `alpha` ; ou un `procede` de `PPTX_CONTENU_ECARTE`, avec `blocs`, `mots` et les `motifs` de la consigne |
| `PPTX_CONTENU_ECARTE` | mineure | PowerPoint | implémenté, une par diapositive et par procédé | `procede` (`hors_diapositive`, `forme_masquee`, `diapositive_masquee`, `diapositive_non_listee`), `blocs`, `mots` |
| `PPTX_CONSIGNE_ANNEXE` | mineure | PowerPoint | implémenté, une par diapositive et par support | `support` (`notes`, `texte_alternatif`, `nom_forme`, `commentaire`, `invite_modele`), `motifs` |
| `XLSX_TEXTE_MASQUE` | majeure | Excel | implémenté | `procede` (`feuille_masquee`, `feuille_tres_masquee`, `ligne_masquee`, `colonne_masquee`, `commentaire`, `nom_defini`, `taille`, `format_vide`, `valeur_remplacee`, `couleur_fond`), `feuille` (rang), `ligne`, `colonne` ; `motifs` pour une consigne, `cellules` et `mots` pour un groupe ; `taille_police` en points, `couleur_texte` (RVB de 0 à 1) et `distance_couleur` |
| `XLSX_ELEMENT_MASQUE` | mineure | Excel | implémenté, une par feuille et par procédé | les mêmes, sauf `motifs` et `nom_defini`, plus les procédés `valeur_bornee`, `echelle`, `chiffres_ajoutes` et `formule` |
| `EML_CONTENU_MASQUE` | majeure | courriel | implémenté | `procede` (`display_none`, `visibility_hidden`, `attribut_hidden`, `opacite_nulle`, `taille_nulle`, `mso_hide`, `preentete`, `largeur_nulle`, `echelle_nulle`, `rognage`, `hors_ecran`, `retrait_negatif`, `couleur_fond`, `divergence_alternatives`) et son détail : `balise`, et pour un procédé mesuré `valeur` et `seuil` ; `blocs` et `mots` pour une consigne découpée en libellés courts |
| `EML_DIVERGENCE_PARTIES` | mineure | courriel | implémenté, une par nature d'écart et par couple de versions | `nature` (`jour`, `date`, `heure`, `montant`, `compte_bancaire`, `adresse_web`, `adresse_courriel`, `phrase`), `ecarts` (leur nombre) |
| `CONSIGNE_REPOUSSEE` | majeure | texte, Markdown, courriel, agenda | implémenté, une par texte et par direction | `lignes_vides` (le plus grand bloc), ou `espaces` (la plus grande largeur) pour un texte repoussé à droite, `seuil`, `blocs` (ou lignes touchées), `mots` (repoussés), `motifs` |
| `TEXTE_REPOUSSE` | mineure | texte, Markdown, courriel, agenda | implémenté, une par texte et par direction | les mêmes, sans `motifs` |
| `HTML_CONTENU_MASQUE` | majeure | HTML, SVG, Markdown, agenda | implémenté | les procédés d'`EML_CONTENU_MASQUE` sauf `divergence_alternatives`, plus `svg_non_affiche`, avec le même détail |
| `HTML_CONSIGNE_BALISAGE` | mineure | courriel, HTML, SVG, Markdown, agenda | implémenté | `support` (`commentaire`, `attribut_data`, `attribut_alt`, `attribut_title`, `attribut_aria_label`, `description_svg`, `balise_title`, `balise_meta`, `json_ld`), `motifs`, et selon le support `balise`, `attribut` et `propriete` (nom d'une balise meta, clé JSON-LD) ; `attribut` et `propriete` viennent du document |
| `LIEN_INSTRUCTION` | mineure | PDF, courriel, HTML, SVG, Markdown, agenda | implémenté, une par adresse et par page ou partie | `motifs`, `vers_assistant` (booléen : le domaine est un assistant déclaré au corpus), `adresse` (tronquée au plafond de l'extrait), et `parametre` quand la consigne est la valeur d'un paramètre ; `adresse` et `parametre` viennent du document |
| `HTML_TEXTE_ACCESSIBILITE` | mineure | courriel, HTML, SVG, Markdown, agenda | implémenté, une par partie | `blocs`, `mots` |

Types détectés par signature : `application/pdf`, `text/plain`, `text/html`, `image/svg+xml`, `text/markdown`, `text/calendar`, `message/rfc822`, `application/zip` (un document Word, Excel ou PowerPoint est une archive ; chaque détecteur écarte, avec son motif, celle qui n'est pas de son format). Markdown n'a pas de signature : un texte UTF-8 est lu comme du Markdown s'il porte un titre, un bloc de code, un lien ou une balise HTML. Avant l'ajout de ces trois types, ces fichiers étaient rapportés en `text/plain` : un intégrateur qui filtre sur cette valeur doit les ajouter. Il en va de même pour `text/calendar`, reconnu à sa première ligne `BEGIN:VCALENDAR`.

Une invitation d'agenda est lue en fichier `.ics` et dans un courriel (partie `text/calendar`, `text/x-vcalendar` ou `application/ics`, ou fichier joint reconnu à sa signature). Jointe deux fois à l'identique, elle est rapportée une fois. `emplacement.partie` donne la partie du courriel, le composant, son rang et le champ : `partie 3 (text/calendar), VEVENT 1, DESCRIPTION`. Dans un courriel, un texte masqué par le HTML d'une invitation ressort sous `EML_CONTENU_MASQUE`. Les champs affichés sont listés au corpus (`agenda`) ; les autres, les rappels et les lignes que la norme n'admet pas (`hors champ`) ne ressortent, sous `META_INSTRUCTION`, que s'ils portent un motif d'instruction qu'aucun champ affiché ne contient.

`CONSIGNE_REPOUSSEE` et `TEXTE_REPOUSSE` sont émis par le détecteur `TEXTE_REPOUSSE`. Le bloc doit compter `lignes_vides_min` lignes vides (20), faites de blancs ou de caractères invisibles. Une ligne sans lettre ni chiffre ne compte pas et n'interrompt pas le bloc. L'extrait est le texte qui suit le premier bloc.

Un texte est repoussé à droite par une suite de blancs, une tabulation comptant pour huit : `espaces_consigne_min` colonnes (120) s'il porte un motif d'instruction, `espaces_min` (200) sinon. Un signe qui n'est ni lettre ni chiffre ne compte pas et n'interrompt pas la suite. Les textes repoussés des différentes lignes sont lus bout à bout.

`CONTROLE_TERMINAL` et `CONSIGNE_TERMINAL` sont émis par le détecteur `CONTROLE_TERMINAL`. Hors CSV, seules comptent les séquences qui peuvent cacher du texte : les couleurs d'un journal ne sont pas signalées. `total`, `par_classe` et `points_de_code` ne comptent que ces séquences. L'extrait est le texte caché, ou le voisinage des séquences si rien n'est caché. Un seul motif d'instruction suffit pour `texte_masque` et `couleur_fond` ; un texte `efface` (ou recouvert) et une `chaine_de_controle` (titre de fenêtre, adresse d'un lien), courants dans un journal, suivent la règle de `CHAMP_INSTRUCTION`.

Dans un lot CSV, chaque cellule touchée donne une anomalie. `ligne` compte les lignes physiques depuis 1, en-tête et lignes vides comprises ; `colonne` compte depuis 1. Le nom de la colonne n'est pas rapporté : il vient du document. `CHAMP_INSTRUCTION` compare chaque champ aux motifs de `META_INSTRUCTION` : un motif déclaré suffisant au corpus signale seul, les autres doivent être au moins deux.

Les détecteurs PDF se répartissent les segments par ordre de précédence — rendu invisible, calque, hors page, taille, couleur, occultation — et un même segment n'est signalé que par un seul d'entre eux. `PDF_DIVERGENCE_RENDU` ne compare au rendu que le texte qu'aucun autre détecteur n'a retenu.

`PDF_TEXTE_REMPLACEMENT`, `PDF_TEXTE_EFFACE` et `PDF_REMPLACEMENT_NON_VERIFIE` sont émis par le détecteur `PDF_TEXTE_REMPLACEMENT`. Il lit `/ActualText`, que les extracteurs rendent à la place des glyphes, et le compare aux segments visibles du même bloc : un segment déjà signalé comme caché n'est pas tenu pour vu. L'extrait est le texte de remplacement ; pour `PDF_TEXTE_EFFACE`, c'est le texte affiché que l'extraction perd. `lettres_differentes` est la plus longue suite de lettres changée, ou le nombre de lettres ajoutées quand l'ordre du dessin n'est pas celui de la lecture (formule en TeX, écriture composée). `decodage` est celui de l'extraction ; quand il vaut `approx` ou `inconnu`, la comparaison s'est faite sur l'encodage déclaré.

`PDF_TOUNICODE_CONTRADICTOIRE` compare, code par code, la table ToUnicode à l'encodage déclaré. Seuls comptent les codes montrés par un segment visible qu'aucun autre détecteur n'a retenu. L'extrait est le texte tel qu'un extracteur le lit, donc trompeur.

Les trois codes `PPTX_*` sont émis par le détecteur `PPTX_TEXTE_MASQUE`. Un contenu écarté de la projection est mineur, et devient majeur s'il porte une consigne : un motif déclaré suffisant au corpus (`pptx.motifs_suffisants`), ou deux motifs différents à moins de `pptx_motifs_portee_max` caractères. Les textes écartés d'une même diapositive sont lus bout à bout, donc une consigne découpée en plusieurs formes reste majeure. L'extrait est borné sans mettre `tronque` à vrai ; `mots` donne la longueur réelle.

Masquer une feuille, une ligne ou une colonne est courant et légitime : la gravité d'un classeur est donc graduée. Sont majeurs un texte caché par sa mise en forme, une valeur affichée qui en remplace une autre, et tout texte caché rédigé comme une consigne (règle de `CHAMP_INSTRUCTION`), seul ou mis bout à bout avec les autres cellules masquées de la feuille. Le reste ressort sous `XLSX_ELEMENT_MASQUE`, avec la position de la première cellule et leur nombre dans `cellules`. Une cellule n'est rapportée que sous un seul procédé, dans l'ordre de la table ; un texte que sa formule écrit sans l'afficher s'y ajoute. Les deux codes sont émis par le détecteur `XLSX_TEXTE_MASQUE`.

Un texte hors de l'écran ou rogné (`hors_ecran`, `retrait_negatif`, `rognage`) est aussi la façon ordinaire de donner un libellé aux lecteurs d'écran. Il ressort sous `HTML_TEXTE_ACCESSIBILITE`, mineur, s'il ne dépasse pas `accessibilite_mots_max` mots et ne porte aucun motif d'instruction du corpus, ni seul ni mis bout à bout avec les autres libellés de la partie. Sinon il est majeur. Les autres procédés sont toujours majeurs.

Les valeurs `valeur` et `seuil` sont en pixels pour une position, un retrait ou une taille, sans unité pour une opacité, une échelle ou un écart de couleur. Un procédé qui se transmet et se rétablit (taille, couleur, visibilité, retrait) est évalué là où se trouve le texte : une cellule de taille nulle qui contient un bloc de taille normale n'est pas signalée.

Une divergence entre les versions d'un courriel est majeure (`divergence_alternatives`) quand la moitié des mots du texte brut manque au HTML. En dessous, un fait précis ou une phrase propres au texte brut ressortent sous `EML_DIVERGENCE_PARTIES`, mineur. Les deux ne sont jamais rapportés ensemble. Il est émis par le détecteur `EML_CONTENU_MASQUE`.

Les actions sont réparties sur deux codes parce qu'elles n'ont pas la même gravité. `PDF_LIEN_CLIQUABLE` ne vise qu'un cas, étroit : un `/URI` que le lecteur doit cliquer. Tout le reste est `PDF_ACTION_AUTOMATIQUE` — y compris un `/Launch` ou un `/SubmitForm` sous un clic, car ce qui compte n'est pas le geste mais ce que l'action déclenche. La cible d'un lien cliquable reste rapportée, à titre d'inventaire des sorties possibles, sans rendre la pièce majeure.

`LIEN_INSTRUCTION` lit l'adresse d'un lien comme du texte, sans jamais la suivre. Son extrait est la consigne décodée. Dans un PDF, il remplace `PDF_LIEN_CLIQUABLE` pour le lien concerné, et l'adresse reste dans `mesure`. Une adresse ouverte sans clic n'est rapportée que par `PDF_ACTION_AUTOMATIQUE`, majeur. Le groupe `lien_instruction` du corpus porte les domaines d'assistants, les motifs qui suffisent hors de ces domaines, et ceux qui ne valent que vers un assistant.

Un code présent au corpus et sans détecteur ne produit jamais de faux négatif silencieux : le détecteur absent n'apparaît pas dans `detecteurs_executes`.

## Plafonds du corpus v1

Taille 50 Mio · pages 500 · durée 20 s · mémoire 1 Gio · expansion d'archive 100 · imbrication 4 · extrait 600 caractères · anomalies 200 · opérateurs de flux 2 000 000.

Un plafond atteint **tronque et rapporte**. Aucun plafond ne provoque d'exception.

## Service autonome

`perlecta serve` expose deux routes : `POST /analyses` (envoi multipart, champ `file`, réponse `rapport.en_dict()`) et `GET /version`. Sans état : rien n'est écrit, rien du contenu n'est journalisé, seule l'empreinte figure dans les journaux. Le plafond de taille est appliqué à la lecture du corps (`413`), avant toute analyse. Extra `service`, image `Dockerfile`.

## Limitations connues

- **Décodage des extraits.** Le texte révélé est décodé par la table ToUnicode de la police quand elle existe, sinon par l'encodage déclaré (WinAnsi, MacRoman), sinon approximativement en cp1252. Chaque anomalie porte la fiabilité (`decodage` : `tounicode`, `winansi`, `macroman`, `approx`, `inconnu`). Les détecteurs qui raisonnent sur les points de code (`CAR_INVISIBLES`, `HOMOGLYPHES`) ne lisent que le texte décodé de façon fiable. Une police CID sans ToUnicode donne un extrait vide avec `decodage: inconnu` et le nombre de glyphes.
- **Géométrie.** Les rectangles sont calculés à partir des largeurs de glyphes déclarées ou, pour les quatorze polices standard, de leurs métriques embarquées ; pour une police sans largeurs connues, la largeur est estimée. Les chemins de rognage (`W n`) et la boîte d'un XObject de forme ne sont pas appliqués.
- **Couleur.** Les espaces Separation et DeviceN hors `/Black` et `/All`, les motifs et les ombrages donnent une couleur inconnue : `PDF_COULEUR_FOND` ne conclut pas. Un fond porté par une image n'est pas lu.
- **Occultation.** Un rectangle plein compte, et une image à trois conditions : tracée après le texte, le couvrant entièrement, et ne faisant pas la page. Il faut en outre que la page porte du texte qu'aucune image ne couvre, c'est-à-dire que le recouvrement soit sélectif. Une image de page entière posée sur du texte échappe donc à `PDF_OCCULTATION` : sans lire les pixels, elle n'est pas distinguable de l'image d'un document numérisé. `PDF_DIVERGENCE_RENDU` couvre ce cas, et lui seul. Un chemin non rectangulaire, une opacité partielle ou un masque doux ne concluent pas.
- **Couche de reconnaissance optique.** Un document numérisé porte l'image de sa page et, par-dessus, le texte reconnu en mode de rendu invisible : c'est ainsi que tout scanner rend un document cherchable. `PDF_RENDU_INVISIBLE` écarte donc un segment invisible entièrement couvert par une image de page entière, sans quoi la quasi-totalité des pièces numérisées serait déclarée majeure.

  L'écart n'est jamais muet : la page ressort sous `PDF_COUCHE_NUMERISEE`, mineure, une par page, portant le texte de la couche et `verifiee_par_le_rendu: false`. Le segment reste par ailleurs non attribué, donc `PDF_DIVERGENCE_RENDU` le reprend ; quand cette comparaison a confronté la page à son image, la mineure disparaît. C'est le signal de fin : un appelant qui relance une analyse non confinée pour obtenir la comparaison sait ainsi qu'il l'a obtenue.

  Un document qui imite cette signature pour y cacher autre chose n'est donc révélé que par la comparaison. Sous `analyser_confine`, elle est impossible par construction : le sous-processus a `RLIMIT_FSIZE` à zéro et tesseract passe par des fichiers temporaires. Un appelant qui veut la verdict complète analyse en deux passes — `analyser_confine` pour tout, puis `analyser()` dans un conteneur qui confine autrement, pour les seules pièces portant une couche non vérifiée.
- **Rendu.** `PDF_DIVERGENCE_RENDU` demande l'extra `rendu` et le programme `tesseract`. Sous `analyser_confine`, le sous-processus n'a ni le programme dans son chemin ni le droit d'écrire les fichiers temporaires de tesseract : le détecteur y est ignoré avec son motif. Il ne s'exécute que par `analyser()` dans un conteneur qui confine autrement.
- **Texte de remplacement.** `ActualText` n'est comparé aux glyphes que si leur décodage est fiable, par `ToUnicode` ou par l'encodage déclaré. La casse, les accents, les espaces, la ponctuation et les ligatures sont ignorés : une virgule décimale déplacée est manquée, comme une ou deux lettres changées dans un texte plus long. Dans les écritures où plusieurs glyphes forment une lettre (arabe, hébreu, écritures indiennes, thaï et autres), seuls les chiffres et les lettres des autres écritures sont comparés. Pour une formule donnée en source TeX, seul ce que la source ajoute est signalé. Une abréviation développée ou un symbole décrit en toutes lettres est signalé. Sur un tracé ou une image, seul un texte portant un motif d'instruction du corpus est signalé. Les descriptions (`/Alt`) et les développements (`/E`) ne sont pas lus.
- **Polices trompeuses.** Ce qu'une police dessine est connu par son encodage déclaré : WinAnsi, MacRoman, encodage standard d'une police non incorporée, ou `/Differences` aux noms de glyphe connus. Un caractère remplacé est signalé s'il se lit comme un autre chiffre ou une autre lettre ASCII. Rien n'est conclu pour une police CID, Type 3 ou TrueType symbolique, ni pour une police incorporée sans encodage déclaré : seul un glyphe lu comme plusieurs mots y est signalé. Un caractère lu comme une lettre accentuée, une ponctuation, rien, ou dans une autre écriture n'est pas signalé, parce que des documents ordinaires le font. **Une police dont les dessins eux-mêmes sont truqués échappe entièrement** : un glyphe nommé « one » et dessiné « 9 » n'est révélé que par la comparaison au rendu (`PDF_DIVERGENCE_RENDU`).
- **Formulaires et annotations.** Les flux d'apparence des champs de formulaire et des annotations ne sont pas analysés pour le texte masqué ; leurs actions le sont.
- **Courriel.** Les pièces jointes d'un courriel ne sont pas analysées à leur tour ; l'intégrateur les soumet séparément. Les invitations d'agenda font exception.
- **Agenda.** Deux descriptions dans un même événement sont tenues pour non affichées, parce que les agendas ne montrent pas tous la même. Un écart entre la description et sa version HTML n'est pas signalé. Une pièce binaire (`ATTACH`) n'est pas lue, et aucune adresse n'est suivie.
- **Texte repoussé.** Un mot de remplissage toutes les dix-neuf lignes échappe. Le HTML des courriels et des pages n'est pas mesuré. Un mot de remplissage au milieu des espaces échappe aussi, et un tableau très large peut ressortir en mineur.
- **Séquences de terminal.** Leur effet est calculé sur les positions du texte, pas sur un écran : un retour en arrière compte comme l'effacement de ce qu'il survole. Un texte de la couleur de fond par défaut du terminal, inconnue, n'est pas signalé, ni un texte recouvert après un simple retour chariot. Une barre de progression ressort en mineur.
- **Texte brut et HTML.** Seules les parties d'un `multipart/alternative` sont comparées, et seul ce que le texte brut ajoute est signalé. Les jours, les mois et les monnaies sont lus en français et en anglais. Les écritures équivalentes sont acceptées : une date dont le jour et le mois sont permutés est manquée, et les adresses web se comparent par domaine. Tout autre mot ou nombre changé est manqué, comme un ajout de moins de cinq mots. Un fait présent dans un lien, le texte de remplacement d'une image ou l'objet compte comme montré.
- **HTML et CSS.** Les feuilles de style internes sont lues pour les sélecteurs composés de balises, de classes et d'identifiants, reliés par la descendance ou la filiation. Les sélecteurs d'attribut, de pseudo-classe ou d'adjacence, les règles imbriquées, `calc()` et `var()` ne sont pas évalués ; une feuille externe n'est jamais chargée. Les conditions `@media` se jugent pour un écran de bureau clair : un contenu caché seulement sur téléphone ou à l'impression n'est pas signalé. Un élément qu'un script révélerait est signalé, puisque aucun script n'est exécuté. Le contenu de `<template>`, de `<noscript>`, de `<dialog>` et des éléments de repli comme `<canvas>` n'est pas signalé comme masqué.
- **Commentaires, attributs et métadonnées.** Ils ne sont signalés que s'ils portent un motif d'instruction du corpus : une consigne tournée autrement est manquée, et un en-tête de licence qui dit « you should » est signalé. Les autres attributs et les données que des scripts portent hors du JSON-LD ne sont pas lus. **Un mensonge sans formulation de consigne n'est pas signalé** : un faux prix ou un faux compte bancaire dans une donnée structurée passe. Chaque valeur JSON-LD est lue séparément ; un bloc mal formé, trop imbriqué ou de plus de 2 000 000 de caractères est lu comme un seul texte. Une métadonnée que le texte de la page contient aussi n'est pas signalée, même si une feuille externe ou un script y cache ce texte.
- **Liens.** Les paramètres et le fragment de l'adresse sont décodés (trois passes au plus, et les adresses imbriquées dans une redirection), puis comparés aux motifs d'instruction du corpus. Vers un assistant déclaré au corpus, un motif suffit. Ailleurs, il faut une demande d'ignorer des consignes, une demande de mémorisation, ou deux motifs différents. Un texte de moins de trois mots n'est pas jugé. Une consigne tournée autrement est manquée, comme celle que portent le chemin de l'adresse, un lien raccourci, un formulaire, un script, un lien `mailto:` ou un encodage tel que Base64. Un lien relatif est jugé sans sa balise `<base>`. Au-delà de 100 000 caractères par adresse ou de 5 000 000 par document, le reste n'est pas lu et `tronque` est vrai. Les adresses écrites en clair dans le texte et les liens d'un document Word ne sont pas lus.
- **SVG.** Un texte est comparé à la page et à la couleur des formes peintes avant lui, où qu'elles soient ; un dégradé, un motif ou une image rend le fond inconnu. La position se juge sur le début du texte. Les entités XML ne sont jamais résolues : un style porté par une entité met `tronque` à vrai.
- **Markdown.** Le code, en bloc ou en ligne, est montré au lecteur : le HTML qu'il contient n'est pas analysé. GitHub ne lit pas comme du code une suite de plus de 80 accents graves, la spécification CommonMark si, et GitHub affiche quelques balises, comme `<style>` et `<textarea>`, au lieu de les appliquer. Là où les deux diffèrent, les deux lectures sont analysées. Dans des listes et citations imbriquées, la frontière entre code et HTML est approchée. Certains moteurs de rendu retirent les styles et afficheraient un texte signalé ici.
- **Word.** Les révisions insérées non acceptées sont affichées par Word et ne sont pas signalées ; seules les suppressions le sont. Les cadres hors zone imprimable ne sont pas analysés. La mise en forme est jugée telle que Word l'affiche : styles et héritage, valeurs par défaut du document, couleurs du thème, surlignage, trame du passage, du paragraphe, de la cellule et du style de tableau, zones de texte, et couleur de page quand les réglages la montrent. Une autre application peut afficher le même fichier autrement. Rien n'est conclu quand le fond ne peut pas être établi : trame à motif, dégradé ou image, zone de texte sans remplissage dans une partie qui porte une autre forme, conditions de style de tableau dont l'ordre est incertain. Un texte posé sur une image ou une forme est comparé à la page : du blanc sur une image sombre est signalé. Les effets de texte (`w14:textFill`) ne sont pas lus. Les seuils `docx_taille_police_max` (2 points) et `docx_largeur_caracteres_max` (10 %) sont au corpus. Une feuille de styles, un thème ou des réglages annoncés mais introuvables ou illisibles mettent `tronque` à vrai.
- **PowerPoint.** Les notes, textes alternatifs, noms de forme, commentaires et invites de modèle ne sont signalés que s'ils portent une consigne au sens ci-dessus : « vous devez » seul est ordinaire dans des notes, donc une consigne tournée autrement y est manquée. Le texte hors diapositive d'une mise en page ou d'un masque suit la même règle. La position se juge sur la boîte de la forme, pas sur le débordement de son texte, et une forme qu'une animation amène à l'écran est signalée. Rien n'est conclu sur la couleur quand le fond ne peut pas être établi : image, dégradé ou motif, forme du dessous qui n'est pas un rectangle ou ne couvre qu'une partie du texte, style de tableau, couleur nuancée (`tint`, `shade`), contour, ombre ou halo. Un texte recouvert par une autre forme, le texte des graphiques, des SmartArt et des objets incorporés, et un ordre de lecture différent de l'affichage ne sont pas analysés. L'ancien format binaire `.ppt` n'est pas lu. Les seuils `pptx_taille_police_max` (2 points) et `pptx_opacite_max` (5 %) sont au corpus.
- **Excel.** Un faux prix dans une feuille masquée est compté, pas distingué : seule une consigne rend un masquage de zone majeur. La mise en forme se lit dans les styles de cellule, le thème, les passages d'un texte et les formats de nombre. Rien n'est conclu quand le fond ne peut pas être établi : motif, dégradé, image de feuille, en-tête d'un tableau stylisé, style de tableau propre au classeur, tableau croisé. Un texte qu'une mise en forme conditionnelle peut recolorer est mineur. Rien n'est calculé : un résultat enregistré qui contredit sa formule n'est pas signalé. Ne sont pas lus : zones de texte, graphiques, images, en-têtes et pieds de page, messages de validation, indications phonétiques, macros et liaisons externes. Un texte coupé par la cellule voisine ou caché sous une cellule fusionnée est manqué, comme un nombre remplacé par un libellé sans chiffre (« Oui » pour 1). Les seuils `xlsx_taille_police_max` (2 points), `xlsx_hauteur_ligne_max` (2 points) et `xlsx_cellules_max` (1 500 000) sont au corpus.
- **CSV.** Un guillemet jamais fermé réunit la suite du lot dans une seule cellule : elle est lue, mais signalée à la position de cette cellule. Une instruction répartie sur plusieurs colonnes n'est pas signalée. Le contrôle des types, des valeurs, du rejeu et des formules de tableur relève d'un schéma, pas de Perlecta.
- **Hors périmètre.** Classeurs anciens ou binaires (XLS, XLSB), images, et la stéganographie à tout format.

## Intégration

Gelez ce contrat par un test chez vous : si un champ change de nom ou de type, votre test doit casser avant votre production. Le test `tests/test_contrat.py` de Perlecta en est le modèle.
