# Crossgrade

Crossgrade runs an instructor's `unittest` suite against a student's submission and reports the result to Gradescope or PrairieLearn. The same tests can run on both.

**Only some suites are safe to use with a real class.** A suite is safe if it runs student code only through `run_student_program` and `compile_student_program`. Those run it as a user who can't reach the tests, the results or Crossgrade. If a test imports student code or starts it any other way, that code runs as root. It can then read the tests and change its own grade. Read the [known limits](#known-limits) too.

## Write a suite

Copy one of these complete courses to start:

- [examples/both_platforms_c](examples/both_platforms_c) is a PrairieLearn question that compiles and runs a C program, and the same assignment on Gradescope. It is safe to use with a real class.
- [examples/gradescope](examples/gradescope) is only for Gradescope. It imports a student's Python module, so it isn't.

```
platforms/
  __init__.py                    names the platforms the course supports
  common/tests/test_*.py         tests for every platform
  gradescope/projections.py      what the assignment is out of
  gradescope/tests/test_*.py     tests that can only run on Gradescope (optional)
  prairielearn/projections.py    how PrairieLearn shows the result (optional)
  prairielearn/tests/test_*.py   tests that can only run on PrairieLearn (optional)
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

`gradescope/projections.py` states the maximum points. It must match the points set on the Gradescope assignment, because Crossgrade can't check that.

```python
PROJECTIONS = gradescope_standard(max_points=100)
```

Read the submission through `self.student_dir`, which is a fresh copy made for each run. Never use a literal `/autograder/...` or `/grade/...` path. Submitted files aren't executable, because the platforms don't keep that permission, so run a script with `bash run.sh`.

## Run a student program

```python
class TestDouble(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.compile_student_program("g++ -g -fsanitize=address *.cpp -o main", shell=True)

    def test_doubles(self):
        result = self.run_student_program("./main", stdin="21\n")
        self.assertEqual(result.exit_code, 0)
        self.assert_output(result, "42")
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

A failed test shows the message you set, if any, and why it failed. Then it shows each student program the test ran: the command, added variables, stdin, stdout, stderr and how it ended. Student programs its class ran in `setUpClass` come first. Each text past 10,000 characters is shortened, and so is a test's whole output, or the message above the tests, past 20,000. On Gradescope, a test with a diff has [its own limits](#diffs).

`hide_details=True` leaves only how the student program ended. Your test still gets the full result. On PrairieLearn, you see the rest on the manual grading page. On Gradescope, if the test fails, or passes but [still shows a diff](#compare-it-yourself), a hidden entry worth 0 points comes right after it, with the details and any traceback. Only you can see it. Gradescope then shows the student "-" as their autograder score until you publish grades, so a message above the tests tells them the score, unless you hid a test yourself. The option doesn't change your own assertion messages, and `assertEqual(result.stdout, expected)` shows both values. Use [`assert_output`](#compare-output) instead, which doesn't.

### Known limits

- Student code that a test imports or starts some other way runs as root.
- Student programs can read private files you put outside `/crossgrade`, `/autograder` and `/grade`. Keep them with the tests.
- Student programs can read anything a test copies into `student_dir`, such as a hidden `main.cpp`.
- Student programs can use the network on Gradescope, so one could send its input elsewhere. On PrairieLearn they can't, unless the question sets `enableNetworking`.
- Files left in `student_dir`, `/tmp` or the `student` user's home directory stay there for later tests.
- Links that lead out of the submission aren't allowed, so a student program can't create a Python virtual environment.
- Use `setUpClass`, not `setUpModule`, to run a student program that several tests check. One that runs while a file is imported isn't listed under any test, one that `setUpModule` runs is listed only under failed tests in the file's first class, and one that `tearDownModule` runs is listed under the next file's.
- If you forget `hide_details=True`, that test's input is revealed.
- In a pipe, the exit code is the last command's. If `./main` crashes in `./main | sort`, the exit code is 0 and only stderr shows the crash. `hide_details=True` hides that from the student.
- Crossgrade limits only time and output, not memory, processes or disk space.

## Compare output

- `self.assert_output(result, expected)` fails the test if the student program's output is wrong.
- `self.add_diff(result, expected)` shows the student how it is wrong, when [you compare it yourself](#compare-it-yourself).

`result` is what `run_student_program` returned, not its `stdout`. It can come from `setUpClass`. A copy, or anything else, stops the run as your mistake.

**Only words are compared.** Output matches if it has the same words in the same order, whatever the spaces, tabs and line breaks between them. `1 2 3` matches the same numbers on three lines, but not `123`. For exact spacing, use `assertEqual(result.stdout, expected)`.

Only stdout is compared. If the exit code matters, check it too:

```python
result = self.run_student_program("./main", stdin="21\n")
self.assert_output(result, "42")
self.assertEqual(result.exit_code, 0)
```

### Compare it yourself

`self.add_diff(result, expected)` only adds the expected output and a [diff](#diffs) to what the student sees. It never fails the test or changes its score, so you can compare however you like and check several inputs for [partial credit](#give-partial-credit). `assert_output` is short for this:

```python
if result.stdout.split() != expected.split():
    self.add_diff(result, expected)
    self.fail("Your program's output doesn't match the expected output.")
```

The student sees the diff if the test ends as failed, which includes a score below 1.0. On a passed test they don't, unless you pass `add_diff_even_if_test_passes=True`. Those diffs count toward the [limits](#diffs) too, so adding many long ones can leave less room for a failed test's. Each student program shows one diff for each test, so adding another for the same `result` replaces it.

The diff always ignores spacing. If your test fails output for its spacing alone, the diff highlights nothing.

If the order doesn't matter, sort both sides first. A diff wouldn't help here, because it would mark lines that are only in a different place:

```python
self.assertEqual(sorted(result.stdout.split()), sorted(expected.split()))
```

If several answers are right, check them all. No single one is what the student should have printed, so this adds no diff either:

```python
words = result.stdout.split()
if not any(words == solution.split() for solution in solutions):
    self.fail(f"Your answer isn't correct. A valid solution is:\n{solutions[0]}")
```

### After a timeout

To compare what a student program printed before it ran out of time, catch `StudentProgramError`. Its `result` is `None` if nothing could be started:

```python
try:
    result = self.run_student_program("./main", timeout=2)
except StudentProgramError as error:
    if error.result is None or not error.result.timed_out:
        raise
    self.cur_test.message = "Your program didn't stop by itself."
    result = error.result
self.assert_output(result, expected)
```

### Hide the answer

To hide the answer, pass `hide_expected=True` to either method. The student still sees their own output, and is told that the expected output is hidden. The diff is hidden too. Running the student program with `hide_details=True` hides all of these. You see what was hidden in the same places as [other hidden details](#what-the-student-sees).

### Diffs

A diff puts the expected output beside the student's and highlights the characters that made it wrong. Spacing, and words that only moved to another line, aren't highlighted. On Gradescope, a test with a diff is sent as HTML, and there are no buttons to move between changes.

**Tell your students that only words are compared.** The diff marks every space and tab with a symbol, so they could think that spacing matters.

Crossgrade computes diffs after all the tests, and they never change a score. Because a student's output can make one slow, their time is limited. Change the limits, in seconds, in `projections.py`:

```python
PROJECTIONS = prairielearn_standard(diff_seconds=2, total_diff_seconds=10)
```

| Limit | Default | What happens when it runs out |
|---|---|---|
| `diff_seconds`, for each diff | 2 | Words it hasn't finished comparing are highlighted whole, and some that only moved may be too. The diff says it is approximate. |
| `total_diff_seconds`, for all of them | 10 | A note replaces each remaining diff. The expected output is still shown. |

This time counts toward PrairieLearn's `timeout` for the whole job, which is 30 seconds by default. The default limits leave about 20 seconds for your tests and for writing the results. If you raise them, raise [`timeout`](#set-up-prairielearn) too. `gradescope_standard` takes the same two arguments.

Their length is limited too, and you can't change these limits. They never affect whether output matches, which `assert_output` decides from all of it.

| Limit | What happens past it |
|---|---|
| 2,000 lines or 200,000 characters of each output, for each diff | The diff keeps everything through the first difference, then as much after it as fits. If there is too much before the difference, the middle of that is left out. |
| 4,000,000 characters, for all of them | A note replaces each remaining diff. The expected output is still shown. This is enough for 10 of the longest diffs. |
| 10,000 characters that differ in a pair of words, counted from the first to the last one | Everything between those two is highlighted, and the diff says it is approximate, however much time is left. |
| 60,000 lines and pieces of lines, for all of them | The diff that reaches the limit is shortened in the same way, and a note replaces the rest. A page shows no more than this. |

Gradescope cuts long output, so its limits are lower. They count characters of HTML, which takes several times more room than the text in it:

| Gradescope limit | What happens past it |
|---|---|
| 90,000 characters for one test, with all its diffs | Diffs that need the most room are shortened in the same way as above. If a test has many, a note replaces the last ones. |
| 30,000 of those for everything except the diffs | The longest texts lose their middle. |
| 40 messages and student programs in a test with a diff | The ones in the middle are left out. |
| 1,000,000 characters for all the diffs in a submission, including those only you see | The diff that reaches the limit is shortened, and a note replaces the rest. |

A diff on Gradescope has room for about 150 lines if they all differ. A shortened diff has a note that says which lines are missing. Its line numbers are those of the whole output.

## Give partial credit

A test can set two values on `self.cur_test`:

- `score` is the fraction of the test's weight that the student earned, from 0.0 to 1.0.
- `message` is plain text for the student. They see it whether or not the test passes, above any failure message, and `hide_details` doesn't hide it.

```python
from crossgrade import CrossgradeTestCase

class TestDouble(CrossgradeTestCase):
    @classmethod
    def setUpClass(cls):
        cls.compile_student_program("g++ -g -fsanitize=address *.cpp -o main", shell=True)

    def test_doubles(self):
        numbers = [0, 1, 21, -4, 1000]
        correct = 0
        for number in numbers:
            result = self.run_student_program("./main", stdin=f"{number}\n", timeout=2)
            expected = str(2 * number)
            if result.stdout.split() != [expected]:
                self.add_diff(result, expected)
            elif result.exit_code == 0:
                correct += 1
            self.cur_test.score = correct / len(numbers)
            self.cur_test.message = f"{correct} of {len(numbers)} numbers were doubled correctly."
```

Set the score after checking the work it is for, because a score that was set stands even if the test fails later. Above, a student program that never stops on the fourth number ends the test, and the student keeps what the first three earned. The student also sees the [expected output](#compare-output) for each number that printed the wrong thing.

| How the test ends | You set a score | You didn't |
|---|---|---|
| It passes | Your score | 1.0 |
| An assertion fails | Your score | 0.0 |
| The student's code raises, runs too long or doesn't compile | Your score | 0.0 |
| A mistake in the test | The run stops without a grade | The run stops without a grade |

A test that earns less than 1.0 is shown as failed, with the student programs it ran, even if nothing raised. So is one that sets 1.0 and then fails an assertion, though it keeps the 1.0.

You can also add to a score, as in `self.cur_test.score += 0.1`. It starts at 0.0, and a rounding error of up to 0.000000001 past either end is accepted. Any other score outside the range, a message that isn't text, or a misspelled name stops the run at that line.

`self.cur_test` is new for each test and lasts from `setUp` to the last cleanup. It can't be used in `setUpClass`. On PrairieLearn a passed test starts closed, so a student has to open it to read the message.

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

On PrairieLearn it shows "Not graded" and doesn't use up an attempt, even if the submission caused it. To make a compile error cost an attempt, compile inside a test instead of in `setUpClass`. The manual grading page and the grading job's output have the full traceback.

Three cases need care:

- **A missing file, or a function that takes the wrong number of arguments, stops the run.** Check for it first and call `self.fail("...")` to fail only that test.
- **A failure in `setUp` or `setUpClass` stops the run**, even a failed assertion. A failed assertion there is treated as your mistake, even if it checks a student program.
- **`except Exception` in a test also catches Crossgrade's own errors.** Put `except (UngradableError, CrossgradeError): raise` before it.

`subTest`, skipped tests and expected failures aren't supported yet. Using one stops the run.

## Run it locally

You need Python 3.14 on Linux, macOS or WSL. From the directory containing `platforms/`:

```bash
pip install /path/to/crossgrade
CROSSGRADE_GRADESCOPE_ROOT=fixtures/passing python -m crossgrade
```

The variable names a directory with the submission in `submission/`. Crossgrade writes `results/results.json` next to it and leaves `submission/` alone. An editor's test button and `python -m unittest` don't work.

For PrairieLearn, run it from the question's `tests` directory. The submission is in `student/`:

```bash
CROSSGRADE_PRAIRIELEARN_ROOT=../fixtures/passing python -m crossgrade
```

If your tests read the question's data, add a `data/data.json` to the fixture. Keep fixtures out of `tests`, because PrairieLearn copies that whole directory for every submission.

A local run uses your own `PATH`, so your compilers are found. It doesn't isolate anything. Student programs run as you, and only a container run tests the protection.

| Variable | Meaning |
|---|---|
| `CROSSGRADE_GRADESCOPE_ROOT` | Used in place of `/autograder`. Also selects Gradescope. |
| `CROSSGRADE_PRAIRIELEARN_ROOT` | Used in place of `/grade`. Also selects PrairieLearn. |
| `CROSSGRADE_SERVER_FILES_COURSE` | Your course's `serverFilesCourse`, for a PrairieLearn fixture that doesn't have its own. |
| `CROSSGRADE_PLATFORM` | The platform, `gradescope` or `prairielearn`. Only needed without a root. |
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

Always build from `crossgrade-gradescope`, or `crossgrade-prairielearn` for PrairieLearn. A run stops without grading if it isn't root or the `student` user is missing.

Install Python packages your tests need with `uv pip install --python /opt/crossgrade/bin/python <package>` in your Dockerfile. Student programs can use them too. Push the image to a registry, then enter its name in the assignment's manual Docker configuration.

The image contains your tests, so anyone who can pull it can read them. To keep it private, use a private Docker Hub repository and [give Gradescope's `gradescopeecs` account access](https://gradescope-autograders.readthedocs.io/en/latest/manual_docker/). Gradescope documents this only for Docker Hub. We have tested only public images.

To update an autograder, push the new image under the same tag. In our one check, in December 2026, the next submission used the new image without any change to the assignment's settings.

## Add the C and C++ tools

The base images have no compilers on PrairieLearn, and Ubuntu 22.04's old ones on Gradescope. `crossgrade-c-tools` adds the same newer tools to either. They cover C and C++ through C23 and C++23.

| Tool | Version |
|---|---|
| gcc, g++ | 16.2 |
| clang, clang++, clang-tidy | 23 |
| make | 4.4.1 |
| CMake | 4.5.2 |
| gdb | Ubuntu's |

```bash
# In this repo. The first time takes 15 to 25 minutes, because it compiles gcc.
docker build --platform linux/amd64 -t crossgrade-c-tools docker/c_tools
```

Then add two lines to your own Dockerfile, as both of [the C example's](examples/both_platforms_c) do:

```dockerfile
COPY --from=crossgrade-c-tools / /
RUN install-c-tools
```

Pass `-std=c++23` for C++23, because g++ and clang++ use an older standard without it. State the standard for C too, because gcc and clang can differ.

To lint a submission, compile it with clang-tidy. A warning then fails the test, and the student sees it:

```python
self.compile_student_program([
    "clang-tidy", "--config={Checks: '-*,bugprone-*', WarningsAsErrors: '*'}",
    "main.c", "--", "-std=c23",
])
```

Some checks flag correct code, so choose them with care and run a passing fixture. Always pass `--config`. Without it, clang-tidy uses a `.clang-tidy` file from the submission, which can turn every check off. A student can still silence a line with a `NOLINT` comment.

## Set up PrairieLearn

One public image serves every question in a course. It has your compilers and never your tests, because PrairieLearn adds each question's own.

```bash
# In this repo
docker build --platform linux/amd64 -t crossgrade-prairielearn -f docker/prairielearn/Dockerfile .

# In examples/both_platforms_c, or a course laid out like it. It needs crossgrade-c-tools too.
docker build --platform linux/amd64 --provenance=false -t ghcr.io/you/your-grader:v1 \
  -f prairielearn.Dockerfile .
```

You don't need to build anything to try the example. Its `info.json` names a public image, `ghcr.io/mfbutner/crossgrade-prairielearn-c-example:v2`.

Then, in your PrairieLearn course:

1. Copy [flexible-autograder-results](prairielearn/flexible-autograder-results) to `elements/`. It shows the results. PrairieLearn's own `pl-external-grader-results` can't.
2. Put `platforms/` in the question's `tests` directory.
3. Add `<flexible-autograder-results></flexible-autograder-results>` to the submission panel in `question.html`.
4. Name the image in `info.json`:

```json
"gradingMethod": "External",
"externalGradingOptions": {"image": "ghcr.io/you/your-grader:v1", "timeout": 120}
```

**Set `timeout` above the worst case.** It is PrairieLearn's limit for the whole job, 30 seconds by default and 600 at most. If it runs out, the student loses the result of every test. Crossgrade's own limits are for each student program, 10 seconds or 60 to compile, and three programs that never stop would use up the default. Lower them with `self.run_student_program("./main", timeout=2)`. [Diffs](#diffs) can take 10 seconds more.

To show points as well as a percentage, add `platforms/prairielearn/projections.py`. This never changes the grade.

```python
from crossgrade import prairielearn_standard

PROJECTIONS = prairielearn_standard(max_points=20)
```

A results file that is too large for PrairieLearn is compressed. If that isn't enough, notes replace the largest [diffs](#diffs) first, and then other output, starting with the test that has the most. Names and scores are never left out. Shrinking the results can take about 10 seconds of the job's time.

### Read the question's data

```python
from crossgrade import PrairieLearnTestCase

class TestSum(PrairieLearnTestCase):
    def test_sum(self):
        result = self.run_student_program(["./main", str(self.data.params["n"])])
        self.assertEqual(result.stdout.strip(), str(self.data.correct_answers["total"]))
```

`self.data` has `params`, `correct_answers`, `submitted_answers`, and `raw` for everything else PrairieLearn sent. `self.server_files_course_dir` is the path of the course's shared files. These tests go in `platforms/prairielearn/tests`, because they can't run anywhere else.

### Share code between questions

Tests and `projections.py` can import from `serverFilesCourse`. With a shared `serverFilesCourse/ours/projections.py`, a question's own `projections.py` is one line:

```python
from ours.projections import PROJECTIONS
```

List what the question uses in `info.json`, because PrairieLearn copies nothing else:

```json
"externalGradingOptions": {"serverFilesCourse": ["ours/"]}
```

A local run sees the whole directory, so it can't tell you that something is missing from that list.

### Use one assignment on both platforms

Keep everything in the PrairieLearn question, as [examples/both_platforms_c](examples/both_platforms_c) does, and build the Gradescope image from the root of the course:

```dockerfile
FROM crossgrade-gradescope
COPY questions/total/tests/platforms /crossgrade/course/platforms
COPY serverFilesCourse/ours /crossgrade/course/ours
```

The last line is only for shared code. If you have a `.dockerignore`, it must allow both directories, as the example's does. After changing a test, rebuild and push the Gradescope image. PrairieLearn needs only a course sync.

### Try it in a local PrairieLearn

Follow [PrairieLearn's instructions](https://docs.prairielearn.com/installing/) for external grading, with the jobs directory at `~/pl_external_jobs`:

```bash
mkdir -p ~/pl_external_jobs
docker run -it --rm -p 3000:3000 \
  -v /path/to/your/course:/course \
  -v ~/pl_external_jobs:/jobs -e HOST_JOBS_DIR="$HOME/pl_external_jobs" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  prairielearn/prairielearn
```

On Windows, run this in WSL. The jobs directory must not be under `/mnt/c`, because Crossgrade can't hide the tests from student programs there. It stops the run and says so. The course itself can be.

A job's directory can be opened only with `sudo` afterward, because Crossgrade locks it.

PrairieLearn tries to pull the image first, and uses the one on your computer if it can't.

## Work on Crossgrade

```bash
scripts/check                    # everything below, at the same time

uv run pytest                    # local tests
uv run pytest -m docker -n 6     # the same tests in the images, and the results element's
uv run pyright
```

[SPEC.md](SPEC.md) is the full design, most of which isn't built yet. The list at its top says what is. [GLOSSARY.md](GLOSSARY.md) and [docs/adr](docs/adr) take precedence over it.
