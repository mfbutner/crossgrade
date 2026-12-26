"""Run an instructor's tests against a submission and report to the platform."""

from crossgrade.errors import (
    CrossgradeError,
    StudentProgramError,
    UngradableError,
    UngradableInstructorError,
    UngradableSubmissionError,
)
from crossgrade.platforms import GENERIC, GRADESCOPE, PRAIRIELEARN
from crossgrade.result import ProgramResult
from crossgrade.targets.gradescope import gradescope_standard
from crossgrade.testcase import CrossgradeTestCase
from crossgrade.weighting import weight

__all__ = [
    "GENERIC",
    "GRADESCOPE",
    "PRAIRIELEARN",
    "CrossgradeError",
    "CrossgradeTestCase",
    "ProgramResult",
    "StudentProgramError",
    "UngradableError",
    "UngradableInstructorError",
    "UngradableSubmissionError",
    "gradescope_standard",
    "weight",
]
