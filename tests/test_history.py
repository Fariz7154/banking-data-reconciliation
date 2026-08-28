"""Run history and drift detection over it."""

from datetime import datetime, timedelta

import pytest

from recon import history
from recon.config import Reconciliation
from recon.engine import run

SPEC = {
    "name": "unit",
    "keys": ["id"],
    "source": "SELECT * FROM src",
    "target": "SELECT * FROM tgt",
    "measures": [{"column": "amount", "abs_tolerance": 0.01}],
    "max_break_rate": 0.05,
}


def _result(con, source_rows, target_rows):
    con.execute("CREATE OR REPLACE TABLE src (id VARCHAR, amount DOUBLE)")
    con.execute("CREATE OR REPLACE TABLE tgt (id VARCHAR, amount DOUBLE)")
    con.executemany("INSERT INTO src VALUES (?, ?)", source_rows)
    con.executemany("INSERT INTO tgt VALUES (?, ?)", target_rows)
    return run(con, Reconciliation.from_dict(SPEC))


def _point(rate, tolerance=0.05):
    return history.HistoryPoint(
        run_at=datetime.now(), passed=rate <= tolerance, keys_reconciled=100,
        total_breaks=int(rate * 100), break_rate=rate, max_break_rate=tolerance,
    )


def test_a_run_is_recorded(con):
    result = _result(con, [("a", 1.0)], [("a", 1.0)])
    history.record(con, result)
    assert con.execute("SELECT count(*) FROM recon_run_history").fetchone()[0] == 1


def test_history_is_append_only(con):
    result = _result(con, [("a", 1.0)], [("a", 1.0)])
    for _ in range(3):
        history.record(con, result)
    assert len(history.trend(con, "unit")) == 3


def test_trend_returns_oldest_first(con):
    result = _result(con, [("a", 1.0)], [("a", 1.0)])
    base = datetime(2026, 1, 1)
    for i in range(3):
        history.record(con, result, run_at=base + timedelta(days=i))
    points = history.trend(con, "unit")
    assert [p.run_at for p in points] == [base, base + timedelta(days=1), base + timedelta(days=2)]


def test_trend_is_scoped_to_one_reconciliation(con):
    result = _result(con, [("a", 1.0)], [("a", 1.0)])
    history.record(con, result)
    assert history.trend(con, "some other control") == []


def test_break_counts_are_persisted_by_type(con):
    result = _result(con, [("a", 1.0), ("b", 2.0)], [("a", 9.0)])
    history.record(con, result)
    row = con.execute(
        "SELECT value_breaks, missing_in_target FROM recon_run_history"
    ).fetchone()
    assert row == (1, 1)


def test_trend_is_empty_before_any_run(con):
    history.ensure_table(con)
    assert history.trend(con, "unit") == []


@pytest.mark.parametrize("n", [0, 1, 3, 5])
def test_degrading_needs_enough_history_to_judge(n):
    """Two runs is not a trend. Refuse to call it one."""
    assert history.degrading([_point(0.9) for _ in range(n)], window=3) is False


def test_degrading_detects_a_worsening_control(con):
    points = [_point(0.01)] * 4 + [_point(0.04)] * 3
    assert history.degrading(points, window=3) is True


def test_a_stable_control_is_not_flagged(con):
    assert history.degrading([_point(0.02) for _ in range(8)], window=3) is False


def test_an_improving_control_is_not_flagged(con):
    points = [_point(0.04)] * 4 + [_point(0.01)] * 3
    assert history.degrading(points, window=3) is False


def test_degradation_is_detected_while_still_inside_tolerance(con):
    """The whole point: it degrades before it breaches."""
    points = [_point(0.001)] * 4 + [_point(0.02)] * 3
    assert all(p.within_tolerance for p in points)
    assert history.degrading(points, window=3) is True


def test_first_breaks_after_a_clean_history_are_flagged(con):
    points = [_point(0.0)] * 4 + [_point(0.005)] * 3
    assert history.degrading(points, window=3) is True
