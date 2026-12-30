"""Runs student programs for tests, and records them for the people who read the results."""

import shlex
import unittest
from collections.abc import Iterable
from dataclasses import replace

from crossgrade.errors import StudentProgramError
from crossgrade.isolation import Execution, Isolation, Request
from crossgrade.log import InstructorLog
from crossgrade.messages import describe_programs, shorten
from crossgrade.result import ProgramResult, ProgramRun

MAX_OUTPUT = 10_000_000
_MAX_SHOWN = 10_000


class ProgramRunner:
    """Knows which test each student program belongs to."""

    def __init__(self, isolation: Isolation, log: InstructorLog) -> None:
        self.student_dir = isolation.student_dir
        self._isolation = isolation
        self._log = log
        self._in_test = False
        self._current: list[ProgramRun] = []
        # Those run outside a test, since the last test finished.
        self._outside: list[ProgramRun] = []
        # How many of those came before the last class finished. The rest belong to the
        # class being set up. It is `None` from a class's first test until it finishes.
        self._before_finish: int | None = 0
        self._class_programs: tuple[ProgramRun, ...] = ()
        self._finished: list[type[unittest.TestCase]] = []

    def start_run(self, test_classes: Iterable[type[unittest.TestCase]]) -> None:
        for test_class in test_classes:
            self._mark_end_of(test_class)
        # What ran while modules were imported doesn't belong to the first class.
        self._before_finish = len(self._outside)

    def _mark_end_of(self, test_class: type[unittest.TestCase]) -> None:
        """Ask unittest to say when this class has finished.

        The first class cleanup added is the last to run, and it runs after
        `tearDownClass`. So it separates what one class's `tearDownClass` ran from what
        the next one's `setUpClass` did. unittest has no public way to ask which of them
        is running.
        """
        # Not test_class.addClassCleanup, because a course could override that.
        unittest.TestCase.addClassCleanup.__func__(test_class, self._finish_class, test_class)

    def _finish_class(self, test_class: type[unittest.TestCase]) -> None:
        self._finished.append(test_class)
        self._before_finish = len(self._outside)

    def start_test(self) -> None:
        if self._before_finish is not None:
            self._class_programs = tuple(self._outside[self._before_finish:])
            self._outside = []
            self._before_finish = None
        # A module's load_tests can return to a class later, so it needs a new mark. It
        # must be added now, before the class's own setUpClass adds any cleanups.
        while self._finished:
            self._mark_end_of(self._finished.pop())
        self._current = []
        self._in_test = True

    def finish_test(self) -> tuple[ProgramRun, ...]:
        """The student programs that explain the test that just ran."""
        self._in_test = False
        return (*self._class_programs, *self._current)

    def leading_to_problem(self) -> tuple[ProgramRun, ...]:
        """The student programs that explain a problem that is stopping the run now."""
        if self._in_test:
            return (*self._class_programs, *self._current)
        if self._before_finish is not None:
            in_next_class = tuple(self._outside[self._before_finish:])
            if in_next_class:
                return in_next_class
        # Either a class is finishing, or the next one failed before running anything.
        # unittest reports a failed class cleanup only after all of them have run, so
        # these can look the same. Showing too much is better than leaving some out.
        return (*self._class_programs, *self._outside)

    def run(
        self, request: Request, *, hide_details: bool, is_compile: bool,
    ) -> ProgramResult:
        done = self._isolation.execute(request)
        result = done.result
        run = self._describe(done, request, hide_details, is_compile)
        message = None
        if done.problem is not None:
            message = f"{'The compiler' if is_compile else 'Your program'} {done.problem}."
        elif is_compile and result.exit_code != 0:
            message = "\n".join(text for text in (run.stdout, run.stderr) if text) or (
                f"Your code didn't compile. The compiler {run.ending} and printed nothing."
            )
        if message is not None or not is_compile:
            self._record(run)
        if message is not None:
            raise StudentProgramError(message, result=result, run=run)
        return result

    def _record(self, run: ProgramRun) -> None:
        if self._in_test:
            self._current.append(run)
            return
        when = "after the tests" if self._before_finish is None else "before the tests"
        run = replace(run, when=when)
        self._outside.append(run)
        self._log.write(describe_programs([run], for_instructor=True))

    def _describe(
        self, done: Execution, request: Request, hide_details: bool, is_compile: bool,
    ) -> ProgramRun:
        result = done.result
        command = result.command
        in_subdirectory = result.cwd != self.student_dir
        return ProgramRun(
            command=_shorten(command if isinstance(command, str) else shlex.join(command)),
            directory=(
                str(result.cwd.relative_to(self.student_dir))
                if in_subdirectory and result.cwd.is_relative_to(self.student_dir)
                else str(result.cwd) if in_subdirectory else None
            ),
            added_env=_shorten(
                " ".join(f"{name}={shlex.quote(value)}" 
                         for name, value in (request.env or {}).items())
            ),
            stdin=_shorten(result.stdin),
            stdout=_shorten(result.stdout),
            stderr=_shorten(result.stderr),
            ending=done.ending,
            hide_details=hide_details,
            is_compile=is_compile,
            shell=request.shell,
            instructor_note=(
                _shorten(f"Removed because it isn't allowed: {', '.join(map(repr, done.escapes))}")
                if done.escapes else ""
            ),
        )


def _shorten(text: str) -> str:
    return shorten(text, _MAX_SHOWN)
