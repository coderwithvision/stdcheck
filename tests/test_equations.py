"""Displayed formulas are shown as pictures (figure rows), never read back as text."""
import os

import pytest
from stdcheck.extract import extract_blocks
from stdcheck.pdflayout import _is_equation_line, _is_fragment

HERE = os.path.dirname(__file__)


def test_formula_lines_vs_sentences():
    assert _is_equation_line("Fb = 3Pl / 2bd²")
    assert _is_equation_line("W percent = (Ww — Wd)/ Wd × 100")
    assert not _is_equation_line("d = overall depth of the section.")      # a definition stays text
    assert not _is_equation_line("at 27 ± 2 °C.")                      # no '=': a sentence fragment
    assert not _is_equation_line("where b = effective width")
    assert not _is_equation_line("( Page 30, Table 11, column 3 ) — Substitute 'z' for 'f' = 3")
    assert _is_fragment("l₀") and not _is_fragment("effective width of the flange")


@pytest.mark.skipif(not os.path.exists(os.path.join(HERE, "samples", "IS_15658_2021.pdf")),
                    reason="real standard PDFs are copyrighted and are not kept in the repository")
def test_is15658_formulas_become_figures(tmp_path):
    blocks, _ = extract_blocks(os.path.join(HERE, "samples", "IS_15658_2021.pdf"), str(tmp_path), prefix="t")
    eq = [b for b in blocks if b.get("kind") == "figure" and str(b.get("label", "")).startswith("Equation")]
    assert len(eq) >= 6
    assert all(b.get("image") for b in eq)
    text = " ".join(str(b.get("text", "")) for b in blocks)
    assert "3Pl / 2bd" not in text
