"""Parse the movement entry form into a draft or Portuguese field errors."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date

from despesas.domain.money import (
    MAX_YEAR,
    MIN_YEAR,
    AmbiguousAmount,
    AmountError,
    AmountTooLarge,
    DateError,
    parse_amount,
    parse_pt_date,
    to_cents,
)
from despesas.domain.movement_types import MovementType
from despesas.storage.movements import MovementDraft

MAX_ABS_CENTS = 100_000_000_000 - 1
MAX_ID = 2**63 - 1
TOO_LARGE = "Use um valor inferior a 1.000.000.000,00 €"
_TYPE_VALUES = frozenset(kind.value for kind in MovementType)
_PT_DATE_SHAPE = re.compile(r"[0-9]{2}/[0-9]{2}/([0-9]{4})")


def parse_id(text: str, maximum: int = MAX_ID) -> int | None:
    """A positive ASCII integer up to `maximum`, else None."""
    if not (text.isascii() and text.isdigit()):
        return None
    try:
        value = int(text)
    except ValueError:  # Python refuses to convert thousands of digits
        return None
    return value if 1 <= value <= maximum else None


def parse_type(text: str) -> MovementType | None:
    return MovementType(text) if text in _TYPE_VALUES else None


def parse_date_text(text: str) -> tuple[date | None, str | None]:
    text = text.strip()
    if not text:
        return None, "Indique a data (dd/mm/aaaa)"
    try:
        return parse_pt_date(text), None
    except DateError:
        shape = _PT_DATE_SHAPE.fullmatch(text)
        if shape and not MIN_YEAR <= int(shape.group(1)) <= MAX_YEAR:
            return None, f"Use uma data entre {MIN_YEAR} e {MAX_YEAR}"
        return None, "Data inválida: use dd/mm/aaaa, por exemplo 15/06/2026"


def parse_cents_text(text: str) -> tuple[int | None, str | None]:
    if not text.strip():
        return None, "Indique o valor, por exemplo -12,50"
    try:
        amount = to_cents(parse_amount(text, ","))
    except AmbiguousAmount:
        return None, "Valor ambíguo: use vírgula nos cêntimos (ex.: 1.234,00)"
    except AmountTooLarge:
        return None, TOO_LARGE
    except AmountError:
        return None, "Valor inválido: use, por exemplo, -12,50"
    if amount.rounded:
        return None, "Use no máximo 2 casas decimais"
    if abs(amount.cents) > MAX_ABS_CENTS:
        return None, TOO_LARGE
    return amount.cents, None


def parse_movement_input(
    raw: Mapping[str, str], *, category_ok: Callable[[int | None, date], bool]
) -> tuple[MovementDraft | None, dict[str, str]]:
    errors: dict[str, str] = {}

    when, error = parse_date_text(raw.get("date", ""))
    if error:
        errors["date"] = error

    description = raw.get("description", "").strip()
    if not description:
        errors["description"] = "Indique a descrição"

    cents, error = parse_cents_text(raw.get("amount", ""))
    if error:
        errors["amount"] = error

    kind = parse_type(raw.get("type", ""))
    if kind is None:
        errors["type"] = "Escolha um tipo de movimento"

    category_text = raw.get("category", "")
    category_id = parse_id(category_text) if category_text else None
    if category_text and category_id is None:
        errors["category"] = "Escolha uma categoria da lista ou Sem categoria"
    elif when is not None and not category_ok(category_id, when):
        errors["category"] = f"Escolha uma categoria de {when.year} ou Sem categoria"

    if errors:
        return None, errors
    return MovementDraft(when, description, cents, kind, category_id), {}
