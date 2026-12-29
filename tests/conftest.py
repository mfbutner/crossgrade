"""Run the real `python -m crossgrade` command on a small course and a submission.

Every test that uses `grade` runs twice, once locally and once in the built
Gradescope image, against the same expected results.
"""

import json
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import pytest

REPO = Path(__file__).parent.parent
IMAGE = "crossgrade-gradescope:test"

DECLARATION = """
from enum import StrEnum

import crossgrade


class Platforms(StrEnum):
    GRADESCOPE = crossgrade.GRADESCOPE
"""

PROJECTIONS = """
from crossgrade import gradescope_standard

PROJECTIONS = gradescope_standard(max_points=100)
"""

# Makes `import student` work inside a test body, the way a course does it.
SUITE_HEADER = """
import sys
import unittest
from pathlib import Path

import crossgrade
from crossgrade import (
    CrossgradeError, CrossgradeTestCase, StudentProgramError, UngradableError,
    UngradableInstructorError, UngradableSubmissionError, weight,
)


class StudentTestCase(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(cls.student_dir))

"""

type Files = Mapping[str, str | None]


@dataclass
class Outcome:
    exit_code: int
    stdout: str
    results: dict[str, Any]

    @property
    def tests(self) -> list[dict[str, Any]]:
        return self.results["tests"]

    def test(self, name: str) -> dict[str, Any]:
        (match,) = [test for test in self.tests if test["name"] == name]
        return match

    def assert_graded(self, score: float) -> None:
        assert self.exit_code == 0
        assert self.results["score"] == score, self.stdout
        # Gradescope withholds the score if any test is hidden, so the message has it.
        has_hidden = any(test["visibility"] == "hidden" for test in self.tests)
        assert self.results["output"] == (
            f"Autograder score: {score} / 100. Gradescope shows \"-\" for this until grades "
            "are published." if has_hidden else ""
        )
        for test in self.tests:
            if test["name"].endswith(" (hidden from students)"):
                assert test["visibility"] == "hidden"
                assert (test["score"], test["max_score"]) == (0, 0)
            else:
                assert test["visibility"] == "visible"

    def assert_ungradable(self, *instructor_sees: str) -> None:
        """A zero, a visible message, and nothing else the student can see."""
        assert self.exit_code == 0, self.stdout
        assert self.results["score"] == 0
        assert self.results["visibility"] == "visible"
        assert self.results["stdout_visibility"] == "hidden"
        assert "not a grade" in self.results["output"]
        for test in self.tests:
            assert (test["score"], test["max_score"]) == (0, 0)
            assert test["visibility"] == "hidden"
        for text in instructor_sees:
            assert text in self.tests[0]["output"]
            assert text in self.stdout

    def assert_instructor_fault(self, *instructor_sees: str) -> None:
        self.assert_ungradable(*instructor_sees)
        assert "not caused by your submission" in self.results["output"]
        assert "resubmit" not in self.results["output"]

    def assert_submission_fault(self, *instructor_sees: str) -> None:
        self.assert_ungradable(*instructor_sees)
        assert "resubmit" in self.results["output"]


def write_files(root: Path, files: Files) -> None:
    for name, content in files.items():
        if content is not None:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)


def write_course(course: Path, suite: str, files: Files = {}) -> None:
    write_files(course, {
        "platforms/__init__.py": DECLARATION,
        "platforms/gradescope/projections.py": PROJECTIONS,
        "platforms/common/tests/test_suite.py": SUITE_HEADER + suite,
    } | dict(files))


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in root.rglob("*") if path.is_file()}


class Grade(Protocol):
    def __call__(
        self, suite: str = "", *, student: str | None = None, course: Files = {},
        submission: Files = {}, prepare: Callable[[Path], object] | None = None,
    ) -> Outcome:
        """`prepare` is given the submission directory, to add what isn't plain text."""
        ...


def run_local(course: Path, root: Path, **env: str) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("CROSSGRADE_")}
    return subprocess.run(
        [sys.executable, "-m", "crossgrade"],
        cwd=course,
        env=clean | {"CROSSGRADE_GRADESCOPE_ROOT": str(root)} | env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
    )


def docker_run(*args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    """`docker run` with a limit on processes, so a fork storm stays in the container.

    Stopping the `docker` command leaves its container running, so this always
    removes the container too.
    """
    name = f"crossgrade-test-{uuid.uuid4().hex}"
    try:
        return subprocess.run(
            ["docker", "run", "--rm", "--name", name, "--pids-limit", "512", *args],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout,
        )
    finally:
        # Fails harmlessly if the container has already removed itself.
        subprocess.run(["docker", "rm", "--force", name], capture_output=True)


def run_docker(course: Path, root: Path) -> subprocess.CompletedProcess[str]:
    """Gradescope's documented local command, with the course mounted over the image's.

    The variables are ones Gradescope sets, which student processes must not see.
    """
    metadata = root / "metadata.json"  # Not where a submission's link could lead.
    metadata.write_text("HARNESS_SECRET")
    return docker_run(
        "-v", f"{metadata}:/autograder/submission_metadata.json:ro",
        "-e", "BASIC_AUTH=HARNESS_SECRET", "-e", "SUBMISSION_URL=HARNESS_SECRET",
        "-v", f"{root / 'submission'}:/autograder/submission",
        "-v", f"{root / 'results'}:/autograder/results",
        "-v", f"{course}:/crossgrade/course:ro",
        IMAGE, "/autograder/run_autograder",
    )


@pytest.fixture(scope="session")
def image() -> str:
    subprocess.run(
        ["docker", "build", "-q", "-t", IMAGE, "-f", "docker/gradescope/Dockerfile", "."],
        cwd=REPO, check=True,
    )
    return IMAGE


def make_grade(where: str, tmp_path: Path) -> Grade:
    def run(
        suite: str = "", *, student: str | None = None, course: Files = {},
        submission: Files = {}, prepare: Callable[[Path], object] | None = None,
    ) -> Outcome:
        course_dir, root = tmp_path / "course", tmp_path / "root"
        for directory in (course_dir, root):
            shutil.rmtree(directory, ignore_errors=True)
        (root / "submission").mkdir(parents=True)
        (root / "results").mkdir()
        write_course(course_dir, suite, course)
        write_files(root / "submission", {"student.py": student} | dict(submission))
        for path in (root / "submission").rglob("*"):
            path.chmod(0o755)  # Crossgrade must remove this, as Gradescope does.
        if prepare is not None:
            prepare(root / "submission")
        before = snapshot(root / "submission")

        done = (run_docker if where == "docker" else run_local)(course_dir, root)

        after = snapshot(root / "submission")
        assert after == before, "the submission the platform supplied was modified"
        results_path = root / "results" / "results.json"
        assert results_path.exists(), done.stdout
        return Outcome(done.returncode, done.stdout, json.loads(results_path.read_text()))

    return run


@pytest.fixture(params=["local", pytest.param("docker", marks=pytest.mark.docker)])
def grade(request: pytest.FixtureRequest, tmp_path: Path) -> Grade:
    where: str = request.param
    if where == "docker":
        request.getfixturevalue("image")
    return make_grade(where, tmp_path)


@pytest.fixture
def grade_in_docker(image: str, tmp_path: Path) -> Grade:
    """For what only the container can show. Mark the test with `docker`."""
    return make_grade("docker", tmp_path)


PRAIRIELEARN_IMAGE = "prairielearn/prairielearn:latest"
ELEMENT = REPO / "prairielearn" / "flexible-autograder-results"


class ElementError(Exception):
    """The element's `render()` raised, which PrairieLearn shows as its own error."""


@dataclass
class ResultsElement:
    """The PrairieLearn results element, running in PrairieLearn's own image."""

    process: subprocess.Popen[str]

    def render_feedback(
        self, feedback: Mapping[str, Any], *, element: str = "", manual_grading: bool = False,
        panel: str = "submission", files: Mapping[str, str] = {},
    ) -> str:
        """`feedback` is what PrairieLearn stores for a grading job, not just its results file."""
        assert self.process.stdin is not None and self.process.stdout is not None
        request = {
            "element": element or "<flexible-autograder-results></flexible-autograder-results>",
            "files": files,
            "data": {"panel": panel, "feedback": feedback, "manual_grading": manual_grading},
        }
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        response = json.loads(self.process.stdout.readline())
        if "error" in response:
            raise ElementError(response["error"])
        return response["html"]

    def render(
        self, results: Mapping[str, Any], *, element: str = "", manual_grading: bool = False,
        files: Mapping[str, str] = {},
    ) -> str:
        return self.render_feedback(
            {"succeeded": True, "results": results},
            element=element, manual_grading=manual_grading, files=files,
        )


@pytest.fixture(scope="session")
def results_element() -> Iterator[ResultsElement]:
    """One container for each test worker, because PrairieLearn's libraries take seconds to load."""
    name = f"crossgrade-test-{uuid.uuid4().hex}"
    command = [
        "docker", "run", "--rm", "--interactive", "--name", name, "--network", "none",
        "-v", f"{ELEMENT}:/element:ro",
        "-v", f"{REPO / 'tests' / 'render_in_prairielearn.py'}:/render_in_prairielearn.py:ro",
        "--entrypoint", "python3", PRAIRIELEARN_IMAGE, "/render_in_prairielearn.py",
    ]
    try:
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as process:
            yield ResultsElement(process)
            assert process.stdin is not None
            process.stdin.close()
            process.wait(timeout=60)
    finally:
        # Fails harmlessly if the container has already removed itself.
        subprocess.run(["docker", "rm", "--force", name], capture_output=True)
