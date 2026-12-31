"""What a diff highlights, who sees it, and that it can't cost a student their grade."""

import json
import time
from pathlib import Path
from typing import Any

import pytest

from conftest import (
    GradePrairieLearn, Outcome, Platform, ResultsElement, make_grade,
)
from test_comparing_output import ECHO, HIDING, compare, secrets, shared
from test_results_element import text

type Json = dict[str, Any]


def projections(platform: Platform, arguments: str) -> dict[str, str]:
    return {f"platforms/{platform}/projections.py": (
        f"from crossgrade import {platform}_standard\n"
        f"PROJECTIONS = {platform}_standard({arguments})\n"
    )}


def diffs(outcome: Outcome) -> list[Json]:
    return [run["diff"] for test in outcome.tests for run in test.get("program_runs", ())
            if "diff" in run]


def marked(diff: Json) -> list[str]:
    """Each row, with [brackets] around what is highlighted."""
    def side(line: Json | None) -> str:
        if line is None:
            return "-"
        pieces = [piece if isinstance(piece, str) else f"[{next(iter(piece.values()))}]"
                  for piece in line["pieces"]]
        return f"{line['number']}:{''.join(pieces)}"

    return [f"{side(row['expected'])} | {side(row['actual'])}" for row in diff["lines"]]


def diff_of(grade: GradePrairieLearn, expected: str, printed: str) -> Json:
    outcome = grade(f"""
class TestDiff(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program("python3 student.py", stdin={printed!r})
        self.assert_output(result, {expected!r})
""", student=ECHO)
    outcome.assert_graded(0)
    (diff,) = diffs(outcome)
    assert diff["spacing_ignored"] is True
    return diff


# Highlighting


@pytest.mark.parametrize(("expected", "printed", "rows"), [
    pytest.param("I received it\n", "I recieved it\n",
                 ["1:I rec[e]ived it | 1:I reci[e]ved it"], id="a-typo"),
    pytest.param("a cat sat", "a table sat",
                 ["1:a [cat] sat | 1:a [table] sat"], id="little-in-common"),
    pytest.param("hat 100 1000", "hello 1 1", ["1:[hat] 1[00] [1000] | 1:[hello] 1 [1]"],
                 id="less-than-a-third-in-common"),
    pytest.param("one two\n3\n", "one \t two \n4\n",
                 ["1:one two | 1:one \t two ", "2:[3] | 2:[4]"], id="spacing"),
    pytest.param("a b c\nd e\n", "a\nb  c d\ne\nx\n",
                 ["1:a b c | 1:a", "2:d e | 2:b  c d", "- | 3:e", "- | 4:[x]"], id="moved-words"),
    # The two lines `a` are equal, but matching them would mark words that only moved.
    pytest.param("a b\na\nz", "a\nb a\ny",
                 ["1:a b | 1:a", "2:a | 2:b a", "3:[z] | 3:[y]"], id="moved-words-that-repeat"),
    pytest.param("title\n\nend\n", "\n\nend\n",
                 ["1:[title] | -", "2: | 1:", "- | 2:", "3:end | 3:end"], id="a-missing-line"),
    pytest.param("1\n2\n3\n4\n", "1\n3\n\n4\n5\n",
                 ["1:1 | 1:1", "2:[2] | -", "3:3 | 2:3", "- | 3:", "4:4 | 4:4", "- | 5:[5]"],
                 id="line-numbers"),
    pytest.param("a\r\nb", "a\nc", ["1:a | 1:a", "2:[b] | 2:[c]"], id="windows-lines"),
    pytest.param("a", "", ["1:[a] | -"], id="nothing-printed"),
    pytest.param("", "a", ["- | 1:[a]"], id="nothing-expected"),
])
def test_only_what_made_the_output_wrong_is_highlighted(
    grade_prairielearn_locally: GradePrairieLearn, expected: str, printed: str, rows: list[str],
) -> None:
    diff = diff_of(grade_prairielearn_locally, expected, printed)
    assert marked(diff) == rows
    assert "approximate" not in diff
    assert "note" not in diff


# What is shown


def test_each_mismatch_shown_has_its_own_diff(tmp_path: Path) -> None:
    outcome = compare(
        make_grade("local", tmp_path, "prairielearn"), "x",
        "other = self.run_student_program('python3 student.py', stdin='y')",
        "self.run_student_program('echo unchecked')",
        "self.does_out_match(result, 'A1')", "self.does_out_match(result, 'A2')",
        "self.does_out_match(other, 'B1')", "self.cur_test.score = 0.5",
    )
    outcome.assert_graded(50)
    assert [marked(diff) for diff in diffs(outcome)] == [["1:[A1] | 1:[x]"], ["1:[B1] | 1:[y]"]]


def test_a_passed_test_has_no_diff(tmp_path: Path) -> None:
    grade = make_grade("local", tmp_path, "prairielearn")
    outcome = compare(grade, "x", "self.does_out_match(result, 'y')")
    outcome.assert_graded(100)
    assert diffs(outcome) == []


def test_a_run_from_setupclass_has_a_diff_on_the_test_that_compared_it(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    (group,) = grade_prairielearn_locally(shared(), student=ECHO).written["tests"]
    assert "diff" not in group["program_runs"][0]
    first, second, third = group["tests"]
    assert marked(first["program_runs"][0]["diff"]) == ["1:[WA]NTED[_A] | 1:[PRI]NTED"]
    assert marked(second["program_runs"][0]["diff"]) == ["1:[WA]NTED[_B] | 1:[PRI]NTED"]
    assert "program_runs" not in third


def test_an_ungradable_run_has_no_diffs(grade_prairielearn_locally: GradePrairieLearn) -> None:
    outcome = grade_prairielearn_locally("""
class TestStops(CrossgradeTestCase):
    def test_a(self): self.assert_output(self.run_student_program("echo x"), "WANTED")
    def test_b(self): raise UngradableSubmissionError("stop")
""")
    outcome.assert_submission_fault("stop")
    assert "WANTED" in json.dumps(outcome.written)
    assert diffs(outcome) == []


@pytest.mark.docker
@pytest.mark.parametrize(("details", "expected", "sees_stdout"), HIDING)
def test_a_hidden_diff_is_only_on_the_manual_grading_page(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
    details: str, expected: str, sees_stdout: bool,
) -> None:
    outcome = grade_prairielearn_locally(secrets(details, expected), student=ECHO)
    outcome.assert_graded(10)
    assert [diff["hidden"] for diff in diffs(outcome)] == [True] * 3
    # Without the expected output, a secret can only have come from the diff.
    for test in outcome.tests:
        for run in test.get("program_runs", ()):
            run.pop("expected_output", None)
    page = results_element.render(outcome.written)
    assert "SECRET" not in page
    assert text(page).count("Differences: (hidden)") == 3
    for_instructor = results_element.render(outcome.written, manual_grading=True)
    for name in ("OWN", "SHARED", "PARTIAL"):
        assert f"SECRET_{name}" in for_instructor


@pytest.mark.docker
def test_the_element_shows_a_diff_as_text(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
) -> None:
    attack = "<script>alert(1)</script>"
    diff = diff_of(grade_prairielearn_locally, "same\nwrong\n", f"same \n{attack}\n")
    page = results_element.render({"score": 0, "tests": [{"program_runs": [{"diff": diff}]}]})
    assert "<script>alert" not in page
    assert f"1 same 1 same · 2 wrong 2 {attack}" in text(page)
    assert "Changes: 1" in text(page)


# Time


@pytest.mark.parametrize(("platform", "arguments"), [
    ("gradescope", "max_points=100, diff_seconds=0"),
    ("gradescope", "max_points=100, total_diff_seconds=0"),
    *(("prairielearn", f"{name}={value}") for name in ("diff_seconds", "total_diff_seconds")
      for value in ("0", "-1", "'2'", "None", "float('inf')")),
])
def test_a_time_limit_that_is_not_a_positive_number_is_the_instructors_mistake(
    tmp_path: Path, platform: Platform, arguments: str,
) -> None:
    outcome = make_grade("local", tmp_path, platform)(
        "class TestAny(CrossgradeTestCase):\n    def test_a(self): pass\n",
        course=projections(platform, arguments),
    )
    outcome.assert_instructor_fault("diff_seconds must be a positive number")


# Each of these takes far longer than its limit to compare completely.
HARD = """
import random
RANDOM = random.Random(1)
def lines(): return "\\n".join("".join(RANDOM.choices("ab", k=8000)) for _ in range(50))
class TestHard(CrossgradeTestCase):
    def check(self, count):
        for _ in range(count):
            result = self.run_student_program("python3 student.py", stdin=lines())
            self.does_out_match(result, lines())
        self.cur_test.score = 0.25
"""


def test_one_deadline_covers_all_of_a_diffs_work(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    """The package's own timeout, which applies to each line here, would take about 50 seconds."""
    started = time.monotonic()
    outcome = grade_prairielearn_locally(
        HARD + "    def test_a(self): self.check(1)\n", student=ECHO)
    assert time.monotonic() - started < 10
    outcome.assert_graded(25)
    (diff,) = diffs(outcome)
    assert diff["approximate"] is True
    assert "expected_output" in outcome.tests[0]["program_runs"][0]


def test_a_diff_that_runs_out_of_time_highlights_whole_words(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn_locally("""
class TestLate(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program("echo I recieved it")
        self.cur_test.score = 0.5
        self.assert_output(result, "I received it")
""", course=projections("prairielearn", "diff_seconds=1e-9"))
    outcome.assert_graded(50)
    (diff,) = diffs(outcome)
    assert diff["approximate"] is True
    assert marked(diff) == ["1:I [received] it | 1:I [recieved] it"]


@pytest.mark.docker
def test_a_diff_there_is_no_time_for_is_replaced_by_a_note(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
) -> None:
    outcome = grade_prairielearn_locally(
        HARD + "    def test_a(self): self.check(3)\n", student=ECHO,
        course=projections("prairielearn", "diff_seconds=5, total_diff_seconds=0.5"))
    outcome.assert_graded(25)
    first, *others = diffs(outcome)
    assert first["lines"]
    assert first["approximate"] is True
    assert len(others) == 2
    for diff in others:
        assert diff["lines"] == []
        assert "too long" in diff["note"]
    assert all("expected_output" in run for run in outcome.tests[0]["program_runs"])
    page = text(results_element.render(outcome.written))
    assert page.count("doesn't affect your score") == 2
    assert page.count("This comparison is approximate") == 1


# Size


def test_diffs_together_are_no_larger_than_a_page_can_show(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    """Each of these rows counts as 3: itself and the two pieces in it."""
    outcome = grade_prairielearn_locally("""
class TestSizes(CrossgradeTestCase):
    def check(self, *sizes):
        for size in sizes:
            result = self.run_student_program("python3 student.py", stdin="a\\n" * size)
            self.does_out_match(result, "b\\n" * size)
        self.cur_test.score = 0.5
    def test_a(self): self.check(5_000, 15_000)
    def test_b(self): self.check(1)
""", student=ECHO)
    outcome.assert_graded(50)
    fits, last, left_out = diffs(outcome)
    assert [len(diff["lines"]) for diff in (fits, last, left_out)] == [5_000, 15_000, 0]
    assert "note" not in fits and "note" not in last
    assert "too long" in left_out["note"]


def test_a_diff_that_is_too_large_keeps_its_beginning(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    diff = diff_of(grade_prairielearn_locally, "b\n" * 20_001, "a\n" * 20_001)
    assert len(diff["lines"]) == 20_000
    assert diff["note"] == "This comparison is too long to show all of it."
