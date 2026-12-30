"""Loads a course's `platforms/` package (ADR 0011)."""

import importlib
import inspect
import sys
import unittest
from collections.abc import Iterator
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

from crossgrade.collector import method_name
from crossgrade.errors import CrossgradeError
from crossgrade.projection.projection_set import ProjectionSet
from crossgrade.bundles import PlatformBundle
from crossgrade.testcase import CrossgradeTestCase

COMMON = "common"


class Course:
    """The parts of a course that belong to one active platform."""

    def __init__(self, tests_dir: Path, bundle: PlatformBundle, shared_code: Path | None) -> None:
        """`shared_code` is another directory the course's code may import from."""
        self._tests_dir = tests_dir
        self._bundle = bundle
        self._shared_code = shared_code
        self._platforms_dir = tests_dir / "platforms"
        self._platform = bundle.platform

    def load_declaration(self) -> None:
        """Import `platforms/__init__.py` and check it against the directories present."""
        if not (self._platforms_dir / "__init__.py").is_file():
            raise CrossgradeError(
                f"There is no platforms/__init__.py in {self._tests_dir}. Run Crossgrade "
                "from the directory containing platforms/, or set CROSSGRADE_TESTS_DIR "
                "to it."
            )
        sys.path.insert(0, str(self._tests_dir))
        if self._shared_code is not None:
            # Last, so that a shared file can't replace a module of the same name.
            sys.path.append(str(self._shared_code))
        module = importlib.import_module("platforms")
        enums = [
            value for value in vars(module).values()
            if isinstance(value, type) and issubclass(value, StrEnum)
            and value.__module__ == module.__name__
        ]
        if len(enums) != 1:
            raise CrossgradeError(
                "platforms/__init__.py must define exactly one StrEnum naming the "
                f"platforms this course supports. It defines {len(enums)}."
            )
        declared = [str(member) for member in enums[0]]
        supported = ", ".join(declared) or "nothing"
        if self._platform not in declared:
            raise CrossgradeError(
                f"The active platform is {self._platform}, but this course declares "
                f"support for: {supported}."
            )
        for path in sorted(self._platforms_dir.iterdir()):
            ignored = path.name.startswith(".") or path.name == "__pycache__"
            if path.is_dir() and not ignored and path.name not in (COMMON, *declared):
                raise CrossgradeError(
                    f"platforms/{path.name}/ is not a declared platform, so its tests "
                    f"would never run. This course declares support for: {supported}. "
                    "Rename the directory, or add it to platforms/__init__.py."
                )

    def load_projections(self) -> ProjectionSet[Any]:
        usual = (
            "It usually contains:\n\n"
            f"    from crossgrade import {self._bundle.factory}\n\n"
            f"    PROJECTIONS = {self._bundle.factory}(max_points=100)\n\n"
            "where max_points is what the assignment is out of."
        )
        name = f"platforms/{self._platform}/projections.py"
        if not (self._tests_dir / name).is_file():
            if self._bundle.default_projections is not None:
                return self._bundle.default_projections
            raise CrossgradeError(f"{name} is missing. {usual}")
        module = importlib.import_module(f"platforms.{self._platform}.projections")
        if not hasattr(module, "PROJECTIONS"):
            raise CrossgradeError(f"{name} doesn't define PROJECTIONS. {usual}")
        projections: Any = module.PROJECTIONS
        if not isinstance(projections, ProjectionSet):
            raise CrossgradeError(
                f"PROJECTIONS in {name} must be a ProjectionSet, not "
                f"{type(projections).__name__}. {usual}"
            )
        return cast(ProjectionSet[Any], projections)

    def load_tests(self) -> list[CrossgradeTestCase]:
        """Import the common tests, then the active platform's.

        This doesn't use `unittest` discovery, which skips a directory that has no
        `__init__.py` and hides the original exception when an import fails.
        """
        tests: list[CrossgradeTestCase] = []
        for directory in (COMMON, self._platform):
            for path in sorted((self._platforms_dir / directory / "tests").rglob("test*.py")):
                tests.extend(self._load_module(path))
        return tests

    def _load_module(self, path: Path) -> Iterator[CrossgradeTestCase]:
        name = ".".join(path.relative_to(self._tests_dir).with_suffix("").parts)
        try:
            module = importlib.import_module(name)
        except unittest.SkipTest as skip:
            raise CrossgradeError(
                f"Skipping a test isn't supported yet ({name} skipped: {skip})."
            ) from skip
        for test in _flatten(unittest.TestLoader().loadTestsFromModule(module)):
            # The placeholder unittest substitutes when a module's load_tests fails.
            failed_load: BaseException | None = getattr(test, "_exception", None)
            if type(test).__name__ == "_FailedTest" and failed_load is not None:
                raise failed_load
            if not isinstance(test, CrossgradeTestCase):
                raise CrossgradeError(
                    f"{test.id()} must be a method of a CrossgradeTestCase subclass, "
                    f"but its class is a {type(test).__mro__[1].__name__}."
                )
            _check_body_runs(test)
            yield test


def _flatten(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


def _check_body_runs(test: CrossgradeTestCase) -> None:
    """Reject a test that would pass because calling it doesn't run its body."""
    method = getattr(test, method_name(test))
    is_awaited = isinstance(test, unittest.IsolatedAsyncioTestCase)
    if inspect.iscoroutinefunction(method) and not is_awaited:
        raise CrossgradeError(
            f"{test.id()} is async, so its body would never run. Add "
            "unittest.IsolatedAsyncioTestCase to its class's bases, after CrossgradeTestCase."
        )
    if inspect.isgeneratorfunction(method) or inspect.isasyncgenfunction(method):
        raise CrossgradeError(
            f"{test.id()} contains a yield, so its body would never run."
        )
