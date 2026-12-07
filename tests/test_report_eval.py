"""Evaluation C - test reports against the processed standard."""
import os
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
    doc, res, _ = run(tmp_path, product="1570 grade steel wire rope")
    assert row(doc, res, "3.1.2", "table")["compliance"] == "complies"          # 1700 and 1790 MPa both meet the 1570 MPa limit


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
    assert [h for h in head if h][3:] == ["Quantitative parameters (Evaluation A)", "Type of sentence (Evaluation B)", "Observations (Evaluation C)", "Compliance (Evaluation C)", "Test equipment: range, least count (Evaluation C)"]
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
