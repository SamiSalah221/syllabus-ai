const test = require("node:test");
const assert = require("node:assert/strict");

const readall = require("../lib/readall.js");
const net = require("../lib/net.js");

const list = [1, 2, 3].map((n) => ({ key: `k${n}`, name: `C${n}` }));
const nowait = async () => {};

test("an ingest answer becomes an outcome", () => {
  const ok = (data) => ({ success: true, data });
  const now = new Date("2026-03-01T10:00:00Z");
  assert.equal(readall.ingestOutcome(ok({ extraction: "extracted" })).outcome, "read");
  assert.deepEqual(readall.ingestOutcome(ok({ extraction: "deferred_busy", retry_after: 7 })), {
    outcome: "read_facts_pending",
    retryAfter: 7,
  });
  assert.equal(
    readall.ingestOutcome(ok({ extraction: "deferred_global_budget" }), { now }).resetsAt,
    "2026-03-02T00:00:00.000Z"
  );
  assert.equal(readall.ingestOutcome({ success: false, code: "install_quota", retryAt: "r" }).resetsAt, "r");
  assert.equal(readall.ingestOutcome({ success: false, code: "busy", retryAfter: 3 }).retryAfter, 3);
  assert.equal(readall.ingestOutcome(ok({}), { fileProblem: "x", filesRead: 0 }).outcome, "partial");
  assert.equal(readall.ingestOutcome(ok({}), { needsOrigin: "https://f" }).outcome, "needs_permission");
});

test("a quota refusal stops the run and says when it resets", async () => {
  const run = await readall.readEvery({
    courses: list,
    readOne: async (c) => (c.key === "k1" ? { outcome: "read" } : { outcome: "quota", resetsAt: "midnight" }),
  });
  assert.deepEqual(run.results.map((r) => r.outcome), ["read", "quota", "not_started"]);
  assert.equal(run.stoppedBy, "quota");
  assert.equal(run.resetsAt, "midnight");
});

test("cancelling leaves the rest alone, and one failure does not stop the run", async () => {
  const abort = new AbortController();
  const run = await readall.readEvery({
    courses: list,
    signal: abort.signal,
    readOne: async (c) => {
      if (c.key === "k1") throw new Error("boom");
      abort.abort();
      return { outcome: "read" };
    },
  });
  assert.deepEqual(run.results.map((r) => r.outcome), ["failed", "read", "not_started"]);
  assert.equal(run.stoppedBy, "cancelled");
});

test("busy and rate limited classes are waited for", async () => {
  const waits = [];
  const answers = [{ outcome: "busy", retryAfter: 4 }, { outcome: "rate_limited" }, { outcome: "read" }];
  const run = await readall.readEvery({
    courses: list.slice(0, 1),
    readOne: async () => answers.shift(),
    wait: async (ms) => waits.push(ms),
  });
  assert.equal(run.results[0].outcome, "read");
  assert.deepEqual(waits, [4000, 60000]);
});

test("facts are collected one at a time, waiting out retry_after", async () => {
  let clock = 0;
  const waits = [];
  const answers = [{ outcome: "read_facts_pending", retryAfter: 5 }, { outcome: "read" }, { outcome: "read" }];
  const run = await readall.collectFacts({
    courses: [{ ...list[0], retryAt: 2000 }, list[1]],
    factsFor: async () => answers.shift(),
    now: () => clock,
    wait: async (ms) => {
      waits.push(ms);
      clock += ms;
    },
  });
  assert.deepEqual(run.results.map((r) => r.outcome), ["read", "read"]);
  assert.deepEqual(waits, [2000, 5000]);
  assert.equal((await readall.collectFacts({ courses: [], factsFor: nowait })).stoppedBy, null);
});

test("a busy answer is retried twice, then passed on", async () => {
  for (const [refusals, expected] of [[1, ["busy", "token"]], [5, ["busy", "busy", "error"]]]) {
    let left = refusals;
    const seen = [];
    await net.retryBusy(
      async (post) => post(left-- > 0 ? { type: "error", code: "busy", retry_after: 1 } : { type: "token" }),
      { post: (e) => seen.push(e.type), wait: nowait }
    );
    assert.deepEqual(seen, expected);
  }
});

test("busy and other refusals are read into one shape", () => {
  assert.deepEqual(net.readError(503, { code: "busy", detail: "Busy.", retry_after: 9 }), {
    code: "busy",
    error: "Busy.",
    retryAt: undefined,
    retryAfter: 9,
  });
  assert.equal(net.readError(503, { detail: { code: "busy", detail: "B", retry_after: 2 } }).retryAfter, 2);
  assert.equal(net.streamError({ type: "error", message: "m", code: "busy" }).error, "m");
});
