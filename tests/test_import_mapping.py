from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from despesas.domain.movement_types import MovementType
from despesas.importing.duplicates import mark_duplicates
from despesas.importing.mapping import ColumnMapping, build_preview, suggest_type
from despesas.importing.readers import ImportFileError, RawTable
from despesas.storage.movements import StoredMovement

SIGNED = ColumnMapping(
    header_row=1,
    date_column="Data",
    description_column="Descrição",
    amount_column="Montante",
    debit_column=None,
    credit_column=None,
    decimal_separator=",",
    date_format="%d/%m/%Y",
    account="bank",
)


def table(*rows, headers=("Data", "Descrição", "Montante"), kind="csv") -> RawTable:
    return RawTable(headers=headers, rows=tuple(rows), kind=kind)


def test_xlsx_date_cells_ignore_text_date_format():
    rows = build_preview(
        table((date(2026, 1, 5), "Continente", Decimal("-12.5")), kind="xlsx"), SIGNED
    )
    row = rows[0]
    assert (row.date, row.cents, row.type) == (date(2026, 1, 5), -1250, MovementType.DBC)
    assert row.issues == [] and row.selected and not row.rounded
    assert row.raw_amount == "-12.5"
    iso_text = build_preview(table(("2026-01-05", "A", "1,00")), SIGNED)[0]
    assert iso_text.date is None and not iso_text.selected
    assert any(issue.startswith("Data") for issue in iso_text.issues)
    iso_format = build_preview(
        table(("2026-01-05", "A", "1,00")), replace(SIGNED, date_format="%Y-%m-%d")
    )[0]
    assert iso_format.date == date(2026, 1, 5) and iso_format.issues == []


def test_dates_outside_supported_years_are_issues():
    rows = build_preview(
        table(
            ("05/01/1989", "Antiga", "-1,00"),
            (date(2101, 1, 1), "Futura", "-1,00"),
            ("31/02/2026", "Inexistente", "-1,00"),
        ),
        SIGNED,
    )
    for row in rows:
        assert row.date is None and not row.selected
        assert len(row.issues) == 1 and row.issues[0].startswith("Data")
    assert "1990" in rows[0].issues[0] and "2100" in rows[1].issues[0]
    custom = build_preview(
        table(("1980-01-01", "A", "1,00")), replace(SIGNED, date_format="%Y-%m-%d")
    )[0]
    assert custom.date is None and "1990" in custom.issues[0]


def test_signed_amount_column_vs_debit_credit_columns():
    signed = build_preview(
        table(("05/01/2026", "Mercado", "-12,50"), ("06/01/2026", "Salário", "1.234,56")),
        SIGNED,
    )
    assert [(r.cents, r.type, r.raw_amount) for r in signed] == [
        (-1250, MovementType.DBC, "-12,50"),
        (123456, MovementType.RBC, "1.234,56"),
    ]
    split = replace(
        SIGNED, amount_column=None, debit_column="Débito", credit_column="Crédito", account="cr"
    )
    rows = build_preview(
        table(
            ("05/01/2026", "A", "12,50", ""),
            ("06/01/2026", "B", "", "100,00"),
            ("07/01/2026", "C", "-3,00", ""),
            ("08/01/2026", "D", "", ""),
            headers=("Data", "Descrição", "Débito", "Crédito"),
        ),
        split,
    )
    assert [(r.cents, r.type, r.raw_amount) for r in rows[:3]] == [
        (-1250, MovementType.DCR, "12,50|"),
        (10000, MovementType.RCR, "|100,00"),
        (-300, MovementType.DCR, "-3,00|"),
    ]
    assert rows[3].cents is None and rows[3].issues == ["Valor em falta."]


def test_rounding_is_flagged_and_blank_rows_are_deselected():
    rows = build_preview(
        table(
            ("05/01/2026", "Arredondado", Decimal("12.345")),
            ("05/01/2026", "Sem valor", ""),
            ("", "Sem data", "-1,00"),
            ("05/01/2026", "Ambíguo", "1.234"),
            ("05/01/2026", "Inválido", "doze"),
        ),
        SIGNED,
    )
    rounded = rows[0]
    assert rounded.cents == 1235 and rounded.rounded and not rounded.selected
    assert rounded.type == MovementType.RBC
    assert rounded.issues[0].startswith("Valor com mais de 2 casas decimais")
    assert (rows[1].cents, rows[1].type, rows[1].issues, rows[1].selected) == (
        None,
        None,
        ["Valor em falta."],
        False,
    )
    assert (rows[2].date, rows[2].issues, rows[2].selected) == (None, ["Data em falta."], False)
    assert rows[3].cents is None and "ambíguo" in rows[3].issues[0]
    assert rows[4].cents is None and rows[4].issues == ["Valor inválido: doze."]


def test_statement_spanning_december_and_january_keeps_each_date():
    rows = build_preview(
        table(("30/12/2025", "Jantar", "-40,00"), ("02/01/2026", "Almoço", "-15,00")), SIGNED
    )
    assert [r.date for r in rows] == [date(2025, 12, 30), date(2026, 1, 2)]
    assert [(r.index, r.source_row) for r in rows] == [(0, 2), (1, 3)]
    with_sources = RawTable(
        headers=("Data", "Descrição", "Montante"),
        rows=(("30/12/2025", "Jantar", "-40,00"),),
        source_rows=(9,),
    )
    assert build_preview(with_sources, SIGNED)[0].source_row == 9


def test_mapping_with_unknown_column_is_refused():
    with pytest.raises(ImportFileError, match="Valor"):
        build_preview(table(("05/01/2026", "A", "1")), replace(SIGNED, amount_column="Valor"))
    no_amount = replace(SIGNED, amount_column=None)
    with pytest.raises(ImportFileError, match="débito"):
        build_preview(table(("05/01/2026", "A", "1")), no_amount)


def test_suggest_type():
    assert (
        suggest_type("bank", 5),
        suggest_type("bank", -5),
        suggest_type("cr", 5),
        suggest_type("cr", -5),
    ) == ("rbc", "dbc", "rcr", "dcr")


def test_duplicate_against_existing_and_within_batch_needs_decision():
    existing = [
        StoredMovement(date(2026, 1, 5), "Água Lda", -1250, MovementType.DBC, id=42),
    ]
    rows = build_preview(
        table(
            ("05/01/2026", "agua lda", "-12,50"),
            ("06/01/2026", "Pão", "-1,00"),
            ("06/01/2026", "PAO", "-1,00"),
            ("05/01/2026", "Água Lda", "12,50"),
            ("07/01/2026", "Sem valor", ""),
            ("07/01/2026", "Sem valor", ""),
        ),
        SIGNED,
    )
    rows[0].duplicate_decision = "keep"
    mark_duplicates(rows, existing)
    assert [r.duplicate_of for r in rows] == [42, None, -2, None, None, None]
    assert all(r.duplicate_decision is None for r in rows)


def test_amounts_out_of_range_are_row_issues():
    split = replace(SIGNED, amount_column=None, debit_column="Débito", credit_column="Crédito")
    rows = build_preview(
        table(
            ("05/01/2026", "Enorme", "1" * 30),
            ("05/01/2026", "Excel", Decimal("2e12")),
            ("05/01/2026", "Limite", "-1.000.000.000,00"),
            ("05/01/2026", "Máximo", "-999.999.999,99"),
            ("05/01/2026", "Não número", Decimal("NaN")),
        ),
        SIGNED,
    )
    assert [r.issues for r in rows[:3]] == [["Valor fora do intervalo permitido."]] * 3
    assert all(r.cents is None and r.type is None and not r.selected for r in rows[:3])
    assert rows[0].raw_amount == "1" * 30
    assert rows[3].cents == -99_999_999_999 and rows[3].selected
    assert rows[4].issues == ["Valor fora do intervalo permitido."]
    huge = build_preview(
        table(
            ("05/01/2026", "Split", "", "9" * 30),
            headers=("Data", "Descrição", "Débito", "Crédito"),
        ),
        split,
    )[0]
    assert huge.issues == ["Valor fora do intervalo permitido."] and not huge.selected


def test_duplicate_key_collapses_whitespace():
    existing = [
        StoredMovement(date(2026, 1, 5), "Pingo Doce Loja 4", -1250, MovementType.DBC, id=7)
    ]
    rows = build_preview(table(("05/01/2026", "Pingo Doce\nLoja 4", "-12,50")), SIGNED)
    mark_duplicates(rows, existing)
    assert rows[0].duplicate_of == 7
