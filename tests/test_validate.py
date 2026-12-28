from __future__ import annotations

import hashlib
import io
from datetime import date
from types import MappingProxyType

import openpyxl

from despesas.domain.money import format_eur
from despesas.domain.movement_types import Account, MovementType
from despesas.migration.plan import AcceptedDifference
from despesas.migration.report_sheets import (
    ExpectedValues,
    SheetsSeen,
    ValueKey,
    parse_report_sheets,
)
from despesas.migration.validate import (
    Status,
    accepted_differences,
    compare,
    describe_resolutions,
    format_report,
    main,
    read_expected,
    required_areas,
)
from despesas.services.container import build_services
from despesas.storage.adjustments import NewAdjustment
from despesas.storage.batches import BatchRepository
from despesas.storage.database import Database
from despesas.storage.movements import MovementDraft
from tests.factories import (
    MONTH_NAMES,
    build_english_header_workbook,
    build_expected_workbook,
    seed_validation_scenario,
)


def A(row, month=None):
    return ValueKey("annual", 2026, row, month)


def G(year, row):
    return ValueKey("general", year, row)


def C(row):
    return ValueKey("categories", 2026, row)


def _scenario(db):
    services = build_services(db, clock=lambda: date(2027, 3, 1))
    seed_validation_scenario(services)
    return services


def _annual_workbook(path, income):
    return build_expected_workbook(
        path,
        {
            "2026": {
                "D2": MONTH_NAMES[0],
                "E2": MONTH_NAMES[1],
                "Q2": "Total",
                "B3": "Rendimentos",
                "C3": "Bc",
                "D3": income,
                "Q3": income,
            }
        },
    )


def _database(data_dir):
    db = Database.open(data_dir / "despesas.db")
    services = build_services(db, clock=lambda: date(2026, 6, 15))
    seed_validation_scenario(services)
    db.close()
    return data_dir / "despesas.db"


def _snapshot(directory):
    return {
        path.name: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
        for path in directory.iterdir()
    }


def test_validate_reports_match_and_divergences(db):
    services = _scenario(db)
    report = compare(
        ExpectedValues(
            {
                A("income", 1): 100000,
                A("income"): 100000,
                A("expenses"): -25050,
                A("invested"): -50000,
                A("profit"): 74950,
                A("accumulated_bank", 1): 44950,
                A("accumulated_bank", 2): 24950,
                A("fe"): 30000,
                A("pi"): 20000,
                G(2026, "income"): 100000,
                G(2026, "invested"): None,
                G(2027, "invested"): -50000,
                G(2027, "fe"): 0,
                C("category:água"): -20000,
                C("group:casa"): -20000,
                C("total_expenses"): -20000,
                C("profit"): -20000,
                C("total_income"): 0,
            }
        ),
        services,
    )
    by_key = {c.key: c for c in report.checks}
    assert report.differences == () and report.ok
    assert {k for k, c in by_key.items() if c.status is Status.DIVERGENCE} == {
        G(2026, "invested"),
        G(2027, "invested"),
        G(2027, "fe"),
        C("category:água"),
        C("group:casa"),
        C("total_expenses"),
        C("profit"),
    }
    assert by_key[G(2026, "invested")].actual == 50000
    assert by_key[G(2026, "invested")].note_pt == "Excel em branco no primeiro ano."
    assert by_key[G(2027, "fe")].note_pt == "Ano modelo: o Excel não leva saldos."
    assert by_key[C("group:casa")].note_pt == "O Excel soma investimentos categorizados."
    assert by_key[C("total_income")].status is Status.MATCH
    assert len(report.matches) == 11


def test_category_totals_are_compared_by_stored_section_like_the_workbook(db):
    services = build_services(db, clock=lambda: date(2027, 3, 1))
    group_id = services.categories.add_group(2026, "Casa", "income")
    renda = services.categories.add_category(2026, "Renda", group_id)
    services.movements.create(
        MovementDraft(date(2026, 1, 10), "Movimento fictício", -20000, MovementType("dbc"), renda)
    )
    report = compare(ExpectedValues({C("total_income"): -20000, C("total_expenses"): 0}), services)
    assert {c.key: c.status for c in report.checks} == {
        C("total_income"): Status.MATCH,
        C("total_expenses"): Status.MATCH,
    }


def test_missing_category_and_blank_first_year_zero(db):
    services = _scenario(db)
    report = compare(
        ExpectedValues(
            {
                C("category:luz"): -100,
                G(2026, "invested"): None,
                A("accumulated_bank", 3): None,
                A("income", 3): None,
                ValueKey("annual", 2027, "accumulated_bank", 1): 0,
            }
        ),
        services,
    )
    by_key = {c.key: c for c in report.checks}
    assert by_key[C("category:luz")].status is Status.DIFFERENCE
    assert by_key[C("category:luz")].actual is None
    assert by_key[G(2026, "invested")].status is Status.DIVERGENCE
    assert A("accumulated_bank", 3) not in by_key
    assert by_key[A("income", 3)].status is Status.MATCH
    template = by_key[ValueKey("annual", 2027, "accumulated_bank", 1)]
    assert (template.status, template.actual) == (Status.DIVERGENCE, 24950)
    assert template.note_pt == "Ano modelo: o Excel não leva saldos."
    assert not report.ok


def test_group_label_in_both_sections_compares_the_expenses_group(db):
    services = _scenario(db)
    services.categories.add_group(2026, "Casa", "income")
    report = compare(ExpectedValues({C("group:casa"): 0}), services)

    (check,) = report.checks
    assert check.status is Status.MATCH
    assert "despesas" in check.note_pt
    assert check.note_pt in format_report(report)


def test_difference_is_reported_with_expected_actual_and_exit_code_1(tmp_path, capsys):
    data_dir = tmp_path / "data"
    _database(data_dir)
    workbook = _annual_workbook(tmp_path / "esperado.xlsx", 1001)

    code = main(["--workbook", str(workbook), "--data-dir", str(data_dir)])

    out = capsys.readouterr().out
    assert code == 1
    assert format_eur(100100) in out
    assert format_eur(100000) in out
    assert format_eur(-100) in out


def test_matching_workbook_exits_with_0(tmp_path, capsys):
    data_dir = tmp_path / "data"
    _database(data_dir)
    workbook = _annual_workbook(tmp_path / "esperado.xlsx", 1000)

    assert main(["--workbook", str(workbook), "--data-dir", str(data_dir)]) == 0
    assert "Sem diferenças" in capsys.readouterr().out


def test_validate_does_not_modify_database(tmp_path, capsys):
    data_dir = tmp_path / "data"
    _database(data_dir)
    workbook = _annual_workbook(tmp_path / "esperado.xlsx", 1001)
    before = _snapshot(data_dir)

    main(["--workbook", str(workbook), "--data-dir", str(data_dir)])

    assert _snapshot(data_dir) == before


def test_missing_database_is_a_usage_error_and_creates_nothing(tmp_path, capsys):
    data_dir = tmp_path / "vazio"
    data_dir.mkdir()
    workbook = _annual_workbook(tmp_path / "esperado.xlsx", 1000)

    assert main(["--workbook", str(workbook), "--data-dir", str(data_dir)]) == 2
    assert "base de dados" in capsys.readouterr().out
    assert list(data_dir.iterdir()) == []


def test_read_expected_uses_shared_parser_without_writing(tmp_path):
    path = _annual_workbook(tmp_path / "esperado.xlsx", 1000)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    expected = read_expected(path)

    shared = parse_report_sheets(
        openpyxl.load_workbook(io.BytesIO(path.read_bytes()), data_only=True)
    )
    assert expected == shared
    assert expected.values[A("income_bank", 1)] == 100000
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


def test_accepted_balance_difference_carries_to_later_months_and_is_not_a_failure(db):
    services = _scenario(db)
    expected = ExpectedValues(
        {
            A("accumulated_bank", 1): 45050,
            A("accumulated_bank", 2): 25050,
            A("accumulated", 2): 25050,
            A("wealth", 2): 75050,
            G(2026, "income"): 100000,
        }
    )
    accepted = (
        AcceptedDifference(
            ValueKey("annual", 2026, "accumulated_bank", 1), 100, "Diferença do Excel"
        ),
    )

    report = compare(expected, services, accepted)

    assert {c.status for c in report.checks if c.key.area == "annual"} == {Status.ACCEPTED}
    assert report.accepted[0].note_pt == "Diferença do Excel"
    assert report.ok
    without = compare(expected, services)
    assert {c.status for c in without.checks if c.key.area == "annual"} == {Status.DIFFERENCE}


def test_accepted_flow_difference_applies_to_its_month_and_total(db):
    services = _scenario(db)
    expected = ExpectedValues({A("income", 1): 100100, A("income"): 100100, A("income", 2): 100})
    accepted = (AcceptedDifference(A("income", 1), 100, "Arredondamento"),)

    by_key = {c.key: c for c in compare(expected, services, accepted).checks}

    assert by_key[A("income", 1)].status is Status.ACCEPTED
    assert by_key[A("income")].status is Status.ACCEPTED
    assert by_key[A("income", 2)].status is Status.DIFFERENCE


def test_accepted_component_flow_gap_carries_into_derived_annual_and_general_cells(db):
    services = _scenario(db)
    expected = ExpectedValues(
        {
            A("income_bank", 1): 100100,
            A("income", 1): 100100,
            A("income"): 100100,
            A("profit", 1): 75050,
            A("profit"): 75050,
            G(2026, "income"): 100100,
            G(2026, "profit"): 75050,
            A("expenses"): -25050,
        }
    )
    accepted = (AcceptedDifference(A("income_bank", 1), 100, "Arredondamento"),)

    by_key = {c.key: c for c in compare(expected, services, accepted).checks}

    assert {k for k, c in by_key.items() if c.status is Status.ACCEPTED} == set(expected.values) - {
        A("expenses")
    }
    assert by_key[A("expenses")].status is Status.MATCH
    assert by_key[G(2026, "income")].note_pt == "Arredondamento"
    without = {c.key: c.status for c in compare(expected, services).checks}
    assert without[G(2026, "income")] is Status.DIFFERENCE
    assert without[A("income")] is Status.DIFFERENCE


def _two_year_scenario(db):
    services = build_services(db, clock=lambda: date(2026, 3, 1))
    for iso, cents, code in (
        ("2025-03-10", 100000, "rbc"),
        ("2025-06-01", -10000, "dp"),
        ("2026-01-10", 50000, "rbc"),
    ):
        services.movements.create(
            MovementDraft(date.fromisoformat(iso), "Movimento fictício", cents, MovementType(code))
        )
    return services


def test_accepted_product_increment_carries_into_general_invested_and_later_products(db):
    services = _two_year_scenario(db)
    expected = ExpectedValues(
        {
            G(2025, "income"): 100000,
            G(2025, "invested"): 10500,
            G(2025, "dp"): 10500,
            G(2026, "income"): 50000,
            G(2026, "invested"): 0,
            G(2026, "dp"): 10500,
        }
    )
    accepted = (AcceptedDifference(ValueKey("annual", 2025, "dp", 12), 500, "Juros"),)

    by_key = {c.key: c for c in compare(expected, services, accepted).checks}

    assert {k for k, c in by_key.items() if c.status is Status.ACCEPTED} == {
        G(2025, "invested"),
        G(2025, "dp"),
        G(2026, "dp"),
    }
    assert (by_key[G(2025, "invested")].actual, by_key[G(2026, "dp")].actual) == (10000, 10000)
    assert by_key[G(2026, "invested")].status is Status.MATCH
    assert compare(expected, services).differences != ()


def test_accepted_december_balance_gap_carries_into_next_year_months(db):
    services = _two_year_scenario(db)
    expected = ExpectedValues(
        {
            ValueKey("annual", 2026, "accumulated_bank", 1): 140100,
            ValueKey("annual", 2026, "accumulated_bank", 2): 140100,
        }
    )
    accepted = (AcceptedDifference(ValueKey("annual", 2025, "accumulated_bank", 12), 100, "Saldo"),)

    report = compare(expected, services, accepted)

    assert [(c.actual, c.status) for c in report.checks] == [(140000, Status.ACCEPTED)] * 2
    assert {c.status for c in compare(expected, services).checks} == {Status.DIFFERENCE}


def test_resolutions_and_accepted_differences_come_from_migration_batches(db):
    batches = BatchRepository(db)
    batch_id = batches.create("migration", "livro.xlsm", "abc")
    batches.set_result(
        batch_id,
        {
            "counts": {"movements": 0, "adjustments": 1, "excluded": 1, "years": [2026]},
            "resolutions": [
                {"issue_key": "layout:2025", "choice": "acknowledge", "reason": "Em inglês"}
            ],
            "excluded": [{"sheet": "2026_Movimentos", "row": 7, "reason": "Duplicada"}],
            "accepted": [
                {
                    "area": "annual",
                    "year": 2026,
                    "row": "accumulated_bank",
                    "month": 1,
                    "cents": 100,
                    "reason": "Diferença do Excel",
                }
            ],
            "sheet_summaries": [],
        },
    )
    services = build_services(db)
    services.adjustments.add(
        NewAdjustment(date(2026, 3, 31), Account.CR, -500, "correction", "Acerto", "x"),
        batch_id=batch_id,
    )

    accepted = accepted_differences(db)
    lines = describe_resolutions(db)

    assert accepted == (AcceptedDifference(A("accumulated_bank", 1), 100, "Diferença do Excel"),)
    assert any(
        "31/03/2026" in line and format_eur(-500) in line and "Acerto" in line for line in lines
    )
    assert any(
        "Diferença do Excel" in line and f"{format_eur(100)} (Excel menos app)" in line
        for line in lines
    )
    assert any("2026_Movimentos" in line and "Duplicada" in line for line in lines)
    assert "Folha 2025 sem formato reconhecido, registada como verificada. Motivo: Em inglês" in lines
    assert not any("Ajuste manual" in line for line in lines)
    report = compare(ExpectedValues({}), services, accepted)
    text = format_report(report.__class__(report.checks, lines))
    assert "Decisões aprovadas na migração" in text
    assert "Acerto" in text


def test_main_rejects_lock_file_with_exit_code_2(tmp_path, capsys):
    data_dir = tmp_path / "data"
    _database(data_dir)
    lock = tmp_path / "~$Despesas.xlsm"
    lock.write_bytes(b"lock")

    code = main(["--workbook", str(lock), "--data-dir", str(data_dir)])

    assert code == 2
    assert "ficheiro temporário do Excel" in capsys.readouterr().out


def test_unrecognized_annual_sheet_fails_coverage_with_exit_code_1(tmp_path, capsys):
    data_dir = tmp_path / "data"
    _database(data_dir)
    workbook = build_english_header_workbook(tmp_path / "ingles.xlsx")

    code = main(["--workbook", str(workbook), "--data-dir", str(data_dir)])

    out = capsys.readouterr().out
    assert code == 1
    assert "Áreas sem valores reconhecidos\n- Folha 2026 (resumo anual)" in out
    assert "Folha 2027" not in out
    assert "Resultado: 1 áreas sem valores reconhecidos." in out


def test_required_area_without_values_is_a_coverage_failure(db):
    services = _scenario(db)
    expected = ExpectedValues({A("income_bank", 1): 100000, C("total_expenses"): 0})
    report = compare(
        expected, services, required=(("annual", 2026), ("general", None), ("categories", 2026))
    )
    assert not report.differences
    assert report.missing == (("general", None),)
    assert not report.ok
    text = format_report(report)
    assert "Valores comparados por área\n- Folha 2026 (resumo anual): 1\n" in text
    assert "- Folha 2026_Categorias: 1" in text
    assert "Áreas sem valores reconhecidos\n- Folha Geral" in text


def test_required_areas_follow_movements_and_report_sheets():
    sheets = SheetsSeen(
        annual=MappingProxyType({2025: (), 2026: (), 2027: ()}), general=True, categories=(2026,)
    )
    assert required_areas(sheets, (2025, 2026, 2028)) == (
        ("annual", 2025),
        ("annual", 2026),
        ("annual", 2028),
        ("general", None),
        ("categories", 2026),
    )
    assert required_areas(SheetsSeen(), ()) == ()
