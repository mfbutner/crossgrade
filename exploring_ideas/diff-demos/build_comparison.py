"""Embeds each library's demo_*.html into comparison.html's <script type="text/plain"> blocks."""
import pathlib
import re

base = pathlib.Path(__file__).resolve().parent
comp = base / "comparison.html"
text = comp.read_text()


def swap(text, script_id, new_content):
    pattern = re.compile(
        r'(<script type="text/plain" id="' + re.escape(script_id) + r'">).*?(</script>)',
        re.DOTALL,
    )
    new_text, n = pattern.subn(lambda m: m.group(1) + new_content + m.group(2), text)
    assert n == 1, f"expected 1 match for {script_id}, got {n}"
    return new_text


subs = {
    "src-stdlib": (base / "stdlib" / "demo_stdlib.html").read_text(),
    "src-ocdiff": (base / "ocdiff" / "demo_ocdiff.html").read_text(),
    "src-dmp": (base / "dmp" / "demo_dmp.html").read_text(),
    "src-pygments": (base / "pygments" / "demo_pygments.html").read_text(),
}

for script_id, content in subs.items():
    assert "</script" not in content.lower(), f"{script_id} content contains a closing script tag"
    text = swap(text, script_id, content)

comp.write_text(text)
print(f"OK, wrote {comp} ({len(text)} bytes)")
