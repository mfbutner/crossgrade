"""Shortens what a diff covers, so that a student sees how their output first went wrong.

Everything through the first difference is kept, then as much after it as fits. If there is
too much before the difference, the middle of that is left out.
"""

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from crossgrade.comparison import Difference, Side
from crossgrade.result import Comparison, Excerpt, Gap, LinePart, OutputLine

MAX_LINES = 2_000
MAX_CHARACTERS = 200_000
"""The most of each output that a diff covers."""
_CHUNK = 1_000
"""A line longer than this can be cut, at a multiple of this many characters."""
_NOT_SPACE = re.compile(r"\S")

type Size = tuple[int, ...]
"""How much something takes of each limit."""


@dataclass(frozen=True, kw_only=True)
class Kept[T]:
    start: list[T]
    """From the beginning on."""
    nearby: list[T]
    """What comes just before the difference. It is empty if `start` reaches that far."""
    rest: list[T]
    """From the difference on."""


def keep_around_difference[T](
    before: Iterable[T], before_reversed: Iterable[T], after: Iterable[T], *,
    size_of: Callable[[T], Size], limits: Size,
) -> Kept[T]:
    """Choose what to show when not everything fits.

    `after` starts with the first difference, which is always kept, so it must be within
    `limits` by itself. This reads no more than it needs, because an output can have millions
    of lines.
    """
    remaining = iter(after)
    difference = list(_next_of(remaining))
    start, left, all_fit = _take(before, size_of, limits)
    needed, left_after, fits = _take(difference, size_of, left)
    if all_fit and fits:
        return Kept(start=start, nearby=[], rest=needed + _take(remaining, size_of, left_after)[0])

    # Leave half for the beginning and the lines just before the difference.
    half = tuple(limit // 2 for limit in limits)
    used = _total(difference, size_of, limits)
    rest = difference + _take(remaining, size_of, _minus(half, used))[0]
    left = _minus(limits, _total(rest, size_of, limits))
    start = _take(start, size_of, tuple(each // 2 for each in left))[0]
    nearby = _take(before_reversed, size_of, _minus(left, _total(start, size_of, limits)))[0]
    return Kept(start=start, nearby=nearby[::-1], rest=rest)


def _next_of[T](items: Iterator[T]) -> Iterator[T]:
    """The next item, if there is one."""
    for item in items:
        yield item
        return


def _take[T](
    items: Iterable[T], size_of: Callable[[T], Size], room: Size,
) -> tuple[list[T], Size, bool]:
    """The items before the first that doesn't fit, the room left, and whether all of them fit."""
    taken: list[T] = []
    for item in items:
        left = _minus(room, size_of(item))
        if min(left) < 0:
            return taken, room, False
        taken.append(item)
        room = left
    return taken, room, True


def _total[T](items: list[T], size_of: Callable[[T], Size], limits: Size) -> Size:
    sizes = [size_of(item) for item in items]
    return tuple(sum(size[i] for size in sizes) for i in range(len(limits)))


def _minus(one: Size, other: Size) -> Size:
    return tuple(a - b for a, b in zip(one, other, strict=True))


def shorten_for_diff(expected: str, actual: str, difference: Difference) -> Comparison:
    """What a diff of two outputs needs. It holds none of the original text."""
    return Comparison(
        words_before=difference.words_before,
        expected=_excerpt(expected, difference, difference.one),
        actual=_excerpt(actual, difference, difference.other),
    )


@dataclass(frozen=True, slots=True)
class _Chunk:
    """A line, or part of a long one."""

    start: int
    end: int
    counts_as_line: bool


def _excerpt(text: str, difference: Difference, side: Side) -> Excerpt:
    at = side.position
    kept = keep_around_difference(
        _chunks(text, 0, at), _chunks_before(text, at), _chunks(text, at, len(text)),
        size_of=lambda chunk: (int(chunk.counts_as_line), chunk.end - chunk.start),
        limits=(MAX_LINES, MAX_CHARACTERS),
    )
    end = kept.rest[-1].end if kept.rest else at
    end, cuts_word_end = _end_between_words(text, at, end)
    start_end = kept.start[-1].end if kept.start else 0
    resumes = kept.nearby[0].start if kept.nearby else at
    ranges = [(0, end, 0)]
    word_start = at - difference.characters_before
    differs_at = difference.characters_before if side.has_word else 0
    cuts_word_start = False
    if start_end < resumes:
        includes_word = side.has_word and difference.characters_before > 0
        words = len(text[resumes:at].split())
        ranges = [(0, start_end, 0),
                  (resumes, end, difference.words_before + includes_word - words)]
        if side.has_word and resumes > word_start:
            cuts_word_start = True
            differs_at = at - resumes
    return Excerpt(
        lines=tuple(_lines(text, ranges)),
        line_count=text.count("\n") + (bool(text) and not text.endswith("\n")),
        more_words=_NOT_SPACE.search(text, end) is not None,
        differs_at=differs_at,
        cuts_word=side.has_word and (cuts_word_start or cuts_word_end),
        cuts_word_end=cuts_word_end,
    )


def _chunks(text: str, start: int, end: int) -> Iterator[_Chunk]:
    while start < end:
        most = min(start + _CHUNK, end)
        newline = text.find("\n", start, most)
        stop = most if newline < 0 else newline + 1
        yield _Chunk(start, stop, start == 0 or text[start - 1] == "\n")
        start = stop


def _chunks_before(text: str, end: int) -> Iterator[_Chunk]:
    """The last one first. A line counts where it ends, since its start may be left out."""
    last = end
    while end > 0:
        least = max(end - _CHUNK, 0)
        newline = text.rfind("\n", least, end - 1)
        start = least if newline < 0 else newline + 1
        yield _Chunk(start, end, end == last or text[end - 1] == "\n")
        end = start


def _end_between_words(text: str, start: int, end: int) -> tuple[int, bool]:
    """Move `end` back so that it doesn't cut a word, and say whether it still has to.

    Only the word at `start` can be cut. Part of any other would look like a mistake.
    """
    if end in (start, len(text)) or text[end - 1].isspace() or text[end].isspace():
        return end, False
    last_word = len(text[start:end].rsplit(None, 1)[-1])
    return (end, True) if last_word == end - start else (end - last_word, False)


def _lines(text: str, ranges: list[tuple[int, int, int]]) -> Iterator[OutputLine]:
    """The lines in each range of characters, which also has the number of its first word."""
    parts: list[LinePart | Gap] = []
    number, counted = 1, 0
    for index, (start, end, word) in enumerate(ranges):
        number += text.count("\n", counted, start)
        counted = start
        line_start = text.rfind("\n", 0, start) + 1
        if not parts and start > line_start:
            parts.append(Gap(start - line_start))
        while start < end:
            newline = text.find("\n", start, end)
            stop = end if newline < 0 else newline
            content = text[start:stop]
            if text.startswith("\n", stop):
                content = content.removesuffix("\r")
            parts.append(LinePart(text=content, first_word=word))
            word += len(content.split())
            if newline < 0:
                full_end = text.find("\n", end)
                full_end = len(text) if full_end < 0 else full_end
                if full_end > end and text.startswith("\r\n", full_end - 1):
                    full_end -= 1
                resumes = ranges[index + 1][0] if index + 1 < len(ranges) else full_end
                if min(resumes, full_end) > end:
                    parts.append(Gap(min(resumes, full_end) - end))
                if index + 1 < len(ranges) and resumes <= full_end:
                    break  # The next range continues this line.
            yield OutputLine(number=number, parts=tuple(parts))
            parts = []
            if newline < 0:
                break
            start = counted = newline + 1
            number += 1
