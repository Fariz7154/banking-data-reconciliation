"""Run history.

A single reconciliation tells you whether today tied out. It cannot tell you
that the break rate has tripled over five runs while staying inside tolerance --
which is the shape most control failures actually have. They degrade before they
breach, and the breach is the last thing that happens, not the first.

So every run is persisted, and the trend is part of the report.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

import duckdb

from .engine import Outcome, Result

DDL = """
CREATE TABLE IF NOT EXISTS recon_run_history (
    run_at            TIMESTAMP NOT NULL,
    name              VARCHAR NOT NULL,
    passed            BOOLEAN NOT NULL,
    source_rows       BIGINT,
    target_rows       BIGINT,
    keys_reconciled   BIGINT,
    matched           BIGINT,
    total_breaks      BIGINT,
    break_rate        DOUBLE,
    max_break_rate    DOUBLE,
    value_breaks      BIGINT,
    missing_in_target BIGINT,
    missing_in_source BIGINT,
    duplicate_keys    BIGINT,
    failed_checks     VARCHAR
);
"""


@dataclass
class HistoryPoint:
    run_at: datetime
    passed: bool
    keys_reconciled: int
    total_breaks: int
    break_rate: float
    max_break_rate: float

    @property
    def within_tolerance(self) -> bool:
        return self.break_rate <= self.max_break_rate


def ensure_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(DDL)


def record(con: duckdb.DuckDBPyConnection, result: Result, run_at: Optional[datetime] = None) -> None:
    """Append one run. Never updates -- history is append-only by design."""
    ensure_table(con)
    con.execute(
        """INSERT INTO recon_run_history VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            run_at or datetime.now(),
            result.name,
            result.passed,
            result.source_rows,
            result.target_rows,
            result.reconciled_keys,
            result.matched,
            result.total_breaks,
            result.break_rate,
            result.max_break_rate,
            result.counts.get(Outcome.VALUE_BREAK.value, 0),
            result.counts.get(Outcome.MISSING_IN_TARGET.value, 0),
            result.counts.get(Outcome.MISSING_IN_SOURCE.value, 0),
            result.counts.get(Outcome.DUPLICATE_KEY.value, 0),
            ",".join(c.name for c in result.failed_checks),
        ],
    )


def trend(con: duckdb.DuckDBPyConnection, name: str, limit: int = 30) -> List[HistoryPoint]:
    """The last ``limit`` runs of a reconciliation, oldest first."""
    ensure_table(con)
    rows = con.execute(
        """SELECT run_at, passed, keys_reconciled, total_breaks, break_rate, max_break_rate
           FROM recon_run_history WHERE name = ?
           ORDER BY run_at DESC LIMIT ?""",
        [name, limit],
    ).fetchall()
    return [HistoryPoint(*r) for r in reversed(rows)]


def degrading(points: List[HistoryPoint], window: int = 3, factor: float = 1.5) -> bool:
    """True when the recent break rate is materially worse than the earlier one.

    Deliberately crude -- comparing the mean of the last ``window`` runs against
    the mean of everything before them. A control that is drifting does not need
    a change-point algorithm to be noticed; it needs someone to have looked.
    """
    if len(points) < window * 2:
        return False
    recent = points[-window:]
    earlier = points[:-window]
    recent_mean = sum(p.break_rate for p in recent) / len(recent)
    earlier_mean = sum(p.break_rate for p in earlier) / len(earlier)
    if earlier_mean == 0:
        return recent_mean > 0
    return recent_mean > earlier_mean * factor
