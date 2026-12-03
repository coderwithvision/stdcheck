"""General repairs for OCR'd standards: captions, clause numbers, footers (nothing here is specific to one standard)."""
from stdcheck.pdflayout import (Seg, Word, CAP_START, _caption_of, _join_caption_stubs, _split_multi_captions, _repair_numbering,
                                _split_heading_clause, _norm_hf, _title_like)
from stdcheck.extract import _sequence_clause, _successor


def W(text, x0, x1, top=100.0, bottom=110.0, size=9.0):
    return Word(text, x0, x1, top, bottom, size, False, False)


def line(*items, top=100.0, bottom=110.0, side="F"):
    return Seg([W(t, a, b, top, bottom) for t, a, b in items], side)


def test_ocr_spellings_of_fig_and_table_are_captions():
    for t in ("Fic. 12 SECTIONS FOR SHEAR", "Fia. 4 MODIFICATION FACTOR", "FIG. 3 TRANSVERSE REINFORCEMENT", "Tab1e 5 Limits"):
        assert CAP_START.match(t), t


def test_title_with_IS_in_it_is_not_a_verb():
    s = line(("Table", 100, 125), ("21", 128, 138), ("Permissible", 141, 190), ("Stresses", 193, 225), ("IS", 228, 236), ("456", 239, 255))
    cm = _caption_of(s, None, scan=True)
    assert cm and cm["label"] == "Table 21"


def test_reference_sentences_are_not_captions():
    for t in ("Table 24 shall be used", "Fig. 4 and 5 should be based", "Table 3, the limits are"):
        words = [(w, 10 + 30 * i, 38 + 30 * i) for i, w in enumerate(t.split())]
        assert _caption_of(line(*words), None, scan=True) is None


def test_split_stub_caption_is_glued():
    stub = line(("Fic.", 119, 134), top=629, bottom=640)
    rest = line(("1", 139, 144), ("MINIMUM", 147, 190), ("DIMENSIONS", 193, 250), top=624, bottom=634)
    out = _join_caption_stubs([stub, rest])
    assert len(out) == 1 and out[0].text.startswith("Fic. 1 MINIMUM")


def test_two_captions_side_by_side_are_cut():
    s = line(("Fic.", 135, 150), ("18", 152, 162), ("LOADING", 165, 200), ("OPEN", 203, 225), ("Fig.", 330, 345), ("19", 347, 357), ("LOADING", 360, 395))
    out = _split_multi_captions([s])
    assert [o.text for o in out] == ["Fic. 18 LOADING OPEN", "Fig. 19 LOADING"]


def test_clause_numbers_with_ocr_punctuation():
    segs = _repair_numbering([line(("13.3,", 60, 80), ("Compaction", 85, 140)), line(("24.4:1", 60, 85), ("Restrained", 90, 140)),
                              line(("l.2", 60, 70), ("Special", 75, 110)), line(("7,", 60, 65), ("kg", 70, 80))])
    assert [s.text for s in segs] == ["13.3 Compaction", "24.4.1 Restrained", "1.2 Special", "7, kg"]


def test_heading_and_first_clause_on_one_line_are_cut():
    s = line(("21", 60, 70), ("FIRE", 75, 95), ("RESISTANCE", 98, 150), ("21.1", 155, 170), ("or", 173, 180), ("structural", 183, 225), ("element", 228, 260))
    out = _split_heading_clause([s])
    assert [o.text for o in out] == ["21 FIRE RESISTANCE", "21.1 or structural element"]


def test_expected_clause_with_lost_first_word_is_accepted():
    assert _successor("21.1", "21") and _successor("22", "21.4") and _successor("5.2", "5.1.3") and not _successor("23.1", "21")
    assert _sequence_clause("21.1 or structural element", {"clause": "21"}) == "21.1 Or structural element"
    assert _sequence_clause("2.5 mm thick", {"clause": "2.4"}) is None          # a measurement, not a clause
    assert _sequence_clause("9.9 or more", {"clause": "3"}) is None            # not the next number


def test_running_footers_with_ocr_noise_share_a_key():
    assert _norm_hf("2116 BIS/07-4") == _norm_hf("2116 BiS/O7-~14") == _norm_hf("2116 BIS/07-12")
    assert _title_like("Permissible Shear Stress in Concrete") and _title_like("SECTIONS FOR SHEAR") and not _title_like("is applicable at the centroid")
