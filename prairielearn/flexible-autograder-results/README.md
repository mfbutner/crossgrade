# flexible-autograder-results

A PrairieLearn element that displays autograder results. Any grader can use it by writing the `results.json` format described here. Instructors can replace any part of the display with their own mustache files.

## Install it

1. Copy this directory to `elements/flexible-autograder-results` in your course.
2. Add the element to `question.html`:

```html
<pl-submission-panel>
  <flexible-autograder-results></flexible-autograder-results>
</pl-submission-panel>
```

It shows nothing until PrairieLearn has graded a submission.

To see every example in [examples](examples), also copy [example-question](../example-question) into your course's `questions` directory. It doesn't need a grader.

## The results file

This is a complete results file:

```json
{"score": 0.875}
```

Everything else is optional, and what you leave out isn't shown. This one has more:

```json
{
  "score": 0.5,
  "points": 5,
  "max_points": 10,
  "header": {"body": {"value": "Compiled with `gcc -Wall`.", "format": "markdown"}},
  "tests": [
    {"name": "Adds two numbers", "points": 5, "max_points": 5},
    {
      "name": "Adds negative numbers",
      "points": 0,
      "max_points": 5,
      "message": "Your sum is wrong.",
      "program_runs": [
        {"command": "./sum", "stdin": "-1 -2", "stdout": "3", "expected_output": "-3"}
      ]
    }
  ]
}
```

### The whole run

| Field | What it is |
|---|---|
| `score` | A number from 0 to 1. Required, unless `gradable` is false. |
| `gradable` | `false` if the run stopped without producing a grade. |
| `points`, `max_points` | Shown beside the percentage, as in `Score: 5/10 (50%)`. |
| `header`, `footer` | Objects with a `title`, a `body` and `images`. The titles default to "Score" and "Footer". |
| `tests` | A list of tests and test groups. |
| `tests_title` | The title above the tests. It defaults to "Test Results". |
| `tests_hidden` | `true` hides all the tests. |
| `format_errors` | A message or a list of them, shown at the top. PrairieLearn also reads this. |

An ungradable run uses these too:

| Field | What it is |
|---|---|
| `message` | Why there is no grade. |
| `at_fault` | `submission`, `instructor` (the course's grading code) or `grader`. Unless it is `submission`, the student is asked to contact their instructor. |
| `traceback` | For instructors. Students never see it, even if it isn't marked hidden. |

Students don't see the `tests` of an ungradable run. The manual grading page shows them, so that an instructor can see how far it got.

### Tests and test groups

An entry in `tests` that has its own `tests` list is a test group. A group can't contain another group. Both can have:

| Field | What it is |
|---|---|
| `name` | Defaults to "Test 1" or "Test Group 1", by its position in the list. |
| `status` | `passed` or `failed`. Without it, the element compares `points` to `max_points`, and partial credit counts as failed. Without either, there is no icon. |
| `points`, `max_points` | Shown as `[3/5]`. |
| `score` | A number from 0 to 1, shown as a percentage if there are no points. It doesn't decide the icon. |
| `description`, `message` | Text. |
| `images` | A list of objects with a `url`, which is a data URL such as `data:image/png;base64,...`, and an optional `caption`. |
| `program_runs` | A list of program runs. |

### Program runs

A program run is one execution of a student's program, or of a compiler working on their files.

| Field | What it is |
|---|---|
| `command` | The command, as text. |
| `stdin`, `stdout`, `stderr` | What it was given and what it printed. If one is `""`, the page says it was empty. |
| `return_code` | For example, `-11`. |
| `explanation` | What the return code means, such as "a segmentation fault". |
| `expected_output` | What the program should have printed. |
| `diff` | The differences between `expected_output` and `stdout`. |

The element displays a diff but doesn't compute it, because PrairieLearn gives a question about 10 seconds to appear. The grader sends one object for each row:

```json
{
  "approximate": false,
  "lines": [
    {
      "expected": {"number": 1, "pieces": ["Hello"]},
      "actual": {"number": 1, "pieces": ["Hello", {"added": " "}]}
    },
    {"expected": {"number": 2, "pieces": [{"removed": "Bye"}]}, "actual": null}
  ]
}
```

A piece is text if it is on both sides. Otherwise it is `{"removed": text}` in `expected` or `{"added": text}` in `actual`. A side is `null` if it has no matching line. The element collapses long unchanged parts. It shows at most 60,000 lines and pieces on one page, and says so if it leaves any out.

These fields of a diff are optional:

| Field | What it is |
|---|---|
| `approximate` | `true` if the diff ran out of time. The page warns the student that it may mark too much. |
| `spacing_ignored` | `true` if your grader ignores spacing. |
| `note` | Plain text shown above the diff, such as "Lines 40 to 900 were left out." With a note, `lines` can be empty or missing, so you can say why there is no diff. |

Normally a row counts as a change if its two sides differ at all, even only in spacing, or if one side is `null`. With `spacing_ignored`, a row counts only if it has a `removed` or `added` piece. The element doesn't compare the text itself, so your grader must mark every difference that matters. It can leave a word unmarked if it only moved to another line. Spaces and tabs still appear as symbols.

### Formatted text

Text is plain unless you say otherwise:

```json
{"message": {"value": "**Close!**", "format": "markdown"}}
```

`format` can be `markdown` or `html`. The default templates use it for a `body`, `description` or `message`. HTML tags inside Markdown are shown as text.

> **Escape student output before you put it in HTML.** Otherwise a student could print a script that runs in your browser when you open their submission. In Python, use `html.escape(output)`.
>
> **Don't put student output in Markdown.** Scripts can't run there, but a student could still add links and images, and `html.escape` doesn't stop that.
>
> Put student output in a program run instead, where everything is always escaped.

### Hidden data

Add `"hidden": true` to hide something from students. It works on one value, or on a region, test group, test, program run, image or diff:

```json
{
  "tests": [
    {"name": "Large numbers", "hidden": true},
    {"name": "Small numbers", "program_runs": [
      {"stdin": {"value": "1 2 3", "hidden": true}, "stdout": "6"}
    ]}
  ]
}
```

- Students don't see hidden tests or test groups. A note tells them that the question has some.
- Anything else that is hidden keeps its label and says "(hidden)".
- The manual grading page shows all of it, marked "Hidden from students". If an instructor opens the ordinary student page, they see what a student sees.

Check three things:

- A misspelled `hidden` isn't an error, and the student sees the value.
- Hiding `expected_output` doesn't hide a `diff`, which contains the same text. Hide both.
- If you hide only one test, a student can work out its result from the total score.

### Compressed results

PrairieLearn rejects a results file over 1 MB. To fit more, compress the JSON and put it in `data`:

```python
import base64, json, lzma

results = {"tests": tests}
packed = {
    "score": 0.5,
    "encoding": "lzma+base64",
    "data": base64.b64encode(lzma.compress(json.dumps(results).encode())).decode(),
}
```

Keep `score`, `gradable` and `format_errors` outside `data`, because PrairieLearn reads them itself. The element ignores copies of them inside `data`. The JSON can be up to 8 MiB before compression.

## Attributes

All are optional.

| Attribute | Default | What it does |
|---|---|---|
| `template` | ours | The file name of your main template. |
| `directory` | `serverFilesCourse` | Where your templates are: `serverFilesCourse`, `question`, `clientFilesCourse` or `clientFilesQuestion`. Students can download files from the last two. |
| `header-expanded`, `tests-expanded`, `footer-expanded` | `true` | Whether each region starts open. |
| `open-tests`, `open-test-groups` | `failed` | Which ones start open: `failed`, `all` or `none`. |
| `show-contact` | `true` | Whether to ask students to contact their instructor when something goes wrong. |
| `contact-email` | none | An address to include in that message. |

## Your own templates

### Show some tests differently

Have the grader send a yes/no field with a test. The name is up to you:

```json
{"name": "No leaks", "status": "failed", "is_memory_test": true, "leaked_bytes": 48}
```

Then check that field in a main template, `serverFilesCourse/results/main.mustache`:

```html
<h3>{{results.view.score}}</h3>
{{#tests}}
  {{#is_memory_test}}{{> memory-test}}{{/is_memory_test}}
  {{^is_memory_test}}{{> test}}{{/is_memory_test}}
{{/tests}}
```

Write the new partial, `serverFilesCourse/results/memory-test.mustache`:

```html
{{! required: name, leaked_bytes }}
<p>{{name}}: your program leaked {{leaked_bytes}} bytes.</p>
```

Then name both files in `question.html`:

```html
<flexible-autograder-results template="results/main.mustache">
  <partial name="memory-test" file-name="results/memory-test.mustache"></partial>
</flexible-autograder-results>
```

If your results have test groups, check `view.is_group` as [our main template](templates/main.mustache) does.

### Partials

`<partial>` takes a `name`, a `file-name` and an optional `directory`. Without a `directory`, it uses the `directory` attribute of `<flexible-autograder-results>`, which is `serverFilesCourse` unless you set it. A `<partial>` replaces our partial with the same name, or adds a new one.

| Partial | What it shows |
|---|---|
| `header`, `footer` | A region. |
| `test`, `test-group` | One test or test group. |
| `ungradable` | An ungradable run. It is used instead of the main template. |
| `program-run`, `diff` | One program run or its diff. |
| `images` | The images of the object it is used in. |
| `contact` | The message asking a student to contact their instructor. |
| `hidden-badge` | "Hidden from students", on the manual grading page, if the object or value it is used in is hidden. |

Our own templates are in [templates](templates). They get the same data and follow the same rules as yours, so copy one to start.

### Fields

Every field in the results file is available by its name, including fields this page doesn't mention.

- `{{message}}` shows plain text. `{{{message}}}` shows it with its Markdown or HTML format. Student output in a program run is escaped both ways.
- `{{#stdin.hidden}}` checks whether one value is hidden, and `{{#stdout.empty}}` whether it is empty.
- These checks don't work on a yes/no field.
- Points and the output fields of a program run count as present even if they are 0 or empty.
- Inside `{{^x}}...{{/x}}`, write `{{value}}` instead of `{{.}}`. PrairieLearn's mustache library can lose track of `{{.}}` there.

Unlike in ordinary mustache, a field is never taken from an enclosing object. If a test has no `description`, `{{description}}` shows nothing, even if its test group has one. To use an enclosing object, name it: `{{results.score}}`, `{{group.name}}` and, inside a program run, `{{test.name}}`.

`view` has what the element worked out. Don't use `view`, `results`, `group` or `test` as names for your own fields.

| Object | In `view` |
|---|---|
| The whole run | `score` (such as `5/10 (50%)`), `percent`, `manual_grading`, `has_hidden_tests`, `show_tests`, `tests_have_content`, `tests_open`, `tests_removed`, `points_hidden`, `show_contact`, `contact_email`, and `fault.submission`, `fault.instructor` or `fault.grader` |
| Header, footer | `has_content`, `open` |
| Test, test group | `is_group`, `number`, `passed`, `failed`, `points` (such as `3/5`), `points_hidden`, `has_content`, `open` |
| Program run | `number`, `single`, `has_content`, `collapsible`, `open` |
| Image | `number` |
| Diff | `rows` (table rows, for `{{{view.rows}}}`), `changes` (how many), `cut_short`, `show_table` (false if there is a note and no lines) |

Each of these except the whole run also has `removed`, which is true if its contents were hidden from this reader.

### Required fields

List the fields a template needs in a comment:

```html
{{! required: name, points }}
```

If the object being displayed doesn't have one, the student sees only their score and the contact message. The manual grading page names the template and the field. A hidden field counts as present, and a default such as "Test 1" doesn't. The `ungradable` partial isn't checked.

### Mistakes in a template

A broken template, or one that uses a partial that doesn't exist, is a normal PrairieLearn error. No template can change what a student sees when the grading job itself fails.
