"""The names of the platforms the harness knows about.

These are plain strings, so a course can build its own enum from them and add
platforms of its own (ADR 0011).
"""

from typing import Final

GRADESCOPE: Final = "gradescope"
PRAIRIELEARN: Final = "prairielearn"
GENERIC: Final = "generic"
