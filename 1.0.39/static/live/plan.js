/* The decisions of live updates, without any phone or network (so they can be tested on their own: tests/live_plan.test.js).
   The same file is loaded by the page (window.StdLivePlan) and by node (module.exports). */
(function (root) {
  "use strict";
  /** The last number of "1.0.12" (the build). Anything that is not a version gives 0. */
  function buildOf(version) {
    var m = /(\d+)\s*$/.exec(String(version || ""));
    return m ? parseInt(m[1], 10) : 0;
  }
  /** What to do with the feed: "none" (up to date), "needs-install" (the app's native part changed) or "download". */
  function planUpdate(feed, runningBuild, runningNative) {
    if (!feed || typeof feed.build !== "number" || !isFinite(feed.build) || !feed.version || !feed.base) return "none";
    if (feed.build <= runningBuild) return "none";
    if (feed.native !== runningNative) return "needs-install";
    return "download";
  }
  /** Where to fetch the files from, in order: the main address first, then the mirrors (https only), each ending in "/". */
  function baseUrls(feed, feedUrl) {
    var main = /^https?:\/\//i.test(feed.base) ? feed.base : feedUrl.replace(/\/+$/, "") + "/" + feed.base;
    var extra = (Array.isArray(feed.mirrors) ? feed.mirrors : []).filter(function (u) { return typeof u === "string" && /^https:\/\//i.test(u); });
    var out = [];
    [main].concat(extra).forEach(function (u) { u = u.replace(/\/+$/, "") + "/"; if (out.indexOf(u) < 0) out.push(u); });
    return out;
  }
  /** A file name from the manifest is only accepted if it stays inside the version's folder. */
  function safePath(p) {
    if (typeof p !== "string" || !p || p.charAt(0) === "/" || p.indexOf("\\") >= 0) return false;
    return p.split("/").every(function (part) { return part && part !== ".." && part.charAt(0) !== "."; });
  }
  /**
   * At every start the app's own (older) web code runs first. If a newer version was made permanent earlier ("active") and the phone
   * did not open it by itself, this says what to do: stay, switch to it, or give up (it did not start `maxTries` times in a row).
   */
  function bootPlan(active, runningBuild, tries, maxTries) {
    maxTries = maxTries || 3;
    if (!active || buildOf(active) <= runningBuild) return "stay";
    return tries >= maxTries ? "give-up" : "switch";
  }
  var api = { buildOf: buildOf, planUpdate: planUpdate, baseUrls: baseUrls, safePath: safePath, bootPlan: bootPlan };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.StdLivePlan = api;
})(typeof window !== "undefined" ? window : this);
