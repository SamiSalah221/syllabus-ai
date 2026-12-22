"""A fake Canvas server, so the extension can be tested without a Canvas account.

The content script only needs a few things from a Canvas page: a URL of the form
/courses/<id>, a breadcrumb holding the course name, and a syllabus page at
/courses/<id>/assignments/syllabus containing the syllabus in a known element.
This serves exactly that, using the syllabi already in the repository.

    python scripts/mock_canvas.py
    # then open http://localhost:8100/courses/310
    python scripts/mock_canvas.py --login
    # the same, signed out until you visit http://localhost:8100/login

Course files are served the way Canvas serves them: the download address
redirects to another origin (the second port), which sends no CORS headers. A
page cannot follow that, so only an extension allowed on the file host can.

Add "http://localhost:8100/*" to the manifest's content_scripts matches while
testing. scripts/package_extension.py strips local addresses from the zip.
"""

import html
import json
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

REPO_ROOT = Path(__file__).parent.parent
SYLLABI_DIR = REPO_ROOT / "data" / "eval" / "syllabi"
PORT = 8100
FILE_PORT = 8101
SESSION_COOKIE = "mock_canvas_session=signed-in"

# Small on purpose, so anything listing courses has to follow the Link header.
COURSES_PAGE_SIZE = 3

# Canvas prefixes its JSON with an infinite loop so a stolen response cannot be
# read by overriding the array constructor. The extension strips it, so the mock
# has to send it or that code path is never exercised.
JSON_PREFIX = "while(1);"

# Assignments the fake API returns, with real timestamps. These deliberately
# disagree with the dates written in the syllabus prose, which is the whole
# point: the scraped ones should win.
ASSIGNMENTS = [
    {"name": "Programming Assignment 3", "due_at": "2026-03-06T06:59:00Z", "points_possible": 100},
    {"name": "Programming Assignment 4", "due_at": "2026-04-03T06:59:00Z", "points_possible": 100},
    {"name": "Final Project", "due_at": "2026-04-28T06:59:00Z", "points_possible": 150},
]

# A course whose syllabus page is almost empty and links a PDF instead, which is
# how a lot of real courses are set up.
PDF_COURSE = "999"

# Assignment groups with weights and the student's own scores, which is where the
# grade calculator gets its numbers. Deliberately mixed: one category fully
# graded, one partly, one not started, so the "graded out of" display and the
# "do not treat ungraded as zero" rule both get exercised.
ASSIGNMENT_GROUPS = [
    {
        "id": 1,
        "name": "Programming Assignments",
        "group_weight": 30,
        "assignments": [
            {"id": 11, "name": "Programming Assignment 1", "points_possible": 100,
             "submission": {"score": 92}},
            {"id": 12, "name": "Programming Assignment 2", "points_possible": 100,
             "submission": {"score": 88}},
            {"id": 13, "name": "Programming Assignment 3", "points_possible": 100,
             "submission": {"score": None}},
        ],
    },
    {
        "id": 2,
        "name": "Midterm Exam",
        "group_weight": 25,
        "assignments": [
            {"id": 21, "name": "Midterm Exam", "points_possible": 100,
             "submission": {"score": 78}},
        ],
    },
    {
        "id": 3,
        "name": "Final Exam",
        "group_weight": 30,
        "assignments": [
            {"id": 31, "name": "Final Exam", "points_possible": 100, "submission": None},
        ],
    },
    {
        "id": 4,
        "name": "Quizzes",
        "group_weight": 10,
        "assignments": [
            {"id": 41, "name": "Quiz 1", "points_possible": 20, "submission": {"score": 18}},
            {"id": 42, "name": "Quiz 2", "points_possible": 20, "submission": {"score": 15}},
        ],
    },
    {
        "id": 5,
        "name": "Participation",
        "group_weight": 5,
        "assignments": [
            {"id": 51, "name": "Participation", "points_possible": 50, "submission": None},
        ],
    },
]

# What Canvas itself reports. Deliberately not equal to what the categories above
# average out to (84.2), because in a real course it often is not: Canvas drops
# lowest scores, excuses assignments, and allows extra credit, none of which the
# calculator can see. The divergence is the point, and the widget handles it by
# showing this number rather than its own whenever nothing has been edited.
ENROLLMENT = [
    {
        "type": "StudentEnrollment",
        "grades": {"current_score": 85.5, "current_grade": "B"},
    }
]

# A course shaped like a real one that broke the calculator. CSE 330 at ASU
# reports assignment group weights adding up to 231.8 percent, because the
# instructor left five categories at 20 percent each with nothing in them and
# set up three separate midterm sittings. Code that assumed weights add to 100
# told the student they had "124.8 percent still to play for".
#
# The weights below are the real ones, so they total 231.8 exactly. The scores
# are invented, because a fixture does not need anybody's real marks.
def _group(gid, name, weight, scores=(), rules=None):
    """One assignment group. scores is a list of (points_possible, score)."""
    group = {
        "id": gid,
        "name": name,
        "group_weight": weight,
        "assignments": [
            {
                "id": gid * 100 + n,
                "name": f"{name} {n + 1}",
                "points_possible": possible,
                "submission": {"score": score},
            }
            for n, (possible, score) in enumerate(scores)
        ],
    }
    if rules:
        group["rules"] = rules
    return group


WEIRD_WEIGHT_GROUPS = [
    _group(101, "Project 1", 5, [(100, 100)]),
    _group(102, "Project 2", 10, [(100, 80)]),
    _group(103, "Project 3", 10, [(100, 95)]),
    _group(104, "Project 4", 10, [(100, 90)]),
    _group(105, "Project 5", 10, [(100, 88)]),
    _group(106, "Midterm Exam", 24.75, [(100, 47.6)]),
    _group(107, "Final Exam", 24.3, [(100, 85.2)]),
    _group(108, "Bonus Attendance", 3, [(100, 66.7)]),
    # The lowest quiz is dropped, so this is worth 90 rather than 63.3. Canvas
    # honours that rule and the panel used to ignore it.
    _group(109, "Quizzes", 10, [(10, 10), (10, 1), (10, 8)], rules={"drop_lowest": 1}),
    # Two more sittings of the same exam, neither taken, and a zero weight
    # category. All three are real and all three used to distort the total.
    _group(110, "Midterm Exam: Wednesday", 16.83),
    _group(111, "Midterm Exam Makeup (Wednesday)", 7.92),
    _group(112, "Proctor Test Exam", 0),
]

# The five that hold nothing. Canvas shows them in the sidebar and counts them
# in its own total, which is where 231.8 percent comes from.
WEIRD_WEIGHT_GROUPS += [
    _group(200 + n, name, 20)
    for n, name in enumerate(
        [
            "SCAI Lessons",
            "Assignments Req - Fulton Difference & 2-year Career Plan",
            "Assignments Req - Career Exploration Experience",
            "Assignments Req - Academic Advising",
            "Advising - Registration",
        ]
    )
]

# What Canvas itself says the grade is for that course, which the panel shows
# above its own arithmetic and never recomputes.
WEIRD_WEIGHT_ENROLLMENT = [
    {
        "id": 902,
        "type": "StudentEnrollment",
        "grades": {"current_score": 79.6, "current_grade": "C+"},
    }
]

# The course id that serves the shape above.
WEIRD_WEIGHT_COURSE = "330"

# Course id to the syllabus it serves. Ids are arbitrary, they only have to be
# numeric so the content script's URL pattern matches.
COURSES = {
    "310": ("CSE 310: Data Structures and Algorithms", "cse310_data_structures.txt"),
    "267": ("MAT 267: Calculus for Engineers III", "mat267_calculus.txt"),
    "101": ("ENG 101: First Year Composition", "eng101_composition.txt"),
    "201": ("BIO 201: Human Anatomy and Physiology I", "bio201_anatomy.txt"),
    "360": ("CSE 360: Introduction to Software Engineering", "cse360_software_engineering.txt"),
    WEIRD_WEIGHT_COURSE: ("CSE 330: Operating Systems", "cse310_data_structures.txt"),
    "250": ("HIS 250: A Course From Two Years Ago", "eng101_composition.txt"),
}

PDF_COURSE_TITLE = "CSE 445: A Course Whose Syllabus Is A File"


def _due(days: int) -> str:
    """11:59 PM Arizona time, this many days from today."""
    day = datetime.now(timezone.utc) - timedelta(hours=7) + timedelta(days=days)
    due = day.replace(hour=23, minute=59, second=0, microsecond=0) + timedelta(hours=7)
    return due.strftime("%Y-%m-%dT%H:%M:%SZ")


def timeline_assignments(course: str) -> list[dict]:
    """Assignments around today with the student's submissions, so every group
    and status on the all classes page has something in it."""
    rows = [
        ("Homework 1", -3, {"missing": True, "workflow_state": "unsubmitted"}),
        ("Homework 2", -2, {"submitted_at": _due(-2), "late": True}),
        ("Reading Response", 0, {"workflow_state": "unsubmitted"}),
        ("Lab 4", 8, {"workflow_state": "unsubmitted"}),
        ("Term Paper", 30, {"workflow_state": "unsubmitted"}),
    ]
    live = [
        {
            "id": int(course) * 100 + n,
            "name": name,
            "due_at": _due(days),
            "points_possible": 10,
            "submission_types": ["online_upload"],
            "submission": submission,
        }
        for n, (name, days, submission) in enumerate(rows)
    ]
    return ASSIGNMENTS + live


# Canvas keeps finished courses "active" for years. Only its term dates say so.
OLD_COURSE = "250"


def _term(course: str) -> dict:
    now = datetime.now(timezone.utc)
    offset = timedelta(days=730) if course == OLD_COURSE else timedelta()
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    return {
        "name": "An old term" if course == OLD_COURSE else "This term",
        "start_at": (now - offset - timedelta(days=80)).strftime(stamp),
        "end_at": (now - offset + timedelta(days=60)).strftime(stamp),
    }


def breadcrumbs(course: str, code: str) -> str:
    """The shape real Canvas has: the dashboard first, never the course name."""
    crumbs = [
        ("/", "My Dashboard"),
        (f"/courses/{course}", code),
        (f"/courses/{course}/assignments/syllabus", "Syllabus"),
    ]
    return '<nav id="breadcrumbs"><ul>' + "".join(
        f'<li><a href="{href}"><span class="ellipsible">{html.escape(label)}</span></a></li>'
        for href, label in crumbs
    ) + "</ul></nav>"


def active_courses() -> list[dict]:
    titles = {cid: title for cid, (title, _) in COURSES.items()}
    titles[PDF_COURSE] = PDF_COURSE_TITLE
    listed = []
    for cid, title in sorted(titles.items()):
        scores = WEIRD_WEIGHT_ENROLLMENT if cid == WEIRD_WEIGHT_COURSE else ENROLLMENT
        grades = scores[0]["grades"]
        listed.append(
            {
                "id": int(cid),
                "name": title,
                "course_code": title.split(":")[0],
                "term": _term(cid),
                "enrollments": [
                    {
                        "type": "student",
                        "computed_current_score": grades["current_score"],
                        "computed_current_grade": grades["current_grade"],
                    }
                ],
            }
        )
    return listed


def course_file(file_id: str) -> bytes:
    # 4243 is named "Detailed rubric", which nothing could guess is part of the
    # syllabus. Only the deeper search should reach it.
    if file_id == "4243":
        return build_pdf(
            "Detailed rubric\n"
            "Late work: one free 24 hour extension per semester.\n"
            "Regrade requests must be made within one week."
        )
    text = (SYLLABI_DIR / "cse360_software_engineering.txt").read_text(encoding="utf-8")
    return build_pdf(text)


PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Syllabus for {title}</title>
<style>
  body {{ font-family: "Lato", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         margin: 0; color: #2d3b45; background: #fff; }}
  .topbar {{ background: #394B58; color: #fff; padding: 10px 20px; font-size: 14px; }}
  .wrap {{ max-width: 1100px; margin: 0 auto; padding: 18px 24px 80px; }}
  #breadcrumbs {{ font-size: 13px; color: #6b7780; margin-bottom: 18px; }}
  #breadcrumbs ul {{ display: flex; gap: 10px; list-style: none; padding: 0; }}
  #breadcrumbs .ellipsible {{ color: #0374b5; }}
  h1 {{ font-size: 23px; font-weight: 400; border-bottom: 1px solid #c7cdd1;
       padding-bottom: 10px; }}
  pre {{ white-space: pre-wrap; font-family: inherit; font-size: 14px; line-height: 1.6; }}
  .note {{ background: #f5f5f5; border-left: 3px solid #0374b5; padding: 10px 14px;
          font-size: 13px; color: #556; margin-bottom: 20px; }}
</style>
</head>
<body>
<div class="topbar">Canvas</div>
<div class="wrap">
  {crumbs}
  <div class="note">
    Mock Canvas page for local testing. Not real Canvas, but shaped the way the
    extension expects: a numeric course URL, a breadcrumbs, and a syllabus page.
  </div>
  <h1>Course Syllabus</h1>
  <div id="course_syllabus" class="syllabus_content"><pre>{body}</pre></div>
</div>
</body>
</html>"""


PDF_PAGE = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8" /><title>Syllabus for {title}</title></head>
<body>
<div id="application">
  {crumbs}
  <h1>Course Syllabus</h1>
  <div id="course_syllabus" class="syllabus_content">
    <h2>Welcome to the course</h2>
    <p>
      Please see the attached syllabus for the full details of this course,
      including the grading breakdown, the late work policy, the schedule of
      topics, and how to reach me outside of class. Email me with any questions
      and I am happy to help.
    </p>
    <p>
      Class meets Tuesday and Thursday. Attendance is expected. Readings are
      posted a week ahead under Modules, and you should come having done them,
      because we discuss rather than lecture. Laptops are fine for notes.
      Office hours are listed in the attached document and I am also around
      after class most days if something is on your mind.
    </p>
    <p>
      A note on collaboration: talking through ideas is encouraged, submitting
      someone else's work is not, and the line between them is described at
      length in the syllabus. If you are unsure which side of it you are on,
      ask me first rather than afterwards.
    </p>
    <a class="instructure_file_link" title="Syllabus.pdf"
       href="/courses/{course}/files/4242?wrap=1">Syllabus.pdf</a>
    <a class="instructure_file_link" title="Grading rubric"
       href="/courses/{course}/files/4243?wrap=1">Detailed rubric</a>
  </div>
</div>
</body>
</html>"""


def build_pdf(text: str) -> bytes:
    """The smallest PDF that pypdf will read text out of.

    Written by hand rather than pulled from a library so the mock server has no
    dependencies the rest of the project does not already have.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()][:40]
    content = "BT /F1 10 Tf 40 750 Td 12 TL\n"
    for line in lines:
        escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        content += f"({escaped[:95]}) Tj T*\n"
    content += "ET"

    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n{body}\nendobj\n".encode("latin-1")

    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    ).encode()

    return bytes(out)


class Handler(BaseHTTPRequestHandler):
    @staticmethod
    def _course_id(parts):
        """The course id out of /api/v1/courses/<id>/whatever, or None."""
        if "courses" in parts:
            index = parts.index("courses")
            if index + 1 < len(parts):
                return parts[index + 1]
        return None

    def _signed_in(self) -> bool:
        if not self.server.require_login:
            return True
        return SESSION_COOKIE in (self.headers.get("Cookie") or "")

    def _redirect(self, location: str, cookie: str | None = None) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):  # noqa: N802 (name fixed by the stdlib)
        url = urlsplit(self.path)
        path = url.path.rstrip("/")
        parts = [p for p in path.split("/") if p]

        # SameSite=Lax, as Canvas sets its session cookie.
        if parts == ["login"]:
            return self._redirect("/", f"{SESSION_COOKIE}; Path=/; SameSite=Lax; HttpOnly")
        if parts == ["logout"]:
            return self._redirect("/", "mock_canvas_session=; Path=/; Max-Age=0; SameSite=Lax")

        if not self._signed_in():
            # The API says so in JSON. A page sends you to a sign in on another
            # host, as a school's single sign on does.
            if parts[:2] == ["api", "v1"]:
                return self._json({"status": "unauthenticated"}, status=401)
            return self._redirect(f"{self.server.file_origin}/sso")

        if not parts:
            return self._send(self._index())

        # The API, with the loop prefix Canvas really sends.
        if parts[:2] == ["api", "v1"]:
            query = parse_qs(url.query)
            course = self._course_id(parts)
            if parts == ["api", "v1", "courses"]:
                return self._course_list(query)
            if len(parts) == 4 and parts[2] == "courses":
                found = [c for c in active_courses() if str(c["id"]) == parts[3]]
                return self._json(found[0] if found else {}, status=200 if found else 404)
            if len(parts) == 5 and parts[2] == "files" and parts[4] == "public_url":
                return self._json(
                    {"public_url": f"{self.server.file_origin}/files/{parts[3]}?sig=mock"}
                )
            if parts[-1] == "assignments":
                if "submission" in query.get("include[]", []):
                    return self._json(timeline_assignments(course))
                return self._json(ASSIGNMENTS)
            if parts[-1] == "assignment_groups":
                if course == WEIRD_WEIGHT_COURSE:
                    return self._json(WEIRD_WEIGHT_GROUPS)
                return self._json(ASSIGNMENT_GROUPS)
            if parts[-1] == "enrollments":
                if course == WEIRD_WEIGHT_COURSE:
                    return self._json(WEIRD_WEIGHT_ENROLLMENT)
                return self._json(ENROLLMENT)
            return self._json([])

        if parts[0] != "courses" or len(parts) < 2:
            return self._send("<h1>Not found</h1>", status=404)

        course = parts[1]

        if course == PDF_COURSE:
            if "files" in parts:
                # Canvas answers a bare file URL with a preview page and only
                # sends the bytes from the download endpoint, which redirects to
                # its file service on another origin. Both are what made real
                # PDF syllabi unreadable.
                file_id = parts[parts.index("files") + 1]
                if "download" not in parts:
                    return self._send(
                        "<!DOCTYPE html><html><body><h1>File preview</h1>"
                        f"<iframe src='/courses/999/files/{file_id}/download'></iframe>"
                        "</body></html>"
                    )
                return self._redirect(f"{self.server.file_origin}/files/{file_id}?sig=mock")
            return self._send(
                PDF_PAGE.format(
                    title=PDF_COURSE_TITLE,
                    course=PDF_COURSE,
                    crumbs=breadcrumbs(PDF_COURSE, PDF_COURSE_TITLE.split(":")[0]),
                )
            )

        if course not in COURSES:
            return self._send("<h1>Not found</h1>", status=404)

        title, filename = COURSES[course]
        text = (SYLLABI_DIR / filename).read_text(encoding="utf-8")

        # Both the course page and the syllabus page serve the same content, which
        # is enough: the content script fetches the syllabus page and reads the
        # syllabus element out of it.
        return self._send(
            PAGE.format(
                title=html.escape(title),
                body=html.escape(text),
                crumbs=breadcrumbs(course, title.split(":")[0]),
            )
        )

    def _course_list(self, query) -> None:
        page = int(query.get("page", ["1"])[0])
        courses = active_courses()
        start = (page - 1) * COURSES_PAGE_SIZE
        link = None
        if start + COURSES_PAGE_SIZE < len(courses):
            host = self.headers.get("Host")
            link = (
                f"<http://{host}/api/v1/courses?enrollment_state=active"
                f'&include[]=total_scores&page={page + 1}>; rel="next"'
            )
        return self._json(courses[start : start + COURSES_PAGE_SIZE], link=link)

    def _index(self) -> str:
        links = "".join(
            f'<li><a href="/courses/{cid}">{html.escape(title)}</a></li>'
            for cid, (title, _) in sorted(COURSES.items())
        )
        links += (
            f'<li><a href="/courses/{PDF_COURSE}">'
            "CSE 445: a course whose syllabus is a PDF</a></li>"
        )
        return (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<title>Mock Canvas</title></head><body style='font-family:sans-serif;"
            "max-width:640px;margin:40px auto'>"
            "<h1>Mock Canvas</h1><p>Open a course, then use the SyllabusAI widget.</p>"
            f"<ul>{links}</ul></body></html>"
        )

    def _json(self, payload, status: int = 200, link: str | None = None) -> None:
        """Canvas prefixes JSON with a loop that never ends, so the mock does too."""
        body = JSON_PREFIX + json.dumps(payload)
        self._send(
            body,
            status=status,
            content_type="application/json; charset=utf-8",
            headers={"Link": link} if link else None,
        )

    def _send(
        self,
        body: str,
        status: int = 200,
        content_type: str = "text/html; charset=utf-8",
        headers: dict | None = None,
    ) -> None:
        self._send_bytes(body.encode("utf-8"), content_type, status, headers)

    def _send_bytes(
        self,
        payload: bytes,
        content_type: str,
        status: int = 200,
        headers: dict | None = None,
    ) -> None:
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        sys.stderr.write(f"  mock canvas: {fmt % args}\n")


class FileHandler(Handler):
    """The other origin: Canvas's file service and the school's sign in page.

    No CORS headers, on purpose. That is what stops a page from following the
    redirect here.
    """

    def do_GET(self):  # noqa: N802 (name fixed by the stdlib)
        parts = [p for p in urlsplit(self.path).path.split("/") if p]
        if len(parts) == 2 and parts[0] == "files":
            return self._send_bytes(course_file(parts[1]), "application/pdf")
        return self._send("<h1>Sign in to your school</h1>")


def start(port: int = 0, file_port: int = 0, require_login: bool = False):
    """Serve both origins on background threads. Port 0 picks a free one.

    Returns (canvas origin, file origin, stop). The two use different host names
    so that a browser treats them as different sites with separate permission.
    """
    files = ThreadingHTTPServer(("127.0.0.1", file_port), FileHandler)
    canvas = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    canvas.require_login = require_login
    canvas.file_origin = f"http://127.0.0.1:{files.server_port}"
    files.require_login = False
    files.file_origin = canvas.file_origin

    for server in (canvas, files):
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def stop() -> None:
        for server in (canvas, files):
            server.shutdown()
            server.server_close()

    return f"http://localhost:{canvas.server_port}", canvas.file_origin, stop


def main() -> int:
    if not SYLLABI_DIR.exists():
        print(f"No syllabi at {SYLLABI_DIR}")
        return 1

    require_login = "--login" in sys.argv[1:]
    origin, file_origin, stop = start(PORT, FILE_PORT, require_login)

    print(f"Mock Canvas on {origin}, files on {file_origin}")
    for cid, (title, _) in sorted(COURSES.items()):
        print(f"  {origin}/courses/{cid}   {title}")
    if require_login:
        print(f"Signed out until you open {origin}/login")

    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        stop()
        print("\nstopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
