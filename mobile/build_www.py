"""Builds mobile/www/: the "on this device" version of StdCheck as plain files, ready for Capacitor to wrap into an app.

    python mobile/build_www.py

www/index.html          the normal screens plus device.js (what /device serves)
www/static/...          device.js, worker.js, icons
www/device/engine.zip   the Python engine that runs inside the app (Pyodide)
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "www")
sys.path.insert(0, ROOT)


def main():
    import app as A

    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, "device"))
    c = A.app.test_client()
    page = c.get("/device")
    zipped = c.get("/device/engine.zip")
    if page.status_code != 200 or zipped.status_code != 200:
        raise SystemExit(f"could not build: /device {page.status_code}, engine.zip {zipped.status_code}")
    with open(os.path.join(OUT, "index.html"), "wb") as f:
        f.write(page.data)
    with open(os.path.join(OUT, "device", "engine.zip"), "wb") as f:
        f.write(zipped.data)
    shutil.copytree(os.path.join(ROOT, "static"), os.path.join(OUT, "static"))
    print("built", OUT, "- index", len(page.data) // 1024, "KB, engine", len(zipped.data) // 1024, "KB")


if __name__ == "__main__":
    main()
