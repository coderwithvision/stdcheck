"""Cloud copy of every project in Firestore, in small pieces (online version).

A free host forgets its disk whenever it restarts, so each project folder is mirrored to Firestore:

  users/<uid>/projects/<pid>                  {id, name, created, updated}
  users/<uid>/projects/<pid>/files/<fid>      {name, sha, size, n, updated}      one small "head" per file
  users/<uid>/projects/<pid>/chunks/<fid>.<i> {i, data}                            the file, zlib-compressed, <= CHUNK bytes each

Nothing near Firestore's 1 MB document limit is ever written.  The local folder stays the working copy (fast, and the rest
of the app is unchanged); a background thread copies what changed to Firestore a couple of seconds after each save, and a
project that is not on the local disk (new container) is rebuilt from Firestore when it is opened.

The server talks to Firestore with a service account (an "admin" key kept as a host secret), so the Firestore rules need no
change and the Life app's rules stay as they are.  Every path starts with the signed-in user's id; the server never reads
another user's folder.

Environment
  FIREBASE_SERVICE_ACCOUNT   the service-account key (JSON text).  Switches the cloud copy on.
  FIRESTORE_DATABASE_ID      database name (default: "firestoreDatabaseId" of the Firebase web config, else "(default)")
"""
import base64
import hashlib
import json
import logging
import os
import posixpath
import threading
import time
import zlib

import jwt

from stdcheck import usage

log = logging.getLogger("stdcheck.cloud")
CHUNK = 200_000                  # bytes per Firestore document (after compression)
SKIP_TOP = {"outputs"}           # exports are rebuilt on demand
BATCH_WRITES, BATCH_BYTES = 200, 3_000_000
DEBOUNCE = 2.0


# ---------------------------------------------------------------------------------------------------------------------
# Firestore REST (plain python values in, plain python values out)
# ---------------------------------------------------------------------------------------------------------------------
def _enc(v):
    if isinstance(v, bytes):
        return {"bytesValue": base64.b64encode(v).decode()}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    return {"stringValue": str(v)}


def _dec(v):
    if "bytesValue" in v:
        return base64.b64decode(v["bytesValue"])
    if "integerValue" in v:
        return int(v["integerValue"])
    if "booleanValue" in v:
        return v["booleanValue"]
    return v.get("stringValue", "")


class ServiceAccount:
    """OAuth token from a service-account key (JWT bearer flow)."""

    def __init__(self, info, session=None):
        self.info, self._session, self._tok, self._exp = info, session, None, 0

    @property
    def project_id(self):
        return self.info["project_id"]

    def token(self):
        if self._tok and time.time() < self._exp - 120:
            return self._tok
        import requests
        now = int(time.time())
        uri = self.info.get("token_uri", "https://oauth2.googleapis.com/token")
        assertion = jwt.encode({"iss": self.info["client_email"], "scope": "https://www.googleapis.com/auth/datastore",
                                "aud": uri, "iat": now, "exp": now + 3600}, self.info["private_key"], algorithm="RS256")
        r = (self._session or requests).post(uri, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}, timeout=20)
        if r.status_code != 200:
            raise RuntimeError(f"Google refused the service-account key ({r.status_code}): {r.text[:200]}")
        j = r.json()
        self._tok, self._exp = j["access_token"], now + int(j.get("expires_in", 3600))
        return self._tok


class FirestoreREST:
    def __init__(self, account, database="(default)", session=None):
        import requests
        self.account, self.database, self.http = account, database, session or requests.Session()
        self.root = f"projects/{account.project_id}/databases/{database}/documents"
        self.base = "https://firestore.googleapis.com/v1/"

    def _call(self, method, url, **kw):
        last = None
        for attempt in range(4):
            r = self.http.request(method, url, headers={"Authorization": f"Bearer {self.account.token()}"}, timeout=40, **kw)
            if r.status_code in (429, 500, 502, 503, 504):
                last = r
                time.sleep(0.5 * 2 ** attempt)
                continue
            return r
        return last

    def _check(self, r, ok=(200,)):
        if r.status_code == 429:
            usage.mark_limit_hit()
        if r.status_code not in ok:
            raise RuntimeError(f"Firestore {r.status_code}: {r.text[:300]}")
        return r

    def commit(self, writes):
        """writes: ("set", path, {field: value}) or ("delete", path)."""
        body = []
        for w in writes:
            if w[0] == "set":
                body.append({"update": {"name": f"{self.root}/{w[1]}", "fields": {k: _enc(v) for k, v in w[2].items()}}})
            else:
                body.append({"delete": f"{self.root}/{w[1]}"})
        if body:
            self._check(self._call("POST", f"{self.base}{self.root}:commit", json={"writes": body}))
            for w in writes:                                    # counted only once Firestore has accepted them
                usage.record("writes" if w[0] == "set" else "deletes", 1, w[1])

    def list_docs(self, collection):
        out, token = [], None
        while True:
            url = f"{self.base}{self.root}/{collection}?pageSize=300" + (f"&pageToken={token}" if token else "")
            r = self._call("GET", url)
            if r.status_code == 404:
                return out
            j = self._check(r).json()
            usage.record("reads", max(1, len(j.get("documents", []))), collection)
            for d in j.get("documents", []):
                out.append((d["name"].rsplit("/", 1)[1], {k: _dec(v) for k, v in d.get("fields", {}).items()}))
            token = j.get("nextPageToken")
            if not token:
                return out

    def batch_get(self, paths):
        r = self._check(self._call("POST", f"{self.base}{self.root}:batchGet", json={"documents": [f"{self.root}/{p}" for p in paths]}))
        got = {}
        for p in paths:
            usage.record("reads", 1, p)
        for item in r.json():
            if "found" in item:
                d = item["found"]
                got[d["name"][len(self.root) + 1:]] = {k: _dec(v) for k, v in d.get("fields", {}).items()}
        return got


class MemoryFirestore:
    """Same interface in memory (tests, and a quick local trial)."""

    def __init__(self):
        self.docs, self.commits = {}, []

    def commit(self, writes):
        self.commits.append(list(writes))
        for w in writes:
            if w[0] == "set":
                self.docs[w[1]] = dict(w[2])
            else:
                self.docs.pop(w[1], None)

    def list_docs(self, collection):
        pre = collection + "/"
        return sorted((p[len(pre):], dict(f)) for p, f in self.docs.items() if p.startswith(pre) and "/" not in p[len(pre):])

    def batch_get(self, paths):
        return {p: dict(self.docs[p]) for p in paths if p in self.docs}


# ---------------------------------------------------------------------------------------------------------------------
# Mirroring a project folder
# ---------------------------------------------------------------------------------------------------------------------
def _fid(rel):
    return hashlib.sha1(rel.encode()).hexdigest()[:24]


def _sha(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _safe_rel(rel):
    n = posixpath.normpath(rel.replace("\\", "/"))
    if not rel or n.startswith("/") or n == ".." or n.startswith("../") or ":" in n.split("/")[0]:
        raise ValueError(f"unsafe path from the cloud copy: {rel!r}")
    return n


class Cloud:
    def __init__(self, fs, chunk=CHUNK):
        self.fs, self.chunk = fs, chunk
        self._manifest = {}          # (uid, pid) -> {rel: head}
        self._seen = {}              # (uid, pid, rel) -> (mtime_ns, size, sha)
        self._lock = threading.RLock()
        self.last_ok = self.last_error = None

    # -- paths
    @staticmethod
    def _pp(uid, pid):
        return f"users/{uid}/projects/{pid}"

    def _scan(self, uid, pid, root):
        found = {}
        for dp, dns, fns in os.walk(root):
            if dp == root:
                dns[:] = [d for d in dns if d not in SKIP_TOP]
            for fn in fns:
                p = os.path.join(dp, fn)
                rel = os.path.relpath(p, root).replace(os.sep, "/")
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                key = (uid, pid, rel)
                c = self._seen.get(key)
                if c and c[0] == st.st_mtime_ns and c[1] == st.st_size:
                    sha = c[2]
                else:
                    sha = _sha(p)
                    self._seen[key] = (st.st_mtime_ns, st.st_size, sha)
                found[rel] = (sha, st.st_size, p)
        return found

    def _remote(self, uid, pid, fresh=False):
        k = (uid, pid)
        if fresh or k not in self._manifest:
            self._manifest[k] = {h["name"]: dict(h, fid=fid) for fid, h in self.fs.list_docs(f"{self._pp(uid, pid)}/files")}
        return self._manifest[k]

    # -- local -> cloud
    def sync(self, uid, pid, root):
        """Copy what changed in the project folder to Firestore.  Returns the number of files written + removed."""
        with self._lock:
            local, remote = self._scan(uid, pid, root), self._remote(uid, pid)
            pp, writes, size, changed = self._pp(uid, pid), [], 0, 0
            done_heads = {}

            def flush():
                nonlocal writes, size
                if writes:
                    self.fs.commit(writes)
                    writes, size = [], 0

            def add(w, n=0):
                nonlocal size
                writes.append(w)
                size += n
                if len(writes) >= BATCH_WRITES or size >= BATCH_BYTES:
                    flush()

            for rel, (sha, fsize, path) in sorted(local.items()):
                h = remote.get(rel)
                if h and h["sha"] == sha:
                    continue
                with open(path, "rb") as f:
                    z = zlib.compress(f.read(), 6)
                parts = [z[i:i + self.chunk] for i in range(0, len(z), self.chunk)] or [b""]
                fid = _fid(rel)
                for i, part in enumerate(parts):
                    add(("set", f"{pp}/chunks/{fid}.{i}", {"i": i, "data": part}), len(part))
                for i in range(len(parts), h["n"] if h else 0):
                    add(("delete", f"{pp}/chunks/{fid}.{i}"))
                head = {"name": rel, "sha": sha, "size": fsize, "n": len(parts), "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
                add(("set", f"{pp}/files/{fid}", head))
                done_heads[rel] = dict(head, fid=fid)
                changed += 1
            for rel, h in list(remote.items()):
                if rel not in local:
                    for i in range(h["n"]):
                        add(("delete", f"{pp}/chunks/{h['fid']}.{i}"))
                    add(("delete", f"{pp}/files/{h['fid']}"))
                    done_heads[rel] = None
                    changed += 1
            if changed or not self._manifest.get((uid, pid, "meta")):
                meta = {}
                mp = os.path.join(root, "project.json")
                if os.path.exists(mp):
                    with open(mp, encoding="utf-8") as f:
                        meta = json.load(f)
                add(("set", pp, {"id": pid, "name": meta.get("name", "Untitled project"), "created": meta.get("created", ""),
                                 "updated": time.strftime("%Y-%m-%d %H:%M:%S")}))
                self._manifest[(uid, pid, "meta")] = True
            flush()
            for rel, h in done_heads.items():
                if h is None:
                    remote.pop(rel, None)
                else:
                    remote[rel] = h
            self.last_ok, self.last_error = time.time(), None
            return changed

    # -- cloud -> local
    def list_projects(self, uid):
        return [{"id": d.get("id", i), "name": d.get("name", ""), "created": d.get("created", "")}
                for i, d in self.fs.list_docs(f"users/{uid}/projects")]

    def has_project(self, uid, pid):
        return any(p["id"] == pid for p in self.list_projects(uid))

    def restore(self, uid, pid, root):
        """Rebuild the project folder from Firestore.  False when this user has no such project."""
        with self._lock:
            if not self.has_project(uid, pid):
                return False
            pp, heads = self._pp(uid, pid), self._remote(uid, pid, fresh=True)
            os.makedirs(root, exist_ok=True)
            for sub in ("uploads", "assets", "outputs"):
                os.makedirs(os.path.join(root, sub), exist_ok=True)
            for rel, h in heads.items():
                dest = os.path.join(root, *_safe_rel(rel).split("/"))
                parts = {}
                names = [f"{pp}/chunks/{h['fid']}.{i}" for i in range(h["n"])]
                for k in range(0, len(names), 20):
                    got = self.fs.batch_get(names[k:k + 20])
                    for nme, f in got.items():
                        parts[f["i"]] = f["data"]
                if len(parts) != h["n"]:
                    raise RuntimeError(f"The cloud copy of {rel} is incomplete ({len(parts)} of {h['n']} pieces).")
                data = zlib.decompress(b"".join(parts[i] for i in range(h["n"])))
                if hashlib.sha1(data).hexdigest() != h["sha"]:
                    raise RuntimeError(f"The cloud copy of {rel} is damaged (checksum differs).")
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(data)
                st = os.stat(dest)
                self._seen[(uid, pid, rel)] = (st.st_mtime_ns, st.st_size, h["sha"])
            self._manifest[(uid, pid, "meta")] = True
            return True

    def check(self, uid="_selftest"):
        """Write, read back and delete one small document (shows that the key and database name are right)."""
        path = f"users/{uid}/selftest/ping"
        self.fs.commit([("set", path, {"data": b"ok", "i": 1})])
        got = self.fs.batch_get([path])
        self.fs.commit([("delete", path)])
        if got.get(path, {}).get("data") != b"ok":
            raise RuntimeError("Firestore did not return what was written.")
        return True


class Syncer:
    """Copies projects to Firestore in the background, a moment after the last change."""

    def __init__(self, cloud, debounce=DEBOUNCE):
        self.cloud, self.debounce = cloud, debounce
        self._due, self._cv, self._thread = {}, threading.Condition(), None
        self._busy = False

    def schedule(self, uid, pid, root):
        with self._cv:
            self._due[(uid, pid)] = (time.time() + self.debounce, root)
            if not self._thread or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True, name="stdcheck-cloud-sync")
                self._thread.start()
            self._cv.notify_all()

    def pending(self):
        with self._cv:
            return len(self._due) + (1 if self._busy else 0)

    def _run(self):
        while True:
            with self._cv:
                while not self._due:
                    self._cv.wait(timeout=60)
                    if not self._due:
                        self._thread = None
                        return
                now = time.time()
                ready = [k for k, (t, _) in self._due.items() if t <= now]
                if not ready:
                    self._cv.wait(timeout=max(0.05, min(t for t, _ in self._due.values()) - now))
                    continue
                key = ready[0]
                _, root = self._due.pop(key)
                self._busy = True
            try:
                self.cloud.sync(key[0], key[1], root)
            except Exception as e:                      # keep trying later; the status line shows the error
                quota = "429" in str(e) or "Quota" in str(e)
                self.cloud.last_error = ("Firestore's free daily write limit is used up; saving resumes by itself when it resets"
                                         if quota else f"{e.__class__.__name__}: {e}")
                log.warning("cloud sync failed for %s: %s", key, e)
                with self._cv:                          # a used-up daily limit does not clear for hours: do not hammer it every 30 s
                    self._due.setdefault(key, (time.time() + (1800 if quota else 30), root))
            finally:
                with self._cv:
                    self._busy = False
                    self._cv.notify_all()

    def flush(self, timeout=30):
        """Wait until everything scheduled has been copied (tests, shutdown)."""
        end = time.time() + timeout
        with self._cv:
            for k, (t, r) in list(self._due.items()):
                self._due[k] = (0, r)
            self._cv.notify_all()
            while (self._due or self._busy) and time.time() < end:
                self._cv.wait(timeout=0.1)
        return not self.pending()


# ---------------------------------------------------------------------------------------------------------------------
# Switching it on
# ---------------------------------------------------------------------------------------------------------------------
_state = {"cloud": None, "syncer": None, "tried": False, "error": None}


def configure(cloud):
    """Use this Cloud (tests pass a MemoryFirestore-backed one)."""
    _state.update(cloud=cloud, syncer=Syncer(cloud) if cloud else None, tried=True, error=None)
    return cloud


def get():
    if not _state["tried"]:
        _state["tried"] = True
        raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
        if raw:
            try:
                acct = ServiceAccount(json.loads(raw))
                db = os.environ.get("FIRESTORE_DATABASE_ID", "").strip()
                if not db:
                    from stdcheck import auth
                    db = auth.web_config().get("firestoreDatabaseId", "") or "(default)"
                c = Cloud(FirestoreREST(acct, db))
                _state.update(cloud=c, syncer=Syncer(c))
            except Exception as e:
                _state["error"] = f"The service-account key could not be read: {e}"
                log.error(_state["error"])
    return _state["cloud"]


def syncer():
    get()
    return _state["syncer"]


def status():
    c = get()
    if not c:
        return {"enabled": False, "error": _state["error"]}
    return {"enabled": True, "pending": _state["syncer"].pending(), "last_ok": c.last_ok, "error": c.last_error}
