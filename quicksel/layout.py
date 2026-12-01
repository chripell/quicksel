"""Pure layout geometry for the right-pane category thumbnail grid."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

MAX_ROWS_PER_COLUMN = 5


@dataclass(frozen=True)
class GridPlacement:
    """Grid dimensions, column-major cell positions, and density tier."""

    rows: int
    cols: int
    positions: list[tuple[int, int]]
    density: Literal["normal", "compact", "dense"]


def compute_category_grid(
    count: int, max_rows: int = MAX_ROWS_PER_COLUMN
) -> GridPlacement:
    """Compute column-major grid coordinates with at most *max_rows* rows per column."""
    if count < 0:
        raise ValueError(f"count must be non-negative, got {count}")
    if max_rows < 1:
        raise ValueError(f"max_rows must be >= 1, got {max_rows}")

    if count == 0:
        return GridPlacement(rows=0, cols=0, positions=[], density="normal")

    rows = min(count, max_rows)
    cols = math.ceil(count / max_rows)
    positions = [(i // max_rows, i % max_rows) for i in range(count)]

    if cols <= 2:
        density: Literal["normal", "compact", "dense"] = "normal"
    elif cols <= 4:
        density = "compact"
    else:
        density = "dense"

    return GridPlacement(rows=rows, cols=cols, positions=positions, density=density)
