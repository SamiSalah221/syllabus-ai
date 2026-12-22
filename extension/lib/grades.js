// Grade arithmetic, kept apart from the DOM so it can be tested.
//
// This is the same maths as src/grades.py, in the language it actually ships
// in. It runs with no server at all: it works offline, and it keeps working on
// a day the questions have run out. Nothing is clamped. Needing 104 percent on
// the final is the honest answer that a target is gone, and needing less than
// zero means it is already safe.
//
// The hard lesson lives in normaliseRows. A real Canvas course (CSE 330, spring
// 2026) reports assignment group weights adding up to 231.8 percent, because the
// instructor left five placeholder groups at 20 percent each with nothing in
// them. Code that assumes weights sum to 100 told a student they had "124.8
// percent still to play for", which is not a thing. Canvas ignores groups with
// no assignments and divides by the weight actually in play, and so does this.

(function (root) {
  "use strict";

  // Canvas lets an instructor drop the lowest scores in a group. Ignoring that
  // makes the panel disagree with the grade Canvas shows, on exactly the courses
  // where a student is most likely to be checking.
  function applyDropRules(scores, rules) {
    if (!rules || !scores.length) return scores;

    const dropLowest = Number(rules.drop_lowest) || 0;
    const dropHighest = Number(rules.drop_highest) || 0;
    if (!dropLowest && !dropHighest) return scores;

    const neverDrop = new Set((rules.never_drop || []).map(String));
    const droppable = scores.filter((s) => !neverDrop.has(String(s.id)));
    const kept = scores.filter((s) => neverDrop.has(String(s.id)));

    // By share of the assignment's own points, which is what "lowest" means
    // when the assignments in a group are worth different amounts.
    droppable.sort((a, b) => a.earned / a.possible - b.earned / b.possible);

    const from = Math.min(dropLowest, droppable.length);
    const to = Math.max(from, droppable.length - dropHighest);
    return kept.concat(droppable.slice(from, to));
  }

  // One Canvas assignment group turned into what the panel needs, counting only
  // work that has actually been marked. Treating an ungraded assignment as a
  // zero would tell a student in week three that they are failing.
  function summariseGroup(group) {
    const assignments = group.assignments || [];
    const scored = [];

    assignments.forEach((a) => {
      const submission = a.submission;
      const points = Number(a.points_possible);
      if (!submission || submission.score === null || submission.score === undefined) return;
      if (!points) return;
      scored.push({ id: a.id, earned: Number(submission.score), possible: points });
    });

    const counted = applyDropRules(scored, group.rules);
    const earned = counted.reduce((sum, s) => sum + s.earned, 0);
    const possible = counted.reduce((sum, s) => sum + s.possible, 0);

    return {
      name: group.name,
      weight: Number(group.group_weight) || 0,
      earnedPercent: possible > 0 ? (earned / possible) * 100 : null,
      graded: counted.length,
      total: assignments.length,
      dropped: scored.length - counted.length,
      points: { earned, possible },
    };
  }

  // Rows the calculator can trust: placeholder groups gone, weights scaled to
  // the total actually in play. rawWeight is kept so the panel can show what
  // Canvas said rather than a number the student cannot find anywhere.
  function normaliseRows(rows) {
    const inPlay = rows.filter((r) => r.weight > 0 && r.total > 0);
    const source = inPlay.length ? inPlay : rows.filter((r) => r.weight > 0);

    // Two totals, and telling a student the wrong one is worse than telling
    // them neither. listedTotal is what Canvas prints in its sidebar, every
    // category included. rawTotal is what is actually being divided by.
    const listedTotal = rows.reduce((sum, r) => sum + (r.weight > 0 ? r.weight : 0), 0);
    const rawTotal = source.reduce((sum, r) => sum + r.weight, 0);
    if (rawTotal <= 0) return { rows: [], rawTotal: 0, listedTotal, scaled: false };

    const scaled = Math.abs(listedTotal - 100) > 0.05 || Math.abs(rawTotal - 100) > 0.05;
    return {
      rows: source.map((r) => ({ ...r, rawWeight: r.weight, weight: (r.weight / rawTotal) * 100 })),
      rawTotal,
      listedTotal,
      scaled,
    };
  }

  // Canvas rows add up to 100 because normaliseRows sees to it. Rows read out of
  // a syllabus are left exactly as listed: when they fall short, the rest of the
  // grade is unknown, and when they run over, some of it may be extra credit.
  // Either way the score needed cannot be worked out, so it is not guessed. The
  // tolerance covers rounding, as in three thirds listed at 33.3 each.
  const ROUNDING = 1;
  const listedShare = (rows) => rows.reduce((sum, r) => sum + (Number(r.weight) || 0), 0);
  const addsUp = (rows) => Math.abs(listedShare(rows) - 100) <= ROUNDING;

  // Everything below apart from that assumes the rows add up to 100.
  function currentGrade(rows) {
    const graded = rows.filter((r) => r.earnedPercent !== null && r.earnedPercent !== undefined);
    const weight = graded.reduce((sum, r) => sum + r.weight, 0);
    if (weight <= 0) return null;
    return graded.reduce((sum, r) => sum + r.earnedPercent * r.weight, 0) / weight;
  }

  function pointsLockedIn(rows) {
    return rows
      .filter((r) => r.earnedPercent !== null && r.earnedPercent !== undefined)
      .reduce((sum, r) => sum + (r.earnedPercent * r.weight) / 100, 0);
  }

  function remainingWeight(rows) {
    return rows
      .filter((r) => r.earnedPercent === null || r.earnedPercent === undefined)
      .reduce((sum, r) => sum + r.weight, 0);
  }

  function neededScore(rows, target) {
    const remaining = remainingWeight(rows);
    if (!addsUp(rows) || remaining <= 0) return null;
    return ((target - pointsLockedIn(rows)) * 100) / remaining;
  }

  function verdictFor(rows, target) {
    if (rows.length > 0 && !addsUp(rows)) {
      const share = Math.round(listedShare(rows) * 10) / 10;
      return share < 100
        ? `The syllabus lists ${share} percent of the grade. The rest is not listed, so the score you need cannot be worked out.`
        : `The syllabus lists ${share} percent in total, which may include extra credit, so the score you need cannot be worked out.`;
    }
    const required = neededScore(rows, target);
    if (required === null) return "Everything is graded, so this is your final result.";
    if (required <= 0) return "Already secured, even with a zero on everything left.";
    if (required > 100) return "Not reachable with the remaining work alone.";
    return `You need ${required.toFixed(1)} percent on average across what is left.`;
  }

  const round1 = (value) => Math.round(value * 10) / 10;

  // The rows a calculator shows, from the best source there is: Canvas weights,
  // then Canvas points, then the grading table read out of the syllabus. Takes
  // the assignment groups exactly as Canvas returns them.
  function gradeRows(groups, syllabusGrading) {
    const summaries = (groups || []).map(summariseGroup);
    const fromCanvas = (g) => ({
      earned: g.earnedPercent === null ? null : round1(g.earnedPercent),
      fromCanvas: g.earnedPercent !== null,
      graded: g.graded,
      total: g.total,
    });

    const normalised = normaliseRows(summaries);
    if (normalised.rows.length > 0) {
      return {
        source: "canvas",
        weightsScaled: normalised.scaled ? normalised.listedTotal : null,
        rows: normalised.rows.map((g) => ({
          name: g.name,
          weight: g.weight,
          rawWeight: g.rawWeight,
          dropped: g.dropped,
          ...fromCanvas(g),
        })),
      };
    }

    // Points based course: no category weights to work with, so treat every
    // group as its share of the total points available.
    const totalPossible = summaries.reduce((sum, g) => sum + g.points.possible, 0);
    if (totalPossible > 0) {
      return {
        source: "canvas-points",
        weightsScaled: null,
        rows: summaries
          .filter((g) => g.points.possible > 0)
          .map((g) => ({
            name: g.name,
            weight: round1((g.points.possible / totalPossible) * 100),
            ...fromCanvas(g),
          })),
      };
    }

    const grading = syllabusGrading || [];
    return {
      source: grading.length > 0 ? "syllabus" : "none",
      weightsScaled: null,
      rows: grading.map((c) => ({ name: c.name, weight: c.weight_percent, earned: null, fromCanvas: false })),
    };
  }

  // What the calculator says about a set of rows, whose earned scores may have
  // been changed by hand. Canvas applies rules this cannot see (excused work,
  // extra credit), so while nothing is edited its number is the standing.
  function whatIf(rows, target, official) {
    const forMaths = rows.map((r) => ({ ...r, earnedPercent: r.earned }));
    const edited = rows.some((r) => r.earned !== null && !r.fromCanvas);
    const computed = currentGrade(forMaths);
    return {
      edited,
      standing: official && !edited ? official.score : computed,
      lockedIn: pointsLockedIn(forMaths),
      remaining: remainingWeight(forMaths),
      needed: neededScore(forMaths, target),
      verdict: verdictFor(forMaths, target),
    };
  }

  const api = {
    gradeRows,
    whatIf,
    applyDropRules,
    summariseGroup,
    normaliseRows,
    currentGrade,
    pointsLockedIn,
    remainingWeight,
    neededScore,
    verdictFor,
    listedShare,
    addsUp,
  };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { grades: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
