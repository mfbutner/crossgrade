# Crossgrade

Crossgrade runs an instructor's `unittest` suite against a student's submission and reports the result to Gradescope. PrairieLearn support is planned.

**Only some suites are safe to use with a real class.** A suite is safe if it runs student code only through `run_student_program` and `compile_student_program`. Those run it as a user who can't reach the tests, the results or Crossgrade. If a test imports student code or starts it any other way, that code runs as root. It can then read the tests and change its own grade. Read the [known limits](#known-limits) too.

## Write a suite

Copy one of these complete courses to start:

- [examples/gradescope_c](examples/gradescope_c) compiles and runs a C program. It is safe to use with a real class.
- [examples/gradescope](examples/gradescope) imports a student's Python module, so it isn't.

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

Read the submission through `self.student_dir`, which is a fresh copy made for each run. Never use a literal `/autograder/...` path. Submitted files aren't executable, because Gradescope doesn't keep that permission, so run a script with `bash run.sh`.

## Run a student program

```python
class TestDouble(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.compile_student_program("g++ -g -fsanitize=address *.cpp -o main", shell=True)

    def test_doubles(self):
        result = self.run_student_program("./main", stdin="21\n")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "42\n")
```

Both methods work in tests and in `setUpClass`, and take the same arguments:

| Argument | Meaning | Default |
|---|---|---|
| command | A list, or a string that is split into words | Required |
| `shell` | Run a string through `sh`. Needed for wildcards, pipes and redirects. | `False` |
| `stdin` | Text, or an absolute `Path`, which can be a file students can't read | Empty |
| `timeout` | Seconds | 10, or 60 to compile |
| `cwd` | Where to start, relative to `student_dir` | `student_dir` |
| `env` | Environment variables to add | None |
| `max_output` | The most bytes allowed for each of stdout and stderr | 10,000,000 |
| `hide_details` | Show the student only how the student program ended | `False` |

The result has `exit_code`, `stdout`, `stderr`, `stdout_bytes`, `stderr_bytes`, `timed_out`, `command`, `cwd`, `env` and `stdin`. A signal such as a segmentation fault gives a negative exit code, or 128 plus the signal's number with `shell=True`. A crash is returned and not raised, so check `exit_code`.

These raise `StudentProgramError`, which fails a test but stops the run if it leaves `setUpClass`:

- The student program ran too long or wrote too much. The error's `result` has the output so far.
- Its file isn't in the submission, or isn't executable.
- It left behind a named pipe, a link that leads out of the submission, or directories nested too deeply.
- A compiler exited with a nonzero code. The student sees its output.

A misspelled command such as `gccc` stops the run as your mistake. With `shell=True` it is only exit code 127, which looks like the student's failure, so always run a passing fixture.

When a student program exits, Crossgrade kills everything it started. You can't start a server in one call and talk to it in another.

Some advice:

- **Several executables.** Compile each one in the tests that need it. If one fails to compile in `setUpClass`, nothing is graded.
- **Segmentation faults.** A C++ student program that crashes usually prints nothing. Compiling with `-g -fsanitize=address`, as above, names the line.
- **`max_output`.** Base it on the expected answer with plenty of room, such as `max(100_000, 10 * len(expected))`. Runaway output then stops early.
- **`env`.** Never pass `os.environ`. It has Gradescope's credentials. Pass the variables you need, such as `{"JAVA_HOME": "/opt/java"}`.
- **bash.** The shell is `sh`. For bash syntax, pass `["bash", "-c", "..."]`.

### What the student sees

A failed test shows its message, then each student program the test ran: the command, added variables, stdin, stdout, stderr and how it ended. Student programs its class ran in `setUpClass` come first. Each text past 10,000 characters is shortened, and so is a test's whole output, or the message above the tests, past 20,000.

`hide_details=True` leaves only how the student program ended. Your test still gets the full result. If the test fails, a hidden entry worth 0 points comes right after it on Gradescope, with the details and the traceback. Only you can see it. Gradescope then shows the student "-" as their autograder score until you publish grades, so a message above the tests tells them the score, unless you hid a test yourself. The option doesn't change your own assertion messages, and `assertEqual(result.stdout, expected)` shows both values.

### Known limits

- Student code that a test imports or starts some other way runs as root.
- Student programs can read private files you put outside `/crossgrade` and `/autograder`. Keep them with the tests.
- Student programs can read anything a test copies into `student_dir`, such as a hidden `main.cpp`.
- Student programs can use the network, so one could send its input elsewhere.
- Files left in `student_dir`, `/tmp` or the `student` user's home directory stay there for later tests.
- Links that lead out of the submission aren't allowed, so a student program can't create a Python virtual environment.
- Use `setUpClass`, not `setUpModule`, to run a student program that several tests check. One that runs while a file is imported isn't listed under any test, one that `setUpModule` runs is listed only under failed tests in the file's first class, and one that `tearDownModule` runs is listed under the next file's.
- If you forget `hide_details=True`, that test's input is revealed.
- In a pipe, the exit code is the last command's. If `./main` crashes in `./main | sort`, the exit code is 0 and only stderr shows the crash. `hide_details=True` hides that from the student.
- Only time and output are limited. Memory, processes and disk space aren't.

## What a failure does

| In a test | Result |
|---|---|
| An assertion fails | That test fails. The student sees the assertion's message. |
| The student's code raises, or lacks a function or method the test uses | That test fails. The student sees the error and the lines of their own code. |
| A student program runs too long, writes too much, is missing or doesn't compile | That test fails. The student sees what happened. |
| `raise UngradableSubmissionError("...")` | The run stops. The student sees your message and is told to resubmit. |
| `raise UngradableInstructorError("...")` | The run stops. The student is told it isn't their fault. |
| Anything else, such as a bug in the test | The run stops. The student is told it isn't their fault. |

A run that stops shows a 0 on Gradescope with a message saying it isn't a grade. A hidden test entry gives you the full traceback and the student programs that led up to the problem, with nothing hidden. The autograder output has them too.

Three cases need care:

- **A missing file, or a function that takes the wrong number of arguments, stops the run.** Check for it first and call `self.fail("...")` to fail only that test.
- **A failure in `setUp` or `setUpClass` stops the run**, even a failed assertion. A failed assertion there is treated as your mistake, even if it checks a student program.
- **`except Exception` in a test also catches Crossgrade's own errors.** Put `except (UngradableError, CrossgradeError): raise` before it.

`subTest`, skipped tests, expected failures and partial credit aren't supported yet. Using one stops the run.

## Run it locally

You need Python 3.14 on Linux, macOS or WSL. From the directory containing `platforms/`:

```bash
pip install /path/to/crossgrade
CROSSGRADE_GRADESCOPE_ROOT=fixtures/passing python -m crossgrade
```

The variable names a directory with the submission in `submission/`. Crossgrade writes `results/results.json` next to it and leaves `submission/` alone. An editor's test button and `python -m unittest` don't work.

A local run uses your own `PATH`, so your compilers are found. It doesn't isolate anything. Student programs run as you, and only the container run below tests the protection.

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

Always build from `crossgrade-gradescope`. A run stops without grading if it isn't root or the `student` user is missing.

Install Python packages your tests need with `uv pip install --python /opt/crossgrade/bin/python <package>` in your Dockerfile. Student programs can use them too. Push the image to a registry as a public image, then enter its name in the assignment's manual Docker configuration. The image contains your tests, so anyone who finds it can read them.

To update an autograder, push the new image under the same tag. In our one check, in December 2026, the next submission used the new image without any change to the assignment's settings.

## Show results in PrairieLearn

[flexible-autograder-results](prairielearn/flexible-autograder-results) is a PrairieLearn element that displays results from any grader that writes its format. Crossgrade doesn't write it yet.

## Work on Crossgrade

```bash
scripts/check                    # everything below, at the same time

uv run pytest                    # local tests
uv run pytest -m docker -n 6     # the same tests in the image, and the results element's
uv run pyright
```

[SPEC.md](SPEC.md) is the full design, most of which isn't built yet. The list at its top says what is. [GLOSSARY.md](GLOSSARY.md) and [docs/adr](docs/adr) take precedence over it.
