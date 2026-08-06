# PLGSHarness Specification

## 1. Purpose

A Python `unittest`-based harness that runs a test suite and records its results — pass/fail status, scores, and arbitrary author-defined metadata — to a structured JSON file. Test authors write tests once, using decorators, without branching on where the results end up.

The harness ships two built-in **profiles** — **PrairieLearn** (external grading) and **Gradescope** (manual Docker autograder) — each bundling the adapter (where to find the submission, where to write results), serializer (internal result model → that platform's JSON shape), and default submission schema (§4) needed to run a suite unmodified on that platform. A third, **generic** profile covers any deployment that's neither: submission location, results location, and the required-field schema are all independently configurable, rather than assumed. See §3 "Profiles."

Style reference: [gradescope-utils](https://github.com/gradescope/gradescope-utils) decorator syntax (not necessarily its implementation) — see `project_goal.md`.

## 2. Platform facts (verified against docs)

### PrairieLearn (external grading)
- Container is given `/grade` containing `/grade/data/data.json` (params/answers), `/grade/student/` (submission), `/grade/tests/`, `/grade/serverFilesCourse/`.
- Must write `/grade/results/results.json`, **≤1MB — above that PrairieLearn reports an error rather than truncating, so an oversized file yields no grade at all.** Staying under it is therefore a hard guarantee the serializer owes, not a quality target; see §6 item 4 for how it is met.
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
Gradescope is the constrained side (fixed schema, fixed decorator vocabulary it already understands). PrairieLearn is the flexible side (only `score` is fixed; everything else is negotiated between our serializer and our own future rendering element). Practical implication: **design the internal result model to match what Gradescope needs, and make the PrairieLearn serializer emit that same shape (or a superset) rather than a stripped-down one.** The custom PL element then just needs to know how to read it.

## 3. Architecture

### Directory layout

```
harness/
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
  adapters/
    gradescope.py
    prairielearn.py
    generic.py
  serializers/
    gradescope.py
    prairielearn.py
    generic.py
  __main__.py
```

### Core modules

**`decorators.py`** — `field(name, schema=None)`: the single decorator factory (see §4). Method-scope only — seeds that test's `self.grading` with a default value, applied at class-definition time; routes to attribute assignment or dict-item assignment on `self.grading` depending on whether `name` is one of the harness's own core fields (§4 "Harness-level fields vs. field decorators"). The optional `schema` is the `GradingFields` extension `name` must be a declared key of, validated at import time so a decorator can never name a key its `TypedDict` doesn't have (§4 "Keeping the two representations honest"); omitted, no check runs, which is what keeps the freeform bracket side usable. Also defines `FieldDecorator[V]`, the `Protocol` a declaration site annotates with to give a decorator its value type — `field()` cannot derive one, since the type system has no `TypedDict` key-indexing operator, and an un-annotated decorator degrades to `Any` by design. Ships a pre-built `field()` instance for each harness-level field that takes one (`name`, `message`, `hide_errors`, `display_order`, `weight`, `status` — `score` and `diff` have none, both being dynamic-only) — course authors, and profiles, mint their own the same way for anything else.

**`errors.py`** — the harness's two exception roots, deliberately unrelated to each other. **`HarnessError(Exception)`** is the base class of every error the harness itself raises: the pool-arithmetic violations (§4 "What a test is worth"), two registered `HarnessPolicy` or submission-schema subclasses, an unconfigured required `PseudoField`, an undecorated schema subclass, `@extra_credit` on the PrairieLearn profile, `@weight` above `1.0`, assignment to the resolved `weight`, a `score` outside `[0.0, 1.0]`. **`UngradableError(Exception)`** is not an error the harness raises but a signal a *course author* raises, to declare that a run cannot produce a grade (§5 "Attributing an exception"). They share no base because they are different kinds of thing — one reports a defect, the other requests an outcome — and nothing in the harness ever needs to catch both as one category. Author-facing code catches both by name when it catches broadly; see §5. Both are ordinary `Exception` subclasses with no construction-time side effects and no special catch semantics; a course that catches one has caught it (§5 "Attributing an exception").

**`weighting.py`** — the decorators that determine what a test is *worth*, and the resolution that turns them into numbers: `@weight(f)`, `@penalty(f)`, `@extra_credit(f)`, `@section(s)`, the `Section` class, and the `MAIN` sentinel (§4 "What a test is worth: `@weight`, sections, and the 100% pool"). Only `@weight` is a `field()` instance; the other three are not, because they don't merely seed a `self.grading` field — `@penalty`/`@extra_credit` place a test *outside* the weighted pool and invert or zero its computed default, and `@section` is class- or method-scoped membership, not a per-test value. This module also owns the discovery-time resolution pass that walks every collected test, assigns each one its effective weight (declared, or an equal share of its scope's remainder), and raises on any of the pool violations §4 enumerates — all before the first test runs. Every profile-shipped bracket-side field gets one — Gradescope's `tags` and `visibility` decorators live in `serializers/gradescope.py` next to the `TypedDict` that declares them (§4 "Profile-shipped fields get decorators too"); a course's own custom fields may have one if the course wants the sugar, and work fine without. (Submission-level/top-level fields are declared differently — as dataclass fields on a `RequiredSubmissionFields` subclass (a profile's own, or a course's), see `submission.py` and §4 — `field()` never applies to that scope.)

**`state.py`** — `Grading[F]`: hybrid object backing `self.grading` — attribute access for the harness's fixed core fields (`self.grading.score = 7`), bracket access for everything else (`self.grading["tags"] = [...]`; fresh per test, typed `Grading[F]`, `F` the type argument of the `GradingData[F]` mixin on the enclosing `TestCase`, the type parameter's declared default when the mixin is absent or unparameterized, or `Any` — checking disabled — when the course opted out with `GradingData[Any]`; see §4 "Four ways to spell a class's vocabulary"). The bracket side stays freeform: any key settable with no declaration, typo-checkable via TypedDict + runtime backstop; the dot side is a fixed, harness-defined set, typo-checked the same way ordinary attribute access is (see §4 "Harness-level fields vs. field decorators"). `self.submission` is a different kind of object entirely (fully attribute-based, no bracket side at all) — see `submission.py`. Also defines `Omit` (sentinel) and `Omittable[X]` (type alias for `Union[X, OmitType]`) — shared by `self.grading`'s fields (both sides) and `self.submission`'s dataclass fields, since all need the same "this field may be left out of the output" vocabulary (see §4 "Omitting a field").

**`submission.py`** — `RequiredSubmissionFields`: the core's own dataclass base — imposes exactly one field, `message: Omittable[str] = Omit`, the submission-level counterpart of the per-test `message` (§4 "Harness-level fields vs. field decorators"). It is the one piece of top-level feedback that is genuinely platform-independent — every target has somewhere to put a sentence addressed to the student — and defaulting to `Omit` means a deployment that never sets it never sees it in the output, so this imposes a capability rather than a requirement. Nothing else is imposed. Every field on every class in this hierarchy must carry a default (needed for zero-arg instantiation and for dataclass field-ordering across inheritance to stay valid). `__init_subclass__` registers course-authored subclasses (not profile-owned ones, which opt out via a `register=False` class-creation kwarg) into a module-level registry, so the harness can find the single course-defined schema at discovery time — the same import-time harvesting moment used elsewhere in the harness (see §4). Each profile (below) provides its own `RequiredSubmissionFields` subclass with whatever fields *it* requires — Gradescope's and PrairieLearn's both need `score`, a generic deployment may need something else entirely, or nothing — see §4 "self.grading vs self.submission" and "The accumulating score field".

**`policy.py`** — `HarnessPolicy`: the run-scoped harness-behavior config singleton — `grading_typo_check`, `score_floor`, `score_ceiling` (§4 "Run-scoped behavior config: `HarnessPolicy`"). A plain class, **not** a `unittest.TestCase` subclass and not part of any `TestCase`'s MRO, so unittest discovery never collects it. Registered exactly like `submission.py`'s schema hierarchy — `__init_subclass__` records course-authored subclasses into a module-level registry, discovery validates that at most one exists and falls back to `HarnessPolicy` itself if none does — but with no per-profile tier, because unlike submission schemas nothing about these three values is platform-mandated. `__main__.py` resolves it at the same discovery-time moment it resolves the submission schema, before any test runs.

**`testcase.py`** — `HarnessTestCase(unittest.TestCase)`, **non-generic on purpose**: every type parameter a course might want to vary lives on a separate mixin (`SubmissionData[Sub]`, `GradingData[F]`) rather than on this class, so `HarnessTestCase` can appear in any combination of bases without committing anybody's parameter — see §4 "The four axes of a `TestCase`". It lazily attaches `self.grading` (hybrid, seeded from method-level decorators) to each test instance, fresh per test. `self.submission` and `self.test_results` are shared, not per-test state, so they're attached as class attributes on `HarnessTestCase` itself instead (submission once for the whole run; `test_results` grown per-class by `collector.py`) — this makes `self.submission`/`cls.submission` (and `self.test_results`/`cls.test_results`) resolve to the same objects inside a test vs. inside `tearDownClass`, with no separate access mechanism (see §4). The filesystem paths a test may use — `student_dir`, plus `server_files_course_dir` on the `PrairieLearnPlatformData` mixin — are attached the same way, for the same reason (one value for the whole run, identical inside a test and inside `tearDownClass`); see §4 "Filesystem paths a test may use". `self.submission` itself is populated once, after discovery validates exactly one registered schema class exists (or falls back to the active profile's own default schema if none was registered), by instantiating it with zero arguments — every test gets it for free, with no per-class opt-in required (see §4). `__main__.py` owns both that population and the profile resolution it depends on, at discovery time, before any test runs. **Running a harness suite under a bare `python -m unittest` — which is what an editor's native test integration invokes — is not supported**: nothing resolves a profile, so `self.submission` is never attached. `HarnessTestCase` detects that state and fails with a message naming `python -m harness` and pointing at the debugging setup guide (§3 "Local development workflow"), rather than letting an `AttributeError` surface from whichever test happened to touch `self.submission` first. Editor integration was considered and dropped: supporting it required making resolution lazy *and* making result collection runner-independent, two mechanisms whose only purpose was per-test gutter debugging, which a launch configuration covers adequately without them. Statically typing `self.submission` to a course's specific schema subclass is a separate, opt-in step via the `SubmissionData[Sub]` mixin, and typing `self.grading`'s bracket side to a class's own field vocabulary is the same kind of step via `GradingData[F]` (§4 "The four axes of a `TestCase`"); neither mixin is required to run, and neither is declared here. `class_display_order: float | None = None` is declared here too — the class-scoped tier of the display sort, read by `collector.py` when it orders `tests[]` (§4 "Test display order"); `None` means "unset" and is deliberately not `0.0`, which is a real value an author may choose. It is the *only* config attribute declared here: `grading_typo_check`, `score_floor`, and `score_ceiling` are run-scoped, not class-scoped, and live on `HarnessPolicy` instead (`policy.py` above, §4 "Run-scoped behavior config"). `HarnessTestCase.__init_subclass__` rejects any of those three names appearing on a `TestCase` subclass, with a message naming the class, the attribute, and `HarnessPolicy` — setting them there used to be accepted and quietly meaningless in a multi-class suite, which is the failure this check exists to convert into an import-time error.

**`result.py`** — Platform-neutral dataclasses:
- `TestCaseResult(name, score, max_score, status, message, diff, display_order, ...)` — mirrors `self.grading`'s final state (core fields plus whatever bracket-side keys a profile or course added). `diff` is the computed diff model (§3 `diff/`), not the `DiffRequest` a test assigned — the request is an instruction, the model is the result, and only the latter is worth carrying past the point where the comparison actually ran.
- `RunResult(tests, total_score, execution_time, gradable, leaderboard, ungradable_reason, ...)` — mirrors `self.submission`'s final state, plus the collected `tests[]` and `total_score` — the harness's raw, unclamped, un-fielded, un-denominated total, a `0.0`–`1.0` weighted fraction of the submission (§4 "The accumulating score field"), for serializers to fold in and convert as each platform needs.
- `UngradableReason(phase, where, error_type, message, traceback, tests_not_run)` — the record of a run that halted (§5). `RunResult.ungradable_reason` is `None` for a run that completed, which is the single answer to "did this run finish," rather than leaving every reader to infer it from `gradable` (a field Gradescope's schema doesn't have) or from `len(tests)` (which a `tearDownClass` failure defeats — see §7 item 19).

**`RunResult.tests` holds results in execution order; display order is a derived view.** `tests` is exactly the order `unittest` ran things in, and `RunResult.tests_in_display_order()` computes the §4 sort from it on demand. Execution order is stored because it is strictly the more informative of the two — display order is derivable from it, and it is not derivable from display order — and because for the shared-state bugs that make ordering matter at all, execution order is the only useful one. It also makes a partial `tests[]` self-explanatory: the last entry is the last test that completed. Serializers call the derived view; nothing else does. The method lives here, rather than as a free function or on a serializer base class, because every sort key it reads (`section_rank`, `class_rank`, `effective_display_order`, `definition_index`) is already a field on `TestCaseResult` — sorting by keys the model already carries is not new knowledge pushed down into it. A `Serializer` base class or mixin was considered and rejected: serializers are pure functions from a dataclass to JSON (§6 item 5), a hierarchy introduced to home one sort would be a structural change to pay for a small need, and neither inheritance shape actually *enforces* the call — a base-class method still has to be invoked, exactly as forgettably as a module function.

**`collector.py`** — `unittest.TestResult` subclass that, after each test, reads the finished instance's `self.grading` (already merged: decorator defaults + any dynamic overrides), builds a `TestCaseResult` from it, and both records it into `tests[]` and appends it to the owning class's `cls.test_results` (grouped by class — unittest runs every test in a class before that class's `tearDownClass`, so the list is always complete by the time `tearDownClass` sees it, see §4); after the whole run, reads the shared `self.submission` once to build the top-level fields of `RunResult`. Records into `tests[]` in execution order and does **not** sort — the display sort is the serializers' (`RunResult.tests_in_display_order()`, §4 "Test display order"). Also owns each test's `score` fallback (`1.0` on pass / `0.0` on fail for a weighted test, `0.0` on pass / `1.0` on fail for a `@penalty` test, `1.0` on pass / `0.0` on fail for an `@extra_credit` test — see §4 "The accumulating score field"), and the profile-agnostic `total_score` it hands to `RunResult`: each test's resolved `score` multiplied by the effective weight `weighting.py` assigned it at discovery, summed, giving a `0.0`–`1.0` fraction of the submission. `collector.py` has no notion of which submission field, if any, that total ultimately belongs in, nor of what point value a platform denominates it in; both are each serializer's job (see `serializers/` below).

**The collector also determines an `UngradableReason`'s `phase` and `where`, entirely from the shape of what `addError` hands it** — no instrumentation of `unittest`'s lifecycle is required, and none is done (§7 item 19). A class- or module-scoped hook failure arrives as a `_ErrorHolder` whose id already names both the hook and its location (`setUpClass (course.test_sort.TestSort)`, `setUpModule (course.test_sort)`, and the `tearDown` equivalents). A test-module import failure arrives as a `_FailedTest` — **which the collector must recognize explicitly**, because `unittest`'s loader swallows the `ImportError` and substitutes a placeholder that errors exactly like an ordinary test would. §5 requires a failed import to halt the run as ungradable, and the origin rule currently reaches that answer only incidentally (the `ImportError`'s frames are in the loader, not the submission root); recognizing the placeholder is what makes it hold by the stated rule rather than by luck, and the failure it prevents — one broken import becoming a single failed test while the other thirty-nine get graded — is precisely what §5 exists to stop. Anything else arriving at `addError` is a real `TestCase` and takes the phase `test`. `where` is stored as `unittest`'s own id verbatim and `phase` derived from it by prefix match, with an `unknown` fallback, so a change to those private id formats costs a label and never the underlying record.

Being a `TestResult` subclass, the collector is installed by whoever constructs the runner — always `runner.py`, since a harness run is always driven by `__main__.py` (see `testcase.py` above on why bare `python -m unittest` is unsupported). No mechanism is needed to make collection independent of the runner.

**`runner.py`** — `unittest.TextTestRunner` subclass; wraps the whole run in try/except so a crash still yields a valid `RunResult` with `gradable=False` instead of no output. That catch is disabled by `--no-catch`/`HARNESS_DEBUG=1` (§3 "Local development workflow"), which re-raises instead — a deliberate, local-only violation of §5's never-exit-without-results.json rule, since a swallowed exception is invisible to a debugger's break-on-uncaught. **This flag must never take effect in a deployed container**: the entrypoints don't pass it, and it is ignored outright unless a root override (below) is in effect — a real deployment roots at `/autograder` or `/grade` with no override, so the escape hatch is unreachable there no matter what environment a student's submission somehow influences.

**`local.py`** — scaffolds a fixture root, runs the real profile against it, and reports where everything landed. Development-only; never invoked by a deployed entrypoint. Whether this is a dedicated `harness local` CLI, flags on `python -m harness`, or something thinner is §6 item 6 — the module is listed here for the capability, not as a commitment to a command surface. See §3 "Local development workflow."

**`diagnostics.py`** — the run's instructor-facing diagnostic log, written **incrementally** to a separate file under the adapter's results directory — never into `results.json`. It exists for one failure the rest of the machinery cannot reach: a container killed by the platform's timeout dies on SIGKILL, so `runner.py`'s catch never runs, the emergency writer never runs, and nothing at all is recorded (§5). PrairieLearn retains every file written under `/grade` in its Jobs Page Report no matter how the container exits (§2), so a file flushed as the run proceeds is the only artifact that survives being killed — and the last entry in it names the test that was in flight when the kill landed. Records per-test timing (including diff time), every diff that hit its `Diff_Timeout` and is therefore approximate, what `diff/trim.py` removed and why, what the §6 item 4 ladder dropped to fit the payload, and whether compression fired. Deliberately **not** student-facing and deliberately not subject to the 1MB rule, which governs `results.json` alone; it is nevertheless written with a size cap, since nothing else bounds it. On Gradescope the same content goes to **stdout**, which the platform captures independently of results.json — the channel §3 `serializers/` already uses for the ungradable traceback — rather than to a second file.

Folding this into `results.json` instead was considered and rejected on PrairieLearn's own advice: it would mean rewriting that file as the run proceeds, opening with `gradable: false` so a kill mid-run cannot be mistaken for a valid submission, flipping it to `true` at the end, and keeping the file under 1MB **at every intermediate moment** — three invariants to hold correct under a process that can die between any two writes, to avoid one extra file.

**`diff/`** — everything about comparing expected output to a student's, split so that the parts with different reasons to change stay separable. `request.py` owns `DiffRequest`, the field a test assigns to ask for a diff (§4 "Diffing student output"). `engine.py` wraps `diff-match-patch`: the two-stage pipeline (line alignment via `diff_linesToChars`/`diff_main`/`diff_charsToLines`, then character-level `diff_main` within each changed line pair), `diff_cleanupSemantic` on every diff produced, the per-request `Diff_Timeout`, and the elapsed-time check that marks a diff approximate when the budget was consumed. `model.py` holds the platform-neutral diff result the engine produces and `result.py` carries. `render.py` turns that model into HTML — visible whitespace glyphs, collapsible unchanged runs, prev/next navigation — and is used by the Gradescope serializer; the PrairieLearn element renders the same model itself and does not call it. `trim.py` owns runaway-output trimming, which runs *before* diffing.

**`isolation.py`** — runs a student submission as a subprocess under the unprivileged `student` user, returning a result object retaining argv, working directory, environment, exit code, timeout status, and complete stdout/stderr. The capability the harness *offers* for running untrusted code behind a filesystem boundary; instructor tests opt into it, nothing enforces its use, and its semantics are identical with or without the privilege drop so local and deployed test code match. See §8.

### `adapters/`

Every path each platform adapter uses sits under a single root — `/autograder/{submission,results,submission_metadata.json}` and `/grade/{student,data,tests,serverFilesCourse,results}` — so both take a `root` constructor parameter defaulting to that platform's fixed path, with a `from_env()` wrapper reading `HARNESS_GRADESCOPE_ROOT`/`HARNESS_PL_ROOT` (the same constructor-plus-`from_env()` shape `GenericAdapter` already has). This is the entire mechanism behind local development (§3 "Local development workflow") and behind the harness's own tests, which construct adapters against a `tmp_path` directly. It does not reconsider "Gradescope's and PrairieLearn's profiles are fixed" (§3 "Profiles"): the *relative* structure, the schemas, and the field names stay exactly as the platforms dictate — only where the tree is rooted moves, and only when explicitly told to.

- **`gradescope.py`** — locate `<root>/submission`, `<root>/results`, `<root>/submission_metadata.json` (§4 "Platform-provided input data"); `root` defaults to `/autograder`.
- **`prairielearn.py`** — locate `<root>/student`, `<root>/data/data.json`, `<root>/results`, `<root>/serverFilesCourse` (§4 "Filesystem paths a test may use"); `root` defaults to `/grade`.

**Each adapter also names where `diagnostics.py` writes**, for the same reason it names everything else: the location is platform knowledge, and the diagnostic log has to be openable before the first test runs. PrairieLearn's is a file beside `results.json` under `<root>/results`, which the Jobs Page Report retains however the container exits (§2). Gradescope has no equivalent retained-file channel, so its adapter directs the same stream to **stdout**, which the platform captures regardless.

What an adapter locates is the submission directory **the platform provided**, which is not the directory tests see: the harness copies it into a working copy and exposes only that as `student_dir` (§8, §4 "Filesystem paths a test may use"). The platform's own directory is an adapter-internal detail, deliberately never surfaced to test code.
- **`generic.py`** — `GenericAdapter(submission_dir, results_path)`: a plain dataclass — the real config surface for a non-Gradescope/non-PrairieLearn deployment. `GenericAdapter.from_env()` reads `HARNESS_SUBMISSION_DIR`/`HARNESS_RESULTS_PATH` and constructs one, for the common container-entrypoint case; anyone embedding the harness as a library instead of via `python -m harness` can construct `GenericAdapter` directly and skip the environment entirely (see §3 "Profiles").

**Each adapter also owns the emergency writer** — the last-resort path for the one failure the ordinary machinery cannot report on, a serializer that raises (§5). It lives here rather than in `serializers/` for the deciding reason that it must share no code with the thing that just broke; the adapter is additionally the right home because it is already resolved by the time any serializer runs (which is exactly the scope of §5's never-exit-without-results.json guarantee) and already knows its platform's minimal shape — `{"gradable": false, ...}` on PrairieLearn, `{"score": 0, ...}` on Gradescope. It serializes **only the `UngradableReason`**, never the `RunResult`: the reason record is six fields of `str`/`list[str]` and trivially safe to `json.dumps`, whereas re-serializing `tests[]` means re-entering the code that failed, quite possibly on the same unserializable value. Two tiers, because even this can fail — a broken `__str__` on an exception argument takes it down — so it is itself wrapped, with a fixed constant blob behind it.

### `serializers/`

**Diffs are computed once, in the grading container, and never by a renderer.** Both serializers receive the same already-computed diff model (§3 `diff/`, §4 "Diffing student output") and differ only in how they carry it: Gradescope's calls `diff/render.py` to produce HTML, because its `output` field is a string and the platform renders it; PrairieLearn's emits the model structurally for the custom element to render. Computing in the grader rather than at render time is not an optimization but a scheduling decision — the grading container's timeout is configurable up to 600s (§2), while a PrairieLearn element must have the whole page rendered within 5–10 seconds, and a single hard diff can consume ten. Element-side caching does not rescue that, because the render that must fit the budget is the *first* one, which is the student who has just submitted. See §6 item 4.

**Ordering `tests[]` for display is every serializer's own step**, not the collector's: `RunResult.tests` arrives in execution order and each serializer calls `RunResult.tests_in_display_order()` (§3 `result.py`, §4 "Test display order"). Display order is a property of the displayed artifact, so it belongs to the code that produces one. This is one implementation and three explicit call sites — **including `generic.py`**, which would otherwise emit execution order purely by omission. On Gradescope the step is load-bearing rather than cosmetic: the harness ships no `number` field at all (§4 "Gradescope's own `number` field, retired"), so Gradescope falls back to array position and the serializer's ordering is the only thing controlling what a student sees.

- **`gradescope.py`** — `RunResult` → Gradescope's fixed results.json schema. Folds `RunResult.total_score` into `self.submission.score` if the course never set it directly, clamps to `score_floor`/`score_ceiling`, then multiplies by `max_points` — the `PseudoField[float]` on `GradescopeSubmissionSchema` (§4 "`PseudoField[X]`: serializer input that is never output") — to convert the harness's `0.0`–`1.0` fraction into the absolute points Gradescope's top-level `score` expects (§2). The same factor produces each test's `max_score` (its effective weight × `max_points`) and `score` (its resolved fraction × that). This is the only conversion Gradescope needs and the only thing `max_points` is for; results.json has no top-level `max_score` field to write it into, which is exactly why it's a pseudo-field. Also owns `GradescopeRequiredFields(score)`, `GradescopeSubmissionSchema(GradescopeRequiredFields)` (`execution_time`, `visibility`, `stdout_visibility`, `output`, `extra_data`, `leaderboard`, and the `max_points` pseudo-field), and the per-test `GradescopeGradingFields` (`tags`, `visibility`) together with the `tags`/`visibility` decorators that mirror it (§4 "Profile-shipped fields get decorators too") — Gradescope's default schemas, co-located with the serializer since both express the same fixed, externally-mandated shape (see §4). Also owns `GradescopePlatformData`, the non-generic mixin carrying `submission_history` (§4 "Platform-provided input data").

**This serializer is also a renderer**, which no other one is. Gradescope's schema mandates a per-test `output` *string* (§2), and the harness no longer has a harness-level field of that name to copy into it (§4 "Harness-level fields vs. field decorators"), so the string has to be composed here — from `message`, the rendered diff (`diff/render.py`), and the invocation record. Both of Gradescope's `output` fields survive the harness-level field's removal, as **Gradescope-specific** schema fields rather than harness-generic ones: the per-test one described here, and the submission-level one that carries the ungradable student-facing message (§7 item 19), which is unaffected by any of this. What happens when a course sets the Gradescope-specific `output` *and* `message` on the same test is deliberately still open — §6 item 9. **All four of these are exported individually, not only through the bundle**, and `GradescopeTestCase` — the ready-made combination of the platform mixin, `SubmissionData[GradescopeSubmissionSchema]`, and `GradingData[GradescopeGradingFields]` — is one assembly of them, never the only route to any of them (§4 "The four axes of a `TestCase`").
- **`prairielearn.py`** — `RunResult` → our own results.json schema (superset-compatible with the internal model; consumed later by our custom pl-question-element). Same fold-and-clamp as Gradescope, and **nothing further**: `RunResult.total_score` is already the `0.0`–`1.0` fraction PL's `score` requires (§2), so the division-by-total-points step an earlier revision specified here no longer exists — the weighting model produces PL's native unit directly (§4 "What a test is worth"). Also owns the discovery-time rejection of `@extra_credit` on this profile: PL clamps `score` to `0.0`–`1.0` and has no way to represent a total above full marks, so extra credit on PL must be split into separate PL questions ([assessment docs](https://docs.prairielearn.com/assessment)) rather than expressed inside one grading run. Accepting the decorator and silently discarding the points would be the quietest possible wrong answer, so it is a startup error naming the test — the same treatment `--submission` gets under `--profile prairielearn` (§6). `@penalty` is unaffected and works normally on PL, since the default `score_floor` of `0.0` keeps the total in range. Also owns `PrairieLearnRequiredFields(score)` — PrairieLearn's own hard requirement (§2); no convenience tier yet, pending the custom pl-question-element design (§6), which is also where PL's own equivalent of a `visibility` field (if any) will be decided. Also owns `PrairieLearnPlatformData`, the non-generic mixin carrying `data` and `server_files_course_dir` (§4 "Platform-provided input data", "Filesystem paths a test may use"), exported individually like Gradescope's, and `PrairieLearnTestCase`, the bundle of it with `SubmissionData[PrairieLearnRequiredFields]` — and, deliberately, **nothing on the per-test vocabulary axis**, because PL ships no bracket-side fields of its own yet (§4 "The four axes of a `TestCase`"). When it does, they get decorators alongside the declarations, the same as Gradescope's.
**Serializers introduce no run-varying values of their own** — no timestamps, hostnames, iteration-order nondeterminism, or names invented during serialization reach results.json unless a field's entire purpose is to carry one (`execution_time`). Given the same fixture, the same submission, **and the same configured paths**, two runs produce byte-identical output. This costs nothing to honor now and is what keeps golden-file/snapshot comparison viable later (§6); the feature itself is deliberately deferred, but determinism can't be retrofitted cheaply once several serializers have each violated it in their own way.

The paths qualifier is load-bearing, not a hedge. Absolute paths legitimately reach `output` by routes the serializer doesn't control: tracebacks carry the test file's path, and `isolation.py`'s copy-pasteable repro command embeds argv and working directory by design (§8). A deployed container satisfies the qualifier automatically, since every path in play is fixed; a local run satisfies it under `--keep-root`, which pins the working tree, but not under the default temp tree, where the tree's name changes every run. The earlier, unqualified form of this rule ("two runs over the same fixture produce byte-identical output") was false for that default local case, and stating the condition makes the constraint checkable — "did the serializer invent this value?" has an answer, where "is this byte-identical?" quietly depended on how the run was launched. Nothing is conceded beyond paths describing where a run happened; §6 item 5's two consumers both run against pinned paths either way.

- **`generic.py`** — `RunResult` → its own dataclass shape, reflected directly (no platform-mandated remapping — a generic deployment's `RequiredSubmissionFields` subclass names its own fields, and those names are exactly what ends up in the output JSON). Deciding which field (if any) `total_score` folds into, and whether/how it's denominated, is this serializer's own configuration to supply — the generic profile's equivalent of the naming decision Gradescope's and PrairieLearn's serializers make for themselves. **That configuration has a concrete home: `PseudoField[X]` declarations on the deployment's own schema** (§4 "`PseudoField[X]`: serializer input that is never output") — a `PseudoField[str]` naming the fold-in field, and, if the deployment denominates its score in points rather than a fraction, a `PseudoField[float]` playing the role Gradescope's `max_points` plays. Both are inputs the serializer reads and never emits, which is the same shape Gradescope's conversion factor has; the vague "supply it somehow" this line used to carry is what that type exists to answer.

**Projecting an `UngradableReason` is each serializer's own decision**, and the three differ because their platforms do. `generic.py` reflects the field like any other, nested. `prairielearn.py` emits it structurally into our own schema alongside `gradable: false`; how the custom element *renders* it is deliberately still open (§6 item 1). `gradescope.py` has the constrained case and the settled answer (§7 item 19): top-level `output` carries a student-facing message — the grader failed, this is not your submission's fault, the `0` is not a final grade, contact your instructor — at `visibility: "visible"`; the full traceback goes to **stdout** at `stdout_visibility: "hidden"`; and `tests[]` carries every test that actually ran **plus one synthetic entry** holding a structured summary of the reason (phase, `where`, error type, message, how many tests ran, and a pointer to the autograder output for the full traceback), scored `0`/`0` so it stays out of the arithmetic, sorted first so it leads the instructor's view. **Every entry is forced to `visibility: "hidden"` on this path**, author-set values included — the instructor gets the complete partial breakdown, and the student gets no test list at all rather than a screen of green checkmarks next to a zero. That override is a serializer projection on a failure path, not the field-*value* validation §4 forbids.

Two things about that shape are not arbitrary. The synthetic entry does not violate `tests[]`'s invariant (§7 item 19 — *these tests ran to completion*), because the invariant governs `RunResult.tests`, the model, and this entry is manufactured during serialization and exists nowhere else; it is the same model-records-everything/serializers-project split applied in the other direction. And stdout is redundant with the synthetic entry **on purpose**: it is captured by Gradescope independently of results.json, so it is the only channel that survives the emergency writer itself failing, and a traceback is going there anyway. `extra_data` was tried first and rejected on evidence — it renders in neither the student nor the instructor web UI, reaching an instructor only through the *next* submission's `submission_metadata.json` (§4 "Platform-provided input data"), which delivers a crash record strictly after it could have been useful.

### `__main__.py`

Profile detection, test discovery, run, serialize, write results.json. Resolving no profile at all (neither a known platform's paths nor generic configuration present) is a hard failure — see §5.

**Detection precedence**, highest first:

1. `HARNESS_PROFILE` — explicit, wins over everything.
2. A root-override env var (`HARNESS_GRADESCOPE_ROOT`/`HARNESS_PL_ROOT`, §3 `adapters/`) — setting one both selects that profile and re-roots it, so local development needs one variable for profile and location. (`HARNESS_TESTS_DIR` is orthogonal and never participates in profile selection — see below.)
3. Path sniffing — `/autograder` exists vs `/grade` exists.
4. `GenericAdapter.from_env()`.
5. Hard failure.

**Where discovery starts is its own setting, independent of the adapter root.** `tests_dir` — constructor parameter plus `HARNESS_TESTS_DIR`, the same shape as the root override — names the `unittest` discovery start directory. It is deliberately *not* derived from the adapter root, even though PrairieLearn's real layout does place the suite inside it at `/grade/tests` (§2): the root locates the data a platform hands us (submission, `data.json`, results), never where code lives. Deriving one from the other would mean an instructor with three local fixture roots needs three copies of their test suite, one per root, kept in sync by hand — and a stale copy produces a confident all-green local run against code that isn't the code being edited.

**Default is the current working directory, with deployed values set explicitly by the entrypoints** — the PrairieLearn entrypoint passes `/grade/tests`, Gradescope's passes wherever the image placed the source (§3 "Docker packaging"). A root-relative default (`<root>/tests`) was rejected despite matching PL's layout: re-rooting locally would silently relocate discovery into a fixture directory containing no tests, and "0 tests ran" is a confusing way to learn about a configuration rule nobody stated. Making each platform's real path visible in its own entrypoint is both more explicit and easier to correct.

**The current working directory is an input to that one default and nothing else. The harness never reads it for anything else and never changes it.** There is deliberately no `HARNESS_CWD` or equivalent: the only thing cwd feeds is `tests_dir`'s default, `HARNESS_TESTS_DIR` already sets that directly, and a second indirect spelling of the same setting — under a name that doesn't say so — would need a resolution order nobody could guess. Precedence stays the conventional one (§6 item 6): an explicit `tests_dir` flag, if flags exist at all, beats `HARNESS_TESTS_DIR`, which beats the cwd default.

Cwd is therefore set by whatever launches the process — the shell's `pwd` locally (which is why `python -m harness` from a course repo's root just works), the `cwd` field of a debugger launch configuration, or an explicit `cd` in a deployed entrypoint (§3 "Docker packaging"). **The harness must never `chdir`.** Chdir'ing to `student_dir` in particular would be actively harmful: every relative path in an instructor's test (`open("expected.txt")`) would then resolve against student-controlled files, letting a submission shadow the instructor's own expected-output file. `isolation.py` sets cwd per-subprocess instead (§8), which is the correct scope — process-local, not global. For the same reason instructor tests must not call `os.chdir` either: it is process-global and leaks into every test that runs afterward, and `isolation.py`'s `cwd=` parameter covers the legitimate need. Every path the harness exposes to tests is absolute and resolved at attach time (§4 "Filesystem paths a test may use"), so a stray `chdir` cannot invalidate one.

**Resolution failure must produce an actionable error, not a stack trace.** On a developer machine this failure is the *expected* first experience, not an anomaly: an instructor running the harness before configuring a fixture hits step 5 every time, and a bare `RuntimeError` there reads as a broken harness rather than as missing configuration. The message must state which variables were checked and found unset, which platform paths were sniffed for and not found, and where the documented local setup lives (§3 "Local development workflow"). This is a hard requirement on the message itself, not just on the failure — the failure is correct; only its legibility is in question. The same standard applies to the separate failure `HarnessTestCase` raises when a suite is run outside the harness entrypoint entirely (§3 `testcase.py`).

**Setting both root overrides at once is an error, not a tiebreak.** The harness has no basis for guessing which one was meant, and picking one silently would produce a full, plausible-looking results.json for the wrong platform — the failure mode hardest to notice. Same for a root override naming a directory that doesn't exist: fail immediately rather than proceeding into an adapter that will fail more confusingly later. (Locating things stays env-configurable; grading *behavior* does not — `grading_typo_check` deliberately rejected env vars for that reason, §7 item 5.)

### Python version

**Python 3.14 or newer.** The floor is a hard requirement, not a preference: PEP 696 type-parameter defaults (`class GradingData[F: GradingFields = GradingFields]`) are load-bearing for §4's typing model — without them a bare, unparameterized mixin silently degrades to `Any` and every typo it was written to catch goes unflagged — and native support arrived in 3.13. The alternative, a `typing_extensions` backport, was rejected: it would be the project's only runtime dependency, in an image whose whole job is to run reliably in someone else's grading container, to avoid a version bump we fully control (we build both images, §3 "Docker packaging"). 3.14 rather than 3.13 because there's no reason to target the older one and PEP 695/696 syntax is settled there. The same floor applies to a course's local development environment, since the harness is imported by their test suite.

Nothing else in the harness depends on 3.14 specifically.

**Third-party runtime dependencies are permitted, and a vetted library is preferred over a hand-rolled equivalent.** This reverses an earlier stdlib-only stance. That stance was never argued for on its own merits — it was generalized from the `typing_extensions` reasoning above, which is a narrow argument (a whole dependency to avoid a version bump we fully control is a bad trade) that says nothing about libraries solving problems we would otherwise have to solve ourselves. Treating it as a blanket rule produced a hand-written diff engine on top of `difflib` where a well-established one already exists, with worst-case behavior nobody had measured (§6 item 3).

The harness's one runtime dependency today is **`diff-match-patch`** (§4 "Diffing student output"). One constraint governs any future addition that the PrairieLearn *element* would need rather than the grading container: a course installs element libraries into its own course directory ([PL docs](https://docs.prairielearn.com/question/runtime/#installing-libraries-in-your-course)), and that path only works for **pure-Python** packages — anything linking a C library cannot be installed there. `diff-match-patch` satisfies this (verified: no native extensions); `ocdiff`, otherwise a strong candidate, does not and was ruled out on that basis. The constraint does not currently bind, because diffs reach the element already computed (§6 item 4) and the element needs no diff library of its own — but it governs the moment anything is asked of the element that the grader hasn't already done.

**How the floor is enforced: `requires-python = ">=3.14"` in `pyproject.toml`, and a pinned base image.** Those are the two paths a course can arrive by, and each is covered by the ordinary mechanism for it — pip refuses the install on an older interpreter, and the deployed containers run whatever Python we built in (§3 "Docker packaging"). A runtime version guard was considered and rejected as redundant with both. It also can't live where it would be needed: the syntax that fails to parse is in the mixin modules, so a guard would have to sit in a deliberately syntax-compatible `__init__.py` and run before importing anything real — machinery to produce a better message in the one uncovered case, a course that vendors the source tree or points a second, older interpreter at an install made for 3.14. If that turns out to happen, the guard is cheap to add then; building it now would be guarding against a deployment shape the project doesn't have.

### Docker packaging

One image with the harness installed; two thin entrypoints (`run_gradescope`, `run_autograder`) both invoking `python -m harness`, differing only in which profile gets selected and which test-discovery directory is passed (§3 `__main__.py` — PrairieLearn's suite lives at `/grade/tests`, Gradescope's wherever the image placed it). A deployment targeting neither platform writes its own thin entrypoint the same way, invoking `python -m harness` with `HARNESS_SUBMISSION_DIR`/`HARNESS_RESULTS_PATH` set (or, if embedding the harness as a library, calling it directly with a `GenericAdapter` it constructs itself).

**Each entrypoint `cd`s to a fixed, neutral, harness-owned directory as its first action**, before invoking `python -m harness`:

```sh
#!/bin/sh
cd /harness || exit 1
export HARNESS_TESTS_DIR=/grade/tests
exec python -m harness
```

Nothing deployed reads cwd (§3 `__main__.py` — both entrypoints pass `tests_dir` explicitly), so this line buys one thing: without it, cwd is whatever the platform's invoker happened to leave, plausibly differing between Gradescope and PrairieLearn, and a stray relative path in instructor code could then *accidentally work* on one platform and fail on the other. Pinning both to the same directory makes that failure identical everywhere, which is the only behavior worth having. Neutral is the operative word — not `student_dir` (relative paths would resolve against student-controlled files) and not `tests_dir` (relative paths would silently work deployed and break locally).

The image also runs the harness **as root**, which §8 requires; the unprivileged `student` user exists only for the subprocess the harness spawns.

### Profiles

A **profile** bundles the three things that vary by deployment target: an adapter (locates the submission, decides where results go), a serializer (internal result model → that target's JSON shape, including which submission field the harness's computed `total_score` folds into — see §4 "The accumulating score field"), and a default submission schema (§4 — the `RequiredSubmissionFields` subclass a course gets if it doesn't define its own). The harness ships three:

| Profile | Adapter | Serializer | Default schema |
|---|---|---|---|
| Gradescope | `adapters/gradescope.py` (fixed paths, §2) | `serializers/gradescope.py` (fixed schema, §2) | `GradescopeSubmissionSchema` |
| PrairieLearn | `adapters/prairielearn.py` (fixed paths, §2) | `serializers/prairielearn.py` (ours to define, §2) | `PrairieLearnRequiredFields` |
| Generic | `adapters/generic.py` (`GenericAdapter`, configured) | `serializers/generic.py` (direct reflection; deployer supplies the fold-in field name) | `RequiredSubmissionFields` (empty — a course must define its own, or have none) |

Gradescope's and PrairieLearn's profiles are fixed — neither their paths, schemas, nor field names are meant to be reconfigured, since both are dictated by the actual platform (§2), not by harness convenience. Everything the generic profile leaves configurable is exactly, and only, what those two platforms don't get a choice about either way.

### Local development workflow

Two tiers, deliberately: a fast, Docker-free loop for iterating on a test suite, and a container run for verifying platform integration before deploying. They answer different questions and neither substitutes for the other.

**Both tiers run the real profile.** Using the generic profile for local runs was considered and rejected: a profile bundles three things, not one, so a Gradescope-targeted suite run under the generic profile gets the reflection serializer and the empty `RequiredSubmissionFields` instead of `GradescopeSubmissionSchema` — exercising an output shape the deployed run will never produce. Nothing about PL's fraction conversion, the `score_floor`/`score_ceiling` clamp, or Gradescope's `tags`/`visibility` would be covered, and a PL suite calling `self.data` has no `data.json` location under `GenericAdapter` at all. Local passes, deployed fails, no error anywhere. The root parameter on each platform adapter (§3 `adapters/`) instead moves *only* where the tree is rooted, leaving adapter, serializer, and default schema exactly as deployed.

**The `harness local` command shown below is illustrative, not settled** — whether the workflow needs a dedicated CLI at all, and if so what its surface looks like, is §6 item 6. What *is* settled is the set of capabilities it stands for: scaffolding a working tree from a fixture, keeping that tree inspectable, disabling the top-level catch, and disabling stdout capture. Those are needed however they end up being invoked — a CLI, flags on `python -m harness`, environment variables, or nothing beyond what the adapters already expose. Read the syntax below as naming the capability, not fixing the spelling.

**A fixture is a complete root tree**, maintained by the instructor in their course repo, copied to a working directory per run (copied, never run in place — the same rule §8 applies to submissions, and it keeps student code from writing back into the fixture). `harness local --profile prairielearn --root fixtures/pl/off_by_one` copies the tree, creates `results/`, resolves the real profile against it, runs, and reports where the results and working directory landed.

For PrairieLearn the instructor supplies `data/data.json` and `serverFilesCourse/` themselves — both are assignment- and course-specific, with no generic form the harness could scaffold. **Scenarios are therefore separate root directories, not a submission swapped into a shared one.** This is not merely convention: on PrairieLearn the submission is not always a directory. File-editor and file-upload questions put the student's work in `<root>/student/`, but input-element questions deliver it as `submitted_answers` *inside `data.json`* — so "swap in a different submission" can mean editing a field in the same file the instructor supplies. A uniform submission-overlay model would fit only Gradescope.

Gradescope, where submissions genuinely are always just files (§2), gets one convenience on top: `--submission <dir>` overlays files into `<root>/submission`, and with no `--root` the CLI synthesizes a bare one. The common case is `harness local --profile gradescope --submission fixtures/correct` and nothing else.

**Debugging in an IDE — one workflow: a launch configuration.** The instructor commits a debug configuration that runs the harness against a chosen fixture, with `justMyCode: false` so harness code is steppable (without it, stepping into the harness is impossible whenever it's installed as a package rather than vendored). Breakpoints in test methods work normally: the test files are discovered from the instructor's own repo and never copied anywhere, so the file the debugger stops in is the file being edited. The run goes all the way through serialization, so the same session that hits a breakpoint also produces the results.json.

**Editor test-explorer integration is deliberately not supported.** Gutter icons and "Debug Test" invoke `python -m unittest <test_id>` directly, which resolves no profile and attaches no `self.submission` (§3 `testcase.py`). Supporting it would have required making profile resolution lazy and making result collection runner-independent — two mechanisms existing solely to enable per-test debugging, which a launch configuration already covers. The cost of dropping it is real but narrow: F5 runs the whole suite rather than one test. `HarnessTestCase` fails with a clear, actionable message when invoked this way, so an instructor who clicks a gutter icon out of habit learns why rather than debugging an `AttributeError`.

**Switching scenarios** means pointing the launch configuration at a different fixture — a second configuration, or an edit to the existing one's arguments. One scenario at a time is accepted as the working model; debugging is a one-scenario activity in practice, and no per-run scenario-selection mechanism is warranted.

**Escape hatches the debugger needs**, all local-only:

- `--no-catch`/`HARNESS_DEBUG=1` disables the top-level try/except (§3 `runner.py`), so a harness or instructor-code bug reaches the debugger instead of being folded into `gradable=false`.
- Whatever stdout capture feeds `self.grading.message` must be disableable, and is off by default under `--no-catch` — otherwise `print()` debugging silently vanishes into a results field.
- `--keep-root <path>` uses a stable, inspectable directory instead of a temp one, so the working tree survives the run. It preserves the tree *after* a run, not *across* the next one: every run wipes and recreates the working copy of the submission before copying anything into it (§8), so an instructor who inspects a kept tree and then re-runs will find that state gone. Correct — a run must start clean — but it should be learned from the docs rather than from confusion. Pinning the tree is also what makes local serializer output reproducible (§3 `serializers/`).

**Debugging what the harness cannot step into.** Submissions are frequently not Python — a program to compile and invoke, not a module to import — and stepping into student code is explicitly a non-goal; only instructor and harness code need to be debuggable. What replaces the debugger there is captured evidence: `harness/isolation.py` (§8) retains argv, working directory, environment, exit code, timeout status, and complete stdout/stderr, and its failure output includes a copy-pasteable command line reproducing the invocation against the kept root. Combined with `--keep-root`, local mode's real deliverable for these assignments is an inspectable working directory plus a command the instructor can rerun by hand — not results.json.

**Tier two: the container check.** Requires no harness feature — `docker run -v ./fixtures/correct:/autograder/submission -v ./out:/autograder/results <image> /autograder/run_autograder`, and the `-v ./fixtures/pl/correct:/grade` equivalent (Gradescope's own documented local-testing approach). It stays mandatory before deploying, because of what tier one structurally cannot cover:

- **Isolation is not exercised locally.** There is no unprivileged `student` user on a developer's machine, so `harness/isolation.py` runs the same command with the same capture and no privilege drop. A local pass never substantiates the security boundary — permissions, ownership, and traversal are only ever verified in the container, and then only for assignments whose tests route student execution through the utility at all (§8 — isolation is offered, not enforced).
- **A hand-written `data.json` is a snapshot of one `generate()` variant.** For a randomized PrairieLearn question, a local pass says nothing about the other variants; covering them means one fixture root per variant. This is the most likely "passes locally, fails deployed" path on PL, and it is the instructor's to cover.

Author-facing documentation must state both plainly, rather than leaving tier two's necessity implied.

**Documentation deliverable: a debugging setup guide.** None of the above is discoverable — an instructor cannot guess that a root override doubles as profile selection, that `justMyCode: false` is what makes harness code steppable, or that clicking a gutter icon is unsupported by design rather than broken. The docs must carry a concrete, copy-pasteable setup covering: a working launch configuration per profile (the root override, the tests directory, `justMyCode: false`), the escape hatches and when to reach for each, the fixture-tree layout each profile expects — including that PrairieLearn's `data/data.json` and `serverFilesCourse/` are the instructor's to supply — and an explicit note that editor test-explorer integration will not work and why. Shipping this as a working example directory in a course template repo is preferable to prose, since the whole thing is a handful of small files and prose invites transcription errors. Both error messages named in §3 `__main__.py` should point here.

**Documentation deliverable: an emphasized callout that every file and directory access goes through the supplied path attributes.** This is the single rule most likely to be broken by an instructor working from the platform's own documentation, and it needs to be prominent rather than buried in a reference table. It must state, in this order:

- **Use `self.student_dir`, `self.server_files_course_dir` (PrairieLearn only), and `Path(__file__).parent` — never a literal `/grade/...` or `/autograder/...`, and never a path relative to the current working directory.**
- **Why a hardcoded platform path is wrong twice over.** It breaks every local run, because the root moves (§3 `adapters/`). And even deployed it reads the *pristine* submission the platform mounted, not the working copy the student's program actually ran in (§8) — so a test asserting on generated output finds a file that isn't there, or a stale one from before the program ran. The first failure is loud; the second is silent, which is why it leads.
- **Why cwd is not a path.** The harness never `chdir`s and deliberately defines no working directory (§3 `__main__.py`); a relative `open()` resolves against whatever launched the process, which differs between a shell, a launch configuration, and a container.
- **`Path(__file__).parent`, not the discovery directory, for an instructor's own data files** — expected output, reference fixtures. The discovery root is not necessarily the directory containing the module asking for the file, so it breaks as soon as a suite grows subdirectories, and it breaks silently. `__file__` is always correct here, and unusually reliable in this harness specifically: test files are discovered from the instructor's own repo and never copied anywhere (§3 "Debugging in an IDE"), so it points at the real, edited file both locally and deployed.
- **Which attributes are platform-specific.** `server_files_course_dir` and `data` exist only on `PrairieLearnPlatformData`, `submission_history` only on `GradescopePlatformData` — on the mixins themselves, so a course reaches them by mixing the one line in, with or without the rest of that profile's bundle (§4 "The four axes of a `TestCase`"). The harness ships no name-prefix convention marking these (§4 "Filesystem paths a test may use" — the base class and the type checker already carry it), so this list is where that information lives, and it must be complete.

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

The dividing line: **does `collector.py` itself compute or act on this field, independent of platform, or does it exist purely to be copied into one platform's wire format?** Fields with real, platform-independent behavior are harness-level. Everything else is a field decorator, or a plain declared field with no decorator at all — course-defined, or shipped by whichever profile's schema actually needs it (see "`self.grading` vs `self.submission`" below and the per-profile serializer sections in §3).

**Harness-level fields** — a fixed, small set, accessed via ordinary attribute (dot) notation on `self.grading`, exactly like `self.submission`'s fields, and for the same reason: this is the harness's own vocabulary, known and typed up front, not open-ended:

| Field | Built-in decorator | Notes |
|---|---|---|
| `weight` | `@weight(f)` | the share of its enclosing scope (its section, or the submission) this test is worth, as a `0.0`–`1.0` fraction; feeds `total_score` (see "What a test is worth" and "The accumulating score field"). Left undeclared, a test takes an equal share of whatever its scope has left over — the reason this field, unlike the others here, has a *resolution pass* behind it and not just a default. **The one harness-level field that is read-only at test time** (see below) |
| `display_order` | `@display_order(float)` | controls where this test appears in `tests[]`; harness-invented, not from `gradescope-utils` at all — see "Test display order" below |
| `hide_errors` | `@hide_errors(msg)` | replaces failure output with `msg`, applied in `collector.py`; a conditional (fail-only) case of `message` below |
| `name` | `@name(str)` | display name shown to students; defaults to the test method's name (e.g. `test_addition_1`) if never set |
| `message` | `@message(str)` | a short, plain-text note to the student about this test. Defaults to `collector.py`'s auto-generated pass/failure text (traceback, assertion message) if never set. **Plain text with no markup contract** — that narrowness is the point, and the reason it replaced `output` (below) |
| `diff` | *(none)* | a `DiffRequest` (§4 "Diffing student output"), or absent. Dynamic-only: the values it carries are produced by running the submission, so there is nothing a decorator could supply at class-definition time |
| `status` | `@status(val)` | overrides the actual pass/fail/error outcome `collector.py` computed from running the test — an escape hatch we'd rather ship unused than have someone need and not find |
| `score` | *(none)* | **the fraction of its own weight this test earned**, and a value outside `[0.0, 1.0]` is an error — not an absolute quantity. Defaults to `1.0` on pass / `0.0` on fail if never set. Dynamic-only — `self.grading.score = 0.5` gives half credit on a 20%-weighted test and on a 3%-weighted one alike, so a test body never has to know its own weight and changing a test's `@weight` never requires touching its body |

`name`, `message`, `score`, and `display_order` share a pattern: each has a harness-computed default that applies only if the field is never set (statically or dynamically); setting it, at any point — including mid-test — always wins. See "Test display order" below for `display_order`'s default specifically.

**Not harness-level — retired, or moved to a profile:**
- **`output`** — retired as a harness-level field, and replaced at this scope by two narrower things: `message` (plain text, above) and `diff` (structured, above). It failed the dividing line twice over. It named a *Gradescope* field — the harness attached no platform-independent behavior to it — and it had no format contract at all, so nothing could be said about whether a given value was plain text, HTML, Markdown, or ANSI, and no consumer could render it correctly without guessing. Every platform that wants such a field wants it in a different shape, which is the signature of something that belongs to a profile rather than the core. **Gradescope keeps `output` at both scopes as a Gradescope-specific field** — its schema mandates them (§2) — with the per-test one now *composed* by that serializer from `message`, the rendered diff, and the invocation record rather than copied from a harness field (§3 `serializers/`).
- **`number`** — retired outright, not kept even as a Gradescope-specific field. It only ever did two things: supply a display label, and (if set) act as Gradescope's sort key — both already fully covered by `display_order`, the harness's own answer to ordering in the first place (see "Test display order" below, which used to document a footgun from the two overlapping). A course loses the ability to set a custom `"1.2"`-style label distinct from a test's `name`; Gradescope falls back to numbering by array position, which it already does whenever `number` is absent.
- **`tags`, `visibility`** — not harness-level, but **Gradescope-level, with the full treatment**: declared as plain fields on Gradescope's own schemas *and* given `field()`-produced decorators the profile ships. They're Gradescope-specific, so they don't belong on the profile-neutral core, but within Gradescope they're ordinary fields and get exactly what an ordinary field gets. See "Profile-shipped fields get decorators too" below.

    *(This reverses an earlier decision that demoted them to declaration-only, no decorator. The reasoning then was that they'd get the "no presupposed shape, just assign it" treatment `leaderboard` gets — but that treatment exists for compound values whose shape the harness can't presuppose, which these aren't: `tags` is a list of strings and `visibility` is one of a fixed set of strings, both perfectly well-shaped. Declaration-only was solving a problem they don't have, at the cost of making a profile's own fields second-class next to the core's.)*

    PrairieLearn gets neither yet; whether it wants its own `visibility` is deferred to the not-yet-started `pl-question-element` design (§6 item 1).

**`self.grading`**: a per-test object (`Grading[F]`), lazily attached to every test instance by the `HarnessTestCase` base class, fresh per test — a hybrid: the harness-level fields above via attribute access (`self.grading.score = 7`), everything else via bracket access (`self.grading["tags"] = [...]`), on the same object. The bracket side stays freeform **at runtime**: any key is settable with no declaration, so a test can attach arbitrary custom data (e.g. `self.grading["debug_snapshot"] = {...}`) that gets carried through the internal result model for our future PL rendering element to read. Declaring `F` narrows what a *type checker* accepts, never what the harness stores — see "Four ways to spell a class's vocabulary" below, which sets out the two layers side by side. Gradescope's serializer just ignores bracket-side keys it doesn't recognize, since its schema is fixed. (See "Typed access via `Grading[F]`" below for how the bracket side stays typo-checkable despite being freeform; the dot side needs no such backstop — same reasoning as `self.submission`'s attribute access, below.)

**Resolution rule**: at test start, `HarnessTestCase` seeds `self.grading` from whatever decorators are present on the running test method (e.g. `@weight(0.2)` → `self.grading.weight = 0.2`). The test body may reassign any field, including ones a decorator already set. Because this is just assignment (attribute or item, depending on the field), "last write wins" falls out for free — whatever `self.grading` holds when the test finishes is what `collector.py` records. No separate merge step or precedence logic to get wrong. This applies uniformly to `Omit` too (see "Omitting a field" below) — assigning `Omit` after a decorator-supplied default wins and removes the field, exactly like assigning any other value wins and replaces it. "Last write wins" assumes the test body runs once per test call — see §7 item 6 for the caveat when a `@given`-decorated (Hypothesis) test body runs many times per call instead.

### Profile-shipped fields get decorators too

A field being profile-specific rather than harness-level says *where it's declared*, not *how good the ergonomics are*. Every field a profile ships gets both representations, exactly as the harness-level fields do:

- a **declared key** on the profile's `GradingFields` extension, so it's statically checked and covered by the runtime typo backstop, and
- a **`field()`-produced decorator**, exported by the profile, so the common case — a static value known when the test is written — is a decorator on the method rather than an assignment in the body.

```python
# serializers/gradescope.py — declaration and decorator, side by side
class GradescopeGradingFields(GradingFields, total=False):
    tags: list[str]
    visibility: str

tags: FieldDecorator[list[str]] = field("tags", GradescopeGradingFields)
visibility: FieldDecorator[str] = field("visibility", GradescopeGradingFields)
```

Both halves of each decorator line are deliberate and are covered under "Keeping the two representations honest" below: the second argument to `field()` names the schema the key must exist in, checked at import; the `FieldDecorator[V]` annotation supplies the value type, which `field()` cannot derive on its own.

```python
from harness.serializers.gradescope import tags, visibility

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

The two are the same mechanism at different times, not two ways of doing the same thing: the decorator supplies the value at class-definition time, assignment overrides it during the test, and "last write wins" resolves them with no extra rules (see "Resolution rule" above). `field()` routes to bracket assignment for these, since they're bracket-side keys — that routing is `field()`'s existing job (§3 `decorators.py`), and nothing about it is profile-aware.

**What this costs, stated plainly.** Every profile-shipped bracket-side field now exists twice — once as a `TypedDict` key, once as a module-level `field()` instance — and the two can drift. The harness-level fields already had this problem; shipping profile decorators widens it from one list to one per profile. The next section is how that's contained.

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

**The residual, recorded rather than fixed.** A course running no type checker, setting a key that resembles nothing declared, gets no signal at all — and Gradescope's serializer silently drops bracket keys it doesn't recognize, so that data is simply lost from `results.json`. This is the accepted cost of a freeform runtime. If it proves to bite, the cheaper answer than enforcement is a **diagnostic**: the harness already knows every key a test set, every key `F` declared, and every key the resolved serializer consumed, so it can report the leftovers once at the end of a run. That catches the silent-drop case exactly — including the non-near-miss typos the backstop can't see — without taking freeform away from the courses using it deliberately. Not built now; named here so the fallback isn't re-derived as "make it strict."

**No import-time completeness check is needed, and none ships.** An earlier proposal had `HarnessTestCase.__init_subclass__` error on an unparameterized axis. The default makes it redundant: the case it targeted (bare mention silently becoming `Any`) no longer happens, and the case it would have caught by accident (omitting the mixin) is a legitimate choice that was never silent — an omitted `GradingData` already flags every bracket key. The only mechanism `__init_subclass__` carries is the misplaced-config check (§4 "Run-scoped behavior config").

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

Inherited keys resolve, so a course extending a profile's vocabulary can mint decorators for profile-shipped and course-custom keys against the one schema. The argument is optional — `field("debug_snapshot")` stays legal and unchecked, which the bracket side's freeform guarantee requires (see `self.grading` above).

**Generating one representation from the other was considered and rejected.** Generating the decorators from the `TypedDict` would make them dynamically created module attributes, invisible to a type checker: `from harness.serializers.gradescope import tags` would not statically resolve, so no autocomplete, no go-to-definition, no signature. That destroys the reason the decorators exist. Generating the `TypedDict` from the decorators is worse — a computed `TypedDict` is opaque to type checkers too, and that `TypedDict` is what makes bracket-side keys checkable at all. Both directions trade the benefit for the mitigation. Hand-written and validated beats generated and invisible.

**The value type is annotated by hand, because it cannot be derived.** At runtime `GradescopeGradingFields.__annotations__["tags"]` is `list[str]`, but the type system has no `TypedDict` key-indexing operator, so a generic `field()` signature cannot propagate a key's value type to its decorator. The declaration site supplies it through a `Protocol`:

```python
class FieldDecorator[V](Protocol):
    """A decorator factory bound to one field, accepting that field's value type."""
    def __call__[M](self, value: V, /) -> Callable[[M], M]: ...
```

**The harness's own core decorators carry the same annotation**, so a profile author is copying an established pattern rather than inventing one, and so no shipped decorator is `Any` while the docs tell everyone else to annotate:

```python
# harness/decorators.py — no schema argument: these are dot-side fields,
# not bracket keys, so there is no TypedDict for a name to be checked against.
weight:        FieldDecorator[float] = field("weight")
display_order: FieldDecorator[float] = field("display_order")
name:          FieldDecorator[str]   = field("name")
output:        FieldDecorator[str]   = field("output")
hide_errors:   FieldDecorator[str]   = field("hide_errors")
status:        FieldDecorator[str]   = field("status")
```

This keeps the duplicated type **adjacent to what it duplicates** — `list[str]` appears twice, a few lines apart, in one visual block — which is the actual mitigation for the remaining drift: a reader sees a mismatch. `@overload`s on `field()` keyed by `Literal["tags"]` were considered and rejected: they would put every profile's vocabulary in the profile-neutral `decorators.py` (§3), make it impossible for two profiles to share a field name with different types (Gradescope's `visibility` versus a future PrairieLearn one — first match wins, the other silently mistyped), do nothing for course-custom fields, and move the duplicate from four lines away to another package.

**Omitting the annotation degrades to `Any`, and that is accepted.** `tags = field("tags", GradescopeGradingFields)` is legal and silently unchecked in its value type. The name check still fires; only the value type is lost. This is a deliberate floor rather than an oversight — the annotation is worth adding, nothing breaks without it, and no mechanism is spent forcing it.

**None of this is enforced at grading time.** All of it is static, except the import-time name check. `@tags("arithmetic")` — a bare string where `list[str]` is declared — runs fine on Gradescope and produces a wrong `tags` value in `results.json`. The value-type annotation helps a course that runs a type checker locally and does nothing in the container, which is the same bargain the rest of the static-typing work makes (§4 "Typed access via `Grading[F]`").

**A course's own fields are not covered by this.** The bracket side stays freeform — a course can set any key with no declaration and no decorator (see `self.grading` above). Courses that want decorator sugar for their own fields mint it the same way profiles do, with `field()`; the harness doesn't require it, and nothing breaks without it.

**`visibility` at two scopes.** Gradescope's schema has `visibility` per-test *and* at the top level (§2). The decorator is per-test only, because `field()` is method-scope by construction (§3 `decorators.py`) and the submission-level object isn't a per-test thing at all. Top-level stays `self.submission.visibility = "hidden"` — ordinary attribute assignment on a dataclass, which is how every submission-level field is set. Same name, two scopes, two mechanisms; that asymmetry comes from Gradescope's schema, not from this decision.

### Typed access via `Grading[F]`

The bracket side of `self.grading` is checked statically through a `TypedDict`, rather than by hand-writing per-field decorators for a type checker to understand:

```python
class GradingFields(TypedDict, total=False):
    pass   # empty at the harness core — the harness-level fields above are
           # attributes, not TypedDict keys; this is purely the extension
           # point for profile- and course-defined bracket-side fields
```

Gradescope's profile extends it for its own plain fields (see "Harness-level fields vs. field decorators" above):

```python
class GradescopeGradingFields(GradingFields, total=False):
    tags: list[str]
    visibility: str
```

`F` reaches a `TestCase` through its own generic mixin, `GradingData[F]` — not as a type parameter on `HarnessTestCase`, which is non-generic (see "The four axes of a `TestCase`" below for why every parameter lives on a mixin):

```python
class GradingData[F: GradingFields = GradingFields]:
    grading: Grading[F]   # declaration only — no value assigned here
```

The **default matters as much as the bound**. Without it, `class TestFoo(HW3TestCase, GradingData)` — the mixin named but never parameterized — makes `F` implicitly `Any`, which accepts every bracket key including typos: the mistake is invisible precisely where the mixin was written *in order to* get checking. With the default, a bare mention means `GradingData[GradingFields]`, the empty vocabulary, so every bracket key is flagged. Naming the mixin without parameterizing it and omitting it entirely now mean the same thing, which is what they should always have meant.

`F` is bound to `GradingFields` (or a profile's extension of it, e.g. `GradescopeGradingFields`), and `self.grading`'s bracket side is typed as `Grading[F]`. A `TestCase` that never mixes `GradingData` in still gets a working `self.grading` at runtime — the object is built by `HarnessTestCase`, not by the mixin — but a type checker sees only the bare `GradingFields` vocabulary for its bracket side, which is empty. The mixin is what buys the static checking; it is not what makes the feature work.

A course author adding fields for their own PL rendering element extends whichever `F` their profile already gives them, by inheritance, rather than minting a differently-shaped mechanism:

```python
class MyFields(GradescopeGradingFields, total=False):
    partial_reason: str
    difficulty: int

class MyTests(GradingData[MyFields], HarnessTestCase):
    def test_foo(self):
        self.grading["partial_reason"] = "sign error"  # checked: key + value type
        self.grading["typo_field"] = 1                   # flagged: unknown key
        self.grading.score = 7                           # dot side: ordinary attribute, unaffected by F
```

Because `MyFields` inherits `GradescopeGradingFields` inherits `GradingFields`, every bracket-side key — profile-shipped or course-custom — lives in one merged namespace, statically checked the same way regardless of which category a key belongs to, with no separate accessor or naming convention for "custom" fields. This is what lets an IDE built on mypy/pyright flag a typo — including autocompleting valid keys — while typing, which was the original goal. It says nothing about the dot side, which is ordinary attribute access on a fixed set of fields every `Grading[F]` has regardless of `F` — checked exactly the way `self.submission`'s attributes are (see "Access is by attribute, not bracket" below).

*(Implementation note: `GradingFields` and its profile extensions must mirror the module-level `field()` instances one-for-one, since every shipped field now has both — two representations of the same vocabulary, kept honest by `field()`'s import-time name check and by being written adjacent to each other rather than by generation. See "Keeping the two representations honest" above.)*

**Runtime backstop.** Static checking only helps when a type checker is actually running. As a fallback, the harness also validates bracket-side keys at runtime: on `self.grading[key] = value` (or read), if `key` isn't a recognized name in the test's `F` but is a close match to one (e.g. via `difflib.get_close_matches`), it's flagged. **Default: a warning, not an error** — this check is a heuristic (edit-distance), not the deterministic, no-false-positives check `self.submission`'s declare-before-use uses (§"`self.grading` vs `self.submission`" below), so it carries real false-positive risk — a legitimate, intentionally-similar custom key could get flagged. Erroring by default on a heuristic would be a worse failure mode than the typo it's meant to catch, and would undercut the reason the bracket side is freeform in the first place. The check is configurable per course to escalate to a hard error, or to be turned off entirely, via `grading_typo_check` on `HarnessPolicy` ("Run-scoped behavior config" below) — not an env var (Gradescope has no way to inject one without rebuilding the image, and it would sit far from the code it governs), and not a `field()`-style decorator (this is harness behavior, not data that ends up in the graded output, so dressing it up as a field-declaration decorator would blur that distinction):

```python
class HW3Policy(HarnessPolicy):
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

This retires the *original* per-test `@leaderboard(col, order)` decorator and its `leaderboard_column`/`leaderboard_sort_order`/`leaderboard_value` split — those baked in an assumption (fields called "column" and "order") that doesn't generalize, and is exactly the kind of Gradescope-shaped presupposition that doesn't serve PrairieLearn well, where our own rendering element defines whatever shape it wants. If a future field needs structure, the same pattern applies: assign (or, for accumulating lists, append) a plain dict/list shaped like the target JSON. (`leaderboard` reappears below in "`self.grading` vs `self.submission`" as an ordinary field on Gradescope's own `GradescopeSubmissionSchema`, defaulted via `field(default_factory=list)` — a dataclass field, not a decorator, but the same "no presupposed shape" principle: the harness never decomposes what gets appended.)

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

If a field's value is `Omit` when it's read for serialization, that key/value pair is left out of the serialized JSON entirely. Every other value, including `None`, is written as-is — `None` now serializes to real JSON `null`, exactly as it would anywhere else. This applies uniformly to `self.grading` (per-test `tests[]` entries) and `self.submission` (top-level `RunResult` fields) alike:

```python
self.grading.hide_errors = Omit   # "hide_errors" key absent from this test's tests[] entry
self.grading.hide_errors = None   # "hide_errors": null — a real, deliberate null value
```

This composes with the existing "last write wins" resolution rule (above) exactly like any other value: assigning `Omit`, at any point, wins over whatever the field held before — including a decorator-supplied default — the same as assigning anything else does.

**A field only accepts `Omit` if its declared type says so.** `Omittable[X]` is deliberately not the default for every field — a field typed as plain `X` (or `X | None`, if a real null state is meaningful for it) doesn't include `_OmitType` in its type at all, so assigning `Omit` to it is flagged by a type checker before the code ever runs. This is what finally resolves the platform-required-fields problem: `score` (§2's one confirmed hard requirement) is declared as plain `float`/`float | None`, never `Omittable[...]`, so it's statically impossible to omit it. See "`self.grading` vs `self.submission`" and §7 for how that combines with a runtime backstop for when no type checker is running.

**A field's default doesn't have to be `Omit` just because its type allows it.** `self.submission.leaderboard`, for example, stays typed `Omittable[list[dict]]` but defaults to a real empty list (`field(default_factory=list)`), not `Omit` — because the documented usage pattern is `self.submission.leaderboard.append(...)`, which would crash immediately against `Omit`. Whether a given omittable field's default is `Omit` or some real "empty" value is a per-field call, not a rule.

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

**Declaring the schema.** The harness's own core imposes nothing — `RequiredSubmissionFields` is an empty dataclass. Each profile (§3) builds its own required-fields subclass on top, with whatever fields *that* target actually needs:

```python
@dataclass
class RequiredSubmissionFields:
    pass   # the core imposes no submission fields at all

# --- Gradescope's profile (serializers/gradescope.py) ---

@dataclass
class GradescopeRequiredFields(RequiredSubmissionFields, register=False):
    score: float | None = None   # PrairieLearn's hard requirement (§2) too —
                                  # both platforms happen to need this field,
                                  # independently. Deliberately not
                                  # Omittable — see "Omitting a field" above

@dataclass
class GradescopeSubmissionSchema(GradescopeRequiredFields, register=False):
    execution_time: Omittable[float] = Omit   # runner overwrites this with a
                                               # real value before end of run
                                               # in the normal case — see below
    visibility: Omittable[str] = Omit
    stdout_visibility: Omittable[str] = Omit
    output: Omittable[str] = Omit
    extra_data: Omittable[dict] = Omit
    leaderboard: Omittable[list[dict]] = field(default_factory=list)

# --- PrairieLearn's profile (serializers/prairielearn.py) ---

@dataclass
class PrairieLearnRequiredFields(RequiredSubmissionFields, register=False):
    score: float | None = None   # no convenience tier yet — PL's schema is
                                  # ours to design (§2), pending §6's
                                  # pl-question-element item
```

A course targeting Gradescope who wants its convenience fields available extends `GradescopeSubmissionSchema`; one who wants *only* their own fields (plus the one field Gradescope can't do without) extends `GradescopeRequiredFields` directly, skipping the convenience tier. A course on a generic deployment extends `RequiredSubmissionFields` directly, with no platform-shaped fields at all unless it adds its own:

```python
@dataclass
class MyGradescopeSchema(GradescopeSubmissionSchema):
    style_bonus: float = 0.0

# or, on Gradescope but skipping its convenience fields:
@dataclass
class MyMinimalGradescopeSchema(GradescopeRequiredFields):
    style_bonus: float = 0.0

# or, on a generic deployment — no platform assumptions at all:
@dataclass
class MyCustomSchema(RequiredSubmissionFields):
    points_earned: float = 0.0   # this deployment's own accumulating field —
                                  # see "The accumulating score field" below
```

Every field on every class in this hierarchy — profile-owned or course-defined — must carry a default. Two reasons: the harness always instantiates the winning schema class with **zero arguments** (there's no per-run construction call site for course code to supply values through — see "Attaching the singleton" below), and Python's dataclass inheritance requires that once *any* field in the combined base+subclass field list has a default, every field after it must too; requiring defaults everywhere sidesteps that ordering rule entirely rather than making authors reason about it.

Because every submission field lives on one schema class regardless of how many `TestCase`s use it, the cross-class conflict this section used to describe — two classes independently declaring the same submission field, caught as an error at discovery time — can no longer happen. There's exactly one place to declare a submission field, so there's nothing left to collide.

**Attaching the singleton.** `RequiredSubmissionFields.__init_subclass__` registers each course-authored subclass into a module-level registry at class-definition time — the same import-time harvesting moment `HarnessTestCase.__init_subclass__` already uses for `display_order` (see "Test display order" below). Every profile-owned class in the hierarchy above opts out of registration (`register=False`), since none of them are a course's actual schema — only a course's own leaf subclass is. After discovery finishes importing every test module, the harness validates the registry:

- **Exactly one** registered class → that's the course's schema.
- **None registered** → the course didn't define one; fall back to the active profile's own default schema (`GradescopeSubmissionSchema`, `PrairieLearnRequiredFields`, or the bare `RequiredSubmissionFields` for a generic deployment — §3 "Profiles").
- **More than one** → a discovery-time error, naming every offending class — the same spirit as the old per-field conflict check, just scoped to whole schemas instead of individual fields.

Whichever class wins is instantiated with zero arguments and assigned to `HarnessTestCase.submission` — a class attribute, exactly as before, so `self.submission` inside a test and `cls.submission` inside `tearDownClass` resolve to the same object (see "Class-level aggregates" below). Every `TestCase` gets `self.submission` for free; unlike the old decorator-declared design, there's no base class a `TestCase` needs to inherit from for `self.submission` to be usable — the schema is attached to `HarnessTestCase` itself, once, before any test runs.

**Access is by attribute, not bracket.** `self.submission.leaderboard.append(...)`, not `self.submission["leaderboard"]`. This is the one place `self.submission` and `self.grading` look different, and deliberately so: ordinary dataclass attribute access is natively typo- and type-checked by any type checker with zero custom machinery — no `TypedDict`, no `Grading[S]` wrapper, no runtime "did you mean" backstop — since `self.submission.stlye_bonus` is just an attribute that doesn't exist, flagged exactly the same way it would be on any other object. The declare-before-use guarantee the old design built by hand (raising on an undeclared field) falls out for free as an `AttributeError`. Trying to preserve bracket-notation uniformity with `self.grading` here isn't worth it: a hand-rolled `__getitem__` can't get the same per-key static value-type checking a `TypedDict` gets from a type checker without `@overload`-per-field ceremony, so it would be strictly worse than what attribute access already gives for free.

`execution_time` is typically computed automatically by the runner from wall-clock timing rather than set by test code, but nothing stops a suite from overriding it the same way as any other submission field.

The concept of a leaderboard remains Gradescope-only in the sense that PrairieLearn has no native feature to render one — but the mechanism (`self.submission.leaderboard`, an ordinary field like any other) is platform-agnostic; only the Gradescope serializer currently does anything with it, until our PL element exists.

### What a test is worth: `@weight`, sections, and the 100% pool

A test declares what it is worth as a **fraction of its enclosing scope**, not as an absolute number of points:

```python
@weight(0.2)
def test_sorts(self):
    self.grading.score = 0.5      # half credit — one scale, everywhere
```

**Why fractions rather than points.** Points force every weight in a suite to be recomputed whenever a test is added or removed, just to preserve the proportions the instructor actually cares about — the thing they were thinking about was "functionality is 70% of this assignment," and points made them re-derive it by hand every time the test list changed. Fractions state the intent directly. Three further things fall out, and they are the stronger argument:

- PrairieLearn's serializer no longer converts anything. `total_score` *is* the `0.0`–`1.0` fraction PL's `score` requires (§2), so the divide-by-total-points step disappears.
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
# somewhere in the course's test package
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
- **`MAIN` is the default section** — the top-level pool itself, which every test belongs to unless a decorator says otherwise. Its purpose is to be nameable: `@section(MAIN)` on a method inside a `@section(STYLE)` class promotes that test back out. It cannot be given a `weight` or a pool cap, because it is not a section competing in the pool — it *is* the pool, and its share is whatever the declared sections leave. Its pool caps are the run-level ones on `HarnessPolicy`.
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

**`weight` is resolved at discovery and read-only thereafter — the one exception to "last write wins."** Every other harness-level field stays settable mid-test (§4 "Resolution rule"), because `collector.py` simply reads whatever `self.grading` holds when the test finishes. `weight` cannot work that way: the pool arithmetic above is validated across the *whole suite* before the first test runs, so a test body reassigning `self.grading.weight` would invalidate a check that has already passed, with nothing left to re-run it. The failure would be silent and total — a suite whose weights no longer sum to `1.0`, discovered by nobody. Assignment to `self.grading.weight` is therefore an error at test time, naming the field and pointing at `@weight`. Reading it is fine and occasionally useful.

**A resolved `self.grading.score` outside `[0.0, 1.0]` is an error**, in all three kinds of test. Since `score` is a fraction of the test's own magnitude, `1.5` is not "150% of this test" but a statement with no meaning the harness can act on — and the case it most often comes from is a dynamically computed score that overshot, exactly the runaway a performance-scaled test produces (`10 * baseline / actual`, unbounded above). Left unchecked, that single test silently absorbs other tests' failures and hands back full marks. The bound the author wants is `min(1.0, ...)` on the line where the formula is written; the error is what makes forgetting it loud. This is also the diagnostic that replaces the per-test ceiling nobody ended up needing — see §7 item 16.

**Why this replaces a per-test `score_floor`/`score_ceiling` rather than motivating one.** Extra credit and penalties were the two concrete cases anyone could name for finer-grained bounds, and neither wanted a bound — they wanted a test that sits outside the graded pool, which is what these decorators give them directly. Notably a per-test *ceiling* could never have delivered extra credit at all: exceeding full marks is a statement about the run's total, and the run-level ceiling would have clamped it away regardless of what any per-test knob said. What remains is bounding a dynamically computed score (`min(1.0, baseline / actual)` on a performance-scaled test), and there the bound is an expression the author has already written on that line, in the one place a reader looks for it. See §7 item 16.

### The accumulating score field: computation, floor/ceiling, and where the field name lives

`score`'s special-case status as a declare-before-use exemption is gone entirely — every field, including whichever one is designated the accumulating score, is always present the moment the schema is instantiated, so there's no more presence/absence gate to be exempt from (see "Access is by attribute" above).

**Computation stays in `collector.py`, generic and unnamed.** For each test, `self.grading.score` — the fraction of its own weight that test earned — defaults to `1.0` on pass / `0.0` on fail if never set, with `@penalty` inverting that default and `@extra_credit` keeping it (see "What a test is worth" above). At the submission level, `collector.py` multiplies each test's resolved `score` by the effective weight `weighting.py` assigned it at discovery and sums the products into `RunResult.total_score` — **a `0.0`–`1.0` fraction of the submission**, not yet written into any particular `self.submission` field. `collector.py` has no notion of which field, if any, `total_score` belongs in on a given platform, nor of what unit a platform denominates it in; deciding both is entirely a serializer's job, below.

**A directly-set submission score is a `0.0`–`1.0` fraction too, and this changed meaning.** `self.submission.score = 0.9` in a test or `tearDownClass` means 90% of the submission, on every profile. Under the earlier points model the same line meant *90 points*, and the difference is not cosmetic: on Gradescope, an instructor overriding the total by hand with `self.submission.score = 45` now has it clamped to the `1.0` ceiling and multiplied by `max_points`, yielding **full marks** rather than 45 points. Nothing in results.json would look wrong. Course-facing documentation must state the unit at this field, not only at `self.grading.score`, and a value outside `[0.0, 1.0]` here is an error for the same reason it is per-test.

**`score_floor`/`score_ceiling` bound `total_score` unconditionally**, applied by whichever serializer folds it in (below) — even if a test or `tearDownClass` set the submission's score field directly, not just when the computed default is used. This is a deliberate exception to the "last write wins over the computed default" rule that governs everything else about `self.submission`/`self.grading`: floor/ceiling are a standing invariant on the final number, not a property of one particular computation path.

```python
class HarnessPolicy:
    grading_typo_check: Literal["warn", "error", "off"] = "warn"
    score_floor: float | None = 0.0
    score_ceiling: float | None = 1.0
    extra_credit_ceiling: float | None = None   # cap on total extra credit earned
    penalty_floor: float | None = None          # cap on total penalties assessed
```

All four accept `None` to mean "no bound on this side," so `None` never means two different things depending on which attribute it's on. **Both bounds are now plain numbers.** An earlier revision gave `score_ceiling` a `Literal["max_points"]` sentinel meaning "compute the sum of `max_points` across every test in the run," because in a points-denominated model there was no fixed numeric ceiling that made sense as a literal default. In fraction space there is: full marks is `1.0`. The sentinel, and the run-wide summation behind it, are both retired — one of several pieces of machinery the weighting model pays off rather than adds to (see "What a test is worth" above).

`extra_credit_ceiling` and `penalty_floor` bound the two pools separately from the total, and are the run-level tier of the same knobs a `Section` may carry (above). They apply to their pool's contribution *before* `score_floor`/`score_ceiling` apply to the sum, so "you can earn at most 5% bonus" and "the total can't exceed 100%" are independent statements and neither silently subsumes the other.

A generic deployment (or a course on any profile) overrides any of them the same way `grading_typo_check` is overridden, on the run's `HarnessPolicy`:

```python
class HW3Policy(HarnessPolicy):
    score_ceiling = None   # e.g. a penalty-heavy suite with no natural upper bound
```

**All of them are run-scoped, and that is why they are not class attributes.** A run produces one `results.json` with one submission-level total, so there is exactly one floor, one ceiling, one pool cap of each kind, and one typo-check mode per run — not one per `TestCase`. Declaring them on `HarnessTestCase` (as an earlier revision did) let two classes in the same suite set contradictory values with nothing to resolve them: whichever class the serializer happened to read won, silently, and the student got a wrong grade with no error anywhere. See "Run-scoped behavior config: `HarnessPolicy`" below.

**Naming which `self.submission` field `total_score` folds into is a serializer concern, not `HarnessTestCase`'s.** This used to be a `score_field: str` class attribute here, discovery-validated against the resolved schema — removed because it only ever mattered for the generic profile: Gradescope's and PrairieLearn's schemas both hardcode a field literally named `score` (§2), so neither profile's serializer needs configuring at all. Each serializer now: reads whichever `self.submission` field is *its* platform's real score field (hardcoded `.score` for Gradescope/PrairieLearn; a `PseudoField[str]` on the deployment's own schema for the generic profile — see §3 "Profiles" and "`PseudoField[X]`" below), folds in `total_score` if that field was never set directly (the same `None`-folds-to-default idiom `score` itself already used, per §7 item 1), applies the `score_floor`/`score_ceiling` clamp, and finally converts to its platform's unit — **PrairieLearn does nothing at all**, since `total_score` is already the `0.0`–`1.0` fraction PL requires, while **Gradescope multiplies by its `max_points` pseudo-field** to reach absolute points. The discovery-time "does this field actually exist and is it non-`Omittable`" check that `score_field` used to get moves along with it, into the generic profile's own serializer configuration.

**Rounding happens once, at serialization, and never in the arithmetic.** Weight resolution routinely produces repeating fractions — a 70% section split three ways is `0.2333…` each — so every intermediate quantity (effective weights, per-test contributions, the running total, the clamps) is computed at full precision and only the numbers actually written to results.json are rounded. The visible consequence is worth stating rather than discovering: on Gradescope a student may see three tests at `23.33 / 23.33` whose displayed values do not add up to the section's `70.00`. That is a real, accepted cost of proportional weighting, and rounding earlier would trade a cosmetic discrepancy for a arithmetic one that compounds across a large suite.

### `PseudoField[X]`: serializer input that is never output

Some values a serializer needs are not part of the graded record at all. Gradescope's is the clear case: results.json has **no top-level `max_score` field** (§2) — an assignment's point value lives in the Gradescope UI, and the top-level `score` is absolute points — so the harness must know the assignment's total in order to convert its `0.0`–`1.0` fraction, and can never write that total anywhere. The generic profile has the same shape twice over: which field `total_score` folds into, and what unit to denominate it in.

`PseudoField[X]` is the declaration for exactly this: **an input to serialization, not a field of the output.**

```python
@dataclass(kw_only=True)
class GradescopeSubmissionSchema(GradescopeRequiredFields):
    execution_time: Omittable[float] = Omit
    ...
    max_points = PseudoField[float]()      # no annotation → not a dataclass field

# a course sets it once, anywhere in its test package
class HW3Schema(GradescopeSubmissionSchema):
    max_points = 50
```

**Descriptor-backed and deliberately unannotated.** `@dataclass` collects *annotated* class attributes, so an unannotated one is invisible to it; the descriptor's `__get__`/`__set__` carry the typing instead. Three things follow:

- **The natural short form is the correct form.** `max_points = 50` in a subclass is all it takes — no `@dataclass`, no re-stated annotation, no reassembling `GradescopeTestCase`. (The bundle needs no reassembly because the schema is attached at runtime by the discovery-time registry; `SubmissionData[Sub]` exists only to give a type checker the course's *custom field names*, and setting a value adds none — see §7 item 4.)
- **It reads as different in the class body**, which is the point: a pseudo-field should not look like an ordinary field, because it does not behave like one.
- **It stays writable.** `self.submission.max_points = ...` in a test, or `cls.submission.max_points` in `tearDownClass`, goes through `__set__` and works. Read-only was considered and rejected — the constant-configuration case is the common one, not the only conceivable one.

**No dataclass field is ever a `PseudoField`, and no `PseudoField` is ever a dataclass field.** The two are disjoint by construction, which is what makes "never emitted" free: serializers iterate `dataclasses.fields()`, so a pseudo-field is absent from the output without any filter having to remember to exclude it. This is also what distinguishes it from `Omittable[X]`, which an author might otherwise reach for: `Omittable` is an output field that may be withheld at runtime via `Omit`; `PseudoField` is not an output field at all.

**Declared with a value or without, and without means required.** `PseudoField[float](100)` carries a default; `PseudoField[float]()` does not. Gradescope's `max_points` deliberately has none — a default of `100` is silently wrong for every assignment not worth 100, and nothing inside the container can check the value against what was set in the Gradescope UI. Two layers enforce it:

- **At discovery**, any pseudo-field on the resolved schema that was declared without a default and has been given no class-level value is a startup error naming the field and the schema. Configuration errors belong in the first second of a run, not after the suite has finished.
- **On read**, an unset pseudo-field raises rather than yielding `None`, as the backstop.

The consequence to state plainly, so it does not read as an arbitrary restriction: a pseudo-field genuinely meant to be *computed* during the run must declare a default, even `None`, or discovery will reject it as unconfigured. That is the declaration doing double duty as a statement of which kind it is — **no default means "configuration, must be set before the run"; a default means "runtime value, may be overwritten."**

**One hazard that cannot be checked from inside the container.** Gradescope's `max_points` must match the point value set on the Gradescope assignment itself. Set the assignment to 50 and the field to 100, and an 87% submission emits `score: 87.0` against a 50-point assignment. Nothing in results.json can detect this, which is the reason the field is required rather than defaulted, and it belongs in course-facing documentation next to the field.

### Every submission schema subclass must carry `@dataclass`

Subclassing a dataclass does **not** make the subclass one. The subclass inherits its parent's fields and generated `__init__`, so `__dataclass_fields__` exists and looks right — but a newly annotated attribute in an undecorated subclass is not a field, and everything that enumerates fields ignores it:

```python
@dataclass(kw_only=True)
class HW3Schema(GradescopeSubmissionSchema):   # ← forget this decorator and…
    style_bonus: float = 0.0
```

Without the decorator, `style_bonus` is an ordinary class attribute. Reads work. `cls.submission.style_bonus = 0.8` in `tearDownClass` works. `dataclasses.fields()` never sees it, so **the serializer never emits it** — a course's field silently missing from results.json, with no error at any point in the run.

This is enforced, not merely documented. It cannot be an `__init_subclass__` check: that hook runs during class creation, *before* decorators are applied, so it would see every schema as undecorated. It is instead a **discovery-time** check, on the same pass that already resolves the registered schema and validates that at most one exists (§3 `submission.py`):

> `'__dataclass_fields__' in cls.__dict__` is `True` only if `@dataclass` ran on *that* class rather than an ancestor. Any registered schema subclass failing it is a startup error naming the class and the missing decorator.

The rule is unconditional — every schema subclass must be decorated, not only those that add annotations — so that the enforced rule and the documented guidance are the same sentence. `kw_only=True` is the recommended form throughout, since submission schemas accumulate optional fields and would otherwise be sensitive to declaration order across the profile/course inheritance chain.

### Typing `self.submission` to a course's specific schema: `SubmissionData[Sub]`

Attribute access already gives `self.submission` full static checking against *whatever class it's currently declared to be* (previous section) — the remaining question is how a `TestCase` method's declared type for `self.submission` becomes the course's actual schema subclass (`MyGradescopeSchema`, with its own custom fields) rather than just the bare, empty `RequiredSubmissionFields`.

This can't be solved by adding a second type parameter to `HarnessTestCase` — i.e. `HarnessTestCase[F, Sub]` — even though that looks like the obvious move. That's exactly the shape §7 item 4 (resolved) describes: a shared base that fixes `Sub` for every subclass (so it only has to be written once) necessarily fixes it as one *concrete* instantiation of `HarnessTestCase`, and any subclass that then wants its own `F` has to instantiate `HarnessTestCase` a second time with different arguments — which a type checker rejects as two incompatible instantiations of the same generic class in one MRO. Renaming the second parameter doesn't change the mechanism; the conflict comes from `F` and `Sub` sharing one generic origin, not from what either is called.

**The fix: move `Sub` off of `HarnessTestCase` entirely, onto a second, unrelated generic class — a mixin.** Two different generic classes, each instantiated once, never conflict with each other under multiple inheritance, no matter how they're combined — the MRO conflict above only happens when two *incompatible instantiations of the same class* meet. Carried to its conclusion the same reasoning applies to `F`, which is why it moved onto `GradingData[F]` (above) and why `HarnessTestCase` ends up generic in nothing at all ("The four axes of a `TestCase`" below):

```python
class SubmissionData[Sub: RequiredSubmissionFields = RequiredSubmissionFields]:
    submission: Sub   # declaration only — no value assigned here
```

Defaulted for the same reason `GradingData` is (§4 "Typed access via `Grading[F]`"): a bare `SubmissionData` in a base list means the empty `RequiredSubmissionFields`, so every field access is flagged, rather than `Any`, which would silently accept anything.

`SubmissionData` never holds a real `submission` object itself; its only job is telling the type checker what type `self.submission` should be treated as on whatever class mixes it in. The actual object is still supplied at runtime by `HarnessTestCase`, attached as a class attribute during discovery (previous section) — ordinary attribute lookup finds it via the MRO regardless of which class's annotation the type checker used. A course author uses it like this:

```python
@dataclass
class MyGradescopeSchema(GradescopeSubmissionSchema):
    style_bonus: float = 0.0

class MyAssignmentSubmission(SubmissionData[MyGradescopeSchema]):
    pass   # exists only to fix Sub once, shared by every real TestCase below

class TestFoo(MyAssignmentSubmission, GradingData[MyGradingFields], HarnessTestCase):
    def test_x(self):
        self.submission.style_bonus = 0.5    # checked: Sub = MyGradescopeSchema
        self.submission.stlye_bonus = 0.5    # flagged: no such attribute

class TestBar(MyAssignmentSubmission, GradingData[OtherGradingFields], HarnessTestCase):
    ...
```

`TestFoo` and `TestBar` each pick their own `F` independently via `GradingData[...]`, while both share `Sub` via `MyAssignmentSubmission` — no conflict, because `GradingData[MyGradingFields]` and `SubmissionData[MyGradescopeSchema]` are separate generic origins that don't need to know about each other, and `MyAssignmentSubmission` never has to be declared `Generic[F]` defensively "just in case" the way the old `AssignmentSchema` workaround required.

**`HarnessTestCase` itself stays profile-neutral, so its own default type for `self.submission` is the bare `RequiredSubmissionFields`** — not any one profile's schema. Privileging, say, Gradescope's schema as *the* unparameterized default (as an earlier revision of this design did, back when Gradescope was the only fully fleshed-out profile) would quietly reintroduce exactly the platform-bias this generalization removes elsewhere. The tradeoff: a `TestCase` that inherits bare `HarnessTestCase` and never mixes in `SubmissionData` only gets the empty base's (nonexistent) fields typed, even on Gradescope, even though the *runtime* object is still whatever the resolved schema turned out to be (previous section — attribute access against it still works, just unchecked by a type checker without the mixin).

Each profile mitigates this by shipping a ready-made `TestCase` base with the right `SubmissionData` already wired in, so a course targeting that profile doesn't have to write the mixin out by hand just to get its own convenience fields typed. That base is a *bundle* of mixins rather than a class of its own, and which axes it may pre-fill is a question in its own right — see "The four axes of a `TestCase`" immediately below.

**Runtime backstop — not needed.** `self.submission`'s declare-before-use guarantee is now just Python's own `AttributeError`, an exact, deterministic check with no false-positive risk — unlike `self.grading`'s heuristic "did you mean" backstop, no parallel runtime layer is needed here.

### The four axes of a `TestCase`, and what a bundle may fix

The two sections above each solved one instance of the same problem, arriving at the same shape: a type a course needs to vary, moved off `HarnessTestCase` onto its own generic mixin. Stated once, in general, there are four independent things that have to reach a concrete `TestCase`, and they vary along different boundaries:

| Axis | What | Mechanism | Varies per |
|---|---|---|---|
| 1 | submission-level output data (`self.submission`) | `SubmissionData[Sub]` — generic mixin, plus the registered schema singleton | assignment |
| 2 | `TestCase`-level behavior config (`class_display_order`) | plain class attribute, inheritance | class |
| 3 | per-test field vocabulary (`self.grading`'s bracket side) | `GradingData[F]` — generic mixin | class |
| 4 | platform-provided input data (`self.data`, `self.submission_history`) | plain non-generic mixin per platform | platform |

**`HarnessTestCase` is non-generic, and that is the load-bearing decision.** Because it carries no type parameter of its own, it can sit at the bottom of any combination of bases without committing anybody's. Every conflict this design has run into — §7 items 4 and 14 — traces back to a type parameter living on the one class every `TestCase` must inherit.

**Uniform rule: the mixins declare types, the harness supplies values.** Neither `SubmissionData` nor `GradingData` assigns anything; each is a bare annotation. `self.submission` is the registered singleton attached as a class attribute at discovery time, `self.grading` is rebuilt per test by `HarnessTestCase.setUp` and seeded from that method's decorators. Omitting a mixin therefore costs static checking and nothing else — the attribute is still there and still works at runtime. This is also why axis 3 needs only a type while axis 1 needs a type *and* an object: the course declares the vocabulary, the harness owns the data.

**A bundle is terminal only in the axes it fixes — and that is accepted, not a defect.** A generic class may appear in one MRO just once with a concrete instantiation, so a base that writes `GradingData[GradescopeGradingFields]` closes `F` for every subclass beneath it, permanently. No arrangement of mixins escapes this, and PEP 696 type-parameter defaults don't either: making an implicit parameter concrete instead of `Any` *closes* the extension path rather than opening it.

That is worth separating from the *other* use of a default, which this design does adopt. `GradingData` and `SubmissionData` both declare one (§4 "Typed access via `Grading[F]`"), and the reason is the same mechanism read the opposite way: a default makes a bare, unparameterized mention behave like the empty vocabulary instead of like `Any`, so a mistake is loud. The consequence — a base that mentions the mixin bare is now terminal at that default — costs nothing here only because a bundle wanting to stay open is supposed to **omit** the axis, not mention it bare (see the corollary below, and `PrairieLearnTestCase`). Defaults are rejected as an escape from terminality and adopted as a way to make forgetting visible; those are different claims about the same feature. What the four-axis split buys is not an escape but a choice — the commitment is now per-axis and opt-in, where previously reaching for a profile base to get `submission_history` forced a fixed `Sub` and a fixed `F` along with it. A course bundle fixes the axes its own `TestCase`s don't need to vary and leaves the rest open:

```python
class HW3TestCase(GradescopePlatformData, SubmissionData[HW3Submission], HarnessTestCase):
    """fixes axes 1 and 4; leaves axis 3 open on purpose"""

class TestArithmetic(HW3TestCase, GradingData[ArithmeticFields]): ...
class TestStrings(HW3TestCase, GradingData[StringFields]): ...
```

**Corollary — a bundle fixes an axis only where it has something meaningful to put there.** Fixing an axis to an empty default is the one case that is strictly worse than leaving it out: it pays the full permanent commitment and buys nothing, and with a `TypedDict` it is worse than nothing, since an empty `total=False` vocabulary makes every bracket-side key a type error. This is the rule that decides both profile bundles:

```python
# serializers/gradescope.py — fixes all four axes; Gradescope has a real
# submission schema AND a real per-test vocabulary, so both are worth fixing.
class GradescopeTestCase(GradescopePlatformData,
                         SubmissionData[GradescopeSubmissionSchema],
                         GradingData[GradescopeGradingFields],
                         HarnessTestCase):
    pass

# serializers/prairielearn.py — deliberately silent on axis 3. PL ships no
# bracket-side fields yet (§4 "Harness-level fields vs. field decorators"),
# so there is nothing to fix it to, and fixing it to the empty GradingFields
# would close the axis for every PL course to buy exactly nothing.
class PrairieLearnTestCase(PrairieLearnPlatformData,
                           SubmissionData[PrairieLearnRequiredFields],
                           HarnessTestCase):
    pass
```

A PL course that wants its own per-test vocabulary writes `class TestFoo(PrairieLearnTestCase, GradingData[MyFields])` and nothing conflicts, because the bundle never answered that question on its behalf. If the pl-question-element design (§6 item 1) later gives PL a real bracket-side vocabulary, `PrairieLearnTestCase` can gain `GradingData[PrairieLearnGradingFields]` at that point — closing the axis is a breaking change for courses that had varied it, which is exactly the right time to weigh it, rather than pre-paying now.

**Every profile exports its pieces individually, not only the assembled bundle** — the platform-data mixin, the submission schema, and the grading-fields `TypedDict` are each importable on their own, and the bundle is one pre-made assembly of them. This is what makes the previous paragraph true rather than aspirational: a course that needs Gradescope's platform data but its own schemas imports `GradescopePlatformData` alone and gives up nothing, and a course that wants Gradescope's per-test vocabulary while varying its submission schema writes `GradingData[GradescopeGradingFields]` directly. **Bundling is precisely what makes a class terminal**, so no bundle can be both zero-ceremony and fully open; shipping the pieces is what lets each course strike its own balance instead of inheriting ours.

*(Run-scoped **behavior** config — `grading_typo_check`, `score_floor`, `score_ceiling` — is a fifth thing, and deliberately not an axis: it never reaches a `TestCase`'s type or MRO at all. See the next section.)*

### Run-scoped behavior config: `HarnessPolicy`

The knobs that configure harness *behavior* rather than graded *output* — `grading_typo_check` (§4 "Runtime backstop"), `score_floor`/`score_ceiling`, and the two pool caps `extra_credit_ceiling`/`penalty_floor` (§4 "The accumulating score field") — are **run-scoped**: a run produces one `results.json` with one submission-level total, so there is exactly one meaningful value of each per run. They live on a dedicated singleton:

```python
# harness/policy.py
class HarnessPolicy:
    grading_typo_check: Literal["warn", "error", "off"] = "warn"
    score_floor: float | None = 0.0
    score_ceiling: float | None = 1.0
    extra_credit_ceiling: float | None = None
    penalty_floor: float | None = None
```

```python
# a course overrides by subclassing, once, anywhere in its test package
class HW3Policy(HarnessPolicy):
    score_ceiling = None
```

**Registered singleton, same mechanism as the submission schema.** `__init_subclass__` records course-authored subclasses into a module-level registry at import time; `__main__.py` validates at discovery that at most one exists and resolves it — the registered subclass if there is one, plain `HarnessPolicy` if there isn't — before any test runs (§3 `policy.py`). Two registered subclasses is a startup error naming both, not a silent pick. Unlike the submission schema there is no per-profile tier to fall back through: nothing about these three values is platform-mandated, so the core's defaults serve every profile.

**Not a `TestCase` base — three separate reasons, any one sufficient.** It isn't a `HarnessTestCase` subclass and appears in no `TestCase`'s MRO, so (a) `unittest` discovery never collects it as a zero-test `TestCase`, which the old `AssignmentSchema` was; (b) it can't participate in the MRO conflicts the four-axis split exists to prevent; and (c) it can't be *partially* overridden by one class in a suite, which is the failure mode that made class attributes wrong for run-scoped values in the first place. A course reads config from the resolved singleton, never from `self`.

**Misplacement is an import-time error, not a no-op.** `HarnessTestCase.__init_subclass__` rejects any of these names appearing on a `TestCase` subclass, naming the class, the attribute, and `HarnessPolicy` (§3 `testcase.py`). This check is also why a per-class tier for these values was rejected outright rather than merely deferred (§7 item 16): adding one would make `score_ceiling = None` on a `TestCase` legal again, but meaning something different from the run-level value it is currently a typo for — reintroducing the exact confusion this error exists to eliminate, and requiring either uglier names or a message that has to ask the author which one they meant. This is the whole reason the check exists: `class TestFoo(HW3TestCase): score_ceiling = None` is exactly what a course author would write from habit, it *looks* like it works, and without the check it silently does nothing — or worse, does something in a single-class suite and then stops doing it the day a second class is added.

**Why a singleton class rather than the alternatives.** A nested config object on `HarnessTestCase` (`config.score_floor = ...`) was considered and rejected: it keeps the values in every `TestCase`'s MRO, so it fixes the ergonomics of grouping without fixing the actual defect, which is per-class overridability of a run-scoped value. Environment variables were rejected earlier and for unchanged reasons (§4 "Runtime backstop"). A module-level `configure()` call was rejected because it makes config order-dependent on imports, where a registered subclass is declarative and validated. The cost of the singleton is one more registry and one more discovery-time resolution step — the same pattern the submission schema already pays for, which is what makes it cheap to add rather than a new concept.

**`class_display_order` stays a class attribute** and is genuinely axis 2: it describes one class's position relative to others, so per-class is exactly the right scope. It is the only config attribute left on `HarnessTestCase`, which is a thin level — worth noting, since a level with one inhabitant is not yet evidence that the level needs machinery of its own.

### Class-level aggregates: `tearDownClass`

A test may want to set a field based on an aggregate over every test in its class (e.g. a style bonus based on how many tests passed) rather than a single test's own outcome. The natural place for this is `tearDownClass` — it runs once, after every test in the class has finished — but it's a `classmethod`, so it only receives `cls`, not a test instance, and `self.submission`/`self.grading` as described so far are reached through `self`.

This is resolved by how `self.submission` and `self.test_results` are actually attached (§3): neither is per-test-instance data to begin with, so both live as **class attributes on `HarnessTestCase`**, not instance attributes assigned in `setUp`. Ordinary Python attribute lookup means `self.submission`/`self.test_results` inside a test and `cls.submission`/`cls.test_results` inside `tearDownClass` refer to the exact same objects — no separate access mechanism needed for the class-scope case. (Field access within `self.submission`/`cls.submission` itself is still bracket-only, per above — only the `submission`/`test_results` attribute lookup on `self`/`cls` is ordinary Python attribute access.)

- **`cls.submission`**: the same run-scoped shared object described above. `tearDownClass` can read or write it exactly like a test method can.
- **`cls.test_results`**: the list of `TestCaseResult`s `collector.py` has already built for this class's tests (§3), grouped by class as each test finishes. Because `unittest` always finishes every test in a class before calling that class's `tearDownClass`, this list is guaranteed complete by the time `tearDownClass` runs — no ordering hazard to account for.

```python
class MyTests(MyAssignmentSubmission, HarnessTestCase):
    ...

    @classmethod
    def tearDownClass(cls):
        passed = [r for r in cls.test_results if r.status == "passed"]
        cls.submission.style_bonus = len(passed) / len(cls.test_results)
```

`cls.submission.style_bonus` here is itself just an ordinary field on the submission schema ("`self.grading` vs `self.submission`" above) — `tearDownClass` isn't a new kind of mechanism, it's just another place `self.submission`/`cls.submission` happens to be reachable.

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

Each lives only on its own platform's mixin, not on the profile-neutral `HarnessTestCase` — a Gradescope suite has no `data.json` and a PrairieLearn suite has no `submission_metadata.json`, so putting either on the shared base would expose a field that's meaningless, or simply absent, on the other platform:

```python
# serializers/gradescope.py
class GradescopePlatformData:
    submission_history: GradescopeSubmissionHistory = {}

# serializers/prairielearn.py
class PrairieLearnPlatformData:
    data: PrairieLearnData = {}
    server_files_course_dir: Path      # see "Filesystem paths a test may use" below
```

**This is axis 4, and it is its own mixin rather than a member of the profile bundle** (see "The four axes of a `TestCase`" above). Both classes are plain and non-generic — a platform's input shape is fixed by the platform, so there is nothing here for a course to vary — which is what lets a course mix one in without taking on any of that profile's type commitments. That matters more than it looks: platform input is often load-bearing rather than decorative (on PrairieLearn, `self.data` is the *only* source of the submission for any non-file question type), so a design where reaching it required inheriting the full profile bundle would strand every course that customized a schema. The profile bundles inherit these mixins for convenience, but they are not the only route to them.

Populated once per run, at the same discovery-time moment `self.submission` is attached ("Attaching the singleton" above) — each profile's adapter already locates the relevant file (§3), so populating the class attribute is just parsing that file's JSON before the first test runs.

### Filesystem paths a test may use

Instructor tests need to reach files, and the paths they need move — between platforms, and between a deployed container and a local fixture root. The harness exposes them as class attributes on the same terms as `self.data`/`self.submission_history` above: `Path` objects, **absolute and fully resolved**, attached once per run at discovery time, before any test runs. Nothing writes them, so like `self.data` they get no wrapper and no typo backstop — a plain attribute is the whole mechanism. Being absolute is what makes them immune to a stray `os.chdir` (§3 `__main__.py`).

- **`student_dir`** — on `HarnessTestCase`, so every profile has it. **The working copy the student's program actually ran in** (§8), never the directory the platform mounted. Those diverge the moment student code writes anything, which for a compiled assignment is the normal case, so exposing only one of the two removes the possibility of reading the wrong one. It is always a `Path`, never `Path | None`: on PrairieLearn, a question whose student uploaded no files leaves the directory empty rather than absent (the submission arrives in `data["submitted_answers"]` instead — which of the two to read is a property of the question type, and the instructor authoring that question knows which). Making it optional would push a `None` check into every test for a case that really means "this assignment type doesn't use files." A submission directory that is *absent* rather than empty is a misconfigured fixture and fails at startup with an actionable message, matching §3 `__main__.py`'s treatment of a root override naming a nonexistent directory.
- **`server_files_course_dir`** — on `PrairieLearnPlatformData` only, alongside `self.data`. PrairieLearn's `<root>/serverFilesCourse/` (§2) holds course-shared material — reference solutions, shared library code, data files too large to duplicate per question — and nothing else the harness exposes can reach it. Gradescope has no equivalent, so putting it on the shared base would expose a field that is simply absent on the other platform, exactly as §4's reasoning above does for `data`/`submission_history`.

**Deliberately not exposed:**

- **The adapter root.** A `root` attribute would be the *least* portable thing here, not the most: `GenericAdapter(submission_dir, results_path)` has no root at all — two independent paths with no required common ancestor — so the profile-neutral base would have to synthesize a value that doesn't exist. Worse, it reopens the layout coupling the adapters exist to close: with a root in scope, `self.root / "student"` is the obvious thing to write and it is wrong on Gradescope (`submission`), silently, surfacing as a missing-file error inside a grading run. §3 `adapters/` states the rule — the root locates data a platform hands us, never where code lives — and handing tests the root is what would make it violable. It is also unnecessary: every path under either platform's root is already accounted for (PL — `student` and `serverFilesCourse` named here, `data/data.json` parsed into `self.data`, `tests` reached via `Path(__file__).parent`, `results` withheld below; Gradescope — `submission` named here, `submission_metadata.json` parsed into `self.submission_history`, `results` withheld). If a specific uncovered need appears, the answer is a new named attribute on the profile base where a root is a real thing, not a general-purpose root.
- **The results directory.** §8 requires results to be written only by the harness, after the run; a test writing there either collides with the serializer or is silently overwritten. It stays on the adapter.
- **The test-discovery directory.** For an instructor's own data files the correct idiom is `Path(__file__).parent`, which is right in cases the discovery root is wrong in — see the documentation callout in §3 "Local development workflow" for the full reasoning.

**No platform-name prefixes.** `pl_server_files_course_dir`/`gs_submission_history` were considered and rejected. These attributes only exist on `PrairieLearnPlatformData`/`GradescopePlatformData`, so the mixin already carries "platform-specific, not always available" — enforced by a type checker, not by convention — and a prefix restates the class name inside every member name, paying that cost at every use site. It also collides with a decision already made above: `self.data` is deliberately named to resemble the plain `data` dict PL's own `server.py` hooks pass around, and `self.pl_data` throws that resemblance away. The real argument for prefixes — that an inherited member isn't locally legible, since `PrairieLearnTestCase` appears nowhere on the line using `self.data` — is true of every inherited member in Python; the answer is the documentation callout listing exactly which attributes are platform-specific, in one place, rather than the same information smeared across every use site.

### Test display order

The order of entries in the serialized `tests[]` array is the order tests are shown to students. This is entirely a serialization concern — it does not need to, and does not, match the order `unittest` actually executes tests in. **`RunResult.tests` itself holds execution order**; the display sort described below is a derived view, `RunResult.tests_in_display_order()`, computed on demand and called by each serializer as it builds its output (§3 `result.py`, §3 `serializers/`). `collector.py` owned this sort in an earlier revision and no longer does: display order is a property of the displayed artifact, so it belongs to the code producing one, and storing execution order keeps strictly more information — display order is derivable from it, and it is not derivable from display order.

**Default order — 1-based, by definition position, not alphabetical.** `unittest`'s own `TestLoader` sorts test methods alphabetically by default, which is not what we want here. Instead, `HarnessTestCase.__init_subclass__` runs automatically at class-definition time (the same import-time harvesting moment used for submission-schema registration, above) and assigns each of the class's own test methods (matched via `TestLoader.testMethodPrefix`, same convention `unittest` itself uses) a default `display_order` of `1.0, 2.0, 3.0, ...`, based on where they appear in the source — **1-based**, both because it reads naturally ("test 1," "test 2," ...) and because it leaves the range `(0, 1)` free for a course author to insert a test before the first one (e.g. `0.5`) without resorting to negative numbers. Position is determined by each method's `__code__.co_firstlineno` (the literal source line it's defined on) rather than by relying on `vars(cls)`'s dict-insertion-order alone — a more explicit, self-documenting signal, decoupled from exactly how candidate methods are enumerated.

**Override — `display_order = field("display_order")`.** A float, seeded the same way any other decorator seeds a default (§"`field(name)`: the per-test decorator factory"), so `@display_order(2.5)` simply overwrites that test's definition-based default. Because the default is a float, an override is only guaranteed to interleave safely with undecorated siblings if it's a plain number — this is the same "must be mutually comparable with whatever it's sorted against" caveat that applies to `field()`-based defaults generally, just concretely a non-issue as long as authors stick to numbers, which the grouping use case (below) already encourages. `display_order` is intended for method-level use only; now that `field()` is method-scope only (submission fields no longer go through it — see "`self.grading` vs `self.submission`" above), applying `@display_order(...)` to a class isn't something `field()` supports at all anymore, so the old footgun of it silently creating an unrelated, inert `self.submission` field of the same name no longer exists.

Like every harness-level field except `weight`, `display_order` stays dynamically settable mid-test (`self.grading.display_order = ...`), not locked after discovery — there's no harm in it, since `collector.py` reads whatever `self.grading` holds when the test finishes either way (the same general resolution rule, §"Resolution rule" above). `weight` is the sole exception because its value was validated suite-wide before the run started; see "What a test is worth" above.

Because the default is float-based and 1-indexed, an author can group related tests under a shared integer without renumbering anything else — e.g. `2.1`, `2.2`, `2.3` to cluster three tests around where test 2 naturally sits, or `0.1`/`0.2` to insert tests before the first one.

**Ordering across multiple `TestCase` classes — `class_display_order`.** Everything above orders tests *within* a single class: `display_order`'s default and `definition_index` are both assigned per class, each starting at `1`. A suite with more than one `TestCase` class — the ordinary case, not an edge case; see "Typing `self.submission` to a course's specific schema" above, where `TestFoo` and `TestBar` deliberately share a submission base while varying `F` — therefore has no defined ordering *between* its classes at all. Two classes each produce a first test at `(1.0, 1)`, a second at `(2.0, 2)`, and so on: a total tie on every key the sort has, at every position, so the classes interleave rather than appearing as blocks. `(effective_display_order, definition_index)` is well-defined only for a single-class suite.

The fix is two coarser ordering tiers above the test-level keys — **section first, then class.**

**The primary tier is the section** (§4 "What a test is worth"), not the class. Sections are the grouping a student actually perceives — "functionality," "performance," "style" — and are declared for exactly that reason, whereas classes get split for reasons no student sees: sharing an expensive `setUpClass`, fixing a different axis, parameterized subclassing. Ordering by class first would scatter one section's tests through the output whenever it spans two classes, which is the same defect this tier exists to prevent, one level up. A section orders via **`display_order`, a `float | None` parameter on `Section`, default `None`** — `Section("style", weight=0.10, display_order=2.0)`.

**The class tier survives beneath it**, as `class_display_order`, a `float | None` class attribute on `HarnessTestCase`, default `None` — it now orders classes *within* one section rather than across the whole run. It still earns its place: a section holding two classes has the same interleaving problem the section tier just solved, and the same answer.

- **Grouping is absolute at both tiers.** Every test of one section is emitted before every test of the next; within a section, every test of one class precedes every test of the next. No test-level value can move a test across either boundary.
- **Sections (or classes) that set their order lead**, ascending by value; **those that leave it unset follow**, after every one that set it. This is the same set-leads/unset-follows rule at both tiers.
- **`MAIN` participates as an ordinary section** with no `display_order` set, so it follows every section that declared one. It takes no `weight` or pool cap (§4 "What a test is worth"), but display order is not a pool concept and needs no exception.
- **Ties — including the entire unset group at either tier — are not an error**, matching the test-level stance below. They resolve in a **stable but unspecified** order (in practice, declaration/import order).

**The default must be `None`, not `0.0`, at both tiers.** Set and unset are distinguishable only if "never set" is a distinct state from every value an author could legitimately choose, and `0.0` is a legitimate choice — a course wanting one class or section to sort ahead of another already at `1.0`. So `class_display_order = 0.0` is a *set* value that leads, while deleting the line entirely sends the class to the back. A numeric default would collapse the two tiers and silently relocate any class that had chosen that number deliberately.

**Stable but unspecified, not undefined.** The unset group's order is deliberately not promised to course authors — author-facing docs should not describe it, and no suite should depend on it. It is nevertheless *deterministic*: the same suite serializes the same order on every run. That is a requirement rather than an implementation accident, and it follows from §6 item 5's settled constraint that serializer output is deterministic by default. Genuinely nondeterministic ordering would make a results.json differ between two runs of an unchanged submission, which is precisely what renders golden-file comparison unusable and every diff noisy.

**Consequence — `display_order` loses cross-class and cross-section reach.** With both groupings absolute, `@display_order(0.5)` hoists a test to the top of *its own class within its own section*, not to the top of the run; the latter was only ever possible because the classes were interleaved to begin with. A suite that genuinely wants one test ahead of everything expresses that by putting it in the section with the lowest `display_order`, in the class with the lowest `class_display_order`. This is the intended trade: a student reading `tests[]` sees coherent per-class blocks, which is worth more than the ability to scatter one class's tests through another's.

**Not a decorator, deliberately.** `class_display_order` is a plain class attribute, consistent with `field()` being method-scope only (see "Override" above). There is no `@class_display_order(...)`. A section's order is likewise a constructor argument on the `Section` object, not a second decorator — `@section(...)` states membership only, so there is exactly one place a section's properties are declared.

**Sorting and ties.** The final `tests[]` order is produced by `RunResult.tests_in_display_order()`, sorting on `(section_rank, class_rank, effective_display_order, definition_index)`, where the first two are the grouping tiers just described and the two test-level keys order tests only *within* one class — `definition_index` (the same 1-based definition-order position used for the default, kept even when `display_order` is overridden) is a pure tiebreaker, never the primary key. When two tests land on the same effective `display_order` — whether an override collides with another test's default, or two overrides collide — **this is not an error**; the one defined earlier in the source wins the tie, uniformly, regardless of which of the tied tests (if any) was decorated. For example, five tests in one class with defaults `[1, 2, 3, 4, 5]` where the fifth is overridden to `@display_order(3.0)`: effective values in definition order are `[1, 2, 3, 4, 3]`; the tie at `3.0` is broken by `definition_index` (`3 < 5`), so the original third test displays first, immediately followed by the relocated fifth test, then the fourth: final order `[1, 2, 3, 5, 4]`. This is a deliberate choice, not just a fallback — erroring on ties would work against the grouping use case above, where landing multiple tests on the same or adjacent values is expected, not a mistake.

**Gradescope's own `number` field, retired.** Gradescope sorts `tests[]` for display using each entry's `number` field, falling back to array position only when `number` is absent — confirmed directly rather than from documentation. Since the harness no longer ships a `number` field at all (see "Harness-level fields vs. field decorators" above — retired in favor of `display_order`, which already solved the same ordering problem without a second, independently-settable sort key that could disagree with it), the serializer never writes `number`, so Gradescope always falls back to array position — which `display_order` already fully controls. The footgun this section used to document (two competing sort keys, silently disagreeing) can no longer occur.

**Execution order is independent of display order — call this out explicitly in author-facing docs.** Because the serializer re-sorts results for display regardless of run order, a test must never depend on another test having already run (state left behind, ordering assumptions, etc.) — standard test-independence practice, but worth stating directly here since `display_order` might otherwise read as implying tests literally run in that sequence.

The same warning has a filesystem half worth stating in the same breath: the submission is copied into `student_dir` **once per run**, not once per test (§8), so anything a test — or the student program it invokes — writes into that directory is visible to every test that runs afterward, in an order nothing guarantees. Once-per-run is the right tradeoff (it is what makes compiling in `setUpClass` viable), but it means `student_dir` is shared mutable state, and tests that assume a pristine copy will pass or fail depending on execution order.

## 5. Reliability requirements

- The harness must **never exit without writing a valid results.json**, on any profile, once an adapter has actually been resolved. Any exception during discovery/execution is caught at the top level; result is `gradable: false` (PL) / `score: 0` with an explanatory `output` (Gradescope) / the generic profile's own equivalent zero/failure state.
- The one exception is **failing to resolve a profile/adapter at all** — a generic deployment missing its required configuration, say. With no known adapter, there's no known location to write `results.json` to in the first place, so this fails fast with a clear error instead of attempting a fallback write.
- A **student-attributable** exception must not abort the run: that test is reported failed with its traceback as output, and the remaining tests still run (standard `unittest.TestResult` behavior).
- A **harness-attributable** exception aborts the run and marks the whole submission ungradable. No partial grade is emitted, because a plausible-looking score produced by broken grading infrastructure is worse than no score: `gradable: false` (PL) / `score: 0` with an explanatory `output` (Gradescope — the platform has no `gradable` equivalent, so a `0` the student will report is the only available signal) / the generic profile's own equivalent failure state. The error is recorded in results.json for the instructor, and the student-facing message says to contact the instructor. **What that record contains is `RunResult.ungradable_reason`, an `UngradableReason`** (§3 `result.py`); what a partial `tests[]` contains alongside it, and how each platform renders both, is §7 item 19.
- **A failed test-module import must halt the run, and reaching that verdict requires an explicit check.** `unittest`'s loader catches the `ImportError` and substitutes a `_FailedTest` placeholder that errors exactly like an ordinary test, so nothing about its arrival distinguishes it from a student-attributable failure. The origin rule below happens to land correctly (the traceback's frames are in the loader, not the submission root), but only incidentally; `collector.py` recognizes the placeholder by name so the rule holds deliberately (§3 `collector.py`). Without it, one broken import becomes a single failed test and the rest of the suite is graded and returned as if it were meaningful.
- **A container killed by the platform's timeout is the one failure no in-process mechanism can report**, since SIGKILL runs nothing — not `runner.py`'s catch, not the emergency writer, not a `finally`. The never-exit rule cannot be honored here, and pretending otherwise would be worse than admitting it. What *is* guaranteed is a trail: `diagnostics.py` writes incrementally to a separate file under the results directory throughout the run (§3), PrairieLearn retains everything under `/grade` in its Jobs Page Report however the container exits (§2), and Gradescope captures stdout the same way — so the last entry names the test that was in flight when the kill landed. This is a diagnostic guarantee for the instructor, explicitly not a grading one for the student: a killed run produces no valid `results.json` and no grade, which is correct.
- **A serializer that raises is the one failure the ordinary path cannot report**, since the machinery that would write the record is the machinery that broke. The never-exit rule above is honored by an **emergency writer on the adapter** (§3 `adapters/`), which hand-builds its platform's minimal shape plus the `UngradableReason` alone — never the `RunResult` — and is itself wrapped with a fixed constant blob behind it. `serialization` is therefore a real `UngradableReason.phase`, but one only ever produced by that writer, never by `collector.py`.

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
| Any exception raised outside a test body: module import, `setUpClass`, `setUp`, `tearDown`, discovery, weight resolution, serialization | **harness** — ungradable, halt |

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
except (UngradableError, HarnessError):
    raise
except Exception:
    self.fail("your process() raised")
```

Both names appear because both can surface inside a test body. `UngradableError` is the instructor's deliberate signal; `HarnessError` is the base class of the harness's own raised errors (§3 `errors.py`), several of which fire during a test rather than at startup — assigning to the read-only `self.grading.weight`, a `self.grading.score` outside `[0.0, 1.0]`, `grading_typo_check` in `"error"` mode. A blanket handler converts any of them into a student failure just as readily.

**Documentation is deliberately the whole mitigation here — no mechanism enforces it.** A backstop was designed and rejected: `UngradableError` would record itself at construction and `collector.py` would halt the run on finding a signal that never reached it, catching the swallowed case for authors who don't follow the ordering rule. It was rejected for breaking ordinary exception semantics in two ways a Python author is entitled to rely on. Constructing an exception would have acquired a side effect, so `UngradableError(...)` would no longer be inert. And catching one would no longer *handle* it — `except UngradableError:` would run the handler and then be overridden, which is not what `except` means in Python. Both costs land on every course that uses the harness correctly, to protect the one that doesn't, and a grading framework that quietly redefines `try`/`except` for its own exceptions is a worse failure mode than the one it prevents. This is the rare case in this spec where a silent failure is accepted rather than engineered out; the mitigation is that the ordering rule appears in author-facing documentation wherever `UngradableError` does.

A `@penalty` test follows the same rule and therefore **deducts nothing on a student-attributable error** — it scores `0.0`, the same as a pass. Taking points for an exception is only defensible when the exception is evidence of the violation the test checks for, and an arbitrary crash is not.

## 6. Open questions / future work

1. **Custom `pl-question-element` design**: not yet started. The PrairieLearn serializer's schema should be pinned now (even though the renderer comes later) so the two aren't developed against a moving target.
2. **Helper methods for common workflows**: no concrete list yet — revisit once enough real tests have been written to see which patterns actually recur often enough to warrant a shared helper, rather than guessing upfront.
3. **HTML diff rendering — presentation direction chosen and kept; the engine underneath replaced.** The original survey (stdlib `difflib.HtmlDiff`, `ocdiff`, `diff-match-patch`, Pygments' `DiffLexer`; demos in `diff-demos/comparison.html`) found that none of them combined the three things student-facing feedback needs — character-level highlighting, visible whitespace, and collapsible context — and a custom renderer was built: `diff-demos/diffview/diffengine.py`, plus prev/next navigation, approved as the direction (`diff-demos/diffview/diffview.html`). The presentation half of that decision stands unchanged and is now specced as `diff/render.py` (§3).

    **What was wrong was treating that survey as also settling the engine.** The libraries were rejected on *presentation* features, and "stdlib-only, no dependency" was then carried over as a virtue it had not earned (§3 "Python version"), leaving `difflib.SequenceMatcher` doing the actual comparison. That has worst-case behavior nobody had measured: character-level diffing is quadratic, taking 9.2s on a single 8,000-character line and 37.8s at 16,000 — past PrairieLearn's default 30s timeout on *one line* of student output. A per-line length cap does not bound it either, since 2,000 changed lines of 500 characters each take 58s with every line under the cap.

    Resolved by splitting the layers: presentation stays custom, comparison moves to `diff-match-patch` (§4 "Diffing student output"). The same cases become 0.000s and 0.012s respectively, and `Diff_Timeout` supplies, already vetted, the work budget that would otherwise have been hand-written. `myers` was evaluated and rejected: its implementation copies the full accumulated edit history at every step of every diagonal, making it roughly O(D²·N) rather than the O(ND) Myers actually is, so wholly-wrong output — the single most common failing submission — takes 83.5s at 1,000 lines where `difflib` takes 0.000s. That is a verdict on the package, not the algorithm. `ocdiff` is ruled out separately and permanently by §3's pure-Python constraint.

    Still provisional: the name `diffview`, and the move of the prototype under `harness/` with real expected-vs-actual input rather than the hand-built examples in `diff-demos/diffview/examples.py`.
4. **PrairieLearn's 1MB `results.json` limit (§2) — strategy resolved; two constants pending real student data.** Exceeding the limit is not a degraded outcome but a total one: PrairieLearn reports an error and the submission gets no grade (§2). Four mechanisms, in the order they apply.

    **Ship structure, not markup.** The original framing assumed rendered HTML would be transported. It should not be: HTML expands its input 5–9× before JSON escaping, and 81% of the bytes in a rendered diff are markup rather than content. PrairieLearn's schema is ours (§2), so it receives the diff model and the element renders it; only Gradescope, whose `output` is a mandated string, receives HTML (§3 `serializers/`).

    **Compress with lzma, and only when the payload would otherwise not fit.** Lossless reduction always precedes lossy reduction. The codec is not interchangeable: zlib's 32KB window cannot see across two large fields, so it charges nearly full price for the expected output alongside the student's (122KB vs 61KB at 2,000 lines × 200 chars); lzma's window spans both and **deduplicates them, making the entire expected output cost +104 bytes** on a real 447-line transcript. That is 2.3× better and removes any temptation to omit the expected output to save space. Compression is applied whole-document, the encoding is recorded in `results.json`, and a decoder ships with the harness (item 6) since PrairieLearn allows downloading a student's `results.json`.

    **The payload cost of precomputed diffs is real but small.** A diff is an expansion of its inputs, so shipping one costs 3–17× raw output when each test is compressed in isolation. That is not how `results.json` is written: compressed as one document, cross-test similarity — every test in an assignment produces the same *shape* of output — cuts the gap to 2.7×, because diff metadata is more repetitive across tests than the output is (6.8× cross-test gain vs 2.2×). In absolute terms a 20-test assignment with **every** test failing at ~2,235 lines each is **33KB, about 3% of the budget**. The ladder below is therefore a backstop against unbounded output, not a routine path.

    **The degradation ladder.** Baseline: failing tests carry their full diff, passing tests carry name, earned and maximum fractions, and status (§4 "Diffing student output"). If that does not fit: **(1)** compress; **(2)** round-robin **by bytes**, dropping whole failing tests' output until the rest fits — a test that loses its output degrades into exactly the shape a passing test already has; **(3)** only if a single test alone still exceeds the budget, truncate within it *from the end*, preserving the prefix.

    Two things the ladder deliberately does **not** do. It never drops interior unchanged context, which was the obvious first cut and is the wrong one: on a real Battleship transcript, ±3 lines of context saves 640 bytes and leaves a student unable to tell which turn, whose board, or which phase they are looking at. A test whose context has been stripped contributes nothing actionable, so dropping *whole tests* and keeping the remainder intelligible strictly dominates. And it never drops structural fields — name, score, status are ~200 bytes per test (roughly 5,000 tests per megabyte) and they are the grade itself.

    **Still open, and deliberately not guessed at**: the truncation depth at rung 3, and the size multiple plus repetition count `diff/trim.py` requires (§4). Both are thresholds that want real student output to calibrate against; both are cheap to change later, unlike the structure above.
5. **Golden-file/snapshot comparison of results.json — deliberately deferred, with the enabling constraint locked in now.** Two plausible consumers: the harness's own tests (given a fixed `RunResult`, a serializer produces exactly this JSON — cheap and high-value, since serializers are pure functions from a dataclass to JSON), and a course author's CI (`fixtures/off_by_one` yields 3/5 with tests 2 and 4 failing, catching the case where editing one test silently changes another's outcome). What's not decidable yet is the comparison itself: whole-file exact match is brittle in ways that need real output to judge — tracebacks in `output` carry line numbers that shift whenever the instructor edits the test file, which is exactly when a spurious diff is most costly, and the HTML diff renderer (item 3) can emit a great deal of markup into a field meant for human eyes. A usable feature needs a normalization/masking layer, and *what to mask* is the entire design problem. The plausible alternative — comparing a projection instead (per-test `name → (status, score)` plus the submission total), stable by construction and probably closer to what an author actually cares about — isn't a golden file at all but a small assertion API. Choosing between them before seeing what real results.json noise looks like would be guessing. **What is settled now**: serializer output is deterministic by default (§3 `serializers/`), which keeps either path open and cannot be retrofitted cheaply later.

6. **Local-development command surface — shape, behavior, and whether it should exist at all.** §3 "Local development workflow" writes its examples as a `harness local` subcommand, but that spelling was never argued for, only assumed while working out the underlying capabilities. The prior question is whether a dedicated CLI earns its place: `python -m harness` with a root override already covers both producing a results.json and debugging under a launch configuration, since every local run now goes through the harness entrypoint (editor test-explorer integration having been dropped — §3 `testcase.py`). What's genuinely left over is scaffolding (copy the fixture tree, create `results/`, report where things landed), the debug escape hatches, and — new since this item was written — **a decoder that takes a `results.json` path and writes out its decompressed contents** (item 4), which an instructor needs because PrairieLearn lets them download a student's `results.json` and lzma-compressed fields are not readable by eye. That third capability shifts the balance slightly toward a real command surface: scaffolding and debugging are both things an instructor does *while developing*, but decoding is something they do while *supporting a student mid-term*, at a moment when "copy this three-line script" is a worse answer than a command that already exists. Enough for a small CLI, or possibly just flags on `python -m harness`, or a documented three-line script instructors copy. The case for folding it into `python -m harness` is stronger now that nothing else drives a local run. Worth deciding before writing `local.py`, since the answer determines whether that module is a command or a library function.

    Two specific behaviors, one settled and one still open:

    - **Precedence between CLI flags and environment variables — settled, conditional on there being flags at all: the conventional order, adopted verbatim.** Highest to lowest: command-line flags, then environment variables, then a config file (if one ever exists), then built-in defaults. This is what AWS CLI, kubectl (`--kubeconfig` over `KUBECONFIG`), Docker (`--host` over `DOCKER_HOST`), Terraform (`-var` over `TF_VAR_`), and git all document, and the organizing principle behind it — narrower and more deliberate scope wins — lines up with how the harness already splits these channels: env is how a *platform* configures a run (container entrypoints, a launch configuration's environment block), flags are how a *human* configures one invocation. The known exceptions to this convention, where env deliberately outranks flags (`NO_COLOR` and similar), all involve an operator overriding a hardcoded script, which nothing here does. No conflict arises in production either way, since the deployed entrypoints pass no flags.

        One consequence to honor rather than discover later: **boolean flags need both polarities.** With `HARNESS_DEBUG=1` set in an instructor's launch configuration and flags outranking env, `--no-catch` alone can't express "not this run" — there must be a `--catch` to turn it back off, or env silently wins for that setting and contradicts the stated order. Separately, the §3 `runner.py` safety gate (the catch can't be disabled unless a root override is in effect) is a hard constraint, not a precedence rule: it applies regardless of which layer asked.

    - **`--submission` supplied alongside `--profile prairielearn`.** The overlay is Gradescope-only by design, since a PL submission isn't necessarily a directory (§3). Accepting and ignoring it would be the quietest possible wrong answer — an instructor believing they swapped in a broken submission while grading the one already in the fixture. It must be a hard error, whatever the surface ends up being.

7. **Verifying the two Gradescope surfaces the ungradable projection rests on.** The projection itself is settled (§7 item 19, §3 `serializers/`), and one of its two premises is confirmed empirically: an instructor *does* see tests marked `visibility: "hidden"`. Two remain. **Is `stdout_visibility: "hidden"` visible to an instructor in the web UI?** The documented meaning of `hidden` is "not shown to students," which implies yes, but `extra_data` also read as instructor-reachable in the docs and turned out to render nowhere — so this is worth confirming rather than assuming, by the same route (a probe autograder emitting a static results.json; `gs-extra-data-probe/` is the existing one and needs a one-line edit). The answer does not change the design: if instructors cannot see hidden stdout, the stdout channel simply falls back to being the backstop for an emergency-writer failure, which is the reason it is there regardless. **And which `output_format` best renders a traceback** in the synthetic entry — `text`, `md`, or `ansi` — is a question to settle against real crash output while writing the Gradescope serializer, not against a mock now.

8. **How PrairieLearn renders `@penalty` and other point-denominated feedback.** The settled Gradescope rendering for a penalty test is `Failed −X points` on failure and `Passed` on a pass (§4 "What a test is worth"), which is straightforward there because Gradescope's results.json carries real points. PrairieLearn's does not — the harness emits a `0.0`–`1.0` fraction and PL's point value lives in `infoAssessment.json`, outside anything the grading container can see. So the PL-side wording of the same feedback is genuinely undecided: a percentage (`Failed −10%`), a fraction of the question, or something the element computes from data the harness doesn't have. This belongs to the custom `pl-question-element` design (item 1) rather than to the serializer, and is recorded here so it isn't mistaken for settled by the Gradescope half being settled.

9. **Precedence between `message` and Gradescope's per-test `output` — deliberately deferred.** Both now exist and both target the same rendered surface. `message` is harness-level plain text (§4 "Harness-level fields vs. field decorators"); Gradescope's per-test `output` is a platform-specific field its schema mandates, and the Gradescope serializer *composes* that string from `message`, the rendered diff, and the invocation record (§3 `serializers/`). So an author who sets the Gradescope-specific `output` directly is overwriting something the serializer also builds, and nothing currently says which wins.

    Silently concatenating them, or silently preferring one, is the auto-merge shape this design rejects everywhere else. The two defensible answers are a documented full override — the author has deliberately taken over a platform-specific field, and that reading is probably right — or a hard error on setting both, which is louder but arguably heavy-handed for a field the author legitimately owns. Deferred rather than guessed at, because the answer depends on how often courses actually reach for Gradescope's `output` once `message` and `diff` cover the common cases, which no one yet knows.

10. **Whether Gradescope enforces any `results.json` size limit — unverified.** No limit has been hit in practice across prior use, and none is documented. That is evidence, not a contract, and it is recorded here as an observation rather than folded into §2's platform facts, which are reserved for things actually verified. The asymmetry it produces is load-bearing in item 4 — PrairieLearn has a hard limit and an escape hatch (our own schema, so structure rather than markup, plus compression), Gradescope has neither a known limit nor an escape hatch (`output` is a mandated string the platform renders) — so if a Gradescope ceiling does turn out to exist, item 4's Gradescope half needs revisiting, not just a constant adjusted.

## 7. Resolved questions

1. **`None`-omits-field vs. platform-required fields — resolved.** The root cause was overloading `None` to mean two different things — "leave this out" and Python's ordinary "no value," which already has a fixed JSON meaning (`null`) the old rule was quietly taking away from every field in the system. The fix: a dedicated `Omit` sentinel and `Omittable[X]` type (§4 "Omitting a field") now carry the "leave this out" meaning, freeing `None` to mean real JSON `null` again. `score` (§2's one confirmed hard requirement) is declared at both scopes as plain `float`/`float | None`, never wrapped in `Omittable[...]`, so omitting it is a static type error, not just a documented footgun. That only helps when a type checker is running, so the harness also folds an explicit `score = None` into the same computed-default fallback used when `score` was never touched at all — `collector.py` itself, for each test's `self.grading.score` (`1.0`-on-pass/`0.0`-on-fail, inverted for `@penalty` — see item 16); the resolved serializer, for whichever `self.submission` field the platform's total belongs in (§4 "The accumulating score field") — `score` can reach serialization as a real number, but never as `None`, and can never be omitted at all. See §4 "Omitting a field: `Omit` and `Omittable[X]`."
2. **PrairieLearn visibility semantics — resolved.** PrairieLearn does not expose due date, publish state, or submission history to the grading container by default — the platform deliberately isolates each part of an assignment. `data.json` is available to inject arbitrary course-author-defined info into (and `serverFilesCourse/` could carry shared config), but nothing standard carries due-date/publish-state today, and requiring course authors to hand-populate it is unrealistic to rely on.
   - Consequence: `visibility: hidden` and `visibility: visible` are fully supportable on PrairieLearn now — they're static per-test flags our custom element can honor with no external context.
   - `visibility: after_due_date` / `after_published` are **not supported by default** on PrairieLearn. Treat them as Gradescope-only for now (same status as `@leaderboard`), rather than building speculative support for a data.json convention nobody will populate. If this is ever needed, it would require us to explicitly define and document a required `data.json`/`serverFilesCourse` field (e.g. injected via a course's `server.py` `generate()`/`file()` hooks) — a deliberate future decision, not an assumed default.
   - What was still open — whether the harness should do anything (error, warn) when a course author sets `after_due_date`/`after_published` on a PL-targeted test — is resolved by a general rule §4 settled afterward: the harness never validates field *values* (only key typos, via `grading_typo_check`, and only for `self.grading`; see §4 "Compound values: no presupposed shape" and `visibility`'s plain `Omittable[str]` typing, not a `Literal`). So no special-casing is needed: the value just serializes through like any other field. What the (not-yet-built) `pl-question-element` does with an unsupported value is properly scoped to §6 item 1, not this one.
3. **`data.json` → internal submission model — resolved: no cross-platform normalization.** PrairieLearn's `params`/`correct_answers`/`submitted_answers` structure has no Gradescope equivalent at all — Gradescope submissions are always just files, never a platform-supplied JSON blob describing question data — so there's no "other side" to normalize against, and building one would just wrap a PL-only concept in unneeded generality. Resolved instead by shipping ergonomic, per-profile, *unnormalized* access: `self.data` on `PrairieLearnTestCase`, a `TypedDict`-typed read-only dict loaded once from `/grade/data/data.json` — see §4 "Platform-provided input data: `self.data` and `self.submission_history`". This also resolves item 8 below, and its Gradescope-side counterpart, item 7.
4. **Per-class custom `F` alongside a shared submission-field schema base — resolved.** The root cause was `self.submission` being declared through `HarnessTestCase`'s own generic parameters in the first place — any shared base fixing one parameter (`S`) while a subclass wants to vary the other (`F`) forces two incompatible instantiations of the same generic class into one MRO, no matter what the parameters are named. The fix: `self.submission` is no longer part of `HarnessTestCase`'s generics at all. It's backed by a dataclass (`RequiredSubmissionFields`, extended per-profile and discovery-time singleton-registered — see §3 "Profiles" and §4 "`self.grading` vs `self.submission`") rather than a `TypedDict`-typed dict, attached to `HarnessTestCase` automatically with no per-`TestCase` inheritance required, and — when a course wants its custom submission fields statically typed — via a separate, unrelated generic mixin (`SubmissionData[Sub]`) rather than a second parameter on `HarnessTestCase` itself. Two different generic classes, each instantiated once, don't conflict with each other under multiple inheritance, so `F` and `Sub` vary completely independently with no ceremony required for the common case. See §4 "`self.grading` vs `self.submission`" and "Typing `self.submission` to a course's specific schema."
5. **Typo safety for freeform dynamic fields — resolved.** `self.grading`'s bracket side stays freeform at runtime (§4, any key settable with no declaration, unlike `self.submission`'s declare-before-use model), but is now typo-checkable without giving that up: that side is statically typed as `Grading[F]`, where `F` is a `TypedDict` (`GradingFields` by default) that profiles and course authors extend by inheritance for their own fields — see §4 "Typed access via `Grading[F]`". (`self.grading`'s other side — the harness's own fixed fields, dot-accessed — was later split out entirely; see item 10 below. It needs no typo-check of its own, being ordinary attribute access.) A misspelled bracket-side key (`self.grading["outpt"]`) is flagged by any IDE/type checker built on mypy or pyright, for profile-shipped and course-custom fields alike, in one unified namespace. A runtime "did you mean" backstop (§4, same section) also catches it when no type checker is running, defaulting to a warning, configurable via `grading_typo_check: Literal["warn", "error", "off"]` on the run's `HarnessPolicy` (env vars were considered and rejected: Gradescope has no way to inject one without rebuilding the image, and it would sit far from the code it governs — see §4's "Runtime backstop"). Where that attribute lives was itself an open question for a while — first on `HarnessTestCase`, then on an `AssignmentSchema` base — and is now settled; see item 15 below.
6. **[Hypothesis](https://hypothesis.readthedocs.io/en/latest/) compatibility — resolved: `is_minimal_failing_hypothesis_example()`.** `setUp`/`tearDown` (and so `self.grading`) run once per `unittest` test call, not once per Hypothesis example — a `@given`-decorated test body is what runs many times *inside* that one call, once per generated example plus extra calls during shrinking, all against the same `self.grading` object. Confirmed empirically: an `.append()`/`+=` inside such a body accumulates one entry per internal call, not per logical example — a 20-example failing property produced 46 total invocations and a `self.grading.message` (then named `output`) polluted with 22 entries, including large unshrunk intermediate values, before the search settled on the minimal counterexample. Naive mid-test mutation (§4 "Resolution rule") is therefore unsafe to use unguarded inside a Hypothesis-driven test body.

    The fix needs no new `self.grading`/`self.submission` mechanism — only a predicate course authors gate their own mutations behind: `is_minimal_failing_hypothesis_example()`, a thin wrapper living in its own module (e.g. `harness/hypothesis_support.py`, imported only by courses that use Hypothesis — not a core harness dependency) around `hypothesis.control.current_build_context().is_final`. That attribute isn't in Hypothesis's public `__all__`, but it's the exact mechanism the fully public, documented `note()` function and the public `stateful` testing module both rely on for the identical "this is the call worth reporting" concept — a stable pattern Hypothesis's own public features depend on, not a fragile accident.

    ```python
    from harness.hypothesis_support import is_minimal_failing_hypothesis_example

    @given(st.integers())
    def test_property(self, x):
        result = compute(x)
        if is_minimal_failing_hypothesis_example():
            self.grading.message = f"counterexample: x={x}, result={result}"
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
    - **Stay harness-level**, now dot-accessed on `self.grading` like `self.submission`'s own fields: `score`, `name`, `output`, `hide_errors`, `display_order`, `status`, and the field for what a test is worth. (`output` was later retired from this list too, on this item's own test — it named a Gradescope field and carried no format contract — and replaced by `message` and `diff`; see §4 "Harness-level fields vs. field decorators" and "Diffing student output.") That last one was briefly renamed to `max_points` on the reasoning that `score`'s computed default needed *some* "points possible" concept and that Gradescope's calling it `weight` was not itself a justification. Item 16 later removed the points concept entirely, and the field is `weight` again — now meaning a fraction of its enclosing scope rather than `gradescope-utils`' points, which is why the collision is caught rather than merely tolerated (§4 "What a test is worth").
    - **Retired outright**: `number` — no computed behavior ever existed for it, and everything it did (a display label, and Gradescope's own optional sort key) is already covered by `display_order`, the harness's own, non-`gradescope-utils`-derived answer to ordering. Keeping both was already a documented footgun (two sort keys that could silently disagree); removing `number` resolves it by elimination.
    - **Moved to the Gradescope profile, keeping full ergonomics**: `tags`, `visibility` — declared on `GradescopeGradingFields`/`GradescopeSubmissionSchema` *and* given `field()`-produced decorators the profile exports (§4 "Profile-shipped fields get decorators too"). They were briefly demoted to declaration-only, on the reasoning that they'd take `leaderboard`'s "no presupposed shape" treatment; that was wrong, since both have perfectly well-defined shapes and the treatment exists for compound values that don't. Being profile-specific determines where a field is declared, not whether it gets a decorator.

    `self.grading` itself becomes a hybrid to carry this split: harness-level fields via attribute access, everything else (course-custom fields, and now Gradescope's `tags`/`visibility`) via the pre-existing bracket-accessed `Grading[F]`/`TypedDict` mechanism (item 5 above). `field(name)` is unaffected as a decorator-authoring mechanism — it still produces every method-level decorator uniformly; only where the seeded value ends up (an attribute vs. a dict item) changed, decided by field name, invisibly to whoever writes `field("...")`.

    **Course-facing documentation must state the distinction plainly** — which fields are harness-level (fixed, dot-accessed, identical on every profile) versus field decorators/plain fields (profile-specific or course-custom, bracket-accessed) — since the two now genuinely behave differently, not just conventionally differently.
11. **`score_field` — resolved: removed from `HarnessTestCase`, folded into each serializer's own responsibility.** It only ever mattered for a generic deployment's custom vocabulary — Gradescope's and PrairieLearn's schemas both hardcode a field literally named `score` (§2), so neither profile's serializer ever needed it configurable. `collector.py` now computes one profile-agnostic quantity, `RunResult.total_score` (each test's resolved `score` times its effective weight, summed), with no notion of which `self.submission` field it belongs in; each serializer decides that for itself — hardcoded to `.score` for Gradescope/PrairieLearn, a `PseudoField[str]` on the deployment's schema for the generic profile (item 17) — and performs the same `None`-folds-to-default fold-in `score` itself already used (item 1 above), plus the `score_floor`/`score_ceiling` clamp and whatever unit conversion its platform needs. That last step flipped sides when item 16 replaced points with fractions: PrairieLearn, which used to divide by the run's total points to reach its required `0.0`–`1.0` score, now converts nothing at all, and Gradescope, which used to need no conversion, now multiplies by its `max_points` pseudo-field. See §4 "The accumulating score field."
12. **Penalty tests — resolved** (was §6 item 9: point-deducting tests for a violated constraint).
    - **No sign-flip logic anywhere in the harness.** `max_points` stays non-negative, always — it's the same "points possible" value used for `score`'s computed default and for `total_score`/the PrairieLearn fraction conversion (§4 "The accumulating score field"), and letting it go negative would corrupt both. A penalty test sets its own score directly in the test body instead, the same dynamic-override mechanism non-binary partial credit already uses:
      ```python
      @max_points(2)
      def test_no_banned_imports(self):
          if uses_banned_import(self.submission):
              self.grading.score = -2
          self.assertFalse(uses_banned_import(self.submission))
      ```
      **Superseded by item 16, which added a `@penalty` decorator after all.** The reasoning above — that the dynamic-override escape hatch already covered penalties, so no dedicated mechanism was warranted — held only as long as nobody looked closely at the pattern it was endorsing. The violation condition is stated **twice** in those five lines, once to set the score and once to assert. Edit one and forget the other and the test reports a failure while deducting nothing, or deducts on a pass; both are silent wrong grades from an edit that looks local and correct. The decorator states the condition once (§4 "What a test is worth"), and the no-sign-flip principle above survives intact: `@penalty(0.10)` still declares a non-negative magnitude, with the sign supplied by the harness at one known place rather than by course-authored arithmetic.
    - **`score_floor`/`score_ceiling` (§4) bound the submission-level total** — default floor `0.0`, default ceiling `1.0` since item 16, both overridable (including disabling either side via `None`), enforced unconditionally by the serializer regardless of whether the total came from the computed default or was set directly by a test/`tearDownClass`. The default floor of `0.0` is also why `@penalty` needs no floor headroom of its own the way `@extra_credit` needs ceiling headroom: penalties eat into earned credit but cannot drive a submission negative, which is the wanted behavior, while extra credit is by definition a claim to exceed full marks.
    - **The two platforms differ on what score values they accept, and that asymmetry is what makes penalties portable and extra credit not.** **Gradescope imposes no range restriction** — values above the assignment's point total and below zero are both accepted — so penalties and extra credit are equally expressible there. **PrairieLearn clamps `score` to `0.0`–`1.0`** (§2), with no way to represent a total above full marks; extra credit on PL has to be split into separate questions ([assessment docs](https://docs.prairielearn.com/assessment)), which is why `@extra_credit` is a discovery-time error on that profile (§3 `serializers/prairielearn.py`). Penalties are unaffected on both, since the default `score_floor` of `0.0` keeps the total in PL's range without the course doing anything. A course that lowers or disables `score_floor` to let penalties drive a submission negative is therefore doing something Gradescope supports and PrairieLearn does not; worth an empirical check on a real negative-`score` fixture run, since Gradescope's published spec says nothing about sign constraints either way and this rests on observed behavior rather than documentation.

13. **Local dev/test workflow — resolved: root-redirected real profiles plus a mandatory container check** (was §6 item 2). Two tiers, specified in §3 "Local development workflow": a local run drives the *real* profile against an instructor-maintained fixture tree with the adapter re-rooted (§3 `adapters/`), and `docker run -v ...` verifies platform integration before deploying. What's resolved is the mechanism and the fixture model; the command surface that invokes it — including whether a dedicated CLI is warranted — is deliberately left to §6 item 6. The generic profile — the original tentative answer — was rejected: a profile bundles adapter, serializer, *and* default submission schema, so running a GS/PL-targeted suite under it exercises an output shape the deployed run never produces, silently. One consequence fell out and is specced alongside it: serializer output became deterministic by default (§6 item 5). Two others were proposed and then dropped — lazy profile resolution and runner-independent collection, which together would have let an editor's native test integration run a harness suite. Both existed solely to enable per-test gutter debugging; a launch configuration covers the need without either, so editor integration is explicitly unsupported and `HarnessTestCase` fails loudly when invoked that way (§3 `testcase.py`). Fixture scenarios are separate root trees rather than one tree with a swapped submission directory, because on PrairieLearn the submission isn't necessarily a directory at all — input-element questions carry it as `submitted_answers` inside the instructor-supplied `data.json`.

    **Deliberately not covered by tier one, documented rather than papered over**: isolation (§8's privilege drop has no local equivalent, though `harness/isolation.py` keeps identical semantics either way) and randomized-question variants beyond whichever one the fixture's `data.json` snapshots. Tier two exists for the first; the second is the instructor's to cover with one fixture root per variant.

    **Adjacent question this surfaced — since resolved**: §8 was written as a hard requirement ("student code **must only** be able to read, write, and execute within its own submission directory"), but whether student code runs in-process or as an isolated subprocess is the instructor's call. §8 now describes isolation as a capability the harness *offers* through `harness/isolation.py` rather than one it enforces — the harness cannot detect execution routed around the utility, so a check would be unenforceable theater. That reframing also closed §8's subprocess-protocol question, which had presupposed Python-to-Python submissions.

14. **Per-profile `TestCase` convenience bases and the `F`-side MRO conflict — resolved: `HarnessTestCase` becomes non-generic, and terminality is accepted rather than engineered around** (was §6 item 7). The item asked whether `GradescopeTestCase(SubmissionData[...], HarnessTestCase[GradingFields])` reintroduced the conflict item 4 had just resolved on the `Sub` side. It did, and for the same reason: a type parameter was still living on the one class every `TestCase` must inherit. The fix is item 4's, applied one more time — `F` moves onto its own `GradingData[F]` mixin and `HarnessTestCase` ends up generic in nothing, so no bundle can collide with a subclass over a parameter the bundle doesn't own. Platform-provided input data (`self.data`, `self.submission_history`) came off the profile bases onto their own non-generic mixins at the same time, which removed the coercion that made the conflict unavoidable: reaching platform data no longer requires accepting a profile's schemas. See §4 "The four axes of a `TestCase`, and what a bundle may fix."

    **What is not fixed, deliberately.** A bundle that *does* fix an axis is still terminal in it, permanently — that's a property of generics, not a bug, and PEP 696 defaults don't escape it (a concrete default closes the extension path that `Any` leaves open) — which is a separate matter from the defaults `GradingData`/`SubmissionData` do declare, whose purpose is making a bare mention loud rather than making a bundle extendable (§4 "Four ways to spell a class's vocabulary"). The commitment is now per-axis and opt-in rather than a package deal, which is the whole of what the restructure buys. `GradescopeTestCase` remains terminal in axes 1 and 3 and is documented as such; a course wanting either of its own assembles its own base from the same mixins.

    **Two concrete defects this exposed, both corrected in §4.** `GradescopeTestCase` fixed `F` to the profile-neutral, *empty* `GradingFields` rather than Gradescope's own `GradescopeGradingFields` — paying permanent terminality to buy nothing, and worse than nothing statically, since an empty `total=False` `TypedDict` makes `self.grading["tags"]` a type error on the very base Gradescope courses were told to inherit, contradicting §4's own documented way to set that field. `PrairieLearnTestCase` fixed the same empty vocabulary, which for PL was *correct* (it ships no bracket-side fields yet) and therefore the purer form of the trap; it now omits the axis entirely. The rule that falls out and now governs both: **a bundle fixes an axis only where it has something meaningful to put there.**

15. **Where harness-behavior config lives, and whether `AssignmentSchema` is its home — resolved: a standalone registered singleton, and `AssignmentSchema` is deleted** (was §6 items 2 and 3). The two questions turned out to be one: `AssignmentSchema` was only ever the answer to "where does config go," and it was the wrong answer for a reason that had nothing to do with accumulating more options. `grading_typo_check`, `score_floor`, and `score_ceiling` are **run-scoped** — a run emits one `results.json` with one submission-level total, so there is exactly one meaningful value of each — but as class attributes on a `TestCase` base they were per-class overridable. Two classes in one suite could set contradictory floors with nothing to resolve them; whichever the serializer read won, silently, and a student got a wrong grade with no error raised anywhere. That is a correctness defect, not an ergonomics one, and no amount of grouping the attributes into a nested config object would have touched it, since the values stay in every `TestCase`'s MRO either way.

    **The resolution**: `HarnessPolicy` in `harness/policy.py` (§3, §4 "Run-scoped behavior config: `HarnessPolicy`") — a plain class, not a `TestCase` base, holding all three; a course overrides by subclassing it once; `__init_subclass__` registers subclasses and `__main__.py` resolves exactly one at discovery, falling back to `HarnessPolicy` itself, with two registrations a startup error. This reuses the registered-singleton pattern `submission.py` already established rather than inventing a mechanism, minus the per-profile fallback tier, which these values don't need — nothing about them is platform-mandated. Misplacing one on a `TestCase` is an import-time error naming the class, the attribute, and `HarnessPolicy` (§3 `testcase.py`), because writing `score_ceiling = None` on a `TestCase` is exactly what habit produces and it would otherwise fail silently.

    **`AssignmentSchema` is gone.** Its original justification — already the shared base holding submission-field declarations, so config rides along free — expired when submission fields moved to their own dataclass hierarchy (§4). What remained was a class holding no schema, whose name said it did, and which `unittest` discovery collected as a zero-test `TestCase`. Nothing inherits from it now; `class_display_order` stays on `HarnessTestCase` as a genuinely class-scoped attribute (§4 "Test display order"), and it is the only one left there.

    **One scope contradiction fell out and is fixed.** §4 twice described the `"max_points"` default ceiling as the sum of `max_points` "across the class's tests," which contradicts its own definition as a bound on the run-level submission total. It now reads "across every test in the run," in all four places that stated it. (That sentinel no longer exists — item 16 retired it.)

16. **Finer-grained `score_floor`/`score_ceiling` — resolved: no per-test or per-class tier, because the cases that motivated one were asking for something else** (was §6 item 6). The item deferred the question on the grounds that a per-test tier would have to *compose* rather than cascade — clamp each test, sum, clamp the total — since a per-test floor inheriting the run's `0.0` would silently break the penalty pattern. That analysis was right and is now moot: the two concrete motivating cases were extra credit and penalties, and neither wants a bound.

    - **A per-test ceiling could never have produced extra credit at all.** Exceeding full marks is a claim about the run's *total*, and under the compose model the run-level ceiling still applies last — so an `@max_points(0)` test with a per-test ceiling of 5 points would have had those points clamped away by a run ceiling of "sum of `max_points`," which that test contributes `0` to. The knob would have looked like it worked and silently done nothing.
    - **Both cases became decorators instead** — `@extra_credit(f)` and `@penalty(f)` (§4 "What a test is worth") — which place a test outside the graded pool rather than bounding it inside one. Extra credit's real requirement, ceiling headroom, is expressible only at the level the ceiling lives at, which is the run.
    - **What remained was bounding a dynamically computed score** — a performance-scaled test that can overshoot, an attempt-decayed one that can undershoot. In both, the bound is an expression the author has already written on that line (`min(1.0, baseline / actual)`), in the one place a reader looks for it; a declarative tier would move the bound away from the formula it constrains and save nothing.
    - **A per-class tier was rejected outright rather than deferred**, on a cost the original item hadn't surfaced: `HarnessTestCase.__init_subclass__` currently *rejects* these names on a `TestCase` subclass, and that guard exists precisely because `class TestFoo(HW3TestCase): score_ceiling = None` is what an author writes from habit. A class tier would make that line legal again while meaning something different from the run-level value it is currently a typo for. Separately, class ≠ section: authors split `TestCase`s to share an expensive `setUpClass`, to fix a different axis, for parameterized subclassing — so a cap bound to class membership would silently change scope the day a class is split for reasons unrelated to grading.

    **The resolution reached well past the original question.** Chasing what a section cap would actually buy showed that for ordinary tests it is equivalent to setting weights correctly, and only adds expressive power over pools whose magnitudes no denominator bounds — extra credit and penalties. That in turn exposed the deeper problem: points force every weight in a suite to be recomputed by hand whenever a test is added or removed, purely to preserve proportions the instructor stated once. Hence **the weighting model in §4 "What a test is worth"**: `@weight` as a fraction of its enclosing scope, undeclared tests splitting the remainder, `Section` objects as named pools, and the three pool-arithmetic startup errors. It pays off more machinery than it adds — PrairieLearn's points→fraction conversion, `score_ceiling`'s `"max_points"` sentinel, and the run-wide `max_points` summation behind it all disappear — and `self.grading.score` became a `0.0`–`1.0` fraction of a test's own weight, so test bodies no longer know what they are worth.

    **Four consequences worth stating rather than discovering.** Proportional weighting produces repeating fractions, so per-test point displays on Gradescope will not always visibly sum to their section's total (§4 "The accumulating score field" — compute exactly, round once at serialization). `@extra_credit` is unusable on PrairieLearn, which clamps `score` to `0.0`–`1.0` and requires extra credit to be split into separate questions; that is a discovery-time error on the PL profile, not a documentation note (§3 `serializers/prairielearn.py`). **`weight` became the one harness-level field that is read-only at test time**, because its value is validated suite-wide before the run starts and a mid-test reassignment would silently invalidate a check nothing re-runs. And **`self.submission.score` silently changed units** — `= 45` used to mean 45 points on Gradescope and now means 4500% of the submission, clamped to full marks; the fraction unit is now stated at that field and enforced by the same `[0.0, 1.0]` check `self.grading.score` gets.

    **Sections displaced classes as the primary display tier** (§4 "Test display order"). The `tests[]` sort key became `(section_rank, class_rank, effective_display_order, definition_index)`. Sections are the grouping a student perceives, and they are declared for that purpose; classes are split for reasons no student sees, so ordering by class first would scatter a section that spans two classes — the same defect the class tier was introduced to fix, one level up. The class tier survives beneath it, ordering classes within a section, because a section holding two classes has that identical problem again.

17. **Where Gradescope's assignment point total lives — resolved: `PseudoField[X]`, a declared input to serialization that is never serialized.** Once weights became fractions, Gradescope needed a conversion factor it can never write down: results.json has no top-level `max_score` field, since an assignment's point value lives in the Gradescope UI (§2). `HarnessPolicy` was the first proposal and was wrong — it is defined as the knobs configuring *behavior rather than graded output*, and this is neither a behavior nor a preference but the unit the output is denominated in, a fact about the world outside the container. It would also have required inventing a per-profile tier the policy singleton deliberately does not have.

    Resolved as `PseudoField[X]` on the submission schema instead (§4 "`PseudoField[X]`: serializer input that is never output") — cheaper than a policy tier, and located next to the schema it converts. Descriptor-backed and unannotated, so `@dataclass` does not collect it, which makes three things true at once: the natural override spelling (`max_points = 50` in a subclass) is the correct one, it stays writable at runtime, and "never emitted" costs nothing to enforce because serializers iterate `dataclasses.fields()`. It reads as visibly different from an ordinary field in the class body, which was the deciding argument for the descriptor over a plain dataclass field. **No dataclass field is ever a `PseudoField` and no `PseudoField` is ever a dataclass field** — the disjointness is what keeps the rule mechanical rather than remembered. Declared without a default it is required, checked at discovery; Gradescope's `max_points` is declared that way deliberately, since a default of `100` is silently wrong for every assignment not worth 100 and nothing in the container can validate it against the Gradescope UI.

    **A second, unrelated silent failure was found and closed on the way**: subclassing a dataclass does not make the subclass a dataclass, so a course adding a field to an undecorated schema subclass gets an attribute that reads and writes normally and never reaches results.json. `@dataclass` on every schema subclass is now enforced at discovery — not via `__init_subclass__`, which runs before decorators are applied and would see every schema as undecorated (§4 "Every submission schema subclass must carry `@dataclass`").

18. **What makes a run ungradable — resolved: attribution by origin, not by exception type** (revises §5). The intent is that a fault in *grading infrastructure* must never yield a plausible-looking grade: it should halt the run, mark the submission ungradable, record the error for the instructor, and tell the student to make contact. The tempting implementation — treat every non-`AssertionError` as such a fault — was rejected, because that is exactly the split `unittest` already uses to separate errors from failures, and it tracks whether an assertion was reached rather than whose fault the exception was. The most common non-`AssertionError` in a grading run is student code raising: a submission whose function throws inside `self.assertEqual(student.f(x), y)` is an ERROR by that classification. The rule would have taken the most common shape of a broken early-assignment submission, refused to grade any of it, and generated an instructor email — and on Gradescope, which has no `gradable` field, left a recorded `0` for any student who did not write in.

    Resolved in two layers. **An `AssertionError` is always a test failure**, from anywhere, including `self.fail(...)` — an assertion is the instructor declaring a graded outcome, so there is nothing to attribute. This case has to be settled first, and a first draft of this rule that omitted it was broken in the worst possible way: an `AssertionError` raised by an assertion carries frames only from the test file and `unittest`'s internals, never from the submission, so the origin rule below would have classified **every ordinary test failure in the suite** as broken infrastructure and halted the run. **Every other exception** is attributed to *where it came from*, which the adapter can determine because it already knows the submission root: any frame inside that root makes it student-attributable (test fails, run continues); no such frame, or an exception raised outside a test body at all — module import, `setUpClass`, `setUp`, `tearDown`, discovery, weight resolution, serialization — makes it harness-attributable (halt, ungradable). Testing *any* frame rather than the deepest one is what handles student code raising from inside the standard library.

    `UngradableError` is the declared override of that inference, and its real justification is narrower than "an escape hatch": it is the case the origin rule genuinely cannot get right, a **harness fault occurring with a student frame on the stack** — a test calls student code, which calls an instructor-supplied helper, and the helper is broken. A submission-root frame is present, so origin alone would score a bug in the course's own grading code as a student failure. It pairs with `self.fail(...)` and should be documented alongside it: `self.fail(...)` says *this is the student's problem, keep grading*; `UngradableError` says *this is my problem, stop*. It was named for the outcome it declares rather than for blame — `HarnessError` was the first spelling and was wrong twice over: a missing reference binary is not a harness defect, and that name was better spent on the base class of the harness's own raised errors, which it now is (§3 `errors.py`). The two are deliberately unrelated. `UngradableError` derives from `Exception` rather than `BaseException`, on the judgment that the unswallowable-signal treatment is disproportionate to how rarely courses wrap instructor-supplied code in a blanket handler. That leaves the signal catchable by a blanket `except Exception`, which documentation alone would have made a silent failure for anyone not following it — so a blanket `except Exception` in a test can swallow the signal, and the mitigation is a documented catch-ordering rule rather than a mechanism. A mechanism was designed and rejected — recording the exception at construction and halting the run on finding one that never reached the harness — because it would have made constructing an exception non-inert and made `except UngradableError:` no longer actually handle it. Redefining what `except` means for its own exception types is a worse thing for a grading framework to do than leaving one uncommon authoring mistake undetected, and the cost would have fallen on every course that writes tests correctly. See §5 "Attributing an exception." Two false positives are accepted — constructing one without raising it, and deliberately catching one without re-raising — both being either meaningless or exactly the swallowing this exists to catch. See §5 "Attributing an exception." This replaces §5's previous flat statement that per-test errors never abort the run; see §5 "Attributing an exception." What a partial `tests[]` contains when a halt does occur was left open here and is now settled — item 19 below.

19. **What `tests[]` contains when a run halts as ungradable — resolved: `tests[]` keeps one meaning always, and everything else moves to an `UngradableReason`** (was §6 item 7). The item offered three candidates: emit only what ran; emit every discovered test with an explicit `not_run` status; or emit only what ran plus a separate record of how far the run got. The second is not implementable as a uniform contract, and the reason generalizes: a halt can land in three phases with three different amounts of information available. Halting during discovery leaves no roster at all to emit; halting mid-suite leaves a partial one; and halting in `tearDownClass`/`tearDownModule` leaves a **complete** `tests[]`, every entry green, distinguished from a graded run by nothing but `gradable: false` — a field Gradescope's schema does not have. A rule that applies only when discovery happened to finish is worse than no rule.

    **`tests[]` therefore means exactly one thing in every run, halted or not: these tests ran to completion and produced a result.** No status value that exists only on a failure path, and no mostly-empty `TestCaseResult` for a test that has no score, status, or output to report. Everything else lives on `RunResult.ungradable_reason` (§3 `result.py`): `phase`, `where`, `error_type`, `message`, `traceback`, and `tests_not_run`. `None` versus `[]` on that last field are different facts worth keeping distinct — no roster ever existed, versus every test ran and a teardown hook died after them. `message` is separate from `traceback` for one case that earns it: `raise UngradableError("the reference solution binary is missing")` is the only part an author deliberately wrote and the only part fit to render as a single line.

    **Determining `phase` required choosing what to depend on, and the answer is: nothing.** Class- and module-scoped hooks are free — `unittest` synthesizes an `_ErrorHolder` whose id names both hook and location. The four *test*-scoped hooks are not: `setUp`, the test body, `tearDown`, and cleanups all reach `addError` against the same test id. Three ways to separate them were rejected. Overriding `unittest`'s `_callSetUp`/`_callTestMethod`/`_callTearDown`/`_callCleanup` would work and is safer than it looks — signature-identical since 3.8, depended on in-tree by `IsolatedAsyncioTestCase`, no deprecation signal through 3.15-dev — but it buys a private-API dependency whose failure mode is a *silently stale* field, and buys it for a distinction the traceback already records. Overriding the public `setUp`/`tearDown` and requiring `super()` cannot work at all: nothing runs when `setUp` finishes, so the flag stays set through the entire test body and mislabels the most common phase of all; it also fights the `super().tearDown()`-last idiom, cannot see cleanups, and fails silently when an author forgets the call. Sniffing traceback frame names is the same private dependency, less reliably, without `super()` delegation. So **`phase: "test"` means "somewhere in this test's lifecycle,"** and the traceback says which part — a coarse field that is always true beats a fine-grained one that can lie. What remains private is only *names and string formats*, which degrade fail-soft: an unrecognized id yields `phase: "unknown"` with `where` and `traceback` intact.

    Two consequences fell out and are specced elsewhere. `RunResult.tests` moved to **execution order**, with display order becoming a derived view the serializers call (§4 "Test display order") — which also makes a partial `tests[]` self-explanatory, since its last entry is the last test that completed. And a **serializer** that raises cannot record itself in the object it was serializing, which is why the emergency writer lives on the adapter (§5, §3 `adapters/`).

    **The Gradescope projection was decided on evidence rather than from the docs.** `extra_data` was the first answer and is wrong: it renders in neither the student nor the instructor web UI, surfacing only in the *next* submission's `submission_metadata.json` — a crash record delivered strictly after it could have helped. The settled shape is in §3 `serializers/`: a student-facing message in top-level `output`, the traceback on stdout at `stdout_visibility: "hidden"`, and `tests[]` carrying every test that ran plus one synthetic summary entry, with **every entry forced to `visibility: "hidden"`**. That override is deliberate — an instructor gets the whole partial breakdown, and a student gets no test list rather than a screen of green checkmarks beside a zero, which is the same principle §5's no-partial-grade rule already states, extended from the score to the breakdown.

## 8. Security & isolation (student code execution)

**Capability offered, not requirement enforced.** The harness *provides* a way to run a student submission such that it can only read, write, and execute within its own submission directory — no access to test files, correct answers/`data.json`, `serverFilesCourse/`, the harness's own source, other students' work, or anything else in the container. Whether a given assignment's tests actually route execution through it is the instructor's call. This is a deliberate scoping decision, not an oversight: the harness has no way to detect that a test invoked student code by some other route (a bare `subprocess.run`, an `import`, an `exec`), so a check would be unenforceable theater. The boundary below is real when used and absent when not, and course-facing documentation must say so in exactly those terms rather than implying a guarantee the harness cannot make.

**Why a subprocess is the mechanism.** The boundary is unachievable if student code is `import`ed into the same Python process that runs the harness/tests — an in-process import gives student code the exact same OS-level permissions as the harness itself (it can open any file the harness process can open, e.g. `data.json`'s `correct_answers`, hidden test source, etc., regardless of decorator metadata). Getting the boundary at all requires a **separate process, under a separate, unprivileged OS user**, distinct from the user running the harness/orchestrator. This also happens to match how most submissions actually run: frequently the submission isn't Python at all — a program to compile and invoke — so "spawn a process and inspect what it did" is the natural primitive rather than an accommodation.

**`harness/isolation.py`** (name provisional) exposes this as the utility instructor tests call. It takes a command line plus the usual knobs (working directory, environment, stdin, timeout) and returns a result object retaining **argv, working directory, environment, exit code, timeout status, and complete stdout/stderr** — everything needed to diagnose a failure on the far side of a process boundary the debugger cannot cross, which is the whole debugging story for non-Python submissions (§3 "Local development workflow"). Failure output includes a copy-pasteable command line reproducing the invocation. **Semantics are identical whether or not the privilege drop is available**: on a developer machine with no `student` user, the same call runs the same command with the same capture, timeout, and result object, simply without the drop — so instructor test code is byte-identical locally and deployed, and only the security boundary differs.

**Design**:
- Container image defines a dedicated low-privilege user `student` at build time, distinct from the user the harness/orchestrator runs as.
- **The harness runs as root** — see "Why the harness must be root" below; this is a requirement, not a default.
- Before grading, the harness copies (not symlinks) the student's submission into a working directory `chown`'d to `student` at mode `700` — see "The working copy" below for where it lives and why it's a copy at all.
- Everything else the student shouldn't touch — test sources, `data.json`, `serverFilesCourse/`, harness code, the results output path — is unreachable by `student` even if it tries to traverse out of its directory; see "Locking down everything else."
- `isolation.py` invokes student code via a subprocess (`su`/`sudo -u student` or dropping privileges via `preexec_fn`/`setuid` before exec — not via `os.setuid()` inside a still-shared process), working directory set to the working copy.
- Results (`results.json`) are written by the harness only, after collecting output from the student subprocess — the student process itself has no write access to the results path, so it can't fabricate or tamper with its own grade.
- This applies identically across every profile, since all of them run the same harness image against untrusted submissions.

The image-level half of this — the `student` user, the ownership and permission layout — is set up unconditionally at build time regardless of what any assignment's tests do. Only the *invocation* half is opt-in. An instructor who never calls the utility gets a harness image that is still correctly partitioned; they simply aren't standing behind the partition.

**Why the harness must be root.** The working copy is owned by `student`, and **a file's owner can always `chmod` it**. So a submission can set its own files — or the working directory itself — to `000` after running, and no ownership or group arrangement survives that. Inverting ownership doesn't help: even with the harness owning the directory, any file the student process *creates* inside it is student-owned and student-chmod-able. Default ACLs (`setfacl -d -m u:harness:rwx`) look like a fix but the owner controls a file's ACL too, so `setfacl -b` removes it. Root is the only thing that reads regardless of mode, which is why the harness user is root and not a `harness` account. The narrower alternative — non-root plus `CAP_DAC_OVERRIDE`/`CAP_FOWNER` — isn't practically reachable here, since the platform runs the container and we don't control its `docker run` flags, and file capabilities on a Python interpreter are both fragile and a worse idea than root.

Two things a non-root `student` still cannot do, which is why the boundary itself is unaffected: give a file away to another user (Linux enforces `_POSIX_CHOWN_RESTRICTED`), or touch anything outside the working copy. The only thing at risk without root is the *harness's* ability to read results back — and that matters because of the incentive: a student who can't pass may prefer crashing the autograder to a zero, and "harness couldn't read the output file" lands in `gradable=false`/manual-review territory (§5). The likelier version is mundane — a submission that runs `chmod -R 700 .` or sets an odd umask locks the harness out by accident.

**The cost of root, stated plainly in course-facing docs:** instructor test code runs in-process as root. This sharpens the warning under "Why a subprocess is the mechanism" above — `import`ing student code doesn't merely dissolve the boundary, it runs student code as root.

**The working copy — why a copy at all.** Not to protect the pristine submission: on both platforms the container is ephemeral and the mount is already a per-run copy, so there is nothing to preserve. The reason is **ownership**. The boundary requires the directory to be `student`-owned and student-writable (compile output, scratch files), and without a copy that means `chown`/`chmod`ing the platform's own directory in place — which in the mandatory tier-two check (§3 "Local development workflow") is a **host bind mount**:

```bash
docker run -v ./fixtures/correct:/autograder/submission -v ./out:/autograder/results <image> /autograder/run_autograder
```

Bind mounts share inodes with the host, so an in-place `chown` rewrites the ownership of the instructor's own fixture directory to a UID that exists only inside the container — on native Linux and on WSL2 with the files under the Linux filesystem, this propagates for real, and the instructor can no longer edit their own fixture without `sudo`. That is a destructive side effect on files the harness doesn't own, produced by a command the spec makes mandatory before every deploy. Copying avoids it entirely, and costs nothing worth counting: submissions are small. A secondary, weaker benefit is robustness against a read-only mount, where an in-place `chown` would fail and take down the whole run.

**Where the working copy lives.** Deployed, a fixed absolute path outside the platform root (`/harness/work/submission`) — outside specifically, so that locking down the root (below) doesn't have to carve out an exception, and so the student process has no reason to traverse into `/grade` or `/autograder` at all. Locally the harness isn't root and `/harness` may not exist, so it goes in a subdirectory of the run's working tree — the same tree `--keep-root` pins and that is already created per run, which keeps everything a local run produces under one inspectable roof. `student_dir` therefore names different places locally and deployed; that is fine precisely because nothing hardcodes it (§4 "Filesystem paths a test may use", and the documentation callout in §3).

**The working copy is wiped and recreated at the start of every run.** Removed and recreated, not merely emptied: the previous run left it `student`-owned and possibly chmod'd to something unhelpful, and recreating re-establishes ownership and mode from scratch rather than inheriting whatever was left behind (as root, nothing the student did can block the removal). Finding it non-empty is **not an error** — deployed containers are fresh per submission on both platforms, so it can only really happen locally, where it is the normal state of every run after the first. What it prevents is the worst failure shape in the design: last run's compiled binary is still present, this submission fails to compile, and a test that runs `./a.out` and checks its output **passes**. Silent false pass, for one line of cleanup.

Two guards, since this is a recursive delete. **The path is harness-chosen and reachable by no configuration channel** — not a flag, not an environment variable, not `--keep-root` (which pins the fixture working tree, a different thing) — so the blast radius is fixed by construction. And it is sanity-checked before deletion (under the expected parent, not a symlink), which is squarely the fail-loud category. Locally, `local.py` reports the clear ("cleared N items from `<path>`") alongside everything else it reports about where things landed; deployed there is nothing to report. Silent deletion with no trace is the one variant to avoid.

**Locking down everything else.** The requirement — `student` cannot read test sources, `data.json`, `serverFilesCourse/`, harness source, or the results path — is **not** what the filesystem gives by default. Files added to an image land at `644`, world-readable, so `student` could read `correct_answers` out of `data.json` and read hidden test sources with everything otherwise appearing to work. This must be an explicit build and startup step, not an implied property.

It splits across two moments, because only part of the tree exists at build time. Harness source is installed into the image and gets `chmod -R go-rwx` there. Everything under the platform root is placed by the platform *when the container starts* — `/grade/data/data.json`, `/grade/serverFilesCourse/`, `/grade/tests/` on PrairieLearn, `/autograder/submission_metadata.json` and the mounted submission on Gradescope — so no Dockerfile can touch it. The harness handles that at startup with **one `chmod 700` on the platform root itself** (`/grade`, `/autograder`). Denying traversal at the root denies everything beneath it regardless of the modes the platform's files arrived with, touches one inode instead of recursing, and is sufficient because the working copy lives outside the root and the student process never needs to traverse in.

One side effect to document rather than fix: in the tier-two check `/grade` is a host bind mount, so the `chmod 700` propagates to the instructor's fixture directory on the host. Far milder than the `chown` case that motivated the copy — they still own it, and `700` on one's own directory is unremarkable — but it should be learned from the docs, not discovered.

**Startup sequence.** Enough ordered steps have accumulated that prose alone would get this implemented wrong. In order, before any test runs:

1. Resolve profile and adapter (§3 `__main__.py`).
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
