"""Turns a platform's model into the bytes that platform reads."""

import abc
import json
from dataclasses import asdict, dataclass

from crossgrade.projection.models import DataModel


@dataclass(frozen=True, kw_only=True)
class EmitModel:
    """The exact shape written for a platform, in that platform's terms.

    This isn't a `DataModel`, because the same name can mean different things in
    the two. A Gradescope `score` is in points.
    """


class Emitter[T: DataModel, R: EmitModel](abc.ABC):
    @abc.abstractmethod
    def reshape(self, model: T) -> R:
        """Rename, drop and combine fields into the platform's shape."""

    def serialize(self, results: R) -> bytes:
        return json.dumps(asdict(results), indent=2, allow_nan=False).encode()

    def emit(self, model: T) -> bytes:
        return self.serialize(self.reshape(model))
