# gs-diff-example

An autograder that shows how Crossgrade's diffs look on Gradescope. It sends results that Crossgrade already wrote, so it needs no image and doesn't grade anything.

1. Run `./build.sh`. It runs Crossgrade on `submission/` and writes `gs-diff-example.zip`.
2. Upload the zip to a test Programming Assignment worth 100 points.
3. As a student, submit any file.

What to check:

| Test | It should look like this |
|---|---|
| 1 | A table beside your own output, with red and green characters, `·` for a space, `→` for a tab and stripes where a line is missing. |
| 2 | Three closed "Show N unchanged lines" rows. After you open one, its columns line up with the rest. |
| 3 | The tags appear as text, and nothing runs. |
| 4 | A note says which lines are missing, and the table ends without broken markup. |
| 5 | The student sees no expected output and no table. The instructor sees both in the hidden entry after it. |
| 6 | Two tables, and a score of 7.14 out of 14.29. |
| 7 | Plain text. |

The colors and columns should match `exploring_ideas/diff-demos/diffview`.
