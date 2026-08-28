"""Reconciliation configuration.

A reconciliation is declared in YAML, not written in Python, because the people
who know whether a 0.01 difference matters are the finance and control teams --
not whoever is on the engineering rota that week. The YAML is the artefact they
review and sign off; this module is only the parser and validator for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List

import yaml


class ConfigError(ValueError):
    """Raised when a reconciliation definition is malformed."""


@dataclass(frozen=True)
class Side:
    """One side of a reconciliation: a name and the SQL that produces its rows."""

    name: str
    query: str

    @staticmethod
    def parse(name: str, raw: Any, base_dir: Path) -> "Side":
        if isinstance(raw, str):
            return Side(name=name, query=raw)
        if not isinstance(raw, dict):
            raise ConfigError(f"side {name!r} must be a SQL string or a mapping")
        if "query" in raw:
            return Side(name=raw.get("name", name), query=raw["query"])
        if "query_file" in raw:
            path = base_dir / raw["query_file"]
            if not path.exists():
                raise ConfigError(f"side {name!r} references missing file {path}")
            return Side(name=raw.get("name", name), query=path.read_text())
        raise ConfigError(f"side {name!r} needs either 'query' or 'query_file'")


@dataclass(frozen=True)
class Measure:
    """A numeric column compared across the two sides, with its tolerance.

    Both an absolute and a relative tolerance are supported because neither
    alone is right: an absolute-only rule flags every rounding difference on a
    billion-dirham balance, and a relative-only rule ignores a 5,000 break on a
    small account.

    The comparison runs in ``Decimal``, not float. A one-fils tolerance compared
    in binary floating point rejects a genuine 0.01 difference roughly half the
    time, because ``0.01`` is not representable and the subtraction lands a unit
    in the last place above it. On a 20,000-row month-end that turns a few
    hundred non-breaks into breaks -- the exact false-positive noise that gets a
    reconciliation control ignored by the people who have to clear it.
    """

    column: str
    abs_tolerance: float = 0.0
    rel_tolerance: float = 0.0
    scale: int = 2

    def _quantise(self, value: float | None) -> Decimal:
        exponent = Decimal(1).scaleb(-self.scale)
        return Decimal(str(value or 0.0)).quantize(exponent, rounding=ROUND_HALF_UP)

    def difference(self, source: float | None, target: float | None) -> Decimal:
        """Signed source-minus-target difference at the measure's scale."""
        return self._quantise(source) - self._quantise(target)

    def within_tolerance(self, source: float | None, target: float | None) -> bool:
        if source is None and target is None:
            return True
        diff = abs(self.difference(source, target))
        if diff <= Decimal(str(self.abs_tolerance)):
            return True
        if not self.rel_tolerance:
            return False
        base = max(abs(self._quantise(source)), abs(self._quantise(target)))
        return base > 0 and (diff / base) <= Decimal(str(self.rel_tolerance))


@dataclass(frozen=True)
class Check:
    """A standalone expectation evaluated as SQL against one side."""

    name: str
    side: str
    expression: str
    severity: str = "error"
    description: str = ""


@dataclass(frozen=True)
class Reconciliation:
    name: str
    description: str
    keys: List[str]
    source: Side
    target: Side
    measures: List[Measure] = field(default_factory=list)
    checks: List[Check] = field(default_factory=list)
    max_break_rate: float = 0.0
    base_dir: Path = Path(".")

    @staticmethod
    def load(path: str | Path) -> "Reconciliation":
        path = Path(path)
        raw = yaml.safe_load(path.read_text())
        return Reconciliation.from_dict(raw, base_dir=path.parent)

    @staticmethod
    def from_dict(raw: Dict[str, Any], base_dir: Path = Path(".")) -> "Reconciliation":
        for required in ("name", "keys", "source", "target"):
            if required not in raw:
                raise ConfigError(f"reconciliation is missing required key {required!r}")

        keys = raw["keys"]
        if isinstance(keys, str):
            keys = [keys]
        if not keys:
            raise ConfigError("at least one key column is required")

        measures = [
            Measure(
                column=m["column"] if isinstance(m, dict) else m,
                abs_tolerance=float(m.get("abs_tolerance", 0.0)) if isinstance(m, dict) else 0.0,
                rel_tolerance=float(m.get("rel_tolerance", 0.0)) if isinstance(m, dict) else 0.0,
                scale=int(m.get("scale", 2)) if isinstance(m, dict) else 2,
            )
            for m in raw.get("measures", [])
        ]

        checks = []
        for c in raw.get("checks", []):
            if "name" not in c or "expression" not in c:
                raise ConfigError("every check needs a 'name' and an 'expression'")
            side = c.get("side", "source")
            if side not in ("source", "target"):
                raise ConfigError(f"check {c['name']!r} has unknown side {side!r}")
            checks.append(
                Check(
                    name=c["name"],
                    side=side,
                    expression=c["expression"],
                    severity=c.get("severity", "error"),
                    description=c.get("description", ""),
                )
            )

        return Reconciliation(
            name=raw["name"],
            description=raw.get("description", ""),
            keys=list(keys),
            source=Side.parse("source", raw["source"], base_dir),
            target=Side.parse("target", raw["target"], base_dir),
            measures=measures,
            checks=checks,
            max_break_rate=float(raw.get("max_break_rate", 0.0)),
            base_dir=base_dir,
        )
