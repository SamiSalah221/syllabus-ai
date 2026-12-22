// Everything the "all my classes" page does, with no markup in it. The page
// renders what load() returns and calls the rest from its buttons.
//
// Grades live in the objects returned here and nowhere else: they are fetched
// when the page loads and are never written to storage or sent to the server.

(function (root) {
  "use strict";

  const lib =
    typeof module !== "undefined" && module.exports
      ? {
          canvas: require("./canvas.js"),
          courses: require("./courses.js"),
          grades: require("./grades.js"),
          net: require("./net.js"),
          readall: require("./readall.js"),
          timeline: require("./timeline.js"),
        }
      : root.SyllabusAI;

  const AT_ONCE = 4;
  const CHAT_PORT = "syllabusai-chat";
  // The server takes this many classes in one question.
  const MAX_CHAT_COURSES = 15;

  async function inBatches(items, work) {
    for (let i = 0; i < items.length; i += AT_ONCE) {
      await Promise.all(items.slice(i, i + AT_ONCE).map(work));
    }
  }

  function createPage({ chrome, fetch, parseHtml, now = () => new Date(), timeZone }) {
    const store = lib.courses.createStore(chrome.storage.local, () => now().getTime());
    const clients = new Map();
    let classes = [];
    let showOlder = false;
    let job = null; // the one run collecting dates and grading

    // Older terms are listed but left out of dates, reading and questions unless
    // the student asks for them.
    const shown = (course) => course.current || showOlder;

    function clientFor(origin) {
      if (!clients.has(origin)) {
        clients.set(
          origin,
          lib.canvas.createClient({ origin, fetch, parseHtml, credentials: "include", timeZone })
        );
      }
      return clients.get(origin);
    }

    function send(message) {
      return new Promise((resolve) => {
        chrome.runtime.sendMessage(message, (response) => {
          resolve(response || { success: false, code: "no_response", error: "SyllabusAI did not answer. Try again." });
        });
      });
    }

    const find = (key) => classes.find((c) => c.key === key);

    async function load({ includeOlder = false } = {}) {
      showOlder = includeOlder;
      const all = await store.all();
      const problems = [];
      const active = {};

      for (const origin of lib.courses.originsFrom(all)) {
        try {
          active[origin] = await clientFor(origin).activeCourses();
        } catch (err) {
          problems.push({ origin, code: err.code || "failed", message: err.message });
        }
      }

      // Built aside and swapped in whole: a run starting meanwhile must not
      // replace the objects the groups are about to be put on.
      const list = lib.courses.mergeWithActive(lib.courses.listSaved(all), active, now());

      // Remembered for the day Canvas cannot be asked.
      for (const course of list) {
        if (!course.manual && course.origin in active && course.key in all && all[course.key].current !== course.current) {
          await store.note(course.key, { current: course.current });
        }
      }

      const live = new Map();
      await inBatches(list.filter((c) => c.active && shown(c)), async (course) => {
        const client = clientFor(course.origin);
        const [assignments, groups] = await Promise.allSettled([
          client.assignmentsWithSubmissions(course.courseId),
          client.assignmentGroups(course.courseId),
        ]);
        if (assignments.status === "fulfilled") live.set(course.key, assignments.value);
        if (groups.status === "fulfilled") course.groups = groups.value;
        const failed = [assignments, groups].find((r) => r.status === "rejected");
        if (failed) course.problem = { code: failed.reason.code || "failed", message: failed.reason.message };
      });
      classes = list;

      const timeline = lib.timeline.buildTimeline(
        classes.filter(shown).map((c) => ({
          courseKey: c.key,
          courseName: c.name,
          assignments: live.get(c.key) || c.entry.assignments,
          keyDates: c.entry.summary && c.entry.summary.key_dates,
        })),
        { now: now(), timeZone }
      );

      return {
        classes: classes.map(({ entry, groups, ...c }) => ({
          ...c,
          summary: entry.summary || null,
          factsPending: entry.extraction === "deferred_busy",
          grades: lib.grades.gradeRows(groups, entry.summary && entry.summary.grading, { weighted: c.weighted }),
        })),
        timeline,
        problems,
        origins: lib.courses.originsFrom(all),
      };
    }

    // Classes "read every class" would open: never read, or read without their
    // dates or without their attached file.
    function unread() {
      return classes.filter(
        (c) =>
          c.active &&
          c.current &&
          (!c.read ||
            c.missingFileOrigin ||
            ((c.extraction || "").startsWith("deferred") && c.extraction !== "deferred_busy"))
      );
    }

    async function download(url) {
      const result = await send({ type: "FETCH_FILE", url });
      if (result.success) return result.data.base64;
      const error = new Error(result.error);
      if (result.code === "file_host_permission") error.origin = result.origin;
      throw error;
    }

    // The panel or another tab may have read classes since this page loaded.
    async function refreshSaved() {
      const saved = new Map((await store.saved()).map((c) => [c.key, c]));
      classes = classes.map((c) => {
        const fresh = saved.get(c.key);
        return fresh
          ? { ...c, read: fresh.read, readAt: fresh.readAt, extraction: fresh.extraction, missingFileOrigin: fresh.missingFileOrigin, entry: fresh.entry }
          : { ...c, read: false, readAt: 0, extraction: null, missingFileOrigin: null, entry: {} };
      });
    }

    // Records from an earlier version are brought up to date, see
    // lib/courses.js. Returns how many changed, so the page can load again.
    async function upgradeRecords() {
      const old = classes.filter((c) => !c.manual && shown(c) && lib.courses.needsUpgrade(c.entry));
      if (old.length === 0) return 0;
      if (!(await send({ type: "WAKE" })).success) return 0;

      let changed = 0;
      for (const course of old) {
        const patch = await lib.courses.upgradeRecord({
          entry: course.entry,
          courseId: course.courseId,
          client: clientFor(course.origin),
          name: course.active ? course.name : null,
          ingest: (body) => send({ type: "INGEST", ...body, canvasHost: course.host }),
        });
        if (patch && (await store.update(course.key, patch))) changed += 1;
      }
      await refreshSaved();
      return changed;
    }

    // Returns null when the class went away while it was being read. create is
    // for the two places a class is read for the first time.
    async function saveRead(key, result, text, extra, { create = false } = {}) {
      return (create ? store.create : store.update)(key, {
        readAt: now().getTime(),
        version: lib.courses.RECORD_VERSION,
        syllabusText: text,
        summary: (result.data && result.data.summary) || null,
        extraction: (result.data && result.data.extraction) || null,
        factsRetryAt:
          result.data && result.data.extraction === "deferred_busy"
            ? now().getTime() + (result.data.retry_after || 0) * 1000
            : null,
        ...extra,
      });
    }

    // Sends a class that is already read once more, for its dates and grading.
    // The saved text is enough, so Canvas does not need to be asked again.
    async function factsAgain(key, identity, entry) {
      const again = await send({
        type: "INGEST",
        ...identity,
        syllabusText: entry.syllabusText,
        assignments: entry.assignments,
      });
      if (again.success && !(await saveRead(key, again, entry.syllabusText, {}))) return { outcome: "removed" };
      return lib.readall.ingestOutcome(again, { now: now() });
    }

    // Classes indexed but still waiting for their dates and grading. This is
    // read from storage, so closing the page loses nothing.
    async function pendingFacts() {
      const hidden = new Set(classes.filter((c) => !shown(c)).map((c) => c.key));
      return (await store.saved()).filter(
        (c) => c.read && c.extraction === "deferred_busy" && !hidden.has(c.key)
      );
    }

    function startJob() {
      const own = { controller: new AbortController(), listeners: new Set(), last: null, more: false };
      const { signal } = own.controller;
      const tell = (event) => {
        own.last = event;
        own.listeners.forEach((listen) => listen(event));
      };
      const finished = (stoppedBy = null, resetsAt = null, results = []) => ({ results, stoppedBy, resetsAt });

      async function work() {
        const results = [];
        const tried = new Set();
        let awake = false;
        for (;;) {
          // Classes can start waiting while this runs, so look again.
          own.more = false;
          const waiting = (await pendingFacts()).filter((c) => !tried.has(c.key));
          if (waiting.length === 0) {
            if (own.more) continue;
            return finished(null, null, results);
          }
          if (!awake && !(await send({ type: "WAKE" })).success) return finished("offline", null, results);
          awake = true;
          waiting.forEach((c) => tried.add(c.key));
          const run = await lib.readall.collectFacts({
            courses: waiting.map((c) => ({ ...c, retryAt: c.entry.factsRetryAt })),
            now: () => now().getTime(),
            signal,
            onProgress: tell,
            factsFor: async (course) => {
              const entry = await store.get(course.key);
              if (!entry) return { outcome: "removed" };
              const identity = { courseId: course.courseId, courseName: entry.courseName, canvasHost: course.host };
              return factsAgain(course.key, identity, entry);
            },
          });
          results.push(...run.results);
          if (run.stoppedBy) return finished(run.stoppedBy, run.resetsAt, results);
        }
      }

      // Cancelling answers every caller at once. A request already sent is left
      // to finish by itself.
      const cancelled = new Promise((resolve) => {
        signal.addEventListener("abort", () => resolve(finished("cancelled")));
      });
      own.promise = Promise.race([work(), cancelled]).finally(() => {
        if (job === own) job = null;
      });
      return own;
    }

    // One run at a time: the page calls this on opening and after reading. A
    // later caller joins the run in progress, hears its progress and can cancel
    // it.
    function collectFacts({ signal, onProgress } = {}) {
      if (!job || job.controller.signal.aborted) job = startJob();
      const own = job;
      own.more = true;
      if (onProgress) {
        own.listeners.add(onProgress);
        if (own.last) onProgress(own.last);
      }
      const abort = () => own.controller.abort();
      if (signal) {
        if (signal.aborted) abort();
        else signal.addEventListener("abort", abort);
      }
      return own.promise.finally(() => {
        own.listeners.delete(onProgress);
        if (signal) signal.removeEventListener("abort", abort);
      });
    }

    async function readClass(key, { deep = false, signal } = {}) {
      const course = find(key);
      if (!course || course.manual) {
        return { outcome: "failed", message: "That class cannot be read from Canvas." };
      }
      const before = await store.get(key);
      const entry = before || {};
      const identity = {
        courseId: course.courseId,
        courseName: course.name,
        canvasHost: course.host,
      };

      // Only the dates are missing.
      if (!deep && entry.syllabusText && !entry.missingFileOrigin && (entry.extraction || "").startsWith("deferred")) {
        return factsAgain(key, identity, entry);
      }

      const read = await clientFor(course.origin).readCourse(course.courseId, { deep, download });
      if (signal && signal.aborted) return { outcome: "not_started" };

      const { syllabusText, assignments, files, fileProblem, needsOrigin } = read;
      if (!syllabusText && files.length === 0) {
        if (needsOrigin) return { outcome: "needs_permission", origin: needsOrigin, message: fileProblem };
        return fileProblem
          ? { outcome: "failed", message: fileProblem }
          : { outcome: "no_syllabus" };
      }

      const result = await send(
        files.length > 0
          ? { type: "INGEST_FILES", ...identity, pdfList: files, pageText: syllabusText, assignments }
          : { type: "INGEST", ...identity, syllabusText, assignments, summary: entry.summary }
      );

      if (result.success) {
        // A class that was saved when this began and is gone now was forgotten.
        // For a file course the text to keep is what the server read out of the
        // file, never the page, which may be one sentence and a link.
        const saved = await saveRead(
          key,
          result,
          files.length > 0 ? result.data.text || "" : syllabusText,
          { courseName: course.name, origin: course.origin, assignments, missingFileOrigin: needsOrigin, current: course.current },
          { create: !before }
        );
        if (!saved) return { outcome: "removed" };
      }

      return lib.readall.ingestOutcome(result, {
        fileProblem,
        needsOrigin,
        filesRead: files.length,
        now: now(),
      });
    }

    async function readEveryClass({ signal, onProgress, continueWithoutDates } = {}) {
      await refreshSaved();
      const courses = unread();
      if (courses.length === 0) {
        const facts = await collectFacts({ signal, onProgress });
        return { results: [], stoppedBy: facts.stoppedBy, resetsAt: facts.resetsAt, facts: facts.results };
      }

      // A sleeping server takes half a minute to wake, and saying so beats
      // looking broken.
      if (onProgress) onProgress({ type: "waking", total: courses.length });
      const awake = await send({ type: "WAKE" });
      if (!awake.success) return { results: [], stoppedBy: "offline", resetsAt: null, message: awake.error };

      // Every class is indexed first, so questions work, and only then are the
      // dates and grading the model was too busy for collected.
      const run = await lib.readall.readEvery({
        courses,
        readOne: (course, abort) => readClass(course.key, { signal: abort }),
        signal,
        onProgress,
        continueWithoutDates,
      });
      if (run.stoppedBy) return run;

      const facts = await collectFacts({ signal, onProgress });
      return { ...run, stoppedBy: facts.stoppedBy, resetsAt: facts.resetsAt, facts: facts.results };
    }

    // Events: sources, token, reingested, waiting, skipped, then done or error.
    async function ask({ question, sessionId, onEvent, signal }) {
      const hidden = new Set(classes.filter((c) => !shown(c)).map((c) => c.key));
      const all = (await store.saved())
        .filter((c) => c.read && !hidden.has(c.key))
        .sort((a, b) => b.updatedAt - a.updatedAt);
      const readable = all.slice(0, MAX_CHAT_COURSES);
      if (all.length > readable.length) {
        onEvent({ type: "limited", courses: all.slice(MAX_CHAT_COURSES).map((c) => ({ course_name: c.name })) });
      }
      if (readable.length === 0) {
        onEvent({ type: "error", code: "no_course_data", error: "No class has been read yet. Read your classes first, then ask again." });
        return;
      }

      const awake = await send({ type: "WAKE" });
      if (!awake.success) {
        onEvent({ type: "error", code: "offline", error: awake.error });
        return;
      }

      await new Promise((resolve) => {
        const port = chrome.runtime.connect({ name: CHAT_PORT });
        let finished = false;
        const finish = () => {
          if (finished) return;
          finished = true;
          port.disconnect();
          resolve();
        };

        port.onMessage.addListener((message) => {
          onEvent(message);
          if (message.type === "done" || message.type === "error") finish();
        });
        port.onDisconnect.addListener(() => {
          if (!finished) onEvent({ type: "error", code: "interrupted", error: "The answer was cut off. Ask again." });
          finished = true;
          resolve();
        });
        if (signal) signal.addEventListener("abort", finish);

        port.postMessage({
          type: "CHAT_ALL_STREAM",
          question,
          sessionId,
          courses: readable.map((c) => ({
            course_id: c.courseId,
            canvas_host: c.host,
            course_name: c.name,
          })),
        });
      });
    }

    // source is { file } (a File or Blob) or { text }.
    async function ingestManual(key, source) {
      const parsed = lib.courses.parseKey(key);
      const entry = await store.get(key);
      if (!parsed || parsed.host !== lib.courses.MANUAL_HOST || !entry) {
        return { outcome: "failed", message: "Add the class first, then add its syllabus." };
      }

      const identity = { courseId: parsed.courseId, courseName: entry.courseName, canvasHost: parsed.host };
      let message;
      if (source.file) {
        const bytes = new Uint8Array(await source.file.arrayBuffer());
        const header = String.fromCharCode.apply(null, bytes.subarray(0, 5));
        if (header !== "%PDF-" && header.slice(0, 2) !== "PK") {
          return { outcome: "failed", message: "That file is not a PDF or a Word document. Choose a .pdf or .docx file, or paste the text." };
        }
        message = { type: "INGEST_FILES", ...identity, pdfList: [lib.canvas.toBase64(bytes)], pageText: "", assignments: [] };
      } else {
        const text = String(source.text || "").trim();
        if (!text) return { outcome: "failed", message: "Paste the syllabus text first." };
        message = { type: "INGEST", ...identity, syllabusText: text, assignments: [] };
      }

      const awake = await send({ type: "WAKE" });
      if (!awake.success) return { outcome: "failed", code: "offline", message: awake.error };

      const result = await send(message);
      if (result.success) {
        const saved = await saveRead(key, result, source.file ? result.data.text || "" : message.syllabusText, { manual: true });
        if (!saved) return { outcome: "removed" };
      }
      return lib.readall.ingestOutcome(result, { filesRead: source.file ? 1 : 0, now: now() });
    }

    // Must be called straight from a click: Chrome refuses a permission request
    // that is not tied to something the student just did, so nothing may be
    // awaited before it.
    function grantOrigin(origin) {
      return chrome.permissions.request({ origins: [lib.net.originPattern(origin)] });
    }

    return {
      load,
      unread,
      upgradeRecords,
      pendingFacts,
      collectFacts,
      readClass,
      readEveryClass,
      ask,
      ingestManual,
      grantOrigin,
      whatIf: lib.grades.whatIf,
      addClass: store.addManual,
      renameClass: store.rename,
      removeClass: store.remove,
      forgetClass: store.forget,
    };
  }

  const api = { createPage };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { page: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
