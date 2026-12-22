const test = require("node:test");
const assert = require("node:assert/strict");

const chatall = require("../lib/chatall.js");

const courses = [
  { course_id: 1, canvas_host: "a", course_name: "One" },
  { course_id: 1, canvas_host: "b", course_name: "Two" },
  { course_id: 2, canvas_host: "a", course_name: "Three" },
];

const json = (status, body) => ({ ok: false, status, json: async () => body });
const stream = (text) => new Response(text, { status: 200 });
const answer = 'data: {"type":"token","content":"hi"}\n\ndata: [DONE]\n\n';

async function ask(responses, extra = {}) {
  const events = [];
  const bodies = [];
  const rebuilt = [];
  await chatall.askAll({
    question: "q",
    sessionId: "s",
    courses,
    open: async (body) => {
      bodies.push(body);
      return responses.shift();
    },
    load: async (c) => (c.course_id === 2 ? null : { syllabusText: "t" }),
    rebuild: async (c) => {
      rebuilt.push(c.canvas_host + c.course_id);
      return { success: true };
    },
    post: (e) => events.push(e),
    wait: async () => {},
    ...extra,
  });
  return { events, bodies, rebuilt };
}

test("only the missing classes are sent again, then it asks once more", async () => {
  const missing = [{ course_id: 1, canvas_host: "b" }, { course_id: 2, canvas_host: "a" }];
  const run = await ask([json(404, { detail: { code: "no_course_data", missing } }), stream(answer)]);
  assert.deepEqual(run.rebuilt, ["b1"]);
  assert.equal(run.bodies.length, 2);
  assert.deepEqual(run.bodies[1].courses.map((c) => c.course_name), ["One", "Two"]);
  assert.deepEqual(run.bodies[0], { question: "q", session_id: "s", courses });
  assert.deepEqual(run.events.map((e) => e.type), ["reingested", "skipped", "token", "done"]);
});

test("an older server is named as one", async () => {
  const run = await ask([json(404, { detail: "Not Found" })]);
  assert.equal(run.events[0].code, "server_too_old");
  assert.equal(run.events[0].error, chatall.OLD_SERVER_MESSAGE);
});

test("a busy server is asked again", async () => {
  const run = await ask([json(503, { code: "busy", detail: "Busy.", retry_after: 1 }), stream(answer)]);
  assert.deepEqual(run.events.map((e) => e.type), ["busy", "token", "done"]);
});
