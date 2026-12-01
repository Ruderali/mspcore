"""A tolerant ``from_dict`` for dataclass models.

Subclass :class:`FromDictMixin` in a ``@dataclass`` and ``Model.from_dict(api_json)``:

* ignores keys the model doesn't declare (APIs add fields all the time);
* sets missing ``Optional[...]`` fields with no default to ``None``;
* finds each field under its own name, its ``camelCase``, ``PascalCase`` or
  ``kebab-case`` spelling, or an explicit ``alias`` from :func:`model_field`;
* converts by annotation: ``datetime``/``date`` (via :mod:`mspcore.datetimes`), nested
  ``FromDictMixin`` models and lists of them, ``Enum`` values, and numeric/boolean strings.
  A value that will not convert is kept as-is rather than raising.

Only a missing *required* field (not Optional, no default) raises
:class:`~mspcore.exceptions.ValidationError`.

Example:
    >>> from dataclasses import dataclass
    >>> from datetime import datetime
    >>> from typing import Optional
    >>> @dataclass
    ... class Device(FromDictMixin):
    ...     id: int
    ...     host_name: str
    ...     last_seen: Optional[datetime] = None
    ...     site_name: Optional[str] = model_field(alias="siteDisplayName", default=None)
    >>> d = Device.from_dict({"id": "7", "hostName": "pc-1", "lastSeen": 1767225600000, "x": 1})
    >>> d.id, d.host_name, d.last_seen.isoformat()
    (7, 'pc-1', '2026-01-01T00:00:00+00:00')
"""

from __future__ import annotations

import dataclasses
import enum
import logging
import sys
import types
import typing
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any, Callable, Optional, TypeVar, Union

from .datetimes import format_datetime, parse_date, parse_datetime
from .exceptions import ValidationError

__all__ = [
    "FromDictMixin",
    "model_field",
    "jsonapi_flatten",
    "camel_case",
    "pascal_case",
    "kebab_case",
    "snake_case",
]

logger = logging.getLogger(__name__)

T = TypeVar("T", bound="FromDictMixin")

ALIAS = "mspcore_alias"
PARSER = "mspcore_parser"

_NoneType = type(None)
_UNION_TYPES: tuple[Any, ...] = (Union,)
if sys.version_info >= (3, 10):  # pragma: no cover - depends on interpreter
    _UNION_TYPES = (Union, types.UnionType)


def camel_case(name: str) -> str:
    """``last_seen_at`` → ``lastSeenAt``."""
    head, *rest = name.split("_")
    return head + "".join(word[:1].upper() + word[1:] for word in rest)


def pascal_case(name: str) -> str:
    """``last_seen_at`` → ``LastSeenAt``."""
    camel = camel_case(name)
    return camel[:1].upper() + camel[1:]


def kebab_case(name: str) -> str:
    """``last_seen_at`` → ``last-seen-at``."""
    return name.replace("_", "-")


def snake_case(name: str) -> str:
    """``lastSeenAt`` / ``last-seen-at`` / ``LastSeenAt`` → ``last_seen_at``."""
    out: list[str] = []
    for i, ch in enumerate(name.replace("-", "_")):
        if ch.isupper() and i and name[i - 1] not in "_-" and not name[i - 1].isupper():
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


def model_field(
    *,
    alias: Optional[str] = None,
    parser: Optional[Callable[[Any], Any]] = None,
    default: Any = dataclasses.MISSING,
    default_factory: Any = dataclasses.MISSING,
    **kwargs: Any,
) -> Any:
    """``dataclasses.field()`` plus where to find the value and how to convert it.

    Args:
        alias: Exact key in the API payload (dots are not special here).
        parser: Callable applied to the raw value instead of annotation-based conversion.
        default, default_factory, **kwargs: As for ``dataclasses.field``.
    """
    metadata = dict(kwargs.pop("metadata", None) or {})
    if alias is not None:
        metadata[ALIAS] = alias
    if parser is not None:
        metadata[PARSER] = parser
    return dataclasses.field(
        default=default, default_factory=default_factory, metadata=metadata, **kwargs
    )


def jsonapi_flatten(resource: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten a JSON:API resource into one dict for ``from_dict``.

    ``{"id": "1", "type": "orgs", "attributes": {"name": "A"}}`` →
    ``{"id": "1", "type": "orgs", "name": "A"}``. ``relationships`` are kept under that
    key unchanged.
    """
    flat: dict[str, Any] = dict(resource.get("attributes") or {})
    for key in ("id", "type"):  # resource identity always wins over attributes
        if key in resource:
            flat[key] = resource[key]
    for key in ("relationships", "links", "meta"):
        if key in resource:
            flat.setdefault(key, resource[key])
    return flat


_HINTS: dict[type, dict[str, Any]] = {}


def _hints(cls: type) -> dict[str, Any]:
    if cls not in _HINTS:
        try:
            _HINTS[cls] = typing.get_type_hints(cls)
        except Exception as exc:  # unresolvable forward refs, "X | None" on 3.9, ...
            logger.debug("Cannot resolve type hints for %s: %s", cls.__name__, exc)
            _HINTS[cls] = {}
    return _HINTS[cls]


def _unwrap_optional(tp: Any) -> tuple[Any, bool]:
    if typing.get_origin(tp) in _UNION_TYPES:
        args = typing.get_args(tp)
        if _NoneType in args:
            rest = tuple(a for a in args if a is not _NoneType)
            return (rest[0] if len(rest) == 1 else Union[rest]), True
    return tp, tp is Any


def _convert(value: Any, tp: Any) -> Any:
    if value is None:
        return None
    tp, _ = _unwrap_optional(tp)
    origin = typing.get_origin(tp)
    if origin in (list, tuple, set, frozenset) or origin is Iterable:
        args = typing.get_args(tp)
        if isinstance(value, (list, tuple)) and args:
            converted = [_convert(v, args[0]) for v in value]
            return converted if origin in (list, Iterable) else origin(converted)
        return value
    if not isinstance(tp, type):
        return value
    try:
        if tp is datetime:
            parsed = parse_datetime(value)
            return value if parsed is None else parsed
        if tp is date:
            parsed_date = parse_date(value)
            return value if parsed_date is None else parsed_date
        if issubclass(tp, FromDictMixin) and isinstance(value, Mapping):
            return tp.from_dict(value)
        if issubclass(tp, enum.Enum) and not isinstance(value, tp):
            return tp(value)
        if tp is bool and isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("true", "1", "yes"):
                return True
            if lowered in ("false", "0", "no"):
                return False
            return value
        if tp is int and isinstance(value, str):
            return int(value.strip())
        if tp is int and isinstance(value, float) and value.is_integer():
            return int(value)
        if tp is float and isinstance(value, (str, int)) and not isinstance(value, bool):
            return float(value)
    except (ValueError, TypeError):
        return value
    return value


class FromDictMixin:
    """Mixin for ``@dataclass`` models; adds :meth:`from_dict`, :meth:`from_list`,
    :meth:`to_dict`."""

    @classmethod
    def from_dict(cls: type[T], data: Mapping[str, Any]) -> T:
        """Build an instance from an API payload (see the module docstring)."""
        klass: Any = cls
        if not dataclasses.is_dataclass(klass):
            raise TypeError(f"{cls.__name__} must be a @dataclass to use from_dict")
        payload: object = data
        if not isinstance(payload, Mapping):
            raise ValidationError(
                f"{cls.__name__}.from_dict expected a mapping, got {type(payload).__name__}"
            )
        hints = _hints(cls)
        kwargs: dict[str, Any] = {}
        missing: list[str] = []
        for f in dataclasses.fields(klass):
            if not f.init:
                continue
            tp = hints.get(f.name, Any)
            key = _find_key(f, data)
            if key is None:
                if f.default is not dataclasses.MISSING:
                    continue
                if f.default_factory is not dataclasses.MISSING:
                    continue
                if _unwrap_optional(tp)[1]:
                    kwargs[f.name] = None
                else:
                    missing.append(f.name)
                continue
            raw = data[key]
            parser = f.metadata.get(PARSER)
            kwargs[f.name] = parser(raw) if parser is not None else _convert(raw, tp)
        if missing:
            raise ValidationError(
                f"{cls.__name__}: missing required field(s): {', '.join(missing)}"
            )
        return cls(**kwargs)

    @classmethod
    def from_list(cls: type[T], items: Optional[Iterable[Mapping[str, Any]]]) -> list[T]:
        """``[cls.from_dict(item) for item in items]``; ``None`` gives ``[]``."""
        return [cls.from_dict(item) for item in items or ()]

    def to_dict(self, *, by_alias: bool = True, exclude_none: bool = False) -> dict[str, Any]:
        """Serialise back to a JSON-ready dict.

        Args:
            by_alias: Use each field's ``alias`` as its key when one is set.
            exclude_none: Leave out ``None`` values (useful for PATCH bodies).
        """
        out: dict[str, Any] = {}
        for f in dataclasses.fields(self):  # type: ignore[arg-type]
            value = _serialise(getattr(self, f.name), by_alias, exclude_none)
            if exclude_none and value is None:
                continue
            key = f.metadata.get(ALIAS, f.name) if by_alias else f.name
            out[key] = value
        return out


def _find_key(f: dataclasses.Field[Any], data: Mapping[str, Any]) -> Optional[str]:
    alias = f.metadata.get(ALIAS)
    candidates = (
        (alias,)
        if alias is not None
        else (f.name, camel_case(f.name), pascal_case(f.name), kebab_case(f.name))
    )
    for key in candidates:
        if key in data:
            return key
    return None


def _serialise(value: Any, by_alias: bool, exclude_none: bool) -> Any:
    if isinstance(value, FromDictMixin):
        return value.to_dict(by_alias=by_alias, exclude_none=exclude_none)
    if isinstance(value, datetime):
        return format_datetime(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_serialise(v, by_alias, exclude_none) for v in value]
    if isinstance(value, Mapping):
        return {k: _serialise(v, by_alias, exclude_none) for k, v in value.items()}
    return value
