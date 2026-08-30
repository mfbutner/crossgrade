"""Demo of Google's diff-match-patch producing an HTML diff view."""
import os
import sys

from diff_match_patch import diff_match_patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sample_input import OLD_CODE, NEW_CODE

dmp = diff_match_patch()
diffs = dmp.diff_main(OLD_CODE, NEW_CODE)
dmp.diff_cleanupSemantic(diffs)
html_fragment = dmp.diff_prettyHtml(diffs)

PAGE_TEMPLATE = """<html>
<head>
<meta charset="utf-8">
<title>diff-match-patch demo</title>
<style>
  body {{
    background: #1e1e1e;
    color: #d4d4d4;
    font-family: 'Segoe UI', Arial, sans-serif;
    padding: 2rem;
  }}
  h1 {{
    font-size: 1.1rem;
    font-weight: 600;
    color: #9cdcfe;
  }}
  pre {{
    font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
    font-size: 14px;
    line-height: 1.5;
    background: #252526;
    border: 1px solid #3c3c3c;
    border-radius: 6px;
    padding: 1.25rem;
    white-space: pre-wrap;
    word-wrap: break-word;
  }}
</style>
</head>
<body>
<h1>diff-match-patch: OLD_CODE &rarr; NEW_CODE</h1>
<pre>{fragment}</pre>
</body>
</html>
"""

output_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_dmp.html")
with open(output_path, "w") as f:
    f.write(PAGE_TEMPLATE.format(fragment=html_fragment))

print(f"Wrote {output_path}")
