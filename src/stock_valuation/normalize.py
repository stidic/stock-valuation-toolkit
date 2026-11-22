"""Turn an EDGAR company facts document into clean annual statements.

The company facts JSON is a flat dump of every fact a filer has tagged. Three
properties of that dump drive the logic here:

1. The same fact is repeated in every filing that shows it. A 10-K carries two
   or three years of comparatives, so one fiscal year's revenue typically
   appears three times, possibly with different values after a restatement.
2. The ``fy`` and ``fp`` fields describe the filing a fact came from, not the
   period the fact covers. Comparatives in the fiscal 2024 10-K all carry
   ``fy = 2024``. Periods are therefore identified by their ``start`` and
   ``end`` dates and ``fy`` is ignored.
3. Annual and quarterly facts share a tag. Annual values are the ones filed on
   an annual form whose period is about one year long.

Selection rules:

* Only facts from annual forms (10-K, 20-F, 40-F and their amendments) are used.
* Duration facts must span 340 to 380 days, which admits 52 and 53 week years
  and rejects quarters, year-to-date periods, and transition periods.
* When several filings report the same period, the most recently filed value
  wins (so restated figures replace originals). Pass ``restated=False`` to keep
  the value as first reported.
* The fiscal calendar is the set of annual period end dates found for the
  anchor concept (revenue, with fallbacks). Balance sheet facts are matched to
  those end dates exactly.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .errors import NormalizationError
from .tags import (
    CONCEPTS_BY_NAME,
    COVER_SHARES,
    FISCAL_CALENDAR_ANCHORS,
    LINE_ITEMS,
    Concept,
    qualified,
)

ANNUAL_FORMS = frozenset({"10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A"})
MIN_ANNUAL_DAYS = 340
MAX_ANNUAL_DAYS = 380


@dataclass(frozen=True)
class Value:
    """A number and where it came from.

    ``source`` is either a qualified tag such as ``us-gaap:Revenues`` or a string
    beginning with ``derived:`` that spells out the arithmetic.
    """

    amount: float
    source: str

    @property
    def is_derived(self) -> bool:
        return self.source.startswith("derived:")


@dataclass(frozen=True)
class FiscalYear:
    """Normalized line items for one annual period."""

    fiscal_year: int
    period_start: date
    period_end: date
    values: Mapping[str, Value]

    def get(self, item: str) -> float | None:
        value = self.values.get(item)
        return None if value is None else value.amount

    def require(self, item: str) -> float:
        amount = self.get(item)
        if amount is None:
            raise NormalizationError(
                f"{item} is not available for fiscal year {self.fiscal_year} "
                f"(period ending {self.period_end.isoformat()})"
            )
        return amount

    def source(self, item: str) -> str | None:
        value = self.values.get(item)
        return None if value is None else value.source

    @property
    def effective_tax_rate(self) -> float | None:
        tax = self.get("income_tax_expense")
        pretax = self.get("pretax_income")
        if tax is None or pretax is None or pretax <= 0:
            return None
        return tax / pretax


@dataclass(frozen=True)
class Statements:
    """Annual statements for one filer, oldest year first."""

    cik: int
    entity_name: str
    years: tuple[FiscalYear, ...]
    cover_shares: Value | None = None
    cover_shares_date: date | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def latest(self) -> FiscalYear:
        return self.years[-1]

    def last(self, count: int) -> tuple[FiscalYear, ...]:
        return self.years[-count:] if count > 0 else ()

    def series(self, item: str) -> list[float | None]:
        return [year.get(item) for year in self.years]

    def latest_shares(self) -> Value | None:
        """Best available current share count.

        Order: the cover page count (closest to the filing date), then the
        balance sheet count, then the weighted average diluted count.
        """
        if self.cover_shares is not None:
            return self.cover_shares
        for item in ("shares_outstanding", "diluted_shares"):
            value = self.latest.values.get(item)
            if value is not None:
                return value
        return None


# ----------------------------------------------------------------------------
# Fact extraction
# ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Fact:
    """One entry of a ``units`` array in the company facts document."""

    value: float
    end: date
    start: date | None
    form: str
    filed: date
    accession: str

    @property
    def duration_days(self) -> int | None:
        return None if self.start is None else (self.end - self.start).days


def _parse_facts(entries: list[dict[str, Any]]) -> Iterator[Fact]:
    for entry in entries:
        try:
            yield Fact(
                value=float(entry["val"]),
                end=date.fromisoformat(entry["end"]),
                start=date.fromisoformat(entry["start"]) if entry.get("start") else None,
                form=str(entry.get("form", "")),
                filed=date.fromisoformat(entry["filed"]),
                accession=str(entry.get("accn", "")),
            )
        except (KeyError, TypeError, ValueError):
            # A malformed entry is skipped rather than failing the whole filer.
            continue


class FactIndex:
    """Lookup of annual facts by tag and period end date."""

    def __init__(self, company_facts: Mapping[str, Any], *, restated: bool = True) -> None:
        self._facts: Mapping[str, Any] = company_facts.get("facts") or {}
        self._restated = restated

    def _entries(self, taxonomy: str, tag: str, unit: str) -> list[Fact]:
        units = self._facts.get(taxonomy, {}).get(tag, {}).get("units", {})
        return list(_parse_facts(units.get(unit, [])))

    def _pick(self, candidates: list[Fact]) -> dict[date, Fact]:
        """Keep one fact per period end: latest filed if ``restated``, else earliest."""
        chosen: dict[date, Fact] = {}
        for fact in candidates:
            current = chosen.get(fact.end)
            if current is None:
                chosen[fact.end] = fact
                continue
            newer = (fact.filed, fact.accession) > (current.filed, current.accession)
            if newer == self._restated:
                chosen[fact.end] = fact
        return chosen

    def annual_durations(self, taxonomy: str, tag: str, unit: str) -> dict[date, Fact]:
        """Annual-form facts spanning about one year, keyed by period end."""
        candidates = [
            fact
            for fact in self._entries(taxonomy, tag, unit)
            if fact.form in ANNUAL_FORMS
            and fact.duration_days is not None
            and MIN_ANNUAL_DAYS <= fact.duration_days <= MAX_ANNUAL_DAYS
        ]
        return self._pick(candidates)

    def annual_instants(self, taxonomy: str, tag: str, unit: str) -> dict[date, Fact]:
        """Annual-form point-in-time facts, keyed by date."""
        candidates = [
            fact
            for fact in self._entries(taxonomy, tag, unit)
            if fact.form in ANNUAL_FORMS and fact.start is None
        ]
        return self._pick(candidates)

    def for_concept(self, concept: Concept) -> list[tuple[str, dict[date, Fact]]]:
        """Facts for every tag of ``concept`` in priority order."""
        getter = self.annual_durations if concept.period == "duration" else self.annual_instants
        return [
            (qualified(concept, tag), getter(concept.taxonomy, tag, concept.unit))
            for tag in concept.tags
        ]

    def latest_instant(self, concept: Concept) -> tuple[str, Fact] | None:
        """Most recent point-in-time fact for ``concept`` from any form."""
        best: tuple[str, Fact] | None = None
        for tag in concept.tags:
            for fact in self._entries(concept.taxonomy, tag, concept.unit):
                if fact.start is not None:
                    continue
                if best is None or (fact.end, fact.filed) > (best[1].end, best[1].filed):
                    best = (qualified(concept, tag), fact)
        return best


# ----------------------------------------------------------------------------
# Fiscal calendar
# ----------------------------------------------------------------------------


def fiscal_year_label(period_end: date) -> int:
    """Label a fiscal year by the calendar year in which it ends.

    Periods ending in the first seven days of January are assigned to the prior
    year, so a 52/53 week calendar that drifts across New Year (ending
    2022-01-01, then 2022-12-31) does not produce two fiscal years with the same
    label. Filers name their own fiscal years inconsistently (a year ending in
    late January is "fiscal 2023" at some retailers and "fiscal 2022" at
    others), so the label is only a convenience; ``period_end`` is authoritative.
    """
    return (period_end - timedelta(days=7)).year


def _fiscal_periods(index: FactIndex) -> dict[date, date]:
    """Map each fiscal period end to its start, using the first anchor concept with data."""
    for anchor in FISCAL_CALENDAR_ANCHORS:
        periods: dict[date, date] = {}
        for _, facts in index.for_concept(CONCEPTS_BY_NAME[anchor]):
            for end, fact in facts.items():
                if fact.start is not None:
                    periods.setdefault(end, fact.start)
        if periods:
            return periods
    return {}


# ----------------------------------------------------------------------------
# Line item resolution
# ----------------------------------------------------------------------------

Lookup = Callable[[str], Value | None]


def _derived(expression: str, amount: float) -> Value:
    return Value(amount, f"derived: {expression}")


def _resolve_year(raw: Lookup) -> dict[str, Value]:
    """Apply the fallback rules for one fiscal year.

    ``raw(name)`` returns the first reported tag for a concept in
    :data:`stock_valuation.tags.CONCEPTS`, or ``None``. The order of the checks
    in each block below is the fallback order documented in
    :data:`stock_valuation.tags.LINE_ITEMS`.
    """
    out: dict[str, Value] = {}

    def put(name: str, value: Value | None) -> Value | None:
        if value is not None:
            out[name] = value
        return value

    # Items taken directly from the first reported tag.
    for name in (
        "cost_of_revenue",
        "interest_expense",
        "pretax_income",
        "income_tax_expense",
        "net_income",
        "diluted_shares",
        "capex",
        "accounts_receivable",
        "inventory",
        "current_assets",
        "accounts_payable",
        "current_liabilities",
        "noncontrolling_interest",
        "preferred_equity",
        "shares_outstanding",
    ):
        put(name, raw(name))

    revenue = put("revenue", raw("revenue"))
    cost_of_revenue = out.get("cost_of_revenue")

    # Gross profit: reported, else revenue less cost of revenue.
    gross_profit = raw("gross_profit")
    if gross_profit is None and revenue and cost_of_revenue:
        gross_profit = _derived(
            "revenue - cost_of_revenue", revenue.amount - cost_of_revenue.amount
        )
    put("gross_profit", gross_profit)

    # Operating income: reported, else gross profit less operating expenses,
    # else revenue less total costs and expenses.
    operating_income = raw("operating_income")
    operating_expenses = raw("operating_expenses")
    costs_and_expenses = raw("costs_and_expenses")
    if operating_income is None and gross_profit and operating_expenses:
        operating_income = _derived(
            "gross_profit - OperatingExpenses", gross_profit.amount - operating_expenses.amount
        )
    if operating_income is None and revenue and costs_and_expenses:
        operating_income = _derived(
            "revenue - CostsAndExpenses", revenue.amount - costs_and_expenses.amount
        )
    put("operating_income", operating_income)

    # D&A: a combined tag, else depreciation plus amortization, else depreciation.
    da = raw("depreciation_amortization")
    depreciation = raw("depreciation")
    amortization = raw("amortization")
    if da is None and depreciation and amortization:
        da = _derived(
            "Depreciation + AmortizationOfIntangibleAssets",
            depreciation.amount + amortization.amount,
        )
    if da is None:
        da = depreciation
    put("depreciation_amortization", da)

    if operating_income and da:
        put(
            "ebitda",
            _derived(
                "operating_income + depreciation_amortization",
                operating_income.amount + da.amount,
            ),
        )

    # Cash and short-term investments: combined tag, else the sum, else cash.
    cash_total = raw("cash_and_short_term_investments")
    cash = raw("cash")
    investments = raw("short_term_investments")
    if cash_total is None and cash and investments:
        cash_total = _derived("cash + short_term_investments", cash.amount + investments.amount)
    if cash_total is None:
        cash_total = cash
    put("cash_and_investments", cash_total)

    # Short-term debt: DebtCurrent, else current maturities plus short-term borrowings.
    short_term_debt = raw("debt_current")
    current_maturities = raw("long_term_debt_current")
    borrowings = raw("short_term_borrowings")
    if short_term_debt is None:
        if current_maturities and borrowings:
            short_term_debt = _derived(
                "long_term_debt_current + short_term_borrowings",
                current_maturities.amount + borrowings.amount,
            )
        else:
            short_term_debt = current_maturities or borrowings
    put("short_term_debt", short_term_debt)

    # Long-term debt (noncurrent): reported, else total long-term debt less the
    # current portion.
    long_term_debt = raw("long_term_debt_noncurrent")
    long_term_total = raw("long_term_debt_total")
    if long_term_debt is None and long_term_total:
        if current_maturities:
            long_term_debt = _derived(
                "LongTermDebt - long_term_debt_current",
                long_term_total.amount - current_maturities.amount,
            )
        else:
            long_term_debt = long_term_total
    put("long_term_debt", long_term_debt)

    # Total debt: combined tag, else the sum of whichever parts exist.
    total_debt = raw("total_debt_reported")
    if total_debt is None:
        if short_term_debt and long_term_debt:
            total_debt = _derived(
                "short_term_debt + long_term_debt",
                short_term_debt.amount + long_term_debt.amount,
            )
        elif long_term_debt:
            total_debt = _derived("long_term_debt (no short-term debt tag)", long_term_debt.amount)
        elif short_term_debt:
            total_debt = _derived("short_term_debt (no long-term debt tag)", short_term_debt.amount)
    put("total_debt", total_debt)

    # Operating net working capital: non-cash current assets less non-debt
    # current liabilities, else the three-account approximation.
    current_assets = out.get("current_assets")
    current_liabilities = out.get("current_liabilities")
    receivables = out.get("accounts_receivable")
    payables = out.get("accounts_payable")
    inventory = out.get("inventory")
    if current_assets and current_liabilities and cash_total:
        debt_in_current = short_term_debt.amount if short_term_debt else 0.0
        put(
            "net_working_capital",
            _derived(
                "(current_assets - cash_and_investments) - (current_liabilities - short_term_debt)",
                (current_assets.amount - cash_total.amount)
                - (current_liabilities.amount - debt_in_current),
            ),
        )
    elif receivables and payables:
        put(
            "net_working_capital",
            _derived(
                "accounts_receivable + inventory - accounts_payable",
                receivables.amount + (inventory.amount if inventory else 0.0) - payables.amount,
            ),
        )

    return out


# ----------------------------------------------------------------------------
# Public entry point
# ----------------------------------------------------------------------------


def build_statements(
    company_facts: Mapping[str, Any],
    *,
    max_years: int | None = None,
    restated: bool = True,
) -> Statements:
    """Build annual statements from a company facts document.

    Parameters
    ----------
    company_facts:
        Parsed JSON from ``/api/xbrl/companyfacts/CIK##########.json``.
    max_years:
        Keep only the most recent ``max_years`` fiscal years.
    restated:
        Use the most recently filed value for each period (default) or the
        value as originally reported.
    """
    index = FactIndex(company_facts, restated=restated)
    entity_name = str(company_facts.get("entityName") or "")
    cik = int(company_facts.get("cik") or 0)

    periods = _fiscal_periods(index)
    if not periods:
        raise NormalizationError(
            f"no annual US GAAP facts in USD were found for {entity_name or cik}. "
            "Filers that report under IFRS or in another currency are not supported."
        )

    concept_facts = {name: index.for_concept(concept) for name, concept in CONCEPTS_BY_NAME.items()}

    years: list[FiscalYear] = []
    for period_end in sorted(periods):

        def raw(name: str, period_end: date = period_end) -> Value | None:
            for source, facts in concept_facts[name]:
                fact = facts.get(period_end)
                if fact is not None:
                    return Value(fact.value, source)
            return None

        years.append(
            FiscalYear(
                fiscal_year=fiscal_year_label(period_end),
                period_start=periods[period_end],
                period_end=period_end,
                values=_resolve_year(raw),
            )
        )

    if max_years is not None:
        years = years[-max_years:]

    cover = index.latest_instant(COVER_SHARES)
    cover_value = Value(cover[1].value, cover[0]) if cover else None
    cover_date = cover[1].end if cover else None

    return Statements(
        cik=cik,
        entity_name=entity_name,
        years=tuple(years),
        cover_shares=cover_value,
        cover_shares_date=cover_date,
        warnings=tuple(_collect_warnings(years[-1])),
    )


# Line items the valuation needs from the latest fiscal year.
_REQUIRED_FOR_VALUATION = ("revenue", "operating_income", "depreciation_amortization", "capex")


def _collect_warnings(latest: FiscalYear) -> list[str]:
    warnings = [
        f"{item} was not found for fiscal year {latest.fiscal_year}; "
        "the related assumption must be supplied by hand"
        for item in _REQUIRED_FOR_VALUATION
        if item not in latest.values
    ]
    if "total_debt" not in latest.values:
        warnings.append(
            f"no debt tags were found for fiscal year {latest.fiscal_year}; debt is treated as zero"
        )
    if "cash_and_investments" not in latest.values:
        warnings.append(
            f"no cash tags were found for fiscal year {latest.fiscal_year}; cash is treated as zero"
        )
    return warnings


def line_item_names() -> tuple[str, ...]:
    return tuple(item.name for item in LINE_ITEMS)
