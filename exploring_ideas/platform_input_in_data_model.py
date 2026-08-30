import abc
import copy
from dataclasses import dataclass, field, replace
from typing import Generic, TypedDict, TypeVar, cast


class EmptyTypedDict(TypedDict): ...


ExtraInfoT = TypeVar("ExtraInfoT", covariant=True)
SubmissionSchemaT = TypeVar("SubmissionSchemaT", bound=EmptyTypedDict, covariant=True)
GradingSchemaT = TypeVar("GradingSchemaT", bound=EmptyTypedDict, covariant=True)
PlatformInputSchemaT = TypeVar(
    "PlatformInputSchemaT", bound=EmptyTypedDict, covariant=True
)


@dataclass(frozen=True)
class CompletedTestInfo(Generic[ExtraInfoT]):
    score: float
    weight: float
    section: str
    status: str
    extra_info: ExtraInfoT


@dataclass(frozen=True)
class DataModel(Generic[SubmissionSchemaT, GradingSchemaT, PlatformInputSchemaT]):
    score: float
    gradable: bool
    extra_submission_info: SubmissionSchemaT
    tests: tuple[CompletedTestInfo[GradingSchemaT], ...]
    platform_input: PlatformInputSchemaT = field(kw_only=True)


# Common Schemas


class CommonSubmissionSchema(EmptyTypedDict): ...


class CommonGradingSchema(EmptyTypedDict): ...


@dataclass(frozen=True)
class UserInfo:
    name: str
    id: int
    email: str


class CommonPlatformInput(EmptyTypedDict):
    submitters: tuple[UserInfo, ...]


# Grade Scope Specific Schemas


class GSSubmissionSchema(CommonSubmissionSchema):
    score_in_points: float
    max_points: float
    visibility: str


class GSGradingSchema(CommonGradingSchema):
    points: float
    visibility: str


class GSAssignmentInfo(TypedDict):
    total_points: float
    group_size: int
    group_submission: bool
    id: int
    # other fields ommitted in example


class GSPlatformInput(CommonPlatformInput):
    id: int
    assignment: GSAssignmentInfo
    # other fields ommitted in example


@dataclass(frozen=True)
class GSDataModel(DataModel[GSSubmissionSchema, GSGradingSchema, GSPlatformInput]): ...


# (proj1 | proj2) | proj3 | ...
# proj1.__or__(proj2).__or__(proj3)
# clamp0_to_100 = Clamp(0,100)
# clamp_0_to_100(data)
# projections = Clamp(0,100) | flatten() | transform()
# projections(data)

type CommonDataModel = DataModel[
    CommonSubmissionSchema, CommonGradingSchema, CommonPlatformInput
]


class Projection[DataModelInT: CommonDataModel, DataModelOutT: CommonDataModel](
    abc.ABC
):
    @abc.abstractmethod
    def __call__(self, data_model: DataModelInT) -> DataModelOutT: ...

    def __or__[NextProjDataModelOutT: CommonDataModel](
        self, next_proj: "Projection[DataModelOutT, NextProjDataModelOutT]"
    ) -> "CompoundProjection[DataModelInT, DataModelOutT, NextProjDataModelOutT]":
        return CompoundProjection(self, next_proj)


class CompoundProjection[
    DataModelInT: CommonDataModel,
    DataModelCommonT: CommonDataModel,
    DataModelOutT: CommonDataModel,
](Projection[DataModelInT, DataModelOutT]):
    def __init__(
        self,
        first_proj: Projection[DataModelInT, DataModelCommonT],
        second_proj: Projection[DataModelCommonT, DataModelOutT],
    ) -> None:
        super().__init__()
        self.first_proj = first_proj
        self.second_proj = second_proj

    def __call__(self, data_model: DataModelInT) -> DataModelOutT:
        return self.second_proj(self.first_proj(data_model))


class clamp[T: CommonDataModel](Projection[T, T]):
    def __init__(self, floor: float, ceiling: float):
        self.floor = floor
        self.ceiling = ceiling

    def __call__(self, data_model: T) -> T:
        data_model = replace(data_model, score=max(data_model.score, self.floor))
        data_model = replace(data_model, score=min(data_model.score, self.ceiling))
        return data_model


class ComputeScore[T: CommonDataModel](Projection[T, T]):
    def __call__(self, data_model: T) -> T:
        score = sum(test.score * test.weight for test in data_model.tests)
        return replace(data_model, score=score)


type CommonProjection = Projection[CommonDataModel, CommonDataModel]

compute_score: CommonProjection = ComputeScore()


class ComputePoints(Projection[GSDataModel, GSDataModel]):
    def __call__(self, data_model: GSDataModel) -> GSDataModel:

        updated_tests: list[CompletedTestInfo[GSGradingSchema]] = []
        for test in data_model.tests:
            test_with_points = copy.copy(test.extra_info)
            test_with_points["points"] = (
                test.score
                * test.weight
                * data_model.extra_submission_info["max_points"]
            )
            updated_tests.append(replace(test, extra_info=test_with_points))

        updated_extra_info = copy.copy(data_model.extra_submission_info)
        updated_extra_info["score_in_points"] = (
            data_model.score * updated_extra_info["max_points"]
        )

        return replace(
            data_model,
            extra_submission_info=updated_extra_info,
            tests=tuple(updated_tests),
        )


compute_points = ComputePoints()


class ConvertToGSDataModel[T: CommonDataModel](Projection[T, GSDataModel]):
    def __call__(self, data_model: T) -> GSDataModel:
        # submission_extra = GSSubmissionSchema(points=0.0, visibility="visible")
        # test_extras = GSGradingSchema(points=0.0, visibility="visible", max_points=0.0)
        # platform_input = cast(GSPlatformInput, data_model.platform_input)
        return cast(GSDataModel, data_model)


convert_to_gs_data_model: Projection[CommonDataModel, GSDataModel] = (
    ConvertToGSDataModel()
)


def wants_common(
    m: DataModel[CommonSubmissionSchema, CommonGradingSchema, CommonPlatformInput],
) -> None: ...


def example():

    platform_info = GSPlatformInput(
        submitters=(
            UserInfo("Mike", 1, "me@gmail.com"),
            UserInfo("Sally", 2, "sa@gmail.com"),
        ),
        id=123,
        assignment=GSAssignmentInfo(
            total_points=250, group_size=2, group_submission=True, id=987
        ),
    )
    completed_tests = (
        CompletedTestInfo(
            1.0,
            0.25,
            "MAIN",
            "passed",
            GSGradingSchema(points=0.0, visibility="visible"),
        ),
        CompletedTestInfo(
            0.8,
            0.5,
            "MAIN",
            "partial",
            GSGradingSchema(points=0.0, visibility="visible"),
        ),
        CompletedTestInfo(
            0.0,
            0.25,
            "MAIN",
            "failed",
            GSGradingSchema(points=0.0, visibility="visible"),
        ),
    )

    data_model = GSDataModel(
        0.0,
        True,
        GSSubmissionSchema(score_in_points=0, max_points=100.0, visibility="visible"),
        completed_tests,
        platform_input=platform_info,
    )
    wants_common(data_model)
    common_projection: CompoundProjection[
        CommonDataModel, CommonDataModel, CommonDataModel
    ] = compute_score | clamp(0, 0.5)
    print(common_projection(data_model))
    gs_specific = common_projection | convert_to_gs_data_model | compute_points
    print(gs_specific(data_model))


if __name__ == "__main__":
    example()
