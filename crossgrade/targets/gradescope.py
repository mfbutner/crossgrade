"""Gradescope's models, chains and emitter."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import override

from crossgrade.emit import EmitModel, Emitter
from crossgrade.errors import CrossgradeError
from crossgrade.messages import (
    MAX_TEXT,
    instructor_report,
    result_blocks,
    shorten,
    student_message,
)
from crossgrade.projection.common import add_diffs, denominate, sum_weighted
from crossgrade.projection.models import PointsModel, TestResultWithPoints
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.projection.transform import start
from crossgrade.result import Failure, ProgramRun, Status
from crossgrade.targets.gradescope_html import MAX_ALL_DIFFS, write_blocks

VISIBLE = "visible"
HIDDEN = "hidden"


@dataclass(frozen=True, kw_only=True)
class GradescopeTestResult(TestResultWithPoints):
    visibility: str = VISIBLE
    output: str | None = None
    """Replaces the text normally built from `message`, `failure` and `programs`. It is
    always shown as plain text."""
    for_instructor: bool = False
    """Whether that text hides nothing. Only an entry students can't see may set this."""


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
    output_format: str


@dataclass(frozen=True, kw_only=True)
class GSResults(EmitModel):
    """Gradescope's results.json. Both kinds of score are in points."""

    score: float
    output: str
    output_format: str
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
            "Why this run is ungradable", output=instructor_report(reason, len(completed)),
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
    """After each test that hid details from the student, show them to the instructor.

    Put this last. A later step that made every test visible would show students the
    details, and `gradescope_ungradable` would count the added entries as tests.
    """

    def __call__[T: GradescopeModel](self, model: T) -> T:
        tests: list[GradescopeTestResult] = []
        for test in model.tests:
            tests.append(test)
            if _has_hidden_details(test):
                tests.append(_hidden_entry(
                    f"{test.name} (hidden from students)", status=test.status, failure=test.failure,
                    class_programs=test.class_programs, own_programs=test.own_programs,
                ))
        return replace(model, tests=tuple(tests))


def gradescope_standard(
    *, max_points: float, diff_seconds: float = 2, total_diff_seconds: float = 10,
) -> ProjectionSet[GradescopeModel]:
    """The usual Gradescope chains.

    `max_points` must match the points set on the Gradescope assignment. Nothing
    can check this, and a mismatch gives every student a wrong grade. `diff_seconds` limits
    the time spent on each diff, and `total_diff_seconds` on all of them.
    """
    return ProjectionSet(
        normal=(
            start(GradescopeModel) | sum_weighted() | denominate(max_points)
            | add_diffs(diff_seconds=diff_seconds, total_diff_seconds=total_diff_seconds)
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
            # Gradescope would otherwise read it as HTML, and it can have student output.
            output_format="text",
            visibility=VISIBLE,
            # Stdout has full tracebacks, which can show the tests' source.
            stdout_visibility=HIDDEN,
            tests=_tests(model.tests),
        )


def _tests(tests: Iterable[GradescopeTestResult]) -> list[GSTest]:
    written: list[GSTest] = []
    diff_room = MAX_ALL_DIFFS
    for test in tests:
        if test.output is None:
            output = write_blocks(
                result_blocks(test, for_instructor=test.for_instructor), diff_room=diff_room)
            text, output_format = output.text, output.format
            diff_room -= output.diff_size
        else:
            text, output_format = shorten(test.output, MAX_TEXT), "text"
        written.append(GSTest(
            name=test.name,
            score=_points(test.points, f"points on {test.name}"),
            max_score=_points(test.max_points, f"max_points on {test.name}"),
            status=test.status,
            visibility=test.visibility,
            output=text,
            output_format=output_format,
        ))
    return written


def _required(value: float | None, name: str) -> float:
    if value is None:
        raise CrossgradeError(
            f"The projection chain never set {name}. The usual chain includes "
            "sum_weighted() and denominate(max_points)."
        )
    return value


def _points(value: float | None, name: str) -> float:
    return round(_required(value, name), 2)


def _hidden_entry(
    name: str, *, output: str | None = None, status: Status = Status.FAILED,
    failure: Failure | None = None,
    class_programs: tuple[ProgramRun, ...] = (), own_programs: tuple[ProgramRun, ...] = (),
) -> GradescopeTestResult:
    """An entry worth nothing that only the instructor sees."""
    return GradescopeTestResult(
        name=name,
        test_class="",
        weight=0.0,
        score=0.0,
        status=status,
        points=0.0,
        max_points=0.0,
        visibility=HIDDEN,
        output=output,
        for_instructor=True,
        failure=failure,
        class_programs=class_programs,
        own_programs=own_programs,
    )


def _has_hidden_details(test: GradescopeTestResult) -> bool:
    """Whether the student isn't shown everything about a student program the test shows.

    Hiding a student program's details hides the expected output too.
    """
    return any(run.hides_expected for run in test.programs if test.shows(run))


def _plain(points: float) -> str:
    return str(points).removesuffix(".0")

