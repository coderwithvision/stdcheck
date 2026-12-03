/* StdCheck engine on the device: Python (Pyodide) in a background worker.
   The page talks to it with messages; every /api/... call becomes a call into the Flask app running here. */
const PYODIDE = "0.26.4";
importScripts(`https://cdn.jsdelivr.net/pyodide/v${PYODIDE}/full/pyodide.js`);
let py = null, handle = null, syncing = false, syncAgain = false, syncTimer = null;
const say = text => postMessage({type: "progress", text});

async function init(m) {
  say("Loading Python…");
  py = await loadPyodide();
  py.setStdout({batched: t => postMessage({type: "log", text: t})});
  py.setStderr({batched: t => postMessage({type: "log", text: "! " + t})});
  say("Installing libraries…");
  await py.loadPackage("micropip");
  const later = [];
  for (const n of ["numpy", "pillow", "lxml", "cryptography", "openpyxl", "requests", "packaging", "et_xmlfile", "typing-extensions", "ssl", "sqlite3"]) {
    try { await py.loadPackage(n); } catch (e) { later.push(n); }
  }
  py.globals.set("later", later);
  await py.runPythonAsync(`
import micropip, sys, types
await micropip.install(list(later) + ["pdfminer.six", "python-docx", "flask", "pyjwt", "itsdangerous", "charset-normalizer"], keep_going=True)
try:
    await micropip.install("pypdfium2")
except Exception:
    for name in ("pypdfium2", "pypdfium2.raw", "pypdfium2._helpers"):     # page pictures come from pdf.js instead (stdcheck/browser_shim.py)
        mod = types.ModuleType(name); mod.__version__ = "0"; sys.modules[name] = mod
await micropip.install("pdfplumber", deps=False)
`);
  say("Loading StdCheck…");
  const r = await fetch(m.engine);
  if (!r.ok) throw new Error("Could not load the engine (HTTP " + r.status + "). Sign in on the main page first.");
  py.FS.writeFile("/tmp/engine.zip", new Uint8Array(await r.arrayBuffer()));
  say("Opening your saved projects…");
  py.FS.mkdirTree("/data");
  py.FS.mount(py.FS.filesystems.IDBFS, {}, "/data");
  await new Promise((ok, bad) => py.FS.syncfs(true, e => e ? bad(e) : ok()));
  await py.runPythonAsync(`
import zipfile, sys, os
os.makedirs("/app", exist_ok=True)
zipfile.ZipFile("/tmp/engine.zip").extractall("/app")
os.chdir("/app"); sys.path.insert(0, "/app")
os.environ["STDCHECK_DATA"] = "/data"
os.environ.pop("FIREBASE_PROJECT_ID", None)
import app as appmod
from pyodide.ffi import to_js
_client = appmod.app.test_client()

def handle(method, path, ctype, body, headers):
    kw = {"content_type": ctype} if ctype else {}
    data = bytes(body.to_py()) if body is not None else None
    hdrs = headers.to_py() if headers is not None else {}
    r = _client.open(path, method=method, data=data, headers=hdrs, **kw)
    return to_js([r.status_code, [[k, v] for k, v in r.headers.items()], r.get_data()], create_pyproxies=False)
`);
  handle = py.globals.get("handle");
  return {ok: true};
}

function scheduleSync() {
  clearTimeout(syncTimer);
  syncTimer = setTimeout(doSync, 800);
}
function doSync() {
  if (syncing) { syncAgain = true; return; }
  syncing = true;
  py.FS.syncfs(false, e => {
    syncing = false;
    if (e) postMessage({type: "log", text: "! could not save to the device: " + e});
    if (syncAgain) { syncAgain = false; doSync(); }
  });
}

async function request(m) {
  const body = m.body ? m.body : null;
  const res = handle(m.method, m.path, m.ctype || null, body, m.headers || {});
  const out = res.toJs ? res.toJs() : res;
  if (res.destroy) res.destroy();
  const data = out[2] instanceof Uint8Array ? out[2] : new Uint8Array(out[2]);
  if (m.method !== "GET") scheduleSync();
  return {status: out[0], headers: out[1], body: data};
}

onmessage = async ev => {
  const m = ev.data;
  try {
    let result;
    if (m.type === "init") result = await init(m);
    else if (m.type === "write") { py.FS.mkdirTree(m.path.slice(0, m.path.lastIndexOf("/"))); py.FS.writeFile(m.path, m.bytes); result = {ok: true}; }
    else if (m.type === "request") result = await request(m);
    else if (m.type === "flush") { doSync(); result = {ok: true}; }
    const transfer = result && result.body ? [result.body.buffer] : [];
    postMessage({id: m.id, ok: true, result}, transfer);
  } catch (e) {
    postMessage({id: m.id, ok: false, error: String(e && e.message || e)});
  }
};
