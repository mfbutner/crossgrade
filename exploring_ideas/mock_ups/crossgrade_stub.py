"""A THROWAWAY STUB of the harness, just enough to make `gs_assignment.py` run.

This is NOT a proposed implementation. It exists so the authoring surface in
`gs_assignment.py` can be executed and poked at. Shortcuts everywhere: no
adapters, no profiles, no discovery, no error handling, Gradescope hardcoded.

Structured on the four-axis model:

  axis 1  SubmissionData[Sub]  submission-level output data     generic mixin
  axis 1b CrossgradePolicy        submission-level behavior config registered singleton
  axis 2  (plain attributes)   TestCase-level behavior config   on CrossgradeTestCase
  axis 3  GradingData[F]       per-test field vocabulary        generic mixin
  axis 4  GradescopePlatformData       platform-provided input          plain mixin

`CrossgradeTestCase` is deliberately NON-generic: it can appear in any bundle
without committing anybody's type parameter.

Uniform rule: **mixins declare types, CrossgradeTestCase supplies values.**
Neither SubmissionData nor GradingData assigns anything.
"""

from __future__ import annotations

import difflib
import json
import types
import typing
import unittest
import warnings
from dataclasses import dataclass, field as dc_field, fields as dc_fields
from typing import Any, Callable, Literal, Protocol, TypedDict

# ---------------------------------------------------------------------------
# Omit sentinel (SPEC §4 "Omitting a field")
# ---------------------------------------------------------------------------


class _Omit:
    _singleton = None

    def __new__(cls):
        if cls._singleton is None:
            cls._singleton = super().__new__(cls)
        return cls._singleton

    def __repr__(self) -> str:
        return "Omit"


Omit = _Omit()


# ===========================================================================
# AXIS 1 -- submission-level output data
# ===========================================================================

_submission_schemas: list[type] = []


@dataclass
class RequiredSubmissionFields:
    """The harness core imposes no submission fields at all."""

    def __init_subclass__(cls, register: bool = True, **kw):
        super().__init_subclass__(**kw)
        if register:
            _submission_schemas.append(cls)


@dataclass
class GradescopeRequiredFields(RequiredSubmissionFields, register=False):
    score: float | None = None


@dataclass
class GradescopeSubmissionSchema(GradescopeRequiredFields, register=False):
    execution_time: Any = Omit
    visibility: Any = Omit
    stdout_visibility: Any = Omit
    output: Any = Omit
    extra_data: Any = Omit
    leaderboard: list[dict] = dc_field(default_factory=list)


class SubmissionData[Sub: RequiredSubmissionFields = RequiredSubmissionFields]:
    """Axis 1 mixin. DECLARATION ONLY -- CrossgradeTestCase supplies the object.

    Its whole job is telling a type checker what `self.submission` is. The
    runtime object is the registered singleton, attached as a class attribute
    on CrossgradeTestCase, found by ordinary MRO lookup.
    """

    submission: Sub


# ===========================================================================
# AXIS 1b -- submission-level behavior config (never serialized)
#
# Registered singleton, deliberately NOT on CrossgradeTestCase's MRO. That's what
# makes "set it on one TestCase of several" a loud error rather than silently
# undefined.
# ===========================================================================

_policies: list[type] = []

SUBMISSION_SCOPED_CONFIG = ("grading_typo_check", "score_floor", "score_ceiling")


class CrossgradePolicy:
    grading_typo_check: Literal["warn", "error", "off"] = "warn"
    score_floor: float | None = 0.0
    score_ceiling: float | None | Literal["max_points"] = "max_points"

    def __init_subclass__(cls, register: bool = True, **kw):
        super().__init_subclass__(**kw)
        if register:
            _policies.append(cls)


def _resolve_policy() -> type[CrossgradePolicy]:
    if len(_policies) > 1:
        raise RuntimeError(
            "more than one CrossgradePolicy subclass registered: "
            + ", ".join(c.__name__ for c in _policies)
        )
    return _policies[0] if _policies else CrossgradePolicy


# ===========================================================================
# AXIS 3 -- per-test field vocabulary
# ===========================================================================

CROSSGRADE_LEVEL_FIELDS = (
    "max_points",
    "display_order",
    "hide_errors",
    "name",
    "output",
    "status",
    "score",
)


class GradingFields(TypedDict, total=False):
    """Bracket-side vocabulary the harness core ships (i.e. none)."""


class GradescopeGradingFields(GradingFields, total=False):
    tags: list[str]
    visibility: str


class Grading[F]:
    """Hybrid: harness-level fields by attribute, everything else by bracket."""

    def __init__(self, known_keys: frozenset[str], typo_mode: str):
        d = self.__dict__
        d["_extra"] = {}
        d["_known"] = known_keys
        d["_typo"] = typo_mode
        for name in CROSSGRADE_LEVEL_FIELDS:
            d[name] = None

    def __setitem__(self, key: str, value: Any) -> None:
        self._check_key(key)
        self._extra[key] = value

    def __getitem__(self, key: str) -> Any:
        self._check_key(key)
        return self._extra[key]

    def _check_key(self, key: str) -> None:
        # Freeform by design: an unrecognised key is only flagged when it looks
        # like a typo of a declared one (SPEC §4 "Runtime backstop").
        if self._typo == "off" or self._known is None or key in self._known:
            return                       # _known is None -> GradingData[Any]
        close = difflib.get_close_matches(key, sorted(self._known), n=1)
        if not close:
            return
        msg = f"unknown grading key {key!r} -- did you mean {close[0]!r}?"
        if self._typo == "error":
            raise KeyError(msg)
        warnings.warn(msg, stacklevel=3)

    def __setattr__(self, name: str, value: Any) -> None:
        if name not in CROSSGRADE_LEVEL_FIELDS:
            raise AttributeError(
                f"{name!r} is not a harness-level field; use self.grading[{name!r}]"
            )
        self.__dict__[name] = value


class GradingData[F: GradingFields = GradingFields]:
    """Axis 3 mixin. DECLARATION ONLY -- CrossgradeTestCase.setUp builds the object.

    `self.grading` is rebuilt fresh for every test and seeded from that test
    method's decorators, so there is nothing for this mixin to assign; it exists
    purely to carry F.

    The DEFAULT is what makes a bare `GradingData` in a base list mean the empty
    vocabulary rather than Any -- so naming the mixin without parameterizing it
    behaves exactly like omitting it, and every bracket key is flagged. Needs
    PEP 696, i.e. Python 3.13+; the harness floor is 3.14.
    """

    grading: Grading[F]


class FieldDecorator[V](Protocol):
    """A decorator factory bound to one field, accepting that field's value type.

    field() cannot derive V -- the type system has no TypedDict key-indexing
    operator -- so the DECLARATION SITE annotates with this. Omitting the
    annotation degrades to Any, which is accepted.
    """

    def __call__[M](self, value: V, /) -> Callable[[M], M]: ...


def field(name: str, schema: type | None = None):
    """The one decorator factory (SPEC 4 `field(name, schema=None)`).

    `schema` is the GradingFields extension `name` must be a declared key of,
    checked HERE, at import, so a decorator can never name a key its TypedDict
    lacks. Omitted -> no check, which keeps the freeform bracket side usable.
    """
    if schema is not None:
        known = schema.__required_keys__ | schema.__optional_keys__
        if name not in known:
            raise TypeError(
                f"field({name!r}, {schema.__name__}): {schema.__name__} declares "
                f"no key {name!r}. Known keys: {sorted(known)}"
            )

    def decorator(value):
        def wrap(method):
            seeded = method.__dict__.setdefault("_crossgrade_seeded", {})
            seeded[name] = value
            return method

        return wrap

    return decorator


# Harness-level: core fields, dot side of self.grading.
max_points = field("max_points")
display_order = field("display_order")
hide_errors = field("hide_errors")
name = field("name")
output = field("output")
status = field("status")

# Gradescope-level: bracket side, but otherwise identical treatment. Every
# profile-shipped field gets a decorator AND a declared key -- being
# profile-specific decides where a field is declared, not how good the
# ergonomics are. In the real harness these live in serializers/gradescope.py
# next to GradescopeGradingFields; here everything is one file.
tags: FieldDecorator[list[str]] = field("tags", GradescopeGradingFields)
visibility: FieldDecorator[str] = field("visibility", GradescopeGradingFields)


# ===========================================================================
# AXIS 4 -- platform-provided input data
#
# Non-generic: each platform's payload is a fixed TypedDict, so there is no
# type parameter to carry and this composes with anything.
# ===========================================================================


class GradescopeSubmissionHistory(TypedDict, total=False):
    previous_submissions: list[dict]


class GradescopePlatformData:
    submission_history: GradescopeSubmissionHistory = {}


class PrairieLearnData(TypedDict, total=False):
    params: dict
    correct_answers: dict
    submitted_answers: dict


class PrairieLearnInput:
    data: PrairieLearnData = {}
    # server_files_course_dir: Path  -- omitted from the stub


# ===========================================================================
# AXIS 2 -- TestCase-level behavior config, plus the runtime plumbing
# ===========================================================================

_class_counter = 0


class CrossgradeTestCase(unittest.TestCase):
    """NON-generic on purpose. Every type parameter lives on a mixin, so this
    class can appear in any bundle without fixing anything."""

    # axis 2: plain class attribute, inheritance is exactly right here.
    # None means "not set" and must stay distinguishable from 0.0.
    class_display_order: float | None = None

    submission: Any = None
    test_results: list = []

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        global _class_counter

        # Misplacement check: submission-scoped config does not belong here.
        for opt in SUBMISSION_SCOPED_CONFIG:
            if opt in cls.__dict__:
                raise TypeError(
                    f"{cls.__name__} sets {opt!r}, which is submission-scoped. "
                    f"Declare it on your CrossgradePolicy subclass instead -- "
                    f"setting it on one TestCase of several has no defined meaning."
                )

        _class_counter += 1
        cls._class_index = _class_counter
        cls.test_results = []

        methods = [
            (v.__code__.co_firstlineno, k)
            for k, v in vars(cls).items()
            if k.startswith("test") and callable(v)
        ]
        cls._definition_index = {
            k: i for i, (_, k) in enumerate(sorted(methods), start=1)
        }

    def setUp(self):
        policy = _resolve_policy()
        self.grading = Grading(_known_bracket_keys(type(self)), policy.grading_typo_check)
        method = getattr(type(self), self._testMethodName)
        idx = type(self)._definition_index.get(self._testMethodName, 1)
        self.grading.display_order = float(idx)
        for key, value in getattr(method, "_crossgrade_seeded", {}).items():
            if key in CROSSGRADE_LEVEL_FIELDS:
                setattr(self.grading, key, value)
            else:
                self.grading[key] = value


def _known_bracket_keys(cls: type) -> frozenset[str] | None:
    """Resolve F by walking the MRO. Three outcomes, per SPEC 4 "Four ways to
    spell a class's vocabulary":

      concrete TypedDict  -> check against its keys
      absent / bare       -> the type parameter's declared DEFAULT (not a
                             hardcoded GradingFields -- one source of truth)
      Any                 -> None, meaning the course opted out; the runtime
                             backstop is DISABLED, it does not fall back
    """
    default = GradingData.__type_params__[0].__default__
    for klass in cls.__mro__:
        try:
            bases = types.get_original_bases(klass)
        except TypeError:
            continue
        for base in bases:
            if base is GradingData:                       # bare mention
                return _keys_of(default)
            if typing.get_origin(base) is GradingData:
                (f,) = typing.get_args(base)
                return None if f is Any else _keys_of(f)  # explicit opt-out
    return _keys_of(default)                              # omitted entirely


def _keys_of(td: type) -> frozenset[str]:
    return frozenset(td.__required_keys__) | frozenset(td.__optional_keys__)


# ===========================================================================
# Profile convenience bundle
# ===========================================================================


class GradescopeTestCase(
    GradescopePlatformData,
    SubmissionData[GradescopeSubmissionSchema],
    GradingData[GradescopeGradingFields],
    CrossgradeTestCase,
):
    """Zero-ceremony base for a course customising NOTHING.

    Fixes all three type-carrying axes, so it is terminal in all of them --
    see README "The bundle trilemma".
    """


# ===========================================================================
# collector + Gradescope serializer
# ===========================================================================


def _class_sort_key(cls: type) -> tuple:
    value = cls.class_display_order
    if value is None:
        return (1, 0.0, cls._class_index)
    return (0, float(value), cls._class_index)


@dataclass
class TestCaseResult:
    cls: type
    method: str
    status: str
    grading: Grading
    auto_output: str


class _Collector(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.records: list[TestCaseResult] = []
        self._status = {}
        self._auto = {}

    def addSuccess(self, test):
        self._status[test] = "passed"
        self._auto[test] = "Test passed."

    def addFailure(self, test, err):
        self._status[test] = "failed"
        self._auto[test] = f"{err[0].__name__}: {err[1]}"

    def addError(self, test, err):
        self._status[test] = "failed"
        self._auto[test] = f"{err[0].__name__}: {err[1]}"

    def stopTest(self, test):
        super().stopTest(test)
        rec = TestCaseResult(
            cls=type(test),
            method=test._testMethodName,
            status=self._status.get(test, "failed"),
            grading=test.grading,
            auto_output=self._auto.get(test, ""),
        )
        self.records.append(rec)
        type(test).test_results.append(rec)


def _resolved_score(rec: TestCaseResult) -> float:
    if rec.grading.score is not None:
        return float(rec.grading.score)
    mp = rec.grading.max_points or 0.0
    return float(mp) if rec.status == "passed" else 0.0


def _clamp(value: float, floor, ceiling) -> float:
    if floor is not None:
        value = max(value, floor)
    if ceiling is not None:
        value = min(value, ceiling)
    return value


FAKE_SUBMISSION_HISTORY: GradescopeSubmissionHistory = {
    "previous_submissions": [
        {"submission_time": "2026-07-20T10:00:00Z", "score": 12.0, "autograder_error": False},
        {"submission_time": "2026-07-21T11:30:00Z", "score": 18.0, "autograder_error": False},
        {"submission_time": "2026-07-22T09:15:00Z", "score": 0.0, "autograder_error": True},
    ]
}


def run(verbose: bool = True) -> dict:
    policy = _resolve_policy()

    if len(_submission_schemas) > 1:
        raise RuntimeError("more than one submission schema registered")
    schema = _submission_schemas[0] if _submission_schemas else RequiredSubmissionFields
    CrossgradeTestCase.submission = schema()

    # axis 4: the adapter would parse this from the platform's file
    GradescopePlatformData.submission_history = FAKE_SUBMISSION_HISTORY

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for cls in _ordered_test_classes():
        suite.addTests(loader.loadTestsFromTestCase(cls))

    collector = _Collector()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        suite.run(collector)

    records = sorted(
        collector.records,
        key=lambda r: (
            _class_sort_key(r.cls),
            r.grading.display_order,
            r.cls._definition_index.get(r.method, 0),
        ),
    )

    total_score = sum(_resolved_score(r) for r in records)
    max_points_total = sum(float(r.grading.max_points or 0.0) for r in records)

    ceiling = policy.score_ceiling
    if ceiling == "max_points":
        ceiling = max_points_total

    submission = CrossgradeTestCase.submission
    score = submission.score
    if score is None:
        score = total_score
    score = _clamp(float(score), policy.score_floor, ceiling)

    payload: dict[str, Any] = {"score": score, "tests": []}
    for f in dc_fields(submission):
        if f.name == "score":
            continue
        value = getattr(submission, f.name)
        if value is Omit or value == []:
            continue
        payload[f.name] = value

    for r in records:
        entry: dict[str, Any] = {
            "name": r.grading.name or r.method,
            "score": _resolved_score(r),
            "max_score": float(r.grading.max_points or 0.0),
        }
        if r.status == "failed" and r.grading.hide_errors:
            entry["output"] = r.grading.hide_errors
        else:
            entry["output"] = r.grading.output or r.auto_output
        if r.grading.status is not None:
            entry["status"] = r.grading.status
        entry.update(r.grading._extra)
        payload["tests"].append(entry)

    if verbose:
        if caught:
            print("--- runtime typo backstop ---")
            for w in caught:
                print(f"  {w.category.__name__}: {w.message}")
            print()
        print("--- results.json (Gradescope) ---")
        print(json.dumps(payload, indent=2))
        print()
        print(f"total_score={total_score}  max_points_total={max_points_total}  "
              f"floor={policy.score_floor}  ceiling={ceiling}  -> score={score}")
    return payload


def _ordered_test_classes() -> list[type]:
    seen = []

    def walk(c):
        for sub in c.__subclasses__():
            if getattr(sub, "_definition_index", None) and any(
                k.startswith("test") for k in vars(sub)
            ):
                seen.append(sub)
            walk(sub)

    walk(CrossgradeTestCase)
    return sorted(seen, key=_class_sort_key)


def describe_axes(*classes: type) -> None:
    """Which axes each class actually picked up, and with what argument."""
    print(f"{'class':<22}{'Sub (axis 1)':<26}{'F (axis 3)':<26}{'platform (axis 4)'}")
    for cls in classes:
        got = {"SubmissionData": "-", "GradingData": "-", "platform": "-"}
        for klass in cls.__mro__:
            try:
                bases = types.get_original_bases(klass)
            except TypeError:
                continue
            for base in bases:
                origin = typing.get_origin(base)
                if origin is SubmissionData and got["SubmissionData"] == "-":
                    got["SubmissionData"] = typing.get_args(base)[0].__name__
                elif origin is GradingData and got["GradingData"] == "-":
                    got["GradingData"] = typing.get_args(base)[0].__name__
            if klass in (GradescopePlatformData, PrairieLearnInput) and got["platform"] == "-":
                got["platform"] = klass.__name__
        print(f"{cls.__name__:<22}{got['SubmissionData']:<26}"
              f"{got['GradingData']:<26}{got['platform']}")
