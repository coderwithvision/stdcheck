"""Exporters: JSON, Excel (.xlsx) and Word (.docx) renderings of a processed document.

Common look
  * Three columns: Sr. No. | Clause No. | Requirement (sentence, table or figure)
  * Section / sub-section rows only carry the clause number and title (shaded, bold).
  * Deleted text stays visible: red + struck through.  New text: underlined in the stage colour.
  * Every changed row is shaded in the colour of the stage that changed it and carries a tag such as
    "[Amd 1 (Mar 2019): substituted]" so the user can see which amendment is responsible.
"""
import json
import os
import textwrap

from . import model
from . import equipment
from .classify import AUDIT_LABEL, CAT
from .references import describe_locator
from .config import DELETED_COLOR, HEADING_FILL, STAGE_COLORS, stage_color

ACTION_WORDS = {"deleted": "deleted", "substituted": "substituted", "modified": "modified", "renumbered": "renumbered",
                "added": "added", "inserted": "words inserted", "words deleted": "words deleted", "replaced": "replaced"}


# ----------------------------------------------------------------------------- shared helpers
def amd_short(doc, amd_id):
    info = doc["amendments"].get(amd_id, {})
    return info.get("short") or info.get("label") or amd_id


def amd_stage(doc, amd_id):
    return doc["amendments"].get(amd_id, {}).get("stage", 2)


def row_stage(doc, row):
    """Stage whose colour shades the row (the latest change wins)."""
    tags = model.row_tags(row)
    if not tags:
        return None
    return max(amd_stage(doc, t) for t in tags)


def segment_runs(doc, row):
    """[(text, style, amd_id)] with style in keep|ins|del."""
    runs = []
    for s in row["segments"]:
        if not s["text"]:
            continue
        if s["deleted_by"]:
            runs.append((s["text"], "del", s["deleted_by"]))
        elif s["added_by"]:
            runs.append((s["text"], "ins", s["added_by"]))
        else:
            runs.append((s["text"], "keep", None))
    return runs


def change_tags(doc, row):
    """['Amd 1 (Mar 2019): substituted', ...] in chronological order of the amendments."""
    acts = {}
    if row.get("added_by_row"):
        acts.setdefault(row["added_by_row"], set()).add("added")
    for ch in row.get("changes", []):
        acts.setdefault(ch["amd"], set()).add(ACTION_WORDS.get(ch["action"], ch["action"]))
    # fall back to what the segments/versions say for amendments without an explicit change record
    items = row["segments"] if row["type"] in ("heading", "sentence") else row["versions"]
    for it in items:
        if it["added_by"] and it["added_by"] not in acts:
            acts.setdefault(it["added_by"], set()).add("inserted")
        if it["deleted_by"] and it["deleted_by"] not in acts:
            acts.setdefault(it["deleted_by"], set()).add("deleted")
    order = list(doc["amendments"].keys())
    out = []
    for amd in sorted(acts, key=lambda a: order.index(a) if a in order else 99):
        words = sorted(acts[amd])
        if "added" in words:
            words = ["added"]
        out.append(f"{amd_short(doc, amd)}: {', '.join(words)}")
    return out


def table_grid(content, maxw=26):
    """Plain-text grid for a table (used in Excel cells)."""
    rows = content.get("rows", [])
    if not rows:
        return ["[table content could not be extracted]"]
    ncol = max(len(r) for r in rows)
    rows = [r + [""] * (ncol - len(r)) for r in rows]
    widths = [min(maxw, max(3, max(len(c) for c in col))) for col in zip(*rows)]
    lines = []
    for ri, r in enumerate(rows):
        wrapped = [textwrap.wrap(c, widths[i]) or [""] for i, c in enumerate(r)]
        h = max(len(w) for w in wrapped)
        for k in range(h):
            lines.append(" | ".join((wrapped[i][k] if k < len(wrapped[i]) else "").ljust(widths[i]) for i in range(ncol)).rstrip())
        if ri == 0 and len(rows) > 1:
            lines.append("-+-".join("-" * w for w in widths))
    return lines


def table_pieces(content, version=None):
    """Lines of a table for plain-text cells: [(text, changed_flag)]."""
    out = []
    if content.get("clause_ref"):
        out.append((content["clause_ref"], False))
    out.extend((ln, False) for ln in table_grid(content))
    ch = set((version or {}).get("changed_notes") or [])
    for i, n in enumerate(content.get("notes") or []):
        out.append((f"{n['label']}: {n['text']}", i in ch))
    return out


def cited_text(e, with_sentence=True):
    """'clause no: citing sentence' for each place a standard is cited (one per line)."""
    out = []
    for c in e.get("cited_in", []):
        t = (c.get("text") or "").strip() if with_sentence else ""
        tag = "  [References list]" if c.get("in_reference_list") else ""
        out.append(f"{c['clause_no']}: {t}{tag}" if t else f"{c['clause_no']}{tag}")
    return "\n".join(out)


def type_text(res):
    """Text of the Evaluation B column for one row."""
    if not res:
        return ""
    t = res["label"]
    if res.get("also"):
        t += f" (also: {CAT[res['also']]['label']})"
    if res.get("optional_wording"):
        t += " [contains optional wording]"
    if res.get("review"):
        t += " [check]"
    if res.get("audit") in AUDIT_LABEL and res["audit"] != "none":
        t += "\nAudit: " + AUDIT_LABEL[res["audit"]]
    return t


def extra_columns(doc):
    """[(key, header)] of the evaluation columns present on this document, in order."""
    cols = []
    if doc.get("objectified"):
        cols.append(("obj", "Quantitative parameters (Evaluation A)"))
    if doc.get("typed"):
        cols.append(("typ", "Type of sentence (Evaluation B)"))
    if doc.get("evalc"):
        cols.append(("obs", "Observation (Evaluation C)"))
        cols.append(("cmp", "Compliance (Evaluation C)"))
        cols.append(("equ", "Test equipment: range, least count (Evaluation C)"))
    return cols


def evalc_texts(res):
    """(observation text, compliance text) of one row for the Evaluation C columns: the observation is the one-two sentence summary."""
    if not res:
        return "", ""
    if not res.get("evaluated", True):
        return "", "—"
    from .report_eval import label_of, summary_of
    obs = summary_of(res)
    if res.get("source") == "user" or res.get("edited"):
        obs = (obs + "\n" if obs else "") + "(set by hand)"
    return obs, label_of(res)


CMP_FILL = {"Complies": "C6EFCE", "Not complies": "FFC7CE", "Not applicable": "E7E6E6", "Not provided": "FFEB9C", "To be judged": "DDEBF7",
            "Product Specification/Declaration missing": "F8CBAD"}


def cmp_fill(text):
    """Fill colour of a Compliance cell; 'Not provided (Risk Management File)' takes the colour of 'Not provided'."""
    return CMP_FILL.get(text) or (CMP_FILL["Not provided"] if text.startswith("Not provided") else None)


def doc_stages(doc):
    return sorted({a["stage"] for a in doc["amendments"].values()})


# ----------------------------------------------------------------------------- JSON
def to_json(doc, path):
    model.finalize(doc)
    obj = doc.pop("objectified", None)
    if obj:
        for row in doc["rows"]:
            res = obj.get(row.get("uid"))
            if res and (res["quantities"] or res.get("edited")):
                row["quantities"] = res["quantities"]
    ec = doc.pop("evalc", None)
    if ec:
        for row in doc["rows"]:
            res = ec.get(row.get("uid"))
            if res:
                from .report_eval import label_of, summary_of
                row["test_report_evaluation"] = {k: res.get(k) for k in ("compliance", "observations", "evidence", "source", "edited", "evaluated", "needs", "missing", "ask")}
                row["test_report_evaluation"].update(compliance_label=label_of(res) if res.get("evaluated", True) else "Not evaluated", observation=summary_of(res))
        doc["test_report_findings"] = doc.pop("evalc_findings", [])
        doc["pending_documents"] = [{k: v for k, v in p_.items() if k != "uids"} for p_ in doc.pop("evalc_pending", [])]
        for row in doc["rows"]:
            items = (doc.get("equipment") or {}).get(row.get("uid"))
            if items:
                row["test_equipment"] = [{k: i.get(k, "") for k in ("equipment", "range", "least_count", "basis", "source")} for i in items]
        doc.pop("equipment", None)
    typ = doc.pop("typed", None)
    if typ:
        for row in doc["rows"]:
            res = typ.get(row.get("uid"))
            if res:
                row["sentence_type"] = {k: res[k] for k in ("category", "label", "group", "needs_evaluation", "audit", "confidence", "reasons", "also", "source") if k in res}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
    return path


# ----------------------------------------------------------------------------- Excel
def to_xlsx(doc, path, assets_root=None):
    from openpyxl import Workbook
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.properties import PageSetupProperties

    model.finalize(doc)
    objd = doc.get("objectified") or {}
    typd = doc.get("typed") or {}
    extra = extra_columns(doc)
    ncols = 3 + len(extra)
    wb = Workbook()
    ws = wb.active
    ws.title = "Checklist"
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    meta = doc["meta"]
    title = f"{meta.get('master_id', '')}  {meta.get('title', '')}".strip() or meta.get("name", "Checklist")
    stage = meta.get("stage", 1)
    ws["A1"] = f"Compliance checklist — {title}  (processed up to stage {stage})"
    ws["A1"].font = Font(bold=True, size=13)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    # legend
    legend_row = 2
    ws.cell(legend_row, 1, "Legend").font = Font(bold=True, size=9)
    parts = [("Deleted text", None, "del"), ("New text", None, "ins")]
    legend_cells = []
    for st in doc_stages(doc):
        names = sorted({a["short"] if a.get("short") else a["label"] for a in doc["amendments"].values() if a["stage"] == st})
        legend_cells.append((f"Stage {st} change ({stage_color(st)['name']}): " + ", ".join(names), st))
    c = ws.cell(legend_row, 2, "Struck-through red = deleted by amendment; underlined = new text; shaded row = changed by the stage colour below")
    c.font = Font(size=9, italic=True)
    ws.merge_cells(start_row=legend_row, start_column=2, end_row=legend_row, end_column=3)
    r = legend_row + 1
    for text, st in legend_cells:
        ws.cell(r, 2, text).fill = PatternFill("solid", fgColor=stage_color(st)["fill"])
        ws.cell(r, 2).font = Font(size=9, color=stage_color(st)["dark"])
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=3)
        r += 1
    hdr_row = r + 1
    heads = ["Sr. No.", "Clause No.", "Requirement (sentence / table / figure)"] + [h for _, h in extra]
    for i, h in enumerate(heads, start=1):
        c = ws.cell(hdr_row, i, h)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="305496")
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border
    ws.column_dimensions["A"].width = 8
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = {0: 110, 1: 90, 2: 80}.get(len(extra), 60)
    for ei, (ek, _) in enumerate(extra):
        ws.column_dimensions["DEFGH"[ei]].width = {"obj": 40, "typ": 28, "obs": 60, "cmp": 22, "equ": 46}[ek]
    ws.freeze_panes = ws.cell(hdr_row + 1, 1)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_title_rows = f"{hdr_row}:{hdr_row}"
    line_chars = 125

    def font(color=None, strike=False, u=None, b=None, i=None, name=None, sz=None):
        kw = {}
        if color:
            kw["color"] = "FF" + color
        if strike:
            kw["strike"] = True
        if u:
            kw["u"] = "single"
        if b:
            kw["b"] = True
        if i:
            kw["i"] = True
        if name:
            kw["rFont"] = name
        if sz:
            kw["sz"] = sz
        return InlineFont(**kw)

    def est_lines(text):
        return sum(max(1, -(-len(l) // line_chars)) for l in text.split("\n"))

    rr = hdr_row + 1
    for row in doc["rows"]:
        st = row_stage(doc, row)
        fill = PatternFill("solid", fgColor=stage_color(st)["fill"]) if st else None
        a, b, c = ws.cell(rr, 1), ws.cell(rr, 2), ws.cell(rr, 3)
        a.value = row.get("sr")
        b.value = row["clause_no"]
        height_lines = 1
        if row["type"] in ("heading", "sentence"):
            parts, plain = [], ""
            for text, style, amd in segment_runs(doc, row):
                if style == "del":
                    parts.append(TextBlock(font(DELETED_COLOR, strike=True, b=row["type"] == "heading"), text))
                elif style == "ins":
                    parts.append(TextBlock(font(stage_color(amd_stage(doc, amd))["dark"], u=True, b=True), text))
                else:
                    parts.append(TextBlock(font(b=row["type"] == "heading"), text) if row["type"] == "heading" else text)
                plain += text
            tags = change_tags(doc, row)
            if tags:
                tag_txt = "  [" + " | ".join(tags) + "]"
                parts.append(TextBlock(font(stage_color(st)["dark"] if st else "595959", i=True, sz=9), tag_txt))
                plain += tag_txt
            c.value = CellRichText(*parts) if any(isinstance(p, TextBlock) for p in parts) else plain
            height_lines = est_lines(plain)
            if row["type"] == "heading":
                for x in (a, b, c):
                    x.fill = fill or PatternFill("solid", fgColor=HEADING_FILL)
                    x.font = Font(bold=True)
            elif fill:
                for x in (a, b, c):
                    x.fill = fill
        else:
            label = row["label"]
            blocks, plain = [], ""
            cur = model.current_version(row)
            for v in row["versions"]:
                content = v["content"]
                is_del = v["deleted_by"] is not None
                cap = f"{label}" + (f" — {content.get('caption')}" if content.get("caption") else "")
                if row["type"] == "table":
                    pieces = table_pieces(content, v)
                    body = cap + "\n" + "\n".join(t for t, _ in pieces)
                    partial = bool(v.get("changed_notes") or v.get("changed_cells")) and v["added_by"] and not is_del
                    if partial:                    # a few cells / notes changed: colour only those lines
                        blocks.append(TextBlock(font(None, name="Consolas", sz=9), cap + "\n"))
                        col = stage_color(amd_stage(doc, v["added_by"]))["dark"]
                        for t, flag in pieces:
                            blocks.append(TextBlock(font(col, name="Consolas", sz=9, u=True) if flag else font(None, name="Consolas", sz=9), t + "\n"))
                        plain += body + "\n"
                        continue
                else:
                    body = cap + ("\n[figure image: see Word / JSON export]" if not content.get("image") else "")
                if is_del:
                    blocks.append(TextBlock(font(DELETED_COLOR, strike=True, name="Consolas", sz=9), body + "\n"))
                else:
                    col = stage_color(amd_stage(doc, v["added_by"]))["dark"] if v["added_by"] else None
                    blocks.append(TextBlock(font(col, name="Consolas", sz=9, u=bool(v["added_by"])), body))
                plain += body + "\n"
            for an in row.get("annotations", []):
                at = f"\n{amd_short(doc, an['amd'])}: {an['text']} (picture: see Word / screen view)"
                blocks.append(TextBlock(font(stage_color(amd_stage(doc, an["amd"]))["dark"], u=True, name="Consolas", sz=9), at))
                plain += at
            tags = change_tags(doc, row)
            if tags:
                tag_txt = "\n[" + " | ".join(tags) + "]"
                blocks.append(TextBlock(font(stage_color(st)["dark"] if st else "595959", i=True, sz=9), tag_txt))
                plain += tag_txt
            c.value = CellRichText(*blocks)
            height_lines = max(1, plain.count("\n") + 1)
            if row.get("orphan"):
                pass
            if fill:
                for x in (a, b, c):
                    x.fill = fill
            # embed figure image
            if row["type"] == "figure" and cur and cur["content"].get("image") and assets_root:
                ip = os.path.join(assets_root, cur["content"]["image"])
                if os.path.exists(ip):
                    try:
                        from openpyxl.drawing.image import Image as XLImage
                        img = XLImage(ip)
                        scale = min(1.0, 420 / img.width, 300 / img.height)
                        img.width, img.height = int(img.width * scale), int(img.height * scale)
                        ws.add_image(img, f"C{rr}")
                        height_lines += int(img.height / 14) + 1
                    except Exception:
                        pass
        cols = [a, b, c]
        for ei, (ek, _) in enumerate(extra):
            dcell = ws.cell(rr, 4 + ei)
            if ek == "obj":
                res = objd.get(row.get("uid")) or {}
                lines = [q["display"] for q in res.get("quantities", [])]
            elif ek == "typ":
                tt = type_text(typd.get(row.get("uid")))
                lines = tt.split("\n") if tt else []
            elif ek == "equ":
                lines = [x for x in equipment.text_of((doc.get("equipment") or {}).get(row.get("uid"))).split("\n") if x]
            else:
                ob_t, cm_t = evalc_texts((doc.get("evalc") or {}).get(row.get("uid")))
                lines = [x for x in (ob_t if ek == "obs" else cm_t).split("\n") if x]
            dcell.value = "\n".join(lines) if lines else None
            dcell.font = Font(size=9, bold=(ek in ("typ", "cmp")))
            if ek == "cmp" and lines and cmp_fill(lines[0]):
                dcell.fill = PatternFill("solid", fgColor=cmp_fill(lines[0]))
            if fill:
                dcell.fill = fill
            cols.append(dcell)
            height_lines = max(height_lines, len(lines) * 1.15)
        for x in cols:
            x.border = border
            x.alignment = Alignment(vertical="top", wrap_text=True, horizontal="center" if x is a else None)
        ws.row_dimensions[rr].height = min(409, max(16, 14.5 * height_lines + 3))
        rr += 1

    # ---- findings of the test-report check
    if doc.get("evalc_findings"):
        wf = wb.create_sheet("Report findings")
        for i, h in enumerate(["Kind", "Parameter", "Finding"], start=1):
            c = wf.cell(1, i, h)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="305496")
        for i, fd in enumerate(doc["evalc_findings"], start=2):
            wf.cell(i, 1, fd["kind"])
            wf.cell(i, 2, fd.get("param", ""))
            wf.cell(i, 3, fd["text"]).alignment = Alignment(wrap_text=True, vertical="top")
        wf.column_dimensions["A"].width, wf.column_dimensions["B"].width, wf.column_dimensions["C"].width = 14, 28, 110

    if doc.get("evalc_pending"):
        wp = wb.create_sheet("Pending documents")
        for i, h in enumerate(["Document still needed", "Clause", "To specify / declare", "Requirement that asks for it"], start=1):
            c = wp.cell(1, i, h)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="305496")
        rr_ = 2
        for pd_ in doc["evalc_pending"]:
            for it in pd_.get("items") or [{"clause": ", ".join(pd_["clauses"]), "parameters": [], "sentence": ""}]:
                wp.cell(rr_, 1, pd_["label"])
                wp.cell(rr_, 2, it["clause"])
                wp.cell(rr_, 3, "; ".join(it.get("parameters") or []))
                wp.cell(rr_, 4, it.get("sentence", "")).alignment = Alignment(wrap_text=True, vertical="top")
                rr_ += 1
        for col, w in zip("ABCD", (44, 18, 40, 110)):
            wp.column_dimensions[col].width = w

    # ---- log sheet
    wl = wb.create_sheet("Amendment log")
    for i, h in enumerate(["Amendment", "Instr. no.", "Location in amendment", "Action", "Result", "Details", "Instruction text"], start=1):
        c = wl.cell(1, i, h)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="305496")
    for k, e in enumerate(doc.get("log", []), start=2):
        vals = [amd_short(doc, e["amd"]), e["idx"], e.get("header", ""), e["action"], e["status"].upper(), e["message"], e.get("raw", "")]
        for i, v in enumerate(vals, start=1):
            c = wl.cell(k, i, v)
            c.alignment = Alignment(vertical="top", wrap_text=True)
            if e["status"] != "applied":
                c.fill = PatternFill("solid", fgColor="F8CBAD")
    for col, w in zip("ABCDEFG", (22, 9, 28, 16, 10, 50, 80)):
        wl.column_dimensions[col].width = w
    wl.freeze_panes = "A2"

    # ---- references sheet
    wr = wb.create_sheet("Referred documents")
    for i, h in enumerate(["Referred document", "Edition(s) seen", "What is needed", "Cited in clause(s) – with the citing sentence", "Status", "Level"], start=1):
        c = wr.cell(1, i, h)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="305496")
    for k, (std, e) in enumerate(sorted(doc.get("references", {}).items()), start=2):
        need = "Whole document" if e.get("whole_document") else ""
        locs = "; ".join(describe_locator(l) for l in e["locators"])
        if locs:
            need = (need + "; " if need else "") + locs
        if not need:
            need = "Listed in References clause only (optional)"
        vals = [std, ", ".join(e["years"]), need, cited_text(e), e.get("status", "pending"), e.get("level", 1)]
        for i, v in enumerate(vals, start=1):
            wr.cell(k, i, v).alignment = Alignment(vertical="top", wrap_text=True)
    for col, w in zip("ABCDEF", (26, 16, 50, 110, 14, 8)):
        wr.column_dimensions[col].width = w
    if doc.get("insertions"):
        wi = wb.create_sheet("Referred content log")
        for i, h in enumerate(["Level", "Referred document", "Inserted under clause", "What was inserted", "Rows", "Result"], start=1):
            c = wi.cell(1, i, h)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="305496")
        for k, x in enumerate(doc["insertions"], start=2):
            for i, v in enumerate([x["level"], x["std"], x["clause_no"], x["what"], x["rows"], x["status"] + (f" – {x['message']}" if x.get("message") else "")], start=1):
                wi.cell(k, i, v).alignment = Alignment(vertical="top", wrap_text=True)
        for col, w in zip("ABCDEF", (7, 24, 22, 44, 8, 50)):
            wi.column_dimensions[col].width = w
    wb.save(path)
    return path


# ----------------------------------------------------------------------------- Word
def _shade_cell(cell, fill):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)


def _shade_run(run, fill):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    rPr = run._r.get_or_add_rPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    rPr.append(shd)


def _rgb(hexs):
    from docx.shared import RGBColor
    return RGBColor.from_string(hexs)


def to_docx(doc, path, assets_root=None):
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt

    model.finalize(doc)
    d = Document()
    sec = d.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    for m in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, m, Cm(1.5))
    meta = doc["meta"]
    title = f"{meta.get('master_id', '')} {meta.get('title', '')}".strip() or "Checklist"
    h = d.add_heading(f"Compliance checklist — {title}", level=1)
    p = d.add_paragraph(f"Processed up to stage {meta.get('stage', 1)}. ")
    r = p.add_run("Deleted text")
    r.font.strike = True
    r.font.color.rgb = _rgb(DELETED_COLOR)
    p.add_run(" is struck through in red; ")
    r = p.add_run("new text")
    r.font.underline = True
    r.font.bold = True
    p.add_run(" is underlined. Changed rows are shaded in the colour of the stage that changed them: ")
    for st in doc_stages(doc):
        names = ", ".join(sorted({a.get("short") or a["label"] for a in doc["amendments"].values() if a["stage"] == st}))
        rr = p.add_run(f" Stage {st} ({stage_color(st)['name']}: {names}) ")
        _shade_run(rr, stage_color(st)["fill"])
    for rr in p.runs:
        rr.font.size = Pt(9)

    objd = doc.get("objectified") or {}
    typd = doc.get("typed") or {}
    extra = extra_columns(doc)
    t = d.add_table(rows=1, cols=3 + len(extra))
    t.style = "Table Grid"
    t.autofit = False
    ew = {"obj": 4.6, "typ": 3.4, "obs": 6.0, "cmp": 2.2, "equ": 4.4}
    req_w = 25.4 - 1.2 - 2.0 - sum(ew[k] for k, _ in extra)
    widths = [Cm(1.2 if extra else 1.6), Cm(2.0 if extra else 2.8), Cm(req_w if extra else 21.6)] + [Cm(ew[k]) for k, _ in extra]
    for col, w in zip(t.columns, widths):
        col.width = w
    for i, (cell, txt) in enumerate(zip(t.rows[0].cells, ["Sr. No.", "Clause No.", "Requirement (sentence / table / figure)"] + [h for _, h in extra])):
        cell.width = widths[i]
        cell.text = ""
        run = cell.paragraphs[0].add_run(txt)
        run.bold = True
        run.font.color.rgb = _rgb("FFFFFF")
        _shade_cell(cell, "305496")
    trPr = t.rows[0]._tr.get_or_add_trPr()
    th = OxmlElement("w:tblHeader")
    th.set(qn("w:val"), "true")
    trPr.append(th)

    def tag_run(par, doc, row, st):
        tags = change_tags(doc, row)
        if tags:
            tr = par.add_run("  [" + " | ".join(tags) + "]")
            tr.italic = True
            tr.font.size = Pt(8)
            tr.font.color.rgb = _rgb(stage_color(st)["dark"] if st else "595959")

    for row in doc["rows"]:
        cells = t.add_row().cells
        for i, c in enumerate(cells):
            c.width = widths[i]
        st = row_stage(doc, row)
        cells[0].text = "" if row.get("sr") is None else str(row["sr"])
        cells[1].text = row["clause_no"]
        if typd:
            ti = 3 + [k for k, _ in extra].index("typ")
            cells[ti].text = ""
            tt = type_text(typd.get(row.get("uid")))
            if tt:
                tr = cells[ti].paragraphs[0].add_run(tt)
                tr.font.size = Pt(9)
                tr.bold = True
        if doc.get("evalc"):
            ei_ = 3 + [k for k, _ in extra].index("equ")
            cells[ei_].text = ""
            eq_t = equipment.text_of((doc.get("equipment") or {}).get(row.get("uid")))
            if eq_t:
                er_ = cells[ei_].paragraphs[0].add_run(eq_t)
                er_.font.size = Pt(8.5)
            ob_t, cm_t = evalc_texts(doc["evalc"].get(row.get("uid")))
            for key, txt in (("obs", ob_t), ("cmp", cm_t)):
                ci = 3 + [k for k, _ in extra].index(key)
                cells[ci].text = ""
                if txt:
                    rr_ = cells[ci].paragraphs[0].add_run(txt)
                    rr_.font.size = Pt(8.5 if key == "obs" else 9)
                    rr_.bold = key == "cmp"
                    if key == "cmp" and cmp_fill(txt):
                        _shade_cell(cells[ci], cmp_fill(txt))
        if objd:
            qs = (objd.get(row.get("uid")) or {}).get("quantities", [])
            cells[3].text = ""
            for qi, q in enumerate(qs):
                pq = cells[3].paragraphs[0] if qi == 0 else cells[3].add_paragraph()
                pq.paragraph_format.space_after = Pt(0)
                nm = pq.add_run((q.get("qualifier") + ": " if q.get("qualifier") else "") + q["name"] + " – ")
                nm.font.size = Pt(9)
                vr = pq.add_run(q["display"].split(" – ", 1)[1] if " – " in q["display"] else q["display"])
                vr.font.size = Pt(9)
                vr.bold = True
        for c in cells[:2]:
            for pr in c.paragraphs:
                for rn in pr.runs:
                    rn.font.size = Pt(9)
        c = cells[2]
        par = c.paragraphs[0]
        if row["type"] in ("heading", "sentence"):
            for text, style, amd in segment_runs(doc, row):
                rn = par.add_run(text)
                rn.font.size = Pt(10)
                rn.bold = row["type"] == "heading"
                if style == "del":
                    rn.font.strike = True
                    rn.font.color.rgb = _rgb(DELETED_COLOR)
                    _shade_run(rn, stage_color(amd_stage(doc, amd))["fill"])
                elif style == "ins":
                    rn.font.underline = True
                    rn.bold = True
                    rn.font.color.rgb = _rgb(stage_color(amd_stage(doc, amd))["dark"])
                    _shade_run(rn, stage_color(amd_stage(doc, amd))["fill"])
            tag_run(par, doc, row, st)
            if row["type"] == "heading":
                for x in cells:
                    _shade_cell(x, stage_color(st)["fill"] if st else HEADING_FILL)
            elif st:
                for x in cells:
                    _shade_cell(x, stage_color(st)["fill"])
        else:
            if st:
                for x in cells:
                    _shade_cell(x, stage_color(st)["fill"])
            first = True
            for v in row["versions"]:
                content = v["content"]
                is_del = v["deleted_by"] is not None
                cap = row["label"] + (f" — {content['caption']}" if content.get("caption") else "")
                pcap = par if first else c.add_paragraph()
                first = False
                rn = pcap.add_run(cap + ("  (replaced)" if is_del else ""))
                rn.bold = True
                rn.font.size = Pt(9)
                if is_del:
                    rn.font.strike = True
                    rn.font.color.rgb = _rgb(DELETED_COLOR)
                if row["type"] == "table":
                    rows = content.get("rows", [])
                    if content.get("clause_ref"):
                        cr = c.add_paragraph().add_run(content["clause_ref"])
                        cr.italic = True
                        cr.font.size = Pt(8)
                    tip = os.path.join(assets_root, content["image"]) if (assets_root and content.get("image")) else None
                    shown_img = False
                    if content.get("as_image") and tip and os.path.exists(tip) and not is_del:
                        # scanned table: the picture (caption, frame and notes as printed) is shown, not a read-back of its text
                        try:
                            c.add_paragraph().add_run().add_picture(tip, width=Cm(12.5))
                            rows = []
                            shown_img = True
                            content = {**content, "notes": []}
                        except Exception:
                            pass
                    if rows:
                        ncol = max(len(r_) for r_ in rows)
                        nt = c.add_table(rows=len(rows), cols=ncol)
                        nt.style = "Table Grid"
                        changed = {tuple(x) for x in v.get("changed_cells", [])}
                        for ri, rv in enumerate(rows):
                            for ci in range(ncol):
                                cell = nt.cell(ri, ci)
                                cell.text = ""
                                run = cell.paragraphs[0].add_run(rv[ci] if ci < len(rv) else "")
                                run.font.size = Pt(8)
                                run.bold = ri == 0
                                if is_del:
                                    run.font.strike = True
                                    run.font.color.rgb = _rgb(DELETED_COLOR)
                                elif (ri, ci) in changed:
                                    _shade_cell(cell, stage_color(amd_stage(doc, v["added_by"]))["fill"])
                                    run.underline = True
                    elif not shown_img:
                        c.add_paragraph("[table content could not be extracted]").runs[0].font.size = Pt(8)
                    chn = set(v.get("changed_notes") or [])
                    for ni, nt in enumerate(content.get("notes") or []):
                        np_ = c.add_paragraph()
                        r1 = np_.add_run(nt["label"] + " ")
                        r1.bold = True
                        r1.font.size = Pt(8)
                        r2 = np_.add_run(nt["text"])
                        r2.font.size = Pt(8)
                        if is_del:
                            for rr_ in (r1, r2):
                                rr_.font.strike = True
                                rr_.font.color.rgb = _rgb(DELETED_COLOR)
                        elif ni in chn and v["added_by"]:
                            for rr_ in (r1, r2):
                                rr_.underline = True
                                _shade_run(rr_, stage_color(amd_stage(doc, v["added_by"]))["fill"])
                else:
                    img = content.get("image")
                    ip = os.path.join(assets_root, img) if (assets_root and img) else None
                    if ip and os.path.exists(ip):
                        try:
                            c.add_paragraph().add_run().add_picture(ip, width=Cm(9))
                        except Exception:
                            c.add_paragraph("[figure image could not be embedded]")
                    else:
                        c.add_paragraph("[figure image not available in the extracted text]").runs[0].font.size = Pt(8)
            for an in row.get("annotations", []):
                ap = c.add_paragraph()
                ar = ap.add_run(f"{amd_short(doc, an['amd'])}: {an['text']}")
                ar.underline = True
                ar.font.size = Pt(9)
                _shade_run(ar, stage_color(amd_stage(doc, an["amd"]))["fill"])
                for img in an.get("images") or []:
                    ip = os.path.join(assets_root, img) if assets_root else None
                    if ip and os.path.exists(ip):
                        try:
                            c.add_paragraph().add_run().add_picture(ip, width=Cm(7))
                        except Exception:
                            pass
            tp = c.add_paragraph()
            tag_run(tp, doc, row, st)
    # log + references
    if doc.get("log"):
        d.add_page_break()
        d.add_heading("Amendment log", level=2)
        lt = d.add_table(rows=1, cols=5)
        lt.style = "Table Grid"
        for cell, txt in zip(lt.rows[0].cells, ["Amendment", "Location", "Action", "Result", "Details"]):
            cell.text = txt
            cell.paragraphs[0].runs[0].bold = True
        for e in doc["log"]:
            cs = lt.add_row().cells
            for cell, txt in zip(cs, [amd_short(doc, e["amd"]), e.get("header", ""), e["action"], e["status"].upper(), e["message"]]):
                cell.text = txt
                for pr in cell.paragraphs:
                    for rn in pr.runs:
                        rn.font.size = Pt(9)
            if e["status"] != "applied":
                for cell in cs:
                    _shade_cell(cell, "F8CBAD")
    if doc.get("references"):
        d.add_heading("Referred documents detected", level=2)
        rt = d.add_table(rows=1, cols=3)
        rt.style = "Table Grid"
        for cell, txt in zip(rt.rows[0].cells, ["Referred document", "What is needed", "Cited in clause(s) – with the citing sentence"]):
            cell.text = txt
            cell.paragraphs[0].runs[0].bold = True
        for std, e in sorted(doc["references"].items()):
            need = "Whole document" if e.get("whole_document") else ""
            locs = "; ".join(describe_locator(l) for l in e["locators"])
            need = (need + "; " if need and locs else need) + locs or "Listed in References clause only"
            cs = rt.add_row().cells
            cs[0].text = std + (f" ({', '.join(e['years'])})" if e["years"] else "")
            cs[1].text = need
            cs[2].text = cited_text(e) + (f"\n[{e.get('status', 'pending')}]" if e.get("status") else "")
    if doc.get("evalc_findings"):
        d.add_heading("Findings in the test reports", level=2)
        for fd in doc["evalc_findings"]:
            d.add_paragraph(fd["text"], style="List Bullet")
    if doc.get("evalc_pending"):
        d.add_heading("Documents still needed to evaluate some requirements", level=2)
        for pd_ in doc["evalc_pending"]:
            d.add_paragraph(f"{pd_['label']} – {pd_['count']} row(s)", style="List Bullet")
            for it in pd_.get("items") or []:
                d.add_paragraph(f"{it['clause']}" + (f" ({'; '.join(it['parameters'])})" if it.get("parameters") else "") + f": “{it['sentence']}”", style="List Bullet 2")
    if doc.get("insertions"):
        d.add_heading("Referred content inserted", level=2)
        it = d.add_table(rows=1, cols=5)
        it.style = "Table Grid"
        for cell, txt in zip(it.rows[0].cells, ["Level", "Referred document", "Under clause", "What was inserted", "Result"]):
            cell.text = txt
            cell.paragraphs[0].runs[0].bold = True
        for x in doc["insertions"]:
            cs = it.add_row().cells
            for cell, txt in zip(cs, [str(x["level"]), x["std"], x["clause_no"], x["what"], x["status"] + (f" – {x['message']}" if x.get("message") else "")]):
                cell.text = txt
    d.save(path)
    return path
