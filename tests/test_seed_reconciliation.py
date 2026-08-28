"""End-to-end: the engine must find exactly the breaks the seeder planted.

This is the test that matters most. The seeder knows how many of each break
class it injected; the engine is told nothing. If the two numbers agree the
engine is neither missing breaks nor inventing them -- and the 325 deliberate
sub-cent rounding differences must be absorbed rather than reported, which is
what separates a usable control from one nobody clears.
"""

import duckdb
import pytest

from recon.config import Reconciliation
from recon.engine import Outcome, run
from recon.seed import build


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    db = tmp_path_factory.mktemp("recon") / "ledger.duckdb"
    stats = build(str(db), rows=20_000, seed=11)
    con = duckdb.connect(str(db), read_only=True)
    spec = Reconciliation.load("recon/gl_vs_subledger.yml")
    result = run(con, spec)
    con.close()
    return stats, result


def test_missing_in_target_matches_the_seeded_count(seeded):
    stats, result = seeded
    assert result.counts[Outcome.MISSING_IN_TARGET.value] == stats["missing_in_gl"]


def test_missing_in_source_matches_the_seeded_manual_journals(seeded):
    stats, result = seeded
    assert result.counts[Outcome.MISSING_IN_SOURCE.value] == stats["gl_only"]


def test_duplicates_match_the_seeded_batch_rerun(seeded):
    stats, result = seeded
    assert result.counts[Outcome.DUPLICATE_KEY.value] == stats["duplicated_ref"]


def test_value_breaks_are_exactly_the_fx_breaks(seeded):
    """No more, no fewer -- the rounding differences must not leak in here."""
    stats, result = seeded
    assert result.counts[Outcome.VALUE_BREAK.value] == stats["fx_break"]


def test_rounding_differences_are_absorbed_not_reported(seeded):
    stats, result = seeded
    assert stats["rounding_within_tolerance"] > 300  # they were really injected
    assert result.counts[Outcome.VALUE_BREAK.value] < stats["rounding_within_tolerance"]


def test_blank_cost_centres_are_caught_by_a_check_not_by_the_join(seeded):
    stats, result = seeded
    check = next(c for c in result.checks if c.name == "cost_centre_populated")
    assert check.failed == stats["blank_cost_centre"]


def test_the_run_fails_because_breaks_exceed_tolerance(seeded):
    _, result = seeded
    assert not result.passed
    assert result.break_rate > result.max_break_rate


def test_every_key_is_classified(seeded):
    _, result = seeded
    assert result.reconciled_keys == result.matched + result.total_breaks
