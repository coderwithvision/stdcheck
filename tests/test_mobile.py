import os
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_build_www_makes_a_self_contained_folder():
    subprocess.run([sys.executable, os.path.join(ROOT, "mobile", "build_www.py")], check=True, cwd=ROOT)
    www = os.path.join(ROOT, "mobile", "www")
    html = open(os.path.join(www, "index.html"), encoding="utf-8").read()
    assert "/static/device/device.js" in html
    for rel in ("static/device/device.js", "static/device/worker.js", "static/icons/icon-512.png"):
        assert os.path.exists(os.path.join(www, rel)), rel
    names = zipfile.ZipFile(os.path.join(www, "device", "engine.zip")).namelist()
    assert "app.py" in names and any(n.startswith("stdcheck/") for n in names)
