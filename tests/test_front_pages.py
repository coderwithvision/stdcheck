"""Contents pages, bound-in amendment sheets and unreadable fonts (regressions from real referred documents)."""
import os, shutil

import pytest

from stdcheck import ocr
from stdcheck.extract import _contents_pages, _front_amendment_pages, extract_blocks
from stdcheck.parser import build_stage1
from stdcheck.pdflayout import Seg

SAMPLES = os.path.join(os.path.dirname(__file__), "samples")
needs_ocr = pytest.mark.skipif(not ocr.available(), reason="Tesseract OCR is not installed")


def seg(text, top=100):
    class W:                                     # minimal stand-in for a layout word
        pass
    s = Seg.__new__(Seg)
    s.text, s.top, s.bottom, s.x0, s.x1, s.kind = text, top, top + 10, 50, 300, "F"
    return s


def test_front_amendment_sheets_before_the_title_page_are_dropped():
    pages = [[seg("INDIAN STANDARD")], [seg("AMENDMENT NO. 1 JUNE 2001")], [seg("Amend No. 1 to IS 456 : 2000")], [seg("Members")],
             [seg("Indian Standard"), seg("PLAIN AND REINFORCED CONCRETE"), seg("FOREWORD")], [seg("1 SCOPE")]]
    assert _front_amendment_pages(pages, set()) == {1, 2, 3}


def test_a_standard_without_bound_in_amendments_is_untouched():
    pages = [[seg("cover")], [seg("Indian Standard"), seg("FOREWORD")], [seg("1 SCOPE")]]
    assert _front_amendment_pages(pages, set()) == set()


def test_contents_list_pages_are_recognised():
    toc = [seg("CONTENTS")] + [seg(f"{i} Clause title {i} {i + 3}", 100 + 12 * i) for i in range(1, 12)]
    assert _contents_pages([toc, [seg("1 SCOPE")]]) == {0}


@needs_ocr
@pytest.mark.parametrize("pdf,clauses", [("IS_269_2015.pdf", ["1", "2", "3", "4"]), ("IS_383.pdf", ["1", "2", "3"])])
def test_real_referred_pdfs_with_unmapped_fonts_read_cleanly(pdf, clauses):
    path = os.path.join(SAMPLES, pdf)
    if not os.path.exists(path):
        pytest.skip("sample missing")
    blocks, warns = extract_blocks(path)
    assert any("OCR" in w for w in warns)
    rows = build_stage1(blocks, {})["rows"]
    heads = [r["clause_no"] for r in rows if r["type"] == "heading"]
    for c in clauses:
        assert c in heads
    assert not any("(cid:" in "".join(s["text"] for s in r.get("segments", [])) for r in rows)
    assert not any("CONTENTS" in "".join(s["text"] for s in r.get("segments", [])) for r in rows)


def test_unreadable_pdf_is_refused_without_tesseract(monkeypatch):
    path = os.path.join(SAMPLES, "IS_269_2015.pdf")
    if not os.path.exists(path):
        pytest.skip("sample missing")
    monkeypatch.setattr(ocr, "available", lambda: False)
    with pytest.raises(ocr.UnreadableDocument) as e:
        extract_blocks(path)
    assert "Tesseract" in str(e.value)


def test_two_column_standard_with_reference_list_is_not_split_per_line():
    """IS 16544: after the 'IS No. | Title' list of clause 2, the body lines must be joined into paragraphs again."""
    path = os.path.join(SAMPLES, "IS_16544_2016.pdf")
    if not os.path.exists(path):
        pytest.skip("sample missing")
    blocks, _ = extract_blocks(path)
    texts = [b["text"] for b in blocks if b["kind"] == "text"]
    assert any(t.startswith("3.1 Ambient Air") and t.rstrip().endswith("being tested.") for t in texts)
    assert any(t.startswith("For the purpose of this standard the terms and definitions given in IS/ISO 9488") and t.endswith("shall also apply.") for t in texts)


def test_annex_that_is_only_a_ruled_table_is_read_as_a_table():
    path = os.path.join(SAMPLES, "IS_16544_2016.pdf")
    if not os.path.exists(path):
        pytest.skip("sample missing")
    blocks, _ = extract_blocks(path)
    tbl = [b for b in blocks if b["kind"] == "table" and "Annex A" in b["label"]]
    assert tbl and len(tbl[0]["rows"]) >= 10
    assert not any("IS 1 654" in b.get("text", "") or b.get("text", "").endswith("IS") for b in blocks)
