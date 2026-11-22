"""XBRL tag mapping.

Filers choose their own tags within the US GAAP taxonomy, and the same company
often changes tags over time (the 2018 revenue standard moved many filers from
``Revenues`` or ``SalesRevenueNet`` to
``RevenueFromContractWithCustomerExcludingAssessedTax``). Each concept below
lists the tags that are accepted for it, in priority order. The normalizer
resolves the list separately for every fiscal year, so a history that spans a
tag change is stitched together.

Everything here is data. The rules that combine concepts into derived line items
(gross profit from revenue less cost of revenue, total debt from its parts, and
so on) live in :mod:`stock_valuation.normalize`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

PeriodType = Literal["duration", "instant"]

US_GAAP = "us-gaap"
DEI = "dei"


@dataclass(frozen=True)
class Concept:
    """A financial concept and the XBRL tags that can supply it."""

    name: str
    period: PeriodType
    tags: tuple[str, ...]
    unit: str = "USD"
    taxonomy: str = US_GAAP


CONCEPTS: tuple[Concept, ...] = (
    # Income statement
    Concept(
        "revenue",
        "duration",
        (
            "Revenues",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
            "SalesRevenueNet",
            "SalesRevenueGoodsNet",
            "SalesRevenueServicesNet",
        ),
    ),
    Concept(
        "cost_of_revenue",
        "duration",
        ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices"),
    ),
    Concept("gross_profit", "duration", ("GrossProfit",)),
    Concept("operating_expenses", "duration", ("OperatingExpenses",)),
    Concept("costs_and_expenses", "duration", ("CostsAndExpenses",)),
    Concept("operating_income", "duration", ("OperatingIncomeLoss",)),
    Concept(
        "interest_expense",
        "duration",
        (
            "InterestExpense",
            "InterestExpenseNonoperating",
            "InterestExpenseDebt",
            "InterestAndDebtExpense",
        ),
    ),
    Concept(
        "pretax_income",
        "duration",
        (
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
        ),
    ),
    Concept("income_tax_expense", "duration", ("IncomeTaxExpenseBenefit",)),
    Concept(
        "net_income",
        "duration",
        ("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"),
    ),
    Concept(
        "diluted_shares",
        "duration",
        (
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "WeightedAverageNumberOfSharesOutstandingBasic",
        ),
        unit="shares",
    ),
    # Cash flow statement
    Concept(
        "depreciation_amortization",
        "duration",
        (
            "DepreciationDepletionAndAmortization",
            "DepreciationAmortizationAndAccretionNet",
            "DepreciationAndAmortization",
        ),
    ),
    Concept("depreciation", "duration", ("Depreciation",)),
    Concept("amortization", "duration", ("AmortizationOfIntangibleAssets",)),
    Concept(
        "capex",
        "duration",
        (
            "PaymentsToAcquirePropertyPlantAndEquipment",
            "PaymentsToAcquireProductiveAssets",
            "PaymentsToAcquireOtherPropertyPlantAndEquipment",
        ),
    ),
    # Balance sheet
    Concept(
        "cash",
        "instant",
        (
            "CashAndCashEquivalentsAtCarryingValue",
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
            "Cash",
        ),
    ),
    Concept(
        "short_term_investments",
        "instant",
        (
            "ShortTermInvestments",
            "MarketableSecuritiesCurrent",
            "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
        ),
    ),
    Concept(
        "cash_and_short_term_investments",
        "instant",
        ("CashCashEquivalentsAndShortTermInvestments",),
    ),
    Concept(
        "accounts_receivable",
        "instant",
        ("AccountsReceivableNetCurrent", "ReceivablesNetCurrent"),
    ),
    Concept("inventory", "instant", ("InventoryNet",)),
    Concept("current_assets", "instant", ("AssetsCurrent",)),
    Concept(
        "accounts_payable",
        "instant",
        (
            "AccountsPayableCurrent",
            "AccountsPayableTradeCurrent",
            "AccountsPayableAndAccruedLiabilitiesCurrent",
        ),
    ),
    Concept("current_liabilities", "instant", ("LiabilitiesCurrent",)),
    Concept("debt_current", "instant", ("DebtCurrent",)),
    Concept(
        "long_term_debt_current",
        "instant",
        ("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"),
    ),
    Concept(
        "short_term_borrowings",
        "instant",
        ("ShortTermBorrowings", "CommercialPaper"),
    ),
    Concept(
        "long_term_debt_noncurrent",
        "instant",
        (
            "LongTermDebtNoncurrent",
            "LongTermDebtAndCapitalLeaseObligations",
            "LongTermNotesPayable",
        ),
    ),
    Concept("long_term_debt_total", "instant", ("LongTermDebt",)),
    Concept("total_debt_reported", "instant", ("DebtLongtermAndShorttermCombinedAmount",)),
    Concept("noncontrolling_interest", "instant", ("MinorityInterest",)),
    Concept("preferred_equity", "instant", ("PreferredStockValue",)),
    Concept("shares_outstanding", "instant", ("CommonStockSharesOutstanding",), unit="shares"),
)

CONCEPTS_BY_NAME: dict[str, Concept] = {concept.name: concept for concept in CONCEPTS}

# Concepts whose annual duration facts define the fiscal calendar, tried in order.
FISCAL_CALENDAR_ANCHORS: tuple[str, ...] = ("revenue", "net_income", "operating_income")

# Cover page share count. Reported once per filing as of a date shortly before
# the filing date, so it is read as "latest available" rather than per fiscal year.
COVER_SHARES = Concept(
    "cover_shares_outstanding",
    "instant",
    ("EntityCommonStockSharesOutstanding",),
    unit="shares",
    taxonomy=DEI,
)


@dataclass(frozen=True)
class LineItem:
    """One row of the normalized statements and how it is resolved."""

    name: str
    label: str
    unit: str
    rule: str


# Output rows in display order. ``rule`` is the human-readable resolution order
# implemented by ``normalize._resolve_year``; the two are kept side by side on
# purpose and a test checks that every line item here is produced there.
LINE_ITEMS: tuple[LineItem, ...] = (
    LineItem("revenue", "Revenue", "USD", "first reported tag for revenue"),
    LineItem("cost_of_revenue", "Cost of revenue", "USD", "first reported tag for cost_of_revenue"),
    LineItem(
        "gross_profit",
        "Gross profit",
        "USD",
        "GrossProfit; else revenue - cost_of_revenue",
    ),
    LineItem(
        "operating_income",
        "Operating income (EBIT)",
        "USD",
        "OperatingIncomeLoss; else gross_profit - OperatingExpenses; "
        "else revenue - CostsAndExpenses",
    ),
    LineItem(
        "depreciation_amortization",
        "Depreciation and amortization",
        "USD",
        "first reported combined D&A tag; else Depreciation + AmortizationOfIntangibleAssets; "
        "else Depreciation alone",
    ),
    LineItem("ebitda", "EBITDA", "USD", "operating_income + depreciation_amortization"),
    LineItem("interest_expense", "Interest expense", "USD", "first reported tag"),
    LineItem("pretax_income", "Pretax income", "USD", "first reported tag"),
    LineItem("income_tax_expense", "Income tax expense", "USD", "IncomeTaxExpenseBenefit"),
    LineItem("net_income", "Net income", "USD", "first reported tag for net_income"),
    LineItem(
        "diluted_shares",
        "Weighted average diluted shares",
        "shares",
        "diluted weighted average; else basic weighted average",
    ),
    LineItem("capex", "Capital expenditures", "USD", "first reported tag for capex"),
    LineItem(
        "cash_and_investments",
        "Cash and short-term investments",
        "USD",
        "CashCashEquivalentsAndShortTermInvestments; else cash + short_term_investments; else cash",
    ),
    LineItem("accounts_receivable", "Accounts receivable", "USD", "first reported tag"),
    LineItem("inventory", "Inventory", "USD", "InventoryNet"),
    LineItem("current_assets", "Total current assets", "USD", "AssetsCurrent"),
    LineItem("accounts_payable", "Accounts payable", "USD", "first reported tag"),
    LineItem("current_liabilities", "Total current liabilities", "USD", "LiabilitiesCurrent"),
    LineItem(
        "net_working_capital",
        "Operating net working capital",
        "USD",
        "(current_assets - cash_and_investments) - (current_liabilities - short_term_debt); "
        "else accounts_receivable + inventory - accounts_payable",
    ),
    LineItem(
        "short_term_debt",
        "Short-term debt",
        "USD",
        "DebtCurrent; else long_term_debt_current + short_term_borrowings (whichever exist)",
    ),
    LineItem(
        "long_term_debt",
        "Long-term debt",
        "USD",
        "first reported noncurrent debt tag; else LongTermDebt - long_term_debt_current",
    ),
    LineItem(
        "total_debt",
        "Total debt",
        "USD",
        "DebtLongtermAndShorttermCombinedAmount; else short_term_debt + long_term_debt",
    ),
    LineItem("noncontrolling_interest", "Noncontrolling interest", "USD", "MinorityInterest"),
    LineItem("preferred_equity", "Preferred equity", "USD", "PreferredStockValue"),
    LineItem(
        "shares_outstanding",
        "Shares outstanding (balance sheet date)",
        "shares",
        "CommonStockSharesOutstanding",
    ),
)

LINE_ITEMS_BY_NAME: dict[str, LineItem] = {item.name: item for item in LINE_ITEMS}


def qualified(concept: Concept, tag: str) -> str:
    """Return ``taxonomy:Tag``, the form used in provenance strings."""
    return f"{concept.taxonomy}:{tag}"
