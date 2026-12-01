"""Record a real API call as a sanitised JSON fixture, and replay it with ``responses``.

The day a client first meets a live system::

    from mspcore.testing import FixtureRecorder, Sanitiser

    scrub = Sanitiser(replacements={"realtenant.example.net": "tenant.example.com",
                                    "Real Customer Pty Ltd": "Example Customer"})
    with FixtureRecorder(client, "tests/fixtures", sanitiser=scrub):
        client.get("/organizations")      # writes tests/fixtures/get_organizations.json

Then in tests::

    add_fixture(mocked_responses, "tests/fixtures/get_organizations.json")

**Always read a recorded fixture before committing it.** The sanitiser removes the usual
suspects (credential-looking keys, auth headers, cookies, email addresses and any values
you list), but it cannot know every identifying value in a payload.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Callable, Optional, Union
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from ..client import response_body

__all__ = [
    "REDACTED",
    "DEFAULT_REDACT_KEYS",
    "DEFAULT_REDACT_HEADERS",
    "Sanitiser",
    "record_response",
    "FixtureRecorder",
    "load_fixture",
    "add_fixture",
]

REDACTED = "REDACTED"

#: Key fragments (case/``-``/``_`` insensitive) whose values are always redacted.
DEFAULT_REDACT_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "apikey",
        "privatekey",
        "authorization",
        "credential",
        "sessionid",
        "cookie",
        "integrationcode",
        "otp",
        "mfa",
    }
)

#: Response headers dropped from fixtures.
DEFAULT_REDACT_HEADERS: frozenset[str] = frozenset(
    {"set-cookie", "cookie", "authorization", "www-authenticate", "x-api-key"}
)

#: Response headers dropped as noise (they change every call and add nothing).
_NOISE_HEADERS = frozenset(
    {
        "date",
        "connection",
        "keep-alive",
        "transfer-encoding",
        "content-length",
        "server",
        "strict-transport-security",
        "x-request-id",
        "request-context",
        "x-correlation-id",
        "cf-ray",
        "x-amzn-requestid",
        "x-amz-cf-id",
        "x-amzn-trace-id",
        "via",
        "age",
    }
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _norm(key: str) -> str:
    return key.lower().replace("-", "").replace("_", "").replace(" ", "")


class Sanitiser:
    """Scrub secrets and identifying values out of a recorded call.

    Args:
        redact_keys: Key fragments whose values become ``"REDACTED"`` (matched against
            normalised key names, so ``"apikey"`` also hits ``api_key`` and ``X-Api-Key``).
            Replaces the defaults; use ``extra_redact_keys`` to add to them.
        extra_redact_keys: Added to ``redact_keys``.
        replacements: ``{real: fake}`` substitutions applied (case-insensitively) to every
            string in the URL, headers and body. Put tenant hostnames, company names,
            usernames and similar here.
        patterns: ``[(regex, replacement)]`` applied to every string.
        scrub_emails: Replace email addresses with ``user@example.com``.
        drop_headers: Response header names to drop (case-insensitive).
    """

    def __init__(
        self,
        *,
        redact_keys: Optional[Iterable[str]] = None,
        extra_redact_keys: Iterable[str] = (),
        replacements: Optional[Mapping[str, str]] = None,
        patterns: Iterable[tuple[Union[str, re.Pattern[str]], str]] = (),
        scrub_emails: bool = True,
        drop_headers: Optional[Iterable[str]] = None,
    ) -> None:
        keys = DEFAULT_REDACT_KEYS if redact_keys is None else redact_keys
        self.redact_keys = frozenset(_norm(k) for k in (*keys, *extra_redact_keys))
        # Longest first, so "acme.example.net" wins over "acme".
        self.replacements = sorted(
            (replacements or {}).items(), key=lambda kv: len(kv[0]), reverse=True
        )
        self._replacement_res = [
            (re.compile(re.escape(real), re.IGNORECASE), fake)
            for real, fake in self.replacements
            if real
        ]
        self.patterns = [(re.compile(p) if isinstance(p, str) else p, repl) for p, repl in patterns]
        self.scrub_emails = scrub_emails
        self.drop_headers = frozenset(
            h.lower() for h in (DEFAULT_REDACT_HEADERS if drop_headers is None else drop_headers)
        )

    def is_sensitive_key(self, key: str) -> bool:
        """True if ``key`` looks like it holds a credential."""
        normalised = _norm(key)
        return any(fragment in normalised for fragment in self.redact_keys)

    def text(self, value: str) -> str:
        """Apply replacements, patterns and email scrubbing to a string."""
        for regex, fake in self._replacement_res:
            value = regex.sub(fake, value)
        for regex, repl in self.patterns:
            value = regex.sub(repl, value)
        if self.scrub_emails:
            value = _EMAIL_RE.sub("user@example.com", value)
        return value

    def data(self, value: Any) -> Any:
        """Recursively sanitise a parsed JSON value."""
        if isinstance(value, Mapping):
            out: dict[str, Any] = {}
            for key, item in value.items():
                clean_key = self.text(str(key))
                if self.is_sensitive_key(str(key)) and item not in (None, "", [], {}):
                    out[clean_key] = REDACTED
                else:
                    out[clean_key] = self.data(item)
            return out
        if isinstance(value, list):
            return [self.data(v) for v in value]
        if isinstance(value, str):
            return self.text(value)
        return value

    def url(self, url: str) -> str:
        """Sanitise a URL: redact sensitive query parameters, then apply text rules."""
        parts = urlsplit(url)
        query = [
            (k, REDACTED if self.is_sensitive_key(k) else v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
        ]
        rebuilt = urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query, safe="[]$@:/,"), "")
        )
        return self.text(rebuilt)

    def headers(self, headers: Mapping[str, str]) -> dict[str, str]:
        """Keep useful response headers; drop secrets and per-call noise."""
        out: dict[str, str] = {}
        for name, value in headers.items():
            lower = name.lower()
            if lower in self.drop_headers or lower in _NOISE_HEADERS:
                continue
            out[name] = REDACTED if self.is_sensitive_key(name) else self.text(value)
        return out


def _fixture_from(response: requests.Response, sanitiser: Sanitiser) -> dict[str, Any]:
    request = response.request
    method = (request.method or "GET") if request is not None else "GET"
    body = response_body(response)
    return {
        "request": {"method": method, "url": sanitiser.url(response.url)},
        "response": {
            "status": response.status_code,
            "headers": sanitiser.headers(response.headers),
            "body": sanitiser.data(body),
        },
    }


def record_response(
    response: requests.Response,
    path: Union[str, Path],
    sanitiser: Optional[Sanitiser] = None,
) -> dict[str, Any]:
    """Sanitise ``response`` and write it to ``path`` as JSON. Returns the fixture dict."""
    fixture = _fixture_from(response, sanitiser or Sanitiser())
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(fixture, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return fixture


def _default_name(response: requests.Response, index: int) -> str:
    method = (response.request.method or "get").lower() if response.request else "get"
    path = urlsplit(response.url).path.strip("/")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_") or "root"
    suffix = f"_{index}" if index > 1 else ""
    return f"{method}_{slug}{suffix}.json"


class FixtureRecorder:
    """Context manager that saves every response a client receives as a fixture.

    Args:
        client: An :class:`~mspcore.client.HTTPClient` or a ``requests.Session``.
        directory: Where fixture files go (created if needed).
        sanitiser: The :class:`Sanitiser` to apply (a default one if omitted).
        name: ``(response, index) -> filename``; ``index`` counts repeats of the same
            default name, starting at 1.

    Attributes:
        paths: Files written so far.
    """

    def __init__(
        self,
        client: Any,
        directory: Union[str, Path],
        *,
        sanitiser: Optional[Sanitiser] = None,
        name: Optional[Callable[[requests.Response, int], str]] = None,
    ) -> None:
        session = getattr(client, "session", client)
        if not isinstance(session, requests.Session):
            raise TypeError("FixtureRecorder needs an HTTPClient or a requests.Session")
        self.session = session
        self.directory = Path(directory)
        self.sanitiser = sanitiser or Sanitiser()
        self.name = name or _default_name
        self.paths: list[Path] = []
        self._counts: dict[str, int] = {}

    def _hook(self, response: requests.Response, *args: Any, **kwargs: Any) -> None:
        base = _default_name(response, 1)
        self._counts[base] = self._counts.get(base, 0) + 1
        filename = self.name(response, self._counts[base])
        path = self.directory / filename
        record_response(response, path, self.sanitiser)
        self.paths.append(path)

    def __enter__(self) -> FixtureRecorder:
        self.session.hooks.setdefault("response", []).append(self._hook)
        return self

    def __exit__(self, *exc_info: object) -> None:
        hooks = self.session.hooks.get("response", [])
        if self._hook in hooks:
            hooks.remove(self._hook)


def load_fixture(path: Union[str, Path]) -> dict[str, Any]:
    """Read a fixture written by :func:`record_response`."""
    data: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
    return data


def add_fixture(
    mock: Any,
    fixture: Union[str, Path, Mapping[str, Any]],
    *,
    url: Optional[str] = None,
    method: Optional[str] = None,
) -> Any:
    """Register a fixture with a ``responses.RequestsMock`` (or the ``responses`` module).

    ``url``/``method`` override what was recorded (e.g. to point at a test base URL).
    Returns the registered ``responses.Response``.
    """
    data = load_fixture(fixture) if isinstance(fixture, (str, Path)) else fixture
    req, resp = data["request"], data["response"]
    headers = dict(resp.get("headers") or {})
    content_type = next((v for k, v in headers.items() if k.lower() == "content-type"), None)
    headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
    body = resp.get("body")
    kwargs: dict[str, Any] = {"status": resp.get("status", 200), "headers": headers}
    if isinstance(body, (dict, list)):
        kwargs["json"] = body
    else:
        kwargs["body"] = "" if body is None else str(body)
        if content_type:
            kwargs["content_type"] = content_type
    return mock.add(method or req["method"], url or req["url"], **kwargs)
