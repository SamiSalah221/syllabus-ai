const test = require("node:test");
const assert = require("node:assert/strict");

const model = require("../page/model.js");
const timeline = require("../lib/timeline.js");

test("a class gets a short label even from an untidy course code", () => {
  assert.equal(model.shortLabel({ code: "CSE 310", name: "x" }), "CSE 310");
  assert.equal(model.shortLabel({ code: "2026Spring-T-CSE310-12345", name: "x" }), "CSE 310");
  assert.equal(model.shortLabel({ code: "", name: "MAT 267: Calculus" }), "MAT 267");
  assert.ok(model.shortLabel({ code: "", name: "Advanced ceramics and glazing studio" }).length <= 15);
  assert.equal(model.shortLabel({ code: "", name: "" }), "Class");
  assert.equal(model.restName("CSE 310: Data Structures", "CSE 310"), "Data Structures");
  assert.equal(model.restName("Night class", "Night class"), "Night class");
});

test("two classes with one code can be told apart", () => {
  const labels = model.labelsFor([
    { key: "b", code: "CHM 101", name: "" },
    { key: "a", code: "CHM 101", name: "" },
  ]);
  assert.deepEqual([labels.get("a"), labels.get("b")], ["CHM 101", "CHM 101 (2)"]);
});

test("colors stay put when a class is added, and eight classes all differ", () => {
  const first = model.assignColors(["b", "d", "f"]);
  const later = model.assignColors(["a", "b", "c", "d", "e", "f", "g", "h"], first);

  for (const key of ["b", "d", "f"]) assert.equal(later[key], first[key]);
  assert.equal(new Set(Object.values(later)).size, 8);
});

test("weeks run Monday to Sunday", () => {
  assert.equal(model.mondayOf("2026-12-27"), "2026-12-21");
  assert.equal(model.mondayOf("2026-12-21"), "2026-12-21");
});

const due = (day) => `${day}T18:00:00Z`;
const assignment = (name, day, submission = { workflow_state: "unsubmitted" }) => ({
  name,
  due_at: due(day),
  points_possible: 10,
  submission_types: ["online_upload"],
  submission,
});

function build() {
  const holiday = { title: "Winter break", date: "2026-12-25" };
  return timeline.buildTimeline(
    [
      {
        courseKey: "a",
        courseName: "A",
        assignments: [
          assignment("Old lab", "2026-12-16", { missing: true }),
          assignment("Handed in", "2026-12-21", { submitted_at: due("2026-12-21") }),
          assignment("Essay", "2026-12-24"),
          assignment("Next", "2026-12-30"),
          assignment("Far", "2027-01-20"),
        ],
        keyDates: [holiday, { title: "Midterm 1", date: "2026-12-26" }],
      },
      { courseKey: "b", courseName: "B", keyDates: [holiday, { title: "Midterm 1", date: "2026-12-26" }] },
    ],
    { now: new Date("2026-12-22T19:00:00Z"), timeZone: "America/Phoenix" }
  );
}

test("the headline counts only what is still to do in the shown week", (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: new Date("2026-12-22T19:00:00Z") });
  const view = model.weekModel(build(), 0, 2);

  assert.equal(view.start, "2026-12-21");
  assert.equal(view.left, 3); // the essay and both midterms, not the holiday
  assert.equal(view.turnedIn, 1);
  assert.equal(view.overdue.length, 1);
  assert.equal(view.overdueEarlier, true);
  assert.equal(view.nextCount, 1);
  assert.deepEqual(view.later.map((i) => i.title), ["Far"]);
});

test("looking back a week does not push this week into later", (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: new Date("2026-12-22T19:00:00Z") });
  const view = model.weekModel(build(), -3, 2);

  assert.deepEqual(view.later.map((i) => i.title), ["Far"]);
});

test("a holiday in every syllabus shows once, two exams show twice", () => {
  const items = model.weekModel(build(), 0, 2).weeks[0].flatMap((d) => d.items);

  assert.equal(items.filter((i) => i.title === "Winter break").length, 1);
  assert.equal(items.find((i) => i.title === "Winter break").all, true);
  assert.equal(items.filter((i) => i.title === "Midterm 1").length, 2);
});

test("a term name is shown only when the classes agree on a real one", () => {
  const course = (term) => ({ active: true, current: true, term });
  assert.equal(model.termName([course("Spring 2027"), course("Spring 2027")]), "Spring 2027");
  assert.equal(model.termName([course("Spring 2027"), course("Fall 2026")]), "");
  assert.equal(model.termName([course("Default Term")]), "");
});

test("only web addresses become links", () => {
  assert.equal(model.webUrl("javascript:alert(1)"), null);
  assert.equal(model.webUrl("https://canvas.asu.edu"), "https://canvas.asu.edu");
});
