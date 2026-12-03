"""Stages 3-8+: referred documents, their amendments and the multi-level loop (synthetic fixtures)."""
import os

from helpers import FX, amendments, stage1, text
from stdcheck import referred
from stdcheck.amendment_parser import parse_amendment
from stdcheck.engine import apply_amendments
from stdcheck.extract import extract_blocks
from stdcheck.parser import build_stage1


def sub(name, mid):
    b, _ = extract_blocks(os.path.join(FX, name + ".txt"))
    return build_stage1(b, {"master_id": mid})


def amd(name, aid):
    b, _ = extract_blocks(os.path.join(FX, name + ".txt"))
    p = parse_amendment(b)
    return {"id": aid, **p["meta"], "instructions": p["instructions"], "include": True, "order": 0, "filename": name}


SUBS = {"IS_456": sub("ref_is456", "IS 456 : 2000"), "IS_1786": sub("ref_is1786", "IS 1786 : 2008"),
        "IS_2062": sub("ref_is2062", "IS 2062 : 2011"), "IS_1608": sub("ref_is1608", "IS 1608 : 2005"),
        "IS_3025_Part_11": sub("ref_is3025", "IS 3025 (Part 11) : 1983")}


def lib(up=("IS_456", "IS_1786", "IS_3025_Part_11"), amds=True, extra=()):
    docs = {}
    for sl in tuple(up) + tuple(extra):
        docs[sl] = {"std": {"IS_3025_Part_11": "IS 3025 (Part 11)"}.get(sl, sl.replace("_", " ")), "slug": sl, "status": "uploaded",
                    "mode": "auto", "amendments": []}
    if amds:
        docs["IS_456"]["amendments"] = [amd("ref_is456_amd1", "AX1")]
        docs["IS_1786"]["amendments"] = [amd("ref_is1786_amd1", "AY1")]
    return {"docs": docs}


def stage2():
    return apply_amendments(stage1(), amendments())


def build(k, **kw):
    return referred.build_stage(stage2(), k, lib(**kw), SUBS.get)


def rows_of(doc, std):
    return [r for r in doc["rows"] if r.get("origin_std") == std]


def test_stage2_without_amendments_still_lists_references():
    d = apply_amendments(stage1(), [])
    assert d["log"] == [] and {"IS 456", "IS 1786", "IS 3025 (Part 11)"} <= set(d["references"])
    assert d["references"]["IS 456"]["locators"] and d["references"]["IS 1786"]["whole_document"]


def test_stage3_inserts_only_cited_clause_and_table_under_the_citing_sentence():
    d = build(3, amds=False)
    ins = rows_of(d, "IS 456")
    nums = [r["clause_no"] for r in ins if not r.get("banner")]
    assert nums[0] == "IS 456: 8.2" and "IS 456: 8.2.2" in nums and not any(n.endswith("8.3.1") or n.endswith("8.1.1") for n in nums)
    assert any(r["type"] == "table" and r["label"] == "Table 3" for r in ins)
    i = [k for k, r in enumerate(d["rows"]) if r["clause_no"] == "3.2.2" and "breaking load" in text(r)][0]
    assert d["rows"][i + 1].get("banner") and d["rows"][i + 1]["origin_std"] == "IS 456"          # directly under the citing sentence
    assert d["amendments"]["R1:IS 456"]["stage"] == 3
    # the master rows are untouched
    assert [r["uid"] for r in d["rows"] if "origin_std" not in r] == [r["uid"] for r in stage2()["rows"]]


def test_whole_document_is_inserted_once_and_later_citations_point_to_it():
    d = build(3, amds=False)
    whole = rows_of(d, "IS 1786")
    assert sum(1 for r in whole if r.get("banner")) == 1 and any("2.2" in r["clause_no"] for r in whole)
    assert any("1.1" in r["clause_no"] and "covers deformed" in text(r) for r in whole)
    # IS 1786 is also listed in the References clause: that listing alone does not trigger insertion there
    first = [k for k, r in enumerate(d["rows"]) if r.get("origin_std") == "IS 1786"][0]
    assert d["rows"][first - 1]["clause_no"].startswith("3.1.1") or d["rows"][first - 1].get("attached_to") is None


def test_stage4_amendments_touch_only_cited_content_and_use_their_own_colour():
    d = build(4)
    r = next(r for r in d["rows"] if r.get("origin_std") == "IS 456" and r["clause_no"].endswith("8.2.2"))
    assert text(r).count("20 mm/min") == 1 and r["stage"] == 4 and "AX1@L1" in r["tags"]
    assert not any(r.get("origin_std") == "IS 456" and r["clause_no"].endswith("8.3.1") for r in d["rows"])   # not cited -> not shown
    outside = [e for e in d["log"] if e.get("outside")]
    assert len(outside) == 1 and "8.3.1" in outside[0]["raw"] or "signed" in outside[0]["raw"]
    assert d["amendments"]["AX1@L1"]["stage"] == 4 and d["amendments"]["R1:IS 456"]["stage"] == 3
    unamended = build(3)
    assert "10 mm/min" in text(next(r for r in unamended["rows"] if r.get("origin_std") == "IS 456" and r["clause_no"].endswith("8.2.2")))


def test_stage5_requests_come_from_the_amended_content_and_nest_under_their_citing_sentence():
    d4 = build(4)
    nxt = d4["next_requests"]
    assert set(nxt) == {"IS 2062", "IS 1608", "IS 3757"}          # IS 3757 is introduced by the amendment to IS 1786
    assert nxt["IS 1608"]["locators"][0]["id"] == "5.2" and nxt["IS 2062"]["whole_document"]
    assert "IS 3757" not in build(3)["next_requests"]               # before stage 4 it is not yet known
    d5 = referred.build_stage(stage2(), 5, lib(extra=("IS_2062", "IS_1608")), SUBS.get)
    r1608 = rows_of(d5, "IS 1608")
    assert [r["clause_no"] for r in r1608 if not r.get("banner")][:1] == ["IS 1608: 5.2"] and any(r["type"] == "table" for r in r1608)
    assert d5["amendments"]["R2:IS 1608"]["stage"] == 5
    # nested directly under the sentence of IS 1786 (a level-1 row) that cites it
    k = [i for i, r in enumerate(d5["rows"]) if r.get("origin_std") == "IS 1608"][0]
    assert d5["rows"][k]["inserted_under"] == [r for r in d5["rows"] if r.get("origin_std") == "IS 1786" and "IS 1608" in text(r)][0]["uid"]
    assert d5["next_requests"] == {} and d5["references"]["IS 3757"]["status"] == "pending"     # nothing new at level 3
    assert d5["references"]["IS 2062"]["status"] == "inserted" and d5["references"]["IS 1608"]["level"] == 2


def test_skip_mode_and_missing_uploads():
    L = lib(amds=False)
    L["docs"]["IS_1786"]["mode"] = "skip"
    d = referred.build_stage(stage2(), 3, L, SUBS.get)
    assert not rows_of(d, "IS 1786") and d["references"]["IS 1786"]["status"] == "skipped"
    assert d["references"]["IS 14268"]["status"] == "pending"
    assert all(len({r["uid"] for r in d["rows"]}) == len(d["rows"]) for _ in [0])


# ---------------------------------------------------------------- the web API, end to end
def _post(c, url, files=None, data=None):
    d = dict(data or {})
    for k, names in (files or {}).items():
        d[k] = [open(os.path.join(FX, n), "rb") for n in names] if len(names) > 1 or k == "files" else open(os.path.join(FX, names[0]), "rb")
    return c.post(url, data=d, content_type="multipart/form-data")


def test_api_flow_stage2_without_amendments_then_stages_3_to_5():
    import app as appmod
    c = appmod.app.test_client()
    pid = c.post("/api/projects", json={"name": "t"}).get_json()["id"]
    assert _post(c, f"/api/p/{pid}/stage1", {"file": ["master.txt"]}).status_code == 200
    r = c.post(f"/api/p/{pid}/stage2/apply")                      # no amendments uploaded at all
    assert r.status_code == 200 and r.get_json()["order"] == [] and r.get_json()["references"] == 3
    st = c.get(f"/api/p/{pid}/state").get_json()
    s3 = st["staged"][0]
    assert s3["stage"] == 3 and s3["kind"] == "referred" and not s3["built"]
    assert {"IS 456", "IS 1786", "IS 3025 (Part 11)"} <= {x["std"] for x in s3["requests"]}
    # several files at once, matched by the number printed in each file
    res = _post(c, f"/api/p/{pid}/referred/bulk", {"files": ["ref_is456.txt", "ref_is1786.txt", "ref_is3025.txt", "ref_is2062.txt"]}, {"stage": "3"}).get_json()["results"]
    assert [x.get("std") for x in res] == ["IS 456", "IS 1786", "IS 3025 (Part 11)", None] and "Not matched" in res[3]["error"]
    # skip a document, then build
    c.put(f"/api/p/{pid}/referred/IS_3025_Part_11?stage=3", json={"std": "IS 3025 (Part 11)", "mode": "skip"})
    b = c.post(f"/api/p/{pid}/stage/3/build").get_json()
    assert b["ok"] and b["inserted"] == 2 and b["not_found"] == []
    doc = c.get(f"/api/p/{pid}/doc/3").get_json()
    assert doc["colors"]["3"]["name"] == "Blue" and any(r.get("banner") for r in doc["rows"])
    # stage 4: amendments to IS 456 and IS 1786
    st = c.get(f"/api/p/{pid}/state").get_json()
    assert st["staged"][1]["stage"] == 4 and {d["std"] for d in st["staged"][1]["docs"]} == {"IS 456", "IS 1786"}
    assert _post(c, f"/api/p/{pid}/referred/IS_456/amendments", {"files": ["ref_is456_amd1.txt"]}, {"stage": "4"}).status_code == 200
    assert _post(c, f"/api/p/{pid}/referred/IS_1786/amendments", {"files": ["ref_is1786_amd1.txt"]}, {"stage": "4"}).status_code == 200
    b4 = c.post(f"/api/p/{pid}/stage/4/build").get_json()
    assert b4["ok"] and b4["next_requests"] == 3
    st = c.get(f"/api/p/{pid}/state").get_json()
    s5 = st["staged"][2]
    assert s5["stage"] == 5 and {x["std"] for x in s5["requests"]} == {"IS 2062", "IS 1608", "IS 3757"}
    assert [x["state"] for x in s5["requests"] if x["std"] == "IS 2062"] == ["pending"]        # it was rejected at stage 3: not requested there
    res = _post(c, f"/api/p/{pid}/referred/bulk", {"files": ["ref_is2062.txt", "ref_is1608.txt"]}, {"stage": "5"}).get_json()["results"]
    assert [x.get("std") for x in res] == ["IS 2062", "IS 1608"]
    b5 = c.post(f"/api/p/{pid}/stage/5/build").get_json()
    assert b5["ok"] and b5["inserted"] == 2 and b5["next_requests"] == 0
    assert c.get(f"/api/p/{pid}/state").get_json()["staged"][3]["stage"] == 6
    log4 = st["staged"][1]["log"]
    assert any(e.get("outside") for e in log4)
    # replacing an upload at stage 3 throws away what was built above it
    _post(c, f"/api/p/{pid}/referred/IS_456/upload", {"file": ["ref_is456.txt"]}, {"std": "IS 456", "stage": "3"})
    st = c.get(f"/api/p/{pid}/state").get_json()
    assert [e["built"] for e in st["staged"]] == [False]           # stages 3, 4 and 5 are rebuilt on demand
    # a new upload of the stage-3 documents leads to the same later stages again
    assert c.post(f"/api/p/{pid}/stage/3/build").get_json()["ok"] and c.post(f"/api/p/{pid}/stage/4/build").get_json()["ok"]
    for fmt in ("xlsx", "docx", "json"):
        resp = c.get(f"/api/p/{pid}/export/4/{fmt}")
        assert resp.status_code == 200 and len(resp.data) > 2000
    assert _post(c, f"/api/p/{pid}/stage1", {"file": ["master.txt"]}).status_code == 200      # re-reading the master resets later stages
    assert c.get(f"/api/p/{pid}/state").get_json()["staged"] == []


# ---------------------------------------------------------------- citations of notes
def _master_citing(tmp_path, *sentences):
    f = tmp_path / "m.txt"
    f.write_text("IS 7777 : 2020\nTEST STANDARD\n\n1 SCOPE\n" + "\n".join(f"1.{i} {t}" for i, t in enumerate(sentences, 1)) + "\n", encoding="utf-8")
    b, _ = extract_blocks(str(f))
    return apply_amendments(build_stage1(b, {"master_id": "IS 7777 : 2020"}), [])


def test_note_citation_forms_are_read_with_their_scope():
    from stdcheck.references import describe_locator, find_external_refs
    cases = {"See Note 2 to 5.3 of IS 123.": ["Note 2 to Clause 5.3"], "as in Note 1 to Table 2 of IS 123.": ["Note 1 to Table 2"],
             "see clause 5.3, Note 2 of IS 123": ["Note 2 to Clause 5.3"], "Note 2 of clause 5.3 of IS 123": ["Note 2 to Clause 5.3"],
             "the Note under clause 5.3 of IS 123": ["Note to Clause 5.3"], "Clause 8.2 and Table 3 of IS 456": ["Clause 8.2", "Table 3"]}
    for text_, want in cases.items():
        assert [describe_locator(l) for l in find_external_refs(text_)[0]["locators"]] == want, text_


def test_a_note_to_a_clause_is_inserted_alone(tmp_path):
    m = _master_citing(tmp_path, "The test speed shall follow Note 1 to clause 8.2.2 of IS 456 : 2000.")
    d = referred.build_stage(m, 3, lib(amds=False), SUBS.get)
    got = [r for r in d["rows"] if r.get("origin_std") == "IS 456" and not r.get("banner")]
    assert [r["clause_no"] for r in got] == ["IS 456: 8.2.2 Note 1"] and "lower speed" in text(got[0])
    assert "Note 1 to Clause 8.2.2" in [r for r in d["rows"] if r.get("banner")][0]["segments"][0]["text"]


def test_a_note_to_a_table_is_inserted_as_a_note_row(tmp_path):
    from stdcheck.engine import apply_amendments as _a
    b, _ = extract_blocks(os.path.join(FX, "ref_is456.txt"))
    sub456 = build_stage1(b, {"master_id": "IS 456 : 2000"})
    notes = [{"label": "Note 1", "text": "Class C is not used."}, {"label": "Note 2", "text": "Factors are dimensionless."}]
    sub456["tables"]["Table 3"]["notes"] = notes
    for r in sub456["rows"]:
        if r["type"] == "table":
            r["versions"][-1]["content"]["notes"] = notes
    m = _master_citing(tmp_path, "Factors are as in Note 2 to Table 3 of IS 456 : 2000.")
    d = referred.build_stage(m, 3, lib(amds=False), {"IS_456": sub456}.get)
    got = [r for r in d["rows"] if r.get("origin_std") == "IS 456" and not r.get("banner")]
    assert len(got) == 1 and "dimensionless" in text(got[0]) and got[0]["clause_no"] == "IS 456: Table 3 Note 2"


def test_a_note_without_its_place_is_reported_not_guessed(tmp_path):
    m = _master_citing(tmp_path, "Follow Note 1 of IS 456 : 2000.")
    d = referred.build_stage(m, 3, lib(amds=False), SUBS.get)
    assert not [r for r in d["rows"] if r.get("origin_std") == "IS 456"]
    assert any("does not say which clause or table" in w for w in d["warnings"])


def test_a_note_that_does_not_exist_is_reported(tmp_path):
    m = _master_citing(tmp_path, "See Note 9 to clause 8.2.2 of IS 456 : 2000.")
    d = referred.build_stage(m, 3, lib(amds=False), SUBS.get)
    assert any("there is no Note 9" in w for w in d["warnings"])
