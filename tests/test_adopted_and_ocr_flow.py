"""IEC/ISO-adopted standards (general standard, other-standard tables, 'Not used' placeholders), figure notes and OCR line flow."""
from stdcheck.parser import detect_master_id, build_rows, _UNUSED_CAP
from stdcheck.references import find_internal_refs, find_general_standard, find_external_refs
from stdcheck.extract import _continues
from stdcheck.amendment_parser import parse_amendment
from stdcheck import model


def blocks(*texts):
    return [{"kind": "text", "text": t} for t in texts]


def test_adopted_standard_identity_comes_from_the_foreword_not_the_first_listed_standard():
    b = blocks("NATIONAL FOREWORD",
               "This Indian Standard which is identical with IEC 60601-2-18 : 2009 'Medical electrical equipment' was adopted.",
               "IS/IEC 60079-6 : 2015 Explosive atmospheres")
    assert detect_master_id(b) == "IEC 60601-2-18"


def test_modified_adoption_is_recognised():
    b = blocks("This standard is a modified adoption of IEC 60601-1 : 2020 Medical electrical equipment.")
    assert detect_master_id(b) == "IEC 60601-1"


def test_table_of_the_general_standard_is_not_looked_for_locally():
    assert find_internal_refs("Symbols (see Table D.1, symbol 28 of the general standard) shall be used.") == []
    assert find_internal_refs("Figure 4 shows the set-up.") == ["Figure 4"]


def test_general_standard_is_named_once_and_found():
    texts = ["For brevity, IEC 60601-1 is referred to in this particular standard as the general standard."]
    assert "60601" in find_general_standard(texts)


def test_tables_of_other_standards_are_not_local_references():
    assert find_internal_refs("according to IEC 60950-1:2005, IEC 60950-1:2005/AMD2:2013, Table 2N meet the needs of Table 12.") == ["Table 12"]
    assert find_internal_refs("see ANSI/AAMI HE-75:2009 [71], subclause 6.2.2.6.5, Table 6.2. Then Table 7 applies.") == ["Table 7"]
    assert find_internal_refs("based on Figure KK.101 of IEC 60601-2-49:2001 [16], shows Figure 3") == ["Figure 3"]


def test_older_edition_mentions_are_not_local_references():
    assert find_internal_refs("In the second edition of this standard, the captions to Figures 43 to 45 referred to joints.") == []


def test_not_used_placeholders_are_not_content_and_raise_no_warning():
    assert [m.group(0) for m in _UNUSED_CAP.finditer("shall not be less than 4 mm. Table 11 – Not used DISTANCES")] == ["Table 11 – Not used"]
    items = [{"t": "para", "key": "8.9", "display": "8.9", "kind": "clause", "label": "", "text": "Table 11 – Not used", "lead_in": ""},
             {"t": "para", "key": "8.9", "display": "8.9", "kind": "clause", "label": "", "text": "Creepage is given in Table 11.", "lead_in": ""}]
    n = iter(range(1, 99))
    rows, warns = build_rows(items, {}, {}, lambda: "r%03d" % next(n))
    assert warns == []
    assert [model.visible_text(r) for r in rows if r["type"] == "sentence"] == ["Creepage is given in Table 11."]


def test_line_ending_mid_sentence_continues_whatever_the_size_misreading():
    assert _continues("The nominal maximum size of coarse aggregate should", "be as large as possible within the limits")
    assert _continues("The details of test are given in 8.1 of IS", "3025 (Part 22).")
    assert not _continues("The aggregate shall be clean.", "be as large as possible")
    assert not _continues("The sample shall be tested", "NOTE 1 This is a note")


def test_ocr_damaged_instruction_lines_are_still_instructions():
    bl = blocks("AMENDMENT NO. 2 SEPTEMBER 2004", "TO", "IS 456 : 2000 PLAIN AND REINFORCED CONCRETE",
                "{Page 16, clause 6.2.2, line 3) -- Substitute ,,28 days'' for ,,7 days''.",
                "(Page 17, clause 6.2.3.1] ~ Substitute the following for the existing clause:",
                "6.2.3.1 The modulus of elasticity shall be as follows.",
                "|Page 30, clause 15.2.2) — Delete.")
    ins = parse_amendment(bl)["instructions"]
    assert [i["action"] for i in ins] == ["replace_text", "replace_node", "delete_node"]
    assert ins[0]["params"] == {"old": "7 days", "new": "28 days"}
