"""The HTML that Gradescope is sent for a diff: what it shows, that it is safe, and its size."""

import json
import re
from collections.abc import Sequence
from html.parser import HTMLParser
from typing import Any, override

import pytest

from conftest import Grade, Outcome
from crossgrade.messages import Block
from crossgrade.result import Diff, DiffLine, DiffPiece, DiffRow
from crossgrade.targets.gradescope_html import write_blocks
from test_comparing_output import ECHO, HIDING, compare, secrets

type Json = dict[str, Any]

MAX_HTML = 90_000
MAX_ALL_DIFFS = 1_000_000
SKIPPED = "The differences aren't shown, because all the comparisons together are too long."
TOO_LONG = "This comparison is too long to show all of it."
TAGS = {"pre", "p", "div", "table", "tbody", "thead", "tr", "th", "td", "span", "del", "ins",
        "details", "summary"}


class Page(HTMLParser):
    """Reads a test's HTML, and fails if it isn't well-formed or has anything unexpected."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.open: list[str] = []
        self.text = ""
        """Everything except the tables."""
        self.tables: list[list[list[str]]] = []
        """Each table's rows, with [brackets] around what is highlighted."""
        self.collapsed: list[int] = []
        """Which of the tables are in a closed `details`."""
        self.widths: list[list[str]] = []
        """How wide each table's columns are."""
        self.feed(html)
        self.close()
        assert self.open == []

    @property
    def rows(self) -> list[str]:
        return [" | ".join(row) for table in self.tables for row in table]

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        assert tag in TAGS
        assert {name for name, _ in attrs} <= {"style", "colspan"}, "details must start closed"
        self.open.append(tag)
        style = dict(attrs).get("style") or ""
        if tag == "table":
            self.tables.append([])
            self.widths.append([])
            if "details" in self.open:
                self.collapsed.append(len(self.tables) - 1)
        elif tag == "tr":
            self.tables[-1].append([])
        elif tag in ("td", "th"):
            self.tables[-1][-1].append("")
            if len(self.tables[-1]) == 1:
                self.widths[-1] += re.findall(r"(?:^|;)width:([^;]+)", style)
        elif tag in ("del", "ins"):
            assert "background-color:" + {"del": "#fbe1e1", "ins": "#d9f2df"}[tag] in style
            self.handle_data("[")

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag in ("del", "ins"):
            self.handle_data("]")
        assert self.open.pop() == tag

    @override
    def handle_data(self, data: str) -> None:
        if "table" in self.open:
            self.tables[-1][-1][-1] += data
        else:
            self.text += data


def page_of(test: Json) -> Page:
    assert test["output_format"] == "html"
    assert len(test["output"]) <= MAX_HTML
    return Page(test["output"])


def graded(grade: Grade, printed: str, expected: str, *lines: str) -> Json:
    outcome = compare(grade, printed, *lines, f"self.assert_output(result, {expected!r})")
    outcome.assert_graded(0)
    return outcome.test("test_a")


LONG_STUDENT = "import sys\nsys.stdout.write(eval(sys.argv[1]))\n"


def long_test(grade: Grade, *pairs: tuple[str, str], more: Sequence[str] = ()) -> Outcome:
    """Compare several outputs, given as code because they can be very long."""
    body = [
        f"self.add_diff(self.run_student_program(['python3', 'student.py', {printed!r}]), "
        f"{expected})" for expected, printed in pairs]
    outcome = grade(
        "class TestLong(CrossgradeTestCase):\n    def test_a(self):\n"
        + "".join(f"        {line}\n" for line in [*body, *more, "self.cur_test.score = 0.5"]),
        student=LONG_STUDENT)
    outcome.assert_graded(50)
    return outcome


# Display


def test_a_diff_is_a_table_beside_the_other_output(grade_locally_on_gradescope: Grade) -> None:
    test = graded(grade_locally_on_gradescope, "I  recieved\tit\nsame\nextra\n",
                  "I received it\nsame\n")
    page = page_of(test)
    assert page.rows == [
        "# | Expected output | # | Your output",
        "1 | I·rec[e]ived·it | 1 | I··reci[e]ved→it",
        "2 | same | 2 | same",
        " |  | 3 | [extra]",
    ]
    assert "expected output:\nI received it\nsame" in page.text
    assert "stdout:\nI  recieved\tit\nsame\nextra" in page.text
    assert "Prev" not in test["output"] and "<button" not in test["output"]


def test_long_unchanged_parts_are_collapsed_in_line_with_the_rest(
    grade_locally_on_gradescope: Grade,
) -> None:
    lines = [f"line {number}" for number in range(1, 31)]
    printed = lines.copy()
    printed[9] = printed[16] = printed[24] = "x"
    page = page_of(graded(grade_locally_on_gradescope, "\n".join(printed), "\n".join(lines)))
    # 3 lines stay visible beside each change, and 6 between two changes aren't collapsed.
    assert page.collapsed == [1, 3]
    assert [len(table) for table in page.tables] == [4, 3, 14, 1, 9]
    assert "Show 3 unchanged lines" in page.text
    assert "Show 1 unchanged line" in page.text
    first, *others = page.widths
    assert len(first) == 4
    assert all(widths == first for widths in others)
    assert sum(float(width.removesuffix("%")) for width in first) == 100


def test_a_passed_test_can_show_that_nothing_differs(grade_locally_on_gradescope: Grade) -> None:
    outcome = compare(grade_locally_on_gradescope, "a\nb",
                      "self.add_diff(result, 'a b', add_diff_even_if_test_passes=True)")
    outcome.assert_graded(100)
    page = page_of(outcome.test("test_a"))
    assert page.rows[1:] == ["1 | a·b | 1 | a", " |  | 2 | b"]
    assert "No differences" in page.text


def test_every_other_test_is_plain_text(grade_locally_on_gradescope: Grade) -> None:
    outcome = grade_locally_on_gradescope("""
class TestMixed(CrossgradeTestCase):
    def test_a(self): self.assert_output(self.run_student_program("echo x"), "y")
    def test_b(self): self.fail("<b>no</b>")
    def test_c(self): self.add_diff(self.run_student_program("echo x"), "y")
    def test_d(self):
        self.assert_output(self.run_student_program("echo x"), "y", hide_expected=True)
""")
    assert [(test["name"], test["output_format"]) for test in outcome.tests] == [
        ("test_a", "html"), ("test_b", "text"), ("test_c", "text"), ("test_d", "text"),
        ("test_d (hidden from students)", "html"),
    ]
    assert outcome.test("test_b")["output"] == "<b>no</b>"
    assert outcome.results["output_format"] == "text"


@pytest.mark.parametrize(("limits", "says", "is_html"), [
    ("diff_seconds=1e-9", "This comparison is approximate.", True),
    ("total_diff_seconds=1e-9", "finding them would have taken too long", False),
])
def test_a_note_says_what_the_time_limits_did(
    grade_locally_on_gradescope: Grade, limits: str, says: str, is_html: bool,
) -> None:
    outcome = grade_locally_on_gradescope("""
class TestLate(CrossgradeTestCase):
    def test_a(self): self.assert_output(self.run_student_program("echo recieved"), "received")
""", course={"platforms/gradescope/projections.py": (
        "from crossgrade import gradescope_standard\n"
        f"PROJECTIONS = gradescope_standard(max_points=100, {limits})\n")})
    outcome.assert_graded(0)
    test = outcome.test("test_a")
    assert test["output_format"] == ("html" if is_html else "text")
    shown = page_of(test).text if is_html else test["output"]
    assert says in shown
    assert "expected output:\nreceived" in shown


# Safety


ATTACK = (
    "</td></table></pre><script>alert(1)</script>\n<img src=x onerror='alert(2)'>\n"
    "&lt;b&gt; &amp; &#60; \" ' <!-- <![CDATA[ <style>*{color:red}</style>\n"
)


def test_markup_is_shown_exactly_everywhere(grade_locally_on_gradescope: Grade) -> None:
    outcome = compare(
        grade_locally_on_gradescope, ATTACK,
        f"self.cur_test.message = 'MESSAGE ' + {ATTACK!r}",
        f"other = self.run_student_program(['python3', 'student.py', {ATTACK!r}], "
        f"env={{'NAME': {ATTACK!r}}})",
        "self.add_diff(other, 'x')",
        f"self.assert_output(result, 'EXPECTED ' + {ATTACK!r})",
    )
    test = outcome.test("test_a")
    page = page_of(test)
    assert "<script" not in test["output"] and "<img" not in test["output"]
    for before in ("MESSAGE ", "stdin:\n", "stdout:\n", "expected output:\nEXPECTED "):
        assert before + ATTACK.rstrip() in page.text
    assert page.text.count("onerror") >= 6, "the command and the environment have it too"
    printed = [row.split(" | ")[-1] for row in page.rows]
    for line in ATTACK.splitlines():
        assert line.replace(" ", "·") in printed


def test_characters_that_html_cannot_have_are_shown_as_symbols(
    grade_locally_on_gradescope: Grade,
) -> None:
    test = graded(grade_locally_on_gradescope, "a\x00b\x1b[31m\x7f", "x")
    assert page_of(test).rows[1] == "1 | [x] | 1 | [a␀b␛[31m␡]"
    assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", test["output"])


@pytest.mark.parametrize(("details", "expected", "sees_stdout"), HIDING)
def test_a_hidden_diff_is_only_in_the_hidden_entry(
    grade_locally_on_gradescope: Grade, details: str, expected: str, sees_stdout: bool,
) -> None:
    outcome = grade_locally_on_gradescope(secrets(details, expected), student=ECHO)
    outcome.assert_graded(10)
    for name in ("own", "shared", "partial"):
        hidden = outcome.test(f"test_{name} (hidden from students)")
        assert hidden["visibility"] == "hidden"
        assert f"1 | [SECRET_{name.upper()}] | 1 | [PRINTED]" in page_of(hidden).rows
        outcome.tests.remove(hidden)
        shown = outcome.test(f"test_{name}")
        assert shown["output_format"] == "text"
        assert "differences" not in shown["output"]
        assert ("PRINTED" in shown["output"]) is sees_stdout
    assert "SECRET" not in json.dumps(outcome.results)


# Size


def shown_lines(page: Page) -> list[int]:
    """The line numbers of the student's output."""
    return [int(row[2]) for table in page.tables for row in table if row[2].isdigit()]


def test_the_most_lines_that_fit_and_one_more(grade_locally_on_gradescope: Grade) -> None:
    """Every line differs, so one more line always needs more room."""
    def page(count: int) -> Page:
        outcome = long_test(grade_locally_on_gradescope,
                            (f"'a\\n' * {count}", f"'b\\n' * {count}"))
        return page_of(outcome.test("test_a"))

    fits, too_many = 50, 1_000
    while too_many - fits > 1:
        count = (fits + too_many) // 2
        if TOO_LONG in page(count).text:
            too_many = count
        else:
            fits = count
    assert shown_lines(page(fits)) == list(range(1, fits + 1))
    over = page(too_many)
    kept = shown_lines(over)
    assert kept == list(range(1, len(kept) + 1))
    assert too_many - 5 <= len(kept) < too_many
    assert f"Left out of your program's output: line{'s' * (too_many - len(kept) > 1)} " in over.text


def test_lines_are_left_out_around_the_first_difference(
    grade_locally_on_gradescope: Grade,
) -> None:
    same = "''.join(f'line {i}\\n' for i in range(1, 1501))"
    outcome = long_test(grade_locally_on_gradescope,
                        (same + " + 'x\\n' * 400", same + " + 'y\\n' * 400"))
    page = page_of(outcome.test("test_a"))
    kept = shown_lines(page)
    assert kept[0] == 1 and "1501 | [x] | 1501 | [y]" in page.rows
    gaps = [(a, b) for a, b in zip(kept, kept[1:], strict=False) if b != a + 1]
    ((before, after),) = gaps
    assert before < after < 1501 < kept[-1] < 1900
    assert f"lines {before + 1:,} to {after - 1:,} and lines {kept[-1] + 1:,} to 1,900" in page.text


@pytest.mark.parametrize("character", ["a", "<", "&", " "])
def test_one_line_that_is_too_long_keeps_its_first_difference(
    grade_locally_on_gradescope: Grade, character: str,
) -> None:
    same = f"'start ' + {character * 60!r} * 2000"
    outcome = long_test(grade_locally_on_gradescope, (same + " + ' x'", same + " + ' y'"))
    (_, row) = page_of(outcome.test("test_a")).rows
    assert row.startswith("1 | start") and row.endswith("[y]") and "[x]" in row
    assert "characters left out ...]" in row


def test_long_text_is_shortened_before_a_diff(grade_locally_on_gradescope: Grade) -> None:
    """`&` takes 5 characters of HTML, so these texts would be 500,000 without the diffs."""
    outcome = long_test(
        grade_locally_on_gradescope,
        ("'&' * 20_000", "'&' * 20_000 + ' wrong'"), ("'x'", "'&' * 20_000"), ("'x'", "'y'"),
        more=["self.cur_test.message = 'FIRST' + '&' * 50_000 + 'LAST'"])
    page = page_of(outcome.test("test_a"))
    assert page.text.startswith("FIRST&") and "&LAST" in page.text
    for label in ("stdout:\n", "expected output:\n", "differences:"):
        assert page.text.count(label) == 3, "each output keeps its label"
    assert "1 | [x] | 1 | [y]" in page.rows


def test_a_small_diff_stays_whole_beside_large_ones(grade_locally_on_gradescope: Grade) -> None:
    large = ("'a\\n' * 1000", "'b\\n' * 1000")
    page = page_of(long_test(
        grade_locally_on_gradescope, large, large, ("'x'", "'y'")).test("test_a"))
    assert page.text.count(TOO_LONG) == 2
    assert page.rows.count("1 | [a] | 1 | [b]") == 2
    assert page.rows[-1] == "1 | [x] | 1 | [y]"


def test_a_test_with_very_many_comparisons_still_fits(
    grade_locally_on_gradescope: Grade,
) -> None:
    outcome = grade_locally_on_gradescope("""
class TestMany(CrossgradeTestCase):
    def test_a(self):
        for number in range(150):
            self.add_diff(self.run_student_program(f"echo {number}"), f"w{number}\\n" * 20)
        self.cur_test.score = 0.5
""")
    outcome.assert_graded(50)
    page = page_of(outcome.test("test_a"))
    assert "Command: echo 0\n" in page.text and "Command: echo 149\n" in page.text
    assert re.search(r"\[\.\.\. \d+ student programs left out \.\.\.\]", page.text)
    # The first diffs are shown, and the last ones are skipped.
    assert "1 | [w]0 | 1 | 0" in page.rows
    assert "1 | [w]149 | 1 | 149" not in page.rows
    assert page.text.rstrip().endswith("This doesn't affect your score.")


@pytest.mark.parametrize(("count", "left_out"), [(40, False), (41, True)])
def test_40_student_programs_are_shown_with_their_diffs(
    grade_locally_on_gradescope: Grade, count: int, left_out: bool,
) -> None:
    outcome = grade_locally_on_gradescope(f"""
class TestMany(CrossgradeTestCase):
    def test_a(self):
        for number in range({count}):
            self.add_diff(self.run_student_program(f"echo {{number}}"), "x")
        self.cur_test.score = 0.5
""")
    outcome.assert_graded(50)
    page = page_of(outcome.test("test_a"))
    assert page.text.count("Command: echo ") == 40
    assert ("[... 1 student programs left out ...]" in page.text) is left_out


@pytest.mark.parametrize(("room", "output_format"), [(2_000, "html"), (1_999, "text")])
def test_a_diff_needs_room_for_2000_characters(room: int, output_format: str) -> None:
    line = DiffLine(number=1, pieces=(DiffPiece("a" * 5_000, differs=True),))
    diff = Diff(rows=(DiffRow(expected=line, actual=line),), expected_lines=1, actual_lines=1)
    output = write_blocks([Block(parts=("message",), diff=diff)], diff_room=room)
    assert output.format == output_format
    assert output.diff_size <= room
    assert (SKIPPED in output.text) is (output_format == "text")


def test_long_text_everywhere_in_many_comparisons_still_fits(
    grade_locally_on_gradescope: Grade,
) -> None:
    long = "'&' * 9_000"
    outcome = grade_locally_on_gradescope(f"""
class TestLong(CrossgradeTestCase):
    def test_a(self):
        for number in range(40):
            result = self.run_student_program(
                ["python3", "student.py", {long}], stdin={long}, env={{"NAME": {long}}}, cwd=".")
            self.add_diff(result, {long} + " x")
        self.cur_test.score = 0.5
        self.cur_test.message = {long}
""", student="import sys\nprint(sys.argv[1])\nprint(sys.argv[1], file=sys.stderr)\n")
    outcome.assert_graded(50)
    page = page_of(outcome.test("test_a"))
    assert page.text.count("characters left out") > 200
    assert page.rows[1].startswith("1 | &")


@pytest.mark.parametrize("options", ["", ", hide_expected=True"], ids=["shown", "hidden"])
def test_all_diffs_together_have_a_limit(
    grade_locally_on_gradescope: Grade, options: str,
) -> None:
    outcome = grade_locally_on_gradescope(f"""
class TestAll(CrossgradeTestCase):
    def check(self):
        result = self.run_student_program("python3 student.py")
        self.cur_test.score = 0.5
        self.assert_output(result, "w\\n" * 500{options})
""" + "".join(f"    def test_{i:02}(self): self.check()\n" for i in range(16)),
        student="print('v\\n' * 500)")
    outcome.assert_graded(50)
    tests = [test for test in outcome.tests
             if not options or test["name"].endswith("(hidden from students)")]
    assert len(tests) == 16
    formats = [test["output_format"] for test in tests]
    shown = formats.count("html")
    assert formats == ["html"] * shown + ["text"] * (16 - shown)
    size = 0
    for test in tests[:shown]:
        page_of(test)
        output: str = test["output"]
        # The first text is escaped, so the first table begins the diff.
        size += len(output) - output.index("<table")
    assert MAX_ALL_DIFFS * 0.9 < size <= MAX_ALL_DIFFS
    assert all(SKIPPED in test["output"] for test in tests[shown:])
    assert all("expected output:\nw\nw\n" in test["output"] for test in tests[shown:])
