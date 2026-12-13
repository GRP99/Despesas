"""Read CSV and Excel statements into raw text, number and date cells. No database here."""

from __future__ import annotations

import csv
import io
import warnings
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

import openpyxl

from despesas.migration.workbook_reader import WorkbookError, check_archive_size

Cell = str | Decimal | date

_DELIMITERS = ",;\t|"
_FALLBACK_DELIMITER = ";"
_SNIFF_CHARS = 64_000
_PREAMBLE_KEPT = 20
_BLANK_ROW_ALLOWANCE = 1_000
_MAX_COLUMNS = 200


@dataclass(frozen=True)
class UploadLimits:
    max_bytes: int = 10_000_000
    max_rows: int = 20_000
    max_uncompressed_bytes: int = 100_000_000


@dataclass(frozen=True)
class RawTable:
    headers: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]
    sheets: tuple[str, ...] = ()
    kind: str = "csv"
    preamble: tuple[tuple[str, ...], ...] = ()
    """Non-blank lines above the header, shown in the mapping step."""
    source_rows: tuple[int, ...] = ()
    """1-based line (CSV) or row (Excel) in the file where each of `rows` starts."""


class ImportFileError(Exception):
    """The statement cannot be read. The message is Portuguese and shown to the user."""


def detect_kind(name: str) -> Literal["csv", "xlsx"]:
    suffix = Path(name).suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix in (".xlsx", ".xlsm"):
        return "xlsx"
    if suffix == ".xls":
        raise ImportFileError(
            "O formato .xls não é suportado. Guarde o ficheiro como .xlsx no Excel e tente de novo."
        )
    raise ImportFileError("Tipo de ficheiro não suportado. Use um ficheiro .csv ou .xlsx.")


def read_table(
    path: Path,
    kind: str,
    *,
    sheet: str | None = None,
    encoding: str = "utf-8-sig",
    header_row: int = 1,
    limits: UploadLimits = UploadLimits(),
) -> RawTable:
    """Read the table whose header is on `header_row` (1-based). Rows above it become preamble."""
    if header_row < 1:
        raise ImportFileError("A linha de cabeçalho tem de ser 1 ou superior.")
    data = _read_bytes(path, limits)
    if kind == "csv":
        records = _csv_records(_decode(data, encoding), header_row)
        return _build(records, header_row, limits, kind="csv")
    if kind == "xlsx":
        return _read_xlsx(data, sheet, header_row, limits)
    raise ValueError(f"Unknown kind: {kind!r}")


def _read_bytes(path: Path, limits: UploadLimits) -> bytes:
    try:
        if path.stat().st_size > limits.max_bytes:
            raise ImportFileError(
                f"O ficheiro é demasiado grande. Limite: {limits.max_bytes // 1_000_000} MB."
            )
        return path.read_bytes()
    except OSError as exc:
        raise ImportFileError(f"Não foi possível ler {path.name}.") from exc


def _decode(data: bytes, encoding: str) -> str:
    try:
        return data.decode(encoding)
    except LookupError as exc:
        raise ImportFileError(f"Codificação desconhecida: {encoding}.") from exc
    except UnicodeDecodeError as exc:
        raise ImportFileError(
            f"O ficheiro não está na codificação {encoding}."
            " Escolha outra codificação, por exemplo Windows-1252."
        ) from exc


def _csv_records(text: str, header_row: int) -> Iterator[tuple[int, list[Cell]]]:
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(text, header_row))
    start = 1
    try:
        for record in reader:
            yield start, list(record)
            start = reader.line_num + 1
    except csv.Error as exc:
        raise ImportFileError(f"O ficheiro CSV é inválido perto da linha {start}.") from exc


def _delimiter(text: str, header_row: int) -> str:
    # Preamble lines above the header often have other column counts, so sniff from the header on.
    lines = text.splitlines(keepends=True)
    sample = "".join(lines[header_row - 1 :])[:_SNIFF_CHARS]
    try:
        return csv.Sniffer().sniff(sample, delimiters=_DELIMITERS).delimiter
    except csv.Error:
        return _FALLBACK_DELIMITER


def _read_xlsx(data: bytes, sheet: str | None, header_row: int, limits: UploadLimits) -> RawTable:
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise ImportFileError("O ficheiro não é um livro Excel válido ou está danificado.")
    try:
        check_archive_size(data, limits.max_uncompressed_bytes)
    except WorkbookError as exc:
        raise ImportFileError(str(exc)) from exc
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # any parser failure means an unreadable file
        raise ImportFileError("O ficheiro não é um livro Excel válido ou está danificado.") from exc
    name = sheet or ""
    try:
        worksheets = {ws.title: ws for ws in wb.worksheets}
        sheets = tuple(worksheets)
        if not sheets:
            raise ImportFileError("O livro não tem folhas de cálculo.")
        name = sheets[0] if sheet is None else sheet
        if name not in worksheets:
            if name in wb.sheetnames:
                raise ImportFileError(f"A folha {name} não é uma folha de cálculo. Escolha outra.")
            raise ImportFileError(f"A folha {name} não existe no livro.")
        ws = worksheets[name]
        # Stale or huge <dimension> elements cut rows short or pad them, so ignore them.
        ws.reset_dimensions()
        records = (
            (number, [_excel_cell(v) for v in _trim_columns(row, number)])
            for number, row in enumerate(ws.iter_rows(values_only=True), 1)
        )
        table = _build(records, header_row, limits, kind="xlsx")
    except ImportFileError:
        raise
    except Exception as exc:  # worksheet XML is parsed lazily while iterating
        raise ImportFileError(f"A folha {name} está danificada e não pode ser lida.") from exc
    finally:
        wb.close()
    return RawTable(
        headers=table.headers,
        rows=table.rows,
        sheets=sheets,
        kind="xlsx",
        preamble=table.preamble,
        source_rows=table.source_rows,
    )


def _trim_columns(row: tuple[object, ...], number: int) -> tuple[object, ...]:
    """Drop trailing empty cells. Refuse rows with values past the column limit."""
    if len(row) > _MAX_COLUMNS:
        tail = row[_MAX_COLUMNS:]
        if tail.count(None) + tail.count("") != len(tail):
            raise ImportFileError(
                f"A linha {number} tem mais de {_MAX_COLUMNS} colunas preenchidas."
            )
        row = row[:_MAX_COLUMNS]
    end = len(row)
    while end and row[end - 1] in (None, ""):
        end -= 1
    return row[:end]


def _excel_cell(value: object) -> Cell:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int | float):
        return Decimal(str(value))
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return str(value).strip()


def _build(
    records: Iterable[tuple[int, list[Cell]]], header_row: int, limits: UploadLimits, *, kind: str
) -> RawTable:
    preamble: list[tuple[str, ...]] = []
    header: list[Cell] | None = None
    rows: list[tuple[Cell, ...]] = []
    sources: list[int] = []
    max_scanned = header_row + limits.max_rows + _BLANK_ROW_ALLOWANCE
    for position, (source, cells) in enumerate(records, 1):
        if position > max_scanned:
            raise ImportFileError(
                f"O ficheiro tem mais de {max_scanned} linhas, contando as linhas vazias."
            )
        cells = [_strip(cell) for cell in cells]
        if position < header_row:
            if not _blank(cells) and len(preamble) < _PREAMBLE_KEPT:
                preamble.append(tuple(cell_text(cell) for cell in cells))
        elif position == header_row:
            header = cells
        elif not _blank(cells):
            if len(rows) == limits.max_rows:
                raise ImportFileError(f"O ficheiro tem mais de {limits.max_rows} linhas de dados.")
            rows.append(tuple(cells))
            sources.append(source)
    if header is None or _blank(header):
        raise ImportFileError(f"A linha de cabeçalho {header_row} está vazia ou não existe.")
    width = max([len(header), *(len(row) for row in rows)])
    return RawTable(
        headers=_unique_headers([cell_text(cell) for cell in header], width),
        rows=tuple(row + ("",) * (width - len(row)) for row in rows),
        kind=kind,
        preamble=tuple(preamble),
        source_rows=tuple(sources),
    )


def _strip(cell: Cell) -> Cell:
    return cell.strip() if isinstance(cell, str) else cell


def _blank(cells: list[Cell]) -> bool:
    return all(cell == "" for cell in cells)


def cell_text(cell: Cell) -> str:
    """Display text of a cell. Dates become ISO text."""
    return cell.isoformat() if isinstance(cell, date) else str(cell)


def _unique_headers(names: list[str], width: int) -> tuple[str, ...]:
    names = names + [""] * (width - len(names))
    used: set[str] = set()
    result: list[str] = []
    for column, name in enumerate(names, 1):
        base = name or f"Coluna {column}"
        candidate, copy = base, 2
        while candidate in used:
            candidate, copy = f"{base} ({copy})", copy + 1
        used.add(candidate)
        result.append(candidate)
    return tuple(result)
