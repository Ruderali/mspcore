"""The exception tree shared by every client built on mspcore.

Shape (``MSPError`` is the root; each product subclasses it)::

    MSPError
    ├── AuthenticationError        401, or a failed token request
    ├── ForbiddenError             403
    ├── APIError                   any other non-2xx, and network failures
    │   ├── NotFoundError          404
    │   ├── RateLimitError         429 after retries are exhausted
    │   └── ServerError            5xx
    ├── ValidationError            bad input or an unparseable payload (also a ValueError)
    └── ConfigurationError         missing/invalid client settings (also a ValueError)

Every class accepts and exposes ``status_code`` and ``response`` (the parsed response
body, see :func:`mspcore.client.response_body`), so callers never need ``isinstance``
checks just to read them.

A product keeps its own public names by subclassing both its own base and the matching
mspcore class, then telling its client about them with :func:`build_error_map`::

    class WidgetlyError(MSPError): ...
    class APIError(WidgetlyError, mspcore.APIError): ...
    class NotFoundError(APIError, mspcore.NotFoundError): ...

``except widgetly.NotFoundError``, ``except widgetly.WidgetlyError`` and
``except mspcore.NotFoundError`` all catch the same raised error.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

__all__ = [
    "MSPError",
    "AuthenticationError",
    "ForbiddenError",
    "APIError",
    "NotFoundError",
    "RateLimitError",
    "ServerError",
    "ValidationError",
    "ConfigurationError",
    "CORE_EXCEPTIONS",
    "build_error_map",
    "resolve_error_class",
]


class MSPError(Exception):
    """Root of every error raised by mspcore and the clients built on it.

    Args:
        message: Human-readable description.
        status_code: HTTP status code, when the error came from a response.
        response: Parsed response body (dict/list for JSON, str for text, else None).
    """

    def __init__(
        self,
        message: str = "",
        status_code: Optional[int] = None,
        response: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.response = response

    def __str__(self) -> str:
        if self.status_code is not None:
            return f"[{self.status_code}] {self.message}"
        return self.message

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.message!r}, status_code={self.status_code!r})"

    def __reduce__(self) -> Any:
        return (type(self), (self.message, self.status_code, self.response))


class AuthenticationError(MSPError):
    """Credentials were rejected (HTTP 401), or a token could not be obtained."""


class ForbiddenError(MSPError):
    """Credentials are valid but lack permission for this call (HTTP 403)."""


class APIError(MSPError):
    """The API returned an error status, or the request never got a response."""


class NotFoundError(APIError):
    """The resource does not exist (HTTP 404)."""


class RateLimitError(APIError):
    """Still rate limited (HTTP 429) after the client's retries ran out.

    Attributes:
        retry_after: Seconds the server asked us to wait, if it said.
    """

    def __init__(
        self,
        message: str = "",
        status_code: Optional[int] = 429,
        response: Any = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message, status_code, response)
        self.retry_after = retry_after

    def __reduce__(self) -> Any:
        return (type(self), (self.message, self.status_code, self.response, self.retry_after))


class ServerError(APIError):
    """The server failed (HTTP 5xx)."""


class ValidationError(MSPError, ValueError):
    """Input or payload validation failed before or after a request."""


class ConfigurationError(MSPError, ValueError):
    """The client is misconfigured, e.g. a required environment variable is missing."""


#: The mspcore classes a product may override, most specific first.
CORE_EXCEPTIONS: tuple[type[MSPError], ...] = (
    NotFoundError,
    RateLimitError,
    ServerError,
    APIError,
    AuthenticationError,
    ForbiddenError,
    ValidationError,
    ConfigurationError,
    MSPError,
)


def build_error_map(*classes: type[MSPError]) -> dict[type[MSPError], type[MSPError]]:
    """Map each mspcore exception class to the product class that should replace it.

    Pass the product's exception classes; each is matched to the closest mspcore class it
    inherits from. Assign the result to ``HTTPClient.error_map``.

    Raises:
        TypeError: If a class does not inherit from any mspcore exception, or two classes
            claim the same mspcore class.

    Example:
        >>> class MyError(MSPError): ...
        >>> class MyNotFound(MyError, NotFoundError): ...
        >>> build_error_map(MyError, MyNotFound)[NotFoundError] is MyNotFound
        True
    """
    mapping: dict[type[MSPError], type[MSPError]] = {}
    for cls in classes:
        core = next((c for c in cls.__mro__[1:] if c in CORE_EXCEPTIONS), None)
        if core is None:
            raise TypeError(f"{cls.__name__} does not subclass an mspcore exception")
        if core in mapping:
            raise TypeError(
                f"Both {mapping[core].__name__} and {cls.__name__} map to {core.__name__}"
            )
        mapping[core] = cls
    return mapping


_SYNTHESISED: dict[tuple[type[MSPError], type[MSPError]], type[MSPError]] = {}


def resolve_error_class(
    error_map: Mapping[type[MSPError], type[MSPError]], core: type[MSPError]
) -> type[MSPError]:
    """Return the class to raise in place of the mspcore class ``core``.

    * If ``core`` is mapped, the mapped product class is returned.
    * Otherwise the nearest mapped ancestor ``P`` of ``core`` is found, and a class that
      inherits from both ``P`` and ``core`` is synthesised (and cached), so ``except
      <Product>Error`` still catches it and ``except mspcore.ServerError`` does too.
    * With an empty map, ``core`` itself is returned.
    """
    if core in error_map:
        return error_map[core]
    parent = next((error_map[c] for c in core.__mro__[1:] if c in error_map), None)
    if parent is None:
        return core
    key = (parent, core)
    if key not in _SYNTHESISED:
        _SYNTHESISED[key] = type(
            core.__name__,
            (parent, core),
            {"__module__": parent.__module__, "__doc__": core.__doc__},
        )
    return _SYNTHESISED[key]
