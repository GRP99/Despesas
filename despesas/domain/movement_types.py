"""Movement types, balance accounts and their effects."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class Account(StrEnum):
    BANK = "bank"
    CR = "cr"
    FE = "fe"
    DP = "dp"
    CRT = "crt"
    PI = "pi"


PRODUCTS: tuple[Account, ...] = (Account.FE, Account.DP, Account.CRT, Account.PI)


class MovementType(StrEnum):
    RBC = "rbc"
    RCR = "rcr"
    DBC = "dbc"
    DCR = "dcr"
    FE = "fe"
    DP = "dp"
    CRT = "crt"
    PI = "pi"


INCOME_TYPES = frozenset({MovementType.RBC, MovementType.RCR})
EXPENSE_TYPES = frozenset({MovementType.DBC, MovementType.DCR})
INVESTMENT_TYPES = frozenset({MovementType.FE, MovementType.DP, MovementType.CRT, MovementType.PI})

LABELS_PT: dict[MovementType, str] = {
    MovementType.RBC: "Rendimento bancário",
    MovementType.RCR: "Rendimento por cartão",
    MovementType.DBC: "Despesa bancária",
    MovementType.DCR: "Despesa por cartão",
    MovementType.FE: "Fundo de emergência",
    MovementType.DP: "Depósito a prazo",
    MovementType.CRT: "Certificados",
    MovementType.PI: "Plano de investimento",
}

_LIQUID_ACCOUNT: dict[MovementType, Account] = {
    MovementType.RBC: Account.BANK,
    MovementType.DBC: Account.BANK,
    MovementType.RCR: Account.CR,
    MovementType.DCR: Account.CR,
}

_PRODUCT_ACCOUNT: dict[MovementType, Account] = {
    MovementType.FE: Account.FE,
    MovementType.DP: Account.DP,
    MovementType.CRT: Account.CRT,
    MovementType.PI: Account.PI,
}


def effects(kind: MovementType, cents: int) -> dict[Account, int]:
    if kind in _PRODUCT_ACCOUNT:
        return {Account.BANK: cents, _PRODUCT_ACCOUNT[kind]: -cents}
    return {_LIQUID_ACCOUNT[kind]: cents}


@dataclass(frozen=True)
class LedgerEntry:
    date: date
    type: MovementType
    cents: int
    category_id: int | None = None


@dataclass(frozen=True)
class Adjustment:
    date: date
    account: Account
    cents: int
