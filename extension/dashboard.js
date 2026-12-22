// Renders what lib/page.js returns, with no styling. Text always goes in through
// textContent: class names, dates and answers come from outside.

(function () {
  "use strict";

  const page = globalThis.SyllabusAI.page.createPage({
    chrome,
    fetch: (url, options) => fetch(url, options),
    parseHtml: (html) => new DOMParser().parseFromString(html, "text/html"),
  });
  const sessionId = `all-${Date.now()}`;
  const $ = (id) => document.getElementById(id);
  let running = null;

  function el(tag, text, attributes = {}) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value));
    return node;
  }

  function button(text, onClick) {
    const node = el("button", text, { type: "button" });
    node.addEventListener("click", onClick);
    return node;
  }

  function when(iso) {
    return new Date(iso).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
  }

  function describe(result) {
    switch (result.outcome) {
      case "read": return "Read.";
      case "read_facts_pending": return "Read for questions. Dates and grading are on their way.";
      case "busy": return "SyllabusAI is busy right now. Try again in a minute.";
      case "read_without_dates": return `Read for questions. Dates and grading fill in after ${when(result.resetsAt)}.`;
      case "partial": return `Only the page text was read. The attached file would not open (${result.message}).`;
      case "needs_permission": return "The attached file needs your permission to open.";
      case "no_syllabus": return "This class has no syllabus posted yet.";
      case "signed_out": return "You are signed out of Canvas. Sign in to Canvas, then try again.";
      case "quota": return `${result.message} It resets ${when(result.resetsAt)}.`;
      case "not_started": return "Not started.";
      default: return result.message || "Could not read this class.";
    }
  }

  // One button per host. The click itself has to make the request.
  function permissionButton(origin, then) {
    return button(`Allow files from ${new URL(origin).hostname}`, async () => {
      const granted = await page.grantOrigin(origin);
      if (granted) await then();
    });
  }

  function renderGrades(course) {
    const box = el("div", null, { class: "grades" });
    if (course.official) {
      const letter = course.official.letter ? ` (${course.official.letter})` : "";
      box.append(el("p", `Canvas says ${course.official.score} percent${letter}`, { class: "official" }));
    }
    const { rows, source } = course.grades;
    if (source === "none") return box;

    const edited = rows.map((row) => ({ ...row }));
    const result = el("p", null, { class: "what-if" });
    const target = el("input", null, { type: "number", value: "90" });
    const update = () => {
      const answer = page.whatIf(edited, parseFloat(target.value) || 0, course.official);
      const standing = answer.standing === null ? "nothing graded yet" : `${Number(answer.standing).toFixed(1)} percent`;
      result.textContent = `Where you stand: ${standing}. ${answer.verdict}`;
    };

    edited.forEach((row) => {
      const input = el("input", null, { type: "number", step: "0.1", placeholder: "not graded" });
      input.value = row.earned === null ? "" : row.earned;
      input.addEventListener("input", () => {
        row.earned = input.value.trim() === "" ? null : parseFloat(input.value);
        row.fromCanvas = false;
        update();
      });
      const label = el("label", `${row.name} (${Math.round(row.weight * 10) / 10} percent) `);
      label.append(input);
      box.append(label, el("br"));
    });

    target.addEventListener("input", update);
    const label = el("label", "Grade you want ");
    label.append(target);
    box.append(label, result);
    update();
    return box;
  }

  function renderManual(course) {
    const box = el("div");
    const file = el("input", null, { type: "file", accept: ".pdf,.docx", class: "manual-file" });
    const text = el("textarea", null, { placeholder: "Or paste the syllabus text here", class: "manual-text" });
    const status = el("p", null, { class: "manual-status" });

    const ingest = async (source) => {
      status.textContent = "Reading...";
      const result = await page.ingestManual(course.key, source);
      status.textContent = describe(result);
      if (result.outcome.startsWith("read")) await refresh();
    };

    file.addEventListener("change", () => file.files[0] && ingest({ file: file.files[0] }));
    box.addEventListener("dragover", (event) => event.preventDefault());
    box.addEventListener("drop", (event) => {
      event.preventDefault();
      if (event.dataTransfer.files[0]) ingest({ file: event.dataTransfer.files[0] });
    });

    const name = el("input", null, { value: course.name, class: "manual-name" });
    box.append(
      file,
      text,
      button("Read pasted text", () => ingest({ text: text.value })),
      name,
      button("Rename", async () => {
        await page.renameClass(course.key, name.value);
        await refresh();
      }),
      button("Remove", async () => {
        await page.removeClass(course.key);
        await refresh();
      }),
      status
    );
    return box;
  }

  function renderClass(course) {
    const section = el("section", null, { "data-key": course.key });
    const state = `${course.read ? "read" : "not read yet"}${course.current ? "" : ", older term"}`;
    section.append(el("h3", `${course.name} (${state})`));
    if (course.problem) section.append(el("p", course.problem.message));

    if (course.manual) {
      section.append(renderManual(course));
    } else {
      const status = el("span", null, { class: "read-status" });
      const read = async (deep) => {
        status.textContent = "Reading...";
        const result = await page.readClass(course.key, { deep });
        if (result.outcome === "read") return refresh();
        status.textContent = describe(result);
        if (result.outcome === "needs_permission") {
          status.after(permissionButton(result.origin, () => read(deep)));
        }
        return undefined;
      };
      if (course.active) {
        section.append(button(course.read ? "Read again" : "Read this class", () => read(course.read)), status);
      }
      if (course.missingFileOrigin) {
        section.append(permissionButton(course.missingFileOrigin, () => read(false)));
      }
      if (course.read) {
        section.append(button("Forget", async () => {
          await page.forgetClass(course.key);
          await refresh();
        }));
      }
    }

    section.append(renderGrades(course));
    return section;
  }

  const GROUPS = [
    ["overdue", "Overdue"],
    ["thisWeek", "This week"],
    ["nextWeek", "Next week"],
    ["later", "Later"],
  ];

  function renderTimeline(timeline) {
    const box = $("timeline");
    box.textContent = "";
    GROUPS.forEach(([key, title]) => {
      const items = timeline.groups[key];
      const list = el("ul", null, { "data-group": key });
      items.forEach((item) => {
        const date = item.hasTime ? when(item.at) : item.date;
        const points = item.points === null ? "" : `, ${item.points} points`;
        list.append(el("li", `${date}: ${item.title} (${item.courseName}, ${item.source}, ${item.status}${points})`));
      });
      box.append(el("h3", `${title} (${items.length})`), list);
    });
  }

  async function refresh() {
    const includeOlder = $("older").checked;
    const state = await page.load({ includeOlder });

    const problems = $("problems");
    problems.textContent = "";
    state.problems.forEach((p) => problems.append(el("p", `${new URL(p.origin).hostname}: ${p.message}`, { "data-code": p.code })));
    if (state.origins.length === 0) {
      problems.append(el("p", "Open any course in Canvas once, then come back here to see your classes."));
    }

    const box = $("classes");
    box.textContent = "";
    state.classes
      .filter((course) => course.current || includeOlder)
      .forEach((course) => box.append(renderClass(course)));
    if (state.classes.length === 0) box.textContent = "No classes yet.";

    renderTimeline(state.timeline);
    document.body.dataset.loaded = "true";

    // Quietly bring records from an earlier version up to date, then carry on
    // collecting dates and grading left over from last time.
    if ((await page.upgradeRecords()) > 0) await refresh();
    else collectFacts();
  }

  async function collectFacts() {
    if ((await page.pendingFacts()).length === 0 || running) return;
    const status = $("facts-status");
    status.textContent = "Collecting dates and grading...";
    await page.collectFacts({
      onProgress: (event) => {
        if (event.type === "waiting") status.textContent = `SyllabusAI is busy. Next class in ${event.seconds} seconds.`;
        if (event.type === "facts") status.textContent = `Collecting dates and grading for ${event.name}...`;
        if (event.type === "outcome") refresh();
      },
    });
    status.textContent = "";
  }

  $("older").addEventListener("change", refresh);

  $("read-all").addEventListener("click", async () => {
    const list = $("progress");
    list.textContent = "";
    running = new AbortController();
    $("read-all").disabled = true;
    $("cancel").hidden = false;

    const run = await page.readEveryClass({
      signal: running.signal,
      onProgress: (event) => {
        if (event.type === "waking") list.append(el("li", "Waking SyllabusAI up, this takes a moment the first time..."));
        if (event.type === "reading") list.append(el("li", `Reading ${event.name} (${event.index + 1} of ${event.total})`));
        if (event.type === "waiting") list.append(el("li", `Waiting ${event.seconds} seconds before the next class.`));
        if (event.type === "facts") list.append(el("li", `Collecting dates and grading for ${event.name}`));
        if (event.type === "outcome") list.append(el("li", `${event.name}: ${describe(event)}`, { "data-outcome": event.outcome }));
      },
    });

    if (run.results.length === 0) list.append(el("li", run.message || "Every class has already been read."));
    if (run.stoppedBy === "quota") list.append(el("li", `Stopped: the allowance for today is used up. It resets ${when(run.resetsAt)}.`));
    if (run.stoppedBy === "cancelled") list.append(el("li", "Cancelled."));
    if (run.stoppedBy === "signed_out") list.append(el("li", "Stopped: you are signed out of Canvas."));
    if (run.stoppedBy === "offline") list.append(el("li", "Stopped: SyllabusAI cannot be reached right now."));

    $("read-all").disabled = false;
    $("cancel").hidden = true;
    running = null;
    await refresh();
    list.dataset.finished = "true";
  });

  $("cancel").addEventListener("click", () => running && running.abort());

  $("add").addEventListener("submit", async (event) => {
    event.preventDefault();
    await page.addClass($("add-name").value);
    $("add-name").value = "";
    await refresh();
  });

  $("ask").addEventListener("submit", async (event) => {
    event.preventDefault();
    $("answer").textContent = "";
    let answer = "";
    $("sources").textContent = "";
    const question = $("question").value;
    $("question").value = "";
    $("ask-status").textContent = "Asking...";
    let failed = false;
    $("skipped").textContent = "";

    await page.ask({
      question,
      sessionId,
      onEvent: (message) => {
        if (message.type === "token") {
          answer += message.content;
          $("answer").replaceChildren(globalThis.SyllabusAI.markdown.render(document, answer));
        }
        if (message.type === "sources") {
          $("sources").textContent = "";
          message.sources.forEach((s) => $("sources").append(el("li", `${s.course_name}: ${s.content}`)));
        }
        if (message.type === "waiting") $("ask-status").textContent = `Sending your classes again, waiting ${message.seconds} seconds...`;
        if (message.type === "skipped" || message.type === "limited") {
          const names = message.courses.map((c) => c.course_name).join(", ");
          $("skipped").textContent = `Not included in this answer: ${names}.`;
        }
        if (message.type === "busy") {
          answer = "";
          $("ask-status").textContent = `SyllabusAI is busy right now. Trying again in ${message.seconds} seconds.`;
        }
        if (message.type === "error") {
          failed = true;
          // Nothing typed is lost: it goes back in the box.
          $("question").value = question;
          $("ask-status").textContent =
            message.code === "busy"
              ? "SyllabusAI is still busy. Your question is back in the box. Send it again in a minute."
              : message.error;
        }
      },
    });
    if (!failed) $("ask-status").textContent = "";
  });

  // Reached from the panel when Chrome would not ask for permission from there.
  const wanted = new URLSearchParams(location.search).get("grant");
  if (wanted && /^https?:\/\//.test(wanted)) {
    const box = $("grant");
    box.hidden = false;
    box.append(
      el("p", "A syllabus file is kept on another site. Allow it, then return to your course and read it again."),
      permissionButton(wanted, async () => {
        box.textContent = "Allowed. Return to your course and read it again.";
      })
    );
  }

  refresh();
})();
