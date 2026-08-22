"""Grade arithmetic.

The question every student actually has in week 14 is "what do I need on the
final". That is a weighted average rearranged, and it is kept here as plain
functions so it can be tested without a browser or a model.

Nothing on the server calls this any more: the calculator runs in the extension,
because a student's scores are never sent anywhere. This is the reference the
JavaScript in `extension/lib/grades.js` is checked against, case for case. When
one changes, the other changes with it.
"""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ScoredComponent:
    """A grade component, with a score if it has been graded yet."""

    name: str
    weight_percent: float
    earned_percent: float | None = None

    # How many assignments Canvas has in this category. Zero means the category
    # exists but holds nothing, which is a placeholder rather than part of the
    # grade. Defaulting to None keeps every caller that predates this working.
    assignment_count: int | None = None

    @property
    def is_graded(self) -> bool:
        return self.earned_percent is not None

    @property
    def is_placeholder(self) -> bool:
        return self.assignment_count == 0


def normalize(components: list[ScoredComponent]) -> list[ScoredComponent]:
    """Components scaled so their weights add to 100, placeholders removed.

    Canvas does not promise that assignment group weights add to anything in
    particular. A real course (CSE 330, spring 2026) reported 231.8 percent,
    because five categories sat at 20 percent each with no assignments in them.
    Every function below assumes a whole grade is 100, so taking those weights
    at face value produced "124.8 percent still to play for", which is not a
    thing that can be true.

    Canvas itself ignores categories with nothing in them and divides by the
    weight actually in play. So does this.
    """
    in_play = [c for c in components if c.weight_percent > 0 and not c.is_placeholder]
    if not in_play:
        in_play = [c for c in components if c.weight_percent > 0]

    total = sum(c.weight_percent for c in in_play)
    if total <= 0:
        return []

    return [replace(c, weight_percent=c.weight_percent / total * 100) for c in in_play]


def drop_lowest(
    scores: list[tuple[str, float, float]], count: int, never_drop: set[str] | None = None
) -> list[tuple[str, float, float]]:
    """The scores that count once the instructor's drop rule is applied.

    Each score is (id, earned, possible). Lowest is by share of that
    assignment's own points, which is what "lowest" means when the work in a
    category is worth different amounts. Ignoring drop rules makes the panel
    disagree with Canvas on exactly the courses a student is checking.
    """
    if count <= 0 or not scores:
        return scores

    protected = never_drop or set()
    kept = [s for s in scores if s[0] in protected]
    droppable = sorted(
        (s for s in scores if s[0] not in protected),
        key=lambda s: s[1] / s[2] if s[2] else 0.0,
    )
    return kept + droppable[min(count, len(droppable)) :]


def current_grade(components: list[ScoredComponent]) -> float | None:
    """The average over graded work only.

    This is the number a student wants mid semester: how they are doing so far,
    not what they would get if every ungraded item were a zero.
    """
    # Checking earned_percent directly rather than through is_graded so the type
    # checker can see that the multiplication below is safe.
    graded = [
        (c.earned_percent, c.weight_percent)
        for c in components
        if c.earned_percent is not None
    ]
    weight = sum(w for _, w in graded)
    if weight <= 0:
        return None

    earned = sum(e * w for e, w in graded)
    return round(earned / weight, 2)


def points_locked_in(components: list[ScoredComponent]) -> float:
    """Percentage points of the final grade already earned."""
    return round(
        sum(
            c.earned_percent * c.weight_percent / 100
            for c in components
            if c.earned_percent is not None
        ),
        4,
    )


def remaining_weight(components: list[ScoredComponent]) -> float:
    """Percentage of the final grade still up for grabs."""
    return round(sum(c.weight_percent for c in components if not c.is_graded), 4)


def needed_score(components: list[ScoredComponent], target_percent: float) -> float | None:
    """Average score needed across everything ungraded to finish at the target.

    Returns None when nothing is left to grade, since the outcome is already
    decided. The result is not clamped: a number above 100 is the honest answer
    that the target is out of reach, and a number below 0 means it is already
    secured. Callers decide how to say that.
    """
    remaining = remaining_weight(components)
    if remaining <= 0:
        return None

    needed_points = target_percent - points_locked_in(components)
    return round(needed_points * 100 / remaining, 2)


def summarize(components: list[ScoredComponent], target_percent: float) -> dict:
    """Everything the UI needs to explain where a student stands."""
    required = needed_score(components, target_percent)

    if required is None:
        verdict = "Everything is graded, so this is your final result."
    elif required <= 0:
        verdict = "Already secured, even with a zero on everything remaining."
    elif required > 100:
        verdict = "Not reachable with the remaining work alone."
    else:
        verdict = f"You need {required:.1f} percent on average across what is left."

    return {
        "current_grade": current_grade(components),
        "points_locked_in": points_locked_in(components),
        "remaining_weight": remaining_weight(components),
        "needed_score": required,
        "verdict": verdict,
    }
