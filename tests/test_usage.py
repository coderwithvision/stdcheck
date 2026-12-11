"""Usage meter: counts what StdCheck sends to Firestore against the free daily allowance."""
import pytest

import app as A
from stdcheck import access, auth, cloud, store, usage


class FakeResp:
    def __init__(self, code=200, body=None):
        self.status_code, self._b, self.text = code, body or {}, "x"

    def json(self):
        return self._b


@pytest.fixture
def fs(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path))
    usage.reset()

    class Acct:
        project_id = "p"

        def token(self):
            return "t"
    f = cloud.FirestoreREST(Acct())
    f.http = type("H", (), {"request": lambda *a, **k: FakeResp(200, {"documents": [{"name": "x/a", "fields": {}}, {"name": "x/b", "fields": {}}]})})()
    return f


def test_writes_deletes_and_reads_are_counted_by_area(fs):
    fs.commit([("set", "users/u/projects/p", {"a": 1}), ("set", "users/u/projects/p/files/f", {"a": 1}), ("delete", "users/u/projects/p/chunks/f.0"),
               ("set", "stdcheck_access/a@b.c", {"email": "a@b.c"})])
    fs.list_docs("stdcheck_access")
    s = usage.snapshot()
    m = {x["kind"]: x for x in s["meters"]}
    assert (m["writes"]["used"], m["deletes"]["used"], m["reads"]["used"]) == (3, 1, 2)
    assert s["by"]["project saves"]["writes"] == 2 and s["by"]["tester list"]["writes"] == 1
    assert m["writes"]["pct"] == 0.0 or m["writes"]["pct"] == round(100 * 3 / 20000, 1)
    assert s["level"] == "ok"


def test_refused_call_is_not_counted_and_marks_the_limit(fs):
    fs.http = type("H", (), {"request": lambda *a, **k: FakeResp(429)})()
    cloud.time.sleep = lambda *_: None
    with pytest.raises(RuntimeError):
        fs.commit([("set", "users/u/projects/p", {"a": 1})])
    s = usage.snapshot()
    assert s["meters"][0]["used"] == 0 and s["level"] == "full" and s["limit_hit"]


def test_levels_and_new_day(monkeypatch, fs):
    usage.record("writes", 10_000, "users/u")
    assert usage.snapshot()["level"] == "mid"
    usage.record("writes", 6_500, "users/u")
    assert usage.snapshot()["level"] == "high"
    monkeypatch.setattr(usage, "today", lambda: "2099-01-01")
    s = usage.snapshot()
    assert s["day"] == "2099-01-01" and s["meters"][0]["used"] == 0


def test_endpoint_is_for_owners(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DATA_DIR", str(tmp_path))
    usage.reset()
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)
    cloud.configure(None)
    c = A.app.test_client()
    j = c.get("/api/usage").get_json()
    assert j["enabled"] is False and j["meters"][0]["limit"] == 20000
