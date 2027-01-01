"""`assert_output` and `add_diff`: which output matches, and who sees what was expected."""

import json
import re
from html import unescape
from typing import Any

import pytest

from conftest import Grade, GradePrairieLearn, Outcome, ResultsElement
from test_partial_credit import earned, grade_body
from test_results_element import text

ECHO = "import sys\nsys.stdout.write(sys.stdin.read())\n"
RUN = "result = self.run_student_program('python3 student.py', stdin={!r})"
MESSAGE = "Your program's output doesn't match the expected output."


def compare(grade: Grade, printed: str, *lines: str) -> Outcome:
    """Grade a test that runs a student program and then has these lines."""
    return grade_body(grade, RUN.format(printed), *lines, student=ECHO)


def expected_shown(test: dict[str, Any]) -> list[Any]:
    """Each block of expected output on a test, on either platform."""
    if "visibility" not in test:
        return [run["expected_output"] for run in test.get("program_runs", ())
                if "expected_output" in run]
    output: str = test["output"]
    if test["output_format"] == "html":
        output = "\n\n".join(map(unescape, re.findall(r"<pre[^>]*>(.*?)</pre>", output, re.DOTALL)))
    blocks = output.split("expected output:")[1:]
    return [block.partition("\n\n--- ")[0].removeprefix("\n") for block in blocks]


# Matching


CASES = [
    ("1 2 3\n", "1 2 3", True),
    ("  1\t2\r\n\n3", "1 2 3\n", True),
    ("1 2 3", "123", False),
    ("1 2 3", "1 2", False),
    ("1 2", "1 2 3", False),
    ("2 1", "1 2", False),
    ("Hi", "hi", False),
    ("", "", True),
    (" \n", "", True),
    ("", "\n\t", True),
    ("", "x", False),
    ("x", "", False),
]


def test_output_matches_if_its_words_do(grade_anywhere: Grade) -> None:
    suite = "class TestWords(CrossgradeTestCase):"
    for number, (printed, expected, _) in enumerate(CASES):
        suite += f"""
    @weight({1 / len(CASES)})
    def test_{number}(self):
        self.{RUN.format(printed)}
        self.assert_output(self.result, {expected!r})
"""
    outcome = grade_anywhere(suite, student=ECHO)
    for number, (printed, expected, matches) in enumerate(CASES):
        test = outcome.test(f"test_{number}")
        case = (printed, expected)
        assert test["status"] == ("passed" if matches else "failed"), case
        assert (MESSAGE in test["output"]) is not matches, case


def test_only_stdout_is_compared(grade_anywhere: Grade) -> None:
    outcome = grade_body(
        grade_anywhere, "result = self.run_student_program('python3 student.py')",
        "self.assertEqual(result.exit_code, 3)", "self.assert_output(result, 'right')",
        student="import sys\nprint('right')\n"
                "print('noise', file=sys.stderr)\nsys.exit(3)\n",
    )
    outcome.assert_graded(100)


def test_the_largest_output_is_compared_whole_in_little_memory(grade_anywhere: Grade) -> None:
    """A list of the words would need about 200 MB for the first of these."""
    outcome = grade_body(
        grade_anywhere, "import tracemalloc",
        "for words in ('3_333_333 * \"ab \"', '9_999_999 * \"a\"', '9_999_999 * \" \"'):",
        "    result = self.run_student_program(['python3', 'student.py', words], timeout=60)",
        "    right = eval(words)",
        "    wrong = right[:-1] + '!'",
        "    self.assert_output(result, right)",
        "    with self.assertRaisesRegex(AssertionError, \"doesn't match\"):",
        "        self.assert_output(result, wrong)",
        "    tracemalloc.start()",
        "    self.assert_output(result, right)",
        "    peak = tracemalloc.get_traced_memory()[1]",
        "    tracemalloc.stop()",
        "    assert peak < 5 * len(right), peak",
        student="import sys\nsys.stdout.write(eval(sys.argv[1]))\n",
    )
    outcome.assert_graded(100)


@pytest.mark.parametrize("method", ["assert_output", "add_diff"])
@pytest.mark.parametrize(("result", "expected", "says"), [
    ("result.stdout", "'x'", "not its stdout"),
    ("None", "'x'", "None"),
    ("dataclasses.replace(result, stdout_bytes=b'x')", "'x'", "during this run"),
    ("copy.copy(result)", "'x'", "during this run"),
    ("result", "b'x'", "expected output must be text"),
    ("result", "None", "expected output must be text"),
])
def test_a_mistake_in_a_comparison_is_the_instructors(
    grade_prairielearn_locally: GradePrairieLearn, method: str, result: str, expected: str, says: str,
) -> None:
    outcome = grade_prairielearn_locally(f"""
import copy, dataclasses
class TestMistake(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program("echo x")
        self.{method}({result}, {expected})
""")
    outcome.assert_instructor_fault(says)


@pytest.mark.parametrize(("expected", "score"), [("one two", 100), ("one two three", 0)])
def test_output_can_be_compared_after_a_timeout(
    grade_anywhere: Grade, expected: str, score: float,
) -> None:
    """The README shows this code."""
    outcome = grade_body(
        grade_anywhere, "try:",
        "    result = self.run_student_program('python3 student.py', timeout=1)",
        "except StudentProgramError as error:",
        "    if error.result is None or not error.result.timed_out: raise",
        "    result = error.result",
        f"self.assert_output(result, {expected!r})",
        student="print('one two', flush=True)\nwhile True: pass\n",
    )
    outcome.assert_graded(score)
    test = outcome.test("test_a")
    assert (MESSAGE in test["output"]) is (score == 0)
    assert expected_shown(test) == ([] if score else [expected])


# What is shown


def test_expected_output_is_shown_only_on_a_failed_test(grade_anywhere: Grade) -> None:
    outcome = grade_anywhere(f"""
class TestShown(CrossgradeTestCase):
    def setUp(self): self.{RUN.format("bad")}
    @weight(0.25)
    def test_failed(self): self.assert_output(self.result, "good\\n")
    @weight(0.25)
    def test_partial(self):
        self.add_diff(self.result, "good\\n")
        self.cur_test.score = 0.5
    @weight(0.25)
    def test_passed(self):
        self.add_diff(self.result, "good")
        self.assert_output(self.result, "bad")
    @weight(0.25)
    def test_failed_for_another_reason(self): self.fail("no")
""", student=ECHO)
    outcome.assert_graded(37.5)
    assert [each.strip() for each in expected_shown(outcome.test("test_failed"))] == ["good"]
    partial = outcome.test("test_partial")
    assert partial["status"] == "failed"
    assert earned(partial) == pytest.approx(0.5)
    assert [each.strip() for each in expected_shown(partial)] == ["good"]
    assert "good" not in json.dumps(outcome.test("test_passed"))
    assert "good" not in json.dumps(outcome.test("test_failed_for_another_reason"))


def test_each_run_shows_only_the_last_diff_added_for_it(grade_anywhere: Grade) -> None:
    """The first two runs are identical, so only their order tells them apart."""
    outcome = compare(
        grade_anywhere, "x", "same = self.run_student_program('python3 student.py', stdin='x')",
        "self.run_student_program('echo unchecked')",
        "self.add_diff(same, 'B1')", "self.add_diff(result, 'A1')",
        "self.add_diff(same, 'B2')", "self.assert_output(result, 'x')",
        "self.assert_output(result, 'A2')",
    )
    assert expected_shown(outcome.test("test_a")) == ["A2", "B2"]


SHARED = """
class TestShared(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = cls.run_student_program("python3 student.py", stdin="PRINTED"OPTIONS)
    def test_a(self): self.assert_output(self.result, "WANTED" "_A"OTHERS)
    def test_b(self): self.assert_output(self.result, "WANTED" "_B"OTHERS)
    def test_c(self): self.assertEqual(self.result.exit_code, 0)
"""


def shared(options: str = "", others: str = "") -> str:
    return SHARED.replace("OPTIONS", options).replace("OTHERS", others)


def test_a_diff_for_a_run_from_setupclass_is_on_the_test_that_added_it(
    grade_anywhere: Grade,
) -> None:
    outcome = grade_anywhere(shared(), student=ECHO)
    assert expected_shown(outcome.test("test_a")) == ["WANTED_A"]
    assert expected_shown(outcome.test("test_b")) == ["WANTED_B"]
    assert "WANTED" not in json.dumps(outcome.test("test_c"))


def test_prairielearn_shows_that_diff_apart_from_the_group(
    grade_prairielearn: GradePrairieLearn,
) -> None:
    (group,) = grade_prairielearn(shared(), student=ECHO).written["tests"]
    assert group["name"] == "TestShared"
    (run,) = group["program_runs"]
    assert run["stdout"] == "PRINTED"
    assert "expected_output" not in run
    first, second, third = group["tests"]
    command = "python3 student.py"
    for test, expected in ((first, "WANTED_A"), (second, "WANTED_B")):
        (run,) = test["program_runs"]
        assert run.pop("diff")["lines"]
        assert run == {"command": command, "expected_output": expected}
    assert "program_runs" not in third


def test_a_run_from_another_test_is_shown_with_the_diff(grade_anywhere: Grade) -> None:
    outcome = grade_anywhere(f"""
class TestEarlier(CrossgradeTestCase):
    def test_a(self): type(self).{RUN.format("PRINTED")}
    def test_b(self):
        self.run_student_program("echo own")
        self.assert_output(self.result, "WANTED")
""", student=ECHO)
    outcome.assert_graded(50)
    test = outcome.test("test_b")
    assert expected_shown(test) == ["WANTED"]
    assert "PRINTED" in test["output"]


def test_expected_output_is_shortened_like_stdout(grade_anywhere: Grade) -> None:
    for length, left_out in ((10_000, None), (10_001, "1")):
        outcome = compare(
            grade_anywhere, "x", f"self.assert_output(result, 'A' + 'e' * {length - 2} + 'Z')")
        (shown,) = expected_shown(outcome.test("test_a"))
        assert (shown[0], shown[-1]) == ("A", "Z")
        if left_out is None:
            assert len(shown) == length
        else:
            assert f"[... {left_out} characters left out ...]" in shown


@pytest.mark.docker
def test_expected_output_is_never_markup(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
) -> None:
    attack = "</code></pre><script>alert(1)</script>"
    outcome = grade_prairielearn_locally(f"""
class TestMarkup(CrossgradeTestCase):
    def test_a(self): self.assert_output(self.run_student_program("echo x"), {attack!r})
""")
    page = results_element.render(outcome.written)
    assert "<script>alert" not in page
    assert f"Expected output: {attack}" in text(page)


# Hiding


HIDE_EXPECTED = "hide_expected=True"
HIDE_DETAILS = "hide_details=True"
SECRETS = """
class TestSecret(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = cls.run_student_program("python3 student.py", stdin="PRINTED"DETAILS)
    @weight(0.5)
    def test_own(self):
        result = self.run_student_program("python3 student.py", stdin="PRINTED"DETAILS)
        self.assert_output(result, "SECRET" "_OWN"EXPECTED)
    @weight(0.25)
    def test_shared(self): self.assert_output(self.shared, "SECRET" "_SHARED"EXPECTED)
    @weight(0.25)
    def test_partial(self):
        result = self.run_student_program("python3 student.py", stdin="PRINTED"DETAILS)
        self.add_diff(result, "SECRET" "_PARTIAL"EXPECTED)
        self.cur_test.score = 0.4
"""
HIDING = [
    pytest.param("", f", {HIDE_EXPECTED}", True, id="hide_expected"),
    pytest.param(f", {HIDE_DETAILS}", "", False, id="hide_details"),
    pytest.param(f", {HIDE_DETAILS}", f", {HIDE_EXPECTED}", False, id="both"),
]


def secrets(details: str, expected: str) -> str:
    return SECRETS.replace("DETAILS", details).replace("EXPECTED", expected)


@pytest.mark.parametrize(("details", "expected", "sees_stdout"), HIDING)
def test_gradescope_shows_hidden_expected_output_only_to_the_instructor(
    grade: Grade, details: str, expected: str, sees_stdout: bool,
) -> None:
    outcome = grade(secrets(details, expected), student=ECHO)
    outcome.assert_graded(10)  # This also checks the message that gives the total.
    for name in ("own", "shared", "partial"):
        hidden = outcome.test(f"test_{name} (hidden from students)")
        assert hidden["visibility"] == "hidden"
        assert f"SECRET_{name.upper()}" in hidden["output"]
        assert f"SECRET_{name.upper()}" in outcome.stdout
        outcome.tests.remove(hidden)
        shown = outcome.test(f"test_{name}")["output"]
        assert ("PRINTED" in shown) is sees_stdout
        assert "hidden the expected output" in shown
    assert outcome.results["stdout_visibility"] == "hidden"
    assert "SECRET" not in json.dumps(outcome.results)


@pytest.mark.docker
@pytest.mark.parametrize(("details", "expected", "sees_stdout"), HIDING)
def test_prairielearn_shows_hidden_expected_output_only_on_the_manual_grading_page(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
    details: str, expected: str, sees_stdout: bool,
) -> None:
    outcome = grade_prairielearn_locally(secrets(details, expected), student=ECHO)
    outcome.assert_graded(10)
    page = results_element.render(outcome.written)
    assert "SECRET" not in page
    assert ("PRINTED" in page) is sees_stdout
    assert text(page).count("Expected output: (hidden)") == 3
    for_instructor = results_element.render(outcome.written, manual_grading=True)
    for name in ("OWN", "SHARED", "PARTIAL"):
        assert f"SECRET_{name}" in for_instructor
        assert f"SECRET_{name}" in outcome.stdout


def test_a_passed_test_with_a_hidden_diff_adds_no_hidden_entry(grade: Grade) -> None:
    outcome = compare(
        grade, "x", "self.add_diff(result, 'SECRET', hide_expected=True)",
        "self.cur_test.score = 1")
    outcome.assert_graded(100)
    assert len(outcome.tests) == 1


def test_a_hidden_diff_stays_hidden_when_a_later_test_stops_the_run(
    grade_prairielearn: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn(
        secrets("", f", {HIDE_EXPECTED}")
        + "    @weight(0.0)\n    def test_z(self): raise UngradableSubmissionError('stop')\n", student=ECHO)
    runs = [run for test in outcome.tests for run in test.get("program_runs", ())]
    hidden = [run["expected_output"] for run in runs if "expected_output" in run]
    assert len(hidden) == 3
    assert all(each["hidden"] is True for each in hidden)


# On a passed test


EVEN_IF_PASSED = "add_diff_even_if_test_passes=True"


def test_a_diff_can_be_shown_on_a_passed_test(grade_locally: Grade) -> None:
    """Only the student program it is for is shown, and the log has it too."""
    outcome = compare(
        grade_locally, "PRINTED", "self.run_student_program('echo UNRELATED')",
        "other = self.run_student_program('python3 student.py', stdin='other')",
        "self.add_diff(other, 'FORGOTTEN')", f"self.add_diff(result, 'WANTED', {EVEN_IF_PASSED})",
    )
    outcome.assert_graded(100)
    test = outcome.test("test_a")
    assert test["status"] == "passed"
    assert expected_shown(test) == ["WANTED"]
    shown = json.dumps(test)
    assert "PRINTED" in shown
    assert "UNRELATED" not in shown and "FORGOTTEN" not in shown
    assert "WANTED" in outcome.stdout


def test_a_later_diff_decides_whether_a_passed_test_shows_it(grade_locally: Grade) -> None:
    outcome = compare(
        grade_locally, "x", f"self.add_diff(result, 'y', {EVEN_IF_PASSED})",
        "self.add_diff(result, 'z')")
    outcome.assert_graded(100)
    assert expected_shown(outcome.test("test_a")) == []


def test_a_passed_test_shows_the_shared_run_its_diff_is_for(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    (group,) = grade_prairielearn_locally(f"""
class TestShared(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_student_program("cat", stdin="UNRELATED")
        cls.result = cls.run_student_program("echo PRINTED")
    def test_a(self): self.add_diff(self.result, "WANTED", {EVEN_IF_PASSED})
    def test_b(self): pass
""", student=ECHO).written["tests"]
    assert group["status"] == "passed"
    assert [run["stdout"] for run in group["program_runs"]] == ["PRINTED\n"]
    first, second = group["tests"]
    assert expected_shown(first) == ["WANTED"]
    assert "program_runs" not in second


@pytest.mark.parametrize(("details", "expected"), [
    pytest.param(f", {HIDE_DETAILS}", "", id="hide_details"),
    pytest.param("", f", {HIDE_EXPECTED}", id="hide_expected"),
])
def test_gradescope_hides_the_secret_on_a_passed_test(
    grade_locally_on_gradescope: Grade, details: str, expected: str,
) -> None:
    outcome = grade_locally_on_gradescope(f"""
class TestSecret(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program("echo x"{details})
        self.add_diff(result, "SECRET", {EVEN_IF_PASSED}{expected})
""")
    outcome.assert_graded(100)
    hidden = outcome.test("test_a (hidden from students)")
    assert (hidden["visibility"], hidden["status"]) == ("hidden", "passed")
    assert "SECRET" in hidden["output"]
    outcome.tests.remove(hidden)
    assert "hidden the expected output" in outcome.test("test_a")["output"]
    assert "SECRET" not in json.dumps(outcome.results)


@pytest.mark.docker
@pytest.mark.parametrize(("details", "expected"), [(f", {HIDE_DETAILS}", ""), ("", f", {HIDE_EXPECTED}")])
def test_prairielearn_hides_the_secret_on_a_passed_test(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
    details: str, expected: str,
) -> None:
    outcome = grade_prairielearn_locally(f"""
class TestSecret(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program("echo x"{details})
        self.add_diff(result, "SECRET", {EVEN_IF_PASSED}{expected})
""")
    outcome.assert_graded(100)
    page = results_element.render(outcome.written)
    assert "Expected output: (hidden)" in text(page)
    assert "SECRET" not in page
    assert "SECRET" in results_element.render(outcome.written, manual_grading=True)


def test_a_hidden_diff_on_a_passed_test_stays_hidden_when_a_later_test_stops_the_run(
    grade_locally: Grade,
) -> None:
    outcome = grade_locally(f"""
class TestStopped(CrossgradeTestCase):
    def test_a(self):
        self.add_diff(
            self.run_student_program("echo x"), "SECRET", {HIDE_EXPECTED}, {EVEN_IF_PASSED})
    def test_b(self): raise UngradableSubmissionError("stop")
""")
    visible = json.dumps([test for test in outcome.tests if test.get("visibility") != "hidden"])
    assert "SECRET" in json.dumps(outcome.results)
    if "program_runs" in visible:
        assert expected_shown(outcome.test("test_a")) == [{"value": "SECRET", "hidden": True}]
    else:
        assert "SECRET" not in visible + outcome.results["output"]
