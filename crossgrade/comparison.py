"""Whether a student program's output matches what a test expected (ADR 0021)."""

import re
from dataclasses import dataclass
from itertools import islice, zip_longest

# Splitting the whole text at once could take 20 times its size in memory, and matching
# one word at a time takes 5 times as long. The possessive `+` never backtracks.
_UP_TO_1000_WORDS = re.compile(r"\S++(?:\s++\S++){0,999}+")
_WORD = re.compile(r"\S++")


@dataclass(frozen=True, kw_only=True)
class Side:
    """Where one of two outputs first differs from the other."""

    position: int
    """The first character that differs, or the end of the last word if there are no more."""
    has_word: bool
    """Whether there is a word here. If not, only the other output has more words."""


@dataclass(frozen=True, kw_only=True)
class Difference:
    """Where two outputs first differ. If they match, that is after the last word of both."""

    words_before: int
    """How many words are the same before the first one that differs."""
    characters_before: int
    """How many characters are the same at the start of that word."""
    one: Side
    other: Side


def first_difference(one: str, other: str) -> Difference | None:
    """Where the words first differ, or `None` if both have the same words in the same order."""
    words_before = one_end = other_end = 0
    for left, right in zip_longest(
        _UP_TO_1000_WORDS.finditer(one), _UP_TO_1000_WORDS.finditer(other),
    ):
        left_words = left[0].split() if left else []
        right_words = right[0].split() if right else []
        if left_words != right_words:
            count = next((i for i, (a, b) in enumerate(zip(left_words, right_words, strict=False))
                          if a != b), min(len(left_words), len(right_words)))
            both = count < min(len(left_words), len(right_words))
            same = common_start(left_words[count], right_words[count]) if both else 0
            return Difference(
                words_before=words_before + count, characters_before=same,
                one=_side(one, left, count, len(left_words), one_end, same),
                other=_side(other, right, count, len(right_words), other_end, same),
            )
        assert left is not None and right is not None
        words_before += len(left_words)
        one_end, other_end = left.end(), right.end()
    return None


def end_of_match(one: str, other: str) -> Difference:
    """What to use as the first difference of two outputs that match."""
    return Difference(
        words_before=sum(len(words[0].split()) for words in _UP_TO_1000_WORDS.finditer(one)),
        characters_before=0,
        one=Side(position=len(one.rstrip()), has_word=False),
        other=Side(position=len(other.rstrip()), has_word=False),
    )


def _side(
    text: str, words: re.Match[str] | None, count: int, total: int, last_end: int, same: int,
) -> Side:
    if words is None or count == total:
        return Side(position=last_end if words is None else words.end(), has_word=False)
    word = next(islice(_WORD.finditer(text, words.start(), words.end()), count, None))
    return Side(position=word.start() + same, has_word=True)


def common_start(one: str, other: str) -> int:
    """How many characters are the same at the start. Either can have millions."""
    most, block = min(len(one), len(other)), 4096
    start = 0
    while start < most and one[start:start + block] == other[start:start + block]:
        start += block
    while start < most and one[start] == other[start]:
        start += 1
    return min(start, most)
