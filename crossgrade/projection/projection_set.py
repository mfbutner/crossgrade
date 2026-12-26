from dataclasses import dataclass

from crossgrade.projection.models import DataModel
from crossgrade.projection.transform import Chain
from crossgrade.result import RunResult


@dataclass(frozen=True)
class ProjectionSet[T: DataModel]:
    """One platform's chains.

    An ungradable run has its own chain so that nothing on that path can compute a
    grade (ADR 0005).
    """

    normal: Chain[RunResult, T]
    ungradable: Chain[RunResult, T]
