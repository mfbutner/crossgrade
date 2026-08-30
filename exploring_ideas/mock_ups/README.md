# Mockup: config/attribute setup for a Gradescope submission

```bash
python3.14 exploring_ideas/mock_ups/gs_assignment.py
```

Python 3.14+ is required — the mixins use PEP 696 type-parameter defaults.

**[`gs_assignment.py`](gs_assignment.py)** is the mockup — the file a course author writes. That's the thing to judge.

**[`crossgrade_stub.py`](crossgrade_stub.py)** is throwaway scaffolding that makes it run. Not a proposed implementation; Gradescope is hardcoded, there are no adapters or profiles, and discovery is faked.

## The four axes

| Axis | What | Mechanism | In the mockup |
|---|---|---|---|
| **1** | submission-level output data | `SubmissionData[Sub]` — generic mixin + registered singleton | `HW3Submission` |
| **1b** | run-scoped behavior config | `CrossgradePolicy` — registered singleton, *not* a TestCase base | `HW3Policy` |
| **2** | TestCase-level behavior config | plain class attribute, inheritance | `class_display_order` |
| **3** | per-test field vocabulary | `GradingData[F]` — generic mixin | `ArithmeticFields`, `StringFields` |
| **4** | platform-provided input | plain non-generic mixin | `GradescopePlatformData` |

**`CrossgradeTestCase` is non-generic.** Every type parameter lives on a mixin, so it can appear in any bundle without committing anybody's parameter. This is the change that makes the rest work.

**Uniform rule: mixins declare types, `CrossgradeTestCase` supplies values.** Neither `SubmissionData` nor `GradingData` assigns anything — `self.submission` is the registered singleton attached as a class attribute, `self.grading` is rebuilt per test in `setUp` and seeded from that method's decorators. This is why axis 3 needs *only* a type and axis 1 needs a type plus an object.

## What this version demonstrates that the last one couldn't

Two TestCases with **genuinely different per-test vocabularies**, sharing one submission schema and one platform mixin through a single course bundle:

```python
class HW3TestCase(GradescopePlatformData, SubmissionData[HW3Submission], CrossgradeTestCase):
    """fixes axes 1 and 4; leaves axis 3 open on purpose"""

class TestArithmetic(HW3TestCase, GradingData[ArithmeticFields]):  ...
class TestStrings(HW3TestCase, GradingData[StringFields]):         ...
```

Running the file prints the resolved axes:

```
class                 Sub (axis 1)              F (axis 3)                platform (axis 4)
TestArithmetic        HW3Submission             ArithmeticFields          GradescopePlatformData
TestStrings           HW3Submission             StringFields              GradescopePlatformData
TestSimple            GradescopeSubmissionSchema GradescopeGradingFields  GradescopePlatformData
```

Under the previous structure this was impossible: fixing the submission schema fixed the grading vocabulary too, and reaching for `GradescopeTestCase` to get `submission_history` fixed both. `test_word_frequency` uses `self.submission_history` to count prior attempts — available because the *bundle* mixes in `GradescopePlatformData`, with no commitment to Gradescope's schemas.

## A bundle is terminal only in the axes it fixes

This is the refinement to "once a bundle is created, it ceases being extendable." `HW3TestCase` fixes axes 1 and 4 and stays extensible in axis 3. The rule: **a bundle may fix any axis except the ones its users need to vary.**

### Terminality is accepted; the rule is *when* to fix an axis — settled

A bundle that fixes an axis is terminal in it, permanently. No arrangement of mixins escapes that, and PEP 696 defaults don't either: a concrete default *closes* the extension path that `Any` leaves open. So the design question isn't how to escape terminality but when to spend it:

| Bundle does | Result |
|---|---|
| omits `GradingData` | the user supplies it — no commitment, nothing lost |
| inherits bare `GradingData` | resolves to the empty `GradingFields` **via the type-parameter default** — terminal, and terminal at nothing |
| inherits `GradingData[Any]` | explicitly open, no checking anywhere — a course's choice to make, not a bundle's |
| inherits `GradingData[GradescopeGradingFields]` | checked, terminal — worth it when the profile has real fields |

**The rule: a bundle fixes an axis only where it has something meaningful to put there.** Fixing to an empty default is the one strictly-bad case — full commitment, zero benefit, and with a `TypedDict` worse than zero, since an empty `total=False` vocabulary makes every bracket key a type error.

Note the second row changed once `GradingData` gained a PEP 696 default. Bare used to mean `Any`, which was the sneaky way to stay extendable; now it means the empty vocabulary, so **omitting is the only way for a bundle to leave the axis open**. That's the intended reading — a bundle staying open should say so by absence, not by a spelling that happened to infer `Any`.

That decided both profile bundles in SPEC.md (§7 item 14): `GradescopeTestCase` now fixes `GradescopeGradingFields` (it had fixed the empty `GradingFields` — a permanent commitment to buy nothing, which also made `self.grading["tags"]` a type error on Gradescope's own base), and `PrairieLearnTestCase` omits axis 3 entirely, since PL ships no bracket-side fields yet.

## Six things to poke at

Numbered comment blocks at the bottom of `gs_assignment.py`: axis independence, bundle terminality, the misplacement error, the typo backstop, the three spellings of axis 3, the declaration-site name check, the clamp, and ordering.

### The runtime typo backstop is weaker than it looks

Verified against the stub — it catches typos by edit distance, not wrong-vocabulary use, so cross-vocabulary mistakes are caught only by coincidence:

```
"similarity"     against ArithmeticFields  -> WARNED (resembles "visibility")
"partial_reason" against StringFields      -> silent
"parital_reason" against ArithmeticFields  -> WARNED (a real typo)
```

So **a type checker is what actually enforces the axis split**; the runtime check is a partial fallback for when none is running. The first line is also live evidence for §4's choice of `"warn"` over `"error"` as the default: `similarity` is a perfectly legitimate key, flagged only for resembling an inherited one.

The static and runtime layers deliberately disagree about undeclared keys, and that's settled now: a `TypedDict` never reaches runtime, so `self.grading["debug_snapshot"] = {...}` is a type-checker error and an ordinary assignment. Enforcing the declared vocabulary at runtime was considered and rejected — it would delete the ad-hoc-data capability to buy strictness a type checker already provides. §4 "Four ways to spell a class's vocabulary".

## Profile fields get decorators, same as core fields

`tags` and `visibility` are Gradescope-specific, so they're declared on `GradescopeGradingFields` rather than the core — but that decides *where they're declared*, not how good the ergonomics are. Both get `field()`-produced decorators too:

```python
@max_points(5)
@tags(["arithmetic", "easy"])       # static value, known when written
@visibility("after_due_date")
def test_addition(self): ...

def test_division(self):
    self.grading["tags"] = ["arithmetic", "hard"]   # dynamic, last write wins
```

Note what `field()` did *not* need: any profile-awareness. It routes to bracket assignment because these are bracket-side keys, which is its existing job. The cost is that every shipped field now exists twice — a `TypedDict` key and a `field()` instance — and they can drift in both directions.

## The one thing still open

**Should `score_floor`/`score_ceiling` exist below run level?** Now §6 item 6. `test_no_banned_imports` sets `self.grading.score = -2` — the canonical pattern from §7 item 12 — and a per-test floor inheriting the run default of `0.0` would silently zero it. So any finer tier has to *compose* (clamp each test, sum, clamp the total) rather than cascade, which is a different model from every other multi-level setting here. Deferred, not rejected.

## Names that are provisional

`class_display_order`, and the course bundle's name (`HW3TestCase`). `AssignmentSchema` is deliberately gone — it held no schema.

## Settled and already in SPEC.md

- **The four axes**, non-generic `CrossgradeTestCase`, the mixins-declare-types rule, accepted terminality, and the fix-an-axis-only-if-meaningful rule. §4 "The four axes of a `TestCase`, and what a bundle may fix"; §7 item 14 (which closed the old §6 item 7).
- **`class_display_order`**: class grouping absolute, set classes lead ascending, unset follow, ties and the unset bucket stable-but-unspecified. §4 "Test display order".
- **Axis 1b — `CrossgradePolicy`** as a standalone registered singleton, holding `grading_typo_check` / `score_floor` / `score_ceiling`; misplacing one on a `TestCase` is an import-time error; `AssignmentSchema` deleted. §4 "Run-scoped behavior config"; §7 item 15 (closed the old §6 items 2 and 3).
- **Profile-shipped fields get decorators**, `tags`/`visibility` reinstated as full fields. §4 "Profile-shipped fields get decorators too"; §7 item 10.
- **Profiles export their pieces individually**, not only the assembled bundle. §3 `serializers/`; §4 "The four axes".

- **PEP 696 defaults on both generic mixins**, so a bare `GradingData` means the empty vocabulary rather than `Any`; `GradingData[Any]` is a respected opt-out that disables the runtime backstop too. **Python 3.14+** is now a stated requirement. §3 "Python version"; §4 "Four ways to spell a class's vocabulary".
- **`field(name, schema)`** validates a decorator's key at import; `FieldDecorator[V]` supplies the value type by hand, degrading to `Any` if omitted. §4 "Keeping the two representations honest".

The **axis-completeness check** was considered and dropped — the type-parameter default makes it redundant, and the case it would have caught by accident (omitting a mixin) is a legitimate choice.
