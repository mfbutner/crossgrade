"""mutable_dataclass_narrowing.py, with every type parameter removed.

The premise that forces the generics is half right. Narrowing IS blocked by
mutability, but by the mutability of the class that DECLARES the field, not
of the field's type. `submission: Submission` is only invariant because
`DataModel` itself is a mutable dataclass. Freeze `DataModel` and the field
becomes read-only, so narrowing it in a subclass is sound and pyright allows
it -- while `Submission`, `CompletedTestInfo` and `PlatformInput` stay mutable
for test authors to assign to.

`tests` works for a second reason on top: tuple is covariant, so
`tuple[MyGSCompletedTestInfo, ...]` is a subtype of `tuple[CompletedTestInfo, ...]`
regardless of whether the element class is frozen.

Measured with pyright 1.1.411 strict on 3.14:
    this file (DataModel frozen)                        0 errors
    the same file with frozen=True dropped from
    the four model classes                             16 reportIncompatibleVariableOverride

Five levels of hierarchy, three diamonds, no type parameters on any model,
and MyGSDataModel survives the whole chain: after course_chain() the checker
still sees out.tests[0].tags, out.submission.visibility and
out.platform_input.assignment.total_points.
"""

import abc
from dataclasses import dataclass, replace

# ---- info objects: MUTABLE (test authors assign to them) -------------------


@dataclass(kw_only=True)
class Submission:
    score: float
    gradable: bool


@dataclass(kw_only=True)
class CompletedTestInfo:
    score: float
    weight: float
    section: str
    status: str


@dataclass(kw_only=True)
class PlatformInput: ...


# ---- the model: FROZEN. This is the ONLY thing narrowing requires. --------


@dataclass(frozen=True, kw_only=True)
class DataModel:
    submission: Submission
    tests: tuple[CompletedTestInfo, ...]
    platform_input: PlatformInput


# ---- points layer ---------------------------------------------------------


@dataclass(kw_only=True)
class SubmissionWithPoints(Submission):
    max_points: float
    points: float


@dataclass(kw_only=True)
class CompletedTestInfoWithPoints(CompletedTestInfo):
    points: float


@dataclass(frozen=True, kw_only=True)
class DataModelWithPoints(DataModel):
    submission: SubmissionWithPoints
    tests: tuple[CompletedTestInfoWithPoints, ...]


# ---- Gradescope -----------------------------------------------------------


@dataclass(kw_only=True)
class GSSubmission(SubmissionWithPoints):
    visibility: str = "visible"


@dataclass(kw_only=True)
class GSAssignmentInfo:
    total_points: float
    group_size: int
    group_submission: bool
    id: int


@dataclass(kw_only=True)
class GSPlatformInput(PlatformInput):
    id: int
    assignment: GSAssignmentInfo


@dataclass(kw_only=True)
class GSCompletedTestInfo(CompletedTestInfoWithPoints):
    visibility: str = "visible"


@dataclass(frozen=True, kw_only=True)
class GSDataModel(DataModelWithPoints):
    submission: GSSubmission
    tests: tuple[GSCompletedTestInfo, ...]
    platform_input: GSPlatformInput


# ---- common to all platforms the course runs on ---------------------------


@dataclass(kw_only=True)
class UserInfo:
    name: str
    id: int
    email: str


@dataclass(kw_only=True)
class CommonPlatformInput(PlatformInput):
    submitters: tuple[UserInfo, ...]


@dataclass(kw_only=True)
class CommonSubmission(SubmissionWithPoints):
    output: str


@dataclass(kw_only=True)
class CommonCompletedTestInfo(CompletedTestInfoWithPoints):
    comments: str


@dataclass(frozen=True, kw_only=True)
class CommonDataModel(DataModelWithPoints):
    submission: CommonSubmission
    tests: tuple[CommonCompletedTestInfo, ...]
    platform_input: CommonPlatformInput


# ---- common to several but not all ---------------------------------------


@dataclass(kw_only=True)
class CommonToMultipleSubmission(CommonSubmission):
    due_date: str


@dataclass(kw_only=True)
class CommonToMultipleCompletedTestInfo(CommonCompletedTestInfo):
    tags: list[str]


@dataclass(frozen=True, kw_only=True)
class CommonToMultipleDataModel(CommonDataModel):
    submission: CommonToMultipleSubmission
    tests: tuple[CommonToMultipleCompletedTestInfo, ...]


# ---- the course's Gradescope model: a real diamond ------------------------


@dataclass(kw_only=True)
class MyGSSubmission(CommonToMultipleSubmission, GSSubmission): ...


@dataclass(kw_only=True)
class MyGSCompletedTestInfo(CommonToMultipleCompletedTestInfo, GSCompletedTestInfo): ...


@dataclass(kw_only=True)
class MyGSPlatformInput(CommonPlatformInput, GSPlatformInput): ...


@dataclass(frozen=True, kw_only=True)
class MyGSDataModel(CommonToMultipleDataModel, GSDataModel):
    submission: MyGSSubmission
    tests: tuple[MyGSCompletedTestInfo, ...]
    platform_input: MyGSPlatformInput


# ---- projections: ONE type parameter --------------------------------------


class Projection[InT: DataModel, OutT: DataModel](abc.ABC):
    @abc.abstractmethod
    def __call__(self, data_model: InT) -> OutT: ...

    def __or__[NextT: DataModel](
        self, nxt: "Projection[OutT, NextT]"
    ) -> "CompoundProjection[InT, OutT, NextT]":
        return CompoundProjection(self, nxt)


class CompoundProjection[InT: DataModel, MidT: DataModel, OutT: DataModel](
    Projection[InT, OutT]
):
    def __init__(self, first: Projection[InT, MidT], second: Projection[MidT, OutT]):
        self.first = first
        self.second = second

    def __call__(self, data_model: InT) -> OutT:
        return self.second(self.first(data_model))


class clamp[T: DataModel](Projection[T, T]):
    def __init__(self, floor: float, ceiling: float) -> None:
        self.floor = floor
        self.ceiling = ceiling

    def __call__(self, m: T) -> T:
        score = min(max(m.submission.score, self.floor), self.ceiling)
        return replace(m, submission=replace(m.submission, score=score))


class ComputeScore[T: DataModel](Projection[T, T]):
    def __call__(self, m: T) -> T:
        score = sum(t.score * t.weight for t in m.tests)
        return replace(m, submission=replace(m.submission, score=score))


class ComputePoints[T: DataModelWithPoints](Projection[T, T]):
    def __call__(self, m: T) -> T:
        tests = tuple(
            replace(t, points=t.score * t.weight * m.submission.max_points)
            for t in m.tests
        )
        sub = replace(m.submission, points=m.submission.score * m.submission.max_points)
        return replace(m, tests=tests, submission=sub)


def course_chain[T: DataModelWithPoints](m: T, floor: float, ceiling: float) -> T:
    chain: Projection[T, T] = (
        ComputeScore[T]() | clamp[T](floor, ceiling) | ComputePoints[T]()
    )
    return chain(m)


def wants_common(m: CommonDataModel) -> None:
    print("common view:", m.submission.output, len(m.tests))


def example() -> None:
    model = MyGSDataModel(
        submission=MyGSSubmission(
            score=0.0,
            gradable=True,
            points=0.0,
            max_points=100.0,
            due_date="3/3/03",
            output="hi",
        ),
        tests=(
            MyGSCompletedTestInfo(
                score=1.0,
                weight=0.25,
                section="MAIN",
                status="passed",
                points=0,
                comments="Nice Job!",
                tags=["simple"],
            ),
            MyGSCompletedTestInfo(
                score=0.8,
                weight=0.5,
                section="MAIN",
                status="partial",
                points=0,
                comments="Getting There",
                tags=["medium"],
            ),
        ),
        platform_input=MyGSPlatformInput(
            submitters=(UserInfo(name="Mike", id=1, email="me@x.com"),),
            id=123,
            assignment=GSAssignmentInfo(
                total_points=250, group_size=2, group_submission=True, id=987
            ),
        ),
    )
    wants_common(model)
    out = course_chain(model, 0.0, 0.5)
    _ = out
    _ = out.tests[0].tags
    _ = out.submission.visibility
    _ = out.platform_input.assignment.total_points
    print(out.submission.points, [t.points for t in out.tests])


if __name__ == "__main__":
    example()
