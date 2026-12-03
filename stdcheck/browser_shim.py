"""Page pictures when the engine runs inside a browser or phone app (Pyodide).

pdfplumber draws pages with pypdfium2, which does not exist for the browser.  Instead the page (JavaScript, pdf.js) draws every
page of the PDF once, before the engine starts, into  /tmp/pages/<sha1 of the PDF>/<page index>.png  at BASE_DPI.  This module
replaces ``Page.to_image`` so that the engine's figure crops, scan analysis and OCR get their pictures from those files.
It changes nothing on a normal computer (it is installed only when Python reports the "emscripten" platform).
"""
import hashlib
import os
import sys

PAGES_DIR = "/tmp/pages"
BASE_DPI = 150
_sha = {}


def pdf_sha1(path):
    """sha1 of the file's bytes (cached by size and modification time)."""
    st = os.stat(path)
    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
    if key not in _sha:
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        _sha[key] = h.hexdigest()
    return _sha[key]


def picture_path(sha, index, base=None):
    return os.path.join(base or PAGES_DIR, sha, f"{index}.png")


class PagePicture:
    """What ``page.to_image(...)`` returns here: ``.original`` (PIL image) and ``.save(path)``."""

    def __init__(self, im):
        self.original = im
        self.annotated = im

    def save(self, dest, format=None, **kw):
        self.original.save(dest, format=format, **kw) if format else self.original.save(dest, **kw)
        return self


def to_image(self, resolution=None, width=None, height=None, antialias=False, force_mediabox=False):
    from PIL import Image
    root = getattr(self, "root_page", self)
    stream = getattr(self.pdf, "stream", None)
    path = getattr(stream, "name", None)
    if not path or not os.path.exists(path):
        raise RuntimeError("The page pictures cannot be found: the PDF file is not on disk.")
    png = picture_path(pdf_sha1(path), root.page_number - 1)
    if not os.path.exists(png):
        raise RuntimeError("The page picture for page %d was not prepared." % root.page_number)
    x0, top, x1, bottom = self.bbox
    if width:
        scale = width / (x1 - x0)
    elif height:
        scale = height / (bottom - top)
    else:
        scale = (resolution or 72) / 72
    k = BASE_DPI / 72
    with Image.open(png) as page_im:
        page_im.load()
        W, H = page_im.size
        box = (max(0, int(round(x0 * k))), max(0, int(round(top * k))), min(W, int(round(x1 * k))), min(H, int(round(bottom * k))))
        im = page_im.crop(box).convert("RGB")
    size = (max(1, int((x1 - x0) * scale)), max(1, int((bottom - top) * scale)))      # truncated, like pypdfium2
    if im.size != size:
        im = im.resize(size, Image.LANCZOS)
    return PagePicture(im)


def install():
    """Replace pdfplumber's page drawing.  Returns the original function (tests put it back)."""
    import pdfplumber.page as pp
    orig = pp.Page.to_image
    pp.Page.to_image = to_image
    if hasattr(pp, "CroppedPage"):
        pp.CroppedPage.to_image = to_image
    return orig


def install_if_browser():
    if sys.platform == "emscripten":
        install()
        return True
    return False
