"""Iterators for the pagination styles MSP APIs use.

Every paginator takes a client (anything with :meth:`HTTPClient.request_raw`), a path and
the first request's ``params``/``json``, then yields **items** when iterated, or
:class:`Page` objects from :meth:`Paginator.pages`. Pages are fetched lazily.

=================================  ====================================================
Style                              Class
=================================  ====================================================
``?page=N&pageSize=M``             :class:`PagePaginator` (query or JSON body)
``pageDetails.nextPageUrl``        :class:`NextPageUrlPaginator`
JSON:API ``links.next``            :class:`JSONAPIPaginator`
OData ``@odata.nextLink``          :class:`ODataPaginator`
opaque continuation token          :class:`ContinuationTokenPaginator`
=================================  ====================================================

Example:
    >>> for org in JSONAPIPaginator(client, "/organizations", page_size=100):  # doctest: +SKIP
    ...     print(org["id"])
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol, Union
from urllib.parse import urljoin

import requests

from .client import response_body
from .exceptions import ValidationError

__all__ = [
    "SupportsRequestRaw",
    "Page",
    "Paginator",
    "PagePaginator",
    "NextPageUrlPaginator",
    "JSONAPIPaginator",
    "ODataPaginator",
    "ContinuationTokenPaginator",
    "get_path",
]

ItemsSpec = Union[str, Callable[[Any], Optional[Iterable[Any]]], None]

_MISSING = object()


class SupportsRequestRaw(Protocol):
    """What a paginator needs from a client (``HTTPClient`` satisfies this)."""

    def request_raw(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = ...,
        json: Any = ...,
        headers: Optional[Mapping[str, str]] = ...,
    ) -> requests.Response: ...


def get_path(data: Any, path: str, default: Any = None) -> Any:
    """Look up ``"a.b.c"`` in nested dicts.

    A key that itself contains dots (``"@odata.nextLink"``) is matched whole first.

    Example:
        >>> get_path({"pageDetails": {"nextPageUrl": "u"}}, "pageDetails.nextPageUrl")
        'u'
        >>> get_path({"@odata.nextLink": "u"}, "@odata.nextLink")
        'u'
    """
    if not isinstance(data, Mapping):
        return default
    if path in data:
        return data[path]
    index = path.find(".")
    while index != -1:
        head, rest = path[:index], path[index + 1 :]
        if head in data:
            found = get_path(data[head], rest, _MISSING)
            if found is not _MISSING:
                return found
        index = path.find(".", index + 1)
    return default


@dataclass
class Page:
    """One fetched page.

    Attributes:
        number: 1-based count of pages fetched so far (not the API's page index).
        items: The records extracted from the body.
        body: The parsed response body.
        response: The raw ``requests.Response``.
    """

    number: int
    items: list[Any]
    body: Any
    response: requests.Response


@dataclass
class _Request:
    method: str
    path: str
    params: Optional[dict[str, Any]]
    json: Any


class Paginator:
    """Base class. Subclasses implement :meth:`_next_request` and set ``default_items_key``.

    Args:
        client: An :class:`~mspcore.client.HTTPClient` (or anything with ``request_raw``).
        path: Path (or same-origin URL) of the first page.
        method: HTTP method of the first request.
        params: Query parameters for the first request.
        json: JSON body for the first request (for APIs that page via POST).
        items_key: Where the records are: a dotted key, a callable ``body -> iterable``,
            or ``None`` when the body itself is the list. Defaults per style.
        max_pages: Stop after this many pages.
        max_items: Stop after yielding this many items.
        headers: Extra headers for every page request.
    """

    default_items_key: ItemsSpec = None

    def __init__(
        self,
        client: SupportsRequestRaw,
        path: str,
        *,
        method: str = "GET",
        params: Optional[Mapping[str, Any]] = None,
        json: Any = None,
        items_key: Any = _MISSING,
        max_pages: Optional[int] = None,
        max_items: Optional[int] = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.client = client
        self.path = path
        self.method = method.upper()
        self.params = dict(params) if params else {}
        self.json = dict(json) if isinstance(json, Mapping) else json
        self.items_key: ItemsSpec = self.default_items_key if items_key is _MISSING else items_key
        self.max_pages = max_pages
        self.max_items = max_items
        self.headers = dict(headers) if headers else None

    # ---------------------------------------------------------------- iteration

    def __iter__(self) -> Iterator[Any]:
        count = 0
        for page in self.pages():
            for item in page.items:
                if self.max_items is not None and count >= self.max_items:
                    return
                yield item
                count += 1

    def all(self) -> list[Any]:
        """Fetch every page and return all items as a list."""
        return list(self)

    def first(self) -> Any:
        """Return the first item, or ``None`` (fetches at most one page)."""
        for item in self:
            return item
        return None

    def pages(self) -> Iterator[Page]:
        """Yield each :class:`Page` in turn."""
        request: Optional[_Request] = self._first_request()
        seen: set[str] = set()
        number = 0
        total_items = 0
        while request is not None:
            fingerprint = repr(
                (
                    request.method,
                    request.path,
                    sorted((request.params or {}).items()),
                    request.json,
                    sorted((self.headers or {}).items()),
                )
            )
            if fingerprint in seen:  # the server handed back the same page again: stop
                return
            seen.add(fingerprint)

            response = self.client.request_raw(
                request.method,
                request.path,
                params=request.params or None,
                json=request.json,
                headers=self.headers,
            )
            body = response_body(response)
            number += 1
            page = Page(number, self.extract_items(body), body, response)
            yield page
            total_items += len(page.items)

            if self.max_pages is not None and number >= self.max_pages:
                return
            if self.max_items is not None and total_items >= self.max_items:
                return
            request = self._next_request(page, request)

    def extract_items(self, body: Any) -> list[Any]:
        """Return the records in ``body`` according to ``items_key``."""
        spec = self.items_key
        if callable(spec):
            found = spec(body)
        elif spec is None:
            found = body
        else:
            found = get_path(body, spec)
        if found is None:
            return []
        if isinstance(found, list):
            return found
        if isinstance(found, (str, bytes, Mapping)):
            raise ValidationError(
                f"Expected a list of items at {spec!r}, got {type(found).__name__}"
            )
        return list(found)

    # ---------------------------------------------------------------- hooks

    def _first_request(self) -> _Request:
        return _Request(self.method, self.path, dict(self.params), self.json)

    def _next_request(self, page: Page, previous: _Request) -> Optional[_Request]:
        raise NotImplementedError


class PagePaginator(Paginator):
    """Page-number pagination: ``?page=1&pageSize=100``, then 2, 3, ...

    Stops on an empty page, a short page (fewer than ``page_size`` items), or when
    ``total_key`` / ``total_pages_key`` say everything has been fetched.

    Args:
        page_param: Name of the page-number parameter.
        size_param: Name of the page-size parameter (``None`` to not send one).
        page_size: Items per page. ``None`` disables the short-page check.
        first_page: Index of the first page (``1`` or ``0``).
        location: ``"params"`` (query string) or ``"json"`` (request body, for POST-search
            APIs). Nested JSON keys are written with dotted names, e.g.
            ``page_param="paging.pageNumber"``.
        total_key: Dotted key of the total item count, if the API returns one.
        total_pages_key: Dotted key of the total page count, if the API returns one.
    """

    def __init__(
        self,
        client: SupportsRequestRaw,
        path: str,
        *,
        page_param: str = "page",
        size_param: Optional[str] = "pageSize",
        page_size: Optional[int] = 100,
        first_page: int = 1,
        location: str = "params",
        total_key: Optional[str] = None,
        total_pages_key: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(client, path, **kwargs)
        if location not in ("params", "json"):
            raise ValidationError("location must be 'params' or 'json'")
        self.page_param = page_param
        self.size_param = size_param
        self.page_size = page_size
        self.first_page = first_page
        self.location = location
        self.total_key = total_key
        self.total_pages_key = total_pages_key
        self._seen_items = 0

    def _with_page(self, request: _Request, page: int) -> _Request:
        params = dict(request.params or {})
        body = _deep_copy_json(request.json) if self.location == "json" else request.json
        if self.location == "json":
            if body is None:
                body = {}
            if not isinstance(body, dict):
                raise ValidationError("location='json' needs a JSON object body")
            _set_path(body, self.page_param, page)
            if self.size_param and self.page_size is not None:
                _set_path(body, self.size_param, self.page_size)
        else:
            params[self.page_param] = page
            if self.size_param and self.page_size is not None:
                params[self.size_param] = self.page_size
        return _Request(request.method, request.path, params, body)

    def _first_request(self) -> _Request:
        self._seen_items = 0
        self._page = self.first_page
        return self._with_page(super()._first_request(), self._page)

    def _next_request(self, page: Page, previous: _Request) -> Optional[_Request]:
        self._seen_items += len(page.items)
        if not page.items:
            return None
        if self.page_size is not None and len(page.items) < self.page_size:
            return None
        if self.total_key is not None:
            total = _as_int(get_path(page.body, self.total_key))
            if total is not None and self._seen_items >= total:
                return None
        if self.total_pages_key is not None:
            total_pages = _as_int(get_path(page.body, self.total_pages_key))
            pages_done = self._page - self.first_page + 1
            if total_pages is not None and pages_done >= total_pages:
                return None
        self._page += 1
        return self._with_page(previous, self._page)


class NextPageUrlPaginator(Paginator):
    """Follow a "next page" URL found in the response body until it is empty.

    Defaults suit ``{"items": [...], "pageDetails": {"nextPageUrl": "..."}}``.
    Relative links are resolved against the URL just fetched; absolute links must be on
    the client's own origin (enforced by :meth:`HTTPClient.url_for`).

    Args:
        next_key: Dotted key of the next-page URL.
        next_method: Method for follow-up requests. ``GET`` by default, because these
            links carry the query in the URL even when the first request was a POST.
    """

    default_items_key: ItemsSpec = "items"
    default_next_key = "pageDetails.nextPageUrl"

    def __init__(
        self,
        client: SupportsRequestRaw,
        path: str,
        *,
        next_key: Optional[str] = None,
        next_method: str = "GET",
        **kwargs: Any,
    ) -> None:
        super().__init__(client, path, **kwargs)
        self.next_key = next_key or self.default_next_key
        self.next_method = next_method.upper()

    def next_url(self, page: Page) -> Optional[str]:
        """Return the absolute next-page URL from ``page``, or ``None``."""
        link = get_path(page.body, self.next_key)
        if isinstance(link, Mapping):  # JSON:API allows {"href": "..."}
            link = link.get("href")
        if not link or not isinstance(link, str):
            return None
        return urljoin(page.response.url, link)

    def _next_request(self, page: Page, previous: _Request) -> Optional[_Request]:
        url = self.next_url(page)
        if url is None:
            return None
        return _Request(self.next_method, url, None, None)


class JSONAPIPaginator(NextPageUrlPaginator):
    """JSON:API: records in ``data``, next page at ``links.next``.

    Args:
        page_size: Sent as ``page[size]`` on the first request, if given.
    """

    default_items_key: ItemsSpec = "data"
    default_next_key = "links.next"

    def __init__(
        self,
        client: SupportsRequestRaw,
        path: str,
        *,
        page_size: Optional[int] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(client, path, **kwargs)
        if page_size is not None:
            self.params.setdefault("page[size]", page_size)


class ODataPaginator(NextPageUrlPaginator):
    """OData v4: records in ``value``, next page at ``@odata.nextLink``.

    Args:
        page_size: Sent as ``$top`` on the first request, if given.
    """

    default_items_key: ItemsSpec = "value"
    default_next_key = "@odata.nextLink"

    def __init__(
        self,
        client: SupportsRequestRaw,
        path: str,
        *,
        page_size: Optional[int] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(client, path, **kwargs)
        if page_size is not None:
            self.params.setdefault("$top", page_size)


class ContinuationTokenPaginator(Paginator):
    """Opaque continuation-token pagination.

    The token is read from the body (``token_key``) or a response header
    (``token_header``) and sent back as ``token_param`` in the query string, JSON body or a
    request header. Iteration ends when no token comes back.

    Args:
        token_key: Dotted key of the token in the body, e.g. ``"continuationToken"``.
        token_header: Response header carrying the token instead.
        token_param: Name to send it back under.
        location: ``"params"``, ``"json"`` or ``"header"``.
    """

    default_items_key: ItemsSpec = "items"

    def __init__(
        self,
        client: SupportsRequestRaw,
        path: str,
        *,
        token_key: Optional[str] = "continuationToken",
        token_header: Optional[str] = None,
        token_param: str = "continuationToken",
        location: str = "params",
        **kwargs: Any,
    ) -> None:
        super().__init__(client, path, **kwargs)
        if location not in ("params", "json", "header"):
            raise ValidationError("location must be 'params', 'json' or 'header'")
        if token_key is None and token_header is None:
            raise ValidationError("token_key or token_header is required")
        self.token_key = token_key
        self.token_header = token_header
        self.token_param = token_param
        self.location = location
        self._base_headers = dict(self.headers or {})

    def _first_request(self) -> _Request:
        self.headers = dict(self._base_headers) or None
        return super()._first_request()

    def next_token(self, page: Page) -> Optional[str]:
        """Return the continuation token from ``page``, or ``None``."""
        token: Any = None
        if self.token_header is not None:
            token = page.response.headers.get(self.token_header)
        if not token and self.token_key is not None:
            token = get_path(page.body, self.token_key)
        return str(token) if token else None

    def _next_request(self, page: Page, previous: _Request) -> Optional[_Request]:
        token = self.next_token(page)
        if token is None:
            return None
        params = dict(previous.params or {})
        body = previous.json
        if self.location == "params":
            params[self.token_param] = token
        elif self.location == "json":
            body = _deep_copy_json(body) if body is not None else {}
            if not isinstance(body, dict):
                raise ValidationError("location='json' needs a JSON object body")
            _set_path(body, self.token_param, token)
        else:
            self.headers = {**self._base_headers, self.token_param: token}
        return _Request(previous.method, previous.path, params, body)


# ---------------------------------------------------------------------- helpers


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _set_path(data: dict[str, Any], path: str, value: Any) -> None:
    keys = path.split(".")
    target = data
    for key in keys[:-1]:
        child = target.get(key)
        if not isinstance(child, dict):
            child = {}
            target[key] = child
        target = child
    target[keys[-1]] = value


def _deep_copy_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _deep_copy_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep_copy_json(v) for v in value]
    return value
