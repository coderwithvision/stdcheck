"""Evaluation C - suggested test equipment with range, accuracy and least count."""
import pytest
from helpers import stage1
from stdcheck import classify, equipment as eq, objectify


def suggest(text, cat="quantitative", audit="desktop"):
    return eq.suggest_row(text, cat, objectify.extract_quantities(text)[0], audit)


def test_tensile_limit_gives_a_testing_machine_with_range_accuracy_and_least_count():
    [i] = suggest("The tensile strength shall be at least 510 MPa.")
    assert "Universal testing machine" in i["equipment"]
    assert i["range"] == "250 – 770 MPa" and i["accuracy"] == "±5 MPa" and i["least_count"] == "1 MPa"


def test_tolerance_sets_least_count_tenth_and_accuracy_quarter_of_it():
    [i] = suggest("The diameter shall be 12 mm ± 0.2 mm.")
    assert "calliper" in i["equipment"].lower()
    assert i["least_count"] == "0.02 mm" and i["accuracy"] == "±0.05 mm"


def test_percent_tolerance_is_taken_of_the_value():
    [i] = suggest("The mass shall be 50 kg ± 1 percent.")
    assert "balance" in i["equipment"].lower() and i["accuracy"] == "±0.1 kg"


def test_finer_tolerance_asks_for_a_micrometer():
    [i] = suggest("The wire diameter shall be 2.00 mm ± 0.02 mm.")
    assert "Micrometer" in i["equipment"]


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
            return [{"equipment": "Torque tester", "range": "0-5 N·m", "accuracy": "±0.05", "least_count": "0.01"}]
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
    t = eq.text_of([{"equipment": "Balance", "range": "20 – 100 kg", "accuracy": "±0.1 kg", "least_count": "0.05 kg"}])
    assert t == "Balance, range 20 – 100 kg, accuracy ±0.1 kg, LC 0.05 kg"
