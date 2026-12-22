// Regression tests for the findings of the page review, numbered as they were.

const test = require("node:test");
const assert = require("node:assert/strict");

const grades = require("../lib/grades.js");
const courses = require("../lib/courses.js");
const pages = require("../lib/page.js");
const timeline = require("../lib/timeline.js");
const model = require("../page/model.js");

const done = (id, score, possible = 10) => ({ id, points_possible: possible, submission: { score } });
const open = (id, possible = 10, more = {}) => ({ id, points_possible: possible, submission: { score: null }, ...more });
const group = (name, weight, assignments, rules) => ({ name, group_weight: weight, assignments, rules });
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 0.001, `${actual} is not ${expected}`);
const calc = (rows, target = 90) => grades.whatIf(rows, target, null);

const WEEK_3 = (weight) => [
  group("Homework", weight && 40, [done(1, 9), open(2), open(3)]),
  group("Final", weight && 60, [open(4, 30)]),
];

test("1: week 3 of a weighted course is not the final result", () => {
  const { source, rows } = grades.gradeRows(WEEK_3(true));
  const answer = calc(rows);
  assert.equal(source, "canvas");
  near(answer.standing, 90);
  near(answer.lockedIn, 12);
  near(answer.remaining, 40 * (2 / 3) + 60);
  near(answer.needed, ((90 - 12) * 100) / answer.remaining);
  assert.match(answer.verdict, /^You need/);
});

test("1: week 3 of a points course counts the points not graded yet", () => {
  const { source, rows } = grades.gradeRows(WEEK_3(false));
  const answer = calc(rows);
  assert.equal(source, "canvas-points");
  near(rows[0].weight, 50);
  near(rows[1].weight, 50);
  near(answer.standing, 90);
  near(answer.lockedIn, 15);
  near(answer.remaining, (50 / 60) * 100);
  assert.match(answer.verdict, /^You need/);
});

test("1: the standing of a points course is points earned over points graded", () => {
  const { rows } = grades.gradeRows([
    group("Homework", 0, [done(1, 10), open(2), open(3)]),
    group("Exams", 0, [done(4, 50, 100)]),
  ]);
  near(calc(rows).standing, (60 / 110) * 100);
});

test("1: all graded leaves nothing, and nothing graded leaves everything", () => {
  const all = calc(grades.gradeRows([group("Homework", 100, [done(1, 8), done(2, 10)])]).rows);
  near(all.remaining, 0);
  assert.equal(all.needed, null);
  assert.match(all.verdict, /Nothing posted in Canvas is left to score/);

  const none = calc(grades.gradeRows([group("Homework", 100, [open(1), open(2)])]).rows);
  near(none.remaining, 100);
  near(none.lockedIn, 0);
  assert.equal(none.standing, null);
  near(none.needed, 90);
});

test("1: a typed score settles the whole category", () => {
  const { rows } = grades.gradeRows(WEEK_3(true));
  rows[0] = { ...rows[0], earned: 80, fromCanvas: false };
  const answer = calc(rows);
  near(answer.lockedIn, 32);
  near(answer.remaining, 60);
  near(answer.standing, 80);
});

test("19: excused, omitted, ungradable, unpublished and zero point work is not counted", () => {
  const [row] = grades.gradeRows([
    group("Homework", 100, [
      done(1, 5),
      open(2),
      open(3, 10, { submission: { score: null, excused: true } }),
      { ...done(4, 0), omit_from_final_grade: true },
      open(5, 10, { submission_types: ["not_graded"] }),
      open(6, 10, { published: false }),
      open(7, 0),
    ]),
  ]).rows;
  assert.equal(row.total, 2);
  assert.equal(row.earned, 50);
  near(row.share, 0.5);
});

test("19: with drop rules the answer is called an estimate until the group is done", () => {
  const rules = { drop_lowest: 1 };
  const part = calc(grades.gradeRows([group("Quizzes", 100, [done(1, 8), done(2, 9), open(3)], rules)]).rows);
  assert.match(part.verdict, /This is an estimate/);
  const whole = calc(grades.gradeRows([group("Quizzes", 100, [done(1, 8), done(2, 9)], rules)]).rows);
  assert.doesNotMatch(whole.verdict, /estimate/);
});

test("19: a course with weighting switched off is graded on points", () => {
  const groups = [group("Homework", 90, [done(1, 10)]), group("Exams", 10, [done(2, 45, 90)])];
  const off = grades.gradeRows(groups, null, { weighted: false });
  assert.equal(off.source, "canvas-points");
  near(calc(off.rows).standing, 55);
  assert.equal(grades.gradeRows(groups, null, { weighted: true }).source, "canvas");
  assert.equal(grades.gradeRows(groups).source, "canvas");
});

test("9: a target that is not a number is asked for", () => {
  const { rows } = grades.gradeRows(WEEK_3(true));
  const answer = calc(rows, null);
  assert.equal(answer.verdict, "Type the grade you want, as a number.");
  assert.equal(answer.needed, null);
});

// A browser with just enough of chrome for lib/page.js. A request named in
// holds waits until it is let go.
function browser(data = {}, holds = [], fetch = async () => {}) {
  const held = [];
  const sent = [];
  const chrome = {
    storage: {
      local: {
        async get(keys) {
          if (keys === null) return structuredClone(data);
          return Object.fromEntries([keys].flat().filter((k) => k in data).map((k) => [k, structuredClone(data[k])]));
        },
        async set(values) {
          Object.assign(data, structuredClone(values));
        },
        async remove(keys) {
          [keys].flat().forEach((k) => delete data[k]);
        },
      },
    },
    runtime: {
      sendMessage(message, reply) {
        sent.push(message);
        const answer = () =>
          reply({ success: true, data: { extraction: "extracted", summary: { grading: [] } } });
        if (holds.includes(message.type)) held.push(answer);
        else setImmediate(answer);
      },
    },
  };
  const page = pages.createPage({ chrome, fetch, parseHtml: () => null });
  return { page, data, sent, held, holds };
}

// Waits for a request to be held, however slow the machine is.
async function arrived(b) {
  for (let tries = 0; b.held.length === 0 && tries < 500; tries += 1) {
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.equal(b.held.length, 1, "the request was not sent");
}
const waiting = (name) => ({ courseName: name, syllabusText: "text", extraction: "deferred_busy" });

test("2: a class removed while its syllabus is read stays removed", async () => {
  const b = browser({}, ["INGEST"]);
  const { key } = await b.page.addClass("Ceramics");
  const reading = b.page.ingestManual(key, { text: "Weekly glazing" });
  await arrived(b);
  await b.page.removeClass(key);
  b.held.shift()();
  await reading;
  assert.equal(key in b.data, false);
});

test("2: a class forgotten while its dates are collected stays forgotten", async () => {
  const b = browser({ course_x_5: waiting("CSE 310") }, ["INGEST"]);
  const collecting = b.page.collectFacts();
  await arrived(b);
  await b.page.forgetClass("course_x_5");
  b.held.shift()();
  await collecting;
  assert.equal("course_x_5" in b.data, false);
});

test("2: a record with no name never stops the list", () => {
  const saved = courses.listSaved({
    "course_added.syllabusai_1": { syllabusText: "a", manual: true },
    "course_added.syllabusai_2": { syllabusText: "b", manual: true },
  });
  assert.equal(courses.mergeWithActive(saved, {}).length, 2);
});

test("3: a second caller hears the run in progress and can cancel it", async () => {
  const b = browser({ course_x_5: waiting("CSE 310") }, ["INGEST"]);
  const first = b.page.collectFacts();
  await arrived(b);
  const events = [];
  const abort = new AbortController();
  const second = b.page.collectFacts({ signal: abort.signal, onProgress: (e) => events.push(e.type) });
  assert.deepEqual(events, ["facts"]);
  abort.abort();
  const late = new Promise((resolve) => setTimeout(resolve, 200, "still running"));
  assert.equal((await Promise.race([second, late])).stoppedBy, "cancelled");
  assert.equal((await Promise.race([first, late])).stoppedBy, "cancelled");
  b.held.shift()();
});

test("3: a class that starts waiting during a run is collected before it ends", async () => {
  const b = browser({ course_x_5: waiting("CSE 310") }, ["INGEST"]);
  const first = b.page.collectFacts();
  await arrived(b);
  b.data.course_x_6 = waiting("MAT 267");
  const second = b.page.collectFacts();
  b.held.shift()();
  await arrived(b);
  b.held.shift()();
  assert.equal((await second).results.length, 2);
  await first;
});

test("4: excused and never submitted work is not called turned in", () => {
  const at = "2026-03-10T20:00:00Z";
  const assignment = (name, submission) => ({ name, due_at: at, submission_types: ["online_upload"], submission });
  const built = timeline.buildTimeline(
    [
      {
        courseKey: "a",
        courseName: "A",
        assignments: [
          assignment("excused", { excused: true }),
          assignment("zero", { workflow_state: "graded", score: 0, submitted_at: null }),
          assignment("zero missing", { workflow_state: "graded", score: 0, missing: true }),
        ],
      },
    ],
    { now: new Date("2026-03-11T16:00:00Z"), timeZone: "UTC" }
  );
  const status = Object.fromEntries(built.items.map((i) => [i.title, i.status]));
  assert.deepEqual(status, { excused: "excused", zero: "graded", "zero missing": "missing" });
  const view = model.weekModel(built, 0, 1);
  assert.equal(view.turnedIn, 0);
  assert.equal(view.left, 0);
});

test("5: a page is stale after a new day or five minutes, and keeps the week shown", () => {
  assert.equal(model.isStale(1000, "2026-03-11", 2000, "2026-03-11"), false);
  assert.equal(model.isStale(1000, "2026-03-11", 2000, "2026-03-12"), true);
  assert.equal(model.isStale(0, "2026-03-11", 6 * 60000, "2026-03-11"), true);
  assert.equal(model.keptOffset(0, "2026-03-15", "2026-03-16"), 0);
  assert.equal(model.keptOffset(1, "2026-03-15", "2026-03-16"), 0);
  assert.equal(model.keptOffset(-1, "2026-03-15", "2026-03-16"), -2);
});

test("6: the headline does not claim more than was checked", () => {
  assert.equal(model.headline(0, 0), "Nothing left to do this week.");
  assert.equal(model.headline(0, 0, { saved: true }), "Nothing left to do this week from what was saved.");
  assert.equal(model.headline(0, 1), "Nothing left to do that week.");
  assert.equal(model.headline(2, 0, { partial: true }), "2 things left in the classes that could be checked.");
});

test("7: a late write merges into what is stored, over nothing else", async () => {
  const b = browser({ course_x_5: { courseName: "CSE 310", syllabusText: "read by the page", updatedAt: 5 } });
  const store = courses.createStore({ ...fakeStorage(b.data) }, () => 9);
  await Promise.all([
    store.update("course_x_5", { summary: { a: 1 } }),
    store.update("course_x_5", { extraction: "extracted" }),
  ]);
  const entry = b.data.course_x_5;
  assert.equal(entry.syllabusText, "read by the page");
  assert.deepEqual([entry.summary, entry.extraction, entry.readAt, entry.updatedAt], [{ a: 1 }, "extracted", 5, 9]);
  assert.equal(await store.update("course_x_6", { summary: {} }), null);
  assert.equal("course_x_6" in b.data, false);
});

function fakeStorage(data) {
  return {
    get: async (keys) => (keys === null ? { ...data } : Object.fromEntries(keys.filter((k) => k in data).map((k) => [k, data[k]]))),
    set: async (values) => void Object.assign(data, values),
    remove: async (keys) => void keys.forEach((k) => delete data[k]),
  };
}

test("13: a class last seen in an older term stays out when Canvas cannot be asked", () => {
  const saved = courses.listSaved({
    "course_x.edu_1": { courseName: "Old", current: false },
    "course_x.edu_2": { courseName: "Never checked" },
  });
  const current = Object.fromEntries(courses.mergeWithActive(saved, {}).map((c) => [c.name, c.current]));
  assert.deepEqual(current, { Old: false, "Never checked": true });
});

// Found while checking the fixes: "Keep reading" pressed while the page was
// still loading left rows without their grades.
test("a run that starts while the page loads does not lose the grades", async () => {
  let hold = null;
  const answer = (data) => ({
    ok: true,
    status: 200,
    headers: { get: () => null },
    text: async () => JSON.stringify(data),
  });
  const b = browser({ canvasOrigins: ["https://x.edu"] }, ["WAKE"], async (url) => {
    if (url.includes("assignment_groups")) {
      await hold;
      return answer([group("Homework", 100, [done(1, 9)])]);
    }
    return answer(url.includes("/assignments") ? [] : [{ id: 1, name: "CSE 310", enrollments: [] }]);
  });
  await b.page.load();
  let release;
  hold = new Promise((resolve) => (release = resolve));
  const loading = b.page.load();
  await new Promise((resolve) => setTimeout(resolve, 20));
  b.page.readEveryClass();
  await arrived(b);
  release();
  assert.equal((await loading).classes[0].grades.rows.length, 1);
});
