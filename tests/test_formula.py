from __future__ import annotations

from decimal import Decimal

import pytest

from despesas.migration.formula import (
    FormulaError,
    FormulaNumbers,
    evaluate_arithmetic,
    formula_numbers,
)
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


def _numbers(additive=(), other=()):
    return FormulaNumbers(tuple(Decimal(v) for v in additive), tuple(Decimal(v) for v in other))


@pytest.mark.parametrize(
    "formula,expected",
    [
        ("=1000+D3-5", _numbers(["1000", "-5"])),
        ("=-5+D3", _numbers(["-5"])),
        ("=D3--5", _numbers(["5"])),
        ("='2024'!O16+500", _numbers(["500"])),
        ("=D11*2", _numbers(other=["2"])),
        ("=D11-(5+3)", _numbers(other=["5", "3"])),
        ("=D11+5%", _numbers(other=["5"])),
        ("=D11*-2", _numbers(other=["-2"])),
        ("=D11/4+1.5", _numbers(["1.5"], ["4"])),
        ("=2*D11+5", _numbers(["5"], ["2"])),
        ("=D11+2^3", _numbers(other=["2", "3"])),
        ("=D11+5>3", _numbers(other=["5", "3"])),
        ("=D15-SUMIFS(A:A,B:B,2)+150", _numbers(["150"])),
        ("={1,2}+3", _numbers(["3"])),
        ("=D3", _numbers()),
        ("=SUM(", _numbers()),
    ],
)
def test_formula_numbers_split_additive_constants(formula, expected):
    assert formula_numbers(formula) == expected
