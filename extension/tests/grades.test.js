// Run with: node --test extension/tests/*.test.js
//
// The case that matters is the one from a real course. CSE 330 spring 2026 has
// five placeholder groups at 20 percent with nothing in them, so Canvas reports
// weights totalling 231.8 percent. Before normaliseRows existed the panel said
// "locked in: most of 100 points, still to play for 124.8 percent", which is not
// a sentence about anything.

const test = require("node:test");
const assert = require("node:assert/strict");

const grades = require("../lib/grades.js");

function group(name, weight, assignments, rules) {
  return { name, group_weight: weight, assignments, rules };
}

function graded(id, score, possible) {
  return { id, points_possible: possible, submission: { score } };
}

function ungraded(id, possible) {
  return { id, points_possible: possible, submission: { score: null } };
}

test("a group counts only work that has been marked", () => {
  const row = grades.summariseGroup(
    group("Quizzes", 10, [graded(1, 9, 10), ungraded(2, 10), ungraded(3, 10)])
  );

  assert.equal(row.graded, 1);
  assert.equal(row.total, 3);
  assert.equal(row.earnedPercent, 90);
});

test("a group with nothing marked has no score rather than a zero", () => {
  const row = grades.summariseGroup(group("Final Exam", 25, [ungraded(1, 100)]));

  assert.equal(row.earnedPercent, null);
  assert.equal(row.graded, 0);
});

test("the lowest score is dropped when the instructor said so", () => {
  const row = grades.summariseGroup(
    group("Quizzes", 10, [graded(1, 10, 10), graded(2, 2, 10), graded(3, 8, 10)], {
      drop_lowest: 1,
    })
  );

  assert.equal(row.dropped, 1);
  assert.equal(row.graded, 2);
  assert.equal(row.earnedPercent, 90);
});

test("an assignment the instructor protected is never the one dropped", () => {
  const row = grades.summariseGroup(
    group("Quizzes", 10, [graded(1, 1, 10), graded(2, 10, 10), graded(3, 5, 10)], {
      drop_lowest: 1,
      never_drop: [1],
    })
  );

  assert.equal(row.dropped, 1);
  // The 5 out of 10 goes, not the protected 1 out of 10.
  assert.deepEqual(row.points, { earned: 11, possible: 20 });
});

test("placeholder groups with no assignments are left out", () => {
  const rows = [
    { name: "Real work", weight: 40, total: 3, earnedPercent: 90 },
    { name: "Placeholder", weight: 20, total: 0, earnedPercent: null },
  ];

  const result = grades.normaliseRows(rows);

  assert.equal(result.rows.length, 1);
  assert.equal(result.rows[0].name, "Real work");
  assert.equal(result.rows[0].weight, 100);
  assert.equal(result.rows[0].rawWeight, 40);
});

test("CSE 330: weights totalling 231.8 percent still describe a whole grade", () => {
  // Five placeholder groups at 20 percent, plus the groups that hold real work.
  const rows = [
    { name: "Project 1", weight: 5, total: 1, earnedPercent: 100 },
    { name: "Project 2", weight: 10, total: 1, earnedPercent: 80 },
    { name: "Midterm Exam", weight: 24.75, total: 1, earnedPercent: 47.6 },
    { name: "Final Exam", weight: 24.3, total: 1, earnedPercent: 85.2 },
    { name: "SCAI Lessons", weight: 20, total: 0, earnedPercent: null },
    { name: "Advising", weight: 20, total: 0, earnedPercent: null },
    { name: "Career Plan", weight: 20, total: 0, earnedPercent: null },
    { name: "Finances", weight: 20, total: 0, earnedPercent: null },
    { name: "Academic Advising", weight: 20, total: 0, earnedPercent: null },
  ];

  const result = grades.normaliseRows(rows);

  assert.equal(result.scaled, true);
  // Only the four groups holding real work survive: 5 + 10 + 24.75 + 24.3.
  assert.ok(Math.abs(result.rawTotal - 64.05) < 0.01, `raw total was ${result.rawTotal}`);
  assert.equal(result.rows.length, 4);

  const total = result.rows.reduce((sum, r) => sum + r.weight, 0);
  assert.ok(Math.abs(total - 100) < 0.001, `scaled weights summed to ${total}`);

  // The sentence that was nonsense before said 124.8 percent was still to play
  // for. Every group here is graded, so nothing is left at all.
  const left = grades.remainingWeight(result.rows);
  assert.ok(Math.abs(left) < 0.001, `remaining was ${left}`);

  // Points locked in is what has been earned, not what has been graded, so with
  // everything marked it equals the current grade rather than a whole 100.
  const expected = (100 * 5 + 80 * 10 + 47.6 * 24.75 + 85.2 * 24.3) / 64.05;
  const locked = grades.pointsLockedIn(result.rows);
  assert.ok(Math.abs(locked - expected) < 0.01, `locked in ${locked}, expected ${expected}`);
  assert.ok(
    Math.abs(grades.currentGrade(result.rows) - expected) < 0.01,
    `current grade was ${grades.currentGrade(result.rows)}, expected ${expected}`
  );
  assert.equal(
    grades.verdictFor(result.rows, 90),
    "Everything is graded, so this is your final result."
  );
});

test("what is left to play for is never more than a whole grade", () => {
  const rows = grades.normaliseRows([
    { name: "Graded", weight: 40, total: 2, earnedPercent: 90 },
    { name: "Not yet", weight: 60, total: 2, earnedPercent: null },
    { name: "Placeholder", weight: 100, total: 0, earnedPercent: null },
  ]).rows;

  assert.ok(Math.abs(grades.remainingWeight(rows) - 60) < 0.001);
  assert.ok(Math.abs(grades.pointsLockedIn(rows) - 36) < 0.001);
});

test("the score needed on what is left is the honest number, unclamped", () => {
  const rows = grades.normaliseRows([
    { name: "Done", weight: 50, total: 1, earnedPercent: 60 },
    { name: "Left", weight: 50, total: 1, earnedPercent: null },
  ]).rows;

  // 30 points locked in, 50 percent of the grade left, wants 90 overall.
  assert.ok(Math.abs(grades.neededScore(rows, 90) - 120) < 0.001);
  assert.equal(grades.verdictFor(rows, 90), "Not reachable with the remaining work alone.");
});

test("a finished course says so instead of asking for an impossible score", () => {
  const rows = grades.normaliseRows([
    { name: "Everything", weight: 100, total: 4, earnedPercent: 88 },
  ]).rows;

  assert.equal(grades.neededScore(rows, 90), null);
  assert.equal(grades.verdictFor(rows, 90), "Everything is graded, so this is your final result.");
});

test("a target already secured says so rather than asking for a negative score", () => {
  const rows = grades.normaliseRows([
    { name: "Done", weight: 90, total: 3, earnedPercent: 100 },
    { name: "Left", weight: 10, total: 1, earnedPercent: null },
  ]).rows;

  assert.equal(grades.verdictFor(rows, 85), "Already secured, even with a zero on everything left.");
});

test("a course with no weights at all does not divide by zero", () => {
  const result = grades.normaliseRows([{ name: "Nothing", weight: 0, total: 2, earnedPercent: 50 }]);

  assert.deepEqual(result.rows, []);
  assert.equal(result.rawTotal, 0);
});

test("weights that already add to 100 are left exactly as they are", () => {
  const result = grades.normaliseRows([
    { name: "A", weight: 30, total: 1, earnedPercent: 90 },
    { name: "B", weight: 70, total: 1, earnedPercent: null },
  ]);

  assert.equal(result.scaled, false);
  assert.equal(result.rows[0].weight, 30);
  assert.equal(result.rows[1].weight, 70);
});

test("the total reported is the one Canvas prints, not the one we divide by", () => {
  // A student comparing the note with the Canvas sidebar has to see the same
  // number, and Canvas counts the empty categories in its total.
  const result = grades.normaliseRows([
    { name: "Real", weight: 40, total: 2, earnedPercent: 90 },
    { name: "Also real", weight: 60, total: 1, earnedPercent: null },
    { name: "Empty", weight: 100, total: 0, earnedPercent: null },
  ]);

  assert.equal(result.listedTotal, 200);
  assert.equal(result.rawTotal, 100);
  assert.equal(result.scaled, true);
});

test("calculator rows come from weights, then points, then the syllabus", () => {
  const group = (weight) => ({
    name: "HW",
    group_weight: weight,
    assignments: [{ id: 1, points_possible: 10, submission: { score: 8 } }],
  });
  assert.equal(grades.gradeRows([group(40)]).source, "canvas");
  assert.equal(grades.gradeRows([group(40)]).weightsScaled, 40);
  assert.equal(grades.gradeRows([group(0)]).source, "canvas-points");
  assert.equal(grades.gradeRows([], [{ name: "Final", weight_percent: 100 }]).source, "syllabus");
  assert.equal(grades.gradeRows(undefined, []).source, "none");
});

test("what if keeps the Canvas number until a score is changed", () => {
  const rows = [{ weight: 50, earned: 80, fromCanvas: true }, { weight: 50, earned: null }];
  assert.equal(grades.whatIf(rows, 90, { score: 85.5 }).standing, 85.5);
  const edited = [rows[0], { weight: 50, earned: 100, fromCanvas: false }];
  assert.equal(grades.whatIf(edited, 90, { score: 85.5 }).standing, 90);
});

const listed = (...weights) =>
  weights.map((weight, i) => ({ name: `Part ${i}`, weight, earned: null, fromCanvas: false }));

test("a syllabus that lists part of the grade does not claim a target is gone", () => {
  const answer = grades.whatIf(listed(25), 90, null);

  assert.equal(answer.needed, null);
  assert.match(answer.verdict, /lists 25 percent of the grade/);
  assert.match(answer.verdict, /cannot be worked out/);
  assert.doesNotMatch(answer.verdict, /Not reachable|secured|final result/);
});

test("a partial list with everything filled in is not called the final result", () => {
  const rows = [{ name: "Midterm", weight: 25, earned: 80, fromCanvas: false }];
  const answer = grades.whatIf(rows, 90, null);

  assert.equal(answer.needed, null);
  assert.equal(answer.standing, 80);
  assert.match(answer.verdict, /cannot be worked out/);
});

test("weights listed over 100 are not turned into a needed score", () => {
  const answer = grades.whatIf(listed(40, 40, 30), 90, null);

  assert.equal(answer.needed, null);
  assert.match(answer.verdict, /110 percent in total, which may include extra credit/);
});

test("rounded weights that nearly add to 100 still work out", () => {
  const answer = grades.whatIf(listed(33.3, 33.3, 33.3), 90, null);

  assert.ok(Math.abs(answer.needed - 90.09) < 0.01);
  assert.match(answer.verdict, /You need 90\.1 percent/);
});
