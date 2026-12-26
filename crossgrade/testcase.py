"""The base class for a course's tests."""

import sys
import unittest
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, NoReturn, override

from crossgrade.collector import Collector
from crossgrade.errors import CrossgradeError

_NOT_LAUNCHED = (
    "This suite must be run by Crossgrade, not by `python -m unittest` or an editor's "
    "test button. From the directory containing platforms/, set "
    "CROSSGRADE_GRADESCOPE_ROOT to a directory that contains submission/, then run "
    "`python -m crossgrade`."
)


class _StudentDir:
    """Reads the working copy's path, or explains why there isn't one."""

    path: Path | None = None

    def __get__(self, instance: object, owner: type | None = None) -> Path:
        if self.path is None:
            raise CrossgradeError(_NOT_LAUNCHED)
        return self.path


_student_dir = _StudentDir()


def attach_student_dir(path: Path) -> None:
    """Make `path` the `student_dir` of every test in this run."""
    _student_dir.path = path


class CrossgradeTestCase(unittest.TestCase):
    student_dir = _student_dir
    """The absolute path of the working copy of the submission."""

    @property
    def cur_test(self) -> NoReturn:
        raise CrossgradeError("self.cur_test isn't supported yet.")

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
