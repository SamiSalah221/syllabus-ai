"""The zip must carry every file the extension names, or it breaks once shipped."""

import json

from scripts.package_extension import (
    EXTENSION_DIR,
    INCLUDE,
    file_references,
    missing_from_include,
)


def _manifest() -> dict:
    return json.loads((EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8"))


def test_the_extension_as_it_is_has_nothing_missing():
    assert missing_from_include(_manifest(), INCLUDE, EXTENSION_DIR) == []


def test_a_file_named_only_by_the_manifest_is_noticed():
    include = [name for name in INCLUDE if name != "lib/markdown.js"]
    problems = missing_from_include(_manifest(), include, EXTENSION_DIR)
    assert any("manifest names lib/markdown.js" in problem for problem in problems)


def test_a_file_named_only_by_a_page_or_an_import_is_noticed():
    include = [name for name in INCLUDE if name not in ("lib/timeline.js", "lib/chatall.js")]
    problems = missing_from_include(_manifest(), include, EXTENSION_DIR)
    assert "dashboard.html names lib/timeline.js, which is not in INCLUDE" in problems
    assert "background.js names lib/chatall.js, which is not in INCLUDE" in problems


def test_references_are_read_from_scripts_and_pages():
    source = 'importScripts("a.js", "lib/b.js"); chrome.runtime.getURL("c.html")'
    assert file_references("background.js", source) == {"a.js", "lib/b.js", "c.html"}
    page = '<link rel="stylesheet" href="p.css" /><script src="s.js"></script>'
    page += '<a href="https://example.edu/x.html">out</a>'
    assert file_references("popup.html", page) == {"p.css", "s.js"}
