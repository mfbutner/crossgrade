"""Records what each test did, and stops the run when it can't be graded."""

import inspect
import unittest
from collections.abc import Mapping
from dataclasses import replace
from types import CodeType, FunctionType, MethodType, TracebackType
from typing import Any, override

from crossgrade.attribution import Attributor, full_traceback
from crossgrade.current_test import running_test, score_set_by
from crossgrade.errors import CrossgradeError, UngradableError
from crossgrade.log import InstructorLog
from crossgrade.messages import describe_programs
from crossgrade.programs import ProgramRunner
from crossgrade.result import (
    Failure,
    ProgramRun,
    RunResult,
    Status,
    TestCaseResult,
    UngradableReason,
)

type ExcInfo = (
    tuple[type[BaseException], BaseException, TracebackType] | tuple[None, None, None]
)


class Collector(unittest.TestResult):
    def __init__(
        self, weights: Mapping[str, float], attributor: Attributor, log: InstructorLog,
        programs: ProgramRunner | None = None,
    ) -> None:
        super().__init__()
        self._weights = weights
        self._attributor = attributor
        self._log = log
        self._programs = programs
        self._tests: list[TestCaseResult] = []
        self._reason: UngradableReason | None = None
        # The running test's outcome. `None` until unittest reports one.
        self._status: Status | None = None
        self._failure: Failure | None = None
        self._interrupted: tuple[ProgramRun, ...] = ()

    def run_result(self) -> RunResult:
        return RunResult(tests=tuple(self._tests), ungradable_reason=self._reason)

    def halt(self, exc: BaseException, *, phase: str, where: str | None = None) -> None:
        """Stop the run. Only the first problem is reported to the platform."""
        reason = self._attributor.reason(exc, phase=phase, where=where)
        reason = replace(reason, earlier_failure=self._failure)
        if self._programs is not None:
            reason = replace(reason, programs_leading_to_it=(
                self._interrupted or self._programs.leading_to_problem()
            ))
        self._log.ungradable(reason)
        if self._reason is None:
            self._reason = reason
        self.stop()

    @override
    def startTest(self, test: unittest.TestCase) -> None:
        super().startTest(test)
        self._status = None
        self._failure = None
        running_test.start()
        if self._programs is not None:
            self._programs.start_test()
        self._log.write(f"Running {test.id()}")

    @override
    def addSuccess(self, test: unittest.TestCase) -> None:
        self._status = Status.PASSED

    @override
    def addFailure(self, test: unittest.TestCase, err: ExcInfo) -> None:
        self._raised(test, err)

    @override
    def addError(self, test: unittest.TestCase, err: ExcInfo) -> None:
        self._raised(test, err)

    @override
    def addSkip(self, test: unittest.TestCase, reason: str) -> None:
        self._unsupported(test, f"Skipping a test isn't supported yet (skipped: {reason}).")

    @override
    def addExpectedFailure(self, test: unittest.TestCase, err: ExcInfo) -> None:
        self._unsupported(test, "Expected failures aren't supported yet.")

    @override
    def addUnexpectedSuccess(self, test: unittest.TestCase) -> None:
        self._unsupported(test, "Expected failures aren't supported yet.")

    @override
    def stopTest(self, test: unittest.TestCase) -> None:
        super().stopTest(test)
        cur_test = running_test.finish()
        score_set = score_set_by(cur_test)
        score = score_set
        if score is None:
            score = 1.0 if self._status is Status.PASSED else 0.0
        if self._status is Status.PASSED and score < 1.0:
            self._status = Status.FAILED
        class_programs, own_programs = (
            self._programs.finish_test(passed=self._status is Status.PASSED)
            if self._programs is not None else ((), ())
        )
        if self._status is None:
            # An exception such as KeyboardInterrupt reaches `halt` only after this.
            self._interrupted = (*class_programs, *own_programs)
        passed = self._status is Status.PASSED and self._reason is None
        # The class's were logged when they ran, but without what this test expected.
        unlogged = [run for run in class_programs if run.expected is not None]
        unlogged += [run for run in own_programs if not passed or run.expected is not None]
        if unlogged:
            self._log.write(describe_programs(unlogged, for_instructor=True))
        if cur_test.message:  # The results may have it shortened, or not at all.
            self._log.write(f"Message to the student:\n{cur_test.message}")
        # A test that stopped the run didn't finish, so it has no result.
        if self._status is None or self._reason is not None:
            return
        self._log.write(
            f"  {self._status}"
            + (f", with a score of {score:g}" if score_set is not None else "")
        )
        self._tests.append(TestCaseResult(
            name=method_name(test),
            test_class=test.id().rpartition(".")[0],
            weight=self._weights[test.id()],
            score=score,
            status=self._status,
            message=cur_test.message,
            failure=self._failure,
            class_programs=class_programs,
            own_programs=own_programs,
        ))
        self._failure = None

    def _raised(self, test: unittest.TestCase, err: ExcInfo) -> None:
        exc = err[1]
        assert exc is not None
        if self._fails_only_this_test(test, exc):
            self._log.write(full_traceback(exc))
            self._status = Status.FAILED
            self._failure = self._attributor.failure(exc)
        else:
            self.halt(exc, phase=_phase(test), where=test.id())

    def _fails_only_this_test(self, test: unittest.TestCase, exc: BaseException) -> bool:
        if isinstance(exc, (UngradableError, CrossgradeError)):
            return False
        # unittest reports a failure in setUp against the same test and through
        # the same callback, so only the traceback tells them apart.
        if not any(self._attributor.raised_in(exc, code) for code in _body_code(test)):
            return False
        return isinstance(exc, AssertionError) or self._attributor.involves_student_code(exc)

    def _unsupported(self, test: unittest.TestCase, message: str) -> None:
        self.halt(CrossgradeError(message), phase=_phase(test), where=test.id())


def method_name(test: unittest.TestCase) -> str:
    return test.id().rpartition(".")[2]


def _body_code(test: Any) -> list[CodeType]:
    """The code of a test's own method, without the wrappers around it.

    A wrapper such as `mock.patch` can share its code with a wrapped `setUp`, so
    finding it in a traceback doesn't show that the test itself was running.
    """
    if not isinstance(test, unittest.TestCase):
        return []  # A placeholder for setUpClass and similar hooks.
    method = getattr(test, method_name(test), None)
    if isinstance(method, MethodType):
        method = method.__func__
    body = inspect.unwrap(method) if callable(method) else None
    return [body.__code__] if isinstance(body, FunctionType) else []


def _phase(test: object) -> str:
    if isinstance(test, unittest.TestCase):
        return "test"
    hook = str(test).partition(" ")[0]
    known = ("setUpClass", "tearDownClass", "setUpModule", "tearDownModule")
    return hook if hook in known else "unknown"
