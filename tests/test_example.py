"""The shipped example is graded correctly, locally and in an image built from it."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import IMAGE, REPO, run_local

EXAMPLE = REPO / "examples" / "gradescope"
EXAMPLE_IMAGE = "crossgrade-gradescope-example:test"
EXPECTED = {
    "passing": (100, {"passed"}, ""),
    "partly_failing": (60, {"passed", "failed"}, ""),
    "ungradable": (0, {"failed"}, "stats.py is not valid Python"),
}


def check(results_path: Path, fixture: str) -> None:
    results = json.loads(results_path.read_text())
    score, statuses, output = EXPECTED[fixture]
    assert results["score"] == score
    assert {test["status"] for test in results["tests"]} == statuses
    assert output in results["output"]


@pytest.mark.parametrize("fixture", EXPECTED)
def test_the_example_locally(tmp_path: Path, fixture: str) -> None:
    root = tmp_path / fixture
    shutil.copytree(EXAMPLE / "fixtures" / fixture, root)
    run_local(EXAMPLE, root)
    check(root / "results" / "results.json", fixture)


@pytest.mark.docker
def test_the_example_image(tmp_path: Path, image: str) -> None:
    dockerfile = (EXAMPLE / "Dockerfile").read_text().replace(
        "FROM crossgrade-gradescope\n", f"FROM {IMAGE}\n")
    subprocess.run(["docker", "build", "-q", "-t", EXAMPLE_IMAGE, "-f", "-", "."],
                   input=dockerfile, text=True, cwd=EXAMPLE, check=True)
    for fixture in EXPECTED:
        results = tmp_path / fixture
        results.mkdir()
        subprocess.run([
            "docker", "run", "--rm",
            "-v", f"{EXAMPLE / 'fixtures' / fixture / 'submission'}:/autograder/submission",
            "-v", f"{results}:/autograder/results",
            EXAMPLE_IMAGE, "/autograder/run_autograder"], check=True)
        check(results / "results.json", fixture)


@pytest.mark.docker
def test_gradescopes_own_scripts_still_have_their_python(image: str) -> None:
    done = subprocess.run(
        ["docker", "run", "--rm", image, "bash", "-c",
         "python3 -c 'import sys, requests, grequests; print(sys.version_info[:2])' && "
         "python3 -m py_compile /autograder/harness.py /autograder/update_harness.py"],
        capture_output=True, text=True,
    )
    assert done.stdout.strip() == "(3, 10)", done.stderr
