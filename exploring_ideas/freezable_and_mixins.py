"""Freezing info objects without a base class, and without losing static checks.

Supersedes the `_Freezable` base in an earlier draft of this file. That version
put `__setattr__(self, name: str, value: Any)` on a base the course inherits,
which silently DISABLES pyright's attribute-name check on every subclass:

    e.pionts = 1.0        # no error, because __setattr__ accepts any str

Since checked attribute assignment was the whole reason to keep the info
objects mutable, that was self-defeating. Swapping `__class__` at freeze time
keeps the declared classes clean, so both checks survive:

    e.pionts = 1.0        # error: Attribute "pionts" is unknown
    e.points = "three"    # error: "Literal['three']" is not assignable to "float"

`thaw()` doubles as the answer to the `dataclasses.replace` blind spot.
`replace(t, pionts=1.0)` is checked for nothing at all; `thaw(t)` returns the
same concrete class and every assignment onto it is checked.
"""

import copy
from dataclasses import FrozenInstanceError, dataclass, fields, replace
from typing import Any

_variants: dict[type, type] = {}


def _frozen_variant(cls: type) -> type:
    v = _variants.get(cls)
    if v is None:

        def _blocked(self: Any, name: str, value: Any) -> None:
            raise FrozenInstanceError(f"cannot assign to {name!r}: run phase is over")

        v = type(
            f"Frozen{cls.__name__}",
            (cls,),
            {
                "__setattr__": _blocked,
                # keep repr and error messages reading as the declared class
                "__qualname__": cls.__qualname__,
            },
        )
        _variants[cls] = v
    return v


def freeze[T](obj: T) -> T:
    """Called by the collector when a test finishes."""
    obj.__class__ = _frozen_variant(type(obj))  # type: ignore[assignment]
    return obj


def thaw[T](obj: T) -> T:
    """Writable shallow copy, restored to the class the course declared."""
    new = copy.copy(obj)
    cls = type(new)
    if cls in _variants.values():
        object.__setattr__(new, "__class__", cls.__mro__[1])
    return new


# ---------------------------------------------------------------------------
# Nothing below inherits anything from the freezing machinery.
# ---------------------------------------------------------------------------


@dataclass(kw_only=True)
class CompletedTestInfo:
    score: float = 0.0
    weight: float = 1.0
    status: str = "unset"


@dataclass(kw_only=True)
class GSCompletedTestInfo(CompletedTestInfo):
    points: float = 0.0
    visibility: str = "visible"


@dataclass(kw_only=True)
class PLCompletedTestInfo(CompletedTestInfo):
    feedback: str = ""


# Course extras shared across platforms. A mixin, deliberately not a
# CompletedTestInfo -- but see combination_class_options.py: this only works
# while nothing has to NAME the combination. Once the course wants a
# cross-platform model class, the diamond is the right answer instead.


@dataclass(kw_only=True)
class RubricExtras:
    rubric_tag: str = ""
    attempts: int = 0


@dataclass(kw_only=True)
class MyGSTestInfo(RubricExtras, GSCompletedTestInfo): ...


@dataclass(kw_only=True)
class MyPLTestInfo(RubricExtras, PLCompletedTestInfo): ...


@dataclass(frozen=True, kw_only=True)
class GSDataModel:
    tests: tuple[MyGSTestInfo, ...]


def compute_points[T: GSDataModel](m: T, max_points: float) -> T:
    tests: list[MyGSTestInfo] = []
    for t in m.tests:
        e = thaw(t)
        e.points = t.score * t.weight * max_points  # name and type both checked
        tests.append(e)
    return replace(m, tests=tuple(tests))


def example() -> None:
    print("GS fields:", [f.name for f in fields(MyGSTestInfo)])
    print("PL fields:", [f.name for f in fields(MyPLTestInfo)])

    t = MyGSTestInfo()
    t.score = 0.8
    t.rubric_tag = "loops"
    print("during run:", t)

    freeze(t)  # collector does this when the test finishes
    try:
        t.score = 0.9
    except FrozenInstanceError as e:
        print("after collect:", e)
    print("still a MyGSTestInfo:", MyGSTestInfo in type(t).__mro__)

    out = compute_points(GSDataModel(tests=(t,)), 100.0)
    print("thawed and edited:", out.tests[0])
    print("original untouched:", t)


if __name__ == "__main__":
    example()
