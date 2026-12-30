"""What every platform's adapter does the same way."""

import abc
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from crossgrade.errors import CrossgradeError, UngradableSubmissionError
from crossgrade.isolation import Isolation, StudentUser, find_escapes, lock_down
from crossgrade.result import UngradableReason

# Outside every private directory, so that student processes can reach it. Deliberately
# not configurable, because the working copy in it is deleted at the start of every run.
_WORK_DIR = Path("/student")
_HARNESS_DIR = Path(__file__).resolve().parent.parent


class Adapter(abc.ABC):
    """Knows where one platform puts a submission and expects a result."""

    platform: ClassVar[str]
    root_variable: ClassVar[str]
    """The environment variable that replaces the platform's directory in a local run."""
    default_root: ClassVar[Path]
    submission_name: ClassVar[str]
    last_resort: ClassVar[bytes]
    """What to write when even the emergency results can't be made."""
    if_still_reachable: ClassVar[str] = ""
    """Advice for when the platform's directory can't be hidden from students."""
    import_hint: ClassVar[str] = ""
    """Added to an error about a module that wasn't found."""

    def __init__(self, root: Path | None = None) -> None:
        """`root` replaces the platform's own directory for a local run."""
        self.is_local = root is not None
        self.root = root or self.default_root
        self._submission = self.root / self.submission_name
        self.results_path = self.root / "results" / "results.json"

    @property
    def shared_code(self) -> Path | None:
        """A directory that a course's code may import from, if the platform has one."""
        return None

    def attach_platform_input(self) -> None:
        """Give tests what the platform supplies besides the submission."""

    def prepare_results(self) -> None:
        """Remove an earlier run's result, so it can't be mistaken for this one's."""
        self.results_path.parent.mkdir(exist_ok=True)
        self.results_path.unlink(missing_ok=True)

    def write_results(self, results: bytes) -> None:
        self.results_path.write_bytes(results)

    @contextmanager
    def working_copy(self) -> Generator[Isolation]:
        """A fresh copy of the submission, and the means to run student programs in it."""
        if not self._submission.is_dir():
            raise CrossgradeError(
                f"There is no submission directory at {self._submission}. For a local run, "
                f"{self.root_variable} must name a directory that contains "
                f"{self.submission_name}/."
            )
        if self.is_local:
            with tempfile.TemporaryDirectory(
                prefix="crossgrade-", ignore_cleanup_errors=True,
            ) as temporary:
                yield self._copy_into(Path(temporary).resolve(), None)
        else:
            user = lock_down(
                [self.root, Path("/crossgrade"), _HARNESS_DIR],
                if_still_reachable=self.if_still_reachable,
            )
            _reset_work_dir()
            yield self._copy_into(_WORK_DIR, user)

    def _copy_into(self, directory: Path, user: StudentUser | None) -> Isolation:
        copy = directory / "submission"
        not_allowed: list[Path] = []

        def named_pipes(parent: str, names: list[str]) -> list[str]:
            """Copying one would fail, or wait forever."""
            pipes = [name for name in names if Path(parent, name).is_fifo()
                     and not Path(parent, name).is_symlink()]
            not_allowed.extend(copy / Path(parent, name).relative_to(self._submission)
                               for name in pipes)
            return pipes

        try:
            shutil.copytree(self._submission, copy, symlinks=True, ignore=named_pipes)
            _give_to_student(copy, user)
        except RecursionError as error:
            raise UngradableSubmissionError(
                "Your submission has directories nested too deeply."
            ) from error
        except OSError as error:
            raise CrossgradeError(f"The submission could not be copied: {error}") from error
        not_allowed += find_escapes(copy)
        if not_allowed:
            names = ", ".join(sorted(str(path.relative_to(copy)) for path in not_allowed)[:20])
            raise UngradableSubmissionError(
                "Your submission contains named pipes, links that lead out of it, or "
                f"directories nested too deeply, which aren't allowed: {names}"
            )
        return Isolation(copy, user)

    def emergency_results(self, reason: UngradableReason) -> bytes:
        """Report a run when the ordinary chain and emitter can't.

        This shares no code with the emitter, since the emitter may be what broke.
        """
        try:
            text = json.dumps(self._emergency(reason), indent=2, ensure_ascii=False)
            return text.encode(errors="replace")
        except Exception:
            return self.last_resort

    @abc.abstractmethod
    def _emergency(self, reason: UngradableReason) -> dict[str, object]:
        """The smallest useful results file for an ungradable run."""


def _give_to_student(copy: Path, user: StudentUser | None) -> None:
    """Remove execute permission from files, as both platforms do, and change their owner."""
    for parent, directories, files in os.walk(copy):
        for path in [Path(parent), *(Path(parent, name) for name in directories + files)]:
            if not path.is_symlink():
                mode = stat.S_IMODE(path.stat().st_mode)
                path.chmod(mode | 0o700 if path.is_dir() else mode & 0o666)
            if user is not None:
                os.chown(path, user.uid, user.gid, follow_symlinks=False)
    copy.chmod(0o700)


def _reset_work_dir() -> None:
    copy = _WORK_DIR / "submission"
    if copy.resolve() != copy:
        raise CrossgradeError(f"{copy} is or is inside a symlink, so it wasn't deleted.")
    if copy.exists():
        shutil.rmtree(copy)
    _WORK_DIR.mkdir(exist_ok=True)
    # Student processes may enter it, but not replace the working copy with a link.
    os.chown(_WORK_DIR, 0, 0)
    _WORK_DIR.chmod(0o755)
