"""Generate the synthetic EDGAR fixtures used by the tests and the offline demo.

Every company here is fictional and every number is made up. The files only
reproduce the structure of real SEC responses:

* ``company_tickers.json``            like https://www.sec.gov/files/company_tickers.json
* ``companyfacts/CIK##########.json`` like /api/xbrl/companyfacts/ on data.sec.gov
* ``submissions/CIK##########.json``  like /submissions/ on data.sec.gov

The directory layout matches the client's cache layout, so the fixture directory
can be used directly as an offline cache (``--offline --cache-dir tests/fixtures``).

The facts deliberately include the things that make real data awkward: each
10-K repeats prior-year comparatives, one value is restated in a later filing,
the revenue tag changes part way through the history, 10-Q facts share tags with
annual facts, and each peer reports debt, cash, and D&A with different tags.

Run from the repository root to regenerate:

    python tests/fixtures/build_fixtures.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
M = 1_000_000

SYNTHETIC = "synthetic test fixture"


def cik10(cik: int) -> str:
    return f"CIK{cik:010d}"


class FactBook:
    """Accumulates facts in the nested shape of a company facts document."""

    def __init__(self, cik: int, name: str) -> None:
        self.cik = cik
        self.name = name
        self.facts: dict[str, dict[str, Any]] = {"dei": {}, "us-gaap": {}}

    def add(self, taxonomy: str, tag: str, unit: str, entry: dict[str, Any]) -> None:
        concept = self.facts[taxonomy].setdefault(
            tag,
            {
                "label": tag,
                "description": f"Synthetic fixture data for {tag}. Not a real filing.",
                "units": {},
            },
        )
        concept["units"].setdefault(unit, []).append(entry)

    def accession(self, year_filed: int, sequence: int) -> str:
        return f"{self.cik:010d}-{year_filed % 100:02d}-{sequence:06d}"

    def duration(
        self,
        tag: str,
        start: str,
        end: str,
        value: float,
        filing: dict[str, Any],
        unit: str = "USD",
    ) -> None:
        self.add("us-gaap", tag, unit, {"start": start, "end": end, "val": value, **filing})

    def instant(
        self,
        tag: str,
        end: str,
        value: float,
        filing: dict[str, Any],
        unit: str = "USD",
        taxonomy: str = "us-gaap",
    ) -> None:
        self.add(taxonomy, tag, unit, {"end": end, "val": value, **filing})

    def document(self) -> dict[str, Any]:
        return {"cik": self.cik, "entityName": self.name, "facts": self.facts}


def annual_filing(book: FactBook, fiscal_year: int) -> dict[str, Any]:
    return {
        "accn": book.accession(fiscal_year + 1, 10),
        "fy": fiscal_year,
        "fp": "FY",
        "form": "10-K",
        "filed": f"{fiscal_year + 1}-02-20",
    }


def year_bounds(year: int) -> tuple[str, str]:
    return f"{year}-01-01", f"{year}-12-31"


# ----------------------------------------------------------------------------
# Sample Co: the valuation target
# ----------------------------------------------------------------------------

SAMPLE_CIK = 9999999991
SAMPLE_YEARS = (2021, 2022, 2023, 2024, 2025)

# USD millions (shares in millions), one value per fiscal year in SAMPLE_YEARS.
SAMPLE_FLOWS: dict[str, tuple[float, ...]] = {
    "CostOfGoodsAndServicesSold": (480, 528, 580, 630, 690),
    "GrossProfit": (320, 352, 388, 420, 460),
    "OperatingIncomeLoss": (120, 136, 155, 168, 190),
    "DepreciationDepletionAndAmortization": (32, 35, 39, 42, 46),
    "InterestExpense": (10, 10, 11, 12, 12),
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": (
        110,
        126,
        144,
        156,
        178,
    ),
    "IncomeTaxExpenseBenefit": (23.1, 26.46, 30.24, 32.76, 37.38),
    "NetIncomeLoss": (86.9, 99.54, 113.76, 123.24, 140.62),
    "PaymentsToAcquirePropertyPlantAndEquipment": (40, 44, 48, 52, 58),
}
SAMPLE_REVENUE = (800, 880, 968, 1050, 1150)
SAMPLE_BALANCES: dict[str, tuple[float, ...]] = {
    "CashAndCashEquivalentsAtCarryingValue": (90, 100, 120, 135, 150),
    "ShortTermInvestments": (20, 20, 30, 40, 50),
    "AccountsReceivableNetCurrent": (100, 110, 121, 131, 144),
    "InventoryNet": (60, 66, 73, 79, 86),
    "AssetsCurrent": (290, 318, 368, 410, 456),
    "AccountsPayableCurrent": (70, 77, 85, 92, 101),
    "LiabilitiesCurrent": (150, 163, 176, 187, 201),
    "LongTermDebtCurrent": (10, 10, 10, 10, 10),
    "LongTermDebtNoncurrent": (200, 200, 190, 190, 190),
}
SAMPLE_SHARES = 100  # millions, constant

# Operating income for fiscal 2023 as first reported, before the restatement
# that appears in the fiscal 2024 10-K.
SAMPLE_ORIGINAL_2023_OPERATING_INCOME = 153

# The fiscal 2023 10-K tagged revenue as SalesRevenueNet. Later filings use the
# contract revenue tag, so fiscal 2021 exists only under the old tag.
OLD_REVENUE_TAG = "SalesRevenueNet"
NEW_REVENUE_TAG = "RevenueFromContractWithCustomerExcludingAssessedTax"


def build_sample_co() -> FactBook:
    book = FactBook(SAMPLE_CIK, f"Sample Co ({SYNTHETIC})")
    index = {year: i for i, year in enumerate(SAMPLE_YEARS)}

    for filing_year in (2023, 2024, 2025):
        filing = annual_filing(book, filing_year)
        revenue_tag = OLD_REVENUE_TAG if filing_year == 2023 else NEW_REVENUE_TAG

        # Income statement and cash flow: current year plus two comparatives.
        for year in (filing_year - 2, filing_year - 1, filing_year):
            start, end = year_bounds(year)
            i = index[year]
            book.duration(revenue_tag, start, end, SAMPLE_REVENUE[i] * M, filing)
            for tag, series in SAMPLE_FLOWS.items():
                value = series[i]
                if tag == "OperatingIncomeLoss" and year == 2023 and filing_year == 2023:
                    value = SAMPLE_ORIGINAL_2023_OPERATING_INCOME
                book.duration(tag, start, end, round(value * M), filing)
            book.duration(
                "WeightedAverageNumberOfDilutedSharesOutstanding",
                start,
                end,
                SAMPLE_SHARES * M,
                filing,
                unit="shares",
            )

        # Balance sheet: current year end plus one comparative.
        for year in (filing_year - 1, filing_year):
            _, end = year_bounds(year)
            i = index[year]
            for tag, series in SAMPLE_BALANCES.items():
                book.instant(tag, end, series[i] * M, filing)
            book.instant(
                "CommonStockSharesOutstanding", end, SAMPLE_SHARES * M, filing, unit="shares"
            )

        # Cover page share count, dated shortly before the filing.
        book.instant(
            "EntityCommonStockSharesOutstanding",
            f"{filing_year + 1}-02-13",
            SAMPLE_SHARES * M,
            filing,
            unit="shares",
            taxonomy="dei",
        )

    # Quarterly facts from 10-Q filings share the same tags and must be ignored.
    quarters = (
        ("2025-01-01", "2025-03-31", "Q1", "2025-05-02", 270, 31, 140),
        ("2025-04-01", "2025-06-30", "Q2", "2025-08-01", 285, 34, 138),
        ("2025-07-01", "2025-09-30", "Q3", "2025-10-31", 295, 37, 146),
    )
    for sequence, (start, end, fp, filed, revenue, net_income, cash) in enumerate(quarters, 20):
        filing = {
            "accn": book.accession(2025, sequence),
            "fy": 2025,
            "fp": fp,
            "form": "10-Q",
            "filed": filed,
        }
        book.duration(NEW_REVENUE_TAG, start, end, revenue * M, filing)
        book.duration("NetIncomeLoss", start, end, net_income * M, filing)
        book.instant("CashAndCashEquivalentsAtCarryingValue", end, cash * M, filing)
        if fp != "Q1":
            # Year-to-date value, as 10-Q filings also report.
            book.duration(
                NEW_REVENUE_TAG, "2025-01-01", end, {"Q2": 555, "Q3": 850}[fp] * M, filing
            )
    return book


# ----------------------------------------------------------------------------
# Peers: one 10-K each, with different tagging choices
# ----------------------------------------------------------------------------


def build_peer(
    cik: int,
    name: str,
    flows: dict[str, tuple[float, float]],
    balances: dict[str, float],
    shares: float,
) -> FactBook:
    """A peer with a single fiscal 2025 10-K (flows for 2024 and 2025)."""
    book = FactBook(cik, f"{name} ({SYNTHETIC})")
    filing = annual_filing(book, 2025)
    for i, year in enumerate((2024, 2025)):
        start, end = year_bounds(year)
        for tag, series in flows.items():
            book.duration(tag, start, end, round(series[i] * M), filing)
    _, end = year_bounds(2025)
    for tag, value in balances.items():
        book.instant(tag, end, round(value * M), filing)
    book.instant(
        "EntityCommonStockSharesOutstanding",
        "2026-02-13",
        round(shares * M),
        filing,
        unit="shares",
        taxonomy="dei",
    )
    return book


def build_peers() -> list[FactBook]:
    return [
        # D&A split across two tags; total long-term debt reported with its current part.
        build_peer(
            9999999992,
            "Peer One Corp",
            flows={
                "Revenues": (1850, 2000),
                "OperatingIncomeLoss": (270, 300),
                "Depreciation": (46, 50),
                "AmortizationOfIntangibleAssets": (20, 20),
                "NetIncomeLoss": (188, 210),
            },
            balances={
                "CashAndCashEquivalentsAtCarryingValue": 250,
                "LongTermDebt": 400,
                "LongTermDebtCurrent": 50,
            },
            shares=150,
        ),
        # No operating income tag; combined debt and combined cash tags.
        build_peer(
            9999999993,
            "Peer Two Inc",
            flows={
                "RevenueFromContractWithCustomerExcludingAssessedTax": (560, 600),
                "GrossProfit": (222, 240),
                "OperatingExpenses": (160, 170),
                "DepreciationAndAmortization": (23, 25),
                "NetIncomeLoss": (40, 45),
            },
            balances={
                "CashCashEquivalentsAndShortTermInvestments": 80,
                "DebtLongtermAndShorttermCombinedAmount": 120,
            },
            shares=40,
        ),
        # Net loss (P/E is not meaningful); short-term borrowings; noncontrolling interest.
        build_peer(
            9999999994,
            "Peer Three Ltd",
            flows={
                "Revenues": (1400, 1500),
                "OperatingIncomeLoss": (120, 150),
                "DepreciationDepletionAndAmortization": (55, 60),
                "NetIncomeLoss": (10, -20),
            },
            balances={
                "CashAndCashEquivalentsAtCarryingValue": 60,
                "LongTermDebtNoncurrent": 500,
                "ShortTermBorrowings": 30,
                "MinorityInterest": 15,
            },
            shares=80,
        ),
    ]


TICKERS = {
    SAMPLE_CIK: "SAMPLECO",
    9999999992: "PEERONE",
    9999999993: "PEERTWO",
    9999999994: "PEERTHREE",
}


def build_submissions(book: FactBook, annual_years: tuple[int, ...]) -> dict[str, Any]:
    """Minimal submissions document. ``filings.recent`` is column oriented, newest first."""
    recent: dict[str, list[Any]] = {
        "accessionNumber": [],
        "filingDate": [],
        "reportDate": [],
        "form": [],
        "primaryDocument": [],
    }
    ticker = TICKERS[book.cik].lower()
    for year in sorted(annual_years, reverse=True):
        recent["accessionNumber"].append(book.accession(year + 1, 10))
        recent["filingDate"].append(f"{year + 1}-02-20")
        recent["reportDate"].append(f"{year}-12-31")
        recent["form"].append("10-K")
        recent["primaryDocument"].append(f"{ticker}-{year}1231.htm")
    # A current report filed after the latest 10-K, so the newest filing is not annual.
    recent["accessionNumber"].insert(0, book.accession(2026, 15))
    recent["filingDate"].insert(0, "2026-04-28")
    recent["reportDate"].insert(0, "2026-04-28")
    recent["form"].insert(0, "8-K")
    recent["primaryDocument"].insert(0, f"{ticker}-8k.htm")
    return {
        "cik": str(book.cik),
        "entityType": "operating",
        "sic": "9995",
        "sicDescription": "Non-Operating Establishments (synthetic fixture)",
        "name": book.name,
        "tickers": [TICKERS[book.cik]],
        "exchanges": [""],
        "fiscalYearEnd": "1231",
        "filings": {"recent": recent, "files": []},
    }


def write(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")


def main(out_dir: Path = HERE) -> None:
    """Write every fixture file under ``out_dir``."""
    sample = build_sample_co()
    books = [(sample, (2023, 2024, 2025)), *((peer, (2025,)) for peer in build_peers())]
    tickers = {}
    for row, (book, annual_years) in enumerate(books):
        write(out_dir / "companyfacts" / f"{cik10(book.cik)}.json", book.document())
        write(
            out_dir / "submissions" / f"{cik10(book.cik)}.json",
            build_submissions(book, annual_years),
        )
        tickers[str(row)] = {
            "cik_str": book.cik,
            "ticker": TICKERS[book.cik],
            "title": book.name,
        }
    write(out_dir / "company_tickers.json", tickers)


if __name__ == "__main__":
    main()
