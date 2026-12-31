"""Leaves out rows of a finished diff until it is small enough to show."""

from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import replace
from itertools import accumulate

from crossgrade.excerpt import keep_around_difference
from crossgrade.result import Diff, DiffLine, DiffPiece, DiffRow, Gap

_TOO_LONG = "This comparison is too long to show all of it."


def fit_diff(diff: Diff, *, size_of: Callable[[DiffRow], int], limit: int) -> Diff:
    """Leave out rows until the sizes of the rest add up to at most `limit`.

    The first difference is always kept, although its line may be cut. The note says which
    lines are missing, including any that were missing before.
    """
    rows = diff.rows
    sizes = {id(row): size_of(row) for row in rows}
    if sum(sizes.values()) > limit:
        first = next((i for i, row in enumerate(rows) if row.differs), 0)
        difference = rows[first]
        if sizes[id(difference)] > limit:
            difference = _cut_row(difference, size_of, limit // 2)
            sizes[id(difference)] = size_of(difference)
        if sizes[id(difference)] > limit:
            rows = ()
        else:
            kept = keep_around_difference(
                rows[:first], reversed(rows[:first]), (difference, *rows[first + 1:]),
                size_of=lambda row: (sizes[id(row)],), limits=(limit,),
            )
            rows = (*kept.start, *kept.nearby, *kept.rest)
    missing = [
        f"Left out of {name}: {_listed(lines)}."
        for name, lines in (
            ("the expected output",
             _missing([row.expected for row in rows if row.expected], diff.expected_lines)),
            ("your program's output",
             _missing([row.actual for row in rows if row.actual], diff.actual_lines)),
        ) if lines
    ]
    return replace(diff, rows=rows, note=" ".join([_TOO_LONG, *missing]) if missing else diff.note)


def _missing(lines: list[DiffLine], count: int) -> list[str]:
    """Which of an output's lines aren't all there."""
    missing: list[str] = []
    following = 1
    for line in lines:
        if line.number > following:
            missing.append(_line_range(following, line.number - 1))
        if any(piece.left_out for piece in line.pieces):
            missing.append(f"part of line {line.number:,}")
        following = line.number + 1
    if following <= count:
        missing.append(_line_range(following, count))
    return missing


def _line_range(first: int, last: int) -> str:
    return f"line {first:,}" if first == last else f"lines {first:,} to {last:,}"


def _listed(items: list[str]) -> str:
    return " and ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def _cut_row(row: DiffRow, size_of: Callable[[DiffRow], int], limit: int) -> DiffRow:
    """Cut both lines until the row fits, or almost nothing is left."""
    expected = row.expected and _LongLine(row.expected)
    actual = row.actual and _LongLine(row.actual)
    length = max(line.length for line in (expected, actual) if line)
    cut, size = row, size_of(row)
    while size > limit and length > 8:
        # The size is about proportional to the length, so the first cut is usually enough.
        length = min(length * limit // size, length * 9 // 10)
        cut = DiffRow(expected=expected and expected.cut(length),
                      actual=actual and actual.cut(length))
        size = size_of(cut)
    return cut


class _LongLine:
    """A line with the positions of its pieces, so that each cut only handles what it keeps."""

    def __init__(self, line: DiffLine) -> None:
        self._line = line
        self._ends = [*accumulate(len(piece.text) for piece in line.pieces)]
        self.length = self._ends[-1] if self._ends else 0
        places = [*zip(line.pieces, [0, *self._ends], self._ends, strict=False)]
        self._difference = next((start for piece, start, _ in places if piece.differs), 0)
        self._markers = [(start, end, piece.left_out) for piece, start, end in places
                         if piece.left_out]

    def cut(self, length: int) -> DiffLine:
        """Keep the beginning, what is just before the first difference, and what follows."""
        start_end = min(length // 4, self.length)
        resumes = max(self._difference - length // 4, start_end)
        end = min(resumes + length - start_end, self.length)
        for marker_start, marker_end, _ in self._markers:  # Leave out all of one, or none.
            if marker_start < start_end < marker_end:
                start_end = marker_start
            if marker_start < resumes < marker_end:
                resumes = marker_end
            if marker_start < end < marker_end:
                end = marker_start
        end = max(end, resumes)
        pieces = self._pieces(0, start_end)
        left_out = self._left_out(start_end, resumes)
        if resumes < end:
            pieces += [*_marker(left_out), *self._pieces(resumes, end)]
            left_out = 0
        pieces += _marker(left_out + self._left_out(end, self.length))
        return replace(self._line, pieces=tuple(pieces))

    def _pieces(self, start: int, end: int) -> list[DiffPiece]:
        """The pieces between two positions. The first and last can be parts of longer ones."""
        if start >= end:
            return []
        first, last = bisect_right(self._ends, start), bisect_left(self._ends, end)
        pieces = [*self._line.pieces[first:last + 1]]
        too_long = self._ends[last] - end
        pieces[-1] = replace(pieces[-1], text=pieces[-1].text[:len(pieces[-1].text) - too_long])
        too_early = start - (self._ends[first - 1] if first else 0)
        pieces[0] = replace(pieces[0], text=pieces[0].text[too_early:])
        return pieces

    def _left_out(self, start: int, end: int) -> int:
        """How many characters of output are between two positions, or already missing there."""
        return end - start + sum(
            left_out - (marker_end - marker_start)
            for marker_start, marker_end, left_out in self._markers
            if start <= marker_start and marker_end <= end)


def _marker(left_out: int) -> list[DiffPiece]:
    return [DiffPiece(str(Gap(left_out)), False, left_out)] if left_out else []
