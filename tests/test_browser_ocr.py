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


# ---- scans that are not one page-sized picture --------------------------------------------------------------------------
def _scan_pdf(path, layout):
    """A made-up scanned standard page: text drawn into a picture, placed on the page as one picture with margins, in strips, or full page."""
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    W, H = 1240, 1754                                       # A4 at 150 dpi
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("DejaVuSans.ttf", 34)
    except OSError:
        f = ImageFont.load_default()
    for i, t in enumerate(["1 SCOPE", "1.1 This standard covers the requirements for ordinary Portland cement.",
                           "2 REFERENCES", "2.1 The following standards contain provisions which constitute provisions of this standard."]):
        d.text((120, 160 + i * 90), t, fill=0, font=f)
    c = canvas.Canvas(path, pagesize=(595, 842))
    if layout == "margins":                                  # one picture, smaller than the page
        c.drawImage(ImageReader(im), 40, 60, width=500, height=707)
    elif layout == "strips":                                 # eight full-width strips
        for k in range(8):
            strip = im.crop((0, k * H // 8, W, (k + 1) * H // 8))
            c.drawImage(ImageReader(strip), 0, 842 - (k + 1) * 842 / 8, width=595, height=842 / 8)
    c.showPage(); c.save()


@pytest.mark.parametrize("layout", ["margins", "strips"])
def test_scans_that_are_not_one_page_sized_picture_are_still_sent_to_ocr(layout, browser, tmp_path):
    p = str(tmp_path / f"scan_{layout}.pdf")
    _scan_pdf(p, layout)
    with pytest.raises(ocr.NeedsOcr) as e:                  # asked for OCR, not "no text layer"
        pdflayout.analyse_pdf(p)
    assert e.value.pages == [0]


@needs_tesseract
def test_a_scan_with_margins_is_read_completely_by_ocr(tmp_path, monkeypatch):
    monkeypatch.setenv("STDCHECK_OCR_CACHE", str(tmp_path / "cache"))
    p = str(tmp_path / "scan.pdf")
    _scan_pdf(p, "margins")
    from stdcheck.extract import extract_blocks
    blocks, warns = extract_blocks(p, None)
    text = " ".join(str(b.get("text", "")) for b in blocks)
    assert "SCOPE" in text and "Portland" in text and any("OCR" in w for w in warns)
