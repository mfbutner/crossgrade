"""A PrairieLearn element that displays autograder results from any grader.

README.md documents the results format, the attributes and the templates.

`render()` works in three steps. It reads the results file, turns it into the objects that
templates display, and renders the templates. Hidden data is dropped in the second step, so no
template ever receives it on a student's page.

PrairieLearn runs this with the Python and libraries in its own image.
"""

import base64
import html
import json
import lzma
import math
import re
from pathlib import Path

import chevron
import chevron.tokenizer
import lxml.html
import prairielearn as pl

HERE = Path(__file__).parent
DEFAULT_PARTIALS = (
    "header", "footer", "test", "test-group", "ungradable",
    # Used by the ones above, and available to an instructor's own templates.
    "program-run", "diff", "images", "contact", "hidden-badge",
)
DIRECTORIES = {
    "serverFilesCourse": "server_files_course_path",
    "question": "question_path",
    "clientFilesCourse": "client_files_course_path",
    "clientFilesQuestion": "client_files_question_path",
}
OPEN_CHOICES = ("failed", "all", "none")

MAX_DECOMPRESSED_BYTES = 8 * 1024 * 1024
DECOMPRESSION_MEMORY = 256 * 1024 * 1024
# Counted over the whole page, because a student decides how long the output being compared is.
MAX_DIFF_LINES_AND_PIECES = 60_000
UNCHANGED_LINES_AROUND_A_CHANGE = 3

HIDDEN_TEXT = "(hidden)"
BUILT_SEPARATELY = {
    "results": ("tests", "tests_hidden", "score", "gradable"),
    "test": ("tests",),
}
WRAPPER_KEYS = {"value", "hidden", "format"}

# Added to the end of a `{{{name}}}` tag's key, to ask a value for HTML that is safe to show.
AS_HTML = "\0html"


class ResultsError(Exception):
    """The results file doesn't follow the format. The message is for the instructor."""


class MissingFieldError(Exception):
    """A template lists a field as required, and the object it is displaying doesn't have it."""


# What templates are given
#
# Mustache looks for `{{name}}` in the innermost object, then in each enclosing one. An `Obj`
# answers for every name, so the search stops there and an enclosing object's fields never leak
# in. A `Value` answers only for its own few names, so `{{#message}}{{name}}{{/message}}` works.


class Missing:
    """A field that isn't there. It shows nothing, and so do its own fields."""

    def __getitem__(self, key):
        return self

    def __bool__(self):
        return False

    def __str__(self):
        return ""

    __repr__ = __str__


MISSING = Missing()


class Value:
    """One piece of text, a number or a yes/no.

    `{{x}}` shows it as plain text, and `{{{x}}}` shows it formatted. Text without a format is
    escaped both ways.
    """

    # Without this, chevron shows nothing for `{{x}}` when x is 0.
    _CHEVRON_return_scope_when_falsy = True

    def __init__(self, raw, *, hidden=False, text_format="text", true_if_present=False):
        self.raw = raw
        self.text = visible_text(str(raw))
        self.hidden = hidden
        self.text_format = text_format
        self.truthy = true_if_present or bool(raw)
        self.removed = False

    @classmethod
    def removed_from_page(cls):
        value = cls(HIDDEN_TEXT, hidden=True)
        value.removed = True
        return value

    def __getitem__(self, key):
        if key == AS_HTML:
            return self.as_html()
        if isinstance(self.raw, bool):
            # Inside `{{#is_memory_test}}`, these names belong to the test, not to the yes/no.
            raise KeyError(key)
        if key == "value":
            return self
        if key == "hidden":
            return self.hidden
        if key == "plain":
            return self.text_format not in ("html", "markdown")
        if key == "removed":
            return self.removed
        if key == "empty":
            return self.text == ""
        raise KeyError(key)

    def __bool__(self):
        return self.truthy

    def __str__(self):
        return self.text

    def __repr__(self):  # What `{{.}}` shows for each value in an object.
        return repr(self.text)

    def as_html(self):
        if self.text_format == "html":
            return self.text
        if self.text_format == "markdown":
            # Slow to import, and most results don't need it.
            from markdown_it import MarkdownIt

            return MarkdownIt("commonmark", {"html": False}).enable("table").render(self.text)
        return html.escape(self.text)


class View(dict):
    """What the element worked out about an object, such as whether it starts open."""

    def __getitem__(self, key):
        item = super().__getitem__(key)
        return Value(item) if isinstance(item, str) else item

    def __missing__(self, key):
        return MISSING


class Obj(dict):
    """An object from the results file, such as a test."""

    def __init__(self, page, enclosing, sent=()):
        super().__init__()
        self.page = page
        self.enclosing = enclosing  # The objects a template can refer to by name.
        self.sent = frozenset(sent)  # The fields in the file, including hidden ones.

    def __missing__(self, key):
        if key in self.page.required_fields:
            template, fields = self.page.required_fields[key]
            for field in fields:
                if field not in self.sent:
                    raise MissingFieldError(f'{template} requires the field "{field}"')
            return MISSING
        return self.enclosing.get(key, MISSING)


def visible_text(text):
    """Replace characters that can't be in an HTML page, so that they don't break it."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", lambda m: chr(0x2400 + ord(m[0])), text)
    return re.sub(r"[\ud800-\udfff\ufffe\uffff]", "\ufffd", text.replace("\x7f", "\u2421"))


def number_text(number, full=None):
    """At most two decimal places. Something short of `full` never rounds up to it."""
    text = f"{number:.2f}"
    if full is not None and is_short_of(number, full) and text == f"{full:.2f}":
        text = f"{math.floor(number * 100) / 100:.2f}"
    return text.rstrip("0").rstrip(".")


def is_short_of(number, full):
    """Ignores the tiny errors that adding decimals makes, as in 0.1 + 0.2."""
    return number < full and not math.isclose(number, full)


def is_finite_number(raw):
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return False
    try:
        return math.isfinite(raw)
    except OverflowError:  # A whole number with hundreds of digits.
        return False


# Reading the results file


def read_results(feedback):
    results = feedback.get("results")
    if not isinstance(results, dict):
        raise ResultsError("The results are not a JSON object.")
    if "encoding" in results:
        results = decompress(results)
    if is_gradable(results):
        score = results.get("score")
        if not is_finite_number(score):
            raise ResultsError('"score" must be a finite number.')
    return results


def is_gradable(results):
    """PrairieLearn treats a missing or null `gradable` as true."""
    gradable = results.get("gradable")
    return gradable is None or bool(gradable)


def decompress(outer):
    if outer["encoding"] != "lzma+base64":
        raise ResultsError('"encoding" must be "lzma+base64".')
    if not isinstance(outer.get("data"), str):
        raise ResultsError('"data" must be the compressed results as text.')
    try:
        decompressor = lzma.LZMADecompressor(memlimit=DECOMPRESSION_MEMORY)
        content = decompressor.decompress(
            base64.b64decode(outer["data"]), max_length=MAX_DECOMPRESSED_BYTES + 1
        )
        if len(content) > MAX_DECOMPRESSED_BYTES:
            raise ResultsError(f"The results are over {MAX_DECOMPRESSED_BYTES} bytes.")
        if not decompressor.eof:
            raise ResultsError("The compressed results are cut short.")
        inner = json.loads(content)
    except (ValueError, lzma.LZMAError, EOFError, RecursionError) as error:
        raise ResultsError(f"The compressed results can't be read: {error}") from error
    if not isinstance(inner, dict):
        raise ResultsError("The compressed results are not a JSON object.")
    # PrairieLearn reads these three itself, so its copies are the ones that count.
    outside = ("score", "gradable", "format_errors")
    results = {key: value for key, value in inner.items() if key not in outside}
    return results | {key: outer[key] for key in outside if key in outer}


# Turning the results file into what templates are given


def unwrap(raw):
    """Split `{"value": x, "hidden": true, "format": "html"}` into its parts.

    Anything other than false or null counts as hidden, so a mistake hides too much instead of
    too little.
    """
    hidden, text_format = False, "text"
    while isinstance(raw, dict):
        mark = raw.get("hidden")
        hidden = hidden or not (mark is None or mark is False)
        if "value" not in raw or not set(raw) <= WRAPPER_KEYS:
            break
        text_format = raw.get("format", text_format)
        raw = raw["value"]
    return raw, hidden, text_format


class Page:
    """Builds the objects that templates are given, for one kind of reader."""

    def __init__(self, options, manual_grading):
        self.options = options
        self.manual_grading = manual_grading
        self.required_fields = {}  # Filled in with the templates' lists.
        self.has_hidden_tests = False
        self.diff_budget = MAX_DIFF_LINES_AND_PIECES
        self.fields = {
            "results": {
                "points": self.number, "max_points": self.number, "header": self.region,
                "footer": self.region, "tests_title": self.plain, "message": self.formatted,
                "at_fault": self.plain, "traceback": self.output,
                "format_errors": self.format_errors,
            },
            "region": {
                "title": self.plain, "body": self.formatted, "images": self.images,
            },
            "test": {
                "name": self.plain, "status": self.plain, "score": self.number,
                "points": self.number, "max_points": self.number,
                "description": self.formatted, "message": self.formatted,
                "images": self.images, "program_runs": self.program_runs,
            },
            "program run": {
                "command": self.output, "stdin": self.output, "stdout": self.output,
                "stderr": self.output, "return_code": self.output,
                "explanation": self.plain, "expected_output": self.output, "diff": self.diff,
            },
            "image": {"url": self.plain, "caption": self.plain},
        }

    def shows(self, hidden):
        return self.manual_grading or not hidden

    # Values

    def scalar(self, raw, where, *, keep_format=False, true_if_present=False):
        raw, hidden, text_format = unwrap(raw)
        if not self.shows(hidden):
            return Value.removed_from_page()
        if raw is None:
            return MISSING
        if isinstance(raw, dict | list):
            raise ResultsError(f"{where} must be text.")
        return Value(
            raw, hidden=hidden, text_format=text_format if keep_format else "text",
            true_if_present=true_if_present,
        )

    def plain(self, raw, enclosing, where):
        return self.scalar(raw, where)

    def formatted(self, raw, enclosing, where):
        return self.scalar(raw, where, keep_format=True)

    def output(self, raw, enclosing, where):
        """Text that is worth showing even if it is empty, such as what a program printed."""
        return self.scalar(raw, where, true_if_present=True)

    def number(self, raw, enclosing, where):
        value = self.scalar(raw, where, true_if_present=True)
        if value is MISSING or value.removed:
            return value
        if not is_finite_number(value.raw):
            raise ResultsError(f"{where} must be a finite number.")
        value.text = number_text(value.raw)
        return value

    def format_errors(self, raw, enclosing, where):
        raw, hidden, _ = unwrap(raw)
        errors = raw if isinstance(raw, list) else [raw]
        return [self.scalar({"value": error, "hidden": hidden}, where) for error in errors]

    def custom(self, raw, enclosing, where, *, keep_format=True):
        """A field the format doesn't define, which can hold anything."""
        raw, hidden, text_format = unwrap(raw)
        if not self.shows(hidden):
            return Value.removed_from_page()
        if raw is None:
            return MISSING
        if isinstance(raw, list):
            return [
                self.custom(item, enclosing, where, keep_format=keep_format) for item in raw
            ]
        if isinstance(raw, dict):
            obj = Obj(self, enclosing, sent=raw)
            for key, value in raw.items():
                obj[key] = self.custom(value, enclosing, where, keep_format=keep_format)
            if hidden:
                obj["hidden"] = True
            return obj
        return Value(raw, hidden=hidden, text_format=text_format if keep_format else "text")

    # Objects

    def obj(self, kind, raw, enclosing, where, *, name=None, hidden=False):
        """`name` is what templates inside this object call it.

        On a student's page, a hidden region keeps only its title, and nothing else keeps anything.
        """
        raw, marked_hidden, _ = unwrap(raw)
        hidden = hidden or marked_hidden
        if not isinstance(raw, dict):
            raise ResultsError(f"{where} must be an object.")
        raw = {key: value for key, value in raw.items() if value is not None}
        obj = Obj(self, enclosing, sent=raw)
        inside = enclosing | {name: obj} if name else enclosing
        in_program_run = kind == "program run"
        kept = ("title",) if kind == "region" else ()
        for key, value in raw.items():
            if key in ("hidden", "view") or not (self.shows(hidden) or key in kept):
                continue
            path = f"{where}.{key}" if where else key
            if key in self.fields[kind]:
                obj[key] = self.fields[kind][key](value, inside, path)
            elif key not in BUILT_SEPARATELY.get(kind, ()):
                # Whatever is in a program run may have come from the student.
                obj[key] = self.custom(value, inside, path, keep_format=not in_program_run)
        if hidden:
            obj["hidden"] = True
        obj["view"] = View(removed=not self.shows(hidden))
        return obj

    def items(self, raw, where):
        """Each item of a list, whether the whole list is hidden, and the item's path."""
        raw, hidden, _ = unwrap(raw)
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise ResultsError(f"{where} must be a list.")
        return [(item, hidden, f"{where}[{index}]") for index, item in enumerate(raw)]

    def images(self, raw, enclosing, where):
        images = []
        for number, (item, hidden, path) in enumerate(self.items(raw, where), 1):
            image = self.obj("image", item, enclosing, path, hidden=hidden)
            image["view"]["number"] = number
            if is_removed(image.get("url")):
                image["view"]["removed"] = True
            images.append(image)
        return images

    def program_runs(self, raw, enclosing, where):
        runs = []
        items = self.items(raw, where)
        for number, (item, hidden, path) in enumerate(items, 1):
            run = self.obj("program run", item, enclosing, path, hidden=hidden)
            has_content = any(run.get(field) for field in self.fields["program run"])
            run["view"] |= {
                "number": number, "single": len(items) == 1, "has_content": has_content,
                "collapsible": has_content and len(items) > 1, "open": number == len(items),
            }
            runs.append(run)
        return runs

    def diff(self, raw, enclosing, where):
        raw, hidden, _ = unwrap(raw)
        diff = Obj(self, enclosing, sent=raw if isinstance(raw, dict) else ())
        diff["view"] = View(removed=not self.shows(hidden))
        if hidden:
            diff["hidden"] = True
        if self.shows(hidden):
            if not isinstance(raw, dict):
                raise ResultsError(f"{where} must be an object.")
            note = self.plain(raw.get("note"), enclosing, f"{where}.note")
            lines = raw.get("lines")
            if lines is None and note:  # The note can say why there are none.
                lines = []
            lines, cut_short = self.within_diff_budget(lines, f"{where}.lines")
            diff["note"] = note
            for key, value in (raw | {"lines": lines}).items():
                if key not in ("hidden", "view", "note"):
                    diff[key] = self.custom(value, enclosing, where, keep_format=False)
            spacing_ignored = bool(unwrap(raw.get("spacing_ignored"))[0])
            rows, changes = diff_rows(lines, f"{where}.lines", spacing_ignored=spacing_ignored)
            diff["view"] |= {
                "rows": Value(rows, text_format="html"), "changes": changes,
                "cut_short": cut_short, "show_table": bool(lines) or not note,
            }
        return diff

    def within_diff_budget(self, lines, where):
        """The lines there is still room for on this page, and whether that leaves any out."""
        if not isinstance(lines, list):
            raise ResultsError(f"{where} must be a list.")
        for index, line in enumerate(lines):
            cost = 1
            for side in line.values() if isinstance(line, dict) else ():
                pieces = side.get("pieces") if isinstance(side, dict) else None
                cost += len(pieces) if isinstance(pieces, list) else 0
            if cost > self.diff_budget:
                self.diff_budget = 0  # So that a later diff doesn't show a few stray lines.
                return lines[:index], True
            self.diff_budget -= cost
        return lines, False

    def region(self, raw, enclosing, where):
        region = self.obj("region", raw, enclosing, where)
        region["view"]["has_content"] = bool(region.get("body") or region.get("images"))
        return region

    # Tests

    def tests(self, raw, enclosing, where, *, in_group=False):
        """The tests this reader may know about, and whether any others exist."""
        tests, removed = [], False
        for number, (item, hidden, path) in enumerate(self.items(raw, where), 1):
            content, marked_hidden, _ = unwrap(item)
            hidden = hidden or marked_hidden
            if not self.shows(hidden):
                removed = True
                continue
            is_group = isinstance(content, dict) and content.get("tests") is not None
            if is_group and in_group:
                raise ResultsError(f"{path} is a test group inside another test group.")
            tests.append(self.test(content, enclosing, path, number, hidden, is_group))
        self.has_hidden_tests = self.has_hidden_tests or removed
        return tests, removed

    def test(self, raw, enclosing, where, number, hidden, is_group):
        raw_tests = raw.get("tests") if is_group else None
        name = "group" if is_group else "test"
        test = self.obj("test", raw, enclosing, where, name=name, hidden=hidden)
        if not test.get("name"):
            test["name"] = Value(f"Test Group {number}" if is_group else f"Test {number}")
        passed = passed_or_failed(test)
        failed_inside = hides_tests = False
        if is_group:
            test["tests"], hides_tests = self.tests(
                raw_tests, enclosing | {"group": test}, f"{where}.tests", in_group=True
            )
            failed_inside = any(inner["view"]["failed"] for inner in test["tests"])
        runs = test.get("program_runs", ())
        # A hidden failure can lower a group's own points, so they can't open the group here.
        has_failure = failed_inside or (passed is False and not hides_tests)
        test["view"] |= {
            "number": number,
            "is_group": is_group,
            "passed": passed is True,
            "failed": passed is False,
            "points": points_text(test, test.get("score")),
            "points_hidden": is_hidden(
                test, *(("points", "max_points") if test.get("points") else ("score",))
            ),
            "has_content": any(
                test.get(field) for field in ("description", "message", "images", "tests")
            ) or any(run["view"]["has_content"] or run["view"]["removed"] for run in runs),
            "open": self.opens(
                self.options["open-test-groups" if is_group else "open-tests"], has_failure
            ),
        }
        return test

    def opens(self, choice, has_failure):
        return choice == "all" or (choice == "failed" and has_failure)

    # The whole run

    def results(self, raw):
        gradable = is_gradable(raw)
        sent = frozenset(key for key, value in raw.items() if value is not None)
        tests, tests_hidden, _ = unwrap(raw.get("tests"))
        tests_hidden = (
            tests_hidden or unwrap(raw)[1] or unwrap({"hidden": raw.get("tests_hidden")})[1]
        )
        if not self.manual_grading:
            # Neither is ever for students, whether or not the grader marked it hidden.
            raw = {key: value for key, value in raw.items() if key != "traceback"}
            if not gradable:
                tests, tests_hidden = None, False

        results = self.obj("results", raw, {}, "", name="results")
        results.sent = sent
        results["results"] = results
        results["gradable"] = gradable
        results["tests_hidden"] = tests_hidden
        has_tests = bool(tests)
        if tests_hidden and not self.manual_grading:
            results["tests"] = []
        else:
            results["tests"], _ = self.tests(tests, {"results": results}, "tests")

        view = results["view"]
        if gradable:
            results["score"] = Value(raw["score"], true_if_present=True)
            percent = f"{number_text(raw['score'] * 100, 100)}%"
            points = points_text(results, None)
            view["percent"] = percent
            view["score"] = f"{points} ({percent})" if points else percent
            view["points_hidden"] = is_hidden(results, "points", "max_points")

        for name, title in (("header", "Score"), ("footer", "Footer")):
            region = results.get(name)
            if not region and name == "header":
                region = results[name] = self.region({}, {"results": results}, name)
            if not region:
                continue
            is_empty = not (region.get("title") or region["view"]["has_content"])
            if is_empty and name == "footer" and not region["view"]["removed"]:
                del results[name]
                continue
            if not region.get("title"):
                region["title"] = Value(title)
            region["view"]["open"] = self.options[f"{name}-expanded"]

        has_title = bool(results.get("tests_title"))
        if not has_title:
            results["tests_title"] = Value("Test Results")
        # What this reader is told, so that the contact message can't reveal a hidden one.
        at_fault = str(results["at_fault"])
        view |= {
            "manual_grading": self.manual_grading,
            "has_hidden_tests": self.has_hidden_tests,
            "show_tests": has_title or has_tests,
            "tests_removed": has_tests and tests_hidden and not self.manual_grading,
            "tests_have_content": bool(results["tests"]) or self.has_hidden_tests,
            "tests_open": self.options["tests-expanded"],
            "show_contact": (
                self.options["show-contact"] and (gradable or at_fault != "submission")
            ),
            "contact_email": self.options["contact-email"],
        }
        # Compared here because a template can't compare text.
        view["fault"] = View({at_fault: True}) if at_fault else MISSING
        return results


def is_hidden(obj, *fields):
    return any(isinstance(obj.get(f), Value) and obj[f].hidden for f in fields)


def is_removed(value):
    return isinstance(value, Value) and value.removed


def passed_or_failed(test):
    """True, False, or None if this reader can't be told or the file doesn't say."""
    status, points, max_points = (test.get(f) for f in ("status", "points", "max_points"))
    if is_removed(status):
        return None
    if str(status) in ("passed", "failed"):
        return str(status) == "passed"
    if not points or not max_points or is_removed(points) or is_removed(max_points):
        return None
    return not is_short_of(points.raw, max_points.raw)


def points_text(obj, score):
    """`3/4` or, without points, a percentage. Empty if there is neither."""
    points, max_points = obj.get("points"), obj.get("max_points")
    if is_removed(points) or is_removed(max_points):
        return ""
    if points:
        if not max_points:
            return str(points)
        return f"{number_text(points.raw, max_points.raw)}/{max_points}"
    if score and not is_removed(score):
        return f"{number_text(score.raw * 100, 100)}%"
    return ""


# Diffs


def diff_rows(lines, where, *, spacing_ignored):
    """The table rows for a diff, as HTML, and how many separate changes it has.

    If spacing was ignored, only the pieces the grader marked make a row part of a change.
    """
    rows = []  # Each row's HTML, and whether it is part of a change.
    for index, line in enumerate(lines):
        path = f"{where}[{index}]"
        if not isinstance(line, dict) or "hidden" in line:
            raise ResultsError(f"{path} must be an object, and only a whole diff can be hidden.")
        expected, expected_text, expected_marked = diff_side(
            line.get("expected"), "removed", f"{path}.expected"
        )
        actual, actual_text, actual_marked = diff_side(
            line.get("actual"), "added", f"{path}.actual"
        )
        changed = expected_marked or actual_marked
        if not spacing_ignored:
            # A side that isn't there has None as its text. A row can be missing both.
            changed = changed or expected_text != actual_text or expected_text is None
        rows.append((expected + actual, changed))

    output, changes, index = [], 0, 0
    while index < len(rows):
        changed = rows[index][1]
        end = index
        while end < len(rows) and rows[end][1] == changed:
            end += 1
        cells = [row for row, _ in rows[index:end]]
        if changed:
            changes += 1
            output.append(f'<tr class="far-changed" data-far-change>{cells[0]}</tr>')
            output += [f'<tr class="far-changed">{row}</tr>' for row in cells[1:]]
        else:
            output += unchanged_rows(cells)
        index = end
    return "".join(output), changes


def unchanged_rows(cells):
    context = UNCHANGED_LINES_AROUND_A_CHANGE
    collapsed = len(cells) - 2 * context
    if collapsed <= 0:
        return [f"<tr>{row}</tr>" for row in cells]
    return [
        *(f"<tr>{row}</tr>" for row in cells[:context]),
        '<tr class="far-collapse"><td colspan="4"><button type="button" aria-expanded="false" '
        f'data-far-collapsed="{collapsed}">Show {collapsed} unchanged '
        f'line{"" if collapsed == 1 else "s"}</button></td></tr>',
        *(f"<tr hidden>{row}</tr>" for row in cells[context:-context]),
        *(f"<tr>{row}</tr>" for row in cells[-context:]),
    ]


def diff_side(side, change, where):
    """One side of a line as two table cells, its text, and whether any piece is marked."""
    if side is None:
        blank = '<td class="far-line-number"></td><td class="far-code far-blank"></td>'
        return blank, None, False
    if (
        not isinstance(side, dict)
        or "hidden" in side
        or not isinstance(side.get("pieces"), list)
        or not isinstance(side.get("number"), int)
    ):
        raise ResultsError(f'{where} must have a "number" and a list of "pieces".')
    shown, texts, any_marked = [], [], False
    tag = "del" if change == "removed" else "ins"
    for piece in side["pieces"]:
        marked = isinstance(piece, dict)
        text = piece.get(change) if marked and len(piece) == 1 else piece
        if not isinstance(text, str):
            raise ResultsError(f'{where} has a piece that isn\'t text or {{"{change}": text}}.')
        any_marked = any_marked or marked
        texts.append(text)
        code = visible_whitespace(text)
        shown.append(f"<{tag}>{code}</{tag}>" if marked and text else code)
    cells = (
        f'<td class="far-line-number">{side["number"]}</td>'
        f'<td class="far-code">{"".join(shown)}</td>'
    )
    return cells, "".join(texts), any_marked


def visible_whitespace(text):
    glyphs = {" ": "·", "\t": "→", "\r": "␍", "\n": "␊"}
    return re.sub(
        r"[ \t\r\n]+",
        lambda run: f'<span class="far-space">{"".join(glyphs[c] for c in run[0])}</span>',
        html.escape(visible_text(text)),
    )


# Templates


def read_options(element):
    pl.check_attribs(
        element,
        required_attribs=[],
        optional_attribs=[
            "template", "directory", "header-expanded", "tests-expanded", "footer-expanded",
            "open-tests", "open-test-groups", "show-contact", "contact-email",
        ],
    )
    options = {
        "template": pl.get_string_attrib(element, "template", ""),
        "directory": pl.get_string_attrib(element, "directory", "serverFilesCourse"),
        "contact-email": pl.get_string_attrib(element, "contact-email", ""),
        "partials": {},
    }
    for name in ("header-expanded", "tests-expanded", "footer-expanded", "show-contact"):
        options[name] = pl.get_boolean_attrib(element, name, True)
    for name in ("open-tests", "open-test-groups"):
        options[name] = pl.get_string_attrib(element, name, "failed")
        if options[name] not in OPEN_CHOICES:
            raise ValueError(f'"{name}" must be one of: {", ".join(OPEN_CHOICES)}')

    # Every descendant, because HTML puts the second of two `<partial ... />` tags in the first.
    for child in element.iterdescendants():
        if isinstance(child, lxml.html.HtmlComment):
            continue
        if child.tag != "partial":
            raise ValueError(f"Only <partial> tags can be in this element, not <{child.tag}>.")
        pl.check_attribs(child, ["name", "file-name"], ["directory"])
        name = pl.get_string_attrib(child, "name")
        if name in options["partials"]:
            raise ValueError(f'The partial "{name}" is supplied twice.')
        options["partials"][name] = (
            pl.get_string_attrib(child, "directory", options["directory"]),
            pl.get_string_attrib(child, "file-name"),
        )
    for directory in [options["directory"], *(d for d, _ in options["partials"].values())]:
        if directory not in DIRECTORIES:
            raise ValueError(
                f'The directory "{directory}" must be one of: {", ".join(DIRECTORIES)}'
            )
    return options


class Templates:
    """The main template and every partial, already split into mustache's tokens."""

    def __init__(self):
        self.main = []
        self.partials = {}
        self.required_fields = {}

    @classmethod
    def built_in(cls):
        templates = cls()
        templates.main = templates.load(HERE / "templates" / "main.mustache")
        for name in DEFAULT_PARTIALS:
            path = HERE / "templates" / f"{name}.mustache"
            templates.partials[name] = templates.load(path)
        return templates

    @classmethod
    def chosen(cls, options, data):
        templates = cls.built_in()
        if options["template"]:
            directory = Path(data["options"][DIRECTORIES[options["directory"]]])
            templates.main = templates.load(directory / options["template"])
        for name, (directory, file_name) in options["partials"].items():
            directory = Path(data["options"][DIRECTORIES[directory]])
            templates.partials[name] = templates.load(directory / file_name)
        templates.check_partials_exist()
        return templates

    def load(self, path):
        source = path.read_text(encoding="utf-8")
        try:
            tokens = list(chevron.tokenizer.tokenize(source))
        except SyntaxError as error:
            error.add_note(f"The template is {path}")
            raise
        # `{{{x}}}` asks for safe HTML, so it can't show a student's output unescaped.
        tokens = [
            (kind, AS_HTML if key == "." else f"{key}.{AS_HTML}") if kind == "no escape"
            else (kind, key)
            for kind, key in tokens
        ]
        lists = re.findall(r"\{\{!\s*required:([^}]*)\}\}", source)
        fields = [field.strip() for names in lists for field in names.split(",")]
        if any(fields):
            # A tag at the start of the template that asks the object it displays to check itself.
            check = f"\0required {len(self.required_fields)}"
            self.required_fields[check] = (path.name, [field for field in fields if field])
            tokens.insert(0, ("variable", check))
        return tokens

    def check_partials_exist(self):
        for name, tokens in [("The main template", self.main), *self.partials.items()]:
            for kind, key in tokens:
                if kind == "partial" and key not in self.partials:
                    raise ValueError(
                        f'{name} uses the partial "{key}", which doesn\'t exist. '
                        f"The partials are: {', '.join(sorted(self.partials))}"
                    )

    def render(self, tokens, data):
        return chevron.render(
            tokens, data, partials_path=None, partials_dict=self.partials
        ).strip()


def show_problem(options, **details):
    """A message that no template can change, for when there are no results to show."""
    templates = Templates.built_in()
    view = {"show_contact": options["show-contact"], "contact_email": options["contact-email"]}
    tokens = templates.load(HERE / "templates" / "problem.mustache")
    return templates.render(tokens, details | {"results": {"view": view}})


# What PrairieLearn calls


def prepare(element_html, data):
    """Report a mistake in the element's tag as soon as an instructor opens the question."""
    read_options(lxml.html.fragment_fromstring(element_html))


def render(element_html, data):
    options = read_options(lxml.html.fragment_fromstring(element_html))
    feedback = data["feedback"]
    if data["panel"] != "submission" or not ({"succeeded", "results"} & set(feedback)):
        return ""
    if not feedback.get("succeeded"):
        message = visible_text(str(feedback.get("message") or ""))
        return show_problem(options, job_failed=True, job_message=message)

    page = Page(options, bool(data["manual_grading"]))
    try:
        raw = read_results(feedback)
        results = page.results(raw)
    except (ResultsError, RecursionError) as error:
        detail = visible_text(str(error)) if page.manual_grading else ""
        return show_problem(options, unreadable=True, detail=detail)

    templates = Templates.chosen(options, data)
    if not results["gradable"]:
        # Nothing may stop an ungradable run from being shown, so no fields are checked.
        return templates.render(templates.partials["ungradable"], results)
    page.required_fields = templates.required_fields
    try:
        return templates.render(templates.main, results)
    except MissingFieldError as error:
        detail = visible_text(str(error)) if page.manual_grading else ""
        return show_problem(
            options, missing_field=True, score=results["view"]["score"], detail=detail
        )
