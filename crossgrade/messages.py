"""What people are told about a run that couldn't be graded."""

from collections.abc import Iterable

from crossgrade.errors import StudentProgramError
from crossgrade.result import Failure, Fault, ProgramRun, UngradableReason

_NO_GRADE = "No grade was produced. Any 0 shown here is not a grade."


def student_message(reason: UngradableReason) -> str:
    if reason.fault is not Fault.SUBMISSION:
        return (
            "Your submission could not be graded because of a problem with the "
            f"autograder. This was not caused by your submission. {_NO_GRADE}\n\n"
            "Please contact your instructor."
        )
    if reason.fault_declared:
        return (
            f"Your submission could not be graded. {_NO_GRADE}\n\n"
            f"{reason.message}\n\nPlease fix this and resubmit."
        )
    problem = _exception_text(reason.error_type, reason.message)
    if reason.program is not None:
        problem += "\n\n" + describe_programs([reason.program], already_shown=reason.message)
    return (
        f"Your submission could not be graded because of an error in your code. {_NO_GRADE}"
        f"\n\n{problem}\n\n"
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


def failure_text(failure: Failure | None, programs: Iterable[ProgramRun]) -> str:
    """What the student sees on a test: why it failed and how their programs ran."""
    if failure is None:
        return ""
    if failure.student_traceback:
        text = f"{failure.student_traceback}{failure.exception_type}: {failure.message}"
    elif failure.exception_type == "AssertionError":
        text = failure.message or "An assertion failed."
    else:
        text = _exception_text(failure.exception_type, failure.message)
    described = describe_programs(programs, already_shown=failure.message)
    return f"{text}\n\n{described}" if described else text


def describe_programs(
    programs: Iterable[ProgramRun], *, already_shown: str = "", for_instructor: bool = False,
) -> str:
    """Describe each run. The instructor's copy ignores `hide_details`."""
    return "\n\n".join(
        _describe(program, already_shown, for_instructor) for program in programs
    )


def _describe(run: ProgramRun, already_shown: str, for_instructor: bool) -> str:
    title = "Compiling" if run.is_compile else "Student program"
    if run.before_tests:
        title += ", run before the tests"
    lines = [f"--- {title} ---"]
    if run.hide_details and not for_instructor:
        lines += [f"How it ended: {run.ending}", "Your instructor has hidden the details."]
        return "\n".join(lines)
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
    return "\n".join(lines)


def _exception_text(name: str, message: str) -> str:
    # Its message is written for the student, so the class name would only confuse.
    return message if name == StudentProgramError.__name__ else f"{name}: {message}"
