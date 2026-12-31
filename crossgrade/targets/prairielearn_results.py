"""The results file for our PrairieLearn element, and how it is kept small enough.

The element's README documents the format. PrairieLearn throws away a results file that is
too large, and the student then gets no grade, so this shortens the output in it instead.
"""

import base64
import json
import lzma
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any, TypedDict

from crossgrade.emit import EmitModel, to_json
from crossgrade.errors import CrossgradeError

MAX_BYTES = 1_000_000
"""PrairieLearn allows 1 MiB. Its documentation says 1 MB, so stay under the smaller one."""
MAX_UNCOMPRESSED_BYTES = 8 * 1024 * 1024
"""The most the element will decompress."""
MAX_SEARCH_SECONDS = 5
"""How long to look for the least to leave out. PrairieLearn's limit for the whole job is 30
seconds by default, and a student's output decides how slow this is."""

_LEFT_OUT = "The results were too large, so the output that belongs here was left out."
_DIFF_LEFT_OUT = (
    "The results were too large, so the differences were left out. This doesn't affect your score."
)


@dataclass(frozen=True, kw_only=True)
class Hidden:
    """Text that only an instructor sees."""

    value: str
    hidden: bool = True


class PLDiffLine(TypedDict):
    number: int
    pieces: list[str | dict[str, str]]


@dataclass(frozen=True, kw_only=True)
class PLDiff:
    lines: tuple[dict[str, PLDiffLine | None], ...]
    """`None` means that a side has no matching line, so it is written and not left out."""
    spacing_ignored: bool = True
    approximate: bool | None = None
    note: str | None = None
    hidden: bool | None = None


@dataclass(frozen=True, kw_only=True)
class PLProgramRun:
    command: str | Hidden
    stdin: str | Hidden | None = None
    stdout: str | Hidden | None = None
    stderr: str | Hidden | None = None
    explanation: str | None = None
    expected_output: str | Hidden | None = None
    diff: PLDiff | None = None


@dataclass(frozen=True, kw_only=True)
class PLTest:
    """A test, or a test group if it has `tests`."""

    name: str
    status: str
    score: float | None = None
    points: float | None = None
    max_points: float | None = None
    message: str | None = None
    program_runs: tuple[PLProgramRun, ...] | None = None
    tests: tuple[PLTest, ...] | None = None


@dataclass(frozen=True, kw_only=True)
class PLResults(EmitModel):
    """A field that is `None` is left out of the file."""

    score: float | None = None
    gradable: bool | None = None
    points: float | None = None
    max_points: float | None = None
    at_fault: str | None = None
    message: str | None = None
    traceback: str | None = None
    tests: tuple[PLTest, ...] = ()


type _Place = tuple[int, ...]
"""Where a test is: its position, or its group's position and then its own."""


def to_bytes(results: PLResults) -> bytes:
    """The results file, shortened only as much as it has to be."""
    whole = _encode(results)
    if whole is not None:
        return whole
    deadline = time.monotonic() + MAX_SEARCH_SECONDS
    diffs = _largest_diffs_first(results)
    without_diffs = _cut_least(
        len(diffs), lambda count: _remove_diffs(results, diffs[:count]), deadline)
    if without_diffs is not None:
        return without_diffs
    results = _remove_diffs(results, diffs)
    outputs = {
        place: test for place, test in _places(results)
        if test.message is not None or test.program_runs is not None
    }
    largest_first = sorted(outputs, key=lambda place: _size(outputs[place]), reverse=True)
    *others, smallest = largest_first or [()]
    without = {place: _replace_output(outputs[place], _LEFT_OUT) for place in others}

    # The last output isn't removed, because its beginning always fits.
    shortened = _cut_least(
        len(others), lambda count: _put(results, {p: without[p] for p in others[:count]}),
        deadline,
    )
    if shortened is None and smallest:
        last = outputs[smallest]
        runs = last.program_runs or ()
        shortened = _cut_least(len(runs), lambda count: _put(results, without | {
            smallest: last if count == 0 else _replace_output(
                last, f"The results were too large, so only the first {len(runs) - count} of "
                f"{len(runs)} student programs are shown.\n\n{last.message or ''}".rstrip(),
                runs[:len(runs) - count],
            ),
        }), deadline)
    if shortened is None:
        raise CrossgradeError(
            f"The results are over {MAX_BYTES:,} bytes even without any test's output. "
            "Use fewer tests, or shorter names."
        )
    return shortened


def _largest_diffs_first(results: PLResults) -> list[tuple[_Place, int]]:
    """Where each diff is: its test, and the position of its program run in that test."""
    sizes = {
        (place, index): len(json.dumps(run.diff.lines))
        for place, test in _places(results)
        for index, run in enumerate(test.program_runs or ())
        if run.diff is not None and run.diff.lines
    }
    return sorted(sizes, key=sizes.__getitem__, reverse=True)


def _remove_diffs(results: PLResults, diffs: list[tuple[_Place, int]]) -> PLResults:
    """Put a note in place of each of these."""
    chosen = set(diffs)
    return _put(results, {
        place: replace(test, program_runs=tuple(
            replace(run, diff=replace(run.diff, lines=(), approximate=None, note=_DIFF_LEFT_OUT))
            if run.diff is not None and (place, index) in chosen else run
            for index, run in enumerate(test.program_runs)
        ))
        for place, test in _places(results) if test.program_runs is not None
    })


def _cut_least(
    most: int, cut: Callable[[int], PLResults], deadline: float,
) -> bytes | None:
    """The first of `cut(1)`, `cut(2)` and so on that fits, or `None` if `cut(most)` doesn't.

    The caller already knows that `cut(0)` doesn't fit. Compressing takes seconds when the
    results are this large, so this doesn't try them all. After the deadline it settles for
    the best so far, which may leave out more than it has to.
    """
    best = _encode(cut(most)) if most > 0 else None
    if best is None:
        return None
    too_large, fits = 0, most
    while fits - too_large > 1 and time.monotonic() < deadline:
        middle = (too_large + fits) // 2
        encoded = _encode(cut(middle))
        if encoded is None:
            too_large = middle
        else:
            fits, best = middle, encoded
    return best


def _encode(results: PLResults) -> bytes | None:
    """The file as it would be written, compressed if needed, or `None` if it is too large."""
    content = fields(results)
    plain = to_json(content)
    if len(plain) <= MAX_BYTES:
        return plain
    if len(plain) > MAX_UNCOMPRESSED_BYTES:
        return None
    # PrairieLearn reads these itself, so they can't be compressed.
    outside = {name: content[name] for name in ("score", "gradable") if name in content}
    # The default preset can take over 10 seconds here. This one takes 1 to 3.
    packed = to_json(outside | {
        "encoding": "lzma+base64",
        "data": base64.b64encode(lzma.compress(plain, preset=0)).decode(),
    })
    return packed if len(packed) <= MAX_BYTES else None


def fields(value: PLResults | PLTest) -> dict[str, Any]:
    """What is written, without the fields that are `None`."""
    return asdict(value, dict_factory=lambda items: {
        name: item for name, item in items if item is not None
    })


def _size(test: PLTest) -> int:
    return len(json.dumps(fields(replace(test, tests=None))))


def _places(results: PLResults) -> list[tuple[_Place, PLTest]]:
    places: list[tuple[_Place, PLTest]] = []
    for index, test in enumerate(results.tests):
        places.append(((index,), test))
        places += [((index, inner), each) for inner, each in enumerate(test.tests or ())]
    return places


def _replace_output(
    test: PLTest, message: str, runs: tuple[PLProgramRun, ...] = (),
) -> PLTest:
    return replace(test, message=message, program_runs=runs or None)


def _put(results: PLResults, changed: Mapping[_Place, PLTest]) -> PLResults:
    tests: list[PLTest] = []
    for index, original in enumerate(results.tests):
        test = changed.get((index,), original)
        if original.tests is not None:
            test = replace(test, tests=tuple(
                changed.get((index, inner), each) for inner, each in enumerate(original.tests)
            ))
        tests.append(test)
    return replace(results, tests=tuple(tests))
