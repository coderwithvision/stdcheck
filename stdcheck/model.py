"""Document model shared by all stages.

A processed document is a plain JSON-serialisable dict:

    {
      "schema_version": 1,
      "meta":        {...},                 # project / master id / current stage
      "amendments":  {"A1": {...}},         # registry of every change-source (stage, label, date)
      "tables":      {"Table 1": {...}},    # library of current table content
      "figures":     {"Figure 1": {...}},
      "rows":        [row, ...],            # the checklist, in reading order
      "references":  {"IS 456": {...}},     # referred documents detected
      "log":         [...],                 # one entry per amendment instruction processed
      "warnings":    [...]
    }

Rows
----
Every row has a stable ``uid`` (never reused) so later stages (evaluation, test reports) can
attach data to it even after amendments insert or delete rows.

  type "heading" | "sentence"  -> ``segments``: [{text, added_by, deleted_by}]
  type "table"   | "figure"    -> ``versions``: [{content, added_by, deleted_by}]

``added_by`` / ``deleted_by`` hold a key of ``doc["amendments"]`` (or None).  That key tells which
stage / document made the change, which drives colour and the visible tag.
"""
import re
from copy import deepcopy

SCHEMA_VERSION = 1


class UidGen:
    def __init__(self, start=0):
        self.n = start

    def __call__(self):
        self.n += 1
        return f"r{self.n:05d}"


def new_doc(meta=None):
    return {
        "schema_version": SCHEMA_VERSION,
        "meta": meta or {},
        "amendments": {},
        "tables": {},
        "figures": {},
        "rows": [],
        "references": {},
        "log": [],
        "warnings": [],
    }


def seg(text, added_by=None, deleted_by=None):
    return {"text": text, "added_by": added_by, "deleted_by": deleted_by}


def make_text_row(uid, rtype, clause_no, key, text, kind="clause", level=1, added_by=None, stage=1, origin="master",
                  lead_in="", note_label=""):
    return {
        "uid": uid,
        "type": rtype,                # heading | sentence
        "clause_no": clause_no,       # as displayed, e.g. "4.2", "4.2 (a)", "4.2 Note 1"
        "key": key,                   # normalised clause key, e.g. "4.2"
        "level": level,
        "kind": kind,                 # clause | note | list | heading
        "segments": [seg(text, added_by=added_by)],
        "origin_stage": stage,
        "origin": origin,
        "added_by_row": added_by,
        "lead_in": lead_in,
        "attached_to": None,
        "refs": [],
        "changes": [],
    }


def make_attached_row(uid, rtype, label, content, attached_to, clause_no, key, added_by=None, stage=1, origin="master",
                      orphan=False, level=1):
    return {
        "uid": uid,
        "type": rtype,                # table | figure
        "label": label,
        "clause_no": clause_no,
        "key": key,
        "level": level,
        "kind": rtype,
        "versions": [{"content": deepcopy(content), "added_by": added_by, "deleted_by": None, "changed_cells": []}],
        "origin_stage": stage,
        "origin": origin,
        "added_by_row": added_by,
        "attached_to": attached_to,
        "orphan": orphan,
        "refs": [],
        "changes": [],
    }


def visible_text(row) -> str:
    if row["type"] in ("heading", "sentence"):
        t = "".join(s["text"] for s in row["segments"] if s["deleted_by"] is None)
        return re.sub(r"\s{2,}", " ", t).strip()
    return ""


def current_version(row):
    vs = [v for v in row.get("versions", []) if v["deleted_by"] is None]
    return vs[-1] if vs else None


def row_deleted(row) -> bool:
    if row["type"] in ("heading", "sentence"):
        return all(s["deleted_by"] is not None for s in row["segments"])
    return all(v["deleted_by"] is not None for v in row["versions"])


def row_status(row) -> str:
    if row_deleted(row):
        return "deleted"
    if row.get("added_by_row"):
        return "added"
    if row.get("annotations"):
        return "modified"
    if row["type"] in ("heading", "sentence"):
        if any(s["added_by"] or s["deleted_by"] for s in row["segments"]):
            return "modified"
    else:
        if len(row["versions"]) > 1 or any(v["deleted_by"] for v in row["versions"]):
            return "modified"
    return "original"


def row_tags(row):
    """Ordered unique amendment keys that touched the row."""
    tags = []

    def add(t):
        if t and t not in tags:
            tags.append(t)

    add(row.get("added_by_row"))
    items = row["segments"] if row["type"] in ("heading", "sentence") else row["versions"]
    for it in items:
        add(it["added_by"])
        add(it["deleted_by"])
    for ch in row.get("changes", []):
        add(ch.get("amd"))
    return tags


def finalize(doc):
    """Recompute derived fields (serial numbers, status, current text). Call before saving/exporting."""
    sr = 0
    for row in doc["rows"]:
        if row["type"] == "heading":
            row["sr"] = None
        else:
            sr += 1
            row["sr"] = sr
        row["status"] = row_status(row)
        row["tags"] = row_tags(row)
        reg = doc.get("amendments", {})
        row["stage"] = max([reg.get(t, {}).get("stage", 2) for t in row["tags"]] or [1])
        if row["type"] in ("heading", "sentence"):
            row["text_current"] = visible_text(row)
    return doc


def amendment_label(info: dict) -> str:
    return info.get("label", "?")
