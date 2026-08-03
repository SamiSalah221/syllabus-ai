"""Loading and validation for the evaluation corpus and golden questions.

The golden set is only useful if every piece of evidence really appears in the
syllabus it points at. A typo in an evidence string would silently count as a
retrieval miss forever and quietly depress every score, so the dataset validates
itself before any measurement runs.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

EVAL_DIR = Path(__file__).parent.parent / "data" / "eval"
SYLLABI_DIR = EVAL_DIR / "syllabi"
GOLDEN_PATH = EVAL_DIR / "golden.jsonl"

# Course ids used for evaluation collections. They are deliberately far from
# anything a real Canvas course would use.
COURSE_ID_BASE = 900_000


@dataclass(frozen=True)
class GoldenQuestion:
    id: str
    course_file: str
    category: str
    question: str
    expected_answer: str
    evidence: str | None

    @property
    def is_answerable(self) -> bool:
        return self.evidence is not None


def normalize(text: str) -> str:
    """Collapse whitespace so line wrapping cannot cause a false miss."""
    return re.sub(r"\s+", " ", text).strip().lower()


def load_corpus() -> dict[str, str]:
    """Map each syllabus filename to its text."""
    files = sorted(SYLLABI_DIR.glob("*.txt"))
    if not files:
        raise FileNotFoundError(f"No syllabi found in {SYLLABI_DIR}")
    return {path.name: path.read_text(encoding="utf-8") for path in files}


def course_ids(corpus: dict[str, str]) -> dict[str, int]:
    """Assign each syllabus a stable course id, derived from sorted order."""
    return {name: COURSE_ID_BASE + i for i, name in enumerate(sorted(corpus))}


def load_golden() -> list[GoldenQuestion]:
    if not GOLDEN_PATH.exists():
        raise FileNotFoundError(f"Golden dataset not found at {GOLDEN_PATH}")

    questions = []
    for line_number, line in enumerate(
        GOLDEN_PATH.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as e:
            raise ValueError(f"{GOLDEN_PATH.name} line {line_number}: {e}") from e
        questions.append(GoldenQuestion(**record))
    return questions


def validate(corpus: dict[str, str], questions: list[GoldenQuestion]) -> list[str]:
    """Return a list of problems. An empty list means the dataset is sound."""
    problems = []
    seen_ids = set()
    normalized_corpus = {name: normalize(text) for name, text in corpus.items()}

    for q in questions:
        if q.id in seen_ids:
            problems.append(f"{q.id}: duplicate question id")
        seen_ids.add(q.id)

        if q.course_file not in corpus:
            problems.append(f"{q.id}: course_file '{q.course_file}' is not in the corpus")
            continue

        if q.category == "unanswerable":
            if q.evidence is not None:
                problems.append(f"{q.id}: unanswerable questions must have null evidence")
            continue

        if not q.evidence:
            problems.append(f"{q.id}: answerable question is missing evidence")
            continue

        if normalize(q.evidence) not in normalized_corpus[q.course_file]:
            problems.append(
                f"{q.id}: evidence not found verbatim in {q.course_file}: "
                f"{q.evidence[:70]!r}"
            )

    return problems


def load_validated() -> tuple[dict[str, str], list[GoldenQuestion]]:
    """Load the corpus and golden set, refusing to proceed on a broken dataset."""
    corpus = load_corpus()
    questions = load_golden()

    problems = validate(corpus, questions)
    if problems:
        raise ValueError(
            "The golden dataset is not sound, so measuring against it would be "
            "meaningless:\n  " + "\n  ".join(problems)
        )

    return corpus, questions
