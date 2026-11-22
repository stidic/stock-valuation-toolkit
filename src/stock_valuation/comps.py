"""Trading comparables.

For each peer the latest fiscal year from EDGAR is combined with a user-supplied
share price::

    Market cap        = price * shares outstanding
    Enterprise value  = market cap + debt - cash and investments
                        + noncontrolling interest + preferred equity
    EV / Revenue      = EV / revenue
    EV / EBITDA       = EV / (operating income + D&A)
    P / E             = market cap / net income

A multiple is left out when its denominator is zero or negative. The implied
range applies the peer minimum, median, and maximum of each multiple to the
target's own metric and walks back to value per share.
"""

from __future__ import annotations

import csv
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .dcf import BalanceInputs
from .errors import AssumptionError
from .normalize import Statements

MULTIPLES: tuple[tuple[str, str], ...] = (
    ("ev_revenue", "EV / Revenue"),
    ("ev_ebitda", "EV / EBITDA"),
    ("pe", "P / E"),
)


@dataclass(frozen=True)
class PeerInput:
    """One row of the peer list: a ticker and the price to value it at."""

    ticker: str
    share_price: float
    shares_outstanding: float | None = None


@dataclass(frozen=True)
class CompanyMetrics:
    ticker: str
    name: str
    fiscal_year: int
    period_end: date
    share_price: float
    shares_outstanding: float
    market_cap: float
    enterprise_value: float
    revenue: float | None
    ebitda: float | None
    net_income: float | None

    @property
    def ev_revenue(self) -> float | None:
        return _multiple(self.enterprise_value, self.revenue)

    @property
    def ev_ebitda(self) -> float | None:
        return _multiple(self.enterprise_value, self.ebitda)

    @property
    def pe(self) -> float | None:
        return _multiple(self.market_cap, self.net_income)


@dataclass(frozen=True)
class MultipleSummary:
    key: str
    label: str
    count: int
    low: float
    median: float
    mean: float
    high: float


@dataclass(frozen=True)
class ImpliedValue:
    """Target value per share implied by the peer low, median, and high of one multiple."""

    key: str
    label: str
    target_metric: float
    low: float
    median: float
    high: float


@dataclass(frozen=True)
class CompsResult:
    target: CompanyMetrics
    peers: tuple[CompanyMetrics, ...]
    summaries: tuple[MultipleSummary, ...]
    implied: tuple[ImpliedValue, ...]


def _multiple(numerator: float, denominator: float | None) -> float | None:
    if denominator is None or denominator <= 0:
        return None
    return numerator / denominator


def balance_from_statements(
    statements: Statements, shares_outstanding: float | None = None
) -> BalanceInputs:
    """Bridge items from the latest fiscal year; missing items count as zero."""
    latest = statements.latest
    if shares_outstanding is None:
        shares = statements.latest_shares()
        if shares is None:
            raise AssumptionError(
                f"no share count found for {statements.entity_name}; supply one in the peer list"
            )
        shares_outstanding = shares.amount
    return BalanceInputs(
        total_debt=latest.get("total_debt") or 0.0,
        cash_and_investments=latest.get("cash_and_investments") or 0.0,
        shares_outstanding=shares_outstanding,
        noncontrolling_interest=latest.get("noncontrolling_interest") or 0.0,
        preferred_equity=latest.get("preferred_equity") or 0.0,
    )


def company_metrics(
    ticker: str,
    statements: Statements,
    share_price: float,
    balance: BalanceInputs | None = None,
) -> CompanyMetrics:
    """Compute market cap, enterprise value, and the inputs to each multiple."""
    if share_price <= 0:
        raise AssumptionError(f"share price for {ticker} must be positive")
    balance = balance or balance_from_statements(statements)
    latest = statements.latest
    market_cap = share_price * balance.shares_outstanding
    return CompanyMetrics(
        ticker=ticker,
        name=statements.entity_name,
        fiscal_year=latest.fiscal_year,
        period_end=latest.period_end,
        share_price=share_price,
        shares_outstanding=balance.shares_outstanding,
        market_cap=market_cap,
        enterprise_value=balance.enterprise_from_equity(market_cap),
        revenue=latest.get("revenue"),
        ebitda=latest.get("ebitda"),
        net_income=latest.get("net_income"),
    )


def summarize(peers: Sequence[CompanyMetrics]) -> tuple[MultipleSummary, ...]:
    """Minimum, median, mean, and maximum of each multiple across peers that have it."""
    summaries = []
    for key, label in MULTIPLES:
        values = [value for peer in peers if (value := getattr(peer, key)) is not None]
        if not values:
            continue
        summaries.append(
            MultipleSummary(
                key=key,
                label=label,
                count=len(values),
                low=min(values),
                median=statistics.median(values),
                mean=statistics.fmean(values),
                high=max(values),
            )
        )
    return tuple(summaries)


def implied_values(
    target: CompanyMetrics,
    balance: BalanceInputs,
    summaries: Sequence[MultipleSummary],
) -> tuple[ImpliedValue, ...]:
    """Apply peer multiples to the target's metrics and convert to value per share."""
    metrics = {
        "ev_revenue": target.revenue,
        "ev_ebitda": target.ebitda,
        "pe": target.net_income,
    }
    implied = []
    for summary in summaries:
        metric = metrics[summary.key]
        if metric is None or metric <= 0:
            continue

        def per_share(multiple: float, key: str = summary.key, metric: float = metric) -> float:
            value = multiple * metric
            equity = value if key == "pe" else balance.equity_from_enterprise(value)
            return equity / balance.shares_outstanding

        implied.append(
            ImpliedValue(
                key=summary.key,
                label=summary.label,
                target_metric=metric,
                low=per_share(summary.low),
                median=per_share(summary.median),
                high=per_share(summary.high),
            )
        )
    return tuple(implied)


def run_comps(
    target: CompanyMetrics,
    target_balance: BalanceInputs,
    peers: Sequence[CompanyMetrics],
) -> CompsResult:
    if not peers:
        raise AssumptionError("at least one peer is required")
    summaries = summarize(peers)
    return CompsResult(
        target=target,
        peers=tuple(peers),
        summaries=summaries,
        implied=implied_values(target, target_balance, summaries),
    )


def load_peers_csv(path: Path | str) -> list[PeerInput]:
    """Read a peer list with columns ``ticker``, ``price`` and optional ``shares``."""
    peers: list[PeerInput] = []
    with Path(path).open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(line for line in handle if not line.lstrip().startswith("#"))
        columns = {name.strip().lower() for name in (reader.fieldnames or [])}
        if not {"ticker", "price"} <= columns:
            raise AssumptionError(f"{path}: peer CSV needs 'ticker' and 'price' columns")
        for row in reader:
            cleaned = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            if not cleaned.get("ticker"):
                continue
            peers.append(
                _peer(cleaned["ticker"], cleaned.get("price", ""), cleaned.get("shares", ""))
            )
    return peers


def parse_peer_flag(text: str) -> PeerInput:
    """Parse ``TICKER=PRICE`` or ``TICKER=PRICE:SHARES`` from the command line."""
    ticker, separator, rest = text.partition("=")
    if not separator or not ticker.strip():
        raise AssumptionError(f"peer must look like TICKER=PRICE, got {text!r}")
    price, _, shares = rest.partition(":")
    return _peer(ticker, price, shares)


def _peer(ticker: str, price: str, shares: str) -> PeerInput:
    try:
        return PeerInput(
            ticker=ticker.strip().upper(),
            share_price=float(price),
            shares_outstanding=float(shares) if shares else None,
        )
    except ValueError as exc:
        raise AssumptionError(f"peer {ticker!r}: price and shares must be numbers") from exc
