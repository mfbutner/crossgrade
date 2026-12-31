"""What people are told about a run that couldn't be graded."""

from collections.abc import Iterable
from dataclasses import dataclass

from crossgrade.errors import StudentProgramError
from crossgrade.result import (
    Diff,
    Failure,
    Fault,
    ProgramRun,
    Status,
    TestCaseResult,
    UngradableReason,
)

_EXPECTED_IS_HIDDEN = "Your instructor has hidden the expected output."
_NO_GRADE = "No grade was produced. Any 0 shown here is not a grade."


def student_message(reason: UngradableReason) -> str:
    if reason.fault is not Fault.SUBMISSION:
        return (
            "Your submission could not be graded because of a problem with the "
            f"autograder. This was not caused by your submission. {_NO_GRADE}\n\n"
            "Please contact your instructor."
        )
    because = "" if reason.fault_declared else " because of an error in your code"
    return (
        f"Your submission could not be graded{because}. {_NO_GRADE}\n\n"
        f"{submission_problem(reason)}"
    )


def submission_problem(reason: UngradableReason) -> str:
    """What a student has to fix after a submission fault."""
    if reason.fault_declared:
        return f"{reason.message}\n\nPlease fix this and resubmit."
    problem = _exception_text(reason.error_type, reason.message)
    if reason.program is not None:
        problem += "\n\n" + describe_programs([reason.program], already_shown=reason.message)
    return (
        f"{problem}\n\n"
        "Please fix this and resubmit. If you believe your code is correct, contact your "
        "instructor."
    )


def instructor_summary(reason: UngradableReason) -> str:
    """Where a run stopped and whose fault it was, one fact per line."""
    summary = f"Fault: {reason.fault}\nPhase: {reason.phase}\nWhere: {reason.where}\n"
    if reason.fault is Fault.HARNESS:
        summary += (
            "This looks like a bug in Crossgrade. Please report it at "
            "https://github.com/mfbutner/crossgrade/issues.\n"
        )
    return summary


def instructor_report(reason: UngradableReason, tests_run: int) -> str:
    """Everything known about why a run stopped. It ignores `hide_details`."""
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


@dataclass(frozen=True, kw_only=True)
class Section:
    """Part of what is shown for a test: its message, or one student program."""

    parts: tuple[str, ...]
    """Each starts on its own line. One can be a whole output, with a label above it."""
    diff: Diff | None = None
    """Goes after `parts`. The reader may see all of it."""


def result_sections(test: TestCaseResult, *, for_instructor: bool = False) -> list[Section]:
    """What to show for a test, including how its student programs ran if it failed.

    The instructor's copy hides nothing, and has the whole traceback instead of the message.
    """
    failure = test.failure
    already_shown = ""
    if for_instructor:
        message = failure.traceback.removesuffix("\n") if failure is not None else ""
    else:
        message = result_message(test)
        already_shown = failure.message if failure is not None else ""
    sections = [Section(parts=(message,))] if message else []
    if test.status is Status.FAILED:
        sections += [
            Section(
                parts=tuple(_describe(run, already_shown, for_instructor)),
                diff=run.mismatch.diff
                if run.mismatch is not None and (for_instructor or not run.hides_expected)
                else None,
            )
            for run in test.programs
        ]
    return sections


def result_message(test: TestCaseResult) -> str:
    """The test's own message and why it failed, without the student programs it ran."""
    failure = _failure_message(test.failure) if test.failure is not None else ""
    return "\n\n".join(text for text in (test.message, failure) if text)


def _failure_message(failure: Failure) -> str:
    if failure.student_traceback:
        return f"{failure.student_traceback}{failure.exception_type}: {failure.message}"
    if failure.exception_type == "AssertionError":
        return failure.message or "An assertion failed."
    return _exception_text(failure.exception_type, failure.message)


def describe_programs(
    programs: Iterable[ProgramRun], *, already_shown: str = "", for_instructor: bool = False,
) -> str:
    """Describe each run. The instructor's copy hides nothing."""
    return "\n\n".join(
        "\n".join(_describe(program, already_shown, for_instructor)) for program in programs
    )


def _describe(run: ProgramRun, already_shown: str, for_instructor: bool) -> list[str]:
    title = "Compiling" if run.is_compile else "Student program"
    if run.when is not None:
        title += f", run {run.when}"
    lines = [f"--- {title} ---"]
    if run.hide_details and not for_instructor:
        lines += [f"How it ended: {run.ending}", "Your instructor has hidden the details."]
        if run.mismatch is not None:
            lines.append(_EXPECTED_IS_HIDDEN)
        return lines
    lines.append(f"Command: {run.command}")
    if run.directory is not None:
        lines.append(f"Directory: {run.directory}")
    if run.added_env:
        lines.append(f"Environment: {run.added_env}")
    lines.append(f"How it ended: {run.ending}")
    if for_instructor and run.instructor_note:
        lines.append(run.instructor_note)
    for name, text in (("stdin", run.stdin), ("stdout", run.stdout), ("stderr", run.stderr)):
        if not text:
            lines.append(f"{name}: (empty)")
        elif run.is_compile and text in already_shown:
            lines.append(f"{name}: (shown above)")
        else:
            lines.append(f"{name}:\n{text.removesuffix('\n')}")
    if run.mismatch is not None:
        expected = run.mismatch.expected
        if run.hides_expected and not for_instructor:
            lines.append(_EXPECTED_IS_HIDDEN)
        elif expected:
            lines.append(f"expected output:\n{expected.removesuffix('\n')}")
        else:
            lines.append("expected output: (empty)")
    return lines


# For one block of text in the results. What a class's setUpClass ran is repeated in each of
# its failed tests, so without a limit the file could grow to many megabytes.
MAX_TEXT = 20_000


def shorten(text: str, limit: int) -> str:
    """Keep both ends, since an error is usually at the end."""
    if len(text) <= limit:
        return text
    half = limit // 2
    left_out = f"{len(text) - 2 * half:,}"
    return f"{text[:half]}\n[... {left_out} characters left out ...]\n{text[len(text) - half:]}"


def _exception_text(name: str, message: str) -> str:
    # Its message is written for the student, so the class name would only confuse.
    return message if name == StudentProgramError.__name__ else f"{name}: {message}"
