"""Build the zip that gets uploaded to the Chrome Web Store.

Only the files the extension actually needs go in. A stray file is at best dead
weight and at worst something a reviewer asks about, so the contents are listed
explicitly rather than by sweeping the folder.

    python scripts/package_extension.py
"""

import json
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
    "content.js",
    "content.css",
    "popup.html",
    "popup.js",
    "popup.css",
    "icons/icon16.png",
    "icons/icon48.png",
    "icons/icon128.png",
]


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

    if manifest.get("manifest_version") != 3:
        problems.append("manifest_version must be 3")

    # The store rejects a short description over 132 characters.
    description = manifest.get("description", "")
    if len(description) > 132:
        problems.append(f"description is {len(description)} characters, limit is 132")
    if not description:
        problems.append("description is empty")

    # The mock Canvas server used for local testing must never reach the store.
    for script in manifest.get("content_scripts", []):
        for pattern in script.get("matches", []):
            if "localhost" in pattern or "127.0.0.1" in pattern:
                problems.append(
                    f"content script still matches a local test server: {pattern}. "
                    "Remove it before packaging (see scripts/mock_canvas.py)."
                )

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

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in INCLUDE:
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
