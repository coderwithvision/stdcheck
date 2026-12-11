"""Regular expressions and small helpers shared by the extractor and parsers."""
import re

UNITS = {
    "mm", "cm", "m", "km", "kg", "g", "mg", "mpa", "pa", "kpa", "gpa", "n", "kn", "mn", "c", "°c", "h", "hr",
    "hrs", "min", "s", "sec", "hz", "khz", "mhz", "v", "kv", "a", "ma", "w", "kw", "l", "ml", "%", "percent",
    "times", "days", "day", "hours", "minutes", "seconds", "years", "months", "nm", "µm", "um",
    "mm2", "cm2", "m2", "mm²", "cm²", "m²", "kg/m3", "mpa.", "ohm", "ohms", "ω", "db",
}

CLAUSE_RE = re.compile(
    r"^(?P<num>[A-Z]{1,2}[-.]\d+(?:\.\d+)*|\d+(?:\.\d+)*)\.?\s+(?P<rest>\S.*)$"
)
LIST_RE = re.compile(
    r"^(?:\((?P<l1>[a-z]{1,4}|\d{1,2})\)|(?P<l2>[a-z]|[ivx]{2,4})\))\s+(?P<txt>\S.*)$"
)
BULLET_RE = re.compile(r"^[•▪◦*]\s+(?P<txt>\S.*)$|^-\s+(?P<txt2>\S.*)$")
NOTE_RE = re.compile(
    r"^(?:NOTES?|Notes?)\b(?:\s*(?P<n>\d+))?(?:\s+to\s+entry)?(?:\s*[—–:.\-]\s*|\s+(?=[A-Z(\u2018\u201c\"'])|$)(?P<txt>.*)$"
)
CAP_RE = re.compile(
    r"^(?P<kind>Table|Fig(?:ure)?s?\.?)\s+(?P<label>(?:[A-Z][.\-])?\d+[A-Za-z]?)\b\s*(?P<sep>[—–:.\-]*)\s*(?P<title>.*)$",
    re.I,
)
ANNEX_RE = re.compile(
    r"^(?P<kw>ANNEX(?:URE)?|APPENDIX|Annex(?:ure)?|Appendix)\s+(?P<id>[A-Z]{1,2})\b[\s\-–—:]*(?P<title>.*)$"
)
REFLIST_RE = re.compile(r"^(?:IS|ISO|IEC|ASTM|BS|EN|DIN)\b[^:]{0,30}?:\s*(?:19|20)\d{2}\s+[A-Z]")
_CAPTION_VERBS = re.compile(
    r"\b(shall|should|may|must|is|are|was|were|gives|give|shows|show|specifies|specify|lists|contains|be|has|have"
    r"|can|will|applies|apply|indicates|presents|provides|defines)\b",
    re.I,
)
_HEADING_VERBS = re.compile(r"\b(shall|should|must|may|will|is|are)\b", re.I)


def match_clause(line: str):
    """Return (number, rest) when the line starts a numbered clause, else None."""
    m = CLAUSE_RE.match(line)
    if not m:
        return None
    num, rest = m.group("num"), m.group("rest")
    if rest[0] == "*":                     # IEC marks clauses that have a rationale with an asterisk
        rest = rest[1:].lstrip()
        if not rest:
            return None
    first = re.split(r"\s+", rest)[0].lower().strip(".,;:()")
    words = rest.split()
    article_a = (words[0] == "A" and len(words) > 1 and words[1][:1].islower() and "." in num and not num.startswith("0")
                 and num.split(".")[-1].isdigit() and int(num.split(".")[-1]) <= 30)      # "8.1 A tensile test sample ..." is a clause, "2.5 A" (ampere) is not
    if first in UNITS and not article_a:
        return None
    if not (rest[0].isupper() or rest[0] in "(‘“\"'"):
        return None
    if re.fullmatch(r"\d+", num) and int(num) > 99:
        return None
    return num, rest


def match_list_item(line: str):
    m = LIST_RE.match(line)
    if m:
        return (m.group("l1") or m.group("l2")), m.group("txt")
    m = BULLET_RE.match(line)
    if m:
        return "•", (m.group("txt") or m.group("txt2"))
    return None


def match_note(line: str):
    m = NOTE_RE.match(line)
    if not m:
        return None
    return m.group("n"), m.group("txt").strip()


def match_caption(line: str):
    """Return dict(kind, label, title) when the line looks like a table/figure caption."""
    m = CAP_RE.match(line)
    if not m:
        return None
    title = m.group("title").strip()
    if title:
        if len(title.split()) > 20 or _CAPTION_VERBS.search(title):
            return None
        if title.endswith(".") and len(title.split()) > 8:
            return None
    kind = "table" if m.group("kind").lower().startswith("table") else "figure"
    label = m.group("label").replace("-", ".").upper() if m.group("label")[0].isalpha() else m.group("label")
    if kind == "table":
        return {"kind": kind, "label": f"Table {label}", "title": title.rstrip(".")}
    return {"kind": kind, "label": f"Figure {label}", "title": title.rstrip(".")}


_ANNEX_QUAL = re.compile(r"\(\s*(?:informative|normative|Clauses?\b[^)]*|see\b[^)]*)\)", re.I)


def match_annex(line: str):
    """"ANNEX B (Clause 7.2) METHOD FOR ..." / "Annex EE (informative) Title"; a sentence that merely
    starts with "Annex AA contains ..." is not a heading."""
    m = ANNEX_RE.match(line)
    if not m:
        return None
    title = m.group("title").strip()
    words = line.split()
    if line.rstrip().endswith(".") and len(words) > 8:
        return None
    if not m.group("kw").isupper():
        if len(words) > 16 or not _ANNEX_QUAL.search(line):
            return None
    elif title and re.match(r"(?i)^(?:is|are|shall|contains?|gives?|provides?|specifies|describes|and|or|of|to)\b", title):
        return None
    return m.group("id"), title


def looks_like_heading(rest: str) -> bool:
    words = rest.split()
    if len(words) > 12:
        return False
    if rest.rstrip().endswith((".", ";", ":", ",")):
        return False
    if _HEADING_VERBS.search(rest):
        return False
    return True


def is_block_start(line: str) -> bool:
    return bool(
        match_clause(line)
        or match_list_item(line)
        or match_note(line)
        or match_caption(line)
        or match_annex(line)
        or REFLIST_RE.match(line)
    )


def clause_key(num: str) -> str:
    return num.strip().rstrip(".").replace("-", ".").upper()


def in_tree(key: str, root: str) -> bool:
    return key == root or key.startswith(root + ".")


def join_paragraphs(lines):
    """Join hard-wrapped lines into paragraphs. `None` entries force a paragraph break."""
    paras, cur = [], []

    def flush():
        if cur:
            text = ""
            for piece in cur:
                if not text:
                    text = piece
                elif text.endswith("-") and not text.endswith(" -") and piece[:1].islower():
                    text += piece
                else:
                    text += " " + piece
            paras.append(re.sub(r"\s+", " ", text).strip())
            cur.clear()

    for ln in lines:
        if ln is None:
            flush()
            continue
        s = ln.strip()
        if not s:
            flush()
            continue
        if cur and is_block_start(s):
            flush()
        cur.append(s)
    flush()
    return paras
