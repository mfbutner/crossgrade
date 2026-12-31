"""What a PrairieLearn run reads and writes, and what the results element makes of it."""

import base64
import json
import lzma
import random
import shutil
import string
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from conftest import (
    PL_DECLARATION, GradePrairieLearn, PrairieLearnOutcome, ResultsElement, docker_run,
    run_local, write_course, write_files,
)
from crossgrade.emit import to_json
from crossgrade.targets import prairielearn_results
from crossgrade.targets.prairielearn_results import (
    PLDiff, PLProgramRun, PLResults, PLTest, to_bytes,
)
from test_results_element import text

PASSING = """
class TestPass(CrossgradeTestCase):
    def test_a(self): print("A TEST RAN")
"""
DOUBLES = "print(int(input()) * 2)\n"
PROJECTIONS = "platforms/prairielearn/projections.py"
PL_TESTS = "platforms/prairielearn/tests/test_pl.py"


# Scores


def test_a_question_needs_no_projections(grade_prairielearn: GradePrairieLearn) -> None:
    outcome = grade_prairielearn("""
class TestMixed(CrossgradeTestCase):
    @weight(0.75)
    def test_right(self): pass
    def test_wrong(self): self.fail("wrong")
""")
    assert outcome.written == {
        "score": 0.75,
        "tests": [
            {"name": "test_right", "status": "passed", "score": 1.0},
            {"name": "test_wrong", "status": "failed", "score": 0.0, "message": "wrong"},
        ],
    }


def test_max_points_changes_only_what_is_shown(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn_locally("""
class TestMixed(CrossgradeTestCase):
    @weight(0.75)
    def test_right(self): pass
    def test_wrong(self): self.fail("wrong")
""", course={PROJECTIONS: "from crossgrade import prairielearn_standard\n"
                          "PROJECTIONS = prairielearn_standard(max_points=20)\n"})
    assert (outcome.written["score"], outcome.written["points"]) == (0.75, 15)
    assert outcome.written["max_points"] == 20
    assert [(t["points"], t["max_points"]) for t in outcome.tests] == [(15, 15), (0, 5)]


@pytest.mark.parametrize("each", [0.3333333335, 0.3333333332])
def test_rounding_error_in_the_weights_still_gives_exactly_full_marks(
    grade_prairielearn_locally: GradePrairieLearn, each: float,
) -> None:
    """PrairieLearn refuses a score over 1, and some assessments give credit only for 1."""
    outcome = grade_prairielearn_locally("class TestThirds(CrossgradeTestCase):\n" + "".join(
        f"    @weight({each})\n    def test_{name}(self): pass\n" for name in "abc"))
    assert outcome.written["score"] == 1


CHAIN = """
from dataclasses import replace

from crossgrade.projection.common import sum_weighted
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.projection.transform import start
from crossgrade.targets.prairielearn import PrairieLearnModel

def broken(model): raise KeyError("curve table")
def points(value):
    return lambda model: replace(
        model, tests=tuple(replace(test, points=value) for test in model.tests))
def total(value): return lambda model: replace(model, total_score=value)

ungradable = start(PrairieLearnModel)
"""


@pytest.mark.parametrize(("chains", "message"), [
    ("start(PrairieLearnModel) | total(1.5), ungradable", "1.5"),
    ("start(PrairieLearnModel) | total(-0.1), ungradable", "-0.1"),
    ("start(PrairieLearnModel) | total(float('nan')), ungradable", "nan"),
    ("start(PrairieLearnModel) | sum_weighted() | points(float('nan')), ungradable",
     "points on test_a to nan"),
    ("start(PrairieLearnModel) | sum_weighted() | points('5'), ungradable",
     "points on test_a to '5'"),
    ("start(PrairieLearnModel), ungradable", "total_score"),
    ("start(PrairieLearnModel) | broken, ungradable", "in broken"),
    ("start(PrairieLearnModel) | broken, start(PrairieLearnModel) | broken", "in broken"),
])
def test_a_broken_chain_never_produces_a_grade(
    grade_prairielearn_locally: GradePrairieLearn, chains: str, message: str,
) -> None:
    grade_prairielearn_locally(PASSING, course={
        PROJECTIONS: CHAIN + f"PROJECTIONS = ProjectionSet({chains})",
    }).assert_instructor_fault(message)


def test_a_course_can_replace_a_step(grade_prairielearn_locally: GradePrairieLearn) -> None:
    grade_prairielearn_locally(PASSING, course={PROJECTIONS: CHAIN + """
PROJECTIONS = ProjectionSet(start(PrairieLearnModel) | total(0.5), ungradable)
"""}).assert_graded(50)


# Setting a question up


@pytest.mark.parametrize(("course", "message"), [
    ({"platforms/__init__.py": PL_DECLARATION.replace("PRAIRIELEARN", "GRADESCOPE")},
     "support for: gradescope"),
    ({PROJECTIONS: "X = 1"}, "prairielearn_standard"),
    ({PROJECTIONS: "PROJECTIONS = undefined"}, "NameError"),
    ({PROJECTIONS: "from crossgrade import prairielearn_standard\n"
                   "PROJECTIONS = prairielearn_standard(max_points='20')"}, "max_points"),
])
def test_a_misconfigured_question_stops_before_any_test(
    grade_prairielearn_locally: GradePrairieLearn, course: dict[str, str], message: str,
) -> None:
    outcome = grade_prairielearn_locally(PASSING, course=course)
    outcome.assert_instructor_fault(message)
    assert "\nA TEST RAN" not in outcome.stdout


def test_a_bug_in_crossgrade_is_reported_as_the_graders(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn_locally(PASSING, course={PROJECTIONS: """
from crossgrade import prairielearn_standard
from crossgrade.targets import prairielearn
prairielearn._score = None
PROJECTIONS = prairielearn_standard()
"""})
    outcome.assert_ungradable("bug in Crossgrade")
    assert outcome.written["at_fault"] == "grader"


def test_a_question_without_files_gives_tests_an_empty_directory(
    grade_prairielearn: GradePrairieLearn,
) -> None:
    grade_prairielearn("""
class TestEmpty(CrossgradeTestCase):
    def test_a(self): self.assertEqual(list(self.student_dir.iterdir()), [])
""").assert_graded(100)


def start_question(
    tmp_path: Path, suite: str = "", files: dict[str, str] | None = None,
) -> tuple[Path, Path]:
    """A question's tests directory, and a fixture."""
    course, root = tmp_path / "tests", tmp_path / "fixture"
    write_course(course, suite, platform="prairielearn")
    (root / "student").mkdir(parents=True)
    write_files(tmp_path, files or {})
    return course, root


def run_question(course: Path, root: Path, **env: str) -> PrairieLearnOutcome:
    done = run_local(course, root, platform="prairielearn", **env)
    results = json.loads((root / "results/results.json").read_text())
    return PrairieLearnOutcome.read(done.returncode, done.stdout, results)


# The question's data and shared files

READS_DATA = """
from crossgrade import PrairieLearnTestCase
class TestData(PrairieLearnTestCase):
    def test_a(self):
        self.assertEqual(self.data.params["n"], 3)
        self.assertEqual(self.data.correct_answers, {})
        self.assertEqual(self.data.submitted_answers["x"], "4")
        self.assertEqual(self.data.raw["variant_seed"], 7)
    def test_b(self):
        with self.assertRaises(TypeError): self.data.params["n"] = 4
        self.assertTrue(self.server_files_course_dir.is_absolute())
        self.assertEqual((self.server_files_course_dir / "words.txt").read_text(), "hi")
"""
DATA = json.dumps({"params": {"n": 3}, "correct_answers": None,
                   "submitted_answers": {"x": "4"}, "variant_seed": 7})


def test_tests_can_read_the_questions_data_and_shared_files(tmp_path: Path) -> None:
    course, root = start_question(tmp_path, files={
        f"tests/{PL_TESTS}": READS_DATA, "fixture/data/data.json": DATA,
        "fixture/serverFilesCourse/words.txt": "hi",
    })
    run_question(course, root).assert_graded(100)


@pytest.mark.parametrize(("data", "message"), [
    (None, "no question data"), ("{", "can't be read"), ("[]", "not a JSON object"),
    ('{"params": 3}', "params is not a JSON object"),
])
def test_unusable_question_data_matters_only_to_a_test_that_reads_it(
    tmp_path: Path, data: str | None, message: str,
) -> None:
    course, root = start_question(tmp_path, PASSING)
    if data is not None:
        write_files(root, {"data/data.json": data})
    run_question(course, root).assert_graded(100)
    write_files(course, {PL_TESTS: READS_DATA})
    run_question(course, root).assert_instructor_fault(message)


def test_missing_shared_files_matter_only_to_a_test_that_reads_them(tmp_path: Path) -> None:
    course, root = start_question(tmp_path, files={
        f"tests/{PL_TESTS}": READS_DATA, "fixture/data/data.json": DATA})
    run_question(course, root).assert_instructor_fault("CROSSGRADE_SERVER_FILES_COURSE")


def test_a_missing_student_directory_is_an_instructor_fault(tmp_path: Path) -> None:
    course, root = start_question(tmp_path, PASSING)
    shutil.rmtree(root / "student")
    outcome = run_question(course, root)
    outcome.assert_instructor_fault("no submission directory", "contains student/")
    assert "\nA TEST RAN" not in outcome.stdout


def test_prairielearn_data_on_another_platform_is_explained(tmp_path: Path) -> None:
    write_course(tmp_path, READS_DATA)
    (tmp_path / "submission").mkdir()
    done = run_local(tmp_path, tmp_path)
    assert "platforms/prairielearn/tests" in done.stdout
    assert "Fault: instructor" in done.stdout


SHARED = {
    "shared/ours/projections.py": "from crossgrade import prairielearn_standard\n"
                                  "PROJECTIONS = prairielearn_standard(max_points=8)\n",
    "shared/ours/helper.py": "ANSWER = 42\n",
    "shared/json.py": "raise RuntimeError('replaced the standard library')\n",
    "shared/crossgrade.py": "raise RuntimeError('replaced Crossgrade')\n",
    "shared/platforms/__init__.py": "raise RuntimeError('replaced the question')\n",
    f"tests/{PROJECTIONS}": "from ours.projections import PROJECTIONS\n",
}
USES_SHARED = """
import json
from ours import helper
class TestShared(CrossgradeTestCase):
    def test_a(self): self.assertEqual(helper.ANSWER, 42)
"""


def test_a_local_run_can_import_shared_code_from_a_named_directory(tmp_path: Path) -> None:
    course, root = start_question(tmp_path, USES_SHARED, SHARED)
    outcome = run_question(course, root, CROSSGRADE_SERVER_FILES_COURSE=str(tmp_path / "shared"))
    outcome.assert_graded(100)
    assert outcome.written["max_points"] == 8

    # The fixture's own directory wins, even though it lacks the module.
    (root / "serverFilesCourse").mkdir()
    run_question(
        course, root, CROSSGRADE_SERVER_FILES_COURSE=str(tmp_path / "shared"),
    ).assert_instructor_fault("No module named 'ours'", "externalGradingOptions")


@pytest.mark.docker
def test_a_container_imports_only_the_files_prairielearn_copied(
    tmp_path: Path, pl_image: str,
) -> None:
    course, root = start_question(tmp_path, USES_SHARED, SHARED)

    def run() -> str:
        return docker_run(
            "-v", f"{course}:/grade/tests:ro", "-v", f"{root / 'student'}:/grade/student:ro",
            "-v", f"{tmp_path / 'shared'}:/grade/{name}:ro",
            "-e", "CROSSGRADE_SERVER_FILES_COURSE=/grade/elsewhere",
            "--entrypoint", "sh", pl_image, "-c",
            "/crossgrade/run_autograder && cat /grade/results/results.json",
        ).stdout

    name = "serverFilesCourse"
    assert '"score": 1.0' in run()
    name = "elsewhere"
    assert "externalGradingOptions.serverFilesCourse" in run()


def test_the_reminder_about_shared_code_isnt_given_for_a_students_import(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn_locally("""
class TestImport(StudentTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import student
    def test_a(self): pass
""", student="import no_such_module\n")
    outcome.assert_submission_fault("no_such_module")
    assert "externalGradingOptions" not in outcome.stdout


def test_a_shared_directory_that_does_not_exist_exits_nonzero(tmp_path: Path) -> None:
    course, root = start_question(tmp_path, PASSING)
    done = run_local(
        course, root, platform="prairielearn", CROSSGRADE_SERVER_FILES_COURSE="/typo")
    assert done.returncode != 0
    assert "CROSSGRADE_SERVER_FILES_COURSE" in done.stdout


# Program runs and test groups


def runs(test: dict[str, Any]) -> list[dict[str, Any]]:
    return test.get("program_runs", [])


def test_a_failed_test_shows_each_run_as_something_to_paste_into_a_shell(
    grade_prairielearn: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn(
        """
class TestRuns(CrossgradeTestCase):
    def test_a(self):
        self.run_student_program(["python3", "../student.py", "two words"], cwd="my src",
                                 stdin="21", env={"MODE": "a b", "N": "1"})
        self.run_student_program("python3 student.py | sort", shell=True, stdin="4",
                                 env={"MODE": "fast"})
        self.run_student_program("python3 student.py")
        self.fail("no")
""",
        student=DOUBLES, submission={"my src/x": ""},
    )
    first, second, third = runs(outcome.test("test_a"))
    assert first == {
        "command": "cd 'my src' && MODE='a b' N=1 python3 ../student.py 'two words'",
        "stdin": "21", "stdout": "42\n", "stderr": "", "explanation": "exited with code 0",
    }
    assert second["command"] == "export MODE=fast && python3 student.py | sort"
    assert "EOFError" in third["stderr"]
    assert third["explanation"] == "exited with code 1"


def test_a_compilers_output_is_shown_once(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn_locally("""
class TestCompile(CrossgradeTestCase):
    def test_a(self): self.compile_student_program("gcc bad.c -o bad")
""", submission={"bad.c": "int main(void) { return missing_name; }\n"})
    test = outcome.test("test_a")
    assert "missing_name" in test["message"]
    (run,) = runs(test)
    assert run["command"] == "gcc bad.c -o bad"
    assert "stderr" not in run


GROUPS = """
class TestAlone(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): cls.compile_student_program("true")
    def test_z(self): self.fail("no")

class TestShared(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = cls.run_student_program("python3 student.py", stdin="21")
    @weight(0.2)
    def test_even(self): self.assertEqual(int(self.result.stdout) % 2, 0)
    @weight(0.6)
    def test_value(self):
        self.run_student_program("echo own")
        self.assertEqual(self.result.stdout, "WANTED\\n")
"""


def test_tests_that_share_a_run_are_grouped(grade_prairielearn: GradePrairieLearn) -> None:
    outcome = grade_prairielearn(GROUPS.replace("WANTED", "43"), student=DOUBLES)
    alone, group = outcome.written["tests"]
    assert alone == {"name": "test_z", "status": "failed", "score": 0.0, "message": "no"}
    assert (group["name"], group["status"]) == ("TestShared", "failed")
    assert group["score"] == pytest.approx(0.25)
    assert [run["stdout"] for run in runs(group)] == ["42\n"]
    even, value = group["tests"]
    assert "program_runs" not in even
    assert [run["stdout"] for run in runs(value)] == ["own\n"]


def test_a_shared_run_is_left_out_if_every_test_passes(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn_locally(GROUPS.replace("WANTED", "42"), student=DOUBLES)
    _, group = outcome.written["tests"]
    assert (group["status"], group["score"]) == ("passed", 1)
    assert "program_runs" not in str(group)
    assert "stdout:\n42" in outcome.stdout


def test_a_group_has_the_points_of_its_tests(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn_locally(
        GROUPS.replace("WANTED", "43"), student=DOUBLES,
        course={PROJECTIONS: SHARED["shared/ours/projections.py"]})
    _, group = outcome.written["tests"]
    assert (group["points"], group["max_points"]) == pytest.approx((1.6, 6.4))


# What the element shows


HIDES = """
class TestShared(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = cls.run_student_program(
            ["python3", "student.py", "SETUP_ARG" + "_SECRET"], stdin="SETUP_IN" + "_SECRET",
            hide_details=True)
    def test_a(self):
        self.run_student_program(
            ["python3", "student.py", "ARG" + "_SECRET"], stdin="IN" + "_SECRET",
            env={"MODE": "ENV" + "_SECRET"}, cwd="DIR" + "_SECRET", hide_details=True)
        self.fail("wrong")
"""
SECRETS = ("SETUP_ARG", "SETUP_IN", "OUT_SETUP_IN", "ARG", "IN", "ENV", "DIR", "OUT_IN", "ERR")


@pytest.mark.docker
def test_hidden_details_reach_only_the_manual_grading_page(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
) -> None:
    student = ("import sys\nprint('OUT_' + input())\nprint('ERR_SECRET', file=sys.stderr)\n"
               "sys.exit(4)\n")
    outcome = grade_prairielearn_locally(
        HIDES, student=student, submission={"DIR_SECRET/student.py": student})
    page = results_element.render(outcome.written)
    assert "SECRET" not in page
    assert text(page).count("exited with code 4") == 2
    assert "(hidden)" in text(page)
    for_instructor = results_element.render(outcome.written, manual_grading=True)
    for secret in SECRETS:
        assert f"{secret}_SECRET" in for_instructor
        assert f"{secret}_SECRET" in outcome.stdout


@pytest.mark.docker
def test_only_an_instructor_sees_why_an_ungradable_run_stopped(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
) -> None:
    outcome = grade_prairielearn_locally("""
class TestBug(CrossgradeTestCase):
    def test_a(self): self.run_student_program("echo HIDDEN_ONE", hide_details=True); self.fail()
    def test_b(self): {}["SECRET_KEY"]
""")
    outcome.assert_instructor_fault("SECRET_KEY")
    page = results_element.render(outcome.written)
    assert "Not graded" in page
    assert "did not cause this problem" in page
    assert "contact your instructor" in page
    assert "SECRET_KEY" not in page
    assert "HIDDEN_ONE" not in page
    for_instructor = results_element.render(outcome.written, manual_grading=True)
    assert "SECRET_KEY" in for_instructor
    assert "HIDDEN_ONE" in for_instructor
    assert "test_a" in for_instructor


# The size limit

LIMIT = 1_000_000
SIZES = """
import random, string
def noise(): return "".join(random.choices(string.ascii_letters + string.digits, k=9000))
class TestSizes(CrossgradeTestCase):
    def fill(self, text, runs):
        for _ in range(runs):
            self.run_student_program("tr a-y b-z", stdin=text())
        self.fail("no")
"""


def size_of(tmp_path: Path) -> int:
    return (tmp_path / "root/results/results.json").stat().st_size


@pytest.mark.docker
def test_large_results_are_compressed_before_anything_is_left_out(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
    tmp_path: Path,
) -> None:
    outcome = grade_prairielearn_locally(
        SIZES + "    def test_a(self): self.fill(lambda: 'spam ' * 1800, 80)\n")
    written = json.loads((tmp_path / "root/results/results.json").read_text())
    assert (written["score"], written["encoding"]) == (0, "lzma+base64")
    assert size_of(tmp_path) <= LIMIT
    assert len(runs(outcome.test("test_a"))) == 80
    assert "spam spam" in results_element.render(written)


@pytest.mark.docker
def test_the_largest_output_is_left_out_first(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
    tmp_path: Path,
) -> None:
    outcome = grade_prairielearn_locally(SIZES + """
    def test_a(self): self.fill(noise, 5)
    def test_b(self): self.fill(noise, 70)
    def test_c(self): self.fill(noise, 6)
    def test_d(self): self.fill(noise, 40)
    def test_e(self): pass
""")
    assert size_of(tmp_path) <= LIMIT
    outcome.assert_graded(20)
    assert [len(runs(test)) for test in outcome.tests] == [5, 0, 6, 40, 0]
    assert "left out" in outcome.test("test_b")["message"]
    assert outcome.test("test_a")["message"] == "no"
    assert "left out" in results_element.render(outcome.written)


@pytest.mark.docker
def test_one_output_that_is_too_large_keeps_its_beginning(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
    tmp_path: Path,
) -> None:
    outcome = grade_prairielearn_locally(
        SIZES + "    def test_a(self): self.fill(noise, 120)\n    def test_b(self): pass\n")
    assert LIMIT * 0.9 < size_of(tmp_path) <= LIMIT
    test = outcome.test("test_a")
    kept = len(runs(test))
    assert 0 < kept < 120
    assert test["message"] == (
        f"The results were too large, so only the first {kept} of 120 student programs are "
        "shown.\n\nno")
    assert "too large" in results_element.render(outcome.written)


def test_a_large_group_loses_its_shared_runs_separately(
    grade_prairielearn_locally: GradePrairieLearn, tmp_path: Path,
) -> None:
    outcome = grade_prairielearn_locally(SIZES.replace("    def fill", """
    @classmethod
    def setUpClass(cls):
        for _ in range(80): cls.run_student_program("tr a-y b-z", stdin=noise())
    def fill""") + "    def test_a(self): self.fill(noise, 3)\n    def test_b(self): pass\n")
    assert size_of(tmp_path) <= LIMIT
    (group,) = outcome.written["tests"]
    assert "left out" in group["message"]
    assert [len(runs(test)) for test in group["tests"]] == [3, 0]


def failed(name: str, message: str) -> PLTest:
    return PLTest(name=name, status="failed", message=message)


def of_size(size: int) -> PLResults:
    """Results that take exactly `size` bytes before compressing."""
    def make(length: int) -> PLResults:
        return PLResults(score=0.5, tests=(failed("a", "x" * length), failed("b", "short")))
    return make(size - len(to_json(prairielearn_results.fields(make(0)))))


def test_results_are_compressed_only_past_the_limit() -> None:
    assert len(to_bytes(of_size(LIMIT))) == LIMIT
    assert "encoding" not in json.loads(to_bytes(of_size(LIMIT)))
    assert json.loads(to_bytes(of_size(LIMIT + 1)))["encoding"] == "lzma+base64"


def test_nothing_is_too_large_for_the_element_to_decompress() -> None:
    most = prairielearn_results.MAX_UNCOMPRESSED_BYTES
    packed = json.loads(to_bytes(of_size(most)))
    assert len(lzma.decompress(base64.b64decode(packed["data"]))) == most
    shortened = json.loads(to_bytes(of_size(most + 1)))
    assert "left out" in shortened["tests"][0]["message"]
    assert shortened["tests"][1]["message"] == "short"


@pytest.mark.parametrize("tests", [1, 40])
def test_running_out_of_time_still_gives_results_that_fit(
    monkeypatch: pytest.MonkeyPatch, tests: int,
) -> None:
    monkeypatch.setattr(prairielearn_results, "MAX_SEARCH_SECONDS", 0)

    def run() -> PLProgramRun:
        noise = "".join(random.choices(string.ascii_letters + string.digits, k=9000))
        return PLProgramRun(
            command="./main", stdin="", stdout=noise, stderr="", explanation="exited",
            expected_output="x",
            diff=PLDiff(lines=({"expected": None,
                                "actual": {"number": 1, "pieces": [{"added": noise}]}},)))

    runs = tuple(run() for _ in range(200 // tests))
    written = to_bytes(PLResults(score=0.5, tests=tuple(
        replace(failed(f"test_{number}", "no"), program_runs=runs) if tests == 1 else
        replace(failed(f"test_{number}", "no"), program_runs=tuple(run() for _ in runs))
        for number in range(tests)
    )))
    assert len(written) <= LIMIT
    results = json.loads(written)
    assert results["score"] == 0.5
    if "tests" in results:
        assert len(results["tests"]) == tests


# The container


@pytest.mark.docker
@pytest.mark.parametrize(("prepare", "expected"), [
    ("true", '"score": 1.0'),
    # As on a filesystem where chmod does nothing. An owner can always enter.
    ("chown student /grade", "after it was locked"),
])
def test_grading_needs_a_directory_students_cannot_reach(
    tmp_path: Path, pl_image: str, prepare: str, expected: str,
) -> None:
    course, _ = start_question(tmp_path, PASSING)
    done = docker_run(
        "-v", f"{course}:/course:ro", "--entrypoint", "sh", pl_image, "-c",
        f"mkdir -p /grade/student && cp -r /course /grade/tests && {prepare} && "
        "/crossgrade/run_autograder; echo EXIT $?; cat /grade/results/results.json",
    )
    assert "EXIT 0" in done.stdout
    assert expected in done.stdout
    if prepare != "true":
        assert "pl_external_jobs" in done.stdout
        assert '"at_fault": "instructor"' in done.stdout
        assert "\nA TEST RAN" not in done.stdout
