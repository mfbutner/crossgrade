"""`python -m crossgrade`: grade one submission and write the platform's results."""

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from crossgrade.adapters.base import Adapter
from crossgrade.adapters.gradescope import GradescopeAdapter
from crossgrade.adapters.prairielearn import SHARED_FILES_VARIABLE, PrairieLearnAdapter
from crossgrade.errors import CrossgradeError
from crossgrade.log import InstructorLog
from crossgrade.pipeline import grade
from crossgrade.platforms import PRAIRIELEARN
from crossgrade.bundles import PLATFORM_BUNDLES

_ADAPTERS = {adapter.platform: adapter for adapter in (GradescopeAdapter, PrairieLearnAdapter)}


def resolve_adapter(environ: Mapping[str, str]) -> Adapter:
    """Find the active platform, which is always stated and never inferred."""
    platform = environ.get("CROSSGRADE_PLATFORM")
    roots = {
        name: environ[adapter.root_variable] for name, adapter in _ADAPTERS.items()
        if environ.get(adapter.root_variable)
    }
    variables = " or ".join(adapter.root_variable for adapter in _ADAPTERS.values())
    if platform and platform not in _ADAPTERS:
        supported = " and ".join(repr(name) for name in _ADAPTERS)
        raise CrossgradeError(
            f"CROSSGRADE_PLATFORM is {platform!r}. Only {supported} are supported."
        )
    stated = {*roots, platform} if platform else {*roots}
    if len(stated) > 1:
        names = [_ADAPTERS[name].root_variable for name in roots]
        if platform:
            names.append(f"CROSSGRADE_PLATFORM={platform}")
        raise CrossgradeError(
            f"{' and '.join(names)} are set, but they are for different platforms. A run "
            "reports to only one."
        )
    if not stated:
        raise CrossgradeError(
            f"No platform is configured. None of CROSSGRADE_PLATFORM, {variables} is set.\n"
            "To run locally, set one of these to a directory that contains the submission. "
            "It is in submission/ for Gradescope and student/ for PrairieLearn. For "
            "example:\n\n"
            "    CROSSGRADE_GRADESCOPE_ROOT=fixtures/passing python -m crossgrade\n\n"
            "In an image, set CROSSGRADE_PLATFORM to gradescope or prairielearn."
        )
    (name,) = stated
    root = None
    if name in roots:
        root = _directory(_ADAPTERS[name].root_variable, roots[name])
    if name != PRAIRIELEARN:
        return _ADAPTERS[name](root)
    shared_files = None
    if root is not None and environ.get(SHARED_FILES_VARIABLE):
        shared_files = _directory(SHARED_FILES_VARIABLE, environ[SHARED_FILES_VARIABLE])
    return PrairieLearnAdapter(root, shared_files=shared_files)


def _directory(variable: str, value: str) -> Path:
    if not Path(value).is_dir():
        raise CrossgradeError(f"{variable} is {value!r}, which is not a directory.")
    return Path(value).resolve()


def main() -> int:
    """Returns 0 if results were written, whether or not the run was gradable."""
    try:
        adapter = resolve_adapter(os.environ)
        adapter.prepare_results()
        tests_dir = Path(os.environ.get("CROSSGRADE_TESTS_DIR") or ".").resolve()
        log = InstructorLog()
        adapter.write_results(grade(adapter, PLATFORM_BUNDLES[adapter.platform], tests_dir, log))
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
