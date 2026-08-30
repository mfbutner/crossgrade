import abc
from dataclasses import dataclass, replace


@dataclass(frozen=True, kw_only=True)
class UserInfo:
    name: str
    id: int
    email: str


@dataclass(frozen=True, kw_only=True)
class PlatformInput:
    submitters: tuple[UserInfo, ...]


@dataclass(frozen=True, kw_only=True)
class CompletedTestInfo:
    score: float
    weight: float
    section: str
    status: str


@dataclass(frozen=True, kw_only=True)
class DataModel:
    score: float
    gradable: bool
    tests: tuple[CompletedTestInfo, ...]
    platform_input: PlatformInput


# ---- Gradescope ----


@dataclass(frozen=True, kw_only=True)
class GSAssignmentInfo:
    total_points: float
    group_size: int
    group_submission: bool
    id: int


@dataclass(frozen=True, kw_only=True)
class GSPlatformInput(PlatformInput):
    id: int
    assignment: GSAssignmentInfo


@dataclass(frozen=True, kw_only=True)
class GSCompletedTestInfo(CompletedTestInfo):
    points: float = 0.0
    visibility: str = "visible"


@dataclass(frozen=True, kw_only=True)
class GSDataModel(DataModel):
    tests: tuple[GSCompletedTestInfo, ...]
    platform_input: GSPlatformInput
    score_in_points: float = 0.0
    max_points: float = 0.0
    visibility: str = "visible"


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
        score = min(max(data_model.score, self.floor), self.ceiling)
        return replace(data_model, score=score)


class ComputeScore[T: DataModel](Projection[T, T]):
    def __call__(self, data_model: T) -> T:
        score = sum(t.score * t.weight for t in data_model.tests)
        return replace(data_model, score=score)


class ComputePoints(Projection[GSDataModel, GSDataModel]):
    def __call__(self, data_model: GSDataModel) -> GSDataModel:
        tests = tuple(
            replace(t, points=t.score * t.weight * data_model.max_points)
            for t in data_model.tests
        )
        return replace(
            data_model,
            score_in_points=data_model.score * data_model.max_points,
            tests=tests,
        )


def wants_common(m: DataModel) -> None:
    print(m.score, len(m.tests))


def example() -> None:
    model = GSDataModel(
        score=0.0,
        gradable=True,
        max_points=100.0,
        tests=(
            GSCompletedTestInfo(score=1.0, weight=0.25, section="MAIN", status="passed"),
            GSCompletedTestInfo(
                score=0.8, weight=0.5, section="MAIN", status="partial"
            ),
            GSCompletedTestInfo(score=0.0, weight=0.25, section="MAIN", status="failed"),
        ),
        platform_input=GSPlatformInput(
            submitters=(UserInfo(name="Mike", id=1, email="me@x.com"),),
            id=123,
            assignment=GSAssignmentInfo(
                total_points=250, group_size=2, group_submission=True, id=987
            ),
        ),
    )
    wants_common(model)
    chain = ComputeScore[GSDataModel]() | clamp[GSDataModel](0, 0.5) | ComputePoints()
    out = chain(model)
    print(out.score_in_points, [t.points for t in out.tests])




# ---------------------------------------------------------------------------
# A course extends BOTH levels: its own test type and its own model.
# Narrowing `tests` in the subclass is legal only because the dataclass is
# frozen -- pyright rejects it otherwise (reportIncompatibleVariableOverride).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class MyTestInfo(GSCompletedTestInfo):
    rubric_tag: str = ""


@dataclass(frozen=True, kw_only=True)
class MyDataModel(GSDataModel):
    tests: tuple[MyTestInfo, ...]
    lateness_penalty: float = 0.0


# Written generically in T so the course's own model survives the chain.
# If this were Projection[GSDataModel, GSDataModel] the course type would be
# widened away at the first step, even though replace() preserves it at runtime.
class ComputePointsGeneric[T: GSDataModel](Projection[T, T]):
    def __call__(self, data_model: T) -> T:
        tests = tuple(
            replace(t, points=t.score * t.weight * data_model.max_points)
            for t in data_model.tests
        )
        return replace(
            data_model,
            tests=tests,
            score_in_points=data_model.score * data_model.max_points,
        )


def course_chain(m: MyDataModel) -> MyDataModel:
    chain: Projection[MyDataModel, MyDataModel] = (
        ComputeScore[MyDataModel]()
        | clamp[MyDataModel](0, 1)
        | ComputePointsGeneric[MyDataModel]()
    )
    return chain(m)


if __name__ == "__main__":
    example()
