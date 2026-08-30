import difflib
import sys
from pathlib import Path

import pygments
from pygments.lexers import DiffLexer
from pygments.formatters import HtmlFormatter

# Load OLD_CODE / NEW_CODE from the shared sample input so this demo is
# comparable to the other libraries' demos using the same input.
sample_path = Path(__file__).resolve().parent.parent / "sample_input.py"
sample_globals = {}
exec(sample_path.read_text(), sample_globals)
OLD_CODE = sample_globals["OLD_CODE"]
NEW_CODE = sample_globals["NEW_CODE"]

# Pygments does not compute diffs itself -- it only highlights already
# formatted diff text. So we compute the unified diff with stdlib difflib
# first, then hand the resulting text to pygments for syntax highlighting.
diff_lines = difflib.unified_diff(
    OLD_CODE.splitlines(keepends=True),
    NEW_CODE.splitlines(keepends=True),
    fromfile="old_code.py",
    tofile="new_code.py",
)
diff_text = "".join(diff_lines)

style = sys.argv[1] if len(sys.argv) > 1 else "default"

formatter = HtmlFormatter(full=True, style=style, linenos=False)
html = pygments.highlight(diff_text, DiffLexer(), formatter)

out_name = "demo_pygments.html" if style == "default" else f"demo_pygments_{style}.html"
out_path = Path(__file__).resolve().parent / out_name
out_path.write_text(html)

print(f"Wrote {out_path} ({len(html)} bytes) using style={style!r}")
