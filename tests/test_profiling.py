from recon.profiling import anomalies, profile_table


def _table(con):
    con.execute(
        """CREATE TABLE t AS SELECT * FROM (VALUES
             ('a', 10.0, 'AED', 'x'),
             ('b', -5.0, 'AED', 'x'),
             ('c', NULL, 'AED', '   '),
             ('d', 0.0,  'AED', NULL)
           ) AS v(id, amount, currency, note)"""
    )
    return {p.column: p for p in profile_table(con, "t")}


def test_null_rate_is_measured_per_column(con):
    p = _table(con)
    assert p["amount"].nulls == 1
    assert abs(p["amount"].null_rate - 0.25) < 1e-9
    assert p["id"].nulls == 0


def test_numeric_columns_get_distribution_stats(con):
    p = _table(con)["amount"]
    assert p.min_value == "-5.0" and p.max_value == "10.0"
    assert p.negatives == 1
    assert p.zeroes == 1
    assert p.p50 is not None


def test_blank_strings_are_counted_separately_from_nulls(con):
    p = _table(con)["note"]
    assert p.nulls == 1
    assert p.blank_strings == 1  # the '   ' row, which passes any NOT NULL check


def test_constant_column_is_flagged(con):
    p = _table(con)["currency"]
    assert p.is_constant
    assert p.distinct == 1


def test_unique_key_column_is_recognised(con):
    assert _table(con)["id"].is_unique


def test_anomalies_summarise_what_needs_attention(con):
    _table(con)
    findings = " | ".join(anomalies(list(profile_table(con, "t"))))
    assert "amount" in findings and "negative" in findings
    assert "currency" in findings and "constant" in findings
    assert "note" in findings and "blank" in findings


def test_profile_accepts_an_inline_select(con):
    con.execute("CREATE TABLE t2 AS SELECT 1 AS a")
    profiles = profile_table(con, "SELECT a, a * 2 AS b FROM t2")
    assert {p.column for p in profiles} == {"a", "b"}
