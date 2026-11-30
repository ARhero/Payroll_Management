"""Appraisal engine (fixture values)."""

from __future__ import annotations

from decimal import Decimal as D

import pytest

from apps.performance.engine import (
    AppraisalError,
    GoalScore,
    increment_for,
    normalize,
    revised_ctc,
    target_counts,
    to_rating,
    weighted_score,
)


@pytest.mark.parametrize(
    ("goals", "expected"),
    [
        ([(50, 4), (30, 3), (20, 5)], D("3.90")),
        ([(100, 5)], D("5.00")),
        ([(33.34, 3), (33.33, 4), (33.33, 2)], D("3.00")),
    ],
)
def test_weighted_score(goals, expected) -> None:
    assert weighted_score([GoalScore(D(str(w)), s) for w, s in goals], 5) == expected


@pytest.mark.parametrize(
    ("goals", "message"),
    [
        ([], "at least one"),
        ([(60, 3), (30, 3)], "add up to 100"),
        ([(100, None)], "Score every goal"),
        ([(100, 6)], "1 to 5"),
        ([(0, 3), (100, 3)], "above zero"),
    ],
)
def test_weighted_score_errors(goals, message) -> None:
    with pytest.raises(AppraisalError, match=message):
        weighted_score([GoalScore(D(str(w)), s) for w, s in goals], 5)


@pytest.mark.parametrize(
    ("score", "rating"), [(D("3.49"), 3), (D("3.50"), 4), (D("0.4"), 1), (D("5.6"), 5)]
)
def test_to_rating(score, rating) -> None:
    assert to_rating(score, 5) == rating


def test_target_counts_largest_remainder() -> None:
    dist = {5: D("10"), 4: D("20"), 3: D("40"), 2: D("20"), 1: D("10")}
    assert target_counts(10, dist) == {5: 1, 4: 2, 3: 4, 2: 2, 1: 1}
    counts = target_counts(7, dist)
    assert sum(counts.values()) == 7 and counts[3] == 3
    with pytest.raises(AppraisalError):
        target_counts(5, {5: D("50")})


def test_normalize_by_rank() -> None:
    scores = [(1, D("4.8")), (2, D("3.1")), (3, D("4.2")), (4, D("2.0")), (5, D("3.6"))]
    out = normalize(scores, {5: D("20"), 4: D("20"), 3: D("20"), 2: D("20"), 1: D("20")})
    assert out == {1: 5, 3: 4, 5: 3, 2: 2, 4: 1}


def test_increment_and_revision() -> None:
    matrix = {5: D("15"), 4: D("10"), 3: D("6")}
    assert increment_for(4, matrix) == D("10")
    assert increment_for(1, matrix) == 0 and increment_for(None, matrix) == 0
    assert revised_ctc(D("600000"), D("10")) == D("660000")
    assert revised_ctc(D("612345"), D("6")) == D("649100")  # 649,085.7 -> nearest 100
