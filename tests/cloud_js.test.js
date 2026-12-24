// static/device/cloud.js against a fake Firebase (in-memory Firestore, fake sign-in) and a fake engine.  Run: node tests/cloud_js.test.js
const assert0 = require("assert"), fs = require("fs"), path = require("path"), vm = require("vm");
const J = v => JSON.parse(JSON.stringify(v));
const assert = Object.assign((...a) => assert0(...a), assert0, {deepStrictEqual: (a, b, m) => assert0.deepStrictEqual(J(a), J(b), m)});
const SRC = fs.readFileSync(path.join(__dirname, "..", "static", "device", "cloud.js"), "utf8");

function world({cfg, user, docs = {}}) {
  const db = new Map(Object.entries(docs)), log = {opened: null, login: "", signedOut: false};
  const el = () => ({style: {}, set onclick(f) { this._c = f; }, get onclick() { return this._c; }, textContent: ""});
  const els = {"#login": el(), "#gsignin": el(), "#loginmsg": el(), "#signout": el()};
  let authCb = null;
  const docRef = p => ({
    get: async () => ({exists: db.has(p), data: () => db.get(p)}),
    set: async f => { db.set(p, f); }, delete: async () => { db.delete(p); },
  });
  const colRef = p => ({
    get: async () => { const d = [...db.keys()].filter(k => k.startsWith(p + "/") && !k.slice(p.length + 1).includes("/")).map(k => ({id: k.split("/").pop(), data: () => db.get(k)})); return {size: d.length, docs: d}; },
    doc: id => docRef(p + "/" + id),
  });
  const firestore = () => ({
    settings() {}, collection: colRef, doc: docRef,
    batch: () => { const ops = []; return {set: (r, f) => ops.push(["s", r, f]), delete: r => ops.push(["d", r]), commit: async () => { for (const o of ops) o[0] === "s" ? await o[1].set(o[2]) : await o[1].delete(); }}; },
  });
  firestore.Blob = {fromUint8Array: u => ({toUint8Array: () => u})};
  const auth = () => ({setPersistence: async () => {}, onAuthStateChanged: cb => { authCb = cb; }, signOut: async () => { log.signedOut = true; }, signInWithPopup: async () => {}});
  auth.Auth = {Persistence: {LOCAL: "local"}}; auth.GoogleAuthProvider = function () {};
  const firebase = {apps: [], initializeApp() { firebase.apps.push(1); }, auth, firestore};
  const ctx = {
    window: {STDCHECK_FIREBASE: cfg}, console, atob: s => Buffer.from(s, "base64").toString("binary"), btoa: s => Buffer.from(s, "binary").toString("base64"),
    Uint8Array, Response, URLSearchParams, Promise, JSON, Date, Math, Array, Object, String, Number, Error, setTimeout: (f, ms) => setTimeout(f, Math.min(ms, 5)), clearTimeout,
    localStorage: {getItem: () => null, setItem() {}},
    document: {
      querySelector: s => els[s], head: {appendChild: s => { setTimeout(() => s.onload && s.onload(), 0); }},
      createElement: () => ({}),
    },
    showLogin: m => { log.login = m; els["#login"].style.display = "flex"; },
  };
  ctx.window.openApp = u => { log.opened = u; };
  ctx.window.document = ctx.document; ctx.window.Capacitor = undefined;
  ctx.firebase = firebase;
  vm.createContext(ctx); vm.runInContext(SRC, ctx);
  return {S: ctx.window.StdCloud, db, log, els, signIn: async u => { await authCb(u); await new Promise(r => setTimeout(r, 30)); }, ctx};
}
const CFG = {enabled: true, owners: ["boss@example.com"], firebase: {projectId: "p", apiKey: "k"}};
const sleep = ms => new Promise(r => setTimeout(r, ms));
const post = (method, body) => ({method, body: JSON.stringify(body)});

(async () => {
  // 1. not switched on: the page keeps its own start-up
  let w = world({cfg: {enabled: false}});
  assert.strictEqual(await w.S.boot(), false); assert.strictEqual(await w.S.handle("GET", "/api/cloud", {}), null);

  // 2. an owner signs in, adds and removes a tester
  w = world({cfg: CFG});
  assert.strictEqual(await w.S.boot(), true);
  await w.signIn({uid: "u1", email: "Boss@Example.com", emailVerified: true});
  assert.deepStrictEqual(w.log.opened, {email: "boss@example.com", owner: true}); assert.strictEqual(w.S.uid, "u1");
  let r = await w.S.handle("POST", "/api/access", post("POST", {email: "Tester@Gmail.com", note: "n"}));
  let j = await r.json(); assert.strictEqual(r.status, 200); assert.deepStrictEqual(j.testers.map(t => t.email), ["tester@gmail.com"]); assert.deepStrictEqual(j.owners, ["boss@example.com"]);
  assert.ok(w.db.has("stdcheck_access/tester@gmail.com"));
  assert.strictEqual((await w.S.handle("POST", "/api/access", post("POST", {email: "not an address"}))).status, 400);
  j = await (await w.S.handle("DELETE", "/api/access", post("DELETE", {email: "tester@gmail.com"}))).json(); assert.deepStrictEqual(j.testers, []);
  const u = await (await w.S.handle("GET", "/api/usage", {})).json();
  assert.strictEqual(u.meters.find(m => m.kind === "writes").used, 1); assert.strictEqual(u.meters.find(m => m.kind === "deletes").used, 1); assert.ok(u.by.access.writes === 1);

  // 3. a stranger is stopped; a listed tester gets in and cannot use the Access page
  w = world({cfg: CFG});
  await w.S.boot(); await w.signIn({uid: "u2", email: "x@gmail.com", emailVerified: true});
  assert.strictEqual(w.log.opened, null); assert.ok(/not on the tester list/.test(w.log.login) && w.log.login.includes("x@gmail.com"));
  w = world({cfg: CFG, docs: {"stdcheck_access/x@gmail.com": {email: "x@gmail.com"}}});
  await w.S.boot(); await w.signIn({uid: "u2", email: "X@gmail.com", emailVerified: true});
  assert.deepStrictEqual(w.log.opened, {email: "x@gmail.com", owner: false});
  assert.strictEqual((await w.S.handle("GET", "/api/access", {})).status, 403); assert.strictEqual((await w.S.handle("GET", "/api/usage", {})).status, 403);
  w = world({cfg: CFG}); await w.S.boot(); await w.signIn({uid: "u3", email: "boss@example.com", emailVerified: false});
  assert.strictEqual(w.log.opened, null);

  // 4. a changed project is copied: only what the engine says, in Firestore's layout under the person's own uid
  w = world({cfg: CFG}); await w.S.boot(); await w.signIn({uid: "u1", email: "boss@example.com", emailVerified: true});
  const asked = [];
  w.S.setEngine(async (p, body) => {
    asked.push([p, body]);
    return {status: 200, json: {writes: [
      {op: "set", path: "chunks/f1.0", fields: {i: 0}, data: Buffer.from("zz").toString("base64")},
      {op: "set", path: "files/f1", fields: {name: "stage1.json", sha: "s", size: 2, n: 1}}],
      heads: [{fid: "f1", name: "stage1.json", sha: "s", n: 1}], meta: {id: "abcd1234", name: "Demo"}}};
  });
  w.S.touch("abcd1234"); await sleep(80);
  assert.deepStrictEqual(Object.keys(Object.fromEntries(w.db)).sort(), ["users/u1/projects/abcd1234", "users/u1/projects/abcd1234/chunks/f1.0", "users/u1/projects/abcd1234/files/f1"]);
  assert.strictEqual(Buffer.from(w.db.get("users/u1/projects/abcd1234/chunks/f1.0").data.toUint8Array()).toString(), "zz");
  assert.strictEqual(asked[0][0], "/api/_cloud/plan"); assert.deepStrictEqual(asked[0][1].remote, []);
  w.S.touch("abcd1234"); await sleep(80);                              // second round: the engine is told what is already there
  assert.deepStrictEqual(asked[1][1].remote.map(h => h.fid), ["f1"]);
  assert.deepStrictEqual((await w.S.listRemote()).map(p => p.id), ["abcd1234"]);
  assert.ok((await (await w.S.handle("GET", "/api/cloud", {})).json()).last_ok > 0);

  // 5. a new phone: the project is fetched piece by piece and handed to the engine
  const w2 = world({cfg: CFG, docs: Object.fromEntries(w.db)}); await w2.S.boot(); await w2.signIn({uid: "u1", email: "boss@example.com", emailVerified: true});
  let got = null; w2.S.setEngine(async (p, body) => { got = [p, body]; return {status: 200, json: {ok: true}}; });
  assert.strictEqual(await w2.S.restore("abcd1234"), true);
  assert.strictEqual(got[0], "/api/_cloud/restore"); assert.strictEqual(got[1].files[0].name, "stage1.json"); assert.strictEqual(Buffer.from(got[1].files[0].chunks[0], "base64").toString(), "zz");
  assert.strictEqual(await w2.S.restore("00000000"), false);

  // 6. somebody else's projects are never asked for: paths always start with the signed-in uid
  assert.ok([...w2.db.keys()].every(k => !k.startsWith("users/") || k.startsWith("users/u1/")));
  console.log("cloud_js: ok"); process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
