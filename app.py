"""Flask app: local web UI + JSON API for the staged standards workflow.

Run:  python app.py   ->  http://127.0.0.1:5000
"""
import os
import re
import secrets

from stdcheck import EXTRACT_REV, __version__
from flask import Flask, abort, g, jsonify, make_response, redirect, render_template, request, send_file
from werkzeug.utils import secure_filename

from stdcheck import browser_shim
from stdcheck import access, auth, cloudpack, usage, equipment, classify, cloud, exporters, model, objectify, referred, references, report_eval, store
from stdcheck.config import stage_color
from stdcheck.ai import get_provider
from stdcheck.amendment_parser import parse_amendment, reparse_instruction
from stdcheck.engine import apply_amendments, sort_amendments
from stdcheck.extract import extract_blocks
from stdcheck.parser import build_stage1, detect_master_id

browser_shim.install_if_browser()      # inside a browser/phone app the page pictures come from pdf.js
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
MONTH_NAMES = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


# ---- sign-in (online version; off when FIREBASE_PROJECT_ID is not set) -----------------------------------------------
def _build():
    """The short id of the published change (Render sets RENDER_GIT_COMMIT), so a screen shows exactly which code is running."""
    return (os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("GIT_COMMIT") or "local")[:7]


_OPEN = ("/api/version", "/api/config", "/api/session", "/api/app-exchange")


@app.before_request
def _require_sign_in():
    g.user = None
    if not auth.enabled():
        # On a device (no server) the page tells which signed-in person is using it, so two people sharing a phone keep separate projects.
        # Nothing is protected by this: the folder is on the device itself.
        uid = request.headers.get("X-Device-User", "")
        try:
            store.set_user(uid or "local")
        except ValueError:
            uid = ""
            store.set_user("local")
        g.user = {"uid": uid or "local", "email": ""}
        return None
    g.user = auth.read_cookie(request.cookies.get(auth.COOKIE))
    if g.user:
        store.set_user(g.user["uid"])
        return None
    if request.path == "/" or request.path.startswith("/static/") or request.path in _OPEN:
        return None
    if request.path == "/device":      # the on-device app needs a signed-in visitor too: send them to the sign-in page, which returns here
        return redirect("/?next=device")
    return jsonify(error="Please sign in.", auth=True), 401


# ---- cloud copy (Firestore) --------------------------------------------------------------------------------------------
def _cloud_hooks():
    c = cloud.get()
    if c:
        store.hooks["restore"] = lambda uid, pid, d: c.restore(uid, pid, d)
        store.hooks["list"] = lambda uid: c.list_projects(uid)
    else:
        store.hooks.clear()


_cloud_hooks()
_PROJECT_URL = re.compile(r"^/api/p/([a-f0-9]{8})(/|$)")


@app.after_request
def _copy_to_cloud(resp):
    """After any request that may have changed a project, schedule a background copy of it to Firestore."""
    sy = cloud.syncer()
    if not sy or not getattr(g, "user", None) or resp.status_code >= 400:
        return resp
    pid = None
    m = _PROJECT_URL.match(request.path)
    if m and (request.method != "GET" or request.path.endswith("/state")):
        pid = m.group(1)
    elif request.path == "/api/projects" and request.method == "POST":
        pid = (resp.get_json(silent=True) or {}).get("id")
    if pid:
        try:
            sy.schedule(g.user["uid"], pid, store.project_dir(pid))
        except KeyError:
            pass
    return resp


@app.route("/api/_cloud/plan", methods=["POST"])
def api_cloud_plan():
    """Device only: what the page must write to Firestore so that its copy of this project matches the folder."""
    if auth.enabled():
        abort(404)
    b = request.get_json(silent=True) or {}
    try:
        d = store.project_dir(b.get("pid", ""))
    except KeyError:
        return jsonify(error="unknown project"), 404
    return jsonify(cloudpack.plan(d, b["pid"], b.get("remote") or []))


@app.route("/api/_cloud/restore", methods=["POST"])
def api_cloud_restore():
    """Device only: rebuild a project folder from the pieces the page read from Firestore."""
    if auth.enabled():
        abort(404)
    b = request.get_json(silent=True) or {}
    pid = b.get("pid", "")
    if not re.fullmatch(r"[a-f0-9]{8}", pid):
        return jsonify(error="bad project id"), 400
    try:
        n = cloudpack.restore(os.path.join(store._root(), pid), b.get("files") or [])
    except (ValueError, KeyError, TypeError) as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True, files=n)


@app.route("/api/cloud")
def api_cloud():
    st = cloud.status()
    if st["enabled"] and request.args.get("test"):
        try:
            cloud.get().check(g.user["uid"])
            st["test"] = "ok"
        except Exception as e:
            st["test"] = f"failed: {e}"
    return jsonify(st)


# ---- lab: can the engine run inside the browser / phone (no server)?  ----------------------------------------------------
_lab_zip = {}


@app.route("/lab")
def lab_page():
    return render_template("lab.html")


@app.route("/device")
def device_page():
    """The normal screens, with the engine running on this device instead of on the server.
    ?bundled=1 is the copy packed into the installed app (mobile/build_www.py): no server to go back to, plus the live-update script."""
    html = render_template("index.html")
    if request.args.get("bundled"):
        head = ('<script>window.__stdcheckBundled=true;</script>'
                '<script src="/static/live/build-info.js"></script><script src="/static/live/plan.js"></script>'
                '<script src="/static/live/live.js"></script><script src="/static/device/cloud.js"></script>'
                '<script src="/static/device/device.js"></script></head>')
        return html.replace("</head>", head, 1)
    # Where to process is the user's choice, kept on the device: the server (fast, may be left in the background; the default) or this phone.
    go = '<script>try{if(localStorage.getItem("stdcheck_mode")!=="device"){window.__stdcheckGoServer=true;location.replace("/");}}catch(e){}</script>'
    return html.replace("</head>", go + '<script src="/static/device/device.js"></script></head>', 1)


@app.route("/lab/engine.zip")
@app.route("/device/engine.zip")
def lab_engine():
    """The app's own Python files, for the in-browser test (templates and static included)."""
    import io
    import zipfile
    if "z" not in _lab_zip:
        here = os.path.dirname(os.path.abspath(__file__))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(os.path.join(here, "app.py"), "app.py")
            for sub in ("stdcheck", "templates", "static"):
                for dp, dns, fns in os.walk(os.path.join(here, sub)):
                    dns[:] = [d for d in dns if d != "__pycache__"]
                    for fn in fns:
                        full = os.path.join(dp, fn)
                        z.write(full, os.path.relpath(full, here))
        _lab_zip["z"] = buf.getvalue()
    return send_file(io.BytesIO(_lab_zip["z"]), mimetype="application/zip", download_name="engine.zip")


@app.errorhandler(Exception)
def _json_errors(e):
    """Any failure inside /api answers with a readable message instead of an empty error page."""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        if request.path.startswith("/api/"):
            return jsonify(error=e.description or e.name), e.code
        return e
    app.logger.exception("Unhandled error on %s", request.path)
    if request.path.startswith("/api/"):
        return jsonify(error=f"The server hit an error: {e.__class__.__name__}: {e}"), 500
    raise e


@app.route("/api/config")
def api_config():
    if not auth.enabled():
        return jsonify(auth=False)
    return jsonify(auth=True, firebase=auth.web_config())


def _user_json(user):
    return dict(user, owner=bool(user) and access.is_owner(user.get("email", "")))


@app.route("/api/access", methods=["GET", "POST", "DELETE"])
def api_access():
    """Owners add and remove testers (people who may sign in).  Everyone else gets 403."""
    if not auth.enabled():
        return jsonify(error="Sign-in is not switched on for this server, so there is nobody to add."), 400
    if not g.user or not access.is_owner(g.user["email"]):
        return jsonify(error="Only an owner can change who has access."), 403
    body = request.get_json(silent=True) or {}
    try:
        if request.method == "POST":
            access.add(body.get("email", ""), by=g.user["email"], note=body.get("note", ""))
        elif request.method == "DELETE":
            access.remove(body.get("email", "") or request.args.get("email", ""))
    except access.AccessError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=f"The list could not be saved ({e.__class__.__name__}: {e})."), 500
    return jsonify(ok=True, owners=sorted(access.owners()), testers=access.testers(), **access.status())


@app.route("/api/usage")
def api_usage():
    """How much of Firestore's free daily allowance this server has used (owners; anyone when sign-in is off)."""
    if auth.enabled() and (not g.user or not access.is_owner(g.user["email"])):
        return jsonify(error="Only an owner can see the usage meter."), 403
    return jsonify(usage.snapshot())


@app.route("/api/session", methods=["GET", "POST", "DELETE"])
def api_session():
    secure = request.is_secure or request.headers.get("X-Forwarded-Proto", "") == "https"
    if request.method == "GET":
        return jsonify(user=_user_json(g.user) if auth.enabled() else None)
    if request.method == "DELETE":
        resp = make_response(jsonify(ok=True))
        resp.delete_cookie(auth.COOKIE, samesite="Lax", secure=secure)
        return resp
    if not auth.enabled():
        return jsonify(error="Sign-in is not switched on for this server."), 400
    try:
        user = auth.verify_id_token((request.get_json(silent=True) or {}).get("token", ""))
    except auth.AuthError as e:
        return jsonify(error=str(e)), 401
    return _signed_in(user, secure)


def _signed_in(user, secure):
    resp = make_response(jsonify(ok=True, user=_user_json(user)))
    resp.set_cookie(auth.COOKIE, auth.make_cookie(user), max_age=auth.session_seconds(), httponly=True, samesite="Lax", secure=secure)
    return resp


@app.route("/api/app-code", methods=["POST"])
def api_app_code():
    """Signed in in the phone's browser: a one-time code for the installed app (see auth.make_app_code)."""
    try:
        return jsonify(code=auth.make_app_code(g.user, (request.get_json(silent=True) or {}).get("challenge")))
    except auth.AuthError as e:
        return jsonify(error=str(e)), 400


@app.route("/api/app-exchange", methods=["POST"])
def api_app_exchange():
    """The installed app hands the code back with its verifier and receives its own session."""
    if not auth.enabled():
        return jsonify(error="Sign-in is not switched on for this server."), 400
    d = request.get_json(silent=True) or {}
    try:
        user = auth.redeem_app_code(d.get("code"), d.get("verifier"))
    except auth.AuthError as e:
        return jsonify(error=str(e)), 401
    return _signed_in(user, request.is_secure or request.headers.get("X-Forwarded-Proto", "") == "https")


def _pid(pid):
    try:
        return store.project_dir(pid) and pid
    except KeyError:
        abort(404)


_labels = referred.amd_labels


def _invalidate(pid, from_stage):
    """Built stage documents from `from_stage` upwards are derived data: drop them so they are rebuilt."""
    d = store.project_dir(pid)
    for k in range(from_stage, 60):
        p = os.path.join(d, f"stage{k}.json")
        if os.path.exists(p):
            os.remove(p)
        pe = os.path.join(d, f"evala_stage{k}.json")
        if os.path.exists(pe):
            os.remove(pe)


def _lib(pid):
    lib = store.load_json(pid, "referred.json", {"docs": {}})
    old = [e for e in lib["docs"].values() if e.get("status") == "uploaded" and e.get("rev") != EXTRACT_REV]
    if old:
        # uploaded and read by an older version of the app (its stored text may contain errors fixed since): ask for a fresh upload
        for e in old:
            e["status"] = "stale"
            e["warnings"] = [f"This document was read by an older version of the app (revision {e.get('rev', 'none')}, now {EXTRACT_REV}). "
                             "Upload the PDF again so that it is read with the current version."]
        store.save_json(pid, "referred.json", lib)
        _invalidate(pid, 3)
    return lib


def _stage_summary(pid, doc):
    return {"rows": len(doc["rows"]), "warnings": doc.get("warnings", [])}


@app.route("/")
def index():
    return render_template("index.html", ai_enabled=bool(get_provider()), version=f"{__version__} (extraction rev {EXTRACT_REV}) · build {_build()}")


@app.after_request
def _no_cache(resp):
    """Never let the browser show an old page or an old result."""
    resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp


@app.route("/api/ocr")
def api_ocr():
    from stdcheck import ocr
    return jsonify(ocr.diagnose())


@app.route("/api/version")
def api_version():
    return jsonify(version=__version__, extract_rev=EXTRACT_REV, build=_build(), file=os.path.abspath(__file__))


@app.route("/api/projects", methods=["GET", "POST"])
def projects():
    if request.method == "POST":
        return jsonify(store.create_project((request.json or {}).get("name", "")))
    return jsonify(store.list_projects())


def _staged(pid, lib):
    """Stage tabs 3, 4, 5 ... as far as the data allows (a tab appears once the one before it is built)."""
    out = []
    s2 = store.load_json(pid, "stage2.json")
    if not s2:
        return out
    k = 3
    while True:
        level = referred.stage_level(k)
        prev = s2 if k == 3 else store.load_json(pid, f"stage{k - 1}.json")
        if prev is None:
            break
        built = store.load_json(pid, f"stage{k}.json")
        entry = {"stage": k, "level": level, "kind": "referred" if k % 2 else "amendments", "built": bool(built)}
        if k % 2:
            regs = prev["references"] if k == 3 else prev.get("next_requests", {})
            references.hydrate_cites(regs, prev)                      # the citing sentence for projects processed before it was stored
            reqs = referred.annotate_requests(regs, lib, level)
            if not reqs:
                break
            entry["requests"] = reqs
            if built:
                entry["insertions"] = built.get("insertions", [])
                entry["warnings"] = built.get("warnings", [])
        else:
            docs = []
            for e in prev["references"].values():
                if e.get("level") == level and e.get("status") == "inserted":
                    ld = lib["docs"].get(referred.slug_of(e["std"])) or {}
                    docs.append({"std": e["std"], "slug": referred.slug_of(e["std"]), "filename": ld.get("filename"),
                                 "amendments": [{kk: v for kk, v in a.items() if kk != "instructions"} | {
                                     "n_instructions": len(a["instructions"]),
                                     "n_unparsed": sum(1 for i in a["instructions"] if i["action"] == "unparsed")}
                                                for a in ld.get("amendments", [])]})
            if not docs:
                break
            entry["docs"] = docs
            if built:
                entry["log"] = [{**e, "amd_label": built["amendments"].get(e["amd"], {}).get("short", e["amd"])}
                                for e in built.get("log", []) if e["amd"].endswith(f"@L{level}")]
        if built:
            entry["rows"] = len(built["rows"])
            entry["next"] = len(built.get("next_requests", {}))
        out.append(entry)
        if not built:
            break
        k += 1
    return out


@app.route("/api/p/<pid>/state")
def state(pid):
    _pid(pid)
    s1 = store.load_json(pid, "stage1.json")
    s2 = store.load_json(pid, "stage2.json")
    amds = store.load_json(pid, "amendments.json", [])
    lib = _lib(pid)
    if s2:
        references.hydrate_cites(s2["references"], s2)
    return jsonify({
        "project": store.load_json(pid, "project.json"),
        "stage1": None if not s1 else {"rows": len(s1["rows"]), "warnings": s1["warnings"], "meta": s1["meta"],
                                       "tables": len(s1["tables"]), "figures": len(s1["figures"])},
        "amendments": [{k: v for k, v in a.items() if k != "instructions"} | {"n_instructions": len(a["instructions"]),
                        "n_unparsed": sum(1 for i in a["instructions"] if i["action"] == "unparsed")} for a in amds],
        "stage2": None if not s2 else {"rows": len(s2["rows"]), "log": s2["log"], "references": s2["references"],
                                       "warnings": s2["warnings"], "meta": s2["meta"]},
        "staged": _staged(pid, lib),
    })


@app.route("/api/p/<pid>/stage1", methods=["POST"])
def stage1(pid):
    _pid(pid)
    f = request.files.get("file")
    if not f:
        return jsonify(error="Please choose the master document."), 400
    fn = secure_filename(f.filename) or "master"
    path = store.sub_path(pid, "uploads", "master_" + fn)
    f.save(path)
    try:
        blocks, warns = extract_blocks(path, store.sub_path(pid, "assets"), prefix="master")
    except Exception as e:
        return jsonify(error=str(e)), 400
    master_id = request.form.get("master_id", "").strip() or detect_master_id(blocks)
    meta = {"master_id": master_id, "title": request.form.get("title", "").strip(), "file": fn,
            "name": store.load_json(pid, "project.json")["name"]}
    doc = build_stage1(blocks, meta, include_front_matter=request.form.get("front_matter") == "1")
    doc["warnings"] = warns + doc["warnings"]
    store.save_json(pid, "stage1.json", doc)
    _invalidate(pid, 2)
    return jsonify(ok=True, rows=len(doc["rows"]), master_id=master_id, warnings=doc["warnings"])


@app.route("/api/p/<pid>/doc/<int:stage>")
def get_doc(pid, stage):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    if doc is None:
        abort(404)
    model.finalize(doc)
    doc = {**doc, "colors": {str(st): stage_color(st) for st in sorted({a["stage"] for a in doc["amendments"].values()})}}
    return jsonify(doc)


def _ingest_amendments(pid, files, existing):
    """Read uploaded amendment files into `existing` (list of amendment dicts)."""
    for f in files:
        fn = secure_filename(f.filename) or "amendment"
        aid = "A" + secrets.token_hex(3)
        path = store.sub_path(pid, "uploads", f"{aid}_{fn}")
        f.save(path)
        try:
            blocks, warns = extract_blocks(path, store.sub_path(pid, "assets"), prefix=aid, loose_images=True)
            parsed = parse_amendment(blocks)
        except Exception as e:
            existing.append({"id": aid, "filename": fn, "error": str(e), "instructions": [], "include": False, "order": len(existing)})
            continue
        m = parsed["meta"]
        existing.append({"id": aid, "filename": fn, "number": m["number"], "year": m["year"], "month": m["month"],
                         "base_doc": m["base_doc"], "instructions": parsed["instructions"], "include": True,
                         "order": len(existing), "warnings": warns})
    return existing


def _update_amendments(amds, updates):
    upd = {u["id"]: u for u in (updates or [])}
    for a in amds:
        u = upd.get(a["id"])
        if u:
            for k in ("number", "year", "month"):
                v = u.get(k)
                a[k] = int(v) if v not in (None, "") else None
            a["include"] = bool(u.get("include", True))
    return amds


@app.route("/api/p/<pid>/amendments", methods=["POST", "PUT"])
def amendments(pid):
    _pid(pid)
    amds = store.load_json(pid, "amendments.json", [])
    if request.method == "POST":
        _ingest_amendments(pid, request.files.getlist("files"), amds)
    else:
        _update_amendments(amds, request.json)
    store.save_json(pid, "amendments.json", amds)
    return jsonify(ok=True)


def _amd_list(pid, slug):
    """(list of amendment dicts, save function) for the project's own amendments or those of a referred document."""
    if slug:
        lib = _lib(pid)
        e = lib["docs"].get(slug)
        if not e:
            abort(404)
        return e["amendments"], (lambda: store.save_json(pid, "referred.json", lib))
    amds = store.load_json(pid, "amendments.json", [])
    return amds, (lambda: store.save_json(pid, "amendments.json", amds))


@app.route("/api/p/<pid>/amendments/<aid>/instructions", methods=["GET", "PUT"])
def amendment_instructions(pid, aid):
    """Review the instructions read from an amendment; correct the wording of one that OCR damaged (it is read again)."""
    _pid(pid)
    slug = request.args.get("slug") or None
    amds, save = _amd_list(pid, slug)
    a = next((x for x in amds if x["id"] == aid), None)
    if a is None:
        abort(404)
    if request.method == "GET":
        return jsonify(instructions=[{"idx": i["idx"], "action": i["action"], "header": i.get("header", ""), "raw": i.get("raw", ""),
                                      "note": i.get("note", ""), "parser": i.get("parser", "rules")} for i in a["instructions"]])
    body = request.json or {}
    idx, text = int(body.get("idx", 0)), (body.get("text") or "").strip()
    pos = next((k for k, i in enumerate(a["instructions"]) if i["idx"] == idx), None)
    if pos is None or not text:
        return jsonify(error="Unknown instruction or empty text."), 400
    new = reparse_instruction(text, a["instructions"][pos])
    if not new:
        return jsonify(error="Nothing could be read from that text."), 400
    a["instructions"][pos:pos + 1] = new
    for k, i in enumerate(a["instructions"]):
        i["idx"] = k + 1
    save()
    _invalidate(pid, _stage_arg(4) if slug else 3)
    return jsonify(ok=True, understood=[i["action"] != "unparsed" for i in new])


@app.route("/api/p/<pid>/amendments/<aid>", methods=["DELETE"])
def del_amendment(pid, aid):
    _pid(pid)
    amds = [a for a in store.load_json(pid, "amendments.json", []) if a["id"] != aid]
    store.save_json(pid, "amendments.json", amds)
    return jsonify(ok=True)


@app.route("/api/p/<pid>/stage2/apply", methods=["POST"])
def stage2(pid):
    _pid(pid)
    s1 = store.load_json(pid, "stage1.json")
    if not s1:
        return jsonify(error="Run Stage 1 first."), 400
    amds = [a for a in store.load_json(pid, "amendments.json", []) if a.get("include") and not a.get("error")]
    for a in amds:
        a.update(_labels(a))
    doc = apply_amendments(s1, amds, provider=get_provider())
    store.save_json(pid, "stage2.json", doc)
    _invalidate(pid, 3)
    pe = os.path.join(store.project_dir(pid), "evala_stage2.json")
    if os.path.exists(pe):
        os.remove(pe)
    n_ok = sum(1 for e in doc["log"] if e["status"] == "applied")
    return jsonify(ok=True, applied=n_ok, not_applied=len(doc["log"]) - n_ok,
                   order=[a["short"] for a in sort_amendments(amds)], references=len(doc["references"]))


# ----------------------------------------------------------------------------- stages 3+ : referred documents
def _lib_entry(lib, std):
    sl = referred.slug_of(std)
    return lib["docs"].setdefault(sl, {"std": std, "slug": sl, "status": None, "mode": "auto", "amendments": []})


def _stage_arg(default=3):
    try:
        return max(3, int(request.values.get("stage") or default))
    except ValueError:
        return default


PROBE_PAGES = 8


def _ingest_referred(pid, lib, std, f, stage):
    """Parse an uploaded referred standard into its own sub-document."""
    e = _lib_entry(lib, std)
    fn = secure_filename(f.filename) or "referred"
    path = store.sub_path(pid, "uploads", f"ref_{e['slug']}_{fn}")
    f.save(path)
    blocks, warns = extract_blocks(path, store.sub_path(pid, "assets"), prefix=f"R_{e['slug']}")
    printed = detect_master_id(blocks)
    detected = referred.detect_std(printed)
    by_name = referred.std_from_filename(fn)
    edition = referred.edition_year(printed) or (re.search(r"(?<!\d)((?:19|20)\d\d)(?!\d)", fn) or [None, None])[1]    # printed edition, else the file name
    if not referred.same_std(detected, std) and referred.same_std(by_name, std):
        detected = std                      # the printed number was not readable (OCR, covers): the file name says what it is
    meta = {"master_id": detected or std, "file": fn, "title": "", "name": std, "edition": edition}
    doc = build_stage1(blocks, meta)
    doc["warnings"] = warns + doc["warnings"]
    if detected and not referred.same_std(detected, std):
        doc["warnings"].insert(0, f"The file looks like {detected}, but it was uploaded for {std}. Check that it is the right document.")
    store.save_json(pid, f"ref_{e['slug']}.json", doc)
    shown = [w for w in doc["warnings"] if "before the first numbered clause" not in w][:6]   # title block / foreword: expected
    e.update(status="uploaded", rev=EXTRACT_REV, filename=fn, detected_id=detected, edition=edition, warnings=shown, rows=len(doc["rows"]))
    if e.get("mode") == "skip":
        e["mode"] = "auto"
    _invalidate(pid, stage)
    return {"std": std, "slug": e["slug"], "rows": len(doc["rows"]), "detected": detected, "warnings": shown}


@app.route("/api/p/<pid>/referred/<slug>/upload", methods=["POST"])
def referred_upload(pid, slug):
    _pid(pid)
    std = request.form.get("std", "").strip()
    f = request.files.get("file")
    if not f or not std or referred.slug_of(std) != slug:
        return jsonify(error="Choose the file for this referred document."), 400
    lib = _lib(pid)
    try:
        res = _ingest_referred(pid, lib, std, f, _stage_arg())
    except Exception as e:
        return jsonify(error=f"Could not read the document: {e}"), 400
    store.save_json(pid, "referred.json", lib)
    return jsonify(ok=True, **res)


@app.route("/api/p/<pid>/referred/bulk", methods=["POST"])
def referred_bulk(pid):
    """Upload several referred standards at once; each file is matched to a requested document by its own number."""
    _pid(pid)
    stage = _stage_arg()
    lib = _lib(pid)
    wanted = {}
    for entry in _staged(pid, lib):
        if entry["stage"] == stage and entry["kind"] == "referred":
            wanted = {r["std"]: r for r in entry["requests"]}
    results = []
    for f in request.files.getlist("files"):
        fn = secure_filename(f.filename) or "referred"
        tmp = store.sub_path(pid, "uploads", "_probe_" + fn)
        f.save(tmp)
        try:
            blocks, _ = extract_blocks(tmp, None, max_pages=PROBE_PAGES)   # the first pages are enough to read the number
            detected = referred.detect_std(detect_master_id(blocks))
        except Exception as e:
            results.append({"file": fn, "error": str(e)})
            os.remove(tmp)
            continue
        match = next((s for s in wanted if referred.same_std(detected, s)), None)
        if not match:
            nm = referred.std_from_filename(fn)
            match = next((s for s in wanted if referred.same_std(nm, s)), None)
        if not match:
            results.append({"file": fn, "error": f"Not matched to a requested document (detected: {detected or 'no standard number found'}). Upload it in the row of the document it belongs to."})
            os.remove(tmp)
            continue
        with open(tmp, "rb") as fh:
            class _F:
                filename = fn
                def save(self, dst, _fh=fh):
                    with open(dst, "wb") as o:
                        o.write(_fh.read())
            try:
                results.append({"file": fn, **_ingest_referred(pid, lib, match, _F(), stage)})
            except Exception as e:
                results.append({"file": fn, "error": str(e)})
        os.remove(tmp)
    store.save_json(pid, "referred.json", lib)
    return jsonify(ok=True, results=results)


@app.route("/api/p/<pid>/referred/<slug>", methods=["PUT", "DELETE"])
def referred_edit(pid, slug):
    _pid(pid)
    lib = _lib(pid)
    stage = _stage_arg()
    if request.method == "DELETE":
        e = lib["docs"].get(slug)
        if e:
            e.update(status=None, filename=None, detected_id=None)
            fp = os.path.join(store.project_dir(pid), f"ref_{slug}.json")
            if os.path.exists(fp):
                os.remove(fp)
        _invalidate(pid, stage)
    else:
        body = request.json or {}
        std = body.get("std", "")
        if referred.slug_of(std) != slug or body.get("mode") not in ("auto", "whole", "skip"):
            return jsonify(error="Bad request."), 400
        _lib_entry(lib, std)["mode"] = body["mode"]
        _invalidate(pid, stage)
    store.save_json(pid, "referred.json", lib)
    return jsonify(ok=True)


@app.route("/api/p/<pid>/referred/<slug>/amendments", methods=["POST", "PUT"])
def referred_amendments(pid, slug):
    _pid(pid)
    lib = _lib(pid)
    e = lib["docs"].get(slug)
    if not e:
        return jsonify(error="Unknown referred document."), 404
    stage = _stage_arg(4)
    if request.method == "POST":
        before = len(e["amendments"])
        _ingest_amendments(pid, request.files.getlist("files"), e["amendments"])
        for a in e["amendments"][before:]:
            base = referred.detect_std(a.get("base_doc") or "")
            if base and not referred.same_std(base, e["std"]):
                a["warning"] = f"This amendment is to {base}, not {e['std']}."
    else:
        _update_amendments(e["amendments"], request.json)
    _invalidate(pid, stage)
    store.save_json(pid, "referred.json", lib)
    return jsonify(ok=True)


@app.route("/api/p/<pid>/referred/<slug>/amendments/<aid>", methods=["DELETE"])
def referred_amendment_delete(pid, slug, aid):
    _pid(pid)
    lib = _lib(pid)
    e = lib["docs"].get(slug)
    if e:
        e["amendments"] = [a for a in e["amendments"] if a["id"] != aid]
        _invalidate(pid, _stage_arg(4))
        store.save_json(pid, "referred.json", lib)
    return jsonify(ok=True)


@app.route("/api/p/<pid>/stage/<int:k>/build", methods=["POST"])
def build_referred_stage(pid, k):
    _pid(pid)
    if k < 3:
        abort(404)
    base = store.load_json(pid, "stage2.json")
    if not base:
        return jsonify(error="Run Stage 2 first (it can be run without amendments)."), 400
    lib = _lib(pid)
    load = lambda slug: store.load_json(pid, f"ref_{slug}.json")
    doc = referred.build_stage(base, k, lib, load, provider=get_provider())
    store.save_json(pid, f"stage{k}.json", doc)
    ins = [i for i in doc["insertions"] if i["status"] in ("inserted", "pointer")]
    level = referred.stage_level(k)
    bad = [e for e in doc["log"] if e["status"] != "applied" and e["amd"].endswith(f"@L{level}")]
    return jsonify(ok=True, rows=len(doc["rows"]), inserted=len({i["std"] for i in ins if i["level"] == level}),
                   not_found=[i for i in doc["insertions"] if i["status"] in ("not found", "missing")],
                   needs_attention=len(bad), next_requests=len(doc.get("next_requests", {})))


# ----------------------------------------------------------------------------- Evaluation A (objectification)
def _evala(pid, stage):
    return store.load_json(pid, f"evala_stage{stage}.json")


@app.route("/api/p/<pid>/evala/<int:stage>", methods=["GET"])
def evala_get(pid, stage):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    if doc is None:
        abort(404)
    ev = _evala(pid, stage)
    if ev is None:
        return jsonify(done=False, ai_available=get_provider() is not None)
    return jsonify(done=True, summary=objectify.summarise(ev["results"], doc), results=ev["results"], ai=ev.get("ai", False),
                   ai_available=get_provider() is not None)


@app.route("/api/p/<pid>/evala/<int:stage>/run", methods=["POST"])
def evala_run(pid, stage):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    if doc is None:
        abort(404)
    use_ai = bool((request.get_json(silent=True) or {}).get("ai")) and get_provider() is not None
    old = _evala(pid, stage)
    results = objectify.objectify_doc(doc, provider=get_provider(), use_ai=use_ai, keep=(old or {}).get("results"))
    store.save_json(pid, f"evala_stage{stage}.json", {"results": results, "ai": use_ai})
    return jsonify(ok=True, summary=objectify.summarise(results, doc), results=results, ai=use_ai)


@app.route("/api/p/<pid>/evala/<int:stage>/row/<uid>", methods=["PUT", "DELETE"])
def evala_row(pid, stage, uid):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    ev = _evala(pid, stage)
    if doc is None or ev is None:
        abort(404)
    row = next((r for r in doc["rows"] if r["uid"] == uid), None)
    if row is None:
        abort(404)
    if request.method == "DELETE":                       # back to the automatic reading
        ev["results"][uid] = objectify.objectify_row(row)
    else:
        items = (request.get_json(silent=True) or {}).get("quantities", [])
        qs = [objectify.from_fields(f) for f in items if (f.get("value") or f.get("tol") or f.get("value2")) and (f.get("name") or "").strip() != ""]
        ev["results"][uid] = {"quantities": qs, "uncertain": False, "source": "user", "edited": True}
    store.save_json(pid, f"evala_stage{stage}.json", ev)
    return jsonify(ok=True, row=ev["results"][uid], summary=objectify.summarise(ev["results"], doc))


# ----------------------------------------------------------------------------- Evaluation B (type of sentence)
def _evalb(pid, stage):
    ev = store.load_json(pid, f"evalb_stage{stage}.json")
    if ev and "results" in ev:
        ev["results"] = classify.upgrade_results(ev["results"])      # results saved before 'unclear' was removed / audit was added
    return ev


def _evalb_payload(ev, doc):
    return dict(summary=classify.summarise(ev["results"], doc), results=ev["results"], ai=ev.get("ai", False), ai_available=get_provider() is not None,
                categories=[{k: v for k, v in c.items()} for c in classify.CAT.values()])


@app.route("/api/p/<pid>/evalb/<int:stage>", methods=["GET"])
def evalb_get(pid, stage):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    if doc is None:
        abort(404)
    ev = _evalb(pid, stage)
    cats = [dict(c) for c in classify.CAT.values()]
    if ev is None:
        return jsonify(done=False, ai_available=get_provider() is not None, categories=cats)
    return jsonify(done=True, **_evalb_payload(ev, doc))


@app.route("/api/p/<pid>/evalb/<int:stage>/run", methods=["POST"])
def evalb_run(pid, stage):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    if doc is None:
        abort(404)
    use_ai = bool((request.get_json(silent=True) or {}).get("ai")) and get_provider() is not None
    old = _evalb(pid, stage)
    results = classify.classify_doc(doc, provider=get_provider(), use_ai=use_ai, keep=(old or {}).get("results"))
    ev = {"results": results, "ai": use_ai}
    store.save_json(pid, f"evalb_stage{stage}.json", ev)
    return jsonify(ok=True, done=True, **_evalb_payload(ev, doc))


@app.route("/api/p/<pid>/evalb/<int:stage>/row/<uid>", methods=["PUT", "DELETE"])
def evalb_row(pid, stage, uid):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    ev = _evalb(pid, stage)
    if doc is None or ev is None:
        abort(404)
    row = next((r for r in doc["rows"] if r["uid"] == uid), None)
    if row is None:
        abort(404)
    if request.method == "DELETE":                       # back to the automatic reading
        ctxs = classify.heading_context(doc["rows"])
        att = ev["results"].get(row.get("attached_to")) if row.get("attached_to") else None
        r = classify.classify_row(row, ctxs.get(uid, ""), att)
        if r is None:
            ev["results"].pop(uid, None)
        else:
            ev["results"][uid] = r
    else:
        body = request.get_json(silent=True) or {}
        if body.get("category") not in classify.CAT:
            return jsonify(error="Unknown category."), 400
        ev["results"][uid] = classify.set_by_hand(body["category"], body.get("note", ""))
    store.save_json(pid, f"evalb_stage{stage}.json", ev)
    return jsonify(ok=True, row=ev["results"].get(uid), summary=classify.summarise(ev["results"], doc))


# ----------------------------------------------------------------------------- Evaluation C (test reports)
def _reports(pid):
    return store.load_json(pid, "reports.json", {"reports": [], "product": ""})


def _evalc(pid, stage):
    return store.load_json(pid, f"evalc_stage{stage}.json")


def _report_view(rp):
    facts, _ = report_eval.report_facts(rp)
    return {"id": rp["id"], "filename": rp["filename"], "kind": rp.get("kind") or "test_report", "blocks": len(rp["blocks"]), "facts": len(facts), "warnings": rp.get("warnings", [])}


def _equipment_for(pid, stage, ev):
    """Equipment suggestions of a saved Evaluation C (made now, rule-based, when it was saved before the column existed)."""
    if ev.get("equipment") is not None:
        return ev["equipment"]
    doc = store.load_json(pid, f"stage{stage}.json")
    if doc is None:
        return {}
    typed, quant = _inputs_for_c(pid, stage, doc)
    return equipment.for_doc(doc, typed, quant)


def _pending_for(pid, stage, ev):
    doc = store.load_json(pid, f"stage{stage}.json")
    return report_eval.pending_documents(doc, ev["results"]) if doc else []


def _evalc_payload(pid, ev=None, stage=None):
    rs = _reports(pid)
    out = dict(reports=[_report_view(r) for r in rs["reports"]], product=rs.get("product", ""), ai_available=get_provider() is not None,
               kinds=[{"key": k, "label": l} for k, l in report_eval.UPLOAD_KINDS],
               compliance=[{"key": k, "label": report_eval.LABEL[k]} for k in report_eval.COMPLIANCE])
    if ev:
        out.update(done=True, pending=_pending_for(pid, stage, ev) if stage else [], equipment=_equipment_for(pid, stage, ev) if stage else (ev.get("equipment") or {}), results=report_eval.decorate(ev["results"]), findings=ev.get("findings", []), summary=report_eval.summarise(ev["results"]), ai=ev.get("ai", False))
    else:
        out["done"] = False
    return out


def _evalc_payload_for(pid):
    """Payload with the current evaluation (when there is one for the stage in ?stage=) so that the page keeps its results."""
    stage = request.args.get("stage", type=int)
    return _evalc_payload(pid, _evalc(pid, stage) if stage else None, stage)


@app.route("/api/p/<pid>/evalc/reports", methods=["POST"])
def evalc_upload(pid):
    _pid(pid)
    rs = _reports(pid)
    kind = request.form.get("kind") or "test_report"
    if kind not in dict(report_eval.UPLOAD_KINDS):
        return jsonify(error="Unknown kind of document."), 400
    for f in request.files.getlist("files"):
        fn = secure_filename(f.filename) or "report"
        rid = "T" + secrets.token_hex(3)
        path = store.sub_path(pid, "uploads", f"{rid}_{fn}")
        f.save(path)
        try:
            blocks, warns = extract_blocks(path, store.sub_path(pid, "assets"), prefix=rid)
        except Exception as e:
            return jsonify(error=f"{fn}: {e}"), 400
        rs["reports"].append({"id": rid, "filename": fn, "kind": kind, "blocks": blocks, "warnings": warns})
    store.save_json(pid, "reports.json", rs)
    return jsonify(ok=True, **_evalc_payload_for(pid))


@app.route("/api/p/<pid>/evalc/reports/<rid>", methods=["DELETE"])
def evalc_delete_report(pid, rid):
    _pid(pid)
    rs = _reports(pid)
    rs["reports"] = [r for r in rs["reports"] if r["id"] != rid]
    store.save_json(pid, "reports.json", rs)
    return jsonify(ok=True, **_evalc_payload_for(pid))


@app.route("/api/p/<pid>/evalc/product", methods=["PUT"])
def evalc_product(pid):
    _pid(pid)
    rs = _reports(pid)
    rs["product"] = ((request.get_json(silent=True) or {}).get("product") or "").strip()
    store.save_json(pid, "reports.json", rs)
    return jsonify(ok=True)


@app.route("/api/p/<pid>/evalc/<int:stage>", methods=["GET"])
def evalc_get(pid, stage):
    _pid(pid)
    if store.load_json(pid, f"stage{stage}.json") is None:
        abort(404)
    ev = _evalc(pid, stage)
    return jsonify(**_evalc_payload(pid, ev, stage))


def _inputs_for_c(pid, stage, doc):
    """Evaluation B and A results for the stage (made now, and kept, when they have not been run yet)."""
    evb = _evalb(pid, stage)
    if evb is None:
        evb = {"results": classify.classify_doc(doc), "ai": False}
        store.save_json(pid, f"evalb_stage{stage}.json", evb)
    eva = _evala(pid, stage)
    if eva is None:
        eva = {"results": objectify.objectify_doc(doc), "ai": False}
        store.save_json(pid, f"evala_stage{stage}.json", eva)
    return evb["results"], eva["results"]


def _run_evalc(pid, stage, doc, use_ai, keep):
    rs = _reports(pid)
    typed, quant = _inputs_for_c(pid, stage, doc)
    results, findings = report_eval.evaluate(doc, typed, quant, rs["reports"], product=rs.get("product", ""), provider=get_provider(), use_ai=use_ai, keep=keep)
    old = _evalc(pid, stage)
    eq = equipment.for_doc(doc, typed, quant, provider=get_provider(), use_ai=use_ai, keep=(old or {}).get("equipment_edited"))
    ev = {"results": results, "findings": findings, "ai": use_ai, "equipment": eq}
    store.save_json(pid, f"evalc_stage{stage}.json", ev)
    return ev


@app.route("/api/p/<pid>/evalc/<int:stage>/run", methods=["POST"])
def evalc_run(pid, stage):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    if doc is None:
        abort(404)
    if not _reports(pid)["reports"]:
        return jsonify(error="Upload at least one test report first."), 400
    use_ai = bool((request.get_json(silent=True) or {}).get("ai")) and get_provider() is not None
    old = _evalc(pid, stage)
    ev = _run_evalc(pid, stage, doc, use_ai, (old or {}).get("results"))
    return jsonify(ok=True, **_evalc_payload(pid, ev, stage))


@app.route("/api/p/<pid>/evalc/<int:stage>/row/<uid>", methods=["PUT", "DELETE"])
def evalc_row(pid, stage, uid):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    ev = _evalc(pid, stage)
    if doc is None or ev is None or not any(r["uid"] == uid for r in doc["rows"]):
        abort(404)
    if request.method == "DELETE":                       # back to the automatic reading: recompute with this row not kept
        keep = {k: v for k, v in ev["results"].items() if k != uid}
        ev = _run_evalc(pid, stage, doc, ev.get("ai", False), keep)
    else:
        body = request.get_json(silent=True) or {}
        comp, why = body.get("compliance"), (body.get("observation") or "").strip()
        if comp not in report_eval.COMPLIANCE:
            return jsonify(error="Choose one of: " + ", ".join(report_eval.COMPLIANCE)), 400
        if comp in ("not applicable", "complies", "not-complies") and not why:
            return jsonify(error="Give the justification in the observation."), 400
        prev = ev["results"].get(uid, {})
        ev["results"][uid] = {"compliance": comp, "observations": ([why] if why else []) + [o for o in prev.get("observations", []) if o != why][:3],
                              "evidence": prev.get("evidence", []), "checks": prev.get("checks", []), "source": "user", "edited": True, "evaluated": True}
        store.save_json(pid, f"evalc_stage{stage}.json", ev)
    return jsonify(ok=True, row=report_eval.decorate({uid: ev["results"][uid]}).get(uid) if uid in ev["results"] else None, summary=report_eval.summarise(ev["results"]))


@app.route("/api/p/<pid>/export/<int:stage>/<fmt>")
def export(pid, stage, fmt):
    _pid(pid)
    doc = store.load_json(pid, f"stage{stage}.json")
    if doc is None or fmt not in ("json", "xlsx", "docx"):
        abort(404)
    references.hydrate_cites(doc.get("references", {}), doc)
    which = (request.args.get("eval") or "").lower()
    tag = {"a": "_evalA", "b": "_evalB", "c": "_evalC"}.get(which, "")
    if which == "c":
        ev = _evalc(pid, stage)
        if ev is None:
            return jsonify(error="Run the test-report evaluation first."), 400
        doc["evalc"], doc["evalc_findings"] = ev["results"], ev.get("findings", [])
        doc["equipment"] = _equipment_for(pid, stage, ev)
        doc["evalc_pending"] = report_eval.pending_documents(doc, ev["results"])
    if which in ("b", "c"):                               # each evaluation adds its columns to those of the earlier ones that have been run
        eva = _evala(pid, stage)
        if eva is not None:
            doc["objectified"] = eva["results"]
        evb = _evalb(pid, stage)
        doc["typed"] = (evb or {"results": classify.classify_doc(doc)})["results"]
    if which == "a":
        eva = _evala(pid, stage) or {"results": objectify.objectify_doc(doc)}
        doc["objectified"] = eva["results"]
    out = store.sub_path(pid, "outputs", f"stage{stage}{tag}.{fmt}")
    assets = store.sub_path(pid, "assets")
    {"json": exporters.to_json, "xlsx": lambda d, p: exporters.to_xlsx(d, p, assets), "docx": lambda d, p: exporters.to_docx(d, p, assets)}[fmt](doc, out)
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", doc["meta"].get("master_id") or "checklist").strip("_")
    return send_file(out, as_attachment=True, download_name=f"{base}_stage{stage}{tag}.{fmt}")


@app.route("/api/p/<pid>/assets/<path:name>")
def asset(pid, name):
    _pid(pid)
    root = os.path.realpath(store.sub_path(pid, "assets"))
    p = os.path.realpath(os.path.join(root, name))
    if not p.startswith(root + os.sep) or not os.path.exists(p):
        abort(404)
    return send_file(p)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
