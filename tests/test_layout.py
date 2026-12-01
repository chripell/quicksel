"""Tests for quicksel.layout."""

from __future__ import annotations

import math
import pytest

from quicksel.layout import MAX_ROWS_PER_COLUMN, compute_category_grid


def test_zero_categories() -> None:
    placement = compute_category_grid(0)
    assert placement.rows == 0
    assert placement.cols == 0
    assert placement.positions == []
    assert placement.density == "normal"


@pytest.mark.parametrize("count", list(range(1, 37)))
def test_grid_placement_1_to_36(count: int) -> None:
    placement = compute_category_grid(count)
    assert placement.rows == min(count, MAX_ROWS_PER_COLUMN)
    assert placement.rows <= 5
    assert placement.cols == math.ceil(count / MAX_ROWS_PER_COLUMN)
    assert len(placement.positions) == count
    assert len(set(placement.positions)) == count

    for idx, (col, row) in enumerate(placement.positions):
        assert 0 <= row < placement.rows
        assert 0 <= col < placement.cols
        assert col == idx // 5
        assert row == idx % 5


def test_density_tiers() -> None:
    assert compute_category_grid(1).density == "normal"
    assert compute_category_grid(5).density == "normal"   # 1 col
    assert compute_category_grid(10).density == "normal"  # 2 cols
    assert compute_category_grid(11).density == "compact" # 3 cols
    assert compute_category_grid(20).density == "compact" # 4 cols
    assert compute_category_grid(21).density == "dense"   # 5 cols
    assert compute_category_grid(36).density == "dense"   # 8 cols


def test_invalid_inputs() -> None:
    with pytest.raises(ValueError):
        compute_category_grid(-1)
    with pytest.raises(ValueError):
        compute_category_grid(3, max_rows=0)
