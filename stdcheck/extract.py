"""Read an uploaded standard (PDF, DOCX, TXT/MD) into a flat list of blocks.

Block shapes
    {"kind": "text",  "text": "..."}            one logical paragraph
    {"kind": "table", "rows": [[...], ...]}
    {"kind": "image", "path": "img_001.png"}    path relative to the assets dir

Returns (blocks, warnings).
"""
import os
import re
from collections import Counter

from .patterns import UNITS, REFLIST_RE, join_paragraphs, match_annex, match_clause, match_list_item, match_note
from .text_utils import look_alike_numbers


def extract_blocks(path, assets_root=None, prefix="doc", loose_images=False, max_pages=None):
    """Images are saved under <assets_root>/<prefix>/ and referenced as "<prefix>/<file>"."""
    ext = os.path.splitext(path)[1].lower()
    assets_dir = None
    if assets_root:
        assets_dir = os.path.join(assets_root, prefix)
        os.makedirs(assets_dir, exist_ok=True)
    if ext in (".txt", ".md"):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return _from_text(f.read())
    if ext == ".docx":
        return _from_docx(path, assets_dir, prefix)
    if ext == ".pdf":
        return _from_pdf(path, assets_dir, prefix, loose_images, max_pages)
    raise ValueError(f"Unsupported file type '{ext}'. Use PDF, DOCX or TXT.")


# ----------------------------------------------------------------------------- text
def _from_text(text):
    blocks, buf, tbl = [], [], []

    def flush_text():
        for p in join_paragraphs(buf):
            blocks.append({"kind": "text", "text": p})
        buf.clear()

    def flush_table():
        if tbl:
            blocks.append({"kind": "table", "rows": [r[:] for r in tbl]})
            tbl.clear()

    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("|"):
            flush_text()
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            tbl.append(cells)
        else:
            flush_table()
            buf.append(s if s else None)
    flush_table()
    flush_text()
    return blocks, []


# ----------------------------------------------------------------------------- docx
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _from_docx(path, assets_dir, prefix="doc"):
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = Document(path)
    blocks, warnings, lines = [], [], []
    img_n = 0
    auto_numbered = 0

    def flush():
        for p in join_paragraphs(lines):
            blocks.append({"kind": "text", "text": p})
        lines.clear()

    for child in d.element.body.iterchildren():
        tag = child.tag.split("}")[1]
        if tag == "p":
            p = Paragraph(child, d)
            txt = re.sub(r"\s+", " ", p.text.replace("\n", " ")).strip()
            if child.find(f".//{_W}numPr") is not None and txt and not re.match(r"^(\(?\w{1,4}\)|\d)", txt):
                auto_numbered += 1
            blips = child.findall(f".//{_A}blip")
            if txt:
                # a Word paragraph is already a logical paragraph
                lines.append(None)
                lines.append(txt)
                lines.append(None)
            for b in blips:
                rid = b.get(f"{_R}embed")
                if rid and assets_dir:
                    try:
                        part = d.part.related_parts[rid]
                        ext = os.path.splitext(str(part.partname))[1] or ".png"
                        img_n += 1
                        fn = f"img_{img_n:03d}{ext}"
                        with open(os.path.join(assets_dir, fn), "wb") as f:
                            f.write(part.blob)
                        flush()
                        blocks.append({"kind": "image", "path": f"{prefix}/{fn}"})
                    except Exception:
                        warnings.append("An embedded image could not be read.")
        elif tag == "tbl":
            flush()
            t = Table(child, d)
            rows = []
            for r in t.rows:
                seen, cells = set(), []
                for c in r.cells:
                    if id(c._tc) in seen:
                        cells.append("")
                    else:
                        seen.add(id(c._tc))
                        cells.append(re.sub(r"\s+", " ", c.text).strip())
                if any(cells):
                    rows.append(cells)
            if rows:
                blocks.append({"kind": "table", "rows": rows})
    flush()
    if auto_numbered:
        warnings.append(
            f"{auto_numbered} paragraph(s) use Word automatic numbering; those clause numbers are not stored in the file "
            "and cannot be recovered. Use a PDF export of the standard if clause numbers look missing."
        )
    return blocks, warnings


# ----------------------------------------------------------------------------- pdf
_TOC_LINE = re.compile(r"(?:\.{3,}|(?:\. ){3,}|_{3,})\s*[\divxlc]+\s*$", re.I)
_NUM_ONLY = re.compile(r"^(?:[A-Z]{1,2}[-.])?\d+(?:\.\d+)+$")
_ANNEX_HEAD = re.compile(r"^ANNEX(?:URE)?\s+[A-Z]{1,2}\b|^Annex(?:ure)?\s+[A-Z]{1,2}\b")
_PAREN_ONLY = re.compile(r"^\(.*\)$")
_AMD_HDR = re.compile(r"^[(\[]\s*(?:Pages?|Pg\.?|P\.)\s*\d+", re.I)


_OPEN_END = re.compile(
    r"(?:\b(?:of|the|and|to|in|for|with|as|a|an|or|by|from|on|at|that|which|than|be|is|are|shall|should|may|not|under|per|between|"
    r"any|each|such|this|these|those|where|when|if|its|their|IS|IEC|ISO|EN|BS|ASTM|ANSI|IEEE|DIN|JIS|Part|No|clause|table|figure)|[,\u2013\u2014-])$")


def _continues(prev, t):
    """A line that stops mid-sentence (no full stop, colon or semicolon; or ending in a word that cannot end a sentence) and
    is followed by lower-case text, or by a number after 'IS', is the same paragraph, whatever the line spacing or size says."""
    if not prev or not t or re.search(r"[.:;?!]\s*$", prev):
        return False
    if re.match(r"^\s*(?:\(?[a-z0-9ivx]{1,4}[).]\s|NOTE|Note|Table|Figure|Fig\.)", t) and not t[:1].islower():
        return False
    if t[:1].islower():
        return not re.match(r"^\(?[a-z]{1,2}\)\s", t)
    return bool(_OPEN_END.search(prev)) and bool(re.match(r"^[\dA-Z(\[]", t)) and not match_clause(t)


def _starts_block(seg):
    t = seg.text.strip()
    return bool(_AMD_HDR.match(t) or match_clause(t) or match_list_item(t) or match_note(t) or match_annex(t) or REFLIST_RE.match(t) or _NUM_ONLY.match(t))


_LOWER_CLAUSE = re.compile(r"^(?P<num>\d{1,2}(?:\.\d+)+)\.?\s+(?P<rest>[a-z].*)$")


def _successor(num, lastnum):
    """Is `num` the clause that can directly follow `lastnum`?  (next sibling, first child, or next sibling of an ancestor)"""
    try:
        a = [int(x) for x in num.split(".")]
        b = [int(x) for x in lastnum.split(".")]
    except ValueError:
        return False
    cands = [b + [1]] + [b[:k] + [b[k] + 1] for k in range(len(b))]
    return a in cands


_NUM_HEAD = re.compile(r"^((?:[\d\u00a7]{1,3})(?:\.[\d\u00a7]{1,3})+)([)\],;:]?)(?=\s+\S)")


def _fix_ocr_number(t, last):
    """'26.2.8.1 Lap splices' printed between 26.2.5 and 26.2.5.2, '\u00a7.\u00a7.2 Admixtures', '6.1.3) Concrete of grades ...':
    a digit read as a look-alike, or a stray mark after the number.  A digit is changed only when the number cannot follow the
    previous clause but exactly one look-alike reading can; a stray mark is dropped only when the number is the expected next one."""
    prev = last.get("clause")
    m = _NUM_HEAD.match(t)
    if not m:
        return None
    raw, mark = m.group(1), m.group(2)
    num = raw.replace("\u00a7", "5")
    if num != raw:                                       # the section sign is never part of a clause number
        return num + t[m.end(1) + len(mark):]
    if not prev:
        return None
    if _successor(num, prev):
        return num + t[m.end():] if mark else None
    fits = [v for v in look_alike_numbers(num) if _successor(v, prev)]
    return fits[0] + t[m.end(1) + len(mark):] if len(fits) == 1 else None


def _sequence_clause(t, last):
    """OCR sometimes drops the first word of a clause ('21.1 or structural element...'); a lower-case start is accepted when
    the number is exactly the one expected after the previous clause.  Returns the text with the first letter capitalised."""
    m = _LOWER_CLAUSE.match(t)
    if not m or not last.get("clause") or m.group("rest").split()[0].lower().strip(".,;:()") in UNITS:
        return None
    if not _successor(m.group("num"), last["clause"]):
        return None
    return m.group("num") + " " + m.group("rest")[0].upper() + m.group("rest")[1:]


_LIST_HEAD = re.compile(r"^\W*IS\s*No\.?\s+Title\W*$", re.I)
_LONE_YEAR = re.compile(r"^(?:19|20)\d{2}$")


def _split_cols(seg, bx):
    a = [w.text for w in seg.words if (w.x0 + w.x1) / 2 < bx and w.x0 < bx - 4]
    b = [w.text for w in seg.words if not ((w.x0 + w.x1) / 2 < bx and w.x0 < bx - 4)]
    return " ".join(a), " ".join(b)


_TOC_TITLE = re.compile(r"^\W*(?:table\s+of\s+)?contents?\W*$", re.I)
_TOC_PAGE_NO = re.compile(r"(?:\.{3,}|\s)\s*\d{1,3}\s*$")


def _contents_pages(pages):
    """Indices of 'CONTENTS' pages (title + clause titles with page numbers) at the front of the document."""
    from .pdflayout import Seg
    out = set()
    started = False
    for i, els in enumerate(pages[:14]):
        segs = [e for e in els if isinstance(e, Seg)]
        if not segs:
            continue
        has_title = any(_TOC_TITLE.match(s.text) for s in segs[:8])
        body = [s for s in segs if len(s.text) > 3]
        share = sum(1 for s in body if _TOC_PAGE_NO.search(s.text)) / max(len(body), 1)
        # the page numbers of a contents list often stand alone in their own column
        bare = sum(1 for s in segs if re.fullmatch(r"(?:\d{1,3}\s*)+|PAGE", s.text.strip())) / len(segs)
        tocish = share >= 0.3 or bare >= 0.25
        if has_title and tocish:
            started = True
            out.add(i)
        elif started and (share >= 0.45 or bare >= 0.25) and len(body) >= 8:
            out.add(i)
        elif started:
            break
    return out


_AMD_MARK = re.compile(r"^\W*(?:amendment\s+(?:no\.?\s*)?\d|amend\.?\s*no\.?\s*\d+\s+to\b)", re.I)


def _front_amendment_pages(pages, already):
    """Reprints 'incl. Amendment No. 1-3' carry the amendment sheets in front of the standard.  They are amendments, not the
    standard: leave them out here (they belong to the amendment stage)."""
    from .pdflayout import Seg
    title = None
    for i, els in enumerate(pages[:40]):
        if i == 0 or i in already:
            continue
        segs = [e for e in els if isinstance(e, Seg)]
        head = [s.text.strip() for s in segs[:6]]
        if any(re.fullmatch(r"(?i)indian\s+standard", h) for h in head) and any(re.fullmatch(r"(?i)foreword", s.text.strip()) for s in segs[:14]):
            title = i
            break
    if title is None:
        return set()
    marked = [i for i in range(1, title) if i not in already and any(_AMD_MARK.match(s.text) for s in pages[i] if isinstance(s, Seg))]
    if not marked:
        return set()
    return {i for i in range(marked[0], title) if i not in already}


_COMMITTEE = re.compile(r"\bCOMMITTEE\s+COMPOSITION\b|^\W*(?:Sectional\s+Committee|Panel)\b.*\bMembers?\b", re.I)
_COMMITTEE_STOP = re.compile(r"^\W*(?:SECTION\s+\d|ANNEX(?:URE)?\s+[A-Z]\b|\d{1,2}\s+[A-Z]{3,})", re.I)


def _drop_committee(pages):
    """The 'Committee composition' list of members (names and organisations) is not requirement text."""
    from .pdflayout import Seg
    on, gone = False, []
    for pi, els in enumerate(pages):
        keep = []
        for e in els:
            if isinstance(e, Seg):
                t = e.text.strip()
                if not on and ((re.search(r"\bCOMPOSITION\b", t) and len(t) < 70 and not re.search(r"\b(?:CHEMICAL|MATERIAL|MIX|COMPOUND|ALLOY|MASS)\b", t, re.I)) or keep and isinstance(keep[-1], Seg) and re.search(r"\(Foreword\)\W*$", keep[-1].text) and re.match(r"^[A-Z][\w ,&'-]{0,50}Sectional\s+Committee,?\s*[A-Z]{2,5}\s*\d+\s*(?:Organi[sz]ation)?\s*$", t)):
                    on = True
                    while keep and isinstance(keep[-1], Seg) and re.match(r"^\W*(?:ANNEX(?:URE)?\s+[A-Z](?:\s*\(Foreword\))?|\(Foreword\)|COMMITTEE)\W*$", keep[-1].text.strip(), re.I):
                        keep.pop()
            if on:
                if pi not in gone:
                    gone.append(pi)
                continue
            keep.append(e)
        pages[pi] = keep
    return gone


def _from_pdf(path, assets_dir, prefix="doc", loose_images=False, max_pages=None):
    from .pdflayout import Seg, _phrases, analyse_pdf

    from .pdflayout import RUNNING_IDS
    pages, warnings, body = analyse_pdf(path, assets_dir, prefix, loose_images, max_pages)
    running = RUNNING_IDS.pop(path, None)
    skipped = _contents_pages(pages)
    if skipped:
        pages = [[] if i in skipped else els for i, els in enumerate(pages)]
        warnings.append(f"Contents page(s) {_ranges([i + 1 for i in sorted(skipped)])} were left out (a list of clause titles with page numbers is not part of the requirements).")
    front_amd = _front_amendment_pages(pages, skipped)
    if front_amd:
        pages = [[] if i in front_amd else els for i, els in enumerate(pages)]
        warnings.append(f"Page(s) {_ranges([i + 1 for i in sorted(front_amd)])} are amendment sheets bound in front of the standard; they were not read as part of it "
                        "(upload the amendments in the amendment stage instead).")
    com = _drop_committee(pages)
    if com:
        warnings.append(f"The committee composition list on page(s) {_ranges([i + 1 for i in com])} was left out.")
    # a page is two-column when many lines of running text stand in two columns; the one or two left-overs next to a full-width
    # table (its column gap looks like a gutter) do not make it so
    side_count = {}
    for els in pages:
        for e in els:
            if isinstance(e, Seg) and e.side in ("L", "R"):
                side_count[e.flow[0] + 1] = side_count.get(e.flow[0] + 1, 0) + 1
    two_col = sorted(pg for pg, n in side_count.items() if n >= 8)
    if two_col:
        warnings.append(f"Two-column layout detected on page(s) {_ranges(two_col)}; columns were read left column first, then right.")

    blocks, para, pending = [], [], []
    last = {"seg": None, "numonly": False}
    foot = []

    def flush_foot():
        cur = None
        for t in foot:
            m = re.match(r"^(\d{1,2}|\*+)\s+(.*)$", t)
            if m:
                cur = {"kind": "footnote", "label": m.group(1), "text": m.group(2)}
                blocks.append(cur)
            elif cur is not None:
                cur["text"] += " " + t
            else:
                cur = {"kind": "footnote", "label": "", "text": t}
                blocks.append(cur)
        foot.clear()

    def flush():
        if para:
            text = ""
            for piece in para:
                if not text:
                    text = piece
                elif text.endswith("-") and not text.endswith(" -") and piece[:1].islower():
                    text += piece
                else:
                    text += " " + piece
            blocks.append({"kind": "text", "text": re.sub(r"\s+", " ", text).strip()})
            para.clear()
        for sp in pending:
            blocks.append(sp)
        pending.clear()

    def special(e):
        if e["kind"] == "image":
            return {"kind": "image", "path": e.get("image"), "page": e["page"]}
        b = {"kind": e["kind"], "label": e["label"], "caption": e.get("caption", ""), "page": e["page"]}
        if e["kind"] == "table":
            b.update(rows=e.get("rows", []), notes=e.get("notes", []), clause_ref=e.get("clause_ref", ""), image=e.get("image"), as_image=bool(e.get("as_image")))
        else:
            b.update(image=e.get("image"), clause_ref="", notes=[])
        if b.get("image"):
            b["image"] = b["image"]
        return b

    annex_left, annex_title = 0, False
    lm = {"on": False, "bx": {}, "cand": {}, "entry": None}

    def list_flush():
        en = lm["entry"]
        if en:
            txt = re.sub(r"\s+", " ", " ".join(x for x in (" ".join(en["A"]), " ".join(en["B"])) if x)).strip()
            if txt:
                blocks.append({"kind": "text", "text": txt, "list_entry": True})
        lm["entry"] = None

    def list_seg(e, t):
        """one line of an 'IS No. | Title' list: keep each entry together although the two columns wrap independently"""
        key = e.flow[2] if e.flow else "F"
        ph = _phrases(e, gap=7.5)
        if len(ph) >= 2 and ph[1][0] - ph[0][1] >= 8:
            lm["cand"].setdefault(key, []).append((ph[0][1] + ph[1][0]) / 2)
        c = sorted(lm["cand"].get(key, []))
        bx = c[len(c) // 2] if c else (ph[0][1] + 6 if ph else 0)
        A, B = _split_cols(e, bx)
        en = lm["entry"]
        pending_year = en is not None and en["A"] and en["A"][-1].rstrip().endswith(":") and not en.get("closed")
        if A and not (pending_year and _LONE_YEAR.match(A.strip())):
            list_flush()
            lm["entry"] = {"A": [A], "B": [B] if B else []}
        elif A and en is not None:
            en["A"].append(A)
            if B:
                en["B"].append(B)
        elif en is not None:
            if B:
                en["B"].append(B)
        elif B:
            lm["entry"] = {"A": [], "B": [B]}

    for els in pages:
        for e in els:
            if not isinstance(e, Seg):
                if para:
                    pending.append(special(e))
                else:
                    blocks.append(special(e))
                continue
            t = e.text.strip()
            if not t or _TOC_LINE.search(t):
                continue
            fx = _fix_ocr_number(t, last) if not e.foot else None
            if fx:
                w0 = e.words[0]
                w0.text = fx.split(" ", 1)[0]
                e._fix()
                t = e.text.strip()
            if e.foot:
                foot.append(t)
                continue
            if _LIST_HEAD.match(t):
                flush()
                list_flush()
                lm["on"] = True
                lm["bx"], lm["cand"] = {}, {}
                continue
            if lm["on"]:
                leave = bool(_AMD_HDR.match(t) or match_annex(t) or _ANNEX_HEAD.match(t) or e.size >= body + 1 or
                             re.match(r"^[A-Z]-\d", t) or
                             ((e.bold_all or e.style_head) and match_clause(t) is not None and re.match(r"^\d{1,2}(?:\.\d+)*\s+[A-Z]", t)))
                if not leave:
                    list_seg(e, t)
                    last["seg"] = e
                    continue
                list_flush()
                lm["on"] = False
            prev = last["seg"]
            new = not para
            seqt = _sequence_clause(t, last) if not _starts_block(e) else None
            if seqt:
                t = seqt
            if not new:
                same_flow = prev is not None and prev.flow == e.flow
                gap = e.top - prev.bottom if same_flow else 0
                if (_starts_block(e) or seqt or _ANNEX_HEAD.match(t)) and not _out_of_sequence(t, last):
                    new = True
                elif annex_left > 0:
                    new = False if (e.size >= body + 1 or t.isupper() or _PAREN_ONLY.match(t)) else True
                elif same_flow and _continues(prev.text.strip(), t) and gap <= 1.3 * max(e.size, 8):
                    new = False              # the sentence is not finished: a line-height / size misreading by OCR is not a new paragraph
                elif same_flow and gap > 0.5 * max(e.size, 8):
                    new = True
                elif same_flow and abs(e.size - prev.size) >= 1.0 and not (prev.bold_all and e.bold_all):
                    new = True               # NOTE text (smaller) <-> body text
                elif last["numonly"] and (e.size > prev.size + 0.5 or (prev.bold_all and not e.bold_all)):
                    new = True               # IEC term:  "201.3.215" / "TRANSDUCER ASSEMBLY" / definition text
                elif prev is not None and _NUM_ONLY.match(prev.text.strip()):
                    new = False
                elif prev is not None and prev.bold_all and match_clause(prev.text.strip()) and "\u2014" not in prev.text \
                        and re.search(r"\s[\u2014\u2015\u2013]\s", t[:60]) and not prev.text.rstrip().endswith((".", ":", ";")):
                    new = False          # a long term wrapped onto the next line:  "3.13 Interlocking ... Paving / Blocks - definition"
                elif prev is not None and prev.bold_all and not (e.words[0].bold or e.bold_all) and not t[:1].islower():
                    new = True
                elif prev is not None and prev.style_head and not e.style_head and not t[:1].islower() and \
                        match_clause(prev.text.strip()) is not None:
                    new = True
            if new:
                flush()
                annex_left = 2 if _ANNEX_HEAD.match(t) else 0
                annex_title = False
            elif annex_left:
                is_paren = bool(_PAREN_ONLY.match(t))
                is_title = (t.isupper() or e.size >= body + 1) and not annex_title
                if is_paren:
                    annex_left -= 1
                elif is_title or (annex_title and (t.isupper() or e.size >= body + 1)):
                    annex_title = True
                    annex_left -= 0
                else:
                    flush()
                    annex_left = 0
            if not para:
                last["numonly"] = bool(_NUM_ONLY.match(t))
            elif new:
                last["numonly"] = bool(_NUM_ONLY.match(t))
            para.append(t)
            last["seg"] = e
            if new:
                mc = match_clause(t)
                if mc and re.fullmatch(r"\d+(?:\.\d+)*", mc[0]):
                    last["clause"] = mc[0]
            mt = re.match(r"^(\d{1,3})\s+\S", t)
            if (new and mt and not re.match(r"^\d+\.\d", t) and _starts_block(e) and not _out_of_sequence(t, last)
                    and (e.bold_all or e.style_head or re.match(r"^\d{1,3}\s+[A-Z][A-Z ,&:;()/'-]{3,}", t))):
                last["top"] = int(mt.group(1))
        flush_foot()
    list_flush()
    flush()
    if running and blocks:
        blocks[0]["running_id"] = running.most_common(1)[0][0]
    return blocks, warnings


def _out_of_sequence(t, last):
    """'33 Grade' wrapped onto a line of its own is not clause 33: a new top-level number must follow the previous one closely."""
    m = re.match(r"^(\d{1,3})\s+\S", t)
    if not m or re.match(r"^\d+\.\d", t):
        return False
    n, top = int(m.group(1)), last.get("top", 0)
    if top and n > top + 3:
        return True
    return False


def _ranges(nums):
    out, start, prev = [], None, None
    for n in nums + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(str(start) if start == prev else f"{start}\u2013{prev}")
            start = prev = n
    return ", ".join(out)
