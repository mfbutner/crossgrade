"""Finds where a student program's output differs from the expected output, by its words.

A student decides what is compared, so all the slow work here stops at a deadline.
"""

import re
import time
from collections.abc import Hashable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import groupby
from typing import cast, override

# It has no type information.
from diff_match_patch import diff_match_patch  # pyright: ignore[reportMissingTypeStubs]

from crossgrade.comparison import common_start
from crossgrade.diff_fitting import fit_diff
from crossgrade.result import (
    Comparison,
    Diff,
    DiffLine,
    DiffPiece,
    DiffRow,
    Excerpt,
    Gap,
)

_MAX_WORD = 10_000
"""The most characters compared one by one in a word. Between two looks at the deadline, cleaning
up the result can take time proportional to the square of this. For 10,000, that is 0.1 seconds."""

type _Span = tuple[int, int]
type _Pair = tuple[int, int]
"""The positions of two things that belong together: the expected one, then the actual one."""


@dataclass(frozen=True, kw_only=True)
class _Matched:
    same: list[_Pair]
    """Words that are the same."""
    different: list[_Pair]
    """Words that differ but take each other's place."""
    lines: list[_Pair]
    """Whole lines with the same words, to show side by side."""
    complete: bool
    """Whether there was time to do this well."""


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

    def __init__(self, excerpt: Excerpt, words_before: int) -> None:
        self.excerpt = excerpt
        self.lines: list[str] = []
        self.words: list[str] = []
        self.line_of: list[int] = []
        """The line each word is on."""
        self.words_on: list[range] = []
        """The words on each line."""
        self.dropped: set[int] = set()
        """Lines not to show, because what belongs beside them was left out."""
        self._spans: list[_Span] = []
        self._gaps: list[list[tuple[int, int, int]]] = []
        """Where each line says that something is missing, and how many characters."""
        numbers: list[int] = []
        for index, line in enumerate(excerpt.lines):
            text, first, gaps = "", len(self.words), list[tuple[int, int, int]]()
            for part in line.parts:
                if isinstance(part, Gap):
                    marker = str(part)
                    gaps.append((len(text), len(text) + len(marker), part.characters))
                    text += marker
                    continue
                for number, match in enumerate(re.finditer(r"\S+", part.text), part.first_word):
                    self.words.append(match[0])
                    self.line_of.append(index)
                    self._spans.append((len(text) + match.start(), len(text) + match.end()))
                    numbers.append(number)
                text += part.text
            self.lines.append(text)
            self._gaps.append(gaps)
            self.words_on.append(range(first, len(self.words)))
        self.start = sum(number < words_before for number in numbers)
        """The first word that differs from the other side's, or the end."""
        if numbers[self.start:self.start + 2] == [words_before] * 2:
            self.start += 1  # Its middle was left out, and the difference is in its second half.
        self.position_of = {number: i for i, number in enumerate(numbers[:self.start])}
        """Where each word before the difference is, by its place in the whole output."""
        self.marks: list[Sequence[_Span]] = [
            () if i < self.start else ((0, len(word)),) for i, word in enumerate(self.words)]
        """The parts of each word to highlight. At first that is all of it, from `start` on."""

    def row(self, index: int, max_pieces: int) -> DiffLine:
        """A line to show. Its first `max_pieces` pieces reach past the first difference, because
        everything before that is in one piece or, after a cut, a few."""
        line, pieces, shown = self.lines[index], list[DiffPiece](), 0
        special = [(self._spans[word][0] + start, self._spans[word][0] + end, 0)
                   for word in self.words_on[index] for start, end in self.marks[word]]
        for start, end, left_out in sorted(special + self._gaps[index]):
            if len(pieces) >= max_pieces:
                rest = len(line) - shown + sum(
                    characters - (gap_end - gap_start)
                    for gap_start, gap_end, characters in self._gaps[index] if gap_start >= shown)
                pieces.append(DiffPiece(str(Gap(rest)), False, rest))
                shown = len(line)
                break
            if start > shown:
                pieces.append(DiffPiece(line[shown:start], False))
            pieces.append(DiffPiece(line[start:end], not left_out, left_out))
            shown = end
        if shown < len(line):
            pieces.append(DiffPiece(line[shown:], False))
        return DiffLine(number=self.excerpt.lines[index].number, pieces=tuple(pieces))


def compute_diff(comparison: Comparison, *, seconds: float, max_size: int) -> Diff:
    """Compare two outputs. A diff that takes too long is approximate: it highlights too much.

    With the longest outputs, reading them and making the rows can take a few tenths of a second
    more than a very small `seconds`.
    `max_size` limits the diff's `size`.
    """
    whole_time = _Deadline(seconds)
    left = _Output(comparison.expected, comparison.words_before)
    right = _Output(comparison.actual, comparison.words_before)
    # Making the rows can't stop early. It takes about as long as this did, so leave that much time.
    deadline = _Deadline(2 * whole_time.seconds_left - seconds)
    matched = _pair_words(left, right, deadline)
    complete = matched.complete
    for one, other in matched.same:
        left.marks[one] = right.marks[other] = ()
    for one, other in matched.different:
        if deadline.passed:
            complete = False
            break
        left.marks[one], right.marks[other], compared = (
            _compare_cut_words(left, right, deadline)
            if (one, other) == (left.start, right.start) and _cuts_word(left, right)
            else _compare_characters(left.words[one], right.words[other], deadline)
        )
        complete = complete and compared
    pairs = matched.same + matched.different
    _drop_lines_without_partners(left, right, pairs)
    diff = fit_diff(
        Diff(
            rows=tuple(_until_full(
                _rows(left, right, dict(pairs), matched.lines, max_size), max_size)),
            approximate=not complete,
            expected_lines=left.excerpt.line_count, actual_lines=right.excerpt.line_count,
        ),
        size_of=lambda row: row.size, limit=max_size,
    )
    return diff if diff.rows or diff.note else replace(diff, note="Both outputs are empty.")


def _pair_words(
    left: _Output, right: _Output, deadline: _Deadline,
) -> _Matched:
    """Match the words of the two outputs, in order."""
    same = [(word, right.position_of[number]) for number, word in left.position_of.items()
            if number in right.position_of]
    different: list[_Pair] = []
    left_start, right_start = left.start, right.start
    if _cuts_word(left, right):
        # What is left of these words can't be matched with any others.
        different.append((left_start, right_start))
        left_start, right_start = left_start + 1, right_start + 1
    # If one output was cut, words near the end of the other can have no partner. Ignore about
    # as many, or repeated words would be matched with the wrong ones.
    left_stop, right_stop = len(left.words), len(right.words)
    if right.excerpt.more_words:
        left_stop = min(left_stop, left_start + len(right.words) - right_start)
    if left.excerpt.more_words:
        right_stop = min(right_stop, right_start + len(left.words) - left_start)
    end = _common(left.words[left_start:left_stop][::-1], right.words[right_start:right_stop][::-1])

    # Match whole lines first. A word that is on many lines is then matched on the right one.
    left_lines = _lines_between(left, left_start, left_stop - end)
    right_lines = _lines_between(right, right_start, right_stop - end)
    line_pairs, complete = _align(
        [tuple(left.words[i] for i in line) for line in left_lines],
        [tuple(right.words[i] for i in line) for line in right_lines], deadline.halfway(),
    )

    # Then match words anywhere between those lines, since one can move to another line.
    pairs: list[_Pair] = []
    unmatched: list[_Pair] = []
    word_deadline = deadline.halfway()
    for left_block, right_block, at in _between(line_pairs, len(left_lines), len(right_lines)):
        found, others, in_time = _match_words(
            left, right, [word for i in left_block for word in left_lines[i]],
            [word for i in right_block for word in right_lines[i]], word_deadline,
        )
        complete = complete and in_time
        pairs += found
        unmatched += others
        if at is not None:
            pairs += zip(left_lines[at[0]], right_lines[at[1]], strict=True)

    # A word can also move past one of those lines. Then more words match without them.
    left_words = range(left_start, left_stop - end)
    right_words = range(right_start, right_stop - end)
    if complete and line_pairs and _has_same_word_unpaired(
        left, right, left_words, right_words, pairs,
    ):
        found, others, complete = _match_words(
            left, right, left_words, right_words, deadline.halfway())
        if len(found) > len(pairs):
            pairs, unmatched = found, others

    return _Matched(
        same=same + pairs + [(left_stop - i, right_stop - i) for i in range(end, 0, -1)],
        different=different + unmatched,
        lines=[
            (left.line_of[one[0]], right.line_of[other[0]])
            for one, other in ((left_lines[i], right_lines[j]) for i, j in line_pairs)
            if left.words_on[left.line_of[one[0]]].start == one[0]
            and right.words_on[right.line_of[other[0]]].start == other[0]
        ],
        complete=complete,
    )


def _match_words(
    left: _Output, right: _Output, left_words: Sequence[int], right_words: Sequence[int],
    deadline: _Deadline,
) -> tuple[list[_Pair], list[_Pair], bool]:
    """Which of these words are the same, which others take each other's place, and whether there
    was time to do this well."""
    pairs, complete = _align(
        [left.words[i] for i in left_words], [right.words[i] for i in right_words], deadline)
    different = [
        (left_words[i], right_words[j])
        for left_gap, right_gap, _ in _between(pairs, len(left_words), len(right_words))
        for i, j in zip(left_gap, right_gap, strict=False)
    ]
    return [(left_words[i], right_words[j]) for i, j in pairs], different, complete


def _has_same_word_unpaired(
    left: _Output, right: _Output, left_words: range, right_words: range, pairs: list[_Pair],
) -> bool:
    """Whether both have some word left over. If not, no other pairs could match more words."""
    paired_left, paired_right = {one for one, _ in pairs}, {other for _, other in pairs}
    left_over = {left.words[i] for i in left_words if i not in paired_left}
    return any(right.words[i] in left_over for i in right_words if i not in paired_right)


def _cuts_word(left: _Output, right: _Output) -> bool:
    """Whether both have a first word that differs, and part of either was left out."""
    return (left.start < len(left.words) and right.start < len(right.words)
            and (left.excerpt.cuts_word or right.excerpt.cuts_word))


def _common(left: list[str], right: list[str]) -> int:
    """How many words are the same at the start."""
    count = 0
    for one, other in zip(left, right, strict=False):
        if one != other:
            break
        count += 1
    return count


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


class _OutOfTime(Exception):
    pass


class _TimedList[T](list[T]):
    """Raises `_OutOfTime` after the deadline, when something asks for its length."""

    def __init__(self, items: Iterable[T], deadline: _Deadline) -> None:
        super().__init__(items)
        self._deadline = deadline

    @override
    def __len__(self) -> int:
        if self._deadline.passed:
            raise _OutOfTime
        return super().__len__()


def _run_package(left: str, right: str, deadline: _Deadline) -> list[tuple[int, str]]:
    package = diff_match_patch()
    # The package's timeout applies to each call, so pass a deadline instead. A timeout of 0
    # also turns off a shortcut that ignores the deadline.
    package.Diff_Timeout = 0
    diffs = cast("list[tuple[int, str]]", package.diff_main(  # pyright: ignore[reportUnknownMemberType]
        left, right, False, time.time() + deadline.seconds_left))
    return diffs


def _clean_up(diffs: list[tuple[int, str]], deadline: _Deadline) -> list[tuple[int, str]]:
    """Join differences that have little between them.

    The package takes no deadline for this, and its time can grow with the square of the number
    of differences. Every loop there that can run so long checks the length of the list first.
    """
    timed = _TimedList(diffs, deadline)
    diff_match_patch().diff_cleanupSemantic(timed)  # pyright: ignore[reportUnknownMemberType]
    return [*timed]


def _compare_cut_words(
    left: _Output, right: _Output, deadline: _Deadline,
) -> tuple[list[_Span], list[_Span], bool]:
    """What to highlight in the first words that differ, if part of either was left out."""
    left_at, right_at = left.excerpt.differs_at, right.excerpt.differs_at
    left_word, right_word = left.words[left.start][left_at:], right.words[right.start][right_at:]
    # Characters past the end of what was kept of the other word may not be differences.
    left_size, right_size = len(left_word), len(right_word)
    if left.excerpt.cuts_word_end:
        right_word = right_word[:left_size]
    if right.excerpt.cuts_word_end:
        left_word = left_word[:right_size]
    left_spans, right_spans, complete = _compare_characters(left_word, right_word, deadline)
    return ([(start + left_at, end + left_at) for start, end in left_spans],
            [(start + right_at, end + right_at) for start, end in right_spans], complete)


def _compare_characters(
    left: str, right: str, deadline: _Deadline,
) -> tuple[list[_Span], list[_Span], bool]:
    """What to highlight in each of two words, and whether there was time to do this well."""
    start = common_start(left, right)
    end = common_start(left[start:][::-1], right[start:][::-1])
    left_spans, right_spans = (
        [(start, len(word) - end)] if len(word) > start + end else [] for word in (left, right))
    if max(len(left), len(right)) - start - end > _MAX_WORD:
        return left_spans, right_spans, False
    try:
        diffs = _clean_up(_run_package(left, right, deadline), deadline)
    except _OutOfTime:
        complete = False
    else:
        complete = not deadline.passed
        left_spans, right_spans = _changes(diffs)
    in_common = len(left) - sum(end - start for start, end in left_spans)
    if in_common < max(len(left), len(right)) / 3:
        # The package joins small matches between two differences, but not one at either end.
        left_spans, right_spans = [(0, len(left))], [(0, len(right))]
    return left_spans, right_spans, complete


def _changes(diffs: list[tuple[int, str]]) -> tuple[list[_Span], list[_Span]]:
    """Where the characters are that are on only one side."""
    left_spans: list[_Span] = []
    right_spans: list[_Span] = []
    i = j = 0
    for kind, text in diffs:
        size = len(text)
        if kind != diff_match_patch.DIFF_INSERT:
            if kind == diff_match_patch.DIFF_DELETE:
                left_spans.append((i, i + size))
            i += size
        if kind != diff_match_patch.DIFF_DELETE:
            if kind == diff_match_patch.DIFF_INSERT:
                right_spans.append((j, j + size))
            j += size
    return left_spans, right_spans


def _drop_lines_without_partners(left: _Output, right: _Output, pairs: list[_Pair]) -> None:
    """Don't show lines that seem to differ only because the other side's were left out."""
    paired = ({one for one, _ in pairs}, {other for _, other in pairs})
    unknown: list[list[int]] = []
    for output, with_partner, other in ((left, paired[0], right), (right, paired[1], left)):
        unknown.append([
            line for line, words in enumerate(output.words_on)
            if words and words[-1] < output.start and with_partner.isdisjoint(words)
        ])
        if not other.excerpt.more_words:
            continue
        after = max(with_partner, default=-1) + 1
        for word in range(max(after, output.start), len(output.words)):
            output.marks[word] = ()
        if after < len(output.words):
            line = output.line_of[after]
            line += output.words_on[line].start < after
            output.dropped.update(range(line, len(output.lines)))
    # Each side was cut in a slightly different place. If only one was cut, the other's lines
    # are shown with nothing beside them.
    if all(unknown):
        left.dropped.update(unknown[0])
        right.dropped.update(unknown[1])


def _until_full(rows: Iterable[DiffRow], max_size: int) -> Iterator[DiffRow]:
    """Stop after more rows than fit from the first difference on, since no more can be shown."""
    size = 0
    for row in rows:
        yield row
        if size or row.differs:
            size += row.size
        if size > max_size:
            return


def _rows(
    left: _Output, right: _Output, partners: dict[int, int], same_lines: list[_Pair],
    max_pieces: int,
) -> Iterator[DiffRow]:
    """Put lines that are the same side by side. Between those, put each line beside the one that
    has the partner of one of its words."""
    side_by_side: list[_Pair] = []
    last = -1
    for left_gap, right_gap, pair in _between(same_lines, len(left.lines), len(right.lines)):
        for number in left_gap:
            others = (right.line_of[partners[word]] for word in left.words_on[number]
                      if word in partners)
            other = next((line for line in others if last < line < right_gap.stop), None)
            if other is not None:
                side_by_side.append((number, other))
                last = other
        if pair is not None:
            side_by_side.append(pair)
            last = pair[1]
    for left_gap, right_gap, pair in _between(side_by_side, len(left.lines), len(right.lines)):
        yield from _rows_without_partners(
            left, right, [line for line in left_gap if line not in left.dropped],
            [line for line in right_gap if line not in right.dropped], max_pieces,
        )
        if pair is not None:
            yield DiffRow(expected=left.row(pair[0], max_pieces),
                          actual=right.row(pair[1], max_pieces))


def _rows_without_partners(
    left: _Output, right: _Output, left_lines: Sequence[int], right_lines: Sequence[int],
    max_pieces: int,
) -> Iterator[DiffRow]:
    """Put blank lines beside blank lines, and others beside others, where possible."""
    i = j = 0
    while i < len(left_lines) or j < len(right_lines):
        one = left_lines[i] if i < len(left_lines) else None
        other = right_lines[j] if j < len(right_lines) else None
        if one is not None and other is not None and (
            bool(left.words_on[one]) != bool(right.words_on[other])
        ):
            # The blank one waits for another blank one.
            if left.words_on[one]:
                other = None
            else:
                one = None
        yield DiffRow(expected=None if one is None else left.row(one, max_pieces),
                      actual=None if other is None else right.row(other, max_pieces))
        i, j = i + (one is not None), j + (other is not None)
