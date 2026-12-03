import pytest

from stdcheck.extract import extract_blocks
from stdcheck.parser import detect_master_id
from stdcheck import referred

def _make_pdf(path, pages):
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(path)
    for i in range(pages):
        c.drawString(72, 600, "IS 12345 : 2020" if i == 0 else "")
        c.drawString(72, 700, f"Page {i + 1} text of the standard")
        c.showPage()
    c.save()


def test_max_pages_reads_only_first_pages(tmp_path):
    pytest.importorskip("reportlab")
    p = str(tmp_path / "t.pdf")
    _make_pdf(p, 20)
    few, _ = extract_blocks(p, None, max_pages=3)
    full, _ = extract_blocks(p, None)
    txt = lambda bl: " ".join(b.get("text", "") for b in bl if b["kind"] == "text")
    assert "Page 3 " in txt(few) and "Page 4 " not in txt(few)
    assert "Page 20 " in txt(full)
    assert referred.detect_std(detect_master_id(few)) == "IS 12345"
