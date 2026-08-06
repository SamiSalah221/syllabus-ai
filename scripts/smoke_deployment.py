"""Check a running deployment actually works, from the outside.

Run this after shipping. It exercises the things that broke in testing rather
than the things that are easy to check: every demo course answering (one of them
silently returned a 500 for the life of the container once), a student ingesting
their own course, two installs not seeing each other, and a course surviving the
server forgetting it.

    python scripts/smoke_deployment.py
    python scripts/smoke_deployment.py --url http://localhost:8000

Costs a handful of model calls against whatever key the deployment uses.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid

DEFAULT_URL = "https://syllabusai.ashysea-cd07056c.eastus.azurecontainerapps.io"
DEMO_BASE = 800_000

SYLLABUS = (
    "CSE 340 Principles of Programming Languages. "
    "The midterm exam is on March 11, 2026 and is worth 25 percent. "
    "Office hours are Tuesdays at 2pm in BYENG 210."
)

GRADE_Q = "How is the grade calculated?"

OTHER_SYLLABUS = (
    "BIO 201 Human Anatomy. "
    "The midterm exam is on April 2, 2026 and is worth 40 percent."
)


def call(url, path, body=None, headers=None, timeout=180):
    """Return (status, parsed body). Never raises for an HTTP error status."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"{url}{path}",
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST" if data else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode()
            try:
                return response.status, json.loads(raw)
            except json.JSONDecodeError:
                return response.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw
    except Exception as e:
        return 0, str(e)


class Checks:
    def __init__(self):
        self.failures = []

    def check(self, name, ok, detail=""):
        print(f"  {'ok  ' if ok else 'FAIL'}  {name}{'  ' + detail if detail else ''}")
        if not ok:
            self.failures.append(name)
        return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="deployment to check")
    args = parser.parse_args()
    url = args.url.rstrip("/")

    checks = Checks()
    install_a = str(uuid.uuid4())
    install_b = str(uuid.uuid4())
    headers_a = {"X-Install-Id": install_a, "X-Canvas-Host": "canvas.asu.edu"}
    headers_b = {"X-Install-Id": install_b, "X-Canvas-Host": "other.instructure.com"}
    course = 771_003

    print(f"Checking {url}\n")

    print("Reachable")
    status, _ = call(url, "/health", timeout=180)
    if not checks.check("health", status == 200, f"http {status}"):
        print("\nNothing else can pass if it is not up. Stopping.")
        return 1

    print("\nThe demo a visitor sees")
    status, _ = call(url, "/")
    checks.check("demo page", status == 200, f"http {status}")

    status, courses = call(url, "/courses")
    found = len(courses) if isinstance(courses, list) else 0
    checks.check("course list", status == 200 and found == 5, f"{found} courses")

    # Every one of them, because the failure mode was a single dead course.
    for index in range(5):
        status, body = call(
            url, "/chat", {"question": GRADE_Q, "course_id": DEMO_BASE + index}
        )
        checks.check(f"demo course {DEMO_BASE + index}", status == 200, f"http {status}")

    print("\nA student using their own course")
    status, body = call(
        url,
        "/ingest/text",
        {"course_id": course, "course_name": "CSE 340", "syllabus_text": SYLLABUS},
        headers_a,
    )
    checks.check("ingest", status == 200, f"http {status}")

    status, body = call(
        url, "/chat", {"question": "When is the midterm?", "course_id": course}, headers_a
    )
    answer = body.get("answer", "") if isinstance(body, dict) else ""
    checks.check("answer cites the right date", "March 11" in answer, answer[:70])

    print("\nOne student cannot see another's course")
    call(
        url,
        "/ingest/text",
        {"course_id": course, "course_name": "BIO 201", "syllabus_text": OTHER_SYLLABUS},
        headers_b,
    )
    status, body = call(
        url, "/chat", {"question": "When is the midterm?", "course_id": course}, headers_b
    )
    answer_b = body.get("answer", "") if isinstance(body, dict) else ""
    checks.check(
        "same course id, different syllabus",
        "April 2" in answer_b and "March 11" not in answer_b,
        answer_b[:70],
    )

    print("\nGuards")
    # Writing to a demo id is allowed, because a real course can share one. What
    # has to hold is that it lands in the caller's namespace and a visitor with
    # no install id still sees the bundled syllabus.
    call(
        url,
        "/ingest/text",
        {
            "course_id": DEMO_BASE,
            "course_name": "Not the sample",
            "syllabus_text": "This course is graded entirely on interpretive dance.",
        },
        headers_a,
    )
    _, after = call(url, "/chat", {"question": GRADE_Q, "course_id": DEMO_BASE})
    answer = after.get("answer", "") if isinstance(after, dict) else ""
    checks.check(
        "a visitor still sees the real sample",
        "dance" not in answer.lower(),
        answer[:70],
    )

    status, _ = call(
        url,
        "/ingest/text",
        {"course_id": DEMO_BASE, "course_name": "x", "syllabus_text": "x"},
    )
    checks.check("anonymous ingestion is refused", status == 403, f"http {status}")

    status, body = call(
        url, "/chat", {"question": "hi", "course_id": 779_999}, headers_a
    )
    code = body.get("detail", {}).get("code") if isinstance(body, dict) else None
    checks.check(
        "unknown course is recoverable",
        status == 404 and code == "no_course_data",
        str(code),
    )

    print("\nBudget")
    status, metrics = call(url, "/metrics")
    budget = metrics.get("budget") if isinstance(metrics, dict) else None
    checks.check("hosted mode is on", bool(budget), "no budget block" if not budget else "")
    if budget:
        print(
            f"        {budget['tokens_today']} of {budget['global_budget']} tokens used, "
            f"{budget['chats_today']} chats, {budget['active_installs']} installs, "
            f"resets {budget['resets_at'][:19]}"
        )

    print()
    if checks.failures:
        print(f"{len(checks.failures)} check(s) failed: {', '.join(checks.failures)}")
        return 1

    print("Everything passed. The deployment is serving both the demo and real students.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
