"""Entity metadata and filing references from the EDGAR submissions document."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .normalize import ANNUAL_FORMS

ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"


@dataclass(frozen=True)
class FilingRef:
    form: str
    filing_date: str
    report_date: str
    accession_number: str
    primary_document: str
    url: str


@dataclass(frozen=True)
class CompanyProfile:
    cik: int
    name: str
    tickers: tuple[str, ...]
    exchanges: tuple[str, ...]
    sic: str
    sic_description: str
    fiscal_year_end: str
    latest_annual_filing: FilingRef | None


def parse_profile(submissions: Mapping[str, Any]) -> CompanyProfile:
    """Extract the fields this package uses from a submissions document.

    ``filings.recent`` is column oriented: parallel arrays, newest filing first.
    """
    cik = int(submissions.get("cik") or 0)
    return CompanyProfile(
        cik=cik,
        name=str(submissions.get("name") or ""),
        tickers=tuple(submissions.get("tickers") or ()),
        exchanges=tuple(e for e in (submissions.get("exchanges") or ()) if e),
        sic=str(submissions.get("sic") or ""),
        sic_description=str(submissions.get("sicDescription") or ""),
        fiscal_year_end=str(submissions.get("fiscalYearEnd") or ""),
        latest_annual_filing=_latest_annual(cik, submissions),
    )


def _latest_annual(cik: int, submissions: Mapping[str, Any]) -> FilingRef | None:
    recent = (submissions.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    for index, form in enumerate(forms):
        if form not in ANNUAL_FORMS:
            continue

        def column(name: str, index: int = index) -> str:
            values = recent.get(name) or []
            return str(values[index]) if index < len(values) else ""

        accession = column("accessionNumber")
        document = column("primaryDocument")
        return FilingRef(
            form=form,
            filing_date=column("filingDate"),
            report_date=column("reportDate"),
            accession_number=accession,
            primary_document=document,
            url=ARCHIVE_URL.format(
                cik=cik, accession=accession.replace("-", ""), document=document
            ),
        )
    return None


def format_fiscal_year_end(mmdd: str) -> str:
    """Turn ``"1231"`` into ``"12-31"``; return other input unchanged."""
    if len(mmdd) == 4 and mmdd.isdigit():
        return f"{mmdd[:2]}-{mmdd[2:]}"
    return mmdd
