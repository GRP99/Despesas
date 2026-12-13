"""Money and date parsing and Portuguese formatting."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

Cents = int

MIN_YEAR, MAX_YEAR = 1990, 2100

_DIGITS = re.compile(r"[0-9]+")
_PT_DATE = re.compile(r"([0-9]{2})/([0-9]{2})/([0-9]{4})")
_STRIPPED = ("€", " ", "\u00a0")
_MINUS_SIGNS = ("-", "\u2212")
_CENT = Decimal("0.01")
MAX_INTEGER_DIGITS = 15


class AmountError(ValueError):
    """The text is not a valid amount."""


class AmbiguousAmount(AmountError):
    """A lone non-decimal separator before exactly 3 digits."""


class AmountTooLarge(AmountError):
    """The integer part has more digits than any accepted amount."""


class DateError(ValueError):
    """The text is not a valid date in the accepted range."""


@dataclass(frozen=True)
class RoundedCents:
    cents: int
    rounded: bool


def parse_amount(text: str, decimal_separator: str = ",") -> Decimal:
    if decimal_separator not in (",", "."):
        raise ValueError(f"Separador decimal inválido: {decimal_separator!r}")
    negative, body = _split_sign(_clean(text))
    normalized = _normalize_separators(body, decimal_separator)
    if len(normalized.split(".")[0].lstrip("0")) > MAX_INTEGER_DIGITS:
        raise AmountTooLarge("Valor demasiado grande.")
    value = Decimal(normalized)
    return -value if negative else value


def _clean(text: str) -> str:
    for char in _STRIPPED:
        text = text.replace(char, "")
    return text


def _split_sign(text: str) -> tuple[bool, str]:
    negative = text[:1] in _MINUS_SIGNS
    body = text[1:] if negative else text
    if not body:
        raise AmountError("Valor vazio.")
    return negative, body


def _normalize_separators(body: str, decimal_separator: str) -> str:
    other = "." if decimal_separator == "," else ","
    if body.count(decimal_separator) > 1:
        raise AmountError(f"Valor inválido: {body}")
    if decimal_separator in body:
        integer, fraction = body.split(decimal_separator)
        return f"{_ungroup(integer, other, body)}.{_digits(fraction, body)}"
    if body.count(other) == 1:
        return _lone_separator(body, other)
    return _ungroup(body, other, body)


def _lone_separator(body: str, other: str) -> str:
    integer, tail = body.split(other)
    if len(tail) == 3:
        raise AmbiguousAmount(f"Valor ambíguo: {body}")
    if len(tail) not in (1, 2):
        raise AmountError(f"Valor inválido: {body}")
    return f"{_digits(integer, body)}.{_digits(tail, body)}"


def _ungroup(text: str, separator: str, context: str) -> str:
    groups = text.split(separator)
    if len(groups) == 1:
        return _digits(text, context)
    sizes_ok = 1 <= len(groups[0]) <= 3 and all(len(group) == 3 for group in groups[1:])
    if not sizes_ok:
        raise AmountError(f"Separadores de milhares inválidos: {context}")
    return "".join(_digits(group, context) for group in groups)


def _digits(part: str, context: str) -> str:
    if not _DIGITS.fullmatch(part):
        raise AmountError(f"Valor inválido: {context}")
    return part


def to_cents(value: Decimal) -> RoundedCents:
    try:
        quantized = value.quantize(_CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise AmountTooLarge("Valor demasiado grande.") from exc
    return RoundedCents(int(quantized * 100), quantized != value)


def format_eur(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    euros, remainder = divmod(abs(cents), 100)
    grouped = f"{euros:,}".replace(",", ".")
    return f"{sign}{grouped},{remainder:02d} €"


def check_year(value: date) -> date:
    if not MIN_YEAR <= value.year <= MAX_YEAR:
        raise DateError(f"O ano tem de estar entre {MIN_YEAR} e {MAX_YEAR}.")
    return value


def parse_pt_date(text: str) -> date:
    match = _PT_DATE.fullmatch(text.strip())
    if match is None:
        raise DateError(f"Data inválida, use dd/mm/aaaa: {text}")
    day, month, year = (int(part) for part in match.groups())
    try:
        parsed = date(year, month, day)
    except ValueError as exc:
        raise DateError(f"Data inexistente: {text}") from exc
    return check_year(parsed)


def format_pt_date(value: date) -> str:
    return f"{value.day:02d}/{value.month:02d}/{value.year:04d}"
