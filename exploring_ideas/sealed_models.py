"""Evidence behind SPEC §4 "Sealed models" and §7 item 30.

Four claims, each runnable:

1. ``__slots__`` gives the semantics we want but cannot survive the diamond.
2. A *lexically declared* ``__setattr__`` silently disables pyright's
   attribute-name check on every subclass.
3. The same method behind ``if not TYPE_CHECKING:`` keeps that check AND
   seals the class at runtime.
4. Sealing coexists with freeze / thaw / replace / copy / cached_property.

Run ``python sealed_models.py`` for 1, 3 and 4.
Claim 2 needs a type checker: ``pyright sealed_models.py`` should report
exactly one error, on the line marked WANT-ERROR, and none on the line
marked WANT-NO-ERROR-BUT-SHOULD-HAVE.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, fields, replace
from functools import cached_property
from typing import TYPE_CHECKING, Any


# --- 1. __slots__: right semantics, wrong layout --------------------------

def slots_semantics_work() -> str:
    @dataclass(kw_only=True, slots=True)
    class S:
        score: float = 0.0

    try:
        S().pionts = 1.0  # pyright: ignore[reportAttributeAccessIssue]
    except AttributeError as e:
        return f"caught: {e}"
    return "NOT caught"


def slots_break_the_diamond() -> str:
    @dataclass(kw_only=True, slots=True)
    class Base:
        score: float = 0.0

    @dataclass(kw_only=True, slots=True)
    class GS(Base):
        tags: list[str] = field(default_factory=list)

    @dataclass(kw_only=True, slots=True)
    class HW3(Base):
        attempts: int = 0

    try:
        @dataclass(kw_only=True, slots=True)
        class _Both(GS, HW3):
            pass
    except TypeError as e:
        return f"TypeError: {e}"
    return "merged (unexpected)"


# --- 2 & 3. the two spellings of __setattr__ ------------------------------

class LexicalGuard:
    """The spelling that costs the static check. Kept here to be measured."""

    def __setattr__(self, name: str, value: Any) -> None:
        object.__setattr__(self, name, value)


_names_cache: dict[type, frozenset[str]] = {}


def _field_names(cls: type) -> frozenset[str]:
    names = _names_cache.get(cls)
    if names is None:
        names = _names_cache[cls] = frozenset(f.name for f in fields(cls))  # pyright: ignore[reportArgumentType]
    return names


class Sealed:
    """Sealed against undeclared attributes.

    The guard is deliberately invisible to a type checker. It only ever
    *narrows* what is legal, so the type checker's model stays a strict
    subset of runtime behaviour -- declaring it lexically is what would
    make a type checker believe undeclared assignment is possible.
    """

    if not TYPE_CHECKING:
        def __setattr__(self, name, value):
            if name not in _field_names(type(self)):
                raise AttributeError(
                    f"{type(self).__name__} has no field {name!r}; "
                    f"declare it on the model"
                )
            object.__setattr__(self, name, value)


@dataclass(kw_only=True)
class Lexical(LexicalGuard):
    score: float = 0.0


@dataclass(kw_only=True)
class TestCaseResult(Sealed):
    score: float = 0.0
    tags: list[str] = field(default_factory=list)


@dataclass(kw_only=True)
class GSTestInfo(TestCaseResult):
    visibility: str = "visible"


@dataclass(kw_only=True)
class HW3TestInfo(TestCaseResult):
    attempts: int = 0


@dataclass(kw_only=True)
class HW3GS(GSTestInfo, HW3TestInfo):
    """The diamond __slots__ could not express."""


def _static_probe() -> None:
    """Never called. Present so pyright has something to report on."""
    Lexical().pionts = 1.0  # WANT-NO-ERROR-BUT-SHOULD-HAVE: the guard hides it
    HW3GS().pionts = 1.0    # WANT-ERROR (left unsuppressed on purpose)


# --- 4. interaction with the freeze machinery -----------------------------

_variants: dict[type, type] = {}


def freeze[T](obj: T) -> T:
    cls = type(obj)
    variant = _variants.get(cls)
    if variant is None:
        def blocked(self: Any, name: str, value: Any) -> None:
            raise AttributeError(f"frozen: cannot assign {name!r}")

        variant = _variants[cls] = type(
            f"Frozen{cls.__name__}", (cls,),
            {"__setattr__": blocked, "__qualname__": cls.__qualname__},
        )
    new = object.__new__(variant)
    for f in fields(obj):  # pyright: ignore[reportArgumentType]
        object.__setattr__(new, f.name, getattr(obj, f.name))
    return new  # pyright: ignore[reportReturnType]


def thaw[T](obj: T) -> T:
    """Writable shallow copy, restored to the class the course declared."""
    new = copy.copy(obj)
    cls = type(new)
    if cls in _variants.values():
        object.__setattr__(new, "__class__", cls.__mro__[1])
    return new


@dataclass(kw_only=True)
class WithCached(TestCaseResult):
    @cached_property
    def doubled(self) -> float:
        return self.score * 2


class ForgotTheDecorator(TestCaseResult):   # @dataclass missing on purpose
    style_bonus: float = 0.0


def main() -> None:
    print("1  slots semantics      :", slots_semantics_work())
    print("2  slots + diamond      :", slots_break_the_diamond())

    t = HW3GS(score=0.5)
    t.score = 0.75
    print("3  sealed assign        : ok ->", t.score)
    try:
        t.pionts = 1.0  # pyright: ignore[reportAttributeAccessIssue]
    except AttributeError as e:
        print("4  sealed typo          :", e)

    frozen = freeze(t)
    print("5  frozen isinstance    :", isinstance(frozen, HW3GS),
          "| fields:", len(fields(frozen)))
    try:
        frozen.score = 0.9
    except AttributeError as e:
        print("6  frozen write         :", e)

    warm = thaw(frozen)
    warm.score = 0.9
    print("7  thaw -> class        :", type(warm).__name__,
          "| assign ok:", warm.score, "| original:", frozen.score)
    try:
        warm.pionts = 1.0  # pyright: ignore[reportAttributeAccessIssue]
    except AttributeError as e:
        print("8  thawed still sealed  :", e)

    print("9  replace / copy       :", replace(t, score=0.25).score,
          copy.copy(t).score)

    cached = WithCached(score=3.0)
    print("10 cached_property      :", cached.doubled,
          "(bypasses __setattr__, so never a false positive)")

    try:
        ForgotTheDecorator().style_bonus = 0.8
    except AttributeError as e:
        print("11 forgotten @dataclass :", e)


if __name__ == "__main__":
    main()
