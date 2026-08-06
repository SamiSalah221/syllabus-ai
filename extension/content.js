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

  function getCourseName() {
    // Try breadcrumb nav first
    const breadcrumb = document.querySelector(
      "#breadcrumbs .ellipsible:last-of-type"
    );
    if (breadcrumb && breadcrumb.textContent.trim()) {
      return breadcrumb.textContent.trim();
    }
    // Fallback to page title
    const title = document.title.replace(": ", " - ").split(" - ")[0];
    return title || "Course";
  }

  async function fetchSyllabus(courseId) {
    const resp = await fetch(`/courses/${courseId}/assignments/syllabus`);
    if (!resp.ok) throw new Error(`Failed to load syllabus page: ${resp.status}`);
    const html = await resp.text();

    const parser = new DOMParser();
    const doc = parser.parseFromString(html, "text/html");

    // Try multiple selectors for syllabus content
    const syllabusEl =
      doc.querySelector("#course_syllabus") ||
      doc.querySelector(".syllabus_content") ||
      doc.querySelector("#course_syllabus_body");

    let syllabusText = "";
    if (syllabusEl) {
      syllabusText = syllabusEl.innerText || syllabusEl.textContent || "";
    }

    return { text: syllabusText.trim(), doc };
  }

  // Canvas prefixes its JSON with a loop that never ends, so a stolen response
  // cannot be read by assigning to an array constructor. It has to come off
  // before parsing.
  const JSON_PREFIX = "while(1);";

  async function canvasJson(path) {
    const resp = await fetch(path, {
      headers: { Accept: "application/json" },
      credentials: "same-origin",
    });
    if (!resp.ok) throw new Error(`${path} returned ${resp.status}`);

    let body = await resp.text();
    if (body.startsWith(JSON_PREFIX)) body = body.slice(JSON_PREFIX.length);
    return JSON.parse(body);
  }

  // Due dates the way Canvas actually holds them, rather than the way a model
  // guesses them out of prose. Anything read straight off the assignment record
  // is exact, which is why these are preferred over extraction later.
  async function fetchAssignments(courseId, doc) {
    try {
      const raw = await canvasJson(
        `/api/v1/courses/${courseId}/assignments?per_page=100`
      );
      if (Array.isArray(raw) && raw.length > 0) {
        return raw
          .filter((a) => a && a.name)
          .map((a) => ({
            name: a.name,
            due_at: a.due_at || null,
            points_possible: a.points_possible ?? null,
          }));
      }
    } catch (err) {
      // Some instances disable the API for browser sessions, or the course has
      // none. The syllabus page carries the same table, so fall back to it.
    }

    return scrapeAssignments(doc);
  }

  function scrapeAssignments(doc) {
    const rows = doc.querySelectorAll(".syllabus_assignment");
    const assignments = [];

    rows.forEach((row) => {
      const name = row.querySelector("td.name");
      if (!name || !name.textContent.trim()) return;

      const dueCell = row.querySelector("td.dates, td.due, .due_date");
      assignments.push({
        name: name.textContent.trim(),
        due_at: dueCell ? dueCell.textContent.trim() || null : null,
        points_possible: null,
      });
    });

    return assignments;
  }

  // A syllabus page that is nearly empty but links a file almost always means
  // the real syllabus is a PDF the instructor uploaded. Common enough that not
  // handling it would leave a lot of courses unusable.
  const THIN_SYLLABUS_CHARS = 200;

  function findSyllabusPdfLink(doc) {
    const links = [...doc.querySelectorAll("a[href]")];
    const candidate = links.find((a) => {
      const href = a.getAttribute("href") || "";
      const label = (a.textContent || "").toLowerCase();
      const looksLikeFile = /\/files\/\d+/.test(href) || /\.pdf(\?|$)/i.test(href);
      return looksLikeFile && (/\.pdf/i.test(href) || label.includes("syllabus"));
    });

    return candidate ? new URL(candidate.getAttribute("href"), location.origin).href : null;
  }

  async function fetchPdfAsBase64(url) {
    const resp = await fetch(url, { credentials: "same-origin" });
    if (!resp.ok) throw new Error(`file returned ${resp.status}`);

    const buffer = await resp.arrayBuffer();
    // Messages to the service worker are serialised as JSON, so the bytes have
    // to travel as text. Chunked to avoid blowing the argument limit on apply.
    const bytes = new Uint8Array(buffer);
    let binary = "";
    for (let i = 0; i < bytes.length; i += 8192) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
    }
    return btoa(binary);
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
  function apiChatStream(courseId, question, sessionId, onToken, onSources) {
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

  async function apiIngestPdf(courseId, courseName, pdfBase64, assignments) {
    return sendToBackground({
      type: "INGEST_PDF",
      courseId: parseInt(courseId),
      courseName,
      pdfBase64,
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

  const courseName = getCourseName();
  const sessionId = `canvas-${courseId}-${Date.now()}`;
  let isOpen = false;
  let isIngested = false;
  let isIngesting = false;
  let quotaBlock = null;

  // What this browser knows about the course: the syllabus it scraped and the
  // facts the server extracted from it. This is the copy of record. The server
  // scales to zero and throws its index away, so keeping the source here is what
  // makes that invisible, and it means the dates and the grade calculator still
  // work when the server cannot be reached at all.
  const CACHE_KEY = `course_${window.location.hostname}_${courseId}`;
  const MAX_CACHED_COURSES = 15;
  let cached = {};

  function loadCache() {
    return new Promise((resolve) => {
      chrome.storage.local.get([CACHE_KEY], (result) => {
        cached = result[CACHE_KEY] || {};
        isIngested = !!cached.syllabusText;
        resolve(cached);
      });
    });
  }

  function saveCache(patch) {
    cached = { ...cached, ...patch, updatedAt: Date.now() };
    chrome.storage.local.set({ [CACHE_KEY]: cached }, pruneCache);
  }

  // Local storage for an extension is capped, and a syllabus is a few kilobytes,
  // so a student who takes four years of courses would eventually fill it.
  function pruneCache() {
    chrome.storage.local.get(null, (all) => {
      const courses = Object.keys(all)
        .filter((key) => key.startsWith("course_"))
        .map((key) => ({ key, updatedAt: (all[key] || {}).updatedAt || 0 }))
        .sort((a, b) => b.updatedAt - a.updatedAt);

      const stale = courses.slice(MAX_CACHED_COURSES).map((c) => c.key);
      if (stale.length > 0) chrome.storage.local.remove(stale);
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
          <button class="syllabusai-close" title="Close">&times;</button>
        </div>
        <div class="syllabusai-tabs">
          <button class="syllabusai-tab syllabusai-tab-active" data-tab="chat">Chat</button>
          <button class="syllabusai-tab" data-tab="facts">Course facts</button>
          <button class="syllabusai-tab" data-tab="grades">Grades</button>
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
    document.getElementById("syllabusai-input").addEventListener("submit", handleSubmit);
    root.querySelectorAll(".syllabusai-tab").forEach((tab) => {
      tab.addEventListener("click", () => showTab(tab.dataset.tab));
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
      saveCache({ summary: result.data });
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

    panel.textContent =
      "No course facts yet. Open the chat tab so the syllabus gets read first.";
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

  function currentGrade(rows) {
    const graded = rows.filter((r) => r.earned !== null);
    const weight = graded.reduce((sum, r) => sum + r.weight, 0);
    if (weight <= 0) return null;
    return graded.reduce((sum, r) => sum + r.earned * r.weight, 0) / weight;
  }

  function pointsLockedIn(rows) {
    return rows
      .filter((r) => r.earned !== null)
      .reduce((sum, r) => sum + (r.earned * r.weight) / 100, 0);
  }

  function remainingWeight(rows) {
    return rows.filter((r) => r.earned === null).reduce((sum, r) => sum + r.weight, 0);
  }

  function neededScore(rows, target) {
    const remaining = remainingWeight(rows);
    if (remaining <= 0) return null;
    return ((target - pointsLockedIn(rows)) * 100) / remaining;
  }

  function verdictFor(rows, target) {
    const required = neededScore(rows, target);
    if (required === null) return "Everything is graded, so this is your final result.";
    if (required <= 0) return "Already secured, even with a zero on everything left.";
    if (required > 100) return "Not reachable with the remaining work alone.";
    return `You need ${required.toFixed(1)} percent on average across what is left.`;
  }

  let gradeRows = null;
  let targetGrade = 90;

  function loadGrades() {
    const panel = document.getElementById("syllabusai-grades");
    const summary = cached.summary;
    const grading = (summary && summary.grading) || [];

    if (grading.length === 0) {
      panel.textContent =
        "No grading breakdown was found in this syllabus, so there is nothing to work from here.";
      return;
    }

    if (gradeRows === null) {
      gradeRows = grading.map((c) => ({
        name: c.name,
        weight: c.weight_percent,
        earned: null,
      }));
    }

    renderGrades(panel);
  }

  function renderGrades(panel) {
    panel.textContent = "";
    panel.appendChild(sectionTitle("What you have scored"));

    const total = gradeRows.reduce((sum, r) => sum + r.weight, 0);
    if (Math.abs(total - 100) > 0.5) {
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
      label.textContent = `${row.name} (${row.weight} percent)`;

      const input = document.createElement("input");
      input.type = "number";
      input.min = "0";
      input.max = "150";
      input.step = "0.1";
      input.placeholder = "not graded";
      input.value = row.earned === null ? "" : row.earned;
      input.addEventListener("input", () => {
        const raw = input.value.trim();
        gradeRows[index].earned = raw === "" ? null : parseFloat(raw);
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
    targetInput.value = targetGrade;
    targetInput.addEventListener("input", () => {
      const parsed = parseFloat(targetInput.value);
      targetGrade = isNaN(parsed) ? 0 : parsed;
      renderVerdict();
    });

    targetLine.appendChild(targetLabel);
    targetLine.appendChild(targetInput);
    panel.appendChild(targetLine);

    const result = document.createElement("div");
    result.id = "syllabusai-grade-result";
    result.className = "syllabusai-grade-result";
    panel.appendChild(result);

    renderVerdict();
  }

  function renderVerdict() {
    const result = document.getElementById("syllabusai-grade-result");
    if (!result) return;

    result.textContent = "";

    const now = currentGrade(gradeRows);
    const lines = [
      ["Where you stand", now === null ? "Nothing graded yet" : `${now.toFixed(1)} percent`],
      ["Locked in", `${pointsLockedIn(gradeRows).toFixed(1)} of 100 points`],
      ["Still to play for", `${remainingWeight(gradeRows).toFixed(1)} percent`],
    ];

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

  async function ingestCurrentCourse() {
    isIngesting = true;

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

    let syllabusText;
    let assignments = [];
    let pdf = null;

    try {
      const page = await fetchSyllabus(courseId);
      syllabusText = page.text;
      assignments = await fetchAssignments(courseId, page.doc);

      if (syllabusText.length < THIN_SYLLABUS_CHARS) {
        const pdfUrl = findSyllabusPdfLink(page.doc);
        if (pdfUrl) {
          setStatus("loading", "Reading the syllabus file...");
          pdf = await fetchPdfAsBase64(pdfUrl);
        }
      }
    } catch (err) {
      setStatus("error", "Could not read the syllabus from this page.");
      showRetry();
      isIngesting = false;
      return;
    }

    if (!syllabusText && !pdf) {
      setStatus(
        "error",
        "This course has no syllabus page yet. Ask your professor, or try again once it is posted."
      );
      showRetry();
      isIngesting = false;
      return;
    }

    setStatus("loading", "Making sense of it...");

    const result = pdf
      ? await apiIngestPdf(courseId, courseName, pdf, assignments)
      : await apiIngest(
          courseId,
          courseName,
          syllabusText,
          assignments,
          // Facts from an earlier visit, so rebuilding a forgotten course is free.
          cached.summary
        );

    if (result.success) {
      isIngested = true;
      saveCache({
        // For a PDF course this has to be the text the server pulled out of the
        // file, never the page text: the page is a sentence and a link, and
        // caching that would quietly replace the syllabus with nothing the next
        // time the server asked for a rebuild.
        syllabusText: pdf ? result.data.text || "" : syllabusText,
        courseName,
        assignments,
        summary: result.data.summary || cached.summary || null,
      });
      factsLoaded = false;

      if (result.data.extraction === "deferred_budget") {
        setStatus(
          "success",
          "Ready for questions. The dates and grading table will fill in tomorrow."
        );
      } else {
        setStatus("success", "Ready. Ask anything about this course.");
        setTimeout(() => setStatus("hidden", ""), 3000);
      }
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
      renderMessage("assistant", "Please wait, the syllabus is still being processed.");
      return;
    }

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
      bubble.contentEl.textContent = answer;
      scrollToBottom();
    };

    try {
      const sources = await apiChatStream(
        courseId,
        question,
        sessionId,
        appendToken,
        () => {}
      );
      if (bubble && sources && sources.length > 0) {
        bubble.el.appendChild(buildSourcesEl(sources));
        scrollToBottom();
      }
    } catch (err) {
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

      const score = document.createElement("span");
      score.className = "syllabusai-source-score";
      score.textContent = src.score;

      const body = document.createElement("p");
      body.textContent = src.content;

      wrap.appendChild(type);
      wrap.appendChild(score);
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
          <span class="syllabusai-source-score">${src.score}</span>
          <p>${escapeHtml(src.content)}</p>
        </div>`;
      });
      html += `</details>`;
    }

    bubble.innerHTML = html;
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

  // Offers a way out of a stuck state: the server was down, or the syllabus
  // changed and the cached "already ingested" flag is now wrong.
  function showRetry() {
    const status = document.getElementById("syllabusai-status");
    const button = document.createElement("button");
    button.className = "syllabusai-retry";
    button.type = "button";
    button.textContent = "Refresh this syllabus";
    button.addEventListener("click", reingest);
    status.appendChild(document.createTextNode(" "));
    status.appendChild(button);
  }

  async function reingest() {
    if (isIngesting) return;
    isIngested = false;
    factsLoaded = false;
    gradeRows = null;
    // The stored summary is dropped too, so a refresh actually re-reads the
    // syllabus rather than handing the old facts straight back to the server.
    cached = { ...cached, summary: null };
    await ingestCurrentCourse();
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
  loadCache().then(createWidget);
})();
