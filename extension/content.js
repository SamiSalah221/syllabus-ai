(function () {
  "use strict";

  // Prevent double injection
  if (document.getElementById("syllabusai-root")) return;

  // On a site the student enabled by hand, the URL shape alone is not evidence:
  // plenty of sites have a /courses/123 page and none of them are Canvas. Look
  // for something Canvas actually puts on the page before injecting anything.
  function looksLikeCanvas() {
    return !!(
      document.getElementById("application") ||
      document.getElementById("course_syllabus") ||
      document.querySelector('meta[name="csrf-param"]') ||
      document.querySelector('link[href*="instructure"]') ||
      document.body.className.includes("context-course")
    );
  }

  if (!looksLikeCanvas()) return;

  // --- Utility functions ---

  function getCourseIdFromUrl() {
    const match = window.location.pathname.match(/\/courses\/(\d+)/);
    return match ? match[1] : null;
  }

  // Reading Canvas is shared with the all classes page: see lib/canvas.js.
  const canvas = globalThis.SyllabusAI.canvas.createClient({
    origin: window.location.origin,
    fetch: (url, options) => fetch(url, options),
    parseHtml: (html) => new DOMParser().parseFromString(html, "text/html"),
  });
  const courses = globalThis.SyllabusAI.courses;
  const markdown = globalThis.SyllabusAI.markdown;

  // --- Grades, straight from Canvas ---
  //
  // The calculator used to ask the student to type in every score they had
  // already been given. Canvas knows all of it, and knows it exactly, so asking
  // was busywork on top of an opportunity to typo.
  //
  // None of this ever leaves the browser. Scores are not sent to the SyllabusAI
  // server, are not part of an ingestion, and are not needed to answer a
  // question: the arithmetic runs here.

  // Why the grades could not be read, when they could not be. Swallowing this
  // was a mistake: the panel quietly fell back to asking the student to type
  // everything in, which looks identical to the feature not existing.
  let gradeProblem = null;

  async function fetchCanvasGrades(courseId) {
    gradeProblem = null;

    const [groups, enrollment, weighted] = await Promise.all([
      fetchAssignmentGroups(courseId),
      fetchCurrentScore(courseId),
      // Without the setting the groups are taken at their word, as before.
      canvas.weighted(courseId).catch(() => undefined),
    ]);

    return { groups, official: enrollment, weighted };
  }

  function noteGradeProblem(where, err) {
    const detail = err && err.message ? err.message : String(err);
    gradeProblem = `${where}: ${detail}`;
    console.warn("[SyllabusAI] could not read grades from Canvas", where, err);
  }

  // Assignment groups are the real grading categories, and when a course uses
  // weighted grading they carry the weights the instructor actually set. That
  // beats a weight a model read out of a sentence, for the same reason a due
  // date off the assignment record beats one read out of prose.
  async function fetchAssignmentGroups(courseId) {
    try {
      const groups = await canvas.assignmentGroups(courseId);
      if (groups.length === 0) {
        noteGradeProblem("assignment_groups", new Error("no assignment groups"));
      }
      return groups;
    } catch (err) {
      noteGradeProblem("assignment_groups", err);
      return [];
    }
  }

  async function fetchCurrentScore(courseId) {
    try {
      return await canvas.currentScore(courseId);
    } catch (err) {
      noteGradeProblem("enrollments", err);
      return null;
    }
  }

  async function fetchFileAsBase64(url) {
    // Canvas redirects a file download to its own file service on another
    // domain, and a content script is subject to the same origin policy just
    // like the page around it, host permissions or not. So this asks the
    // service worker, which is not. The direct attempt stays first because it
    // works on instances that serve the bytes without a redirect, and it saves
    // a round trip when it does.
    try {
      return (await canvas.fetchDocument(url)).base64;
    } catch (err) {
      const viaWorker = await sendToBackground({ type: "FETCH_FILE", url });
      if (viaWorker.success) return viaWorker.data.base64;
      const failure = new Error(viaWorker.error || err.message);
      if (viaWorker.code === "file_host_permission") failure.origin = viaWorker.origin;
      throw failure;
    }
  }

  // --- Service worker communication ---

  function sendToBackground(message) {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage(message, (response) => {
        resolve(response || { success: false, error: "No response" });
      });
    });
  }

  async function apiChat(courseId, question, sessionId) {
    return sendToBackground({
      type: "CHAT",
      courseId: parseInt(courseId),
      question,
      sessionId,
      canvasHost: window.location.hostname,
      // Sent so the worker can rebuild a course the server has forgotten
      // without asking the student to do anything.
      syllabusText: cached.syllabusText,
      courseName: cached.courseName || courseName,
      assignments: cached.assignments,
      summary: cached.summary,
    });
  }

  // Streams an answer over a long-lived port, invoking onToken as text arrives.
  // Resolves with the sources, or rejects so the caller can fall back to apiChat.
  function apiChatStream(courseId, question, sessionId, onToken, onSources, onBusy) {
    return new Promise((resolve, reject) => {
      let port;
      try {
        port = chrome.runtime.connect({ name: "syllabusai-chat" });
      } catch (err) {
        reject(err);
        return;
      }

      let receivedAnything = false;
      let sources = [];

      port.onMessage.addListener((msg) => {
        if (msg.type === "sources") {
          sources = msg.sources || [];
          onSources(sources);
        } else if (msg.type === "token") {
          receivedAnything = true;
          onToken(msg.content);
        } else if (msg.type === "busy") {
          onBusy(msg.seconds);
        } else if (msg.type === "reingested") {
          // The server had forgotten this course and rebuilt it from our copy.
          if (msg.summary) saveCache({ summary: msg.summary });
        } else if (msg.type === "done") {
          port.disconnect();
          receivedAnything ? resolve(sources) : reject(new Error("empty stream"));
        } else if (msg.type === "error") {
          port.disconnect();
          const failure = new Error(msg.error || "stream failed");
          failure.code = msg.code;
          failure.retryAt = msg.retryAt;
          failure.retryAfter = msg.retryAfter;
          reject(failure);
        }
      });

      port.onDisconnect.addListener(() => {
        if (!receivedAnything) reject(new Error("port closed"));
      });

      port.postMessage({
        type: "CHAT_STREAM",
        courseId: parseInt(courseId),
        question,
        sessionId,
        canvasHost: window.location.hostname,
        syllabusText: cached.syllabusText,
        courseName: cached.courseName || courseName,
        assignments: cached.assignments,
        summary: cached.summary,
      });
    });
  }

  async function apiIngest(courseId, courseName, syllabusText, assignments, summary) {
    return sendToBackground({
      type: "INGEST",
      courseId: parseInt(courseId),
      courseName,
      syllabusText,
      assignments,
      summary,
      canvasHost: window.location.hostname,
    });
  }

  async function apiIngestFiles(courseId, courseName, pdfList, pageText, assignments) {
    return sendToBackground({
      type: "INGEST_FILES",
      courseId: parseInt(courseId),
      courseName,
      pdfList,
      pageText,
      assignments,
      canvasHost: window.location.hostname,
    });
  }

  async function apiSummary(courseId) {
    return sendToBackground({
      type: "SUMMARY",
      courseId: parseInt(courseId),
      canvasHost: window.location.hostname,
    });
  }

  async function apiCalendarFile(courseId) {
    return sendToBackground({
      type: "CALENDAR_FILE",
      courseId: parseInt(courseId),
      canvasHost: window.location.hostname,
    });
  }

  // --- Chat widget ---

  const courseId = getCourseIdFromUrl();
  if (!courseId) return; // Not on a course page

  // Replaced by the name the API gives, before anything is sent.
  let courseName = globalThis.SyllabusAI.canvas.nameFromPage(document, courseId);
  let nameReady = Promise.resolve();
  const sessionId = `canvas-${courseId}-${Date.now()}`;
  let isOpen = false;
  let isIngested = false;
  let isIngesting = false;
  let quotaBlock = null;
  // Questions asked while the syllabus was still being read.
  let waitingQuestions = [];

  // What this browser knows about the course: the syllabus it scraped and the
  // facts the server extracted from it. This is the copy of record. The server
  // scales to zero and throws its index away, so keeping the source here is what
  // makes that invisible, and it means the dates and the grade calculator still
  // work when the server cannot be reached at all.
  const CACHE_KEY = `course_${window.location.hostname}_${courseId}`;
  let cached = {};
  const store = courses.createStore(chrome.storage.local);

  function loadCache() {
    return new Promise((resolve) => {
      chrome.storage.local.get([CACHE_KEY], (result) => {
        cached = result[CACHE_KEY] || {};
        if (!courses.isBadName(cached.courseName)) courseName = cached.courseName;
        isIngested = !!cached.syllabusText;
        resolve(cached);
      });
    });
  }

  // Only the patch is written, over what is stored now: the all classes page or
  // another tab may have changed this class since this tab read it. create is
  // for reading a class that was not saved, the one time a record is made here.
  // The store also keeps the number of saved classes within bounds.
  function saveCache(patch, { create = false } = {}) {
    const full = { ...patch, origin: window.location.origin };
    cached = { ...cached, ...full, updatedAt: Date.now() };
    return (create ? store.create : store.update)(CACHE_KEY, full).then((entry) => {
      if (entry) cached = entry;
    });
  }

  // What is written elsewhere is picked up, so this tab never sends old text.
  chrome.storage.onChanged.addListener((changes, area) => {
    const change = area === "local" && changes[CACHE_KEY];
    // A read in progress here is putting cached together itself.
    if (!change || isIngesting) return;
    if (change.newValue) {
      // This tab hears its own writes too, and those change nothing here.
      const facts = (entry) => JSON.stringify([entry.syllabusText, entry.summary, entry.extraction]);
      if (facts(change.newValue) !== facts(cached)) factsLoaded = false;
      cached = change.newValue;
      isIngested = !!cached.syllabusText;
    } else {
      // Removed or forgotten. Nothing of it is kept to be written back.
      cached = {};
      isIngested = false;
      factsLoaded = false;
      gradeRows = null;
    }
  });

  async function findCourseName() {
    try {
      const name = await canvas.courseName(courseId);
      if (!name) return;
      courseName = name;
    } catch (err) {
      return; // The name from the page will do.
    }
    const label = document.querySelector("#syllabusai-panel .syllabusai-course");
    if (label) label.textContent = courseName;
    if (cached.syllabusText && courses.isBadName(cached.courseName)) saveCache({ courseName });
  }

  // A course saved by an earlier version gets its due days corrected, once.
  async function upgradeSavedCourse() {
    if (!courses.needsUpgrade(cached)) return;
    if (!(await apiWake()).success) return;

    const patch = await courses.upgradeRecord({
      entry: cached,
      courseId: parseInt(courseId),
      client: canvas,
      name: courseName,
      ingest: (body) =>
        sendToBackground({ type: "INGEST", ...body, canvasHost: window.location.hostname }),
    });
    if (patch) {
      saveCache(patch);
      factsLoaded = false;
    }
  }

  // The all classes page has no Canvas page to read an address from, so each
  // Canvas visited is noted for it.
  function rememberOrigin() {
    const key = globalThis.SyllabusAI.courses.ORIGINS_KEY;
    chrome.storage.local.get([key], (result) => {
      const origins = result[key] || [];
      if (!origins.includes(window.location.origin)) {
        chrome.storage.local.set({ [key]: [...origins, window.location.origin] });
      }
    });
  }

  function createWidget() {
    const root = document.createElement("div");
    root.id = "syllabusai-root";
    root.innerHTML = `
      <button id="syllabusai-fab" title="Ask SyllabusAI about this course">
        <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/>
          <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>
          <line x1="8" y1="7" x2="16" y2="7"/>
          <line x1="8" y1="11" x2="14" y2="11"/>
        </svg>
      </button>
      <div id="syllabusai-panel" class="syllabusai-hidden">
        <div class="syllabusai-header">
          <div class="syllabusai-header-text">
            <span class="syllabusai-title">SyllabusAI</span>
            <span class="syllabusai-course">${escapeHtml(courseName)}</span>
          </div>
          <button class="syllabusai-refresh" title="Read this syllabus again">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 12a9 9 0 1 1-2.64-6.36"/>
              <polyline points="21 3 21 9 15 9"/>
            </svg>
          </button>
          <button class="syllabusai-close" title="Close">&times;</button>
        </div>
        <div class="syllabusai-tabs">
          <button class="syllabusai-tab syllabusai-tab-active" data-tab="chat">Chat</button>
          <button class="syllabusai-tab" data-tab="facts">Course facts</button>
          <button class="syllabusai-tab" data-tab="grades">Grades</button>
          <button class="syllabusai-all" type="button" title="Open every class in one page">All classes</button>
        </div>
        <div id="syllabusai-status"></div>
        <div id="syllabusai-messages"></div>
        <div id="syllabusai-facts" class="syllabusai-hidden"></div>
        <div id="syllabusai-grades" class="syllabusai-hidden"></div>
        <form id="syllabusai-input">
          <input type="text" id="syllabusai-text" placeholder="Ask about your syllabus..." autocomplete="off" />
          <button type="submit" id="syllabusai-send" title="Send">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
              <line x1="22" y1="2" x2="11" y2="13"/>
              <polygon points="22 2 15 22 11 13 2 9 22 2"/>
            </svg>
          </button>
        </form>
      </div>
    `;
    document.body.appendChild(root);

    // Event listeners
    document.getElementById("syllabusai-fab").addEventListener("click", togglePanel);
    document.querySelector(".syllabusai-close").addEventListener("click", togglePanel);
    document.querySelector(".syllabusai-refresh").addEventListener("click", askWhyRefreshing);
    document.getElementById("syllabusai-input").addEventListener("submit", handleSubmit);
    root.querySelectorAll(".syllabusai-tab").forEach((tab) => {
      tab.addEventListener("click", () => showTab(tab.dataset.tab));
    });
    root.querySelector(".syllabusai-all").addEventListener("click", () => {
      sendToBackground({ type: "OPEN_ALL_CLASSES" });
    });
  }

  function showTab(name) {
    const root = document.getElementById("syllabusai-root");
    root.querySelectorAll(".syllabusai-tab").forEach((tab) => {
      tab.classList.toggle("syllabusai-tab-active", tab.dataset.tab === name);
    });

    const isChat = name === "chat";
    document.getElementById("syllabusai-messages").classList.toggle("syllabusai-hidden", !isChat);
    document.getElementById("syllabusai-input").classList.toggle("syllabusai-hidden", !isChat);
    document.getElementById("syllabusai-facts").classList.toggle("syllabusai-hidden", name !== "facts");
    document.getElementById("syllabusai-grades").classList.toggle("syllabusai-hidden", name !== "grades");

    if (name === "facts") loadFacts();
    if (name === "grades") loadGrades();
  }

  let factsLoaded = false;

  async function loadFacts() {
    if (factsLoaded) return;

    const panel = document.getElementById("syllabusai-facts");
    panel.textContent = "Loading course facts...";

    const result = await apiSummary(courseId);

    if (result.success) {
      factsLoaded = true;
      saveCache({ summary: result.data, extraction: "extracted" });
      renderFacts(panel, result.data);
      return;
    }

    // The server forgets courses when it sleeps, and it may be out of budget or
    // unreachable. None of that should hide facts this browser already has.
    if (cached.summary) {
      factsLoaded = true;
      renderFacts(panel, cached.summary);
      return;
    }

    renderNoFacts(panel);
  }

  // What to say when there are no facts. Saying "open the chat tab so the
  // syllabus gets read" was wrong for the case that actually happens: the
  // syllabus was read, and pulling the dates and the grading table out of it is
  // what did not work. The ingest response says which of those it was.
  function renderNoFacts(panel) {
    panel.textContent = "";

    const message = document.createElement("p");
    message.className = "syllabusai-fact";
    const offerRetry = cached.extraction === "failed" || !cached.extraction;

    if (cached.extraction === "failed") {
      message.textContent =
        "SyllabusAI read this syllabus but could not pull the dates and grading " +
        "table out of it. That usually means they are in a table or a picture it " +
        "could not follow.";
    } else if (cached.extraction === "deferred_busy") {
      message.textContent =
        "The dates and grading table are still on their way. Questions work in the meantime.";
    } else if (cached.extraction === "deferred_install_quota") {
      message.textContent =
        "You have read a lot of syllabi today, so the dates and grading table " +
        "for this one will fill in tomorrow. Questions still work.";
    } else if (cached.extraction === "deferred_global_budget") {
      message.textContent =
        "SyllabusAI is at its limit for today, so the dates and grading table " +
        "will fill in tomorrow. Questions still work.";
    } else if (!isIngested) {
      message.textContent = "This course has not been read yet.";
    } else {
      message.textContent = "No dates or grading table were found in this syllabus.";
    }

    panel.appendChild(message);

    if (offerRetry) {
      const button = document.createElement("button");
      button.className = "syllabusai-retry";
      button.textContent = "Try reading it again";
      button.addEventListener("click", () => reingest(true));
      panel.appendChild(button);
    }
  }

  function renderFacts(panel, summary) {
    panel.textContent = "";

    const dates = summary.key_dates || [];
    const grading = summary.grading || [];

    if (dates.length === 0 && grading.length === 0) {
      panel.textContent = "Nothing structured was found in this syllabus.";
      return;
    }

    if (dates.length > 0) {
      panel.appendChild(sectionTitle("Key dates"));
      const list = document.createElement("ul");
      list.className = "syllabusai-facts-list";
      dates
        .slice()
        .sort((a, b) => a.date.localeCompare(b.date))
        .forEach((d) => {
          const item = document.createElement("li");
          const when = document.createElement("strong");
          when.textContent = d.date;
          item.appendChild(when);
          item.appendChild(document.createTextNode(" " + d.title));
          list.appendChild(item);
        });
      panel.appendChild(list);

      const download = document.createElement("button");
      download.type = "button";
      download.className = "syllabusai-calendar-link";
      download.textContent = "Add these to your calendar";
      download.addEventListener("click", () => downloadCalendar(download));
      panel.appendChild(download);
    }

    if (grading.length > 0) {
      panel.appendChild(sectionTitle("Grading"));
      const list = document.createElement("ul");
      list.className = "syllabusai-facts-list";
      grading.forEach((c) => {
        const item = document.createElement("li");
        item.textContent = `${c.name}: ${c.weight_percent} percent`;
        list.appendChild(item);
      });
      panel.appendChild(list);
    }

    [
      ["Late work", summary.late_policy],
      ["Office hours", summary.office_hours],
      ["Contact", summary.contact],
    ].forEach(([label, value]) => {
      if (!value) return;
      const paragraph = document.createElement("p");
      paragraph.className = "syllabusai-fact";
      const strong = document.createElement("strong");
      strong.textContent = label + ": ";
      paragraph.appendChild(strong);
      paragraph.appendChild(document.createTextNode(value));
      panel.appendChild(paragraph);
    });
  }

  // Fetched through the service worker rather than linked, because a download
  // link carries no headers and the server would look in the wrong place.
  async function downloadCalendar(button) {
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "Preparing...";

    const result = await apiCalendarFile(courseId);
    if (!result.success) {
      button.textContent = "Could not build the calendar file";
      button.disabled = false;
      setTimeout(() => (button.textContent = original), 4000);
      return;
    }

    const blob = new Blob([result.ics], { type: "text/calendar" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `course_${courseId}_deadlines.ics`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);

    button.textContent = original;
    button.disabled = false;
  }

  function sectionTitle(text) {
    const heading = document.createElement("h4");
    heading.className = "syllabusai-facts-title";
    heading.textContent = text;
    return heading;
  }

  // --- Grade calculator ---
  //
  // The same arithmetic as src/grades.py, kept here so it runs with no server at
  // all: it works offline, and it keeps working on a day the questions have run
  // out. Nothing is clamped. Needing 104 percent on the final is the honest
  // answer that a target is gone, and needing less than zero means it is safe.

  // The arithmetic lives in lib/grades.js so it can be unit tested without a
  // browser. These names keep the rest of this file reading the same.
  const lib = (globalThis.SyllabusAI && globalThis.SyllabusAI.grades) || {};

  function asLibRows(rows) {
    return rows.map((r) => ({ ...r, earnedPercent: r.earned }));
  }

  function currentGrade(rows) {
    return lib.currentGrade(asLibRows(rows));
  }

  function pointsLockedIn(rows) {
    return lib.pointsLockedIn(asLibRows(rows));
  }

  function remainingWeight(rows) {
    return lib.remainingWeight(asLibRows(rows));
  }

  function neededScore(rows, target) {
    return lib.neededScore(asLibRows(rows), target);
  }

  function verdictFor(rows, target) {
    return lib.verdictFor(asLibRows(rows), target);
  }

  let gradeRows = null;
  let targetGrade = 90;
  let gradeSource = "syllabus";
  let officialGrade = null;
  // What Canvas said the weights added up to, when that was not 100.
  let weightsWereScaled = null;

  async function loadGrades() {
    const panel = document.getElementById("syllabusai-grades");

    if (gradeRows !== null) {
      renderGrades(panel);
      return;
    }

    panel.textContent = "Reading your grades from Canvas...";

    const { groups, official, weighted } = await fetchCanvasGrades(courseId);
    officialGrade = official;

    // Weights from Canvas, then points, then whatever the syllabus said, with
    // the student filling in their own scores. See lib/grades.js.
    const built = lib.gradeRows(groups, cached.summary && cached.summary.grading, { weighted });
    if (built.source === "none") {
      panel.textContent =
        "Canvas has no grades for this course yet, and no grading breakdown was found in the syllabus, so there is nothing to work from here.";
      if (gradeProblem) panel.appendChild(gradeProblemNote());
      return;
    }

    gradeSource = built.source;
    weightsWereScaled = built.weightsScaled;
    gradeRows = built.rows;
    renderGrades(panel);
  }

  function round1(value) {
    return Math.round(value * 10) / 10;
  }

  function gradeProblemNote() {
    const note = document.createElement("p");
    note.className = "syllabusai-grades-warning";
    note.textContent = `Canvas would not hand over your grades (${gradeProblem}). The full message is in the browser console.`;
    return note;
  }

  const SOURCE_NOTE = {
    canvas: "Weights and scores came from Canvas. Change anything to try a what if.",
    "canvas-points":
      "This course grades on points rather than weights, so each category is shown as its share of all the points posted.",
    syllabus:
      "Canvas had no grades to read, so these weights came from the syllabus. Fill in what you have scored.",
  };

  function renderGrades(panel) {
    panel.textContent = "";

    if (officialGrade) {
      // Canvas's own number, shown first and never recomputed. If our arithmetic
      // disagrees with it, Canvas is right and this is how a student notices.
      const official = document.createElement("div");
      official.className = "syllabusai-official-grade";

      const label = document.createElement("span");
      label.className = "syllabusai-official-label";
      label.id = "syllabusai-official-label";
      label.textContent = "Canvas says";

      const value = document.createElement("strong");
      value.textContent = officialGrade.letter
        ? `${officialGrade.score} percent (${officialGrade.letter})`
        : `${officialGrade.score} percent`;

      official.appendChild(label);
      official.appendChild(value);
      panel.appendChild(official);
    }

    panel.appendChild(sectionTitle("What you have scored"));

    const note = document.createElement("p");
    note.className = "syllabusai-grades-note";
    note.textContent = `${SOURCE_NOTE[gradeSource]} A score you type counts as the final score for that whole category.`;
    panel.appendChild(note);

    // Say why rather than quietly behaving like the older version.
    if (gradeSource === "syllabus" && gradeProblem) {
      panel.appendChild(gradeProblemNote());
    }

    const total = gradeRows.reduce((sum, r) => sum + r.weight, 0);
    if (gradeSource === "syllabus" && Math.abs(total - 100) > 0.5) {
      // Worth saying out loud: the weights came out of prose, and if they do not
      // add up the answers below are built on a shaky reading.
      const warning = document.createElement("p");
      warning.className = "syllabusai-grades-warning";
      warning.textContent = `These weights add up to ${total.toFixed(
        1
      )} percent, not 100, so treat the numbers below as rough.`;
      panel.appendChild(warning);
    }

    gradeRows.forEach((row, index) => {
      const line = document.createElement("label");
      line.className = "syllabusai-grade-row";

      const label = document.createElement("span");
      label.className = "syllabusai-grade-name";
      label.textContent = `${row.name} (${round1(row.weight)} percent)`;
      // How much of the category is actually marked, so a high score on one of
      // eight assignments does not read as a settled result.
      if (row.total) {
        label.title = `${row.graded} of ${row.total} graded`;
        const progress = document.createElement("span");
        progress.className = "syllabusai-grade-progress";
        progress.textContent = ` ${row.graded}/${row.total}`;
        label.appendChild(progress);
      }

      const input = document.createElement("input");
      input.type = "number";
      input.min = "0";
      input.max = "150";
      input.step = "0.1";
      input.placeholder = "not graded";
      input.value = row.earned === null ? "" : row.earned;
      if (row.fromCanvas) input.classList.add("syllabusai-from-canvas");
      input.addEventListener("input", () => {
        const raw = input.value.trim();
        gradeRows[index].earned = raw === "" ? null : parseFloat(raw);
        // Once edited it is the student's number, not Canvas's, and should stop
        // being presented as if it came from Canvas.
        gradeRows[index].fromCanvas = false;
        input.classList.remove("syllabusai-from-canvas");
        renderVerdict();
      });

      line.appendChild(label);
      line.appendChild(input);
      panel.appendChild(line);
    });

    const targetLine = document.createElement("label");
    targetLine.className = "syllabusai-grade-row syllabusai-grade-target";

    const targetLabel = document.createElement("span");
    targetLabel.className = "syllabusai-grade-name";
    targetLabel.textContent = "Grade you want";

    const targetInput = document.createElement("input");
    targetInput.type = "number";
    targetInput.min = "0";
    targetInput.max = "150";
    targetInput.step = "1";
    targetInput.value = targetGrade === null ? "" : targetGrade;
    targetInput.addEventListener("input", () => {
      const parsed = parseFloat(targetInput.value);
      targetGrade = isNaN(parsed) ? null : parsed;
      renderVerdict();
    });

    targetLine.appendChild(targetLabel);
    targetLine.appendChild(targetInput);
    panel.appendChild(targetLine);

    const result = document.createElement("div");
    result.id = "syllabusai-grade-result";
    result.className = "syllabusai-grade-result";
    panel.appendChild(result);

    if (gradeSource !== "syllabus") {
      const refresh = document.createElement("button");
      refresh.type = "button";
      refresh.className = "syllabusai-grade-refresh";
      refresh.textContent = "Get my latest grades";
      refresh.addEventListener("click", () => {
        gradeRows = null;
        officialGrade = null;
        loadGrades();
      });
      panel.appendChild(refresh);
    }

    renderVerdict();
  }

  // Once any score has been changed the numbers describe a hypothetical, so
  // Canvas's grade is no longer the thing being described.
  function hasBeenEdited() {
    return gradeRows.some((r) => r.earned !== null && !r.fromCanvas);
  }

  function renderVerdict() {
    const result = document.getElementById("syllabusai-grade-result");
    if (!result) return;

    result.textContent = "";

    const computed = currentGrade(gradeRows);

    // Canvas applies rules this cannot see: dropped lowest scores, excused work,
    // extra credit. So where it has an opinion it is the answer, and showing a
    // recomputed number beside it would just be two grades disagreeing.
    const standing =
      officialGrade && !hasBeenEdited()
        ? `${officialGrade.score} percent`
        : computed === null
          ? "Nothing graded yet"
          : `${computed.toFixed(1)} percent`;

    const officialLabel = document.getElementById("syllabusai-official-label");
    if (officialLabel) {
      officialLabel.textContent = hasBeenEdited()
        ? "Canvas says, before your changes"
        : "Canvas says";
    }

    const lines = [["Where you stand", standing]];
    // Both of these are shares of the whole grade, which only mean something
    // when the whole grade is listed.
    if (lib.addsUp(asLibRows(gradeRows))) {
      lines.push(
        ["Locked in", `${pointsLockedIn(gradeRows).toFixed(1)} percent of your final grade`],
        ["Still to play for", `${remainingWeight(gradeRows).toFixed(1)} percent`]
      );
    }

    lines.forEach(([label, value]) => {
      const line = document.createElement("p");
      line.className = "syllabusai-fact";
      const strong = document.createElement("strong");
      strong.textContent = label + ": ";
      line.appendChild(strong);
      line.appendChild(document.createTextNode(value));
      result.appendChild(line);
    });

    const verdict = document.createElement("p");
    verdict.className = "syllabusai-grade-verdict";
    verdict.textContent = verdictFor(gradeRows, targetGrade);
    result.appendChild(verdict);

    // Without this the percentages look wrong to anyone comparing them with the
    // weights Canvas shows in the sidebar.
    if (weightsWereScaled) {
      const note = document.createElement("p");
      note.className = "syllabusai-grade-note";
      note.textContent = `Canvas lists weights adding up to ${weightsWereScaled.toFixed(
        1
      )} percent, and categories with nothing in them yet. They are scaled the way Canvas scales them.`;
      result.appendChild(note);
    }
  }

  function togglePanel() {
    const panel = document.getElementById("syllabusai-panel");
    const fab = document.getElementById("syllabusai-fab");
    isOpen = !isOpen;

    if (isOpen) {
      panel.classList.remove("syllabusai-hidden");
      fab.classList.add("syllabusai-fab-hidden");
      document.getElementById("syllabusai-text").focus();

      // Auto-ingest on first open if not already done
      if (!isIngested && !isIngesting) {
        ingestCurrentCourse();
      }
    } else {
      panel.classList.add("syllabusai-hidden");
      fab.classList.remove("syllabusai-fab-hidden");
    }
  }

  async function apiWake() {
    return sendToBackground({ type: "WAKE" });
  }

  async function ingestCurrentCourse(deep = false) {
    isIngesting = true;
    try {
      await nameReady;
      await readAndIngest(deep);
    } finally {
      isIngesting = false;
      await answerWaiting();
    }
  }

  async function readAndIngest(deep) {
    // The server sleeps when nobody is using it. Waking it takes about half a
    // minute, which is fine if the panel says that is what is happening.
    setStatus("loading", "Waking SyllabusAI up, this takes a moment the first time...");

    const awake = await apiWake();
    if (!awake.success) {
      setStatus("error", awake.error || "Could not reach SyllabusAI.");
      showRetry();
      isIngesting = false;
      return;
    }

    setStatus("loading", "Reading your syllabus...");

    // Whether there is a record to begin with: one that goes away while this
    // runs was forgotten, and is not made again.
    const before = await store.get(CACHE_KEY);

    let read;
    try {
      read = await canvas.readCourse(courseId, {
        deep,
        download: fetchFileAsBase64,
        onFiles: (count) =>
          setStatus(
            "loading",
            count === 1 ? "Opening the attached syllabus..." : `Opening ${count} attached files...`
          ),
      });
    } catch (err) {
      setStatus("error", "Could not read the syllabus from this page.");
      showRetry();
      isIngesting = false;
      return;
    }

    const { syllabusText, assignments, files: pdfs, fileProblem: pdfProblem, needsOrigin } = read;

    if (!syllabusText && pdfs.length === 0) {
      setStatus(
        "error",
        pdfProblem
          ? `The syllabus is a file and it could not be opened: ${pdfProblem}`
          : "This course has no syllabus page yet. Ask your professor, or try again once it is posted."
      );
      showRetry();
      if (needsOrigin) offerPermission(needsOrigin);
      isIngesting = false;
      return;
    }

    setStatus("loading", "Making sense of it...");

    const result =
      pdfs.length > 0
        ? await apiIngestFiles(courseId, courseName, pdfs, syllabusText, assignments)
        : await apiIngest(
            courseId,
            courseName,
            syllabusText,
            assignments,
            // Facts from an earlier visit, so rebuilding a forgotten course is free.
            cached.summary
          );

    // A syllabus page with a line of text and an attachment that would not open
    // used to report success: the page text counted as "we got something", so
    // the student was told it was ready while the document holding every answer
    // had been dropped. MAT 265 has 38 characters on the page and its whole
    // syllabus in a PDF.
    const lostTheFile = pdfProblem && pdfs.length === 0;

    if (result.success) {
      isIngested = true;
      saveCache({
        // For a PDF course this has to be the text the server pulled out of the
        // file, never the page text: the page is a sentence and a link, and
        // caching that would quietly replace the syllabus with nothing the next
        // time the server asked for a rebuild.
        syllabusText: pdfs.length > 0 ? result.data.text || "" : syllabusText,
        courseName,
        assignments,
        version: courses.RECORD_VERSION,
        summary: result.data.summary || cached.summary || null,
        missingFileOrigin: needsOrigin,
        // Why the facts are or are not there, so the Facts tab can say.
        extraction: result.data.extraction || null,
        readAt: Date.now(),
      }, { create: !before });
      factsLoaded = false;

      const deferred = (result.data.extraction || "").startsWith("deferred");
      if (needsOrigin) {
        // Said first: it is the one thing here the student can act on.
        setStatus(
          "error",
          pdfs.length > 0
            ? "One attached file is kept on another site and was not read."
            : "Only the text on the page was read. The attached syllabus is kept on another site."
        );
        offerPermission(needsOrigin);
      } else if (result.data.extraction === "deferred_busy") {
        setStatus("notice", "Ready for questions. The dates and grading table are still on their way.");
        collectFactsLater(result.data.retry_after);
      } else if (deferred) {
        // Questions still work: indexing is free and only reading the dates and
        // the grading table out of the syllabus costs anything.
        setStatus(
          "notice",
          result.data.extraction === "deferred_install_quota"
            ? "Ready for questions. You have read a lot of syllabi today, so the dates and grading table for this one will have to wait until tomorrow."
            : "Ready for questions. SyllabusAI is at its limit for today, so the dates and grading table for this one will fill in tomorrow."
        );
      } else if (lostTheFile) {
        // Deliberately not cleared after a few seconds: this one needs reading.
        setStatus(
          "error",
          `Only the text on the page was read. The attached syllabus would not open (${pdfProblem}).`
        );
        showRetry();
      } else if (waitingQuestions.length > 0) {
        // Its answer is about to appear. A strip inviting a question would only
        // shorten the conversation and cut off the top of it.
        setStatus("hidden", "");
      } else {
        setStatus("success", "Ready. Ask anything about this course.");
        setTimeout(() => setStatus("hidden", ""), 3000);
      }
    } else if (result.code === "busy") {
      setStatus("notice", "SyllabusAI is busy right now. Try again in a minute.");
      showRetry();
    } else if (result.code === "install_quota" || result.code === "global_budget") {
      applyQuotaBlock(result);
    } else {
      setStatus("error", result.error || "Could not process this syllabus.");
      showRetry();
    }

    isIngesting = false;
  }

  // Running out for the day is a designed state, not a failure. Chat is the only
  // thing that costs anything, so the facts and the grade calculator stay usable
  // and the message says so.
  function applyQuotaBlock(failure) {
    quotaBlock = failure;
    setStatus("notice", failure.error || "That is everything for today.");

    const input = document.getElementById("syllabusai-text");
    const send = document.getElementById("syllabusai-send");
    if (input) {
      input.disabled = true;
      input.placeholder = "Questions are back tomorrow";
    }
    if (send) send.disabled = true;
  }

  async function handleSubmit(e) {
    e.preventDefault();
    const input = document.getElementById("syllabusai-text");
    const question = input.value.trim();
    if (!question) return;

    input.value = "";
    renderMessage("user", question);

    if (!isIngested) {
      waitingQuestions.push(question);
      renderMessage("assistant", "I will answer as soon as your syllabus has been read.");
      // Nothing is reading it, so the last try failed: try again.
      if (!isIngesting) ingestCurrentCourse();
      return;
    }

    await answerQuestion(question);
  }

  async function answerWaiting() {
    const questions = waitingQuestions;
    waitingQuestions = [];
    if (questions.length === 0) return;

    if (!isIngested) {
      putBack(questions.join(" "));
      renderMessage(
        "assistant",
        "Your syllabus could not be read, so your question is back in the box. Send it again once reading works."
      );
      return;
    }

    for (const question of questions) await answerQuestion(question);
  }

  function putBack(question) {
    const input = document.getElementById("syllabusai-text");
    input.value = [question, input.value].join(" ").trim();
  }

  async function answerQuestion(question) {
    // Show typing indicator
    const typingId = showTyping();

    let bubble = null;
    let answer = "";

    const appendToken = (token) => {
      if (!bubble) {
        removeTyping(typingId);
        bubble = createAssistantBubble();
      }
      answer += token;
      bubble.contentEl.replaceChildren(markdown.render(document, answer));
      scrollToBottom();
    };

    try {
      const sources = await apiChatStream(
        courseId,
        question,
        sessionId,
        appendToken,
        () => {},
        (seconds) => showBusy(typingId, seconds)
      );
      if (bubble && sources && sources.length > 0) {
        bubble.el.appendChild(buildSourcesEl(sources));
        scrollToBottom();
      }
    } catch (err) {
      if (err.code === "busy") {
        removeTyping(typingId);
        if (bubble) bubble.el.remove();
        stillBusy(question);
        return;
      }
      if (err.code === "install_quota" || err.code === "global_budget") {
        removeTyping(typingId);
        if (bubble) bubble.el.remove();
        renderMessage("assistant", err.message);
        applyQuotaBlock({ code: err.code, error: err.message });
        return;
      }

      // Streaming unavailable, fall back to the single-response endpoint.
      const result = await apiChat(courseId, question, sessionId);
      removeTyping(typingId);
      if (bubble) bubble.el.remove();

      if (result.success) {
        renderMessage("assistant", result.data.answer, result.data.sources);
      } else if (result.code === "busy") {
        stillBusy(question);
      } else if (
        result.code === "install_quota" ||
        result.code === "global_budget"
      ) {
        renderMessage("assistant", result.error);
        applyQuotaBlock(result);
      } else {
        renderMessage(
          "assistant",
          "Sorry, something went wrong: " + (result.error || "Unknown error")
        );
      }
    }
  }

  function showBusy(typingId, seconds) {
    const typing = document.querySelector(`#${typingId} .syllabusai-msg-content`);
    if (typing) typing.textContent = `SyllabusAI is busy right now. Trying again in ${seconds} ${seconds === 1 ? "second" : "seconds"}.`;
    scrollToBottom();
  }

  function stillBusy(question) {
    putBack(question);
    renderMessage("assistant", "SyllabusAI is still busy. Your question is back in the box. Send it again in a minute.");
  }

  // The class is indexed and can be asked about. Its dates and grading table
  // are asked for again when the model has room.
  const FACT_TRIES = 10;

  function collectFactsLater(seconds, tries = FACT_TRIES) {
    setTimeout(async () => {
      if (isIngesting || cached.extraction !== "deferred_busy") return;
      const result = await apiIngest(courseId, courseName, cached.syllabusText, cached.assignments);
      const extraction = result.success ? result.data.extraction : null;
      const busy = extraction === "deferred_busy" || result.code === "busy";

      if (busy && tries > 1) {
        collectFactsLater(result.success ? result.data.retry_after : result.retryAfter, tries - 1);
        return;
      }
      if (!result.success || busy) return;
      saveCache({ summary: result.data.summary || null, extraction });
      factsLoaded = false;
      setStatus("hidden", "");
    }, (seconds || 20) * 1000);
  }

  function createAssistantBubble() {
    const container = document.getElementById("syllabusai-messages");
    const el = document.createElement("div");
    el.className = "syllabusai-msg syllabusai-msg-assistant";

    const contentEl = document.createElement("div");
    contentEl.className = "syllabusai-msg-content";
    el.appendChild(contentEl);

    container.appendChild(el);
    return { el, contentEl };
  }

  function buildSourcesEl(sources) {
    const details = document.createElement("details");
    details.className = "syllabusai-sources";

    const summary = document.createElement("summary");
    summary.textContent = `Sources (${sources.length})`;
    details.appendChild(summary);

    sources.forEach((src) => {
      const wrap = document.createElement("div");
      wrap.className = "syllabusai-source";

      const type = document.createElement("span");
      type.className = "syllabusai-source-type";
      type.textContent = src.source_type;

      const body = document.createElement("p");
      body.textContent = src.content;

      wrap.appendChild(type);
      wrap.appendChild(body);
      details.appendChild(wrap);
    });

    return details;
  }

  function scrollToBottom() {
    const container = document.getElementById("syllabusai-messages");
    container.scrollTop = container.scrollHeight;
  }

  function renderMessage(role, content, sources) {
    const container = document.getElementById("syllabusai-messages");
    const bubble = document.createElement("div");
    bubble.className = `syllabusai-msg syllabusai-msg-${role}`;

    let html = `<div class="syllabusai-msg-content">${escapeHtml(content)}</div>`;

    if (sources && sources.length > 0) {
      html += `<details class="syllabusai-sources"><summary>Sources (${sources.length})</summary>`;
      sources.forEach((src) => {
        html += `<div class="syllabusai-source">
          <span class="syllabusai-source-type">${escapeHtml(src.source_type)}</span>
          <p>${escapeHtml(src.content)}</p>
        </div>`;
      });
      html += `</details>`;
    }

    bubble.innerHTML = html;
    if (role === "assistant") {
      bubble.querySelector(".syllabusai-msg-content").replaceChildren(markdown.render(document, content));
    }
    container.appendChild(bubble);
    container.scrollTop = container.scrollHeight;
  }

  function showTyping() {
    const container = document.getElementById("syllabusai-messages");
    const typing = document.createElement("div");
    const id = "syllabusai-typing-" + Date.now();
    typing.id = id;
    typing.className = "syllabusai-msg syllabusai-msg-assistant syllabusai-typing";
    typing.innerHTML = `<div class="syllabusai-msg-content"><span class="syllabusai-dots"><span>.</span><span>.</span><span>.</span></span></div>`;
    container.appendChild(typing);
    container.scrollTop = container.scrollHeight;
    return id;
  }

  function removeTyping(id) {
    const el = document.getElementById(id);
    if (el) el.remove();
  }

  function setStatus(type, message) {
    const status = document.getElementById("syllabusai-status");
    if (type === "hidden") {
      status.className = "syllabusai-status-hidden";
      status.textContent = "";
      return;
    }
    status.className = `syllabusai-status syllabusai-status-${type}`;
    status.textContent = message;
  }

  // Canvas keeps files on hosts that differ by school. The click is passed to
  // the service worker, which can ask Chrome for that one host.
  function offerPermission(origin) {
    const button = document.createElement("button");
    button.className = "syllabusai-retry syllabusai-grant";
    button.type = "button";
    button.textContent = `Allow files from ${new URL(origin).hostname}`;
    button.addEventListener("click", async () => {
      const result = await sendToBackground({ type: "GRANT_ORIGIN", origin });
      if (result.success) reingest(false);
    });
    const status = document.getElementById("syllabusai-status");
    status.appendChild(document.createTextNode(" "));
    status.appendChild(button);
  }

  // Offers a way out of a stuck state: the server was down, or the syllabus
  // changed and the cached "already ingested" flag is now wrong.
  function showRetry() {
    const status = document.getElementById("syllabusai-status");
    const button = document.createElement("button");
    button.className = "syllabusai-retry";
    button.type = "button";
    button.textContent = "Try harder to read it";
    button.addEventListener("click", () => reingest(true));
    status.appendChild(document.createTextNode(" "));
    status.appendChild(button);
  }

  // Always available from the header, not only after something has gone wrong.
  // A course can be ingested perfectly and still hold the wrong thing: the
  // syllabus was a file this did not know how to open yet, or the instructor
  // changed it. From the outside those look exactly like a course that worked.
  // Two reasons a student presses refresh, and they want different work done.
  // A syllabus that changed just needs reading again. A syllabus where the
  // answer is missing needs every attachment opened, which is slower and spends
  // more of the daily allowance, so it is not what happens by default.
  function askWhyRefreshing() {
    const existing = document.getElementById("syllabusai-refresh-ask");
    if (existing) {
      existing.remove();
      return;
    }

    const ask = document.createElement("div");
    ask.id = "syllabusai-refresh-ask";
    ask.className = "syllabusai-ask";

    const title = document.createElement("p");
    title.className = "syllabusai-ask-title";
    title.textContent = "Read this course again?";
    ask.appendChild(title);

    const options = [
      {
        label: "The syllabus changed",
        detail: "Reads the page and the attached syllabus again. Takes a few seconds.",
        deep: false,
      },
      {
        label: "Something is missing or wrong",
        detail:
          "Also opens every other file attached to the page, in case the answer is in one of them. Slower.",
        deep: true,
      },
    ];

    options.forEach((option) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "syllabusai-ask-option";

      const label = document.createElement("strong");
      label.textContent = option.label;

      const detail = document.createElement("span");
      detail.textContent = option.detail;

      button.appendChild(label);
      button.appendChild(detail);
      button.addEventListener("click", () => {
        ask.remove();
        reingest(option.deep);
      });
      ask.appendChild(button);
    });

    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "syllabusai-ask-cancel";
    cancel.textContent = "Never mind";
    cancel.addEventListener("click", () => ask.remove());
    ask.appendChild(cancel);

    document.getElementById("syllabusai-panel").appendChild(ask);
  }

  async function reingest(deep = false) {
    if (isIngesting) return;

    isIngested = false;
    factsLoaded = false;
    gradeRows = null;
    officialGrade = null;

    // Everything read from the page goes, not just the facts. Keeping the old
    // text would mean re-reading a syllabus and getting the same wrong answer,
    // which is the whole thing this button exists to escape.
    cached = { ...cached, summary: null, syllabusText: "", assignments: [] };

    const panel = document.getElementById("syllabusai-facts");
    if (panel) panel.textContent = "";
    const grades = document.getElementById("syllabusai-grades");
    if (grades) grades.textContent = "";

    await ingestCurrentCourse(deep);
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
  }

  // --- Initialize ---
  //
  // The cache is read before the widget exists, so a course this browser has
  // seen before opens straight into a usable panel rather than re-scraping.
  rememberOrigin();
  loadCache().then(() => {
    createWidget();
    nameReady = findCourseName();
    nameReady.then(upgradeSavedCourse);
    if (cached.extraction === "deferred_busy") collectFactsLater(1);
  });
})();
