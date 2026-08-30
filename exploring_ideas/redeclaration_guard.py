import annotationlib
from dataclasses import dataclass

STR = annotationlib.Format.STRING


def own_fields(cls: type) -> set[str]:
    return {
        n for n in annotationlib.get_annotations(cls, format=STR)
        if not n.startswith("_")
    }


class NoRedeclare:
    _cg_allowed: frozenset[str] = frozenset()

    def __init_subclass__(
        cls, allow_override: frozenset[str] | set[str] = frozenset(), **kw: object
    ) -> None:
        super().__init_subclass__(**kw)  # pyright: ignore[reportArgumentType]
        allowed = set(allow_override)
        inherited: set[str] = set()
        for base in cls.__mro__[1:]:
            inherited |= own_fields(base)
            allowed |= set(getattr(base, "_cg_allowed", ()))
        clash = (own_fields(cls) & inherited) - allowed
        if clash:
            raise TypeError(
                f"{cls.__name__} redeclares inherited field(s) {sorted(clash)}. "
                f"Pass allow_override={{...}} if this is deliberate."
            )
        cls._cg_allowed = frozenset(allowed)


@dataclass(frozen=True, kw_only=True)
class DataModel(NoRedeclare):
    score: float
    tests: tuple[object, ...]
    platform_input: object


@dataclass(frozen=True, kw_only=True)
class GSDataModel(DataModel, allow_override={"tests", "platform_input"}):
    tests: tuple[str, ...]
    platform_input: str
    max_points: float = 0.0


@dataclass(frozen=True, kw_only=True)
class MyDataModel(GSDataModel):
    tests: tuple[str, ...]
    rubric: str = ""


print("MyDataModel ok (narrowing tests is inherited-allowed)")

for name, body in [
    ("clobber a default", {"score": float}),
    ("clobber max_points", {"max_points": float}),
]:
    try:
        ann = body
        ns = {"__annotations__": ann}
        type(name.replace(" ", "_"), (GSDataModel,), ns)
        print(f"NOT caught: {name}")
    except TypeError as e:
        print("caught:", e)
