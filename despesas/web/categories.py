"""Gerir categorias: groups and categories of one year, with a review step before saving."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from despesas.domain.layout import CategoryLayout, GroupLayout, Section, YearLayout
from despesas.domain.names import clean_name, name_key
from despesas.services.category_config import (
    CategoryConfigService,
    DeleteOutcome,
    DuplicateNameError,
    UnknownGroupError,
)
from despesas.services.container import Services
from despesas.web.app import remember_tab
from despesas.web.movement_input import MAX_ID, parse_id

MAX_ORDER = 1_000_000
SECTION_LABELS: dict[str, str] = {"expenses": "Despesas", "income": "Rendimentos"}
SECTION_ORDER = {"expenses": 0, "income": 1}
FIELDS = ("nome", "grupo", "ordem", "ativa", "seccao")

bp = Blueprint("categories", __name__)


@dataclass(frozen=True)
class CategoryChange:
    category_id: int | None
    name: str
    group_id: int
    sort_order: int
    active: bool


@dataclass(frozen=True)
class GroupChange:
    group_id: int | None
    label: str
    section: Section
    sort_order: int


@dataclass(frozen=True)
class FormState:
    target: str
    target_id: int | None
    values: Mapping[str, str]
    errors: Mapping[str, str]


def _services() -> Services:
    return current_app.extensions["services"]


def _config() -> CategoryConfigService:
    return _services().categories


def _manage_url(year: int) -> str:
    return url_for("categories.manage", year=year)


def ordered_groups(layout: YearLayout) -> list[GroupLayout]:
    """Expense groups first, then income groups, each by their order in the year."""
    return sorted(
        layout.groups, key=lambda g: (SECTION_ORDER[g.section], g.sort_order, g.group_id)
    )


def _find_category(
    layout: YearLayout, category_id: int | None
) -> tuple[GroupLayout, CategoryLayout]:
    for group in layout.groups:
        for item in group.categories:
            if item.category_id == category_id:
                return group, item
    abort(404)


def _find_group(layout: YearLayout, group_id: int | None) -> GroupLayout:
    for group in layout.groups:
        if group.group_id == group_id:
            return group
    abort(404)


def _target_id(text: str) -> int | None:
    """Empty means a new entity. Anything else must be a known id, checked by the caller."""
    if not text:
        return None
    value = parse_id(text, MAX_ID)
    if value is None:
        abort(404)
    return value


def _query_id(name: str) -> int | None:
    text = request.args.get(name)
    if text is None:
        return None
    value = parse_id(text, MAX_ID)
    if value is None:
        abort(404)
    return value


def _next_order(items) -> int:
    return max((item.sort_order for item in items), default=0) + 1


def _name(values: Mapping[str, str], errors: dict[str, str]) -> str:
    name = clean_name(values.get("nome", ""))
    if not name:
        errors["nome"] = "Indique um nome"
    return name


def _order(values: Mapping[str, str], errors: dict[str, str]) -> int:
    order = parse_id(values.get("ordem", "").strip(), MAX_ORDER)
    if order is None:
        errors["ordem"] = "Indique a ordem como número inteiro positivo"
        return 0
    return order


def validate_category(
    layout: YearLayout, category_id: int | None, values: Mapping[str, str]
) -> tuple[CategoryChange | None, dict[str, str]]:
    errors: dict[str, str] = {}
    name = _name(values, errors)
    if name:
        key = name_key(name)
        taken = any(
            name_key(item.name) == key and item.category_id != category_id
            for group in layout.groups
            for item in group.categories
        )
        if taken:
            errors["nome"] = f"Já existe uma categoria com este nome em {layout.year}"
    group_id = parse_id(values.get("grupo", ""), MAX_ID)
    if group_id not in {group.group_id for group in layout.groups}:
        errors["grupo"] = f"Escolha um grupo de {layout.year}"
    order = _order(values, errors)
    if errors:
        return None, errors
    change = CategoryChange(category_id, name, group_id, order, values.get("ativa") == "1")
    return change, errors


def validate_group(
    layout: YearLayout, group_id: int | None, values: Mapping[str, str]
) -> tuple[GroupChange | None, dict[str, str]]:
    errors: dict[str, str] = {}
    label = _name(values, errors)
    if label:
        key = name_key(label)
        if any(name_key(g.label) == key and g.group_id != group_id for g in layout.groups):
            errors["nome"] = f"Já existe um grupo com este nome em {layout.year}"
    if group_id is None:
        section = values.get("seccao", "")
        if section not in SECTION_LABELS:
            errors["seccao"] = "Escolha Despesas ou Rendimentos"
    else:
        section = _find_group(layout, group_id).section
    order = _order(values, errors)
    if errors:
        return None, errors
    return GroupChange(group_id, label, section, order), errors


def _category_values(group: GroupLayout, item: CategoryLayout) -> dict[str, str]:
    return {
        "nome": item.name,
        "grupo": str(group.group_id),
        "ordem": str(item.sort_order),
        "ativa": "1" if item.active else "",
    }


def _group_values(group: GroupLayout) -> dict[str, str]:
    return {"nome": group.label, "ordem": str(group.sort_order), "seccao": group.section}


def _form_from_query(layout: YearLayout) -> FormState | None:
    category_id = _query_id("categoria")
    if category_id is not None:
        group, item = _find_category(layout, category_id)
        return FormState("categoria", category_id, _category_values(group, item), {})
    group_id = _query_id("grupo")
    if group_id is not None:
        return FormState("grupo", group_id, _group_values(_find_group(layout, group_id)), {})
    if request.args.get("nova") == "1":
        first = next(iter(ordered_groups(layout)), None)
        values = {
            "nome": "",
            "grupo": "" if first is None else str(first.group_id),
            "ordem": str(_next_order(c for g in layout.groups for c in g.categories)),
            "ativa": "1",
        }
        return FormState("categoria", None, values, {})
    if request.args.get("novo_grupo") == "1":
        values = {"nome": "", "seccao": "expenses", "ordem": str(_next_order(layout.groups))}
        return FormState("grupo", None, values, {})
    return None


def _render_manage(
    year: int, layout: YearLayout, form: FormState | None, *, source: int | None = None
):
    return render_template(
        "categories/manage.html",
        groups=ordered_groups(layout),
        form=form,
        sections=SECTION_LABELS,
        manage_url=_manage_url(year),
        configured=source == year,
        inherited_from=source,
    )


@bp.get("/ano/<year:year>/categorias/gerir")
def manage(year: int):
    """An unconfigured year shows the layout it would inherit, read-only. Writes nothing."""
    remember_tab("categorias")
    config = _config()
    source = config.source_year(year)
    if source != year:
        return _render_manage(year, config.preview_layout(year), None, source=source)
    layout = config.layout(year)
    return _render_manage(year, layout, _form_from_query(layout), source=year)


@bp.post("/ano/<year:year>/categorias/configurar")
def configure(year: int):
    remember_tab("categorias")
    _config().ensure_year(year)
    return redirect(_manage_url(year))


def _state(active: bool) -> str:
    return "Ativa" if active else "Arquivada"


def _review_rows(
    layout: YearLayout, change: CategoryChange | GroupChange
) -> list[tuple[str, str, str]]:
    """Field, value before and value after. A new entity has empty before values."""
    labels = {group.group_id: group.label for group in layout.groups}
    if isinstance(change, CategoryChange):
        group, item = (
            (None, None)
            if change.category_id is None
            else _find_category(layout, change.category_id)
        )
        return [
            ("Nome", item.name if item else "", change.name),
            ("Grupo", group.label if group else "", labels[change.group_id]),
            ("Ordem", str(item.sort_order) if item else "", str(change.sort_order)),
            ("Estado", _state(item.active) if item else "", _state(change.active)),
        ]
    group = None if change.group_id is None else _find_group(layout, change.group_id)
    return [
        ("Nome", group.label if group else "", change.label),
        ("Secção", SECTION_LABELS[group.section] if group else "", SECTION_LABELS[change.section]),
        ("Ordem", str(group.sort_order) if group else "", str(change.sort_order)),
    ]


def _save(year: int, change: CategoryChange | GroupChange) -> str:
    config = _config()
    if isinstance(change, CategoryChange):
        if change.category_id is None:
            with _services().db.transaction():
                category_id = config.add_category(year, change.name, change.group_id)
                config.update_category(
                    year, category_id, sort_order=change.sort_order, active=change.active
                )
            return "Categoria criada"
        config.update_category(
            year,
            change.category_id,
            name=change.name,
            group_id=change.group_id,
            sort_order=change.sort_order,
            active=change.active,
        )
        return "Categoria guardada"
    if change.group_id is None:
        with _services().db.transaction():
            group_id = config.add_group(year, change.label, change.section)
            config.update_group(year, group_id, sort_order=change.sort_order)
        return "Grupo criado"
    config.update_group(year, change.group_id, label=change.label, sort_order=change.sort_order)
    return "Grupo guardado"


@bp.post("/ano/<year:year>/categorias/gerir")
def submit(year: int):
    remember_tab("categorias")
    config = _config()
    action = request.form.get("acao", "")
    if action not in ("revisar", "confirmar", "corrigir"):
        abort(400)
    if action == "confirmar":
        config.ensure_year(year)
    layout = config.layout(year) if action == "confirmar" else config.preview_layout(year)
    target = request.form.get("alvo", "")
    target_id = _target_id(request.form.get("id", ""))
    if target == "categoria":
        if target_id is not None:
            _find_category(layout, target_id)
        validate = validate_category
    elif target == "grupo":
        if target_id is not None:
            _find_group(layout, target_id)
        validate = validate_group
    else:
        abort(404)

    values = {field: request.form.get(field, "") for field in FIELDS}
    change, errors = validate(layout, target_id, values)
    if change is not None and action == "revisar":
        return render_template(
            "categories/review.html",
            target=target,
            target_id=target_id,
            values=values,
            rows=_review_rows(layout, change),
            manage_url=_manage_url(year),
        )
    if change is not None and action == "confirmar":
        try:
            flash(_save(year, change))
            return redirect(_manage_url(year))
        except DuplicateNameError:
            errors = {"nome": f"Já existe uma categoria com este nome em {year}"}
        except UnknownGroupError:
            errors = {"grupo": f"Escolha um grupo de {year}"}
    if action == "corrigir":
        errors = {}
    form = FormState(target, target_id, values, errors)
    return _render_manage(year, layout, form, source=config.source_year(year))


@bp.route(
    f"/ano/<year:year>/categorias/<int(max={MAX_ID}):category_id>/apagar",
    methods=["GET", "POST"],
)
def delete(year: int, category_id: int):
    remember_tab("categorias")
    config = _config()
    group, item = _find_category(config.layout(year), category_id)
    if request.method == "POST":
        outcome = config.delete_if_unused(year, category_id)
        if outcome is DeleteOutcome.DELETED:
            flash("Categoria apagada")
        else:
            flash(f"Categoria arquivada: tem movimentos em {year}")
        return redirect(_manage_url(year))
    return render_template(
        "categories/confirm_delete.html",
        group=group,
        category=item,
        manage_url=_manage_url(year),
    )
