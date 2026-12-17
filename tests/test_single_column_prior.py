"""Layout conventions of Indian Standards: adopted ISO/IEC standards and pre-1990 standards are single column."""
from stdcheck import pdflayout as P
from stdcheck.references import find_internal_refs


def test_adopted_iso_standard_is_single_column():
    assert P.single_column_prior("IS/ISO 9001 : 2015 (Identical with ISO 9001 : 2015) Quality management") == "adopted ISO/IEC standard"
    assert P.single_column_prior("This Indian Standard which is identical with ISO/IEC 27001 : 2013 issued by the") != ""


def test_old_standard_with_foreword_is_single_column_and_new_one_is_not():
    assert "1975" in P.single_column_prior("IS 1234 : 1975\n0. FOREWORD\nThis standard")
    assert P.single_column_prior("IS : 456 - 1964\nFOREWORD\nx")
    assert P.single_column_prior("IS 5484 : 2023\nFOREWORD\nx") == ""
    assert P.single_column_prior("IS 398 (Part 1) : 1996\nFOREWORD\nx") == ""


def test_strict_mode_needs_a_clear_wide_gutter():
    class W:
        def __init__(self, a, b, t=0):
            self.x0, self.x1, self.top, self.text = a, b, t, "w"
    narrow = [[W(50, 290, i), W(300, 540, i)] for i in range(20)]            # 10 pt channel
    wide = [[W(50, 270, i), W(330, 540, i)] for i in range(20)]               # 60 pt channel
    assert P._find_strip(narrow, 600, strict=True) is None
    assert P._find_strip(wide, 600, strict=True) is not None


def test_clause_numbers_after_a_table_number_are_not_tables():
    assert find_internal_refs("as per Table 3, 9.2 and 9.4 and lay direction") == ["Table 3"]
    assert find_internal_refs("given in Tables 9.2 and 9.4") == ["Table 9.2", "Table 9.4"]
    assert find_internal_refs("see Tables 1, 2 and 3") == ["Table 1", "Table 2", "Table 3"]


def test_master_id_comes_from_the_running_title_that_was_removed_from_the_pages():
    from stdcheck.parser import detect_master_id
    blocks = [{"kind": "text", "text": "Specification for cement see IS 1885 (Part 32) : 1993 and others", "running_id": "TS 398 ( Part 1) : 1996"}]
    assert detect_master_id(blocks).replace(" ", "") == "IS398(Part1):1996"
