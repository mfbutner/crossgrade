"""Bounding a transform on the CAPABILITY it needs, not the platform it came from.

`ComputePoints[T: GSDataModel]` is too narrow: nothing in it is about
Gradescope, only about "this model scores in points". Bounding on a nominal
`PointsModel` makes it serve every such platform and still preserves a
course's own subclass through the call.

Two routes that do NOT work, both measured:

- A Protocol bound. `Projection[InT: DataModel, OutT: DataModel]` already
  bounds on a nominal class, and pyright rejects
  `class PointsProto(DataModel, Protocol)` with "Protocol class cannot derive
  from non-Protocol class". Satisfying both at once needs an intersection
  type, which Python does not have (SPEC:245).

- A tuple bound, `T: (DataModel, PointsProto)`. This is not two bounds, it is
  CONSTRAINTS: T must be exactly one of them. Passing a subclass silently
  solves T as the base and collapses the concrete type. It type-checks, which
  is what makes it dangerous.

Known soft spot: `replace(t, ...)` inside the transform is typed as returning
the bound's element type, not T's. Pyright does not validate replace() at all,
so it passes, and the runtime class is correct. Nothing is checking it.
"""

from dataclasses import dataclass, replace

# ---- common to all platforms ----
@dataclass(kw_only=True)
class CompletedTestInfo:
    score: float = 0.0          # always a fraction, on every model
    weight: float = 1.0

@dataclass(kw_only=True)
class SubmissionInfo:
    score: float = 0.0          # always a fraction

@dataclass(frozen=True, kw_only=True)
class DataModel:
    submission: SubmissionInfo
    tests: tuple[CompletedTestInfo, ...]

# ---- common to platforms that grade in points (GS, and others later) ----
@dataclass(kw_only=True)
class PointsTestInfo(CompletedTestInfo):
    points: float = 0.0
    max_points: float = 0.0

@dataclass(kw_only=True)
class PointsSubmissionInfo(SubmissionInfo):
    score_in_points: float = 0.0
    max_points: float = 0.0

@dataclass(frozen=True, kw_only=True)
class PointsModel(DataModel):
    submission: PointsSubmissionInfo
    tests: tuple[PointsTestInfo, ...]

# ---- the transform, bounded on the CAPABILITY, not the platform ----
class ComputePoints[T: PointsModel]:
    def __call__(self, m: T) -> T:
        tests = tuple(
            replace(t, max_points=t.weight * m.submission.max_points,
                       points=t.score * t.weight * m.submission.max_points)
            for t in m.tests
        )
        submission = replace(
            m.submission,
            score_in_points=m.submission.score * m.submission.max_points,
        )
        return replace(m, tests=tests, submission=submission)

# ---- two platforms, plus a course extension of one ----
@dataclass(kw_only=True)
class GSTestInfo(PointsTestInfo):
    visibility: str = "visible"

@dataclass(frozen=True, kw_only=True)
class GSDataModel(PointsModel):
    tests: tuple[GSTestInfo, ...]

@dataclass(frozen=True, kw_only=True)
class OtherPointsModel(PointsModel): ...

@dataclass(kw_only=True)
class RubricExtras:
    rubric_tag: str = ""

@dataclass(kw_only=True)
class MyTestInfo(GSTestInfo, RubricExtras): ...

@dataclass(frozen=True, kw_only=True)
class MyDataModel(GSDataModel):
    tests: tuple[MyTestInfo, ...]

cp = ComputePoints[MyDataModel]()
def go(m: MyDataModel) -> None:
    out = cp(m)
    reveal_type(out)
    reveal_type(out.tests[0].rubric_tag)
    reveal_type(out.tests[0].visibility)

# and it works unchanged on the other platform
def go2(m: OtherPointsModel) -> None:
    reveal_type(ComputePoints[OtherPointsModel]()(m))
