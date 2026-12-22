// The "all my classes" page. lib/page.js does the work; this loads it, keeps
// what the page remembers between redraws, and joins the parts in page/.

(function () {
  "use strict";

  const { model, dom, week, classes, sheets } = globalThis.Dash;
  const $ = (id) => document.getElementById(id);
  const COLOR_KEY = "classColors";

  const state = {
    page: globalThis.SyllabusAI.page.createPage({
      chrome,
      fetch: (url, options) => fetch(url, options),
      parseHtml: (html) => new DOMParser().parseFromString(html, "text/html"),
    }),
    data: null,
    shown: [],
    labels: new Map(),
    colors: {},
    offset: 0,
    loadedAt: 0,
    blank: false,
    allLater: false,
    run: null,
    asking: false,
    notes: new Map(), // key -> { text, origin }: what happened to a class
    reading: new Set(),
    whatIf: new Map(), // key -> typed scores and target, never stored
  };
  const sessionId = `all-${Date.now()}`;
  let loading = null;
  let again = false;

  const actions = {
    refresh,
    redraw,
    read,
    forget,
    whatIf: (key) => sheets.openWhatIf(state, key),
    edit: (key, intent) => sheets.openAdd(state, key, intent),
    add: () => sheets.openAdd(state),
  };

  // Draws from what is already loaded, and puts focus back where it was.
  function redraw() {
    if (!state.data) return;
    const active = document.activeElement;
    const name = active && active.dataset && active.dataset.focus;

    week.renderWeek(state, actions);
    classes.renderTable(state, actions);
    classes.renderReadbar(state);
    renderProblems();

    const count = state.shown.filter((c) => c.read).length;
    const many = count === 2 ? "both" : `all ${model.spoken(Math.min(count, 15))}`;
    $("question").placeholder = count > 1 ? `Ask ${many} classes a question` : "Ask your classes a question";

    if (name && document.activeElement === document.body) {
      const node = document.querySelector(`[data-focus="${CSS.escape(name)}"]`);
      if (node) node.focus();
    }
  }

  function notice(code, title, text, extra) {
    return dom.el(
      "div",
      { class: "notice", "data-code": code },
      dom.icon("info"),
      dom.el("p", null, dom.el("strong", null, title), ` ${text}`),
      ...extra
    );
  }

  function renderProblems() {
    const box = $("problems");
    box.textContent = "";
    if (!navigator.onLine) {
      box.append(notice("offline", "You are offline.", "What was saved is shown. Connect again to refresh.", []));
    }
    for (const problem of state.data.problems) {
      const href = model.webUrl(problem.origin);
      const host = href ? new URL(href).hostname : problem.origin;
      const open = href
        ? dom.el("a", { class: "btn", href, target: "_blank", rel: "noopener" }, "Open Canvas")
        : null;
      const retry = dom.button("Try again", () => refresh(), { "data-focus": `retry:${problem.origin}` });
      if (problem.code === "signed_out") {
        box.append(
          notice(
            problem.code,
            "You are signed out of Canvas.",
            `Sign in at ${host} to see grades and new assignments. Saved syllabus dates are still here.`,
            [open, retry].filter(Boolean)
          )
        );
      } else {
        box.append(
          notice(problem.code, `${host} could not be reached.`, "Check your connection, then try again.", [retry])
        );
      }
    }
  }

  async function assignColors(courses) {
    const saved = (await chrome.storage.local.get(COLOR_KEY))[COLOR_KEY] || {};
    const colors = model.assignColors(courses.map((c) => c.key), saved);
    if (Object.keys(colors).length !== Object.keys(saved).length) {
      await chrome.storage.local.set({ [COLOR_KEY]: colors });
    }
    return colors;
  }

  async function load() {
    const includeOlder = $("older").checked;
    const data = await state.page.load({ includeOlder });
    state.colors = await assignColors(data.classes);
    state.labels = model.labelsFor(data.classes);
    if (state.data) state.offset = model.keptOffset(state.offset, state.data.timeline.today, data.timeline.today);
    state.data = data;
    state.shown = data.classes.filter((c) => c.current || includeOlder);
    state.loadedAt = Date.now();
    state.blank = !state.shown.some((c) => c.read) && data.timeline.items.length === 0;
    redraw();
  }

  // One load at a time. Asking during one runs one more after it.
  function refresh() {
    if (loading) {
      again = true;
      return loading;
    }
    loading = (async () => {
      do {
        again = false;
        await load();
      } while (again);
    })()
      .catch((err) => {
        console.error("[SyllabusAI]", err);
        $("week-sum").textContent = "Your classes could not be loaded. Reload this page to try again.";
      })
      .finally(() => {
        loading = null;
        document.body.dataset.loaded = "true";
      });
    return loading;
  }

  // Quietly bring records from an earlier version up to date, then carry on
  // collecting dates and grading left over from last time.
  async function catchUp() {
    if ((await state.page.upgradeRecords()) > 0) await refresh();
    if (state.run || (await state.page.pendingFacts()).length === 0) return;
    const status = $("facts-status");
    status.textContent = "Collecting dates and grading.";
    const run = await state.page.collectFacts({
      onProgress: (event) => {
        if (event.type === "waiting") {
          status.textContent = `SyllabusAI is busy. Next class in ${model.plural(event.seconds, "second")}.`;
        }
        if (event.type === "facts") status.textContent = `Collecting dates and grading for ${event.name}.`;
        if (event.type === "outcome") refresh();
      },
    });
    const stopped = {
      quota: `The allowance for today is used up. Dates and grading fill in ${run.resetsAt ? model.when(run.resetsAt) : "tomorrow"}.`,
      offline: "SyllabusAI cannot be reached. Dates and grading will be collected next time.",
    };
    status.textContent = stopped[run.stoppedBy] || "";
  }

  async function read(key, deep) {
    if (state.reading.has(key)) return;
    state.reading.add(key);
    state.notes.set(key, { text: "Reading." });
    redraw();
    let result;
    try {
      result = await state.page.readClass(key, { deep });
    } catch (err) {
      result = { outcome: err.code === "signed_out" ? "signed_out" : "failed", message: err.message };
    }
    state.reading.delete(key);
    if (result.outcome === "read") state.notes.delete(key);
    else if (result.outcome !== "removed") state.notes.set(key, { text: classes.describe(result), origin: result.origin });
    else state.notes.delete(key);
    $("announce").textContent = `${dom.labelOf(state, key)}: ${classes.describe(result)}`;
    if (/^(read|partial|needs_permission|removed)/.test(result.outcome)) await refresh();
    else redraw();
    if (result.outcome === "read_facts_pending") catchUp();
  }

  async function forget(key) {
    await state.page.forgetClass(key);
    state.notes.delete(key);
    await refresh();
    // The button pressed is gone, so focus stays on the class it was about.
    const row = document.querySelector(`#class-rows tr[data-key="${CSS.escape(key)}"]`);
    const next = (row && row.querySelector("button")) || $("add-open");
    next.focus();
    $("announce").textContent = `${dom.labelOf(state, key)}: forgotten.`;
  }

  function moveTo(offset) {
    state.offset = offset;
    state.allLater = false;
    redraw();
  }

  // Reached from the panel when Chrome would not ask for permission from there.
  function offerGrant() {
    const wanted = model.webUrl(new URLSearchParams(location.search).get("grant"));
    if (!wanted) return;
    const box = $("grant");
    box.hidden = false;
    const text = dom.el(
      "p",
      null,
      "A syllabus file is kept on another site. Allow it, then return to your course and read it again."
    );
    const allow = classes.permissionButton(
      state.page,
      wanted,
      () => {
        box.textContent = "Allowed. Return to your course and read it again.";
      },
      "grant"
    );
    box.append(text, allow);
  }

  sheets.wire(state, actions);
  $("week-prev").addEventListener("click", () => moveTo(state.offset - 1));
  $("week-next").addEventListener("click", () => moveTo(state.offset + 1));
  $("week-now").addEventListener("click", () => moveTo(0));
  $("older").addEventListener("change", refresh);
  $("read-all").addEventListener("click", () => classes.readEveryClass(state, actions));
  $("read-on").addEventListener("click", () => classes.readEveryClass(state, actions, true));
  $("cancel").addEventListener("click", () => {
    if (!state.run) return;
    state.run.abort();
    // A class already being read finishes first.
    $("readbar-text").textContent = "Cancelling.";
  });
  $("ask").addEventListener("submit", (event) => {
    event.preventDefault();
    sheets.ask(state, sessionId);
  });
  // A tab left open goes stale. Loading again redraws the week and the table
  // and leaves what is typed, an open sheet and the week shown as they are.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || !state.data) return;
    const day = globalThis.SyllabusAI.timeline.localDay(new Date(), Intl.DateTimeFormat().resolvedOptions().timeZone);
    if (model.isStale(state.loadedAt, state.data.timeline.today, Date.now(), day)) refresh();
  });
  window.addEventListener("online", () => refresh());
  window.addEventListener("offline", () => state.data && renderProblems());

  offerGrant();
  refresh().then(catchUp);
})();
