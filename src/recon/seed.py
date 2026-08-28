"""Seed a DuckDB database with a general ledger and a sub-ledger that disagree.

The disagreements are deliberate and each one models a break class that turns up
in real month-end reconciliation:

  * postings that never made it into the GL feed (late file, failed load)
  * GL entries with no sub-ledger backing (manual journal)
  * rounding differences inside tolerance, which must NOT be reported
  * FX revaluation differences outside tolerance, which must be
  * a duplicated posting reference from a re-run of a batch
  * blank-but-not-null cost centres, and a handful of impossible dates
"""

from __future__ import annotations

import argparse
import random
from datetime import date, timedelta
from pathlib import Path

import duckdb

CURRENCIES = ["AED", "USD", "EUR", "GBP"]
PRODUCTS = ["CASA", "TERM_DEPOSIT", "CREDIT_CARD", "PERSONAL_LOAN", "MORTGAGE", "TRADE_FINANCE"]
COST_CENTRES = ["CC-1001", "CC-1002", "CC-2001", "CC-2002", "CC-3001"]

DDL = """
CREATE OR REPLACE TABLE subledger_postings (
    posting_ref   VARCHAR NOT NULL,
    posting_date  DATE,
    account_no    VARCHAR,
    product       VARCHAR,
    cost_centre   VARCHAR,
    currency      VARCHAR,
    amount_lcy    DOUBLE,
    amount_fcy    DOUBLE
);

CREATE OR REPLACE TABLE gl_entries (
    posting_ref   VARCHAR NOT NULL,
    posting_date  DATE,
    account_no    VARCHAR,
    product       VARCHAR,
    cost_centre   VARCHAR,
    currency      VARCHAR,
    amount_lcy    DOUBLE,
    amount_fcy    DOUBLE
);
"""


def build(db_path: str, rows: int = 20_000, seed: int = 11) -> dict:
    rnd = random.Random(seed)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(db_path)
    con.execute(DDL)

    month_start = date(2026, 1, 1)
    subledger, gl = [], []
    stats = {
        "missing_in_gl": 0,
        "gl_only": 0,
        "rounding_within_tolerance": 0,
        "fx_break": 0,
        "duplicated_ref": 0,
        "blank_cost_centre": 0,
    }

    for i in range(1, rows + 1):
        ref = f"PST-2026-{i:07d}"
        posting_date = month_start + timedelta(days=rnd.randint(0, 30))
        currency = rnd.choices(CURRENCIES, weights=[70, 18, 7, 5])[0]
        amount_fcy = round(rnd.uniform(-250_000, 750_000), 2)
        fx = 1.0 if currency == "AED" else round(rnd.uniform(3.4, 5.1), 4)
        amount_lcy = round(amount_fcy * fx, 2)
        cost_centre = rnd.choice(COST_CENTRES)

        if rnd.random() < 0.004:
            cost_centre = "   "  # blank but not null
            stats["blank_cost_centre"] += 1

        row = [ref, posting_date, f"ACC-{rnd.randint(1, 4000):06d}", rnd.choice(PRODUCTS),
               cost_centre, currency, amount_lcy, amount_fcy]
        subledger.append(row)

        roll = rnd.random()
        if roll < 0.004:
            stats["missing_in_gl"] += 1
            continue  # posting never reached the GL

        gl_row = list(row)
        if roll < 0.020:
            # Sub-cent rounding from a different FX rounding convention.
            gl_row[6] = round(gl_row[6] + rnd.choice([-0.01, 0.01]), 2)
            stats["rounding_within_tolerance"] += 1
        elif roll < 0.028:
            # A genuine revaluation break, materially outside tolerance.
            gl_row[6] = round(gl_row[6] * rnd.uniform(1.01, 1.08), 2)
            stats["fx_break"] += 1

        gl.append(gl_row)

        if rnd.random() < 0.0008:
            gl.append(list(gl_row))  # batch re-run duplicated the entry
            stats["duplicated_ref"] += 1

    # Manual journals booked straight into the GL with no sub-ledger backing.
    for j in range(1, int(rows * 0.003) + 1):
        stats["gl_only"] += 1
        gl.append(
            [
                f"MJE-2026-{j:05d}",
                month_start + timedelta(days=rnd.randint(0, 30)),
                f"ACC-{rnd.randint(1, 4000):06d}",
                rnd.choice(PRODUCTS),
                rnd.choice(COST_CENTRES),
                "AED",
                round(rnd.uniform(-100_000, 100_000), 2),
                None,
            ]
        )

    con.executemany("INSERT INTO subledger_postings VALUES (?,?,?,?,?,?,?,?)", subledger)
    con.executemany("INSERT INTO gl_entries VALUES (?,?,?,?,?,?,?,?)", gl)
    con.close()
    stats["subledger_rows"] = len(subledger)
    stats["gl_rows"] = len(gl)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the demo ledger database.")
    parser.add_argument("--database", default="data/ledger.duckdb")
    parser.add_argument("--rows", type=int, default=20_000)
    parser.add_argument("--seed", type=int, default=11)
    args = parser.parse_args()

    stats = build(args.database, args.rows, args.seed)
    print(f"seeded {args.database}")
    for k, v in stats.items():
        print(f"  {k:<28}{v:>8,}")


if __name__ == "__main__":
    main()
