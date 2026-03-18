const DEFAULT_BACKEND_URL = "http://localhost:8000";

document.addEventListener("DOMContentLoaded", () => {
  const urlInput = document.getElementById("backend-url");
  const saveBtn = document.getElementById("save-btn");
  const statusDot = document.getElementById("status-dot");
  const statusText = document.getElementById("status-text");

  // Load saved URL
  chrome.storage.local.get(["backendUrl"], (result) => {
    urlInput.value = result.backendUrl || DEFAULT_BACKEND_URL;
    checkHealth(urlInput.value);
  });

  // Save URL
  saveBtn.addEventListener("click", () => {
    const url = urlInput.value.trim().replace(/\/+$/, "");
    chrome.storage.local.set({ backendUrl: url }, () => {
      checkHealth(url);
    });
  });

  async function checkHealth(backendUrl) {
    statusDot.className = "status-dot";
    statusText.textContent = "Checking...";

    try {
      const resp = await fetch(`${backendUrl}/health`, { method: "GET" });
      if (resp.ok) {
        statusDot.classList.add("online");
        statusText.textContent = "Backend is running";
      } else {
        statusDot.classList.add("offline");
        statusText.textContent = `Backend error (HTTP ${resp.status})`;
      }
    } catch {
      statusDot.classList.add("offline");
      statusText.textContent = "Backend is not running";
    }
  }
});
