"""Where PrairieLearn puts a submission and expects a result."""

import json
from pathlib import Path
from typing import Any, cast, override

from crossgrade.adapters.base import Adapter
from crossgrade.errors import CrossgradeError
from crossgrade.messages import MAX_TEXT, instructor_summary, shorten, submission_problem
from crossgrade.platform_input import PrairieLearnData, attach_prairielearn_input
from crossgrade.platforms import PRAIRIELEARN
from crossgrade.result import Fault, UngradableReason

SHARED_FILES_VARIABLE = "CROSSGRADE_SERVER_FILES_COURSE"
_SHARED_FILES = "serverFilesCourse"


class PrairieLearnAdapter(Adapter):
    platform = PRAIRIELEARN
    root_variable = "CROSSGRADE_PRAIRIELEARN_ROOT"
    default_root = Path("/grade")
    submission_name = "student"
    last_resort = b"""{
  "gradable": false,
  "at_fault": "grader",
  "message": "The autograder stopped before it could grade your submission."
}"""
    if_still_reachable = (
        "If PrairieLearn is running on this computer through WSL, put its jobs directory "
        "inside WSL, such as ~/pl_external_jobs, and not under /mnt/c."
    )
    import_hint = (
        "If this module is shared code, check that the question's info.json lists it in "
        "externalGradingOptions.serverFilesCourse. PrairieLearn copies only what is listed. "
        f"In a local run, {SHARED_FILES_VARIABLE} names the directory to import from."
    )

    def __init__(self, root: Path | None = None, *, shared_files: Path | None = None) -> None:
        """`shared_files` is for a local run whose root has no serverFilesCourse/."""
        super().__init__(root)
        self._shared_files = self.root / _SHARED_FILES
        if self.is_local and shared_files is not None and not self._shared_files.is_dir():
            self._shared_files = shared_files

    @property
    @override
    def shared_code(self) -> Path | None:
        return self._shared_files if self._shared_files.is_dir() else None

    @override
    def attach_platform_input(self) -> None:
        attach_prairielearn_input(
            data=self._read_data(),
            shared_files=self.shared_code or (
                f"There is no {_SHARED_FILES} directory in {self.root}. For a local run, set "
                f"{SHARED_FILES_VARIABLE} to your course's."
            ),
        )

    def _read_data(self) -> PrairieLearnData | str:
        """The question's data, or why a test that reads it can't have it."""
        path = self.root / "data" / "data.json"
        try:
            raw: object = json.loads(path.read_bytes())
        except FileNotFoundError:
            return (
                f"There is no question data at {path}. For a local run, put a data/data.json "
                "in the fixture."
            )
        except (OSError, ValueError, RecursionError) as error:
            return f"The question data in {path} can't be read: {error}"
        if not isinstance(raw, dict):
            return f"The question data in {path} is not a JSON object."
        fields = cast(dict[str, Any], raw)
        try:
            return PrairieLearnData.from_json(fields)
        except CrossgradeError as error:
            return f"The question data in {path} can't be used. {error}"

    @override
    def _emergency(self, reason: UngradableReason) -> dict[str, object]:
        message = (
            submission_problem(reason) if reason.fault is Fault.SUBMISSION
            else "The autograder stopped before it could grade your submission."
        )
        return {
            "gradable": False,
            "at_fault": "grader" if reason.fault is Fault.HARNESS else str(reason.fault),
            "message": shorten(message, MAX_TEXT),
            "traceback": shorten(
                f"{instructor_summary(reason)}\n"
                f"{reason.error_type}: {reason.message}\n\n{reason.traceback}",
                MAX_TEXT,
            ),
        }
