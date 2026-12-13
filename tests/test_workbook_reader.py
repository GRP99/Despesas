from __future__ import annotations

import hashlib
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from despesas.domain.movement_types import Account
from despesas.migration import workbook_reader
from despesas.migration.report_sheets import ValueKey
from despesas.migration.workbook_reader import (
    CategorySheet,
    ManualAdjustmentCandidate,
    OpeningCandidate,
    SourceCategory,
    SourceRow,
    WorkbookError,
    check_archive_size,
    movement_years,
    read_workbook,
    read_workbook_bytes,
)
from tests.factories import (
    MONTH_COLUMNS,
    MONTH_NAMES,
    SynthRow,
    build_english_header_workbook,
    build_expected_workbook,
    build_synthetic_workbook,
    inject_cached_values,
    large_member_zip,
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


def test_archive_over_uncompressed_limit_is_refused():
    data = large_member_zip(2_000_001)
    assert len(data) < 100_000
    with pytest.raises(WorkbookError, match="demasiado grande depois de descomprimido") as info:
        check_archive_size(data, 2_000_000)
    assert "Limite: 2 MB." in str(info.value)
    check_archive_size(data, 2_000_001)


def test_read_workbook_bytes_applies_the_archive_limit(synth, monkeypatch):
    assert workbook_reader.ARCHIVE_MAX_BYTES == 100_000_000
    monkeypatch.setattr(workbook_reader, "ARCHIVE_MAX_BYTES", 1_000)
    with pytest.raises(WorkbookError, match="demasiado grande depois de descomprimido"):
        read_workbook(synth)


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
    with pytest.raises(WorkbookError, match="2025_Movimentos") as info:
        read_workbook(path)
    assert "Faltam as colunas: Valor." in str(info.value)


def test_amount_header_may_be_montante(tmp_path):
    path = build_synthetic_workbook(tmp_path / "m.xlsx", sample_rows_by_year())
    wb = openpyxl.load_workbook(path)
    wb["2025_Movimentos"]["C2"] = "  MONTANTE "
    wb.save(path)
    rows = rows_of(read_workbook(path), "2025_Movimentos")
    assert rows[4].cached_value == Decimal(-20)


def _edit(path: Path, cells: dict[tuple[str, str], object]) -> Path:
    wb = openpyxl.load_workbook(path)
    for (sheet, address), value in cells.items():
        wb[sheet][address] = value
    wb.save(path)
    return path


def _plain(tmp_path, **kwargs) -> Path:
    return build_synthetic_workbook(tmp_path / "s.xlsx", sample_rows_by_year(), **kwargs)


def test_later_year_product_column_c_is_a_manual_adjustment(tmp_path):
    path = _edit(_plain(tmp_path), {("2025", "C15"): 250, ("2025", "C16"): "='2022'!O16+500"})
    assert read_workbook(path).manual_adjustments == (
        ManualAdjustmentCandidate("2025", "C15", "250", 2025, 1, Account.FE, 25000),
        ManualAdjustmentCandidate("2025", "C16", "='2022'!O16+500", 2025, 1, Account.DP, 50000),
    )


def test_column_c_maps_to_the_sheets_first_month(tmp_path):
    cells: dict[tuple[str, str], object] = {("2025", f"{c}2"): None for c in MONTH_COLUMNS}
    cells.update({("2025", f"{c}2"): n for c, n in zip(MONTH_COLUMNS[3:], MONTH_NAMES[3:])})
    path = _edit(_plain(tmp_path), {**cells, ("2025", "C16"): "='2022'!O16-12.5"})
    (adjustment,) = read_workbook(path).manual_adjustments
    assert (adjustment.cell, adjustment.month, adjustment.cents) == ("C16", 4, -1250)


def test_fractional_cents_are_flagged_as_rounded(tmp_path):
    path = _edit(
        _plain(tmp_path), {("2022", "C15"): 1000.555, ("2025", "C16"): "='2022'!O16+0.005"}
    )
    snapshot = read_workbook(path)
    assert snapshot.openings[2] == OpeningCandidate(Account.FE, 100056, "2022!C15", True)
    assert [o.rounded for o in snapshot.openings] == [False, False, True, False]
    (adjustment,) = snapshot.manual_adjustments
    assert (adjustment.cents, adjustment.rounded) == (1, True)


@pytest.mark.parametrize(
    "suffix,cents",
    [("*2", None), ("-(5+3)", None), ("+5%", None), ("+5", 500), ("+5+3", None)],
)
def test_adjustment_cents_only_for_one_additive_constant(tmp_path, suffix, cents):
    path = _edit(_plain(tmp_path), {("2025", "C16"): f"='2022'!O16{suffix}"})
    (adjustment,) = read_workbook(path).manual_adjustments
    assert (adjustment.cell, adjustment.cents, adjustment.rounded) == ("C16", cents, False)


def test_opening_with_non_additive_literal_has_no_cents(tmp_path):
    path = _edit(_plain(tmp_path), {("2022", "D11"): "=1000*2+D3+D6+D9"})
    assert read_workbook(path).openings[0] == OpeningCandidate(Account.BANK, None, "2022!D11")


def test_earliest_sheet_gives_openings_only(tmp_path):
    path = _edit(
        _plain(tmp_path),
        {
            ("2022", "E15"): "=D15-5+150",
            ("2022", "F9"): "=F3+'2022_Movimentos'!C3",
            ("2022", "G11"): "=F11+G3+7",
        },
    )
    snapshot = read_workbook(path)
    assert snapshot.manual_adjustments == ()
    assert [o.source for o in snapshot.openings] == ["2022!D11", "2022!D12", "2022!C15", "2022!C16"]


def test_candidate_layout_comes_from_displayed_header_values(tmp_path):
    path = _plain(tmp_path, manual_adjustment=True)
    headers = {
        (sheet, f"{c}2"): f'="{n}"'
        for sheet in ("2022", "2025")
        for c, n in zip(MONTH_COLUMNS, MONTH_NAMES)
    }
    _edit(path, headers)
    inject_cached_values(path, {key: name.strip('="') for key, name in headers.items()})
    snapshot = read_workbook(path)
    assert [o.source for o in snapshot.openings] == ["2022!D11", "2022!D12", "2022!C15", "2022!C16"]
    assert [(m.cell, m.month) for m in snapshot.manual_adjustments] == [("F9", 3), ("E15", 2)]


def test_candidate_layout_accepts_abbreviations_and_dates(tmp_path):
    cells: dict[tuple[str, str], object] = {}
    for month, column in enumerate(MONTH_COLUMNS, start=1):
        cells[("2022", f"{column}2")] = MONTH_NAMES[month - 1][:3].upper()
        cells[("2025", f"{column}2")] = datetime(2025, month, 1)
    path = _edit(_plain(tmp_path, manual_adjustment=True), cells)
    snapshot = read_workbook(path)
    assert len(snapshot.openings) == 4
    assert [(m.cell, m.month) for m in snapshot.manual_adjustments] == [("F9", 3), ("E15", 2)]


SUMIFS = "=SUMIFS('2025_Movimentos'!$C:$C,'2025_Movimentos'!$F:$F,$C{r})"
SUMIFS_R = "=SUMIFS('2025_Movimentos'!$C:$C,'2025_Movimentos'!$F:$F,$R{r})"


def _categories_workbook(tmp_path, sheets: dict[str, dict[str, object]]) -> Path:
    return build_expected_workbook(tmp_path / "categorias.xlsx", sheets)


def test_category_rows_reset_group_on_section_change_and_report_problems(tmp_path):
    path = _categories_workbook(
        tmp_path,
        {
            "2025_Categorias": {
                "C3": "Órfã",
                "D3": SUMIFS.format(r=3),
                "B4": "Despesas",
                "C4": "  Casa",
                "C5": "Água",
                "D5": SUMIFS.format(r=5),
                "C6": "Total Lotaria",
                "D6": SUMIFS.format(r=6),
                "C7": "Total desp. Casa",
                "D7": "=SUM(D5:D6)",
                "B9": "Receitas",
                "C9": "Sem grupo",
                "D9": SUMIFS.format(r=9),
                "C10": "Trabalho",
                "C11": "Salário",
                "D11": SUMIFS.format(r=11),
                "C12": "Total Despesas",
                "D12": SUMIFS.format(r=12),
                "C13": "Lucro",
                "D13": SUMIFS.format(r=13),
            }
        },
    )
    snapshot = read_workbook(path)
    assert snapshot.category_sheets == (
        CategorySheet(
            2025,
            (
                SourceCategory("Casa", "expenses", "Água"),
                SourceCategory("Casa", "expenses", "Total Lotaria"),
                SourceCategory("Trabalho", "income", "Salário"),
            ),
        ),
    )
    assert snapshot.category_problems == (
        '2025_Categorias!C3: a categoria "Órfã" não tem secção (Despesas ou Receitas).',
        '2025_Categorias!C9: a categoria "Sem grupo" não tem grupo.',
    )


def test_right_block_categories_take_their_own_section(tmp_path):
    right_income = {
        "R3": "Total Despesas",
        "R4": "Total Receitas",
        "R5": "Lucro",
        "R10": "  Salários",
        "R11": "Ordenado",
        "S11": SUMIFS_R.format(r=11),
        "R12": "Total desp. Salários",
        "S12": "=SUM(S11)",
    }
    path = _categories_workbook(
        tmp_path,
        {
            "2024_Categorias": {"R10": "Grupo", "R11": "Perdida", "S11": SUMIFS_R.format(r=11)},
            "2025_Categorias": {
                "B3": "Despesas",
                "C3": "Casa",
                "C4": "Água",
                "D4": SUMIFS.format(r=4),
                **right_income,
            },
            "2026_Categorias": {
                "B3": "Receitas",
                "Q9": "Despesas",
                "R10": "Lazer",
                "R11": "Cinema",
                "S11": SUMIFS_R.format(r=11),
            },
        },
    )
    snapshot = read_workbook(path)
    assert snapshot.category_sheets == (
        CategorySheet(2024, ()),
        CategorySheet(
            2025,
            (
                SourceCategory("Casa", "expenses", "Água"),
                SourceCategory("Salários", "income", "Ordenado"),
            ),
        ),
        CategorySheet(2026, (SourceCategory("Lazer", "expenses", "Cinema"),)),
    )
    assert snapshot.category_problems == (
        '2024_Categorias!R11: a categoria "Perdida" não tem secção (Despesas ou Receitas).',
    )


def test_movement_years_skip_template_sheets(tmp_path):
    path = build_english_header_workbook(tmp_path / "ingles.xlsx")
    assert movement_years(openpyxl.load_workbook(path, data_only=True)) == (2026,)


def test_movement_years_of_synthetic_workbook(synth):
    assert movement_years(openpyxl.load_workbook(synth, data_only=True)) == (2022, 2025)
