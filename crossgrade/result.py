"""What happened in a run, before any totalling."""

from dataclasses import dataclass
from enum import StrEnum


class Status(StrEnum):
    PASSED = "passed"
    FAILED = "failed"


class Fault(StrEnum):
    SUBMISSION = "submission"
    INSTRUCTOR = "instructor"
    HARNESS = "harness"


@dataclass(frozen=True, kw_only=True)
class Failure:
    """Why a test failed, holding only what the student may see."""

    exception_type: str
    message: str
    student_traceback: str
    """The traceback lines from the student's own files. Empty if there are none."""


@dataclass(frozen=True, kw_only=True)
class TestCaseResult:
    name: str
    weight: float
    score: float
    """The fraction of this test's weight that was earned."""
    status: Status
    failure: Failure | None = None


@dataclass(frozen=True, kw_only=True)
class UngradableReason:
    """Why a run stopped without a grade."""

    fault: Fault
    fault_declared: bool
    """Whether an instructor stated the fault, as opposed to the harness inferring it."""
    phase: str
    where: str
    error_type: str
    message: str
    traceback: str


@dataclass(frozen=True, kw_only=True)
class RunResult:
    tests: tuple[TestCaseResult, ...] = ()
    """Every test that ran to completion, in execution order."""
    ungradable_reason: UngradableReason | None = None

    @property
    def gradable(self) -> bool:
        return self.ungradable_reason is None
