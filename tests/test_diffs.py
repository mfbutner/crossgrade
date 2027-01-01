"""What a diff highlights, who sees it, and that it can't cost a student their grade."""

import json
import random
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from conftest import (
    GradePrairieLearn, Outcome, Platform, ResultsElement, make_grade,
)
from crossgrade.comparison import first_difference
from crossgrade.diffs import compute_diff
from crossgrade.excerpt import shorten_for_diff
from crossgrade.projection.common import MAX_DIFF_SIZE
from crossgrade.result import Comparison, DiffPiece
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
    # Here the two lines `a` are matched, and words still move from one side of them to the other.
    pytest.param("z\na b\na\nq", "y\na\nb a\nr",
                 ["1:[z] | 1:[y]", "2:a b | -", "3:a | 2:a", "- | 3:b a", "4:[q] | 4:[r]"],
                 id="words-moved-past-a-line-that-is-the-same"),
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


def test_each_run_has_its_own_diff(tmp_path: Path) -> None:
    outcome = compare(
        make_grade("local", tmp_path, "prairielearn"), "x",
        "other = self.run_student_program('python3 student.py', stdin='y')",
        "self.run_student_program('echo unchecked')",
        "self.add_diff(result, 'A1')",
        "self.add_diff(other, 'B1')", "self.cur_test.score = 0.5",
    )
    outcome.assert_graded(50)
    assert [marked(diff) for diff in diffs(outcome)] == [["1:[A1] | 1:[x]"], ["1:[B1] | 1:[y]"]]


def test_a_passed_test_has_no_diff(tmp_path: Path) -> None:
    grade = make_grade("local", tmp_path, "prairielearn")
    outcome = compare(grade, "x", "self.add_diff(result, 'y')")
    outcome.assert_graded(100)
    assert diffs(outcome) == []


@pytest.mark.parametrize(("expected", "printed", "rows"), [
    ("a  b\nc", "a b\nc\n", ["1:a  b | 1:a b", "2:c | 2:c"]),
    ("a b", "a\nb", ["1:a b | 1:a", "- | 2:b"]),
    ("", " \n", ["- | 1: "]),
    ("", "", []),
])
def test_output_that_matches_has_a_diff_with_nothing_highlighted(
    tmp_path: Path, expected: str, printed: str, rows: list[str],
) -> None:
    outcome = compare(
        make_grade("local", tmp_path, "prairielearn"), printed,
        f"self.add_diff(result, {expected!r}, add_diff_even_if_test_passes=True)")
    outcome.assert_graded(100)
    (diff,) = diffs(outcome)
    assert marked(diff) == rows
    assert diff.get("note") == (None if rows else "Both outputs are empty.")


def test_very_long_output_that_matches_keeps_both_ends(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    outcome = grade_prairielearn_locally("""
class TestLong(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program("seq 1000000")
        self.add_diff(result, result.stdout, add_diff_even_if_test_passes=True)
""")
    outcome.assert_graded(100)
    (diff,) = diffs(outcome)
    numbers = [row["actual"]["number"] for row in diff["lines"]]
    assert (numbers[0], numbers[-1], len(numbers)) == (1, 1_000_000, 2_000)
    assert "[" not in "".join(marked(diff))
    assert "too long to show all of it" in diff["note"]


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
            self.add_diff(result, lines())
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


def comparison(expected: str, printed: str) -> Comparison:
    difference = first_difference(expected, printed)
    assert difference is not None
    return shorten_for_diff(expected, printed, difference)


def random_words(alphabet: Sequence[str], seed: int) -> str:
    return " ".join(random.Random(seed).choices(alphabet, k=100_000))


CHINESE = [chr(0x4e00 + i) for i in range(20_000)]


@pytest.mark.parametrize(("expected", "printed"), [
    pytest.param("a" * 2495 + "1", "ab" * 2495 + "2", id="word-that-is-slow-to-clean-up"),
    pytest.param("abcd" * 1247 + "1", "abdc" * 1247 + "2", id="another-such-word"),
    pytest.param(random_words("abcd", 1), random_words("abcd", 2), id="repeated-words"),
    pytest.param(random_words(CHINESE, 1), random_words(CHINESE, 2), id="mostly-distinct-words"),
])
@pytest.mark.parametrize("seconds", [0.1, 1.2])
def test_every_step_of_a_diff_stays_within_the_limit(
    expected: str, printed: str, seconds: float,
) -> None:
    both = comparison(expected, printed)
    # Other programs can slow this one down, so allow as long as similar work takes just now.
    started = time.process_time()
    pieces = [DiffPiece(str(number), differs=False) for number in range(1_600_000)]
    allowed = time.process_time() - started
    del pieces
    started = time.process_time()
    diff = compute_diff(both, seconds=seconds, max_size=MAX_DIFF_SIZE)
    assert time.process_time() - started < seconds + allowed
    assert diff.approximate
    assert any(row.differs for row in diff.rows)


@pytest.mark.parametrize(("length", "approximate"), [(10_000, False), (10_001, True)])
def test_a_very_long_word_is_highlighted_whole(length: int, approximate: bool) -> None:
    middle = "a" * (length - 2)
    diff = compute_diff(comparison(f"1{middle}2", f"3{middle}4"),
                        seconds=60, max_size=MAX_DIFF_SIZE)
    (row,) = diff.rows
    assert row.actual is not None
    marked = [piece.text for piece in row.actual.pieces if piece.differs]
    assert marked == ([f"3{middle}4"] if approximate else ["3", "4"])
    assert diff.approximate is approximate


# Length


def lines(diff: Json, side: str) -> list[Json]:
    return [row[side] for row in diff["lines"] if row[side] is not None]


def content(line: Json) -> str:
    pieces: list[str | dict[str, str]] = line["pieces"]
    return "".join(piece if isinstance(piece, str) else next(iter(piece.values()))
                   for piece in pieces)


def long_diff(grade: GradePrairieLearn, expected: str, printed: str) -> Json:
    """The diff of two outputs, given as code because they can have millions of characters."""
    outcome = grade(f"""
class TestLong(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program(["python3", "student.py", {printed!r}])
        self.assert_output(result, {expected})
""", student="import sys\nsys.stdout.write(eval(sys.argv[1]))\n")
    outcome.assert_graded(0)
    (diff,) = diffs(outcome)
    return diff


TOO_LONG = "This comparison is too long to show all of it."


def left_out(lines: str) -> str:
    return (f"{TOO_LONG} Left out of the expected output: {lines}. "
            f"Left out of your program's output: {lines}.")


def same_but(line: int, count: int, text: str = "a") -> tuple[str, str]:
    """Code for two outputs of `count` lines that differ only on one."""
    every = f"{text!r} + '\\n'"
    return (f"({every}) * {count}",
            f"({every}) * {line - 1} + 'WRONG\\n' + ({every}) * {count - line}")


@pytest.mark.parametrize(("count", "line", "missing", "shown"), [
    pytest.param(2_000, 3, "", 2_000, id="most-lines-early"),
    pytest.param(2_000, 2_000, "", 2_000, id="most-lines-late"),
    pytest.param(2_001, 3, "line 2,001", 2_000, id="too-many-lines-early"),
    pytest.param(2_001, 2_000, "line 2,001", 2_000, id="too-many-lines-last-that-fits"),
    pytest.param(2_001, 2_001, "line 1,000", 2_000, id="too-many-lines-late"),
    # Half is for the difference and what follows it, and a quarter for the beginning.
    pytest.param(10_000, 5_000, "lines 501 to 4,499 and lines 6,000 to 10,000", 2_000,
                 id="past-the-limit"),
])
def test_a_diff_covers_2000_lines_around_the_first_difference(
    grade_prairielearn_locally: GradePrairieLearn, count: int, line: int, missing: str, shown: int,
) -> None:
    diff = long_diff(grade_prairielearn_locally, *same_but(line, count))
    assert diff.get("note") == (left_out(missing) if missing else None)
    assert len(diff["lines"]) == shown
    assert [row for row in marked(diff) if "[" in row] == [f"{line}:[a] | {line}:[WRONG]"]


@pytest.mark.parametrize(("line", "extra", "missing"), [
    pytest.param(2, "", "", id="most-characters-early"),
    pytest.param(200, "", "", id="most-characters-late"),
    pytest.param(2, "z", "line 201", id="too-many-characters-early"),
    pytest.param(201, "z", "line 100", id="too-many-characters-late"),
])
def test_a_diff_covers_200000_characters(
    grade_prairielearn_locally: GradePrairieLearn, line: int, extra: str, missing: str,
) -> None:
    """Each output has 200 lines of 1,000 characters, and perhaps one more character."""
    def output(word: str) -> str:
        lines = [f"('a' * 999 + '\\n') * {line - 1}"]
        if line <= 200:
            lines += [f"{word!r} * 999 + '\\n'", f"('a' * 999 + '\\n') * {200 - line}", repr(extra)]
        else:
            lines.append(repr(word))
        return " + ".join(lines)

    diff = long_diff(grade_prairielearn_locally, output("b"), output("c"))
    assert diff.get("note") == (left_out(missing) if missing else None)
    assert len(diff["lines"]) == 200
    (wrong,) = [row for row in marked(diff) if "[b" in row]
    assert wrong.startswith(f"{line}:")


@pytest.mark.parametrize(("before", "after", "gaps"), [
    pytest.param(0, 199_999, [], id="longest-early"),
    pytest.param(199_999, 0, [], id="longest-late"),
    pytest.param(0, 200_000, ["1"], id="too-long-early"),
    pytest.param(200_000, 0, ["1,001"], id="too-long-late"),
    pytest.param(3_000_000, 3_000_000, ["2,900,000", "2,900,001"], id="past-the-limit"),
])
@pytest.mark.parametrize("words", [False, True], ids=["one-word", "many-words"])
def test_a_line_that_is_too_long_keeps_its_first_difference(
    grade_prairielearn_locally: GradePrairieLearn, before: int, after: int, gaps: list[str],
    words: bool,
) -> None:
    def output(wrong: str) -> str:
        if not words:
            return f"'a' * {before} + {wrong!r} + 'a' * {after}"
        return f"('aaa ' * {before // 4 + 1})[-{before}:] * {before > 0} + {wrong!r} + " \
               f"(' aaa' * {after // 4 + 1})[:{after}]"

    diff = long_diff(grade_prairielearn_locally, output("b"), output("c"))
    (row,) = diff["lines"]
    for side, change, wrong in (("expected", "removed", "b"), ("actual", "added", "c")):
        assert row[side]["number"] == 1
        pieces: list[str | dict[str, str]] = row[side]["pieces"]
        highlighted = "".join(piece[change] for piece in pieces
                              if not isinstance(piece, str))
        assert wrong in highlighted
        shown = content(row[side])
        assert shown.count("characters left out") == len(gaps)
        assert len(shown) <= 200_000 + 50 * len(gaps)
        assert len(shown) >= min(before + after + 1, 190_000)
        assert "a" in shown.partition("[...")[0] or not before
        # The unchanged part isn't highlighted, although it can be too long to compare.
        if words:
            assert highlighted == wrong
    assert diff.get("note") == (left_out("part of line 1") if gaps else None)


def test_lines_with_different_spacing_are_still_matched_after_a_cut(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    """The two sides are cut in different places, and nothing correct is highlighted."""
    diff = long_diff(
        grade_prairielearn_locally,
        "''.join(f'{i} x\\n' for i in range(9000))",
        "''.join(f'{i}  x\\n\\n' for i in range(9000)).replace('5000 ', '5oo0 ')",
    )
    assert [row for row in marked(diff) if "[" in row] == [
        "5001:5[00]0 x | 10001:5[oo]0  x"]
    assert "Left out of the expected output: lines " in diff["note"]
    assert "Left out of your program's output: lines " in diff["note"]
    for row in diff["lines"]:
        if row["expected"] and row["actual"] and content(row["actual"]):
            assert row["actual"]["number"] == 2 * row["expected"]["number"] - 1


# Memory


def test_the_text_kept_for_diffs_is_limited(grade_prairielearn_locally: GradePrairieLearn) -> None:
    """Whole, these outputs would take 480 MB. 10 comparisons of 400,000 characters are kept."""
    outcome = grade_prairielearn_locally("""
import gc, tracemalloc
class TestMany(CrossgradeTestCase):
    def check(self):
        for number in range(12):
            result = self.run_student_program(["python3", "student.py", str(number)])
            self.add_diff(result, "a" * 9_999_000 + "b")
    def test_a_passes(self):
        self.check()
    def test_b(self):
        tracemalloc.start()
        self.check()
        gc.collect()
        held = tracemalloc.get_traced_memory()[0]
        tracemalloc.stop()
        assert held < 6_000_000, held
        self.cur_test.score = 0.5
""", student="import sys\nsys.stdout.write('a' * 9_999_000 + 'c' + sys.argv[1])\n",
        course=projections("prairielearn", "diff_seconds=9, total_diff_seconds=30"))
    outcome.assert_graded(75)
    runs = outcome.test("test_b")["program_runs"]
    assert len(runs) == 12
    assert all(run["expected_output"] for run in runs)
    assert [bool(run["diff"]["lines"]) for run in runs] == [True] * 10 + [False] * 2
    for run in runs[10:]:
        assert "too long" in run["diff"]["note"]
        assert "doesn't affect your score" in run["diff"]["note"]


def test_replacing_a_diff_gives_back_its_room(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    """There is room for 10 as long as this. The last one added is the only one kept."""
    outcome = grade_prairielearn_locally("""
class TestReplaced(CrossgradeTestCase):
    def test_a(self):
        result = self.run_student_program(["python3", "student.py"])
        for _ in range(12): self.add_diff(result, "a" * 299_999 + "b")
        self.cur_test.score = 0.5
""", student="print('a' * 299_999 + 'c')\n")
    (diff,) = diffs(outcome)
    assert diff["lines"]


def test_a_failed_tests_diff_comes_before_those_of_passed_tests(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    """The passed test ran first, and its diffs alone could use all the room."""
    outcome = grade_prairielearn_locally("""
class TestOrder(CrossgradeTestCase):
    def test_a(self):
        for _ in range(3):
            result = self.run_student_program("python3 student.py", stdin="a a a a\\n" * 2_000)
            self.add_diff(result, "b b b b\\n" * 2_000, add_diff_even_if_test_passes=True)
    def test_b(self): self.assert_output(self.run_student_program("echo x"), "y")
""", student=ECHO)
    outcome.assert_graded(50)
    *passed, failed = diffs(outcome)
    assert marked(failed) == ["1:[y] | 1:[x]"]
    assert "too long" in passed[-1]["note"]


# Size


def test_diffs_together_are_no_larger_than_a_page_can_show(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    """Each full row counts as 15: itself and 7 pieces on each side. 60,000 fit."""
    outcome = grade_prairielearn_locally("""
class TestSizes(CrossgradeTestCase):
    def check(self, *sizes):
        for size in sizes:
            result = self.run_student_program("python3 student.py", stdin="a a a a\\n" * size)
            self.add_diff(result, "b b b b\\n" * size)
        self.cur_test.score = 0.5
    def test_a(self): self.check(2_000, 2_000)
    def test_b(self): self.check(1)
""", student=ECHO)
    outcome.assert_graded(50)
    fits, last, skipped = diffs(outcome)
    assert [len(diff["lines"]) for diff in (fits, last, skipped)] == [2_000, 2_000, 0]
    assert "note" not in fits and "note" not in last
    assert "too long" in skipped["note"]


@pytest.mark.parametrize(("last_lines", "is_shown"), [
    pytest.param(("a a\n", "b\n"), True, id="100-left"),
    pytest.param(("a\n" * 2, "b\n" * 2), False, id="99-left"),
])
def test_a_diff_needs_room_for_100_lines_and_pieces(
    grade_prairielearn_locally: GradePrairieLearn, last_lines: tuple[str, str], is_shown: bool,
) -> None:
    """The first two diffs take 30,000 and 29,895, and then 5 or 6 for these last lines."""
    printed, expected = last_lines
    outcome = grade_prairielearn_locally(f"""
class TestRoom(CrossgradeTestCase):
    def test_a(self):
        for count, printed, expected in (
            (2_000, "", ""), (1_993, {printed!r}, {expected!r}), (0, "x", "y"),
        ):
            result = self.run_student_program(
                "python3 student.py", stdin="a a a a\\n" * count + printed)
            self.add_diff(result, "b b b b\\n" * count + expected)
        self.cur_test.score = 0.5
""", student=ECHO, course=projections("prairielearn", "diff_seconds=30, total_diff_seconds=60"))
    outcome.assert_graded(50)
    first, second, third = diffs(outcome)
    assert "note" not in first and "note" not in second
    assert bool(third["lines"]) is is_shown
    assert ("too long" in third.get("note", "")) is not is_shown


def test_a_diff_with_too_many_pieces_keeps_its_first_difference(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    """Each row has 101 pieces on each side, so only 295 of the 1,000 fit."""
    expected, printed = "'b ' * 50 + '\\n'", "'a ' * 50 + '\\n'"
    diff = long_diff(grade_prairielearn_locally,
                     f"'same\\n' * 500 + ({expected}) * 1000", f"'same\\n' * 500 + ({printed}) * 1000")
    numbers = [line["number"] for line in lines(diff, "actual")]
    assert numbers == list(range(1, len(numbers) + 1))
    assert 501 < len(numbers) < 1_500
    assert diff["note"] == left_out(f"lines {len(numbers) + 1:,} to 1,500")


def test_one_line_with_too_many_pieces_keeps_its_first_difference(
    grade_prairielearn_locally: GradePrairieLearn,
) -> None:
    diff = long_diff(grade_prairielearn_locally, "'same ' * 100 + 'b ' * 50_000",
                     "'same ' * 100 + 'a ' * 50_000")
    (row,) = diff["lines"]
    assert row["actual"]["pieces"][:2] == ["same " * 100, {"added": "a"}]
    assert row["expected"]["pieces"][:2] == ["same " * 100, {"removed": "b"}]
    assert len(row["actual"]["pieces"]) > 10_000
    assert "characters left out ...]" in row["actual"]["pieces"][-1]
    assert diff["note"] == left_out("part of line 1")


NOISE = """
import random
import sys
random.seed(sys.argv[1])
print("".join(random.choices("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
                             k=int(sys.argv[2]))))
"""
NOISY = """
class TestNoise(CrossgradeTestCase):
    def check(self, *sizes):
        for size in sizes:
            result = self.run_student_program(["python3", "student.py", f"{self.id()}{size}", str(size)])
            self.add_diff(result, "WANTED")
        self.cur_test.score = 0.5
"""


@pytest.mark.docker
def test_results_that_are_too_large_lose_their_largest_diffs_first(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
    tmp_path: Path,
) -> None:
    outcome = grade_prairielearn_locally(NOISY + """
    def test_a(self): self.check(150_001, 20_000, 150_002)
    def test_b(self): self.check(*range(120_000, 120_008))
    def test_c(self): pass
""", student=NOISE)
    outcome.assert_graded(200 / 3)
    assert (tmp_path / "root/results/results.json").stat().st_size <= 1_000_000
    first, second, third = outcome.tests
    assert [test["name"] for test in outcome.tests] == ["test_a", "test_b", "test_c"]
    assert [bool(run["diff"]["lines"]) for run in first["program_runs"]] == [False, True, False]
    kept = [bool(run["diff"]["lines"]) for run in second["program_runs"]]
    assert 0 < sum(kept) < 8
    for diff in diffs(outcome):
        assert diff["lines"] or "too large, so the differences were left out" in diff["note"]
    # Nothing else was removed.
    assert all(run["stdout"] and run["expected_output"] == "WANTED"
               for test in (first, second) for run in test["program_runs"])
    assert "message" not in first and third["status"] == "passed"
    assert "the differences were left out" in text(results_element.render(outcome.written))


@pytest.mark.docker
def test_other_output_is_left_out_only_after_every_diff(
    grade_prairielearn_locally: GradePrairieLearn, results_element: ResultsElement,
    tmp_path: Path,
) -> None:
    outcome = grade_prairielearn_locally(NOISY + """
    def test_a(self): self.check(*range(9_900, 9_970))
    def test_b(self): self.check(*range(9_900, 9_960))
    def test_c(self): self.check(9_900)
""", student=NOISE)
    outcome.assert_graded(50)
    assert (tmp_path / "root/results/results.json").stat().st_size <= 1_000_000
    assert [test["score"] for test in outcome.tests] == [0.5] * 3
    first, second, third = outcome.tests
    assert "left out" in first["message"] and "program_runs" not in first
    assert len(second["program_runs"]) == 60 and len(third["program_runs"]) == 1
    assert all(diff["lines"] == [] and diff["note"] for diff in diffs(outcome))
    assert "test_a" in text(results_element.render(outcome.written))
