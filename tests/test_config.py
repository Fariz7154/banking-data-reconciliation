import pytest

from recon.config import ConfigError, Reconciliation

MINIMAL = {
    "name": "test",
    "keys": "id",
    "source": "SELECT 1 AS id",
    "target": {"query": "SELECT 1 AS id"},
}


def test_scalar_key_is_promoted_to_a_list():
    spec = Reconciliation.from_dict(MINIMAL)
    assert spec.keys == ["id"]


def test_string_and_mapping_sides_both_parse():
    spec = Reconciliation.from_dict(MINIMAL)
    assert spec.source.query.strip() == "SELECT 1 AS id"
    assert spec.target.query.strip() == "SELECT 1 AS id"


def test_measure_shorthand_defaults_to_zero_tolerance():
    spec = Reconciliation.from_dict({**MINIMAL, "measures": ["amount"]})
    measure = spec.measures[0]
    assert measure.column == "amount"
    assert measure.abs_tolerance == 0.0 and measure.scale == 2


@pytest.mark.parametrize("missing", ["name", "keys", "source", "target"])
def test_missing_required_key_is_rejected(missing):
    raw = {k: v for k, v in MINIMAL.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        Reconciliation.from_dict(raw)


def test_empty_key_list_is_rejected():
    with pytest.raises(ConfigError, match="key column"):
        Reconciliation.from_dict({**MINIMAL, "keys": []})


def test_check_with_unknown_side_is_rejected():
    raw = {**MINIMAL, "checks": [{"name": "c", "expression": "1=1", "side": "sideways"}]}
    with pytest.raises(ConfigError, match="sideways"):
        Reconciliation.from_dict(raw)


def test_check_without_an_expression_is_rejected():
    with pytest.raises(ConfigError, match="expression"):
        Reconciliation.from_dict({**MINIMAL, "checks": [{"name": "c"}]})
