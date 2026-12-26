"""What each test is worth, as a fraction of the submission (ADR 0006)."""

import math
from collections.abc import Callable, Sequence
from typing import Any

from crossgrade.collector import method_name
from crossgrade.errors import CrossgradeError, is_number
from crossgrade.testcase import CrossgradeTestCase

TOLERANCE = 1e-9
_ATTRIBUTE = "__crossgrade_weight__"


class weight:
    """Declare the fraction of the grade, from 0.0 to 1.0, that a test is worth."""

    def __init__(self, fraction: float) -> None:
        if not (is_number(fraction) and 0.0 <= fraction <= 1.0):
            raise CrossgradeError(
                f"@weight({fraction!r}) is not valid. A weight is a fraction of the grade "
                "from 0.0 to 1.0, not a number of points. For a test worth 20% of the "
                "grade, write @weight(0.2)."
            )
        self._fraction = float(fraction)

    def __call__[F: Callable[..., Any]](self, test: F) -> F:
        if isinstance(test, type):
            raise CrossgradeError(
                f"@weight can't be applied to the class {test.__name__}. "
                "Apply it to each test method."
            )
        setattr(test, _ATTRIBUTE, self._fraction)
        return test


def resolve_weights(tests: Sequence[CrossgradeTestCase]) -> dict[str, float]:
    """Give every test its weight, keyed by test id, or raise if they don't add up."""
    if not tests:
        raise CrossgradeError(
            "The suite has no tests. Crossgrade looks for test*.py files in "
            "platforms/common/tests and in the active platform's tests directory."
        )
    declared: dict[str, float] = {}
    undeclared: list[str] = []
    for test in tests:
        method = getattr(test, method_name(test))
        if test.id() in declared or test.id() in undeclared:
            raise CrossgradeError(
                f"{test.id()} was collected more than once, so its weight would count more "
                "than once. This happens when a test file imports a test class from another "
                "file. Import the module instead, and write module.ClassName."
            )
        fraction: float | None = getattr(method, _ATTRIBUTE, None)
        if fraction is None:
            undeclared.append(test.id())
        else:
            declared[test.id()] = fraction

    total = math.fsum(declared.values())
    remainder = 1.0 - total
    if remainder < -TOLERANCE:
        raise CrossgradeError(
            f"The declared weights total {total:.10g}, which is more than 1.0:\n"
            + _listing(declared)
        )
    if undeclared:
        if remainder <= TOLERANCE:
            raise CrossgradeError(
                "The declared weights already total 1.0, so these tests would be worth "
                "nothing. Lower the other weights, or give these @weight(0.0):\n"
                + "\n".join(f"  {name}" for name in undeclared)
            )
        return declared | dict.fromkeys(undeclared, remainder / len(undeclared))
    if remainder > TOLERANCE:
        raise CrossgradeError(
            f"The declared weights total {total:.10g}, which is less than 1.0, and there "
            "is no test without a weight to take the rest:\n" + _listing(declared)
        )
    return declared


def _listing(weights: dict[str, float]) -> str:
    return "\n".join(f"  {fraction:<6g} {name}" for name, fraction in weights.items())
