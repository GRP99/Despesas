"""Per-year arrangement of category groups used by the category report."""

from dataclasses import dataclass
from typing import Literal

Section = Literal["expenses", "income"]


@dataclass(frozen=True)
class CategoryLayout:
    category_id: int
    name: str
    sort_order: int
    active: bool


@dataclass(frozen=True)
class GroupLayout:
    group_id: int
    label: str
    section: Section
    sort_order: int
    categories: tuple[CategoryLayout, ...]


@dataclass(frozen=True)
class YearLayout:
    year: int
    groups: tuple[GroupLayout, ...]
