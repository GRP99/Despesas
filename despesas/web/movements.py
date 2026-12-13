"""Movimentos: filtered list, entry form and deletion."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    redirect,
    render_template,
    request,
    url_for,
)

from despesas.domain.money import DateError, format_eur, format_pt_date, parse_pt_date
from despesas.domain.movement_types import LABELS_PT, MovementType
from despesas.services.container import Services
from despesas.services.csv_export import rows_to_csv
from despesas.services.movements import CategoryNotAvailable
from despesas.storage.movements import (
    MovementFilter,
    PageRequest,
    SortKey,
    SortSpec,
    StaleEditError,
    StoredMovement,
)
from despesas.web.app import remember_tab
from despesas.web.movement_input import MAX_ID, parse_id, parse_movement_input, parse_type

PAGE_SIZE = 50
MAX_PAGE = 1_000_000
FIELDS = ("date", "description", "amount", "type", "category")
FILTER_KEYS = ("mes", "de", "ate", "q", "tipo", "categoria", "todos")
QUERY_KEYS = (*FILTER_KEYS, "ordem", "dir")
MONTHS_PT = (
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
)
SORT_KEYS = {
    "data": SortKey.DATE,
    "descricao": SortKey.DESCRIPTION,
    "valor": SortKey.AMOUNT,
    "tipo": SortKey.TYPE,
}
ID_RULE = f"<int(max={MAX_ID}):movement_id>"

bp = Blueprint("movements", __name__)


def _services() -> Services:
    return current_app.extensions["services"]


def _optional_date(text: str) -> date | None:
    try:
        return parse_pt_date(text) if text.strip() else None
    except DateError:
        return None


def parse_list_query(args: Mapping[str, str], year: int) -> tuple[MovementFilter, SortSpec, int]:
    """Read the list filters, sort and page. Invalid values fall back to the defaults."""
    category = args.get("categoria", "")
    flt = MovementFilter(
        year=None if args.get("todos") == "1" else year,
        month=parse_id(args.get("mes", ""), 12),
        date_from=_optional_date(args.get("de", "")),
        date_to=_optional_date(args.get("ate", "")),
        text=args.get("q", "").strip() or None,
        type=parse_type(args.get("tipo", "")),
        category_id=parse_id(category),
        uncategorized_only=category == "sem",
    )
    key = SORT_KEYS.get(args.get("ordem", ""), SortKey.DATE)
    direction = args.get("dir", "")
    descending = direction == "desc" if direction in ("asc", "desc") else key == SortKey.DATE
    page = parse_id(args.get("pagina", ""), MAX_PAGE) or 1
    return flt, SortSpec(key, descending), page


def _list_url(year: int, **params) -> str:
    return url_for("movements.list_movements", year=year, **{k: v for k, v in params.items() if v})


@bp.get("/ano/<year:year>/movimentos")
def list_movements(year: int):
    remember_tab("movimentos")
    services = _services()
    services.categories.ensure_year(year)
    flt, sort, page = parse_list_query(request.args, year)
    result = services.movement_repo.search(flt, PageRequest(page, PAGE_SIZE), sort)
    pages = max(1, math.ceil(result.total_count / PAGE_SIZE))
    if page > pages:
        page = pages
        result = services.movement_repo.search(flt, PageRequest(page, PAGE_SIZE), sort)

    current = {key: request.args.get(key, "") for key in QUERY_KEYS}
    sort_name = next(name for name, key in SORT_KEYS.items() if key == sort.key)

    def page_url(number: int) -> str:
        return _list_url(year, **current, pagina=number if number > 1 else None)

    def sort_url(name: str) -> str:
        toggled = "asc" if sort.descending else "desc"
        direction = toggled if name == sort_name else None
        return _list_url(year, **{**current, "ordem": name, "dir": direction})

    return render_template(
        "movements/list.html",
        result=result,
        page=page,
        pages=pages,
        args=current,
        all_years=flt.year is None,
        filtered=any(current[key] for key in FILTER_KEYS),
        sort_name=sort_name,
        descending=sort.descending,
        page_url=page_url,
        sort_url=sort_url,
        search_url=lambda **params: _list_url(year, todos=1, **params),
        export_url=url_for(
            "movements.export_movements", year=year, **{k: v for k, v in current.items() if v}
        ),
        months=MONTHS_PT,
        types=LABELS_PT,
        groups=services.categories.layout(year).groups,
    )


@bp.get("/ano/<year:year>/movimentos.csv")
def export_movements(year: int):
    flt, sort, _ = parse_list_query(request.args, year)
    rows = _services().movement_repo.search(flt, None, sort).rows
    name = "todos" if flt.year is None else str(year)
    return Response(
        rows_to_csv(rows),
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="movimentos-{name}.csv"'},
    )


def _choice_year(text: str, fallback: int) -> int:
    try:
        return parse_pt_date(text).year
    except DateError:
        return fallback


def _category_groups(
    year: int, current: StoredMovement | None, selected: str
) -> list[tuple[str, list[tuple[str, str]]]]:
    """Entry categories of `year` by group, plus the archived current one and the selection.

    An unconfigured year previews the categories it would inherit, without writing.
    """
    categories = _services().categories
    source = categories.source_year(year)
    choices = [] if source is None else categories.available_for_entry(source)
    groups: dict[str, list[tuple[str, str]]] = {}
    for choice in choices:
        groups.setdefault(choice.group_label, []).append((str(choice.category_id), choice.name))
    values = {value for items in groups.values() for value, _ in items}
    kept = None if current is None or current.date.year != year else current.category_id
    if kept is not None and str(kept) not in values:
        label = f"{current.category_name} (arquivada)"
        groups.setdefault("Arquivadas", []).append((str(kept), label))
        values.add(str(kept))
    result = list(groups.items())
    if selected and selected not in values:
        result.insert(0, ("", [(selected, f"Categoria indisponível em {year}")]))
    return result


def _render_form(
    *,
    year: int,
    values: Mapping[str, str],
    errors: Mapping[str, str],
    movement: StoredMovement | None = None,
    version: str = "",
    stale: bool = False,
):
    choice_year = _choice_year(values["date"], year)
    return render_template(
        "movements/form.html",
        title="Editar movimento" if movement else "Novo movimento",
        year=year,
        values=values,
        errors=errors,
        movement=movement,
        version=version,
        stale=stale,
        types=LABELS_PT,
        category_groups=_category_groups(choice_year, movement, values["category"]),
    )


def _submitted() -> dict[str, str]:
    return {field: request.form.get(field, "") for field in FIELDS}


def _category_ok(when: date, category_id: int | None) -> bool:
    """Checks against the categories the date's year has or would inherit. Writes nothing."""
    if category_id is None:
        return True
    categories = _services().categories
    source = categories.source_year(when.year)
    return source is not None and categories.is_available(category_id, source)


@bp.route("/ano/<year:year>/movimentos/novo", methods=["GET", "POST"])
def new_movement(year: int):
    remember_tab("movimentos")
    if request.method == "GET":
        values = dict.fromkeys(FIELDS, "") | {"type": MovementType.DBC.value}
        return _render_form(year=year, values=values, errors={})

    values = _submitted()
    draft, errors = parse_movement_input(
        values, category_ok=lambda category_id, when: _category_ok(when, category_id)
    )
    if draft is not None:
        try:
            _services().movements.create(draft)
            return redirect(url_for("movements.list_movements", year=draft.date.year))
        except CategoryNotAvailable:
            errors = {"category": f"Escolha uma categoria de {draft.date.year} ou Sem categoria"}
    return _render_form(year=year, values=values, errors=errors)


def _movement_or_404(movement_id: int) -> StoredMovement:
    movement = _services().movement_repo.get(movement_id)
    if movement is None:
        abort(404)
    return movement


@bp.route(f"/movimentos/{ID_RULE}/editar", methods=["GET", "POST"])
def edit_movement(movement_id: int):
    remember_tab("movimentos")
    movement = _movement_or_404(movement_id)
    year = movement.date.year
    if request.method == "GET":
        values = {
            "date": format_pt_date(movement.date),
            "description": movement.description,
            "amount": format_eur(movement.cents).removesuffix(" €"),
            "type": movement.type.value,
            "category": "" if movement.category_id is None else str(movement.category_id),
        }
        return _render_form(
            year=year, values=values, errors={}, movement=movement, version=str(movement.version)
        )

    values = _submitted()
    version = request.form.get("version", "")

    def category_ok(category_id: int | None, when: date) -> bool:
        unchanged = category_id == movement.category_id and when.year == year
        return unchanged or _category_ok(when, category_id)

    draft, errors = parse_movement_input(values, category_ok=category_ok)
    stale = False
    if draft is not None:
        try:
            _services().movements.edit(movement_id, draft, parse_id(version) or 0)
            return redirect(url_for("movements.list_movements", year=draft.date.year))
        except StaleEditError:
            stale = True
        except CategoryNotAvailable:
            errors = {"category": f"Escolha uma categoria de {draft.date.year} ou Sem categoria"}
    return _render_form(
        year=year, values=values, errors=errors, movement=movement, version=version, stale=stale
    )


@bp.route(f"/movimentos/{ID_RULE}/apagar", methods=["GET", "POST"])
def delete_movement(movement_id: int):
    remember_tab("movimentos")
    movement = _movement_or_404(movement_id)
    stale = False
    if request.method == "POST":
        version = parse_id(request.form.get("version", "")) or 0
        try:
            _services().movement_repo.delete(movement_id, version)
            return redirect(url_for("movements.list_movements", year=movement.date.year))
        except StaleEditError:
            stale = True
    return render_template(
        "movements/confirm_delete.html",
        year=movement.date.year,
        movement=movement,
        types=LABELS_PT,
        stale=stale,
    )
