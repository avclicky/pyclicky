# Changelog

All notable changes to this project will be documented in this file.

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
