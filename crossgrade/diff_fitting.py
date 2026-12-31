"""Leaves out rows of a finished diff until it is small enough to show."""

from collections.abc import Callable
from dataclasses import replace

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
    length = max(sum(len(piece.text) for piece in line.pieces)
                 for line in (row.expected, row.actual) if line)
    cut = row
    while size_of(cut) > limit and length > 8:
        length //= 2
        cut = DiffRow(expected=row.expected and _cut_line(row.expected, length),
                      actual=row.actual and _cut_line(row.actual, length))
    return cut


def _cut_line(line: DiffLine, length: int) -> DiffLine:
    """Keep the line's beginning, what is just before its first difference, and what follows."""
    difference = position = 0
    for piece in line.pieces:
        if piece.differs:
            difference = position
            break
        position += len(piece.text)
    ranges = ((0, length // 4), (max(difference - length // 4, length // 4),
                                 difference + length // 2))
    pieces: list[DiffPiece] = []
    left_out = position = 0
    for piece in line.pieces:
        end = position + len(piece.text)
        shown = position
        for start, stop in ranges:
            start, stop = max(start, position), min(stop, end)
            if start >= stop or (piece.left_out and stop - start < len(piece.text)):
                continue
            left_out += start - shown
            if left_out:
                pieces.append(DiffPiece(str(Gap(left_out)), False, left_out))
                left_out = 0
            pieces.append(replace(piece, text=piece.text[start - position:stop - position]))
            shown = stop
        left_out += piece.left_out if piece.left_out and shown == position else end - shown
        position = end
    if left_out:
        pieces.append(DiffPiece(str(Gap(left_out)), False, left_out))
    return replace(line, pieces=tuple(pieces))
