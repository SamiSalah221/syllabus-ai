// The top of the page: the week headline, the grades line, what is late, the
// two weeks and what comes after. Text always goes in through textContent.

(function () {
  "use strict";

  const model = globalThis.Dash.model;
  const $ = (id) => document.getElementById(id);
  const LATER_SHOWN = 10;
  const LATE_SHOWN = 4;

  function el(tag, attributes, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(attributes || {})) {
      if (value === null || value === undefined || value === false) continue;
      node.setAttribute(name, value === true ? "" : value);
    }
    node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
    return node;
  }

  function icon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(ns, "use");
    use.setAttribute("href", `#i-${name}`);
    svg.append(use);
    return svg;
  }

  function button(text, onClick, attributes = {}) {
    const node = el("button", { type: "button", class: "btn", ...attributes }, text);
    node.addEventListener("click", onClick);
    return node;
  }

  const colorClass = (state, key) => `c${state.colors[key] ?? 0}`;
  const labelOf = (state, key) => state.labels.get(key) || "Class";

  function renderHead(state, view) {
    const today = state.data.timeline.today;
    $("week-title").textContent = `Week of ${model.longDay(view.start, today)}`;
    $("weeknav").hidden = false;
    $("week-now").setAttribute("aria-current", state.offset === 0 ? "true" : "false");

    const sum = $("week-sum");
    sum.textContent = "";
    if (state.blank) {
      sum.textContent = "No classes read yet, so this week is blank.";
      return;
    }
    const left = model.headline(view.left, state.offset, {
      saved: !navigator.onLine || state.data.problems.length > 0,
      partial: state.shown.some((c) => c.problem),
    });
    sum.append(el("b", null, left));
    if (state.offset === 0 && view.overdue.length > 0) {
      const from = view.overdueEarlier ? " from before this week" : "";
      sum.append(" ", el("span", { class: "lateword" }, `${view.overdue.length} late`), `${from}.`);
    }
    if (state.offset !== 0) {
      // Looking at another week, "nothing left" must not hide what was missed in it.
      const missed = view.overdue.filter((item) => item.date >= view.start && item.date < model.addDays(view.start, 7)).length;
      if (missed > 0) sum.append(" ", el("span", { class: "lateword" }, `${missed} missed`), ".");
    }
    if (view.turnedIn > 0) sum.append(` ${view.turnedIn} already turned in.`);
  }

  function standingEntry(state, course, onWhatIf) {
    const label = labelOf(state, course.key);
    const parts = [el("span", { class: "code" }, label)];
    if (course.manual) parts.push(el("span", { class: "nog" }, "not in Canvas, no grade"));
    else if (course.official) {
      parts.push(el("b", null, model.percent(course.official.score)));
      if (course.official.letter) parts.push(el("span", { class: "letter" }, course.official.letter));
    } else parts.push(el("span", { class: "nog" }, course.active ? "no grade yet" : "grade not available"));

    const classes = `entry ${colorClass(state, course.key)}${course.manual ? " broken" : ""}`;
    if (course.grades.rows.length === 0) return el("span", { class: classes, title: course.name }, ...parts);
    const node = el(
      "button",
      {
        type: "button",
        class: classes,
        title: `Open the what if calculator for ${course.name}`,
        "data-focus": `standing:${course.key}`,
      },
      ...parts
    );
    node.addEventListener("click", () => onWhatIf(course.key));
    return node;
  }

  function renderStanding(state, onWhatIf) {
    const nav = $("standing");
    const courses = state.shown;
    nav.hidden = courses.length === 0 || state.blank;
    nav.textContent = "";
    if (nav.hidden) return;

    const signedOut = state.data.problems.some((p) => p.code === "signed_out");
    const note = signedOut ? "sign in to Canvas to see them" : `checked ${model.when(state.loadedAt)}`;
    nav.append(
      el("span", { class: "standing-label" }, el("b", null, "Grades in Canvas"), note),
      el("ul", null, ...courses.map((c) => el("li", null, standingEntry(state, c, onWhatIf))))
    );
  }

  function renderLate(state, view) {
    const box = $("late");
    box.textContent = "";
    box.hidden = state.offset !== 0 || view.overdue.length === 0;
    if (box.hidden) return;

    const today = state.data.timeline.today;
    // Newest first, and only a few: by the end of a term old missing work would
    // otherwise push the week off the screen.
    const newest = [...view.overdue].sort((a, b) => b.date.localeCompare(a.date));
    const rows = (state.allLate ? newest : newest.slice(0, LATE_SHOWN)).map((item) => {
      const due = `${model.formatDay(item.date, { weekday: "long" })}, ${model.longDay(item.date, today)}`;
      const at = item.hasTime ? ` at ${model.clock(item.at)}` : "";
      return el(
        "li",
        null,
        el("span", { class: "flag" }, icon("warn"), item.status === "missing" ? "Missing" : "Past due"),
        el("span", { class: "title" }, `${labelOf(state, item.courseKey)} · ${item.title}`),
        el(
          "span",
          { class: "meta" },
          el("b", null, model.daysLate(item, today)),
          ` Was due ${due}${at} · Canvas`
        )
      );
    });
    if (view.overdue.length > LATE_SHOWN) {
      const text = state.allLate ? "Show only the newest" : `Show all ${view.overdue.length}`;
      const toggle = () => {
        state.allLate = !state.allLate;
        renderLate(state, view);
        box.querySelector("[data-focus]").focus();
      };
      rows.push(el("li", { class: "rest" }, button(text, toggle, { class: "linkbtn", "data-focus": "late:more" })));
    }
    box.append(el("h2", { id: "h-late" }, icon("warn"), `Late, ${view.overdue.length}`), el("ul", null, ...rows));
  }

  function itemParts(state, item) {
    const parts = [];
    // A long list of codes says less than how many there are.
    const names = item.all
      ? "All classes"
      : item.keys.length > 3
        ? `${item.keys.length} classes`
        : item.keys.map((key) => labelOf(state, key)).join(", ");
    parts.push(el("span", { class: "code" }, names));
    const kind = model.kindOf(item.title);
    if (kind) parts.push(el("span", { class: "kind" }, kind));
    parts.push(el("span", { class: "title" }, item.title));

    const meta = el("span", { class: "meta" });
    if (item.status === "done") meta.append(el("span", { class: "turned" }, icon("check"), "Turned in"));
    if (item.status === "late") meta.append(el("span", { class: "turned" }, icon("check"), "Turned in late"));
    if (item.status === "excused") meta.append(el("span", { class: "settled" }, "Excused"));
    if (item.status === "graded") meta.append(el("span", { class: "settled" }, "Graded"));
    if (item.owed) {
      const text = item.status === "missing" ? "Missing" : "Past due";
      meta.append(el("span", { class: "owed" }, icon("warn"), text));
    }
    if (item.hasTime && !model.isDone(item)) meta.append(el("span", null, model.clock(item.at)));
    meta.append(
      item.source === "syllabus"
        ? el("span", { class: "src" }, icon("page"), "Syllabus")
        : el("span", { class: "src" }, "Canvas")
    );
    parts.push(meta);
    return parts;
  }

  function itemNode(state, item, tag = "li") {
    const several = item.all || item.keys.length > 1;
    const classes = [
      "item",
      several ? "c-all" : colorClass(state, item.courseKey),
      item.source === "syllabus" ? "syl" : "",
      model.isDone(item) ? "done" : "",
    ];
    return el(tag, { class: classes.filter(Boolean).join(" ") }, ...itemParts(state, item));
  }

  function column(state, day, row) {
    const id = `c-${day.date}`;
    const head = el(
      row ? "h2" : "p",
      { class: "col-head", id },
      el("span", { class: "dow" }, model.formatDay(day.date, { weekday: "short" })),
      el("span", { class: "dom" }, String(Number(day.date.slice(8)))),
      day.today ? el("span", { class: "tag" }, "Today") : null
    );
    const classes = `col${day.weekend ? " weekend" : ""}${day.today ? " today" : ""}`;
    if (!row) return el("div", { class: classes }, head);
    const body = day.items.length
      ? el("ul", { class: "items" }, ...day.items.map((item) => itemNode(state, item)))
      : el("p", { class: "nothing" }, "Nothing due.");
    return el("section", { class: classes, "aria-labelledby": id }, head, body);
  }

  function welcome(state, actions) {
    const canvas = model.webUrl(state.data.origins[0]);
    const inCanvas = el(
      "div",
      null,
      el("h3", null, "A class in Canvas"),
      el("p", null, "Open any course page and click the SyllabusAI button in the corner."),
      canvas ? el("a", { class: "btn btn-primary", href: canvas, target: "_blank", rel: "noopener" }, "Open Canvas") : null
    );
    const byHand = el(
      "div",
      null,
      el("h3", null, "A class that is not in Canvas"),
      el("p", null, "Drop a PDF or Word file, or paste the text. These have syllabus dates only: no grades."),
      button("Add a class", actions.add, { "data-focus": "welcome:add" })
    );
    return el(
      "div",
      { class: "welcome" },
      el("h2", null, "Fill in your week"),
      el(
        "p",
        null,
        "SyllabusAI reads each class once. After that, what is due lands on this page, with your grade beside it."
      ),
      el("div", { class: "ways" }, inCanvas, byHand),
      el("p", { class: "fine" }, "Your grades stay in this browser.")
    );
  }

  function renderSpread(state, view, actions) {
    const box = $("spread");
    box.textContent = "";

    if (state.blank) {
      box.className = "spread sheet blank";
      box.append(
        el("div", { class: "week this", "aria-hidden": "true" }, ...view.weeks[0].map((d) => column(state, d, false))),
        welcome(state, actions)
      );
      return;
    }

    box.className = "spread sheet";
    const today = state.data.timeline.today;
    const second =
      state.offset === 0 ? "Next week" : `Week of ${model.longDay(view.nextStart, today)}`;
    box.append(
      el(
        "div",
        { class: "week this", "data-group": state.offset === 0 ? "thisWeek" : null },
        ...view.weeks[0].map((d) => column(state, d, true))
      ),
      el("p", { class: "week-label" }, `${second} · ${view.nextCount ? model.plural(view.nextCount, "thing") : "nothing due"}`),
      el(
        "div",
        { class: "week next", "data-group": state.offset === 0 ? "nextWeek" : null },
        ...view.weeks[1].map((d) => column(state, d, true))
      )
    );
  }

  function renderLater(state, view) {
    const box = $("later");
    box.textContent = "";
    box.hidden = state.blank;
    if (box.hidden) return;

    const today = state.data.timeline.today;
    const dates = [...new Set(view.later.map((item) => item.date))];
    const shown = state.allLater ? dates : dates.slice(0, LATER_SHOWN);
    const after = model.longDay(model.addDays(view.laterFrom, -1), today);

    box.append(
      el(
        "div",
        { class: "sec-head" },
        el("h2", { id: "h-later" }, "Later this term"),
        el("p", null, dates.length ? `Dated after ${after}` : `Nothing is dated after ${after} yet.`)
      )
    );
    if (dates.length === 0) return;

    box.append(
      el(
        "ol",
        { "data-group": "later" },
        ...shown.map((date) =>
          el(
            "li",
            null,
            el("span", { class: "date" }, model.longDay(date, today)),
            el("span", { class: "dow" }, model.formatDay(date, { weekday: "long" })),
            ...view.later.filter((item) => item.date === date).map((item) => itemNode(state, item, "div"))
          )
        )
      )
    );
    if (dates.length > LATER_SHOWN) {
      const rest = dates.length - LATER_SHOWN;
      const text = state.allLater ? "Show fewer dates" : `Show ${model.plural(rest, "more date")}`;
      box.append(
        button(
          text,
          () => {
            state.allLater = !state.allLater;
            renderLater(state, view);
            box.querySelector("[data-focus]").focus();
          },
          { class: "btn more", "data-focus": "later:more" }
        )
      );
    }
  }

  function renderWeek(state, actions) {
    // Every class shown counts, so "All classes" is only said when it is true.
    const view = model.weekModel(state.data.timeline, state.offset, state.shown.length);
    renderHead(state, view);
    renderStanding(state, actions.whatIf);
    renderLate(state, view);
    renderSpread(state, view, actions);
    renderLater(state, view);
    $("term").textContent = model.termName(state.data.classes);
  }

  globalThis.Dash = Object.assign(globalThis.Dash || {}, {
    dom: { el, icon, button, colorClass, labelOf },
    week: { renderWeek },
  });
})();
