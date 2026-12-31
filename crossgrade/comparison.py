"""Whether a student program's output matches what a test expected (ADR 0021)."""

import re
from collections.abc import Iterator
from itertools import zip_longest

# Splitting the whole text at once could take 20 times its size in memory, and matching
# one word at a time takes 5 times as long. The possessive `+` never backtracks.
_UP_TO_1000_WORDS = re.compile(r"\S++(?:\s++\S++){0,999}+")


def same_words(one: str, other: str) -> bool:
    """Whether both have the same words in the same order."""
    return all(
        left == right for left, right in zip_longest(_words(one), _words(other))
    )


def _words(text: str) -> Iterator[list[str]]:
    """The words, in lists of 1,000. Only the last can be shorter."""
    return (match[0].split() for match in _UP_TO_1000_WORDS.finditer(text))
