"""DCF math checked against a case worked by hand.

Base revenue 1,000; two projection years; growth 10%; EBIT margin 20%; tax 25%;
D&A 5% of revenue; capex 6%; NWC 10% of revenue; WACC 10%; terminal growth 2%;
exit multiple 8.0x; debt 300; cash 100; noncontrolling interest 20; preferred 10;
50 shares.

                    Year 1     Year 2
    Revenue         1,100.0    1,210.0
    EBIT              220.0      242.0
    Taxes              55.0       60.5
    NOPAT             165.0      181.5
    D&A                55.0       60.5
    Capex              66.0       72.6
    Change in NWC      10.0       11.0
    UFCF              144.0      158.4
    EBITDA            275.0      302.5
    Discount factor   1/1.1      1/1.21
    PV of UFCF      130.909    130.909      sum 261.818

    Gordon TV = 158.4 * 1.02 / 0.08 = 2,019.6     PV = 2,019.6 / 1.21 = 1,669.091
    Exit TV   = 302.5 * 8          = 2,420.0     PV = 2,420.0 / 1.21 = 2,000.000
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from stock_valuation.dcf import (
    BalanceInputs,
    DcfInputs,
    OperatingAssumptions,
    TerminalAssumptions,
    discount_factor_for,
    implied_perpetual_growth,
    project_cash_flows,
    run_dcf,
    terminal_value_exit_multiple,
    terminal_value_gordon,
)
from stock_valuation.errors import AssumptionError

OPERATING = OperatingAssumptions(
    revenue_growth=(0.10, 0.10),
    ebit_margin=(0.20, 0.20),
    tax_rate=0.25,
    da_pct_revenue=0.05,
    capex_pct_revenue=0.06,
    nwc_pct_revenue=0.10,
)
BALANCE = BalanceInputs(
    total_debt=300.0,
    cash_and_investments=100.0,
    shares_outstanding=50.0,
    noncontrolling_interest=20.0,
    preferred_equity=10.0,
)
INPUTS = DcfInputs(
    base_revenue=1000.0,
    base_fiscal_year=2025,
    operating=OPERATING,
    terminal=TerminalAssumptions(growth=0.02, exit_multiple=8.0),
    wacc=0.10,
    balance=BALANCE,
)


def test_projection_line_items() -> None:
    y1, y2 = project_cash_flows(1000.0, OPERATING, 0.10, base_fiscal_year=2025)

    assert (y1.fiscal_year, y2.fiscal_year) == (2026, 2027)
    assert y1.revenue == pytest.approx(1100.0)
    assert y1.ebit == pytest.approx(220.0)
    assert y1.taxes == pytest.approx(55.0)
    assert y1.nopat == pytest.approx(165.0)
    assert y1.depreciation_amortization == pytest.approx(55.0)
    assert y1.capex == pytest.approx(66.0)
    assert y1.change_in_nwc == pytest.approx(10.0)
    assert y1.ufcf == pytest.approx(144.0)
    assert y1.ebitda == pytest.approx(275.0)

    assert y2.revenue == pytest.approx(1210.0)
    assert y2.change_in_nwc == pytest.approx(11.0)
    assert y2.ufcf == pytest.approx(158.4)
    assert y2.ebitda == pytest.approx(302.5)


def test_discounting() -> None:
    y1, y2 = project_cash_flows(1000.0, OPERATING, 0.10)
    assert y1.discount_factor == pytest.approx(1 / 1.1)
    assert y2.discount_factor == pytest.approx(1 / 1.21)
    assert y1.pv_ufcf == pytest.approx(130.9090909)
    assert y2.pv_ufcf == pytest.approx(130.9090909)
    assert discount_factor_for(0.10, 2, mid_year=True) == pytest.approx(1.1**-1.5)


def test_terminal_value_formulas() -> None:
    assert terminal_value_gordon(158.4, 0.10, 0.02) == pytest.approx(2019.6)
    assert terminal_value_exit_multiple(302.5, 8.0) == pytest.approx(2420.0)


def test_gordon_growth_valuation() -> None:
    result = run_dcf(INPUTS)
    gordon = result.gordon
    assert result.pv_explicit == pytest.approx(261.8181818)
    assert gordon.terminal_value == pytest.approx(2019.6)
    assert gordon.pv_terminal_value == pytest.approx(1669.0909091)
    assert gordon.enterprise_value == pytest.approx(1930.9090909)
    # 1,930.909 - 300 + 100 - 20 - 10
    assert gordon.equity_value == pytest.approx(1700.9090909)
    assert gordon.value_per_share == pytest.approx(34.0181818)
    assert gordon.terminal_share_of_ev == pytest.approx(1669.0909091 / 1930.9090909)
    # Implied exit multiple: 2,019.6 / 302.5
    assert gordon.implied_cross_check == pytest.approx(6.6763636)


def test_exit_multiple_valuation() -> None:
    exit_ = run_dcf(INPUTS).exit
    assert exit_.terminal_value == pytest.approx(2420.0)
    assert exit_.pv_terminal_value == pytest.approx(2000.0)
    assert exit_.enterprise_value == pytest.approx(2261.8181818)
    assert exit_.equity_value == pytest.approx(2031.8181818)
    assert exit_.value_per_share == pytest.approx(40.6363636)
    # Implied growth: (2,420 * 0.10 - 158.4) / (2,420 + 158.4)
    assert exit_.implied_cross_check == pytest.approx(83.6 / 2578.4)


def test_cross_checks_are_inverse_of_each_other() -> None:
    result = run_dcf(INPUTS)
    growth = result.exit.implied_cross_check
    assert terminal_value_gordon(158.4, 0.10, growth) == pytest.approx(2420.0)
    assert implied_perpetual_growth(2019.6, 158.4, 0.10) == pytest.approx(0.02)

    at_implied_multiple = replace(
        INPUTS, terminal=TerminalAssumptions(0.02, result.gordon.implied_cross_check)
    )
    assert run_dcf(at_implied_multiple).exit.value_per_share == pytest.approx(
        result.gordon.value_per_share
    )


def test_mid_year_convention() -> None:
    result = run_dcf(replace(INPUTS, mid_year=True))
    pv_explicit = 144.0 / 1.1**0.5 + 158.4 / 1.1**1.5
    assert result.pv_explicit == pytest.approx(pv_explicit)
    # Gordon value is discounted from N - 0.5, the exit value from N.
    assert result.gordon.pv_terminal_value == pytest.approx(2019.6 / 1.1**1.5)
    assert result.exit.pv_terminal_value == pytest.approx(2000.0)
    assert result.gordon.enterprise_value == pytest.approx(
        run_dcf(INPUTS).gordon.enterprise_value * 1.1**0.5
    )
    # Cross-checks stay mutually consistent under mid-year discounting.
    at_implied_multiple = replace(
        INPUTS,
        mid_year=True,
        terminal=TerminalAssumptions(0.02, result.gordon.implied_cross_check),
    )
    assert run_dcf(at_implied_multiple).exit.value_per_share == pytest.approx(
        result.gordon.value_per_share
    )


def test_per_year_growth_and_margin_paths() -> None:
    operating = replace(OPERATING, revenue_growth=(0.10, 0.0), ebit_margin=(0.20, 0.10))
    y1, y2 = project_cash_flows(1000.0, operating, 0.10)
    assert y2.revenue == pytest.approx(1100.0)
    assert y2.ebit == pytest.approx(110.0)
    assert y2.change_in_nwc == pytest.approx(0.0)
    # 110 * 0.75 + 55 - 66 - 0
    assert y2.ufcf == pytest.approx(71.5)
    assert y1.ufcf == pytest.approx(144.0)


def test_shrinking_revenue_releases_working_capital() -> None:
    operating = replace(OPERATING, revenue_growth=(-0.10, -0.10))
    y1, _ = project_cash_flows(1000.0, operating, 0.10)
    assert y1.change_in_nwc == pytest.approx(-10.0)


def test_no_tax_benefit_in_loss_years() -> None:
    operating = replace(OPERATING, ebit_margin=(-0.10, 0.20))
    y1, _ = project_cash_flows(1000.0, operating, 0.10)
    assert y1.ebit == pytest.approx(-110.0)
    assert y1.taxes == 0.0
    assert y1.nopat == pytest.approx(-110.0)


def test_equity_bridge_round_trip() -> None:
    assert BALANCE.net_debt == 200.0
    assert BALANCE.equity_from_enterprise(1000.0) == pytest.approx(770.0)
    assert BALANCE.enterprise_from_equity(770.0) == pytest.approx(1000.0)


def test_wacc_must_exceed_terminal_growth() -> None:
    with pytest.raises(AssumptionError, match="must exceed terminal growth"):
        run_dcf(replace(INPUTS, wacc=0.02))
    with pytest.raises(AssumptionError):
        terminal_value_gordon(100.0, 0.03, 0.04)


@pytest.mark.parametrize(
    "bad",
    [
        {"revenue_growth": ()},
        {"revenue_growth": (0.1,)},
        {"revenue_growth": (-1.0, 0.1)},
        {"tax_rate": 1.0},
        {"tax_rate": -0.1},
        {"capex_pct_revenue": -0.01},
    ],
)
def test_operating_assumptions_are_validated(bad: dict) -> None:
    with pytest.raises(AssumptionError):
        replace(OPERATING, **bad)


def test_other_inputs_are_validated() -> None:
    with pytest.raises(AssumptionError):
        TerminalAssumptions(growth=0.02, exit_multiple=0.0)
    with pytest.raises(AssumptionError):
        replace(BALANCE, shares_outstanding=0.0)
    with pytest.raises(AssumptionError):
        project_cash_flows(0.0, OPERATING, 0.10)
