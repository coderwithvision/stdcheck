"""Evaluation C, second level - which test equipment would an auditor need to verify a row?

For the rows whose category can need an instrument (qualitative, quantitative, reference, marking, testing,
manufacturing, compliance-check instructions) the app suggests the equipment, the RANGE it has to cover, the ACCURACY
and the LEAST COUNT it needs - for example "Universal testing machine, range 255-765 MPa, accuracy +/-5 MPa, least count 1 MPa".

The suggestion is rule-based and uses
  - the quantities found by Evaluation A (value, limit, tolerance, unit, dimension) for range / accuracy / least count, and
  - the wording of the row (apparatus named, kind of test, appearance checks) for the kind of instrument.
A row that needs no instrument (a pure document check, a statement without a measurable quantity) gets nothing: the
column stays empty rather than inventing equipment.  When an AI provider is configured and has `equipment()`, it may be
asked about rows that look like they need an instrument but where the rules found none.

Rules of thumb used (written on the page so that the auditor can disagree with them):
  * a requirement with a tolerance +/-T      -> least count <= T/10, accuracy <= +/-T/4  (instrument at least 4 times better than the tolerance)
  * a requirement with only a minimum/maximum L -> least count <= 0.2 % of L, accuracy <= +/-1 % of L
  * range: a minimum / maximum L -> 0.5 L to 1.5 L;  a range a-b -> a to b with 10 % margin;  v +/- T -> v-3T to v+3T
"""
import math
import re

from . import classify

_I = re.I


def _rx(p):
    return re.compile(p, _I)


# --------------------------------------------------------------------------- numbers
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


def needs(q):
    """-> dict(lo, hi, accuracy, lc, basis) in the unit of the quantity."""
    v, v2 = _f(q.get("value")), _f(q.get("value2"))
    if v is None:
        return None
    T = _tol_abs(q)
    if q.get("shape") == "range" and v2 is not None:
        a, b = sorted((v, v2))
        m = (b - a) * 0.1 or abs(b) * 0.1
        lo, hi = max(0.0, a - m) if a >= 0 else a - m, b + m
        ref = (b - a) or abs(b)
        acc, lc, basis = nice_floor(ref / 50), nice_floor(ref / 200), f"range {fmt(a)}-{fmt(b)}"
    elif T:
        lo, hi = v - 3 * T, v + 3 * T
        if v >= 0 and lo < 0:
            lo = 0.0
        acc, lc, basis = nice_floor(T / 4), nice_floor(T / 10), f"tolerance ±{fmt(T)}"
    else:
        a = abs(v)
        if a == 0:
            return None
        lo, hi = 0.5 * a, 1.5 * a
        acc, lc = nice_floor(a * 0.01), nice_floor(a * 0.002)
        basis = {"min": "minimum", "max": "maximum"}.get(q.get("limit"), "value") + f" {fmt(v)}"
    return {"lo": lo, "hi": hi, "accuracy": acc, "lc": lc, "basis": basis}


def _round_sig(x, up):
    """Two significant figures, rounded down (lower end of a range) or up (upper end)."""
    if not x:
        return 0.0
    e = math.floor(math.log10(abs(x))) - 1
    f = 10 ** e
    return (math.ceil(x / f - 1e-9) if up else math.floor(x / f + 1e-9)) * f


def _rng(n, unit):
    lo, hi = n["lo"], n["hi"]
    lo_s = fmt(_round_sig(lo, False)) if lo and lo > 0 else "0"
    return f"{lo_s} – {fmt(_round_sig(hi, True))}{_unit(unit)}"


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
    """Calliper / micrometer / steel rule / tape from the least count needed."""
    lc = n["lc"]
    u = (unit or "").lower()
    k = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "µm": 0.001, "um": 0.001, "in": 25.4}.get(u)
    lc_mm = lc * k if (lc and k) else None
    top_mm = n["hi"] * k if k else None
    if lc_mm is None:
        return "Length-measuring instrument (steel rule / vernier calliper / micrometer to suit the tolerance)", ""
    if top_mm and top_mm > 300 and lc_mm >= 0.5:
        return "Steel rule / measuring tape (Class 1)", f"Least count 1 mm or better."
    if lc_mm >= 0.02:
        return "Digital / vernier calliper (calibrated against gauge blocks)", ""
    if lc_mm >= 0.001:
        return "Micrometer (outside / depth, calibrated against gauge blocks)", ""
    return "Comparator / optical measuring system (profile projector, CMM)", ""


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

    def add(eq, rng="", acc="", lc="", why="", note=""):
        if eq in seen:
            return
        seen.add(eq)
        out.append({"equipment": eq, "range": rng, "accuracy": acc, "least_count": lc, "basis": why, "note": note, "source": "rules"})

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
        acc = f"±{fmt(n['accuracy'])}{_unit(unit)}" if n["accuracy"] else ""
        lc = f"{fmt(n['lc'])}{_unit(unit)}" if n["lc"] else ""
        label = (q.get("name") or "").strip()
        add(eq, _rng(n, unit), acc, lc, (label + ": " if label else "") + n["basis"], note)

    for rx, eq, note in BY_TEXT:
        if rx.search(text or ""):
            if any(_family(eq) and _family(eq) == _family(e["equipment"]) for e in out):
                continue
            if eq.startswith("Visual inspection") and category not in ("marking", "manufacturing", "verification", "testing"):
                continue
            add(eq, "", "", "", "named or implied in the row", note or "")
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
            items.append({"equipment": str(x["equipment"]).strip()[:160], "range": str(x.get("range") or "")[:60], "accuracy": str(x.get("accuracy") or "")[:60],
                          "least_count": str(x.get("least_count") or "")[:40], "basis": "AI suggestion", "note": str(x.get("note") or "")[:160], "source": "ai"})
    return items


def text_of(items):
    """One cell of text for exports: 'Equipment | range | accuracy | least count' per line."""
    lines = []
    for i in items or []:
        bits = [i["equipment"]]
        if i.get("range"):
            bits.append("range " + i["range"])
        if i.get("accuracy"):
            bits.append("accuracy " + i["accuracy"])
        if i.get("least_count"):
            bits.append("LC " + i["least_count"])
        lines.append(", ".join(bits))
    return "\n".join(lines)
