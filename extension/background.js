importScripts("lib/net.js", "lib/canvas.js", "lib/courses.js", "lib/chatall.js");

// The hosted server, so the extension works the moment it is installed. No
// account, no API key, no local backend. The popup can point somewhere else for
// anyone running their own.
const DEFAULT_BACKEND_URL =
  "https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io";

// A random id generated once per browser profile. It is what keeps one student's
// syllabus separate from another's, since course ids repeat across schools. It
// is not an account: nothing about a person is derived from it or attached to it.
async function getInstallId() {
  const stored = await chrome.storage.local.get(["installId"]);
  if (stored.installId) return stored.installId;

  const installId = crypto.randomUUID();
  await chrome.storage.local.set({ installId });
  return installId;
}

// Anything pointing at the user's own machine. Version 1 shipped with localhost
// as the default and saved it, so an upgrade would otherwise keep asking a server
// that is not running and report it as being unreachable, forever.
function isLocalAddress(url) {
  return /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(url || "");
}

chrome.runtime.onInstalled.addListener(async (details) => {
  getInstallId();

  if (details.reason !== "update") return;

  await refreshRegisteredSites();

  const { backendUrl } = await chrome.storage.local.get(["backendUrl"]);
  if (isLocalAddress(backendUrl)) {
    // It was the old default rather than a choice: version 1 had no hosted
    // server to choose instead. Anyone genuinely running their own can set it
    // again in the popup, where it is now clearly an advanced option.
    await chrome.storage.local.remove("backendUrl");
  }
});

async function getSettings() {
  const stored = await chrome.storage.local.get(["backendUrl", "llmKey"]);
  return {
    backendUrl: stored.backendUrl || DEFAULT_BACKEND_URL,
    llmKey: stored.llmKey || "",
  };
}

async function buildHeaders(canvasHost) {
  const { llmKey } = await getSettings();
  const headers = {
    "Content-Type": "application/json",
    "X-Install-Id": await getInstallId(),
  };
  if (canvasHost) headers["X-Canvas-Host"] = canvasHost;
  // Optional, and only ever sent, never stored anywhere but this browser.
  if (llmKey) headers["X-LLM-Key"] = llmKey;
  return headers;
}

// Turns a refusal into a code and a sentence, see lib/net.js.
const { readError, originPattern, retryBusy, streamError } = SyllabusAI.net;

const OFFLINE_MESSAGE =
  "SyllabusAI cannot be reached right now. Check your connection and try again.";

// The hosted server sleeps when nobody is using it and takes half a minute or so
// to come back. That is longer than a service worker is allowed to sit waiting on
// one request, so a single long fetch gets killed and looks like the server being
// down. Several shorter attempts survive it, and the first one is usually what
// wakes the server anyway.
const WAKE_ATTEMPTS = 5;
const ATTEMPT_TIMEOUT_MS = 20000;
const BETWEEN_ATTEMPTS_MS = 3000;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function wakeBackend(backendUrl) {
  for (let attempt = 0; attempt < WAKE_ATTEMPTS; attempt += 1) {
    try {
      const response = await fetch(`${backendUrl}/health`, {
        signal: AbortSignal.timeout(ATTEMPT_TIMEOUT_MS),
      });
      if (response.ok) return true;
    } catch (err) {
      // A timeout here is the expected shape of "still waking up".
    }
    await sleep(BETWEEN_ATTEMPTS_MS);
  }
  return false;
}

async function apiRequest(endpoint, method, body, canvasHost) {
  const { backendUrl } = await getSettings();

  try {
    const options = { method, headers: await buildHeaders(canvasHost) };
    if (body) options.body = JSON.stringify(body);

    const response = await fetch(`${backendUrl}${endpoint}`, options);

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      return { success: false, ...readError(response.status, payload) };
    }

    return { success: true, data: await response.json() };
  } catch (err) {
    return { success: false, code: "offline", error: OFFLINE_MESSAGE };
  }
}

function ingestBody(message) {
  return {
    course_id: parseInt(message.courseId, 10),
    course_name: message.courseName,
    syllabus_text: message.syllabusText,
    assignments: message.assignments || [],
    // Facts this server extracted on an earlier visit. Handing them back means
    // rebuilding a course the server has forgotten costs no model call at all.
    summary: message.summary || null,
  };
}

// The hosted server scales to zero and loses its index, which is normal rather
// than exceptional. When it says a course is unknown, rebuild it from what this
// browser already has and ask again. The student sees a slightly slower answer
// and nothing else.
async function withReingest(message, attempt) {
  const first = await attempt();
  if (first.success || first.code !== "no_course_data") return first;
  if (!message.syllabusText) return first;

  const rebuilt = await apiRequest(
    "/ingest/text",
    "POST",
    ingestBody(message),
    message.canvasHost
  );
  if (!rebuilt.success) return first;

  return attempt();
}

// One question about one course, waiting out a busy model.
async function streamChatPatiently(port, message) {
  let gone = false;
  port.onDisconnect.addListener(() => {
    gone = true;
  });
  await retryBusy((post) => streamChat({ postMessage: post }, message), {
    post: (event) => {
      if (!gone) port.postMessage(event);
    },
    wait: waitAwake,
    stopped: () => gone,
  });
}

async function streamChat(port, message) {
  const { backendUrl } = await getSettings();

  const open = async () =>
    fetch(`${backendUrl}/chat/stream`, {
      method: "POST",
      headers: await buildHeaders(message.canvasHost),
      body: JSON.stringify({
        question: message.question,
        course_id: parseInt(message.courseId, 10),
        session_id: message.sessionId,
      }),
    });

  try {
    let response = await open();

    if (response.status === 404 && message.syllabusText) {
      const payload = await response.json().catch(() => ({}));
      const failure = readError(404, payload);
      if (failure.code === "no_course_data") {
        const rebuilt = await apiRequest(
          "/ingest/text",
          "POST",
          ingestBody(message),
          message.canvasHost
        );
        if (rebuilt.success) {
          port.postMessage({ type: "reingested", summary: rebuilt.data.summary });
          response = await open();
        }
      }
    }

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      port.postMessage({ type: "error", ...readError(response.status, payload) });
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      // SSE frames are separated by a blank line.
      const frames = buffer.split("\n\n");
      buffer = frames.pop();

      for (const frame of frames) {
        const line = frame.trim();
        if (!line.startsWith("data: ")) continue;

        const payload = line.slice("data: ".length);
        if (payload === "[DONE]") {
          port.postMessage({ type: "done" });
          return;
        }

        try {
          const event = JSON.parse(payload);
          port.postMessage(event.type === "error" ? streamError(event) : event);
        } catch (err) {
          // A partial frame is not fatal, skip it.
        }
      }
    }

    port.postMessage({ type: "done" });
  } catch (err) {
    port.postMessage({ type: "error", code: "offline", error: OFFLINE_MESSAGE });
  }
}

// Plenty of courses have a syllabus page that is one link to a PDF. The page
// downloads the file with the student's own session and hands the bytes over as
// text, since messages to a worker are JSON.
// What the first bytes say the file is. The server decides for itself, but a
// blob that claims to be a PDF when it is a Word document is a confusing thing
// to send, and the name matters when a failure has to be explained.
function describeBytes(bytes) {
  const header = String.fromCharCode.apply(null, bytes.subarray(0, 5));
  if (header === "%PDF-") return { type: "application/pdf", extension: "pdf" };
  if (header.slice(0, 2) === "PK") {
    return {
      type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      extension: "docx",
    };
  }
  return { type: "application/octet-stream", extension: "bin" };
}

async function ingestPdf(message) {
  const { backendUrl } = await getSettings();

  try {
    const form = new FormData();
    form.append("course_id", String(parseInt(message.courseId, 10)));
    form.append("course_name", message.courseName);
    // The page usually says something the attachment does not, so both go.
    form.append("extra_text", message.pageText || "");
    // Due dates read straight off Canvas, which beat any date a model finds in
    // prose. These were dropped here for every file based course, so a syllabus
    // that happened to be a PDF lost every real deadline it had.
    if (message.assignments && message.assignments.length) {
      form.append("assignments", JSON.stringify(message.assignments));
    }

    (message.pdfList || []).forEach((encoded, index) => {
      const binary = atob(encoded);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
      const kind = describeBytes(bytes);
      form.append(
        "files",
        new Blob([bytes], { type: kind.type }),
        `attachment-${index + 1}.${kind.extension}`
      );
    });

    const headers = await buildHeaders(message.canvasHost);
    // FormData sets its own content type with the multipart boundary.
    delete headers["Content-Type"];

    // This install can be newer than the server it is talking to, which is a
    // thing to survive rather than an error to show a student. What an older
    // server actually answers is not obvious: see lib/net.js.
    let response = await fetch(`${backendUrl}/ingest/files`, {
      method: "POST",
      headers,
      body: form,
    });

    if (!response.ok) {
      const refusal = await response.clone().json().catch(() => ({}));
      if (SyllabusAI.net.lacksFilesRoute(response.status, refusal)) {
        response = await fetch(`${backendUrl}/ingest/pdf`, {
          method: "POST",
          headers,
          body: form,
        });
      }
    }

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      return { success: false, ...readError(response.status, payload) };
    }

    return { success: true, data: await response.json() };
  } catch (err) {
    return { success: false, code: "offline", error: OFFLINE_MESSAGE };
  }
}

// Downloading a course file has to happen here rather than in the page.
//
// Canvas answers /courses/x/files/y/download with a redirect to its own file
// service, inst-fs-*.inscloudgate.net, and a content script is subject to the
// same origin policy exactly like the page it runs in: host permissions do not
// change that, by design. So the fetch throws "Failed to fetch" and every
// attached syllabus reads as unreadable. A service worker with host permissions
// is not subject to it, which is the whole reason this function is over here.
//
// The cookie goes with the request because the file belongs to the student and
// Canvas will not hand it over otherwise.
async function fetchCourseFile(url) {
  const client = SyllabusAI.canvas.createClient({
    origin: new URL(url).origin,
    fetch: (target, options) => fetch(target, options),
    credentials: "include",
  });

  try {
    return { success: true, data: await client.fetchDocument(url) };
  } catch (err) {
    if (err instanceof SyllabusAI.canvas.CanvasError) {
      return { success: false, error: err.message };
    }

    // A worker fetch fails this way when the redirect lands on a host this
    // extension has no permission for. Naming that host is what lets the
    // student allow it.
    const origin = await blockedOrigin(client, url);
    if (origin) {
      return {
        success: false,
        code: "file_host_permission",
        origin,
        error: `SyllabusAI does not have permission to open files from ${new URL(origin).hostname} yet.`,
      };
    }
    return {
      success: false,
      error: `could not reach ${new URL(url).host} for that file (${err.message || err})`,
    };
  }
}

// The redirect itself cannot be inspected from a browser, so Canvas is asked
// where the file lives. Returns that origin only if it is not allowed yet.
async function blockedOrigin(client, url) {
  try {
    const fileId = SyllabusAI.canvas.fileIdOf(url);
    const target = fileId ? await client.publicFileUrl(fileId) : url;
    if (!target) return null;
    const allowed = await chrome.permissions.contains({ origins: [originPattern(target)] });
    return allowed ? null : new URL(target).origin;
  } catch (err) {
    return null;
  }
}

function openAllClasses(query = "") {
  return chrome.tabs.create({ url: chrome.runtime.getURL("dashboard.html") + query });
}

// Sites a student turned on by hand were registered with the script list of the
// version they had then, and an update has to bring that list up to date.
async function refreshRegisteredSites() {
  const registered = await chrome.scripting.getRegisteredContentScripts();
  const stale = registered.filter((script) => script.id.startsWith("site-"));
  if (stale.length === 0) return;
  await chrome.scripting.updateContentScripts(
    stale.map((script) => ({ id: script.id, js: SyllabusAI.courses.CONTENT_SCRIPTS }))
  );
}

// A worker with nothing happening is stopped after thirty seconds, so a long
// wait has to keep touching the extension API.
async function waitAwake(ms) {
  for (let waited = 0; waited < ms; waited += 10000) {
    await sleep(Math.min(10000, ms - waited));
    await chrome.runtime.getPlatformInfo();
  }
}

async function streamAllCourses(port, message) {
  const { backendUrl } = await getSettings();
  const store = SyllabusAI.courses.createStore(chrome.storage.local);
  const abort = new AbortController();
  let gone = false;
  port.onDisconnect.addListener(() => {
    gone = true;
    abort.abort();
  });

  const post = (event) => {
    if (!gone) port.postMessage(event);
  };
  const keyOf = (course) => SyllabusAI.courses.keyFor(course.canvas_host, course.course_id);

  try {
    await SyllabusAI.chatall.askAll({
      question: message.question,
      sessionId: message.sessionId,
      courses: message.courses,
      post,
      wait: waitAwake,
      stopped: () => gone,
      open: async (body) =>
        fetch(`${backendUrl}/chat/courses/stream`, {
          method: "POST",
          headers: await buildHeaders(),
          body: JSON.stringify(body),
          signal: abort.signal,
        }),
      load: (course) => store.get(keyOf(course)),
      rebuild: async (course, entry) => {
        const rebuilt = await apiRequest(
          "/ingest/text",
          "POST",
          ingestBody({
            courseId: course.course_id,
            courseName: entry.courseName || course.course_name,
            syllabusText: entry.syllabusText,
            assignments: entry.assignments,
            summary: entry.summary,
          }),
          course.canvas_host
        );
        if (rebuilt.success && rebuilt.data.summary) {
          await store.update(keyOf(course), { summary: rebuilt.data.summary });
        }
        return rebuilt;
      },
    });
  } catch (err) {
    post({ type: "error", code: "offline", error: OFFLINE_MESSAGE });
  }
}

// The calendar has to be fetched rather than linked. A plain download link
// carries no headers, so the server would look in the shared namespace and find
// nothing. The file comes back as text and the page turns it into a download.
async function fetchCalendar(message) {
  const { backendUrl } = await getSettings();

  try {
    const response = await fetch(
      `${backendUrl}/courses/${message.courseId}/deadlines.ics`,
      { headers: await buildHeaders(message.canvasHost) }
    );

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      return { success: false, ...readError(response.status, payload) };
    }

    return { success: true, ics: await response.text() };
  } catch (err) {
    return { success: false, code: "offline", error: OFFLINE_MESSAGE };
  }
}

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "syllabusai-chat") return;
  port.onMessage.addListener((message) => {
    if (message.type === "CHAT_STREAM") {
      streamChatPatiently(port, message);
    }
    if (message.type === "CHAT_ALL_STREAM") {
      streamAllCourses(port, message);
    }
  });
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === "GRANT_ORIGIN") {
    // Asked before anything is awaited, while the click that sent this still
    // counts. A content script cannot ask for itself, and where Chrome does not
    // carry the click across, the page with its own button does the asking.
    chrome.permissions.request({ origins: [originPattern(message.origin)] }).then(
      (granted) => sendResponse({ success: granted }),
      () => {
        openAllClasses(`?grant=${encodeURIComponent(message.origin)}`);
        sendResponse({ success: false, code: "opened_page" });
      }
    );
    return true;
  }

  if (message.type === "OPEN_ALL_CLASSES") {
    openAllClasses().then(() => sendResponse({ success: true }));
    return true;
  }

  if (message.type === "CHAT") {
    withReingest(message, () =>
      apiRequest(
        "/chat",
        "POST",
        {
          question: message.question,
          course_id: parseInt(message.courseId, 10),
          session_id: message.sessionId,
        },
        message.canvasHost
      )
    ).then(sendResponse);
    return true; // Keep message channel open for async response
  }

  if (message.type === "INGEST") {
    apiRequest("/ingest/text", "POST", ingestBody(message), message.canvasHost).then(
      sendResponse
    );
    return true;
  }

  if (message.type === "FETCH_FILE") {
    fetchCourseFile(message.url)
      .then(sendResponse)
      .catch((err) => sendResponse({ success: false, error: String(err.message || err) }));
    return true;
  }

  if (message.type === "INGEST_FILES" || message.type === "INGEST_PDF") {
    ingestPdf(message).then(sendResponse);
    return true;
  }

  if (message.type === "SUMMARY") {
    apiRequest(
      `/courses/${message.courseId}/summary`,
      "GET",
      null,
      message.canvasHost
    ).then(sendResponse);
    return true;
  }

  if (message.type === "CALENDAR_FILE") {
    fetchCalendar(message).then(sendResponse);
    return true;
  }

  if (message.type === "HEALTH_CHECK") {
    apiRequest("/health", "GET").then(sendResponse);
    return true;
  }

  if (message.type === "WAKE") {
    // Called before the first real request so the wait happens under a message
    // that explains it, rather than looking like a failure.
    getSettings()
      .then(({ backendUrl }) => wakeBackend(backendUrl))
      .then((awake) =>
        sendResponse(
          awake ? { success: true } : { success: false, code: "offline", error: OFFLINE_MESSAGE }
        )
      );
    return true;
  }

  return false;
});
