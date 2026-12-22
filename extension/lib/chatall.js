// One question across every class. The server may have forgotten any of them,
// and this browser holds the copy of record, so what it names as missing is sent
// back and the question is asked once more.

(function (root) {
  "use strict";

  const net =
    typeof module !== "undefined" && module.exports
      ? require("./net.js")
      : root.SyllabusAI.net;

  const RATE_LIMIT_WAIT_SECONDS = 60;
  const OLD_SERVER_MESSAGE =
    "This SyllabusAI server is older and cannot answer across all classes yet. " +
    "Open a course in Canvas and ask there for now.";

  const sameCourse = (a, b) => a.course_id === b.course_id && a.canvas_host === b.canvas_host;

  // open(body) returns a fetch Response. load(course) returns the saved entry.
  // rebuild(course, entry) returns { success, data } or { success: false, code }.
  async function askAll(options) {
    const { post, wait, stopped } = options;
    await net.retryBusy((send) => askOnce({ ...options, post: send }), { post, wait, stopped });
  }

  async function askOnce({ question, sessionId, courses, open, load, rebuild, post, wait, stopped = () => false }) {
    let list = courses;
    const send = () => open({ question, session_id: sessionId, courses: list });
    const fail = (failure) => post({ type: "error", ...failure });
    const refusal = async (response) => response.json().catch(() => ({}));

    let response = await send();
    let payload = response.ok ? null : await refusal(response);

    const detail = payload && payload.detail;
    if (response.status === 404 && detail && detail.code === "no_course_data") {
      const missing = detail.missing || payload.missing || [];
      const skipped = [];

      for (const gone of missing) {
        if (stopped()) return;
        const course = list.find((c) => sameCourse(c, gone));
        if (!course) continue;

        const entry = await load(course);
        if (!entry || !entry.syllabusText) {
          skipped.push(course);
          continue;
        }

        let rebuilt = await rebuild(course, entry);
        // Sending many classes back at once runs into the per minute limit.
        if (!rebuilt.success && rebuilt.code === "rate_limited") {
          post({ type: "waiting", seconds: RATE_LIMIT_WAIT_SECONDS });
          await wait(RATE_LIMIT_WAIT_SECONDS * 1000);
          if (stopped()) return;
          rebuilt = await rebuild(course, entry);
        }
        if (!rebuilt.success) {
          fail({ code: rebuilt.code, error: rebuilt.error, retryAt: rebuilt.retryAt, retryAfter: rebuilt.retryAfter });
          return;
        }
        post({ type: "reingested", course_id: course.course_id, canvas_host: course.canvas_host });
      }

      if (skipped.length > 0) {
        post({ type: "skipped", courses: skipped });
        list = list.filter((c) => !skipped.some((s) => sameCourse(s, c)));
      }
      if (list.length === 0) {
        fail({ code: "no_course_data", error: "None of your classes have been read yet. Read them first, then ask again." });
        return;
      }

      if (stopped()) return;
      response = await send();
      payload = response.ok ? null : await refusal(response);
    }

    if (!response.ok) {
      if (net.lacksAllCoursesRoute(response.status, payload)) {
        fail({ code: "server_too_old", error: OLD_SERVER_MESSAGE });
      } else {
        fail(net.readError(response.status, payload));
      }
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (!stopped()) {
      const { done, value } = await reader.read();
      if (done) break;

      const parsed = net.sseEvents(buffer + decoder.decode(value, { stream: true }));
      buffer = parsed.rest;
      for (const event of parsed.events) {
        if (event.type === "error") {
          fail(net.streamError(event));
          return;
        }
        post(event);
        if (event.type === "done") return;
      }
    }

    if (!stopped()) post({ type: "done" });
  }

  const api = { askAll, OLD_SERVER_MESSAGE };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { chatall: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
