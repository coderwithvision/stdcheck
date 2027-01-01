/* StdCheck sign-in and cloud copy, without a server (the way the Life app does it).

   - Sign-in: Google, through Firebase Authentication. In the installed app the phone's own Google sign-in is used
     (plugin @capacitor-firebase/authentication, "skipNativeAuth"), and its token is handed to the web SDK; in a browser a popup is used.
   - Who may use it: owners (listed in firebase-app-config.json and in firestore.rules) and testers (documents in stdcheck_access, which the
     owners add on the Access page). The Firestore rules enforce this; the checks here only give friendly messages.
   - Projects: the engine (in the worker) keeps the working copy on the phone. After a change this file copies what changed to
     users/<uid>/projects/<pid>/... in Firestore (layout: stdcheck/cloudpack.py) and rebuilds a project from there when it is opened on a
     phone that does not have it. The engine only prepares and unpacks the pieces; all talking to Firestore happens here.
   - The little database meter counts what this phone read and wrote today (Firestore's free allowance is per project, shared by all phones).
   Does nothing (the app stays open and local) while firebase-app-config.json says "enabled": false. */
(() => {
  const CFG = window.STDCHECK_FIREBASE || {};
  const SDK = "10.12.2";
  const enabled = !!(CFG.enabled && CFG.firebase && CFG.firebase.projectId && CFG.firebase.apiKey);
  const C = window.Capacitor, NATIVE = !!(C && C.isNativePlatform && C.isNativePlatform());
  const owners = (CFG.owners || []).map(e => String(e).trim().toLowerCase());
  const EMAIL = /^[A-Za-z0-9._+-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,253}[A-Za-z0-9])?\.[A-Za-z]{2,24}$/;
  const LIMITS = {writes: 20000, reads: 50000, deletes: 20000};
  const $ = s => document.querySelector(s);
  const S = {enabled, uid: null, email: "", owner: false, db: null, auth: null, engine: null, lastOk: 0, lastError: "", pending: 0, limitUntil: 0};

  // ---- the database meter (kept on this phone, per Pacific-time day) --------------------------------------------------
  const pacificDay = () => new Date().toLocaleDateString("en-CA", {timeZone: "America/Los_Angeles"});
  let meter = (() => { try { const m = JSON.parse(localStorage.getItem("stdcheck.meter") || "null"); if (m && m.day === pacificDay()) return m; } catch (e) {} return {day: pacificDay(), reads: 0, writes: 0, deletes: 0, by: {}, limit_hit: ""}; })();
  const areaOf = p => /^stdcheck_access/.test(p) ? "access" : /\/(files|chunks)/.test(p) ? "project files" : /^users\//.test(p) ? "projects" : "other";
  function count(kind, n, path) {
    if (meter.day !== pacificDay()) meter = {day: pacificDay(), reads: 0, writes: 0, deletes: 0, by: {}, limit_hit: ""};
    meter[kind] += n; const a = areaOf(path || ""); (meter.by[a] = meter.by[a] || {reads: 0, writes: 0, deletes: 0})[kind] += n;
    try { localStorage.setItem("stdcheck.meter", JSON.stringify(meter)); } catch (e) {}
  }
  function usageJson() {
    const meters = ["writes", "reads", "deletes"].map(k => ({kind: k, used: meter[k], limit: LIMITS[k], pct: Math.round(1000 * meter[k] / LIMITS[k]) / 10}));
    const worst = Math.max(...meters.map(m => m.pct));
    const by = {}; for (const a of ["projects", "project files", "access", "other"]) by[a] = meter.by[a] || {reads: 0, writes: 0, deletes: 0};
    return {enabled, day: meter.day, meters, level: meter.limit_hit || worst >= 100 ? "full" : worst >= 80 ? "high" : worst >= 50 ? "mid" : "ok", limit_hit: meter.limit_hit || null, by,
      resets: "midnight Pacific time (about 12:30 pm in India)", note: "Counts what this phone did. Other phones use the same free allowance and are not included."};
  }

  // ---- helpers ------------------------------------------------------------------------------------------------------
  const loadScript = src => new Promise((ok, bad) => { const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = () => bad(new Error("Could not load " + src)); document.head.appendChild(s); });
  const toB64 = u8 => { let s = ""; for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000)); return btoa(s); };
  const fromB64 = b => { const s = atob(b), u = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i); return u; };
  const json = (obj, status = 200) => new Response(JSON.stringify(obj), {status, headers: {"Content-Type": "application/json"}});
  const base = pid => `users/${S.uid}/projects/${pid}`;
  const note = e => { const c = e && e.code || ""; return c === "resource-exhausted" ? "Firestore's free daily limit is used up; saving resumes after it resets" : c === "permission-denied" ? "Not allowed by the database rules (is this address on the tester list?)" : String((e && e.message) || e).slice(0, 200); };
  function hit(e) { if (e && e.code === "resource-exhausted") { meter.limit_hit = new Date().toISOString().slice(11, 16) + " UTC"; S.limitUntil = Date.now() + 30 * 60 * 1000; count("reads", 0, ""); } }

  // ---- projects in the cloud ------------------------------------------------------------------------------------------
  const heads = {};
  async function loadHeads(pid, fresh) {
    if (!fresh && heads[pid]) return heads[pid];
    const snap = await S.db.collection(base(pid) + "/files").get();
    count("reads", Math.max(1, snap.size), base(pid) + "/files");
    return (heads[pid] = snap.docs.map(d => Object.assign({fid: d.id}, d.data())));
  }
  const timers = {}, running = {}, again = {};
  function touch(pid) {
    if (!enabled || !S.uid || !S.db) return;
    S.pending++; clearTimeout(timers[pid]);
    timers[pid] = setTimeout(() => { S.pending = Math.max(0, S.pending - 1); run(pid); }, 3000);
  }
  async function run(pid) {
    if (running[pid]) { again[pid] = true; return; }
    if (Date.now() < S.limitUntil) { timers[pid] = setTimeout(() => run(pid), S.limitUntil - Date.now() + 1000); return; }
    running[pid] = true;
    try { await sync(pid); S.lastOk = Date.now() / 1000; S.lastError = ""; }
    catch (e) { S.lastError = note(e); hit(e); console.warn("cloud save failed", e); timers[pid] = setTimeout(() => run(pid), e && e.code === "resource-exhausted" ? 30 * 60 * 1000 : 30000); }
    finally { running[pid] = false; if (again[pid]) { again[pid] = false; run(pid); } }
  }
  async function sync(pid) {
    const remote = await loadHeads(pid);
    const r = await S.engine("/api/_cloud/plan", {pid, remote});
    if (r.status === 404) return;                                   // the project is gone from this phone
    if (r.status !== 200) throw new Error(r.json.error || "plan failed " + r.status);
    const {writes, heads: after, meta} = r.json, root = base(pid);
    let batch = S.db.batch(), n = 0, bytes = 0;
    const flush = async () => { if (n) { await batch.commit(); batch = S.db.batch(); n = 0; bytes = 0; } };
    for (const w of writes) {
      const ref = S.db.doc(root + "/" + w.path);
      if (w.op === "set") {
        const f = Object.assign({}, w.fields);
        if (w.data) { const u = fromB64(w.data); f.data = firebase.firestore.Blob.fromUint8Array(u); bytes += u.length; }
        batch.set(ref, f); count("writes", 1, root + "/" + w.path);
      } else { batch.delete(ref); count("deletes", 1, root + "/" + w.path); }
      if (++n >= 300 || bytes > 3e6) await flush();
    }
    if (meta) { batch.set(S.db.doc(root), meta); count("writes", 1, root); n++; }
    await flush();
    heads[pid] = after;
    remoteList = null;
  }
  let remoteList = null, remoteAt = 0;
  async function listRemote() {
    if (!enabled || !S.db) return [];
    if (remoteList && Date.now() - remoteAt < 5 * 60 * 1000) return remoteList;
    try {
      const snap = await S.db.collection(`users/${S.uid}/projects`).get();
      count("reads", Math.max(1, snap.size), `users/${S.uid}/projects`);
      remoteList = snap.docs.map(d => { const x = d.data(); return {id: x.id || d.id, name: x.name || "", created: x.created || ""}; }); remoteAt = Date.now();
    } catch (e) { S.lastError = note(e); hit(e); remoteList = remoteList || []; }
    return remoteList;
  }
  async function restore(pid) {
    const hs = await loadHeads(pid, true);
    if (!hs.length) return false;
    const files = [];
    for (const h of hs) {
      const docs = await Promise.all(Array.from({length: h.n}, (_, i) => S.db.doc(`${base(pid)}/chunks/${h.fid}.${i}`).get()));
      count("reads", h.n, base(pid) + "/chunks");
      files.push({name: h.name, sha: h.sha, n: h.n, chunks: docs.map(d => d.exists ? toB64(d.data().data.toUint8Array()) : "")});
    }
    const r = await S.engine("/api/_cloud/restore", {pid, files});
    if (r.status !== 200) throw new Error(r.json.error || "restore failed");
    return true;
  }

  // ---- the Access page and the status pills (answered here instead of by a server) ----------------------------------------
  async function accessJson() {
    const snap = await S.db.collection("stdcheck_access").get();
    count("reads", Math.max(1, snap.size), "stdcheck_access");
    const testers = snap.docs.map(d => d.data()).map(x => ({email: x.email, note: x.note || "", added_at: x.added_at || "", by: x.by || ""})).sort((a, b) => a.email.localeCompare(b.email));
    return {ok: true, owners: owners.slice().sort(), testers};
  }
  async function handle(method, url, init) {
    if (!enabled) return null;
    const path = url.split("?")[0];
    if (path === "/api/cloud") return json({enabled: true, pending: S.pending + Object.values(running).filter(Boolean).length, last_ok: S.lastOk || null, error: S.lastError || null});
    if (path === "/api/usage") return S.owner ? json(usageJson()) : json({error: "Only an owner can see the usage meter."}, 403);
    if (path === "/api/config") return json({auth: false});
    if (path === "/api/access") {
      if (!S.owner) return json({error: "Only an owner can change who has access."}, 403);
      try {
        const body = typeof init.body === "string" ? JSON.parse(init.body || "{}") : {};
        if (method === "POST") {
          const email = String(body.email || "").trim().toLowerCase();
          if (!EMAIL.test(email) || email.includes("/") || email.includes("..")) return json({error: "That does not look like an e-mail address."}, 400);
          await S.db.collection("stdcheck_access").doc(email).set({email, note: String(body.note || "").slice(0, 200), by: S.email, added_at: new Date().toISOString().slice(0, 16).replace("T", " ")});
          count("writes", 1, "stdcheck_access");
        } else if (method === "DELETE") {
          const email = String(body.email || new URLSearchParams(url.split("?")[1] || "").get("email") || "").trim().toLowerCase();
          if (!email || email.includes("/")) return json({error: "No e-mail address given."}, 400);
          await S.db.collection("stdcheck_access").doc(email).delete(); count("deletes", 1, "stdcheck_access");
        }
        return json(await accessJson());
      } catch (e) { hit(e); return json({error: "The list could not be saved (" + note(e) + ")."}, 500); }
    }
    return null;
  }

  // ---- signing in -------------------------------------------------------------------------------------------------------
  async function nativeGoogle() {
    const P = C.Plugins && C.Plugins.FirebaseAuthentication || (C.registerPlugin ? C.registerPlugin("FirebaseAuthentication") : null);
    if (!P) throw new Error("This installed app was built without Google sign-in. Install the newest APK once.");
    const r = await P.signInWithGoogle({skipNativeAuth: true});
    const tok = r && r.credential && r.credential.idToken;
    if (!tok) throw new Error("Google did not return a sign-in token.");
    return S.auth.signInWithCredential(firebase.auth.GoogleAuthProvider.credential(tok));
  }
  async function signOut() {
    try { if (NATIVE) { const P = C.Plugins && C.Plugins.FirebaseAuthentication; if (P) await P.signOut(); } } catch (e) {}
    try { await S.auth.signOut(); } catch (e) {}
    location.reload();
  }
  async function afterSignIn(user) {
    const email = String(user.email || "").toLowerCase();
    S.email = email; S.owner = owners.includes(email);
    showLogin("Checking access…");
    if (!user.emailVerified) { showLogin("This Google account's e-mail address is not verified."); return false; }
    if (!S.owner) {
      let ok = false;
      try { const d = await S.db.collection("stdcheck_access").doc(email).get(); count("reads", 1, "stdcheck_access"); ok = d.exists; }
      catch (e) { showLogin("Could not check the tester list: " + note(e)); return false; }
      if (!ok) { showLogin(email + " is not on the tester list. Ask the owner to add exactly this address, then sign in again."); const b = $("#gsignin"); b.style.display = ""; b.textContent = "Use another account"; b.onclick = signOut; return false; }
    }
    S.uid = user.uid;
    $("#login").style.display = "none";
    $("#signout").onclick = signOut;
    window.openApp({email, owner: S.owner});
    return true;
  }
  async function boot() {
    if (!enabled) return false;
    showLogin("Starting…");
    try {
      await loadScript(`https://www.gstatic.com/firebasejs/${SDK}/firebase-app-compat.js`);
      await loadScript(`https://www.gstatic.com/firebasejs/${SDK}/firebase-auth-compat.js`);
      await loadScript(`https://www.gstatic.com/firebasejs/${SDK}/firebase-firestore-compat.js`);
    } catch (e) { showLogin("Could not load the sign-in library. Check the internet connection and reopen the app."); return true; }
    if (!firebase.apps.length) firebase.initializeApp(CFG.firebase);
    S.auth = firebase.auth(); S.db = firebase.firestore();
    S.db.settings({experimentalForceLongPolling: true, merge: true});
    try { await S.auth.setPersistence(firebase.auth.Auth.Persistence.LOCAL); } catch (e) {}
    const b = $("#gsignin");
    b.style.display = ""; b.textContent = "Sign in with Google";
    b.onclick = async () => {
      $("#loginmsg").textContent = "";
      try {
        if (NATIVE) await nativeGoogle(); else await S.auth.signInWithPopup(new firebase.auth.GoogleAuthProvider());
      } catch (e) { if (e.code !== "auth/popup-closed-by-user" && e.code !== "auth/cancelled-popup-request") $("#loginmsg").textContent = String(e.message || e).slice(0, 300); }
    };
    let started = false;
    S.auth.onAuthStateChanged(u => {
      if (!u) { showLogin(""); return; }
      if (started) return; started = true;
      afterSignIn(u).finally(() => { started = false; });
    });
    return true;
  }

  window.StdCloud = Object.assign(S, {boot, handle, touch, listRemote, restore, signOut,
    headers: () => (S.uid ? {"X-Device-User": S.uid} : {}), setEngine: f => { S.engine = f; },
    hasRemote: pid => !!(remoteList && remoteList.some(p => p.id === pid))});
})();
