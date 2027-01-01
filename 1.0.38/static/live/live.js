/* Live updates for the installed app (Android/iOS), modelled on the Life app.

   The APK carries one copy of the screens and the Python engine. Newer copies are published to GitHub Pages by the build
   (.github/workflows/android-apk.yml): version.json says which build is newest, files.json lists its files with their checksums.
   This script, running inside the app:
     1. at every start, goes back to the newest version that proved itself earlier (bootIntoActive)
     2. now and then reads version.json, and if a newer build fits this app, downloads its files into the app's private folder  live/<version>/
     3. shows "Update ready - Restart now"; Restart points the web view at that folder (WebView.setServerBasePath) and marks it "on trial"
     4. a version that has run for a few seconds makes the choice permanent (persistServerBasePath). One that crashes before that is
        never saved, so the next start opens the version built into the APK again; after 3 failed starts it is forgotten.
   If the native part of the app changed (a new plugin, a new permission) the feed says so and the app asks for one fresh APK instead.
   Outside the installed app (a browser) this script does nothing. */
(function () {
  "use strict";
  var B = window.STDCHECK_BUILD, P = window.StdLivePlan, C = window.Capacitor;
  if (!B || !P || !C || !(C.isNativePlatform && C.isNativePlatform())) return;

  var DIR = "live", DATA = "DATA";
  var K = {ready: "live.ready", trial: "live.trial", active: "live.active", tries: "live.tries", note: "live.note"};
  var RUN = "1.0." + (B.build || 0);
  var store = {
    get: function (k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { localStorage.setItem(k, v); } catch (e) {} },
    del: function (k) { try { localStorage.removeItem(k); } catch (e) {} }
  };
  var plugins = {};
  // Plugin objects are looked up here and never returned from an async function (a promise would wait for them for ever).
  function plugin(name) {
    if (!plugins[name]) plugins[name] = (C.Plugins && C.Plugins[name]) || (C.registerPlugin ? C.registerPlugin(name) : null);
    return plugins[name];
  }
  function within(p, ms, what) {
    return new Promise(function (ok, bad) {
      var t = setTimeout(function () { bad(new Error(what + " did not answer within " + Math.round(ms / 1000) + " s")); }, ms);
      p.then(function (v) { clearTimeout(t); ok(v); }, function (e) { clearTimeout(t); bad(e); });
    });
  }
  var statusLine = "Not checked yet.";
  function setStatus(msg) { statusLine = new Date().toLocaleTimeString() + "  " + msg; paintInfo(); }
  function errText(e) { return String((e && (e.message || e.code)) || e || "unknown error").slice(0, 600); }
  function folderPath(version) { return plugin("Filesystem").getUri({path: DIR + "/" + version, directory: DATA}); }

  // ---- start-up --------------------------------------------------------------------------------------------------------
  function bootIntoActive() {
    try {
      var active = store.get(K.active), running = B.build || 0, tries = Number(store.get(K.tries) || 0) || 0;
      var plan = P.bootPlan(active, running, tries);
      if (plan === "stay") {
        if (active && running > 0 && RUN !== active) { store.del(K.active); store.del(K.tries); store.set(K.note, "Saved version " + active + " is older than this app (build " + running + "); forgotten."); }
        return;
      }
      if (plan === "give-up") {
        store.del(K.active); store.del(K.tries);
        store.set(K.note, "Version " + active + " did not start " + tries + " times in a row; staying on build " + running + ".");
        return;
      }
      plugin("Filesystem").stat({path: DIR + "/" + active + "/index.html", directory: DATA}).then(function () {
        return within(folderPath(active), 5000, "Finding the folder");
      }, function () {
        store.del(K.active); store.del(K.tries); store.set(K.note, "Saved version " + active + " has no files any more; staying on build " + running + ".");
        return null;
      }).then(function (r) {
        if (!r) return;
        store.set(K.tries, String(tries + 1)); store.set(K.trial, active);
        store.set(K.note, "Start: the phone opened build " + running + "; switching to " + active + " (try " + (tries + 1) + ").");
        return within(plugin("WebView").setServerBasePath({path: r.uri.replace(/^file:\/\//, "")}), 8000, "The switch");
      }).catch(function (e) { store.set(K.note, "Start-up switch failed: " + errText(e)); });
    } catch (e) { store.set(K.note, "Start-up switch failed: " + errText(e)); }
  }

  /** A freshly switched version that has run for a few seconds is made permanent; old unpacked versions are cleaned away. */
  function startLiveUpdates() {
    if (store.get(K.trial) === RUN) {
      var persist = function (attempt) {
        within(plugin("WebView").persistServerBasePath(), 8000, "Saving the version").then(function () {
          store.set(K.active, RUN); store.del(K.trial); store.del(K.tries);
          store.set(K.note, RUN + " proved itself and was saved.");
          setStatus("Version " + RUN + " is now permanent.");
        }).catch(function (e) {
          setStatus("Could not make " + RUN + " permanent (try " + attempt + "): " + errText(e));
          if (attempt < 3) setTimeout(function () { persist(attempt + 1); }, 5000);
        });
      };
      setTimeout(function () { persist(1); }, 4000);
    }
    setTimeout(function () {
      var keep = [store.get(K.active), store.get(K.ready), store.get(K.trial), RUN];
      plugin("Filesystem").readdir({path: DIR, directory: DATA}).then(function (list) {
        (list.files || []).forEach(function (f) {
          var n = f.name || f;
          if (keep.indexOf(n) < 0) plugin("Filesystem").rmdir({path: DIR + "/" + n, directory: DATA, recursive: true}).catch(function () {});
        });
      }).catch(function () {});
    }, 20000);
  }

  // ---- looking for and downloading a newer version ---------------------------------------------------------------------
  function b64(buf) {
    var bytes = new Uint8Array(buf), s = "";
    for (var i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(s);
  }
  function sha1(buf) {
    return crypto.subtle.digest("SHA-1", buf).then(function (d) { return Array.prototype.map.call(new Uint8Array(d), function (b) { return ("0" + b.toString(16)).slice(-2); }).join(""); });
  }
  function getFrom(bases, rel, check) {      // the first address that answers with what the manifest promises
    var errs = [], i = 0;
    function next() {
      if (i >= bases.length) return Promise.reject(new Error(errs.join("  ||  ")));
      var base = bases[i++], host = base.replace(/^https?:\/\//, "").split("/")[0];
      return fetch(base + rel, {cache: "no-store"}).then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.arrayBuffer();
      }).then(function (buf) { return check(buf).then(function () { return buf; }); })
        .catch(function (e) { errs.push(host + " -> " + errText(e)); return next(); });
    }
    return next();
  }
  function download(feed, bases) {
    var FS = plugin("Filesystem"), root = DIR + "/" + feed.version;
    var listCheck = function (buf) {       // a copy left over from an older build (a slow mirror) is refused
      var j = JSON.parse(new TextDecoder().decode(buf));
      if (j.version !== feed.version) return Promise.reject(new Error("file list is for " + j.version + ", not " + feed.version));
      return Promise.resolve();
    };
    return getFrom(bases, "files.json", listCheck).then(function (buf) {
      var files = JSON.parse(new TextDecoder().decode(buf)).files || [];
      files = files.filter(function (f) { return P.safePath(f.p); });
      files.sort(function (a, b) { return (a.p === "index.html") - (b.p === "index.html"); });     // index.html last: its presence means "complete"
      if (!files.some(function (f) { return f.p === "index.html"; })) throw new Error("the file list has no index.html");
      return FS.rmdir({path: root, directory: DATA, recursive: true}).catch(function () {}).then(function () {
        var i = 0;
        function one() {
          if (i >= files.length) return Promise.resolve();
          var f = files[i++];
          setStatus("Downloading " + feed.version + ": file " + i + " of " + files.length + "…");
          return getFrom(bases, f.p, function (b) {
            return sha1(b).then(function (h) { if (h !== f.h) throw new Error("checksum of " + f.p + " does not match"); });
          }).then(function (b) {
            return FS.writeFile({path: root + "/" + f.p, directory: DATA, data: b64(b), recursive: true});
          }).then(one);
        }
        return one();
      });
    }).then(function () { return FS.stat({path: root + "/index.html", directory: DATA}); });
  }

  var checking = null, state = {kind: "idle"};
  function checkForUpdate() {
    if (checking) return checking;
    var step = "reading the feed";
    if (!B.feed) { setStatus("This build has no update address."); return Promise.resolve({kind: "idle"}); }
    checking = (function () {
      setStatus("Checking…");
      return fetch(B.feed.replace(/\/+$/, "") + "/version.json?t=" + Date.now(), {cache: "no-store"}).then(function (res) {
        if (!res.ok) { setStatus("Feed answered " + res.status + "."); return {kind: "idle"}; }
        return res.json().then(function (feed) {
          var running = B.build || 0, plan = P.planUpdate(feed, running, B.native);
          if (plan === "none") { setStatus("Up to date (running build " + running + ", feed build " + feed.build + ")."); return {kind: "idle"}; }
          if (plan === "needs-install") { setStatus("Feed build " + feed.build + " needs a fresh APK (shell " + feed.native + " vs " + B.native + ")."); return {kind: "needs-install", notes: feed.notes || ""}; }
          step = "looking at what is already downloaded";
          var have = store.get(K.ready) === feed.version
            ? plugin("Filesystem").stat({path: DIR + "/" + feed.version + "/index.html", directory: DATA}).then(function () { return true; }, function () { return false; })
            : Promise.resolve(false);
          return have.then(function (h) {
            if (!h) {
              step = "downloading " + feed.version;
              return download(feed, P.baseUrls(feed, B.feed)).then(function () { store.set(K.ready, feed.version); });
            }
          }).then(function () {
            setStatus("Version " + feed.version + " is ready (running build " + running + "). Tap Restart now.");
            return {kind: "ready", version: feed.version, notes: feed.notes || ""};
          });
        });
      }).catch(function (e) { setStatus("Failed while " + step + ": " + errText(e)); return {kind: "idle"}; });
    })().then(function (s) { checking = null; state = s; paintBar(); paintInfo(); return s; });
    return checking;
  }

  /** Switches to the downloaded version right now (the screen reloads). Not permanent until the new version has run for a few seconds. */
  function applyUpdate(version) {
    setStatus("Finding the downloaded files…");
    return within(folderPath(version), 8000, "Finding the folder").then(function (r) {
      store.set(K.trial, version);
      setStatus("Switching to " + version + "…");
      return within(plugin("WebView").setServerBasePath({path: r.uri.replace(/^file:\/\//, "")}), 10000, "The switch");
    }).catch(function (e) { store.del(K.trial); setStatus("Failed: " + errText(e)); throw e; });
  }

  // ---- what the person sees ----------------------------------------------------------------------------------------------
  var bar = null, info = null;
  function el(tag, css, html) { var e = document.createElement(tag); if (css) e.style.cssText = css; if (html != null) e.innerHTML = html; return e; }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]; }); }
  function paintBar() {
    if (!document.body) return;
    if (!bar) { bar = el("div", "position:fixed;left:10px;right:10px;bottom:12px;z-index:100;background:#1f2937;color:#fff;border-radius:12px;padding:10px 14px;font:14px system-ui,sans-serif;display:none;box-shadow:0 4px 16px rgba(0,0,0,.3)"); document.body.appendChild(bar); }
    if (state.kind === "ready") {
      bar.innerHTML = '<div><b>Update ready</b> (' + esc(state.version) + ')' + (state.notes ? "<br><small>" + esc(state.notes) + "</small>" : "") + '</div><div style="margin-top:8px"><button id="liveGo" style="padding:7px 16px;font-size:14px;margin-right:8px">Restart now</button><button id="liveLater" style="padding:7px 14px;font-size:14px">Later</button></div>';
      bar.style.display = "";
      bar.querySelector("#liveGo").onclick = function () { this.disabled = true; this.textContent = "Restarting…"; applyUpdate(state.version).catch(function () { bar.querySelector("#liveGo").textContent = "Could not restart: see the version box"; }); };
      bar.querySelector("#liveLater").onclick = function () { bar.style.display = "none"; };
    } else if (state.kind === "needs-install") {
      bar.innerHTML = '<div><b>A new version needs a fresh install of the app.</b>' + (state.notes ? "<br><small>" + esc(state.notes) + "</small>" : "") + '</div><div style="margin-top:8px"><button id="liveLater" style="padding:7px 14px;font-size:14px">OK</button></div>';
      bar.style.display = "";
      bar.querySelector("#liveLater").onclick = function () { bar.style.display = "none"; };
    } else bar.style.display = "none";
  }
  function paintInfo() {
    if (!info) return;
    var from = store.get(K.active) === RUN ? "live update" : store.get(K.trial) === RUN ? "live update (on trial)" : "built into the app";
    info.querySelector("#liveTxt").innerHTML = "Build <b>" + (B.build || 0) + "</b> (" + from + ")<br>App shell: " + esc(B.native) + "<br>Last start: " + esc(store.get(K.note) || "-") + "<br>Last check: " + esc(statusLine);
  }
  function mountInfo() {
    var h = document.querySelector("header"), pill = el("a", "font-size:12px;padding:3px 10px;border-radius:12px;background:rgba(255,255,255,.2);color:#fff;text-decoration:none;cursor:pointer", "Build " + (B.build || 0));
    pill.title = "Version and updates";
    var sp = h && h.querySelector(".sp");
    if (sp) sp.after(pill); else if (h) h.appendChild(pill); else return;
    info = el("div", "position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:101;display:none;align-items:center;justify-content:center;padding:16px", '<div style="background:#fff;color:#1f2937;border-radius:12px;padding:16px;max-width:420px;width:100%;font:14px system-ui,sans-serif"><h3 style="margin:0 0 8px">Version and updates</h3><div id="liveTxt" style="word-break:break-word"></div><div style="margin-top:12px"><button id="liveCheck" style="padding:7px 16px;font-size:14px;margin-right:8px">Check for updates</button><button id="liveClose" style="padding:7px 14px;font-size:14px">Close</button></div></div>');
    document.body.appendChild(info);
    pill.onclick = function (ev) { ev.preventDefault(); paintInfo(); info.style.display = "flex"; };
    info.querySelector("#liveClose").onclick = function () { info.style.display = "none"; };
    info.querySelector("#liveCheck").onclick = function () { checkForUpdate(); };
  }

  bootIntoActive();
  document.addEventListener("DOMContentLoaded", function () {
    mountInfo(); paintBar();
    startLiveUpdates();
    setTimeout(checkForUpdate, 3000);
    var last = Date.now();
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible" && Date.now() - last > 30 * 60 * 1000) { last = Date.now(); checkForUpdate(); }
    });
  });
  window.StdLive = {check: checkForUpdate, apply: applyUpdate};
})();
