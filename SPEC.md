# Crossgrade Specification

## What is built

Everything else in this document is a design. Update this list in the same commit that builds
something from it.

| Section | Built | Not built |
|---|---|---|
| §3 The course's `platforms/` package | Declaring platforms, `common/tests`, `<platform>/tests`, `projections.py` | A course's own data schemas, sections and platforms |
| §3 `adapters/`, `targets/` | Gradescope, PrairieLearn | Generic |
| §3 The output pipeline | `start`, `sum_weighted`, `denominate`, `add_diffs`, `gradescope_ungradable`, `tell_withheld_total`, `add_hidden_details`, `ProjectionSet`, `Emitter`, the emergency writer, PrairieLearn's size limit, Gradescope's HTML and its size limits | Every other transform, two-phase freezing, `platform_input` on the data model |
| §3 Docker packaging, Local development workflow | The Gradescope and PrairieLearn images, local runs with `CROSSGRADE_GRADESCOPE_ROOT` or `CROSSGRADE_PRAIRIELEARN_ROOT` | A CLI |
| §4 State model | `@weight` on tests, `student_dir`, `self.cur_test` with only `score` and `message`, partial credit, `assert_output`, `add_diff`, showing the expected output, diffs with limits on time and length, and on PrairieLearn `self.data` and `server_files_course_dir` | Every other field of `self.cur_test`, course-defined fields, `self.submission`, `field()` and other decorators, sections, penalties, extra credit, display order, `Omit`, sealed models for a course to extend, `CrossgradePolicy`, `self.submission_history` |
| §5 Reliability requirements | Fault attribution, ungradable runs, what the student is told | `diagnostics.py`, `subTest`, skipped tests, expected failures |
| §6 item 1, the PrairieLearn results element | `flexible-autograder-results`, its examples and an example question, Crossgrade writing its format, including diffs | `hide_details` accepting names |
| §8 Security & isolation | `run_student_program`, `compile_student_program`, the `student` user, `hide_details`, `hide_expected` | Importing student code safely, limits on memory, processes, disk and network |

## 1. Purpose

A Python `unittest`-based harness that runs a test suite and records its results to a structured
JSON file: pass/fail status, scores, and arbitrary author-defined metadata. Test authors write tests
once, using decorators, without branching on where the results end up.

The harness ships two built-in platforms: PrairieLearn for external grading, and Gradescope as a
manual Docker autograder. Each one bundles three things. The adapter says where to find the
submission and where to write results. The output pipeline holds the projections that turn the
internal result model into that platform's model, plus the emitter that turns that model into bytes.
And a ready-made data model (§4) supplies whatever the platform needs to run a suite unmodified. A
third platform, `generic`, covers any deployment that is neither: submission location, results
location, and data model are each configurable rather than assumed. See §3 "Platforms."

**Portability comes from the course's data model, not from the shipped bundles.** A course writes
its own data model, meaning whatever it wants to track about a submission and its tests, plus one
projection chain per platform it targets. Its tests then run unmodified everywhere. A course that
adopts a shipped platform bundle instead gets setup with no ceremony and is tied to that platform,
which is why the bundles carry the platform's name. See §3 "The output pipeline."

Style reference: [gradescope-utils](https://github.com/gradescope/gradescope-utils) decorator
syntax, not necessarily its implementation. See `project_goal.md`.

## 2. Platform facts (verified against docs)

### PrairieLearn (external grading)
- Container is given `/grade` containing `/grade/data/data.json` (params/answers), `/grade/student/`
  (submission), `/grade/tests/`, `/grade/serverFilesCourse/`.
- Must write `/grade/results/results.json`, 1MB or smaller. Past that limit PrairieLearn reports an
  error rather than truncating, so an oversized file yields no grade at all. Staying under it is a
  hard guarantee the emit stage owes, not a quality target; see §6 item 4 for how it is met.
- PrairieLearn's Jobs Page Report keeps everything written under `/grade` however the container
  exits: normal finish, crash, or timeout. This is the only channel that survives the container
  being killed, and it is why diagnostic output goes to a separate file under `/grade/results`
  rather than into `results.json` (§3 `diagnostics.py`, §5).
- Only `score`, a float from 0.0 to 1.0, is contractually required. `gradable` (bool) is
  conventional. PrairieLearn does not enforce the rest of the schema (`message`, `output`, `images`,
  `tests[]`, per-test `points`/`max_points`, and so on); that is just what the *standard*
  `pl-external-grader-results` rendering element happens to read.
- We are not using `pl-external-grader-results`. We will write our own PrairieLearn question element
  to render results, so the JSON structure under and alongside `score`/`gradable` is ours to define.
  That is the design freedom the rest of this spec leans on. The PL output schema can be
  structurally close to the internal result model, or identical to it, instead of a lossy subset.
- Timeout: 30s default, 600s max. Networking off by default (`enableNetworking` to enable).

### Gradescope (manual Docker)
- Image built `FROM gradescope/autograder-base` (or compatible base); no `setup.sh` needed, setup
  lives in the Dockerfile.
- Must provide executable `/autograder/run_autograder`.
- The image can be hosted on GitHub's container registry (`ghcr.io`) if it is public. Verified on
  2026-12-25 with `exploring_ideas/ghcr-pull-probe/`; Gradescope's docs only name Docker Hub.
  Private `ghcr.io` images are untested.
- Submission mounted at `/autograder/submission`.
- Must write `/autograder/results/results.json` conforming to Gradescope's **fixed, enforced
  schema**: top-level
  `score`/`output`/`visibility`/`stdout_visibility`/`execution_time`/`extra_data`; `tests[]` with
  `score`, `max_score`, `status`, `name`, `number`, `tags`, `visibility`, `output`; optional
  `leaderboard[]`.
- This schema *is* enforced by Gradescope's platform. We have no freedom here.
- The `ubuntu-22.04` base image was last updated in November 2023 and has Python 3.10. Gradescope's
  own scripts in it fetch the submission, run `run_autograder` and upload the results. They run with
  `python3` and need packages installed for that 3.10, so our image must not replace it. They check
  for a newer version of themselves on every run. Verified by reading the image.
- Those scripts send stdout and stderr to the same `stdout` file, upload the exit code, and cut any
  `output` longer than 100,000 characters. What Gradescope's servers do with the exit code is
  unknown.
- Each `output` has an `output_format`. A test's defaults to `text`, but the top-level one is read as
  HTML unless it is set, so `<stdio.h>` disappears from it. In HTML, Gradescope keeps tables, inline
  styles, `<pre>` and `<details>`. It removes scripts, event handlers and `<style>` rules. It showed
  all of a 90,477-character table. A test with a score below its maximum is shown in red. Verified on
  2026-12-30 with `exploring_ideas/gs-diff-probe/`.

### Asymmetry this creates
Gradescope is the constrained side: fixed schema, fixed decorator vocabulary it already understands.
PrairieLearn is the flexible side, where only `score` is fixed and everything else is settled
between our own projection and our own future rendering element. So PL's `results.json` is designed
around what our element needs to render, not around Gradescope's schema.

## 3. Architecture

### Directory layout

```
crossgrade/
  errors.py
  decorators.py
  weighting.py
  state.py
  submission.py
  policy.py
  testcase.py
  result.py
  collector.py
  runner.py
  local.py
  isolation.py
  programs.py
  diagnostics.py
  diff/
    compare.py
    engine.py
    model.py
    render.py
    trim.py
  projection/
    transform.py
    models.py
    common.py
  emit.py
  adapters/
    gradescope.py
    prairielearn.py
    generic.py
  targets/
    gradescope.py
    prairielearn.py
    generic.py
  __main__.py
```

*(`targets/` was `serializers/` in earlier revisions. The rename is not cosmetic. What those modules
hold is no longer one function but a platform model, a set of transforms, a `ProjectionSet`, and an
emitter; see "The output pipeline" below. The directory name is settled. What to call the two routes
a course can take through it, adopting a platform bundle or writing a portable model of its own, is
§6 item 11. How these shipped pieces relate to a course's own `platforms/<name>/` modules below,
whether re-exported as defaults, wrapped, or replaced outright, is §6 item 20.)*

### The course's `platforms/` package

A course's grading code lives in a **`platforms/` package**, and its shape is fixed rather than
conventional. `tests_dir` (§3 `__main__.py`) names where to find it.

```
platforms/
  __init__.py            # class Platforms(StrEnum): the declaration
  common/
    data_schemas.py
    sections.py
    projections.py
    tests/
  gradescope/
    data_schemas.py
    sections.py
    projections.py
    emitter.py
    tests/
  prairielearn/
    ...
```

**`platforms/__init__.py` declares a course-owned `StrEnum` naming every platform the course
targets**, and it is required. There is no flat, declaration-free layout.

```python
from crossgrade import GRADESCOPE, PRAIRIELEARN

class Platforms(StrEnum):
    GRADESCOPE = GRADESCOPE
    PRAIRIELEARN = PRAIRIELEARN
    CANVAS = "canvas"
```

The enum has to be course-owned rather than harness-owned, or the whole arrangement falls apart.
Python forbids subclassing an enum that has members, so a harness-shipped enum could not be
extended, and a course adding a platform would have had to call itself `generic` in its own
predicates. The harness ships open string constants instead, and the course closes the set for
itself. That buys typo safety back at the same time: `Platforms.CANVS` is an `AttributeError` where
`"canvs"` was a silent `False` (§4 "The active platform").

**Import is selective.** Only `common/` and the resolved platform's directory are ever imported.
This is load-bearing, not an optimization. A Gradescope-only construct in
`gradescope/projections.py` never executes under PrairieLearn, so it cannot fail at import time, and
the platform-data mixin check below is left guarding misfiled code rather than the ordinary case.

**Startup order and its two checks.** Importing `platforms` runs `__init__.py` without pulling in
any subpackage, so the declaration is always available before anything else is read:

1. Import `platforms/__init__.py`.
2. Resolve the platform (§3 `__main__.py`).
3. Resolved platform not in the declared set → **error**, naming both. A course declaring only
   Gradescope, run under PrairieLearn, fails with *this course declares support for: gradescope*,
   which is a far better outcome than grading against `common/` alone.
4. Any subdirectory of `platforms/` not in the declared set ∪ `{common}` → **error**, naming the
   offender and the declared set. This is why the check exists. A misspelled `gradscope/` is
   otherwise never imported, nothing raises an error anywhere, and those tests never run.
5. Load `PROJECTIONS` from `<platform>/projections.py`. This comes before any test is imported, so
   that the ungradable chain is available for every later failure (§5).
6. Create the working copy (§8), then import the tests in `common/`, then those in `<platform>/`.

**The two checks are asymmetric, and that is intended.** A directory with no matching declaration is
an error. A *declared* platform with no directory is fine, and means everything for that platform
lives in `common/`. Gradescope is the exception, because its `projections.py` is required (below).
Guarding the first without forbidding the second keeps the check useful rather than strict for its
own sake.

**On PrairieLearn, course code can also import from `serverFilesCourse`**, as a question's
`server.py` can. The harness adds it to the end of Python's import path, so that a shared file can't
replace the question's own module, a standard library module or the harness. A question that wants a
shared projection chain imports it in its own `projections.py`. A local run finds the directory in
the fixture, or else through `CROSSGRADE_SERVER_FILES_COURSE`.

**What each directory holds.** `common/` carries the data models, sections, projections and tests
shared by every platform; `<platform>/` carries that platform's own, plus its emitter. There is no
`common/emitter.py`. An emitter writes one platform's specific results.json shape, so a
platform-neutral one would have nothing to do. The three merge rules are stated where each mechanism
is: submission models by the leaf rule (`submission.py` below), projections by ordinary
import-and-extend (`common/projections.py` exports a function that builds the shared chain prefix
for a given model, §3 `projection/transform.py`), and sections by name (§4 "What a test is worth").

**`platforms/gradescope/projections.py` is required, and must define `PROJECTIONS`, a
`ProjectionSet`.** A missing file or name is an error. The usual content is one line,
`PROJECTIONS = gradescope_standard(max_points=100)`. A constant holding only the maximum points was
rejected, because it would be replaced the moment a course wrote its own chain. An environment
variable was rejected because it puts a grading setting in deployment configuration. On
PrairieLearn the file is optional, because nothing in it affects the grade. Without it the harness
uses `prairielearn_standard()`.

**A test belongs in a platform directory only if it cannot run at all elsewhere**, not if it only
*reports* differently. Feedback that varies by platform belongs in the projection stage, which
already branches per target ("The output pipeline" below). Put the other way, platform directories
are for tests that need a capability the other platforms lack (`submission_history`,
`data["submitted_answers"]`, `serverFilesCourse`), and those tests are structurally different from
their siblings rather than near-copies of them. This rule keeps the layout from inviting copy-paste
drift, the one real hazard a per-platform tree creates; catching that drift mechanically when it
happens anyway is §6 item 21.

### Core modules

**`decorators.py`** holds `field(name, model=None)`, the single decorator factory (see §4). It is
method-scope only: it records a default on the test method at class-definition time, and
`CrossgradeTestCase` replays that default onto `self.cur_test` by `setattr` when the test starts.
One path for every field, with no dot/bracket split to route between. The optional `model` is the
`TestCaseResult` subclass that `name` must be a declared dataclass field of, validated at import
time against `dataclasses.fields()` so a decorator can never name a field its model doesn't have (§4
"Keeping the two representations honest"). The module also defines `FieldDecorator[V]`, the
`Protocol` a declaration site annotates with to give a decorator its value type. `field()` cannot
derive that type, since no static construct indexes a class by field name to yield that field's
type, and an un-annotated decorator degrades to `Any` by design. It ships a pre-built `field()`
instance for each harness-level field that takes one: `name`, `display_order`, `weight`, and
`status`. `score` and `message` have none, both being dynamic-only. Course authors and platforms mint
their own the same way for anything else.

**`errors.py`** holds the harness's two exception roots, and they are unrelated to each other by
design. `CrossgradeError(Exception)` is the base class of every error the harness itself raises: the
pool-arithmetic violations (§4 "What a test is worth"), two registered `CrossgradePolicy` or
submission-model subclasses, an undecorated submission-model subclass, `@extra_credit` on the
PrairieLearn platform, `@weight` above `1.0`, assignment to the resolved `weight`, and a `score`
outside `[0.0, 1.0]`. **Assigning an undeclared attribute to a model is pointedly *not* one of
them.** That raises a plain `AttributeError`, the same exception `__slots__` raises for the same
mistake, so a blanket `except CrossgradeError` in a test body cannot swallow a typo (§4 "Sealed
models"). An arbitrary exception from a course-written transform is not a `CrossgradeError` either.
It is whatever the transform raised, recorded as `UngradableReason(phase="projection")`; see §5.
`UngradableError(Exception)` is not an error the harness raises but a signal an *instructor* raises,
to declare that a run cannot produce a grade. It is a base class with two subclasses to raise, each
stating whose fault it is: `UngradableSubmissionError` for a submission that cannot be graded, such
as one that does not compile, and `UngradableInstructorError` for broken grading code or a broken
environment (§5 "Attributing an exception"). Raising the bare base is discouraged, and is treated as
an instructor fault. They share no base because they are different kinds of thing. One reports a
defect, the other requests an outcome, and nothing in the harness ever needs to catch both as one
category. Author-facing code catches both by name when it catches broadly; see §5. Both are ordinary
`Exception` subclasses with no construction-time side effects and no special catch semantics; a
course that catches one has caught it (§5 "Attributing an exception").

**`weighting.py`** holds the decorators that determine what a test is *worth*, and the resolution
that turns them into numbers: `@weight(f)`, `@penalty(f)`, `@extra_credit(f)`, `@section(s)`, the
`Section` class, and the `MAIN` sentinel (§4 "What a test is worth: `@weight`, sections, and the
regular-credit pool"). Only `@weight` is a `field()` instance. The other three are not, for two
different reasons. `@penalty` and `@extra_credit` do more than seed a `self.cur_test` field: they
place a test *outside* the regular-credit pool and invert or zero its computed default. `@section`
is excluded on a mechanical ground instead. `field()` is method-scope only (`decorators.py` above),
and `@section` must apply at class scope too.

**Section membership is still a per-test value, recorded on the result.** An earlier revision of
this line said it was "not a per-test value," which was wrong and misleading. The projections that
aggregate per section and order `tests[]` by section (§3 "The output pipeline", §4 "Test display
order") both read it straight off `TestCaseResult.section`. What is true is only that it is not
*declared* per-test: an author may write the decorator on the class and have every test in it
inherit the membership. Resolution follows one order, method decorator beating class decorator
beating `MAIN`, and happens in the discovery pass below alongside weight resolution. The resolved
value is written onto each `TestCaseResult` like any other field.

This module also owns the discovery-time resolution pass. It walks every collected test, assigns
each one its effective weight (declared, or an equal share of its scope's remainder) and its
resolved section, and raises on any of the pool violations §4 enumerates, all before the first test
runs. Every platform-shipped bracket-side field gets a decorator of its own: Gradescope's `tags` and
`visibility` decorators live in `targets/gradescope.py` next to the `TypedDict` that declares them
(§4 "Platform-shipped fields get decorators too"). A course's own custom fields may have one if the
course wants the sugar, and work fine without. Submission-level fields are declared differently, as
dataclass fields on a `RequiredSubmissionFields` subclass belonging to a platform or a course, see
`submission.py` and §4; `field()` never applies to that scope.

**`state.py`** holds three things: `TestData[TI: TestCaseResult = TestCaseResult]`, the mixin that
types `self.cur_test` to a suite's own per-test model (§4 "Typing `self.cur_test`"); `Sealed`, the
base that refuses an undeclared attribute at the write (§4 "Sealed models"); and the redeclaration
guard `TestCaseResult` and `RequiredSubmissionFields` share (§4 "The redeclaration guard"). **There
is no wrapper object here any more.** `self.cur_test` is a plain mutable dataclass instance, fresh
per test, and `self.submission` is a plain mutable dataclass instance shared across the run. Both
take ordinary attribute access, checked for name and type by any type checker with no custom
machinery. The `Grading[F]` hybrid this module used to hold, with attribute access for core fields
and bracket access for a `TypedDict`-typed open vocabulary, is gone, along with `GradingFields`, the
`GradingData[F]` mixin's `TypedDict` bound, and the edit-distance runtime backstop; §4 "Everything
is a dataclass field" has the reasoning and §7 item 27 records the change. (`Omit`/`Omittable[X]`
used to live here and no longer do. "Leave this key out of the output" is a statement about the
*emitted model*, which an emitter's `reshape` produces, so the vocabulary belongs to the emit stage;
see `emit.py` and §4 "Omitting a field".)

**`submission.py`** holds `RequiredSubmissionFields`, the core's own dataclass base. It imposes one
field, `message: str | None = None`, the run's single piece of top-level feedback. It survives the
removal of its per-test counterpart (§7 item 20) because it has a named job in the harness's own
machinery. §5 requires an ungradable run to tell the student what happened and what to do next, and
that message needs a platform-independent home the ungradable projection can write into. Every
target has somewhere to put it. Nothing else is imposed. Every field on every class in this
hierarchy must carry a default, and every class must be `@dataclass(kw_only=True)`. The default is
what allows zero-arg instantiation, and `kw_only` stops reverse-MRO field ordering across a diamond
from mattering (§4 "Declaring a per-test model"). The class is **mutable**: a test body writes to it
for the whole run, and `collector.py` freezes it at the end (§3 "Immutability"). `__init_subclass__`
carries the redeclaration guard `TestCaseResult` also carries (§4 "The redeclaration guard"), and
registers course-authored subclasses into a module-level registry. Platform-owned ones opt out with
a `register=False` class-creation kwarg. That registry is how the harness finds the single
course-defined submission model at discovery time, using the same import-time harvesting moment it
uses elsewhere (see §4).

**The registry resolves to the single registered *leaf***, the one registered class that no other
registered class inherits from. The rule used to be "exactly one registered class," which the
`platforms/` layout breaks: `common/data_schemas.py` declares the course's shared submission model
and `<platform>/data_schemas.py` declares a subclass adding that platform's own fields, so under
selective import two are registered and both are legitimate. Requiring the platform's class to
inherit the common one turns that pair into a chain rather than a conflict, and taking the leaf
resolves it with no special case for the course that has no platform-specific submission model,
where common's class *is* the leaf. Two registered classes that are true siblings, neither
inheriting from the other, remain a startup error naming both. That is the case the original rule
was written for, and the only case it was ever right about.

**The per-platform "required fields" tier is gone.** Gradescope's and PrairieLearn's subclasses used
to impose `score`, because the output stage folded the run's total into it. Nothing folds into a
course's data model any more. A projection computes the total and writes it into the *platform*
model (see "The output pipeline" below), which the course never declares. What each platform still
ships is a convenience model, such as `GradescopeSubmissionData` with `leaderboard`, `visibility`,
and the rest, which a course may extend, ignore, or replace outright.

**`policy.py`** holds `CrossgradePolicy`, the run-scoped config singleton for harness behavior. **It
now holds no settings at all.** The four numeric bounds (`score_floor`, `score_ceiling`,
`extra_credit_ceiling`, `penalty_floor`) moved out into arguments of the `clamp_*` transforms that
apply them, and `grading_typo_check` was deleted outright when the models became sealed (§4 "Sealed
models", "Run-scoped behavior config: `CrossgradePolicy`"). Whether an empty singleton still earns a
module of its own is §6 item 13, and the answer is now close to no. It is a plain class, not a
`unittest.TestCase` subclass and not part of any `TestCase`'s MRO, so unittest discovery never
collects it. It registers the way `submission.py`'s submission model hierarchy does:
`__init_subclass__` records course-authored subclasses into a module-level registry, and discovery
validates that at most one exists, falling back to `CrossgradePolicy` itself if none does. There is
no per-platform tier, because nothing here is platform-mandated. `__main__.py` resolves it at the
same discovery-time moment it resolves the submission model, before any test runs.

**`testcase.py`** holds `CrossgradeTestCase(unittest.TestCase)`, which is non-generic on purpose.
Every type parameter a course might want to vary lives on a separate mixin, `SubmissionData[Sub]` or
`TestData[TI]`, rather than on this class, so `CrossgradeTestCase` can appear in any combination of
bases without committing anybody's parameter. See §4 "The four axes of a `TestCase`". It lazily
attaches `self.cur_test` to each test instance: a fresh instance of the suite's per-test model,
seeded from the running method's decorators. `self.submission` and `self.test_results` are shared
rather than per-test state, so they are attached as class attributes on `CrossgradeTestCase` itself,
submission once for the whole run and `test_results` grown per-class by `collector.py`. That way
`self.submission` and `cls.submission` resolve to the same object inside a test and inside
`tearDownClass`, as do `self.test_results` and `cls.test_results`, with no separate access mechanism
(see §4). The filesystem paths a test may use are attached the same way and for the same reason, one
value for the whole run and identical in both places: `student_dir`, plus `server_files_course_dir`
on the `PrairieLearnPlatformData` mixin. See §4 "Filesystem paths a test may use". `self.submission`
itself is populated once, by instantiating the submission model with zero arguments, after discovery
resolves the single registered leaf (§3 `submission.py`) or falls back to the active platform's own
default submission model. Every test gets it for free, with no per-class opt-in (see §4).
`__main__.py` owns both that population and the platform resolution it depends on, at discovery
time, before any test runs.

**`subTest()` is overridden to raise a `CrossgradeError`**, which halts the run and says that
subtests aren't supported yet. The plan is to support them (§7 item 9).

**Running a harness suite under a bare `python -m unittest` is not supported**, and that is what an
editor's native test integration invokes. Nothing resolves a platform, so `self.submission` is never
attached. `CrossgradeTestCase` detects that state and fails with a message naming
`python -m crossgrade` and pointing at the debugging setup guide (§3 "Local development workflow"),
rather than letting an `AttributeError` surface from whichever test happened to touch
`self.submission` first. Editor integration was considered and dropped: supporting it required
making resolution lazy *and* making result collection runner-independent, two mechanisms whose only
purpose was per-test gutter debugging, which a launch configuration covers well enough without them.

Statically typing `self.submission` to a course's specific submission model is a separate, opt-in
step via the `SubmissionData[Sub]` mixin, and typing `self.cur_test` to a suite's own per-test model
is the same kind of step via `TestData[TI]` (§4 "The four axes of a `TestCase`"). Neither mixin is
required to run, and neither is declared here. `class_display_order: float | None = None` is
declared here too, the class-scoped tier of the display sort, read by `collector.py` when it orders
`tests[]` (§4 "Test display order"). `None` means "unset" and is pointedly not `0.0`, which is a
real value an author may choose. It is the *only* config attribute declared here.
`CrossgradeTestCase.__init_subclass__` rejects `grading_typo_check`, `score_floor`, `score_ceiling`,
`extra_credit_ceiling`, and `penalty_floor` appearing on a `TestCase` subclass, with a message
naming the class, the attribute, and where the setting actually lives: for the four bounds, the
corresponding `clamp_*` transform's argument (§3 "The output pipeline"); for `grading_typo_check`,
that it no longer exists anywhere (§7 item 30). Setting any of them here used to be accepted and
quietly meaningless in a multi-class suite, and turning that failure into an import-time error is
the whole point of the check. All five keep their entry after leaving `CrossgradePolicy`, because
they are still what an author writes from habit or from an older draft.

**`result.py`** holds the platform-neutral dataclasses that feed the projection stage:
- `TestCaseResult(name, score, message, weight, section, status, diffs, display_order,
  definition_index, failure, ...)` is **the same object `self.cur_test` was**, not a copy of it. A
  test writes to its own `TestCaseResult` instance for the whole test, and `collector.py` freezes
  and records that instance when the test finishes. A platform or a course extends it by subclassing
  (§4 "Declaring a per-test model"). `weighting.py` resolves `weight` and `section` at discovery and
  writes them on before the test runs; `weight` is read-only at test time. A test can't set `diffs`.
  They come from the comparisons it made (§4 "Diffing student output"). `failure` is the structured
  failure record, holding assertion message, exception type, and traceback. `message` is separate
  from it: a note from the test's author, shown whether or not the test failed.
- `RunResult(tests, execution_time, gradable, submission, ungradable_reason, ...)` is the collected
  `tests[]` plus the course's own submission record. **It carries no `total_score`.** Totalling is a
  projection now (§7 item 21), so nothing between the collector and the projection stage holds a
  number the course could disagree with.
- `UngradableReason(fault, fault_declared, phase, where, error_type, message, traceback, tests_not_run)`
  is the record of a run that halted (§5). `fault` is `"submission"`, `"instructor"` or `"harness"`.
  `fault_declared` is true when an instructor stated the fault by raising one of the
  `UngradableError` subclasses, and false when the harness inferred it, which decides how firmly the
  student-facing message is worded. `RunResult.ungradable_reason` is `None` for a run that
  completed, which gives one answer to "did this run finish" rather than leaving every reader to
  infer it from `gradable`, a field Gradescope's schema doesn't have, or from `len(tests)`, which a
  `tearDownClass` failure defeats (see §7 item 19).

**`RunResult.tests` holds results in execution order, always.** `tests` is the order `unittest` ran
things in. Execution order is stored because it is the more informative of the two: display order
can be derived from it, and it cannot be derived from display order. For the shared-state bugs that
make ordering matter at all, execution order is also the only useful one. It makes a partial
`tests[]` self-explanatory too, since the last entry is the last test that completed. Reordering for
display is `order_tests()`, a transform in the projection stage (§4 "Test display order");
`RunResult` has no `tests_in_display_order()` method and no sorting behavior of its own. An earlier
revision put the sort here as a derived view, reasoning that every key it reads is already a field
on `TestCaseResult`. That was true and beside the point once a projection stage existed, because a
sort *is* a model-to-model transformation, and putting it on the model made it a step a target could
forget to call.

**`result.py` also owns `freeze()`**, the two-phase immutability helper described under "The output
pipeline" below. It lives here because these are the types it freezes.

**`collector.py`** is a `unittest.TestResult` subclass and nothing more than a collector. After each
test it takes the finished instance's `self.cur_test`, already merged from decorator defaults plus
any dynamic overrides, freezes it, records it into `tests[]`, and appends it to the owning class's
`cls.test_results`. That second list is grouped by class, and unittest runs every test in a class
before that class's `tearDownClass`, so the list is always complete by the time `tearDownClass` sees
it (see §4). After the whole run it reads the shared `self.submission` once, assembles `RunResult`,
and freezes the whole thing before handing it to the projection stage. It records into `tests[]` in
execution order and does **not** sort. It owns one computation, each test's `score` fallback: `1.0`
on pass and `0.0` on fail for a weighted test, `0.0` on pass and `1.0` on fail for a `@penalty`
test, `1.0` on pass and `0.0` on fail for an `@extra_credit` test (see §4 "Totalling the score").
That is a per-test default with nowhere else to live, since the value it substitutes for is one a
test body could have set.

**Everything else it used to compute is now a transform.** `total_score`, with its weighted sum,
pool caps, and clamps, was the only aggregate here, and it was in the wrong place twice over. It is
a model-to-model computation, and as a fixed step in the collector it could not express "the author
already set this, use theirs," which a pure derived view could not express either (§7 item 21).
Sorting was in the wrong place for the same reason. What remains is bundling what the run produced,
which is what the name says.

**The collector also determines an `UngradableReason`'s `phase` and `where`, entirely from the shape
of what `addError` hands it.** No instrumentation of `unittest`'s lifecycle is required, and none is
done (§7 item 19). A class- or module-scoped hook failure arrives as a `_ErrorHolder` whose id
already names both the hook and its location: `setUpClass (course.test_sort.TestSort)`,
`setUpModule (course.test_sort)`, and the `tearDown` equivalents. A test-module import failure
arrives as a `_FailedTest`, **which the collector must recognize explicitly**, because `unittest`'s
loader swallows the `ImportError` and substitutes a placeholder that errors just like an ordinary
test would. §5 requires a failed import to halt the run as ungradable, and the origin rule currently
reaches that answer only by accident, since the `ImportError`'s frames are in the loader rather than
the working copy. Recognizing the placeholder is what makes the rule hold as stated rather than by
luck, and the failure it prevents is one broken import becoming a single failed test while the other
thirty-nine get graded, which is what §5 exists to stop. Anything else arriving at `addError` is a
real `TestCase` and takes the phase `test`. `where` stores `unittest`'s own id verbatim, and `phase`
is derived from it by prefix match with an `unknown` fallback, so a change to those private id
formats costs a label and never the underlying record.

Being a `TestResult` subclass, the collector is installed by whoever constructs the runner. That is
always `runner.py`, since `__main__.py` drives every harness run (see `testcase.py` above on why
bare `python -m unittest` is unsupported). No mechanism is needed to make collection independent of
the runner.

**`runner.py`** is a `unittest.TextTestRunner` subclass. It wraps the whole run in try/except so a
crash still yields a valid `RunResult` with `gradable=False` instead of no output. `--no-catch` and
`CROSSGRADE_DEBUG=1` disable that catch and re-raise instead (§3 "Local development workflow"), a
knowing, local-only violation of §5's never-exit-without-results.json rule, since a swallowed
exception is invisible to a debugger's break-on-uncaught. **This flag must never take effect in a
deployed container.** The entrypoints don't pass it, and it is ignored outright unless a root
override (below) is in effect. A real deployment roots at `/autograder` or `/grade` with no
override, so the escape hatch is unreachable there no matter what environment a student's submission
somehow influences.

**`local.py`** builds a fixture root, runs the real platform against it, and reports where
everything landed. It is development-only and never invoked by a deployed entrypoint. Whether it
takes the form of a dedicated `crossgrade local` CLI, flags on `python -m crossgrade`, or something
thinner is §6 item 6. The module is listed here for the capability, not as a commitment to a set of
commands. See §3 "Local development workflow."

**`diagnostics.py`** writes the run's instructor-facing diagnostic log, **incrementally**, to a
separate file under the adapter's results directory. It never goes into `results.json`. It exists
for one failure the rest of the machinery cannot reach: a container killed by the platform's timeout
dies on SIGKILL, so `runner.py`'s catch never runs, the emergency writer never runs, and nothing at
all is recorded (§5). PrairieLearn keeps every file written under `/grade` in its Jobs Page Report
no matter how the container exits (§2), so a file flushed as the run proceeds is the only artifact
that survives being killed, and its last entry names the test that was in flight when the kill
landed. It records per-test timing including diff time, every diff that hit its `Diff_Timeout` and
is therefore approximate, what `diff/trim.py` removed and why, what the §6 item 4 ladder dropped to
fit the payload, and whether compression fired. It is not student-facing, and it is not subject to
the 1MB rule, which governs `results.json` alone. It is still written with a size cap, since nothing
else bounds it. On Gradescope the same content goes to **stdout** rather than to a second file,
since the platform captures stdout independently of results.json; that is the channel §3 `targets/`
already uses for the ungradable traceback.

Folding this into `results.json` instead was considered and rejected on PrairieLearn's own advice.
It would mean rewriting that file as the run proceeds, opening with `gradable: false` so a kill
mid-run cannot be mistaken for a valid submission, flipping it to `true` at the end, and keeping the
file under 1MB **at every intermediate moment**. That is three invariants to hold correct under a
process that can die between any two writes, all to avoid one extra file.

**`diff/`** holds everything about comparing expected output to a student's, split so that the parts
with different reasons to change stay separable. `compare.py` decides whether two outputs match by
their words, and keeps the part of each that a diff needs (§4 "Diffing student output"). `engine.py`
wraps `diff-match-patch`: the two-stage pipeline of line alignment via
`diff_linesToChars`/`diff_main`/`diff_charsToLines` followed by character-level `diff_main` within
each changed line pair, `diff_cleanupSemantic` on every diff produced, one deadline shared by all of
those calls, and the check that marks a diff approximate when the deadline passed. `model.py` holds
the platform-neutral diff result the engine produces and `result.py` carries. `render.py` turns that
model into HTML with visible whitespace glyphs and unchanged runs that collapse with `<details>`,
and the Gradescope emitter uses it. It has no prev/next buttons, because Gradescope removes scripts;
the PrairieLearn element renders the same model itself and does not call it. `trim.py` would own
collapsing runaway output, which isn't planned yet.

**`isolation.py`** runs a command as a subprocess under the unprivileged `student` user. Tests reach
it through two class methods on `CrossgradeTestCase`, `run_student_program` and
`compile_student_program`. Both return a `ProgramResult` that retains the command, working
directory, environment, stdin, exit code, stdout, stderr and whether it timed out, or raise a
`StudentProgramError` that carries one. This is what the harness *offers* for running untrusted code
behind a filesystem boundary. Instructor tests opt into it, nothing enforces its use, and its
semantics are identical with or without the privilege drop, so local and deployed test code match.
See §8.

**`programs.py`** connects those methods to `isolation.py`. It records what each test ran, and what
its class ran in `setUpClass`, as shortened `ProgramRun`s on the test's `TestCaseResult` (§8 "What
the student sees").

### `adapters/`

Every path each platform adapter uses sits under a single root:
`/autograder/{submission,results,submission_metadata.json}` on one side,
`/grade/{student,data,tests,serverFilesCourse,results}` on the other. So both take a `root`
constructor parameter defaulting to that platform's fixed path, with a `from_env()` wrapper reading
`CROSSGRADE_GRADESCOPE_ROOT` or `CROSSGRADE_PRAIRIELEARN_ROOT`, the same constructor-plus-`from_env()` shape
`GenericAdapter` already has. That is the whole mechanism behind local development (§3 "Local
development workflow") and behind the harness's own tests, which construct adapters against a
`tmp_path` directly. It does not reopen "Gradescope's and PrairieLearn's platforms are fixed" (§3
"Platforms"). The *relative* structure, the schemas, and the field names stay as the platforms
dictate. Only where the tree is rooted moves, and only when something tells it to.

- **`gradescope.py`** locates `<root>/submission`, `<root>/results`, and
  `<root>/submission_metadata.json` (§4 "Platform-provided input data"); `root` defaults to
  `/autograder`.
- **`prairielearn.py`** locates `<root>/student`, `<root>/data/data.json`, `<root>/results`, and
  `<root>/serverFilesCourse` (§4 "Filesystem paths a test may use"); `root` defaults to `/grade`.

**Each adapter also names where `diagnostics.py` writes**, for the same reason it names everything
else. The location is platform knowledge, and the diagnostic log has to be openable before the first
test runs. PrairieLearn's is a file beside `results.json` under `<root>/results`, which the Jobs
Page Report keeps however the container exits (§2). Gradescope has no equivalent retained-file
channel, so its adapter sends the same stream to **stdout**, which the platform captures regardless.

What an adapter locates is the submission directory **the platform provided**, which is not the
directory tests see. The harness copies it into a working copy and exposes only that as
`student_dir` (§8, §4 "Filesystem paths a test may use"). The platform's own directory stays an
adapter-internal detail and is never handed to test code.
- **`generic.py`** holds `GenericAdapter(submission_dir, results_path)`, a plain dataclass, and the
  real place to configure a deployment that is neither Gradescope nor PrairieLearn.
  `GenericAdapter.from_env()` reads `CROSSGRADE_SUBMISSION_DIR` and `CROSSGRADE_RESULTS_PATH` and
  constructs one, for the common container-entrypoint case. Anyone embedding the harness as a
  library instead of running `python -m crossgrade` can construct `GenericAdapter` directly and skip
  the environment entirely (see §3 "Platforms").

**Each adapter also owns the emergency writer**, the last-resort path for the failures the ordinary
machinery cannot report on: an emitter or ungradable chain that raises, or a `PROJECTIONS` that
won't load (§5). It lives here rather than in `emit.py` because it must share no code with the thing
that just broke. The adapter is also the right home because it is already resolved by the time any
stage runs, which is the scope of §5's never-exit-without-results.json guarantee, and because it
already knows its platform's minimal shape, `{"gradable": false, ...}` on PrairieLearn and
`{"score": 0, ...}` on Gradescope. On Gradescope the minimal shape also has one hidden test entry,
worth 0 points, holding the error type, message, location and full traceback, so the instructor can
read them on the submission page. It serializes **only the `UngradableReason`**, never the
`RunResult`. The reason record holds only `str`, `bool` and `list[str]` values and safe to
`json.dumps`, while re-serializing `tests[]` means re-entering the code that failed, quite possibly
on the same unserializable value. There are two tiers, because even this can fail; a broken
`__str__` on an exception argument takes it down. So the writer is itself wrapped, with a fixed
constant blob behind it.

### The output pipeline

A run has **four stages**, and each one has a single kind of job:

| # | Stage | In → out | Owner |
|---|---|---|---|
| 1 | **run** | test suite → `self.cur_test`/`self.submission` state | `runner.py`, the course's tests |
| 2 | **collect** | that state → a frozen `RunResult` | `collector.py` |
| 3 | **project** | `RunResult` → the target's `DataModel` | `projection/`, `targets/` |
| 4 | **emit** | that model → the platform's wire shape → `bytes` that fit its budget | `emit.py` |

**Stage 3 is closed under `DataModel` after its first step.** `start(Model)` turns the `RunResult`
into a model. Every transform after it takes a model and returns a model, and the crossing into a
platform's wire vocabulary happens once, in stage 4's `reshape` (§7 item 29). An earlier revision
ended each chain with a `to_gradescope()` transform, which put that crossing inside the projection
stage and made the last step of every chain a different kind of step from all the others.

An earlier revision had one `serializer` function spanning stages 3 and 4 and part of 2. That
bundling is what this split undoes: aggregation, unit conversion, ordering, platform mapping,
encoding, and size reduction are six jobs with six different reasons to change, and a course that
wants to alter one of them should not have to reimplement the other five.

**The pipeline is linear.** Nothing rewinds to an earlier stage. Stage 4 is the only one with a
loop, and it is internal: emit's contract is "produce bytes that fit," so if the first encoding is
too large it reduces and re-encodes *itself*, never re-running a projection. Having the fit check
drive re-projection was considered and rejected. It would re-run the expensive transforms, diff
assembly and aggregation, to change a decision only the encoder makes, and it would make the
pipeline's shape depend on the size of its own output.

#### Why the data model comes first

The submission and per-test models a course declares are **the data that course wants to track**,
not a mirror of some platform's `results.json`. Everything else in this section follows from that.
Treating them as wire mirrors was a mistake with a specific cost: once the fields are named after
one platform's schema, the suite is tied to that platform, which defeats the harness's stated goal
of tests that run anywhere (§1).

So the relationship is **one data model → one projection chain per platform**, not one schema per
platform. A course names the things it cares about (`style_bonus`, `leaderboard`, `partial_reason`),
writes a chain for each platform it deploys to, and its tests never mention a platform.

**A projection that has no mapping for one of the course's fields drops it, silently and
correctly.** This looks like it contradicts the fail-loud principle everywhere else in this design,
and does not, because of *who declared the intent*. A harness-level field a platform cannot
represent is a startup error, as with `@extra_credit` on PrairieLearn, where the harness promised
something the platform cannot deliver. A field of the course's own, in a chain the course itself
wrote, is different: omitting the mapping **is** the declaration. A course that puts leaderboard
data in its model and targets both platforms wants its PrairieLearn chain to drop it, and having to
say so twice would be noise.

#### `projection/transform.py`: `Chain[A, B]`

```python
class Chain[A, B]:
    def __call__(self, value: A) -> B: ...
    def __or__[C](self, other: Callable[[B], C]) -> Chain[A, C]: ...
```

A **transform** is any callable that takes a model and returns one. A parameterized transform is a
small class whose `__call__` is generic:

```python
class denominate:
    def __init__(self, max_points: float) -> None: ...
    def __call__[T: PointsModel](self, model: T) -> T: ...
```

**The type parameter belongs on `__call__`, not on the class or factory.** An earlier revision had
factories returning `Transform[T, T]`. Pyright cannot solve `T` when `denominate(100)` is created on
its own, so it inferred `Unknown` for the chain and accepted a mismatched one with 0 errors. With a
generic `__call__`, `T` is solved from the previous step's output. Verified with pyright 1.1.411:
the mismatch is rejected and a course's own subclass survives the chain. Writing the model at every
step, `denominate[GradescopeModel](100)`, also works, but forgetting it once silently turns the
checking off.

**Chains compose with `|`, and the composition is statically checked.** `__or__`'s signature makes a
mismatched pair a type error at the point of composition, naming both types, rather than a runtime
failure deep inside a graded run. The precedent is Apache Beam's pipeline operator, which reads the
same way.

```python
projection = start(GradescopeModel) | apply_weights() | sum_weighted() | fold_total() | clamp_total(0.0, 1.0)
```

**Every chain begins with `start(Model)`**, which returns a `Chain[RunResult, Model]`. `RunResult`
is not a `DataModel`. This step builds the platform model from it, including the platform's version
of each test result. **It raises if the target model lacks a field the source has**, so a course
field written against a common base cannot vanish by accident. Dropping a field on purpose happens
later, in the emitter's `reshape` (§7 item 32).

A shared prefix is a function generic in the model, since only `start` knows which model a chain is
for:

```python
def shared[T: DataModel](model: type[T]) -> Chain[RunResult, T]:
    return start(model) | apply_weights() | sum_weighted()
```

Two alternatives were rejected on the same ground. **A list of transforms**
(`transformations = [clamp(...), ...]`) loses the checking entirely: a list is homogeneous to a type
checker, so nothing relates one element's output type to the next one's input type. **String field
names** (`sum_test_field("score", "total")`) lose it too, and worse: a typo in a field name is
invisible until the run, and the whole point of §4's typing work is that field names are checkable.
There is no configuration-file spelling for a chain, for the same reason.

#### `projection/models.py`: `DataModel` and the capability models

```python
@dataclass(frozen=True, kw_only=True)
class DataModel:
    submission: RequiredSubmissionFields = field(
        default_factory=RequiredSubmissionFields)
    tests: tuple[TestCaseResult, ...] = ()
    platform_input: PlatformInput = field(default_factory=PlatformInput)
    total_score: float | None = None                  # fraction; None until totalled

@dataclass(frozen=True, kw_only=True)
class PointsModel(DataModel):
    """Scores have been denominated. The fields are what says so."""
    total_score_in_points: float | None = None        # None until denominated
    tests: tuple[TestResultWithPoints, ...] = ()      # narrowed: each test has `points`
```

**`total_score`, `total_score_in_points` and each test's `points` start as `None`, and the emitter
raises if any it needs is still `None`.** With a default of `0.0`, a chain that forgot
`denominate()` would pass type checking and give every student a zero. The ungradable chain sets its
zeros explicitly. This is one of the cases §4 allows for, where "no value" is distinct from zero.

**`score` always means one test, and `total_score` the whole submission.** Gradescope's own
top-level `score`, which is in points, appears only in the emitted model.

**Models carry no type parameters. Extension is subclassing plus field narrowing.** A course that
tracks more declares a subclass; a course whose tests carry more narrows `tests` to a subclass of
`TestCaseResult`. This replaces an earlier design in which `DataModel` was generic in its test type
and its submission type, which does work and costs a type parameter at every mention: on the model,
on every transform over it, on `ProjectionSet`, and on every intermediate model a course declares.
Worked through on a five-level hierarchy with three inheritance diamonds, the parameterized version
needed a parameter list at every declaration site to say what the class name already said; the
narrowed version needed none and type-checked identically.

**Narrowing only works because the models are frozen.** That coupling between this section and
"Immutability" below is not incidental. A type checker treats a mutable attribute as invariant, so
`tests: tuple[TestResultWithPoints, ...]` on a subclass of a class declaring
`tests: tuple[TestCaseResult, ...]` is an incompatible override; on a frozen class the attribute is
read-only, hence covariant, and the narrowing is accepted. Measured on the five-level hierarchy
above: 0 errors frozen, 16 `reportIncompatibleVariableOverride` with `frozen=True` removed and
nothing else changed. **`DataModel` and `PlatformInput` are frozen; `RequiredSubmissionFields` and
`TestCaseResult` are not.** Those two are what a test body writes to during the run, so `freeze()`
freezes them at the stage 2/3 boundary instead ("Immutability" below).

**A transform is bound on the capability it needs, never on the platform that happens to have it.**
`denominate` needs a model with `total_score_in_points` and tests with `points`; that is what
`PointsModel` names, so its method is written `__call__[T: PointsModel](self, model: T) -> T` and
works for Gradescope, for any other points-denominated platform, and for a course subclass of
either. `T` solving to the course's own model is what keeps the course's fields alive through the
step. Bounding it on `GradescopeModel` would have made the same arithmetic un-reusable for no reason
a reader could name.

**The unit-type pair is gone.** An earlier revision had `UnitScoreModel` and `PointsModel` as *empty
marker* types, with `denominate(factor)` typed `Transform[UnitScoreModel, PointsModel]` so
`denominate(100) | clamp_total(0.0, 1.0)` would not compile. That was solving the right problem the
wrong way round. Points and fractions now live on **separate fields**: `total_score` stays the
fraction from 0.0 to 1.0, and `total_score_in_points` holds the denominated value. Denominating adds
a field rather than reinterpreting one, `clamp_total` still has a fraction to clamp afterwards, and
the mistake the markers existed to catch cannot be spelled. `UnitScoreModel` had no fields and no
remaining job and is removed; `PointsModel` survives with real fields as the capability bound above,
which is a different thing wearing the same name.

**A model that adds a value is a subclass of the model it adds to.** Python has no intersection
type, so there is no way to write "takes an `X` and returns an `X` plus one extra field" as a
signature. Narrowing is the answer to that in practice: `PointsModel` *is* a `DataModel` with one
more field, and a transform generic in `T: PointsModel` returns the same `T` it was given, so the
extra fields a course declared survive the step without any transform naming them.

**Inheritance diamonds are expected here, not a smell.** A course targeting two platforms and
tracking its own fields will write `class HW3GradescopeModel(GradescopeModel, HW3Model)`. Both
parents inherit `DataModel`, and both halves have to be named because both are real. Mixins were
considered as a way to avoid the merge and rejected: a mixin cannot be the declared type of
anything, so a course's common model would have no name for its own projections to take. Generating
the combination in `__init_subclass__` or a factory was rejected outright, because a
runtime-generated class is `Unknown` to a type checker, which forfeits every field-name and
field-type check the dataclass model exists to provide. `kw_only=True` is required throughout, since
dataclass field ordering across a diamond is reverse-MRO and would otherwise make declaration order
load-bearing.

**Intermediate models are declared for one of two reasons, and otherwise not at all:** because they
are a commonly useful starting point a course builds on, or because a projection needs to *name* the
capability it requires (`PointsModel`). A model introduced where neither holds buys nothing and
costs a name.

#### `projection/common.py`: the shared transforms

Every step is a **separate, individually replaceable transform**, and it is finer-grained than the
computation would need if it were one function. That granularity is the point. Instructors are
particular about grading arithmetic, and the unit of override should be the step they disagree with,
not the whole chain.

```python
def gradescope_standard(
    *,
    max_points: float,
    extra_credit_ceiling: float | None = None,
    penalty_floor: float | None = None,
    total_floor: float | None = 0.0,
    total_ceiling: float | None = 1.0,
) -> ProjectionSet[GradescopeModel]:
    normal = (
        start(GradescopeModel)                           # RunResult → platform model
        | apply_weights()                                # score × effective weight, per test
        | sum_section_pools() | clamp_section_pools()    # per-section subtotals and caps
        | sum_weighted() | sum_extra_credit() | sum_penalties()
        | clamp_extra_credit(0.0, extra_credit_ceiling)
        | clamp_penalties(penalty_floor, 0.0)
        | fold_total()                                   # regular, extra-credit, penalty pools → one total
        | clamp_total(total_floor, total_ceiling)        # last step in fraction space
        | denominate(max_points)                         # writes total_score_in_points
        | order_tests()                                  # the §4 display sort
    )
    ungradable = start(GradescopeModel) | gradescope_ungradable()
    return ProjectionSet(normal=normal, ungradable=ungradable)
```

It is a thin wrapper. Every step shown in `normal` is generic, and the Gradescope-specific parts are
the model and the ungradable chain. As built, there are two more (§8 "What the student sees"):
`add_hidden_details()` ends both chains, and `tell_withheld_total()` comes just before it in the
normal one. The first slice (issue #6) has only the regular-credit pool, so its normal
chain is `start(GradescopeModel) | sum_weighted() | denominate(max_points)`, with `sum_weighted()`
writing `total_score` itself. `fold_total()` takes that over when there are other pools to combine.

Four things this makes concrete:

- **Totalling is a projection, not a collector computation and not a derived view on the model.** A
  derived view cannot express "the author already set this, use theirs," which is the case that
  makes a total interesting; a fixed collector step cannot be replaced. As a chain of transforms, an
  author who totals differently swaps `fold_total()` and keeps everything else. See §7 item 21.
- **`score_floor`/`score_ceiling`/`extra_credit_ceiling`/`penalty_floor` are arguments to the
  transforms that apply them**, not settings on `CrossgradePolicy`. A bound belongs next to the
  operation it bounds. This is what empties `CrossgradePolicy` down to one setting (§6 item 13).
- **The display sort is `order_tests()`**, a transform, not a method on `RunResult` (§4 "Test
  display order").
- **The chain no longer ends in `to_gradescope()`.** Mapping the model onto Gradescope's wire shape
  is the emitter's `reshape` step now, not a transform (`emit.py` below). After `start`, a
  projection chain is closed under `DataModel`, every step taking a model and returning a model, and
  `to_gradescope()` was the one step that was not: it produced the thing to be written rather than a
  model. What it did, composing `output` from the failure record, the rendered diff, and the
  invocation record, is unchanged. Only where it lives moved.

**`denominate(max_points)` takes the maximum as an argument, and there is no fallback.** A
Gradescope target must name what the assignment is out of. Gradescope's `submission_metadata.json`
does carry `assignment.total_points`, and using it as a default was considered and rejected. It is
nested, it arrives as a JSON *string*, and, the deciding reason, it includes the manually graded
portion of the assignment, so a course with any manual rubric would have every autograded score
silently scaled against the wrong denominator. A missing `max_points` is a startup error; a wrong
one inferred from a field that means something else is a wrong grade nobody sees.

**Chains are built by factory functions**, as above, which is how a chain gets parameters without
the composition losing its typing. A parameterized transform takes its arguments in its constructor,
so they are ordinary arguments checked at the call site; there are no late-bound keyword arguments
applied to an already-built chain, and no placeholder type a transform has to accept. The factory
pattern belongs in author-facing documentation as *the* way to write a reusable chain.

#### `ProjectionSet`: the shipped, overridable unit

```python
@dataclass(frozen=True)
class ProjectionSet[T: DataModel]:
    normal: Chain[RunResult, T]
    ungradable: Chain[RunResult, T]
```

*(This is the one place a model type parameter survives, and whether it should is
[open question 23](https://github.com/mfbutner/crossgrade/issues/3). `ProjectionSet` parameterizes
over the chains' **output**, not over a model's internals, so the argument that removed parameters
from the models does not automatically remove this one. But the two chains no longer have to agree
on `T` as tightly as they did, and the alternative shapes have not been worked through.)*

**There are two chains, always, and the second is why §5's no-partial-grade rule is structural
rather than remembered.** An ungradable run does not run the normal chain with flags set; it runs a
different chain, one that never totals, never denominates, and emits zeros. Nothing in the
ungradable path can accidentally produce a plausible grade because the transforms that produce
grades are not in it.

**The ungradable chain omits `order_tests()`.** §7 item 19 depends on `tests[]` being in execution
order there, because the last entry is the last test that completed, and that is the diagnostic the
instructor needs. So the chain does not reorder. This is a property of the chain, not an ordering
constraint someone has to enforce.

A platform ships a `ProjectionSet`; a course overrides it by constructing its own. Overriding is
expected, not exceptional: a course with its own data model *must* supply its own, since the shipped
ones project the shipped models.

#### `emit.py`: model to bytes

```python
class Emitter[T: DataModel, R: EmitModel](abc.ABC):
    @abc.abstractmethod
    def reshape(self, model: T) -> R:
        """Rename, drop, remap, compose. The only part a platform must write."""

    def serialize(self, results: R) -> bytes:
        return json.dumps(asdict(results), indent=2).encode()

    def emit(self, model: T) -> bytes:
        return self.serialize(self.reshape(model))
```

**An emitter is not a dumb dump of the model, and the two halves are separate methods.**
Gradescope's top-level `score` is the number of points the student earned; the harness's `score` is
the fraction of the assignment earned. Same word, two meanings, and something has to bridge them.
`reshape` does that work: renaming, dropping, remapping, and composing `output` from the failure
record and the rendered diff. `serialize` does the encoding, plus the size ladder below on
PrairieLearn. They are split because they have different reasons to change. A platform renaming a
key does not touch encoding, and a platform gaining a size limit does not touch the mapping.

**`R` is pointedly not bounded by `DataModel`.** `EmitModel` is its own root, and that is the whole
point: `GSResults.score` may mean points while `DataModel.score` means a fraction, and if `R` were a
`DataModel` the two meanings would have to coexist in one type hierarchy. It is also what keeps
projections closed under `DataModel` (`projection/common.py` above). The chain ends at a model, and
the crossing into wire shape happens once, here.

**`reshape` is abstract on the base, and that is what makes the requirement legible.** Leaving it
off the base and letting each emitter define its own was considered and rejected in one step: it
enforces nothing. Nothing would tell an author writing a new platform that the method exists,
nothing would check its signature, and `emit` on the base would have no way to call it. Declared
abstract, a platform that fails to write it cannot be instantiated and a type checker says so at the
point of subclassing.

**A `Protocol` cannot do this job**, which is why this is an ABC. `serialize` and `emit` are real
inherited implementations a platform gets for free; a `Protocol` supplies no implementation, so
every platform would re-derive `emit` and the PrairieLearn ladder would have nowhere to live but a
copy in each emitter that wanted it.

**The contract is bytes, not JSON.** Both platforms want JSON today and both emitters produce it,
but nothing in the stage's shape assumes that. A local-development text renderer, or a future target
wanting something else, is an emitter like any other rather than a special case bolted onto a JSON
writer.

**Emit owns the size budget, and the loop is internal.** PrairieLearn's 1MB limit (§2) is a hard
guarantee this stage owes, and it meets it with the §6 item 4 ladder: encode, and if the result is
too large, compress, then drop failing tests' output, largest first, then truncate within a
single oversized test from the end, re-encoding after each rung and never re-projecting.

**The reduction policy is platform-specific and settled.** PrairieLearn runs the ladder;
Gradescope's emitter runs no reduction at all, because no Gradescope limit is known (§6 item 10). If
one turns up, the stage already exists and needs a constant, not a restructure.

**Course fields reach the output through whatever the platform gives them.** A course's own field is
not in `R`, since `R` is the platform's schema, so a chain that wants `style_bonus` visible on
Gradescope maps it into `extra_data`, or into `output`, or into a leaderboard entry, in `reshape`. A
field with nowhere to go is dropped, which is the same silent-and-correct drop §3 "Why the data
model comes first" already licenses.

**`Omit`/`Omittable[X]` are emit-stage vocabulary** and live here (§4 "Omitting a field"). They
describe whether a key appears in the encoded output, which is a statement about the emitted model,
the thing an emitter walks. It says nothing about the course's data model, whose fields reach the
output only if a projection put them there. **Whether they now belong on `R` wholesale, and whether
the field-iteration validation below survives at all, is
[open question 24](https://github.com/mfbutner/crossgrade/issues/5)**: both were reasoned about when
the projection chain ended at the thing being written, and it no longer does.

**Output shape is validated by the emitted model's own dataclass, not by a schema check in the
grading path.** `GSResults` is a dataclass whose fields *are* Gradescope's mandated schema (§2), so
an emitter cannot emit a key the platform does not have, and a `reshape` that fails to produce a
required one is a type error at its `return`. Running `jsonschema` over the result at grading time
was considered and rejected: it re-checks at runtime, on every student submission, a property the
type system already establishes at authoring time. *(The original form of this argument was "an
emitter that iterates `dataclasses.fields()`," which assumed the emitter walked a model somebody
else built. With `reshape` constructing `R` by hand the guarantee comes from the constructor call
instead, which is stronger, since a missing required field is a missing argument. Reconciling the
two is part of open question 24.)*

#### Immutability: transforms are pure, and the model is frozen before they run

**A transform never mutates its input.** It returns a new model. That is what makes a chain
reorderable, testable a step at a time, and safe to reason about, and it is the property the whole
`|`-composition design rests on. `dataclasses.replace` is the idiom for "the same model with one
field changed," and belongs in author-facing documentation as such, since hand-copying every field
is tedious and is how a new field gets forgotten.

**`dataclasses.replace` is a static blind spot, and there is no fix. There is only less code exposed
to it.** Verified against pyright 1.1.411 in strict mode: `replace(model, tots=1.0)` on a concrete,
non-generic frozen dataclass is **not** flagged. Neither a misspelled field name nor a wrong value
type produces a diagnostic. The error arrives as a `TypeError` at runtime, inside a graded run. This
is not a configuration problem. `replace`'s signature takes `**changes: Any`, and there is no
typed-`replace` construct to reach for. Two things follow, and both are already decisions elsewhere
in this document rather than new mechanisms. **Ordinary attribute assignment is fully checked**,
name and type both, so the run stage, where a course writes the overwhelming majority of its field
updates, is covered by the type system, and it is covered because `self.cur_test` and
`self.submission` are mutable there (§4). And **a `thaw()`/assign/re-freeze edit is checked where a
`replace()` is not**, which is why `thaw()` exists ("What gets frozen" below) rather than telling
authors to `replace` their way around a frozen object. What remains uncovered is `replace` on a
model inside a transform, a small amount of review-visible code written by whoever is already
thinking about that model's fields. Recorded here so it is not rediscovered as a bug in the type
checker.

**The freeze is two-phase, and it happens in `collector.py`.**

1. **Each `TestCaseResult` is frozen the moment its test finishes.** So `cls.test_results` inside
   `tearDownClass` is already read-only, which is correct. Those tests are over, and a
   `tearDownClass` that edits a finished test's result is rewriting history.
2. **The whole `RunResult` is frozen at the end of collection**, before the projection stage sees
   it.

**While tests are running, everything is mutable.** `self.cur_test` and `self.submission` are
ordinary read-write dataclass instances for the whole run stage. That is the mechanism §4 is built
on, and it is what makes every field write in a test body statically checked for name and type. The
freeze is the boundary between stage 2 and stage 3, not a mode the harness runs in.

**So the two halves of the model are frozen at different times and by different mechanisms, and that
split is intended.** `DataModel` and `PlatformInput` are declared `@dataclass(frozen=True)`. Nothing
ever writes to them, and being statically frozen is what makes subclass field narrowing legal
(`projection/models.py` above). `RequiredSubmissionFields` and `TestCaseResult` are declared mutable
and frozen at runtime by `freeze()`. A test body writes to them for the whole run, and declaring
them frozen would make every write an error at the moment the design wants writes.

**The type changes; there is no frozen flag.** A frozen instance is an instance of a generated
frozen subclass, so an attempted write raises `FrozenInstanceError` rather than being checked
against a boolean somebody could forget to consult. **This must be called out in author-facing
documentation**, because `type(result)` after collection is not the class the course declared. It is
a subclass of it, so `isinstance` and `dataclasses.fields()` both behave, but the name differs.

A boolean flag was tried and abandoned for a second reason worth recording: as a **dataclass field**
it breaks `dataclasses.replace`, because `replace` passes the flag straight back into `__init__`,
which assigns it before the remaining fields and locks the object mid-construction. A `ClassVar`
avoids that and still leaves the flag consultable-and-forgettable, which is the original objection.

**Why a generated subclass rather than a frozen base class.** The stdlib refuses it outright:
`TypeError: cannot inherit frozen dataclass from a non-frozen one`, verified. So a course's mutable
`@dataclass` data model cannot have a frozen counterpart written by hand. `freeze()` (§3
`result.py`) builds one at runtime instead: a subclass of the instance's own class whose
`__setattr__` and `__delattr__` raise, populated field by field via `object.__setattr__`. Verified
working, with reads, `isinstance`, and `dataclasses.fields()` all behaving and writes raising.

**No class a course inherits may declare a `__setattr__` a type checker can see.** This is a hard
constraint, learned by violating it. A `Freezable` base carrying
`def __setattr__(self, name: str, value: Any)` and consulting a flag works at runtime and **silently
disables pyright's attribute-name check on every subclass**. `self.cur_test.pionts = 1.0` becomes a
legal call to an inherited `__setattr__` taking `str`, with no diagnostic. Verified against a
control class with no such base, which errors. That check is the whole reason `self.cur_test` and
`self.submission` are mutable dataclasses in the first place (§4), so a mechanism that costs it
gives back more than it buys.

**"A type checker can see" is the whole of the constraint, and the models exploit that.** `Sealed`
(§4 "Sealed models") gives the mutable models `__slots__`-like semantics, refusing an undeclared
attribute at the write, by defining `__setattr__` inside `if not TYPE_CHECKING:`. The method exists
at runtime and does not exist as far as pyright is concerned. Both checks then fire on the same
line. The freeze mechanism obeys the same rule by a different route: the generated frozen subclass
is built by a `type()` call at freeze time, so its `__setattr__` is equally invisible, and every
class the course declares stays free of one.

Concealing this particular method is sound because it only ever *narrows* what is legal, so the type
checker's model stays a strict subset of runtime behaviour. Declaring it lexically is what makes a
type checker believe undeclared assignment is *possible*, and that is the direction that misleads.

**Whether an existing library should do this instead is
[open question 25](https://github.com/mfbutner/crossgrade/issues/4).** The preference is not to
hand-roll immutability. It is a narrower search than it looks, because the acceptance criteria are
the paragraphs above rather than "freezes things": no type-checker-visible `__setattr__` on any
class a course inherits, coexistence with `Sealed`'s runtime one, narrowing preserved, `isinstance`
and `dataclasses.fields()` intact, a writable same-class copy obtainable, and no dependency
appearing in the course's own class declarations.

That last criterion is what rules out the two obvious candidates. **`attrs`** was rejected for it.
Adopting it would mean the harness's data models are `attrs` classes rather than dataclasses,
putting a dependency in the class model of every course's own code, in an image whose job is to run
reliably in someone else's grading container (§3 "Python version"). It also does not do the thing it
was proposed for. An earlier revision of this line said `attrs` was *reported* to permit
frozen-from-non-frozen inheritance and that verifying it was unnecessary. It has since been checked,
and it does not. Pyright rejects `@frozen class Twin(MutableBase)` with "A frozen class cannot
inherit from a class that is not frozen," and then stops treating the subclass as frozen at all, so
the write it was adopted to prevent goes through unflagged. Same conclusion as before, on firmer
ground. **`frozendict`** solves only the mapping case, which `types.MappingProxyType` already covers
from the stdlib.

**`typing.ReadOnly` (PEP 705) is static-only and therefore not sufficient on its own.** Assigning to
a `ReadOnly` `TypedDict` key is a type error and an ordinary successful runtime assignment. Where
runtime enforcement is wanted, the answer is a frozen dataclass or a `MappingProxyType`, not an
annotation. *(This is recorded for the general principle. There are no `TypedDict`s left in the
models (§7 item 27), so nothing in the harness reaches for it today.)*

**What gets frozen, by collection kind.** The two halves behave differently, which is worth stating
rather than leaving to be discovered:

| Kind | Frozen as | Copy or view |
|---|---|---|
| linear (`list`, `deque`) | `tuple` | **copy** |
| set | `frozenset` | **copy** |
| mapping (`dict`) | `types.MappingProxyType` | **view** |

The asymmetry matters. `tuple(xs)` and `frozenset(xs)` snapshot their contents, so a later mutation
of the original is invisible. `MappingProxyType(d)` wraps `d` live, so mutating `d` through any
surviving reference *is* visible through the proxy. Nothing in the harness holds such a reference
after the freeze, but a course that stashed one during the run would see the difference, and the
docs should say so.

**`thaw()` is the sanctioned way to edit a frozen object, and it exists because it is checked where
`replace` is not.** It returns a writable shallow copy whose class is the one the course declared,
with the frozen variant undone rather than layered over. The caller assigns to it by ordinary
attribute assignment, with name and type both checked ("replace is a static blind spot" above), and
hands the result on. It is a copy, so the original stays frozen and no transform can affect an input
through it. A transform that needs one field changed on the *model* still uses
`dataclasses.replace`, which on a statically frozen dataclass returns a properly frozen instance.
`thaw()` is for the runtime-frozen half, where a `replace` copy would come back writable and quietly
outside the guarantee.

**Static protection on nested objects is given up, knowingly.** Because the submission and per-test
models are declared mutable, a type checker will not flag `model.submission.style_bonus = 0.5`
inside a transform. The runtime raises instead, at grading time. The alternative was a `__setattr__`
on a class the course inherits, which costs the attribute-name check on every write in every test
body (above). Trading a static error inside transforms, a small amount of code written by whoever is
already thinking about immutability, for a static error on every field write in a course's test
suite is the wrong direction, so the runtime error is accepted here.

**The ownership boundary is where the guarantee stops.** Freezing is deep for values the harness
owns and shallow for values a course supplied:

- **Harness-owned fields** are frozen and converted to the immutable type for their kind: `tests`,
  `weight`, `section`, `status`, the diff model, and the platform models' own collections. This is a
  real guarantee.
- **A course's own fields** are frozen only against *assignment*. `submission.leaderboard = [...]`
  raises; `submission.leaderboard.append(...)` does not, if the value is a plain list the course put
  there. Same at the test level.

#### `PlatformInput`: what the platform handed us, as a frozen dataclass

`DataModel.platform_input` carries the full submission metadata the platform provided, verbatim,
under one uniform name on every platform. It is a frozen dataclass, so it narrows like the rest of
the model: each platform declares its own subclass with that platform's fields, and a course that
needs more subclasses the platform's. **The platform's adapter fills the added fields.** That is the
one part not yet worked out, and it is
[open question 22](https://github.com/mfbutner/crossgrade/issues/1). A course's subclass is a class
the shipped adapter has never heard of, so how a course extends adapter behaviour to populate it is
unresolved.

The name is uniform even though the contents are not. `self.data` on PrairieLearn and
`self.submission_history` on Gradescope stay as the *test-facing* names for the platform-shaped
halves (§4 "Platform-provided input data"); `platform_input` is what the **model** carries, so a
projection generic in `T` can reach it without knowing which platform it is running on.

**A `raw: Mapping[str, object]` escape hatch exists, and it is meant to be unattractive.** It holds
the parsed metadata as it arrived, for the field nobody anticipated. It is named to be reached for
last, it is documented as interim, and a course using it is telling us a real field is missing,
which is a bug report rather than a supported pattern. Its existence keeps a missing field from
being a hard blocker mid-term. Its ugliness keeps it from becoming the normal way to read platform
data.

That shallowness is intended. Deep-freezing arbitrary course-supplied values would mean recursively
rebuilding objects the harness knows nothing about, since a course may reasonably record a domain
object rather than JSON-shaped data, and getting it wrong would corrupt the data rather than protect
it. What the harness guarantees is that *its own* record of the run cannot be restructured, and that
a transform cannot rewire the model it was handed. A transform that reaches inside a course's own
mutable value and mutates it is a bug in that transform, caught by review rather than by the type
system.

### `targets/`

Each module holds one platform's whole output half: its platform model, its transforms, its
`ProjectionSet`, its emitter, and the `TestCase`-facing pieces that go with it, meaning the
platform-data mixin, the convenience submission model, and the per-test model.

**Diffs are computed once, in the grading container, and never by a renderer.** Both targets receive
the same already-computed diff model (§3 `diff/`, §4 "Diffing student output") and differ only in
how they carry it: Gradescope's calls `targets/gradescope_html.py` to produce HTML, because its `output` field
is a string and the platform renders it; PrairieLearn's emits the model structurally for the custom
element to render. Computing in the grader rather than at render time is a scheduling decision, not
an optimization. The grading container's timeout is configurable up to 600s (§2), while a
PrairieLearn element must have the whole page rendered within 5 to 10 seconds, and a single hard
diff can eat ten. Element-side caching does not rescue that, because the render that must fit the
budget is the *first* one, which is the student who has just submitted. See §6 item 4.

**Ordering `tests[]` for display is a transform in each shipped chain** (`order_tests()`), not the
collector's job and not a method on `RunResult`: `RunResult.tests` arrives in execution order and
the sort is a step like any other (§4 "Test display order"). On Gradescope the step is load-bearing
rather than cosmetic. The harness ships no `number` field at all (§4 "Gradescope's own `number`
field, retired"), so Gradescope falls back to array position, and the chain's ordering is the only
thing controlling what a student sees. A chain that omits the step emits execution order, which is
what the ungradable chain wants and nothing else does.

- **`gradescope.py`** holds `GradescopeModel`, which is a `PointsModel` (§3 `projection/models.py`);
  `GSResults`, the emitter's `R`, which is Gradescope's fixed results.json schema (§2);
  `gradescope_standard()`, the `ProjectionSet` factory shown above; and the JSON emitter.
  **`max_points` is an argument to that factory**, not a field on anything. It is the conversion
  factor `denominate()` needs to turn the harness's fraction into the absolute points Gradescope's
  top-level `score` expects, and results.json has no field to write it into. This is what retired
  `PseudoField[X]` entirely (§7 item 23): a value a projection needs and never emits is a parameter
  of the projection. The same factor produces each test's `max_score`, its effective weight ×
  `max_points`, and its `score`, its resolved fraction × that. The module also owns
  `GradescopeSubmissionData`, the convenience submission model carrying `execution_time`,
  `visibility`, `stdout_visibility`, `output`, `extra_data`, and `leaderboard`; the per-test
  `GradescopeTestInfo` with `tags` and `visibility`, together with the `tags` and `visibility`
  decorators that mirror it (§4 "Platform-shipped fields get decorators too"); and
  `GradescopePlatformData`, the non-generic mixin carrying `submission_history` (§4
  "Platform-provided input data").

    **One hazard here is beyond anything the container can check.** `max_points` must match the
    point value set on the Gradescope assignment itself. Set the assignment to 50 and pass
    `max_points=100`, and an 87% submission emits `score: 87.0` against a 50-point assignment.
    Nothing in results.json can detect this, which is why the argument is required rather than
    defaulted, and it belongs in course-facing documentation next to the factory.

    **This target is also a renderer**, which no other one is. Gradescope's schema mandates a
    per-test `output` *string* (§2), and there is no harness-level field of that name to copy into
    it (§4 "Harness-level fields vs. field decorators"), so the Gradescope emitter's `reshape`
    composes the string out of the structured failure record, the rendered diff (`targets/gradescope_html.py`),
    and the invocation record. The traceback it includes is filtered for the student (§5 "What the
    student is told"). Gradescope's two `output` fields are **fields of `GSResults`**, filled at
    emit: the per-test one described here, and the submission-level one that carries the ungradable
    student-facing message (§7 item 19). Since `output` is a slot the emitter writes rather than a
    field a test sets, there is no second writer and no precedence question, which is how §6 item 9
    dissolved (§7 item 20). *(This work used to be `to_gradescope()`, the last transform in the
    chain. It moved into `reshape` when projections became closed under `DataModel`, §3 `emit.py`.
    What it does is unchanged.)*
- **`prairielearn.py`** holds `PrairieLearnModel`, a `DataModel`, since PL's `score` is a fraction
  and nothing denominates; `PLResults`, the emitter's `R`, which is our own results.json schema,
  free to carry anything `PrairieLearnModel` holds and consumed later by our custom
  pl-question-element; `prairielearn_standard()`; and the emitter, which writes JSON and
  nothing else. **It always keeps the file within PrairieLearn's limit**, with the ladder in §6 item
  4. An earlier design made the ladder a separate `PLCodingAssignmentEmitter` that a course opted
  into, because dropping output is lossy. The alternative turned out worse: a student whose file is
  too large gets no grade at all. Its chain is the Gradescope one **minus `denominate()`**,
  because `total_score` is already the fraction PL's `score` requires (§2), so the weighting model
  produces PL's native unit directly (§4 "What a test is worth"). It also owns the discovery-time
  rejection of `@extra_credit` on this platform. PL clamps `score` to the range 0.0 to 1.0 and has
  no way to represent a total above full marks, so extra credit on PL must be split into separate PL
  questions ([assessment docs](https://docs.prairielearn.com/assessment/overview/))
  rather than expressed inside one grading run. Accepting the decorator and silently discarding
  the points would be the quietest possible wrong answer, so it is a startup error naming the test,
  the same treatment `--submission` gets under `--platform prairielearn` (§6). `@penalty` is
  unaffected and works normally on PL, since the default `total_floor` of `0.0` keeps the total in
  range. The module also owns `PrairieLearnPlatformData`, the non-generic mixin carrying `data` and
  `server_files_course_dir` (§4 "Platform-provided input data", "Filesystem paths a test may use"),
  exported individually like Gradescope's, and `PrairieLearnTestCase`. It ships **nothing on the
  per-test vocabulary axis**, because PL has no bracket-side fields of its own yet (§4 "The four
  axes of a `TestCase`"). When it does, they get decorators alongside the declarations, the same as
  Gradescope's.
- **`generic.py`** reflects the course's own data model straight into JSON: the names on the model
  are the names in the output. Its chain has no denomination step and no platform mapping, only the
  aggregation and ordering transforms the course chooses to include. What used to need configuring
  here, namely which field the total folds into and what unit to denominate in, is now stated by
  which transforms the course puts in its chain and what it passes them, so the generic target needs
  no configuration of its own.

**Every piece of every target is exported individually, not only through the bundle**: the platform
model, the individual transforms, the `ProjectionSet` factory, the emitter, the platform-data mixin,
the convenience submission model, and the per-test model. `GradescopeTestCase` is one pre-made
assembly, never the only route to any of them (§4 "The four axes of a `TestCase`"). A course
adopting a shipped bundle wholesale is choosing platform lock-in knowingly, which is why the bundles
carry the platform's name.

**Targets introduce no run-varying values of their own.** No timestamp, hostname, iteration-order
nondeterminism, or name invented during projection or emit reaches results.json, unless a field's
whole purpose is to carry one, as `execution_time` does. Given the same fixture, the same
submission, **and the same configured paths**, two runs produce byte-identical output. This costs
nothing to honor now and is what keeps golden-file comparison viable later (§6). That feature is
deferred, but determinism cannot be retrofitted cheaply once several targets have each broken it in
their own way. Transforms being pure (below) is most of what makes it hold.

The paths qualifier is load-bearing, not a hedge. Absolute paths legitimately reach `output` by
routes the projection doesn't control: tracebacks carry the test file's path, and the details of a
failed student program include its command by design (§8). A deployed container satisfies the
qualifier automatically, since every path in play is fixed. A local run satisfies it under
`--keep-root`, which pins the working tree, but not under the default temp tree, whose name changes
every run. The earlier, unqualified form of this rule ("two runs over the same fixture produce
byte-identical output") was false for that default local case. Stating the condition makes the
constraint checkable: "did this stage invent this value?" has an answer, where "is this
byte-identical?" quietly depended on how the run was launched. Nothing is conceded beyond paths
describing where a run happened; §6 item 5's two consumers both run against pinned paths either way.

**Projecting an `UngradableReason` is each target's ungradable chain**, and the three differ because
their platforms do. `generic.py` reflects the field like any other, nested. `prairielearn.py` emits
it structurally into our own schema alongside `gradable: false`; how the custom element *renders* it
is still open (§6 item 1). `gradescope.py` has the constrained case and the settled answer (§7 item
19). Top-level `output` carries a student-facing message at `visibility: "visible"`, worded by fault
(§5 "What the student is told"). The full traceback goes to **stdout** at
`stdout_visibility: "hidden"`. And `tests[]` carries every test that ran **plus one synthetic
entry** holding a structured summary of the reason: phase, `where`, error type, message, how many
tests ran, and the full traceback. That entry is scored `0`/`0` so it stays out of the arithmetic,
and sorted first so it leads the instructor's view. **Every entry is forced to
`visibility: "hidden"` on this path**, author-set values included. The instructor gets the complete
partial breakdown, and the student gets no test list at all rather than a screen of green checkmarks
next to a zero. That override is a transform on a failure path, not the field-*value* validation §4
forbids.

Two things about that shape are not arbitrary. The synthetic entry does not violate `tests[]`'s
invariant, *these tests ran to completion* (§7 item 19), because the invariant governs
`RunResult.tests`, the model. This entry is manufactured by the ungradable chain into the *platform*
model and exists nowhere else. It is the same split as everywhere else, where the model records and
projections interpret, applied in the other direction. And stdout is redundant with the synthetic
entry **by design**. Gradescope captures it independently of results.json, so it is the only channel
that survives the emergency writer itself failing, and a traceback is going there anyway.
`extra_data` was tried first and rejected on evidence: it renders in neither the student nor the
instructor web UI, and it reaches an instructor only through the *next* submission's
`submission_metadata.json` (§4 "Platform-provided input data"), which delivers a crash record
strictly after it could have been useful.

### `__main__.py`

Platform resolution, test discovery, run, serialize, write results.json. Resolving no platform at
all is a hard failure; see §5.

**Resolution precedence**, highest first:

1. `CROSSGRADE_PLATFORM`, stated explicitly, wins over everything.
2. A root-override env var, `CROSSGRADE_GRADESCOPE_ROOT` or `CROSSGRADE_PRAIRIELEARN_ROOT` (§3 `adapters/`).
   Setting one both selects that platform and re-roots it, so local development needs one variable
   for platform and location. Available only for the shipped platforms, since it is the adapter that
   a root re-roots. (`CROSSGRADE_TESTS_DIR` is separate and never participates in platform
   selection; see below.)
3. Hard failure.

**The platform is always stated, never inferred.** Path sniffing (`/autograder` exists vs `/grade`
exists) was a rung of this list and has been removed, along with a `GenericAdapter.from_env()`
fallback rung below it. Sniffing cost nothing to delete: the harness writes both deployed
entrypoints itself (§3 "Docker packaging"), and each already exports `CROSSGRADE_TESTS_DIR`, so
selecting the platform is one more `export` in a file we control. What it bought was an inference
that only fired when the entrypoint failed to state the platform, which our entrypoints do not. What
it cost was an extension point. Once a course can declare platforms of its own (§3 "The course's
`platforms/` package"), a sniffing rung would have to ask each course-declared platform *is this
you?*, and every course targeting anything beyond Gradescope and PrairieLearn would have to write a
detector. Stating the platform removes the question.

**Removing it has two consequences, both worth stating rather than leaving to be discovered.** The
failure message at rung 3 now carries the entire load, since nothing infers anything any more, so
the requirement below that it be actionable gets stricter, not softer. And there is one real
regression: a course that writes its own Gradescope `run_autograder` instead of using the shipped
entrypoint used to work by sniffing and now fails until it exports `CROSSGRADE_PLATFORM`. That
failure is immediate and names the variable, which is the right trade, but it belongs in
course-facing documentation rather than being left for a first deploy to teach.

**Where discovery starts is its own setting, independent of the adapter root.** `tests_dir` is a
constructor parameter plus `CROSSGRADE_TESTS_DIR`, the same shape as the root override, and it names
**the directory containing the course's `platforms/` package** (§3 "The course's `platforms/`
package"). It was a `unittest` discovery start directory in an earlier revision. Discovery is no
longer flat: it imports `platforms/__init__.py`, validates the declaration against the resolved
platform and against the subdirectories present, and then discovers tests under `common/tests/` and
`<platform>/tests/` only. It is *not* derived from the adapter root, even though PrairieLearn's real
layout does place the suite inside it at `/grade/tests` (§2). The root locates the data a platform
hands us, meaning submission, `data.json`, and results, never where code lives. Deriving one from
the other would mean an instructor with three local fixture roots needs three copies of their test
suite, one per root, kept in sync by hand, and a stale copy produces a confident all-green local run
against code that isn't the code being edited.

**The default is the current working directory, and the entrypoints set deployed values
explicitly.** The PrairieLearn entrypoint passes `/grade/tests`, and Gradescope's passes wherever
the image placed the source (§3 "Docker packaging"). A root-relative default of `<root>/tests` was
rejected despite matching PL's layout, because re-rooting locally would silently relocate discovery
into a fixture directory containing no tests, and "0 tests ran" is a confusing way to learn about a
configuration rule nobody stated. Making each platform's real path visible in its own entrypoint is
both more explicit and easier to correct.

**The current working directory is an input to that one default and nothing else. The harness never
reads it for anything else and never changes it.** There is no `CROSSGRADE_CWD` or equivalent, and
there should not be. The only thing cwd feeds is `tests_dir`'s default, `CROSSGRADE_TESTS_DIR`
already sets that directly, and a second indirect spelling of the same setting, under a name that
doesn't say so, would need a resolution order nobody could guess. Precedence stays the conventional
one (§6 item 6): an explicit `tests_dir` flag, if flags exist at all, beats `CROSSGRADE_TESTS_DIR`,
which beats the cwd default.

Cwd is therefore set by whatever launches the process: the shell's `pwd` locally, which is why
`python -m crossgrade` from a course repo's root works; the `cwd` field of a debugger launch
configuration; or an explicit `cd` in a deployed entrypoint (§3 "Docker packaging"). **The harness
must never `chdir`.** Chdir'ing to `student_dir` in particular would be harmful. Every relative path
in an instructor's test, such as `open("expected.txt")`, would then resolve against
student-controlled files, letting a submission shadow the instructor's own expected-output file.
`isolation.py` sets cwd per-subprocess instead (§8), which is the correct scope: process-local, not
global. For the same reason instructor tests must not call `os.chdir` either: it is process-global
and leaks into every test that runs afterward, and `isolation.py`'s `cwd=` parameter covers the
legitimate need. Every path the harness exposes to tests is absolute and resolved at attach time (§4
"Filesystem paths a test may use"), so a stray `chdir` cannot invalidate one.

**Resolution failure must produce an actionable error, not a stack trace.** On a developer machine
this failure is the *expected* first experience rather than an anomaly. An instructor running the
harness before configuring a fixture hits rung 3 every time, and a bare `RuntimeError` there reads
as a broken harness rather than as missing configuration. The message must state which variables
were checked and found unset, and where the documented local setup lives (§3 "Local development
workflow"). This is a hard requirement on the message itself, not only on the failure. The failure
is correct; only its legibility is in question. It binds harder now that sniffing is gone, because
an unset variable is the *only* way to reach this failure, so the message is the entire diagnosis
rather than one clue among several. The same standard applies to the separate failure
`CrossgradeTestCase` raises when a suite is run outside the harness entrypoint entirely (§3
`testcase.py`), and to the two `platforms/` declaration checks above, each of which must name the
offending value and the declared set.

**The process exits with 0 whenever it wrote `results.json`, including for an ungradable run.** It
exits with a nonzero code only when it couldn't write one, such as when no platform was stated.
Gradescope uploads the exit code and what it does with one is unknown (§2), so a nonzero code might
replace our message with a generic one. A local script that needs to detect an ungradable run reads
`results.json`.

**Setting both root overrides at once is an error, not a tiebreak.** The harness has no basis for
guessing which one was meant, and picking one silently would produce a full, plausible-looking
results.json for the wrong platform, which is the failure mode hardest to notice. Same for a root
override naming a directory that doesn't exist: fail immediately rather than proceeding into an
adapter that will fail more confusingly later. Locating things stays configurable through the
environment; grading *behavior* does not. When `grading_typo_check` existed it rejected env vars for
that reason (§7 item 5).

### Python version

**Python 3.14 or newer.** The floor is a hard requirement, not a preference. PEP 696 type-parameter
defaults, as in `class TestData[TI: TestCaseResult = TestCaseResult]`, are load-bearing for §4's
typing model: without them a bare, unparameterized mixin silently degrades to `Any` and every typo
it was written to catch goes unflagged. Native support arrived in 3.13. The alternative, a
`typing_extensions` backport, was rejected. It would be the project's only runtime dependency, in an
image whose whole job is to run reliably in someone else's grading container, added to avoid a
version bump we fully control, since we build both images (§3 "Docker packaging"). **PEP 649 is a
second reason the floor is 3.14 in particular**, and one that has to be read rather than assumed.
Annotations are deferred there, so `cls.__dict__.get("__annotations__")` is `{}`, and the
redeclaration guard (§4) has to go through
`annotationlib.get_annotations(cls, format=Format.STRING)`. A guard written the pre-3.14 way passes
everything silently on 3.14; verified. 3.14 rather than 3.13 because there is no reason to target
the older one and PEP 695/696 syntax is settled there. The same floor applies to a course's local
development environment, since the harness is imported by their test suite.

Nothing else in the harness depends on 3.14 specifically.

**Third-party runtime dependencies are permitted, and a vetted library is preferred over a
hand-rolled equivalent.** This reverses an earlier stdlib-only stance. That stance was never argued
for on its own merits. It was generalized from the `typing_extensions` reasoning above, a narrow
argument that a whole dependency to avoid a version bump we fully control is a bad trade, and that
says nothing about libraries solving problems we would otherwise have to solve ourselves. Treating
it as a blanket rule produced a hand-written diff engine on top of `difflib` where a
well-established one already exists, with worst-case behavior nobody had measured (§6 item 3).

The harness has one runtime dependency, **`diff-match-patch`** (§4 "Diffing
student output"). One constraint governs any future addition that the PrairieLearn *element* would
need rather than the grading container: a course installs element libraries into its own course
directory ([PL
docs](https://docs.prairielearn.com/question/runtime/#installing-libraries-in-your-course)), and
that path only works for **pure-Python** packages. Anything linking a C library cannot be installed
there. `diff-match-patch` satisfies this, verified to have no native extensions. `ocdiff`, otherwise
a strong candidate, does not, and was ruled out on that basis. The constraint does not bind today,
because diffs reach the element already computed (§6 item 4) and the element needs no diff library
of its own. It governs the moment anything is asked of the element that the grader hasn't already
done.

**How the floor is enforced: `requires-python = ">=3.14"` in `pyproject.toml`, and a pinned base
image.** Those are the two paths a course can arrive by, and the ordinary mechanism covers each. Pip
refuses the install on an older interpreter, and the deployed containers run whatever Python we
built in (§3 "Docker packaging"). A runtime version guard was considered and rejected as redundant
with both. It also can't live where it would be needed. The syntax that fails to parse is in the
mixin modules, so a guard would have to sit in a syntax-compatible `__init__.py` and run before
importing anything real, which is a lot of machinery for a better message in the one uncovered case:
a course that vendors the source tree, or points a second, older interpreter at an install made for
3.14. If that turns out to happen, the guard is cheap to add then. Building it now would guard
against a deployment shape the project doesn't have.

### Docker packaging

**Gradescope's image is its own, not shared with PrairieLearn.** It builds on
`gradescope/autograder-base:ubuntu-22.04`, which Gradescope's docs require, with updated packages
and a separate Python 3.14. A single image for both platforms was the earlier plan, and it would
have forced Gradescope's base onto PrairieLearn. PrairieLearn's builds on
`ubuntu:24.04`, because Ubuntu 22.04 loses standard support in 2027, and has no compilers. A course
adds what it needs in its own image, such as the C and C++ tools in `docker/c_tools`. Those are
compiled on Ubuntu 22.04, so that the same compiler works on both platforms. The course's image is
public and serves every question, so it never has tests in it. Nothing in the harness depends on
the base image.

**The Gradescope entrypoint calls Python 3.14 by its full path.** Gradescope's own scripts need
`python3` to stay 3.10 (§2). The `python` in the example below stands for that path.

There are two thin entrypoints, both named `run_autograder`, one in each image, invoking
`python -m crossgrade`. They differ only in which platform gets selected and which test-discovery
directory is passed (§3 `__main__.py`; PrairieLearn's suite lives at `/grade/tests`, Gradescope's
wherever the image placed it). A deployment targeting neither platform writes its own thin
entrypoint the same way, invoking `python -m crossgrade` with `CROSSGRADE_SUBMISSION_DIR` and
`CROSSGRADE_RESULTS_PATH` set, or, if embedding the harness as a library, calling it directly with a
`GenericAdapter` it constructs itself.

**Each entrypoint `cd`s to a fixed, neutral, harness-owned directory as its first action**, before
invoking `python -m crossgrade`:

```sh
#!/bin/sh
cd /crossgrade || exit 1
export CROSSGRADE_PLATFORM=prairielearn
export CROSSGRADE_TESTS_DIR=/grade/tests
exec python -m crossgrade
```

**The `CROSSGRADE_PLATFORM` line is what replaced path sniffing** (§3 `__main__.py`). It is one line
in a file the harness itself writes, which is the whole reason removing inference was cheap.

Nothing deployed reads cwd, since both entrypoints pass `tests_dir` explicitly (§3 `__main__.py`),
so this line buys one thing. Without it, cwd is whatever the platform's invoker happened to leave,
plausibly differing between Gradescope and PrairieLearn, and a stray relative path in instructor
code could then *accidentally work* on one platform and fail on the other. Pinning both to the same
directory makes that failure identical everywhere, which is the only behavior worth having. Neutral
is the operative word: not `student_dir`, where relative paths would resolve against
student-controlled files, and not `tests_dir`, where they would silently work deployed and break
locally.

The image also runs the harness **as root**, which §8 requires. The unprivileged `student` user
exists only for student processes. It has a fixed, uncommon ID, because ID 1000 is often the
instructor's own on the host. The image creates `/student` for the working copy and sets mode `700`
on `/autograder`, `/crossgrade` and the installed `crossgrade` package. Gradescope's own scripts run
as root and still work with `/autograder` locked (checked with version 0.15.12 of its `harness.py`).

**A course image must build on ours.** One built from another base has no `student` user, and its
runs stop as an instructor fault (§8). Python packages a student program needs must be installed
readable by everyone. The default umask does this, and a umask of `077` doesn't.

### Platforms

A **platform** is a deployment target, named by a string. What varies by platform is an adapter,
which locates the submission and decides where results go; a `ProjectionSet` and emitter (§3 "The
output pipeline"); a data model; sections; and tests. **The harness ships the adapter; the course
supplies the rest, in `platforms/<name>/`** (§3 "The course's `platforms/` package").

*Every one of these was called a **profile** in earlier revisions, and that word is gone from the
spec entirely. A profile meant a harness-owned bundle of all five things, which stopped being true
once the course's own `platforms/` directory supplied four of them. That left two words for one
concept, and a table that no longer described anything that existed. The environment variable
renamed with it: `CROSSGRADE_PROFILE` is now `CROSSGRADE_PLATFORM`.*

The harness ships three platform names as string constants, `GRADESCOPE`, `PRAIRIELEARN` and
`GENERIC`, each with an adapter behind it:

| Platform | Adapter | Shipped `ProjectionSet` + emitter (a default) | Default submission model |
|---|---|---|---|
| `gradescope` | `adapters/gradescope.py` (fixed paths, §2) | `targets/gradescope.py`: `gradescope_standard(max_points=...)`, JSON | `GradescopeSubmissionData` |
| `prairielearn` | `adapters/prairielearn.py` (fixed paths, §2) | `targets/prairielearn.py`: `prairielearn_standard()`, JSON within the size limit (§6 item 4) | `RequiredSubmissionFields` |
| `generic` | `adapters/generic.py` (`GenericAdapter`, configured) | `targets/generic.py`: direct reflection, JSON | `RequiredSubmissionFields`, `message` only; a course defines its own |

**A course may declare platforms beyond these three**, in `platforms/__init__.py`, and nothing in
the harness closes the set. What such a platform resolves an *adapter* to is not yet settled; see §6
item 19.

**Per-platform chains are selected, not branched into.** A course writes one chain per platform it
targets, in that platform's `projections.py`, and the harness runs the one belonging to the resolved
platform. The alternative, one chain for all platforms with the platform tested inside it, was
rejected. A chain that branches to different platform models has a *union* output type, and
`Chain[A, B]` composition stops being checkable at the point the branch appears (§7 item 22).
Per-platform chains keep each one typed against its own emitter, and the shared prefix is still
written once, in `common/projections.py`, and imported. Selection is the platform-default mechanism
the harness already had; the course is overriding the same slot.

**What is fixed and what is not, restated for the pipeline.** Gradescope's and PrairieLearn's
*adapters* and *platform models* are fixed: paths, mandated field names, and mandated shapes come
from the actual platform (§2), not from harness convenience. The shipped `ProjectionSet`s are
**defaults, not fixtures**. A course is expected to supply its own the moment it has a data model of
its own, and swapping one shipped transform for a course-written one is the ordinary case rather
than a customization escape hatch.

### Local development workflow

There are two tiers, and the split is intended: a fast, Docker-free loop for iterating on a test
suite, and a container run for verifying platform integration before deploying. They answer
different questions, and neither substitutes for the other.

**Both tiers run the real platform.** Using the generic platform for local runs was considered and
rejected. A platform bundles three things, not one, so a Gradescope-targeted suite run under the
generic platform gets the reflection chain and the bare `RequiredSubmissionFields` instead of
Gradescope's `ProjectionSet` and `GradescopeSubmissionData`, exercising an output shape the deployed
run will never produce. Nothing about PL's reduction ladder, the total clamp, the `denominate()`
step, or Gradescope's `tags`/`visibility` would be covered, and a PL suite calling `self.data` has
no `data.json` location under `GenericAdapter` at all. Local passes, deployed fails, no error
anywhere. The root parameter on each platform adapter (§3 `adapters/`) instead moves *only* where
the tree is rooted, leaving adapter, projections, emitter, and default submission model as deployed.

**The `crossgrade local` command shown below is illustrative, not settled.** Whether the workflow
needs a dedicated CLI at all, and what its commands would look like, is §6 item 6. What *is* settled
is the set of capabilities it stands for: building a working tree from a fixture, keeping that tree
inspectable, disabling the top-level catch, and disabling stdout capture. Those are needed however
they end up being invoked, whether as a CLI, flags on `python -m crossgrade`, environment variables,
or nothing beyond what the adapters already expose. Read the syntax below as naming the capability,
not fixing the spelling.

**A fixture is a complete root tree**, maintained by the instructor in their course repo and copied
to a working directory per run. Copied, never run in place: this is the same rule §8 applies to
submissions, and it keeps student code from writing back into the fixture.
`harness local --platform prairielearn --root fixtures/pl/off_by_one` copies the tree, creates
`results/`, resolves the real platform against it, runs, and reports where the results and working
directory landed.

For PrairieLearn the instructor supplies `data/data.json` and `serverFilesCourse/` themselves. Both
are assignment- and course-specific, with no generic form the harness could build. **Scenarios are
therefore separate root directories, not a submission swapped into a shared one.** This is more than
convention. On PrairieLearn the submission is not always a directory: file-editor and file-upload
questions put the student's work in `<root>/student/`, but input-element questions deliver it as
`submitted_answers` *inside `data.json`*, so "swap in a different submission" can mean editing a
field in the same file the instructor supplies. A uniform submission-overlay model would fit only
Gradescope.

Gradescope, where submissions really are always just files (§2), gets one convenience on top:
`--submission <dir>` overlays files into `<root>/submission`, and with no `--root` the CLI
synthesizes a bare one. The common case is
`harness local --platform gradescope --submission fixtures/correct` and nothing else.

**Debugging in an IDE has one workflow: a launch configuration.** The instructor commits a debug
configuration that runs the harness against a chosen fixture, with `justMyCode: false` so harness
code is steppable. Without that setting, stepping into the harness is impossible whenever it is
installed as a package rather than vendored. Breakpoints in test methods work normally: the test
files are discovered from the instructor's own repo and never copied anywhere, so the file the
debugger stops in is the file being edited. The run goes all the way through serialization, so the
same session that hits a breakpoint also produces the results.json.

**Editor test-explorer integration is not supported, by choice.** Gutter icons and "Debug Test"
invoke `python -m unittest <test_id>` directly, which resolves no platform and attaches no
`self.submission` (§3 `testcase.py`). Supporting it would have required making platform resolution
lazy and making result collection runner-independent, two mechanisms whose only purpose is per-test
debugging, which a launch configuration already covers. The cost of dropping it is real but narrow:
F5 runs the whole suite rather than one test. `CrossgradeTestCase` fails with a clear, actionable
message when invoked this way, so an instructor who clicks a gutter icon out of habit learns why
rather than debugging an `AttributeError`.

**Switching scenarios** means pointing the launch configuration at a different fixture, either
through a second configuration or by editing the existing one's arguments. One scenario at a time is
accepted as the working model. Debugging is a one-scenario activity in practice, and no per-run
scenario-selection mechanism is warranted.

**Escape hatches the debugger needs**, all local-only:

- `--no-catch`/`CROSSGRADE_DEBUG=1` disables the top-level try/except (§3 `runner.py`), so a harness
  or instructor-code bug reaches the debugger instead of being folded into `gradable=false`.
- Whatever stdout capture feeds a test's captured output must be disableable, and it is off by
  default under `--no-catch`. Otherwise `print()` debugging vanishes silently into a results field.
- `--keep-root <path>` uses a stable, inspectable directory instead of a temp one, so the working
  tree survives the run. It preserves the tree *after* a run, not *across* the next one. Every run
  wipes and recreates the working copy of the submission before copying anything into it (§8), so an
  instructor who inspects a kept tree and then re-runs will find that state gone. That is correct,
  since a run must start clean, but it should be learned from the docs rather than from confusion.
  Pinning the tree is also what makes local output reproducible (§3 `targets/`).

**Debugging what the harness cannot step into.** Submissions are often not Python at all: a program
to compile and invoke, not a module to import. Stepping into student code is a stated non-goal, and
only instructor and harness code need to be debuggable. Captured evidence replaces the debugger
there. `crossgrade/isolation.py` (§8) retains the command, working directory, environment, stdin,
exit code, timeout status, stdout and stderr, and the log for a failed test includes a
copy-pasteable command line reproducing the invocation against the kept root. Combined with
`--keep-root`, local mode's real deliverable for these assignments is an inspectable working
directory plus a command the instructor can rerun by hand, not results.json.

**Tier two: the container check.** This requires no harness feature:
`docker run -v ./fixtures/correct:/autograder/submission -v ./out:/autograder/results <image> /autograder/run_autograder`,
plus the `-v ./fixtures/pl/correct:/grade` equivalent. That is Gradescope's own documented
local-testing approach. It stays mandatory before deploying, because of what tier one structurally
cannot cover:

- **Isolation is not exercised locally.** There is no unprivileged `student` user on a developer's
  machine, so `crossgrade/isolation.py` runs the same command with the same capture and no privilege
  drop, and the log says that isolation is off. A background process that leaves its process group
  also survives locally (§8). A local pass never substantiates the security boundary. Permissions,
  ownership, and traversal are only ever verified in the container, and then only for assignments
  whose tests route student execution through the utility at all (§8; isolation is offered, not
  enforced).
- **A hand-written `data.json` is a snapshot of one `generate()` variant.** For a randomized
  PrairieLearn question, a local pass says nothing about the other variants; covering them means one
  fixture root per variant. This is the most likely "passes locally, fails deployed" path on PL, and
  it is the instructor's to cover.

Author-facing documentation must state both plainly, rather than leaving tier two's necessity
implied.

**Documentation deliverable: a debugging setup guide.** None of the above is discoverable. An
instructor cannot guess that a root override doubles as platform selection, that `justMyCode: false`
is what makes harness code steppable, or that clicking a gutter icon is unsupported by design rather
than broken. The docs must carry a concrete, copy-pasteable setup covering four things: a working
launch configuration per platform, with the root override, the tests directory, and
`justMyCode: false`; the escape hatches and when to reach for each; the fixture-tree layout each
platform expects, including that PrairieLearn's `data/data.json` and `serverFilesCourse/` are the
instructor's to supply; and a plain note that editor test-explorer integration will not work, and
why. Shipping this as a working example directory in a course template repo is preferable to prose,
since the whole thing is a handful of small files and prose invites transcription errors. Both error
messages named in §3 `__main__.py` should point here.

**Documentation deliverable: an emphasized callout that every file and directory access goes through
the supplied path attributes.** This is the single rule most likely to be broken by an instructor
working from the platform's own documentation, and it needs to be prominent rather than buried in a
reference table. It must state, in this order:

- **Use `self.student_dir`, `self.server_files_course_dir` (PrairieLearn only), and
  `Path(__file__).parent`. Never a literal `/grade/...` or `/autograder/...`, and never a path
  relative to the current working directory.**
- **Why a hardcoded platform path is wrong twice over.** It breaks every local run, because the root
  moves (§3 `adapters/`). And even deployed, it reads the *pristine* submission the platform mounted
  rather than the working copy the student's program ran in (§8), so a test asserting on generated
  output finds a file that isn't there, or a stale one from before the program ran. The first
  failure is loud; the second is silent, which is why it leads.
- **Why cwd is not a path.** The harness never `chdir`s, and it defines no working directory of its
  own (§3 `__main__.py`). A relative `open()` resolves against whatever launched the process, which
  differs between a shell, a launch configuration, and a container.
- **`Path(__file__).parent`, not the discovery directory, for an instructor's own data files** such
  as expected output and reference fixtures. The discovery root is not necessarily the directory
  containing the module asking for the file, so it breaks as soon as a suite grows subdirectories,
  and it breaks silently. `__file__` is always correct here, and unusually reliable in this harness
  specifically: test files are discovered from the instructor's own repo and never copied anywhere
  (§3 "Debugging in an IDE"), so it points at the real, edited file both locally and deployed.
- **Which attributes are platform-specific.** `server_files_course_dir` and `data` exist only on
  `PrairieLearnPlatformData`, and `submission_history` only on `GradescopePlatformData`. They live
  on the mixins themselves, so a course reaches them by mixing the one line in, with or without the
  rest of that platform's bundle (§4 "The four axes of a `TestCase`"). The harness ships no
  name-prefix convention marking these, since the base class and the type checker already carry that
  information (§4 "Filesystem paths a test may use"). So this list is where it lives, and it must be
  complete.

## 4. State model: decorators as defaults, `self.cur_test` for dynamic overrides

Every value a decorator can set can also be set, or overridden, from inside the test body. There is
one mechanism for this, not a per-attribute injected callback. The gradescope-utils pattern of
injected `set_score`/`set_leaderboard_value` kwargs was rejected as verbose and, worse, as
hard-coding the set of attributes that can ever be dynamic. That last part matters most on
PrairieLearn, where our own future rendering element may want to consume arbitrary custom fields the
harness has no predefined name for.

### Everything is a dataclass field, and access is by attribute

**There are two objects a test writes to, and both are ordinary mutable dataclass instances:**

- **`self.cur_test`** is this test's entry in the output, a live `TestCaseResult` (§3 `result.py`)
  that `collector.py` freezes and records when the test finishes.
- **`self.submission`** is the run's one top-level record, shared by every test.

Both are dot-accessed only. `self.cur_test.score = 0.5`, `self.submission.leaderboard.append(...)`.
There is no bracket side, no `TypedDict`, and no key that exists at runtime without having been
declared.

**This replaces a hybrid design, and the reason is one measured fact.** An earlier revision made
`self.grading`, as it was then called, two things sharing one object: a fixed set of harness fields
by attribute, and an open-ended vocabulary by bracket, statically typed through a `TypedDict` a
course extended. It worked, and it paid for a freeform runtime with a whole apparatus: `Grading[F]`,
`GradingFields`, the `GradingData[F]` mixin and its type-parameter default, a three-case `Any`
resolution rule, an edit-distance "did you mean" backstop, and a `CrossgradePolicy` setting to
configure that backstop. One thing replaces all of it. **Pyright checks ordinary attribute
assignment for both the name and the value type**, on a plain dataclass, with no machinery at all.
`self.cur_test.pionts = 1.0` is an error; so is `self.cur_test.score = "half"`. A `TypedDict` bought
the same static check for keys and needed the rest of the apparatus to approximate what attributes
already do.

**What is really given up is the ad-hoc key.** `self.grading["debug_snapshot"] = {...}`, with no
declaration anywhere, was the one thing the bracket side offered that this does not, and giving it
up is the intent. A field has to be declared for a projection to read it and for a type checker to
check it, and an undeclared key was only ever readable by a chain that already knew its name. That
is a declaration, written somewhere it could not be checked. A course that wants a scratch field
declares one; that is one line, in one place, and it is then visible to everything downstream.

**And there is no residual, which is the part that took longest to reach.** An undeclared
*attribute* assignment succeeds silently at runtime on a plain dataclass, just as an undeclared
bracket key used to. `self.cur_test.pionts = 1.0` would set an instance attribute nothing ever
reads. The models are **sealed** so that it does not: the write raises, on the line the typo is on.
See "Sealed models" below.

### `field(name)`: the per-test decorator factory

Every method-level decorator, ours and any a course author defines, comes from a single factory,
`field(name)`, rather than being hand-written per field. `field(name)` returns a decorator that
takes one value and seeds that test's `self.cur_test` with it:

```python
def field(name):
    def decorator(value):
        def wrap(method):
            _seed_test_field(method, name, value)
            return method
        return wrap
    return decorator
```

`_seed_test_field` records the name and value on the method; `CrossgradeTestCase` replays them onto
`self.cur_test` by `setattr` when the test starts. It is one mechanism for every field, the
harness's own, a platform's, and a course's, with no split to know about. *(An earlier revision had
`_seed_grading_field` route to attribute or dict-item assignment depending on whether the name was
one of the harness's core fields. There is no dict side now, so there is nothing to route.)*

*(Earlier revisions of this design had `field()` also apply to classes, to declare shared
`self.submission` fields the same way. That is retired. `self.submission` is now defined by a
dataclass, not by decorators; see "`self.cur_test` vs `self.submission`" below.)*

### Harness-level fields vs. field decorators

An earlier revision of this design took `gradescope-utils`' entire decorator vocabulary (`weight`,
`number`, `tags`, `visibility`, `hide_errors`, `name`, `output`, `status`) and promoted all of it to
harness level, on the assumption that a decorator worth having in `gradescope-utils` was worth
having in the harness's own core. That doesn't hold up. Most of those decorators exist to set a key
in Gradescope's own results.json, with the harness attaching no behavior to them at all, so
promoting them to core baked in Gradescope's vocabulary as if it were universal. That is the
platform bias the rest of this design otherwise avoids (§2 "Asymmetry this creates").

The dividing line is one question. **Does `collector.py` compute or act on this field, independent
of platform, or does it exist only to be copied into one platform's wire format?** Fields with real,
platform-independent behavior are harness-level. Everything else is a field decorator, or a plain
declared field with no decorator at all, either course-defined or shipped by whichever platform's
convenience model needs it (see "`self.cur_test` vs `self.submission`" below and §3 `targets/`).

**Harness-level fields** are a small fixed set, declared on `TestCaseResult` itself, which every
platform's and every course's per-test model inherits:

| Field | Built-in decorator | Notes |
|---|---|---|
| `weight` | `@weight(f)` | the share of its enclosing scope, its section or the submission, that this test is worth, as a fraction from 0.0 to 1.0; the input to the weighted sum (see "What a test is worth" and "Totalling the score"). Left undeclared, a test takes an equal share of whatever its scope has left over. That is why this field, unlike the others here, has a *resolution pass* behind it and not just a default. **The one harness-level field that is read-only at test time** (see below) |
| `display_order` | `@display_order(float)` | controls where this test appears in `tests[]`; harness-invented, not from `gradescope-utils` at all. See "Test display order" below |
| `name` | `@name(str)` | display name shown to students; defaults to the test method's name (e.g. `test_addition_1`) if never set |
| `message` | *(none)* | a plain-text note to the student, shown whether the test passes or fails, above any failure message. `hide_details` doesn't hide it, because the author wrote it for the student. Empty unless set. Dynamic-only |
| `status` | `@status(val)` | overrides the pass/fail/error outcome `collector.py` computed from running the test; an escape hatch we would rather ship unused than have someone need and not find |
| `score` | *(none)* | **the fraction of its own weight this test earned**, not an absolute quantity; a value outside `[0.0, 1.0]` is an error. A score that was set stands, however the test ends, except that an instructor's error still makes the run ungradable. Defaults to `1.0` on pass and `0.0` on fail if never set. A test that earns less than `1.0` is shown as failed, even if nothing raised. Dynamic-only: `self.cur_test.score = 0.5` gives half credit on a 20%-weighted test and on a 3%-weighted one alike, so a test body never has to know its own weight, and changing a test's `@weight` never requires touching its body |

Three more values reach `TestCaseResult` without being settable fields at all. **`section`** is
resolved at discovery by `weighting.py` (§3). **`diffs`** come from the comparisons the test made
(§4 "Diffing student output"). **`failure`** is the structured record of *why* a test
failed, holding exception type, assertion message, and traceback, built by `collector.py` from what
`unittest` reports. All are recorded; none is a `field()`.

`name`, `score`, and `display_order` share a pattern. Each has a harness-computed default that
applies only if the field is never set, statically or dynamically. Setting it at any point, mid-test
included, always wins. See "Test display order" below for `display_order`'s default specifically.

**Not harness-level, either retired or moved to a platform:**
- **`output`** is retired as a harness-level field, replaced at this scope by the structured `diffs`
  and `failure` records above. It failed the dividing line twice over. It named a *Gradescope*
  field, with the harness attaching no platform-independent behavior to it, and it had no format
  contract at all, so nothing could be said about whether a given value was plain text, HTML,
  Markdown, or ANSI, and no consumer could render it correctly without guessing. Every platform that
  wants such a field wants it in a different shape, which is the signature of something belonging to
  a platform rather than the core. **Gradescope keeps `output` at both scopes as a field of
  `GSResults`**, because its schema mandates them (§2), composed by the Gradescope emitter's
  `reshape` from the failure record, the rendered diff, and the invocation record (§3 `targets/`).
- **The submission-level `message` stays** (§3 `submission.py`). §5's ungradable path must
  tell the student what happened and what to do next, and that message needs a platform-independent
  home. *(The per-test `message` was once retired as too generic. It came back with partial credit:
  a test that earns 0.7 without failing an assertion has no other way to say why.)*
- **`hide_errors`** is retired outright. It replaced a test's failure output with a fixed message,
  and the case it existed for barely arises here. §8's model is that the instructor's test stays in
  the harness process and treats the student program as an **external command**, so student code
  does not raise in-process at all. A crash arrives as a non-zero exit code and stderr, which the
  test asserts on like any other output, and there is no traceback to suppress. An instructor who
  does import student code and wants a crash hidden catches the exception and says so, which is
  clearer than a decorator that hides output at a distance. It is also poor feedback: "your code
  crashed," with no detail, gives a student nothing to act on. The one thing it was good for, an
  assertion message that leaks the expected answer, is already covered by the stdlib.
  `assertEqual(a, b, msg=...)` with `longMessage = False` replaces the generated text entirely.
- **`number`** is retired outright, not kept even as a Gradescope-specific field. It only ever did
  two things: supply a display label, and, when set, act as Gradescope's sort key. `display_order`
  already covers both, being the harness's own answer to ordering in the first place (see "Test
  display order" below, which used to document a footgun from the two overlapping). A course loses
  the ability to set a custom `"1.2"`-style label distinct from a test's `name`. Gradescope falls
  back to numbering by array position, which it already does whenever `number` is absent.
- **`tags` and `visibility`** are not harness-level but **Gradescope-level, with the full
  treatment**: declared as plain dataclass fields on Gradescope's own per-test model *and* given
  `field()`-produced decorators the platform ships. They are Gradescope-specific, so they don't
  belong on the platform-neutral core, but within Gradescope they are ordinary fields and get what
  an ordinary field gets. See "Platform-shipped fields get decorators too" below.

    *(This reverses an earlier decision that demoted them to declaration-only, no decorator. The
    reasoning then was that they would get the "no presupposed shape, just assign it" treatment
    `leaderboard` gets. But that treatment exists for compound values whose shape the harness can't
    presuppose, and these are not that: `tags` is a list of strings and `visibility` is one of a
    fixed set of strings, both well-shaped. Declaration-only solved a problem they don't have, at
    the cost of making a platform's own fields second-class next to the core's.)*

    PrairieLearn gets neither yet; whether it wants its own `visibility` is deferred to the
    not-yet-started `pl-question-element` design (§6 item 1).

**`self.cur_test`** is the running test's own `TestCaseResult` instance, or a subclass of it,
whichever the suite declared. `CrossgradeTestCase` attaches a fresh one per test, it stays mutable
for the whole test, and `collector.py` freezes and records it when the test finishes.

**The first version is smaller.** `TestCaseResult` is frozen in the code today, so `self.cur_test`
starts as its own sealed object with only `score` and `message`, and `collector.py` copies them into
the frozen result. Merging the two, and course-defined fields, wait until a course needs its own
fields.

**Every field carries a default, and the default is a real zero value, not `None`.**
`score: float = 0.0`, `tags: list[str] = field(default_factory=list)`. Two reasons, one mechanical
and one ergonomic. The harness constructs these with no arguments, and dataclass inheritance
requires that once any field in the combined base-plus-subclass list has a default, every field
after it does too. `kw_only=True` plus defaults everywhere sidesteps that ordering rule instead of
making authors reason about it. The ergonomic reason is the one that decides against `None`. A field
typed `float | None = None` forces `if self.cur_test.partial is not None` in front of every
*update*, which is noise for a value that has a meaningful zero. Straight assignment, the common
case by a wide margin, is unaffected either way, so this only costs where an author accumulates, and
a real zero costs nothing there. `None` stays available for the fields where "no value" is genuinely
distinct from zero, which is a per-field judgment and not a default.

**Resolution rule**: at test start, `CrossgradeTestCase` seeds `self.cur_test` from whatever
decorators are present on the running test method (e.g. `@weight(0.2)` →
`self.cur_test.weight = 0.2`). The test body may reassign any field, including ones a decorator
already set. Because this is attribute assignment, "last write wins" falls out for free: whatever
`self.cur_test` holds when the test finishes is what `collector.py` records. There is no separate
merge step or precedence logic to get wrong. The same holds for `Omit` (see "Omitting a field"
below). Assigning `Omit` after a decorator-supplied default wins and removes the field, the way
assigning any other value wins and replaces it. "Last write wins" assumes the test body runs once
per test call; see §7 item 6 for the caveat when a `@given`-decorated Hypothesis test body runs many
times per call instead.

### Platform-shipped fields get decorators too

A field being platform-specific rather than harness-level says *where it is declared*, not how good
the ergonomics are. Every field a platform ships gets both representations, as the harness-level
fields do:

- a **declared dataclass field** on the platform's own `TestCaseResult` subclass, so it is
  statically checked, and
- a **`field()`-produced decorator**, exported by the platform, so the common case of a static value
  known when the test is written is a decorator on the method rather than an assignment in the body.

```python
# targets/gradescope.py: declaration and decorator, side by side
@dataclass(kw_only=True)
class GradescopeTestInfo(TestCaseResult):
    tags: list[str] = dc_field(default_factory=list)
    visibility: str = "visible"

tags: FieldDecorator[list[str]] = field("tags", GradescopeTestInfo)
visibility: FieldDecorator[str] = field("visibility", GradescopeTestInfo)
```

Both halves of each decorator line are intentional, and "Keeping the two representations honest"
below covers them. The second argument to `field()` names the class the field must exist on, checked
at import. The `FieldDecorator[V]` annotation supplies the value type, which `field()` cannot derive
on its own.

```python
from crossgrade.targets.gradescope import tags, visibility

class TestArithmetic(HW3TestCase, TestData[ArithmeticTestInfo]):

    @weight(0.05)
    @tags(["arithmetic", "easy"])          # static: known when written
    @visibility("after_due_date")
    def test_addition(self):
        self.assertEqual(2 + 2, 4)

    @weight(0.10)
    @tags(["arithmetic", "hard"])
    def test_division(self):
        if self.submission_history.get("previous_submissions"):
            self.cur_test.tags = ["arithmetic", "hard", "retry"]   # dynamic wins
        self.assertEqual(long_division(97, 5), (19, 2))
```

The two are the same mechanism at different times, not two ways of doing the same thing. The
decorator supplies the value at class-definition time, assignment overrides it during the test, and
"last write wins" resolves them with no extra rules (see "Resolution rule" above).

**What this costs, stated plainly.** Every platform-shipped field now exists twice, once as a
dataclass field and once as a module-level `field()` instance, and the two can drift. The
harness-level fields already had this problem; shipping platform decorators widens it from one list
to one per platform. The next section is how that gets contained.

### Declaring a per-test model

A per-test model is a `TestCaseResult` subclass. The harness ships the base, a platform ships its
own subclass, and a course subclasses whichever it wants:

```python
# a course's own per-test fields, platform-neutral
@dataclass(kw_only=True)
class HW3TestInfo(TestCaseResult):
    attempts: int = 0
    partial_reason: str = ""

# the same course, targeting Gradescope
@dataclass(kw_only=True)
class HW3GradescopeTestInfo(GradescopeTestInfo, HW3TestInfo):
    pass
```

**The diamond in the last class is expected, and there is no way around it that keeps both halves
nameable.** `HW3TestInfo` is the type the course's platform-neutral tests and projections refer to;
`GradescopeTestInfo` is the type Gradescope's chain refers to; a suite that runs Gradescope tests
against the course's own fields needs a class that is both. Mixins were considered, declaring `tags`
and `visibility` on a bare `GradescopeExtras` with no `TestCaseResult` in its bases, and rejected. A
mixin cannot be the declared type of anything, so `GradescopeTestInfo` would stop existing as a name
Gradescope's own transforms could be written against. A mixin is right when nothing has to name the
combination, which is not this case. **`kw_only=True` is required**, because dataclass field order
across a diamond is reverse-MRO and positional construction would otherwise depend on base order.

**One class per platform the course targets is the cost, and it is a class with an empty body.** A
course on one platform writes none of them.

**Redeclaring an inherited field on a per-test model is a mistake by default.** The one routinely
correct narrowing lives on the *model*, not here. A course whose tests are `HW3TestInfo` narrows
`DataModel.tests` to `tuple[HW3TestInfo, ...]` on its own `DataModel` subclass (§3
`projection/models.py`). Redeclaring anything on `TestCaseResult`'s side is possible and has to be
said out loud; see the next section.

### The redeclaration guard

Redeclaring an inherited field silently is a real hazard here, and only partly caught. Measured
against pyright 1.1.411 strict: redeclaring a field with an **incompatible type** is flagged;
redeclaring it with the **same type and a different default** is completely silent. That second case
is the dangerous one, because it looks like a declaration and behaves like an override of a value
the harness or a platform chose for a reason.

So `TestCaseResult` and `RequiredSubmissionFields` carry an `__init_subclass__` guard: a subclass
that declares a field name already declared by any class in its MRO is a `TypeError` at
class-definition time, naming both classes and the field. A class that means to override opts in
explicitly, which turns a silent shadowing into a stated intention:

```python
# tighter than the platform's "visible" default, on purpose
class HW3TestInfo(GradescopeTestInfo, allow_override=frozenset({"visibility"})):
    visibility: str = "after_due_date"
```

The permission is inherited, so a subclass of `HW3TestInfo` may narrow `visibility` further without
repeating the opt-in. The class that made the call is the one that had to say so.

**The guard covers the per-test and submission models, not `DataModel`.** Narrowing on `DataModel`
subclasses is the designed extension mechanism (§3 `projection/models.py`) rather than an accident,
and a guard there would fire on every correct use.

**On Python 3.14 the guard must read annotations through `annotationlib`, not `cls.__dict__`.**
Under PEP 649 annotations are deferred, so `cls.__dict__.get("__annotations__")` returns `{}` and a
guard written the obvious way passes everything silently. Verified. It is the failure mode the guard
exists to prevent, so it would have been invisible.
`annotationlib.get_annotations(cls, format=Format.STRING)` returns the class's own annotations
without evaluating them, which is what the check needs and all it needs.

### Keeping the two representations honest

The two drift directions are not equally bad, and only one of them warrants a mechanism:

- **A decorator with no matching field is broken.** Every legitimate use writes an attribute nothing
  will ever read, and `self.cur_test.tags` is a type error. This one is enforced.
- **A field with no decorator is harmless.** The field still works; you assign it instead. This is
  *not* an error, and must not be. A course's own fields are allowed to have no decorator (see
  above), so a check in this direction would fire on correct code.

**Enforcement is at the declaration site, not by generation.** `field()` takes the class the name
must belong to and validates it at import time against `dataclasses.fields()`:

```python
field("tagz", GradescopeTestInfo)
# TypeError: field('tagz', GradescopeTestInfo): GradescopeTestInfo
#            declares no field 'tagz'. Known: ['tags', 'visibility', ...]
```

Inherited fields resolve, so a course extending a platform's model can mint decorators for
platform-shipped and course-declared fields against the one class. The argument is optional, and
`field("attempts")` stays legal and unchecked. But with a real class always available to name, there
is no reason to omit it now, where the freeform bracket side used to require that escape.

**Generating one representation from the other was considered and rejected.** Generating the
decorators from the dataclass would make them dynamically created module attributes, invisible to a
type checker: `from crossgrade.targets.gradescope import tags` would not statically resolve, so no
autocomplete, no go-to-definition, no signature. That destroys the reason the decorators exist.
Generating the dataclass from the decorators is worse: a computed class is `Unknown` to a type
checker, which forfeits every field check the dataclass model exists to provide, and §3
`projection/models.py` rejects runtime class generation on the same ground. Both directions trade
the benefit for the mitigation. Hand-written and validated beats generated and invisible.

**The value type is annotated by hand, because it cannot be derived.** At runtime the field's type
is recoverable from the class, but there is no static construct that indexes a class by field name
to yield that field's type, so a generic `field()` signature cannot propagate it to the decorator.
The declaration site supplies it through a `Protocol`:

```python
class FieldDecorator[V](Protocol):
    """A decorator factory bound to one field, accepting that field's value type."""
    def __call__[M](self, value: V, /) -> Callable[[M], M]: ...
```

**The harness's own core decorators carry the same annotation**, so a platform author is copying an
established pattern rather than inventing one, and so no shipped decorator is `Any` while the docs
tell everyone else to annotate:

```python
# crossgrade/decorators.py: checked against the harness's own base class
weight:        FieldDecorator[float] = field("weight", TestCaseResult)
display_order: FieldDecorator[float] = field("display_order", TestCaseResult)
name:          FieldDecorator[str]   = field("name", TestCaseResult)
status:        FieldDecorator[str]   = field("status", TestCaseResult)
```

This keeps the duplicated type **next to what it duplicates**: `list[str]` appears twice, a few
lines apart, in one visual block. That adjacency is the real mitigation for the remaining drift,
because a reader sees a mismatch. `@overload`s on `field()` keyed by `Literal["tags"]` were
considered and rejected. They would put every platform's vocabulary in the platform-neutral
`decorators.py` (§3); make it impossible for two platforms to share a field name with different
types, since Gradescope's `visibility` and a future PrairieLearn one would collide with first match
winning and the other silently mistyped; do nothing for course-defined fields; and move the
duplicate from four lines away to another package.

**Omitting the annotation degrades to `Any`, and that is accepted.**
`tags = field("tags", GradescopeTestInfo)` is legal and silently unchecked in its value type. The
name check still fires; only the value type is lost. This is a chosen floor rather than an
oversight. The annotation is worth adding, nothing breaks without it, and no mechanism is spent
forcing it.

**None of this is enforced at grading time.** All of it is static, except the import-time name
check. `@tags("arithmetic")`, a bare string where `list[str]` is declared, runs fine on Gradescope
and produces a wrong `tags` value in `results.json`. The value-type annotation helps a course that
runs a type checker locally and does nothing in the container, which is the same bargain the rest of
the static-typing work makes.

**Decorators are optional for a course's own fields.** Courses that want the sugar mint it the same
way platforms do, with `field()`. The harness doesn't require it, and assigning in the test body
works identically.

**`visibility` at two scopes.** Gradescope's schema has `visibility` per-test *and* at the top level
(§2). The decorator is per-test only, because `field()` is method-scope by construction (§3
`decorators.py`) and the submission-level object isn't a per-test thing at all. Top-level stays
`self.submission.visibility = "hidden"`, ordinary attribute assignment on a dataclass, which is how
every submission-level field is set. Same name, two scopes, two mechanisms. That asymmetry comes
from Gradescope's schema, not from this decision.

### Typing `self.cur_test`: the `TestData[TI]` mixin

`self.cur_test` is statically checked against whatever class it is *declared* to be, which is
ordinary dataclass attribute access with no custom machinery. The remaining question is how a
`TestCase`'s declared type for it becomes the course's own subclass rather than the bare
`TestCaseResult`. The answer is the same one `self.submission` uses: a generic mixin, not a type
parameter on `CrossgradeTestCase`.

```python
class TestData[TI: TestCaseResult = TestCaseResult]:
    cur_test: TI   # declaration only; no value assigned here
```

The default matters as much as the bound. Without it, `class TestFoo(HW3TestCase, TestData)`, with
the mixin named but never parameterized, makes `TI` implicitly `Any`, which accepts every attribute
including typos. The mistake is invisible in the one place the mixin was written to get checking.
With the default, a bare mention means `TestData[TestCaseResult]`, so only the harness's own fields
are accepted and a course field is flagged. Naming the mixin without parameterizing it and omitting
it entirely now mean the same thing, which is what they should always have meant.

`TestData` never holds a real object; its only job is telling the type checker what type
`self.cur_test` should be treated as. `CrossgradeTestCase` builds the actual instance per test, so a
`TestCase` that never mixes `TestData` in still gets a working `self.cur_test` at runtime; a type
checker just sees the bare `TestCaseResult` fields. The mixin buys the static checking. It is not
what makes the feature work.

*(This replaces `GradingData[F]`, which did the same job for a `TypedDict`. The mixin shape, the
bound, the default and the reasoning for all three are unchanged; only what `TI` ranges over is
different.)*

### Sealed models: an undeclared attribute is refused at the write

**What the models want is `__slots__`' semantics**: an instance whose attribute set is fixed by its
class, so a name that was never declared cannot be assigned. What they cannot have is `__slots__`
itself, and the reason is the diamonds §4 "Declaring a per-test model" requires:

```python
@dataclass(kw_only=True, slots=True)
class GSTestInfo(TestCaseResult):  ...       # adds tags, visibility

@dataclass(kw_only=True, slots=True)
class HW3TestInfo(TestCaseResult): ...       # adds attempts

@dataclass(kw_only=True, slots=True)
class HW3GS(GSTestInfo, HW3TestInfo): ...
# TypeError: multiple bases have instance lay-out conflict
```

Verified. Two slotted siblings that each add fields and share a base cannot be merged, and that
merge is what a course targeting two platforms writes. So the layout is unavailable, and the
semantics are what has to be reproduced.

**They are reproduced by a `__setattr__` that is installed at runtime and invisible to a type
checker.** `TestCaseResult` and `RequiredSubmissionFields` inherit `Sealed`, which rejects any name
that is not a declared field of the instance's own class:

```python
class Sealed:
    """Sealed against undeclared attributes. The guard is hidden from the
    type checker on purpose; see below."""
    if not TYPE_CHECKING:
        def __setattr__(self, name, value):
            if name not in _field_names(type(self)):
                raise AttributeError(
                    f"{type(self).__name__} has no field {name!r}; "
                    f"declare it on the model")
            object.__setattr__(self, name, value)
```

**The `TYPE_CHECKING` guard is load-bearing, not stylistic.** A *lexically declared* `__setattr__`
on a base class silently disables pyright's attribute-name check on every subclass. `a.pionts = 1.0`
becomes a legal call to an inherited `__setattr__` taking `str`, with no diagnostic, verified
against a control class that has no such base. Hidden behind `if not TYPE_CHECKING:`, the method
does not exist as far as the type checker is concerned, so `self.cur_test.pionts = 1.0` is still
resolved against the declared fields and still flagged. Both halves fire, on the same line:

```
pyright:  error  Cannot assign to attribute "pionts" for class "HW3GS"
runtime:  AttributeError: HW3GS has no field 'pionts'; declare it on the model
```

**Hiding a runtime behaviour from the type checker is normally a bad trade, and this is the case
where it is not.** The concealed method only ever *narrows* what is legal, so the type checker's
model stays a strict subset of runtime behaviour: everything it permits, the runtime permits.
Declaring `__setattr__` lexically is what would make it believe undeclared assignment is *possible*,
and that is the direction that lies. The block is plainly visible to a human reader at the one place
it exists.

**The field-name set is cached per class.** The check is one frozenset membership test per attribute
write, and `dataclasses.fields()` is walked once, the first time a class is written to.

**Two behaviours fall out that were not the goal:**

- **`functools.cached_property` is unaffected**, because it writes `instance.__dict__[name]`
  directly rather than going through `__setattr__`. Verified. A course may put one on a model, and
  it neither raises nor is mistaken for a stray field.
- **A forgotten `@dataclass` on a subclass is caught at the first write.** An undecorated subclass
  inherits its parent's `__dataclass_fields__`, so its newly annotated attribute is not a field and
  assigning to it raises immediately, naming the class and the attribute. §4 "Every submission model
  subclass must carry `@dataclass`" keeps its discovery-time check, which fires before any test runs
  and is better still. But the failure now has a second, unmissable catch if it ever slips past.

**It raises `AttributeError`, not a `CrossgradeError`.** This is the attribute protocol behaving as
the attribute protocol does, and it is the exception `__slots__` itself raises for the same mistake,
so a course reading the traceback should recognise it without knowing anything about this harness.
It sits outside the `CrossgradeError` hierarchy (§3 `errors.py`) so that a test body's blanket
`except CrossgradeError` does not swallow a typo.

**A freeze-time scan was designed first and then removed, and the reason is worth keeping.** Before
the `TYPE_CHECKING` route was found, the write could not be guarded, so the plan was to detect the
stray name later instead: at the moment `collector.py` freezes each object, compare its `__dict__`
against `dataclasses.fields()` and report the difference, configurable through a
`grading_typo_check` setting on `CrossgradePolicy`. Sealing prevents what that scan detected, so the
scan has nothing left to find. It would walk every object in the run and report nothing, always. It
was also worse where the two differed: it fired after the test body had returned rather than on the
offending line, and it reported `cached_property`'s cached value as a stray field, which the seal
correctly ignores. **`grading_typo_check` went with it**, leaving `CrossgradePolicy` with no
settings at all (§6 item 13).

*(Strictly, a name can still reach `__dict__` without passing the seal, through
`object.__setattr__`, a direct `__dict__` write, or `cached_property`. Every one of those is a
deliberate act, and the mechanism exists to catch typos, which are always plain attribute
assignment.)*

### Compound values: no presupposed shape

A field doesn't have to be a scalar. Since the end product is JSON, a compound field is whatever
JSON-shaped value gets assigned. The harness doesn't decompose it into named sub-attributes or
assume it needs a particular key like `name`. A leaderboard entry, which in Gradescope's
`leaderboard[]` schema has `name`, `value`, and an optional `order`, is assigned directly, in the
shape it needs to end up in:

```python
self.submission.leaderboard.append({"name": "Accuracy", "value": 0.926})
self.submission.leaderboard.append({"name": "Time", "value": 15.1, "order": "asc"})
```

This retires the *original* per-test `@leaderboard(col, order)` decorator and its
`leaderboard_column`/`leaderboard_sort_order`/`leaderboard_value` split. Those baked in an
assumption, fields called "column" and "order", that doesn't generalize. It is the kind of
Gradescope-shaped presupposition that doesn't serve PrairieLearn well, where our own rendering
element defines whatever shape it wants. If a future field needs structure, the same pattern
applies: assign a plain dict or list shaped like the target JSON, or append to one for accumulating
lists. (`leaderboard` reappears below in "`self.cur_test` vs `self.submission`" as an ordinary field
on Gradescope's convenience `GradescopeSubmissionData`, defaulted via `field(default_factory=list)`.
It is a dataclass field rather than a decorator, under the same "no presupposed shape" principle:
the harness never decomposes what gets appended.)

### Omitting a field: `Omit` and `Omittable[X]`

*(Whether this vocabulary belongs on the emitter's `R` rather than on a platform model, and whether
the field-iteration guarantee below survives at all, is §6 item 24. The section is unchanged pending
that.)*

`None` already has a fixed JSON meaning, the literal value `null`, and earlier revisions of this
design took that meaning away by using `None` for "leave this key out of the output entirely." That
is a real capability loss: no field could ever serialize as JSON `null`, because `None` was reserved
for something else. It also broke the principle of least surprise. `None` in Python code should mean
what it always means, not be quietly repurposed by this one harness.

Omission gets its own, distinct value instead:

```python
class _OmitType:
    _instance = None
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

Omit = _OmitType()              # the sentinel; assign it to leave a field out
T = TypeVar("T")
Omittable = Union[T, _OmitType]   # Omittable[str] == Union[str, _OmitType]
```

If a field's value is `Omit` when the emitter reads it, that key and value are left out of the
encoded output. Every other value, `None` included, is written as-is, so `None` serializes to real
JSON `null`, as it would anywhere else.

```python
# GradescopeModel: a platform model, produced by a projection
stdout_visibility: Omittable[str] = Omit   # key absent from results.json
stdout_visibility: Omittable[str] = None   # "stdout_visibility": null, an intended null
```

**This vocabulary belongs to the models the emitter walks, and lives in `emit.py`** (§3 "The output
pipeline"). It used to live in `state.py` and apply to `self.grading` and `self.submission`
directly, which was correct only while those objects *were* the output. They no longer are. A
course's data model records what the course tracks, and a projection decides what reaches the
platform model. "Should this key appear in the encoded bytes" is a question about the model the
emitter walks, one stage later, and putting the sentinel on the course's own fields would ask a test
to answer a question it cannot see the context for.

**A field only accepts `Omit` if its declared type says so.** `Omittable[X]` is not the default for
every field, and that is the point. A field typed as plain `X`, or `X | None` where a real null
state is meaningful, doesn't include `_OmitType` in its type at all, so a type checker flags an
assignment of `Omit` to it before the code ever runs. This is what makes a platform's mandated
fields statically un-omittable: `GradescopeModel.score` and `PrairieLearnModel.score` (§2's one
confirmed hard requirement on each) are declared plain `float`, never `Omittable[...]`, so a
projection that tries to leave one out does not compile.

**A field's default doesn't have to be `Omit` just because its type allows it.**
`GradescopeModel.leaderboard`, for example, stays typed `Omittable[list[dict]]` but defaults to a
real empty list, because the transform that fills it appends. Whether a given omittable field's
default is `Omit` or some real "empty" value is a per-field call, not a rule.

### Diffing student output

Comparing expected output against what a submission produced is the single most common thing a
grading test does, and the feedback it generates is the largest thing the harness ever writes. It
gets its own methods rather than being left to authors to assemble.

**Checking the output and showing a diff are separate.** `add_diff` only records what to show. It never
compares anything for the test, fails it or changes its score. `assert_output` does the usual thing in
one line: compare, add the diff, fail.

```python
def test_total(self):
    result = self.run_student_program(["./total"], stdin="1 2 3")
    self.assert_output(result, "Total: 6")
```

A test that checks several outputs, or compares them in its own way, calls `add_diff` itself. If the
test ends as failed, the student sees the diff, with the expected output in its own block, because a
diff is hard to copy from. `add_diff_even_if_test_passes=True` shows it on a passed test too. A later
diff for the same program run replaces the earlier one. A diff never suggests a score.

An earlier version had `does_out_match`, which returned true or false and also recorded a diff when the
output didn't match. A test that accepted several answers then showed a diff against one the student
didn't need, so the question and its side effect were split.

Later, courses will need options for how `assert_output` compares and how a diff is made, because not
every instructor wants both to go by words. They aren't designed yet.

An earlier design had a test assign `DiffRequest(expected=..., actual=...)`. That repeated what the
assertion already said, and the two could disagree.

**Outputs match if their words match** (ADR 0021). A word is a run of characters with no whitespace.
Spacing marks are still shown in the diff, but spacing alone is never highlighted.

**`hide_expected=True` hides the expected output and the diff from the student.** So does
`hide_details=True` on the program run, since a diff contains both outputs. The instructor still sees
them.

**Diffs have a time limit each and one in total**, 2 and 10 seconds by default. Both are arguments to
`gradescope_standard()` and `prairielearn_standard()`. Diffs are computed after every test has
finished, by a step in the normal chain, so an ungradable run computes none. `Diff_Timeout` can't
provide either limit alone. It applies to one call, and a diff makes one call for each changed pair
of lines: 50 changed lines of 8,000 characters took about 100 seconds with it set to 2. The engine
therefore gives each call only the time left. The other steps are fast, or stop at the same deadline.
When a diff's time runs out, its remaining changed words are highlighted whole and it is marked
approximate. So is one where more than 10,000 characters differ in one pair of words. When the total runs out, each remaining
diff says that it was skipped.

**A diff covers at most 2,000 lines or 200,000 characters per side.** Everything from the first line
through the first difference is kept, then as much after it as fits, because a student can't tell
where things went wrong without what led up to it. If the part before the difference is itself too
long, its middle is cut. A note says what was left out. The match always uses the whole output.

**The engine is two-stage, both stages `diff-match-patch`.** Line alignment first, via
`diff_linesToChars` → `diff_main` → `diff_charsToLines`, with lines equal if their words are. Then
`diff_main` runs on the words of each block of changed lines, taken together so that a word that
only moved to another line isn't highlighted, and on the characters of each mismatched pair of
words. A word can also move past a line that is the same on both sides, so if both sides then have
the same word left over, all the words are matched again without regard to lines. Lines that are the
same still go side by side. So `received` and `recieved` differ only in the two places that show the transposition. Words
with little in common are highlighted whole. This is a structural requirement rather than a
performance fallback, since the two are comparably fast. A flat character diff over whole texts
produces changes that span line boundaries, which cannot be mapped onto a two-column, line-numbered
table with collapsible unchanged runs. It is also far more legible: on about 2,000 lines of real
output the line-first pipeline yields 166 operations where the flat diff yields 2,674 for the same
underlying change.

**`diff_cleanupSemantic` runs on every diff produced.** It costs 0.0% to 0.6% on top of the diff. It
was checked against the whitespace cases that motivate visible-glyph rendering, trailing spaces and
tab-versus-space, and leaves both untouched, so it does not undermine the thing it might plausibly
have undermined.

**A diff that exhausted its budget is marked approximate.** `diff-match-patch` does not fail on
timeout and does not report one. It returns a coarser diff, which at the limit degenerates into
"delete everything, insert everything." Nothing distinguishes that from a real wholesale change, so
a student could be shown a confidently wrong picture with no signal. The engine therefore times its
own calls, and a diff whose deadline passed is flagged in the model, surfaced as such in the
rendering, and recorded in `diagnostics.py`. Detecting it costs a comparison against
elapsed time; not detecting it costs a silent lie, which §5's general preference for loud failure
does not tolerate elsewhere.

**Always diff stdout against expected; show stderr, exit code, and timeout status alongside as
context.** A timeout or too much output raises `StudentProgramError` instead of returning (§8), so a
test that wants a diff in those cases catches it and uses the partial output on the exception's
`result`. Whether the submission crashed, timed out, or exited cleanly never determines *whether*
there is a diff, only what accompanies it. An earlier rule suppressed the diff on a crash, on the
grounds that diffing a traceback against expected output is noise. That reasoning dissolves once
`isolation.py`'s separate capture of stdout and stderr is taken into account, because the traceback
is not in the stream being diffed. A program that dies partway through still produced real output up
to that point, and the discrepancies before the failure are frequently the whole explanation for it.

**The comparison takes the result object, not its text.** Argv, working directory, stdin, exit code,
and timeout status are all already retained on its result object (§3 `isolation.py`), so a test
hands that object over rather than restating any of it. Hand-assembly would let the recorded command
drift from the one that ran, and that is the one field a student needs to be able to trust when
reproducing a failure.

**Passing tests carry no diff unless the test asks for one** with `add_diff_even_if_test_passes=True`.
Any other passing test's payload is its name, its earned and maximum fractions, its status and its `message`, if it has one. This is
what makes the §6 item 4 ladder's bottom rung coherent: a failing test that loses its output degrades
into exactly the shape a passing test already has.

**Collapsing runaway output isn't planned yet.** The length limits above bound its cost, so it would
only make the diff easier to read. If it is built, it runs before diffing. `diff/trim.py` would
collapse a repeated block at the *end* of a submission's output, and only when all three of the
following hold: `isolation.py` reports that the student program was stopped for a timeout or too
much output; the output exceeds a configurable multiple of the expected output; and the **exact**
block, with no discrepancies, repeats N or more times consecutively. All three are needed because
legitimately repetitive output is common. A game that reprints a board every turn will trip a size
check on its own, and only the consecutive-exact-repetition test separates "this program prints
boards over and over" from "this program is stuck." The order is **trim → diff → record**, so the
cost is paid once, in the container that has time for it, and the differ never sees the pathological
input. Trimming is lossy and irreversible, and the instructor cannot recover the removed text
either, so what was removed and why is stated in-band and recorded in `diagnostics.py`.

### `self.cur_test` vs `self.submission`: per-test vs top-level output

Some fields belong inside *this test's* entry in the output, in `tests[]`. Those go on
`self.cur_test`, covered above. Others belong at the *top level* of the whole results JSON,
alongside `tests[]`: leaderboard entries, overall `execution_time`, top-level `visibility` and
`output`, or any custom submission-wide data. Those go on **`self.submission`**.

**The two are now the same kind of object**, differing only in scope and lifetime. Both are mutable
dataclass instances, dot-accessed, with every field declared up front and defaulted. `self.cur_test`
is fresh per test and frozen when that test ends. `self.submission` is one record for the whole run,
frozen when the run ends.

*(An earlier revision made them different by design. `self.grading`, as `self.cur_test` was then
called, was a hybrid with a freeform bracket side, while `self.submission` was a plain dataclass.
The reasoning was that per-test data is spread across many methods, each wanting one-off custom data
with nowhere central to register it. What settled it was noticing that `self.submission`'s side was
already winning on every axis the argument cared about: declare-before-use came free as an
`AttributeError`, typo checking came free from the type checker, and neither needed a `TypedDict`, a
wrapper class, or a runtime backstop. See §7 item 27.)*

**Declaring the submission model.** The harness's own core imposes one field, `message`, for the
reason §3 `submission.py` gives. A platform may ship a *convenience* model on top, which a course
may extend, ignore, or replace:

```python
@dataclass
class RequiredSubmissionFields:
    message: str | None = None   # §5's ungradable path writes here

# --- Gradescope's platform (targets/gradescope.py) ---
# A convenience model, not a requirement: these are the things a course
# targeting Gradescope commonly wants to track, named the way Gradescope
# names them. Adopting it is choosing lock-in, knowingly.

@dataclass
class GradescopeSubmissionData(RequiredSubmissionFields, register=False):
    execution_time: float | None = None
    visibility: str | None = None
    stdout_visibility: str | None = None
    output: str | None = None
    extra_data: dict | None = None
    leaderboard: list[dict] = field(default_factory=list)
```

**There is no `score` field here on any platform, and that absence is the whole idea made
concrete.** Both platforms require a top-level `score` (§2), and an earlier revision imposed one on
every course's schema so the output stage had somewhere to fold the run's total into. Nothing folds
into a course's data model now. A projection computes the total and writes it into the *platform*
model, which the course never declares (§3 "The output pipeline"). What the course declares is what
it wants to **track**. What the platform requires is the projection's problem.

The portable route is to skip the platform models entirely and name your own fields:

```python
# The course's own submission model. No platform vocabulary anywhere in it.
@dataclass
class HW3Submission(RequiredSubmissionFields):
    style_bonus: float = 0.0
    accuracy: float | None = None
```

and then write one chain per platform, each deciding what `accuracy` means there: a leaderboard
entry on Gradescope, a structured field on PrairieLearn, dropped on a target that has nowhere for it
(§3 "Why the data model comes first").

Every field on every class in this hierarchy, platform-owned or course-defined, must carry a
default. Two reasons. The harness always instantiates the winning submission model with **zero
arguments**, since there is no per-run construction call site for course code to supply values
through (see "Attaching the singleton" below). And Python's dataclass inheritance requires that once
*any* field in the combined base-plus-subclass field list has a default, every field after it must
too. Requiring defaults everywhere sidesteps that ordering rule rather than making authors reason
about it.

Because every submission field lives on one submission model regardless of how many `TestCase`s use
it, the cross-class conflict this section used to describe can no longer happen. That was two
classes independently declaring the same submission field, caught as an error at discovery time.
There is one place to declare a submission field now, so nothing is left to collide.

**Attaching the singleton.** `RequiredSubmissionFields.__init_subclass__` registers each
course-authored subclass into a module-level registry at class-definition time, the same import-time
harvesting moment `CrossgradeTestCase.__init_subclass__` already uses for `display_order` (see "Test
display order" below). Every platform-owned class in the hierarchy above opts out of registration
with `register=False`, since none of them is a course's actual submission model. Only a course's own
leaf subclass is. After discovery finishes importing every test module, the harness validates the
registry:

- **Exactly one** registered class → that's the course's submission model.
- **None registered** → the course didn't define one; fall back to the active platform's own default
  submission model, which is `GradescopeSubmissionData` on Gradescope and the bare
  `RequiredSubmissionFields` on PrairieLearn and on a generic deployment (§3 "Platforms").
- **More than one, forming a single inheritance chain** → the leaf, the one no other registered
  class inherits from. This is the ordinary `common/` plus `<platform>/` pair (§3 `submission.py`).
- **More than one leaf** → a discovery-time error naming every offending class. Same spirit as the
  old per-field conflict check, scoped to whole submission models instead of individual fields.

Whichever class wins is instantiated with zero arguments and assigned to
`CrossgradeTestCase.submission`, a class attribute as before, so `self.submission` inside a test and
`cls.submission` inside `tearDownClass` resolve to the same object (see "Class-level aggregates"
below). Every `TestCase` gets `self.submission` for free. Unlike the old decorator-declared design,
no base class has to be inherited for `self.submission` to be usable: the submission model is
attached to `CrossgradeTestCase` itself, once, before any test runs.

**Access is by attribute, not bracket.** `self.submission.leaderboard.append(...)`, not
`self.submission["leaderboard"]`. This is the one place `self.submission` and `self.cur_test` look
different, and the difference is intended. Ordinary dataclass attribute access is typo- and
type-checked by any type checker with no custom machinery: no `TypedDict`, no `Grading[S]` wrapper,
no runtime "did you mean" backstop. `self.submission.stlye_bonus` is an attribute that doesn't
exist, flagged the same way it would be on any other object. The declare-before-use guarantee the
old design built by hand, raising on an undeclared field, falls out for free as an `AttributeError`.
Preserving bracket-notation uniformity with `self.cur_test` here isn't worth it. A hand-rolled
`__getitem__` can't get the same per-key static value-type checking a `TypedDict` gets from a type
checker without `@overload`-per-field ceremony, so it would be worse than what attribute access
already gives for free.

The runner usually computes `execution_time` from wall-clock timing rather than test code setting
it, but nothing stops a suite from overriding it the way it would any other submission field.

A leaderboard stays Gradescope-only in the sense that PrairieLearn has no native feature to render
one. The mechanism, an ordinary field on a data model, is platform-agnostic. Only Gradescope's chain
maps it today, and a PrairieLearn chain over the same model drops it, which is the correct outcome
and needs no declaration to arrange (§3 "Why the data model comes first").

### What a test is worth: `@weight`, sections, and the regular-credit pool

A test declares what it is worth as a **fraction of its enclosing scope**, not as an absolute number
of points:

```python
@weight(0.2)
def test_sorts(self):
    self.cur_test.score = 0.5      # half credit; one scale, everywhere
```

**Why fractions rather than points.** Points force every weight in a suite to be recomputed whenever
a test is added or removed, purely to preserve proportions the instructor stated once. What they
were thinking was "functionality is 70% of this assignment," and points made them re-derive that by
hand every time the test list changed. Fractions state the intent directly. Three further things
fall out, and they are the stronger argument:

- PrairieLearn's chain converts nothing. The computed total *is* the fraction PL's `score` requires
  (§2), so the divide-by-total-points step disappears, and PL's chain is Gradescope's minus
  `denominate()` (§3 `targets/`).
- `score_ceiling`'s `Literal["max_points"]` sentinel disappears with it: full marks is `1.0`, an
  ordinary number, so there is no longer a default that has to be computed by summing across the
  run.
- `self.cur_test.score` becomes a fraction of the test's own weight, which makes test bodies
  weight-agnostic. Changing a test's `@weight` never requires editing the test, which is the same
  maintenance problem one level down.

**`@weight` takes a value in `[0.0, 1.0]`, and anything above `1.0` is an import-time error.** That
bound is chosen, not incidental. `gradescope-utils` spells points as `@weight(n)`, so an author with
that habit writes `@weight(5)` meaning five points and gets an immediate error naming the problem
instead of a silently accepted declaration. A whole-number `@percent(5)` spelling was considered and
rejected for the same reason. It makes the same mistake legal, and it would have been the only
1-to-100 scale in a system where `score`, `score_floor`, and `score_ceiling` all run from 0.0 to
1.0. `@weight(0.0)` is legal and means a test that reports but does not count. It is *declared*, so
it takes no share of the remainder below.

**Undeclared tests split what is left, and the three ways that can go wrong are all startup
errors.** Within each scope, `weighting.py` resolves weights at discovery, before any test runs.
Comparisons with `1.0` allow a difference of up to `1e-9`, because `0.1 + 0.2 + 0.7` is
`0.9999999999999999` in floating point (ADR 0006):

| Condition | Result |
|---|---|
| declared weights sum > `1.0` | **error**: the scope is oversubscribed |
| declared weights sum == `1.0`, undeclared tests exist | **error**: those tests would be silently worth nothing |
| declared weights sum < `1.0`, no undeclared tests | **error**: the remainder has nowhere to go |
| declared weights sum < `1.0`, undeclared tests exist | remainder split equally among them |

The middle two are the ones that matter. Both describe a suite that runs to completion and produces
a plausible-looking grade that is wrong: a test a student can fail for free, or a fraction of the
assignment that silently evaporates. Neither is recoverable by inspecting the output, which is why
they are errors rather than warnings, and why they are raised at discovery rather than at
serialization. The alternative to the third rule, silently normalizing a suite that sums to `0.95`,
was rejected because it turns a typo, `0.15` written as `0.015`, into a quiet rescaling of every
other test in the scope.

**Sections partition the submission into pools, and a section is an object, not a class.**

```python
# platforms/common/sections.py
FUNCTIONALITY = Section("functionality", weight=0.70)
PERFORMANCE   = Section("performance",   weight=0.20)
STYLE         = Section("style",         weight=0.10)

@section(STYLE)
class TestFormatting(HW3TestCase):
    @weight(0.4)
    def test_line_length(self): ...
    def test_naming(self): ...        # takes the section's remaining 0.6

class TestCore(HW3TestCase):
    @section(PERFORMANCE)             # method-level wins over the class
    def test_runs_fast(self): ...
```

The four rules above apply recursively: within a section, its tests' weights are fractions *of that
section*, and must resolve the same way. At the top level, declared sections and un-sectioned tests
compete in one regular-credit pool that must also resolve to `1.0`.

- **`@section` applies to a method or to a whole class**; a class-level `@section` marks every test
  in it, and a method-level one wins over its class, on the same "narrower and more deliberate scope
  wins" principle the CLI/env precedence adopts (§6). A subclass inherits its base's section, so
  inherited test methods land in the *subclass's* section.
- **`MAIN` is the default section**, the top-level regular-credit pool itself, which every test
  belongs to unless a decorator says otherwise. It exists to be nameable: `@section(MAIN)` on a
  method inside a `@section(STYLE)` class promotes that test back out. It cannot be given a `weight`
  or a pool cap, because it is not a section competing in that pool. It *is* that pool, and its
  share is whatever the declared sections leave. Its pool caps are the run-level ones, passed to
  `clamp_extra_credit()` and `clamp_penalties()` (§4 "Totalling the score").
- **Sections do not nest.** Functionality/performance/style is one level deep, and nothing yet needs
  more; nesting would multiply the checks above for a case nobody has asked for.
- **Grouping is not the same as `TestCase` membership**, which is why sections are their own concept
  rather than a class attribute. Authors split `TestCase`s for reasons that have nothing to do with
  grading weight: sharing an expensive `setUpClass`, fixing a different axis (§4 "The four axes"),
  parameterized subclassing, subprocess isolation, file organization. If a section were a class,
  splitting one class into two for `setUpClass` reasons would silently change what the cap applies
  to, with nothing to error on.

**`@penalty` and `@extra_credit` live outside the regular-credit pool entirely.**

```python
@penalty(0.10)
def test_no_banned_imports(self):
    self.assertFalse(uses_banned_import(self.student_dir))

@extra_credit(0.05)
def test_handles_unicode(self):
    self.assertEqual(normalize("café"), "cafe")
```

- Neither participates in the `1.0` validation, and neither may carry `@weight`. Both on one test is
  an import-time error, since each already states the test's magnitude.
- Magnitudes are **relative to the enclosing scope**, like `@weight`: `@penalty(0.10)` inside a 20%
  section costs 2% of the submission. An author wanting a submission-relative penalty puts the test
  in `MAIN`. Consistency was preferred over either fixed choice, since an inconsistent rule would be
  worse than either.
- `self.cur_test.score` remains "the fraction of this test's magnitude earned," so `0.5` on a
  `@penalty(0.10)` deducts 5%.
- **`@penalty` inverts the computed default**: `0.0` on pass, `1.0` (full deduction) on fail.
  `@extra_credit` keeps the ordinary one: `1.0` on pass, `0.0` on fail.
- **Student-facing rendering** reads as the outcome, not the arithmetic. A failed `@penalty` test
  shows `Failed −X points` and a passed one shows `Passed`. The `0 / 0` a naive points rendering
  would produce is meaningless to a student.
- **A section may hold nothing but penalties.** A style section that awards no points but can cost
  up to 10% is a real thing an instructor wants, so a section's `weight` is *optional*. A section
  **with** one participates in the top-level regular-credit pool and must contain at least one
  weighted test; otherwise its share is unfillable, that pool cannot reach `1.0`, and that is a
  startup error. A section **without** one is pure grouping plus its pool caps, as in
  `Section("style", penalty_floor=-0.10)`.

**A platform may override and extend the section table, by name.** `platforms/common/sections.py`
declares the course's baseline; `platforms/<platform>/sections.py` may redeclare any of those
sections with different values and add sections of its own. Merging is **by section name**, so a
platform's file states only what differs:

```python
# platforms/common/sections.py
FUNCTIONALITY = Section("functionality", weight=0.60)
STYLE         = Section("style",         weight=0.40)

# platforms/gradescope/sections.py: functionality carries through at 0.60
STYLE        = Section("style",        weight=0.20)
SPEED        = Section("speed",        weight=0.10)
RESUBMISSION = Section("resubmission", weight=0.10)
```

**This is how a platform-specific test set is weighted, and it needs no new arithmetic.** Selective
import means the discovered test set really does differ per platform (§3 "The course's `platforms/`
package"), so a suite whose Gradescope-only tests hold 20% of the regular-credit pool would
otherwise reach PrairieLearn declaring 0.8 with no undeclared tests to absorb the rest. That is the
third row of the table above: a startup error, correctly raised and impossible to answer. Overriding
the table answers it by letting the instructor **state the weights that apply on each platform**,
rather than declaring a base and a rule for deriving the rest from it.

Every check above then runs unchanged against the merged table: it must sum to `1.0`, and a weighted
section must still contain at least one weighted test. Adding a section without rebalancing is
therefore an error rather than a special case, since common's `0.60` and `0.40` plus a new `0.10`
sums to `1.10`. That is the right outcome: adding a platform-specific section is the moment an
author has to say where its weight came from.

*Merging by name, rather than replacing the file outright, is a deliberate choice.* A platform file
that had to restate every section would duplicate the numbers that determine grades, in a tree whose
other duplication hazard is already called out (§3 "The course's `platforms/` package"). Two files
drifting about what functionality is worth is a worse failure than any it prevents.

**One mechanical consequence: `@section` records the section's *name*.** A test in `common/tests/`
writes `@section(STYLE)` and binds `common/sections.py`'s object, whose `weight` is `0.40`, while
under Gradescope the resolved table says `0.20`. So membership is recorded by name, and **the
resolved table is the single source of truth for a section's weight and its pool caps**.
`clamp_section_pools()` reads caps off that table, not off the objects the decorators captured.
Recording the object instead would silently mis-weight every section a platform overrode, on the one
platform that overrode it.

Falling out of the same rule: **a test whose section the resolved table does not declare is a
startup error** naming the test and the section. That is a common test in `SPEED` on a platform with
no `SPEED`, and the message has to be legible enough to choose between the two fixes: declare the
section on that platform, or move the test into the platform directory where it belongs.

**`weight` is resolved at discovery and read-only after that, the one exception to "last write
wins."** Every other harness-level field stays settable mid-test (§4 "Resolution rule"), because
`collector.py` reads whatever `self.cur_test` holds when the test finishes. `weight` cannot work
that way. The pool arithmetic above is validated across the *whole suite* before the first test
runs, so a test body reassigning `self.cur_test.weight` would invalidate a check that has already
passed, with nothing left to re-run it. The failure would be silent and total: a suite whose weights
no longer sum to `1.0`, discovered by nobody. Assignment to `self.cur_test.weight` is therefore an
error at test time, naming the field and pointing at `@weight`. Reading it is fine and occasionally
useful.

**A resolved `self.cur_test.score` outside `[0.0, 1.0]` is an error**, in all three kinds of test.
Since `score` is a fraction of the test's own magnitude, `1.5` is not "150% of this test" but a
statement the harness cannot act on. It most often comes from a dynamically computed score that
overshot, which is the runaway a performance-scaled test produces: `10 * baseline / actual`,
unbounded above. Left unchecked, that single test silently absorbs other tests' failures and hands
back full marks. The bound the author wants is `min(1.0, ...)` on the line where the formula is
written, and the error is what makes forgetting it loud. This is also the diagnostic that replaces
the per-test ceiling nobody ended up needing; see §7 item 16.

**Why this replaces a per-test `score_floor`/`score_ceiling` rather than motivating one.** Extra
credit and penalties were the two concrete cases anyone could name for finer-grained bounds, and
neither wanted a bound. They wanted a test that sits outside the regular-credit pool, which is what
these decorators give them directly. A per-test *ceiling* could never have delivered extra credit at
all: exceeding full marks is a statement about the run's total, and the run-level ceiling would have
clamped it away whatever a per-test knob said. What remains is bounding a dynamically computed
score, as in `min(1.0, baseline / actual)` on a performance-scaled test, and there the bound is an
expression the author has already written on that line, in the one place a reader looks for it. See
§7 item 16.

### Totalling the score

**Each test's own `score` is the only score computation left in `collector.py`.** It is the fraction
of its own weight that test earned, defaulting to `1.0` on pass and `0.0` on fail if never set, with
`@penalty` inverting that default and `@extra_credit` keeping it (see "What a test is worth" above).
It stays there because it is a per-test default substituting for a value the test body itself could
have set, and there is nowhere earlier for it to live.

**Everything above that is a projection.** The weighted sum, the section subtotals, the pool caps,
the total clamp, and the unit conversion are each a separate transform in the chain (§3 "The output
pipeline"):

```python
start(GradescopeModel)
| apply_weights()                                # score × effective weight, per test
| sum_section_pools() | clamp_section_pools()    # per-section subtotals and caps
| sum_weighted() | sum_extra_credit() | sum_penalties()
| clamp_extra_credit(0.0, extra_credit_ceiling)
| clamp_penalties(penalty_floor, 0.0)
| fold_total()
| clamp_total(total_floor, total_ceiling)
```

Three consequences follow from that, and each replaces a mechanism this section used to describe.

**No `RunResult.total_score`.** The collector computes no aggregate at all, so there is no
harness-computed total sitting in the model for a course to disagree with. A
`RunResult.total_score()` *method*, a pure derived view following the precedent of the display sort,
was considered and rejected for one hole. A view cannot express "the author already set this total,
use theirs," which is the case that makes a total interesting. As a transform it can, because an
author who totals differently substitutes a different `fold_total()`. See §7 item 21.

**The bounds are transform arguments, not policy settings.** `score_floor` and `score_ceiling`
became `clamp_total(total_floor, total_ceiling)`; `extra_credit_ceiling` and `penalty_floor` became
`clamp_extra_credit(...)` and `clamp_penalties(...)`. A bound belongs next to the operation it
bounds, and putting it there removes the coordination problem the run-scoped singleton existed to
solve. A chain is one object, so there is one value of each per run by construction rather than by
validation. `None` on any of them still means "no bound on this side." The two pool caps apply to
their pool's contribution *before* the total clamp applies to the sum, which is visible in the
chain's order rather than stated as a rule. "You can earn at most 5% bonus" and "the total can't
exceed 100%" stay independent statements.

The run-level defaults are the factory's defaults (`total_floor=0.0`, `total_ceiling=1.0`, both pool
caps `None`). A `Section` may still carry its own caps, which `clamp_section_pools()` reads off the
**resolved** section table, the merge of `common/sections.py` with the active platform's keyed by
name (§4 "What a test is worth"), rather than off the section objects the decorators captured. That
tier's mechanics are §6 item 12.

**Nothing "folds into" a submission field.** The old `score_field` question, its `PseudoField[str]`
successor, and the "is this field non-`Omittable`" discovery check all disappear together.
`fold_total()` writes the total into `total_score`, which `DataModel` declares and the type checker
verifies. There is no name for anyone to configure. Gradescope's conversion factor is likewise
`denominate(max_points)`'s argument (§7 item 23).

**A course that sets the total by hand does it on its own data model**, with a field it named, and
its chain reads that field in place of the computed sum. There is no harness-level
`self.submission.score` to overwrite, so the unit hazard the old design carried, where
`self.submission.score = 45` silently meant 4500%, no longer exists at that field, because the field
no longer exists. The `[0.0, 1.0]` rule still governs `self.cur_test.score` per-test, where it is
enforced.

**Rounding happens once, in the emitter, and never in the arithmetic.** Weight resolution routinely
produces repeating fractions, since a 70% section split three ways is `0.2333…` each. So every
intermediate quantity is computed at full precision, including effective weights, per-test
contributions, the running total, the clamps, and the denomination, and only the numbers being
encoded are rounded, to 2 decimals. The visible consequence is worth stating rather than leaving to
be discovered: on Gradescope a student may see three tests at `23.33 / 23.33` whose displayed values
do not add up to the section's `70.00`. That is a real, accepted cost of proportional weighting.
Rounding earlier would trade a cosmetic discrepancy for an arithmetic one that compounds across a
large suite.

### Every submission model subclass must carry `@dataclass`

Subclassing a dataclass does **not** make the subclass one. The subclass inherits its parent's
fields and generated `__init__`, so `__dataclass_fields__` exists and looks right. But a newly
annotated attribute in an undecorated subclass is not a field, and everything that enumerates fields
ignores it:

```python
@dataclass(kw_only=True)
class HW3Submission(GradescopeSubmissionData):   # ← forget this decorator and…
    style_bonus: float = 0.0
```

Without the decorator, `style_bonus` is an ordinary class attribute. Reads work.
`dataclasses.fields()` never sees it, so **no transform can read it and nothing ever emits it**, and
a course's field goes silently missing from results.json.

*(Two things changed since this was written, and neither retires the check.
`cls.submission.style_bonus = 0.8` in `tearDownClass` no longer "works": `Sealed` refuses it,
because an undecorated subclass inherits its parent's `__dataclass_fields__` and `style_bonus` is
not among them (§4 "Sealed models"). So the failure is no longer silent at any point. But it appears
on the first write, which is during the run, and the check below fires before any test starts.
Earlier is better, and a suite that happens never to write the field would still slip past the
seal.)*

This is enforced, not just documented. It cannot be an `__init_subclass__` check: that hook runs
during class creation, *before* decorators are applied, so it would see every submission model as
undecorated. It is instead a **discovery-time** check, on the same pass that already resolves the
registered submission model and validates that it has at most one leaf (§3 `submission.py`):

> `'__dataclass_fields__' in cls.__dict__` is `True` only if `@dataclass` ran on *that* class rather
> than an ancestor. Any registered submission model failing it is a startup error naming the class
> and the missing decorator.

The rule is unconditional. Every submission model must be decorated, not only those that add
annotations, so that the enforced rule and the documented guidance are the same sentence.
`kw_only=True` is the recommended form throughout, since submission models accumulate optional
fields and would otherwise be sensitive to declaration order across the platform/course inheritance
chain.

### Typing `self.submission` to a course's specific submission model: `SubmissionData[Sub]`

Attribute access already gives `self.submission` full static checking against *whatever class it is
currently declared to be* (previous section). The remaining question is how a `TestCase` method's
declared type for `self.submission` becomes the course's actual submission model, `HW3Submission`
with its own custom fields, rather than the bare `RequiredSubmissionFields`.

Adding a second type parameter to `CrossgradeTestCase`, as in `CrossgradeTestCase[F, Sub]`, cannot
solve it, even though that looks like the obvious move. That is the shape §7 item 4 (resolved)
describes. A shared base that fixes `Sub` for every subclass, so it only has to be written once,
necessarily fixes it as one *concrete* instantiation of `CrossgradeTestCase`. Any subclass that then
wants its own `F` has to instantiate `CrossgradeTestCase` a second time with different arguments,
which a type checker rejects as two incompatible instantiations of the same generic class in one
MRO. Renaming the second parameter doesn't change the mechanism. The conflict comes from `F` and
`Sub` sharing one generic origin, not from what either is called.

**The fix is to move `Sub` off `CrossgradeTestCase` entirely, onto a second, unrelated generic
class: a mixin.** Two different generic classes, each instantiated once, never conflict under
multiple inheritance, however they are combined. The MRO conflict above only happens when two
*incompatible instantiations of the same class* meet. Carried to its conclusion the same reasoning
applies to `F`, which is why it moved onto `TestData[TI]` (above), and why `CrossgradeTestCase` ends
up generic in nothing at all ("The four axes of a `TestCase`" below):

```python
class SubmissionData[Sub: RequiredSubmissionFields = RequiredSubmissionFields]:
    submission: Sub   # declaration only; no value assigned here
```

Defaulted for the same reason `TestData` is (§4 "Typing `self.cur_test`"): a bare `SubmissionData`
in a base list means the bare `RequiredSubmissionFields`, so every field access beyond `message` is
flagged, rather than `Any`, which would silently accept anything.

`SubmissionData` never holds a real `submission` object itself. Its only job is telling the type
checker what type `self.submission` should be treated as on whatever class mixes it in.
`CrossgradeTestCase` still supplies the actual object at runtime, attached as a class attribute
during discovery (previous section), and ordinary attribute lookup finds it through the MRO
regardless of which class's annotation the type checker used. A course author uses it like this:

```python
@dataclass
class HW3Submission(GradescopeSubmissionData):
    style_bonus: float = 0.0

class MyAssignmentSubmission(SubmissionData[HW3Submission]):
    pass   # exists only to fix Sub once, shared by every real TestCase below

class TestFoo(MyAssignmentSubmission, TestData[ArithmeticTestInfo], CrossgradeTestCase):
    def test_x(self):
        self.submission.style_bonus = 0.5    # checked: Sub = HW3Submission
        self.submission.stlye_bonus = 0.5    # flagged: no such attribute

class TestBar(MyAssignmentSubmission, TestData[StringTestInfo], CrossgradeTestCase):
    ...
```

`TestFoo` and `TestBar` each pick their own `TI` independently via `TestData[...]`, while both share
`Sub` through `MyAssignmentSubmission`. Nothing conflicts, because `TestData[ArithmeticTestInfo]`
and `SubmissionData[HW3Submission]` are separate generic origins that don't need to know about each
other, and `MyAssignmentSubmission` never has to be declared `Generic[TI]` defensively "just in
case," the way the old `AssignmentSchema` workaround required.

**`CrossgradeTestCase` itself stays platform-neutral, so its own default type for `self.submission`
is the bare `RequiredSubmissionFields`**, not any one platform's submission model. Privileging
Gradescope's as *the* unparameterized default, as an earlier revision did back when Gradescope was
the only fleshed-out platform, would quietly reintroduce the platform bias this generalization
removes elsewhere. The tradeoff is that a `TestCase` inheriting bare `CrossgradeTestCase` and never
mixing in `SubmissionData` gets only the bare base's one field typed, even on Gradescope, even
though the *runtime* object is still whatever the resolved submission model turned out to be.
Attribute access against it still works, as the previous section says; it is just unchecked without
the mixin.

Each platform mitigates this by shipping a ready-made `TestCase` base with the right
`SubmissionData` already wired in, so a course targeting that platform doesn't have to write the
mixin out by hand just to get its own convenience fields typed. That base is a *bundle* of mixins
rather than a class of its own, and which axes it may pre-fill is a question in its own right. See
"The four axes of a `TestCase`" immediately below.

**No runtime backstop is needed.** `self.submission`'s declare-before-use guarantee is Python's own
`AttributeError` in both directions: exact and deterministic on read, and on write too, since
`RequiredSubmissionFields` is `Sealed` (§4 "Sealed models"). There is nothing heuristic left to back
up.

### The four axes of a `TestCase`, and what a bundle may fix

The two sections above each solved one instance of the same problem, arriving at the same shape: a
type a course needs to vary, moved off `CrossgradeTestCase` onto its own generic mixin. Stated once,
in general, there are four independent things that have to reach a concrete `TestCase`, and they
vary along different boundaries:

| Axis | What | Mechanism | Varies per |
|---|---|---|---|
| 1 | submission-level output data (`self.submission`) | `SubmissionData[Sub]`, a generic mixin, plus the registered submission model singleton | assignment |
| 2 | `TestCase`-level behavior config (`class_display_order`) | plain class attribute, inheritance | class |
| 3 | the per-test model (`self.cur_test`) | `TestData[TI]`, a generic mixin | class |
| 4 | platform-provided input data (`self.data`, `self.submission_history`) | plain non-generic mixin per platform | platform |

**`CrossgradeTestCase` is non-generic, and that is the load-bearing decision.** Because it carries
no type parameter of its own, it can sit at the bottom of any combination of bases without
committing anybody's. Every conflict this design has run into, §7 items 4 and 14, traces back to a
type parameter living on the one class every `TestCase` must inherit.

**Uniform rule: the mixins declare types, the harness supplies values.** Neither `SubmissionData`
nor `TestData` assigns anything; each is a bare annotation. `self.submission` is the registered
singleton attached as a class attribute at discovery time, `self.cur_test` is rebuilt per test by
`CrossgradeTestCase.setUp` and seeded from that method's decorators. Omitting a mixin therefore
costs static checking and nothing else. The attribute is still there and still works at runtime.

*(Axes 1 and 3 used to differ in kind. Axis 1 needed a type and an object; axis 3 needed only a
type, because the course declared a vocabulary and the harness owned the data. They are now the same
kind of thing, a course-declared dataclass the harness instantiates, differing only in lifetime.)*

**A bundle is terminal only in the axes it fixes, and that is accepted rather than a defect.** A
generic class may appear in one MRO just once with a concrete instantiation, so a base that writes
`TestData[GradescopeTestInfo]` closes `TI` for every subclass beneath it, permanently. No
arrangement of mixins escapes this, and PEP 696 type-parameter defaults don't either: making an
implicit parameter concrete instead of `Any` *closes* the extension path rather than opening it.

That is worth separating from the *other* use of a default, which this design does adopt. `TestData`
and `SubmissionData` both declare one (§4 "Typing `self.cur_test`"), for the same mechanism read the
opposite way: a default makes a bare, unparameterized mention behave like the empty vocabulary
instead of like `Any`, so a mistake is loud. The consequence, that a base mentioning the mixin bare
is now terminal at that default, costs nothing here only because a bundle wanting to stay open is
supposed to **omit** the axis rather than mention it bare (see the corollary below, and
`PrairieLearnTestCase`). Defaults are rejected as an escape from terminality and adopted as a way to
make forgetting visible. Those are different claims about the same feature. What the four-axis split
buys is not an escape but a choice: the commitment is per-axis and opt-in, where previously reaching
for a platform base to get `submission_history` forced a fixed `Sub` and a fixed `F` along with it.
A course bundle fixes the axes its own `TestCase`s don't need to vary and leaves the rest open:

```python
class HW3TestCase(GradescopePlatformData, SubmissionData[HW3Submission], CrossgradeTestCase):
    """fixes axes 1 and 4; leaves axis 3 open on purpose"""

class TestArithmetic(HW3TestCase, TestData[ArithmeticTestInfo]): ...
class TestStrings(HW3TestCase, TestData[StringTestInfo]): ...
```

**Corollary: a bundle fixes an axis only where it has something meaningful to put there.** Fixing an
axis to an empty default is the one case strictly worse than leaving it out. It pays the full
permanent commitment and buys nothing, and it is worse than nothing, since fixing `TI` to the bare
`TestCaseResult` makes every course-declared per-test field a type error. This is the rule that
decides both platform bundles:

```python
# targets/gradescope.py fixes all four axes. Gradescope has a real
# submission model AND a real per-test vocabulary, so both are worth fixing.
class GradescopeTestCase(GradescopePlatformData,
                         SubmissionData[GradescopeSubmissionData],
                         TestData[GradescopeTestInfo],
                         CrossgradeTestCase):
    pass

# targets/prairielearn.py stays silent on axis 3 on purpose. PL ships no
# per-test fields of its own yet (§4 "Harness-level fields vs. field
# decorators"), so there is nothing to fix it to, and fixing it to the bare
# TestCaseResult would close the axis for every PL course to buy nothing.
class PrairieLearnTestCase(PrairieLearnPlatformData,
                           SubmissionData[RequiredSubmissionFields],
                           CrossgradeTestCase):
    pass
```

A PL course that wants its own per-test model writes
`class TestFoo(PrairieLearnTestCase, TestData[MyTestInfo])` and nothing conflicts, because the
bundle never answered that question on its behalf. If the pl-question-element design (§6 item 1)
later gives PL per-test fields of its own, `PrairieLearnTestCase` can gain
`TestData[PrairieLearnTestInfo]` at that point. Closing the axis is a breaking change for courses
that had varied it, and that is the right moment to weigh it, rather than pre-paying now.

**Every platform exports its pieces individually, not only the assembled bundle.** The platform-data
mixin, the submission model, and the per-test model are each importable on their own, and the bundle
is one pre-made assembly of them. This is what makes the previous paragraph true rather than
aspirational. A course that needs Gradescope's platform data but its own data model imports
`GradescopePlatformData` alone and gives up nothing, and a course that wants Gradescope's per-test
model while varying its submission model writes `TestData[GradescopeTestInfo]` directly. **Bundling
is what makes a class terminal**, so no bundle can be both zero-ceremony and fully open. Shipping
the pieces is what lets each course strike its own balance instead of inheriting ours.

*(Run-scoped **behavior** config was a fifth thing, and not an axis: it never reached a `TestCase`'s
type or MRO at all. It now has no settings left in it; see the next section. The grading *bounds*
are a sixth, and not an axis either. They are arguments to the projection chain, which no `TestCase`
sees.)*

### Run-scoped behavior config: `CrossgradePolicy`

**No settings remain here.** `CrossgradePolicy` was defined to hold run-scoped values that configure
harness *behavior* rather than graded *output*, and it has been emptied from both ends. The four
numeric bounds left first, into the transforms that apply them. `grading_typo_check`, the last one,
left when the models became sealed (§4 "Sealed models"). There is no scan for it to configure,
because there is nothing left to scan for.

```python
# crossgrade/policy.py
class CrossgradePolicy:
    pass          # empty; see §6 item 13
```

**Whether the class and its module should still exist is §6 item 13**, and the answer is now much
closer to "no" than when that item was written. What follows describes machinery that is real,
correct, and currently guarding nothing; it is kept because it is the argued-through answer to
*where a run-scoped behavior setting goes*, and the next such setting should land here rather than
be re-derived. If none appears, this goes.

**The four numeric bounds moved out**, into arguments of the transforms that apply them (§4
"Totalling the score", §3 "The output pipeline"). They were here because they were run-scoped values
with no better home, and the projection stage gave them one. A bound belongs next to the operation
it bounds, and a chain is a single object, so "one value per run" holds by construction rather than
by a registry and a validation pass. What is left is a one-setting singleton, which is why whether
`policy.py` still earns being a module is §6 item 13.

**Registered singleton, same mechanism as the submission model.** `__init_subclass__` records
course-authored subclasses into a module-level registry at import time. `__main__.py` validates at
discovery that at most one exists and resolves it, taking the registered subclass if there is one
and plain `CrossgradePolicy` if there isn't, before any test runs (§3 `policy.py`). Two registered
subclasses is a startup error naming both, not a silent pick. Unlike the submission model there is
no per-platform tier to fall back through, because nothing here is platform-mandated, so the core's
default serves every platform.

**It is not a `TestCase` base, for three separate reasons, any one sufficient.** It isn't a
`CrossgradeTestCase` subclass and appears in no `TestCase`'s MRO, so (a) `unittest` discovery never
collects it as a zero-test `TestCase`, which the old `AssignmentSchema` was; (b) it can't take part
in the MRO conflicts the four-axis split exists to prevent; and (c) it can't be *partially*
overridden by one class in a suite, which is the failure mode that made class attributes wrong for
run-scoped values in the first place. A course reads config from the resolved singleton, never from
`self`.

**Misplacement is an import-time error rather than a no-op, and the departed settings keep their
entry in that check.** `CrossgradeTestCase.__init_subclass__` rejects `grading_typo_check`,
`score_floor`, `score_ceiling`, `extra_credit_ceiling`, and `penalty_floor` on a `TestCase`
subclass, naming the class, the attribute, and where the setting actually lives (§3 `testcase.py`).
This is a *different* guard from the redeclaration guard on the models (§4 "The redeclaration
guard"). One is about config on a `TestCase`, the other about fields on a dataclass, and they never
see the same class. Moving the bounds to the projection stage does not retire the check for them.
`class TestFoo(HW3TestCase): score_ceiling = None` is what a course author writes from habit, it
*looks* like it works, and without the check it silently does nothing. `grading_typo_check` keeps
its entry for a stronger version of the same reason: it does not exist anywhere any more, so an
author who read an older draft gets a message saying so rather than an attribute that sits inert.
The check is also why a per-class tier for these values was rejected outright rather than deferred
(§7 item 16). Adding one would make that line legal again while meaning something different from the
run-level value it is currently a typo for.

**Why a singleton class rather than the alternatives.** A nested config object on
`CrossgradeTestCase` was considered and rejected. It keeps the values in every `TestCase`'s MRO, so
it fixes the ergonomics of grouping without fixing the real defect, which is per-class
overridability of a run-scoped value. Environment variables were rejected earlier, for unchanged
reasons: Gradescope has no way to inject one without rebuilding the image, and it would sit far from
the code it governs. A module-level `configure()` call was rejected because it makes config
order-dependent on imports, where a registered subclass is declarative and validated. The singleton
costs one more registry and one more discovery-time resolution step, the same pattern the submission
model already pays for, which is what makes it cheap to add rather than a new concept. That
reasoning was written when the singleton held five settings; with one left, §6 item 13 asks whether
it still holds.

**`class_display_order` stays a class attribute** and is squarely axis 2: it describes one class's
position relative to others, so per-class is the right scope. It is the only config attribute left
on `CrossgradeTestCase`, which makes for a thin level. Worth noting, since a level with one
inhabitant is not yet evidence that the level needs machinery of its own.

### Class-level aggregates: `tearDownClass`

A test may want to set a field based on an aggregate over every test in its class (e.g. a style
bonus based on how many tests passed) rather than a single test's own outcome. The natural place for
this is `tearDownClass`, which runs once, after every test in the class has finished. But it is a
`classmethod`, so it only receives `cls`, not a test instance, and `self.submission` and
`self.cur_test` as described so far are reached through `self`.

How `self.submission` and `self.test_results` are attached resolves this (§3): neither is
per-test-instance data to begin with, so both live as **class attributes on `CrossgradeTestCase`**,
not instance attributes assigned in `setUp`. Ordinary Python attribute lookup means
`self.submission` and `self.test_results` inside a test refer to the same objects as
`cls.submission` and `cls.test_results` inside `tearDownClass`, with no separate access mechanism
for the class-scope case.

- **`cls.submission`**: the same run-scoped shared object described above. `tearDownClass` can read
  or write it the same way a test method does.
- **`cls.test_results`**: the list of `TestCaseResult`s `collector.py` has already built for this
  class's tests (§3), grouped by class as each test finishes. Because `unittest` always finishes
  every test in a class before calling that class's `tearDownClass`, this list is complete by the
  time `tearDownClass` runs, with no ordering hazard to account for.

```python
class MyTests(MyAssignmentSubmission, CrossgradeTestCase):
    ...

    @classmethod
    def tearDownClass(cls):
        passed = [r for r in cls.test_results if r.status == "passed"]
        cls.submission.style_bonus = len(passed) / len(cls.test_results)
```

`cls.submission.style_bonus` here is an ordinary field on the submission model ("`self.cur_test` vs
`self.submission`" above). `tearDownClass` is not a new kind of mechanism, only another place
`self.submission` and `cls.submission` happen to be reachable.

### The active platform

**The resolved platform is exposed to course code as a module-level, read-only string.**

```python
import crossgrade
from platforms import Platforms

if crossgrade.platform is not Platforms.GRADESCOPE:
    ...
```

The harness used to expose nothing, on the reasoning that a test branching on the platform is what
§1 says tests should not do. That reasoning is still right about *branching* and wrong about
*asking*. A course can already determine the platform without us, through
`Path("/autograder").exists()` or by reading the environment, and the version they write would not
honor §3 `__main__.py`'s resolution precedence. So it would disagree with the harness under a local
root override, which is the case root overrides exist for. The choice was never whether the platform
is reachable. It was whether the reachable answer is the correct one.

**It is module-level, not an attribute on `CrossgradeTestCase`.** The strongest use, `@skipUnless`
and its relatives, is evaluated at class-definition time, where there is no `self` to reach an
attribute through, so `self.platform` could not have served it. Course-written transforms and
helpers, which are not `TestCase`s at all, need the same access for the same reason.

**Resolution must complete before the first course module is imported.**
`from crossgrade import platform` binds at import, so a value resolved later would silently be
`None` in every module that spelled it that way. §3 `__main__.py`'s ordering already guarantees
this, since resolution reads only environment variables and nothing a course module defines. But it
is a requirement here rather than a consequence there, because a later refactor making resolution
lazy would break every `from`-import with nothing to catch it. Reading the value under a bare
`python -m unittest`, where nothing resolved a platform, raises the same actionable error
`CrossgradeTestCase` raises for `self.submission` (§3 `testcase.py`); it never returns `None`.

**It is a plain `str`, and the harness ships module-level constants (`GRADESCOPE`, `PRAIRIELEARN`,
`GENERIC`) rather than an enum.** A harness-owned enum cannot be extended, since Python forbids
subclassing an enum with members, so it would have forced every course targeting a fourth platform
to call itself `generic` in its own predicates. The typo safety an enum buys comes back when the
course declares its own (§3 "The course's `platforms/` package"), which is where the set is actually
known. This is also the reversible direction. Because a `StrEnum` member compares equal to its
string, tightening this value to an enum later would leave every `platform == "gradescope"` working,
while the reverse would break every course that had written `Platform.GRADESCOPE`.

**Documentation should press for sparse use.** Every platform-specific *capability* already reaches
tests through its own mixin below, type-checked, and every platform-specific *rendering* decision
belongs in the projection stage, which branches per target already (§3 "The output pipeline"). A
platform check in a test body is rarely the right tool even now that one is available, and the
author-facing docs should say so at the point they introduce it.

**A `TestCase` mixing a platform-data mixin that does not match the resolved platform is a startup
error.** Left unchecked it is a silent wrong answer of the worst kind:
`GradescopePlatformData.submission_history` defaults to `{}`, so a Gradescope-only suite run under
PrairieLearn produces a confident all-green run against data that was never loaded. Selective import
makes this rare rather than routine, since a mismatched test in `gradescope/tests/` is never
imported under PrairieLearn at all. That is what leaves the check guarding misfiled code.

### Platform-provided input data: `self.data` and `self.submission_history`

Some platforms hand the harness read-only data about the submission or its history that neither the
harness computes nor the test suite produces. It is passed down verbatim from the platform. Here are
two examples, one per platform, with **no shared shape between them**. Unlike `self.submission` and
`self.cur_test`, nothing here attempts cross-platform normalization. This is what resolves questions
3, 7, and 8; see §7.

- **PrairieLearn's `self.data`** holds the contents of `/grade/data/data.json`: `params`,
  `correct_answers`, `submitted_answers`, and whatever else PL includes for the question type in
  play (§2).
- **Gradescope's `self.submission_history`** holds the contents of
  `/autograder/submission_metadata.json`
  ([docs](https://gradescope-autograders.readthedocs.io/en/latest/submission_metadata/)), notably
  `previous_submissions[]`, with timestamp, score, `autograder_error`, and, for the single most
  recent prior submission only, its full results object.

**Both are frozen dataclasses, `PlatformInput` subclasses, and both are the same object the model
carries as `platform_input`** (§3 "`PlatformInput`"). One value, two names. `self.data` and
`self.submission_history` are what a test writes, named to read the way each platform's own
documentation reads. `platform_input` is what a projection reads, named to be the same on every
platform.

```python
@dataclass(frozen=True, kw_only=True)
class PrairieLearnData(PlatformInput):
    params: Mapping[str, object] = MappingProxyType({})
    correct_answers: Mapping[str, object] = MappingProxyType({})
    submitted_answers: Mapping[str, object] = MappingProxyType({})
    # remaining fields to be filled in once verified against PL's data.json docs

@dataclass(frozen=True, kw_only=True)
class GradescopeSubmissionHistory(PlatformInput):
    previous_submissions: tuple[Mapping[str, object], ...] = ()
```

*(An earlier revision made both `TypedDict(total=False)`, bracket-accessed, for two stated reasons:
every field is optional, and PL's own `server.py` hooks pass around a plain dict named `data`, which
a `TypedDict` resembles. Neither survived. Optionality is a default, not a container choice; a
defaulted dataclass field is just as absent-tolerant and reads better at the use site. And the
resemblance argument bought a second access idiom in a design that now has one. `raw` covers the
case it was really protecting, which is a key PL emits that nothing here declares. The `raw` escape
hatch matters more on PrairieLearn than on Gradescope, because `data.json`'s contents vary by
question type where `submission_metadata.json` has a fixed documented schema.)*

These are frozen from the moment they are built, unlike `self.cur_test` and `self.submission`. They
are populated once, from the platform's file, before any test runs, and nothing in a test suite ever
writes to them, so there is no run-stage mutability to preserve and no reason to defer the freeze.
Being statically frozen is also what lets a platform's subclass narrow an inherited field, the same
as on `DataModel` (§3 `projection/models.py`).

Each lives only on its own platform's mixin, not on the platform-neutral `CrossgradeTestCase`. A
Gradescope suite has no `data.json` and a PrairieLearn suite has no `submission_metadata.json`, so
putting either on the shared base would expose a field that is meaningless, or absent, on the other
platform:

```python
# targets/gradescope.py
class GradescopePlatformData:
    submission_history: GradescopeSubmissionHistory = {}

# targets/prairielearn.py
class PrairieLearnPlatformData:
    data: PrairieLearnData = {}
    server_files_course_dir: Path      # see "Filesystem paths a test may use", below
```

**This is axis 4, and it is its own mixin rather than a member of the platform bundle** (see "The
four axes of a `TestCase`" above). Both classes are plain and non-generic, since a platform's input
shape is fixed by the platform and there is nothing here for a course to vary. That is what lets a
course mix one in without taking on any of that platform's type commitments, and it matters more
than it looks. Platform input is often load-bearing rather than decorative: on PrairieLearn,
`self.data` is the *only* source of the submission for any non-file question type. A design where
reaching it required inheriting the full platform bundle would strand every course that customized
its data model. The platform bundles inherit these mixins for convenience, but they are not the only
route to them.

They are populated once per run, at the same discovery-time moment `self.submission` is attached
("Attaching the singleton" above). Each platform's adapter already locates the relevant file (§3),
so populating the class attribute means parsing that file's JSON before the first test runs.

### Filesystem paths a test may use

Instructor tests need to reach files, and the paths they need move between platforms, and between a
deployed container and a local fixture root. The harness exposes them as class attributes on the
same terms as `self.data` and `self.submission_history` above: `Path` objects, **absolute and fully
resolved**, attached once per run at discovery time, before any test runs. Nothing writes them, so
like `self.data` they get no wrapper and no typo backstop. A plain attribute is the whole mechanism.
Being absolute is what makes them immune to a stray `os.chdir` (§3 `__main__.py`).

- **`student_dir`** lives on `CrossgradeTestCase`, so every platform has it. It is **the working
  copy the student program runs in** (§8), which is `/student/submission` when deployed, never the
  directory the platform mounted. Those diverge the moment student code writes anything, which for a
  compiled assignment is the normal case, so exposing only one of the two removes the possibility of
  reading the wrong one. It is always a `Path`, never `Path | None`. On PrairieLearn, a question
  whose student uploaded no files leaves the directory empty rather than absent, because the
  submission arrives in `data["submitted_answers"]` instead. Which of the two to read is a property
  of the question type, and the instructor authoring that question knows which. Making it optional
  would push a `None` check into every test for a case that really means "this assignment type
  doesn't use files." A submission directory that is *absent* rather than empty is a misconfigured
  fixture and fails at startup with an actionable message, matching §3 `__main__.py`'s treatment of
  a root override naming a nonexistent directory.
- **`server_files_course_dir`** lives on `PrairieLearnPlatformData` only, alongside `self.data`.
  PrairieLearn's `<root>/serverFilesCourse/` (§2) holds course-shared material: reference solutions,
  shared library code, and data files too large to duplicate per question. Nothing else the harness
  exposes can reach it. Gradescope has no equivalent, so putting it on the shared base would expose
  a field that is absent on the other platform, the same reasoning §4 applies above to `data` and
  `submission_history`.

**Deliberately not exposed:**

- **The adapter root.** A `root` attribute would be the *least* portable thing here, not the most.
  `GenericAdapter(submission_dir, results_path)` has no root at all, only two independent paths with
  no required common ancestor, so the platform-neutral base would have to synthesize a value that
  doesn't exist. Worse, it reopens the layout coupling the adapters exist to close. With a root in
  scope, `self.root / "student"` is the obvious thing to write, and it is wrong on Gradescope, where
  the directory is `submission`. It fails silently, surfacing as a missing-file error inside a
  grading run. §3 `adapters/` states the rule, that the root locates data a platform hands us and
  never where code lives, and handing tests the root is what would make it violable. It is also
  unnecessary, because every path under either platform's root is already accounted for. On PL,
  `student` and `serverFilesCourse` are named here, `data/data.json` is parsed into `self.data`,
  `tests` is reached through `Path(__file__).parent`, and `results` is withheld below. On
  Gradescope, `submission` is named here, `submission_metadata.json` is parsed into
  `self.submission_history`, and `results` is withheld. If a specific uncovered need appears, the
  answer is a new named attribute on the platform base where a root is a real thing, not a
  general-purpose root.
- **The results directory.** §8 requires results to be written only by the harness, after the run; a
  test writing there either collides with the emitter or is silently overwritten. It stays on the
  adapter.
- **The test-discovery directory.** For an instructor's own data files the correct idiom is
  `Path(__file__).parent`, which is right in cases the discovery root is wrong in. See the
  documentation callout in §3 "Local development workflow" for the full reasoning.

**No platform-name prefixes.** `pl_server_files_course_dir`/`gs_submission_history` were considered
and rejected. These attributes only exist on `PrairieLearnPlatformData` and
`GradescopePlatformData`, so the mixin already carries "platform-specific, not always available,"
enforced by a type checker rather than by convention. A prefix restates the class name inside every
member name, paying that cost at every use site. It also collides with a decision made above:
`self.data` is named to resemble the plain `data` dict PL's own `server.py` hooks pass around, and
`self.pl_data` throws that resemblance away. The real argument for prefixes is that an inherited
member isn't locally legible, since `PrairieLearnTestCase` appears nowhere on the line using
`self.data`. That is true of every inherited member in Python. The answer is the documentation
callout listing which attributes are platform-specific, in one place, rather than the same
information smeared across every use site.

### Test display order

The order of entries in the emitted `tests[]` array is the order tests are shown to students. This
is entirely an output concern. It does not need to match the order `unittest` executes tests in, and
it does not. **`RunResult.tests` itself holds execution order**; the display sort described below is
**`order_tests()`, a transform in the projection stage** (§3 "The output pipeline"). It has been in
two wrong places before: `collector.py` owned it first, and `RunResult.tests_in_display_order()`
owned it next as a derived view. Both were wrong for the same reason the projection stage exists. A
sort is a model-to-model transformation. Putting it on the model made it a step a chain could
silently forget to call; putting it in the collector made it a step nothing could replace. As a
transform it is one entry in a chain, visible where the rest of the output shaping is, and
omissible: the ungradable chain leaves it out so `tests[]` stays in execution order there (§7 item
19).

**The default order is 1-based, by definition position, not alphabetical.** `unittest`'s own
`TestLoader` sorts test methods alphabetically by default, which is not what we want here. Instead,
`CrossgradeTestCase.__init_subclass__` runs at class-definition time, the same import-time
harvesting moment used for submission-model registration above, and assigns each of the class's own
test methods a default `display_order` of `1.0, 2.0, 3.0, ...` based on where they appear in the
source. Methods are matched by `TestLoader.testMethodPrefix`, the same convention `unittest` uses.
It is **1-based** both because it reads naturally, as "test 1," "test 2," and so on, and because it
leaves the range `(0, 1)` free for a course author to insert a test before the first one at `0.5`
without resorting to negative numbers. Position comes from each method's `__code__.co_firstlineno`,
the literal source line it is defined on, rather than from `vars(cls)`'s dict insertion order alone.
That is a more explicit, self-documenting signal, decoupled from how candidate methods happen to be
enumerated.

**To override, use `display_order = field("display_order")`.** It takes a float, seeded the way any
other decorator seeds a default (§"`field(name)`: the per-test decorator factory"), so
`@display_order(2.5)` overwrites that test's definition-based default. Because the default is a
float, an override interleaves safely with undecorated siblings only if it is a plain number. That
is the same "must be mutually comparable with whatever it is sorted against" caveat that applies to
`field()`-based defaults generally, and a non-issue as long as authors stick to numbers, which the
grouping use case below already encourages. `display_order` is meant for method-level use only. Now
that `field()` is method-scope only, since submission fields no longer go through it (see
"`self.cur_test` vs `self.submission`" above), applying `@display_order(...)` to a class is not
something `field()` supports at all, so the old footgun of it silently creating an unrelated, inert
`self.submission` field of the same name no longer exists.

Like every harness-level field except `weight`, `display_order` stays settable mid-test through
`self.cur_test.display_order = ...` rather than locked after discovery. There is no harm in it,
since `collector.py` reads whatever `self.cur_test` holds when the test finishes either way (the
same general resolution rule, §"Resolution rule" above). `weight` is the sole exception because its
value was validated suite-wide before the run started; see "What a test is worth" above.

Because the default is float-based and 1-indexed, an author can group related tests under a shared
integer without renumbering anything else: `2.1`, `2.2`, `2.3` to cluster three tests around where
test 2 naturally sits, or `0.1` and `0.2` to insert tests before the first one.

**Ordering across multiple `TestCase` classes uses `class_display_order`.** Everything above orders
tests *within* a single class, since `display_order`'s default and `definition_index` are both
assigned per class, each starting at `1`. A suite with more than one `TestCase` class therefore has
no defined ordering *between* its classes at all. That is the ordinary case rather than an edge
case; see "Typing `self.submission` to a course's specific submission model" above, where `TestFoo`
and `TestBar` share a submission base while varying `F`. Two classes each produce a first test at
`(1.0, 1)`, a second at `(2.0, 2)`, and so on, which is a total tie on every key the sort has, at
every position, so the classes interleave instead of appearing as blocks.
`(effective_display_order, definition_index)` is well-defined only for a single-class suite.

The fix is two coarser ordering tiers above the test-level keys: **section first, then class.**

**The primary tier is the section** (§4 "What a test is worth"), not the class. Sections are the
grouping a student perceives, as "functionality," "performance," and "style," and they are declared
for that reason. Classes get split for reasons no student sees: sharing an expensive `setUpClass`,
fixing a different axis, parameterized subclassing. Ordering by class first would scatter one
section's tests through the output whenever it spans two classes, which is the same defect this tier
exists to prevent, one level up. A section orders through **`display_order`, a `float | None`
parameter on `Section`, default `None`**, as in `Section("style", weight=0.10, display_order=2.0)`.

**The class tier survives beneath it**, as `class_display_order`, a `float | None` class attribute
on `CrossgradeTestCase` defaulting to `None`. It now orders classes *within* one section rather than
across the whole run. It still earns its place: a section holding two classes has the same
interleaving problem the section tier just solved, and the same answer.

- **Grouping is absolute at both tiers.** Every test of one section is emitted before every test of
  the next; within a section, every test of one class precedes every test of the next. No test-level
  value can move a test across either boundary.
- **Sections and classes that set their order lead**, ascending by value, and **those that leave it
  unset follow**, after every one that set it. Same set-leads, unset-follows rule at both tiers.
- **`MAIN` participates as an ordinary section** with no `display_order` set, so it follows every
  section that declared one. It takes no `weight` or pool cap (§4 "What a test is worth"), but
  display order is not a pool concept and needs no exception.
- **Ties are not an error**, including the entire unset group at either tier, matching the
  test-level stance below. They resolve in a **stable but unspecified** order, in practice
  declaration and import order.

**The default must be `None`, not `0.0`, at both tiers.** Set and unset are distinguishable only if
"never set" is a distinct state from every value an author could legitimately choose, and `0.0` is a
legitimate choice for a course wanting one class or section to sort ahead of another already at
`1.0`. So `class_display_order = 0.0` is a *set* value that leads, while deleting the line entirely
sends the class to the back. A numeric default would collapse the two tiers and silently relocate
any class that had chosen that number for a reason.

**Stable but unspecified, not undefined.** The unset group's order is not promised to course
authors. Author-facing docs should not describe it, and no suite should depend on it. It is still
*deterministic*: the same suite serializes the same order on every run. That is a requirement rather
than an implementation accident, and it follows from §6 item 5's settled constraint that output is
deterministic by default. Nondeterministic ordering would make a results.json differ between two
runs of an unchanged submission, which is what renders golden-file comparison unusable and every
diff noisy.

**One consequence: `display_order` loses cross-class and cross-section reach.** With both groupings
absolute, `@display_order(0.5)` hoists a test to the top of *its own class within its own section*,
not to the top of the run. Reaching the top of the run was only ever possible because the classes
were interleaved to begin with. A suite that wants one test ahead of everything expresses that by
putting it in the section with the lowest `display_order`, in the class with the lowest
`class_display_order`. This is the intended trade. A student reading `tests[]` sees coherent
per-class blocks, which is worth more than the ability to scatter one class's tests through
another's.

**Not a decorator, by choice.** `class_display_order` is a plain class attribute, consistent with
`field()` being method-scope only (see "Override" above). There is no `@class_display_order(...)`. A
section's order is likewise a constructor argument on the `Section` object rather than a second
decorator. `@section(...)` states membership only, so there is one place a section's properties are
declared.

**Sorting and ties.** `order_tests()` produces the final `tests[]` order by sorting on
`(section_rank, class_rank, effective_display_order, definition_index)`. The first two are the
grouping tiers just described, and the two test-level keys order tests only *within* one class.
`definition_index`, the same 1-based definition-order position used for the default and kept even
when `display_order` is overridden, is a pure tiebreaker, never the primary key. When two tests land
on the same effective `display_order`, whether an override collides with another test's default or
two overrides collide, **this is not an error**. The one defined earlier in the source wins the tie,
uniformly, regardless of which of the tied tests was decorated. Take five tests in one class with
defaults `[1, 2, 3, 4, 5]` where the fifth is overridden to `@display_order(3.0)`. Effective values
in definition order are `[1, 2, 3, 4, 3]`. The tie at `3.0` is broken by `definition_index`, since
`3 < 5`, so the original third test displays first, immediately followed by the relocated fifth
test, then the fourth: final order `[1, 2, 3, 5, 4]`. This is a choice rather than a fallback.
Erroring on ties would work against the grouping use case above, where landing multiple tests on the
same or adjacent values is expected rather than a mistake.

**Gradescope's own `number` field, retired.** Gradescope sorts `tests[]` for display using each
entry's `number` field, falling back to array position only when `number` is absent. Confirmed
directly rather than from documentation. The harness no longer ships a `number` field at all; it was
retired in favor of `display_order`, which already solved the same ordering problem without a
second, independently settable sort key that could disagree with it (see "Harness-level fields vs.
field decorators" above). No transform writes `number`, so Gradescope always falls back to array
position, which `display_order` fully controls. The footgun this section used to document, two
competing sort keys silently disagreeing, can no longer occur.

**Execution order is independent of display order, and author-facing docs must say so plainly.**
Because `order_tests()` re-sorts results for display regardless of run order, a test must never
depend on another test having already run, whether through state left behind or ordering
assumptions. That is standard test-independence practice, but worth stating here, since
`display_order` might otherwise read as implying tests literally run in that sequence.

The same warning has a filesystem half worth stating in the same breath. The submission is copied
into `student_dir` **once per run**, not once per test (§8), so anything a test writes into that
directory, or anything the student program it invokes writes, is visible to every test that runs
afterward, in an order nothing guarantees. Once-per-run is the right tradeoff (it is what makes
compiling in `setUpClass` viable), but it means `student_dir` is shared mutable state, and tests
that assume a pristine copy will pass or fail depending on execution order.

## 5. Reliability requirements

- The harness must **never exit without writing a valid results.json**, on any platform, once an
  adapter has been resolved. Any exception during discovery/execution is caught at the top level;
  result is `gradable: false` (PL) / `score: 0` with an explanatory `output` (Gradescope) / the
  generic platform's own equivalent zero/failure state.
- The one exception is **failing to resolve a platform or adapter at all**, as when a generic
  deployment is missing its required configuration. With no known adapter there is no known location
  to write `results.json` to, so this fails fast with a clear error instead of attempting a fallback
  write.
- A **submission fault inside a test body** must not abort the run, unless the instructor declares
  that it blocks grading. That test is reported failed, with output filtered for the student ("What
  the student is told" below), and the remaining tests still run, which is standard
  `unittest.TestResult` behavior.
- **Every other fault** aborts the run and marks the whole submission ungradable: an instructor
  fault, a harness fault, or a submission fault that blocks grading. No partial grade is emitted,
  because a plausible-looking score produced by broken grading infrastructure is worse than no
  score. That means `gradable: false` on PL, `score: 0` with an explanatory `output` on Gradescope,
  where the platform has no `gradable` equivalent and a `0` the student will report is the only
  available signal, and the generic platform's own equivalent failure state. The error is recorded
  in results.json for the instructor, and the student-facing message depends on whose fault it was
  ("What the student is told" below). **What that record contains is `RunResult.ungradable_reason`,
  an `UngradableReason`** (§3 `result.py`); what a partial `tests[]` contains alongside it, and how
  each platform renders both, is §7 item 19.
- **A failed test-module import must halt the run, and reaching that verdict requires an explicit
  check.** `unittest`'s loader catches the `ImportError` and substitutes a `_FailedTest` placeholder
  that errors just like an ordinary test, so nothing about its arrival distinguishes it from a
  submission fault inside a test. The origin rule below happens to land correctly, since the
  traceback's frames are in the loader rather than the working copy, but only by accident.
  `collector.py` recognizes the placeholder by name so the rule holds by design (§3 `collector.py`).
  Without it, one broken import becomes a single failed test and the rest of the suite is graded and
  returned as if it were meaningful. The placeholder also carries a new `ImportError` whose
  traceback has only loader frames. The original traceback survives only as text inside its message
  (verified on 3.14). Attributing a failed import therefore means recovering the original exception,
  not inspecting the one `addError` receives.
- **A container killed by the platform's timeout is the one failure no in-process mechanism can
  report**, since SIGKILL runs nothing: not `runner.py`'s catch, not the emergency writer, not a
  `finally`. The never-exit rule cannot be honored here, and pretending otherwise would be worse
  than admitting it. What *is* guaranteed is a trail. `diagnostics.py` writes incrementally to a
  separate file under the results directory throughout the run (§3), PrairieLearn keeps everything
  under `/grade` in its Jobs Page Report however the container exits (§2), and Gradescope captures
  stdout the same way, so the last entry names the test that was in flight when the kill landed.
  This is a diagnostic guarantee for the instructor and explicitly not a grading one for the
  student. A killed run produces no valid `results.json` and no grade, which is correct.
- **A transform that raises makes the run ungradable, with `phase: "projection"`.** The projection
  stage runs after every test has finished, so there is a complete `RunResult` to record against,
  and the normal chain is abandoned in favor of the ungradable one. `UngradableReason.where` names
  the transform. A course's own transform is course code, and this is the same treatment a broken
  `setUpClass` gets: a fault in grading infrastructure must not produce a plausible-looking grade.
- **Failing to load `PROJECTIONS` goes to the emergency writer**, and no tests run. The ungradable
  chain comes from the same file, so it isn't available. The same applies to a failure importing
  `platforms/__init__.py`, which happens earlier still. Falling back to the shipped ungradable chain
  was rejected, because it would silently replace one the course may have customized.
- **A transform in the *ungradable* chain that raises falls through to the emergency writer**, the
  same as an emitter that raises. There is no third chain.
- **The two-chain shape is what makes the no-partial-grade rule structural.** An ungradable run does
  not execute the normal chain with a flag set; it executes a different chain (§3 "The output
  pipeline"), one containing none of the transforms that total, denominate, or fold a score. Nothing
  on that path can accidentally emit a plausible grade, because the machinery for producing one is
  not in it.
- **An emitter that raises can't be reported by the ordinary path either**, since the machinery that
  would write the record is the machinery that broke. The never-exit rule above is honored by an
  **emergency writer on the adapter** (§3 `adapters/`), which hand-builds its platform's minimal
  shape plus the `UngradableReason` alone, never the `RunResult`, and is itself wrapped with a fixed
  constant blob behind it. `serialization` is therefore a real `UngradableReason.phase`, but one
  only ever produced by that writer, never by `collector.py`.

### Attributing an exception

**An `AssertionError` raised in a test body is always a test failure.** An assertion is the
instructor declaring a graded outcome, so there is nothing to attribute. `self.assertEqual(2, 3)`
and `self.fail("no submission found")` both fail their test, and the run continues. This case is
settled first because it is the overwhelming majority of them, and because an attribution rule that
reached it would be catastrophic. An `AssertionError` raised by an assertion has frames only in the
test file and `unittest`'s internals, never in the submission, so any origin-based rule applied to
it would classify every ordinary test failure in the suite as broken infrastructure.

For **every other exception**, the distinction is *not* `unittest`'s own error-versus-failure split.
That split tracks whether an assertion was reached, not whose fault the exception was, and the most
common non-`AssertionError` in a grading run is *student code raising*. A submission whose `sort()`
throws `IndexError` inside `self.assertEqual(student.sort([]), [])` produces an ERROR under
`unittest`'s classification. Treating that as ungradable would take the single most common shape of
a broken early-assignment submission, refuse to grade any of it, and tell the student to email the
instructor.

Attribution is instead by **origin**, and the harness already knows where student code runs from:
the **working copy** it exposes as `student_dir` (§4 "Filesystem paths a test may use", §8). The
platform's own directory, such as `/grade/student`, is the wrong thing to test against. Nothing
executes from it, so no traceback would ever have a frame there.

**First: does the run continue?**

| Case | Result |
|---|---|
| `UngradableError` or a subclass, from anywhere | halt, ungradable |
| `CrossgradeError`, from anywhere, even with student code in the traceback | halt, ungradable |
| `AssertionError` in a test body, including `self.fail(...)` | submission fault: that test fails, run continues |
| `StudentProgramError` in a test body | submission fault: that test fails, run continues |
| Any other exception in a test body, with student code in the traceback | submission fault: that test fails, run continues |
| Any other exception in a test body, with no student code in the traceback | halt, ungradable |
| Any exception outside a test body, `AssertionError` included: module import, `setUpClass`, `setUp`, `tearDown`, discovery, weight resolution, projection, emit | halt, ungradable |

**Second, for a halt: whose fault was it?** The first row that applies wins.

| Case | Fault |
|---|---|
| `UngradableSubmissionError` | submission, declared |
| `UngradableInstructorError`, or a bare `UngradableError` | instructor, declared |
| `CrossgradeError` | instructor: the harness detected misuse |
| `StudentProgramError`, or student code in the traceback | submission, inferred |
| Innermost remaining frame, ignoring library code, is the course's | instructor |
| Innermost remaining frame, ignoring library code, is Crossgrade's | harness |

**A failed assertion outside a test body is not assumed to be the student's fault.**
`assertTrue(compiled)` in `setUpClass` points at the student and
`assertTrue(reference_binary.exists())` points at the instructor, and the harness cannot tell them
apart. It falls through to the later rows because the two mistakes cost different amounts. Wrongly
sending a student to the instructor costs an email. Wrongly telling them to fix working code leaves
them stuck. `compile_student_program` in `setUpClass` handles this case itself, because it raises
`StudentProgramError` when compiling fails (§8). An instructor who checks compilation another way
raises `UngradableSubmissionError`.

**Four details the tables depend on:**

- **"In a test body" means the test method's own frame is in the traceback.** `unittest` reports a
  `setUp` failure against the same test id as the body, and reports an assertion there through
  `addFailure`, so neither the id nor the callback separates them. The frame does (verified on
  3.14).
- **"Student code in the traceback" includes a `SyntaxError` whose `filename` is in the working
  copy.** A file that fails to parse never runs, so importing it leaves no student frame even though
  the printed traceback names the file (verified on 3.14).
- **It also includes an `ImportError` whose `path`, or an `AttributeError` whose `obj`, is a module
  in the working copy.** For an `AttributeError`, `obj` can also be a class defined in such a
  module, or an instance of one. This covers a student who misnames a required function or method.
  Python raises from the test's own line, so there is no student frame (verified on 3.14). A missing
  submission file, or a student function taking the wrong number of arguments, leaves nothing to
  find and halts as an instructor fault. A test guards against those with `self.fail()`.
- **`StudentProgramError` stands in for the student frame that a separate process can't leave.** The
  harness raises it from its own code, so without this rule a timeout in `setUpClass` would be
  reported as a bug in Crossgrade.
- **The harness's own guards count as library code.** `Sealed` raises a plain `AttributeError`, and
  the redeclaration guard and `field()`'s name check raise `TypeError`, each from a Crossgrade
  frame. Without this, a misspelled field name in a test would be reported as a bug in Crossgrade.

Telling instructor and harness faults apart is best-effort, since a course can pass the harness a
bad value that only fails later. A wrong answer there mislabels the record and changes nothing else,
because both halt and both send the student to the instructor.

For student code, testing *any* frame rather than the deepest one is what makes the common indirect
case work: student code calling into the standard library and raising there still has a student
frame in the traceback.

**`self.fail()` and the two `UngradableError` subclasses belong together, and author-facing docs
should present them as one set.** Each declares an attribution the origin rule would otherwise
infer, and each exists for the case where inference gets it wrong:

- **`self.fail("...")` says *this is the student's problem, keep grading.*** Use it in a test body
  for a fault the instructor detects without an exception ever reaching the submission: a missing
  file, an unparseable answer, a submission that never defined the required function.
- **`raise UngradableSubmissionError("...")` says *this is the student's problem, and it stops
  grading.*** Use it when nothing can be tested, such as a submission that does not compile. The
  message is shown to the student, so it should say what to fix.
- **`raise UngradableInstructorError("...")` says *this is my problem, stop grading.*** Use it for a
  broken environment the instructor detects and names, such as "the reference solution binary is
  missing." It also covers the case the frame rule cannot get right: **an instructor fault that
  happens to occur with a student frame on the stack**. A test calls student code, which calls an
  instructor-supplied helper, and the helper is broken. A working-copy frame is present, so the
  origin rule would score a bug in the course's own grading code as a student failure. Raising
  `UngradableInstructorError` from the helper overrides that. The declared type always wins over the
  inferred origin.

**What the student is told about a failed test.** For a failed assertion, its message. For an
exception, its type, its message, and only the traceback lines from the student's own files. The
full traceback goes to stdout for the instructor, because it can expose test source.

**What the student is told about an ungradable run.** Every message says that no grade was produced
and that any `0` shown is not a grade. The rest depends on the fault:

| Fault | Message |
|---|---|
| submission, declared | the instructor's own message, and to fix it and resubmit |
| submission, inferred | the exception's type and message, the student program's details for a `StudentProgramError` (§8), to fix it and resubmit, and to contact the instructor if they believe their code is correct |
| instructor or harness | that this is not the submission's fault, and to contact the instructor |

The full traceback goes only to the instructor, in stdout and in the hidden test entry (§3
`targets/`), since it can expose test source. For a harness fault, the instructor's record also says
that this looks like a bug in Crossgrade and should be reported there.

**`UngradableError` derives from `Exception`, not `BaseException`, and that has a documented
consequence.** Deriving from `BaseException`, the `SystemExit` and `KeyboardInterrupt` treatment,
would make the signal unswallowable by ordinary defensive code. It was considered and rejected as
disproportionate. The scenario it protects against is student code calling instructor-supplied code
that is itself broken *and* wrapped in a blanket handler, which is not a pattern courses write. The
cost of an ordinary `Exception` is that this swallows the signal:

```python
try:
    result = student.process(data)
except Exception:
    self.fail("your process() raised")      # ← also catches UngradableError
```

So **author-facing docs state the ordering rule**: in a test that catches broadly, re-raise the
harness's own exceptions first.

```python
try:
    result = student.process(data)
except (UngradableError, CrossgradeError):
    raise
except Exception:
    self.fail("your process() raised")
```

Both names appear because both can surface inside a test body. `UngradableError`, through its two
subclasses, is the instructor's deliberate signal; `CrossgradeError` is the base class of the
harness's own raised errors (§3 `errors.py`), several of which fire during a test rather than at
startup: assigning to the read-only `self.cur_test.weight`, or a `self.cur_test.score` outside
`[0.0, 1.0]`. *(A typo'd field name is pointedly not one of them. `Sealed` raises a plain
`AttributeError` so that a blanket `except CrossgradeError` cannot swallow it; see §4 "Sealed
models".)* A blanket handler converts any of them into a student failure just as readily.

**Documentation is the whole mitigation here, and no mechanism enforces it.** A backstop was
designed and rejected. `UngradableError` would record itself at construction, and `collector.py`
would halt the run on finding a signal that never reached it, catching the swallowed case for
authors who don't follow the ordering rule. It was rejected for breaking ordinary exception
semantics in two ways a Python author is entitled to rely on. Constructing an exception would have
acquired a side effect, so `UngradableError(...)` would no longer be inert. And catching one would
no longer *handle* it: `except UngradableError:` would run the handler and then be overridden, which
is not what `except` means in Python. Both costs land on every course that uses the harness
correctly, to protect the one that doesn't, and a grading framework that quietly redefines
`try`/`except` for its own exceptions is a worse failure mode than the one it prevents. This is the
rare case in this spec where a silent failure is accepted rather than engineered out. The mitigation
is that the ordering rule appears in author-facing documentation wherever `UngradableError` does.

A `@penalty` test follows the same rule and therefore **deducts nothing when a submission fault
raises an exception**. It scores `0.0`, the same as a pass. Taking points for an exception is only
defensible when the exception is evidence of the violation the test checks for, and an arbitrary
crash is not.

## 6. Open questions / future work

1. **The PrairieLearn results element: built.** Called the "custom `pl-question-element`"
   elsewhere in this spec. It is `prairielearn/flexible-autograder-results/`, and the README there
   documents its format. ADR 0019 (it has its own format) and ADR
   0020 (one main template with partials) have the main decisions and reasons. The rest of what was
   agreed in December 2026:

    **Default layout.** There are three collapsible regions: header, tests and footer. A region with
    only a title shows no collapse control, and an empty region doesn't appear. The header's title
    is followed by the score even when collapsed, as in `Score: 20/20 (100%)`. Default titles are
    "Score", "Test Results" and "Footer", and a test without a name is "Test 1", by its position. A
    collapsed test shows a check mark or an X, `[1/1]` and its name.

    **Contents.** The header and footer have a title, a body and images. The tests region is a list
    of tests and test groups, and a group can't contain another group. Both can have a
    description, a message, images and a list of program runs. A program run can have a command,
    stdin, stdout, stderr, a return code with a short explanation, expected output and a diff. With
    several program runs, each is collapsible and only the last starts open. Images are data URLs
    and aren't compressed further, since image formats already are.

    **Pass or fail.** `status` decides. Without it, the element compares points earned to points
    available. Without those, it shows no icon.

    **Text.** Bodies, descriptions and messages are plain text unless marked as Markdown or HTML.
    Everything in a program run is always escaped.

    **Hidden data.** A region, test group, test, program run or single value can be hidden. The
    student's page leaves out hidden tests and test groups and says that hidden tests exist. Other
    hidden items keep their label and say they are hidden. A hidden failure doesn't open its test
    group on the student's page, because that would reveal it. The manual grading page shows
    everything, labeled as hidden from students.

    **When something goes wrong.** An ungradable run shows "Not graded" and the reason, without the
    tests. The manual grading page adds the traceback and the tests that finished. `at_fault` is
    `submission`, `instructor` or `grader`. Unless it is `submission`, the student is asked to
    contact their instructor and include the page's URL. The same request appears for a failed
    grading job, results the element can't read, and a missing required field. For a missing field,
    the student still sees the score, and the manual grading page names the template and the field. A
    broken template or missing partial is PrairieLearn's normal error.

    **Attributes, all optional.** `template` and `directory` choose the main template, and
    `<partial name="..." file-name="..." directory="...">` inside the element supplies a partial.
    A partial's `directory` defaults to the element's. The directory names are the ones
    PrairieLearn's `pl-template` uses. `header-expanded`, `tests-expanded` and `footer-expanded`
    default to true. `open-tests` and `open-test-groups` are `failed` (the default), `all` or
    `none`. `show-contact` defaults to true, and `contact-email` adds an address.

    **First version.** The element, a page documenting its format, automated tests, example results,
    and a question in a real course that can show each example. Diffs are included, using handmade
    examples and the look of `exploring_ideas/diff-demos/diffview/`.

    **Separate work in Crossgrade.** Built: the PrairieLearn adapter, chain and emitter, and an
    optional `max_points` for PrairieLearn, for display only. Not built: `hide_details` accepting names, such as
    `{"stdin"}`, where hiding the expected output also hides the diff; this changes ADR 0018
    (students see how their program was run). For a passed test, sending only its name, points,
    description and message.
2. **Helper methods for common workflows**: no concrete list yet. Revisit once enough real tests
   exist to show which patterns recur often enough to warrant a shared helper, rather than guessing
   upfront.
3. **HTML diff rendering: the presentation direction was chosen and kept, and the engine underneath
   was replaced.** The original survey covered stdlib `difflib.HtmlDiff`, `ocdiff`,
   `diff-match-patch`, and Pygments' `DiffLexer`, with demos in `diff-demos/comparison.html`. None
   of them combined the three things student-facing feedback needs: character-level highlighting,
   visible whitespace, and collapsible context. So a custom renderer was built,
   `diff-demos/diffview/diffengine.py`, plus prev/next navigation, approved as the direction in
   `diff-demos/diffview/diffview.html`. The presentation half of that decision stands unchanged and
   is now specced as `targets/gradescope_html.py` (§3).

    **What was wrong was treating that survey as also settling the engine.** The libraries were
    rejected on *presentation* features, and "stdlib-only, no dependency" was then carried over as a
    virtue it had not earned (§3 "Python version"), leaving `difflib.SequenceMatcher` doing the
    actual comparison. That has worst-case behavior nobody had measured. Character-level diffing is
    quadratic, taking 9.2s on a single 8,000-character line and 37.8s at 16,000, which is past
    PrairieLearn's default 30s timeout on *one line* of student output. A per-line length cap does
    not bound it either, since 2,000 changed lines of 500 characters each take 58s with every line
    under the cap.

    Resolved by splitting the layers: presentation stays custom, comparison moves to
    `diff-match-patch` (§4 "Diffing student output"). The same cases become 0.000s and 0.012s
    respectively. `Diff_Timeout` limits only one call, so the engine still needs its own deadline
    for a whole diff (§4 "Diffing student output"). `myers` was evaluated and rejected. Its
    implementation copies the full accumulated edit history at every step of every diagonal, making
    it roughly O(D²·N) rather than the O(ND) Myers is. So wholly-wrong output, the single most
    common failing submission, takes 83.5s at 1,000 lines where `difflib` takes 0.000s. That is a
    verdict on the package, not the algorithm. `ocdiff` is ruled out separately and permanently by
    §3's pure-Python constraint.

    Still provisional: the name `diffview`, and the move of the prototype under `crossgrade/` with
    real expected-vs-actual input rather than the hand-built examples in
    `diff-demos/diffview/examples.py`.
4. **PrairieLearn's 1MB `results.json` limit (§2): strategy resolved, two constants pending real
   student data.** Exceeding the limit is not a degraded outcome but a total one. PrairieLearn
   reports an error and the submission gets no grade (§2). Four mechanisms, in the order they apply.

    **Ship structure, not markup.** The original framing assumed rendered HTML would be transported.
    It should not be. HTML expands its input 5 to 9 times before JSON escaping, and 81% of the bytes
    in a rendered diff are markup rather than content. PrairieLearn's schema is ours (§2), so it
    receives the diff model and the element renders it; only Gradescope, whose `output` is a
    mandated string, receives HTML (§3 `targets/`).

    **Compress with lzma, and only when the payload would otherwise not fit.** Lossless reduction
    always precedes lossy reduction. The codec is not interchangeable. Zlib's 32KB window cannot see
    across two large fields, so it charges nearly full price for the expected output alongside the
    student's: 122KB against 61KB at 2,000 lines of 200 chars. Lzma's window spans both and
    **deduplicates them, making the entire expected output cost +104 bytes** on a real 447-line
    transcript. That is 2.3 times better, and it removes any temptation to omit the expected output
    to save space. Compression is applied whole-document, the encoding is recorded in
    `results.json`, and a decoder ships with the harness (item 6) since PrairieLearn allows
    downloading a student's `results.json`.

    **The payload cost of precomputed diffs is real but small.** A diff is an expansion of its
    inputs, so shipping one costs 3 to 17 times raw output when each test is compressed in
    isolation. That is not how `results.json` is written. Compressed as one document, cross-test
    similarity cuts the gap to 2.7 times, because every test in an assignment produces the same
    *shape* of output and diff metadata is more repetitive across tests than the output is: a
    6.8-times cross-test gain against 2.2 times. In absolute terms, a 20-test assignment with
    **every** test failing at about 2,235 lines each is **33KB, roughly 3% of the budget**. The
    ladder below is therefore a backstop against unbounded output, not a routine path.

    **The degradation ladder.** Baseline: failing tests carry their full diff, passing tests carry
    name, earned and maximum fractions, and status (§4 "Diffing student output"). If that does not
    fit: **(1)** compress; then drop the largest diffs, one at a time, with a note; **(2)** drop the
    whole output of the failing test, or the runs a test group shares, with the largest output, and
    repeat until the rest fits, so a test that loses its output degrades into the shape a passing
    test already has, plus a note; **(3)** only if a single test alone still exceeds the budget,
    truncate within it *from the end*, at the end of a program run, preserving the prefix.

    Two things the ladder pointedly does **not** do. It never drops interior unchanged context,
    which was the obvious first cut and is the wrong one. On a real Battleship transcript, cutting
    to 3 lines of context either side saves 640 bytes and leaves a student unable to tell which
    turn, whose board, or which phase they are looking at. A test whose context has been stripped
    contributes nothing actionable, so dropping *whole tests* and keeping the remainder intelligible
    dominates. And it never drops structural fields. Name, score, and status are about 200 bytes per
    test, roughly 5,000 tests per megabyte, and they are the grade itself.

    Cutting the middle of a long diff (§4 "Diffing student output") is a limit on one diff, applied
    before this ladder. It happens only when the text before the first difference is too long by itself.

    **Still open, and not guessed at**: the truncation depth at rung 3, and the size multiple plus
    repetition count `diff/trim.py` requires (§4). Both are thresholds that want real student output
    to calibrate against; both are cheap to change later, unlike the structure above.

    **Two parts of this item have since been pulled out of it, and one premise it does not state has
    been identified.** The ladder was briefly something a course opted into. It now always runs on
    PrairieLearn, because losing some output is better than losing the grade. The
    compression and size-limit mechanisms are being generalized to every platform and made
    switchable, as item 18. And the unstated premise: **all of this assumes the custom element of
    item 1.** Shipping structure rather than markup assumes a renderer that understands the
    structure, and compression assumes one that can decompress, which PrairieLearn's default
    external-grader renderer cannot. The strategy above is contingent on item 1 in a way the four
    mechanisms do not admit.
5. **Golden-file comparison of results.json: deferred, with the enabling constraint locked in now.**
   There are two plausible consumers. The harness's own tests, where a fixed `RunResult` plus a
   chain and its emitter produce these exact bytes, which is cheap and high-value since transforms
   are pure and emitters deterministic. And a course author's CI, where `fixtures/off_by_one` yields
   3/5 with tests 2 and 4 failing, catching the case where editing one test silently changes
   another's outcome. What is not decidable yet is the comparison itself. Whole-file exact match is
   brittle in ways that need real output to judge: tracebacks in `output` carry line numbers that
   shift whenever the instructor edits the test file, which is when a spurious diff is most costly,
   and the HTML diff renderer (item 3) can emit a great deal of markup into a field meant for human
   eyes. A usable feature needs a normalization and masking layer, and *what to mask* is the entire
   design problem. The plausible alternative, comparing a projection instead, taking per-test
   `name → (status, score)` plus the submission total, is stable by construction and probably closer
   to what an author cares about, but it is not a golden file at all. It is a small assertion API.
   Choosing between them before seeing what real results.json noise looks like would be guessing.
   **What is settled now** is that output is deterministic by default (§3 `targets/`), which keeps
   either path open and cannot be retrofitted cheaply later.

6. **The local-development commands: their shape, their behavior, and whether they should exist at
   all.** §3 "Local development workflow" writes its examples as a `crossgrade local` subcommand,
   but that spelling was never argued for, only assumed while working out the underlying
   capabilities. The prior question is whether a dedicated CLI earns its place.
   `python -m crossgrade` with a root override already covers both producing a results.json and
   debugging under a launch configuration, since every local run now goes through the harness
   entrypoint, editor test-explorer integration having been dropped (§3 `testcase.py`). What is left
   over is scaffolding, meaning copy the fixture tree, create `results/`, and report where things
   landed; the debug escape hatches; and, new since this item was written, **a decoder that takes a
   `results.json` path and writes out its decompressed contents** (item 4). An instructor needs that
   last one because PrairieLearn lets them download a student's `results.json`, and lzma-compressed
   fields are not readable by eye. That third capability shifts the balance toward a real command.
   Scaffolding and debugging are things an instructor does *while developing*, but decoding is
   something they do while *supporting a student mid-term*, at a moment when "copy this three-line
   script" is a worse answer than a command that already exists. That is enough for a small CLI, or
   possibly flags on `python -m crossgrade`, or a documented three-line script instructors copy. The
   case for folding it into `python -m crossgrade` is stronger now that nothing else drives a local
   run. Worth deciding before writing `local.py`, since the answer determines whether that module is
   a command or a library function.

    Two specific behaviors, one settled and one still open:

    - **Precedence between CLI flags and environment variables is settled, conditional on there
      being flags at all: the conventional order, adopted verbatim.** Highest to lowest, that is
      command-line flags, then environment variables, then a config file if one ever exists, then
      built-in defaults. This is what AWS CLI, kubectl with `--kubeconfig` over `KUBECONFIG`, Docker
      with `--host` over `DOCKER_HOST`, Terraform with `-var` over `TF_VAR_`, and git all document.
      The principle behind it, that narrower and more deliberate scope wins, lines up with how the
      harness already splits these channels. Env is how a *platform* configures a run, through
      container entrypoints and a launch configuration's environment block. Flags are how a *human*
      configures one invocation. The known exceptions to this convention, where env outranks flags,
      such as `NO_COLOR`, all involve an operator overriding a hardcoded script, which nothing here
      does. No conflict arises in production either way, since the deployed entrypoints pass no
      flags.

        One consequence to honor rather than discover later: **boolean flags need both polarities.**
        With `CROSSGRADE_DEBUG=1` set in an instructor's launch configuration and flags outranking
        env, `--no-catch` alone can't express "not this run." There must be a `--catch` to turn it
        back off, or env silently wins for that setting and contradicts the stated order.
        Separately, the §3 `runner.py` safety gate, where the catch can't be disabled unless a root
        override is in effect, is a hard constraint rather than a precedence rule. It applies
        regardless of which layer asked.

    - **`--submission` supplied alongside `--platform prairielearn`.** The overlay is
      Gradescope-only by design, since a PL submission isn't necessarily a directory (§3). Accepting
      and ignoring it would be the quietest possible wrong answer: an instructor believing they
      swapped in a broken submission while grading the one already in the fixture. It must be a hard
      error, whatever the commands end up looking like.

7. **Which `output_format` best renders a traceback on Gradescope.** The choice is `text`, `md` or
   `ansi`, for the hidden entry an ungradable run adds. Settle it against real crash output while
   writing the Gradescope chain, not against a mock now. *(This item used to ask about two behaviors
   the ungradable projection rests on (§7 item 19, §3 `targets/`). Both are now confirmed by
   observation. An instructor sees tests marked `visibility: "hidden"`, and sees stdout when
   `stdout_visibility` is `"hidden"`, under the heading "Autograder Output (hidden from students)".
   The second was checked with `exploring_ideas/ghcr-pull-probe/` on 2026-12-25, as an instructor
   only. The student's view is still to be checked, in issue #6's manual check.)*

8. **How PrairieLearn renders `@penalty` and other point-denominated feedback.** The settled
   Gradescope rendering for a penalty test is `Failed −X points` on failure and `Passed` on a pass
   (§4 "What a test is worth"), which is straightforward there because Gradescope's results.json
   carries real points. PrairieLearn's does not. The harness emits a fraction from 0.0 to 1.0, and
   PL's point value lives in `infoAssessment.json`, outside anything the grading container can see.
   So the PL-side wording of the same feedback is undecided: a percentage such as `Failed −10%`, a
   fraction of the question, or something the element computes from data the harness doesn't have.
   This belongs to the custom `pl-question-element` design (item 1) rather than to the projection,
   and is recorded here so it isn't mistaken for settled by the Gradescope half being settled.

9. ~~**Precedence between `message` and Gradescope's per-test `output`.**~~ **Dissolved; see §7 item
   20.** The question presupposed two writers to one field: a harness-level `message` a test sets,
   and a Gradescope `output` string the output stage composes. Neither premise survived. The
   per-test `message` is retired (§4 "Harness-level fields vs. field decorators"), and `output` is a
   slot on `GradescopeModel` that `to_gradescope()` fills, not a field a test assigns. There is one
   writer, so there is no precedence to arbitrate. Recorded as dissolved rather than deleted,
   because "which of these two wins" was the wrong question, and why it was wrong is the point.

10. **Whether Gradescope enforces any `results.json` size limit is unverified.** *(The emit-stage
    reduction policy itself is settled and is not part of this item. PrairieLearn runs the §6 item 4
    ladder, Gradescope runs nothing, and if a Gradescope ceiling turns up the stage already exists
    and needs a constant. See §3 "The output pipeline.")* No limit on the whole file has been hit in
    practice across prior use, and none is documented. Gradescope's own script does cut any single
    `output` longer than 100,000 characters (§2). That is evidence, not a contract, and it is
    recorded here as an observation rather than folded into §2's platform facts, which are reserved
    for things verified. The asymmetry it produces is load-bearing in item 4. PrairieLearn has a
    hard limit and an escape hatch, since the schema is ours, so it can carry structure rather than
    markup, plus compression. Gradescope has neither a known limit nor an escape hatch, since
    `output` is a mandated string the platform renders. So if a Gradescope ceiling does turn out to
    exist, item 4's Gradescope half needs revisiting rather than a constant adjusted.

11. **What to call the two routes through `targets/`, now that a bundle's name has to signal
    lock-in.** This is a *naming* question with a real design consequence behind it, so it is worth
    stating in full rather than as "pick a word."

    There are two ways a course can use the output pipeline (§3). **Route A** is adopting a shipped
    bundle: use `GradescopeSubmissionData`, `GradescopeTestInfo`, `gradescope_standard()`, and
    `GradescopeTestCase` as they come. No ceremony, and the suite is tied to Gradescope, because the
    field names in the course's own tests are Gradescope's field names. **Route B** is declaring a
    data model of the course's own and writing one chain per platform. More setup, and the tests are
    portable.

    Route A's names are settled. They carry the platform's name, which is the signal wanted: writing
    `GradescopeSubmissionData` in your own test suite should read as a commitment. What has no name
    is **Route B**, and it needs one because it is the route the harness's own goal (§1) points at,
    and it currently has to be described in a sentence every time. Candidates run from the plain
    ("portable data model," "your own model") to the structural ("the model-first route"). Also
    unresolved: whether the shipped Route A pieces should be *documented* as examples of Route B
    rather than as the default, since reading them is the fastest way to learn how a chain is built.

    Not decided now. Naming this well needs the author-facing documentation to exist first. The name
    has to work in the sentences that will use it, and none of those sentences are written.

12. **Section-tier aggregation mechanics.** That there *is* a section tier is settled:
    `clamp_section_pools()` and `sum_section_pools()` are transforms in the shipped chains (§4
    "Totalling the score"), a `Section` may carry its own `extra_credit_ceiling`/`penalty_floor`,
    and `TestCaseResult.section` records membership (§3 `weighting.py`). What is not worked out is
    the arithmetic in the middle. Concretely: does a section's subtotal get clamped before or after
    its own extra-credit and penalty pools are folded in; does a section without a declared
    `weight`, meaning pure grouping plus caps (§4 "What a test is worth"), participate in the same
    transform at all or need a separate one; what intermediate model carries per-section subtotals
    between `sum_section_pools()` and `roll_up`; and does a section-level cap compose with the
    run-level cap of the same name, or does the narrower one win. Each has a defensible answer, and
    none is forced by anything already decided, which is why guessing now would only create
    something to unpick.

13. **Whether `policy.py` still earns being a module, now sharpened to "does an empty singleton earn
    one."** `CrossgradePolicy` holds **zero** settings (§4 "Run-scoped behavior config"). The four
    numeric bounds moved into transform arguments, and `grading_typo_check` was deleted outright
    when the models became sealed (§7 item 30). Deleted, not moved: there is no scan left for it to
    configure. The registered-singleton machinery behind it, meaning `__init_subclass__`, a
    module-level registry, a discovery-time resolution and at-most-one check, plus an entry in
    `CrossgradeTestCase.__init_subclass__`'s misplacement guard, was justified by holding five
    run-scoped values and now guards nothing.

    Deleting it is the obvious call and is *not* obviously right, for one reason. The machinery is
    the argued-through answer to a question that will recur: where does a run-scoped behavior
    setting live, given that a `TestCase` class attribute is per-class overridable and therefore
    wrong (§7 item 15)? Delete the module and the next such setting gets re-derived, quite possibly
    onto a `TestCase` base, which is the defect item 15 resolved. Keep it and the codebase carries
    an empty class and a registry for a hypothetical. **The decision should be made when a second
    behavior setting appears, or at implementation if none has.** If it goes, §7 item 15's reasoning
    needs to survive somewhere a person will find it.

14. ~~**Whether the active platform is exposed to test code at all.**~~ **Resolved; see §7 item
    26.** It is exposed, as a module-level read-only string. Answering it turned out to require
    settling how a course's code is organized per platform at all, and the `platforms/` package,
    per-platform chain selection, and section overriding all arrived with it.

15. **What happens to a skipped test.** `unittest.skip` and its conditional relatives are ordinary
    Python that any course can already write, and nothing in this spec says what one does to the
    run. Three things need answers and none is forced by the others: whether a skipped test appears
    in `RunResult.tests` at all, what `status` it carries if it does, and, the one that matters,
    what it does to the `1.0` pool it was resolved a share of at discovery (§4 "What a test is
    worth"). Weight resolution happens before the first test runs, so a test skipped at *run* time
    has already been counted. Treating it as a zero silently costs the student its weight; dropping
    it silently rescales everyone else's. This became reachable rather than theoretical once §7 item
    26 made platform-conditional skipping something an author would plausibly write. **For now, a
    skip, an expected failure or an unexpected success halts the run as an instructor fault that
    says it isn't supported yet.** That is a safe placeholder, not the answer.

16. **The input reshaping hook, and whether `platform_input` should exist as a name.** `self.data`
    and `self.submission_history` are read-only, so a course that wants Gradescope's ISO timestamps
    as `datetime` objects, or wants its own `data.json` conventions renamed to match their
    Gradescope equivalents, has to copy the converted values somewhere else, and then two things
    claim to be the same fact. The `setUpClass` workaround has that duplication plus a worse one:
    the reshaping is hidden in a base class instead of sitting in a stated place, and it runs per
    class rather than once per run. Where the reasoning got to is that **the hook is axis 1's
    mechanism pointed at input instead of output** (§4 "The four axes"): a course-declared type, a
    generic mixin, a registered singleton, populated once at the discovery-time moment
    `self.submission` already is, with the raw per-platform mixins staying as *what the hook reads*
    rather than being replaced. **The naming half is now settled and the hook half is not.**
    `platform_input` exists as a name and is uniform across platforms (§3 "`PlatformInput`"). It is
    what the *model* carries, so a projection generic in `T` can reach it without knowing which
    platform it is on, a job the test-facing attribute could never do, which is why the two coexist.
    It is a frozen dataclass a platform subclasses and a course may subclass further, with a `raw`
    mapping as the unattractive escape hatch. What remains open is the reshaping hook itself: where
    it runs, what it is called, and how it relates to item 22, which asks the adjacent question of
    how a course's added fields get *populated* at all. Two concessions to carry in. PrairieLearn's
    `data.json` is course-populatable (§7 item 2), so "the same information under different names"
    does have real instances even though the *platform-provided* fields barely overlap. And
    read-only input really does force duplication, which was the argument against a hook and turned
    out to be the argument for one.

17. **`branch()`, a projection transform that selects among alternatives by predicate.** The shape
    is `branch((pred, transform), ..., otherwise=None)`, raising `UngradableInstructorError` when no
    predicate matches and no `otherwise` was given. It was proposed to let one chain serve every
    platform, and §7 item 26 removed that motivation by selecting chains per platform instead. It
    survives on *data-dependent* branching, a projection that varies on something in the `RunResult`
    rather than on ambient configuration, but no concrete case has been written down, and the design
    needs one before the shape is fixed. Two constraints are already identified. Every arm must
    share input *and* output type, or `Chain[A, B]`'s composition checking (§7 item 22) degrades to
    a union at the branch. And if arms may produce different platform models, `branch` has to be
    terminal in its chain so no union ever flows onward to an emitter.

18. **Emitter output size limits, and compression, as general features.** Both are currently
    PrairieLearn-shaped and neither should be. **A maximum output size belongs to every platform**,
    configurable per platform, with exceeding it a loud failure rather than a silent one. On
    PrairieLearn today it is silent and *total*, since the platform reports an error and the
    submission gets no grade (§2). This is also where a Gradescope ceiling would live if one turns
    out to exist, which §6 item 10 anticipated needing somewhere to put. **Compression should be a
    toggle, not a PrairieLearn behavior**, and the reason it cannot just be switched on is that it
    presumes a renderer able to decompress. PrairieLearn's *default* external-grader renderer
    cannot, so lzma-encoded fields are only safe for a course shipping its own element (item 1).
    This constrains item 4 more broadly than the compression rung alone, since "ship structure, not
    markup" leans on the custom element too, so item 4's strategy is contingent on item 1 in a way
    it does not currently say. The feature itself is well established and a course should not have
    to rebuild it.

19. **Which adapter serves a course-declared platform.** `platforms/__init__.py` lets a course
    declare a platform the harness has never heard of (§3 "The course's `platforms/` package"), and
    the course supplies its data model, sections, projections, emitter and tests. It does not supply
    the adapter, which is the one piece the harness still owns (§3 "Platforms"). `GenericAdapter`
    configured from the environment is the obvious answer and may well be the whole answer, but
    nothing states it, and it interacts with two things. Does `generic` remain a platform in its own
    right once platforms are course-declared? And does the root-override rung of §3 `__main__.py`'s
    precedence, which selects a platform *by* re-rooting its adapter, mean anything for a platform
    whose adapter is configured rather than fixed?

20. **How the shipped `crossgrade/targets/*` pieces relate to a course's `platforms/<name>/`
    modules.** `targets/gradescope.py` ships a platform model, transforms, `gradescope_standard()`,
    an emitter, and the `TestCase`-facing mixins; `platforms/gradescope/` is where a course puts its
    own. **Partly settled:** a Gradescope course must define `PROJECTIONS` in its `projections.py`,
    usually by calling the shipped `gradescope_standard()` (§3 "The course's `platforms/` package").
    A PrairieLearn course may leave the file out and gets `prairielearn_standard()`, because nothing
    in it affects the grade. Still open is how a course overrides the shipped emitter. Related to
    item 11's naming question, since "adopt the bundle" versus "write your own" is the same fork seen from the other
    side.

21. **Detecting duplicate test-method names across platform directories.** §3's placement rule ("a
    test belongs in a platform directory only if it cannot run at all elsewhere") is the real
    defence against copy-paste drift, and it is documentation. A discovery-time check, firing when
    the same method name appears under two platform directories, would catch the case where the rule
    was ignored, in the same spirit as the redeclaration guard (§4). It needs a switch to turn off
    entirely and a way to exempt specific tests an author named alike on purpose, and what those
    look like is the open part.

22. **How a course extends adapter behaviour, so its own `PlatformInput` fields get filled.** A
    course may subclass a platform's `PlatformInput` to carry fields the shipped one doesn't (§3
    "`PlatformInput`"), and the adapter is what populates it. But the adapter is a shipped class
    that has never heard of the course's subclass, and nothing states how the two meet. The
    candidate shapes are the ones this design already uses elsewhere and none has been worked
    through: a registered singleton the way the submission model is resolved, a hook the adapter
    calls after parsing, or the reshaping hook item 16 is already circling. It interacts with item
    19 (which adapter serves a course-declared platform) and with item 16, and all three may want
    one answer. Tracked as [issue #1](https://github.com/mfbutner/crossgrade/issues/1).

23. **`ProjectionSet`'s shape now that models carry no type parameters.**
    `ProjectionSet[T: DataModel]` is the one place a model type parameter survives (§3
    "`ProjectionSet`"). The argument that removed parameters from the models does not automatically
    apply, since `ProjectionSet` parameterizes over the chains' *output* rather than over a model's
    internals. But it was written when the models were generic, and the two chains no longer have to
    agree on `T` as tightly as they did, because the ungradable chain runs none of the transforms
    that need the normal chain's capabilities. Whether it keeps the parameter, splits into two
    independently typed fields, or becomes a plain pair has not been worked through. Tracked as
    [issue #3](https://github.com/mfbutner/crossgrade/issues/3).

24. **`Omit`/`Omittable[X]` and field-iteration validation, under the two-parameter emitter.** Both
    were reasoned about when the projection chain ended at the thing being written. It now ends at a
    `DataModel`, and the emitter's `reshape` builds the emitted model (§3 `emit.py`). Four things
    need settling: whether `Omit` moves wholesale onto `R` and off the platform *model*; whether
    field iteration survives at all, given that `reshape` constructs `R` by hand and a missing
    required field is a missing constructor argument rather than a missing key; what, if anything,
    `EmitModel` is obliged to provide as a base; and where a missing required output value now
    surfaces as an error. The current text asserts both the old and the new guarantee side by side,
    which is the state this item exists to end. Tracked as
    [issue #5](https://github.com/mfbutner/crossgrade/issues/5).

25. **An existing library for freezing, instead of the harness's own `freeze()`.** The preference is
    not to hand-roll immutability, and the mechanism §3 "Immutability" specifies, a generated frozen
    subclass built field by field via `object.__setattr__`, is the kind of thing a library should
    already do well. The search is narrower than it looks, because the acceptance criteria are that
    section's constraints rather than "freezes things." The object must be mutable during the run
    and frozen afterwards, with `isinstance` and `dataclasses.fields()` intact. There must be **no
    type-checker-visible `__setattr__` on any class a course inherits** (§3 "Immutability"), and it
    must coexist with the runtime `__setattr__` `Sealed` already installs on the same classes (§4
    "Sealed models"), so a library that owns that slot outright cannot be used. Subclass field
    narrowing must be preserved. A writable same-class copy must be obtainable, as `thaw()`. And no
    dependency may appear in the course's own class declarations, which is what disqualified
    `attrs`. One sub-decision rides along: whether `freeze()` reassigns `__class__` in place or
    builds a new instance. In-place is shorter and mutates an object other code may still hold.
    Building a new one is what §3 currently specifies and is the safer default until something
    argues otherwise. Tracked as [issue #4](https://github.com/mfbutner/crossgrade/issues/4).

26. ~~**How `RunResult` becomes a `DataModel`.**~~ **Resolved; see §7 item 32.** Every chain begins
    with an explicit `start(Model)` step.

27. **A compile failure that fails one test class, not the whole run.** An assignment with several
    executables could then use one class per executable, compile in each class's `setUpClass`, and
    still grade the executables that compile. Today any `setUpClass` error stops the run (§5), so
    this would change ADR 0016. Until then, compile in each test that needs the executable, at the
    cost of recompiling. Remembering compile results between tests was also considered, but the
    remembered result can go stale when source files change.

28. **Turning a student process's network access on or off.** The container lacks the permissions
    for network namespaces or firewall rules. A seccomp filter needs neither. A rough version in the
    Gradescope image refused HTTP and UDP while compiling and running C++ still worked. It also
    blocks connections to `localhost`. It needs a test on Gradescope itself. The planned default is
    off, matching PrairieLearn.

29. **Calling a student's Python function in isolation.** Imported student code runs as root (§8). A
    course can have `run_student_program` run a small driver script that imports the module and
    prints the answer. A real interface would need a way to pass values across the process boundary.

## 7. Resolved questions

1. **`None`-omits-field versus platform-required fields: resolved.** The root cause was overloading
   `None` to mean two different things: "leave this out," and Python's ordinary "no value," which
   already has a fixed JSON meaning, `null`, that the old rule was quietly taking away from every
   field in the system. The fix is a dedicated `Omit` sentinel and `Omittable[X]` type (§4 "Omitting
   a field"), which now carry the "leave this out" meaning and free `None` to mean real JSON `null`
   again. `score`, §2's one confirmed hard requirement, is declared on each platform model as plain
   `float`, never wrapped in `Omittable[...]`, so omitting it is a static type error rather than a
   documented footgun. That only helps when a type checker is running, so the harness also folds an
   explicit `score = None` into the same computed-default fallback used when `score` was never
   touched at all. `collector.py` does that for each test's `self.cur_test.score`, giving `1.0` on
   pass and `0.0` on fail, inverted for `@penalty` (see item 16). *(The submission-level half of
   this item is superseded by items 20 and 21: there is no course-declared score field left to omit,
   and the total reaches the platform model through `fold_total()`.)* See §4 "Omitting a field:
   `Omit` and `Omittable[X]`."
2. **PrairieLearn visibility semantics: resolved.** PrairieLearn does not expose due date, publish
   state, or submission history to the grading container by default. The platform isolates each part
   of an assignment by design. `data.json` is available to inject arbitrary course-author-defined
   info into, and `serverFilesCourse/` could carry shared config, but nothing standard carries due
   date or publish state today, and requiring course authors to hand-populate it is unrealistic to
   rely on.
   - As a result, `visibility: hidden` and `visibility: visible` are fully supportable on
     PrairieLearn now. They are static per-test flags our custom element can honor with no external
     context.
   - `visibility: after_due_date` / `after_published` are **not supported by default** on
     PrairieLearn. Treat them as Gradescope-only for now (same status as `@leaderboard`), rather
     than building speculative support for a data.json convention nobody will populate. If this is
     ever needed, it would require defining and documenting a required `data.json` or
     `serverFilesCourse` field, injected through a course's `server.py` `generate()` or `file()`
     hooks. That is a future decision to make explicitly, not an assumed default.
   - What was still open, namely whether the harness should error or warn when a course author sets
     `after_due_date` or `after_published` on a PL-targeted test, is resolved by a general rule §4
     settled afterward. The harness never validates field *values*, only undeclared field names,
     which `Sealed` refuses at the write. See §4 "Compound values: no presupposed shape", and note
     `visibility`'s plain `Omittable[str]` typing rather than a `Literal`. So no special case is
     needed. The value serializes through like any other field. What the (not-yet-built)
     `pl-question-element` does with an unsupported value is properly scoped to §6 item 1, not this
     one.
3. **`data.json` into an internal submission model: resolved, with no cross-platform
   normalization.** PrairieLearn's `params`, `correct_answers`, and `submitted_answers` structure
   has no Gradescope equivalent at all. Gradescope submissions are always files, never a
   platform-supplied JSON blob describing question data, so there is no "other side" to normalize
   against, and building one would wrap a PL-only concept in unneeded generality. Resolved instead
   by shipping ergonomic, per-platform, *unnormalized* access: `self.data` on
   `PrairieLearnTestCase`, a `TypedDict`-typed read-only dict loaded once from
   `/grade/data/data.json`. See §4 "Platform-provided input data: `self.data` and
   `self.submission_history`". This also resolves item 8 below, and its Gradescope-side counterpart,
   item 7.
4. **Per-class custom `F` alongside a shared submission-field schema base: resolved.** The root
   cause was declaring `self.submission` through `CrossgradeTestCase`'s own generic parameters in
   the first place. Any shared base fixing one parameter, `S`, while a subclass wants to vary the
   other, `F`, forces two incompatible instantiations of the same generic class into one MRO,
   whatever the parameters are named. The fix is that `self.submission` is no longer part of
   `CrossgradeTestCase`'s generics at all. A dataclass backs it, `RequiredSubmissionFields`,
   extended per platform and registered as a discovery-time singleton (see §3 "Platforms" and §4
   "`self.cur_test` vs `self.submission`"), rather than a `TypedDict`-typed dict. It attaches to
   `CrossgradeTestCase` automatically with no per-`TestCase` inheritance required. And when a course
   wants its custom submission fields statically typed, that comes through a separate, unrelated
   generic mixin, `SubmissionData[Sub]`, rather than a second parameter on `CrossgradeTestCase`
   itself. Two different generic classes, each instantiated once, don't conflict with each other
   under multiple inheritance, so `F` and `Sub` vary completely independently with no ceremony
   required for the common case. See §4 "`self.cur_test` vs `self.submission`" and "Typing
   `self.submission` to a course's specific submission model."
5. **Typo safety for freeform dynamic fields: resolved, then superseded by item 27.** *(There is no
   freeform side left: everything is a declared dataclass field, checked by ordinary attribute
   access, and the `TypedDict` layer plus the edit-distance backstop described below are both gone.
   The record is kept because the requirement it settled, that a misspelled field name must be
   catchable, is still met by a different and smaller mechanism.)* `self.grading`'s bracket side
   stays freeform at runtime (any key settable with no declaration, unlike `self.submission`'s
   declare-before-use model), but is now typo-checkable without giving that up: that side is
   statically typed as `Grading[F]`, where `F` is a `TypedDict` (`GradingFields` by default) that
   platforms and course authors extend by inheritance for their own fields. A misspelled
   bracket-side key (`self.grading["outpt"]`) is flagged by any IDE/type checker built on mypy or
   pyright, for platform-shipped and course-custom fields alike, in one unified namespace. A runtime
   "did you mean" backstop also catches it when no type checker is running, defaulting to a warning,
   configurable through `grading_typo_check: Literal["warn", "error", "off"]` on the run's
   `CrossgradePolicy`. Env vars were considered and rejected: Gradescope has no way to inject one
   without rebuilding the image, and it would sit far from the code it governs. Where that attribute
   lives was itself an open question for a while, first on `CrossgradeTestCase` and then on an
   `AssignmentSchema` base, and it is now settled; see item 15 below.
6. **[Hypothesis](https://hypothesis.readthedocs.io/en/latest/) compatibility: resolved with
   `is_minimal_failing_hypothesis_example()`.** `setUp` and `tearDown`, and so `self.cur_test`, run
   once per `unittest` test call, not once per Hypothesis example. A `@given`-decorated test body is
   what runs many times *inside* that one call, once per generated example plus extra calls during
   shrinking, all against the same `self.cur_test` object. Confirmed empirically: an `.append()` or
   `+=` inside such a body accumulates one entry per internal call rather than per logical example.
   A 20-example failing property produced 46 total invocations and a `self.cur_test` text field,
   then named `output`, polluted with 22 entries, including large unshrunk intermediate values,
   before the search settled on the minimal counterexample. Naive mid-test mutation (§4 "Resolution
   rule") is therefore unsafe to use unguarded inside a Hypothesis-driven test body.

    The fix needs no new `self.cur_test` or `self.submission` mechanism, only a predicate course
    authors gate their own mutations behind: `is_minimal_failing_hypothesis_example()`. It is a thin
    wrapper around `hypothesis.control.current_build_context().is_final`, living in its own module,
    say `crossgrade/hypothesis_support.py`, imported only by courses that use Hypothesis rather than
    being a core harness dependency. That attribute isn't in Hypothesis's public `__all__`, but it
    is the mechanism the fully public, documented `note()` function and the public `stateful`
    testing module both rely on for the identical "this is the call worth reporting" concept. That
    makes it a stable pattern Hypothesis's own public features depend on, not a fragile accident.

    ```python
    from crossgrade.hypothesis_support import is_minimal_failing_hypothesis_example

    @given(st.integers())
    def test_property(self, x):
        result = compute(x)
        if is_minimal_failing_hypothesis_example():
            self.cur_test.counterexample = f"x={x}, result={result}"
        self.assertTrue(check(result))
    ```

    Confirmed empirically: on an all-passing property, the predicate never returns `True`, so gated
    mutations never fire. Zero shrink noise, and `self.cur_test` keeps whatever default the course
    author set. On a failing property, it fires exactly once with the call's arguments already at
    their fully-shrunk minimal values (`x=100` for a property that fails at `x >= 100`, not any of
    the larger intermediate values tried during shrinking).

    **Exactly three things make it return `True`**, exhaustively, grep-verified against Hypothesis's
    source, where only three call sites in the whole package set the underlying flag:
    1. **The final replay of each distinct minimal, shrunk counterexample a failing property
       reports.** This is the intended case. Usually fires once, but can fire more than once per
       test call if the property fails in more than one distinct way: Hypothesis's default
       (`report_multiple_bugs=True`) collects and reports multiple distinct failures from one run,
       each getting its own final, shrunk replay.
    2. **Every explicit `@example(...)`-decorated call, regardless of whether it passes or fails.**
       This is the one real footgun in the name. An author using `@example(...)` for a known edge
       case would see the predicate return `True` on a call that passed. **Course guidance: don't
       use `@example(...)` on a harness-graded `@given` test.** If a specific input needs its own
       dedicated, always-reported check, write it as an ordinary non-Hypothesis test method instead.
       That gets "always report this case" directly, without routing it through a predicate whose
       name promises "failing."
    3. **A `@reproduce_failure(...)`-decorated replay.** That is Hypothesis's mechanism for
       deterministically re-running one previously recorded failure during local debugging, given
       the failure's data blob. It is not a realistic path for course-authored tests. Reproducing a
       specific student's earlier failure this way needs that blob, which the harness has no
       mechanism to capture from a graded run and hand back to the instructor, so there is no route
       to a student's next submission ever hitting this. Documented for completeness, not because it
       is expected to occur.

    **Risk carried forward**: the predicate depends on a Hypothesis attribute outside its public
    `__all__`. Mitigate by pinning a tested Hypothesis version range in the harness's dependency
    metadata and adding a harness regression test asserting this exact `is_final` behavior across
    cases 1 through 3 above, so a future Hypothesis release that changes it fails loudly in harness
    CI rather than silently corrupting grading output on a live submission.
7. **Gradescope prior-submission data: resolved.** It is exposed as `self.submission_history` on
   `GradescopeTestCase`, loaded once from `/autograder/submission_metadata.json`
   ([docs](https://gradescope-autograders.readthedocs.io/en/latest/submission_metadata/)). Same
   mechanism and same reasoning as PrairieLearn's `self.data` (§4 "Platform-provided input data:
   `self.data` and `self.submission_history`"; item 3 above). Common use case is student-side
   rate-limiting (counting only attempts where `previous_submissions[].autograder_error` is false).
   Not exposed on PrairieLearn, which has no equivalent file to read (see the PL visibility item
   above).
8. **Easy access to PL's `data.json`: resolved.** It is `self.data` on `PrairieLearnTestCase`; see
   §4 "Platform-provided input data: `self.data` and `self.submission_history`" and item 3 above.
9. **`subTest` handling: reopened, and planned after partial credit and diffs.** It was first
   resolved as not supported, on the reasoning that nobody would want to continue after a failing
   input. The maintainer's own PrairieLearn course does: 26 of its files grade each input as a separate
   subtest. The design is that each subtest earns an equal share of its test's weight, and a failed
   one doesn't stop the rest. A failure outside the subtests earns the whole test 0.0, because the
   number of inputs that never ran is unknown. PrairieLearn shows the test as a test group, and
   Gradescope shows an entry for each subtest. A loop that stops at the first failing input needs
   none of this, and Hypothesis (item 6 above) covers random inputs, so check that subtests are
   still wanted before building them.

    **Until then, using `subTest` halts the run.** Checked on
    3.14: a failing subtest calls only `addSubTest`, never `addFailure`, so a collector that ignored
    it would lose the failure and could report a wrong grade that looks right. `CrossgradeTestCase`
    therefore overrides `subTest()` to raise a `CrossgradeError` saying it isn't supported yet,
    which halts the run as an instructor fault (§5). It halts even when every input would have
    passed.
10. **Harness-level decorator vocabulary: resolved.** Most of `gradescope-utils`' decorators were
    promoted to harness level without independent justification, and only the ones with real harness
    behavior earned that status. The original field-decorator table (§4) took `gradescope-utils`'
    entire vocabulary, meaning `weight`, `number`, `tags`, `visibility`, `hide_errors`, `name`,
    `output`, and `status`, and shipped all of it as harness-core `field()` instances, on the
    unexamined assumption that anything `gradescope-utils` had was worth generalizing. That quietly
    reintroduced Gradescope-specific bias into what was meant to be a platform-neutral core (§2
    "Asymmetry this creates"). Resolved by a concrete test applied field by field: **does
    `collector.py` compute or act on this field, independent of platform, or does it exist only to
    be copied into one platform's wire format?** (See §4 "Harness-level fields vs. field decorators"
    for the full breakdown.)
    - **Stay harness-level**, declared on `TestCaseResult` itself: `score`, `name`, `output`,
      `hide_errors`, `display_order`, `status`, and the field for what a test is worth. (`output`,
      `hide_errors`, and the `message` that briefly replaced `output` have all since been retired
      from this list; see item 20.) (`output` was later retired from this list too, on this item's
      own test, because it named a Gradescope field and carried no format contract. It was replaced
      by `message` and the diff; see §4 "Harness-level fields vs. field decorators" and "Diffing
      student output.") That last one was briefly renamed to `max_points`, on the reasoning that
      `score`'s computed default needed *some* "points possible" concept and that Gradescope's
      calling it `weight` was not itself a justification. Item 16 later removed the points concept
      entirely, and the field is `weight` again, now meaning a fraction of its enclosing scope
      rather than `gradescope-utils`' points. That is why the collision is caught rather than
      tolerated (§4 "What a test is worth").
    - **Retired outright**: `number`. No computed behavior ever existed for it, and everything it
      did, supplying a display label and acting as Gradescope's own optional sort key, is already
      covered by `display_order`, the harness's own answer to ordering, which is not derived from
      `gradescope-utils`. Keeping both was already a documented footgun, two sort keys that could
      silently disagree. Removing `number` resolves it by elimination.
    - **Moved to the Gradescope platform, keeping full ergonomics**: `tags` and `visibility`,
      declared on `GradescopeTestInfo` and `GradescopeSubmissionData` *and* given `field()`-produced
      decorators the platform exports (§4 "Platform-shipped fields get decorators too"). They were
      briefly demoted to declaration-only, on the reasoning that they would take `leaderboard`'s "no
      presupposed shape" treatment. That was wrong, since both have well-defined shapes and the
      treatment exists for compound values that don't. Being platform-specific determines where a
      field is declared, not whether it gets a decorator.

    ~~`self.grading` itself becomes a hybrid to carry this split.~~ **Superseded by item 27.** The
    split it created, harness fields by attribute and everything else by bracket, no longer exists.
    Gradescope's `tags`/`visibility` are dataclass fields on `GradescopeTestInfo`, declared the way
    `score` and `name` are declared on `TestCaseResult`. `field(name)` is unaffected, as it was here
    and for the same reason: it produces every method-level decorator uniformly, and it now has
    nothing to route between at all.

    **What survives, and it is the part that mattered:** *where* a field is declared still says
    whose vocabulary it is. Harness-level fields are on `TestCaseResult` and identical on every
    platform; a platform's fields are on that platform's subclass and disappear if you target
    elsewhere. Course-facing documentation must state that distinction plainly. What is no longer
    true is that the two *behave* differently. Under item 27 they are declared, accessed, and
    checked identically, which removes the second thing the docs used to have to explain.
11. **`score_field`: resolved by removing it from `CrossgradeTestCase` and folding it into each
    serializer's own responsibility. Superseded by item 21**, since there is no fold-in field on any
    schema now, the total being written into the platform model by `fold_total()` (§4 "Totalling the
    score"). The reasoning below is kept for the road it traveled. It only ever mattered for a
    generic deployment's custom vocabulary, because Gradescope's and PrairieLearn's schemas both
    hardcode a field literally named `score` (§2), so neither platform's serializer ever needed it
    configurable. `collector.py` computed one platform-agnostic quantity, `RunResult.total_score`,
    each test's resolved `score` times its effective weight, summed, with no notion of which
    `self.submission` field it belonged in. Each serializer decided that for itself, hardcoded to
    `.score` for Gradescope and PrairieLearn and a `PseudoField[str]` on the deployment's schema for
    the generic platform (item 17), then performed the same `None`-folds-to-default fold-in `score`
    itself already used (item 1 above), plus the `score_floor` and `score_ceiling` clamp and
    whatever unit conversion its platform needed. That last step flipped sides when item 16 replaced
    points with fractions. PrairieLearn, which used to divide by the run's total points to reach its
    required fraction, now converts nothing at all, and Gradescope, which used to need no
    conversion, now multiplies by its `max_points` pseudo-field, itself since retired (item 23).
12. **Penalty tests: resolved.** This was §6 item 9, point-deducting tests for a violated
    constraint.
    - **No sign-flip logic anywhere in the harness.** `max_points` stays non-negative, always. It is
      the same "points possible" value used for `score`'s computed default and for `total_score` and
      the PrairieLearn fraction conversion (§4 "Totalling the score"), and letting it go negative
      would corrupt both. A penalty test sets its own score directly in the test body instead, the
      same dynamic-override mechanism non-binary partial credit already uses:
      ```python
      @max_points(2)
      def test_no_banned_imports(self):
          if uses_banned_import(self.student_dir):
              self.cur_test.score = -2
          self.assertFalse(uses_banned_import(self.student_dir))
      ```
      **Superseded by item 16, which added a `@penalty` decorator after all.** The reasoning above,
      that the dynamic-override escape hatch already covered penalties so no dedicated mechanism was
      warranted, held only as long as nobody looked closely at the pattern it was endorsing. The
      violation condition is stated **twice** in those five lines, once to set the score and once to
      assert. Edit one and forget the other and the test reports a failure while deducting nothing,
      or deducts on a pass; both are silent wrong grades from an edit that looks local and correct.
      The decorator states the condition once (§4 "What a test is worth"), and the no-sign-flip
      principle above survives intact: `@penalty(0.10)` still declares a non-negative magnitude,
      with the sign supplied by the harness at one known place rather than by course-authored
      arithmetic.
    - **`score_floor` and `score_ceiling` (§4) bound the submission-level total.** The floor
      defaults to `0.0` and the ceiling to `1.0` since item 16, both overridable, including
      disabling either side with `None`. The serializer enforces them unconditionally, whether the
      total came from the computed default or was set directly by a test or `tearDownClass`. The
      default floor of `0.0` is also why `@penalty` needs no floor headroom of its own the way
      `@extra_credit` needs ceiling headroom: penalties eat into earned credit but cannot drive a
      submission negative, which is the wanted behavior, while extra credit is by definition a claim
      to exceed full marks.
    - **The two platforms differ on what score values they accept, and that asymmetry is what makes
      penalties portable and extra credit not.** **Gradescope imposes no range restriction**,
      accepting values above the assignment's point total and below zero alike, so penalties and
      extra credit are equally expressible there. **PrairieLearn clamps `score` to the range 0.0 to
      1.0** (§2), with no way to represent a total above full marks. Extra credit on PL has to be
      split into separate questions
      ([assessment docs](https://docs.prairielearn.com/assessment/overview/)), which is why
      `@extra_credit` is a discovery-time error on that platform (§3
      `targets/prairielearn.py`). Penalties are unaffected on both, since the default `score_floor`
      of `0.0` keeps the total in PL's range without the course doing anything. A course that lowers
      or disables `score_floor` to let penalties drive a submission negative is therefore doing
      something Gradescope supports and PrairieLearn does not; worth an empirical check on a real
      negative-`score` fixture run, since Gradescope's published spec says nothing about sign
      constraints either way and this rests on observed behavior rather than documentation.

13. **Local dev and test workflow: resolved as root-redirected real platforms plus a mandatory
    container check** (was §6 item 2). There are two tiers, specified in §3 "Local development
    workflow." A local run drives the *real* platform against an instructor-maintained fixture tree
    with the adapter re-rooted (§3 `adapters/`), and `docker run -v ...` verifies platform
    integration before deploying. What is resolved is the mechanism and the fixture model. The
    commands that invoke it, including whether a dedicated CLI is warranted, are left to §6 item 6.
    The generic platform was the original tentative answer and was rejected. A platform bundles
    adapter, serializer, *and* default submission schema, so running a Gradescope- or PL-targeted
    suite under it silently exercises an output shape the deployed run never produces. One
    consequence fell out and is specced alongside it: serializer output became deterministic by
    default (§6 item 5). Two others were proposed and then dropped, lazy platform resolution and
    runner-independent collection, which together would have let an editor's native test integration
    run a harness suite. Both existed only to enable per-test gutter debugging. A launch
    configuration covers the need without either, so editor integration is unsupported and
    `CrossgradeTestCase` fails loudly when invoked that way (§3 `testcase.py`). Fixture scenarios
    are separate root trees rather than one tree with a swapped submission directory, because on
    PrairieLearn the submission isn't necessarily a directory at all. Input-element questions carry
    it as `submitted_answers` inside the instructor-supplied `data.json`.

    **Two things tier one does not cover, documented rather than papered over.** Isolation, since
    §8's privilege drop has no local equivalent, though `crossgrade/isolation.py` keeps identical
    semantics either way. And randomized-question variants beyond whichever one the fixture's
    `data.json` snapshots. Tier two exists for the first. The second is the instructor's to cover,
    with one fixture root per variant.

    **An adjacent question this raised, since resolved.** §8 was written as a hard requirement, that
    "student code **must only** be able to read, write, and execute within its own submission
    directory," but whether student code runs in-process or as an isolated subprocess is the
    instructor's call. §8 now describes isolation as a capability the harness *offers* through
    `crossgrade/isolation.py` rather than one it enforces. The harness cannot detect execution
    routed around the utility, so a check would be unenforceable theater. That change also closed
    §8's subprocess-protocol question, which had presupposed Python-to-Python submissions.

14. **Per-platform `TestCase` convenience bases and the `F`-side MRO conflict: resolved by making
    `CrossgradeTestCase` non-generic, and by accepting terminality rather than engineering around
    it** (was §6 item 7). The item asked whether
    `GradescopeTestCase(SubmissionData[...], CrossgradeTestCase[GradingFields])` reintroduced the
    conflict item 4 had just resolved on the `Sub` side. It did, and for the same reason: a type
    parameter was still living on the one class every `TestCase` must inherit. The fix is item 4's,
    applied one more time. The per-test parameter moves onto its own mixin, `GradingData[F]` then
    and `TestData[TI]` under item 27, and `CrossgradeTestCase` ends up generic in nothing, so no
    bundle can collide with a subclass over a parameter the bundle doesn't own. Platform-provided
    input data, `self.data` and `self.submission_history`, came off the platform bases onto their
    own non-generic mixins at the same time, which removed the coercion that made the conflict
    unavoidable: reaching platform data no longer requires accepting a platform's schemas. See §4
    "The four axes of a `TestCase`, and what a bundle may fix."

    **What is not fixed, and that is a choice.** A bundle that *does* fix an axis is still terminal
    in it, permanently. That is a property of generics rather than a bug, and PEP 696 defaults don't
    escape it, since a concrete default closes the extension path that `Any` leaves open. It is a
    separate matter from the defaults `TestData` and `SubmissionData` do declare, whose purpose is
    making a bare mention loud rather than making a bundle extendable (§4 "Typing `self.cur_test`").
    The commitment is now per-axis and opt-in rather than a package deal, which is the whole of what
    the restructure buys. `GradescopeTestCase` remains terminal in axes 1 and 3 and is documented as
    such; a course wanting either of its own assembles its own base from the same mixins.

    **Two concrete defects this exposed, both corrected in §4.** `GradescopeTestCase` fixed the
    per-test axis to the platform-neutral, *empty* base rather than Gradescope's own. That paid
    permanent terminality to buy nothing, and worse than nothing statically, since it made `tags` an
    error on the very base Gradescope courses were told to inherit, contradicting §4's own
    documented way to set that field. `PrairieLearnTestCase` fixed the same empty vocabulary, which
    for PL was *correct*, since it ships no per-test fields of its own yet, and was therefore the
    purer form of the trap. It now omits the axis entirely. The rule that falls out and now governs
    both: **a bundle fixes an axis only where it has something meaningful to put there.**

15. **Where harness-behavior config lives, and whether `AssignmentSchema` is its home: resolved with
    a standalone registered singleton, and `AssignmentSchema` deleted** (was §6 items 2 and 3). The
    two questions turned out to be one. `AssignmentSchema` was only ever the answer to "where does
    config go," and it was the wrong answer for a reason that had nothing to do with accumulating
    more options. `grading_typo_check`, `score_floor`, and `score_ceiling` are **run-scoped**: a run
    emits one `results.json` with one submission-level total, so there is one meaningful value of
    each. But as class attributes on a `TestCase` base they were per-class overridable. Two classes
    in one suite could set contradictory floors with nothing to resolve them. Whichever the
    serializer read won, silently, and a student got a wrong grade with no error raised anywhere.
    That is a correctness defect, not an ergonomics one, and no amount of grouping the attributes
    into a nested config object would have touched it, since the values stay in every `TestCase`'s
    MRO either way.

    **The resolution is `CrossgradePolicy` in `crossgrade/policy.py`** (§3, §4 "Run-scoped behavior
    config: `CrossgradePolicy`"): a plain class rather than a `TestCase` base, holding all three. A
    course overrides by subclassing it once. `__init_subclass__` registers subclasses, and
    `__main__.py` resolves exactly one at discovery, falling back to `CrossgradePolicy` itself, with
    two registrations a startup error. This reuses the registered-singleton pattern `submission.py`
    already established rather than inventing a mechanism, minus the per-platform fallback tier,
    which these values don't need since nothing about them is platform-mandated. Misplacing one on a
    `TestCase` is an import-time error naming the class, the attribute, and `CrossgradePolicy` (§3
    `testcase.py`), because writing `score_ceiling = None` on a `TestCase` is what habit produces
    and it would otherwise fail silently.

    **`AssignmentSchema` is gone.** Its original justification, that it was already the shared base
    holding submission-field declarations so config could ride along free, expired when submission
    fields moved to their own dataclass hierarchy (§4). What remained was a class holding no schema,
    whose name said it did, and which `unittest` discovery collected as a zero-test `TestCase`.
    Nothing inherits from it now; `class_display_order` stays on `CrossgradeTestCase` as a genuinely
    class-scoped attribute (§4 "Test display order"), and it is the only one left there.

    **One scope contradiction fell out and is fixed.** §4 twice described the `"max_points"` default
    ceiling as the sum of `max_points` "across the class's tests," which contradicts its own
    definition as a bound on the run-level submission total. It now reads "across every test in the
    run," in all four places that stated it. (That sentinel no longer exists; item 16 retired it.)

16. **Finer-grained `score_floor` and `score_ceiling`: resolved with no per-test or per-class tier,
    because the cases that motivated one were asking for something else** (was §6 item 6). The item
    deferred the question on the grounds that a per-test tier would have to *compose* rather than
    cascade, clamping each test, summing, then clamping the total, since a per-test floor inheriting
    the run's `0.0` would silently break the penalty pattern. That analysis was right and is now
    moot. The two concrete motivating cases were extra credit and penalties, and neither wants a
    bound.

    - **A per-test ceiling could never have produced extra credit at all.** Exceeding full marks is
      a claim about the run's *total*, and under the compose model the run-level ceiling still
      applies last. So an `@max_points(0)` test with a per-test ceiling of 5 points would have had
      those points clamped away by a run ceiling of "sum of `max_points`," which that test
      contributes `0` to. The knob would have looked like it worked and silently done nothing.
    - **Both cases became decorators instead**, `@extra_credit(f)` and `@penalty(f)` (§4 "What a
      test is worth"), which place a test outside the regular-credit pool rather than bounding it
      inside one. Extra credit's real requirement, ceiling headroom, is expressible only at the
      level the ceiling lives at, which is the run.
    - **What remained was bounding a dynamically computed score**: a performance-scaled test that
      can overshoot, an attempt-decayed one that can undershoot. In both, the bound is an expression
      the author has already written on that line, `min(1.0, baseline / actual)`, in the one place a
      reader looks for it. A declarative tier would move the bound away from the formula it
      constrains and save nothing.
    - **A per-class tier was rejected outright rather than deferred**, on a cost the original item
      hadn't raised. `CrossgradeTestCase.__init_subclass__` *rejects* these names on a `TestCase`
      subclass, and that guard exists because `class TestFoo(HW3TestCase): score_ceiling = None` is
      what an author writes from habit. A class tier would make that line legal again while meaning
      something different from the run-level value it is currently a typo for. Separately, a class
      is not a section. Authors split `TestCase`s to share an expensive `setUpClass`, to fix a
      different axis, and for parameterized subclassing, so a cap bound to class membership would
      silently change scope the day a class is split for reasons unrelated to grading.

    **The resolution reached well past the original question.** Chasing what a section cap would buy
    showed that for ordinary tests it is equivalent to setting weights correctly, and that it only
    adds expressive power over pools whose magnitudes no denominator bounds, namely extra credit and
    penalties. That in turn exposed the deeper problem. Points force every weight in a suite to be
    recomputed by hand whenever a test is added or removed, purely to preserve proportions the
    instructor stated once. Hence **the weighting model in §4 "What a test is worth"**: `@weight` as
    a fraction of its enclosing scope, undeclared tests splitting the remainder, `Section` objects
    as named pools, and the three pool-arithmetic startup errors. It pays off more machinery than it
    adds: PrairieLearn's points-to-fraction conversion, `score_ceiling`'s `"max_points"` sentinel,
    and the run-wide `max_points` summation behind it all disappear. And `self.cur_test.score`
    became a fraction of a test's own weight, so test bodies no longer know what they are worth.

    **Four consequences worth stating rather than leaving to be discovered.** Proportional weighting
    produces repeating fractions, so per-test point displays on Gradescope will not always visibly
    sum to their section's total; §4 "Totalling the score" says to compute exactly and round once at
    serialization. `@extra_credit` is unusable on PrairieLearn, which clamps `score` to the range
    0.0 to 1.0 and requires extra credit to be split into separate questions. That is a
    discovery-time error on the PL platform, not a documentation note (§3
    `targets/prairielearn.py`). **`weight` became the one harness-level field that is read-only at
    test time**, because its value is validated suite-wide before the run starts and a mid-test
    reassignment would silently invalidate a check nothing re-runs. And **`self.submission.score`
    silently changed units.** `= 45` used to mean 45 points on Gradescope and now means 4500% of the
    submission, clamped to full marks. The fraction unit is now stated at that field and enforced by
    the same `[0.0, 1.0]` check `self.cur_test.score` gets.

    **Sections displaced classes as the primary display tier** (§4 "Test display order"). The
    `tests[]` sort key became
    `(section_rank, class_rank, effective_display_order, definition_index)`. Sections are the
    grouping a student perceives, and they are declared for that purpose. Classes are split for
    reasons no student sees, so ordering by class first would scatter a section that spans two
    classes, the same defect the class tier was introduced to fix, one level up. The class tier
    survives beneath it, ordering classes within a section, because a section holding two classes
    has that identical problem again.

17. **Where Gradescope's assignment point total lives: resolved as `PseudoField[X]`, a declared
    input to serialization that is never serialized. Superseded by item 23**, which retires
    `PseudoField` outright, since the value is an argument to `denominate()`. The hazard this item
    identified is unchanged and now lives in §3 `targets/`. Once weights became fractions,
    Gradescope needed a conversion factor it can never write down. Results.json has no top-level
    `max_score` field, because an assignment's point value lives in the Gradescope UI (§2).
    `CrossgradePolicy` was the first proposal and was wrong. It is defined as the knobs configuring
    *behavior rather than graded output*, and this is neither a behavior nor a preference but the
    unit the output is denominated in, a fact about the world outside the container. It would also
    have required inventing a per-platform tier the policy singleton does not have.

    Resolved as `PseudoField[X]` on the submission schema instead (§4 "`PseudoField[X]`: serializer
    input that is never output"), which is cheaper than a policy tier and sits next to the schema it
    converts. It is descriptor-backed and unannotated, so `@dataclass` does not collect it, which
    makes three things true at once. The natural override spelling, `max_points = 50` in a subclass,
    is the correct one. It stays writable at runtime. And "never emitted" costs nothing to enforce,
    because serializers iterate `dataclasses.fields()`. It reads as visibly different from an
    ordinary field in the class body, which was the deciding argument for the descriptor over a
    plain dataclass field. **No dataclass field is ever a `PseudoField` and no `PseudoField` is ever
    a dataclass field.** That disjointness is what keeps the rule mechanical rather than remembered.
    Declared without a default it is required, checked at discovery. Gradescope's `max_points` is
    declared that way for a reason: a default of `100` is silently wrong for every assignment not
    worth 100, and nothing in the container can validate it against the Gradescope UI.

    **A second, unrelated silent failure was found and closed on the way.** Subclassing a dataclass
    does not make the subclass a dataclass, so a course adding a field to an undecorated schema
    subclass gets an attribute that reads and writes normally and never reaches results.json.
    `@dataclass` on every schema subclass is now enforced at discovery, not through
    `__init_subclass__`, which runs before decorators are applied and would see every schema as
    undecorated (§4 "Every submission model subclass must carry `@dataclass`").

18. **What makes a run ungradable: resolved as attribution by origin, not by exception type**
    (revises §5). *(Refined by item 31, which splits "harness-attributable" into instructor and
    harness faults, gives `UngradableError` two subclasses, and stops treating an assertion outside
    a test body as a test failure.)* The intent is that a fault in *grading infrastructure* must
    never yield a plausible-looking grade. It should halt the run, mark the submission ungradable,
    record the error for the instructor, and tell the student to make contact. The tempting
    implementation, treating every non-`AssertionError` as such a fault, was rejected. That is the
    split `unittest` already uses to separate errors from failures, and it tracks whether an
    assertion was reached rather than whose fault the exception was. The most common
    non-`AssertionError` in a grading run is student code raising: a submission whose function
    throws inside `self.assertEqual(student.f(x), y)` is an ERROR by that classification. The rule
    would have taken the most common shape of a broken early-assignment submission, refused to grade
    any of it, and generated an instructor email. On Gradescope, which has no `gradable` field, it
    would also have left a recorded `0` for any student who did not write in.

    Resolved in two layers. **An `AssertionError` is always a test failure**, from anywhere,
    including `self.fail(...)`. An assertion is the instructor declaring a graded outcome, so there
    is nothing to attribute. This case has to be settled first. A first draft of this rule that
    omitted it was broken in the worst possible way: an `AssertionError` raised by an assertion
    carries frames only from the test file and `unittest`'s internals, never from the submission, so
    the origin rule below would have classified **every ordinary test failure in the suite** as
    broken infrastructure and halted the run. **Every other exception** is attributed to *where it
    came from*, which the adapter can determine because it already knows the submission root
    *(corrected: the check is against the working copy, §5)*. Any frame inside it makes it
    student-attributable, so the test fails and the run continues. No such frame, or an exception
    raised outside a test body at all, whether in module import, `setUpClass`, `setUp`, `tearDown`,
    discovery, weight resolution, or serialization, makes it harness-attributable, so the run halts
    as ungradable. Testing *any* frame rather than the deepest one is what handles student code
    raising from inside the standard library.

    `UngradableError` is the declared override of that inference, and its real justification is
    narrower than "an escape hatch." It is the case the origin rule cannot get right: a **harness
    fault occurring with a student frame on the stack**, where a test calls student code, which
    calls an instructor-supplied helper, and the helper is broken. A submission-root frame is
    present, so origin alone would score a bug in the course's own grading code as a student
    failure. It pairs with `self.fail(...)` and should be documented alongside it. `self.fail(...)`
    says *this is the student's problem, keep grading*. `UngradableError` says *this is my problem,
    stop*. It was named for the outcome it declares rather than for blame. `CrossgradeError` was the
    first spelling and was wrong twice over: a missing reference binary is not a harness defect, and
    that name was better spent on the base class of the harness's own raised errors, which is what
    it is now (§3 `errors.py`). The two are unrelated by design. `UngradableError` derives from
    `Exception` rather than `BaseException`, on the judgment that the unswallowable-signal treatment
    is disproportionate to how rarely courses wrap instructor-supplied code in a blanket handler.
    That leaves the signal catchable by a blanket `except Exception` in a test, so the mitigation is
    a documented catch-ordering rule rather than a mechanism. A mechanism was designed and rejected:
    recording the exception at construction and halting the run on finding one that never reached
    the harness. It would have made constructing an exception non-inert, and made
    `except UngradableError:` no longer handle it. Redefining what `except` means for its own
    exception types is a worse thing for a grading framework to do than leaving one uncommon
    authoring mistake undetected, and the cost would have fallen on every course that writes tests
    correctly. Two false positives are accepted, constructing one without raising it and catching
    one without re-raising, both being either meaningless or exactly the swallowing this exists to
    catch. This replaces §5's previous flat statement that per-test errors never abort the run; see
    §5 "Attributing an exception." What a partial `tests[]` contains when a halt does occur was left
    open here and is now settled, in item 19 below.

19. **What `tests[]` contains when a run halts as ungradable: resolved so that `tests[]` keeps one
    meaning always, with everything else moving to an `UngradableReason`** (was §6 item 7). The item
    offered three candidates: emit only what ran; emit every discovered test with an explicit
    `not_run` status; or emit only what ran plus a separate record of how far the run got. The
    second is not implementable as a uniform contract, and the reason generalizes. A halt can land
    in three phases with three different amounts of information available. Halting during discovery
    leaves no roster at all to emit. Halting mid-suite leaves a partial one. And halting in
    `tearDownClass` or `tearDownModule` leaves a **complete** `tests[]`, every entry green,
    distinguished from a graded run by nothing but `gradable: false`, a field Gradescope's schema
    does not have. A rule that applies only when discovery happened to finish is worse than no rule.

    **`tests[]` therefore means exactly one thing in every run, halted or not: these tests ran to
    completion and produced a result.** No status value that exists only on a failure path, and no
    mostly-empty `TestCaseResult` for a test that has no score, status, or output to report.
    Everything else lives on `RunResult.ungradable_reason` (§3 `result.py`): `phase`, `where`,
    `error_type`, `message`, `traceback`, and `tests_not_run`. `None` versus `[]` on that last field
    are different facts worth keeping distinct: no roster ever existed, against every test ran and a
    teardown hook died after them. `message` is separate from `traceback` for one case that earns
    it. `raise UngradableInstructorError("the reference solution binary is missing")` is the only
    part an author wrote by hand, and the only part fit to render as a single line.

    **Determining `phase` required choosing what to depend on, and the answer is nothing.** Class-
    and module-scoped hooks are free, since `unittest` synthesizes an `_ErrorHolder` whose id names
    both hook and location. The four *test*-scoped hooks are not: `setUp`, the test body,
    `tearDown`, and cleanups all reach `addError` against the same test id. Three ways to separate
    them were rejected. Overriding `unittest`'s `_callSetUp`, `_callTestMethod`, `_callTearDown`,
    and `_callCleanup` would work, and is safer than it looks, being signature-identical since 3.8,
    depended on in-tree by `IsolatedAsyncioTestCase`, with no deprecation signal through 3.15-dev.
    But it buys a private-API dependency whose failure mode is a *silently stale* field, and buys it
    for a distinction the traceback already records. Overriding the public `setUp` and `tearDown`
    and requiring `super()` cannot work at all. Nothing runs when `setUp` finishes, so the flag
    stays set through the entire test body and mislabels the most common phase of all. It also
    fights the `super().tearDown()`-last idiom, cannot see cleanups, and fails silently when an
    author forgets the call. Sniffing traceback frame names is the same private dependency, less
    reliably, without `super()` delegation. So **`phase: "test"` means "somewhere in this test's
    lifecycle,"** and the traceback says which part. A coarse field that is always true beats a
    fine-grained one that can lie. What remains private is only *names and string formats*, which
    degrade fail-soft: an unrecognized id yields `phase: "unknown"` with `where` and `traceback`
    intact.

    Two consequences fell out and are specced elsewhere. `RunResult.tests` moved to **execution
    order**, with display order becoming a separate step (§4 "Test display order"). That also makes
    a partial `tests[]` self-explanatory, since its last entry is the last test that completed. That
    step is now `order_tests()`, a transform (item 21), and **the ungradable chain omits it**, which
    is how the execution-order guarantee this item depends on is enforced: not as a constraint
    someone has to remember, but as a transform that isn't in the chain. And an **emitter** that
    raises cannot record itself in the object it was encoding, which is why the emergency writer
    lives on the adapter (§5, §3 `adapters/`).

    **The Gradescope projection was decided on evidence rather than from the docs.** `extra_data`
    was the first answer and is wrong. It renders in neither the student nor the instructor web UI,
    appearing only in the *next* submission's `submission_metadata.json`, a crash record delivered
    strictly after it could have helped. The settled shape is in §3 `targets/`: a student-facing
    message in top-level `output`, the traceback on stdout at `stdout_visibility: "hidden"`, and
    `tests[]` carrying every test that ran plus one synthetic entry that also holds the full
    traceback, with **every entry forced to `visibility: "hidden"`**. That override is intended. An
    instructor gets the whole partial breakdown, and a student gets no test list rather than a
    screen of green checkmarks beside a zero, which is the same principle §5's no-partial-grade rule
    already states, extended from the score to the breakdown.

20. **What a course's schemas are *for*: resolved as the data the course tracks, not a mirror of a
    platform's `results.json`.** The whole output redesign follows from this, and it started as a
    self-correction. The design had been treating `SubmissionData` and `GradingFields` as
    specifications of what would end up in `results.json`. That mental model has a cost that only
    shows up one step later: **once the fields are named after one platform's schema, the suite is
    tied to that platform**, which defeats §1's stated goal of tests that run anywhere. Worse, it
    created constant pressure to promote any field that looked "generic" up to harness level, since
    harness level was the only place a field could be platform-neutral. That pressure was the real
    source of several bad fields.

    Resolved by inverting the relationship. A course declares **the data it wants to track**, and
    writes **one projection chain per platform** over that model (§3 "Why the data model comes
    first"). This is not an N×M mapping framework; it is one model and many chains. The shipped
    platform models and chains remain, now framed as what they are: convenience bundles that trade
    portability for zero setup, named after their platform so adopting one reads as the commitment
    it is (§6 item 11).

    **The unmappable-data rule this settles.** A chain with no mapping for one of the course's
    fields drops it, silently. A Gradescope leaderboard has nowhere to go on PrairieLearn and should
    not have to be declared absent. This looked like a violation of the fail-loud principle and is
    not, on a distinction worth stating. **A harness-level field a platform cannot represent is a
    startup error**, as with `@extra_credit` on PL, where the harness promised something the
    platform cannot deliver. **A course field with no mapping in the course's own chain is
    legitimately dropped**, because omitting the mapping *is* the declaration. Who declared the
    intent is what separates them.

    **Four field decisions fell out, and one open question dissolved.**

    - **The per-test `message` is retired.** *(Reversed when partial credit was designed. See §4
      "Harness-level fields vs. field decorators.")* It was defended earlier as the field carrying failure
      text. Once the structured `failure` record exists and `diff` is its own field, what remains is
      a field with a format contract and no purpose contract: a blank slate. A course wanting a
      per-test note declares one on its own model, named for what it means there. See §4
      "Harness-level fields vs. field decorators."
    - **The submission-level `message` stays**, on a principle rather than on symmetry. It has a
      named job in the harness's own machinery, since §5's ungradable path must tell the student to
      contact the instructor, and that sentence needs a platform-independent home. Keep the text
      field the harness itself writes; drop the one that exists only for courses to fill.
    - **`hide_errors` is retired.** The argument that carried it was about deployment reality rather
      than aesthetics. §8's model is that the instructor's test treats the student program as an
      **external command**, so student code does not raise in-process and there is no traceback to
      suppress. An instructor who does import student code should catch and hide explicitly. And
      "your code crashed" is not actionable feedback. The one case it was good at, an assertion
      message leaking the expected answer, is covered by `assertEqual(a, b, msg=...)` with
      `longMessage = False`. *One related framing defect is worth carrying forward. Item 18 above
      justifies the origin rule with "student code raising inside
      `self.assertEqual(student.f(x), y)`," which presupposes importable-Python submissions. The
      rule still holds. The example it is defended with is now the exception rather than the common
      case, and should be revised when that item is next touched.*
    - **`diff` stays** as a harness-level field, though a test no longer sets it (§4 "Diffing student
      output"). It has real platform-independent
      behavior and a structured contract, which is the test §4's dividing line applies.
    - **§6 item 9 dissolved rather than being arbitrated.** Once `output` is a slot on Gradescope's
      emitted model that the emitter fills, and the per-test `message` no longer exists, there are
      not two writers to the same field, so there is no precedence question left.

21. **Too many responsibilities in one serializer: resolved into four stages, and the serializer
    stops existing as a single thing.** One function was doing aggregation, unit conversion,
    ordering, platform mapping, encoding, and size reduction, while `collector.py` did a seventh
    job, totalling, that belonged with the others. Six reasons to change in one place, and a course
    wanting to alter one of them had to reimplement the rest.

    Resolved as **run → collect → project → emit** (§3 "The output pipeline"). Projection is
    model-to-model and owns everything about *what the numbers are and how they're arranged*; emit
    is model-to-bytes and owns everything about *encoding and fitting the platform's budget*.
    "Projection" and "transform" were chosen over inventing new words because §3 and item 19 already
    use them for this.

    - **The pipeline is linear. Only emit loops, and only internally.** A fit stage that rewound to
      re-run a projection was proposed and rejected, because it re-runs expensive transforms, diffs
      and aggregation, to change a decision only the encoder makes. Emit's contract is "bytes that
      fit," so it reduces and re-encodes itself.
    - **The emit contract is `bytes`, not JSON.** Both current emitters produce JSON; nothing in the
      stage assumes it, which leaves a local-development text renderer an ordinary emitter rather
      than a special case.
    - **The reduction policy is platform-specific and settled.** PL runs the §6 item 4 ladder, and
      Gradescope runs nothing (§6 item 10). There is nothing generic to design.
    - **`collector.py` narrows to collecting.** `total_score` is gone from `RunResult` entirely, and
      the display sort is gone from both the collector and the model.
    - **Totalling is a projection, and a derived view would not have worked.**
      `RunResult.total_score()` as a pure method was the natural-looking alternative, following the
      display sort's precedent, and it has a hole. A view cannot express "the author already set
      this, use theirs," which is the case that makes a total worth having. See §4 "Totalling the
      score."
    - **The four numeric bounds moved out of `CrossgradePolicy` into the transforms that apply
      them.** A bound belongs adjacent to its operation, and a chain being one object makes "exactly
      one value per run" hold by construction. This leaves the policy singleton holding one setting
      (§6 item 13).
    - **Output-shape validation is the platform model's dataclass**, not a `jsonschema` check in the
      grading path. The type checker establishes at authoring time what a runtime check would
      re-verify on every submission.
    - **Two things stayed where they were, after being reconsidered.** Runaway-output collapse stays
      *before* diffing (§4 "Diffing student output"), because its job is a timeout safety property
      rather than an output-size one. Moving it into the projection stage would mean the differ
      still sees the pathological input. And the "did any course data go unused" diagnostic was
      walked back, because under the new framing an unmapped field is *expected*, so a report of
      them would be noise. *(The reasoning at the time also leaned on bracket keys being freeform.
      That half is gone, §7 item 27, but the conclusion does not depend on it: a chain that drops a
      course's field is the course saying so, §3 "Why the data model comes first".)*

22. **Making projections declarative without losing static checking: resolved with `|` composition
    plus factory functions.** The tension was real. A declarative list of steps,
    `transformations = [clamp(...), score_in_points, ...]`, is easy to read and edit, and a
    `list[Transform]` is homogeneous to a type checker, so nothing relates one element's output type
    to the next element's input type. Naming fields as strings, `sum_test_field("score", "total")`,
    has the same defect one level down, and worse, since a field-name typo then survives to the
    graded run, which the whole of §4's typing work exists to prevent.

    *(The signatures in this item were later found not to check anything; see item 33. The decision
    to compose with `|` stands.)*

    Resolved with `Transform[A, B]` and an `__or__` typed `(Transform[B, C]) -> Transform[A, C]`, so
    a chain reads like a pipeline and a mismatched pair is a type error naming both types at the
    point of composition (§3 `projection/transform.py`). Apache Beam's pipeline operator is the
    precedent. **Parameters reach a chain through factory functions returning a `Transform`**, so a
    chain's arguments are ordinary checked arguments at the call site. There are no late-bound
    keywords applied to an already-built chain, and no placeholder type a transform must accept. A
    configuration-file spelling was rejected on the same ground as the list.

    - **`ProjectionSet(normal, ungradable)` is the shipped, overridable unit**, and the pair is why
      §5's no-partial-grade rule is structural. The ungradable path runs a chain containing none of
      the transforms that produce a grade.
    - ~~**Unit types, narrowly.**~~ **Superseded; see item 28.** `UnitScoreModel` and `PointsModel`
      were introduced here as empty marker types, so `denominate(100) | clamp_total(0.0, 1.0)` would
      fail to compile. Separate fields for the fraction and the points, now `total_score` and
      `total_score_in_points`, make that composition harmless instead of illegal, which removed the
      reason for the markers. `UnitScoreModel` is gone, and `PointsModel` survives with real fields
      as a capability bound. *(The naming reasoning stands and is worth keeping. `FractionalModel`
      and `PercentageModel` were both rejected because 0.0 to 1.0 is a fraction, not a percentage,
      and §7 item 16 records a units-confusion scar from that looseness.)*
    - **Transforms are fine-grained by design.** Instructors are particular about grading
      arithmetic, and the unit of override should be the step they disagree with, not the chain.
    - **No accretion types.** Python has no intersection type, so "takes an `X`, returns an `X` plus
      one field" is not expressible as a signature, and transforms that add a value name a concrete
      output model. *(Item 28 gives this a better shape than it had here. A transform generic in
      `T`, bounded on the capability it needs, returns the same `T`, so the caller's extra fields
      survive without the transform naming them.)*
    - **A `projection` phase was added to `UngradableReason`** (§5), and a transform raising in the
      *ungradable* chain falls through to the emergency writer. There is no third chain.

23. **`PseudoField[X]` is retired entirely, three revisions after being introduced.** It existed to
    declare "an input to serialization that is never part of the output," with Gradescope's
    `max_points` as the motivating case and the generic platform's fold-in field name as the second.
    Both disappear under the pipeline split. A value a projection needs and never emits is **an
    argument to the projection**, which is what `denominate(max_points)` is, and the fold-in field
    name stopped existing at all once `fold_total()` writes into a platform-model slot the type
    checker verifies.

    A descriptor, its unannotated-so-`@dataclass`-ignores-it mechanism, the
    declared-without-a-default-means-required rule, the discovery-time unconfigured check, and the
    raise-on-unset-read backstop all go with it: five mechanisms replaced by a function parameter.
    The hazard it carried does not go away, and it is restated where the argument now lives (§3
    `targets/`). `max_points` must match the point value set on the Gradescope assignment, and
    nothing inside the container can check that. Item 17 is superseded.

24. **Whether projections mutate what they receive: resolved as no, with the model frozen so they
    can't.** Purity is what makes a chain reorderable, testable a step at a time, and possible to
    reason about, so it is worth enforcing rather than documenting. The freeze is **two-phase and
    lives in `collector.py`** (§3 "Immutability"). Each `TestCaseResult` freezes when its test
    finishes, so `cls.test_results` in `tearDownClass` is already read-only. That is correct, since
    a teardown editing a finished test's result is rewriting history. The whole `RunResult` freezes
    at the end of collection. **While tests run, everything stays mutable**, which is what §4's
    entire state model depends on.

    - **The type changes; there is no frozen flag.** A frozen instance is an instance of a generated
      frozen subclass, so a write raises rather than being checked against a boolean somebody could
      forget to consult. Author-facing docs must say so, since `type(result)` afterwards is a
      subclass of the declared class.
    - **The generated subclass is forced by the stdlib**, verified:
      `TypeError: cannot inherit frozen dataclass from a non-frozen one`. A hand-written frozen
      counterpart of a course's mutable model is not expressible, so `freeze()` builds one at
      runtime: a subclass with raising `__setattr__` and `__delattr__`, populated through
      `object.__setattr__`. Verified that reads, `isinstance`, and `dataclasses.fields()` all still
      behave.
    - **`attrs` and `frozendict` were both rejected.** `attrs` is reported to allow
      frozen-from-non-frozen inheritance (unverified, and it does not need verifying), but adopting
      it puts a dependency in the class model of every course's own code, in an image whose job is
      to run reliably in someone else's container (§3 "Python version"). `frozendict` solves only
      the mapping case, which `types.MappingProxyType` covers from the stdlib.
    - **`typing.ReadOnly` (PEP 705) is static-only.** A `ReadOnly` `TypedDict` key rejects
      assignment in a type checker and accepts it at runtime. Where runtime enforcement is the
      point, the answer is a frozen dataclass or a `MappingProxyType`.
    - **Collections freeze by kind, and the two halves differ.** Linear to `tuple` and set to
      `frozenset` are **copies**. Mapping to `MappingProxyType` is a **view** over the original
      dict. Worth documenting, since a course holding a surviving reference would see the
      difference.
    - **The guarantee stops at the ownership boundary**, by design. Harness-owned fields are frozen
      deeply into immutable types. A course's own fields are frozen only against *assignment*, so a
      plain list a course put there can still be appended to. Deep-freezing arbitrary
      course-supplied values would mean recursively rebuilding objects the harness knows nothing
      about, and getting that wrong corrupts data rather than protecting it.
    - **`dataclasses.replace` is the documented idiom** for "same model, one field changed," since
      hand-copying every field is tedious and is how a new field gets forgotten.

25. **`@section` is a stored per-test value: a spec defect, corrected.** §3 `weighting.py` said
    `@section` is not a `field()` instance because it "is class- or method-scoped membership, **not
    a per-test value**." The second half was wrong, and it mattered. The section-tier aggregation
    and ordering transforms both read membership straight off `TestCaseResult.section`, so it has to
    be recorded. The real reason `@section` cannot be a `field()` instance is mechanical and
    narrower: `field()` is method-scope only (§3 `decorators.py`), and `@section` must apply at
    class scope too. What is true is only that section membership is not *declared* per-test. It is
    *resolved* per-test, in the discovery pass, with the method decorator beating the class
    decorator beating `MAIN`. Same family of defect as the `@penalty` and `@extra_credit` gap in
    §4's decorator table.
26. **Whether the active platform is exposed to test code: resolved as yes, a module-level read-only
    string, and answering it settled how a course's code is organized per platform** (was §6 item
    14). The old position exposed nothing, on the reasoning that a test branching on the platform is
    what §1 forbids. That reasoning survives about *branching* and fails about *asking*. A course
    can already write `Path("/autograder").exists()`, and their version would not honor §3
    `__main__.py`'s resolution precedence, so it would disagree with the harness under a local root
    override, the case root overrides exist for. The platform was always reachable. The only
    question was whether the reachable answer was right. See §4 "The active platform."

    **Four asks were bundled inside the original question and only one of them wanted this
    feature.** Branching behavior inside a test body stays forbidden by §1. Formatting feedback
    differently belongs in the projection stage, which branches per target already. A course
    transform asserting which chain it is in is answerable at the chain's construction site, which
    knows. What remained was *declaring applicability*, as in this test only makes sense on
    Gradescope, and that turned out not to need a platform check either. The platform directory
    declares it structurally, and the platform-data mixin declares it in a way a type checker
    enforces (§4 "The active platform," final paragraph). The exposed value is for what is left
    over, and the documentation says so.

    **It is `str`, not an enum, and the reason is that the set is not ours to close.** An enum with
    members cannot be subclassed, so a harness-owned `Platform` would have forced every course
    targeting a fourth platform to call itself `generic`. The harness ships open string constants.
    The **course** declares its own `StrEnum` in `platforms/__init__.py`, which is where the set is
    actually known, and gets the typo safety back there. This direction is also the reversible one.
    A `StrEnum` member equals its string, so tightening later would leave every
    `platform == "gradescope"` working, while the reverse would break every course that had written
    `Platform.GRADESCOPE`. It is module-level rather than an attribute because the strongest use,
    `@skipUnless`, runs at class-definition time where no `self` exists.

    **What came with it, none of which the original question anticipated.** Once a course can
    declare platforms, four other things stopped having answers and needed new ones:

    - **A fixed `platforms/` package** (§3), holding `common/` and one directory per declared
      platform, with **selective import**: only `common/` and the resolved platform are ever
      imported. The declaration in `__init__.py` is validated in both directions. A resolved
      platform absent from it is an error, and a subdirectory absent from it is an error. The second
      check is the one that earns the declaration, since a misspelled `gradscope/` otherwise fails
      by never being imported, which nothing reports.
    - **Per-platform chain selection rather than in-chain branching** (§3 "Platforms"). One chain
      serving every platform was the first design and was rejected on typing. Its arms produce
      different platform models, so the chain's output is a union, and `Chain[A, B]` composition
      stops being checkable at the branch (§7 item 22). Selection keeps each chain typed against its
      own emitter, and the shared prefix is still written once in `common/projections.py`. This is
      also what left `branch()` with no platform justification (§6 item 17).
    - **Section tables that a platform may override by name** (§4 "What a test is worth"). Selective
      import makes the discovered test set differ per platform, so a suite whose Gradescope-only
      tests hold 20% of the regular-credit pool reaches PrairieLearn declaring `0.8` with nothing to
      absorb the rest: a startup error that was correct and unanswerable. Redistribution machinery
      was designed for this, with shares, a proportional fallback for absent recipients, and four
      new discovery checks, and then thrown away. Letting a platform **state the weights that apply
      on it** is more expressive than any derivation from a base, and it needs *no changes to §4's
      pool rules at all*. The merged table is validated by the checks that already existed.
    - **Resolution by declaration rather than inference** (§3 `__main__.py`). Path sniffing is gone.
      With a course-extensible platform set, a sniffing rung would have had to ask each
      course-declared platform *is this you?*, and every course beyond the shipped two would owe the
      harness a detector. Deleting it cost one `export` line in entrypoints the harness writes
      itself.

    **One thing this did not settle**, worth naming because the temptation was there: a platform
    *directory* declares which platform a test belongs to, but nothing yet says what happens when a
    test is skipped for any other reason. That is §6 item 15, and it became reachable rather than
    theoretical because platform-conditional skipping is now something an author would plausibly
    write.

27. **`TypedDict` keys versus dataclass fields for course and platform vocabulary: resolved so that
    everything is a dataclass field, and the whole freeform apparatus is deleted.** `self.grading`
    was a hybrid: the harness's fixed fields by attribute, an open-ended vocabulary by bracket,
    statically typed through a `TypedDict` a course extended by inheritance. It worked. What it
    cost, itemized, is what settled it. `Grading[F]` as a wrapper class, `GradingFields` as an
    extension point, `GradingData[F]` with a PEP 696 default, a three-case resolution rule for
    `Any`, an edit-distance "did you mean" backstop, a `CrossgradePolicy` setting to configure that
    backstop, `field()` routing between attribute and item assignment by field name, and a
    documented split that course-facing docs had to explain twice.

    **The measurement that decided it.** Pyright 1.1.411 strict checks ordinary attribute assignment
    on a plain dataclass for **both the name and the value type**. `self.cur_test.pionts = 1.0` and
    `self.cur_test.score = "half"` are both errors, with no machinery at all. The `TypedDict` bought
    the same static guarantee for keys, and everything in the list above existed to approximate, at
    runtime, what attributes get for free.

    **What was given up, and why it was the right trade.** The ad-hoc undeclared key,
    `self.grading["debug_snapshot"] = {...}`, is gone. It was the one capability the bracket side
    had, and it was less useful than it looked. An undeclared key is readable only by a chain that
    already knows its name, which is a declaration written somewhere nothing can check it. A course
    that wants a scratch field declares one, once, and everything downstream can see it.

    **What replaced the backstop is better than what it replaced**, and took two attempts. See item
    30, which supersedes the freeze-time scan this item originally specified. The end state is that
    an undeclared write raises on the line it is written on, and the backstop's whole configuration
    is gone.

    Consequences elsewhere: `state.py` loses its wrapper class (§3), axis 3 becomes
    `TestData[TI: TestCaseResult]` (§4 "The four axes"), `self.data` and `self.submission_history`
    become frozen dataclasses for the same reasons (§4 "Platform-provided input data"), and items 5,
    10 and 14 above are annotated where they describe the mechanism this replaces.

28. **Whether the data models should be generic: resolved as no type parameters, using subclassing
    plus field narrowing instead, which forces the models to be frozen.** The models were generic in
    their test type and their submission type, which works and costs a parameter list at every
    mention: on the model, on every `Transform` over it, on `ProjectionSet`, and on every
    intermediate model a course declares. Written out on a five-level hierarchy with three
    inheritance diamonds, the parameterized version needed a type-parameter list at every
    declaration site to restate what the class name already said.

    **Narrowing does the same job with no parameters, and it depends on one fact.** A type checker
    treats a mutable attribute as invariant, so narrowing an inherited field is an incompatible
    override. A frozen dataclass's attribute is read-only and therefore covariant, and the narrowing
    is accepted. Measured on that same hierarchy: 0 errors with the models frozen, 16
    `reportIncompatibleVariableOverride` with `frozen=True` removed and nothing else changed. So
    "the models are frozen" and "the models carry no type parameters" are one decision, not two (§3
    `projection/models.py`).

    **Three things fall out.** Transforms bind on the capability they need (`denominate`'s
    `T: PointsModel`) rather than on a platform, so the same arithmetic serves every
    points-denominated target and a course's own subclass survives the step as `T`. The
    `UnitScoreModel`/`PointsModel` empty-marker pair is retired, `total_score` and
    `total_score_in_points` being separate fields making the mistake unspellable rather than
    illegal. And the diamonds are accepted as correct: a course targeting two platforms writes one
    empty-bodied class per platform, because both halves are types something needs to name. Mixins
    were rejected, because a mixin cannot be the declared type of anything, so the course's common
    model would lose its name. Runtime class generation was rejected too, because a generated class
    is `Unknown` to a type checker, forfeiting every check the dataclass model exists to provide.

29. **Where the boundary between projection and emit falls: resolved so that projections are closed
    under `DataModel`, and the emitter has two type parameters.** The chain used to end in
    `to_gradescope()`, a transform producing the thing to be written. That made the last step of
    every chain a different kind of step from all the others, and it put the platform's wire
    vocabulary inside the projection stage, where `score` means a fraction while Gradescope's
    `score` means points. One word, two meanings, in one type hierarchy.

    Resolved as `Emitter[T: DataModel, R: EmitModel]` with `reshape` abstract, `serialize`
    defaulted, and `emit` composing them (§3 `emit.py`). `R` is pointedly not a `DataModel`, which
    is what lets `GSResults.score` mean points. Two shapes were tried and rejected on the way.
    **Letting each emitter define `reshape` without the base declaring it** enforces nothing.
    Nothing would tell a new platform's author the method exists, nothing would check its signature,
    and `emit` would have no way to call it. **A `Protocol`** cannot carry `serialize` and `emit` as
    real inherited implementations, so every platform would re-derive them and PrairieLearn's
    reduction ladder would have nowhere to live but a copy per emitter.

30. **Catching an undeclared field name on a mutable model: resolved by sealing the models, so the
    freeze-time scan item 27 specified never ships.** Item 27 established that a dataclass gives a
    course static checking on every field write for free, and left one gap. An undeclared
    *attribute* assignment is a type error and a silent runtime success, so a course running no type
    checker gets nothing. The answer recorded there was a scan at freeze time: compare each object's
    `__dict__` against `dataclasses.fields()` and report the difference, with a `grading_typo_check`
    setting to choose error, warn, or off. That was the best available answer under a constraint
    that turned out to be stated too strongly.

    **The constraint was "no `__setattr__` on a class the course inherits." The true constraint is
    "none a type checker can see."** A lexically declared `__setattr__` does silently disable
    pyright's attribute-name check on every subclass, verified against a control class that errors.
    Declared inside `if not TYPE_CHECKING:`, the method exists at runtime and does not exist to
    pyright, so both checks fire on the same line: `Cannot assign to attribute "pionts"` statically,
    and `AttributeError: HW3GS has no field 'pionts'` at runtime. Concealing *this* method is sound
    in a way concealing a method generally is not. It only narrows what is legal, so the type
    checker's model stays a strict subset of runtime behaviour, where declaring it lexically makes
    the type checker believe undeclared assignment is possible.

    **What was actually wanted all along was `__slots__` semantics**, and naming it that way is what
    found the answer. `__slots__` itself is unavailable: two slotted siblings that each add fields
    and share a base raise `TypeError: multiple bases have instance lay-out conflict`, and that
    merge is the diamond a course targeting two platforms writes (item 28). The layout is
    unavailable; the semantics are not.

    **The freeze-time scan is therefore deleted rather than kept alongside.** Sealing *prevents*
    what the scan *detected*, so the scan has nothing to find. It would walk every object in the run
    and report nothing, always. Where the two differed it was also worse. It fired after the test
    body returned rather than on the offending line, and it reported `functools.cached_property`'s
    cached value as a stray field, which the seal ignores correctly because `cached_property` writes
    `instance.__dict__` directly and never reaches `__setattr__` (verified).

    **Two things fell out that were not the goal.** A forgotten `@dataclass` on a subclass is now
    caught at that subclass's first field write, since it inherits its parent's
    `__dataclass_fields__` and its own annotation is not a field. §4's discovery-time check still
    fires first and stays, but the failure has a second catch. And `grading_typo_check` is deleted
    outright rather than moved, which leaves `CrossgradePolicy` holding nothing at all and sharpens
    §6 item 13 from "does one setting earn a module" to "does zero."

31. **Whose fault a halted run is: resolved as three kinds of fault, not two** (refines item 18).
    Item 18 divided exceptions into student-attributable and harness-attributable. That left two
    gaps. Every halt told the student that the grader had failed, which is wrong for a submission
    that does not compile. And "harness" covered both a course's own broken code and a bug in
    Crossgrade, which different people have to fix.

    Resolved as **submission, instructor and harness faults** (§5 "Attributing an exception").
    `UngradableError` became a base class with `UngradableSubmissionError` and
    `UngradableInstructorError` beneath it, so an instructor who stops a run also says why, and
    re-raising the base still covers both. `UngradableReason` gained `fault` and `fault_declared`.

    **Treating every student-looking failure outside a test body as a submission fault was proposed
    and rejected.** A traceback with student code in it is good evidence but not proof, because
    `setUpClass` may have passed that code a broken fixture. So the inferred message also tells the
    student how to dispute it. A failed assertion there is no evidence at all, so it is not blamed
    on the student unless the instructor says so.

32. **How `RunResult` becomes a `DataModel`: resolved with an explicit first step in every chain**
    (was §6 item 26, [issue #2](https://github.com/mfbutner/crossgrade/issues/2)). `start(Model)`
    builds the platform model and its per-test results from the run result (§3
    `projection/transform.py`). It raises if the target lacks a field the source has. Without that,
    a course field declared against a common base would disappear with nothing to report it.

    **Making `RunResult` the root `DataModel` was rejected**, because plain test results would still
    have to become the platform's version somewhere. **Converting in the adapter was rejected**
    because it hides the step and contradicts `ProjectionSet`, whose chains take a `RunResult`. The
    cost is one extra step per chain, and a chain that omits it does not type-check as a
    `Chain[RunResult, T]`.

33. **Chain type checking: resolved by putting the type parameter on each transform's `__call__`**
    (revises item 22). Item 22's signatures promised that a mismatched chain is a type error. Tested
    with pyright 1.1.411, they inferred `Unknown` and accepted one. `Chain[A, B]` is now the
    composed object, and `|` accepts any callable that takes the previous step's output (§3
    `projection/transform.py`). ADR 0004 is unchanged.

34. **Naming and defaulting the total: resolved as `total_score` and `total_score_in_points`, both
    unset until a transform writes them.** `DataModel` had no field for the total as a fraction.
    Calling it `score` would have given that word three meanings: one test's fraction, the
    submission's fraction, and Gradescope's points. `total_points` was rejected because Gradescope
    uses it for what an assignment is out of. Both start as `None` rather than `0.0`, so a chain
    that forgets a step fails loudly (§3 `projection/models.py`).

35. **How a test runs a student program: resolved as `run_student_program` and
    `compile_student_program`** (§8, ADRs 0012, 0013, 0016, 0017 and 0018). The slice covers
    programs run as a whole, since those are most assignments. Returning a timeout in the result was
    rejected, because a test that forgets to check it would grade partial output. A crash is
    returned, because some tests expect a nonzero exit. A helper for each language was rejected,
    because the harness can't predict which languages courses use.

## 8. Security & isolation (student code execution)

**This is a capability offered, not a requirement enforced.** The harness *provides* a way to run a
student submission so that it can only read, write, and execute within its own submission directory,
with no access to test files, correct answers, `data.json`, `serverFilesCourse/`, the harness's own
source, other students' work, or anything else in the container. Whether a given assignment's tests
route execution through it is the instructor's call. That is a scoping decision rather than an
oversight. The harness has no way to detect that a test invoked student code by some other route,
whether a bare `subprocess.run`, an `import`, or an `exec`, so a check would be unenforceable
theater. The boundary below is real when used and absent when not, and course-facing documentation
must say so in exactly those terms rather than implying a guarantee the harness cannot make.

**Why a subprocess is the mechanism.** The boundary is unachievable if student code is `import`ed
into the same Python process that runs the harness and its tests. An in-process import gives student
code the same OS-level permissions as the harness itself, so it can open any file the harness
process can open, including `data.json`'s `correct_answers` and hidden test source, whatever the
decorator metadata says. Getting the boundary at all requires a **separate process, under a
separate, unprivileged OS user**, distinct from the user running the harness. This also matches how
most submissions run. Often the submission isn't Python at all but a program to compile and invoke,
so "spawn a process and inspect what it did" is the natural starting point rather than an
accommodation.

**`crossgrade/isolation.py`** provides two class methods on `CrossgradeTestCase`, so they work in
tests and in `setUpClass`:

```python
@classmethod
def setUpClass(cls):
    cls.compile_student_program("g++ -Wall *.cpp -o main", shell=True)

def test_doubles(self):
    result = self.run_student_program("./main", stdin="21\n")
    self.assertEqual(result.exit_code, 0)
    self.assertEqual(result.stdout, "42\n")
```

| Parameter | Meaning |
|---|---|
| command | A list, or a string split with `shlex.split`. A string containing a wildcard, pipe, redirect or other shell syntax raises `CrossgradeError` that says to use `shell=True`. A list passes those characters literally. |
| `shell` | Run a string through `sh`, as `student`. |
| `stdin` | Text, or an absolute `Path`. The harness reads the file, so it can be one the student can't open. |
| `timeout` | 10 seconds by default, 60 for compiling. |
| `cwd` | The working copy by default. |
| `env` | Variables added to the default environment. |
| `max_output` | The limit for each of stdout and stderr, 10 MB by default. Base it on the expected answer with plenty of room, such as `max(100_000, 10 * len(expected))`. |
| `hide_details` | See "What the student sees" below. |

`ProgramResult` holds the command, working directory, environment, stdin, exit code, timeout status,
`stdout` and `stderr`. Invalid UTF-8 in either stream is replaced with `�`, and `stdout_bytes` and
`stderr_bytes` keep the original. This applies to compilers too.

`compile_student_program` is the same operation for any compiler. It also raises if the command
exits with a nonzero code. The harness knows nothing about languages, and a course can wrap the
method with its own flags.

**What is returned and what raises.** The method raises, not the test. An exception the test doesn't
catch leaves the test, and §5 decides what happens next.

| What happened | Result |
|---|---|
| Nonzero exit, or a crash from a signal | Returned. The test decides. |
| Timeout, or more than `max_output` | Raises `StudentProgramError` |
| Command inside the working copy that is missing or not executable | Raises `StudentProgramError` |
| A link out of the working copy, or a named pipe, left behind | Raises `StudentProgramError` |
| Compiler exits with a nonzero code | Raises `StudentProgramError`, with the compiler's output as its message |
| Command not found anywhere else, such as `gccc` | Raises `CrossgradeError` |

`StudentProgramError` is the base class of the first group. When a process ran, the exception
carries a `ProgramResult` with the output captured so far. Too much output raises because returning
shortened output could make a test compare incomplete text without knowing it. With `shell=True`, a
mistyped command is only exit code 127, so it looks like the student's failure. Running a passing
fixture catches that.

**Crashes inside a shell look different.** Without a shell, the harness starts the student program
itself and sees the signal, so a segmentation fault is exit code `-11`. With one, the shell sees the
signal and exits with 128 plus its number, `139`. The harness describes that as a crash too. The
shell is `sh` and not `bash`, because `sh` wrote "Segmentation fault" to stderr in every form tested
in the image, while `bash` wrote nothing for `./main | sort`. A test that needs bash syntax passes
`["bash", "-c", "..."]`. Documentation should state one limit: in a pipe, the exit code is the last
command's, so `./main | sort` exits with 0 even if `./main` crashes. Stderr then has the only sign
of the crash, and `hide_details=True` hides that from the student.

**The environment is built from scratch.** It has `PATH`, `HOME`, `USER` and a UTF-8 locale, plus
whatever `env` adds. Nothing else is inherited, because Gradescope passes `run_autograder` its
submission URLs and sometimes `BASIC_AUTH`. `PATH` is the harness's own with the course's Python
first, so `python3` is 3.14 and a compiler added to `PATH` in a Dockerfile is found. Documentation
should advise against `env=os.environ`, which exposes those values and sets `HOME` to `/root`. Pass
single variables instead.

**When a student process ends.** Once the process the test started exits or is stopped, the harness
kills every process owned by `student`, repeating until none are left, and only then returns (ADR
0017). Killing the process group misses a process that has left it. Killing them one at a time can
miss a program that keeps forking, so a helper running as `student` also calls `kill -1`, which ends
them all at once. The harness then checks the working copy, removes links that lead out of it and
named pipes, and raises if it found any. Without the check, a test running as root could follow a
student's link to a hidden test and print it, or wait forever on a pipe. Locally only the process
group can be killed.

**What the student sees.** When a test fails, its output lists each student program that test ran
(ADR 0018):

- the command, and any variables `env` added
- stdin, stdout and stderr, each shortened past 10,000 characters
- how it ended, such as "crashed: segmentation fault" or "stopped after 10 seconds"

The list starts with any student programs the test's class ran in `setUpClass`, labeled as run
before the tests. Running a student program once there and checking its output in several tests is a
normal pattern, and those students need the details too. Successful compiles are left out.

If a `StudentProgramError` stops the run, such as a timeout in `setUpClass`, the student's message
includes the same details for that student program.

With `hide_details=True` the student sees only how it ended, since a student program can print its
own input. The test still gets the full result. The instructor's log has all the details either way,
for failed tests, for student programs run in `setUpClass` and for one that stops the run. On
Gradescope, `add_hidden_details()` also puts them, with the traceback, in a hidden entry worth 0
points right after the failed test. If the run stops, the hidden entry that explains why has them.
The details are shortened in the same way everywhere, because Gradescope cuts the log at 100,000
characters by removing the middle. A test's own assertion messages aren't affected by
`hide_details`. A compile failure always shows the compiler's output.

Gradescope withholds the student's score while any test is hidden, so `tell_withheld_total()` puts
the total, in points, in the run's message. It doesn't if the course hid a test itself. Each test's
whole text and the run's message are limited to 20,000 characters. A Gradescope test with a diff is
HTML instead, with up to 30,000 characters for everything except its diffs and 90,000 in all.

A C++ segmentation fault usually prints nothing. Documentation should recommend compiling with
`-g -fsanitize=address`, which names the line.

**Semantics are identical whether or not the privilege drop is available.** On a developer machine
with no `student` user, the same call runs the same command with the same capture, timeout and
result, without the drop. Instructor test code is byte-identical locally and deployed, and only the
security boundary differs. **A deployed run never falls back to this.** If the harness isn't root,
the `student` user is missing or a private directory can't be locked, the run stops as an instructor
fault before any test runs. The likely cause is a course image that wasn't built from ours.

**Design**:
- Container image defines a dedicated low-privilege user `student` at build time, distinct from the
  user the harness/orchestrator runs as.
- **The harness runs as root.** See "Why the harness must be root" below; this is a requirement, not
  a default.
- Before any test runs, the harness copies, rather than symlinks, the student's submission into a
  working directory `chown`'d to `student` at mode `700`. See "The working copy" below for where it
  lives and why it is a copy at all.
- Everything else the student shouldn't touch, meaning test sources, `data.json`,
  `serverFilesCourse/`, harness code, and the results output path, is unreachable by `student` even
  if it tries to traverse out of its directory. See "Locking down everything else."
- `isolation.py` starts every student process as `student`, with no Linux capabilities and with
  `no_new_privs` set, so setuid programs such as `su` gain nothing. Never through `os.setuid()`
  inside a still-shared process. The working directory defaults to the working copy.
- `setpriv`, which gives up root, starts with an empty environment. `env` then sets the student
  process's variables. Otherwise a test that sets `LD_LIBRARY_PATH` or `LD_PRELOAD` would make root
  load a student's library.
- `cwd` is checked as `student`. A locked directory only stops a process from entering it, so one
  started inside `/crossgrade/course` could read the tests there.
- The link check follows each link itself, as the kernel would, and treats one it can't follow as
  leading out. `os.path.realpath` ignores errors, so a link chain through a very long path looked
  harmless while a test could still open the file. Directories nested too deeply to check are
  removed for the same reason. A check that takes more than 10 seconds stops the run as a submission
  fault, because a student can create any number of links.
- The harness alone writes `results.json`, after collecting output from the student subprocess. The
  student process has no write access to the results path, so it cannot fabricate or tamper with its
  own grade.
- This applies identically across every platform, since every image we build has the same `student`
  user and layout, and runs the same harness against untrusted submissions.

The image-level half of this, the `student` user plus the ownership and permission layout, is set up
unconditionally at build time regardless of what any assignment's tests do. Only the *invocation*
half is opt-in. An instructor who never calls the utility gets a harness image that is still
correctly partitioned. They just aren't standing behind the partition.

**Why the harness must be root.** The working copy is owned by `student`, and **a file's owner can
always `chmod` it**. So a submission can set its own files, or the working directory itself, to
`000` after running, and no ownership or group arrangement survives that. Inverting ownership
doesn't help: even with the harness owning the directory, any file the student process *creates*
inside it is student-owned and student-chmod-able. Default ACLs such as
`setfacl -d -m u:harness:rwx` look like a fix, but the owner controls a file's ACL too, so
`setfacl -b` removes it. Root is the only thing that reads regardless of mode, which is why the
harness user is root and not a `harness` account. The narrower alternative, non-root plus
`CAP_DAC_OVERRIDE` and `CAP_FOWNER`, isn't practically reachable here. The platform runs the
container and we don't control its `docker run` flags, and file capabilities on a Python interpreter
are both fragile and a worse idea than root.

Two things a non-root `student` still cannot do, which is why the boundary itself is unaffected:
give a file away to another user, since Linux enforces `_POSIX_CHOWN_RESTRICTED`, or change anything
outside the working copy except its home directory and shared temporary directories such as `/tmp`.
The only thing at risk without root is the *harness's* ability to read results back, and that
matters because of the incentive. A student who can't pass may prefer crashing the autograder to
taking a zero, and "harness couldn't read the output file" lands in `gradable=false` and manual
review (§5). The likelier version is mundane: a submission that runs `chmod -R 700 .` or sets an odd
umask locks the harness out by accident.

**The cost of root, stated plainly in course-facing docs:** instructor test code runs in-process as
root. This sharpens the warning under "Why a subprocess is the mechanism" above. `import`ing student
code does not just dissolve the boundary. It runs student code as root.

**The working copy, and why it is a copy at all.** It is not to protect the pristine submission. On
both platforms the container is ephemeral and the mount is already a per-run copy, so there is
nothing to preserve. The reason is **ownership**. The boundary requires the directory to be
`student`-owned and student-writable, for compile output and scratch files, and without a copy that
means `chown`ing and `chmod`ing the platform's own directory in place. In the mandatory tier-two
check (§3 "Local development workflow"), that directory is a **host bind mount**:

```bash
docker run -v ./fixtures/correct:/autograder/submission -v ./out:/autograder/results <image> /autograder/run_autograder
```

Bind mounts share inodes with the host, so an in-place `chown` rewrites the ownership of the
instructor's own fixture directory to a UID that exists only inside the container. On native Linux,
and on WSL2 with the files under the Linux filesystem, this propagates for real, and the instructor
can no longer edit their own fixture without `sudo`. That is a destructive side effect on files the
harness doesn't own, produced by a command the spec makes mandatory before every deploy. Copying
avoids it entirely, and costs nothing worth counting, since submissions are small. A second, weaker
benefit is surviving a read-only mount, where an in-place `chown` would fail and take down the whole
run.

**Where the working copy lives.** Deployed, it is a fixed absolute path outside every locked
directory: `/student/submission`. An earlier version put it at `/crossgrade/work/submission`, but
then `/crossgrade`, which also holds a Gradescope course's tests, couldn't be locked. The student
process has no reason to traverse into `/grade`, `/autograder` or `/crossgrade` at all. Locally the
harness isn't root and `/crossgrade` may not exist, so it goes in a subdirectory of the run's
working tree, the same tree `--keep-root` pins and that is already created per run. That keeps
everything a local run produces under one inspectable roof. `student_dir` therefore names different
places locally and deployed, which is fine because nothing hardcodes it (§4 "Filesystem paths a test
may use", and the documentation callout in §3).

**The working copy is wiped and recreated at the start of every run.** Removed and recreated, not
just emptied: the previous run left it `student`-owned and possibly chmod'd to something unhelpful,
and recreating re-establishes ownership and mode from scratch rather than inheriting whatever was
left behind (as root, nothing the student did can block the removal). Finding it non-empty is **not
an error**. Deployed containers are fresh per submission on both platforms, so it can only really
happen locally, where it is the normal state of every run after the first. What it prevents is the
worst failure shape in the design: last run's compiled binary is still present, this submission
fails to compile, and a test that runs `./a.out` and checks its output **passes**. A silent false
pass, for one line of cleanup.

**Submitted files lose their execute permission in the working copy.** Gradescope's script already
saves uploads without it, so a fixture's `./run.sh` would otherwise pass locally and fail for every
student. A test runs `bash run.sh` instead. Compiled programs aren't affected, because the compiler
sets the permission afterwards.

Two guards, since this is a recursive delete. **The path is harness-chosen and reachable by no
configuration channel**: not a flag, not an environment variable, and not `--keep-root`, which pins
the fixture working tree and is a different thing. So what it can delete is fixed by construction.
And it is sanity-checked before deletion, confirming it is under the expected parent and not a
symlink, which is squarely the fail-loud category. Locally, `local.py` reports the clear, saying
"cleared N items from `<path>`", alongside everything else it reports about where things landed.
Deployed, there is nothing to report. Silent deletion with no trace is the one variant to avoid.

**Locking down everything else.** The requirement is that `student` cannot read test sources,
`data.json`, `serverFilesCourse/`, harness source, or the results path, and that is **not** what the
filesystem gives by default. Files added to an image land at `644`, world-readable, so `student`
could read `correct_answers` out of `data.json` and read hidden test sources with everything
otherwise appearing to work. This must be an explicit build and startup step, not an implied
property.

It splits across two moments, because only part of the tree exists at build time. The image sets
mode `700` on the installed `crossgrade` package and on `/crossgrade`, which holds the tests in a
Gradescope image. Locking `/crossgrade` and not `/crossgrade/course` matters, because changing the
mode of a course mounted read-only fails. Everything under the platform root is placed by the
platform *when the container starts*: `/grade/data/data.json`, `/grade/serverFilesCourse/`, and
`/grade/tests/` on PrairieLearn, `/autograder/submission_metadata.json` and the mounted submission
on Gradescope. No Dockerfile can touch it. The harness handles that at startup with **one
`chmod 700` on the platform root itself**, `/grade` or `/autograder`, and sets the build-time locks
again in case a course's Dockerfile changed them. Denying traversal at the root denies everything
beneath it regardless of the modes the platform's files arrived with, touches one inode instead of
recursing, and is sufficient because the working copy lives outside the root and the student process
never needs to traverse in.

One side effect to document rather than fix: in the tier-two check `/grade` is a host bind mount, so
the `chmod 700` propagates to the instructor's fixture directory on the host. That is far milder
than the `chown` case that motivated the copy, since they still own it and `700` on one's own
directory is unremarkable. It should still be learned from the docs rather than discovered.

**Known limits, to state in author-facing docs:**

- Private files a course puts outside the locked directories are readable. Keep them with the tests.
- Anything a test copies into the working copy, such as a hidden `main.cpp`, is readable by student
  processes.
- Student processes can use the network where the platform allows it, so a student program could
  send its input elsewhere (§6 item 28).
- Files left in the working copy, `/tmp` or the `student` home directory stay there for later tests.

**Startup sequence.** Enough ordered steps have accumulated that prose alone would get this
implemented wrong. In order, before any test runs:

1. Resolve platform and adapter (§3 `__main__.py`).
2. Import `platforms/__init__.py`, check the declaration, and load `PROJECTIONS` (§3 "The course's
   `platforms/` package").
3. When deployed, check that the harness is root and the `student` user exists, then `chmod 700` the
   platform root, `/crossgrade` and the `crossgrade` package. Check as the student that none of them
   can be reached, because `chmod` reports success and does nothing on some filesystems, such as a
   Windows drive mounted in WSL. Any failure stops the run as an instructor fault.
4. Remove and recreate the working-copy directory.
5. Copy the submission in, without execute permission on files. Remove links that lead outside and
   named pipes. If there were any, stop the run as a submission fault.
6. `chown -R student:student`, directory mode `700`.
7. Attach the path attributes; parse `data.json` / `submission_metadata.json` (§4).
8. Discover tests and run.

Steps 4 through 6 happen **once per run, unconditionally**: not per test, and not contingent on
whether any test calls `isolation.py`. Unconditional keeps `student_dir` meaning one thing
regardless of how a suite is written, and once-per-run is what makes compilation in `setUpClass`
viable. The consequence to state in author-facing docs is that **tests are not isolated from each
other's mutations of `student_dir`**. That belongs next to the existing warning that execution order
is independent of display order (§4 "Test display order"), being the same family of
test-independence hazard.

Locally the copy still happens, with no `chown`, since there is no `student` user, so `student_dir`
points at the same kind of place in both environments. Tier one therefore copies twice: the fixture
root to a working tree, then the submission out of it into the working copy. That is redundant and
harmless, and noted here so it doesn't read as an oversight.

**Resource limits.** Each student process has a timeout and an output limit. CPU, memory, process
count and the size of files written to disk are not limited yet. Network access is §6 item 28.

The subprocess *communication protocol* is largely settled by the framing above and no longer needs
its own design pass. The operation is "run this command line, give me back exit code and captured
output," not an RPC into an importable library. The earlier open question here assumed the harness
would hand a test off to student code and collect a verdict, which presupposed Python-to-Python
submissions. Since submissions are often neither Python nor importable, the instructor's test stays
in the harness process and treats the student program as an external command. What remains open is
narrower: whether anything beyond stdout, stderr, and exit code needs to cross the boundary, such as
structured results from a student program that emits JSON. That can wait for a real assignment that
wants it.

## 9. Non-goals (for now)

- Supporting PrairieLearn's standard `pl-external-grader-results` element.
- Supporting Gradescope's zip-based (non-Docker) autograder path.
- Leaderboard-equivalent functionality on PrairieLearn.
- Step-debugging *student* code. Submissions are often not Python at all, being a program to compile
  and invoke rather than a module to import, so the harness aims debugger support at instructor and
  harness code, and captured-evidence reporting at everything on the other side of the process
  boundary. See §3 "Local development workflow."
