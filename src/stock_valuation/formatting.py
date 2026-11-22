"""Number formatting and plain-text tables shared by the CLI and the report."""

from __future__ import annotations

import math
from collections.abc import Sequence

MISSING = "n/a"


def millions(value: float | None, decimals: int = 1) -> str:
    """Format a raw amount in millions, with parentheses for negatives."""
    if value is None or math.isnan(value):
        return MISSING
    scaled = value / 1e6
    text = f"{abs(scaled):,.{decimals}f}"
    return f"({text})" if scaled < 0 and float(text.replace(",", "")) != 0 else text


def percent(value: float | None, decimals: int = 1) -> str:
    if value is None or math.isnan(value):
        return MISSING
    return f"{value * 100:.{decimals}f}%"


def multiple(value: float | None, decimals: int = 1) -> str:
    if value is None or math.isnan(value):
        return MISSING
    return f"{value:.{decimals}f}x"


def per_share(value: float | None) -> str:
    if value is None or math.isnan(value):
        return MISSING
    return f"{value:,.2f}"


def number(value: float | None, decimals: int = 2) -> str:
    if value is None or math.isnan(value):
        return MISSING
    return f"{value:,.{decimals}f}"


def text_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    left_aligned: frozenset[int] = frozenset({0}),
) -> str:
    """Render a fixed-width table. Columns are right aligned unless listed in ``left_aligned``."""
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def line(cells: Sequence[str]) -> str:
        parts = [
            cell.ljust(widths[index]) if index in left_aligned else cell.rjust(widths[index])
            for index, cell in enumerate(cells)
        ]
        return "  ".join(parts).rstrip()

    rule = "  ".join("-" * width for width in widths)
    return "\n".join([line(headers), rule, *(line(row) for row in rows)])
