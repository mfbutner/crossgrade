"""Gradescope's models, chains and emitter."""

from dataclasses import dataclass, replace
from typing import override

from crossgrade.emit import EmitModel, Emitter
from crossgrade.errors import CrossgradeError
from crossgrade.messages import (
    MAX_TEXT,
    describe_programs,
    failure_text,
    instructor_summary,
    shorten,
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
        explanation = _hidden_entry(
            "Why this run is ungradable", _instructor_report(reason, len(completed)),
        )
        return replace(
            model,
            tests=(explanation, *completed),
            total_score=0.0,
            total_score_in_points=0.0,
            output=student_message(reason),
        )


class tell_withheld_total:
    """Put the total score in the student's message if Gradescope is about to withhold it.

    Gradescope withholds it while any test is hidden, including the entries that
    `add_hidden_details` adds. Put this just before that step. It adds nothing if the
    course hid a test itself, because the total could then reveal that test's result.
    """

    def __call__[T: GradescopeModel](self, model: T) -> T:
        if not any(_has_hidden_details(test) for test in model.tests) or any(
            test.visibility != VISIBLE for test in model.tests
        ):
            return model
        earned = _points(model.total_score_in_points, "total_score_in_points")
        possible = _points(
            sum(_required(test.max_points, "max_points") for test in model.tests), "max_points",
        )
        message = (
            f"Autograder score: {_plain(earned)} / {_plain(possible)}. "
            'Gradescope shows "-" for this until grades are published.'
        )
        return replace(
            model, output=f"{message}\n\n{model.output}" if model.output else message,
        )


class add_hidden_details:
    """After each failed test that hid details from the student, show them to the instructor.

    Put this last. A later step that made every test visible would show students the
    details, and `gradescope_ungradable` would count the added entries as tests.
    """

    def __call__[T: GradescopeModel](self, model: T) -> T:
        tests: list[GradescopeTestResult] = []
        for test in model.tests:
            tests.append(test)
            if test.failure is not None and _has_hidden_details(test):
                programs = describe_programs(test.programs, for_instructor=True)
                tests.append(_hidden_entry(
                    f"{test.name} (hidden from students)",
                    f"{test.failure.traceback}\n{programs}",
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
            | tell_withheld_total() | add_hidden_details()
        ),
        ungradable=start(GradescopeModel) | gradescope_ungradable() | add_hidden_details(),
    )


class GradescopeEmitter(Emitter[GradescopeModel, GSResults]):
    @override
    def reshape(self, model: GradescopeModel) -> GSResults:
        _required(model.total_score, "total_score")
        return GSResults(
            score=_points(model.total_score_in_points, "total_score_in_points"),
            output=shorten(model.output, MAX_TEXT),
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
                    output=shorten(
                        failure_text(test.failure, test.programs)
                        if test.output is None else test.output,
                        MAX_TEXT,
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


def _hidden_entry(name: str, output: str) -> GradescopeTestResult:
    """An entry worth nothing that only the instructor sees."""
    return GradescopeTestResult(
        name=name,
        weight=0.0,
        score=0.0,
        status=Status.FAILED,
        points=0.0,
        max_points=0.0,
        visibility=HIDDEN,
        output=output,
    )


def _has_hidden_details(test: GradescopeTestResult) -> bool:
    """Whether the test failed and its student isn't told everything about why."""
    return test.failure is not None and any(run.hide_details for run in test.programs)


def _plain(points: float) -> str:
    return str(points).removesuffix(".0")


def _instructor_report(reason: UngradableReason, tests_run: int) -> str:
    programs = describe_programs(
        reason.programs_leading_to_it, already_shown=reason.message, for_instructor=True,
    )
    earlier = (
        f"The test had already failed:\n{reason.earlier_failure.traceback}\n"
        if reason.earlier_failure is not None else ""
    )
    return (
        f"{instructor_summary(reason)}"
        f"Tests that ran: {tests_run}\n\n"
        f"{reason.error_type}: {reason.message}\n\n"
        f"{reason.traceback}\n{earlier}{programs}"
    )
