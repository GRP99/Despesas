from __future__ import annotations

import re
import zipfile
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Font

from despesas.importing.readers import (
    ImportFileError,
    RawTable,
    UploadLimits,
    detect_kind,
    read_table,
)
from tests.factories import large_member_zip


def write(tmp_path: Path, raw: bytes, name: str = "extrato.csv") -> Path:
    path = tmp_path / name
    path.write_bytes(raw)
    return path


def write_xlsx(tmp_path: Path, sheets: dict[str, list[list[object]]]) -> Path:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    path = tmp_path / "extrato.xlsx"
    wb.save(path)
    return path


def test_portuguese_bank_csv(tmp_path):
    raw = 'Data;Descrição;Montante\r\n05/01/2026;"Pingo Doce\nLoja 4";-12,50\r\n'.encode(
        "utf-8-sig"
    )
    t = read_table(write(tmp_path, raw), "csv")
    assert t.headers == ("Data", "Descrição", "Montante")
    assert t.rows[0][1] == "Pingo Doce\nLoja 4" and t.rows[0][2] == "-12,50"
    latin = "Data;Descrição;Montante\r\n05/01/2026;Água;-3,00\r\n".encode("cp1252")
    assert read_table(write(tmp_path, latin), "csv", encoding="cp1252").rows[0][1] == "Água"
    with pytest.raises(ImportFileError, match="codificação") as error:
        read_table(write(tmp_path, latin), "csv")
    assert "\ufffd" not in str(error.value) and "gua" not in str(error.value)


def test_header_row_skips_preamble_lines(tmp_path):
    raw = (
        "Conta;PT50 0000 0000\n"
        "Titular;Ana Exemplo\n"
        "Período;01/01/2026 a 31/01/2026\n"
        "Data;Descrição;Montante\n"
        "05/01/2026;Café;-1,20\n"
        "06/01/2026;Padaria;-2,40\n"
    ).encode()
    t = read_table(write(tmp_path, raw), "csv", header_row=4)
    assert t.headers == ("Data", "Descrição", "Montante")
    assert t.rows[0] == ("05/01/2026", "Café", "-1,20") and len(t.rows) == 2
    assert t.preamble == (
        ("Conta", "PT50 0000 0000"),
        ("Titular", "Ana Exemplo"),
        ("Período", "01/01/2026 a 31/01/2026"),
    )
    assert t.source_rows == (5, 6)


def test_header_row_beyond_the_file_is_refused(tmp_path):
    with pytest.raises(ImportFileError, match="cabeçalho"):
        read_table(write(tmp_path, b"Data;Valor\n"), "csv", header_row=3)


def test_csv_delimiters_are_sniffed(tmp_path):
    for delimiter in (",", "\t", "|"):
        raw = f"Data{delimiter}Descrição{delimiter}Valor\n05/01/2026{delimiter}A{delimiter}1\n"
        t = read_table(write(tmp_path, raw.encode()), "csv")
        assert t.headers == ("Data", "Descrição", "Valor")
        assert t.rows == (("05/01/2026", "A", "1"),)


def test_csv_headers_are_unique_cells_are_trimmed_and_blank_rows_dropped(tmp_path):
    raw = (
        " Data ;Valor;;Valor\r\n"
        "05/01/2026;\u00a01,00\u202f; x ;2\r\n"
        ";;;\r\n"
        "\r\n"
        "06/01/2026;3,00;;4\r\n"
    ).encode()
    t = read_table(write(tmp_path, raw), "csv")
    assert t.headers == ("Data", "Valor", "Coluna 3", "Valor (2)")
    assert t.rows == (("05/01/2026", "1,00", "x", "2"), ("06/01/2026", "3,00", "", "4"))
    assert t.source_rows == (2, 5)


def test_xls_is_rejected_with_save_as_xlsx_hint():
    with pytest.raises(ImportFileError, match=r"Guarde o ficheiro como \.xlsx"):
        detect_kind("Extrato.XLS")
    assert detect_kind("extrato.CSV") == "csv"
    assert detect_kind("extrato.xlsx") == "xlsx"
    assert detect_kind("extrato.xlsm") == "xlsx"
    with pytest.raises(ImportFileError, match="não suportado"):
        detect_kind("extrato.pdf")


def test_row_limit_and_byte_limit_and_zip_size_limit(tmp_path):
    raw = b"Data;Valor\n01/01/2026;1\n02/01/2026;2\n03/01/2026;3\n"
    path = write(tmp_path, raw)
    assert len(read_table(path, "csv", limits=UploadLimits(max_rows=3)).rows) == 3
    with pytest.raises(ImportFileError, match="mais de 2 linhas"):
        read_table(path, "csv", limits=UploadLimits(max_rows=2))
    with pytest.raises(ImportFileError, match="demasiado grande"):
        read_table(path, "csv", limits=UploadLimits(max_bytes=len(raw) - 1))

    book = write_xlsx(tmp_path, {"Folha": [["Data", "Valor"], [1, 2], [3, 4], [5, 6]]})
    with pytest.raises(ImportFileError, match="mais de 2 linhas"):
        read_table(book, "xlsx", limits=UploadLimits(max_rows=2))

    bomb = write(tmp_path, large_member_zip(2_000_001), "grande.xlsx")
    with pytest.raises(ImportFileError, match="descomprimido"):
        read_table(bomb, "xlsx", limits=UploadLimits(max_uncompressed_bytes=2_000_000))


def test_corrupt_xlsx_is_refused(tmp_path):
    with pytest.raises(ImportFileError, match="Excel"):
        read_table(write(tmp_path, b"not a zip", "extrato.xlsx"), "xlsx")


def test_xlsx_cells_keep_number_and_date_types(tmp_path):
    book = write_xlsx(
        tmp_path,
        {
            "Movimentos": [
                ["Data", "Descrição", "Montante"],
                [datetime(2026, 1, 5), "  Continente ", 12.5],
                [date(2026, 1, 6), "Renda", -700],
                [None, None, None],
            ],
            "Outra": [["Banco", "Valor"], ["X", "1,00"]],
        },
    )
    t = read_table(book, "xlsx")
    assert isinstance(t, RawTable) and t.kind == "xlsx"
    assert t.sheets == ("Movimentos", "Outra")
    assert t.headers == ("Data", "Descrição", "Montante")
    assert t.rows == (
        (date(2026, 1, 5), "Continente", Decimal("12.5")),
        (date(2026, 1, 6), "Renda", Decimal(-700)),
    )
    assert type(t.rows[0][0]) is date
    assert t.source_rows == (2, 3)
    other = read_table(book, "xlsx", sheet="Outra")
    assert other.rows == (("X", "1,00"),)
    with pytest.raises(ImportFileError, match="Inexistente"):
        read_table(book, "xlsx", sheet="Inexistente")


def rewrite_member(path: Path, member: str, edit: Callable[[str], str]) -> Path:
    with zipfile.ZipFile(path) as source:
        contents = {info: source.read(info) for info in source.infolist()}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
        for info, data in contents.items():
            if info.filename == member:
                data = edit(data.decode()).encode()
            target.writestr(info, data)
    return path


def set_dimension(path: Path, ref: str) -> Path:
    def edit(xml: str) -> str:
        edited = re.sub(r'<dimension ref="[^"]*"\s*/>', f'<dimension ref="{ref}"/>', xml)
        assert edited != xml
        return edited

    return rewrite_member(path, "xl/worksheets/sheet1.xml", edit)


MOVEMENTS = [["Data", "Valor"], ["05/01/2026", "1,00"], ["06/01/2026", "2,00"]]


def test_stale_dimension_does_not_drop_rows(tmp_path):
    book = set_dimension(write_xlsx(tmp_path, {"Folha": MOVEMENTS}), "A1")
    t = read_table(book, "xlsx")
    assert t.rows == (("05/01/2026", "1,00"), ("06/01/2026", "2,00"))


def test_huge_dimension_does_not_pad_rows_or_columns(tmp_path):
    book = set_dimension(write_xlsx(tmp_path, {"Folha": MOVEMENTS}), "A1:XFD1048576")
    t = read_table(book, "xlsx", limits=UploadLimits(max_rows=5))
    assert t.headers == ("Data", "Valor")
    assert t.rows == (("05/01/2026", "1,00"), ("06/01/2026", "2,00"))


def test_blank_rows_count_towards_the_scan_limit(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Data", "Valor"])
    ws.cell(row=2, column=1, value="05/01/2026")
    ws.cell(row=1_010, column=1, value="06/01/2026")
    path = tmp_path / "vazias.xlsx"
    wb.save(path)
    assert len(read_table(path, "xlsx", limits=UploadLimits(max_rows=10)).rows) == 2
    with pytest.raises(ImportFileError, match="linhas vazias"):
        read_table(path, "xlsx", limits=UploadLimits(max_rows=5))


def test_trailing_empty_columns_are_trimmed_and_wide_rows_refused(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Data", "Valor"])
    ws.append(["05/01/2026", "1,00"])
    ws.cell(row=2, column=16_384).font = Font(bold=True)  # styled, empty cell in column XFD
    path = tmp_path / "larga.xlsx"
    wb.save(path)
    t = read_table(path, "xlsx")
    assert t.headers == ("Data", "Valor")
    assert t.rows == (("05/01/2026", "1,00"),)
    ws.cell(row=2, column=201, value="x")
    wb.save(path)
    with pytest.raises(ImportFileError, match="mais de 200 colunas"):
        read_table(path, "xlsx")


def test_malformed_sheet_xml_is_refused(tmp_path):
    book = rewrite_member(
        write_xlsx(tmp_path, {"Folha": MOVEMENTS}),
        "xl/worksheets/sheet1.xml",
        lambda xml: xml.replace("</sheetData>", "<row><c r=", 1),
    )
    with pytest.raises(ImportFileError, match="danificada"):
        read_table(book, "xlsx")


def test_chartsheet_is_not_offered_or_read(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.title = "Dados"
    for row in MOVEMENTS:
        wb.active.append(row)
    chart = BarChart()
    chart.add_data(Reference(wb.active, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    wb.create_chartsheet("Gráfico").add_chart(chart)
    path = tmp_path / "grafico.xlsx"
    wb.save(path)
    t = read_table(path, "xlsx")
    assert t.sheets == ("Dados",) and len(t.rows) == 2
    with pytest.raises(ImportFileError, match="não é uma folha de cálculo"):
        read_table(path, "xlsx", sheet="Gráfico")
