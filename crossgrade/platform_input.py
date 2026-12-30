"""What a platform hands a run besides the submission, and how tests read it."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Self, cast

from crossgrade.errors import CrossgradeError
from crossgrade.testcase import Attached, CrossgradeTestCase


@dataclass(frozen=True, kw_only=True)
class PlatformInput:
    """Each platform has a subclass with its own fields, which its adapter fills in."""

    raw: Mapping[str, Any]
    """Everything the platform sent, for a field that has no name here yet."""


@dataclass(frozen=True, kw_only=True)
class PrairieLearnData(PlatformInput):
    """The question's `data`, as `server.py` left it."""

    params: Mapping[str, Any]
    correct_answers: Mapping[str, Any]
    submitted_answers: Mapping[str, Any]

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Self:
        def field(name: str) -> Mapping[str, Any]:
            value: object = raw.get(name)
            if value is None:  # PrairieLearn can leave one empty this way.
                value = {}
            if not isinstance(value, dict):
                raise CrossgradeError(f"{name} is not a JSON object.")
            return MappingProxyType(cast(dict[str, Any], value))

        return cls(
            raw=MappingProxyType(raw),
            params=field("params"),
            correct_answers=field("correct_answers"),
            submitted_answers=field("submitted_answers"),
        )


def _only_on_prairielearn(name: str) -> str:
    return (
        f"self.{name} is available only in a PrairieLearn run. Put tests that use it in "
        "platforms/prairielearn/tests."
    )


_data = Attached[PrairieLearnData](_only_on_prairielearn("data"))
_server_files_course_dir = Attached[Path](_only_on_prairielearn("server_files_course_dir"))


def attach_prairielearn_input(
    *, data: PrairieLearnData | str, shared_files: Path | str,
) -> None:
    """Give tests each value, or the reason to raise if a test reads it."""
    _data.attach(data)
    _server_files_course_dir.attach(shared_files)


class PrairieLearnTestCase(CrossgradeTestCase):
    """For tests that can run only on PrairieLearn."""

    data = _data
    """The question's data, such as `self.data.params["n"]`."""
    server_files_course_dir = _server_files_course_dir
    """The absolute path of the course's shared files. In a container it has only those that
    the question's `info.json` lists."""
