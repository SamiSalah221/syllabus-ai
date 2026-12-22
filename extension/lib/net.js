// The parts of talking to the server that are decisions rather than requests, so
// they can be tested without a browser. Loaded by the service worker.

(function (root) {
  "use strict";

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
    if (status !== 422) return false;

    const detail = payload && payload.detail;
    return (
      Array.isArray(detail) &&
      detail.some((item) => item && Array.isArray(item.loc) && item.loc[0] === "path")
    );
  }

  const api = { lacksFilesRoute };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { net: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
