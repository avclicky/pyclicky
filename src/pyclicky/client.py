"""Async client for the Clicky Web Analytics API."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from types import TracebackType
from typing import Any, Optional, Self, Type
from urllib.parse import quote, quote_plus

import aiohttp

from .exceptions import (
    ClickyAPIError,
    AuthenticationError,
    InvalidEndpoint,
    ConnectionError,
    ServiceUnavailable,
)


def _serialize(value: Any) -> str | int | float:
    """Convert Python objects into Clicky API query parameters."""

    if isinstance(value, StrEnum):
        return value

    if isinstance(value, datetime):
        return value.date().isoformat()

    if isinstance(value, date):
        return value.isoformat()

    if isinstance(value, bool):
        return "1" if value else "0"

    if isinstance(value, (str, int, float)):
        return value

    raise TypeError(f"Unsupported query parameter type: {type(value).__name__}")


# Canonical integers only: no sign prefix other than "-", no leading zeros, no
# whitespace or underscores. Converting these and back yields the same string.
_INT_RE = re.compile(r"0|-?[1-9][0-9]*", re.ASCII)
_DECIMAL_RE = re.compile(r"-?[0-9]+\.[0-9]+", re.ASCII)


def _coerce(value: Any, *, allow_decimal: bool = False) -> Any:
    """
    Turn Clicky's stringly-typed numbers into real Python numbers.

    Only strings that are unambiguously numeric are converted, so free text
    such as "00123", "Infinity", "1e5" or "1_000" is returned unchanged.
    Decimals ("12.50") are converted only when `allow_decimal` is set, because
    that conversion is lossy for text that merely looks numeric ("17.10").
    """

    if not isinstance(value, str):
        return value

    if _INT_RE.fullmatch(value):
        return int(value)

    if allow_decimal and _DECIMAL_RE.fullmatch(value):
        return float(value)

    return value


def _to_float(value: Any) -> float | None:
    """Parse an optional numeric field, treating missing/empty as None."""

    if value is None or value == "":
        return None

    return float(value)


@dataclass(frozen=True, slots=True)
class ReportItem:
    """A single row within a date bucket (one page, one country, one goal, ...)."""

    title: str | None
    value: Any
    value_percent: float | None = None
    url: str | None = None
    stats_url: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def _from_raw(cls, raw: dict[str, Any]) -> Self:
        known = {"title", "value", "value_percent", "url", "stats_url"}
        return cls(
            title=raw.get("title"),
            value=_coerce(raw.get("value"), allow_decimal=True),
            value_percent=_to_float(raw.get("value_percent")),
            url=raw.get("url"),
            stats_url=raw.get("stats_url"),
            extra={k: _coerce(v) for k, v in raw.items() if k not in known},
        )


@dataclass(frozen=True, slots=True)
class ReportDate:
    """All items Clicky returned for a single day, or a whole date range."""

    start: date
    end: date
    items: list[ReportItem]

    @classmethod
    def _from_raw(cls, raw: dict[str, Any]) -> Self:
        start_str, _, end_str = raw["date"].partition(",")
        start = datetime.strptime(start_str, "%Y-%m-%d").date()
        end = datetime.strptime(end_str, "%Y-%m-%d").date() if end_str else start

        return cls(
            start=start,
            end=end,
            items=[ReportItem._from_raw(item) for item in raw.get("items", [])],
        )

    @property
    def date(self) -> date:
        """Convenience accessor for the common case where start == end."""
        return self.start


@dataclass(frozen=True, slots=True)
class Report:
    """A fully-parsed Clicky report, independent of the API's nested wire format."""

    type: str
    dates: list[ReportDate]

    @classmethod
    def _from_raw(cls, raw: dict[str, Any]) -> Self:
        return cls(
            type=raw["type"],
            dates=[ReportDate._from_raw(d) for d in raw.get("dates", [])],
        )

    @property
    def items(self) -> list[ReportItem]:
        """Items for the (common) single-date case, without digging into `.dates`."""
        return self.dates[0].items if self.dates else []

    @property
    def value(self) -> Any:
        """The single value for tally-style reports (visitors, actions, ...)."""
        items = self.items
        return items[0].value if items else None


class ClickyClient:
    BASE_URL = "https://api.clicky.com/api/stats/4"

    def __init__(
        self,
        site_id: str | int,
        sitekey: str,
        *,
        session: aiohttp.ClientSession | None = None,
        timeout: float = 30,
    ) -> None:
        self.site_id = str(site_id)
        self.sitekey = sitekey

        self._external_session = session is not None
        self._session = session
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    async def __aenter__(self) -> Self:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        return self

    async def __aexit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> None:
        if not self._external_session and self._session:
            await self._session.close()
            # Drop the closed session so the client can be entered again.
            self._session = None

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError(
                "ClientSession not initialized. "
                "Use 'async with ClickyClient(...)' or pass a session."
            )
        return self._session

    def _redact(self, message: str) -> str:
        """Strip the sitekey from text that may contain the request URL."""

        for secret in {self.sitekey, quote(self.sitekey), quote_plus(self.sitekey)}:
            if secret:
                message = message.replace(secret, "***")
        return message

    async def _request(self, report_type: str, params: dict[str, Any]) -> list[Any]:
        """
        Perform one API request and return the raw list of report payloads.

        Raises a `ClickyAPIError` (or subclass) for every kind of failure:
        network errors, HTTP errors, non-JSON bodies, unexpected shapes, and
        errors Clicky reports inside the payload.
        """

        query: dict[str, Any] = {
            "site_id": self.site_id,
            "sitekey": self.sitekey,
            "type": report_type,
            "output": "json",
        }
        query.update(
            {
                key: _serialize(value)
                for key, value in params.items()
                if value is not None
            }
        )

        # The sitekey travels in the query string, so aiohttp exceptions (whose
        # messages and request_info can include the full URL) must never reach
        # the caller. Everything raised from here is a ClickyAPIError with a
        # redacted message, and `from None` keeps the original out of tracebacks.
        try:
            async with self.session.get(
                self.BASE_URL, params=query, timeout=self._timeout
            ) as resp:
                # Clicky's API does not change HTTP status codes explicitly, but
                # their server infrastructure can produce 503s.
                if resp.status == 503:
                    raise ServiceUnavailable()

                if resp.status == 404:
                    raise InvalidEndpoint()

                if resp.status >= 400:
                    raise ClickyAPIError(f"Unexpected HTTP status {resp.status}")

                data = await resp.json(content_type=None)
        except TimeoutError:
            raise ConnectionError("Request to the Clicky API timed out") from None
        except aiohttp.ClientError as e:
            raise ConnectionError(self._redact(f"{type(e).__name__}: {e}")) from None
        except ValueError:
            # json.JSONDecodeError / UnicodeDecodeError: e.g. an HTML error page.
            raise ClickyAPIError("Response was not valid JSON") from None

        if (
            not isinstance(data, list)
            or not data
            or not all(isinstance(payload, dict) for payload in data)
        ):
            raise ClickyAPIError(f"Unexpected response payload: {data!r}")

        # Clicky returns API errors inside the JSON payload.
        for payload in data:
            if "error" in payload:
                if payload["error"] == "Invalid sitekey.":
                    raise AuthenticationError()

                raise ClickyAPIError(payload["error"])

        return data

    @staticmethod
    def _parse(payload: dict[str, Any]) -> Report:
        try:
            return Report._from_raw(payload)
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            raise ClickyAPIError(
                f"Malformed response payload ({type(e).__name__}: {e})"
            ) from e

    async def query(
        self,
        report_type: str,
        **params: Any,
    ) -> Report:
        """
        Generic API request, returning a typed `Report` rather than Clicky's
        raw `[{"type": ..., "dates": [{"date": ..., "items": [...]}]}]` payload.

        Example:
            report = await client.query("visitors", date="today")
            report.value          # tally reports
            report.items          # list-style reports

        To fetch several report types in one request, use `query_many()`.
        """

        data = await self._request(report_type, params)
        return self._parse(data[0])

    async def query_many(
        self,
        report_types: Iterable[str],
        **params: Any,
    ) -> dict[str, Report]:
        """
        Fetch several report types in a single API request.

        Returns a dict keyed by report type, in the order requested. The same
        `params` (date, limit, ...) apply to every type.

        Example:
            reports = await client.query_many(
                ["visitors", "actions", "bounce-rate"], date="today"
            )
            reports["visitors"].value

        Note: Clicky does not reject unknown type names. A misspelled type
        comes back as a report with a value of 0.
        """

        if isinstance(report_types, str):
            raise TypeError("report_types must be an iterable of strings, not a str")

        # dict.fromkeys de-duplicates while keeping the requested order.
        types = list(dict.fromkeys(report_types))
        if not types:
            raise ValueError("report_types must not be empty")

        for report_type in types:
            if (
                not isinstance(report_type, str)
                or not report_type
                or "," in report_type
                or report_type != report_type.strip()
            ):
                raise ValueError(f"Invalid report type: {report_type!r}")

        data = await self._request(",".join(types), params)

        reports: dict[str, Report] = {}
        for payload in data:
            report = self._parse(payload)
            reports.setdefault(report.type, report)

        missing = [t for t in types if t not in reports]
        if missing:
            raise ClickyAPIError(
                f"Response is missing report type(s): {', '.join(missing)}"
            )

        return {t: reports[t] for t in types}

    # ------------------------------------------------------------------
    # Convenience helpers
    # ------------------------------------------------------------------

    async def visitors(self, **kwargs: Any) -> Report:
        return await self.query("visitors", **kwargs)

    async def visitors_unique(self, **kwargs: Any) -> Report:
        return await self.query("visitors-unique", **kwargs)

    async def visitors_new(self, **kwargs: Any) -> Report:
        return await self.query("visitors-new", **kwargs)

    async def actions(self, **kwargs: Any) -> Report:
        return await self.query("actions", **kwargs)

    async def actions_pageviews(self, **kwargs: Any) -> Report:
        return await self.query("actions-pageviews", **kwargs)

    async def actions_downloads(self, **kwargs: Any) -> Report:
        return await self.query("actions-downloads", **kwargs)

    async def actions_outbounds(self, **kwargs: Any) -> Report:
        return await self.query("actions-outbounds", **kwargs)

    async def actions_clicks(self, **kwargs: Any) -> Report:
        return await self.query("actions-clicks", **kwargs)

    async def actions_average(self, **kwargs: Any) -> Report:
        return await self.query("actions-average", **kwargs)

    async def time_average(self, **kwargs: Any) -> Report:
        return await self.query("time-average", **kwargs)

    async def bounce_rate(self, **kwargs: Any) -> Report:
        return await self.query("bounce-rate", **kwargs)

    async def pages(self, **kwargs: Any) -> Report:
        return await self.query("pages", **kwargs)

    async def downloads(self, **kwargs: Any) -> Report:
        return await self.query("downloads", **kwargs)

    async def searches(self, **kwargs: Any) -> Report:
        return await self.query("searches", **kwargs)

    async def links(self, **kwargs: Any) -> Report:
        return await self.query("links", **kwargs)

    async def countries(self, **kwargs: Any) -> Report:
        return await self.query("countries", **kwargs)

    async def time_total(self, **kwargs: Any) -> Report:
        return await self.query("time-total", **kwargs)

    async def visitors_list(self, **kwargs: Any) -> Report:
        return await self.query("visitors-list", **kwargs)

    async def visitors_online(self, **kwargs: Any) -> Report:
        return await self.query("visitors-online", **kwargs)

    async def actions_list(self, **kwargs: Any) -> Report:
        return await self.query("actions-list", **kwargs)

    async def goals(self, **kwargs: Any) -> Report:
        return await self.query("goals", **kwargs)
