// What the all classes page works out before it draws anything: short class
// names, colors, weeks and counts. No document is touched here, so all of it
// runs under node.

(function (root) {
  "use strict";

  const DAY_MS = 86400000;
  const COLORS = 10;
  const WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];

  const plural = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;
  const spoken = (count) => (count < WORDS.length ? WORDS[count] : String(count));

  // Days are "YYYY-MM-DD" and compared as UTC midnights, so no zone moves them.
  const dayNumber = (day) => Math.round(Date.parse(`${day}T00:00:00Z`) / DAY_MS);
  const dayString = (number) => new Date(number * DAY_MS).toISOString().slice(0, 10);
  const addDays = (day, days) => dayString(dayNumber(day) + days);
  const weekdayOf = (day) => new Date(`${day}T00:00:00Z`).getUTCDay();
  const mondayOf = (day) => addDays(day, -((weekdayOf(day) + 6) % 7));

  const formatDay = (day, options) =>
    new Intl.DateTimeFormat("en-US", { timeZone: "UTC", ...options }).format(new Date(`${day}T00:00:00Z`));

  // "February 8", with the year only when it is not this one.
  const longDay = (day, today) =>
    formatDay(day, {
      month: "long",
      day: "numeric",
      ...(today && day.slice(0, 4) !== today.slice(0, 4) ? { year: "numeric" } : {}),
    });

  const clock = (value) => new Date(value).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });

  // "today at 8:12 AM", "yesterday at 6:40 PM" or "February 3".
  function when(value, now = new Date()) {
    const date = new Date(value);
    const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const days = Math.round((midnight(date) - midnight(now)) / DAY_MS);
    if (days === 0) return `today at ${clock(date)}`;
    if (days === -1) return `yesterday at ${clock(date)}`;
    if (days === 1) return `tomorrow at ${clock(date)}`;
    const year = date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" };
    return date.toLocaleDateString("en-US", { month: "long", day: "numeric", ...year });
  }

  const CODE = /(?<![A-Za-z])([A-Z]{2,5})[\s_-]?(\d{3}[A-Z]?)(?!\d)/;

  // A short label that sits beside the class color. Canvas course codes range
  // from "CSE 310" to "2026Spring-T-CSE310-12345", and some are missing.
  function shortLabel(course) {
    for (const source of [course.code, course.name]) {
      const match = CODE.exec(source || "");
      if (match) return `${match[1]} ${match[2]}`;
    }
    const text = String(course.code || course.name || "").split(":")[0].trim();
    if (!text) return "Class";
    if (text.length <= 14) return text;
    const cut = text.slice(0, 15);
    const space = cut.lastIndexOf(" ");
    return (space > 5 ? cut.slice(0, space) : text.slice(0, 13)).trim();
  }

  // The name without the code the label already says.
  function restName(name, label) {
    const [head, ...tail] = String(name).split(":");
    const rest = tail.join(":").trim();
    return rest && shortLabel({ name: head }) === label ? rest : name;
  }

  // Two classes can share a code (a lecture and its lab), so the second is numbered.
  function labelsFor(classes) {
    const labels = new Map();
    const seen = new Map();
    for (const course of [...classes].sort((a, b) => a.key.localeCompare(b.key))) {
      const label = shortLabel(course);
      const count = (seen.get(label) || 0) + 1;
      seen.set(label, count);
      labels.set(course.key, count === 1 ? label : `${label} (${count})`);
    }
    return labels;
  }

  // Keeps every color already given out, and gives each new class the least used.
  function assignColors(keys, saved = {}) {
    const colors = { ...saved };
    for (const key of [...keys].sort()) {
      if (key in colors) continue;
      const used = new Array(COLORS).fill(0);
      keys.forEach((other) => {
        if (other in colors) used[colors[other]] += 1;
      });
      colors[key] = used.indexOf(Math.min(...used));
    }
    return colors;
  }

  // Only what the title itself says.
  function kindOf(title) {
    const text = String(title);
    if (/\bno class(es)?\b|\b(spring|fall|winter|thanksgiving) break\b|\bholiday\b/i.test(text)) return "No class";
    if (/\bwithdraw/i.test(text)) return "Deadline";
    if (/\b(midterm|exam)s?\b/i.test(text)) return "Exam";
    return null;
  }

  // A holiday or a withdrawal date is in every syllabus. It is shown once.
  // Coursework is never merged: "Midterm 1" in two classes is two exams.
  function mergeShared(items, classCount) {
    const out = [];
    const seen = new Map();
    for (const item of items) {
      const kind = kindOf(item.title);
      if (item.source !== "syllabus" || (kind !== "No class" && kind !== "Deadline")) {
        out.push({ ...item, keys: [item.courseKey] });
        continue;
      }
      const id = `${item.date}|${item.title.toLowerCase().trim()}`;
      const known = seen.get(id);
      if (known) {
        if (!known.keys.includes(item.courseKey)) known.keys.push(item.courseKey);
        known.all = classCount > 1 && known.keys.length >= classCount;
        continue;
      }
      const merged = { ...item, keys: [item.courseKey], all: false };
      seen.set(id, merged);
      out.push(merged);
    }
    return out;
  }

  const isTurnedIn = (item) => item.status === "done" || item.status === "late";
  // Nothing left to do: handed in, or Canvas has settled it without that.
  const isDone = (item) => isTurnedIn(item) || item.status === "excused" || item.status === "graded";

  const STALE_MS = 5 * 60000;

  // Whether a page that has been sitting open needs loading again.
  const isStale = (loadedAt, loadedDay, now, day) => day !== loadedDay || now - loadedAt > STALE_MS;

  // The week shown is counted from this one. When a new week has begun since it
  // was chosen, the count moves so the same days stay on screen.
  function keptOffset(offset, oldToday, today) {
    if (offset === 0) return 0;
    return offset - Math.round((dayNumber(mondayOf(today)) - dayNumber(mondayOf(oldToday))) / 7);
  }

  // The words under the week title. saved: a Canvas could not be asked, so what
  // was kept is all there is. partial: one class did not answer.
  function headline(left, offset, { saved = false, partial = false } = {}) {
    const from = saved ? " from what was saved" : partial ? " in the classes that could be checked" : "";
    if (left === 0) return `Nothing left to do ${offset === 0 ? "this" : "that"} week${from}.`;
    return `${plural(left, "thing")} left${from}.`;
  }

  // One week spread: two weeks of days, what is after them, and the counts.
  function weekModel(timeline, offset, classCount) {
    const today = timeline.today;
    const start = addDays(mondayOf(today), offset * 7);
    const owed = new Set(timeline.groups.overdue);
    const items = mergeShared(
      timeline.items.map((item) => (owed.has(item) ? { ...item, owed: true } : item)),
      classCount
    );

    const week = (from) =>
      Array.from({ length: 7 }, (_, i) => {
        const date = addDays(from, i);
        return {
          date,
          weekend: i > 4,
          today: date === today,
          items: items.filter((item) => item.date === date),
        };
      });

    const first = week(start);
    const second = week(addDays(start, 7));
    // Looking back must not fill "later" with this week and next: those have
    // their own place, one press away.
    const nextEnd = addDays(mondayOf(today), 14);
    const end = addDays(start, 14) > nextEnd ? addDays(start, 14) : nextEnd;
    const shown = first.flatMap((day) => day.items);
    const overdue = items.filter((item) => item.owed);
    const past = new Set(timeline.groups.past);
    const isPast = (item) =>
      past.has(item) || item.date < today || (item.hasTime && Date.parse(item.at) < Date.now());

    return {
      start,
      laterFrom: end,
      nextStart: addDays(start, 7),
      weeks: [first, second],
      later: items.filter((item) => item.date >= end),
      overdue,
      overdueEarlier: overdue.every((item) => item.date < mondayOf(today)),
      // Still to do: not handed in, not over, and something there is to do.
      left: shown.filter(
        (item) => !item.owed && !isDone(item) && kindOf(item.title) !== "No class" && !isPast(item)
      ).length,
      turnedIn: shown.filter(isTurnedIn).length,
      nextCount: second.reduce((sum, day) => sum + day.items.length, 0),
    };
  }

  function daysLate(item, today) {
    const days = dayNumber(today) - dayNumber(item.date);
    return days <= 0 ? "Due earlier today." : `${plural(days, "day")} late.`;
  }

  // The term name, only when every current Canvas class agrees on one.
  function termName(classes) {
    const names = new Set(
      classes.filter((c) => c.active && c.current).map((c) => (typeof c.term === "string" ? c.term.trim() : ""))
    );
    if (names.size !== 1) return "";
    const [name] = names;
    return /^default term$/i.test(name) ? "" : name;
  }

  const percent = (value) => `${(Math.round(Number(value) * 10) / 10).toFixed(1)}%`;

  // A link is only ever made from a web address.
  const webUrl = (value) => (/^https?:\/\//i.test(value || "") ? value : null);

  const api = {
    COLORS,
    plural,
    spoken,
    addDays,
    mondayOf,
    formatDay,
    longDay,
    clock,
    when,
    shortLabel,
    restName,
    labelsFor,
    assignColors,
    kindOf,
    mergeShared,
    isDone,
    isStale,
    keptOffset,
    headline,
    weekModel,
    daysLate,
    termName,
    percent,
    webUrl,
  };

  root.Dash = Object.assign(root.Dash || {}, { model: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
