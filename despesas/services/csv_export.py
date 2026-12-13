"""CSV export of movements, safe to open in a spreadsheet."""

from __future__ import annotations

import codecs
import csv
import io
from collections.abc import Iterable, Iterator

from despesas.domain.money import format_pt_date
from despesas.domain.movement_types import LABELS_PT
from despesas.storage.movements import StoredMovement

HEADER = ("Data", "Descrição", "Valor", "Tipo", "Categoria")
UNCATEGORIZED = "Sem categoria"
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def neutralize(cell: str) -> str:
    """Prefix a quote so a spreadsheet never reads the cell as a formula."""
    return "'" + cell if cell.startswith(_FORMULA_STARTS) else cell


def _amount(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    euros, remainder = divmod(abs(cents), 100)
    return f"{sign}{euros},{remainder:02d}"


def _cells(row: StoredMovement) -> tuple[str, ...]:
    return (
        format_pt_date(row.date),
        neutralize(row.description),
        _amount(row.cents),
        neutralize(LABELS_PT[row.type]),
        neutralize(row.category_name or UNCATEGORIZED),
    )


def rows_to_csv(rows: Iterable[StoredMovement]) -> Iterator[bytes]:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")

    def chunk(cells: Iterable[str]) -> bytes:
        writer.writerow(cells)
        data = buffer.getvalue().encode("utf-8")
        buffer.seek(0)
        buffer.truncate(0)
        return data

    yield codecs.BOM_UTF8
    yield chunk(HEADER)
    for row in rows:
        yield chunk(_cells(row))
