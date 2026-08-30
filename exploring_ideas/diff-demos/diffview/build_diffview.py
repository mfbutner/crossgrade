import pathlib

from diffengine import render_diff
from examples import (
    LONG_ACTUAL,
    LONG_EXPECTED,
    LONG_MUTATIONS,
    SHORT_ACTUAL,
    SHORT_EXPECTED,
)

OUT = pathlib.Path(__file__).resolve().parent / "diffview.html"

short_table, short_hunks = render_diff(SHORT_EXPECTED, SHORT_ACTUAL, context=3)
long_table, long_hunks = render_diff(LONG_EXPECTED, LONG_ACTUAL, context=3)

mutation_items = "\n".join(f"<li>{m}</li>" for m in LONG_MUTATIONS)

PAGE = f"""<title>diffview -- character diff, whitespace, collapsing</title>
<style>
  :root {{
    --bg: #eef0f2;
    --surface: #ffffff;
    --surface-2: #e4e7eb;
    --text: #1b1f24;
    --muted: #5b6470;
    --accent: #2f6f6b;
    --border: #d7dbe0;
    --add-bg: #d9f2df;
    --add-text: #1a7f37;
    --add-strong: #aee8bc;
    --del-bg: #fbe1e1;
    --del-text: #b3261e;
    --del-strong: #f6bcbc;
    --code-bg: #f6f7f8;
    --ws-color: #9aa3ad;
  }}
  /* Defaults above are light mode regardless of OS preference; the artifact
     viewer's own light/dark toggle stamps data-theme to switch explicitly. */
  :root[data-theme="dark"] {{
    --bg: #12151a; --surface: #1a1e24; --surface-2: #20252c; --text: #e6e9ed;
    --muted: #8b96a3; --accent: #5fc3bd; --border: #2a2f37;
    --add-bg: #133622; --add-text: #6fdb8f; --add-strong: #1f6b3d;
    --del-bg: #3a1a1a; --del-text: #ff9a92; --del-strong: #7a2e2b;
    --code-bg: #14171c; --ws-color: #626b76;
  }}
  :root[data-theme="light"] {{
    --bg: #eef0f2; --surface: #ffffff; --surface-2: #e4e7eb; --text: #1b1f24;
    --muted: #5b6470; --accent: #2f6f6b; --border: #d7dbe0;
    --add-bg: #d9f2df; --add-text: #1a7f37; --add-strong: #aee8bc;
    --del-bg: #fbe1e1; --del-text: #b3261e; --del-strong: #f6bcbc;
    --code-bg: #f6f7f8; --ws-color: #9aa3ad;
  }}

  * {{ box-sizing: border-box; }}
  html, body {{ margin: 0; padding: 0; }}
  body {{
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1080px; margin: 0 auto; padding: 2.25rem 1.5rem 4rem; }}
  header h1 {{ font-size: 1.5rem; font-weight: 700; letter-spacing: -0.01em; text-wrap: balance; margin: 0 0 0.4rem; }}
  header p.lede {{ color: var(--muted); max-width: 68ch; margin: 0 0 1.75rem; }}
  code {{
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 0.85em; background: var(--code-bg); border: 1px solid var(--border);
    border-radius: 4px; padding: 0.05rem 0.35rem;
  }}

  .tabs {{ display: flex; gap: 0.4rem; border-bottom: 1px solid var(--border); margin-bottom: 1.25rem; }}
  .tab {{
    appearance: none; border: none; background: transparent; color: var(--muted);
    font: inherit; font-weight: 600; font-size: 0.9rem; padding: 0.6rem 0.9rem;
    cursor: pointer; border-bottom: 2px solid transparent; margin-bottom: -1px;
  }}
  .tab:hover {{ color: var(--text); }}
  .tab[aria-selected="true"] {{ color: var(--accent); border-bottom-color: var(--accent); }}

  .panel {{ display: none; }}
  .panel.active {{ display: block; }}

  .mutation-note {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 0.9rem 1.1rem; margin-bottom: 1rem; font-size: 0.85rem; color: var(--muted);
  }}
  .mutation-note strong {{ color: var(--text); }}
  .mutation-note ul {{ margin: 0.4rem 0 0; padding-left: 1.2rem; }}
  .mutation-note li {{ margin-bottom: 0.15rem; }}

  .diff-toolbar {{
    display: flex; align-items: center; gap: 0.6rem; margin-bottom: 0.6rem;
  }}
  .diff-toolbar .status {{ font-size: 0.85rem; color: var(--muted); font-variant-numeric: tabular-nums; }}
  .nav-btn {{
    appearance: none; border: 1px solid var(--border); background: var(--surface);
    color: var(--text); border-radius: 7px; padding: 0.35rem 0.7rem; font: inherit;
    font-size: 0.85rem; font-weight: 600; cursor: pointer; display: inline-flex; align-items: center; gap: 0.3rem;
  }}
  .nav-btn:hover {{ background: var(--surface-2); }}
  .nav-btn:disabled {{ opacity: 0.45; cursor: default; }}
  .nav-btn:disabled:hover {{ background: var(--surface); }}

  .diff-card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    overflow: hidden;
  }}
  .diff-scroll {{ overflow-x: auto; }}
  .diff-headers {{
    display: grid; grid-template-columns: 3.2rem 1fr 3.2rem 1fr;
    background: var(--surface-2); border-bottom: 1px solid var(--border);
    font-size: 0.75rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.03em; color: var(--muted);
  }}
  .diff-headers span {{ padding: 0.5rem 0.75rem; }}
  .diff-headers span:nth-child(2) {{ grid-column: 2; }}
  .diff-headers span:nth-child(1), .diff-headers span:nth-child(3) {{ text-align: right; }}

  table.diff-table {{ border-collapse: collapse; width: 100%; font-size: 0.83rem; }}
  table.diff-table td {{
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    white-space: pre; vertical-align: top; padding: 0.15rem 0.75rem;
  }}
  td.lineno {{
    color: var(--muted); text-align: right; user-select: none; width: 3.2rem;
    border-right: 1px solid var(--border); background: var(--surface-2);
    font-variant-numeric: tabular-nums;
  }}
  td.code {{ white-space: pre-wrap; word-break: break-word; }}
  td.code.old {{ border-right: 1px solid var(--border); }}
  td.code.blank {{ background: repeating-linear-gradient(135deg, transparent, transparent 6px, var(--surface-2) 6px, var(--surface-2) 7px); }}

  tr.diff-row:hover td {{ background-color: color-mix(in srgb, var(--accent) 6%, transparent); }}
  tr.diff-row:hover td.lineno {{ background-color: color-mix(in srgb, var(--accent) 10%, var(--surface-2)); }}
  tr.hunk-anchor.jump-flash td {{ animation: flash 1s ease; }}
  @keyframes flash {{
    0% {{ background-color: color-mix(in srgb, var(--accent) 30%, transparent); }}
    100% {{ background-color: transparent; }}
  }}

  span.diff-add {{ background: var(--add-bg); color: var(--add-text); border-radius: 3px; box-shadow: 0 0 0 1px var(--add-strong) inset; }}
  span.diff-del {{ background: var(--del-bg); color: var(--del-text); border-radius: 3px; box-shadow: 0 0 0 1px var(--del-strong) inset; }}
  span.ws {{ color: var(--ws-color); opacity: 0.55; }}
  span.diff-add span.ws, span.diff-del span.ws {{ opacity: 0.85; }}

  tr.diff-collapse-toggle td {{ padding: 0; border-top: 1px dashed var(--border); border-bottom: 1px dashed var(--border); }}
  .collapse-btn {{
    width: 100%; appearance: none; border: none; cursor: pointer; font: inherit;
    font-size: 0.78rem; font-weight: 600; color: var(--muted);
    background:
      repeating-linear-gradient(135deg, transparent, transparent 7px, var(--surface-2) 7px, var(--surface-2) 8px);
    padding: 0.45rem 0.75rem; text-align: center;
  }}
  .collapse-btn:hover {{ color: var(--accent); }}

  footer {{ margin-top: 2rem; padding-top: 1.1rem; border-top: 1px solid var(--border); color: var(--muted); font-size: 0.82rem; }}
</style>

<div class="wrap">
  <header>
    <h1>diffview: character-level, whitespace-visible, collapsible</h1>
    <p class="lede">
      Character-level highlighting (so a single wrong digit or letter is easy to spot), whitespace
      rendered as visible &middot;/&rarr; glyphs, and long unchanged stretches collapsed behind a
      toggle with jump-between-changes navigation. Left column is the expected/solution output,
      right is the student's actual output.
    </p>
  </header>

  <div class="tabs" role="tablist">
    <button class="tab" role="tab" aria-selected="true" aria-controls="panel-short" id="tab-short">Short output (7 lines)</button>
    <button class="tab" role="tab" aria-selected="false" aria-controls="panel-long" id="tab-long">Long output (~165 lines)</button>
  </div>

  <div id="panel-short" class="panel active" role="tabpanel">
    <div class="diff-toolbar">
      <button type="button" class="nav-btn diff-prev">&larr; Prev</button>
      <button type="button" class="nav-btn diff-next">Next &rarr;</button>
      <span class="status"></span>
    </div>
    <div class="diff-card">
      <div class="diff-headers"><span>#</span><span>Expected output</span><span>#</span><span>Your output</span></div>
      <div class="diff-scroll">
        <table class="diff-table">
          <tbody>
{short_table}
          </tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="panel-long" class="panel" role="tabpanel">
    <div class="mutation-note">
      <strong>What differs in this example</strong> (for testing purposes -- not part of the student view):
      <ul>
{mutation_items}
      </ul>
    </div>
    <div class="diff-toolbar">
      <button type="button" class="nav-btn diff-prev">&larr; Prev</button>
      <button type="button" class="nav-btn diff-next">Next &rarr;</button>
      <span class="status"></span>
    </div>
    <div class="diff-card">
      <div class="diff-headers"><span>#</span><span>Expected output</span><span>#</span><span>Your output</span></div>
      <div class="diff-scroll">
        <table class="diff-table">
          <tbody>
{long_table}
          </tbody>
        </table>
      </div>
    </div>
  </div>

  <footer>
    Generated by <code>diffengine.py</code> (custom character-level diff over stdlib
    <code>difflib.SequenceMatcher</code>) from <code>examples.py</code>. Short example has
    {short_hunks} change{'s' if short_hunks != 1 else ''}; long example has {long_hunks} changes
    scattered across ~165 lines.
  </footer>
</div>

<script>
  // Tabs
  const tabs = document.querySelectorAll(".tab");
  tabs.forEach((tab) => {{
    tab.addEventListener("click", () => {{
      tabs.forEach((t) => t.setAttribute("aria-selected", "false"));
      document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
      tab.setAttribute("aria-selected", "true");
      document.getElementById(tab.getAttribute("aria-controls")).classList.add("active");
    }});
  }});

  // Collapse toggles
  document.querySelectorAll(".collapse-btn").forEach((btn) => {{
    btn.addEventListener("click", () => {{
      const id = btn.dataset.target;
      const rows = document.querySelectorAll(`tr[data-collapse-group="${{id}}"]`);
      const hidden = rows[0].style.display === "none";
      rows.forEach((r) => {{ r.style.display = hidden ? "" : "none"; }});
      const n = rows.length;
      btn.textContent = hidden ? `Hide ${{n}} unchanged lines` : `Show ${{n}} unchanged lines`;
    }});
  }});

  // Jump-between-changes navigation, scoped per panel
  document.querySelectorAll(".panel").forEach((panel) => {{
    const anchors = Array.from(panel.querySelectorAll("tr.hunk-anchor"));
    const prevBtn = panel.querySelector(".diff-prev");
    const nextBtn = panel.querySelector(".diff-next");
    const status = panel.querySelector(".status");
    let idx = -1;

    function updateStatus() {{
      status.textContent = anchors.length
        ? `Change ${{idx + 1}} of ${{anchors.length}}`
        : "No differences";
      prevBtn.disabled = anchors.length === 0;
      nextBtn.disabled = anchors.length === 0;
    }}

    function revealIfCollapsed(row) {{
      const groupId = row.dataset.collapseGroup;
      if (!groupId) return;
      const rows = panel.querySelectorAll(`tr[data-collapse-group="${{groupId}}"]`);
      rows.forEach((r) => {{ r.style.display = ""; }});
      const btn = panel.querySelector(`.collapse-btn[data-target="${{groupId}}"]`);
      if (btn) btn.textContent = `Hide ${{rows.length}} unchanged lines`;
    }}

    function goTo(newIdx) {{
      if (!anchors.length) return;
      idx = (newIdx + anchors.length) % anchors.length;
      const row = anchors[idx];
      revealIfCollapsed(row);
      row.scrollIntoView({{ behavior: "smooth", block: "center" }});
      row.classList.remove("jump-flash");
      void row.offsetWidth; // restart animation
      row.classList.add("jump-flash");
      updateStatus();
    }}

    prevBtn.addEventListener("click", () => goTo(idx - 1));
    nextBtn.addEventListener("click", () => goTo(idx + 1));
    updateStatus();
  }});
</script>
"""

OUT.write_text(PAGE)
print(f"Wrote {OUT} ({len(PAGE)} bytes); short_hunks={short_hunks} long_hunks={long_hunks}")
