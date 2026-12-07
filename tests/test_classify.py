"""Evaluation B - type of sentence."""
import os
import pytest
from helpers import FX, stage1, text
from stdcheck import classify as cl, exporters, objectify


def kind(sentence, ctx="", **kw):
    return cl.classify_text(sentence, ctx, **kw)["category"]


@pytest.mark.parametrize("sentence,ctx,expected", [
    # the examples given in the brief
    ("There shall be no defects on the surface of the product.", "", "qualitative"),
    ("The tensile strength shall be at least 510 MPa.", "", "quantitative"),
    ("The sample shall be conditioned at 27 deg celsius and 65% humidity for 48 hours.", "", "testing"),
    ("The product shall be heat treated at 480 deg celsius for 6 hours.", "", "manufacturing"),
    ("The sample should be kept at room temperature for 24h before testing.", "", "optional"),
    ("The plan area is defined as the top surface area when measured with vernier calipers.", "", "definition"),
    ("This standard covers electrical wires used for household purposes having cross-section area upto 1.50 sqmm.", "", "scope"),
    ("The values given in this table are for guidance only.", "", "informative"),
    # further shapes met in Indian Standards
    ("The wire shall be free from visible defects, e.g. cracks and rust.", "", "qualitative"),
    ("The cement shall conform to IS 269.", "", "reference"),
    ("Each coil shall be marked with the manufacturer's name.", "marking", "marking"),
    ("Cement shall be packed in jute sacking bags.", "", "marking"),
    ("The manufacturer shall furnish a certificate indicating the alkali content, if requested.", "", "marking"),
    ("Representative samples of the cement shall be drawn as per IS 3535.", "sampling", "sampling"),
    ("The lot shall be considered as conforming to the requirements if all the test results satisfy the limits.", "", "sampling"),
    ("The fineness of cement shall not be less than 225 m2/kg when tested by Blaine air permeability method.", "", "quantitative"),
    ("Compressive strength shall be determined as described in IS 4031 (Part 6).", "", "testing"),
    ("The cement shall be manufactured by intimately mixing calcareous and argillaceous materials and burning them.", "", "manufacturing"),
    ("It does not cover ropes for mine hoists.", "scope", "scope"),
    ("Specimens shall be kept for 10 hours at 27 +/- 0.5 degree celsius and 65 +/- 5 percent relative humidity.", "", "testing"),
    ("The thickness of the coating shall be 6 mm ± 0.5 mm.", "", "quantitative"),
    ("The tensile strength of the wire shall be as given in Table 1.", "", "quantitative"),
    ("The wire may be galvanized if agreed between the purchaser and the manufacturer.", "", "optional"),
    ("IS 456 : 2000 Plain and reinforced concrete - Code of practice", "references", "listing"),
])
def test_categories(sentence, ctx, expected):
    assert kind(sentence, ctx) == expected


def test_optional_needs_no_mandatory_term():
    r = cl.classify_text("The sample should be kept at room temperature, but the load shall be applied at 2 mm/min.")
    assert r["category"] != "optional" and r["optional_wording"]


def test_notes_are_informative_unless_they_state_a_requirement():
    assert kind("The values are for uncoated wire.", kind="note") == "informative"
    assert kind("NOTE — The tensile strength shall be at least 500 MPa.") == "quantitative"


def test_list_items_are_read_with_their_lead_in():
    r = cl.classify_text("wire diameter;", kind="list", lead_in="Tests shall be carried out on the following:")
    assert r["category"] == "testing"


def test_garbled_scan_text_is_flagged_not_guessed():
    r = cl.classify_text("p¹u⁰r^.c⁴ h^Was^he^er ns oc r^ee^mq^euiⁿr^te s^i,^s p^iaⁿc^tk^eiⁿn^dg^e")
    assert r["category"] == "informative" and r["review"] and "garbled" in r["reasons"][0]


def test_every_category_has_a_label_group_and_help():
    for c in cl.CATEGORIES:
        assert c[0] in cl.CAT and c[1] and c[2] and c[4]


def test_document_classification_follows_headings_tables_and_figures():
    doc = stage1()
    res = cl.classify_doc(doc)
    by = {r["clause_no"]: res[r["uid"]]["category"] for r in doc["rows"] if r["uid"] in res and r["type"] in ("heading", "sentence")}
    assert by["1"] == "heading"
    assert by["1.1"] == "scope"
    assert by["3.2.1"] == "testing"
    assert by["3.3.1"] == "marking"
    assert by["4.1"] == "sampling"
    tab = next(r for r in doc["rows"] if r["type"] == "table" and r["clause_no"] == "3.1.2")
    assert res[tab["uid"]]["category"] == "quantitative"
    fig = next(r for r in doc["rows"] if r["type"] == "figure")
    assert res[fig["uid"]]["category"] in ("testing", "informative")
    s = cl.summarise(res, doc)
    assert s["classified"] == len(res) and sum(s["counts"].values()) == len(res)


def test_hand_set_rows_survive_a_rerun():
    doc = stage1()
    res = cl.classify_doc(doc)
    uid = next(r["uid"] for r in doc["rows"] if r["clause_no"] == "1.2")
    res[uid] = cl.set_by_hand("optional")
    again = cl.classify_doc(doc, keep=res)
    assert again[uid]["category"] == "optional" and again[uid]["edited"]


def test_ai_is_asked_only_about_unsure_rows():
    class P:
        calls = []

        def classify(self, text, ctx, lead_in):
            self.calls.append(text)
            return {"category": "manufacturing", "reason": "stub"}
    doc = stage1()
    p = P()
    res = cl.classify_doc(doc, provider=p, use_ai=True)
    unsure = sum(1 for r in doc["rows"] if r["type"] == "sentence" and r["uid"] in (u := cl.classify_doc(doc)) and u[r["uid"]]["review"])
    assert len(p.calls) == unsure
    assert all(v["source"] == "ai" for v in res.values() if v["reasons"] == ["stub"])
    assert not any(v["review"] for v in res.values() if v["source"] == "ai")


def test_export_carries_the_type_column(tmp_path):
    doc = stage1()
    doc["objectified"] = objectify.objectify_doc(doc)
    doc["typed"] = cl.classify_doc(doc)
    import copy
    exporters.to_xlsx(copy.deepcopy(doc), str(tmp_path / "x.xlsx"))
    exporters.to_docx(copy.deepcopy(doc), str(tmp_path / "x.docx"))
    from openpyxl import load_workbook
    ws = load_workbook(tmp_path / "x.xlsx").active
    head = next(r for r in ws.iter_rows(values_only=True) if r and r[0] == "Sr. No.")
    assert head[3].startswith("Quantitative parameters") and head[4].startswith("Type of sentence")
    col = [r[4] for r in ws.iter_rows(values_only=True) if r[1] == "1.1"]
    assert col and "Scope" in col[0]
    j = copy.deepcopy(doc)
    exporters.to_json(j, str(tmp_path / "x.json"))
    import json
    rows = json.load(open(tmp_path / "x.json"))["rows"]
    assert any(r.get("sentence_type", {}).get("category") == "scope" for r in rows)
    only = copy.deepcopy(doc)
    only.pop("objectified")
    exporters.to_xlsx(only, str(tmp_path / "y.xlsx"))
    ws = load_workbook(tmp_path / "y.xlsx").active
    head = next(r for r in ws.iter_rows(values_only=True) if r and r[0] == "Sr. No.")
    assert head[3].startswith("Type of sentence")


def test_api_run_change_and_export(tmp_path):
    import app as appmod
    import openpyxl
    c = appmod.app.test_client()
    pid = c.post("/api/projects", json={"name": "t"}).get_json()["id"]
    c.post(f"/api/p/{pid}/stage1", data={"file": open(os.path.join(FX, "master.txt"), "rb")}, content_type="multipart/form-data")
    assert c.post(f"/api/p/{pid}/stage2/apply").status_code == 200
    g = c.get(f"/api/p/{pid}/evalb/2").get_json()
    assert g["done"] is False and len(g["categories"]) == len(cl.CATEGORIES)
    r = c.post(f"/api/p/{pid}/evalb/2/run", json={}).get_json()
    assert r["ok"] and r["summary"]["counts"]["scope"] >= 1
    uid = next(u for u, v in r["results"].items() if v["category"] == "scope")
    assert c.put(f"/api/p/{pid}/evalb/2/row/{uid}", json={"category": "nonsense"}).status_code == 400
    e = c.put(f"/api/p/{pid}/evalb/2/row/{uid}", json={"category": "informative"}).get_json()
    assert e["row"]["category"] == "informative" and e["row"]["edited"]
    again = c.post(f"/api/p/{pid}/evalb/2/run", json={}).get_json()
    assert again["results"][uid]["category"] == "informative"                  # kept on re-run
    assert c.delete(f"/api/p/{pid}/evalb/2/row/{uid}").get_json()["row"]["category"] == "scope"
    # Evaluation B's column is added to Evaluation A's when A has been run
    c.post(f"/api/p/{pid}/evala/2/run", json={})
    x = c.get(f"/api/p/{pid}/export/2/xlsx?eval=b")
    assert x.status_code == 200
    p = tmp_path / "b.xlsx"
    p.write_bytes(x.data)
    ws = openpyxl.load_workbook(p).active
    head = next(r_ for r_ in ws.iter_rows(values_only=True) if r_ and r_[0] == "Sr. No.")
    assert head[3].startswith("Quantitative") and head[4].startswith("Type of sentence")
    assert c.get(f"/api/p/{pid}/export/2/docx?eval=b").status_code == 200
    j = c.get(f"/api/p/{pid}/export/2/json?eval=b").get_json()
    assert any(r_.get("sentence_type") for r_ in j["rows"])


# ----------------------------------------------------------------------------- audit tags, new categories, no 'unclear'
def test_there_is_no_unclear_category_and_rows_without_text_are_not_classified():
    assert "unclear" not in cl.CAT
    r = cl.classify_text("")
    assert r["category"] == "informative" and r["review"]


@pytest.mark.parametrize("text,expected", [
    ("Clause 12 of the general standard applies, except as follows:", "applicability"),
    ("Addition:", "applicability"),
    ("Compliance is checked by inspection of the RISK MANAGEMENT FILE.", "verification"),
    ("Compliance is checked by the test prescribed in IEC 60529 for IPX7.", "verification"),
    ("IEC 62359:2010, 3.13 BONE THERMAL INDEX ................................................", "listing"),
    ("CARSTENSEN, EL.", "listing"),
    ("Mix all components listed in the table and degas at laboratory temperature.", "testing"),
])
def test_new_categories(text, expected):
    ctx = "annex dd | method of test" if expected == "testing" else ""
    assert kind(text, ctx) == expected


def test_replacement_prefix_is_ignored_when_reading_the_clause():
    r = cl.classify_text("Replacement: The surface temperature shall not exceed 43 °C.")
    assert r["category"] == "quantitative"


def test_audit_follows_the_category():
    assert cl.classify_text("The surface shall be free from cracks.")["audit"] == "desktop"
    assert cl.classify_text("The tensile strength shall be at least 510 MPa.")["audit"] == "desktop"
    assert cl.classify_text("The wire shall be heat treated and cold drawn.")["audit"] == "physical"
    assert cl.classify_text("Each pack shall be marked with the manufacturer's name and legible batch number.")["audit"] in ("physical", "both")
    assert cl.classify_text("The instructions for use shall be supplied with the accompanying documents.")["audit"] == "desktop"
    assert cl.classify_text("Sampling shall be done as per IS 3535.", ctx="sampling")["audit"] == "none"


def test_compliance_check_instructions_are_desktop_whatever_they_point_to():
    """Every test is done and reported by the laboratory, so reading it is a desktop audit."""
    assert cl.classify_text("Compliance is checked by inspection of the RISK MANAGEMENT FILE.")["audit"] == "desktop"
    assert cl.classify_text("Compliance is checked by the test of 201.11.")["audit"] == "desktop"
    assert cl.CAT["verification"]["needs_evaluation"]


def test_documents_a_requirement_points_to():
    d = cl.documents_needed
    assert d("Compliance is checked by inspection of the RISK MANAGEMENT FILE.") == ["risk_management_file"]
    assert d("Output limits shall be declared in the ACCOMPANYING DOCUMENTS.") == ["accompanying_documents"]       # not a separate declaration
    assert d("The MANUFACTURER shall declare the accuracy.") == ["declaration"]
    assert d("The temperature specified by the MANUFACTURER shall not exceed 43 °C.") == ["specification"]
    assert d("Compliance is checked by the test prescribed in IEC 60529 for IPX7.") == []                          # a test: judged from the test report
    assert d("A usability engineering file shall be kept.", "sampling") == []


def test_sampling_and_testing_are_not_evaluated_for_compliance_in_eval_b():
    assert not cl.CAT["sampling"]["needs_evaluation"] and not cl.CAT["testing"]["needs_evaluation"]
    assert {k for k, v in cl.CAT.items() if v["needs_evaluation"]} == {"qualitative", "quantitative", "reference", "marking", "manufacturing", "verification"}


def test_results_saved_with_unclear_are_upgraded():
    old = {"a": {"category": "unclear", "label": "Unclear - needs review", "group": "Unclear", "needs_evaluation": False, "confidence": "low", "review": True,
                 "reasons": ["no text"], "also": None, "source": "rules", "edited": False},
           "b": {"category": "testing", "label": "Testing Process", "group": "Test method", "needs_evaluation": True, "confidence": "high", "review": False,
                 "reasons": [], "also": "unclear", "source": "rules", "edited": False}}
    new = cl.upgrade_results(old)
    assert new["a"]["category"] == "informative" and new["a"]["review"] and new["a"]["audit"] == "none"
    assert new["b"]["needs_evaluation"] is False and new["b"]["also"] is None
    summary = cl.summarise(new, {"rows": []})
    assert summary["counts"]["informative"] == 1 and sum(summary["audit"].values()) == 2
