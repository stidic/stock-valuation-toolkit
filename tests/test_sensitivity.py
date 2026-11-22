from __future__ import annotations

from dataclasses import replace

import pytest

from stock_valuation.dcf import TerminalAssumptions, run_dcf
from stock_valuation.sensitivity import (
    centered_range,
    wacc_vs_exit_multiple,
    wacc_vs_terminal_growth,
)

from .test_dcf import INPUTS


def test_centered_range() -> None:
    assert centered_range(0.10, 0.005) == (0.09, 0.095, 0.10, 0.105, 0.11)
    assert centered_range(8.0, 1.0, steps_each_side=1) == (7.0, 8.0, 9.0)


def test_default_grids_are_centered_on_the_base_case() -> None:
    base = run_dcf(INPUTS)

    growth = wacc_vs_terminal_growth(INPUTS)
    assert growth.row_values == (0.09, 0.095, 0.10, 0.105, 0.11)
    assert growth.column_values == (0.01, 0.015, 0.02, 0.025, 0.03)
    assert len(growth.values) == 5 and all(len(row) == 5 for row in growth.values)
    assert growth.cell(0.10, 0.02) == pytest.approx(base.gordon.value_per_share)
    assert growth.values[2][2] == pytest.approx(34.0181818)

    multiple = wacc_vs_exit_multiple(INPUTS)
    assert multiple.column_values == (6.0, 7.0, 8.0, 9.0, 10.0)
    assert multiple.cell(0.10, 8.0) == pytest.approx(base.exit.value_per_share)
    assert multiple.values[2][2] == pytest.approx(40.6363636)


def test_each_cell_matches_an_independent_model_run() -> None:
    growth = wacc_vs_terminal_growth(INPUTS, [0.08, 0.12], [0.0, 0.03])
    multiple = wacc_vs_exit_multiple(INPUTS, [0.08, 0.12], [5.0, 12.0])
    for wacc in (0.08, 0.12):
        for g in (0.0, 0.03):
            case = replace(INPUTS, wacc=wacc, terminal=TerminalAssumptions(g, 8.0))
            assert growth.cell(wacc, g) == pytest.approx(run_dcf(case).gordon.value_per_share)
        for m in (5.0, 12.0):
            case = replace(INPUTS, wacc=wacc, terminal=TerminalAssumptions(0.02, m))
            assert multiple.cell(wacc, m) == pytest.approx(run_dcf(case).exit.value_per_share)


def test_hand_computed_corner_cell() -> None:
    # WACC 8%, growth 0%: PV(UFCF) = 144/1.08 + 158.4/1.08^2; TV = 158.4/0.08 = 1,980.
    pv = 144 / 1.08 + 158.4 / 1.08**2 + 1980 / 1.08**2
    expected = (pv - 300 + 100 - 20 - 10) / 50
    table = wacc_vs_terminal_growth(INPUTS, [0.08], [0.0])
    assert table.values[0][0] == pytest.approx(expected)


def test_value_moves_the_right_way() -> None:
    growth = wacc_vs_terminal_growth(INPUTS)
    multiple = wacc_vs_exit_multiple(INPUTS)
    for table in (growth, multiple):
        for row in table.values:
            assert list(row) == sorted(row)  # higher growth or multiple, higher value
        for column in zip(*table.values, strict=True):
            assert list(column) == sorted(column, reverse=True)  # higher WACC, lower value


def test_cells_without_a_gordon_solution_are_empty() -> None:
    table = wacc_vs_terminal_growth(INPUTS, [0.02, 0.03, 0.05], [0.03])
    assert table.values[0][0] is None  # WACC below growth
    assert table.values[1][0] is None  # WACC equal to growth
    assert table.values[2][0] is not None


def test_exit_multiple_grid_does_not_depend_on_terminal_growth() -> None:
    # Terminal growth above WACC breaks the Gordon value but not the exit multiple value.
    inputs = replace(INPUTS, terminal=TerminalAssumptions(growth=0.50, exit_multiple=8.0))
    table = wacc_vs_exit_multiple(inputs)
    assert table.cell(0.10, 8.0) == pytest.approx(40.6363636)


def test_nonpositive_multiples_are_dropped_from_the_default_grid() -> None:
    inputs = replace(INPUTS, terminal=TerminalAssumptions(growth=0.02, exit_multiple=1.5))
    assert wacc_vs_exit_multiple(inputs).column_values == (0.5, 1.5, 2.5, 3.5)
