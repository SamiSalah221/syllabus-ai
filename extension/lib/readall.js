// "Read every class": one class at a time, saying how each one went, stopping
// when the day's allowance runs out, and stopping when asked.

(function (root) {
  "use strict";

  const RATE_LIMIT_WAIT_MS = 60000;
  const RATE_LIMIT_TRIES = 3;
  const QUOTA_CODES = new Set(["install_quota", "global_budget"]);
  const BUSY_WAIT_SECONDS = 20;
  // Enough for a long queue at a few per minute, and not forever.
  const BUSY_TRIES = 15;

  // The allowance resets at midnight UTC. A deferred read does not say so
  // itself, so it is worked out here.
  function nextReset(now = new Date()) {
    return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1)).toISOString();
  }

  // What an ingest response means for the class that was just sent.
  function ingestOutcome(result, { fileProblem = null, needsOrigin = null, filesRead = 0, now } = {}) {
    if (!result.success) {
      if (result.code === "busy") {
        return { outcome: "busy", message: result.error, retryAfter: result.retryAfter || BUSY_WAIT_SECONDS };
      }
      if (QUOTA_CODES.has(result.code)) {
        return { outcome: "quota", code: result.code, message: result.error, resetsAt: result.retryAt || nextReset(now) };
      }
      return { outcome: result.code === "rate_limited" ? "rate_limited" : "failed", code: result.code, message: result.error };
    }

    const extraction = (result.data && result.data.extraction) || "";
    if (needsOrigin) {
      return { outcome: "needs_permission", origin: needsOrigin, message: fileProblem };
    }
    // Indexed and ready for questions; only the dates and grading are waiting.
    if (extraction === "deferred_busy") {
      return { outcome: "read_facts_pending", retryAfter: result.data.retry_after || BUSY_WAIT_SECONDS };
    }
    if (extraction.startsWith("deferred")) {
      return { outcome: "read_without_dates", code: extraction.replace("deferred_", ""), resetsAt: nextReset(now) };
    }
    if (fileProblem && filesRead === 0) return { outcome: "partial", message: fileProblem };
    return { outcome: "read" };
  }

  function pause(ms, signal) {
    return new Promise((resolve) => {
      const timer = setTimeout(done, ms);
      function done() {
        clearTimeout(timer);
        if (signal) signal.removeEventListener("abort", done);
        resolve();
      }
      if (signal) signal.addEventListener("abort", done);
    });
  }

  // readOne(course, signal) returns { outcome, ... } as ingestOutcome does, or
  // "no_syllabus" or "signed_out". Outcomes that would repeat for every class
  // end the run; continueWithoutDates keeps reading for questions only.
  async function readEvery({ courses, readOne, signal, onProgress = () => {}, continueWithoutDates = false, wait = pause }) {
    const results = [];
    const total = courses.length;
    let stoppedBy = null;
    let resetsAt = null;

    for (let index = 0; index < total; index += 1) {
      const course = courses[index];
      if (signal && signal.aborted) stoppedBy = stoppedBy || "cancelled";
      if (stoppedBy) {
        results.push({ key: course.key, name: course.name, outcome: "not_started" });
        continue;
      }

      onProgress({ type: "reading", key: course.key, name: course.name, index, total });
      let result;
      for (let attempt = 0; attempt < RATE_LIMIT_TRIES; attempt += 1) {
        try {
          result = await readOne(course, signal);
        } catch (err) {
          result = { outcome: err.code === "signed_out" ? "signed_out" : "failed", message: err.message };
        }
        const later = result.outcome === "rate_limited" || result.outcome === "busy";
        if (!later || attempt === RATE_LIMIT_TRIES - 1) break;

        const ms = result.outcome === "busy" ? result.retryAfter * 1000 : RATE_LIMIT_WAIT_MS;
        onProgress({ type: "waiting", key: course.key, seconds: ms / 1000, index, total });
        await wait(ms, signal);
        if (signal && signal.aborted) {
          result = { outcome: "not_started" };
          stoppedBy = "cancelled";
          break;
        }
      }

      const done = { key: course.key, name: course.name, ...result };
      results.push(done);
      onProgress({ type: "outcome", ...done, index, total });

      const spent = result.outcome === "quota" || (result.outcome === "read_without_dates" && !continueWithoutDates);
      if (spent) {
        stoppedBy = "quota";
        resetsAt = result.resetsAt;
      } else if (result.outcome === "signed_out") {
        stoppedBy = "signed_out";
      } else if (result.code === "offline") {
        stoppedBy = "offline";
      }
    }

    if (signal && signal.aborted && !stoppedBy) stoppedBy = "cancelled";
    return { results, stoppedBy, resetsAt };
  }

  // The second pass: the dates and grading for classes that are indexed but
  // were waiting on the model, one at a time. factsFor(course) sends the class
  // again and returns an ingestOutcome. course.retryAt is when it may be tried.
  async function collectFacts({ courses, factsFor, signal, onProgress = () => {}, wait = pause, now = Date.now }) {
    const total = courses.length;
    const results = [];
    let stoppedBy = null;
    let resetsAt = null;

    for (let index = 0; index < total && !stoppedBy; index += 1) {
      const course = courses[index];
      let due = course.retryAt || 0;
      let result = null;

      for (let attempt = 0; attempt < BUSY_TRIES; attempt += 1) {
        const ms = Math.max(0, due - now());
        if (ms > 0) {
          onProgress({ type: "waiting", key: course.key, seconds: Math.ceil(ms / 1000), index, total });
          await wait(ms, signal);
        }
        if (signal && signal.aborted) break;

        onProgress({ type: "facts", key: course.key, name: course.name, index, total });
        try {
          result = await factsFor(course);
        } catch (err) {
          result = { outcome: "failed", message: err.message };
        }

        if (result.outcome === "read_facts_pending" || result.outcome === "busy") {
          due = now() + result.retryAfter * 1000;
        } else if (result.outcome === "rate_limited") {
          due = now() + RATE_LIMIT_WAIT_MS;
        } else {
          break;
        }
      }

      if (signal && signal.aborted) {
        stoppedBy = "cancelled";
        break;
      }
      const done = { key: course.key, name: course.name, ...result };
      results.push(done);
      onProgress({ type: "outcome", ...done, index, total });

      if (result.outcome === "quota" || result.outcome === "read_without_dates") {
        stoppedBy = "quota";
        resetsAt = result.resetsAt;
      } else if (result.code === "offline") {
        stoppedBy = "offline";
      }
    }

    return { results, stoppedBy, resetsAt };
  }

  const api = { readEvery, collectFacts, ingestOutcome, nextReset };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { readall: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
