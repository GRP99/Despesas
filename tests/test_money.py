from datetime import date
from decimal import Decimal

import pytest

from despesas.domain.money import (
    AmbiguousAmount,
    AmountError,
    AmountTooLarge,
    DateError,
    RoundedCents,
    format_eur,
    format_pt_date,
    parse_amount,
    parse_pt_date,
    to_cents,
)


@pytest.mark.parametrize("text,sep,expected", [
    ("1.234,56", ",", "1234.56"), ("12,5", ",", "12.5"), ("-0,99", ",", "-0.99"),
    ("12.50 €", ",", "12.50"), ("€ 1 234,00", ",", "1234.00"),
    ("1,234.56", ".", "1234.56"), ("\u221212,00", ",", "-12.00"), ("1,2345", ",", "1.2345")])
def test_parse_amount_accepts_common_forms(text, sep, expected):
    assert parse_amount(text, sep) == Decimal(expected)


@pytest.mark.parametrize("text,sep", [("1.234", ","), ("1,234", ".")])
def test_lone_separator_with_three_digits_is_ambiguous(text, sep):
    with pytest.raises(AmbiguousAmount):
        parse_amount(text, sep)


@pytest.mark.parametrize("text", ["", "abc", "12,3,4", "1.2.3,4"])
def test_garbage_raises_amount_error(text):
    with pytest.raises(AmountError):
        parse_amount(text, ",")


def test_to_cents_rounds_half_up_and_reports_it():
    assert to_cents(Decimal("1.005")) == RoundedCents(101, True)
    assert to_cents(Decimal("-1.005")) == RoundedCents(-101, True)
    assert to_cents(Decimal("12.50")) == RoundedCents(1250, False)


def test_format_eur():
    assert (format_eur(-123456), format_eur(0), format_eur(-5)) == (
        "-1.234,56 €", "0,00 €", "-0,05 €")


def test_pt_dates():
    assert parse_pt_date("31/12/2025") == date(2025, 12, 31)
    assert format_pt_date(date(2026, 1, 5)) == "05/01/2026"
    for bad in ("2025-12-31", "31/02/2025", "", "01/01/1989", "01/01/2101"):
        with pytest.raises(DateError):
            parse_pt_date(bad)


def test_parse_amount_rejects_more_than_15_integer_digits():
    assert parse_amount("1" * 15 + ",99") == Decimal("1" * 15 + ".99")
    with pytest.raises(AmountTooLarge, match="Valor demasiado grande"):
        parse_amount("1" * 27)
    with pytest.raises(AmountError):
        parse_amount("-" + "9" * 16 + ",00")


def test_to_cents_turns_invalid_operation_into_amount_error():
    with pytest.raises(AmountError, match="Valor demasiado grande"):
        to_cents(Decimal("9" * 40))
