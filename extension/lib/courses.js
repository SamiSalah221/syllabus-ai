// The classes this browser knows about: the ones read from Canvas, saved under
// course_<host>_<id>, and the ones a student added by hand.

(function (root) {
  "use strict";

  // Not a real host. It keeps hand added classes apart from every Canvas, both
  // here and in the server namespace.
  const MANUAL_HOST = "added.syllabusai";
  const NEXT_ID_KEY = "addedNextId";
  const ORIGINS_KEY = "canvasOrigins";
  const MAX_CACHED_COURSES = 40;
  // 2: assignment rows carry the local due day, and the name is the course's.
  const RECORD_VERSION = 2;
  const DAY_MS = 86400000;

  // Everything a Canvas page needs, in load order. The manifest and the runtime
  // registration for self hosted schools both have to list exactly these.
  const CONTENT_SCRIPTS = [
    "lib/grades.js",
    "lib/canvas.js",
    "lib/courses.js",
    "lib/markdown.js",
    "content.js",
  ];

  // Version 2.0 read the first breadcrumb, which on real Canvas is the dashboard.
  const isBadName = (name) => !name || /^(my )?dashboard$|^course$/i.test(name.trim());

  // Some schools give Canvas no term dates at all (ASU is one), and then the
  // name is the only thing that says when a course was: "2026 Spring C". Months
  // are rough on purpose. Winter is left out because schools disagree on which
  // year it belongs to.
  const SEASONS = { spring: [0, 5], summer: [4, 8], fall: [7, 12], autumn: [7, 12] };

  function namedTerm(...names) {
    for (const name of names) {
      const text = typeof name === "string" ? name : "";
      const found =
        text.match(/\b(20\d\d)\s*(spring|summer|fall|autumn)\b/i) ||
        text.match(/\b(spring|summer|fall|autumn)\s*(20\d\d)\b/i);
      if (!found) continue;
      const [year, season] = /^\d/.test(found[1]) ? [found[1], found[2]] : [found[2], found[1]];
      const [from, to] = SEASONS[season.toLowerCase()];
      return { start: new Date(Number(year), from, 1).getTime(), end: new Date(Number(year), to, 1).getTime() };
    }
    return null;
  }

  // Whether a Canvas course belongs to the term going on now. Canvas keeps years
  // of courses "active", so dates decide. A month of grace keeps last term in
  // view over a break.
  function isCurrentCourse(course, now = new Date()) {
    const at = (value) => (value ? Date.parse(value) : NaN);
    const today = now.getTime();
    const start = at(course.startsAt);
    const end = at(course.endsAt);

    if (!Number.isNaN(start) && start > today + 45 * DAY_MS) return false;
    if (!Number.isNaN(end)) return end >= today - 30 * DAY_MS;

    const named = namedTerm(course.term, course.name);
    if (named) return named.start <= today + 45 * DAY_MS && named.end >= today - 30 * DAY_MS;

    if (!Number.isNaN(start)) return start >= today - 200 * DAY_MS;

    const created = at(course.createdAt);
    return Number.isNaN(created) || created >= today - 365 * DAY_MS;
  }

  const needsUpgrade = (entry) =>
    !!(entry && entry.syllabusText) && (entry.version || 1) < RECORD_VERSION;

  // Brings a saved course up to date once, without the student noticing: fresh
  // assignment rows, and the saved text and summary sent again, which costs no
  // model call. Returns what to save, or null to try again another day.
  // ingest(body) returns { success, data }.
  async function upgradeRecord({ entry, courseId, client, ingest, name }) {
    let assignments;
    let courseName = entry.courseName;
    try {
      assignments = await client.assignmentRows(courseId);
      if (isBadName(courseName)) courseName = name || (await client.courseName(courseId)) || courseName;
    } catch (err) {
      return null;
    }

    const patch = { assignments, courseName, version: RECORD_VERSION };
    if (!entry.summary) return patch;

    const result = await ingest({
      courseId,
      courseName,
      syllabusText: entry.syllabusText,
      assignments,
      summary: entry.summary,
    });
    if (!result.success) return null;
    return { ...patch, summary: (result.data && result.data.summary) || entry.summary };
  }

  const keyFor = (host, courseId) => `course_${host}_${courseId}`;

  function parseKey(key) {
    const match = /^course_(.+)_(\d+)$/.exec(key);
    return match ? { host: match[1], courseId: Number(match[2]) } : null;
  }

  function listSaved(all) {
    return Object.keys(all)
      .map((key) => ({ key, parsed: parseKey(key), entry: all[key] || {} }))
      .filter((item) => item.parsed)
      .map(({ key, parsed, entry }) => {
        const manual = parsed.host === MANUAL_HOST;
        return {
          key,
          host: parsed.host,
          courseId: parsed.courseId,
          origin: manual ? null : entry.origin || `https://${parsed.host}`,
          // Never missing: the list is sorted and labeled by it.
          name: manual
            ? entry.courseName || "Added class"
            : isBadName(entry.courseName) ? `Course ${parsed.courseId}` : entry.courseName,
          manual,
          read: !!entry.syllabusText,
          extraction: entry.extraction || null,
          missingFileOrigin: entry.missingFileOrigin || null,
          updatedAt: entry.updatedAt || 0,
          // Records from before readAt existed only have updatedAt.
          readAt: entry.syllabusText ? entry.readAt || entry.updatedAt || 0 : 0,
          entry,
        };
      });
  }

  // Saved classes plus the ones Canvas says are active now, so a class that has
  // never been opened still shows.
  // current says whether the class belongs to this term. When its Canvas cannot
  // be asked, what was last known stands, and a class never checked counts as
  // current, so signing out hides nothing.
  function mergeWithActive(saved, activeByOrigin, now = new Date()) {
    const byKey = new Map(
      saved.map((c) => [
        c.key,
        {
          ...c,
          active: false,
          current: c.manual || (!(c.origin in activeByOrigin) && c.entry.current !== false),
          code: "",
          term: "",
          official: null,
        },
      ])
    );

    for (const [origin, courses] of Object.entries(activeByOrigin)) {
      const host = new URL(origin).hostname;
      for (const course of courses) {
        const key = keyFor(host, course.courseId);
        const known = byKey.get(key) || {
          key,
          host,
          courseId: course.courseId,
          manual: false,
          read: false,
          extraction: null,
          missingFileOrigin: null,
          updatedAt: 0,
          readAt: 0,
          entry: {},
        };
        byKey.set(key, {
          ...known,
          origin,
          name: course.name,
          code: course.code,
          term: course.term,
          official: course.official,
          weighted: course.weighted,
          active: true,
          current: isCurrentCourse(course, now),
        });
      }
    }

    return [...byKey.values()].sort(
      (a, b) => Number(b.current) - Number(a.current) || a.name.localeCompare(b.name)
    );
  }

  // Which saved courses to drop to keep storage small. A class added by hand is
  // never one of them: there is nowhere to read it from again.
  function pruneKeys(all, max = MAX_CACHED_COURSES) {
    return listSaved(all)
      .filter((c) => !c.manual)
      .sort((a, b) => b.updatedAt - a.updatedAt)
      .slice(max)
      .map((c) => c.key);
  }

  // Keys that "read them all again" may clear.
  const forgettableKeys = (all) => listSaved(all).filter((c) => !c.manual).map((c) => c.key);

  function originsFrom(all) {
    const origins = new Set(all[ORIGINS_KEY] || []);
    for (const course of listSaved(all)) if (course.origin) origins.add(course.origin);
    return [...origins];
  }

  // storage is chrome.storage.local in its promise form.
  //
  // Every write reads the stored record again and merges only what changed, and
  // only create() and addManual() may make a record. So a request that finishes
  // late cannot bring back a class the student removed or forgot, and a tab left
  // open cannot put old text back.
  function createStore(storage, now = Date.now) {
    const all = () => storage.get(null);

    // One write at a time, so two of them cannot merge into the same old copy.
    let queue = Promise.resolve();
    function inTurn(work) {
      const done = queue.then(work);
      queue = done.catch(() => {});
      return done;
    }

    async function prune() {
      const stale = pruneKeys(await all());
      if (stale.length > 0) await storage.remove(stale);
      return stale;
    }

    async function get(key) {
      return (await storage.get([key]))[key] || null;
    }

    const write = (key, patch, { create = false, touch = true } = {}) =>
      inTurn(async () => {
        const old = await get(key);
        if (!old && !create) return null;
        const entry = { ...old, ...patch };
        if (touch) {
          // Keep the day it was read, which updatedAt is about to stop saying.
          if (old && old.syllabusText && !entry.readAt) entry.readAt = old.updatedAt;
          entry.updatedAt = now();
        }
        await storage.set({ [key]: entry });
        await prune();
        return entry;
      });

    // update and note give back null when the class is gone. note is for facts
    // about a class that should not move it up the list.
    const update = (key, patch) => write(key, patch);
    const note = (key, patch) => write(key, patch, { touch: false });
    const create = (key, patch) => write(key, patch, { create: true });

    async function addManual(name) {
      const clean = String(name || "").trim();
      if (!clean) throw new Error("Give the class a name first.");

      const everything = await all();
      // Ids are never reused, because the server may still hold the old one.
      const used = listSaved(everything).filter((c) => c.manual).map((c) => c.courseId);
      const courseId = Math.max(everything[NEXT_ID_KEY] || 1, ...used.map((id) => id + 1));
      const key = keyFor(MANUAL_HOST, courseId);
      await storage.set({
        [NEXT_ID_KEY]: courseId + 1,
        [key]: { courseName: clean, manual: true, updatedAt: now() },
      });
      return { key, courseId, host: MANUAL_HOST };
    }

    async function manualEntry(key) {
      const parsed = parseKey(key);
      const entry = parsed && parsed.host === MANUAL_HOST ? await get(key) : null;
      if (!entry) throw new Error("Only a class you added yourself can be changed.");
      return entry;
    }

    async function rename(key, name) {
      const clean = String(name || "").trim();
      if (!clean) throw new Error("Give the class a name first.");
      await manualEntry(key);
      return update(key, { courseName: clean });
    }

    async function remove(key) {
      await manualEntry(key);
      await inTurn(() => storage.remove([key]));
    }

    // Drops what was read. A Canvas class that is still active shows again as
    // unread.
    async function forget(key) {
      if (parseKey(key)) await inTurn(() => storage.remove([key]));
    }

    return {
      all,
      get,
      update,
      note,
      create,
      prune,
      addManual,
      rename,
      remove,
      forget,
      saved: async () => listSaved(await all()),
      origins: async () => originsFrom(await all()),
    };
  }

  const api = {
    MANUAL_HOST,
    ORIGINS_KEY,
    MAX_CACHED_COURSES,
    RECORD_VERSION,
    CONTENT_SCRIPTS,
    isBadName,
    isCurrentCourse,
    needsUpgrade,
    upgradeRecord,
    keyFor,
    parseKey,
    listSaved,
    mergeWithActive,
    pruneKeys,
    forgettableKeys,
    originsFrom,
    createStore,
  };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { courses: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
