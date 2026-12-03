"""Evaluation A - objectification: numbers, units, tolerances and limits, sentence-wise."""
import os

import pytest

from helpers import FX, amendments, stage1, text
from stdcheck import objectify as ob
from stdcheck.engine import apply_amendments


def shown(sentence, ctx=""):
    return [ob.finish(q)["display"] for q in ob.extract_quantities(sentence, ctx)[0]]


def test_spec_example_sentence():
    s = ("keep for 10 hours at 27+-0.5 degree celsius and 65+-5% relative humidity and the tensile strength "
         "should not be less than 500MPa")
    assert shown(s) == ["Time – 10 h", "Temperature – 27 ± 0.5 °C", "Relative Humidity – 65 ± 5 %", "Tensile Strength – 500 MPa min"]


@pytest.mark.parametrize("sentence,expected", [
    ("The thickness shall be 6 mm ± 0.5 mm.", ["Thickness – 6 ± 0.5 mm"]),
    ("The cover shall be between 20 and 40 mm.", ["Cover – 20 – 40 mm"]),
    ("Water absorption shall not exceed 5 percent by mass.", ["Water Absorption – 5 % by mass max"]),
    ("The concrete shall have a minimum compressive strength of 25 N/mm2 at 28 days.", ["Compressive Strength – 25 N/mm²", "Time – 28 days"]),
    ("The pH shall be 6.5 to 8.5.", ["pH – 6.5 – 8.5"]),
    ("Size 100 x 200 x 60 mm.", ["Size – 100 × 200 × 60 mm"]),
    ("Immersed in a 0,9 % saline solution.", ["Percentage – 0.9 %"]),
    ("Weighed to the nearest 0.01 N.", ["Resolution – 0.01 N"]),
    ("The load shall be applied at a rate of 15 ± 3 MPa/min.", ["Rate – 15 ± 3 MPa/min"]),
    ("The balance shall read to an accuracy of 0.000 1 N.", ["Accuracy – 0.0001 N"]),
    ("Test at least 24 h after casting.", ["Time – 24 h min"]),
])
def test_quantity_forms(sentence, expected):
    assert shown(sentence) == expected


def test_clause_table_and_standard_numbers_are_not_quantities():
    s = "As per Table 2, clause 5.3.1 and IS 456 : 2000 (Part 3), the procedure given in 8 shall be followed (see Fig. 4 and Annex B)."
    qs, left = ob.extract_quantities(s)
    assert qs == [] and left == []


def test_counts_need_digits_and_a_counted_noun():
    assert shown("Three specimens shall be tested.") == []
    assert shown("Test 3 specimens.") == ["Number of specimens – 3 nos"]


def test_table_quantities_use_header_units_and_row_labels():
    content = {"rows": [["Grade", "Compressive strength, MPa, Min", "Thickness (mm)"], ["M 30", "30", "50"], ["M 40", "40", "80 ± 3"]],
               "notes": [{"label": "Note 1", "text": "Values apply at 27 ± 2 °C."}]}
    got = [q["display"] for q in ob.table_quantities(content)]
    assert "M 30: Compressive Strength – 30 MPa min" in got and "M 40: Thickness – 80 ± 3 mm" in got
    assert "Note 1: Temperature – 27 ± 2 °C" in got


def test_row_objectification_ignores_deleted_text_and_marks_amendment_text():
    d = apply_amendments(stage1(), amendments())
    res = ob.objectify_doc(d)
    assert res and set(res) <= {r["uid"] for r in d["rows"]}
    added = [(r, v) for r in d["rows"] for v in [res.get(r["uid"])] if v and any(q.get("added_by") for q in v["quantities"])]
    for r, v in added:
        assert any(s.get("added_by") for s in r["segments"])
    for r in d["rows"]:
        if r["type"] == "sentence" and res.get(r["uid"]):
            gone = "".join(s["text"] for s in r["segments"] if s["deleted_by"])
            for q in res[r["uid"]]["quantities"]:
                assert not gone or q["text"] not in gone or q["text"] in text(r)


def test_uncertain_sentences_go_to_the_ai_fallback_and_user_edits_survive():
    class Stub:
        def objectify(self, t, ctx=""):
            return [{"name": "Mechanical Index", "value": "1.0", "unit": "", "limit": "max"}]
    row = {"uid": "x", "type": "sentence", "clause_no": "1", "lead_in": "", "segments": [
        {"text": "The mechanical index shall not exceed 1,0 in any mode.", "added_by": None, "deleted_by": None}]}
    plain = ob.objectify_row(row)
    assert plain["uncertain"] and plain["quantities"] == []
    ai = ob.objectify_row(row, Stub(), True)
    assert ai["source"] == "ai" and ai["quantities"][0]["display"] == "Mechanical Index – 1.0 max"
    kept = ob.objectify_doc({"rows": [row]}, keep={"x": {"quantities": [], "edited": True, "source": "user"}})
    assert kept["x"]["edited"]


def test_api_run_edit_and_export(tmp_path):
    import app as appmod
    import openpyxl
    c = appmod.app.test_client()
    pid = c.post("/api/projects", json={"name": "t"}).get_json()["id"]
    c.post(f"/api/p/{pid}/stage1", data={"file": open(os.path.join(FX, "master.txt"), "rb")}, content_type="multipart/form-data")
    assert c.post(f"/api/p/{pid}/stage2/apply").status_code == 200
    assert c.get(f"/api/p/{pid}/evala/2").get_json()["done"] is False
    r = c.post(f"/api/p/{pid}/evala/2/run", json={}).get_json()
    assert r["ok"] and r["summary"]["quantities"] > 0
    uid = next(u for u, v in r["results"].items() if v["quantities"])
    e = c.put(f"/api/p/{pid}/evala/2/row/{uid}", json={"quantities": [{"name": "Test Value", "value": "7", "unit": "mm", "limit": "max"}]}).get_json()
    assert e["row"]["quantities"][0]["display"] == "Test Value – 7 mm max" and e["row"]["edited"]
    again = c.post(f"/api/p/{pid}/evala/2/run", json={}).get_json()
    assert again["results"][uid]["quantities"][0]["name"] == "Test Value"            # edit kept on re-run
    assert c.delete(f"/api/p/{pid}/evala/2/row/{uid}").get_json()["row"]["source"] == "rules"
    x = c.get(f"/api/p/{pid}/export/2/xlsx?eval=a")
    assert x.status_code == 200
    p = tmp_path / "e.xlsx"
    p.write_bytes(x.data)
    ws = openpyxl.load_workbook(p).active
    heads = [c_.value for row in ws.iter_rows(min_row=1, max_row=12) for c_ in row if c_.value and "Quantitative" in str(c_.value)]
    assert heads
    assert c.get(f"/api/p/{pid}/export/2/docx?eval=a").status_code == 200
    j = c.get(f"/api/p/{pid}/export/2/json?eval=a").get_json()
    assert any(r_.get("quantities") for r_ in j["rows"])
