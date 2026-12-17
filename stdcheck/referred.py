"""Stages 3-8+: referred documents (odd stages) and their amendments (even stages).

    stage 3  referred documents, level 1        (blue)    inserted under every citing sentence
    stage 4  amendments to those documents      (purple)  applied only to what stage 3 pulled in
    stage 5  referred documents, level 2        (green)   cited from the content added at stages 3/4
    stage 6  amendments to the level-2 documents (orange)
    stage 7, 8, ...                              the chain stops when a level finds no new reference

Design
  * Every uploaded referred standard is parsed once with the stage-1 parser into its own *sub-document*
    (`ref_<slug>.json`).  Amendments to it are applied to that sub-document with the normal amendment engine.
  * A stage document is *built* from the stage-2 document plus the sub-documents; building is deterministic
    and cheap, so changing an upload at any level simply rebuilds the stages above it.
  * Rows copied from a sub-document get new uids, a namespaced `key` ("IS 456::8.2"), a `clause_no` prefixed with the
    standard ("IS 456: 8.2"), `origin_std`, `origin_level` and `inserted_under` (the citing row).  Nothing is ever
    written into the master rows, so stage 4+ changes can only touch referred content.
  * Amendment ids inside copied rows become "<id>@L<level>" and are registered with the stage of that level,
    which is what the exporters use for colour and tags.
"""
import re
from copy import deepcopy

from . import model
from .engine import apply_amendments, sort_amendments
from .patterns import in_tree
from .references import STD_RE, describe_locator, scan_document, std_key

MONTH_NAMES = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]


# ----------------------------------------------------------------------------- stage arithmetic
def ref_stage(level):
    return 2 * level + 1


def amd_stage(level):
    return 2 * level + 2


def levels_for_stage(stage):
    """(levels whose documents are inserted, levels whose amendments are applied) for a stage number >= 3."""
    return (stage - 1) // 2, (stage - 2) // 2


def stage_level(stage):
    return (stage - 1) // 2 if stage % 2 else (stage - 2) // 2


def slug_of(std):
    return re.sub(r"[^A-Za-z0-9]+", "_", std).strip("_") or "doc"


def short_std(std):
    return std


def amd_labels(a):
    n, mon, yr = a.get("number"), a.get("month"), a.get("year")
    when = f"{MONTH_NAMES[mon]} {yr}" if mon and yr else (str(yr) if yr else "date unknown")
    when_s = f"{MONTH_NAMES[mon][:3]} {yr}" if mon and yr else (str(yr) if yr else "no date")
    base = f"Amendment No. {n}" if n else a.get("filename", "amendment")
    return {"label": f"{base} ({when})", "short": f"Amd {n} ({when_s})" if n else f"{a.get('filename', 'amd')} ({when_s})"}


_YEAR = re.compile(r"[:\s](?P<y>(?:19|20)\d{2})\s*$")


def edition_year(text):
    """Year of the edition printed in 'IS 5484 : 2023' (None when there is none)."""
    m = _YEAR.search((text or "").strip())
    return m.group("y") if m else None


def _uploaded_id(std, edition):
    return f"{std} : {edition}" if std and edition else ""


def edition_note(cited_years, uploaded_id):
    """What to tell the person when the uploaded edition is not the one the citing standard names.
    Returns (kind, text): kind is 'newer' (uploaded is newer: it is used, as the newer edition governs even if the citing
    standard has not been updated yet), 'older' (uploaded is older than the one cited: check for a newer one) or ''."""
    up = edition_year(uploaded_id)
    cited = sorted({str(y) for y in (cited_years or []) if y})
    if not up or not cited:
        return "", ""
    latest = cited[-1]
    if up > latest:
        return "newer", (f"the citing standard names the {', '.join(cited)} edition; the {up} edition you uploaded is newer and is used "
                         "(a newer edition applies even where the citing standard has not been updated to name it)")
    if up < latest:
        return "older", (f"the citing standard names the {latest} edition but the {up} edition was uploaded; "
                         f"upload the {latest} edition (or a newer one) to check against the current requirements")
    return "", ""


def _norm_std(std):
    return re.sub(r"\s+", "", re.sub(r"^(?:IS/ISO|IS/IEC|ISO/IEC|IS|ISO|IEC)\s*", "", std or "", flags=re.I)).upper()


def detect_std(text):
    m = STD_RE.search(text or "")
    return std_key(m) if m else ""


def std_from_filename(fn):
    """'IS_456_2000.pdf' -> 'IS 456';  'IS_3025_Part_11_1983.pdf' -> 'IS 3025 (Part 11)'  (used when the document text carries no readable number)."""
    t = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", fn or "")
    m = re.search(r"\b(IS|ISO|IEC)[ _-]*(\d{1,6}[A-Z]?)(?:[ _-]*\(?Part[ _-]*(\d+)\)?)?", t.replace("_", " "), re.I)
    if not m:
        return ""
    out = f"{m.group(1).upper()} {m.group(2)}"
    return out + (f" (Part {m.group(3)})" if m.group(3) else "")


def same_std(a, b):
    return bool(a and b) and (a == b or _norm_std(a) == _norm_std(b))


# ----------------------------------------------------------------------------- requests
def request_state(entry, libdoc):
    """pending | uploaded | skipped | optional  (what the UI shows for a referred document)."""
    libdoc = libdoc or {}
    if libdoc.get("mode") == "skip" or libdoc.get("status") == "skipped":
        return "skipped"
    if libdoc.get("status") == "uploaded":
        return "uploaded"
    if entry.get("listed_only"):
        return "optional"
    return "pending"


def annotate_requests(registry, lib, level):
    out = []
    for std, e in registry.items():
        sl = slug_of(std)
        ld = lib["docs"].get(sl)
        kind, note = edition_note(e.get("years"), _uploaded_id(e.get("std"), (ld or {}).get("edition"))) if (ld or {}).get("status") == "uploaded" else ("", "")
        out.append({**e, "slug": sl, "level": e.get("level", level), "state": request_state(e, ld), "edition_kind": kind, "edition_note": note,
                    "lib": {k: ld.get(k) for k in ("status", "mode", "filename", "detected_id", "warnings")} if ld else None})
    return sorted(out, key=lambda x: x["std"])


# ----------------------------------------------------------------------------- selecting content of a sub-document
def _expand_ids(ident, to):
    if to and ident.isdigit() and to.isdigit() and 0 <= int(to) - int(ident) < 30:
        return [str(n) for n in range(int(ident), int(to) + 1)]
    return [ident] + ([to] if to else [])


_NOTE_NO = re.compile(r"\bNote\s*(\d+)?\s*$", re.I)


def _select_notes(sub, rows, loc):
    """Notes belonging to a clause / annex (note rows under that clause) or to a table (the notes printed under it).
    Returns the rows, or a reason (str) when the note cannot be placed."""
    sc, nid = loc.get("scope"), (str(loc["id"]) if loc.get("id") else None)
    if not sc:
        return "the citation does not say which clause or table the note belongs to"
    sid = str(sc["id"]).upper()
    cands = []                                            # (note number or None, row)
    if sc["kind"] in ("table", "figure"):
        label = ("Table " if sc["kind"] == "table" else "Figure ") + sid
        trow = next((r for r in rows if r["type"] == sc["kind"] and r["label"] == label), None)
        content = None
        if trow:
            vis = [v for v in trow["versions"] if v["deleted_by"] is None]
            content = (vis[-1] if vis else trow["versions"][-1])["content"]
        else:
            content = (sub["tables"] if sc["kind"] == "table" else sub["figures"]).get(label)
        if content is None:
            return f"{label} not found"
        for n, note in enumerate(content.get("notes") or [], 1):
            m = re.search(r"(\d+)\s*$", note.get("label", ""))
            row = model.make_text_row(f"lib:note:{label}:{n}", "sentence", f"{label} {note.get('label') or 'Note'}", "", note["text"], kind="note")
            cands.append((m.group(1) if m else None, row))
    else:
        for r in rows:
            if r["type"] == "sentence" and r.get("kind") == "note" and r["key"].upper() == sid and "footnote" not in r["clause_no"].lower():
                m = _NOTE_NO.search(r["clause_no"])
                cands.append((m.group(1) if m else None, r))
    if not cands:
        return f"no notes found under {sc['kind']} {sid}"
    if nid is None:
        return [r for _, r in cands]
    hit = [r for n, r in cands if n == nid]
    if not hit and len(cands) == 1 and cands[0][0] is None:      # a single, unnumbered "Note"
        hit = [cands[0][1]]
    return hit or f"there is no Note {nid} under {sc['kind']} {sid}"


_REFLIST_TITLE = re.compile(r"\b(?:(?:LIST\s+OF\s+(?:THE\s+)?)?(?:REFERRED|REFERENCED)\s+(?:INDIAN\s+)?STANDARDS|STANDARDS\s+REFERRED|LIST\s+OF\s+REFERENCES)\b", re.I)


def reference_list_rows(rows):
    """Rows of an annex that only lists the standards the document refers to ("Annex A  LIST OF REFERRED STANDARDS").
    Copying a referred document in full leaves them out: the list is not a requirement, and every entry would be cited again."""
    keys = [r["key"] for r in rows if r.get("type") == "heading" and str(r.get("clause_no", "")).lower().startswith(("annex", "appendix"))
            and _REFLIST_TITLE.search(model.visible_text(r) or "")]
    return {r["uid"] for r in rows if r.get("key") and any(in_tree(r["key"], k) for k in keys)}


def select_rows(sub, whole, locators):
    """Rows of `sub` that a citation points at. Returns (rows, unresolved_descriptions, parts)."""
    rows = sub["rows"]
    if whole:
        skip = reference_list_rows(rows)
        return [r for r in rows if r["uid"] not in skip], [], ["whole document" + (" (without its list of referred standards)" if skip else "")]
    pos = {r["uid"]: i for i, r in enumerate(rows)}
    text_rows = [r for r in rows if r["type"] in ("heading", "sentence") and r["key"]]
    chosen, unresolved, parts, extra = set(), [], [], []
    for loc in locators:
        kind, ident, to = loc["kind"], str(loc["id"]).upper(), (str(loc["to"]).upper() if loc.get("to") else None)
        desc = describe_locator(loc)
        if kind == "note":
            found = _select_notes(sub, rows, loc)
            if isinstance(found, str):
                unresolved.append(f"{desc} ({found})")
                continue
            for r in found:
                if r["uid"].startswith("lib:"):
                    extra.append(r)
                else:
                    chosen.add(r["uid"])
            parts.append(desc)
            continue
        if kind in ("clause", "annex"):
            first = [r for r in text_rows if in_tree(r["key"], ident)]
            if not first:
                unresolved.append(desc)
                continue
            lo, hi = min(pos[r["uid"]] for r in first), max(pos[r["uid"]] for r in first)
            fu = {r["uid"] for r in first}
            while hi + 1 < len(rows) and (rows[hi + 1].get("attached_to") in fu or
                                          (rows[hi + 1]["type"] in ("table", "figure") and rows[hi + 1].get("orphan"))):
                hi += 1                                   # tables / figures printed under the last sentence
            if to:
                last = [r for r in text_rows if in_tree(r["key"], to)]
                if last:
                    hi = max(hi, max(pos[r["uid"]] for r in last))
                for r in rows[lo:hi + 1]:
                    chosen.add(r["uid"])
            else:
                keep = {r["uid"] for r in first}
                for r in rows[lo:hi + 1]:
                    if r["uid"] in keep or r.get("attached_to") in keep or (r["type"] in ("table", "figure") and r.get("orphan")):
                        chosen.add(r["uid"])
            parts.append(desc)
        elif kind in ("table", "figure"):
            found_any = False
            for one in _expand_ids(ident, to):
                label = ("Table " if kind == "table" else "Figure ") + one
                hit = [r for r in rows if r["type"] == kind and r["label"] == label]
                if hit:
                    chosen.add(hit[0]["uid"])
                    found_any = True
                    continue
                lib = (sub["tables"] if kind == "table" else sub["figures"]).get(label)
                if lib:
                    row = model.make_attached_row("lib:" + label, kind, label, {"label": label, **lib}, None, label, "")
                    extra.append(row)
                    found_any = True
            if found_any:
                parts.append(desc)
            else:
                unresolved.append(desc)
        else:
            unresolved.append(desc)
    out = [r for r in rows if r["uid"] in chosen] + extra
    return out, unresolved, parts


# ----------------------------------------------------------------------------- building a stage document
class _Builder:
    def __init__(self, base, stage, lib, load_sub, provider):
        self.doc = deepcopy(base)
        self.stage = stage
        self.lib = lib
        self.load_sub = load_sub
        self.provider = provider
        self.rows = self.doc["rows"]
        self.uid = model.UidGen(self.doc["meta"].get("uid_counter", len(self.rows)))
        self.n_ins, self.n_amd = levels_for_stage(stage)
        self._subs = {}
        self.used = {}          # (slug, level) -> set of sub-doc uids that were copied
        self.amended_info = {}  # (slug, level) -> amended sub-doc (for its log)
        self.all_refs = {}
        self.insertions = []
        self.levels = []

    # ---- sub documents
    def sub(self, slug, level):
        amended = level <= self.n_amd
        key = (slug, amended)
        if key in self._subs:
            return self._subs[key]
        sub = self.load_sub(slug)
        if sub is None:
            self._subs[key] = None
            return None
        if amended:
            amds = [{**a, **amd_labels(a)} for a in (self.lib["docs"].get(slug, {}).get("amendments") or [])
                    if a.get("include", True) and not a.get("error")]
            if amds:
                sub = apply_amendments(sub, amds, provider=self.provider, stage=4)
        self._subs[key] = sub
        return sub

    # ---- positions
    def index(self, uid):
        for i, r in enumerate(self.rows):
            if r["uid"] == uid:
                return i
        raise KeyError(uid)

    def group_end(self, row):
        i = self.index(row["uid"]) + 1
        while i < len(self.rows) and (self.rows[i].get("attached_to") == row["uid"] or self.rows[i].get("inserted_under") == row["uid"]):
            i += 1
        return i

    def anchor_of(self, row):
        if row["type"] in ("table", "figure") and row.get("attached_to"):
            try:
                return self.rows[self.index(row["attached_to"])]
            except KeyError:
                return row
        return row

    # ---- registry
    def register_referred(self, std, level, year):
        key = f"R{level}:{std}"
        if key not in self.doc["amendments"]:
            self.doc["amendments"][key] = {"id": key, "label": f"{std}{(' : ' + year) if year else ''} (referred document)",
                                           "short": std, "stage": ref_stage(level), "kind": "referred", "level": level, "std": std}
        return key

    def register_sub_amendments(self, sub, std, level):
        for aid, info in (sub.get("amendments") or {}).items():
            new = f"{aid}@L{level}"
            if new not in self.doc["amendments"]:
                self.doc["amendments"][new] = {**info, "id": new, "stage": amd_stage(level), "kind": "referred_amendment", "std": std,
                                               "level": level, "label": f"{std}: {info.get('label', aid)}",
                                               "short": f"{std} {info.get('short') or info.get('label') or aid}"}

    # ---- cloning
    def clone(self, src, level, std, refkey, anchor_uid, uid_map):
        f = lambda x: None if x is None else f"{x}@L{level}"
        r = deepcopy(src)
        new_uid = self.uid()
        uid_map[src["uid"]] = new_uid
        r["uid"] = new_uid
        if r["type"] in ("heading", "sentence"):
            for s in r["segments"]:
                s["added_by"], s["deleted_by"] = f(s["added_by"]), f(s["deleted_by"])
        else:
            for v in r["versions"]:
                v["added_by"], v["deleted_by"] = f(v["added_by"]), f(v["deleted_by"])
        for ch in r.get("changes", []):
            ch["amd"] = f(ch["amd"])
            ch["stage"] = amd_stage(level)
        for an in r.get("annotations", []) or []:
            an["amd"] = f(an["amd"])
        r["added_by_row"] = f(src.get("added_by_row")) or refkey
        r["origin_stage"] = ref_stage(level)
        r["origin"] = std
        r["origin_std"] = std
        r["origin_level"] = level
        r["inserted_under"] = anchor_uid
        r["src_uid"] = src["uid"]
        r["refs"] = []
        r["key"] = f"{std}::{src['key']}" if src.get("key") else ""
        r["clause_no"] = f"{std}: {src['clause_no']}" if src.get("clause_no") else std
        r["attached_to"] = uid_map.get(src.get("attached_to"))
        r["orphan"] = False
        return r

    # ---- one insertion
    def insert(self, row, std, level, whole, locs, year, entry):
        slug = slug_of(std)
        sub = self.sub(slug, level)
        anchor = self.anchor_of(row)
        rec = {"level": level, "std": std, "anchor_uid": anchor["uid"], "clause_no": anchor["clause_no"], "rows": 0,
               "what": "whole document" if whole else "; ".join(describe_locator(l) for l in locs),
               "status": "inserted", "message": ""}
        if sub is None:
            rec.update(status="missing", message="document not uploaded")
            self.insertions.append(rec)
            return
        up_id = _uploaded_id(std, (sub.get("meta") or {}).get("edition")) or (sub.get("meta") or {}).get("master_id") or ""
        kind, note = edition_note((entry or {}).get("years") or ([year] if year else []), up_id)
        if kind:
            rec["edition"] = note
            if kind == "older":
                self.doc["warnings"].append(f"{std} (cited in {anchor['clause_no']}): {note}.")
        year = edition_year(up_id) or year               # the edition that is really used
        refkey = self.register_referred(std, level, year)
        self.register_sub_amendments(sub, std, level)
        sel, unresolved, parts = select_rows(sub, whole, locs)
        if unresolved:
            msg = "not found in the uploaded document: " + ", ".join(unresolved)
            self.doc["warnings"].append(f"{std} (cited in {anchor['clause_no']}): {msg}")
            rec["message"] = msg
        if not sel:
            rec["status"] = "not found"
            self.insertions.append(rec)
            return
        uid_map = {}
        new = [self.clone(s, level, std, refkey, anchor["uid"], uid_map) for s in sel]
        for s, n in zip(sel, new):
            n["attached_to"] = uid_map.get(s.get("attached_to"))
        self.used.setdefault((slug, level), set()).update(s["uid"] for s in sel)
        text = f"Referred document {std}{(' : ' + year) if year else ''} — " + ("complete document" if whole else ", ".join(parts)) + \
               f" (cited in {anchor['clause_no']})" + (f" — {note}" if kind == "newer" else "")
        banner = model.make_text_row(self.uid(), "heading", std, "", text, kind="heading", level=1, added_by=refkey,
                                     stage=ref_stage(level), origin=std)
        banner["segments"][0]["added_by"] = None
        banner.update(origin_std=std, origin_level=level, inserted_under=anchor["uid"], banner=True)
        block = [banner] + new
        pos = self.group_end(anchor)
        self.rows[pos:pos] = block
        rec["rows"] = len(new)
        self.insertions.append(rec)

    def pointer(self, row, std, level, first_clause, year):
        anchor = self.anchor_of(row)
        refkey = self.register_referred(std, level, year)
        text = f"Referred document {std} — complete text is reproduced under clause {first_clause}"
        banner = model.make_text_row(self.uid(), "heading", std, "", text, kind="heading", level=1, added_by=refkey,
                                     stage=ref_stage(level), origin=std)
        banner["segments"][0]["added_by"] = None
        banner.update(origin_std=std, origin_level=level, inserted_under=anchor["uid"], banner=True)
        self.rows[self.group_end(anchor):self.group_end(anchor)] = [banner]
        self.insertions.append({"level": level, "std": std, "anchor_uid": anchor["uid"], "clause_no": anchor["clause_no"], "rows": 0,
                                "what": "see earlier insertion", "status": "pointer", "message": f"reproduced under {first_clause}"})

    # ---- one level
    def run_level(self, level):
        master_id = self.doc["meta"].get("master_id", "")
        filt = (lambda r: r.get("origin_std") is None) if level == 1 else (lambda r, L=level - 1: r.get("origin_level") == L)
        reqs = scan_document(self.doc, master_id, row_filter=filt)
        for std, e in reqs.items():
            e["level"] = level
            e["slug"] = slug_of(std)
            if std in self.all_refs:
                old = self.all_refs[std]
                old["cited_in"].extend(c for c in e["cited_in"] if c not in old["cited_in"])
                for l in e["locators"]:
                    if l not in old["locators"]:
                        old["locators"].append(l)
                old["whole_document"] = old["whole_document"] or e["whole_document"]
                old["listed_only"] = old["listed_only"] and e["listed_only"]
                for y in e["years"]:
                    if y not in old["years"]:
                        old["years"].append(y)
            else:
                self.all_refs[std] = e
        targets = [r["uid"] for r in self.rows if filt(r) and r.get("refs")]
        whole_done = {}
        for uid in targets:
            row = self.rows[self.index(uid)]
            by_std = {}
            for m in row.get("refs", []):
                by_std.setdefault(m["std"], []).append(m)
            for std, mentions in by_std.items():
                entry = reqs.get(std) or self.all_refs.get(std) or {}
                ld = self.lib["docs"].get(slug_of(std)) or {}
                if ld.get("status") != "uploaded" or ld.get("mode") == "skip":
                    continue
                mode = ld.get("mode") or "auto"
                if mode == "auto" and entry.get("listed_only"):
                    mode = "whole"                           # uploaded although only listed in References: use all of it
                live = mentions if mode == "whole" else [m for m in mentions if not m["in_list"]]
                if not live:
                    continue
                year = (entry.get("years") or [None])[-1]
                want_whole = mode == "whole" or any(not m["locators"] for m in live)
                locs = []
                for m in live:
                    for l in m["locators"]:
                        if l not in locs:
                            locs.append(l)
                anchor = self.anchor_of(row)
                if std in whole_done:
                    self.pointer(row, std, level, whole_done[std], year)
                elif want_whole:
                    whole_done[std] = anchor["clause_no"]
                    self.insert(row, std, level, True, [], year, entry)
                else:
                    self.insert(row, std, level, False, locs, year, entry)
        # status of every request of this level
        inserted = {i["std"] for i in self.insertions if i["level"] == level and i["status"] in ("inserted", "pointer")}
        for std in reqs:
            e = self.all_refs[std]
            if e.get("status") == "inserted":      # already inserted at an earlier level
                continue
            ld = self.lib["docs"].get(slug_of(std))
            st = request_state(e, ld)
            e["status"] = "inserted" if std in inserted else ("uploaded, nothing cited found" if st == "uploaded" else st)
        self.levels.append({"level": level, "ref_stage": ref_stage(level), "amd_stage": amd_stage(level),
                            "requests": sorted(reqs), "inserted": sorted(inserted),
                            "pending": sorted(s for s in reqs if self.all_refs[s]["status"] == "pending")})

    def collect_logs(self):
        for (slug, level), uids in self.used.items():
            if level > self.n_amd:
                continue
            sub = self._subs.get((slug, True))
            if not sub:
                continue
            std = (self.lib["docs"].get(slug) or {}).get("std", slug)
            for e in sub.get("log", []):
                ent = {**e, "amd": f"{e['amd']}@L{level}", "std": std}
                if e["status"] == "applied" and e.get("rows") and not (set(e["rows"]) & uids):
                    ent["message"] = (e.get("message") or "") + " — outside the content cited by the master; not shown"
                    ent["outside"] = True
                self.doc["log"].append(ent)

    def build(self):
        d = self.doc
        d["insertions"], d["levels"] = [], []
        for level in range(1, self.n_ins + 1):
            self.run_level(level)
        d["insertions"] = self.insertions
        d["levels"] = self.levels
        self.collect_logs()
        d["unapplied"] = [e for e in d["log"] if e["status"] != "applied"]
        # references still to come (new citations inside the content added so far)
        nxt = {}
        if self.n_ins >= 1:
            nl = self.n_ins + 1
            nxt = scan_document(d, d["meta"].get("master_id", ""), row_filter=lambda r, L=self.n_ins: r.get("origin_level") == L)
            for std, e in nxt.items():
                e["level"] = nl
                e["slug"] = slug_of(std)
                e["status"] = request_state(e, self.lib["docs"].get(slug_of(std)))
        d["next_requests"] = nxt
        refs = dict(self.all_refs)
        for std, e in nxt.items():
            refs.setdefault(std, e)
        d["references"] = refs
        d["meta"]["stage"] = self.stage
        d["meta"]["uid_counter"] = self.uid.n
        model.finalize(d)
        return d


def build_stage(base, stage, lib, load_sub, provider=None):
    """base: the stage-2 document.  lib: {"docs": {slug: {...}}}.  load_sub(slug) -> sub-document or None."""
    if stage < 3:
        raise ValueError("stages below 3 are built by the amendment engine")
    return _Builder(base, stage, lib, load_sub, provider).build()
