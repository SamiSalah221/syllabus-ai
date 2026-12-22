// The parts of talking to the server that are decisions rather than requests, so
// they can be tested without a browser. Loaded by the service worker.

(function (root) {
  "use strict";

  function complainsAboutPath(payload) {
    const detail = payload && payload.detail;
    return (
      Array.isArray(detail) &&
      detail.some((item) => item && Array.isArray(item.loc) && item.loc[0] === "path")
    );
  }

  // Is this the answer of a server deployed before /ingest/files existed?
  //
  // An extension updates when Chrome decides to and a server updates when it is
  // deployed, so the two are never in step. The obvious sign of an older server
  // is a 404, and that is the one it never gives: it has a route shaped
  // /ingest/{course_id}, which matches "files" and answers 422 because "files"
  // is not a number. Waiting only for a 404 meant every attached syllabus failed
  // against an older deployment while the fallback sat there unused.
  //
  // Only a complaint about the path counts. A 422 about the body is this server
  // refusing this upload, and asking again elsewhere would hide the reason.
  function lacksFilesRoute(status, payload) {
    if (status === 404 || status === 405) return true;
    return status === 422 && complainsAboutPath(payload);
  }

  // The same question for /chat/courses/stream. An older server has no route
  // shaped like it, so it answers a plain 404 ({"detail": "Not Found"}). A new
  // server also answers 404, with a code, when it has forgotten a class, and
  // that one must not be mistaken for an old server.
  function lacksAllCoursesRoute(status, payload) {
    if (status === 405) return true;
    if (status === 422) return complainsAboutPath(payload);
    return status === 404 && !(payload && payload.detail && payload.detail.code);
  }

  // A validation refusal is a list of objects meant for a programmer.
  function validationSentence(items) {
    const kinds = items.map((item) => (item && item.type) || "");
    const fields = items.map((item) => (item && Array.isArray(item.loc) ? item.loc.join(".") : ""));
    const tooLong = kinds.some((kind) => /too_long/.test(kind));

    if (tooLong && fields.some((field) => /question/.test(field))) {
      return "That question is too long. Shorten it and ask again.";
    }
    if (tooLong && fields.some((field) => /syllabus_text/.test(field))) {
      return "That syllabus is too long to read in one piece. Paste only the parts you need.";
    }
    return "SyllabusAI could not accept that request. Update the extension, then try again.";
  }

  // The model behind the server has an allowance per minute, shared by everyone.
  // "Busy" means wait and ask again, not that anything is wrong.
  const BUSY_RETRIES = 2;
  const BUSY_WAIT_SECONDS = 20;

  const busySeconds = (failure) =>
    Math.max(1, Math.ceil(Number(failure.retryAfter ?? failure.retry_after) || BUSY_WAIT_SECONDS));

  // run(post) streams one answer. A busy error that arrives before any of the
  // answer is waited out and asked again, up to twice. After that it is passed
  // on, and the page puts the question back in the box.
  async function retryBusy(run, { post, wait, stopped = () => false }) {
    for (let attempt = 0; !stopped(); attempt += 1) {
      let busy = null;
      let answered = false;

      await run((event) => {
        if (busy) return;
        if (event.type === "token") answered = true;
        if (event.type === "error" && event.code === "busy" && !answered && attempt < BUSY_RETRIES) {
          busy = event;
          return;
        }
        post(event);
      });
      if (!busy) return;

      const seconds = busySeconds(busy);
      post({ type: "busy", seconds, attempt: attempt + 1 });
      await wait(seconds * 1000);
    }
  }

  // An error event in a stream, in the shape the rest of the extension reads.
  function streamError(event) {
    return {
      ...event,
      code: event.code || "generation_failed",
      error: event.error || event.message || event.detail || "Failed to generate an answer. Ask again.",
      retryAfter: event.retryAfter ?? event.retry_after,
    };
  }

  // The server answers a quota refusal and a missing course with a code rather
  // than prose, because the panel reacts to them differently: one is shown to
  // the student, the other is repaired without them noticing.
  function readError(status, payload) {
    // A busy refusal carries its fields beside each other, not under detail.
    if (payload && payload.code) {
      const text = typeof payload.detail === "string" ? payload.detail : "SyllabusAI is busy right now.";
      return { code: payload.code, error: text, retryAt: payload.retry_at, retryAfter: payload.retry_after };
    }
    const detail = payload && payload.detail;
    if (detail && !Array.isArray(detail) && typeof detail === "object" && detail.code) {
      return {
        code: detail.code,
        error: detail.detail,
        retryAt: detail.retry_at,
        retryAfter: detail.retry_after,
      };
    }

    const code = status === 429 ? "rate_limited" : `http_${status}`;
    if (Array.isArray(detail)) return { code, error: validationSentence(detail) };
    if (typeof detail === "string" && detail) return { code, error: detail };
    return { code, error: `SyllabusAI could not do that (error ${status}). Try again in a moment.` };
  }

  // Server sent events arrive in pieces. Returns the whole events in the buffer
  // and whatever is left over for next time.
  function sseEvents(buffer) {
    const frames = buffer.split(/\r?\n\r?\n/);
    const rest = frames.pop();
    const events = [];

    for (const frame of frames) {
      const line = frame.trim();
      if (!line.startsWith("data: ")) continue;

      const payload = line.slice("data: ".length);
      if (payload === "[DONE]") {
        events.push({ type: "done" });
        continue;
      }
      try {
        events.push(JSON.parse(payload));
      } catch (err) {
        // A garbled frame is not fatal, skip it.
      }
    }
    return { events, rest };
  }

  // The permission match pattern for one host. No port: a pattern grants a host.
  function originPattern(url) {
    const { protocol, hostname } = new URL(url);
    return `${protocol}//${hostname}/*`;
  }

  const api = {
    lacksFilesRoute,
    lacksAllCoursesRoute,
    readError,
    sseEvents,
    originPattern,
    retryBusy,
    streamError,
  };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { net: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
