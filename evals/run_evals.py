"""Measure retrieval and answer quality against the golden dataset.

Two modes:

  retrieval   Ranks chunks for every answerable question and reports hit@k and
              MRR. No LLM is involved, it runs on CPU, and it is what CI gates on.

  e2e         Everything above, plus generated answers judged for faithfulness,
              correctness, and correct refusal. Requires an LLM provider.

Usage:
  python -m evals.run_evals --mode retrieval
  python -m evals.run_evals --mode retrieval --baseline evals/results/baseline.json
  LLM_PROVIDER=openai_compat python -m evals.run_evals --mode e2e
"""

import argparse
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
RESULTS_DIR = REPO_ROOT / "evals" / "results"

# Evaluation must never read or write the vector store that real usage builds, so
# the data directory is redirected before anything under src is imported.
#
# Each run gets its own directory rather than clearing one shared directory.
# Deleting a Chroma directory and immediately rebuilding at the same path is
# racy: the first run after a workspace already exists fails with "Error creating
# hnsw segment reader: Nothing found on disk". A fresh path per run cannot race,
# and old runs are pruned below.
WORKSPACE_ROOT = REPO_ROOT / "data" / "eval" / "workspace"
RUN_WORKSPACE = WORKSPACE_ROOT / f"run_{os.getpid()}_{int(time.time())}"
os.environ.setdefault("SYLLABUSAI_DATA_DIR", str(RUN_WORKSPACE))

from evals.dataset import GoldenQuestion, course_ids, load_validated  # noqa: E402
from evals.metrics import RetrievalScores, first_hit_rank, format_markdown_table  # noqa: E402


def git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
    except Exception:
        return "unknown"


# A collection holding every syllabus at once. Searching one course is easy when a
# syllabus only produces a handful of chunks, so this pooled index is the harder
# and more discriminating condition: the right chunk has to beat every other
# course's chunks too.
POOLED_COURSE_ID = 909_999


def prune_old_workspaces() -> None:
    """Delete workspaces from previous runs, best effort.

    A directory still held open by another process cannot be removed on Windows.
    That is harmless, because this run writes somewhere else entirely.
    """
    if not WORKSPACE_ROOT.exists():
        return
    for path in WORKSPACE_ROOT.iterdir():
        if path == RUN_WORKSPACE or not path.is_dir():
            continue
        shutil.rmtree(path, ignore_errors=True)


def build_index(corpus: dict[str, str], ids: dict[str, int]) -> int:
    """Ingest every syllabus into a clean evaluation workspace.

    Builds both the per course collections that production uses and a pooled
    collection containing the whole corpus. The workspace is rebuilt from scratch
    so a stale collection can never make results look better or worse than the
    current code deserves.

    Returns the total number of chunks in the pooled index.
    """
    from src.ingestion import chunk_syllabus_text, ingest_from_text
    from src.store import get_vector_store, reset_stores

    prune_old_workspaces()
    RUN_WORKSPACE.mkdir(parents=True, exist_ok=True)
    reset_stores()

    pooled_chunks = []
    for name, text in sorted(corpus.items()):
        # Retrieval evals must not spend an LLM call summarizing each syllabus.
        chunks = ingest_from_text(ids[name], name, text, summarize=False)
        pooled_chunks.extend(chunk_syllabus_text(POOLED_COURSE_ID, name, text))
        print(f"  indexed {name}: {chunks} chunks")

    get_vector_store(POOLED_COURSE_ID).add_documents(pooled_chunks)
    print(f"  pooled index: {len(pooled_chunks)} chunks from {len(corpus)} syllabi")

    reopen_chroma()
    return len(pooled_chunks)


def reopen_chroma() -> None:
    """Drop every cached Chroma client so reads start from committed state.

    Reading a collection in the same process that just wrote it intermittently
    fails with "Error creating hnsw segment reader: Nothing found on disk", and
    the failure persists for that process no matter how many times the query is
    retried. A brand new process always reads the same data correctly, so the
    fix is to make the reader look like a new process: Chroma caches a system per
    persist path, and dropping that cache along with our own handles forces the
    index to be opened fresh from disk.
    """
    from src.store import reset_stores

    try:
        from chromadb.api.shared_system_client import SharedSystemClient

        SharedSystemClient.clear_system_cache()
    except Exception as e:  # pragma: no cover - depends on chromadb internals
        print(f"  note: could not clear the Chroma system cache ({e})")

    reset_stores()


def evaluate_retrieval(
    questions: list[GoldenQuestion], ids: dict[str, int], k: int, pooled: bool = False
) -> tuple[dict, list[dict]]:
    """Score retrieval for every answerable question.

    With pooled=False each question searches only its own course, which is what
    production does. With pooled=True every question searches the whole corpus,
    which is harder and keeps the metrics away from their ceiling.
    """
    from src.retrieval import retrieve_context

    overall = RetrievalScores()
    by_category: dict[str, RetrievalScores] = {}
    details = []

    for q in questions:
        if not q.is_answerable:
            continue

        course_id = POOLED_COURSE_ID if pooled else ids[q.course_file]
        chunks = retrieve_context(q.question, course_id, k=k)
        rank = first_hit_rank([c.content for c in chunks], q.evidence)

        overall.add(rank)
        by_category.setdefault(q.category, RetrievalScores()).add(rank)

        details.append(
            {
                "id": q.id,
                "category": q.category,
                "question": q.question,
                "rank": rank,
                "retrieved": len(chunks),
                "top_score": round(chunks[0].score, 4) if chunks else None,
            }
        )

    summary = {
        "overall": overall.as_dict(),
        "by_category": {name: s.as_dict() for name, s in sorted(by_category.items())},
    }
    return summary, details


def evaluate_e2e(
    questions: list[GoldenQuestion], ids: dict[str, int], k: int
) -> tuple[dict, list[dict]]:
    """Generate answers and judge them for faithfulness, correctness, and refusal."""
    from src.generation import generate_answer
    from src.llm import build_provider

    judge_provider = build_provider("openai_compat")
    print(f"  judge model: {judge_provider.model}")

    from evals.judge import judge_quality, judge_refusal

    faithfulness_scores = []
    correctness_scores = []
    refusals_correct = 0
    refusals_total = 0
    details = []
    stopped_early = None

    for i, q in enumerate(questions, start=1):
        course_id = ids[q.course_file]
        record = {"id": q.id, "category": q.category, "question": q.question}

        try:
            result = generate_answer(q.question, course_id)
            context = "\n\n".join(s.content for s in result.sources)

            if q.is_answerable:
                verdict = judge_quality(
                    judge_provider, q.question, q.expected_answer, context, result.answer
                )
                faithfulness_scores.append(verdict.faithfulness)
                correctness_scores.append(verdict.correctness)
                record.update(
                    faithfulness=verdict.faithfulness,
                    correctness=verdict.correctness,
                    reason=verdict.reason,
                )
            else:
                refusals_total += 1
                verdict = judge_refusal(judge_provider, q.question, result.answer)
                if verdict.refused:
                    refusals_correct += 1
                record.update(refused=verdict.refused, reason=verdict.reason)

            record["answer"] = result.answer
        except Exception as e:
            # A metered API can run out mid run. Keep what was already measured
            # rather than throwing away an hour of judging.
            stopped_early = f"{type(e).__name__}: {str(e)[:200]}"
            print(f"\n  stopped after {i - 1} questions: {stopped_early}")
            break

        details.append(record)
        print(f"  [{i}/{len(questions)}] {q.id}")

    def mean(values: list[float]) -> float:
        return round(sum(values) / len(values), 4) if values else 0.0

    summary = {
        "judged": len(faithfulness_scores),
        "faithfulness": mean(faithfulness_scores),
        "correctness": mean(correctness_scores),
        "refusal_accuracy": (
            round(refusals_correct / refusals_total, 4) if refusals_total else 0.0
        ),
        "refusal_questions": refusals_total,
        "questions_attempted": len(details),
        "questions_available": len(questions),
        "judge_model": judge_provider.model,
    }
    if stopped_early:
        summary["stopped_early"] = stopped_early
    return summary, details


def check_thresholds(results: dict) -> list[str]:
    """Return a list of threshold violations. Empty means the run passed."""
    thresholds_path = REPO_ROOT / "evals" / "thresholds.json"
    if not thresholds_path.exists():
        return []

    thresholds = json.loads(thresholds_path.read_text(encoding="utf-8"))
    slices = {
        "within_course": results.get("retrieval", {}).get("overall", {}),
        "pooled": results.get("retrieval_pooled", {}).get("overall", {}),
    }

    failures = []
    for slice_name, floors in thresholds.items():
        if slice_name.startswith("_"):
            continue
        measured = slices.get(slice_name, {})
        for metric, floor in floors.items():
            actual = measured.get(metric)
            if actual is None:
                continue
            if actual < floor:
                failures.append(
                    f"{slice_name} {metric}: {actual:.3f} is below the floor of {floor:.3f}"
                )
    return failures


def stratified_sample(questions: list[GoldenQuestion], limit: int) -> list[GoldenQuestion]:
    """Take up to `limit` questions, spread evenly across categories.

    Sampling by category rather than at random keeps the unanswerable questions
    represented, which is the whole point of measuring refusals.
    """
    if limit >= len(questions):
        return questions

    by_category: dict[str, list[GoldenQuestion]] = {}
    for q in questions:
        by_category.setdefault(q.category, []).append(q)

    chosen: list[GoldenQuestion] = []
    round_index = 0
    while len(chosen) < limit:
        added_any = False
        for category in sorted(by_category):
            bucket = by_category[category]
            if round_index < len(bucket) and len(chosen) < limit:
                chosen.append(bucket[round_index])
                added_any = True
        if not added_any:
            break
        round_index += 1

    return sorted(chosen, key=lambda q: q.id)


def print_deltas(current: dict, baseline_path: Path) -> None:
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))

    print(f"\nChange vs {baseline_path.name} ({baseline.get('git_sha', 'unknown')})")
    if baseline.get("label"):
        print(f"  baseline was: {baseline['label']}")

    for section, title in (
        ("retrieval", "within course"),
        ("retrieval_pooled", "pooled"),
    ):
        base_overall = baseline.get(section, {}).get("overall")
        cur_overall = current.get(section, {}).get("overall")
        if not base_overall or not cur_overall:
            continue

        print(f"\n  {title}")
        for metric in ("hit@1", "hit@3", "hit@5", "mrr"):
            delta = cur_overall[metric] - base_overall[metric]
            arrow = "up" if delta > 0 else ("down" if delta < 0 else "same")
            print(
                f"    {metric:<6} {base_overall[metric]:.3f} -> {cur_overall[metric]:.3f} "
                f"({delta:+.3f} {arrow})"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["retrieval", "e2e"], default="retrieval")
    parser.add_argument("--k", type=int, default=5, help="chunks retrieved per question")
    parser.add_argument("--baseline", type=Path, help="result file to compare against")
    parser.add_argument("--output", type=Path, help="where to write results")
    parser.add_argument(
        "--label", default="", help="short name for this run, recorded in the result file"
    )
    parser.add_argument(
        "--check-thresholds",
        action="store_true",
        help="exit non zero if evals/thresholds.json floors are not met",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help=(
            "judge at most this many questions in e2e mode, sampled evenly across "
            "categories. Useful when the provider meters tokens."
        ),
    )
    args = parser.parse_args()

    print("Loading and validating dataset")
    corpus, questions = load_validated()
    ids = course_ids(corpus)
    answerable = [q for q in questions if q.is_answerable]
    print(
        f"  {len(corpus)} syllabi, {len(questions)} questions "
        f"({len(answerable)} answerable, {len(questions) - len(answerable)} unanswerable)"
    )

    print("Building evaluation index")
    pooled_chunks = build_index(corpus, ids)

    results = {
        "git_sha": git_sha(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "label": args.label,
        "mode": args.mode,
        "k": args.k,
        "config": {
            "embedding_model": os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2"),
            "llm_provider": os.getenv("LLM_PROVIDER", "ollama"),
        },
    }

    print(f"Scoring retrieval at k={args.k}, searching within each course")
    retrieval_summary, retrieval_details = evaluate_retrieval(questions, ids, args.k)
    results["retrieval"] = retrieval_summary
    results["retrieval_details"] = retrieval_details

    print(f"Scoring retrieval at k={args.k}, searching all {pooled_chunks} chunks")
    pooled_summary, pooled_details = evaluate_retrieval(
        questions, ids, args.k, pooled=True
    )
    results["retrieval_pooled"] = pooled_summary
    results["retrieval_pooled_details"] = pooled_details
    results["pooled_chunks"] = pooled_chunks

    print("\nWithin course (what production does)")
    rows = [("overall", retrieval_summary["overall"])]
    rows += [(name, s) for name, s in retrieval_summary["by_category"].items()]
    print(format_markdown_table(rows))

    print("\nWhole corpus pooled (harder, keeps the metric off its ceiling)")
    rows = [("overall", pooled_summary["overall"])]
    rows += [(name, s) for name, s in pooled_summary["by_category"].items()]
    print(format_markdown_table(rows))

    if args.mode == "e2e":
        judged = stratified_sample(questions, args.limit) if args.limit else questions
        print(f"\nGenerating and judging answers for {len(judged)} questions")
        e2e_summary, e2e_details = evaluate_e2e(judged, ids, args.k)
        results["e2e"] = e2e_summary
        results["e2e_details"] = e2e_details
        print(
            f"\nfaithfulness {e2e_summary['faithfulness']:.3f}  "
            f"correctness {e2e_summary['correctness']:.3f}  "
            f"refusal accuracy {e2e_summary['refusal_accuracy']:.3f} "
            f"over {e2e_summary['refusal_questions']} unanswerable questions"
        )

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    output = args.output or (
        RESULTS_DIR
        / f"{results['git_sha']}_{datetime.now(timezone.utc):%Y%m%d-%H%M%S}_{args.mode}.json"
    )
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2), encoding="utf-8")

    try:
        shown = output.relative_to(REPO_ROOT)
    except ValueError:
        shown = output
    print(f"\nWrote {shown}")

    if args.baseline:
        print_deltas(results, args.baseline)

    if args.check_thresholds:
        failures = check_thresholds(results)
        if failures:
            print("\nRetrieval quality regressed:")
            for failure in failures:
                print(f"  {failure}")
            print(
                "\nIf this change is a deliberate tradeoff, update evals/thresholds.json "
                "in the same commit and say why."
            )
            return 1
        print("\nAll retrieval thresholds met.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
