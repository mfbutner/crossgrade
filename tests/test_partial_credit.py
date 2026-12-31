"""`self.cur_test`: the score and message a test sets, and what they do to its result."""

from typing import Any

import pytest

from conftest import Grade, GradePrairieLearn, Outcome, ResultsElement
from test_results_element import text


def grade_body(grade: Grade, *lines: str, student: str | None = None) -> Outcome:
    """Grade a suite whose only test has these lines."""
    body = "\n        ".join(lines)
    return grade(f"""
class TestOne(StudentTestCase):
    def test_a(self):
        {body}
""", student=student)


def earned(test: dict[str, Any]) -> float:
    """The fraction of a test that was earned, on either platform."""
    return test["score"] / test.get("max_score", 1)


# Scores

STUDENT = "def crash(): raise ValueError('student bug')\n"
CRASHES = "import student; student.crash()"
TIMES_OUT = "self.run_student_program('sleep 30', timeout=0.5)"
DOES_NOT_COMPILE = "self.compile_student_program('sh -c \"echo bad code; exit 1\"')"


@pytest.mark.parametrize(("ending", "set_to", "expected", "status"), [
    ("pass", None, 1, "passed"),
    ("pass", 0.7, 0.7, "failed"),
    ("pass", 0.0, 0, "failed"),
    ("pass", 1, 1, "passed"),
    ("self.fail('wrong')", None, 0, "failed"),
    ("self.fail('wrong')", 0.7, 0.7, "failed"),
    ("self.fail('wrong')", 1.0, 1, "failed"),
    (CRASHES, None, 0, "failed"),
    (CRASHES, 0.7, 0.7, "failed"),
    (TIMES_OUT, None, 0, "failed"),
    (TIMES_OUT, 0.7, 0.7, "failed"),
    (DOES_NOT_COMPILE, None, 0, "failed"),
    (DOES_NOT_COMPILE, 0.7, 0.7, "failed"),
])
def test_a_score_that_was_set_stands_however_the_test_ends(
    grade_anywhere: Grade, ending: str, set_to: float | None, expected: float, status: str,
) -> None:
    set_score = "pass" if set_to is None else f"self.cur_test.score = {set_to}"
    outcome = grade_body(grade_anywhere, set_score, ending, student=STUDENT)
    outcome.assert_graded(expected * 100)
    test = outcome.test("test_a")
    assert (earned(test), test["status"]) == (pytest.approx(expected), status)


@pytest.mark.parametrize("set_score", ["pass", "self.cur_test.score = 0.7"])
@pytest.mark.parametrize(("mistake", "message"), [
    ("{}['a bug in the test']", "a bug in the test"),
    ("raise UngradableInstructorError('broken')", "broken"),
    ("raise CrossgradeError('misused')", "misused"),
])
def test_an_instructors_mistake_never_produces_a_grade(
    grade_anywhere: Grade, set_score: str, mistake: str, message: str,
) -> None:
    grade_body(grade_anywhere, set_score, mistake).assert_instructor_fault(message)


def test_a_bug_in_crossgrade_never_produces_a_grade(grade_anywhere: Grade) -> None:
    outcome = grade_body(
        grade_anywhere, "import unittest.mock", "self.cur_test.score = 0.7",
        "with unittest.mock.patch('crossgrade.programs.shlex.join', None):",
        "    self.run_student_program(['true'])")
    outcome.assert_ungradable("Fault: harness")


@pytest.mark.parametrize(("value", "expected"), [
    ("-0.9e-9", 0), ("1 + 0.9e-9", 1), ("1 - 0.9e-9", 1), ("0.25", 0.25),
])
def test_a_tiny_rounding_error_in_a_score_is_removed(
    grade_anywhere: Grade, value: str, expected: float,
) -> None:
    outcome = grade_body(
        grade_anywhere, f"self.cur_test.score = {value}",
        f"assert self.cur_test.score == {expected}, 'no'",
    )
    outcome.assert_graded(expected * 100)
    assert outcome.test("test_a")["status"] == ("passed" if expected == 1 else "failed")
    assert "AssertionError" not in outcome.stdout


@pytest.mark.parametrize("value", [
    "-1.1e-9", "1 + 1.1e-9", "7", "10 ** 400", "float('nan')", "float('inf')", "'0.5'", "None",
    "True",
])
def test_an_impossible_score_stops_the_run_at_its_line(grade_anywhere: Grade, value: str) -> None:
    line = f"self.cur_test.score = {value}"
    outcome = grade_body(grade_anywhere, line, "print('WENT ON')")
    outcome.assert_instructor_fault("cur_test.score", line)
    assert "WENT ON\n" not in outcome.stdout.splitlines(keepends=True)


def test_a_score_can_be_added_up(grade_anywhere: Grade) -> None:
    outcome = grade_anywhere("""
class TestSums(CrossgradeTestCase):
    @weight(0.5)
    def test_all(self):
        for _ in range(10): self.cur_test.score += 0.1
    @weight(0.5)
    def test_some(self):
        for _ in range(3): self.cur_test.score += 0.1
""")
    outcome.assert_graded(65)
    assert [test["status"] for test in outcome.tests] == ["passed", "failed"]
    assert earned(outcome.test("test_all")) == 1
    assert earned(outcome.test("test_some")) == pytest.approx(0.3)


# The object itself


@pytest.mark.parametrize("line", [
    "self.cur_test.scroe = 0.5", "self.cur_test.scroe += 0.5", "self.cur_test = 0.5",
])
def test_assigning_anything_else_stops_the_run_at_its_line(
    grade_anywhere: Grade, line: str,
) -> None:
    grade_body(grade_anywhere, line).assert_instructor_fault(line)


def test_cur_test_lasts_from_setup_to_the_last_cleanup_of_one_test(grade_anywhere: Grade) -> None:
    outcome = grade_anywhere("""
class TestStages(CrossgradeTestCase):
    def add(self, name):
        self.cur_test.score += 0.2
        self.cur_test.message += name + " "
    def setUp(self):
        self.addCleanup(self.add, "cleanup")
        self.add("setup")
    def tearDown(self): self.add("teardown")
    def test_a(self): self.add("a")
    def test_b(self): self.add("b")

class TestUntouched(CrossgradeTestCase):
    def test_c(self):
        assert (self.cur_test.score, self.cur_test.message) == (0, "")
""")
    # Gradescope rounds each number of points.
    assert [earned(test) for test in outcome.tests] == pytest.approx([0.8, 0.8, 1], abs=1e-3)
    assert [test["output"].strip() for test in outcome.tests] == [
        "setup a teardown cleanup", "setup b teardown cleanup", ""]


@pytest.mark.parametrize("hook", ["setUpClass", "tearDownClass"])
def test_cur_test_outside_a_test_is_explained(grade_anywhere: Grade, hook: str) -> None:
    grade_anywhere(f"""
class TestOutside(CrossgradeTestCase):
    @classmethod
    def {hook}(cls): cls.cur_test.score = 0.5
    def test_a(self): pass
""").assert_instructor_fault("only while a test is running")


# Messages


@pytest.mark.parametrize(("lines", "score", "expected"), [
    (["pass"], 100, "Try <stdio.h> & **more**"),
    (["self.cur_test.score = 0.5"], 50, "Try <stdio.h> & **more**"),
    (["self.fail('wrong')"], 0, "Try <stdio.h> & **more**\n\nwrong"),
    ([CRASHES], 0, "ValueError: student bug"),
])
def test_a_message_is_shown_exactly_and_before_any_failure(
    grade_anywhere: Grade, lines: list[str], score: float, expected: str,
) -> None:
    outcome = grade_body(
        grade_anywhere, "self.cur_test.message = 'Try <stdio.h>'",
        "self.cur_test.message += ' & **more**'", *lines, student=STUDENT)
    outcome.assert_graded(score)
    output = outcome.test("test_a")["output"]
    assert output.startswith("Try <stdio.h> & **more**")
    assert output.strip().endswith(expected)


@pytest.mark.parametrize("value", ["None", "7", "b'bytes'", "['a']"])
def test_a_message_that_is_not_text_stops_the_run(grade_anywhere: Grade, value: str) -> None:
    line = f"self.cur_test.message = {value}"
    grade_body(grade_anywhere, line).assert_instructor_fault("cur_test.message", line)


@pytest.mark.parametrize(("length", "is_cut"), [(20_000, False), (20_001, True)])
def test_a_long_message_is_shortened(grade_anywhere: Grade, length: int, is_cut: bool) -> None:
    outcome = grade_body(grade_anywhere, f"self.cur_test.message = 'x' * {length}")
    assert ("left out" in outcome.test("test_a")["output"]) is is_cut
    assert "x" * length in outcome.stdout


def test_the_log_has_the_message_of_a_test_that_stopped_the_run(grade_anywhere: Grade) -> None:
    outcome = grade_body(grade_anywhere, "self.cur_test.message = '3 of ' + '5'", "{}['bug']")
    outcome.assert_instructor_fault("bug")
    assert "3 of 5" in outcome.stdout
    assert "3 of 5" not in str(outcome.results)


# What a partly correct test shows

PARTLY = """
class TestPartly(CrossgradeTestCase):
    @weight(0.5)
    def test_a(self):
        result = self.run_student_program(
            "python3 student.py", stdin="IN" + "_SECRET", hide_details=HIDE)
        self.cur_test.score = 0.6
        self.cur_test.message = "3 of 5 are right"
    @weight(0.5)
    def test_b(self): self.run_student_program("echo NOT_SHOWN", hide_details=True)
"""
ECHOES = "print('OUT_' + input())\n"


def test_a_partly_correct_test_shows_its_student_programs(grade_anywhere: Grade) -> None:
    outcome = grade_anywhere(PARTLY.replace("HIDE", "False"), student=ECHOES)
    outcome.assert_graded(80)
    output = outcome.test("test_a")["output"]
    assert output.startswith("3 of 5 are right\n\n")
    assert "IN_SECRET" in output
    assert "stdout:\nOUT_IN_SECRET" in output
    assert "NOT_SHOWN" not in str(outcome.results)
    assert outcome.test("test_b")["output"] == ""
    # The log lets an instructor check the grade.
    assert "failed, with a score of 0.6" in outcome.stdout
    assert "stdout:\nOUT_IN_SECRET" in outcome.stdout
    assert "NOT_SHOWN" not in outcome.stdout


def test_a_partly_correct_test_without_a_message_shows_only_its_student_programs(
    grade_anywhere: Grade,
) -> None:
    outcome = grade_body(
        grade_anywhere, "self.run_student_program('echo hello')", "self.cur_test.score = 0.5")
    output = outcome.test("test_a")["output"].strip()
    assert output.startswith(("--- Student program ---", "command:"))
    assert "hello" in output


def test_a_compile_error_a_test_caught_is_shown_in_full(grade_anywhere: Grade) -> None:
    outcome = grade_body(
        grade_anywhere, f"try: {DOES_NOT_COMPILE}", "except StudentProgramError: pass",
        "self.cur_test.score = 0.5")
    assert "stdout:\nbad code" in outcome.test("test_a")["output"]


def test_hidden_details_of_a_partly_correct_test_on_gradescope(grade: Grade) -> None:
    outcome = grade(PARTLY.replace("HIDE", "True"), student=ECHOES)
    outcome.assert_graded(80)  # This checks the message with the withheld total, too.
    assert [test["name"] for test in outcome.tests] == [
        "test_a", "test_a (hidden from students)", "test_b"]
    details = outcome.tests.pop(1)
    assert "OUT_IN_SECRET" in details["output"]
    assert "OUT_IN_SECRET" in outcome.stdout
    assert "SECRET" not in str(outcome.results)
    shown = outcome.test("test_a")["output"]
    assert shown.startswith("3 of 5 are right\n\n")
    assert "exited with code 0" in shown


@pytest.mark.docker
def test_hidden_details_of_a_partly_correct_test_on_prairielearn(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
) -> None:
    outcome = grade_prairielearn_locally(PARTLY.replace("HIDE", "True"), student=ECHOES)
    page = results_element.render(outcome.written)
    assert "SECRET" not in page
    assert "3 of 5 are right" in text(page)
    assert "60%" in text(page)
    assert "exited with code 0" in text(page)
    assert "OUT_IN_SECRET" in results_element.render(outcome.written, manual_grading=True)


@pytest.mark.docker
def test_markup_in_a_message_is_text_on_prairielearn(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
) -> None:
    outcome = grade_prairielearn_locally("""
class TestOne(CrossgradeTestCase):
    def test_a(self): self.cur_test.message = "Include <stdio.h> and <b>**this**</b>"
""")
    page = results_element.render(outcome.written)
    assert "Include <stdio.h> and <b>**this**</b>" in text(page)


def test_a_partly_correct_test_fails_its_test_group(
    grade_prairielearn: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn("""
class TestGroup(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls): cls.run_student_program("echo shared")
    @weight(0.25)
    def test_a(self): self.cur_test.score = 0.6
    @weight(0.75)
    def test_b(self): pass
""")
    (group,) = outcome.written["tests"]
    assert (group["status"], group["score"]) == ("failed", pytest.approx(0.9))
    assert [run["stdout"] for run in group["program_runs"]] == ["shared\n"]
    assert [test["status"] for test in group["tests"]] == ["failed", "passed"]
