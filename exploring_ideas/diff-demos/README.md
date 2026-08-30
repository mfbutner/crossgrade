# diff-demos

Exploration for the "HTML diff rendering" open question in [SPEC.md](../SPEC.md) §6.

- **`diffview/`** — the chosen direction (name is provisional). Custom
  character-level diff renderer (stdlib-only, built on
  `difflib.SequenceMatcher`) with visible whitespace, collapsible
  unchanged-line sections, and jump-between-changes navigation. This is what
  future work should build on.
- Everything else at this top level (`stdlib/`, `ocdiff/`, `dmp/`, `pygments/`,
  `comparison.html`) is the earlier library survey that led to that decision —
  kept for reference, not the direction being pursued.

To regenerate the page after editing `diffview/examples.py`:

```
.venv/bin/python diffview/build_diffview.py
```
