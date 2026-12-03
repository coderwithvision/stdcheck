import json, os, shutil, subprocess
import pytest
from helpers import *
from stdcheck import exporters, model
from stdcheck.engine import apply_amendments
from stdcheck.references import find_external_refs, find_internal_refs
from stdcheck.text_utils import split_sentences


# ---------------------------------------------------------------- sentences
def test_sentence_splitter_protects_abbreviations_and_numbers():
    s = split_sentences("The wire shall be free from defects, e.g. cracks. See Fig. 1 and clause 8.2. It is 5.5 mm thick.")
    assert s == ["The wire shall be free from defects, e.g. cracks.", "See Fig. 1 and clause 8.2.", "It is 5.5 mm thick."]


# ---------------------------------------------------------------- stage 1
def test_stage1_sections_and_sentences():
    d = stage1()
    heads = [r["clause_no"] for r in d["rows"] if r["type"] == "heading"]
    assert heads[:3] == ["1", "2", "3"] and "3.1" in heads
    assert all(r["sr"] is None for r in d["rows"] if r["type"] == "heading")
    assert find(d, "1.1", "This standard covers")
    assert find(d, "1.1", "It does not cover")           # split into its own row
    assert find(d, "3.1.2 Note", "uncoated")
    assert find(d, "3.2.3 (b)", "lay length")
    assert [r["sr"] for r in d["rows"] if r["sr"]] == list(range(1, len([r for r in d["rows"] if r["sr"]]) + 1))
    assert not any("Foreword" in text(r) or "FOREWORD" in text(r) for r in d["rows"] if r["type"] != "table")

def test_table_reappears_under_every_referring_sentence():
    d = stage1()
    rows = d["rows"]
    idx = [i for i, r in enumerate(rows) if r["type"] == "table" and r["label"] == "Table 1"]
    assert len(idx) == 4   # 3.1.2, its note, 3.2.3(c), 3.3.1
    for i in idx:
        prev = rows[i - 1]
        assert prev["uid"] == rows[i]["attached_to"] and "Table 1" in text(prev)
    fig = [r for r in rows if r["type"] == "figure"]
    assert len(fig) == 1 and rows[rows.index(fig[0]) - 1]["clause_no"] == "3.2.2"

def test_table_of_other_standard_is_not_treated_as_internal():
    assert find_internal_refs("per Clause 8.2 and Table 3 of IS 456") == []
    assert find_internal_refs("as given in Tables 1 and 2") == ["Table 1", "Table 2"]
    d = stage1()
    assert not any(r["type"] == "table" and r["label"] == "Table 3" for r in d["rows"])


# ---------------------------------------------------------------- references
def test_reference_locators():
    r = find_external_refs("shall conform to Clause 8.2 and Table 1 of IS 456 : 2000 and to IS 123")
    assert r[0]["std"] == "IS 456" and r[0]["year"] == "2000"
    assert [(l["kind"], l["id"]) for l in r[0]["locators"]] == [("clause", "8.2"), ("table", "1")]
    assert r[1]["std"] == "IS 123" and r[1]["locators"] == []
    p = find_external_refs("IS 3025 (Part 11) : 1983, clause 5")
    assert p[0]["std"] == "IS 3025 (Part 11)" and p[0]["locators"][0]["id"] == "5"

def test_reference_registry_whole_vs_specific_vs_listed():
    d = apply_amendments(stage1(), amendments())
    ref = d["references"]
    assert ref["IS 456"]["locators"] and not ref["IS 456"]["whole_document"]      # only specific parts cited
    assert ref["IS 1786"]["whole_document"]                                        # "conforming to IS 1786"
    assert "IS 14268" in ref and ref["IS 14268"]["cited_in"][0]["stage"] == 2      # introduced by an amendment
    assert "IS 9999" not in ref


# ---------------------------------------------------------------- stage 2
def test_delete_is_struck_not_removed():
    d = apply_amendments(stage1(), amendments())
    r = find(d, "4.2")
    assert r["status"] == "deleted" and r["segments"][0]["deleted_by"] == "A1"
    r = find(d, "1.1", "It does not cover")
    assert r["status"] == "deleted"

def test_substitution_keeps_row_and_tags_amendment():
    d = apply_amendments(stage1(), amendments())
    r = find(d, "1.2")
    assert r["status"] == "modified" and text(r).endswith("200 m length.")
    assert {s["deleted_by"] for s in r["segments"] if s["deleted_by"]} == {"A1", "A2"}

def test_chronological_order_is_enforced_regardless_of_upload_order():
    a = apply_amendments(stage1(), amendments(("amd1", "amd2")))
    b = apply_amendments(stage1(), amendments(("amd2", "amd1")))
    assert [text(r) for r in a["rows"] if r["type"] in ("heading","sentence")] == [text(r) for r in b["rows"] if r["type"] in ("heading","sentence")]
    assert [e["amd"] for e in a["log"]] == [e["amd"] for e in b["log"]]
    assert text(find(a, "3.2.1")).count("25 +/- 1 degree Celsius") == 1       # amd2 modified amd1's change

def test_amendment_two_modifies_text_inserted_by_amendment_one():
    d = apply_amendments(stage1(), amendments())
    r = find(d, "3.3.2", "coil shall carry")
    assert "lot number" in text(r) and "batch number" not in text(r)
    ins = [s for s in r["segments"] if s["added_by"] == "A1" and s["deleted_by"] == "A2"]
    assert ins and ins[0]["text"] == "batch number"                             # struck by A2 though inserted by A1

def test_added_sentences_become_rows():
    d = apply_amendments(stage1(), amendments())
    assert find(d, "3.1.1", "galvanised")["status"] == "added"
    rows = d["rows"]
    assert [r["clause_no"] for r in rows if r["clause_no"] == "3.3.2"] == ["3.3.2", "3.3.2"]
    assert rows.index(find(d, "3.3.2", "coil shall carry")) > rows.index(find(d, "3.3.1", "Table 1 shall be reproduced")) 

def test_table_substitution_applies_everywhere_and_keeps_old_version():
    d = apply_amendments(stage1(), amendments())
    ts = [r for r in d["rows"] if r["type"] == "table" and r["label"] == "Table 1"]
    assert len(ts) == 4
    for r in ts:
        assert len(r["versions"]) == 2 and r["versions"][0]["deleted_by"] == "A1" and len(r["versions"][1]["content"]["rows"]) == 4

def test_unrecognised_instruction_is_reported_not_dropped():
    d = apply_amendments(stage1(), amendments())
    bad = [e for e in d["unapplied"]]
    assert len(bad) == 1 and bad[0]["action"] == "unparsed" and "Reformulate" in bad[0]["raw"]

def test_unmatched_text_is_reported_and_document_untouched():
    am = amendments()
    am[0]["instructions"].append({"idx": 99, "header": "Page 9, clause 1.2", "raw": "x", "action": "replace_text",
        "target": {"kind": "clause", "key": "1.2"}, "params": {"old": "nonexistent words", "new": "y"}, "content": [], "parser": "rules", "note": ""})
    d = apply_amendments(stage1(), am)
    e = [x for x in d["log"] if x["idx"] == 99][0]
    assert e["status"] == "failed" and "not found" in e["message"]

def test_stage1_input_is_not_mutated():
    s1 = stage1(); snap = json.dumps(s1, sort_keys=True)
    apply_amendments(s1, amendments())
    assert json.dumps(s1, sort_keys=True) == snap

def test_ai_fallback_path_with_stub_provider():
    class Stub:
        def interpret(self, instr):
            return {"action": "replace_text", "target": {"kind": "clause", "key": "4.1"}, "params": {"old": "Sampling shall be done", "new": "Sampling is to be done"}}
    d = apply_amendments(stage1(), amendments(), provider=Stub())
    r = find(d, "4.1")
    assert "Sampling is to be done" in text(r)
    assert [e for e in d["log"] if e["parser"] == "ai" and e["status"] == "applied"]


# ---------------------------------------------------------------- exports
def test_exports_open_and_contain_changes(tmp_path):
    d = apply_amendments(stage1(), amendments())
    for a in d["amendments"].values():
        a["short"] = f"Amd {a['number']}"
    exporters.to_json(d, tmp_path / "a.json"); exporters.to_xlsx(d, tmp_path / "a.xlsx"); exporters.to_docx(d, tmp_path / "a.docx")
    from openpyxl import load_workbook
    wb = load_workbook(tmp_path / "a.xlsx", rich_text=True)
    ws = wb["Checklist"]
    assert wb.sheetnames == ["Checklist", "Amendment log", "Referred documents"]
    flat = " ".join(str(c.value) for row in ws.iter_rows(min_col=3, max_col=3) for c in row if c.value)
    assert "Amd 1: deleted" in flat and "galvanised" in flat
    from docx import Document
    dd = Document(tmp_path / "a.docx")
    strikes = [r for t in dd.tables[:1] for row in t.rows for c in row.cells for p in c.paragraphs for r in p.runs if r.font.strike]
    assert strikes
    assert json.load(open(tmp_path / "a.json"))["meta"]["stage"] == 2


# ---------------------------------------------------------------- API + file formats
def _docx_from_text(path):
    from docx import Document
    d = Document()
    lines = open(os.path.join(FX, "master.txt"), encoding="utf-8").read().splitlines()
    tbl = []
    def flush():
        if tbl:
            t = d.add_table(rows=len(tbl), cols=len(tbl[0])); t.style = "Table Grid"
            for i, r in enumerate(tbl):
                for j, c in enumerate(r): t.cell(i, j).text = c
            tbl.clear()
    for ln in lines:
        if ln.startswith("|"):
            tbl.append([c.strip() for c in ln.strip("|").split("|")])
        else:
            flush()
            if ln.strip(): d.add_paragraph(ln)
    flush(); d.save(path)

def test_docx_and_pdf_masters_give_the_same_checklist(tmp_path):
    from stdcheck.extract import extract_blocks
    from stdcheck.parser import build_stage1
    ref = [(r["clause_no"], r["type"], r.get("label") or text(r)) for r in stage1()["rows"]]
    _docx_from_text(tmp_path / "m.docx")
    b, _ = extract_blocks(str(tmp_path / "m.docx"))
    got = [(r["clause_no"], r["type"], r.get("label") or text(r)) for r in build_stage1(b, {})["rows"]]
    assert got == ref
    if shutil.which("soffice"):
        subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(tmp_path), str(tmp_path / "m.docx")], capture_output=True, timeout=120)
        b, _ = extract_blocks(str(tmp_path / "m.pdf"))
        got = [(r["clause_no"], r["type"], r.get("label") or text(r)) for r in build_stage1(b, {})["rows"]]
        # A note printed directly under a table belongs to the table in a PDF (as in a real standard), and this
        # synthetic Word file has no drawing for Figure 1 - so compare everything else.
        skip = lambda x: x[0] == "3.1.2 Note" or x[2].startswith("Fig. 1") or x[2] == "Figure 1"
        assert [x for x in got if not skip(x)] == [x for x in ref if not skip(x)]
        tbl = next(r for r in build_stage1(b, {})["rows"] if r["type"] == "table")
        assert any("uncoated wire" in n["text"] for n in tbl["versions"][-1]["content"]["notes"])

def test_flask_end_to_end():
    import app as appmod
    c = appmod.app.test_client()
    pid = c.post("/api/projects", json={"name": "t"}).get_json()["id"]
    r = c.post(f"/api/p/{pid}/stage1", data={"file": open(os.path.join(FX, "master.txt"), "rb")}, content_type="multipart/form-data")
    assert r.status_code == 200 and r.get_json()["master_id"].startswith("IS 9999")
    # upload newest first on purpose
    for f in ("amd2.txt", "amd1.txt"):
        assert c.post(f"/api/p/{pid}/amendments", data={"files": open(os.path.join(FX, f), "rb")}, content_type="multipart/form-data").status_code == 200
    st = c.get(f"/api/p/{pid}/state").get_json()
    assert sorted(a["number"] for a in st["amendments"]) == [1, 2] and {a["year"] for a in st["amendments"]} == {2019, 2020}
    r = c.post(f"/api/p/{pid}/stage2/apply").get_json()
    assert r["order"] == ["Amd 1 (Mar 2019)", "Amd 2 (Jan 2020)"] and r["not_applied"] == 1
    for stage, fmt in ((1, "xlsx"), (2, "xlsx"), (2, "docx"), (2, "json")):
        resp = c.get(f"/api/p/{pid}/export/{stage}/{fmt}")
        assert resp.status_code == 200 and len(resp.data) > 1000
    assert c.get(f"/api/p/{pid}/doc/2").get_json()["rows"]
    assert c.get("/").status_code == 200


# ---------------------------------------------------------------- messy real-world PDFs
def _rows_of(pdf):
    from stdcheck.extract import extract_blocks
    from stdcheck.parser import build_stage1
    b, w = extract_blocks(os.path.join(FX, pdf))
    return build_stage1(b, {})["rows"], w

def _no_boilerplate(rows):
    bad = ("Bureau", "Page ", "Price Group", "©", "IS 9999 : 2018", "Steel wire rope for lifting", "....")
    return [text(r) for r in rows if any(x in text(r) for x in bad)]

def test_pdf_running_footer_header_and_contents_are_ignored():
    rows, _ = _rows_of("ugly_single.pdf")
    assert _no_boilerplate(rows) == []
    assert [r["clause_no"] for r in rows if r["type"] == "heading"] == ["1", "2", "2.1", "2.2", "3"]
    # a sentence interrupted by a page break (and by the footer/header) is rejoined cleanly
    assert text(find({"rows": rows}, "2.1.1", "free from visible defects")).endswith("cracks and scale on the surface.")

def test_pdf_two_columns_are_read_left_then_right_without_intermixing():
    rows, warns = _rows_of("ugly_two_col.pdf")
    assert _no_boilerplate(rows) == [] and any("Two-column" in w for w in warns)
    nums = [r["clause_no"] for r in rows]
    order = ["1", "1.1", "1.2", "2", "2.1", "2.1.1", "2.2", "2.2.1", "3", "3.1", "3.2", "4", "4.1", "4.2", "5", "5.1", "5.2"]
    assert nums == order
    assert text(find({"rows": rows}, "1.1", "")) == "This standard covers steel wire ropes for lifting appliances."
    assert text(find({"rows": rows}, "3.2", "")) == "The lot size shall not exceed 5 000 m."


# ---------------------------------------------------------------- real standards (only when the PDFs are available)
# Put the PDFs in tests/samples/ (or point STDCHECK_SAMPLES at a folder); the tests are skipped otherwise.
SAMPLES = os.environ.get("STDCHECK_SAMPLES") or os.path.join(os.path.dirname(__file__), "samples")

def _sample(name):
    p = os.path.join(SAMPLES, name)
    if not os.path.exists(p):
        pytest.skip(f"{name} not available")
    return p

def _real_rows(name, mid, tmp_path):
    from stdcheck.extract import extract_blocks
    from stdcheck.parser import build_stage1
    b, w = extract_blocks(_sample(name), str(tmp_path), prefix="m")
    return build_stage1(b, {"master_id": mid}), w

def test_real_is_15658_two_column_tables_and_figures(tmp_path):
    d, w = _real_rows("IS_15658_2021.pdf", "IS 15658 : 2021", tmp_path)
    labels = {r["label"] for r in d["rows"] if r["type"] in ("table", "figure")}
    assert {f"Table {i}" for i in range(1, 6)} <= labels and {f"Figure {i}" for i in range(1, 8)} <= labels
    assert any("Two-column" in x for x in w)
    bad = ("BIS is a statutory", "Price Group", "Manak Bhavan", "Free Standard provided")
    assert not [r for r in d["rows"] if r["type"] == "sentence" and any(x in text(r) for x in bad)]
    # each table / figure sits directly under a sentence that cites it
    for i, r in enumerate(d["rows"]):
        if r["type"] in ("table", "figure") and r.get("attached_to"):
            j = i - 1
            while d["rows"][j]["type"] in ("table", "figure"):     # several tables under one sentence
                j -= 1
            assert d["rows"][j]["uid"] == r["attached_to"]

def test_real_is_13450_adopted_standard_with_201_numbering(tmp_path):
    d, _ = _real_rows("IS_13450_Part_2_Sec_37_2019.pdf", "IS 13450 (Part 2/Sec 37) : 2019", tmp_path)
    labels = {r["label"] for r in d["rows"] if r["type"] in ("table", "figure")}
    assert {"Table 201.101", "Table 201.104", "Table CC.1", "Figure DD.1"} <= labels
    assert any(r["clause_no"].startswith("201.") for r in d["rows"])
    assert not [r for r in d["rows"] if r["type"] == "sentence" and any(x in text(r) for x in ("BIS is a statutory", "Manak Bhavan"))]

def test_real_amendments_apply_cleanly(tmp_path):
    from stdcheck.extract import extract_blocks
    from stdcheck.amendment_parser import parse_amendment
    d, _ = _real_rows("IS_15658_2021.pdf", "IS 15658 : 2021", tmp_path)
    amds = []
    for i, f in enumerate(("IS_15658_A1.pdf", "IS_15658_A2.pdf"), 1):
        b, _ = extract_blocks(_sample(f), str(tmp_path), prefix=f"A{i}", loose_images=True)
        p = parse_amendment(b)
        m = p["meta"]
        amds.append({"id": f"A{i}", "number": m["number"], "year": m["year"], "month": m["month"], "label": f"Amd {i}",
                     "short": f"Amd {i}", "instructions": p["instructions"], "order": i})
    out = apply_amendments(d, amds)
    assert out["unapplied"] == [] and len(amds[0]["instructions"]) == 19 and len(amds[1]["instructions"]) == 7


def test_real_referred_standard_and_its_amendments_end_to_end(tmp_path):
    """A synthetic master cites IS 15658 (real PDF): stage 3 pulls in the cited parts, stage 4 applies Amd 1 and 2 to them only."""
    for f in ("IS_15658_2021.pdf", "IS_15658_A1.pdf", "IS_15658_A2.pdf"):
        _sample(f)
    import app as appmod
    c = appmod.app.test_client()
    pid = c.post("/api/projects", json={"name": "real"}).get_json()["id"]
    master = tmp_path / "m.txt"
    master.write_text("IS 7777 : 2020\nPAVING WORKS - SPECIFICATION\n\n1 SCOPE\n1.1 This standard covers paving works.\n\n"
                      "2 MATERIALS\n2.1 Blocks shall be tested as per Annex G and Table 1 of IS 15658 : 2021.\n"
                      "2.2 Cement shall conform to IS 269.\n", encoding="utf-8")
    assert c.post(f"/api/p/{pid}/stage1", data={"file": open(master, "rb")}, content_type="multipart/form-data").status_code == 200
    assert c.post(f"/api/p/{pid}/stage2/apply").status_code == 200
    r = c.post(f"/api/p/{pid}/referred/IS_15658/upload", data={"file": open(_sample("IS_15658_2021.pdf"), "rb"), "std": "IS 15658", "stage": "3"},
               content_type="multipart/form-data")
    assert r.status_code == 200 and r.get_json()["detected"] == "IS 15658"
    b = c.post(f"/api/p/{pid}/stage/3/build").get_json()
    assert b["ok"] and b["inserted"] == 1
    d3 = c.get(f"/api/p/{pid}/doc/3").get_json()
    ins = [x for x in d3["rows"] if x.get("origin_std") == "IS 15658" and not x.get("banner")]
    assert {x["label"] for x in ins if x["type"] == "table"} >= {"Table 1"} and any(x["clause_no"].startswith("IS 15658: G") for x in ins)
    assert not any(x["clause_no"].startswith("IS 15658: 5.") for x in ins)                    # only Annex G and Table 1 were cited
    for fn in ("IS_15658_A1.pdf", "IS_15658_A2.pdf"):
        assert c.post(f"/api/p/{pid}/referred/IS_15658/amendments", data={"files": open(_sample(fn), "rb"), "stage": "4"},
                      content_type="multipart/form-data").status_code == 200
    b4 = c.post(f"/api/p/{pid}/stage/4/build").get_json()
    assert b4["ok"]
    d4 = c.get(f"/api/p/{pid}/doc/4").get_json()
    t1 = next(x for x in d4["rows"] if x.get("origin_std") == "IS 15658" and x["type"] == "table" and x["label"] == "Table 1")
    assert t1["stage"] == 4 and len(t1["versions"]) == 2 and t1["versions"][-1]["content"]["notes"]
    assert any(e.get("outside") for e in d4["log"])                                              # clause 5.5.1 etc. were not cited
    assert c.get(f"/api/p/{pid}/export/4/xlsx").status_code == 200 and c.get(f"/api/p/{pid}/export/4/docx").status_code == 200


def test_real_note_to_table_citation(tmp_path):
    """"Note 3 to Table 1 of IS 15658" pulls in only that note of the real standard."""
    from stdcheck import referred
    from stdcheck.engine import apply_amendments
    from stdcheck.extract import extract_blocks
    from stdcheck.parser import build_stage1
    f = tmp_path / "m.txt"
    f.write_text("IS 7777 : 2020\nPAVING\n\n1 SCOPE\n1.1 Medium traffic is as defined in Note 3 to Table 1 of IS 15658 : 2021.\n", encoding="utf-8")
    b, _ = extract_blocks(str(f))
    m = apply_amendments(build_stage1(b, {"master_id": "IS 7777 : 2020"}), [])
    rb, _ = extract_blocks(_sample("IS_15658_2021.pdf"), str(tmp_path), prefix="r")
    sub = build_stage1(rb, {"master_id": "IS 15658 : 2021"})
    d = referred.build_stage(m, 3, {"docs": {"IS_15658": {"std": "IS 15658", "slug": "IS_15658", "status": "uploaded", "mode": "auto", "amendments": []}}}, {"IS_15658": sub}.get)
    got = [r for r in d["rows"] if r.get("origin_std") == "IS 15658" and not r.get("banner")]
    assert len(got) == 1 and text(got[0]).startswith("Medium-traffic is defined") and got[0]["clause_no"] == "IS 15658: Table 1 Note 3"
