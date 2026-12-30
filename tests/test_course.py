"""How a course is set up, and what happens when it's set up wrong."""

import subprocess
import sys
from pathlib import Path

import pytest

from conftest import (
    DECLARATION, PROJECTIONS, SUITE_HEADER, Grade, docker_run, run_local, write_files,
)

PASSING = """
class TestPass(CrossgradeTestCase):
    def test_a(self): print("A TEST RAN")
"""


def test_max_points_sets_the_scale(grade: Grade) -> None:
    outcome = grade(PASSING, course={
        "platforms/gradescope/projections.py": PROJECTIONS.replace("100", "40")})
    outcome.assert_graded(40)
    assert outcome.test("test_a")["max_score"] == 40


@pytest.mark.parametrize(("course", "message"), [
    ({"platforms/gradscope/tests/test_x.py": ""}, "gradscope"),
    ({"platforms/__init__.py": None}, "platforms/__init__.py"),
    ({"platforms/__init__.py": "import no_such_module"}, "no_such_module"),
    ({"platforms/__init__.py": ""}, "StrEnum"),
    ({"platforms/__init__.py": DECLARATION.replace("GRADESCOPE", "PRAIRIELEARN")},
     "support for: prairielearn"),
    ({"platforms/gradescope/projections.py": None}, "gradescope_standard"),
    ({"platforms/gradescope/projections.py": "X = 1"}, "PROJECTIONS"),
    ({"platforms/gradescope/projections.py": "PROJECTIONS = 100"}, "ProjectionSet"),
    ({"platforms/gradescope/projections.py": "PROJECTIONS = undefined"}, "NameError"),
    ({"platforms/gradescope/projections.py": PROJECTIONS.replace("max_points=100", "")},
     "max_points"),
    ({"platforms/gradescope/projections.py": PROJECTIONS.replace("100", "'100'")},
     "max_points"),
])
def test_a_misconfigured_course_stops_before_any_test(
    grade: Grade, course: dict[str, str | None], message: str,
) -> None:
    outcome = grade(PASSING, course=course)
    outcome.assert_instructor_fault(message)
    assert "\nA TEST RAN" not in outcome.stdout


def test_a_declared_platform_needs_no_directory(grade: Grade) -> None:
    grade(PASSING, course={
        "platforms/__init__.py": DECLARATION + "    CANVAS = 'canvas'\n",
    }).assert_graded(100)


def test_other_platforms_are_not_imported(grade: Grade) -> None:
    grade(PASSING, course={
        "platforms/__init__.py": DECLARATION + "    CANVAS = 'canvas'\n",
        "platforms/canvas/__init__.py": "raise RuntimeError",
        "platforms/canvas/tests/test_x.py": "raise RuntimeError",
    }).assert_graded(100)


CHAIN_HEADER = """
from dataclasses import replace

from crossgrade.projection.common import denominate, sum_weighted
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.projection.transform import start
from crossgrade.targets.gradescope import GradescopeModel, gradescope_ungradable

def broken(model): raise KeyError("curve table")
def curve(model): return replace(model, total_score=model.total_score / 2)

ungradable = start(GradescopeModel) | gradescope_ungradable()
"""


def test_a_course_can_replace_a_step(grade: Grade) -> None:
    grade(PASSING, course={"platforms/gradescope/projections.py": CHAIN_HEADER + """
PROJECTIONS = ProjectionSet(
    start(GradescopeModel) | sum_weighted() | curve | denominate(100), ungradable)
"""}).assert_graded(50)


@pytest.mark.parametrize(("chains", "message"), [
    ("start(GradescopeModel) | sum_weighted(), ungradable", "total_score_in_points"),
    ("start(GradescopeModel) | denominate(100), ungradable", "total_score"),
    ("start(GradescopeModel) | sum_weighted() | broken | denominate(100), ungradable",
     "in broken"),
    ("start(GradescopeModel) | broken, start(GradescopeModel) | broken", "in broken"),
])
def test_a_broken_chain_never_produces_a_grade(
    grade: Grade, chains: str, message: str,
) -> None:
    outcome = grade(PASSING, course={
        "platforms/gradescope/projections.py":
            CHAIN_HEADER + f"PROJECTIONS = ProjectionSet({chains})"})
    outcome.assert_instructor_fault(message)


def make_course(directory: Path, suite: str = PASSING) -> Path:
    write_files(directory, {
        "platforms/__init__.py": DECLARATION,
        "platforms/gradescope/projections.py": PROJECTIONS,
        "platforms/common/tests/test_suite.py": SUITE_HEADER + suite,
    })
    return directory


def test_no_platform_exits_nonzero_and_names_the_variables(tmp_path: Path) -> None:
    done = run_local(make_course(tmp_path), tmp_path, CROSSGRADE_GRADESCOPE_ROOT="")
    assert done.returncode != 0
    assert "CROSSGRADE_PLATFORM" in done.stdout
    assert "CROSSGRADE_GRADESCOPE_ROOT" in done.stdout
    assert "CROSSGRADE_PRAIRIELEARN_ROOT" in done.stdout
    assert "Traceback" not in done.stdout


def test_a_platform_that_does_not_match_the_root_exits_nonzero(tmp_path: Path) -> None:
    done = run_local(make_course(tmp_path), tmp_path, CROSSGRADE_PLATFORM="prairielearn")
    assert done.returncode != 0
    assert "prairielearn" in done.stdout
    assert "Traceback" not in done.stdout


def test_an_unknown_platform_exits_nonzero(tmp_path: Path) -> None:
    done = run_local(make_course(tmp_path), tmp_path, CROSSGRADE_PLATFORM="canvas")
    assert done.returncode != 0
    assert "'canvas'" in done.stdout
    assert "Traceback" not in done.stdout


def test_naming_two_platforms_exits_nonzero(tmp_path: Path) -> None:
    done = run_local(
        make_course(tmp_path), tmp_path, CROSSGRADE_PRAIRIELEARN_ROOT=str(tmp_path))
    assert done.returncode != 0
    assert "CROSSGRADE_GRADESCOPE_ROOT and CROSSGRADE_PRAIRIELEARN_ROOT" in done.stdout


def test_a_root_that_does_not_exist_exits_nonzero(tmp_path: Path) -> None:
    done = run_local(make_course(tmp_path), tmp_path / "typo")
    assert done.returncode != 0
    assert "typo" in done.stdout
    assert "Traceback" not in done.stdout


def test_a_root_without_a_submission_is_ungradable(tmp_path: Path) -> None:
    done = run_local(make_course(tmp_path), tmp_path)
    assert done.returncode == 0
    assert "no submission directory" in (tmp_path / "results/results.json").read_text()


def test_the_tests_directory_can_be_stated(tmp_path: Path) -> None:
    course = make_course(tmp_path / "course")
    (tmp_path / "root/submission").mkdir(parents=True)
    done = run_local(tmp_path, tmp_path / "root", CROSSGRADE_TESTS_DIR=str(course))
    assert '"score": 100' in (tmp_path / "root/results/results.json").read_text(), done.stdout


def test_a_crashed_run_does_not_leave_the_previous_result(tmp_path: Path) -> None:
    (tmp_path / "submission").mkdir()
    run_local(make_course(tmp_path), tmp_path)
    assert (tmp_path / "results/results.json").exists()
    make_course(tmp_path, "import os; os._exit(3)")
    run_local(tmp_path, tmp_path)
    assert not (tmp_path / "results/results.json").exists()


LEAVES_A_FILE = """
class TestStale(CrossgradeTestCase):
    def test_a(self):
        self.assertTrue(self.student_dir.is_absolute())
        self.assertFalse((self.student_dir / "a.out").exists())
        (self.student_dir / "a.out").write_text("compiled")
"""


def test_a_second_run_does_not_see_the_first_runs_files(tmp_path: Path) -> None:
    (tmp_path / "submission").mkdir()
    course = make_course(tmp_path, LEAVES_A_FILE)
    for _ in range(2):
        done = run_local(course, tmp_path)
        assert '"score": 100' in (tmp_path / "results/results.json").read_text(), done.stdout
    assert list((tmp_path / "submission").iterdir()) == []


@pytest.mark.docker
def test_a_second_run_in_one_container_starts_clean(tmp_path: Path, image: str) -> None:
    course = make_course(tmp_path / "course", LEAVES_A_FILE)
    run = "/autograder/run_autograder && grep '\"score\": 100' /autograder/results/results.json"
    done = docker_run(
        "-v", f"{course}:/crossgrade/course:ro", image, "bash", "-c",
        f"mkdir -p /autograder/submission /autograder/results && {run} && "
        f"test -e /student/submission/a.out && {run}",
    )
    assert done.returncode == 0, done.stdout


@pytest.mark.parametrize("suite", [PASSING, """
class TestUsesDir(StudentTestCase):
    def test_a(self): pass
    def test_b(self): pass
"""])
def test_plain_unittest_explains_the_supported_command(tmp_path: Path, suite: str) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "unittest", "platforms.common.tests.test_suite"],
        cwd=make_course(tmp_path, suite), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True,
    )
    assert done.returncode != 0
    assert done.stdout.count("python -m crossgrade") == 1
