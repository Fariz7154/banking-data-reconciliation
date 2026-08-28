"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import duckdb

from . import history as history_store
from . import html_report
from .config import ConfigError, Reconciliation
from .engine import run
from .profiling import anomalies, profile_table
from .report import console, markdown


def _connect(database: str) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(database, read_only=False)


def cmd_run(args: argparse.Namespace) -> int:
    spec = Reconciliation.load(args.spec)
    con = _connect(args.database)
    try:
        result = run(con, spec)
        # Recorded before any report is written, so the trend is never missing a
        # run just because a report path was unwritable.
        if not args.no_history:
            history_store.record(con, result)
        trend = history_store.trend(con, result.name)
    finally:
        con.close()

    print(console(result))

    if args.report:
        path = Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown(result))
        print(f"  break report -> {path}\n")

    if args.html:
        path = Path(args.html)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html_report.render(result, trend))
        print(f"  exception report -> {path}\n")

    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "name": result.name,
                    "passed": result.passed,
                    "source_rows": result.source_rows,
                    "target_rows": result.target_rows,
                    "counts": result.counts,
                    "break_rate": result.break_rate,
                    "control_totals": result.control_totals,
                    "checks": [c.__dict__ for c in result.checks],
                },
                indent=2,
                default=str,
            )
        )

    # Non-zero exit on failure so the scheduler stops the downstream report
    # rather than publishing numbers that did not reconcile.
    return 0 if result.passed else 1


def cmd_profile(args: argparse.Namespace) -> int:
    con = _connect(args.database)
    try:
        profiles = profile_table(con, args.relation)
    finally:
        con.close()

    header = f"{'column':<24}{'type':<12}{'nulls':>10}{'null %':>9}{'distinct':>10}{'min':>16}{'max':>16}"
    print()
    print(header)
    print("-" * len(header))
    for p in profiles:
        print(
            f"{p.column:<24}{p.data_type[:11]:<12}{p.nulls:>10,}{p.null_rate:>8.1%}"
            f"{p.distinct:>10,}{str(p.min_value)[:15]:>16}{str(p.max_value)[:15]:>16}"
        )

    findings = anomalies(profiles)
    if findings:
        print("\nworth a look:")
        for f in findings:
            print(f"  - {f}")
    print()

    if args.json:
        Path(args.json).write_text(json.dumps([p.as_dict() for p in profiles], indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="recon", description="Declarative reconciliation and profiling.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="execute a reconciliation definition")
    p_run.add_argument("spec", help="path to the reconciliation YAML")
    p_run.add_argument("--database", default="data/ledger.duckdb")
    p_run.add_argument("--report", help="write a Markdown break report here")
    p_run.add_argument("--html", help="write a self-contained HTML exception report here")
    p_run.add_argument("--json", help="write machine-readable results here")
    p_run.add_argument("--no-history", action="store_true", help="do not record this run in the trend")
    p_run.set_defaults(func=cmd_run)

    p_profile = sub.add_parser("profile", help="profile a table, view or SELECT")
    p_profile.add_argument("relation")
    p_profile.add_argument("--database", default="data/ledger.duckdb")
    p_profile.add_argument("--json")
    p_profile.set_defaults(func=cmd_profile)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
