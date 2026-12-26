"""`python -m crossgrade`: grade one submission and write the platform's results."""

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from crossgrade.adapters.gradescope import GradescopeAdapter
from crossgrade.errors import CrossgradeError
from crossgrade.log import InstructorLog
from crossgrade.pipeline import grade
from crossgrade.platforms import GRADESCOPE


def resolve_adapter(environ: Mapping[str, str]) -> GradescopeAdapter:
    """Find the active platform, which is always stated and never inferred."""
    platform = environ.get("CROSSGRADE_PLATFORM")
    root = environ.get("CROSSGRADE_GRADESCOPE_ROOT")
    if not platform and not root:
        raise CrossgradeError(
            "No platform is configured. Neither CROSSGRADE_PLATFORM nor "
            "CROSSGRADE_GRADESCOPE_ROOT is set.\n"
            "To run locally, set CROSSGRADE_GRADESCOPE_ROOT to a directory that contains "
            "the submission in submission/. For example:\n\n"
            "    CROSSGRADE_GRADESCOPE_ROOT=fixtures/passing python -m crossgrade\n\n"
            "In a Gradescope image, set CROSSGRADE_PLATFORM=gradescope."
        )
    if platform and platform != GRADESCOPE:
        raise CrossgradeError(
            f"CROSSGRADE_PLATFORM is {platform!r}. Only {GRADESCOPE!r} is supported."
        )
    if not root:
        return GradescopeAdapter()
    if not Path(root).is_dir():
        raise CrossgradeError(
            f"CROSSGRADE_GRADESCOPE_ROOT is {root!r}, which is not a directory."
        )
    return GradescopeAdapter(Path(root).resolve())


def main() -> int:
    """Returns 0 if results were written, whether or not the run was gradable."""
    try:
        adapter = resolve_adapter(os.environ)
        adapter.prepare_results()
        tests_dir = Path(os.environ.get("CROSSGRADE_TESTS_DIR") or ".").resolve()
        log = InstructorLog()
        adapter.write_results(grade(adapter, tests_dir, log))
        log.write(f"Wrote {adapter.results_path}")
    except (CrossgradeError, OSError) as error:
        print(f"crossgrade: {error}", file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    exit_code = main()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    # Skip the interpreter's own shutdown. It waits for threads student code left
    # running, and exits with 120 if student code broke stdout.
    os._exit(exit_code)
