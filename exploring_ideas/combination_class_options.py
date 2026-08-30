"""The two alternatives I offered to writing a combination class per platform,
worked through. Both are worse than the diamonds you wrote.

Setup, trimmed to the tests axis. The real thing repeats it for submission,
platform input and the model.
"""

from dataclasses import dataclass, make_dataclass

# ---------------------------------------------------------------------------
# Shared setup
# ---------------------------------------------------------------------------


@dataclass(kw_only=True)
class CompletedTestInfo:
    score: float = 0.0
    weight: float = 1.0


@dataclass(kw_only=True)
class CompletedTestInfoWithPoints(CompletedTestInfo):
    points: float = 0.0


@dataclass(kw_only=True)
class GSCompletedTestInfo(CompletedTestInfoWithPoints):
    visibility: str = "visible"


@dataclass(kw_only=True)
class PLCompletedTestInfo(CompletedTestInfoWithPoints):
    feedback: str = ""


@dataclass(frozen=True, kw_only=True)
class DataModel:
    tests: tuple[CompletedTestInfo, ...]


@dataclass(frozen=True, kw_only=True)
class DataModelWithPoints(DataModel):
    tests: tuple[CompletedTestInfoWithPoints, ...]


@dataclass(frozen=True, kw_only=True)
class GSDataModel(DataModelWithPoints):
    tests: tuple[GSCompletedTestInfo, ...]


class Projection[InT: DataModel, OutT: DataModel]: ...


# ---------------------------------------------------------------------------
# OPTION 1: mixins. Works for the leaf classes, breaks the course-common model.
# ---------------------------------------------------------------------------


@dataclass(kw_only=True)
class MyTestExtras:  # a mixin: inherits nothing
    comments: str = ""
    tags: list[str] | None = None


@dataclass(kw_only=True)
class MyGSTestInfo_mixin(GSCompletedTestInfo, MyTestExtras): ...


@dataclass(kw_only=True)
class MyPLTestInfo_mixin(PLCompletedTestInfo, MyTestExtras): ...


# Those two are fine. This is what you cannot write:
#
#     @dataclass(frozen=True, kw_only=True)
#     class MyCommonDataModel(DataModelWithPoints):
#         tests: tuple[MyTestExtras, ...]
#
#     error: "tuple[MyTestExtras, ...]" is not assignable to
#            "tuple[CompletedTestInfoWithPoints, ...]"
#              "MyTestExtras" is not assignable to "CompletedTestInfoWithPoints"
#            (reportIncompatibleVariableOverride)
#
# The element type of a course-common model has to be BOTH a
# CompletedTestInfoWithPoints and a MyTestExtras, and Python has no name for
# that. Mixins only pay off when nothing ever has to name the combination.


# ---------------------------------------------------------------------------
# OPTION 2: generate the class. Runs correctly, types vanish.
# ---------------------------------------------------------------------------

MyGSTestInfo_gen = make_dataclass(
    "MyGSTestInfo_gen", [], bases=(GSCompletedTestInfo, MyTestExtras), kw_only=True
)

# reveal_type(MyGSTestInfo_gen)          -> "type"
# reveal_type(MyGSTestInfo_gen().points) -> "Any"
#
# Same with a type() call behind a helper: "Type of MyGSSubmission is unknown".
# A checker cannot see a class that does not exist until import time, so every
# field on it degrades to Unknown/Any. That defeats the reason the models are
# typed at all.


# ---------------------------------------------------------------------------
# OPTION 3, the one worth considering: keep the diamonds on the INFO classes,
# drop the course-common MODEL classes you never name.
# ---------------------------------------------------------------------------


@dataclass(kw_only=True)
class MyCommonTestInfo(CompletedTestInfoWithPoints):
    comments: str = ""
    tags: list[str] | None = None


@dataclass(kw_only=True)
class MyGSTestInfo(MyCommonTestInfo, GSCompletedTestInfo): ...


@dataclass(frozen=True, kw_only=True)
class MyGSDataModel(GSDataModel):  # straight to the platform model
    tests: tuple[MyGSTestInfo, ...]


class TagBonus[T: MyGSDataModel](Projection[T, T]):
    """Bounded on the platform model, so it is written once per platform
    instead of once. That is the whole cost of dropping the common model."""

    def __call__(self, m: T) -> T:
        for t in m.tests:
            print(t.comments, t.tags, t.visibility, t.points)
        return m
