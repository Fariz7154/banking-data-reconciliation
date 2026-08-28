"""A self-contained HTML exception report.

The Markdown report is for a ticket. This is for the person who has to clear the
breaks: one file, no server, no dependencies, openable from an email attachment
on a locked-down bank laptop -- which rules out every charting library that
loads from a CDN. The trend chart is hand-drawn SVG for that reason.

It leads with the exception and the trend, because "we are inside tolerance" is
not the same as "this control is healthy", and only the trend distinguishes them.
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import List

from .engine import Outcome, Result
from .history import HistoryPoint, degrading

_CSS = """
:root{--bg:#f4f5f1;--card:#fff;--ink:#161b17;--muted:#5d675c;--rule:#dde1d8;
--ok:#1c6b4b;--warn:#8a6410;--bad:#a3341f;--accent:#1d5c48;
--f:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
--m:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#10140f;--card:#171d17;--ink:#e6e9e2;
--muted:#95a094;--rule:#28312a;--ok:#5cbe9b;--warn:#e0a93a;--bad:#e0705a;--accent:#5cbe9b}}
*{box-sizing:border-box}
body{margin:0;padding:2rem 1.25rem 4rem;background:var(--bg);color:var(--ink);font-family:var(--f);
font-size:14px;line-height:1.55;-webkit-font-smoothing:antialiased}
.wrap{max-width:1080px;margin:0 auto}
h1{font-size:1.5rem;margin:0 0 .3rem;letter-spacing:-.02em}
.sub{color:var(--muted);font-size:.85rem;margin-bottom:1.5rem}
.pill{display:inline-block;padding:.25rem .7rem;border-radius:999px;font-weight:600;
font-size:.75rem;letter-spacing:.06em;text-transform:uppercase}
.pill.pass{background:color-mix(in srgb,var(--ok) 16%,transparent);color:var(--ok)}
.pill.fail{background:color-mix(in srgb,var(--bad) 16%,transparent);color:var(--bad)}
.grid{display:grid;gap:1px;background:var(--rule);border:1px solid var(--rule);margin-bottom:1.75rem;
grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.tile{background:var(--card);padding:.9rem 1rem}
.tile .v{font-size:1.5rem;font-weight:650;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.tile .k{color:var(--muted);font-size:.68rem;text-transform:uppercase;letter-spacing:.09em;margin-top:.35rem}
.tile .v.bad{color:var(--bad)} .tile .v.ok{color:var(--ok)}
section{background:var(--card);border:1px solid var(--rule);padding:1.15rem 1.2rem;margin-bottom:1.25rem}
h2{font-size:.72rem;text-transform:uppercase;letter-spacing:.1em;color:var(--muted);
margin:0 0 .9rem;font-weight:600}
table{width:100%;border-collapse:collapse;font-size:.83rem}
th{text-align:left;font-weight:600;color:var(--muted);font-size:.68rem;text-transform:uppercase;
letter-spacing:.07em;padding:.4rem .6rem .4rem 0;border-bottom:1px solid var(--rule)}
td{padding:.42rem .6rem .42rem 0;border-bottom:1px solid var(--rule);vertical-align:top}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;font-family:var(--m);font-size:.8rem}
tr:last-child td{border-bottom:0}
.tag{font-family:var(--m);font-size:.68rem;padding:.1rem .4rem;border-radius:3px;
background:color-mix(in srgb,var(--accent) 12%,transparent);color:var(--accent);white-space:nowrap}
.tag.bad{background:color-mix(in srgb,var(--bad) 14%,transparent);color:var(--bad)}
.tag.warn{background:color-mix(in srgb,var(--warn) 16%,transparent);color:var(--warn)}
.mono{font-family:var(--m);font-size:.78rem}
.muted{color:var(--muted)}
.note{border-left:3px solid var(--warn);padding:.5rem .8rem;background:color-mix(in srgb,var(--warn) 8%,transparent);
margin-bottom:1rem;font-size:.85rem}
.scroll{overflow-x:auto}
.filters{display:flex;gap:.4rem;flex-wrap:wrap;margin-bottom:.8rem}
.filters button{font:inherit;font-size:.72rem;padding:.28rem .65rem;border:1px solid var(--rule);
background:transparent;color:var(--muted);border-radius:999px;cursor:pointer}
.filters button[aria-pressed="true"]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.filters button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
"""


def _fmt(n) -> str:
    return f"{n:,}" if isinstance(n, int) else f"{n:,.2f}"


def _trend_svg(points: List[HistoryPoint], width: int = 640, height: int = 120) -> str:
    """A hand-drawn sparkline. No library, so it opens anywhere."""
    if len(points) < 2:
        return '<p class="muted">Not enough history yet — the trend appears from the second run.</p>'

    pad = 8
    rates = [p.break_rate for p in points]
    tolerance = points[-1].max_break_rate
    ceiling = max(max(rates), tolerance) * 1.25 or 1.0
    step = (width - pad * 2) / (len(points) - 1)

    def y(v: float) -> float:
        return height - pad - (v / ceiling) * (height - pad * 2)

    pts = " ".join(f"{pad + i * step:.1f},{y(r):.1f}" for i, r in enumerate(rates))
    area = f"{pad},{height - pad} {pts} {pad + (len(points) - 1) * step:.1f},{height - pad}"
    dots = "".join(
        f'<circle cx="{pad + i * step:.1f}" cy="{y(p.break_rate):.1f}" r="2.5" '
        f'fill="{"var(--bad)" if not p.within_tolerance else "var(--ok)"}"/>'
        for i, p in enumerate(points)
    )
    return f"""<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" role="img"
  aria-label="Break rate across the last {len(points)} runs">
  <line x1="{pad}" y1="{y(tolerance):.1f}" x2="{width - pad}" y2="{y(tolerance):.1f}"
        stroke="var(--warn)" stroke-width="1" stroke-dasharray="4 3"/>
  <text x="{width - pad}" y="{y(tolerance) - 5:.1f}" text-anchor="end" font-size="10"
        fill="var(--warn)" font-family="var(--m)">tolerance {tolerance:.2%}</text>
  <polygon points="{area}" fill="var(--accent)" opacity="0.10"/>
  <polyline points="{pts}" fill="none" stroke="var(--accent)" stroke-width="2"
            stroke-linejoin="round" stroke-linecap="round"/>
  {dots}
</svg>"""


def render(result: Result, history: List[HistoryPoint] | None = None, max_rows: int = 300) -> str:
    history = history or []
    esc = html.escape
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    status = "pass" if result.passed else "fail"

    tiles = [
        ("Source rows", _fmt(result.source_rows), ""),
        ("Target rows", _fmt(result.target_rows), ""),
        ("Matched", _fmt(result.matched), "ok" if result.matched else ""),
        ("Breaks", _fmt(result.total_breaks), "bad" if result.total_breaks else "ok"),
        ("Break rate", f"{result.break_rate:.2%}", "bad" if result.break_rate > result.max_break_rate else "ok"),
        ("Tolerance", f"{result.max_break_rate:.2%}", ""),
    ]
    tile_html = "".join(
        f'<div class="tile"><div class="v {cls}">{v}</div><div class="k">{k}</div></div>'
        for k, v, cls in tiles
    )

    drift_note = ""
    if degrading(history):
        drift_note = (
            '<div class="note"><strong>This control is degrading.</strong> The break rate over the '
            "last three runs is materially worse than the runs before them, whether or not it has "
            "breached tolerance yet.</div>"
        )

    breakdown = "".join(
        f"<tr><td><span class='tag bad'>{esc(k)}</span></td><td class='n'>{_fmt(v)}</td></tr>"
        for k, v in sorted(result.counts.items(), key=lambda kv: -kv[1])
        if k != Outcome.MATCHED.value and v
    ) or "<tr><td colspan='2' class='muted'>No breaks.</td></tr>"

    totals = "".join(
        f"<tr><td class='mono'>{esc(m)}</td><td class='n'>{_fmt(t['source'])}</td>"
        f"<td class='n'>{_fmt(t['target'])}</td>"
        f"<td class='n' style=\"color:{'var(--bad)' if abs(t['difference']) > 1e-9 else 'var(--muted)'}\">"
        f"{t['difference']:+,.2f}</td></tr>"
        for m, t in result.control_totals.items()
    ) or "<tr><td colspan='4' class='muted'>No measures declared.</td></tr>"

    checks = "".join(
        f"<tr><td>{esc(c.name)}</td><td class='muted'>{esc(c.side)}</td>"
        f"<td><span class='tag {'bad' if not c.passed and c.severity == 'error' else ('warn' if not c.passed else '')}'>"
        f"{'FAIL' if not c.passed and c.severity == 'error' else ('WARN' if not c.passed else 'ok')}</span></td>"
        f"<td class='n'>{_fmt(c.failed)}</td><td class='n'>{_fmt(c.evaluated)}</td>"
        f"<td class='n'>{c.fail_rate:.2%}</td>"
        f"<td class='muted'>{esc(c.description)}</td></tr>"
        for c in sorted(result.checks, key=lambda c: (-c.failed, c.name))
    ) or "<tr><td colspan='7' class='muted'>No checks declared.</td></tr>"

    shown = result.breaks[:max_rows]
    rows = "".join(
        f"<tr data-outcome=\"{esc(b['outcome'])}\">"
        f"<td><span class='tag bad'>{esc(b['outcome'])}</span></td>"
        f"<td class='mono'>{esc(', '.join(f'{k}={v}' for k, v in b['key'].items()))}</td>"
        f"<td class='muted mono'>{esc(str(b['detail']))}</td></tr>"
        for b in shown
    ) or "<tr><td colspan='3' class='muted'>Nothing to clear.</td></tr>"

    outcomes = sorted({b["outcome"] for b in shown})
    filters = "".join(
        f'<button type="button" data-filter="{esc(o)}" aria-pressed="false">{esc(o)}</button>'
        for o in outcomes
    )

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Reconciliation — {esc(result.name)}</title>
<style>{_CSS}</style></head><body><div class="wrap">
<h1>{esc(result.name)}</h1>
<div class="sub"><span class="pill {status}">{status.upper()}</span>
&nbsp; {_fmt(result.total_breaks)} break(s) across {_fmt(result.reconciled_keys)} keys &nbsp;·&nbsp; generated {ts}</div>
{drift_note}
<div class="grid">{tile_html}</div>

<section><h2>Break rate, last {len(history) or 1} run(s)</h2>{_trend_svg(history)}</section>

<section><h2>Breaks by type</h2><table><thead><tr><th>Type</th><th class="n">Count</th></tr></thead>
<tbody>{breakdown}</tbody></table></section>

<section><h2>Control totals</h2><div class="scroll"><table>
<thead><tr><th>Measure</th><th class="n">Source</th><th class="n">Target</th><th class="n">Difference</th></tr></thead>
<tbody>{totals}</tbody></table></div></section>

<section><h2>Checks</h2><div class="scroll"><table>
<thead><tr><th>Check</th><th>Side</th><th>Result</th><th class="n">Failed</th><th class="n">Evaluated</th>
<th class="n">Rate</th><th>Why it exists</th></tr></thead>
<tbody>{checks}</tbody></table></div></section>

<section><h2>Break detail — {len(shown)} of {_fmt(len(result.breaks))}</h2>
<div class="filters"><button type="button" data-filter="ALL" aria-pressed="true">All</button>{filters}</div>
<div class="scroll"><table id="breaks">
<thead><tr><th>Type</th><th>Key</th><th>Detail</th></tr></thead>
<tbody>{rows}</tbody></table></div></section>
</div>
<script>
(function(){{
  var buttons = document.querySelectorAll('.filters button');
  var rows = document.querySelectorAll('#breaks tbody tr');
  buttons.forEach(function(b){{
    b.addEventListener('click', function(){{
      var want = b.dataset.filter;
      buttons.forEach(function(o){{ o.setAttribute('aria-pressed', String(o === b)); }});
      rows.forEach(function(r){{
        r.style.display = (want === 'ALL' || r.dataset.outcome === want) ? '' : 'none';
      }});
    }});
  }});
}})();
</script>
</body></html>"""
