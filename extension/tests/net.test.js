// Run with: node --test extension/tests/*.test.js

const test = require("node:test");
const assert = require("node:assert/strict");

const net = require("../lib/net.js");

// Copied from the live deployment on 2026-12-22, which was running code from
// before the route existed.
const OLDER_SERVER = {
  detail: [
    {
      type: "int_parsing",
      loc: ["path", "course_id"],
      msg: "Input should be a valid integer, unable to parse string as an integer",
      input: "files",
    },
  ],
};

test("an older server answers 422 about the path, not 404", () => {
  assert.equal(net.lacksFilesRoute(422, OLDER_SERVER), true);
});

test("a plain missing route still counts", () => {
  assert.equal(net.lacksFilesRoute(404, {}), true);
  assert.equal(net.lacksFilesRoute(405, {}), true);
});

test("a complaint about the upload itself is not a missing route", () => {
  const missingField = { detail: [{ type: "missing", loc: ["body", "files"], msg: "Field required" }] };
  assert.equal(net.lacksFilesRoute(422, missingField), false);
  assert.equal(net.lacksFilesRoute(422, { detail: "That file could not be read" }), false);
  assert.equal(net.lacksFilesRoute(422, null), false);
});

test("a refusal or a crash is not a missing route", () => {
  for (const status of [200, 400, 403, 413, 429, 500, 503]) {
    assert.equal(net.lacksFilesRoute(status, OLDER_SERVER), false);
  }
});

test("a missing all classes route is told apart from a forgotten class", () => {
  assert.equal(net.lacksAllCoursesRoute(404, { detail: "Not Found" }), true);
  assert.equal(net.lacksAllCoursesRoute(405, {}), true);
  assert.equal(net.lacksAllCoursesRoute(404, { detail: { code: "no_course_data" } }), false);
  assert.equal(net.lacksAllCoursesRoute(422, OLDER_SERVER), true);
  assert.equal(net.lacksAllCoursesRoute(422, { detail: [{ loc: ["body"] }] }), false);
});

test("a validation refusal becomes a sentence", () => {
  const refusal = (type, field) => ({ detail: [{ type, loc: ["body", field], msg: "x" }] });
  assert.match(net.readError(422, refusal("string_too_long", "question")).error, /question is too long/);
  assert.match(net.readError(422, refusal("string_too_long", "syllabus_text")).error, /syllabus is too long/);
  for (const payload of [refusal("missing", "course_id"), {}, { detail: { odd: true } }]) {
    const { error, code } = net.readError(422, payload);
    assert.equal(code, "http_422");
    assert.ok(!error.includes("[object"), error);
  }
  assert.equal(net.readError(429, { detail: "Slow down." }).code, "rate_limited");
});
