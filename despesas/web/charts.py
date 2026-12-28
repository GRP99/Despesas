"""SVG geometry for the Categorias pies. Pure: no Flask."""

from __future__ import annotations

import math
from dataclasses import dataclass

from despesas.domain.pies import Pie, Slice

RADIUS = 100
VIEW_BOX = f"{-RADIUS} {-RADIUS} {2 * RADIUS} {2 * RADIUS}"
PALETTE_SIZE = 8


@dataclass(frozen=True)
class Wedge:
    slice: Slice
    path: str
    css_class: str


def _point(fraction: float) -> str:
    """The point on the circle at `fraction` of a turn, clockwise from 12 o'clock."""
    angle = 2 * math.pi * fraction
    x = round(RADIUS * math.sin(angle), 2) + 0.0
    y = round(-RADIUS * math.cos(angle), 2) + 0.0
    return f"{x:.2f} {y:.2f}"


def _path(start: float, end: float, large: bool, whole: bool) -> str:
    arc = f"A {RADIUS} {RADIUS} 0 {int(large)} 1"
    if whole:
        top, bottom = _point(0), _point(0.5)
        return f"M {top} {arc} {bottom} {arc} {top} Z"
    return f"M 0.00 0.00 L {_point(start)} {arc} {_point(end)} Z"


def wedges(pie: Pie) -> tuple[Wedge, ...]:
    result = []
    done = 0
    for index, piece in enumerate(pie.slices):
        start = done / pie.total
        done += piece.cents
        end = done / pie.total
        large = piece.cents * 2 > pie.total
        # A dominant slice whose rounded end points meet would vanish as a zero-area arc.
        whole = len(pie.slices) == 1 or (large and _point(start) == _point(end))
        result.append(Wedge(piece, _path(start, end, large, whole), f"slice-{index % PALETTE_SIZE}"))
    return tuple(result)
