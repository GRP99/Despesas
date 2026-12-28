"""Resumo anual, Geral and Categorias pages."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from flask import Blueprint, current_app, render_template, request

from despesas.domain.layout import Section
from despesas.domain.money import format_eur
from despesas.domain.movement_types import PRODUCTS, Account
from despesas.domain.pies import Pie, category_pie, default_month, format_permille, group_pie
from despesas.domain.reports import AnnualReport, CategoryReport, GeneralReport, GroupBlock
from despesas.domain.timeline import MonthFigures
from despesas.services.container import Services
from despesas.web.app import remember_tab
from despesas.web.charts import VIEW_BOX, Wedge, wedges
from despesas.web.movement_input import parse_id
from despesas.web.movements import MONTHS_PT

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
CHART_SECTIONS: dict[str, Section] = {"despesas": "expenses", "rendimentos": "income"}
SECTION_LABELS: dict[Section, str] = {"expenses": "Despesas", "income": "Rendimentos"}

Balances = Mapping[Account, int]

bp = Blueprint("reports", __name__)


@bp.app_template_filter("neg")
def negative_class(cents: int | None) -> str:
    return "negative" if cents is not None and cents < 0 else ""


bp.add_app_template_filter(format_permille, "pct")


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


@dataclass(frozen=True)
class ChartRequest:
    section: Section
    month: int
    group_id: int | None = None


def parse_chart_request(args: Mapping[str, str], report: CategoryReport) -> ChartRequest:
    """Read tipo, mes and grupo. Invalid values fall back to the defaults."""
    section = CHART_SECTIONS.get(args.get("tipo", ""), "expenses")
    month = parse_id(args.get("mes", ""), 12) or default_month(report, section)
    group_id = parse_id(args.get("grupo", ""))
    if group_id not in {s.key for s in group_pie(report, section, month).slices}:
        group_id = None
    return ChartRequest(section, month, group_id)


def _tipo(section: Section) -> str:
    return next(name for name, value in CHART_SECTIONS.items() if value == section)


def chart_url(year: int, section: Section, month: int, group_id: int | None = None) -> str:
    url = f"/ano/{year}/categorias?vista=grafico&mes={month}&tipo={_tipo(section)}"
    return url if group_id is None else f"{url}&grupo={group_id}"


@dataclass(frozen=True)
class ChartView:
    section: Section
    tipo: str
    month: int
    month_names: tuple[str, ...]
    caption: str
    empty_text: str
    pie: Pie
    wedges: tuple[Wedge, ...]
    group_urls: dict[int, str]
    switches: tuple[tuple[str, str, bool], ...]
    chosen: int | None = None
    close_url: str = ""
    category_caption: str = ""
    category_pie: Pie | None = None
    category_wedges: tuple[Wedge, ...] = ()
    view_box: str = VIEW_BOX


def _chosen_group(report: CategoryReport, group_id: int | None) -> GroupBlock | None:
    return next((g for g in report.groups if g.group_id == group_id), None)


def _chart_view(year: int, report: CategoryReport, chart: ChartRequest) -> ChartView:
    section, month = chart.section, chart.month
    pie = group_pie(report, section, month)
    month_name = MONTHS_PT[month - 1].lower()
    label = SECTION_LABELS[section]
    empty = "Sem despesas categorizadas" if section == "expenses" else "Sem rendimentos categorizados"
    view = ChartView(
        section=section,
        tipo=_tipo(section),
        month=month,
        month_names=MONTHS_PT,
        caption=f"{label} de {month_name}: {format_eur(pie.total)}",
        empty_text=f"{empty} em {month_name}.",
        pie=pie,
        wedges=wedges(pie),
        group_urls={s.key: chart_url(year, section, month, s.key) for s in pie.slices},
        switches=tuple(
            (SECTION_LABELS[value], chart_url(year, value, month), value == section)
            for value in CHART_SECTIONS.values()
        ),
    )
    group = _chosen_group(report, chart.group_id)
    if group is None:
        return view
    inner = category_pie(group, section, month)
    return replace(
        view,
        chosen=group.group_id,
        close_url=chart_url(year, section, month),
        category_caption=f"{group.label} em {month_name}: {format_eur(inner.total)}",
        category_pie=inner,
        category_wedges=wedges(inner),
    )


@bp.get("/ano/<year:year>/categorias")
def categories(year: int):
    remember_tab("categorias")
    report = _services().reports.categories(year)
    chart = None
    if request.args.get("vista") == "grafico":
        chart = _chart_view(year, report, parse_chart_request(request.args, report))
    return render_template(
        "reports/categories.html",
        report=report,
        sections=[
            [group for group in report.groups if group.section == section]
            for section in ("expenses", "income")
        ],
        months=MONTH_HEADERS,
        chart=chart,
    )
