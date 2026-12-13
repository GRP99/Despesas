"""Raw-row helpers and builders shared by tests. Raw helpers bypass repositories on purpose."""

from __future__ import annotations

import functools
import io
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree

import openpyxl
from openpyxl.utils import get_column_letter

from despesas.domain.movement_types import MovementType
from despesas.domain.names import fold
from despesas.storage.movements import MovementDraft


def seed_category(db, category_id: int, year: int, *, group_id: int = 1) -> None:
    name = f"Categoria {category_id}"
    with db.transaction() as conn:
        conn.execute("insert or ignore into groups(id) values (?)", (group_id,))
        conn.execute("insert or ignore into categories(id) values (?)", (category_id,))
        conn.execute(
            "insert or ignore into group_years(group_id, year, label, section, sort_order)"
            " values (?, ?, ?, 'expenses', ?)",
            (group_id, year, f"Grupo {group_id}", group_id),
        )
        conn.execute(
            "insert into category_years"
            "(category_id, year, name, name_key, group_id, sort_order, active)"
            " values (?, ?, ?, ?, ?, ?, 1)",
            (category_id, year, name, fold(name), group_id, category_id),
        )


def insert_movement(
    db,
    iso_date: str,
    category_id: int | None = None,
    *,
    cents: int = -100,
    type: str = "dbc",
    description: str = "Movimento de teste",
) -> int:
    with db.transaction() as conn:
        cursor = conn.execute(
            "insert into movements(date, description, cents, type, category_id)"
            " values (?, ?, ?, ?, ?)",
            (iso_date, description, cents, type, category_id),
        )
    return cursor.lastrowid


def draft(**overrides) -> MovementDraft:
    values = {
        "date": date(2026, 6, 15),
        "description": "Movimento de teste",
        "cents": -100,
        "type": MovementType.DBC,
        "category_id": None,
    }
    values.update(overrides)
    return MovementDraft(**values)


# Synthetic workbooks. Every value below is fictional. Layout written by build_synthetic_workbook:
# - "YYYY_Movimentos": title in A1, header on row 2, rows from row 3. Up to 2024: Data, Descrição,
#   Valor, Tipo, Obs, Mês (F). From 2025: Data, Descrição, Valor, Tipo, Obs, Categoria (F), Mês (G).
# - "YYYY": month names in D2..O2, "Total" in Q2, labels in B and C (see ANNUAL_ROWS).
# - "YYYY_Categorias": left block (label C, months D..O, total P), right block totals in R..AE.
# - "Geral": labels in B, one column per year, newest first, from column C.

MONTH_NAMES = (
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
)
MONTH_COLUMNS = tuple("DEFGHIJKLMNO")
ANNUAL_TOTAL_COLUMN = "Q"
ANNUAL_ROWS = {
    "income_bank": 3, "income_cr": 4, "income": 5,
    "expense_bank": 6, "expense_cr": 7, "expenses": 8,
    "invested": 9, "profit": 10,
    "accumulated_bank": 11, "accumulated_cr": 12, "accumulated": 13,
    "fe": 15, "dp": 16, "crt": 17, "pi": 18, "wealth": 19,
}
SYNTH_OPENINGS = {"bank": Decimal(1000), "cr": Decimal(50), "fe": Decimal(300), "dp": Decimal(2000)}
SYNTH_ADJUSTMENT = Decimal(150)
_PRODUCT_LABELS = {
    "fe": "Fundo de Emergência",
    "dp": "Dep Prazo",
    "crt": "Certificados",
    "pi": "Plano de Investimento",
}
_GERAL_ROWS = (
    ("Rendimentos", "income"), ("Despesas", "expenses"), ("Investido", "invested"),
    ("Lucro", "profit"), ("Fundo de Emergência", "fe"), ("Dep Prazo", "dp"),
    ("Certificados", "crt"), ("Plano de Investimento", "pi"),
)


@dataclass(frozen=True)
class SynthRow:
    date: date | None
    description: str
    amount: str | Decimal
    type: str | None
    category: str | None = None
    cached: Decimal | None = None


def movement_columns(year: int) -> dict[str, str]:
    columns = {"date": "A", "description": "B", "amount": "C", "type": "D", "notes": "E"}
    if year >= 2025:
        return {**columns, "category": "F", "month": "G"}
    return {**columns, "month": "F"}


def sample_rows_by_year() -> dict[int, list[SynthRow]]:
    template = SynthRow(None, "", "", None)
    return {
        2022: [
            SynthRow(date(2022, 1, 5), "Salário", Decimal(1000), "vbc"),
            SynthRow(date(2022, 2, 3), "Telefone", Decimal(-30), "tele"),
            SynthRow(date(2022, 3, 1), "Gasolina", Decimal(-40), "carro"),
            SynthRow(date(2022, 4, 1), "Férias", Decimal(-100), "if"),
            SynthRow(date(2023, 1, 2), "Fora do ano", Decimal(-5), "dbc"),
            SynthRow(None, "Sem data", Decimal(-7), "dbc"),
        ],
        2025: [
            SynthRow(
                date(2025, 1, 10), "Compras", "=10+2.5", "dbc", "Supermercado", Decimal("12.5")
            ),
            SynthRow(date(2025, 1, 11), "Conta da água", Decimal(-20), "dbc", "Água"),
            SynthRow(date(2025, 2, 1), "Ordenado", Decimal(900), "rbc", "Salário"),
        ],
        2027: [template, template],
    }


def sample_categories() -> dict[int, list[tuple[str, str, str]]]:
    return {
        2025: [
            ("Casa", "expenses", "Água"),
            ("Casa", "expenses", "Supermercado"),
            ("Trabalho", "income", "Salário"),
        ]
    }


def build_synthetic_workbook(
    path: Path,
    rows_by_year: Mapping[int, Sequence[SynthRow]],
    *,
    categories: Mapping[int, Sequence[tuple[str, str, str]]] = {},
    opening_formula: bool = True,
    manual_adjustment: bool = False,
) -> Path:
    """categories maps a year to (group, section, name) tuples, section "expenses" or "income"."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    cached: dict[tuple[str, str], Decimal] = {}
    years = sorted(rows_by_year)
    for year in years:
        cached.update(_write_movements(wb, year, rows_by_year[year]))
    for index, year in enumerate(years):
        previous = years[index - 1] if index else None
        _write_annual(wb, year, previous, opening_formula, manual_adjustment and index == 1)
    for year in sorted(categories):
        _write_categories(wb, year, categories[year])
    _write_geral(wb, years)
    wb.create_sheet("aux")["A1"] = "auxiliar"
    wb.save(path)
    if cached:
        inject_cached_values(path, cached)
    return path


def _sumifs(year: int, code: str, month: int) -> str:
    sheet = f"'{year}_Movimentos'!"
    cols = movement_columns(year)
    amount, kind, month_col = cols["amount"], cols["type"], cols["month"]
    return (
        f'SUMIFS({sheet}${amount}:${amount},{sheet}${kind}:${kind},"{code}",'
        f"{sheet}${month_col}:${month_col},{month})"
    )


def _write_movements(wb, year: int, rows: Sequence[SynthRow]) -> dict[tuple[str, str], Decimal]:
    ws = wb.create_sheet(f"{year}_Movimentos")
    cols = movement_columns(year)
    headers = {
        "date": "Data", "description": "Descrição", "amount": "Valor", "type": "Tipo",
        "notes": "Obs", "category": "Categoria", "month": "Mês",
    }
    ws["A1"] = f"Movimentos {year}"
    for key, col in cols.items():
        ws[f"{col}2"] = headers[key]
    cached = {}
    for r, row in enumerate(rows, start=3):
        if row.date is not None:
            ws[f"{cols['date']}{r}"] = row.date
        if row.description:
            ws[f"{cols['description']}{r}"] = row.description
        if row.amount != "":
            ws[f"{cols['amount']}{r}"] = row.amount
        if row.type is not None:
            ws[f"{cols['type']}{r}"] = row.type
        if row.category is not None and "category" in cols:
            ws[f"{cols['category']}{r}"] = row.category
        ws[f"{cols['month']}{r}"] = f'=IF(A{r}="","",MONTH(A{r}))'
        if row.cached is not None:
            cached[(ws.title, f"{cols['amount']}{r}")] = row.cached
    return cached


def _write_annual(wb, year, previous, opening_formula, manual_adjustment) -> None:
    ws = wb.create_sheet(str(year))
    rows = ANNUAL_ROWS
    for name, col in zip(MONTH_NAMES, MONTH_COLUMNS):
        ws[f"{col}2"] = name
    ws[f"{ANNUAL_TOTAL_COLUMN}2"] = "Total"
    for row, b, c in (
        (3, "Rendimentos", "Bc"), (4, None, "Cr"), (5, None, "TT"),
        (6, "Despesas", "Bc"), (7, None, "Cr"), (8, None, "TT"),
        (9, "Investido", None), (10, "Lucro", None),
        (11, "Acumulado", "Bc"), (12, None, "Car"), (13, None, "TT"), (19, None, "TT"),
    ):
        if b:
            ws[f"B{row}"] = b
        if c:
            ws[f"C{row}"] = c
    for code, label in _PRODUCT_LABELS.items():
        ws[f"B{rows[code]}"] = label
        if previous is not None:
            ws[f"C{rows[code]}"] = f"='{previous}'!O{rows[code]}"
        elif code in SYNTH_OPENINGS:
            ws[f"C{rows[code]}"] = SYNTH_OPENINGS[code]
    for month, col in enumerate(MONTH_COLUMNS, start=1):
        prev_col = MONTH_COLUMNS[month - 2] if month > 1 else None
        s = functools.partial(_sumifs, year, month=month)
        ws[f"{col}3"] = f"={s('rbc')}"
        ws[f"{col}4"] = f"={s('rcr')}"
        ws[f"{col}5"] = f"={col}3+{col}4"
        ws[f"{col}6"] = f"={s('dbc')}"
        ws[f"{col}7"] = f"={s('dcr')}"
        ws[f"{col}8"] = f"={col}6+{col}7"
        ws[f"{col}9"] = "=" + "+".join(s(code) for code in _PRODUCT_LABELS)
        ws[f"{col}10"] = f"={col}5+{col}8"
        flows = {11: f"{col}3+{col}6+{col}9", 12: f"{col}4+{col}7"}
        for row, flow in flows.items():
            if prev_col:
                start = f"{prev_col}{row}+"
            elif previous is not None:
                start = f"'{previous}'!O{row}+"
            elif opening_formula:
                start = f"{SYNTH_OPENINGS['bank' if row == 11 else 'cr']}+"
            else:
                start = ""
            ws[f"{col}{row}"] = f"={start}{flow}"
        ws[f"{col}13"] = f"={col}11+{col}12"
        for code in _PRODUCT_LABELS:
            row = rows[code]
            ws[f"{col}{row}"] = f"={prev_col or 'C'}{row}-{s(code)}"
        ws[f"{col}19"] = f"={col}13+{col}15+{col}16+{col}17+{col}18"
    if manual_adjustment:
        fe_feb, invested_mar = ws[f"E{rows['fe']}"], ws[f"F{rows['invested']}"]
        fe_feb.value = f"{fe_feb.value}+{SYNTH_ADJUSTMENT}"
        invested_mar.value = f"{invested_mar.value}+'{year}_Movimentos'!C3"
    for row in range(3, 11):
        ws[f"{ANNUAL_TOTAL_COLUMN}{row}"] = f"=SUM(D{row}:O{row})"
    for row in (11, 12, 13, 15, 16, 17, 18, 19):
        ws[f"{ANNUAL_TOTAL_COLUMN}{row}"] = f"=O{row}"


def _write_categories(wb, year: int, categories: Sequence[tuple[str, str, str]]) -> None:
    ws = wb.create_sheet(f"{year}_Categorias")
    cols = movement_columns(year)
    sheet = f"'{year}_Movimentos'!"
    amount, cat_col, month_col = cols["amount"], cols.get("category", "F"), cols["month"]
    ws["C2"], ws["P2"], ws["R2"], ws["AE2"] = "Categoria", "Total", "Resumo", "Total"
    for name, col in zip(MONTH_NAMES, MONTH_COLUMNS):
        ws[f"{col}2"] = name
    right = [get_column_letter(19 + i) for i in range(12)]
    row = 3
    section_totals: dict[str, list[int]] = {"expenses": [], "income": []}
    for section, title in (("expenses", "Despesas"), ("income", "Receitas")):
        groups: dict[str, list[str]] = {}
        for group, item_section, name in categories:
            if item_section == section:
                groups.setdefault(group, []).append(name)
        if groups:
            ws[f"B{row}"] = title
        for group, names in groups.items():
            ws[f"C{row}"] = f"   {group}"
            first = row + 1
            for name in names:
                row += 1
                ws[f"C{row}"] = name
                for month, col in enumerate(MONTH_COLUMNS, start=1):
                    ws[f"{col}{row}"] = (
                        f"=SUMIFS({sheet}${amount}:${amount},{sheet}${cat_col}:${cat_col},"
                        f"$C{row},{sheet}${month_col}:${month_col},{month})"
                    )
                ws[f"P{row}"] = f"=SUM(D{row}:O{row})"
            row += 1
            ws[f"C{row}"] = f"Total desp. {group}"
            for col in (*MONTH_COLUMNS, "P"):
                ws[f"{col}{row}"] = f"=SUM({col}{first}:{col}{row - 1})"
            section_totals[section].append(row)
            row += 2
    for r, label, section in ((3, "Total Despesas", "expenses"), (4, "Total Receitas", "income")):
        ws[f"R{r}"] = label
        for left, col in zip((*MONTH_COLUMNS, "P"), (*right, "AE")):
            ws[f"{col}{r}"] = "=" + ("+".join(f"{left}{t}" for t in section_totals[section]) or "0")
    ws["R5"] = "Lucro"
    for col in (*right, "AE"):
        ws[f"{col}5"] = f"={col}3+{col}4"


def _write_geral(wb, years: Sequence[int]) -> None:
    ws = wb.create_sheet("Geral")
    ws["B2"] = "Indicador"
    for index, year in enumerate(sorted(years, reverse=True)):
        col = get_column_letter(3 + index)
        ws[f"{col}2"] = year
        for r, (label, key) in enumerate(_GERAL_ROWS, start=3):
            ws[f"B{r}"] = label
            ws[f"{col}{r}"] = f"='{year}'!{ANNUAL_TOTAL_COLUMN}{ANNUAL_ROWS[key]}"


def inject_cached_values(path: Path, values: Mapping[tuple[str, str], Decimal | str]) -> None:
    """Write <v> cached results into formula cells. openpyxl never writes them. Text gets t="str"."""
    with zipfile.ZipFile(path) as archive:
        entries = {info: archive.read(info.filename) for info in archive.infolist()}
    by_name = {info.filename: info for info in entries}
    sheet_files = _sheet_files(entries[by_name["xl/workbook.xml"]],
                               entries[by_name["xl/_rels/workbook.xml.rels"]])
    by_sheet: dict[str, dict[str, Decimal | str]] = {}
    for (sheet, cell), value in values.items():
        by_sheet.setdefault(sheet, {})[cell] = value
    for sheet, cells in by_sheet.items():
        info = by_name[sheet_files[sheet]]
        xml = entries[info].decode("utf-8")
        for cell, value in cells.items():
            xml = _set_cached(xml, cell, value)
        entries[info] = xml.encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for info, data in entries.items():
            archive.writestr(info, data)
    path.write_bytes(buffer.getvalue())


def _sheet_files(workbook_xml: bytes, rels_xml: bytes) -> dict[str, str]:
    main = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel_id = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    pkg = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    targets = {
        rel.get("Id"): rel.get("Target")
        for rel in ElementTree.fromstring(rels_xml).iter(f"{pkg}Relationship")
    }
    files = {}
    for sheet in ElementTree.fromstring(workbook_xml).iter(f"{main}sheet"):
        target = targets[sheet.get(rel_id)]
        files[sheet.get("name")] = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
    return files


def _set_cached(xml: str, cell: str, value: Decimal | str) -> str:
    pattern = re.compile(rf'(<c r="{cell}"[^>]*>)(.*?)(</c>)', re.DOTALL)
    match = pattern.search(xml)
    if match is None or "<f>" not in match.group(2):
        raise ValueError(f"No formula cell {cell}")
    opening = re.sub(r'\st="[^"]*"', "", match.group(1))
    if isinstance(value, str):
        opening = opening[:-1] + ' t="str">'
    inner = re.sub(r"<v\s*/>|<v>.*?</v>", "", match.group(2)) + f"<v>{value}</v>"
    return xml[: match.start()] + opening + inner + match.group(3) + xml[match.end():]


def build_expected_workbook(path: Path, sheets: Mapping[str, Mapping[str, object]]) -> Path:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, cells in sheets.items():
        ws = wb.create_sheet(name)
        for address, value in cells.items():
            ws[address] = value
    wb.save(path)
    return path


def large_member_zip(size: int, *, chunk: int = 1_000_000) -> bytes:
    """A small zip holding one highly compressible member of `size` uncompressed bytes."""
    buffer = io.BytesIO()
    zeros = b"\0" * chunk
    with (
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive,
        archive.open("xl/grande.xml", "w", force_zip64=True) as member,
    ):
        for _ in range(size // chunk):
            member.write(zeros)
        member.write(b"\0" * (size % chunk))
    return buffer.getvalue()


def seed_validation_scenario(services) -> None:
    """2026 with one expenses group and category; every value is fictional."""
    group_id = services.categories.add_group(2026, "Casa", "expenses")
    agua = services.categories.add_category(2026, "Água", group_id)
    for iso, cents, code, category_id in (
        ("2026-01-10", 100000, "rbc", None),
        ("2026-01-12", -25050, "dbc", None),
        ("2026-01-15", -30000, "fe", None),
        ("2026-02-03", -20000, "pi", agua),
    ):
        services.movements.create(
            MovementDraft(date.fromisoformat(iso), "Movimento fictício", cents,
                          MovementType(code), category_id)
        )


def build_english_header_workbook(path: Path) -> Path:
    """One 2026 movement and a 2026 annual sheet whose month headers are in English."""
    return build_expected_workbook(
        path,
        {
            "2026_Movimentos": {
                "A2": "Data", "B2": "Descrição", "C2": "Valor", "D2": "Tipo",
                "A3": date(2026, 1, 5), "B3": "Compra fictícia", "C3": -10, "D3": "dbc",
            },
            "2026": {
                "D2": "January", "E2": "February", "Q2": "Total",
                "B3": "Rendimentos", "C3": "Bc", "D3": 0,
                "B11": "Acumulado", "C11": "Bc", "D11": 100, "C12": "Car", "D12": 0,
            },
            "2027_Movimentos": {"A2": "Data", "B2": "Descrição", "C2": "Valor", "D2": "Tipo"},
            "2027": {"D2": "January", "E2": "February"},
        },
    )  # fmt: skip
