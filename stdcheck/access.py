"""Who may sign in: the owners (Render setting ALLOWED_EMAILS) plus testers the owners add inside the app.

Owners  - the e-mail addresses in the ALLOWED_EMAILS setting.  They can always sign in and are the only people who can open the
          Access page and add or remove testers.  Nothing in the app can lock an owner out.
Testers - added on the Access page (type an e-mail, press Add).  Stored in Firestore, collection ``stdcheck_access`` (one small
          document per tester), so they survive a restart of the free host and no setting has to be edited.  Without Firestore
          (a copy on your own computer) they are kept in ``data/access.json``.

Both lists are compared after the same clean-up (see ``norm``), so ``Jane.Doe@Gmail.com`` and ``janedoe@gmail.com`` are one person,
as they are for Google.  The list is read from Firestore at most once a minute (and again right after a change), so a signed-in
visit costs no database reads; a removed tester is signed out within about a minute.
"""
import json
import os
import re
import threading
import time

COLLECTION = "stdcheck_access"
TTL = 60.0
_EMAIL = re.compile(r"^[A-Za-z0-9._+-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,253}[A-Za-z0-9])?\.[A-Za-z]{2,24}$")
_lock = threading.Lock()
_cache = {"at": 0.0, "recs": {}, "error": None}


class AccessError(Exception):
    pass


def norm(email):
    """One spelling per Google account: lower case; for Gmail, no dots, no +tag, googlemail.com = gmail.com."""
    e = (email or "").strip().lower()
    if "@" not in e:
        return e
    local, domain = e.rsplit("@", 1)
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.split("+", 1)[0].replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def check_address(email):
    e = (email or "").strip()
    if not _EMAIL.match(e) or "/" in e or ".." in e:
        raise AccessError("That does not look like an e-mail address.")
    return e.lower()


# ---- owners ---------------------------------------------------------------------------------------------------------
def owners():
    return {norm(e) for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()}


def is_owner(email):
    return norm(email) in owners()


# ---- where the tester list lives --------------------------------------------------------------------------------------
def _fs():
    from stdcheck import cloud
    c = cloud.get()
    return c.fs if c else None


def _file():
    from stdcheck import store
    return os.path.join(store.DATA_DIR, "access.json")


def _load():
    fs = _fs()
    if fs is not None:
        return {norm(d.get("email", i)): {"email": d.get("email", i), "added_by": d.get("added_by", ""),
                                          "added_at": d.get("added_at", ""), "note": d.get("note", "")}
                for i, d in fs.list_docs(COLLECTION)}
    try:
        with open(_file(), encoding="utf-8") as f:
            return {norm(r["email"]): r for r in json.load(f)}
    except (OSError, ValueError, KeyError):
        return {}


def _refresh(force=False):
    with _lock:
        if not force and time.time() - _cache["at"] < TTL:
            return _cache["recs"]
        try:
            _cache["recs"], _cache["error"] = _load(), None
        except Exception as e:                 # database not reachable: keep the last known list, never open the door wider
            _cache["error"] = f"{e.__class__.__name__}: {e}"
        _cache["at"] = time.time()
        return _cache["recs"]


def reset_cache():
    with _lock:
        _cache.update(at=0.0, recs={}, error=None)


# ---- questions the sign-in asks ---------------------------------------------------------------------------------------
def is_allowed(email):
    n = norm(email)
    return bool(n) and (n in owners() or n in _refresh())


def testers():
    return sorted(_refresh().values(), key=lambda r: r.get("added_at", ""))


def status():
    _refresh()
    return {"error": _cache["error"], "storage": "firestore" if _fs() is not None else "file"}


# ---- changes (owners only; the caller checks that) ----------------------------------------------------------------------
def add(email, by="", note=""):
    e = check_address(email)
    n = norm(e)
    if n in owners():
        raise AccessError("That address is an owner already.")
    rec = {"email": e, "added_by": by, "added_at": time.strftime("%Y-%m-%d %H:%M", time.gmtime()) + " UTC", "note": (note or "").strip()[:120]}
    fs = _fs()
    if fs is not None:
        fs.commit([("set", f"{COLLECTION}/{n}", rec)])
    else:
        recs = dict(_load())
        recs[n] = rec
        _write_file(recs)
    _refresh(force=True)
    return rec


def remove(email):
    n = norm(email)
    if n in owners():
        raise AccessError("An owner cannot be removed here. Change the ALLOWED_EMAILS setting on Render instead.")
    fs = _fs()
    if fs is not None:
        fs.commit([("delete", f"{COLLECTION}/{n}")])
    else:
        recs = dict(_load())
        recs.pop(n, None)
        _write_file(recs)
    _refresh(force=True)


def _write_file(recs):
    os.makedirs(os.path.dirname(_file()), exist_ok=True)
    with open(_file(), "w", encoding="utf-8") as f:
        json.dump(sorted(recs.values(), key=lambda r: r.get("added_at", "")), f, indent=1)
