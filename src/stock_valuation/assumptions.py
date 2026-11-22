"""Valuation assumptions: file loading, validation, and defaults from history.

An assumptions file has five optional tables::

    [market]     share_price, risk_free_rate, equity_risk_premium, beta,
                 pre_tax_cost_of_debt
    [operating]  projection_years, revenue_growth, ebit_margin, tax_rate,
                 da_pct_revenue, capex_pct_revenue, nwc_pct_revenue
    [terminal]   growth, exit_multiple
    [balance]    shares_outstanding, total_debt, cash_and_investments,
                 noncontrolling_interest, preferred_equity
    [model]      wacc, mid_year

Market and terminal inputs are judgments about the market and are never
defaulted. Operating ratios that are left out are derived from the filer's
recent history, and balance sheet amounts that are left out come from the
latest fiscal year. Every resolved number records where it came from.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .dcf import BalanceInputs, OperatingAssumptions, TerminalAssumptions
from .errors import AssumptionError
from .normalize import FiscalYear, Statements

DEFAULT_PROJECTION_YEARS = 5
HISTORY_LOOKBACK_YEARS = 3

SCHEMA: dict[str, frozenset[str]] = {
    "market": frozenset(
        {
            "share_price",
            "risk_free_rate",
            "equity_risk_premium",
            "beta",
            "pre_tax_cost_of_debt",
        }
    ),
    "operating": frozenset(
        {
            "projection_years",
            "revenue_growth",
            "ebit_margin",
            "tax_rate",
            "da_pct_revenue",
            "capex_pct_revenue",
            "nwc_pct_revenue",
        }
    ),
    "terminal": frozenset({"growth", "exit_multiple"}),
    "balance": frozenset(
        {
            "shares_outstanding",
            "total_debt",
            "cash_and_investments",
            "noncontrolling_interest",
            "preferred_equity",
        }
    ),
    "model": frozenset({"wacc", "mid_year"}),
}

SOURCE_FILE = "assumptions input"

RawAssumptions = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class MarketInputs:
    """Market data supplied by the user. CAPM fields may be omitted when WACC is given."""

    share_price: float
    risk_free_rate: float | None = None
    equity_risk_premium: float | None = None
    beta: float | None = None
    pre_tax_cost_of_debt: float | None = None

    def __post_init__(self) -> None:
        if self.share_price <= 0:
            raise AssumptionError("market.share_price must be positive")

    def missing_capm_fields(self) -> list[str]:
        return [
            name
            for name in (
                "risk_free_rate",
                "equity_risk_premium",
                "beta",
                "pre_tax_cost_of_debt",
            )
            if getattr(self, name) is None
        ]


@dataclass(frozen=True)
class ResolvedAssumptions:
    """Fully specified inputs for the valuation, with provenance for each field."""

    market: MarketInputs
    operating: OperatingAssumptions
    terminal: TerminalAssumptions
    balance: BalanceInputs
    mid_year: bool = False
    wacc_override: float | None = None
    sources: Mapping[str, str] = field(default_factory=dict)


# ----------------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------------


def load_assumptions_file(path: Path | str) -> RawAssumptions:
    """Read a TOML or YAML assumptions file into nested dictionaries."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".toml":
        with path.open("rb") as handle:
            document = tomllib.load(handle)
    elif suffix in {".yaml", ".yml"}:
        try:
            import yaml
        except ImportError as exc:
            raise AssumptionError(
                "reading YAML assumptions needs PyYAML: pip install 'stock-valuation-toolkit[yaml]'"
            ) from exc
        with path.open(encoding="utf-8") as handle:
            document = yaml.safe_load(handle) or {}
    else:
        raise AssumptionError(
            f"unsupported assumptions file type: {path.name} (use .toml or .yaml)"
        )
    return validate_raw(document)


def validate_raw(document: Any) -> RawAssumptions:
    """Reject unknown tables and keys so that a typo cannot be silently ignored."""
    if not isinstance(document, Mapping):
        raise AssumptionError("the assumptions file must contain tables of key/value pairs")
    raw: RawAssumptions = {}
    for table, values in document.items():
        if table not in SCHEMA:
            raise AssumptionError(
                f"unknown assumptions table [{table}]; expected one of {sorted(SCHEMA)}"
            )
        if not isinstance(values, Mapping):
            raise AssumptionError(f"[{table}] must be a table of key/value pairs")
        unknown = set(values) - SCHEMA[table]
        if unknown:
            raise AssumptionError(
                f"unknown key(s) in [{table}]: {sorted(unknown)}; "
                f"expected a subset of {sorted(SCHEMA[table])}"
            )
        raw[table] = dict(values)
    return raw


def merge_overrides(raw: RawAssumptions, overrides: Mapping[str, Any]) -> RawAssumptions:
    """Return a copy of ``raw`` with ``"table.key": value`` overrides applied.

    ``None`` values are skipped, which lets CLI flags that were not given pass
    straight through.
    """
    merged: RawAssumptions = {table: dict(values) for table, values in raw.items()}
    for dotted, value in overrides.items():
        if value is None:
            continue
        table, key = dotted.split(".", 1)
        merged.setdefault(table, {})[key] = value
    return validate_raw(merged)


# ----------------------------------------------------------------------------
# Defaults from history
# ----------------------------------------------------------------------------


def _average_ratio(
    years: Sequence[FiscalYear], numerator: str, denominator: str = "revenue"
) -> float | None:
    ratios = [
        top / bottom
        for year in years
        if (top := year.get(numerator)) is not None and (bottom := year.get(denominator))
    ]
    return sum(ratios) / len(ratios) if ratios else None


def revenue_cagr(years: Sequence[FiscalYear]) -> float | None:
    """Compound annual revenue growth across ``years`` (needs two or more)."""
    points = [(y.fiscal_year, r) for y in years if (r := y.get("revenue")) and r > 0]
    if len(points) < 2:
        return None
    (first_year, first), (last_year, last) = points[0], points[-1]
    intervals = last_year - first_year
    if intervals <= 0:
        return None
    return (last / first) ** (1.0 / intervals) - 1.0


def fade(start: float, end: float, periods: int) -> tuple[float, ...]:
    """Linear path from ``start`` in year 1 toward ``end``, reached in year ``periods + 1``.

    Used for default revenue growth: the first projection year grows at the
    historical rate and growth then steps down evenly so that the year after the
    projection horizon would grow at the terminal rate.
    """
    return tuple(start + (end - start) * step / periods for step in range(periods))


def _span_label(years: Sequence[FiscalYear]) -> str:
    if len(years) == 1:
        return f"FY{years[0].fiscal_year}"
    return f"FY{years[0].fiscal_year} to FY{years[-1].fiscal_year}"


# ----------------------------------------------------------------------------
# Resolution
# ----------------------------------------------------------------------------


def _number(table: str, key: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise AssumptionError(f"{table}.{key} must be a number, got {value!r}")
    return float(value)


def _per_year(table: str, key: str, value: Any, periods: int) -> tuple[float, ...]:
    """Broadcast a scalar to every projection year or check a list's length."""
    if isinstance(value, list | tuple):
        series = tuple(_number(table, key, item) for item in value)
        if len(series) != periods:
            raise AssumptionError(
                f"{table}.{key} has {len(series)} values but the projection has {periods} years"
            )
        return series
    return (_number(table, key, value),) * periods


def _projection_years(operating: Mapping[str, Any]) -> int:
    if "projection_years" in operating:
        years = operating["projection_years"]
        if isinstance(years, bool) or not isinstance(years, int) or years < 1:
            raise AssumptionError("operating.projection_years must be a positive integer")
        return years
    for key in ("revenue_growth", "ebit_margin"):
        if isinstance(operating.get(key), list | tuple):
            return len(operating[key])
    return DEFAULT_PROJECTION_YEARS


def resolve_assumptions(raw: RawAssumptions, statements: Statements) -> ResolvedAssumptions:
    """Combine user inputs with defaults derived from ``statements``."""
    raw = validate_raw(raw)
    sources: dict[str, str] = {}
    history = statements.last(HISTORY_LOOKBACK_YEARS)
    latest = statements.latest
    span = _span_label(history)

    # Terminal assumptions: always user supplied.
    terminal_raw = raw.get("terminal", {})
    for key in ("growth", "exit_multiple"):
        if key not in terminal_raw:
            raise AssumptionError(
                f"terminal.{key} is required (set it in the assumptions file or with a flag)"
            )
        sources[f"terminal.{key}"] = SOURCE_FILE
    terminal = TerminalAssumptions(
        growth=_number("terminal", "growth", terminal_raw["growth"]),
        exit_multiple=_number("terminal", "exit_multiple", terminal_raw["exit_multiple"]),
    )

    # Model switches.
    model_raw = raw.get("model", {})
    mid_year = model_raw.get("mid_year", False)
    if not isinstance(mid_year, bool):
        raise AssumptionError("model.mid_year must be true or false")
    wacc_override = _number("model", "wacc", model_raw["wacc"]) if "wacc" in model_raw else None

    # Market inputs: always user supplied.
    market_raw = raw.get("market", {})
    if "share_price" not in market_raw:
        raise AssumptionError(
            "market.share_price is required (set it in the assumptions file or with --price)"
        )
    market = MarketInputs(
        **{key: _number("market", key, value) for key, value in market_raw.items()}
    )
    if wacc_override is None and market.missing_capm_fields():
        missing = ", ".join(f"market.{name}" for name in market.missing_capm_fields())
        raise AssumptionError(
            f"missing {missing}. Supply the CAPM inputs or set model.wacc directly."
        )
    for key in market_raw:
        sources[f"market.{key}"] = SOURCE_FILE

    # Operating assumptions: user value, else derived from history.
    operating_raw = raw.get("operating", {})
    periods = _projection_years(operating_raw)

    def ratio(key: str, numerator: str, description: str) -> float:
        if key in operating_raw:
            sources[f"operating.{key}"] = SOURCE_FILE
            return _number("operating", key, operating_raw[key])
        derived = _average_ratio(history, numerator)
        if derived is None:
            raise AssumptionError(
                f"operating.{key} could not be derived from the filings "
                f"({numerator} or revenue is missing); set it in the assumptions file"
            )
        sources[f"operating.{key}"] = f"{description}, average {span}"
        return derived

    if "revenue_growth" in operating_raw:
        growth = _per_year("operating", "revenue_growth", operating_raw["revenue_growth"], periods)
        sources["operating.revenue_growth"] = SOURCE_FILE
    else:
        cagr = revenue_cagr(history)
        if cagr is None:
            raise AssumptionError(
                "operating.revenue_growth could not be derived (fewer than two years of "
                "revenue); set it in the assumptions file"
            )
        growth = fade(cagr, terminal.growth, periods)
        sources["operating.revenue_growth"] = (
            f"revenue CAGR {span}, faded linearly toward terminal growth"
        )

    if "ebit_margin" in operating_raw:
        margin = _per_year("operating", "ebit_margin", operating_raw["ebit_margin"], periods)
        sources["operating.ebit_margin"] = SOURCE_FILE
    else:
        margin = (ratio("ebit_margin", "operating_income", "operating income / revenue"),) * periods

    if "tax_rate" in operating_raw:
        tax_rate = _number("operating", "tax_rate", operating_raw["tax_rate"])
        sources["operating.tax_rate"] = SOURCE_FILE
    else:
        rates = [r for year in history if (r := year.effective_tax_rate) is not None]
        if not rates:
            raise AssumptionError(
                "operating.tax_rate could not be derived (no year with positive pretax "
                "income and reported tax expense); set it in the assumptions file"
            )
        tax_rate = sum(rates) / len(rates)
        sources["operating.tax_rate"] = f"effective tax rate, average {span}"

    operating = OperatingAssumptions(
        revenue_growth=growth,
        ebit_margin=margin,
        tax_rate=tax_rate,
        da_pct_revenue=ratio("da_pct_revenue", "depreciation_amortization", "D&A / revenue"),
        capex_pct_revenue=ratio("capex_pct_revenue", "capex", "capex / revenue"),
        nwc_pct_revenue=ratio(
            "nwc_pct_revenue", "net_working_capital", "net working capital / revenue"
        ),
    )

    # Balance sheet: user value, else latest fiscal year, else zero.
    balance_raw = raw.get("balance", {})

    def balance_item(key: str) -> float:
        if key in balance_raw:
            sources[f"balance.{key}"] = SOURCE_FILE
            return _number("balance", key, balance_raw[key])
        value = latest.values.get(key)
        if value is None:
            sources[f"balance.{key}"] = "not reported, treated as zero"
            return 0.0
        sources[f"balance.{key}"] = f"{value.source}, FY{latest.fiscal_year}"
        return value.amount

    if "shares_outstanding" in balance_raw:
        shares = _number("balance", "shares_outstanding", balance_raw["shares_outstanding"])
        sources["balance.shares_outstanding"] = SOURCE_FILE
    else:
        share_value = statements.latest_shares()
        if share_value is None:
            raise AssumptionError(
                "no share count was found in the filings; set balance.shares_outstanding"
            )
        shares = share_value.amount
        as_of = (
            f" as of {statements.cover_shares_date.isoformat()}"
            if share_value is statements.cover_shares and statements.cover_shares_date
            else f", FY{latest.fiscal_year}"
        )
        sources["balance.shares_outstanding"] = f"{share_value.source}{as_of}"

    balance = BalanceInputs(
        total_debt=balance_item("total_debt"),
        cash_and_investments=balance_item("cash_and_investments"),
        shares_outstanding=shares,
        noncontrolling_interest=balance_item("noncontrolling_interest"),
        preferred_equity=balance_item("preferred_equity"),
    )

    return ResolvedAssumptions(
        market=market,
        operating=operating,
        terminal=terminal,
        balance=balance,
        mid_year=mid_year,
        wacc_override=wacc_override,
        sources=sources,
    )
