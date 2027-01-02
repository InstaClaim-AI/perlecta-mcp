# Changelog

## 0.5.0 (2027-01-02)

### New formats

- HTML pages, SVG images and Markdown files.
- Excel workbooks (`.xlsx`, `.xlsm`) and PowerPoint presentations (`.pptx`).
- Calendar invitations, as `.ics` files and inside emails.
- Batches of CSV lines, with the line and column of each anomaly. This format is never guessed: ask for it with `--format csv`, `format="csv"` in MCP, or `type_mime="text/csv"` in Python.

### New findings

- **PDF:** replacement text (`ActualText`) and fonts (`ToUnicode`) that make an extractor read something other than what the page shows.
- **HTML, in pages and emails:** more CSS hiding techniques; instructions in comments, attributes, page titles, `<meta>` tags and JSON-LD.
- **Email:** facts that differ between the plain-text and HTML versions.
- **Word:** text hidden through styles, themes, table styles or text boxes. White text on a dark table header is no longer reported.
- **Links:** instructions carried by the address of a link.
- **Text:** instructions pushed out of sight by blank lines or spaces, or hidden by terminal codes.

The [README](README.md#what-perlecta-detects) lists every anomaly code.

### Changes for integrators

- **`synthese` has a new value, `non_verifie`.** It means that no detector examined the content, or that one failed and the others found nothing. These files used to be reported as `aucune_anomalie_detectee`. Code that lists the values of `synthese` must add this one. `depuis_dict()` of version 0.4.0 rejects it with a `ValueError`.
- **`type_detecte` has new values:** `text/html`, `image/svg+xml`, `text/markdown`, `text/calendar` and `text/csv`. HTML, SVG, Markdown and calendar files were usually reported as `text/plain`.
- **19 new anomaly codes.** A file that raised nothing in 0.4.0 can now raise an anomaly.
- `tronque` is also true when a confined analysis exceeds the size cap.
- `synthese_depuis()` now also takes the detectors that ran.
- The command line shows control characters of an excerpt as `[U+001B]`, so the terminal does not interpret them.

The corpus keeps its name, `v1`, but its contents have grown: compare two reports only if both `version_moteur` and `version_corpus` are the same.

## 0.4.0 (2026-10-30)

Initial public release, with a local MCP server.
