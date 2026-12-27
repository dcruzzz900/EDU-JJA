// Run: node tests/js/offline_core_v151_test.js
// V151 engine hardening: in-flight edits, change-id reuse, cross-context lease, jitter/Retry-After, captive portal, dedupe, storage, per-person versions.
const assert = require("assert");
const { createCore, memoryStore, makeCrypto } = require("../../static/js/offline/offline-core.js");
let pass = 0;
const t = async (name, fn) => { try { await fn(); pass++; } catch (e) { console.log("FAIL:", name, "\n ", e.stack.split("\n").slice(0, 3).join("\n  ")); process.exitCode = 1; } };

const SUB = globalThis.crypto.subtle, FAST = { iterations: 1000 };
const res = (status, body, hdr = {}) => ({ ok: status >= 200 && status < 300, status, redirected: false, url: "",
  headers: { get: (k) => hdr[k] || hdr[k.toLowerCase()] || null }, clone() { return this; }, json: async () => body, text: async () => JSON.stringify(body) });

/* a scripted school server: applies each change id once, remembers the answer (like sync_changes), can be slowed, dropped or made to lose its reply */
function server() {
  const s = { online: true, authed: true, applied: {}, sent: [], gate: null, loseReplyFor: null, status: null, retryAfter: null, ver: 0, ping: null };
  s.fetch = async (url, init = {}) => {
    if (s.hook && url.startsWith("/api/scores")) s.hook();
    if (!s.online) throw new TypeError("network down");
    if (url === "/api/health") return s.ping ? s.ping() : res(200, { ok: true });
    if (url === "/api/sync/session") return res(200, { authenticated: s.authed, fingerprint: s.fp || "fp-a", username: "aokafor", csrf: "tok", offline_window_days: 7 });
    if (url === "/api/sync/report") return res(200, { ok: true });
    const id = init.headers["X-Change-Id"];
    s.sent.push({ id, body: init.body, base: init.headers["X-Base-Version"] });
    if (s.gate) await s.gate;
    if (s.status) return res(s.status, { ok: false }, s.retryAfter ? { "Retry-After": s.retryAfter } : {});
    if (s.applied[id]) return res(200, s.applied[id], { "X-Sync-Ack": id, "X-Sync-Duplicate": "1" });
    const out = { ok: true, updated_at: "v" + (++s.ver), body: init.body }; s.applied[id] = out;
    if (s.loseReplyFor === id) { s.loseReplyFor = null; throw new TypeError("reply lost"); }
    return res(200, out, { "X-Sync-Ack": id });
  };
  return s;
}
const mk = (sv, store, o = {}) => {
  let clock = o.clock || 1e12, n = 0;
  const crypto = makeCrypto(SUB, store, FAST);
  const core = createCore({ store, crypto, fetch: sv.fetch, now: () => clock, random: o.random, uuid: () => "id-" + (o.tag || "x") + (++n).toString().padStart(6, "0"),
    storageInfo: o.storageInfo, FormData: class { constructor() { this.p = []; } append(k, v) { this.p.push([k, v]); } }, Blob: class { constructor(p, op) { this.parts = p; this.type = op.type; } } });
  core.tick = (ms) => { clock += ms; };
  core.clock = () => clock;
  return { core, crypto };
};
async function device(sv, o = {}) {
  const store = o.store || memoryStore(), { core, crypto } = mk(sv, store, o);
  await core.init();
  if (!o.noEnroll) await crypto.enroll("fp-a", ["aokafor|"], "pw");
  await core.setUser("fp-a");
  return { core, store, crypto };
}
const score = (n, ca1, extra = {}) => Object.assign({ method: "POST", url: "/api/scores/1/1/row", kind: "json", body: { student_id: n, ca1: String(ca1) }, entityKey: "score:" + n, baseVersion: "v0" }, extra);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  /* drive automatic runs the way the page does, without pressing anything */
  async function runs(core, max, seen) {
    for (let i = 0; i < max; i++) { await core.syncNow(); const s = core.state(); if (seen) seen.push([s.status, s.pending]); if (!s.pending) return i + 1; core.tick(700000); }
    return max;
  }

  await t("batches: never 'failed' between batches, the count is the whole queue, completion only at zero", async () => {
    const sv = server(), { core, store } = await device(sv);
    for (let i = 1; i <= 95; i++) await core.enqueue(score(i, i));
    const statuses = [], counts = [], seen = [];
    core.on("status", (s) => { statuses.push(s.status); counts.push(s.pending); assert.ok(!(s.status === "completed" && s.pending), "completed with work left"); });
    const n = await runs(core, 50, seen);
    assert.ok(n > 1, "needed several batches"); assert.ok(!statuses.includes("failed"), "never failed: " + statuses.join());
    assert.ok(seen.slice(0, -1).every((x) => x[0] === "syncing" && x[1] > 0), JSON.stringify(seen));
    assert.ok(seen[0][1] >= 55, "count covers more than the current batch: " + seen[0][1]);
    assert.ok(counts.every((c, i) => i === 0 || c <= counts[i - 1]), "the count only goes down");
    assert.deepStrictEqual([core.state().status, core.state().pending, (await store.all()).length, Object.keys(sv.applied).length], ["completed", 0, 0, 95]);
  });

  await t("a long outage never turns waiting work into a failure, and it resumes by itself", async () => {
    const sv = server(), { core, store } = await device(sv);
    for (let i = 1; i <= 3; i++) await core.enqueue(score(i, i));
    for (let k = 0; k < 20; k++) { sv.online = true; sv.hook = () => { sv.online = false; }; await core.syncNow(); core.tick(700000); }
    assert.ok((await store.all()).every((e) => e.state === "pending"), "still pending after 20 drops");
    assert.strictEqual(core.state().pending, 3); assert.strictEqual(core.state().status, "offline");
    sv.hook = null; sv.online = true; await runs(core, 20);
    assert.strictEqual(core.state().status, "completed"); assert.strictEqual(Object.keys(sv.applied).length, 3);
  });

  await t("a busy server is retried as 'in progress'; a real rejection is reported once nothing else is waiting", async () => {
    const sv = server(), { core } = await device(sv);
    for (let i = 1; i <= 2; i++) await core.enqueue(score(i, i));
    sv.status = 503; await core.syncNow({ manual: true }); assert.strictEqual(core.state().status, "syncing"); assert.strictEqual(core.state().pending, 2);
    sv.status = 422; core.tick(700000); await runs(core, 10);
    assert.deepStrictEqual([core.state().status, core.state().pending, core.state().failed], ["failed", 0, 2]);
  });

  await t("a replaced entry left behind by a closed tab is not counted as waiting for ever", async () => {
    const sv = server(), { core, store } = await device(sv);
    await core.enqueue(score(1, 1));
    const old = (await store.all())[0]; old.superseded = true; await store.put(old);
    await core.enqueue(score(2, 2)); assert.strictEqual(core.state().pending, 1);
    await runs(core, 5); assert.strictEqual(core.state().status, "completed");
  });

  console.log(process.exitCode ? "SYNC STATUS FAILED" : "SYNC STATUS PASSED " + pass);
})();
