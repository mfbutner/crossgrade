"""Transforms that any platform's chain can use."""

import math
from dataclasses import replace

from crossgrade.errors import CrossgradeError, is_number
from crossgrade.projection.models import DataModel, PointsModel


class sum_weighted:
    """Set `total_score` to the sum of each test's score times its weight."""

    def __call__[T: DataModel](self, model: T) -> T:
        total = math.fsum(test.score * test.weight for test in model.tests)
        return replace(model, total_score=total)


class denominate:
    """Convert the total and every test to points, out of `max_points`."""

    def __init__(self, max_points: float) -> None:
        if not (is_number(max_points) and 0 < max_points < math.inf):
            raise CrossgradeError(
                f"max_points must be a positive number, not {max_points!r}."
            )
        self._max_points = max_points

    def __call__[T: PointsModel](self, model: T) -> T:
        if model.total_score is None:
            raise CrossgradeError(
                "denominate() needs total_score. Put a step that sets it, such as "
                "sum_weighted(), earlier in the chain."
            )
        return replace(
            model,
            total_score_in_points=model.total_score * self._max_points,
            max_points=self._max_points,
            tests=tuple(
                replace(
                    test,
                    points=test.score * test.weight * self._max_points,
                    max_points=test.weight * self._max_points,
                )
                for test in model.tests
            ),
        )
