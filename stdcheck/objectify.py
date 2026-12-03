"""Evaluation A - objectification of requirements.

Finds, in every sentence (and table) of a processed checklist, the values that are numerical, measurable and carry a
unit, and lists them as  "Name – value [± tolerance] unit [limit]"  e.g.

    keep for 10 hours at 27 ± 0.5 °C and 65 ± 5 % relative humidity, tensile strength not less than 500 MPa
      ->  Time – 10 h | Temperature – 27 ± 0.5 °C | Relative Humidity – 65 ± 5 % | Tensile Strength – 500 MPa min

Rules first (this module); an optional AI provider (`provider.objectify(text, context)`) can be asked about the
sentences the rules are unsure about (numbers they could not explain).

A quantity is a dict:
    name, shape (single|range|list|dims|tol), value, value2, unit, tol, limit (min|max|<|>|≈|=|None),
    qualifier (table row / note it came from), text (the words it was read from), source (rules|ai|user),
    added_by (amendment id when the number comes from added text), display
"""
import re

from .references import find_external_refs

# ----------------------------------------------------------------------------- units
# canonical -> (dimension, surface forms).  Forms in CASE_SENSITIVE must match exactly (single letters, symbols).
_UNITS = {
    "mm": ("len", ["mm", "millimetres", "millimeters", "millimetre", "millimeter"]),
    "cm": ("len", ["cm", "centimetres", "centimeters", "centimetre", "centimeter"]),
    "m": ("len", ["m", "metres", "meters", "metre", "meter"]),
    "km": ("len", ["km", "kilometres", "kilometers"]),
    "µm": ("len", ["µm", "μm", "um", "micrometres", "micrometers", "microns", "micron"]),
    "nm": ("len", ["nm"]),
    "inch": ("len", ["inches", "inch"]),
    "ft": ("len", ["feet", "foot", "ft"]),
    "kg": ("mass", ["kg", "kilograms", "kilogram", "kilogramme"]),
    "g": ("mass", ["g", "grams", "gram", "grammes"]),
    "mg": ("mass", ["mg", "milligrams", "milligram"]),
    "µg": ("mass", ["µg", "μg", "ug"]),
    "t": ("mass", ["t", "tonnes", "tonne"]),
    "s": ("time", ["s", "sec", "secs", "seconds", "second"]),
    "ms": ("time", ["ms", "milliseconds", "millisecond"]),
    "min": ("time", ["min", "mins", "minutes", "minute"]),
    "h": ("time", ["h", "hr", "hrs", "hours", "hour"]),
    "days": ("time", ["days", "day"]),
    "weeks": ("time", ["weeks", "week"]),
    "months": ("time", ["months", "month"]),
    "years": ("time", ["years", "year"]),
    "°C": ("temp", ["°C", "° C", "ºC", "degrees Celsius", "degree Celsius", "degrees centigrade", "degree centigrade", "deg C", "deg. C", "degC", "degrees C", "degree C"]),
    "°F": ("temp", ["°F", "° F", "ºF", "degrees Fahrenheit", "degree Fahrenheit"]),
    "K": ("temp", ["K"]),
    "N": ("force", ["N"]),
    "kN": ("force", ["kN"]),
    "MN": ("force", ["MN"]),
    "kgf": ("force", ["kgf"]),
    "Pa": ("press", ["Pa"]),
    "kPa": ("press", ["kPa"]),
    "MPa": ("press", ["MPa"]),
    "GPa": ("press", ["GPa"]),
    "bar": ("press", ["bar"]),
    "mbar": ("press", ["mbar"]),
    "psi": ("press", ["psi"]),
    "atm": ("press", ["atm"]),
    "V": ("volt", ["V", "volts", "volt"]),
    "mV": ("volt", ["mV"]),
    "kV": ("volt", ["kV"]),
    "MV": ("volt", ["MV"]),
    "A": ("curr", ["A", "amperes", "ampere", "amps", "amp"]),
    "mA": ("curr", ["mA"]),
    "µA": ("curr", ["µA", "μA", "uA"]),
    "kA": ("curr", ["kA"]),
    "W": ("pow", ["W", "watts", "watt"]),
    "mW": ("pow", ["mW"]),
    "kW": ("pow", ["kW"]),
    "MW": ("pow", ["MW"]),
    "VA": ("pow", ["VA"]),
    "kVA": ("pow", ["kVA"]),
    "MVA": ("pow", ["MVA"]),
    "Ω": ("res", ["Ω", "Ω", "ohms", "ohm"]),
    "kΩ": ("res", ["kΩ", "kΩ"]),
    "MΩ": ("res", ["MΩ", "MΩ", "megohms", "megohm"]),
    "Hz": ("freq", ["Hz"]),
    "kHz": ("freq", ["kHz"]),
    "MHz": ("freq", ["MHz"]),
    "GHz": ("freq", ["GHz"]),
    "J": ("energy", ["J", "joules", "joule"]),
    "kJ": ("energy", ["kJ"]),
    "MJ": ("energy", ["MJ"]),
    "Wh": ("energy", ["Wh"]),
    "kWh": ("energy", ["kWh"]),
    "MWh": ("energy", ["MWh"]),
    "dB": ("level", ["dB", "dBA", "dB(A)"]),
    "lx": ("light", ["lx", "lux"]),
    "lm": ("light", ["lm", "lumens", "lumen"]),
    "cd": ("light", ["cd", "candela"]),
    "rpm": ("rot", ["rpm", "r/min"]),
    "ppm": ("conc", ["ppm"]),
    "ppb": ("conc", ["ppb"]),
    "L": ("vol", ["L", "l", "litres", "litre", "liters", "liter"]),
    "mL": ("vol", ["mL", "ml", "millilitres", "millilitre", "milliliters", "milliliter"]),
    "mol": ("conc", ["mol"]),
    "°": ("ang", ["°", "degrees", "degree"]),
    "%": ("pct", ["%", "per cent", "percent"]),
    "HRC": ("hard", ["HRC"]), "HRB": ("hard", ["HRB"]), "HV": ("hard", ["HV"]), "HBW": ("hard", ["HBW"]), "HB": ("hard", ["HB"]),
}
_CASE_SENSITIVE = {"HRC", "HRB", "HV", "HBW", "HB", "m", "g", "t", "s", "h", "l", "L", "N", "K", "V", "A", "W", "J", "ms", "mm", "cm", "km", "nm", "kg", "mg", "kN", "MN", "Pa",
                   "kPa", "MPa", "GPa", "mV", "kV", "MV", "mA", "kA", "mW", "kW", "MW", "VA", "kVA", "MVA", "Hz", "kHz", "MHz", "GHz", "kJ", "MJ",
                   "Wh", "kWh", "MWh", "dB", "lx", "lm", "cd", "rpm", "ppm", "ppb", "mL", "ml", "µm", "μm", "um", "µg", "μg", "ug", "kgf", "bar",
                   "mbar", "psi", "atm", "mol", "°C", "°F", "ºC", "ºF", "degC", "µA", "μA", "uA", "kΩ", "MΩ", "dBA", "dB(A)", "r/min", "ft", "min",
                   "mins", "sec", "secs", "hr", "hrs"}
_SURFACE = {}                       # surface form -> (canonical, dim)
for _c, (_d, _forms) in _UNITS.items():
    for _f in _forms:
        _SURFACE.setdefault(_f, (_c, _d))
_EXP = r"(?:[²³]|\^\s*[-−]?\d|(?<=[a-zA-Zµμ])[23](?![\d.]))"
_ATOM_ALT = "|".join(re.escape(f) for f in sorted(_SURFACE, key=len, reverse=True))
_ATOM = rf"(?:{_ATOM_ALT})(?:{_EXP})?"
# a unit: atom, optionally "/atom" or "·atom"; must not run into a following letter
UNIT = rf"(?P<unit>{_ATOM}(?:\s*[/·.*⋅]\s*\(?{_ATOM}(?:\s*[·.*⋅]\s*{_ATOM})*\)?)?)(?![A-Za-z0-9µμ°%])(?:\s+by\s+(?:mass|weight|volume)|\s*\(\s*[mMvV]\s*/\s*[mMvV]\s*\))?"
_UNIT_RE = re.compile(UNIT, re.I)          # case folded only to accept "Hours"/"Per Cent"; abbreviations are re-checked below
_ATOM_RE = re.compile(rf"({_ATOM_ALT})((?:{_EXP})?)", re.I)

_SPECIAL_DIM = {"N/mm²": "press", "kN/m²": "press", "kgf/cm²": "press", "kg/m³": "dens", "g/cm³": "dens", "g/cc": "dens", "m/s": "speed",
                "km/h": "speed", "mm/min": "speed", "m/min": "speed", "l/min": "flow", "L/min": "flow", "m³/h": "flow", "kN/m": "linload",
                "W/m·K": "cond", "mg/L": "conc", "g/L": "conc", "mg/kg": "conc", "kJ/kg": "energy", "J/kg": "energy", "N·m": "energy",
                "kg/m": "linmass", "kg/m²": "areamass", "g/m²": "areamass", "N/m": "linload", "m²": "area", "mm²": "area", "cm²": "area",
                "m³": "vol", "cm³": "vol", "mm³": "vol", "km/hr": "speed"}
_SUP = {"2": "²", "3": "³", "^2": "²", "^3": "³", "^-1": "⁻¹", "^-2": "⁻²"}


def _atom(s):
    m = _ATOM_RE.fullmatch(s.strip())
    if not m:
        return s.strip(), "other"
    form, exp = m.group(1), re.sub(r"\s+", "", m.group(2) or "")
    hit = _SURFACE.get(form)
    if hit is None:                                   # case-folded match: find the right surface form
        for f, v in _SURFACE.items():
            if f.lower() == form.lower() and f not in _CASE_SENSITIVE:
                hit = v
                break
        if hit is None:
            for f, v in _SURFACE.items():
                if f.lower() == form.lower():
                    hit = v
                    break
    if hit is None:
        return s.strip(), "other"
    return hit[0] + _SUP.get(exp, exp), hit[1]


def norm_unit(raw):
    """('N/mm2' -> ('N/mm²', 'press'))"""
    raw = re.sub(r"\s+by\s+(mass|weight|volume)$", "", raw.strip(), flags=re.I)
    qual = ""
    m = re.search(r"\s+by\s+(mass|weight|volume)$", raw, re.I)
    raw = raw.replace("(", "").replace(")", "")
    parts = re.split(r"\s*([/·.*⋅])\s*", raw)
    if len(parts) == 1:
        c, d = _atom(parts[0])
        if c.endswith("²") and d == "len":
            d = "area"
        elif c.endswith("³") and d == "len":
            d = "vol"
        return c, d
    atoms = [_atom(parts[i]) for i in range(0, len(parts), 2)]
    seps = [("·" if parts[i] in ".*·⋅" else "/") for i in range(1, len(parts), 2)]
    canon = atoms[0][0] + "".join(s + a[0] for s, a in zip(seps, atoms[1:]))
    return canon, _SPECIAL_DIM.get(canon, "compound")


def _unit_with_qualifier(text, m):
    raw = m.group("unit")
    tail = text[m.start("unit") + len(raw):m.end()]
    unit, dim = norm_unit(raw)
    tm = re.search(r"by\s+(mass|weight|volume)", tail, re.I)
    if tm:
        unit += " by " + tm.group(1).lower()
    else:
        pm = re.search(r"\(\s*([mMvV])\s*/\s*[mMvV]", tail)
        if pm:
            unit += " by " + ("volume" if pm.group(1) in "vV" else "mass")
    return unit, dim


# ----------------------------------------------------------------------------- numbers, limits, tolerance
NUM = r"(?:0,\d+|\d+,\d{1,2}(?!\d)|\d{1,3}(?:[ ,]\d{3})+(?![\d])|\d+)(?:\.(?:\d{3}(?: \d{3})* \d{1,3}(?!\d)|\d+))?"
_NUM_RE = re.compile(rf"(?<![\w.])(?P<n>{NUM})(?!\d|\.\d)")
_NUM_AT = re.compile(NUM)
_WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
            "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100}
_WORDNUM_RE = re.compile(r"\b(" + "|".join(_WORDNUM) + r")\b(?=\s+(?:" + "|".join(re.escape(f) for f in sorted(_SURFACE, key=len, reverse=True) if len(f) > 2 and f.isalpha()) + r")\b)", re.I)

_MIN = r"(?:not\s+(?:be\s+)?(?:less|lower|smaller|fewer)\s+than|not\s+(?:be\s+)?(?:below|under)|at\s+least|(?:a\s+)?minimum(?:\s+(?:value\s+)?of)?|min\.?|greater\s+than\s+or\s+equal\s+to|more\s+than\s+or\s+equal\s+to|≥|>=)"
_MAX = r"(?:not\s+(?:be\s+)?(?:more|greater|higher|larger)\s+than|not\s+(?:be\s+)?(?:above|over)|not\s+(?:to\s+)?exceed(?:ing)?|exceed(?:ing)?\s+not|at\s+most|(?:a\s+)?maximum(?:\s+(?:value\s+)?of)?|max\.?|up\s+to|less\s+than\s+or\s+equal\s+to|not\s+more\s+than|≤|<=)"
_LT = r"(?:(?:be\s+)?less\s+than|(?:be\s+)?lower\s+than|(?:be\s+)?smaller\s+than|fewer\s+than|below|under|<)"
_GT = r"(?:(?:be\s+)?more\s+than|(?:be\s+)?greater\s+than|(?:be\s+)?higher\s+than|(?:be\s+)?larger\s+than|exceeding|exceeds?|above|over|>)"
_APPROX = r"(?:approximately|approx\.?|about|nearly|around|roughly|≈|~)"
_EQ = r"(?:exactly|equal\s+to|equals?)"
_LIMIT_BEFORE = re.compile(rf"(?P<min>{_MIN})|(?P<max>{_MAX})|(?P<lt>{_LT})|(?P<gt>{_GT})|(?P<ap>{_APPROX})|(?P<eq>{_EQ})", re.I)
_LIMIT_TAIL = re.compile(rf"(?:\b(?:be|of|to|a|an|the|and)\s+)*(?:{_MIN}|{_MAX}|{_LT}|{_GT}|{_APPROX}|{_EQ})\s*(?:of\s+|be\s+)?$", re.I)
_LIMIT_AFTER = re.compile(r"\s*[,(]?\s*(?:(?P<min>min(?:imum)?\b\.?|or\s+(?:more|greater|higher|above)|and\s+(?:above|more)|or\s+above)|(?P<max>max(?:imum)?\b\.?|or\s+(?:less|lower|below)|and\s+below|or\s+below))\s*\)?", re.I)

_TOL = re.compile(rf"\s*(?:±|\+\s*/\s*[-−–]|\+\s*[-−–]|\+/-|plus\s+(?:or|and)\s+minus)\s*(?P<t>{NUM})(?P<tpct>\s*%)?", re.I)
_TOL_ASYM = re.compile(rf"\s*\(?\s*\+\s*(?P<a>{NUM})\s*(?:/|,|and|;)?\s*[-−–]\s*(?P<b>{NUM})\s*\)?")
_COUNT_NOUNS = ("samples", "sample", "specimens", "specimen", "pieces", "piece", "blocks", "block", "units", "unit", "items", "item", "tests",
                "test", "cycles", "cycle", "bars", "bar", "sheets", "sheet", "coils", "coil", "layers", "layer", "coats", "coat", "points",
                "point", "readings", "reading", "sets", "set", "lots", "lot", "batches", "batch", "places", "positions", "determinations",
                "replicates", "samplings", "numbers", "bags", "bricks", "tiles", "cables", "wires", "rods", "pairs", "turns", "strokes",
                "operations", "impacts", "blows")
_COUNT_RE = re.compile(r"\s*(?:(?:additional|further|different|separate|individual|identical|representative|random|selected)\s+)?(" + "|".join(_COUNT_NOUNS) + r")\b", re.I)

_INTERNAL = re.compile(
    r"\b(?:sub-?clauses?|clauses?|cl\.?|sections?|tables?|tbl\.?|figures?|figs?\.?|annex(?:ure)?|appendix|notes?|items?|paragraphs?|para|pages?|"
    r"serial\s+no\.?|sl\.?\s*no\.?|part|parts)\s*(?:nos?\.?\s*)?[A-Z]?[.\-]?\d[\w.\-]*(?:\s*(?:,|and|to|&|or)\s*[A-Z]?[.\-]?\d[\w.\-]*)*", re.I)
_STD_LEFT = re.compile(r"\b(?:IS|ISO|IEC|ASTM|BS|EN|DIN|JIS|IEEE|ANSI)\b[\s/]*\d[\w\-./]*(?:\s*\(\s*Part[^)]*\))*(?:\s*[:\-]\s*(?:19|20)\d{2})?")
_STD_ID = re.compile(r"\(\s*Part[^)]*\)|\bParts?\s*\d+(?:\s*(?:,|and|to)\s*\d+)*|^\s*\(\s*Part[^)]*\)\s*:\s*(?:19|20)\d{2}|(?-i:\b[A-Z]\s*[-‑]\s*\d+(?:\.\d+)*)|\b\d{1,6}\s*(?:\(\s*Part[^)]*\)\s*)?:\s*(?:19|20)\d{2}\b|(?-i:^\s*\d{1,6}\s+(?=[A-Z]))", re.I)
_CLAUSE_CTX = re.compile(r"(?:\b(?:in|see|per|under|with|of|to|and|or|from|by|at)\s+|\bgiven\s+in\s+|,\s*)$", re.I)
_ENUM = re.compile(r"^\s*\(?\d{1,2}\)\s*")
_STOP = {"the", "a", "an", "of", "shall", "should", "must", "may", "will", "can", "be", "is", "are", "was", "were", "not", "no", "less", "more",
         "than", "at", "for", "with", "by", "to", "and", "or", "in", "on", "from", "as", "per", "that", "which", "when", "if", "any", "each",
         "every", "minimum", "maximum", "least", "most", "exceed", "exceeding", "below", "above", "over", "under", "about", "approximately",
         "between", "within", "after", "before", "during", "into", "its", "their", "this", "these", "those", "such", "also", "only", "have",
         "has", "been", "being", "given", "specified", "required", "value", "values", "it", "them", "they", "all", "both", "either", "than",
         "using", "used", "use", "tested", "test", "kept", "keep", "stored", "store", "conditioned", "following", "same", "other", "whichever",
         "greater", "lower", "higher", "larger", "smaller", "equal", "up", "down", "then", "so", "but", "where", "while", "whereas", "whose",
         "do", "does", "did", "done", "cause", "shown", "mentioned", "stated", "applicable", "determined", "measured", "declared", "taken",
         "tolerance", "tolerances", "variation", "deviation", "having", "case", "cases", "blocks", "capable", "measuring", "measured",
         "carried", "out", "range", "minus", "plus", "between", "paving", "than", "within", "provided", "shall", "should", "must", "subjected", "noted", "recorded", "reported", "expressed"}

# ----------------------------------------------------------------------------- what a number is the value of
_HEADS = {
    "strength": {"press", "force"}, "stress": {"press"}, "modulus": {"press"}, "temperature": {"temp"}, "humidity": {"pct"},
    "thickness": {"len"}, "diameter": {"len"}, "length": {"len"}, "width": {"len"}, "breadth": {"len"}, "height": {"len"}, "depth": {"len"},
    "radius": {"len"}, "size": {"len"}, "spacing": {"len"}, "pitch": {"len"}, "clearance": {"len"}, "gap": {"len"}, "distance": {"len"},
    "cover": {"len"}, "span": {"len"}, "slump": {"len"}, "deflection": {"len"}, "displacement": {"len"}, "wall": {"len"}, "pressure": {"press"},
    "mass": {"mass"}, "weight": {"mass", "force"}, "density": {"dens", "mass"}, "load": {"force", "mass", "press"}, "force": {"force"},
    "voltage": {"volt"}, "current": {"curr"}, "frequency": {"freq"}, "power": {"pow"}, "time": {"time"}, "duration": {"time"},
    "period": {"time"}, "age": {"time"}, "life": {"time"}, "speed": {"speed"}, "velocity": {"speed"}, "area": {"area"}, "volume": {"vol"},
    "angle": {"ang"}, "elongation": {"pct", "len"}, "absorption": {"pct"}, "content": {"pct", "mass", "conc", "compound"}, "moisture": {"pct"},
    "percentage": {"pct"}, "efficiency": {"pct"}, "resistance": None, "capacity": None, "hardness": None, "rate": None, "ratio": None,
    "viscosity": None, "level": None, "quantity": None, "amount": None, "dosage": None, "fineness": None, "gradient": None, "slope": None,
    "noise": {"level"}, "illuminance": {"light"}, "output": None, "input": None, "consumption": None, "flow": {"flow", "vol"},
    "tolerance": None, "shrinkage": {"pct", "len"}, "porosity": {"pct"}, "yield": None, "stiffness": None, "energy": {"energy"},
    "impedance": {"res"}, "conductivity": None, "permeability": None, "abrasion": None, "wear": {"len", "vol", "mass"}, "loss": None,
}
_ADJ_HEAD = {"thick": "Thickness", "long": "Length", "wide": "Width", "high": "Height", "deep": "Depth", "in diameter": "Diameter",
             "dia": "Diameter", "dia.": "Diameter", "thin": "Thickness"}
_IMPLIED = {"len": "Length", "mass": "Mass", "time": "Time", "temp": "Temperature", "force": "Force", "press": "Pressure", "volt": "Voltage",
            "curr": "Current", "pow": "Power", "res": "Resistance", "freq": "Frequency", "energy": "Energy", "level": "Level", "light": "Light",
            "rot": "Speed of rotation", "hard": "Hardness", "conc": "Concentration", "vol": "Volume", "ang": "Angle", "pct": "Percentage", "area": "Area",
            "speed": "Speed", "dens": "Density", "flow": "Flow", "compound": "Value", "other": "Value", "linload": "Load per length",
            "linmass": "Mass per length", "areamass": "Mass per area", "cond": "Conductivity"}
_BOUNDARY = re.compile(r"[;:,()\[\]]|\.\s|\s(?:and|but|while|whereas|then|followed\s+by|respectively)\s", re.I)


_SMALL = {"of", "on", "in", "for", "per", "and", "at", "to", "the", "a", "an"}


def _tc(s):
    ws = s.split()
    return " ".join(w if (w.isupper() and len(w) > 1) else (w.lower() if (i and w.lower() in _SMALL) else w[:1].upper() + w[1:]) for i, w in enumerate(ws))


def _words(s):
    return re.findall(r"[A-Za-z][A-Za-z\-]*", s)


def _dim_ok(head, dim):
    allowed = _HEADS.get(head)
    return allowed is None or dim in allowed or dim in ("compound", "other") or (dim in ("dens", "press", "speed", "flow", "cond") and "compound" in allowed)


def _head_phrase(words, dim, from_end=True):
    """Noun phrase around the nearest head noun that suits the unit's dimension; None if there is none."""
    idx = range(len(words) - 1, -1, -1) if from_end else range(len(words))
    for i in idx:
        w = words[i].lower()
        if w in _HEADS and _dim_ok(w, dim):
            mods = []
            j = i - 1
            while j >= 0 and len(mods) < 2 and words[j].lower() not in _STOP and words[j].lower() not in _HEADS:
                mods.insert(0, words[j])
                j -= 1
            obj = []
            k = i + 1
            if k < len(words) and words[k].lower() in ("of", "on", "for", "in") and w not in ("time", "age"):
                k += 1
                if k < len(words) and words[k].lower() in ("the", "a", "an"):
                    k += 1
                while k < len(words) and len(obj) < 3 and words[k].lower() not in _STOP and words[k].lower() not in _HEADS:
                    obj.append(words[k])
                    k += 1
            name = " ".join(mods + [words[i]])
            if obj:
                name += " of " + " ".join(obj) if words[i + 1].lower() != "on" else " on " + " ".join(obj)
            return _tc(name.lower() if not any(c.isupper() for c in name[1:]) else name)
    return None


def _name(text, start, end, dim, prev_end, ctx):
    """Best name for the number at text[start:end] (unit included)."""
    before = text[prev_end:start]
    if re.search(r"\b(?:to\s+(?:the\s+)?nearest|nearest\s+to|rounded\s+(?:off\s+)?to|reading\s+to)\s*$", before, re.I):
        return "Resolution"
    if re.search(r"\b(?:accuracy|precision|resolution|least\s+count|readability|sensitivity)\s+(?:of|to|better\s+than|within)?\s*(?:\+/-|±)?\s*$", before, re.I):
        return "Accuracy" if not re.search(r"resolution|least\s+count|readability", before, re.I) else "Resolution"
    cut = 0
    for m in _BOUNDARY.finditer(before):
        cut = m.end()
    before = before[cut:]
    # "65 % relative humidity", "60 mm thick", "27 °C temperature": a word right behind the unit wins
    after_txt = re.split(r"[;:,()\[\]]|\.\s|\s(?:and|but|while|whereas|shall|should|must|is|are|be)\s", text[end:end + 70], maxsplit=1)[0]
    aw = _words(after_txt)[:4]
    if aw:
        lw = aw[0].lower()
        if lw in _ADJ_HEAD:
            return _ADJ_HEAD[lw]
        if lw == "in" and len(aw) > 1 and aw[1].lower() in ("diameter", "length", "width", "height", "depth", "thickness"):
            return aw[1].capitalize()
        if lw not in _STOP:
            nm = _head_phrase(aw[:3], dim, from_end=False)
            if nm and aw[0].lower() not in ("for", "at", "of"):
                head_pos = [i for i, w in enumerate(aw) if w.lower() in _HEADS]
                if head_pos and head_pos[0] <= 2:
                    return _head_phrase(aw[:head_pos[0] + 1], dim)
    nm = _head_phrase(_words(before), dim)
    if nm:
        return nm
    if not [w for w in _words(before) if w.lower() not in _STOP]:       # "specific heat capacity: (3 500 ± 500) J" - the label sits before the colon
        earlier = text[prev_end:start]
        earlier = re.sub(r"[\s:(\[–-]+$", "", earlier)
        tail = re.split(r"[;,]|\.\s|\s(?:and|but|while|whereas)\s", earlier)[-1]
        nm = _head_phrase(_words(tail), dim)
        if nm:
            return nm
    if ctx:
        nm = _head_phrase(_words(ctx), dim)
        if nm:
            return nm
    return _IMPLIED.get(dim, "Value")


def _tol_name(text, start, dim, prev_end, ctx):
    before = text[prev_end:start]
    ws = _words(before)
    low = [w.lower() for w in ws]
    if "tolerance" in low or "tolerances" in low:
        i = max(i for i, w in enumerate(low) if w.startswith("toleranc"))
        rest = ws[i + 1:]
        if rest and rest[0].lower() in ("on", "in", "of", "for"):
            tail = []
            for w in rest[1:]:
                if w.lower() in _STOP and w.lower() not in ("the", "a", "an"):
                    break
                if w.lower() not in ("the", "a", "an"):
                    tail.append(w)
            if tail:
                return "Tolerance on " + _tc(" ".join(tail[:3]).lower())
        return "Tolerance"
    nm = _head_phrase(ws, dim)
    return ("Tolerance on " + nm) if nm else "Tolerance"


# ----------------------------------------------------------------------------- the scanner
def _excluded(text):
    spans = []
    try:
        for r in find_external_refs(text):
            spans.append(r["span"])
    except Exception:
        pass
    for rx in (_INTERNAL, _STD_LEFT, _STD_ID):
        spans.extend(m.span() for m in rx.finditer(text))
    m = _ENUM.match(text)
    if m:
        spans.append(m.span())
    return spans


def _num(s):
    s = s.strip()
    if re.fullmatch(r"0,\d+|\d+,\d{1,2}", s):
        return s.replace(",", ".")
    return re.sub(r"(?<=\d)[ ,](?=\d)", "", s)


def _fmt_num(s):
    return _num(s)


def _unit_at(text, pos):
    if pos < len(text) and text[pos] in " \u00a0":
        pos += 1
    m = _UNIT_RE.match(text, pos)
    if not m:
        return None
    # abbreviations are case sensitive ("MPa" is a unit, "mpa" is not; "M" and "N" alone are only units when exact)
    form = _ATOM_RE.match(m.group("unit")).group(1) if _ATOM_RE.match(m.group("unit")) else ""
    if form in _SURFACE and form not in _CASE_SENSITIVE:
        return m
    if form in _CASE_SENSITIVE:
        return m if m.group("unit").startswith(form) else None
    if any(f.lower() == form.lower() and f in _CASE_SENSITIVE for f in _SURFACE) and form not in _SURFACE:
        return None
    return m


def _limit_before(text, start):
    window = text[max(0, start - 70):start].rstrip()
    m = _LIMIT_TAIL.search(window + " ")
    if not m:
        return None
    seg = m.group(0)
    lm = None
    for lm in _LIMIT_BEFORE.finditer(seg):
        pass
    return None if lm is None else next(k for k, v in lm.groupdict().items() if v)


_LIMIT_MAP = {"min": "min", "max": "max", "lt": "<", "gt": ">", "ap": "≈", "eq": "="}


def extract_quantities(text, ctx="", default_unit=None, default_dim=None):
    """-> (quantities, unexplained)  where `unexplained` are numbers that were left over (not a clause number, not a
    unit-less count, ...) - the AI fallback looks at sentences that have them."""
    text = text or ""
    for m in list(_WORDNUM_RE.finditer(text))[::-1]:
        text = text[:m.start()] + str(_WORDNUM[m.group(1).lower()]) + text[m.end():]
    excl = _excluded(text)
    inx = lambda p: any(s <= p < e for s, e in excl)
    out, left = [], []
    consumed = 0
    for nm in _NUM_RE.finditer(text):
        s0 = nm.start("n")
        if s0 < consumed or inx(s0):
            continue
        q = _parse_number(text, nm, ctx, out[-1]["_end"] if out else 0, default_unit, default_dim)
        if q:
            out.append(q)
            consumed = q["_end"]
        else:
            left.append({"text": nm.group("n"), "pos": s0})
    # standalone tolerance with no value before it:  "tolerance shall be ± 2 mm"
    for tm in re.finditer(rf"(?<![\w.)])\s*(?:±)\s*(?P<t>{NUM})\s*(?P<tpct>%)?", text):
        if any(q["_start"] <= tm.start("t") < q["_end"] for q in out) or inx(tm.start("t")):
            continue
        um = _unit_at(text, tm.end()) if not tm.group("tpct") else None
        unit, dim = (("%", "pct") if tm.group("tpct") else _unit_with_qualifier(text, um) if um else (default_unit or "", default_dim or "other"))
        prev = max([q["_end"] for q in out if q["_end"] <= tm.start("t")] or [0])
        out.append({"name": _tol_name(text, tm.start("t"), dim, prev, ctx), "shape": "tol", "value": "", "value2": "", "tol": _num(tm.group("t")),
                    "unit": unit, "limit": None, "text": text[tm.start("t") - 1:um.end() if um else tm.end()].strip(), "_start": tm.start("t"),
                    "_end": (um.end() if um else tm.end()), "dim": dim})
    out.sort(key=lambda q: q["_start"])
    out = _merge_limits(out)
    left = [x for x in left if not any(q["_start"] <= x["pos"] < q["_end"] for q in out) and not _is_reference_number(text, x)]
    return out, left


def _is_reference_number(text, x):
    """A leftover number that is only a clause / table cross-reference or a counting word, not a quantity."""
    pos, n = x["pos"], x["text"]
    before = text[max(0, pos - 25):pos]
    if re.search(r"\d\.\d+\.\d", text[pos:pos + len(n) + 6]) or (n.count(".") >= 1 and re.search(r"\bin\s*$", before)):
        return True
    if _CLAUSE_CTX.search(before) and "." not in n and not re.match(r"\s*(?:[a-zA-Zµ%°])", text[pos + len(n):pos + len(n) + 2]):
        return True
    if re.search(r"\b(?:in|see|per|under|given\s+in|mentioned\s+in|specified\s+in|described\s+in|according\s+to)\s+\d", text[max(0, pos - 22):pos + 1]):
        return True
    return False


def _parse_number(text, nm, ctx, prev_end, default_unit, default_dim):
    start, pos = nm.start("n"), nm.end("n")
    val = _num(nm.group("n"))
    before = text[:start]
    if re.search(r"\bpH(?:\s+value)?(?:\s+(?:of|shall|should|must|is|be|at|between|to|in|the|[a-z]+ed))*\s*[:=]?\s*(?:(?:" + _MIN + "|" + _MAX + r")\s*)?(?:between\s+)?$", before):
        rm = re.compile(rf"\s*(?:to|-|–|and)\s*(?P<v2>{NUM})").match(text, pos)
        if rm:
            return {"name": "pH", "shape": "range", "value": val, "value2": _num(rm.group("v2")), "tol": "", "unit": "", "limit": None,
                    "text": text[max(0, start - 3):rm.end()], "_start": start, "_end": rm.end(), "dim": "ph"}
        return {"name": "pH", "shape": "single", "value": val, "value2": "", "tol": "", "unit": "", "limit": _LIMIT_MAP.get(_limit_before(text, start - 3) or "", None),
                "text": text[max(0, start - 3):pos], "_start": start, "_end": pos, "dim": "ph"}
    if before.rstrip().endswith("-") and re.search(r"(?:^|[\s(]|\bto\b|\bat\b)[-−–]\s*$", before) and not re.search(r"\d\s*[-−–]\s*$", before):
        val = "−" + val
    shape, val2, tol, unit, dim, end = "single", "", "", None, None, pos
    paren = bool(re.search(r"\(\s*$", before))
    pre_tol = bool(re.search(r"(?:±|\+\s*/\s*[-−–]|\+/-)\s*$", before))
    # unit directly behind the number?
    um = _unit_at(text, pos) if re.match(r"\s{0,1}\S", text[pos:pos + 2] or "") else None
    if um and text[pos:um.start()].strip() == "":
        unit, dim = _unit_with_qualifier(text, um)
        end = um.end()
    # tolerance
    tm = _TOL.match(text, end)
    am = None if tm else _TOL_ASYM.match(text, end)
    if tm:
        tol = "± " + _num(tm.group("t"))
        end = tm.end()
        u2 = None
        if not tm.group("tpct"):
            u2 = _unit_at(text, end) if re.match(r"\s{0,1}\S", text[end:end + 2] or "") else None
            if u2 and unit is None:
                unit, dim = _unit_with_qualifier(text, u2)
            if u2:
                end = u2.end()
        else:
            end = tm.end()
            if unit is None or unit == "%":
                unit, dim = "%", "pct"
            else:
                tol += " %"
        if paren and text[end:end + 1] == ")":
            end += 1
            u3 = _unit_at(text, end)
            if u3 and unit is None:
                unit, dim = _unit_with_qualifier(text, u3)
                end = u3.end()
    elif am:
        tol = f"+{_num(am.group('a'))}/−{_num(am.group('b'))}"
        end = am.end()
        u2 = _unit_at(text, end)
        if u2 and unit is None:
            unit, dim = _unit_with_qualifier(text, u2)
            end = u2.end()
    # range  "10 to 20 mm", "between 10 and 20 mm", "10-20 mm"
    if not tol:
        rm = re.compile(rf"\s*(?P<sep>to|and|[-–—])\s*(?P<v2>{NUM})").match(text, end)
        if rm:
            sep = rm.group("sep")
            btw = bool(re.search(r"\b(?:between|from)\s+$", before, re.I))
            ok = sep == "to" or (sep == "and" and btw) or (sep in "-–—" and unit is None)
            if ok:
                u2 = _unit_at(text, rm.end("v2")) if re.match(r"\s{0,1}\S", text[rm.end('v2'):rm.end('v2') + 2] or "") else None
                if u2 or unit or default_unit is not None:
                    shape, val2, end = "range", _num(rm.group("v2")), rm.end("v2")
                    if u2:
                        unit, dim = _unit_with_qualifier(text, u2)
                        end = u2.end()
    # list  "60, 80 and 100 mm"
    if shape == "single" and not tol and unit is None:
        vals, p = [val], end
        while True:
            lm = re.compile(rf"\s*(?:,|and|or|/)\s*(?P<v>{NUM})(?!\d|\.\d)").match(text, p)
            if not lm:
                break
            vals.append(_num(lm.group("v")))
            p = lm.end()
        u2 = _unit_at(text, p) if len(vals) > 1 and re.match(r"\s{0,1}\S", text[p:p + 2] or "") else None
        if u2:
            shape, val, unit, end = "list", ", ".join(vals), None, u2.end()
            unit, dim = _unit_with_qualifier(text, u2)
    # dimensions  "100 x 200 x 60 mm"
    if shape == "single" and not tol:
        dm = re.compile(rf"(?:\s*(?:×|x|X|\*)\s*{NUM})+").match(text, end)
        if dm:
            parts = [val] + [_num(x) for x in re.findall(NUM, dm.group(0))]
            u2 = _unit_at(text, dm.end())
            if u2 or unit or default_unit is not None:
                shape, val, end = "dims", " × ".join(parts), dm.end()
                if u2:
                    unit, dim = _unit_with_qualifier(text, u2)
                    end = u2.end()
    # no unit yet: a unit-less number inside a table cell, a count, or a unit given further on ("not less than 10 and not more than 20 mm")
    if unit is None:
        if default_unit is not None:
            unit, dim = default_unit, default_dim or "other"
        else:
            cm = _COUNT_RE.match(text, end)
            if cm and not (text[start - 1:start] in ".-" and False):
                unit, dim, end = "nos", "count", cm.end()
                name = "Number of " + cm.group(1).lower()
                lim = _LIMIT_MAP.get(_limit_before(text, start) or "", None)
                return {"name": name, "shape": shape, "value": val, "value2": val2, "tol": tol, "unit": unit, "limit": lim,
                        "text": text[max(0, start - 20):end].strip(), "_start": start, "_end": end, "dim": dim}
            bm = re.compile(rf"\s*(?:,|and|or|but)?\s*(?:(?:{_MIN}|{_MAX}|{_LT}|{_GT}|{_APPROX}|{_EQ})\s*)?(?:of\s+)?{NUM}\s*").match(text, end)
            if bm:
                u2 = _unit_at(text, bm.end())
                if u2:
                    unit, dim = _unit_with_qualifier(text, u2)
            if unit is None:
                return None
    if pre_tol and shape == "single" and not tol:
        name = _tol_name(text, start, dim or "other", max(prev_end, 0), ctx)
        return {"name": name, "shape": "tol", "value": "", "value2": "", "tol": "± " + val,
                "unit": unit, "limit": None, "text": text[max(0, start - 2):end].strip(), "_start": start, "_end": end, "dim": dim or "other"}
    lim = _limit_before(text, start)
    limit = _LIMIT_MAP.get(lim or "", None)
    la = _LIMIT_AFTER.match(text, end)
    if la:
        limit = limit or ("min" if la.group("min") else "max")
        end = la.end()
    prev = max(prev_end, 0)
    name = _name(text, start, end, dim or "other", prev, ctx)
    return {"name": name, "shape": shape, "value": val, "value2": val2, "tol": tol, "unit": unit, "limit": limit,
            "text": text[max(0, start - 28 if lim else start):end].strip(), "_start": start, "_end": end, "dim": dim or "other"}


def _merge_limits(qs):
    """'not less than 10 and not more than 20 mm' -> one range quantity."""
    out = []
    for q in qs:
        p = out[-1] if out else None
        if (p and p["shape"] == "single" and q["shape"] == "single" and p["unit"] == q["unit"] and {p["limit"], q["limit"]} == {"min", "max"}
                and p["name"] == q["name"] and q["_start"] - p["_end"] < 60):
            lo, hi = (p, q) if p["limit"] == "min" else (q, p)
            p.update(shape="range", value=lo["value"], value2=hi["value"], limit=None, _end=q["_end"], text=(p["text"] + " … " + q["text"]))
            continue
        out.append(q)
    return out


# ----------------------------------------------------------------------------- display
def format_value(q):
    unit = q.get("unit") or ""
    u = f" {unit}" if unit else ""
    tol = q.get("tol") or ""
    sh = q.get("shape") or "single"
    if sh == "tol":
        t = tol if tol.startswith(("±", "+")) else "± " + tol
        if t.endswith("%") and unit != "%":
            return t
        return f"{t}{u}"
    if sh == "range":
        body = f"{q['value']} – {q['value2']}{u}"
    else:
        if tol.endswith("%") and unit and unit != "%":
            body = f"{q['value']}{u} {tol}"
        else:
            body = f"{q['value']}{(' ' + tol) if tol else ''}{u}"
    lim = q.get("limit")
    if lim in ("min", "max"):
        body += (" " + ("minimum" if lim == "min" else "maximum")) if unit == "min" else " " + lim
    elif lim in ("<", ">", "≈"):
        body = f"{lim} " + body
    return body


def display(q):
    lead = (q.get("qualifier") + ": ") if q.get("qualifier") else ""
    return f"{lead}{q.get('name') or 'Value'} – {format_value(q)}"


def finish(q, source="rules"):
    """Public, serialisable quantity (internal span keys removed, display added)."""
    keep = ("name", "shape", "value", "value2", "tol", "unit", "limit", "qualifier", "text", "added_by")
    r = {k: q.get(k) for k in keep if q.get(k) not in (None,)}
    r.setdefault("shape", "single")
    r["source"] = q.get("source", source)
    r["display"] = display({**r})
    return r


def from_fields(f, source="user"):
    """Build a quantity from the editor's fields {name, value, value2, tol, unit, limit}."""
    f = {k: (v.strip() if isinstance(v, str) else v) for k, v in f.items()}
    shape = "range" if f.get("value2") else ("dims" if "×" in (f.get("value") or "") else "list" if "," in (f.get("value") or "") else
                                            "tol" if not f.get("value") and f.get("tol") else "single")
    tol = f.get("tol") or ""
    if tol and not tol.startswith(("±", "+")):
        tol = "± " + tol
    q = {"name": f.get("name") or "Value", "shape": shape, "value": f.get("value") or "", "value2": f.get("value2") or "", "tol": tol,
         "unit": f.get("unit") or "", "limit": f.get("limit") or None, "text": f.get("text") or "", "qualifier": f.get("qualifier") or ""}
    return finish({k: v for k, v in q.items() if v not in ("", None)} | {"name": q["name"], "shape": shape}, source)


# ----------------------------------------------------------------------------- rows and tables
_HDR_UNIT = re.compile(rf"(?:^|[\s,(\[/])(?P<u>{_ATOM_ALT})\s*[)\]]?\s*(?:\(\d+\))?\s*$", re.I)


def _clean_header(h):
    h = re.sub(r"\s+", " ", h or "").strip()
    h = re.sub(r"\s*\(\d+\)\s*$", "", h)
    return h


def _header_unit(h):
    """'Compressive strength, MPa, Min' / 'Thickness (mm)' -> (unit, dim, name, limit)"""
    h = _clean_header(h)
    limit = None
    unit = dim = None
    parts = [x.strip() for x in re.split(r",|;", h) if x.strip()]
    keep = []
    for x in reversed(parts):
        if re.fullmatch(r"(?:min(?:imum)?|max(?:imum)?)\.?", x, re.I):
            limit = "min" if x.lower().startswith("min") else "max"
            continue
        m = re.search(r"[(\[]\s*([^()\[\]]{1,16}?)\s*[)\]]\s*$", x)
        cand = m.group(1) if m else x
        um = _unit_at(cand, 0)
        if unit is None and um and um.end() == len(cand) and (m or len(parts) > 1) and (m or len(cand) > 1):
            unit, dim = _unit_with_qualifier(cand, um)
            x = x[:m.start()].strip() if m else ""
            if not x:
                continue
        keep.insert(0, x)
    name = " ".join(keep).strip() or h
    words_ = name.split()
    if len(words_) > 1:
        name = " ".join(w for w in words_ if not (len(w) <= 2 and w.isalpha() and w != "pH" and w.lower() not in ("of", "in", "on", "to", "at"))) or name
    if unit is None and not re.search(r"[<>≤≥]|\b\d+\s*(?:to|and|-)\s*\d+", name):
        tm = re.search(r"\s(\S{2,6})$", name)
        if tm and tm.group(1).lower() not in ("min", "max", "age", "day", "days") and not tm.group(1).islower() or (tm and tm.group(1) in ("mm", "cm", "kg", "mg", "kN", "mL", "ml")):
            um = _unit_at(tm.group(1), 0)
            if um and um.end() == len(tm.group(1)):
                unit, dim = _unit_with_qualifier(tm.group(1), um)
                name = name[:tm.start()].strip(" ,")
    m = re.search(r"\b(?:in|expressed in)\s+(?P<u>\S{1,10})$", name, re.I)
    if unit is None and m:
        um = _unit_at(m.group("u"), 0)
        if um:
            unit, dim = _unit_with_qualifier(m.group("u"), um)
            name = name[:m.start()].strip(" ,")
    if re.search(r"\bmin(?:imum)?\b", name, re.I) and not limit:
        limit = "min"
        name = re.sub(r"\bmin(?:imum)?\b\.?", "", name, flags=re.I).strip(" ,")
    elif re.search(r"\bmax(?:imum)?\b", name, re.I) and not limit:
        limit = "max"
        name = re.sub(r"\bmax(?:imum)?\b\.?", "", name, flags=re.I).strip(" ,")
    return unit, dim, name, limit


_GENERIC_COL = re.compile(r"^(?:requirement|value|values|limit|limits|specified|specification|characteristic|remarks?)$", re.I)
_NUMERIC_CELL = re.compile(r"^[\s±+\-−–≥≤<>~≈\d.,/]+(?:\s*(?:to|and)\s*[\d.,]+)?(?:\s*%)?$")


def _row_label(row):
    for ci, c in enumerate(row):
        c = (c or "").strip()
        if c and re.search(r"[A-Za-z]", c) and not re.fullmatch(r"(?:[ivx]+|[a-z]|\d+)\)\.?", c, re.I):
            return ci, re.sub(r"^\(?(?:[ivx]+|[a-z]|\d+)\)\s+", "", c)
    return -1, ""


def _cell_value(cell):
    cell = re.sub(r"\(\s*see[^)]*\)|,?\s*see\s+notes?[^,;]*", "", cell, flags=re.I).strip(" ,;")
    cell = re.sub(r"\s*\(\s*\d+\s*\)\s*$", "", cell)           # "4 (16)" keeps the first number
    return cell if cell and _NUMERIC_CELL.match(cell) else None


def table_quantities(content):
    """Numbers in a table, named from the column header (unit from "(MPa)" / ", mm" in it) or from the row label
    ("Width, W, mm") and qualified by the row / column."""
    rows = [r for r in (content.get("rows") or []) if any((c or "").strip() for c in r)]
    out = []
    enum = lambda r: all(re.fullmatch(r"\(?\d{1,2}\)?|", (c or "").strip()) for c in r) and any((c or "").strip() for c in r)
    if len(rows) >= 2:
        hdr, body = rows[0], [r for r in rows[1:] if not enum(r)]
        heads = []
        for h in hdr:
            u, d, nm, limit = _header_unit(h)
            nm = re.sub(r"\s*\(\d+\)\s*$", "", nm).strip()
            heads.append({"name": _tc(nm) if nm else "Value", "unit": u, "dim": d, "limit": limit, "raw": _clean_header(h)})
        parent = None
        for row in body:
            lci, label = _row_label(row)
            if not label and row and (row[0] or "").strip() and re.search(r"\b(?:grade|type|class|designation|category|variant|model|size)\b", hdr[0] or "", re.I):
                lci, label = 0, f"{re.sub(r'[^A-Za-z ]', '', hdr[0]).strip()} {row[0].strip()}"          # 'Grade | min strength' rows: the grade is the qualifier
            sub = bool(re.match(r"^[a-z]\)\s", (row[lci] if lci >= 0 else "").strip()))
            lab_u = lab_d = lab_name = lab_lim = None
            if label and not sub:
                lab_u, lab_d, lab_name, lab_lim = _header_unit(label.rstrip(":"))
                lab_name = lab_name.strip(" :")
            numeric_cells = [ci for ci, c in enumerate(row) if ci != lci and _cell_value((c or "").strip())]
            if label and not sub:
                parent = {"u": lab_u, "d": lab_d, "name": lab_name, "lim": lab_lim} if (lab_u or label.rstrip().endswith(":")) else None
            ctx = parent if (sub or (parent and not numeric_cells)) else (
                {"u": lab_u, "d": lab_d, "name": lab_name, "lim": lab_lim} if lab_u else None)
            if sub and parent is None:
                ctx = None
            for ci in numeric_cells:
                if ci >= len(heads):
                    continue
                h = heads[ci]
                val = _cell_value(row[ci].strip())
                unit, dim = h["unit"], h["dim"]
                name, limit, qual = h["name"], h["limit"], []
                if not unit and ctx and ctx["u"]:
                    unit, dim, name, limit = ctx["u"], ctx["d"], _tc(ctx["name"] or "Value"), ctx["lim"]
                    if not _GENERIC_COL.match(h["name"]) and len(numeric_cells) > 1:
                        qual.append(h["raw"])
                elif not unit:
                    continue
                if label and (sub or (ctx is None or ctx["u"] is None)) and ci != lci:
                    qual.insert(0, label if len(label) <= 40 else label[:37] + "…")
                elif not ctx and label:
                    qual.insert(0, label if len(label) <= 40 else label[:37] + "…")
                qs, _ = extract_quantities(val, default_unit=unit, default_dim=dim)
                for q in qs:
                    q = dict(q)
                    q["name"] = name
                    q["limit"] = q.get("limit") or limit
                    q["qualifier"] = ": ".join(x for x in qual if x)
                    q["text"] = val
                    out.append(finish(q))
    for note in content.get("notes") or []:
        qs, _ = extract_quantities(note.get("text", ""))
        for q in qs:
            q = dict(q)
            q["qualifier"] = note.get("label") or "Note"
            out.append(finish(q))
    return out[:400]


def visible_text(row):
    """Current text of a sentence row and, per character, the amendment that added it (or None)."""
    text, owner = "", []
    for s in row.get("segments", []):
        if s.get("deleted_by"):
            continue
        text += s["text"]
        owner.extend([s.get("added_by")] * len(s["text"]))
    return text, owner


def objectify_row(row, provider=None, use_ai=False):
    """-> {"quantities": [...], "uncertain": bool, "source": "rules"|"ai"}"""
    if row["type"] == "sentence":
        text, owner = visible_text(row)
        if not text.strip():
            return {"quantities": [], "uncertain": False, "source": "rules"}
        qs, left = extract_quantities(text, ctx=row.get("lead_in", ""))
        res = []
        for q in qs:
            q["added_by"] = owner[q["_start"]] if q["_start"] < len(owner) else None
            res.append(finish(q))
        source = "rules"
        if left and use_ai and provider is not None and hasattr(provider, "objectify"):
            try:
                ai = provider.objectify(text, row.get("lead_in", ""))
            except Exception:
                ai = None
            if ai is not None:
                res = [from_fields(a, source="ai") for a in ai]
                left, source = [], "ai"
        needs = bool(left) and bool(re.search(r"\b(?:shall|should|must|may|not\s+(?:be|less|more|exceed)|at\s+least|maximum|minimum)\b", text, re.I)) \
            and not re.match(r"\[\d+\]$", str(row.get("clause_no", "")))
        if not needs:
            left = []
        return {"quantities": res, "uncertain": bool(left), "source": source}
    if row["type"] == "table":
        cur = [v for v in row.get("versions", []) if v["deleted_by"] is None]
        if not cur:
            return {"quantities": [], "uncertain": False, "source": "rules"}
        return {"quantities": table_quantities(cur[-1]["content"]), "uncertain": False, "source": "rules"}
    return {"quantities": [], "uncertain": False, "source": "rules"}


def objectify_doc(doc, provider=None, use_ai=False, keep=None):
    """Run over a stage document. `keep` = previous results whose user-edited rows must survive. -> {uid: result}"""
    keep = keep or {}
    res = {}
    cache = {}                                   # a table is repeated under every sentence that cites it: do it once
    for row in doc["rows"]:
        if row["type"] not in ("sentence", "table"):
            continue
        k = keep.get(row["uid"])
        if k and k.get("edited"):
            res[row["uid"]] = k
            continue
        if row["type"] == "table":
            key = (row["label"], row.get("origin_std"), repr(row["versions"][-1]["content"].get("rows"))[:2000])
            if key in cache:
                res[row["uid"]] = cache[key]
                continue
            res[row["uid"]] = cache[key] = objectify_row(row)
        else:
            res[row["uid"]] = objectify_row(row, provider, use_ai)
    return res


def summarise(results, doc):
    n_rows = sum(1 for r in doc["rows"] if r["type"] in ("sentence", "table"))
    with_q = sum(1 for v in results.values() if v["quantities"])
    return {"rows": n_rows, "with_quantities": with_q, "quantities": sum(len(v["quantities"]) for v in results.values()),
            "uncertain": sum(1 for v in results.values() if v.get("uncertain")), "edited": sum(1 for v in results.values() if v.get("edited"))}
