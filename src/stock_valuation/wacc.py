"""Weighted average cost of capital.

Cost of equity (CAPM):      Ke = Rf + beta * ERP
After-tax cost of debt:     Kd * (1 - t)
WACC:                       E / (D + E) * Ke + D / (D + E) * Kd * (1 - t)

``E`` is the market value of equity (share price times shares outstanding).
``D`` should be the market value of debt. The book value from the balance sheet
is the usual stand-in and is what the CLI passes.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import AssumptionError


@dataclass(frozen=True)
class WaccResult:
    risk_free_rate: float
    beta: float
    equity_risk_premium: float
    cost_of_equity: float
    pre_tax_cost_of_debt: float
    tax_rate: float
    after_tax_cost_of_debt: float
    equity_value: float
    debt_value: float
    equity_weight: float
    debt_weight: float
    wacc: float


def cost_of_equity(risk_free_rate: float, beta: float, equity_risk_premium: float) -> float:
    """CAPM: ``Rf + beta * ERP``."""
    return risk_free_rate + beta * equity_risk_premium


def after_tax_cost_of_debt(pre_tax_cost_of_debt: float, tax_rate: float) -> float:
    """``Kd * (1 - t)``."""
    return pre_tax_cost_of_debt * (1.0 - tax_rate)


def compute_wacc(
    *,
    risk_free_rate: float,
    beta: float,
    equity_risk_premium: float,
    pre_tax_cost_of_debt: float,
    tax_rate: float,
    equity_value: float,
    debt_value: float,
) -> WaccResult:
    """Compute WACC from CAPM inputs and market-value capital structure weights."""
    if equity_value <= 0:
        raise AssumptionError("equity market value must be positive to compute WACC weights")
    if debt_value < 0:
        raise AssumptionError("debt value cannot be negative")
    if not 0.0 <= tax_rate < 1.0:
        raise AssumptionError("tax rate must be in [0, 1)")

    total = equity_value + debt_value
    equity_weight = equity_value / total
    debt_weight = debt_value / total
    ke = cost_of_equity(risk_free_rate, beta, equity_risk_premium)
    kd = after_tax_cost_of_debt(pre_tax_cost_of_debt, tax_rate)
    return WaccResult(
        risk_free_rate=risk_free_rate,
        beta=beta,
        equity_risk_premium=equity_risk_premium,
        cost_of_equity=ke,
        pre_tax_cost_of_debt=pre_tax_cost_of_debt,
        tax_rate=tax_rate,
        after_tax_cost_of_debt=kd,
        equity_value=equity_value,
        debt_value=debt_value,
        equity_weight=equity_weight,
        debt_weight=debt_weight,
        wacc=equity_weight * ke + debt_weight * kd,
    )
