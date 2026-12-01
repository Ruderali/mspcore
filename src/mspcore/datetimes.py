"""Datetime and timezone helpers that cope with what MSP APIs actually send.

Accepted by :func:`parse_datetime`:

* ISO 8601 with ``Z``, ``+hh:mm``, ``+hhmm`` or no offset; ``T`` or space separator;
  any number of fractional digits (``.1234567`` from .NET is fine on Python 3.9).
* A bare date (``2026-01-31``), read as midnight.
* Epoch seconds or milliseconds, as numbers or digit strings.
* .NET JSON dates: ``/Date(1700000000000)/`` and ``/Date(1700000000000+1000)/``.
* ``datetime`` objects (made timezone-aware).

Naive values are assumed to be in ``default_tz`` (UTC unless told otherwise).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Optional, Union

from .exceptions import ConfigurationError, ValidationError

__all__ = [
    "UTC",
    "get_timezone",
    "ensure_aware",
    "to_utc",
    "utcnow",
    "parse_datetime",
    "parse_date",
    "format_datetime",
]

UTC = timezone.utc

TzLike = Union[tzinfo, str, None]

_ISO_RE = re.compile(
    r"""^\s*
    (?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})
    (?:[T\s](?P<hour>\d{2}):(?P<minute>\d{2})
        (?::(?P<second>\d{2})(?:[.,](?P<fraction>\d+))?)?
    )?
    \s*(?P<tz>Z|z|[+-]\d{2}(?::?\d{2})?)?
    \s*$""",
    re.VERBOSE,
)
_DOTNET_RE = re.compile(r"^/Date\((?P<ms>-?\d+)(?P<offset>[+-]\d{4})?\)/$")
# Epoch values above this are taken to be milliseconds (year 5138 in seconds).
_MS_THRESHOLD = 10**11


def get_timezone(tz: TzLike) -> tzinfo:
    """Return a ``tzinfo`` for an IANA name (``"Australia/Sydney"``), ``"UTC"`` or a tzinfo.

    On Windows, IANA names need the ``tzdata`` package installed.

    Raises:
        ConfigurationError: If the name is unknown.
    """
    if tz is None:
        return UTC
    if isinstance(tz, tzinfo):
        return tz
    if tz.upper() in ("UTC", "Z", "ETC/UTC"):
        return UTC
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    except ImportError:  # pragma: no cover - zoneinfo is stdlib on 3.9+
        raise ConfigurationError("zoneinfo is unavailable") from None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigurationError(
            f"Unknown timezone {tz!r} (on Windows, `pip install tzdata`)"
        ) from exc


def ensure_aware(value: datetime, tz: TzLike = UTC) -> datetime:
    """Attach ``tz`` to a naive datetime; leave aware ones unchanged."""
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        return value.replace(tzinfo=get_timezone(tz))
    return value


def to_utc(value: datetime, assume_tz: TzLike = UTC) -> datetime:
    """Convert to UTC (naive values are first read as ``assume_tz``)."""
    return ensure_aware(value, assume_tz).astimezone(UTC)


def utcnow() -> datetime:
    """The current time as an aware UTC datetime."""
    return datetime.now(UTC)


def _from_epoch(number: float) -> datetime:
    seconds = number / 1000.0 if abs(number) >= _MS_THRESHOLD else number
    return datetime.fromtimestamp(0, UTC) + timedelta(seconds=seconds)


def _parse(value: Any, default_tz: TzLike) -> datetime:
    if isinstance(value, datetime):
        return ensure_aware(value, default_tz)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=get_timezone(default_tz))
    if isinstance(value, bool):
        raise ValidationError(f"Not a datetime: {value!r}")
    if isinstance(value, (int, float)):
        return _from_epoch(float(value))
    if not isinstance(value, str):
        raise ValidationError(f"Not a datetime: {value!r}")

    text = value.strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text) and len(text.split(".")[0].lstrip("-")) >= 9:
        return _from_epoch(float(text))
    dotnet = _DOTNET_RE.match(text)
    if dotnet:
        result = _from_epoch(int(dotnet.group("ms")) / 1000.0)
        offset = dotnet.group("offset")
        if offset:
            sign = 1 if offset[0] == "+" else -1
            delta = timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5]))
            result = result.astimezone(timezone(sign * delta))
        return result
    match = _ISO_RE.match(text)
    if not match:
        raise ValidationError(f"Unrecognised datetime: {value!r}")
    parts = match.groupdict()
    fraction = (parts["fraction"] or "0")[:6].ljust(6, "0")
    tz_text = parts["tz"]
    tz: tzinfo
    if tz_text is None:
        tz = get_timezone(default_tz)
    elif tz_text in ("Z", "z"):
        tz = UTC
    else:
        digits = tz_text[1:].replace(":", "")
        hours, minutes = int(digits[:2]), int(digits[2:4] or 0)
        sign = 1 if tz_text[0] == "+" else -1
        tz = timezone(sign * timedelta(hours=hours, minutes=minutes))
    try:
        return datetime(
            int(parts["year"]),
            int(parts["month"]),
            int(parts["day"]),
            int(parts["hour"] or 0),
            int(parts["minute"] or 0),
            int(parts["second"] or 0),
            int(fraction),
            tzinfo=tz,
        )
    except ValueError as exc:
        raise ValidationError(f"Invalid datetime {value!r}: {exc}") from exc


def parse_datetime(
    value: Any, *, default_tz: TzLike = UTC, strict: bool = False
) -> Optional[datetime]:
    """Parse an API datetime into an aware ``datetime``.

    Args:
        value: See the module docstring for accepted forms. ``None``/``""`` give ``None``.
        default_tz: Zone for values without an offset.
        strict: Raise :class:`ValidationError` on garbage instead of returning ``None``.

    Example:
        >>> parse_datetime("2026-03-01T10:15:00.1234567Z")
        datetime.datetime(2026, 3, 1, 10, 15, 0, 123456, tzinfo=datetime.timezone.utc)
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        return _parse(value, default_tz)
    except (ValidationError, OverflowError, OSError, ValueError):
        if strict:
            raise ValidationError(f"Unrecognised datetime: {value!r}") from None
        return None


def parse_date(value: Any, *, strict: bool = False) -> Optional[date]:
    """Parse a date (or the date part of a datetime string, in its own offset)."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    parsed = parse_datetime(value, strict=strict)
    return parsed.date() if parsed is not None else None


def format_datetime(value: datetime, *, assume_tz: TzLike = UTC, timespec: str = "seconds") -> str:
    """Format as ISO 8601 in UTC with a ``Z`` suffix, e.g. ``2026-03-01T10:15:00Z``."""
    return to_utc(value, assume_tz).replace(tzinfo=None).isoformat(timespec=timespec) + "Z"
