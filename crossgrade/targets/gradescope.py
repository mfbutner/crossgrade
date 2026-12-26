"""Gradescope's models, chains and emitter."""

from dataclasses import dataclass, replace
from typing import override

from crossgrade.emit import EmitModel, Emitter
from crossgrade.errors import CrossgradeError
from crossgrade.log import HARNESS_BUG
from crossgrade.messages import student_message
from crossgrade.projection.common import denominate, sum_weighted
from crossgrade.projection.models import PointsModel, TestResultWithPoints
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.projection.transform import start
from crossgrade.result import Failure, Fault, Status, UngradableReason

VISIBLE = "visible"
HIDDEN = "hidden"


@dataclass(frozen=True, kw_only=True)
class GradescopeTestResult(TestResultWithPoints):
    visibility: str = VISIBLE
    output: str | None = None
    """Replaces the text normally built from `failure`."""


@dataclass(frozen=True, kw_only=True)
class GradescopeModel(PointsModel):
    tests: tuple[GradescopeTestResult, ...] = ()
    output: str = ""


@dataclass(frozen=True, kw_only=True)
class GSTest:
    name: str
    score: float
    max_score: float
    status: str
    visibility: str
    output: str


@dataclass(frozen=True, kw_only=True)
class GSResults(EmitModel):
    """Gradescope's results.json. Both kinds of score are in points."""

    score: float
    output: str
    visibility: str
    stdout_visibility: str
    tests: list[GSTest]


class gradescope_ungradable:
    """Zero and hide every test, and explain the problem to the student and instructor."""

    def __call__[T: GradescopeModel](self, model: T) -> T:
        reason = model.ungradable_reason
        if reason is None:
            raise CrossgradeError("The ungradable chain was given a gradable run.")
        completed = tuple(
            replace(test, points=0.0, max_points=0.0, visibility=HIDDEN)
            for test in model.tests
        )
        explanation = GradescopeTestResult(
            name="Why this run is ungradable",
            weight=0.0,
            score=0.0,
            status=Status.FAILED,
            points=0.0,
            max_points=0.0,
            visibility=HIDDEN,
            output=_instructor_report(reason, len(completed)),
        )
        return replace(
            model,
            tests=(explanation, *completed),
            total_score=0.0,
            total_score_in_points=0.0,
            output=student_message(reason),
        )


def gradescope_standard(*, max_points: float) -> ProjectionSet[GradescopeModel]:
    """The usual Gradescope chains.

    `max_points` must match the points set on the Gradescope assignment. Nothing
    can check this, and a mismatch gives every student a wrong grade.
    """
    return ProjectionSet(
        normal=start(GradescopeModel) | sum_weighted() | denominate(max_points),
        ungradable=start(GradescopeModel) | gradescope_ungradable(),
    )


class GradescopeEmitter(Emitter[GradescopeModel, GSResults]):
    @override
    def reshape(self, model: GradescopeModel) -> GSResults:
        _required(model.total_score, "total_score")
        return GSResults(
            score=_points(model.total_score_in_points, "total_score_in_points"),
            output=model.output,
            visibility=VISIBLE,
            # Stdout has full tracebacks, which can show the tests' source.
            stdout_visibility=HIDDEN,
            tests=[
                GSTest(
                    name=test.name,
                    score=_points(test.points, f"points on {test.name}"),
                    max_score=_points(test.max_points, f"max_points on {test.name}"),
                    status=test.status,
                    visibility=test.visibility,
                    output=_failure_text(test.failure) if test.output is None else test.output,
                )
                for test in model.tests
            ],
        )


def _required(value: float | None, name: str) -> float:
    if value is None:
        raise CrossgradeError(
            f"The projection chain never set {name}. The usual chain includes "
            "sum_weighted() and denominate(max_points)."
        )
    return value


def _points(value: float | None, name: str) -> float:
    return round(_required(value, name), 2)


def _failure_text(failure: Failure | None) -> str:
    if failure is None:
        return ""
    if failure.exception_type == "AssertionError" and not failure.student_traceback:
        return failure.message or "An assertion failed."
    return f"{failure.student_traceback}{failure.exception_type}: {failure.message}"


def _instructor_report(reason: UngradableReason, tests_run: int) -> str:
    bug = f"{HARNESS_BUG}\n" if reason.fault is Fault.HARNESS else ""
    return (
        f"Fault: {reason.fault}\n"
        f"Phase: {reason.phase}\n"
        f"Where: {reason.where}\n"
        f"Tests that ran: {tests_run}\n"
        f"{bug}\n"
        f"{reason.error_type}: {reason.message}\n\n"
        f"{reason.traceback}"
    )
