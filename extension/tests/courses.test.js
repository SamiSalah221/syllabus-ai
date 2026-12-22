const test = require("node:test");
const assert = require("node:assert/strict");

const courses = require("../lib/courses.js");

function storage(data = {}) {
  return {
    data,
    async get(keys) {
      if (keys === null) return { ...data };
      return Object.fromEntries(keys.filter((k) => k in data).map((k) => [k, data[k]]));
    },
    async set(values) {
      Object.assign(data, values);
    },
    async remove(keys) {
      keys.forEach((k) => delete data[k]);
    },
  };
}

test("classes added by hand get their own ids, which are not reused", async () => {
  const s = storage();
  const store = courses.createStore(s);
  const first = await store.addManual(" Night class ");
  assert.equal(first.key, "course_added.syllabusai_1");
  await store.remove(first.key);
  assert.equal((await store.addManual("Other")).courseId, 2);
  await store.rename("course_added.syllabusai_2", "Renamed");
  assert.equal((await store.saved())[0].name, "Renamed");
  await assert.rejects(store.addManual("  "));
});

test("only a class added by hand can be renamed or removed", async () => {
  const store = courses.createStore(storage({ course_x_5: { courseName: "Canvas one" } }));
  await assert.rejects(store.rename("course_x_5", "No"));
  await assert.rejects(store.remove("course_x_5"));
  await store.forget("course_x_5");
  assert.deepEqual(await store.saved(), []);
});

test("pruning never drops a class added by hand", () => {
  const all = { "course_added.syllabusai_1": { manual: true, updatedAt: 0 } };
  for (let i = 1; i <= 45; i += 1) all[`course_s.edu_${i}`] = { updatedAt: i };
  const stale = courses.pruneKeys(all);
  assert.equal(stale.length, 5);
  assert.ok(stale.every((key) => key.startsWith("course_s.edu_")));
  assert.equal(courses.forgettableKeys(all).length, 45);
});

test("merging with Canvas shows unread classes and which term they are in", () => {
  const now = new Date("2026-03-01T00:00:00Z");
  const saved = courses.listSaved({
    course_localhost_1: { courseName: "My Dashboard", origin: "http://localhost:8100", syllabusText: "t" },
    course_other_2: { courseName: "Elsewhere" },
    "course_added.syllabusai_1": { courseName: "Mine", manual: true },
  });
  assert.equal(saved[0].name, "Course 1");
  const merged = courses.mergeWithActive(
    saved,
    {
      "http://localhost:8100": [
        { courseId: 1, name: "Read one", endsAt: "2026-05-01T00:00:00Z" },
        { courseId: 3, name: "Old one", endsAt: "2024-05-01T00:00:00Z" },
      ],
    },
    now
  );
  const by = Object.fromEntries(merged.map((c) => [c.name, c]));
  assert.equal(by["Read one"].read, true);
  assert.equal(by["Read one"].current, true);
  assert.equal(by["Old one"].current, false);
  assert.equal(by["Old one"].read, false);
  assert.equal(by.Mine.current, true);
  // Its Canvas could not be asked, so it is not hidden.
  assert.equal(by.Elsewhere.current, true);
  assert.equal(by.Elsewhere.origin, "https://other");
});

test("current term without end dates", () => {
  const now = new Date("2026-03-01T00:00:00Z");
  const current = (c) => courses.isCurrentCourse(c, now);
  assert.equal(current({ startsAt: "2026-01-10T00:00:00Z" }), true);
  assert.equal(current({ startsAt: "2023-01-10T00:00:00Z" }), false);
  assert.equal(current({ startsAt: "2026-08-20T00:00:00Z" }), false);
  assert.equal(current({ createdAt: "2022-01-10T00:00:00Z" }), false);
  assert.equal(current({}), true);
});

test("an old record is brought up to date once, at no model cost", async () => {
  const entry = { syllabusText: "text", courseName: "My Dashboard", summary: { key_dates: [] } };
  assert.equal(courses.needsUpgrade(entry), true);
  const sent = [];
  const client = { assignmentRows: async () => [{ name: "A", due_on: "2026-01-01" }], courseName: async () => "CSE 1" };
  const ingest = async (body) => {
    sent.push(body);
    return { success: true, data: { summary: { key_dates: [1] } } };
  };
  const patch = await courses.upgradeRecord({ entry, courseId: 1, client, ingest });
  assert.equal(sent[0].summary, entry.summary);
  assert.equal(sent[0].courseName, "CSE 1");
  assert.deepEqual(patch.summary, { key_dates: [1] });
  assert.equal(courses.needsUpgrade({ ...entry, ...patch }), false);

  const refused = async () => ({ success: false });
  assert.equal(await courses.upgradeRecord({ entry, courseId: 1, client, ingest: refused }), null);
  const offline = { assignmentRows: async () => Promise.reject(new Error("no")) };
  assert.equal(await courses.upgradeRecord({ entry, courseId: 1, client: offline, ingest }), null);
});

test("a school that sends no term dates is read from the term name", () => {
  const break_ = new Date("2026-12-22T12:00:00Z");
  const current = (c) => courses.isCurrentCourse(c, break_);
  // What ASU sent on 2026-12-22: names, no end dates, created months before.
  assert.equal(current({ term: "2026 Fall C", startsAt: "2026-08-20T07:00:00Z", createdAt: "2026-07-28T00:00:00Z" }), true);
  assert.equal(current({ term: "2026 Spring C", createdAt: "2026-01-02T00:00:00Z" }), false);
  assert.equal(current({ term: "Spring 2027", createdAt: "2026-11-01T00:00:00Z" }), true);
  assert.equal(current({ term: "", name: "CSE 330 (2026 Spring C)", createdAt: "2026-01-02T00:00:00Z" }), false);
  // Real dates still win over the name, and a name with no season changes nothing.
  assert.equal(current({ term: "Spring 2026", endsAt: "2026-12-20T00:00:00Z" }), true);
  assert.equal(current({ term: "Default Term", createdAt: "2026-09-01T00:00:00Z" }), true);
});
