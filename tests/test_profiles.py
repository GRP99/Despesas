from __future__ import annotations

from dataclasses import replace

import pytest

from despesas.importing.mapping import ColumnMapping
from despesas.storage.profiles import ProfileRepository

MAPPING = ColumnMapping(
    header_row=4,
    date_column="Data",
    description_column="Descrição",
    amount_column=None,
    debit_column="Débito",
    credit_column="Crédito",
    decimal_separator=",",
    date_format="%d/%m/%Y",
    account="bank",
)


def test_profile_roundtrip_list_delete(db):
    repo = ProfileRepository(db)
    assert repo.list() == [] and repo.get("Banco") is None
    repo.save("  Banco ", MAPPING)
    assert repo.list() == ["Banco"]
    assert repo.get(" Banco ") == MAPPING
    changed = replace(MAPPING, header_row=1, decimal_separator=".", account="cr")
    repo.save("Banco", changed)
    assert repo.list() == ["Banco"] and repo.get("Banco") == changed
    repo.save("Cartão", MAPPING)
    assert repo.list() == ["Banco", "Cartão"]
    repo.delete("Banco")
    assert repo.list() == ["Cartão"] and repo.get("Banco") is None
    with pytest.raises(ValueError):
        repo.save("   ", MAPPING)
