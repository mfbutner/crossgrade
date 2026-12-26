# Crossgrade

Crossgrade runs an instructor's `unittest` suite against a student's submission and reports the result to Gradescope. PrairieLearn support is planned.

**Don't grade a real class with this version.** Student code that a suite imports or runs has root access in the container, so a submission can read the tests and change its own grade.

## Write a suite

[examples/gradescope](examples/gradescope) is a complete course. Copy it to start.

```
platforms/
  __init__.py                    names the platforms the course supports
  common/tests/test_*.py         tests for every platform
  gradescope/projections.py      what the assignment is out of
  gradescope/tests/test_*.py     tests that can only run on Gradescope (optional)
```

```python
from crossgrade import CrossgradeTestCase, weight

class TestSort(CrossgradeTestCase):
    @weight(0.2)
    def test_empty(self):
        ...

    def test_long(self):
        ...
```

A weight is a fraction of the grade, not a number of points. Tests without one split what is left equally, so `test_long` is worth 0.8. If the weights can't add up to 1.0, the run stops before any test.

`projections.py` states the maximum points. It must match the points set on the Gradescope assignment, because Crossgrade can't check that.

```python
PROJECTIONS = gradescope_standard(max_points=100)
```

Read the submission through `self.student_dir`, which is a fresh copy made for each run. Never use a literal `/autograder/...` path. To import student code, add `student_dir` to `sys.path` yourself.

## What a failure does

| In a test | Result |
|---|---|
| An assertion fails | That test fails. The student sees the assertion's message. |
| The student's code raises, or lacks a function or method the test uses | That test fails. The student sees the error and the lines of their own code. |
| `raise UngradableSubmissionError("...")` | The run stops. The student sees your message and is told to resubmit. |
| `raise UngradableInstructorError("...")` | The run stops. The student is told it isn't their fault. |
| Anything else, such as a bug in the test | The run stops. The student is told it isn't their fault. |

A run that stops shows a 0 on Gradescope with a message saying it isn't a grade. A hidden test entry and the autograder output give you the full traceback.

Three cases need care:

- **A missing file, or a function that takes the wrong number of arguments, stops the run.** Check for it first and call `self.fail("...")` to fail only that test.
- **A failure in `setUp` or `setUpClass` stops the run**, even a failed assertion.
- **`except Exception` in a test also catches Crossgrade's own errors.** Put `except (UngradableError, CrossgradeError): raise` before it.

`subTest`, skipped tests, expected failures and partial credit aren't supported yet. Using one stops the run.

## Run it locally

You need Python 3.14. From the directory containing `platforms/`:

```bash
pip install /path/to/crossgrade
CROSSGRADE_GRADESCOPE_ROOT=fixtures/passing python -m crossgrade
```

The variable names a directory with the submission in `submission/`. Crossgrade writes `results/results.json` next to it and leaves `submission/` alone. An editor's test button and `python -m unittest` don't work.

| Variable | Meaning |
|---|---|
| `CROSSGRADE_GRADESCOPE_ROOT` | Used in place of `/autograder`. Also selects Gradescope. |
| `CROSSGRADE_PLATFORM` | The platform, `gradescope`. Only needed without a root. |
| `CROSSGRADE_TESTS_DIR` | The directory containing `platforms/`. Defaults to the current directory. |

## Build a Gradescope image

```bash
# In this repo
docker build --platform linux/amd64 -t crossgrade-gradescope -f docker/gradescope/Dockerfile .

# In your course
docker build --platform linux/amd64 --provenance=false -t ghcr.io/you/your-autograder:v1 .
docker run --rm \
  -v ./fixtures/passing/submission:/autograder/submission \
  -v ./results:/autograder/results \
  ghcr.io/you/your-autograder:v1 /autograder/run_autograder
```

Install Python packages your tests need with `uv pip install --python /opt/crossgrade/bin/python <package>` in your Dockerfile. Push the image to a registry as a public image, then enter its name in the assignment's manual Docker configuration. The image contains your tests, so anyone who finds it can read them.

To update an autograder, push the new image under the same tag. In our one check, in December 2026, the next submission used the new image without any change to the assignment's settings.

## Work on Crossgrade

```bash
uv run pytest                    # local tests
uv run pytest -m docker -n 6     # the same tests in the image
uv run pyright
```

[SPEC.md](SPEC.md) is the full design, most of which isn't built yet. [GLOSSARY.md](GLOSSARY.md) and [docs/adr](docs/adr) take precedence over it.
