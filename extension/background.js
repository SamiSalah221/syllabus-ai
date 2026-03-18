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

  if (message.type === "HEALTH_CHECK") {
    apiRequest("/health", "GET").then(sendResponse);
    return true;
  }

  return false;
});
