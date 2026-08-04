"""A fake Canvas server, so the extension can be tested without a Canvas account.

The content script only needs a few things from a Canvas page: a URL of the form
/courses/<id>, a breadcrumb holding the course name, and a syllabus page at
/courses/<id>/assignments/syllabus containing the syllabus in a known element.
This serves exactly that, using the syllabi already in the repository.

    python scripts/mock_canvas.py
    # then open http://localhost:8100/courses/310

Add "http://localhost:8100/*" to the manifest's content_scripts matches while
testing. scripts/package_extension.py refuses to build if that is left in.
"""

import html
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
SYLLABI_DIR = REPO_ROOT / "data" / "eval" / "syllabi"
PORT = 8100

# Course id to the syllabus it serves. Ids are arbitrary, they only have to be
# numeric so the content script's URL pattern matches.
COURSES = {
    "310": ("CSE 310: Data Structures and Algorithms", "cse310_data_structures.txt"),
    "267": ("MAT 267: Calculus for Engineers III", "mat267_calculus.txt"),
    "101": ("ENG 101: First Year Composition", "eng101_composition.txt"),
    "201": ("BIO 201: Human Anatomy and Physiology I", "bio201_anatomy.txt"),
    "360": ("CSE 360: Introduction to Software Engineering", "cse360_software_engineering.txt"),
}

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{title}</title>
<style>
  body {{ font-family: "Lato", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         margin: 0; color: #2d3b45; background: #fff; }}
  .topbar {{ background: #394B58; color: #fff; padding: 10px 20px; font-size: 14px; }}
  .wrap {{ max-width: 1100px; margin: 0 auto; padding: 18px 24px 80px; }}
  #breadcrumbs {{ font-size: 13px; color: #6b7780; margin-bottom: 18px; }}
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
  <div id="breadcrumbs">
    <span class="ellipsible">Courses</span> &gt;
    <span class="ellipsible">{title}</span>
  </div>
  <div class="note">
    Mock Canvas page for local testing. Not real Canvas, but shaped the way the
    extension expects: a numeric course URL, a breadcrumb, and a syllabus page.
  </div>
  <h1>Course Syllabus</h1>
  <div id="course_syllabus" class="syllabus_content"><pre>{body}</pre></div>
</div>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (name fixed by the stdlib)
        path = self.path.rstrip("/")
        parts = [p for p in path.split("/") if p]

        if not parts:
            return self._send(self._index())

        if parts[0] != "courses" or len(parts) < 2 or parts[1] not in COURSES:
            return self._send("<h1>Not found</h1>", status=404)

        title, filename = COURSES[parts[1]]
        text = (SYLLABI_DIR / filename).read_text(encoding="utf-8")

        # Both the course page and the syllabus page serve the same content, which
        # is enough: the content script fetches the syllabus page and reads the
        # syllabus element out of it.
        return self._send(PAGE.format(title=html.escape(title), body=html.escape(text)))

    def _index(self) -> str:
        links = "".join(
            f'<li><a href="/courses/{cid}">{html.escape(title)}</a></li>'
            for cid, (title, _) in sorted(COURSES.items())
        )
        return (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<title>Mock Canvas</title></head><body style='font-family:sans-serif;"
            "max-width:640px;margin:40px auto'>"
            "<h1>Mock Canvas</h1><p>Open a course, then use the SyllabusAI widget.</p>"
            f"<ul>{links}</ul></body></html>"
        )

    def _send(self, body: str, status: int = 200) -> None:
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        sys.stderr.write(f"  mock canvas: {fmt % args}\n")


def main() -> int:
    if not SYLLABI_DIR.exists():
        print(f"No syllabi at {SYLLABI_DIR}")
        return 1

    print(f"Mock Canvas on http://localhost:{PORT}")
    for cid, (title, _) in sorted(COURSES.items()):
        print(f"  http://localhost:{PORT}/courses/{cid}   {title}")
    print("\nAdd http://localhost:8100/* to the manifest matches while testing.")

    try:
        HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
