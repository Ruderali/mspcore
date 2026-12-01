"""The base HTTP client every product client builds on."""

from __future__ import annotations

import email.utils
import logging
import time
from collections.abc import Collection, Mapping
from datetime import datetime, timezone
from typing import Any, Callable, ClassVar, Optional, TypeVar, Union
from urllib.parse import urlsplit

import requests
from requests.auth import AuthBase

from ._version import __version__
from .env import read_env
from .exceptions import (
    APIError,
    AuthenticationError,
    ConfigurationError,
    ForbiddenError,
    MSPError,
    NotFoundError,
    RateLimitError,
    ServerError,
    resolve_error_class,
)

__all__ = [
    "HTTPClient",
    "response_body",
    "error_message",
    "exception_for_status",
    "parse_retry_after",
    "IDEMPOTENT_METHODS",
]

_ClientT = TypeVar("_ClientT", bound="HTTPClient")

#: Methods that are safe to resend after a network error or 502/503/504.
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "PUT", "DELETE"})

_RETRYABLE_SERVER_STATUSES = frozenset({502, 503, 504})


def response_body(response: requests.Response) -> Any:
    """Return the most useful form of a response body without ever raising.

    JSON (by content type, or by sniffing a body that starts with ``{`` or ``[``) is
    parsed; anything else non-empty is returned as text; an empty body is ``None``.
    """
    content = response.content
    if not content or not content.strip():
        return None
    content_type = response.headers.get("Content-Type", "").lower()
    looks_json = "json" in content_type or content.lstrip()[:1] in (b"{", b"[")
    if looks_json:
        try:
            return response.json()
        except ValueError:
            pass
    try:
        return response.text
    except Exception:  # pragma: no cover - requests decodes leniently
        return None


def error_message(body: Any, default: str = "") -> str:
    """Pull a readable message out of an error body in any of the common shapes.

    Understands ``{"message"}``, ``{"error": "..."}`` / ``{"error": {"message"}}`` (OData),
    ``error_description`` (OAuth2), ``{"errors": [{"detail"|"title"|"message"}]}``
    (JSON:API and friends), ``title``/``detail`` (RFC 7807) and plain text bodies.
    """
    if isinstance(body, str):
        text = body.strip()
        return text[:500] if text else default
    if isinstance(body, list) and body:
        return error_message(body[0], default)
    if not isinstance(body, dict):
        return default

    for key in ("message", "Message", "error_description", "detail", "title"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    error = body.get("error")
    if isinstance(error, dict):
        return error_message(error, default)
    if isinstance(error, str) and error.strip():
        return error.strip()
    errors = body.get("errors")
    if isinstance(errors, list) and errors:
        parts = [error_message(e, "") for e in errors]
        joined = "; ".join(p for p in parts if p)
        if joined:
            return joined
    if isinstance(errors, dict) and errors:
        # ASP.NET-style {"errors": {"field": ["msg", ...]}}
        parts = []
        for field_name, msgs in errors.items():
            msg = "; ".join(map(str, msgs)) if isinstance(msgs, list) else str(msgs)
            parts.append(f"{field_name}: {msg}")
        return "; ".join(parts)
    if isinstance(errors, str) and errors.strip():
        return errors.strip()
    return default


def exception_for_status(status_code: int) -> type[MSPError]:
    """Return the mspcore exception class for an HTTP error status."""
    if status_code == 401:
        return AuthenticationError
    if status_code == 403:
        return ForbiddenError
    if status_code == 404:
        return NotFoundError
    if status_code == 429:
        return RateLimitError
    if status_code >= 500:
        return ServerError
    return APIError


def parse_retry_after(value: Optional[str], now: Optional[datetime] = None) -> Optional[float]:
    """Parse a ``Retry-After`` header (delta-seconds or HTTP-date) into seconds.

    Returns ``None`` when absent or unparseable; never negative.
    """
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return max(0.0, (when - now).total_seconds())


class HTTPClient:
    """Base client: one ``requests.Session``, retries, and status → exception mapping.

    Product clients subclass this (usually alongside their ``*Mixin`` classes), set the
    class attributes below, and call the low-level helpers (:meth:`get`, :meth:`post`, ...)
    from their mixins.

    Class attributes for subclasses:
        error_map: Product exception classes, from :func:`mspcore.build_error_map`.
            Errors raised by this client are instances of those classes.
        env_prefix: Default prefix for :meth:`from_env`, e.g. ``"WIDGETLY"``.
        env_vars: ``{constructor kwarg: env var suffix}`` read by :meth:`from_env`.
        env_required: Constructor kwargs that :meth:`from_env` must find.
        env_converters: Per-kwarg converters for :meth:`from_env` values.
        user_agent: Sent as ``User-Agent``; override with ``"<product>/<version>"``.

    Args:
        base_url: API root, e.g. ``"https://api.example.com/v1"``. Relative paths passed
            to :meth:`request` are joined onto it.
        auth: A ``requests`` auth object, normally one of :mod:`mspcore.auth`.
        timeout: Seconds for connect and read, per request.
        max_retries: Retries after a 429 (any method), or after a network error or
            502/503/504 (idempotent methods only).
        retry_backoff_base: Backoff is ``base ** attempt`` seconds (2, 4, 8 with base 2)
            when the server sends no ``Retry-After``.
        max_retry_wait: Longest single wait. If ``Retry-After`` asks for more, the client
            raises :class:`RateLimitError` straight away instead of sleeping.
        session: An existing ``requests.Session`` to use (e.g. with custom adapters).
        headers: Extra default headers for every request.
        verify: TLS verification, passed through to ``requests``.
    """

    error_map: ClassVar[Mapping[type[MSPError], type[MSPError]]] = {}
    env_prefix: ClassVar[Optional[str]] = None
    env_vars: ClassVar[Mapping[str, str]] = {
        "base_url": "BASE_URL",
        "timeout": "TIMEOUT",
        "max_retries": "MAX_RETRIES",
    }
    env_required: ClassVar[Collection[str]] = ("base_url",)
    env_converters: ClassVar[Mapping[str, Callable[[str], object]]] = {
        "timeout": float,
        "max_retries": int,
    }
    user_agent: ClassVar[str] = f"mspcore/{__version__}"

    def __init__(
        self,
        base_url: str,
        auth: Optional[AuthBase] = None,
        *,
        timeout: float = 30.0,
        max_retries: int = 3,
        retry_backoff_base: float = 2.0,
        max_retry_wait: float = 60.0,
        session: Optional[requests.Session] = None,
        headers: Optional[Mapping[str, str]] = None,
        verify: Union[bool, str] = True,
    ) -> None:
        if not base_url:
            raise self._error(ConfigurationError, "base_url is required")
        if max_retries < 0:
            raise self._error(ConfigurationError, "max_retries must be >= 0")
        self.base_url = base_url.rstrip("/")
        self.auth = auth
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff_base = retry_backoff_base
        self.max_retry_wait = max_retry_wait
        self.verify = verify
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = self.user_agent
            session.headers["Accept"] = "application/json"
        self.session = session
        if headers:
            self.session.headers.update(headers)
        self.logger = logging.getLogger(type(self).__module__)
        self._sleep: Callable[[float], None] = time.sleep
        origin = urlsplit(self.base_url)
        self._origin = (origin.scheme.lower(), origin.netloc.lower())

    # ------------------------------------------------------------------ construction

    @classmethod
    def from_env(
        cls: type[_ClientT],
        prefix: Optional[str] = None,
        *,
        environ: Optional[Mapping[str, str]] = None,
        **overrides: Any,
    ) -> _ClientT:
        """Build a client from ``<PREFIX>_*`` environment variables.

        Keyword ``overrides`` win over the environment and satisfy required variables.

        Raises:
            ConfigurationError: No prefix, or a required variable is missing/invalid.
        """
        prefix = prefix or cls.env_prefix
        if not prefix:
            raise cls._error(ConfigurationError, f"{cls.__name__}.from_env() needs a prefix")
        required = [name for name in cls.env_required if name not in overrides]
        try:
            values: dict[str, Any] = read_env(
                prefix,
                cls.env_vars,
                required,
                converters=cls.env_converters,
                environ=environ,
            )
        except ConfigurationError as exc:
            raise cls._error(ConfigurationError, exc.message) from exc
        values.update(overrides)
        return cls(**values)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(base_url={self.base_url!r})"

    def __enter__(self: _ClientT) -> _ClientT:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying session."""
        self.session.close()

    # ------------------------------------------------------------------ errors

    @classmethod
    def _error(
        cls,
        core: type[MSPError],
        message: str,
        status_code: Optional[int] = None,
        response: Any = None,
        **extra: Any,
    ) -> MSPError:
        """Instantiate the product's version of the mspcore class ``core``."""
        error_cls = resolve_error_class(cls.error_map, core)
        if issubclass(error_cls, RateLimitError):
            return error_cls(message, status_code, response, **extra)
        return error_cls(message, status_code, response)

    def _remap(self, exc: MSPError) -> MSPError:
        """Convert an mspcore error (e.g. from an auth strategy) to the product class."""
        core = next(c for c in type(exc).__mro__ if c.__module__ == MSPError.__module__)
        target = resolve_error_class(self.error_map, core)
        if isinstance(exc, target):
            return exc
        extra = {"retry_after": exc.retry_after} if isinstance(exc, RateLimitError) else {}
        return self._error(core, exc.message, exc.status_code, exc.response, **extra)

    def raise_for_status(self, response: requests.Response) -> None:
        """Raise the mapped exception for a non-2xx response; do nothing otherwise."""
        if response.ok:
            return
        body = response_body(response)
        core = exception_for_status(response.status_code)
        reason = response.reason or "error"
        message = error_message(body, f"HTTP {response.status_code} {reason}")
        where = f"{response.request.method} {_path_of(response.url)}" if response.request else ""
        if where:
            message = f"{message} ({where})"
        extra: dict[str, Any] = {}
        if core is RateLimitError:
            extra["retry_after"] = parse_retry_after(response.headers.get("Retry-After"))
        raise self._error(core, message, response.status_code, body, **extra)

    # ------------------------------------------------------------------ requests

    def url_for(self, path: str) -> str:
        """Resolve ``path`` against :attr:`base_url`.

        Absolute URLs (e.g. a ``nextPageUrl``) are allowed only on the same scheme and
        host as ``base_url``, so credentials are never sent to another origin.
        """
        if path.startswith(("http://", "https://")):
            parts = urlsplit(path)
            if (parts.scheme.lower(), parts.netloc.lower()) != self._origin:
                raise self._error(
                    APIError, f"Refusing to send credentials to another origin: {parts.netloc}"
                )
            return path
        if not path:
            return self.base_url
        return f"{self.base_url}/{path.lstrip('/')}"

    def request_raw(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        json: Any = None,
        data: Any = None,
        headers: Optional[Mapping[str, str]] = None,
        files: Any = None,
        timeout: Optional[float] = None,
        raise_for_status: bool = True,
    ) -> requests.Response:
        """Send a request with retries and return the ``requests.Response``.

        Raises:
            AuthenticationError, ForbiddenError, NotFoundError, RateLimitError,
            ServerError, APIError: the product's subclasses, when ``error_map`` is set.
        """
        method = method.upper()
        url = self.url_for(path)
        idempotent = method in IDEMPOTENT_METHODS
        reauthenticated = False
        attempt = 0
        while True:
            self.logger.debug("%s %s (attempt %d)", method, _path_of(url), attempt + 1)
            try:
                response = self.session.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    data=data,
                    headers=headers,
                    files=files,
                    auth=self.auth,
                    timeout=self.timeout if timeout is None else timeout,
                    verify=self.verify,
                )
            except MSPError as exc:  # raised by an auth strategy (e.g. token fetch)
                raise self._remap(exc) from exc
            except (requests.ConnectionError, requests.Timeout) as exc:
                if idempotent and attempt < self.max_retries:
                    wait = self._backoff(attempt)
                    self.logger.warning(
                        "%s on %s %s, retrying in %.1fs (%d/%d)",
                        type(exc).__name__,
                        method,
                        _path_of(url),
                        wait,
                        attempt + 1,
                        self.max_retries,
                    )
                    self._sleep(wait)
                    attempt += 1
                    continue
                raise self._error(
                    APIError, f"Network error on {method} {_path_of(url)}: {exc}"
                ) from exc
            except requests.RequestException as exc:
                raise self._error(
                    APIError, f"Request failed on {method} {_path_of(url)}: {exc}"
                ) from exc

            status = response.status_code
            if status == 401 and not reauthenticated and _invalidate(self.auth):
                # Cached token was rejected (revoked/expired early): fetch a fresh one once.
                self.logger.info("401 on %s %s, refreshing credentials", method, _path_of(url))
                reauthenticated = True
                continue

            retryable = status == 429 or (idempotent and status in _RETRYABLE_SERVER_STATUSES)
            if retryable and attempt < self.max_retries:
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                if retry_after is not None and retry_after > self.max_retry_wait:
                    self.logger.warning(
                        "Server asked to wait %.0fs (> max_retry_wait); not retrying", retry_after
                    )
                else:
                    wait = retry_after if retry_after is not None else self._backoff(attempt)
                    self.logger.warning(
                        "HTTP %d on %s %s, retrying in %.1fs (%d/%d)",
                        status,
                        method,
                        _path_of(url),
                        wait,
                        attempt + 1,
                        self.max_retries,
                    )
                    self._sleep(wait)
                    attempt += 1
                    continue

            if raise_for_status:
                self.raise_for_status(response)
            return response

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        json: Any = None,
        data: Any = None,
        headers: Optional[Mapping[str, str]] = None,
        files: Any = None,
        timeout: Optional[float] = None,
    ) -> Any:
        """Send a request and return the parsed body (see :func:`response_body`)."""
        response = self.request_raw(
            method,
            path,
            params=params,
            json=json,
            data=data,
            headers=headers,
            files=files,
            timeout=timeout,
        )
        return response_body(response)

    def get(self, path: str, params: Optional[Mapping[str, Any]] = None, **kwargs: Any) -> Any:
        """``GET`` and return the parsed body."""
        return self.request("GET", path, params=params, **kwargs)

    def post(self, path: str, json: Any = None, **kwargs: Any) -> Any:
        """``POST`` a JSON body and return the parsed body."""
        return self.request("POST", path, json=json, **kwargs)

    def put(self, path: str, json: Any = None, **kwargs: Any) -> Any:
        """``PUT`` a JSON body and return the parsed body."""
        return self.request("PUT", path, json=json, **kwargs)

    def patch(self, path: str, json: Any = None, **kwargs: Any) -> Any:
        """``PATCH`` a JSON body and return the parsed body."""
        return self.request("PATCH", path, json=json, **kwargs)

    def delete(self, path: str, params: Optional[Mapping[str, Any]] = None, **kwargs: Any) -> Any:
        """``DELETE`` and return the parsed body (``None`` for an empty 204)."""
        return self.request("DELETE", path, params=params, **kwargs)

    def _backoff(self, attempt: int) -> float:
        return float(min(self.max_retry_wait, self.retry_backoff_base ** (attempt + 1)))


def _invalidate(auth: Optional[AuthBase]) -> bool:
    invalidate = getattr(auth, "invalidate", None)
    return bool(invalidate()) if callable(invalidate) else False


def _path_of(url: str) -> str:
    """URL without the query string, so query-borne secrets never reach the logs."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}" if parts.netloc else parts.path
