"""The run's log for the instructor, written to stdout."""

import os
import sys
from contextlib import suppress

from crossgrade.result import Fault, UngradableReason


class InstructorLog:
    """Writes to its own copy of stdout, because student code can close or replace it."""

    def __init__(self) -> None:
        self._stream = os.fdopen(
            os.dup(1), "w", encoding="utf-8", errors="backslashreplace", buffering=1,
        )

    def write(self, text: str) -> None:
        # Keep the order right relative to what tests print themselves.
        with suppress(Exception):
            sys.stdout.flush()
        with suppress(OSError):
            self._stream.write(text.rstrip("\n") + "\n")
            self._stream.flush()

    def ungradable(self, reason: UngradableReason) -> None:
        self.write(
            "\nUNGRADABLE: this run stopped without producing a grade.\n"
            f"Fault: {reason.fault}\nPhase: {reason.phase}\nWhere: {reason.where}\n"
        )
        if reason.fault is Fault.HARNESS:
            self.write(HARNESS_BUG)
        self.write(reason.traceback)


HARNESS_BUG = (
    "This looks like a bug in Crossgrade. Please report it at "
    "https://github.com/mfbutner/crossgrade/issues."
)
