"""Inside a browser the page pictures are drawn by pdf.js beforehand; the engine must cut figures out of them correctly."""
import os

import numpy as np
import pdfplumber
import pytest
from PIL import Image

from stdcheck import browser_shim as bs

PDF = os.path.join(os.path.dirname(__file__), "fixtures", "ugly_single.pdf")
if not os.path.exists(PDF):
    PDF = os.path.join(os.path.dirname(__file__), "samples", "IS_383.pdf")


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    """What the page would do: draw every page at BASE_DPI into <sha1>/<index>.png."""
    sha = bs.pdf_sha1(PDF)
    monkeypatch.setattr(bs, "PAGES_DIR", str(tmp_path))
    os.makedirs(tmp_path / sha)
    with pdfplumber.open(PDF) as pdf:
        for i, pg in enumerate(pdf.pages):
            pg.to_image(resolution=bs.BASE_DPI).save(str(tmp_path / sha / f"{i}.png"))
    import pdfplumber.page as pp
    saved = (pp.Page.to_image, pp.CroppedPage.to_image)
    yield
    pp.Page.to_image, pp.CroppedPage.to_image = saved


def test_crop_matches_the_real_renderer(prepared):
    with pdfplumber.open(PDF) as pdf:
        pg = pdf.pages[0]
        box = (40, 60, min(pg.width, 300), min(pg.height, 260))
        want = pg.crop(box).to_image(resolution=140).original.convert("L")      # real pypdfium2
        bs.install()
        got = pg.crop(box).to_image(resolution=140)
        assert abs(got.original.size[0] - want.size[0]) <= 1 and abs(got.original.size[1] - want.size[1]) <= 1
        a, b = np.asarray(got.original.convert("L").resize(want.size), float), np.asarray(want, float)
        assert abs((a < 128).mean() - (b < 128).mean()) < 0.1 * (b < 128).mean() + 0.002    # same amount of ink
        best = min(np.abs(np.roll(a, (dy, dx), (0, 1)) - b).mean() for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2))
        assert best < 16                                                         # same picture up to anti-aliasing and 1 px


def test_whole_page_save_and_sizes(prepared, tmp_path):
    with pdfplumber.open(PDF) as pdf:
        pg = pdf.pages[0]
        bs.install()
        out = tmp_path / "p.png"
        pg.to_image(resolution=72).save(str(out))
        w, h = Image.open(out).size
        assert abs(w - pg.width) <= 1 and abs(h - pg.height) <= 1
        assert pg.to_image(width=300).original.size[0] == 300


def test_missing_picture_is_a_clear_error(prepared, monkeypatch):
    with pdfplumber.open(PDF) as pdf:
        bs.install()
        monkeypatch.setattr(bs, "PAGES_DIR", "/nonexistent")
        with pytest.raises(RuntimeError, match="not prepared"):
            pdf.pages[0].to_image(resolution=100)


def test_only_installed_in_a_browser(monkeypatch):
    import pdfplumber.page as pp
    before = pp.Page.to_image
    assert bs.install_if_browser() is False and pp.Page.to_image is before
