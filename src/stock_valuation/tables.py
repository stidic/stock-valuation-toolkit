"""Build display tables from model results.

Tables are plain data (headers and rows of strings) so the same content can be
printed by the CLI and rendered into Markdown or HTML by the report.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import formatting as fmt
from .comps import CompanyMetrics, CompsResult
from .dcf import DcfResult, TerminalValuation
from .normalize import Statements
from .sensitivity import SensitivityTable
from .tags import LINE_ITEMS
from .valuation import Valuation
from .wacc import WaccResult

TEXT_HEADERS = frozenset({"Source", "Tags"})
UNITS_NOTE = "USD millions, except per-share amounts. Shares in millions."


@dataclass(frozen=True)
class Table:
    title: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    note: str = ""
    highlight: tuple[int, int] | None = None

    @property
    def text_columns(self) -> frozenset[int]:
        """Columns that hold prose rather than numbers (left aligned, allowed to wrap)."""
        return frozenset(
            {0} | {i for i, header in enumerate(self.headers) if header in TEXT_HEADERS}
        )

    def to_text(self) -> str:
        parts = [self.title, fmt.text_table(self.headers, self.rows, self.text_columns)]
        if self.note:
            parts.append(self.note)
        return "\n".join(parts)


@dataclass(frozen=True)
class ValueRange:
    """A low, midpoint, and high value per share from one method."""

    label: str
    low: float
    mid: float
    high: float


def statements_table(statements: Statements, years: int = 5) -> Table:
    shown = statements.last(years)
    headers = ("Line item", *(f"FY{year.fiscal_year}" for year in shown))
    rows: list[tuple[str, ...]] = [("Period end", *(year.period_end.isoformat() for year in shown))]
    for item in LINE_ITEMS:
        if all(year.get(item.name) is None for year in shown):
            continue
        rows.append((item.label, *(fmt.millions(year.get(item.name)) for year in shown)))
    rows.append(("Effective tax rate", *(fmt.percent(year.effective_tax_rate) for year in shown)))
    return Table("Historical annual statements", headers, tuple(rows), note=UNITS_NOTE)


def sources_table(statements: Statements) -> Table:
    """Which tag or derivation supplied each line item in the latest fiscal year."""
    latest = statements.latest
    rows = [(item.label, latest.source(item.name) or "not found") for item in LINE_ITEMS]
    if statements.cover_shares is not None and statements.cover_shares_date is not None:
        rows.append(
            (
                f"Shares outstanding (cover page, {statements.cover_shares_date.isoformat()})",
                statements.cover_shares.source,
            )
        )
    return Table(
        f"Data sources, FY{latest.fiscal_year}",
        ("Line item", "Source"),
        tuple(rows),
    )


def summary_table(valuation: Valuation) -> Table:
    def row(label: str, result: TerminalValuation) -> tuple[str, ...]:
        return (
            label,
            fmt.millions(result.enterprise_value),
            fmt.millions(result.equity_value),
            fmt.per_share(result.value_per_share),
            fmt.percent(valuation.upside(result.value_per_share)),
        )

    return Table(
        "DCF summary",
        ("Method", "Enterprise value", "Equity value", "Value per share", "vs input price"),
        (
            row("Gordon growth", valuation.dcf.gordon),
            row("Exit multiple", valuation.dcf.exit),
        ),
        note=f"Input share price: {fmt.per_share(valuation.share_price)}. {UNITS_NOTE}",
    )


def assumptions_table(valuation: Valuation) -> Table:
    a = valuation.assumptions
    src = a.sources
    op = a.operating

    def series(values: tuple[float, ...]) -> str:
        if len(set(values)) == 1:
            return fmt.percent(values[0])
        return ", ".join(fmt.percent(v) for v in values)

    rows = [
        ("Projection years", str(op.projection_years), ""),
        ("Revenue growth", series(op.revenue_growth), src.get("operating.revenue_growth", "")),
        ("EBIT margin", series(op.ebit_margin), src.get("operating.ebit_margin", "")),
        ("Tax rate", fmt.percent(op.tax_rate), src.get("operating.tax_rate", "")),
        ("D&A / revenue", fmt.percent(op.da_pct_revenue), src.get("operating.da_pct_revenue", "")),
        (
            "Capex / revenue",
            fmt.percent(op.capex_pct_revenue),
            src.get("operating.capex_pct_revenue", ""),
        ),
        (
            "Net working capital / revenue",
            fmt.percent(op.nwc_pct_revenue),
            src.get("operating.nwc_pct_revenue", ""),
        ),
        ("Terminal growth", fmt.percent(a.terminal.growth, 2), src.get("terminal.growth", "")),
        (
            "Exit EV/EBITDA multiple",
            fmt.multiple(a.terminal.exit_multiple),
            src.get("terminal.exit_multiple", ""),
        ),
        ("Mid-year convention", "on" if a.mid_year else "off", ""),
        ("Share price", fmt.per_share(a.market.share_price), src.get("market.share_price", "")),
        (
            "Shares outstanding",
            fmt.millions(a.balance.shares_outstanding),
            src.get("balance.shares_outstanding", ""),
        ),
        ("Total debt", fmt.millions(a.balance.total_debt), src.get("balance.total_debt", "")),
        (
            "Cash and short-term investments",
            fmt.millions(a.balance.cash_and_investments),
            src.get("balance.cash_and_investments", ""),
        ),
        (
            "Noncontrolling interest",
            fmt.millions(a.balance.noncontrolling_interest),
            src.get("balance.noncontrolling_interest", ""),
        ),
        (
            "Preferred equity",
            fmt.millions(a.balance.preferred_equity),
            src.get("balance.preferred_equity", ""),
        ),
    ]
    return Table("Assumptions", ("Assumption", "Value", "Source"), tuple(rows), note=UNITS_NOTE)


def wacc_table(wacc: float, detail: WaccResult | None) -> Table:
    if detail is None:
        return Table(
            "Discount rate",
            ("Item", "Value"),
            (("WACC (set directly)", fmt.percent(wacc, 2)),),
        )
    rows = (
        ("Risk-free rate", fmt.percent(detail.risk_free_rate, 2)),
        ("Beta", fmt.number(detail.beta)),
        ("Equity risk premium", fmt.percent(detail.equity_risk_premium, 2)),
        ("Cost of equity (CAPM)", fmt.percent(detail.cost_of_equity, 2)),
        ("Pre-tax cost of debt", fmt.percent(detail.pre_tax_cost_of_debt, 2)),
        ("Tax rate", fmt.percent(detail.tax_rate, 2)),
        ("After-tax cost of debt", fmt.percent(detail.after_tax_cost_of_debt, 2)),
        ("Equity value (market cap)", fmt.millions(detail.equity_value)),
        ("Debt value (book)", fmt.millions(detail.debt_value)),
        ("Equity weight", fmt.percent(detail.equity_weight)),
        ("Debt weight", fmt.percent(detail.debt_weight)),
        ("WACC", fmt.percent(detail.wacc, 2)),
    )
    return Table("Discount rate (WACC)", ("Item", "Value"), rows)


def projection_table(dcf: DcfResult) -> Table:
    years = dcf.projections
    headers = ("Line item", *(f"FY{year.fiscal_year}E" for year in years))
    rows = (
        ("Revenue", *(fmt.millions(y.revenue) for y in years)),
        ("Revenue growth", *(fmt.percent(y.revenue_growth) for y in years)),
        ("EBIT", *(fmt.millions(y.ebit) for y in years)),
        ("Taxes on EBIT", *(fmt.millions(-y.taxes) for y in years)),
        ("NOPAT", *(fmt.millions(y.nopat) for y in years)),
        ("D&A", *(fmt.millions(y.depreciation_amortization) for y in years)),
        ("Capex", *(fmt.millions(-y.capex) for y in years)),
        ("Change in NWC", *(fmt.millions(-y.change_in_nwc) for y in years)),
        ("Unlevered free cash flow", *(fmt.millions(y.ufcf) for y in years)),
        ("EBITDA", *(fmt.millions(y.ebitda) for y in years)),
        ("Discount factor", *(fmt.number(y.discount_factor, 4) for y in years)),
        ("PV of UFCF", *(fmt.millions(y.pv_ufcf) for y in years)),
    )
    return Table("Unlevered free cash flow projection", headers, rows, note=UNITS_NOTE)


def bridge_table(dcf: DcfResult) -> Table:
    balance = dcf.inputs.balance
    gordon, exit_ = dcf.gordon, dcf.exit

    def both(render, a: float, b: float) -> tuple[str, str]:
        return render(a), render(b)

    rows = (
        ("Terminal value", *both(fmt.millions, gordon.terminal_value, exit_.terminal_value)),
        (
            "PV of terminal value",
            *both(fmt.millions, gordon.pv_terminal_value, exit_.pv_terminal_value),
        ),
        ("PV of projected UFCF", *both(fmt.millions, dcf.pv_explicit, dcf.pv_explicit)),
        ("Enterprise value", *both(fmt.millions, gordon.enterprise_value, exit_.enterprise_value)),
        ("Less: total debt", *both(fmt.millions, -balance.total_debt, -balance.total_debt)),
        (
            "Plus: cash and short-term investments",
            *both(fmt.millions, balance.cash_and_investments, balance.cash_and_investments),
        ),
        (
            "Less: noncontrolling interest",
            *both(fmt.millions, -balance.noncontrolling_interest, -balance.noncontrolling_interest),
        ),
        (
            "Less: preferred equity",
            *both(fmt.millions, -balance.preferred_equity, -balance.preferred_equity),
        ),
        ("Equity value", *both(fmt.millions, gordon.equity_value, exit_.equity_value)),
        (
            "Shares outstanding",
            *both(fmt.millions, balance.shares_outstanding, balance.shares_outstanding),
        ),
        ("Value per share", *both(fmt.per_share, gordon.value_per_share, exit_.value_per_share)),
        (
            "Terminal value share of EV",
            *both(fmt.percent, gordon.terminal_share_of_ev, exit_.terminal_share_of_ev),
        ),
        (
            "Cross-check",
            f"implies {fmt.multiple(gordon.implied_cross_check)} EV/EBITDA",
            f"implies {fmt.percent(exit_.implied_cross_check, 2)} growth",
        ),
    )
    return Table(
        "Terminal value and equity bridge",
        ("Item", "Gordon growth", "Exit multiple"),
        rows,
        note=UNITS_NOTE,
    )


def sensitivity_table(table: SensitivityTable, base_row: float, base_column: float) -> Table:
    is_multiple = "EV/EBITDA" in table.column_label
    render_column = fmt.multiple if is_multiple else (lambda v: fmt.percent(v, 2))
    headers = (
        f"{table.row_label} \\ {table.column_label}",
        *(render_column(value) for value in table.column_values),
    )
    rows = tuple(
        (fmt.percent(wacc, 2), *(fmt.per_share(value) for value in row))
        for wacc, row in zip(table.row_values, table.values, strict=True)
    )
    highlight = None
    for r, row_value in enumerate(table.row_values):
        for c, column_value in enumerate(table.column_values):
            if abs(row_value - base_row) < 1e-9 and abs(column_value - base_column) < 1e-9:
                highlight = (r, c + 1)
    return Table(table.title, headers, rows, highlight=highlight)


def _peer_row(company: CompanyMetrics) -> tuple[str, ...]:
    return (
        company.ticker,
        f"FY{company.fiscal_year}",
        fmt.per_share(company.share_price),
        fmt.millions(company.market_cap),
        fmt.millions(company.enterprise_value),
        fmt.millions(company.revenue),
        fmt.millions(company.ebitda),
        fmt.millions(company.net_income),
        fmt.multiple(company.ev_revenue, 2),
        fmt.multiple(company.ev_ebitda),
        fmt.multiple(company.pe),
    )


def comps_tables(comps: CompsResult) -> tuple[Table, Table, Table]:
    peers = Table(
        "Peer trading multiples",
        (
            "Ticker",
            "Fiscal year",
            "Price",
            "Market cap",
            "EV",
            "Revenue",
            "EBITDA",
            "Net income",
            "EV/Revenue",
            "EV/EBITDA",
            "P/E",
        ),
        (*(_peer_row(peer) for peer in comps.peers), _peer_row(comps.target)),
        note=f"Last row is the target at its input price. {UNITS_NOTE}",
    )
    summary = Table(
        "Peer multiple summary",
        ("Multiple", "Peers", "Low", "Median", "Mean", "High"),
        tuple(
            (
                s.label,
                str(s.count),
                fmt.multiple(s.low, 2),
                fmt.multiple(s.median, 2),
                fmt.multiple(s.mean, 2),
                fmt.multiple(s.high, 2),
            )
            for s in comps.summaries
        ),
    )
    implied = Table(
        "Implied value per share from peer multiples",
        ("Multiple", "Target metric", "Low", "Median", "High"),
        tuple(
            (
                i.label,
                fmt.millions(i.target_metric),
                fmt.per_share(i.low),
                fmt.per_share(i.median),
                fmt.per_share(i.high),
            )
            for i in comps.implied
        ),
        note="Low and high apply the peer minimum and maximum multiple.",
    )
    return peers, summary, implied


def value_ranges(valuation: Valuation) -> tuple[ValueRange, ...]:
    """Low, base, and high value per share for each method, for the range chart."""
    ranges: list[ValueRange] = []
    for label, table, base in (
        ("DCF, Gordon growth (sensitivity grid)", valuation.growth_table, valuation.dcf.gordon),
        ("DCF, exit multiple (sensitivity grid)", valuation.multiple_table, valuation.dcf.exit),
    ):
        cells = [cell for row in table.values for cell in row if cell is not None]
        if cells:
            ranges.append(ValueRange(label, min(cells), base.value_per_share, max(cells)))
    if valuation.comps is not None:
        ranges.extend(
            ValueRange(f"Comps, {implied.label}", implied.low, implied.median, implied.high)
            for implied in valuation.comps.implied
        )
    return tuple(ranges)


def ranges_table(ranges: tuple[ValueRange, ...], share_price: float) -> Table:
    return Table(
        "Value per share by method",
        ("Method", "Low", "Base / median", "High"),
        tuple(
            (r.label, fmt.per_share(r.low), fmt.per_share(r.mid), fmt.per_share(r.high))
            for r in ranges
        ),
        note=f"Input share price: {fmt.per_share(share_price)}.",
    )
