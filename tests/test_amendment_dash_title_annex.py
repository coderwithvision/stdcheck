"""IS 5484 Amendment No. 1 (2024): 'horizontal bar' dash, 'Substitute ... (Title)', 'Insert Annex C after Annex B', printer's committee code."""
from helpers import *
from stdcheck.amendment_parser import parse_amendment
from stdcheck.engine import apply_amendments
from stdcheck.extract import extract_blocks
from stdcheck.parser import build_stage1

MASTER = """IS 5484 : 2023
EC GRADE ALUMINIUM ROD — SPECIFICATION
1 SCOPE
1.1 This standard covers EC grade aluminium rod.
10 ELECTRICAL RESISTIVITY
10.1 Electrical resistivity at 20 °C shall be determined on representative sample.
10.1.1 At a temperature of 20 °C the resistivity shall be as given in Table 2.
11 PACKING
11.1 Rods shall be packed in coils.
ANNEX A
(Clause 11.1)
PACKING NOTES
A-1 Coils shall be strapped.
ANNEX B
(Clause 11.1)
MORE NOTES
B-1 Coils shall be dry.
"""


def T(*lines):
    return [{"kind": "text", "text": t} for t in lines]


def amd(*lines):
    return parse_amendment(T("AMENDMENT NO. 1 SEPTEMBER 2024", "TO", "IS 5484 : 2023 EC GRADE ALUMINIUM ROD — SPECIFICATION", *lines))["instructions"]


def test_horizontal_bar_dash_is_a_separator_like_any_other_dash():
    for dash in "―—–-‒−":
        i = amd(f"(Page 2, clause 10.1.1) {dash} Substitute the following for the existing:", "‘10.1.1 New wording.’")[0]
        assert i["action"] == "replace_node" and i["target"]["key"] == "10.1.1", dash


def test_insert_annex_after_annex_is_understood():
    i = amd("(Page 5, Annex C) ― Insert Annex C after Annex B:", "‘ANNEX C", "(Clause 10.1)", "MEASUREMENT OF RESISTIVITY", "C-1 SCOPE", "This method covers resistivity.’")[0]
    assert i["action"] == "insert_node" and i["target"] == {"kind": "annex", "key": "B"} and i["params"]["pos"] == "after" and i["content"]
    j = amd("(Page 5, clause 4.2) — Insert clause 4.3 after clause 4.2:", "‘4.3 New clause.’")[0]
    assert j["action"] == "insert_node" and j["target"]["key"] == "4.2" and j["params"]["pos"] == "after"


def test_printers_committee_code_is_not_part_of_the_last_instruction():
    i = amd("(Page 2, clause 10.1.1) ― Substitute the following for the existing:", "‘10.1.1 New wording.’ (MTD 07)")[0]
    assert "MTD" not in " ".join(b.get("text", "") for b in i["content"])
    k = amd("(Page 2, clause 10.1.1) ― Substitute the following for the existing:", "‘10.1.1 New wording.’", "(MTD 07)")[0]
    assert "MTD" not in " ".join(b.get("text", "") for b in k["content"])


def test_substituting_a_title_changes_only_the_heading(tmp_path):
    f = tmp_path / "m.txt"
    f.write_text(MASTER, encoding="utf-8")
    blocks, _ = extract_blocks(str(f))
    doc = build_stage1(blocks, {"master_id": "IS 5484 : 2023"})
    ii = amd("(Page 2, clause 10, Title) ― Substitute the following for the existing:", "‘ELECTRICAL RESISTIVITY AND ELECTRICAL CONDUCTIVITY’.")
    assert ii[0]["target"].get("title") is True
    out = apply_amendments(doc, [{"id": "A1", "label": "Amendment No. 1", "short": "Amd 1", "number": 1, "year": 2024, "month": 9, "instructions": ii}])
    rows = [r for r in out["rows"] if r["clause_no"] == "10"]
    assert len(rows) == 1 and rows[0]["type"] == "heading"
    assert text(rows[0]) == "ELECTRICAL RESISTIVITY AND ELECTRICAL CONDUCTIVITY"
    assert text(find(out, "10.1")).startswith("Electrical resistivity at 20")               # the clause below is untouched
