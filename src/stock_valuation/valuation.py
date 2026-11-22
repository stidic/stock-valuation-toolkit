"""Assemble the pieces into one valuation: assumptions, WACC, DCF, tables, comps."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .assumptions import RawAssumptions, ResolvedAssumptions, resolve_assumptions
from .client import EdgarClient
from .comps import (
    CompanyMetrics,
    CompsResult,
    PeerInput,
    balance_from_statements,
    company_metrics,
    run_comps,
)
from .dcf import DcfInputs, DcfResult, run_dcf
from .filings import CompanyProfile
from .normalize import Statements, build_statements
from .sensitivity import SensitivityTable, wacc_vs_exit_multiple, wacc_vs_terminal_growth
from .wacc import WaccResult, compute_wacc


@dataclass(frozen=True)
class Valuation:
    ticker: str
    statements: Statements
    assumptions: ResolvedAssumptions
    wacc: float
    wacc_detail: WaccResult | None
    dcf: DcfResult
    growth_table: SensitivityTable
    multiple_table: SensitivityTable
    comps: CompsResult | None = None
    profile: CompanyProfile | None = None

    @property
    def share_price(self) -> float:
        return self.assumptions.market.share_price

    def upside(self, value_per_share: float) -> float:
        """Model value relative to the input share price, as a fraction."""
        return value_per_share / self.share_price - 1.0


def resolve_wacc(assumptions: ResolvedAssumptions) -> tuple[float, WaccResult | None]:
    """Return the discount rate and, unless it was overridden, how it was built."""
    if assumptions.wacc_override is not None:
        return assumptions.wacc_override, None
    market = assumptions.market
    assert market.risk_free_rate is not None
    assert market.equity_risk_premium is not None
    assert market.beta is not None
    assert market.pre_tax_cost_of_debt is not None
    detail = compute_wacc(
        risk_free_rate=market.risk_free_rate,
        beta=market.beta,
        equity_risk_premium=market.equity_risk_premium,
        pre_tax_cost_of_debt=market.pre_tax_cost_of_debt,
        tax_rate=assumptions.operating.tax_rate,
        equity_value=market.share_price * assumptions.balance.shares_outstanding,
        debt_value=assumptions.balance.total_debt,
    )
    return detail.wacc, detail


def dcf_inputs(statements: Statements, assumptions: ResolvedAssumptions, wacc: float) -> DcfInputs:
    latest = statements.latest
    return DcfInputs(
        base_revenue=latest.require("revenue"),
        base_fiscal_year=latest.fiscal_year,
        operating=assumptions.operating,
        terminal=assumptions.terminal,
        wacc=wacc,
        balance=assumptions.balance,
        mid_year=assumptions.mid_year,
    )


def value_company(
    ticker: str,
    statements: Statements,
    raw_assumptions: RawAssumptions,
    *,
    peers: Sequence[CompanyMetrics] = (),
    profile: CompanyProfile | None = None,
) -> Valuation:
    """Run the full valuation for one company."""
    assumptions = resolve_assumptions(raw_assumptions, statements)
    wacc, wacc_detail = resolve_wacc(assumptions)
    inputs = dcf_inputs(statements, assumptions, wacc)
    comps = None
    if peers:
        target = company_metrics(
            ticker, statements, assumptions.market.share_price, assumptions.balance
        )
        comps = run_comps(target, assumptions.balance, peers)
    return Valuation(
        ticker=ticker,
        statements=statements,
        assumptions=assumptions,
        wacc=wacc,
        wacc_detail=wacc_detail,
        dcf=run_dcf(inputs),
        growth_table=wacc_vs_terminal_growth(inputs),
        multiple_table=wacc_vs_exit_multiple(inputs),
        comps=comps,
        profile=profile,
    )


def peer_metrics(client: EdgarClient, peers: Sequence[PeerInput]) -> list[CompanyMetrics]:
    """Fetch each peer's facts and compute its trading metrics."""
    metrics = []
    for peer in peers:
        company = client.lookup(peer.ticker)
        statements = build_statements(client.company_facts(company.cik))
        balance = balance_from_statements(statements, peer.shares_outstanding)
        metrics.append(company_metrics(peer.ticker, statements, peer.share_price, balance))
    return metrics
