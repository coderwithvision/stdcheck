import os
from stdcheck.extract import extract_blocks
from stdcheck.parser import build_stage1
from stdcheck.amendment_parser import parse_amendment

FX = os.path.join(os.path.dirname(__file__), "fixtures")

def stage1():
    blocks, _ = extract_blocks(os.path.join(FX, "master.txt"))
    return build_stage1(blocks, {"master_id": "IS 9999 : 2018"})

def amendments(order=("amd1", "amd2")):
    out = []
    for n, f in enumerate(order):
        blocks, _ = extract_blocks(os.path.join(FX, f + ".txt"))
        p = parse_amendment(blocks)
        m = p["meta"]
        out.append({"id": f"A{m['number']}", "label": f"Amendment No. {m['number']}", "short": f"Amd {m['number']}",
                    **m, "order": n, "instructions": p["instructions"]})
    return out

def text(row):
    if "segments" not in row:
        return ""
    return "".join(s["text"] for s in row["segments"] if not s["deleted_by"])

def find(doc, clause_no, contains=""):
    for r in doc["rows"]:
        if r["clause_no"] == clause_no and r["type"] in ("sentence", "heading") and contains in "".join(s["text"] for s in r["segments"]):
            return r
    raise AssertionError(f"row {clause_no} / {contains!r} not found")
