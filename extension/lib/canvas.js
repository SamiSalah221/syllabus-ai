// Reading Canvas, in one place, for both the panel on a course page and the page
// that shows every class.
//
// Nothing here knows where it is running. The caller says which Canvas (origin),
// how to fetch, and how to turn HTML into a Document, so the content script, the
// service worker, the extension page and the tests all use the same code.

(function (root) {
  "use strict";

  // Canvas prefixes its JSON with a loop that never ends, so a stolen response
  // cannot be read by assigning to an array constructor. It has to come off
  // before parsing.
  const JSON_PREFIX = "while(1);";
  const MAX_PAGES = 30;
  const MAX_FILES = 4;

  class CanvasError extends Error {
    constructor(code, message, status) {
      super(message);
      this.name = "CanvasError";
      this.code = code;
      this.status = status;
    }
  }

  const SIGNED_OUT_MESSAGE = "You are signed out of Canvas. Sign in to Canvas, then try again.";

  function signedOut(status) {
    return new CanvasError("signed_out", SIGNED_OUT_MESSAGE, status);
  }

  function parseJson(body) {
    return JSON.parse(body.startsWith(JSON_PREFIX) ? body.slice(JSON_PREFIX.length) : body);
  }

  // Canvas pages long lists and says where the next page is in the Link header.
  function nextLink(header) {
    const match = String(header || "").match(/<([^>]*)>\s*;\s*rel="next"/);
    return match ? match[1] : null;
  }

  // Canvas gives due times as UTC instants, and 11:59 PM in America is already
  // tomorrow in UTC. Only the browser knows the student's zone, so the local day
  // and time are worked out here and sent along.
  function localDue(value, timeZone) {
    if (!/^\d{4}-\d{2}-\d{2}T/.test(value || "")) return {};
    const instant = new Date(value);
    if (Number.isNaN(instant.getTime())) return {};

    const format = (options) =>
      new Intl.DateTimeFormat("en-US", { timeZone, ...options }).formatToParts(instant);
    const day = format({ year: "numeric", month: "2-digit", day: "2-digit" });
    const get = (type) => day.find((part) => part.type === type).value;
    const time = format({ hour: "numeric", minute: "2-digit" })
      .map((part) => part.value)
      .join("")
      // Some versions put a narrow space before PM.
      .replace(/\s/g, " ");

    return { due_on: `${get("year")}-${get("month")}-${get("day")}`, due_time: time };
  }

  // What to call a course when the API will not say. The first breadcrumb on
  // real Canvas is "My Dashboard", so it is the one that links to this course
  // that counts.
  function nameFromPage(doc, courseId) {
    const crumb = [...doc.querySelectorAll("#breadcrumbs a[href]")].find((a) =>
      new RegExp(`/courses/${courseId}/?$`).test(a.getAttribute("href") || "")
    );
    const fromCrumb = crumb && crumb.textContent.trim();
    return fromCrumb || String(doc.title || "").replace(/^Syllabus for /i, "").trim() || "Course";
  }

  function scrapeAssignments(doc) {
    const rows = doc.querySelectorAll(".syllabus_assignment");
    const assignments = [];

    rows.forEach((row) => {
      const name = row.querySelector("td.name");
      if (!name || !name.textContent.trim()) return;

      const dueCell = row.querySelector("td.dates, td.due, .due_date");
      assignments.push({
        name: name.textContent.trim(),
        due_at: dueCell ? dueCell.textContent.trim() || null : null,
        points_possible: null,
      });
    });

    return assignments;
  }

  function syllabusText(doc) {
    const element =
      doc.querySelector("#course_syllabus") ||
      doc.querySelector(".syllabus_content") ||
      doc.querySelector("#course_syllabus_body");
    if (!element) return "";
    return (element.innerText || element.textContent || "").trim();
  }

  // A Canvas file link goes to a preview page, not to the file. Following it
  // returns HTML, which the server then refuses, and the whole thing reads as
  // "cannot read the syllabus". The bytes live at the download endpoint, and
  // download_frd is what makes Canvas send the file rather than another
  // redirect to the preview.
  function toDownloadUrl(href, courseId, origin) {
    const url = new URL(href, origin);
    const fileId = fileIdOf(url.href);

    if (!fileId) return url.href;

    return new URL(`/courses/${courseId}/files/${fileId}/download?download_frd=1`, origin).href;
  }

  function fileIdOf(url) {
    return (new URL(url).pathname.match(/\/files\/(\d+)/) || [])[1] || null;
  }

  // Attached files, and whether they look like the syllabus itself. There is no
  // length rule for the page text: instructors put a paragraph, or a whole
  // schedule, on the page and attach the document that answers everything.
  function findAttachedFiles(doc, courseId, origin, deep) {
    const links = [...doc.querySelectorAll("a[href]")];
    const seen = new Set();
    const found = [];

    links.forEach((a) => {
      const href = a.getAttribute("href") || "";
      const label = (a.textContent || "").trim();
      const title = a.getAttribute("title") || "";
      const haystack = `${href} ${label} ${title}`.toLowerCase();

      const isFile = /\/files\/\d+/.test(href) || /\.(pdf|docx)(\?|$)/i.test(href);
      if (!isFile) return;

      // Word as well as PDF. A real course attaches its syllabus as a .docx.
      const looksLikeDocument = /\.(pdf|docx)/i.test(haystack);
      const namedLikeSyllabus = /syllab|course info|greensheet|outline/i.test(haystack);

      // A document on another site is usually a policy the syllabus cites, not
      // part of it. Asking permission to open that one is asking for nothing.
      const elsewhere = new URL(href, origin).origin !== new URL(origin).origin;
      if (elsewhere && !/\/files\/\d+/.test(href) && !namedLikeSyllabus) return;

      // A normal read takes the document that announces itself as the syllabus.
      // A deeper search takes every attachment, because the grading policy is
      // often a separate file with a name nothing could have guessed.
      if (!deep && !(looksLikeDocument || namedLikeSyllabus)) return;

      const url = toDownloadUrl(href, courseId, origin);
      if (seen.has(url)) return;
      seen.add(url);

      found.push({ url, name: label || title || "attachment" });
    });

    // Most syllabus looking first, so the cap keeps the useful ones.
    found.sort((a, b) => {
      const score = (f) => (/syllab/i.test(f.name + f.url) ? 0 : 1);
      return score(a) - score(b);
    });

    return found.slice(0, MAX_FILES);
  }

  // Messages to and from a service worker are JSON, so bytes travel as text.
  // Chunked to avoid blowing the argument limit on apply.
  function toBase64(bytes) {
    let binary = "";
    for (let i = 0; i < bytes.length; i += 8192) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
    }
    return btoa(binary);
  }

  function createClient({ origin, fetch, parseHtml, credentials = "same-origin", timeZone }) {
    const absolute = (path) => new URL(path, origin).href;

    // One request to the API. A redirect is never followed: the API only
    // redirects to send somebody to sign in, often to another host, and
    // following it would end as a meaningless network error.
    async function request(url) {
      let response;
      try {
        response = await fetch(url, {
          headers: { Accept: "application/json" },
          credentials,
          redirect: "manual",
        });
      } catch (err) {
        throw new CanvasError("offline", "Canvas could not be reached. Check your connection and try again.");
      }

      const path = new URL(url).pathname;
      if (response.type === "opaqueredirect" || (response.status >= 300 && response.status < 400)) {
        throw signedOut(response.status);
      }
      if (response.status === 401 || response.status === 403) {
        // Canvas says 401 both for "who are you" and for "not yours". Only the
        // first one means signed out, and it says which in the body.
        const body = await response.text().catch(() => "");
        if (response.status === 401 && !/"unauthorized"/.test(body)) throw signedOut(401);
        throw new CanvasError("forbidden", `${path} returned ${response.status}`, response.status);
      }
      if (!response.ok) {
        throw new CanvasError(`http_${response.status}`, `${path} returned ${response.status}`, response.status);
      }

      const body = await response.text();
      try {
        return { data: parseJson(body), link: response.headers.get("link") };
      } catch (err) {
        throw new CanvasError("bad_response", `${path} did not return JSON`, response.status);
      }
    }

    async function json(path) {
      return (await request(absolute(path))).data;
    }

    // Every page of a list, following the Link header, on this Canvas only.
    async function list(path) {
      let url = absolute(path);
      let items = [];

      for (let page = 0; url && page < MAX_PAGES; page += 1) {
        const { data, link } = await request(url);
        if (!Array.isArray(data)) {
          throw new CanvasError("bad_response", "unexpected response shape");
        }
        items = items.concat(data);

        const next = nextLink(link);
        url = next && new URL(next, origin).origin === new URL(origin).origin
          ? new URL(next, origin).href
          : null;
      }
      return items;
    }

    async function activeCourses() {
      const raw = await list(
        "/api/v1/courses?enrollment_state=active&enrollment_type=student" +
          "&include[]=term&include[]=total_scores&per_page=100"
      );

      // A course closed by date comes back as an id and nothing else.
      return raw
        .filter((c) => c && c.id && c.name)
        .map((c) => {
          const enrolled = (c.enrollments || []).find((e) => e && /student/i.test(e.type || "")) || {};
          const score = enrolled.computed_current_score;
          return {
            courseId: c.id,
            name: c.name,
            code: c.course_code || "",
            term: (c.term && c.term.name) || "",
            startsAt: (c.term && c.term.start_at) || c.start_at || null,
            endsAt: (c.term && c.term.end_at) || c.end_at || null,
            createdAt: c.created_at || null,
            weighted: c.apply_assignment_group_weights,
            official:
              score === null || score === undefined
                ? null
                : { score: Number(score), letter: enrolled.computed_current_grade || null },
          };
        });
    }

    async function courseName(courseId) {
      const raw = await json(`/api/v1/courses/${courseId}`);
      return (raw && (raw.name || raw.course_code)) || null;
    }

    // false when the course grades on points, whatever weights its groups carry.
    async function weighted(courseId) {
      const raw = await json(`/api/v1/courses/${courseId}`);
      return raw ? raw.apply_assignment_group_weights : undefined;
    }

    // The rows sent with a syllabus: no submission and no score.
    async function assignmentRows(courseId) {
      const raw = await list(`/api/v1/courses/${courseId}/assignments?per_page=100`);
      return raw
        .filter((a) => a && a.name)
        .map((a) => ({
          name: a.name,
          due_at: a.due_at || null,
          points_possible: a.points_possible ?? null,
          ...localDue(a.due_at, timeZone),
        }));
    }

    async function syllabus(courseId) {
      const url = absolute(`/courses/${courseId}/assignments/syllabus`);
      let response;
      try {
        response = await fetch(url, { credentials });
      } catch (err) {
        // A sign in page on another host cannot be followed from here, so it
        // looks like a dead network until the redirect is asked about.
        const probe = await fetch(url, { credentials, redirect: "manual" }).catch(() => null);
        if (probe && probe.type === "opaqueredirect") throw signedOut(0);
        throw new CanvasError("offline", "Canvas could not be reached. Check your connection and try again.");
      }

      const landed = response.url ? new URL(response.url) : null;
      const sentToLogin =
        landed && (landed.origin !== new URL(origin).origin || landed.pathname.startsWith("/login"));
      if (response.status === 401 || sentToLogin) throw signedOut(response.status);
      if (!response.ok) {
        throw new CanvasError(
          `http_${response.status}`,
          `Failed to load syllabus page: ${response.status}`,
          response.status
        );
      }

      const doc = parseHtml(await response.text());
      return { text: syllabusText(doc), doc };
    }

    // Due dates the way Canvas actually holds them, rather than the way a model
    // guesses them out of prose.
    async function assignments(courseId, doc) {
      try {
        const rows = await assignmentRows(courseId);
        if (rows.length > 0) return rows;
      } catch (err) {
        // Some instances disable the API for browser sessions, or the course has
        // none. The syllabus page carries the same table, so fall back to it.
      }

      return doc ? scrapeAssignments(doc) : [];
    }

    // With the student's own submissions, for the timeline. Held in memory only.
    function assignmentsWithSubmissions(courseId) {
      return list(`/api/v1/courses/${courseId}/assignments?include[]=submission&per_page=100`);
    }

    function assignmentGroups(courseId) {
      return list(
        `/api/v1/courses/${courseId}/assignment_groups` +
          "?include[]=assignments&include[]=submission&per_page=100"
      );
    }

    // What Canvas itself says the grade is, which is the number the student sees
    // on their own grades page and the one to trust over anything recomputed.
    async function currentScore(courseId) {
      const raw = await json(
        `/api/v1/courses/${courseId}/enrollments?user_id=self&type[]=StudentEnrollment`
      );
      if (!Array.isArray(raw) || raw.length === 0) {
        throw new CanvasError("no_enrollment", "no student enrollment returned");
      }

      const grades = raw[0].grades || {};
      const score = grades.current_score;
      return score === null || score === undefined
        ? null
        : { score: Number(score), letter: grades.current_grade || null };
    }

    // Where Canvas would serve a file from. A redirect cannot be inspected from
    // a browser, so this is the only way to name the host that needs permission.
    async function publicFileUrl(fileId) {
      const raw = await json(`/api/v1/files/${fileId}/public_url`);
      return (raw && raw.public_url) || null;
    }

    async function fetchDocument(url) {
      const response = await fetch(url, { credentials });
      if (!response.ok) {
        const why = [401, 403].includes(response.status)
          ? "Canvas does not let you open it"
          : response.status < 500
            ? "the link to it is broken in Canvas"
            : "Canvas had a problem sending it";
        throw new CanvasError(`http_${response.status}`, why, response.status);
      }

      const bytes = new Uint8Array(await response.arrayBuffer());

      // Canvas answers a preview URL with a page rather than a file, and sending
      // that on would fail later as an unreadable document, which says nothing
      // useful. %PDF- is a PDF; PK is a zip, which is what a .docx is.
      const header = String.fromCharCode.apply(null, bytes.subarray(0, 5));
      if (header !== "%PDF-" && header.slice(0, 2) !== "PK") {
        const type = (response.headers.get("content-type") || "").split(";")[0];
        throw new CanvasError("not_a_document", `that link gave back ${type || "something"} rather than a document`);
      }

      return { base64: toBase64(bytes), bytes: bytes.length };
    }

    // Everything a syllabus is made of: the page, the assignments and the
    // attached files. download(url) returns base64, because how a file can be
    // fetched depends on where this is running.
    async function readCourse(courseId, { deep = false, download, onFiles } = {}) {
      const page = await syllabus(courseId);
      const rows = await assignments(courseId, page.doc);
      const attachments = findAttachedFiles(page.doc, courseId, origin, deep);
      const files = [];
      let fileProblem = null;
      let needsOrigin = null;

      if (attachments.length > 0 && onFiles) onFiles(attachments.length);

      for (const file of attachments) {
        try {
          files.push(await download(file.url));
        } catch (err) {
          // One attachment that will not open must not lose the others, or the
          // page text, or the whole read.
          console.warn("[SyllabusAI] could not read", file.url, err);
          fileProblem = `${file.name}: ${err.message}`;
          if (err.origin) needsOrigin = err.origin;
        }
      }

      return { syllabusText: page.text, assignments: rows, files, fileProblem, needsOrigin };
    }

    return {
      origin,
      json,
      list,
      activeCourses,
      courseName,
      weighted,
      assignmentRows,
      syllabus,
      assignments,
      assignmentsWithSubmissions,
      assignmentGroups,
      currentScore,
      publicFileUrl,
      fetchDocument,
      readCourse,
    };
  }

  const api = {
    CanvasError,
    JSON_PREFIX,
    createClient,
    localDue,
    nameFromPage,
    parseJson,
    nextLink,
    scrapeAssignments,
    syllabusText,
    toDownloadUrl,
    fileIdOf,
    findAttachedFiles,
    toBase64,
  };

  root.SyllabusAI = Object.assign(root.SyllabusAI || {}, { canvas: api });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
