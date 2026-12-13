from __future__ import annotations

import hashlib
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from despesas.domain.movement_types import Account
from despesas.migration.report_sheets import ValueKey
from despesas.migration.workbook_reader import (
    CategorySheet,
    ManualAdjustmentCandidate,
    OpeningCandidate,
    SourceCategory,
    SourceRow,
    WorkbookError,
    read_workbook,
    read_workbook_bytes,
)
from tests.factories import (
    SynthRow,
    build_synthetic_workbook,
    inject_cached_values,
    sample_categories,
    sample_rows_by_year,
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def synth_without_cache(tmp_path):
    return build_synthetic_workbook(
        tmp_path / "sintetico.xlsx",
        sample_rows_by_year(),
        categories=sample_categories(),
        manual_adjustment=True,
    )


@pytest.fixture
def synth(synth_without_cache):
    inject_cached_values(
        synth_without_cache,
        {
            ("2025", "E3"): Decimal(900),
            ("2025", "Q3"): Decimal(900),
            ("Geral", "D3"): Decimal(900),
            ("2025_Categorias", "D4"): Decimal("12.5"),
            ("2025_Categorias", "P4"): Decimal("12.5"),
        },
    )
    return synth_without_cache


def rows_of(snapshot, sheet):
    return {row.row: row for row in snapshot.rows if row.sheet == sheet}


def test_reads_rows_with_both_layouts(synth):
    snapshot = read_workbook(synth)
    old, new = rows_of(snapshot, "2022_Movimentos"), rows_of(snapshot, "2025_Movimentos")
    assert old[3] == SourceRow(
        sheet="2022_Movimentos",
        row=3,
        year=2022,
        date=date(2022, 1, 5),
        description="Salário",
        raw_type="vbc",
        raw_category=None,
        cached_value=Decimal(1000),
        formula=None,
    )
    assert new[4] == SourceRow(
        sheet="2025_Movimentos",
        row=4,
        year=2025,
        date=date(2025, 1, 11),
        description="Conta da água",
        raw_type="dbc",
        raw_category="Água",
        cached_value=Decimal(-20),
        formula=None,
    )
    assert all(row.raw_category is None for row in old.values())
    assert [old[r].raw_type for r in (4, 5, 6)] == ["tele", "carro", "if"]


def test_dates_outside_the_sheet_year_or_missing_are_kept(synth):
    old = rows_of(read_workbook(synth), "2022_Movimentos")
    assert (old[7].year, old[7].date) == (2022, date(2023, 1, 2))
    assert (old[8].date, old[8].description, old[8].cached_value) == (None, "Sem data", Decimal(-7))


def test_text_dates_are_parsed_and_invalid_dates_give_none(tmp_path):
    path = build_synthetic_workbook(
        tmp_path / "datas.xlsx",
        {
            2025: [
                SynthRow(None, "Texto", Decimal(-1), "dbc"),
                SynthRow(None, "Inválida", Decimal(-2), "dbc"),
                SynthRow(None, "Antiga", Decimal(-3), "dbc"),
            ]
        },
    )
    wb = openpyxl.load_workbook(path)
    ws = wb["2025_Movimentos"]
    ws["A3"], ws["A4"], ws["A5"] = "15/03/2025", "31/02/2025", datetime(1900, 1, 1)
    wb.save(path)
    rows = rows_of(read_workbook(path), "2025_Movimentos")
    assert [rows[r].date for r in (3, 4, 5)] == [date(2025, 3, 15), None, None]


def test_template_rows_are_skipped(synth):
    snapshot = read_workbook(synth)
    assert rows_of(snapshot, "2027_Movimentos") == {}
    assert sorted(rows_of(snapshot, "2022_Movimentos")) == [3, 4, 5, 6, 7, 8]
    assert sorted(rows_of(snapshot, "2025_Movimentos")) == [3, 4, 5]


def test_formula_amount_keeps_formula_and_cached_value(synth):
    row = rows_of(read_workbook(synth), "2025_Movimentos")[3]
    assert (row.formula, row.cached_value) == ("=10+2.5", Decimal("12.5"))


def test_formula_amount_without_cache_has_no_value(synth):
    wb = openpyxl.load_workbook(synth)
    wb["2025_Movimentos"]["C5"] = "=800+100"
    wb.save(synth)
    row = rows_of(read_workbook(synth), "2025_Movimentos")[5]
    assert (row.formula, row.cached_value) == ("=800+100", None)


def test_reads_category_sheet_groups_and_names(synth):
    assert read_workbook(synth).category_sheets == (
        CategorySheet(
            2025,
            (
                SourceCategory("Casa", "expenses", "Água"),
                SourceCategory("Casa", "expenses", "Supermercado"),
                SourceCategory("Trabalho", "income", "Salário"),
            ),
        ),
    )


def test_finds_opening_candidates_and_manual_adjustments(synth):
    snapshot = read_workbook(synth)
    assert snapshot.openings == (
        OpeningCandidate(Account.BANK, 100000, "2022!D11"),
        OpeningCandidate(Account.CR, 5000, "2022!D12"),
        OpeningCandidate(Account.FE, 30000, "2022!C15"),
        OpeningCandidate(Account.DP, 200000, "2022!C16"),
    )
    assert [(m.sheet, m.cell) for m in snapshot.manual_adjustments] == [
        ("2025", "F9"),
        ("2025", "E15"),
    ]
    reference = snapshot.manual_adjustments[0]
    assert (reference.year, reference.month, reference.account, reference.cents) == (
        2025,
        3,
        None,
        None,
    )
    assert "'2025_Movimentos'!C3" in reference.formula


def test_later_year_constants_are_manual_adjustments_not_openings(synth):
    snapshot = read_workbook(synth)
    assert all(opening.source.startswith("2022!") for opening in snapshot.openings)
    adjustment = snapshot.manual_adjustments[1]
    assert adjustment == ManualAdjustmentCandidate(
        sheet="2025",
        cell="E15",
        formula=adjustment.formula,
        year=2025,
        month=2,
        account=Account.FE,
        cents=15000,
    )
    assert adjustment.formula.startswith("=D15-SUMIFS(") and adjustment.formula.endswith("+150")


def test_no_opening_formula_and_no_adjustment(tmp_path):
    path = build_synthetic_workbook(
        tmp_path / "s.xlsx", sample_rows_by_year(), opening_formula=False
    )
    snapshot = read_workbook(path)
    assert [o.account for o in snapshot.openings] == [Account.FE, Account.DP]
    assert snapshot.manual_adjustments == ()
    assert snapshot.category_sheets == ()


def test_expected_values_come_from_cached_report_cells(synth):
    values = read_workbook(synth).expected.values
    assert values[ValueKey("annual", 2025, "income_bank", 2)] == 90000
    assert values[ValueKey("annual", 2025, "income_bank")] == 90000
    assert values[ValueKey("general", 2025, "income")] == 90000
    assert values[ValueKey("categories", 2025, "category:água")] == 1250


def test_expected_values_are_optional(synth_without_cache):
    values = read_workbook(synth_without_cache).expected.values
    assert values
    assert all(v is None for v in values.values())


def test_rejects_lock_file_corrupt_and_xls(tmp_path):
    encrypted = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
    for name, data in (
        ("~$Despesas.xlsm", b"x"),
        ("old.xls", b"x"),
        ("bad.xlsx", b"not a zip"),
        ("cifrado.xlsx", encrypted),
        ("vazio.xlsx", b""),
    ):
        p = tmp_path / name
        p.write_bytes(data)
        with pytest.raises(WorkbookError, match="Feche o Excel e use uma cópia"):
            read_workbook(p)
    lock = tmp_path / "~$Despesas.xlsm"
    with pytest.raises(WorkbookError):
        read_workbook_bytes(lock)


def test_rejects_zip_that_is_not_a_workbook(tmp_path):
    import zipfile

    path = tmp_path / "outro.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("readme.txt", "texto")
    with pytest.raises(WorkbookError, match="Feche o Excel"):
        read_workbook(path)


def test_missing_file_is_reported(tmp_path):
    with pytest.raises(WorkbookError, match="Não foi possível ler"):
        read_workbook_bytes(tmp_path / "nao-existe.xlsx")


def test_permission_error_is_reported_in_portuguese(synth, monkeypatch):
    def denied(self):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", denied)
    with pytest.raises(WorkbookError, match="Feche o Excel e use uma cópia") as info:
        read_workbook(synth)
    assert "Permission denied" not in str(info.value)


def test_read_workbook_bytes_returns_the_file_bytes(synth):
    assert read_workbook_bytes(synth) == synth.read_bytes()


def test_reading_does_not_change_file_or_directory(synth):
    before = (sha256(synth), synth.stat().st_mtime_ns, sorted(os.listdir(synth.parent)))
    snapshot = read_workbook(synth)
    assert (sha256(synth), synth.stat().st_mtime_ns, sorted(os.listdir(synth.parent))) == before
    assert snapshot.digest == before[0]


def test_inject_cached_values_round_trip(tmp_path):
    path = tmp_path / "cache.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Folha 1"
    ws["A1"], ws["A10"], ws["B2"] = "=1+1", "=2*3", 7
    wb.save(path)
    inject_cached_values(path, {("Folha 1", "A1"): Decimal(2), ("Folha 1", "A10"): Decimal("-6.5")})
    values = openpyxl.load_workbook(path, data_only=True)["Folha 1"]
    formulas = openpyxl.load_workbook(path)["Folha 1"]
    assert (values["A1"].value, values["A10"].value, values["B2"].value) == (2, -6.5, 7)
    assert (formulas["A1"].value, formulas["A10"].value) == ("=1+1", "=2*3")


def test_movement_sheet_without_known_header_is_refused(tmp_path):
    path = build_synthetic_workbook(tmp_path / "h.xlsx", sample_rows_by_year())
    wb = openpyxl.load_workbook(path)
    wb["2025_Movimentos"]["C2"] = "Quantia"
    wb.save(path)
    with pytest.raises(WorkbookError, match="2025_Movimentos"):
        read_workbook(path)


def test_amount_header_may_be_montante(tmp_path):
    path = build_synthetic_workbook(tmp_path / "m.xlsx", sample_rows_by_year())
    wb = openpyxl.load_workbook(path)
    wb["2025_Movimentos"]["C2"] = "  MONTANTE "
    wb.save(path)
    rows = rows_of(read_workbook(path), "2025_Movimentos")
    assert rows[4].cached_value == Decimal(-20)
