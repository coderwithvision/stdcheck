"""Cloud copy without a server: the engine prepares and unpacks the pieces (stdcheck/cloudpack.py), the page talks to Firestore."""
import base64
import json
import os
import zlib

import pytest

from stdcheck import cloudpack


def _project(tmp_path, files):
    root = tmp_path / "p1"
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return str(root)


def _apply(plan, store):
    """What the page does with a plan: write the documents into a fake Firestore (dict path -> fields)."""
    for w in plan["writes"]:
        if w["op"] == "set":
            f = dict(w["fields"])
            if "data" in w:
                f["data"] = base64.b64decode(w["data"])
            store[w["path"]] = f
        else:
            store.pop(w["path"], None)


def _remote(store):
    return [dict(v, fid=k.split("/")[1]) for k, v in store.items() if k.startswith("files/")]


def test_plan_writes_only_what_changed(tmp_path):
    root = _project(tmp_path, {"project.json": json.dumps({"id": "p1", "name": "Demo", "created": "x"}), "stage1.json": "{}", "uploads/a.pdf": b"%PDF" + os.urandom(900_000)})
    cloud = {}
    p = cloudpack.plan(root, "p1", [], chunk=200_000)
    assert p["changed"] == 3 and p["meta"]["name"] == "Demo"
    assert any(w["path"].startswith("chunks/") and len(base64.b64decode(w["data"])) <= 200_000 for w in p["writes"])
    _apply(p, cloud)
    again = cloudpack.plan(root, "p1", p["heads"], chunk=200_000)
    assert again["writes"] == [] and again["meta"] is None
    with open(os.path.join(root, "stage1.json"), "w") as f:
        f.write('{"a": 1}')
    third = cloudpack.plan(root, "p1", _remote(cloud))
    assert [w["path"].split("/")[0] for w in third["writes"]] == ["chunks", "files"] and third["meta"]


def test_removed_files_are_removed_from_the_cloud(tmp_path):
    root = _project(tmp_path, {"project.json": "{}", "uploads/a.txt": "hello"})
    cloud = {}
    p = cloudpack.plan(root, "p1", [])
    _apply(p, cloud)
    os.remove(os.path.join(root, "uploads", "a.txt"))
    q = cloudpack.plan(root, "p1", _remote(cloud))
    assert {w["op"] for w in q["writes"]} == {"delete"} and len(q["writes"]) == 2
    _apply(q, cloud)
    assert not any("chunks/" in k and cloud[k] for k in cloud if k.startswith("files/")) and len(_remote(cloud)) == 1


def test_outputs_are_not_copied(tmp_path):
    root = _project(tmp_path, {"project.json": "{}", "outputs/big.docx": b"x" * 1000})
    assert [h["name"] for h in cloudpack.plan(root, "p1", [])["heads"]] == ["project.json"]


def _files_from(store):
    out = []
    for h in _remote(store):
        n = h["n"]
        out.append({"name": h["name"], "sha": h["sha"], "n": n, "chunks": [base64.b64encode(store[f"chunks/{h['fid']}.{i}"]["data"]).decode() for i in range(n)]})
    return out


def test_round_trip_rebuilds_the_folder(tmp_path):
    data = {"project.json": json.dumps({"id": "p1", "name": "Demo"}), "stage1.json": '{"x": [1,2,3]}', "assets/img/1.png": os.urandom(5000), "uploads/z.pdf": b"%PDF" + os.urandom(450_000)}
    root = _project(tmp_path, data)
    cloud = {}
    _apply(cloudpack.plan(root, "p1", [], chunk=100_000), cloud)
    other = str(tmp_path / "new" / "p1")
    assert cloudpack.restore(other, _files_from(cloud)) == len(data)
    for rel, d in data.items():
        assert open(os.path.join(other, rel), "rb").read() == (d if isinstance(d, bytes) else d.encode())
    assert os.path.isdir(os.path.join(other, "outputs"))


def test_damaged_or_incomplete_or_unsafe_copies_are_refused(tmp_path):
    root = _project(tmp_path, {"project.json": "{}", "stage1.json": '{"a": 1}'})
    cloud = {}
    _apply(cloudpack.plan(root, "p1", []), cloud)
    files = _files_from(cloud)
    dest = str(tmp_path / "x")
    bad = json.loads(json.dumps(files)); bad[0]["sha"] = "0" * 40
    with pytest.raises(ValueError, match="damaged"):
        cloudpack.restore(dest, bad)
    short = json.loads(json.dumps(files)); short[0]["n"] = 2
    with pytest.raises(ValueError, match="incomplete"):
        cloudpack.restore(dest, short)
    evil = json.loads(json.dumps(files)); evil[0]["name"] = "../../etc/x"
    with pytest.raises(ValueError, match="unsafe"):
        cloudpack.restore(dest, evil)
    assert not os.path.exists(os.path.join(dest, "stage1.json"))     # nothing was written before the check passed


def test_device_endpoints_and_separate_folders_per_person(tmp_path, monkeypatch):
    from stdcheck import store
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path))
    import app as A
    c = A.app.test_client()
    mine = {"X-Device-User": "uidA"}
    pid = c.post("/api/projects", json={"name": "Mine"}, headers=mine).get_json()["id"]
    assert c.get("/api/projects", headers={"X-Device-User": "uidB"}).get_json() == []          # another person on the same phone sees nothing
    assert [p["id"] for p in c.get("/api/projects", headers=mine).get_json()] == [pid]
    plan = c.post("/api/_cloud/plan", json={"pid": pid, "remote": []}, headers=mine).get_json()
    assert plan["changed"] >= 1 and plan["meta"]["name"] == "Mine"
    assert c.post("/api/_cloud/plan", json={"pid": pid, "remote": []}, headers={"X-Device-User": "uidB"}).status_code == 404
    cloud = {}
    _apply(plan, cloud)
    r = c.post("/api/_cloud/restore", json={"pid": pid, "files": _files_from(cloud)}, headers={"X-Device-User": "uidB"})
    assert r.status_code == 200
    assert [p["id"] for p in c.get("/api/projects", headers={"X-Device-User": "uidB"}).get_json()] == [pid]
    assert c.post("/api/_cloud/restore", json={"pid": "../x", "files": []}).status_code == 400
    assert c.get("/api/projects", headers={"X-Device-User": "../../etc"}).status_code == 200   # a bad id falls back to the local user, never a path
