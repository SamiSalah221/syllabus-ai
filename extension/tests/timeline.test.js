const test = require("node:test");
const assert = require("node:assert/strict");

const { buildTimeline, sameThing } = require("../lib/timeline.js");

const NY = "America/New_York";
const course = (extra) => ({ courseKey: "k", courseName: "C", assignments: [], keyDates: [], ...extra });
const due = (name, due_at, submission = { workflow_state: "unsubmitted" }, types = ["online_upload"]) =>
  ({ name, due_at, submission, submission_types: types, points_possible: 10 });

test("the duplicate rule", () => {
  for (const [a, b] of [
    ["Quiz 1", "quiz 1"],
    ["HW 3", "Homework 3"],
    ["HW3 due", "Homework 03"],
    ["Project 1: Shell", "Project 1"],
    ["Midterm", "Midterm Exam"],
    ["Exam II", "Exam 2"],
    ["Programming Assignment 3 (Trees)", "Assignment 3"],
  ]) {
    assert.equal(sameThing(a, b), true, `${a} and ${b}`);
  }
  for (const [a, b] of [
    ["Quiz 1", "Quiz 10"],
    ["Quiz 1", "Quiz 2"],
    ["Midterm", "Midterm 2"],
    ["Project 1", "Project 1 Report"],
    ["Final", "Final Project"],
    ["Exam", "Final Exam"],
    ["Homework 3", "Lab 3"],
    ["Quiz 1", "Quiz 1 Review"],
  ]) {
    assert.equal(sameThing(a, b), false, `${a} and ${b}`);
  }
});

test("a syllabus date is dropped only for the same class, a day either side", () => {
  const now = new Date("2026-03-01T12:00:00Z");
  const classes = [
    course({
      assignments: [due("Quiz 1", "2026-03-10T03:59:00Z")], // 9 March in New York
      keyDates: [
        { title: "Quiz 1", date: "2026-03-10" },
        { title: "Quiz 10", date: "2026-03-09" },
        { title: "Quiz 1", date: "2026-03-13" },
      ],
    }),
    course({ courseKey: "other", keyDates: [{ title: "Quiz 1", date: "2026-03-09" }] }),
  ];
  const { items } = buildTimeline(classes, { now, timeZone: NY });
  assert.deepEqual(
    items.map((i) => `${i.courseKey} ${i.title} ${i.date} ${i.source}`),
    [
      "k Quiz 1 2026-03-09 canvas",
      "other Quiz 1 2026-03-09 syllabus",
      "k Quiz 10 2026-03-09 syllabus",
      "k Quiz 1 2026-03-13 syllabus",
    ]
  );
});

test("11:59 PM local across the UTC date line and a daylight saving change", () => {
  // Clocks in New York move forward on 8 March 2026.
  const { items } = buildTimeline(
    [course({ assignments: [due("Before", "2026-03-08T04:59:00Z"), due("After", "2026-03-10T03:59:00Z")] })],
    { now: new Date("2026-03-01T12:00:00Z"), timeZone: NY }
  );
  assert.deepEqual(items.map((i) => i.date), ["2026-03-07", "2026-03-09"]);
  assert.ok(items.every((i) => i.hasTime && i.at));
});

test("syllabus dates are never shifted by the zone", () => {
  for (const timeZone of ["Pacific/Kiritimati", "Pacific/Pago_Pago"]) {
    const { items } = buildTimeline([course({ keyDates: [{ title: "Break", date: "2026-03-09" }] })], { timeZone });
    assert.equal(items[0].date, "2026-03-09");
    assert.equal(items[0].hasTime, false);
  }
  const bad = [{ title: "x", date: "2026-02-30" }, { title: "y", date: "soon" }];
  assert.equal(buildTimeline([course({ keyDates: bad })]).items.length, 0);
});

test("statuses and groups", () => {
  // Wednesday 11 March 2026, noon in New York. This week ends on Sunday the 15th.
  const now = new Date("2026-03-11T16:00:00Z");
  const at = (day) => `2026-03-${day}T20:00:00Z`;
  const assignments = [
    due("missed", at("09"), { missing: true }),
    due("unsent", at("10")),
    due("handed in", at("10"), { submitted_at: at("09"), workflow_state: "submitted" }),
    due("late one", at("10"), { submitted_at: at("11"), late: true }),
    due("on paper", at("10"), { workflow_state: "unsubmitted" }, ["on_paper"]),
    due("excused", at("12"), { excused: true }),
    due("sunday", at("15")),
    due("monday", at("16")),
    due("later", at("30")),
    due("no date", null),
    due("scraped", "Mar 11 by 11:59pm"),
  ];
  const keyDates = [{ title: "Today", date: "2026-03-11" }, { title: "Gone", date: "2026-03-10" }];
  const { groups } = buildTimeline([course({ assignments, keyDates })], { now, timeZone: NY });
  const titles = (name) => groups[name].map((i) => `${i.title}:${i.status}`);

  assert.deepEqual(titles("overdue"), ["missed:missing", "unsent:due"]);
  assert.deepEqual(titles("thisWeek"), ["Today:info", "excused:excused", "sunday:due"]);
  assert.deepEqual(titles("nextWeek"), ["monday:due"]);
  assert.deepEqual(titles("later"), ["later:due"]);
  assert.deepEqual(titles("past"), ["handed in:done", "late one:late", "on paper:info", "Gone:info"]);
});
