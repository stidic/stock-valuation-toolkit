"""Two-way sensitivity tables for the DCF value per share."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .dcf import (
    DcfInputs,
    exit_multiple_valuation,
    gordon_growth_valuation,
    with_terminal,
    with_wacc,
)
from .errors import AssumptionError

DEFAULT_WACC_STEP = 0.005
DEFAULT_GROWTH_STEP = 0.005
DEFAULT_MULTIPLE_STEP = 1.0
DEFAULT_STEPS_EACH_SIDE = 2


@dataclass(frozen=True)
class SensitivityTable:
    """Value per share for each (row, column) pair.

    Rows are WACC values. A cell is ``None`` when the model has no answer there
    (WACC at or below terminal growth).
    """

    title: str
    row_label: str
    column_label: str
    row_values: tuple[float, ...]
    column_values: tuple[float, ...]
    values: tuple[tuple[float | None, ...], ...]

    def cell(self, row_value: float, column_value: float) -> float | None:
        row = _index_of(self.row_values, row_value)
        column = _index_of(self.column_values, column_value)
        return self.values[row][column]


def _index_of(values: Sequence[float], target: float) -> int:
    for index, value in enumerate(values):
        if abs(value - target) < 1e-12:
            return index
    raise KeyError(target)


def centered_range(
    center: float, step: float, steps_each_side: int = DEFAULT_STEPS_EACH_SIDE
) -> tuple[float, ...]:
    """Evenly spaced values around ``center``, rounded to avoid float noise."""
    return tuple(
        round(center + step * offset, 10) for offset in range(-steps_each_side, steps_each_side + 1)
    )


def _grid(
    wacc_values: Sequence[float],
    column_values: Sequence[float],
    value_at: Callable[[float, float], float],
) -> tuple[tuple[float | None, ...], ...]:
    rows: list[tuple[float | None, ...]] = []
    for wacc in wacc_values:
        row: list[float | None] = []
        for column in column_values:
            try:
                row.append(value_at(wacc, column))
            except AssumptionError:
                row.append(None)
        rows.append(tuple(row))
    return tuple(rows)


def wacc_vs_terminal_growth(
    inputs: DcfInputs,
    wacc_values: Sequence[float] | None = None,
    growth_values: Sequence[float] | None = None,
) -> SensitivityTable:
    """Gordon growth value per share across WACC (rows) and terminal growth (columns)."""
    waccs = tuple(wacc_values or centered_range(inputs.wacc, DEFAULT_WACC_STEP))
    growths = tuple(growth_values or centered_range(inputs.terminal.growth, DEFAULT_GROWTH_STEP))

    def value_at(wacc: float, growth: float) -> float:
        case = with_terminal(with_wacc(inputs, wacc), growth=growth)
        return gordon_growth_valuation(case).value_per_share

    return SensitivityTable(
        title="Value per share, Gordon growth: WACC vs terminal growth",
        row_label="WACC",
        column_label="Terminal growth",
        row_values=waccs,
        column_values=growths,
        values=_grid(waccs, growths, value_at),
    )


def wacc_vs_exit_multiple(
    inputs: DcfInputs,
    wacc_values: Sequence[float] | None = None,
    multiple_values: Sequence[float] | None = None,
) -> SensitivityTable:
    """Exit multiple value per share across WACC (rows) and EV/EBITDA multiple (columns)."""
    waccs = tuple(wacc_values or centered_range(inputs.wacc, DEFAULT_WACC_STEP))
    multiples = tuple(
        multiple_values
        or (
            m for m in centered_range(inputs.terminal.exit_multiple, DEFAULT_MULTIPLE_STEP) if m > 0
        )
    )

    def value_at(wacc: float, multiple: float) -> float:
        case = with_terminal(with_wacc(inputs, wacc), exit_multiple=multiple)
        return exit_multiple_valuation(case).value_per_share

    return SensitivityTable(
        title="Value per share, exit multiple: WACC vs exit EV/EBITDA",
        row_label="WACC",
        column_label="Exit EV/EBITDA",
        row_values=waccs,
        column_values=multiples,
        values=_grid(waccs, multiples, value_at),
    )
