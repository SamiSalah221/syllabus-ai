const DEFAULT_BACKEND_URL =
  "https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io";

document.addEventListener("DOMContentLoaded", () => {
  const urlInput = document.getElementById("backend-url");
  const keyInput = document.getElementById("llm-key");
  const saveBtn = document.getElementById("save-btn");
  const saveKeyBtn = document.getElementById("save-key-btn");
  const resetBtn = document.getElementById("reset-btn");
  const statusDot = document.getElementById("status-dot");
  const statusText = document.getElementById("status-text");

  chrome.storage.local.get(["backendUrl", "llmKey"], (result) => {
    urlInput.value = result.backendUrl || DEFAULT_BACKEND_URL;
    keyInput.value = result.llmKey || "";
    checkHealth(urlInput.value);
  });

  saveBtn.addEventListener("click", () => {
    const url = urlInput.value.trim().replace(/\/+$/, "");
    chrome.storage.local.set({ backendUrl: url || DEFAULT_BACKEND_URL }, () => {
      urlInput.value = url || DEFAULT_BACKEND_URL;
      checkHealth(urlInput.value);
    });
  });

  saveKeyBtn.addEventListener("click", () => {
    const key = keyInput.value.trim();
    chrome.storage.local.set({ llmKey: key }, () => {
      saveKeyBtn.textContent = "Saved";
      setTimeout(() => (saveKeyBtn.textContent = "Save"), 1500);
    });
  });

  resetBtn.addEventListener("click", () => {
    chrome.storage.local.set({ backendUrl: DEFAULT_BACKEND_URL }, () => {
      urlInput.value = DEFAULT_BACKEND_URL;
      checkHealth(DEFAULT_BACKEND_URL);
    });
  });

  async function checkHealth(backendUrl) {
    statusDot.className = "status-dot";
    statusText.textContent = "Checking...";

    const isDefault = backendUrl === DEFAULT_BACKEND_URL;

    try {
      const resp = await fetch(`${backendUrl}/health`, { method: "GET" });
      if (resp.ok) {
        statusDot.classList.add("online");
        statusText.textContent = isDefault ? "Ready to use" : "Connected";
      } else {
        statusDot.classList.add("offline");
        statusText.textContent = `Server error (HTTP ${resp.status})`;
      }
    } catch {
      statusDot.classList.add("offline");
      // The hosted server sleeps when nobody is using it, so the first request
      // after a quiet spell can time out. That is not the same as being broken.
      statusText.textContent = isDefault
        ? "Waking up, give it a moment"
        : "Cannot reach that server";
    }
  }
});
