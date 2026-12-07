"""Evaluation C - test reports against the processed standard (first version).

Input   a processed stage document, Evaluation B (type of sentence), Evaluation A (numerical limits) and one or more
        test reports (PDF / DOCX / TXT; scans go through the same OCR as the standards).
Output  for every row that needs a compliance evaluation:
          compliance    complies | not-complies | not applicable | not provided      (None = still to be judged)
          observations  what was found, why, and anything incoherent in the reports (the "invigilator" notes)
          evidence      the report lines the reading rests on

What the rules decide by themselves
  * a numerical limit (min / max / range / nominal ± tolerance) against a value reported for the same parameter  -> complies / not-complies
  * a parameter that the reports do not contain at all                                                          -> not provided
  * the same parameter reported with different values in different places, a stated "Pass" that the numbers
    contradict, a unit that does not fit                                                                        -> observation
What the rules leave open (compliance None, with the evidence shown): qualitative requirements, test conditions the report
only mentions, marking, manufacturing declarations ... These go to the AI provider when one is configured
(`provider.evaluate`), or are set by hand.  "Not applicable" is always a judgement: by AI or by hand, with a reason.
"""
import re
from difflib import SequenceMatcher

from . import classify
from . import objectify as ob

# the values a person may set by hand; "not provided doc" (Not provided (<document>)) is only ever given by the rules
COMPLIANCE = ["complies", "not-complies", "not applicable", "not provided", "spec-missing"]
LABEL = {"complies": "Complies", "not-complies": "Not complies", "not applicable": "Not applicable", "not provided": "Not provided",
         "spec-missing": "Product Specification/Declaration missing", "not provided doc": "Not provided (document)", None: "To be judged"}
ALL_VALUES = COMPLIANCE + ["not provided doc"]
# findings in the reports themselves that make the row's evidence unreliable (a row cannot 'comply' on incoherent evidence)
STRICT_FINDINGS = ("conflict", "declared", "verdict-conflict", "verdict")


def label_of(res):
    """Text of the Compliance column for one result: 'Not provided (Risk Management File)' names the document."""
    c = res.get("compliance")
    if c == "not provided doc":
        names = [classify.DOC_LABEL.get(k, k) for k in (res.get("missing") or res.get("needs") or [])]
        return "Not provided (" + (", ".join(names) or "document") + ")"
    return LABEL.get(c, "To be judged")

_STOP = set("""a an and are as at be been by for from has have in is it its of on or shall should may must that the their this to with when where which will
 not no any all each per than then these those such into under over after before between within without value values test tests tested testing result results
 specified specification standard given table clause annex minimum maximum min max least more less greater lower higher""".split())
_PASS = re.compile(r"\b(?:pass(?:es|ed)?|compl(?:y|ies|ied|iant)|conform(?:s|ing|ed)?|satisf(?:y|ies|ied|actory)|accepted|meets?|ok)\b", re.I)
_FAIL = re.compile(r"\b(?:fail(?:s|ed|ure)?|not\s+compl(?:y|ies|iant)|non[- ]?compl\w+|does\s+not\s+(?:meet|conform|comply)|not\s+conform\w*|unsatisfactory|rejected|not\s+accepted|not\s+meet\w*)\b", re.I)


# ----------------------------------------------------------------------------- units
_FACTOR = {   # canonical unit -> (dimension family, factor to the family's base)
    "mm": ("len", 1), "cm": ("len", 10), "m": ("len", 1000), "µm": ("len", 0.001), "km": ("len", 1e6),
    "g": ("mass", 1), "kg": ("mass", 1000), "mg": ("mass", 0.001), "t": ("mass", 1e6),
    "s": ("time", 1), "min": ("time", 60), "h": ("time", 3600), "days": ("time", 86400), "day": ("time", 86400),
    "MPa": ("press", 1), "N/mm²": ("press", 1), "kPa": ("press", 0.001), "Pa": ("press", 1e-6), "GPa": ("press", 1000), "bar": ("press", 0.1),
    "kgf/cm²": ("press", 0.0980665), "N/m²": ("press", 1e-6), "kN/m²": ("press", 0.001),
    "N": ("force", 1), "kN": ("force", 1000), "MN": ("force", 1e6), "kgf": ("force", 9.80665),
    "%": ("pct", 1), "°C": ("temp", 1), "m²": ("area", 1e6), "mm²": ("area", 1), "cm²": ("area", 100),
    "m²/kg": ("sa", 1), "cm²/g": ("sa", 0.1),
}


def to_base(value, unit):
    """-> (family, value in the family's base unit) - unknown units keep their own name as the family."""
    u = ob.norm_unit(unit)[0] if unit else ""
    fam, f = _FACTOR.get(u, (u or "", 1))
    return fam, value * f


def _num(x):
    try:
        return float(str(x).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------------- reading the reports
def tokens(text):
    return [t for t in re.findall(r"[a-z][a-z0-9\-]{2,}|\d{2,}[a-z]?", (text or "").lower()) if t not in _STOP]


def name_score(a, b):
    """0..1 similarity of two parameter names (word overlap, then spelling)."""
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 0.0
    ov = len(ta & tb) / min(len(ta), len(tb))
    jac = len(ta & tb) / len(ta | tb)
    seq = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    if not (ta <= tb or tb <= ta):                       # 'initial setting time' and 'final setting time' are not the same parameter
        return seq if seq >= 0.9 else min(0.55, 0.5 * ov + 0.5 * jac)     # (spelling slips of the scan are)
    return max(0.5 * ov + 0.5 * jac, seq if seq > 0.8 else 0)


def split_param_unit(label):
    """'Compressive strength 72 h, MPa' -> ('Compressive strength 72 h', 'MPa', dim);  'Fineness (m2/kg)' -> ('Fineness', 'm²/kg', ...)."""
    label = (label or "").strip(" :")
    m = re.match(r"^(.*?)[,(]\s*([^,()]{1,22}?)\s*\)?\s*$", label)
    if m and m.group(1).strip():
        u, d = ob.norm_unit(m.group(2).strip())
        if d != "other" or u in ("%",):
            return m.group(1).strip(" ,"), u, d
    return label, None, None


def _verdict_word(text):
    if _FAIL.search(text):
        return "fail"
    if _PASS.search(text):
        return "pass"
    return None


_HDR_ROLE = [("result", re.compile(r"\b(?:result|observed|found|obtained|measured|test\s+value|actual|reading|value\s+obtained|test\s+result)s?\b", re.I)),
             ("limit", re.compile(r"\b(?:requirement|required|specified|specification|limit|standard|as\s+per|permissible|acceptance|criteria)s?\b", re.I)),
             ("remark", re.compile(r"\b(?:remarks?|status|verdict|compliance|conclusion|comment|pass\s*/\s*fail|complies)s?\b", re.I)),
             ("method", re.compile(r"\b(?:method|test\s+method|procedure|ref(?:erence)?)\b", re.I)),
             ("name", re.compile(r"\b(?:characteristic|parameter|test|property|description|item|particulars)s?\b", re.I))]


def _role(h):
    for r, rx in _HDR_ROLE:
        if rx.search(h or ""):
            return r
    return None


def _qty(cell, unit=None, dim=None):
    cell = str(cell).strip()
    if re.match(r"^[<>≤≥±+\-−–~≈]?\s*\d", cell):
        cell = "Value " + cell                                    # a bare '1700 MPa' would be read as a list number ('1344 Specification ...')
    qs, _ = ob.extract_quantities(cell, default_unit=unit, default_dim=dim)
    return [ob.finish(q) for q in qs if q.get("value") not in (None, "") or q.get("tol")]


def _shown(v, unit):
    return (f"{v:g}" if isinstance(v, float) else str(v)) + (f" {unit}" if unit else "")


_LIM_CELL = [
    (re.compile(r"^\s*(?:(min(?:imum)?|max(?:imum)?)\.?\s*[:=]?\s*|(≥|>=|≤|<=|>|<)\s*)(\d+(?:[.,]\d+)?)\s*([^\d\s][^\s]*)?\s*$", re.I), "pre"),
    (re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([^\d\s]*?)\s*\(?\s*(min(?:imum)?|max(?:imum)?)\.?\)?\s*$", re.I), "post"),
    (re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(?:-|–|to)\s*(\d+(?:[.,]\d+)?)\s*([^\d\s]*)\s*$", re.I), "range"),
]


def _limit_cell(cell, unit, dim):
    """'225 min' / 'Min 225' / '≥ 225' / '2 - 5' in a Requirement column: the min / max is a limit, not minutes."""
    c = str(cell).strip()
    for rx, kind in _LIM_CELL:
        m = rx.match(c)
        if not m:
            continue
        if kind == "pre":
            word, sign, num, u = m.groups()
            lim = {"min": "min", "max": "max", "≥": "min", ">=": "min", "≤": "max", "<=": "max", ">": ">", "<": "<"}[(word or sign).lower()[:3] if word else sign]
            u = u or ""
        elif kind == "post":
            num, u, word = m.groups()
            lim = "min" if word.lower().startswith("min") else "max"
        else:
            a, b, u = m.groups()
            q = {"value": a.replace(",", "."), "value2": b.replace(",", "."), "unit": ob.norm_unit(u)[0] if u else (unit or ""), "limit": None, "display": c}
            return [q | {"shape": "range"}]
        un = ob.norm_unit(u)[0] if u and ob.norm_unit(u)[1] != "other" else (unit or "")
        return [{"value": num.replace(",", "."), "value2": "", "unit": un, "limit": lim, "shape": "single", "display": c}]
    return None


def _bare(cell, unit):
    m = re.match(r"^\s*([<>≤≥~]?)\s*(\d+(?:[.,]\d+)?)\s*$", str(cell))
    if not m:
        return []
    return [{"value": m.group(2).replace(",", "."), "value2": "", "unit": unit or "", "limit": None, "shape": "single", "display": str(cell).strip()}]


def _fact(rid, fname, where, text, name, q, role, verdict=None, ctx=""):
    v = _num(q.get("value"))
    return {"shown": _shown(v, q.get("unit") or ""), "rid": rid, "file": fname, "where": where, "text": text[:300], "param": name, "value": v, "value2": _num(q.get("value2")) if q.get("value2") else None,
            "tol": q.get("tol") or "", "unit": q.get("unit") or "", "limit": q.get("limit"), "role": role, "verdict": verdict, "ctx": ctx[:200], "display": q.get("display", "")}


def report_facts(report):
    """Numbers found in a report: results (what was measured), stated requirements, and the Pass / Fail words next to them."""
    facts, lines = [], []
    rid, fname = report["id"], report["filename"]
    for bi, b in enumerate(report["blocks"]):
        where = f"block {bi + 1}"
        if b["kind"] == "text":
            for ln in re.split(r"(?<=[.;])\s+(?=[A-Z])|\n", b["text"]):
                ln = ln.strip()
                if not ln:
                    continue
                lines.append({"rid": rid, "file": fname, "where": where, "text": ln})
                v = _verdict_word(ln)
                label = None
                lm = re.match(r"^([A-Za-z][^:\d]{2,60}?(?:\s+(?:at|after|for|of)\s+[^:]{1,25})?)\s*:\s*(?=[<>≤≥~]?\s*\d)", ln)
                if lm:
                    label = lm.group(1).strip()                   # 'Compressive strength at 72 h: 22 MPa' - the label is the parameter
                for q in _qty(ln[lm.end():] if lm else ln):
                    role = "limit" if q.get("limit") else "result"
                    facts.append(_fact(rid, fname, where, ln, label or q.get("name") or "", q, role, v if role == "result" else None, ctx=ln))
        elif b["kind"] == "table":
            rows = [r for r in b.get("rows", []) if any((c or "").strip() for c in r)]
            if not rows:
                continue
            hdr = rows[0]
            roles = [_role(h) for h in hdr]
            has_hdr = "result" in roles or ("limit" in roles and "name" in roles)
            body = rows[1:] if has_hdr else rows
            hinfo = [ob._header_unit(h) for h in hdr] if has_hdr else []
            for ri, row in enumerate(body):
                where_r = f"table {bi + 1}, row {ri + 1 + (1 if has_hdr else 0)}"
                text = " | ".join((c or "").strip() for c in row)
                lines.append({"rid": rid, "file": fname, "where": where_r, "text": text})
                if not has_hdr:
                    v = _verdict_word(text)
                    for q in _qty(text):
                        role = "limit" if q.get("limit") else "result"
                        facts.append(_fact(rid, fname, where_r, text, q.get("name") or "", q, role, v if role == "result" else None, ctx=text))
                    continue
                name_i = next((i for i, r in enumerate(roles) if r == "name"), next((i for i, c in enumerate(row) if (c or "").strip() and not re.fullmatch(r"[\d.\s,()\-]+", c.strip())), 0))
                param = re.sub(r"^\s*(?:\(?[ivx]+\)|\(?[a-z]\)|\d+[.)])\s*", "", (row[name_i] if name_i < len(row) else "")).strip(" :")
                pn, pu, pd = split_param_unit(param)
                unit_in_name = (pu, pd, pn, None)
                param_clean = pn
                remark = next((row[i] for i, r in enumerate(roles) if r == "remark" and i < len(row)), "")
                verdict = _verdict_word(remark or "")
                res_q, lim_q = [], []
                for i, c in enumerate(row):
                    if i == name_i or i >= len(roles) or not (c or "").strip():
                        continue
                    u, d = hinfo[i][0] or unit_in_name[0], hinfo[i][1] or unit_in_name[1]
                    if roles[i] == "result":
                        res_q += _qty(c, u, d) or _bare(c, u)
                    elif roles[i] == "limit":
                        lim = hinfo[i][3]
                        for q in (_limit_cell(c, u, d) or _qty(c, u, d) or _bare(c, u)):
                            q["limit"] = q.get("limit") or lim
                            lim_q.append(q)
                    elif roles[i] is None and not re.fullmatch(r"[\d\s]*", c.strip()):
                        pass
                if not res_q and not has_hdr:
                    continue
                for q in res_q:
                    f = _fact(rid, fname, where_r, text, param_clean, q, "result", verdict, ctx=text)
                    f["stated_limits"] = [{"value": _num(l.get("value")), "value2": _num(l.get("value2")) if l.get("value2") else None, "limit": l.get("limit"),
                                           "tol": l.get("tol") or "", "unit": l.get("unit") or q.get("unit") or "", "display": l.get("display", "")} for l in lim_q]
                    facts.append(f)
                for q in lim_q:
                    facts.append(_fact(rid, fname, where_r, text, param_clean, q, "limit", None, ctx=text))
    return facts, lines


# ----------------------------------------------------------------------------- one numerical check
def _lim_text(l):
    u = f" {l['unit']}" if l.get("unit") else ""
    if l.get("value2") is not None:
        return f"{l['value']:g} – {l['value2']:g}{u}"
    w = {"min": " minimum", "max": " maximum"}.get(l.get("limit"), "")
    return f"{l['value']:g}{u}{w}" if l.get("value") is not None else l.get("display", "")


def check_value(req, fact):
    """Required quantity (Eval A form) against one reported value -> ('ok'|'fail'|'unit', explanation)."""
    rv, rv2 = _num(req.get("value")), _num(req.get("value2")) if req.get("value2") else None
    fv = fact["value"]
    if fv is None:
        return "unit", "the reported value could not be read"
    if rv is None and not req.get("tol"):
        return "unit", "no numerical limit"
    fam_r, base_r = to_base(rv if rv is not None else 0, req.get("unit"))
    fam_f, base_f = to_base(fv, fact.get("unit") or req.get("unit"))
    if (req.get("unit") and fact.get("unit")) and fam_r != fam_f:
        return "unit", f"the unit {fact['unit']} does not fit {req['unit']}"
    f = base_f
    lo = hi = None
    lim = req.get("limit")
    if req.get("shape") == "range" and rv2 is not None:
        lo, hi = base_r, to_base(rv2, req.get("unit"))[1]
        ok = lo - 1e-9 <= f <= hi + 1e-9
        why = f"{fact['display'] or fv} against {req['value']} – {req['value2']} {req.get('unit', '')}"
    elif lim == "min" or lim == ">":
        ok = f >= base_r - 1e-9 if lim == "min" else f > base_r
        why = f"{fv:g} {fact.get('unit', '')} against {req['value']} {req.get('unit', '')} min"
    elif lim == "max" or lim == "<":
        ok = f <= base_r + 1e-9 if lim == "max" else f < base_r
        why = f"{fv:g} {fact.get('unit', '')} against {req['value']} {req.get('unit', '')} max"
    elif req.get("tol"):
        t = req["tol"].replace("±", "").replace("+/-", "").replace("+-", "").strip()
        pct = t.endswith("%")
        tv = _num(t.rstrip("%").strip())
        if tv is None:
            return "unit", "tolerance could not be read"
        tolerance = abs(base_r) * tv / 100 if pct and req.get("unit") != "%" else to_base(tv, req.get("unit"))[1]
        ok = abs(f - base_r) <= tolerance + 1e-9
        why = f"{fv:g} {fact.get('unit', '')} against {req['value']} {req['tol']} {req.get('unit', '')}"
    else:
        ok = abs(f - base_r) <= 1e-9 + 0.005 * abs(base_r)
        why = f"{fv:g} {fact.get('unit', '')} against the specified {req['value']} {req.get('unit', '')} (no tolerance given)"
    return ("ok" if ok else "fail"), why.replace("  ", " ")


_GENERIC = {"time", "temperature", "percentage", "value", "length", "mass", "rate", "number", "size", "width", "thickness", "pressure", "quantity", "age", "period", "duration"}


def match_facts(req, facts, product_tokens=(), rowtext=""):
    """Reported results that are about the same parameter as the requirement, best first."""
    out = []
    generic = (req.get("name") or "").lower().strip() in _GENERIC
    for f in facts:
        if f["role"] != "result" or f["value"] is None:
            continue
        s = name_score(req.get("name") or "", f["param"])
        if s < 0.6:
            continue
        if generic and len({t for t in tokens(rowtext) if t.isalpha() and len(t) >= 4} & {t for t in tokens(f["ctx"]) if t.isalpha() and len(t) >= 4}) < 2:
            continue                                          # 'Time', 'Mass' ... only when the report line is about the same thing
        ru, fu = req.get("unit"), f.get("unit")
        if ru and fu and to_base(1, ru)[0] != to_base(1, fu)[0]:
            continue
        q = tokens(req.get("qualifier") or "")
        if q:
            ctx = set(tokens(f["ctx"] + " " + f["param"])) | set(product_tokens)
            s = s - 0.15 if not (set(q) & ctx) else s + 0.1
        out.append((s, f))
    out.sort(key=lambda x: -x[0])
    q = set(tokens(req.get("qualifier") or ""))
    if q:                                                       # 'at 72 h', 'OPC 43': keep the values that carry the qualifier, when there are any
        with_q = [(s, f) for s, f in out if q & (set(tokens(f["ctx"])) | set(tokens(f["param"])) | set(product_tokens))]
        if with_q:
            out = with_q
    return [f for _, f in out]


def usable_quantities(qs, product_tokens):
    """When the limits of a parameter are given per grade / type (qualifiers) and the product description names one, only that one applies."""
    pt = set(product_tokens)
    if not pt:
        return qs
    groups = {}
    for q in qs:
        groups.setdefault(re.sub(r"\W+", " ", (q.get("name") or "").lower()).strip(), []).append(q)
    out = []
    for g in groups.values():
        if len(g) < 2:
            out += g
            continue
        toks = [set(tokens(q.get("qualifier") or "")) for q in g]
        common = set.intersection(*toks) if all(toks) else set()
        named = [q for q, t in zip(g, toks) if (t - common) & pt]       # the words that tell the grades apart, not 'OPC' itself
        out += named or g
    return [q for q in qs if q in out]


# ----------------------------------------------------------------------------- evidence for non-numerical rows
def evidence_for(text, lines, limit=3):
    ts = set(tokens(text))
    min_hits = 2 if len(ts) > 3 else 1
    refs = set(re.findall(r"\b(?:IS|ISO|IEC|ASTM|BS|EN)\s*(\d{2,6})", text))
    if not ts and not refs:
        return [], 0
    scored = []
    for ln in lines:
        lt = set(tokens(ln["text"]))
        hit = len(ts & lt)
        refhit = sum(1 for r in refs if re.search(rf"\b{r}\b", ln["text"]))
        score = hit + 3 * refhit
        if (hit >= min_hits and hit >= 0.3 * len(ts)) or refhit:
            scored.append((score, ln))
    scored.sort(key=lambda x: -x[0])
    return [ln for _, ln in scored[:limit]], len(scored)


# ----------------------------------------------------------------------------- the evaluation
def _row_text(row):
    return "".join(s["text"] for s in row.get("segments", []) if not s.get("deleted_by"))


# documents that are evidence for the rows that name them, not for every row
FILE_KINDS = ("risk_management_file", "usability_file", "technical_file", "accompanying_documents", "software_file")
UPLOAD_KINDS = [("test_report", "Test report"), ("specification", "Product specification"), ("declaration", "Manufacturer's declaration")] + \
               [(k, classify.DOC_LABEL[k]) for k in FILE_KINDS] + [("other", "Other document")]


_ASK = [re.compile(r"([A-Za-z][\w\-/ ,()]{3,70}?)\s+(?:specified|declared|stated|claimed)\s+by\s+the\s+manufacturer", re.I),
        re.compile(r"manufacturer\s+(?:shall\s+)?(?:declare|state|specify|claims?)\s+(?:that\s+)?([^.;:]{5,90})", re.I),
        re.compile(r"([A-Za-z][\w\-/ ,()]{3,70}?)\s+(?:shall|should|must)\s+be\s+(?:declared|specified|stated)", re.I),
        re.compile(r"(?:declared|specified|stated)\s+(?:in|on|by)\s+[^,.;]{3,40}[,:]?\s*(?:the\s+)?([^.;]{5,80})", re.I)]


def ask_parameters(text, quantities=()):
    """What exactly the manufacturer is asked to specify or declare: the quantities of the row, else the phrase around 'declared' / 'specified by the manufacturer'."""
    names = [q.get("name") for q in quantities or [] if q.get("name") and q.get("name") not in ("Value", "Number")]
    out = list(dict.fromkeys(names))
    if not out:
        for rx in _ASK:
            m = rx.search(text or "")
            if m:
                ph = re.sub(r"\s+", " ", m.group(1)).strip(" ,;:-")
                ph = re.sub(r"^(?:the|a|an|any|all|if|where|for)\s+", "", ph, flags=re.I)
                if len(ph) > 3:
                    out.append(ph[:90])
                    break
    return out


def pending_documents(doc, results):
    """[{kind, label, count, clauses, uids}]: documents that rows ask for and nobody has supplied, most rows first."""
    by = {}
    rows = {r["uid"]: r for r in doc["rows"]}
    for uid, r in results.items():
        for k in r.get("missing") or []:
            by.setdefault(k, []).append(uid)
    out = []
    for k, uids in by.items():
        clauses = list(dict.fromkeys(rows[u]["clause_no"] for u in uids if u in rows))
        items = []
        for u in uids:
            if u not in rows:
                continue
            ask = results[u].get("ask") or {}
            items.append({"uid": u, "clause": rows[u]["clause_no"], "sentence": (ask.get("sentence") or _row_text(rows[u]).strip())[:400], "parameters": ask.get("parameters") or []})
        out.append({"kind": k, "label": classify.DOC_LABEL[k], "count": len(uids), "clauses": clauses[:12], "more": max(0, len(clauses) - 12), "uids": uids, "items": items})
    return sorted(out, key=lambda d: -d["count"])


def evaluate(doc, typed, quant, reports, product="", provider=None, use_ai=False, keep=None):
    """-> (results {uid: {...}}, findings [..]).  `typed` = Eval B results, `quant` = Eval A results {uid: {"quantities": [...]}}."""
    keep = keep or {}
    facts, lines = [], []
    pools = []                                             # (kind, facts, lines) of every supplied document
    for rp in reports:
        f, l = report_facts(rp)
        kind = rp.get("kind") or "test_report"
        for x in f:
            x["kind"] = kind
        pools.append((kind, f, l))
        if kind not in FILE_KINDS:
            facts += f                                     # numerical values are taken from reports, specifications, declarations and the like only
        lines += l
    supplied = {k for k, _, _ in pools}
    ptoks = tokens(product)
    findings = _report_findings([f for f in facts]) + _identity_findings([(k, rp["id"], rp["filename"], l) for (k, _, l), rp in zip(pools, reports)])

    def pool_for(needs):
        """Facts and lines a row may be judged from: the test reports etc. and, for a row that points to them, the files it asks for."""
        ff, ll = [], []
        for k, f, l in pools:
            if k not in FILE_KINDS or k in needs:
                ff += f
                ll += l
        return ff, ll
    res = {}
    for row in doc["rows"]:
        uid = row["uid"]
        t = typed.get(uid)
        if not t or row["type"] == "heading":
            continue
        if keep.get(uid, {}).get("edited"):
            res[uid] = keep[uid]
            continue
        qs = (quant.get(uid) or {}).get("quantities", [])
        not_eval = {"compliance": None, "observations": [], "evidence": [], "checks": [], "source": "rules", "edited": False, "evaluated": False}
        is_test = t.get("category") == "testing" and row["type"] == "sentence"
        if not t.get("needs_evaluation") and not is_test:
            res[uid] = not_eval
            continue
        if row["type"] != "sentence" and t.get("category") == "marking":
            res[uid] = {"compliance": None, "observations": ["Shown under a marking / packing sentence: judged with that sentence."], "evidence": [], "checks": [], "source": "rules", "edited": False, "evaluated": False}
            continue
        if row["type"] == "sentence":
            own = _row_text(row).strip()
            rowtext = own if (row.get("kind") != "list" or len(tokens(own)) < 2) is False else (row.get("lead_in", "") + " " + own).strip()
        else:
            cur = [v for v in row.get("versions", []) if v.get("deleted_by") is None]
            rowtext = ((cur[-1]["content"].get("caption") or "") if cur else "") + " " + row.get("label", "")
        needs = classify.documents_needed(rowtext, t.get("category")) if row["type"] == "sentence" else []
        ffacts, flines = pool_for(needs)
        r_ = _evaluate_row(rowtext, t, qs, ffacts, flines, ptoks, provider if (use_ai and not is_test) else None, product, findings)
        if needs:
            r_["needs"] = needs
            miss = [k for k in needs if k not in supplied]
            r_["missing"] = []
            if r_["compliance"] in (None, "not provided"):
                spec_miss = [k for k in miss if k in ("specification", "declaration")]
                shown = ", ".join(classify.DOC_LABEL[k] for k in (spec_miss or miss or needs))
                if spec_miss:
                    r_["compliance"] = "spec-missing"
                    r_["missing"] = miss
                    r_["ask"] = {"parameters": ask_parameters(rowtext, qs), "sentence": rowtext.strip()[:400], "kinds": spec_miss}
                    sent = rowtext.strip()
                    asks = "; ".join(r_["ask"]["parameters"][:3]) or ("what this requirement asks to be specified or declared: \u201c" + (sent[:110].rsplit(" ", 1)[0] + "\u2026" if len(sent) > 110 else sent) + "\u201d")
                    r_["observations"] = [f"{shown} not supplied: it must state {asks}."]
                    other = [k for k in miss if k not in spec_miss]
                    if other:
                        r_["observations"].append("Also needs: " + ", ".join(classify.DOC_LABEL[k] for k in other) + ".")
                elif miss:
                    r_["compliance"] = "not provided doc"
                    r_["missing"] = miss
                    r_["observations"] = [f"Needs the {shown}, not supplied yet (see pending documents)."]
                elif not r_["evidence"] or not any(e["file"] in {rp["filename"] for rp in reports if rp.get("kind") in needs} for e in r_["evidence"]):
                    r_["compliance"] = "not provided doc"
                    r_["missing"] = []
                    r_["observations"] = [f"The supplied {shown} does not mention what this requirement asks for."]
        if is_test and r_["compliance"] == "not provided":
            # product test reports are not yet expected to describe the test process: silence is not a failure
            r_["compliance"] = "not applicable"
            r_["observations"] = ["The test reports do not describe the test process; this is not required of product test reports at present."]
            r_["checks"], r_["evidence"] = [], []
        res[uid] = r_
    # a sentence that only points to a table takes the verdict of its table(s)
    for row in doc["rows"]:
        uid = row["uid"]
        if row["type"] != "sentence" or uid not in res or res[uid]["compliance"] is not None or not res[uid].get("evaluated", True):
            continue
        if res[uid].get("checks") or res[uid].get("edited"):
            continue
        att = [res[r["uid"]] for r in doc["rows"] if r.get("attached_to") == uid and r["uid"] in res and r["type"] == "table"]
        if att and all(a.get("evaluated", True) for a in att):
            st = [a["compliance"] for a in att]
            if "not-complies" in st:
                comp = "not-complies"
            elif all(s == "complies" for s in st):
                comp = "complies"
            elif "not provided" in st:
                comp = "not provided"
            else:
                comp = None
            if comp is not None:
                res[uid]["compliance"] = comp
                obs = []
                for a in att:
                    for o in a["observations"]:
                        if o not in obs:
                            obs.append(o)
                res[uid]["observations"] = ["Judged from the table shown under this sentence:"] + obs[:4]
    return res, findings


def _evaluate_row(rowtext, t, qs, facts, lines, ptoks, provider, product, findings=()):
    out = {"compliance": None, "observations": [], "evidence": [], "checks": [], "source": "rules", "edited": False, "evaluated": True}
    qs = usable_quantities([q for q in qs if q.get("value")], ptoks)               # a bare tolerance belongs to a value that is checked on its own
    verdicts = []
    # limits that differ by grade / type and are not told apart by the product description: judged only when every variant agrees
    variants = {}
    for q in qs:
        variants.setdefault(re.sub(r"\W+", " ", (q.get("name") or "").lower()).strip(), []).append(q)
    ambiguous = {id(q) for g in variants.values() if len(g) > 1 and len({(x.get("value"), x.get("value2"), x.get("limit")) for x in g}) > 1 for q in g}
    amb_status = {}
    for q in qs:
        cands = match_facts(q, facts, ptoks, rowtext)
        if not cands:
            out["checks"].append({"param": q.get("display") or q.get("name"), "status": "missing"})
            continue
        # compare with every matching value of the best-matching name: all of them must meet the requirement
        best = cands[0]
        bs = name_score(q.get("name") or "", best["param"])
        group = [f for f in cands if name_score(q.get("name") or "", f["param"]) >= bs - 0.05] or [best]       # every report value for this parameter
        for f in group[:6]:
            st, why = check_value(q, f)
            out["checks"].append({"param": q.get("display") or q.get("name"), "status": st, "found": f["shown"], "why": why, "where": f"{f['file']}, {f['where']}"})
            if id(q) in ambiguous and st in ("ok", "fail"):
                amb_status.setdefault(re.sub(r"\W+", " ", (q.get("name") or "").lower()).strip(), []).append((st, q, why, f))
                continue
            if st in ("ok", "fail"):
                verdicts.append(st)
                out["evidence"].append({"file": f["file"], "where": f["where"], "text": f["text"]})
                if st == "fail":
                    out["observations"].append(f"Does not meet the requirement: {why} ({f['file']}, {f['where']}).")
                if f.get("verdict") == "pass" and st == "fail":
                    out["observations"].append(f"The report itself says 'pass' for this value ({f['file']}, {f['where']}), but it does not meet the standard's limit.")
                if f.get("verdict") == "fail" and st == "ok":
                    out["observations"].append(f"The report says 'fail' for a value that meets the standard's limit ({f['file']}, {f['where']}): check the report's criterion.")
            else:
                out["observations"].append(f"Value found ({f['shown']}) could not be compared: {why}.")
    for name, items in amb_status.items():
        sts = {i[0] for i in items}
        if sts == {"ok"} or sts == {"fail"}:
            st = sts.pop()
            verdicts.append(st)
            out["observations"].append(("Meets" if st == "ok" else "Does not meet") + " every variant of the requirement given for different grades / types: " + "; ".join(sorted({i[2] for i in items}))[:300])
            out["evidence"].append({"file": items[0][3]["file"], "where": items[0][3]["where"], "text": items[0][3]["text"]})
        else:
            out["observations"].append("The limits differ by grade / type and the product description does not say which applies: " + "; ".join(f"{i[2]} ({i[1].get('qualifier') or 'variant'}) – {'meets' if i[0] == 'ok' else 'does not meet'}" for i in items)[:400] +
                                       ". Name the grade in 'Product under evaluation' or set the row by hand.")
    for fd in findings:                                                       # disagreements inside the reports about this parameter
        if fd["kind"] in ("conflict", "unit") and any(name_score(q.get("name") or "", fd["param"]) >= 0.6 for q in qs):
            out["observations"].append("Report inconsistency: " + fd["text"])
    out["observations"] = [o.rstrip(".;") + "." for o in out["observations"]]
    missing = [c["param"] for c in out["checks"] if c["status"] == "missing"]
    if verdicts:
        if "fail" in verdicts:
            out["compliance"] = "not-complies"
        elif missing:
            out["compliance"] = "not provided"
            ok = [c["why"] for c in out["checks"] if c["status"] == "ok"]
            out["observations"].append(f"{len(ok)} value(s) found meet the requirement ({'; '.join(ok[:3])}), but the reports do not give: " + "; ".join(missing) + ".")
        else:
            out["compliance"] = "complies"
            ok = [c for c in out["checks"] if c["status"] == "ok"]
            out["observations"].insert(0, "Meets the requirement: " + "; ".join(f"{c['why']} ({c['where']})" for c in ok[:3]) + ".")
    elif qs and missing and len(missing) == len(out["checks"]):
        out["compliance"] = "not provided"
        out["observations"].append("The reports contain no value for: " + "; ".join(missing) + ".")
    elif not qs:
        own = rowtext
        ev, n = evidence_for(own, lines)
        out["evidence"] = [{"file": e["file"], "where": e["where"], "text": e["text"][:300]} for e in ev]
        if not ev:
            out["compliance"] = "not provided"
            out["observations"].append("Nothing in the test reports refers to this requirement.")
        else:
            vs = [_verdict_word(e["text"]) for e in ev]
            if "fail" in vs and "pass" in vs:
                out["compliance"] = "not-complies"
                out["observations"].append(f"The reports contradict themselves on this: one line says it fails ({ev[vs.index('fail')]['file']}, {ev[vs.index('fail')]['where']}) and another that it passes ({ev[vs.index('pass')]['file']}, {ev[vs.index('pass')]['where']}).")
            elif "fail" in vs:
                e0 = ev[vs.index("fail")]
                out["compliance"] = "not-complies"
                out["observations"].append(f"The report records a failure ({e0['file']}, {e0['where']}): \u201c{e0['text'][:140]}\u201d.")
            elif "pass" in vs:
                e0 = ev[vs.index("pass")]
                out["compliance"] = "complies"
                out["observations"].append(f"The report records it as satisfactory ({e0['file']}, {e0['where']}): \u201c{e0['text'][:140]}\u201d.")
            else:
                out["observations"].append(f"The reports mention it ({ev[0]['file']}, {ev[0]['where']}); whether it is met needs a judgement.")
    # strict: a row cannot comply on evidence that the documents themselves contradict
    inc = [fd for fd in findings if fd["kind"] in STRICT_FINDINGS and any(name_score(q.get("name") or "", fd["param"]) >= 0.6 for q in qs)]
    if inc and out["compliance"] in ("complies", None):
        out["compliance"] = "not-complies"
        out["observations"].insert(0, "Incoherent evidence: " + inc[0]["text"])
    # unresolved rows: the AI, when one is configured
    if provider is not None and hasattr(provider, "evaluate") and (out["compliance"] is None or any(c["status"] == "unit" for c in out["checks"])):
        try:
            ai = provider.evaluate(rowtext, t.get("label", ""), [q.get("display") for q in qs], [e["text"] for e in out["evidence"]], product)
        except Exception:
            ai = None
        if ai and ai.get("compliance") in COMPLIANCE and ai.get("compliance") != "spec-missing":
            out["compliance"] = ai["compliance"]
            out["observations"].append("AI: " + (ai.get("observation") or ""))
            out["source"] = "ai"
    if out["compliance"] is None and not out["observations"]:
        out["observations"].append("To be judged.")
    return out


_IDENT = re.compile(r"(?:^|(?<=[\s.;,]))(model(?:\s*(?:no\.?|number|name))?|type(?:\s*(?:no\.?|designation))?|product(?:\s*name)?|name\s+of\s+(?:the\s+)?(?:product|sample|equipment|device)|sample(?:\s*(?:description|name))?|brand|equipment(?:\s*under\s*test)?|device\s*(?:name|under\s*test)?|catalogue\s*no\.?|part\s*(?:no\.?|number))\s*[:\-\u2013]\s*(.{2,80}?)(?=\s+[A-Z][\w()/ -]{2,40}\s*:|\s*[.;](?:\s|$)|\s*$)", re.I)


def _identity_findings(pools):
    """The same identifying field (model, type, product ...) given differently in different documents of the same product."""
    seen = {}
    for kind, rid, fname, lines in pools:
        for ln in lines:
            for m in _IDENT.finditer(ln["text"]):
                key = re.sub(r"\s+", " ", m.group(1).lower())
                key = re.sub(r"[\s.]*(?:no|number|name|designation)\.?$", "", key).strip() or key
                seen.setdefault(key, []).append((fname, ln["where"], m.group(2).strip()))
    out = []
    for key, items in seen.items():
        vals = {}
        for f, w, v in items:
            vals.setdefault(re.sub(r"[^a-z0-9]+", "", v.lower()), []).append((f, w, v))
        if len(vals) > 1:
            ordered = sorted(vals.values(), key=lambda g: -len(g))
            a, b = ordered[0][0], ordered[1][0]
            if len(set(tokens(a[2])) & set(tokens(b[2]))) < 0.5 * max(len(set(tokens(a[2]))), len(set(tokens(b[2]))), 1):
                out.append({"kind": "identity", "param": key, "text": f"The {key} is given as '{a[2]}' ({a[0]}, {a[1]}) and as '{b[2]}' ({b[0]}, {b[1]}): the documents may not be about the same product."})
    return out


_SPEC_ID = re.compile(r"\b(?:sample|specimen|test\s*piece|piece|unit|serial\s*(?:no\.?|number)?|s/n|lot|batch|coil|coupon|item|device|probe|transducer|prototype|cube|bar|wire)\s*(?:no\.?|number|#|id)?\s*[:\-]?\s*([A-Z]?\d[\w\-/]*|[A-Z]\b)", re.I)


def specimen_of(fact):
    """Identification of the specimen a reported value belongs to ('Sample 2', 'S/N 1234'), from the line or table row it stands in; '' when none is given."""
    for src in (fact.get("ctx") or "", fact.get("param") or ""):
        m = _SPEC_ID.search(src)
        if m:
            return re.sub(r"\W+", "", m.group(0).lower())
    return ""


def _report_findings(facts):
    """Things that are wrong inside the reports themselves."""
    out = []
    groups = []                                              # facts about the same parameter (names alike)
    for f in facts:
        if f["role"] == "result" and f["value"] is not None and f["param"]:
            for g in groups:
                if name_score(g[0]["param"], f["param"]) >= 0.75 and {t for t in tokens(g[0]["param"]) if t[0].isdigit()} == {t for t in tokens(f["param"]) if t[0].isdigit()}:
                    g.append(f)
                    break
            else:
                groups.append([f])
    for fs in groups:
        fam = {to_base(1, f["unit"])[0] for f in fs}
        nums = {frozenset(t for t in tokens(f["param"]) if t[0].isdigit()) for f in fs}
        if len(nums) > 1:
            continue                                           # '... at 72 h' and '... at 168 h' are different parameters
        vals = {}
        for f in fs:
            vals.setdefault(round(to_base(f["value"], f["unit"])[1], 6), []).append(f)
        verdicts = {f["verdict"] for f in fs if f.get("verdict")}
        if verdicts == {"pass", "fail"}:
            fp = next(f for f in fs if f["verdict"] == "pass")
            ff = next(f for f in fs if f["verdict"] == "fail")
            out.append({"kind": "verdict-conflict", "param": fs[0]["param"],
                        "text": f"'{fs[0]['param']}' is marked pass ({fp['file']}, {fp['where']}) and fail ({ff['file']}, {ff['where']}) in the reports."})
        if len(vals) > 1 and len(fam) == 1:
            ordered = sorted(vals.values(), key=lambda g: -len(g))
            a, b = ordered[0][0], ordered[1][0]
            if abs(to_base(a["value"], a["unit"])[1] - to_base(b["value"], b["unit"])[1]) > 0.01 * max(abs(to_base(a["value"], a["unit"])[1]), 1e-9):
                sa, sb = specimen_of(a), specimen_of(b)
                if sa and sb and sa != sb:
                    continue                                   # the reports name different specimens: two values are expected, each is checked on its own
                decl = [g[0] for g in ordered if g[0].get("kind") in ("specification", "declaration")]
                rep = [g[0] for g in ordered if g[0].get("kind") not in ("specification", "declaration")]
                if decl and rep:
                    out.append({"kind": "declared", "param": fs[0]["param"],
                                "text": f"'{fs[0]['param']}' is {decl[0]['shown']} in the {('specification' if decl[0]['kind'] == 'specification' else 'declaration')} ({decl[0]['file']}, {decl[0]['where']}) but {rep[0]['shown']} in the test report ({rep[0]['file']}, {rep[0]['where']})."})
                    continue
                out.append({"kind": "conflict", "param": fs[0]["param"],
                            "text": f"'{fs[0]['param']}' is reported as {a['shown']} ({a['file']}, {a['where']}) and as {b['shown']} ({b['file']}, {b['where']}). "
                                    + ("Neither place names a specimen, so both are taken to describe the same item and the reports contradict each other."
                                       if not (sa or sb) else
                                       f"Only one place names a specimen ('{sa or sb}'), so the two cannot be told apart and the reports are taken to contradict each other.")})
        elif len(fam) > 1:
            out.append({"kind": "unit", "param": fs[0]["param"], "text": f"'{fs[0]['param']}' is given in units that cannot be compared: " + ", ".join(sorted({f['unit'] or 'no unit' for f in fs})) + "."})
    for f in facts:
        if f["role"] == "result" and f.get("stated_limits") and f.get("verdict") and f["value"] is not None:
            for l in f["stated_limits"]:
                req = {"value": l["value"], "value2": l["value2"], "limit": l["limit"], "tol": l["tol"], "unit": l["unit"], "shape": "range" if l["value2"] else "single"}
                st, why = check_value(req, f)
                if st == "ok" and f["verdict"] == "fail" or st == "fail" and f["verdict"] == "pass":
                    out.append({"kind": "verdict", "param": f["param"],
                                "text": f"{f['file']}, {f['where']}: '{f['param']}' ({f['shown']}) is marked '{f['verdict']}' but the requirement stated in the same row is {_lim_text(l)}."})
    seen, uniq = set(), []
    for o in out:
        if o["text"] not in seen:
            seen.add(o["text"])
            uniq.append(o)
    return uniq


_PRIO = {
    "not-complies": [r"incoheren|inconsisten|contradict|says 'pass'|says 'fail'|marked", r"does not meet|failure|differs|departs|fail"],
    "complies": [r"^meets|satisfactory|^judged from"],
    "not provided": [r"no value|nothing in|does not give|not give|missing"],
    "not provided doc": [r"needs|supplied|does not mention"],
    "spec-missing": [r"not supplied|must state", r"also needs"],
    "not applicable": [r"."],
}


def summary_of(res, limit=330):
    """The Observation column: one or two sentences carrying the essential facts (the full list stays in res['observations'])."""
    obs = [o.strip() for o in res.get("observations") or [] if o and o.strip()]
    if not obs:
        return "To be judged." if res.get("compliance") is None else ""
    pats = [re.compile(p, re.I) for p in _PRIO.get(res.get("compliance"), [])]
    ranked = sorted(range(len(obs)), key=lambda i: (next((n for n, rx in enumerate(pats) if rx.search(obs[i])), len(pats)), i))
    picked = [obs[i] for i in ranked[:2]]
    picked = [p_ if len(p_) <= 230 else p_[:227].rsplit(" ", 1)[0] + "…" for p_ in picked]
    out = " ".join(picked)
    if res.get("compliance") in ("not applicable",) and len(picked) > 1:
        out = picked[0]
    return out if len(out) <= limit + 60 else picked[0]


def decorate(results):
    """Adds the text shown in the two output columns: 'label' (Compliance) and 'summary' (Observation) to every result (copy)."""
    out = {}
    for uid, r in results.items():
        r = dict(r)
        r["label"] = label_of(r) if r.get("evaluated", True) else "Not evaluated"
        r["summary"] = summary_of(r) if r.get("evaluated", True) else ""
        out[uid] = r
    return out


def summarise(results):
    c = {k: 0 for k in ALL_VALUES}
    c["to be judged"] = 0
    c["not evaluated"] = 0
    for v in results.values():
        if not v.get("evaluated", True):
            c["not evaluated"] += 1
        elif v.get("compliance") in c:
            c[v["compliance"]] += 1
        else:
            c["to be judged"] += 1
    return {"counts": c, "edited": sum(1 for v in results.values() if v.get("edited")), "ai": sum(1 for v in results.values() if v.get("source") == "ai")}
