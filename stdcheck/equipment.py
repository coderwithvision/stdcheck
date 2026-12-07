"""Evaluation C, second level - which test equipment would an auditor need to verify a row?

For the rows whose category can need an instrument (qualitative, quantitative, reference, marking, testing,
manufacturing, compliance-check instructions) the app suggests the equipment, the RANGE it has to cover and the LEAST COUNT
it needs - the least count is also the accuracy asked of the instrument; equipment errors are not gone into.
Example: "tensile strength at least 510 MPa" -> Universal testing machine, range 510 MPa, LC 1 MPa;
         "10 mm +/- 0.01 mm"                 -> Length measurement device, range 10 mm, LC 0.01 mm.

Nothing is added to what the requirement says:
  * range         = the value (or the range a-b) that is checked, as written in the requirement;
  * least count   = the tolerance when there is one; otherwise the last decimal place of the value as written
                    (510 -> 1, 43 -> 1, 0.5 -> 0.1, 12.5 -> 0.1).
The kind of instrument comes from the name of the quantity, its dimension and the apparatus named in the row.  A row that
needs no instrument (a document check, a statement without a measurable quantity) gets nothing.  When an AI provider is
configured and has `equipment()`, it may be asked about rows that look like they need an instrument but where the rules
found none.
"""
import math
import re

from . import classify

_I = re.I


def _rx(p):
    return re.compile(p, _I)


# --------------------------------------------------------------------------- numbers
def _plain(name):
    """Equipment name without calibration classes, standards numbers and error statements (equipment errors are not gone into)."""
    n = re.sub(r"\s*\((?=[^)]*(?:alibrat|Class|\bIS\b|ISO|IEC|resolution|\bmg\b|Type K|verified|true RMS|true-RMS|4-wire|F1-M1))[^)]*\)", "", name)
    n = re.sub(r"\b(?:[Cc]alibrated|[Vv]erified|[Dd]igitising)\s+", "", n)
    n = re.sub(r"\s+(?:with|at)\s+(?:two-point buffer calibration|calibration foils|calibrated [^,]*|true-RMS reading|trip-current setting|the rated test voltage|verified striker|reference material|calibrator)\b", "", n)
    n = re.sub(r"\s+(?:with\s+)?(?:two-point buffer calibration)", "", n)
    n = n.strip(" ,;")
    return n[:1].upper() + n[1:]


def _f(x):
    try:
        return float(str(x).replace(",", "").replace("−", "-").replace("±", "").strip())
    except (TypeError, ValueError):
        return None


def nice_floor(x):
    """Largest of 1, 2, 5 x 10^n that is <= x (a size an instrument really has)."""
    if not x or x <= 0 or math.isnan(x):
        return None
    e = math.floor(math.log10(x))
    base = 10 ** e
    for m in (5, 2, 1):
        if m * base <= x * (1 + 1e-9):
            return m * base
    return base


def nice_ceil(x):
    if not x or x <= 0:
        return None
    e = math.floor(math.log10(x))
    base = 10 ** e
    for m in (1, 2, 5, 10):
        if m * base >= x * (1 - 1e-9):
            return m * base
    return 10 * base


def fmt(x):
    if x is None:
        return ""
    if abs(x) >= 1000 or x == int(x):
        return f"{x:,.0f}".replace(",", "") if abs(x) < 100000 else f"{x:.3g}"
    s = f"{x:.4f}".rstrip("0").rstrip(".")
    return s


def _unit(u):
    return f" {u}" if u else ""


# --------------------------------------------------------------------------- the three numbers
def _tol_abs(q):
    """Absolute tolerance of a quantity, or None."""
    t = _f(q.get("tol"))
    if not t:
        return None
    v = _f(q.get("value"))
    if re.search(r"[±+\-]\s*[\d.]+\s*(?:%|per\s*cent|percent)", q.get("text", "") or "", _I) and v:
        return abs(v) * abs(t) / 100.0
    return abs(t)


def _decimals(x):
    t = str(x).replace(",", ".").strip()
    return len(t.split(".")[1]) if "." in t else 0


def needs(q):
    """-> dict(range, lc, basis): the value checked, as written, and the least count it needs (tolerance, else last decimal of the value)."""
    v, v2 = _f(q.get("value")), _f(q.get("value2"))
    if v is None:
        return None
    T = _tol_abs(q)
    if q.get("shape") == "range" and v2 is not None:
        rng = f"{fmt(v)} \u2013 {fmt(v2)}"
        lc = 10.0 ** -max(_decimals(q.get("value")), _decimals(q.get("value2")))
        basis = "range as written"
    elif T:
        rng, lc, basis = fmt(v), T, f"tolerance \u00b1{fmt(T)}"
    else:
        if v == 0:
            return None
        rng, lc = fmt(v), 10.0 ** -_decimals(q.get("value"))
        basis = {"min": "minimum", "max": "maximum"}.get(q.get("limit"), "value") + f" {fmt(v)}"
    return {"range": rng, "lc": lc, "basis": basis}


def _rng(n, unit):
    return f"{n['range']}{_unit(unit)}"


# --------------------------------------------------------------------------- instruments
# (what the quantity is called / the dimension, instrument, note on calibration / standard)
BY_NAME = [
    (_rx(r"\b(?:tensile|yield|proof|ultimate|breaking|0\.2\s*%?\s*proof)\b|\bUTS\b|\bmodulus\b|\belongation\b|\bflexural\b|\bbend(?:ing)?\s+strength"),
     "Universal testing machine (calibrated, Class 1 or better - IS 1828 / ISO 7500-1)", "For elongation add an extensometer of Class 1 (ISO 9513)."),
    (_rx(r"\bcompressive\b|\bcrushing\b|\bcube\s+strength\b"), "Compression testing machine (calibrated, Class 1 - IS 14858 / ISO 7500-1)", ""),
    (_rx(r"\bhardness\b|\bHRC\b|\bHB[SW]?\b|\bHV\b"), "Hardness tester (Rockwell / Brinell / Vickers as the standard says) with calibrated test blocks", ""),
    (_rx(r"\bimpact\b|\bcharpy\b|\bizod\b"), "Impact testing machine (Charpy / Izod) with verified striker", ""),
    (_rx(r"\bfineness\b|\bspecific\s+surface\b"), "Blaine air-permeability apparatus (or test sieves with sieve shaker)", ""),
    (_rx(r"\bsieve\b|\bgrading\b|\bparticle\s+size\b|\bpassing\b|\bretained\b"), "Test sieves (IS 460) with mechanical sieve shaker and balance", ""),
    (_rx(r"\bsetting\s+time\b|\bconsistency\b"), "Vicat apparatus with needle set and timer", ""),
    (_rx(r"\bsoundness\b|\bexpansion\b"), "Le Chatelier apparatus / autoclave with callipers", ""),
    (_rx(r"\bdensity\b|\bspecific\s+gravity\b|\bbulk\s+density\b"), "Density bottle / pycnometer or density cup with balance", ""),
    (_rx(r"\bwater\s+absorption\b|\bmoisture\b|\bloss\s+on\s+ignition\b|\bash\b|\binsoluble\b|\bresidue\b"), "Hot-air oven / muffle furnace with analytical balance (0.1 mg)", ""),
    (_rx(r"\b(?:carbon|sulphur|sulfur|phosphorus|silicon|manganese|chromium|nickel|copper|chloride|sulphate|sulfate|alkali|magnesia|lime|silica|alumina|oxide|trioxide|iron|zinc|lead|cadmium|mercury|arsenic)\b"),
     "Chemical analysis: analytical balance (0.1 mg) with titration set-up, or XRF / ICP-OES / OES spectrometer", "Use certified reference material to verify."),
    (_rx(r"\bpH\b"), "pH meter with two-point buffer calibration", ""),
    (_rx(r"\bcoating\b|\bgalvani[sz]\w*|\bzinc\s+coat\w*|\bpaint\b|\bplating\b|\bdry\s+film\b"), "Coating thickness gauge (magnetic / eddy-current) with calibration foils", ""),
    (_rx(r"\bsurface\s+roughness\b|\bRa\b"), "Surface roughness tester (stylus profilometer)", ""),
    (_rx(r"\bleakage\s+current\b|\btouch\s+current\b|\bpatient\s+(?:leakage|auxiliary)\b|\bearth\s+(?:leakage|current)\b"), "Leakage-current tester / measuring device (IEC 60601-1 Fig. 12) with true-RMS reading", ""),
    (_rx(r"\binsulation\s+resistance\b|\bMΩ\b|\bmegohm\b"), "Insulation resistance tester (megger) at the rated test voltage", ""),
    (_rx(r"\bdielectric\b|\bwithstand\b|\bhigh[- ]voltage\b|\bhipot\b|\bflash\b"), "Dielectric strength (hipot) tester with trip-current setting", ""),
    (_rx(r"\bacoustic\b|\bhydrophone\b|\bintensity\b|\bpressure\s+(?:amplitude|pulse)\b|\bMechanical\s+Index\b|\bpulse\s+intensity\b"), "Calibrated hydrophone with digitising oscilloscope and acoustic measurement tank (IEC 62127-1)", "Hydrophone calibration traceable to a national standard."),
    (_rx(r"\bsound\s+(?:pressure\s+)?level\b|\bnoise\s+level\b|\bdB\s*\(A\)"), "Sound level meter (IEC 61672 Class 1) with calibrator", ""),
    (_rx(r"\billuminance\b|\blux\b|\bbrightness\b|\bluminance\b"), "Lux meter / luminance meter", ""),
    (_rx(r"\btorque\b"), "Torque tester / calibrated torque wrench", ""),
    (_rx(r"\bforce\b|\bpull\b|\bpush\b|\bload\b|\bthrust\b"), "Force gauge / load cell with indicator", ""),
    (_rx(r"\bhumidity\b|\bRH\b"), "Hygrometer / humidity chamber with calibrated sensor", ""),
    (_rx(r"\bflow(?:\s*rate)?\b|\bdischarge\b"), "Flow meter or volumetric tank with stopwatch", ""),
    (_rx(r"\bpressure\b"), "Pressure gauge / pressure transducer (calibrated)", ""),
    (_rx(r"\bspecific\s+heat\b"), "Differential scanning calorimeter (DSC) or calorimeter with reference material", ""),
    (_rx(r"\bthermal\s+(?:conductivity|diffusivity)\b"), "Thermal conductivity meter (hot-wire / hot-disk method) with reference material", ""),
    (_rx(r"\battenuation\b"), "Ultrasonic attenuation measurement set-up (transducer pair, pulser-receiver, oscilloscope, reference path)", ""),
    (_rx(r"\btemperature\b|\btemp\.?\b"), "Temperature measurement: calibrated thermocouple (Type K / T) with multi-channel data logger", ""),
]
BY_DIM = {
    "len": "length", "area": "length", "vol": "volume", "mass": "mass", "temp": "temperature", "curr": "current", "volt": "voltage",
    "freq": "frequency", "time": "time", "press": "pressure", "speed": "speed", "ph": "ph", "res": "resistance", "power": "power",
    "angle": "angle", "dens": "density", "flow": "flow", "conc": "conc", "energy": "energy", "linload": "force", "force": "force",
}
DIM_EQUIP = {
    "mass": ("Weighing balance / platform scale (calibrated with class F1-M1 weights)", ""),
    "volume": ("Graduated measuring cylinder / burette / volumetric flask (Class A)", ""),
    "temperature": ("Calibrated thermocouple / RTD with digital indicator or data logger", "Probe calibrated at the limit temperature."),
    "current": ("Digital multimeter / clamp meter (true RMS)", ""),
    "voltage": ("Digital multimeter / high-voltage probe (true RMS)", ""),
    "resistance": ("Milliohm meter / digital multimeter (4-wire)", ""),
    "power": ("Power analyser / wattmeter (true RMS)", ""),
    "frequency": ("Frequency counter or oscilloscope with calibrated time base", ""),
    "time": ("Stopwatch / timer (resolution 0.01 s)", ""),
    "pressure": ("Pressure gauge / pressure transducer (calibrated)", ""),
    "speed": ("Tachometer / stopwatch with length scale", ""),
    "ph": ("pH meter with two-point buffer calibration", ""),
    "angle": ("Protractor / goniometer / angle gauge", ""),
    "density": ("Density bottle / pycnometer with balance", ""),
    "flow": ("Flow meter or volumetric tank with stopwatch", ""),
    "conc": ("Analytical balance (0.1 mg) with titration set-up or spectrometer", ""),
    "force": ("Force gauge / load cell with indicator", ""),
    "energy": ("Calorimeter / test machine appropriate to the quantity", ""),
}

# apparatus or checks named in the row itself (also where there is no number)
BY_TEXT = [
    (_rx(r"\bIPX?\d[X\d]?\b|\bingress\s+protection\b|\bdrip[- ]proof\b|\bwater\s+(?:jet|spray)\b"), "Ingress-protection test equipment (immersion tank / spray nozzle / dust chamber as the IP code requires)", None),
    (_rx(r"\blegib(?:le|ility)\b|\bindelible\b|\brub(?:bing)?\b|\bdurab(?:le|ility)\s+of\s+(?:the\s+)?mark"), "Rub-test kit (cloth, water and the solvents the standard names, timer) and a good light source", "Check at normal / corrected vision; use a lux meter for the lighting."),
    (_rx(r"\bvisual(?:ly)?\s+(?:inspect\w*|check\w*|examin\w*)\b|\bvisual\s+inspection\b|\bappearance\b|\bfree\s+(?:from|of)\s+(?:cracks?|blisters?|burrs?|scratch\w*|defects?|rust|scale)|\bcracks?\b|\bblisters?\b|\bburrs?\b|\bsurface\s+(?:defects?|finish)\b|\bscratch\w*\b"), "Visual inspection aids: 10x magnifier, torch / controlled lighting (≥ 1000 lux), reference sample", None),
    (_rx(r"\bvernier\b|\bcalli?pers?\b"), "Vernier / digital calliper (calibrated against gauge blocks)", None),
    (_rx(r"\bmicrometer\b|\bmicrometre\b"), "Micrometer (calibrated against gauge blocks)", None),
    (_rx(r"\bgo\s+and\s+no[- ]?go\b|\bgauges?\b"), "Go / no-go gauges (calibrated)", None),
    (_rx(r"\bbalance\b|\bweigh(?:ed|ing)?\b"), "Weighing balance (calibrated; resolution as the standard asks)", None),
    (_rx(r"\boven\b|\bfurnace\b|\bdesiccator\b|\bconditioned\b|\bconditioning\b"), "Conditioning oven / chamber with calibrated temperature (and humidity) sensor and data logger", None),
    (_rx(r"\bsurface\s+temperature\b|\btemperature\s+(?:rise|tests?)\b|\bthermocouple\b"), "Thermocouples (Type K / T, fine wire) with multi-channel data logger and tissue-mimicking test load", None),
    (_rx(r"\btensile\b|\btesting\s+machine\b|\bload\s+(?:shall\s+be\s+)?applied\b|\brate\s+of\s+loading\b"), "Universal testing machine (calibrated, Class 1 or better - IS 1828 / ISO 7500-1)", None),
    (_rx(r"\bburette\b|\btitrat\w+\b|\breagents?\b|\bcrucible\b"), "Titration set-up (Class A burette, pipettes) with analytical balance", None),
    (_rx(r"\bweld(?:ed|ing|s)?\b|\bbrazed\b"), "Weld gauge, magnifier and dye-penetrant kit (for visual / surface checks of the weld)", None),
    (_rx(r"\bheat[- ]treat\w*\b|\bannealed\b|\bnormali[sz]ed\b|\bquenched\b|\btempered\b|\bhardened\b"), "Furnace chart / data-logger record with calibrated thermocouple (or contact pyrometer) and hardness tester for the result", None),
]


FAMILY = [("temp", _rx(r"thermocouple|temperature|furnace|pyrometer|conditioning oven")), ("utm", _rx(r"universal testing|testing machine")),
          ("length", _rx(r"calliper|micrometer|comparator|steel rule|measuring tape")), ("mass", _rx(r"balance|weighing|scale")),
          ("rub", _rx(r"rub-test")), ("ip", _rx(r"ingress")), ("visual", _rx(r"visual inspection"))]


def _family(eq):
    return next((k for k, rx in FAMILY if rx.search(eq)), None)


def _length_instrument(n, unit):
    return "Length measurement device", ""


def _pick(q, text):
    """-> (instrument, note) for one quantity: by its name first, then by its dimension, then by the wording of the row."""
    nm = q.get("name") or ""
    unit_dim = q.get("dim")
    for rx, eq, note in BY_NAME:
        if rx.search(nm):
            if eq.startswith("Temperature measurement") and unit_dim not in ("temp", None, "compound", "other"):
                continue
            return eq, note
    if unit_dim in BY_DIM and BY_DIM[unit_dim] in DIM_EQUIP:
        return DIM_EQUIP[BY_DIM[unit_dim]]
    if unit_dim in (None, "other", "compound", "press", "energy"):
        for rx, eq, note in BY_NAME:
            if rx.search(text or "") and not eq.startswith("Temperature measurement"):
                return eq, note
    return None


def _rows_equipment(text, category, quants):
    """Rule-based suggestions for one row -> list of dicts."""
    out, seen = [], set()

    def add(eq, rng="", lc="", why=""):
        eq = _plain(eq)
        if eq in seen:
            return
        seen.add(eq)
        out.append({"equipment": eq, "range": rng, "least_count": lc, "basis": why, "source": "rules"})

    for q in quants or []:
        n = needs(q)
        if n is None:
            continue
        unit = q.get("unit") or ""
        if q.get("dim") == "time" and unit.lower() not in ("s", "sec", "min", "ms"):
            continue                                              # hours / days of conditioning are not measured with an instrument
        if q.get("dim") == "len":
            pick = _length_instrument(n, unit)
            sp = next(((eq, nt) for rx, eq, nt in BY_NAME if eq.startswith(("Coating", "Surface roughness")) and rx.search((q.get("name") or "") + " " + (text or ""))), None)
            pick = sp or pick
        else:
            pick = _pick(q, text)
        if not pick:
            continue
        eq, note = pick
        lc = f"{fmt(n['lc'])}{_unit(unit)}" if n["lc"] else ""
        label = (q.get("name") or "").strip()
        add(eq, _rng(n, unit), lc, (label + ": " if label else "") + n["basis"])

    for rx, eq, note in BY_TEXT:
        if rx.search(text or ""):
            if any(_family(eq) and _family(eq) == _family(e["equipment"]) for e in out):
                continue
            if eq.startswith("Visual inspection") and category not in ("marking", "manufacturing", "verification", "testing"):
                continue
            add(eq, "", "", "named or implied in the row")
    return out


# --------------------------------------------------------------------------- whole document
def suggest_row(row_text, category, quants, audit="none"):
    """Equipment for one row; [] when the category cannot need an instrument or nothing in the row asks for one."""
    if category not in classify.EQUIPMENT_CATS:
        return []
    items = _rows_equipment(row_text, category, quants)
    if category == "reference":
        items = [i for i in items if i["range"]]               # a bare "conforms to IS ..." is a document check
    return items[:4]


def for_doc(doc, typed, quant, provider=None, use_ai=False, keep=None):
    """-> {uid: [suggestion, ...]} for every row that can need an instrument (rows with no suggestion are left out)."""
    keep = keep or {}
    out = {}
    for row in doc["rows"]:
        uid = row["uid"]
        t = typed.get(uid)
        if not t or row["type"] == "heading":
            continue
        k = keep.get(uid)
        if k and k.get("edited"):
            out[uid] = k["items"]
            continue
        if row["type"] == "sentence":
            text = classify.row_text(row)
            if row.get("kind") == "list" and row.get("lead_in"):
                text = row["lead_in"] + " " + text
        else:
            cur = [v for v in row.get("versions", []) if v.get("deleted_by") is None]
            text = (((cur[-1]["content"].get("caption") or "") if cur else "") + " " + row.get("label", "")).strip()
        qs = (quant.get(uid) or {}).get("quantities", [])
        items = suggest_row(text, t.get("category"), qs, t.get("audit", "none"))
        if not items and use_ai and provider is not None and hasattr(provider, "equipment") and t.get("category") in classify.EQUIPMENT_CATS \
                and row["type"] == "sentence" and re.search(r"\b(?:test|measure|determin|inspect|check|verif|calibrat|apparatus|instrument)\w*", text, _I):
            try:
                ai = provider.equipment(text, t.get("category"), qs)
            except Exception:
                ai = None
            items = _clean_ai(ai)
        if items:
            out[uid] = items
    return out


def _clean_ai(ai):
    items = []
    for x in (ai or [])[:3]:
        if isinstance(x, dict) and str(x.get("equipment") or "").strip():
            items.append({"equipment": _plain(str(x["equipment"]).strip()[:160]), "range": str(x.get("range") or "")[:60],
                          "least_count": str(x.get("least_count") or "")[:40], "basis": "AI suggestion", "source": "ai"})
    return items


def text_of(items):
    """One cell of text for exports: 'Equipment, range ..., LC ...' per line."""
    lines = []
    for i in items or []:
        bits = [i["equipment"]]
        if i.get("range"):
            bits.append("range " + i["range"])
        if i.get("least_count"):
            bits.append("LC " + i["least_count"])
        lines.append(", ".join(bits))
    return "\n".join(lines)
