"""The models passed along a projection chain.

A course extends one by subclassing it and narrowing its fields (ADR 0009), which
type checkers accept only because the models are frozen.

Totals and points start as `None`, not 0, so that a chain that forgets the step
that sets them fails instead of giving every student a zero.
"""

from dataclasses import dataclass

from crossgrade.result import TestCaseResult, UngradableReason


@dataclass(frozen=True, kw_only=True)
class DataModel:
    tests: tuple[TestCaseResult, ...] = ()
    ungradable_reason: UngradableReason | None = None
    total_score: float | None = None
    """The fraction of the assignment earned."""


@dataclass(frozen=True, kw_only=True)
class TestResultWithPoints(TestCaseResult):
    points: float | None = None
    max_points: float | None = None


@dataclass(frozen=True, kw_only=True)
class PointsModel(DataModel):
    tests: tuple[TestResultWithPoints, ...] = ()
    total_score_in_points: float | None = None
    max_points: float | None = None
    """What the assignment is out of."""
