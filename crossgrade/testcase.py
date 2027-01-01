"""The base class for a course's tests."""

import sys
import unittest
from collections.abc import Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, override

from crossgrade.collector import Collector
from crossgrade.current_test import CurrentTestSlot, running_test
from crossgrade.errors import CrossgradeError
from crossgrade.isolation import Command, Request
from crossgrade.programs import MAX_OUTPUT, ProgramRunner
from crossgrade.result import ProgramResult

_NOT_LAUNCHED = (
    "This suite must be run by Crossgrade, not by `python -m unittest` or an editor's "
    "test button. From the directory containing platforms/, set "
    "CROSSGRADE_GRADESCOPE_ROOT to a directory that contains submission/, or "
    "CROSSGRADE_PRAIRIELEARN_ROOT to one that contains student/, then run "
    "`python -m crossgrade`."
)


class Attached[T]:
    """Reads something every test in a run shares, or explains why it isn't there."""

    def __init__(self, missing: str) -> None:
        self._value: T | None = None
        self._missing = missing

    def attach(self, value: T | str) -> None:
        """Text is the reason there is no value."""
        if isinstance(value, str):
            self._missing = value
        else:
            self._value = value

    def __get__(self, instance: object, owner: type | None = None) -> T:
        if self._value is None:
            raise CrossgradeError(self._missing)
        return self._value


_student_dir = Attached[Path](_NOT_LAUNCHED)
_programs = Attached[ProgramRunner](_NOT_LAUNCHED)


def attach(programs: ProgramRunner) -> None:
    """Give every test in this run the working copy and a way to run commands in it."""
    _student_dir.attach(programs.student_dir)
    _programs.attach(programs)


class CrossgradeTestCase(unittest.TestCase):
    student_dir = _student_dir
    """The absolute path of the working copy of the submission."""
    _programs = _programs
    cur_test: CurrentTestSlot = running_test
    """The running test's `score` and `message`, which it can set. Each test gets its own."""

    @classmethod
    def run_student_program(
        cls, command: Command, *, shell: bool = False, stdin: str | Path = "",
        timeout: float = 10, cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None, max_output: int = MAX_OUTPUT,
        hide_details: bool = False,
    ) -> ProgramResult:
        """Run a command as the student and return what it did, even if it crashed.

        `command` is a list, or a string that is split like a shell would. Wildcards,
        pipes and redirects need `shell=True`. A `Path` given as `stdin` must be
        absolute, and can be a file the student can't read. `cwd` is relative to the
        working copy. `env` adds to a small default environment. `max_output` is a
        number of bytes for each of stdout and stderr.

        If the test fails, the student sees all of this and the output, unless
        `hide_details` is true. Then they see only how it ended.

        Raises `StudentProgramError` if it runs too long, writes too much, isn't there,
        or leaves behind a named pipe, a link out of the working copy, or directories
        nested too deeply to check.
        """
        return cls._programs.run(
            Request(command=command, shell=shell, stdin=stdin, timeout=timeout, cwd=cwd,
                    env=env, max_output=max_output),
            hide_details=hide_details, is_compile=False,
        )

    @classmethod
    def compile_student_program(
        cls, command: Command, *, shell: bool = False, stdin: str | Path = "",
        timeout: float = 60, cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None, max_output: int = MAX_OUTPUT,
        hide_details: bool = False,
    ) -> ProgramResult:
        """Run any compiler as the student. The same as `run_student_program`, except
        that a nonzero exit code raises `StudentProgramError` with the compiler's output.

        The student always sees that output, even if `hide_details` is true.
        """
        return cls._programs.run(
            Request(command=command, shell=shell, stdin=stdin, timeout=timeout, cwd=cwd,
                    env=env, max_output=max_output),
            hide_details=hide_details, is_compile=True,
        )

    def assert_output(
        self, result: ProgramResult, expected: str, *, hide_expected: bool = False,
    ) -> None:
        """Fail the test unless a student program printed the expected words, in order.

        Only stdout is compared. Spacing and line breaks don't matter, and neither does the
        exit code. `result` is what `run_student_program` returned.

        If the output doesn't match, this also does what `add_diff` does.
        """
        if not self._programs.matches(result, expected):
            self.add_diff(result, expected, hide_expected=hide_expected)
            self.fail("Your program's output doesn't match the expected output.")

    def add_diff(
        self, result: ProgramResult, expected: str, *, hide_expected: bool = False,
        add_diff_even_if_test_passes: bool = False,
    ) -> None:
        """Show the student `expected`, and how their program's stdout differs from it.

        This never compares anything for the test, fails it or changes its score. The student
        sees the diff only if the test ends as failed, which includes a score below 1.0, or if
        `add_diff_even_if_test_passes` is true. They see neither `expected` nor the diff if
        `hide_expected` is true or the student program was run with `hide_details=True`.

        Calling this again for the same `result` replaces its diff. The diff highlights only
        words that differ, never spacing.
        """
        self._programs.add_diff(
            result, expected, hide_expected=hide_expected,
            even_if_test_passes=add_diff_even_if_test_passes,
        )

    @override
    def run(self, result: unittest.TestResult | None = None) -> unittest.TestResult | None:
        if result is None or isinstance(result, Collector):
            return super().run(result)
        result.startTest(self)
        try:
            raise CrossgradeError(_NOT_LAUNCHED)
        except CrossgradeError:
            result.addError(self, sys.exc_info())
        result.stopTest(self)
        result.stop()  # The other tests would only repeat the message.
        return result

    @override
    def subTest(self, msg: Any = None, **params: Any) -> AbstractContextManager[None]:
        # unittest reports a failing subtest through a separate callback, so
        # without this the failure would be lost.
        raise CrossgradeError(
            "subTest isn't supported yet. Write a separate test for each input, or loop "
            "over the inputs without subTest."
        )
