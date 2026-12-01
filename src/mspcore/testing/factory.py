"""Factories for fake API payloads and models."""

from __future__ import annotations

import copy
import itertools
from collections.abc import Mapping, Sequence
from typing import Any, Callable, Generic, Optional, TypeVar

from ..models import FromDictMixin

__all__ = ["ModelFactory", "jsonapi_page", "odata_page", "next_page_url_page"]

M = TypeVar("M", bound=FromDictMixin)


class ModelFactory(Generic[M]):
    """Build API-shaped dicts and models from defaults, with a per-factory sequence.

    Default values may be:

    * plain values (deep-copied per build);
    * strings containing ``{n}``, formatted with the sequence number;
    * callables taking the sequence number, e.g. ``lambda n: n * 10``.

    Example:
        >>> from dataclasses import dataclass
        >>> @dataclass
        ... class Org(FromDictMixin):
        ...     id: int
        ...     name: str
        >>> orgs = ModelFactory(Org, {"id": lambda n: n, "name": "Org {n}"})
        >>> orgs.payload()
        {'id': 1, 'name': 'Org 1'}
        >>> orgs.build(name="Acme")
        Org(id=2, name='Acme')
    """

    def __init__(
        self,
        model: Optional[type[M]],
        defaults: Optional[Mapping[str, Any]] = None,
        *,
        start: int = 1,
    ) -> None:
        self.model = model
        self.defaults = dict(defaults or {})
        self._start = start
        self._counter = itertools.count(start)

    def reset(self) -> None:
        """Restart the sequence."""
        self._counter = itertools.count(self._start)

    def payload(self, **overrides: Any) -> dict[str, Any]:
        """Return one payload dict (what the API would send)."""
        n = next(self._counter)
        out: dict[str, Any] = {}
        for key, value in self.defaults.items():
            out[key] = _resolve(value, n)
        for key, value in overrides.items():
            out[key] = _resolve(value, n)
        return out

    def payloads(self, count: int, **overrides: Any) -> list[dict[str, Any]]:
        """Return ``count`` payload dicts."""
        return [self.payload(**overrides) for _ in range(count)]

    def build(self, **overrides: Any) -> M:
        """Return one model built with ``model.from_dict``."""
        if self.model is None:
            raise TypeError("This factory has no model; use payload()")
        return self.model.from_dict(self.payload(**overrides))

    def batch(self, count: int, **overrides: Any) -> list[M]:
        """Return ``count`` models."""
        return [self.build(**overrides) for _ in range(count)]


def _resolve(value: Any, n: int) -> Any:
    if callable(value):
        fn: Callable[[int], Any] = value
        return fn(n)
    if isinstance(value, str) and "{n}" in value:
        return value.replace("{n}", str(n))
    return copy.deepcopy(value)


def jsonapi_page(
    items: Sequence[Mapping[str, Any]],
    *,
    next_url: Optional[str] = None,
    resource_type: Optional[str] = None,
    meta: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """A JSON:API page. Flat dicts are wrapped as ``{"id", "type", "attributes"}``
    when ``resource_type`` is given."""
    data: list[Any] = []
    for item in items:
        if resource_type is None:
            data.append(dict(item))
        else:
            attrs = {k: v for k, v in item.items() if k != "id"}
            data.append({"id": str(item.get("id")), "type": resource_type, "attributes": attrs})
    body: dict[str, Any] = {"data": data, "links": {}}
    if next_url:
        body["links"]["next"] = next_url
    if meta is not None:
        body["meta"] = dict(meta)
    return body


def odata_page(items: Sequence[Any], *, next_link: Optional[str] = None) -> dict[str, Any]:
    """An OData v4 page: ``{"value": [...], "@odata.nextLink": ...}``."""
    body: dict[str, Any] = {"value": list(items)}
    if next_link:
        body["@odata.nextLink"] = next_link
    return body


def next_page_url_page(
    items: Sequence[Any], *, next_url: Optional[str] = None, items_key: str = "items"
) -> dict[str, Any]:
    """A ``{"items": [...], "pageDetails": {"count", "nextPageUrl"}}`` page."""
    return {
        items_key: list(items),
        "pageDetails": {"count": len(items), "nextPageUrl": next_url},
    }
