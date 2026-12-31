"""Print a results.json that shows what Gradescope does with each output format."""

import html
import json
import os
import sys

ESC = "\x1b"
STUDENT = '#include <stdio.h>\n\ta tab,   three spaces, <b>not bold</b> & an &amp; entity'
DEL = "background-color:#fbe1e1;color:#b3261e"
ADD = "background-color:#d9f2df;color:#1a7f37"
CELL = "font-family:monospace;white-space:pre-wrap;vertical-align:top;padding:2px 8px"


def row(number, expected, actual):
    return (f'<tr><td style="{CELL}">{number}</td><td style="{CELL}">{expected}</td>'
            f'<td style="{CELL}">{number}</td><td style="{CELL}">{actual}</td></tr>')


def table(rows):
    return ('<table style="border-collapse:collapse;width:100%"><thead><tr><th>#</th>'
            "<th>Expected output</th><th>#</th><th>Your output</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>")


changed = row(2, f'Total: <span style="{DEL}">42</span>', f'Total: <span style="{ADD}">41</span>')
small = table([row(1, "Hello", "Hello"), changed, row(3, "a   b", "a   b")])
big = []
while len(table(big)) < 90_000:
    big.append(row(len(big) + 1, "expected line", f'<span style="{ADD}">actual line</span>'))

outputs = [
    ("1. html: table with inline styles", "html", small),
    ("2. html: table styled by a style element", "html",
     "<style>.probe-add{background-color:#d9f2df}</style>"
     '<table><tr><td>plain</td><td class="probe-add">should be green</td></tr></table>'),
    ("3. html: tags with their own look", "html",
     "<pre>pre:   three spaces\nsecond line</pre><p><ins>ins</ins> <del>del</del> "
     '<mark>mark</mark> <b>b</b> <code>code</code> <font color="red">red font</font></p>'),
    ("4. html: details", "html",
     "<details><summary>Show 20 unchanged lines</summary><p>It opened.</p></details>"),
    ("5. html: escaped student output", "html", f"<pre>{html.escape(STUDENT)}</pre>"),
    ("6. html: markup that should be removed", "html",
     '<p id="probe">Script did not run.</p>'
     '<script>document.getElementById("probe").textContent = "SCRIPT RAN"</script>'
     '<img src="data:," onerror="this.outerHTML=\'HANDLER RAN\'">'
     '<button onclick="this.textContent=\'CLICK RAN\'">Click me</button>'),
    ("7. ansi: colors, then markup", "ansi",
     f"{ESC}[31m- red{ESC}[0m\n{ESC}[32m+ green{ESC}[0m\n{ESC}[41mred background{ESC}[0m "
     f"{ESC}[42mgreen background{ESC}[0m {ESC}[1mbold{ESC}[0m\n{STUDENT}"),
    ("8. text: colors and markup", "text", f"{ESC}[31mred{ESC}[0m\n{STUDENT}"),
    ("9. md: diff block and table", "md",
     "```diff\n- Total: 42\n+ Total: 41\n```\n\n| Expected | Yours |\n|---|---|\n| 42 | 41 |"),
    ("10. html: 90,000 characters", "html", table(big)),
]
tests = [
    {"name": name, "score": 0, "max_score": 1, "status": "failed", "output_format": kind,
     "output": output}
    for name, kind, output in outputs
]
tests += [
    {"name": "11. partial credit, status failed", "score": 3, "max_score": 5, "status": "failed"},
    {"name": "12. partial credit, no status", "score": 3, "max_score": 5},
]
results = {"score": 6, "visibility": "visible", "output": STUDENT, "tests": tests}
if os.path.exists(os.path.join(sys.argv[1], "text.txt")):
    results["output_format"] = "text"
print(json.dumps(results))
