"""Load the extension in a real Chromium and prove the things unit tests cannot.

    python scripts/check_extension.py [--shots some/folder] [--only panel page states]

Three parts, each in its own browser, so one can be run again by itself. All of
them run unless --only says otherwise.

Needs Playwright for Python and its Chromium. Canvas is scripts/mock_canvas.py
and the SyllabusAI server is a stub in this file, so nothing leaves the machine
and no daily allowance is spent.

The extension is copied to a temporary folder and only the copy's manifest is
changed, to add the mock's addresses. The first part runs without permission
for the host course files redirect to, the second with it, because a permission prompt
cannot be clicked in a headless browser.
"""

import argparse
import json
import re
import shutil
import sys
import tempfile
import threading
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import mock_canvas  # noqa: E402
from playwright.sync_api import expect, sync_playwright  # noqa: E402

EXTENSION_DIR = Path(__file__).parent.parent / "extension"
QUIZ = "The midterm is worth 25 percent."
MARKDOWN = (
    "**Calculator policy**\n\n- **Chapter exams:** no calculator\n  - except `TI 30`\n\n"
    "| Item | Weight |\n|---|---|\n| Final | 30 |\n\n"
    "<img src=x onerror=alert(1)> [here](javascript:alert(1))"
)
CLASSES = 7  # current classes; the mock has one more from two years ago
STARTED = time.monotonic()
WIDTHS = (400, 1024, 1440, 1920)
LONG_TITLE = "Reflection on the interdisciplinary" + "antidisestablishmentarianism" * 3
CONSOLE_ERRORS: list[str] = []
# The browser is slow when the machine is short of memory, not wrong.
expect.set_options(timeout=15000)


class Stub:
    """What the fake SyllabusAI server has been sent."""

    def __init__(self):
        self.known = set()
        self.requests = []
        self.files = []
        self.chat_busy = 0  # how many questions to refuse as busy
        self.facts_busy = False  # index classes, but do not read their facts
        self.chat_quota = False  # refuse questions, the allowance is used up
        self.ingest_quota = False  # refuse to read, the allowance is used up
        self.ingest_delay = 0.5  # long enough to ask a question while it reads
        self.answer = QUIZ

    def paths(self, path):
        return [body for p, _, body in self.requests if p == path]


class QuietServer(ThreadingHTTPServer):
    """A closing browser drops connections, which is not worth a traceback."""

    def handle_error(self, request, client_address):
        pass


def stub_server(stub: Stub):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, body, content_type="application/json"):
            payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_OPTIONS(self):  # noqa: N802
            self._send(200, {})

        def do_GET(self):  # noqa: N802
            self._send(200, {"status": "healthy"})

        def do_POST(self):  # noqa: N802
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            headers = {k.lower(): v for k, v in self.headers.items()}
            busy_facts = {"extraction": "deferred_busy", "retry_after": 2, "summary": None}
            tomorrow = (date.today() + timedelta(days=1)).isoformat()
            summary = {
                "key_dates": [
                    {"title": "Spring break", "date": "2031-03-09"},
                ],
                "grading": [{"name": "Midterm", "weight_percent": 25}],
            }

            if self.path in ("/ingest/files", "/ingest/pdf"):
                form = raw.decode("latin-1")
                field = re.search(r'name="course_id"\r\n\r\n(\d+)', form).group(1)
                stub.requests.append(("/ingest/files", headers, form))
                stub.files.append((int(field), form.count("\r\n\r\n%PDF-")))
                stub.known.add((int(field), headers.get("x-canvas-host")))
                return self._send(
                    200,
                    {"extraction": "extracted", "summary": summary, "text": "Text from the file."},
                )

            body = json.loads(raw)
            stub.requests.append((self.path, headers, body))

            # One title nobody could wrap politely, in one class only.
            if body.get("course_id") == 310:
                summary["key_dates"].append({"title": LONG_TITLE, "date": tomorrow})

            if self.path == "/ingest/text":
                stub.known.add((body["course_id"], headers.get("x-canvas-host")))
                if body.get("summary"):
                    return self._send(200, {"extraction": "reused", "summary": body["summary"]})
                time.sleep(stub.ingest_delay)
                if stub.ingest_quota:
                    detail = {"code": "install_quota", "detail": "No more reading today."}
                    return self._send(429, {"detail": detail})
                if stub.facts_busy:
                    return self._send(200, busy_facts)
                return self._send(200, {"extraction": "extracted", "summary": summary})

            if self.path.startswith("/chat") and stub.chat_busy > 0:
                stub.chat_busy -= 1
                return self._send(503, {"code": "busy", "detail": "Busy.", "retry_after": 1})

            if self.path == "/chat/stream":
                token = {"type": "token", "content": MARKDOWN}
                events = [{"type": "sources", "sources": []}, token]
                stream = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
                return self._send(200, stream.encode(), "text/event-stream")

            if self.path == "/chat/courses/stream":
                if stub.chat_quota:
                    detail = {"code": "install_quota", "detail": "That is all for today."}
                    return self._send(429, {"detail": detail})
                missing = [
                    {"course_id": c["course_id"], "canvas_host": c["canvas_host"]}
                    for c in body["courses"]
                    if (c["course_id"], c["canvas_host"]) not in stub.known
                ]
                if missing:
                    detail = {"code": "no_course_data", "detail": "Read these.", "missing": missing}
                    return self._send(404, {"detail": detail})
                first = body["courses"][0]
                events = [
                    {
                        "type": "sources",
                        "sources": [
                            {
                                "content": QUIZ,
                                "source_type": "syllabus",
                                "score": 0.9,
                                "course_id": first["course_id"],
                                "course_name": first["course_name"],
                            }
                        ],
                    },
                    {"type": "token", "content": stub.answer},
                ]
                stream = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
                return self._send(200, stream.encode(), "text/event-stream")

            return self._send(404, {"detail": "Not Found"})

    server = QuietServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def extension_copy(folder: Path, canvas: str, file_host_allowed: bool) -> Path:
    target = folder / ("granted" if file_host_allowed else "ungranted")
    shutil.copytree(EXTENSION_DIR, target, ignore=shutil.ignore_patterns("tests"))
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    hosts = ["http://localhost/*"]
    if file_host_allowed:
        hosts.append("http://127.0.0.1/*")
    manifest["host_permissions"] = hosts
    manifest["optional_host_permissions"] = ["https://*/*", "http://127.0.0.1/*"]
    manifest["content_scripts"][0]["matches"] = [f"{canvas}/courses/*"]
    (target / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return target


def check(condition, what: str) -> None:
    if not condition:
        raise AssertionError(what)
    print(f"  ok  {time.monotonic() - STARTED:4.0f}s  {what}")


def launch(playwright, extension: Path, profile: Path, backend: str, canvas: str):
    context = playwright.chromium.launch_persistent_context(
        str(profile),
        channel="chromium",
        headless=True,
        args=[f"--disable-extensions-except={extension}", f"--load-extension={extension}"],
    )
    context.set_default_timeout(15000)
    workers = context.service_workers
    worker = workers[0] if workers else context.wait_for_event("serviceworker")
    extension_id = worker.url.split("/")[2]
    # Storage is reached from an extension page, not the worker: Chrome stops an
    # idle worker, and Playwright can then wait on it for ever.
    admin = context.new_page()
    admin.goto(f"chrome-extension://{extension_id}/popup.html")
    admin.evaluate(
        "([backendUrl, origin]) =>"
        " chrome.storage.local.set({ backendUrl, canvasOrigins: [origin] })",
        [backend, canvas],
    )
    return context, admin, extension_id


def watch_console(page) -> None:
    """Errors the page itself raises. A refused request is logged by Chrome as
    well, and several here are meant to be refused."""

    def heard(message):
        refused = ("Failed to load resource", "/sso' (redirected from")
        if message.type == "error" and not any(text in message.text for text in refused):
            CONSOLE_ERRORS.append(message.text)

    page.on("console", heard)
    page.on("pageerror", lambda error: CONSOLE_ERRORS.append(str(error)))


def open_dashboard(context, extension_id: str):
    page = context.new_page()
    page.set_viewport_size({"width": 1440, "height": 900})
    watch_console(page)
    page.goto(f"chrome-extension://{extension_id}/dashboard.html")
    page.wait_for_selector("body[data-loaded]")
    return page


def open_panel(context, canvas: str, course: str):
    # Interactions bring their tab to the front first: a tab in the background is
    # not painted, so Playwright never sees it settle.
    page = context.new_page()
    page.goto(f"{canvas}/courses/{course}")
    page.click("#syllabusai-fab")
    return page


def shot(page, shots, name: str) -> None:
    if shots:
        page.bring_to_front()
        page.screenshot(path=str(shots / f"{name}.png"), full_page=True)


def view(page, shots, name: str) -> None:
    """Only what is in the window, for a sheet that is open over the page."""
    if shots:
        page.bring_to_front()
        page.screenshot(path=str(shots / f"{name}.png"))


def overflow(page) -> list[int]:
    """The widths at which the page, or an open sheet, scrolls sideways."""
    wide = []
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        extra = page.evaluate(
            """() => [document.documentElement, ...document.querySelectorAll("dialog[open]")]
                 .some((box) => box.scrollWidth > box.clientWidth + 1)"""
        )
        if extra:
            wide.append(width)
    page.set_viewport_size({"width": 1440, "height": 900})
    return wide


def focus_stays_in(page, dialog: str) -> bool:
    for key in ["Tab"] * 14 + ["Shift+Tab"] * 14:
        page.keyboard.press(key)
        if not page.evaluate("(id) => !!document.activeElement.closest(id)", dialog):
            return False
    return True


def without_permission(context, admin, extension_id, stub, canvas, shots) -> None:
    dashboard = open_dashboard(context, extension_id)
    expect(dashboard.locator('#problems [data-code="signed_out"]')).to_be_visible()
    check(True, "signed out is reported by the all classes page")
    signed_out = dashboard.evaluate(
        """async (origin) => {
             const client = SyllabusAI.canvas.createClient({
               origin, credentials: "include",
               fetch: (u, o) => fetch(u, o), parseHtml: () => null });
             try { await client.syllabus(310); return "read"; } catch (err) { return err.code; }
           }""",
        canvas,
    )
    check(signed_out == "signed_out", "a redirect to a sign in page on another host is signed_out")

    context.new_page().goto(f"{canvas}/login")
    cookie = next(c for c in context.cookies() if c["name"] == "mock_canvas_session")
    check(cookie["sameSite"] == "Lax", "the mock session cookie is SameSite=Lax")
    dashboard.bring_to_front()
    dashboard.reload()
    dashboard.wait_for_selector("body[data-loaded]")
    expect(dashboard.locator("#classes tr[data-key]")).to_have_count(CLASSES)
    check(True, f"the extension page sends that cookie and lists all {CLASSES} classes (paged)")

    panel = open_panel(context, canvas, "310")
    panel.fill("#syllabusai-text", "What is the calculator policy?")
    panel.press("#syllabusai-text", "Enter")
    expect(panel.locator("#syllabusai-messages")).to_contain_text("I will answer as soon as")
    expect(panel.locator(".syllabusai-msg-content strong").first).to_have_text("Calculator policy")
    check(True, "a question asked while reading is kept and answered")
    expect(panel.locator("#syllabusai-status")).to_contain_text(re.compile("Ready|^$"))
    sent = stub.paths("/ingest/text")
    check(len(sent) == 1, "the panel reads a course")
    check(
        sent[0]["course_name"] == "CSE 310: Data Structures and Algorithms"
        and panel.locator(".syllabusai-course").inner_text() == sent[0]["course_name"],
        "the course name comes from the API, not the dashboard breadcrumb",
    )
    rows = [r for r in sent[0]["assignments"] if r["due_at"]]
    local = all(r.get("due_on") and r.get("due_time") for r in rows)
    check(local, "due days are sent in local time")
    answer = panel.locator(".syllabusai-msg-assistant .syllabusai-msg-content").last
    check(
        answer.locator("li li code").count() == 1
        and answer.locator("th").count() == 2
        and answer.locator("img, a").count() == 0
        and "**" not in answer.inner_text(),
        "the answer renders as markdown and hostile markup stays text",
    )
    check(
        panel.evaluate(
            """() => { const box = document.getElementById("syllabusai-messages");
                 return box.firstElementChild.getBoundingClientRect().top
                   >= box.getBoundingClientRect().top; }"""
        ),
        "no status strip cuts off the top of the conversation",
    )
    shot(panel, shots, "panel-answer")

    stub.chat_busy = 1
    panel.fill("#syllabusai-text", "And again?")
    panel.press("#syllabusai-text", "Enter")
    expect(panel.locator(".syllabusai-typing")).to_contain_text("busy right now")
    expect(panel.locator(".syllabusai-typing")).to_have_count(0)
    check(stub.chat_busy == 0, "a busy question is retried by itself")
    stub.chat_busy = 3
    panel.fill("#syllabusai-text", "One more?")
    panel.press("#syllabusai-text", "Enter")
    expect(panel.locator("#syllabusai-messages")).to_contain_text("still busy")
    expect(panel.locator("#syllabusai-text")).to_have_value("One more?")
    check(True, "after two retries the question goes back in the box")
    shot(panel, shots, "panel-busy")
    panel.bring_to_front()
    panel.click('[data-tab="grades"]')
    expect(panel.locator("#syllabusai-grades")).to_contain_text("85.5 percent (B)")
    inputs = panel.locator(".syllabusai-grade-row input").count()
    check(inputs == 6, "the panel grade tab still works")
    shot(panel, shots, "panel-grades")
    with context.expect_page() as opened:
        panel.click(".syllabusai-all")
    check(opened.value.url.endswith("/dashboard.html"), "the panel opens the all classes page")
    opened.value.close()

    blocked = open_panel(context, canvas, "999")
    expect(blocked.locator(".syllabusai-grant")).to_have_text("Allow files from 127.0.0.1")
    check(True, "a file behind an unallowed host offers to allow that host")
    shot(blocked, shots, "panel-allow")

    dashboard.bring_to_front()
    dashboard.click("#read-all")
    dashboard.wait_for_selector("#progress[data-finished]", timeout=30000)
    outcomes = dashboard.locator("#progress [data-outcome]")
    check(outcomes.count() == CLASSES - 1, "read every class reads each unread class once")
    check(
        dashboard.locator('#progress [data-outcome="needs_permission"]').count() == 1
        and dashboard.locator('#progress [data-outcome="read"]').count() == CLASSES - 2,
        "it reports an outcome per class, one needing permission",
    )
    expect(
        dashboard.locator('tr[data-key="course_localhost_999"] button', has_text="Allow files")
    ).to_be_visible()
    shot(dashboard, shots, "page-needs-permission")

    popup = context.new_page()
    popup.goto(f"chrome-extension://{extension_id}/popup.html")
    with context.expect_page() as opened:
        popup.click("#all-classes")
    check(opened.value.url.endswith("/dashboard.html"), "the popup opens the all classes page")


def with_permission(context, admin, extension_id, stub, canvas, shots) -> None:
    context.new_page().goto(f"{canvas}/login")

    # A record as version 2.0 saved it.
    admin.evaluate(
        """(origin) => chrome.storage.local.set({ course_localhost_101: {
             courseName: "My Dashboard", origin, syllabusText: "Saved text.", assignments: [],
             summary: { key_dates: [], grading: [] }, updatedAt: 1 } })""",
        canvas,
    )
    upgraded = open_dashboard(context, extension_id)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        record = admin.evaluate(
            "async () => (await chrome.storage.local.get(null)).course_localhost_101"
        )
        if record.get("version") == 2:
            break
        upgraded.wait_for_timeout(200)
    resent = stub.paths("/ingest/text")
    check(
        record.get("version") == 2
        and record["courseName"] == "ENG 101: First Year Composition"
        and len(resent) == 1
        and resent[0]["summary"]
        and resent[0]["assignments"][0]["due_on"],
        "an old record is sent again once, with its summary, due days and right name",
    )
    upgraded.close()

    panel = open_panel(context, canvas, "999")
    expect(panel.locator("#syllabusai-status")).to_contain_text("Ready")
    check((999, 1) in stub.files, "the panel reads a file behind the cross origin redirect")

    stub.facts_busy = True
    dashboard = open_dashboard(context, extension_id)
    expect(dashboard.locator("#classes tr[data-key]")).to_have_count(CLASSES)
    dashboard.bring_to_front()
    dashboard.check("#older")
    expect(dashboard.locator("#classes tr[data-key]")).to_have_count(CLASSES + 1)
    dashboard.uncheck("#older")
    expect(dashboard.locator("#classes tr[data-key]")).to_have_count(CLASSES)
    check(True, "a class from an older term is left out until asked for")
    dashboard.click("#read-all")
    expect(dashboard.locator('#progress [data-outcome="read_facts_pending"]')).to_have_count(
        CLASSES - 2, timeout=20000
    )
    check(True, "read every class indexes each class while the model is busy")
    pending = """async () => Object.values(await chrome.storage.local.get(null))
                   .filter((c) => c.extraction === "deferred_busy").length"""
    check(admin.evaluate(pending) == CLASSES - 2, "which classes still need facts is saved")
    expect(dashboard.locator("#classes")).to_contain_text("Dates and grading are on their way")
    shot(dashboard, shots, "page-facts-pending")
    dashboard.close()

    stub.facts_busy = False
    dashboard = open_dashboard(context, extension_id)
    deadline = time.monotonic() + 20
    while admin.evaluate(pending) and time.monotonic() < deadline:
        dashboard.wait_for_timeout(300)
    check(admin.evaluate(pending) == 0, "reopening the page collects the facts that were left")
    expect(dashboard.locator("#facts-status")).to_have_text("")
    dashboard.wait_for_timeout(500)

    for group in ("overdue", "thisWeek", "nextWeek", "later"):
        check(
            dashboard.locator(f'#timeline [data-group="{group}"] li').count() > 0,
            f"the merged timeline has entries under {group}",
        )
    timeline = dashboard.locator("#timeline").inner_text()
    check(
        all(word in timeline for word in ("Missing", "Canvas", "Syllabus")),
        "the timeline mixes Canvas and syllabus dates",
    )
    check(
        dashboard.locator(".official").count() == CLASSES
        and "79.6%" in dashboard.locator("#classes").inner_text(),
        "every class shows its Canvas grade",
    )
    what_if(dashboard, shots)
    weeks(dashboard)
    by_hand(dashboard, stub, shots)

    # The server forgets everything, as it does when it scales to zero.
    stub.known.clear()
    stub.chat_busy = 0
    before = len(stub.requests)
    dashboard.fill("#question", "What is the midterm worth?")
    dashboard.click("#ask button")
    expect(dashboard.locator("#answer")).to_have_text(QUIZ)
    expect(dashboard.locator("#sources tr")).to_have_count(1)
    sent = stub.requests[before:]
    asks = [(h, b) for p, h, b in sent if p == "/chat/courses/stream"]
    rebuilt = [b for p, _, b in sent if p == "/ingest/text"]
    once = len(asks) == 2 and len(rebuilt) == CLASSES + 1
    check(once, "missing classes are sent again, then asked once")
    check(focus_stays_in(dashboard, "#answer-sheet"), "focus stays inside the answer sheet")
    dashboard.keyboard.press("Escape")
    expect(dashboard.locator("#answer-sheet")).to_be_hidden()
    expect(dashboard.locator("#question")).to_be_focused()
    check(True, "Escape closes the answer and returns to the question box")

    stub.chat_busy = 3
    dashboard.fill("#question", "Still busy?")
    dashboard.click("#ask button")
    expect(dashboard.locator("#ask-status")).to_contain_text("back in the box", timeout=10000)
    expect(dashboard.locator("#question")).to_have_value("Still busy?")
    check(True, "a busy question on the page is retried, then kept")
    expect(dashboard.locator("#answer-state")).to_contain_text("still busy")
    view(dashboard, shots, "page-answer-busy")
    dashboard.keyboard.press("Escape")

    stub.chat_quota = True
    dashboard.fill("#question", "One more?")
    dashboard.click("#ask button")
    expect(dashboard.locator("#answer-state")).to_contain_text("used your questions")
    expect(dashboard.locator("#question")).to_have_value("One more?")
    check(True, "a used up allowance is explained and the question kept")
    view(dashboard, shots, "page-answer-quota")
    dashboard.keyboard.press("Escape")
    stub.chat_quota = False

    stub.answer = MARKDOWN
    dashboard.fill("#question", "Which classes allow a calculator on exams?")
    dashboard.click("#ask button")
    expect(dashboard.locator("#answer strong").first).to_have_text("Calculator policy")
    expect(dashboard.locator("#ask-send")).to_be_enabled()
    check(
        dashboard.locator("#answer img, #answer a").count() == 0,
        "hostile markup in an answer stays text on the page",
    )
    view(dashboard, shots, "page-answer")
    check(not overflow(dashboard), "the open answer does not scroll sideways at any width")
    dashboard.keyboard.press("Escape")
    check(all(b["summary"] for b in rebuilt), "rebuilding hands back the saved summary")
    check(
        asks[0][0].get("x-install-id") and "added.syllabusai" in json.dumps(asks[0][1]),
        "the question carries the install id and the hand added class",
    )
    wide = overflow(dashboard)
    check(not wide, f"no sideways scrolling at 400, 1024, 1440 or 1920 {wide or ''}")
    pictures(dashboard, shots)

    stored = json.dumps(admin.evaluate("() => chrome.storage.local.get(null)"))
    server = json.dumps([body for _, _, body in stub.requests])
    # Keys and scores, not words: a syllabus is free to talk about submissions.
    leaked = [
        word
        for word in (
            '"submission', "computed_current", "current_score", '"official"', "85.5", "79.6"
        )
        if word in stored or word in server
    ]
    check(not leaked, f"no grade data is stored or sent {leaked or ''}")


def what_if(dashboard, shots) -> None:
    opener = dashboard.locator('tr[data-key="course_localhost_310"] [data-action="whatif"]')
    opener.click()
    sheet = dashboard.locator("#whatif-sheet")
    expect(sheet.locator(".what-if")).to_contain_text("Where you stand: 85.5%")
    view(dashboard, shots, "page-whatif")
    box = sheet.get_by_label(re.compile("^Final Exam"))
    box.fill("10")
    text = sheet.locator(".what-if").inner_text()
    check("85.5" not in text and "Where you stand" in text, "the what if calculator recomputes")
    check(focus_stays_in(dashboard, "#whatif-sheet"), "focus stays inside the what if sheet")
    check(not overflow(dashboard), "the open calculator does not scroll sideways at any width")
    dashboard.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    expect(opener).to_be_focused()
    check(True, "Escape closes the calculator and returns focus to its button")
    dashboard.check("#older")
    expect(dashboard.locator("#classes tr[data-key]")).to_have_count(CLASSES + 1)
    dashboard.uncheck("#older")
    expect(dashboard.locator("#classes tr[data-key]")).to_have_count(CLASSES)
    opener.click()
    expect(box).to_have_value("10")
    check(True, "a typed score survives the page being drawn again")
    sheet.locator("#whatif-reset").click()
    expect(box).to_have_value("")
    expect(sheet.locator(".what-if")).to_contain_text("85.5%")
    check(True, "reset brings the Canvas scores back")
    dashboard.keyboard.press("Escape")


def weeks(dashboard) -> None:
    title = dashboard.locator("#week-title")
    now = title.inner_text()
    spread = dashboard.locator("#spread")
    handed_in = spread.inner_text()
    dashboard.click("#week-next")
    expect(title).not_to_have_text(now)
    dashboard.click("#week-prev")
    expect(title).to_have_text(now)
    dashboard.click("#week-prev")
    handed_in += spread.inner_text()
    check("Turned in late" in handed_in, "what was handed in is reachable a week back")
    expect(dashboard.locator("#late")).to_be_hidden()
    dashboard.click("#week-now")
    expect(title).to_have_text(now)
    expect(dashboard.locator("#late")).to_be_visible()
    check(True, "previous, this week and next move the spread")


def by_hand(dashboard, stub, shots) -> None:
    dashboard.click("#add-open")
    view(dashboard, shots, "page-add")
    check(focus_stays_in(dashboard, "#add-sheet"), "focus stays inside the add a class dialog")
    dashboard.fill("#add-name", "Night class")
    dashboard.locator(".manual-file").set_input_files(
        files=[
            {
                "name": "night.pdf",
                "mimeType": "application/pdf",
                "buffer": mock_canvas.build_pdf("Night class syllabus"),
            }
        ]
    )
    dashboard.click("#add-save")
    manual = dashboard.locator('tr[data-key="course_added.syllabusai_1"]')
    expect(manual).to_contain_text("Read today")
    expect(dashboard.locator("#add-sheet")).to_be_hidden()
    check((1, 1) in stub.files, "a PDF added for a hand added class is read")

    manual.locator('[data-action="replace"]').click()
    dashboard.fill(".manual-text", "The final exam is on 2031-05-05.")
    dashboard.click("#add-save")
    expect(dashboard.locator("#add-sheet")).to_be_hidden()
    check(
        stub.paths("/ingest/text")[-1]["syllabus_text"].startswith("The final exam"),
        "pasted text replaces the file",
    )

    manual.locator('[data-action="whatif"]').click()
    verdict = dashboard.locator("#whatif-sheet .what-if")
    expect(verdict).to_contain_text("lists 25 percent of the grade")
    check(
        "Not reachable" not in verdict.inner_text(),
        "a syllabus listing part of the grade does not call a target unreachable",
    )
    view(dashboard, shots, "page-whatif-partial")
    dashboard.keyboard.press("Escape")

    name = "A very long class name for a studio " + "x" * 60
    dashboard.click("#add-open")
    dashboard.fill("#add-name", name)
    dashboard.click("#add-save")
    extra = dashboard.locator('tr[data-key="course_added.syllabusai_2"]')
    expect(extra).to_contain_text("No syllabus added yet")
    check(not overflow(dashboard), "a very long class name wraps at every width")
    extra.locator('[data-action="remove"]').click()
    expect(dashboard.locator("#confirm")).to_be_visible()
    view(dashboard, shots, "page-remove-confirm")
    dashboard.click("#remove-yes")
    expect(extra).to_have_count(0)
    check(True, "a hand added class is removed after a confirmation in the page")


def pictures(dashboard, shots) -> None:
    if not shots:
        return
    for scheme in ("light", "dark"):
        dashboard.emulate_media(color_scheme=scheme)
        for width in (1440, 1024, 400):
            dashboard.set_viewport_size({"width": width, "height": 900})
            shot(dashboard, shots, f"page-full-{width}-{scheme}")
    dashboard.set_viewport_size({"width": 1440, "height": 900})
    dashboard.locator('tr[data-key="course_localhost_310"] [data-action="whatif"]').click()
    view(dashboard, shots, "page-whatif-dark")
    dashboard.keyboard.press("Escape")
    dashboard.emulate_media(color_scheme="light")


def states(context, admin, extension_id, stub, canvas, shots) -> None:
    """The states a student meets before and around the good one."""
    admin.evaluate("() => chrome.storage.local.remove('canvasOrigins')")
    first = open_dashboard(context, extension_id)
    expect(first.locator(".welcome")).to_contain_text("Fill in your week")
    check(not overflow(first), "first run fits every width")
    shot(first, shots, "page-first-run")
    first.close()

    admin.evaluate("(o) => chrome.storage.local.set({ canvasOrigins: [o] })", canvas)
    out = open_dashboard(context, extension_id)
    expect(out.locator('#problems [data-code="signed_out"] a')).to_have_text("Open Canvas")
    check(True, "signed out offers to open Canvas")
    shot(out, shots, "page-signed-out")
    out.close()

    context.new_page().goto(f"{canvas}/login")
    # One class with nothing posted.
    context.route(
        f"{canvas}/courses/101/assignments/syllabus",
        lambda route: route.fulfill(
            status=200,
            content_type="text/html",
            body='<div id="course_syllabus" class="syllabus_content"></div>',
        ),
    )
    stub.ingest_delay = 1.5
    page = open_dashboard(context, extension_id)
    page.click("#read-all")
    expect(page.locator("#readbar-text")).to_contain_text("Reading", timeout=20000)
    expect(page.locator('#progress [data-outcome="read"]').first).to_be_visible(timeout=20000)
    shot(page, shots, "page-reading")
    page.click("#cancel")
    page.wait_for_selector("#progress[data-finished]", timeout=30000)
    expect(page.locator("#run-end")).to_contain_text("Cancelled")
    check(True, "reading every class names its progress and can be cancelled")

    stub.ingest_delay = 0
    stub.ingest_quota = True
    page.click("#read-all")
    expect(page.locator("#run-end")).to_contain_text("used up", timeout=30000)
    check(True, "a used up allowance stops the run and says when it resets")
    shot(page, shots, "page-quota")
    stub.ingest_quota = False

    nothing = page.locator('tr[data-key="course_localhost_101"]')
    nothing.locator('[data-action="read"]').click()
    expect(nothing).to_contain_text("no syllabus posted", timeout=20000)
    check(True, "a class with no syllabus says so")

    for _ in range(12):
        page.click("#week-prev")
    expect(page.locator("#week-sum")).to_contain_text("Nothing left to do this week.")
    expect(page.locator("#spread .week.this .nothing")).to_have_count(7)
    check(True, "an empty week says nothing is due")
    shot(page, shots, "page-empty-week")
    page.click("#week-now")

    # The panel on a class where Canvas has no grade groups.
    context.route(
        f"{canvas}/api/v1/courses/310/assignment_groups*",
        lambda route: route.fulfill(status=200, content_type="application/json", body="[]"),
    )
    panel = open_panel(context, canvas, "310")
    expect(panel.locator("#syllabusai-status")).to_contain_text(re.compile("Ready|^$"))
    expect(panel.locator(".syllabusai-course")).to_be_visible()
    panel.click('[data-tab="grades"]')
    grades = panel.locator("#syllabusai-grades")
    expect(grades).to_contain_text("lists 25 percent of the grade")
    text = grades.inner_text()
    check(
        "Not reachable" not in text and "Still to play for" not in text,
        "the panel says the same about a partial grading table",
    )
    if shots:
        grades.evaluate("(box) => box.scrollTo(0, box.scrollHeight)")
        panel.locator("#syllabusai-panel").screenshot(path=str(shots / "panel-grades-partial.png"))
    panel.close()

    context.set_offline(True)
    page.evaluate("() => window.dispatchEvent(new Event('offline'))")
    expect(page.locator('#problems [data-code="offline"]')).to_be_visible()
    check(True, "going offline is said on the page")
    shot(page, shots, "page-offline")
    context.set_offline(False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shots", type=Path, help="folder for screenshots")
    parser.add_argument("--only", nargs="+", choices=("panel", "page", "states"))
    args = parser.parse_args()
    shots = args.shots
    if shots:
        shots.mkdir(parents=True, exist_ok=True)

    canvas, _, stop_canvas = mock_canvas.start(require_login=True)
    mock_canvas.Handler.log_message = lambda *args: None
    ThreadingHTTPServer.handle_error = QuietServer.handle_error

    try:
        with (
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp,
            sync_playwright() as playwright,
        ):
            folder = Path(temp)
            parts = (
                ("panel", False, without_permission),
                ("page", True, with_permission),
                ("states", True, states),
            )
            for part, allowed, run in parts:
                if args.only and part not in args.only:
                    continue
                stub = Stub()
                server = stub_server(stub)
                extension = folder / ("granted" if allowed else "ungranted")
                if not extension.exists():
                    extension = extension_copy(folder, canvas, allowed)
                context, admin, extension_id = launch(
                    playwright,
                    extension,
                    folder / f"profile-{part}",
                    f"http://localhost:{server.server_port}",
                    canvas,
                )
                print(f"{part}: file host {'allowed' if allowed else 'not allowed'}")
                try:
                    run(context, admin, extension_id, stub, canvas, shots)
                finally:
                    # Tabs first: closing the whole browser with extension tabs
                    # still open can hang.
                    for page in context.pages:
                        page.close()
                    context.close()
                    server.shutdown()
    finally:
        stop_canvas()

    if CONSOLE_ERRORS:
        raise AssertionError(f"console errors on the page: {CONSOLE_ERRORS}")
    print("  ok  no console errors on the all classes page")
    print(f"All checks passed in {time.monotonic() - STARTED:.0f} seconds.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
