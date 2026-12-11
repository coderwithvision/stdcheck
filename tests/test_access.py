"""Access list: owners (ALLOWED_EMAILS) plus testers added in the app; only owners may change it."""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import app as A
from stdcheck import access, auth, cloud, store

PROJECT = "demo-project"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(email, uid="uid-x"):
    now = int(time.time())
    return jwt.encode({"iss": f"https://securetoken.google.com/{PROJECT}", "aud": PROJECT, "sub": uid, "iat": now, "exp": now + 3600,
                       "email": email, "email_verified": True}, KEY, algorithm="RS256", headers={"kid": "k1"})


@pytest.fixture
def on(monkeypatch, tmp_path):
    monkeypatch.setenv("FIREBASE_PROJECT_ID", PROJECT)
    monkeypatch.setenv("ALLOWED_EMAILS", "boss@example.com")
    monkeypatch.setenv("SECRET_KEY", "k")
    monkeypatch.setattr(auth, "_key_for", lambda kid: KEY.public_key())
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path))
    cloud.configure(None)
    access.reset_cache()
    yield
    access.reset_cache()


def login(client, email, uid):
    r = client.post("/api/session", json={"token": token(email, uid)})
    return r


def test_norm_treats_gmail_spellings_as_one_person():
    assert access.norm("Jane.Doe+x@GoogleMail.com") == "janedoe@gmail.com"
    assert access.norm("A.B@corp.com") == "a.b@corp.com"


def test_owner_adds_a_tester_who_can_then_sign_in_and_is_refused_after_removal(on):
    c = A.app.test_client()
    assert login(c, "tester@gmail.com", "t1").status_code == 401           # not on any list yet
    assert login(c, "boss@example.com", "b1").get_json()["user"]["owner"] is True
    r = c.post("/api/access", json={"email": "Tester@Gmail.com", "note": "Ravi"})
    assert r.status_code == 200 and [t["email"] for t in r.get_json()["testers"]] == ["tester@gmail.com"]
    t = A.app.test_client()
    j = login(t, "te.ster@gmail.com", "t1")                                 # same Google account, other spelling
    assert j.status_code == 200 and j.get_json()["user"]["owner"] is False
    assert t.get("/api/projects").status_code == 200
    assert c.delete("/api/access", json={"email": "tester@gmail.com"}).status_code == 200
    assert t.get("/api/projects").status_code == 401                        # the old cookie stops working
    assert login(A.app.test_client(), "tester@gmail.com", "t1").status_code == 401


def test_a_tester_cannot_open_or_change_the_list(on):
    c = A.app.test_client()
    login(c, "boss@example.com", "b1")
    c.post("/api/access", json={"email": "tester@gmail.com"})
    t = A.app.test_client()
    login(t, "tester@gmail.com", "t1")
    assert t.get("/api/access").status_code == 403
    assert t.post("/api/access", json={"email": "friend@gmail.com"}).status_code == 403
    assert A.app.test_client().get("/api/access").status_code == 401        # not signed in at all


def test_bad_addresses_and_owner_rules(on):
    c = A.app.test_client()
    login(c, "boss@example.com", "b1")
    for bad in ("", "nobody", "a@b", "x/y@z.com", "a b@c.com"):
        assert c.post("/api/access", json={"email": bad}).status_code == 400
    assert c.post("/api/access", json={"email": "BOSS@example.com"}).status_code == 400    # already an owner
    assert c.delete("/api/access", json={"email": "boss@example.com"}).status_code == 400  # owners cannot be removed here


def test_testers_are_kept_in_firestore_when_the_cloud_copy_is_on(on):
    fs = cloud.MemoryFirestore()
    cloud.configure(cloud.Cloud(fs))
    try:
        access.reset_cache()
        access.add("tester@gmail.com", by="boss@example.com")
        assert list(fs.docs) == ["stdcheck_access/tester@gmail.com"]
        access.reset_cache()                                                  # a restarted server reads it back
        assert access.is_allowed("tester@gmail.com")
        access.remove("tester@gmail.com")
        assert fs.docs == {} and not access.is_allowed("tester@gmail.com")
    finally:
        cloud.configure(None)


def test_an_unreachable_database_never_widens_access(on, monkeypatch):
    access.add("tester@gmail.com", by="boss@example.com")
    access.reset_cache()
    def boom():
        raise RuntimeError("down")
    monkeypatch.setattr(access, "_load", boom)
    assert access.is_allowed("boss@example.com")                           # owners always work
    assert not access.is_allowed("tester@gmail.com")                       # unknown stays refused (list empty after reset)


def test_tester_is_kept_and_works_when_the_database_write_limit_is_used_up(on):
    mem = cloud.MemoryFirestore()
    cloud.configure(cloud.Cloud(mem))
    full = {"on": True}
    real = mem.commit

    def commit(writes):
        if full["on"]:
            raise RuntimeError("Firestore 429: Quota exceeded for quota metric 'Free daily write units per project'")
        real(writes)
    mem.commit = commit
    access.add("new.tester@gmail.com", by="boss@example.com")
    assert access.is_allowed("newtester@gmail.com")             # works at once
    assert access.waiting() == 1 and access.testers()[0]["waiting"]
    full["on"] = False                                          # the limit resets
    access.reset_cache()
    assert access.is_allowed("newtester@gmail.com")
    assert access.waiting() == 0 and "stdcheck_access/newtester@gmail.com" in mem.docs
    access.remove("newtester@gmail.com")
    assert not access.is_allowed("newtester@gmail.com")


def test_other_database_errors_are_still_reported(on):
    mem = cloud.MemoryFirestore()
    cloud.configure(cloud.Cloud(mem))
    mem.commit = lambda w: (_ for _ in ()).throw(RuntimeError("Firestore 500: boom"))
    with pytest.raises(RuntimeError):
        access.add("x.y@example.org", by="boss@example.com")


def test_usage_meter_is_for_owners_only(on):
    c = A.app.test_client()
    assert c.get("/api/usage").status_code == 401
    login(c, "boss@example.com", "u1")
    assert c.get("/api/usage").status_code == 200
    access.add("t.tester@gmail.com", by="boss@example.com")
    c2 = A.app.test_client()
    login(c2, "t.tester@gmail.com", "u2")
    assert c2.get("/api/usage").status_code == 403
