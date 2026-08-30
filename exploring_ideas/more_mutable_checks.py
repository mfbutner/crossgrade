import abc
from dataclasses import dataclass, replace
from typing import Any

# ---- Our Base Classes ----


class DataModel(abc.ABC):
    @property
    @abc.abstractmethod
    def submission(self) -> "Submission": ...

    @submission.setter
    @abc.abstractmethod
    def submission(self, new_value: "Submission") -> None: ...

    @property
    @abc.abstractmethod
    def tests(self) -> "tuple[CompletedTestInfo, ...]": ...

    @tests.setter
    @abc.abstractmethod
    def tests(self, new_value: "tuple[CompletedTestInfo, ...]") -> None: ...

    @property
    @abc.abstractmethod
    def platform_input(self) -> "PlatformInput": ...

    @platform_input.setter
    @abc.abstractmethod
    def platform_input(self, new_value: "PlatformInput") -> None: ...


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


# assume no platform input by default
@dataclass(kw_only=True)
class PlatformInput: ...


# Helper Classes For Handling Points


@dataclass(kw_only=True)
class SubmissionWithPoints(Submission):
    max_points: float
    points: float


@dataclass(kw_only=True)
class CompletedTestInfoWithPoints(CompletedTestInfo):
    points: float


@dataclass(kw_only=True)
class DataModelWithPoints(DataModel):
    submission_: SubmissionWithPoints
    tests_: tuple[CompletedTestInfoWithPoints, ...]
    platform_input_: PlatformInput

    @property
    def submission(self) -> Submission:
        return self.submission_

    @submission.setter
    def submission(self, new_value: Submission) -> None:
        self.submission_ = new_value

    @property
    def tests(self) -> tuple[CompletedTestInfo, ...]:
        raise NotImplementedError

    @tests.setter
    def tests(self, new_value: tuple[CompletedTestInfo, ...]) -> None:
        raise NotImplementedError

    @property
    def platform_input(self) -> PlatformInput:
        raise NotImplementedError

    @platform_input.setter
    def platform_input(self, new_value: PlatformInput) -> None:
        raise NotImplementedError


a = DataModelWithPoints(
    submission=SubmissionWithPoints(
        score=0, gradable=False, max_points=1000, points=10
    ),
    tests=(),
    platform_input=PlatformInput(),
)


# ---- Gradescope ----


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


@dataclass(kw_only=True)
class GSDataModel(DataModel):
    submission: GSSubmission
    tests: tuple[GSCompletedTestInfo, ...]
    platform_input: GSPlatformInput


# --- Common To All Platforms User Plans To Run On ---


@dataclass(kw_only=True)
class CommonPlatformInput(PlatformInput):
    submitters: "tuple[UserInfo, ...]"


@dataclass(kw_only=True)
class UserInfo:
    name: str
    id: int
    email: str


@dataclass(kw_only=True)
class CommonSubmission(SubmissionWithPoints):
    output: str


@dataclass(kw_only=True)
class CommonCompletedTestInfo(CompletedTestInfoWithPoints):
    comments: str


@dataclass(kw_only=True)
class CommonDataModel(DataModelWithPoints):
    submission: CommonSubmission
    tests: tuple[CommonCompletedTestInfo, ...]
    platform_input: CommonPlatformInput


# ---- Common To Multiple But Not All Platforms ----


@dataclass(kw_only=True)
class CommonToMultipleSubmission(CommonSubmission):
    due_date: str


@dataclass(kw_only=True)
class CommonToMultipleCompletedTestInfo(CommonCompletedTestInfo):
    tags: list[str]


@dataclass(kw_only=True)
class CommonToMutipleDataModel(CommonDataModel):
    submission: CommonToMultipleSubmission
    tests: tuple[CommonToMultipleCompletedTestInfo, ...]


# My GradeScope Specific Platform
@dataclass(kw_only=True)
class MyGSSubmission(CommonToMultipleSubmission, GSSubmission): ...


@dataclass(kw_only=True)
class MyGSCompletedTestInfo(CommonToMultipleCompletedTestInfo, GSCompletedTestInfo): ...


@dataclass(kw_only=True)
class MyGSPlatformInput(CommonPlatformInput, GSPlatformInput): ...


@dataclass(kw_only=True)
class MyGSDataModel(CommonToMutipleDataModel, GSDataModel):
    submission: MyGSSubmission
    tests: tuple[MyGSCompletedTestInfo, ...]
    platform_input: MyGSPlatformInput


# Helper Function For Convenience


def update_submission[T: DataModel](data_model: T, **kwargs: Any) -> T:
    updated_submission = replace(data_model.submission, **kwargs)
    return replace(data_model, submission=updated_submission)


# ---- Projections ----


class Projection[InT: DataModel, OutT: DataModel](abc.ABC):
    @abc.abstractmethod
    def __call__(self, data_model: InT) -> OutT: ...

    def __or__[NextT: DataModel](
        self, next_proj: "Projection[OutT, NextT]"
    ) -> "CompoundProjection[InT, OutT, NextT]":
        return CompoundProjection(self, next_proj)


class CompoundProjection[InT: DataModel, MidT: DataModel, OutT: DataModel](
    Projection[InT, OutT]
):
    def __init__(
        self,
        first: Projection[InT, MidT],
        second: Projection[MidT, OutT],
    ) -> None:
        super().__init__()
        self.first = first
        self.second = second

    def __call__(self, data_model: InT) -> OutT:
        return self.second(self.first(data_model))


class clamp[T: DataModel](Projection[T, T]):
    def __init__(self, floor: float, ceiling: float) -> None:
        self.floor = floor
        self.ceiling = ceiling

    def __call__(self, data_model: T) -> T:
        score = min(max(data_model.submission.score, self.floor), self.ceiling)
        return update_submission(data_model, score=score)


class ComputeScore[T: DataModel](Projection[T, T]):
    def __call__(self, data_model: T) -> T:
        score = sum(t.score * t.weight for t in data_model.tests)
        return update_submission(data_model, score=score)


class ComputePoints[T: DataModelWithPoints](Projection[T, T]):
    def __call__(self, data_model: T) -> T:
        tests = tuple(
            replace(t, points=t.score * t.weight * data_model.submission.max_points)
            for t in data_model.tests
        )
        data_model = update_submission(
            data_model,
            points=data_model.submission.score * data_model.submission.max_points,
        )
        return replace(data_model, tests=tests)
        # return replace(
        #     data_model,
        #     score_in_points=data_model.score * data_model.max_points,
        #     tests=tests,
        # )


def wants_common(m: DataModel) -> None:
    print(m.submission.score, len(m.tests))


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
                tags=["medium", "author_matthew"],
            ),
            MyGSCompletedTestInfo(
                score=0.0,
                weight=0.25,
                section="MAIN",
                status="failed",
                points=0,
                comments="Try again",
                tags=["hard", "author_janet"],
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
    # chain = ComputeScore[GSDataModel]() | clamp[GSDataModel](0, 0.5) | ComputePoints()
    out = course_chain(model, 0, 0.5)
    print(out)


def course_chain[T: DataModelWithPoints](m: T, floor: float, ceiling: float) -> T:
    chain: Projection[T, T] = (
        ComputeScore[T]() | clamp[T](floor, ceiling) | ComputePoints[T]()
    )
    return chain(m)


# def course_chain(m: MyDataModel) -> MyDataModel:
#     chain: Projection[MyDataModel, MyDataModel] = (
#         ComputeScore[MyDataModel]()
#         | clamp[MyDataModel](0, 1)
#         | ComputePointsGeneric[MyDataModel]()
#     )
#     return chain(m)


if __name__ == "__main__":
    example()
