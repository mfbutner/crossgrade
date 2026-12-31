"""`self.cur_test`: what a running test says about its own result."""

from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING, Any, Never

from crossgrade.errors import CrossgradeError, is_number

_ROUNDING_ERROR = 1e-9


@dataclass
class CurrentTest:
    """Assigning anything other than these fields raises an error (ADR 0008)."""

    # With init=False, neither is an instance attribute until the test assigns it.
    score: float = field(default=0.0, init=False)
    """The fraction of the test's weight that was earned, from 0.0 to 1.0.

    Once set, it stands even if the test then fails. If it is never set, a test that
    passes earns 1.0 and one that fails earns 0.0.
    """
    message: str = field(default="", init=False)
    """Plain text for the student, shown whether or not the test passes."""

    # Pyright must not see this, or it stops reporting misspelled names.
    if not TYPE_CHECKING:
        def __setattr__(self, name: str, value: object) -> None:
            if name == "score":
                value = _checked_score(value)
            elif name == "message":
                if not isinstance(value, str):
                    raise CrossgradeError(
                        f"self.cur_test.message must be text, not {value!r}."
                    )
            else:
                names = " and ".join(each.name for each in fields(self))
                raise CrossgradeError(
                    f"self.cur_test has no {name!r}. A test can set only {names}."
                )
            super().__setattr__(name, value)


def score_set_by(test: CurrentTest) -> float | None:
    """The score, or `None` if the test never set one. It may have set 0.0."""
    return test.score if "score" in vars(test) else None


def _checked_score(value: object) -> float:
    if not (is_number(value) and -_ROUNDING_ERROR <= value <= 1 + _ROUNDING_ERROR):
        raise CrossgradeError(
            "self.cur_test.score must be a fraction of the test's weight, from 0.0 to 1.0, "
            f"not {value!r}."
        )
    for end in (0.0, 1.0):
        if abs(value - end) <= _ROUNDING_ERROR:
            return end
    return float(value)


class CurrentTestSlot:
    """Reads the running test's object, from the test or its class.

    Only one test runs at a time, so they can all share this.
    """

    def __init__(self) -> None:
        self._value: CurrentTest | None = None

    def start(self) -> None:
        self._value = CurrentTest()

    def finish(self) -> CurrentTest:
        value = self.__get__(None)
        self._value = None
        return value

    def __get__(self, instance: object, owner: type | None = None) -> CurrentTest:
        if self._value is None:
            raise CrossgradeError(
                "self.cur_test can be used only while a test is running, from its setUp to "
                "its last cleanup. It doesn't exist in setUpClass or tearDownClass."
            )
        return self._value

    def __set__(self, instance: Any, value: Never) -> None:
        raise CrossgradeError(
            "self.cur_test can't be replaced. Set self.cur_test.score or "
            "self.cur_test.message."
        )


running_test = CurrentTestSlot()
