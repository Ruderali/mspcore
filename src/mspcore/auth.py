"""Authentication strategies.

Each strategy is a ``requests.auth.AuthBase``, so it works with :class:`HTTPClient`
(``HTTPClient(url, auth=...)``) or a plain ``requests.Session``. Credentials are held as
:class:`~mspcore.secret.SecretString` and every strategy's ``repr()`` is masked.

=========================  ===========================================================
Style                      Class
=========================  ===========================================================
one static header          :class:`HeaderAuth` (``x-api-key: ...``, ``Bearer ...``)
several static headers     :class:`MultiHeaderAuth`
HTTP basic                 :class:`BasicAuth`
OAuth2 client credentials  :class:`OAuth2ClientCredentials` (token cached until expiry)
OAuth2 password grant      :class:`OAuth2PasswordGrant` (uses refresh tokens if issued)
=========================  ===========================================================
"""

from __future__ import annotations

import base64
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Optional, Union

import requests
from cachetools import TLRUCache
from requests.auth import AuthBase

from .client import error_message, exception_for_status, response_body
from .exceptions import APIError, AuthenticationError, ConfigurationError, MSPError
from .secret import SecretString

__all__ = [
    "AuthStrategy",
    "HeaderAuth",
    "MultiHeaderAuth",
    "BasicAuth",
    "OAuth2Token",
    "OAuth2Auth",
    "OAuth2ClientCredentials",
    "OAuth2PasswordGrant",
    "basic_auth_header",
]

Secret = Union[str, SecretString]


def _now() -> float:
    """Monotonic clock for token expiry (a seam for tests)."""
    return time.monotonic()


def _secret(value: Optional[Secret], name: str) -> SecretString:
    if value is None or (isinstance(value, str) and value == ""):
        raise ConfigurationError(f"{name} is required")
    return SecretString(value)


def basic_auth_header(username: str, password: str) -> str:
    """Return ``"Basic <base64(username:password)>"`` (UTF-8 encoded)."""
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return f"Basic {token}"


class AuthStrategy(AuthBase):
    """Base class: implement :meth:`apply`; optionally :meth:`invalidate`."""

    def __call__(self, r: requests.PreparedRequest) -> requests.PreparedRequest:
        self.apply(r)
        return r

    def apply(self, request: requests.PreparedRequest) -> None:
        """Add credentials to ``request`` in place."""
        raise NotImplementedError

    def invalidate(self) -> bool:
        """Drop cached credentials after a 401.

        Return ``True`` if a retry could succeed (fresh credentials will be fetched),
        ``False`` for static credentials. :class:`HTTPClient` retries once on ``True``.
        """
        return False

    def __repr__(self) -> str:
        return f"{type(self).__name__}(***)"


class HeaderAuth(AuthStrategy):
    """Send a credential in one header.

    Args:
        header: Header name, e.g. ``"x-api-key"`` or ``"Authorization"``.
        value: The credential.
        scheme: Optional prefix, e.g. ``"Bearer"`` gives ``Authorization: Bearer <value>``.

    Example:
        >>> HeaderAuth("x-api-key", "abc")
        HeaderAuth(header='x-api-key')
    """

    def __init__(self, header: str, value: Secret, *, scheme: Optional[str] = None) -> None:
        if not header:
            raise ConfigurationError("header is required")
        self.header = header
        self.scheme = scheme
        self._value = _secret(value, header)

    @classmethod
    def bearer(cls, token: Secret) -> HeaderAuth:
        """``Authorization: Bearer <token>`` for a static (non-expiring) token."""
        return cls("Authorization", token, scheme="Bearer")

    def apply(self, request: requests.PreparedRequest) -> None:
        value = self._value.get_secret_value()
        request.headers[self.header] = f"{self.scheme} {value}" if self.scheme else value

    def __repr__(self) -> str:
        return f"{type(self).__name__}(header={self.header!r})"


class MultiHeaderAuth(AuthStrategy):
    """Send several credential headers on every request.

    Values may be plain strings (non-secret identifiers) or secrets; all are stored as
    :class:`SecretString` and none appear in ``repr()``.

    Example:
        >>> MultiHeaderAuth({"ApiIntegrationCode": "X", "UserName": "u", "Secret": "s"})
        MultiHeaderAuth(headers=['ApiIntegrationCode', 'UserName', 'Secret'])
    """

    def __init__(self, headers: Mapping[str, Secret]) -> None:
        if not headers:
            raise ConfigurationError("at least one header is required")
        self._headers = {name: _secret(value, name) for name, value in headers.items()}

    @property
    def header_names(self) -> list[str]:
        """The header names sent (values are never exposed)."""
        return list(self._headers)

    def apply(self, request: requests.PreparedRequest) -> None:
        for name, value in self._headers.items():
            request.headers[name] = value.get_secret_value()

    def __repr__(self) -> str:
        return f"{type(self).__name__}(headers={self.header_names!r})"


class BasicAuth(AuthStrategy):
    """HTTP basic authentication (``Authorization: Basic base64(user:pass)``)."""

    def __init__(self, username: str, password: Secret) -> None:
        if not username:
            raise ConfigurationError("username is required")
        self.username = username
        self._password = SecretString(password)

    def apply(self, request: requests.PreparedRequest) -> None:
        request.headers["Authorization"] = basic_auth_header(
            self.username, self._password.get_secret_value()
        )

    def __repr__(self) -> str:
        return f"{type(self).__name__}(username={self.username!r})"


@dataclass(frozen=True)
class OAuth2Token:
    """A token endpoint response. ``access_token`` and ``refresh_token`` are masked."""

    access_token: SecretString
    token_type: str = "Bearer"
    expires_in: float = 3600.0
    refresh_token: Optional[SecretString] = None
    scope: Optional[str] = None
    obtained_at: float = field(default_factory=lambda: _now())
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @property
    def expires_at(self) -> float:
        """Monotonic-clock timestamp at which the token expires."""
        return self.obtained_at + self.expires_in


class OAuth2Auth(AuthStrategy):
    """Shared machinery for OAuth2 token grants: fetch, cache, refresh, apply.

    Subclasses implement :meth:`_grant_data`. Tokens are cached in a
    ``cachetools.TLRUCache`` until ``expires_in - expiry_leeway`` seconds have passed.
    Thread-safe.

    Args:
        token_url: Absolute token endpoint URL.
        client_id: OAuth2 client id (optional for some password-grant APIs).
        client_secret: OAuth2 client secret.
        scope: Space-separated scope string (or a list, joined with spaces).
        extra_params: Extra form fields for the token request (e.g. ``resource``,
            ``audience``).
        client_auth: ``"body"`` sends client id/secret as form fields; ``"basic"`` sends
            them as an HTTP basic header (RFC 6749 §2.3.1).
        timeout: Token request timeout in seconds.
        expiry_leeway: Refresh this many seconds before the token actually expires.
        default_expires_in: Lifetime assumed when the server omits ``expires_in``.
        session: ``requests.Session`` for token calls (a private one by default).
        verify: TLS verification for token calls.
    """

    def __init__(
        self,
        token_url: str,
        *,
        client_id: Optional[str] = None,
        client_secret: Optional[Secret] = None,
        scope: Union[str, list[str], None] = None,
        extra_params: Optional[Mapping[str, str]] = None,
        client_auth: str = "body",
        timeout: float = 30.0,
        expiry_leeway: float = 60.0,
        default_expires_in: float = 3600.0,
        session: Optional[requests.Session] = None,
        verify: Union[bool, str] = True,
    ) -> None:
        if not token_url:
            raise ConfigurationError("token_url is required")
        if client_auth not in ("body", "basic"):
            raise ConfigurationError("client_auth must be 'body' or 'basic'")
        self.token_url = token_url
        self.client_id = client_id
        self._client_secret = SecretString(client_secret) if client_secret is not None else None
        self.scope = " ".join(scope) if isinstance(scope, list) else scope
        self.extra_params = dict(extra_params or {})
        self.client_auth = client_auth
        self.timeout = timeout
        self.expiry_leeway = expiry_leeway
        self.default_expires_in = default_expires_in
        self.verify = verify
        self._session = session
        self._lock = threading.RLock()
        self._cache: TLRUCache[str, OAuth2Token] = TLRUCache(
            maxsize=1, ttu=self._ttu, timer=lambda: _now()
        )

    def _ttu(self, _key: str, token: OAuth2Token, now: float) -> float:
        return now + max(0.0, token.expires_in - self.expiry_leeway)

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
        return self._session

    # -------------------------------------------------------------- public API

    def get_token(self) -> str:
        """Return a valid access token, fetching one if none is cached."""
        return self.token.access_token.get_secret_value()

    @property
    def token(self) -> OAuth2Token:
        """The current :class:`OAuth2Token`, fetched or refreshed as needed."""
        with self._lock:
            token = self._cache.get("token")
            if token is None:
                token = self._obtain_token()
                self._cache["token"] = token
            return token

    def invalidate(self) -> bool:
        with self._lock:
            self._cache.clear()
        return True

    def apply(self, request: requests.PreparedRequest) -> None:
        token = self.token
        token_type = token.token_type if token.token_type.lower() != "bearer" else "Bearer"
        request.headers["Authorization"] = f"{token_type} {token.access_token.get_secret_value()}"

    def __repr__(self) -> str:
        return f"{type(self).__name__}(token_url={self.token_url!r}, client_id={self.client_id!r})"

    # -------------------------------------------------------------- internals

    def _grant_data(self) -> dict[str, str]:
        raise NotImplementedError

    def _obtain_token(self) -> OAuth2Token:
        return self._request_token(self._grant_data())

    def _request_token(self, data: dict[str, str]) -> OAuth2Token:
        form = dict(data)
        if self.scope and "scope" not in form:
            form["scope"] = self.scope
        form.update(self.extra_params)
        headers = {"Accept": "application/json"}
        secret = self._client_secret.get_secret_value() if self._client_secret else ""
        if self.client_auth == "basic":
            headers["Authorization"] = basic_auth_header(self.client_id or "", secret)
        else:
            if self.client_id:
                form["client_id"] = self.client_id
            if self._client_secret is not None:
                form["client_secret"] = secret
        try:
            response = self.session.post(
                self.token_url,
                data=form,
                headers=headers,
                timeout=self.timeout,
                verify=self.verify,
            )
        except requests.RequestException as exc:
            raise APIError(f"Token request to {self.token_url} failed: {exc}") from exc

        body = response_body(response)
        if not response.ok:
            status = response.status_code
            core: type[MSPError] = (
                AuthenticationError
                if status < 500 and status != 429
                else exception_for_status(status)
            )
            message = error_message(body, f"HTTP {status}")
            raise core(f"Token request failed: {message}", status, body)
        if not isinstance(body, dict) or not body.get("access_token"):
            raise AuthenticationError(
                "Token response did not contain an access_token", response.status_code, None
            )
        refresh = body.get("refresh_token")
        try:
            expires_in = float(body.get("expires_in") or self.default_expires_in)
        except (TypeError, ValueError):
            expires_in = self.default_expires_in
        return OAuth2Token(
            access_token=SecretString(str(body["access_token"])),
            token_type=str(body.get("token_type") or "Bearer"),
            expires_in=expires_in,
            refresh_token=SecretString(str(refresh)) if refresh else None,
            scope=body.get("scope"),
            raw={k: v for k, v in body.items() if k not in ("access_token", "refresh_token")},
        )


class OAuth2ClientCredentials(OAuth2Auth):
    """OAuth2 client-credentials grant, with the token cached until it expires.

    Example:
        >>> auth = OAuth2ClientCredentials(
        ...     "https://login.example.com/oauth2/token",
        ...     client_id="my-app",
        ...     client_secret="s3cret",
        ...     scope="api.read",
        ... )
    """

    def __init__(self, token_url: str, *, client_id: str, client_secret: Secret, **kwargs: Any):
        if not client_id:
            raise ConfigurationError("client_id is required")
        super().__init__(
            token_url,
            client_id=client_id,
            client_secret=_secret(client_secret, "client_secret"),
            **kwargs,
        )

    def _grant_data(self) -> dict[str, str]:
        return {"grant_type": "client_credentials"}


class OAuth2PasswordGrant(OAuth2Auth):
    """OAuth2 resource-owner password grant.

    If the server issues a ``refresh_token``, expiry is handled with the
    ``refresh_token`` grant first; if that fails, the password grant is used again.

    Example (an API that wants a fixed public client in a basic header):
        >>> auth = OAuth2PasswordGrant(
        ...     "https://api.example.com/auth/oauth/token",
        ...     username="api-key",
        ...     password="api-secret",
        ...     client_id="public-client",
        ...     client_secret="public",
        ...     client_auth="basic",
        ... )
    """

    def __init__(self, token_url: str, *, username: str, password: Secret, **kwargs: Any):
        if not username:
            raise ConfigurationError("username is required")
        super().__init__(token_url, **kwargs)
        self.username = username
        self._password = _secret(password, "password")
        self._refresh_token: Optional[SecretString] = None

    def _grant_data(self) -> dict[str, str]:
        return {
            "grant_type": "password",
            "username": self.username,
            "password": self._password.get_secret_value(),
        }

    def _obtain_token(self) -> OAuth2Token:
        token: Optional[OAuth2Token] = None
        if self._refresh_token is not None:
            try:
                token = self._request_token(
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": self._refresh_token.get_secret_value(),
                    }
                )
            except MSPError:
                token = None
        if token is None:
            token = self._request_token(self._grant_data())
        if token.refresh_token is not None:
            self._refresh_token = token.refresh_token
        return token

    def invalidate(self) -> bool:
        # A 401 means the access token was refused; don't trust its refresh token either.
        with self._lock:
            self._refresh_token = None
        return super().invalidate()
