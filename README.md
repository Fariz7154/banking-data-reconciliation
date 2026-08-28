# Banking Data Reconciliation

[![ci](https://github.com/Fariz7154/banking-data-reconciliation/actions/workflows/ci.yml/badge.svg)](https://github.com/Fariz7154/banking-data-reconciliation/actions/workflows/ci.yml)

A declarative reconciliation and data quality engine for financial reporting
datasets. You describe the control in YAML — two SQL sides, the keys that tie
them, the measures that must agree and the tolerance they must agree within —
and the engine classifies every key, reports the exceptions, and exits non-zero
when the run is outside tolerance so the scheduler stops the downstream report
rather than publishing numbers that did not tie out.

```
$ make demo

  General ledger vs sub-ledger (monthly close)
  --------------------------------------------
  source rows              20,000
  target rows              20,001
  keys reconciled          20,060
  matched                  19,773
  breaks                      287   (1.43%, tolerance 1.00%)
    VALUE_BREAK                144
    MISSING_IN_TARGET           71
    MISSING_IN_SOURCE           60
    DUPLICATE_KEY               12

  control totals
    amount_lcy        source 9,911,511,626.84   target 9,884,427,355.87   diff +27,084,270.97   <-- out

  checks
    [ok  ] posting_ref_populated                  0 / 20,000 failed
    [FAIL] cost_centre_populated                 85 / 20,000 failed
    [ok  ] currency_is_known                      0 / 20,000 failed

  RESULT: FAIL
```

## Why the control is declared, not coded

The people who know whether a 0.01 difference matters are the finance and
control teams, not whoever is on the engineering rota that week. So the
reconciliation is a YAML file they can read, review and sign off:

```yaml
name: General ledger vs sub-ledger (monthly close)
keys: [posting_ref]

source:
  query: SELECT posting_ref, amount_lcy, amount_fcy FROM subledger_postings WHERE ...
target:
  query: SELECT posting_ref, amount_lcy, amount_fcy FROM gl_entries WHERE ...

measures:
  - column: amount_lcy
    abs_tolerance: 0.01        # one fils, to absorb FX rounding
  - column: amount_fcy
    abs_tolerance: 0.01
    rel_tolerance: 0.0001      # 1bp, for large foreign-currency balances

max_break_rate: 0.01

checks:
  - name: cost_centre_populated
    side: source
    expression: cost_centre IS NOT NULL AND trim(cost_centre) <> ''
    description: A blank cost centre passes NOT NULL but breaks segment reporting.
```

## What it classifies

Every key lands in exactly one outcome — a property the test suite enforces:

| Outcome | Meaning |
|---|---|
| `MATCHED` | Present both sides, every measure within tolerance |
| `VALUE_BREAK` | Present both sides, a measure is outside tolerance |
| `MISSING_IN_TARGET` | In the sub-ledger, never reached the GL |
| `MISSING_IN_SOURCE` | In the GL with no sub-ledger backing — typically a manual journal |
| `DUPLICATE_KEY` | The key is not unique on one or both sides |

Duplicates are detected **before** the join, deliberately. A duplicated key fans
out a full outer join and inflates every count downstream of it, so it is
reported as its own class rather than producing a break report whose totals
nobody can tie back.

## The tolerance problem

The single most consequential piece of code here is eleven lines long.

A one-fils tolerance compared in binary floating point rejects a genuine 0.01
difference roughly half the time, because `0.01` is not representable and the
subtraction lands a unit in the last place above it. On the 20,000-row demo
month that turns **325 deliberate rounding differences into 236 phantom breaks**
— noise that gets a reconciliation control quietly ignored by the people who
have to clear it every morning.

So comparisons run in `Decimal`, quantised to the measure's scale:

```python
def within_tolerance(self, source, target):
    diff = abs(self.difference(source, target))     # Decimal, quantised to scale
    if diff <= Decimal(str(self.abs_tolerance)):
        return True
    base = max(abs(self._quantise(source)), abs(self._quantise(target)))
    return base > 0 and (diff / base) <= Decimal(str(self.rel_tolerance))
```

Both an absolute and a relative tolerance are supported because neither alone is
right: absolute-only flags every rounding difference on a billion-dirham
balance, relative-only ignores a 5,000 break on a small account.

## The test that matters

`tests/test_seed_reconciliation.py` seeds a ledger with a known number of each
break class and asserts the engine finds **exactly** those numbers — no more,
no fewer:

| Break class | Seeded | Detected |
|---|---:|---:|
| Postings missing from the GL | 71 | 71 |
| GL-only manual journals | 60 | 60 |
| Duplicated posting references | 12 | 12 |
| FX revaluation breaks | 144 | 144 |
| Sub-cent rounding differences | 325 | 0 (absorbed) |

An engine that finds every planted break is easy. One that finds every planted
break *and* stays silent about the 325 rounding differences is the useful one.

## The exception report

The Markdown report is for a ticket. `--html` writes the one a controller
actually clears from: a single self-contained file with the break table
filterable by type, the checks, the control totals, and the trend.

It reaches for nothing over the network — no CDN, no webfont, no chart library —
because it has to open from an email attachment on a locked-down bank laptop.
The trend line is hand-drawn SVG for exactly that reason, and there is a test
asserting no external request ever creeps in.

```bash
recon run recon/gl_vs_subledger.yml --html reports/exceptions.html
```

## Why a single run is not enough

A reconciliation tells you whether today tied out. It cannot tell you the break
rate has tripled over five runs while staying comfortably inside tolerance —
which is the shape most control failures actually have. **They degrade before
they breach, and the breach is the last thing that happens, not the first.**

So every run is appended to `recon_run_history`, and the report leads with the
trend against the tolerance line. When the recent runs are materially worse than
the earlier ones, the report says so in words:

> **This control is degrading.** The break rate over the last three runs is
> materially worse than the runs before them, whether or not it has breached
> tolerance yet.

The detection is deliberately crude — the mean of the last three runs against
the mean of everything before. A drifting control does not need a change-point
algorithm to be noticed; it needs someone to have looked. `test_history.py`
asserts it fires while still inside tolerance, stays quiet on a stable control,
and refuses to call two runs a trend.

## Profiling

The first question asked of any new feed is what is actually in it. `recon
profile` answers it per column, and then says which columns a steward should
actually look at:

```
$ recon profile subledger_postings

column                  type             nulls   null %  distinct             min             max
posting_ref             VARCHAR              0    0.0%    20,000 PST-2026-000000 PST-2026-002000
cost_centre             VARCHAR              0    0.0%         6                         CC-3001
amount_lcy              DOUBLE               0    0.0%    19,999     -1253260.24      3813096.34

worth a look:
  - cost_centre: 85 blank-but-not-null strings
  - amount_lcy: 4885 negative values
```

A whitespace-only string is a null wearing a disguise — it passes every
`NOT NULL` constraint and breaks every join — so it is counted separately.

## Run it

```bash
make setup     # venv + duckdb, pyyaml, pytest
make demo      # seed 20k postings with planted breaks, run the reconciliation
make test      # 79 tests
make profile   # column profile of the seeded sub-ledger
```

```bash
recon run recon/gl_vs_subledger.yml \
  --report reports/break_report.md \
  --html   reports/exceptions.html \
  --json   reports/summary.json
```

Exit codes: `0` pass, `1` outside tolerance or a failed error-severity check,
`3` malformed configuration.

## Layout

```
src/recon/
  config.py      YAML parsing, validation, Decimal tolerance arithmetic
  engine.py      full outer join, break classification, control totals, checks
  history.py     append-only run history and degradation detection
  profiling.py   per-column profile and the anomaly shortlist
  report.py      console summary and Markdown break report
  html_report.py self-contained HTML exception report with an SVG trend
  seed.py        demo ledger with deliberately planted breaks
  cli.py         recon run / recon profile
recon/
  gl_vs_subledger.yml    the worked example
tests/           79 tests
```

## Notes

DuckDB is the execution engine here so the whole thing runs from a clone with no
infrastructure. The SQL is ordinary ANSI — the sides are queries, so pointing
this at Oracle, Postgres or Snowflake is a connection change, not a rewrite.

## Licence

MIT
