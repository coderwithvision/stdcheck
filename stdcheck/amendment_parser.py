"""Stage 2 (part 1): read an amendment document and turn it into structured instructions.

Typical Indian-Standard amendment wording that the rule parser understands:

    (Page 3, clause 4.2, line 5) - Substitute '75' for '70'.
    (Page 4, clause 5.1) - Substitute the following for the existing clause: '5.1 ...'
    (Page 5, clause 6.1) - Insert the following new clause after 6.1: '6.2 ...'
    (Page 7, clause 7.3) - Delete.
    (Page 7, Table 2) - Substitute the following for the existing table: <table>
    (Page 9, clause 8) - Insert 'and' after 'strength'.
    Delete the words 'at 27 degree Celsius'.
    Renumber existing clause 4.5 as 4.6.

Instruction dict (JSON-serialisable):
    {"idx", "header", "raw", "action", "target": {...}, "params": {...}, "content": [blocks], "parser", "note"}
Actions: replace_node, delete_node, insert_node, replace_text, insert_text, delete_text,
         delete_sentence, renumber, unparsed
"""
import re

from .patterns import clause_key
from .references import STD_RE
from .text_utils import strip_outer_quotes

import datetime
_THIS_YEAR = datetime.date.today().year
MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"])}
_MONTH_RE = re.compile(r"\b(" + "|".join(MONTHS) + r"|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\.?,?\s*(\d{4})\b", re.I)
_SHORT = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12}

_VERBS = "Substitute|Insert|Add|Delete|Omit|Remove|Renumber|Replace|Modify|Amend|Revise|For|In|Number"
ITEM_VERB = re.compile(r"^\(?[a-dA-D8]\)\s+(?=(?:Substitute|Insert|Add|Delete|Omit|Remove|Renumber|Replace|Modify|Revise)\b)")
VERB_START = re.compile(r"^(Substitute|Insert|Add|Delete|Omit|Remove|Renumber|Replace|Modify|Amend|Revise|For)\b")
HDR_START = re.compile(r"^[(\[{]\s*(?:Pages?|Pg\.?|P\.)\s*\d+", re.I)


# running head of every sheet: "Amend No. 3 to IS 456 : 2000" (OCR: "Amend Ne. 2 te 1S 486 : 2000")
_FOOTER = re.compile(r"\s*\(\s*[A-Z]{2,5}\s*\d{1,3}\s*\)\s*Publication\s+Unit\b.*$|\s*\bAmend(?:ment)?\.?\s*N[eo0]\.?\s*\d{1,2}\s*(?:to|te|TO)\s*(?:IS|1S|lS|I5)\s*[\dO]{3,5}\s*:\s*[\d]{4}\s*$", re.I)


def _ocr_clean(t):
    """Scanned amendment sheets: OCR turns brackets, quotes and dashes into look-alikes.  Repair them on instruction lines only."""
    t = t.strip()
    t = re.sub(r"^[{|]\s*(?=(?:Pages?|Pg\.?)\s*\d)", "(", t, flags=re.I)                    # {Page 4, ...)  |Page 4
    t = re.sub(r"^(\(\s*(?:Pages?|Pg\.?)\s*\d[^()]{0,120}?)\s*[\]}|](?=\s*[\u2012\u2013\u2014\u2015\u2212\-~_=:])", r"\1)", t, flags=re.I)   # (Page 4, clause 2]  -
    t = re.sub(r"^(\(\s*(?:Pages?|Pg\.?)\s*\d[^()]{0,120}?\))\s*(?:--+|~+|_+|=+|[\u2014\u2015]{2,})\s*", "\\1 \u2014 ", t, flags=re.I)
    t = re.sub(r"(?:(?<![\w,])(?:,,|``|\u2018\u2018|\u201a\u201a)(?=\w))", "\u2018", t)                    # ,,28 days  ``x -> opening quote (not a subscript "t,,")
    t = re.sub(r"(?:'\s?'|\u2019\u2019)", "\u2019", t)                                             # ''  -> closing quote
    t = re.sub(r"\b(Add|Insert|Substitute|Delete|Omit|Replace)[-~_](?:t?he)\b", r"\1 the", t)             # Add-he following -> Add the following
    t = re.sub(r"(?<=[\u2019'\u201d\"])\s+(?:[JjI]or|fer|tor|f0r|fcr|fo r)\s+(?=[\u2018'\u201c\"])", " for ", t)   # 'x' Jor 'y'
    t = _FOOTER.sub("", t).strip()
    return t

_Q = "‘’'“”\""
_OPEN, _CLOSE = "[‘'“\"]", "[’'”\"]"
_WORDS = r"(?:the\s+(?:word|words|figure|figures|term|expression|value|values|symbol|symbols|number|numerals?|phrase|sentence|unit|units|text|letters?)\s+)?"


def _q(name):
    return _WORDS + _OPEN + r"(?P<" + name + r">.+?)" + _CLOSE


NODE_RE = re.compile(
    r"(?:(?P<k1>sub-?clauses?|clauses?|paras?|paragraphs?)\s+(?P<key>[A-Z][-.]\d+(?:\.\d+)*|\d+(?:\.\d+)*)"
    r"|(?P<k2>tables?)\s+(?P<tl>(?:[A-Z]\.)?\d+[A-Za-z]?)"
    r"|(?P<k3>figs?\.?|figures?)\s+(?P<fl>(?:[A-Z]\.)?\d+[A-Za-z]?)"
    r"|(?P<k4>annex(?:ure)?)\s+(?P<al>[A-Z])\b"
    r"|(?P<k5>notes?))",
    re.I,
)
BARE_NUM = re.compile(r"(?<![\w.])([A-Z][-.]\d+(?:\.\d+)*|\d+(?:\.\d+)*)(?![\w])")


# ----------------------------------------------------------------------------- metadata
def detect_meta(blocks):
    head = " \n".join(b["text"] for b in blocks[:40] if b["kind"] == "text")
    num = None
    m = re.search(r"(?:Amendment|Amd\.?|Corrigendum)\s*(?:No\.?)?\s*(\d+)", head, re.I)
    if m:
        num = int(m.group(1))
    year = month = None
    dm = next((x for x in _MONTH_RE.finditer(head) if 1950 <= int(x.group(2)) <= 2100 and int(x.group(2)) <= _THIS_YEAR + 1), None)
    if dm:
        mon = dm.group(1).lower()
        month = MONTHS.get(mon) or _SHORT.get(mon[:4]) or _SHORT.get(mon[:3])
        year = int(dm.group(2))
    elif _MONTH_RE.search(head):
        dm = None                                    # a date was printed but the year was misread by OCR (2065): leave it empty
        mon = _MONTH_RE.search(head).group(1).lower()
        month = MONTHS.get(mon) or _SHORT.get(mon[:4]) or _SHORT.get(mon[:3])
    else:
        dm = re.search(r"\b(19|20)(\d{2})[-/](\d{1,2})\b", head)
        if dm:
            year, month = int(dm.group(1) + dm.group(2)), int(dm.group(3))
        else:
            dm = re.search(r"\b(\d{1,2})[-/](20\d{2}|19\d{2})\b", head)
            if dm:
                month, year = int(dm.group(1)), int(dm.group(2))
    base = ""
    sm = STD_RE.search(head)
    if sm:
        base = sm.group(0).strip()
    # the running head of every sheet repeats "Amend No. 3 to IS 456 : 2000": the commonest reading beats one OCR slip in the title
    from collections import Counter
    seen = Counter()
    for b in blocks:
        if b["kind"] == "text":
            for fm in re.finditer(r"Amend(?:ment)?\.?\s*N[eo0]\.?\s*\d+\s*(?:to|te)\s*(" + STD_RE.pattern + ")", b["text"], re.I):
                seen[re.sub(r"\s+", " ", fm.group(1)).strip()] += 1
    if seen and (not base or seen.most_common(1)[0][1] >= 2):
        base = seen.most_common(1)[0][0]
    return {"number": num, "year": year, "month": month, "base_doc": base, "date_unreadable": bool(month and not year)}


# ----------------------------------------------------------------------------- units
def _split_header(line):
    """'(Page 3, Sl No. (ii), col 4) - Substitute ...' -> ('Page 3, Sl No. (ii), col 4', 'Substitute ...').
    Brackets are paired by kind, so '[Page 2, Table 1, Sl No. x)] - Insert ...' (a stray ')' inside '[...]') still closes at the ']'."""
    closer = {"(": ")", "[": "]", "{": "}"}
    stack = []
    for i, ch in enumerate(line):
        if ch in closer:
            stack.append(closer[ch])
        elif ch in ")]}" and stack and ch == stack[-1]:
            stack.pop()
            if not stack:
                dm = re.match(r"\s?\)", line[i + 1:]) if ch == ")" else None
                if dm and re.search(r"[A-Za-z\d]\s*$", line[1:i]):             # '(Page 2, Table 1, Sl No. x)) Insert': the ')' of 'x)' and the closing one
                    i += dm.end()
                return line[1:i].strip(), re.sub(r"^[\s\u2012\u2013\u2014\u2015\u2212:\-~_=]+", "", line[i + 1:]).strip()
    # unbalanced: OCR lost or changed the closing bracket ("(Page 49, clause 26.5.3.2 (c) (2), last line | - Substitute ...")
    m = re.search(r"\s*[|\]}]?\s*[\u2012\u2013\u2014\u2015\u2212\-~]+\s*(?=(?:" + _VERBS + r")\b)", line)
    if m:
        return line[:m.start()].strip("()[]{} |"), line[m.end():].strip()
    m = re.search(r"[\s,](?=(?:Substitute|Insert|Add|Delete|Omit|Remove|Renumber|Replace|Number)\b)", line[1:])
    if m:
        return line[1:1 + m.start()].strip("()[]{} |,"), line[1 + m.end():].strip()
    return line.strip("()[] "), ""


def _open_quotes(text):
    return len(re.findall("[‘“]", text)) - len(re.findall("[’”]", text)) > 0


_EMBEDDED_HDR = re.compile(r"(?<=[.\u2019'\s])(?=[\[({]\s*Pages?\s+\d+[^\[\](){}]{0,100}(?:\([^()]{0,12}\)[^\[\](){}]{0,30})*[\])}|]\s*[\u2012\u2013\u2014\u2015\u2212\-])", re.I)


def _split_embedded_headers(blocks):
    """OCR sometimes runs two instruction lines into one block: '... ' . [ Page 96, G-1.1(d), last line ] - Substitute ...'"""
    out = []
    for b in blocks:
        if b["kind"] == "text":
            t = b["text"]
            cuts = [m.start() for m in _EMBEDDED_HDR.finditer(t) if m.start() > 8]
            if cuts:
                parts = [t[i:j].strip() for i, j in zip([0] + cuts, cuts + [len(t)])]
                out.extend({**b, "text": x} for x in parts if x)
                continue
        out.append(b)
    return out


def split_units(blocks):
    """Group blocks into instruction units: [{"header", "first", "blocks": [...]}]."""
    units, cur = [], None
    blocks = _split_embedded_headers(blocks)
    for b in blocks:
        if b["kind"] != "text":
            if cur is not None:
                cur["blocks"].append(b)
            continue
        t = b["text"].strip()
        if not t:
            continue
        if re.fullmatch(r"\(\s*[A-Z]{2,5}\s*\d{1,3}\s*\)|(?:Publication|Reprography)\b[^.]{0,60}\bBIS\b.{0,40}|Price\s+Group\s*\d+", t):
            continue                                          # "(MTD 07)", "Publication, BIS, New Delhi": the printer's line at the end of the sheet, not an instruction or its text
        t = re.sub(r"[;.,]?\s*\(\s*[A-Z]{2,5}\s*\d{1,3}\s*\)\s*(?:Reprography|Publication)\b[^.]{0,60}\bBIS\b.{0,40}$", "", t)    # "...; and (ET 37) Reprography Unit, BIS, New Delhi, India"
        if t != b["text"].strip():
            b = {**b, "text": t}
        t3 = re.sub(r"(?<=[\u2019\u201d'\".])\s*\(\s*[A-Z]{2,5}\s*\d{1,3}\s*\)\s*$", "", t)      # the committee code glued to the end of the last line: "... in \u03a9.\u2019 (MTD 07)"
        if t3 != t:
            t = t3
            b = {**b, "text": t}
        if HDR_START.match(t) or VERB_START.match(t) or re.match(r"^[{|]\s*(?:Pages?|Pg)", t, re.I):
            t = _ocr_clean(t)
            b = {**b, "text": t}
        else:
            t2 = _FOOTER.sub("", t).strip()                 # running head glued to the end of a block / a block that is only that
            if t2 != t:
                if not t2:
                    continue
                t = t2
                b = {**b, "text": t}
        last_text = ""
        if cur is not None:
            if cur["blocks"]:
                last = cur["blocks"][-1]
                last_text = last["text"] if last["kind"] == "text" else ""
            else:
                last_text = cur["first"]
        awaiting = cur is not None and (last_text.rstrip().endswith(":") or _open_quotes(last_text))
        if HDR_START.match(t):
            hdr, rest = _split_header(t)
            cur = {"header": hdr, "first": ITEM_VERB.sub("", rest), "blocks": []}
            units.append(cur)
        elif cur is not None and cur["header"] and ITEM_VERB.match(t) and not awaiting:
            cur = {"header": cur["header"], "first": ITEM_VERB.sub("", t), "blocks": []}      # "a) Substitute ..." / "b) Substitute ..." under one header
            units.append(cur)
        elif VERB_START.match(t) and not awaiting:
            cur = {"header": "", "first": t, "blocks": []}
            units.append(cur)
        elif cur is not None:
            if cur["first"] == "" and not cur["blocks"]:
                cur["first"] = t
            else:
                cur["blocks"].append(b)
    return units


# ----------------------------------------------------------------------------- refs
def _tail_ref(tail):
    """What follows the quoted words: 'in clause 4.2', 'under Table 3'.  Line numbers ('in lines 2, 6 and 7') and stray text are not a target."""
    tail = (tail or "").strip()
    if not tail or len(tail) > 90 or not re.match(r"^(?:in|of|at|under|from|to)\b", tail, re.I):
        return None
    if re.match(r"^(?:in|at)\s+(?:the\s+)?(?:first|second|third|last|lines?|line\s+\d)", tail, re.I) and not NODE_RE.search(tail):
        return None
    return parse_node_ref(tail, bare=False)


def parse_node_ref(s, bare=True):
    """Describe the thing a phrase points at: {"kind": clause|note|table|figure|annex, "key"|"label"} or None."""
    if not s:
        return None
    am = re.search(r"\bannex(?:ure)?\s+([A-Z]{1,2})[-.](\d+(?:\.\d+)*)", s, re.I)
    if am:
        return {"kind": "clause", "key": f"{am.group(1).upper()}.{am.group(2)}"}
    note = re.search(r"\bnotes?\b", s, re.I)
    m = NODE_RE.search(s)
    if m and (m.group("k2") or m.group("k3")):
        if m.group("k2"):
            return {"kind": "table", "label": f"Table {m.group('tl').replace('-', '.')}"}
        return {"kind": "figure", "label": f"Figure {m.group('fl').replace('-', '.')}"}
    if m and m.group("k4"):
        return {"kind": "annex", "key": m.group("al").upper()}
    key = None
    if m and m.group("k1"):
        key = clause_key(m.group("key"))
    elif bare:
        bn = BARE_NUM.search(s)
        if bn:
            key = clause_key(bn.group(1))
    if note:
        return {"kind": "note", "key": key}
    if key:
        return {"kind": "clause", "key": key}
    if m and m.group("k1"):
        return {"kind": "clause", "key": None}
    return None


_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1}


def parse_target(header):
    """Target from '(Page 3, clause 4.2, line 5)'."""
    clean = re.sub(r"\(?\s*see\s+also\s+Amendments?\s+No[s.]*\s*[\d\s,and]*\)?", " ", header, flags=re.I)      # "(see also Amendment No. 1)" is not a target
    clean = re.sub(r"\b(Pages?|Pg\.?|P\.)\s*\d+", "", clean, flags=re.I)
    clean = clean.replace("\u00a7", "5")                                    # OCR: 5 read as the section sign
    clean = re.sub(r"(?<=\d)(?:,\.|\.,|,|\.\.)(?=\d)", ".", clean)           # 5.5,.2  5,2.1.3  ->  5.5.2  5.2.1.3
    clean = re.sub(r"(?<=[A-Z])[~\u2014\u2013](?=\d)", "-", clean)            # G~1.1 -> G-1.1
    t = parse_node_ref(clean) or {"kind": None}
    if t.get("kind") == "clause" and t.get("key") and re.search(r"(?:,|\()\s*(?:the\s+)?(?:title|heading)\s*\)?\s*$", header.strip(), re.I):
        t["title"] = True                      # "(Page 2, clause 10, Title)": only the heading of the clause changes
    if t.get("kind") == "clause" and t.get("key") and re.search(r",\s*(?:the\s+)?(?:formula|equation|expression)\s*\)?\s*$", header.strip(), re.I):
        t["element"] = "formula"                # "(Page 4, clause 12.5, formula)": the formula only, not the whole clause
    ln = re.search(r"\bline\s*(\d+)", header, re.I)
    if ln:
        t["line"] = int(ln.group(1))
    om = re.search(r"\b(first|second|third|fourth|fifth|last)\s+sentence\b", header, re.I)
    if om:
        t["sentence"] = _ORD[om.group(1).lower()]
    # table cell / note hints
    if t.get("kind") == "table":
        hint = re.sub(r"^.*?table\s+\S+[,\s]*", "", header, flags=re.I).strip()
        t["cell_hint"] = hint
        nm = re.search(r"\bnote\s*(\d+)\s*(?:([a-z])\s*\))?", hint, re.I)
        if nm:
            t["note"] = nm.group(1)
            if nm.group(2):
                t["note_item"] = nm.group(2).lower()
        elif re.search(r"\bnotes\b", hint, re.I):
            t["notes_block"] = True
    elif t.get("kind") == "clause" and t.get("key"):
        im = re.search(r"\bclauses?\s+[A-Z]?[-.]?\d+(?:\.\d+)*\s*,?\s*\(([a-z]{1,3}|[ivx]+)\)|[A-Z]-\d+(?:\.\d+)*\s*,?\s*\(([a-z]{1,3})\)", clean, re.I)
        if im:
            t["item"] = (im.group(1) or im.group(2) or "").lower()
        else:
            im = re.search(r",\s*\(([a-z]{1,3})\)\s*(?:,|$)", clean)
            if im:
                t["item"] = im.group(1)
    elif t.get("kind") == "annex":
        ents = re.findall(_OPEN + r"\s*(?:IS\s*)?(\d+(?:\s*\(\s*Part[^)]*\))?)\s*(?::\s*\d{4})?\s*" + _CLOSE, header)
        if ents:
            t["entries"] = [re.sub(r"\s+", " ", e).strip() for e in ents]
    return t


def _find_colon(text):
    for m in re.finditer(r"(?<=\S):(?=\s|$)|(?<=[\u2019'\u201d\"])\s:(?=\s|$)", text):
        if re.match(r"\s*(?:19|20)\d{2}\b", text[m.end():]):
            continue
        return m.start() if text[m.start()] == ":" else m.end() - 1
    # "Insert the following at the end of the clause. '10.1.1 ...'"   or   "... at the end. 16777 : 2019 Laying ..."
    m = re.match(r"^(?:Insert|Add|Substitute|Replace)\s+(?:the\s+)?following\b(?:[^.:\u2018\u2019\u201c\u201d]|[\u2018\u201c][^\u2019\u201d]*[\u2019\u201d])*?\.(?=\s+\S)", text, re.I)
    if m:
        return m.end() - 1
    return -1


# ----------------------------------------------------------------------------- instruction
def _content_blocks(rest_after_colon, unit_blocks):
    blocks = []
    if rest_after_colon and rest_after_colon.strip():
        blocks.append({"kind": "text", "text": rest_after_colon.strip()})
    blocks.extend(unit_blocks)
    # strip enclosing quotes on first/last text blocks
    txt_idx = [i for i, b in enumerate(blocks) if b["kind"] == "text"]
    if txt_idx:
        f, l = txt_idx[0], txt_idx[-1]
        first = blocks[f]["text"]
        if first and first[0] in "‘“'\"":
            blocks[f] = {"kind": "text", "text": first[1:].lstrip()}
        last = blocks[l]["text"]
        if last and last[-1] in "’”'\"":
            blocks[l] = {"kind": "text", "text": last[:-1].rstrip()}
    return [b for b in blocks if not (b["kind"] == "text" and not b["text"].strip())]


_COMMITTEE = re.compile(r"\s*\(\s*[A-Z]{2,5}\s*\d+\s*\)\s*$")


def parse_instruction(unit, idx):
    out = _parse_instruction(unit, idx)
    return out


def raw_first(header, first):
    return (f"({header}) " if header else "") + first


def _parse_instruction(unit, idx):
    header = unit["header"]
    first = _COMMITTEE.sub("", unit["first"].strip())
    first = re.sub(r"^(Substitute|Insert|Add|Delete|Replace|Omit|Number)\s*,\s*", r"\1 ", first)      # "Substitute, 'x' for 'y'"
    lead = re.match(r"^In\s+the\s+(informal\s+table|formula|table|note)\s*,\s*(?=(?:" + _VERBS + r")\b)", first, re.I)
    if lead:                                                                         # "In the informal table, delete the words ..."
        first = first[lead.end():]
    target = parse_target(header) if header else {"kind": None}
    raw = (f"({header}) " if header else "") + first
    for b in unit["blocks"]:
        if b["kind"] == "text":
            raw += "\n" + b["text"]
        elif b["kind"] in ("table", "figure", "image"):
            raw += f"\n[{b['kind']}]"
    base = {"idx": idx, "header": header, "raw": raw[:1500], "target": target, "params": {}, "content": [], "parser": "rules", "note": ""}

    # "... and renumber the existing clause '5.7' as '5.8'":  a second instruction, applied first
    pre = []
    rn = re.search(r"\s*(?:,|;|and)\s+renumber\s+(?:the\s+)?(?:existing\s+)?(?P<what>(?:sub-?)?clause|table|figure|note)?\s*[\u2018'\u201c\"](?P<old>[A-Z]?[-.]?\d+(?:\.\d+)*)[\u2019'\u201d\"]\s+as\s+[\u2018'\u201c\"](?P<new>[A-Z]?[-.]?\d+(?:\.\d+)*)[\u2019'\u201d\"]\s*\.?", first, re.I)
    if rn and re.match(r"^(?:Add|Insert)\b", first, re.I):
        pre.append({"idx": idx, "header": header, "raw": raw_first(header, first), "target": {"kind": "clause", "key": clause_key(rn.group("old"))},
                    "params": {"new_key": clause_key(rn.group("new"))}, "content": [], "parser": "rules", "note": "", "action": "renumber"})
        first = (first[:rn.start()] + "." + first[rn.end():]).replace("..", ".")
        base["pre"] = pre
    cpos = _find_colon(first)
    head, tail = (first[:cpos], first[cpos + 1:]) if cpos >= 0 else (first, "")
    head = head.strip()
    h = head.rstrip(".")

    def done(action, **kw):
        base["action"] = action
        for k, v in kw.items():
            if k == "target":
                tgt = dict(base["target"])
                if v:
                    tgt.update({a: b for a, b in v.items() if b})
                base["target"] = tgt
            elif k == "content":
                base["content"] = v
            else:
                base["params"][k] = v
        return base

    # ---- passive: "The existing clause 4.2 shall be substituted by the following:"
    m = re.match(r"^(?:The\s+)?(?P<what>.+?)\s+shall\s+be\s+(?:substituted|replaced)\s+(?:by|with)\s+the\s+following$", h, re.I)
    if m:
        return done("replace_node", target=parse_node_ref(m.group("what")), content=_content_blocks(tail, unit["blocks"]))
    m = re.match(r"^(?:The\s+)?(?P<what>.+?)\s+shall\s+be\s+(?:deleted|omitted|removed)$", h, re.I)
    if m:
        return done("delete_node", target=parse_node_ref(m.group("what")))

    # ---- substitute the following for ...
    m = re.match(r"^(?:Substitute|Replace)\s+(?:the\s+)?following\s+(?:two\s+|three\s+)?IS\s+No\.?s?\.?(?:\s+and\s+(?:their|its)\s+titles?)?\s+in\s+place\s+of\s+(?:the\s+)?existing(?:\s+of)?\s+(?P<olds>.*?)\s*[\u2018'\u201c\"].*$", first, re.I)
    if m and target.get("kind") == "annex":
        olds = re.findall(r"(\d{2,6})\s*:\s*(?:19|20)\d{2}", m.group("olds"))
        body = re.sub(r"^[^\u2018'\u201c\"]*", "", first, count=1)
        return done("replace_entries", old_entries=olds, content=_content_blocks(body, unit["blocks"]))
    m = re.match(r"^(?:Substitute|Replace)\s+(?:the\s+)?following\s+(?:with|for|in\s+place\s+of)\s+the\s+existing\s+entr(?:y|ies)\b.*$", h, re.I)
    if m:
        return done("replace_entries", content=_content_blocks(tail, unit["blocks"]))
    m = re.match(r"^(?:Substitute|Replace)\s+(?:the\s+)?following(?:\s+(?:informal\s+)?(?:table|clause|sub-?clause|note|figure|para(?:graph)?|row|rows|formula|text|matter|annex|equation))?"
                 r"\s+(?:for|in\s+place\s+of)\s+(?:the\s+)?(?:existing\s+)?(?P<what>.*)$", h, re.I)
    if m:
        what = m.group("what")
        sm = re.search(r"\b(first|second|third|fourth|fifth|last)?\s*sentence\b", what + " " + header, re.I)
        if (target.get("sentence") or re.search(r"\bsentence\b", what, re.I)) and target.get("kind") == "clause":
            two = re.search(r"\b(first|second|third)\s*(?:,|and|to)\s*(?:(?:second|third)\s*(?:,|and|to)\s*)?(second|third|fourth)\s+sentences?", header + " " + what, re.I)
            if two:
                lo, hi = _ORD[two.group(1).lower()], _ORD[two.group(2).lower()]
                return done("replace_sentence", ordinal=lo, count=hi - lo + 1, content=_content_blocks(tail, unit["blocks"]))
            return done("replace_sentence", ordinal=target.get("sentence") or 1, content=_content_blocks(tail, unit["blocks"]))
        return done("replace_node", target=parse_node_ref(what), content=_content_blocks(tail, unit["blocks"]))
    m = re.match(r"^(?:Modify|Revise|Amend|Replace)\s+(?:the\s+)?(?:existing\s+)?(?P<what>.+?)\s+(?:to\s+read|as\s+follows|as\s+under)$", h, re.I)
    if m:
        return done("replace_node", target=parse_node_ref(m.group("what")), content=_content_blocks(tail, unit["blocks"]))

    # ---- text substitution
    pairs = list(re.finditer(r"[\u2018'\u201c\"]([^\u2018\u2019\u201c\u201d\"]+?)[\u2019'\u201d\"]\s+for\s+[\u2018'\u201c\"]([^\u2018\u2019\u201c\u201d\"]+?)[\u2019'\u201d\"]", h))
    if re.match(r"^Substitute\b", h, re.I) and len(pairs) >= 2 and not re.search(r"\bfollowing\b", h, re.I):
        # "Substitute 'a' for 'b' and 'c' for 'd'": one instruction per pair, same place
        first_i = done("replace_text", old=pairs[0].group(2), new=pairs[0].group(1), target=_tail_ref(h[pairs[-1].end():]))
        base["extra"] = []
        for pm in pairs[1:]:
            e = {**base, "params": {"old": pm.group(2), "new": pm.group(1)}, "content": [], "extra": [], "pre": []}
            e.pop("extra"), e.pop("pre")
            base["extra"].append(e)
        return first_i
    m = re.match(r"^Substitute\s+" + _q("new") + r"\s+for\s+" + _q("old") + r"(?P<tail>.*)$", h, re.I)
    if m:
        return done("replace_text", old=m.group("old"), new=m.group("new"), target=_tail_ref(m.group("tail")))
    m = re.match(r"^For\s+" + _q("old") + r"\s*,?\s*read\s+" + _q("new") + r"(?P<tail>.*)$", h, re.I)
    if m:
        return done("replace_text", old=m.group("old"), new=m.group("new"), target=_tail_ref(m.group("tail")))
    m = re.match(r"^Replace\s+" + _q("old") + r"\s+(?:by|with)\s+" + _q("new") + r"(?P<tail>.*)$", h, re.I)
    if m:
        return done("replace_text", old=m.group("old"), new=m.group("new"), target=_tail_ref(m.group("tail")))
    m = re.match(r"^Substitute\s+[‘'“\"](?P<new>[^‘’“”]+?)\s+for\s+[‘'“\"](?P<old>[^‘’“”]+?)[’'”\"](?P<tail>.*)$", h, re.I)
    if m:                                    # OCR dropped the closing quote of the first phrase:  Substitute 'I, ,/l for 'VL'.
        return done("replace_text", old=m.group("old").strip(), new=m.group("new").strip(), target=_tail_ref(m.group("tail")))
    m = re.match(r"^(?:Insert|Add)\s+" + _q("new") + r"\s+between\s+the\s+words?\s+" + _q("a") + r"\s+and\s+" + _q("b") + r"(?P<tail>.*)$", h, re.I)
    if m:
        return done("insert_text", new=m.group("new"), pos="after", anchor=m.group("a"), target=_tail_ref(m.group("tail")))
    m = re.match(r"^Number\s+(?:the\s+)?(?:existing\s+)?note\s+as\s+[‘'“\"]?NOTE\s*(?P<n1>\d+)[’'”\"]?\s+and\s+add\s+(?:the\s+)?following\s+[‘'“\"]?NOTE\s*(?P<n2>\d+)[’'”\"]?$", h, re.I)
    if m and target.get("kind") == "table":
        body = _content_blocks(tail, unit["blocks"])
        for b in body:
            if b["kind"] == "text":
                b["text"] = re.sub(r"^NOTE\s*" + m.group("n2") + r"\s*[\u2014\u2013\-:.]*\s*", m.group("n2") + " ", b["text"], flags=re.I)
                break
        return done("insert_node", target={**target, "notes_block": True}, pos="end", new_label=None, what="note",
                    number_existing_note=int(m.group("n1")), content=body)
    m = re.match(r"^Substitute\s+(?P<new>[^‘’'“”\"]+?)\s+for\s+(?P<old>[^‘’'“”\"]+?)(?:\s+(?:in|at|under)\b.*)?$", h, re.I)
    if m and not re.search(r"\bfollowing\b|\b(?:insert|rows?|entr(?:y|ies)|against|column|as follows)\b", h, re.I):
        return done("replace_text", old=m.group("old").strip(), new=m.group("new").strip())

    # ---- insert text relative to an anchor
    m = re.match(r"^(?:Insert|Add)\s+(?:the\s+)?following\s+(?P<pos>after|before)\s+(?:the\s+)?(?:words?|figures?|numerals?|phrase|expression|term|symbol)?\s*" + _q("anchor") + r"\s*$", h, re.I)
    if m:
        body = " ".join(b["text"] for b in _content_blocks(tail, unit["blocks"]) if b["kind"] == "text").strip()
        if body:
            body = re.sub(r"^[\u2018'\u201c\"\s]+|[\u2019'\u201d\"]\s*\.?\s*$", "", body)
            return done("insert_text", new=body, pos=m.group("pos").lower(), anchor=m.group("anchor"))
    m = re.match(r"^(?:Insert|Add)\s+" + _q("new") + r"\s+(?P<pos>after|before)\s+" + _q("anchor") + r"(?P<tail>.*)$", h, re.I)
    if m:
        return done("insert_text", new=m.group("new"), pos=m.group("pos").lower(), anchor=m.group("anchor"), target=_tail_ref(m.group("tail")))
    m = re.match(r"^(?:Insert|Add)\s+" + _q("new") + r"\s+at\s+(?:the\s+)?end(?:\s+of\s+(?P<where>.*))?$", h, re.I)
    if m:
        return done("insert_text", new=m.group("new"), pos="end", anchor="", target=parse_node_ref(m.group("where") or ""))

    # ---- "Insert Annex C after Annex B:" / "Insert Table 5 after Table 4:" - the new part follows in the text below
    m = re.match(r"^(?:Add|Insert|Include|Introduce)\s+(?:a\s+)?(?:new\s+)?(?P<kind>annex|clause|sub-?clause|table|figure|note)\s+(?P<label>[A-Z]?[-.]?\d*[A-Z]?(?:\.\d+)*)\s+(?P<pos>after|before)\s+(?P<anchor>.+)$", h, re.I)
    if m and (tail.strip() or unit["blocks"]):
        h = f"Insert the following {m.group('kind')} {m.group('label')} {m.group('pos')} {m.group('anchor')}".replace("  ", " ")
    # ---- add / insert a new node
    m = re.match(r"^(?:Add|Insert|Include|Introduce)\s+(?:the\s+following|following)\s+(?:new\s+)?(?:entr(?:y|ies)|IS\s+No\.?s?\.?(?:\s+and\s+(?:their|its)\s+titles?)?)\s*$", re.sub(r"\bNo\.?(?=\s*(?:and|$))", "No", h), re.I)
    if m and target.get("kind") == "annex":
        end = bool(re.search(r"\bat\s+(?:the\s+)?end\b", h, re.I))
        return done("insert_entries", pos="end" if end else "ordered", content=_content_blocks(tail, unit["blocks"]))
    m = re.match(r"^(?:Add|Insert|Include|Introduce)\s+(?:the\s+following|following)\s*(?:as\s+(?:a\s+)?)?(?:new\s+)?(?P<rest>.*)$", h, re.I)
    if m and target.get("kind") == "annex" and re.search(r"\bat\s+(?:the\s+)?end\b", h, re.I) and (tail.strip() or unit["blocks"]):
        return done("insert_entries", pos="end", content=_content_blocks(tail, unit["blocks"]))
    if m:
        rest = m.group("rest").strip()
        pm = re.search(r"\b(after|before|below|following|at\s+the\s+end\s+of|at\s+end\s+of|at\s+the\s+beginning\s+of|under|in)\b\s*(?P<anchor>.*)$", rest, re.I)
        what = rest[: pm.start()].strip() if pm else rest
        pos = "after"
        anchor = None
        if pm:
            p = pm.group(1).lower()
            pos = "before" if p == "before" else "end" if "end" in p else "start" if "beginning" in p else "after"
            anchor = parse_node_ref(pm.group("anchor"))
        new_label = None
        wn = parse_node_ref(what) if what else None
        if wn and wn.get("kind") in ("table", "figure"):
            new_label = wn["label"]
        return done("insert_node", target=anchor, pos=pos, new_label=new_label, what=what or "clause",
                    content=_content_blocks(tail, unit["blocks"]))

    # ---- deletions
    m = re.match(r"^(?:Delete|Omit|Remove|Cancel)\s+(?P<what>.+)$", h, re.I)
    if m and re.search(r"\b(?:shapes?|portion|part|lines?|arrows?|symbols?|dimensions?)\b.*\bfrom\s+the\s+(?:fig|figure)", m.group("what"), re.I) \
            and target.get("kind") == "figure":
        return done("figure_change", text=h, content=[b for b in unit["blocks"] if b["kind"] in ("image", "figure")])
    if m and re.fullmatch(r"(?:the\s+)?following", m.group("what").strip(), re.I) and re.search(_OPEN, (tail + " " + " ".join(b.get("text", "") for b in unit["blocks"])).strip()[:3]):
        words = " ".join([tail] + [b["text"] for b in unit["blocks"] if b["kind"] == "text"]).strip()
        words = re.sub(r"^[\u2018'\u201c\"\s]+|[\u2019'\u201d\"]\s*\.?\s*$", "", words)
        if words:
            return done("delete_text", old=words)                                 # "Delete the following: 'provide alternatives to ...'"
    if m or re.match(r"^(?:Delete|Omit|Remove|Cancel)$", h, re.I):
        what = (m.group("what") if m else "").strip()
        if re.search(r";|\b(?:insert|renumber|substitute|add)\b", what, re.I):
            base["action"] = "unparsed"
            base["note"] = "Compound instruction (delete + insert / renumber in one line): not applied; enter the parts by hand."
            return base
        isn = re.findall(_OPEN + r"\s*(?:IS\s*)?(\d{2,6})\s*:\s*(?:19|20)\d{2}\s*" + _CLOSE, what)
        if isn and target.get("kind") == "annex" and re.search(r"\btitles?\b", what, re.I):
            return done("delete_node", target={"kind": "annex", "key": target.get("key"), "entries": isn})        # "Delete '2580 : 1985' and '12154 : 1987' and their title."
        qm = re.search(_OPEN + r"(?P<q>.+?)" + _CLOSE, what)
        if qm:
            if re.search(r"\bsentence\b", what, re.I):
                return done("delete_sentence", text=qm.group("q"), target=parse_node_ref(re.sub(_OPEN + ".+?" + _CLOSE, "", what), bare=False))
            return done("delete_text", old=qm.group("q"), target=parse_node_ref(re.sub(_OPEN + ".+?" + _CLOSE, "", what), bare=False))
        om = re.search(r"\b(first|last|second|third)\s+sentence\b", what, re.I)
        if om:
            return done("delete_sentence", ordinal=om.group(1).lower(), target=parse_node_ref(what))
        if target.get("sentence") and target.get("kind") == "clause" and re.fullmatch(r"(?:the\s+)?(?:existing\s+)?sentence|", what, re.I):
            inv = {1: "first", 2: "second", 3: "third", -1: "last"}.get(target["sentence"])
            if inv:
                return done("delete_sentence", ordinal=inv)
        return done("delete_node", target=parse_node_ref(what))

    # ---- renumber
    m = re.match(r"^Renumber\s+(?:the\s+)?(?:existing\s+)?(?P<what>.+?)\s+as\s+(?P<new>[A-Z]?[-.]?\d+(?:\.\d+)*)$", h, re.I)
    if m:
        return done("renumber", target=parse_node_ref(m.group("what")), new_key=clause_key(m.group("new")))

    base["action"] = "unparsed"
    base["note"] = "The wording of this instruction was not recognised by the rule-based reader."
    return base


_NEEDS_TARGET = {"replace_node", "delete_node", "replace_sentence", "delete_sentence"}


def _sanity(ins):
    """Refuse to guess: an instruction whose parts look damaged is handed to the person instead of being applied wrongly."""
    def bad(reason):
        ins["action"], ins["note"] = "unparsed", reason
        return ins
    if ins["action"] in ("replace_text", "insert_text", "delete_text"):
        words = " ".join(str(ins["params"].get(k) or "") for k in ("old", "new", "anchor", "text"))
        if re.search("[\u2018\u2019\u201c\u201d]", words):
            return bad("The words to change contain quotation marks: several substitutions merged, or OCR damage. Check the printed sheet.")
        if re.search(r"\bagainst\b", ins["raw"], re.I) and (ins["target"] or {}).get("kind") == "table":
            return bad("The change applies to one row of a table ('against ...'); enter it by hand.")
        if len(re.findall(r"\b(?:Substitute|Insert|Delete|Omit)\b", ins["raw"])) > 1 and not ins.get("part_of"):
            return bad("More than one instruction was read as one (OCR merged two lines). Check the printed sheet.")
    if ins["action"] in _NEEDS_TARGET:
        t = ins.get("target") or {}
        if not (t.get("key") or t.get("label")):
            return bad("The clause / table number in the instruction header could not be read.")
    return ins


def parse_amendment(blocks):
    units = split_units(blocks)
    instrs = []
    for u in units:
        one = parse_instruction(u, len(instrs) + 1)
        group = list(one.pop("pre", [])) + [one] + list(one.pop("extra", []))
        for k, g in enumerate(group):
            g["idx"] = len(instrs) + 1
            if len(group) > 1:
                g["part_of"] = group[0]["idx"] if k else None
            instrs.append(_sanity(g))
    for i in instrs:
        i.pop("part_of", None) if i.get("part_of") is None else None
    return {"meta": detect_meta(blocks), "instructions": instrs}


def reparse_instruction(text, original=None):
    """The person corrected the wording of an instruction that OCR damaged: read it again.
    `text` is the instruction as typed ('(Page 30, Table 11, column 3) Substitute ...'); pictures / tables that came with the original are kept."""
    blocks = [{"kind": "text", "text": ln.strip()} for ln in text.replace("\r", "").split("\n") if ln.strip()]
    keep = [b for b in (original or {}).get("content", []) if b.get("kind") != "text"]
    parsed = parse_amendment(blocks + keep)["instructions"]
    out = []
    for p in parsed:
        p["parser"] = "manual"
        out.append(p)
    return out
