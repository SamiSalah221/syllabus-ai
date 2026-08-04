(function () {
  "use strict";

  // Prevent double injection
  if (document.getElementById("syllabusai-root")) return;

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

    // Also grab assignment list from the page
    const assignmentRows = doc.querySelectorAll(
      ".syllabus_assignment .detail_list td.name"
    );
    const assignments = [];
    assignmentRows.forEach((row) => {
      const text = row.textContent.trim();
      if (text) assignments.push(text);
    });

    if (assignments.length > 0) {
      syllabusText +=
        "\n\nAssignments and Events:\n" + assignments.join("\n");
    }

    return syllabusText.trim();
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
        } else if (msg.type === "done") {
          port.disconnect();
          receivedAnything ? resolve(sources) : reject(new Error("empty stream"));
        } else if (msg.type === "error") {
          port.disconnect();
          reject(new Error(msg.error || "stream failed"));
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
      });
    });
  }

  async function apiIngest(courseId, courseName, syllabusText) {
    return sendToBackground({
      type: "INGEST",
      courseId: parseInt(courseId),
      courseName,
      syllabusText,
    });
  }

  async function apiHealthCheck() {
    return sendToBackground({ type: "HEALTH_CHECK" });
  }

  async function apiSummary(courseId) {
    return sendToBackground({ type: "SUMMARY", courseId: parseInt(courseId) });
  }

  async function apiCalendarUrl(courseId) {
    return sendToBackground({ type: "CALENDAR_URL", courseId: parseInt(courseId) });
  }

  // --- Chat widget ---

  const courseId = getCourseIdFromUrl();
  if (!courseId) return; // Not on a course page

  const courseName = getCourseName();
  const sessionId = `canvas-${courseId}-${Date.now()}`;
  let isOpen = false;
  let isIngested = false;
  let isIngesting = false;

  // Check if already ingested
  chrome.storage.local.get([`ingested_${courseId}`], (result) => {
    isIngested = !!result[`ingested_${courseId}`];
  });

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
        </div>
        <div id="syllabusai-status"></div>
        <div id="syllabusai-messages"></div>
        <div id="syllabusai-facts" class="syllabusai-hidden"></div>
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
    document.getElementById("syllabusai-facts").classList.toggle("syllabusai-hidden", isChat);

    if (!isChat) loadFacts();
  }

  let factsLoaded = false;

  async function loadFacts() {
    if (factsLoaded) return;

    const panel = document.getElementById("syllabusai-facts");
    panel.textContent = "Loading course facts...";

    const result = await apiSummary(courseId);
    if (!result.success) {
      panel.textContent =
        "No course facts yet. Open the chat tab so the syllabus gets processed first.";
      return;
    }

    factsLoaded = true;
    renderFacts(panel, result.data);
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

      apiCalendarUrl(courseId).then((res) => {
        if (!res.success) return;
        const link = document.createElement("a");
        link.className = "syllabusai-calendar-link";
        link.href = res.url;
        link.textContent = "Add these to your calendar";
        link.setAttribute("download", "");
        panel.appendChild(link);
      });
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

  function sectionTitle(text) {
    const heading = document.createElement("h4");
    heading.className = "syllabusai-facts-title";
    heading.textContent = text;
    return heading;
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

  async function ingestCurrentCourse() {
    isIngesting = true;
    setStatus("loading", "Checking backend...");

    const health = await apiHealthCheck();
    if (!health.success) {
      // The most common first run problem, so say what to do about it.
      setStatus(
        "error",
        "Cannot reach the SyllabusAI server. Start it, then use Refresh below."
      );
      showRetry();
      isIngesting = false;
      return;
    }

    setStatus("loading", "Fetching syllabus from Canvas...");

    try {
      const syllabusText = await fetchSyllabus(courseId);
      if (!syllabusText) {
        setStatus("error", "No syllabus content found for this course.");
        isIngesting = false;
        return;
      }

      setStatus("loading", "Processing syllabus...");

      const result = await apiIngest(courseId, courseName, syllabusText);
      if (result.success) {
        isIngested = true;
        chrome.storage.local.set({ [`ingested_${courseId}`]: true });
        setStatus("success", "Ready. Ask anything about this course.");
        setTimeout(() => setStatus("hidden", ""), 3000);
      } else {
        setStatus("error", result.error || "Could not process this syllabus.");
        showRetry();
      }
    } catch (err) {
      setStatus("error", "Could not read the syllabus from this page.");
      showRetry();
    }

    isIngesting = false;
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
      // Streaming unavailable, fall back to the single-response endpoint.
      const result = await apiChat(courseId, question, sessionId);
      removeTyping(typingId);
      if (bubble) bubble.el.remove();

      if (result.success) {
        renderMessage("assistant", result.data.answer, result.data.sources);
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
    chrome.storage.local.remove(`ingested_${courseId}`);
    await ingestCurrentCourse();
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
  }

  // --- Initialize ---
  createWidget();
})();
