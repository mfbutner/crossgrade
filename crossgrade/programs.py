"""Runs student programs for tests, and records them for the people who read the results."""

import shlex
import unittest
import weakref
from collections.abc import Iterable
from dataclasses import replace

from crossgrade.comparison import end_of_match, first_difference
from crossgrade.errors import CrossgradeError, StudentProgramError
from crossgrade.excerpt import shorten_for_diff
from crossgrade.isolation import Execution, Isolation, Request
from crossgrade.log import InstructorLog
from crossgrade.messages import describe_programs, shorten
from crossgrade.result import ExpectedOutput, ProgramResult, ProgramRun

MAX_OUTPUT = 10_000_000
_MAX_SHOWN = 10_000
MAX_HELD = 4_000_000
"""The most characters kept for all the diffs together, until the tests have finished. This is
enough for 10 of the longest ones, and there is time for about 5."""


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
        # Which student program each result came from, by the result's `id`. A result can be
        # large, so this doesn't keep it once the test is done with it.
        self._runs: dict[int, tuple[weakref.ref[ProgramResult], ProgramRun]] = {}
        # What the running test expected of each student program, by the run's `id`. Two
        # runs can be equal, so only their identity tells them apart.
        self._expected: dict[int, tuple[ProgramRun, ExpectedOutput]] = {}
        # Characters kept for diffs, including the running test's.
        self._held = 0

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
        self._expected = {}
        self._in_test = True

    def finish_test(
        self, *, passed: bool,
    ) -> tuple[tuple[ProgramRun, ...], tuple[ProgramRun, ...]]:
        """The student programs that explain the test that just ran: its class's and its own.

        They have the output it expected, if it asked to show that. A passed test has to have
        asked for it even then.
        """
        self._in_test = False
        if passed:
            for key, (_, expected) in [*self._expected.items()]:
                if not expected.even_if_test_passes:
                    self._forget_expected(key)
        return self._programs_of_test()

    def _programs_of_test(self) -> tuple[tuple[ProgramRun, ...], tuple[ProgramRun, ...]]:
        waiting = dict(self._expected)

        def explained(run: ProgramRun) -> ProgramRun:
            _, expected = waiting.pop(id(run), (run, None))
            return replace(run, expected=expected) if expected is not None else run

        of_class = tuple(map(explained, self._class_programs))
        own = tuple(map(explained, self._current))
        # Those left came from another test or class, or from compiling.
        others = (replace(run, expected=expected) for run, expected in waiting.values())
        return of_class, (*others, *own)

    def leading_to_problem(self) -> tuple[ProgramRun, ...]:
        """The student programs that explain a problem that is stopping the run now."""
        if self._in_test:
            of_class, own = self._programs_of_test()
            return (*of_class, *own)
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
            recorded = self._record(run)
        else:
            recorded = run
        self._remember(result, recorded)
        if message is not None:
            raise StudentProgramError(message, result=result, run=run)
        return result

    def matches(self, result: ProgramResult, expected: str) -> bool:
        """Whether stdout has the expected words."""
        self._run_of(result)
        _check_text(expected)
        return first_difference(expected, result.stdout) is None

    def add_diff(
        self, result: ProgramResult, expected: str, *, hide_expected: bool,
        even_if_test_passes: bool,
    ) -> None:
        """Show what the running test expected. This replaces what it said before for this run."""
        run = self._run_of(result)
        _check_text(expected)
        if not self._in_test:
            raise CrossgradeError("A diff can be added only while a test is running.")
        self._forget_expected(id(run))
        stdout = result.stdout
        difference = first_difference(expected, stdout) or end_of_match(expected, stdout)
        comparison = shorten_for_diff(expected, stdout, difference)
        if self._held + comparison.size > MAX_HELD:
            comparison = None
        else:
            self._held += comparison.size
        self._expected[id(run)] = (run, ExpectedOutput(
            text=_shorten(expected), hide=bool(hide_expected),
            even_if_test_passes=bool(even_if_test_passes), comparison=comparison,
        ))

    def _forget_expected(self, key: int) -> None:
        _, expected = self._expected.pop(key, (None, None))
        if expected is not None and expected.comparison is not None:
            self._held -= expected.comparison.size

    def _remember(self, result: ProgramResult, run: ProgramRun) -> None:
        key = id(result)
        self._runs[key] = (weakref.ref(result, lambda _: self._runs.pop(key, None)), run)

    def _run_of(self, result: object) -> ProgramRun:
        if not isinstance(result, ProgramResult):
            raise CrossgradeError(
                "Pass the result of running a student program, not its stdout or "
                f"anything else. This was given {type(result).__name__}."
            )
        found = self._runs.get(id(result))
        if found is None:
            raise CrossgradeError(
                "Only a result that Crossgrade returned during this run can be used here, "
                "not a copy or one made by hand."
            )
        return found[1]

    def _record(self, run: ProgramRun) -> ProgramRun:
        """List the run under what is running now. Returns it as it was listed."""
        if self._in_test:
            self._current.append(run)
            return run
        when = "after the tests" if self._before_finish is None else "before the tests"
        run = replace(run, when=when)
        self._outside.append(run)
        self._log.write(describe_programs([run], for_instructor=True))
        return run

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


def _check_text(expected: object) -> None:
    if not isinstance(expected, str):
        raise CrossgradeError(f"The expected output must be text, not {expected!r}.")


def _shorten(text: str) -> str:
    return shorten(text, _MAX_SHOWN)
