"""Rules and drawings of a *scanned* page, found from the picture itself.

A page that is only an image has no vector lines or shapes, so the table/figure logic of pdflayout has nothing to anchor on.
This module reads the page picture and reports, in PDF points:
  * hs / vs  - long horizontal / vertical rules (table frames, header lines, bottom rules),
  * items    - bounding boxes of ink that is neither text (the OCR word boxes are removed) nor a table rule: drawings, graphs,
               and the fraction bars / roots / braces of displayed equations.
Needs numpy (installed with `pip install -r requirements.txt`); without it scanned pages simply have no rules or drawings.
"""
try:
    import numpy as np
except Exception:                              # pragma: no cover
    np = None

DPI = 150
DARK = 150


def available():
    return np is not None


def _runs(a, minlen):
    """Horizontal runs of dark pixels >= minlen long (rows may be 1 px skewed).  Returns [(row, x_start, x_end)]."""
    b = a | np.roll(a, 1, axis=0) | np.roll(a, -1, axis=0)
    cs = np.cumsum(b, axis=1, dtype=np.int32)
    cs = np.concatenate([np.zeros((b.shape[0], 1), np.int32), cs], axis=1)
    win = minlen
    full = (cs[:, win:] - cs[:, :-win]) >= 0.96 * win
    out = []
    for y in np.nonzero(full.any(axis=1))[0]:
        xs = np.nonzero(full[y])[0]
        start = prev = xs[0]
        for x in xs[1:]:
            if x > prev + 1:
                out.append((int(y), int(start), int(prev + win)))
                start = x
            prev = x
        out.append((int(y), int(start), int(prev + win)))
    return out


def _merge(runs, tol=4):
    """Rows of the same rule (a rule is 2-4 px thick) -> one rule (x0, x1, y0, y1) in pixels."""
    rules = []
    for y, x0, x1 in sorted(runs):
        for r in rules:
            if y <= r[3] + 2 and x0 <= r[1] + tol and x1 >= r[0] - tol:
                r[0], r[1], r[3] = min(r[0], x0), max(r[1], x1), y
                break
        else:
            rules.append([x0, x1, y, y])
    return rules


def analyse(page, word_boxes):
    """-> (hs, vs, items); everything in PDF points; hs/vs as (x0, x1, top, bottom)."""
    if np is None:
        return [], [], []
    im = page.to_image(resolution=DPI).original.convert("L")
    a = np.asarray(im) < DARK
    k = 72.0 / DPI
    H, W = a.shape
    minlen = int(36 / k)
    hr = [r for r in _merge(_runs(a, minlen)) if r[3] - r[2] <= 8]
    vr = [(r[2], r[3], r[0], r[1]) for r in _merge(_runs(a.T.copy(), int(24 / k))) if r[3] - r[2] <= 8]   # (y0,y1,x0,x1) of a vertical rule
    hs = [(r[0] * k, r[1] * k, r[2] * k, (r[3] + 1) * k) for r in hr]
    vs = [(r[2] * k, (r[3] + 1) * k, r[0] * k, r[1] * k) for r in vr]

    ink = a.copy()
    for x0, x1, y0, y1 in ((r[0], r[1], r[2], r[3]) for r in hr if (r[1] - r[0]) * k > 0.4 * W * k):   # table rules are not drawings
        ink[max(y0 - 2, 0):y1 + 3, max(x0 - 1, 0):x1 + 2] = False
    pad = int(1.5 / k) + 1
    for x0, top, x1, bottom in word_boxes:
        ink[max(int(top / k) - pad, 0):int(bottom / k) + pad + 1, max(int(x0 / k) - pad, 0):int(x1 / k) + pad + 1] = False
    # coarse grid (4 pt cells) -> connected blobs
    cell = max(int(4 / k), 1)
    gh, gw = H // cell, W // cell
    g = ink[:gh * cell, :gw * cell].reshape(gh, cell, gw, cell).sum(axis=(1, 3)) >= 2
    seen = np.zeros_like(g, bool)
    items = []
    for sy, sx in zip(*np.nonzero(g)):
        if seen[sy, sx]:
            continue
        stack, pts = [(sy, sx)], []
        seen[sy, sx] = True
        while stack:
            y, x = stack.pop()
            pts.append((y, x))
            for dy in (-2, -1, 0, 1, 2):          # a gap of one empty cell (4 pt) does not break a drawing
                for dx in (-2, -1, 0, 1, 2):
                    yy, xx = y + dy, x + dx
                    if 0 <= yy < gh and 0 <= xx < gw and g[yy, xx] and not seen[yy, xx]:
                        seen[yy, xx] = True
                        stack.append((yy, xx))
        ys = [p[0] for p in pts]
        xs = [p[1] for p in pts]
        x0, x1, t, b = min(xs) * cell * k, (max(xs) + 1) * cell * k, min(ys) * cell * k, (max(ys) + 1) * cell * k
        if (x1 - x0) >= 14 and (b - t) >= 10 and len(pts) >= 6:
            items.append((x0, t, x1, b))
    return hs, vs, items
