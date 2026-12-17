"""Fixes found by checking a stage 4 output against IS 398 (Part 1), its Amd 1, IS 5484:2023 and its Amd 1."""
from stdcheck.parser import drop_section_headings, repair_clause_numbers
from stdcheck.amendment_parser import parse_target, split_units
from stdcheck import referred


def T(*ts):
    return [{"kind": "text", "text": t} for t in ts]


def test_ocr_look_alike_clause_numbers_are_repaired_and_reported():
    out, notes = repair_clause_numbers(T("4.2 Density", "6.3 Constant mass", "4.4 Coefficient", "6 FREEDOM", "6.4 The wires", "7 SIZES"))
    assert [b["text"][:3] for b in out] == ["4.2", "4.3", "4.4", "6 F", "6.1", "7 S"]
    assert len(notes) == 2


def test_correct_numbers_are_left_alone():
    seq = T("5 MATERIAL", "5.1 One", "5.2 Two", "6 NEXT", "6.1 Three", "6.2 Four", "7 LAST", "1.1 something else")
    assert repair_clause_numbers(seq)[0] == seq


def test_section_headings_are_not_glued_to_the_clause_before():
    out = drop_section_headings(T("highest safe operating temperature SECTION 2 MATERIALS", "SECTION 3 DIMENSIONS AND CONSTRUCTION",
                                  "SECTION 6 TABLES [Clauses 7.2.1 and Annex A] SECTION 7 ANNEXURES", "see section 4 of the Act"))
    assert [b["text"] for b in out] == ["highest safe operating temperature", "see section 4 of the Act"]


def test_formula_target_is_the_formula_not_the_clause():
    assert parse_target("Page 4, clause 12.5, formula")["element"] == "formula"
    assert "element" not in parse_target("Page 4, clause 12.5")


def test_uploaded_edition_is_read_from_the_file():
    assert referred._uploaded_id("IS 5484", "2023") == "IS 5484 : 2023"
    assert referred._uploaded_id("IS 5484", None) == ""
