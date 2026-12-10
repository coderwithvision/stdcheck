"""OCR when the engine runs in a browser / phone app: the page makes the OCR (Tesseract.js) and hands over TSV files."""
import os
import shutil
import tempfile

import pytest

from stdcheck import ocr, pdflayout
from stdcheck.browser_shim import pdf_sha1

SAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")
SCAN = os.path.join(SAMPLES, "IS_383.pdf")
needs_tesseract = pytest.mark.skipif(not ocr.find_tesseract(), reason="Tesseract is not installed")


def _first_scan_pages(path, n=2):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return [i for i, pg in enumerate(pdf.pages[:n]) if ocr.page_problem(pg)]


@pytest.fixture
def browser(monkeypatch, tmp_path):
    monkeypatch.setenv("STDCHECK_OCR_BROWSER", "1")
    monkeypatch.setenv("STDCHECK_OCR_BROWSER_DIR", str(tmp_path / "ocr"))
    monkeypatch.setenv("STDCHECK_OCR_CACHE", str(tmp_path / "cache"))
    return tmp_path / "ocr"


def test_the_browser_is_asked_for_the_scanned_pages_first(browser):
    bad = _first_scan_pages(SCAN)
    assert bad, "the sample should have scanned pages among its first pages"
    with pytest.raises(ocr.NeedsOcr) as e:
        pdflayout.analyse_pdf(SCAN, max_pages=2)
    assert e.value.sha == pdf_sha1(SCAN) and e.value.pages == bad
    assert str(e.value).startswith(ocr.NEEDS_OCR + '{"sha": "')


@needs_tesseract
def test_pages_read_by_the_browser_give_the_same_text_as_the_server(browser, tmp_path, monkeypatch):
    bad = _first_scan_pages(SCAN)
    import pdfplumber
    os.makedirs(browser / pdf_sha1(SCAN))
    with pdfplumber.open(SCAN) as pdf:                      # stand in for Tesseract.js: the same engine, run here page by page
        for n in bad:
            p = tmp_path / f"p{n}.png"
            pdf.pages[n].to_image(resolution=ocr.DPI).save(str(p))
            (browser / pdf_sha1(SCAN) / f"{n}.tsv").write_text(ocr._run(str(p)), encoding="utf-8")
    monkeypatch.delenv("STDCHECK_OCR_BROWSER")
    from stdcheck.extract import extract_blocks
    expect = [b.get("text") for b in extract_blocks(SCAN, None, max_pages=2)[0]]
    monkeypatch.setenv("STDCHECK_OCR_BROWSER", "1")
    got = [b.get("text") for b in extract_blocks(SCAN, None, max_pages=2)[0]]
    assert got == expect and any(got)


def test_a_normal_computer_is_unchanged(monkeypatch):
    monkeypatch.delenv("STDCHECK_OCR_BROWSER", raising=False)
    assert not ocr.in_browser()


def test_page_side_asks_again_after_ocr_and_keeps_results():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(here, "static", "device", "device.js"), encoding="utf-8").read()
    for needle in ("NEEDS_OCR:", "tesseract.js@5", "/tmp/ocr/", "tessedit_pageseg_mode", "indexedDB"):
        assert needle in js
