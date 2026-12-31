"""Where Gradescope puts a submission and expects a result."""

from pathlib import Path
from typing import override

from crossgrade.adapters.base import Adapter
from crossgrade.messages import MAX_TEXT, instructor_summary, shorten, student_message
from crossgrade.platforms import GRADESCOPE
from crossgrade.result import UngradableReason


class GradescopeAdapter(Adapter):
    platform = GRADESCOPE
    root_variable = "CROSSGRADE_GRADESCOPE_ROOT"
    default_root = Path("/autograder")
    submission_name = "submission"
    last_resort = b"""{
  "score": 0,
  "visibility": "visible",
  "stdout_visibility": "hidden",
  "output_format": "text",
  "output": "Your submission could not be graded because of a problem with the autograder. \
This was not caused by your submission. No grade was produced. Any 0 shown here is not a \
grade.\\n\\nPlease contact your instructor.",
  "tests": []
}"""

    @override
    def _emergency(self, reason: UngradableReason) -> dict[str, object]:
        return {
            "score": 0,
            "visibility": "visible",
            "stdout_visibility": "hidden",
            "output_format": "text",
            "output": shorten(student_message(reason), MAX_TEXT),
            "tests": [{
                "name": "Why this run is ungradable",
                "score": 0,
                "max_score": 0,
                "status": "failed",
                "visibility": "hidden",
                "output": shorten(
                    f"{instructor_summary(reason)}\n"
                    f"{reason.error_type}: {reason.message}\n\n{reason.traceback}",
                    MAX_TEXT,
                ),
            }],
        }
