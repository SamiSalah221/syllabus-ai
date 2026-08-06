"""Measuring how well structured facts come out of a real syllabus.

The retrieval evals score finding the right passage. This scores the other half:
whether the grading table and the key dates come out correctly as data. It is a
separate harness because it needs a different kind of label (what the answer
should be, not which sentence contains it) and because it costs a model call per
syllabus, so it is never part of the CI gate.

It exists because authored test syllabi flattered the extractor. On real courses
two of three produced no grade components at all, which nothing in the repository
would have caught.

    python -m evals.extraction_eval

Put syllabi in data/eval/real_syllabi/ as .txt, each with a labels file beside it
named <stem>.labels.json:

    {
      "grading": [{"name": "Midterm", "weight_percent": 25}],
      "key_dates": [{"title": "Midterm Exam", "date": "2026-03-11"}]
    }

Only list what a person can actually find in the document. A label for something
that is not there makes the score meaningless in the other direction.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
CORPUS_DIR = REPO_ROOT / "data" / "eval" / "real_syllabi"
RESULTS_DIR = REPO_ROOT / "evals" / "results"

# Extraction writes summaries to disk, so it is pointed at a workspace before
# any src import reads the configured data directory.
os.environ.setdefault(
    "SYLLABUSAI_DATA_DIR", str(REPO_ROOT / "data" / "eval" / "workspace")
)

_PUNCTUATION = re.compile(r"[^a-z0-9]+")


def normalize(text: str) -> str:
    return _PUNCTUATION.sub(" ", text.lower()).strip()


def names_match(expected: str, actual: str) -> bool:
    """Whether two component names refer to the same thing.

    Deliberately loose. A syllabus says "Programming Assignments" and a model
    says "Programming Assignment", and counting that as a miss would measure
    phrasing rather than extraction.
    """
    a, b = normalize(expected), normalize(actual)
    if a == b or a in b or b in a:
        return True

    a_words = {w for w in a.split() if len(w) > 3}
    b_words = {w for w in b.split() if len(w) > 3}
    if not a_words or not b_words:
        return False

    overlap = a_words & b_words
    return len(overlap) >= min(len(a_words), len(b_words))


@dataclass
class Score:
    found: int = 0
    expected: int = 0
    returned: int = 0
    misses: list[str] = field(default_factory=list)

    @property
    def recall(self) -> float:
        return round(self.found / self.expected, 3) if self.expected else 0.0

    @property
    def precision(self) -> float:
        return round(self.found / self.returned, 3) if self.returned else 0.0


def score_grading(expected: list[dict], actual: list[dict]) -> Score:
    """A component counts only if the name matches and the weight is exact.

    The weight has to be right. A grade calculator built on a wrong percentage
    is worse than one that admits it does not know.
    """
    score = Score(expected=len(expected), returned=len(actual))

    for want in expected:
        hit = any(
            names_match(want["name"], got.get("name", ""))
            and abs(float(got.get("weight_percent", -1)) - float(want["weight_percent"])) < 0.01
            for got in actual
        )
        if hit:
            score.found += 1
        else:
            score.misses.append(f"{want['name']} at {want['weight_percent']} percent")

    return score


def score_dates(expected: list[dict], actual: list[dict]) -> Score:
    """A date counts when the day is right and the title is recognisable."""
    score = Score(expected=len(expected), returned=len(actual))

    for want in expected:
        hit = any(
            got.get("date") == want["date"] and names_match(want["title"], got.get("title", ""))
            for got in actual
        )
        if hit:
            score.found += 1
        else:
            score.misses.append(f"{want['title']} on {want['date']}")

    return score


def load_corpus() -> list[tuple[Path, dict]]:
    if not CORPUS_DIR.exists():
        return []

    items = []
    for path in sorted(CORPUS_DIR.glob("*.txt")):
        labels_path = path.with_suffix(".labels.json")
        if not labels_path.exists():
            print(f"  no labels for {path.name}, skipping")
            continue
        items.append((path, json.loads(labels_path.read_text(encoding="utf-8"))))

    return items


def git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
    except Exception:
        return "nogit"


def run(limit: int | None = None) -> int:
    from src.extraction import EXTRACTION_MAX_CHARS, extract_summary, select_segments

    corpus = load_corpus()
    if not corpus:
        print(f"No labelled syllabi in {CORPUS_DIR}.")
        print("Add <name>.txt and <name>.labels.json, then run this again.")
        return 1

    if limit:
        corpus = corpus[:limit]

    print(f"Extraction quality over {len(corpus)} real syllabi\n")

    per_syllabus = []
    totals = {"grading": Score(), "dates": Score()}

    for index, (path, labels) in enumerate(corpus):
        text = path.read_text(encoding="utf-8")
        selected = select_segments(text, EXTRACTION_MAX_CHARS)

        try:
            summary = extract_summary(900_100 + index, path.stem, text)
        except Exception as e:
            print(f"  {path.name}: extraction failed, {e}")
            per_syllabus.append({"file": path.name, "error": str(e)})
            continue

        payload = summary.model_dump(mode="json")
        grading = score_grading(labels.get("grading", []), payload["grading"])
        dates = score_dates(labels.get("key_dates", []), payload["key_dates"])

        for key, score in (("grading", grading), ("dates", dates)):
            totals[key].found += score.found
            totals[key].expected += score.expected
            totals[key].returned += score.returned

        print(
            f"  {path.name}: {len(text)} chars, {len(selected)} sent | "
            f"grading {grading.found}/{grading.expected} | "
            f"dates {dates.found}/{dates.expected}"
        )
        for miss in grading.misses + dates.misses:
            print(f"      missed: {miss}")

        per_syllabus.append(
            {
                "file": path.name,
                "characters": len(text),
                "characters_sent": len(selected),
                "grading": {
                    "recall": grading.recall,
                    "precision": grading.precision,
                    "misses": grading.misses,
                },
                "dates": {
                    "recall": dates.recall,
                    "precision": dates.precision,
                    "misses": dates.misses,
                },
            }
        )

    print("\n| What | Recall | Precision | Found | Expected |")
    print("|---|---|---|---|---|")
    for name, score in totals.items():
        print(
            f"| {name} | {score.recall:.3f} | {score.precision:.3f} | "
            f"{score.found} | {score.expected} |"
        )

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = RESULTS_DIR / f"{git_sha()}_{stamp}_extraction.json"
    out.write_text(
        json.dumps(
            {
                "syllabi": len(corpus),
                "totals": {
                    name: {
                        "recall": score.recall,
                        "precision": score.precision,
                        "found": score.found,
                        "expected": score.expected,
                    }
                    for name, score in totals.items()
                },
                "per_syllabus": per_syllabus,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nWrote {out.relative_to(REPO_ROOT)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="only the first N syllabi")
    args = parser.parse_args()
    return run(args.limit)


if __name__ == "__main__":
    sys.exit(main())
