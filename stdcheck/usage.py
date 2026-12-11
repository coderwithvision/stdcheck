"""Usage meter: how much of Firestore's free daily allowance StdCheck has used today.

Firestore's free tier (Spark) allows, per Google Cloud project and per day: 50,000 document reads, 20,000 writes and
20,000 deletes.  The day ends at midnight Pacific time (about 12:30 pm in India).  Every call this server makes to Firestore
is counted here (see ``cloud.FirestoreREST``), split into project saves, the tester list and anything else.

Only StdCheck's own calls are counted.  The Life app shares the same project and the same allowance but is not visible
from here; when Firestore refuses a call because the allowance is gone ("429"), the meter shows "limit reached" whatever
the counts say.  Counts are kept in ``data/usage.json`` so a restart of the app does not reset them (a restart of the free
host, which wipes its disk, does).
"""
import json
import os
import threading
import time
from datetime import datetime

LIMITS = {"reads": 50_000, "writes": 20_000, "deletes": 20_000}
AREAS = ("project saves", "tester list", "other")
_lock = threading.Lock()
_state = {"day": None, "reads": 0, "writes": 0, "deletes": 0, "by": {}, "limit_hit": None, "saved": 0.0}
_loaded = False


def today():
    """The Firestore quota day (Pacific time)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")
    except Exception:
        return time.strftime("%Y-%m-%d", time.gmtime(time.time() - 8 * 3600))


def _file():
    from stdcheck import store
    return os.path.join(store.DATA_DIR, "usage.json")


def area_of(path):
    p = (path or "").strip("/")
    if p.startswith("users/"):
        return "project saves"
    if p.startswith("stdcheck_access"):
        return "tester list"
    return "other"


def _roll():
    """Caller holds the lock.  Load the saved counts once, and start a fresh day when the day changed."""
    global _loaded
    if not _loaded:
        _loaded = True
        try:
            with open(_file(), encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and saved.get("day") == today():
                _state.update({k: saved[k] for k in ("day", "reads", "writes", "deletes", "by", "limit_hit") if k in saved})
        except (OSError, ValueError):
            pass
    d = today()
    if _state["day"] != d:
        _state.update(day=d, reads=0, writes=0, deletes=0, by={}, limit_hit=None)


def _save(force=False):
    if not force and time.time() - _state["saved"] < 5:
        return
    _state["saved"] = time.time()
    try:
        os.makedirs(os.path.dirname(_file()), exist_ok=True)
        with open(_file(), "w", encoding="utf-8") as f:
            json.dump({k: _state[k] for k in ("day", "reads", "writes", "deletes", "by", "limit_hit")}, f)
    except OSError:
        pass


def record(kind, n=1, path=""):
    """kind: 'reads' | 'writes' | 'deletes'."""
    if n <= 0:
        return
    with _lock:
        _roll()
        _state[kind] += n
        a = _state["by"].setdefault(area_of(path), {"reads": 0, "writes": 0, "deletes": 0})
        a[kind] += n
        _save()


def mark_limit_hit():
    with _lock:
        _roll()
        _state["limit_hit"] = time.strftime("%H:%M UTC", time.gmtime())
        _save(force=True)


def reset():
    """Tests."""
    global _loaded
    with _lock:
        _loaded = True
        _state.update(day=today(), reads=0, writes=0, deletes=0, by={}, limit_hit=None, saved=0.0)


def snapshot():
    with _lock:
        _roll()
        s = {k: _state[k] for k in ("day", "reads", "writes", "deletes", "limit_hit")}
        by = json.loads(json.dumps(_state["by"]))
    meters = []
    for k in ("writes", "reads", "deletes"):
        meters.append({"kind": k, "used": s[k], "limit": LIMITS[k], "pct": round(100.0 * s[k] / LIMITS[k], 1)})
    worst = max(m["pct"] for m in meters)
    level = "full" if s["limit_hit"] or worst >= 100 else "high" if worst >= 80 else "mid" if worst >= 50 else "ok"
    from stdcheck import cloud
    return {"enabled": bool(cloud.get()), "day": s["day"], "meters": meters, "level": level, "limit_hit": s["limit_hit"],
            "by": {a: by.get(a, {"reads": 0, "writes": 0, "deletes": 0}) for a in AREAS},
            "resets": "midnight Pacific time (about 12:30 pm in India)",
            "note": "Counts only what StdCheck itself did. The Life app uses the same free allowance and is not included."}
