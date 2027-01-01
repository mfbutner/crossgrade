"""Transforms that any platform's chain can use."""

import math
import time
from dataclasses import replace

from crossgrade.diffs import compute_diff
from crossgrade.errors import CrossgradeError, is_number
from crossgrade.projection.models import DataModel, PointsModel
from crossgrade.result import Diff, ProgramRun, Status

_NO_TIME = (
    "The differences aren't shown, because finding them would have taken too long. This "
    "doesn't affect your score."
)
NO_ROOM = (
    "The differences aren't shown, because all the comparisons together are too long. This "
    "doesn't affect your score."
)

MAX_DIFF_SIZE = 60_000
"""The most lines and pieces in all of a run's diffs together. The PrairieLearn element shows no
more than this on a page. Without a limit, short words can make a diff 25 times larger than the
output, and writing the results can then take minutes."""
_SMALLEST_DIFF = 100
"""With less room than this, a diff would show too little to be useful."""

_SHORTEST_TIME = 0.05
"""With less of the total time left than this, in seconds, another diff isn't started."""


class sum_weighted:
    """Set `total_score` to the sum of each test's score times its weight."""

    def __call__[T: DataModel](self, model: T) -> T:
        total = math.fsum(test.score * test.weight for test in model.tests)
        return replace(model, total_score=total)


class denominate:
    """Convert the total and every test to points, out of `max_points`."""

    def __init__(self, max_points: float) -> None:
        _check_positive("max_points", max_points)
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


class add_diffs:
    """Find where the output differs for every diff that a test shows.

    `diff_seconds` limits each diff, and `total_diff_seconds` all of them together. A diff
    that runs out of time highlights too much, and one that can't start has only a note.
    Failed tests go first, so that a diff on a passed test can't use up what they need.
    """

    def __init__(self, *, diff_seconds: float = 2, total_diff_seconds: float = 10) -> None:
        _check_positive("diff_seconds", diff_seconds)
        _check_positive("total_diff_seconds", total_diff_seconds)
        self._diff_seconds = diff_seconds
        self._total_seconds = total_diff_seconds

    def __call__[T: DataModel](self, model: T) -> T:
        deadline = time.monotonic() + self._total_seconds
        size_left = MAX_DIFF_SIZE

        def with_diff(run: ProgramRun) -> ProgramRun:
            nonlocal size_left
            expected = run.expected
            if expected is None:
                return run
            time_left = deadline - time.monotonic()
            seconds = min(self._diff_seconds, time_left)
            if expected.comparison is None or size_left < _SMALLEST_DIFF:
                diff = Diff(note=NO_ROOM)
            elif time_left < min(self._diff_seconds, _SHORTEST_TIME):
                diff = Diff(note=_NO_TIME)
            else:
                diff = compute_diff(expected.comparison, seconds=seconds, max_size=size_left)
                size_left -= diff.size
            return replace(run, expected=replace(expected, diff=diff))

        tests = [*model.tests]
        for i in sorted(range(len(tests)), key=lambda i: tests[i].status is not Status.FAILED):
            tests[i] = replace(
                tests[i], class_programs=tuple(map(with_diff, tests[i].class_programs)),
                own_programs=tuple(map(with_diff, tests[i].own_programs)),
            )
        return replace(model, tests=tuple(tests))


def _check_positive(name: str, value: object) -> None:
    if not (is_number(value) and 0 < value < math.inf):
        raise CrossgradeError(f"{name} must be a positive number, not {value!r}.")
