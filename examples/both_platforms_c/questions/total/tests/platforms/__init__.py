from enum import StrEnum

import crossgrade


class Platforms(StrEnum):
    GRADESCOPE = crossgrade.GRADESCOPE
    PRAIRIELEARN = crossgrade.PRAIRIELEARN
