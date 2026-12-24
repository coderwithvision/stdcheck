// Tests of the live-update decisions (static/live/plan.js). Run: node tests/live_plan.test.js
const assert = require("assert");
const P = require("../static/live/plan.js");

assert.strictEqual(P.buildOf("1.0.12"), 12);
assert.strictEqual(P.buildOf(""), 0);
assert.strictEqual(P.buildOf(null), 0);
assert.strictEqual(P.buildOf("abc"), 0);

const feed = {build: 12, version: "1.0.12", base: "1.0.12/", native: "aa"};
assert.strictEqual(P.planUpdate(feed, 11, "aa"), "download");
assert.strictEqual(P.planUpdate(feed, 12, "aa"), "none");
assert.strictEqual(P.planUpdate(feed, 13, "aa"), "none");
assert.strictEqual(P.planUpdate(feed, 11, "bb"), "needs-install");
assert.strictEqual(P.planUpdate(null, 1, "aa"), "none");
assert.strictEqual(P.planUpdate({build: "x", version: "1", base: "b/", native: "aa"}, 1, "aa"), "none");
assert.strictEqual(P.planUpdate({build: 5, native: "aa"}, 1, "aa"), "none");                // no version / base: not a usable feed

assert.deepStrictEqual(P.baseUrls({base: "1.0.12/"}, "https://o.github.io/stdcheck/update/"), ["https://o.github.io/stdcheck/update/1.0.12/"]);
assert.deepStrictEqual(
  P.baseUrls({base: "1.0.12/", mirrors: ["https://cdn.jsdelivr.net/gh/o/r@abc/1.0.12/", "http://insecure.example/x/", 5, "https://cdn.jsdelivr.net/gh/o/r@abc/1.0.12"]}, "https://o.github.io/stdcheck/update"),
  ["https://o.github.io/stdcheck/update/1.0.12/", "https://cdn.jsdelivr.net/gh/o/r@abc/1.0.12/"]);

assert.ok(P.safePath("index.html"));
assert.ok(P.safePath("static/device/worker.js"));
for (const bad of ["", "/etc/passwd", "../x", "a/../b", "a//b", ".hidden", "a/.git/x", "a\\b", null, 5]) assert.ok(!P.safePath(bad), String(bad));

assert.strictEqual(P.bootPlan(null, 10, 0), "stay");
assert.strictEqual(P.bootPlan("1.0.10", 10, 0), "stay");       // the app already runs it
assert.strictEqual(P.bootPlan("1.0.9", 10, 0), "stay");        // older than the app: forgotten by the caller
assert.strictEqual(P.bootPlan("1.0.12", 10, 0), "switch");
assert.strictEqual(P.bootPlan("1.0.12", 10, 2), "switch");
assert.strictEqual(P.bootPlan("1.0.12", 10, 3), "give-up");
console.log("live_plan: ok");
