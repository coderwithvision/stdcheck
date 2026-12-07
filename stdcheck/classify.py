"""Evaluation B - what kind of statement is each row?

Every sentence / table / figure / heading of a processed document gets one category from a closed list (so the list
is mutually exclusive and exhaustive), a confidence, the cue words that decided it, and - when two categories are
close - a second category.  The reading is rule-based and uses the wording of the clause AND the headings above it
(a sentence under "Sampling" is read differently from the same words under "Method of test").  Rows the rules are
unsure of can be given to an AI provider (`provider.classify`), and any row can be set by hand; hand-set rows
survive a re-run.

Categories
  asked for      qualitative, quantitative, testing, manufacturing, optional, definition, scope, informative
  added          reference   (conformity by reference: "shall conform to IS 1489")
                 marking     (marking, labelling, packing, supply, documents to be furnished)
                 sampling    (sampling, lots, acceptance / rejection, retest - how conformity of a lot is judged)
                 heading     (structure only, nothing to check)
                 applicability  ("Clause 12 of the general standard applies, except as follows:" - how to read the document)
                 verification   ("Compliance is checked by inspection of the RISK MANAGEMENT FILE" - how conformity is verified)

There is no "unclear" category: a row the rules cannot read is put under the nearest category (informative when nothing
fits) and flagged `review` so that it shows up in the "check" list.

Audit
  Every category also says how the clause is audited: desktop (documents, records, test reports), physical (the
  product, the factory, the line), both, or none (no compliance evaluation).  Tests are done by the laboratory and reported, so
  they are desktop; physical audit is for what a laboratory cannot see (manufacturing process, marking / packing).  Marking rows
  are refined per row from their wording.
"""
import re

CATEGORIES = [
    # key, label, group (used by the test-report evaluation), needs_evaluation, short help
    ("qualitative", "Qualitative Requirement", "Requirement", True, "A condition that is judged, not measured: no defects, free from cracks, smooth finish."),
    ("quantitative", "Quantitative Requirement", "Requirement", True, "A measurable limit the product must meet: at least 510 MPa, not more than 5 percent."),
    ("reference", "Requirement by Reference", "Requirement", True, "The product or material must conform to another standard: 'shall conform to IS 1489 (Part 1)'."),
    ("marking", "Marking, Packaging & Supply", "Requirement", True, "Marking, labelling, packing, delivery, documents to be supplied."),
    ("sampling", "Sampling & Acceptance Criteria", "Conformity procedure", False, "How samples are drawn and how a lot is accepted, rejected or retested."),
    ("testing", "Testing Process", "Test method", False, "How a test is carried out: conditioning, apparatus, procedure, calculation of results."),
    ("manufacturing", "Manufacturing Process", "Manufacturing", True, "How the product is made: heat treatment, curing, welding, galvanizing, raw material route."),
    ("optional", "Suggestion / Optional", "Not mandatory", False, "May, should, recommended, preferred, as agreed, optional - without any mandatory term."),
    ("definition", "Definition", "Informative", False, "Explains what a term means."),
    ("scope", "Scope / Exclusions", "Informative", False, "What the standard covers, applies to or leaves out."),
    ("informative", "Informative", "Informative", False, "Notes, examples, explanations, lists of referred standards: no compliance to evaluate."),
    ("heading", "Heading", "Structure", False, "Clause or annex title."),
    ("verification", "Compliance Check Instruction", "Test method", True, "Says how compliance with a requirement is checked: 'Compliance is checked by inspection of the risk management file / by the test of ...'."),
    ("listing", "Contents / Index / Bibliography Entry", "Informative", False, "Table-of-contents or index lines, bibliography and literature entries, lists of authors: nothing to comply with."),
    ("applicability", "Applicability / Modification Instruction", "Structure", False, "How this document relates to another one: 'Clause 12 of the general standard applies, except as follows', 'Replacement:', 'Addition:'."),
]
CAT_ORDER = [c[0] for c in CATEGORIES]
# audit: where the compliance is looked at.  desktop = documents / records / test reports, physical = the product or the
# factory, both = either, none = nothing to evaluate for compliance.
# A test is always carried out by the laboratory and reported in the test report, so reading it is a desktop audit; physical
# audit is left for what a laboratory cannot see: the manufacturing process and the marking / packing of the product.
AUDIT_OF = {"qualitative": "desktop", "quantitative": "desktop", "reference": "desktop", "verification": "desktop", "marking": "both", "manufacturing": "physical"}
AUDIT_LABEL = {"desktop": "Desktop", "physical": "Physical", "both": "Desktop + physical", "none": "No evaluation"}
# categories for which a piece of test equipment may be needed to verify the compliance (equipment.py decides per row)
EQUIPMENT_CATS = ("qualitative", "quantitative", "reference", "marking", "testing", "manufacturing", "verification")
CAT = {c[0]: {"key": c[0], "label": c[1], "group": c[2], "needs_evaluation": c[3], "help": c[4],
              "audit": AUDIT_OF.get(c[0], "none"), "equipment": c[0] in EQUIPMENT_CATS} for c in CATEGORIES}

_I = re.I


def _rx(p):
    return re.compile(p, _I)


MAND = _rx(r"\b(?:shall|must|is\s+required|are\s+required|is\s+to\s+be|are\s+to\s+be|will\s+be|have\s+to|has\s+to|is\s+mandatory)\b")
OPT = _rx(r"\b(?:may|should|recommended?|recommendation|preferred|preferably|prefer|as\s+agreed|agreed\s+(?:to\s+)?(?:between|upon|by)|by\s+agreement|"
          r"optional(?:ly)?|desirable|if\s+(?:so\s+)?desired|if\s+(?:so\s+)?required|can\s+be|could|advisable|permitted|permissible|at\s+the\s+(?:discretion|option)|encouraged)\b")

# --------------------------------------------------------------------------- cue lists: (regex, weight, reason)
SCOPE_CUES = [
    (_rx(r"\bthis\s+(?:part|section|standard|specification|code|document|annex)\s+(?:covers|specifies|prescribes|applies|deals|lays\s+down|gives|establishes|provides|describes|does\s+not|is\s+(?:not\s+)?(?:applicable|intended|meant))"), 9, "'this standard covers / applies'"),
    (_rx(r"\b(?:does|do)\s+not\s+(?:cover|apply|include)\b|\bnot\s+applicable\s+to\b|\bexcluded?\b|\bexcluding\b|\bexclusions?\b|\bshall\s+not\s+apply\b"), 6, "exclusion wording"),
    (_rx(r"\b(?:intended|meant)\s+for\b|\bapplies\s+to\b|\bapplicable\s+to\b"), 3, "applicability wording"),
]
DEF_CUES = [
    (_rx(r"\b(?:is|are)\s+(?:defined|understood|taken)\s+as\b|\bshall\s+mean\b|\bmeans\b|\bhereinafter\b|\bis\s+(?:called|termed|known\s+as)\b|\brefers?\s+to\b"), 9, "'is defined as / means'"),
    (_rx(r"\bfor\s+the\s+purpose[s]?\s+of\s+this\s+(?:standard|specification|part|code)\b|\bthe\s+following\s+(?:definitions|terms)\b|\bdefinitions?\s+given\s+in\b"), 7, "'for the purpose of this standard'"),
    (_rx(r"^\s*[A-Za-z][\w \-/()]{2,50}\s+[—–-]\s+(?:the|a|an)\s+\w+"), 4, "term - description layout"),
]
INFO_CUES = [
    (_rx(r"\bfor\s+example\b|\be\.g\.|\bi\.e\.|\bfor\s+guidance\b|\bfor\s+information\b|\billustrat\w+|\btypical(?:ly)?\b|\bgenerally\b|\busually\b|\bnormally\b|\bcommonly\b|\bin\s+general\b"), 4, "explanatory wording"),
    (_rx(r"\bthe\s+following\s+standards\s+contain\b|\bhas\s+been\s+(?:prepared|adopted|approved|revised|reaffirmed)\b|\bcommittee\b|\bforeword\b|\bis\s+(?:given|shown|listed)\s+in\s+(?:annex|table|fig)"), 5, "background / pointer"),
]
TEST_CUES = [
    (_rx(r"\bshall\s+be\s+(?:tested|determined|measured|conditioned|calculated|weighed|evaluated|assessed|examined|checked|ascertained|verified|carried\s+out|performed|conducted|applied|immersed|reported|expressed|recorded|dried|cooled|heated)\b"), 5, "'shall be tested / determined / conditioned'"),
    (_rx(r"\b(?:test\s+method|method\s+of\s+test|test\s+procedure|test\s+apparatus|apparatus|procedure|reagents?|titrat\w+|crucible|burette|oven|desiccator|balance|vernier|micrometer|callipers?|calipers?|testing\s+machine|gauge)\b"), 3, "test equipment / procedure"),
    (_rx(r"\b(?:specimens?|test\s+pieces?|test\s+samples?|test\s+portion|test\s+specimen|sample)\b"), 2, "specimen / sample"),
    (_rx(r"\b(?:conditioned|conditioning|calibrat\w+|determination|rate\s+of\s+loading|load\s+(?:shall\s+be\s+)?applied|gauge\s+length|results?\s+shall|calculat\w+|expressed\s+as|tested|testing|tests?)\b"), 2, "testing words"),
    (_rx(r"\b(?:in\s+accordance\s+with|as\s+per|as\s+described\s+in|by\s+the\s+method\s+given\s+in)\s+(?:IS|ISO|IEC|ASTM|BS|Annex|Appendix)\b"), 1, "test method reference"),
    (_rx(r"\b(?:kept|held|maintained|stored|soaked|immersed|exposed)\s+(?:for|at|in|under)\b"), 1, "conditioning step"),
    (_rx(r"^\W*(?:the\s+|each\s+|all\s+|these\s+|such\s+)?(?:test\s+)?(?:specimens?|samples?|test\s+pieces?)\b[^.;]{0,40}\bshall\b"), 3, "the specimen / sample is the subject"),
]
MANU_CUES = [
    (_rx(r"\b(?:heat[- ]treat\w*|annealed|normali[sz]ed|quenched|tempered|hardened|case[- ]hardened|stress[- ]relieved|galvani[sz]\w*|forged|rolled|cold[- ]drawn|cold[- ]worked|welded|brazed|sintered|vulcani[sz]\w*|moulded|molded|extruded|pickled|calcin\w+|clinker\w*|burn(?:t|ing)|sheared|stamped|machined)\b"), 5, "manufacturing operation"),
    (_rx(r"\b(?:manufactur(?:e|ed|es|ing)|produced|production|fabricat\w+|processed|processing|cast|drawn|cured|ground|grinding|blended|blending|mixing|mixed|compacted|made\s+(?:from|of|by|with|out)|prepared\s+from|coated|painted|finished|raw\s+materials?|process\s+of)\b"), 3, "manufacturing words"),
    (_rx(r"\bshall\s+be\s+(?:made|manufactured|produced|fabricated|processed|formed|constructed|built|obtained|derived|cast|drawn|rolled|cured|finished|supplied\s+in\s+the\s+\w+\s+condition)\b"), 3, "'shall be made / manufactured'"),
]
QUAL_CUES = [
    (_rx(r"\bfree\s+(?:from|of)\b(?!\s+(?:charge|cost))|\bno\s+(?:visible\s+|surface\s+|apparent\s+)?(?:\w+\s+)?(?:defects?|cracks?|flaws?|lumps?|damage|blisters?|burrs?|rust|scale|pits?|laps?|seams?)\b|\bwithout\s+(?:any\s+)?\w+"), 5, "'free from / no defects'"),
    (_rx(r"\bshall\s+not\s+(?:have|show|exhibit|contain|be\s+(?:visible|damaged|contaminated|affected))\b|\bshall\s+(?:have|show)\s+no\b"), 4, "'shall not show / have no'"),
    (_rx(r"\b(?:smooth|uniform|clean|neat|sound|intact|undamaged|workmanlike|workmanship|appearance|finish|colour|color|odour|odor|visible(?:ly)?|visual(?:ly)?|suitable|satisfactory|adequate|properly|good\s+(?:quality|condition|finish)|non[- ]?toxic|durable|resistant\s+to)\b"), 3, "appearance / quality wording"),
]
LIMIT = _rx(r"\b(?:at\s+least|not\s+less\s+than|not\s+more\s+than|not\s+greater\s+than|not\s+exceed(?:ing)?|shall\s+exceed|(?:greater|less|more|lower|higher|smaller|larger)\s+than|minimum|maximum|min\.?|max\.?|up\s*to|upto|within|between\s+[\d.]+|equal\s+to|not\s+(?:below|above|over|under)|at\s+most|from\s+[\d.]+\s+to\s+[\d.]+|limit)\b")
WEAK_LIMIT = _rx(r"\bper\s*cent\b|\bpercent\b|%|[\u00b1]|\+\s*/?\s*-|\+-")
NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?(?![\w.]*\s*[:)])")
REF_CUES = [
    (_rx(r"\b(?:conform(?:s|ing)?|compl(?:y|ies|ying)|confirm(?:s|ing)?)\s+(?:to|with)\s+(?:the\s+(?:requirements|provisions|specifications?)\s+of\s+)?(?:IS|ISO|IEC|ASTM|BS|EN|DIN|JIS)\b|\bshall\s+(?:be\s+)?(?:of\s+)?(?:grade|type|class)?\s*\w*\s*conforming\s+to\b|\bconforming\s+to\s+(?:IS|ISO|IEC|ASTM|BS|EN)\b"), 6, "'shall conform to IS ...'"),
]
MARK_CUES = [
    (_rx(r"\b(?:marked|marking|certificates?|furnish(?:ed)?|labell?ed|labell?ing|label|stamped|embossed|engraved|printed\s+(?:on|with)|legible|indelible|identification|identified|nameplate|name\s+plate|BIS\s+(?:certification\s+)?mark|ISI\s+mark|standard\s+mark|certification\s+mark|batch\s+(?:no|number)|date\s+of\s+manufacture|manufacturer'?s\s+(?:name|identification|trade))\b"), 6, "marking / labelling"),
    (_rx(r"\b(?:packed|packing|packaged|packaging|pack(?:s)?\b|wrapped|wrapping|bundle[sd]?|coils?\s+shall\s+be\s+supplied|supplied|supply|delivered|delivery|despatch|dispatch|consignment|transport\w*|ordering|purchaser\s+shall\s+(?:state|specify|furnish)|information\s+to\s+be\s+(?:supplied|given)|test\s+certificate|manufacturer'?s\s+certificate|declaration|invoice|net\s+mass|storage|stored\s+(?:in|at|under|on)|instructions?\s+for\s+use|accompanying\s+documents?|technical\s+description|user\s+manual|operating\s+manual)\b"), 4, "packing / supply / documents"),
]
SAMP_CUES = [
    (_rx(r"\bsamples?\s+(?:shall\s+be\s+|are\s+|is\s+)?(?:taken|packed|stored|drawn|collected|dispatched|sealed|labell?ed)\b"), 4, "handling of samples"),
    (_rx(r"\b(?:sampling|sample\s+size|number\s+of\s+(?:samples|specimens|test\s+pieces|tests)|lots?|batch(?:es)?|consignment|selected\s+at\s+random|random(?:ly)?|drawn|acceptance|accepted|rejected|rejection|reject|re-?tests?|re-?testing|conformity|criteria\s+for|deemed\s+to\s+(?:conform|satisfy|comply)|considered\s+(?:as\s+)?(?:conforming|satisfying|to\s+(?:conform|satisfy|comply))|inspection|defectives?|acceptance\s+number|scale\s+of\s+sampling|representative\s+sample)\b"), 4, "sampling / acceptance wording"),
]
STRUCT_CTX = {
    "scope": _rx(r"\bscope\b|field\s+of\s+application|\bapplication\b"),
    "definition": _rx(r"\bterminolog\w*|\bdefinitions?\b|\bsymbols?\b|abbreviations?|notations?"),
    "reference": _rx(r"\breferences?\b|referred\s+(?:indian\s+)?standards?|normative|bibliograph\w*|\bcommittee\b|\bforeword\b|\backnowledg"),
    "testing": _rx(r"\bmethods?\s+of\s+(?:test|sampling|analysis|determination)|\btest(?:s|ing)?\b|\bapparatus\b|\bprocedure\b|\bdetermination\b|\banalysis\b|\bcalculation\b|\bpreparation\s+of\b"),
    "sampling": _rx(r"\bsampling\b|\bcriteria\s+for\s+conformity\b|\bconformity\b|\bacceptance\b|\binspection\b|\blot\b"),
    "marking": _rx(r"\bmarking\b|\blabell?ing\b|\bpack(?:ing|aging)\b|\bsupply\b|\bdelivery\b|\bordering\b|\bstorage\b|\bdespatch\b"),
    "manufacturing": _rx(r"\bmanufactur\w+|\bprocess\w*\b|\bproduction\b|\bheat\s+treatment\b|\braw\s+materials?\b|\bfabrication\b|\bworkmanship\b"),
    "requirement": _rx(r"\brequirements?\b|\bphysical\b|\bchemical\b|\bmechanical\b|\bdimensions?\b|\bproperties\b|\bperformance\b|\bcomposition\b|\bmaterials?\b|\bquality\b"),
}
LISTING_RX = _rx(r"\.{5,}|(?:\s\.){5,}|^\W*[A-Z][A-Za-z'\u2019\-]+(?:\s[A-Za-z'\u2019\-]+)?,\s+[A-Z]{1,3}\.?(?:[,;\s]+[A-Z][A-Za-z'\-]+,\s+[A-Z]{1,3}\.?)*[.,]?\s*$|^\W*(?:IEC|ISO|IS|BS|EN|ASTM)\s*\d{2,6}(?:-\d+)?\s*:\s*(?:19|20)\d{2},\s*\d[\d.]*\s+[A-Z]")
IMPER = _rx(r"^\W*(?:\([a-z0-9]+\)\s*)?(?:provide|state|indicate|display|include|record|report|specify|declare|give|identify|list|supply|furnish|mix|degas|place|immerse|measure|weigh|heat|cool|connect|fill|adjust|ensure|use|repeat|determine|calculate|allow|take|add|dissolve|dilute|stir|filter|wash|dry|set|select|position|mount|switch|turn|operate|apply|rinse|prepare|obtain|note|read)\b")
VERIF_RX = _rx(r"(?:^|[:;.]\s+)\W*(?:compliance(?:\s+with\s+[\w.\s()\-/]{1,90}?)?|determination\s+of\s+compliance)\s+(?:is|are|shall\s+be|may\s+be|can\s+be|will\s+be)\s+(?:checked|verified|determined|tested|confirmed|demonstrated|assessed|based\s+upon)\b|^\W*(?:conformity|conformance)\s+(?:is|shall\s+be)\s+(?:checked|verified)\b|^\W*check\s+compliance\s+by\b")
APPLIC_LEAD = _rx(r"^\W*(?:addition|additional\s+(?:clause|subclause)|replacement|amendment|modification|deletion|substitution)s?\s*[:\u2014\u2013-]\s*")
APPLIC_RX = _rx(r"\b(?:clauses?|sub-?clauses?|sections?|annex|annexes|tables?)\s+[\w.\-]+(?:\s+(?:and|to|-)\s+[\w.\-]+)?\s+of\s+the\s+(?:general|collateral|IEC|ISO|parent|base|master)\b[^.]{0,60}\b(?:appl(?:y|ies)|is\s+(?:replaced|deleted|added|amended|modified))\b|"
                r"\bexcept\s+as\s+follows\b|\b(?:appl(?:y|ies)\s*,?\s*except\b|applies\s+as\s+(?:modified|amended|supplemented))|\b(?:is|are)\s+(?:replaced|deleted|amended|supplemented|modified)\s+(?:by|with|as\s+follows)\b|"
                r"\bthe\s+following\s+(?:is|are)\s+(?:added|inserted|substituted)\b|\bthe\s+changes\s+to\s+the\s+text\b|\bnumbering\s+of\s+(?:sections|clauses)")
DOC_RX = _rx(r"\b(?:documents?|documentation|records?|file|certificates?|declarations?|manual|instructions?\s+for\s+use|accompanying\s+documents?|technical\s+description|reports?|invoice|drawings?|data\s*sheets?|specification)\b")
PHYS_RX = _rx(r"\b(?:marked|marking\s+on|legible|indelible|labell?ed\s+on|engraved|embossed|stamped|printed\s+on|packed\s+in|packing|wrapped|stored|outside|surface|housing|enclosure|container|bag|carton|pack(?:s|age)?|nameplate|name\s+plate|on\s+the\s+(?:equipment|product|probe|device|assembly|transducer|front|rear|label))\b")
PROVIDE_RX = _rx(r"\b(?:provided|supplied|furnished|included|stated|state|declared?|declaration|describ\w+|description|list(?:ed)?|information|instructions?|guidance|statements?|indicat\w+|specif\w+|explain\w*|inform\w*|warnings?)\b")
REF_ENTRY = re.compile(r"^\s*(?:IS|ISO|IEC|BS|ASTM|EN|DIN|JIS)?\s*\d{2,6}(?:\s*\(\s*Part[^)]*\))?\s*:\s*(?:19|20)\d{2}\b")
NOTE_START = re.compile(r"^\s*(?:NOTE|NOTES|EXAMPLE|EXAMPLES|REMARK)\b", re.I)


# --------------------------------------------------------------------------- helpers
# --------------------------------------------------------------------------- documents a requirement refers to
DOC_KINDS = [
    # key, label, regex
    ("risk_management_file", "Risk Management File", _rx(r"risk\s+management\s+(?:file|process|results?|documentation|report)|results\s+of\s+the\s+risk\s+(?:analysis|management)")),
    ("usability_file", "Usability Engineering File", _rx(r"usability\s+engineering\s+file|usability\s+(?:file|validation)")),
    ("technical_file", "Technical File", _rx(r"technical\s+(?:file|documentation)|design\s+(?:file|documentation)")),
    ("accompanying_documents", "Accompanying Documents (instructions for use / manual)", _rx(r"accompanying\s+documents?|instructions?\s+for\s+use|user\s+manual|operating\s+manual|technical\s+description")),
    ("software_file", "Software documentation", _rx(r"software\s+(?:validation|life[- ]?cycle|documentation|development\s+plan|requirements\s+specification)")),
    ("declaration", "Manufacturer's declaration", _rx(r"manufacturer'?s?\s+declaration|declaration\s+(?:of|from|by)\b|\bdeclar(?:e|ed|es|ing|ation)\b|manufacturer\s+claims?\b")),
    ("specification", "Product specification", _rx(r"specified\s+by\s+the\s+manufacturer|manufacturer'?s?\s+specification|product\s+specification|data\s*sheet|rated\s+(?:voltage|current|power|frequency|load|supply)|intended\s+use\b|stated\s+by\s+the\s+manufacturer")),
]
DOC_LABEL = {k: l for k, l, _ in DOC_KINDS}
DOC_LABEL["test_report"] = "Test report"
DOC_LABEL["other"] = "Other document"
STRICT_DECLARATION = _rx(r"manufacturer'?s?\s+declaration|declaration\s+of\s+conformity|declaration\s+(?:from|by)\b")
DOC_CATEGORIES = ("qualitative", "quantitative", "reference", "marking", "manufacturing", "verification")


def documents_needed(text, category=None):
    """Keys of the documents a requirement points to (risk management file, accompanying documents, declaration, specification ...), in order.

    A requirement "declared in the ACCOMPANYING DOCUMENTS" needs those documents, not a separate declaration; a plain 'declared' or
    'specified by the manufacturer' needs the declaration / specification."""
    if category is not None and category not in DOC_CATEGORIES:
        return []
    found = [k for k, _, rx in DOC_KINDS if rx.search(text or "")]
    specific = [k for k in found if k not in ("declaration", "specification")]
    if specific:
        if "declaration" in found and not STRICT_DECLARATION.search(text or ""):
            found.remove("declaration")
        if "specification" in found and not re.search(r"product\s+specification|manufacturer'?s?\s+specification", text or "", _I):
            found.remove("specification")
    return found


def row_text(row):
    return "".join(s["text"] for s in row.get("segments", []) if not s.get("deleted_by"))


def heading_context(rows):
    """{uid: lower-case titles of the headings above the row (nearest last)} - clause headings by clause key, annex titles by order."""
    titles = {}
    for r in rows:
        if r["type"] == "heading":
            t = row_text(r)
            if t.strip():
                titles[r["key"]] = t
    out = {}
    last_annex = ""
    for r in rows:
        k = str(r.get("key") or "")
        if r["type"] == "heading" and re.match(r"^[A-Z]$|^annex", k, re.I):
            last_annex = row_text(r)
        chain, parts = [], re.split(r"(?<=[.\-])", k) if k else []
        pref = ""
        for seg in re.split(r"([.\-])", k):
            pref += seg
            if pref in titles:
                chain.append(titles[pref])
        if re.match(r"^[A-Z](?:[.\-]|$)", k) and last_annex and last_annex not in chain:
            chain.insert(0, last_annex)
        out[r["uid"]] = " | ".join(chain).lower()
    return out


def _score_cues(text, cues, bucket, reasons, cap=None):
    total = 0
    for rx, w, why in cues:
        n = len(rx.findall(text))
        if n:
            total += w if cap is None else min(w * (1 + 0.5 * (n - 1)), w * 2)
            reasons[bucket].append(why)
    return total


def _quantity_signals(text):
    """-> (a limit word with a number, has numbers, a tolerance / percent sign with a number)."""
    stripped = re.sub(r"\b(?:IS|ISO|IEC|BS|ASTM)\s*\d+(?:\s*\(\s*Part[^)]*\))?(?:\s*:\s*\d{4})?", " ", text)
    stripped = re.sub(r"\b(?:clause|clauses|table|tables|fig\.?|figure|annex|para)\s*[A-Z]?[\d.\-]+", " ", stripped, flags=re.I)
    has_num = bool(NUMBER.search(stripped))
    return bool(LIMIT.search(stripped)) and has_num, has_num, bool(WEAK_LIMIT.search(stripped)) and has_num


def classify_text(text, ctx="", kind="clause", lead_in=""):
    """Rule-based reading of one sentence -> result dict (see module doc)."""
    full = (lead_in + " " + text).strip() if lead_in and kind == "list" else text.strip()
    if not full:
        return _result("informative", "low", ["no text: check the printed page"])
    if re.search(r"[\^\u00b9\u2070\u2074-\u2079]", full) and len(re.findall(r"[\^\u00b9\u2070\u2074-\u2079]", full)) >= 3:
        return _result("informative", "low", ["garbled scan text (stray ^ / superscript marks): check the printed page"])
    # "Replacement: ..." / "Addition: ..." only say how the text relates to the general standard: read what follows
    lead = APPLIC_LEAD.match(full)
    if lead:
        rest = full[lead.end():].strip()
        if not rest:
            return _result("applicability", "high", ["modification keyword only"])
        full = rest
    if APPLIC_RX.search(full) and len(full) < 400 and not LIMIT.search(full):
        return _result("applicability", "high" if len(full) < 160 else "medium", ["says how the general / collateral standard applies"])
    if LISTING_RX.search(full) and not MAND.search(full):
        r = _result("listing", "high", ["contents / index / bibliography line"])
        return r
    vm = VERIF_RX.search(full)
    if vm:
        r = _result("verification", "high", ["'compliance is checked by ...'"])
        r["audit"] = _audit("verification", full[vm.start():])
        r["optional_wording"] = bool(re.search(r"\bmay\b|\bcan\b", full[:80], _I))
        return r
    sc = {k: 0.0 for k in CAT}
    why = {k: [] for k in CAT}
    mand, opt = bool(MAND.search(full)), bool(OPT.search(full))
    imper = bool(IMPER.match(full)) and kind != "note" and not NOTE_START.match(full) and not opt
    if imper and not mand:
        mand = True                                                   # "Mix all components ...", "provide the maximum value ..." are instructions without 'shall'
    is_note = kind == "note" or bool(NOTE_START.match(full))
    ctxs = {k: bool(rx.search(ctx)) for k, rx in STRUCT_CTX.items()}

    if REF_ENTRY.match(full) or (ctxs["reference"] and not mand and not re.search(r"\bconform", full, _I)):
        return _result("listing" if REF_ENTRY.match(full) else "informative", "high" if REF_ENTRY.match(full) else "medium", ["entry / text in the list of referred standards or front matter"])

    sc["scope"] += _score_cues(full, SCOPE_CUES, "scope", why)
    sc["definition"] += _score_cues(full, DEF_CUES, "definition", why)
    sc["informative"] += _score_cues(full, INFO_CUES, "informative", why)
    sc["testing"] += _score_cues(full, TEST_CUES, "testing", why, cap=True)
    sc["manufacturing"] += _score_cues(full, MANU_CUES, "manufacturing", why, cap=True)
    sc["qualitative"] += _score_cues(full, QUAL_CUES, "qualitative", why, cap=True)
    sc["reference"] += _score_cues(full, REF_CUES, "reference", why)
    sc["marking"] += _score_cues(full, MARK_CUES, "marking", why, cap=True)
    sc["sampling"] += _score_cues(full, SAMP_CUES, "sampling", why, cap=True)

    has_limit, has_num, weak = _quantity_signals(full)
    if has_limit:
        sc["quantitative"] += 5
        why["quantitative"].append("limit wording with a number")
    elif weak:
        sc["quantitative"] += 3
        why["quantitative"].append("tolerance / percentage with a number")
    elif has_num and mand:
        sc["quantitative"] += 2
        why["quantitative"].append("a number in a mandatory sentence")

    if re.search(r"\b(?:as\s+)?(?:given|specified|shown|stated|indicated|laid\s+down|listed)\s+in\s+Tables?\b|\bTables?\s+[\w.]+\s+(?:gives|specifies|lists)\b", full, _I) and mand:
        sc["quantitative"] += 5
        why["quantitative"].append("the values are given in a table")

    # context headings: the clause is read in the light of its section
    for k in ("scope", "definition", "testing", "sampling", "marking", "manufacturing"):
        if ctxs[k]:
            sc[k] += 3
            why[k].append(f"under a '{k}' heading")
    if ctxs["requirement"] and mand:
        sc["qualitative"] += 1
        sc["quantitative"] += 1

    # a mandatory sentence with nothing more specific is a (qualitative) requirement
    if mand:
        sc["qualitative"] += 2
        why["qualitative"].append("imperative instruction" if imper else "'shall' statement")
        if imper and (ctxs["testing"] or kind == "list"):
            sc["testing"] += 2
        # tests described with a limit are requirements ("... shall be at least 5 MPa when tested as per IS ...")
        if has_limit and sc["testing"] and not re.search(r"^\W*(?:the\s+|each\s+)?(?:specimens?|samples?|test\s+pieces?)\b[^.]{0,40}\bshall\b", full, _I):
            sc["testing"] = max(0, sc["testing"] - 3)
        # a limit on a number of samples / lots is a sampling rule
        # conditioning at a temperature is a test step even though it has numbers
        if sc["testing"] >= 5 and has_limit and not re.search(r"\b(?:at\s+least|not\s+less|not\s+more|not\s+exceed|minimum|maximum|min\b|max\b)\b", full, _I):
            sc["quantitative"] = min(sc["quantitative"], 3)
    if has_limit and mand and sc["reference"] and re.search(r"\b(?:at\s+least|not\s+less|not\s+more|not\s+exceed|minimum|maximum)\b", full, _I):
        sc["reference"] -= 3

    # optional wording without any mandatory term: a suggestion
    if opt and not mand:
        sc["optional"] += 8
        why["optional"].append("optional wording (" + ", ".join(sorted({m.group(0).lower() for m in OPT.finditer(full)})[:3]) + ") and no 'shall'")
    if not mand and not opt:
        sc["qualitative"] = sc["quantitative"] = 0                    # a statement of fact is not a requirement unless it is in a table (handled elsewhere)
        sc["reference"] = 0
        sc["informative"] += 2
        why["informative"].append("no mandatory or optional term")
        # but statements of method / marking / sampling stay what they are (imperative or descriptive)
        for k in ("testing", "manufacturing", "marking", "sampling"):
            sc[k] *= 0.6
    if is_note:
        sc["informative"] += 1 if mand else 3 if opt else 6
        why["informative"].append("a note")
    if kind == "list" and not mand and lead_in:
        pass

    ranked = sorted(((v, k) for k, v in sc.items() if k not in ("heading", "applicability", "verification", "listing")), reverse=True)
    (top, key), (second, key2) = ranked[0], ranked[1]
    if top < 2:
        key, top = "informative", 2.0
        why["informative"].append("nothing specific found")
    margin = top - second
    conf = "high" if top >= 7 and margin >= 3 else "medium" if top >= 4 and margin >= 2 else "low"
    also = key2 if second >= 4 and margin <= 3 else None
    reasons = list(dict.fromkeys(why[key]))[:4] or ["default"]
    res = _result(key, conf, reasons)
    res["audit"] = _audit(key, full)
    res["also"] = also
    res["optional_wording"] = bool(opt and mand)
    return res


def _audit(key, text=""):
    """'desktop' / 'physical' / 'both' / 'none' for one row.  Marking and verification statements are read from their wording."""
    base = CAT[key]["audit"]
    if key == "marking" and text:
        doc, phys = bool(DOC_RX.search(text)), bool(PHYS_RX.search(text))
        if phys and doc:
            return "both"
        if phys:
            return "physical"
        return "desktop" if doc or PROVIDE_RX.search(text) else "both"
    return base


def _result(key, conf, reasons, source="rules"):
    c = CAT[key]
    return {"category": key, "label": c["label"], "group": c["group"], "needs_evaluation": c["needs_evaluation"], "audit": _audit(key), "confidence": conf,
            "review": conf == "low" and key not in ("heading",), "reasons": reasons, "also": None, "optional_wording": False,
            "source": source, "edited": False}


# --------------------------------------------------------------------------- tables / figures
TABLE_CAPTION = [
    ("sampling", _rx(r"\bsampling\b|\bnumber\s+of\s+(?:samples|specimens)\b|\bacceptance\b|\bcriteria\s+for\s+conformity\b|\bscale\b|\blot\b")),
    ("testing", _rx(r"\bmethods?\s+of\s+test\b|\btest(?:s|ing)?\s+(?:method|procedure|conditions?|apparatus|arrangement|set[- ]?up|specimens?)\b|\bapparatus\b|\bconditioning\b|\btest\s+pieces?\b")),
    ("marking", _rx(r"\bmarking\b|\blabell?ing\b|\bpack(?:ing|aging)\b")),
    ("informative", _rx(r"\bexamples?\b|\binformation\b|\bguidance\b|\btypical\b|\blist\s+of\b|\bsummary\b|\bconversion\b|\bcommittee\b")),
]


def classify_block(row, content, ctx, attached):
    """Table / figure: from its caption, its content and the sentence it is shown under."""
    cap = (content.get("caption") or "") if content else ""
    label = row.get("label", "")
    if attached and attached.get("category") in ("testing", "sampling", "marking", "manufacturing", "definition", "scope", "verification"):
        r = _result(attached["category"], "medium", [f"shown under a {CAT[attached['category']]['label'].lower()} sentence"])
        r["review"] = False
        r["audit"] = attached.get("audit") or r["audit"]
        return r
    for key, rx in TABLE_CAPTION:
        if rx.search(cap):
            return _result(key, "medium", [f"caption: {cap[:50]}"])
    if row["type"] == "figure":
        if attached and attached.get("category") in ("quantitative", "qualitative"):
            return _result("informative", "low", ["figure: check whether it carries a requirement (dimensions, tolerances)"])
        return _result("informative", "medium", ["figure"])
    rows = (content or {}).get("rows") or []
    cells = [c for r in rows[1:] for c in r]
    nums = sum(1 for c in cells if NUMBER.search(str(c)))
    if cells and nums >= max(2, len(cells) // 4):
        return _result("quantitative", "high" if nums > len(cells) // 2 else "medium", [f"{label}: numerical values / limits in the cells"])
    if cells:
        return _result("qualitative", "low", [f"{label}: table without numbers - check"])
    return _result("informative", "low", [f"{label}: table without readable cells (picture?)"])


# --------------------------------------------------------------------------- whole document
def classify_row(row, ctx="", attached=None):
    if row["type"] == "heading":
        t = row_text(row)
        return _result("heading", "high", ["clause / annex title"]) if t.strip() else None
    if row["type"] == "sentence":
        text = row_text(row)
        if not text.strip():
            return None                                             # struck off completely
        return classify_text(text, ctx=ctx, kind=row.get("kind", "clause"), lead_in=row.get("lead_in", ""))
    cur = [v for v in row.get("versions", []) if v.get("deleted_by") is None]
    if not cur:
        return None
    return classify_block(row, cur[-1]["content"], ctx, attached)


def classify_doc(doc, provider=None, use_ai=False, keep=None):
    """-> {uid: result}.  `keep` = earlier results; rows the user set by hand are kept."""
    keep = keep or {}
    ctxs = heading_context(doc["rows"])
    res = {}
    for row in doc["rows"]:
        k = keep.get(row["uid"])
        if k and k.get("edited"):
            res[row["uid"]] = k
            continue
        att = res.get(row.get("attached_to")) if row.get("attached_to") else None
        r = classify_row(row, ctxs.get(row["uid"], ""), att)
        if r is None:
            continue
        if r["review"] and use_ai and provider is not None and hasattr(provider, "classify") and row["type"] == "sentence":
            try:
                ai = provider.classify(row_text(row), ctxs.get(row["uid"], ""), row.get("lead_in", ""))
            except Exception:
                ai = None
            if ai and ai.get("category") in CAT:
                n = _result(ai["category"], "medium", [ai.get("reason") or "AI reading"], source="ai")
                n["review"] = False
                r = n
        res[row["uid"]] = r
    return res


def upgrade_result(r):
    """A result saved by an earlier version: 'unclear' becomes informative + review; audit and evaluation flags come from the current list."""
    r = dict(r)
    if r.get("category") not in CAT:
        r.update(category="informative", confidence="low", review=True, edited=False,
                 reasons=["was 'unclear' in an earlier version: check the printed page"] + [x for x in r.get("reasons", []) if x][:2])
    if r.get("also") not in CAT:
        r["also"] = None
    c = CAT[r["category"]]
    r.update(label=c["label"], group=c["group"], needs_evaluation=c["needs_evaluation"])
    if r.get("audit") not in AUDIT_LABEL or "audit" not in r:
        r["audit"] = _audit(r["category"])
    return r


def upgrade_results(results):
    return {k: upgrade_result(v) for k, v in (results or {}).items()}


def set_by_hand(key, note=""):
    r = _result(key, "high", [note or "set by hand"], source="user")
    r["edited"], r["review"] = True, False
    return r


def summarise(results, doc):
    counts = {k: 0 for k in CAT}
    audit = {k: 0 for k in AUDIT_LABEL}
    for v in results.values():
        counts[v["category"]] += 1
        audit[v.get("audit") if v.get("audit") in audit else "none"] += 1
    n_rows = sum(1 for r in doc["rows"] if r["type"] in ("sentence", "table", "figure", "heading"))
    return {"rows": n_rows, "classified": len(results), "counts": counts, "audit": audit, "review": sum(1 for v in results.values() if v.get("review")),
            "edited": sum(1 for v in results.values() if v.get("edited")), "ai": sum(1 for v in results.values() if v.get("source") == "ai"),
            "needs_evaluation": sum(1 for v in results.values() if v.get("needs_evaluation")),
            "optional_wording": sum(1 for v in results.values() if v.get("optional_wording"))}
