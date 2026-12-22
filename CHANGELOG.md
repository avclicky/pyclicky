# Changelog

All notable changes to this project will be documented in this file.

## 0.4.0 — 2026-12-21

### Added

- `query_many()` fetches several report types in one API request and returns
  them as a dict keyed by type
- Convenience methods for the remaining tally reports: `visitors_unique()`,
  `visitors_new()`, `actions_pageviews()`, `actions_downloads()`,
  `actions_outbounds()`, `actions_clicks()`, `actions_average()`,
  `time_average()` and `bounce_rate()`

### Fixed

- An error reported in any element of a response is now raised, not only one
  in the first element

## 0.3.2 — 2026-12-21

### Fixed

- Response values are converted to numbers only when they are unambiguously
  numeric. Text such as `"00123"`, `"Infinity"`, `"1e5"` and `"1_000"` is no
  longer turned into a number
- Package metadata: Python 3.11 is the minimum supported version (3.10 never
  worked), and the license classifier no longer contradicts the Apache-2.0
  license

### Changed

- Decimal strings in `ReportItem.extra` (for example `"45.52"`) are now left
  as strings; only whole numbers are converted there. `ReportItem.value`
  still converts decimals

### Added

- `py.typed` marker, so type checkers use the package's annotations

## 0.3.1 — 2026-12-21

### Fixed

- The example script (`usage.py`) is no longer installed as a top-level
  `usage` module; it now lives in `examples/`
- The sitekey can no longer leak through exception messages or chained
  aiohttp exceptions
- All request failures now raise `ClickyAPIError` subclasses: timeouts and
  aiohttp errors raise `ConnectionError`; unexpected HTTP statuses, non-JSON
  bodies, and malformed payloads raise `ClickyAPIError`
- `timeout` is now applied per request, so it also works with an externally
  supplied session
- A client that owns its session can be entered with `async with` more than
  once
- An empty `value_percent` is parsed as `None` instead of raising

## 0.3.0 — 2026-08-04

### Changed

- Parse API responses internally and expose via dataclasses

## 0.2.0 — 2026-07-30

### Added

- Increase granularity of API exceptions

## 0.1.1 — 2026-07-22

### Fixed

- Don't mask ClickyAPIError

## 0.1.0 — 2026-07-21

- Initial version.
