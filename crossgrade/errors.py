"""The errors the harness raises, and the signals an instructor raises."""

from crossgrade.result import ProgramResult, ProgramRun


class CrossgradeError(Exception):
    """The harness found a mistake in how a course uses it."""


def is_number(value: object) -> bool:
    """Check a course's argument at runtime, since a course may not be type checked."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_text(value: object) -> bool:
    return isinstance(value, str)


class UngradableError(Exception):
    """Stop the run without producing a grade. Raise one of the subclasses."""


class UngradableSubmissionError(UngradableError):
    """The submission can't be graded, for example because it doesn't compile.

    The student sees the message, so it should say what to fix.
    """


class UngradableInstructorError(UngradableError):
    """The course's own code or environment is broken. The student isn't blamed."""


class StudentProgramError(Exception):
    """A student program misbehaved, or the submission didn't compile.

    In a test body this fails the test. Anywhere else it stops the run as the
    submission's fault. A crash or a nonzero exit code doesn't raise it, because only
    the test knows whether that was expected.
    """

    def __init__(
        self, message: str, *, result: ProgramResult | None = None,
        run: ProgramRun | None = None,
    ) -> None:
        super().__init__(message)
        self.result = result
        """What happened up to that point, or `None` if nothing could be started."""
        self.run = run
