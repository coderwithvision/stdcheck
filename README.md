# StdCheck

Staged processing of technical standards into a compliance checklist.

```
pip install -r requirements.txt
python app.py            # http://127.0.0.1:5000
python -m pytest tests   # synthetic standards (always) + real standards (when the PDFs are present, see below)
```

Optional: `export ANTHROPIC_API_KEY=...` lets the app ask Claude to read amendment instructions its rules do not recognise.

Built so far: Stage 1 (master → checklist), Stage 2 (amendments, or none, + detection of referred standards) and Stages 3–8+ (referred documents, their amendments, repeated until no new reference appears).
See `ROADMAP.md` for the remaining stages and design decisions, and `docs/original_requirements.txt` for your full specification.
`tests/fixtures/` holds a fictional standard (IS 9999) and two amendments for trying the app.

If a real standard comes out wrong: `python inspect_doc.py path\to\standard.pdf` writes `<file>_inspect.txt` showing what text the app read and how it was split.
### PDF reading (`stdcheck/pdflayout.py`)
* Page layout is detected per page: single-column title page, two-column body (left column, then right), full-width tables/figures between or across columns, and single-column adopted (ISO/IEC-derived) standards and amendments.
* Running headers/footers, page numbers, download watermarks, footnote separators and the BIS back cover are removed.
* Tables are found from their caption ("Table 3 - ...") and read as ruled grids or borderless columns, including their notes and footnotes. Figures are found from their caption plus the drawing next to it. A picture of each table/figure is cropped from the PDF and shown/exported beside the extracted text ("Show table as printed").
* Paragraph breaks come from typography (gaps, size/bold changes, clause/list/note starts), so clause 201.x numbering, IEC "term + definition" layouts and Annex lists work.
* Amendments (single column) understand `[Page ..]` headers, clause/sentence/list-item/table-note targets, annex entry lists ("IS No. | Title") and figure changes (kept as a picture annotation under the figure).

### Make sure you are running the newest copy
Open the app: the header shows the version (for example `v0.6.0 (extraction rev 6)`), and `http://127.0.0.1:5000/api/version` shows the same plus the folder `app.py` is running from. Stop the old app (Ctrl+C in its window) before starting the new one, and run `python app.py` from the **new** folder. Projects keep the documents you uploaded earlier; a referred document read by an older revision is marked "needs upload again" and left out until you upload it again.

### Scanned PDFs and PDFs whose fonts have no text mapping (OCR)
Many BIS downloads (for example IS 269, IS 383, IS 456) are scans, or have fonts that read as `(cid:12)(cid:7)…` when text is copied. The app reads such pages with **Tesseract OCR** and then runs the normal layout rules on the result.
* Install Tesseract once: Windows - <https://github.com/UB-Mannheim/tesseract/wiki> (default folder `C:\Program Files\Tesseract-OCR` is found automatically; otherwise set the environment variable `TESSERACT_CMD` to `tesseract.exe`). Linux: `apt install tesseract-ocr`. Restart the app.
* Check it: open `http://127.0.0.1:5000/api/ocr` while the app runs. It must say `"found": true` and `"english_ok": true`. If not found, set `TESSERACT_CMD` to the full path of `tesseract.exe` (PowerShell: `$env:TESSERACT_CMD="C:\Program Files\Tesseract-OCR\tesseract.exe"; python app.py`).
* Without Tesseract such a document is refused with a message that says so (nothing half-read is inserted). Documents with normal text need no OCR.
* **On the phone / desktop "on this device" mode** nothing needs installing: the page reads scanned pages itself with Tesseract.js (English, the same settings as the server's Tesseract) and the engine continues. The first scan downloads the OCR files (a few MB); every page read is kept on the device, so uploading the same file again does not repeat it. Expect several seconds per page on a phone; the server mode is faster for long scans.
* The first read of a long document takes a few minutes (about 2-4 s per page); the result is cached per file.
* OCR can misread single characters (for example `OPC 43S` as `OPC 438`), and borderless tables or figure labels are less reliable. Every OCR'd upload shows a warning; check numbers against the printed page.
* The app leaves out contents pages, amendment sheets bound in front of a reprint, and "Committee composition" lists; it tells you in the warnings.

### Tests on real standards
Put the PDFs in `tests/samples/` (or set `STDCHECK_SAMPLES`): `IS_15658_2021.pdf`, `IS_15658_A1.pdf`, `IS_15658_A2.pdf`, `IS_13450_Part_2_Sec_37_2019.pdf`. Those tests are skipped when the files are absent.

### Stages 3 and later (referred documents)
After Stage 2 (run it even when the standard has no amendments) the left menu offers Stage 3. Upload each cited standard in its row, or drop several files at once (they are matched by the standard number printed in each file). Per document choose *Insert what is cited* / *Insert whole document* / *Skip*. Stage 4 takes amendments to those documents (optional); Stage 5 then asks for the standards cited by the content that was pulled in, and so on until nothing new is found. Every stage can be downloaded (Excel, Word, JSON) with its own colour and a "Referred content log" sheet.


### Evaluation A — objectification (`stdcheck/objectify.py`)
Take the output of any built stage (stage 2, or the last referred-document stage) and press **Run** on the *Eval A* tab. Every
sentence, table and note is read for numerical, measurable values and each one is listed in a column just beside the sentence:

    keep for 10 hours at 27+-0.5 degree celsius and 65+-5% relative humidity and the tensile strength should not be less than 500MPa
      ->  Time – 10 h | Temperature – 27 ± 0.5 °C | Relative Humidity – 65 ± 5 % | Tensile Strength – 500 MPa min

* Handles value + unit (SI, N/mm², kg/m, rpm, HRC …), tolerances (`±`, `+-`, `+0.5/-0.2`, `(3 500 ± 500) J/(kg·K)`), ranges (`20 to 40 mm`,
  `between … and …`), lists, dimensions (`100 x 200 x 60 mm`), limits (not less than / at least / min / up to / not exceeding / `≥ ≤ < >`),
  percentages by mass/volume, pH, counts (`3 specimens`), "to the nearest 0.1 mm" (shown as *Resolution*), decimal commas (`0,9`) and
  digit grouping (`0.000 1`, `1 000`).
* Clause, table, figure, annex and standard numbers (`IS 456 : 2000 (Part 3)`, `see 8.2`, `D-1.2`) are not read as quantities.
* Tables: units come from the column header (`Thickness, mm`, `Compressive strength, MPa, Min`) or from the row label (`Width, W, mm`,
  `Water absorption, percent, Max:` with `a) Individual` sub-rows); each value is qualified by its row (`M 30: Thickness – 50 mm min`).
  Formula cells (`fck + 3`) are left alone.
* Text added by an amendment carries the amendment colour; text struck off by an amendment is not read.
* Sentences that still contain unexplained numbers next to a requirement word are flagged *"to check"*. With `ANTHROPIC_API_KEY` set,
  the *ask the AI* box sends only those sentences to `ClaudeProvider.objectify` (not exercised live in the build environment; a stub
  test covers the path).
* Every row can be corrected by hand (parameter / value / to / ± / unit / limit); edits survive a re-run, and *Back to automatic* undoes them.
* Downloads: XLSX and DOCX get a fourth column **Quantitative parameters (Evaluation A)** right after the requirement; JSON gets a
  `quantities` list on each row (`/api/p/<id>/export/<stage>/<xlsx|docx|json>?eval=a`).

Known limits: parameter *names* come from the words around the number, so unusual phrasing can give a generic name (e.g. "Length" for a
distance); numbers inside equations are not extracted; unit-less indices ("mechanical index of 1,0") are reported as *to check*.

## Tables, figures and formulas in scanned / complex PDFs (v0.7)

* **Formulas and equations are never converted to text.** A displayed formula (including stacked fractions, roots, limits) is cropped
  from the page and shown as a figure row named "Equation (page N-k)" directly after the sentence that introduces it. Definition
  lines such as "d = overall depth" stay ordinary text.
* **Un-numbered tables** ("the table below") are found by their ruling and placed in reading order as "Table (untitled, page N)".
  Un-numbered drawings are placed the same way as "Figure (untitled, page N)".
* **Scanned pages**: table rules and drawings are located from the page picture (needs `numpy`). A table on a scan is shown as a
  picture of the page, with the OCR text of the cells folded away beneath it, because OCR of table cells is unreliable.
* Full-width tables inside a two-column page no longer mix the two columns (gutter detection is done per page).
* Upgrading: restart the app, then re-upload referred documents (stored ones from older versions are flagged as stale).

### Online version (v0.10.0)

StdCheck can run online (free Render web service), sign you in with Google through Firebase (same project as the Life app), keep every project in Firestore in small pieces, and install on an Android phone from Chrome ("Add to Home screen"). Setup steps: [`docs/ONLINE_SETUP.md`](docs/ONLINE_SETUP.md).
* Sign-in: `stdcheck/auth.py`. Owners are the addresses in `ALLOWED_EMAILS`; they add testers on the in-app **Access** page (`stdcheck/access.py`, stored in Firestore). Off when `FIREBASE_PROJECT_ID` is not set, so a copy on your own computer works as before.
* Storage: `stdcheck/cloud.py`. The local folder stays the working copy; changes are copied to Firestore a moment after each save and a project is rebuilt from Firestore when it is not on the disk.
* Phones: installable web app (`static/manifest.webmanifest`) and a narrow-screen layout.
* GitHub Actions run the tests on every push; Render publishes the app after the tests pass.
* Not yet verified against the live Firestore (no network in the build environment): open `/api/cloud?test=1` after signing in, which writes, reads and deletes one test document.

### Citing sentence shown beside the clause number (v0.9.1)

In the "Referred documents detected" table (Stage 2) and the upload table of every odd stage (3, 5, 7 …) each citation now shows the clause number **and the sentence that cites the standard**, with the reference itself highlighted, so you can decide whether the standard is relevant to the product before uploading it.
- A list item is shown with its lead-in ("… any of the following:"); a table cell citation shows the table row; very long text is cut around the mention.
- A reference that appears only in a "References" list is tagged *References list – optional*.
- The same text appears in the XLSX/DOCX exports (References sheet, "clause: sentence").
- Projects created earlier get the sentences automatically (`references.hydrate_cites`); nothing needs re-processing.

### Evaluation B (type of sentence) and Evaluation C (test reports) (v0.9.0)
**Evaluation B** adds a *Type of sentence* column (beside the quantitative column of Evaluation A when that has been run; both appear in the downloads with `?eval=b`).
Categories - the eight asked for plus five added so that the list is exhaustive and the categories do not overlap:
Qualitative Requirement · Quantitative Requirement · Testing Process · Manufacturing Process · Suggestion / Optional · Definition · Scope / Exclusions · Informative
**added:** *Requirement by Reference* (shall conform to IS ...), *Marking, Packaging & Supply* (marking, labelling, packing, certificates), *Sampling & Acceptance Criteria* (lots, drawing samples, accept / reject / retest),
*Heading*, *Unclear* (empty or garbled scan text).
* The reading uses the wording **and the headings above the clause** (the same words under "Sampling" or "Method of test" are read differently), list items are read with their lead-in sentence, tables by caption and content, tables / figures under a testing / sampling / marking sentence take that sentence's type.
* Optional means optional wording (may, should, recommended, preferred, as agreed, optional ...) **without** a mandatory term; a sentence with both stays a requirement and is marked "contains optional wording".
* Every row gets a confidence, the cue words that decided it, and a second category when two are close. Rows the rules are unsure of are marked *check*; with `ANTHROPIC_API_KEY` set they can be given to the AI (not exercised against the live API here, tested with a stub). Any row can be set by hand; hand-set rows survive a re-run.
* Each category carries a `group` (Requirement / Test method / Manufacturing / Not mandatory / Informative ...) and `needs_evaluation`, which Evaluation C uses.

**Evaluation C** (first version): upload test reports (PDF / DOCX / TXT / scans), name the product (type / grade), press *Evaluate*.
* Numerical limits from Evaluation A (min, max, range, nominal ± tolerance) are compared with the values found in the reports (units converted: MPa = N/mm², km / m / cm, h / min ...). Limits given per grade / type are narrowed by the product description; if they cannot be told apart, the row says so instead of guessing.
* A requirement the reports never mention is **not provided**; open judgements (appearance, marking, method followed ...) stay **To be judged** with the report lines shown, or go to the AI when one is configured. **Not applicable** is always a judgement and needs a written reason.
* "Invigilator" checks written into the observations and listed under *Findings*: the same parameter reported with different values in different places, a "Pass" next to a value that fails the limit printed in the same row (or the standard's limit), units that cannot be compared.
* Downloads (`?eval=c`) carry the columns Quantitative (A) | Type (B) | Observations (C) | Compliance (C, colour coded) and a *Report findings* sheet.
* Limits of this first version: parameter matching is by name (word overlap, spelling), so unusual wording in a report can end up as "not provided"; text in scans is only as good as the OCR; a report's conditions (dates, specimen numbers) are not cross-checked yet.

### IS 269 Amendment 1: table rows, cell hints, Annex lists (v0.8.2)
All 10 instructions of IS 269 Amendment 1 are now read; 8 apply, 2 are handed back with a reason (a compound delete/insert/renumber line, and a Table 3 cell the scan misread).
* **Header with a stray bracket** - `[Page 2, Table 1, Sl No. x)] - Insert ...` and `(Page 2, Table 1, Sl No. x)) Insert ...` are split correctly (brackets are paired by kind).
* **New table row** (`Insert the following new row: (1) (2) (3) 'xi) Ground slag 5 Conforming to IS 16714'`): the serial number, description, stand-alone number and last cell are separated and the row is added after the row the header names (or at the end, flagged **CHECK**), shaped to the neighbouring rows.
* **Row / column hints** (`Sl No. (v), col 5`, `Sl No. iii) a), col 7`): the change is made only in that row and column. The serial number may be a cell of its own or the start of the first cell (`v) Total sulphur ...`, in which case the first two printed columns share one cell).
  If the text is not in the named cell the instruction fails with the row / column named, rather than changing other cells.
* **Annex lists scanned as running text** (several `NNNN : YYYY Title` entries in one row): deleting or substituting an entry by its IS number works inside such rows; a printed number misread by OCR (`11562` for `11652`) is tried against the number of the replacement entry.
* **Compound instructions** (`Delete the entries (a) and (c); insert the following; and renumber the existing: ...`) are no longer read as "delete the whole clause" - they are listed as not understood, to be entered by hand.
* Quotation marks left round a replacement note item are removed.

### IS 456 amendments: why instructions were "not understood" (v0.8.1)
Read from the six IS 456 amendment sheets (scans). Causes found and handled (all general, none specific to IS 456):
* **Damaged instruction headers**: `{Page 4, clause 2)`, a `|` or `]` for the closing bracket, `--`/`~` for the dash, a lost dash, `5.5,.2` / `5,2.1.3` / `§` for clause numbers, `G~1,1` for `G-1.1`; "(see also Amendment No. 1)" is no longer read as clause 1.
* **Instruction shapes not known before**: `a) ... b) ...` under one header; `Substitute 'a' for 'b' and 'c' for 'd'`; `Substitute the following table for the existing table`;
  `Insert the following after the words '...' : '...'`; `Add the following ... and renumber the existing clause '5.7' as '5.8'` (two instructions, renumbering first);
  `Number the existing note as NOTE 1 and add NOTE 2`; `Substitute the following for the existing: ...` aimed at a table note; "first and second sentence";
  `Delete the following: '...'`; `Substitute, 'x' for 'y'`; `In the informal table, delete ...`; a missing closing quote; `Jor`/`fer` for `for`; a new annex added at the end.
* **No guessing**: an instruction that looks damaged (quotation marks inside the words, two instructions in one line, a row-specific table change "against 'M 20'", no readable clause number) is listed as *not understood* instead of being applied to the wrong place.
* **OCR-tolerant matching** when the printed words are not found exactly: look-alike characters (`0/O`, `1/l/I`, `5/S/§`, `.`/`,`, a lost space), then near matches. Such changes are applied and marked **CHECK** in the log.
  A clause number misread in the header (`8.8` for `5.5`) is tried against look-alike numbers, and a sub-clause the master did not recognise (B.5.5.1) against the clause it belongs to - only when the words themselves are found there.
* **The master itself**: clause numbers misread in the scan (`26.2.8.1` between `26.2.5` and `26.2.5.2`, `§.§.2`, `6.1.3)`) are repaired from the sequence, so the clauses the amendments name now exist.
* Amendments whose year OCR could not read (`2065`) keep the month, are flagged, and are ordered by amendment number; the base standard is read from the repeated running head.
* A table that is only a picture cannot be edited: the change is recorded under the table instead of failing.
* **Review and correct**: *review* beside each uploaded amendment (Stage 2 and the referred-document amendment stages) lists every instruction; retype a damaged one as
  `(Page 30, Table 11, col 3) Substitute 'x' for 'y'.` and press *read this wording again*.

### ISO/IEC-adopted standards, figures with notes, OCR line flow (v0.8.0)
* **Identity**: an adopted standard is named by its foreword ("identical with IEC 60601-2-18 : 2009", "modified adoption of IEC 60601-1"),
  not by the first standard listed in it, so the "looks like another document" warning no longer fires for IS 13450 / IEC 60601 parts.
* **General standard**: "Table D.1 ... of the general standard" (also main / parent / base standard) is resolved against the document the
  particular standard names once as "the general standard"; it is no longer looked for locally and no "not found" warning is raised.
  Tables/figures quoted from other standards ("IEC 60950-1:2005, Table 2N", "Figure KK.101 of IEC 60601-2-49") and from a previous edition are not local references either.
* **Figures followed by notes / legends / keys** (small type, NOTE, a) b) ..., "IEC nnnn/yy") are located as one block with the drawing; digital PDFs fall back to the whitespace method used for scans.
  Bold captions with commas or verbs ("Figure 13 - Symbols, ...") are accepted; "Table 11 - Not used" placeholders are dropped and never reported as missing.
* **OCR line flow**: a line that stops mid-sentence (no full stop; or ends in "of", "IS", "and" ...) joins the next line even if OCR misread line height or
  size (the cause of IS 456 sentences split in two rows). OCR-damaged amendment instruction lines (`{Page 4, clause 2)`, `--`, `,,old''`) are repaired before parsing.
* Upgrading: restart the app, re-upload referred documents (extraction revision 9).

### Captions, numbering and footers on OCR'd pages (v0.7.1)
General repairs (not tied to one standard): caption words read as "Fic.", "Fia.", "Tab1e"; a caption word set apart from its title
("FIG." / "1 MINIMUM ..."); two captions on one line; a caption reduced to its number under a drawing; clause numbers with stray
marks ("13.3," / "24.4:1"); a heading and its first clause on one line; a clause whose first word was lost (accepted when the number is
the one expected next); running print codes in the footer ("2116 BIS/07-4"); a ruled grid containing a figure caption is a drawing, not a table.

## Editions of referred standards
A newer edition of a referred standard always governs, even if the citing standard still names the old one (the two are rarely revised together).
The edition you upload is the one used; the Stage 3 banner and the requests table say when it is newer than the cited one, and warn when it is older.

## Usage meter
Owners see a "Database NN%" pill in the header (click for details): StdCheck's own Firestore reads, writes and deletes today against the free
allowance (50,000 / 20,000 / 20,000 a day, reset at midnight Pacific time). It counts only this server's calls; the Life app shares the same
allowance, so "Database limit reached" appears whenever Firestore refuses a call, whatever the counts. Code: `stdcheck/usage.py`, `/api/usage`.
