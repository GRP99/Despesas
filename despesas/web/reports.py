"""Resumo anual, Geral and Categorias pages."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from flask import Blueprint, current_app, render_template

from despesas.domain.movement_types import PRODUCTS, Account
from despesas.domain.reports import AnnualReport, GeneralReport
from despesas.domain.timeline import MonthFigures
from despesas.services.container import Services
from despesas.web.app import remember_tab

MONTH_HEADERS = ("Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez")
ACCOUNT_LABELS: dict[Account, str] = {
    Account.BANK: "Banco",
    Account.CR: "Cr/Car",
    Account.FE: "Fundo de emergência",
    Account.DP: "Depósitos a prazo",
    Account.CRT: "Certificados",
    Account.PI: "Plano de investimento",
}
KIND_LABELS = {"opening": "Saldo inicial", "correction": "Correção"}

Balances = Mapping[Account, int]

bp = Blueprint("reports", __name__)


@bp.app_template_filter("neg")
def negative_class(cents: int | None) -> str:
    return "negative" if cents is not None and cents < 0 else ""


@dataclass(frozen=True)
class MatrixRow:
    label: str
    cells: tuple[int | None, ...]
    total: bool = False


def _services() -> Services:
    return current_app.extensions["services"]


def _investments(balances: Balances) -> int:
    return sum(balances[product] for product in PRODUCTS)


def _available(balances: Balances) -> int:
    return balances[Account.BANK] + balances[Account.CR]


def annual_rows(report: AnnualReport) -> list[MatrixRow]:
    """Flow rows: blank opening, the months and the year sum. Balance rows: opening,
    month-end closings and December's closing."""
    months, total = report.months, report.total

    def flow(label: str, pick: Callable[[MonthFigures], int], strong: bool = False) -> MatrixRow:
        return MatrixRow(label, (None, *(pick(m) for m in months), pick(total)), strong)

    def balance(label: str, pick: Callable[[Balances], int], strong: bool = False) -> MatrixRow:
        cells = (pick(report.opening), *(pick(m.closing) for m in months), pick(total.closing))
        return MatrixRow(label, cells, strong)

    def account(name: Account) -> Callable[[Balances], int]:
        return lambda balances: balances[name]

    return [
        flow("Rendimentos · Banco", lambda m: m.income_bank),
        flow("Rendimentos · Cr/Car", lambda m: m.income_cr),
        flow("Rendimentos · Total", lambda m: m.income, True),
        flow("Despesas · Banco", lambda m: m.expense_bank),
        flow("Despesas · Cr/Car", lambda m: m.expense_cr),
        flow("Despesas · Total", lambda m: m.expenses, True),
        flow("Investido", lambda m: m.invested_bank_flow),
        flow("Lucro", lambda m: m.profit, True),
        balance("Acumulado · Banco", account(Account.BANK)),
        balance("Acumulado · Cr/Car", account(Account.CR)),
        balance("Acumulado · Total", _available, True),
        *(balance(ACCOUNT_LABELS[product], account(product)) for product in PRODUCTS),
        balance("Investimentos", _investments, True),
        balance("Património total", lambda b: _available(b) + _investments(b), True),
    ]


def general_rows(report: GeneralReport) -> list[MatrixRow]:
    columns = report.columns

    def row(label: str, pick: Callable) -> MatrixRow:
        return MatrixRow(label, tuple(pick(column) for column in columns))

    return [
        row("Rendimentos", lambda c: c.income),
        row("Despesas", lambda c: c.expenses),
        row("Investido", lambda c: c.invested),
        row("Lucro", lambda c: c.profit),
        *(row(ACCOUNT_LABELS[p], lambda c, p=p: c.products[p]) for p in PRODUCTS),
    ]


@bp.get("/ano/<year:year>/resumo")
def annual(year: int):
    remember_tab("resumo")
    reports = _services().reports
    return render_template(
        "reports/annual.html",
        rows=annual_rows(reports.annual(year)),
        adjustments=reports.adjustments_for(year),
        months=MONTH_HEADERS,
        accounts=ACCOUNT_LABELS,
        kinds=KIND_LABELS,
    )


@bp.get("/geral")
def general():
    report = _services().reports.general()
    return render_template(
        "reports/general.html",
        columns=[column.year for column in report.columns],
        rows=general_rows(report),
    )


@bp.get("/ano/<year:year>/categorias")
def categories(year: int):
    remember_tab("categorias")
    report = _services().reports.categories(year)
    return render_template(
        "reports/categories.html",
        report=report,
        sections=[
            [group for group in report.groups if group.section == section]
            for section in ("expenses", "income")
        ],
        months=MONTH_HEADERS,
    )
