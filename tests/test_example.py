"""The shipped examples are graded correctly, locally and in images built from them."""

import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from conftest import (
    C_TOOLS_IMAGE, IMAGE, PL_IMAGE, REPO, Platform, docker_run, run_local, write_course,
    write_files,
)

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
    content = content.replace("--from=crossgrade-c-tools ", f"--from={C_TOOLS_IMAGE} ")
    subprocess.run(["docker", "build", "-q", "-t", tag, "-f", "-", "."],
                   input=content, text=True, cwd=dockerfile.parent, check=True)
    return tag


@pytest.mark.docker
@pytest.mark.parametrize(("example", "dockerfile"), [
    (GRADESCOPE_ONLY, GRADESCOPE_ONLY / "Dockerfile"), (QUESTION, BOTH / "gradescope.Dockerfile"),
])
def test_the_example_image(
    tmp_path: Path, image: str, c_tools: str, example: Path, dockerfile: Path,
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
def test_the_question_image(tmp_path: Path, pl_image: str, c_tools: str) -> None:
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


USES_THE_TOOLS = """
CHECKS = "-std=c23 -pedantic-errors -Wall -Werror -fsanitize=address,undefined"
TIDY = "--config={Checks: '-*,bugprone-integer-division', WarningsAsErrors: '*'}"

class TestTools(CrossgradeTestCase):
    def output(self, command):
        return self.run_student_program(command, timeout=30).stdout

    def test_c23(self):
        for compiler in ("gcc", "clang"):
            self.compile_student_program(f"{compiler} {CHECKS} new.c -o c")
            self.assertEqual(self.output("./c"), "24\\n")

    def test_cpp23(self):
        for compiler in ("g++", "clang++"):
            for options in (CHECKS.replace("c23", "c++23"), "-std=c++23 -static"):
                self.compile_student_program(f"{compiler} {options} new.cpp -o cpp")
                self.assertEqual(self.output("./cpp"), "[1, 2] 3 23\\n")

    def test_cmake_and_make(self):
        for compiler in ("g++", "clang++"):
            self.compile_student_program(
                f"cmake -S . -B {compiler} -DCMAKE_CXX_COMPILER={compiler}")
            self.compile_student_program(f"make -C {compiler}")
            self.assertEqual(self.output(f"{compiler}/new"), "[1, 2] 3 23\\n")
            self.assertIn("100% tests passed", self.output(f"ctest --test-dir {compiler}"))

    def test_gdb(self):
        for compiler in ("g++", "clang++"):
            self.compile_student_program(f"{compiler} -std=c++23 -g -O0 crash.cpp -o crash")
            shown = self.output(
                "gdb -q -batch -ex run -ex backtrace -ex 'print numbers' ./crash")
            self.assertIn("SIGSEGV", shown)
            self.assertIn("crash.cpp:5", shown)
            self.assertIn("= std::vector of length 2, capacity 2 = {4, 5}", shown)

    def test_clang_tidy(self):
        self.compile_student_program(["clang-tidy", TIDY, "new.cpp", "--", "-std=c++23"])
        with self.assertRaisesRegex(StudentProgramError, "bugprone-integer-division"):
            self.compile_student_program(["clang-tidy", TIDY, "lint.c", "--", "-std=c23"])
"""
USES_THE_TOOLS_FILES = {
    "new.c": r"""
#include <stdio.h>
constexpr int digits[] = {0b10, 4};
int main() {
    auto first = digits;
    if (first == nullptr) return 1;
    static const unsigned char self[] = {
#embed "new.c" limit(1)
    };
    printf("%d%d\n", first[0], first[self[0] == '\n']);
}
""",
    "new.cpp": r"""
#include <expected>
#include <flat_map>
#include <print>
#include <vector>
struct Counter {
    int count = 2;
    int next(this Counter self) { return self.count + 1; }
};
std::expected<int, int> parse() { return 23; }
int main() {
    std::flat_map<int, int> map{{1, 2}};
    std::println("{} {} {}", std::vector{1, map[1]}, Counter{}.next(), parse().value());
}
""",
    "crash.cpp": r"""
#include <vector>
int main() {
    std::vector<int> numbers{4, 5};
    *static_cast<volatile int *>(nullptr) = numbers[0];
}
""",
    "lint.c": "double half(int n) { return n / 2; }\n",
    # A test's own --config must win over what a student submits.
    ".clang-tidy": "Checks: '-*'\n",
    "CMakeLists.txt": r"""
cmake_minimum_required(VERSION 4.0)
project(New LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_executable(new new.cpp)
enable_testing()
add_test(NAME runs COMMAND new)
""",
}


@pytest.mark.docker
@pytest.mark.parametrize("platform", ["gradescope", "prairielearn"])
def test_students_can_use_every_c_tool(
    tmp_path: Path, image: str, pl_image: str, c_tools: str, platform: Platform,
) -> None:
    grader = build_example(
        f"crossgrade-example-total-{platform}", BOTH / f"{platform}.Dockerfile")
    course, root = tmp_path / "course", tmp_path / "root"
    write_course(course, USES_THE_TOOLS, platform=platform)
    on_gradescope = platform == "gradescope"
    write_files(root / ("submission" if on_gradescope else "student"), USES_THE_TOOLS_FILES)
    (root / "results").mkdir()
    if on_gradescope:
        done = docker_run(
            "-v", f"{course}:/crossgrade/course:ro",
            "-v", f"{root / 'submission'}:/autograder/submission",
            "-v", f"{root / 'results'}:/autograder/results",
            grader, "/autograder/run_autograder",
        )
    else:
        course.rename(root / "tests")
        done = docker_run("--network", "none", "-v", f"{root}:/grade", grader)
    results = json.loads((root / "results" / "results.json").read_text())
    assert results["score"] == (100 if on_gradescope else 1), done.stdout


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
