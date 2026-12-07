"""Evaluation C - suggested test equipment with range, accuracy and least count."""
import pytest
from helpers import stage1
from stdcheck import classify, equipment as eq, objectify


def suggest(text, cat="quantitative", audit="desktop"):
    return eq.suggest_row(text, cat, objectify.extract_quantities(text)[0], audit)


def test_tensile_limit_gives_a_testing_machine_with_the_value_as_range_and_its_decimal_as_least_count():
    [i] = suggest("The tensile strength shall be at least 510 MPa.")
    assert i["equipment"] == "Universal testing machine"
    assert i["range"] == "510 MPa" and i["least_count"] == "1 MPa" and "accuracy" not in i


def test_tolerance_is_the_least_count_and_the_value_is_the_range():
    [i] = suggest("The length shall be 10 mm ± 0.01 mm.")
    assert i["equipment"] == "Length measurement device"
    assert i["range"] == "10 mm" and i["least_count"] == "0.01 mm"


def test_least_count_is_the_last_decimal_of_the_value_when_there_is_no_tolerance():
    assert suggest("Surface temperature shall not exceed 43 °C.")[0]["least_count"] == "1 °C"
    assert suggest("The thickness shall be at least 2.5 mm.")[0]["least_count"] == "0.1 mm"


def test_a_range_is_given_as_written():
    [i] = suggest("Acoustic output frequency shall be 2.5 MHz to 10 MHz.")
    assert i["range"] == "2.5 – 10 MHz" and i["least_count"] == "0.1 MHz"


def test_percent_tolerance_is_taken_of_the_value():
    [i] = suggest("The mass shall be 50 kg ± 1 percent.")
    assert "balance" in i["equipment"].lower() and i["least_count"] == "0.5 kg"


def test_no_calibration_classes_or_standard_numbers_in_the_names():
    for t in ("The tensile strength shall be at least 510 MPa.", "The leakage current shall not exceed 100 µA.", "Cement fineness shall be at least 225 m2/kg."):
        for i in suggest(t):
            assert not any(w in i["equipment"] for w in ("alibrat", "Class", "IS 1", "ISO", "IEC"))


def test_coating_thickness_uses_a_coating_gauge_not_a_calliper():
    [i] = suggest("The zinc coating shall be not less than 80 µm.")
    assert "Coating thickness gauge" in i["equipment"]


def test_named_instrument_without_a_number():
    [i] = suggest("Compliance is checked by the test prescribed in IEC 60529 for IPX7.", cat="verification", audit="physical")
    assert "Ingress" in i["equipment"] and i["range"] == ""


def test_no_instrument_for_document_checks_and_bare_references():
    assert suggest("The product shall conform to IS 1489 (Part 1).", cat="reference") == []
    assert suggest("Instructions for use shall be supplied.", cat="marking") == []
    assert suggest("The product shall be free from cracks.", cat="qualitative") == []


def test_categories_without_equipment_get_nothing():
    assert suggest("The tensile strength shall be at least 510 MPa.", cat="sampling") == []
    assert suggest("The tensile strength shall be at least 510 MPa.", cat="definition") == []


def test_durations_of_hours_are_not_measured_with_a_stopwatch():
    names = [i["equipment"] for i in suggest("Specimens shall be conditioned at 27 ± 2 °C for 24 h.", cat="testing", audit="none")]
    assert not any("Stopwatch" in n for n in names) and any("Temperature" in n or "thermocouple" in n.lower() for n in names)


def test_ai_is_asked_only_where_the_rules_found_nothing():
    class P:
        calls = 0

        def equipment(self, text, cat, qs):
            P.calls += 1
            return [{"equipment": "Torque tester", "range": "5 N·m", "least_count": "0.01"}]
    doc = stage1()
    typed, quant = classify.classify_doc(doc), objectify.objectify_doc(doc)
    out = eq.for_doc(doc, typed, quant, provider=P(), use_ai=True)
    assert all(i["source"] in ("rules", "ai") for items in out.values() for i in items)
    n_ai = sum(1 for items in out.values() for i in items if i["source"] == "ai")
    assert n_ai == P.calls and out


def test_every_row_that_has_equipment_is_in_an_equipment_category():
    doc = stage1()
    typed, quant = classify.classify_doc(doc), objectify.objectify_doc(doc)
    out = eq.for_doc(doc, typed, quant)
    assert out and all(typed[u]["category"] in classify.EQUIPMENT_CATS for u in out)


def test_text_for_exports():
    t = eq.text_of([{"equipment": "Balance", "range": "20 – 100 kg", "least_count": "0.05 kg"}])
    assert t == "Balance, range 20 – 100 kg, LC 0.05 kg"
