from datetime import date, datetime, timedelta, timezone

import pytest

from mspcore import (
    UTC,
    ConfigurationError,
    ValidationError,
    ensure_aware,
    format_datetime,
    get_timezone,
    parse_date,
    parse_datetime,
    to_utc,
    utcnow,
)

PLUS10 = timezone(timedelta(hours=10))
MINUS0130 = timezone(-timedelta(hours=1, minutes=30))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-03-01T10:15:00Z", datetime(2026, 3, 1, 10, 15, tzinfo=UTC)),
        ("2026-03-01T10:15:00.1234567Z", datetime(2026, 3, 1, 10, 15, 0, 123456, tzinfo=UTC)),
        ("2026-03-01T10:15:00.5z", datetime(2026, 3, 1, 10, 15, 0, 500000, tzinfo=UTC)),
        ("2026-03-01 10:15", datetime(2026, 3, 1, 10, 15, tzinfo=UTC)),
        ("2026-03-01T10:15:00+10:00", datetime(2026, 3, 1, 10, 15, tzinfo=PLUS10)),
        ("2026-03-01T10:15:00+1000", datetime(2026, 3, 1, 10, 15, tzinfo=PLUS10)),
        (
            "2026-03-01T10:15:00-05",
            datetime(2026, 3, 1, 10, 15, tzinfo=timezone(timedelta(hours=-5))),
        ),
        ("2026-03-01", datetime(2026, 3, 1, tzinfo=UTC)),
        (1767225600, datetime(2026, 1, 1, tzinfo=UTC)),
        (1767225600000, datetime(2026, 1, 1, tzinfo=UTC)),
        (1767225600.5, datetime(2026, 1, 1, 0, 0, 0, 500000, tzinfo=UTC)),
        ("1767225600000", datetime(2026, 1, 1, tzinfo=UTC)),
        ("/Date(1767225600000)/", datetime(2026, 1, 1, tzinfo=UTC)),
        ("/Date(1767225600000+1000)/", datetime(2026, 1, 1, 10, tzinfo=PLUS10)),
        ("/Date(1767225600000-0130)/", datetime(2025, 12, 31, 22, 30, tzinfo=MINUS0130)),
        (datetime(2026, 1, 1), datetime(2026, 1, 1, tzinfo=UTC)),
        (date(2026, 1, 1), datetime(2026, 1, 1, tzinfo=UTC)),
    ],
)
def test_parse_datetime(value: object, expected: datetime) -> None:
    result = parse_datetime(value)
    assert result == expected
    assert result is not None and result.utcoffset() == expected.utcoffset()


@pytest.mark.parametrize("value", [None, "", "  "])
def test_parse_datetime_empty(value: object) -> None:
    assert parse_datetime(value) is None


@pytest.mark.parametrize("value", ["yesterday", "2026-13-01", True, [1], "2026"])
def test_parse_datetime_garbage(value: object) -> None:
    assert parse_datetime(value) is None
    with pytest.raises(ValidationError):
        parse_datetime(value, strict=True)


def test_default_tz() -> None:
    result = parse_datetime("2026-01-01T09:00:00", default_tz=PLUS10)
    assert result == datetime(2025, 12, 31, 23, tzinfo=UTC)


def test_parse_date() -> None:
    assert parse_date("2026-02-03T23:00:00-05:00") == date(2026, 2, 3)
    assert parse_date(date(2026, 1, 1)) == date(2026, 1, 1)
    assert parse_date(None) is None
    assert parse_date("nope") is None


def test_timezone_helpers() -> None:
    assert get_timezone(None) is UTC
    assert get_timezone("utc") is UTC
    assert get_timezone(PLUS10) is PLUS10
    with pytest.raises(ConfigurationError):
        get_timezone("Not/AZone")
    naive = datetime(2026, 1, 1, 12)
    assert ensure_aware(naive).tzinfo is UTC
    assert ensure_aware(naive, PLUS10).utcoffset() == timedelta(hours=10)
    aware = datetime(2026, 1, 1, tzinfo=PLUS10)
    assert ensure_aware(aware) is aware
    assert to_utc(aware) == datetime(2025, 12, 31, 14, tzinfo=UTC)
    assert to_utc(aware).tzinfo is UTC
    assert utcnow().tzinfo is UTC


def test_named_timezone() -> None:
    try:
        tz = get_timezone("Australia/Sydney")
    except ConfigurationError:
        pytest.skip("no IANA tz database (install tzdata)")
    assert datetime(2026, 1, 1, tzinfo=tz).utcoffset() == timedelta(hours=11)


def test_format_datetime() -> None:
    assert format_datetime(datetime(2026, 1, 1, 10, tzinfo=PLUS10)) == "2026-01-01T00:00:00Z"
    stamp = datetime(2026, 1, 1, 0, 0, 0, 1500)
    assert format_datetime(stamp, timespec="milliseconds") == "2026-01-01T00:00:00.001Z"
