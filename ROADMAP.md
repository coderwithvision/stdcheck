# StdCheck — roadmap and design notes

Your full original specification is kept verbatim in `docs/original_requirements.txt`.
This file records what is built, what is next, and the design hooks already in place so later stages plug in cleanly.

## Status

| Stage | What it does | Status |
|---|---|---|
| 1 | Master document → checklist (sections, sentence rows, tables/figures repeated under every referring sentence) | **Built** |
| 2 | Chronological amendments (add / delete / substitute, strike-off + highlight + amendment tag); detect referred standards, listed with clause no. **and the citing sentence** | **Built** |
| 3 | Upload referred standards; insert whole document or only the cited clauses/tables/figures under the citing sentence (own colour) | **Built** |
| 4 | Upload amendments to referred standards; apply only to content added in stage 3 (own colour); detect new references | **Built** |
| 5–8+ | Repeat 3+4 for newly found references until no new reference appears (colour per stage) | **Built** (same engine, any depth) |
| Eval A | Objectification: quantities, units, tolerances in a column beside each sentence | **Built** (rules first; optional AI for unsure sentences) |
| Eval B | Type of each sentence / table / figure in a new column, with an **audit tag** (desktop: qualitative, quantitative, reference; physical: manufacturing; either / both: marking, packaging & supply; none: the rest). 15 categories, no "unclear" (unreadable rows are flagged *check*). Added from real rows that fitted nothing: compliance-check instruction, applicability / modification instruction, contents / index / bibliography entry | **Built** (rules first; optional AI for unsure rows; hand override) |
| Eval C | Test-report evaluation: observations + compliance (complies / not-complies / not applicable / not provided) per sentence; report-internal contradictions; **suggested test equipment with range, accuracy and least count** for rows that need an instrument | **First version** (numerical limits, missing items and contradictions by rules; open judgements shown with evidence, or by AI / by hand) |

## Decisions taken in round 1 (change any of them)

* **Form:** local Python/Flask web app (`python app.py`), projects stored under `data/`.
* **AI engine:** rules first. Amendment wording is read by a rule-based parser. If `ANTHROPIC_API_KEY` is set, instructions the rules cannot read are sent to Claude (`stdcheck/ai.py`). That HTTP path was not run against the live API here (no key/network); it is tested with a stub.
* **Section rows:** only clause number + title (bold, grey); no serial number. Serial numbers count checkable rows only.
* **Front matter** (cover, foreword) before the first numbered clause is skipped unless ticked in the UI.
* **Tables:** shown once under each sentence that mentions them. A table that no sentence mentions stays at its original position (`orphan: true`). "Table 3 of IS 456" is an external reference, never an internal table.
* **Table notes and footnotes** printed under a table belong to the table (shown and exported with it, with changed notes highlighted). A bare "Fig. N." line is a reference, not a caption.
* **Excel layout:** tables are drawn as a monospace text grid inside the Requirement cell (keeps one row = one checkable unit, so later columns line up). Word shows real nested tables and images.
* **Partial text changes:** "Substitute 'x' for 'y'" changes the first match inside the named clause and warns when there are several.
* **Whole-clause substitution:** old and new sentences are aligned; unchanged sentences stay untouched, changed ones are struck and replaced in the same row, extras become deleted/added rows. Sub-clauses are replaced only when the new text contains sub-clauses.
* **References clause:** standards merely listed in a "References" clause are registered but not treated as "whole document" required; a sentence such as "conform to IS 123" is.

## Data model (already shared by every stage)

* Rows have a stable `uid`; evaluation results must attach to `uid`, never to the serial number.
* Text rows hold `segments` `{text, added_by, deleted_by}`; table/figure rows hold `versions`. `added_by` / `deleted_by` are keys in `doc["amendments"]`, whose `stage` field picks the colour (`config.STAGE_COLORS`, cycles past stage 8).
* `doc["references"]` is the list of referred documents with `whole_document`, `locators` (clause/table/figure ids, ranges) and `cited_in` (row uids).
* `engine.Engine(doc, stage=N)` is stage-agnostic: stages 4, 6, 8… reuse it on the referred content.

## How stages 3 – 8+ work (built in round 2)

* **Stage 2 without amendments:** "Continue without amendments" carries the checklist over unchanged and still lists the cited standards.
* **Stage numbering:** odd stage = referred documents of level *n* (stage 3 = level 1, 5 = level 2 ...); even stage = amendments to those documents. Colours: 3 blue, 4 purple, 5 green, 6 orange, 7 teal, 8 pink, then they repeat.
* **Sub-documents:** each uploaded referred standard is parsed once with the Stage-1 parser into its own sub-document (`ref_<slug>.json`). Amendments to it run through the normal amendment engine on that sub-document, so they can only change referred content, never the master.
* **Stage documents are built, not edited:** `referred.build_stage(stage2_doc, k, library, load_sub)` is deterministic; changing an upload or an amendment at stage *k* deletes the built documents from stage *k* up and they are rebuilt on demand. Stage 4 therefore always shows stage-3 content + amendments; stage 3 stays amendment-free.
* **What is inserted:** per citing sentence: the whole document (inserted once, under the first citing sentence; later citations get a one-line pointer row), or the cited clause trees / annexes / tables / figures (under every citing sentence). Documents only listed in a "References" clause are optional; if you upload one anyway it is inserted whole under its listing. Per document you can choose "Insert what is cited", "Insert whole document" or "Skip".
* **Row identity:** inserted rows get new uids, `origin_std`, `origin_level`, `inserted_under` (the citing row), a clause number prefixed with the standard ("IS 456: 8.2") and a namespaced key. A grey/coloured "Referred document ..." banner row starts each insertion.
* **Next level:** the visible text of the rows added at level *n* (after their amendments) is scanned; new standards become the requests of stage 2n+3. The chain ends when a level finds nothing new.
* **Amendment changes outside the cited content** are listed in the log ("outside the content cited by the master; not shown") and not displayed.

## Plan for evaluation (next round)

* **Objectification (built — see README "Evaluation A"):** per-sentence extraction of value / unit / tolerance / limit type ("500 MPa min", "27 ± 0.5 °C"). Rule patterns for the common forms; AI to resolve ambiguous wording. Output a column beside the sentence plus a structured `quantities` list in the JSON.
* **Test reports:** upload reports (PDF/DOCX/XLSX); for each row classify sentence type (informative / test method / requirement), then record observations and one of four compliance values. Cross-check reports against each other (the "invigilator" behaviour). Rows with no matching evidence → *not provided*.

## Known limitations

* Scanned / unmapped-font PDFs need Tesseract OCR installed (see README); without it they are refused. In the on-device mode the page does the OCR itself (Tesseract.js, `static/device/device.js`; the engine asks for pages with `NEEDS_OCR:` and `stdcheck/ocr.py` reads the TSV files it writes to `/tmp/ocr/<sha1>/<page>.tsv`). OCR can misread characters and is weaker on borderless tables and figure labels.
* Word files that use automatic numbering lose their clause numbers (python-docx cannot read them); a warning is shown. A PDF export avoids this.
* PDF layout (two-column, tables, figures) is handled by `stdcheck/pdflayout.py`; remaining gaps:
  * a table whose page has no caption (e.g. IS 13450 Table EE.1, continued on a caption-less page) is reported as "not found";
  * borderless tables can merge two neighbouring columns (e.g. "Sl No." and "Property") - the picture of the table is always kept so it can be checked;
  * superscripts/subscripts inside equations are approximate;
  * a figure change in an amendment ("delete the following shapes") is recorded as an annotation with the picture under the figure, not applied to the drawing;
  * Annex A entries are shown as printed (master lists "IS 456", amendment entries read "IS 456 : 2000").
* References to non-standard documents (Acts, Rules) are not detected; only standard designators (IS, ISO, IEC, ASTM, BS, EN, DIN …).
* Amendment instruction wording outside the patterns in `amendment_parser.py` is listed under "needs attention" in the UI and in the Excel/Word log.
* `ANTHROPIC_API_KEY` fallback is untested against the live API.

## Known limitations after v0.8.0
* IS 456 Amendments 1-6: 114 of 137 instructions apply; the rest are either not readable in the scan (page show-through over lines, symbols and formulae printed as pictures),
  need the committee-composition list (replacement of Annex H), or are table-row changes (`Table 21`, informal tables); they can be retyped with *review*.
* An instruction that quotes a formula/symbol as a picture ('Substitute [picture] for 'H'') cannot be read; retype it.
* A list label misread by OCR ("qd)" for "d)") is not repaired yet.
* Historical mentions in rationale annexes ("In the second edition ...") are skipped heuristically.

## Known limitations after v0.7.1
* Scanned text depends on OCR: typos, dropped words and bad subscripts remain (for example "21.1 Or structural element" lost its first word).
  The app now warns on every OCR page; check numbers against the printed page.
* A scanned table is shown as a picture of the page, not as cells; formulas are pictures by design.
* Figures on scans are located as "the area between the caption and the running text above it" when no drawing objects can be found.
  A figure that shares its area with prose (text wrapped around a picture) can include a few lines of that prose.
* A figure whose caption OCR could not read is numbered from the text's own mentions ("see Fig. 20") when exactly one number fits
  (`label_inferred`); otherwise it is kept as "Figure (untitled, page N)".
