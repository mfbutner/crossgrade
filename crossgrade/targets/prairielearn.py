"""PrairieLearn's models, chains and emitter."""

import math
import shlex
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import override

from crossgrade.emit import Emitter
from crossgrade.errors import CrossgradeError, is_number
from crossgrade.messages import (
    MAX_TEXT,
    instructor_report,
    result_message,
    shorten,
    submission_problem,
)
from crossgrade.projection.common import add_diffs, denominate, sum_weighted
from crossgrade.projection.models import PointsModel, TestResultWithPoints
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.projection.transform import start
from crossgrade.result import DiffLine, Fault, ProgramRun, Status, UngradableReason
from crossgrade.targets.prairielearn_results import (
    Hidden,
    PLDiff,
    PLDiffLine,
    PLProgramRun,
    PLResults,
    PLTest,
    to_bytes,
)

_ROUNDING_ERROR = 1e-9


@dataclass(frozen=True, kw_only=True)
class PrairieLearnModel(PointsModel):
    """The points are only for display, and can be left as `None`."""


def prairielearn_standard(
    *, max_points: float | None = None, diff_seconds: float = 2, total_diff_seconds: float = 10,
) -> ProjectionSet[PrairieLearnModel]:
    """The usual PrairieLearn chains.

    `max_points` shows students points as well as a percentage. It never changes the grade.
    `diff_seconds` limits the time spent on each diff, and `total_diff_seconds` on all of them.
    """
    normal = (
        start(PrairieLearnModel) | sum_weighted()
        | add_diffs(diff_seconds=diff_seconds, total_diff_seconds=total_diff_seconds)
    )
    return ProjectionSet(
        normal=normal if max_points is None else normal | denominate(max_points),
        ungradable=start(PrairieLearnModel),
    )


class PrairieLearnEmitter(Emitter[PrairieLearnModel, PLResults]):
    @override
    def reshape(self, model: PrairieLearnModel) -> PLResults:
        _check_numbers(model)
        reason = model.ungradable_reason
        tests = tuple(_tests_and_groups(model.tests, graded=reason is None))
        if reason is not None:
            return PLResults(
                gradable=False,
                at_fault=_at_fault(reason.fault),
                message=shorten(_student_message(reason), MAX_TEXT),
                traceback=shorten(instructor_report(reason, len(model.tests)), MAX_TEXT),
                tests=tests,
            )
        return PLResults(
            score=_score(model.total_score),
            points=model.total_score_in_points,
            max_points=model.max_points,
            tests=tests,
        )

    @override
    def serialize(self, results: PLResults) -> bytes:
        return to_bytes(results)


def _check_numbers(model: PrairieLearnModel) -> None:
    """A course's own transform can set these to anything."""
    numbers: list[tuple[str, object]] = [
        ("total_score_in_points", model.total_score_in_points),
        ("max_points", model.max_points),
    ]
    for test in model.tests:
        numbers += [
            (f"score on {test.name}", test.score), (f"weight on {test.name}", test.weight),
            (f"points on {test.name}", test.points),
            (f"max_points on {test.name}", test.max_points),
        ]
    for name, value in numbers:
        if value is not None and not (is_number(value) and math.isfinite(value)):
            raise CrossgradeError(
                f"The projection chain set {name} to {value!r}, which isn't a finite number."
            )


def _score(total: float | None) -> float:
    """PrairieLearn refuses a score that is even slightly over 1."""
    if total is None:
        raise CrossgradeError(
            "The projection chain never set total_score. The usual chain includes "
            "sum_weighted()."
        )
    if not (is_number(total) and -_ROUNDING_ERROR <= total <= 1 + _ROUNDING_ERROR):
        raise CrossgradeError(
            f"The projection chain set total_score to {total!r}. PrairieLearn needs a "
            "fraction from 0.0 to 1.0."
        )
    # Some assessments give credit only for exactly 1.
    if math.isclose(total, 1, abs_tol=_ROUNDING_ERROR):
        return 1.0
    return max(total, 0.0)


def _at_fault(fault: Fault) -> str:
    return "grader" if fault is Fault.HARNESS else str(fault)


def _student_message(reason: UngradableReason) -> str:
    """The element adds that nothing was graded, and who to contact."""
    if reason.fault is Fault.SUBMISSION:
        return submission_problem(reason)
    return "The autograder stopped before it could grade your submission."


def _tests_and_groups(
    tests: Iterable[TestResultWithPoints], *, graded: bool,
) -> Iterable[PLTest]:
    """Group the tests of each class that ran a student program for all of them."""
    together: dict[object, list[TestResultWithPoints]] = {}
    for number, test in enumerate(tests):
        # Each test can expect something different of the same output.
        shared = tuple(replace(run, expected=None) for run in test.class_programs)
        key = (test.test_class, shared) if shared else number
        together.setdefault(key, []).append(test)
    for members in together.values():
        if members[0].class_programs:
            yield _group(members, graded=graded)
        else:
            yield _test(members[0], graded=graded)


def _group(tests: list[TestResultWithPoints], *, graded: bool) -> PLTest:
    failed = any(test.status is Status.FAILED for test in tests)
    # Every test has the same ones, but each test shows only some if it passed.
    shown = [runs[0] for runs in zip(*(test.class_programs for test in tests), strict=True)
             if any(test.shows(run) for test, run in zip(tests, runs, strict=True))]
    weight = math.fsum(test.weight for test in tests)
    earned = math.fsum(test.weight * test.score for test in tests)
    return PLTest(
        name=tests[0].test_class.rpartition(".")[2],
        status=Status.FAILED if failed else Status.PASSED,
        score=earned / weight if graded and weight else None,
        points=_sum(test.points for test in tests),
        max_points=_sum(test.max_points for test in tests),
        program_runs=tuple(_program_run(replace(run, expected=None), "") for run in shown) or None,
        tests=tuple(_test(test, graded=graded) for test in tests),
    )


def _sum(points: Iterable[float | None]) -> float | None:
    known = [each for each in points if each is not None]
    return math.fsum(known) if known else None


def _test(test: TestResultWithPoints, *, graded: bool) -> PLTest:
    already_shown = test.failure.message if test.failure is not None else ""
    return PLTest(
        name=test.name,
        status=test.status,
        score=test.score if graded else None,
        points=test.points,
        max_points=test.max_points,
        message=shorten(result_message(test), MAX_TEXT) or None,
        program_runs=(
            (*(_comparison(run) for run in test.class_programs if run.expected is not None),
             *(_program_run(run, already_shown) for run in test.own_programs if test.shows(run)))
            or None
        ),
    )


def _program_run(run: ProgramRun, already_shown: str) -> PLProgramRun:
    def text(value: str) -> str | Hidden:
        return Hidden(value=value) if run.hide_details else value

    def output(value: str) -> str | Hidden | None:
        # The message of a failed compile is the compiler's output.
        return None if run.is_compile and value and value in already_shown else text(value)

    return PLProgramRun(
        command=text(_command(run)),
        stdin=text(run.stdin),
        stdout=output(run.stdout),
        stderr=output(run.stderr),
        explanation=run.ending,
        expected_output=_expected_output(run),
        diff=_diff(run),
    )


def _comparison(run: ProgramRun) -> PLProgramRun:
    """What a test expected of a run that its group already shows."""
    command = _command(run)
    return PLProgramRun(
        command=Hidden(value=command) if run.hide_details else command,
        expected_output=_expected_output(run),
        diff=_diff(run),
    )


def _expected_output(run: ProgramRun) -> str | Hidden | None:
    if run.expected is None:
        return None
    expected = run.expected.text
    return Hidden(value=expected) if run.hides_expected else expected


def _diff(run: ProgramRun) -> PLDiff | None:
    if run.expected is None or run.expected.diff is None:
        return None
    diff = run.expected.diff
    return PLDiff(
        hidden=run.hides_expected or None,
        approximate=diff.approximate or None,
        note=diff.note or None,
        lines=tuple(
            {"expected": _diff_line(row.expected, "removed"),
             "actual": _diff_line(row.actual, "added")}
            for row in diff.rows
        ),
    )


def _diff_line(line: DiffLine | None, change: str) -> PLDiffLine | None:
    if line is None:
        return None
    return {
        "number": line.number,
        "pieces": [{change: piece.text} if piece.differs else piece.text
                   for piece in line.pieces],
    }


def _command(run: ProgramRun) -> str:
    """The command, as a student could paste it into a shell in their submission."""
    command = run.command
    if run.added_env:
        # In front of a shell command, the variables would apply only to its first part.
        command = (
            f"export {run.added_env} && {command}" if run.shell else f"{run.added_env} {command}"
        )
    if run.directory is not None:
        command = f"cd {shlex.quote(run.directory)} && {command}"
    return command
