"""Cloud copy of a project, without a server: this module only prepares and unpacks the pieces; the page (static/device/cloud.js)
does the talking to Firestore.  The layout is the one of stdcheck/cloud.py:

  users/<uid>/projects/<pid>                  {id, name, created, updated}
  users/<uid>/projects/<pid>/files/<fid>      {name, sha, size, n, updated}      one small "head" per file
  users/<uid>/projects/<pid>/chunks/<fid>.<i> {i, data}                           the file, zlib-compressed, <= CHUNK bytes each

plan()     what has to be written so that Firestore matches the folder (only what changed)
restore()  rebuild the folder from the pieces the page read from Firestore
"""
import base64
import hashlib
import json
import os
import time
import zlib

from stdcheck.cloud import CHUNK, SKIP_TOP, _fid, _safe_rel, _sha


def _scan(root):
    found = {}
    for dp, dns, fns in os.walk(root):
        if dp == root:
            dns[:] = [d for d in dns if d not in SKIP_TOP]
        for fn in fns:
            p = os.path.join(dp, fn)
            found[os.path.relpath(p, root).replace(os.sep, "/")] = p
    return found


def plan(root, pid, remote, chunk=CHUNK):
    """remote: the file heads Firestore has now ([{name, sha, n, fid}]).  Returns
    {"writes": [{"op": "set"|"delete", "path": "chunks/<fid>.<i>", "fields": {...}, "data": base64?}], "heads": [...], "meta": {...}}
    where paths are relative to users/<uid>/projects/<pid>, "heads" is the complete list of heads after the writes, and "meta" is the
    project document (or None when nothing changed)."""
    have = {h["name"]: h for h in remote}
    writes, heads, changed = [], [], 0
    local = _scan(root)
    for rel in sorted(local):
        path = local[rel]
        sha = _sha(path)
        h = have.get(rel)
        if h and h.get("sha") == sha:
            heads.append(h)
            continue
        with open(path, "rb") as f:
            raw = f.read()
        z = zlib.compress(raw, 6)
        parts = [z[i:i + chunk] for i in range(0, len(z), chunk)] or [b""]
        fid = _fid(rel)
        for i, part in enumerate(parts):
            writes.append({"op": "set", "path": f"chunks/{fid}.{i}", "fields": {"i": i}, "data": base64.b64encode(part).decode()})
        for i in range(len(parts), h["n"] if h else 0):
            writes.append({"op": "delete", "path": f"chunks/{fid}.{i}"})
        head = {"name": rel, "sha": sha, "size": len(raw), "n": len(parts), "updated": time.strftime("%Y-%m-%d %H:%M:%S"), "fid": fid}
        writes.append({"op": "set", "path": f"files/{fid}", "fields": {k: v for k, v in head.items() if k != "fid"}})
        heads.append(head)
        changed += 1
    for rel, h in have.items():
        if rel not in local:
            for i in range(h["n"]):
                writes.append({"op": "delete", "path": f"chunks/{h['fid']}.{i}"})
            writes.append({"op": "delete", "path": f"files/{h['fid']}"})
            changed += 1
    meta = None
    if changed:
        m = {}
        mp = os.path.join(root, "project.json")
        if os.path.exists(mp):
            with open(mp, encoding="utf-8") as f:
                m = json.load(f)
        meta = {"id": pid, "name": m.get("name", "Untitled project"), "created": m.get("created", ""), "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    return {"writes": writes, "heads": heads, "meta": meta, "changed": changed}


def restore(root, files):
    """files: [{name, sha, n, chunks: [base64 of piece 0, 1, ...]}].  Writes them into root (created if needed); returns the count."""
    os.makedirs(root, exist_ok=True)
    for sub in ("uploads", "assets", "outputs"):
        os.makedirs(os.path.join(root, sub), exist_ok=True)
    done = []
    for f in files:                                   # everything is checked before the first file is written
        parts = [base64.b64decode(c) for c in f["chunks"]]
        if len(parts) != f["n"]:
            raise ValueError(f"The cloud copy of {f['name']} is incomplete ({len(parts)} of {f['n']} pieces).")
        data = zlib.decompress(b"".join(parts))
        if hashlib.sha1(data).hexdigest() != f["sha"]:
            raise ValueError(f"The cloud copy of {f['name']} is damaged (checksum differs).")
        done.append((os.path.join(root, *_safe_rel(f["name"]).split("/")), data))
    for dest, data in done:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(data)
    return len(done)
