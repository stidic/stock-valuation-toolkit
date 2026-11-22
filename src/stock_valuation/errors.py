"""Exception types raised by the package."""

from __future__ import annotations


class EdgarValuationError(Exception):
    """Base class for every error this package raises on purpose."""


class UserAgentError(EdgarValuationError):
    """No SEC User-Agent was configured and a network request was needed."""


class EdgarHTTPError(EdgarValuationError):
    """EDGAR answered with an HTTP status that the client cannot recover from."""

    def __init__(self, status_code: int, url: str, message: str | None = None) -> None:
        self.status_code = status_code
        self.url = url
        super().__init__(message or f"EDGAR returned HTTP {status_code} for {url}")


class EdgarConnectionError(EdgarValuationError):
    """The request failed before a usable response arrived (DNS, TLS, timeout, bad JSON)."""


class OfflineCacheMiss(EdgarValuationError):
    """Offline mode was requested and the resource is not in the cache directory."""


class TickerNotFound(EdgarValuationError):
    """The ticker is not present in the SEC ticker to CIK table."""


class NormalizationError(EdgarValuationError):
    """Company facts could not be turned into annual statements."""


class AssumptionError(EdgarValuationError):
    """A valuation assumption is missing or out of range."""
