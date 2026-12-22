"""Tests for turning Clicky's string values into Python values."""

from typing import Any

import pytest

from pyclicky import Report
from pyclicky.client import _coerce


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0", 0),
        ("5", 5),
        ("-12", -12),
        ("1733500000", 1733500000),
        # Not canonical integers: left untouched.
        ("00123", "00123"),
        ("+5", "+5"),
        ("-0", "-0"),
        (" 12 ", " 12 "),
        ("1_000", "1_000"),
        ("٣", "٣"),
        ("", ""),
        # Never numbers.
        ("Infinity", "Infinity"),
        ("-inf", "-inf"),
        ("nan", "nan"),
        ("1e5", "1e5"),
        ("12.50", "12.50"),
        ("1.2.3", "1.2.3"),
        ("Chrome 120", "Chrome 120"),
        # Non-strings pass through.
        (7, 7),
        (1.5, 1.5),
        (None, None),
    ],
)
def test_coerce_default(raw: Any, expected: Any) -> None:
    result = _coerce(raw)
    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12.50", 12.5),
        ("-0.5", -0.5),
        ("5", 5),
        ("1e5", "1e5"),
        ("Infinity", "Infinity"),
        ("nan", "nan"),
        (".5", ".5"),
        ("5.", "5."),
    ],
)
def test_coerce_allow_decimal(raw: str, expected: Any) -> None:
    result = _coerce(raw, allow_decimal=True)
    assert result == expected
    assert type(result) is type(expected)


def test_report_item_coercion() -> None:
    report = Report._from_raw(
        {
            "type": "visitors-list",
            "dates": [
                {
                    "date": "2026-07-01,2026-07-31",
                    "items": [
                        {
                            "title": "123",
                            "value": "12.50",
                            "value_percent": "1.5",
                            "time": "1733500000",
                            "zip": "00123",
                            "organization": "Infinity",
                            "os_version": "17.10",
                            "latitude": "45.52",
                        }
                    ],
                }
            ],
        }
    )
    item = report.items[0]
    assert item.title == "123"
    assert item.value == 12.5
    assert item.value_percent == 1.5
    assert item.extra == {
        "time": 1733500000,
        "zip": "00123",
        "organization": "Infinity",
        "os_version": "17.10",
        "latitude": "45.52",
    }
    assert report.dates[0].start.isoformat() == "2026-07-01"
    assert report.dates[0].end.isoformat() == "2026-07-31"
