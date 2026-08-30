"""Demo of the `ocdiff` package's html_diff() API.

Public API confirmed by reading the installed package source
(site-packages/ocdiff/__init__.py, __init__.pyi, and the compiled
extension's help()):

    ocdiff.html_diff(a: str, b: str, *, context_lines: int | None = None,
                      max_total_width: int | None = None) -> str
    ocdiff.console_diff(a: str, b: str, *, context_lines: int | None = None,
                         max_total_width: int | None = None) -> str

Note: html_diff() takes no "label"/filename arguments (the README does not
mention this either way, but the real signature has none), and it returns
an HTML *fragment* (a <div> containing an embedded <style> block plus two
side-by-side <pre> panes), not a full standalone HTML document. So we
supply our own labels ("old_code.py" / "new_code.py") as a header above the
fragment, and wrap the fragment in a minimal HTML page skeleton.
"""

import sys
from pathlib import Path

import ocdiff

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sample_input import OLD_CODE, NEW_CODE  # noqa: E402

diff_fragment = ocdiff.html_diff(OLD_CODE, NEW_CODE)

html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>ocdiff demo</title>
<style>
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    background-color: rgb(20, 20, 20);
    color: rgb(230, 230, 230);
    margin: 0;
    padding: 2rem;
  }}
  h1 {{
    font-size: 1.25rem;
    font-weight: 600;
    margin: 0 0 1rem 0;
  }}
  .labels {{
    display: flex;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-weight: bold;
    margin-bottom: 0.25rem;
  }}
  .labels span {{
    flex: 1 1 0;
    padding: 0.25rem 0.5rem;
    background-color: rgb(40, 40, 40);
    border-bottom: 2px solid rgb(90, 90, 90);
  }}
  pre.ocdiff-side {{
    font-size: 0.85rem;
    line-height: 1.4;
  }}
</style>
</head>
<body>
<h1>ocdiff demo &mdash; OLD_CODE vs NEW_CODE</h1>
<div class="labels"><span>old_code.py</span><span>new_code.py</span></div>
{diff_fragment}
</body>
</html>
"""

out_path = Path(__file__).resolve().parent / "demo_ocdiff.html"
out_path.write_text(html, encoding="utf-8")
print(f"Wrote {out_path} ({len(html)} bytes)")
