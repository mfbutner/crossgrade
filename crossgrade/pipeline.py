"""Run a course's tests and turn what happened into a platform's results."""

import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

from crossgrade.adapters.base import Adapter
from crossgrade.attribution import Attributor
from crossgrade.collector import Collector
from crossgrade.course import Course
from crossgrade.log import InstructorLog
from crossgrade.programs import ProgramRunner
from crossgrade.projection.models import DataModel
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.result import RunResult
from crossgrade.bundles import PlatformBundle
from crossgrade.testcase import attach
from crossgrade.weighting import resolve_weights

# This module catches BaseException throughout, because student code can raise
# SystemExit or KeyboardInterrupt and a run must always produce a result.


def grade(adapter: Adapter, bundle: PlatformBundle, tests_dir: Path, log: InstructorLog) -> bytes:
    """Grade the submission. Always returns results, even when the run is ungradable."""
    phase = "declaration"
    try:
        course = Course(tests_dir, bundle, adapter.shared_code)
        course.load_declaration()
        # Loaded before anything else can fail, so that its ungradable chain is
        # available to report the failure.
        phase = "projections"
        projections = course.load_projections()
        run, attributor = _run(adapter, course, log)
        phase = "emit"
        return bundle.emitter.emit(_project(projections, run, attributor, log))
    except BaseException as exc:
        reason = Attributor(import_hint=adapter.import_hint).reason(exc, phase=phase)
        log.ungradable(reason)
        return adapter.emergency_results(reason)


def _run(
    adapter: Adapter, course: Course, log: InstructorLog,
) -> tuple[RunResult, Attributor]:
    attributor = Attributor(import_hint=adapter.import_hint)
    collector: Collector | None = None
    phase = "working copy"
    try:
        with adapter.working_copy() as isolation:
            attributor = Attributor(
                isolation.student_dir, import_hint=adapter.import_hint,
            )
            programs = ProgramRunner(isolation, log)
            # Exceptions are described in here, while the student's files exist.
            try:
                if not isolation.is_enforced:
                    log.write(
                        "Isolation is off, because this is a local run. Student programs "
                        "run as you and can read anything you can."
                    )
                attach(programs)
                adapter.attach_platform_input()
                phase = "import"
                tests = course.load_tests()
                phase = "weights"
                collector = Collector(resolve_weights(tests), attributor, log, programs)
                programs.start_run({type(test) for test in tests})
                phase = "run"
                unittest.TestSuite(tests).run(collector)
                return collector.run_result(), attributor
            except BaseException as exc:
                collector = collector or Collector({}, attributor, log, programs)
                collector.halt(exc, phase=phase)
                return collector.run_result(), attributor
    except BaseException as exc:
        collector = Collector({}, attributor, log)
        collector.halt(exc, phase=phase)
        return collector.run_result(), attributor


def _project(
    projections: ProjectionSet[Any], run: RunResult, attributor: Attributor,
    log: InstructorLog,
) -> Any:
    if run.gradable:
        try:
            model: DataModel = projections.normal(run)
            return model
        except BaseException as exc:
            reason = attributor.reason(exc, phase="projection")
            log.ungradable(reason)
            run = replace(run, ungradable_reason=reason)
    return projections.ungradable(run)
