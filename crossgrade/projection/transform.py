"""Typed composition of the steps that turn a run result into a platform's model."""

from collections.abc import Callable
from dataclasses import fields
from typing import Any, get_args, get_type_hints

from crossgrade.errors import CrossgradeError
from crossgrade.projection.models import DataModel
from crossgrade.result import RunResult, TestCaseResult


class Chain[A, B]:
    """A step, or several joined with `|`.

    A step that needs parameters is a class with a generic `__call__`. Putting the
    type parameter on the class instead makes pyright infer `Unknown` and stop
    checking the chain.
    """

    def __init__(self, step: Callable[[A], B]) -> None:
        self._step = step

    def __call__(self, value: A) -> B:
        return self._step(value)

    def __or__[C](self, other: Callable[[B], C]) -> Chain[A, C]:
        def both(value: A) -> C:
            return other(self(value))

        return Chain(both)


def start[M: DataModel](model: type[M]) -> Chain[RunResult, M]:
    """Build `model` and its per-test results from the run result.

    Raises if either lacks a field its source has, so that a course's field can't
    vanish by accident.
    """

    def build(run: RunResult) -> M:
        test_model = _test_model(model)
        tests = tuple(test_model(**_values_for(test_model, test)) for test in run.tests)
        values = _values_for(model, run)
        values["tests"] = tests
        return model(**values)

    return Chain(build)


def _test_model(model: type[DataModel]) -> type[TestCaseResult]:
    """The `X` in a model's `tests: tuple[X, ...]`."""
    return get_args(get_type_hints(model)["tests"])[0]


def _values_for(target: type[Any], source: RunResult | TestCaseResult) -> dict[str, Any]:
    values = {field.name: getattr(source, field.name) for field in fields(source)}
    missing = values.keys() - {field.name for field in fields(target)}
    if missing:
        raise CrossgradeError(
            f"{target.__name__} has no field for {', '.join(sorted(missing))}, which "
            f"{type(source).__name__} has. Add it to {target.__name__}."
        )
    return values
