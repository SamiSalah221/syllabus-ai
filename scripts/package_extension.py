"""Build the zip that gets uploaded to the Chrome Web Store.

Only the files the extension actually needs go in. A stray file is at best dead
weight and at worst something a reviewer asks about, so the contents are listed
explicitly rather than by sweeping the folder.

    python scripts/package_extension.py
"""

import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
EXTENSION_DIR = REPO_ROOT / "extension"
BUILD_DIR = REPO_ROOT / "build"

# These grant behaviour rather than exposing a chrome.<name> API, so their absence
# from the source is not evidence that they are unused.
PERMISSIONS_WITHOUT_AN_API = {"activeTab", "clipboardWrite", "unlimitedStorage"}

INCLUDE = [
    "manifest.json",
    "background.js",
    # Loaded before content.js by the manifest, and required by it. Shipping
    # without this would leave the panel throwing on every course page.
    "lib/grades.js",
    # Imported by background.js, which will not start at all without it.
    "lib/net.js",
    # Shared by the panel, the service worker and the all classes page.
    "lib/canvas.js",
    "lib/courses.js",
    "lib/chatall.js",
    # Renders answers in the panel and on the page.
    "lib/markdown.js",
    # Only the all classes page loads these.
    "lib/timeline.js",
    "lib/readall.js",
    "lib/page.js",
    "dashboard.html",
    "dashboard.js",
    "dashboard.css",
    "page/model.js",
    "page/week.js",
    "page/classes.js",
    "page/sheets.js",
    "content.js",
    "content.css",
    "popup.html",
    "popup.js",
    "popup.css",
    "icons/icon16.png",
    "icons/icon48.png",
    "icons/icon128.png",
]


def is_local(pattern: str) -> bool:
    return "localhost" in pattern or "127.0.0.1" in pattern


def store_manifest(manifest: dict) -> dict:
    """The manifest as the store should see it, with local addresses removed.

    Testing needs the mock Canvas server and a local backend in the manifest;
    the store must never see either. Doing it here means the development
    manifest is never edited by hand, so nobody has to remember to put the test
    entries back afterwards.
    """
    import copy

    packaged = copy.deepcopy(manifest)

    packaged["host_permissions"] = [
        p for p in packaged.get("host_permissions", []) if not is_local(p)
    ]

    for script in packaged.get("content_scripts", []):
        script["matches"] = [p for p in script.get("matches", []) if not is_local(p)]

    return packaged


def local_patterns(manifest: dict) -> list[str]:
    """Every local address left anywhere in a manifest."""
    found = [p for p in manifest.get("host_permissions", []) if is_local(p)]
    found += [p for p in manifest.get("optional_host_permissions", []) if is_local(p)]
    for script in manifest.get("content_scripts", []):
        found += [p for p in script.get("matches", []) if is_local(p)]
    return found


def manifest_references(manifest: dict) -> set[str]:
    """Every file the manifest itself names."""
    names = set()
    for script in manifest.get("content_scripts", []):
        names.update(script.get("js", []))
        names.update(script.get("css", []))
    names.add(manifest.get("background", {}).get("service_worker"))
    action = manifest.get("action", {})
    names.add(action.get("default_popup"))
    names.update(action.get("default_icon", {}).values())
    names.update(manifest.get("icons", {}).values())
    names.discard(None)
    return names


def file_references(name: str, source: str) -> set[str]:
    """Every file of the extension a page or script names, relative to its root.

    Pages name scripts and styles, the worker names what it imports, and both
    the popup and the worker name scripts to register and pages to open.
    """
    if name.endswith(".html"):
        found = re.findall(r"""<(?:script|link)\b[^>]*?(?:src|href)=["']([^"']+)["']""", source)
    else:
        found = []
        for arguments in re.findall(r"importScripts\(([^)]*)\)", source):
            found += re.findall(r"""["']([^"']+)["']""", arguments)
        found += re.findall(r"""getURL\(\s*["']([^"']+)["']""", source)
        for array in re.findall(r"CONTENT_SCRIPTS = \[([^\]]*)\]", source):
            found += re.findall(r"""["']([^"']+)["']""", array)
        found += re.findall(r"""["']([\w./-]+\.css)["']""", source)

    # A page resolves from its own folder. Everything a script names here is
    # resolved by the extension from the root.
    base = posixpath.dirname(name) if name.endswith(".html") else ""
    return {
        posixpath.normpath(posixpath.join(base, ref.split("?")[0]))
        for ref in found
        if "//" not in ref
    }


def missing_from_include(manifest: dict, include: list[str], directory: Path) -> list[str]:
    """Referenced files the zip would not carry, which breaks only once shipped."""
    problems = [
        f"manifest names {ref}, which is not in INCLUDE"
        for ref in sorted(manifest_references(manifest) - set(include))
    ]
    for name in include:
        path = directory / name
        if name.endswith((".js", ".html")) and path.exists():
            refs = file_references(name, path.read_text(encoding="utf-8"))
            problems += [
                f"{name} names {ref}, which is not in INCLUDE"
                for ref in sorted(refs - set(include))
            ]
    return problems


def check() -> tuple[dict, list[str]]:
    """Return the manifest and any problems worth stopping for."""
    problems = []

    manifest_path = EXTENSION_DIR / "manifest.json"
    if not manifest_path.exists():
        return {}, ["extension/manifest.json is missing"]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for name in INCLUDE:
        if not (EXTENSION_DIR / name).exists():
            problems.append(f"missing file: {name}")

    problems += missing_from_include(manifest, INCLUDE, EXTENSION_DIR)

    if manifest.get("manifest_version") != 3:
        problems.append("manifest_version must be 3")

    # The store rejects a short description over 132 characters.
    description = manifest.get("description", "")
    if len(description) > 132:
        problems.append(f"description is {len(description)} characters, limit is 132")
    if not description:
        problems.append("description is empty")

    # The mock Canvas server has to stay in the development manifest to be
    # testable at all, so the packaged manifest is stripped rather than the
    # developer being told to edit the file by hand and remember to put it back.
    # This is only a safety net on what strip_local() produced.
    for pattern in local_patterns(store_manifest(manifest)):
        problems.append(f"a local address survived into the package: {pattern}")

    # Permissions that nothing uses invite a reviewer's question. Matching on the
    # bare permission name is not good enough: "tabs" appears inside the CSS class
    # syllabusai-tabs, so the check has to look for the API call itself.
    sources = "\n".join(
        (EXTENSION_DIR / name).read_text(encoding="utf-8")
        for name in INCLUDE
        if name.endswith(".js")
    )
    for permission in manifest.get("permissions", []):
        if permission in PERMISSIONS_WITHOUT_AN_API:
            continue
        if f"chrome.{permission}." not in sources:
            problems.append(
                f"permission '{permission}' is declared but chrome.{permission} "
                "is never called"
            )

    return manifest, problems


def build(manifest: dict) -> Path:
    BUILD_DIR.mkdir(exist_ok=True)
    target = BUILD_DIR / f"syllabusai-extension-v{manifest['version']}.zip"
    packaged = store_manifest(manifest)

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in INCLUDE:
            if name == "manifest.json":
                archive.writestr(name, json.dumps(packaged, indent=2) + "\n")
            else:
                archive.write(EXTENSION_DIR / name, arcname=name)

    return target


def main() -> int:
    manifest, problems = check()
    if problems:
        print("Not packaging, fix these first:")
        for problem in problems:
            print(f"  {problem}")
        return 1

    target = build(manifest)
    size_kb = target.stat().st_size / 1024

    print(f"{manifest['name']} v{manifest['version']}")
    print(f"  {target.relative_to(REPO_ROOT)}  ({size_kb:.1f} KB, {len(INCLUDE)} files)")
    print()
    print("Next: docs/STORE_LISTING.md has the listing copy and the submission checks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
