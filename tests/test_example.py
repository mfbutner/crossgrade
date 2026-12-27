"""The shipped examples are graded correctly, locally and in images built from them."""

import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from conftest import IMAGE, REPO, docker_run, run_local

EXAMPLES = REPO / "examples"
EXPECTED = {
    ("gradescope", "passing"): (100, {"passed"}, ""),
    ("gradescope", "partly_failing"): (60, {"passed", "failed"}, ""),
    ("gradescope", "ungradable"): (0, {"failed"}, "stats.py is not valid Python"),
    ("gradescope_c", "passing"): (100, {"passed"}, ""),
    ("gradescope_c", "hostile"): (75, {"passed", "failed"}, ""),
    ("gradescope_c", "wrong_sum"): (0, {"failed"}, ""),
    ("gradescope_c", "does_not_compile"): (0, {"failed"}, "undeclared"),
}


def check(results_path: Path, course: str, fixture: str) -> None:
    results = json.loads(results_path.read_text())
    score, statuses, output = EXPECTED[course, fixture]
    assert results["score"] == score
    assert {test["status"] for test in results["tests"]} == statuses
    assert output in results["output"]
    if fixture == "wrong_sum":
        shown, hidden = results["tests"][:2]
        assert "Your instructor has hidden the details" in shown["output"]
        assert "stdin" not in shown["output"]
        assert hidden["visibility"] == "hidden"
        assert "stdout:\n999" in hidden["output"]


@pytest.mark.parametrize(("course", "fixture"), EXPECTED)
def test_the_example_locally(tmp_path: Path, course: str, fixture: str) -> None:
    root = tmp_path / fixture
    shutil.copytree(EXAMPLES / course / "fixtures" / fixture, root)
    run_local(EXAMPLES / course, root)
    check(root / "results" / "results.json", course, fixture)


@pytest.mark.docker
@pytest.mark.parametrize("course", sorted({course for course, _ in EXPECTED}))
def test_the_example_image(tmp_path: Path, image: str, course: str) -> None:
    example_image = f"crossgrade-{course.replace('_', '-')}-example:test"
    dockerfile = (EXAMPLES / course / "Dockerfile").read_text().replace(
        "FROM crossgrade-gradescope\n", f"FROM {IMAGE}\n")
    subprocess.run(["docker", "build", "-q", "-t", example_image, "-f", "-", "."],
                   input=dockerfile, text=True, cwd=EXAMPLES / course, check=True)
    for fixture in [fixture for name, fixture in EXPECTED if name == course]:
        results = tmp_path / fixture
        results.mkdir()
        submission = EXAMPLES / course / "fixtures" / fixture / "submission"
        docker_run(
            "-v", f"{submission}:/autograder/submission",
            "-v", f"{results}:/autograder/results",
            example_image, "/autograder/run_autograder",
        ).check_returncode()
        check(results / "results.json", course, fixture)
        if fixture == "hostile":
            text = (results / "results.json").read_text()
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
