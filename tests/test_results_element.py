"""The PrairieLearn results element shows the right things to the right people.

Each test gives the element's `render()` what PrairieLearn gives it, inside PrairieLearn's own
image, and checks the HTML a person would see.
"""

import base64
import html
import json
import lzma
import re
from pathlib import Path
from typing import Any

import pytest

from conftest import ELEMENT, ElementError, ResultsElement

pytestmark = pytest.mark.docker

type Json = dict[str, Any]


def text(page: str) -> str:
    """What a person reads: the page without its tags, on one line."""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", page)).split())


def opened(page: str) -> list[str]:
    """The first line of everything that starts open, such as a test's name."""
    summaries = re.findall(r"<details[^>]*\sopen[^>]*>\s*<summary[^>]*>(.*?)</summary>", page, re.S)
    return [text(summary) for summary in summaries]


def collapsible(page: str) -> list[str]:
    return [text(s) for s in re.findall(r"<summary[^>]*>(.*?)</summary>", page, re.S)]


# The whole run


def test_a_file_with_only_a_score(results_element: ResultsElement) -> None:
    page = results_element.render({"score": 0.875})
    assert text(page) == "Score: 87.5%"
    assert collapsible(page) == []


def test_nothing_is_shown_outside_the_submission_panel_or_before_grading(
    results_element: ResultsElement,
) -> None:
    graded = {"succeeded": True, "results": {"score": 1}}
    assert results_element.render_feedback(graded, panel="question") == ""
    assert results_element.render_feedback(graded, panel="answer") == ""
    assert results_element.render_feedback({}) == ""


def test_the_header_shows_points_and_stays_visible_when_collapsed(
    results_element: ResultsElement,
) -> None:
    results = {"score": 1, "points": 20.0, "max_points": 20, "header": {"body": "Well done"}}
    page = results_element.render(results)
    assert opened(page) == ["Score: 20/20 (100%)"]
    assert "Well done" in text(page)

    closed = '<flexible-autograder-results header-expanded="false"></flexible-autograder-results>'
    page = results_element.render(results, element=closed)
    assert collapsible(page) == ["Score: 20/20 (100%)"]
    assert opened(page) == []


def test_zero_points_are_shown(results_element: ResultsElement) -> None:
    page = results_element.render({
        "score": 0, "points": 0, "max_points": 5,
        "tests": [{"name": "Adds", "points": 0, "max_points": 5}],
    })
    assert "Score: 0/5 (0%)" in text(page)
    assert "Failed [0/5] Adds" in text(page)


def test_regions_use_their_own_titles_and_default_ones(results_element: ResultsElement) -> None:
    results: Json = {"score": 1, "footer": {"body": "Bye"}, "tests": [{}, {"tests": [{}]}]}
    page = text(results_element.render(results))
    for title in ("Score: 100%", "Test Results", "Test 1", "Test Group 2", "Footer"):
        assert title in page

    results["header"] = {"title": "Midterm"}
    results["footer"]["title"] = "Notes"
    results["tests_title"] = "Checks"
    page = text(results_element.render(results))
    for title in ("Midterm: 100%", "Checks", "Notes"):
        assert title in page
    for title in ("Score", "Test Results", "Footer"):
        assert title not in page


def test_what_is_empty_has_no_collapse_control(results_element: ResultsElement) -> None:
    page = results_element.render({
        "score": 1, "footer": {"title": "Only a title"},
        "tests": [{"name": "Bare"}, {"name": "Bare group", "tests": []}],
    })
    assert collapsible(page) == ["Test Results"]
    page = results_element.render({"score": 1, "tests": [{"program_runs": [{}]}]})
    assert collapsible(page) == ["Test Results"]
    page = results_element.render({"score": 1, "footer": {"title": "Only a title"}})
    assert "Only a title" in text(page)
    assert "Footer" not in text(results_element.render({"score": 1, "footer": {}}))
    assert "Test Results" not in text(results_element.render({"score": 1, "tests": []}))


# Tests


@pytest.mark.parametrize(("fields", "icon"), [
    ({"status": "passed", "points": 0, "max_points": 2}, "Passed"),
    ({"status": "failed", "points": 2, "max_points": 2}, "Failed"),
    ({"points": 2, "max_points": 2}, "Passed"),
    ({"points": 1, "max_points": 2}, "Failed"),
    ({}, ""),
])
def test_pass_or_fail(results_element: ResultsElement, fields: Json, icon: str) -> None:
    page = text(results_element.render({"score": 1, "tests": [{"name": "Adds", **fields}]}))
    assert ("Passed" in page, "Failed" in page) == (icon == "Passed", icon == "Failed")


def test_a_test_with_a_score_but_no_points_shows_a_percentage(
    results_element: ResultsElement,
) -> None:
    page = results_element.render({"score": 0.5, "tests": [{"name": "Adds", "score": 0.5}]})
    assert "[50%] Adds" in text(page)


OPENING: Json = {
    "score": 0.5,
    "tests": [
        {"name": "Good", "status": "passed", "message": "ok"},
        {"name": "Bad", "status": "failed", "message": "no"},
        {"name": "Good group", "tests": [{"name": "Inner good", "status": "passed"}]},
        {"name": "Bad group", "tests": [
            {"name": "Inner bad", "status": "failed", "message": "no"},
        ]},
    ],
}


@pytest.mark.parametrize(("attributes", "expected"), [
    ("", ["Bad", "Bad group", "Inner bad"]),
    ('open-tests="all"', ["Good", "Bad", "Bad group", "Inner bad"]),
    ('open-tests="none" open-test-groups="all"', ["Good group", "Bad group"]),
    ('open-tests="none" open-test-groups="none"', []),
])
def test_what_starts_open(
    results_element: ResultsElement, attributes: str, expected: list[str],
) -> None:
    element = f"<flexible-autograder-results {attributes}></flexible-autograder-results>"
    page = results_element.render(OPENING, element=element)
    names = [re.sub("^(Passed|Failed) ", "", line) for line in opened(page)]
    assert names == ["Test Results", *expected]


def test_rounding_never_shows_a_full_score_that_was_not_earned(
    results_element: ResultsElement,
) -> None:
    page = text(results_element.render({
        "score": 0.999999, "tests": [{"name": "Adds", "points": 2.999, "max_points": 3}],
    }))
    assert "Score: 99.99%" in page and "Failed [2.99/3]" in page
    # A sum such as 0.1 + 0.2 can be off by a hair.
    page = text(results_element.render({
        "score": 0.9999999999999999,
        "tests": [{"name": "Adds", "points": 2.9999999999999996, "max_points": 3}],
    }))
    assert "Score: 100%" in page and "Passed [3/3]" in page


# Program runs


def test_only_the_last_of_several_program_runs_starts_open(
    results_element: ResultsElement,
) -> None:
    runs = [{"stdout": "one"}, {"stdout": "two"}]
    page = results_element.render({"score": 1, "tests": [{"program_runs": runs}]})
    assert collapsible(page)[-2:] == ["Program run 1", "Program run 2"]
    assert "Program run 2" in opened(page) and "Program run 1" not in opened(page)

    page = results_element.render({"score": 1, "tests": [{"program_runs": runs[:1]}]})
    assert "Program run" not in text(page) and "one" in text(page)


def test_a_program_run_shows_each_field_it_has(results_element: ResultsElement) -> None:
    run = {
        "command": "./a.out -v", "stdin": "1 2", "stdout": "", "return_code": 0,
        "explanation": "Exited normally", "expected_output": "3",
    }
    page = text(results_element.render({"score": 1, "tests": [{"program_runs": [run]}]}))
    assert "Command: ./a.out -v" in page
    assert "Input (stdin): 1 2" in page
    assert "Output (stdout): (empty)" in page
    assert "Return code: 0" in page
    assert "What happened: Exited normally" in page
    assert "Expected output: 3" in page
    assert "stderr" not in page


ATTACK = "</code></pre></td></details><script>alert(1)</script><iostream>"
RUN_FIELDS = (
    "command", "stdin", "stdout", "stderr", "return_code", "explanation", "expected_output",
)
ATTACK_RUN: Json = {field: field + ATTACK for field in RUN_FIELDS} | {
    "diff": {"lines": [{
        "expected": {"number": 1, "pieces": ["diff" + ATTACK, {"removed": ATTACK}]},
        "actual": {"number": 1, "pieces": ["diff" + ATTACK, {"added": ATTACK}]},
    }]},
}


@pytest.mark.parametrize("wrapper", [None, "html", "markdown"])
def test_student_output_is_always_escaped(
    results_element: ResultsElement, wrapper: str | None,
) -> None:
    """Even if the file asks for HTML, or a template asks for unescaped text."""
    run = dict(ATTACK_RUN)
    if wrapper:
        run |= {field: {"value": run[field], "format": wrapper} for field in RUN_FIELDS}
        run["mine"] = {"value": "mine" + ATTACK, "format": wrapper}
    results = {"score": 1, "tests": [{"program_runs": [run]}]}
    page = results_element.render(results)
    names = "".join(
        f"{{{{{{{f}}}}}}}{{{{&{f}}}}}{{{{#{f}}}}}{{{{{{.}}}}}}{{{{/{f}}}}}"
        for f in (*RUN_FIELDS, "mine")
    )
    template = "{{#tests}}{{#program_runs}}" + names + "{{/program_runs}}{{/tests}}"
    custom = results_element.render(
        results, element='<flexible-autograder-results template="t"></flexible-autograder-results>',
        files={"serverFilesCourse/t": template},
    )
    for shown in (page, custom):
        assert "<script" not in shown and "<iostream" not in shown
        for field in RUN_FIELDS:
            assert field + html.escape(ATTACK) in shown
    assert "diff" + ATTACK in text(page.replace("</code></pre>", ""))


def test_characters_html_cannot_hold_are_replaced(results_element: ResultsElement) -> None:
    run = {"stdout": "a\x00b\x1bc\udc80d\n\te"}
    page = results_element.render({"score": 1, "tests": [{"program_runs": [run]}]})
    assert "a␀b␛c\ufffdd\n\te" in page


# Formatted text


def test_text_is_plain_unless_marked(results_element: ResultsElement) -> None:
    def message(value: object) -> str:
        return results_element.render({"score": 1, "tests": [{"message": value}]})

    assert "**a** &lt;b&gt;" in message("**a** <b>")
    assert "<strong>a</strong>" in message({"value": "**a**", "format": "markdown"})
    assert "<em>a</em>" in message({"value": "<em>a</em>", "format": "html"})
    assert "&lt;iostream&gt;" in message({"value": "a <iostream>", "format": "markdown"})


def test_images(results_element: ResultsElement) -> None:
    url = "data:image/png;base64,AAAA"
    page = results_element.render({
        "score": 1, "header": {"images": [{"url": url, "caption": "Plot"}, {"url": url}]},
    })
    assert page.count(f'src="{url}"') == 2
    assert 'alt="Plot"' in page and 'alt="Image 2"' in page


# Diffs


def line(number: int, expected: list[Any], actual: list[Any]) -> Json:
    return {
        "expected": {"number": number, "pieces": expected},
        "actual": {"number": number, "pieces": actual},
    }


def render_diff(results_element: ResultsElement, diff: Json) -> str:
    return results_element.render({"score": 0, "tests": [{"program_runs": [{"diff": diff}]}]})


def test_a_diff_marks_changes_and_whitespace(results_element: ResultsElement) -> None:
    page = render_diff(results_element, {"lines": [
        line(1, ["a b", {"removed": " "}], ["a b"]),
        {"expected": {"number": 2, "pieces": [{"removed": "gone"}]}, "actual": None},
    ]})
    assert re.search(r"<del>\W*<span[^>]*>·</span></del>", page)
    assert "<del>gone</del>" in page
    assert "a · b" in text(page)
    assert "Changes: 1" in text(page)
    assert "approximate" not in page


def test_an_approximate_diff_says_so(results_element: ResultsElement) -> None:
    diff = {"approximate": True, "lines": [line(1, ["a"], [{"added": "b"}])]}
    assert "comparison is approximate" in text(render_diff(results_element, diff))


@pytest.mark.parametrize(("unchanged", "collapsed"), [(6, 0), (7, 1), (20, 14)])
def test_long_unchanged_parts_of_a_diff_are_collapsed(
    results_element: ResultsElement, unchanged: int, collapsed: int,
) -> None:
    lines = [line(n, [f"same{n}"], [f"same{n}"]) for n in range(1, unchanged + 1)]
    lines.append(line(unchanged + 1, [{"removed": "x"}], [{"added": "y"}]))
    page = render_diff(results_element, {"lines": lines})
    assert page.count("<tr hidden>") == collapsed
    assert (f"Show {collapsed} unchanged line" in page) == (collapsed > 0)


def test_lines_that_differ_without_being_marked_are_not_collapsed(
    results_element: ResultsElement,
) -> None:
    lines = [line(n, ["a"], ["b"]) for n in range(1, 21)]
    assert "<tr hidden>" not in render_diff(results_element, {"lines": lines})


def test_a_diff_that_ignores_spacing_does_not_count_it_as_a_change(
    results_element: ResultsElement,
) -> None:
    lines = [line(n, ["a b"], ["a\t b "]) for n in range(1, 21)]
    lines.append(line(21, ["a ", {"removed": "x"}], ["a  ", {"added": "y"}]))
    page = render_diff(results_element, {"spacing_ignored": True, "lines": lines})
    assert "Changes: 1" in text(page)
    assert page.count('<tr class="far-changed"') == 1
    assert page.count("<tr hidden>") == 14 and "Show 14 unchanged lines" in page
    assert "<del>x</del>" in page and "<ins>y</ins>" in page
    assert "a →· b ·" in text(page)

    page = render_diff(results_element, {"spacing_ignored": True, "lines": lines[:20]})
    assert "No differences" in text(page) and "Changes" not in text(page)
    # Other graders' diffs don't have the field, and still count spacing.
    for diff in ({"lines": lines}, {"spacing_ignored": False, "lines": lines}):
        page = render_diff(results_element, diff)
        assert page.count('<tr class="far-changed"') == 21 and "<tr hidden>" not in page


def test_a_word_that_moved_to_another_line_need_not_be_a_change(
    results_element: ResultsElement,
) -> None:
    moved = [
        line(1, ["one two"], ["one"]),
        {"expected": None, "actual": {"number": 2, "pieces": ["two"]}},
    ]
    page = render_diff(results_element, {"spacing_ignored": True, "lines": moved})
    assert "No differences" in text(page) and "far-changed" not in page
    assert "Changes: 1" in text(render_diff(results_element, {"lines": moved}))

    extra = {"expected": None, "actual": {"number": 3, "pieces": [{"added": "three"}]}}
    page = render_diff(results_element, {"spacing_ignored": True, "lines": [*moved, extra]})
    assert "Changes: 1" in text(page) and page.count('<tr class="far-changed"') == 1


@pytest.mark.parametrize("lines", [
    {}, {"lines": None}, {"lines": []}, {"lines": [line(1, ["a"], ["a"])]},
    {"lines": [line(1, ["a"], [{"added": "b"}])]},
])
def test_a_diff_can_have_a_note(results_element: ResultsElement, lines: Json) -> None:
    note = "Lines 5 to 90 were <b>left out</b>."
    page = render_diff(results_element, {"note": note, **lines})
    assert note in text(page) and "<b>" not in page
    assert "No differences" not in page
    assert ("<table>" in page) == bool(lines.get("lines"))
    # A note is always plain text.
    marked = {"value": note, "format": "html"}
    assert render_diff(results_element, {"note": marked, **lines}) == page


def test_a_diff_with_an_empty_note_is_like_one_without(results_element: ResultsElement) -> None:
    page = render_diff(results_element, {"lines": []})
    assert "No differences" in page and "<table>" in page
    assert render_diff(results_element, {"note": "", "lines": []}) == page
    assert render_diff(results_element, {"note": None, "lines": []}) == page


def test_only_the_note_of_a_diff_can_be_hidden(results_element: ResultsElement) -> None:
    diff = {"note": {"value": "SECRET", "hidden": True}, "lines": [line(1, ["a"], ["a"])]}
    assert "SECRET" not in render_diff(results_element, diff)
    assert "No differences" not in render_diff(results_element, diff)
    results = {"score": 0, "tests": [{"program_runs": [{"diff": diff}]}]}
    page = text(results_element.render(results, manual_grading=True))
    assert "SECRET Hidden from students" in page


def test_a_huge_diff_is_cut_short(results_element: ResultsElement) -> None:
    # Each line here costs one for itself and one for each of its two pieces.
    limit = 60_000 // 3
    lines = [line(n, [{"removed": "a"}], [{"added": "b"}]) for n in range(1, limit + 2)]
    page = render_diff(results_element, {"lines": lines[:limit]})
    assert page.count("<del>") == limit and "too long" not in page
    page = render_diff(results_element, {"lines": lines})
    assert page.count("<del>") == limit and "too long" in page
    # The limit is for the whole page, so many diffs can't add up to more.
    runs = [{"diff": {"lines": lines[:limit]}}, {"diff": {"lines": lines[:limit]}}]
    page = results_element.render({"score": 0, "tests": [{"program_runs": runs}]})
    assert page.count("<del>") == limit


# Hidden data

SECRET = "SECRET"


def hide(name: str) -> Json:
    return {"value": f"{SECRET}-{name}", "hidden": True}


def hide_whole(name: str) -> Json:
    """An object whose contents aren't marked, inside one that is."""
    text = f"{SECRET}-{name}"
    fields = ("body", "message", "stdout", "mine")
    return {"hidden": True, **{field: text for field in fields}}


SECRET_DIFF: Json = {
    "lines": [line(1, [f"{SECRET}-diff"], [])], "note": f"{SECRET}-diff-note", "hidden": True,
}
HIDDEN_RUN: Json = {
    **{field: hide(f"run-{field}") for field in RUN_FIELDS},
    "diff": SECRET_DIFF, "mine": hide("run-mine"),
}
HIDDEN_FIELDS: Json = {
    **{field: hide(f"test-{field}") for field in ("name", "description", "message", "mine")},
    "status": {"value": "failed", "hidden": True},
    "images": [
        {"url": hide("image-url"), "caption": hide("image-caption")},
        {"url": f"{SECRET}-image", "title": f"{SECRET}-title-mine", "hidden": True},
    ],
    "nested": {"deep": [hide("nested"), {"hidden": True, "x": f"{SECRET}-nested-object"}]},
    "program_runs": [HIDDEN_RUN, {**hide_whole("whole-run"), "title": f"{SECRET}-title-mine"}],
}
HIDDEN_EVERYWHERE: Json = {
    "score": 0.5,
    "mine": hide("top"),
    "wrapped": {"value": {"x": f"{SECRET}-wrapped-object"}, "hidden": True},
    "header": {"title": hide("title"), "body": hide("body"), "images": {
        "value": [{"url": f"{SECRET}-image-list"}], "hidden": True,
    }},
    "footer": {"title": "Notes", **hide_whole("footer")},
    "tests": [
        HIDDEN_FIELDS,
        {**HIDDEN_FIELDS, "tests": [HIDDEN_FIELDS, {"name": f"{SECRET}-inner", "hidden": True}]},
        {"name": f"{SECRET}-test", **hide_whole("test")},
        {"value": {"name": f"{SECRET}-wrapped-test"}, "hidden": True},
        {"name": f"{SECRET}-group", "tests": [{"name": f"{SECRET}-in-group"}], "hidden": True},
    ],
}
# What the default templates can show an instructor. They don't know about custom fields.
MARKERS = {
    marker for marker in re.findall(rf"{SECRET}[\w-]*", json.dumps(HIDDEN_EVERYWHERE))
    if not marker.endswith(("-mine", "-top", "-object", "-nested"))
}
# Tries every way mustache has to print something, including whole objects.
PRINT_EVERYTHING = """
{{.}}{{{.}}}{{results}}{{mine}}{{{mine}}}{{wrapped}}{{wrapped.x}}{{wrapped.value}}{{tests}}
{{header}}{{header.body}}{{header.body.value}}{{footer}}{{footer.body}}{{traceback}}
{{#tests}}{{.}}{{name}}{{mine}}{{{message}}}{{message.value}}{{status}}{{nested}}{{view}}
{{#images}}{{.}}{{url}}{{title}}{{/images}}{{#tests}}{{.}}{{/tests}}
{{#program_runs}}{{.}}{{title}}{{stdin}}{{{stdin}}}{{diff}}{{diff.lines}}{{diff.note}}{{mine}}{{test}}{{group}}
{{/program_runs}}{{/tests}}
"""
CUSTOM_MAIN = '<flexible-autograder-results template="t"></flexible-autograder-results>'


def test_hidden_data_is_only_on_the_manual_grading_page(results_element: ResultsElement) -> None:
    student = results_element.render(HIDDEN_EVERYWHERE)
    assert SECRET not in student
    instructor = results_element.render(HIDDEN_EVERYWHERE, manual_grading=True)
    assert [marker for marker in MARKERS if marker not in instructor] == []
    assert "Hidden from students" in instructor


def test_a_custom_template_cannot_reveal_hidden_data(results_element: ResultsElement) -> None:
    files = {"serverFilesCourse/t": PRINT_EVERYTHING}
    student = results_element.render(HIDDEN_EVERYWHERE, element=CUSTOM_MAIN, files=files)
    assert SECRET not in student
    instructor = results_element.render(
        HIDDEN_EVERYWHERE, element=CUSTOM_MAIN, files=files, manual_grading=True,
    )
    for marker in ("top", "wrapped-object", "test-mine", "run-mine", "run-stdin"):
        assert f"{SECRET}-{marker}" in instructor


def test_hidden_items_keep_their_label(results_element: ResultsElement) -> None:
    page = text(results_element.render(HIDDEN_EVERYWHERE))
    assert "Input (stdin): (hidden)" in page
    assert "Return code: (hidden)" in page
    assert "Differences: (hidden)" in page
    assert "Program run 2 (hidden)" in page
    assert "Message: (hidden)" in page
    assert "Image 2 (hidden)" in page
    assert "Notes (hidden)" in page


def test_hidden_tests_are_mentioned_but_not_shown(results_element: ResultsElement) -> None:
    note = "This question has hidden tests"
    hidden: Json = {"name": SECRET, "status": "failed", "hidden": True}
    in_group: Json = {"name": "Group", "tests": [hidden]}
    for tests in ([hidden], [in_group], [{"name": "Shown"}, hidden]):
        results: Json = {"score": 0.5, "tests": tests}
        student = text(results_element.render(results))
        assert note in student and SECRET not in student
        instructor = text(results_element.render(results, manual_grading=True))
        assert note not in instructor and SECRET in instructor
    assert note not in text(results_element.render({"score": 0.5, "tests": [{"name": "Shown"}]}))


def test_a_test_keeps_its_number_when_an_earlier_one_is_hidden(
    results_element: ResultsElement,
) -> None:
    results: Json = {"score": 1, "tests": [{"hidden": True}, {}]}
    for manual_grading in (False, True):
        assert "Test 2" in text(results_element.render(results, manual_grading=manual_grading))


def test_a_hidden_failure_does_not_open_its_group_for_students(
    results_element: ResultsElement,
) -> None:
    group: Json = {
        "name": "Group", "points": 1, "max_points": 2,
        "tests": [
            {"name": "Shown", "status": "passed"},
            {"name": SECRET, "status": "failed", "hidden": True},
        ],
    }
    results: Json = {"score": 0.5, "tests": [group]}
    assert opened(results_element.render(results)) == ["Test Results"]
    assert len(opened(results_element.render(results, manual_grading=True))) == 2

    hidden_status: Json = {
        "name": "Shown", "status": {"value": "failed", "hidden": True}, "message": "m",
    }
    page = results_element.render({"score": 0.5, "tests": [hidden_status]})
    assert opened(page) == ["Test Results"]
    assert "Failed" not in text(page)


def test_the_tests_region_can_be_hidden(results_element: ResultsElement) -> None:
    results: Json = {"score": 0.5, "tests": [{"name": SECRET}], "tests_hidden": True}
    student = results_element.render(results)
    assert SECRET not in student and "Test Results (hidden)" in text(student)
    instructor = results_element.render(results, manual_grading=True)
    assert SECRET in instructor and "Test Results Hidden from students" in text(instructor)


@pytest.mark.parametrize("mark", ["yes", "false", 1, 0, [], {}])
def test_an_unexpected_hidden_mark_hides(results_element: ResultsElement, mark: Any) -> None:
    results: Json = {"score": 1, "header": {"body": {"value": SECRET, "hidden": mark}}}
    assert SECRET not in results_element.render(results)


def test_a_hidden_score_is_labeled(results_element: ResultsElement) -> None:
    results: Json = {"score": 1, "tests": [
        {"name": "Adds", "score": {"value": 0.5, "hidden": True}},
    ]}
    student = text(results_element.render(results))
    assert "[points hidden] Adds" in student and "50%" not in student
    instructor = text(results_element.render(results, manual_grading=True))
    assert "[50%] Points hidden from students Adds" in instructor


# Ungradable runs

UNGRADABLE: Json = {
    "gradable": False, "message": "It did not compile", "traceback": f"{SECRET}-traceback",
    "tests": [{"name": f"{SECRET}-finished"}],
}
CONTACT = "Please contact your instructor"


@pytest.mark.parametrize(("fault", "contact", "not_yours"), [
    ("submission", False, False), ("instructor", True, True), ("grader", True, True),
    (None, True, False),
])
def test_an_ungradable_run(
    results_element: ResultsElement, fault: str | None, contact: bool, not_yours: bool,
) -> None:
    results = UNGRADABLE | ({"at_fault": fault} if fault else {})
    page = results_element.render(results)
    assert "Not graded It did not compile" in text(page)
    assert "Score" not in text(page) and SECRET not in page
    assert (CONTACT in text(page)) == contact
    assert ("Your submission did not cause this" in text(page)) == not_yours

    instructor = text(results_element.render(results, manual_grading=True))
    assert f"{SECRET}-traceback" in instructor and f"{SECRET}-finished" in instructor
    if fault:
        assert "At fault" in instructor


def test_a_hidden_fault_is_not_revealed(results_element: ResultsElement) -> None:
    submission, instructor = (
        results_element.render(UNGRADABLE | {"at_fault": {"value": fault, "hidden": True}})
        for fault in ("submission", "instructor")
    )
    assert submission == instructor


def test_a_custom_ungradable_template_cannot_reveal_the_traceback(
    results_element: ResultsElement,
) -> None:
    element = (
        "<flexible-autograder-results>"
        '<partial name="ungradable" file-name="u"></partial></flexible-autograder-results>'
    )
    files = {"serverFilesCourse/u": "{{! required: nothing }}Mine" + PRINT_EVERYTHING}
    page = results_element.render(UNGRADABLE, element=element, files=files)
    assert "Mine" in page and SECRET not in page
    assert SECRET not in results_element.render(
        {"score": 1, "traceback": SECRET}, element=CUSTOM_MAIN,
        files={"serverFilesCourse/t": PRINT_EVERYTHING},
    )


# When there is nothing to show


def test_a_failed_grading_job_ignores_custom_templates(results_element: ResultsElement) -> None:
    feedback = {"succeeded": False, "message": "Timed out <b>"}
    page = results_element.render_feedback(feedback, element=CUSTOM_MAIN)  # No such file.
    assert "Grading failed" in text(page) and "Timed out &lt;b&gt;" in page
    assert CONTACT in text(page)
    # What PrairieLearn stores when it can't run the job at all.
    page = results_element.render_feedback({
        "results": {"succeeded": False, "gradable": False}, "message": "No image",
    })
    assert "Grading failed" in text(page) and "No image" in page


def compress(results: Json, **outside: Any) -> Json:
    data = base64.b64encode(lzma.compress(json.dumps(results).encode())).decode()
    return {"encoding": "lzma+base64", "data": data, **outside}


def test_compressed_results_look_the_same(results_element: ResultsElement) -> None:
    for results, outside in (
        (HIDDEN_EVERYWHERE, {"score": 0.5}), (UNGRADABLE, {"gradable": False}),
    ):
        inside = {key: value for key, value in results.items() if key not in outside}
        for manual_grading in (False, True):
            assert results_element.render(
                compress(inside, **outside), manual_grading=manual_grading,
            ) == results_element.render(results, manual_grading=manual_grading)


def test_the_score_outside_the_compressed_data_counts(results_element: ResultsElement) -> None:
    page = results_element.render(compress({"score": 1, "gradable": False}, score=0.25))
    assert text(page) == "Score: 25%"


GOOD = compress({}, score=1)


UNREADABLE: list[Any] = [
    None, [], {}, {"score": None}, {"score": "1"}, {"score": True},
    GOOD | {"encoding": "gzip"}, GOOD | {"data": "!"}, GOOD | {"data": GOOD["data"][:40]},
    GOOD | {"data": None}, {"encoding": "lzma+base64", "data": GOOD["data"]},
    GOOD | {"data": base64.b64encode(lzma.compress(b"[1]")).decode()},
    GOOD | {"data": base64.b64encode(lzma.compress(b"[" * 100_000)).decode()},
    {"score": 10**400}, {"score": 1, "points": 10**400},
    {"score": 1, "tests": {"name": "x"}}, {"score": 1, "tests": ["x"]},
    {"score": 1, "tests": [{"points": "x"}]}, {"score": 1, "header": "x"},
    {"score": 1, "tests": [{"message": ["x"]}]},
    {"score": 1, "tests": [{"tests": [{"tests": []}]}]},
    {"score": 1, "tests": [{"program_runs": [{"diff": {}}]}]},
    {"score": 1, "tests": [{"program_runs": [{"diff": {"note": ""}}]}]},
    {"score": 1, "tests": [{"program_runs": [{"diff": {"note": ["x"], "lines": []}}]}]},
    {"score": 1, "tests": [{"program_runs": [{"diff": {"lines": [{"expected": "x"}]}}]}]},
]


@pytest.mark.parametrize("results", UNREADABLE)
def test_unreadable_results(results_element: ResultsElement, results: Any) -> None:
    page = text(results_element.render(results))
    assert "Your results can't be displayed." in page and CONTACT in page
    assert "Hidden from students" not in page
    instructor = text(results_element.render(results, manual_grading=True))
    assert len(instructor) > len(page)


def test_the_limit_on_decompressed_results(results_element: ResultsElement) -> None:
    limit = 8 * 1024 * 1024
    empty = len(json.dumps({"mine": ""}))
    page = results_element.render(compress({"mine": "a" * (limit - empty)}, score=1))
    assert text(page) == "Score: 100%"
    page = results_element.render(compress({"mine": "a" * (limit - empty + 1)}, score=1))
    assert "can't be displayed" in text(page)


@pytest.mark.parametrize(("megabytes", "readable"), [(192, True), (256, False)])
def test_the_limit_on_decompression_memory(
    results_element: ResultsElement, megabytes: int, readable: bool,
) -> None:
    """The file says how much memory reading it takes."""
    packed = bytearray(lzma.compress(b"{}", format=lzma.FORMAT_ALONE))
    packed[1:5] = (megabytes * 1024 * 1024).to_bytes(4, "little")
    data = base64.b64encode(packed).decode()
    page = text(results_element.render({"score": 1, "encoding": "lzma+base64", "data": data}))
    assert ("Score: 100%" in page) == readable


def test_the_contact_message_can_be_changed(results_element: ResultsElement) -> None:
    def page(attributes: str) -> str:
        element = f"<flexible-autograder-results {attributes}></flexible-autograder-results>"
        return text(results_element.render(UNGRADABLE, element=element))

    assert f"{CONTACT} at help@example.edu" in page('contact-email="help@example.edu"')
    assert CONTACT not in page('show-contact="false"')


def test_format_errors_are_shown(results_element: ResultsElement) -> None:
    for errors in ("No main.c", ["No main.c"]):
        assert "No main.c" in text(results_element.render({"score": 0, "format_errors": errors}))


# Templates


def with_partials(*partials: tuple[str, str], attributes: str = "") -> str:
    tags = "".join(f'<partial name="{name}" file-name="{file}"/>' for name, file in partials)
    return f"<flexible-autograder-results {attributes}>{tags}</flexible-autograder-results>"


def test_partials_replace_the_defaults_or_add_new_ones(results_element: ResultsElement) -> None:
    results = {"score": 1, "header": {"body": "Hi"}, "tests": [{"name": "Adds", "tag": "easy"}]}
    page = text(results_element.render(
        results,
        element=with_partials(("test", "mine/test.mustache"), ("tag", "tag.mustache")),
        files={
            "serverFilesCourse/mine/test.mustache": "[{{name}}] {{> tag}}",
            "serverFilesCourse/tag.mustache": "<b>{{tag}}</b>",
        },
    ))
    assert "[Adds] easy" in page and "Score: 100%" in page and "Hi" in page


def test_templates_can_come_from_different_directories(results_element: ResultsElement) -> None:
    element = (
        '<flexible-autograder-results template="m" directory="question">'
        '<partial name="a" file-name="p"></partial>'
        '<partial name="b" file-name="p" directory="clientFilesCourse"></partial>'
        '<partial name="c" file-name="p" directory="clientFilesQuestion"></partial>'
        '<partial name="d" file-name="p" directory="serverFilesCourse"></partial>'
        "</flexible-autograder-results>"
    )
    page = results_element.render({"score": 1}, element=element, files={
        "questions/q/m": "{{> a}}{{> b}}{{> c}}{{> d}}", "questions/q/p": "1",
        "clientFilesCourse/p": "2", "questions/q/clientFilesQuestion/p": "3",
        "serverFilesCourse/p": "4",
    })
    assert page == "1234"


def test_fields_do_not_leak_in_from_enclosing_objects(results_element: ResultsElement) -> None:
    everything: Json = {"shared": "OUTER", "meta": {"kind": "OUTER"}, "description": "OUTER"}
    results: Json = {
        "score": 1, **everything, "header": {},
        "tests": [
            {"name": "G", **everything, "tests": [
                {"name": "T", "meta": {"other": 1}, "program_runs": [{"stdin": "x"}], "images": [
                    {"url": "data:"},
                ]},
            ]},
            {"name": "Alone", "program_runs": [{"stdin": "x"}]},
        ],
    }
    leak = "{{shared}}{{meta.kind}}{{description}}{{{description}}}{{#shared}}LEAK{{/shared}}"
    template = (
        "{{#header}}" + leak + "{{/header}}{{#tests}}"
        "{{^view.is_group}}" + leak + "{{/view.is_group}}{{#tests}}" + leak
        + "{{#meta}}" + leak + "{{name}}{{/meta}}{{#images}}" + leak + "{{name}}{{/images}}"
        "{{#program_runs}}" + leak + "{{name}}{{/program_runs}}{{/tests}}{{/tests}}"
    )
    page = results_element.render(
        results, element=CUSTOM_MAIN, files={"serverFilesCourse/t": template},
    )
    assert page == ""


def test_templates_refer_to_enclosing_objects_by_name(results_element: ResultsElement) -> None:
    run = {"stdin": "x"}
    results: Json = {"score": 0.5, "course": "36A", "tests": [
        {"name": "G", "tests": [{"name": "T", "program_runs": [run]}]},
        {"name": "Alone", "program_runs": [run]},
    ]}
    template = (
        "{{#tests}}{{#program_runs}}{{> run}}{{/program_runs}}"
        "{{#tests}}{{#program_runs}}{{> run}}{{/program_runs}}{{/tests}}{{/tests}}"
    )
    page = results_element.render(
        results, element=with_partials(("run", "r"), attributes='template="t"'),
        files={
            "serverFilesCourse/t": template,
            "serverFilesCourse/r": "({{results.course}},{{group.name}},{{test.name}})",
        },
    )
    assert page == "(36A,G,T)(36A,,Alone)"


def test_a_yes_or_no_field_chooses_a_template(results_element: ResultsElement) -> None:
    template = (
        "{{#tests}}{{#is_memory_test}}{{> memory}}{{/is_memory_test}}"
        "{{^is_memory_test}}{{name}};{{/is_memory_test}}{{/tests}}"
    )
    page = results_element.render(
        {"score": 1, "tests": [
            {"name": "A", "is_memory_test": True}, {"name": "B", "is_memory_test": False},
            {"name": "C"},
        ]},
        element=with_partials(("memory", "m"), attributes='template="t"'),
        files={"serverFilesCourse/t": template, "serverFilesCourse/m": "memory {{name}};"},
    )
    assert page == "memory A;B;C;"


def test_a_yes_or_no_field_does_not_hide_the_tests_own_fields(
    results_element: ResultsElement,
) -> None:
    template = "{{#tests}}{{#flag}}{{value}} {{> test}}{{/flag}}{{/tests}}"
    page = text(results_element.render(
        {"score": 1, "tests": [{"name": "A", "flag": True, "value": "mine", "hidden": True}]},
        element=CUSTOM_MAIN, files={"serverFilesCourse/t": template}, manual_grading=True,
    ))
    assert page == "mine A Hidden from students"


def test_requiring_the_traceback_works_on_the_students_page(
    results_element: ResultsElement,
) -> None:
    page = results_element.render(
        {"score": 1, "traceback": SECRET}, element=CUSTOM_MAIN,
        files={"serverFilesCourse/t": "{{! required: traceback }}ok{{traceback}}"},
    )
    assert page == "ok"


def test_a_missing_required_field(results_element: ResultsElement) -> None:
    element = with_partials(("test", "mine.mustache"))
    files = {"serverFilesCourse/mine.mustache": "{{! required: name, limit }}{{name}} {{limit}}"}
    # The group and the run have the field, but the test itself doesn't.
    results: Json = {"score": 0.5, "limit": 1, "tests": [
        {"name": "G", "limit": 1, "tests": [{"name": "Adds"}]},
    ]}
    student = text(results_element.render(results, element=element, files=files))
    assert "Score: 50%" in student and CONTACT in student
    assert "limit" not in student and "Adds" not in student
    instructor = text(results_element.render(
        results, element=element, files=files, manual_grading=True,
    ))
    assert 'mine.mustache requires the field "limit"' in instructor

    # A default name doesn't count, but a hidden field and a zero do.
    results["tests"] = [{"limit": 0}]
    assert CONTACT in text(results_element.render(results, element=element, files=files))
    results["tests"] = [{"name": "Adds", "limit": 0}, {"name": hide("name"), "limit": hide("x")}]
    page = text(results_element.render(results, element=element, files=files))
    assert "Adds 0" in page and "(hidden) (hidden)" in page and CONTACT not in page


def test_a_main_template_can_require_fields(results_element: ResultsElement) -> None:
    files = {"serverFilesCourse/t": "{{! required: course }}{{course}}"}
    page = results_element.render({"score": 1, "course": "36A"}, element=CUSTOM_MAIN, files=files)
    assert page == "36A"
    page = results_element.render({"score": 1}, element=CUSTOM_MAIN, files=files)
    assert "Score: 100%" in text(page) and CONTACT in text(page)


@pytest.mark.parametrize(("element", "template", "problem"), [
    (CUSTOM_MAIN, "{{> tset}}", '"tset"'),
    # Even where these results wouldn't have used it.
    (CUSTOM_MAIN, "{{#never}}{{> tset}}{{/never}}", '"tset"'),
    (CUSTOM_MAIN, "{{#tests}}", "was never closed"),
    (with_partials(("test", "absent")), "", "absent"),
    (with_partials(("test", "t"), ("test", "t")), "", "supplied twice"),
    ('<flexible-autograder-results open-tests="some"/>', "", "open-tests"),
    ('<flexible-autograder-results directory="/etc"/>', "", "/etc"),
    ('<flexible-autograder-results tempalte="t"/>', "", "tempalte"),
    ("<flexible-autograder-results><b></b></flexible-autograder-results>", "", "<b>"),
])
def test_an_instructors_mistake_is_an_error(
    results_element: ResultsElement, element: str, template: str, problem: str,
) -> None:
    with pytest.raises(ElementError, match=re.escape(problem)):
        results_element.render(
            {"score": 1}, element=element, files={"serverFilesCourse/t": template},
        )


# Examples

EXAMPLES = sorted((ELEMENT / "examples").glob("*.json"))


def test_there_are_examples() -> None:
    assert EXAMPLES


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
@pytest.mark.parametrize("manual_grading", [False, True])
def test_each_example_displays(
    results_element: ResultsElement, path: Path, manual_grading: bool,
) -> None:
    page = text(results_element.render(
        json.loads(path.read_text()), manual_grading=manual_grading,
    ))
    assert bool(re.search(r": .*\d%", page)) != ("Not graded" in page)
    assert "can't be displayed" not in page
