"""Gradescope's models, chains and emitter."""

from dataclasses import dataclass, replace
from typing import override

from crossgrade.emit import EmitModel, Emitter
from crossgrade.errors import CrossgradeError
from crossgrade.messages import (
    describe_programs,
    failure_text,
    instructor_summary,
    student_message,
)
from crossgrade.projection.common import denominate, sum_weighted
from crossgrade.projection.models import PointsModel, TestResultWithPoints
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.projection.transform import start
from crossgrade.result import Status, UngradableReason

VISIBLE = "visible"
HIDDEN = "hidden"


@dataclass(frozen=True, kw_only=True)
class GradescopeTestResult(TestResultWithPoints):
    visibility: str = VISIBLE
    output: str | None = None
    """Replaces the text normally built from `failure` and `programs`."""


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


class add_hidden_details:
    """After each failed test that hid details from the student, show them to the instructor.

    The added entry is hidden and worth nothing. Put this after the steps that set points.
    """

    def __call__[T: GradescopeModel](self, model: T) -> T:
        tests: list[GradescopeTestResult] = []
        for test in model.tests:
            tests.append(test)
            if test.failure is not None and any(run.hide_details for run in test.programs):
                programs = describe_programs(test.programs, for_instructor=True)
                tests.append(GradescopeTestResult(
                    name=f"{test.name} (hidden from students)",
                    weight=0.0,
                    score=0.0,
                    status=Status.FAILED,
                    points=0.0,
                    max_points=0.0,
                    visibility=HIDDEN,
                    output=f"{test.failure.traceback}\n{programs}",
                ))
        return replace(model, tests=tuple(tests))


def gradescope_standard(*, max_points: float) -> ProjectionSet[GradescopeModel]:
    """The usual Gradescope chains.

    `max_points` must match the points set on the Gradescope assignment. Nothing
    can check this, and a mismatch gives every student a wrong grade.
    """
    return ProjectionSet(
        normal=(
            start(GradescopeModel) | sum_weighted() | denominate(max_points)
            | add_hidden_details()
        ),
        ungradable=start(GradescopeModel) | gradescope_ungradable() | add_hidden_details(),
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
                    output=(
                        failure_text(test.failure, test.programs)
                        if test.output is None else test.output
                    ),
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


def _instructor_report(reason: UngradableReason, tests_run: int) -> str:
    programs = describe_programs(
        reason.programs, already_shown=reason.message, for_instructor=True,
    )
    return (
        f"{instructor_summary(reason)}"
        f"Tests that ran: {tests_run}\n\n"
        f"{reason.error_type}: {reason.message}\n\n"
        f"{reason.traceback}\n{programs}"
    )
