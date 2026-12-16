"""Detection of references to other standards and to tables/figures inside a document.

External reference examples handled:
    "shall conform to IS 123"                       -> whole document
    "Clause 8.2 and Table 1 of IS 456 : 2000"       -> two locators in IS 456
    "IS 3025 (Part 11) : 1983, clause 5"            -> trailing locator
    "ASTM A370", "ISO 6892-1", "IEC 60947-1"        -> other bodies
"""
import re

_STRONG = r"(?:IS/ISO|IS/IEC|ISO/IEC|IS|ISO|IEC|ASTM|BS\s?EN|BS|DIN|JIS|IEEE|ANSI|AASHTO|IRC|NFPA)"
_WEAK = r"(?:EN|AS|UL|API|CSA|SAE|NEMA)"
_NUM_STRONG = r"(?:[A-Z]\s?)?\d{1,6}[A-Z]?(?:\.\d+)?(?:-(?!(?:19|20)\d{2}\b)\d+)*"
_NUM_WEAK = r"\d{3,6}[A-Z]?(?:-(?!(?:19|20)\d{2}\b)\d+)*"
_PARTS = r"(?P<parts>(?:\s*\(\s*(?:Part|Pt|Sec(?:tion)?|Sub-?sec)\.?\s*[\w./-]+\s*\))*)"
_YEAR = r"(?:\s*[:\-–]\s*(?P<year>(?:19|20)\d{2}))?"

STD_RE = re.compile(
    r"\b(?:(?P<pre_s>" + _STRONG + r")\s*(?P<num_s>" + _NUM_STRONG + r")|(?P<pre_w>" + _WEAK + r")\s*(?P<num_w>" + _NUM_WEAK + r"))"
    + _PARTS + _YEAR
)

_LOC_ID = r"(?:[A-Z][.\-])?\d+(?:\.\d+)*[A-Za-z]?|[A-Z]\b"
_KINDS = r"sub-?clauses?|clauses?|cl\.?|sections?|tables?|figures?|figs?\.?|annex(?:ure)?|appendix"
# "Note 2 to clause 5.3", "Note under Table 4", "Note 1 of 5.3.2" - a note named together with the place it belongs to
_NOTE_FWD = (r"\b(?:the\s+)?notes?(?:\s+(?P<fn>\d+))?\s+(?:to|under|below|of|in|for|given\s+(?:under|below))\s+(?:the\s+)?"
             r"(?:(?P<fk>" + _KINDS + r")\s+(?P<fid>" + _LOC_ID + r")|(?P<fid2>\d+(?:\.\d+)+))")
# "clause 5.3, Note 2", "Table 4 Note"
_NOTE_REV = r"\b(?P<rk>" + _KINDS + r")\s+(?P<rid>" + _LOC_ID + r")\s*,?\s*(?:and\s+)?notes?\b(?:\s*(?P<rn>\d+)\b)?"
_ORIG = (r"\b(?P<kind>sub-?clauses?|clauses?|cl\.?|sections?|tables?|figures?|figs?\.?|annex(?:ure)?|appendix|notes?)\s+"
         r"(?P<first>" + _LOC_ID + r")"
         r"(?P<more>(?:\s*(?:,|and|&|or|to)\s*(?:" + _LOC_ID + r"))*)")
LOC_ITEM = re.compile(_NOTE_FWD + "|" + _NOTE_REV + "|" + _ORIG, re.I)
_OF_BEFORE = re.compile(
    r"\b(?:of|in|from|given\s+in|specified\s+in)\s+(?:the\s+)?(?:latest\s+)?(?:edition\s+of\s+)?$", re.I
)
_GAP_OK = re.compile(r"[\s,;]*(?:(?:and|&|or)\s*)?[\s,]*")


def _kind(word: str) -> str:
    w = word.lower().rstrip(".")
    if w.startswith("table"):
        return "table"
    if w.startswith("fig"):
        return "figure"
    if w.startswith("annex") or w.startswith("appendix"):
        return "annex"
    if w.startswith("note"):
        return "note"
    return "clause"


def _note_loc(note_id, scope_kind, scope_id):
    return {"kind": "note", "id": note_id, "to": None, "scope": {"kind": _kind(scope_kind or "clause"), "id": scope_id.replace("-", ".")}}


def describe_locator(l):
    """Human wording of a locator: 'Clause 8.2', 'Tables 1 to 3', 'Note 2 to Clause 5.3'."""
    if l["kind"] == "note":
        sc = l.get("scope")
        return "Note" + (f" {l['id']}" if l.get("id") else "") + (f" to {sc['kind'].title()} {sc['id']}" if sc else "")
    return f"{l['kind'].title()} {l['id']}" + (f" to {l['to']}" if l.get("to") else "")


def _expand(item: re.Match):
    if item.group("fid") or item.group("fid2"):
        return [_note_loc(item.group("fn"), item.group("fk"), item.group("fid") or item.group("fid2"))]
    if item.group("rid"):
        return [_note_loc(item.group("rn"), item.group("rk"), item.group("rid"))]
    kind = _kind(item.group("kind"))
    out = []
    first = item.group("first")
    more = item.group("more") or ""
    ids = re.findall(r"(,|and|&|or|to)\s*(" + _LOC_ID + ")", more, re.I)
    out.append({"kind": kind, "id": first.replace("-", "."), "to": None})
    last = out[0]
    for sep, ident in ids:
        ident = ident.replace("-", ".")
        if sep.lower() == "to":
            last["to"] = ident
        else:
            last = {"kind": kind, "id": ident, "to": None}
            out.append(last)
    return out


def std_key(m: re.Match):
    pre = m.group("pre_s") or m.group("pre_w")
    num = (m.group("num_s") or m.group("num_w")).replace(" ", "")
    parts = re.sub(r"\s+", " ", (m.group("parts") or "")).strip()
    parts = re.sub(r"\(\s*(Part|Pt|Sec\w*|Sub-?sec)\.?\s*([\w./-]+)\s*\)", lambda x: f"(Part {x.group(2)})" if x.group(1).lower().startswith(("part", "pt")) else f"(Sec {x.group(2)})", parts, flags=re.I)
    pre = re.sub(r"\s+", "", pre.upper())
    return f"{pre} {num}{(' ' + parts) if parts else ''}".strip()


def _locators_before(text: str, std_start: int):
    m = _OF_BEFORE.search(text[:std_start])
    if not m:
        return [], None
    end = m.start()
    seg_start = max(0, end - 220)
    seg = text[seg_start:end]
    items = list(LOC_ITEM.finditer(seg))
    chain, cursor = [], len(seg)
    for it in reversed(items):
        if _GAP_OK.fullmatch(seg[it.end():cursor]):
            chain.append(it)
            cursor = it.start()
        else:
            break
    if not chain:
        return [], None
    chain.reverse()
    locs = []
    for it in chain:
        locs.extend(_expand(it))
    return locs, seg_start + chain[0].start()


def _locators_after(text: str, std_end: int):
    m = re.match(r"\s*[,(\[]\s*(?:see\s+)?", text[std_end:], re.I)
    if not m:
        return [], None
    start = std_end + m.end()
    chain, cursor = [], start
    while True:
        it = LOC_ITEM.match(text, cursor)
        if not it:
            break
        chain.append(it)
        cursor = it.end()
        g = re.match(r"\s*(?:,|and|&)\s*(?=" + LOC_ITEM.pattern + ")", text[cursor:], re.I)
        if not g:
            break
        cursor += g.end()
    if not chain:
        return [], None
    locs = []
    for it in chain:
        locs.extend(_expand(it))
    return locs, cursor


# ---------------------------------------------------------------------------- "the general standard"
# ISO/IEC adopted series name their parent document once ("For brevity, IEC 60601-1 is referred to in this particular standard as
# the general standard") and then cite it by that name only ("see Table D.1, symbol 28 of the general standard").
_GEN_WORD = r"(?:general|main|parent|base|basic)\s+standard"
GEN_STD = re.compile(r"\b(?:of|in|from|under|to)\s+(?:the\s+)?" + _GEN_WORD, re.I)
_GEN_DEFS = [
    re.compile(r"(?P<id>" + _STRONG + r"\s*" + _NUM_STRONG + r"[^.;]{0,25}?)\s+is\s+referred\s+to\s+(?:in\s+this\s+[\w ]{0,25}?)?as\s+(?:the\s+)?[\"\u201c\u2018']?" + _GEN_WORD, re.I),
    re.compile(r"\bthe\s+" + _GEN_WORD + r"\s+is\s+(?P<id>" + _STRONG + r"\s*" + _NUM_STRONG + r")", re.I),
    re.compile(r"(?P<id>" + _STRONG + r"\s*" + _NUM_STRONG + r"[^.;]{0,60}?)\(?\s*(?:hereinafter|hereafter)\s+(?:referred\s+to\s+as\s+)?(?:the\s+)?[\"\u201c\u2018']?" + _GEN_WORD, re.I),
]


def find_general_standard(texts):
    """Standard key named as 'the general standard' by one of the given texts, or ''."""
    for t in texts:
        if not t or not re.search(_GEN_WORD, t, re.I):
            continue
        for rx in _GEN_DEFS:
            m = rx.search(t)
            if m:
                sm = STD_RE.search(m.group("id"))
                if sm:
                    return std_key(sm)
    return ""


def _general_mentions(text, general):
    """Mentions of the general standard by name, each with the table/figure/clause locators named just before it in the same sentence."""
    out = []
    for m in GEN_STD.finditer(text or ""):
        sent_start = max(text.rfind(". ", 0, m.start()), text.rfind("; ", 0, m.start()), m.start() - 220, 0)
        seg = text[sent_start:m.start()]
        locs = []
        for it in LOC_ITEM.finditer(seg):
            locs.extend(_expand(it))
        out.append({"std": general, "display": "the general standard", "year": None, "locators": locs, "span": (sent_start, m.end()), "general": True})
    return out


def find_external_refs(text: str, general: str = ""):
    """Return a list of mentions: {std, display, year, locators, span}."""
    out = []
    for m in STD_RE.finditer(text or ""):
        key = std_key(m)
        locs, loc_start = _locators_before(text, m.start())
        span_start, span_end = (loc_start if loc_start is not None else m.start()), m.end()
        if not locs:
            locs, after_end = _locators_after(text, m.end())
            if locs:
                span_end = after_end
        out.append(
            {
                "std": key,
                "display": m.group(0).strip(),
                "year": m.group("year"),
                "locators": locs,
                "span": (span_start, span_end),
            }
        )
    if general:
        out.extend(_general_mentions(text, general))
    return out


_ID = r"(?:[A-Z]{1,2}[.\-])?\d+(?:\.\d+)*[A-Za-z]?"
_INT = re.compile(
    r"\b(?P<kind>Tables?|Figs?\.?|Figures?)\s*(?P<ids>" + _ID + r"(?:\s*(?:,|and|&|to)\s*" + _ID + r")*)",
    re.I,
)


_BODY = r"(?:IS|ISO|IEC|ANSI|AAMI|EN|ASTM|BS|DIN|IEEE|JIS)"
_OTHER_STD_RIGHT = re.compile(r"\s+(?:of|in|from)\s+(?:the\s+)?" + _BODY + r"\b", re.I)
_OTHER_STD_LEFT = re.compile(
    r"\b" + _BODY + r"[\w\s/.\-()]{0,45}?(?:[:\-]\s*(?:19|20)\d\d)?(?:/AMD\d+:\d{4})?\s*(?:\[\d+\])?\s*,\s*"
    r"(?:(?:sub)?clauses?\s+[\w.]+\s*,\s*)?(?:(?:Tables?|Figures?)\s+[\w.]+\s*(?:,|and|to)\s*)*$", re.I)


_OLD_ED = re.compile(r"\b(?:first|second|third|fourth|previous|earlier|prior|preceding|old|superseded)\s+(?:edition|version|revision)\b[^.;]*$", re.I)


def find_internal_refs(text: str, external=None):
    """Labels of tables/figures referred to inside the same document, in order of mention.
    References qualified by 'of <standard>' are excluded."""
    external = external if external is not None else find_external_refs(text)
    spans = [e["span"] for e in external]
    labels = []
    for m in _INT.finditer(text or ""):
        if any(s <= m.start() < e or s < m.end() <= e for s, e in spans):
            continue
        if re.match(r"\s+of\s+(?:the\s+)?(?:general|parent|collateral|base|basic|referred)\s+(?:standard|document)", text[m.end():m.end() + 50], re.I):
            continue
        if _OTHER_STD_RIGHT.match(text[m.end():m.end() + 40]) or _OTHER_STD_LEFT.search(text[max(0, m.start() - 110):m.start()]):
            continue                             # "Table 2N" of "IEC 60950-1:2005, Table 2N": it belongs to that other standard
        if _OLD_ED.search(text[max(0, m.start() - 120):m.start()]):
            continue                             # "In the second edition of this standard, the captions to Figures 43 to 45 ..."
        rest = text[m.end():m.end() + 110]
        rest = rest[:(re.search(r"[.;:]\s", rest) or re.search(r"$", rest)).start()]
        if GEN_STD.search(rest):
            continue                             # "(see Table D.1, symbol 28 of the general standard)": the table is in the other document
        kind = "Table" if m.group("kind").lower().startswith("table") else "Figure"
        ids_txt = m.group("ids")
        ids = re.split(r"\s*(?:,|and|&)\s*", ids_txt, flags=re.I)
        if len(ids) > 1 and re.fullmatch(r"\d+", ids[0].strip()):
            # "as per Table 3, 9.2 and 9.4": a plain table number followed by decimal numbers names clauses 9.2 and 9.4, not tables
            cut = next((i for i, x in enumerate(ids) if i and re.fullmatch(r"\d+\.\d+(?:\.\d+)*", x.strip())), None)
            if cut is not None:
                ids = ids[:cut] + [x for x in ids[cut:] if re.match(r"[A-Za-z]", x.strip())]
        for part in ids:
            if re.search(r"\bto\b", part, re.I):
                a, b = [x.strip() for x in re.split(r"\s*to\s*", part, flags=re.I)]
                if a.isdigit() and b.isdigit() and int(b) - int(a) < 30:
                    for n in range(int(a), int(b) + 1):
                        labels.append(f"{kind} {n}")
                    continue
                labels.extend([f"{kind} {a}", f"{kind} {b}"])
            else:
                labels.append(f"{kind} {part.strip().replace('-', '.').upper()}")
    seen, uniq = set(), []
    for l in labels:
        if l not in seen:
            seen.add(l)
            uniq.append(l)
    return uniq


def row_scan_text(row) -> str:
    """Current (visible) text of a row that can contain references."""
    if row["type"] in ("heading", "sentence"):
        return "".join(s["text"] for s in row["segments"] if s["deleted_by"] is None)
    cur = [v for v in row.get("versions", []) if v["deleted_by"] is None]
    if not cur:
        return ""
    c = cur[-1]["content"]
    if row["type"] == "table":
        return " ".join(" ".join(r) for r in c.get("rows", [])) + " " + c.get("caption", "")
    return c.get("caption", "")


_REF_HEADING = re.compile(r"^(?:normative\s+|referred\s+|referenced\s+)?(?:references?|referred\s+standards?|list\s+of\s+(?:referred|referenced)\s+standards?)\b", re.I)


def scan_document(doc: dict, master_id: str = "", row_filter=None):
    """Scan all visible rows; attach `refs` to rows and return the referred-documents registry.

    Mentions inside a 'References' clause are a bibliography, not a requirement to adopt the whole
    document: they register the standard (`listed_in_references`) but do not make it `whole_document`.

    `row_filter(row)` limits the scan to some rows (stages 5+ only look at the content added by the previous stage);
    a row never requests the document it belongs to (`row["origin_std"]`)."""
    master_key = ""
    if master_id:
        mm = STD_RE.search(master_id)
        if mm:
            master_key = std_key(mm)
    registry = {}
    seen_tables = set()
    ref_roots = []
    generals = {}                                    # origin standard -> the standard that document calls "the general standard"
    for row in doc["rows"]:
        g = find_general_standard([row_scan_text(row)]) if row["type"] == "sentence" else ""
        if g:
            generals.setdefault(row.get("origin_std") or "", g)
    for row in doc["rows"]:
        if row_filter is not None and not row_filter(row):
            continue
        row["refs"] = []
        if row.get("banner"):                      # "Referred document ..." separator rows are not content
            continue
        if row["type"] == "heading" and _REF_HEADING.match(model_visible(row)):
            ref_roots.append(row["key"])
        in_list = any(row["key"] and (row["key"] == k or row["key"].startswith(k + ".")) for k in ref_roots)
        if row["type"] in ("table", "figure"):
            if row["label"] in seen_tables:
                continue
            seen_tables.add(row["label"])
            in_list = False
        text = row_scan_text(row)
        if not text.strip():
            continue
        for ref in find_external_refs(text, generals.get(row.get("origin_std") or "", "")):
            if (master_key and ref["std"] == master_key) or ref["std"] == row.get("origin_std"):
                continue
            entry = registry.setdefault(
                ref["std"],
                {"std": ref["std"], "years": [], "displays": [], "whole_document": False, "listed_in_references": False,
                 "locators": [], "cited_in": [], "status": "pending"},
            )
            if ref["year"] and ref["year"] not in entry["years"]:
                entry["years"].append(ref["year"])
            if ref["display"] not in entry["displays"]:
                entry["displays"].append(ref["display"])
            if in_list:
                entry["listed_in_references"] = True
            elif not ref["locators"]:
                entry["whole_document"] = True
            for loc in ref["locators"]:
                if loc not in entry["locators"]:
                    entry["locators"].append(loc)
            shown, mention = citing_text(row, text, ref.get("span"))
            cite = {"uid": row["uid"], "clause_no": row["clause_no"], "stage": row.get("origin_stage", 1), "in_reference_list": in_list,
                    "text": shown, "mention": mention}
            if not any(c["uid"] == cite["uid"] for c in entry["cited_in"]):          # one entry per citing row
                entry["cited_in"].append(cite)
            row["refs"].append({"std": ref["std"], "year": ref["year"], "locators": ref["locators"], "in_list": bool(in_list)})
    for entry in registry.values():
        entry["listed_only"] = not entry["whole_document"] and not entry["locators"]
    return registry


def citing_text(row, text, span=None, limit=600):
    """The sentence (or table cell / caption) that contains the reference, ready to show beside the clause number.
    Returns (shown text, the mention inside it).  List items are shown with their lead-in sentence; long text is cut around the mention."""
    mention = text[span[0]:span[1]] if span else ""
    t = re.sub(r"\s+", " ", text).strip()
    if row["type"] == "sentence" and row.get("lead_in") and row.get("kind") == "list":
        t = f"{row['lead_in'].strip()} {t}"
    if row["type"] in ("table", "figure"):
        label = row.get("label", "")
        if mention and mention in t:                                     # the row / cell of the table that holds it
            cur = [v for v in row.get("versions", []) if v["deleted_by"] is None]
            for r in (cur[-1]["content"].get("rows", []) if cur and row["type"] == "table" else []):
                joined = " | ".join(c for c in r if c)
                if mention in joined:
                    t = joined
                    break
        t = f"{label}: {t}" if label and not t.startswith(label) else t
    if len(t) > limit:
        i = t.find(mention) if mention else -1
        if i < 0:
            t = t[:limit].rstrip() + " …"
        else:
            a, b = max(0, i - limit // 2), min(len(t), i + len(mention) + limit // 2)
            t = ("… " if a else "") + t[a:b].strip() + (" …" if b < len(t) else "")
    return t, (mention if mention in t else "")


def hydrate_cites(registry, doc):
    """Older projects stored only the clause number of each citation: add the citing sentence from the document."""
    by_uid = {r["uid"]: r for r in doc.get("rows", [])}
    for e in registry.values():
        for c in e.get("cited_in", []):
            if "text" in c:
                continue
            row = by_uid.get(c["uid"])
            if row is None:
                continue
            txt = row_scan_text(row)
            span = None
            for ref in find_external_refs(txt, ""):
                if ref["std"] == e["std"]:
                    span = ref["span"]
                    break
            c["text"], c["mention"] = citing_text(row, txt, span)


def model_visible(row):
    return "".join(s["text"] for s in row["segments"] if s["deleted_by"] is None).strip() if "segments" in row else ""
