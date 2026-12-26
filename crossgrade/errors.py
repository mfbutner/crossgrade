"""The errors the harness raises, and the signals an instructor raises."""


class CrossgradeError(Exception):
    """The harness found a mistake in how a course uses it."""


def is_number(value: object) -> bool:
    """Check a course's argument at runtime, since a course may not be type checked."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class UngradableError(Exception):
    """Stop the run without producing a grade. Raise one of the subclasses."""


class UngradableSubmissionError(UngradableError):
    """The submission can't be graded, for example because it doesn't compile.

    The student sees the message, so it should say what to fix.
    """


class UngradableInstructorError(UngradableError):
    """The course's own code or environment is broken. The student isn't blamed."""
