"""The HTML exception report.

It has to open on a locked-down bank laptop from an email attachment, so the
hard requirement is that it reaches for nothing over the network.
"""

import re
from datetime import datetime
from html.parser import HTMLParser

from recon import history, html_report
from recon.config import Reconciliation
from recon.engine import run

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

SPEC = {
    "name": "unit control",
    "keys": ["id"],
    "source": "SELECT * FROM src",
    "target": "SELECT * FROM tgt",
    "measures": [{"column": "amount", "abs_tolerance": 0.01}],
    "max_break_rate": 0.0,
    "checks": [{"name": "amount_positive", "side": "source", "expression": "amount > 0",
                "description": "Negative postings need a credit note."}],
}


class _Balance(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack:
            self.errors.append(f"stray </{tag}>")
        elif self.stack[-1] != tag:
            self.errors.append(f"</{tag}> closes <{self.stack[-1]}>")
        else:
            self.stack.pop()


def _result(con, source_rows=None, target_rows=None):
    con.execute("CREATE OR REPLACE TABLE src (id VARCHAR, amount DOUBLE)")
    con.execute("CREATE OR REPLACE TABLE tgt (id VARCHAR, amount DOUBLE)")
    con.executemany("INSERT INTO src VALUES (?, ?)", source_rows or [("a", 10.0), ("b", 20.0)])
    con.executemany("INSERT INTO tgt VALUES (?, ?)", target_rows or [("a", 10.0)])
    return run(con, Reconciliation.from_dict(SPEC))


def _points(rates, tolerance=0.0):
    return [
        history.HistoryPoint(datetime(2026, 1, i + 1), r <= tolerance, 100, int(r * 100), r, tolerance)
        for i, r in enumerate(rates)
    ]


def test_report_is_well_formed_html(con):
    parser = _Balance()
    parser.feed(html_report.render(_result(con)))
    assert parser.errors == []
    assert parser.stack == []


def test_report_makes_no_external_requests(con):
    """No CDN, no webfont, no tracking pixel -- it must open with no network."""
    out = html_report.render(_result(con))
    assert not re.search(r'(src|href)\s*=\s*"https?://', out)
    assert "fetch(" not in out and "XMLHttpRequest" not in out


def test_report_states_the_failure_prominently(con):
    out = html_report.render(_result(con))
    assert 'class="pill fail"' in out
    assert "MISSING_IN_TARGET" in out


def test_a_passing_run_is_labelled_pass(con):
    out = html_report.render(_result(con, [("a", 10.0)], [("a", 10.0)]))
    assert 'class="pill pass"' in out


def test_break_rows_carry_a_filterable_outcome(con):
    out = html_report.render(_result(con))
    assert out.count('data-outcome="') >= 1
    assert 'data-filter="ALL"' in out


def test_check_descriptions_reach_the_report(con):
    out = html_report.render(_result(con))
    assert "Negative postings need a credit note." in out


def test_single_run_says_the_trend_is_not_ready(con):
    out = html_report.render(_result(con), _points([0.02]))
    assert "Not enough history" in out
    assert "<polyline" not in out


def test_trend_chart_appears_once_there_is_history(con):
    out = html_report.render(_result(con), _points([0.01, 0.02, 0.03, 0.05]))
    assert "<polyline points=" in out
    assert out.count("<circle") == 4
    assert "last 4 run" in out


def test_degrading_control_gets_an_explicit_warning(con):
    out = html_report.render(_result(con), _points([0.001] * 4 + [0.02] * 3))
    assert "This control is degrading" in out


def test_stable_control_gets_no_warning(con):
    out = html_report.render(_result(con), _points([0.02] * 8))
    assert "This control is degrading" not in out


def test_break_detail_is_capped_but_the_true_total_is_stated(con):
    rows_src = [(f"k{i}", 1.0) for i in range(50)]
    result = _result(con, rows_src, [("k0", 1.0)])
    out = html_report.render(result, max_rows=10)
    assert out.count('data-outcome="') == 10
    assert "10 of 49" in out


def test_values_from_the_data_are_html_escaped(con):
    """Keys come from source data; a stray angle bracket must not become markup."""
    result = _result(con, [("<script>alert(1)</script>", 1.0)], [])
    out = html_report.render(result)
    assert "<script>alert(1)</script>" not in out
    assert "&lt;script&gt;" in out
