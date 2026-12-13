from __future__ import annotations

from datetime import date, datetime

import openpyxl
import pytest

from despesas.migration.report_sheets import ValueKey, month_of, parse_report_sheets
from tests.factories import MONTH_NAMES, build_expected_workbook


def _annual_2026() -> dict[str, object]:
    cells: dict[str, object] = {f"{col}2": name for col, name in zip("DEFGHIJKLMNO", MONTH_NAMES)}
    cells.update(
        {
            "Q2": "Total",
            "B3": "Rendimentos",
            "C3": "Bc",
            "D3": 1000.5,
            "Q3": 12000,
            "C4": "Cr",
            "C5": "TT",
            "D5": "texto",
            "B6": "Despesas",
            "C6": "Bc",
            "D6": -250.5,
            "C7": "Cr",
            "C8": "TT",
            "D8": 1.005,
            "B9": "Investido",
            "D9": -300,
            "B10": "Lucro",
            "D10": 750,
            "B11": "Acumulado",
            "C11": "Bc",
            "D11": 5000,
            "C12": "Car",
            "D12": 40,
            "C13": "TT",
            "D13": 5040,
            "B15": "Fundo de Emergência",
            "C15": 100,
            "Q15": 400,
            "B16": "Dep Prazo",
            "Q16": 2000,
            "B17": "Certificados",
            "Q17": 0,
            "B18": "Plano de Investimento",
            "Q18": 200,
            "C19": "TT",
            "D19": 9000,
            "C20": "TT",
            "D20": 1,
        }
    )
    return cells


def _annual_2022() -> dict[str, object]:
    cells: dict[str, object] = {f"{col}2": name for col, name in zip("GHIJKLMNO", MONTH_NAMES[3:])}
    cells.update(
        {
            "P2": "Total",
            "B3": "Vencimento",
            "C3": "Bc",
            "G3": 800,
            "P3": 7200,
            "B4": "$",
            "C4": "Bc",
            "G4": 1,
            "B5": "Férias",
            "P5": 100,
            "B6": "Dep Prazo",
            "P6": 25,
            "B7": "Reforço Dep Prazo",
            "P7": 50,
        }
    )
    return cells


def _workbook(tmp_path):
    path = build_expected_workbook(
        tmp_path / "esperado.xlsx",
        {
            "2026": _annual_2026(),
            "2022": _annual_2022(),
            "Geral": {
                "B2": "Indicador",
                "C2": 2026,
                "D2": " 2022 ",
                "B3": "Rendimentos",
                "C3": 2000.25,
                "D3": None,
                "B5": "Investido",
                "C5": -10,
                "D5": 20,
                "B6": "Outra coisa",
                "C6": 99,
                "B9": "Plano de Investimento",
                "C9": 200,
                "D9": 0,
            },
            "2026_Categorias": {
                "C2": "Categoria",
                "D2": "Janeiro",
                "C3": "   Casa",
                "C4": "Água",
                "D4": 10,
                "P4": 120.5,
                "C5": "Total desp. Casa",
                "D5": 10,
                "P5": 120.5,
                "C6": "Nota",
                "D6": "texto",
                "P6": 5,
                "R10": "  Lazer",
                "R11": "Cinema",
                "S11": 0,
                "AE11": 30,
                "R12": "Total desp. Lazer",
                "S12": 0,
                "AE12": 30,
                "R44": "Total Despesas",
                "S44": 10,
                "AE44": -999.99,
                "R45": "Total Receitas",
                "S45": 5,
                "AE45": 50,
                "R46": "Lucro",
                "AE46": -949.99,
            },
            "aux": {"A1": "Janeiro", "B2": "Rendimentos", "C2": "Bc", "D2": 5},
        },
    )
    return openpyxl.load_workbook(path, data_only=True)


def test_report_sheets_locate_rows_by_label(tmp_path):
    values = parse_report_sheets(_workbook(tmp_path)).values

    def A(year, row, month=None):
        return values[ValueKey("annual", year, row, month)]

    assert (A(2026, "income_bank", 1), A(2026, "income_bank")) == (100050, 1200000)
    assert A(2026, "income_cr", 1) is None and A(2026, "income", 1) is None
    assert (A(2026, "expense_bank", 1), A(2026, "expenses", 1)) == (-25050, 101)
    assert (A(2026, "invested", 1), A(2026, "profit", 1)) == (-30000, 75000)
    assert (A(2026, "accumulated_bank", 1), A(2026, "accumulated_cr", 1)) == (500000, 4000)
    assert A(2026, "accumulated", 1) == 504000
    assert [A(2026, p) for p in ("fe", "dp", "crt", "pi")] == [40000, 200000, 0, 20000]
    assert A(2026, "wealth", 1) == 900000
    assert {
        k.month for k in values if (k.area, k.year, k.row) == ("annual", 2026, "income_bank")
    } == {*range(1, 13), None}

    months_2022 = {
        k.month for k in values if (k.area, k.year, k.row) == ("annual", 2022, "income_bank")
    }
    assert months_2022 == {*range(4, 13), None}
    assert (A(2022, "income_bank", 4), A(2022, "income_bank")) == (80000, 720000)
    assert (A(2022, "fe"), A(2022, "dp")) == (10000, 7500)
    assert {k.row for k in values if (k.area, k.year) == ("annual", 2022)} == {
        "income_bank",
        "fe",
        "dp",
    }

    def G(year, row):
        return values[ValueKey("general", year, row)]

    assert (G(2026, "income"), G(2022, "income")) == (200025, None)
    assert (G(2026, "invested"), G(2022, "invested"), G(2026, "pi"), G(2022, "pi")) == (
        -1000,
        2000,
        20000,
        0,
    )
    assert {k.row for k in values if k.area == "general"} == {"income", "invested", "pi"}

    categories = {k.row: v for k, v in values.items() if k.area == "categories"}
    assert categories == {
        "category:água": 12050,
        "group:casa": 12050,
        "category:cinema": 3000,
        "group:lazer": 3000,
        "total_expenses": -99999,
        "total_income": 5000,
        "profit": -94999,
    }
    assert all(k.month is None and k.year == 2026 for k in values if k.area == "categories")


def _general(values):
    return {(k.year, k.row): v for k, v in values.items() if k.area == "general"}


def test_geral_columns_follow_the_header_years(tmp_path):
    path = build_expected_workbook(
        tmp_path / "geral.xlsx",
        {
            "2024": {"D2": "Janeiro", "E2": "Fevereiro"},
            "2025": {"D2": "Janeiro", "E2": "Fevereiro"},
            "2026": {"D2": "Janeiro", "E2": "Fevereiro"},
            "Geral": {
                "B1": "Resumo",
                "B3": "Ano",
                "C3": 2024,
                "D3": "2026",
                "B4": "Rendimentos",
                "C4": 100,
                "D4": 300,
                "E4": 999,
                "B5": "Lucro",
                "C5": 10,
                "D5": 30,
            },
        },
    )
    values = parse_report_sheets(openpyxl.load_workbook(path, data_only=True)).values
    assert _general(values) == {
        (2024, "income"): 10000,
        (2026, "income"): 30000,
        (2024, "profit"): 1000,
        (2026, "profit"): 3000,
    }


def test_geral_without_year_header_gives_no_values(tmp_path):
    path = build_expected_workbook(
        tmp_path / "geral.xlsx", {"Geral": {"B3": "Rendimentos", "C3": 2000, "D3": 2025}}
    )
    values = parse_report_sheets(openpyxl.load_workbook(path, data_only=True)).values
    assert _general(values) == {}


@pytest.mark.parametrize(
    "value,month",
    [
        ("Março", 3),
        ("  MARCO ", 3),
        ("jan", 1),
        ("Fev", 2),
        ("abr.", 4),
        ("Set", 9),
        ("out", 10),
        ("DEZ", 12),
        (date(2025, 5, 1), 5),
        (datetime(2025, 8, 1, 0, 0), 8),
        ("Total", None),
        ("ja", None),
        (5, None),
        (None, None),
    ],
)
def test_month_header_accepts_names_abbreviations_and_dates(value, month):
    assert month_of(value) == month


def test_annual_header_with_abbreviations_and_dates(tmp_path):
    header = {"D2": "jan", "E2": "Fev", "F2": datetime(2025, 3, 1), "G2": "Total"}
    rows = {"B3": "Rendimentos", "C3": "Bc", "D3": 1, "E3": 2, "F3": 3, "G3": 6}
    path = build_expected_workbook(
        tmp_path / "abreviado.xlsx",
        {
            "2025": {"A1": datetime(2025, 12, 31), **header, **rows},
            "2026": {"D2": "Dezembro", "E2": "Total", "B3": "Rendimentos", "C3": "Bc", "D3": 7},
        },
    )
    values = parse_report_sheets(openpyxl.load_workbook(path, data_only=True)).values
    income = {(k.year, k.month): v for k, v in values.items() if k.row == "income_bank"}
    assert income == {
        (2025, 1): 100,
        (2025, 2): 200,
        (2025, 3): 300,
        (2025, None): 600,
        (2026, 12): 700,
        (2026, None): None,
    }


def test_sheets_seen_lists_report_sheets_and_layout_problems(tmp_path):
    path = build_expected_workbook(
        tmp_path / "folhas.xlsx",
        {
            "2026": _annual_2026(),
            "2025": {"D2": "January", "E2": "February", "Q2": "Total", "B3": "Rendimentos"},
            "2024": {
                "D2": "Janeiro", "E2": "Fevereiro", "B3": "Rendimentos", "C3": "Bc",
                "B11": "Acumulado", "C11": "Bc",
            },
            "Geral": {"B2": "Indicador"},
            "2026_Categorias": {"C2": "Categoria"},
            "2025_Movimentos": {"A2": "Data"},
        },
    )  # fmt: skip
    sheets = parse_report_sheets(openpyxl.load_workbook(path, data_only=True)).sheets
    assert sheets.annual[2026] == ()
    assert sheets.annual[2025] == ("o cabeçalho dos meses não foi reconhecido",)
    assert sheets.annual[2024] == ("falta a linha Acumulado Cr",)
    assert set(sheets.annual) == {2024, 2025, 2026}
    assert sheets.general is True
    assert sheets.categories == (2026,)


def test_sheets_seen_is_empty_without_report_sheets(tmp_path):
    path = build_expected_workbook(tmp_path / "vazio.xlsx", {"aux": {"A1": "x"}})
    sheets = parse_report_sheets(openpyxl.load_workbook(path, data_only=True)).sheets
    assert (dict(sheets.annual), sheets.general, sheets.categories) == ({}, False, ())
