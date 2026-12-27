"""Runs student programs for tests, and records them for the people who read the results."""

import shlex
from collections.abc import Mapping
from dataclasses import replace

from crossgrade.errors import StudentProgramError
from crossgrade.isolation import Execution, Isolation, Request
from crossgrade.log import InstructorLog
from crossgrade.messages import describe_programs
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
        # Those run outside a test, with the class that ran each one.
        self._outside: list[tuple[type, ProgramRun]] = []
        self._class: type | None = None
        self._class_programs: tuple[ProgramRun, ...] = ()

    def start_test(self, test_class: type) -> None:
        if self._outside or test_class is not self._class:
            # What the previous class ran in its tearDownClass is in here too.
            self._class_programs = tuple(
                program for owner, program in self._outside if owner is test_class
            )
            self._class = test_class
            self._outside = []
        self._current = []
        self._in_test = True

    def finish_test(self) -> tuple[ProgramRun, ...]:
        """The student programs that explain the test that just ran."""
        self._in_test = False
        return (*self._class_programs, *self._current)

    def leading_to(self, where: str) -> tuple[ProgramRun, ...]:
        """The student programs that explain a problem in the running test or class hook.

        `where` is unittest's ID for it, such as "setUpClass (platforms.x.TestTotal)".
        """
        if self._in_test:
            return (*self._class_programs, *self._current)
        return tuple(
            program for owner, program in self._outside
            if where.endswith(f"({owner.__module__}.{owner.__qualname__})")
        )

    def run(
        self, test_class: type, request: Request, *, hide_details: bool, is_compile: bool,
    ) -> ProgramResult:
        done = self._isolation.execute(request)
        result = done.result
        run = self._describe(done, request.env or {}, hide_details, is_compile)
        message = None
        if done.problem is not None:
            message = f"{'The compiler' if is_compile else 'Your program'} {done.problem}."
        elif is_compile and result.exit_code != 0:
            message = "\n".join(text for text in (run.stdout, run.stderr) if text) or (
                f"Your code didn't compile. The compiler {run.ending} and printed nothing."
            )
        if message is not None or not is_compile:
            self._record(test_class, run)
        if message is not None:
            raise StudentProgramError(message, result=result, run=run)
        return result

    def _record(self, test_class: type, run: ProgramRun) -> None:
        if self._in_test:
            self._current.append(run)
            return
        run = replace(run, before_tests=True)
        self._outside.append((test_class, run))
        self._log.write(describe_programs([run], for_instructor=True))

    def _describe(
        self, done: Execution, added_env: Mapping[str, str], hide_details: bool,
        is_compile: bool,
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
                " ".join(f"{name}={shlex.quote(value)}" for name, value in added_env.items())
            ),
            stdin=_shorten(result.stdin),
            stdout=_shorten(result.stdout),
            stderr=_shorten(result.stderr),
            ending=done.ending,
            hide_details=hide_details,
            is_compile=is_compile,
            instructor_note=(
                _shorten(f"Removed because it isn't allowed: {', '.join(map(repr, done.escapes))}")
                if done.escapes else ""
            ),
        )


def _shorten(text: str) -> str:
    """Keep both ends, since an error is usually at the end."""
    if len(text) <= _MAX_SHOWN:
        return text
    half = _MAX_SHOWN // 2
    left_out = f"{len(text) - 2 * half:,}"
    return f"{text[:half]}\n[... {left_out} characters left out ...]\n{text[-half:]}"
