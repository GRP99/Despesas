from __future__ import annotations

from despesas.domain.pies import Pie, Slice
from despesas.web.charts import wedges


def pie_of(*cents: int) -> Pie:
    total = sum(cents)
    return Pie(
        tuple(Slice(i, f"s{i}", value, value * 1000 // total) for i, value in enumerate(cents)),
        total,
        (),
    )


def test_two_equal_slices_split_the_circle_in_halves():
    first, second = wedges(pie_of(5000, 5000))
    assert first.path == "M 0.00 0.00 L 0.00 -100.00 A 100 100 0 0 1 0.00 100.00 Z"
    assert second.path == "M 0.00 0.00 L 0.00 100.00 A 100 100 0 0 1 0.00 -100.00 Z"


def test_quarter_slice_ends_at_three_and_six_oclock():
    second = wedges(pie_of(2500, 2500, 5000))[1]
    assert second.path == "M 0.00 0.00 L 100.00 0.00 A 100 100 0 0 1 0.00 100.00 Z"


def test_slice_over_half_uses_the_large_arc():
    assert " A 100 100 0 1 1 " in wedges(pie_of(6000, 4000))[0].path


def test_wedges_single_slice_is_a_full_circle():
    (only,) = wedges(pie_of(9000))
    assert only.path == (
        "M 0.00 -100.00 A 100 100 0 1 1 0.00 100.00 A 100 100 0 1 1 0.00 -100.00 Z"
    )


def test_dominant_slice_with_matching_end_points_is_still_a_full_circle():
    dominant, sliver = wedges(pie_of(250_000, 1))
    assert dominant.path.startswith("M 0.00 -100.00 A 100 100 0 1 1 0.00 100.00 A ")
    assert sliver.slice.cents == 1


def test_palette_classes_cycle():
    assert [w.css_class for w in wedges(pie_of(*[100] * 9))][-2:] == ["slice-7", "slice-0"]
