"""Convert a Markdown guide into a single self-contained, styled HTML file.

Usage: python scripts/md_to_html.py USER_GUIDE.md [OUT.html]
The output keeps the same base name (.html) when no output path is given.
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

import markdown


TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{
    --ink: #1d3142; --muted: #5b6b78; --teal: #0f6f66; --paper: #f7f6f1;
    --line: #d9dedb; --soft: #eef3f1; --warn: #8a5a12; --warn-bg: #fdf6e3;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--paper); color: var(--ink);
    font: 17px/1.65 "Segoe UI", system-ui, -apple-system, sans-serif;
  }}
  .wrap {{ max-width: 1180px; margin: 0 auto; padding: 0 28px 80px; }}
  header.doc {{
    padding: 40px 0 24px; border-bottom: 3px solid var(--teal); margin-bottom: 28px;
  }}
  header.doc h1 {{ margin: 0; font-size: 2.1rem; line-height: 1.2; }}
  header.doc p {{ color: var(--muted); margin: 8px 0 0; }}
  .layout {{ display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: 40px; align-items: start; }}
  nav.toc {{
    position: sticky; top: 0; max-height: 100vh; overflow-y: auto;
    padding: 8px 0 24px; font-size: 15px;
  }}
  nav.toc h2 {{ font-size: 0.85rem; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); margin: 0 0 10px; }}
  nav.toc ul {{ list-style: none; margin: 0; padding-left: 0; }}
  nav.toc ul ul {{ padding-left: 14px; }}
  nav.toc li {{ margin: 2px 0; }}
  nav.toc a {{ color: var(--ink); text-decoration: none; display: block; padding: 3px 8px; border-radius: 6px; }}
  nav.toc a:hover {{ background: var(--soft); color: var(--teal); }}
  main {{ min-width: 0; background: #fff; border: 1px solid var(--line); border-radius: 14px; padding: 36px 44px; }}
  h1, h2, h3, h4 {{ line-height: 1.3; margin: 1.6em 0 .6em; }}
  h1 {{ font-size: 1.9rem; }} h2 {{ font-size: 1.5rem; border-bottom: 1px solid var(--line); padding-bottom: 6px; }}
  h3 {{ font-size: 1.2rem; }} h4 {{ font-size: 1.02rem; }}
  h1:first-child, h2:first-child {{ margin-top: 0; }}
  p, li {{ margin: .55em 0; }}
  a {{ color: var(--teal); }}
  code {{
    font-family: "Cascadia Mono", Consolas, monospace; font-size: .9em;
    background: var(--soft); padding: 1px 6px; border-radius: 5px; word-break: break-word;
  }}
  pre {{ background: #16302f; color: #e8f1ee; padding: 16px 18px; border-radius: 10px; overflow-x: auto; }}
  pre code {{ background: none; color: inherit; padding: 0; }}
  table {{ border-collapse: collapse; width: 100%; margin: 16px 0; font-size: .95em; }}
  th, td {{ border: 1px solid var(--line); padding: 9px 12px; text-align: left; vertical-align: top; }}
  th {{ background: var(--soft); }}
  tr:nth-child(even) td {{ background: #fbfcfb; }}
  blockquote {{ margin: 16px 0; padding: 12px 18px; background: var(--warn-bg); border-left: 4px solid var(--warn); color: #4a3a1a; border-radius: 0 8px 8px 0; }}
  img {{ max-width: 100%; height: auto; border-radius: 10px; }}
  hr {{ border: 0; border-top: 1px solid var(--line); margin: 32px 0; }}
  ul, ol {{ padding-left: 24px; }}
  @media (max-width: 900px) {{
    .layout {{ grid-template-columns: 1fr; gap: 16px; }}
    nav.toc {{ position: static; max-height: none; border: 1px solid var(--line); background: #fff; border-radius: 10px; padding: 14px 18px; }}
    main {{ padding: 22px; }}
  }}
  @media print {{
    nav.toc {{ display: none; }} .layout {{ display: block; }} main {{ border: 0; padding: 0; }}
    body {{ background: #fff; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header class="doc">
    <h1>{title}</h1>
    <p>Generated from {source} — Cognimemory local memory companion.</p>
  </header>
  <div class="layout">
    <nav class="toc">
      <h2>Contents</h2>
      {toc}
    </nav>
    <main>
{body}
    </main>
  </div>
</div>
</body>
</html>
"""


def convert(src: Path, out: Path) -> None:
    text = src.read_text(encoding="utf-8")
    body = markdown.markdown(
        text,
        extensions=["extra", "sane_lists", "toc"],
        output_format="html5",
    )
    toc_md = markdown.Markdown(extensions=["toc"])
    toc_md.convert(text)
    toc = toc_md.toc
    title = "User Guide"
    m = re.search(r"^#\s+(.+)$", text, re.M)
    if m:
        title = html.escape(m.group(1).strip())
        # the page header already shows the title
        body = re.sub(r"<h1>.*?</h1>\s*", "", body, count=1, flags=re.S)
    out.write_text(
        TEMPLATE.format(title=title, source=html.escape(src.name), toc=toc, body=body),
        encoding="utf-8",
    )
    print(f"Wrote {out} ({out.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: md_to_html.py <input.md> [output.html]")
    source = Path(sys.argv[1]).resolve()
    target = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else source.with_suffix(".html")
    convert(source, target)
