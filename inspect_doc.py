r"""Diagnostic: show what the app reads from a document and how it turns into checklist rows.

    python inspect_doc.py path\to\standard.pdf  [first_page_rows]

Writes <file>_inspect.txt next to the document:
  PART 1  raw blocks (after header/footer/column handling)  - shows what text the parser sees
  PART 2  checklist rows (clause no | text)                  - shows how it was split
Send that file if the result still looks wrong.
"""
import os, sys
from stdcheck.extract import extract_blocks
from stdcheck.parser import build_stage1

path = sys.argv[1]
limit = int(sys.argv[2]) if len(sys.argv) > 2 else 400
blocks, warns = extract_blocks(path, None)
doc = build_stage1(blocks, {})
out = os.path.splitext(path)[0] + "_inspect.txt"
with open(out, "w", encoding="utf-8") as f:
    f.write("WARNINGS: %s\n\nPART 1 - BLOCKS (%d)\n" % (warns + doc["warnings"], len(blocks)))
    for i, b in enumerate(blocks[:limit]):
        k = b["kind"]
        if k == "table":
            body = f"{b.get('label')} {b.get('caption', '')} | {len(b['rows'])} rows | notes {len(b.get('notes') or [])} | page {b.get('page')}"
        elif k == "figure":
            body = f"{b.get('label')} {b.get('caption', '')} | image {b.get('image')} | page {b.get('page')}"
        elif k == "footnote":
            body = f"{b.get('label')} {b.get('text')}"
        else:
            body = b.get("text") or b.get("path")
        f.write(f"[{i}] {k}: {body}\n")
    f.write("\nPART 2 - ROWS (%d)\n" % len(doc["rows"]))
    for r in doc["rows"][:limit]:
        t = r.get("text_current") or r.get("label") or "".join(x["text"] for x in r.get("segments", []))
        f.write(f"{r['type'][:5]:5} {r['clause_no']:12} {t}\n")
print("written:", out)
