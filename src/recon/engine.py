"""The reconciliation engine.

Runs a full outer join between the two sides on the declared keys and classifies
every key into exactly one outcome:

    MATCHED             present both sides, every measure within tolerance
    VALUE_BREAK         present both sides, at least one measure outside it
    MISSING_IN_TARGET   in the source, absent from the target
    MISSING_IN_SOURCE   in the target, absent from the source
    DUPLICATE_KEY       the key is not unique on one or both sides

Duplicates are checked before the join, on purpose. A duplicated key silently
fans out a full outer join and inflates every downstream count, so the run
reports it as its own break class rather than producing a break report whose
totals nobody can tie back.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List

import duckdb

from .config import Measure, Reconciliation


class Outcome(str, Enum):
    MATCHED = "MATCHED"
    VALUE_BREAK = "VALUE_BREAK"
    MISSING_IN_TARGET = "MISSING_IN_TARGET"
    MISSING_IN_SOURCE = "MISSING_IN_SOURCE"
    DUPLICATE_KEY = "DUPLICATE_KEY"


BREAK_OUTCOMES = frozenset(o for o in Outcome if o is not Outcome.MATCHED)


@dataclass
class CheckResult:
    name: str
    side: str
    severity: str
    evaluated: int
    failed: int
    description: str = ""

    @property
    def passed(self) -> bool:
        return self.failed == 0

    @property
    def fail_rate(self) -> float:
        return self.failed / self.evaluated if self.evaluated else 0.0


@dataclass
class Result:
    name: str
    source_rows: int
    target_rows: int
    counts: Dict[str, int] = field(default_factory=dict)
    breaks: List[dict] = field(default_factory=list)
    control_totals: Dict[str, Dict[str, float]] = field(default_factory=dict)
    checks: List[CheckResult] = field(default_factory=list)
    max_break_rate: float = 0.0

    @property
    def matched(self) -> int:
        return self.counts.get(Outcome.MATCHED.value, 0)

    @property
    def total_breaks(self) -> int:
        return sum(v for k, v in self.counts.items() if k != Outcome.MATCHED.value)

    @property
    def reconciled_keys(self) -> int:
        return sum(self.counts.values())

    @property
    def break_rate(self) -> float:
        return self.total_breaks / self.reconciled_keys if self.reconciled_keys else 0.0

    @property
    def failed_checks(self) -> List[CheckResult]:
        return [c for c in self.checks if not c.passed and c.severity == "error"]

    @property
    def passed(self) -> bool:
        """A run passes only if it is inside tolerance AND no error check failed."""
        return self.break_rate <= self.max_break_rate and not self.failed_checks


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _duplicate_keys(con: duckdb.DuckDBPyConnection, relation: str, keys: List[str]) -> List[tuple]:
    key_list = ", ".join(_quote(k) for k in keys)
    return con.execute(
        f"SELECT {key_list}, count(*) AS n FROM {relation} GROUP BY {key_list} HAVING count(*) > 1"
    ).fetchall()


def run(con: duckdb.DuckDBPyConnection, spec: Reconciliation, sample_limit: int = 500) -> Result:
    """Execute a reconciliation against an open DuckDB connection."""
    con.execute(f"CREATE OR REPLACE TEMP VIEW _recon_source AS {spec.source.query}")
    con.execute(f"CREATE OR REPLACE TEMP VIEW _recon_target AS {spec.target.query}")

    source_rows = con.execute("SELECT count(*) FROM _recon_source").fetchone()[0]
    target_rows = con.execute("SELECT count(*) FROM _recon_target").fetchone()[0]

    result = Result(
        name=spec.name,
        source_rows=source_rows,
        target_rows=target_rows,
        max_break_rate=spec.max_break_rate,
    )

    dup_source = _duplicate_keys(con, "_recon_source", spec.keys)
    dup_target = _duplicate_keys(con, "_recon_target", spec.keys)
    duplicate_keys = {row[:-1] for row in dup_source} | {row[:-1] for row in dup_target}
    for row in dup_source + dup_target:
        result.breaks.append(
            {
                "outcome": Outcome.DUPLICATE_KEY.value,
                "key": dict(zip(spec.keys, row[:-1])),
                "detail": f"key appears {row[-1]} times",
            }
        )

    # Control totals per measure -- the number a controller ties back to.
    for measure in spec.measures:
        col = _quote(measure.column)
        s_total = con.execute(f"SELECT coalesce(sum({col}), 0) FROM _recon_source").fetchone()[0]
        t_total = con.execute(f"SELECT coalesce(sum({col}), 0) FROM _recon_target").fetchone()[0]
        result.control_totals[measure.column] = {
            "source": round(float(s_total), measure.scale),
            "target": round(float(t_total), measure.scale),
            "difference": round(float(s_total) - float(t_total), measure.scale),
        }

    join_on = " AND ".join(f"s.{_quote(k)} IS NOT DISTINCT FROM t.{_quote(k)}" for k in spec.keys)
    key_select = ", ".join(
        f"coalesce(s.{_quote(k)}, t.{_quote(k)}) AS {_quote(k)}" for k in spec.keys
    )
    measure_select = ", ".join(
        f"s.{_quote(m.column)} AS {_quote('s_' + m.column)}, t.{_quote(m.column)} AS {_quote('t_' + m.column)}"
        for m in spec.measures
    )
    presence = "s." + _quote(spec.keys[0]) + " IS NOT NULL AS in_source, t." + _quote(spec.keys[0]) + " IS NOT NULL AS in_target"
    projection = ", ".join(p for p in [key_select, presence, measure_select] if p)

    rows = con.execute(
        f"SELECT {projection} FROM _recon_source s FULL OUTER JOIN _recon_target t ON {join_on}"
    ).fetchdf().to_dict("records")

    counts = {o.value: 0 for o in Outcome}
    counts[Outcome.DUPLICATE_KEY.value] = len(duplicate_keys)

    for row in rows:
        key = tuple(row[k] for k in spec.keys)
        if key in duplicate_keys:
            continue  # already accounted for as a duplicate; do not double-count
        key_dict = {k: row[k] for k in spec.keys}

        if not row["in_target"]:
            counts[Outcome.MISSING_IN_TARGET.value] += 1
            result.breaks.append(
                {"outcome": Outcome.MISSING_IN_TARGET.value, "key": key_dict, "detail": "no matching target row"}
            )
            continue
        if not row["in_source"]:
            counts[Outcome.MISSING_IN_SOURCE.value] += 1
            result.breaks.append(
                {"outcome": Outcome.MISSING_IN_SOURCE.value, "key": key_dict, "detail": "no matching source row"}
            )
            continue

        differences = _measure_differences(row, spec.measures)
        if differences:
            counts[Outcome.VALUE_BREAK.value] += 1
            if len(result.breaks) < sample_limit:
                result.breaks.append(
                    {
                        "outcome": Outcome.VALUE_BREAK.value,
                        "key": key_dict,
                        "detail": "; ".join(differences),
                    }
                )
        else:
            counts[Outcome.MATCHED.value] += 1

    result.counts = {k: v for k, v in counts.items() if v or k == Outcome.MATCHED.value}
    result.checks = _run_checks(con, spec)
    return result


def _measure_differences(row: dict, measures: List[Measure]) -> List[str]:
    out = []
    for m in measures:
        s = row.get(f"s_{m.column}")
        t = row.get(f"t_{m.column}")
        s = None if s is None or (isinstance(s, float) and s != s) else float(s)
        t = None if t is None or (isinstance(t, float) and t != t) else float(t)
        if not m.within_tolerance(s, t):
            out.append(f"{m.column}: source={s} target={t} diff={m.difference(s, t):+}")
    return out


def _run_checks(con: duckdb.DuckDBPyConnection, spec: Reconciliation) -> List[CheckResult]:
    results = []
    for check in spec.checks:
        view = "_recon_source" if check.side == "source" else "_recon_target"
        evaluated = con.execute(f"SELECT count(*) FROM {view}").fetchone()[0]
        # The expression states what must be TRUE; a NULL result is a failure,
        # since an expectation that could not be evaluated was not met.
        failed = con.execute(
            f"SELECT count(*) FROM {view} WHERE NOT coalesce(({check.expression}), FALSE)"
        ).fetchone()[0]
        results.append(
            CheckResult(
                name=check.name,
                side=check.side,
                severity=check.severity,
                evaluated=evaluated,
                failed=failed,
                description=check.description,
            )
        )
    return results
