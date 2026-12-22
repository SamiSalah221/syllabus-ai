importScripts("lib/net.js");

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

// The server answers a quota refusal and a missing course with a code rather
// than prose, because the widget reacts to them differently: one is shown to the
// student, the other is repaired without them noticing.
function readError(status, payload) {
  const detail = payload && payload.detail;
  if (detail && typeof detail === "object" && detail.code) {
    return { code: detail.code, error: detail.detail, retryAt: detail.retry_at };
  }
  return { code: `http_${status}`, error: (detail || `HTTP ${status}`).toString() };
}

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
          port.postMessage(JSON.parse(payload));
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
  let response;
  try {
    response = await fetch(url, { credentials: "include" });
  } catch (err) {
    // A worker fetch fails this way when the redirect lands on a host this
    // extension has no permission for. Naming the host is the difference
    // between a fixable report and "it does not work".
    let host = "that server";
    try {
      host = new URL(url).host;
    } catch (ignored) {
      host = "that server";
    }
    return {
      success: false,
      error: `could not reach ${host} for that file (${err.message || err})`,
    };
  }

  if (!response.ok) {
    return { success: false, error: `that file returned ${response.status}` };
  }

  const buffer = await response.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  const header = String.fromCharCode.apply(null, bytes.subarray(0, 5));

  // A preview URL answers with a page rather than a file, and sending that on
  // would fail later as an unreadable document, which says nothing useful.
  const isDocument = header === "%PDF-" || header.slice(0, 2) === "PK";
  if (!isDocument) {
    const type = (response.headers.get("content-type") || "").split(";")[0];
    return {
      success: false,
      error: `that link gave back ${type || "something"} rather than a document`,
    };
  }

  // Messages to and from a service worker are JSON, so the bytes travel as text.
  let binary = "";
  for (let i = 0; i < bytes.length; i += 8192) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
  }

  return { success: true, data: { base64: btoa(binary), bytes: bytes.length } };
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
      streamChat(port, message);
    }
  });
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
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
