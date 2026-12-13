from __future__ import annotations

from decimal import Decimal

import pytest

from despesas.migration.formula import FormulaError, evaluate_arithmetic
from despesas.migration.legacy_types import LEGACY_TYPE_MAP, PROPOSED_TYPE_MAP


@pytest.mark.parametrize(
    "expr,expected",
    [
        ("10+2.5", "12.5"),
        ("-(3-1)*2", "-4"),
        ("7/2", "3.5"),
        ("=10+2.5", "12.5"),
        ("+0.1+0.2", "0.3"),
    ],
)
def test_arithmetic_formulas(expr, expected):
    assert evaluate_arithmetic(expr) == Decimal(expected)


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os')",
        "A1+2",
        "2**3",
        "SUM(1,2)",
        "",
        "=",
        "1/0",
        "True+1",
        "1e999",
        "2%",
        "'a'",
    ],
)
def test_non_arithmetic_is_refused(expr):
    with pytest.raises(FormulaError):
        evaluate_arithmetic(expr)


def test_legacy_type_maps():
    assert LEGACY_TYPE_MAP == {"vbc": "rbc", "vcr": "rcr", "rdp": "dp"}
    assert PROPOSED_TYPE_MAP == {"if": "fe"}
