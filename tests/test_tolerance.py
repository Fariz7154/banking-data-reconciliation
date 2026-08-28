"""Tolerance arithmetic -- the part that decides what a human has to investigate."""

from decimal import Decimal

import pytest

from recon.config import Measure

FILS = Measure(column="amount_lcy", abs_tolerance=0.01, scale=2)
BPS = Measure(column="amount_fcy", abs_tolerance=0.01, rel_tolerance=0.0001, scale=2)


def test_exact_match_is_within_tolerance():
    assert FILS.within_tolerance(1234.56, 1234.56)


@pytest.mark.parametrize("base", [10.0, 999.99, 123456.78, 9_876_543.21, 1_000_000_000.00])
def test_one_fils_difference_is_absorbed_at_every_magnitude(base):
    """The float-comparison trap: 0.01 is not representable in binary.

    A naive ``abs(a - b) <= 0.01`` rejects this for roughly half of all inputs,
    which is how a reconciliation ends up reporting hundreds of phantom breaks.
    """
    assert FILS.within_tolerance(base, base + 0.01)
    assert FILS.within_tolerance(base, base - 0.01)


def test_two_fils_difference_is_a_break():
    assert not FILS.within_tolerance(1000.00, 1000.02)


def test_relative_tolerance_scales_with_the_balance():
    # 1bp of 10,000,000 is 1,000 -- inside tolerance.
    assert BPS.within_tolerance(10_000_000.00, 10_000_900.00)
    # 2bp of the same balance is not.
    assert not BPS.within_tolerance(10_000_000.00, 10_002_000.00)


def test_relative_tolerance_does_not_rescue_a_small_account():
    """1bp of 500 is 5 fils, so a 5.00 break on a small balance still reports."""
    assert not BPS.within_tolerance(500.00, 505.00)


def test_absolute_only_measure_ignores_relative():
    assert not FILS.within_tolerance(10_000_000.00, 10_000_900.00)


def test_nulls_on_both_sides_match():
    assert FILS.within_tolerance(None, None)


def test_null_against_a_value_is_a_break():
    assert not FILS.within_tolerance(None, 100.00)
    assert not FILS.within_tolerance(100.00, None)


def test_null_against_zero_is_not_a_break():
    """A missing amount and a booked zero are the same number, not a break."""
    assert FILS.within_tolerance(None, 0.0)


def test_difference_is_signed_and_quantised():
    assert FILS.difference(100.005, 100.00) == Decimal("0.01")   # half-up
    assert FILS.difference(100.00, 100.50) == Decimal("-0.50")


def test_sign_flip_is_always_a_break():
    assert not FILS.within_tolerance(1000.00, -1000.00)
