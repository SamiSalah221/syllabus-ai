const test = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");

const canvas = require("../lib/canvas.js");
const { element, page } = require("./fake-dom.js");

const ORIGIN = "https://school.instructure.com";

function reply(body, { status = 200, link = null, type = "basic", url = "" } = {}) {
  const text = typeof body === "string" ? body : "while(1);" + JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    type,
    url,
    headers: { get: (name) => (name.toLowerCase() === "link" ? link : null) },
    text: async () => text,
  };
}

function client(answers, options = {}) {
  const asked = [];
  const fetch = async (url, init) => {
    asked.push({ url, init });
    return answers(url, init);
  };
  return { asked, ...canvas.createClient({ origin: ORIGIN, fetch, parseHtml: () => page(), ...options }) };
}

test("lists follow the Link header, on this Canvas only", async () => {
  const c = client((url) => {
    if (url.includes("page=2")) return reply([2], { link: '<https://evil.example/x>; rel="next"' });
    return reply([1], { link: `<${ORIGIN}/api/v1/things?page=2>; rel="next", <${ORIGIN}/a>; rel="last"` });
  });
  assert.deepEqual(await c.list("/api/v1/things"), [1, 2]);
  assert.equal(c.asked.length, 2);
  assert.equal(c.asked[0].init.redirect, "manual");
});

test("signed out is not an empty list", async () => {
  const unauthenticated = client(() => reply({ status: "unauthenticated" }, { status: 401 }));
  await assert.rejects(unauthenticated.activeCourses(), { code: "signed_out" });

  const redirected = client(() => reply("", { status: 0, type: "opaqueredirect" }));
  await assert.rejects(redirected.assignmentGroups(1), { code: "signed_out" });

  const notYours = client(() => reply({ status: "unauthorized" }, { status: 401 }));
  await assert.rejects(notYours.currentScore(1), { code: "forbidden" });

  const loginPage = client(() => reply("<html>", { url: `${ORIGIN}/login/canvas` }));
  await assert.rejects(loginPage.syllabus(1), { code: "signed_out" });

  // A sign in on another host cannot be followed from a page.
  const elsewhere = client((url, init) => {
    if (init.redirect === "manual") return reply("", { status: 0, type: "opaqueredirect" });
    throw new TypeError("Failed to fetch");
  });
  await assert.rejects(elsewhere.syllabus(1), { code: "signed_out" });
});

test("assignment rows carry no submission, and fall back to the page", async () => {
  const ok = client(() => reply([{ name: "A", due_at: null, points_possible: 5, submission: { score: 4 } }]));
  assert.deepEqual(await ok.assignments(1), [{ name: "A", due_at: null, points_possible: 5 }]);

  const off = client(() => reply("", { status: 500 }));
  const cells = { "td.name": element({}, " Lab "), "td.dates, td.due, .due_date": element({}, "Mar 11") };
  const doc = page({ all: { ".syllabus_assignment": [{ querySelector: (s) => cells[s] }] } });
  assert.deepEqual(await off.assignments(1, doc), [{ name: "Lab", due_at: "Mar 11", points_possible: null }]);
});

test("11:59 PM in Arizona is due that day, not the UTC one", () => {
  const due = "2023-08-22T06:59:00Z";
  assert.deepEqual(canvas.localDue(due, "America/Phoenix"), { due_on: "2023-08-21", due_time: "11:59 PM" });
  assert.deepEqual(canvas.localDue(due, "Asia/Tokyo"), { due_on: "2023-08-22", due_time: "3:59 PM" });
  assert.deepEqual(canvas.localDue("Mar 11 by 11:59pm", "America/Phoenix"), {});

  // And through the machine's own zone, which is what the browser uses.
  const script =
    `const c=require(${JSON.stringify(require.resolve("../lib/canvas.js"))});` +
    `process.stdout.write(c.localDue(${JSON.stringify(due)}).due_on)`;
  const inZone = (TZ) => execFileSync(process.execPath, ["-e", script], { env: { ...process.env, TZ } }).toString();
  assert.equal(inZone("America/Phoenix"), "2023-08-21");
  assert.equal(inZone("Europe/Berlin"), "2023-08-22");
});

test("the course name never comes from the first breadcrumb", () => {
  const crumbs = [element({ href: "/" }, "My Dashboard"), element({ href: "/courses/330" }, " CSE 330 "),
    element({ href: "/courses/330/assignments/syllabus" }, "Syllabus")];
  const doc = page({ all: { "#breadcrumbs a[href]": crumbs }, title: "Syllabus for CSE 330: OS" });
  assert.equal(canvas.nameFromPage(doc, "330"), "CSE 330");
  assert.equal(canvas.nameFromPage(page({ title: "Syllabus for CSE 330: OS" }), "330"), "CSE 330: OS");
});

test("attached files: the syllabus by default, everything when asked", () => {
  const links = [
    element({ href: "/courses/9/files/2?wrap=1", title: "Rubric" }, "Rubric"),
    element({ href: "/courses/9/files/1?wrap=1" }, "Syllabus.pdf"),
    element({ href: "/courses/9/pages/x" }, "A page"),
  ];
  const doc = page({ all: { "a[href]": links } });
  assert.deepEqual(canvas.findAttachedFiles(doc, 9, ORIGIN, false), [
    { url: `${ORIGIN}/courses/9/files/1/download?download_frd=1`, name: "Syllabus.pdf" },
  ]);
  assert.equal(canvas.findAttachedFiles(doc, 9, ORIGIN, true).length, 2);
});

test("a preview page is not a document", async () => {
  const c = client(() => ({
    ok: true,
    headers: { get: () => "text/html; charset=utf-8" },
    arrayBuffer: async () => new TextEncoder().encode("<!DOCTYPE html>").buffer,
  }));
  await assert.rejects(c.fetchDocument(`${ORIGIN}/x`), /text\/html rather than a document/);
});

test("reading a course keeps what it can and names the host it needs", async (t) => {
  t.mock.method(console, "warn", () => {});
  const doc = page({
    one: { "#course_syllabus": { innerText: " Hello " } },
    all: { "a[href]": [element({ href: "/files/1" }, "Syllabus.pdf")] },
  });
  const c = client((url) => (url.includes("/api/") ? reply([]) : reply("<html>")), { parseHtml: () => doc });
  const blocked = Object.assign(new Error("no permission"), { origin: "https://files.example" });
  const read = await c.readCourse(9, { download: async () => Promise.reject(blocked) });
  assert.equal(read.syllabusText, "Hello");
  assert.deepEqual(read.files, []);
  assert.equal(read.needsOrigin, "https://files.example");
  assert.equal(read.fileProblem, "Syllabus.pdf: no permission");
});

test("a policy on another site is not part of the syllabus", () => {
  // CSE 485 links its syllabus and a Board of Regents policy side by side, and
  // the student was asked to allow a site that had nothing to do with the class.
  const links = [
    element({ href: "/courses/9/files/1?wrap=1" }, "PDF Version of Current Syllabus"),
    element({ href: "https://public.azregents.edu/Policy%20Manual/5-308.pdf" }, "5-308 F.14"),
    element({ href: "https://prof.example.edu/cse9.pdf" }, "Course syllabus"),
  ];
  const doc = page({ all: { "a[href]": links } });
  const names = (deep) => canvas.findAttachedFiles(doc, 9, ORIGIN, deep).map((f) => f.name);
  assert.deepEqual(names(false), ["PDF Version of Current Syllabus", "Course syllabus"]);
  assert.deepEqual(names(true), ["PDF Version of Current Syllabus", "Course syllabus"]);
});
