// One list of dates across every class, from two sources: Canvas assignments,
// which are exact instants, and the key dates read out of each syllabus, which
// are plain dates.
//
// THE DUPLICATE RULE. A syllabus date is dropped when the same class has a
// Canvas assignment on the same local day, the day before or the day after, and
// their titles name the same thing:
//   1. They carry exactly the same numbers ("Quiz 1" never matches "Quiz 10",
//      and "Midterm" never matches "Midterm 2").
//   2. Their words are the same, after case, punctuation, brackets, filler words
//      and short forms ("HW" is "homework") are evened out; or
//   3. the shorter title is inside the longer one and either
//      a. it is a numbered item and the extra words do not name another kind of
//         thing ("Project 1" matches "Project 1: Shell", not "Project 1 Report"),
//      b. or the only extra word is "exam" after "midterm" or "final".
// When in doubt both are kept: a date shown twice is a nuisance, a date hidden
// is a missed deadline. A day either side is allowed because the server turns a
// Canvas instant into a date in UTC, which lands a day late for an 11:59 PM due
// time in America.

(function (root) {
  "use strict";

  const DAY_MS = 86400000;
  const ALIASES = { hw: "homework", asst: "assignment", assn: "assignment", proj: "project", exams: "exam" };
  const FILLER = new Set(["a", "an", "the", "due", "deadline", "submission", "submit", "is", "on"]);
  const KINDS = new Set([
    "exam", "midterm", "final", "quiz", "homework", "assignment", "project", "lab",
    "paper", "essay", "report", "presentation", "draft", "proposal", "milestone",
    "part", "checkpoint", "makeup", "review", "reflection", "discussion",
  ]);
  const ROMAN = { i: 1, ii: 2, iii: 3, iv: 4, v: 5, vi: 6 };
  const NOTHING_TO_SUBMIT = new Set(["none", "on_paper", "not_graded"]);

  function titleParts(title) {
    const tokens = String(title || "")
      .normalize("NFKC")
      .toLowerCase()
      .replace(/\([^)]*\)|\[[^\]]*\]/g, " ")
      .replace(/([a-z])(\d)/g, "$1 $2")
      .replace(/(\d)([a-z])/g, "$1 $2")
      .split(/[^a-z0-9]+/)
      .filter(Boolean)
      .map((token) => ALIASES[token] || token);

    const numbers = [];
    const words = new Set();
    tokens.forEach((token, index) => {
      if (/^\d+$/.test(token)) numbers.push(Number(token));
      else if (ROMAN[token] && KINDS.has(tokens[index - 1])) numbers.push(ROMAN[token]);
      else if (!FILLER.has(token)) words.add(token);
    });
    numbers.sort((a, b) => a - b);
    return { numbers, words };
  }

  function sameThing(a, b) {
    const left = titleParts(a);
    const right = titleParts(b);
    if (left.numbers.join(",") !== right.numbers.join(",")) return false;

    const [small, large] =
      left.words.size <= right.words.size ? [left.words, right.words] : [right.words, left.words];
    if (small.size === 0) return false;
    if (![...small].every((word) => large.has(word))) return false;

    const extra = [...large].filter((word) => !small.has(word));
    if (extra.length === 0) return true;

    const numbered = left.numbers.length > 0 && [...small].some((word) => KINDS.has(word));
    if (numbered) return !extra.some((word) => KINDS.has(word));

    return extra.length === 1 && extra[0] === "exam" && (small.has("midterm") || small.has("final"));
  }

  // The calendar day an instant falls on for the student. Asking Intl rather
  // than adding an offset is what survives a daylight saving change.
  function localDay(instant, timeZone) {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(instant);
    const get = (type) => parts.find((p) => p.type === type).value;
    return `${get("year")}-${get("month")}-${get("day")}`;
  }

  // Plain dates are compared as UTC midnights, so no time zone can move them.
  const dayNumber = (day) => Math.round(Date.parse(`${day}T00:00:00Z`) / DAY_MS);

  function plainDay(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return null;
    const parsed = Date.parse(`${value}T00:00:00Z`);
    return Number.isNaN(parsed) || new Date(parsed).toISOString().slice(0, 10) !== value ? null : value;
  }

  // Canvas instants only. The syllabus page fallback gives strings like
  // "Mar 11 by 11:59pm", which carry no year and are left out.
  function parseInstant(value) {
    if (!/^\d{4}-\d{2}-\d{2}T/.test(value || "")) return null;
    const instant = new Date(value);
    return Number.isNaN(instant.getTime()) ? null : instant;
  }

  function canvasStatus(assignment, instant, now) {
    const submission = assignment.submission;
    const past = instant.getTime() < now.getTime();

    if (submission) {
      // Neither is something the student handed in, so neither says so.
      if (submission.excused) return "excused";
      if (submission.missing) return "missing";
      if (submission.submitted_at || ["submitted", "pending_review"].includes(submission.workflow_state)) {
        return submission.late ? "late" : "done";
      }
      if (submission.workflow_state === "graded") return "graded";
      const types = assignment.submission_types || [];
      if (past && types.length > 0 && types.every((t) => NOTHING_TO_SUBMIT.has(t))) return "info";
      return "due";
    }
    // A saved copy says nothing about what was handed in.
    return past ? "info" : "due";
  }

  function groupOf(item, today, now, endOfWeek) {
    const day = dayNumber(item.date);
    const past = item.hasTime ? Date.parse(item.at) < now.getTime() : day < dayNumber(today);

    if (past) {
      const owed = item.status === "missing" || item.status === "due";
      return owed ? "overdue" : "past";
    }
    if (day <= endOfWeek) return "thisWeek";
    if (day <= endOfWeek + 7) return "nextWeek";
    return "later";
  }

  // classes: [{ courseKey, courseName, assignments, keyDates }]
  // weekEndsOn: 0 for Sunday, which keeps weekend deadlines in this week.
  function buildTimeline(classes, { now = new Date(), timeZone, weekEndsOn = 0 } = {}) {
    const zone = timeZone || Intl.DateTimeFormat().resolvedOptions().timeZone;
    const today = localDay(now, zone);
    const weekday = new Date(`${today}T00:00:00Z`).getUTCDay();
    const endOfWeek = dayNumber(today) + ((weekEndsOn - weekday + 7) % 7);
    const items = [];

    for (const course of classes) {
      const base = { courseKey: course.courseKey, courseName: course.courseName };
      const fromCanvas = [];

      for (const assignment of course.assignments || []) {
        const instant = parseInstant(assignment && assignment.due_at);
        if (!instant || !assignment.name) continue;
        fromCanvas.push({
          ...base,
          title: assignment.name,
          date: localDay(instant, zone),
          at: instant.toISOString(),
          hasTime: true,
          source: "canvas",
          status: canvasStatus(assignment, instant, now),
          points: assignment.points_possible ?? null,
        });
      }
      items.push(...fromCanvas);

      const seen = new Set();
      for (const entry of course.keyDates || []) {
        const date = plainDay(entry && entry.date);
        if (!date || !entry.title) continue;

        const repeat = `${date}|${entry.title.toLowerCase()}`;
        if (seen.has(repeat)) continue;
        seen.add(repeat);

        const duplicate = fromCanvas.some(
          (c) => Math.abs(dayNumber(c.date) - dayNumber(date)) <= 1 && sameThing(c.title, entry.title)
        );
        if (duplicate) continue;

        items.push({
          ...base,
          title: entry.title,
          date,
          at: null,
          hasTime: false,
          source: "syllabus",
          status: "info",
          points: null,
        });
      }
    }

    // By day, then timed work in time order, then whole day entries.
    items.sort(
      (a, b) =>
        a.date.localeCompare(b.date) ||
        // localeCompare would put a stand in character before the digits.
        Number(b.hasTime) - Number(a.hasTime) ||
        (a.at || "").localeCompare(b.at || "") ||
        a.courseName.localeCompare(b.courseName) ||
        a.title.localeCompare(b.title)
    );

    const groups = { overdue: [], thisWeek: [], nextWeek: [], later: [], past: [] };
    for (const item of items) groups[groupOf(item, today, now, endOfWeek)].push(item);

    return { items, groups, today };
  }

  const api = { buildTimeline, sameThing, localDay };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { timeline: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
