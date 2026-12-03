"""Text helpers: quote-tolerant matching and sentence splitting."""
import re

PH = "\u0001"

_ABBR = [
    "e.g.", "i.e.", "etc.", "viz.", "vs.", "No.", "Nos.", "Fig.", "Figs.", "Cl.", "Cls.", "Sl.", "Sr.", "approx.",
    "Approx.", "max.", "min.", "Max.", "Min.", "Ref.", "Refs.", "Sec.", "Vol.", "cf.", "Pt.", "Dr.", "Mr.", "Mrs.",
    "St.", "M/s.", "Para.", "dia.", "Dia.", "temp.", "Temp.", "Eq.", "eq.", "Co.", "Ltd.", "Pvt.",
]
_ABBR_RE = re.compile(r"(?<![A-Za-z])(" + "|".join(re.escape(a) for a in sorted(_ABBR, key=len, reverse=True)) + ")")
_SPLIT_RE = re.compile(
    "(?:(?<=[.?!])|(?<=[.?!][\"'’”)\\]]))\\s+(?=[\"'(\\[‘“A-Z0-9])"
)


def split_sentences(text: str):
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return []
    t = _ABBR_RE.sub(lambda m: m.group(1).replace(".", PH), t)
    t = re.sub(r"(?<=\d)\.(?=\d)", PH, t)           # decimals and clause numbers
    t = re.sub(r"(?<=\b[A-Z])\.(?=\d)", PH, t)      # annex numbering A.1
    t = re.sub(r"\b(IS|ISO|IEC|ASTM|BS|EN)\.(?=\s?\d)", lambda m: m.group(1) + PH, t)
    parts = _SPLIT_RE.split(t)
    return [p.replace(PH, ".").strip() for p in parts if p.strip()]


def _char_pat(ch: str) -> str:
    if ch in "'‘’":
        return "['‘’]"
    if ch in "\"“”":
        return "[\"“”]"
    if ch in "-–—":
        return "[-–—]"
    if ch.isspace():
        return r"\s+"
    return re.escape(ch)


def flex_regex(s: str, word_guard: bool = True) -> re.Pattern:
    """Regex that matches `s` tolerant of quote style, dash style and whitespace."""
    s = re.sub(r"\s+", " ", s.strip())
    body = "".join(_char_pat(c) for c in s)
    pre = r"(?<!\w)" if word_guard and s and (s[0].isalnum() or s[0] == "_") else ""
    post = r"(?!\w)" if word_guard and s and (s[-1].isalnum() or s[-1] == "_") else ""
    return re.compile(pre + body + post, re.I)


def norm(s: str) -> str:
    s = (s or "").translate(
        str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})
    )
    return re.sub(r"\s+", " ", s).strip().lower()


def strip_outer_quotes(s: str) -> str:
    s = s.strip()
    if s and s[0] in "‘“'\"":
        s = s[1:]
    if s and s[-1] in "’”'\"":
        s = s[:-1]
    return s.strip()


# ----------------------------------------------------------------------------- OCR-tolerant matching
_CONFUSE = {
    "0": "[0Oo]", "o": "[oO0]", "1": "[1lI|!i]", "l": "[lI1|i]", "i": "[iIl1!]", "5": "[5S\u00a7]", "s": "[sS5\u00a7]",
    "8": "[8B]", "b": "[bB8]", "2": "[2Z]", "z": "[zZ2]", "6": "[6Gb]", "g": "[gq9]", "9": "[9gq]", "u": "[uvn]", "v": "[vu]",
    ".": r"(?:[.,]|\s)", ",": "[.,]", "/": "[/Il1|]", "3": "[38,;]", ":": "[:;]", ";": "[:;]", "e": "[ec]", "c": "[ce]",
}


def ocr_regex(s: str) -> re.Pattern:
    """Regex for `s` as OCR may have printed it: look-alike characters, optional spaces."""
    s = re.sub(r"\s+", " ", s.strip())
    out = []
    for ch in s:
        if ch.isspace():
            out.append(r"\s*")
        elif ch.lower() in _CONFUSE:
            out.append(_CONFUSE[ch.lower()])
        else:
            out.append(_char_pat(ch))
    pre = r"(?<!\w)" if s and s[0].isalnum() else ""
    post = r"(?!\w)" if s and s[-1].isalnum() else ""
    return re.compile(pre + "".join(out) + post, re.I)


def fuzzy_find(vis: str, text: str, threshold: float = 0.86):
    """Best (start, end) in `vis` whose words resemble `text` (difflib ratio >= threshold); needs >= 8 characters."""
    from difflib import SequenceMatcher
    t = norm(text)
    if len(t) < 8:
        return None
    starts = [m.start() for m in re.finditer(r"\S+", vis)]
    ends = [m.end() for m in re.finditer(r"\S+", vis)]
    nt = len(t.split())
    best, span = threshold, None
    low = vis.lower()
    for i, a in enumerate(starts):
        for n in range(max(1, nt - 1), nt + 2):
            j = i + n - 1
            if j >= len(ends):
                break
            cand = norm(low[a:ends[j]])
            if abs(len(cand) - len(t)) > 0.2 * len(t) + 2:
                continue
            r = SequenceMatcher(None, t, cand, autojunk=False).ratio()
            if r > best:
                best, span = r, (a, ends[j])
    return span


_LOOK = {"8": "356", "5": "86", "6": "58", "3": "8", "1": "7", "7": "1", "0": "68", "2": "7", "9": "4"}


def look_alike_numbers(num: str):
    """Clause numbers one confusable digit away from `num` ('26.2.8.1' -> '26.2.5.1', ...)."""
    out = []
    for i, ch in enumerate(num):
        for alt in _LOOK.get(ch, ""):
            cand = num[:i] + alt + num[i + 1:]
            if cand not in out:
                out.append(cand)
    return out
