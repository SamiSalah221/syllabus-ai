"""Make the Chrome Web Store screenshots: 1280x800 PNG files in docs/store/.

    python scripts/store_screenshots.py

The real extension runs in a real Chromium, as in check_extension.py, against a
sample term invented for these pictures: the classes, the people and the
syllabi are made up, and nothing leaves the machine. The clock is fixed to a
Monday in that term, so running this again gives the same pictures.

Needs Playwright for Python and its Chromium.
"""

import json
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).parent))

import check_extension as harness  # noqa: E402
import mock_canvas  # noqa: E402
from playwright.sync_api import expect, sync_playwright  # noqa: E402

OUT = Path(__file__).parent.parent / "docs" / "store"
SIZE = {"width": 1280, "height": 800}
ARIZONA = timezone(timedelta(hours=-7))
NOW = datetime(2027, 2, 8, 8, 12, tzinfo=ARIZONA)  # a Monday, week five
HOLIDAY = {"title": "Presidents Day holiday", "date": "2027-02-15"}


def at(month: int, day: int, hour: int = 23, minute: int = 59) -> str:
    local = datetime(2027, month, day, hour, minute, tzinfo=ARIZONA)
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def work(name, due, submission=None):
    return {
        "name": name,
        "due_at": due,
        "points_possible": 100,
        "submission_types": ["online_upload"],
        "submission": submission or {"workflow_state": "unsubmitted"},
    }


MISSING = {"missing": True, "workflow_state": "unsubmitted"}
TURNED_IN = {"submitted_at": at(2, 7, 20, 5), "workflow_state": "submitted"}


def group(name, weight, points, scores, ungraded):
    """scores are what was earned out of points; ungraded items are still to come."""
    marks = list(scores) + [None] * ungraded
    return {
        "name": name,
        "group_weight": weight,
        "assignments": [
            {"id": n, "name": f"{name} {n}", "points_possible": points, "submission": {"score": s}}
            for n, s in enumerate(marks, start=1)
        ],
    }


def facts(dates, grading, late, hours=None):
    return {
        "key_dates": [{"title": title, "date": day} for title, day in dates] + [HOLIDAY],
        "grading": [{"name": name, "weight_percent": weight} for name, weight in grading],
        "late_policy": late,
        "office_hours": hours,
        "contact": None,
    }


CLASSES = {
    101: {
        "name": "CSC 214: Data Structures",
        "grade": (89.4, "B+"),
        "assignments": [
            work("Lab 3: Linked Lists", at(2, 8), TURNED_IN),
            work("Programming Assignment 2: Hash Tables", at(2, 9)),
            work("Lab 4: Heaps", at(2, 17)),
        ],
        "groups": [
            group("Programming assignments", 30, 100, [91], 3),
            group("Labs", 20, 20, [17, 17.4], 6),
            group("Quizzes", 10, 20, [18, 19, 17.9], 5),
            group("Midterm exams", 20, 100, [], 2),
            group("Final exam", 20, 100, [], 1),
        ],
        "facts": facts(
            [("Midterm 1", "2027-02-12"), ("Midterm 2", "2027-04-02"),
             ("Final exam", "2027-05-05")],
            [("Programming assignments", 30), ("Labs", 20), ("Quizzes", 10),
             ("Midterm exams", 20), ("Final exam", 20)],
            "10 percent off for each day late, up to three days.",
            None,
        ),
    },
    102: {
        "name": "MTH 231: Calculus III",
        "grade": (79.1, "C+"),
        "assignments": [
            work("Homework 4: Partial Derivatives", at(2, 5), MISSING),
            work("Homework 5: The Chain Rule", at(2, 14)),
            work("Homework 6: Gradients", at(2, 19)),
        ],
        "groups": [
            group("Homework", 30, 10, [8, 7.5, 8.2], 7),
            group("Exams", 70, 100, [79], 2),
        ],
        "facts": facts(
            [("Quiz 3", "2027-02-10"), ("Midterm 2", "2027-03-24")],
            [("Homework", 30), ("Exams", 70)],
            "Late homework is not accepted. The lowest two are dropped.",
        ),
    },
    103: {
        "name": "PHY 142: Electricity and Magnetism",
        "grade": (91.6, "A-"),
        "assignments": [
            work("Prelab 4: Capacitors", at(2, 8)),
            work("Lab report 3: Electric Fields", at(2, 11, 17, 0)),
        ],
        "groups": [
            group("Labs", 30, 50, [46, 47], 8),
            group("Exams", 70, 100, [91], 3),
        ],
        "facts": facts(
            [("Exam 1", "2027-02-16"), ("Exam 2", "2027-03-30")],
            [("Labs", 30), ("Exams", 70)],
            "Lab reports lose 15 percent for each day late.",
        ),
    },
    104: {
        "name": "WRT 302: Technical Writing",
        "grade": (94.0, "A"),
        "assignments": [
            work("Peer review: memo draft", at(2, 7), MISSING),
            work("Memo, final draft", at(2, 12)),
            work("Proposal outline", at(2, 18)),
        ],
        "groups": [
            group("Papers", 70, 100, [95], 3),
            group("Peer review", 30, 20, [18.4], 3),
        ],
        "facts": facts(
            [("Portfolio due", "2027-04-30")],
            [("Papers", 70), ("Peer review", 30)],
            "One paper may be turned in two days late with no penalty.",
        ),
    },
}

# The class added by hand, which Canvas knows nothing about.
ETHICS = {
    "courseName": "PHL 210: Ethics of Technology",
    "manual": True,
    "syllabusText": "Reading responses are due in class. No late responses.",
    "extraction": "extracted",
    "summary": facts(
        [("Reading response 3", "2027-02-09"), ("Term paper", "2027-04-27")],
        [("Reading responses", 40), ("Term paper", 60)],
        "Reading responses are not accepted late.",
    ),
}

SYLLABUS = """CSC 214: Data Structures
Spring 2027, Monday and Wednesday, 10:30 to 11:45 AM
Instructor: Dr. Nadia Okafor

Course description
Lists, stacks, queues, trees, heaps, hash tables and graphs, and how to choose
between them. You will build each one and measure what it costs.

Grading
Programming assignments 30 percent, labs 20 percent, quizzes 10 percent,
two midterm exams 20 percent, final exam 20 percent.

Late work
A programming assignment loses 10 percent for each day it is late, up to
three days. Labs are due at the end of the lab session."""

COURSE_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Syllabus for CSC 214</title>
<style>
  body {{ font-family: "Segoe UI", sans-serif; margin: 0; color: #2d3b45; background: #fff; }}
  header {{ background: #394b58; color: #fff; padding: 14px 32px; font-weight: 600; }}
  main {{ margin: 0 0 0 48px; max-width: 700px; padding: 20px 0; }}
  nav {{ font-size: 14px; color: #0374b5; }}
  h1 {{ font-size: 26px; font-weight: 400; border-bottom: 1px solid #c7cdd1;
       padding-bottom: 10px; }}
  pre {{ white-space: pre-wrap; font: 15px/1.7 "Segoe UI", sans-serif; }}
</style></head>
<body><header>CSC 214: Data Structures</header>
<main>
  <nav id="breadcrumbs"><ul style="display:none"><li><a href="/courses/101">CSC 214</a></li></ul>
    CSC 214 / Syllabus</nav>
  <h1>Course Syllabus</h1>
  <div id="course_syllabus" class="syllabus_content"><pre>{body}</pre></div>
</main></body></html>"""


class SampleCanvas(mock_canvas.Handler):
    def do_GET(self):  # noqa: N802
        url = urlsplit(self.path)
        parts = [p for p in url.path.split("/") if p]
        if parts[:3] != ["api", "v1", "courses"]:
            return self._send(COURSE_PAGE.format(body=SYLLABUS))
        if len(parts) == 3:
            return self._json([listed(cid) for cid in CLASSES])
        course = CLASSES[int(parts[3])]
        if len(parts) == 4:
            return self._json(listed(int(parts[3])))
        if parts[4] == "assignments":
            rows = course["assignments"]
            if "submission" not in parse_qs(url.query).get("include[]", []):
                rows = [{k: v for k, v in r.items() if k != "submission"} for r in rows]
            return self._json(rows)
        if parts[4] == "assignment_groups":
            return self._json(course["groups"])
        score, letter = course["grade"]
        grades = {"current_score": score, "current_grade": letter}
        return self._json([{"type": "StudentEnrollment", "grades": grades}])


def listed(course_id: int) -> dict:
    course = CLASSES[course_id]
    score, letter = course["grade"]
    return {
        "id": course_id,
        "name": course["name"],
        "course_code": course["name"].split(":")[0],
        "apply_assignment_group_weights": True,
        "term": {"name": "Spring 2027", "start_at": "2027-01-11T07:00:00Z",
                 "end_at": "2027-05-07T07:00:00Z"},
        "enrollments": [{"type": "student", "computed_current_score": score,
                         "computed_current_grade": letter}],
    }


PANEL_QUESTION = "Can I turn in a programming assignment late?"
PANEL_ANSWER = (
    "Yes. A programming assignment loses **10 percent for each day** it is late, "
    "for up to three days.\n\nLabs are different: they are due at the end of the lab session."
)
PANEL_SOURCE = (
    "A programming assignment loses 10 percent for each day it is late, up to three days. "
    "Labs are due at the end of the lab session."
)

ALL_QUESTION = "What are the late work policies in my classes?"
ALL_ANSWER = (
    "- **CSC 214:** 10 percent off each day, up to three days.\n"
    "- **MTH 231:** no late homework, but the lowest two are dropped.\n"
    "- **PHY 142:** lab reports lose 15 percent each day.\n"
    "- **WRT 302:** one paper may be two days late at no cost.\n"
    "- **PHL 210:** reading responses are not accepted late."
)


def passage(course_id, name, text):
    return {"content": text, "source_type": "syllabus", "score": 0.9,
            "course_id": course_id, "course_name": name}


ALL_SOURCES = [
    passage(101, CLASSES[101]["name"], PANEL_SOURCE),
    passage(102, CLASSES[102]["name"],
            "Late homework is not accepted for any reason. Your two lowest homework "
            "scores are dropped."),
    passage(104, CLASSES[104]["name"],
            "You may turn in one paper up to two days late without penalty. Tell me "
            "before the deadline."),
]


class SampleServer(BaseHTTPRequestHandler):
    """The SyllabusAI server, saying only what these pictures need."""

    def log_message(self, *args):
        pass

    def _send(self, body, content_type="application/json"):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):  # noqa: N802
        self._send(b"{}")

    def do_GET(self):  # noqa: N802
        summary = self.path.endswith("/summary")
        answer = CLASSES[101]["facts"] if summary else {"status": "healthy"}
        self._send(json.dumps(answer).encode())

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/chat/stream":
            sources, answer = [passage(101, CLASSES[101]["name"], PANEL_SOURCE)], PANEL_ANSWER
        else:
            sources, answer = ALL_SOURCES, ALL_ANSWER
        events = [{"type": "sources", "sources": sources}, {"type": "token", "content": answer}]
        stream = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        self._send(stream.encode(), "text/event-stream")


def records(canvas: str) -> dict:
    """What the browser holds after every class has been read."""
    read = int(NOW.timestamp() * 1000) - 86_400_000
    saved = {
        "course_added.syllabusai_1": {**ETHICS, "readAt": read, "updatedAt": read},
        "addedNextId": 2,
    }
    for course_id, course in CLASSES.items():
        saved[f"course_localhost_{course_id}"] = {
            "courseName": course["name"],
            "origin": canvas,
            "syllabusText": SYLLABUS if course_id == 101 else course["facts"]["late_policy"],
            "assignments": [],
            "summary": course["facts"],
            "extraction": "extracted",
            "version": 2,
            "readAt": read,
            "updatedAt": read,
        }
    return saved


def save(page, name: str) -> None:
    page.bring_to_front()
    # Nothing is left mid fade, and no focus ring or caret is caught.
    page.evaluate("() => document.activeElement && document.activeElement.blur()")
    page.wait_for_timeout(600)
    path = OUT / f"{name}-1280x800.png"
    page.screenshot(path=str(path), animations="disabled", caret="hide")
    header = path.read_bytes()[:26]
    width, height = int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")
    # Color type 2 is RGB: the store refuses an alpha channel.
    harness.check(
        (width, height, header[25]) == (1280, 800, 2), f"{path.name} is 1280x800 without alpha"
    )


def pictures(context, extension_id: str, canvas: str) -> None:
    page = context.new_page()
    harness.watch_console(page)
    page.goto(f"chrome-extension://{extension_id}/dashboard.html")
    page.wait_for_selector("body[data-loaded]")
    expect(page.locator("#week-sum")).to_contain_text("things left")
    expect(page.locator("#problems .notice")).to_have_count(0)
    bottom = page.evaluate("() => document.getElementById('spread').getBoundingClientRect().bottom")
    harness.check(bottom <= 800, f"both weeks fit in the picture (they end at {bottom:.0f})")
    save(page, "week")

    page.fill("#question", ALL_QUESTION)
    page.click("#ask button")
    expect(page.locator("#sources tr")).to_have_count(len(ALL_SOURCES))
    expect(page.locator("#ask-send")).to_be_enabled()
    save(page, "answer")
    page.keyboard.press("Escape")

    page.locator('tr[data-key="course_localhost_101"] [data-action="whatif"]').click()
    expect(page.locator("#whatif-sheet .what-if")).to_contain_text("You need")
    # Opening it scrolled the table into view behind the sheet; the week reads better.
    page.evaluate("() => window.scrollTo(0, 0)")
    save(page, "whatif")
    page.keyboard.press("Escape")

    panel = context.new_page()
    harness.watch_console(panel)
    panel.goto(f"{canvas}/courses/101")
    panel.click("#syllabusai-fab")
    panel.fill("#syllabusai-text", PANEL_QUESTION)
    panel.press("#syllabusai-text", "Enter")
    expect(panel.locator(".syllabusai-sources summary")).to_be_visible()
    panel.click(".syllabusai-sources summary")
    expect(panel.locator("#syllabusai-status")).to_have_text("")
    save(panel, "panel-chat")

    panel.click('[data-tab="facts"]')
    expect(panel.locator("#syllabusai-facts")).to_contain_text("Late work")
    hidden = panel.evaluate(
        "() => { const box = document.getElementById('syllabusai-facts');"
        " return box.scrollHeight - box.clientHeight; }"
    )
    harness.check(hidden <= 0, f"every course fact fits in the panel ({hidden} hidden)")
    save(panel, "panel-facts")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    mock_canvas.Handler = SampleCanvas
    canvas, _, stop_canvas = mock_canvas.start()
    server = harness.QuietServer(("127.0.0.1", 0), SampleServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        with (
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp,
            sync_playwright() as playwright,
        ):
            folder = Path(temp)
            extension = harness.extension_copy(folder, canvas, True)
            context = playwright.chromium.launch_persistent_context(
                str(folder / "profile"),
                channel="chromium",
                headless=True,
                viewport=SIZE,
                device_scale_factor=1,
                color_scheme="light",
                locale="en-US",
                timezone_id="America/Phoenix",
                args=[
                    f"--disable-extensions-except={extension}",
                    f"--load-extension={extension}",
                ],
            )
            try:
                context.set_default_timeout(20000)
                context.clock.set_fixed_time(NOW)
                workers = context.service_workers
                worker = workers[0] if workers else context.wait_for_event("serviceworker")
                extension_id = worker.url.split("/")[2]
                admin = context.new_page()
                admin.goto(f"chrome-extension://{extension_id}/popup.html")
                saved = {
                    "backendUrl": f"http://localhost:{server.server_port}",
                    "canvasOrigins": [canvas],
                    **records(canvas),
                }
                admin.evaluate("(values) => chrome.storage.local.set(values)", saved)
                pictures(context, extension_id, canvas)
            finally:
                for page in context.pages:
                    page.close()
                context.close()
    finally:
        server.shutdown()
        stop_canvas()

    if harness.CONSOLE_ERRORS:
        raise AssertionError(f"console errors: {harness.CONSOLE_ERRORS}")
    print(f"Pictures are in {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
