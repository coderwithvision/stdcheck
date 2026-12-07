"""Evaluation C - test reports against the processed standard."""
import os
import re
import copy
import pytest
from helpers import FX, stage1
from stdcheck import classify, exporters, objectify, report_eval as re_
from stdcheck.extract import extract_blocks

REPORT = """TEST REPORT No. 123
Product: Steel wire rope 1770 grade for lifting appliances
Length of rope supplied: 120 m
Specimens were kept for 10 hours at 23 +/- 2 degree Celsius and 65 +/- 5 percent relative humidity before testing.
| Test | Method | Result | Requirement | Remarks |
| Tensile strength | IS 1608 | 1700 MPa | 1770 MPa min | Pass |
| Wire diameter | IS 2062 | 2.1 mm | 2.0 mm | Pass |
Tensile strength of wire: 1790 MPa.
Breaking load determined as per IS 456 clause 8.2.
Coil marked with the manufacturer's name and the BIS mark.
"""


def run(tmp_path, report=REPORT, product="1770 grade steel wire rope", **kw):
    p = tmp_path / "rep.txt"
    p.write_text(report)
    blocks, _ = extract_blocks(str(p))
    doc = stage1()
    typed, quant = classify.classify_doc(doc), objectify.objectify_doc(doc)
    res, findings = re_.evaluate(doc, typed, quant, [{"id": "R1", "filename": "rep.txt", "blocks": blocks}], product=product, **kw)
    return doc, res, findings


def row(doc, res, clause, kind="sentence", contains=""):
    for r in doc["rows"]:
        if r["clause_no"] == clause and r["type"] == kind and contains in "".join(s["text"] for s in r.get("segments", [])):
            return res[r["uid"]]
    raise AssertionError(clause)


def test_value_that_meets_a_minimum_complies(tmp_path):
    doc, res, _ = run(tmp_path)
    r = row(doc, res, "1.2")
    assert r["compliance"] == "complies" and "120 m" in r["observations"][0]


def test_value_below_the_limit_and_a_wrong_pass_are_reported(tmp_path):
    doc, res, findings = run(tmp_path)
    t = row(doc, res, "3.1.2", "table")
    assert t["compliance"] == "not-complies"
    assert any("says 'pass'" in o for o in t["observations"])
    assert any(f["kind"] == "verdict" and "Tensile" in f["param"] for f in findings)


def test_the_grade_in_the_product_description_picks_the_limit(tmp_path):
    rep = REPORT.replace("| 1770 MPa min |", "| 1570 MPa min |").replace("Tensile strength of wire: 1790 MPa.\n", "")
    doc, res, _ = run(tmp_path, report=rep, product="1570 grade steel wire rope")
    assert row(doc, res, "3.1.2", "table")["compliance"] == "complies"          # 1700 MPa meets the 1570 MPa limit
    doc, res, _ = run(tmp_path, report=rep, product="1770 grade steel wire rope")
    assert row(doc, res, "3.1.2", "table")["compliance"] == "not-complies"      # ... and not the 1770 MPa limit


def test_values_that_both_meet_the_limit_but_disagree_do_not_comply(tmp_path):
    """Strict: a row cannot comply on evidence that the reports contradict (1700 MPa in the table, 1790 MPa in the text)."""
    doc, res, findings = run(tmp_path, report=REPORT.replace("| 1770 MPa min |", "| 1570 MPa min |"), product="1570 grade steel wire rope")
    r = row(doc, res, "3.1.2", "table")
    assert r["compliance"] == "not-complies" and r["observations"][0].startswith("Incoherent evidence")


def test_reports_that_disagree_are_flagged(tmp_path):
    _, _, findings = run(tmp_path)
    c = [f for f in findings if f["kind"] == "conflict"]
    assert c and "1700" in c[0]["text"] and "1790" in c[0]["text"]


def test_test_condition_outside_the_tolerance_does_not_comply(tmp_path):
    doc, res, _ = run(tmp_path)
    r = row(doc, res, "3.2.1")
    assert r["compliance"] == "not-complies" and "23 °C against 27" in r["observations"][0]


def test_requirement_never_mentioned_is_not_provided(tmp_path):
    doc, res, _ = run(tmp_path)
    assert row(doc, res, "4.2")["evaluated"] is False                           # a sampling rule is not evaluated for compliance
    assert row(doc, res, "3.1.1", contains="free from")["compliance"] == "not provided"


def test_wording_the_rules_cannot_judge_stays_open_with_the_report_lines(tmp_path):
    doc, res, _ = run(tmp_path)
    r = row(doc, res, "3.3.1", contains="marked")
    assert r["compliance"] is None and r["evidence"] and "marked" in r["evidence"][0]["text"]


def test_rows_that_need_no_evaluation_are_left_out_of_the_counts(tmp_path):
    doc, res, _ = run(tmp_path)
    s = re_.summarise(res)
    assert s["counts"]["not evaluated"] > 0
    scope = row(doc, res, "1.1", contains="covers")
    assert scope["evaluated"] is False


def test_units_are_converted(tmp_path):
    doc, res, _ = run(tmp_path, report="Length of rope supplied: 0.12 km\n")
    assert row(doc, res, "1.2")["compliance"] == "complies"
    doc, res, _ = run(tmp_path, report="Length of rope supplied: 12000 cm\n")
    assert row(doc, res, "1.2")["compliance"] == "complies"
    doc, res, _ = run(tmp_path, report="Length of rope supplied: 80 m\n")
    assert row(doc, res, "1.2")["compliance"] == "not-complies"


def test_ai_judges_only_what_the_rules_left_open(tmp_path):
    class P:
        calls = []

        def evaluate(self, text, kind, quantities, evidence, product):
            self.calls.append(text)
            return {"compliance": "not applicable", "observation": "stub reason"}
    p = P()
    doc, res, _ = run(tmp_path, provider=p, use_ai=True)
    assert p.calls and row(doc, res, "3.3.1", contains="marked")["compliance"] == "not applicable"
    assert row(doc, res, "1.2")["compliance"] == "complies"                      # decided by the numbers, not sent to the AI


def test_hand_set_rows_are_kept(tmp_path):
    doc, res, _ = run(tmp_path)
    uid = next(r["uid"] for r in doc["rows"] if r["clause_no"] == "4.2")
    res[uid] = {"compliance": "not applicable", "observations": ["lot rule applies to supply only"], "evidence": [], "checks": [], "source": "user", "edited": True, "evaluated": True}
    p = tmp_path / "rep.txt"
    blocks, _ = extract_blocks(str(p))
    typed, quant = classify.classify_doc(doc), objectify.objectify_doc(doc)
    again, _ = re_.evaluate(doc, typed, quant, [{"id": "R1", "filename": "rep.txt", "blocks": blocks}], keep=res)
    assert again[uid]["compliance"] == "not applicable"


def test_api_flow_and_export(tmp_path):
    import app as appmod
    import openpyxl
    c = appmod.app.test_client()
    pid = c.post("/api/projects", json={"name": "t"}).get_json()["id"]
    c.post(f"/api/p/{pid}/stage1", data={"file": open(os.path.join(FX, "master.txt"), "rb")}, content_type="multipart/form-data")
    c.post(f"/api/p/{pid}/stage2/apply")
    assert c.post(f"/api/p/{pid}/evalc/2/run", json={}).status_code == 400          # no report yet
    rep = tmp_path / "rep.txt"
    rep.write_text(REPORT)
    r = c.post(f"/api/p/{pid}/evalc/reports", data={"files": open(rep, "rb")}, content_type="multipart/form-data").get_json()
    assert r["reports"][0]["facts"] > 3
    c.put(f"/api/p/{pid}/evalc/product", json={"product": "1770 grade steel wire rope"})
    out = c.post(f"/api/p/{pid}/evalc/2/run", json={}).get_json()
    assert out["done"] and out["summary"]["counts"]["not-complies"] >= 1 and out["findings"]
    assert isinstance(out["equipment"], dict) and out["equipment"]                    # suggested test equipment per row
    uid = next(u for u, v in out["results"].items() if v["compliance"] == "not provided")
    assert c.put(f"/api/p/{pid}/evalc/2/row/{uid}", json={"compliance": "not applicable"}).status_code == 400       # reason required
    e = c.put(f"/api/p/{pid}/evalc/2/row/{uid}", json={"compliance": "not applicable", "observation": "not part of the product"}).get_json()
    assert e["row"]["compliance"] == "not applicable" and e["row"]["edited"]
    assert c.post(f"/api/p/{pid}/evalc/2/run", json={}).get_json()["results"][uid]["compliance"] == "not applicable"
    assert c.delete(f"/api/p/{pid}/evalc/2/row/{uid}").get_json()["row"]["compliance"] == "not provided"
    x = c.get(f"/api/p/{pid}/export/2/xlsx?eval=c")
    assert x.status_code == 200
    f = tmp_path / "c.xlsx"
    f.write_bytes(x.data)
    wb = openpyxl.load_workbook(f)
    head = next(r_ for r_ in wb.active.iter_rows(values_only=True) if r_ and r_[0] == "Sr. No.")
    assert [h for h in head if h][3:] == ["Quantitative parameters (Evaluation A)", "Type of sentence (Evaluation B)", "Observation (Evaluation C)", "Compliance (Evaluation C)", "Test equipment: range, least count (Evaluation C)"]
    assert "Report findings" in wb.sheetnames
    assert c.get(f"/api/p/{pid}/export/2/docx?eval=c").status_code == 200
    j = c.get(f"/api/p/{pid}/export/2/json?eval=c").get_json()
    assert any(r_.get("test_report_evaluation") for r_ in j["rows"]) and j["test_report_findings"]
    assert c.delete(f"/api/p/{pid}/evalc/reports/{r['reports'][0]['id']}").get_json()["reports"] == []


def test_test_process_not_described_in_the_reports_is_not_applicable(tmp_path):
    doc, res, _ = run(tmp_path, report="TEST REPORT\nTensile strength of wire: 1790 MPa.\n")
    r = row(doc, res, "3.2.1")                                     # conditioning at 27 +/- 2 C: the report says nothing about it
    assert r["compliance"] == "not applicable" and r["evaluated"] is True and "not required" in r["observations"][0]


def test_test_process_in_the_reports_that_matches_complies(tmp_path):
    doc, res, _ = run(tmp_path, report="TEST REPORT\nSpecimens were kept for 10 hours at 27 +/- 2 degree Celsius and 65 +/- 5 percent relative humidity before testing.\n")
    assert row(doc, res, "3.2.1")["compliance"] == "complies"


# ----------------------------------------------------------------------------- documents the requirements ask for
def mini_doc(*texts):
    rows = [{"uid": f"u{i}", "type": "sentence", "key": f"1.{i}", "clause_no": f"1.{i}", "kind": "clause", "lead_in": "", "segments": [{"text": t}]} for i, t in enumerate(texts, 1)]
    return {"rows": rows, "amendments": {}}


def run_mini(doc, reports):
    typed = classify.classify_doc(doc)
    return re_.evaluate(doc, typed, objectify.objectify_doc(doc), reports)[0], typed


def blocks_of(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return extract_blocks(str(p))[0]


RMF = "The risk management file for the transducer covers hazard analysis. Residual risk of burns is acceptable."


def test_test_based_compliance_check_is_judged_from_the_test_report_not_from_extra_documents(tmp_path):
    doc = mini_doc("Compliance is checked by the test prescribed in IEC 60529 for IPX7.")
    rep = {"id": "R1", "filename": "rep.txt", "kind": "test_report", "blocks": blocks_of(tmp_path, "rep.txt", "Ingress protection test IPX7 per IEC 60529: no water ingress, 30 min immersion.\n")}
    res, typed = run_mini(doc, [rep])
    assert typed["u1"]["category"] == "verification"
    r = res["u1"]
    assert r["evaluated"] is True and not r.get("missing") and r["evidence"]                   # the report lines are shown for judgement


def test_requirement_naming_a_document_waits_for_it_and_is_listed_as_pending(tmp_path):
    doc = mini_doc("Compliance is checked by inspection of the RISK MANAGEMENT FILE.", "Output limits shall be declared in the ACCOMPANYING DOCUMENTS.")
    rep = {"id": "R1", "filename": "rep.txt", "kind": "test_report", "blocks": blocks_of(tmp_path, "rep.txt", "Test report. Everything passed.\n")}
    res, _ = run_mini(doc, [rep])
    assert res["u1"]["compliance"] == "not provided doc" and res["u1"]["missing"] == ["risk_management_file"] and re_.label_of(res["u1"]) == "Not provided (Risk Management File)" and "Risk Management File" in res["u1"]["observations"][0]
    pend = re_.pending_documents(doc, res)
    assert {p["kind"] for p in pend} == {"risk_management_file", "accompanying_documents"} and all(p["count"] == 1 for p in pend)


def test_supplying_the_document_moves_the_row_out_of_pending(tmp_path):
    doc = mini_doc("Compliance is checked by inspection of the RISK MANAGEMENT FILE.")
    reps = [{"id": "R1", "filename": "rep.txt", "kind": "test_report", "blocks": blocks_of(tmp_path, "rep.txt", "Test report. Everything passed.\n")},
            {"id": "R2", "filename": "rmf.txt", "kind": "risk_management_file", "blocks": blocks_of(tmp_path, "rmf.txt", RMF + "\n")}]
    res, _ = run_mini(doc, reps)
    assert not res["u1"]["missing"] and res["u1"]["needs"] == ["risk_management_file"]
    assert res["u1"]["evidence"] and res["u1"]["evidence"][0]["file"] == "rmf.txt"
    assert re_.pending_documents(doc, res) == []


def test_a_risk_management_file_is_not_evidence_for_rows_that_do_not_name_it(tmp_path):
    doc = mini_doc("The risk of burns shall be below 5.")
    reps = [{"id": "R2", "filename": "rmf.txt", "kind": "risk_management_file", "blocks": blocks_of(tmp_path, "rmf.txt", RMF + "\n")}]
    res, _ = run_mini(doc, reps)
    assert not res["u1"]["evidence"]


def test_api_documents_are_uploaded_with_a_kind_and_the_page_keeps_its_results(tmp_path):
    import app as appmod
    c = appmod.app.test_client()
    pid = c.post("/api/projects", json={"name": "t"}).get_json()["id"]
    c.post(f"/api/p/{pid}/stage1", data={"file": open(os.path.join(FX, "master.txt"), "rb")}, content_type="multipart/form-data")
    c.post(f"/api/p/{pid}/stage2/apply")
    rep = tmp_path / "rep.txt"
    rep.write_text(REPORT)
    bad = c.post(f"/api/p/{pid}/evalc/reports", data={"files": open(rep, "rb"), "kind": "nonsense"}, content_type="multipart/form-data")
    assert bad.status_code == 400
    r = c.post(f"/api/p/{pid}/evalc/reports", data={"files": open(rep, "rb")}, content_type="multipart/form-data").get_json()
    assert r["reports"][0]["kind"] == "test_report" and {"specification", "declaration", "risk_management_file"} <= {k["key"] for k in r["kinds"]}
    out = c.post(f"/api/p/{pid}/evalc/2/run", json={}).get_json()
    assert out["done"] and isinstance(out["pending"], list)
    spec = tmp_path / "spec.txt"
    spec.write_text("Product specification: 1770 grade steel wire rope, nominal diameter 2.0 mm.\n")
    r2 = c.post(f"/api/p/{pid}/evalc/reports?stage=2", data={"files": open(spec, "rb"), "kind": "specification"}, content_type="multipart/form-data").get_json()
    assert r2["done"] and [x["kind"] for x in r2["reports"]] == ["test_report", "specification"]       # results are still there after an upload


# ----------------------------------------------------------------------------- final evaluation: strict, two output columns
def _rep(tmp_path, name, text, kind="test_report", rid="R"):
    return {"id": rid + name, "filename": name, "kind": kind, "blocks": blocks_of(tmp_path, name, text)}


def test_declaration_missing_asks_for_the_exact_parameter_and_the_sentence(tmp_path):
    doc = mini_doc("The maximum surface temperature specified by the MANUFACTURER shall not exceed 43 °C.")
    res, _ = run_mini(doc, [_rep(tmp_path, "rep.txt", "Test report. Nothing else.\n")])
    r = res["u1"]
    assert r["compliance"] == "spec-missing" and re_.label_of(r) == "Product Specification/Declaration missing"
    assert r["ask"]["sentence"].startswith("The maximum surface temperature") and r["ask"]["parameters"]
    pend = re_.pending_documents(doc, res)
    assert pend[0]["kind"] == "specification" and pend[0]["items"][0]["sentence"] == r["ask"]["sentence"] and pend[0]["items"][0]["parameters"]


def test_parameter_phrase_is_taken_from_the_wording_when_there_is_no_number():
    assert re_.ask_parameters("The ingress protection class specified by the MANUFACTURER shall be marked.") == ["ingress protection class"]
    assert re_.ask_parameters("The MANUFACTURER shall declare the maximum output of the transducer.") == ["maximum output of the transducer"]
    assert re_.ask_parameters("Output limits shall be declared.") == ["Output limits"]


def test_supplied_specification_that_is_silent_gives_not_provided_with_its_name(tmp_path):
    doc = mini_doc("The maximum surface temperature specified by the MANUFACTURER shall not exceed 43 °C.")
    res, _ = run_mini(doc, [_rep(tmp_path, "rep.txt", "Test report.\n"), _rep(tmp_path, "spec.txt", "Product specification: colour grey.\n", kind="specification")])
    r = res["u1"]
    assert r["compliance"] == "not provided doc" and re_.label_of(r) == "Not provided (Product specification)" and "does not mention" in r["observations"][0]
    assert re_.pending_documents(doc, res) == []                        # nothing is waiting for the user: the document was supplied


def test_declared_value_that_differs_from_the_tested_one_is_a_finding_and_fails_the_row(tmp_path):
    doc = mini_doc("The rated output voltage shall be 12 V ± 1 V.")
    reps = [_rep(tmp_path, "rep.txt", "Rated output voltage: 11.5 V.\n"), _rep(tmp_path, "decl.txt", "Rated output voltage: 24 V.\n", kind="declaration")]
    typed = classify.classify_doc(doc)
    res, findings = re_.evaluate(doc, typed, objectify.objectify_doc(doc), reps)
    assert any(f["kind"] == "declared" and "declaration" in f["text"] for f in findings)
    assert res["u1"]["compliance"] == "not-complies"                       # the declared 24 V fails the 12 V ± 1 V requirement as well


def test_different_product_identity_in_two_documents_is_a_finding(tmp_path):
    doc = mini_doc("The product shall be marked.")
    reps = [_rep(tmp_path, "a.txt", "Model: UX-200 transducer\nTested ok.\n"), _rep(tmp_path, "b.txt", "Model: Zeta Probe 9000\nTested ok.\n")]
    typed = classify.classify_doc(doc)
    _, findings = re_.evaluate(doc, typed, objectify.objectify_doc(doc), reps)
    assert any(f["kind"] == "identity" and "UX-200" in f["text"] and "Zeta" in f["text"] for f in findings)


def test_pass_in_one_report_and_fail_in_another_is_a_finding():
    facts = [
        {"role": "result", "value": 10.0, "param": "Leakage current", "unit": "mA", "verdict": "pass", "file": "a.txt", "where": "block 1", "shown": "10 mA", "kind": "test_report"},
        {"role": "result", "value": 10.0, "param": "Leakage current", "unit": "mA", "verdict": "fail", "file": "b.txt", "where": "block 2", "shown": "10 mA", "kind": "test_report"},
    ]
    assert [f["kind"] for f in re_._report_findings(facts)] == ["verdict-conflict"]


def test_a_requirement_the_report_records_as_failed_or_passed_without_numbers(tmp_path):
    doc = mini_doc("The enclosure shall be free from sharp edges.", "The labelling shall be legible.")
    rep = _rep(tmp_path, "rep.txt", "Enclosure sharp edges inspection: failed, burrs found on the rim.\nLabelling legibility check: satisfactory.\n")
    res, _ = run_mini(doc, [rep])
    assert res["u1"]["compliance"] == "not-complies" and "records a failure" in res["u1"]["observations"][0]
    assert res["u2"]["compliance"] == "complies" and "satisfactory" in res["u2"]["observations"][0]


def test_observation_column_is_one_or_two_sentences_with_the_key_facts(tmp_path):
    doc, res, _ = run(tmp_path)
    dec = re_.decorate(res)
    for uid, r in dec.items():
        if r.get("evaluated", True):
            assert len(re.findall(r"[.!?…](?:\s|$)", r["summary"])) <= 4 and len(r["summary"]) <= 420
    t = next(v for v in dec.values() if v["compliance"] == "not-complies" and "Does not meet" in " ".join(v["observations"]))
    assert "MPa" in t["summary"] and "(rep.txt" in t["summary"]


def test_every_compliance_value_has_a_label_and_the_summary_counts_them():
    for k in re_.ALL_VALUES:
        assert re_.LABEL[k]
    c = re_.summarise({"a": {"compliance": "not provided doc", "evaluated": True}, "b": {"compliance": "spec-missing", "evaluated": True}})["counts"]
    assert c["not provided doc"] == 1 and c["spec-missing"] == 1


def test_identity_is_found_inside_running_text_too(tmp_path):
    doc = mini_doc("The product shall be marked.")
    reps = [_rep(tmp_path, "spec.txt", "Product specification\nModel: UX-200 transducer\nColour: grey\n", kind="specification"),
            _rep(tmp_path, "rep.txt", "TEST REPORT\nModel: Zeta 9000 transducer\nSurface temperature: 41 C\n")]
    _, findings = re_.evaluate(doc, classify.classify_doc(doc), objectify.objectify_doc(doc), reps)
    assert any(f["kind"] == "identity" for f in findings)


def test_values_for_named_different_specimens_are_not_a_conflict(tmp_path):
    doc = mini_doc("The wire diameter shall be 2.0 mm ± 0.2 mm.")
    reps = [_rep(tmp_path, "a.txt", "| Specimen | Wire diameter |\n| Sample 1 | 2.1 mm |\n"),
            _rep(tmp_path, "b.txt", "Sample 2 wire diameter: 1.9 mm.\n")]
    _, findings = re_.evaluate(doc, classify.classify_doc(doc), objectify.objectify_doc(doc), reps)
    assert not any(f["kind"] == "conflict" for f in findings)


def test_the_same_parameter_with_different_values_and_no_specimen_named_is_a_contradiction(tmp_path):
    doc = mini_doc("The wire diameter shall be 2.0 mm ± 0.2 mm.")
    reps = [_rep(tmp_path, "a.txt", "Wire diameter: 2.1 mm.\n"), _rep(tmp_path, "b.txt", "Wire diameter: 1.9 mm.\n")]
    res, findings = re_.evaluate(doc, classify.classify_doc(doc), objectify.objectify_doc(doc), reps)
    c = [f for f in findings if f["kind"] == "conflict"]
    assert c and "Neither place names a specimen" in c[0]["text"] and "ignore" not in c[0]["text"]
    assert res["u1"]["compliance"] == "not-complies"


def test_only_one_place_naming_the_specimen_is_still_a_contradiction(tmp_path):
    doc = mini_doc("The wire diameter shall be 2.0 mm ± 0.2 mm.")
    reps = [_rep(tmp_path, "a.txt", "Sample 1 wire diameter: 2.1 mm.\n"), _rep(tmp_path, "b.txt", "Wire diameter: 1.9 mm.\n")]
    _, findings = re_.evaluate(doc, classify.classify_doc(doc), objectify.objectify_doc(doc), reps)
    assert any("cannot be told apart" in f["text"] for f in findings)
