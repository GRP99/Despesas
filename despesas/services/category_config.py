"""Rules for year-specific categories and groups."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from despesas.domain.layout import CategoryLayout, GroupLayout, Section, YearLayout
from despesas.domain.names import clean_name
from despesas.storage.categories import CategoryRepository, CategoryVersion
from despesas.storage.database import Database
from despesas.storage.years import YearRepository


class DuplicateNameError(ValueError):
    """Another category of the same year already has this name."""


class UnknownGroupError(ValueError):
    """The group has no version in the year."""


class DeleteOutcome(StrEnum):
    DELETED = "deleted"
    ARCHIVED = "archived"


@dataclass(frozen=True)
class CategoryChoice:
    category_id: int
    name: str
    group_label: str


STARTER_GROUPS: tuple[tuple[str, Section, tuple[str, ...]], ...] = (
    ("Casa", "expenses", ("Renda / Prestação", "Supermercado", "Eletricidade", "Internet")),
    ("Carro", "expenses", ("Combustível", "Seguro automóvel", "Manutenção")),
    ("Educação", "expenses", ("Escola", "Livros e material")),
    ("Saúde", "expenses", ("Consultas", "Farmácia")),
    ("Lazer", "expenses", ("Comer fora", "Viagens")),
    ("Receitas", "income", ("Salários", "Outras receitas")),
)


def _required(text: str, what: str) -> str:
    cleaned = clean_name(text)
    if not cleaned:
        raise ValueError(f"{what} não pode ficar vazio.")
    return cleaned


class CategoryConfigService:
    def __init__(self, db: Database, years: YearRepository) -> None:
        self._db = db
        self._years = years
        self._repo = CategoryRepository(db)

    def ensure_year(self, year: int, *, template_year: int | None = None) -> None:
        with self._db.transaction():
            self._years.ensure(year)
            if self._repo.is_configured(year):
                return
            if template_year is not None:
                if not self._repo.is_configured(template_year):
                    raise ValueError(f"O ano {template_year} não tem categorias configuradas.")
                self._repo.copy_year(template_year, year)
                return
            source = self._repo.nearest_configured_before(year)
            if source is not None:
                self._repo.copy_year(source, year)
                return
            for label, section, names in STARTER_GROUPS:
                group_id = self.add_group(year, label, section)
                for name in names:
                    self.add_category(year, name, group_id)

    def clear_unused_years(self) -> None:
        self._repo.clear_unused_years()

    def source_year(self, year: int) -> int | None:
        """The year whose categories `ensure_year(year)` would keep or copy. Writes nothing."""
        if self._repo.is_configured(year):
            return year
        return self._repo.nearest_configured_before(year)

    def preview_layout(self, year: int) -> YearLayout:
        """The layout `ensure_year(year)` would give, without writing.

        With no source year it is the starter list with negative placeholder ids.
        """
        source = self.source_year(year)
        if source is not None:
            return YearLayout(year, self.layout(source).groups)
        groups = []
        category_count = 0
        for group_order, (label, section, names) in enumerate(STARTER_GROUPS, start=1):
            categories = []
            for name in names:
                category_count += 1
                categories.append(CategoryLayout(-category_count, name, category_count, True))
            groups.append(GroupLayout(-group_order, label, section, group_order, tuple(categories)))
        return YearLayout(year, tuple(groups))

    def layout(self, year: int) -> YearLayout:
        by_group: dict[int, list[CategoryLayout]] = {}
        for version in self._repo.categories(year):
            by_group.setdefault(version.group_id, []).append(
                CategoryLayout(
                    version.category_id, version.name, version.sort_order, version.active
                )
            )
        groups = tuple(
            GroupLayout(
                group.group_id,
                group.label,
                group.section,
                group.sort_order,
                tuple(by_group.get(group.group_id, ())),
            )
            for group in self._repo.groups(year)
        )
        return YearLayout(year, groups)

    def add_group(
        self, year: int, label: str, section: Section, *, group_id: int | None = None
    ) -> int:
        """`group_id` adds a version of an existing identity, e.g. to link years."""
        label = _required(label, "O nome do grupo")
        with self._db.transaction():
            return self._repo.add_group(
                year, label, section, self._repo.next_group_order(year), group_id=group_id
            )

    def update_group(
        self,
        year: int,
        group_id: int,
        *,
        label: str | None = None,
        sort_order: int | None = None,
    ) -> None:
        with self._db.transaction():
            group = self._repo.group(year, group_id)
            if group is None:
                raise UnknownGroupError(f"O grupo {group_id} não existe em {year}.")
            if label is not None:
                group = replace(group, label=_required(label, "O nome do grupo"))
            if sort_order is not None:
                group = replace(group, sort_order=sort_order)
            self._repo.save_group(group)

    def add_category(
        self, year: int, name: str, group_id: int, *, category_id: int | None = None
    ) -> int:
        """`category_id` adds a version of an existing identity, e.g. to link years."""
        name = _required(name, "O nome da categoria")
        with self._db.transaction():
            self._check_group(year, group_id)
            self._check_unique(year, name, None)
            return self._repo.add_category(
                year,
                name,
                group_id,
                self._repo.next_category_order(year),
                category_id=category_id,
            )

    def update_category(
        self,
        year: int,
        category_id: int,
        *,
        name: str | None = None,
        group_id: int | None = None,
        sort_order: int | None = None,
        active: bool | None = None,
    ) -> None:
        with self._db.transaction():
            version = self._category(year, category_id)
            if name is not None:
                name = _required(name, "O nome da categoria")
                self._check_unique(year, name, category_id)
                version = replace(version, name=name)
            if group_id is not None:
                self._check_group(year, group_id)
                version = replace(version, group_id=group_id)
            if sort_order is not None:
                version = replace(version, sort_order=sort_order)
            if active is not None:
                version = replace(version, active=active)
            self._repo.save_category(version)

    def delete_if_unused(self, year: int, category_id: int) -> DeleteOutcome:
        with self._db.transaction():
            version = self._category(year, category_id)
            if self._repo.is_used(year, category_id):
                self._repo.save_category(replace(version, active=False))
                return DeleteOutcome.ARCHIVED
            self._repo.delete_category(year, category_id)
            return DeleteOutcome.DELETED

    def available_for_entry(self, year: int) -> list[CategoryChoice]:
        return [
            CategoryChoice(category.category_id, category.name, group.label)
            for group in self.layout(year).groups
            for category in group.categories
            if category.active
        ]

    def is_available(self, category_id: int | None, year: int) -> bool:
        if category_id is None:
            return True
        version = self._repo.category(year, category_id)
        return version is not None and version.active

    def _category(self, year: int, category_id: int) -> CategoryVersion:
        version = self._repo.category(year, category_id)
        if version is None:
            raise ValueError(f"A categoria {category_id} não existe em {year}.")
        return version

    def _check_group(self, year: int, group_id: int) -> None:
        if self._repo.group(year, group_id) is None:
            raise UnknownGroupError(f"O grupo {group_id} não existe em {year}.")

    def _check_unique(self, year: int, name: str, category_id: int | None) -> None:
        existing = self._repo.category_id_by_name(year, name)
        if existing is not None and existing != category_id:
            raise DuplicateNameError(f"Já existe uma categoria «{name}» em {year}.")
