"""Amendment sheets read from scans (IS 456 Amendments 1-6): damaged headers, merged lines, look-alike characters, compound instructions."""
import datetime
from helpers import *
from stdcheck import model
from stdcheck.amendment_parser import parse_amendment, detect_meta, reparse_instruction
from stdcheck.engine import apply_amendments, sort_amendments
from stdcheck.extract import _fix_ocr_number
from stdcheck.parser import build_stage1


def T(*lines):
    return [{"kind": "text", "text": t} for t in lines]


def instrs(*lines):
    return parse_amendment(T("AMENDMENT NO. 2 SEPTEMBER 2004", "TO", "IS 456 : 2000 PLAIN AND REINFORCED CONCRETE", *lines))["instructions"]


def test_header_with_lost_bracket_and_vertical_bar():
    i = instrs("[ Page 49, clause 26.5.3.2 (c) (2), last line | — Substitute ‘6 mm’ for ‘16 mm’.")[0]
    assert i["action"] == "replace_text" and i["target"]["key"] == "26.5.3.2" and i["params"] == {"old": "16 mm", "new": "6 mm"}


def test_header_without_dash_still_splits_at_the_verb():
    i = instrs("(Page 25, clause 10.3.3, line Delete the word ‘and’.")[0]
    assert i["action"] == "delete_text" and i["target"]["key"] == "10.3.3"


def test_ab_items_under_one_header_are_separate_instructions():
    ii = instrs("( Page 95, Annex F ):", "a) The reference to Fig. 28 may be read just before the formula.",
                "b) Substitute ‘compression’ for ‘campression’ in the explanation of symbol ‘a’ .")
    assert [i["action"] for i in ii] == ["unparsed", "replace_text"] and ii[1]["target"]["key"] == "F"


def test_missing_closing_quote_and_misread_for():
    a = instrs("(Page 93, Fig. 27 ) — Substitute ‘I, ,/l for ‘VL’.")[0]
    assert a["action"] == "replace_text" and a["params"]["old"] == "VL"
    b = instrs("(Page 91, Table 26, Case No. 2, col 2) Substitute ‘Discontinuous’ Jor ‘Continuous’.")[0]
    assert b["action"] == "replace_text" and b["params"] == {"old": "Continuous", "new": "Discontinuous"}


def test_several_substitutions_in_one_instruction():
    ii = instrs("(Page 21, clause 8.2.5.4 (b)) Substitute ‘A x’ for ‘B y’ and ‘25 percent’ for ‘20 percent’.")
    assert [(i["params"]["old"], i["params"]["new"]) for i in ii] == [("B y", "A x"), ("20 percent", "25 percent")]
    assert ii[0]["target"]["key"] == ii[1]["target"]["key"] == "8.2.5.4"


def test_line_numbers_are_not_a_clause():
    i = instrs("(Page 29, clause 15.3) Substitute ‘specimens’ for ‘samples’ in lines 2, 6 and 7.")[0]
    assert i["target"]["key"] == "15.3"


def test_insert_following_after_the_words_and_comma_after_verb():
    a = instrs("[ Page 65, clause 34.2.4.1(a), last line ] — Insert the following after the words ‘depth of footing’ :",
               "‘in case of footings on soils’.")[0]
    assert a["action"] == "insert_text" and a["params"]["anchor"] == "depth of footing" and a["params"]["new"] == "in case of footings on soils"
    b = instrs("(Page 74, clause 40.5.2) Substitute, ‘ΣAsv’ for ‘As’ in the formula.")[0]
    assert b["action"] == "replace_text"


def test_add_and_renumber_is_two_instructions_in_order():
    ii = instrs("(Page 15, clause 5.6.3) Add the following after the clause and renumber the existing clause ‘5.7’ as ‘5.8’. ‘5.7 Fibres may be added.’")
    assert [i["action"] for i in ii] == ["renumber", "insert_node"]
    assert ii[0]["target"]["key"] == "5.7" and ii[0]["params"]["new_key"] == "5.8"


def test_damaged_instructions_are_not_guessed():
    for t in ("(Page 37, clause 23.1.2(c)) — Substitute ‘ ? ‘b Hi for ‘x’, ‘b’ for ‘b’ in the formulae",
              "(Page 68, Table 18, col 4) — Substitute ‘–’ for ‘1.0’ against the Load Combination DL + IL.",
              "(Page 13, clause and corresponding Note) Substitute the following for the existing: ‘Silica fume.’"):
        assert instrs(t)[0]["action"] == "unparsed", t


def test_running_head_glued_to_an_instruction_is_dropped():
    i = instrs("(Page 30, Table 11, column 3) Substitute ‘A’ for ‘B’ Amend No.1 to IS 456 : 2000")[0]
    assert i["params"] == {"old": "B", "new": "A"}
    assert len(instrs("Amend Ne. 2 te 1S 486 : 2000")) == 0


def test_two_instruction_lines_run_together_are_cut():
    ii = instrs("(Page 96, G-1.1(a), formula) Substitute ‘Matinfo’r { Page 96, G~1,1(d), last line ]— Substitute ‘38.1’ for ‘39.1’.")
    assert ii[-1]["action"] == "replace_text" and ii[-1]["target"]["key"] == "G.1.1" and ii[-1]["params"]["old"] == "39.1"


def test_header_numbers_damaged_by_ocr():
    i = instrs("( Page 85, clause B-5.5,.2 ) — Substitute the following for the existing formula: ‘A = b’")[0]
    assert i["target"]["key"] == "B.5.5.2"
    j = instrs("(Page 13, Note under clause §,2.1.3, line 5) — Delete the words ‘range from’.")[0]
    assert j["target"]["key"] == "5.2.1.3"


def test_unreadable_year_is_left_empty_and_amendment_is_still_ordered():
    m = detect_meta(T("AMENDMENT NO. 2 SEPTEMBER 2065", "IS 456 : 2000"))
    assert m["year"] is None and m["month"] == 9 and m["date_unreadable"]
    order = sort_amendments([{"id": "a3", "number": 3, "year": 2007, "month": 8}, {"id": "a2", "number": 2, "year": None, "month": 9},
                             {"id": "a1", "number": 1, "year": 2001, "month": 6}])
    assert [a["id"] for a in order] == ["a1", "a2", "a3"]


def test_base_standard_is_read_from_the_repeated_running_head():
    m = detect_meta(T("AMENDMENT 3", "IS 4356 : 2000 PLAIN", "Amend No. 3 to IS 456 : 2000", "text", "Amend No. 3 to IS 456 : 2000"))
    assert "456" in m["base_doc"]


def test_clause_numbers_with_look_alike_digits_follow_the_sequence():
    assert _fix_ocr_number("26.2.8.1 Lap splices", {"clause": "26.2.5"}).startswith("26.2.5.1 ")
    assert _fix_ocr_number("§.§.2 Admixtures", {"clause": "5.5"}).startswith("5.5.2 ")
    assert _fix_ocr_number("6.1.3) Concrete of grades", {"clause": "6.1.2"}).startswith("6.1.3 Concrete")
    assert _fix_ocr_number("26.2.6 Next clause", {"clause": "26.2.5"}) is None


def _master():
    blocks, _ = extract_blocks(os.path.join(FX, "ref_is456.txt"))
    return build_stage1(blocks, {"master_id": "IS 456 : 2000"})


def _apply(doc, *lines):
    p = parse_amendment(T("AMENDMENT NO. 1 MAY 2005", "TO", "IS 456 : 2000 PLAIN AND REINFORCED CONCRETE", *lines))
    return apply_amendments(doc, [{"id": "A1", "label": "Amendment No. 1", "short": "Amd 1", "number": 1, "year": 2005, "month": 5, "instructions": p["instructions"]}])


def test_words_printed_with_ocr_slips_are_found_and_flagged():
    d = stage1()
    row = next(r for r in d["rows"] if r["type"] == "sentence" and "lay length" in text(r))
    word = next(w for w in text(row).split() if len(w) > 6)
    garbled = word.replace("e", "c", 1) if "e" in word else word
    out = _apply(d, f"(Page 2, clause {row['clause_no'].split()[0]}) — Substitute ‘zzzz’ for ‘{garbled}’.")
    e = out["log"][0]
    assert e["status"] == "applied" and e.get("check") and "CHECK" in e["message"]


def test_clause_number_misread_by_ocr_is_resolved_by_the_words():
    d = stage1()
    row = next(r for r in d["rows"] if r["type"] == "sentence" and r["clause_no"] == "1.1")
    phrase = " ".join(text(row).split()[1:4])
    out = _apply(d, f"(Page 2, clause 7.7) — Delete the words ‘{phrase}’.")
    e = out["log"][0]
    assert e["status"] == "applied" and "1.1" in e["message"] and e.get("check")


def test_picture_table_keeps_the_instruction_visible():
    d = stage1()
    t = next(r for r in d["rows"] if r["type"] == "table")
    for v in t["versions"]:
        v["content"]["rows"], v["content"]["image"] = [], "x.png"
    out = _apply(d, f"(Page 2, {t['label']}, col 2) — Substitute ‘aaaa bbbb’ for ‘cccc dddd’.")
    assert out["log"][0]["status"] == "applied" and "picture" in out["log"][0]["message"]
    assert any(r.get("annotations") for r in out["rows"] if r["type"] == "table")


def test_reparse_of_a_corrected_instruction():
    r = reparse_instruction("(Page 30, Table 11, col 3) Substitute ‘fck – 3’ for ‘fck – 4’.")
    assert r[0]["action"] == "replace_text" and r[0]["parser"] == "manual"


# ---------------------------------------------------------------- IS 269 Amendment 1: table rows, cell hints, Annex lists in running text
def _doc269():
    lines = ["1 SCOPE", "1.1 This standard covers cement.", "2 REQUIREMENTS", "2.1 The cement shall conform to Table 1.",
             "Table 1 Chemical requirements",
             "[TABLE]",
             "ANNEX A", "( Clause 2 )", "LIST OF REFERRED INDIAN STANDARDS", "IS No. Title"]
    blocks = [{"kind": "text", "text": t} for t in lines[:5]]
    blocks.append({"kind": "table", "rows": [
        ["Sl No.", "Characteristic (2)", "OPC 33 (3)", "OPC 43 (4)", "OPC 43S (5)"],
        ["i) Ratio of lime to silica", "0.66", "0.66", "0.80"],
        ["v) Total sulphur content, Max", "3.5", "3.5", "3.5"],
    ]})
    blocks += [{"kind": "text", "text": t} for t in lines[6:]]
    blocks.append({"kind": "text", "text": "1344 : 1981 Specification for calcined clay pozzolana (second revision) 2580 : 1995 Textiles Jute sacking bags (third revision) "
                                           "3535 : 1986 Methods of sampling hydraulic cements 4905 : 1968 Methods for random sampling 11652 : 2000 Specification for sacks 12154 1987 Light weight jute bags 12174 1987 Jute synthetic union bags"})
    return build_stage1(blocks, {"master_id": "IS 269 : 2015"})


def _amd269(doc, *lines):
    p = parse_amendment(T("AMENDMENT NO. 1 MAY 2023", "TO", "IS 269 : 2015 ORDINARY PORTLAND CEMENT", *lines))
    return apply_amendments(doc, [{"id": "A1", "label": "Amendment No. 1", "short": "Amd 1", "number": 1, "year": 2023, "month": 5, "instructions": p["instructions"]}])


def test_header_with_nested_brackets_and_dash_splits_correctly():
    i = instrs("[Page 2, Table 1, Sl No. x)] — Insert the following new row:", "(1) (2) (3) (4) ‘ xi) Ground granulate blast furnace slag 5 Conforming to IS 16714’.")[0]
    assert i["action"] == "insert_node" and i["target"]["label"] == "Table 1" and i["params"]["what"] == "row"


def test_compound_delete_insert_renumber_is_not_applied_as_a_delete():
    i = instrs("(Page 2, clause 10.1) — Delete the entries (a) and (c); insert the following; and renumber the existing: ‘d) PP woven sacks, or’.")[0]
    assert i["action"] == "unparsed"


def test_cell_hint_limits_a_substitution_to_one_row_and_column():
    d = _doc269()
    out = _amd269(d, "(Page 3, Table 1, Sl No. (v), col 5) Substitute ‘3.3’ for ‘3.5’.")
    assert out["log"][0]["status"] == "applied" and "1 cell" in out["log"][0]["message"]
    t = next(r for r in out["rows"] if r["type"] == "table" and r["label"] == "Table 1")
    cells = model.current_version(t)["content"]["rows"]
    assert cells[2] == ["v) Total sulphur content, Max", "3.5", "3.5", "3.3"] and cells[1][1] == "0.66"


def test_new_table_row_is_inserted_after_the_named_serial_number():
    d = _doc269()
    out = _amd269(d, "(Page 2, Table 1, Sl No. v)) Insert the following new row:", "(1) (2) (3) ‘ vi) Ground slag 5 Conforming to IS 16714’.")
    assert out["log"][0]["status"] == "applied"
    t = next(r for r in out["rows"] if r["type"] == "table" and r["label"] == "Table 1")
    last = model.current_version(t)["content"]["rows"][-1]
    assert last[0] == "vi)" and "Ground slag" in last[1] and "16714" in last[-1]


def test_annex_entries_inside_running_text_are_deleted_and_substituted():
    d = _doc269()
    out = _amd269(d, "(Page 5, Annex A) Delete ‘2580 : 1985’ and ‘12154 : 1987’ and their title.",
                  "(Page 5, Annex A) Substitute the following two IS No. and their title in place of the existing of 4905 : 1968 and 11562 : 2000 "
                  "‘4905 : 2015 Random Sampling (first revision) 11652 : 2017 Textiles Sacks (third revision)’.")
    assert [e["status"] for e in out["log"]] == ["applied", "applied"], out["log"]
    row = next(r for r in out["rows"] if r["type"] == "sentence" and "1344" in text(r))
    now = text(row)
    assert "2580" not in now and "12154" not in now and "1344 : 1981" in now and "12174" in now
    assert "4905 : 2015 Random Sampling" in now and "11652 : 2017 Textiles Sacks" in now and "1968" not in now
