"""Stage 1: break a standard down into a checklist.

    blocks --parse_structure--> items --build_rows--> rows

`parse_structure` understands numbered clauses, headings, notes, list items, tables and
figures.  `build_rows` splits clauses into sentences and puts every referred table / figure
in a row directly below each sentence that mentions it (repeating it for every mention).

The same two functions are re-used by the amendment engine to turn amendment content into rows.
"""
import re

from . import model
from .patterns import (
    clause_key, looks_like_heading, match_annex, match_caption, match_clause, match_list_item, match_note,
)
from .references import find_external_refs, find_internal_refs, std_key, STD_RE
from .text_utils import split_sentences

_HEAD_DASH = re.compile(r"^(?P<title>[^—–]{2,90}?)\s+[—–]\s+(?P<body>\S.*)$")
_VERBS = re.compile(r"\b(shall|should|must|may|will|is|are)\b", re.I)


def _depth(key):
    return key.count(".") + 1


def _norm_table_label(label):
    return label


# ----------------------------------------------------------------------------- structure
def parse_structure(blocks, default_clause=None, include_front_matter=False):
    """Returns (items, tables, figures, warnings).

    item = {"t": "heading", key, display, title, level}
         | {"t": "para", key, display, kind, label, text, lead_in}
         | {"t": "table_def", label} | {"t": "figure_def", label}
    """
    items, tables, figures, warnings = [], {}, {}, []
    cur = default_clause  # {"key", "display"}
    started = bool(default_clause) or include_front_matter
    skipped_front = 0
    in_notes, note_idx = False, 0
    last_colon_sentence = ""
    unnamed_tables = 0
    consumed = set()
    n = len(blocks)

    def register_table(label, caption, rows, merge_continued=False, extra=None):
        extra = extra or {}
        if label in tables and merge_continued:
            old = tables[label]["rows"]
            add = rows[1:] if old and rows and [c.strip().lower() for c in rows[0]] == [c.strip().lower() for c in old[0]] else rows
            tables[label]["rows"] = old + add
            tables[label].setdefault("notes", []).extend(extra.get("notes") or [])
            if extra.get("image") and extra["image"] != tables[label].get("image"):
                tables[label].setdefault("more_images", []).append(extra["image"])
            return False
        tables[label] = {"caption": caption, "rows": rows}
        for k in ("notes", "image", "clause_ref", "as_image"):
            if extra.get(k):
                tables[label][k] = extra[k]
        return True

    i = 0
    while i < n:
        b = blocks[i]
        if i in consumed or b["kind"] == "image":
            i += 1
            continue

        if b["kind"] in ("table", "figure") and b.get("label"):
            label = b["label"]
            caption = b.get("caption", "")
            if b["kind"] == "table":
                continued = bool(re.search(r"continued|concluded|contd", caption, re.I))
                caption = re.sub(r"[\s—–\-(]*(continued|concluded|contd\.?)\)?", "", caption, flags=re.I).strip()
                if started and register_table(label, caption, b.get("rows", []), merge_continued=continued or label in tables,
                                              extra={"notes": b.get("notes"), "image": b.get("image"), "clause_ref": b.get("clause_ref"), "as_image": b.get("as_image")}):
                    items.append({"t": "table_def", "label": label})
            elif started and (label not in figures or not figures[label].get("image")):
                new_def = label not in figures
                figures[label] = {"caption": caption, "image": b.get("image")}
                if new_def:
                    items.append({"t": "figure_def", "label": label})
            i += 1
            continue

        if b["kind"] == "footnote":
            if started and cur is not None:
                items.append({"t": "para", "key": cur["key"], "display": cur["display"], "kind": "note",
                              "label": f"Footnote {b['label']}".strip(), "text": b["text"], "lead_in": ""})
            i += 1
            continue

        if b["kind"] == "table":
            label, caption = None, ""
            if i + 1 < n and blocks[i + 1]["kind"] == "text":
                cap = match_caption(blocks[i + 1]["text"])
                if cap and cap["kind"] == "table":
                    label, caption = cap["label"], cap["title"]
                    consumed.add(i + 1)
            if label is None:
                unnamed_tables += 1
                label = f"Table (unnumbered {unnamed_tables})"
                warnings.append(f"A table without a caption was found near clause {cur['display'] if cur else '?'}; it is labelled '{label}'.")
            if started and register_table(label, caption, b["rows"]):
                items.append({"t": "table_def", "label": label})
            i += 1
            continue

        text = b["text"].strip()
        if not text:
            i += 1
            continue

        # ---- table / figure captions
        cap = match_caption(text)
        if cap:
            if cap["kind"] == "table":
                nxt = blocks[i + 1] if i + 1 < n else None
                if nxt is not None and nxt["kind"] == "table":
                    consumed.add(i + 1)
                    continued = bool(re.search(r"continued|concluded|contd", cap["title"], re.I))
                    title = re.sub(r"[\s—–\-(]*(continued|concluded|contd\.?)\)?", "", cap["title"], flags=re.I).strip()
                    if started:
                        if register_table(cap["label"], title, nxt["rows"], merge_continued=continued):
                            items.append({"t": "table_def", "label": cap["label"]})
                    i += 1
                    continue
                if not (cur is None and not started):
                    # caption with no extractable table body
                    if cap["label"] not in tables and started:
                        tables[cap["label"]] = {"caption": cap["title"], "rows": []}
                        items.append({"t": "table_def", "label": cap["label"]})
                        warnings.append(f"{cap['label']} caption found but no table content could be extracted.")
                    i += 1
                    continue
            elif not cap["title"] and not (i + 1 < n and blocks[i + 1]["kind"] in ("image", "figure")) \
                    and not (i > 0 and blocks[i - 1]["kind"] in ("image", "figure")):
                cap = None          # "Fig. 7." alone on a line is a reference, not a caption
            else:
                img = None
                if i > 0 and blocks[i - 1]["kind"] == "image":
                    img = blocks[i - 1]["path"]
                elif i + 1 < n and blocks[i + 1]["kind"] == "image":
                    img = blocks[i + 1]["path"]
                    consumed.add(i + 1)
                if started and cap["label"] not in figures:
                    figures[cap["label"]] = {"caption": cap["title"], "image": img}
                    items.append({"t": "figure_def", "label": cap["label"]})
                i += 1
                continue

        # ---- annex heading
        an = match_annex(text)
        if an:
            started = True
            aid, title = an
            cur = {"key": aid, "display": f"Annex {aid}"}
            items.append({"t": "heading", "key": aid, "display": f"Annex {aid}", "title": title or f"Annex {aid}", "level": 1})
            in_notes = False
            i += 1
            continue

        # ---- numbered clause
        mc = match_clause(text)
        if mc and in_notes and re.fullmatch(r"\d+", mc[0]) and int(mc[0]) == note_idx + 1 and not looks_like_heading(mc[1]):
            # numbered note inside a NOTES block
            note_idx += 1
            items.append({"t": "para", "key": cur["key"], "display": cur["display"], "kind": "note",
                          "label": f"Note {mc[0]}", "text": mc[1], "lead_in": ""})
            i += 1
            continue
        if mc:
            num, rest = mc
            key = clause_key(num)
            started = True
            in_notes = False
            cur = {"key": key, "display": num.rstrip(".").replace("-", ".") if num[0].isalpha() else num.rstrip(".")}
            hd = _HEAD_DASH.match(rest)
            if hd and len(hd.group("title").split()) <= 10 and not _VERBS.search(hd.group("title")) and "." not in hd.group("title"):
                items.append({"t": "heading", "key": key, "display": cur["display"], "title": hd.group("title").strip(), "level": _depth(key)})
                items.append({"t": "para", "key": key, "display": cur["display"], "kind": "clause", "label": "", "text": hd.group("body").strip(), "lead_in": ""})
            elif looks_like_heading(rest):
                items.append({"t": "heading", "key": key, "display": cur["display"], "title": rest.strip(), "level": _depth(key)})
            else:
                items.append({"t": "para", "key": key, "display": cur["display"], "kind": "clause", "label": "", "text": rest.strip(), "lead_in": ""})
            last_colon_sentence = rest.strip() if rest.strip().endswith(":") else ""
            i += 1
            continue

        if not started:
            skipped_front += 1
            i += 1
            continue
        if cur is None:
            cur = {"key": "0", "display": "—"}

        # ---- notes
        mn = match_note(text)
        if mn:
            num, body = mn
            if not body and not num:        # "NOTES" alone starts a numbered notes block
                in_notes, note_idx = True, 0
                i += 1
                continue
            label = f"Note {num}" if num else "Note"
            if num and num.isdigit():
                note_idx = int(num)
            items.append({"t": "para", "key": cur["key"], "display": cur["display"], "kind": "note", "label": label, "text": body, "lead_in": ""})
            i += 1
            continue

        # ---- list items
        ml = match_list_item(text)
        if ml:
            lab, body = ml
            items.append({"t": "para", "key": cur["key"], "display": cur["display"], "kind": "list",
                          "label": f"({lab})" if lab != "•" else "•", "text": body, "lead_in": last_colon_sentence})
            i += 1
            continue

        # ---- plain continuation paragraph of the current clause
        items.append({"t": "para", "key": cur["key"], "display": cur["display"], "kind": "clause", "label": "", "text": text, "lead_in": ""})
        last_colon_sentence = text if text.endswith(":") else ""
        i += 1

    if skipped_front and not include_front_matter and not default_clause:
        warnings.append(f"{skipped_front} paragraph(s) before the first numbered clause (cover/foreword) were left out of the checklist.")
    return items, tables, figures, warnings


# ----------------------------------------------------------------------------- rows
_UNUSED_CAP = re.compile(r"\b(Table|Figure)\s+([A-Z]{0,2}\.?\d+(?:\.\d+)*[A-Z]?)\s*[\u2013\u2014-]\s*Not\s+used\b\.?", re.I)


def build_rows(items, tables, figures, uid, added_by=None, stage=1, origin="master", existing_tables=None,
               existing_figures=None, orphan_extra_ok=True):
    """Turn structure items into rows. Returns (rows, warnings).

    `existing_tables/figures` let amendment content refer to tables that already live in the document."""
    lib_t = dict(existing_tables or {})
    lib_t.update(tables)
    lib_f = dict(existing_figures or {})
    lib_f.update(figures)
    warnings = []

    # "Table 11 - Not used" / "Figure H.3 - Not used": numbering placeholders kept by adopted standards.
    # They are not content; remove them from the text so they neither become sentences nor raise warnings,
    # and remember the labels so a mention of them is not reported as missing.
    unused = set()
    cleaned = []
    for it in items:
        if it["t"] == "para":
            txt = it["text"]
            for m in _UNUSED_CAP.finditer(txt):
                unused.add(f"{m.group(1).capitalize()} {m.group(2)}")
            if unused:
                txt = re.sub(r"\s{2,}", " ", _UNUSED_CAP.sub(" ", txt)).strip()
                if not txt or not re.search(r"\w", txt) or re.fullmatch(r"(?i)not used\.?", txt):
                    continue
                it = {**it, "text": txt}
        cleaned.append(it)
    items = cleaned

    # pass 1: sentences + which tables/figures are referenced anywhere
    expanded = []
    referenced = set()
    for it in items:
        if it["t"] == "para":
            sents = split_sentences(it["text"])
            for s in sents:
                ext = find_external_refs(s)
                labels = find_internal_refs(s, ext)
                referenced.update(labels)
                expanded.append({**it, "t": "sent", "text": s, "labels": labels})
        else:
            expanded.append(it)

    rows = []
    for it in expanded:
        t = it["t"]
        if t == "heading":
            r = model.make_text_row(uid(), "heading", it["display"], it["key"], it["title"], kind="heading",
                                    level=it.get("level", 1), added_by=added_by, stage=stage, origin=origin)
            rows.append(r)
        elif t == "sent":
            kind = it["kind"]
            suffix = it["label"]
            clause_no = it["display"] if kind == "clause" else f"{it['display']} {suffix}".strip() if kind == "note" else f"{it['display']} {suffix}"
            r = model.make_text_row(uid(), "sentence", clause_no, it["key"], it["text"], kind=kind,
                                    level=_depth(it["key"]) if it["key"][0].isdigit() or "." in it["key"] else 1,
                                    added_by=added_by, stage=stage, origin=origin, lead_in=it.get("lead_in", ""))
            rows.append(r)
            for label in it["labels"]:
                if label in lib_t:
                    rows.append(model.make_attached_row(uid(), "table", label, {"label": label, **lib_t[label]}, r["uid"],
                                                        clause_no, it["key"], added_by, stage, origin))
                elif label in lib_f:
                    rows.append(model.make_attached_row(uid(), "figure", label, {"label": label, **lib_f[label]}, r["uid"],
                                                        clause_no, it["key"], added_by, stage, origin))
                elif label not in unused:
                    warnings.append(f"{label} is mentioned in clause {clause_no} but was not found in the document.")
        elif t == "table_def":
            if it["label"] not in referenced:
                rows.append(model.make_attached_row(uid(), "table", it["label"], {"label": it["label"], **lib_t[it["label"]]},
                                                    None, it["label"], "", added_by, stage, origin, orphan=True))
        elif t == "figure_def":
            if it["label"] not in referenced:
                rows.append(model.make_attached_row(uid(), "figure", it["label"], {"label": it["label"], **lib_f[it["label"]]},
                                                    None, it["label"], "", added_by, stage, origin, orphan=True))
    return rows, warnings


# ----------------------------------------------------------------------------- document
_ADOPTION = re.compile(
    r"\b(?:identical\s+(?:with|to)|modified\s+(?:adoption\s+of|with)|adoption\s+of|technically\s+equivalent\s+to|"
    r"(?:is|are)\s+(?:an\s+)?(?:identical\s+)?(?:adoption|reproduction)\s+of)\s+(?:the\s+)?"
    r"(?P<id>(?:IS/ISO|IS/IEC|ISO/IEC|ISO|IEC|EN)\s*\d[\w\s.\-/()]{0,26})", re.I)


def detect_master_id(blocks):
    """The standard's own number: the 'IS nnn : year' that heads the document (OCR 'TS 456' is read as 'IS 456')."""
    # 1. the foreword says what the document is: "identical with IEC 60601-2-18 : 2009", "modified adoption of IEC 60601-1 : 2020"
    for b in blocks[:12]:
        if b["kind"] != "text":
            continue
        m = _ADOPTION.search(b["text"])
        if m:
            sm = STD_RE.match(m.group("id")) or STD_RE.search(m.group("id"))
            if sm:
                return sm.group(0).strip()
    for b in blocks[:3]:                                     # the title printed at the top of every scanned page
        rid = b.get("running_id")
        if rid:
            rid = re.sub(r"\bTS(?=\s*\d)", "IS", rid)
            sm = STD_RE.search(rid)
            if sm and re.search(r"(?:19|20)\d{2}", sm.group(0)):
                return sm.group(0).strip()
    found = []
    for i, b in enumerate(blocks[:40]):
        if b["kind"] != "text":
            continue
        txt = re.sub(r"\bTS(?=\s*\d)", "IS", b["text"])
        for m in STD_RE.finditer(txt):
            ident = m.group(0).strip()
            score = 0
            if re.match(r"(?:IS|ISO|IEC)\b", ident):
                score += 2
            if re.search(r"(?:19|20)\d{2}", ident):
                score += 2
            if len(txt) < 160:
                score += 1
            found.append((-score, i, ident))
    if not found:
        return ""
    found.sort()
    return found[0][2]


_SECTION_HEAD = re.compile(r"\s*\bSECTION\s+\d{1,2}\s+[A-Z][A-Z ,&/\-]{3,70}(?:\s*\[[^\]]{0,120}\])?(?=\s|$)")


def drop_section_headings(blocks):
    """Older standards divide the text into 'SECTION 2 MATERIALS ... SECTION 3 DIMENSIONS AND CONSTRUCTION'.  They are not clauses;
    left in, they end up glued to the end of the clause before them."""
    out = []
    for b in blocks:
        if b.get("kind") == "text" and "SECTION" in b.get("text", ""):
            t = _SECTION_HEAD.sub(" ", b["text"]).strip()
            if t != b["text"].strip():
                if not t:
                    continue
                b = {**b, "text": t}
        out.append(b)
    return out


_NUM_HEAD = re.compile(r"^(\d{1,2})(?:\.(\d{1,2}))?\s+(?=[A-Za-z])")
_CONFUSED = {"4": "61", "6": "45", "5": "6", "1": "74", "7": "1", "3": "8", "8": "3", "0": "68", "2": "7"}


def _confusable(a, b):
    """True when OCR could have read the digit b where the page has a (or the reverse)."""
    return b in _CONFUSED.get(a, "") or a in _CONFUSED.get(b, "")


def repair_clause_numbers(blocks):
    """Scans: OCR reads 4 as 6 ('6.3 Constant-mass ...' between 4.2 and 4.4) or 1 as 4 ('6.4' where the only sub-clause of 6 is 6.1).
    A number that does not follow the previous one, but would if one digit were the look-alike, is corrected and reported."""
    out, notes, last = [], [], None            # last = (major, minor or 0)
    for b in blocks:
        t = b.get("text", "") if b.get("kind") == "text" else ""
        m = _NUM_HEAD.match(t)
        if m:
            maj, mi = int(m.group(1)), int(m.group(2)) if m.group(2) else 0
            fixed = None
            if last and (maj, mi) != (last[0], last[1] + 1) and not (mi == 0 and maj == last[0] + 1) and not (mi == 1 and maj == last[0] + 1 and last[1] >= 0):
                if mi and last[1] >= 1 and maj != last[0] and mi == last[1] + 1 and _confusable(str(last[0]), str(maj)) and len(str(maj)) == 1 and len(str(last[0])) == 1:
                    fixed = (last[0], mi)                                  # 6.3 -> 4.3
                elif mi and maj == last[0] and last[1] + 1 < 10 and len(str(mi)) == 1 and _confusable(str(last[1] + 1), str(mi)) and mi != last[1] + 1:
                    fixed = (maj, last[1] + 1)                             # 6.4 -> 6.1
            if fixed:
                new = f"{fixed[0]}.{fixed[1]} " if fixed[1] else f"{fixed[0]} "
                notes.append(f"Clause number {m.group(0).strip()} was read as {new.strip()} (the page number sequence and OCR look-alike digits): check it against the printed page.")
                b = {**b, "text": new + t[m.end():]}
                maj, mi = fixed
            last = (maj, mi)
        out.append(b)
    return out, notes


def build_stage1(blocks, meta, include_front_matter=False):
    blocks = drop_section_headings(blocks)
    blocks, repairs = repair_clause_numbers(blocks)
    items, tables, figures, warns = parse_structure(blocks, include_front_matter=include_front_matter)
    uid = model.UidGen()
    rows, w2 = build_rows(items, tables, figures, uid)
    doc = model.new_doc(meta)
    doc["rows"] = rows
    doc["tables"] = {k: {**v} for k, v in tables.items()}
    doc["figures"] = {k: {**v} for k, v in figures.items()}
    doc["warnings"] = warns + w2 + repairs
    doc["meta"]["uid_counter"] = uid.n
    doc["meta"]["stage"] = 1
    model.finalize(doc)
    return doc
