"""A single-column standard must not be read, or reported, as two-column (IS 13450 Part 2/Sec 37 has no two-column page)."""
import os
import re
import tempfile

import pytest

from stdcheck.extract import extract_blocks

SAMPLES = os.path.join(os.path.dirname(__file__), "samples")


@pytest.mark.skipif(not os.path.exists(os.path.join(SAMPLES, "IS_13450_Part_2_Sec_37_2019.pdf")), reason="sample not present")
def test_single_column_standard_has_no_two_column_pages_and_no_warning():
    f = os.path.join(SAMPLES, "IS_13450_Part_2_Sec_37_2019.pdf")
    blocks, warnings = extract_blocks(f, tempfile.mkdtemp(), prefix="m")
    assert not any("Two-column" in w for w in warnings)
    text = " ".join(b.get("text", "") for b in blocks if b["kind"] == "text")
    # lines that the PDF producer cut into two text chunks are read in order, not left chunks first and right chunks afterwards
    assert re.search(r'The term "ATTENUATED ACOUSTIC POWER" has been replaced twice by the term "ATTENUATED OUTPUT POWER", and the original note has been deleted', text)


@pytest.mark.parametrize("name", ["IS_15658_2021.pdf", "IS_16544_2016.pdf", "IS_269_2015.pdf", "IS_383.pdf"])
def test_genuine_two_column_standards_are_still_detected(name):
    f = os.path.join(SAMPLES, name)
    if not os.path.exists(f):
        pytest.skip("sample not present")
    _, warnings = extract_blocks(f, tempfile.mkdtemp(), prefix="m")
    assert any("Two-column layout detected" in w for w in warnings)
