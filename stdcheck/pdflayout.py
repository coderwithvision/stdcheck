"""Layout-aware PDF reading for Indian Standards.

Handles the two document families we meet:

  * indigenously developed IS     - title page in one column, body in TWO columns; tables and figures
                                    may be full width (between / above / below the columns) or sit inside
                                    one column; amendments are single column.
  * adopted IS (ISO / IEC based)  - mostly one column, clause numbers such as 201.3.215 on a line of
                                    their own, grid tables.

Pipeline for every page
    chars -> (drop watermark) -> visual lines -> words (small caps / sub / superscripts resolved)
          -> split lines at the gutter into segments (full / left / right)
          -> drop running header, footer, page number, publisher boiler-plate
          -> find captioned TABLES (rules + text) and FIGURES (vector drawings / images)
          -> windows of two-column text vs full-width text  -> reading order
    all pages -> paragraphs (typography aware) -> blocks for the parser

Tables and figures are returned as ready-made blocks (label, caption, cell text, notes and an image
of the region) so they never mix with the running text.
"""
import os
import re
from collections import Counter

from .patterns import is_block_start, match_clause

GLYPH_ART_FONT = re.compile(r"MMVariable|Wingdings|Dingbats|Webdings", re.I)
WATERMARK_RE = re.compile(
    r"(provided by BIS|BSB Edge|Free\s+(?:Standard|amendment)|downloaded by|licensed to|for internal use only)", re.I
)
BOILERPLATE_RE = re.compile(
    r"^(?:price\s+group\s*\d*|publication,?\s*bis.*|printed\s+at.*|published\s+by.*|©.*bureau.*|"
    r"bureau\s+of\s+indian\s+standards.*|amendment\s+no\.?\s*\d+\s+to\b.*|\(\s*[A-Z]{2,5}\s*\d+\s*\)|"
    r"(?:page\s*)?\d{1,3}(?:\s*of\s*\d+)?|[ivxlc]{1,6}|[-–]\s*\d+\s*[-–])$",
    re.I,
)
RUNNING_ID_RE = re.compile(r"^(?:IS|ISO|IEC)\b[^a-z]{0,60}$|^IEC\s+\d+.*$|^IS\s+\d+.*:\s*(?:19|20)\d{2}$")
HEADER_BAND, FOOTER_BAND = 0.078, 0.885

_SUP = str.maketrans("0123456789+-−()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁽⁾ⁿ")
_SUB = str.maketrans("0123456789+-−()", "₀₁₂₃₄₅₆₇₈₉₊₋₋₍₎")
_BOLD = re.compile(r"bold|black|heavy", re.I)
_ITAL = re.compile(r"italic|oblique", re.I)
_SC = re.compile(r"[-_]SC\d*|smallcap", re.I)


# =============================================================================== primitives
class Word:
    __slots__ = ("text", "x0", "x1", "top", "bottom", "size", "bold", "italic", "sc")

    def __init__(self, text, x0, x1, top, bottom, size, bold, italic, sc=False):
        self.sc = sc
        self.text, self.x0, self.x1, self.top, self.bottom = text, x0, x1, top, bottom
        self.size, self.bold, self.italic = size, bold, italic


class Seg:
    """One visual line (or half-line when the page has two columns)."""

    def __init__(self, words, side="F"):
        self.words = sorted(words, key=lambda w: w.x0)
        self.side = side                        # F full | L left | R right
        self.flow = None
        self.foot = False
        self.kind = "seg"
        self._fix()

    def _fix(self):
        ws = self.words
        self.x0, self.x1 = min(w.x0 for w in ws), max(w.x1 for w in ws)
        self.top, self.bottom = min(w.top for w in ws), max(w.bottom for w in ws)
        self.size = max(Counter(round(w.size * 2) / 2 for w in ws for _ in w.text).most_common(1)[0][0], 1)
        self.cy = (self.top + self.bottom) / 2
        self.text = " ".join(w.text for w in ws)
        tot = sum(len(w.text) for w in ws) or 1
        self.bold_all = sum(len(w.text) for w in ws if w.bold) >= 0.85 * tot
        self.italic_all = all(w.italic for w in ws)
        self.style_head = sum(len(w.text) for w in ws if w.bold or w.italic) >= 0.85 * tot

    def drop(self, pred):
        self.words = [w for w in self.words if not pred(w)]
        if self.words:
            self._fix()
        return bool(self.words)


def _is_sup_sub(c, base_bottom, ref):
    if c["size"] >= 0.86 * ref:
        return None
    dy = c["bottom"] - base_bottom
    if dy < -1.6:
        return "sup"
    if dy > 0.9:
        return "sub"
    return None


def _build_words(chars, pref=None):
    """chars of ONE visual line -> list[Word]."""
    chars = sorted(chars, key=lambda c: c["x0"])
    solid = [c for c in chars if c["text"].strip()]
    if not solid:
        return []
    ref = sorted(c["size"] for c in solid)[int(0.8 * (len(solid) - 1))]
    big = [c for c in solid if c["size"] >= 0.9 * ref] or solid
    base = sorted(c["bottom"] for c in big)[len(big) // 2]
    words, cur, last = [], [], None

    def flush():
        if cur:
            words.append(cur[:])
            cur.clear()

    for c in chars:
        if not c["text"].strip():
            flush()
            last = None
            continue
        if last is not None and c["x0"] - last["x1"] > max(1.2, 0.26 * ref):
            flush()
        cur.append(c)
        last = c
    flush()
    out = []
    for wc in words:
        txt, run, mode = [], "", None

        def close():
            nonlocal run, mode
            if run:
                if mode == "sup":
                    t = run.translate(_SUP)
                    txt.append(t if all(ch in "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁽⁾ⁿ" for ch in t) else "^" + run)
                elif mode == "sub":
                    t = run.translate(_SUB)
                    txt.append(t if all(ch in "₀₁₂₃₄₅₆₇₈₉₊₋₍₎" for ch in t) else "_" + run)
            run, mode = "", None

        wsizes = sorted(c["size"] for c in wc)
        wref = wsizes[int(0.8 * (len(wsizes) - 1))]
        wbig = [c for c in wc if c["size"] >= 0.9 * wref] or wc
        wbase = sorted(c["bottom"] for c in wbig)[len(wbig) // 2]
        for c in wc:
            is_scfont = bool(_SC.search(c["fontname"]))
            sc = is_scfont and c["size"] < 0.86 * max(ref, pref or 0)
            m = None if (sc or is_scfont or c is wc[0]) else _is_sup_sub(c, wbase, wref)
            if m:
                if mode != m:
                    close()
                mode = m
                run += c["text"]
            else:
                close()
                if is_scfont and c["text"].isalpha():
                    if sc:
                        txt.append(c["text"].lower())
                    elif not txt and not run:
                        txt.append(c["text"].upper())
                    else:
                        txt.append(c["text"])
                else:
                    txt.append(c["text"])
        close()
        text = "".join(txt)
        if not text:
            continue
        bolds = [bool(_BOLD.search(c["fontname"])) for c in wc if c["text"].strip()]
        itals = [bool(_ITAL.search(c["fontname"])) for c in wc if c["text"].strip()]
        out.append(Word(text, min(c["x0"] for c in wc), max(c["x1"] for c in wc), min(c["top"] for c in wc),
                        max(c["bottom"] for c in wc), (max(ref, pref or 0) if any(_SC.search(c["fontname"]) for c in wc) else ref), sum(bolds) > 0.6 * len(bolds), sum(itals) > 0.6 * len(itals),
                        any(_SC.search(c["fontname"]) for c in wc)))
    return out


def _cluster_lines(chars):
    lines = []
    for c in sorted(chars, key=lambda c: (c["top"] + c["bottom"]) / 2):
        cy = (c["top"] + c["bottom"]) / 2
        for L in reversed(lines[-4:]):
            if abs(cy - L["cy"]) <= 0.5 * max(c["size"], L["size"]):
                L["chars"].append(c)
                L["cy"] = (L["cy"] * (len(L["chars"]) - 1) + cy) / len(L["chars"])
                L["size"] = max(L["size"], c["size"])
                break
        else:
            lines.append({"cy": cy, "size": c["size"], "chars": [c]})
    return _absorb_scripts(lines)


def _absorb_scripts(lines):
    """A subscript/superscript that drifted into a line of its own belongs to the line it hangs from."""
    if len(lines) < 2:
        return lines

    def box(L):
        cs = L["chars"]
        return (min(c["x0"] for c in cs), max(c["x1"] for c in cs), min(c["top"] for c in cs), max(c["bottom"] for c in cs))

    boxes = [box(L) for L in lines]
    gone = set()
    for i, L in enumerate(lines):
        x0, x1, t, b = boxes[i]
        small = max(c["size"] for c in L["chars"])
        if len(L["chars"]) > 14:
            continue
        best = None
        for j, M in enumerate(lines):
            if j == i or j in gone or M["size"] < small * 1.18:
                continue
            mx0, mx1, mt, mb = boxes[j]
            overlap = min(b, mb) - max(t, mt)
            if overlap >= 0.45 * (b - t) and mx0 - 4 <= x0 and x1 <= mx1 + 4:
                best = j if best is None or M["size"] > lines[best]["size"] else best
        if best is not None:
            lines[best]["chars"].extend(L["chars"])
            gone.add(i)
            boxes[best] = box(lines[best])
    return [L for i, L in enumerate(lines) if i not in gone]


# =============================================================================== gutter / segments
# a gap between two text columns is at least this wide (points); the gap of one word space (about 3 pt) that happens to fall at
# the same x on several lines of a single-column page - lines cut into text chunks by the PDF producer - is not a gutter
MIN_GUTTER = 8
RUNNING_IDS = {}                      # path -> Counter of running titles removed from the pages of that file


def _clear_gutter(lines, width):
    """True when a wide, empty channel (>= 16 pt) runs down the middle past at least 12 lines with text on both sides."""
    best = 0
    for x in range(int(0.40 * width), int(0.60 * width) - 16, 2):
        n = 0
        for L in lines:
            ws = sorted(L, key=lambda w: w.x0)
            if len(ws) < 2:
                continue
            if any(a < x + 16 and b > x for a, b in ((w.x0, w.x1) for w in ws)):
                continue
            if any(w.x1 <= x for w in ws) and any(w.x0 >= x + 16 for w in ws):
                n += 1
        best = max(best, n)
    return best >= 12


_ISO_ADOPTION = re.compile(r"identical\s+(?:with|to)\s+(?:ISO|IEC)|ISO\s*/\s*IEC\s+\d{3,6}|(?:ISO|IEC)\s+\d{3,6}(?:-\d+)?\s*:\s*(?:19|20)\d\d\s*(?:and\s+(?:ISO|IEC)[^.]{0,40})?"
                           r"[^.]{0,80}(?:has|have)\s+been\s+adopted", re.I | re.S)
_OLD_STD = re.compile(r"\bIS\s*:?\s*\d+[\w()\s.]{0,25}?[-:\u2013]\s*(19[3-8]\d)\b")


def single_column_prior(text):
    """Why a document is probably set in one column, or ''.  Conventions of Indian Standards: ISO/IEC standards adopted as
    Indian Standards keep the single-column ISO layout, and standards from before about 1990 (they open with a Clause 0
    Foreword, and the copies are often poor scans) are single column; newer ones are mostly two columns."""
    t = text or ""
    if _ISO_ADOPTION.search(t):
        return "adopted ISO/IEC standard"
    m = _OLD_STD.search(t)
    if m and re.search(r"(?im)^\s*0\s*\.?\s*FOREWORD\b|^\s*FOREWORD\b", t):
        return f"standard of {m.group(1)}"
    return ""


def _find_strip(lines, width, prior=None, loose=False, strict=False):
    """x-range of the gutter between two text columns, or None for a single-column page.
    strict: the document is probably single column (see single_column_prior), so only a clear, wide gutter counts."""
    if strict and not _clear_gutter(lines, width):
        return None
    spans = []
    for L in lines:
        ws = sorted(L, key=lambda w: w.x0)
        spans.append([(w.x0, w.x1) for w in ws])
    lo, hi = int(0.36 * width), int(0.64 * width)
    best, scores = 0, {}
    for x in range(lo, hi):
        n = n_over = 0
        for sp in spans:
            if len(sp) < 2:
                continue
            over = any(a < x < b for a, b in sp)
            if over:
                n_over += 1
                continue
            la = [a for a, b in sp if b <= x]
            rb = [b for a, b in sp if a >= x]
            if la and rb and (x - min(la)) >= 0.27 * width and (max(rb) - x) >= 0.27 * width:
                n += 1
        # a gap between table columns also has words on both sides, but other rows run through it: rank by what crosses
        scores[x] = n
        best = max(best, n)
    if prior is not None:
        px = int((prior[0] + prior[1]) / 2)
        n_over = 0
        for sp in spans:
            if len(sp) >= 2 and any(a < px < b for a, b in sp):
                n_over += 1
        if scores.get(px, 0) >= 6 and scores.get(px, 0) >= 0.5 * n_over:
            return prior
        # two columns under a table / title block: a run of consecutive lines that all keep clear of the gutter, most of them
        # with text on both sides (short last lines of paragraphs keep clear on one side only)
        ordered = sorted(lines, key=lambda L: min(w.top for w in L))
        run = both = best_run = 0
        for L in ordered:
            sp = [(w.x0, w.x1) for w in L]
            if any(a < px < b for a, b in sp):
                run = both = 0
                continue
            run += 1
            if any(b <= px for a, b in sp) and any(a >= px for a, b in sp):
                both += 1
            if run >= 6 and both >= 4:
                best_run = max(best_run, run)
        if best_run:
            return prior
    if best < 4:
        return None
    def runs_at(frac):
        ok = [x for x, n in scores.items() if n >= frac * best]
        if not ok:
            return None
        runs, cur = [], [ok[0]]
        for x in ok[1:]:
            if x - cur[-1] <= 1:
                cur.append(x)
            else:
                runs.append(cur)
                cur = [x]
        runs.append(cur)
        return max(runs, key=lambda r: (len(r), -abs((r[0] + r[-1]) / 2 - width / 2)))

    run = runs_at(0.92)
    if run is not None and len(run) >= MIN_GUTTER:
        return (run[0], run[-1])
    if not loose:
        return None
    # scans: the gutter wanders by a few points from line to line, so its peak is narrow; take the plateau under 75% of the peak
    run = runs_at(0.75)
    if run is None or len(run) < 4:
        return None
    top = max(scores[x] for x in run)
    core = [x for x in run if scores[x] >= 0.85 * top] or run
    return (core[0], core[-1]) if len(core) >= 4 else (run[0], run[-1])


def _segments(lines, strip):
    segs = []
    for words in lines:
        if not words:
            continue
        if strip is None:
            segs.append(Seg(words, "F"))
            continue
        a, b = strip
        gw = max(b - a, 1.0)

        def straddles(w):                       # a word that really sits in the gutter (OCR boxes may touch it by a point or two)
            return min(w.x1, b) - max(w.x0, a) > 0.4 * gw and (w.x0 < a + 0.3 * gw or w.x1 > b - 0.3 * gw or (w.x0 + w.x1) / 2 > a and (w.x0 + w.x1) / 2 < b)

        if any(straddles(w) for w in words):
            segs.append(Seg(words, "F"))
            continue
        mid = (a + b) / 2
        left = [w for w in words if (w.x0 + w.x1) / 2 < mid]
        right = [w for w in words if (w.x0 + w.x1) / 2 >= mid]
        if left:
            segs.append(Seg(left, "L"))
        if right:
            segs.append(Seg(right, "R"))
    return segs


# =============================================================================== header / footer
def _norm_hf(s):
    """Key of a running head / foot: digits and the letters OCR confuses with them are folded, punctuation dropped,
    so that '2116 BIS/07-4', '2116 BiS/O7-~14' and '2116 BIS/07-12' are one repeated line."""
    t = s.strip().lower().translate({ord("o"): "0", ord("i"): "1", ord("l"): "1", ord("|"): "1", ord("!"): "1", ord("s"): "5"})
    t = re.sub(r"\d+", "#", t)
    return re.sub(r"#+", "#", re.sub(r"[^a-z#]", "", t))


def _low_running_id(s, H):
    """'IS 398 ( Part 1) : 1996' printed at the top of a scanned page, below the margin the text-layer bands assume."""
    t = s.text.strip()
    return len(t) < 45 and bool(RUNNING_ID_RE.match(t)) and bool(re.search(r"(?:19|20)\d{2}\s*$", t)) and (s.bottom <= 0.25 * H or s.top >= 0.9 * H)


def _band_texts(pages_segs, heights):
    counter = Counter()
    for segs, H in zip(pages_segs, heights):
        seen = {_norm_hf(s.text) for s in segs if s.bottom <= HEADER_BAND * H or s.top >= FOOTER_BAND * H}
        seen |= {_norm_hf(s.text) for s in segs if _low_running_id(s, H)}       # scans: the running title sits lower on the page
        counter.update(seen)
    n = len(pages_segs)
    return {k for k, c in counter.items() if k and n >= 2 and c >= max(min(n, 3), 0.35 * n)}


BAND_DROP = re.compile(r"(^\W*\d{3,5}\s*B[i1I]S\b|\bIEC\s*(?:20\d\d|19\d\d)\b|\bCSV\b|^\+?AMD\d|\u00a9|\bBIS\s*20\d\d|^\s*\u2013?\s*\d+\s*\u2013?\s+(?:IS|IEC)\b|^(?:IS|IEC)\s+[\d(].*\s\u2013?\s*\d+\s*\u2013?$)", re.I)


def _is_boilerplate(s, H, repeated):
    t = s.text.strip()
    in_head = s.bottom <= HEADER_BAND * H
    in_foot = s.top >= FOOTER_BAND * H
    if BOILERPLATE_RE.match(t) and (in_head or in_foot or re.match(r"(?i)(price group|publication|amendment no)", t)):
        return True
    if (in_head or in_foot) and (_norm_hf(t) in repeated or RUNNING_ID_RE.match(t)):
        return True
    if (in_head or in_foot) and len(t) < 130 and BAND_DROP.search(t):
        return True
    if _low_running_id(s, H) and _norm_hf(t) in repeated:
        return True
    if RUNNING_ID_RE.match(t) and re.search(r":\s*(?:19|20)\d{2}\s*$", t) and len(t) < 40 and (s.bottom <= 0.12 * H or s.top >= 0.86 * H):
        return True                         # "IS 269 : 2015" printed a little lower (scans / OCR)
    if not t.strip():
        return True
    return False


# =============================================================================== graphics
def _rules(page):
    """Horizontal and vertical rules as (x0,x1,top,bottom) from lines and thin rectangles."""
    sc = getattr(page, "_scan", None)
    if sc is not None:                               # scanned page: rules found from the picture
        return list(sc[0]), list(sc[1])
    hs, vs = [], []
    for l in page.lines:
        w, h = l["x1"] - l["x0"], l["bottom"] - l["top"]
        if h < 1.6 and w > 3:
            hs.append((l["x0"], l["x1"], l["top"], l["bottom"]))
        elif w < 1.6 and h > 3:
            vs.append((l["x0"], l["x1"], l["top"], l["bottom"]))
    for r in page.rects:
        w, h = r["x1"] - r["x0"], r["bottom"] - r["top"]
        if h < 2.2 and w > 3:
            hs.append((r["x0"], r["x1"], r["top"], r["bottom"]))
        elif w < 2.2 and h > 3:
            vs.append((r["x0"], r["x1"], r["top"], r["bottom"]))
    return hs, vs


def _merge_h(hs, tol=2.5):
    by = {}
    for x0, x1, t, b in hs:
        by.setdefault(round(t / 1.5), []).append((x0, x1, t, b))
    out = []
    for key in sorted(by):
        segs = sorted(by[key])
        cur = list(segs[0])
        for x0, x1, t, b in segs[1:]:
            if x0 <= cur[1] + tol:
                cur[1] = max(cur[1], x1)
                cur[3] = max(cur[3], b)
            else:
                out.append(tuple(cur))
                cur = [x0, x1, t, b]
        out.append(tuple(cur))
    return sorted(out, key=lambda r: r[2])


def _graphic_items(page):
    sc = getattr(page, "_scan", None)
    if sc is not None:
        return list(sc[2])
    items = []
    for k in ("curves", "lines", "rects", "images"):
        for o in getattr(page, k):
            w, h = o["x1"] - o["x0"], o["bottom"] - o["top"]
            if k in ("lines", "rects") and (h < 1.6 or w < 1.6) and max(w, h) > 150:
                continue                        # long rules
            items.append((o["x0"], o["top"], o["x1"], o["bottom"]))
    return items


def _cluster_boxes(items, pad=5):
    """Union-find over bounding boxes closer than `pad`; returns list of bboxes."""
    if not items:
        return []
    cell = 14
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    grid = {}
    for i, (x0, t, x1, b) in enumerate(items):
        for gx in range(int((x0 - pad) // cell), int((x1 + pad) // cell) + 1):
            for gy in range(int((t - pad) // cell), int((b + pad) // cell) + 1):
                grid.setdefault((gx, gy), []).append(i)
    for ids in grid.values():
        r = find(ids[0])
        for j in ids[1:]:
            rj = find(j)
            if rj != r:
                parent[rj] = r
    boxes = {}
    for i, (x0, t, x1, b) in enumerate(items):
        r = find(i)
        if r in boxes:
            a = boxes[r]
            boxes[r] = [min(a[0], x0), min(a[1], t), max(a[2], x1), max(a[3], b)]
        else:
            boxes[r] = [x0, t, x1, b]
    return [tuple(v) for v in boxes.values()]


# =============================================================================== captions
CAP_START = re.compile(
    r"^(?P<kind>Tab[l1I]e|F[iIl1][gcaq9e](?:ure)?s?\.?)\s*(?P<label>(?:[A-Z]{1,2}[.\-])?\d+(?:\.\d+)*[A-Za-z]?)(?![\w,;)])\s*(?P<sep>[—–:.\-]*)\s*(?P<title>.*)$",
    re.I,
)
_VERBY = re.compile(r"\b(shall|should|must|is|are|was|were|will)\b")          # lower case only: "IS 456" in a title is not a verb


def _title_like(title):
    """Title Case or ALL CAPS (a caption title), as opposed to the lower-case run-on of a sentence."""
    ws = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]*", title) if len(w) > 2]
    if not ws:
        return False
    cap = sum(1 for w in ws if w[0].isupper())
    return cap >= 0.6 * len(ws)


def _caption_of(seg, near=None, scan=False):
    """`near(seg, kind)` -> True when a ruled frame (tables) or a drawing (figures) sits right next to the line;
    that lets an unstyled but otherwise caption-like line (plain Word documents) count as a caption."""
    m = CAP_START.match(seg.text.strip())
    if not m:
        return None
    title = m.group("title").strip()
    kind = "table" if m.group("kind").lower().startswith("tab") else "figure"
    first = seg.words[0]
    styled = first.bold or first.sc or seg.bold_all
    if styled:
        # a bold / small-capital caption may be long and wrap ("...CLASS I ME EQUIPMENT," / "with or without APPLIED PART") and may contain
        # "that are likely to be touched": only an absurd length rules it out
        if len(title.split()) > 60:
            return None
    elif _VERBY.search(title) or (title.endswith(",") and len(title.split()) > 9) or len(title.split()) > 24:
        return None
    if title and title[0].islower():
        return None
    # a caption is styled (bold / small caps) or centred on its own; a sentence that merely starts with "Table 2" is not
    if not styled:
        one_line = (seg.bottom - seg.top) < 1.8 * max(seg.size, 1)
        bare = not title and bool(re.fullmatch(r"F[iIl1][gcaq9e]\.?\s*\d+[A-Za-z]?", seg.text.strip(), re.I))      # "Fig. 8" alone under a drawing
        bare_t = not title and bool(re.fullmatch(r"Table\s*[A-Z]?\d+[A-Za-z]?", seg.text.strip(), re.I))        # "Table 16A" alone, no full stop (a wrapped "...Table 24." is a reference)
        # on a scan nothing is bold: a line made of caption + a Title-Case / ALL-CAPS title, standing alone, is enough
        titled = len(title.split()) >= 2 and _title_like(title) and one_line and not title.endswith(".") and scan
        if not (near and one_line and (1 <= len(title.split()) <= 14 or bare or (kind == "table" and bare_t)) and near(seg, kind + ("-bare" if bare else ""))) and not titled:
            return None
    label = m.group("label").replace("-", ".")
    label = label.upper() if label[0].isalpha() else label
    return {"kind": kind, "label": ("Table " if kind == "table" else "Figure ") + label,
            "title": title.rstrip("."), "bold": bool(styled)}


_PUA = {"\uf0fc": "\u2713", "\uf0fb": "\u2717", "\uf0e8": "\u2192", "\uf0e0": "\u2192", "\uf0ea": "\u2191", "\uf0eb": "\u2193", "\uf0b7": "\u2022", "\uf02d": "-", "\uf0a7": "\u25aa"}


def _clean_pua(t):
    return "".join(_PUA.get(ch, "" if "\ue000" <= ch <= "\uf8ff" else ch) for ch in t)


def _tidy_title(t):
    t = re.sub(r"\s+", " ", t).strip(" —–-:.")
    return t[:1].upper() + t[1:] if t else t


# =============================================================================== tables
def _cells_from_grid(page, bbox):
    """Cell text via pdfplumber's lattice finder for fully ruled tables."""
    try:
        crop = page.crop((max(bbox[0] - 1, 0), max(bbox[1] - 1, 0), min(bbox[2] + 1, page.width), min(bbox[3] + 1, page.height)))
        tbls = crop.find_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines", "snap_tolerance": 3, "join_tolerance": 3,
                                 "intersection_tolerance": 3})
        if not tbls:
            return None
        t = max(tbls, key=lambda x: (x.bbox[2] - x.bbox[0]) * (x.bbox[3] - x.bbox[1]))
        rows = [[re.sub(r"\s+", " ", (c or "")).strip() for c in r] for r in t.extract()]
        rows = [r for r in rows if any(r)]
        return rows or None
    except Exception:
        return None


def _phrases(seg, gap=3.8):
    """Merge neighbouring words of a line into phrases (one per cell candidate)."""
    out, cur = [], None
    for w in seg.words:
        if cur and w.x0 - cur[1] <= gap:
            cur[1] = w.x1
        else:
            cur = [w.x0, w.x1]
            out.append(cur)
    return out


def _find_columns(segs, x0, x1, ncols=None):
    """x positions of the vertical valleys separating table columns.

    A valley is an x-range crossed by (almost) no line of the table body."""
    segs = [s for s in segs if s.words]
    if len(segs) < 2:
        return []
    xs = [x0 + i * 0.5 for i in range(int((x1 - x0) / 0.5) + 1)]
    cross = [0] * len(xs)
    for s in segs:
        for a, b in _phrases(s):
            for i in range(max(0, int((a - x0) / 0.5)), min(len(xs), int((b - x0) / 0.5) + 1)):
                cross[i] += 1
    thr = max(0, int(0.07 * len(segs)))
    valleys, i = [], 0
    while i < len(xs):
        if cross[i] <= thr:
            j = i
            while j + 1 < len(xs) and cross[j + 1] <= thr:
                j += 1
            a, b = xs[i], xs[j]
            inner = a > x0 + 6 and b < x1 - 6
            if inner and (b - a) >= 3.0:
                valleys.append((a, b, min(cross[i:j + 1])))
            i = j + 1
        else:
            i += 1
    if ncols and len(valleys) > ncols - 1:
        valleys = sorted(valleys, key=lambda v: (v[2], -(v[1] - v[0])))[: ncols - 1]
        valleys.sort()
    return [(a + b) / 2 for a, b, _ in valleys]


_ENUM = re.compile(r"^\(?\d{1,2}\)?(?:\s+\(?\d{1,2}\)?)+$")
_ROW_MARK = re.compile(r"^(?:\(?[a-z]{1,3}\)|\(?[ivx]{1,5}\)|\(?\d{1,2}\)|[a-z]\.|\d+\.)$", re.I)
_NOTE_HEAD = re.compile(r"^NOTES?\b", re.I)


def _cells(seg, seps):
    ncol = len(seps) + 1
    cells = [[] for _ in range(ncol)]
    for w in seg.words:
        mid = (w.x0 + w.x1) / 2
        cells[sum(1 for s in seps if mid > s)].append(w.text)
    return [" ".join(c) for c in cells]


def _table_rows(body, header_end, seps):
    """body: table segs (top->bottom), without notes.  -> list of rows (header rows first)."""
    ncol = len(seps) + 1
    head = [""] * ncol
    rows = []
    pitch = sorted(b.top - a.top for a, b in zip(body, body[1:]) if b.top - a.top > 1)
    med = pitch[len(pitch) // 2] if pitch else 10
    prev_bottom = None
    for s in body:
        cells = _cells(s, seps)
        first = next((i for i, c in enumerate(cells) if c), None)
        if first is None:
            continue
        if s.bottom <= header_end + 0.5:
            for i, c in enumerate(cells):
                if c:
                    head[i] = (head[i] + " " + c).strip()
            prev_bottom = s.bottom
            continue
        marker = bool(_ROW_MARK.match(cells[first].split(" ")[0])) and first <= 1
        gap = (s.top - prev_bottom) if prev_bottom is not None else 99
        new_row = (not rows) or (first == 0 and (marker or gap > 0.35 * med)) or (marker and first == 1 and not cells[0]) or gap > 0.7 * med
        if new_row:
            rows.append(cells)
        else:
            for i, c in enumerate(cells):
                if c:
                    rows[-1][i] = (rows[-1][i] + " " + c).strip()
        prev_bottom = s.bottom
    out = []
    if any(head):
        out.append(head)
    return out + rows


def _group_notes(lines_text):
    notes, cur, last = [], None, 0
    for t in lines_text:
        t = t.strip()
        if not t or re.fullmatch(r"NOTES?\s*[\u2014\u2013:.\-]?", t, re.I):
            continue
        m = re.match(r"^NOTES?\s*(?:[\u2014\u2013:\-.]\s*)?(?:(\d{1,2})\s+)?(.*)$", t, re.I)
        if m:
            cur = {"label": "Note " + m.group(1) if m.group(1) else "Note", "text": m.group(2).strip()}
            last = int(m.group(1)) if m.group(1) else last
            notes.append(cur)
            continue
        m = re.match(r"^(\d{1,2})\s+(?=\S)(.*)$", t)
        if m and int(m.group(1)) == last + 1:
            last = int(m.group(1))
            cur = {"label": "Note " + m.group(1), "text": m.group(2).strip()}
            notes.append(cur)
        elif cur is not None:
            cur["text"] = (cur["text"] + " " + t).strip()
        else:
            cur = {"label": "Note", "text": t}
            notes.append(cur)
    return notes


def _fix_overstrike(chars, page):
    """'+' with a short rule beneath is a plus-minus sign; '<' / '>' with one is <= / >= (drawn, not typed)."""
    marks = []
    for o in list(page.lines) + list(page.rects):
        w, h = o["x1"] - o["x0"], o["bottom"] - o["top"]
        if 2.0 <= w <= 9 and h <= 1.3:
            marks.append((o["x0"], o["x1"], o["top"]))
    if not marks:
        return chars
    out = []
    for c in chars:
        t = c["text"]
        if t in ("+", "<", ">"):
            cx = (c["x0"] + c["x1"]) / 2
            hit = any(a - 1.5 <= cx <= b + 1.5 and c["top"] + 0.55 * (c["bottom"] - c["top"]) <= y <= c["bottom"] + 2.6 for a, b, y in marks)
            if hit:
                c = dict(c)
                c["text"] = {"+": "\u00b1", "<": "\u2264", ">": "\u2265"}[t]
        out.append(c)
    return out


_STUB_RE = re.compile(r"^(?:Tab[l1I]e|F[iIl1][gcaq9e](?:ure)?s?)\.?$", re.I)


def _join_caption_stubs(segs):
    """OCR sets 'FIG.' (a bigger small-capital) a few points off the baseline of the rest of its caption, so the line
    comes out in two pieces: 'FIG.' alone and '1 MINIMUM DIMENSIONS ...'.  Glue a lone Table/Fig word to the
    segment right after it on the same visual line (number following)."""
    glue = {}                                       # id(stub) -> following seg
    for a in segs:
        if len(a.words) != 1 or not _STUB_RE.match(a.text.strip()):
            continue
        best, bgap = None, 99
        for b in segs:
            if b is a or id(b) in glue.values():
                continue
            v = min(a.bottom, b.bottom) - max(a.top, b.top)
            gap = b.x0 - a.x1
            if v >= 0.35 * min(a.bottom - a.top, b.bottom - b.top) and -2 <= gap <= 14 and gap < bgap and re.match(r"^[A-Z]{0,2}[.\-]?\d", b.text.strip()):
                best, bgap = b, gap
        if best is not None:
            glue[id(a)] = best
    if not glue:
        return segs
    eaten = {id(b) for b in glue.values()}
    out = []
    for a in segs:
        if id(a) in eaten:
            continue
        if id(a) in glue:
            b = glue[id(a)]
            out.append(Seg(list(a.words) + list(b.words), b.side if b.side == a.side else "F"))
        else:
            out.append(a)
    return out


def _split_multi_captions(segs):
    """Two captions side by side ('FIG. 18 LOADING ON STAIRS WITH OPEN WELLS      FIG. 19 LOADING ON STAIRS BUILT INTO WALLS')
    come out as one line; cut it where the second caption starts (a clear gap before 'Fig./Table n')."""
    out = []
    for s in segs:
        ws = s.words
        cut = None
        for k in range(1, len(ws)):
            if ws[k].x0 - ws[k - 1].x1 >= 8 and CAP_START.match(" ".join(w.text for w in ws[k:k + 3])) and CAP_START.match(" ".join(w.text for w in ws)) :
                cut = k
                break
        if cut is None:
            out.append(s)
            continue
        out.append(Seg(ws[:cut], s.side))
        out.append(Seg(ws[cut:], s.side))
    return out


_NUMFIX = [
    (re.compile(r"^(\d{1,2}(?:\.\d+)+)[,;:]$"), r"\1"),                       # "13.3," -> "13.3"
    (re.compile(r"^(\d{1,2}(?:\.\d+)+)[,;:](\d+(?:\.\d+)*)\.?$"), r"\1.\2"),     # "24.4:1" -> "24.4.1"
    (re.compile(r"^[lI|](\.\d+(?:\.\d+)*)$"), r"1\1"),                       # "l.2" -> "1.2"
    (re.compile(r"^(\d{1,2})[,;:]\.?(\d+(?:\.\d+)*)$"), r"\1.\2"),             # "10,2.3" -> "10.2.3"
]


def _repair_numbering(segs):
    """OCR turns the full stops of a clause number into commas / colons ('13.3, Compaction', '24.4:1 Restrained slab').
    Only the first word of a line is touched, and only when it looks like a clause number with a stray mark."""
    for sg in segs:
        w = sg.words[0]
        for pat, rep in _NUMFIX:
            t = pat.sub(rep, w.text)
            if t != w.text:
                w.text = t
                sg._fix()
                break
    return segs


_HEAD_CLAUSE = re.compile(r"^(?P<h>(?P<n>\d{1,2})\s+(?:[A-Z][A-Z\-,&']{2,}\s+){0,5}[A-Z][A-Z\-,&']{2,})\s+(?P<c>(?P=n)\.\d+(?:\.\d+)*)\.?\s+\S")


def _split_heading_clause(segs):
    """'21 FIRE RESISTANCE 21.1 Any structural element ...' - a heading and its first clause read as one line; cut before '21.1'."""
    out = []
    for sg in segs:
        m = _HEAD_CLAUSE.match(sg.text.strip())
        if m and len(sg.words) > 3:
            k = None
            for j, w in enumerate(sg.words):
                if j > 0 and w.text.rstrip(".") == m.group("c"):
                    k = j
                    break
            if k:
                out.append(Seg(sg.words[:k], sg.side))
                out.append(Seg(sg.words[k:], sg.side))
                continue
        out.append(sg)
    return out


def _merge_lr(segs):
    """A full-width table line may have been cut at the column gutter; glue the halves of one line together."""
    out, used = [], set()
    ss = sorted(segs, key=lambda s: s.cy)
    for i, a in enumerate(ss):
        if i in used:
            continue
        words = list(a.words)
        for j in range(i + 1, len(ss)):
            b = ss[j]
            if j not in used and abs(b.cy - a.cy) <= 2.2 and b.side != a.side:
                words += b.words
                used.add(j)
        out.append(Seg(words, "F") if len(words) != len(a.words) else a)
    return sorted(out, key=lambda s: s.top)


def _extract_table(page, cap_seg, segs, hs, vs, next_cap_top, body_size, strip, capmeta):
    """Return (table dict, consumed segs, bbox) or None.  A table is anchored on its caption and its first rule."""
    cands = [r for r in hs if r[2] >= cap_seg.bottom - 2 and r[2] <= cap_seg.bottom + 70 and (r[1] - r[0]) > 60
             and r[1] >= cap_seg.x0 and r[0] <= cap_seg.x1]
    if not cands:
        return None
    first = min(cands, key=lambda r: r[2])
    tx0, tx1 = first[0] - 2.5, first[1] + 2.5
    chain = [r for r in hs if r[2] >= first[2] - 1 and r[2] < next_cap_top and r[0] >= tx0 and r[1] <= tx1 and r[2] - first[2] < 760]
    if first not in chain:
        chain.append(first)
    chain.sort(key=lambda r: r[2])
    keep = [chain[0]]
    for r in chain[1:]:
        if r[2] - keep[-1][2] > 470:
            break
        keep.append(r)
    bottom = keep[-1][3]
    in_box = lambda s: s.x1 >= tx0 and s.x0 <= tx1 and s is not cap_seg
    inside = sorted([s for s in segs if in_box(s) and first[2] - 1 <= s.top and s.bottom <= bottom + 1.5], key=lambda s: s.top)
    cap_lines = sorted([s for s in segs if in_box(s) and cap_seg.top - 1 <= s.top and s.bottom <= first[2] + 1], key=lambda s: s.top)
    # NOTE block sitting inside the ruled frame
    note_segs = []
    for i, s in enumerate(inside):
        if _NOTE_HEAD.match(s.text.strip()) and s.top > first[2] + 8:
            note_segs = inside[i:]
            inside = inside[:i]
            break
    # notes below the bottom rule
    cursor = max([bottom] + [s.bottom for s in note_segs])
    for s in sorted([s for s in segs if in_box(s) and s.top >= bottom - 0.5 and s.top < next_cap_top and s not in note_segs], key=lambda s: s.top):
        if s.top - cursor > 14:
            break
        small = s.size <= body_size - 0.9
        if small or _NOTE_HEAD.match(s.text.strip()) or note_segs:
            if match_clause(s.text) and not small:
                break
            note_segs.append(s)
            cursor = s.bottom
        else:
            break
    consumed = [cap_seg] + cap_lines + inside + note_segs
    inside, note_segs, cap_lines = _merge_lr(inside), _merge_lr(note_segs), _merge_lr(cap_lines)
    bbox = (tx0, cap_seg.top - 1, tx1, max([bottom] + [s.bottom for s in note_segs]) + 1)
    # ---- header boundary: enumerator row "(1) (2) (3)", else second rule
    header_end = first[2]
    enum = [s for s in inside if _ENUM.match(s.text.strip())]
    if enum:
        header_end = max(s.bottom for s in enum)
    elif len(keep) >= 3:
        header_end = keep[1][2]
    vert = [v for v in vs if v[0] >= tx0 and v[1] <= tx1 and v[2] >= first[2] - 3 and v[3] <= bottom + 3 and (v[3] - v[2]) > 8]
    rows = None
    if len({round((v[0] + v[1]) / 2) for v in vert}) >= 3:
        rows = _cells_from_grid(page, (tx0, first[2], tx1, bottom))
        if rows and note_segs and any(_NOTE_HEAD.match(r[0] or "") or (len(r) > 1 and _NOTE_HEAD.match(r[1] or "")) for r in rows):
            rows = None
    if rows is None:
        ncols = None
        if enum:
            ncols = len(enum[0].words)
        seps = _find_columns([s for s in inside if s.top > header_end] or inside, tx0, tx1, ncols)
        rows = _table_rows(inside, header_end, seps) if seps else [[s.text] for s in inside]
    title = capmeta["title"]
    clause_ref = ""
    for s in cap_lines:
        t = s.text.strip()
        if t.startswith("("):
            clause_ref = (clause_ref + " " + t).strip()
        else:
            title = (title + " " + t).strip()
    notes = _group_notes([s.text for s in note_segs])
    rows = [[_clean_pua(c) for c in r] for r in rows]
    foot = []
    while rows and sum(1 for c in rows[-1] if c) == 1 and re.match(r"^[a-z]\s+\S", next(c for c in rows[-1] if c)):
        foot.insert(0, next(c for c in rows[-1] if c))
        rows.pop()
    for t in foot:
        for part in re.split(r"(?<=[.\]])\s+(?=[b-z]\s+[A-Z\u201c])", t):
            notes.append({"label": "Footnote " + part[0], "text": part[1:].strip()})
    return ({"label": capmeta["label"], "caption": _tidy_title(title), "clause_ref": clause_ref, "rows": rows or [], "notes": notes},
            consumed, bbox)


# =============================================================================== figures
_NOTE_LINE = re.compile(r"^(?:NOTE\b|Note\b|[a-z]\)|\d\)|[a-z]\s?\)|Key\b|Legend|Components\b|For legends|Other components|Linear dimensions|Tolerances|"
                       r"Material of|Dimensions in|IEC\s*\d{3,5}/\d{2}\b|[\u2013\u2014-]\s)")


def _figure_notes(cap_seg, segs, body_size, taken_boxes, clusters=()):
    """Lines directly above a caption that belong to the figure: small type, NOTE / a) / key lines, the publisher's tag (IEC 2386/09),
    chained upwards while the spacing stays that of one block.  Stops at a body-size paragraph or at anything already taken."""
    col0, col1 = cap_seg.x0 - 40, cap_seg.x1 + 40
    wide = (cap_seg.x1 - cap_seg.x0) > 0.45 * max((s.x1 for s in segs), default=1)
    cand = [s for s in segs if s is not cap_seg and s.bottom <= cap_seg.top + 1 and (wide or (col0 <= (s.x0 + s.x1) / 2 <= col1))
            and not any(tb[1] - 2 <= s.top and s.bottom <= tb[3] + 2 for tb in taken_boxes)]
    cand.sort(key=lambda s: -s.bottom)
    chain, top = [], cap_seg.top
    for s in cand:
        if any(b[0] - 2 <= (s.x0 + s.x1) / 2 <= b[2] + 2 and b[1] - 2 <= s.cy <= b[3] + 2 for b in clusters):
            break                                    # lettering inside the drawing: the notes end here
        gap = top - s.bottom
        small = s.size < body_size - 0.6
        notey = bool(_NOTE_LINE.match(s.text.strip()))
        if gap > max(3.4 * s.size, 32):
            break
        if not (small or notey):
            # a body-size line is the end of the climb, unless it is a continuation line of a note (non-bold, starts lower-case)
            if chain and s.words[0].text[:1].islower() and not s.bold_all and gap < 1.6 * s.size:
                pass
            else:
                break
        if match_clause(s.text) and not notey and not small:
            break
        chain.append(s)
        top = min(top, s.top)
    return chain


def _extract_figure(page, cap_seg, caps_all, segs, clusters, capmeta, taken_boxes, body_size):
    """Locate the drawing belonging to a figure caption (normally directly above it)."""
    col = (cap_seg.x0 - 2, cap_seg.x1 + 2)
    # candidates above the caption (nearest first), same horizontal band
    def overlaps(b):
        return b[2] >= col[0] - 150 and b[0] <= col[1] + 150

    usable = [b for b in clusters if (b[2] - b[0]) * (b[3] - b[1]) > 120 and max(b[2] - b[0], b[3] - b[1]) > 14]
    # Notes, footnotes ("a) For Case 1 ..."), tolerances and the publisher's drawing tag stand between a drawing and its caption: they
    # are part of the figure.  Climb over them (small type / NOTE / a) lines) to find the real top of the drawing.
    notes = _figure_notes(cap_seg, segs, body_size, taken_boxes, [b for b in usable if b[3] - b[1] > 20])
    ceil = min([n.top for n in notes] + [cap_seg.top])
    above = [b for b in usable if b[3] <= ceil + 14 and b[3] >= ceil - 70 and overlaps(b)]
    if not above and ceil < cap_seg.top:                       # the notes climb overshot the drawing: use the caption itself
        ceil = cap_seg.top
        notes = []
        above = [b for b in usable if b[3] <= ceil + 3 and b[3] >= ceil - 70 and overlaps(b)]
    below = [b for b in usable if b[1] >= cap_seg.bottom - 3 and b[1] <= cap_seg.bottom + 40 and overlaps(b)]
    group = []
    around = [b for b in usable if b[1] < cap_seg.top < b[3] and b[0] <= cap_seg.x1 and b[2] >= cap_seg.x0]
    if around:
        group = [max(around, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))]
        direction = "up"
    elif above:
        group = [max(above, key=lambda b: b[3])]
        direction = "up"
    elif below:
        group = [min(below, key=lambda b: b[1])]
        direction = "down"
    else:
        if os.environ.get("FIGDEBUG"):
            print("FIGFAIL", cap_seg.text[:40], "cap", round(cap_seg.top), "ceil", round(ceil), "notes", [(round(n.top), n.text[:20]) for n in notes][:6],
                  "clusters", [tuple(round(v) for v in b) for b in usable][:8])
        return None
    changed = True
    while changed:
        changed = False
        gx0 = min(b[0] for b in group)
        gx1 = max(b[2] for b in group)
        gy0 = min(b[1] for b in group)
        gy1 = max(b[3] for b in group)
        for b in usable:
            if b in group or any(tb[1] <= b[1] and b[3] <= tb[3] for tb in taken_boxes):
                continue
            near_v = (b[3] >= gy0 - 22 and b[1] <= gy1 + 22)
            near_h = (b[2] >= gx0 - 60 and b[0] <= gx1 + 60)
            if near_v and near_h and (direction == "up" and b[3] <= ceil + 3 or direction == "down" and b[1] >= cap_seg.bottom - 3):
                group.append(b)
                changed = True
    x0, y0 = min(b[0] for b in group), min(b[1] for b in group)
    x1, y1 = max(b[2] for b in group), max(b[3] for b in group)
    y0 = max(y0, HEADER_BAND * page.height)                      # the running head is not part of a drawing
    note_set = [n for n in notes if direction == "up" and n.top >= y1 - 2]
    for n in note_set:
        x0, x1 = min(x0, n.x0), max(x1, n.x1)
        y1 = max(y1, n.bottom)
    # small-type text standing beside the drawing ('Condition: ... Rule: ...' columns, keys)
    beside = [t for t in segs if t is not cap_seg and t not in note_set and t.size < body_size - 0.6 and y0 - 2 <= t.cy <= y1 + 2
              and (0 <= t.x0 - x1 <= 130 or 0 <= x0 - t.x1 <= 130) and not match_clause(t.text) and not CAP_START.match(t.text)]
    for t in beside:
        x0, x1 = min(x0, t.x0), max(x1, t.x1)
        y0, y1 = min(y0, t.top), max(y1, t.bottom)
    note_set = note_set + beside
    # real text labels inside the drawing
    labels = [s for s in segs if s is not cap_seg and x0 - 4 <= (s.x0 + s.x1) / 2 <= x1 + 4 and y0 - 6 <= s.cy <= y1 + 6
              and not (s.bottom > cap_seg.top - 1 and direction == "up")]
    for s in labels:
        x0, x1 = min(x0, s.x0), max(x1, s.x1)
        y0, y1 = min(y0, s.top), max(y1, s.bottom)
    labels = labels + [n for n in note_set if n not in labels]
    # caption continuation lines (small caps wrap) and unit/notes lines beside the caption
    cap_lines = [cap_seg]
    for s in sorted(segs, key=lambda s: s.top):
        if s is cap_seg or s in labels:
            continue
        if direction == "up" and s.top >= cap_seg.bottom - 1 and s.top - cap_lines[-1].bottom < 4 and s.x0 >= col[0] - 30 and s.x1 <= col[1] + 60 and s.size <= cap_seg.size + 0.2 \
                and not match_clause(s.text) and not CAP_START.match(s.text) and (s.words[0].text[:1].islower() or s.bold_all is False and s.size < body_size - 0.5 or s.top - cap_lines[-1].bottom < 2):
            cap_lines.append(s)
    title = capmeta["title"]
    if len(cap_lines) > 1:
        title = title + " " + " ".join(s.text for s in cap_lines[1:])
    bbox = (x0 - 2, y0 - 2, x1 + 2, y1 + 2)
    return ({"label": capmeta["label"], "caption": _tidy_title(title)}, labels + cap_lines, bbox, group)


def _bodylike(seg, band_w, full=False):
    """A line of running prose (many ordinary words, spanning most of the column) - the edge of a drawing area."""
    ws = seg.text.split()
    alpha = sum(1 for w in ws if re.fullmatch(r"[A-Za-z][a-z]+[,.;:]?|[a-z]", w))
    if full and seg.side in ("L", "R"):
        band_w = band_w / 2.0                           # one column of a two-column band
    return len(ws) >= 5 and alpha >= 0.6 * len(ws) and (seg.x1 - seg.x0) >= 0.5 * band_w


def _figure_by_whitespace(page, cap_seg, segs, taken, strip, body_size, need_blob=False, rules=()):
    """Fallback for scans, where the drawing cannot be told from text by its objects: the figure is everything between the caption
    and the last line of running text above it, in the caption's column(s).  Lettering inside the drawing (OCR words) belongs to it."""
    W = page.width
    others = [s for s in segs if s is not cap_seg and not s.foot]
    left, right = min((s.x0 for s in segs), default=0), max((s.x1 for s in segs), default=W)
    if strip and cap_seg.x0 < strip[0] - 5 and cap_seg.x1 > strip[1] + 5:
        band = (left, right)
    elif strip and cap_seg.side == "L":
        band = (left, strip[0])
    elif strip and cap_seg.side == "R":
        band = (strip[1], right)
    elif strip:
        band = (left, strip[0]) if (cap_seg.x0 + cap_seg.x1) / 2 < (strip[0] + strip[1]) / 2 else (strip[1], right)
    else:
        band = (left, right)
    for o in others:                                    # a neighbouring caption on the same line ('FIG. 18 ...   FIG. 19 ...') shares the width
        if o is not cap_seg and abs(o.cy - cap_seg.cy) < 8 and CAP_START.match(o.text.strip()):
            mid = (o.x0 + cap_seg.x1) / 2 if o.x0 >= cap_seg.x1 else (o.x1 + cap_seg.x0) / 2 if o.x1 <= cap_seg.x0 else None
            if mid is not None:
                band = (band[0], min(band[1], mid)) if o.x0 >= cap_seg.x1 else (max(band[0], mid), band[1])
    bw = max(band[1] - band[0], 1)
    full = bool(strip) and band == (left, right)
    inband = lambda x0, x1: (x0 + x1) / 2 >= band[0] - 4 and (x0 + x1) / 2 <= band[1] + 4
    elems = []
    for s in others:
        if s.bottom <= cap_seg.top + 1 and inband(s.x0, s.x1) and s.top > HEADER_BAND * page.height - 5:
            elems.append(("seg", s.top, s.bottom, s.x0, s.x1, s))
    for it in _graphic_items(page):
        if it[3] <= cap_seg.top + 3 and inband(it[0], it[2]) and not any(b[0] - 2 <= it[0] and it[2] <= b[2] + 2 and b[1] - 2 <= it[1] and it[3] <= b[3] + 2 for b in taken):
            elems.append(("blob", it[1], it[3], it[0], it[2], None))
    for r in rules:                                 # table-like frames and rules of the drawing found on the scan
        if r[3] <= cap_seg.top + 3 and inband(r[0], r[1]) and not any(b[0] - 2 <= r[0] and r[1] <= b[2] + 2 and b[1] - 2 <= r[2] and r[3] <= b[3] + 2 for b in taken):
            elems.append(("blob", r[2], r[3], r[0], r[1], None))
    long_h = [r for r in rules if r[1] - r[0] >= 0.5 * bw]

    def in_table(sg):
        """Lines between two long horizontal rules are cells of a table, not a paragraph."""
        a = [r[3] for r in long_h if r[3] <= sg.cy and sg.cy - r[3] < 70]
        b = [r[2] for r in long_h if r[2] >= sg.cy and r[2] - sg.cy < 160]
        return bool(a and b)

    def _prose(sg):
        return _bodylike(sg, bw, full) and sg.size >= body_size - 0.6          # notes under a drawing are set smaller than the text

    floor = max([b[3] for b in taken if b[3] <= cap_seg.top + 3 and b[2] >= band[0] and b[0] <= band[1]] + [0])      # another figure / table ends here
    elems = [e for e in elems if e[1] >= floor - 1]
    elems.sort(key=lambda e: -e[2])
    if os.environ.get("WSDEBUG"):
        print("WSE", cap_seg.top, [(e[0], round(e[1]), round(e[2]), (e[5].text[:25] if e[5] else "")) for e in elems[:6]])
    top = cap_seg.top
    keep = []
    for e in elems:
        if top - e[2] > 55:
            if os.environ.get("WSDEBUG"):
                print("WSBREAK gap", round(top), round(e[2]), e[0], (e[5].text[:30] if e[5] else ""))
            break
        s = e[5]
        if s is not None and (re.match(r"^(\d+\.\d+|[A-Z]-\d)", s.text.strip()) and match_clause(s.text) or CAP_START.match(s.text)):
            break
        drawn = any(k_[0] == "blob" and (k_[4] - k_[3]) * (k_[2] - k_[1]) > 800 for k_ in keep) or sum(1 for k_ in keep if k_[0] == "seg" and not _prose(k_[5])) >= 3
        if s is not None and drawn and _prose(s) and not in_table(s):
            k = elems.index(e)
            above = None
            for e2 in elems[k + 1:]:
                if e2[0] == "seg" and e2[5].side != s.side and full:
                    continue                          # the other column's half-line at the same height
                above = e2[5]
                break
            if above is not None and _prose(above) and not in_table(above):
                if os.environ.get("WSDEBUG"):
                    print("WSBREAK prose", s.text[:40], "|", above.text[:40])
                break                             # two prose lines in a row: a paragraph, not a note under the drawing
        keep.append(e)
        top = min(top, e[1])
    if os.environ.get("WSDEBUG"):
        print("WS", cap_seg.text[:40], "band", band, "elems", len(elems), "keep", len(keep), "taken", [tuple(round(v) for v in b) for b in taken])
    while keep and keep[-1][0] == "seg" and _prose(keep[-1][5]) and not in_table(keep[-1][5]):
        keep.pop()                                   # the last prose line of the paragraph above, caught by the gap rule
    if not keep:
        return None
    blobs = [e for e in keep if e[0] == "blob"]
    segs_in = [e[5] for e in keep if e[0] == "seg"]
    x0, y0 = min(e[3] for e in keep), min(e[1] for e in keep)
    x1, y1 = max(e[4] for e in keep), cap_seg.bottom
    x0, x1 = min(x0, cap_seg.x0), max(x1, cap_seg.x1)
    if y1 - y0 < 55 or not (blobs or (len(segs_in) >= 4 and not need_blob)):
        return None
    if need_blob and not any((e[4] - e[3]) * (e[2] - e[1]) > 600 for e in blobs):
        return None
    if any(b[0] <= (x0 + x1) / 2 <= b[2] and b[1] <= (y0 + y1) / 2 <= b[3] for b in taken):
        return None
    cont, last = [], cap_seg                          # second line of a long caption, directly under the first
    for c in sorted((o for o in others if o.top >= cap_seg.bottom - 1), key=lambda o: o.top):
        if c.top - last.bottom < 6 and inband(c.x0, c.x1) and not _bodylike(c, bw, full) and not match_clause(c.text) and not CAP_START.match(c.text) \
                and c.size <= cap_seg.size + 0.6 and len(cont) < 2 and _title_like(c.text) and not c.text.strip().startswith(("NOTE", "Note")):
            cont.append(c)
            last = c
        else:
            break
    for c in cont:
        y1 = max(y1, c.bottom)
        x0, x1 = min(x0, c.x0), max(x1, c.x1)
    return ({"label": "", "caption": ""}, segs_in + cont, (x0 - 2, y0 - 2, x1 + 2, y1 + 2), " ".join(c.text for c in cont))


def _uncaptioned_table_title(segs, hs, page):
    """An annex that is only a ruled table ('ANNEX A (Clause 5.4) SYSTEM SIZING - ...' and then the grid) has no 'Table n' caption:
    take the annex's own title line as the caption."""
    wide = [r for r in hs if (r[1] - r[0]) > 0.5 * page.width]
    if len(wide) < 3:
        return None
    first = min(wide, key=lambda r: r[2])
    above = sorted([s for s in segs if s.bottom <= first[2] + 1 and s.top >= first[2] - 110], key=lambda s: s.top)
    line_txt = lambda sg: " ".join(x.text.strip() for x in above if abs(x.top - sg.top) < 3)      # 'ANNEX' + 'A' may be two segments
    head = next((s for s in above if re.match(r"^ANNEX\s+([A-Z])\b", line_txt(s), re.I) and s.text.strip().upper().startswith("ANNEX")), None)
    if head is None:
        return None
    letter = re.match(r"^ANNEX\s+([A-Z])\b", line_txt(head), re.I).group(1).upper()
    rest = [s for s in above if s.top > head.top + 3 and not _PAREN_ONLY_RE.match(s.text.strip())]
    if not rest:
        return None
    cap = rest[0]
    return cap, {"kind": "table", "label": f"Table (Annex {letter})", "title": cap.text.strip().rstrip("."), "bold": True}


class _Pseudo:
    """A zero-height 'caption' standing at the top rule of a table that has no caption."""
    def __init__(self, x0, x1, y):
        self.x0, self.x1, self.top, self.bottom, self.text = x0, x1, y - 1.0, y - 0.5, ""
        self.cy, self.size = y - 0.75, 10.0


def _orphan_table_starts(page, segs, hs, vs, taken):
    """Top rules of ruled tables that carry no 'Table n' caption ('as given in the table below'): three or more long horizontal
    rules of the same width, close together, with a grid of vertical rules or a body of text rows between them."""
    cand = [r for r in hs if (r[1] - r[0]) > 0.3 * page.width and HEADER_BAND * page.height < r[2] < FOOTER_BAND * page.height
            and not any(b[0] - 3 <= r[0] and r[1] <= b[2] + 3 and b[1] - 3 <= r[2] <= b[3] + 3 for b in taken)]
    out, used = [], set()
    for i, r in enumerate(cand):
        if i in used:
            continue
        grp = [j for j, q in enumerate(cand) if abs(q[0] - r[0]) < 10 and abs(q[1] - r[1]) < 10 and 0 <= q[2] - r[2] < 600]
        # stop at a big vertical hole between rules
        prev, keep = r[2], []
        for j in sorted(grp, key=lambda j: cand[j][2]):
            if cand[j][2] - prev > 330:
                break
            keep.append(j)
            prev = cand[j][2]
        if len(keep) < 3:
            continue
        top, bot = cand[keep[0]][2], cand[keep[-1]][3]
        x0, x1 = r[0] - 2.5, r[1] + 2.5
        inside = [sg for sg in segs if sg.x1 >= x0 and sg.x0 <= x1 and top <= sg.top and sg.bottom <= bot + 2]
        verts = {round((v[0] + v[1]) / 2) for v in vs if v[0] >= x0 and v[1] <= x1 and v[2] >= top - 3 and v[3] <= bot + 3 and (v[3] - v[2]) > 8}
        wordy = sum(1 for sg in inside if re.search(r"[A-Za-z]{4,}", sg.text))      # a graph's frame holds numbers and axis names, a table words
        if (len(verts) >= 3 or len(inside) >= 6) and wordy >= 6:
            used.update(keep)
            out.append(r)
    return out


_PAREN_ONLY_RE = re.compile(r"^\(.{1,40}\)$")


# =============================================================================== page analysis
class Page:
    pass


def _pages_str(nums):
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}–{nums[j]}")
        i = j + 1
    return ", ".join(out)


def _render(page, bbox, path, dpi=140):
    x0, y0, x1, y1 = bbox
    box = (max(0, x0), max(0, y0), min(page.width, x1), min(page.height, y1))
    if box[2] - box[0] < 4 or box[3] - box[1] < 4:
        return False
    try:
        page.crop(box).to_image(resolution=dpi).save(path)
        return True
    except Exception:
        return False


LEAN_PAGES = 150


def _release(page):
    for fn in ("flush_cache", "close"):
        try:
            getattr(page, fn)()
        except Exception:
            pass


def analyse_pdf(path, assets_dir=None, prefix="doc", loose_images=False, max_pages=None):
    """Return (elements_per_page, warnings).  Elements: Seg | dict(kind=table|figure, ...)."""
    import pdfplumber

    from . import ocr as _ocr
    from . import scan as _scan

    warnings = []
    pages_raw = []
    with pdfplumber.open(path) as pdf:
        all_pages = pdf.pages[:max_pages] if max_pages else pdf.pages     # max_pages: only the first pages (to read the standard's number)
        n = len(all_pages)
        lean = n > LEAN_PAGES                # long documents: trade time for memory (a 420-page standard held ~2.5 GB)
        problems = {}
        for i, pg in enumerate(all_pages):
            problems[i] = _ocr.page_problem(pg)
            if lean:
                _release(pg)                 # read one page, let go of its characters: they are parsed again when the page is worked on
        if n and sum(1 for pg in all_pages if len([c for c in pg.chars if c.get("text") is not None]) < 5) > 0.7 * n:
            # (almost) no text on any page, whatever the pictures look like: the document is a scan of some kind - read all of it with OCR
            for i, pg in enumerate(all_pages):
                if not problems[i] and len([c for c in pg.chars if c.get("text") is not None]) < 5:
                    problems[i] = "scan"
        bad = [i for i, v in problems.items() if v]
        reader = None
        if bad and not _ocr.in_browser() and _ocr.find_tesseract() and not _ocr.server_ocr_ok():
            raise _ocr.UnreadableDocument(
                f"{len(bad)} of {n} pages are scans (or have unreadable fonts) and need OCR. This server is too small to do OCR "
                "(about 512 MB of memory): it runs out of memory and the connection drops. Click \u201cProcessing on the server \u00b7 switch to this "
                "device\u201d at the top, then upload again: your own phone or computer reads the scan, with the same accuracy. "
                "(A text-based copy of the standard works on the server.)")
        if bad and _ocr.available():
            reader = _ocr.PageOCR(path, assets_dir)
            reader.prefetch(pdf, bad)
            kinds = sorted({problems[i] for i in bad})
            warnings.append(f"{len(bad)} page(s) were read with OCR (" + ("scanned pages" if "scan" in kinds else "") +
                            (" and " if len(kinds) > 1 else "") + ("fonts without a Unicode map" if "cid" in kinds else "") +
                            "); OCR can misread characters, so check figures and numbers against the printed page.")
        elif bad:
            nb = [i + 1 for i in bad if problems[i] == "cid"]
            ns = [i + 1 for i in bad if problems[i] == "scan"]
            if len(nb) > 0.3 * n:
                raise _ocr.UnreadableDocument(
                    f"Text on {len(nb)} of {n} pages cannot be read: the PDF's fonts carry no Unicode map (it would read as '(cid:12)(cid:7)…'). "
                    "Install Tesseract OCR (Windows: https://github.com/UB-Mannheim/tesseract/wiki, then restart the app) and upload again, "
                    "or upload a text-based copy of the standard.")
            if nb:
                warnings.append(f"Page(s) {_pages_str(nb)} could not be read (fonts without a Unicode map) and were left out. Install Tesseract OCR to read them.")
            if ns:
                warnings.append(f"{len(ns)} page(s) are scans with a hidden OCR text layer; the text may contain recognition errors "
                                "(install Tesseract OCR so the app can re-read them properly).")
        for pno, page in enumerate(all_pages):
            if reader is not None and pno in bad:
                ow = reader.get(pno, page)
                chars = _ocr.words_to_chars(ow)
                if _scan.available():
                    page._scan = _scan.analyse(page, [(w["x0"], w["top"], w["x1"], w["bottom"]) for w in ow])
            elif problems.get(pno) == "cid":
                chars = []
            else:
                chars = [c for c in page.chars if c["text"] is not None]
            body_fonts = Counter(c["fontname"] for c in chars if "+" in c["fontname"])
            wm = []
            keep = []
            chars = _fix_overstrike([c for c in chars if not GLYPH_ART_FONT.search(c["fontname"])], page)
            # vertical running header/page number printed along the outer margin ("IS 16544 : 2016" turned 90 degrees)
            chars = [c for c in chars if c.get("upright", True) or 0.1 * page.width < c["x0"] < 0.88 * page.width]
            for c in chars:
                if c["top"] < 0.075 * page.height and "+" not in c["fontname"] and body_fonts:
                    wm.append(c)
                else:
                    keep.append(c)
            non_sc = Counter(round(c["size"] * 2) / 2 for c in keep if not _SC.search(c["fontname"]) and c["text"].strip())
            pref = non_sc.most_common(1)[0][0] if non_sc else None
            lines = [_build_words(L["chars"], pref) for L in _cluster_lines(keep)]
            lines = [w for w in lines if w]
            # watermark that is embedded as embedded-font text
            lines = [ws for ws in lines if not WATERMARK_RE.search(" ".join(w.text for w in ws))]
            strip = _find_strip(lines, page.width, loose=bool(reader is not None and pno in bad))
            pages_raw.append({"page": page, "lines": lines, "strip": strip, "H": page.height, "W": page.width})
            if lean:
                _release(page)

        head = " ".join(" ".join(w.text for w in ln) for p in pages_raw[:3] for ln in p["lines"])
        single_why = single_column_prior(head)
        if single_why:                                  # decide again, asking for a clear gutter
            for p in pages_raw:
                if p["strip"]:
                    p["strip"] = _find_strip(p["lines"], p["W"], strict=True, loose=getattr(p["page"], "_scan", None) is not None)
        found = [p["strip"] for p in pages_raw if p["strip"]]
        modal = None
        if found:                                       # the gutter of a document sits at about the same x on every page
            best_c = max(found, key=lambda st: sum(1 for o in found if abs((o[0] + o[1]) / 2 - (st[0] + st[1]) / 2) <= 8))
            same = [o for o in found if abs((o[0] + o[1]) / 2 - (best_c[0] + best_c[1]) / 2) <= 8]
            if len(same) >= 2:
                lo_ = sorted(o[0] for o in same)[len(same) // 2]
                hi_ = sorted(o[1] for o in same)[len(same) // 2]
                modal = (lo_, hi_)
        for p in pages_raw:
            if p["strip"] is None and modal is not None:
                p["strip"] = _find_strip(p["lines"], p["W"], prior=modal, loose=getattr(p["page"], "_scan", None) is not None)
            p["segs"] = _segments(p["lines"], p["strip"])

        # BIS back cover ("Bureau of Indian Standards / BIS is a statutory institution ... Headquarters ...") is not part of
        # the standard: cut everything from there to the end of the file.
        cut = None
        for pi, p in enumerate(pages_raw):
            ss = [x for x in p["segs"] if not WATERMARK_RE.search(x.text)]
            for si, x in enumerate(ss):
                if re.match(r"(?i)bureau of indian standards\s*$", x.text.strip()) and si + 1 < len(ss) \
                        and re.match(r"(?i)BIS is a statutory institution", ss[si + 1].text.strip()):
                    cut = (pi, x.top)
                    break
            if cut:
                break
        if cut:
            for pi, p in enumerate(pages_raw):
                if pi == cut[0]:
                    p["segs"] = [x for x in p["segs"] if x.top < cut[1] - 0.5]
                elif pi > cut[0]:
                    p["segs"] = []
        repeated = _band_texts([p["segs"] for p in pages_raw], [p["H"] for p in pages_raw])
        total_chars = 0
        sizes = Counter()
        for p in pages_raw:
            for s in p["segs"]:
                if _low_running_id(s, p["H"]) and _norm_hf(s.text) in repeated:
                    RUNNING_IDS.setdefault(path, Counter())[s.text.strip()] += 1       # the standard's own number, kept for detect_master_id
            p["segs"] = [s for s in p["segs"] if not _is_boilerplate(s, p["H"], repeated)]
            for s in p["segs"]:
                total_chars += len(s.text)
                sizes[s.size] += len(s.text)
        if total_chars < 80:
            raw_chars = sum(len([c for c in pg.chars if c.get("text") is not None]) for pg in all_pages)
            raise ValueError(
                "No readable text was found in this PDF"
                + (" (OCR was tried and found none)" if reader is not None else (" and OCR is not available here" if not _ocr.available() else ""))
                + f". Pages: {n}; text characters in the file: {raw_chars}; characters left after removing headers, footers and watermarks: {total_chars}; "
                f"pages with pictures: {sum(1 for pg in all_pages if pg.images)}; pages sent to OCR: {len(bad)}. "
                "If the pages are pictures, upload a clearer scan; if it should have text, send this message to the developer."
            )
        body_size = sizes.most_common(1)[0][0]

        counters = {"img": 0}
        # figure numbers the text talks about but no caption line was read for: on a scan the word "FIG." is sometimes lost,
        # leaving only the number under the drawing
        mentioned, strict = set(), set()
        for p in pages_raw:
            p["segs"] = _split_multi_captions(_join_caption_stubs(p["segs"]))
            if getattr(p["page"], "_scan", None) is not None or p.get("ocr"):
                p["segs"] = _split_heading_clause(_repair_numbering(p["segs"]))
        for p in pages_raw:
            for m in re.finditer(r"(?i)\bF[iIl1][gcaq9e]\w*\.?\s*(\d+[A-D]?)\b", " ".join(x.text for x in sorted(p["segs"], key=lambda x: (x.side == "R", x.top)))):
                mentioned.add(m.group(1).upper())          # joined: 'Figure' may end one line and its number start the next
            for s in p["segs"]:
                cm0 = _caption_of(s, None, scan=True)
                if cm0 and cm0["kind"] == "figure":
                    strict.add(cm0["label"].split()[-1].upper())
        strict_base = {re.sub(r"[A-D]$", "", x) for x in strict}
        lone_wanted = {x for x in mentioned - strict if re.sub(r"[A-D]$", "", x) not in strict_base}     # 13A, 13B are panels of Figure 13
        out_pages = []
        for pno, p in enumerate(pages_raw):
            page, strip = p["page"], p["strip"]
            segs = p["segs"]
            hs, vs = _rules(page)
            hs = _merge_h(hs)
            foot_y = None
            for r in hs:
                if 28 <= (r[1] - r[0]) <= 170 and r[2] > 0.5 * page.height and r[0] < 0.2 * page.width and r[2] < 0.93 * page.height \
                        and sum(1 for s in segs if s.top > r[2]) <= 16:        # a footnote rule has a few lines under it, not half a page
                    foot_y = r[2] if foot_y is None else min(foot_y, r[2])
            if foot_y is not None:
                for s in segs:
                    if s.top > foot_y and s.size <= body_size - 0.4:
                        s.foot = True
                hs = [r for r in hs if not (28 <= (r[1] - r[0]) <= 170 and r[2] == foot_y)]
            caps = []
            _gi = []

            def _near(s, kind, _hs=hs, _page=page, _gi=_gi):
                if kind == "table":
                    return any(s.bottom - 2 <= r[2] <= s.bottom + 45 and r[0] < s.x1 + 300 and r[1] > s.x0 - 300 for r in _hs)
                if kind == "figure-bare" and getattr(_page, "_scan", None) is None:
                    return False                            # on a text PDF a lone "Fig. 8" line is a reference, not a caption
                if not _gi:
                    _gi.append(_graphic_items(_page))
                return any(it[1] >= s.bottom - 2 and it[1] <= s.bottom + 40 or it[3] <= s.top + 2 and it[3] >= s.top - 40 for it in _gi[0])

            for s in segs:
                cm = _caption_of(s, _near, scan=getattr(page, "_scan", None) is not None)
                if os.environ.get("PAGEDEBUG") == str(pno + 1):
                    print("SEG", s.side, round(s.top), round(s.x0), round(s.x1), s.text[:100])
                if os.environ.get("CAPDEBUG") and not cm and CAP_START.match(s.text.strip()):
                    print("CAPWHY", pno + 1, s.side, round(s.top), round(s.bottom), round(s.x0), round(s.x1), "near_t" if _near(s, "table") else "-", "near_f" if _near(s, "figure") else "-", "|", s.text[:80])
                if os.environ.get("CAPDEBUG") and re.search(r"(?i)\b(Table|Fi[gc]\w*)\.?\s*\d", s.text):
                    print("CAP", pno + 1, s.side, round(s.top), "OK" if cm else "--", s.text[:90])
                if cm:
                    caps.append((s, cm))
            if lone_wanted and not os.environ.get("NOLONE") and getattr(page, "_scan", None) is not None:
                for s in segs:
                    m = re.fullmatch(r"\W{0,2}(?:F[iIl1][gcaq9e]\w*\.?\s*)?(\d{1,2}[A-D]?)\W{0,2}", s.text.strip(), re.I)
                    if not m or m.group(1).upper() not in lone_wanted or any(cs is s for cs, _ in caps) or s.foot or s.top < HEADER_BAND * page.height or s.bottom > 0.935 * page.height:
                        continue
                    if any(o is not s and abs(o.cy - s.cy) < 9 and o.x1 > s.x0 - 40 and o.x0 < s.x1 + 40 for o in segs):
                        continue                         # a cell of a table / a number in running text, not a caption standing alone
                    lab = m.group(1).upper()
                    if os.environ.get("CAPDEBUG"):
                        print("LONE", pno + 1, lab, s.text, round(s.top))
                    caps.append((s, {"kind": "figure", "label": "Figure " + lab, "title": "", "bold": False, "lone": True}))
            if not any(c["kind"] == "table" for _, c in caps):
                pc = _uncaptioned_table_title(segs, hs, page)
                if pc:
                    caps.append(pc)
            specials = []
            consumed = set()
            taken = []
            # ---- tables
            tcaps = [(s, c) for s, c in caps if c["kind"] == "table"]
            for s, cm in sorted(tcaps, key=lambda x: x[0].top):
                if not hs:
                    continue
                later = [x[0].top for x in tcaps if x[0].top > s.top + 2 and x[0].x1 >= s.x0 - 200 and x[0].x0 <= s.x1 + 200]
                nxt = min(later) if later else page.height
                res = _extract_table(page, s, segs, hs, vs, nxt, body_size, strip, cm)
                if not res:
                    continue
                tbl, used, bbox = res
                if id(s) in consumed:
                    continue
                for u in used:
                    consumed.add(id(u))
                taken.append(bbox)
                img = None
                if assets_dir:
                    counters["img"] += 1
                    fn = f"tbl_{pno + 1:03d}_{counters['img']:03d}.png"
                    if _render(page, bbox, os.path.join(assets_dir, fn)):
                        img = f"{prefix}/{fn}"
                tbl["image"] = img
                tbl["as_image"] = bool(img and getattr(page, "_scan", None) is not None)   # a scanned table: the picture is the reliable form
                tbl["kind"] = "table"
                tbl["bbox"] = bbox
                tbl["page"] = pno + 1
                specials.append(tbl)
            # ---- ruled tables without a caption ("... as given in the table below")
            if hs:
                nu = 0
                for r in _orphan_table_starts(page, segs, hs, vs, taken):
                    if any(b[0] - 3 <= r[0] and r[1] <= b[2] + 3 and b[1] - 3 <= r[2] <= b[3] + 3 for b in taken):
                        continue
                    ps = _Pseudo(r[0], r[1], r[2])
                    later = [b[1] for b in taken if b[1] > r[2]]
                    res = _extract_table(page, ps, [x for x in segs if id(x) not in consumed], hs, vs, min(later) if later else page.height,
                                         body_size, strip, {"kind": "table", "label": "", "title": ""})
                    if not res:
                        continue
                    tbl, used, bbox = res
                    if not tbl["rows"] or sum(len(x) for x in tbl["rows"]) < 4:
                        continue
                    if any(c["kind"] == "figure" and id(cs) not in consumed and bbox[0] - 40 <= (cs.x0 + cs.x1) / 2 <= bbox[2] + 40 and bbox[1] - 5 <= cs.top <= bbox[3] + 45
                           for cs, c in caps):
                        continue                      # a frame with a figure caption just below / inside it is the drawing, not a table
                    nu += 1
                    tbl["label"] = f"Table (untitled, page {pno + 1}" + (f"-{nu})" if nu > 1 else ")")
                    tbl["caption"] = ""
                    for u in used:
                        consumed.add(id(u))
                    taken.append(bbox)
                    img = None
                    if assets_dir:
                        counters["img"] += 1
                        fn = f"tbl_{pno + 1:03d}_{counters['img']:03d}.png"
                        if _render(page, bbox, os.path.join(assets_dir, fn)):
                            img = f"{prefix}/{fn}"
                    tbl.update(image=img, as_image=bool(img and getattr(page, "_scan", None) is not None), kind="table", bbox=bbox, page=pno + 1)
                    specials.append(tbl)
            # ---- figures
            fcaps = [(s, c) for s, c in caps if c["kind"] == "figure" and id(s) not in consumed]
            if fcaps:
                items = [it for it in _graphic_items(page) if not any(b[0] - 2 <= it[0] and it[2] <= b[2] + 2 and b[1] - 2 <= it[1] and it[3] <= b[3] + 2 for b in taken)]
                clusters = _cluster_boxes(items)
                for s, cm in sorted(fcaps, key=lambda x: x[0].top):
                    res = _extract_figure(page, s, caps, [x for x in segs if id(x) not in consumed], clusters, cm, taken, body_size)
                    if getattr(page, "_scan", None) is not None:
                        ws = _figure_by_whitespace(page, s, [x for x in segs if id(x) not in consumed], taken, strip, body_size,
                                                   need_blob=bool(cm.get("lone")), rules=list(hs) + list(vs))
                        if ws:
                            wb = ws[2]
                            small = res[2] if res else None
                            # the object search may find only a piece of a drawing; the area between the caption and the text above it is the figure
                            if small is None or (wb[0] <= small[0] + 6 and wb[1] <= small[1] + 6 and wb[2] >= small[2] - 6 and wb[3] >= small[3] - 6):
                                res = ({"label": cm["label"], "caption": _tidy_title((cm["title"] + " " + ws[3]).strip())}, ws[1] + [s], wb, [])
                    if not res and getattr(page, "_scan", None) is None:
                        ws = _figure_by_whitespace(page, s, [x for x in segs if id(x) not in consumed], taken, strip, body_size)
                        if ws:
                            res = ({"label": cm["label"], "caption": _tidy_title((cm["title"] + " " + ws[3]).strip())}, ws[1] + [s], ws[2], [])
                    if not res:
                        if not cm.get("lone") and not re.match(r"(?i)\s*not\s+used", cm.get("title", "")):
                            warnings.append(f"Page {pno + 1}: {cm['label']} caption found but no drawing could be located next to it.")
                        continue
                    if cm.get("lone"):
                        lone_wanted = lone_wanted - {cm["label"].split()[-1]}
                    fig, used, bbox, group = res
                    for u in used:
                        consumed.add(id(u))
                    taken.append(bbox)
                    img = None
                    if assets_dir:
                        counters["img"] += 1
                        fn = f"fig_{pno + 1:03d}_{counters['img']:03d}.png"
                        if _render(page, bbox, os.path.join(assets_dir, fn)):
                            img = f"{prefix}/{fn}"
                    fig.update({"kind": "figure", "image": img, "bbox": bbox, "page": pno + 1})
                    specials.append(fig)
            if loose_images:
                # drawings with no caption (amendments show shapes to add/delete as plain pictures)
                items = [it for it in _graphic_items(page) if not any(b[0] - 2 <= it[0] and it[2] <= b[2] + 2 and b[1] - 2 <= it[1] and it[3] <= b[3] + 2 for b in taken)]
                for b in _cluster_boxes(items):
                    w, h = b[2] - b[0], b[3] - b[1]
                    if w < 30 or h < 14 or (h < 30 and w < 60) or b[1] < HEADER_BAND * page.height or b[3] > FOOTER_BAND * page.height:
                        continue
                    img = None
                    if assets_dir:
                        counters["img"] += 1
                        fn = f"img_{pno + 1:03d}_{counters['img']:03d}.png"
                        if _render(page, (b[0] - 3, b[1] - 3, b[2] + 3, b[3] + 3), os.path.join(assets_dir, fn)):
                            img = f"{prefix}/{fn}"
                    specials.append({"kind": "image", "label": "", "caption": "", "image": img, "bbox": b, "page": pno + 1})
            # ---- displayed equations: shown as a picture of the page, never read back as text
            rest = [s for s in segs if id(s) not in consumed]
            eqn = 0
            for grp in _equation_groups(rest, body_size):
                bx = [min(g.x0 for g in grp) - 3, min(g.top for g in grp) - 2, max(g.x1 for g in grp) + 3, max(g.bottom for g in grp) + 2]
                for it in _graphic_items(page):           # fraction bars, roots, braces that belong to the formula
                    if it[2] - it[0] < 160 and it[0] < bx[2] and it[2] > bx[0] and it[1] < bx[3] + 3 and it[3] > bx[1] - 3 and it[3] - it[1] < 60:
                        bx = [min(bx[0], it[0]), min(bx[1], it[1]), max(bx[2], it[2]), max(bx[3], it[3])]
                if any(b[0] - 2 <= bx[0] and bx[2] <= b[2] + 2 and b[1] - 2 <= bx[1] and bx[3] <= b[3] + 2 for b in taken):
                    continue
                if os.environ.get("EQDEBUG"):
                    print("EQ", pno + 1, [g.text for g in grp])
                drawing = any(it[2] - it[0] > 50 and it[3] - it[1] > 50 and it[0] < bx[2] and it[2] > bx[0] and it[1] < bx[3] and it[3] > bx[1]
                              for it in _graphic_items(page))
                if drawing:                                # OCR read a drawing's lettering as a formula -> it is a figure
                    eqn += 1
                    img = None
                    if assets_dir:
                        big = [min(bx[0], *(it[0] for it in _graphic_items(page) if it[2] - it[0] > 50 and it[3] - it[1] > 50 and it[0] < bx[2] and it[2] > bx[0] and it[1] < bx[3] and it[3] > bx[1])),
                               min(bx[1], *(it[1] for it in _graphic_items(page) if it[2] - it[0] > 50 and it[3] - it[1] > 50 and it[0] < bx[2] and it[2] > bx[0] and it[1] < bx[3] and it[3] > bx[1])),
                               max(bx[2], *(it[2] for it in _graphic_items(page) if it[2] - it[0] > 50 and it[3] - it[1] > 50 and it[0] < bx[2] and it[2] > bx[0] and it[1] < bx[3] and it[3] > bx[1])),
                               max(bx[3], *(it[3] for it in _graphic_items(page) if it[2] - it[0] > 50 and it[3] - it[1] > 50 and it[0] < bx[2] and it[2] > bx[0] and it[1] < bx[3] and it[3] > bx[1]))]
                        bx = big
                        counters["img"] += 1
                        fn = f"fig_{pno + 1:03d}_{counters['img']:03d}.png"
                        if _render(page, tuple(bx), os.path.join(assets_dir, fn)):
                            img = f"{prefix}/{fn}"
                    for g in grp:
                        consumed.add(id(g))
                    taken.append(tuple(bx))
                    specials.append({"kind": "figure", "label": f"Figure (untitled, page {pno + 1}-{eqn})", "caption": "", "image": img,
                                     "bbox": tuple(bx), "page": pno + 1})
                    continue
                eqn += 1
                img = None
                if assets_dir:
                    counters["img"] += 1
                    fn = f"eq_{pno + 1:03d}_{counters['img']:03d}.png"
                    if _render(page, tuple(bx), os.path.join(assets_dir, fn)):
                        img = f"{prefix}/{fn}"
                for g in grp:
                    consumed.add(id(g))
                taken.append(tuple(bx))
                specials.append({"kind": "figure", "label": f"Equation (page {pno + 1}-{eqn})", "caption": "", "image": img, "bbox": tuple(bx), "page": pno + 1,
                                 "equation": True})
            segs = [s for s in segs if id(s) not in consumed]
            out_pages.append(_order_page(p, segs, specials, pno))
            _release(page)                       # a 400-page standard would otherwise hold every page's characters in memory at once
            p["page"] = None
    _name_untitled_figures(out_pages, mentioned)
    return out_pages, warnings, body_size


def _name_untitled_figures(out_pages, mentioned):
    """A drawing with no readable caption ('Fig. 1' lost by OCR, or a photograph with no caption line) takes the number of the
    figure the text talks about, when that number is missing and fits between its neighbours in reading order."""
    figs = [i for pg in out_pages for i in pg if isinstance(i, dict) and i.get("kind") == "figure"]
    have = {re.sub(r"[A-D]$", "", f["label"].split()[-1]) for f in figs if re.match(r"Figure \d", f.get("label", ""))}
    want = sorted(int(n) for n in mentioned if re.fullmatch(r"\d{1,2}", n) and n not in have)
    for k, f in enumerate(figs):
        if not f.get("label", "").startswith("Figure (untitled") or f.get("equation"):
            continue
        prev = max([int(re.match(r"Figure (\d+)", g["label"]).group(1)) for g in figs[:k] if re.match(r"Figure \d", g.get("label", ""))] or [0])
        nxt = min([int(re.match(r"Figure (\d+)", g["label"]).group(1)) for g in figs[k + 1:] if re.match(r"Figure \d", g.get("label", ""))] or [999])
        fit = [n for n in want if prev < n < nxt]
        if len(fit) == 1:
            f["label"] = f"Figure {fit[0]}"
            f["label_inferred"] = True
            want.remove(fit[0])


# =============================================================================== displayed equations
_MATH_GLYPHS = re.compile(r"[\u221a\u2211\u222b\u2264\u2265\u2248\u00b1\u00d7\u00f7\u2212\u03a3\u03c3\u03c4\u03b5\u03bb\u03b3\u03c6\u0394]")


def _is_equation_line(text):
    """A line that is a formula, not a sentence: has '=' and nothing after it that reads like a word.
    ('d = diameter of the bar' is a definition and stays text; 'M = 0.36 f xu (d - 0.42 xu)' is a formula.)"""
    t = text.strip()
    if len(t) > 85 or len(t) < 2 or match_clause(t) or _NOTE_HEAD.match(t) or CAP_START.match(t):
        return False
    if re.match(r"^\(?\s*Page\s+\d|^[\u2018\u2019'\"]|^where\b|^Substitute\b", t, re.I) or re.search(r"\bPage\s+\d+,", t):
        return False                                   # amendment instructions / quoted text / 'where ...' lead-ins
    if "=" not in t and not (re.search(r"[\u221a\u2211\u222b\u03a3]", t) and len(t.split()) <= 8):
        return False                                   # '27 \u00b1 2 \u00b0C' is a sentence fragment, not a formula
    rhs = t.split("=", 1)[1] if "=" in t else t
    if re.search(r"[A-Za-z]{4,}", rhs) and not re.fullmatch(r"[^A-Za-z]*(?:sqrt|max|min|log|ln|sin|cos|tan)?[^A-Za-z]*", rhs, re.I):
        return False
    return True


def _is_fragment(text):
    """A numerator / denominator / limit line of a stacked formula: a few short tokens, hardly any words."""
    t = text.strip()
    if not t or len(t) > 34 or match_clause(t) or _NOTE_HEAD.match(t):
        return False
    return not re.search(r"[A-Za-z]{5,}", t)


def _equation_groups(segs, body_size):
    """Groups of segments (one displayed equation each: the '=' line plus the stacked lines above/below it)."""
    eq = [s for s in segs if _is_equation_line(s.text) and not s.foot]
    groups, used = [], set()
    for s in sorted(eq, key=lambda s: (s.flow[2] if s.flow else "F", s.top)):
        if id(s) in used:
            continue
        grp = [s]
        used.add(id(s))
        for _ in range(3):
            x0, x1 = min(g.x0 for g in grp) - 30, max(g.x1 for g in grp) + 30
            y0, y1 = min(g.top for g in grp), max(g.bottom for g in grp)
            side = s.side
            for c in segs:
                if id(c) in used or c.side != side or c.foot:
                    continue
                if c.x1 < x0 or c.x0 > x1:
                    continue
                gap = c.top - y1 if c.top >= y1 else y0 - c.bottom
                if gap > 0.9 * body_size or gap < -2:
                    continue
                if _is_fragment(c.text) or (_is_equation_line(c.text) and gap < 0.5 * body_size):
                    grp.append(c)
                    used.add(id(c))
                    y0, y1 = min(y0, c.top), max(y1, c.bottom)
        groups.append(grp)
    return groups


# =============================================================================== reading order
def _order_page(p, segs, specials, pno):
    strip = p["strip"]
    items = []
    for s in segs:
        items.append(s)
    for sp in specials:
        x0, y0, x1, y1 = sp["bbox"]
        if strip is None or (x1 - x0) > 0.58 * p["W"]:
            sp["side"] = "F"
        else:
            sp["side"] = "L" if (x0 + x1) / 2 < (strip[0] + strip[1]) / 2 else "R"
        sp["top"], sp["bottom"] = y0, y1
        items.append(sp)

    def top(i):
        return i.top if isinstance(i, Seg) else i["top"]

    def side(i):
        return i.side if isinstance(i, Seg) else i["side"]

    items.sort(key=lambda i: (top(i), 0 if side(i) != "R" else 1))
    ordered, run = [], []
    zones = []

    def close_run():
        if not run:
            return
        L = [i for i in run if side(i) == "L"]
        R = [i for i in run if side(i) == "R"]
        h = max(i.bottom if isinstance(i, Seg) else i["bottom"] for i in run) - min(top(i) for i in run)
        if ((len(L) >= 3 and len(R) >= 3 and h > 38) or (len(L) >= 3 and len(R) >= 2 and h > 30)):      # (3 + 2 lines: two short paragraphs side by side under a table)
            zones.append(("2col", sorted(L, key=top) + sorted(R, key=top)))
        else:
            zones.append(("1col", sorted(run, key=lambda i: (top(i), 0 if side(i) != "R" else 1))))
        run.clear()

    for i in items:
        if side(i) == "F":
            close_run()
            zones.append(("1col", [i]))
        else:
            run.append(i)
    close_run()
    # merge consecutive 1col zones so that flows are long
    for zi, (kind, its) in enumerate(zones):
        for i in its:
            flow = (pno, zi, side(i) if kind == "2col" else "F")
            if isinstance(i, Seg):
                i.flow = flow
            else:
                i["flow"] = flow
            ordered.append(i)
    return ordered
