import difflib
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sample_input import OLD_CODE, NEW_CODE

old_lines = OLD_CODE.splitlines()
new_lines = NEW_CODE.splitlines()

differ = difflib.HtmlDiff(wrapcolumn=80)
html = differ.make_file(
    old_lines, new_lines,
    fromdesc="old_code.py", todesc="new_code.py",
    context=True, numlines=3,
)

out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_stdlib.html")
with open(out_path, "w") as f:
    f.write(html)

print(f"Wrote {out_path}")
