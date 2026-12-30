"""Turns a platform's model into the bytes that platform reads."""

import abc
import json
from dataclasses import asdict, dataclass

from crossgrade.projection.models import DataModel


def to_json(value: object, *, indent: int | None = None) -> bytes:
    """Encode a results file, with "?" in place of text that isn't valid Unicode.

    Student code can raise an error containing half of a surrogate pair. Escaping it would
    give valid JSON that a platform's database can still refuse, losing the grade.
    """
    text = json.dumps(value, indent=indent, allow_nan=False, ensure_ascii=False)
    return text.encode(errors="replace")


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
        return to_json(asdict(results), indent=2)

    def emit(self, model: T) -> bytes:
        return self.serialize(self.reshape(model))
