"""On-device mode: the page is served with the device script, the engine bundle is complete, and the app accepts
requests handed over as raw bodies (which is how the page passes them to the worker)."""
import io
import os
import zipfile

from werkzeug.test import EnvironBuilder

import app as appmod
from helpers import FX


def test_device_page_and_engine_bundle():
    c = appmod.app.test_client()
    html = c.get("/device").get_data(as_text=True)
    assert '<script src="/static/device/device.js"></script></head>' in html and "StdCheck" in html
    names = zipfile.ZipFile(io.BytesIO(c.get("/device/engine.zip").data)).namelist()
    for need in ("app.py", "stdcheck/browser_shim.py", "stdcheck/pdflayout.py", "templates/index.html", "static/device/worker.js"):
        assert need in names
    assert not any("__pycache__" in n for n in names)


def test_requests_as_raw_bodies(tmp_path):
    c = appmod.app.test_client()
    pid = c.open("/api/projects", method="POST", data=b'{"name":"raw"}', content_type="application/json").get_json()["id"]
    env = EnvironBuilder(method="POST", data={"file": (open(os.path.join(FX, "master.txt"), "rb"), "m.txt")}).get_environ()
    body, ctype = env["wsgi.input"].read(), env["CONTENT_TYPE"]
    r = c.open(f"/api/p/{pid}/stage1", method="POST", data=body, content_type=ctype)
    assert r.status_code == 200 and not (r.get_json() or {}).get("error")
    x = c.open(f"/api/p/{pid}/export/1/xlsx", method="GET")
    assert x.status_code == 200 and "filename=" in x.headers["Content-Disposition"] and x.get_data()[:2] == b"PK"


def test_device_page_goes_to_the_server_unless_this_device_was_chosen():
    html = appmod.app.test_client().get("/device").get_data(as_text=True)
    assert 'localStorage.getItem("stdcheck_mode")!=="device"' in html and 'location.replace("/")' in html
    assert html.index("__stdcheckGoServer") < html.index('<script src="/static/device/device.js">')
    server = appmod.app.test_client().get("/").get_data(as_text=True)
    assert 'id="modepill"' in server and "static/device/device.js" not in server.split("</head>")[0]
