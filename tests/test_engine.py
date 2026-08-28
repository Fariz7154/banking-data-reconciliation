"""Engine behaviour, against small hand-built tables where the answer is obvious."""

from recon.config import Reconciliation
from recon.engine import Outcome, run

SPEC = {
    "name": "unit",
    "keys": ["id"],
    "source": "SELECT * FROM src",
    "target": "SELECT * FROM tgt",
    "measures": [{"column": "amount", "abs_tolerance": 0.01, "scale": 2}],
    "max_break_rate": 0.0,
}


def _setup(con, source_rows, target_rows):
    con.execute("CREATE TABLE src (id VARCHAR, amount DOUBLE)")
    con.execute("CREATE TABLE tgt (id VARCHAR, amount DOUBLE)")
    if source_rows:
        con.executemany("INSERT INTO src VALUES (?, ?)", source_rows)
    if target_rows:
        con.executemany("INSERT INTO tgt VALUES (?, ?)", target_rows)
    return Reconciliation.from_dict(SPEC)


def test_identical_sides_reconcile_clean(con):
    spec = _setup(con, [("a", 10.0), ("b", 20.0)], [("a", 10.0), ("b", 20.0)])
    result = run(con, spec)
    assert result.matched == 2
    assert result.total_breaks == 0
    assert result.passed


def test_row_only_in_source_is_missing_in_target(con):
    spec = _setup(con, [("a", 10.0), ("b", 20.0)], [("a", 10.0)])
    result = run(con, spec)
    assert result.counts[Outcome.MISSING_IN_TARGET.value] == 1
    assert result.breaks[0]["key"] == {"id": "b"}


def test_row_only_in_target_is_missing_in_source(con):
    spec = _setup(con, [("a", 10.0)], [("a", 10.0), ("z", 5.0)])
    result = run(con, spec)
    assert result.counts[Outcome.MISSING_IN_SOURCE.value] == 1


def test_amount_outside_tolerance_is_a_value_break(con):
    spec = _setup(con, [("a", 100.00)], [("a", 100.05)])
    result = run(con, spec)
    assert result.counts[Outcome.VALUE_BREAK.value] == 1
    assert "diff=+-0.05".replace("+-", "-") in result.breaks[0]["detail"]


def test_amount_inside_tolerance_matches(con):
    spec = _setup(con, [("a", 100.00)], [("a", 100.01)])
    result = run(con, spec)
    assert result.matched == 1 and result.total_breaks == 0


def test_duplicate_key_is_its_own_break_class_and_not_double_counted(con):
    """A duplicated key fans out the join; it must be reported once, not N times."""
    spec = _setup(con, [("a", 10.0), ("a", 10.0), ("b", 5.0)], [("a", 10.0), ("b", 5.0)])
    result = run(con, spec)
    assert result.counts[Outcome.DUPLICATE_KEY.value] == 1
    assert result.counts.get(Outcome.VALUE_BREAK.value, 0) == 0
    assert result.matched == 1  # only "b" reconciles


def test_control_totals_are_reported_even_when_keys_match(con):
    spec = _setup(con, [("a", 100.00), ("b", 50.00)], [("a", 100.00), ("b", 50.00)])
    result = run(con, spec)
    totals = result.control_totals["amount"]
    assert totals["source"] == 150.00 and totals["difference"] == 0.0


def test_break_rate_tolerance_decides_pass_or_fail(con):
    rows_src = [(f"k{i}", 1.0) for i in range(100)]
    rows_tgt = [(f"k{i}", 1.0) for i in range(99)]  # one missing -> 1% break rate
    con.execute("CREATE TABLE src (id VARCHAR, amount DOUBLE)")
    con.execute("CREATE TABLE tgt (id VARCHAR, amount DOUBLE)")
    con.executemany("INSERT INTO src VALUES (?, ?)", rows_src)
    con.executemany("INSERT INTO tgt VALUES (?, ?)", rows_tgt)

    strict = run(con, Reconciliation.from_dict({**SPEC, "max_break_rate": 0.0}))
    assert not strict.passed

    tolerant = run(con, Reconciliation.from_dict({**SPEC, "max_break_rate": 0.01}))
    assert tolerant.passed
    assert abs(tolerant.break_rate - 0.01) < 1e-9


def test_failing_error_check_fails_the_run_even_with_zero_breaks(con):
    spec_dict = {
        **SPEC,
        "checks": [{"name": "amount_positive", "side": "source", "expression": "amount > 0"}],
    }
    con.execute("CREATE TABLE src (id VARCHAR, amount DOUBLE)")
    con.execute("CREATE TABLE tgt (id VARCHAR, amount DOUBLE)")
    con.executemany("INSERT INTO src VALUES (?, ?)", [("a", -5.0)])
    con.executemany("INSERT INTO tgt VALUES (?, ?)", [("a", -5.0)])

    result = run(con, Reconciliation.from_dict(spec_dict))
    assert result.total_breaks == 0
    assert not result.passed
    assert [c.name for c in result.failed_checks] == ["amount_positive"]


def test_warning_check_does_not_fail_the_run(con):
    spec_dict = {
        **SPEC,
        "checks": [
            {"name": "amount_positive", "side": "source", "expression": "amount > 0", "severity": "warn"}
        ],
    }
    con.execute("CREATE TABLE src (id VARCHAR, amount DOUBLE)")
    con.execute("CREATE TABLE tgt (id VARCHAR, amount DOUBLE)")
    con.executemany("INSERT INTO src VALUES (?, ?)", [("a", -5.0)])
    con.executemany("INSERT INTO tgt VALUES (?, ?)", [("a", -5.0)])

    result = run(con, Reconciliation.from_dict(spec_dict))
    assert result.passed
    assert result.checks[0].failed == 1


def test_null_expression_result_counts_as_a_check_failure(con):
    """``amount > 0`` is NULL when amount is NULL -- an unmet expectation, not a pass."""
    spec_dict = {
        **SPEC,
        "checks": [{"name": "amount_positive", "side": "source", "expression": "amount > 0"}],
    }
    con.execute("CREATE TABLE src (id VARCHAR, amount DOUBLE)")
    con.execute("CREATE TABLE tgt (id VARCHAR, amount DOUBLE)")
    con.executemany("INSERT INTO src VALUES (?, ?)", [("a", None)])
    con.executemany("INSERT INTO tgt VALUES (?, ?)", [("a", None)])

    result = run(con, Reconciliation.from_dict(spec_dict))
    assert result.checks[0].failed == 1


def test_every_key_lands_in_exactly_one_outcome(con):
    spec = _setup(
        con,
        [("a", 10.0), ("b", 20.0), ("c", 30.0), ("d", 40.0)],
        [("a", 10.0), ("b", 25.0), ("e", 50.0)],
    )
    result = run(con, spec)
    # a matched, b value break, c+d missing in target, e missing in source
    assert result.matched == 1
    assert result.counts[Outcome.VALUE_BREAK.value] == 1
    assert result.counts[Outcome.MISSING_IN_TARGET.value] == 2
    assert result.counts[Outcome.MISSING_IN_SOURCE.value] == 1
    assert result.reconciled_keys == 5
