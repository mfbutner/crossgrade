"""Finds where a student program's output differs from the expected output, by its words.

A student decides what is compared, so all the slow work here stops at a deadline.
"""

import re
import time
from collections.abc import Hashable, Iterable, Iterator, Sequence
from itertools import groupby
from os.path import commonprefix
from typing import cast

# It has no type information.
from diff_match_patch import diff_match_patch  # pyright: ignore[reportMissingTypeStubs]

from crossgrade.result import Diff, DiffLine, DiffPiece, DiffRow

_MAX_WORD = 10_000
"""The most characters compared one by one in a word. Cleaning up the result can take time
proportional to the square of this, and has no deadline."""

_TOO_LONG = "This comparison is too long to show all of it."

type _Span = tuple[int, int]
type _Pair = tuple[int, int]
"""The positions of two things that belong together: the expected one, then the actual one."""


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + seconds

    @property
    def seconds_left(self) -> float:
        return self._end - time.monotonic()

    @property
    def passed(self) -> bool:
        return self.seconds_left <= 0

    def halfway(self) -> _Deadline:
        """For one step, so that the steps after it also get some time."""
        return _Deadline(self.seconds_left / 2)


class _Output:
    """One side of a diff, as lines and words."""

    def __init__(self, text: str) -> None:
        # Not splitlines(), which also splits at characters that editors don't count as lines.
        self.lines = [line.removesuffix("\r") for line in text.split("\n")]
        if not self.lines[-1]:
            self.lines.pop()
        self.words: list[str] = []
        self.line_of: list[int] = []
        """The line each word is on."""
        self.words_on: list[range] = []
        """The words on each line."""
        self._spans: list[_Span] = []
        for number, line in enumerate(self.lines):
            first = len(self.words)
            for match in re.finditer(r"\S+", line):
                self.words.append(match[0])
                self.line_of.append(number)
                self._spans.append(match.span())
            self.words_on.append(range(first, len(self.words)))
        self.marks: list[Sequence[_Span]] = [((0, len(word)),) for word in self.words]
        """The parts of each word to highlight. At first that is all of it."""

    def row(self, number: int) -> DiffLine:
        line, pieces, shown = self.lines[number], list[DiffPiece](), 0
        for word in self.words_on[number]:
            offset = self._spans[word][0]
            for start, end in self.marks[word]:
                if offset + start > shown:
                    pieces.append(DiffPiece(line[shown:offset + start], False))
                shown = offset + end
                pieces.append(DiffPiece(line[offset + start:shown], True))
        if shown < len(line):
            pieces.append(DiffPiece(line[shown:], False))
        return DiffLine(number=number + 1, pieces=tuple(pieces))


def compute_diff(expected: str, actual: str, *, seconds: float, max_size: int) -> Diff:
    """Compare two outputs. One that takes too long is approximate: it highlights too much.

    `max_size` limits the diff's `size`, by leaving out rows at the end.
    """
    deadline = _Deadline(seconds)
    left, right = _Output(expected), _Output(actual)
    same, different, complete = _pair_words(left, right, deadline)
    for one, other in same:
        left.marks[one] = right.marks[other] = ()
    for one, other in different:
        if deadline.passed:
            complete = False
            break
        left.marks[one], right.marks[other], compared = _compare_characters(
            left.words[one], right.words[other], deadline)
        complete = complete and compared
    partners = dict(same + different)
    rows: list[DiffRow] = []
    for row in _rows(left, right, partners):
        max_size -= row.size
        if max_size < 0:
            return Diff(rows=tuple(rows), approximate=not complete, note=_TOO_LONG)
        rows.append(row)
    return Diff(rows=tuple(rows), approximate=not complete)


def _pair_words(
    left: _Output, right: _Output, deadline: _Deadline,
) -> tuple[list[_Pair], list[_Pair], bool]:
    """The words that are the same, the ones that differ but take each other's place, and
    whether there was time to do this well."""
    shortest = min(len(left.words), len(right.words))
    start = _common(left.words, right.words, shortest)
    end = _common(left.words[::-1], right.words[::-1], shortest - start)
    same = [(word, word) for word in range(start)]
    different: list[_Pair] = []

    # Match whole lines first. A word that is on many lines is then matched on the right one.
    left_lines = _lines_between(left, start, len(left.words) - end)
    right_lines = _lines_between(right, start, len(right.words) - end)
    line_pairs, complete = _align(
        [tuple(left.words[i] for i in line) for line in left_lines],
        [tuple(right.words[i] for i in line) for line in right_lines], deadline.halfway(),
    )

    # Then match words anywhere between those lines, since one can move to another line.
    word_deadline = deadline.halfway()
    for left_block, right_block, at in _between(line_pairs, len(left_lines), len(right_lines)):
        left_words = [word for i in left_block for word in left_lines[i]]
        right_words = [word for i in right_block for word in right_lines[i]]
        pairs, in_time = _align(
            [left.words[i] for i in left_words], [right.words[i] for i in right_words],
            word_deadline,
        )
        complete = complete and in_time
        same += [(left_words[i], right_words[j]) for i, j in pairs]
        for left_gap, right_gap, _ in _between(pairs, len(left_words), len(right_words)):
            different += [(left_words[i], right_words[j])
                          for i, j in zip(left_gap, right_gap, strict=False)]
        if at is not None:
            same += zip(left_lines[at[0]], right_lines[at[1]], strict=True)

    same += [(len(left.words) - i, len(right.words) - i) for i in range(end, 0, -1)]
    return same, different, complete


def _common(left: list[str], right: list[str], most: int) -> int:
    """How many words are the same at the start, up to `most`."""
    for count in range(most):
        if left[count] != right[count]:
            return count
    return most


def _lines_between(output: _Output, start: int, end: int) -> list[list[int]]:
    """The words from `start` to `end`, grouped by their line."""
    return [list(words) for _, words in groupby(range(start, end), output.line_of.__getitem__)]


def _between(
    pairs: Iterable[_Pair], left_count: int, right_count: int,
) -> Iterator[tuple[range, range, _Pair | None]]:
    """What is unpaired before each pair, along with that pair, and then after the last one."""
    left = right = 0
    for pair in pairs:
        yield range(left, pair[0]), range(right, pair[1]), pair
        left, right = pair[0] + 1, pair[1] + 1
    yield range(left, left_count), range(right, right_count), None


def _align[T: Hashable](
    left: Sequence[T], right: Sequence[T], deadline: _Deadline,
) -> tuple[list[_Pair], bool]:
    """Pair as many equal items as possible, in order, and say whether there was time."""
    # An item on only one side can't be paired. Leaving those out makes this much faster.
    character = {item: chr(number) for number, item in enumerate({*left} & {*right})}
    left_at = [i for i, item in enumerate(left) if item in character]
    right_at = [i for i, item in enumerate(right) if item in character]
    if not character:
        return [], True
    pairs: list[_Pair] = []
    i = j = 0
    for kind, text in _run_package(
        "".join(character[left[i]] for i in left_at),
        "".join(character[right[i]] for i in right_at), deadline,
    ):
        if kind == diff_match_patch.DIFF_EQUAL:
            pairs += zip(left_at[i:i + len(text)], right_at[j:j + len(text)], strict=True)
        i += len(text) if kind != diff_match_patch.DIFF_INSERT else 0
        j += len(text) if kind != diff_match_patch.DIFF_DELETE else 0
    return pairs, not deadline.passed


def _run_package(
    left: str, right: str, deadline: _Deadline, *, clean_up: bool = False,
) -> list[tuple[int, str]]:
    package = diff_match_patch()
    # The package's timeout applies to each call, so pass a deadline instead. A timeout of 0
    # also turns off a shortcut that ignores the deadline.
    package.Diff_Timeout = 0
    diffs = cast("list[tuple[int, str]]", package.diff_main(  # pyright: ignore[reportUnknownMemberType]
        left, right, False, time.time() + deadline.seconds_left))
    if clean_up:
        package.diff_cleanupSemantic(diffs)  # pyright: ignore[reportUnknownMemberType]
    return diffs


def _compare_characters(
    left: str, right: str, deadline: _Deadline,
) -> tuple[list[_Span], list[_Span], bool]:
    """What to highlight in each of two words, and whether there was time to do this well."""
    start = len(commonprefix((left, right)))
    end = len(commonprefix((left[start:][::-1], right[start:][::-1])))
    if max(len(left), len(right)) - start - end > _MAX_WORD:
        spans = [[(start, len(word) - end)] if len(word) > start + end else []
                 for word in (left, right)]
        return spans[0], spans[1], False
    left_spans: list[_Span] = []
    right_spans: list[_Span] = []
    i = j = 0
    for kind, text in _run_package(left, right, deadline, clean_up=True):
        size = len(text)
        if kind != diff_match_patch.DIFF_INSERT:
            if kind == diff_match_patch.DIFF_DELETE:
                left_spans.append((i, i + size))
            i += size
        if kind != diff_match_patch.DIFF_DELETE:
            if kind == diff_match_patch.DIFF_INSERT:
                right_spans.append((j, j + size))
            j += size
    in_common = len(left) - sum(end - start for start, end in left_spans)
    if in_common < max(len(left), len(right)) / 3:
        # The package joins small matches between two differences, but not one at either end.
        left_spans, right_spans = [(0, len(left))], [(0, len(right))]
    return left_spans, right_spans, not deadline.passed


def _rows(left: _Output, right: _Output, partners: dict[int, int]) -> Iterator[DiffRow]:
    """Put each line beside the one that has the partner of one of its words."""
    side_by_side: list[_Pair] = []
    last = -1
    for number, words in enumerate(left.words_on):
        for word in words:
            other = right.line_of[partners[word]] if word in partners else -1
            if other > last:
                side_by_side.append((number, other))
                last = other
                break
    for left_gap, right_gap, pair in _between(side_by_side, len(left.lines), len(right.lines)):
        yield from _rows_without_partners(left, right, left_gap, right_gap)
        if pair is not None:
            yield DiffRow(expected=left.row(pair[0]), actual=right.row(pair[1]))


def _rows_without_partners(
    left: _Output, right: _Output, left_gap: range, right_gap: range,
) -> Iterator[DiffRow]:
    """Put blank lines beside blank lines, and others beside others, where possible."""
    i, j = left_gap.start, right_gap.start
    while i < left_gap.stop or j < right_gap.stop:
        has_left, has_right = i < left_gap.stop, j < right_gap.stop
        if has_left and has_right and bool(left.words_on[i]) != bool(right.words_on[j]):
            # The blank one waits for another blank one.
            has_left, has_right = bool(left.words_on[i]), bool(right.words_on[j])
        yield DiffRow(expected=left.row(i) if has_left else None,
                      actual=right.row(j) if has_right else None)
        i, j = i + has_left, j + has_right
