"""Pure appraisal maths: weighted goal scores, rating, normalisation, increment lookup.

No Django imports (import-linter). Scales, target distributions and the increment matrix come
from the cycle's configuration.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

HUNDRED = Decimal("100")


class AppraisalError(ValueError):
    pass


@dataclass(frozen=True)
class GoalScore:
    weightage: Decimal
    score: int | None


def check_weights(weights: Sequence[Decimal]) -> None:
    if not weights:
        raise AppraisalError("Add at least one goal.")
    if any(w <= 0 for w in weights):
        raise AppraisalError("Every goal needs a weightage above zero.")
    if sum(weights, Decimal("0")) != HUNDRED:
        raise AppraisalError(
            f"Weightages must add up to 100 (now {sum(weights, Decimal('0')).normalize()})."
        )


def weighted_score(goals: Sequence[GoalScore], scale_max: int) -> Decimal:
    """Weighted average of goal scores (each 1..scale_max), to two decimals."""
    check_weights([g.weightage for g in goals])
    total = Decimal("0")
    for g in goals:
        if g.score is None:
            raise AppraisalError("Score every goal.")
        if not 1 <= g.score <= scale_max:
            raise AppraisalError(f"Scores are 1 to {scale_max}.")
        total += Decimal(g.score) * g.weightage
    return (total / HUNDRED).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def to_rating(score: Decimal, scale_max: int) -> int:
    rating = int(score.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return max(1, min(scale_max, rating))


def target_counts(n: int, distribution: dict[int, Decimal]) -> dict[int, int]:
    """Largest-remainder split of n people into ratings by target percentages."""
    total = sum(distribution.values(), Decimal("0"))
    if total != HUNDRED:
        raise AppraisalError("The target distribution must add up to 100%.")
    raw = {r: Decimal(n) * p / HUNDRED for r, p in distribution.items()}
    counts = {r: int(v) for r, v in raw.items()}
    left = n - sum(counts.values())
    for r in sorted(raw, key=lambda r: (raw[r] - counts[r], r), reverse=True)[:left]:
        counts[r] += 1
    return counts


def normalize(
    scores: Sequence[tuple[int, Decimal]], distribution: dict[int, Decimal]
) -> dict[int, int]:
    """Assign ratings by rank (highest score first) to match the target distribution.
    `scores` is (appraisal id, score); ties keep the input order. Returns id -> rating."""
    ranked = sorted(scores, key=lambda s: s[1], reverse=True)
    counts = target_counts(len(ranked), distribution)
    out: dict[int, int] = {}
    position = 0
    for rating in sorted(counts, reverse=True):
        for _ in range(counts[rating]):
            out[ranked[position][0]] = rating
            position += 1
    return out


def increment_for(rating: int | None, matrix: dict[int, Decimal]) -> Decimal:
    if rating is None:
        return Decimal("0")
    return matrix.get(rating, Decimal("0"))


def revised_ctc(ctc: Decimal, percent: Decimal) -> Decimal:
    """New annual CTC, rounded to the nearest ₹100 (a company convention, not a statute)."""
    value = ctc * (HUNDRED + percent) / HUNDRED
    return (value / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * 100
