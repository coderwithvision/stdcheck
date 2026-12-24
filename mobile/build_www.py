"""Builds the installed app's web files: the "on this device" version of StdCheck as plain files, ready for Capacitor to wrap into an app
and for GitHub Pages to hand out as a live update.

    python mobile/build_www.py [--out DIR] [--build N] [--feed URL]

www/index.html           the screens (the /device?bundled=1 page: no server, live-update script included)
www/static/...           device.js, worker.js, live/*.js, icons
www/static/live/build-info.js   which build this is, which native shell it fits, where the update feed is
www/device/engine.zip    the Python engine that runs inside the app (Pyodide)
www/files.json           every file with its SHA-1 (what a live update downloads and checks)
www/native-id.txt        the native-shell fingerprint (mobile/native_id.py)
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)


def build(out, build_no=0, feed=""):
    import app as A
    from native_id import native_id

    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "device"))
    c = A.app.test_client()
    page = c.get("/device?bundled=1")
    zipped = c.get("/device/engine.zip")
    if page.status_code != 200 or zipped.status_code != 200:
        raise SystemExit(f"could not build: /device {page.status_code}, engine.zip {zipped.status_code}")
    with open(os.path.join(out, "index.html"), "wb") as f:
        f.write(page.data)
    with open(os.path.join(out, "device", "engine.zip"), "wb") as f:
        f.write(zipped.data)
    shutil.copytree(os.path.join(ROOT, "static"), os.path.join(out, "static"), ignore=shutil.ignore_patterns("__pycache__"))
    nid = native_id()
    info = {"build": int(build_no), "native": nid, "feed": feed.rstrip("/")}
    cfg = json.load(open(os.path.join(ROOT, "firebase-app-config.json"), encoding="utf-8"))
    cfg.pop("_help", None)
    with open(os.path.join(out, "static", "live", "build-info.js"), "w", encoding="utf-8") as f:
        f.write("window.STDCHECK_BUILD=" + json.dumps(info) + ";\n")
        f.write("window.STDCHECK_FIREBASE=" + json.dumps(cfg) + ";\n")       # public identifiers only; the rules decide who may do what
    with open(os.path.join(out, "native-id.txt"), "w") as f:
        f.write(nid)
    files = []
    for dp, _, fns in os.walk(out):
        for fn in sorted(fns):
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, out).replace(os.sep, "/")
            data = open(full, "rb").read()
            files.append({"p": rel, "h": hashlib.sha1(data).hexdigest(), "s": len(data)})
    files.sort(key=lambda x: x["p"])
    with open(os.path.join(out, "files.json"), "w") as f:
        json.dump({"version": f"1.0.{int(build_no)}", "files": files}, f)
    print("built", out, "- build", build_no, "native", nid, "-", len(files), "files,", sum(x["s"] for x in files) // 1024, "KB, engine", len(zipped.data) // 1024, "KB")
    return info


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "www"))
    ap.add_argument("--build", default=os.environ.get("STDCHECK_BUILD", "0"))
    ap.add_argument("--feed", default=os.environ.get("STDCHECK_FEED", ""))
    a = ap.parse_args()
    build(a.out, a.build, a.feed)
