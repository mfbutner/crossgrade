"""Mistakes pyright reports: a chain whose steps don't fit (ADR 0004), and misuse of
`self.cur_test` (ADR 0008)."""

import json
import subprocess
import sys
from pathlib import Path

from conftest import REPO

HEADER = """# pyright: strict, reportUnusedImport=false
from dataclasses import dataclass
from typing import reveal_type

from crossgrade.projection.common import denominate, sum_weighted
from crossgrade.projection.models import DataModel
from crossgrade.projection.transform import start
from crossgrade.targets.gradescope import GradescopeModel

@dataclass(frozen=True, kw_only=True)
class CourseModel(GradescopeModel):
    style_bonus: float = 0.0
"""


def pyright(tmp_path: Path, code: str) -> tuple[list[str], list[str]]:
    """The errors and the revealed types."""
    path = tmp_path / "chain.py"
    path.write_text(HEADER + code)
    done = subprocess.run(
        [sys.executable, "-m", "pyright", "--outputjson", "--pythonpath", sys.executable,
         str(path)],
        cwd=REPO, capture_output=True, text=True,
    )
    found = json.loads(done.stdout)["generalDiagnostics"]
    return (
        [item["message"] for item in found if item["severity"] == "error"],
        [item["message"] for item in found if item["severity"] == "information"],
    )


def test_a_mismatched_chain_is_rejected(tmp_path: Path) -> None:
    # DataModel has no points, so denominate can't take it.
    errors, _ = pyright(tmp_path, "chain = start(DataModel) | sum_weighted() | denominate(100)\n")
    assert any(
        'Operator "|" not supported' in error
        and "Chain[RunResult, DataModel]" in error and "denominate" in error
        for error in errors
    ), errors


def test_a_valid_chain_keeps_the_courses_own_type(tmp_path: Path) -> None:
    errors, revealed = pyright(
        tmp_path,
        "reveal_type(start(CourseModel) | sum_weighted() | denominate(100))\n",
    )
    assert errors == []
    assert len(revealed) == 1
    assert "Chain[RunResult, CourseModel]" in revealed[0]


def test_misuse_of_cur_test_is_reported(tmp_path: Path) -> None:
    errors, _ = pyright(tmp_path, """
from crossgrade import CrossgradeTestCase

class TestOne(CrossgradeTestCase):
    def test_a(self) -> None:
        self.cur_test.score += 0.5
        self.cur_test.message = "good"
        self.cur_test.scroe = 0.5
        self.cur_test.score = "half"
        self.cur_test.message = 5
        self.cur_test = 0.5
""")
    assert len(errors) == 4, errors
    for error, problem in zip(errors, ("scroe", '"score"', '"message"', '"cur_test"')):
        assert problem in error
