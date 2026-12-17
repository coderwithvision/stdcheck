"""Stage 2 (part 2): apply parsed amendment instructions to a processed document.

Design rules (from the requirements)
  * Amendments are applied strictly in chronological order; later ones see earlier results.
  * Nothing is ever removed.  Deleted text stays in place, struck through, tagged with the amendment.
  * A substituted sentence keeps its row: old text struck, new text beside it, both tagged.
  * Added sentences are new rows.  Tables / figures follow the same rules as in Stage 1.
  * An instruction that cannot be matched is reported (never silently skipped).

The engine is stage-agnostic: `stage` and the amendment registry key decide colour and tag, so Stages 4, 6, 8 ...
(amendments to referred documents) can reuse it on the referred content.
"""
import difflib
import re
from copy import deepcopy

from . import model
from .amendment_parser import parse_node_ref
from .parser import build_rows, parse_structure
from .patterns import in_tree
from .references import find_external_refs, find_internal_refs
from .text_utils import flex_regex, fuzzy_find, norm, ocr_regex


class AmendError(Exception):
    pass


# ----------------------------------------------------------------------------- segment editing
def edit_range(row, start, end, amd, new_text=None):
    out, pos = [], 0
    ins_done = new_text is None
    for s in row["segments"]:
        if s["deleted_by"] is not None:
            out.append(s)
            continue
        L = len(s["text"])
        a0, a1 = pos, pos + L
        pos = a1
        if a1 <= start or a0 >= end:
            out.append(s)
            continue
        a, b = max(start, a0) - a0, min(end, a1) - a0
        if a > 0:
            out.append({**s, "text": s["text"][:a]})
        out.append({**s, "text": s["text"][a:b], "deleted_by": amd})
        if a1 >= end and not ins_done:
            out.append(model.seg(new_text, added_by=amd))
            ins_done = True
        if b < L:
            out.append({**s, "text": s["text"][b:]})
    row["segments"] = out


def insert_at(row, offset, text, amd):
    out, pos, done = [], 0, False
    for s in row["segments"]:
        if s["deleted_by"] is not None or done:
            out.append(s)
            continue
        L = len(s["text"])
        if offset <= pos + L:
            k = offset - pos
            if k > 0:
                out.append({**s, "text": s["text"][:k]})
            out.append(model.seg(text, added_by=amd))
            if k < L:
                out.append({**s, "text": s["text"][k:]})
            done = True
        else:
            out.append(s)
        pos += L
    if not done:
        out.append(model.seg(text, added_by=amd))
    row["segments"] = out


def _raw_visible(row):
    return "".join(s["text"] for s in row["segments"] if s["deleted_by"] is None)


FUZZY = []          # (printed in the amendment, found in the document) for matches that needed OCR tolerance


def find_in_row(row, text):
    """Locate `text` in the visible text of the row -> (start, end) or None."""
    vis = _raw_visible(row)
    for guard in (True, False):
        m = flex_regex(text, word_guard=guard).search(vis)
        if m:
            return m.start(), m.end()
    if len(text.strip()) >= 3:                                   # scanned originals: look-alike characters, then near matches
        m = ocr_regex(text).search(vis)
        if m:
            FUZZY.append((text, vis[m.start():m.end()]))
            return m.start(), m.end()
        span = fuzzy_find(vis, text)
        if span:
            FUZZY.append((text, vis[span[0]:span[1]]))
            return span
    return None


def _count_in_rows(rows, text):
    n = 0
    for r in rows:
        n += len(flex_regex(text).findall(_raw_visible(r)))
    return n


_TEXT_OPS = {"replace_text", "delete_text", "insert_text", "delete_sentence"}
_LOOK = {"8": "356B", "5": "8S6", "6": "58G", "3": "8", "1": "7", "7": "1", "0": "68", "2": "7", "B": "8", "9": "4"}


def _look_alikes(key):
    """Clause numbers one confusable character away from `key` ('8.8' -> '5.8', '8.5', ...)."""
    out = []
    for i, ch in enumerate(key):
        for alt in _LOOK.get(ch, ""):
            cand = key[:i] + alt + key[i + 1:]
            if cand != key and cand not in out:
                out.append(cand)
    for cand in list(out):                                   # two slips ('8.8' for '5.5')
        for i, ch in enumerate(cand):
            for alt in _LOOK.get(ch, ""):
                c2 = cand[:i] + alt + cand[i + 1:]
                if c2 != key and c2 not in out:
                    out.append(c2)
    return out[:300]


# ----------------------------------------------------------------------------- engine
class Engine:
    def __init__(self, doc, provider=None, stage=2):
        self.doc = doc
        self.rows = doc["rows"]
        self.provider = provider
        self.stage = stage
        self.uid = model.UidGen(doc["meta"].get("uid_counter", len(self.rows)))

    # ---- lookup helpers
    def _idx(self, uid):
        for i, r in enumerate(self.rows):
            if r["uid"] == uid:
                return i
        raise AmendError("internal: row not found")

    def _group_end(self, row):
        i = self._idx(row["uid"]) + 1
        while i < len(self.rows) and self.rows[i].get("attached_to") == row["uid"]:
            i += 1
        return i

    def _attached(self, row):
        return [r for r in self.rows if r.get("attached_to") == row["uid"]]

    def clause_rows(self, key, own_only=False):
        uids, out = set(), []
        for r in self.rows:
            if r["type"] in ("heading", "sentence") and r["key"]:
                if (r["key"] == key) if own_only else in_tree(r["key"], key):
                    out.append(r)
                    uids.add(r["uid"])
        att = [r for r in self.rows if r["type"] in ("table", "figure") and r.get("attached_to") in uids]
        pos = {r["uid"]: i for i, r in enumerate(self.rows)}
        return sorted(out + att, key=lambda r: pos[r["uid"]])

    def label_rows(self, label):
        return [r for r in self.rows if r["type"] in ("table", "figure") and r["label"] == label]

    def _live_tables(self):
        return {k: v for k, v in self.doc["tables"].items() if not v.get("deleted_by")}

    def _live_figures(self):
        return {k: v for k, v in self.doc["figures"].items() if not v.get("deleted_by")}

    def _text_rows(self, rows):
        return [r for r in rows if r["type"] in ("heading", "sentence") and not model.row_deleted(r)]

    def _scope_rows(self, target):
        """Visible text rows that an instruction's target points at (own rows first, then sub-clauses)."""
        kind = (target or {}).get("kind")
        key = (target or {}).get("key")
        if kind == "annex" and key:
            return self._text_rows(self.clause_rows(key))
        if kind == "note":
            rows = [r for r in self.rows if r["kind"] == "note" and (not key or r["key"] == key)]
            return self._text_rows(rows)
        if key:
            own = self._text_rows(self.clause_rows(key, own_only=True))
            item = (target or {}).get("item")
            if item:
                items = [r for r in own if r["kind"] == "list" and r["clause_no"].endswith(f"({item})")]
                if items:
                    return items
            sub = [r for r in self._text_rows(self.clause_rows(key)) if r not in own]
            return own + sub
        return self._text_rows(self.rows)

    # ---- change bookkeeping
    def _change(self, row, amd, action, detail=""):
        row["changes"].append({"amd": amd, "action": action, "detail": detail, "stage": self.stage})

    def _delete_row(self, row, amd, detail=""):
        changed = False
        if row["type"] in ("heading", "sentence"):
            for s in row["segments"]:
                if s["deleted_by"] is None:
                    s["deleted_by"] = amd
                    changed = True
        else:
            for v in row["versions"]:
                if v["deleted_by"] is None:
                    v["deleted_by"] = amd
                    changed = True
        if changed:
            self._change(row, amd, "deleted", detail)
        return changed

    def _delete_with_attached(self, row, amd, detail=""):
        ch = self._delete_row(row, amd, detail)
        for a in self._attached(row):
            self._delete_row(a, amd, "referring sentence deleted")
        return ch

    def sync_attached(self, row, amd):
        """Make the tables/figures under a sentence match what the sentence now refers to."""
        if row["type"] != "sentence":
            return
        vis = model.visible_text(row)
        labels = find_internal_refs(vis, find_external_refs(vis)) if vis else []
        attached = self._attached(row)
        have = set()
        for a in attached:
            if model.row_deleted(a):
                continue
            if a["label"] not in labels:
                self._delete_row(a, amd, "no longer referred to")
            else:
                have.add(a["label"])
        lib_t, lib_f = self._live_tables(), self._live_figures()
        new_rows = []
        for label in labels:
            if label in have:
                continue
            if label in lib_t:
                new_rows.append(model.make_attached_row(self.uid(), "table", label, {"label": label, **lib_t[label]}, row["uid"],
                                                        row["clause_no"], row["key"], amd, self.stage, self._origin(amd)))
            elif label in lib_f:
                new_rows.append(model.make_attached_row(self.uid(), "figure", label, {"label": label, **lib_f[label]}, row["uid"],
                                                        row["clause_no"], row["key"], amd, self.stage, self._origin(amd)))
            else:
                self.doc["warnings"].append(f"{label} is mentioned in clause {row['clause_no']} but was not found in the document.")
        if new_rows:
            idx = self._group_end(row)
            self.rows[idx:idx] = new_rows

    def _origin(self, amd):
        return self.doc["amendments"][amd]["label"]

    # ---- content -> rows
    def content_rows(self, content, default_clause, amd):
        items, tables, figures, warns = parse_structure(content, default_clause=default_clause)
        rows, w2 = build_rows(items, tables, figures, self.uid, added_by=amd, stage=self.stage, origin=self._origin(amd),
                              existing_tables=self._live_tables(), existing_figures=self._live_figures())
        self.doc["warnings"].extend(warns + w2)
        return rows, tables, figures

    def _register_defs(self, rows, tables, figures, amd, messages):
        """Register tables/figures defined in amendment content.  Existing labels become new versions."""
        drop = set()
        for label, content in tables.items():
            if label in self._live_tables() and self.label_rows(label):
                self.replace_table(label, {"label": label, **content}, amd)
                messages.append(f"{label} replaced")
                for r in rows:
                    if r["type"] == "table" and r["label"] == label and r.get("orphan"):
                        drop.add(r["uid"])
            else:
                self.doc["tables"][label] = {"caption": content["caption"], "rows": content["rows"]}
        for label, content in figures.items():
            if label in self._live_figures() and self.label_rows(label):
                self.replace_figure(label, {"label": label, **content}, amd)
                for r in rows:
                    if r["type"] == "figure" and r["label"] == label and r.get("orphan"):
                        drop.add(r["uid"])
            else:
                self.doc["figures"][label] = {"caption": content["caption"], "image": content.get("image")}
        return [r for r in rows if r["uid"] not in drop]

    # ---- table / figure versions
    def replace_table(self, label, content, amd, changed_cells=None, changed_notes=None):
        """New version of every copy of the table.  Several edits made by the SAME amendment are merged into one version."""
        n = 0
        for r in self.label_rows(label):
            cur = model.current_version(r)
            if cur is None:
                continue
            if (changed_cells or changed_notes) and content.get("image"):
                content = {**content, "image_stale": True}
            if cur.get("added_by") == amd:
                cur["content"] = deepcopy(content)
                cur["changed_cells"] = sorted({tuple(c) for c in (cur.get("changed_cells") or []) + (changed_cells or [])})
                cur["changed_cells"] = [list(c) for c in cur["changed_cells"]]
                cur["changed_notes"] = sorted(set((cur.get("changed_notes") or []) + (changed_notes or [])))
            else:
                cur["deleted_by"] = amd
                r["versions"].append({"content": deepcopy(content), "added_by": amd, "deleted_by": None,
                                      "changed_cells": changed_cells or [], "changed_notes": changed_notes or []})
            self._change(r, amd, "replaced", f"{label} changed")
            n += 1
        lib = self.doc["tables"].get(label, {})
        self.doc["tables"][label] = {**lib, "caption": content.get("caption", ""), "rows": content.get("rows", []),
                                     "notes": content.get("notes", []), "image": content.get("image"),
                                     "clause_ref": content.get("clause_ref", ""), "as_image": bool(content.get("as_image"))}
        return n

    # ---- table notes -------------------------------------------------------------
    def _table_content(self, label):
        rows = self.label_rows(label)
        if not rows:
            raise AmendError(f"{label} was not found in the document.")
        for r in rows:
            cur = model.current_version(r)
            if cur:
                return deepcopy(cur["content"])
        raise AmendError(f"{label} has been deleted by an earlier amendment.")

    @staticmethod
    def _note_index(notes, no):
        for i, n in enumerate(notes):
            if re.fullmatch(rf"Note\s*{re.escape(str(no))}", n.get("label", ""), re.I):
                return i
        return None

    @staticmethod
    def split_row_text(text, ncols):
        """'(1) (2) (3) (4) 'xi) Ground slag 5 Conforming to IS 16714'' -> ['xi)', 'Ground slag', '5', 'Conforming to IS 16714'].
        The printed instruction runs the cells of a new row together; the serial number is taken from the front, a
        stand-alone number ends the description, and what is left is the last cell.  The result is shaped to the
        table's column count (extra cells are joined into the last one, missing cells are left empty)."""
        t = re.sub(r"^\s*(?:\(\d\)\s*){2,}", "", text.strip())
        t = re.sub(r"^[\u2018'\u201c\"\s]+|[\u2019'\u201d\"\s.]+$", "", t)
        cells = []
        m = re.match(r"^(\(?[A-Za-z]{1,4}\)|\d{1,3}[.)])\s+(.*)$", t, re.S)
        if m:
            cells.append(m.group(1))
            t = m.group(2)
        nm = re.search(r"\s(\d+(?:\.\d+)?)\s+(?=\S)", t)
        if nm and nm.start() > 2:
            cells += [t[:nm.start()].strip(), nm.group(1), t[nm.end():].strip()]
        else:
            cells.append(t.strip())
        if ncols and len(cells) > ncols:
            cells = cells[:ncols - 1] + [" ".join(cells[ncols - 1:])]
        while ncols and len(cells) < ncols:
            cells.append("")
        return cells

    def table_row_insert(self, t, content, pos, amd):
        label = t["label"]
        cont = self._table_content(label)
        rows = cont.get("rows") or []
        if not rows:
            raise AmendError(f"{label} has no cells to insert a row into (it is a picture).")
        text = " ".join(b["text"] for b in content if b["kind"] == "text")
        ri, _ci, labels = self._cell_hint(t.get("cell_hint"), rows)
        ncols = len(rows[ri]) if ri is not None else len(rows[-1])       # the width of the neighbouring data row (the header may be wider)
        cells = self.split_row_text(text, ncols)
        if ri is None:
            at = len(rows)                                               # no such serial number: after the last row, to be checked
            FUZZY.append((t.get("cell_hint") or "the row named", "the end of the table"))
        else:
            at = ri if pos == "before" else ri + 1
            while at < len(rows) and not (rows[at][0] or "").strip() and pos != "before":
                at += 1                                                  # sub-rows ('a)', 'b)') belong to the row above
        rows.insert(at, cells)
        cont["rows"] = rows
        self.replace_table(label, cont, amd, changed_cells=[[at, k] for k in range(len(cells))])
        return [r["uid"] for r in self.label_rows(label)], f"a row was added to {label}: " + " | ".join(c for c in cells if c)

    def table_note_replace(self, label, no, old, new, amd):
        content = self._table_content(label)
        notes = content.setdefault("notes", [])
        i = self._note_index(notes, no)
        if i is None:
            raise AmendError(f"Note {no} of {label} was not found.")
        rx = flex_regex(old)
        if not rx.search(notes[i]["text"]):
            raise AmendError(f"The text '{old}' was not found in Note {no} of {label}.")
        notes[i]["text"] = rx.sub(new if new is not None else "", notes[i]["text"], count=1)
        n = self.replace_table(label, content, amd, changed_notes=[i])
        return [r["uid"] for r in self.label_rows(label)], f"Note {no} of {label} changed"

    def table_note_insert(self, label, target_note, text, amd, number_existing=None):
        content = self._table_content(label)
        notes = content.setdefault("notes", [])
        if number_existing:                                 # "Number the existing note as 'NOTE 1' and add ... 'NOTE 2'"
            for n in notes:
                if re.fullmatch(r"Notes?", n.get("label", "").strip(), re.I):
                    n["label"] = f"Note {number_existing}"
        m = re.match(r"^(\d{1,2})\s+(?=\S)(.*)$", text.strip(), re.S)
        if target_note is None and m:                       # a whole new numbered note
            no, body = m.group(1), m.group(2).strip()
            notes.append({"label": f"Note {no}", "text": body})
            idx = len(notes) - 1
            msg = f"Note {no} added to {label}"
        else:                                               # extra text at the end of an existing note
            idx = self._note_index(notes, target_note) if target_note else (len(notes) - 1 if notes else None)
            if idx is None:
                raise AmendError(f"Note {target_note} of {label} was not found.")
            notes[idx]["text"] = (notes[idx]["text"].rstrip() + " " + text.strip()).strip()
            msg = f"text added at the end of Note {target_note} of {label}"
        self.replace_table(label, content, amd, changed_notes=[idx])
        return [r["uid"] for r in self.label_rows(label)], msg

    def replace_figure(self, label, content, amd):
        n = 0
        for r in self.label_rows(label):
            cur = model.current_version(r)
            if cur is None:
                continue
            if not content.get("image") and cur["content"].get("image"):
                content = {**content, "image": cur["content"]["image"], "image_stale": True}
            cur["deleted_by"] = amd
            r["versions"].append({"content": deepcopy(content), "added_by": amd, "deleted_by": None, "changed_cells": []})
            self._change(r, amd, "replaced", f"{label} replaced")
            n += 1
        self.doc["figures"][label] = {"caption": content.get("caption", ""), "image": content.get("image")}
        return n

    # ---- operations -----------------------------------------------------------------
    def op_delete_node(self, instr, amd):
        t = instr["target"]
        kind = t.get("kind")
        if kind in ("table", "figure"):
            rows = self.label_rows(t["label"])
            if not rows:
                raise AmendError(f"{t['label']} was not found in the document.")
            n = sum(1 for r in rows if self._delete_row(r, amd, f"{t['label']} deleted"))
            lib = self.doc["tables" if kind == "table" else "figures"]
            if t["label"] in lib:
                lib[t["label"]]["deleted_by"] = amd
            if not n:
                raise AmendError(f"{t['label']} had already been deleted by an earlier amendment.")
            return [r["uid"] for r in rows], f"{t['label']} struck off"
        if kind == "annex" and t.get("entries"):
            return self.entries_delete(t["key"], t["entries"], amd)
        if kind == "note":
            rows = [r for r in self.rows if r["kind"] == "note" and (not t.get("key") or r["key"] == t["key"])]
        elif kind in ("clause", "annex") and t.get("key"):
            rows = self.clause_rows(t["key"])
        else:
            raise AmendError("The clause to delete could not be identified.")
        if not rows:
            raise AmendError(f"Clause {t.get('key')} was not found in the document.")
        n = sum(1 for r in rows if self._delete_row(r, amd, "clause deleted"))
        if not n:
            raise AmendError(f"Clause {t.get('key')} had already been deleted by an earlier amendment.")
        return [r["uid"] for r in rows], f"{n} row(s) struck off"

    def replace_formula(self, key, content, amd):
        """"(Page 4, clause 12.5, formula) - Substitute the following for the existing formula: <formula> where ... ":
        only the formula (the picture of it) and the 'where ...' line that explains its symbols change; the rest of the clause stays."""
        own = [r for r in self.clause_rows(key, own_only=True) if r["type"] in ("heading", "sentence") and not model.row_deleted(r)]
        if not own:
            raise AmendError(f"Clause {key} was not found in the document.")
        pos = {r["uid"]: i for i, r in enumerate(self.rows)}
        lo, hi = min(pos[r["uid"]] for r in own), max(pos[r["uid"]] for r in own)
        eqs = [r for r in self.rows[lo:hi + 1] if r["type"] == "figure" and str(r.get("label", "")).startswith("Equation") and not model.row_deleted(r)]
        has_where = any(b["kind"] == "text" and re.match(r"\s*where\b", b["text"], re.I) for b in content)
        n_eq = 0
        conv = []
        for b in content:                                         # the picture of the new formula becomes an equation row
            if b["kind"] == "image":
                n_eq += 1
                b = {"kind": "figure", "label": f"Equation (amendment, clause {key}-{n_eq})", "caption": "", "image": b.get("path") or b.get("image"),
                     "equation": True, "page": b.get("page")}
            conv.append(b)
        content = conv
        old = list(eqs)
        wh = None
        anchor = max(pos[r["uid"]] for r in eqs) if eqs else None
        for r in own:                                             # the 'where ...' line that follows the formula (or the line that introduces it)
            if re.match(r"\s*where\b", model.visible_text(r), re.I) and (anchor is None or pos[r["uid"]] > anchor):
                wh = r
                break
        if wh is None and anchor is None:
            intro = [r for r in own if re.search(r"(?:formula|expression|equation)\s*:?\s*$", model.visible_text(r), re.I)]
            if not intro:
                raise AmendError(f"No formula was found in clause {key}.")
        if wh is not None and has_where:
            old.append(wh)
        new_rows, tables, figures = self.content_rows(content, {"key": key, "display": key}, amd)
        msgs = []
        new_rows = self._register_defs(new_rows, tables, figures, amd, msgs)
        new_rows = sorted(new_rows, key=lambda r: 0 if r["type"] == "figure" and has_where else 1)        # the formula comes before its 'where' line
        if not old and not new_rows:
            raise AmendError(f"No formula was found in clause {key}.")
        for r in old:
            self._delete_row(r, amd, "formula substituted")
        if old:
            idx = max(self._group_end(r) for r in old)
        else:                                                    # no picture of the old formula was kept: the new one follows the line that introduces it
            idx = self._group_end(intro[-1])
        self.rows[idx:idx] = new_rows
        for r in new_rows:
            self._change(r, amd, "added", "new formula")
        return [r["uid"] for r in old + new_rows], f"formula of clause {key} substituted"

    def op_replace_node(self, instr, amd):
        t = instr["target"]
        kind = t.get("kind")
        content = instr.get("content") or []
        if not content:
            raise AmendError("No replacement content was found after the instruction.")
        if t.get("note") and t.get("label", "").startswith("Table"):        # "(Page 19, Table 4, Note 4) - Substitute the following for the existing: ..."
            text = " ".join(b["text"] for b in content if b["kind"] == "text").strip()
            text = re.sub(r"^\s*" + re.escape(str(t["note"])) + r"\s+(?=\S)", "", text)
            text = re.sub(r"^[\u2018\u201c'\"]\s*|\s*[\u2019\u201d'\"]+\s*\.?\s*$", "", text)       # quotation marks round the new wording
            tcontent = self._table_content(t["label"])
            notes = tcontent.setdefault("notes", [])
            i = self._note_index(notes, t["note"])
            if i is None and (tcontent.get("image") or not notes):        # the table is a picture: keep the new note visibly under it
                for r in self.label_rows(t["label"]):
                    r.setdefault("annotations", []).append({"amd": amd, "text": f"Note {t['note']} to read: {text}", "images": []})
                    self._change(r, amd, "modified", f"Note {t['note']} substituted (table is a picture, not edited)")
                return [r["uid"] for r in self.label_rows(t["label"])], f"{t['label']} is a picture: the new Note {t['note']} is recorded under the table"
            if i is None:
                raise AmendError(f"Note {t['note']} of {t['label']} was not found.")
            if t.get("note_item"):                       # "Note 2 a)": only that lettered item of the note changes
                it = t["note_item"]
                m = re.search(r"(?:(?<=^)|(?<=\s))\(?" + it + r"\)\s.*?(?=\s\(?[b-z]\)\s|$)", notes[i]["text"], re.S)
                if not m:
                    raise AmendError(f"Item {it}) of Note {t['note']} of {t['label']} was not found.")
                notes[i]["text"] = notes[i]["text"][:m.start()] + text + notes[i]["text"][m.end():]
            else:
                notes[i]["text"] = text
            self.replace_table(t["label"], tcontent, amd, changed_notes=[i])
            return [r["uid"] for r in self.label_rows(t["label"])], f"Note {t['note']} of {t['label']} substituted"
        if kind in ("table", "figure"):
            label = t["label"]
            items, tables, figures, _ = parse_structure(content, default_clause={"key": "0", "display": "-"})
            if kind == "table":
                src = tables.get(label) or (next(iter(tables.values())) if tables else None)
                if not src:
                    raise AmendError("No table was found in the replacement content.")
                n = self.replace_table(label, {"label": label, **src}, amd)
            else:
                src = figures.get(label) or (next(iter(figures.values())) if figures else None)
                if not src:
                    raise AmendError("No figure caption was found in the replacement content.")
                n = self.replace_figure(label, {"label": label, **src}, amd)
            if not n:
                raise AmendError(f"{label} is not present in the checklist (or was deleted earlier).")
            return [r["uid"] for r in self.label_rows(label)], f"{label} replaced in {n} place(s)"
        key = t.get("key")
        if not key:
            raise AmendError("The clause to substitute could not be identified.")
        if t.get("element") == "formula" and kind == "clause":
            return self.replace_formula(key, content, amd)
        if t.get("title") and kind == "clause":                 # "(Page 2, clause 10, Title) - Substitute the following for the existing: 'NEW TITLE'."
            heads = [r for r in self.clause_rows(key, own_only=True) if r["type"] == "heading" and not model.row_deleted(r)]
            if not heads:
                raise AmendError(f"The title of clause {key} was not found.")
            new_title = " ".join(b["text"] for b in content if b["kind"] == "text").strip()
            new_title = re.sub(r"^[\u2018\u201c'\"]\s*|\s*[\u2019\u201d'\"]+\s*\.?\s*$", "", new_title)
            new_title = re.sub(r"^" + re.escape(str(key)) + r"\s+(?=\S)", "", new_title)
            o = heads[0]
            old_vis = model.visible_text(o)
            for sg in o["segments"]:
                if sg["deleted_by"] is None:
                    sg["deleted_by"] = amd
            o["segments"].append(model.seg(new_title, added_by=amd))
            self._change(o, amd, "substituted", f"'{old_vis}' replaced")
            return [o["uid"]], "title substituted"
        if kind == "note":
            scope_old = [r for r in self.rows if r["kind"] == "note" and r["key"] == key]
        else:
            if not self.clause_rows(key):
                raise AmendError(f"Clause {key} was not found in the document.")
        new_rows, tables, figures = self.content_rows(content, {"key": key, "display": key}, amd)
        msgs = []
        new_rows = self._register_defs(new_rows, tables, figures, amd, msgs)
        if kind != "note":
            deeper = any(r["type"] in ("heading", "sentence") and r["key"].startswith(key + ".") for r in new_rows)
            scope_old = self.clause_rows(key) if deeper else self.clause_rows(key, own_only=True)
        touched = self._align_and_apply(scope_old, new_rows, amd)
        return touched, "clause substituted"

    def _align_and_apply(self, old_scope, new_rows, amd):
        old_text = [r for r in old_scope if r["type"] in ("heading", "sentence") and not model.row_deleted(r)]
        new_text = [r for r in new_rows if r["type"] in ("heading", "sentence")]
        new_tail = [r for r in new_rows if r["type"] in ("table", "figure") and r.get("orphan")]
        new_by_parent = {}
        for r in new_rows:
            if r["type"] in ("table", "figure") and r.get("attached_to"):
                new_by_parent.setdefault(r["attached_to"], []).append(r)
        okeys = [norm(model.visible_text(r)) + "|" + r["type"] for r in old_text]
        nkeys = [norm(model.visible_text(r)) + "|" + r["type"] for r in new_text]
        sm = difflib.SequenceMatcher(None, okeys, nkeys, autojunk=False)
        touched = []
        prev = None  # last text row consumed (old row object or newly inserted row)

        def insert_new(new_row, after_row):
            group = [new_row] + new_by_parent.get(new_row["uid"], [])
            if after_row is None:
                first = old_text[0] if old_text else None
                idx = self._idx(first["uid"]) if first else len(self.rows)
            else:
                idx = self._group_end(after_row)
            self.rows[idx:idx] = group
            touched.append(new_row["uid"])
            return new_row

        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                prev = old_text[i2 - 1]
            elif tag == "delete":
                for r in old_text[i1:i2]:
                    self._delete_with_attached(r, amd, "removed by substitution")
                    touched.append(r["uid"])
                prev = old_text[i2 - 1]
            elif tag == "insert":
                for nr in new_text[j1:j2]:
                    prev = insert_new(nr, prev)
            else:  # replace
                olds, news = old_text[i1:i2], new_text[j1:j2]
                k = 0
                while k < min(len(olds), len(news)) and olds[k]["type"] == news[k]["type"]:
                    o, nr = olds[k], news[k]
                    old_vis = model.visible_text(o)
                    for s in o["segments"]:
                        if s["deleted_by"] is None:
                            s["deleted_by"] = amd
                    o["segments"].append(model.seg(model.visible_text(nr), added_by=amd))
                    self._change(o, amd, "substituted", f"'{old_vis}' replaced")
                    self.sync_attached(o, amd)
                    touched.append(o["uid"])
                    prev = o
                    k += 1
                for o in olds[k:]:
                    self._delete_with_attached(o, amd, "removed by substitution")
                    touched.append(o["uid"])
                    prev = o if prev is None or self._idx(o["uid"]) > self._idx(prev["uid"]) else prev
                for nr in news[k:]:
                    prev = insert_new(nr, prev)
        # unreferenced new tables/figures go after the last affected row
        if new_tail:
            last = prev
            for r in new_tail:
                idx = self._group_end(last) if last else len(self.rows)
                self.rows.insert(idx, r)
                touched.append(r["uid"])
        return touched

    def op_insert_node(self, instr, amd):
        t = instr.get("target") or {}
        content = instr.get("content") or []
        if not content:
            raise AmendError("No content to insert was found after the instruction.")
        pos = instr["params"].get("pos", "after")
        kind, key = t.get("kind"), t.get("key")
        if kind == "table" and (t.get("note") or t.get("notes_block")):
            text = " ".join(b["text"] for b in content if b["kind"] == "text")
            return self.table_note_insert(t["label"], t.get("note"), text, amd, number_existing=instr["params"].get("number_existing_note"))
        if kind == "table" and re.fullmatch(r"(?:new\s+)?(?:table\s+)?rows?", str(instr["params"].get("what") or "").strip(), re.I):
            return self.table_row_insert(t, content, pos, amd)
        default = {"key": key, "display": key} if kind in ("clause", "annex") and key else None
        if kind == "note" and key:
            default = {"key": key, "display": key}
        new_rows, tables, figures = self.content_rows(content, default or {"key": "0", "display": "-"}, amd)
        msgs = []
        new_rows = self._register_defs(new_rows, tables, figures, amd, msgs)
        if not new_rows:
            if msgs:
                return [], "; ".join(msgs)
            raise AmendError("The content to insert could not be read.")
        # find position
        if kind in ("table", "figure"):
            anchor_rows = self.label_rows(t["label"])
            if not anchor_rows:
                raise AmendError(f"{t['label']} (the insertion point) was not found.")
            idx = self._group_end(anchor_rows[-1]) if pos != "before" else self._idx(anchor_rows[0]["uid"])
        elif kind in ("clause", "annex", "note") and key:
            tree = self.clause_rows(key)
            std = (self.doc["amendments"].get(amd) or {}).get("std")
            first = next((b["text"] for b in content if b["kind"] == "text"), "")
            nm = re.match(r"\s*ANNEX(?:URE)?\s+([A-Z])\b", first, re.I)
            if (not tree and kind == "annex" and pos != "before" and re.fullmatch(r"[A-Z]", str(key))
                    and nm and ord(nm.group(1).upper()) == ord(str(key)) + 1
                    and not any(r["type"] == "heading" and re.match(r"(?:[^:]*::)?" + re.escape(nm.group(1).upper()) + r"$", str(r["key"])) for r in self.rows)):
                # "Insert Annex C after Annex B" where Annex B is the committee list / list of referred standards, which the checklist
                # leaves out: the new annex goes to the end of the document (of the referred document, when it is one)
                mine = [i for i, r in enumerate(self.rows) if r.get("origin_std") == std] if std else []
                idx = (mine[-1] + 1) if mine else len(self.rows)
                while idx < len(self.rows) and self.rows[idx].get("attached_to") and (not std or self.rows[idx].get("origin_std") == std):
                    idx += 1
                self.rows[idx:idx] = new_rows
                return [r["uid"] for r in new_rows], (f"{len([r for r in new_rows if r['type'] == 'sentence'])} sentence(s) added at the end"
                                                      f"{' of ' + std if std else ''}: Annex {key} (the insertion point) is not part of the checklist "
                                                      "(committee list or list of referred standards)")
            if not tree:
                raise AmendError(f"Clause {key} (the insertion point) was not found in the document.")
            pos_map = {r["uid"]: i for i, r in enumerate(self.rows)}
            if pos == "before":
                idx = min(pos_map[r["uid"]] for r in tree)
            elif pos == "start":
                heads = [r for r in tree if r["type"] == "heading" and r["key"] == key]
                idx = (pos_map[heads[0]["uid"]] + 1) if heads else min(pos_map[r["uid"]] for r in tree)
            else:
                idx = max(pos_map[r["uid"]] for r in tree) + 1
                while idx < len(self.rows) and self.rows[idx].get("attached_to") in {r["uid"] for r in tree}:
                    idx += 1
        elif not kind and re.match(r"^\s*ANNEX(?:URE)?\s+[A-Z]\b", next((b["text"] for b in content if b["kind"] == "text"), ""), re.I):
            idx = len(self.rows)                              # "Add the following annex:" / "... at the end" with a new annex heading
        else:
            raise AmendError("The place where the new content is to be inserted could not be identified.")
        self.rows[idx:idx] = new_rows
        return [r["uid"] for r in new_rows], f"{len([r for r in new_rows if r['type'] == 'sentence'])} sentence(s) added"

    def _find_target_row(self, target, text, amd):
        rows = self._scope_rows(target)
        for r in rows:
            loc = find_in_row(r, text)
            if loc:
                return r, loc, _count_in_rows(rows, text)
        if (target or {}).get("item"):                 # the item letter / line the header names is only a hint: look in the whole clause
            rows = self._scope_rows({k: v for k, v in target.items() if k != "item"})
            for r in rows:
                loc = find_in_row(r, text)
                if loc:
                    return r, loc, _count_in_rows(rows, text)
        return None, None, 0

    @staticmethod
    def _cell_hint(hint, rows):
        """'Sl No. (v), col 5' / 'Sl No. iii) a), col 7' -> (row index or None, column index or None, labels given).
        The serial number may sit in the first cell on its own ('iii)') or in front of the text of the first cell
        ('v) Total sulphur ...', then the first two printed columns share one cell); sub-rows ('a)') follow their row."""
        h = hint or ""
        cm = re.search(r"\bcol(?:umn)?s?\.?\s*(\d+)", h, re.I)
        col = int(cm.group(1)) if cm else None
        sm = re.search(r"\bS[l1I]\.?\s*No\.?s?\.?\s*(.*?)(?:,?\s*\bcol|$)", h, re.I)
        labels = re.findall(r"\(?\s*([A-Za-z]{1,4}|\d{1,2})\s*\)", sm.group(1)) if sm else []

        def lab(l):
            return re.compile(r"^\(?\s*" + re.escape(l) + r"\s*\)(?:\s|$)", re.I)
        ri = None
        if labels:
            for i, row in enumerate(rows):
                if row and lab(labels[0]).match((row[0] or "").strip()):
                    ri = i
                    break
            if ri is not None and len(labels) > 1:
                for j in range(ri + 1, len(rows)):
                    if any(c and lab(labels[1]).match(c.strip()) for c in rows[j][:2]):
                        ri = j
                        break
                    if rows[j] and (rows[j][0] or "").strip() and lab(labels[0]).match((rows[j][0] or "").strip()) is None and re.match(r"^\(?\w{1,4}\)", rows[j][0].strip()):
                        break                                              # the next serial number: the sub-row is not there
        ci = None
        if col is not None and ri is not None:
            first = (rows[ri][0] or "").strip() if rows[ri] else ""
            merged = bool(re.match(r"^\(?\w{1,4}\)\s+\S{3,}", first))        # serial number + characteristic in one cell
            ci = col - 2 if merged else col - 1
            if ci < 0 or ci >= len(rows[ri]):
                ci = None
        return ri, ci, bool(labels)

    def _table_cells_replace(self, label, old, new, amd, hint=None):
        rows = self.label_rows(label)
        if not rows:
            raise AmendError(f"{label} was not found in the document.")
        cur = None
        for r in rows:
            cur = model.current_version(r)
            if cur:
                break
        if not cur:
            raise AmendError(f"{label} has been deleted by an earlier amendment.")
        content = deepcopy(cur["content"])
        if not content.get("rows") and content.get("image"):
            # a scanned table kept as a picture: there are no cells to edit.  The instruction is kept, visibly, under the table.
            what = (f"'{old}' to be substituted by '{new}'" if new else f"'{old}' to be deleted")
            for r in rows:
                r.setdefault("annotations", []).append({"amd": amd, "text": f"{label}: {what} (the table is a picture and was not edited)", "images": []})
                self._change(r, amd, "modified", f"{label}: {what} (picture, not edited)")
            return [r["uid"] for r in rows], f"{label} is a picture: the change is recorded under the table, not made in it"
        rx = flex_regex(old)
        changed = []
        hri, hci, hlabels = self._cell_hint(hint, content["rows"]) if hint else (None, None, False)
        restrict = hri is not None
        if hlabels and not restrict:
            hits = sum(1 for row in content["rows"] for cell in row if rx.search(cell))
            if hits != 1:
                raise AmendError(f"The row named in the instruction ({hint}) was not found in {label}, and '{old}' occurs {hits} times in it.")
        scope = [(ri, row) for ri, row in enumerate(content["rows"]) if not restrict or ri == hri]
        if restrict and hci is not None:                                 # the named column first, then (only if it holds the text once) the rest of the row
            row = content["rows"][hri]
            if rx.search(row[hci]):
                scope = [(hri, [c if k == hci else "" for k, c in enumerate(row)])]
            elif sum(1 for c in row if rx.search(c)) > 1:
                raise AmendError(f"'{old}' was not found in the named column ({hint}) and occurs more than once in that row of {label}.")
            elif any(rx.search(c) for c in row):
                FUZZY.append((hint, "the only cell of that row holding '" + old + "'"))
        for ri, row in scope:
            for ci, cell in enumerate(row):
                if rx.search(cell):
                    content["rows"][ri][ci] = rx.sub(new if new is not None else "", cell, count=1)
                    changed.append([ri, ci])
                    if restrict:
                        break
            if restrict and changed:
                break
        if not changed:                                                  # scanned table: OCR look-alikes / near matches
            for ri, row in scope:
                row = content["rows"][ri]
                for ci, cell in enumerate(row):
                    span = None
                    m = ocr_regex(old).search(cell) if len(old.strip()) >= 3 else None
                    span = m.span() if m else (fuzzy_find(cell, old) if len(old.strip()) >= 8 else None)
                    if span:
                        FUZZY.append((old, cell[span[0]:span[1]]))
                        row[ci] = cell[:span[0]] + (new or "") + cell[span[1]:]
                        changed.append([ri, ci])
                        break
                if changed:
                    break
        changed_notes = []
        if not changed:
            for ni, nt in enumerate(content.get("notes") or []):
                if rx.search(nt["text"]):
                    nt["text"] = rx.sub(new if new is not None else "", nt["text"], count=1)
                    changed_notes.append(ni)
                    break
        if not changed and not changed_notes:
            where = f"the row / column named ({hint}) of {label}" if restrict else label
            raise AmendError(f"The text '{old}' was not found in {where}" + (" (the scanned cell may have been misread: check it and edit it by hand)." if restrict else "."))
        self.replace_table(label, content, amd, changed_cells=changed, changed_notes=changed_notes)
        return [r["uid"] for r in rows], (f"{len(changed)} cell(s) of {label} changed" if changed else f"note of {label} changed")

    def op_replace_text(self, instr, amd):
        t = instr["target"]
        old, new = instr["params"]["old"], instr["params"]["new"]
        if t.get("kind") == "table":
            if t.get("note"):
                return self.table_note_replace(t["label"], t["note"], old, new, amd)
            return self._table_cells_replace(t["label"], old, new, amd, hint=t.get("cell_hint"))
        row, loc, count = self._find_target_row(t, old, amd)
        if row is None:
            raise AmendError(f"The text '{old}' was not found in {self._where(t)}.")
        edit_range(row, loc[0], loc[1], amd, new_text=new)
        self._change(row, amd, "substituted", f"'{old}' → '{new}'")
        self.sync_attached(row, amd)
        msg = "text substituted"
        if count > 1:
            msg += f" (the text occurs {count} times in {self._where(t)}; the first occurrence was changed)"
        return [row["uid"]], msg

    def op_delete_text(self, instr, amd):
        t, old = instr["target"], instr["params"]["old"]
        row, loc, count = self._find_target_row(t, old, amd)
        if row is None:
            raise AmendError(f"The text '{old}' was not found in {self._where(t)}.")
        edit_range(row, loc[0], loc[1], amd, new_text=None)
        self._change(row, amd, "words deleted", f"'{old}' deleted")
        self.sync_attached(row, amd)
        msg = "text deleted"
        if count > 1:
            msg += f" (occurs {count} times; the first occurrence was changed)"
        return [row["uid"]], msg

    def op_insert_text(self, instr, amd):
        t, p = instr["target"], instr["params"]
        new, pos, anchor = p["new"], p["pos"], p.get("anchor", "")
        if pos == "end" or not anchor:
            rows = [r for r in self._scope_rows(t) if r["type"] == "sentence"]
            if not rows:
                raise AmendError(f"Nothing to append to in {self._where(t)}.")
            row = rows[0] if len(rows) == 1 else [r for r in rows if r["kind"] == "clause"][-1] if any(r["kind"] == "clause" for r in rows) else rows[-1]
            insert_at(row, len(_raw_visible(row)), (" " if not new.startswith(" ") else "") + new, amd)
            self._change(row, amd, "inserted", f"'{new}' added")
            self.sync_attached(row, amd)
            return [row["uid"]], "text added at the end"
        row, loc, _ = self._find_target_row(t, anchor, amd)
        if row is None:
            raise AmendError(f"The words '{anchor}' were not found in {self._where(t)}.")
        offset = loc[1] if pos == "after" else loc[0]
        vis = _raw_visible(row)
        txt = new
        if pos == "after" and not txt.startswith((" ", ",", ".", ";", ":", ")")) and offset < len(vis) + 1:
            txt = " " + txt
        if pos == "before" and not txt.endswith((" ", "(")):
            txt = txt + " "
        insert_at(row, offset, txt, amd)
        self._change(row, amd, "inserted", f"'{new}' inserted {pos} '{anchor}'")
        self.sync_attached(row, amd)
        return [row["uid"]], "text inserted"

    def op_delete_sentence(self, instr, amd):
        t, p = instr["target"], instr["params"]
        rows = [r for r in self._scope_rows(t) if r["type"] == "sentence"]
        if p.get("text"):
            for r in rows:
                if norm(model.visible_text(r)) == norm(p["text"]):
                    self._delete_with_attached(r, amd, "sentence deleted")
                    return [r["uid"]], "sentence struck off"
            for r in rows:
                loc = find_in_row(r, p["text"])
                if loc:
                    edit_range(r, loc[0], loc[1], amd, new_text=None)
                    self._change(r, amd, "words deleted", "part of sentence deleted")
                    self.sync_attached(r, amd)
                    return [r["uid"]], "words struck off"
            raise AmendError(f"The sentence was not found in {self._where(t)}.")
        own = [r for r in rows if r["kind"] == "clause"] or rows
        if not own:
            raise AmendError(f"No sentence found in {self._where(t)}.")
        order = {"first": 0, "second": 1, "third": 2, "last": -1}[p["ordinal"]]
        try:
            r = own[order]
        except IndexError:
            raise AmendError(f"There is no {p['ordinal']} sentence in {self._where(t)}.")
        self._delete_with_attached(r, amd, f"{p['ordinal']} sentence deleted")
        return [r["uid"]], f"{p['ordinal']} sentence struck off"

    # ---- Annex lists of referred standards ("IS No. | Title" rows) --------------------
    _ENTRY = re.compile(r"^\s*(?:IS\s*|ISO\s*|IEC\s*)?(\d+)\b")

    @staticmethod
    def _full_text(row):
        return "".join(s["text"] for s in row["segments"]).strip()

    def _entry_rows(self, key):
        return [r for r in self.rows if r["type"] == "sentence" and r["key"] == key and r["kind"] == "clause" and r.get("clause_no", "").startswith("Annex")]

    def _entry_no(self, row):
        m = self._ENTRY.match(self._full_text(row))
        return int(m.group(1)) if m else None

    # Annex lists scanned as running text: several entries ("1344 : 1981 Title ... 1727 : 1967 Title ...") share one row.
    _ENTRY_START = re.compile(r"(?:(?<=\s)|^)(\d{3,6})(?=\s*:\s*(?:19|20)\d{2}\b|\s+(?:19|20)\d{2}\s|\s+[A-Z][a-z]{2})")

    def _starts(self, vis):
        return [(m.start(1), int(m.group(1))) for m in self._ENTRY_START.finditer(vis)
                if not vis[:m.start(1)].rstrip().endswith(":")]           # '(Part 3) : 1992 Determination' - the year is not a standard

    def _find_entry(self, rows, num):
        """('row', [rows]) for a row of its own, ('inline', [(row, start, end)]) for an entry inside a run-together row, or None."""
        for i, r in enumerate(rows):
            if self._entry_no(r) == num and not model.row_deleted(r) and len(self._starts(_raw_visible(r))) <= 1:
                grp = [r]
                j = i + 1
                while j < len(rows) and self._entry_no(rows[j]) is None:
                    grp.append(rows[j])
                    j += 1
                return "row", grp
        for i, r in enumerate(rows):
            if model.row_deleted(r):
                continue
            vis = _raw_visible(r)
            st = self._starts(vis)
            for k, (pos, n) in enumerate(st):
                if n != num:
                    continue
                if k + 1 < len(st):
                    return "inline", [(r, pos, st[k + 1][0])]
                pieces = [(r, pos, len(vis))]
                for r2 in rows[i + 1:]:                                  # the entry runs on into the next row
                    v2 = _raw_visible(r2)
                    s2 = self._starts(v2)
                    if s2:
                        if s2[0][0] > 0:
                            pieces.append((r2, 0, s2[0][0]))
                        break
                    pieces.append((r2, 0, len(v2)))
                return "inline", pieces
        return None

    def entries_delete(self, key, entries, amd):
        rows = self._entry_rows(key)
        if not rows:
            raise AmendError(f"Annex {key} has no list entries.")
        done, missing = [], []
        for e in entries:
            m = re.match(r"^(\d+)(?:\s*\(\s*(Part[^)]*)\))?", e)
            num = int(m.group(1))
            part = (m.group(2) or "").strip()
            found = self._find_entry(rows, num)
            if found is None:
                missing.append(e)
                continue
            if found[0] == "inline":
                if part:
                    missing.append(e)                                    # a Part of an entry inside running text: not attempted
                    continue
                for r, a, b in found[1]:
                    edit_range(r, a, b, amd, new_text=None)
                    self._change(r, amd, "words deleted", f"entry {num} deleted")
                    done.append(r["uid"])
                continue
            grp = found[1]
            if part:
                grp = [r for r in grp[1:] if re.match(r"^\(\s*" + re.escape(part), self._full_text(r), re.I)] or grp[1:2]
            for r in grp:
                self._delete_row(r, amd, "entry deleted")
                done.append(r["uid"])
        if missing and not done:
            raise AmendError("Entries for " + ", ".join("IS " + m for m in missing) + f" were not found in Annex {key}.")
        msg = f"{len(done)} entr{'y' if len(done) == 1 else 'ies'} struck off"
        if missing:
            msg += "; not found: " + ", ".join("IS " + m for m in missing)
        return done, msg

    _NEW_ENTRY = re.compile(r"\s+(?=\d{3,6}\s*:\s*(?:19|20)\d{2}\b)")

    def _entry_lines(self, content):
        out = []
        for b in content:
            if b["kind"] == "text" and b["text"].strip() and not re.match(r"^IS\s*No\.?\s*Title$", b["text"].strip(), re.I):
                t = re.sub(r"^IS\s*No\.?\s*Title\s+", "", b["text"].strip())
                out.extend(x.strip() for x in self._NEW_ENTRY.split(t) if x.strip())     # two entries printed one after the other
        return out

    def op_replace_entries(self, instr, amd):
        t = instr.get("target") or {}
        key = t.get("key") or "A"
        lines = self._entry_lines(instr.get("content") or [])
        if not lines:
            raise AmendError("No replacement entries were found after the instruction.")
        rows = self._entry_rows(key)
        if not rows:
            raise AmendError(f"Annex {key} has no list entries.")
        touched, missing = [], []
        olds = [int(x) for x in (instr["params"].get("old_entries") or [])]
        by_pos = olds if len(olds) == len(lines) else []        # "in place of the existing 4905 and 11562": first replaces first, second second
        for k, ln in enumerate(lines):
            m = self._ENTRY.match(ln)
            if not m:
                missing.append(ln[:30])
                continue
            own = int(m.group(1))
            num = by_pos[k] if by_pos else own
            found = self._find_entry(rows, num) or (self._find_entry(rows, own) if own != num else None)    # OCR may have misread the printed old number
            if found is None:
                missing.append(f"IS {num}")
                continue
            if found[0] == "inline":
                (r0, a0, b0), rest = found[1][0], found[1][1:]
                old = _raw_visible(r0)[a0:b0].strip()
                edit_range(r0, a0, b0, amd, new_text=ln + " ")
                for r, a, b in rest:
                    edit_range(r, a, b, amd, new_text=None)
                self._change(r0, amd, "substituted", f"'{old[:80]}' replaced")
                touched.append(r0["uid"])
                continue
            row = found[1][0]
            old = model.visible_text(row)
            for s in row["segments"]:
                if s["deleted_by"] is None:
                    s["deleted_by"] = amd
            row["segments"].append(model.seg(ln, added_by=amd))
            self._change(row, amd, "substituted", f"'{old}' replaced")
            touched.append(row["uid"])
        if not touched:
            raise AmendError("The standards to be substituted (" + ", ".join(missing) + f") were not found in Annex {key}.")
        msg = f"{len(touched)} entr{'y' if len(touched) == 1 else 'ies'} substituted"
        if missing:
            msg += "; not found: " + ", ".join(missing)
        return touched, msg

    def op_insert_entries(self, instr, amd):
        t, p = instr.get("target") or {}, instr["params"]
        key = t.get("key") or "A"
        lines = self._entry_lines(instr.get("content") or [])
        if not lines:
            raise AmendError("No entries to insert were found after the instruction.")
        rows = self._entry_rows(key)
        if not rows:
            raise AmendError(f"Annex {key} has no list entries.")
        proto = rows[-1]
        touched = []
        for ln in lines:
            m = self._ENTRY.match(ln)
            num = int(m.group(1)) if m else None
            at = None
            if p.get("pos") == "ordered" and num is not None:
                # after the last row of the last entry whose number is not greater than the new one
                last = None
                for r in rows:
                    n = self._entry_no(r)
                    if n is not None and n <= num:
                        last = r
                    elif n is not None and n > num:
                        break
                    elif n is None and last is not None and rows.index(r) > rows.index(last):
                        pass
                if last is not None:
                    pos_last = rows.index(last)
                    j = pos_last + 1
                    while j < len(rows) and self._entry_no(rows[j]) is None:
                        pos_last = j
                        j += 1
                    at = rows[pos_last]
            if at is None:
                at = rows[-1]
            new = model.make_text_row(self.uid(), "sentence", proto["clause_no"], key, ln, kind="clause", level=proto.get("level", 1),
                                      added_by=amd, stage=self.stage, origin=self._origin(amd))
            self.rows.insert(self._group_end(at), new)
            rows = self._entry_rows(key)
            touched.append(new["uid"])
        return touched, f"{len(touched)} entr{'y' if len(touched) == 1 else 'ies'} added to Annex {key}"

    # ---- sentence substitution / figure changes ------------------------------------
    def op_replace_sentence(self, instr, amd):
        t, p = instr["target"], instr["params"]
        content = instr.get("content") or []
        if not content:
            raise AmendError("No replacement sentence was found after the instruction.")
        key = t.get("key")
        if not key:
            raise AmendError("The clause could not be identified.")
        rows = [r for r in self.clause_rows(key, own_only=True) if r["type"] == "sentence" and not model.row_deleted(r)]
        if t.get("item"):
            rows = [r for r in rows if r["kind"] == "list" and r["clause_no"].endswith(f"({t['item']})")]
        else:
            rows = [r for r in rows if r["kind"] == "clause"] or rows
        if not rows:
            raise AmendError(f"Clause {key} has no sentences to substitute.")
        o = p.get("ordinal", 1)
        n_old = int(p.get("count") or 1)
        try:
            old = rows[o - 1] if o > 0 else rows[o]
            olds = rows[o - 1:o - 1 + n_old] if o > 0 else [old]
        except IndexError:
            raise AmendError(f"There is no sentence number {o} in clause {key}.")
        if len(olds) < n_old:
            raise AmendError(f"Clause {key} has only {len(rows)} sentence(s); the instruction replaces sentences {o} to {o + n_old - 1}.")
        disp = old["clause_no"].split(" ")[0] if old["kind"] != "clause" else old["clause_no"]
        new_rows, tables, figures = self.content_rows([b for b in content if b["kind"] == "text"], {"key": key, "display": disp}, amd)
        msgs = []
        new_rows = self._register_defs(new_rows, tables, figures, amd, msgs)
        if not [r for r in new_rows if r["type"] == "sentence"]:
            raise AmendError("The replacement sentence could not be read.")
        touched = self._align_and_apply(olds, new_rows, amd)
        return touched, f"sentence {o}" + (f" to {o + n_old - 1}" if n_old > 1 else "") + f" of clause {key} substituted"

    def op_figure_change(self, instr, amd):
        t, p = instr["target"], instr["params"]
        label = t.get("label")
        rows = [r for r in self.label_rows(label) if not model.row_deleted(r)]
        if not rows:
            raise AmendError(f"{label} was not found in the document.")
        imgs = [b.get("image") or b.get("path") for b in instr.get("content") or [] if b.get("image") or b.get("path")]
        for r in rows:
            r.setdefault("annotations", []).append({"amd": amd, "text": p.get("text", "Figure modified"), "images": imgs})
            self._change(r, amd, "modified", p.get("text", "figure modified"))
        return [r["uid"] for r in rows], f"{label}: change recorded under the figure (drawing not edited automatically)"

    def op_renumber(self, instr, amd):
        t, new = instr["target"], instr["params"]["new_key"]
        key = t.get("key")
        rows = [r for r in self.rows if r["key"] and in_tree(r["key"], key)]
        if not rows:
            raise AmendError(f"Clause {key} was not found.")
        for r in rows:
            old_no = r["clause_no"]
            r["key"] = new + r["key"][len(key):]
            r["clause_no"] = new + r["clause_no"][len(key):] if r["clause_no"].startswith(key) else r["clause_no"]
            self._change(r, amd, "renumbered", f"{old_no} → {r['clause_no']}")
        return [r["uid"] for r in rows], f"clause {key} renumbered as {new}"

    @staticmethod
    def _where(t):
        if not t:
            return "the document"
        if t.get("kind") == "table" or t.get("kind") == "figure":
            return t.get("label", "the table")
        if t.get("key"):
            return f"clause {t['key']}"
        return "the document"

    # ---- driver --------------------------------------------------------------------
    def apply_instruction(self, instr, amd):
        action = instr["action"]
        fn = {
            "delete_node": self.op_delete_node, "replace_node": self.op_replace_node, "insert_node": self.op_insert_node,
            "replace_text": self.op_replace_text, "delete_text": self.op_delete_text, "insert_text": self.op_insert_text,
            "delete_sentence": self.op_delete_sentence, "renumber": self.op_renumber,
            "replace_sentence": self.op_replace_sentence, "replace_entries": self.op_replace_entries,
            "insert_entries": self.op_insert_entries, "figure_change": self.op_figure_change,
        }.get(action)
        entry = {"amd": amd, "idx": instr["idx"], "action": action, "header": instr.get("header", ""), "raw": instr.get("raw", ""),
                 "parser": instr.get("parser", "rules"), "status": "failed", "message": "", "rows": []}
        if fn is None:
            entry["message"] = instr.get("note") or "Instruction not understood."
            return entry
        snapshot_rows, snapshot_tables, snapshot_figs = deepcopy(self.rows), deepcopy(self.doc["tables"]), deepcopy(self.doc["figures"])
        del FUZZY[:]
        try:
            rows, msg = fn(instr, amd)
            entry.update(status="applied", message=msg, rows=rows)
            if FUZZY:
                entry["check"] = True
                entry["message"] += " - CHECK: the printed words did not match exactly (OCR); " + "; ".join(
                    f"'{a}' was taken to be '{b}'" for a, b in FUZZY[:3])
        except AmendError as e:
            self._restore(snapshot_rows, snapshot_tables, snapshot_figs)
            entry["message"] = str(e)
            p = instr.get("params") or {}
            needle = (p.get("old") or p.get("anchor") or p.get("text") or "").strip()
            if action in _TEXT_OPS and len(needle) >= 6:        # only when the words themselves prove the place
                again = self._retry_with_look_alike_clause(fn, instr, amd, snapshot_rows, snapshot_tables, snapshot_figs)
                if again:
                    entry.update(status="applied", check=True, message=again[1], rows=again[0])
        except Exception as e:  # never let one bad instruction stop the run
            self._restore(snapshot_rows, snapshot_tables, snapshot_figs)
            entry["message"] = f"Internal error while applying: {e}"
        return entry

    def _retry_with_look_alike_clause(self, fn, instr, amd, rows, tables, figs):
        """A header number damaged by OCR ('clause 8.8' for 5.5): try the clause numbers one look-alike digit away, and accept
        one only when the words of the instruction are really found in it (and in no other candidate)."""
        t = instr.get("target") or {}
        key = t.get("key")
        pristine = (deepcopy(rows), deepcopy(tables), deepcopy(figs))       # the snapshot's objects are live in self.rows: keep a copy of its state

        def back():
            self._restore(deepcopy(pristine[0]), deepcopy(pristine[1]), deepcopy(pristine[2]))

        if t.get("kind") not in ("clause", "note") or not key:
            return None
        hits = []
        for alt in _look_alikes(key):
            if not self.clause_rows(alt, own_only=True):
                continue
            ins2 = {**instr, "target": {**t, "key": alt}}
            del FUZZY[:]
            try:
                r, msg = fn(ins2, amd)
                hits.append((alt, r, msg))
            except AmendError:
                pass
            finally:
                back()
        if not hits and "." in key:                              # B.5.5.1 was not recognised as a clause of its own: look in the clause it belongs to
            anc = key.rsplit(".", 1)[0]
            while "." in anc and not self.clause_rows(anc, own_only=True):
                anc = anc.rsplit(".", 1)[0]
            if self.clause_rows(anc, own_only=True):
                ins2 = {**instr, "target": {**t, "key": anc}}
                del FUZZY[:]
                try:
                    r, msg = fn(ins2, amd)
                    return r, f"{msg} - CHECK: clause {key} is not a separate clause in the document; applied within clause {anc}"
                except AmendError:
                    back()
        if len(hits) != 1:
            return None
        alt = hits[0][0]
        ins2 = {**instr, "target": {**t, "key": alt}}
        try:
            r, msg = fn(ins2, amd)
        except AmendError:
            back()
            return None
        return r, f"{msg} - CHECK: the header reads clause {key}, which is not in the document; applied to clause {alt} (look-alike digits, OCR)"

    def _restore(self, rows, tables, figs):
        self.rows[:] = rows
        self.doc["tables"] = tables
        self.doc["figures"] = figs

    def apply_amendment(self, amd_id, info, instructions):
        """`info` = registry entry (label, number, year, month ...)."""
        self.doc["amendments"][amd_id] = {**info, "id": amd_id, "stage": self.stage}
        entries = []
        for instr in instructions:
            if instr["action"] == "unparsed" and self.provider is not None:
                try:
                    ai = self.provider.interpret(instr)
                    if ai and ai.get("action") and ai["action"] != "unparsed":
                        instr = {**instr, **ai, "parser": "ai"}
                except Exception as e:  # provider problems must not break the run
                    instr = {**instr, "note": f"AI fallback failed: {e}"}
            entries.append(self.apply_instruction(instr, amd_id))
        self.doc["meta"]["uid_counter"] = self.uid.n
        self.doc["log"].extend(entries)
        return entries


def sort_amendments(amds):
    """Chronological order: (year, month), then amendment number, then upload order."""
    dated = [a for a in amds if a.get("year")]

    def when(a):
        """(year, month); an amendment whose date OCR could not read takes the date of the nearest earlier-numbered dated one."""
        if a.get("year"):
            return (a["year"], a.get("month") or 13)
        before = [d for d in dated if (d.get("number") or 0) < (a.get("number") or 0)]
        if before:
            d = max(before, key=lambda x: x.get("number") or 0)
            return (d["year"], d.get("month") or 13)
        return (0, 0) if a.get("number") else (9999, 13)

    def key(a):
        return (*when(a), a.get("number") or 9999, a.get("order", 0))
    return sorted(amds, key=key)


def apply_amendments(doc, amendments, provider=None, stage=2):
    """doc: Stage-1 document (deep-copied here).  amendments: list of dicts with
    id, label, number, year, month, instructions.  Returns a new Stage-2 document."""
    from .references import scan_document

    d = deepcopy(doc)
    d["log"], d["amendments"] = [], {}
    eng = Engine(d, provider=provider, stage=stage)
    for a in sort_amendments(amendments):
        info = {k: a.get(k) for k in ("label", "number", "year", "month", "file", "short")}
        eng.apply_amendment(a["id"], info, a["instructions"])
    d["references"] = scan_document(d, d["meta"].get("master_id", ""))
    d["unapplied"] = [e for e in d["log"] if e["status"] != "applied"]
    d["meta"]["stage"] = stage
    model.finalize(d)
    return d
