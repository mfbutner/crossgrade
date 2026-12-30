"""The shipped examples are graded correctly, locally and in images built from them."""

import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from conftest import IMAGE, PL_IMAGE, REPO, docker_run, run_local

EXAMPLES = REPO / "examples"
GRADESCOPE_ONLY = EXAMPLES / "gradescope"
BOTH = EXAMPLES / "both_platforms_c"
QUESTION = BOTH / "questions" / "total"

# The percentage, the tests' results, and what the student is told about the whole run.
EXPECTED = {
    (GRADESCOPE_ONLY, "passing"): (100, {"passed"}, ""),
    (GRADESCOPE_ONLY, "partly_failing"): (60, {"passed", "failed"}, ""),
    (GRADESCOPE_ONLY, "ungradable"): (0, {"failed"}, "stats.py is not valid Python"),
    (QUESTION, "passing"): (100, {"passed"}, ""),
    (QUESTION, "hostile"): (75, {"passed", "failed"}, ""),
    (QUESTION, "wrong_sum"): (0, {"failed"}, ""),
    (QUESTION, "does_not_compile"): (0, {"failed"}, "undeclared"),
}
ON_BOTH = [fixture for example, fixture in EXPECTED if example == QUESTION]


def course_of(example: Path) -> Path:
    return example / "tests" if example == QUESTION else example


def check(results_path: Path, example: Path, fixture: str) -> None:
    results = json.loads(results_path.read_text())
    score, statuses, output = EXPECTED[example, fixture]
    assert results["score"] == score
    assert {test["status"] for test in results["tests"]} == statuses
    assert output in results["output"]
    if fixture == "wrong_sum":
        shown, hidden = results["tests"][:2]
        assert "Your instructor has hidden the details" in shown["output"]
        assert "stdin" not in shown["output"]
        assert hidden["visibility"] == "hidden"
        assert "stdout:\n999" in hidden["output"]


def check_prairielearn(results_path: Path, fixture: str) -> None:
    results = json.loads(results_path.read_text())
    score, statuses, message = EXPECTED[QUESTION, fixture]
    if fixture == "does_not_compile":
        assert (results["gradable"], results["at_fault"]) == (False, "submission")
        assert message in results["message"]
        return
    assert results["score"] == score / 100
    assert {test["status"] for test in results["tests"]} == statuses
    if fixture == "wrong_sum":
        (run,) = results["tests"][0]["program_runs"]
        assert run["stdout"] == {"value": "999\n", "hidden": True}


@pytest.mark.parametrize(("example", "fixture"), EXPECTED)
def test_the_example_locally(tmp_path: Path, example: Path, fixture: str) -> None:
    root = tmp_path / fixture
    shutil.copytree(example / "fixtures" / fixture, root)
    run_local(course_of(example), root)
    check(root / "results" / "results.json", example, fixture)


@pytest.mark.parametrize("fixture", ON_BOTH)
def test_the_question_locally(tmp_path: Path, fixture: str) -> None:
    root = tmp_path / fixture
    shutil.copytree(QUESTION / "fixtures" / fixture, root)
    run_local(QUESTION / "tests", root, platform="prairielearn")
    check_prairielearn(root / "results" / "results.json", fixture)


def build_example(name: str, dockerfile: Path) -> str:
    """Build it from the base images under test, not from ones this computer already had."""
    tag = f"{name}:test"
    content = dockerfile.read_text()
    for base, tested in (("crossgrade-gradescope", IMAGE), ("crossgrade-prairielearn", PL_IMAGE)):
        content = content.replace(f"FROM {base}\n", f"FROM {tested}\n")
    assert ":test\n" in content
    subprocess.run(["docker", "build", "-q", "-t", tag, "-f", "-", "."],
                   input=content, text=True, cwd=dockerfile.parent, check=True)
    return tag


@pytest.mark.docker
@pytest.mark.parametrize(("example", "dockerfile"), [
    (GRADESCOPE_ONLY, GRADESCOPE_ONLY / "Dockerfile"), (QUESTION, BOTH / "gradescope.Dockerfile"),
])
def test_the_example_image(
    tmp_path: Path, image: str, example: Path, dockerfile: Path,
) -> None:
    example_image = build_example(f"crossgrade-example-{example.name}-gradescope", dockerfile)
    for fixture in [fixture for each, fixture in EXPECTED if each == example]:
        results = tmp_path / fixture
        results.mkdir()
        docker_run(
            "-v", f"{example / 'fixtures' / fixture / 'submission'}:/autograder/submission",
            "-v", f"{results}:/autograder/results",
            example_image, "/autograder/run_autograder",
        ).check_returncode()
        check(results / "results.json", example, fixture)
        if fixture == "hostile":
            text = (results / "results.json").read_text()
            assert text.count("results.json: Permission denied") == 1
            assert "TestTotal" not in text


@pytest.mark.docker
def test_the_question_image(tmp_path: Path, pl_image: str) -> None:
    grader = build_example(
        "crossgrade-example-total-prairielearn", BOTH / "prairielearn.Dockerfile")
    for fixture in ON_BOTH:
        root = tmp_path / fixture
        (root / "results").mkdir(parents=True)
        shutil.copytree(QUESTION / "tests", root / "tests")
        shutil.copytree(QUESTION / "fixtures" / fixture / "student", root / "student")
        docker_run("--network", "none", "-v", f"{root}:/grade", grader).check_returncode()
        check_prairielearn(root / "results" / "results.json", fixture)
        if fixture == "hostile":
            text = (root / "results" / "results.json").read_text()
            assert text.count("results.json: Permission denied") == 1
            assert "TestTotal" not in text


@pytest.mark.docker
def test_gradescopes_own_scripts_still_have_their_python(image: str) -> None:
    done = docker_run(
        image, "bash", "-c",
        "python3 -c 'import sys, requests, grequests; print(sys.version_info[:2])' && "
        "python3 -m py_compile /autograder/harness.py /autograder/update_harness.py",
    )
    assert done.returncode == 0, done.stdout
    assert "(3, 10)" in done.stdout.splitlines()  # Among warnings, in either order.


@pytest.mark.docker
def test_a_container_that_times_out_is_removed(image: str) -> None:
    label = f"crossgrade-timeout={uuid.uuid4().hex}"
    with pytest.raises(subprocess.TimeoutExpired):
        docker_run("--label", label, image, "sleep", "100", timeout=5)
    left = subprocess.run(["docker", "ps", "--all", "--quiet", "--filter", f"label={label}"],
                          capture_output=True, text=True, check=True)
    assert left.stdout == ""
