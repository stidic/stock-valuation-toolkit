"""Unlevered discounted cash flow model.

Projection, for each year ``t = 1..N`` from base revenue ``Rev_0``::

    Rev_t    = Rev_{t-1} * (1 + g_t)
    EBIT_t   = Rev_t * m_t
    NOPAT_t  = EBIT_t * (1 - tax)
    D&A_t    = Rev_t * da_pct
    CapEx_t  = Rev_t * capex_pct
    dNWC_t   = nwc_pct * (Rev_t - Rev_{t-1})
    UFCF_t   = NOPAT_t + D&A_t - CapEx_t - dNWC_t

Discounting uses ``1 / (1 + WACC)^t``, or ``t - 0.5`` under the mid-year
convention.

Terminal value is computed two ways and both are reported::

    Gordon growth:  TV = UFCF_N * (1 + g) / (WACC - g)
    Exit multiple:  TV = EBITDA_N * multiple

Enterprise value is the present value of the explicit cash flows plus the
present value of the terminal value. The equity bridge is::

    Equity = EV - debt + cash and investments - noncontrolling interest - preferred

The valuation date is the end of the base fiscal year. There is no stub period.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .errors import AssumptionError


@dataclass(frozen=True)
class OperatingAssumptions:
    """Drivers of the cash flow projection.

    ``revenue_growth`` and ``ebit_margin`` hold one value per projection year;
    their length sets the projection horizon. The other ratios are constant.
    Taxes on EBIT are floored at zero in loss years (no tax credit is modeled).
    """

    revenue_growth: tuple[float, ...]
    ebit_margin: tuple[float, ...]
    tax_rate: float
    da_pct_revenue: float
    capex_pct_revenue: float
    nwc_pct_revenue: float

    def __post_init__(self) -> None:
        if not self.revenue_growth:
            raise AssumptionError("at least one projection year is required")
        if len(self.revenue_growth) != len(self.ebit_margin):
            raise AssumptionError(
                "revenue_growth and ebit_margin must have one value per projection year "
                f"(got {len(self.revenue_growth)} and {len(self.ebit_margin)})"
            )
        if any(g <= -1.0 for g in self.revenue_growth):
            raise AssumptionError("revenue growth must be greater than -100%")
        if not 0.0 <= self.tax_rate < 1.0:
            raise AssumptionError("tax_rate must be in [0, 1)")
        if self.da_pct_revenue < 0 or self.capex_pct_revenue < 0:
            raise AssumptionError("da_pct_revenue and capex_pct_revenue cannot be negative")

    @property
    def projection_years(self) -> int:
        return len(self.revenue_growth)


@dataclass(frozen=True)
class TerminalAssumptions:
    growth: float
    exit_multiple: float

    def __post_init__(self) -> None:
        if self.exit_multiple <= 0:
            raise AssumptionError("exit_multiple must be positive")


@dataclass(frozen=True)
class BalanceInputs:
    """Balance sheet amounts for the enterprise to equity bridge."""

    total_debt: float
    cash_and_investments: float
    shares_outstanding: float
    noncontrolling_interest: float = 0.0
    preferred_equity: float = 0.0

    def __post_init__(self) -> None:
        if self.shares_outstanding <= 0:
            raise AssumptionError("shares_outstanding must be positive")

    @property
    def net_debt(self) -> float:
        return self.total_debt - self.cash_and_investments

    def equity_from_enterprise(self, enterprise_value: float) -> float:
        return (
            enterprise_value
            - self.total_debt
            + self.cash_and_investments
            - self.noncontrolling_interest
            - self.preferred_equity
        )

    def enterprise_from_equity(self, equity_value: float) -> float:
        return (
            equity_value
            + self.total_debt
            - self.cash_and_investments
            + self.noncontrolling_interest
            + self.preferred_equity
        )


@dataclass(frozen=True)
class DcfInputs:
    """Everything :func:`run_dcf` needs. Use ``dataclasses.replace`` to vary a case."""

    base_revenue: float
    base_fiscal_year: int
    operating: OperatingAssumptions
    terminal: TerminalAssumptions
    wacc: float
    balance: BalanceInputs
    mid_year: bool = False


@dataclass(frozen=True)
class ProjectionYear:
    period: int
    fiscal_year: int
    revenue: float
    revenue_growth: float
    ebit: float
    taxes: float
    nopat: float
    depreciation_amortization: float
    capex: float
    change_in_nwc: float
    ufcf: float
    ebitda: float
    discount_factor: float
    pv_ufcf: float


@dataclass(frozen=True)
class TerminalValuation:
    """Valuation outputs for one terminal value method.

    ``implied_cross_check`` is the other method's parameter implied by this
    terminal value: the EV/EBITDA multiple implied by the Gordon growth value,
    or the perpetual growth rate implied by the exit multiple value.
    """

    method: str
    terminal_value: float
    pv_terminal_value: float
    enterprise_value: float
    equity_value: float
    value_per_share: float
    terminal_share_of_ev: float
    implied_cross_check: float


@dataclass(frozen=True)
class DcfResult:
    inputs: DcfInputs
    projections: tuple[ProjectionYear, ...]
    pv_explicit: float
    gordon: TerminalValuation
    exit: TerminalValuation

    @property
    def wacc(self) -> float:
        return self.inputs.wacc


def project_cash_flows(
    base_revenue: float,
    operating: OperatingAssumptions,
    wacc: float,
    *,
    base_fiscal_year: int = 0,
    mid_year: bool = False,
) -> tuple[ProjectionYear, ...]:
    """Project unlevered free cash flow and discount each year at ``wacc``."""
    if base_revenue <= 0:
        raise AssumptionError("base revenue must be positive")
    if wacc <= -1.0:
        raise AssumptionError("WACC must be greater than -100%")

    years: list[ProjectionYear] = []
    previous_revenue = base_revenue
    for period, (growth, margin) in enumerate(
        zip(operating.revenue_growth, operating.ebit_margin, strict=True), start=1
    ):
        revenue = previous_revenue * (1.0 + growth)
        ebit = revenue * margin
        taxes = max(ebit, 0.0) * operating.tax_rate
        nopat = ebit - taxes
        da = revenue * operating.da_pct_revenue
        capex = revenue * operating.capex_pct_revenue
        change_in_nwc = operating.nwc_pct_revenue * (revenue - previous_revenue)
        ufcf = nopat + da - capex - change_in_nwc
        discount_factor = discount_factor_for(wacc, period, mid_year=mid_year)
        years.append(
            ProjectionYear(
                period=period,
                fiscal_year=base_fiscal_year + period,
                revenue=revenue,
                revenue_growth=growth,
                ebit=ebit,
                taxes=taxes,
                nopat=nopat,
                depreciation_amortization=da,
                capex=capex,
                change_in_nwc=change_in_nwc,
                ufcf=ufcf,
                ebitda=ebit + da,
                discount_factor=discount_factor,
                pv_ufcf=ufcf * discount_factor,
            )
        )
        previous_revenue = revenue
    return tuple(years)


def discount_factor_for(wacc: float, period: int, *, mid_year: bool = False) -> float:
    """``1 / (1 + wacc)^t`` with ``t = period`` or ``period - 0.5`` (mid-year)."""
    exponent = period - 0.5 if mid_year else float(period)
    return 1.0 / (1.0 + wacc) ** exponent


def terminal_value_gordon(final_ufcf: float, wacc: float, growth: float) -> float:
    """Gordon growth terminal value: ``UFCF_N * (1 + g) / (WACC - g)``."""
    if wacc <= growth:
        raise AssumptionError(
            f"WACC ({wacc:.2%}) must exceed terminal growth ({growth:.2%}) "
            "for the Gordon growth terminal value"
        )
    return final_ufcf * (1.0 + growth) / (wacc - growth)


def terminal_value_exit_multiple(final_ebitda: float, multiple: float) -> float:
    """Exit multiple terminal value: ``EBITDA_N * multiple``."""
    return final_ebitda * multiple


def implied_perpetual_growth(terminal_value: float, final_ufcf: float, wacc: float) -> float:
    """Growth rate at which the Gordon formula reproduces ``terminal_value``.

    Solving ``TV = UFCF * (1 + g) / (WACC - g)`` for ``g`` gives
    ``g = (TV * WACC - UFCF) / (TV + UFCF)``.
    """
    return (terminal_value * wacc - final_ufcf) / (terminal_value + final_ufcf)


def _project(inputs: DcfInputs) -> tuple[ProjectionYear, ...]:
    return project_cash_flows(
        inputs.base_revenue,
        inputs.operating,
        inputs.wacc,
        base_fiscal_year=inputs.base_fiscal_year,
        mid_year=inputs.mid_year,
    )


def gordon_growth_valuation(
    inputs: DcfInputs, projections: tuple[ProjectionYear, ...] | None = None
) -> TerminalValuation:
    """Value the equity with a Gordon growth terminal value.

    Under the mid-year convention the terminal value capitalizes cash flows that
    also arrive mid-year, so it is discounted from ``N - 0.5``.
    """
    projections = projections or _project(inputs)
    final = projections[-1]
    wacc = inputs.wacc
    terminal_value = terminal_value_gordon(final.ufcf, wacc, inputs.terminal.growth)
    factor = discount_factor_for(wacc, final.period, mid_year=inputs.mid_year)
    # Express the terminal value as of the end of year N before dividing by EBITDA.
    end_of_year_value = terminal_value * _half_year_factor(inputs)
    return _terminal_valuation(
        "gordon_growth",
        terminal_value,
        terminal_value * factor,
        projections,
        inputs.balance,
        implied=end_of_year_value / final.ebitda if final.ebitda else float("nan"),
    )


def exit_multiple_valuation(
    inputs: DcfInputs, projections: tuple[ProjectionYear, ...] | None = None
) -> TerminalValuation:
    """Value the equity with an EV/EBITDA exit multiple terminal value.

    The multiple prices the business at the end of year ``N``, so the terminal
    value is discounted from ``N`` whether or not the mid-year convention is on.
    """
    projections = projections or _project(inputs)
    final = projections[-1]
    wacc = inputs.wacc
    terminal_value = terminal_value_exit_multiple(final.ebitda, inputs.terminal.exit_multiple)
    factor = discount_factor_for(wacc, final.period)
    return _terminal_valuation(
        "exit_multiple",
        terminal_value,
        terminal_value * factor,
        projections,
        inputs.balance,
        implied=implied_perpetual_growth(
            terminal_value / _half_year_factor(inputs), final.ufcf, wacc
        ),
    )


def _half_year_factor(inputs: DcfInputs) -> float:
    return (1.0 + inputs.wacc) ** 0.5 if inputs.mid_year else 1.0


def run_dcf(inputs: DcfInputs) -> DcfResult:
    """Run the model and value the equity under both terminal value methods."""
    projections = _project(inputs)
    return DcfResult(
        inputs=inputs,
        projections=projections,
        pv_explicit=sum(year.pv_ufcf for year in projections),
        gordon=gordon_growth_valuation(inputs, projections),
        exit=exit_multiple_valuation(inputs, projections),
    )


def _terminal_valuation(
    method: str,
    terminal_value: float,
    pv_terminal_value: float,
    projections: tuple[ProjectionYear, ...],
    balance: BalanceInputs,
    *,
    implied: float,
) -> TerminalValuation:
    pv_explicit = sum(year.pv_ufcf for year in projections)
    enterprise_value = pv_explicit + pv_terminal_value
    equity_value = balance.equity_from_enterprise(enterprise_value)
    return TerminalValuation(
        method=method,
        terminal_value=terminal_value,
        pv_terminal_value=pv_terminal_value,
        enterprise_value=enterprise_value,
        equity_value=equity_value,
        value_per_share=equity_value / balance.shares_outstanding,
        terminal_share_of_ev=pv_terminal_value / enterprise_value if enterprise_value else 0.0,
        implied_cross_check=implied,
    )


def with_wacc(inputs: DcfInputs, wacc: float) -> DcfInputs:
    return replace(inputs, wacc=wacc)


def with_terminal(
    inputs: DcfInputs, *, growth: float | None = None, exit_multiple: float | None = None
) -> DcfInputs:
    terminal = TerminalAssumptions(
        growth=inputs.terminal.growth if growth is None else growth,
        exit_multiple=inputs.terminal.exit_multiple if exit_multiple is None else exit_multiple,
    )
    return replace(inputs, terminal=terminal)
