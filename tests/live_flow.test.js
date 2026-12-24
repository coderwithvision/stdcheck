// Walks the whole live-update flow of static/live/live.js against a fake phone (in-memory Filesystem, WebView, localStorage) and the
// real files of a built bundle.  Run: python mobile/build_www.py --out /tmp/www7 --build 7 --feed https://f.test/update  &&  node tests/live_flow.test.js /tmp/www7
const assert = require("assert"), fs = require("fs"), path = require("path"), vm = require("vm"), crypto = require("crypto");
const WWW = process.argv[2];
if (!WWW) { console.log("live_flow: skipped (no bundle directory given)"); process.exit(0); }
const SRC = f => fs.readFileSync(path.join(__dirname, "..", "static", "live", f), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(WWW, "files.json"), "utf8"));

function phone({build, native, feedBuild = 9, feedNative = native, broken = {}, local = {}, files = {}}) {
  const calls = [], store = Object.assign({}, local), disk = Object.assign({}, files);
  const el = () => { const e = {style: {}, children: [], innerHTML: "", appendChild() {}, after() {}, querySelector: () => el(), set onclick(f) {}, get onclick() { return null; }}; return e; };
  const listeners = {};
  const win = {
    STDCHECK_BUILD: {build, native, feed: "https://f.test/update"},
    Capacitor: {
      isNativePlatform: () => true,
      Plugins: {
        Filesystem: {
          getUri: async ({path: p}) => ({uri: "file:///data/" + p}),
          stat: async ({path: p}) => { if (!(p in disk)) throw new Error("not found " + p); return {}; },
          writeFile: async ({path: p, data}) => { disk[p] = Buffer.from(data, "base64"); },
          rmdir: async ({path: p}) => { for (const k of Object.keys(disk)) if (k.startsWith(p + "/")) delete disk[k]; },
          readdir: async () => ({files: [...new Set(Object.keys(disk).map(k => k.split("/")[1]))].map(name => ({name}))}),
        },
        WebView: {
          setServerBasePath: async o => { calls.push(["set", o.path]); },
          persistServerBasePath: async () => { calls.push(["persist"]); },
        },
      },
    },
  };
  const ctx = {
    window: win, document: {createElement: el, body: el(), querySelector: () => null, addEventListener: (n, f) => { (listeners[n] = listeners[n] || []).push(f); }, visibilityState: "visible"},
    localStorage: {getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; }},
    crypto: crypto.webcrypto, TextDecoder, Uint8Array, btoa: s => Buffer.from(s, "binary").toString("base64"), String, Date, Promise, JSON, Array, Math, Number, Error, isFinite,
    setTimeout, clearTimeout, console,
    fetch: async url => {
      const u = new URL(url);
      if (u.pathname.endsWith("/version.json")) return {ok: true, status: 200, json: async () => ({build: feedBuild, version: "1.0." + feedBuild, base: "1.0." + feedBuild + "/", native: feedNative, notes: "n", mirrors: ["https://cdn.test/1.0." + feedBuild + "/"]})};
      const rel = u.pathname.split("/1.0." + feedBuild + "/")[1];
      if (broken[u.host] || !rel) return {ok: false, status: 503};
      const file = path.join(WWW, rel);
      if (!fs.existsSync(file)) return {ok: false, status: 404};
      let buf = fs.readFileSync(file);
      if (rel === "files.json") { const j = JSON.parse(buf); j.version = "1.0." + feedBuild; buf = Buffer.from(JSON.stringify(j)); }
      if (broken.corrupt && u.host === "f.test" && rel === "static/device/device.js") buf = Buffer.from("tampered");
      return {ok: true, status: 200, arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.length)};
    },
  };
  ctx.window.window = win; Object.assign(win, {document: ctx.document});
  vm.createContext(ctx);
  for (const f of ["plan.js", "live.js"]) vm.runInContext(SRC(f), ctx);
  return {win, calls, store, disk, fire: () => (listeners.DOMContentLoaded || []).forEach(f => f())};
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  // 1. an app on build 5 finds build 9, downloads it (checksums checked), and "Restart now" switches to it
  let p = phone({build: 5, native: "nat"});
  const s = await p.win.StdLive.check();
  assert.strictEqual(s.kind, "ready"); assert.strictEqual(s.version, "1.0.9");
  assert.strictEqual(p.store["live.ready"], "1.0.9");
  for (const f of manifest.files) assert.ok(("live/1.0.9/" + f.p) in p.disk, f.p);
  assert.ok(p.disk["live/1.0.9/index.html"].length > 1000);
  await p.win.StdLive.apply("1.0.9");
  assert.deepStrictEqual(p.calls, [["set", "/data/live/1.0.9"]]); assert.strictEqual(p.store["live.trial"], "1.0.9");

  // 2. the new version starts: after a few seconds it makes itself permanent
  const p2 = phone({build: 9, native: "nat", local: p.store, files: p.disk});
  p2.fire(); await sleep(4300);
  assert.deepStrictEqual(p2.calls, [["persist"]]); assert.strictEqual(p2.store["live.active"], "1.0.9"); assert.ok(!("live.trial" in p2.store));

  // 3. the next cold start opens the built-in build 5 again and switches back to the active version by itself
  const p3 = phone({build: 5, native: "nat", local: p2.store, files: p2.disk}); await sleep(50);
  assert.deepStrictEqual(p3.calls, [["set", "/data/live/1.0.9"]]); assert.strictEqual(p3.store["live.tries"], "1");

  // 4. three starts in a row that never proved themselves: give up and stay on the built-in version
  let st = {"live.active": "1.0.9", "live.tries": "3"};
  const p4 = phone({build: 5, native: "nat", local: st, files: p2.disk}); await sleep(50);
  assert.deepStrictEqual(p4.calls, []); assert.ok(!("live.active" in p4.store));

  // 5. a feed for a different native shell asks for a new APK and downloads nothing
  const p5 = phone({build: 5, native: "nat", feedNative: "other"});
  assert.strictEqual((await p5.win.StdLive.check()).kind, "needs-install"); assert.deepStrictEqual(Object.keys(p5.disk), []);

  // 6. GitHub Pages is down: the mirror is used;  a corrupted file on Pages is refused and the mirror's copy used
  const p6 = phone({build: 5, native: "nat", broken: {"f.test": true}});
  assert.strictEqual((await p6.win.StdLive.check()).kind, "ready"); assert.ok("live/1.0.9/index.html" in p6.disk);
  const p7 = phone({build: 5, native: "nat", broken: {corrupt: true}});
  assert.strictEqual((await p7.win.StdLive.check()).kind, "ready");
  assert.ok(Buffer.compare(p7.disk["live/1.0.9/static/device/device.js"], fs.readFileSync(path.join(WWW, "static/device/device.js"))) === 0);

  // 8. already up to date: nothing happens
  const p8 = phone({build: 9, native: "nat"});
  assert.strictEqual((await p8.win.StdLive.check()).kind, "idle"); assert.deepStrictEqual(Object.keys(p8.disk), []);
  console.log("live_flow: ok");
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
