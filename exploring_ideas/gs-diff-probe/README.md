# gs-diff-probe

An autograder that shows how Gradescope displays each output format, to decide how a diff should look there. It doesn't grade anything.

## Use it

1. Upload `gs-diff-probe.zip` to a test Programming Assignment. Run `./build.sh` to make it again.
2. As a student, submit any file. Then submit a file named `text.txt`, which sets the top-level `output_format` to `text`.
3. Open every test and take screenshots. Click "Click me" in test 6 and the summary in test 4.

## What each part answers

| Part | Question |
|---|---|
| Text above the tests | Does `<stdio.h>` disappear in the first submission and appear in the second? |
| 1, 2, 3 | Do tables work, and which way of coloring them survives? |
| 4 | Can unchanged lines collapse without JavaScript? |
| 5 | Is escaped student output shown exactly, including its spaces? |
| 6 | Are scripts and event handlers removed? "RAN" means one wasn't. |
| 7, 8 | Do ANSI colors work, and is markup beside them shown as text? |
| 9 | Does Markdown give a usable diff? |
| 10 | Does Gradescope show 90,000 characters of HTML? |
| 11, 12 | How does partial credit look with and without a status? |

## What Gradescope did

On 2026-12-30, with the first submission (no `text.txt`):

| Part | Result |
|---|---|
| Text above the tests | It was read as HTML. `<stdio.h>` and the `<b>` tags disappeared, and the tab and repeated spaces collapsed. |
| 1 | The table, its inline colors and its repeated spaces survived. |
| 2 | The class's color was lost, so colors must be inline. |
| 3 | `pre`, `ins`, `del`, `mark` and `font` kept their look. `b` and `code` didn't. |
| 4 | `details` survived, closed. |
| 5 | Shown exactly. |
| 6 | The script and the image's handler didn't run. The button became plain text. |
| 7 | Colors worked, except bold. Markup was shown as text. |
| 8 | Markup was shown as text. The color codes were shown as characters. |
| 9 | Both the diff block and the table worked. |
| 10 | All 189 lines were shown. |
| 11, 12 | Both were red and showed `(3/5)`. |

The second submission (`text.txt`) showed the text above the tests exactly, including `<stdio.h>`, the `<b>` tags, the tab and the repeated spaces.
