# Learnings from the Ocean Healthcare CTG review (December 2026)

A real review done by hand (with an assistant) that StdCheck should learn to do. Use this as the requirements source for
Evaluation C and the later "report coherence" work. Nothing here is specific to a cardiotocograph.

## The job

Main standard: IS 13450 Part 2 Sec 37:2019 (= IEC 60601-2-37:2007 + AMD1:2015), with Part 1 and other standards as referred ones.
Documents: lab test report (247 PDF pages, 120 numbered report pages), BIS report with an amendment, user manual, risk management
file (RMF), usability file, software validation, a probe photograph.
Three questions: (1) is the report coherent and conforming, (2) what did it leave out that the RMF must cover, (3) what must reach
the user manual. Then, on request: voltage and frequency of the tests against the declared ones, and a numbered discrepancy list
as `[Document] [Page] [Clause] ... description`.
Result: 13 findings (4 high), later 70 numbered discrepancies across 7 documents.

## What made the review slow or risky (fix these first)

1. **Page numbers.** One lab report has three page numbers (PDF page, the report's "n of 120", the standard's printed page), and
   the manual has two. Early references were wrong because filtered text lost the footers. Reading page by page and keeping a
   page map fixed it. -> Every extracted row must carry `pdf_page` and `printed_page`, and exports must show both.
2. **Documents arrived one by one**, and each changed earlier findings (the "risk management file" was a one-page extract, then
   the user manual, then the software validation, then the full RMF). -> A document checklist up front (below).
3. **Long tables lost structure** in plain text (clause | requirement | result | verdict). -> Parse the test-report table
   (clause, requirement, remark, verdict P / N/A / N/E / Fail) as rows, with the page.
4. **Same fact in many places** (rated input, battery, service life, intended use, model name, functions). Contradictions were
   found by eye. -> Extract declared parameters from every document into one table and flag disagreements.
5. **Own-knowledge claims** (for example IEC 60601-1-2 test levels) were mixed with facts from the files. -> Keep a separate
   "from outside the supplied documents" flag on every finding and show it in the export.

## Document checklist to ask for at the start

Lab test report (all parts, both sections if there are two) · BIS report and every amendment · user manual (current revision) ·
**complete** risk management file · usability file with the summative report · software validation / IEC 62304 file · technical
description (the one the lab cites) · acoustic output measurements · EMC test report with levels and radiated results ·
label artwork · photographs of the applied part and its construction · list of accessories and options (wireless, network, printer).

## Checks that found real problems (turn each into a rule)

**Inside the test report**
- A summary line "not evaluated" (N/E) next to passing clause verdicts or a conclusion that all parameters comply.
- A clause marked N/A while another document shows the feature exists (alarms, network port, defibrillation).
- Rows for the same requirement that disagree (reporting table number, exemption wording, "refer to RMF" vs "in the manual").
- "Refer to the risk management file" with no paragraph number or revision (about 80 rows in one report).
- Pass verdicts with no measured value, no mode, no duration, no uncertainty.
- Standard editions mixed within one report (60601-1-2 2007 vs 2014+AMD1; ISO 14971 2007 vs 2019).
- Typos in document numbers ("OHC/RM/CTG/181", "ISO 14791").

**Test conditions against declared ratings**
- Rated voltage range: tests should include the limits (-10 % and +10 %), at both rated frequencies when 50/60 Hz is declared.
- Which tests really used both 50 and 60 Hz (only input power and leakage did here, while a clause said "tested at 50 and 60 Hz").
- Ambient during heating tests against the declared operating range (23 degC tested, 40 degC declared, no correction).
- Battery voltage and capacity tested against the manual.
- Declared working frequency of an ultrasound probe against anything measured (it was only a declared value).

**Acoustic output (Sec 37 clause 201.12.4.2 and 201.7.9.3.101)**
- Exemption needs: output beam area power below 20 mW/cm2, Ispta below 100 mW/cm2, working frequency below 10.5 MHz, aperture
  below 1.25 cm2 (Note 1); Note 2 shortcut needs pr below 1 MPa and frequency above 1.0 MHz (1.0 MHz exactly does not qualify).
- Check the aperture against the probe construction (a nine-element probe with "aperture phi 1.2" is suspect).
- The manual must carry the declaration; the report must not point to the RMF for it.

**Risk management file**
- Hazard list and control list that do not share identifiers; duplicate hazards; blank rows; "non-compliance" as a hazard name.
- A verification column that cites the same single test report for every control.
- Identical residual risk scores for every row.
- Controls for features the product does not have (TI/MI display on a fixed-output monitor), which means a template carried over.
- Severity or probability tables that are copies of each other; acceptability only as colours.
- Missing hazards for functions found in other documents (twin probes, stimulator, network, software update, extra parameters).
- A risk report written as "shall be developed".

**Software validation**
- Standard editions older than the ones the lab certifies; a risk scale different from the RMF.
- "Class B" with no reasoning; no architecture, unit tests, SOUP list, configuration or problem handling although the lab report
  passes 62304 clauses by reference to this file.
- Network, update and extra parameters in the software file but "no IT network" in the lab report.
- Test dates after the document date; same person tests and compiles; "Pass" without values; no build identifier.

**User manual (what must reach it)**
- Acoustic output declaration and exemption statement in the required words; EMC declaration with the levels the lab really
  tested (a manual declared radiated immunity that the lab never ran); contradictions inside the manual (cleaning, defibrillation
  symbols, alarm defaults); accuracy and range figures; every function the unit has; power and battery data equal to the tested sample.

## Output formats that worked

- Findings table: number, severity, finding, where (document, page, clause), what to ask for.
- Discrepancy list: `n. [Document name/number] [Page] [Clause] ... description`, grouped by document, with a convention line
  explaining each page numbering.
- Three-part answer to the user's questions with a short "what holds up" paragraph so good evidence is not lost.
- Every reference given as "PDF p. x (R p. y)", never a bare page.

## Backlog for StdCheck (in order of value)

1. Page map on every document (pdf page, printed page, report page) and in every export.
2. Test-report table reader (clause, requirement, result, verdict) feeding Evaluation C, with N/E + P contradiction detection.
3. Cross-document parameter table (rating, battery, service life, intended use, names, functions, standard editions) with disagreement flags.
4. Test-condition check: declared ranges against the values used in each test table.
5. Discrepancy-list export in the format above (Word and Excel).
6. Rule packs per standard family: Sec 37 acoustic exemption calculator; 60601-1-2 edition detector; RMF structure checks; 62304 evidence checklist.
7. "Accompanying documents" extractor: every sentence of the standard that must reach the manual -> a Q3 checklist; every clause that cites
   the risk management file -> a Q2 checklist.
8. Document checklist screen at project start (the list above) showing what is still missing.
9. Optional: a photo attached to a project, described in words and tied to the clauses it touches (low priority).


## Audit-oriented Evaluation B / C (decided with the user)

- The app is meant to support an **audit**: desktop (documents, records, test reports) and physical (product, factory, line).
  Qualitative, quantitative and reference rows are desktop; manufacturing is physical; marking / packaging / supply is either or
  both (read per row from its wording: documents -> desktop, marks on the product -> physical); the rest need no compliance evaluation.
- Rows that did not fit the old 12 categories were mostly: "Clause N of the general standard applies, except as follows:",
  "Compliance is checked by ...", contents / index / bibliography lines, and imperative steps without "shall". They now have their own
  categories (applicability, verification, listing) or are read as instructions. "Unclear" is gone: it is a *check* flag.
- Test equipment is suggested only where an instrument is genuinely needed. Range = the value being checked, as written (510 MPa ->
  510 MPa; 10 mm +/- 0.01 mm -> 10 mm). Least count = the tolerance when there is one, otherwise the last decimal place of the value
  (510 -> 1). Least count and accuracy are the same thing here; equipment errors, calibration classes and wider "safe" ranges are
  deliberately not asked for (no extra compliance burden on the manufacturer).
- Testing-process instructions: today's product test reports almost never describe the test process, so a testing sentence is
  evaluated against the reports only for departures (23 C against 27 +/- 2 C -> not complies; matches -> complies); when the reports
  say nothing the row is "not applicable", not "not provided". Revisit when test reports become more uniform.
- "Compliance is checked by ..." rows (compliance check instructions) mostly point to a document (risk management file, technical
  file) or to a test of another standard (IEC 60529). Idea under consideration: prompt the user to upload the document that the row
  names so the row can be evaluated.

## Physical audit is not physical test; documents the requirements ask for (decided with the user)

- Every test is carried out by the laboratory and reported in the test report, so reading a test is a *desktop* audit. "Physical
  audit" is only for what a laboratory cannot see: the manufacturing process and the marking / packing of the product.
- Compliance-check instructions ("Compliance is checked by the test prescribed in IEC 60529 ...") are evaluated from the test report
  like any other row; they do not wait for extra documents. Only those that name a document ("... by inspection of the RISK
  MANAGEMENT FILE", "declared in the ACCOMPANYING DOCUMENTS") need that document.
- Before evaluating, the user is asked for the product specification and the manufacturer's declarations. After evaluating, the app
  lists the documents that rows still ask for (risk management file, accompanying documents, usability / technical / software file,
  declaration, specification) with the clauses, and the user can add them and evaluate again. A named document is evidence only for
  the rows that name it.

## Final evaluation (Evaluation C output) - decided with the user

- Two output columns only: **Observation** (one or two sentences with the essential facts and the reason, also for "not applicable")
  and **Compliance**: Complies, Not complies, Not applicable, Not provided, Not provided (<document name>), Product
  Specification/Declaration missing. "To be judged" remains only as a rare fallback when the rules cannot decide and no AI is set.
- Strict: values that disagree between reports, pass in one place and fail in another, declared / specified values that differ from
  the tested ones, a "pass" next to a value that fails its own limit, and a different model / type / product in different documents
  are findings, and a row cannot "comply" on evidence the documents contradict.
- When a specification or declaration is asked for, the user is shown the parameter (or the sentence itself) that has to be
  specified or declared, not just the name of the document.
