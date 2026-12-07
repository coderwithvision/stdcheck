"""Optional AI fallback (pluggable).

The rule-based reader handles the common amendment wording.  When an instruction is not recognised and an
AI provider is configured, `provider.interpret(instr)` is asked to translate it into the same structured
form.  Without an API key the app simply reports such instructions as "needs manual review".

NOTE: ClaudeProvider talks to the Anthropic Messages API over plain HTTPS (`requests`), so no extra
package is needed.  It has NOT been exercised against the live API in the build environment (no key /
network there); the integration path is covered by a stub provider in the tests.
"""
import json
import os
import re

import requests

SYSTEM = (
    "You convert one amendment instruction for a technical standard into JSON. Reply with JSON only. "
    'Schema: {"action": one of replace_node|delete_node|insert_node|replace_text|delete_text|insert_text|delete_sentence|unparsed, '
    '"target": {"kind": "clause|table|figure|note|annex", "key": "4.2" (clauses) or "label": "Table 2"}, '
    '"params": {"old": str, "new": str, "anchor": str, "pos": "after|before|end"}, "content_text": str}. '
    "Use unparsed if the instruction is unclear. Never invent clause numbers."
)


class ClaudeProvider:
    def __init__(self, api_key, model=None, timeout=60):
        self.api_key = api_key
        self.model = model or os.environ.get("STDCHECK_MODEL", "claude-sonnet-5-5")
        self.timeout = timeout

    def interpret(self, instr):
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": self.model, "max_tokens": 800, "system": SYSTEM,
                  "messages": [{"role": "user", "content": instr.get("raw", "")}]},
            timeout=self.timeout,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        data = json.loads(m.group(0))
        out = {"action": data.get("action"), "target": {**instr.get("target", {}), **(data.get("target") or {})},
               "params": data.get("params") or {}}
        if data.get("content_text"):
            out["content"] = [{"kind": "text", "text": data["content_text"]}]
        return out


OBJ_SYSTEM = (
    "You extract every numerical, measurable requirement value (with its unit) from ONE sentence of a technical standard. "
    "Reply with JSON only: a list of objects {\"name\": parameter name e.g. \"Tensile Strength\", \"value\": \"500\", "
    "\"value2\": upper end when a range, else \"\", \"tol\": \"± 0.5\" or \"\", \"unit\": \"MPa\", "
    "\"limit\": \"min\" | \"max\" | \"<\" | \">\" | \"≈\" | \"\"}. "
    "Ignore clause, table, figure and standard numbers. Copy numbers exactly; never compute or invent values. Reply [] if there is none."
)


def _objectify(self, text, context=""):
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": self.model, "max_tokens": 800, "system": OBJ_SYSTEM,
              "messages": [{"role": "user", "content": (f"Context: {context}\n" if context else "") + "Sentence: " + text}]},
        timeout=self.timeout,
    )
    r.raise_for_status()
    out = "".join(b.get("text", "") for b in r.json().get("content", []))
    m = re.search(r"\[.*\]", out, re.S)
    if not m:
        return None
    data = json.loads(m.group(0))
    return [d for d in data if isinstance(d, dict) and d.get("name") and (d.get("value") or d.get("tol"))]


ClaudeProvider.objectify = _objectify


CLS_SYSTEM = (
    "You classify ONE sentence (or table / list item) of a technical standard into exactly one category. Reply with JSON only: "
    '{"category": key, "reason": short reason}. Keys: qualitative (a requirement judged, not measured: no defects, smooth finish), '
    "quantitative (a measurable limit: at least 510 MPa), reference (shall conform to another standard), marking (marking, labelling, packing, supply, certificates), "
    "sampling (taking samples, lots, acceptance / rejection / retest), testing (how a test is carried out: conditioning, apparatus, procedure, calculation), "
    "manufacturing (how the product is made: heat treatment, curing, raw materials), optional (may / should / recommended / preferred / as agreed / optional, with no 'shall'), "
    "definition (explains a term), scope (what the standard covers or excludes), verification ('Compliance is checked by ...': how conformity is verified), "
    "applicability ('Clause 12 of the general standard applies, except as follows', Replacement / Addition instructions), listing (contents, index, bibliography or author lines), "
    "informative (notes, examples, explanations: nothing to comply with; also the choice when nothing else fits). "
    "The heading context is given to help; judge the sentence itself."
)


def _classify(self, text, context="", lead_in=""):
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": self.model, "max_tokens": 200, "system": CLS_SYSTEM,
              "messages": [{"role": "user", "content": f"Headings above it: {context}\n" + (f"Lead-in: {lead_in}\n" if lead_in else "") + "Sentence: " + text}]},
        timeout=self.timeout,
    )
    r.raise_for_status()
    out = "".join(b.get("text", "") for b in r.json().get("content", []))
    m = re.search(r"\{.*\}", out, re.S)
    return json.loads(m.group(0)) if m else None


ClaudeProvider.classify = _classify


EVAL_SYSTEM = (
    "You check ONE requirement of a technical standard against evidence taken from test reports of a product, like a strict invigilator. "
    'Reply with JSON only: {"compliance": "complies" | "not-complies" | "not applicable" | "not provided", "observation": reason in one or two sentences}. '
    "Use 'not provided' when the evidence does not show whether the requirement is met. Use 'not applicable' only when the requirement clearly does not apply to the product "
    "described, and say why. Never invent values. Mention anything in the evidence that looks wrong or inconsistent."
)


def _evaluate(self, requirement, kind, quantities, evidence, product=""):
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": self.model, "max_tokens": 400, "system": EVAL_SYSTEM,
              "messages": [{"role": "user", "content": f"Product: {product or 'not described'}\nType of requirement: {kind}\nRequirement: {requirement}\n"
                                                      f"Numerical limits: {'; '.join(q for q in quantities if q) or 'none'}\nEvidence from the reports:\n- " + "\n- ".join(evidence[:8] or ["(none found)"])}]},
        timeout=self.timeout,
    )
    r.raise_for_status()
    out = "".join(b.get("text", "") for b in r.json().get("content", []))
    m = re.search(r"\{.*\}", out, re.S)
    return json.loads(m.group(0)) if m else None


ClaudeProvider.evaluate = _evaluate


def get_provider():
    key = os.environ.get("ANTHROPIC_API_KEY")
    return ClaudeProvider(key) if key else None


EQ_SYSTEM = (
    "You advise an auditor which test equipment is needed to verify ONE requirement or test instruction of a technical standard. "
    'Reply with JSON only: a list (at most 3) of {"equipment": generic name, "range": "the value to be checked, e.g. 510 MPa", "least_count": "e.g. 1 MPa"}. '
    "Reply with [] when the requirement is checked from documents, records or by eye and no instrument is genuinely needed. "
    "The range is the value (or range) given in the requirement, nothing wider. The least count is the tolerance when one is given, otherwise the last decimal place of the value. "
    "Do not mention calibration, classes or equipment errors. Never invent values."
)


def _equipment(self, text, category, quantities):
    qs = "; ".join(f"{q.get('name')}: {q.get('value')}{('-' + q['value2']) if q.get('value2') else ''} {q.get('unit', '')} {q.get('tol', '')} {q.get('limit') or ''}".strip() for q in (quantities or []))
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": self.model, "max_tokens": 500, "system": EQ_SYSTEM,
              "messages": [{"role": "user", "content": f"Type of row: {category}\nQuantities found: {qs or 'none'}\nRow: {text}"}]},
        timeout=self.timeout,
    )
    r.raise_for_status()
    out = "".join(b.get("text", "") for b in r.json().get("content", []))
    m = re.search(r"\[.*\]", out, re.S)
    return json.loads(m.group(0)) if m else None


ClaudeProvider.equipment = _equipment
