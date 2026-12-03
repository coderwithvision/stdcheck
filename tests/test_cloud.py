"""Cloud copy: projects are mirrored to Firestore in small pieces and can be rebuilt on a fresh disk."""
import json
import os
import random

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from stdcheck import cloud, store


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path / "disk1"))
    fs = cloud.MemoryFirestore()
    c = cloud.configure(cloud.Cloud(fs, chunk=1000))
    store.hooks["restore"] = lambda uid, pid, d: c.restore(uid, pid, d)
    store.hooks["list"] = lambda uid: c.list_projects(uid)
    store.set_user("alice")
    yield fs, c, tmp_path, monkeypatch
    store.hooks.clear()
    store.set_user("local")
    cloud.configure(None)


def make_project(name="P"):
    meta = store.create_project(name)
    pid = meta["id"]
    store.save_json(pid, "stage1.json", {"rows": [{"uid": i, "text": "sentence %d shall hold" % i} for i in range(400)]})
    random.seed(1)
    open(store.sub_path(pid, "assets", "fig.png"), "wb").write(bytes(random.getrandbits(8) for _ in range(5000)))   # incompressible
    open(store.sub_path(pid, "uploads", "std.pdf"), "wb").write(b"%PDF " + b"x" * 3000)
    open(store.sub_path(pid, "outputs", "x.xlsx"), "wb").write(b"export")
    return pid


def test_every_piece_is_small_and_exports_are_skipped(env):
    fs, c, *_ = env
    pid = make_project()
    c.sync("alice", pid, store.project_dir(pid))
    chunks = [(p, f) for p, f in fs.docs.items() if "/chunks/" in p]
    assert chunks and all(len(f["data"]) <= 1000 for _, f in chunks)
    assert len([1 for p in fs.docs if "/files/" in p]) == 4                  # project.json, stage1.json, fig.png, std.pdf
    assert not any("x.xlsx" in json.dumps({k: str(v) for k, v in f.items()}) for f in fs.docs.values())
    assert fs.docs[f"users/alice/projects/{pid}"]["name"] == "P"
    assert max(len(json.dumps({k: str(v) for k, v in f.items()})) for f in fs.docs.values()) < 5000


def test_rebuild_on_a_fresh_disk_gives_identical_files(env):
    fs, c, tmp, mp = env
    pid = make_project("Wire")
    root = store.project_dir(pid)
    c.sync("alice", pid, root)
    want = {rel: open(os.path.join(root, *rel.split("/")), "rb").read() for rel in ("project.json", "stage1.json", "assets/fig.png", "uploads/std.pdf")}
    # a new container: empty disk, new Cloud object, same Firestore
    mp.setattr(store, "DATA_DIR", str(tmp / "disk2"))
    c2 = cloud.configure(cloud.Cloud(fs, chunk=1000))
    store.hooks["restore"] = lambda uid, p, d: c2.restore(uid, p, d)
    store.hooks["list"] = lambda uid: c2.list_projects(uid)
    assert [p["name"] for p in store.list_projects()] == ["Wire"]               # listed although not on this disk
    assert store.load_json(pid, "stage1.json")["rows"][399]["uid"] == 399          # opening it rebuilds the folder
    root2 = store.project_dir(pid)
    for rel, data in want.items():
        assert open(os.path.join(root2, *rel.split("/")), "rb").read() == data
    assert os.path.isdir(os.path.join(root2, "outputs"))


def test_only_changed_files_are_written_again_and_removals_follow(env):
    fs, c, *_ = env
    pid = make_project()
    root = store.project_dir(pid)
    assert c.sync("alice", pid, root) == 4
    n = len(fs.commits)
    assert c.sync("alice", pid, root) == 0 and len(fs.commits) == n             # nothing changed: nothing written
    big = len([p for p in fs.docs if "/chunks/" in p])
    store.save_json(pid, "stage1.json", {"rows": []})
    os.remove(os.path.join(root, "uploads", "std.pdf"))
    assert c.sync("alice", pid, root) == 2
    heads = {h["name"] for _, h in fs.list_docs(f"users/alice/projects/{pid}/files")}
    assert heads == {"project.json", "stage1.json", "assets/fig.png"}
    ids = {p.split("/")[-1].split(".")[0] for p in fs.docs if "/chunks/" in p}
    assert ids == {p.split("/")[-1] for p in fs.docs if "/files/" in p}        # no orphan pieces left behind
    # shrinking a file removes its surplus pieces: every head has exactly n pieces and there are no others
    store.save_json(pid, "stage1.json", {"rows": [{"t": "x" * 20}]})
    assert c.sync("alice", pid, root) == 1
    for _, h in fs.list_docs(f"users/alice/projects/{pid}/files"):
        mine = [p for p in fs.docs if "/chunks/" in p and p.split("/")[-1].startswith(cloud._fid(h["name"]) + ".")]
        assert len(mine) == h["n"]
    assert len([p for p in fs.docs if "/chunks/" in p]) < big


def test_users_cannot_see_each_others_projects(env):
    fs, c, *_ = env
    pid = make_project("Alice only")
    c.sync("alice", pid, store.project_dir(pid))
    store.set_user("bob")
    assert store.list_projects() == []
    with pytest.raises(KeyError):
        store.project_dir(pid)
    assert c.restore("bob", pid, os.path.join(store.DATA_DIR, "users", "bob", "projects", pid)) is False


def test_damaged_or_incomplete_copy_is_reported_not_used(env):
    fs, c, tmp, mp = env
    pid = make_project()
    c.sync("alice", pid, store.project_dir(pid))
    victim = next(p for p in fs.docs if "/chunks/" in p)
    saved = fs.docs.pop(victim)
    with pytest.raises(RuntimeError, match="incomplete"):
        c.restore("alice", pid, str(tmp / "r1"))
    fs.docs[victim] = dict(saved, data=cloud.zlib.compress(b"tampered"))        # a piece that decompresses but is wrong
    with pytest.raises(RuntimeError, match="damaged"):
        c.restore("alice", pid, str(tmp / "r2"))


def test_paths_coming_back_from_the_cloud_must_stay_inside_the_project():
    for bad in ("../x", "/etc/passwd", "..", "C:/x", ""):
        with pytest.raises(ValueError):
            cloud._safe_rel(bad)
    assert cloud._safe_rel("assets/a.png") == "assets/a.png"


def test_background_copy_follows_requests(env):
    fs, c, *_ = env
    import app as appmod
    appmod.app.config["TESTING"] = True
    monkeypatch = env[3]
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)
    store.set_user("local")
    cl = appmod.app.test_client()
    pid = cl.post("/api/projects", json={"name": "Auto"}).get_json()["id"]
    assert cloud.syncer().flush(10)
    assert fs.docs[f"users/local/projects/{pid}"]["name"] == "Auto"
    assert cl.get("/api/cloud").get_json()["enabled"] is True
    assert cl.get("/api/cloud?test=1").get_json()["test"] == "ok"


def test_service_account_token_request_and_firestore_calls_are_well_formed():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    info = {"project_id": "proj", "client_email": "sa@proj.iam.gserviceaccount.com", "private_key": pem, "token_uri": "https://oauth2.googleapis.com/token"}
    calls = []

    class R:
        def __init__(self, status=200, body=None):
            self.status_code, self._b, self.text = status, body if body is not None else {}, "x"
            self.headers = {}

        def json(self):
            return self._b

    class S:
        def post(self, url, data=None, timeout=None, **kw):
            calls.append(("token", url, data))
            return R(200, {"access_token": "T", "expires_in": 3600})

        def request(self, method, url, headers=None, json=None, timeout=None, **kw):
            calls.append((method, url, headers, json))
            if url.endswith(":batchGet"):
                return R(200, [{"found": {"name": "projects/proj/databases/db1/documents/a/b", "fields": {"i": {"integerValue": "0"}, "data": {"bytesValue": "b2s="}}}}, {"missing": "x"}])
            return R(200, {"documents": [{"name": "projects/proj/databases/db1/documents/users/u/projects/p1", "fields": {"name": {"stringValue": "N"}}}]})

    acct = cloud.ServiceAccount(info, session=S())
    fs = cloud.FirestoreREST(acct, "db1", session=S())
    fs.commit([("set", "users/u/x", {"n": 3, "data": b"ok", "s": "t"}), ("delete", "users/u/y")])
    method, url, headers, body = calls[-1]
    assert url == "https://firestore.googleapis.com/v1/projects/proj/databases/db1/documents:commit" and headers["Authorization"] == "Bearer T"
    assert body["writes"][0]["update"]["fields"] == {"n": {"integerValue": "3"}, "data": {"bytesValue": "b2s="}, "s": {"stringValue": "t"}}
    assert body["writes"][1] == {"delete": "projects/proj/databases/db1/documents/users/u/y"}
    assertion = next(c for c in calls if c[0] == "token")[2]["assertion"]
    claims = jwt.decode(assertion, key.public_key(), algorithms=["RS256"], audience="https://oauth2.googleapis.com/token")
    assert claims["iss"] == info["client_email"] and "datastore" in claims["scope"]
    assert fs.list_docs("users/u/projects") == [("p1", {"name": "N"})]
    assert fs.batch_get(["a/b"]) == {"a/b": {"i": 0, "data": b"ok"}}
