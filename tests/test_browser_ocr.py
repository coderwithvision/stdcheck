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
needs_sample = pytest.mark.skipif(not os.path.exists(SCAN), reason="the sample standards are not in the repository")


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


@needs_sample
def test_the_browser_is_asked_for_the_scanned_pages_first(browser):
    bad = _first_scan_pages(SCAN)
    assert bad, "the sample should have scanned pages among its first pages"
    with pytest.raises(ocr.NeedsOcr) as e:
        pdflayout.analyse_pdf(SCAN, max_pages=2)
    assert e.value.sha == pdf_sha1(SCAN) and e.value.pages == bad
    assert str(e.value).startswith(ocr.NEEDS_OCR + '{"sha": "')


@needs_sample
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
def _scan_pdf(path, layout, stamp=False):
    """A made-up scanned standard page: text drawn into a picture, placed on the page as one picture with margins or in strips.
    The PDF is written by hand (no PDF library needed): grey pictures, deflate-compressed."""
    import zlib

    from PIL import Image, ImageDraw, ImageFont
    W, H = 1240, 1754                                       # A4 at 150 dpi
    im = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("DejaVuSans.ttf", 34)
    except OSError:
        f = ImageFont.load_default()
    for i, t in enumerate(["1 SCOPE", "1.1 This standard covers Portland cement.", "2 REFERENCES", "2.1 The following standards are referred."]):
        d.text((120, 160 + i * 90), t, fill=0, font=f)
    if layout == "margins":                                  # one picture, smaller than the page
        pieces = [(im, 40, 60, 500, 707)]
    else:                                                    # eight full-width strips
        pieces = [(im.crop((0, k * H // 8, W, (k + 1) * H // 8)), 0, 842 - (k + 1) * 842 / 8, 595, 842 / 8) for k in range(8)]
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"]
    xobj = " ".join(f"/Im{i} {5 + i} 0 R" for i in range(len(pieces)))
    content = "".join(f"q {w} 0 0 {h} {x} {y} cm /Im{i} Do Q\n" for i, (_, x, y, w, h) in enumerate(pieces)).encode()
    if stamp:                                                # a licence line printed as real text over the picture
        content += b"BT /F1 10 Tf 40 830 Td (Free Standard provided by BIS via BSB Edge Private Limited to a licensed reader, address 10.0.0.1.) Tj ET\n"
    objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /XObject << {xobj} >> /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> /Contents 4 0 R >>".encode())
    objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream")
    for pic, *_ in pieces:
        raw = zlib.compress(pic.tobytes())
        objs.append(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode /Length %d >>\nstream\n"
                    % (pic.width, pic.height, len(raw)) + raw + b"\nendstream")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    with open(path, "wb") as fh:
        fh.write(bytes(out))


@pytest.mark.parametrize("layout,stamp", [("margins", False), ("strips", False), ("strips", True)])
def test_scans_that_are_not_one_page_sized_picture_are_still_sent_to_ocr(layout, stamp, browser, tmp_path):
    p = str(tmp_path / f"scan_{layout}_{stamp}.pdf")
    _scan_pdf(p, layout, stamp)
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


def test_a_document_with_no_text_at_all_is_sent_to_ocr_whatever_its_pages_hold(browser, tmp_path):
    p = tmp_path / "blank.pdf"                               # no text, no pictures: nothing tells what the pages are, so they are all read with OCR
    body = (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] >>\nendobj\ntrailer\n<< /Root 1 0 R /Size 4 >>\n%%EOF\n")
    p.write_bytes(body)
    with pytest.raises(ocr.NeedsOcr):
        pdflayout.analyse_pdf(str(p))


@pytest.mark.parametrize("env,ok", [("0", False), ("1", True)])
def test_server_ocr_switch(monkeypatch, env, ok):
    monkeypatch.setenv("STDCHECK_SERVER_OCR", env)
    assert ocr.server_ocr_ok() is ok


def test_small_server_tells_the_person_to_switch_to_their_device(monkeypatch, tmp_path):
    if not ocr.find_tesseract():
        pytest.skip("needs tesseract so that the server could have tried")
    monkeypatch.setenv("STDCHECK_SERVER_OCR", "0")
    p = str(tmp_path / "s.pdf")
    _scan_pdf(p, "single")
    with pytest.raises(ocr.UnreadableDocument) as e:
        pdflayout.analyse_pdf(p, str(tmp_path / "a"))
    assert "switch to this device" in str(e.value)


def test_memory_limit_decides(monkeypatch):
    monkeypatch.delenv("STDCHECK_SERVER_OCR", raising=False)
    monkeypatch.setattr(ocr, "_memory_limit", lambda: 512 * 1024 * 1024)
    assert ocr.server_ocr_ok() is False
    monkeypatch.setattr(ocr, "_memory_limit", lambda: 4 * 1024 ** 3)
    assert ocr.server_ocr_ok() is True
