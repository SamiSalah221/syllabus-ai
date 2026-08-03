"""Retrieval metrics.

A question counts as a hit at k when its evidence appears in any of the top k
retrieved chunks. Comparison is whitespace normalized and case insensitive, so
chunk boundaries and line wrapping do not produce false misses.
"""

from dataclasses import dataclass, field

from evals.dataset import normalize


def first_hit_rank(retrieved: list[str], evidence: str) -> int | None:
    """1 based rank of the first chunk containing the evidence, or None."""
    target = normalize(evidence)
    for rank, chunk in enumerate(retrieved, start=1):
        if target in normalize(chunk):
            return rank
    return None


def reciprocal_rank(rank: int | None) -> float:
    return 0.0 if rank is None else 1.0 / rank


@dataclass
class RetrievalScores:
    """Aggregated retrieval quality over a set of answerable questions."""

    total: int = 0
    hits_at_1: int = 0
    hits_at_3: int = 0
    hits_at_5: int = 0
    reciprocal_ranks: list[float] = field(default_factory=list)

    def add(self, rank: int | None) -> None:
        self.total += 1
        if rank is not None:
            if rank <= 1:
                self.hits_at_1 += 1
            if rank <= 3:
                self.hits_at_3 += 1
            if rank <= 5:
                self.hits_at_5 += 1
        self.reciprocal_ranks.append(reciprocal_rank(rank))

    def _ratio(self, count: int) -> float:
        return round(count / self.total, 4) if self.total else 0.0

    def as_dict(self) -> dict:
        mrr = (
            round(sum(self.reciprocal_ranks) / len(self.reciprocal_ranks), 4)
            if self.reciprocal_ranks
            else 0.0
        )
        return {
            "questions": self.total,
            "hit@1": self._ratio(self.hits_at_1),
            "hit@3": self._ratio(self.hits_at_3),
            "hit@5": self._ratio(self.hits_at_5),
            "mrr": mrr,
        }


def format_markdown_table(rows: list[tuple[str, dict]]) -> str:
    """Render metric dicts as a markdown table, one row per label."""
    header = "| Slice | Questions | hit@1 | hit@3 | hit@5 | MRR |"
    divider = "|---|---|---|---|---|---|"
    lines = [header, divider]
    for label, scores in rows:
        lines.append(
            f"| {label} | {scores['questions']} | {scores['hit@1']:.3f} | "
            f"{scores['hit@3']:.3f} | {scores['hit@5']:.3f} | {scores['mrr']:.3f} |"
        )
    return "\n".join(lines)
