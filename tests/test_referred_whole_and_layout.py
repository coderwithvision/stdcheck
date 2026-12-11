"""A referred standard inserted whole: every clause, none of the lists of referred standards / committee members."""
import os
import tempfile

from stdcheck import extract, referred
from stdcheck.extract import extract_blocks
from stdcheck.parser import build_stage1
from stdcheck.patterns import match_clause

TEXT = """IS 9999 : 2018
1 SCOPE
1.1 This standard covers rods.
6 CHEMICAL COMPOSITION
6.1 The copper content shall be at least 99.9 percent.
8 SELECTION OF TEST SAMPLES
8.1 A tensile test sample shall be taken from each lot.
8.2 For chemical composition three samples shall be selected.
9 MARKING
9.1 Each coil shall be marked.
ANNEX A
LIST OF REFERRED STANDARDS
IS No. Title
IS 1608 : 2005 Metallic materials tensile testing
IS 5082 : 1998 Wrought aluminium bars
"""


def build():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "s.txt")
        open(p, "w").write(TEXT)
        b, _ = extract_blocks(p)
    return build_stage1(b, {"master_id": "IS 9999 : 2018"})


def test_article_a_after_a_clause_number_is_a_clause():
    assert match_clause("8.1 A tensile test sample shall be taken")
    assert not match_clause("2.5 A, 230 V")              # an ampere value, not a clause
    assert not match_clause("2.5 A")
    assert not match_clause("8.1 a tensile")


def test_whole_document_has_every_clause_and_no_reference_list():
    doc = build()
    rows, _, parts = referred.select_rows(doc, True, [])
    nos = {r["clause_no"] for r in rows}
    assert {"1", "6", "6.1", "8", "8.1", "8.2", "9", "9.1"} <= nos
    assert not any("IS 5082" in (r.get("text_current") or "") for r in rows)
    assert "without its list of referred standards" in parts[0]


def test_committee_drop_ignores_chemical_composition_heading():
    from stdcheck.pdflayout import Seg
    segs = []
    for i, t in enumerate(["6 CHEMICAL COMPOSITION", "6.1 Copper shall be 99.9 percent."]):
        s = Seg.__new__(Seg)
        s.text = t
        segs.append(s)
    pages = [segs]
    assert extract._drop_committee(pages) == []
    assert len(pages[0]) == 2


def test_edition_note_newer_uploaded_edition_is_used_older_is_flagged():
    k, t = referred.edition_note(["1978"], "IS 5484 : 2023")
    assert k == "newer" and "2023" in t and "1978" in t
    k, t = referred.edition_note(["2023"], "IS 5484 : 1978")
    assert k == "older" and "upload" in t
    assert referred.edition_note(["2023"], "IS 5484 : 2023") == ("", "")
    assert referred.edition_note([], "IS 5484 : 2023") == ("", "")
    assert referred.edition_note(["1978"], "IS 5484") == ("", "")


def test_insertion_names_the_edition_actually_used():
    import copy
    from test_referred import build, SUBS
    saved = SUBS["IS_456"]["meta"]["master_id"]
    try:
        d = build(3, amds=False)
        base = [r for r in d["rows"] if r.get("banner") and r.get("origin_std") == "IS 456"][0]
        assert "2000" in base["segments"][0]["text"] and not any("edition" in i for i in d["insertions"])
        SUBS["IS_456"]["meta"]["master_id"] = "IS 456 : 2099"
        d = build(3, amds=False)
        ins = [i for i in d["insertions"] if i["std"] == "IS 456"][0]
        banner = [r for r in d["rows"] if r.get("banner") and r.get("origin_std") == "IS 456"][0]
        assert "2099" in banner["segments"][0]["text"]
        assert ("edition" in ins) == (bool(d["references"]["IS 456"]["years"]) and "2099" > max(d["references"]["IS 456"]["years"]))
    finally:
        SUBS["IS_456"]["meta"]["master_id"] = saved
