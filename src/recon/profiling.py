"""Column profiling.

The first question asked of any new feed is "what is actually in it?" -- and the
answer that is useful is per column, not per table. This produces the profile a
data steward reads before signing a source off: fill rate, cardinality, range,
and for numeric columns the distribution summary that makes an outlier obvious.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import List, Optional

import duckdb

NUMERIC_TYPES = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "FLOAT", "DOUBLE", "DECIMAL")


@dataclass
class ColumnProfile:
    column: str
    data_type: str
    rows: int
    nulls: int
    null_rate: float
    distinct: int
    distinct_rate: float
    min_value: Optional[str] = None
    max_value: Optional[str] = None
    mean: Optional[float] = None
    stddev: Optional[float] = None
    p50: Optional[float] = None
    p95: Optional[float] = None
    negatives: Optional[int] = None
    zeroes: Optional[int] = None
    blank_strings: Optional[int] = None

    @property
    def is_constant(self) -> bool:
        """A column with one distinct value carries no information."""
        return self.distinct <= 1 and self.rows > 1

    @property
    def is_unique(self) -> bool:
        return self.rows > 0 and self.distinct == self.rows - self.nulls and self.nulls == 0

    def as_dict(self) -> dict:
        return asdict(self)


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def profile_table(con: duckdb.DuckDBPyConnection, relation: str) -> List[ColumnProfile]:
    """Profile every column of a table, view or inline SELECT."""
    if relation.strip().lower().startswith("select"):
        con.execute(f"CREATE OR REPLACE TEMP VIEW _profile_target AS {relation}")
        relation = "_profile_target"

    columns = con.execute(f"DESCRIBE SELECT * FROM {relation}").fetchall()
    rows = con.execute(f"SELECT count(*) FROM {relation}").fetchone()[0]

    profiles: List[ColumnProfile] = []
    for name, dtype, *_ in columns:
        col = _quote(name)
        nulls, distinct = con.execute(
            f"SELECT count(*) - count({col}), count(DISTINCT {col}) FROM {relation}"
        ).fetchone()

        profile = ColumnProfile(
            column=name,
            data_type=dtype,
            rows=rows,
            nulls=nulls,
            null_rate=round(nulls / rows, 6) if rows else 0.0,
            distinct=distinct,
            distinct_rate=round(distinct / rows, 6) if rows else 0.0,
        )

        base_type = dtype.split("(")[0].upper()
        if base_type in NUMERIC_TYPES:
            stats = con.execute(
                f"""SELECT min({col}), max({col}), avg({col}), stddev_samp({col}),
                           quantile_cont({col}, 0.5), quantile_cont({col}, 0.95),
                           count(*) FILTER (WHERE {col} < 0), count(*) FILTER (WHERE {col} = 0)
                    FROM {relation}"""
            ).fetchone()
            (profile.min_value, profile.max_value, mean, stddev, p50, p95,
             profile.negatives, profile.zeroes) = (
                None if stats[0] is None else str(stats[0]),
                None if stats[1] is None else str(stats[1]),
                stats[2], stats[3], stats[4], stats[5], stats[6], stats[7],
            )
            profile.mean = round(float(mean), 4) if mean is not None else None
            profile.stddev = round(float(stddev), 4) if stddev is not None else None
            profile.p50 = round(float(p50), 4) if p50 is not None else None
            profile.p95 = round(float(p95), 4) if p95 is not None else None
        else:
            lo, hi = con.execute(f"SELECT min({col}), max({col}) FROM {relation}").fetchone()
            profile.min_value = None if lo is None else str(lo)[:40]
            profile.max_value = None if hi is None else str(hi)[:40]
            if base_type in ("VARCHAR", "TEXT", "STRING"):
                # A whitespace-only string is a null wearing a disguise; it
                # passes every NOT NULL constraint and breaks every join.
                profile.blank_strings = con.execute(
                    f"SELECT count(*) FROM {relation} WHERE {col} IS NOT NULL AND trim({col}) = ''"
                ).fetchone()[0]

        profiles.append(profile)

    return profiles


def anomalies(profiles: List[ColumnProfile], null_threshold: float = 0.2) -> List[str]:
    """Turn a profile into the short list of things worth a human's attention."""
    findings = []
    for p in profiles:
        if p.rows == 0:
            findings.append(f"{p.column}: relation is empty")
            continue
        if p.null_rate >= null_threshold:
            findings.append(f"{p.column}: {p.null_rate:.1%} null")
        if p.is_constant:
            findings.append(f"{p.column}: constant value across all {p.rows} rows")
        if p.blank_strings:
            findings.append(f"{p.column}: {p.blank_strings} blank-but-not-null strings")
        if p.negatives:
            findings.append(f"{p.column}: {p.negatives} negative values")
    return findings
