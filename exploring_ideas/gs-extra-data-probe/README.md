# gs-extra-data-probe

A deliberately non-grading Gradescope autograder whose only job is to answer:

> **Where does `extra_data` actually surface?** Student view? Instructor view?
> API only? Nowhere at all? What happens to nested structures, nulls, booleans,
> and lists inside it?

It ignores the student submission entirely and emits a fixed, static
`results.json` on every run. Nothing here is a real grader — do not adapt it into
one without replacing `results.json` with generated output.

## Contents

| File | Role |
| --- | --- |
| `run_autograder` | Spec-required executable entry point. Copies `results.json` into `/autograder/results/`. |
| `setup.sh` | Spec-required setup script. Intentionally a no-op (`exit 0`). |
| `results.json` | The probe payload — the actual experiment. |
| `build.sh` | Produces `gs-extra-data-probe.zip` with the files at the archive root. |

## How it works (per the Gradescope spec)

The [autograder spec](https://gradescope-autograders.readthedocs.io/en/latest/specs/)
requires `setup.sh` and `run_autograder` at the **root of the zip** (not inside a
containing folder). At run time:

- working directory is `/autograder`
- the zip contents are unpacked to `/autograder/source`
- the student submission is at `/autograder/submission` (never read here)
- output must be written to `/autograder/results/results.json`
- stdout from `run_autograder` is captured to `/autograder/results/stdout`

`run_autograder` is a bash script rather than Python: since the output is static,
there is nothing to compute, and shelling out avoids any dependency on the base
image's Python. It also prints markers to stdout, and `results.json` sets
`"stdout_visibility": "visible"`, so the stdout channel is observable too.

## What's in the probe payload

**Top-level `extra_data`** — keys prefixed `probe_top_level_*`, covering: string,
int, float, `true`, `false`, `null`, list of strings, empty list, empty dict, a
string with newlines/tabs/HTML/quotes/backslashes/unicode, and
`probe_top_level_nested` which is three levels deep. Bracketed by
`TOP_LEVEL_EXTRA_DATA_BEGIN` / `..._END` marker values so it is greppable in an
API response or page source.

**Per-test `extra_data`** — keys prefixed `probe_test_*` (distinct from the
top-level prefix), same shape coverage, plus `probe_test_case_id` identifying
which test it came from and `TEST_n_EXTRA_DATA_BEGIN`/`_END` markers.

**Four test cases**, chosen to vary everything that might interact with
`extra_data` rendering:

| # | name | score | status | visibility | tags |
| --- | --- | --- | --- | --- | --- |
| 1 | Probe 1 | 10/10 | `passed` | `visible` | yes |
| 2 | Probe 2 | 2.5/10 | `failed` | *omitted* (inherits top level) | no |
| 3 | Probe 3 | 0/5 | `failed` | `hidden` | yes |
| 4 | Probe 4 | 7/7 | `passed` | `after_published` | yes |

Top level sets `score` (19.5), `output` (clearly labelled as a probe build),
`execution_time`, `output_format`/`test_output_format`/`test_name_format`,
`visibility`, and `stdout_visibility`. No `leaderboard` section, and no fields
outside the documented schema.

## Build

```bash
./build.sh
```

This writes `gs-extra-data-probe.zip` next to the sources and prints the archive
listing. Verify the listing shows `run_autograder`, `setup.sh`, and
`results.json` with **no directory prefix** — a nested folder is the single most
common packaging failure and Gradescope will reject the upload.

## Upload

1. Course → Assignments → **Create Programming Assignment** (any settings; the
   grader ignores the submission, so any file type works).
2. On the autograder page, upload `gs-extra-data-probe.zip`, pick a base image
   (any Ubuntu image is fine — `setup.sh` installs nothing), press **Update
   Autograder**, and wait for the Docker build.
3. Click **Test Autograder** and submit any file at all.

## What to look at afterwards

1. **Instructor submission view** — do any `probe_*` keys appear on the page?
   Search the rendered page for `TOP_LEVEL_EXTRA_DATA_BEGIN` and
   `TEST_1_EXTRA_DATA_BEGIN`. Also view page source, in case it is embedded but
   not displayed.
2. **Student view** — create/use a student test account (instructors always see
   all tests). Check whether `extra_data` shows up at all, and whether the hidden
   test (Probe 3) leaks its `extra_data` even though the test itself is hidden.
   Note that with a hidden test present, students cannot see their total score.
3. **`after_published` behaviour** — check Probe 4 before and after publishing
   grades from the Review Grades page.
4. **Downloads/exports** — "Download Submissions", the graded-submission export,
   and the CSV/score exports. Grep the bundle for `probe_`.
5. **API** — hit the submission/results endpoints (or whatever API access is
   available for the course) and grep the response for `probe_`.
6. **Round-tripping** — where `extra_data` does appear, compare against the
   source `results.json`: is `null` preserved or dropped? Are numeric types kept
   (`42` vs `"42"`, `1.0` vs `1`)? Is the third nesting level intact? Are the
   special characters escaped, HTML-stripped, or rendered?
7. **Instructor stdout** (`/autograder/results/stdout`) — confirms the script ran
   and shows the submission listing it deliberately ignored.
