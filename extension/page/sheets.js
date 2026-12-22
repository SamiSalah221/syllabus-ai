// The two side sheets (what if, answer) and the dialog for a class added by
// hand. Grades and typed scores stay in memory and are never stored.

(function () {
  "use strict";

  const model = globalThis.Dash.model;
  const { el, button, icon, colorClass, labelOf } = globalThis.Dash.dom;
  const { describe, sentence } = globalThis.Dash.classes;
  const $ = (id) => document.getElementById(id);

  const FOCUSABLE =
    'button:not([disabled]):not([hidden]), input:not([type="file"]):not([disabled]), textarea:not([disabled]), a[href]';

  const openers = new Map();

  // A modal dialog makes the rest of the page inert and closes on Escape. The
  // Tab key is kept inside, and focus goes back to whatever opened it, found
  // again by name because the page may have been drawn again meanwhile.
  function prepare(dialog) {
    dialog.addEventListener("keydown", (event) => {
      if (event.key !== "Tab") return;
      const stops = [...dialog.querySelectorAll(FOCUSABLE)].filter((node) => node.getClientRects().length > 0);
      if (stops.length === 0) return;
      const first = stops[0];
      const last = stops[stops.length - 1];
      const inside = stops.includes(document.activeElement);
      if (event.shiftKey && (document.activeElement === first || !inside)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !inside)) {
        event.preventDefault();
        first.focus();
      }
    });
    dialog.addEventListener("click", (event) => {
      // Only the shaded area outside the sheet is the dialog itself.
      if (event.target === dialog || event.target.closest(".close")) dialog.close();
    });
    dialog.addEventListener("close", () => {
      const opener = openers.get(dialog);
      if (!opener) return;
      const again = opener.focus && document.querySelector(`[data-focus="${CSS.escape(opener.focus)}"]`);
      const node = again || (opener.node.isConnected ? opener.node : $("add-open"));
      node.focus();
    });
  }

  function open(dialog, focusOn) {
    if (!dialog.open) {
      const node = document.activeElement;
      openers.set(dialog, { node, focus: node && node.dataset.focus });
      dialog.showModal();
    }
    if (focusOn) focusOn.focus();
  }

  // --- What if -------------------------------------------------------------

  const TYPED_NOTE = "A score you type counts as the final score for that whole category.";

  const SOURCE_NOTES = {
    canvas: "Scores and weights came from Canvas. Change any score to try a what if. Canvas keeps the official grade.",
    "canvas-points": "This class grades on points, so each group is shown as its share of all the points posted.",
    syllabus: "These weights came from the syllabus. Fill in what you have scored.",
  };

  const number = (text) => {
    const value = Number(String(text).trim().replace(/%$/, ""));
    return String(text).trim() === "" || !Number.isFinite(value) ? null : value;
  };

  function scoreInput(id, value, placeholder, onInput) {
    const input = el("input", { id, type: "text", inputmode: "decimal", autocomplete: "off", placeholder });
    input.value = value;
    input.addEventListener("input", () => {
      input.setAttribute("aria-invalid", String(input.value.trim() !== "" && number(input.value) === null));
      onInput(input.value);
    });
    return input;
  }

  function fillWhatIf(state, key) {
    const course = state.data.classes.find((c) => c.key === key);
    const dialog = $("whatif-sheet");
    if (!course) return null;
    const label = labelOf(state, key);
    const saved = state.whatIf.get(key) || { scores: new Map(), target: "90" };
    state.whatIf.set(key, saved);

    const result = el("p", { class: "calc-result what-if", role: "status" });
    const rows = course.grades.rows.map((row) => ({ ...row }));
    const inputs = [];

    const update = () => {
      const edited = rows.map((row, index) => {
        const typed = saved.scores.get(course.grades.rows[index].name);
        return typed === undefined ? row : { ...row, earned: number(typed), fromCanvas: false };
      });
      const answer = state.page.whatIf(edited, number(saved.target), course.official);
      const standing = answer.standing === null ? "nothing graded yet" : model.percent(answer.standing);
      const changed = saved.scores.size > 0 ? " This is a what if, not your Canvas grade." : "";
      result.textContent = "";
      result.append(el("b", null, answer.verdict), el("span", null, `Where you stand: ${standing}.${changed}`));
    };

    const list = rows.map((row, index) => {
      const id = `score-${index}`;
      const earned = row.earned === null ? "" : String(row.earned);
      const input = scoreInput(id, saved.scores.get(row.name) ?? earned, "not graded", (value) => {
        if (value === earned) saved.scores.delete(row.name);
        else saved.scores.set(row.name, value);
        input.classList.toggle("from-canvas", row.fromCanvas && !saved.scores.has(row.name));
        update();
      });
      if (row.fromCanvas && !saved.scores.has(row.name)) input.classList.add("from-canvas");
      inputs.push({ input, row, earned });
      const graded = row.total === undefined ? null : el("small", null, `${row.graded} of ${row.total} graded`);
      return el(
        "div",
        { class: "calc-row" },
        el("label", { for: id }, `${row.name}, ${Math.round(row.weight * 10) / 10}%`, graded),
        input
      );
    });

    const target = scoreInput("target", saved.target, "90", (value) => {
      saved.target = value;
      update();
    });

    const reset = button("Reset", () => {
      saved.scores.clear();
      saved.target = "90";
      target.value = "90";
      inputs.forEach(({ input, row, earned }) => {
        input.value = earned;
        input.classList.toggle("from-canvas", row.fromCanvas);
        input.removeAttribute("aria-invalid");
      });
      update();
    });
    reset.id = "whatif-reset";

    const scaled = course.grades.weightsScaled
      ? el("p", { class: "calc-note" }, `Canvas lists weights adding up to ${Math.round(course.grades.weightsScaled * 10) / 10}%. Empty groups are left out, the way Canvas does it.`)
      : null;
    const official = course.official
      ? el(
          "p",
          { class: "calc-official" },
          el("span", null, "Canvas says"),
          el("b", null, `${model.percent(course.official.score)}${course.official.letter ? ` (${course.official.letter})` : ""}`)
        )
      : null;

    dialog.textContent = "";
    dialog.append(
      el(
        "div",
        { class: "sheet-body" },
        el("button", { type: "button", class: "btn btn-icon close", "aria-label": "Close" }, icon("x")),
        el("p", { class: "eyebrow" }, `What if · ${label}`),
        el("h2", { id: "whatif-title" }, model.restName(course.name, label)),
        el(
          "div",
          { class: "calc" },
          official,
          el("p", { class: "calc-note" }, `${SOURCE_NOTES[course.grades.source] || ""} ${TYPED_NOTE}`),
          scaled,
          ...list,
          el("div", { class: "calc-row target" }, el("label", { for: "target" }, "Grade you want"), target),
          result,
          reset
        )
      )
    );
    update();
    return inputs[0] ? inputs[0].input : target;
  }

  function openWhatIf(state, key) {
    const first = fillWhatIf(state, key);
    if (first) open($("whatif-sheet"), first);
  }

  // --- Ask across classes --------------------------------------------------

  const PROBLEMS = {
    no_course_data: ["No class has been read", "Read your classes first, then ask again."],
    offline: ["SyllabusAI cannot be reached", "Check your connection, then ask again."],
    server_too_old: ["This server cannot answer across classes yet", "Open a course in Canvas and ask there for now."],
    busy: ["SyllabusAI is still busy", "Send your question again in a minute."],
    install_quota: ["You have used your questions for now", "Ask again later."],
    global_budget: ["SyllabusAI has reached its limit for the day", "Ask again later."],
    rate_limited: ["Too many questions at once", "Wait a minute, then ask again."],
    generation_failed: ["The answer could not be written", "Ask again."],
    interrupted: ["The answer was cut off", "Ask again."],
  };

  function problemText(message) {
    const [title, advice] = PROBLEMS[message.code] || ["Something went wrong", "Ask again."];
    let reset = "";
    if (message.retryAt) reset = ` You can ask again ${model.when(message.retryAt)}.`;
    else if (/quota|budget/.test(message.code) && message.error) reset = ` ${sentence(message.error)}`;
    return { title, text: `${advice}${reset} Your question is back in the box.` };
  }

  const SOURCE_NAMES = { syllabus: "syllabus", assignment: "assignment list" };

  function sourceRow(state, source) {
    const course =
      state.data.classes.find((c) => c.courseId === source.course_id && c.name === source.course_name) ||
      state.data.classes.find((c) => c.courseId === source.course_id);
    const label = course ? labelOf(state, course.key) : model.shortLabel({ name: source.course_name });
    const color = course ? colorClass(state, course.key) : "c-all";
    return el(
      "tr",
      null,
      el("th", { scope: "row" }, el("span", { class: `cls ${color}`, title: source.course_name }, el("b", null, label))),
      el(
        "td",
        null,
        // A passage is cut mid document, so it can open on the last full stop.
        el("blockquote", { class: "passage" }, String(source.content || "").replace(/^[\s.,;:)]+/, "")),
        el("cite", null, `From the ${SOURCE_NAMES[source.source_type] || "syllabus"}`)
      )
    );
  }

  async function ask(state, sessionId) {
    const input = $("question");
    const question = input.value.trim();
    if (!question || state.asking) return;
    state.asking = true;

    const dialog = $("answer-sheet");
    const box = $("answer");
    const status = $("ask-status");
    const note = $("answer-state");
    const count = state.shown.filter((c) => c.read).length;
    let answer = "";
    let failed = false;
    let countdown = null;
    const left = [];

    // Said once, from inside the dialog: the page behind it is inert.
    const announce = (text) => {
      ($("answer-sheet").open ? $("answer-announce") : $("announce")).textContent = text;
    };
    const say = (text) => {
      clearInterval(countdown);
      $("answer-countdown").textContent = "";
      note.textContent = text;
      note.className = "";
    };
    $("answer-announce").textContent = "";

    input.value = "";
    status.textContent = "";
    box.textContent = "";
    box.setAttribute("aria-busy", "true");
    $("sources").textContent = "";
    $("sources-table").hidden = true;
    $("skipped").textContent = "";
    $("answer-title").textContent = question;
    $("answer-eyebrow").textContent =
      count > 1 ? `You asked ${model.spoken(Math.min(count, 15))} classes` : "Your question";
    $("answer-open").hidden = false;
    say("Asking your classes.");
    // Closing the answer returns to the question box, which stays usable.
    input.focus();
    open(dialog, dialog.querySelector(".close"));
    $("ask-send").disabled = true;

    const leftOut = (courses, why) => {
      left.push(`${why} ${courses.map((c) => c.course_name).join(", ")}.`);
      $("skipped").textContent = left.join(" ");
    };

    const onEvent = (message) => {
      if (message.type === "limited") leftOut(message.courses, "SyllabusAI asks 15 classes at a time. Left out:");
      if (message.type === "skipped") leftOut(message.courses, "Not included in this answer:");
      if (message.type === "token") {
        if (note.textContent || $("answer-countdown").textContent) say("");
        answer += message.content;
        box.replaceChildren(globalThis.SyllabusAI.markdown.render(document, answer));
      }
      if (message.type === "sources") {
        $("sources").textContent = "";
        $("sources").append(...message.sources.map((s) => sourceRow(state, s)));
        $("sources-table").hidden = message.sources.length === 0;
      }
      if (message.type === "reingested") say("Sending your classes again.");
      if (message.type === "waiting") say(`Sending your classes again. Waiting ${model.plural(message.seconds, "second")}.`);
      if (message.type === "busy") {
        answer = "";
        box.textContent = "";
        let seconds = message.seconds;
        const line = () => `SyllabusAI is busy right now. Trying again in ${model.plural(Math.max(0, seconds), "second")}.`;
        say("");
        announce(line());
        const tick = () => {
          $("answer-countdown").textContent = line();
          seconds -= 1;
        };
        tick();
        countdown = setInterval(tick, 1000);
      }
      if (message.type === "error") {
        failed = true;
        const problem = problemText(message);
        say("");
        note.className = "ask-error";
        note.append(el("b", null, problem.title), ` ${problem.text}`);
        // Nothing typed is lost: the question goes back, ahead of anything
        // typed since.
        input.value = [question, input.value.trim()].filter(Boolean).join(" ");
        status.textContent = `${problem.title}. ${problem.text}`;
        box.textContent = "";
        $("sources-table").hidden = true;
        $("answer-open").hidden = true;
      }
    };

    try {
      await state.page.ask({ question, sessionId, onEvent });
    } catch (err) {
      onEvent({ type: "error", code: "generation_failed" });
    }
    if (!failed) {
      say("");
      announce("The answer is ready.");
    }
    box.removeAttribute("aria-busy");
    $("ask-send").disabled = false;
    state.asking = false;
  }

  // --- A class added by hand -------------------------------------------------

  // One for each time the dialog is opened. A read can outlast the dialog, so
  // each save keeps its own and touches the dialog only while it is still open
  // for that class. key is null until the class exists.
  let editing = null;
  let chosen = null;

  function choose(file) {
    chosen = file || null;
    $("drop-text").textContent = chosen ? `Chosen: ${chosen.name}` : "Drop a PDF or Word file here";
  }

  const addStatus = () => document.querySelector("#add .manual-status");
  const stillShown = (session) => editing === session && $("add-sheet").open;

  function openAdd(state, key = null, intent = "name", file = null) {
    const course = key && state.data.classes.find((c) => c.key === key);
    editing = course ? { key, name: course.name } : { key: null, name: "" };
    $("add").reset();
    choose(file);
    addStatus().textContent = "";
    $("add-save").disabled = false;
    $("confirm").hidden = true;
    $("add-title").textContent = course ? `Change ${course.name}` : "Add a class that is not in Canvas";
    $("add-name").value = course ? course.name : "";
    $("add-save").textContent = course ? "Save" : "Add class";
    $("remove").hidden = !course;
    const focus = intent === "file" ? $("choose") : $("add-name");
    open($("add-sheet"), focus);
    if (intent === "remove") askRemove();
  }

  function askRemove() {
    $("confirm-text").textContent = `Remove ${editing.name}? Its syllabus is deleted from this browser.`;
    $("confirm").hidden = false;
    $("remove").hidden = true;
    $("keep").focus();
  }

  async function save(state, actions) {
    const session = editing;
    const name = $("add-name").value.trim();
    const text = document.querySelector("#add .manual-text").value.trim();
    const file = chosen;
    const status = addStatus();
    if (!name) {
      status.textContent = "Give the class a name first.";
      $("add-name").focus();
      return;
    }
    $("add-save").disabled = true;
    try {
      // The class is made once. A failed read can be tried again in place.
      if (!session.key) {
        session.key = (await state.page.addClass(name)).key;
      } else if (name !== session.name) {
        await state.page.renameClass(session.key, name);
      }
      session.name = name;
      let result = null;
      if (file || text) {
        if (stillShown(session)) status.textContent = "Reading. This can take a moment.";
        result = await state.page.ingestManual(session.key, file ? { file } : { text });
      }
      await actions.refresh();
      const worked = !result || result.outcome.startsWith("read");
      // Removed from another tab while it was read: there is nothing to show.
      if (result && result.outcome === "removed") {
        if (stillShown(session)) $("add-sheet").close();
        return;
      }
      if (result && result.outcome !== "read") state.notes.set(session.key, { text: describe(result) });
      else state.notes.delete(session.key);
      actions.redraw();
      if (worked) {
        $("announce").textContent = `${name} is saved.`;
        if (stillShown(session)) $("add-sheet").close();
      } else if (stillShown(session)) {
        status.textContent = describe(result);
      }
    } catch (err) {
      if (stillShown(session)) status.textContent = `${sentence(err.message)} Try again.`;
    } finally {
      if (editing === session) $("add-save").disabled = false;
    }
  }

  function wire(state, actions) {
    ["whatif-sheet", "answer-sheet", "add-sheet"].forEach((id) => prepare($(id)));

    const file = document.querySelector("#add .manual-file");
    $("choose").addEventListener("click", () => file.click());
    file.addEventListener("change", () => choose(file.files[0]));
    for (const zone of [$("drop"), $("addrow")]) {
      zone.addEventListener("dragover", (event) => {
        event.preventDefault();
        zone.classList.add("over");
      });
      zone.addEventListener("dragleave", () => zone.classList.remove("over"));
      zone.addEventListener("drop", (event) => {
        event.preventDefault();
        zone.classList.remove("over");
        const dropped = event.dataTransfer.files[0];
        if (!dropped) return;
        if (zone.id === "addrow") openAdd(state, null, "name", dropped);
        else choose(dropped);
      });
    }
    // A file that misses the drop zone must not replace the page.
    window.addEventListener("dragover", (event) => event.preventDefault());
    window.addEventListener("drop", (event) => event.preventDefault());

    $("add").addEventListener("submit", (event) => {
      event.preventDefault();
      save(state, actions);
    });
    $("add-cancel").addEventListener("click", () => $("add-sheet").close());
    $("add-open").addEventListener("click", () => openAdd(state));
    $("remove").addEventListener("click", askRemove);
    $("keep").addEventListener("click", () => {
      $("confirm").hidden = true;
      $("remove").hidden = false;
      $("add-name").focus();
    });
    $("remove-yes").addEventListener("click", async () => {
      const session = editing;
      await state.page.removeClass(session.key);
      $("announce").textContent = `${session.name} was removed.`;
      await actions.refresh();
      if (stillShown(session)) $("add-sheet").close();
    });
    $("answer-open").addEventListener("click", () => {
      open($("answer-sheet"), $("answer-sheet").querySelector(".close"));
    });
  }

  globalThis.Dash = Object.assign(globalThis.Dash, {
    sheets: { wire, openWhatIf, openAdd, ask },
  });
})();
