"""The sentence that cites a referred standard is shown next to the clause number."""
import copy
import os
from helpers import FX, stage1
from stdcheck import exporters, references as R


def test_each_citation_carries_its_sentence_and_the_mention():
    reg = R.scan_document(stage1(), "IS 9999")
    c = {x["clause_no"]: x for x in reg["IS 456"]["cited_in"]}
    assert c["3.2.2"]["text"] == "The breaking load shall be determined as per Clause 8.2 and Table 3 of IS 456."
    assert c["3.2.2"]["mention"] in c["3.2.2"]["text"] and "IS 456" in c["3.2.2"]["mention"]
    assert c["2.1"]["in_reference_list"] is True
    assert reg["IS 1786"]["cited_in"][1]["text"].startswith("The wire shall be made of carbon steel")


def test_one_entry_per_citing_row():
    reg = R.scan_document(stage1(), "IS 9999")
    for e in reg.values():
        uids = [c["uid"] for c in e["cited_in"]]
        assert len(uids) == len(set(uids))


def test_list_item_is_shown_with_its_lead_in():
    row = {"type": "sentence", "kind": "list", "lead_in": "The cement shall be packed in any of the following bags:", "uid": "x", "clause_no": "10.1 (a)"}
    t, m = R.citing_text(row, "Jute sacking bag conforming to IS 2580,", (36, 38))
    assert t.startswith("The cement shall be packed") and t.endswith("IS 2580,")


def test_table_citation_shows_the_row_and_long_text_is_cut_around_the_mention():
    row = {"type": "table", "label": "Table 2", "uid": "t", "clause_no": "6",
           "versions": [{"deleted_by": None, "content": {"rows": [["Characteristic", "Method"], ["Fineness", "IS 4031 (Part 2)"]], "caption": "Physical"}}]}
    txt = R.row_scan_text(row)
    i = txt.index("IS 4031")
    t, m = R.citing_text(row, txt, (i, i + 16))
    assert t == "Table 2: Fineness | IS 4031 (Part 2)" and m == "IS 4031 (Part 2)"
    long = "word " * 300 + "as per IS 1234 and " + "more " * 300
    t, m = R.citing_text({"type": "sentence", "uid": "s"}, long, (long.index("IS 1234"), long.index("IS 1234") + 7))
    assert len(t) < 700 and "IS 1234" in t and t.startswith("…") and t.endswith("…")


def test_projects_processed_before_get_the_sentence_added():
    d = stage1()
    reg = R.scan_document(d, "IS 9999")
    old = copy.deepcopy(reg)
    for e in old.values():
        for c in e["cited_in"]:
            c.pop("text"), c.pop("mention")
    R.hydrate_cites(old, d)
    assert [c["text"] for c in old["IS 456"]["cited_in"]] == [c["text"] for c in reg["IS 456"]["cited_in"]]


def test_state_and_export_show_the_sentence(tmp_path):
    import app as appmod
    import openpyxl
    c = appmod.app.test_client()
    pid = c.post("/api/projects", json={"name": "t"}).get_json()["id"]
    c.post(f"/api/p/{pid}/stage1", data={"file": open(os.path.join(FX, "master.txt"), "rb")}, content_type="multipart/form-data")
    c.post(f"/api/p/{pid}/stage2/apply")
    st = c.get(f"/api/p/{pid}/state").get_json()
    cites = st["stage2"]["references"]["IS 3025 (Part 11)"]["cited_in"]
    assert cites[0]["text"].startswith("Sampling shall be done in accordance with IS 3025")
    x = c.get(f"/api/p/{pid}/export/2/xlsx")
    p = tmp_path / "x.xlsx"
    p.write_bytes(x.data)
    ws = openpyxl.load_workbook(p)["Referred documents"] if "Referred documents" in openpyxl.load_workbook(p).sheetnames else None
    names = openpyxl.load_workbook(p).sheetnames
    sheet = next(openpyxl.load_workbook(p)[n] for n in names if "eferred" in n or "eference" in n)
    flat = " ".join(str(v) for r in sheet.iter_rows(values_only=True) for v in r if v)
    assert "4.1: Sampling shall be done in accordance with IS 3025 (Part 11)" in flat
    assert c.get(f"/api/p/{pid}/export/2/docx").status_code == 200
