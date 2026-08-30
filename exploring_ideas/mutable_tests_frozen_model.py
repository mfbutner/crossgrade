"""Mutable test/submission objects inside a frozen model, plus a dumb emitter
fed by a dedicated output model.

Two findings drive the split:

1. Pyright checks `t.points = 3.0` for both field name and value type.
   It checks `replace(t, points=3.0)` for NEITHER, even on a concrete type.
   So the ergonomic form is also the safer one for the objects test authors
   write to.

2. `DataModel` must stay frozen: subclass field narrowing
   (`tests: tuple[MyTestInfo, ...]`) is rejected as
   reportIncompatibleVariableOverride on a mutable dataclass. Tuple is
   covariant, so the ELEMENTS may be mutable without breaking the narrowing.
"""

import json
from dataclasses import asdict, dataclass, field, replace
from typing import Mapping

# ---------------------------------------------------------------------------
# Written by test authors -> mutable
# ---------------------------------------------------------------------------


@dataclass(kw_only=True)
class CompletedTestInfo:
    score: float = 0.0
    weight: float = 1.0
    name: str = ""
    status: str = "unset"
    output: str = ""


@dataclass(kw_only=True)
class SubmissionInfo:
    score: float = 0.0
    gradable: bool = True
    output: str = ""


# ---------------------------------------------------------------------------
# Parsed by us, never written -> frozen
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class PlatformInput:
    raw: Mapping[str, object] = field(default_factory=lambda: {})


@dataclass(frozen=True, kw_only=True)
class GSAssignmentInfo:
    total_points: float
    id: int


@dataclass(frozen=True, kw_only=True)
class GSPlatformInput(PlatformInput):
    id: int
    assignment: GSAssignmentInfo


# ---------------------------------------------------------------------------
# The model -> frozen, so narrowing and covariance work
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class DataModel:
    submission: SubmissionInfo
    tests: tuple[CompletedTestInfo, ...]
    platform_input: PlatformInput


@dataclass(kw_only=True)
class GSCompletedTestInfo(CompletedTestInfo):
    points: float = 0.0
    max_points: float = 0.0
    visibility: str = "visible"
    extra_data: dict[str, object] = field(default_factory=lambda: {})


@dataclass(kw_only=True)
class GSSubmissionInfo(SubmissionInfo):
    score_in_points: float = 0.0
    max_points: float = 0.0
    visibility: str = "visible"


@dataclass(frozen=True, kw_only=True)
class GSDataModel(DataModel):
    submission: GSSubmissionInfo
    tests: tuple[GSCompletedTestInfo, ...]
    platform_input: GSPlatformInput


# ---------------------------------------------------------------------------
# The output model. NOT a DataModel. Field names are the results.json keys,
# so `score` here means POINTS, which is why this cannot be a DataModel
# subclass: the name would collide with our fraction-valued `score`.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class GSTestResult:
    name: str
    score: float  # points, not a fraction
    max_score: float
    status: str
    output: str
    visibility: str
    extra_data: dict[str, object]


@dataclass(frozen=True, kw_only=True)
class GSResults:
    score: float  # points, not a fraction
    output: str
    tests: tuple[GSTestResult, ...]


def to_gs_results(m: GSDataModel) -> GSResults:
    """The rename/select/remap step. Ordinary typed code, not a metadata table."""
    return GSResults(
        score=m.submission.score_in_points,
        output=m.submission.output,
        tests=tuple(
            GSTestResult(
                name=t.name,
                score=t.points,
                max_score=t.max_points,
                status=t.status,
                output=t.output,
                visibility=t.visibility,
                extra_data=t.extra_data,
            )
            for t in m.tests
        ),
    )


def emit(results: GSResults) -> bytes:
    """Dumb on purpose. It can be, because to_gs_results did the work."""
    return json.dumps(asdict(results), indent=2).encode()


# ---------------------------------------------------------------------------


def compute_points(m: GSDataModel) -> GSDataModel:
    tests = tuple(
        replace(
            t,
            max_points=t.weight * m.submission.max_points,
            points=t.score * t.weight * m.submission.max_points,
        )
        for t in m.tests
    )
    submission = replace(
        m.submission, score_in_points=m.submission.score * m.submission.max_points
    )
    return replace(m, tests=tests, submission=submission)


def wants_common(m: DataModel) -> None:
    print("common view sees", len(m.tests), "tests, score", m.submission.score)


def example() -> None:
    # what a test author writes, with full static checking on both sides:
    t = GSCompletedTestInfo(name="test_loops")
    t.score = 0.8
    t.status = "partial"

    model = GSDataModel(
        submission=GSSubmissionInfo(score=0.8, max_points=100.0),
        tests=(t,),
        platform_input=GSPlatformInput(
            id=1, assignment=GSAssignmentInfo(total_points=120.0, id=9)
        ),
    )
    wants_common(model)
    print(emit(to_gs_results(compute_points(model))).decode())


if __name__ == "__main__":
    example()
