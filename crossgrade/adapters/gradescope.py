"""Where Gradescope puts a submission and expects a result."""

import json
import shutil
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from crossgrade.errors import CrossgradeError
from crossgrade.messages import student_message
from crossgrade.platforms import GRADESCOPE
from crossgrade.result import UngradableReason

# Outside /autograder, and deliberately not configurable, because it is deleted
# at the start of every run.
_WORK_DIR = Path("/crossgrade/work")

_LAST_RESORT = b"""{
  "score": 0,
  "visibility": "visible",
  "stdout_visibility": "hidden",
  "output": "Your submission could not be graded because of a problem with the autograder. \
This was not caused by your submission. No grade was produced. Any 0 shown here is not a \
grade.\\n\\nPlease contact your instructor.",
  "tests": []
}"""


class GradescopeAdapter:
    platform = GRADESCOPE

    def __init__(self, root: Path | None = None) -> None:
        """`root` replaces /autograder for a local run."""
        self._is_local = root is not None
        self._root = root or Path("/autograder")
        self._submission = self._root / "submission"
        self.results_path = self._root / "results" / "results.json"

    def prepare_results(self) -> None:
        """Remove an earlier run's result, so it can't be mistaken for this one's."""
        self.results_path.parent.mkdir(exist_ok=True)
        self.results_path.unlink(missing_ok=True)

    def write_results(self, results: bytes) -> None:
        self.results_path.write_bytes(results)

    @contextmanager
    def working_copy(self) -> Generator[Path]:
        """A fresh copy of the submission for tests to use."""
        if not self._submission.is_dir():
            raise CrossgradeError(
                f"There is no submission directory at {self._submission}. For a local run, "
                "CROSSGRADE_GRADESCOPE_ROOT must name a directory that contains submission/."
            )
        if self._is_local:
            with tempfile.TemporaryDirectory(
                prefix="crossgrade-", ignore_cleanup_errors=True,
            ) as temporary:
                yield self._copy_into(Path(temporary).resolve())
        else:
            _clear_work_dir()
            yield self._copy_into(_WORK_DIR)

    def _copy_into(self, directory: Path) -> Path:
        copy = directory / "submission"
        try:
            shutil.copytree(self._submission, copy, symlinks=True)
        except OSError as error:
            raise CrossgradeError(f"The submission could not be copied: {error}") from error
        return copy

    def emergency_results(self, reason: UngradableReason) -> bytes:
        """Report a run when the ordinary chain and emitter can't.

        This shares no code with the emitter, since the emitter may be what broke.
        """
        try:
            return json.dumps({
                "score": 0,
                "visibility": "visible",
                "stdout_visibility": "hidden",
                "output": student_message(reason),
                "tests": [{
                    "name": "Why this run is ungradable",
                    "score": 0,
                    "max_score": 0,
                    "status": "failed",
                    "visibility": "hidden",
                    "output": (
                        f"Fault: {reason.fault}\nPhase: {reason.phase}\n"
                        f"Where: {reason.where}\n\n"
                        f"{reason.error_type}: {reason.message}\n\n{reason.traceback}"
                    ),
                }],
            }, indent=2).encode()
        except Exception:
            return _LAST_RESORT


def _clear_work_dir() -> None:
    if _WORK_DIR.resolve() != _WORK_DIR:
        raise CrossgradeError(f"{_WORK_DIR} is or is inside a symlink, so it wasn't deleted.")
    if _WORK_DIR.exists():
        shutil.rmtree(_WORK_DIR)
    _WORK_DIR.mkdir(parents=True)
