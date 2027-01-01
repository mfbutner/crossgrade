"""Run the real `python -m crossgrade` command on a small course and a submission.

Every test that uses `grade` runs twice, once locally and once in the built
Gradescope image, against the same expected results. `grade_prairielearn` does the same for
PrairieLearn, and `grade_anywhere` runs all four. `grade_locally` runs both platforms without
the images, for what a container can't change.
"""

import base64
import fcntl
import json
import lzma
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import IO, Any, Literal, Protocol, override

import pytest

REPO = Path(__file__).parent.parent
IMAGE = "crossgrade-gradescope:test"
PL_IMAGE = "crossgrade-prairielearn:test"
C_TOOLS_IMAGE = "crossgrade-c-tools:test"

type Platform = Literal["gradescope", "prairielearn"]

DECLARATION = """
from enum import StrEnum

import crossgrade


class Platforms(StrEnum):
    GRADESCOPE = crossgrade.GRADESCOPE
"""

PL_DECLARATION = DECLARATION.replace("GRADESCOPE", "PRAIRIELEARN")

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


@dataclass
class PrairieLearnOutcome(Outcome):
    """Offers a PrairieLearn results file in Gradescope's terms, so that a test can check both.

    `written` is what was really in the file, after decompressing it.
    """

    written: dict[str, Any]

    @classmethod
    def read(cls, exit_code: int, stdout: str, results: dict[str, Any]) -> PrairieLearnOutcome:
        if "encoding" in results:
            packed = lzma.decompress(base64.b64decode(results["data"]))
            results = json.loads(packed) | {
                name: results[name] for name in ("score", "gradable") if name in results}
        tests: list[dict[str, Any]] = []
        if results.get("gradable") is False:
            tests.append({"name": "Why this run is ungradable", "output": results["traceback"]})
        for entry in results.get("tests", ()):
            for test in entry.get("tests", [entry]):
                output = [test.get("message", "")]
                for run in test.get("program_runs", ()):
                    output += [f"{name}:\n{value}" for name, value in run.items()]
                tests.append(test | {"output": "\n\n".join(output)})
        return cls(exit_code, stdout, {"output": results.get("message", ""), "tests": tests},
                   results)

    @override
    def assert_graded(self, score: float) -> None:
        assert self.exit_code == 0
        assert "gradable" not in self.written, self.stdout
        assert self.written["score"] == pytest.approx(score / 100, abs=1e-4), self.stdout

    @override
    def assert_ungradable(self, *instructor_sees: str) -> None:
        assert self.exit_code == 0, self.stdout
        assert self.written["gradable"] is False
        assert "score" not in self.written
        assert not any("score" in test or "points" in test for test in self.tests)
        for text in instructor_sees:
            assert text in self.written["traceback"]
            assert text in self.stdout

    @override
    def assert_instructor_fault(self, *instructor_sees: str) -> None:
        self.assert_ungradable(*instructor_sees)
        assert self.written["at_fault"] == "instructor"
        assert "resubmit" not in self.written["message"]

    @override
    def assert_submission_fault(self, *instructor_sees: str) -> None:
        self.assert_ungradable(*instructor_sees)
        assert self.written["at_fault"] == "submission"
        assert "resubmit" in self.written["message"]


def write_files(root: Path, files: Files) -> None:
    for name, content in files.items():
        if content is not None:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)


def write_course(
    course: Path, suite: str, files: Files = {}, platform: Platform = "gradescope",
) -> None:
    on_gradescope = platform == "gradescope"
    write_files(course, {
        "platforms/__init__.py": DECLARATION if on_gradescope else PL_DECLARATION,
        "platforms/gradescope/projections.py": PROJECTIONS if on_gradescope else None,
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


def run_local(
    course: Path, root: Path, *, platform: Platform = "gradescope", **env: str,
) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("CROSSGRADE_")}
    return subprocess.run(
        [sys.executable, "-m", "crossgrade"],
        cwd=course,
        env=clean | {f"CROSSGRADE_{platform.upper()}_ROOT": str(root)} | env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
    )


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Path]:
    """The usual directory, except that container tests take turns with a few fixed paths.

    Docker Desktop on WSL keeps a mount for every path a container was ever given, until WSL
    restarts. After about 25,000, no container can start. It reuses the mount when a path is
    used again, even for a new directory.
    """
    if request.node.get_closest_marker("docker") is None:
        yield tmp_path
        return
    shared = Path(tempfile.gettempdir()) / f"crossgrade-tests-{os.getuid()}"
    shared.mkdir(mode=0o700, exist_ok=True)
    with lock_first_free(shared) as lock:
        directory = Path(lock.name).with_suffix("")
        if directory.exists():  # A test run was killed.
            directory.rename(tmp_path / "left-by-a-killed-run")
        directory.mkdir(mode=0o700)
        try:
            yield directory
        finally:
            # Pytest deletes it later. Root can own what is in it, but not the directory itself.
            directory.rename(tmp_path / "test")


def lock_first_free(directory: Path) -> IO[str]:
    """Lock a file that no other test is using. Closing it unlocks it."""
    for number in count():
        lock = (directory / f"{number}.lock").open("w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
        else:
            return lock
    raise AssertionError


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


def run_docker_prairielearn(course: Path, root: Path) -> subprocess.CompletedProcess[str]:
    """The way PrairieLearn does, except that the tests can't be modified."""
    (root / "tests").mkdir()
    return docker_run(
        "--network", "none", "-v", f"{root}:/grade", "-v", f"{course}:/grade/tests:ro", PL_IMAGE,
    )


def build(image: str, platform: Platform) -> str:
    subprocess.run(
        ["docker", "build", "-q", "-t", image, "-f", f"docker/{platform}/Dockerfile", "."],
        cwd=REPO, check=True,
    )
    return image


@pytest.fixture(scope="session")
def image() -> str:
    return build(IMAGE, "gradescope")


@pytest.fixture(scope="session")
def pl_image() -> str:
    return build(PL_IMAGE, "prairielearn")


@pytest.fixture(scope="session")
def c_tools() -> str:
    """This takes 15 to 25 minutes if docker/c_tools has changed since it was published."""
    subprocess.run(["scripts/get-c-tools"], cwd=REPO, check=True)
    return C_TOOLS_IMAGE


def make_grade(where: str, tmp_path: Path, platform: Platform = "gradescope") -> Grade:
    on_gradescope = platform == "gradescope"
    name = "submission" if on_gradescope else "student"
    in_docker = run_docker if on_gradescope else run_docker_prairielearn

    def run(
        suite: str = "", *, student: str | None = None, course: Files = {},
        submission: Files = {}, prepare: Callable[[Path], object] | None = None,
    ) -> Outcome:
        course_dir, root = tmp_path / "course", tmp_path / "root"
        for directory in (course_dir, root):
            shutil.rmtree(directory, ignore_errors=True)
        supplied = root / name
        supplied.mkdir(parents=True)
        (root / "results").mkdir()
        write_course(course_dir, suite, course, platform)
        write_files(supplied, {"student.py": student} | dict(submission))
        for path in supplied.rglob("*"):
            path.chmod(0o755)  # Crossgrade must remove this, as the platforms do.
        if prepare is not None:
            prepare(supplied)
        before = snapshot(supplied)

        done = (
            in_docker(course_dir, root) if where == "docker"
            else run_local(course_dir, root, platform=platform)
        )

        after = snapshot(supplied)
        assert after == before, "the submission the platform supplied was modified"
        results_path = root / "results" / "results.json"
        assert results_path.exists(), done.stdout
        results = json.loads(results_path.read_text())
        if on_gradescope:
            assert results["output_format"] == "text", "student output would be read as HTML"
        kind = Outcome if on_gradescope else PrairieLearnOutcome.read
        return kind(done.returncode, done.stdout, results)

    return run


@pytest.fixture(params=["local", pytest.param("docker", marks=pytest.mark.docker)])
def grade(request: pytest.FixtureRequest, tmp_path: Path) -> Grade:
    where: str = request.param
    if where == "docker":
        request.getfixturevalue("image")
    return make_grade(where, tmp_path)


PRAIRIELEARN_RUNS = [
    pytest.param(("prairielearn", "local"), id="prairielearn-local"),
    pytest.param(("prairielearn", "docker"), id="prairielearn-docker", marks=pytest.mark.docker),
]


@pytest.fixture(params=[
    pytest.param(("gradescope", "local"), id="gradescope-local"),
    pytest.param(("gradescope", "docker"), id="gradescope-docker", marks=pytest.mark.docker),
    *PRAIRIELEARN_RUNS,
])
def grade_anywhere(request: pytest.FixtureRequest, tmp_path: Path) -> Grade:
    """For what is the same on every platform."""
    platform, where = request.param
    if where == "docker":
        request.getfixturevalue("image" if platform == "gradescope" else "pl_image")
    return make_grade(where, tmp_path, platform)


@pytest.fixture(params=["gradescope", "prairielearn"])
def grade_locally(request: pytest.FixtureRequest, tmp_path: Path) -> Grade:
    """For what is the same on every platform and doesn't depend on the container."""
    return make_grade("local", tmp_path, request.param)


@pytest.fixture
def grade_locally_on_gradescope(tmp_path: Path) -> Grade:
    return make_grade("local", tmp_path)


class GradePrairieLearn(Protocol):
    def __call__(
        self, suite: str = "", *, student: str | None = None, course: Files = {},
        submission: Files = {},
    ) -> PrairieLearnOutcome: ...


def make_grade_prairielearn(where: str, tmp_path: Path) -> GradePrairieLearn:
    grade = make_grade(where, tmp_path, "prairielearn")

    def run(
        suite: str = "", *, student: str | None = None, course: Files = {},
        submission: Files = {},
    ) -> PrairieLearnOutcome:
        outcome = grade(suite, student=student, course=course, submission=submission)
        assert isinstance(outcome, PrairieLearnOutcome)
        return outcome

    return run


@pytest.fixture(params=PRAIRIELEARN_RUNS)
def grade_prairielearn(request: pytest.FixtureRequest, tmp_path: Path) -> GradePrairieLearn:
    _, where = request.param
    if where == "docker":
        request.getfixturevalue("pl_image")
    return make_grade_prairielearn(where, tmp_path)


@pytest.fixture
def grade_prairielearn_locally(tmp_path: Path) -> GradePrairieLearn:
    """For what doesn't depend on the container."""
    return make_grade_prairielearn("local", tmp_path)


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
