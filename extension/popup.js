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

  const isLocal = (url) =>
    /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(url || "");

  chrome.storage.local.get(["backendUrl", "llmKey"], (result) => {
    urlInput.value = result.backendUrl || DEFAULT_BACKEND_URL;
    keyInput.value = result.llmKey || "";

    // Carried over from a version that ran against your own machine. Nothing is
    // listening there now, so every request fails and reads as being offline.
    if (isLocal(result.backendUrl)) {
      showStaleServerNotice(result.backendUrl);
    }

    checkHealth(urlInput.value);
  });

  function showStaleServerNotice(current) {
    const notice = document.getElementById("stale-notice");
    const text = document.getElementById("stale-text");
    const fix = document.getElementById("stale-fix");

    text.textContent = `SyllabusAI is still pointed at ${current}, from an older version that needed a server on your own computer. That is why it cannot be reached.`;
    notice.hidden = false;

    fix.addEventListener("click", () => {
      chrome.storage.local.set({ backendUrl: DEFAULT_BACKEND_URL }, () => {
        urlInput.value = DEFAULT_BACKEND_URL;
        notice.hidden = true;
        checkHealth(DEFAULT_BACKEND_URL);
      });
    });
  }

  document.getElementById("all-classes").addEventListener("click", () => {
    chrome.tabs.create({ url: chrome.runtime.getURL("dashboard.html") });
  });

  // A course read before a fix went in keeps whatever it got at the time, and
  // nothing about it looks wrong from the outside. This is the way out for all
  // of them at once, rather than visiting each course and refreshing it.
  setUpForgetAll();

  function setUpForgetAll() {
    const count = document.getElementById("saved-count");
    const button = document.getElementById("forget-all");

    const describe = () =>
      chrome.storage.local.get(null, (all) => {
        // Classes added by hand are not counted or cleared: there is nowhere to
        // read them from again.
        const courses = SyllabusAI.courses.forgettableKeys(all);
        count.textContent =
          courses.length === 0
            ? "None saved yet."
            : `${courses.length} saved in this browser. Clearing them means each course is read fresh the next time you open it, which is what you want after an update.`;
        button.disabled = courses.length === 0;
      });

    describe();

    button.addEventListener("click", () => {
      chrome.storage.local.get(null, (all) => {
        const courses = SyllabusAI.courses.forgettableKeys(all);
        chrome.storage.local.remove(courses, () => {
          button.textContent = "Cleared";
          setTimeout(() => (button.textContent = "Read them all again next time"), 1800);
          describe();
        });
      });
    });
  }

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

  // Every school picks its own Canvas address. The common ones are in the
  // manifest, but a self hosted instance can be at anything, so the rest are
  // turned on one at a time by the person who is actually on that site.
  setUpSiteEnabling();

  async function setUpSiteEnabling() {
    const section = document.getElementById("site-section");
    const note = document.getElementById("site-note");
    const button = document.getElementById("enable-site-btn");

    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.url || !tab.url.startsWith("https://")) return;

    const origin = new URL(tab.url).origin;
    const host = new URL(tab.url).hostname;

    // Already covered by the manifest, so there is nothing to ask for.
    if (host.endsWith(".instructure.com") || host === "canvas.asu.edu") return;

    const pattern = `${origin}/*`;
    const granted = await chrome.permissions.contains({ origins: [pattern] });

    if (granted) {
      note.textContent = `SyllabusAI is on for ${host}. Open a course page and refresh.`;
      button.hidden = true;
      section.hidden = false;
      return;
    }

    note.textContent = `Is ${host} your school's Canvas? Turn it on and SyllabusAI will work there too.`;
    button.hidden = false;
    section.hidden = false;

    button.addEventListener("click", async () => {
      // Has to happen in the click itself: Chrome refuses a permission request
      // that is not tied to something the user just did.
      const ok = await chrome.permissions.request({ origins: [pattern] });
      if (!ok) {
        note.textContent = "Left off. You can turn it on any time.";
        return;
      }

      await registerSite(origin, pattern);
      note.textContent = `On for ${host}. Refresh the course page to see it.`;
      button.hidden = true;
    });
  }

  async function registerSite(origin, pattern) {
    const id = `site-${origin}`;
    try {
      const existing = await chrome.scripting.getRegisteredContentScripts({ ids: [id] });
      if (existing.length > 0) {
        await chrome.scripting.updateContentScripts([{ id, js: SyllabusAI.courses.CONTENT_SCRIPTS }]);
        return;
      }
    } catch (err) {
      // Nothing registered under that id yet, which is the normal case.
    }

    await chrome.scripting.registerContentScripts([
      {
        id,
        matches: [`${origin}/courses/*`],
        js: SyllabusAI.courses.CONTENT_SCRIPTS,
        css: ["content.css"],
        runAt: "document_idle",
        persistAcrossSessions: true,
      },
    ]);
  }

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
