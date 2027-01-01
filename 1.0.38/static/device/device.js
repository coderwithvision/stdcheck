/* StdCheck "on this device" mode.
   Replaces the server: every fetch("/api/...") from the page is answered by the Python engine running in a worker on this
   device, projects are kept in the device's own storage, and PDF pages are drawn here with pdf.js for the engine. */
(() => {
  if (window.__stdcheckGoServer) return;      // the page is being sent to the server version (see /device in app.py)
  const PDFJS = "4.10.38";
  const nativeFetch = window.fetch.bind(window);
  const worker = new Worker("/static/device/worker.js");
  const pending = new Map();
  let seq = 0, busy = 0, busySince = 0;

  // ---- small status boxes -------------------------------------------------------------------------------------------
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;inset:0;background:rgba(246,247,249,.97);z-index:99;display:flex;align-items:center;justify-content:center;padding:20px;font:15px system-ui,sans-serif;color:#1f2937";
  box.innerHTML = '<div style="max-width:380px;text-align:center"><h2 style="margin:0 0 8px">StdCheck</h2><div id="devmsg">Starting the engine on this device…</div><p style="color:#6b7280;font-size:13px">The first start downloads about 40 MB and takes up to a minute. Later starts are faster.</p></div>';
  const toast = document.createElement("div");
  toast.style.cssText = "position:fixed;left:50%;bottom:14px;transform:translateX(-50%);background:#1f2937;color:#fff;padding:8px 14px;border-radius:20px;font:13px system-ui,sans-serif;z-index:98;display:none;max-width:90vw";
  document.addEventListener("DOMContentLoaded", () => {
    document.body.appendChild(box); document.body.appendChild(toast);
    const h = document.querySelector("header .sp");
    if (h && !window.__stdcheckBundled) { const p = document.createElement("a"); p.textContent = "Processing on this device · switch to server"; p.href = "/"; p.style.cssText = "font-size:12px;padding:3px 10px;border-radius:12px;background:rgba(255,255,255,.2);color:#fff;text-decoration:none"; p.onclick = ev => { ev.preventDefault(); try { localStorage.setItem("stdcheck_mode", "server"); } catch (e) {} location.href = "/"; }; h.before(p); }
  });
  const setMsg = t => { const e = document.getElementById("devmsg"); if (e) e.textContent = t; };
  let toastText = "";
  const showToast = t => { toastText = t; toast.textContent = t; toast.style.display = t ? "" : "none"; };
  setInterval(() => { if (busy && Date.now() - busySince > 1500) showToast((toastText.split(" · ")[0] || "Working on this device…") + " · " + Math.round((Date.now() - busySince) / 1000) + " s"); }, 500);

  // ---- talking to the worker --------------------------------------------------------------------------------------
  worker.onmessage = ev => {
    const m = ev.data;
    if (m.type === "progress") { setMsg(m.text); return; }
    if (m.type === "log") { console.log("[engine]", m.text); return; }
    const p = pending.get(m.id); if (!p) return;
    pending.delete(m.id);
    m.ok ? p.ok(m.result) : p.bad(new Error(m.error));
  };
  worker.onerror = e => setMsg("The engine could not start: " + (e.message || "error"));
  function call(msg, transfer) { return new Promise((ok, bad) => { const id = ++seq; pending.set(id, {ok, bad}); worker.postMessage({...msg, id}, transfer || []); }); }

  const ready = call({type: "init", engine: "/device/engine.zip", build: (window.STDCHECK_BUILD || {}).build || 0}).then(() => { box.remove(); }, e => {
    const last = String(e.message || e).trim().split("\n").filter(Boolean).pop() || "unknown problem";   // the end of a Python traceback is the cause
    setMsg("Could not start: " + last);
    const b = document.createElement("button"); b.textContent = "Try again"; b.style.cssText = "margin-top:12px;padding:8px 18px;font-size:15px";
    b.onclick = () => location.reload();
    const m = document.getElementById("devmsg"); if (m) m.after(b);
    throw e;
  });

  // ---- PDF pages drawn with pdf.js ------------------------------------------------------------------------------------
  async function sha1hex(bytes) { const d = await crypto.subtle.digest("SHA-1", bytes); return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join(""); }
  let pdfjsP = null;
  function pdfjs() {
    return pdfjsP || (pdfjsP = import(`https://cdn.jsdelivr.net/npm/pdfjs-dist@${PDFJS}/build/pdf.min.mjs`).then(m => {
      m.GlobalWorkerOptions.workerSrc = `https://cdn.jsdelivr.net/npm/pdfjs-dist@${PDFJS}/build/pdf.worker.min.mjs`; return m; }));
  }
  async function prerender(bytes, name) {
    const sha = await sha1hex(bytes), lib = await pdfjs();
    const pdf = await lib.getDocument({data: bytes.slice(), isEvalSupported: false}).promise;
    const canvas = document.createElement("canvas");
    for (let i = 1; i <= pdf.numPages; i++) {
      showToast("Reading " + name + ": drawing page " + i + " of " + pdf.numPages);
      const page = await pdf.getPage(i), vp = page.getViewport({scale: 150 / 72});
      canvas.width = Math.ceil(vp.width); canvas.height = Math.ceil(vp.height);
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
      await page.render({canvasContext: ctx, viewport: vp}).promise;
      const blob = await new Promise(r => canvas.toBlob(r, "image/png"));
      const png = new Uint8Array(await blob.arrayBuffer());
      await call({type: "write", path: `/tmp/pages/${sha}/${i - 1}.png`, bytes: png}, [png.buffer]);
      page.cleanup();
    }
    await pdf.destroy(); canvas.width = canvas.height = 1;
  }
  async function preparePdfs(fd) {
    for (const [, v] of fd.entries()) {
      if (v instanceof File && (v.type === "application/pdf" || /\.pdf$/i.test(v.name))) await prerender(new Uint8Array(await v.arrayBuffer()), v.name);
    }
  }


  // ---- OCR of scanned pages (Tesseract.js, in this page) ----------------------------------------------------------------
  // The engine asks for it by answering "NEEDS_OCR:{sha, pages}" (see stdcheck/ocr.py). The pages are drawn again at 300 dpi, read
  // with the same settings as the server's Tesseract (English, sparse text), kept on this device, handed to the engine as TSV files,
  // and the request is sent again.
  const TESS = "https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js";
  const TSV_HEAD = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n";
  let tessP = null;
  function tesseractWorker() {
    return tessP || (tessP = new Promise((ok, bad) => {
      const s = document.createElement("script"); s.src = TESS; s.onload = ok; s.onerror = () => bad(new Error("The OCR library could not be downloaded. Check the internet connection."));
      document.head.appendChild(s);
    }).then(async () => {
      const w = await Tesseract.createWorker("eng", 1, {});
      await w.setParameters({tessedit_pageseg_mode: "11", user_defined_dpi: "300"});
      return w;
    }).catch(e => { tessP = null; throw e; }));
  }
  function ocrDb() {
    return new Promise(ok => {
      try {
        const r = indexedDB.open("stdcheck_ocr", 1);
        r.onupgradeneeded = () => r.result.createObjectStore("tsv");
        r.onsuccess = () => ok(r.result); r.onerror = () => ok(null);
      } catch (e) { ok(null); }
    });
  }
  const dbGet = (db, k) => new Promise(ok => { if (!db) return ok(null); const q = db.transaction("tsv").objectStore("tsv").get(k); q.onsuccess = () => ok(q.result || null); q.onerror = () => ok(null); });
  const dbPut = (db, k, v) => new Promise(ok => { if (!db) return ok(); const q = db.transaction("tsv", "readwrite").objectStore("tsv").put(v, k); q.onsuccess = q.onerror = () => ok(); });

  function wantedOcr(res) {
    if (!res.body || res.body.length > 300000) return [];
    const txt = new TextDecoder().decode(res.body);
    if (!txt.includes("NEEDS_OCR:")) return [];
    const out = [];
    for (const m of txt.matchAll(/NEEDS_OCR:(\{[^}]*\})/g)) { try { out.push(JSON.parse(m[1])); } catch (e) {} }
    return out;
  }
  async function runOcr(fd, wanted) {
    const db = await ocrDb(), lib = await pdfjs();
    for (const [, v] of fd.entries()) {
      if (!(v instanceof File) || !(v.type === "application/pdf" || /\.pdf$/i.test(v.name))) continue;
      const bytes = new Uint8Array(await v.arrayBuffer()), sha = await sha1hex(bytes);
      const w = wanted.filter(x => x.sha === sha);
      if (!w.length) continue;
      const pages = [...new Set(w.flatMap(x => x.pages))];
      let pdf = null, canvas = null, k = 0;
      for (const idx of pages) {
        k++;
        let tsv = await dbGet(db, sha + ":" + idx);
        if (tsv == null) {
          showToast("Reading " + v.name + " with OCR: page " + (idx + 1) + " (" + k + " of " + pages.length + ") · the first start downloads the OCR files");
          const worker = await tesseractWorker();
          if (!pdf) { pdf = await lib.getDocument({data: bytes.slice(), isEvalSupported: false}).promise; canvas = document.createElement("canvas"); }
          const page = await pdf.getPage(idx + 1), vp = page.getViewport({scale: 300 / 72});
          canvas.width = Math.ceil(vp.width); canvas.height = Math.ceil(vp.height);
          const ctx = canvas.getContext("2d"); ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
          await page.render({canvasContext: ctx, viewport: vp}).promise;
          const r = await worker.recognize(canvas, {}, {tsv: true});
          tsv = r.data.tsv || "";
          if (!/^level\t/.test(tsv)) tsv = TSV_HEAD + tsv;
          await dbPut(db, sha + ":" + idx, tsv);
          page.cleanup();
        }
        const bytesOut = new TextEncoder().encode(tsv);
        await call({type: "write", path: `/tmp/ocr/${sha}/${idx}.tsv`, bytes: bytesOut}, [bytesOut.buffer]);
      }
      if (pdf) await pdf.destroy();
      if (canvas) canvas.width = canvas.height = 1;
    }
  }

  // ---- fetch("/api/...") is answered here ---------------------------------------------------------------------------
  let timing = "", started = 0;
  const PROJECT_URL = /^\/api\/p\/([a-f0-9]{8})(\/|$|\?)/;
  async function deviceFetch(url, init) {
    const Cl = window.StdCloud;
    if (Cl && Cl.enabled) {                                       // the Access page, the database meter and the cloud pill are answered by cloud.js
      const early = await Cl.handle((init.method || "GET").toUpperCase(), url, init);
      if (early) return early;
    }
    await ready;
    if (!busy) started = Date.now();
    const method = (init.method || "GET").toUpperCase();
    const headers = {};
    new Headers(init.headers || {}).forEach((v, k) => { headers[k] = v; });
    if (Cl && Cl.uid) Object.assign(headers, Cl.headers());       // which signed-in person is using this phone (their own project folder)
    let body = null, ctype = headers["content-type"] || null;
    busy++; busySince = busy === 1 ? Date.now() : busySince;
    try {
      const fd = init.body instanceof FormData ? init.body : null;
      if (fd) {
        const t0 = Date.now();
        await preparePdfs(fd);
        timing = "drawing the page pictures took " + Math.round((Date.now() - t0) / 1000) + " s";
        showToast("Processing on this device…");
      } else if (typeof init.body === "string") { body = new TextEncoder().encode(init.body); }
      let res;
      for (let attempt = 0; ; attempt++) {
        if (fd) {                                                     // rebuilt for every try: the bytes are handed over to the engine
          const rq = new Request("http://device.local/", {method: "POST", body: fd});
          ctype = rq.headers.get("content-type"); body = new Uint8Array(await rq.arrayBuffer());
        }
        res = await call({type: "request", method, path: url, ctype, body, headers}, body ? [body.buffer] : []);
        const wanted = fd && attempt < 3 ? wantedOcr(res) : [];
        if (!wanted.length) break;
        await runOcr(fd, wanted);
        showToast("Processing on this device…");
      }
      // a project that exists only in the cloud copy (opened on a new phone): fetch it, then ask again
      const pm = PROJECT_URL.exec(url);
      if (Cl && Cl.enabled && Cl.uid && res.status === 404 && pm && Cl.hasRemote(pm[1])) {
        showToast("Fetching the project from your cloud copy…");
        try { if (await Cl.restore(pm[1])) { res = await call({type: "request", method, path: url, ctype, body, headers}, []); } } catch (e) { console.warn("restore failed", e); }
      }
      // the list of projects also shows the ones that exist only in the cloud copy
      if (Cl && Cl.enabled && Cl.uid && method === "GET" && url.split("?")[0] === "/api/projects" && res.status === 200) {
        try {
          const mine = JSON.parse(new TextDecoder().decode(res.body)), have = new Set(mine.map(p => p.id));
          for (const p of await Cl.listRemote()) if (!have.has(p.id)) mine.push(Object.assign({cloud: true}, p));
          mine.sort((a, b) => (a.created || "").localeCompare(b.created || "") || a.id.localeCompare(b.id));
          res = {status: 200, headers: res.headers, body: new TextEncoder().encode(JSON.stringify(mine))};
        } catch (e) { console.warn("project list merge failed", e); }
      }
      // a changed project is copied to the cloud a moment later
      if (Cl && Cl.enabled && Cl.uid && method !== "GET" && res.status < 400) {
        const id = pm ? pm[1] : (url.split("?")[0] === "/api/projects" && method === "POST" ? ((() => { try { return JSON.parse(new TextDecoder().decode(res.body)).id; } catch (e) { return null; } })()) : null);
        if (id) Cl.touch(id);
      }
      const h = new Headers(); for (const [k, v] of res.headers) h.append(k, v);
      return new Response(res.status === 204 || res.status === 304 ? null : res.body, {status: res.status, headers: h});
    } finally {
      busy--;
      if (!busy) {
        showToast("");
        if (timing) { const t = timing + "; whole step " + Math.round((Date.now() - started) / 1000) + " s"; timing = ""; console.log("[timing]", t); showToast(t); setTimeout(() => showToast(""), 12000); }
      }
    }
  }
  if (window.StdCloud) window.StdCloud.setEngine(async (path, obj) => {
    const r = await deviceFetch(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(obj)});
    return {status: r.status, json: await r.json().catch(() => ({}))};
  });
  window.fetch = (input, init = {}) => {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    if (url.startsWith("/api/")) return deviceFetch(url, init);
    return nativeFetch(input, init);
  };

  // ---- pictures and downloads that the page links to directly -------------------------------------------------------
  const blobs = new Map();
  async function blobUrl(url) {
    if (blobs.has(url)) return blobs.get(url);
    const r = await deviceFetch(url, {}); if (!r.ok) throw new Error("HTTP " + r.status);
    const u = URL.createObjectURL(await r.blob()); blobs.set(url, u); return u;
  }
  function fixImages(root) {
    (root.querySelectorAll ? root.querySelectorAll('img[src^="/api/"]') : []).forEach(img => {
      const src = img.getAttribute("src");
      blobUrl(src).then(u => { if (img.getAttribute("src") === src) img.setAttribute("src", u); }).catch(() => {});
    });
  }
  new MutationObserver(list => { for (const m of list) for (const n of m.addedNodes) if (n.nodeType === 1) { if (n.matches && n.matches('img[src^="/api/"]')) fixImages({querySelectorAll: () => [n]}); else fixImages(n); } })
    .observe(document.documentElement, {childList: true, subtree: true});
  // In the Android/iOS app the web view cannot download a blob: write it to the app's cache and open the share sheet instead.
  async function saveFile(blob, name) {
    const C = window.Capacitor;
    if (C && C.isNativePlatform && C.isNativePlatform()) {
      const b64 = await new Promise((ok, bad) => { const fr = new FileReader(); fr.onload = () => ok(String(fr.result).split(",")[1]); fr.onerror = bad; fr.readAsDataURL(blob); });
      const pl = n => (C.Plugins && C.Plugins[n]) || (C.registerPlugin ? C.registerPlugin(n) : null);
      const FS = pl("Filesystem"), SH = pl("Share");
      const w = await FS.writeFile({path: name, data: b64, directory: "CACHE"});
      await SH.share({title: name, url: w.uri, dialogTitle: "Save or send " + name});
      return;
    }
    const u = URL.createObjectURL(blob);
    const d = document.createElement("a"); d.href = u; d.download = name; document.body.appendChild(d); d.click(); d.remove();
    setTimeout(() => URL.revokeObjectURL(u), 60000);
  }
  document.addEventListener("click", async ev => {
    const a = ev.target.closest && ev.target.closest('a[href^="/api/"]');
    if (!a) return;
    ev.preventDefault();
    try {
      showToast("Preparing " + a.textContent.trim() + "…"); busy++; busySince = Date.now();
      const r = await deviceFetch(a.getAttribute("href"), {});
      if (!r.ok) { alert("The file could not be made: " + (await r.text())); return; }
      const cd = r.headers.get("content-disposition") || "", m = /filename\*?=(?:UTF-8'')?"?([^";]+)/i.exec(cd);
      const name = m ? decodeURIComponent(m[1]) : a.getAttribute("href").split("/").pop().split("?")[0];
      await saveFile(await r.blob(), name);
    } finally { busy--; showToast(""); }
  }, true);
  window.addEventListener("pagehide", () => call({type: "flush"}));
})();
