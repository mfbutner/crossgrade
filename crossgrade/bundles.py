"""The platform bundle for each platform the harness supports."""

from dataclasses import dataclass
from typing import Any

from crossgrade.emit import Emitter
from crossgrade.platforms import GRADESCOPE, PRAIRIELEARN
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.targets.gradescope import GradescopeEmitter, gradescope_standard
from crossgrade.targets.prairielearn import PrairieLearnEmitter, prairielearn_standard


@dataclass(frozen=True, kw_only=True)
class PlatformBundle:
    platform: str
    emitter: Emitter[Any, Any]
    factory: str
    """The function a course usually calls in `projections.py`."""
    default_projections: ProjectionSet[Any] | None
    """Used when a course has no `projections.py`, or `None` if it must have one."""


PLATFORM_BUNDLES = {
    GRADESCOPE: PlatformBundle(
        platform=GRADESCOPE,
        emitter=GradescopeEmitter(),
        factory=gradescope_standard.__name__,
        # The grade is in points, and only the course knows how many.
        default_projections=None,
    ),
    PRAIRIELEARN: PlatformBundle(
        platform=PRAIRIELEARN,
        emitter=PrairieLearnEmitter(),
        factory=prairielearn_standard.__name__,
        default_projections=prairielearn_standard(),
    ),
}
