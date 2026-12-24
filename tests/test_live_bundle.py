"""The app's web bundle (mobile/build_www.py) and what a live update relies on."""
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "mobile"))


def _build(tmp_path, build=41, feed="https://owner.github.io/stdcheck/update"):
    import build_www
    out = str(tmp_path / "www")
    info = build_www.build(out, build, feed)
    return out, info


def test_bundle_is_self_contained_and_has_no_server_redirect(tmp_path):
    out, info = _build(tmp_path)
    html = open(os.path.join(out, "index.html"), encoding="utf-8").read()
    assert "__stdcheckBundled=true" in html
    assert "__stdcheckGoServer" not in html and 'location.replace("/")' not in html.split("<body")[0]
    heads = re.findall(r'<script src="(/static/[^"]+)">', html)
    assert heads.index("/static/live/build-info.js") < heads.index("/static/live/plan.js") < heads.index("/static/live/live.js") < heads.index("/static/device/device.js")
    for rel in ("device/engine.zip", "static/device/worker.js", "static/live/live.js", "native-id.txt"):
        assert os.path.exists(os.path.join(out, rel)), rel
    assert info["build"] == 41 and re.fullmatch(r"[0-9a-f]{10}", info["native"])


def test_build_info_and_file_list(tmp_path):
    out, info = _build(tmp_path, build=7)
    js = open(os.path.join(out, "static", "live", "build-info.js")).read()
    first = js.splitlines()[0]
    assert json.loads(first.split("=", 1)[1].rstrip(";")) == info
    lst = json.load(open(os.path.join(out, "files.json")))
    assert lst["version"] == "1.0.7"
    paths = {f["p"] for f in lst["files"]}
    assert "index.html" in paths and "device/engine.zip" in paths and "files.json" not in paths
    for f in lst["files"]:
        data = open(os.path.join(out, f["p"]), "rb").read()
        assert hashlib.sha1(data).hexdigest() == f["h"] and len(data) == f["s"], f["p"]
    # every file name is one the app accepts
    for p in paths:
        assert not p.startswith(".") and ".." not in p.split("/")


def test_native_id_ignores_screens_but_not_plugins(tmp_path):
    import native_id
    a = native_id.native_id()
    assert a == native_id.native_id()
    root = tmp_path / "r"
    (root / "mobile").mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"dependencies": {"@capacitor/core": "^8.0.0", "left-pad": "1"}}))
    (root / "capacitor.config.json").write_text("{}")
    base = native_id.native_id(str(root))
    (root / "package.json").write_text(json.dumps({"dependencies": {"@capacitor/core": "^8.9.0", "left-pad": "2"}}))
    assert native_id.native_id(str(root)) == base                      # versions and non-native packages do not change the shell
    (root / "package.json").write_text(json.dumps({"dependencies": {"@capacitor/core": "^8.0.0", "@capacitor/camera": "^8.0.0"}}))
    assert native_id.native_id(str(root)) != base                      # a new plugin does


def test_page_in_a_browser_still_offers_the_server_switch():
    import app as A
    page = A.app.test_client().get("/device").get_data(as_text=True)
    assert "__stdcheckGoServer" in page and "__stdcheckBundled" not in page


def test_live_update_flow_on_a_fake_phone(tmp_path):
    """tests/live_flow.test.js: check, download with checksums, restart, trial, make permanent, fall back; runs where node exists."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        import pytest
        pytest.skip("node is not installed")
    out, _ = _build(tmp_path, build=7, feed="https://f.test/update")
    for t in ("live_plan.test.js", "cloud_js.test.js"):
        r = subprocess.run([node, os.path.join(ROOT, "tests", t)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
    r = subprocess.run([node, os.path.join(ROOT, "tests", "live_flow.test.js"), out], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "live_flow: ok" in r.stdout, r.stdout + r.stderr
