// The classes table, and "read every class".

(function () {
  "use strict";

  const model = globalThis.Dash.model;
  const { el, button, colorClass, labelOf } = globalThis.Dash.dom;
  const $ = (id) => document.getElementById(id);

  // What happened to one class, in a sentence.
  function describe(result) {
    switch (result.outcome) {
      case "read": return "Read.";
      case "read_facts_pending": return "Read for questions. Dates and grading are on their way.";
      case "busy": return "SyllabusAI is busy right now. Try again in a minute.";
      case "read_without_dates": return `Read for questions. Dates and grading fill in after ${model.when(result.resetsAt)}.`;
      case "partial": return `Only the page text was read. The attached file would not open (${result.message}).`;
      case "needs_permission": return "The attached file needs your permission to open.";
      case "no_syllabus": return "This class has no syllabus posted yet. You can add it by hand below.";
      case "signed_out": return "You are signed out of Canvas. Sign in to Canvas, then try again.";
      case "quota": return `${sentence(result.message)} It resets ${model.when(result.resetsAt)}.`;
      case "not_started": return "Not started.";
      case "removed": return "This class was removed while it was being read, so nothing was saved.";
      case "rate_limited": return "Too many requests at once. Wait a minute, then try again.";
      default:
        if (result.code === "offline") return "SyllabusAI cannot be reached. Check your connection, then try again.";
        return result.message || "Could not read this class. Try again.";
    }
  }

  function sentence(text) {
    const clean = String(text || "The allowance is used up.").trim();
    return /[.?]$/.test(clean) ? clean : `${clean}.`;
  }

  // One button per host. The click itself has to make the request, so nothing
  // is awaited before grantOrigin.
  function permissionButton(page, origin, then, focus) {
    let host = origin;
    try {
      host = new URL(origin).hostname;
    } catch (err) {
      // An unreadable origin is shown as it came.
    }
    return button(
      `Allow files from ${host}`,
      () => {
        page.grantOrigin(origin).then((granted) => granted && then());
      },
      { class: "btn grant", "data-focus": focus }
    );
  }

  // label names the class, so a screen reader hears which row the button is in.
  const link = (text, key, name, onClick, label) =>
    button(text, onClick, {
      class: "linkbtn",
      "data-focus": `${name}:${key}`,
      "data-action": name,
      "aria-label": `${text}: ${label}`,
    });

  function syllabusState(course) {
    if (!course.read) return course.manual ? "No syllabus added yet" : "Not read yet";
    const read = course.readAt ? `Read ${model.when(course.readAt)}` : "Read";
    if (course.factsPending) return `${read}. Dates and grading are on their way.`;
    if ((course.extraction || "").startsWith("deferred")) return `${read}. Dates and grading fill in later.`;
    if (course.missingFileOrigin) return `${read} without its attached file.`;
    return read;
  }

  function gradeCell(course) {
    if (course.manual) return el("td", { class: "num plain", "data-label": "Grade in Canvas" }, "Not in Canvas: no grade");
    if (!course.official) {
      const text = course.active ? "No grade yet" : "Not available";
      return el("td", { class: "num plain", "data-label": "Grade in Canvas" }, text);
    }
    return el(
      "td",
      { class: "num gr official", "data-label": "Grade in Canvas" },
      el("b", null, model.percent(course.official.score)),
      course.official.letter ? el("span", null, course.official.letter) : null
    );
  }

  function row(state, course, actions) {
    const label = labelOf(state, course.key);
    const name = model.restName(course.name, label);
    const note = state.notes.get(course.key);

    const about = el("td", { "data-label": "Syllabus" }, el("span", null, syllabusState(course)));
    if (note) about.append(el("span", { class: "row-note read-status" }, note.text));
    else if (course.problem) about.append(el("span", { class: "row-note" }, `Canvas did not answer for this class. Reload the page to try again.`));

    const acts = el("span", { class: "acts" });
    const origin = (note && note.origin) || course.missingFileOrigin;
    if (origin) {
      acts.append(permissionButton(state.page, origin, () => actions.read(course.key, false), `allow:${course.key}`));
    }
    if (course.grades.rows.length > 0) {
      acts.append(link("What if", course.key, "whatif", () => actions.whatIf(course.key), label));
    }
    if (course.manual) {
      acts.append(
        link(course.read ? "Replace the file" : "Add its syllabus", course.key, "replace", () => actions.edit(course.key, "file"), label),
        link("Rename", course.key, "rename", () => actions.edit(course.key, "name"), label),
        link("Remove", course.key, "remove", () => actions.edit(course.key, "remove"), label)
      );
    } else {
      if (course.active) {
        // aria-disabled rather than disabled, so the button can keep the focus.
        const busy = state.reading.has(course.key) || Boolean(state.run);
        const read = link(course.read ? "Read again" : "Read", course.key, "read", () => {
          if (read.getAttribute("aria-disabled") !== "true") actions.read(course.key, course.read);
        }, label);
        if (busy) read.setAttribute("aria-disabled", "true");
        acts.append(read);
      }
      if (course.read) acts.append(link("Forget", course.key, "forget", () => actions.forget(course.key), label));
    }

    return el(
      "tr",
      { "data-key": course.key },
      el(
        "td",
        null,
        el(
          "span",
          { class: `cls ${colorClass(state, course.key)}${course.manual ? " broken" : ""}` },
          el("b", null, label),
          name === label ? null : el("span", null, name)
        ),
        course.current ? null : el("span", { class: "row-note" }, "From an older term")
      ),
      gradeCell(course),
      about,
      el("td", null, acts)
    );
  }

  function renderTable(state, actions) {
    const courses = state.shown;
    const rows = $("class-rows");
    const active = document.activeElement;
    const held = rows.contains(active)
      ? { focus: active.dataset.focus, key: active.closest("tr").dataset.key }
      : null;
    rows.textContent = "";
    rows.append(...courses.map((course) => row(state, course, actions)));
    if (held) {
      // The same button, or another on the same row when that one has gone.
      const again =
        rows.querySelector(`[data-focus="${CSS.escape(held.focus || "")}"]`) ||
        rows.querySelector(`tr[data-key="${CSS.escape(held.key)}"] button`);
      if (again) again.focus();
    }
    $("class-table").hidden = courses.length === 0;

    const read = courses.filter((c) => c.read).length;
    $("classes-sum").textContent = courses.length
      ? `${read} of ${courses.length} read. Grades stay in this browser.`
      : "No classes yet. Open a course in Canvas once, or add one by hand.";
  }

  // The strip above the week. It stays after a run so the outcome can be read.
  function renderReadbar(state) {
    const unread = state.page.unread();
    const list = $("progress");
    const bar = $("readbar");
    bar.hidden = unread.length === 0 && !state.run && list.children.length === 0;
    if (state.run) return;

    $("read-all").hidden = unread.length === 0;
    $("read-all").disabled = false;
    $("readbar-text").textContent = unread.length
      ? `${model.plural(unread.length, "class has", "classes have")} not been fully read. Reading adds syllabus dates and lets you ask questions.`
      : "Your classes have been read.";
  }

  function progressLine(state, list, key, text, outcome) {
    let line = key && [...list.children].find((li) => li.dataset.key === key);
    if (!line) {
      line = el("li", key ? { "data-key": key } : null);
      list.append(line);
    }
    line.textContent = text;
    if (outcome) line.dataset.outcome = outcome;
  }

  async function readEveryClass(state, actions, continueWithoutDates = false) {
    if (state.run) return;
    const list = $("progress");
    const text = $("readbar-text");
    list.textContent = "";
    delete list.dataset.finished;
    $("run-end").textContent = "";
    $("read-on").hidden = true;
    $("readbar").hidden = false;
    state.run = new AbortController();
    $("read-all").hidden = true;
    $("cancel").hidden = false;
    $("cancel").focus();
    text.textContent = "Starting. If you close this page, classes already read are kept.";
    renderTable(state, actions);

    const named = (event) => labelOf(state, event.key);
    let run;
    try {
      run = await state.page.readEveryClass({
        signal: state.run.signal,
        continueWithoutDates,
        onProgress: (event) => {
          const count = event.total ? `${event.index + 1} of ${event.total}` : "";
          if (event.type === "waking") {
            text.textContent = "Waking SyllabusAI up. This takes a moment the first time.";
          }
          if (event.type === "reading") {
            text.textContent = `Reading ${event.name} (${count}). If you close this page, classes already read are kept.`;
            progressLine(state, list, event.key, `${named(event)}: reading now.`);
          }
          if (event.type === "waiting") {
            text.textContent = `SyllabusAI is busy. Waiting ${model.plural(Math.ceil(event.seconds), "second")} before going on.`;
          }
          if (event.type === "facts") text.textContent = `Collecting dates and grading for ${event.name} (${count}).`;
          if (event.type === "outcome") {
            progressLine(state, list, event.key, `${named(event)}: ${describe(event)}`, event.outcome);
            state.notes.set(event.key, { text: describe(event), origin: event.origin });
            if (event.outcome === "read") state.notes.delete(event.key);
            // The row says so at once. The rest is loaded when the run ends.
            const course = state.data.classes.find((c) => c.key === event.key);
            if (course && /^(read|partial)/.test(event.outcome)) {
              course.read = true;
              course.readAt = Date.now();
              course.factsPending = event.outcome === "read_facts_pending";
              renderTable(state, actions);
            }
          }
        },
      });
    } catch (err) {
      run = { results: [], stoppedBy: "failed", message: err.message };
    }

    const ends = {
      quota: () => `Stopped: the allowance for today is used up. It resets ${model.when(run.resetsAt)}.`,
      cancelled: () => "Cancelled. Classes already read are kept.",
      signed_out: () => "Stopped: you are signed out of Canvas. Sign in, then read the rest.",
      offline: () => "Stopped: SyllabusAI cannot be reached right now. Check your connection, then try again.",
      failed: () => `Stopped: ${sentence(run.message)} Try again.`,
    };
    $("run-end").textContent = ends[run.stoppedBy]
      ? ends[run.stoppedBy]()
      : run.results.length === 0 && !(run.facts && run.facts.length)
        ? "Every class has already been read."
        : "Finished.";
    $("read-on").hidden = !(run.stoppedBy === "quota" && !continueWithoutDates);
    const onCancel = document.activeElement === $("cancel");
    $("cancel").hidden = true;
    state.run = null;
    // The strip is settled at once, without waiting for Canvas to answer again.
    renderReadbar(state);
    renderTable(state, actions);
    // Cancel is gone, so the focus moves to what happened.
    if (onCancel) $("run-end").focus();
    await actions.refresh();
    list.dataset.finished = "true";
  }

  globalThis.Dash = Object.assign(globalThis.Dash, {
    classes: { describe, sentence, permissionButton, renderTable, renderReadbar, readEveryClass },
  });
})();
