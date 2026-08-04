const DEFAULT_BACKEND_URL = "http://localhost:8000";

async function getBackendUrl() {
  return new Promise((resolve) => {
    chrome.storage.local.get(["backendUrl"], (result) => {
      resolve(result.backendUrl || DEFAULT_BACKEND_URL);
    });
  });
}

async function apiRequest(endpoint, method, body) {
  const backendUrl = await getBackendUrl();
  const url = `${backendUrl}${endpoint}`;

  try {
    const options = {
      method,
      headers: { "Content-Type": "application/json" },
    };
    if (body) {
      options.body = JSON.stringify(body);
    }

    const response = await fetch(url, options);

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      return {
        success: false,
        error: errorData.detail || `HTTP ${response.status}`,
      };
    }

    const data = await response.json();
    return { success: true, data };
  } catch (err) {
    return {
      success: false,
      error: err.message.includes("fetch")
        ? "Backend is not running. Start the SyllabusAI server."
        : err.message,
    };
  }
}

// Streaming chat over a long-lived port. The content script opens a port per
// question; we forward sources, then each token, then a done signal. Any failure
// is reported over the same port so the caller can fall back to /chat.
async function streamChat(port, message) {
  const backendUrl = await getBackendUrl();

  try {
    const response = await fetch(`${backendUrl}/chat/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: message.question,
        course_id: message.courseId,
        session_id: message.sessionId,
      }),
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      port.postMessage({
        type: "error",
        error: errorData.detail || `HTTP ${response.status}`,
      });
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
    port.postMessage({
      type: "error",
      error: err.message.includes("fetch")
        ? "Backend is not running. Start the SyllabusAI server."
        : err.message,
    });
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
    apiRequest("/chat", "POST", {
      question: message.question,
      course_id: message.courseId,
      session_id: message.sessionId,
    }).then(sendResponse);
    return true; // Keep message channel open for async response
  }

  if (message.type === "INGEST") {
    apiRequest("/ingest/text", "POST", {
      course_id: message.courseId,
      course_name: message.courseName,
      syllabus_text: message.syllabusText,
    }).then(sendResponse);
    return true;
  }

  if (message.type === "SUMMARY") {
    apiRequest(`/courses/${message.courseId}/summary`, "GET").then(sendResponse);
    return true;
  }

  if (message.type === "CALENDAR_URL") {
    getBackendUrl().then((backendUrl) => {
      sendResponse({
        success: true,
        url: `${backendUrl}/courses/${message.courseId}/deadlines.ics`,
      });
    });
    return true;
  }

  if (message.type === "HEALTH_CHECK") {
    apiRequest("/health", "GET").then(sendResponse);
    return true;
  }

  return false;
});
