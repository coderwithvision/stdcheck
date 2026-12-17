"""Optional OCR (Tesseract) for PDF pages whose text cannot be read.

Two kinds of page need it:
  * fonts without a Unicode map - the text layer is "(cid:12)(cid:7)..." (some "Print to PDF" files),
  * scanned pages (a picture of the page, with or without a poor hidden OCR layer).

Tesseract must be installed on the machine (https://github.com/UB-Mannheim/tesseract/wiki on Windows).  Without it the
pages are reported as unreadable and nothing is read from them - never garbage.
"""
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

DPI = 300
VERSION = "v3-psm11"            # part of the cache key: change it whenever the OCR settings change
def _workers():
    """OCR threads: up to 4, or STDCHECK_OCR_THREADS (use 1 on a host with little memory)."""
    try:
        return max(1, int(os.environ["STDCHECK_OCR_THREADS"]))
    except (KeyError, ValueError):
        return max(1, min(4, os.cpu_count() or 1))


_WIN_PATHS = (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
              os.path.expanduser(r"~\AppData\Local\Programs\Tesseract-OCR\tesseract.exe"))
_cmd = None


def find_tesseract():
    global _cmd
    if _cmd is None:
        _cmd = os.environ.get("TESSERACT_CMD") or shutil.which("tesseract") or next((p for p in _WIN_PATHS if os.path.exists(p)), "") or ""
    return _cmd or None


def in_browser():
    """True when the engine runs inside a browser or phone app (Pyodide), where the page does the OCR (Tesseract.js) and hands the result over."""
    return sys.platform == "emscripten" or os.environ.get("STDCHECK_OCR_BROWSER") == "1"      # the variable lets the tests act as the browser


def available():
    return bool(find_tesseract()) or in_browser()


def _memory_limit():
    """Memory this process may use, in bytes (container limit), or None."""
    for f in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            v = open(f).read().strip()
            if v.isdigit() and int(v) < 1 << 50:
                return int(v)
        except OSError:
            pass
    return None


def server_ocr_ok():
    """Tesseract on the server is only safe with enough memory and CPU.  On Render's free plan (512 MB, 0.1 CPU) one scanned
    page makes Tesseract plus Python use about 480 MB: the host kills the process, and the browser only sees 'Failed to fetch'.
    STDCHECK_SERVER_OCR=1 switches it on (after moving to a bigger plan), =0 switches it off.  In the browser mode the page does the OCR."""
    v = os.environ.get("STDCHECK_SERVER_OCR")
    if v in ("0", "1"):
        return v == "1"
    lim = _memory_limit()
    if lim is not None and lim < 1_500_000_000:
        return False
    return not (os.environ.get("RENDER") and lim is None)


CID_RE = re.compile(r"\(cid:\d+\)")


def page_problem(page):
    """None when the page text is fine; 'cid' (unmapped fonts), 'scan' (picture of a page) or 'empty'."""
    chars = [c for c in page.chars if c.get("text") is not None]
    n = len(chars)
    if n and sum(1 for c in chars if c["text"].startswith("(cid:")) / n > 0.15:
        return "cid"
    big = [im for im in page.images if (im["x1"] - im["x0"]) > 0.8 * page.width and (im["bottom"] - im["top"]) > 0.8 * page.height]
    if big:                                   # a picture of the whole page: a scan, whatever hidden text rides on it
        return "scan"
    # a scan made of strips or tiles, or a picture with margins: no single image fills the page, but together they cover it
    W, H = float(page.width), float(page.height)
    area = sum(max(0.0, min(im["x1"], W) - max(im["x0"], 0.0)) * max(0.0, min(im["bottom"], H) - max(im["top"], 0.0)) for im in page.images)
    cover = area / (W * H) if W and H else 0.0
    # (a licence stamp such as "Free Standard provided by BIS ..." is real text laid over the picture: it does not make the page a text page)
    if cover >= 0.8 or (cover >= 0.5 and n < 40) or (n < 10 and cover >= 0.1):
        return "scan"
    return None


class UnreadableDocument(Exception):
    pass


BROWSER_DIR = "/tmp/ocr"      # <sha1 of the PDF>/<page index>.tsv, written by the page (device.js)
NEEDS_OCR = "NEEDS_OCR:"


class NeedsOcr(UnreadableDocument):
    """In the browser: these pages must be read by the page first (it OCRs them and asks again).  The message carries a marker the page looks for."""

    def __init__(self, sha, pages):
        self.sha, self.pages = sha, sorted(set(pages))
        super().__init__(NEEDS_OCR + json.dumps({"sha": sha, "pages": self.pages}) + " Scanned pages are being read with OCR on this device.")


def _browser_tsv_path(sha, index):
    return os.path.join(os.environ.get("STDCHECK_OCR_BROWSER_DIR") or BROWSER_DIR, sha, f"{index}.tsv")


def browser_tsv(path, index):
    """The page's own OCR result (TSV text) for page `index` of the PDF at `path`, or None when it has not been made yet."""
    from .browser_shim import pdf_sha1
    f = _browser_tsv_path(pdf_sha1(path), index)
    if not os.path.exists(f):
        return None
    with open(f, encoding="utf-8") as fh:
        return fh.read()


def missing_in_browser(path, pages):
    from .browser_shim import pdf_sha1
    sha = pdf_sha1(path)
    return sha, [n for n in pages if not os.path.exists(_browser_tsv_path(sha, n))]


def _run(img_path):
    cmd = [find_tesseract(), img_path, "stdout", "-l", "eng", "--psm", "11", "--dpi", str(DPI), "tsv"]
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000
    r = subprocess.run(cmd, capture_output=True, timeout=300, **kw)
    if r.returncode != 0:                    # e.g. English language data missing: never treat this as an empty page
        raise RuntimeError("Tesseract failed: " + (r.stderr.decode("utf-8", "replace").strip()[:300] or f"exit code {r.returncode}"))
    return r.stdout.decode("utf-8", "replace")


def diagnose():
    """What the app sees of Tesseract (shown at /api/ocr)."""
    cmd = find_tesseract()
    out = {"found": bool(cmd), "browser_ocr": in_browser(), "path": cmd, "searched": [os.environ.get("TESSERACT_CMD") or "(TESSERACT_CMD not set)", "PATH", *_WIN_PATHS]}
    if cmd:
        kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
        try:
            v = subprocess.run([cmd, "--version"], capture_output=True, timeout=30, **kw)
            out["version"] = (v.stdout or v.stderr).decode("utf-8", "replace").splitlines()[0:1]
            l = subprocess.run([cmd, "--list-langs"], capture_output=True, timeout=30, **kw)
            langs = (l.stdout or l.stderr).decode("utf-8", "replace").splitlines()
            out["languages"] = [x.strip() for x in langs[1:] if x.strip()]
            out["english_ok"] = "eng" in out["languages"]
        except Exception as e:
            out["error"] = str(e)
    return out


def ocr_words(page, dpi=DPI):
    """OCR one pdfplumber page -> [{"text", "x0","x1","top","bottom"}] in PDF points."""
    if in_browser():
        path = getattr(getattr(page.pdf, "stream", None), "name", None)
        idx = getattr(getattr(page, "root_page", page), "page_number", 1) - 1
        tsv = browser_tsv(path, idx) if path else None
        if tsv is None:
            raise NeedsOcr(*missing_in_browser(path, [idx]))
        return parse_tsv(tsv, DPI)
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "p.png")
        page.to_image(resolution=dpi).save(p)
        return parse_tsv(_run(p), dpi)


def parse_tsv(tsv, dpi=DPI):
    k = 72.0 / dpi
    rows = list(csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE))
    words = []
    for r in rows:
        try:
            if int(r["level"]) != 5 or float(r["conf"]) < 20 or not (r["text"] or "").strip():
                continue
            x, y, w, h = (int(r[a]) for a in ("left", "top", "width", "height"))
        except (KeyError, ValueError, TypeError):
            continue
        words.append({"text": r["text"].strip(), "x0": x * k, "x1": (x + w) * k, "top": y * k, "bottom": (y + h) * k})
    return _assign_lines(words)


def _assign_lines(words):
    """Sparse-text OCR (which does not get confused by tables beside text columns) returns single words: group them into
    lines by height.  Both columns of a page fall into the same line group - the layout code splits them again."""
    if not words:
        return words
    ws = sorted(words, key=lambda w: (w["top"] + w["bottom"]) / 2)
    typical = _median([w["bottom"] - w["top"] for w in ws])
    groups = []
    for w in ws:
        cy = (w["top"] + w["bottom"]) / 2
        g = groups[-1] if groups else None
        if g is not None and abs(cy - g["cy"]) <= 0.55 * typical:
            g["w"].append(w)
            g["cy"] = sum((x["top"] + x["bottom"]) / 2 for x in g["w"]) / len(g["w"])
        else:
            groups.append({"cy": cy, "w": [w]})
    for i, g in enumerate(groups):
        for w in g["w"]:
            w["line"] = i
    return words


def _median(v):
    v = sorted(v)
    return v[len(v) // 2]


def _fix_token(t):
    """Tesseract reads a printed clause number '5.2.1' as '§.2.1' (and '5' as 'S' before a dot) in these fonts."""
    if re.match(r"^[§S$]\.\d", t) or re.match(r"^[§$](?=\.?\d|$)", t):
        return "5" + t[1:]
    return t


def words_to_chars(words):
    """One synthetic char per letter, spread over the word box, so the layout code works unchanged.
    All words Tesseract put on one line share one baseline and one size, so line clustering stays stable."""
    by_line = {}
    for w in words:
        by_line.setdefault(w.get("line", id(w)), []).append(w)
    sizes = {}
    for k, ws in by_line.items():
        flat = [w for w in ws if not re.search(r"[gjpqy,;()\[\]/|]", w["text"])] or ws
        base = _median([w["bottom"] for w in flat])
        tall = [w for w in ws if re.search(r"[A-Zbdfhklt0-9]", w["text"]) and not re.search(r"[gjpqy,;()\[\]/|]", w["text"])] or flat
        sizes[k] = (base, max(4.0, round(_median([base - w["top"] for w in tall]) / 0.72, 1)))
    page_size = _median([v[1] for v in sizes.values()]) if sizes else 10
    out = []
    for k, ws in by_line.items():
        # baseline: words without descenders end on it
        base, size = sizes[k]
        if 0.75 * page_size <= size <= 1.6 * page_size or sum(len(w["text"]) for w in ws) < 14:   # body text: one size for the whole page
            size = page_size
        top, bottom = base - size * 0.72, base + size * 0.28
        for w in ws:
            t = _fix_token(w["text"])
            # each word sits on its own baseline: both columns of a page share a line group, but their lines are never exactly level
            wb = w["bottom"] - (0.2 * size if re.search(r"[gjpqy,;()\[\]/|]", t) else 0.0)
            if abs(wb - base) <= 0.6 * size:
                top, bottom = wb - size * 0.72, wb + size * 0.28
            cw = (w["x1"] - w["x0"]) / max(len(t), 1)
            for i, ch in enumerate(t):
                out.append({"text": ch, "x0": w["x0"] + i * cw, "x1": w["x0"] + (i + 1) * cw, "top": top, "bottom": bottom, "size": size,
                            "fontname": "OCR+Body", "upright": True})
            out.append({"text": " ", "x0": w["x1"], "x1": w["x1"], "top": top, "bottom": bottom, "size": size, "fontname": "OCR+Body", "upright": True})
    return out


class PageOCR:
    """OCR results for one PDF, cached on disk (so a re-run or a second look costs nothing)."""

    def __init__(self, path, cache_dir=None):
        h = hashlib.sha1(VERSION.encode())
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(1 << 20), b""):
                h.update(blk)
        self.key = h.hexdigest()[:16]
        # one cache for all projects: the same PDF is often uploaded again (another project, a second look)
        cache_dir = os.environ.get("STDCHECK_OCR_CACHE") or os.path.join(os.path.expanduser("~"), ".stdcheck", "ocr_cache")
        try:
            os.makedirs(cache_dir, exist_ok=True)
        except OSError:
            cache_dir = os.path.join(tempfile.gettempdir(), "stdcheck_ocr_cache")
            os.makedirs(cache_dir, exist_ok=True)
        self.file = os.path.join(cache_dir, f"ocr_{self.key}.json")
        self.cache = {}
        if self.file and os.path.exists(self.file):
            try:
                self.cache = json.load(open(self.file, encoding="utf-8"))
            except Exception:
                self.cache = {}

    def prefetch(self, pdf, pnos, progress=None):
        """OCR several pages at once: render here (one thread), run Tesseract in parallel processes."""
        todo = [n for n in pnos if str(n) not in self.cache]
        if not todo:
            return
        if in_browser():     # the page makes the OCR; ask for what is missing
            path = pdf.stream.name
            sha, missing = missing_in_browser(path, todo)
            if missing:
                raise NeedsOcr(sha, missing)
            for i, n in enumerate(todo):
                self.cache[str(n)] = parse_tsv(browser_tsv(path, n), DPI)
                if progress:
                    progress(i + 1, len(todo))
            self.save()
            return
        with tempfile.TemporaryDirectory() as td, ThreadPoolExecutor(max_workers=_workers()) as ex:
            futs = {}
            for n in todo:
                p = os.path.join(td, f"p{n}.png")
                pdf.pages[n].to_image(resolution=DPI).save(p)
                futs[n] = ex.submit(_run, p)
            for i, (n, f) in enumerate(futs.items()):
                self.cache[str(n)] = parse_tsv(f.result(), DPI)
                if progress:
                    progress(i + 1, len(futs))
        self.save()

    def get(self, pno, page):
        k = str(pno)
        if k not in self.cache:
            self.cache[k] = ocr_words(page)
            self.save()
        return self.cache[k]

    def save(self):
        if self.file:
            try:
                os.makedirs(os.path.dirname(self.file), exist_ok=True)
                json.dump(self.cache, open(self.file, "w", encoding="utf-8"))
            except Exception:
                pass
