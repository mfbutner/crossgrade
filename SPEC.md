# Crossgrade Specification

## 1. Purpose

A Python `unittest`-based harness that runs a test suite and records its results — pass/fail status, scores, and arbitrary author-defined metadata — to a structured JSON file. Test authors write tests once, using decorators, without branching on where the results end up.

The harness ships two built-in **platforms** — **PrairieLearn** (external grading) and **Gradescope** (manual Docker autograder) — each bundling the adapter (where to find the submission, where to write results), the output pipeline (projections that turn the internal result model into that platform's model, plus the emitter that turns that model into bytes), and a ready-made data model (§4) needed to run a suite unmodified on that platform. A third, **generic** platform covers any deployment that's neither: submission location, results location, and the data model are all independently configurable, rather than assumed. See §3 "Platforms."

**Portability is a property of the course's data model, not of the shipped bundles.** A course that writes its own data model — the data it wants to track about a submission and its tests — and one projection chain per platform it targets has tests that run unmodified everywhere. A course that adopts a shipped platform bundle instead gets zero-ceremony setup and is tied to that platform, which is why the bundles carry the platform's name. See §3 "The output pipeline."

Style reference: [gradescope-utils](https://github.com/gradescope/gradescope-utils) decorator syntax (not necessarily its implementation) — see `project_goal.md`.

## 2. Platform facts (verified against docs)

### PrairieLearn (external grading)
- Container is given `/grade` containing `/grade/data/data.json` (params/answers), `/grade/student/` (submission), `/grade/tests/`, `/grade/serverFilesCourse/`.
- Must write `/grade/results/results.json`, **≤1MB — above that PrairieLearn reports an error rather than truncating, so an oversized file yields no grade at all.** Staying under it is therefore a hard guarantee the emit stage owes, not a quality target; see §6 item 4 for how it is met.
- **Everything written under `/grade` is retained in PrairieLearn's Jobs Page Report regardless of how the container exits** — normal finish, crash, or timeout. This is the only channel that survives the container being killed, and it is why diagnostic output goes to a separate file under `/grade/results` rather than into `results.json` (§3 `diagnostics.py`, §5).
- **Hard requirement: only `score` (float 0.0–1.0) is contractually required.** `gradable` (bool) is strongly conventional but the rest of the schema (`message`, `output`, `images`, `tests[]`, per-test `points`/`max_points`/etc.) is not enforced by PrairieLearn itself — it's just what the *standard* `pl-external-grader-results` rendering element happens to read.
- **We are not using `pl-external-grader-results`.** We will write our own PrairieLearn question element to render results, which means the JSON structure under (and alongside) `score`/`gradable` is entirely ours to define. This is the key design freedom: the PL output schema can be made structurally close to — or identical to — the internal result model, rather than a lossy subset of it.
- Timeout: 30s default, 600s max. Networking off by default (`enableNetworking` to enable).

### Gradescope (manual Docker)
- Image built `FROM gradescope/autograder-base` (or compatible base); no `setup.sh` needed, setup lives in the Dockerfile.
- Must provide executable `/autograder/run_autograder`.
- Submission mounted at `/autograder/submission`.
- Must write `/autograder/results/results.json` conforming to Gradescope's **fixed, enforced schema**: top-level `score`/`output`/`visibility`/`stdout_visibility`/`execution_time`/`extra_data`; `tests[]` with `score`, `max_score`, `status`, `name`, `number`, `tags`, `visibility`, `output`; optional `leaderboard[]`.
- This schema *is* enforced by Gradescope's platform — we have no freedom here.

### Asymmetry this creates
Gradescope is the constrained side (fixed schema, fixed decorator vocabulary it already understands). PrairieLearn is the flexible side (only `score` is fixed; everything else is negotiated between our own projection and our own future rendering element). Practical implication: **design the PrairieLearn platform model as a superset of what Gradescope needs rather than a stripped-down variant of it.** The custom PL element then just needs to know how to read it.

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
  diagnostics.py
  diff/
    request.py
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

*(`targets/` was `serializers/` in earlier revisions. The rename is not cosmetic: what those modules hold is no longer one function but a platform model, a set of transforms, a `ProjectionSet`, and an emitter — see "The output pipeline" below. The directory name is settled; what to call the two **routes** a course can take through it — adopt a platform bundle, or write a portable model of its own — is §6 item 11. How these shipped pieces relate to a course's own `platforms/<name>/` modules below — re-exported as defaults, wrapped, or replaced wholesale — is §6 item 20.)*

### The course's `platforms/` package

A course's grading code lives in a **`platforms/` package**, and its shape is fixed rather than conventional. `tests_dir` (§3 `__main__.py`) names where to find it.

```
platforms/
  __init__.py            # class Platforms(StrEnum) — the declaration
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

**`platforms/__init__.py` declares a course-owned `StrEnum` naming every platform the course targets**, and it is required — there is no flat, declaration-free layout.

```python
from crossgrade import GRADESCOPE, PRAIRIELEARN

class Platforms(StrEnum):
    GRADESCOPE = GRADESCOPE
    PRAIRIELEARN = PRAIRIELEARN
    CANVAS = "canvas"
```

The enum being **course-owned rather than harness-owned** is what makes it work at all. A harness-shipped enum could not be extended — Python forbids subclassing an enum that has members — so a course adding a platform would have had to call itself `generic` in its own predicates. The harness therefore ships open string constants and the course closes the set for itself, which buys typo safety back at the same time: `Platforms.CANVS` is an `AttributeError` where `"canvs"` was a silent `False` (§4 "The active platform").

**Import is selective**: only `common/` and the resolved platform's directory are ever imported. This is load-bearing, not an optimization — a Gradescope-only construct in `gradescope/projections.py` never executes under PrairieLearn, so it cannot fail at import time, and the platform-data mixin check below is left guarding genuinely misfiled code rather than the ordinary case.

**Startup order and its two checks.** Importing `platforms` runs `__init__.py` without pulling in any subpackage, so the declaration is always available before anything else is read:

1. Import `platforms/__init__.py`.
2. Resolve the platform (§3 `__main__.py`).
3. Resolved platform not in the declared set → **error**, naming both. A course declaring only Gradescope, run under PrairieLearn, fails with *this course declares support for: gradescope*, which is a far better outcome than grading against `common/` alone.
4. Any subdirectory of `platforms/` not in the declared set ∪ `{common}` → **error**, naming the offender and the declared set. This is the check that exists: a misspelled `gradscope/` is otherwise never imported, no error is raised anywhere, and those tests simply do not run.
5. Import `common/`, then `<platform>/`.

**The two checks are deliberately asymmetric.** A directory with no matching declaration is an error; a *declared* platform with no directory is fine, and means everything for that platform lives in `common/`. Guarding the first without forbidding the second is what keeps the check useful rather than merely strict.

**What each directory holds.** `common/` carries the schemas, sections, projections and tests shared by every platform; `<platform>/` carries that platform's own, plus its emitter. There is no `common/emitter.py` — an emitter writes one platform's specific results.json shape, so a platform-neutral one has nothing to do. The three merge rules are stated where each mechanism is: schemas by the leaf rule (`submission.py` below), projections by ordinary import-and-extend (`common/projections.py` exports the shared chain prefix), and sections by name (§4 "What a test is worth").

**A test belongs in a platform directory only if it cannot run at all elsewhere** — not if it merely *reports* differently. Feedback that varies by platform belongs in the projection stage, which already branches per target ("The output pipeline" below). Stated the other way: platform directories are for tests that need a capability the other platforms do not have (`submission_history`, `data["submitted_answers"]`, `serverFilesCourse`), and those tests are structurally different from their siblings rather than near-copies of them. This rule is what keeps the layout from inviting copy-paste drift, which is the one real hazard a per-platform tree creates; detecting the drift mechanically when it happens anyway is §6 item 21.

### Core modules

**`decorators.py`** — `field(name, schema=None)`: the single decorator factory (see §4). Method-scope only — seeds that test's `self.grading` with a default value, applied at class-definition time; routes to attribute assignment or dict-item assignment on `self.grading` depending on whether `name` is one of the harness's own core fields (§4 "Harness-level fields vs. field decorators"). The optional `schema` is the `GradingFields` extension `name` must be a declared key of, validated at import time so a decorator can never name a key its `TypedDict` doesn't have (§4 "Keeping the two representations honest"); omitted, no check runs, which is what keeps the freeform bracket side usable. Also defines `FieldDecorator[V]`, the `Protocol` a declaration site annotates with to give a decorator its value type — `field()` cannot derive one, since the type system has no `TypedDict` key-indexing operator, and an un-annotated decorator degrades to `Any` by design. Ships a pre-built `field()` instance for each harness-level field that takes one (`name`, `display_order`, `weight`, `status` — `score` and `diff` have none, both being dynamic-only) — course authors, and platforms, mint their own the same way for anything else.

**`errors.py`** — the harness's two exception roots, deliberately unrelated to each other. **`CrossgradeError(Exception)`** is the base class of every error the harness itself raises: the pool-arithmetic violations (§4 "What a test is worth"), two registered `CrossgradePolicy` or data-model subclasses, an undecorated data-model subclass, `@extra_credit` on the PrairieLearn platform, `@weight` above `1.0`, assignment to the resolved `weight`, and a `score` outside `[0.0, 1.0]`. (An arbitrary exception from a course-written transform is *not* a `CrossgradeError` — it is whatever the transform raised, recorded as `UngradableReason(phase="projection")`; see §5.) **`UngradableError(Exception)`** is not an error the harness raises but a signal a *course author* raises, to declare that a run cannot produce a grade (§5 "Attributing an exception"). They share no base because they are different kinds of thing — one reports a defect, the other requests an outcome — and nothing in the harness ever needs to catch both as one category. Author-facing code catches both by name when it catches broadly; see §5. Both are ordinary `Exception` subclasses with no construction-time side effects and no special catch semantics; a course that catches one has caught it (§5 "Attributing an exception").

**`weighting.py`** — the decorators that determine what a test is *worth*, and the resolution that turns them into numbers: `@weight(f)`, `@penalty(f)`, `@extra_credit(f)`, `@section(s)`, the `Section` class, and the `MAIN` sentinel (§4 "What a test is worth: `@weight`, sections, and the 100% pool"). Only `@weight` is a `field()` instance; the other three are not, and for two different reasons. `@penalty`/`@extra_credit` don't merely seed a `self.grading` field — they place a test *outside* the weighted pool and invert or zero its computed default. `@section` is excluded on a purely mechanical ground: `field()` is **method-scope only** (`decorators.py` above), and `@section` must apply at class scope too.

**Section membership is nevertheless a per-test value, recorded on the result.** An earlier revision of this line said it was "not a per-test value," which was wrong and misleading — the projections that aggregate per section and order `tests[]` by section (§3 "The output pipeline", §4 "Test display order") both read it straight off `TestCaseResult.section`. What is true is only that it is not *declared* per-test: an author may write the decorator on the class and have every test in it inherit the membership. Resolution — method decorator beats class decorator beats `MAIN` — happens in the discovery pass below, alongside weight resolution, and the resolved value is written onto each `TestCaseResult` like any other field.

This module also owns the discovery-time resolution pass that walks every collected test, assigns each one its effective weight (declared, or an equal share of its scope's remainder) and its resolved section, and raises on any of the pool violations §4 enumerates — all before the first test runs. Every platform-shipped bracket-side field gets one — Gradescope's `tags` and `visibility` decorators live in `targets/gradescope.py` next to the `TypedDict` that declares them (§4 "Platform-shipped fields get decorators too"); a course's own custom fields may have one if the course wants the sugar, and work fine without. (Submission-level/top-level fields are declared differently — as dataclass fields on a `RequiredSubmissionFields` subclass (a platform's own, or a course's), see `submission.py` and §4 — `field()` never applies to that scope.)

**`state.py`** — `Grading[F]`: hybrid object backing `self.grading` — attribute access for the harness's fixed core fields (`self.grading.score = 7`), bracket access for everything else (`self.grading["tags"] = [...]`; fresh per test, typed `Grading[F]`, `F` the type argument of the `GradingData[F]` mixin on the enclosing `TestCase`, the type parameter's declared default when the mixin is absent or unparameterized, or `Any` — checking disabled — when the course opted out with `GradingData[Any]`; see §4 "Four ways to spell a class's vocabulary"). The bracket side stays freeform: any key settable with no declaration, typo-checkable via TypedDict + runtime backstop; the dot side is a fixed, harness-defined set, typo-checked the same way ordinary attribute access is (see §4 "Harness-level fields vs. field decorators"). `self.submission` is a different kind of object entirely (fully attribute-based, no bracket side at all) — see `submission.py`. (`Omit`/`Omittable[X]` used to live here and no longer do: "leave this key out of the output" is a statement about a *platform model*, which is produced by a projection, so the vocabulary belongs to the emit stage — see `emit.py` and §4 "Omitting a field".)

**`submission.py`** — `RequiredSubmissionFields`: the core's own dataclass base — imposes exactly one field, `message: str | None = None`, the run's one piece of top-level feedback. It survives the removal of its per-test counterpart (§7 item 20) because it has a **named job in the harness's own machinery**: §5 requires an ungradable run to tell the student to contact the instructor, and that sentence needs a platform-independent home the ungradable projection can write into. Every target has somewhere to put it. Nothing else is imposed. Every field on every class in this hierarchy must carry a default (needed for zero-arg instantiation and for dataclass field-ordering across inheritance to stay valid). `__init_subclass__` registers course-authored subclasses (not platform-owned ones, which opt out via a `register=False` class-creation kwarg) into a module-level registry, so the harness can find the single course-defined data model at discovery time — the same import-time harvesting moment used elsewhere in the harness (see §4).

**The registry resolves to the single registered *leaf*** — the one registered class that no other registered class inherits from. The rule used to be "exactly one registered class," and the `platforms/` layout breaks that: `common/data_schemas.py` declares the course's shared schema and `<platform>/data_schemas.py` declares a subclass adding that platform's own fields, so under selective import two are registered and both are legitimate. Requiring the platform's to inherit the common one makes the pair a chain rather than a conflict, and taking the leaf resolves it with no special case for the course that has no platform-specific schema — there, common's *is* the leaf. Two registered classes that are genuine siblings, neither inheriting from the other, remain a startup error naming both, which is the case the original rule was written for and the only case it was ever right about.

**The per-platform "required fields" tier is gone.** Gradescope's and PrairieLearn's subclasses used to impose `score`, because the output stage folded the run's total into it. Nothing folds into a course's data model any more — the total is computed by a projection and written into the *platform* model (see "The output pipeline" below), which the course never declares. What each platform still ships is a **convenience** model (`GradescopeSubmissionData`, with `leaderboard`, `visibility`, and the rest), which a course may extend, ignore, or replace outright.

**`policy.py`** — `CrossgradePolicy`: the run-scoped harness-behavior config singleton. **It now holds exactly one setting, `grading_typo_check`** — the four numeric bounds (`score_floor`, `score_ceiling`, `extra_credit_ceiling`, `penalty_floor`) moved out, into arguments of the `clamp_*` transforms that apply them (§4 "Run-scoped behavior config: `CrossgradePolicy`", §3 "The output pipeline"). Whether a one-setting singleton still earns a module of its own is §6 item 13. A plain class, **not** a `unittest.TestCase` subclass and not part of any `TestCase`'s MRO, so unittest discovery never collects it. Registered exactly like `submission.py`'s schema hierarchy — `__init_subclass__` records course-authored subclasses into a module-level registry, discovery validates that at most one exists and falls back to `CrossgradePolicy` itself if none does — but with no per-platform tier, because nothing here is platform-mandated. `__main__.py` resolves it at the same discovery-time moment it resolves the data model, before any test runs.

**`testcase.py`** — `CrossgradeTestCase(unittest.TestCase)`, **non-generic on purpose**: every type parameter a course might want to vary lives on a separate mixin (`SubmissionData[Sub]`, `GradingData[F]`) rather than on this class, so `CrossgradeTestCase` can appear in any combination of bases without committing anybody's parameter — see §4 "The four axes of a `TestCase`". It lazily attaches `self.grading` (hybrid, seeded from method-level decorators) to each test instance, fresh per test. `self.submission` and `self.test_results` are shared, not per-test state, so they're attached as class attributes on `CrossgradeTestCase` itself instead (submission once for the whole run; `test_results` grown per-class by `collector.py`) — this makes `self.submission`/`cls.submission` (and `self.test_results`/`cls.test_results`) resolve to the same objects inside a test vs. inside `tearDownClass`, with no separate access mechanism (see §4). The filesystem paths a test may use — `student_dir`, plus `server_files_course_dir` on the `PrairieLearnPlatformData` mixin — are attached the same way, for the same reason (one value for the whole run, identical inside a test and inside `tearDownClass`); see §4 "Filesystem paths a test may use". `self.submission` itself is populated once, after discovery validates exactly one registered schema class exists (or falls back to the active platform's own default schema if none was registered), by instantiating it with zero arguments — every test gets it for free, with no per-class opt-in required (see §4). `__main__.py` owns both that population and the platform resolution it depends on, at discovery time, before any test runs. **Running a harness suite under a bare `python -m unittest` — which is what an editor's native test integration invokes — is not supported**: nothing resolves a platform, so `self.submission` is never attached. `CrossgradeTestCase` detects that state and fails with a message naming `python -m crossgrade` and pointing at the debugging setup guide (§3 "Local development workflow"), rather than letting an `AttributeError` surface from whichever test happened to touch `self.submission` first. Editor integration was considered and dropped: supporting it required making resolution lazy *and* making result collection runner-independent, two mechanisms whose only purpose was per-test gutter debugging, which a launch configuration covers adequately without them. Statically typing `self.submission` to a course's specific schema subclass is a separate, opt-in step via the `SubmissionData[Sub]` mixin, and typing `self.grading`'s bracket side to a class's own field vocabulary is the same kind of step via `GradingData[F]` (§4 "The four axes of a `TestCase`"); neither mixin is required to run, and neither is declared here. `class_display_order: float | None = None` is declared here too — the class-scoped tier of the display sort, read by `collector.py` when it orders `tests[]` (§4 "Test display order"); `None` means "unset" and is deliberately not `0.0`, which is a real value an author may choose. It is the *only* config attribute declared here. `CrossgradeTestCase.__init_subclass__` rejects `grading_typo_check`, `score_floor`, `score_ceiling`, `extra_credit_ceiling`, and `penalty_floor` appearing on a `TestCase` subclass, with a message naming the class, the attribute, and where the setting actually lives — `CrossgradePolicy` for the first, the corresponding `clamp_*` transform's argument for the four bounds (§3 "The output pipeline"). Setting any of them here used to be accepted and quietly meaningless in a multi-class suite, which is the failure this check exists to convert into an import-time error; the four bounds keep their entry in the check after moving to the projection stage precisely because that is still what an author writes from habit.

**`result.py`** — Platform-neutral dataclasses, the input to the projection stage:
- `TestCaseResult(name, score, weight, section, status, diff, display_order, definition_index, failure, ...)` — mirrors `self.grading`'s final state (core fields plus whatever bracket-side keys a platform or course added), plus the values `weighting.py` resolved at discovery (`weight`, `section`). `diff` is the computed diff model (§3 `diff/`), not the `DiffRequest` a test assigned — the request is an instruction, the model is the result, and only the latter is worth carrying past the point where the comparison actually ran. `failure` is the structured failure record — assertion message, exception type, traceback — replacing the free-text `message` field this model used to carry (§7 item 20).
- `RunResult(tests, execution_time, gradable, submission, ungradable_reason, ...)` — the collected `tests[]` plus the course's own submission-level data model instance. **It carries no `total_score`.** Totalling is a projection now (§7 item 21), so nothing between the collector and the projection stage holds a number the course could disagree with.
- `UngradableReason(phase, where, error_type, message, traceback, tests_not_run)` — the record of a run that halted (§5). `RunResult.ungradable_reason` is `None` for a run that completed, which is the single answer to "did this run finish," rather than leaving every reader to infer it from `gradable` (a field Gradescope's schema doesn't have) or from `len(tests)` (which a `tearDownClass` failure defeats — see §7 item 19).

**`RunResult.tests` holds results in execution order, always.** `tests` is exactly the order `unittest` ran things in. Execution order is stored because it is strictly the more informative of the two — display order is derivable from it, and it is not derivable from display order — and because for the shared-state bugs that make ordering matter at all, execution order is the only useful one. It also makes a partial `tests[]` self-explanatory: the last entry is the last test that completed. Reordering for display is `order_tests()`, a transform in the projection stage (§4 "Test display order"); `RunResult` has no `tests_in_display_order()` method and no sorting behavior of its own. An earlier revision put the sort here as a derived view, on the reasoning that every key it reads is already a field on `TestCaseResult`; that was true and beside the point once a projection stage existed, because a sort *is* a model-to-model transformation and homing it on the model made it a step a target could forget to call.

**`result.py` also owns `freeze()`**, the two-phase immutability helper described under "The output pipeline" below — it lives here because these are the types it freezes.

**`collector.py`** — `unittest.TestResult` subclass, and **deliberately nothing more than a collector**. After each test it reads the finished instance's `self.grading` (already merged: decorator defaults + any dynamic overrides), builds a `TestCaseResult`, freezes it, and both records it into `tests[]` and appends it to the owning class's `cls.test_results` (grouped by class — unittest runs every test in a class before that class's `tearDownClass`, so the list is always complete by the time `tearDownClass` sees it, see §4). After the whole run it reads the shared `self.submission` once, assembles `RunResult`, and freezes the whole thing before handing it to the projection stage. Records into `tests[]` in execution order and does **not** sort. It owns exactly one computation: each test's `score` fallback (`1.0` on pass / `0.0` on fail for a weighted test, `0.0` on pass / `1.0` on fail for a `@penalty` test, `1.0` on pass / `0.0` on fail for an `@extra_credit` test — see §4 "Totalling the score"), which is a per-test default with nowhere else to live, since the value it substitutes for is one a test body could have set.

**Everything else it used to compute is now a transform.** `total_score` — weighted sum, pool caps, clamps — was the only aggregate here, and it was in the wrong place twice over: it is a model-to-model computation, and as a fixed step in the collector it could not express "the author already set this, use theirs," which a pure derived view also could not (§7 item 21). Sorting was already the wrong place for the same reason. What remains is bundling what the run produced, which is what the name says.

**The collector also determines an `UngradableReason`'s `phase` and `where`, entirely from the shape of what `addError` hands it** — no instrumentation of `unittest`'s lifecycle is required, and none is done (§7 item 19). A class- or module-scoped hook failure arrives as a `_ErrorHolder` whose id already names both the hook and its location (`setUpClass (course.test_sort.TestSort)`, `setUpModule (course.test_sort)`, and the `tearDown` equivalents). A test-module import failure arrives as a `_FailedTest` — **which the collector must recognize explicitly**, because `unittest`'s loader swallows the `ImportError` and substitutes a placeholder that errors exactly like an ordinary test would. §5 requires a failed import to halt the run as ungradable, and the origin rule currently reaches that answer only incidentally (the `ImportError`'s frames are in the loader, not the submission root); recognizing the placeholder is what makes it hold by the stated rule rather than by luck, and the failure it prevents — one broken import becoming a single failed test while the other thirty-nine get graded — is precisely what §5 exists to stop. Anything else arriving at `addError` is a real `TestCase` and takes the phase `test`. `where` is stored as `unittest`'s own id verbatim and `phase` derived from it by prefix match, with an `unknown` fallback, so a change to those private id formats costs a label and never the underlying record.

Being a `TestResult` subclass, the collector is installed by whoever constructs the runner — always `runner.py`, since a harness run is always driven by `__main__.py` (see `testcase.py` above on why bare `python -m unittest` is unsupported). No mechanism is needed to make collection independent of the runner.

**`runner.py`** — `unittest.TextTestRunner` subclass; wraps the whole run in try/except so a crash still yields a valid `RunResult` with `gradable=False` instead of no output. That catch is disabled by `--no-catch`/`CROSSGRADE_DEBUG=1` (§3 "Local development workflow"), which re-raises instead — a deliberate, local-only violation of §5's never-exit-without-results.json rule, since a swallowed exception is invisible to a debugger's break-on-uncaught. **This flag must never take effect in a deployed container**: the entrypoints don't pass it, and it is ignored outright unless a root override (below) is in effect — a real deployment roots at `/autograder` or `/grade` with no override, so the escape hatch is unreachable there no matter what environment a student's submission somehow influences.

**`local.py`** — scaffolds a fixture root, runs the real platform against it, and reports where everything landed. Development-only; never invoked by a deployed entrypoint. Whether this is a dedicated `crossgrade local` CLI, flags on `python -m crossgrade`, or something thinner is §6 item 6 — the module is listed here for the capability, not as a commitment to a command surface. See §3 "Local development workflow."

**`diagnostics.py`** — the run's instructor-facing diagnostic log, written **incrementally** to a separate file under the adapter's results directory — never into `results.json`. It exists for one failure the rest of the machinery cannot reach: a container killed by the platform's timeout dies on SIGKILL, so `runner.py`'s catch never runs, the emergency writer never runs, and nothing at all is recorded (§5). PrairieLearn retains every file written under `/grade` in its Jobs Page Report no matter how the container exits (§2), so a file flushed as the run proceeds is the only artifact that survives being killed — and the last entry in it names the test that was in flight when the kill landed. Records per-test timing (including diff time), every diff that hit its `Diff_Timeout` and is therefore approximate, what `diff/trim.py` removed and why, what the §6 item 4 ladder dropped to fit the payload, and whether compression fired. Deliberately **not** student-facing and deliberately not subject to the 1MB rule, which governs `results.json` alone; it is nevertheless written with a size cap, since nothing else bounds it. On Gradescope the same content goes to **stdout**, which the platform captures independently of results.json — the channel §3 `targets/` already uses for the ungradable traceback — rather than to a second file.

Folding this into `results.json` instead was considered and rejected on PrairieLearn's own advice: it would mean rewriting that file as the run proceeds, opening with `gradable: false` so a kill mid-run cannot be mistaken for a valid submission, flipping it to `true` at the end, and keeping the file under 1MB **at every intermediate moment** — three invariants to hold correct under a process that can die between any two writes, to avoid one extra file.

**`diff/`** — everything about comparing expected output to a student's, split so that the parts with different reasons to change stay separable. `request.py` owns `DiffRequest`, the field a test assigns to ask for a diff (§4 "Diffing student output"). `engine.py` wraps `diff-match-patch`: the two-stage pipeline (line alignment via `diff_linesToChars`/`diff_main`/`diff_charsToLines`, then character-level `diff_main` within each changed line pair), `diff_cleanupSemantic` on every diff produced, the per-request `Diff_Timeout`, and the elapsed-time check that marks a diff approximate when the budget was consumed. `model.py` holds the platform-neutral diff result the engine produces and `result.py` carries. `render.py` turns that model into HTML — visible whitespace glyphs, collapsible unchanged runs, prev/next navigation — and is used by Gradescope's `to_gradescope()` transform; the PrairieLearn element renders the same model itself and does not call it. `trim.py` owns runaway-output trimming, which runs *before* diffing.

**`isolation.py`** — runs a student submission as a subprocess under the unprivileged `student` user, returning a result object retaining argv, working directory, environment, exit code, timeout status, and complete stdout/stderr. The capability the harness *offers* for running untrusted code behind a filesystem boundary; instructor tests opt into it, nothing enforces its use, and its semantics are identical with or without the privilege drop so local and deployed test code match. See §8.

### `adapters/`

Every path each platform adapter uses sits under a single root — `/autograder/{submission,results,submission_metadata.json}` and `/grade/{student,data,tests,serverFilesCourse,results}` — so both take a `root` constructor parameter defaulting to that platform's fixed path, with a `from_env()` wrapper reading `CROSSGRADE_GRADESCOPE_ROOT`/`CROSSGRADE_PL_ROOT` (the same constructor-plus-`from_env()` shape `GenericAdapter` already has). This is the entire mechanism behind local development (§3 "Local development workflow") and behind the harness's own tests, which construct adapters against a `tmp_path` directly. It does not reconsider "Gradescope's and PrairieLearn's platforms are fixed" (§3 "Platforms"): the *relative* structure, the schemas, and the field names stay exactly as the platforms dictate — only where the tree is rooted moves, and only when explicitly told to.

- **`gradescope.py`** — locate `<root>/submission`, `<root>/results`, `<root>/submission_metadata.json` (§4 "Platform-provided input data"); `root` defaults to `/autograder`.
- **`prairielearn.py`** — locate `<root>/student`, `<root>/data/data.json`, `<root>/results`, `<root>/serverFilesCourse` (§4 "Filesystem paths a test may use"); `root` defaults to `/grade`.

**Each adapter also names where `diagnostics.py` writes**, for the same reason it names everything else: the location is platform knowledge, and the diagnostic log has to be openable before the first test runs. PrairieLearn's is a file beside `results.json` under `<root>/results`, which the Jobs Page Report retains however the container exits (§2). Gradescope has no equivalent retained-file channel, so its adapter directs the same stream to **stdout**, which the platform captures regardless.

What an adapter locates is the submission directory **the platform provided**, which is not the directory tests see: the harness copies it into a working copy and exposes only that as `student_dir` (§8, §4 "Filesystem paths a test may use"). The platform's own directory is an adapter-internal detail, deliberately never surfaced to test code.
- **`generic.py`** — `GenericAdapter(submission_dir, results_path)`: a plain dataclass — the real config surface for a non-Gradescope/non-PrairieLearn deployment. `GenericAdapter.from_env()` reads `CROSSGRADE_SUBMISSION_DIR`/`CROSSGRADE_RESULTS_PATH` and constructs one, for the common container-entrypoint case; anyone embedding the harness as a library instead of via `python -m crossgrade` can construct `GenericAdapter` directly and skip the environment entirely (see §3 "Platforms").

**Each adapter also owns the emergency writer** — the last-resort path for the one failure the ordinary machinery cannot report on, an emitter that raises (§5). It lives here rather than in `emit.py` for the deciding reason that it must share no code with the thing that just broke; the adapter is additionally the right home because it is already resolved by the time any stage runs (which is exactly the scope of §5's never-exit-without-results.json guarantee) and already knows its platform's minimal shape — `{"gradable": false, ...}` on PrairieLearn, `{"score": 0, ...}` on Gradescope. It serializes **only the `UngradableReason`**, never the `RunResult`: the reason record is six fields of `str`/`list[str]` and trivially safe to `json.dumps`, whereas re-serializing `tests[]` means re-entering the code that failed, quite possibly on the same unserializable value. Two tiers, because even this can fail — a broken `__str__` on an exception argument takes it down — so it is itself wrapped, with a fixed constant blob behind it.

### The output pipeline

A run has **four stages**, and each one has a single kind of job:

| # | Stage | In → out | Owner |
|---|---|---|---|
| 1 | **run** | test suite → `self.grading`/`self.submission` state | `runner.py`, the course's tests |
| 2 | **collect** | that state → a frozen `RunResult` | `collector.py` |
| 3 | **project** | `RunResult` → the target's platform model | `projection/`, `targets/` |
| 4 | **emit** | platform model → `bytes` that fit the platform's budget | `emit.py` |

An earlier revision had one `serializer` function spanning stages 3 and 4 and part of 2. That bundling is what this split undoes: aggregation, unit conversion, ordering, platform mapping, encoding, and size reduction are six jobs with six different reasons to change, and a course that wants to alter one of them should not have to reimplement the other five.

**The pipeline is linear.** Nothing rewinds to an earlier stage. Stage 4 is the only one with a loop, and it is internal: emit's contract is "produce bytes that fit," so if the first encoding is too large it reduces and re-encodes *itself*, never re-running a projection. Having the fit check drive re-projection was considered and rejected — it would re-run the expensive transforms (diff assembly, aggregation) to change a decision only the encoder makes, and it would make the pipeline's shape depend on the size of its own output.

#### Why the data model comes first

The `SubmissionData`/`GradingFields` a course declares are **the data that course wants to track**, not a mirror of some platform's `results.json`. This is the reframe the rest of this section follows from. Treating them as wire mirrors was a mistake with a specific cost: once the fields are named after one platform's schema, the suite is tied to that platform, which defeats the harness's stated goal of tests that run anywhere (§1).

So the relationship is **one data model → one projection chain per platform**, not one schema per platform. A course names the things it cares about (`style_bonus`, `leaderboard`, `partial_reason`), writes a chain for each platform it deploys to, and its tests never mention a platform.

**A projection that has no mapping for one of the course's fields drops it, silently and correctly.** This looks like it contradicts the fail-loud principle everywhere else in this design, and does not, because of *who declared the intent*. A harness-level field a platform cannot represent is a startup error (`@extra_credit` on PrairieLearn — the harness promised something the platform cannot deliver). A field of the course's own, in a chain the course itself wrote, is different: omitting the mapping **is** the declaration. A course that puts leaderboard data in its model and targets both platforms wants its PrairieLearn chain to drop it, and having to say so twice would be noise.

#### `projection/transform.py` — `Transform[A, B]`

```python
class Transform[A, B]:
    def __call__(self, value: A) -> B: ...
    def __or__[C](self, other: Transform[B, C]) -> Transform[A, C]: ...
```

**Chains compose with `|`, and the composition is statically checked.** `__or__`'s signature makes a mismatched pair a type error at the point of composition, naming both types, rather than a runtime failure deep inside a graded run. The precedent is Apache Beam's pipeline operator, which reads the same way.

```python
projection = apply_weights() | sum_weighted() | fold_total() | clamp_total(0.0, 1.0)
```

Two alternatives were rejected on the same ground. **A list of transforms** (`transformations = [clamp(...), ...]`) loses the checking entirely: a `list[Transform]` is homogeneous to a type checker, so nothing relates one element's output type to the next one's input type. **String field names** (`sum_test_field("score", "total")`) lose it too, and worse — a typo in a field name is invisible until the run, and the whole point of §4's typing work is that field names are checkable. There is no configuration-file spelling for a chain for the same reason.

#### `projection/models.py` — `DataModel` and the unit types

```python
class DataModel: ...                    # base
class UnitScoreModel(DataModel): ...    # every score in this model is a 0.0–1.0 fraction
class PointsModel(DataModel): ...       # every score in this model is absolute points
```

**The unit types exist to catch one real error class: doing fraction arithmetic after denominating.** `clamp_total(0.0, 1.0)` is typed `Transform[M, M]` bound on `UnitScoreModel`, and `denominate(factor)` is typed `Transform[UnitScoreModel, PointsModel]` — so `denominate(100) | clamp_total(0.0, 1.0)` does not compile, which is exactly the mistake that would silently reduce a 100-point assignment to one point. `PrairieLearnModel` is a `UnitScoreModel` (PL's `score` is a fraction, §2); `GradescopeModel` is a `PointsModel` (Gradescope's is absolute, §2).

**These two are the whole set for now**, and more are added only when a transform has a real precondition that would otherwise fail silently. A type introduced where the error would already be loud buys nothing and costs a name.

*(Python has no intersection type, so there is no way to say "takes an `X` and returns an `X` plus one extra field." Transforms that add a value therefore name a concrete output model rather than accreting onto their input.)*

#### `projection/common.py` — the shared transforms

Every step is a **separate, individually replaceable transform**, deliberately finer-grained than the computation would need to be if it were one function. That granularity is the feature: instructors are particular about grading arithmetic, and the unit of override should be the step they disagree with, not the whole chain.

```python
def gradescope_standard(
    *,
    max_points: float,
    extra_credit_ceiling: float | None = None,
    penalty_floor: float | None = None,
    total_floor: float | None = 0.0,
    total_ceiling: float | None = 1.0,
) -> Transform[RunResult, GradescopeModel]:
    return (
        apply_weights()                                  # score × effective weight, per test
        | sum_section_pools() | clamp_section_pools()    # per-section subtotals and caps
        | sum_weighted() | sum_extra_credit() | sum_penalties()
        | clamp_extra_credit(0.0, extra_credit_ceiling)
        | clamp_penalties(penalty_floor, 0.0)
        | fold_total()                                   # the three pools → one total
        | clamp_total(total_floor, total_ceiling)        # last step in unit space
        | denominate(max_points)                         # UnitScoreModel → PointsModel
        | order_tests()                                  # the §4 display sort
        | to_gradescope()
    )
```

Three things this makes concrete:

- **Totalling is a projection, not a collector computation and not a derived view on the model.** A derived view cannot express "the author already set this, use theirs," which is the case that makes a total interesting; a fixed collector step cannot be replaced. As a chain of transforms, an author who totals differently swaps `fold_total()` and keeps everything else. See §7 item 21.
- **`score_floor`/`score_ceiling`/`extra_credit_ceiling`/`penalty_floor` are arguments to the transforms that apply them**, not settings on `CrossgradePolicy`. A bound belongs next to the operation it bounds. This is what empties `CrossgradePolicy` down to one setting (§6 item 13).
- **The display sort is `order_tests()`**, a transform, not a method on `RunResult` (§4 "Test display order").

**Chains are built by factory functions**, as above, which is how a chain gets parameters without the composition losing its typing. A parameterized transform is a function returning a `Transform`, so its arguments are ordinary arguments checked at the call site; there are no late-bound keyword arguments applied to an already-built chain, and no placeholder type a transform has to accept. The factory pattern belongs in author-facing documentation as *the* way to write a reusable chain.

#### `ProjectionSet` — the shipped, overridable unit

```python
@dataclass(frozen=True)
class ProjectionSet[T: DataModel]:
    normal: Transform[RunResult, T]
    ungradable: Transform[RunResult, T]
```

**There are two chains, always, and the second is why §5's no-partial-grade rule is structural rather than remembered.** An ungradable run does not run the normal chain with flags set; it runs a different chain, one that never totals, never denominates, and emits zeros. Nothing in the ungradable path can accidentally produce a plausible grade because the transforms that produce grades are not in it.

**The ungradable chain omits `order_tests()`.** §7 item 19 depends on `tests[]` being in execution order there — the last entry is the last test that completed, which is the diagnostic the instructor needs — so that chain simply does not reorder. This is a property of the chain, not an ordering constraint someone has to enforce.

A platform ships a `ProjectionSet`; a course overrides it by constructing its own. Overriding is expected, not exceptional — a course with its own data model *must* supply its own, since the shipped ones project the shipped models.

#### `emit.py` — model → bytes

```python
class Emitter[T: DataModel](Protocol):
    def __call__(self, model: T) -> bytes: ...
```

**The contract is bytes, not JSON.** Both platforms want JSON today and both emitters produce it, but nothing in the stage's shape assumes it — a local-development text renderer, or a future target wanting something else, is an emitter like any other rather than a special case bolted onto a JSON writer.

**Emit owns the size budget, and the loop is internal.** PrairieLearn's 1MB limit (§2) is a hard guarantee this stage owes, and it meets it with the §6 item 4 ladder: encode, and if the result is too large, compress, then drop failing tests' output round-robin by bytes, then truncate within a single oversized test from the end — re-encoding after each rung and never re-projecting.

**The reduction policy is platform-specific and settled.** PrairieLearn runs the ladder; Gradescope's emitter runs no reduction at all, because no Gradescope limit is known (§6 item 10). If one turns up, the stage already exists and needs a constant, not a restructure.

**`Omit`/`Omittable[X]` are emit-stage vocabulary** and live here (§4 "Omitting a field"). They describe whether a key appears in the encoded output, which is a statement about a platform model — the thing an emitter walks — not about the course's data model, whose fields reach the output only if a projection put them there.

**Output shape is validated by the platform model's own dataclass, not by a schema check in the grading path.** `GradescopeModel` is a dataclass whose fields *are* Gradescope's mandated schema (§2), so an emitter that iterates `dataclasses.fields()` cannot emit a key the platform does not have, and a projection that fails to produce one is a type error. Running `jsonschema` over the result at grading time was considered and rejected: it re-checks at runtime, on every student submission, a property the type system already establishes at authoring time.

#### Immutability: transforms are pure, and the model is frozen before they run

**A transform never mutates its input.** It returns a new model. This is what makes a chain reorderable, individually testable, and safe to reason about a step at a time — and it is the property the whole `|`-composition design rests on. `dataclasses.replace` is the idiom for "the same model with one field changed," and belongs in author-facing documentation as such, since hand-copying every field is both tedious and the way a new field gets forgotten.

**The freeze is two-phase, and it happens in `collector.py`.**

1. **Each `TestCaseResult` is frozen the moment its test finishes.** So `cls.test_results` inside `tearDownClass` is already read-only — which is correct: those tests are over, and a `tearDownClass` that edits a finished test's result is rewriting history.
2. **The whole `RunResult` is frozen at the end of collection**, before the projection stage sees it.

**While tests are running, everything is mutable.** `self.grading` and `self.submission` are ordinary read-write objects for the entire run stage; that is the mechanism §4 is built on. The freeze is the boundary between stage 2 and stage 3, not a mode the harness runs in.

**The type changes; there is no frozen flag.** A frozen instance is an instance of a generated frozen subclass, so an attempted write raises `FrozenInstanceError` rather than being checked against a boolean somebody could forget to consult. **This must be called out in author-facing documentation**, because `type(result)` after collection is not the class the course declared — it is a subclass of it, so `isinstance` and `dataclasses.fields()` both behave, but the name differs.

**Why a generated subclass rather than a frozen base class.** The stdlib refuses it outright: `TypeError: cannot inherit frozen dataclass from a non-frozen one`, verified. So a course's mutable `@dataclass` data model cannot have a frozen counterpart written by hand. `freeze()` (§3 `result.py`) builds one at runtime instead — a subclass of the instance's own class whose `__setattr__`/`__delattr__` raise, populated field by field via `object.__setattr__`. Verified working: reads, `isinstance`, and `dataclasses.fields()` all behave; writes raise.

Two dependencies were considered and rejected. **`attrs`** is reported to permit frozen-from-non-frozen inheritance — *not verified here, and it does not need to be*, because adopting it would mean the harness's data models are `attrs` classes rather than dataclasses — a dependency in the class model of every course's own code, in an image whose job is to run reliably in someone else's grading container (§3 "Python version"). **`frozendict`** solves only the mapping case, which `types.MappingProxyType` already covers from the stdlib.

**`typing.ReadOnly` (PEP 705) is static-only and therefore not sufficient on its own.** Assigning to a `ReadOnly` `TypedDict` key is a type error and an ordinary successful runtime assignment. Where runtime enforcement is wanted, the answer is a frozen dataclass or a `MappingProxyType`, not an annotation.

**What gets frozen, by collection kind** — and the two halves behave differently, which is worth stating rather than discovering:

| Kind | Frozen as | Copy or view |
|---|---|---|
| linear (`list`, `deque`) | `tuple` | **copy** |
| set | `frozenset` | **copy** |
| mapping (`dict`, and `TypedDict` at runtime) | `types.MappingProxyType` | **view** |

The asymmetry matters: `tuple(xs)` and `frozenset(xs)` snapshot their contents, so a later mutation of the original is invisible. `MappingProxyType(d)` wraps `d` live, so mutating `d` through any surviving reference *is* visible through the proxy. Nothing in the harness holds such a reference after the freeze, but a course that stashed one during the run would see the difference, and the docs should say so.

**The ownership boundary — and this is where the guarantee stops.** Freezing is deep for values the harness owns and shallow for values a course supplied:

- **Harness-owned fields** — `tests`, `weight`, `section`, `status`, the diff model, the platform models' own collections — are frozen and converted to the immutable type for their kind. This is a real guarantee.
- **A course's own fields** are frozen only against *assignment*. `submission.leaderboard = [...]` raises; `submission.leaderboard.append(...)` does not, if the value is a plain list the course put there. Same at the test level.

This is deliberate. Deep-freezing arbitrary course-supplied values would mean recursively rebuilding objects the harness knows nothing about — a course may legitimately record a domain object, not just JSON-shaped data — and getting it wrong would corrupt the data rather than protect it. What the harness guarantees is that *its own* record of the run cannot be restructured, and that a transform cannot rewire the model it was handed. A transform that reaches inside a course's own mutable value and mutates it is a bug in that transform, caught by review rather than by the type system.

### `targets/`

Each module holds one platform's whole output half: its platform model, its transforms, its `ProjectionSet`, its emitter, and the `TestCase`-facing pieces (platform-data mixin, convenience data model, per-test field vocabulary) that go with it.

**Diffs are computed once, in the grading container, and never by a renderer.** Both targets receive the same already-computed diff model (§3 `diff/`, §4 "Diffing student output") and differ only in how they carry it: Gradescope's calls `diff/render.py` to produce HTML, because its `output` field is a string and the platform renders it; PrairieLearn's emits the model structurally for the custom element to render. Computing in the grader rather than at render time is not an optimization but a scheduling decision — the grading container's timeout is configurable up to 600s (§2), while a PrairieLearn element must have the whole page rendered within 5–10 seconds, and a single hard diff can consume ten. Element-side caching does not rescue that, because the render that must fit the budget is the *first* one, which is the student who has just submitted. See §6 item 4.

**Ordering `tests[]` for display is a transform in each shipped chain** (`order_tests()`), not the collector's job and not a method on `RunResult`: `RunResult.tests` arrives in execution order and the sort is a step like any other (§4 "Test display order"). On Gradescope the step is load-bearing rather than cosmetic: the harness ships no `number` field at all (§4 "Gradescope's own `number` field, retired"), so Gradescope falls back to array position and the chain's ordering is the only thing controlling what a student sees. A chain that omits the step emits execution order, which is exactly what the ungradable chain wants and nothing else does.

- **`gradescope.py`** — `GradescopeModel` (a `PointsModel` whose fields are Gradescope's fixed results.json schema, §2) plus `gradescope_standard()`, the `ProjectionSet` factory shown above, and the JSON emitter. **`max_points` is an argument to that factory**, not a field on anything — it is the conversion factor `denominate()` needs to turn the harness's `0.0`–`1.0` fraction into the absolute points Gradescope's top-level `score` expects, and results.json has no field to write it into. This is what retired `PseudoField[X]` entirely (§7 item 23): a value a projection needs and never emits is just a parameter of the projection. The same factor produces each test's `max_score` (its effective weight × `max_points`) and `score` (its resolved fraction × that). The module also owns `GradescopeSubmissionData` (the convenience data model: `execution_time`, `visibility`, `stdout_visibility`, `output`, `extra_data`, `leaderboard`) and the per-test `GradescopeGradingFields` (`tags`, `visibility`) together with the `tags`/`visibility` decorators that mirror it (§4 "Platform-shipped fields get decorators too"), and `GradescopePlatformData`, the non-generic mixin carrying `submission_history` (§4 "Platform-provided input data").

    **The one hazard nothing in the container can check**: `max_points` must match the point value set on the Gradescope assignment itself. Set the assignment to 50 and pass `max_points=100`, and an 87% submission emits `score: 87.0` against a 50-point assignment. Nothing in results.json can detect this, which is why the argument is required rather than defaulted, and it belongs in course-facing documentation next to the factory.

    **This target is also a renderer**, which no other one is. Gradescope's schema mandates a per-test `output` *string* (§2), and there is no harness-level field of that name to copy into it (§4 "Harness-level fields vs. field decorators"), so `to_gradescope()` composes the string — from the structured failure record, the rendered diff (`diff/render.py`), and the invocation record. Gradescope's two `output` fields are **Gradescope-specific model fields**, filled by the projection: the per-test one described here, and the submission-level one that carries the ungradable student-facing message (§7 item 19). Since `output` is now a slot the projection writes rather than a field a test sets, there is no second writer and no precedence question — which is how §6 item 9 dissolved (§7 item 20).
- **`prairielearn.py`** — `PrairieLearnModel` (a `UnitScoreModel`, our own results.json schema, superset-compatible with the internal model and consumed later by our custom pl-question-element) plus `prairielearn_standard()` and two emitters. The plain one writes JSON and nothing else. **`PLCodingAssignmentEmitter` is the one that runs the §6 item 4 reduction ladder, and a course opts into it explicitly.** The ladder is not a platform-level service: its baseline is *failing tests carry their full diff*, rung 2 drops those diffs whole and rung 3 trims the last one remaining, so every rung is a lossy decision about an artifact only a coding assignment produces. PrairieLearn's external grader is not a coding-assignment service — the same question types can grade work whose output has no diffs in it at all — and truncating an unfamiliar structured payload *from the end* is a judgement the harness has no basis for making on a course's behalf. Running the ladder unconditionally cost nothing in bytes (§6 item 4 measures it as a backstop that rarely fires, not a routine path); what it cost was the harness silently discarding data it did not understand. Its chain is the Gradescope one **minus `denominate()`**: `total_score` is already the `0.0`–`1.0` fraction PL's `score` requires (§2), so the weighting model produces PL's native unit directly (§4 "What a test is worth"). Also owns the discovery-time rejection of `@extra_credit` on this platform: PL clamps `score` to `0.0`–`1.0` and has no way to represent a total above full marks, so extra credit on PL must be split into separate PL questions ([assessment docs](https://docs.prairielearn.com/assessment)) rather than expressed inside one grading run. Accepting the decorator and silently discarding the points would be the quietest possible wrong answer, so it is a startup error naming the test — the same treatment `--submission` gets under `--platform prairielearn` (§6). `@penalty` is unaffected and works normally on PL, since the default `total_floor` of `0.0` keeps the total in range. Also owns `PrairieLearnPlatformData`, the non-generic mixin carrying `data` and `server_files_course_dir` (§4 "Platform-provided input data", "Filesystem paths a test may use"), exported individually like Gradescope's, and `PrairieLearnTestCase` — and, deliberately, **nothing on the per-test vocabulary axis**, because PL ships no bracket-side fields of its own yet (§4 "The four axes of a `TestCase`"). When it does, they get decorators alongside the declarations, the same as Gradescope's.
- **`generic.py`** — reflects the course's own data model directly into JSON: the names on the model are the names in the output. Its chain has no denomination step and no platform mapping, only the aggregation and ordering transforms the course chooses to include. What used to need configuring here — which field the total folds into, what unit to denominate in — is now stated by which transforms the course puts in its chain and what it passes them, so the generic target needs no configuration surface of its own.

**Every piece of every target is exported individually, not only through the bundle** — the platform model, the individual transforms, the `ProjectionSet` factory, the emitter, the platform-data mixin, the convenience data model, and the grading-fields `TypedDict`. `GradescopeTestCase` is one pre-made assembly, never the only route to any of them (§4 "The four axes of a `TestCase`"). A course adopting a shipped bundle wholesale is choosing platform lock-in, knowingly — which is why the bundles carry the platform's name.

**Targets introduce no run-varying values of their own** — no timestamps, hostnames, iteration-order nondeterminism, or names invented during projection or emit reach results.json unless a field's entire purpose is to carry one (`execution_time`). Given the same fixture, the same submission, **and the same configured paths**, two runs produce byte-identical output. This costs nothing to honor now and is what keeps golden-file/snapshot comparison viable later (§6); the feature itself is deliberately deferred, but determinism can't be retrofitted cheaply once several targets have each violated it in their own way. Transforms being pure (below) is most of what makes this hold.

The paths qualifier is load-bearing, not a hedge. Absolute paths legitimately reach `output` by routes the projection doesn't control: tracebacks carry the test file's path, and `isolation.py`'s copy-pasteable repro command embeds argv and working directory by design (§8). A deployed container satisfies the qualifier automatically, since every path in play is fixed; a local run satisfies it under `--keep-root`, which pins the working tree, but not under the default temp tree, where the tree's name changes every run. The earlier, unqualified form of this rule ("two runs over the same fixture produce byte-identical output") was false for that default local case, and stating the condition makes the constraint checkable — "did this stage invent this value?" has an answer, where "is this byte-identical?" quietly depended on how the run was launched. Nothing is conceded beyond paths describing where a run happened; §6 item 5's two consumers both run against pinned paths either way.

**Projecting an `UngradableReason` is each target's ungradable chain**, and the three differ because their platforms do. `generic.py` reflects the field like any other, nested. `prairielearn.py` emits it structurally into our own schema alongside `gradable: false`; how the custom element *renders* it is deliberately still open (§6 item 1). `gradescope.py` has the constrained case and the settled answer (§7 item 19): top-level `output` carries a student-facing message — the grader failed, this is not your submission's fault, the `0` is not a final grade, contact your instructor — at `visibility: "visible"`; the full traceback goes to **stdout** at `stdout_visibility: "hidden"`; and `tests[]` carries every test that actually ran **plus one synthetic entry** holding a structured summary of the reason (phase, `where`, error type, message, how many tests ran, and a pointer to the autograder output for the full traceback), scored `0`/`0` so it stays out of the arithmetic, sorted first so it leads the instructor's view. **Every entry is forced to `visibility: "hidden"` on this path**, author-set values included — the instructor gets the complete partial breakdown, and the student gets no test list at all rather than a screen of green checkmarks next to a zero. That override is a transform on a failure path, not the field-*value* validation §4 forbids.

Two things about that shape are not arbitrary. The synthetic entry does not violate `tests[]`'s invariant (§7 item 19 — *these tests ran to completion*), because the invariant governs `RunResult.tests`, the model, and this entry is manufactured by the ungradable chain into the *platform* model and exists nowhere else; it is the same model-records-everything/projections-interpret split applied in the other direction. And stdout is redundant with the synthetic entry **on purpose**: it is captured by Gradescope independently of results.json, so it is the only channel that survives the emergency writer itself failing, and a traceback is going there anyway. `extra_data` was tried first and rejected on evidence — it renders in neither the student nor the instructor web UI, reaching an instructor only through the *next* submission's `submission_metadata.json` (§4 "Platform-provided input data"), which delivers a crash record strictly after it could have been useful.

### `__main__.py`

Platform resolution, test discovery, run, serialize, write results.json. Resolving no platform at all is a hard failure — see §5.

**Resolution precedence**, highest first:

1. `CROSSGRADE_PLATFORM` — explicit, wins over everything.
2. A root-override env var (`CROSSGRADE_GRADESCOPE_ROOT`/`CROSSGRADE_PL_ROOT`, §3 `adapters/`) — setting one both selects that platform and re-roots it, so local development needs one variable for platform and location. Available only for the shipped platforms, since it is the adapter that a root re-roots. (`CROSSGRADE_TESTS_DIR` is orthogonal and never participates in platform selection — see below.)
3. Hard failure.

**The platform is always stated, never inferred.** Path sniffing (`/autograder` exists vs `/grade` exists) was a rung of this list and has been removed, along with a `GenericAdapter.from_env()` fallback rung below it. Sniffing cost nothing to delete: the harness writes both deployed entrypoints itself (§3 "Docker packaging"), and each already exports `CROSSGRADE_TESTS_DIR`, so selecting the platform is one more `export` in a file we control. What it bought was an inference that only ever fired when the entrypoint failed to state the platform — which our entrypoints do not — and what it cost was an extension point. Once a course can declare platforms of its own (§3 "The course's `platforms/` package"), a sniffing rung would have to ask each course-declared platform *is this you?*, and every course targeting anything beyond Gradescope and PrairieLearn would have to write a detector. Stating the platform removes the question entirely.

**Two consequences of removing it, both worth stating rather than discovering.** The failure message at rung 3 now carries the entire load, since nothing infers anything anymore — the requirement below that it be actionable is correspondingly stricter, not softer. And there is one real regression: a course that writes its own Gradescope `run_autograder` instead of using the shipped entrypoint used to work by sniffing and now fails until it exports `CROSSGRADE_PLATFORM`. That failure is immediate and names the variable, which is the right trade, but it belongs in course-facing documentation rather than being left for a first deploy to teach.

**Where discovery starts is its own setting, independent of the adapter root.** `tests_dir` — constructor parameter plus `CROSSGRADE_TESTS_DIR`, the same shape as the root override — names **the directory containing the course's `platforms/` package** (§3 "The course's `platforms/` package"). It was a `unittest` discovery start directory in an earlier revision; discovery is no longer flat, and now proceeds by importing `platforms/__init__.py`, validating the declaration against the resolved platform and against the subdirectories present, and then discovering tests under `common/tests/` and `<platform>/tests/` only. It is deliberately *not* derived from the adapter root, even though PrairieLearn's real layout does place the suite inside it at `/grade/tests` (§2): the root locates the data a platform hands us (submission, `data.json`, results), never where code lives. Deriving one from the other would mean an instructor with three local fixture roots needs three copies of their test suite, one per root, kept in sync by hand — and a stale copy produces a confident all-green local run against code that isn't the code being edited.

**Default is the current working directory, with deployed values set explicitly by the entrypoints** — the PrairieLearn entrypoint passes `/grade/tests`, Gradescope's passes wherever the image placed the source (§3 "Docker packaging"). A root-relative default (`<root>/tests`) was rejected despite matching PL's layout: re-rooting locally would silently relocate discovery into a fixture directory containing no tests, and "0 tests ran" is a confusing way to learn about a configuration rule nobody stated. Making each platform's real path visible in its own entrypoint is both more explicit and easier to correct.

**The current working directory is an input to that one default and nothing else. The harness never reads it for anything else and never changes it.** There is deliberately no `CROSSGRADE_CWD` or equivalent: the only thing cwd feeds is `tests_dir`'s default, `CROSSGRADE_TESTS_DIR` already sets that directly, and a second indirect spelling of the same setting — under a name that doesn't say so — would need a resolution order nobody could guess. Precedence stays the conventional one (§6 item 6): an explicit `tests_dir` flag, if flags exist at all, beats `CROSSGRADE_TESTS_DIR`, which beats the cwd default.

Cwd is therefore set by whatever launches the process — the shell's `pwd` locally (which is why `python -m crossgrade` from a course repo's root just works), the `cwd` field of a debugger launch configuration, or an explicit `cd` in a deployed entrypoint (§3 "Docker packaging"). **The harness must never `chdir`.** Chdir'ing to `student_dir` in particular would be actively harmful: every relative path in an instructor's test (`open("expected.txt")`) would then resolve against student-controlled files, letting a submission shadow the instructor's own expected-output file. `isolation.py` sets cwd per-subprocess instead (§8), which is the correct scope — process-local, not global. For the same reason instructor tests must not call `os.chdir` either: it is process-global and leaks into every test that runs afterward, and `isolation.py`'s `cwd=` parameter covers the legitimate need. Every path the harness exposes to tests is absolute and resolved at attach time (§4 "Filesystem paths a test may use"), so a stray `chdir` cannot invalidate one.

**Resolution failure must produce an actionable error, not a stack trace.** On a developer machine this failure is the *expected* first experience, not an anomaly: an instructor running the harness before configuring a fixture hits rung 3 every time, and a bare `RuntimeError` there reads as a broken harness rather than as missing configuration. The message must state which variables were checked and found unset, and where the documented local setup lives (§3 "Local development workflow"). This is a hard requirement on the message itself, not just on the failure — the failure is correct; only its legibility is in question. It binds harder now that sniffing is gone: an unset variable is the *only* way to reach this failure, so the message is the entire diagnosis rather than one clue among several. The same standard applies to the separate failure `CrossgradeTestCase` raises when a suite is run outside the harness entrypoint entirely (§3 `testcase.py`), and to the two `platforms/` declaration checks above, each of which must name the offending value and the declared set.

**Setting both root overrides at once is an error, not a tiebreak.** The harness has no basis for guessing which one was meant, and picking one silently would produce a full, plausible-looking results.json for the wrong platform — the failure mode hardest to notice. Same for a root override naming a directory that doesn't exist: fail immediately rather than proceeding into an adapter that will fail more confusingly later. (Locating things stays env-configurable; grading *behavior* does not — `grading_typo_check` deliberately rejected env vars for that reason, §7 item 5.)

### Python version

**Python 3.14 or newer.** The floor is a hard requirement, not a preference: PEP 696 type-parameter defaults (`class GradingData[F: GradingFields = GradingFields]`) are load-bearing for §4's typing model — without them a bare, unparameterized mixin silently degrades to `Any` and every typo it was written to catch goes unflagged — and native support arrived in 3.13. The alternative, a `typing_extensions` backport, was rejected: it would be the project's only runtime dependency, in an image whose whole job is to run reliably in someone else's grading container, to avoid a version bump we fully control (we build both images, §3 "Docker packaging"). 3.14 rather than 3.13 because there's no reason to target the older one and PEP 695/696 syntax is settled there. The same floor applies to a course's local development environment, since the harness is imported by their test suite.

Nothing else in the harness depends on 3.14 specifically.

**Third-party runtime dependencies are permitted, and a vetted library is preferred over a hand-rolled equivalent.** This reverses an earlier stdlib-only stance. That stance was never argued for on its own merits — it was generalized from the `typing_extensions` reasoning above, which is a narrow argument (a whole dependency to avoid a version bump we fully control is a bad trade) that says nothing about libraries solving problems we would otherwise have to solve ourselves. Treating it as a blanket rule produced a hand-written diff engine on top of `difflib` where a well-established one already exists, with worst-case behavior nobody had measured (§6 item 3).

The harness's one runtime dependency today is **`diff-match-patch`** (§4 "Diffing student output"). One constraint governs any future addition that the PrairieLearn *element* would need rather than the grading container: a course installs element libraries into its own course directory ([PL docs](https://docs.prairielearn.com/question/runtime/#installing-libraries-in-your-course)), and that path only works for **pure-Python** packages — anything linking a C library cannot be installed there. `diff-match-patch` satisfies this (verified: no native extensions); `ocdiff`, otherwise a strong candidate, does not and was ruled out on that basis. The constraint does not currently bind, because diffs reach the element already computed (§6 item 4) and the element needs no diff library of its own — but it governs the moment anything is asked of the element that the grader hasn't already done.

**How the floor is enforced: `requires-python = ">=3.14"` in `pyproject.toml`, and a pinned base image.** Those are the two paths a course can arrive by, and each is covered by the ordinary mechanism for it — pip refuses the install on an older interpreter, and the deployed containers run whatever Python we built in (§3 "Docker packaging"). A runtime version guard was considered and rejected as redundant with both. It also can't live where it would be needed: the syntax that fails to parse is in the mixin modules, so a guard would have to sit in a deliberately syntax-compatible `__init__.py` and run before importing anything real — machinery to produce a better message in the one uncovered case, a course that vendors the source tree or points a second, older interpreter at an install made for 3.14. If that turns out to happen, the guard is cheap to add then; building it now would be guarding against a deployment shape the project doesn't have.

### Docker packaging

One image with the harness installed; two thin entrypoints (`run_gradescope`, `run_autograder`) both invoking `python -m crossgrade`, differing only in which platform gets selected and which test-discovery directory is passed (§3 `__main__.py` — PrairieLearn's suite lives at `/grade/tests`, Gradescope's wherever the image placed it). A deployment targeting neither platform writes its own thin entrypoint the same way, invoking `python -m crossgrade` with `CROSSGRADE_SUBMISSION_DIR`/`CROSSGRADE_RESULTS_PATH` set (or, if embedding the harness as a library, calling it directly with a `GenericAdapter` it constructs itself).

**Each entrypoint `cd`s to a fixed, neutral, harness-owned directory as its first action**, before invoking `python -m crossgrade`:

```sh
#!/bin/sh
cd /crossgrade || exit 1
export CROSSGRADE_PLATFORM=prairielearn
export CROSSGRADE_TESTS_DIR=/grade/tests
exec python -m crossgrade
```

**The `CROSSGRADE_PLATFORM` line is what replaced path sniffing** (§3 `__main__.py`). It is one line in a file the harness itself writes, which is the whole reason removing inference was cheap.

Nothing deployed reads cwd (§3 `__main__.py` — both entrypoints pass `tests_dir` explicitly), so this line buys one thing: without it, cwd is whatever the platform's invoker happened to leave, plausibly differing between Gradescope and PrairieLearn, and a stray relative path in instructor code could then *accidentally work* on one platform and fail on the other. Pinning both to the same directory makes that failure identical everywhere, which is the only behavior worth having. Neutral is the operative word — not `student_dir` (relative paths would resolve against student-controlled files) and not `tests_dir` (relative paths would silently work deployed and break locally).

The image also runs the harness **as root**, which §8 requires; the unprivileged `student` user exists only for the subprocess the harness spawns.

### Platforms

A **platform** is a deployment target, named by a string. What varies by platform is an adapter (locates the submission, decides where results go), a `ProjectionSet` and emitter (§3 "The output pipeline"), a data model, sections, and tests. **The harness ships the adapter; the course supplies the rest, in `platforms/<name>/`** (§3 "The course's `platforms/` package").

*Every one of these was called a **profile** in earlier revisions, and that word is gone from the spec entirely. A profile meant a harness-owned bundle of all five things, which stopped being true once the course's own `platforms/` directory supplied four of them — leaving two words for one concept, and a table that no longer described anything that existed. The environment variable renamed with it: `CROSSGRADE_PROFILE` is now `CROSSGRADE_PLATFORM`.*

The harness ships three platform names as string constants, `GRADESCOPE`, `PRAIRIELEARN` and `GENERIC`, each with an adapter behind it:

| Platform | Adapter | Shipped `ProjectionSet` + emitter (a default) | Default data model |
|---|---|---|---|
| `gradescope` | `adapters/gradescope.py` (fixed paths, §2) | `targets/gradescope.py` — `gradescope_standard(max_points=...)`, JSON | `GradescopeSubmissionData` |
| `prairielearn` | `adapters/prairielearn.py` (fixed paths, §2) | `targets/prairielearn.py` — `prairielearn_standard()`, JSON; the §6 item 4 ladder is the separate opt-in `PLCodingAssignmentEmitter` | `RequiredSubmissionFields` |
| `generic` | `adapters/generic.py` (`GenericAdapter`, configured) | `targets/generic.py` — direct reflection, JSON | `RequiredSubmissionFields` (`message` only — a course defines its own) |

**A course may declare platforms beyond these three**, in `platforms/__init__.py`, and nothing in the harness closes the set. What such a platform resolves an *adapter* to is not yet settled — §6 item 19.

**Per-platform chains are selected, not branched into.** A course writes one chain per platform it targets, in that platform's `projections.py`, and the harness runs the one belonging to the resolved platform. The alternative — one chain for all platforms with the platform tested inside it — was rejected: a chain that branches to different platform models has a *union* output type, and `Transform[A, B]` composition stops being exactly checkable at precisely the point the branch appears (§7 item 22). Per-platform chains keep each one exactly typed against its own emitter, and the shared prefix is still written once, in `common/projections.py`, and imported. Selection is the platform-default mechanism the harness already had; the course is overriding the same slot.

**What is fixed and what is not, restated for the pipeline.** Gradescope's and PrairieLearn's *adapters* and *platform models* are fixed: paths, mandated field names, and mandated shapes come from the actual platform (§2), not from harness convenience. The shipped `ProjectionSet`s are **defaults, not fixtures** — a course is expected to supply its own the moment it has a data model of its own, and swapping one shipped transform for a course-written one is the ordinary case, not a customization escape hatch.

### Local development workflow

Two tiers, deliberately: a fast, Docker-free loop for iterating on a test suite, and a container run for verifying platform integration before deploying. They answer different questions and neither substitutes for the other.

**Both tiers run the real platform.** Using the generic platform for local runs was considered and rejected: a platform bundles three things, not one, so a Gradescope-targeted suite run under the generic platform gets the reflection chain and the bare `RequiredSubmissionFields` instead of Gradescope's `ProjectionSet` and `GradescopeSubmissionData` — exercising an output shape the deployed run will never produce. Nothing about PL's reduction ladder, the total clamp, the `denominate()` step, or Gradescope's `tags`/`visibility` would be covered, and a PL suite calling `self.data` has no `data.json` location under `GenericAdapter` at all. Local passes, deployed fails, no error anywhere. The root parameter on each platform adapter (§3 `adapters/`) instead moves *only* where the tree is rooted, leaving adapter, projections, emitter, and default data model exactly as deployed.

**The `crossgrade local` command shown below is illustrative, not settled** — whether the workflow needs a dedicated CLI at all, and if so what its surface looks like, is §6 item 6. What *is* settled is the set of capabilities it stands for: scaffolding a working tree from a fixture, keeping that tree inspectable, disabling the top-level catch, and disabling stdout capture. Those are needed however they end up being invoked — a CLI, flags on `python -m crossgrade`, environment variables, or nothing beyond what the adapters already expose. Read the syntax below as naming the capability, not fixing the spelling.

**A fixture is a complete root tree**, maintained by the instructor in their course repo, copied to a working directory per run (copied, never run in place — the same rule §8 applies to submissions, and it keeps student code from writing back into the fixture). `harness local --platform prairielearn --root fixtures/pl/off_by_one` copies the tree, creates `results/`, resolves the real platform against it, runs, and reports where the results and working directory landed.

For PrairieLearn the instructor supplies `data/data.json` and `serverFilesCourse/` themselves — both are assignment- and course-specific, with no generic form the harness could scaffold. **Scenarios are therefore separate root directories, not a submission swapped into a shared one.** This is not merely convention: on PrairieLearn the submission is not always a directory. File-editor and file-upload questions put the student's work in `<root>/student/`, but input-element questions deliver it as `submitted_answers` *inside `data.json`* — so "swap in a different submission" can mean editing a field in the same file the instructor supplies. A uniform submission-overlay model would fit only Gradescope.

Gradescope, where submissions genuinely are always just files (§2), gets one convenience on top: `--submission <dir>` overlays files into `<root>/submission`, and with no `--root` the CLI synthesizes a bare one. The common case is `harness local --platform gradescope --submission fixtures/correct` and nothing else.

**Debugging in an IDE — one workflow: a launch configuration.** The instructor commits a debug configuration that runs the harness against a chosen fixture, with `justMyCode: false` so harness code is steppable (without it, stepping into the harness is impossible whenever it's installed as a package rather than vendored). Breakpoints in test methods work normally: the test files are discovered from the instructor's own repo and never copied anywhere, so the file the debugger stops in is the file being edited. The run goes all the way through serialization, so the same session that hits a breakpoint also produces the results.json.

**Editor test-explorer integration is deliberately not supported.** Gutter icons and "Debug Test" invoke `python -m unittest <test_id>` directly, which resolves no platform and attaches no `self.submission` (§3 `testcase.py`). Supporting it would have required making platform resolution lazy and making result collection runner-independent — two mechanisms existing solely to enable per-test debugging, which a launch configuration already covers. The cost of dropping it is real but narrow: F5 runs the whole suite rather than one test. `CrossgradeTestCase` fails with a clear, actionable message when invoked this way, so an instructor who clicks a gutter icon out of habit learns why rather than debugging an `AttributeError`.

**Switching scenarios** means pointing the launch configuration at a different fixture — a second configuration, or an edit to the existing one's arguments. One scenario at a time is accepted as the working model; debugging is a one-scenario activity in practice, and no per-run scenario-selection mechanism is warranted.

**Escape hatches the debugger needs**, all local-only:

- `--no-catch`/`CROSSGRADE_DEBUG=1` disables the top-level try/except (§3 `runner.py`), so a harness or instructor-code bug reaches the debugger instead of being folded into `gradable=false`.
- Whatever stdout capture feeds a test's captured output must be disableable, and is off by default under `--no-catch` — otherwise `print()` debugging silently vanishes into a results field.
- `--keep-root <path>` uses a stable, inspectable directory instead of a temp one, so the working tree survives the run. It preserves the tree *after* a run, not *across* the next one: every run wipes and recreates the working copy of the submission before copying anything into it (§8), so an instructor who inspects a kept tree and then re-runs will find that state gone. Correct — a run must start clean — but it should be learned from the docs rather than from confusion. Pinning the tree is also what makes local output reproducible (§3 `targets/`).

**Debugging what the harness cannot step into.** Submissions are frequently not Python — a program to compile and invoke, not a module to import — and stepping into student code is explicitly a non-goal; only instructor and harness code need to be debuggable. What replaces the debugger there is captured evidence: `crossgrade/isolation.py` (§8) retains argv, working directory, environment, exit code, timeout status, and complete stdout/stderr, and its failure output includes a copy-pasteable command line reproducing the invocation against the kept root. Combined with `--keep-root`, local mode's real deliverable for these assignments is an inspectable working directory plus a command the instructor can rerun by hand — not results.json.

**Tier two: the container check.** Requires no harness feature — `docker run -v ./fixtures/correct:/autograder/submission -v ./out:/autograder/results <image> /autograder/run_autograder`, and the `-v ./fixtures/pl/correct:/grade` equivalent (Gradescope's own documented local-testing approach). It stays mandatory before deploying, because of what tier one structurally cannot cover:

- **Isolation is not exercised locally.** There is no unprivileged `student` user on a developer's machine, so `crossgrade/isolation.py` runs the same command with the same capture and no privilege drop. A local pass never substantiates the security boundary — permissions, ownership, and traversal are only ever verified in the container, and then only for assignments whose tests route student execution through the utility at all (§8 — isolation is offered, not enforced).
- **A hand-written `data.json` is a snapshot of one `generate()` variant.** For a randomized PrairieLearn question, a local pass says nothing about the other variants; covering them means one fixture root per variant. This is the most likely "passes locally, fails deployed" path on PL, and it is the instructor's to cover.

Author-facing documentation must state both plainly, rather than leaving tier two's necessity implied.

**Documentation deliverable: a debugging setup guide.** None of the above is discoverable — an instructor cannot guess that a root override doubles as platform selection, that `justMyCode: false` is what makes harness code steppable, or that clicking a gutter icon is unsupported by design rather than broken. The docs must carry a concrete, copy-pasteable setup covering: a working launch configuration per platform (the root override, the tests directory, `justMyCode: false`), the escape hatches and when to reach for each, the fixture-tree layout each platform expects — including that PrairieLearn's `data/data.json` and `serverFilesCourse/` are the instructor's to supply — and an explicit note that editor test-explorer integration will not work and why. Shipping this as a working example directory in a course template repo is preferable to prose, since the whole thing is a handful of small files and prose invites transcription errors. Both error messages named in §3 `__main__.py` should point here.

**Documentation deliverable: an emphasized callout that every file and directory access goes through the supplied path attributes.** This is the single rule most likely to be broken by an instructor working from the platform's own documentation, and it needs to be prominent rather than buried in a reference table. It must state, in this order:

- **Use `self.student_dir`, `self.server_files_course_dir` (PrairieLearn only), and `Path(__file__).parent` — never a literal `/grade/...` or `/autograder/...`, and never a path relative to the current working directory.**
- **Why a hardcoded platform path is wrong twice over.** It breaks every local run, because the root moves (§3 `adapters/`). And even deployed it reads the *pristine* submission the platform mounted, not the working copy the student's program actually ran in (§8) — so a test asserting on generated output finds a file that isn't there, or a stale one from before the program ran. The first failure is loud; the second is silent, which is why it leads.
- **Why cwd is not a path.** The harness never `chdir`s and deliberately defines no working directory (§3 `__main__.py`); a relative `open()` resolves against whatever launched the process, which differs between a shell, a launch configuration, and a container.
- **`Path(__file__).parent`, not the discovery directory, for an instructor's own data files** — expected output, reference fixtures. The discovery root is not necessarily the directory containing the module asking for the file, so it breaks as soon as a suite grows subdirectories, and it breaks silently. `__file__` is always correct here, and unusually reliable in this harness specifically: test files are discovered from the instructor's own repo and never copied anywhere (§3 "Debugging in an IDE"), so it points at the real, edited file both locally and deployed.
- **Which attributes are platform-specific.** `server_files_course_dir` and `data` exist only on `PrairieLearnPlatformData`, `submission_history` only on `GradescopePlatformData` — on the mixins themselves, so a course reaches them by mixing the one line in, with or without the rest of that platform's bundle (§4 "The four axes of a `TestCase`"). The harness ships no name-prefix convention marking these (§4 "Filesystem paths a test may use" — the base class and the type checker already carry it), so this list is where that information lives, and it must be complete.

## 4. State model: decorators as defaults, `self.grading` for dynamic overrides

Every value that can be set via a decorator can also be set — or overridden — dynamically from inside the test body. There is exactly one mechanism for this, not a per-attribute injected callback (rejected: gradescope-utils' `set_score`/`set_leaderboard_value` injected-kwarg pattern is verbose and, worse, hard-codes the set of attributes that can ever be dynamic — a problem specifically for PrairieLearn, where our own future rendering element may want to consume arbitrary custom fields the harness has no predefined name for).

### `field(name)`: the per-test decorator factory

Every method-level decorator — ours and any a course author defines — is produced by a single factory, `field(name)`, rather than hand-written per field. `field(name)` returns a decorator that takes one value and seeds that test's `self.grading` with it:

```python
def field(name):
    def decorator(value):
        def wrap(method):
            _seed_grading_field(method, name, value)
            return method
        return wrap
    return decorator
```

`_seed_grading_field` is the one place that knows about the dot/bracket split below: it sets an attribute (`self.grading.<name> = value`) if `name` is one of the harness's own core fields, or a dict item (`self.grading[name] = value`) otherwise. Decorator authors never see this distinction — `field("weight")` and `field("tags")` are built identically; only what `self.grading` does with the seeded value at test time differs, and only because of which field it is.

*(Earlier revisions of this design had `field()` also apply to classes, to declare shared `self.submission` fields the same way. That's retired — `self.submission` is now defined by a dataclass, not by decorators; see "`self.grading` vs `self.submission`" below.)*

### Harness-level fields vs. field decorators

An earlier revision of this design took `gradescope-utils`' entire decorator vocabulary (`weight`, `number`, `tags`, `visibility`, `hide_errors`, `name`, `output`, `status`) and promoted all of it to harness level, on the assumption that a decorator worth having in `gradescope-utils` was worth having in the harness's own core. That doesn't hold up: most of those decorators exist purely to set a key in Gradescope's own results.json — the harness attaches no behavior to them at all — so promoting them to core baked in Gradescope's specific vocabulary as if it were universal, exactly the platform bias the rest of this design otherwise avoids (§2 "Asymmetry this creates").

The dividing line: **does `collector.py` itself compute or act on this field, independent of platform, or does it exist purely to be copied into one platform's wire format?** Fields with real, platform-independent behavior are harness-level. Everything else is a field decorator, or a plain declared field with no decorator at all — course-defined, or shipped by whichever platform's convenience model actually needs it (see "`self.grading` vs `self.submission`" below and §3 `targets/`).

**Harness-level fields** — a fixed, small set, accessed via ordinary attribute (dot) notation on `self.grading`, exactly like `self.submission`'s fields, and for the same reason: this is the harness's own vocabulary, known and typed up front, not open-ended:

| Field | Built-in decorator | Notes |
|---|---|---|
| `weight` | `@weight(f)` | the share of its enclosing scope (its section, or the submission) this test is worth, as a `0.0`–`1.0` fraction; the input to the weighted sum (see "What a test is worth" and "Totalling the score"). Left undeclared, a test takes an equal share of whatever its scope has left over — the reason this field, unlike the others here, has a *resolution pass* behind it and not just a default. **The one harness-level field that is read-only at test time** (see below) |
| `display_order` | `@display_order(float)` | controls where this test appears in `tests[]`; harness-invented, not from `gradescope-utils` at all — see "Test display order" below |
| `name` | `@name(str)` | display name shown to students; defaults to the test method's name (e.g. `test_addition_1`) if never set |
| `diff` | *(none)* | a `DiffRequest` (§4 "Diffing student output"), or absent. Dynamic-only: the values it carries are produced by running the submission, so there is nothing a decorator could supply at class-definition time |
| `status` | `@status(val)` | overrides the actual pass/fail/error outcome `collector.py` computed from running the test — an escape hatch we'd rather ship unused than have someone need and not find |
| `score` | *(none)* | **the fraction of its own weight this test earned**, and a value outside `[0.0, 1.0]` is an error — not an absolute quantity. Defaults to `1.0` on pass / `0.0` on fail if never set. Dynamic-only — `self.grading.score = 0.5` gives half credit on a 20%-weighted test and on a 3%-weighted one alike, so a test body never has to know its own weight and changing a test's `@weight` never requires touching its body |

Two more values reach `TestCaseResult` without being settable fields at all: **`section`**, resolved at discovery by `weighting.py` (§3), and **`failure`**, the structured record of *why* a test failed — exception type, assertion message, traceback — built by `collector.py` from what `unittest` reports. Both are recorded, neither is a `field()`.

`name`, `score`, and `display_order` share a pattern: each has a harness-computed default that applies only if the field is never set (statically or dynamically); setting it, at any point — including mid-test — always wins. See "Test display order" below for `display_order`'s default specifically.

**Not harness-level — retired, or moved to a platform:**
- **`output`** — retired as a harness-level field, and replaced at this scope by `diff` (structured, above) and the `failure` record. It failed the dividing line twice over. It named a *Gradescope* field — the harness attached no platform-independent behavior to it — and it had no format contract at all, so nothing could be said about whether a given value was plain text, HTML, Markdown, or ANSI, and no consumer could render it correctly without guessing. Every platform that wants such a field wants it in a different shape, which is the signature of something that belongs to a platform rather than the core. **Gradescope keeps `output` at both scopes as a Gradescope-specific model field** — its schema mandates them (§2) — composed by `to_gradescope()` from the failure record, the rendered diff, and the invocation record (§3 `targets/`).
- **`message`** — retired at the per-test scope, and the submission-level one kept. Both were once justified as "a short, plain-text note to the student," and the per-test one is too generic to earn a place in the harness's own vocabulary: it has a format contract but no *purpose* contract, so it could mean a hint, a rationale, a reminder, or a link, with nothing to distinguish them. It was originally defended as the field carrying failure text; once the structured `failure` record exists and the diff is its own field, what remains is a blank slate. A course that wants a per-test note declares one on its own data model, named for what it actually means there, and maps it in its own chains. **The submission-level `message` stays** on a different footing (§3 `submission.py`): it has a named job in the harness's own machinery — §5's ungradable path must tell the student to contact the instructor, and that sentence needs a platform-independent home. Keep the text field the harness itself writes; drop the one that exists only for courses to fill however they like.
- **`hide_errors`** — retired outright. It replaced a test's failure output with a fixed message, and the case it existed for barely arises in this harness: §8's model is that the instructor's test stays in the harness process and treats the student program as an **external command**, so student code does not raise in-process at all — a crash arrives as a non-zero exit code and stderr, which the test asserts on like any other output. There is no traceback for it to suppress. An instructor who does import student code, and wants a crash hidden, catches the exception and says so explicitly, which is clearer than a decorator that hides output at a distance. It is also poor feedback: "your code crashed," with no detail, gives a student nothing to act on. The one thing it was genuinely good for — an assertion message that leaks the expected answer — is already covered by the stdlib: `assertEqual(a, b, msg=...)` with `longMessage = False` replaces the generated text entirely.
- **`number`** — retired outright, not kept even as a Gradescope-specific field. It only ever did two things: supply a display label, and (if set) act as Gradescope's sort key — both already fully covered by `display_order`, the harness's own answer to ordering in the first place (see "Test display order" below, which used to document a footgun from the two overlapping). A course loses the ability to set a custom `"1.2"`-style label distinct from a test's `name`; Gradescope falls back to numbering by array position, which it already does whenever `number` is absent.
- **`tags`, `visibility`** — not harness-level, but **Gradescope-level, with the full treatment**: declared as plain fields on Gradescope's own schemas *and* given `field()`-produced decorators the platform ships. They're Gradescope-specific, so they don't belong on the platform-neutral core, but within Gradescope they're ordinary fields and get exactly what an ordinary field gets. See "Platform-shipped fields get decorators too" below.

    *(This reverses an earlier decision that demoted them to declaration-only, no decorator. The reasoning then was that they'd get the "no presupposed shape, just assign it" treatment `leaderboard` gets — but that treatment exists for compound values whose shape the harness can't presuppose, which these aren't: `tags` is a list of strings and `visibility` is one of a fixed set of strings, both perfectly well-shaped. Declaration-only was solving a problem they don't have, at the cost of making a platform's own fields second-class next to the core's.)*

    PrairieLearn gets neither yet; whether it wants its own `visibility` is deferred to the not-yet-started `pl-question-element` design (§6 item 1).

**`self.grading`**: a per-test object (`Grading[F]`), lazily attached to every test instance by the `CrossgradeTestCase` base class, fresh per test — a hybrid: the harness-level fields above via attribute access (`self.grading.score = 7`), everything else via bracket access (`self.grading["tags"] = [...]`), on the same object. The bracket side stays freeform **at runtime**: any key is settable with no declaration, so a test can attach arbitrary custom data (e.g. `self.grading["debug_snapshot"] = {...}`) that gets carried through the internal result model for our future PL rendering element to read. Declaring `F` narrows what a *type checker* accepts, never what the harness stores — see "Four ways to spell a class's vocabulary" below, which sets out the two layers side by side. Gradescope's chain just ignores bracket-side keys no transform maps, since its platform model is fixed. (See "Typed access via `Grading[F]`" below for how the bracket side stays typo-checkable despite being freeform; the dot side needs no such backstop — same reasoning as `self.submission`'s attribute access, below.)

**Resolution rule**: at test start, `CrossgradeTestCase` seeds `self.grading` from whatever decorators are present on the running test method (e.g. `@weight(0.2)` → `self.grading.weight = 0.2`). The test body may reassign any field, including ones a decorator already set. Because this is just assignment (attribute or item, depending on the field), "last write wins" falls out for free — whatever `self.grading` holds when the test finishes is what `collector.py` records. No separate merge step or precedence logic to get wrong. This applies uniformly to `Omit` too (see "Omitting a field" below) — assigning `Omit` after a decorator-supplied default wins and removes the field, exactly like assigning any other value wins and replaces it. "Last write wins" assumes the test body runs once per test call — see §7 item 6 for the caveat when a `@given`-decorated (Hypothesis) test body runs many times per call instead.

### Platform-shipped fields get decorators too

A field being platform-specific rather than harness-level says *where it's declared*, not *how good the ergonomics are*. Every field a platform ships gets both representations, exactly as the harness-level fields do:

- a **declared key** on the platform's `GradingFields` extension, so it's statically checked and covered by the runtime typo backstop, and
- a **`field()`-produced decorator**, exported by the platform, so the common case — a static value known when the test is written — is a decorator on the method rather than an assignment in the body.

```python
# targets/gradescope.py — declaration and decorator, side by side
class GradescopeGradingFields(GradingFields, total=False):
    tags: list[str]
    visibility: str

tags: FieldDecorator[list[str]] = field("tags", GradescopeGradingFields)
visibility: FieldDecorator[str] = field("visibility", GradescopeGradingFields)
```

Both halves of each decorator line are deliberate and are covered under "Keeping the two representations honest" below: the second argument to `field()` names the schema the key must exist in, checked at import; the `FieldDecorator[V]` annotation supplies the value type, which `field()` cannot derive on its own.

```python
from crossgrade.targets.gradescope import tags, visibility

class TestArithmetic(HW3TestCase, GradingData[ArithmeticFields]):

    @weight(0.05)
    @tags(["arithmetic", "easy"])          # static: known when written
    @visibility("after_due_date")
    def test_addition(self):
        self.assertEqual(2 + 2, 4)

    @weight(0.10)
    @tags(["arithmetic", "hard"])
    def test_division(self):
        if self.submission_history.get("previous_submissions"):
            self.grading["tags"] = ["arithmetic", "hard", "retry"]   # dynamic wins
        self.assertEqual(long_division(97, 5), (19, 2))
```

The two are the same mechanism at different times, not two ways of doing the same thing: the decorator supplies the value at class-definition time, assignment overrides it during the test, and "last write wins" resolves them with no extra rules (see "Resolution rule" above). `field()` routes to bracket assignment for these, since they're bracket-side keys — that routing is `field()`'s existing job (§3 `decorators.py`), and nothing about it is platform-aware.

**What this costs, stated plainly.** Every platform-shipped bracket-side field now exists twice — once as a `TypedDict` key, once as a module-level `field()` instance — and the two can drift. The harness-level fields already had this problem; shipping platform decorators widens it from one list to one per platform. The next section is how that's contained.

### Four ways to spell a class's vocabulary, three meanings

Putting the default together with the opt-out, every spelling a course can write resolves to one of three behaviors — and the harness never has to guess which was meant:

| What the class writes | `F` resolves to | Undeclared keys, *statically* | Undeclared keys, *at runtime* |
|---|---|---|---|
| omits `GradingData` | `GradingFields` (empty) | all rejected | accepted; near-misses warn against an empty set |
| `GradingData` (bare) | `GradingFields`, via the default | all rejected | same |
| `GradingData[Any]` | `Any` | all accepted | accepted; backstop **disabled** |
| `GradingData[MyFields]` | `MyFields` | rejected unless declared on `MyFields` | accepted; near-misses warn against `MyFields` |

**The last two columns differ on purpose, and that is the whole model.** A `TypedDict` is a static construct: nothing about it reaches runtime, and `Grading.__setitem__` never consults it for membership. So an undeclared key is a type-checker error and a perfectly ordinary runtime assignment, in every row. This is not an inconsistency to be repaired — it is two layers doing two different jobs. The type checker enforces the vocabulary a class *declared*, at development time, where being strict costs a squiggle and catches typos. The runtime stays permissive so `self.grading["debug_snapshot"] = {...}` works — arbitrary per-test data carried through the internal result model for our PL element to read (see `self.grading` above), which is the one thing the bracket side offers that `self.submission`'s declare-before-use model deliberately does not. Closing the runtime side would delete that capability to buy strictness a type checker already provides.

Read the "freeform" language elsewhere in §4 with that split in mind: the bracket side is freeform **at runtime, always**. Declaring `F` narrows what a type checker will accept, not what the harness will store.

**`GradingData[Any]` is a supported choice, not a mistake to warn about.** A course that wants a genuinely freeform bracket side — no declarations, no checking, and no "did you mean" noise — says so by writing `Any`, and the harness honors it silently. This is the same distinction §7 item 1 draws between `Omit` and `None`, and §4 "Test display order" draws between `class_display_order = None` and `= 0.0`: *unspecified* and *explicitly opted out* are different states, and collapsing them is what makes a design guess at intent. Here the two are mechanically distinguishable — `types.get_original_bases()` yields `()` for a bare mention and `(Any,)` for the opt-out — so honoring the difference costs nothing.

**The runtime backstop must treat `Any` as a third case, not fall back.** Reflection resolving `F` (§4 "Runtime backstop") has three outcomes: a concrete `TypedDict` → check against its keys; absent or bare → read the type parameter's declared default (`__type_params__[0].__default__`) rather than hardcoding `GradingFields`, so the static and runtime answers come from one source and can't drift; `Any` → **disable the check for that class entirely**. Falling back to `GradingFields` on `Any` would make the opt-out work statically and silently fail at runtime, warning on every key the course deliberately chose not to declare — the exact failure the opt-out exists to prevent.

**Enforcing the declared vocabulary at runtime was considered and rejected.** Making `Grading.__setitem__` reject undeclared keys is a small change and a large one: it would remove the ad-hoc-data capability above, and it would invert the reasoning behind the runtime backstop's `"warn"` default (§4 "Runtime backstop"), which is a warning precisely because it is an edit-distance heuristic with false-positive risk — a membership check has no false positives and would naturally be an error, i.e. a different feature wearing the same name. The typo it would catch is already covered twice for the common case: a type checker rejects `self.grading["tagz"]`, and the backstop warns on it as a near-miss.

**The residual, recorded rather than fixed.** A course running no type checker, setting a key that resembles nothing declared, gets no signal at all — and a chain silently drops bracket keys no transform maps, so that data is simply lost from `results.json`. This is the accepted cost of a freeform runtime. If it proves to bite, the cheaper answer than enforcement is a **diagnostic**: the harness already knows every key a test set and every key `F` declared, so it could report the leftovers once at the end of a run. That catches the silent-drop case exactly — including the non-near-miss typos the backstop can't see — without taking freeform away from the courses using it deliberately. Not built now; named here so the fallback isn't re-derived as "make it strict."

**No import-time completeness check is needed, and none ships.** An earlier proposal had `CrossgradeTestCase.__init_subclass__` error on an unparameterized axis. The default makes it redundant: the case it targeted (bare mention silently becoming `Any`) no longer happens, and the case it would have caught by accident (omitting the mixin) is a legitimate choice that was never silent — an omitted `GradingData` already flags every bracket key. The only mechanism `__init_subclass__` carries is the misplaced-config check (§4 "Run-scoped behavior config").

### Keeping the two representations honest

The two drift directions are not equally bad, and only one of them warrants a mechanism:

- **A decorator with no matching key is actively broken** — the runtime backstop flags every legitimate use as an unknown name, and `self.grading["tags"]` is a type error. This one is enforced.
- **A key with no decorator is harmless** — the field still works, you assign it instead. This is *not* an error, and must not be: a course's own custom keys are explicitly allowed to have no decorator (see above), so a check in this direction would fire on correct code.

**Enforcement is at the declaration site, not by generation.** `field()` takes the schema the key must belong to and validates the name against it at import time:

```python
field("tagz", GradescopeGradingFields)
# TypeError: field('tagz', GradescopeGradingFields): GradescopeGradingFields
#            declares no key 'tagz'. Known: ['tags', 'visibility']
```

Inherited keys resolve, so a course extending a platform's vocabulary can mint decorators for platform-shipped and course-custom keys against the one schema. The argument is optional — `field("debug_snapshot")` stays legal and unchecked, which the bracket side's freeform guarantee requires (see `self.grading` above).

**Generating one representation from the other was considered and rejected.** Generating the decorators from the `TypedDict` would make them dynamically created module attributes, invisible to a type checker: `from crossgrade.targets.gradescope import tags` would not statically resolve, so no autocomplete, no go-to-definition, no signature. That destroys the reason the decorators exist. Generating the `TypedDict` from the decorators is worse — a computed `TypedDict` is opaque to type checkers too, and that `TypedDict` is what makes bracket-side keys checkable at all. Both directions trade the benefit for the mitigation. Hand-written and validated beats generated and invisible.

**The value type is annotated by hand, because it cannot be derived.** At runtime `GradescopeGradingFields.__annotations__["tags"]` is `list[str]`, but the type system has no `TypedDict` key-indexing operator, so a generic `field()` signature cannot propagate a key's value type to its decorator. The declaration site supplies it through a `Protocol`:

```python
class FieldDecorator[V](Protocol):
    """A decorator factory bound to one field, accepting that field's value type."""
    def __call__[M](self, value: V, /) -> Callable[[M], M]: ...
```

**The harness's own core decorators carry the same annotation**, so a platform author is copying an established pattern rather than inventing one, and so no shipped decorator is `Any` while the docs tell everyone else to annotate:

```python
# crossgrade/decorators.py — no schema argument: these are dot-side fields,
# not bracket keys, so there is no TypedDict for a name to be checked against.
weight:        FieldDecorator[float] = field("weight")
display_order: FieldDecorator[float] = field("display_order")
name:          FieldDecorator[str]   = field("name")
status:        FieldDecorator[str]   = field("status")
```

This keeps the duplicated type **adjacent to what it duplicates** — `list[str]` appears twice, a few lines apart, in one visual block — which is the actual mitigation for the remaining drift: a reader sees a mismatch. `@overload`s on `field()` keyed by `Literal["tags"]` were considered and rejected: they would put every platform's vocabulary in the platform-neutral `decorators.py` (§3), make it impossible for two platforms to share a field name with different types (Gradescope's `visibility` versus a future PrairieLearn one — first match wins, the other silently mistyped), do nothing for course-custom fields, and move the duplicate from four lines away to another package.

**Omitting the annotation degrades to `Any`, and that is accepted.** `tags = field("tags", GradescopeGradingFields)` is legal and silently unchecked in its value type. The name check still fires; only the value type is lost. This is a deliberate floor rather than an oversight — the annotation is worth adding, nothing breaks without it, and no mechanism is spent forcing it.

**None of this is enforced at grading time.** All of it is static, except the import-time name check. `@tags("arithmetic")` — a bare string where `list[str]` is declared — runs fine on Gradescope and produces a wrong `tags` value in `results.json`. The value-type annotation helps a course that runs a type checker locally and does nothing in the container, which is the same bargain the rest of the static-typing work makes (§4 "Typed access via `Grading[F]`").

**A course's own fields are not covered by this.** The bracket side stays freeform — a course can set any key with no declaration and no decorator (see `self.grading` above). Courses that want decorator sugar for their own fields mint it the same way platforms do, with `field()`; the harness doesn't require it, and nothing breaks without it.

**`visibility` at two scopes.** Gradescope's schema has `visibility` per-test *and* at the top level (§2). The decorator is per-test only, because `field()` is method-scope by construction (§3 `decorators.py`) and the submission-level object isn't a per-test thing at all. Top-level stays `self.submission.visibility = "hidden"` — ordinary attribute assignment on a dataclass, which is how every submission-level field is set. Same name, two scopes, two mechanisms; that asymmetry comes from Gradescope's schema, not from this decision.

### Typed access via `Grading[F]`

The bracket side of `self.grading` is checked statically through a `TypedDict`, rather than by hand-writing per-field decorators for a type checker to understand:

```python
class GradingFields(TypedDict, total=False):
    pass   # empty at the harness core — the harness-level fields above are
           # attributes, not TypedDict keys; this is purely the extension
           # point for platform- and course-defined bracket-side fields
```

Gradescope's platform extends it for its own plain fields (see "Harness-level fields vs. field decorators" above):

```python
class GradescopeGradingFields(GradingFields, total=False):
    tags: list[str]
    visibility: str
```

`F` reaches a `TestCase` through its own generic mixin, `GradingData[F]` — not as a type parameter on `CrossgradeTestCase`, which is non-generic (see "The four axes of a `TestCase`" below for why every parameter lives on a mixin):

```python
class GradingData[F: GradingFields = GradingFields]:
    grading: Grading[F]   # declaration only — no value assigned here
```

The **default matters as much as the bound**. Without it, `class TestFoo(HW3TestCase, GradingData)` — the mixin named but never parameterized — makes `F` implicitly `Any`, which accepts every bracket key including typos: the mistake is invisible precisely where the mixin was written *in order to* get checking. With the default, a bare mention means `GradingData[GradingFields]`, the empty vocabulary, so every bracket key is flagged. Naming the mixin without parameterizing it and omitting it entirely now mean the same thing, which is what they should always have meant.

`F` is bound to `GradingFields` (or a platform's extension of it, e.g. `GradescopeGradingFields`), and `self.grading`'s bracket side is typed as `Grading[F]`. A `TestCase` that never mixes `GradingData` in still gets a working `self.grading` at runtime — the object is built by `CrossgradeTestCase`, not by the mixin — but a type checker sees only the bare `GradingFields` vocabulary for its bracket side, which is empty. The mixin is what buys the static checking; it is not what makes the feature work.

A course author adding fields for their own PL rendering element extends whichever `F` their platform already gives them, by inheritance, rather than minting a differently-shaped mechanism:

```python
class MyFields(GradescopeGradingFields, total=False):
    partial_reason: str
    difficulty: int

class MyTests(GradingData[MyFields], CrossgradeTestCase):
    def test_foo(self):
        self.grading["partial_reason"] = "sign error"  # checked: key + value type
        self.grading["typo_field"] = 1                   # flagged: unknown key
        self.grading.score = 7                           # dot side: ordinary attribute, unaffected by F
```

Because `MyFields` inherits `GradescopeGradingFields` inherits `GradingFields`, every bracket-side key — platform-shipped or course-custom — lives in one merged namespace, statically checked the same way regardless of which category a key belongs to, with no separate accessor or naming convention for "custom" fields. This is what lets an IDE built on mypy/pyright flag a typo — including autocompleting valid keys — while typing, which was the original goal. It says nothing about the dot side, which is ordinary attribute access on a fixed set of fields every `Grading[F]` has regardless of `F` — checked exactly the way `self.submission`'s attributes are (see "Access is by attribute, not bracket" below).

*(Implementation note: `GradingFields` and its platform extensions must mirror the module-level `field()` instances one-for-one, since every shipped field now has both — two representations of the same vocabulary, kept honest by `field()`'s import-time name check and by being written adjacent to each other rather than by generation. See "Keeping the two representations honest" above.)*

**Runtime backstop.** Static checking only helps when a type checker is actually running. As a fallback, the harness also validates bracket-side keys at runtime: on `self.grading[key] = value` (or read), if `key` isn't a recognized name in the test's `F` but is a close match to one (e.g. via `difflib.get_close_matches`), it's flagged. **Default: a warning, not an error** — this check is a heuristic (edit-distance), not the deterministic, no-false-positives check `self.submission`'s declare-before-use uses (§"`self.grading` vs `self.submission`" below), so it carries real false-positive risk — a legitimate, intentionally-similar custom key could get flagged. Erroring by default on a heuristic would be a worse failure mode than the typo it's meant to catch, and would undercut the reason the bracket side is freeform in the first place. The check is configurable per course to escalate to a hard error, or to be turned off entirely, via `grading_typo_check` on `CrossgradePolicy` ("Run-scoped behavior config" below) — not an env var (Gradescope has no way to inject one without rebuilding the image, and it would sit far from the code it governs), and not a `field()`-style decorator (this is harness behavior, not data that ends up in the graded output, so dressing it up as a field-declaration decorator would blur that distinction):

```python
class HW3Policy(CrossgradePolicy):
    grading_typo_check = "error"
```

The dot side needs no such backstop: `self.grading.stlye_bonus` is an `AttributeError`, deterministic, the same as any misspelled attribute on any other object.

Typing `grading_typo_check` as `Literal["warn", "error", "off"]` rather than a bare `str` means a typo in the *value* (`"eror"`) is itself IDE-flagged, the same way field typos are. Ordinary attribute inheritance/override handles the "set once, override per suite if needed" case, no new mechanism required — see §6 for open questions about where this and future config options should live longer-term.

To avoid maintaining a second, separately-tracked list of "known field names," the runtime check's known-name set is read directly off `F` via reflection — walk the `TestCase`'s MRO for the `GradingData[...]` entry, then `types.get_original_bases(...)` → `typing.get_args(...)` → `F.__required_keys__ | F.__optional_keys__`, falling back to `F`'s declared type-parameter default when `GradingData` is absent or unparameterized, and disabling the check outright when the argument is `Any` (§4 "Four ways to spell a class's vocabulary") — rather than hand-maintained — `GradingFields`/`F` is the single source of truth for both the static and the dynamic check, for the bracket side only.

### Compound values: no presupposed shape

A field doesn't have to be a scalar. Since the end product is JSON, a compound field is just whatever JSON-shaped value gets assigned — the harness doesn't decompose it into named sub-attributes or assume it needs a particular key like `name`. For example, a leaderboard entry (Gradescope's `leaderboard[]` schema: `name`, `value`, optional `order`) is just assigned directly, in the shape it needs to end up in:

```python
self.submission.leaderboard.append({"name": "Accuracy", "value": 0.926})
self.submission.leaderboard.append({"name": "Time", "value": 15.1, "order": "asc"})
```

This retires the *original* per-test `@leaderboard(col, order)` decorator and its `leaderboard_column`/`leaderboard_sort_order`/`leaderboard_value` split — those baked in an assumption (fields called "column" and "order") that doesn't generalize, and is exactly the kind of Gradescope-shaped presupposition that doesn't serve PrairieLearn well, where our own rendering element defines whatever shape it wants. If a future field needs structure, the same pattern applies: assign (or, for accumulating lists, append) a plain dict/list shaped like the target JSON. (`leaderboard` reappears below in "`self.grading` vs `self.submission`" as an ordinary field on Gradescope's convenience `GradescopeSubmissionData`, defaulted via `field(default_factory=list)` — a dataclass field, not a decorator, but the same "no presupposed shape" principle: the harness never decomposes what gets appended.)

### Omitting a field: `Omit` and `Omittable[X]`

`None` already has a fixed JSON meaning — the literal value `null` — and earlier revisions of this design took that meaning away, using `None` to mean "leave this key out of the output entirely" instead. That's a real capability loss: there was no way for a field to ever actually serialize as JSON `null`, since `None` was reserved for something else. It also broke the principle of least surprise — `None` in Python code should mean what it always means, not be silently repurposed by this one harness.

Omission gets its own, distinct value instead:

```python
class _OmitType:
    _instance = None
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

Omit = _OmitType()              # the sentinel — assign it to leave a field out
T = TypeVar("T")
Omittable = Union[T, _OmitType]   # Omittable[str] == Union[str, _OmitType]
```

If a field's value is `Omit` when the emitter reads it, that key/value pair is left out of the encoded output entirely. Every other value, including `None`, is written as-is — `None` serializes to real JSON `null`, exactly as it would anywhere else.

```python
# GradescopeModel — a platform model, produced by a projection
stdout_visibility: Omittable[str] = Omit   # key absent from results.json
stdout_visibility: Omittable[str] = None   # "stdout_visibility": null — a deliberate null
```

**This vocabulary belongs to platform models, and lives in `emit.py`** (§3 "The output pipeline"). It used to live in `state.py` and apply to `self.grading` and `self.submission` directly, which was correct only while those objects *were* the output. They no longer are: a course's data model records what the course tracks, and a projection decides what reaches the platform model. "Should this key appear in the encoded bytes" is therefore a question about the model the emitter walks, one stage later, and putting the sentinel on the course's own fields would ask a test to answer a question it cannot see the context for.

**A field only accepts `Omit` if its declared type says so.** `Omittable[X]` is deliberately not the default for every field — a field typed as plain `X` (or `X | None`, if a real null state is meaningful for it) doesn't include `_OmitType` in its type at all, so assigning `Omit` to it is flagged by a type checker before the code ever runs. This is what makes a platform's mandated fields statically un-omittable: `GradescopeModel.score` and `PrairieLearnModel.score` (§2's one confirmed hard requirement on each) are declared plain `float`, never `Omittable[...]`, so a projection that tries to leave one out does not compile.

**A field's default doesn't have to be `Omit` just because its type allows it.** `GradescopeModel.leaderboard`, for example, stays typed `Omittable[list[dict]]` but defaults to a real empty list, because the transform that fills it appends. Whether a given omittable field's default is `Omit` or some real "empty" value is a per-field call, not a rule.

### Diffing student output

Comparing expected output against what a submission actually produced is the single most common thing a grading test does, and the feedback it generates is the largest thing the harness ever writes. It gets a dedicated field rather than being left to authors to assemble.

**`DiffRequest` is one structured field, and its presence is the request.**

```python
self.grading.diff = DiffRequest(expected=expected_text, actual=run.stdout)
```

An earlier proposal split this into a `generate_diff: bool` plus `expected_output`/`student_output` fields that "must be provided when it is true." That is an invariant nothing enforces: set the flag and forget the data and you get either a crash at render time or a silently missing diff, and supplying the data without the flag gets it silently ignored. Folding all three into one object makes both states unspellable — you cannot request a diff without the data, and you cannot supply data that is ignored. It is also how §4's `Omit`/`Omittable` already handles optionality, rather than adding a second, weaker way to say "this field may be absent."

**`DiffRequest` carries `diff_timeout`, defaulting to 10 seconds.** This is `diff-match-patch`'s `Diff_Timeout`, per request rather than per run, because the right budget depends on the size of the output a particular test compares. It is honored precisely — a 10.0s setting yields 10.00–10.01s on input hard enough to consume it.

**There is deliberately no cumulative time budget across tests**, so a suite's worst case is the sum of its requests. Two facts make that a real number rather than a theoretical one: the budget is genuinely consumed at roughly 40KB of wholly-wrong structured output, which is an ordinary bad submission at the top of the sizes courses actually produce; and being killed by the platform timeout means SIGKILL, so `runner.py`'s catch never runs and §5's never-exit-without-results.json guarantee is broken from outside. **The mitigation is documentation** — author-facing docs must state that diffing is expensive and that a course using it needs to raise its platform timeout accordingly. This is the same shape §5 already uses for the `UngradableError` ordering rule, and it is chosen for the same reason: the alternative is machinery that would have to guess a value the container cannot see, since PrairieLearn's question timeout lives in `infoAssessment.json`, outside anything the grader can read. `diagnostics.py` records per-test diff time so an instructor who does hit this can diagnose it instead of seeing an unexplained hang.

**The engine is two-stage, both stages `diff-match-patch`.** Line alignment first (`diff_linesToChars` → `diff_main` → `diff_charsToLines`), then character-level `diff_main` within each changed line pair. This is not a performance fallback — the two are comparably fast — but a structural requirement: a flat character diff over whole texts produces changes that span line boundaries, which cannot be mapped onto a two-column, line-numbered table with collapsible unchanged runs. It is also far more legible; on ~2,000 lines of real output the line-first pipeline yields 166 operations where the flat diff yields 2,674 for the same underlying change.

**`diff_cleanupSemantic` runs on every diff produced.** It costs 0.0–0.6% on top of the diff. It was specifically checked against the whitespace cases that motivate visible-glyph rendering — trailing spaces, tab-versus-space — and leaves both untouched, so it does not undermine the thing it might plausibly have undermined.

**A diff that exhausted its budget is marked approximate.** `diff-match-patch` does not fail on timeout and does not report one; it returns a coarser diff, which at the limit degenerates into "delete everything, insert everything." Nothing distinguishes that from a genuine wholesale change, so a student could be shown a confidently wrong picture with no signal. The engine therefore times its own call, and a diff that consumed essentially its whole budget is flagged in the model, surfaced as such in the rendering, and recorded in `diagnostics.py`. Detecting it costs a comparison against elapsed time; not detecting it costs a silent lie, which §5's general preference for loud failure does not tolerate elsewhere.

**Always diff stdout against expected; show stderr, exit code, and timeout status alongside as context.** Whether the submission crashed, timed out, or exited cleanly never determines *whether* there is a diff — only what accompanies it. An earlier rule suppressed the diff on a crash, on the grounds that diffing a traceback against expected output is noise. That reasoning dissolves once `isolation.py`'s separate capture of stdout and stderr is taken into account: the traceback is not in the stream being diffed. A program that dies partway through still produced real output up to that point, and the discrepancies before the failure are frequently the whole explanation for it.

**The invocation record comes from `isolation.py`, not from the author.** Argv, working directory, stdin, exit code, and timeout status are all already retained on its result object (§3 `isolation.py`), so a test hands that object over rather than restating any of it. Hand-assembly would let the recorded command drift from the one that actually ran, which is precisely the field a student needs to be able to trust when reproducing a failure.

**Passing tests carry no diff at all**, and nothing is recorded for one. A passing test's payload is its name, its earned and maximum fractions, and its status. This is what makes the §6 item 4 ladder's bottom rung coherent: a failing test that loses its output degrades into exactly the shape a passing test already has.

**Runaway output is trimmed before diffing, never after.** `diff/trim.py` collapses a repeated block at the *end* of a submission's output, and does so only when all three of the following hold: `isolation.py` reports the run was killed by timeout; the output exceeds a configurable multiple of the expected output; and the **exact** block, with no discrepancies, repeats N or more times consecutively. All three are needed because legitimately repetitive output is common — a game that reprints a board every turn will trip a size check on its own, and only the consecutive-exact-repetition test separates "this program prints boards over and over" from "this program is stuck." The order is **trim → diff → record**, so the cost is paid once, in the container that has time for it, and the differ never sees the pathological input. Trimming is lossy and irreversible — the instructor cannot recover the removed text either — so what was removed and why is stated in-band and recorded in `diagnostics.py`.

### `self.grading` vs `self.submission`: per-test vs top-level output

Some fields belong inside *this test's* entry in the output (`tests[]`) — those go through `self.grading`, covered above. Others belong at the *top level* of the whole results JSON, alongside `tests[]` — leaderboard entries, overall `execution_time`, top-level `visibility`/`output`, or any custom submission-wide data. Those go through **`self.submission`**.

`self.submission` and `self.grading` are deliberately different kinds of objects, not two access points into the same mechanism:

- **`self.grading`'s bracket side stays freeform** — any key settable ad hoc mid-test with no declaration, typed via `Grading[F]`/`TypedDict` (above) because it's still, at runtime, just a dict with an optional type-checking layer on top. This fits that side of `self.grading` because it's naturally distributed across many test methods, each of which may want its own one-off custom data with nowhere central to register it first. Its dot side is the opposite — a small, fixed, harness-defined set of fields (see "Harness-level fields vs. field decorators" above) — so `self.grading` itself is genuinely two things sharing one object, not one uniform mechanism.
- **`self.submission` is a fixed-schema dataclass instance, dot-accessed only, no bracket side at all** — every field that will ever exist on it is declared once, up front, as a dataclass field with a default. There is no ad hoc "set a new key I never declared" path, and none is needed: `self.submission` is one record for the whole run, so every field on it needs to be visible in one place regardless of which of the suite's `TestCase`s ends up populating it.

**Declaring the data model.** The harness's own core imposes exactly one field, `message`, for the reason §3 `submission.py` gives. A platform may ship a *convenience* model on top, which a course may extend, ignore, or replace:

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

**There is no `score` field here on any platform, and its absence is the reframe made concrete.** Both platforms require a top-level `score` (§2), and an earlier revision therefore imposed one on every course's schema so the output stage had somewhere to fold the run's total into. Nothing folds into a course's data model now: the total is computed by a projection and written into the *platform* model, which the course never declares (§3 "The output pipeline"). What the course declares is what it wants to **track**; what the platform requires is the projection's problem.

The portable route is to skip the platform models entirely and name your own fields:

```python
# The course's own data model — no platform vocabulary anywhere in it.
@dataclass
class HW3Submission(RequiredSubmissionFields):
    style_bonus: float = 0.0
    accuracy: float | None = None
```

and then write one chain per platform, each deciding what `accuracy` means there — a leaderboard entry on Gradescope, a structured field on PrairieLearn, dropped on a target that has nowhere for it (§3 "Why the data model comes first").

Every field on every class in this hierarchy — platform-owned or course-defined — must carry a default. Two reasons: the harness always instantiates the winning schema class with **zero arguments** (there's no per-run construction call site for course code to supply values through — see "Attaching the singleton" below), and Python's dataclass inheritance requires that once *any* field in the combined base+subclass field list has a default, every field after it must too; requiring defaults everywhere sidesteps that ordering rule entirely rather than making authors reason about it.

Because every submission field lives on one schema class regardless of how many `TestCase`s use it, the cross-class conflict this section used to describe — two classes independently declaring the same submission field, caught as an error at discovery time — can no longer happen. There's exactly one place to declare a submission field, so there's nothing left to collide.

**Attaching the singleton.** `RequiredSubmissionFields.__init_subclass__` registers each course-authored subclass into a module-level registry at class-definition time — the same import-time harvesting moment `CrossgradeTestCase.__init_subclass__` already uses for `display_order` (see "Test display order" below). Every platform-owned class in the hierarchy above opts out of registration (`register=False`), since none of them are a course's actual schema — only a course's own leaf subclass is. After discovery finishes importing every test module, the harness validates the registry:

- **Exactly one** registered class → that's the course's schema.
- **None registered** → the course didn't define one; fall back to the active platform's own default data model (`GradescopeSubmissionData` on Gradescope, the bare `RequiredSubmissionFields` on PrairieLearn and on a generic deployment — §3 "Platforms").
- **More than one** → a discovery-time error, naming every offending class — the same spirit as the old per-field conflict check, just scoped to whole schemas instead of individual fields.

Whichever class wins is instantiated with zero arguments and assigned to `CrossgradeTestCase.submission` — a class attribute, exactly as before, so `self.submission` inside a test and `cls.submission` inside `tearDownClass` resolve to the same object (see "Class-level aggregates" below). Every `TestCase` gets `self.submission` for free; unlike the old decorator-declared design, there's no base class a `TestCase` needs to inherit from for `self.submission` to be usable — the schema is attached to `CrossgradeTestCase` itself, once, before any test runs.

**Access is by attribute, not bracket.** `self.submission.leaderboard.append(...)`, not `self.submission["leaderboard"]`. This is the one place `self.submission` and `self.grading` look different, and deliberately so: ordinary dataclass attribute access is natively typo- and type-checked by any type checker with zero custom machinery — no `TypedDict`, no `Grading[S]` wrapper, no runtime "did you mean" backstop — since `self.submission.stlye_bonus` is just an attribute that doesn't exist, flagged exactly the same way it would be on any other object. The declare-before-use guarantee the old design built by hand (raising on an undeclared field) falls out for free as an `AttributeError`. Trying to preserve bracket-notation uniformity with `self.grading` here isn't worth it: a hand-rolled `__getitem__` can't get the same per-key static value-type checking a `TypedDict` gets from a type checker without `@overload`-per-field ceremony, so it would be strictly worse than what attribute access already gives for free.

`execution_time` is typically computed automatically by the runner from wall-clock timing rather than set by test code, but nothing stops a suite from overriding it the same way as any other submission field.

The concept of a leaderboard remains Gradescope-only in the sense that PrairieLearn has no native feature to render one — but the mechanism (an ordinary field on a data model) is platform-agnostic; only Gradescope's chain currently maps it, and a PrairieLearn chain over the same model drops it, which is the correct outcome and requires no declaration to arrange (§3 "Why the data model comes first").

### What a test is worth: `@weight`, sections, and the 100% pool

A test declares what it is worth as a **fraction of its enclosing scope**, not as an absolute number of points:

```python
@weight(0.2)
def test_sorts(self):
    self.grading.score = 0.5      # half credit — one scale, everywhere
```

**Why fractions rather than points.** Points force every weight in a suite to be recomputed whenever a test is added or removed, just to preserve the proportions the instructor actually cares about — the thing they were thinking about was "functionality is 70% of this assignment," and points made them re-derive it by hand every time the test list changed. Fractions state the intent directly. Three further things fall out, and they are the stronger argument:

- PrairieLearn's chain converts nothing. The computed total *is* the `0.0`–`1.0` fraction PL's `score` requires (§2), so the divide-by-total-points step disappears and PL's chain is Gradescope's minus `denominate()` (§3 `targets/`).
- `score_ceiling`'s `Literal["max_points"]` sentinel disappears with it: full marks is `1.0`, an ordinary number, so there is no longer a default that has to be computed by summing across the run.
- `self.grading.score` becomes a fraction of the test's own weight, which makes test bodies weight-agnostic — changing a test's `@weight` never requires editing the test, which is the same maintenance problem one level down.

**`@weight` takes a value in `[0.0, 1.0]`, and anything above `1.0` is an import-time error.** This is deliberate rather than incidental: `gradescope-utils` spells points as `@weight(n)`, so an author with that habit writes `@weight(5)` meaning five points and gets an immediate error naming the problem instead of a silently accepted declaration. A whole-number `@percent(5)` spelling was considered and rejected for exactly this reason — it makes the same mistake legal, and it would have been the only 1–100 scale in a system where `score`, `score_floor`, and `score_ceiling` are all `0.0`–`1.0`. `@weight(0.0)` is legal and means a test that reports but does not count; it is *declared*, so it takes no share of the remainder below.

**Undeclared tests split what is left, and the three ways that can go wrong are all startup errors.** Within each scope, `weighting.py` resolves weights at discovery, before any test runs:

| Condition | Result |
|---|---|
| declared weights sum > `1.0` | **error** — the scope is oversubscribed |
| declared weights sum == `1.0`, undeclared tests exist | **error** — those tests would be silently worth nothing |
| declared weights sum < `1.0`, no undeclared tests | **error** — the remainder has nowhere to go |
| declared weights sum < `1.0`, undeclared tests exist | remainder split equally among them |

The middle two are the ones that matter. Both describe a suite that runs to completion and produces a plausible-looking grade that is wrong — a test a student can fail for free, or a fraction of the assignment that silently evaporates. Neither is recoverable by inspection of the output, which is why they are errors rather than warnings, and why they are raised at discovery rather than at serialization. The alternative to the third rule — silently normalizing a suite that sums to `0.95` — was rejected because it turns a typo (`0.15` written as `0.015`) into a quiet rescaling of every other test in the scope.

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

The four rules above apply recursively: within a section, its tests' weights are fractions *of that section*, and must resolve the same way. At the top level, declared sections and un-sectioned tests compete in one pool that must also resolve to `1.0`.

- **`@section` applies to a method or to a whole class**; a class-level `@section` marks every test in it, and a method-level one wins over its class, on the same "narrower and more deliberate scope wins" principle the CLI/env precedence adopts (§6). A subclass inherits its base's section, so inherited test methods land in the *subclass's* section.
- **`MAIN` is the default section** — the top-level pool itself, which every test belongs to unless a decorator says otherwise. Its purpose is to be nameable: `@section(MAIN)` on a method inside a `@section(STYLE)` class promotes that test back out. It cannot be given a `weight` or a pool cap, because it is not a section competing in the pool — it *is* the pool, and its share is whatever the declared sections leave. Its pool caps are the run-level ones on `CrossgradePolicy`.
- **Sections do not nest.** Functionality/performance/style is one level deep, and nothing yet needs more; nesting would multiply the validation surface above for a case nobody has asked for.
- **Grouping is not the same as `TestCase` membership**, which is why sections are their own concept rather than a class attribute. Authors split `TestCase`s for reasons that have nothing to do with grading weight — sharing an expensive `setUpClass`, fixing a different axis (§4 "The four axes"), parameterized subclassing, subprocess isolation, file organization. If a section were a class, splitting one class into two for `setUpClass` reasons would silently change what the cap applies to, with nothing to error on.

**`@penalty` and `@extra_credit` live outside the pool entirely.**

```python
@penalty(0.10)
def test_no_banned_imports(self):
    self.assertFalse(uses_banned_import(self.submission))

@extra_credit(0.05)
def test_handles_unicode(self):
    self.assertEqual(normalize("café"), "cafe")
```

- Neither participates in the `1.0` validation, and neither may carry `@weight` — both on one test is an import-time error, since each already states the test's magnitude.
- Magnitudes are **relative to the enclosing scope**, exactly like `@weight`: `@penalty(0.10)` inside a 20% section costs 2% of the submission. An author wanting a submission-relative penalty puts the test in `MAIN`. Consistency was preferred here over either fixed choice; an inconsistent rule would be worse than either.
- `self.grading.score` remains "the fraction of this test's magnitude earned," so `0.5` on a `@penalty(0.10)` deducts 5%.
- **`@penalty` inverts the computed default**: `0.0` on pass, `1.0` (full deduction) on fail. `@extra_credit` keeps the ordinary one: `1.0` on pass, `0.0` on fail.
- **Student-facing rendering** reads as the outcome, not the arithmetic: a failed `@penalty` test shows `Failed −X points`, a passed one shows `Passed`; the `0 / 0` a naive points rendering would produce is meaningless to a student.
- **A section may hold nothing but penalties.** A style section that awards no points but can cost up to 10% is a real thing an instructor wants, so a section's `weight` is *optional*: a section **with** one participates in the top-level pool and must contain at least one weighted test (otherwise its share is unfillable and the pool cannot reach `1.0` — a startup error); a section **without** one is pure grouping plus its pool caps, `Section("style", penalty_floor=-0.10)`.

**A platform may override and extend the section table, by name.** `platforms/common/sections.py` declares the course's baseline; `platforms/<platform>/sections.py` may redeclare any of those sections with different values and add sections of its own. Merging is **by section name**, so a platform's file states only what differs:

```python
# platforms/common/sections.py
FUNCTIONALITY = Section("functionality", weight=0.60)
STYLE         = Section("style",         weight=0.40)

# platforms/gradescope/sections.py — functionality carries through at 0.60
STYLE        = Section("style",        weight=0.20)
SPEED        = Section("speed",        weight=0.10)
RESUBMISSION = Section("resubmission", weight=0.10)
```

**This is how a platform-specific test set is weighted, and it needs no new arithmetic.** Selective import means the discovered test set genuinely differs per platform (§3 "The course's `platforms/` package"), so a suite whose Gradescope-only tests hold 20% of the pool would otherwise reach PrairieLearn declaring 0.8 with no undeclared tests to absorb the rest — the third row of the table above, a startup error, correctly raised and impossible to answer. Overriding the table answers it by letting the instructor **state the weights that actually apply on each platform**, rather than declaring a base and a rule for deriving the rest from it.

Every check above then runs unchanged against the merged table: it must sum to `1.0`, and a weighted section must still contain at least one weighted test. Adding a section without rebalancing is therefore an error rather than a special case — common's `0.60`/`0.40` plus a new `0.10` sums to `1.10` — which is the right outcome, since adding a platform-specific section is exactly the moment an author has to say where its weight came from.

*Merging by name rather than replacing the file wholesale is deliberate.* A platform file that had to restate every section would duplicate the numbers that determine grades, in a tree whose other duplication hazard is already called out (§3 "The course's `platforms/` package"), and two files drifting about what functionality is worth is a worse failure than any it prevents.

**One mechanical consequence: `@section` records the section's *name*.** A test in `common/tests/` writes `@section(STYLE)` and binds `common/sections.py`'s object, whose `weight` is `0.40` — while under Gradescope the resolved table says `0.20`. So membership is recorded by name and **the resolved table is the single source of truth for a section's weight and its pool caps**; `clamp_section_pools()` reads caps off that table, not off the objects the decorators captured. Recording the object instead would silently mis-weight every section a platform overrode, on exactly the platform that overrode it.

Falling out of the same rule: **a test whose section the resolved table does not declare is a startup error** naming the test and the section. That is a common test in `SPEED` on a platform with no `SPEED`, and the message has to be legible enough to choose between the two fixes — declare the section on that platform, or move the test into the platform directory where it belongs.

**`weight` is resolved at discovery and read-only thereafter — the one exception to "last write wins."** Every other harness-level field stays settable mid-test (§4 "Resolution rule"), because `collector.py` simply reads whatever `self.grading` holds when the test finishes. `weight` cannot work that way: the pool arithmetic above is validated across the *whole suite* before the first test runs, so a test body reassigning `self.grading.weight` would invalidate a check that has already passed, with nothing left to re-run it. The failure would be silent and total — a suite whose weights no longer sum to `1.0`, discovered by nobody. Assignment to `self.grading.weight` is therefore an error at test time, naming the field and pointing at `@weight`. Reading it is fine and occasionally useful.

**A resolved `self.grading.score` outside `[0.0, 1.0]` is an error**, in all three kinds of test. Since `score` is a fraction of the test's own magnitude, `1.5` is not "150% of this test" but a statement with no meaning the harness can act on — and the case it most often comes from is a dynamically computed score that overshot, exactly the runaway a performance-scaled test produces (`10 * baseline / actual`, unbounded above). Left unchecked, that single test silently absorbs other tests' failures and hands back full marks. The bound the author wants is `min(1.0, ...)` on the line where the formula is written; the error is what makes forgetting it loud. This is also the diagnostic that replaces the per-test ceiling nobody ended up needing — see §7 item 16.

**Why this replaces a per-test `score_floor`/`score_ceiling` rather than motivating one.** Extra credit and penalties were the two concrete cases anyone could name for finer-grained bounds, and neither wanted a bound — they wanted a test that sits outside the graded pool, which is what these decorators give them directly. Notably a per-test *ceiling* could never have delivered extra credit at all: exceeding full marks is a statement about the run's total, and the run-level ceiling would have clamped it away regardless of what any per-test knob said. What remains is bounding a dynamically computed score (`min(1.0, baseline / actual)` on a performance-scaled test), and there the bound is an expression the author has already written on that line, in the one place a reader looks for it. See §7 item 16.

### Totalling the score

**Each test's own `score` is the only score computation left in `collector.py`** — the fraction of its own weight that test earned, defaulting to `1.0` on pass / `0.0` on fail if never set, with `@penalty` inverting that default and `@extra_credit` keeping it (see "What a test is worth" above). It stays there because it is a per-test default substituting for a value the test body itself could have set; there is nowhere earlier for it to live.

**Everything above that is a projection.** The weighted sum, the section subtotals, the pool caps, the total clamp, and the unit conversion are each a separate transform in the chain (§3 "The output pipeline"):

```python
apply_weights()                                  # score × effective weight, per test
| sum_section_pools() | clamp_section_pools()    # per-section subtotals and caps
| sum_weighted() | sum_extra_credit() | sum_penalties()
| clamp_extra_credit(0.0, extra_credit_ceiling)
| clamp_penalties(penalty_floor, 0.0)
| fold_total()
| clamp_total(total_floor, total_ceiling)
```

Three consequences follow from that, and each replaces a mechanism this section used to describe.

**No `RunResult.total_score`.** The collector computes no aggregate at all, so there is no harness-computed total sitting in the model for a course to disagree with. A `RunResult.total_score()` *method* — a pure derived view, following the precedent of the display sort — was considered and rejected for a specific hole: a view cannot express "the author already set this total, use theirs," which is exactly the case that makes a total interesting. As a transform it can, because an author who totals differently substitutes a different `fold_total()`. See §7 item 21.

**The bounds are transform arguments, not policy settings.** `score_floor`/`score_ceiling` became `clamp_total(total_floor, total_ceiling)`; `extra_credit_ceiling`/`penalty_floor` became `clamp_extra_credit(...)`/`clamp_penalties(...)`. A bound belongs adjacent to the operation it bounds, and putting it there removes the coordination problem the run-scoped singleton existed to solve — a chain is one object, so there is exactly one value of each per run by construction rather than by validation. `None` on any of them still means "no bound on this side." The two pool caps apply to their pool's contribution *before* the total clamp applies to the sum, which is visible in the chain's order rather than stated as a rule; "you can earn at most 5% bonus" and "the total can't exceed 100%" stay independent statements.

The run-level defaults are the factory's defaults (`total_floor=0.0`, `total_ceiling=1.0`, both pool caps `None`). A `Section` may still carry its own caps, which `clamp_section_pools()` reads off the **resolved** section table — the merge of `common/sections.py` with the active platform's, keyed by name (§4 "What a test is worth") — rather than off the section objects the decorators captured; that tier's mechanics are §6 item 12.

**Nothing "folds into" a submission field.** The old `score_field` question, its `PseudoField[str]` successor, and the "is this field non-`Omittable`" discovery check all disappear together: `fold_total()` writes the total into the platform model's score slot, which the platform model declares and the type checker verifies. There is no name for anyone to configure. Gradescope's conversion factor is likewise just `denominate(max_points)`'s argument (§7 item 23).

**A course that sets the total by hand does it on its own data model**, with a field it named, and its chain reads that field instead of — or in preference to — the computed sum. There is no harness-level `self.submission.score` to overwrite, so the unit hazard the old design carried (`self.submission.score = 45` silently meaning 4500%) no longer exists at that field, because the field no longer exists. The `[0.0, 1.0]` rule still governs `self.grading.score` per-test, where it is enforced.

**Rounding happens once, in the emitter, and never in the arithmetic.** Weight resolution routinely produces repeating fractions — a 70% section split three ways is `0.2333…` each — so every intermediate quantity (effective weights, per-test contributions, the running total, the clamps, the denomination) is computed at full precision and only the numbers actually encoded are rounded. The visible consequence is worth stating rather than discovering: on Gradescope a student may see three tests at `23.33 / 23.33` whose displayed values do not add up to the section's `70.00`. That is a real, accepted cost of proportional weighting, and rounding earlier would trade a cosmetic discrepancy for an arithmetic one that compounds across a large suite.

### Every submission schema subclass must carry `@dataclass`

Subclassing a dataclass does **not** make the subclass one. The subclass inherits its parent's fields and generated `__init__`, so `__dataclass_fields__` exists and looks right — but a newly annotated attribute in an undecorated subclass is not a field, and everything that enumerates fields ignores it:

```python
@dataclass(kw_only=True)
class HW3Submission(GradescopeSubmissionData):   # ← forget this decorator and…
    style_bonus: float = 0.0
```

Without the decorator, `style_bonus` is an ordinary class attribute. Reads work. `cls.submission.style_bonus = 0.8` in `tearDownClass` works. `dataclasses.fields()` never sees it, so **no transform can read it and nothing ever emits it** — a course's field silently missing from results.json, with no error at any point in the run.

This is enforced, not merely documented. It cannot be an `__init_subclass__` check: that hook runs during class creation, *before* decorators are applied, so it would see every schema as undecorated. It is instead a **discovery-time** check, on the same pass that already resolves the registered schema and validates that at most one exists (§3 `submission.py`):

> `'__dataclass_fields__' in cls.__dict__` is `True` only if `@dataclass` ran on *that* class rather than an ancestor. Any registered schema subclass failing it is a startup error naming the class and the missing decorator.

The rule is unconditional — every schema subclass must be decorated, not only those that add annotations — so that the enforced rule and the documented guidance are the same sentence. `kw_only=True` is the recommended form throughout, since submission schemas accumulate optional fields and would otherwise be sensitive to declaration order across the platform/course inheritance chain.

### Typing `self.submission` to a course's specific schema: `SubmissionData[Sub]`

Attribute access already gives `self.submission` full static checking against *whatever class it's currently declared to be* (previous section) — the remaining question is how a `TestCase` method's declared type for `self.submission` becomes the course's actual schema subclass (`HW3Submission`, with its own custom fields) rather than just the bare `RequiredSubmissionFields`.

This can't be solved by adding a second type parameter to `CrossgradeTestCase` — i.e. `CrossgradeTestCase[F, Sub]` — even though that looks like the obvious move. That's exactly the shape §7 item 4 (resolved) describes: a shared base that fixes `Sub` for every subclass (so it only has to be written once) necessarily fixes it as one *concrete* instantiation of `CrossgradeTestCase`, and any subclass that then wants its own `F` has to instantiate `CrossgradeTestCase` a second time with different arguments — which a type checker rejects as two incompatible instantiations of the same generic class in one MRO. Renaming the second parameter doesn't change the mechanism; the conflict comes from `F` and `Sub` sharing one generic origin, not from what either is called.

**The fix: move `Sub` off of `CrossgradeTestCase` entirely, onto a second, unrelated generic class — a mixin.** Two different generic classes, each instantiated once, never conflict with each other under multiple inheritance, no matter how they're combined — the MRO conflict above only happens when two *incompatible instantiations of the same class* meet. Carried to its conclusion the same reasoning applies to `F`, which is why it moved onto `GradingData[F]` (above) and why `CrossgradeTestCase` ends up generic in nothing at all ("The four axes of a `TestCase`" below):

```python
class SubmissionData[Sub: RequiredSubmissionFields = RequiredSubmissionFields]:
    submission: Sub   # declaration only — no value assigned here
```

Defaulted for the same reason `GradingData` is (§4 "Typed access via `Grading[F]`"): a bare `SubmissionData` in a base list means the bare `RequiredSubmissionFields`, so every field access beyond `message` is flagged, rather than `Any`, which would silently accept anything.

`SubmissionData` never holds a real `submission` object itself; its only job is telling the type checker what type `self.submission` should be treated as on whatever class mixes it in. The actual object is still supplied at runtime by `CrossgradeTestCase`, attached as a class attribute during discovery (previous section) — ordinary attribute lookup finds it via the MRO regardless of which class's annotation the type checker used. A course author uses it like this:

```python
@dataclass
class HW3Submission(GradescopeSubmissionData):
    style_bonus: float = 0.0

class MyAssignmentSubmission(SubmissionData[HW3Submission]):
    pass   # exists only to fix Sub once, shared by every real TestCase below

class TestFoo(MyAssignmentSubmission, GradingData[MyGradingFields], CrossgradeTestCase):
    def test_x(self):
        self.submission.style_bonus = 0.5    # checked: Sub = HW3Submission
        self.submission.stlye_bonus = 0.5    # flagged: no such attribute

class TestBar(MyAssignmentSubmission, GradingData[OtherGradingFields], CrossgradeTestCase):
    ...
```

`TestFoo` and `TestBar` each pick their own `F` independently via `GradingData[...]`, while both share `Sub` via `MyAssignmentSubmission` — no conflict, because `GradingData[MyGradingFields]` and `SubmissionData[HW3Submission]` are separate generic origins that don't need to know about each other, and `MyAssignmentSubmission` never has to be declared `Generic[F]` defensively "just in case" the way the old `AssignmentSchema` workaround required.

**`CrossgradeTestCase` itself stays platform-neutral, so its own default type for `self.submission` is the bare `RequiredSubmissionFields`** — not any one platform's schema. Privileging, say, Gradescope's schema as *the* unparameterized default (as an earlier revision of this design did, back when Gradescope was the only fully fleshed-out platform) would quietly reintroduce exactly the platform-bias this generalization removes elsewhere. The tradeoff: a `TestCase` that inherits bare `CrossgradeTestCase` and never mixes in `SubmissionData` only gets the bare base's one field typed, even on Gradescope, even though the *runtime* object is still whatever the resolved schema turned out to be (previous section — attribute access against it still works, just unchecked by a type checker without the mixin).

Each platform mitigates this by shipping a ready-made `TestCase` base with the right `SubmissionData` already wired in, so a course targeting that platform doesn't have to write the mixin out by hand just to get its own convenience fields typed. That base is a *bundle* of mixins rather than a class of its own, and which axes it may pre-fill is a question in its own right — see "The four axes of a `TestCase`" immediately below.

**Runtime backstop — not needed.** `self.submission`'s declare-before-use guarantee is now just Python's own `AttributeError`, an exact, deterministic check with no false-positive risk — unlike `self.grading`'s heuristic "did you mean" backstop, no parallel runtime layer is needed here.

### The four axes of a `TestCase`, and what a bundle may fix

The two sections above each solved one instance of the same problem, arriving at the same shape: a type a course needs to vary, moved off `CrossgradeTestCase` onto its own generic mixin. Stated once, in general, there are four independent things that have to reach a concrete `TestCase`, and they vary along different boundaries:

| Axis | What | Mechanism | Varies per |
|---|---|---|---|
| 1 | submission-level output data (`self.submission`) | `SubmissionData[Sub]` — generic mixin, plus the registered schema singleton | assignment |
| 2 | `TestCase`-level behavior config (`class_display_order`) | plain class attribute, inheritance | class |
| 3 | per-test field vocabulary (`self.grading`'s bracket side) | `GradingData[F]` — generic mixin | class |
| 4 | platform-provided input data (`self.data`, `self.submission_history`) | plain non-generic mixin per platform | platform |

**`CrossgradeTestCase` is non-generic, and that is the load-bearing decision.** Because it carries no type parameter of its own, it can sit at the bottom of any combination of bases without committing anybody's. Every conflict this design has run into — §7 items 4 and 14 — traces back to a type parameter living on the one class every `TestCase` must inherit.

**Uniform rule: the mixins declare types, the harness supplies values.** Neither `SubmissionData` nor `GradingData` assigns anything; each is a bare annotation. `self.submission` is the registered singleton attached as a class attribute at discovery time, `self.grading` is rebuilt per test by `CrossgradeTestCase.setUp` and seeded from that method's decorators. Omitting a mixin therefore costs static checking and nothing else — the attribute is still there and still works at runtime. This is also why axis 3 needs only a type while axis 1 needs a type *and* an object: the course declares the vocabulary, the harness owns the data.

**A bundle is terminal only in the axes it fixes — and that is accepted, not a defect.** A generic class may appear in one MRO just once with a concrete instantiation, so a base that writes `GradingData[GradescopeGradingFields]` closes `F` for every subclass beneath it, permanently. No arrangement of mixins escapes this, and PEP 696 type-parameter defaults don't either: making an implicit parameter concrete instead of `Any` *closes* the extension path rather than opening it.

That is worth separating from the *other* use of a default, which this design does adopt. `GradingData` and `SubmissionData` both declare one (§4 "Typed access via `Grading[F]`"), and the reason is the same mechanism read the opposite way: a default makes a bare, unparameterized mention behave like the empty vocabulary instead of like `Any`, so a mistake is loud. The consequence — a base that mentions the mixin bare is now terminal at that default — costs nothing here only because a bundle wanting to stay open is supposed to **omit** the axis, not mention it bare (see the corollary below, and `PrairieLearnTestCase`). Defaults are rejected as an escape from terminality and adopted as a way to make forgetting visible; those are different claims about the same feature. What the four-axis split buys is not an escape but a choice — the commitment is now per-axis and opt-in, where previously reaching for a platform base to get `submission_history` forced a fixed `Sub` and a fixed `F` along with it. A course bundle fixes the axes its own `TestCase`s don't need to vary and leaves the rest open:

```python
class HW3TestCase(GradescopePlatformData, SubmissionData[HW3Submission], CrossgradeTestCase):
    """fixes axes 1 and 4; leaves axis 3 open on purpose"""

class TestArithmetic(HW3TestCase, GradingData[ArithmeticFields]): ...
class TestStrings(HW3TestCase, GradingData[StringFields]): ...
```

**Corollary — a bundle fixes an axis only where it has something meaningful to put there.** Fixing an axis to an empty default is the one case that is strictly worse than leaving it out: it pays the full permanent commitment and buys nothing, and with a `TypedDict` it is worse than nothing, since an empty `total=False` vocabulary makes every bracket-side key a type error. This is the rule that decides both platform bundles:

```python
# targets/gradescope.py — fixes all four axes; Gradescope has a real
# submission schema AND a real per-test vocabulary, so both are worth fixing.
class GradescopeTestCase(GradescopePlatformData,
                         SubmissionData[GradescopeSubmissionData],
                         GradingData[GradescopeGradingFields],
                         CrossgradeTestCase):
    pass

# targets/prairielearn.py — deliberately silent on axis 3. PL ships no
# bracket-side fields yet (§4 "Harness-level fields vs. field decorators"),
# so there is nothing to fix it to, and fixing it to the empty GradingFields
# would close the axis for every PL course to buy exactly nothing.
class PrairieLearnTestCase(PrairieLearnPlatformData,
                           SubmissionData[RequiredSubmissionFields],
                           CrossgradeTestCase):
    pass
```

A PL course that wants its own per-test vocabulary writes `class TestFoo(PrairieLearnTestCase, GradingData[MyFields])` and nothing conflicts, because the bundle never answered that question on its behalf. If the pl-question-element design (§6 item 1) later gives PL a real bracket-side vocabulary, `PrairieLearnTestCase` can gain `GradingData[PrairieLearnGradingFields]` at that point — closing the axis is a breaking change for courses that had varied it, which is exactly the right time to weigh it, rather than pre-paying now.

**Every platform exports its pieces individually, not only the assembled bundle** — the platform-data mixin, the submission schema, and the grading-fields `TypedDict` are each importable on their own, and the bundle is one pre-made assembly of them. This is what makes the previous paragraph true rather than aspirational: a course that needs Gradescope's platform data but its own schemas imports `GradescopePlatformData` alone and gives up nothing, and a course that wants Gradescope's per-test vocabulary while varying its submission schema writes `GradingData[GradescopeGradingFields]` directly. **Bundling is precisely what makes a class terminal**, so no bundle can be both zero-ceremony and fully open; shipping the pieces is what lets each course strike its own balance instead of inheriting ours.

*(Run-scoped **behavior** config — `grading_typo_check` — is a fifth thing, and deliberately not an axis: it never reaches a `TestCase`'s type or MRO at all. See the next section. The grading *bounds* are a sixth, and not an axis either: they are arguments to the projection chain, which no `TestCase` sees.)*

### Run-scoped behavior config: `CrossgradePolicy`

**One setting remains here: `grading_typo_check`** (§4 "Runtime backstop"). It is genuinely run-scoped — one typo-check mode per run, not one per `TestCase` — and it configures harness *behavior* rather than graded *output*, which is what this singleton was defined to hold.

```python
# crossgrade/policy.py
class CrossgradePolicy:
    grading_typo_check: Literal["warn", "error", "off"] = "warn"
```

```python
# a course overrides by subclassing, once, anywhere in its test package
class HW3Policy(CrossgradePolicy):
    grading_typo_check = "error"
```

**The four numeric bounds moved out**, into arguments of the transforms that apply them (§4 "Totalling the score", §3 "The output pipeline"). They were here because they were run-scoped values with no better home, and the projection stage gave them one: a bound belongs next to the operation it bounds, and a chain is a single object, so "exactly one value per run" holds by construction rather than by a registry and a validation pass. What is left is a one-setting singleton, which is why whether `policy.py` still earns being a module is §6 item 13.

**Registered singleton, same mechanism as the data model.** `__init_subclass__` records course-authored subclasses into a module-level registry at import time; `__main__.py` validates at discovery that at most one exists and resolves it — the registered subclass if there is one, plain `CrossgradePolicy` if there isn't — before any test runs (§3 `policy.py`). Two registered subclasses is a startup error naming both, not a silent pick. Unlike the data model there is no per-platform tier to fall back through: nothing here is platform-mandated, so the core's default serves every platform.

**Not a `TestCase` base — three separate reasons, any one sufficient.** It isn't a `CrossgradeTestCase` subclass and appears in no `TestCase`'s MRO, so (a) `unittest` discovery never collects it as a zero-test `TestCase`, which the old `AssignmentSchema` was; (b) it can't participate in the MRO conflicts the four-axis split exists to prevent; and (c) it can't be *partially* overridden by one class in a suite, which is the failure mode that made class attributes wrong for run-scoped values in the first place. A course reads config from the resolved singleton, never from `self`.

**Misplacement is an import-time error, not a no-op — and the four departed bounds keep their entry in that check.** `CrossgradeTestCase.__init_subclass__` rejects `grading_typo_check`, `score_floor`, `score_ceiling`, `extra_credit_ceiling`, and `penalty_floor` on a `TestCase` subclass, naming the class, the attribute, and where the setting actually lives (§3 `testcase.py`). Moving the bounds to the projection stage does not retire the check for them: `class TestFoo(HW3TestCase): score_ceiling = None` is exactly what a course author writes from habit, it *looks* like it works, and without the check it silently does nothing. The check is also why a per-class tier for these values was rejected outright rather than merely deferred (§7 item 16) — adding one would make that line legal again while meaning something different from the run-level value it is currently a typo for.

**Why a singleton class rather than the alternatives.** A nested config object on `CrossgradeTestCase` was considered and rejected: it keeps the values in every `TestCase`'s MRO, so it fixes the ergonomics of grouping without fixing the actual defect, which is per-class overridability of a run-scoped value. Environment variables were rejected earlier and for unchanged reasons (§4 "Runtime backstop"). A module-level `configure()` call was rejected because it makes config order-dependent on imports, where a registered subclass is declarative and validated. The cost of the singleton is one more registry and one more discovery-time resolution step — the same pattern the data model already pays for, which is what makes it cheap to add rather than a new concept. That reasoning was written when the singleton held five settings; with one left, §6 item 13 asks whether it still holds.

**`class_display_order` stays a class attribute** and is genuinely axis 2: it describes one class's position relative to others, so per-class is exactly the right scope. It is the only config attribute left on `CrossgradeTestCase`, which is a thin level — worth noting, since a level with one inhabitant is not yet evidence that the level needs machinery of its own.

### Class-level aggregates: `tearDownClass`

A test may want to set a field based on an aggregate over every test in its class (e.g. a style bonus based on how many tests passed) rather than a single test's own outcome. The natural place for this is `tearDownClass` — it runs once, after every test in the class has finished — but it's a `classmethod`, so it only receives `cls`, not a test instance, and `self.submission`/`self.grading` as described so far are reached through `self`.

This is resolved by how `self.submission` and `self.test_results` are actually attached (§3): neither is per-test-instance data to begin with, so both live as **class attributes on `CrossgradeTestCase`**, not instance attributes assigned in `setUp`. Ordinary Python attribute lookup means `self.submission`/`self.test_results` inside a test and `cls.submission`/`cls.test_results` inside `tearDownClass` refer to the exact same objects — no separate access mechanism needed for the class-scope case. (Field access within `self.submission`/`cls.submission` itself is still bracket-only, per above — only the `submission`/`test_results` attribute lookup on `self`/`cls` is ordinary Python attribute access.)

- **`cls.submission`**: the same run-scoped shared object described above. `tearDownClass` can read or write it exactly like a test method can.
- **`cls.test_results`**: the list of `TestCaseResult`s `collector.py` has already built for this class's tests (§3), grouped by class as each test finishes. Because `unittest` always finishes every test in a class before calling that class's `tearDownClass`, this list is guaranteed complete by the time `tearDownClass` runs — no ordering hazard to account for.

```python
class MyTests(MyAssignmentSubmission, CrossgradeTestCase):
    ...

    @classmethod
    def tearDownClass(cls):
        passed = [r for r in cls.test_results if r.status == "passed"]
        cls.submission.style_bonus = len(passed) / len(cls.test_results)
```

`cls.submission.style_bonus` here is itself just an ordinary field on the submission schema ("`self.grading` vs `self.submission`" above) — `tearDownClass` isn't a new kind of mechanism, it's just another place `self.submission`/`cls.submission` happens to be reachable.

### The active platform

**The resolved platform is exposed to course code as a module-level, read-only string.**

```python
import crossgrade
from platforms import Platforms

if crossgrade.platform is not Platforms.GRADESCOPE:
    ...
```

The harness used to expose nothing, on the reasoning that a test branching on the platform is precisely what §1 says tests should not do. That reasoning is still right about *branching* and wrong about *asking*. A course can already determine the platform without us — `Path("/autograder").exists()`, or reading the environment — and the version they write would not honor §3 `__main__.py`'s resolution precedence, so it would disagree with the harness under a local root override, which is the exact case root overrides exist for. The choice was never whether the platform is reachable; it was whether the reachable answer is the correct one.

**It is module-level, not an attribute on `CrossgradeTestCase`.** The strongest use — `@skipUnless` and its relatives — is evaluated at class-definition time, where there is no `self` to reach an attribute through, so `self.platform` could not have served it. Course-written transforms and helpers, which are not `TestCase`s at all, need the same access for the same reason.

**Resolution must complete before the first course module is imported.** `from crossgrade import platform` binds at import, so a value resolved later would silently be `None` in every module that spelled it that way. §3 `__main__.py`'s ordering already guarantees this — resolution reads only environment variables, nothing a course module defines — but it is a requirement here rather than a consequence there, because a later refactor making resolution lazy would break every `from`-import with nothing to catch it. Reading the value under a bare `python -m unittest`, where nothing resolved a platform, raises the same actionable error `CrossgradeTestCase` raises for `self.submission` (§3 `testcase.py`); it never returns `None`.

**It is a plain `str`, and the harness ships module-level constants (`GRADESCOPE`, `PRAIRIELEARN`, `GENERIC`) rather than an enum.** A harness-owned enum cannot be extended — Python forbids subclassing an enum with members — so it would have forced every course targeting a fourth platform to call itself `generic` in its own predicates. The typo safety an enum buys is recovered by the course declaring its own (§3 "The course's `platforms/` package"), which is where the set is actually known. The direction is also the reversible one: because a `StrEnum` member compares equal to its string, tightening this value to an enum later would leave every `platform == "gradescope"` working, while the reverse would break every course that had written `Platform.GRADESCOPE`.

**Documentation should press for sparse use.** Every platform-specific *capability* already reaches tests through its own mixin below, type-checked, and every platform-specific *rendering* decision belongs in the projection stage, which branches per target already (§3 "The output pipeline"). A platform check in a test body is therefore rarely the right tool even now that one is available, and the author-facing docs should say so at the point they introduce it.

**A `TestCase` mixing a platform-data mixin that does not match the resolved platform is a startup error.** Left unchecked it is a silent wrong answer of the worst kind: `GradescopePlatformData.submission_history` defaults to `{}`, so a Gradescope-only suite run under PrairieLearn produces a confident all-green run against data that was never loaded. Selective import makes this rare rather than routine — a mismatched test in `gradescope/tests/` is never imported under PrairieLearn at all — which is what leaves the check guarding genuinely misfiled code.

### Platform-provided input data: `self.data` and `self.submission_history`

Some platforms hand the harness read-only data about the submission or its history that the harness neither computes nor the test suite produces — it's just passed down, verbatim, from the platform. Two examples, one per platform, with **no shared shape between them** — unlike `self.submission`/`self.grading`, no cross-platform normalization is attempted here (this is what resolves questions 3, 7, and 8 — see §7):

- **PrairieLearn's `self.data`** — the contents of `/grade/data/data.json` (§2: `params`, `correct_answers`, `submitted_answers`, and whatever else PL includes for the question type in play).
- **Gradescope's `self.submission_history`** — the contents of `/autograder/submission_metadata.json` ([docs](https://gradescope-autograders.readthedocs.io/en/latest/submission_metadata/)), notably `previous_submissions[]` (timestamp, score, `autograder_error`, and — for the single most recent prior submission only — its full results object).

Both are modeled as a `TypedDict(total=False)`, bracket-accessed like `self.grading` rather than attribute-accessed like `self.submission` — deliberately uniform between the two, for two reasons: every field is genuinely optional (which keys PL populates varies by question type; Gradescope's `previous_submissions` may be empty on a first submission), and PL's own `server.py` hooks already pass around a plain dict named `data` for the same kind of information — a `TypedDict` keeps `self.data` feeling like that same dict, not a new kind of object:

```python
class PrairieLearnData(TypedDict, total=False):
    params: dict
    correct_answers: dict
    submitted_answers: dict
    # remaining keys to be filled in once verified against PL's data.json docs

class GradescopeSubmissionHistory(TypedDict, total=False):
    previous_submissions: list[dict]
```

Unlike `self.grading`, neither gets a custom wrapper class or a typo backstop: both are populated once, from the platform's file, before any test runs, and nothing in a test suite ever writes to them — so there's no "last write wins" resolution to implement and no typo-on-write risk to guard against. A plain `dict` at runtime, statically typed via the `TypedDict`, is the whole mechanism.

Each lives only on its own platform's mixin, not on the platform-neutral `CrossgradeTestCase` — a Gradescope suite has no `data.json` and a PrairieLearn suite has no `submission_metadata.json`, so putting either on the shared base would expose a field that's meaningless, or simply absent, on the other platform:

```python
# targets/gradescope.py
class GradescopePlatformData:
    submission_history: GradescopeSubmissionHistory = {}

# targets/prairielearn.py
class PrairieLearnPlatformData:
    data: PrairieLearnData = {}
    server_files_course_dir: Path      # see "Filesystem paths a test may use" below
```

**This is axis 4, and it is its own mixin rather than a member of the platform bundle** (see "The four axes of a `TestCase`" above). Both classes are plain and non-generic — a platform's input shape is fixed by the platform, so there is nothing here for a course to vary — which is what lets a course mix one in without taking on any of that platform's type commitments. That matters more than it looks: platform input is often load-bearing rather than decorative (on PrairieLearn, `self.data` is the *only* source of the submission for any non-file question type), so a design where reaching it required inheriting the full platform bundle would strand every course that customized a schema. The platform bundles inherit these mixins for convenience, but they are not the only route to them.

Populated once per run, at the same discovery-time moment `self.submission` is attached ("Attaching the singleton" above) — each platform's adapter already locates the relevant file (§3), so populating the class attribute is just parsing that file's JSON before the first test runs.

### Filesystem paths a test may use

Instructor tests need to reach files, and the paths they need move — between platforms, and between a deployed container and a local fixture root. The harness exposes them as class attributes on the same terms as `self.data`/`self.submission_history` above: `Path` objects, **absolute and fully resolved**, attached once per run at discovery time, before any test runs. Nothing writes them, so like `self.data` they get no wrapper and no typo backstop — a plain attribute is the whole mechanism. Being absolute is what makes them immune to a stray `os.chdir` (§3 `__main__.py`).

- **`student_dir`** — on `CrossgradeTestCase`, so every platform has it. **The working copy the student's program actually ran in** (§8), never the directory the platform mounted. Those diverge the moment student code writes anything, which for a compiled assignment is the normal case, so exposing only one of the two removes the possibility of reading the wrong one. It is always a `Path`, never `Path | None`: on PrairieLearn, a question whose student uploaded no files leaves the directory empty rather than absent (the submission arrives in `data["submitted_answers"]` instead — which of the two to read is a property of the question type, and the instructor authoring that question knows which). Making it optional would push a `None` check into every test for a case that really means "this assignment type doesn't use files." A submission directory that is *absent* rather than empty is a misconfigured fixture and fails at startup with an actionable message, matching §3 `__main__.py`'s treatment of a root override naming a nonexistent directory.
- **`server_files_course_dir`** — on `PrairieLearnPlatformData` only, alongside `self.data`. PrairieLearn's `<root>/serverFilesCourse/` (§2) holds course-shared material — reference solutions, shared library code, data files too large to duplicate per question — and nothing else the harness exposes can reach it. Gradescope has no equivalent, so putting it on the shared base would expose a field that is simply absent on the other platform, exactly as §4's reasoning above does for `data`/`submission_history`.

**Deliberately not exposed:**

- **The adapter root.** A `root` attribute would be the *least* portable thing here, not the most: `GenericAdapter(submission_dir, results_path)` has no root at all — two independent paths with no required common ancestor — so the platform-neutral base would have to synthesize a value that doesn't exist. Worse, it reopens the layout coupling the adapters exist to close: with a root in scope, `self.root / "student"` is the obvious thing to write and it is wrong on Gradescope (`submission`), silently, surfacing as a missing-file error inside a grading run. §3 `adapters/` states the rule — the root locates data a platform hands us, never where code lives — and handing tests the root is what would make it violable. It is also unnecessary: every path under either platform's root is already accounted for (PL — `student` and `serverFilesCourse` named here, `data/data.json` parsed into `self.data`, `tests` reached via `Path(__file__).parent`, `results` withheld below; Gradescope — `submission` named here, `submission_metadata.json` parsed into `self.submission_history`, `results` withheld). If a specific uncovered need appears, the answer is a new named attribute on the platform base where a root is a real thing, not a general-purpose root.
- **The results directory.** §8 requires results to be written only by the harness, after the run; a test writing there either collides with the emitter or is silently overwritten. It stays on the adapter.
- **The test-discovery directory.** For an instructor's own data files the correct idiom is `Path(__file__).parent`, which is right in cases the discovery root is wrong in — see the documentation callout in §3 "Local development workflow" for the full reasoning.

**No platform-name prefixes.** `pl_server_files_course_dir`/`gs_submission_history` were considered and rejected. These attributes only exist on `PrairieLearnPlatformData`/`GradescopePlatformData`, so the mixin already carries "platform-specific, not always available" — enforced by a type checker, not by convention — and a prefix restates the class name inside every member name, paying that cost at every use site. It also collides with a decision already made above: `self.data` is deliberately named to resemble the plain `data` dict PL's own `server.py` hooks pass around, and `self.pl_data` throws that resemblance away. The real argument for prefixes — that an inherited member isn't locally legible, since `PrairieLearnTestCase` appears nowhere on the line using `self.data` — is true of every inherited member in Python; the answer is the documentation callout listing exactly which attributes are platform-specific, in one place, rather than the same information smeared across every use site.

### Test display order

The order of entries in the emitted `tests[]` array is the order tests are shown to students. This is entirely an output concern — it does not need to, and does not, match the order `unittest` actually executes tests in. **`RunResult.tests` itself holds execution order**; the display sort described below is **`order_tests()`, a transform in the projection stage** (§3 "The output pipeline"). It has been in two wrong places before: `collector.py` owned it first, and `RunResult.tests_in_display_order()` owned it next as a derived view. Both were wrong for the same reason the projection stage exists — a sort is a model-to-model transformation, and putting it on the model made it a step a chain could silently forget to call, while putting it in the collector made it a step nothing could replace. As a transform it is one entry in a chain, visible where the rest of the output shaping is, and omissible on purpose: the ungradable chain leaves it out so `tests[]` stays in execution order there (§7 item 19).

**Default order — 1-based, by definition position, not alphabetical.** `unittest`'s own `TestLoader` sorts test methods alphabetically by default, which is not what we want here. Instead, `CrossgradeTestCase.__init_subclass__` runs automatically at class-definition time (the same import-time harvesting moment used for submission-schema registration, above) and assigns each of the class's own test methods (matched via `TestLoader.testMethodPrefix`, same convention `unittest` itself uses) a default `display_order` of `1.0, 2.0, 3.0, ...`, based on where they appear in the source — **1-based**, both because it reads naturally ("test 1," "test 2," ...) and because it leaves the range `(0, 1)` free for a course author to insert a test before the first one (e.g. `0.5`) without resorting to negative numbers. Position is determined by each method's `__code__.co_firstlineno` (the literal source line it's defined on) rather than by relying on `vars(cls)`'s dict-insertion-order alone — a more explicit, self-documenting signal, decoupled from exactly how candidate methods are enumerated.

**Override — `display_order = field("display_order")`.** A float, seeded the same way any other decorator seeds a default (§"`field(name)`: the per-test decorator factory"), so `@display_order(2.5)` simply overwrites that test's definition-based default. Because the default is a float, an override is only guaranteed to interleave safely with undecorated siblings if it's a plain number — this is the same "must be mutually comparable with whatever it's sorted against" caveat that applies to `field()`-based defaults generally, just concretely a non-issue as long as authors stick to numbers, which the grouping use case (below) already encourages. `display_order` is intended for method-level use only; now that `field()` is method-scope only (submission fields no longer go through it — see "`self.grading` vs `self.submission`" above), applying `@display_order(...)` to a class isn't something `field()` supports at all anymore, so the old footgun of it silently creating an unrelated, inert `self.submission` field of the same name no longer exists.

Like every harness-level field except `weight`, `display_order` stays dynamically settable mid-test (`self.grading.display_order = ...`), not locked after discovery — there's no harm in it, since `collector.py` reads whatever `self.grading` holds when the test finishes either way (the same general resolution rule, §"Resolution rule" above). `weight` is the sole exception because its value was validated suite-wide before the run started; see "What a test is worth" above.

Because the default is float-based and 1-indexed, an author can group related tests under a shared integer without renumbering anything else — e.g. `2.1`, `2.2`, `2.3` to cluster three tests around where test 2 naturally sits, or `0.1`/`0.2` to insert tests before the first one.

**Ordering across multiple `TestCase` classes — `class_display_order`.** Everything above orders tests *within* a single class: `display_order`'s default and `definition_index` are both assigned per class, each starting at `1`. A suite with more than one `TestCase` class — the ordinary case, not an edge case; see "Typing `self.submission` to a course's specific schema" above, where `TestFoo` and `TestBar` deliberately share a submission base while varying `F` — therefore has no defined ordering *between* its classes at all. Two classes each produce a first test at `(1.0, 1)`, a second at `(2.0, 2)`, and so on: a total tie on every key the sort has, at every position, so the classes interleave rather than appearing as blocks. `(effective_display_order, definition_index)` is well-defined only for a single-class suite.

The fix is two coarser ordering tiers above the test-level keys — **section first, then class.**

**The primary tier is the section** (§4 "What a test is worth"), not the class. Sections are the grouping a student actually perceives — "functionality," "performance," "style" — and are declared for exactly that reason, whereas classes get split for reasons no student sees: sharing an expensive `setUpClass`, fixing a different axis, parameterized subclassing. Ordering by class first would scatter one section's tests through the output whenever it spans two classes, which is the same defect this tier exists to prevent, one level up. A section orders via **`display_order`, a `float | None` parameter on `Section`, default `None`** — `Section("style", weight=0.10, display_order=2.0)`.

**The class tier survives beneath it**, as `class_display_order`, a `float | None` class attribute on `CrossgradeTestCase`, default `None` — it now orders classes *within* one section rather than across the whole run. It still earns its place: a section holding two classes has the same interleaving problem the section tier just solved, and the same answer.

- **Grouping is absolute at both tiers.** Every test of one section is emitted before every test of the next; within a section, every test of one class precedes every test of the next. No test-level value can move a test across either boundary.
- **Sections (or classes) that set their order lead**, ascending by value; **those that leave it unset follow**, after every one that set it. This is the same set-leads/unset-follows rule at both tiers.
- **`MAIN` participates as an ordinary section** with no `display_order` set, so it follows every section that declared one. It takes no `weight` or pool cap (§4 "What a test is worth"), but display order is not a pool concept and needs no exception.
- **Ties — including the entire unset group at either tier — are not an error**, matching the test-level stance below. They resolve in a **stable but unspecified** order (in practice, declaration/import order).

**The default must be `None`, not `0.0`, at both tiers.** Set and unset are distinguishable only if "never set" is a distinct state from every value an author could legitimately choose, and `0.0` is a legitimate choice — a course wanting one class or section to sort ahead of another already at `1.0`. So `class_display_order = 0.0` is a *set* value that leads, while deleting the line entirely sends the class to the back. A numeric default would collapse the two tiers and silently relocate any class that had chosen that number deliberately.

**Stable but unspecified, not undefined.** The unset group's order is deliberately not promised to course authors — author-facing docs should not describe it, and no suite should depend on it. It is nevertheless *deterministic*: the same suite serializes the same order on every run. That is a requirement rather than an implementation accident, and it follows from §6 item 5's settled constraint that output is deterministic by default. Genuinely nondeterministic ordering would make a results.json differ between two runs of an unchanged submission, which is precisely what renders golden-file comparison unusable and every diff noisy.

**Consequence — `display_order` loses cross-class and cross-section reach.** With both groupings absolute, `@display_order(0.5)` hoists a test to the top of *its own class within its own section*, not to the top of the run; the latter was only ever possible because the classes were interleaved to begin with. A suite that genuinely wants one test ahead of everything expresses that by putting it in the section with the lowest `display_order`, in the class with the lowest `class_display_order`. This is the intended trade: a student reading `tests[]` sees coherent per-class blocks, which is worth more than the ability to scatter one class's tests through another's.

**Not a decorator, deliberately.** `class_display_order` is a plain class attribute, consistent with `field()` being method-scope only (see "Override" above). There is no `@class_display_order(...)`. A section's order is likewise a constructor argument on the `Section` object, not a second decorator — `@section(...)` states membership only, so there is exactly one place a section's properties are declared.

**Sorting and ties.** The final `tests[]` order is produced by `order_tests()`, sorting on `(section_rank, class_rank, effective_display_order, definition_index)`, where the first two are the grouping tiers just described and the two test-level keys order tests only *within* one class — `definition_index` (the same 1-based definition-order position used for the default, kept even when `display_order` is overridden) is a pure tiebreaker, never the primary key. When two tests land on the same effective `display_order` — whether an override collides with another test's default, or two overrides collide — **this is not an error**; the one defined earlier in the source wins the tie, uniformly, regardless of which of the tied tests (if any) was decorated. For example, five tests in one class with defaults `[1, 2, 3, 4, 5]` where the fifth is overridden to `@display_order(3.0)`: effective values in definition order are `[1, 2, 3, 4, 3]`; the tie at `3.0` is broken by `definition_index` (`3 < 5`), so the original third test displays first, immediately followed by the relocated fifth test, then the fourth: final order `[1, 2, 3, 5, 4]`. This is a deliberate choice, not just a fallback — erroring on ties would work against the grouping use case above, where landing multiple tests on the same or adjacent values is expected, not a mistake.

**Gradescope's own `number` field, retired.** Gradescope sorts `tests[]` for display using each entry's `number` field, falling back to array position only when `number` is absent — confirmed directly rather than from documentation. Since the harness no longer ships a `number` field at all (see "Harness-level fields vs. field decorators" above — retired in favor of `display_order`, which already solved the same ordering problem without a second, independently-settable sort key that could disagree with it), no transform writes `number`, so Gradescope always falls back to array position — which `display_order` already fully controls. The footgun this section used to document (two competing sort keys, silently disagreeing) can no longer occur.

**Execution order is independent of display order — call this out explicitly in author-facing docs.** Because `order_tests()` re-sorts results for display regardless of run order, a test must never depend on another test having already run (state left behind, ordering assumptions, etc.) — standard test-independence practice, but worth stating directly here since `display_order` might otherwise read as implying tests literally run in that sequence.

The same warning has a filesystem half worth stating in the same breath: the submission is copied into `student_dir` **once per run**, not once per test (§8), so anything a test — or the student program it invokes — writes into that directory is visible to every test that runs afterward, in an order nothing guarantees. Once-per-run is the right tradeoff (it is what makes compiling in `setUpClass` viable), but it means `student_dir` is shared mutable state, and tests that assume a pristine copy will pass or fail depending on execution order.

## 5. Reliability requirements

- The harness must **never exit without writing a valid results.json**, on any platform, once an adapter has actually been resolved. Any exception during discovery/execution is caught at the top level; result is `gradable: false` (PL) / `score: 0` with an explanatory `output` (Gradescope) / the generic platform's own equivalent zero/failure state.
- The one exception is **failing to resolve a platform/adapter at all** — a generic deployment missing its required configuration, say. With no known adapter, there's no known location to write `results.json` to in the first place, so this fails fast with a clear error instead of attempting a fallback write.
- A **student-attributable** exception must not abort the run: that test is reported failed with its traceback as output, and the remaining tests still run (standard `unittest.TestResult` behavior).
- A **harness-attributable** exception aborts the run and marks the whole submission ungradable. No partial grade is emitted, because a plausible-looking score produced by broken grading infrastructure is worse than no score: `gradable: false` (PL) / `score: 0` with an explanatory `output` (Gradescope — the platform has no `gradable` equivalent, so a `0` the student will report is the only available signal) / the generic platform's own equivalent failure state. The error is recorded in results.json for the instructor, and the student-facing message says to contact the instructor. **What that record contains is `RunResult.ungradable_reason`, an `UngradableReason`** (§3 `result.py`); what a partial `tests[]` contains alongside it, and how each platform renders both, is §7 item 19.
- **A failed test-module import must halt the run, and reaching that verdict requires an explicit check.** `unittest`'s loader catches the `ImportError` and substitutes a `_FailedTest` placeholder that errors exactly like an ordinary test, so nothing about its arrival distinguishes it from a student-attributable failure. The origin rule below happens to land correctly (the traceback's frames are in the loader, not the submission root), but only incidentally; `collector.py` recognizes the placeholder by name so the rule holds deliberately (§3 `collector.py`). Without it, one broken import becomes a single failed test and the rest of the suite is graded and returned as if it were meaningful.
- **A container killed by the platform's timeout is the one failure no in-process mechanism can report**, since SIGKILL runs nothing — not `runner.py`'s catch, not the emergency writer, not a `finally`. The never-exit rule cannot be honored here, and pretending otherwise would be worse than admitting it. What *is* guaranteed is a trail: `diagnostics.py` writes incrementally to a separate file under the results directory throughout the run (§3), PrairieLearn retains everything under `/grade` in its Jobs Page Report however the container exits (§2), and Gradescope captures stdout the same way — so the last entry names the test that was in flight when the kill landed. This is a diagnostic guarantee for the instructor, explicitly not a grading one for the student: a killed run produces no valid `results.json` and no grade, which is correct.
- **A transform that raises makes the run ungradable, with `phase: "projection"`.** The projection stage runs after every test has finished, so there is a complete `RunResult` to record against, and the normal chain is abandoned in favor of the ungradable one. `UngradableReason.where` names the transform. A course's own transform is course code and this is the same treatment a broken `setUpClass` gets: a fault in grading infrastructure must not produce a plausible-looking grade.
- **A transform in the *ungradable* chain that raises falls through to the emergency writer**, the same as an emitter that raises. There is no third chain.
- **The two-chain shape is what makes the no-partial-grade rule structural.** An ungradable run does not execute the normal chain with a flag set; it executes a different chain (§3 "The output pipeline"), one containing none of the transforms that total, denominate, or fold a score. Nothing on that path can accidentally emit a plausible grade, because the machinery for producing one is not in it.
- **An emitter that raises is the one failure the ordinary path cannot report**, since the machinery that would write the record is the machinery that broke. The never-exit rule above is honored by an **emergency writer on the adapter** (§3 `adapters/`), which hand-builds its platform's minimal shape plus the `UngradableReason` alone — never the `RunResult` — and is itself wrapped with a fixed constant blob behind it. `serialization` is therefore a real `UngradableReason.phase`, but one only ever produced by that writer, never by `collector.py`.

### Attributing an exception

**An `AssertionError` is always a test failure.** An assertion is the instructor deliberately declaring a graded outcome, so there is nothing to attribute — `self.assertEqual(2, 3)` and `self.fail("no submission found")` both fail their test and the run continues. This case is settled first because it is the overwhelming majority of them, and because an attribution rule that reached it would be catastrophic: an `AssertionError` raised by an assertion has frames only in the test file and `unittest`'s internals, never in the submission, so any origin-based rule applied to it would classify every ordinary test failure in the suite as broken infrastructure.

For **every other exception**, the distinction is *not* `unittest`'s own error-versus-failure split. That split tracks whether an assertion was reached, not whose fault the exception was, and the most common non-`AssertionError` in a grading run is *student code raising* — a submission whose `sort()` throws `IndexError` inside `self.assertEqual(student.sort([]), [])` produces an ERROR under `unittest`'s classification. Treating that as ungradable would take the single most common shape of a broken early-assignment submission, refuse to grade any of it, and tell the student to email the instructor.

Attribution is instead by **origin**, and the adapter already knows the submission root (§3 `adapters/` — `/autograder/submission`, `/grade/student`, or the local override):

| Case | Attribution |
|---|---|
| `AssertionError` from anywhere, including `self.fail(...)` | **student** — that test fails, run continues |
| `UngradableError` raised explicitly, from anywhere | **harness** — ungradable, halt |
| Any other exception, with a frame inside the submission root | **student** — that test fails, run continues |
| Any other exception, with no such frame, from inside a test body | **harness** — ungradable, halt |
| Any exception raised outside a test body: module import, `setUpClass`, `setUp`, `tearDown`, discovery, weight resolution, projection, emit | **harness** — ungradable, halt |

Testing *any* frame rather than the deepest one is what makes the common indirect case work: student code calling into the standard library and raising there still has a student frame in the traceback.

**`UngradableError` and `self.fail()` are a matched pair, and author-facing docs should present them as one.** Each declares an attribution the origin rule would otherwise infer, and each exists for the case where inference gets it wrong:

- **`self.fail("...")` — *this is the student's problem, keep grading.*** For a fault the instructor detects without an exception ever reaching the submission: a missing file, an unparseable answer, a submission that never defined the required function.
- **`raise UngradableError("...")` — *this is my problem, stop grading.*** For a broken environment the instructor detects deliberately ("the reference solution binary is missing"), and — the case the frame rule genuinely cannot get right — **a harness fault that happens to occur with a student frame on the stack**: a test calls student code, which calls an instructor-supplied helper, and the helper is broken. A submission-root frame is present, so the origin rule would score a bug in the course's own grading code as a student failure. Raising `UngradableError` from the helper overrides that; the declared type always wins over the inferred origin.

**`UngradableError` derives from `Exception`, not `BaseException`, and that has a documented consequence.** Deriving from `BaseException` — the `SystemExit`/`KeyboardInterrupt` treatment — would make the signal unswallowable by ordinary defensive code. It was considered and rejected as disproportionate: the scenario it protects against is student code calling instructor-supplied code that is itself broken *and* wrapped in a blanket handler, which is not a pattern courses actually write. The ordinary-`Exception` cost is that this swallows the signal —

```python
try:
    result = student.process(data)
except Exception:
    self.fail("your process() raised")      # ← also catches UngradableError
```

— so **author-facing docs state the ordering rule**: in a test that catches broadly, re-raise the harness's own exceptions first.

```python
try:
    result = student.process(data)
except (UngradableError, CrossgradeError):
    raise
except Exception:
    self.fail("your process() raised")
```

Both names appear because both can surface inside a test body. `UngradableError` is the instructor's deliberate signal; `CrossgradeError` is the base class of the harness's own raised errors (§3 `errors.py`), several of which fire during a test rather than at startup — assigning to the read-only `self.grading.weight`, a `self.grading.score` outside `[0.0, 1.0]`, `grading_typo_check` in `"error"` mode. A blanket handler converts any of them into a student failure just as readily.

**Documentation is deliberately the whole mitigation here — no mechanism enforces it.** A backstop was designed and rejected: `UngradableError` would record itself at construction and `collector.py` would halt the run on finding a signal that never reached it, catching the swallowed case for authors who don't follow the ordering rule. It was rejected for breaking ordinary exception semantics in two ways a Python author is entitled to rely on. Constructing an exception would have acquired a side effect, so `UngradableError(...)` would no longer be inert. And catching one would no longer *handle* it — `except UngradableError:` would run the handler and then be overridden, which is not what `except` means in Python. Both costs land on every course that uses the harness correctly, to protect the one that doesn't, and a grading framework that quietly redefines `try`/`except` for its own exceptions is a worse failure mode than the one it prevents. This is the rare case in this spec where a silent failure is accepted rather than engineered out; the mitigation is that the ordering rule appears in author-facing documentation wherever `UngradableError` does.

A `@penalty` test follows the same rule and therefore **deducts nothing on a student-attributable error** — it scores `0.0`, the same as a pass. Taking points for an exception is only defensible when the exception is evidence of the violation the test checks for, and an arbitrary crash is not.

## 6. Open questions / future work

1. **Custom `pl-question-element` design**: not yet started. The PrairieLearn platform model should be pinned now (even though the renderer comes later) so the two aren't developed against a moving target.
2. **Helper methods for common workflows**: no concrete list yet — revisit once enough real tests have been written to see which patterns actually recur often enough to warrant a shared helper, rather than guessing upfront.
3. **HTML diff rendering — presentation direction chosen and kept; the engine underneath replaced.** The original survey (stdlib `difflib.HtmlDiff`, `ocdiff`, `diff-match-patch`, Pygments' `DiffLexer`; demos in `diff-demos/comparison.html`) found that none of them combined the three things student-facing feedback needs — character-level highlighting, visible whitespace, and collapsible context — and a custom renderer was built: `diff-demos/diffview/diffengine.py`, plus prev/next navigation, approved as the direction (`diff-demos/diffview/diffview.html`). The presentation half of that decision stands unchanged and is now specced as `diff/render.py` (§3).

    **What was wrong was treating that survey as also settling the engine.** The libraries were rejected on *presentation* features, and "stdlib-only, no dependency" was then carried over as a virtue it had not earned (§3 "Python version"), leaving `difflib.SequenceMatcher` doing the actual comparison. That has worst-case behavior nobody had measured: character-level diffing is quadratic, taking 9.2s on a single 8,000-character line and 37.8s at 16,000 — past PrairieLearn's default 30s timeout on *one line* of student output. A per-line length cap does not bound it either, since 2,000 changed lines of 500 characters each take 58s with every line under the cap.

    Resolved by splitting the layers: presentation stays custom, comparison moves to `diff-match-patch` (§4 "Diffing student output"). The same cases become 0.000s and 0.012s respectively, and `Diff_Timeout` supplies, already vetted, the work budget that would otherwise have been hand-written. `myers` was evaluated and rejected: its implementation copies the full accumulated edit history at every step of every diagonal, making it roughly O(D²·N) rather than the O(ND) Myers actually is, so wholly-wrong output — the single most common failing submission — takes 83.5s at 1,000 lines where `difflib` takes 0.000s. That is a verdict on the package, not the algorithm. `ocdiff` is ruled out separately and permanently by §3's pure-Python constraint.

    Still provisional: the name `diffview`, and the move of the prototype under `crossgrade/` with real expected-vs-actual input rather than the hand-built examples in `diff-demos/diffview/examples.py`.
4. **PrairieLearn's 1MB `results.json` limit (§2) — strategy resolved; two constants pending real student data.** Exceeding the limit is not a degraded outcome but a total one: PrairieLearn reports an error and the submission gets no grade (§2). Four mechanisms, in the order they apply.

    **Ship structure, not markup.** The original framing assumed rendered HTML would be transported. It should not be: HTML expands its input 5–9× before JSON escaping, and 81% of the bytes in a rendered diff are markup rather than content. PrairieLearn's schema is ours (§2), so it receives the diff model and the element renders it; only Gradescope, whose `output` is a mandated string, receives HTML (§3 `targets/`).

    **Compress with lzma, and only when the payload would otherwise not fit.** Lossless reduction always precedes lossy reduction. The codec is not interchangeable: zlib's 32KB window cannot see across two large fields, so it charges nearly full price for the expected output alongside the student's (122KB vs 61KB at 2,000 lines × 200 chars); lzma's window spans both and **deduplicates them, making the entire expected output cost +104 bytes** on a real 447-line transcript. That is 2.3× better and removes any temptation to omit the expected output to save space. Compression is applied whole-document, the encoding is recorded in `results.json`, and a decoder ships with the harness (item 6) since PrairieLearn allows downloading a student's `results.json`.

    **The payload cost of precomputed diffs is real but small.** A diff is an expansion of its inputs, so shipping one costs 3–17× raw output when each test is compressed in isolation. That is not how `results.json` is written: compressed as one document, cross-test similarity — every test in an assignment produces the same *shape* of output — cuts the gap to 2.7×, because diff metadata is more repetitive across tests than the output is (6.8× cross-test gain vs 2.2×). In absolute terms a 20-test assignment with **every** test failing at ~2,235 lines each is **33KB, about 3% of the budget**. The ladder below is therefore a backstop against unbounded output, not a routine path.

    **The degradation ladder.** Baseline: failing tests carry their full diff, passing tests carry name, earned and maximum fractions, and status (§4 "Diffing student output"). If that does not fit: **(1)** compress; **(2)** round-robin **by bytes**, dropping whole failing tests' output until the rest fits — a test that loses its output degrades into exactly the shape a passing test already has; **(3)** only if a single test alone still exceeds the budget, truncate within it *from the end*, preserving the prefix.

    Two things the ladder deliberately does **not** do. It never drops interior unchanged context, which was the obvious first cut and is the wrong one: on a real Battleship transcript, ±3 lines of context saves 640 bytes and leaves a student unable to tell which turn, whose board, or which phase they are looking at. A test whose context has been stripped contributes nothing actionable, so dropping *whole tests* and keeping the remainder intelligible strictly dominates. And it never drops structural fields — name, score, status are ~200 bytes per test (roughly 5,000 tests per megabyte) and they are the grade itself.

    **Still open, and deliberately not guessed at**: the truncation depth at rung 3, and the size multiple plus repetition count `diff/trim.py` requires (§4). Both are thresholds that want real student output to calibrate against; both are cheap to change later, unlike the structure above.

    **Two parts of this item have since been pulled out of it, and one premise it does not state has been identified.** The ladder is no longer something PrairieLearn does — it is `PLCodingAssignmentEmitter`, which a course opts into, because every rung is a lossy decision about diffs and PrairieLearn grades plenty of work that has none (§3 `targets/`). The compression and size-limit mechanisms are being generalized to every platform and made switchable, as item 18. And the premise: **all of this assumes the custom element of item 1.** Shipping structure rather than markup assumes a renderer that understands the structure, and compression assumes one that can decompress — which PrairieLearn's default external-grader renderer cannot. The strategy above is contingent on item 1 in a way the four mechanisms do not admit.
5. **Golden-file/snapshot comparison of results.json — deliberately deferred, with the enabling constraint locked in now.** Two plausible consumers: the harness's own tests (given a fixed `RunResult`, a chain plus its emitter produces exactly these bytes — cheap and high-value, since transforms are pure and emitters are deterministic), and a course author's CI (`fixtures/off_by_one` yields 3/5 with tests 2 and 4 failing, catching the case where editing one test silently changes another's outcome). What's not decidable yet is the comparison itself: whole-file exact match is brittle in ways that need real output to judge — tracebacks in `output` carry line numbers that shift whenever the instructor edits the test file, which is exactly when a spurious diff is most costly, and the HTML diff renderer (item 3) can emit a great deal of markup into a field meant for human eyes. A usable feature needs a normalization/masking layer, and *what to mask* is the entire design problem. The plausible alternative — comparing a projection instead (per-test `name → (status, score)` plus the submission total), stable by construction and probably closer to what an author actually cares about — isn't a golden file at all but a small assertion API. Choosing between them before seeing what real results.json noise looks like would be guessing. **What is settled now**: output is deterministic by default (§3 `targets/`), which keeps either path open and cannot be retrofitted cheaply later.

6. **Local-development command surface — shape, behavior, and whether it should exist at all.** §3 "Local development workflow" writes its examples as a `crossgrade local` subcommand, but that spelling was never argued for, only assumed while working out the underlying capabilities. The prior question is whether a dedicated CLI earns its place: `python -m crossgrade` with a root override already covers both producing a results.json and debugging under a launch configuration, since every local run now goes through the harness entrypoint (editor test-explorer integration having been dropped — §3 `testcase.py`). What's genuinely left over is scaffolding (copy the fixture tree, create `results/`, report where things landed), the debug escape hatches, and — new since this item was written — **a decoder that takes a `results.json` path and writes out its decompressed contents** (item 4), which an instructor needs because PrairieLearn lets them download a student's `results.json` and lzma-compressed fields are not readable by eye. That third capability shifts the balance slightly toward a real command surface: scaffolding and debugging are both things an instructor does *while developing*, but decoding is something they do while *supporting a student mid-term*, at a moment when "copy this three-line script" is a worse answer than a command that already exists. Enough for a small CLI, or possibly just flags on `python -m crossgrade`, or a documented three-line script instructors copy. The case for folding it into `python -m crossgrade` is stronger now that nothing else drives a local run. Worth deciding before writing `local.py`, since the answer determines whether that module is a command or a library function.

    Two specific behaviors, one settled and one still open:

    - **Precedence between CLI flags and environment variables — settled, conditional on there being flags at all: the conventional order, adopted verbatim.** Highest to lowest: command-line flags, then environment variables, then a config file (if one ever exists), then built-in defaults. This is what AWS CLI, kubectl (`--kubeconfig` over `KUBECONFIG`), Docker (`--host` over `DOCKER_HOST`), Terraform (`-var` over `TF_VAR_`), and git all document, and the organizing principle behind it — narrower and more deliberate scope wins — lines up with how the harness already splits these channels: env is how a *platform* configures a run (container entrypoints, a launch configuration's environment block), flags are how a *human* configures one invocation. The known exceptions to this convention, where env deliberately outranks flags (`NO_COLOR` and similar), all involve an operator overriding a hardcoded script, which nothing here does. No conflict arises in production either way, since the deployed entrypoints pass no flags.

        One consequence to honor rather than discover later: **boolean flags need both polarities.** With `CROSSGRADE_DEBUG=1` set in an instructor's launch configuration and flags outranking env, `--no-catch` alone can't express "not this run" — there must be a `--catch` to turn it back off, or env silently wins for that setting and contradicts the stated order. Separately, the §3 `runner.py` safety gate (the catch can't be disabled unless a root override is in effect) is a hard constraint, not a precedence rule: it applies regardless of which layer asked.

    - **`--submission` supplied alongside `--platform prairielearn`.** The overlay is Gradescope-only by design, since a PL submission isn't necessarily a directory (§3). Accepting and ignoring it would be the quietest possible wrong answer — an instructor believing they swapped in a broken submission while grading the one already in the fixture. It must be a hard error, whatever the surface ends up being.

7. **Verifying the two Gradescope surfaces the ungradable projection rests on.** The projection itself is settled (§7 item 19, §3 `targets/`), and one of its two premises is confirmed empirically: an instructor *does* see tests marked `visibility: "hidden"`. Two remain. **Is `stdout_visibility: "hidden"` visible to an instructor in the web UI?** The docs say it is: "anything printed to standard output is recorded and only shown to instructors, for debugging purposes," and the visibility key controls *when students* additionally see it. That is the documented reading and the design proceeds on it — **but it is still the documented reading, not an observation**, which is the same evidence class that made `extra_data` wrong: `extra_data` also read as instructor-reachable in the docs and turned out to render nowhere. So the probe is still worth running (a probe autograder emitting a static results.json; `gs-extra-data-probe/` is the existing one and needs a one-line edit). The answer does not change the design: if instructors cannot see hidden stdout, the stdout channel simply falls back to being the backstop for an emergency-writer failure, which is the reason it is there regardless. **And which `output_format` best renders a traceback** in the synthetic entry — `text`, `md`, or `ansi` — is a question to settle against real crash output while writing the Gradescope chain, not against a mock now.

8. **How PrairieLearn renders `@penalty` and other point-denominated feedback.** The settled Gradescope rendering for a penalty test is `Failed −X points` on failure and `Passed` on a pass (§4 "What a test is worth"), which is straightforward there because Gradescope's results.json carries real points. PrairieLearn's does not — the harness emits a `0.0`–`1.0` fraction and PL's point value lives in `infoAssessment.json`, outside anything the grading container can see. So the PL-side wording of the same feedback is genuinely undecided: a percentage (`Failed −10%`), a fraction of the question, or something the element computes from data the harness doesn't have. This belongs to the custom `pl-question-element` design (item 1) rather than to the projection, and is recorded here so it isn't mistaken for settled by the Gradescope half being settled.

9. ~~**Precedence between `message` and Gradescope's per-test `output`.**~~ **Dissolved — see §7 item 20.** The question presupposed two writers to one surface: a harness-level `message` a test sets, and a Gradescope `output` string the output stage composes. Neither premise survived. The per-test `message` is retired (§4 "Harness-level fields vs. field decorators"), and `output` is a slot on `GradescopeModel` that `to_gradescope()` fills — not a field a test assigns. There is one writer, so there is no precedence to arbitrate. Recorded as dissolved rather than deleted, because "which of these two wins" was the wrong question and the reason it was wrong is the point.

10. **Whether Gradescope enforces any `results.json` size limit — unverified.** *(The emit-stage reduction policy itself is settled and is not part of this item: PrairieLearn runs the §6 item 4 ladder, Gradescope runs nothing, and if a Gradescope ceiling turns up the stage already exists and needs a constant. See §3 "The output pipeline.")* No limit has been hit in practice across prior use, and none is documented. That is evidence, not a contract, and it is recorded here as an observation rather than folded into §2's platform facts, which are reserved for things actually verified. The asymmetry it produces is load-bearing in item 4 — PrairieLearn has a hard limit and an escape hatch (our own schema, so structure rather than markup, plus compression), Gradescope has neither a known limit nor an escape hatch (`output` is a mandated string the platform renders) — so if a Gradescope ceiling does turn out to exist, item 4's Gradescope half needs revisiting, not just a constant adjusted.

11. **What to call the two routes through `targets/`, now that a bundle's name has to signal lock-in.** This is a *naming* question with a real design consequence behind it, so it is worth stating precisely rather than as "pick a word."

    There are two ways a course can use the output pipeline (§3). **Route A** — adopt a shipped bundle: use `GradescopeSubmissionData`, `GradescopeGradingFields`, `gradescope_standard()`, and `GradescopeTestCase` as they come. Zero ceremony, and the suite is tied to Gradescope, because the field names in the course's own tests are Gradescope's field names. **Route B** — declare a data model of the course's own and write one chain per platform. More setup, and the tests are portable.

    Route A's names are settled: they carry the platform's name, which is exactly the signal wanted — writing `GradescopeSubmissionData` in your own test suite should read as a commitment. What has no name is **Route B**, and it needs one because it is the route the harness's own goal (§1) points at, and it currently has to be described in a sentence every time. Candidates run from the plain ("portable data model," "your own model") to the structural ("the model-first route"). Also unresolved: whether the shipped Route A pieces should be *documented* as examples of Route B rather than as the default, since reading them is the fastest way to learn how a chain is built.

    Deliberately not decided now. Naming this well needs the author-facing documentation to exist first — the name has to work in the sentences that will actually use it, and none of those sentences are written.

12. **Section-tier aggregation mechanics.** That there *is* a section tier is settled: `clamp_section_pools()` and `sum_section_pools()` are transforms in the shipped chains (§4 "Totalling the score"), a `Section` may carry its own `extra_credit_ceiling`/`penalty_floor`, and `TestCaseResult.section` records membership (§3 `weighting.py`). What is not worked out is the arithmetic in the middle. Concretely: does a section's subtotal get clamped before or after its own extra-credit and penalty pools are folded in; does a section without a declared `weight` (pure grouping plus caps, §4 "What a test is worth") participate in the same transform at all or need a separate one; what intermediate model carries per-section subtotals between `sum_section_pools()` and `roll_up`; and whether a section-level cap and the run-level cap of the same name compose or the narrower simply wins. Each has a defensible answer and none of them is forced by anything already decided, which is why guessing now would just create something to unpick.

13. **Whether `policy.py` still earns being a module.** `CrossgradePolicy` now holds one setting, `grading_typo_check` (§4 "Run-scoped behavior config"), the four numeric bounds having moved into transform arguments. The registered-singleton machinery behind it — `__init_subclass__`, a module-level registry, a discovery-time resolution and at-most-one check, plus an entry in `CrossgradeTestCase.__init_subclass__`'s misplacement guard — was justified by holding five run-scoped values and is a lot of apparatus for one. The alternatives are keeping it exactly as is (the machinery is written once and the class is the obvious place for the *next* behavior setting), collapsing it into a plain module-level constant a course overrides some other way, or folding the setting somewhere it already fits. Worth deciding before implementation, and not before, since a second behavior setting appearing would settle it immediately.

14. ~~**Whether the active platform is exposed to test code at all.**~~ **Resolved — see §7 item 26.** It is exposed, as a module-level read-only string. Answering it turned out to require settling how a course's code is organized per platform at all, and the `platforms/` package, per-platform chain selection, and section overriding all arrived with it.

15. **What happens to a skipped test.** `unittest.skip` and its conditional relatives are ordinary Python that any course can already write, and nothing in this spec says what one does to the run. Three things need answers and none is forced by the others: whether a skipped test appears in `RunResult.tests` at all, what `status` it carries if it does, and — the one that matters — what it does to the `1.0` pool it was resolved a share of at discovery (§4 "What a test is worth"). Weight resolution happens before the first test runs, so a test skipped at *run* time has already been counted; treating it as a zero silently costs the student its weight, and dropping it silently rescales everyone else's. This became reachable rather than theoretical once §7 item 26 made platform-conditional skipping something an author would plausibly write.

16. **The input reshaping hook, and whether `platform_input` should exist as a name.** `self.data` and `self.submission_history` are read-only, so a course that wants Gradescope's ISO timestamps as `datetime` objects — or wants its own `data.json` conventions renamed to match their Gradescope equivalents — has to copy the converted values somewhere else, and now two things claim to be the same fact. The `setUpClass` workaround has the same duplication plus a worse one: the reshaping is hidden in a base class instead of sitting in a stated place, and it runs per class rather than once per run. Where the reasoning got to: **the hook is axis 1's mechanism pointed at input instead of output** (§4 "The four axes") — a course-declared type, a generic mixin, a registered singleton, populated once at the discovery-time moment `self.submission` already is, with the raw per-platform mixins staying as *what the hook reads* rather than being replaced. What is unsettled is the attribute, its type, and whether a uniform `platform_input` name buys anything once the hook's output is a course-defined type on a course-controlled attribute. Two concessions to carry in: PrairieLearn's `data.json` is course-populatable (§7 item 2), so "the same information under different names" does have real instances even though the *platform-provided* fields barely overlap; and read-only input genuinely does force duplication, which was the argument against a hook and turned out to be the argument for one.

17. **`branch()` — a projection transform that selects among alternatives by predicate.** Shape: `branch((pred, transform), ..., otherwise=None)`, raising `UngradableError` when no predicate matches and no `otherwise` was given. It was proposed to let one chain serve every platform, and §7 item 26 removed that motivation by selecting chains per platform instead. It survives on *data-dependent* branching — a projection that varies on something in the `RunResult` rather than on ambient configuration — but no concrete case has been written down, which is what the design needs before the shape is fixed. Two constraints already identified: every arm must share input *and* output type, or `Transform[A, B]`'s composition checking (§7 item 22) degrades to a union at the branch; and if arms may produce different platform models, `branch` has to be terminal in its chain so no union ever flows onward to an emitter.

18. **Emitter output size limits, and compression, as general features.** Both are currently PrairieLearn-shaped and neither should be. **A maximum output size belongs to every platform**, configurable per platform, with exceeding it a loud failure rather than a silent one — on PrairieLearn today it is silent and *total*, since the platform reports an error and the submission gets no grade (§2). This is also where a Gradescope ceiling would live if one turns out to exist, which §6 item 10 anticipated needing somewhere to put. **Compression should be a toggle, not a PrairieLearn behavior**, and the reason it cannot simply be switched on is that it presumes a renderer able to decompress: PrairieLearn's *default* external-grader renderer cannot, so lzma-encoded fields are only safe for a course shipping its own element (item 1). Worth noting that this constrains item 4 more broadly than the compression rung alone — "ship structure, not markup" leans on the custom element too — so item 4's strategy is contingent on item 1 in a way it does not currently say. The feature itself is well established and a course should not have to rebuild it.

19. **Which adapter serves a course-declared platform.** `platforms/__init__.py` lets a course declare a platform the harness has never heard of (§3 "The course's `platforms/` package"), and the course supplies its schemas, sections, projections, emitter and tests — but not the adapter, which is the one piece the harness still owns (§3 "Platforms"). `GenericAdapter` configured from the environment is the obvious answer and may well be the whole answer, but nothing states it, and it interacts with two things: whether `generic` remains a platform in its own right once platforms are course-declared, and whether the root-override rung of §3 `__main__.py`'s precedence — which selects a platform *by* re-rooting its adapter — has any meaning for a platform whose adapter is configured rather than fixed.

20. **How the shipped `crossgrade/targets/*` pieces relate to a course's `platforms/<name>/` modules.** `targets/gradescope.py` ships a platform model, transforms, `gradescope_standard()`, an emitter, and the `TestCase`-facing mixins; `platforms/gradescope/` is where a course puts its own. Whether the shipped chain is re-exported as a default a course inherits by writing nothing, wrapped, or replaced wholesale — and what a course's `projections.py` must export for the harness to find it — is unstated. Related to item 11's naming question, since "adopt the bundle" versus "write your own" is the same fork seen from the other side.

21. **Detecting duplicate test-method names across platform directories.** §3's placement rule ("a test belongs in a platform directory only if it cannot run at all elsewhere") is the real defence against copy-paste drift, and it is documentation. A discovery-time check — the same method name appearing under two platform directories — would catch the case where the rule was ignored, in the same spirit as `grading_typo_check`'s runtime backstop. It needs a switch to turn off entirely and a way to exempt specific tests an author deliberately named alike, and what those look like is the open part.

## 7. Resolved questions

1. **`None`-omits-field vs. platform-required fields — resolved.** The root cause was overloading `None` to mean two different things — "leave this out" and Python's ordinary "no value," which already has a fixed JSON meaning (`null`) the old rule was quietly taking away from every field in the system. The fix: a dedicated `Omit` sentinel and `Omittable[X]` type (§4 "Omitting a field") now carry the "leave this out" meaning, freeing `None` to mean real JSON `null` again. `score` (§2's one confirmed hard requirement) is declared on each platform model as plain `float`, never wrapped in `Omittable[...]`, so omitting it is a static type error, not just a documented footgun. That only helps when a type checker is running, so the harness also folds an explicit `score = None` into the same computed-default fallback used when `score` was never touched at all — `collector.py` itself, for each test's `self.grading.score` (`1.0`-on-pass/`0.0`-on-fail, inverted for `@penalty` — see item 16). *(The submission-level half of this item is superseded by items 20 and 21: there is no course-declared score field left to omit, and the total reaches the platform model through `fold_total()`.)* See §4 "Omitting a field: `Omit` and `Omittable[X]`."
2. **PrairieLearn visibility semantics — resolved.** PrairieLearn does not expose due date, publish state, or submission history to the grading container by default — the platform deliberately isolates each part of an assignment. `data.json` is available to inject arbitrary course-author-defined info into (and `serverFilesCourse/` could carry shared config), but nothing standard carries due-date/publish-state today, and requiring course authors to hand-populate it is unrealistic to rely on.
   - Consequence: `visibility: hidden` and `visibility: visible` are fully supportable on PrairieLearn now — they're static per-test flags our custom element can honor with no external context.
   - `visibility: after_due_date` / `after_published` are **not supported by default** on PrairieLearn. Treat them as Gradescope-only for now (same status as `@leaderboard`), rather than building speculative support for a data.json convention nobody will populate. If this is ever needed, it would require us to explicitly define and document a required `data.json`/`serverFilesCourse` field (e.g. injected via a course's `server.py` `generate()`/`file()` hooks) — a deliberate future decision, not an assumed default.
   - What was still open — whether the harness should do anything (error, warn) when a course author sets `after_due_date`/`after_published` on a PL-targeted test — is resolved by a general rule §4 settled afterward: the harness never validates field *values* (only key typos, via `grading_typo_check`, and only for `self.grading`; see §4 "Compound values: no presupposed shape" and `visibility`'s plain `Omittable[str]` typing, not a `Literal`). So no special-casing is needed: the value just serializes through like any other field. What the (not-yet-built) `pl-question-element` does with an unsupported value is properly scoped to §6 item 1, not this one.
3. **`data.json` → internal submission model — resolved: no cross-platform normalization.** PrairieLearn's `params`/`correct_answers`/`submitted_answers` structure has no Gradescope equivalent at all — Gradescope submissions are always just files, never a platform-supplied JSON blob describing question data — so there's no "other side" to normalize against, and building one would just wrap a PL-only concept in unneeded generality. Resolved instead by shipping ergonomic, per-platform, *unnormalized* access: `self.data` on `PrairieLearnTestCase`, a `TypedDict`-typed read-only dict loaded once from `/grade/data/data.json` — see §4 "Platform-provided input data: `self.data` and `self.submission_history`". This also resolves item 8 below, and its Gradescope-side counterpart, item 7.
4. **Per-class custom `F` alongside a shared submission-field schema base — resolved.** The root cause was `self.submission` being declared through `CrossgradeTestCase`'s own generic parameters in the first place — any shared base fixing one parameter (`S`) while a subclass wants to vary the other (`F`) forces two incompatible instantiations of the same generic class into one MRO, no matter what the parameters are named. The fix: `self.submission` is no longer part of `CrossgradeTestCase`'s generics at all. It's backed by a dataclass (`RequiredSubmissionFields`, extended per-platform and discovery-time singleton-registered — see §3 "Platforms" and §4 "`self.grading` vs `self.submission`") rather than a `TypedDict`-typed dict, attached to `CrossgradeTestCase` automatically with no per-`TestCase` inheritance required, and — when a course wants its custom submission fields statically typed — via a separate, unrelated generic mixin (`SubmissionData[Sub]`) rather than a second parameter on `CrossgradeTestCase` itself. Two different generic classes, each instantiated once, don't conflict with each other under multiple inheritance, so `F` and `Sub` vary completely independently with no ceremony required for the common case. See §4 "`self.grading` vs `self.submission`" and "Typing `self.submission` to a course's specific schema."
5. **Typo safety for freeform dynamic fields — resolved.** `self.grading`'s bracket side stays freeform at runtime (§4, any key settable with no declaration, unlike `self.submission`'s declare-before-use model), but is now typo-checkable without giving that up: that side is statically typed as `Grading[F]`, where `F` is a `TypedDict` (`GradingFields` by default) that platforms and course authors extend by inheritance for their own fields — see §4 "Typed access via `Grading[F]`". (`self.grading`'s other side — the harness's own fixed fields, dot-accessed — was later split out entirely; see item 10 below. It needs no typo-check of its own, being ordinary attribute access.) A misspelled bracket-side key (`self.grading["outpt"]`) is flagged by any IDE/type checker built on mypy or pyright, for platform-shipped and course-custom fields alike, in one unified namespace. A runtime "did you mean" backstop (§4, same section) also catches it when no type checker is running, defaulting to a warning, configurable via `grading_typo_check: Literal["warn", "error", "off"]` on the run's `CrossgradePolicy` (env vars were considered and rejected: Gradescope has no way to inject one without rebuilding the image, and it would sit far from the code it governs — see §4's "Runtime backstop"). Where that attribute lives was itself an open question for a while — first on `CrossgradeTestCase`, then on an `AssignmentSchema` base — and is now settled; see item 15 below.
6. **[Hypothesis](https://hypothesis.readthedocs.io/en/latest/) compatibility — resolved: `is_minimal_failing_hypothesis_example()`.** `setUp`/`tearDown` (and so `self.grading`) run once per `unittest` test call, not once per Hypothesis example — a `@given`-decorated test body is what runs many times *inside* that one call, once per generated example plus extra calls during shrinking, all against the same `self.grading` object. Confirmed empirically: an `.append()`/`+=` inside such a body accumulates one entry per internal call, not per logical example — a 20-example failing property produced 46 total invocations and a `self.grading` text field (then named `output`) polluted with 22 entries, including large unshrunk intermediate values, before the search settled on the minimal counterexample. Naive mid-test mutation (§4 "Resolution rule") is therefore unsafe to use unguarded inside a Hypothesis-driven test body.

    The fix needs no new `self.grading`/`self.submission` mechanism — only a predicate course authors gate their own mutations behind: `is_minimal_failing_hypothesis_example()`, a thin wrapper living in its own module (e.g. `crossgrade/hypothesis_support.py`, imported only by courses that use Hypothesis — not a core harness dependency) around `hypothesis.control.current_build_context().is_final`. That attribute isn't in Hypothesis's public `__all__`, but it's the exact mechanism the fully public, documented `note()` function and the public `stateful` testing module both rely on for the identical "this is the call worth reporting" concept — a stable pattern Hypothesis's own public features depend on, not a fragile accident.

    ```python
    from crossgrade.hypothesis_support import is_minimal_failing_hypothesis_example

    @given(st.integers())
    def test_property(self, x):
        result = compute(x)
        if is_minimal_failing_hypothesis_example():
            self.grading["counterexample"] = f"x={x}, result={result}"
        self.assertTrue(check(result))
    ```

    Confirmed empirically: on an all-passing property, the predicate never returns `True`, so gated mutations never fire — zero shrink noise, `self.grading` keeps whatever default the course author set. On a failing property, it fires exactly once with the call's arguments already at their fully-shrunk minimal values (`x=100` for a property that fails at `x >= 100`, not any of the larger intermediate values tried during shrinking).

    **Exactly three things make it return `True`** — exhaustive, grep-verified against Hypothesis's source (only three call sites in the whole package set the underlying flag):
    1. **The final replay of each distinct minimal/shrunk counterexample a failing property reports** — the intended case. Usually fires once, but can fire more than once per test call if the property fails in more than one distinct way: Hypothesis's default (`report_multiple_bugs=True`) collects and reports multiple distinct failures from one run, each getting its own final, shrunk replay.
    2. **Every explicit `@example(...)`-decorated call, regardless of whether it passes or fails.** This is the one real footgun in the name: an author using `@example(...)` for a known edge case would see the predicate return `True` on a call that passed. **Course guidance: don't use `@example(...)` on a harness-graded `@given` test.** If a specific input needs its own dedicated, always-reported check, write it as an ordinary (non-Hypothesis) test method instead — that gets "always report this case" directly, without routing it through a predicate whose name promises "failing."
    3. **A `@reproduce_failure(...)`-decorated replay** (Hypothesis's mechanism to deterministically re-run one specific previously-recorded failure, for local debugging, given the failure's data blob). Not a realistic path for course-authored tests: reproducing a specific student's earlier failure this way needs that blob, which the harness has no mechanism to capture from a graded run and hand back to the instructor — so there's no route to a student's next submission ever hitting this. Documented here for completeness, not because it's expected to occur.

    **Risk carried forward**: the predicate depends on a Hypothesis attribute outside its public `__all__`. Mitigate by pinning a tested Hypothesis version range in the harness's dependency metadata and adding a harness regression test asserting this exact `is_final` behavior across cases 1–3 above, so a future Hypothesis release that changes it fails loudly in harness CI rather than silently corrupting grading output on a live submission.
7. **Gradescope prior-submission data — resolved.** Exposed as `self.submission_history` on `GradescopeTestCase`, loaded once from `/autograder/submission_metadata.json` ([docs](https://gradescope-autograders.readthedocs.io/en/latest/submission_metadata/)) — same mechanism, and same reasoning, as PrairieLearn's `self.data` (§4 "Platform-provided input data: `self.data` and `self.submission_history`"; item 3 above). Common use case is student-side rate-limiting (counting only attempts where `previous_submissions[].autograder_error` is false). Not exposed on PrairieLearn, which has no equivalent file to read (see the PL visibility item above).
8. **Easy access to PL's `data.json` — resolved.** `self.data` on `PrairieLearnTestCase` — see §4 "Platform-provided input data: `self.data` and `self.submission_history`" and item 3 above.
9. **`subTest` handling — resolved: not supported; document against using it.** The scenario that would motivate `subTest` — one logical test exercised against several inputs — is already the shape Hypothesis (item 6 above) and a hand-rolled input loop both cover, and for that shape the wanted behavior on a failing input is plain `unittest`'s default: stop and report the first failing input, not `subTest`'s actual value proposition of continuing past a failure to collect and report every failing subcase independently. Since that continue-past-failure behavior isn't wanted, there's no reason to build what distinct-entries support would have required (each subTest getting its own independent grading-like state, a synthetic `display_order`/`definition_index` for data-driven subcases with no source line to anchor to, hooking `unittest`'s `addSubTest`). **Decision: `subTest` is not a supported harness feature — no special-casing for it anywhere in `collector.py`, and author-facing docs should say plainly not to use it in a harness-graded test.**

    **Still open, deferred to post-implementation**: nothing stops a course author from using `subTest` anyway — the harness has no runtime guard against it, only documentation advising against it — so once the harness exists, empirically verify what actually happens to a `subTest`-using test's `tests[]` entry (does ordinary `TestResult` handling see it as one pass/fail for the outer method, or does `unittest`'s own `addSubTest`/`addFailure` interaction produce something confusing, e.g. only the last subTest's failure surviving) and record the actual behavior in the docs alongside the "don't use this" guidance, rather than leaving that guidance unsubstantiated.
10. **Harness-level decorator vocabulary — resolved: most of `gradescope-utils`' decorators were promoted to harness level without independent justification; only the ones with real harness behavior earned that status.** The original field-decorator table (§4) took `gradescope-utils`' entire vocabulary (`weight`, `number`, `tags`, `visibility`, `hide_errors`, `name`, `output`, `status`) and shipped all of it as harness-core `field()` instances, on the unexamined assumption that anything `gradescope-utils` had was worth generalizing — quietly reintroducing Gradescope-specific bias into what was meant to be a platform-neutral core (§2 "Asymmetry this creates"). Resolved by a concrete test, applied field by field: **does `collector.py` itself compute or act on this field, independent of platform, or does it exist purely to be copied into one platform's wire format?** (See §4 "Harness-level fields vs. field decorators" for the full breakdown.)
    - **Stay harness-level**, now dot-accessed on `self.grading` like `self.submission`'s own fields: `score`, `name`, `output`, `hide_errors`, `display_order`, `status`, and the field for what a test is worth. (`output`, `hide_errors`, and the `message` that briefly replaced `output` have all since been retired from this list — see item 20.) (`output` was later retired from this list too, on this item's own test — it named a Gradescope field and carried no format contract — and replaced by `message` and `diff`; see §4 "Harness-level fields vs. field decorators" and "Diffing student output.") That last one was briefly renamed to `max_points` on the reasoning that `score`'s computed default needed *some* "points possible" concept and that Gradescope's calling it `weight` was not itself a justification. Item 16 later removed the points concept entirely, and the field is `weight` again — now meaning a fraction of its enclosing scope rather than `gradescope-utils`' points, which is why the collision is caught rather than merely tolerated (§4 "What a test is worth").
    - **Retired outright**: `number` — no computed behavior ever existed for it, and everything it did (a display label, and Gradescope's own optional sort key) is already covered by `display_order`, the harness's own, non-`gradescope-utils`-derived answer to ordering. Keeping both was already a documented footgun (two sort keys that could silently disagree); removing `number` resolves it by elimination.
    - **Moved to the Gradescope platform, keeping full ergonomics**: `tags`, `visibility` — declared on `GradescopeGradingFields`/`GradescopeSubmissionData` *and* given `field()`-produced decorators the platform exports (§4 "Platform-shipped fields get decorators too"). They were briefly demoted to declaration-only, on the reasoning that they'd take `leaderboard`'s "no presupposed shape" treatment; that was wrong, since both have perfectly well-defined shapes and the treatment exists for compound values that don't. Being platform-specific determines where a field is declared, not whether it gets a decorator.

    `self.grading` itself becomes a hybrid to carry this split: harness-level fields via attribute access, everything else (course-custom fields, and now Gradescope's `tags`/`visibility`) via the pre-existing bracket-accessed `Grading[F]`/`TypedDict` mechanism (item 5 above). `field(name)` is unaffected as a decorator-authoring mechanism — it still produces every method-level decorator uniformly; only where the seeded value ends up (an attribute vs. a dict item) changed, decided by field name, invisibly to whoever writes `field("...")`.

    **Course-facing documentation must state the distinction plainly** — which fields are harness-level (fixed, dot-accessed, identical on every platform) versus field decorators/plain fields (platform-specific or course-custom, bracket-accessed) — since the two now genuinely behave differently, not just conventionally differently.
11. **`score_field` — resolved: removed from `CrossgradeTestCase`, folded into each serializer's own responsibility. Superseded by item 21** — there is no fold-in field on any schema now, since the total is written into the platform model by `fold_total()` (§4 "Totalling the score"). The reasoning below is kept for the road it traveled. It only ever mattered for a generic deployment's custom vocabulary — Gradescope's and PrairieLearn's schemas both hardcode a field literally named `score` (§2), so neither platform's serializer ever needed it configurable. `collector.py` now computes one platform-agnostic quantity, `RunResult.total_score` (each test's resolved `score` times its effective weight, summed), with no notion of which `self.submission` field it belongs in; each serializer decides that for itself — hardcoded to `.score` for Gradescope/PrairieLearn, a `PseudoField[str]` on the deployment's schema for the generic platform (item 17) — and performs the same `None`-folds-to-default fold-in `score` itself already used (item 1 above), plus the `score_floor`/`score_ceiling` clamp and whatever unit conversion its platform needs. That last step flipped sides when item 16 replaced points with fractions: PrairieLearn, which used to divide by the run's total points to reach its required `0.0`–`1.0` score, now converts nothing at all, and Gradescope, which used to need no conversion, now multiplies by its `max_points` pseudo-field (itself since retired — item 23).
12. **Penalty tests — resolved** (was §6 item 9: point-deducting tests for a violated constraint).
    - **No sign-flip logic anywhere in the harness.** `max_points` stays non-negative, always — it's the same "points possible" value used for `score`'s computed default and for `total_score`/the PrairieLearn fraction conversion (§4 "Totalling the score"), and letting it go negative would corrupt both. A penalty test sets its own score directly in the test body instead, the same dynamic-override mechanism non-binary partial credit already uses:
      ```python
      @max_points(2)
      def test_no_banned_imports(self):
          if uses_banned_import(self.submission):
              self.grading.score = -2
          self.assertFalse(uses_banned_import(self.submission))
      ```
      **Superseded by item 16, which added a `@penalty` decorator after all.** The reasoning above — that the dynamic-override escape hatch already covered penalties, so no dedicated mechanism was warranted — held only as long as nobody looked closely at the pattern it was endorsing. The violation condition is stated **twice** in those five lines, once to set the score and once to assert. Edit one and forget the other and the test reports a failure while deducting nothing, or deducts on a pass; both are silent wrong grades from an edit that looks local and correct. The decorator states the condition once (§4 "What a test is worth"), and the no-sign-flip principle above survives intact: `@penalty(0.10)` still declares a non-negative magnitude, with the sign supplied by the harness at one known place rather than by course-authored arithmetic.
    - **`score_floor`/`score_ceiling` (§4) bound the submission-level total** — default floor `0.0`, default ceiling `1.0` since item 16, both overridable (including disabling either side via `None`), enforced unconditionally by the serializer regardless of whether the total came from the computed default or was set directly by a test/`tearDownClass`. The default floor of `0.0` is also why `@penalty` needs no floor headroom of its own the way `@extra_credit` needs ceiling headroom: penalties eat into earned credit but cannot drive a submission negative, which is the wanted behavior, while extra credit is by definition a claim to exceed full marks.
    - **The two platforms differ on what score values they accept, and that asymmetry is what makes penalties portable and extra credit not.** **Gradescope imposes no range restriction** — values above the assignment's point total and below zero are both accepted — so penalties and extra credit are equally expressible there. **PrairieLearn clamps `score` to `0.0`–`1.0`** (§2), with no way to represent a total above full marks; extra credit on PL has to be split into separate questions ([assessment docs](https://docs.prairielearn.com/assessment)), which is why `@extra_credit` is a discovery-time error on that platform (§3 `targets/prairielearn.py`). Penalties are unaffected on both, since the default `score_floor` of `0.0` keeps the total in PL's range without the course doing anything. A course that lowers or disables `score_floor` to let penalties drive a submission negative is therefore doing something Gradescope supports and PrairieLearn does not; worth an empirical check on a real negative-`score` fixture run, since Gradescope's published spec says nothing about sign constraints either way and this rests on observed behavior rather than documentation.

13. **Local dev/test workflow — resolved: root-redirected real platforms plus a mandatory container check** (was §6 item 2). Two tiers, specified in §3 "Local development workflow": a local run drives the *real* platform against an instructor-maintained fixture tree with the adapter re-rooted (§3 `adapters/`), and `docker run -v ...` verifies platform integration before deploying. What's resolved is the mechanism and the fixture model; the command surface that invokes it — including whether a dedicated CLI is warranted — is deliberately left to §6 item 6. The generic platform — the original tentative answer — was rejected: a platform bundles adapter, serializer, *and* default submission schema, so running a GS/PL-targeted suite under it exercises an output shape the deployed run never produces, silently. One consequence fell out and is specced alongside it: serializer output became deterministic by default (§6 item 5). Two others were proposed and then dropped — lazy platform resolution and runner-independent collection, which together would have let an editor's native test integration run a harness suite. Both existed solely to enable per-test gutter debugging; a launch configuration covers the need without either, so editor integration is explicitly unsupported and `CrossgradeTestCase` fails loudly when invoked that way (§3 `testcase.py`). Fixture scenarios are separate root trees rather than one tree with a swapped submission directory, because on PrairieLearn the submission isn't necessarily a directory at all — input-element questions carry it as `submitted_answers` inside the instructor-supplied `data.json`.

    **Deliberately not covered by tier one, documented rather than papered over**: isolation (§8's privilege drop has no local equivalent, though `crossgrade/isolation.py` keeps identical semantics either way) and randomized-question variants beyond whichever one the fixture's `data.json` snapshots. Tier two exists for the first; the second is the instructor's to cover with one fixture root per variant.

    **Adjacent question this surfaced — since resolved**: §8 was written as a hard requirement ("student code **must only** be able to read, write, and execute within its own submission directory"), but whether student code runs in-process or as an isolated subprocess is the instructor's call. §8 now describes isolation as a capability the harness *offers* through `crossgrade/isolation.py` rather than one it enforces — the harness cannot detect execution routed around the utility, so a check would be unenforceable theater. That reframing also closed §8's subprocess-protocol question, which had presupposed Python-to-Python submissions.

14. **Per-platform `TestCase` convenience bases and the `F`-side MRO conflict — resolved: `CrossgradeTestCase` becomes non-generic, and terminality is accepted rather than engineered around** (was §6 item 7). The item asked whether `GradescopeTestCase(SubmissionData[...], CrossgradeTestCase[GradingFields])` reintroduced the conflict item 4 had just resolved on the `Sub` side. It did, and for the same reason: a type parameter was still living on the one class every `TestCase` must inherit. The fix is item 4's, applied one more time — `F` moves onto its own `GradingData[F]` mixin and `CrossgradeTestCase` ends up generic in nothing, so no bundle can collide with a subclass over a parameter the bundle doesn't own. Platform-provided input data (`self.data`, `self.submission_history`) came off the platform bases onto their own non-generic mixins at the same time, which removed the coercion that made the conflict unavoidable: reaching platform data no longer requires accepting a platform's schemas. See §4 "The four axes of a `TestCase`, and what a bundle may fix."

    **What is not fixed, deliberately.** A bundle that *does* fix an axis is still terminal in it, permanently — that's a property of generics, not a bug, and PEP 696 defaults don't escape it (a concrete default closes the extension path that `Any` leaves open) — which is a separate matter from the defaults `GradingData`/`SubmissionData` do declare, whose purpose is making a bare mention loud rather than making a bundle extendable (§4 "Four ways to spell a class's vocabulary"). The commitment is now per-axis and opt-in rather than a package deal, which is the whole of what the restructure buys. `GradescopeTestCase` remains terminal in axes 1 and 3 and is documented as such; a course wanting either of its own assembles its own base from the same mixins.

    **Two concrete defects this exposed, both corrected in §4.** `GradescopeTestCase` fixed `F` to the platform-neutral, *empty* `GradingFields` rather than Gradescope's own `GradescopeGradingFields` — paying permanent terminality to buy nothing, and worse than nothing statically, since an empty `total=False` `TypedDict` makes `self.grading["tags"]` a type error on the very base Gradescope courses were told to inherit, contradicting §4's own documented way to set that field. `PrairieLearnTestCase` fixed the same empty vocabulary, which for PL was *correct* (it ships no bracket-side fields yet) and therefore the purer form of the trap; it now omits the axis entirely. The rule that falls out and now governs both: **a bundle fixes an axis only where it has something meaningful to put there.**

15. **Where harness-behavior config lives, and whether `AssignmentSchema` is its home — resolved: a standalone registered singleton, and `AssignmentSchema` is deleted** (was §6 items 2 and 3). The two questions turned out to be one: `AssignmentSchema` was only ever the answer to "where does config go," and it was the wrong answer for a reason that had nothing to do with accumulating more options. `grading_typo_check`, `score_floor`, and `score_ceiling` are **run-scoped** — a run emits one `results.json` with one submission-level total, so there is exactly one meaningful value of each — but as class attributes on a `TestCase` base they were per-class overridable. Two classes in one suite could set contradictory floors with nothing to resolve them; whichever the serializer read won, silently, and a student got a wrong grade with no error raised anywhere. That is a correctness defect, not an ergonomics one, and no amount of grouping the attributes into a nested config object would have touched it, since the values stay in every `TestCase`'s MRO either way.

    **The resolution**: `CrossgradePolicy` in `crossgrade/policy.py` (§3, §4 "Run-scoped behavior config: `CrossgradePolicy`") — a plain class, not a `TestCase` base, holding all three; a course overrides by subclassing it once; `__init_subclass__` registers subclasses and `__main__.py` resolves exactly one at discovery, falling back to `CrossgradePolicy` itself, with two registrations a startup error. This reuses the registered-singleton pattern `submission.py` already established rather than inventing a mechanism, minus the per-platform fallback tier, which these values don't need — nothing about them is platform-mandated. Misplacing one on a `TestCase` is an import-time error naming the class, the attribute, and `CrossgradePolicy` (§3 `testcase.py`), because writing `score_ceiling = None` on a `TestCase` is exactly what habit produces and it would otherwise fail silently.

    **`AssignmentSchema` is gone.** Its original justification — already the shared base holding submission-field declarations, so config rides along free — expired when submission fields moved to their own dataclass hierarchy (§4). What remained was a class holding no schema, whose name said it did, and which `unittest` discovery collected as a zero-test `TestCase`. Nothing inherits from it now; `class_display_order` stays on `CrossgradeTestCase` as a genuinely class-scoped attribute (§4 "Test display order"), and it is the only one left there.

    **One scope contradiction fell out and is fixed.** §4 twice described the `"max_points"` default ceiling as the sum of `max_points` "across the class's tests," which contradicts its own definition as a bound on the run-level submission total. It now reads "across every test in the run," in all four places that stated it. (That sentinel no longer exists — item 16 retired it.)

16. **Finer-grained `score_floor`/`score_ceiling` — resolved: no per-test or per-class tier, because the cases that motivated one were asking for something else** (was §6 item 6). The item deferred the question on the grounds that a per-test tier would have to *compose* rather than cascade — clamp each test, sum, clamp the total — since a per-test floor inheriting the run's `0.0` would silently break the penalty pattern. That analysis was right and is now moot: the two concrete motivating cases were extra credit and penalties, and neither wants a bound.

    - **A per-test ceiling could never have produced extra credit at all.** Exceeding full marks is a claim about the run's *total*, and under the compose model the run-level ceiling still applies last — so an `@max_points(0)` test with a per-test ceiling of 5 points would have had those points clamped away by a run ceiling of "sum of `max_points`," which that test contributes `0` to. The knob would have looked like it worked and silently done nothing.
    - **Both cases became decorators instead** — `@extra_credit(f)` and `@penalty(f)` (§4 "What a test is worth") — which place a test outside the graded pool rather than bounding it inside one. Extra credit's real requirement, ceiling headroom, is expressible only at the level the ceiling lives at, which is the run.
    - **What remained was bounding a dynamically computed score** — a performance-scaled test that can overshoot, an attempt-decayed one that can undershoot. In both, the bound is an expression the author has already written on that line (`min(1.0, baseline / actual)`), in the one place a reader looks for it; a declarative tier would move the bound away from the formula it constrains and save nothing.
    - **A per-class tier was rejected outright rather than deferred**, on a cost the original item hadn't surfaced: `CrossgradeTestCase.__init_subclass__` currently *rejects* these names on a `TestCase` subclass, and that guard exists precisely because `class TestFoo(HW3TestCase): score_ceiling = None` is what an author writes from habit. A class tier would make that line legal again while meaning something different from the run-level value it is currently a typo for. Separately, class ≠ section: authors split `TestCase`s to share an expensive `setUpClass`, to fix a different axis, for parameterized subclassing — so a cap bound to class membership would silently change scope the day a class is split for reasons unrelated to grading.

    **The resolution reached well past the original question.** Chasing what a section cap would actually buy showed that for ordinary tests it is equivalent to setting weights correctly, and only adds expressive power over pools whose magnitudes no denominator bounds — extra credit and penalties. That in turn exposed the deeper problem: points force every weight in a suite to be recomputed by hand whenever a test is added or removed, purely to preserve proportions the instructor stated once. Hence **the weighting model in §4 "What a test is worth"**: `@weight` as a fraction of its enclosing scope, undeclared tests splitting the remainder, `Section` objects as named pools, and the three pool-arithmetic startup errors. It pays off more machinery than it adds — PrairieLearn's points→fraction conversion, `score_ceiling`'s `"max_points"` sentinel, and the run-wide `max_points` summation behind it all disappear — and `self.grading.score` became a `0.0`–`1.0` fraction of a test's own weight, so test bodies no longer know what they are worth.

    **Four consequences worth stating rather than discovering.** Proportional weighting produces repeating fractions, so per-test point displays on Gradescope will not always visibly sum to their section's total (§4 "Totalling the score" — compute exactly, round once at serialization). `@extra_credit` is unusable on PrairieLearn, which clamps `score` to `0.0`–`1.0` and requires extra credit to be split into separate questions; that is a discovery-time error on the PL platform, not a documentation note (§3 `targets/prairielearn.py`). **`weight` became the one harness-level field that is read-only at test time**, because its value is validated suite-wide before the run starts and a mid-test reassignment would silently invalidate a check nothing re-runs. And **`self.submission.score` silently changed units** — `= 45` used to mean 45 points on Gradescope and now means 4500% of the submission, clamped to full marks; the fraction unit is now stated at that field and enforced by the same `[0.0, 1.0]` check `self.grading.score` gets.

    **Sections displaced classes as the primary display tier** (§4 "Test display order"). The `tests[]` sort key became `(section_rank, class_rank, effective_display_order, definition_index)`. Sections are the grouping a student perceives, and they are declared for that purpose; classes are split for reasons no student sees, so ordering by class first would scatter a section that spans two classes — the same defect the class tier was introduced to fix, one level up. The class tier survives beneath it, ordering classes within a section, because a section holding two classes has that identical problem again.

17. **Where Gradescope's assignment point total lives — resolved: `PseudoField[X]`, a declared input to serialization that is never serialized. Superseded by item 23**, which retires `PseudoField` outright: the value is an argument to `denominate()`. The hazard this item identified is unchanged and now lives in §3 `targets/`. Once weights became fractions, Gradescope needed a conversion factor it can never write down: results.json has no top-level `max_score` field, since an assignment's point value lives in the Gradescope UI (§2). `CrossgradePolicy` was the first proposal and was wrong — it is defined as the knobs configuring *behavior rather than graded output*, and this is neither a behavior nor a preference but the unit the output is denominated in, a fact about the world outside the container. It would also have required inventing a per-platform tier the policy singleton deliberately does not have.

    Resolved as `PseudoField[X]` on the submission schema instead (§4 "`PseudoField[X]`: serializer input that is never output") — cheaper than a policy tier, and located next to the schema it converts. Descriptor-backed and unannotated, so `@dataclass` does not collect it, which makes three things true at once: the natural override spelling (`max_points = 50` in a subclass) is the correct one, it stays writable at runtime, and "never emitted" costs nothing to enforce because serializers iterate `dataclasses.fields()`. It reads as visibly different from an ordinary field in the class body, which was the deciding argument for the descriptor over a plain dataclass field. **No dataclass field is ever a `PseudoField` and no `PseudoField` is ever a dataclass field** — the disjointness is what keeps the rule mechanical rather than remembered. Declared without a default it is required, checked at discovery; Gradescope's `max_points` is declared that way deliberately, since a default of `100` is silently wrong for every assignment not worth 100 and nothing in the container can validate it against the Gradescope UI.

    **A second, unrelated silent failure was found and closed on the way**: subclassing a dataclass does not make the subclass a dataclass, so a course adding a field to an undecorated schema subclass gets an attribute that reads and writes normally and never reaches results.json. `@dataclass` on every schema subclass is now enforced at discovery — not via `__init_subclass__`, which runs before decorators are applied and would see every schema as undecorated (§4 "Every submission schema subclass must carry `@dataclass`").

18. **What makes a run ungradable — resolved: attribution by origin, not by exception type** (revises §5). The intent is that a fault in *grading infrastructure* must never yield a plausible-looking grade: it should halt the run, mark the submission ungradable, record the error for the instructor, and tell the student to make contact. The tempting implementation — treat every non-`AssertionError` as such a fault — was rejected, because that is exactly the split `unittest` already uses to separate errors from failures, and it tracks whether an assertion was reached rather than whose fault the exception was. The most common non-`AssertionError` in a grading run is student code raising: a submission whose function throws inside `self.assertEqual(student.f(x), y)` is an ERROR by that classification. The rule would have taken the most common shape of a broken early-assignment submission, refused to grade any of it, and generated an instructor email — and on Gradescope, which has no `gradable` field, left a recorded `0` for any student who did not write in.

    Resolved in two layers. **An `AssertionError` is always a test failure**, from anywhere, including `self.fail(...)` — an assertion is the instructor declaring a graded outcome, so there is nothing to attribute. This case has to be settled first, and a first draft of this rule that omitted it was broken in the worst possible way: an `AssertionError` raised by an assertion carries frames only from the test file and `unittest`'s internals, never from the submission, so the origin rule below would have classified **every ordinary test failure in the suite** as broken infrastructure and halted the run. **Every other exception** is attributed to *where it came from*, which the adapter can determine because it already knows the submission root: any frame inside that root makes it student-attributable (test fails, run continues); no such frame, or an exception raised outside a test body at all — module import, `setUpClass`, `setUp`, `tearDown`, discovery, weight resolution, serialization — makes it harness-attributable (halt, ungradable). Testing *any* frame rather than the deepest one is what handles student code raising from inside the standard library.

    `UngradableError` is the declared override of that inference, and its real justification is narrower than "an escape hatch": it is the case the origin rule genuinely cannot get right, a **harness fault occurring with a student frame on the stack** — a test calls student code, which calls an instructor-supplied helper, and the helper is broken. A submission-root frame is present, so origin alone would score a bug in the course's own grading code as a student failure. It pairs with `self.fail(...)` and should be documented alongside it: `self.fail(...)` says *this is the student's problem, keep grading*; `UngradableError` says *this is my problem, stop*. It was named for the outcome it declares rather than for blame — `CrossgradeError` was the first spelling and was wrong twice over: a missing reference binary is not a harness defect, and that name was better spent on the base class of the harness's own raised errors, which it now is (§3 `errors.py`). The two are deliberately unrelated. `UngradableError` derives from `Exception` rather than `BaseException`, on the judgment that the unswallowable-signal treatment is disproportionate to how rarely courses wrap instructor-supplied code in a blanket handler. That leaves the signal catchable by a blanket `except Exception`, which documentation alone would have made a silent failure for anyone not following it — so a blanket `except Exception` in a test can swallow the signal, and the mitigation is a documented catch-ordering rule rather than a mechanism. A mechanism was designed and rejected — recording the exception at construction and halting the run on finding one that never reached the harness — because it would have made constructing an exception non-inert and made `except UngradableError:` no longer actually handle it. Redefining what `except` means for its own exception types is a worse thing for a grading framework to do than leaving one uncommon authoring mistake undetected, and the cost would have fallen on every course that writes tests correctly. See §5 "Attributing an exception." Two false positives are accepted — constructing one without raising it, and deliberately catching one without re-raising — both being either meaningless or exactly the swallowing this exists to catch. See §5 "Attributing an exception." This replaces §5's previous flat statement that per-test errors never abort the run; see §5 "Attributing an exception." What a partial `tests[]` contains when a halt does occur was left open here and is now settled — item 19 below.

19. **What `tests[]` contains when a run halts as ungradable — resolved: `tests[]` keeps one meaning always, and everything else moves to an `UngradableReason`** (was §6 item 7). The item offered three candidates: emit only what ran; emit every discovered test with an explicit `not_run` status; or emit only what ran plus a separate record of how far the run got. The second is not implementable as a uniform contract, and the reason generalizes: a halt can land in three phases with three different amounts of information available. Halting during discovery leaves no roster at all to emit; halting mid-suite leaves a partial one; and halting in `tearDownClass`/`tearDownModule` leaves a **complete** `tests[]`, every entry green, distinguished from a graded run by nothing but `gradable: false` — a field Gradescope's schema does not have. A rule that applies only when discovery happened to finish is worse than no rule.

    **`tests[]` therefore means exactly one thing in every run, halted or not: these tests ran to completion and produced a result.** No status value that exists only on a failure path, and no mostly-empty `TestCaseResult` for a test that has no score, status, or output to report. Everything else lives on `RunResult.ungradable_reason` (§3 `result.py`): `phase`, `where`, `error_type`, `message`, `traceback`, and `tests_not_run`. `None` versus `[]` on that last field are different facts worth keeping distinct — no roster ever existed, versus every test ran and a teardown hook died after them. `message` is separate from `traceback` for one case that earns it: `raise UngradableError("the reference solution binary is missing")` is the only part an author deliberately wrote and the only part fit to render as a single line.

    **Determining `phase` required choosing what to depend on, and the answer is: nothing.** Class- and module-scoped hooks are free — `unittest` synthesizes an `_ErrorHolder` whose id names both hook and location. The four *test*-scoped hooks are not: `setUp`, the test body, `tearDown`, and cleanups all reach `addError` against the same test id. Three ways to separate them were rejected. Overriding `unittest`'s `_callSetUp`/`_callTestMethod`/`_callTearDown`/`_callCleanup` would work and is safer than it looks — signature-identical since 3.8, depended on in-tree by `IsolatedAsyncioTestCase`, no deprecation signal through 3.15-dev — but it buys a private-API dependency whose failure mode is a *silently stale* field, and buys it for a distinction the traceback already records. Overriding the public `setUp`/`tearDown` and requiring `super()` cannot work at all: nothing runs when `setUp` finishes, so the flag stays set through the entire test body and mislabels the most common phase of all; it also fights the `super().tearDown()`-last idiom, cannot see cleanups, and fails silently when an author forgets the call. Sniffing traceback frame names is the same private dependency, less reliably, without `super()` delegation. So **`phase: "test"` means "somewhere in this test's lifecycle,"** and the traceback says which part — a coarse field that is always true beats a fine-grained one that can lie. What remains private is only *names and string formats*, which degrade fail-soft: an unrecognized id yields `phase: "unknown"` with `where` and `traceback` intact.

    Two consequences fell out and are specced elsewhere. `RunResult.tests` moved to **execution order**, with display order becoming a separate step (§4 "Test display order") — which also makes a partial `tests[]` self-explanatory, since its last entry is the last test that completed. That step is now `order_tests()`, a transform (item 21), and **the ungradable chain simply omits it**, which is how the execution-order guarantee this item depends on is enforced: not as a constraint someone has to remember, but as a transform that isn't in the chain. And an **emitter** that raises cannot record itself in the object it was encoding, which is why the emergency writer lives on the adapter (§5, §3 `adapters/`).

    **The Gradescope projection was decided on evidence rather than from the docs.** `extra_data` was the first answer and is wrong: it renders in neither the student nor the instructor web UI, surfacing only in the *next* submission's `submission_metadata.json` — a crash record delivered strictly after it could have helped. The settled shape is in §3 `targets/`: a student-facing message in top-level `output`, the traceback on stdout at `stdout_visibility: "hidden"`, and `tests[]` carrying every test that ran plus one synthetic summary entry, with **every entry forced to `visibility: "hidden"`**. That override is deliberate — an instructor gets the whole partial breakdown, and a student gets no test list rather than a screen of green checkmarks beside a zero, which is the same principle §5's no-partial-grade rule already states, extended from the score to the breakdown.

20. **What a course's schemas are *for* — resolved: they are the data the course tracks, not a mirror of a platform's `results.json`.** This is the reframe the whole output redesign follows from, and it started as a self-correction: the design had been treating `SubmissionData`/`GradingFields` as specifications of what would end up in `results.json`. That mental model has a cost that only shows up one step later — **once the fields are named after one platform's schema, the suite is tied to that platform**, which defeats §1's stated goal of tests that run anywhere. Worse, it created constant pressure to promote any field that looked "generic" up to harness level, since harness level was the only place a field could be platform-neutral. That pressure was the actual source of several bad fields.

    Resolved by inverting the relationship: a course declares **the data it wants to track**, and writes **one projection chain per platform** over that model (§3 "Why the data model comes first"). Not an N×M mapping framework — one model, many chains. The shipped platform models and chains remain, now framed as what they are: convenience bundles that trade portability for zero setup, named after their platform so that adopting one reads as the commitment it is (§6 item 11).

    **The unmappable-data rule this settles.** A chain with no mapping for one of the course's fields drops it, silently — a Gradescope leaderboard has nowhere to go on PrairieLearn and should not have to be declared as deliberately absent. This looked like a violation of the fail-loud principle and is not, on a distinction worth stating: **a harness-level field a platform cannot represent is a startup error** (`@extra_credit` on PL — the harness promised something the platform cannot deliver), while **a course field with no mapping in the course's own chain is legitimately dropped**, because omitting the mapping *is* the declaration. Who declared the intent is what separates them.

    **Four field decisions fell out, and one open question dissolved.**

    - **The per-test `message` is retired.** It was defended earlier as the field carrying failure text; once the structured `failure` record exists and `diff` is its own field, what remains is a field with a format contract and no purpose contract — a blank slate. A course wanting a per-test note declares one on its own model, named for what it means there. See §4 "Harness-level fields vs. field decorators."
    - **The submission-level `message` stays**, on a principle rather than symmetry: it has a named job in the harness's own machinery, since §5's ungradable path must tell the student to contact the instructor and that sentence needs a platform-independent home. Keep the text field the harness itself writes; drop the one that exists only for courses to fill.
    - **`hide_errors` is retired.** The argument that carried it was about deployment reality, not aesthetics: §8's model is that the instructor's test treats the student program as an **external command**, so student code does not raise in-process and there is no traceback to suppress. An instructor who does import student code should catch and hide explicitly. And "your code crashed" is not actionable feedback. The one case it was genuinely good at — an assertion message leaking the expected answer — is covered by `assertEqual(a, b, msg=...)` with `longMessage = False`. *A related framing defect is worth carrying forward: item 18 above justifies the origin rule with "student code raising inside `self.assertEqual(student.f(x), y)`," which presupposes importable-Python submissions. The rule still holds; the example it is defended with is now the exception rather than the common case, and should be revised when that item is next touched.*
    - **`diff` stays** as a harness-level field, unaffected. It has real platform-independent behavior and a structured contract, which is exactly the test §4's dividing line applies.
    - **§6 item 9 dissolved rather than being arbitrated.** Once `output` is a slot on `GradescopeModel` that `to_gradescope()` fills, and the per-test `message` no longer exists, there are not two writers to the same surface — so there is no precedence question left.

21. **Too many responsibilities in one serializer — resolved: four stages, and the serializer stops existing as a single thing.** One function was doing aggregation, unit conversion, ordering, platform mapping, encoding, and size reduction, while `collector.py` did a seventh job (totalling) that belonged with the others. Six reasons to change in one place, and a course wanting to alter one of them had to reimplement the rest.

    Resolved as **run → collect → project → emit** (§3 "The output pipeline"). Projection is model-to-model and owns everything about *what the numbers are and how they're arranged*; emit is model-to-bytes and owns everything about *encoding and fitting the platform's budget*. "Projection" and "transform" were chosen over inventing new words because §3 and item 19 already use them for exactly this.

    - **The pipeline is linear; only emit loops, and internally.** A fit stage that rewound to re-run a projection was proposed and rejected: it re-runs expensive transforms (diffs, aggregation) to change a decision only the encoder makes. Emit's contract is "bytes that fit," so it reduces and re-encodes itself.
    - **The emit contract is `bytes`, not JSON.** Both current emitters produce JSON; nothing in the stage assumes it, which leaves a local-development text renderer an ordinary emitter rather than a special case.
    - **The reduction policy is platform-specific and settled** — PL runs the §6 item 4 ladder, Gradescope runs nothing (§6 item 10). Nothing generic to design.
    - **`collector.py` narrows to collecting.** `total_score` is gone from `RunResult` entirely, and the display sort is gone from both the collector and the model.
    - **Totalling is a projection, and a derived view would not have worked.** `RunResult.total_score()` as a pure method was the natural-looking alternative, following the display sort's precedent — and it has a hole: a view cannot express "the author already set this, use theirs," which is the case that makes a total worth having. See §4 "Totalling the score."
    - **The four numeric bounds moved out of `CrossgradePolicy` into the transforms that apply them.** A bound belongs adjacent to its operation, and a chain being one object makes "exactly one value per run" hold by construction. This leaves the policy singleton holding one setting (§6 item 13).
    - **Output-shape validation is the platform model's dataclass**, not a `jsonschema` check in the grading path — the type checker establishes at authoring time what a runtime check would re-verify on every submission.
    - **Two things stayed where they were, after being reconsidered.** Runaway-output collapse stays *before* diffing (§4 "Diffing student output"), because its job is a timeout safety property, not an output-size one — moving it into the projection stage would mean the differ still sees the pathological input. And the "did any course data go unused" diagnostic was walked back: freeform bracket keys are deliberately freeform (§4 "The residual, recorded rather than fixed"), and under the reframe an unmapped field is now *expected*, so a report of them would be noise.

22. **Making projections declarative without losing static checking — resolved: `|` composition plus factory functions.** The tension was real. A declarative list of steps (`transformations = [clamp(...), score_in_points, ...]`) is easy to read and edit, and a `list[Transform]` is homogeneous to a type checker, so nothing relates one element's output type to the next element's input type. Naming fields as strings (`sum_test_field("score", "total")`) has the same defect one level down, and worse, since a field-name typo then survives to the graded run — which the whole of §4's typing work exists to prevent.

    Resolved with `Transform[A, B]` and an `__or__` typed `(Transform[B, C]) -> Transform[A, C]`, so a chain reads like a pipeline and a mismatched pair is a type error naming both types at the point of composition (§3 `projection/transform.py`). Apache Beam's pipeline operator is the precedent. **Parameters reach a chain through factory functions returning a `Transform`**, so a chain's arguments are ordinary checked arguments at the call site — no late-bound keywords applied to an already-built chain, and no placeholder type a transform must accept. A configuration-file spelling was rejected on the same ground as the list.

    - **`ProjectionSet(normal, ungradable)` is the shipped, overridable unit**, and the pair is why §5's no-partial-grade rule is structural: the ungradable path runs a chain that contains none of the transforms that produce a grade.
    - **Unit types, narrowly.** `DataModel`, with `UnitScoreModel` and `PointsModel` beneath it (§3 `projection/models.py`). They exist to make `denominate(100) | clamp_total(0.0, 1.0)` fail to compile — a clamp-after-denominate that would otherwise silently reduce a 100-point assignment to one point. `FractionalModel` and `PercentageModel` were both considered and rejected: `0.0`–`1.0` is a fraction, not a percentage, and §7 item 16 already records a units-confusion scar from exactly that kind of loose naming. **These two are the whole set for now**; more get added only where a transform has a real precondition that would otherwise fail silently, since a type introduced where the error is already loud buys nothing.
    - **Transforms are fine-grained on purpose.** Instructors are particular about grading arithmetic, and the unit of override should be the step they disagree with, not the chain.
    - **No accretion types.** Python has no intersection type, so "takes an `X`, returns an `X` plus one field" is not expressible; transforms that add a value name a concrete output model.
    - **A `projection` phase was added to `UngradableReason`** (§5), and a transform raising in the *ungradable* chain falls through to the emergency writer. There is no third chain.

23. **`PseudoField[X]` — retired entirely, three revisions after being introduced.** It existed to declare "an input to serialization that is never part of the output," with Gradescope's `max_points` as the motivating case and the generic platform's fold-in field name as the second. Both disappear under the pipeline split: a value a projection needs and never emits is **an argument to the projection**, which is what `denominate(max_points)` is, and the fold-in field name stopped existing at all once `fold_total()` writes into a platform-model slot the type checker verifies.

    A descriptor, its unannotated-so-`@dataclass`-ignores-it mechanism, the declared-without-a-default-means-required rule, the discovery-time unconfigured check, and the raise-on-unset-read backstop all go with it — five mechanisms replaced by a function parameter. The hazard it carried does not go away and is restated where the argument now lives (§3 `targets/`): `max_points` must match the point value set on the Gradescope assignment, and nothing inside the container can check that. Item 17 is superseded.

24. **Whether projections mutate what they receive — resolved: they don't, and the model is frozen so they can't.** Purity is what makes a chain reorderable, individually testable, and reasonable about a step at a time, so it is a property worth enforcing rather than documenting. The freeze is **two-phase and lives in `collector.py`** (§3 "Immutability"): each `TestCaseResult` freezes when its test finishes — so `cls.test_results` in `tearDownClass` is already read-only, which is correct, since a teardown editing a finished test's result is rewriting history — and the whole `RunResult` freezes at the end of collection. **While tests run, everything stays mutable**, which is what §4's entire state model depends on.

    - **The type changes; there is no frozen flag.** A frozen instance is an instance of a generated frozen subclass, so a write raises rather than being checked against a boolean somebody could forget to consult. Author-facing docs must say so, since `type(result)` afterwards is a subclass of the declared class.
    - **The generated subclass is forced by the stdlib**, verified: `TypeError: cannot inherit frozen dataclass from a non-frozen one`. A hand-written frozen counterpart of a course's mutable model is not expressible, so `freeze()` builds one at runtime — subclass with raising `__setattr__`/`__delattr__`, populated via `object.__setattr__`. Verified that reads, `isinstance`, and `dataclasses.fields()` all still behave.
    - **`attrs` and `frozendict` were both rejected.** `attrs` is reported to allow frozen-from-non-frozen inheritance (unverified, and it does not need verifying), but adopting it puts a dependency in the class model of every course's own code, in an image whose job is to run reliably in someone else's container (§3 "Python version"). `frozendict` solves only the mapping case, which `types.MappingProxyType` covers from the stdlib.
    - **`typing.ReadOnly` (PEP 705) is static-only** — a `ReadOnly` `TypedDict` key rejects assignment in a type checker and accepts it at runtime. Where runtime enforcement is the point, the answer is a frozen dataclass or a `MappingProxyType`.
    - **Collections freeze by kind, and the two halves differ**: linear → `tuple` and set → `frozenset` are **copies**; mapping → `MappingProxyType` is a **view** over the original dict. Worth documenting, since a course holding a surviving reference would see the difference.
    - **The guarantee stops at the ownership boundary**, deliberately. Harness-owned fields are frozen deeply into immutable types; a course's own fields are frozen only against *assignment*, so a plain list a course put there can still be appended to. Deep-freezing arbitrary course-supplied values would mean recursively rebuilding objects the harness knows nothing about, and getting that wrong corrupts data rather than protecting it.
    - **`dataclasses.replace` is the documented idiom** for "same model, one field changed," since hand-copying every field is both tedious and how a new field gets forgotten.

25. **`@section` is a stored per-test value — a spec defect, corrected.** §3 `weighting.py` said `@section` is not a `field()` instance because it "is class- or method-scoped membership, **not a per-test value**." The second half was wrong, and it mattered: the section-tier aggregation and ordering transforms both read membership straight off `TestCaseResult.section`, so it has to be recorded. The real reason `@section` cannot be a `field()` instance is mechanical and narrower — `field()` is method-scope only (§3 `decorators.py`) and `@section` must apply at class scope too. What is true is only that section membership is not *declared* per-test; it is *resolved* per-test, in the discovery pass, method decorator beating class decorator beating `MAIN`. Same family of defect as the `@penalty`/`@extra_credit` gap in §4's decorator table.
26. **Whether the active platform is exposed to test code — resolved: yes, as a module-level read-only string, and answering it settled how a course's code is organized per platform** (was §6 item 14). The old position exposed nothing, on the reasoning that a test branching on the platform is exactly what §1 forbids. That reasoning survives about *branching* and fails about *asking*: a course can already write `Path("/autograder").exists()`, and their version would not honor §3 `__main__.py`'s resolution precedence, so it would disagree with the harness under a local root override — the case root overrides exist for. The platform was always reachable; the only question was whether the reachable answer was right. See §4 "The active platform."

    **Four asks were bundled inside the original question and only one of them wanted this feature.** Branching behavior inside a test body stays forbidden by §1. Formatting feedback differently belongs in the projection stage, which branches per target already. A course transform asserting which chain it is in is answerable at the chain's construction site, which knows. What remained was *declaring applicability* — this test only makes sense on Gradescope — and that turned out not to need a platform check either: the platform directory declares it structurally, and the platform-data mixin declares it in a way a type checker enforces (§4 "The active platform," final paragraph). The exposed value is for the residue, and the documentation says so.

    **It is `str`, not an enum, and the reason is that the set is not ours to close.** An enum with members cannot be subclassed, so a harness-owned `Platform` would have forced every course targeting a fourth platform to call itself `generic`. The harness ships open string constants; the **course** declares its own `StrEnum` in `platforms/__init__.py`, which is where the set is actually known, and gets the typo safety back there. This direction is also the reversible one: a `StrEnum` member equals its string, so tightening later would leave every `platform == "gradescope"` working, while the reverse would break every course that had written `Platform.GRADESCOPE`. It is module-level rather than an attribute because the strongest use, `@skipUnless`, runs at class-definition time where no `self` exists.

    **What came with it, none of which the original question anticipated.** Once a course can declare platforms, four other things stopped having answers and needed new ones:

    - **A fixed `platforms/` package** (§3), holding `common/` and one directory per declared platform, with **selective import** — only `common/` and the resolved platform are ever imported. The declaration in `__init__.py` is validated in both directions: a resolved platform absent from it is an error, and a subdirectory absent from it is an error. The second check is the one that earns the declaration, since a misspelled `gradscope/` otherwise fails by never being imported, which nothing reports.
    - **Per-platform chain selection rather than in-chain branching** (§3 "Platforms"). One chain serving every platform was the first design and was rejected on typing: its arms produce different platform models, so the chain's output is a union and `Transform[A, B]` composition stops being exactly checkable at the branch (§7 item 22). Selection keeps each chain exactly typed against its own emitter, and the shared prefix is still written once in `common/projections.py`. This is also what left `branch()` with no platform justification — §6 item 17.
    - **Section tables that a platform may override by name** (§4 "What a test is worth"). Selective import makes the discovered test set differ per platform, so a suite whose Gradescope-only tests hold 20% of the pool reaches PrairieLearn declaring `0.8` with nothing to absorb the rest — a startup error that was correct and unanswerable. Redistribution machinery was designed for this (shares, a proportional fallback for absent recipients, four new discovery checks) and then thrown away: letting a platform **state the weights that apply on it** is more expressive than any derivation from a base, and it needs *no changes to §4's pool rules at all*. The merged table is validated by the checks that already existed.
    - **Resolution by declaration rather than inference** (§3 `__main__.py`). Path sniffing is gone. With a course-extensible platform set, a sniffing rung would have had to ask each course-declared platform *is this you?*, and every course beyond the shipped two would owe the harness a detector. Deleting it cost one `export` in entrypoints the harness writes itself.

    **One thing this deliberately did not settle**, and it is worth naming because the temptation was there: a platform *directory* declares which platform a test belongs to, but nothing yet says what happens when a test is skipped for any other reason. That is §6 item 15, and it became reachable rather than theoretical precisely because platform-conditional skipping is now something an author would plausibly write.

## 8. Security & isolation (student code execution)

**Capability offered, not requirement enforced.** The harness *provides* a way to run a student submission such that it can only read, write, and execute within its own submission directory — no access to test files, correct answers/`data.json`, `serverFilesCourse/`, the harness's own source, other students' work, or anything else in the container. Whether a given assignment's tests actually route execution through it is the instructor's call. This is a deliberate scoping decision, not an oversight: the harness has no way to detect that a test invoked student code by some other route (a bare `subprocess.run`, an `import`, an `exec`), so a check would be unenforceable theater. The boundary below is real when used and absent when not, and course-facing documentation must say so in exactly those terms rather than implying a guarantee the harness cannot make.

**Why a subprocess is the mechanism.** The boundary is unachievable if student code is `import`ed into the same Python process that runs the harness/tests — an in-process import gives student code the exact same OS-level permissions as the harness itself (it can open any file the harness process can open, e.g. `data.json`'s `correct_answers`, hidden test source, etc., regardless of decorator metadata). Getting the boundary at all requires a **separate process, under a separate, unprivileged OS user**, distinct from the user running the harness/orchestrator. This also happens to match how most submissions actually run: frequently the submission isn't Python at all — a program to compile and invoke — so "spawn a process and inspect what it did" is the natural primitive rather than an accommodation.

**`crossgrade/isolation.py`** (name provisional) exposes this as the utility instructor tests call. It takes a command line plus the usual knobs (working directory, environment, stdin, timeout) and returns a result object retaining **argv, working directory, environment, exit code, timeout status, and complete stdout/stderr** — everything needed to diagnose a failure on the far side of a process boundary the debugger cannot cross, which is the whole debugging story for non-Python submissions (§3 "Local development workflow"). Failure output includes a copy-pasteable command line reproducing the invocation. **Semantics are identical whether or not the privilege drop is available**: on a developer machine with no `student` user, the same call runs the same command with the same capture, timeout, and result object, simply without the drop — so instructor test code is byte-identical locally and deployed, and only the security boundary differs.

**Design**:
- Container image defines a dedicated low-privilege user `student` at build time, distinct from the user the harness/orchestrator runs as.
- **The harness runs as root** — see "Why the harness must be root" below; this is a requirement, not a default.
- Before grading, the harness copies (not symlinks) the student's submission into a working directory `chown`'d to `student` at mode `700` — see "The working copy" below for where it lives and why it's a copy at all.
- Everything else the student shouldn't touch — test sources, `data.json`, `serverFilesCourse/`, harness code, the results output path — is unreachable by `student` even if it tries to traverse out of its directory; see "Locking down everything else."
- `isolation.py` invokes student code via a subprocess (`su`/`sudo -u student` or dropping privileges via `preexec_fn`/`setuid` before exec — not via `os.setuid()` inside a still-shared process), working directory set to the working copy.
- Results (`results.json`) are written by the harness only, after collecting output from the student subprocess — the student process itself has no write access to the results path, so it can't fabricate or tamper with its own grade.
- This applies identically across every platform, since all of them run the same harness image against untrusted submissions.

The image-level half of this — the `student` user, the ownership and permission layout — is set up unconditionally at build time regardless of what any assignment's tests do. Only the *invocation* half is opt-in. An instructor who never calls the utility gets a harness image that is still correctly partitioned; they simply aren't standing behind the partition.

**Why the harness must be root.** The working copy is owned by `student`, and **a file's owner can always `chmod` it**. So a submission can set its own files — or the working directory itself — to `000` after running, and no ownership or group arrangement survives that. Inverting ownership doesn't help: even with the harness owning the directory, any file the student process *creates* inside it is student-owned and student-chmod-able. Default ACLs (`setfacl -d -m u:harness:rwx`) look like a fix but the owner controls a file's ACL too, so `setfacl -b` removes it. Root is the only thing that reads regardless of mode, which is why the harness user is root and not a `harness` account. The narrower alternative — non-root plus `CAP_DAC_OVERRIDE`/`CAP_FOWNER` — isn't practically reachable here, since the platform runs the container and we don't control its `docker run` flags, and file capabilities on a Python interpreter are both fragile and a worse idea than root.

Two things a non-root `student` still cannot do, which is why the boundary itself is unaffected: give a file away to another user (Linux enforces `_POSIX_CHOWN_RESTRICTED`), or touch anything outside the working copy. The only thing at risk without root is the *harness's* ability to read results back — and that matters because of the incentive: a student who can't pass may prefer crashing the autograder to a zero, and "harness couldn't read the output file" lands in `gradable=false`/manual-review territory (§5). The likelier version is mundane — a submission that runs `chmod -R 700 .` or sets an odd umask locks the harness out by accident.

**The cost of root, stated plainly in course-facing docs:** instructor test code runs in-process as root. This sharpens the warning under "Why a subprocess is the mechanism" above — `import`ing student code doesn't merely dissolve the boundary, it runs student code as root.

**The working copy — why a copy at all.** Not to protect the pristine submission: on both platforms the container is ephemeral and the mount is already a per-run copy, so there is nothing to preserve. The reason is **ownership**. The boundary requires the directory to be `student`-owned and student-writable (compile output, scratch files), and without a copy that means `chown`/`chmod`ing the platform's own directory in place — which in the mandatory tier-two check (§3 "Local development workflow") is a **host bind mount**:

```bash
docker run -v ./fixtures/correct:/autograder/submission -v ./out:/autograder/results <image> /autograder/run_autograder
```

Bind mounts share inodes with the host, so an in-place `chown` rewrites the ownership of the instructor's own fixture directory to a UID that exists only inside the container — on native Linux and on WSL2 with the files under the Linux filesystem, this propagates for real, and the instructor can no longer edit their own fixture without `sudo`. That is a destructive side effect on files the harness doesn't own, produced by a command the spec makes mandatory before every deploy. Copying avoids it entirely, and costs nothing worth counting: submissions are small. A secondary, weaker benefit is robustness against a read-only mount, where an in-place `chown` would fail and take down the whole run.

**Where the working copy lives.** Deployed, a fixed absolute path outside the platform root (`/crossgrade/work/submission`) — outside specifically, so that locking down the root (below) doesn't have to carve out an exception, and so the student process has no reason to traverse into `/grade` or `/autograder` at all. Locally the harness isn't root and `/crossgrade` may not exist, so it goes in a subdirectory of the run's working tree — the same tree `--keep-root` pins and that is already created per run, which keeps everything a local run produces under one inspectable roof. `student_dir` therefore names different places locally and deployed; that is fine precisely because nothing hardcodes it (§4 "Filesystem paths a test may use", and the documentation callout in §3).

**The working copy is wiped and recreated at the start of every run.** Removed and recreated, not merely emptied: the previous run left it `student`-owned and possibly chmod'd to something unhelpful, and recreating re-establishes ownership and mode from scratch rather than inheriting whatever was left behind (as root, nothing the student did can block the removal). Finding it non-empty is **not an error** — deployed containers are fresh per submission on both platforms, so it can only really happen locally, where it is the normal state of every run after the first. What it prevents is the worst failure shape in the design: last run's compiled binary is still present, this submission fails to compile, and a test that runs `./a.out` and checks its output **passes**. Silent false pass, for one line of cleanup.

Two guards, since this is a recursive delete. **The path is harness-chosen and reachable by no configuration channel** — not a flag, not an environment variable, not `--keep-root` (which pins the fixture working tree, a different thing) — so the blast radius is fixed by construction. And it is sanity-checked before deletion (under the expected parent, not a symlink), which is squarely the fail-loud category. Locally, `local.py` reports the clear ("cleared N items from `<path>`") alongside everything else it reports about where things landed; deployed there is nothing to report. Silent deletion with no trace is the one variant to avoid.

**Locking down everything else.** The requirement — `student` cannot read test sources, `data.json`, `serverFilesCourse/`, harness source, or the results path — is **not** what the filesystem gives by default. Files added to an image land at `644`, world-readable, so `student` could read `correct_answers` out of `data.json` and read hidden test sources with everything otherwise appearing to work. This must be an explicit build and startup step, not an implied property.

It splits across two moments, because only part of the tree exists at build time. Harness source is installed into the image and gets `chmod -R go-rwx` there. Everything under the platform root is placed by the platform *when the container starts* — `/grade/data/data.json`, `/grade/serverFilesCourse/`, `/grade/tests/` on PrairieLearn, `/autograder/submission_metadata.json` and the mounted submission on Gradescope — so no Dockerfile can touch it. The harness handles that at startup with **one `chmod 700` on the platform root itself** (`/grade`, `/autograder`). Denying traversal at the root denies everything beneath it regardless of the modes the platform's files arrived with, touches one inode instead of recursing, and is sufficient because the working copy lives outside the root and the student process never needs to traverse in.

One side effect to document rather than fix: in the tier-two check `/grade` is a host bind mount, so the `chmod 700` propagates to the instructor's fixture directory on the host. Far milder than the `chown` case that motivated the copy — they still own it, and `700` on one's own directory is unremarkable — but it should be learned from the docs, not discovered.

**Startup sequence.** Enough ordered steps have accumulated that prose alone would get this implemented wrong. In order, before any test runs:

1. Resolve platform and adapter (§3 `__main__.py`).
2. `chmod 700` the platform root.
3. Remove and recreate the working-copy directory.
4. Copy the submission in.
5. `chown -R student:student`, mode `700`.
6. Attach the path attributes; parse `data.json` / `submission_metadata.json` (§4).
7. Discover tests and run.

Steps 3–5 happen **once per run, unconditionally** — not per test, and not contingent on whether any test actually calls `isolation.py`. Unconditional keeps `student_dir` meaning one thing regardless of how a suite is written; once-per-run is what makes compilation in `setUpClass` viable. The consequence to state in author-facing docs: **tests are not isolated from each other's mutations of `student_dir`**, which belongs next to the existing warning that execution order is independent of display order (§4 "Test display order") — same family of test-independence hazard.

Locally the copy still happens, with no `chown` (there is no `student` user), so `student_dir` points at the same kind of place in both environments. Tier one therefore copies twice — the fixture root to a working tree, then the submission out of it into the working copy — which is redundant and harmless, and noted here so it doesn't read as an oversight.

**Not yet decided / out of scope for this pass**: resource limits (CPU/memory/process-count/wall-clock/network) beyond filesystem access, which is an adjacent but distinct concern worth its own pass later.

The subprocess *communication protocol* is largely settled by the framing above and no longer needs its own design pass: the primitive is "run this command line, give me back exit code and captured output," not an RPC into an importable library. The earlier open question here assumed the harness would hand a test off to student code and collect a verdict, which presupposed Python-to-Python submissions; since submissions are frequently neither Python nor importable, the instructor's test stays in the harness process and treats the student program as an external command. What remains genuinely open is narrower: whether anything beyond stdout/stderr/exit code needs to cross the boundary (e.g. structured results from a student program that emits JSON), which can wait for a real assignment that wants it.

## 9. Non-goals (for now)

- Supporting PrairieLearn's standard `pl-external-grader-results` element.
- Supporting Gradescope's zip-based (non-Docker) autograder path.
- Leaderboard-equivalent functionality on PrairieLearn.
- Step-debugging *student* code. Submissions are frequently not Python at all (a program to compile and invoke rather than a module to import), so the harness targets instructor and harness code for debugger support and captured-evidence reporting for everything on the other side of the process boundary — see §3 "Local development workflow."
