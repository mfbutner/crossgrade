"""Character-level, collapsible-context diff renderer for student-output comparisons.

Produces an HTML <table> with one row per aligned line pair. Long runs of
unchanged lines are collapsed behind a "Show N unchanged lines" toggle,
keeping `context` lines visible on either side of each change. Within changed
lines, differences are highlighted at the character level (via
difflib.SequenceMatcher), and whitespace is rendered as visible glyphs so
students can spot trailing spaces / tabs that would otherwise be invisible.
"""
import html
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Optional

_WS_RUN = re.compile(r"[ \t]+")


def _render_ws(escaped_text: str) -> str:
    def repl(m: re.Match) -> str:
        glyph = "".join("·" if c == " " else "→" for c in m.group(0))
        return f'<span class="ws">{glyph}</span>'

    return _WS_RUN.sub(repl, escaped_text)


def _span_html(text: str, css_class: Optional[str]) -> str:
    if text == "":
        return ""
    inner = _render_ws(html.escape(text))
    if css_class:
        return f'<span class="{css_class}">{inner}</span>'
    return inner


def _char_diff(old_line: str, new_line: str) -> tuple[str, str]:
    sm = SequenceMatcher(None, old_line, new_line, autojunk=False)
    old_parts, new_parts = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        old_seg, new_seg = old_line[i1:i2], new_line[j1:j2]
        if tag == "equal":
            old_parts.append(_span_html(old_seg, None))
            new_parts.append(_span_html(new_seg, None))
        elif tag == "delete":
            old_parts.append(_span_html(old_seg, "diff-del"))
        elif tag == "insert":
            new_parts.append(_span_html(new_seg, "diff-add"))
        elif tag == "replace":
            old_parts.append(_span_html(old_seg, "diff-del"))
            new_parts.append(_span_html(new_seg, "diff-add"))
    return "".join(old_parts), "".join(new_parts)


@dataclass
class Row:
    kind: str  # 'line' | 'collapse'
    old_no: Optional[int] = None
    new_no: Optional[int] = None
    old_html: str = ""
    new_html: str = ""
    old_present: bool = True
    new_present: bool = True
    changed: bool = False
    hunk_id: Optional[int] = None
    hunk_anchor: bool = False
    collapse_id: Optional[str] = None
    collapse_count: int = 0


def build_rows(old_lines: list[str], new_lines: list[str], context: int = 3):
    sm = SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    raw: list[tuple[Row, bool]] = []  # (row, is_equal)
    hunk_counter = 0

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                oi, ni = i1 + k, j1 + k
                raw.append((
                    Row(
                        kind="line", old_no=oi + 1, new_no=ni + 1,
                        old_html=_span_html(old_lines[oi], None),
                        new_html=_span_html(new_lines[ni], None),
                    ),
                    True,
                ))
            continue

        hunk_counter += 1
        hid = hunk_counter
        first = True
        old_block, new_block = list(range(i1, i2)), list(range(j1, j2))
        paired = min(len(old_block), len(new_block))

        for k in range(paired):
            oi, ni = old_block[k], new_block[k]
            old_html_, new_html_ = _char_diff(old_lines[oi], new_lines[ni])
            raw.append((
                Row(
                    kind="line", old_no=oi + 1, new_no=ni + 1,
                    old_html=old_html_, new_html=new_html_,
                    changed=True, hunk_id=hid, hunk_anchor=first,
                ),
                False,
            ))
            first = False

        for oi in old_block[paired:]:
            raw.append((
                Row(
                    kind="line", old_no=oi + 1, new_no=None,
                    old_html=_span_html(old_lines[oi], "diff-del"), new_html="",
                    old_present=True, new_present=False,
                    changed=True, hunk_id=hid, hunk_anchor=first,
                ),
                False,
            ))
            first = False

        for ni in new_block[paired:]:
            raw.append((
                Row(
                    kind="line", old_no=None, new_no=ni + 1,
                    old_html="", new_html=_span_html(new_lines[ni], "diff-add"),
                    old_present=False, new_present=True,
                    changed=True, hunk_id=hid, hunk_anchor=first,
                ),
                False,
            ))
            first = False

    rows: list[Row] = []
    collapse_counter = 0
    i, n = 0, len(raw)
    while i < n:
        row, is_equal = raw[i]
        if not is_equal:
            rows.append(row)
            i += 1
            continue
        j = i
        while j < n and raw[j][1]:
            j += 1
        run = [r for r, _ in raw[i:j]]
        L = len(run)
        if L <= 2 * context:
            rows.extend(run)
        else:
            rows.extend(run[:context])
            collapse_counter += 1
            cid = f"c{collapse_counter}"
            hidden = run[context : L - context]
            for r in hidden:
                r.collapse_id = cid
            rows.append(Row(kind="collapse", collapse_id=cid, collapse_count=len(hidden)))
            rows.extend(hidden)
            rows.extend(run[L - context :])
        i = j

    return rows, hunk_counter


def render_table(rows: list[Row]) -> str:
    trs = []
    for row in rows:
        if row.kind == "collapse":
            trs.append(
                f'<tr class="diff-collapse-toggle" data-collapse-toggle="{row.collapse_id}">'
                f'<td colspan="4"><button type="button" class="collapse-btn" '
                f'data-target="{row.collapse_id}">Show {row.collapse_count} unchanged lines</button>'
                f"</td></tr>"
            )
            continue

        classes = ["diff-row"]
        if row.changed:
            classes.append("is-changed")
        if row.hunk_anchor:
            classes.append("hunk-anchor")
        attrs = f' data-hunk="{row.hunk_id}"' if row.hunk_id is not None else ""
        if row.collapse_id:
            attrs += f' data-collapse-group="{row.collapse_id}" style="display:none"'
            classes.append("collapsed-row")

        old_no = row.old_no if row.old_present else ""
        new_no = row.new_no if row.new_present else ""
        old_blank = "" if row.old_present else " blank"
        new_blank = "" if row.new_present else " blank"

        trs.append(
            f'<tr class="{" ".join(classes)}"{attrs}>'
            f'<td class="lineno">{old_no}</td>'
            f'<td class="code old{old_blank}">{row.old_html}</td>'
            f'<td class="lineno">{new_no}</td>'
            f'<td class="code new{new_blank}">{row.new_html}</td>'
            f"</tr>"
        )
    return "\n".join(trs)


def render_diff(old_text: str, new_text: str, context: int = 3) -> tuple[str, int]:
    """Returns (table_html, hunk_count)."""
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    rows, hunk_count = build_rows(old_lines, new_lines, context=context)
    return render_table(rows), hunk_count
