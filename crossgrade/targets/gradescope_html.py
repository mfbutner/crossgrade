"""Writes what Gradescope shows for a test, as HTML if it has a diff.

Gradescope removes scripts, `<style>` rules and event handlers, so every style is inline and
only `<details>` can collapse anything. `exploring_ideas/gs-diff-probe` records what it keeps.
"""

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby

from crossgrade.diff_fitting import fit_diff
from crossgrade.messages import MAX_TEXT, Block, shorten
from crossgrade.projection.common import NO_ROOM
from crossgrade.result import Diff, DiffLine, DiffRow

MAX_HTML = 90_000
"""The most characters in one test. Gradescope's own script cuts output at 100,000, which could
be in the middle of a tag."""
MAX_ALL_DIFFS = 1_000_000
"""The most characters in all of a submission's diffs. Gradescope documents no limit on the size
of the results, so this is a guess."""
_MAX_HTML_TEXT = 30_000
"""The most characters in an HTML test for everything except its diffs."""
_MAX_BLOCKS = 40
"""The most messages and student programs in an HTML test. With more, each has too little room."""
_SMALLEST_DIFF = 2_000
"""With less room than this, part of a diff would show too little to be useful."""
_LINES_AROUND_A_CHANGE = 3
"""How many unchanged lines stay visible. The PrairieLearn element has the same number."""

# The colors are the PrairieLearn element's. Gradescope puts all of this in a `<pre>`, where a
# long line wraps only if `white-space` says so.
_TEXT = "margin:0 0 8px;white-space:pre-wrap;overflow-wrap:anywhere"
_FRAME = "max-height:60vh;overflow:auto;border:1px solid #d7dbe0;background-color:#fff"
_TABLE = (
    "width:100%;table-layout:fixed;border-collapse:collapse;color:#1b1f24;"
    "font-family:monospace;font-size:13px;white-space:pre-wrap;overflow-wrap:anywhere"
)
_HEADER = "padding:4px 6px;background-color:#e4e7eb;text-align:"
_NUMBER = "padding:2px 6px;background-color:#e4e7eb;color:#5b6470;text-align:right"
_CODE = "padding:2px 6px"
_STRIPES = "background-image:repeating-linear-gradient(135deg,transparent 0 6px,#e4e7eb 6px 7px)"
_SUMMARY = "padding:4px;background-color:#f6f7f8;text-align:center;cursor:pointer"
# Without their styles, these tags would still show what differs.
_REMOVED = "del", "background-color:#fbe1e1;color:#b3261e;text-decoration:none"
_ADDED = "ins", "background-color:#d9f2df;color:#1a7f37;text-decoration:none"
_SPACES = {" ": "·", "\t": "→", "\r": "␍", "\n": "␊"}
_APPROXIMATE = (
    "This comparison is approximate. It may mark text as different that isn't."
)

type _Widths = tuple[str, str]
"""The styles that set the width of a line number and of a line."""


@dataclass(frozen=True, kw_only=True)
class TestOutput:
    text: str
    format: str
    diff_size: int = 0
    """How many characters of `text` are diffs."""


def write_blocks(blocks: Sequence[Block], *, diff_room: int) -> TestOutput:
    """Write what a test shows. It is plain text unless there is a diff to show.

    `diff_room` is how much of `MAX_ALL_DIFFS` is left. A diff there is no room for is replaced
    by a note.
    """
    if any(block.diff is not None and block.diff.rows for block in blocks):
        output = _write_html(_keep_ends(blocks), diff_room)
        if output is not None:
            return output
    text = "\n\n".join(
        "\n".join(part for part in (*block.parts, _note_instead(block.diff)) if part)
        for block in blocks
    )
    return TestOutput(text=shorten(text, MAX_TEXT), format="text")


def _note_instead(diff: Diff | None) -> str:
    """What to say about a diff that isn't shown."""
    if diff is None:
        return ""
    return NO_ROOM if diff.rows else diff.note


def _keep_ends(blocks: Sequence[Block]) -> list[Block]:
    if len(blocks) <= _MAX_BLOCKS:
        return [*blocks]
    half = _MAX_BLOCKS // 2
    left_out = len(blocks) - 2 * half
    marker = Block(parts=(f"[... {left_out:,} student programs left out ...]",))
    return [*blocks[:half], marker, *blocks[-half:]]


def _write_html(blocks: list[Block], diff_room: int) -> TestOutput | None:
    """`None` if there is no room for any of the diffs."""
    # Text first, since it has its own limit. The diffs can then use everything it didn't.
    texts = _write_texts(blocks)
    notes = [_paragraph(_note_instead(block.diff)) if block.diff is not None else ""
             for block in blocks]
    left = MAX_HTML - sum(map(len, texts)) - sum(map(len, notes))
    diffs = _write_diffs([block.diff for block in blocks], min(left, diff_room))
    if not any(diffs):
        return None
    return TestOutput(
        text="".join(text + (diff or note)
                     for text, diff, note in zip(texts, diffs, notes, strict=True)),
        format="html", diff_size=sum(map(len, diffs)),
    )


def _write_texts(blocks: list[Block]) -> list[str]:
    tags = len(_element("pre", _TEXT, ""))
    parts = [part for block in blocks for part in block.parts]
    room = _MAX_HTML_TEXT - tags * len(blocks) - len(parts)  # Each part has a line break.
    # A part can have millions of characters. None gets more than `room`.
    shares = iter(_share([len(_escape(part[:room])) for part in parts], room))
    # Each part is shortened by itself, so that every output keeps the label above it.
    return [
        _element("pre", _TEXT, _escape("\n".join(
            _shorten_to_fit(part, next(shares)) for part in block.parts)))
        for block in blocks
    ]


def _shorten_to_fit(text: str, room: int) -> str:
    """Shorten text to `room` characters of HTML, some of which can take several."""
    if len(text) <= room and len(_escape(text)) <= room:
        return text
    fits, too_long = 0, min(len(text), room + 1)
    while too_long - fits > 1:
        length = (fits + too_long) // 2
        if len(_escape(shorten(text, length))) <= room:
            fits = length
        else:
            too_long = length
    return shorten(text, fits)


def _write_diffs(diffs: list[Diff | None], room: int) -> list[str]:
    """Each diff, or "" for one that isn't there or has no room. The last ones lose theirs first."""
    whole = [_write_diff(diff) if diff is not None and diff.rows else "" for diff in diffs]
    shown = [i for i, written in enumerate(whole) if written]
    written = [""] * len(diffs)
    while shown:
        shares = _share([len(whole[i]) for i in shown], room)
        if all(share == len(whole[i]) or share >= _SMALLEST_DIFF
               for i, share in zip(shown, shares, strict=True)):
            for i, share in zip(shown, shares, strict=True):
                diff = diffs[i]
                if diff is not None:
                    written[i] = whole[i] if len(whole[i]) <= share else _cut_diff(diff, share)
            break
        shown.pop()
    return written


def _share(sizes: list[int], room: int) -> list[int]:
    """Divide `room` so that small things get all they need, and large ones the same as each
    other."""
    shares = [0] * len(sizes)
    for done, i in enumerate(sorted(range(len(sizes)), key=sizes.__getitem__)):
        shares[i] = min(sizes[i], max(room, 0) // (len(sizes) - done))
        room -= shares[i]
    return shares


def _cut_diff(diff: Diff, room: int) -> str:
    """Leave out whole lines until the diff fits, or return "" if it can't."""
    sizes = {id(row): len(_write_row(row)) for row in diff.rows}

    def size_of(row: DiffRow) -> int:
        size = sizes.get(id(row))
        return len(_write_row(row)) if size is None else size

    # What goes around the rows depends on which are kept, so try again with less each time.
    limit = written = room
    text = ""
    while written > room or not text:
        limit -= max(written - room, room // 100)
        if limit <= 0:
            return ""
        shorter = fit_diff(diff, size_of=size_of, limit=limit)
        if not shorter.rows:
            return ""
        text = _write_diff(shorter)
        written = len(text)
    return text


def _write_diff(diff: Diff) -> str:
    numbers = [line.number for row in diff.rows for line in (row.expected, row.actual) if line]
    # In percent, so that the columns of every table line up however wide the page is.
    number_width = 4 + len(str(max(numbers)))
    # Gradescope's page uses a different `box-sizing` in `<details>` than outside it.
    widths = (f";box-sizing:border-box;width:{number_width}%",
              f";box-sizing:border-box;width:{50 - number_width}%")
    header = "".join(
        _element("th", _HEADER + align + width, name) for name, align, width in zip(
            ("#", "Expected output", "#", "Your output"), ("right", "left") * 2, widths * 2,
            strict=True))
    tables: list[str] = []
    rows = [f"<tr>{header}</tr>"]
    for changed, group in groupby(diff.rows, key=lambda row: row.differs):
        lines = [*group]
        collapsed = len(lines) - 2 * _LINES_AROUND_A_CHANGE
        if changed or collapsed <= 0:
            rows += _write_rows(lines, widths, starts_table=not rows)
            continue
        rows += _write_rows(lines[:_LINES_AROUND_A_CHANGE], widths, starts_table=not rows)
        tables.append(_write_table(rows))
        middle = lines[_LINES_AROUND_A_CHANGE:-_LINES_AROUND_A_CHANGE]
        summary = f"Show {collapsed:,} unchanged line{'' if collapsed == 1 else 's'}"
        tables.append(
            f"<details>{_element('summary', _SUMMARY, summary)}"
            f"{_write_table(_write_rows(middle, widths, starts_table=True))}</details>"
        )
        rows = _write_rows(lines[-_LINES_AROUND_A_CHANGE:], widths, starts_table=True)
    tables.append(_write_table(rows))
    return (
        _element("p", "margin:0 0 4px;font-family:monospace", "differences:")
        + _paragraph(_APPROXIMATE if diff.approximate else "")
        + _paragraph(diff.note)
        + _paragraph("" if any(row.differs for row in diff.rows) else "No differences")
        + _element("div", _FRAME, "".join(tables))
    )


def _write_table(rows: list[str]) -> str:
    return _element("table", _TABLE, _element("tbody", "vertical-align:top", "".join(rows)))


def _write_rows(rows: list[DiffRow], widths: _Widths, *, starts_table: bool) -> list[str]:
    """A table's first row sets the width of its columns."""
    return [_write_row(row, widths if starts_table and i == 0 else ("", ""))
            for i, row in enumerate(rows)]


def _write_row(row: DiffRow, widths: _Widths = ("", "")) -> str:
    return (f"<tr>{_write_line(row.expected, _REMOVED, widths)}"
            f"{_write_line(row.actual, _ADDED, widths)}</tr>")


def _write_line(line: DiffLine | None, change: tuple[str, str], widths: _Widths) -> str:
    number_width, code_width = widths
    if line is None:
        return (_element("td", _NUMBER + number_width, "")
                + _element("td", _STRIPES + code_width, ""))
    code = "".join(
        _escape(piece.text) if piece.left_out
        else _element(*change, _mark_spaces(piece.text, "0.85")) if piece.differs
        else _mark_spaces(piece.text, "0.45")
        for piece in line.pieces
    )
    return (_element("td", _NUMBER + number_width, str(line.number))
            + _element("td", _CODE + code_width, code))


def _mark_spaces(text: str, opacity: str) -> str:
    def symbols(spaces: re.Match[str]) -> str:
        return _element("span", f"opacity:{opacity}", "".join(_SPACES[c] for c in spaces[0]))

    return re.sub(r"[ \t\r\n]+", symbols, _escape(text))


def _paragraph(text: str) -> str:
    return _element("p", "margin:0 0 4px;white-space:pre-wrap", _escape(text)) if text else ""


def _element(tag: str, style: str, content: str) -> str:
    """`content` is HTML already, and `style` is always Crossgrade's own."""
    return f'<{tag} style="{style}">{content}</{tag}>'


def _escape(text: str) -> str:
    """The only place where text becomes HTML. The result can't go in an attribute.

    Control characters become symbols, because a page would drop them.
    """
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", lambda c: chr(0x2400 + ord(c[0])), text)
    text = re.sub(r"[\ud800-\udfff\ufffe\uffff]", "\ufffd", text.replace("\x7f", "\u2421"))
    return html.escape(text, quote=False)
