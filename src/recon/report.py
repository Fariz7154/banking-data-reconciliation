"""Rendering a run as something a human acts on.

Two audiences, two formats: a console summary for whoever is running it, and a
Markdown break report that can be attached to a control log or a ticket. Both
lead with the exception, never with a wall of matched rows.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import List

from .engine import Outcome, Result


def console(result: Result) -> str:
    status = "PASS" if result.passed else "FAIL"
    lines = [
        "",
        f"  {result.name}",
        f"  {'-' * max(len(result.name), 40)}",
        f"  source rows        {result.source_rows:>12,}",
        f"  target rows        {result.target_rows:>12,}",
        f"  keys reconciled    {result.reconciled_keys:>12,}",
        f"  matched            {result.matched:>12,}",
        f"  breaks             {result.total_breaks:>12,}   ({result.break_rate:.2%}, tolerance {result.max_break_rate:.2%})",
    ]

    for outcome in Outcome:
        if outcome is Outcome.MATCHED:
            continue
        n = result.counts.get(outcome.value, 0)
        if n:
            lines.append(f"    {outcome.value:<20}{n:>10,}")

    if result.control_totals:
        lines.append("")
        lines.append("  control totals")
        for measure, totals in result.control_totals.items():
            flag = "" if abs(totals["difference"]) < 1e-9 else "   <-- out"
            lines.append(
                f"    {measure:<18}source {totals['source']:>16,.2f}   "
                f"target {totals['target']:>16,.2f}   diff {totals['difference']:>+14,.2f}{flag}"
            )

    if result.checks:
        lines.append("")
        lines.append("  checks")
        for check in result.checks:
            mark = "ok  " if check.passed else ("FAIL" if check.severity == "error" else "warn")
            lines.append(
                f"    [{mark}] {check.name:<32}{check.failed:>8,} / {check.evaluated:,} failed"
            )

    lines.append("")
    lines.append(f"  RESULT: {status}")
    lines.append("")
    return "\n".join(lines)


def markdown(result: Result, max_rows: int = 50) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    status = "PASS" if result.passed else "FAIL"
    out: List[str] = [
        f"# Reconciliation: {result.name}",
        "",
        f"**{status}** — {result.total_breaks:,} break(s) across {result.reconciled_keys:,} keys "
        f"({result.break_rate:.2%}, tolerance {result.max_break_rate:.2%})",
        "",
        f"_Run at {ts}_",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Source rows | {result.source_rows:,} |",
        f"| Target rows | {result.target_rows:,} |",
        f"| Keys reconciled | {result.reconciled_keys:,} |",
        f"| Matched | {result.matched:,} |",
        f"| Breaks | {result.total_breaks:,} |",
    ]

    breakdown = {k: v for k, v in result.counts.items() if k != Outcome.MATCHED.value and v}
    if breakdown:
        out += ["", "## Breaks by type", "", "| Type | Count |", "|---|---:|"]
        out += [f"| {k} | {v:,} |" for k, v in sorted(breakdown.items(), key=lambda kv: -kv[1])]

    if result.control_totals:
        out += ["", "## Control totals", "", "| Measure | Source | Target | Difference |", "|---|---:|---:|---:|"]
        for measure, t in result.control_totals.items():
            out.append(
                f"| {measure} | {t['source']:,.2f} | {t['target']:,.2f} | {t['difference']:+,.2f} |"
            )

    if result.checks:
        out += ["", "## Checks", "", "| Check | Side | Severity | Failed | Evaluated | Rate |", "|---|---|---|---:|---:|---:|"]
        for c in sorted(result.checks, key=lambda c: -c.failed):
            out.append(
                f"| {c.name} | {c.side} | {c.severity} | {c.failed:,} | {c.evaluated:,} | {c.fail_rate:.2%} |"
            )

    if result.breaks:
        shown = result.breaks[:max_rows]
        out += [
            "",
            f"## Break detail (first {len(shown)} of {len(result.breaks):,})",
            "",
            "| Type | Key | Detail |",
            "|---|---|---|",
        ]
        for b in shown:
            key = ", ".join(f"{k}={v}" for k, v in b["key"].items())
            out.append(f"| {b['outcome']} | {key} | {b['detail']} |")

    counts = Counter(b["outcome"] for b in result.breaks)
    if counts:
        out += ["", f"_Break sample composition: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()) + "._"]

    return "\n".join(out) + "\n"
