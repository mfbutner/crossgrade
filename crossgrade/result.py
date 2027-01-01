"""What happened in a run, before any totalling."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import override


class Status(StrEnum):
    PASSED = "passed"
    FAILED = "failed"


class Fault(StrEnum):
    SUBMISSION = "submission"
    INSTRUCTOR = "instructor"
    HARNESS = "harness"


@dataclass(frozen=True, kw_only=True)
class ProgramResult:
    """Everything a test can learn about a command it ran as the student."""

    command: str | tuple[str, ...]
    cwd: Path
    env: Mapping[str, str]
    """The process's whole environment, not only what the test added."""
    stdin: str
    exit_code: int
    """Negative if a signal ended the process, such as -11 for a segmentation fault."""
    timed_out: bool
    stdout_bytes: bytes
    stderr_bytes: bytes

    @property
    def stdout(self) -> str:
        """The output as text, with U+FFFD in place of invalid UTF-8."""
        return self.stdout_bytes.decode(errors="replace")

    @property
    def stderr(self) -> str:
        """The error output as text, with U+FFFD in place of invalid UTF-8."""
        return self.stderr_bytes.decode(errors="replace")


@dataclass(frozen=True, slots=True)
class DiffPiece:
    """Part of a line. There can be very many of these."""

    text: str
    differs: bool
    left_out: int = 0
    """How many characters this stands for, if it isn't output but says that some is missing."""


@dataclass(frozen=True, kw_only=True, slots=True)
class DiffLine:
    number: int
    """Its line number in the whole output."""
    pieces: tuple[DiffPiece, ...]


@dataclass(frozen=True, kw_only=True, slots=True)
class DiffRow:
    """Two lines to show side by side. One is `None` if the other has no matching line.

    Only a piece that `differs` made the output wrong. Without one, the lines can still have
    different spacing, or words that moved to another line.
    """

    expected: DiffLine | None
    actual: DiffLine | None

    @property
    def differs(self) -> bool:
        return any(piece.differs for line in (self.expected, self.actual) if line
                   for piece in line.pieces)

    @property
    def size(self) -> int:
        """How much there is to show: itself and each piece of its lines."""
        return 1 + sum(len(line.pieces) for line in (self.expected, self.actual) if line)


@dataclass(frozen=True, kw_only=True)
class Diff:
    rows: tuple[DiffRow, ...] = ()
    approximate: bool = False
    """Whether it ran out of time or had a very long word, so that it may mark too much."""
    note: str = ""
    """Something the reader should know, such as why there are no rows, or which are missing."""
    expected_lines: int = 0
    actual_lines: int = 0
    """How many lines each whole output has, whether or not they are all in `rows`."""

    @property
    def size(self) -> int:
        return sum(row.size for row in self.rows)


@dataclass(frozen=True, slots=True)
class Gap:
    """Where output was left out. As text, it is what a person sees there."""

    characters: int

    @override
    def __str__(self) -> str:
        return f"[... {self.characters:,} characters left out ...]"


@dataclass(frozen=True, kw_only=True, slots=True)
class LinePart:
    text: str
    first_word: int
    """How many words the whole output has before the first one here, which can be incomplete."""


@dataclass(frozen=True, kw_only=True, slots=True)
class OutputLine:
    number: int
    parts: tuple[LinePart | Gap, ...]


@dataclass(frozen=True, kw_only=True)
class Excerpt:
    """The lines of an output that a diff covers."""

    lines: tuple[OutputLine, ...]
    line_count: int
    """How many lines the whole output has."""
    more_words: bool
    """Whether there are words after the last of these lines."""
    differs_at: int
    """How many characters are kept of the first word that differs, before the difference."""
    cuts_word: bool
    """Whether that word is incomplete."""
    cuts_word_end: bool
    """Whether its end is what is missing, or part of that."""

    @property
    def size(self) -> int:
        return sum(len(part.text) for line in self.lines for part in line.parts
                   if isinstance(part, LinePart))


@dataclass(frozen=True, kw_only=True)
class Comparison:
    """What is needed to compute a diff, short enough to keep until all the tests finish."""

    words_before: int
    """How many words are the same before the first one that differs."""
    expected: Excerpt
    actual: Excerpt

    @property
    def size(self) -> int:
        return self.expected.size + self.actual.size


@dataclass(frozen=True, kw_only=True)
class ExpectedOutput:
    """What a test said that a student program should have printed to stdout.

    Check the run's `hides_expected` before showing a student any of it.
    """

    text: str
    """Shortened for display like the run's `stdout`."""
    hide: bool
    even_if_test_passes: bool
    """Whether to show it on a passed test too."""
    comparison: Comparison | None
    """`None` if there was no room to keep it, so there can't be a diff."""
    diff: Diff | None = None
    """`None` until a step in the projection chain computes it."""


@dataclass(frozen=True, kw_only=True)
class ProgramRun:
    """What people are told about one command run as the student.

    The text is already shortened, so keeping one for every command a suite runs
    doesn't use much memory. Check `hide_details` before showing a student anything
    except `ending`.
    """

    command: str
    directory: str | None
    """Where it started, or `None` for the top of the working copy."""
    added_env: str
    stdin: str
    stdout: str
    stderr: str
    ending: str
    """Such as "crashed: segmentation fault"."""
    hide_details: bool
    is_compile: bool
    shell: bool = False
    """Whether `command` was run by a shell."""
    when: str | None = None
    """When it ran, such as "before the tests", or `None` if a test ran it."""
    instructor_note: str = ""
    expected: ExpectedOutput | None = None
    """What the test this is listed under expected, if it asked to show that."""

    @property
    def hides_expected(self) -> bool:
        """Whether the student may not see `expected`."""
        return self.hide_details or (self.expected is not None and self.expected.hide)


@dataclass(frozen=True, kw_only=True)
class Failure:
    """Why a test failed. The student may see everything except `traceback`."""

    exception_type: str
    message: str
    student_traceback: str
    """The traceback lines from the student's own files. Empty if there are none."""
    traceback: str
    """The whole traceback, for the instructor only. It can show the test's source."""


@dataclass(frozen=True, kw_only=True)
class TestCaseResult:
    name: str
    test_class: str
    """The full name of its class, including the module."""
    weight: float
    score: float
    """The fraction of this test's weight that was earned."""
    status: Status
    """`FAILED` if the test earned less than all of its weight, even if nothing raised."""
    message: str = ""
    """What the test itself told the student, in plain text."""
    failure: Failure | None = None
    """What the test raised. A failed test may have raised nothing."""
    class_programs: tuple[ProgramRun, ...] = ()
    """The student programs run just before this test's class, almost always in its `setUpClass`.
    One that `setUpModule` ran counts too, because unittest doesn't tell them apart."""
    own_programs: tuple[ProgramRun, ...] = ()
    """The student programs the test itself ran. In both, compiling is included only when
    it failed. Any other student program that this test added a diff for comes first."""

    @property
    def programs(self) -> tuple[ProgramRun, ...]:
        """Every student program that explains this test's result, in the order they ran."""
        return (*self.class_programs, *self.own_programs)

    def shows(self, run: ProgramRun) -> bool:
        """Whether to show one of its student programs. A passed test shows only those with a
        diff to show even then."""
        return self.status is Status.FAILED or run.expected is not None


@dataclass(frozen=True, kw_only=True)
class UngradableReason:
    """Why a run stopped without a grade."""

    fault: Fault
    fault_declared: bool
    """Whether an instructor stated the fault, as opposed to the harness inferring it."""
    phase: str
    where: str
    error_type: str
    message: str
    traceback: str
    program: ProgramRun | None = None
    """The student program that stopped the run, if one did."""
    programs_leading_to_it: tuple[ProgramRun, ...] = ()
    """The student programs that explain the problem, for the instructor only."""
    earlier_failure: Failure | None = None
    """How the test had already failed, if its `tearDown` or cleanup stopped the run."""


@dataclass(frozen=True, kw_only=True)
class RunResult:
    tests: tuple[TestCaseResult, ...] = ()
    """Every test that ran to completion, in execution order."""
    ungradable_reason: UngradableReason | None = None

    @property
    def gradable(self) -> bool:
        return self.ungradable_reason is None
