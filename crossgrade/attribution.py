"""Whose code an exception came from, and what to say about it (ADR 0016)."""

import os
import sys
import sysconfig
import traceback
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from types import CodeType, ModuleType

from crossgrade.errors import (
    CrossgradeError,
    StudentProgramError,
    UngradableError,
    UngradableSubmissionError,
)
from crossgrade.result import Failure, Fault, UngradableReason

_HARNESS_DIR = Path(__file__).resolve().parent
_LIBRARY_DIRS = tuple(
    Path(sysconfig.get_path(name)).resolve() for name in ("stdlib", "platstdlib")
)


class _Origin(Enum):
    STUDENT = auto()
    COURSE = auto()
    HARNESS = auto()
    LIBRARY = auto()


@dataclass(frozen=True)
class _Place:
    """One line of code an exception passed through or points at."""

    origin: _Origin
    path: str
    line: int | None
    name: str
    code: CodeType | None = None


class Attributor:
    """Decides where exceptions came from.

    `student_dir` is `None` until the working copy exists. Before then, no
    exception can involve student code.
    """

    def __init__(self, student_dir: Path | None = None, *, import_hint: str = "") -> None:
        """`import_hint` is added to an error about a module that wasn't found."""
        self._student_dir = student_dir
        self._import_hint = import_hint

    def involves_student_code(self, exc: BaseException) -> bool:
        # A student program runs in its own process, so it leaves no frame here.
        if isinstance(exc, StudentProgramError):
            return True
        return any(place.origin is _Origin.STUDENT for place in self._places(exc)) or (
            self._points_at_student_code(exc)
        )

    def raised_in(self, exc: BaseException, code: CodeType) -> bool:
        """Whether a frame running `code` is in the exception's traceback."""
        return any(place.code is code for place in self._places(exc))

    def failure(self, exc: BaseException) -> Failure:
        """Describe a failed test, keeping what the student may see separate."""
        student = [p for p in self._places(exc) if p.origin is _Origin.STUDENT]
        frames = traceback.StackSummary.from_list([
            traceback.FrameSummary(
                place.path, place.line, place.name,
                # A submission can link to a test file. Don't show what's in it.
                line=None if self._is_in_working_copy(Path(place.path).resolve()) else "",
            )
            for place in student
        ])
        root = f'File "{self._student_dir}{os.sep}'
        lines = [line.replace(root, 'File "', 1) for line in frames.format()]
        return Failure(
            exception_type=type(exc).__name__,
            message=message_of(exc),
            student_traceback="".join(lines),
            traceback=full_traceback(exc),
        )

    def reason(self, exc: BaseException, *, phase: str, where: str | None = None
               ) -> UngradableReason:
        fault, declared = self._fault(exc)
        if self._import_hint and isinstance(exc, ModuleNotFoundError) and (
            fault is not Fault.SUBMISSION
        ):
            exc.add_note(self._import_hint)
        return UngradableReason(
            fault=fault,
            fault_declared=declared,
            phase=phase,
            where=where or self._location(exc),
            error_type=type(exc).__name__,
            message=message_of(exc),
            traceback=full_traceback(exc),
            program=exc.run if isinstance(exc, StudentProgramError) else None,
        )

    def _fault(self, exc: BaseException) -> tuple[Fault, bool]:
        if isinstance(exc, UngradableSubmissionError):
            return Fault.SUBMISSION, True
        if isinstance(exc, UngradableError):
            return Fault.INSTRUCTOR, True
        # Never the student's doing, even when the misuse is in a callback that
        # student code happened to call.
        if isinstance(exc, CrossgradeError):
            return Fault.INSTRUCTOR, False
        if self.involves_student_code(exc):
            return Fault.SUBMISSION, False
        ours = [p for p in self._places(exc) if p.origin is not _Origin.LIBRARY]
        if ours and ours[-1].origin is _Origin.HARNESS:
            return Fault.HARNESS, False
        return Fault.INSTRUCTOR, False

    def _location(self, exc: BaseException) -> str:
        places = list(self._places(exc))
        for origin in (_Origin.STUDENT, _Origin.COURSE, _Origin.HARNESS):
            for place in reversed(places):
                if place.origin is origin:
                    return f"{place.path}:{place.line} in {place.name}"
        return "unknown"

    def _places(self, exc: BaseException) -> Iterator[_Place]:
        for frame, line in traceback.walk_tb(exc.__traceback__):
            code = frame.f_code
            yield _Place(self._origin(code.co_filename), _absolute(code.co_filename),
                         line, code.co_qualname, code)
        # A file that doesn't parse never runs, so it leaves no frame.
        if isinstance(exc, SyntaxError) and isinstance(exc.filename, str):
            yield _Place(self._origin(exc.filename), _absolute(exc.filename),
                         exc.lineno, "<module>")

    def _points_at_student_code(self, exc: BaseException) -> bool:
        """A misnamed function or method raises from the test's own line, not the student's."""
        module: object = None
        if isinstance(exc, ImportError):
            if exc.path is not None:
                return self._origin(exc.path) is _Origin.STUDENT
            module = sys.modules.get(exc.name or "")
        elif isinstance(exc, AttributeError):
            module = exc.obj
            if not isinstance(module, ModuleType):
                owner: object = module if isinstance(module, type) else type(module)
                name: object = getattr(owner, "__module__", None)
                module = sys.modules.get(name) if isinstance(name, str) else None
        if not isinstance(module, ModuleType):
            return False
        # A package without an __init__.py has directories but no file.
        paths = [vars(module).get("__file__"), *vars(module).get("__path__", ())]
        return any(
            isinstance(path, str) and self._origin(path) is _Origin.STUDENT for path in paths
        )

    def _origin(self, filename: str) -> _Origin:
        if filename.startswith("<"):  # such as <frozen importlib._bootstrap> or <string>
            return _Origin.LIBRARY
        # Check the unresolved path too, since a submission may contain symlinks.
        named = Path(_absolute(filename))
        if not named.is_absolute():
            return _Origin.LIBRARY
        path = named.resolve()
        if self._is_in_working_copy(named) or self._is_in_working_copy(path):
            return _Origin.STUDENT
        if path.is_relative_to(_HARNESS_DIR):
            return _Origin.HARNESS
        if {"site-packages", "dist-packages"} & set(path.parts) or any(
            path.is_relative_to(library) for library in _LIBRARY_DIRS
        ):
            return _Origin.LIBRARY
        return _Origin.COURSE

    def _is_in_working_copy(self, path: Path) -> bool:
        return self._student_dir is not None and path.is_relative_to(self._student_dir)


def _absolute(filename: str) -> str:
    try:
        return os.path.abspath(filename)
    except OSError:  # Student code deleted the current directory.
        return filename


def message_of(exc: BaseException) -> str:
    """The exception's text. A student's own exception class can fail to produce one."""
    try:
        return str(exc)
    except BaseException:
        return "(this exception's message could not be displayed)"


def full_traceback(exc: BaseException) -> str:
    try:
        return "".join(traceback.format_exception(exc))
    except BaseException:
        return f"{type(exc).__name__} (its traceback could not be displayed)\n"
