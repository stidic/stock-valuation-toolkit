from __future__ import annotations

import pytest

from stock_valuation.errors import AssumptionError
from stock_valuation.wacc import after_tax_cost_of_debt, compute_wacc, cost_of_equity

INPUTS = {
    "risk_free_rate": 0.04,
    "beta": 1.2,
    "equity_risk_premium": 0.05,
    "pre_tax_cost_of_debt": 0.06,
    "tax_rate": 0.25,
    "equity_value": 800.0,
    "debt_value": 200.0,
}


def test_capm_cost_of_equity() -> None:
    # 4% + 1.2 * 5% = 10%
    assert cost_of_equity(0.04, 1.2, 0.05) == pytest.approx(0.10)
    assert cost_of_equity(0.03, 0.0, 0.05) == pytest.approx(0.03)


def test_after_tax_cost_of_debt() -> None:
    # 6% * (1 - 25%) = 4.5%
    assert after_tax_cost_of_debt(0.06, 0.25) == pytest.approx(0.045)


def test_wacc_hand_computed() -> None:
    result = compute_wacc(**INPUTS)
    assert result.equity_weight == pytest.approx(0.8)
    assert result.debt_weight == pytest.approx(0.2)
    assert result.cost_of_equity == pytest.approx(0.10)
    assert result.after_tax_cost_of_debt == pytest.approx(0.045)
    # 0.8 * 10% + 0.2 * 4.5% = 8.9%
    assert result.wacc == pytest.approx(0.089)


def test_all_equity_firm_has_wacc_equal_to_cost_of_equity() -> None:
    result = compute_wacc(**{**INPUTS, "debt_value": 0.0})
    assert result.wacc == pytest.approx(result.cost_of_equity)
    assert result.debt_weight == 0.0


@pytest.mark.parametrize(
    "bad",
    [{"equity_value": 0.0}, {"equity_value": -5.0}, {"debt_value": -1.0}, {"tax_rate": 1.0}],
)
def test_invalid_inputs_are_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(AssumptionError):
        compute_wacc(**{**INPUTS, **bad})
