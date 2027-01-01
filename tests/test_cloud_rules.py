"""The Firestore rules and the config that fills them in (scripts/publish-rules.mjs)."""
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "mobile"))


def test_rules_have_exactly_one_owners_marker_and_close_everything_else():
    rules = open(os.path.join(ROOT, "firestore.rules"), encoding="utf-8").read()
    assert rules.count("/*OWNERS*/") == 1
    assert re.search(r"match /\{document=\*\*\} \{\s*allow read, write: if false;", rules)
    for must in ("request.auth.uid == uid", "email_verified == true", "stdcheck_access"):
        assert must in rules
    # nothing writes outside the two areas
    assert re.findall(r"match (/[^ ]+)", rules).count("/users/{uid}/projects/{pid}") == 1


def test_config_placeholder_keeps_the_app_open_and_local():
    cfg = json.load(open(os.path.join(ROOT, "firebase-app-config.json"), encoding="utf-8"))
    if cfg["enabled"]:
        assert cfg["firebase"]["projectId"] and cfg["firebase"]["apiKey"] and cfg["owners"]
    for k in ("enabled", "owners", "firebase", "firestoreDatabaseId"):
        assert k in cfg


def test_bundle_carries_the_public_config_only(tmp_path):
    import build_www
    out = str(tmp_path / "www")
    build_www.build(out, 3, "https://o.github.io/stdcheck/update")
    js = open(os.path.join(out, "static", "live", "build-info.js"), encoding="utf-8").read()
    assert "STDCHECK_FIREBASE=" in js and "_help" not in js and "private_key" not in js
    html = open(os.path.join(out, "index.html"), encoding="utf-8").read()
    assert html.index("/static/device/cloud.js") < html.index("/static/device/device.js")


def test_publish_script_fills_in_the_owners(tmp_path):
    node = shutil.which("node")
    if not node:
        import pytest
        pytest.skip("node is not installed")
    work = tmp_path / "w"
    work.mkdir()
    shutil.copy(os.path.join(ROOT, "firestore.rules"), work)
    shutil.copytree(os.path.join(ROOT, "scripts"), work / "scripts")
    cfg = {"enabled": True, "owners": ["Boss@Example.com", "bad'quote@x.com"], "firestoreDatabaseId": "(default)", "firebase": {"projectId": "demo"}}
    (work / "firebase-app-config.json").write_text(json.dumps(cfg))
    # the script would call Google: run only its first lines, up to reading the rules, by evaluating them with the network functions stubbed
    src = (work / "scripts" / "publish-rules.mjs").read_text()
    head = src.split("const b64 =")[0].replace("import crypto from 'node:crypto';", "").replace("const sa = JSON.parse(rawSecret.startsWith", "const sa = {private_key: 'k', client_email: 'e'}; const unused = (rawSecret.startsWith").replace("|| '{}');\nif (!sa", "|| '{}');\nif (!sa")
    (work / "t.mjs").write_text(head + "\nconsole.log(rules.match(/mail\\(\\) in \\[[^\\]]*\\]/)[0]);\n")
    r = subprocess.run([node, "t.mjs"], cwd=work, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "mail() in ['boss@example.com']"
