"""Emitter[T: DataModel, R: EmitModel].

`reshape` has to be declared on the base. The alternative I floated -- letting
each emitter declare its own reshape without the base naming it -- enforces
nothing: a platform that never writes one produces an emitter that type-checks
and then has no way to turn a model into output.

The second parameter is what makes declaring it possible, because `reshape`
returns something that is deliberately NOT a DataModel. `GSResults.score` means
POINTS, and reusing the name is only safe while it cannot collide with the
model's fraction-valued `score`.

Enforcement lands at instantiation rather than at declaration, in both pyright
and CPython. An abstract subclass is a legal thing to declare:

    class ForgetfulEmitter(Emitter[GSDataModel, GSResults]): ...   # fine
    ForgetfulEmitter()
      pyright: Cannot instantiate abstract class "ForgetfulEmitter"
               "Emitter.reshape" is not implemented (reportAbstractUsage)
      runtime: TypeError: Can't instantiate abstract class ForgetfulEmitter
               without an implementation for abstract method 'reshape'

A Protocol base behaves the same way, and does not even need @abstractmethod
for pyright to flag the explicit subclass. An ABC is used here so `serialize`
and `emit` can carry working implementations.
"""

import abc
import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True, kw_only=True)
class DataModel:
    score: float = 0.0  # always a fraction, on every model


@dataclass(frozen=True, kw_only=True)
class GSDataModel(DataModel):
    score_in_points: float = 0.0


@dataclass(frozen=True, kw_only=True)
class EmitModel:
    """Marker base for what actually gets written. Deliberately not a DataModel.

    SPEC's field-iteration validation and Omit/Omittable[X] belong here now:
    R's fields are the output schema, the model's no longer are.
    """


@dataclass(frozen=True, kw_only=True)
class GSResults(EmitModel):
    score: float  # points here, not a fraction
    output: str = ""


class Emitter[T: DataModel, R: EmitModel](abc.ABC):
    @abc.abstractmethod
    def reshape(self, model: T) -> R:
        """Rename, drop and remap. The only part a platform must write."""

    def serialize(self, results: R) -> bytes:
        return json.dumps(asdict(results), indent=2).encode()

    def emit(self, model: T) -> bytes:
        return self.serialize(self.reshape(model))


class GradescopeEmitter(Emitter[GSDataModel, GSResults]):
    def reshape(self, model: GSDataModel) -> GSResults:
        return GSResults(score=model.score_in_points)


if __name__ == "__main__":
    print(GradescopeEmitter().emit(GSDataModel(score_in_points=80.0)).decode())
