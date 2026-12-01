from datetime import datetime, timedelta, timezone
from email.utils import format_datetime as http_date

import pytest
import requests
import responses

from mspcore import (
    APIError,
    AuthenticationError,
    ConfigurationError,
    ForbiddenError,
    HTTPClient,
    MSPError,
    NotFoundError,
    RateLimitError,
    ServerError,
    build_error_map,
)
from mspcore.auth import AuthStrategy, HeaderAuth
from mspcore.client import (
    error_message,
    exception_for_status,
    parse_retry_after,
    response_body,
)

BASE = "https://api.example.com/v1"


# --------------------------------------------------------------------- helpers


def _response(content: bytes, content_type: str = "", status: int = 200) -> requests.Response:
    r = requests.Response()
    r._content = content
    r.status_code = status
    if content_type:
        r.headers["Content-Type"] = content_type
    r.encoding = "utf-8"
    return r


def test_response_body_variants() -> None:
    assert response_body(_response(b"")) is None
    assert response_body(_response(b"   ")) is None
    assert response_body(_response(b'{"a":1}', "application/json")) == {"a": 1}
    assert response_body(_response(b'[{"a":1}]', "text/plain")) == [{"a": 1}]  # sniffed
    assert response_body(_response(b"{not json", "application/json")) == "{not json"
    assert response_body(_response(b"<html>oops</html>", "text/html")) == "<html>oops</html>"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"message": "m"}, "m"),
        ({"Message": "M"}, "M"),
        ({"error": "invalid_grant", "error_description": "bad pw"}, "bad pw"),
        ({"error": "invalid_grant"}, "invalid_grant"),
        ({"error": {"code": "x", "message": "odata"}}, "odata"),
        ({"errors": [{"title": "t1"}, {"detail": "d2"}]}, "t1; d2"),
        ({"errors": {"name": ["required", "too short"]}}, "name: required; too short"),
        ({"errors": "flat"}, "flat"),
        ({"title": "Problem", "status": 400}, "Problem"),
        ([{"message": "first"}], "first"),
        ("  text body  ", "text body"),
        ("", "dflt"),
        ({"errors": [{}]}, "dflt"),
        ({"unrelated": 1}, "dflt"),
        (None, "dflt"),
        (42, "dflt"),
    ],
)
def test_error_message(body: object, expected: str) -> None:
    assert error_message(body, "dflt") == expected


def test_exception_for_status() -> None:
    assert exception_for_status(401) is AuthenticationError
    assert exception_for_status(403) is ForbiddenError
    assert exception_for_status(404) is NotFoundError
    assert exception_for_status(429) is RateLimitError
    assert exception_for_status(503) is ServerError
    assert exception_for_status(400) is APIError


def test_parse_retry_after() -> None:
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("7") == 7.0
    assert parse_retry_after("-3") == 0.0
    assert parse_retry_after("soon") is None
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert parse_retry_after(http_date(now + timedelta(seconds=30), usegmt=True), now) == 30.0
    assert parse_retry_after("Thu, 01 Jan 2026 00:00:10", now) == 10.0  # no zone → UTC


# --------------------------------------------------------------------- construction


def test_constructor_validation() -> None:
    with pytest.raises(ConfigurationError):
        HTTPClient("")
    with pytest.raises(ConfigurationError):
        HTTPClient(BASE, max_retries=-1)


def test_defaults_and_repr() -> None:
    c = HTTPClient(BASE + "/", headers={"X-Extra": "1"})
    assert c.base_url == BASE
    assert repr(c) == f"HTTPClient(base_url='{BASE}')"
    assert c.session.headers["User-Agent"].startswith("mspcore/")
    assert c.session.headers["X-Extra"] == "1"
    with c as same:
        assert same is c


def test_url_for() -> None:
    c = HTTPClient(BASE)
    assert c.url_for("orgs") == f"{BASE}/orgs"
    assert c.url_for("/orgs") == f"{BASE}/orgs"
    assert c.url_for("") == BASE
    assert c.url_for("https://API.example.com/v1/orgs?page=2") == (
        "https://API.example.com/v1/orgs?page=2"
    )
    with pytest.raises(APIError, match="another origin"):
        c.url_for("https://evil.example.net/steal")
    with pytest.raises(APIError):
        c.url_for("http://api.example.com/v1/downgrade")


class EnvClient(HTTPClient):
    env_prefix = "ACME"
    env_vars = {**HTTPClient.env_vars, "api_key": "API_KEY"}
    env_required = ("base_url", "api_key")

    def __init__(self, base_url: str, api_key: str, **kwargs: object) -> None:
        super().__init__(base_url, HeaderAuth("x-api-key", api_key), **kwargs)  # type: ignore[arg-type]
        self.api_key = api_key


def test_from_env() -> None:
    env = {"ACME_BASE_URL": BASE, "ACME_API_KEY": "k", "ACME_TIMEOUT": "9", "ACME_MAX_RETRIES": "1"}
    c = EnvClient.from_env(environ=env)
    assert (c.base_url, c.api_key, c.timeout, c.max_retries) == (BASE, "k", 9.0, 1)
    c2 = EnvClient.from_env("OTHER", environ={"OTHER_BASE_URL": BASE}, api_key="override")
    assert c2.api_key == "override"


def test_from_env_errors() -> None:
    with pytest.raises(ConfigurationError, match="ACME_API_KEY"):
        EnvClient.from_env(environ={"ACME_BASE_URL": BASE})
    with pytest.raises(ConfigurationError, match="needs a prefix"):
        HTTPClient.from_env(environ={})


def test_from_env_raises_product_error() -> None:
    class AcmeError(MSPError):
        pass

    class AcmeConfig(AcmeError, ConfigurationError):
        pass

    class Product(EnvClient):
        error_map = build_error_map(AcmeError, AcmeConfig)

    with pytest.raises(AcmeConfig):
        Product.from_env(environ={})


# --------------------------------------------------------------------- requests


@responses.activate
def test_verbs_and_body_parsing(client: HTTPClient) -> None:
    responses.get(
        f"{BASE}/orgs",
        json={"data": []},
        match=[responses.matchers.query_param_matcher({"a": "1"})],
    )
    responses.post(
        f"{BASE}/orgs", json={"id": 1}, match=[responses.matchers.json_params_matcher({"n": "x"})]
    )
    responses.put(f"{BASE}/orgs/1", json={"id": 1})
    responses.patch(f"{BASE}/orgs/1", body="ok", content_type="text/plain")
    responses.delete(f"{BASE}/orgs/1", status=204)
    assert client.get("orgs", params={"a": 1}) == {"data": []}
    assert client.post("orgs", json={"n": "x"}) == {"id": 1}
    assert client.put("orgs/1", json={}) == {"id": 1}
    assert client.patch("orgs/1", json={}) == "ok"
    assert client.delete("orgs/1") is None


@responses.activate
def test_auth_is_applied() -> None:
    responses.get(
        f"{BASE}/me", json={}, match=[responses.matchers.header_matcher({"x-api-key": "k"})]
    )
    HTTPClient(BASE, HeaderAuth("x-api-key", "k")).get("me")


@pytest.mark.parametrize(
    ("status", "exc"),
    [
        (400, APIError),
        (401, AuthenticationError),
        (403, ForbiddenError),
        (404, NotFoundError),
        (409, APIError),
        (500, ServerError),
    ],
)
@responses.activate
def test_status_mapping(status: int, exc: type, client: HTTPClient) -> None:
    responses.post(f"{BASE}/x", json={"message": "nope"}, status=status)
    with pytest.raises(exc) as info:
        client.post("x", json={})
    assert info.value.status_code == status
    assert info.value.response == {"message": "nope"}
    assert "nope" in str(info.value) and "POST" in str(info.value)


@responses.activate
def test_error_without_body(client: HTTPClient) -> None:
    responses.post(f"{BASE}/x", status=418)
    with pytest.raises(APIError, match="HTTP 418"):
        client.post("x")


@responses.activate
def test_raise_for_status_false(client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", status=404)
    assert client.request_raw("GET", "x", raise_for_status=False).status_code == 404


@responses.activate
def test_429_retries_with_retry_after(no_sleep: list, client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", status=429, headers={"Retry-After": "3"})
    responses.get(f"{BASE}/x", status=429)
    responses.get(f"{BASE}/x", json={"ok": True})
    assert client.get("x") == {"ok": True}
    assert no_sleep == [3.0, 4.0]  # Retry-After honoured, then 2 ** 2 backoff


@responses.activate
def test_429_exhausted(no_sleep: list, client: HTTPClient) -> None:
    for _ in range(4):
        responses.post(f"{BASE}/x", status=429, headers={"Retry-After": "1"})
    with pytest.raises(RateLimitError) as info:
        client.post("x")  # 429 is retried even for POST: the server did not process it
    assert info.value.retry_after == 1.0
    assert no_sleep == [1.0, 1.0, 1.0]


@responses.activate
def test_429_retry_after_too_long(no_sleep: list) -> None:
    c = HTTPClient(BASE, max_retry_wait=10)
    responses.get(f"{BASE}/x", status=429, headers={"Retry-After": "3600"})
    with pytest.raises(RateLimitError) as info:
        c.get("x")
    assert info.value.retry_after == 3600.0
    assert no_sleep == []


@responses.activate
def test_backoff_is_capped(no_sleep: list) -> None:
    c = HTTPClient(BASE, max_retries=2, retry_backoff_base=100, max_retry_wait=5)
    for _ in range(3):
        responses.get(f"{BASE}/x", status=503)
    with pytest.raises(ServerError):
        c.get("x")
    assert no_sleep == [5.0, 5.0]


@responses.activate
def test_5xx_retried_only_for_idempotent(no_sleep: list, client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", status=502)
    responses.get(f"{BASE}/x", json=[1])
    assert client.get("x") == [1]
    responses.post(f"{BASE}/y", status=503)
    with pytest.raises(ServerError):
        client.post("y")
    assert no_sleep == [2.0]


@responses.activate
def test_network_errors(no_sleep: list, client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", body=requests.ConnectionError("down"))
    responses.get(f"{BASE}/x", json={})
    assert client.get("x") == {}
    responses.post(f"{BASE}/y", body=requests.Timeout("slow"))
    with pytest.raises(APIError, match="Network error"):
        client.post("y")
    responses.get(f"{BASE}/z", body=requests.exceptions.InvalidHeader("bad"))
    with pytest.raises(APIError, match="Request failed"):
        client.get("z")
    assert no_sleep == [2.0]


@responses.activate
def test_network_errors_exhausted(no_sleep: list) -> None:
    c = HTTPClient(BASE, max_retries=1)
    responses.get(f"{BASE}/x", body=requests.ConnectionError("down"))
    responses.get(f"{BASE}/x", body=requests.ConnectionError("down"))
    with pytest.raises(APIError) as info:
        c.get("x")
    assert isinstance(info.value.__cause__, requests.ConnectionError)


class _Refreshable(AuthStrategy):
    def __init__(self) -> None:
        self.token = "old"
        self.invalidations = 0

    def apply(self, request: requests.PreparedRequest) -> None:
        request.headers["Authorization"] = f"Bearer {self.token}"

    def invalidate(self) -> bool:
        self.invalidations += 1
        self.token = "new"
        return True


@responses.activate
def test_401_refreshes_once() -> None:
    auth = _Refreshable()
    c = HTTPClient(BASE, auth)
    responses.get(
        f"{BASE}/x",
        status=401,
        match=[responses.matchers.header_matcher({"Authorization": "Bearer old"})],
    )
    responses.get(
        f"{BASE}/x",
        json={"ok": 1},
        match=[responses.matchers.header_matcher({"Authorization": "Bearer new"})],
    )
    assert c.get("x") == {"ok": 1}
    assert auth.invalidations == 1


@responses.activate
def test_401_twice_raises() -> None:
    auth = _Refreshable()
    c = HTTPClient(BASE, auth)
    responses.get(f"{BASE}/x", status=401)
    responses.get(f"{BASE}/x", status=401)
    with pytest.raises(AuthenticationError):
        c.get("x")
    assert auth.invalidations == 1


@responses.activate
def test_static_auth_401_not_retried() -> None:
    responses.get(f"{BASE}/x", status=401)
    with pytest.raises(AuthenticationError):
        HTTPClient(BASE, HeaderAuth("k", "v")).get("x")
    assert len(responses.calls) == 1


# --------------------------------------------------------------------- product mapping


class AcmeError(MSPError):
    pass


class AcmeAuthError(AcmeError, AuthenticationError):
    pass


class AcmeAPIError(AcmeError, APIError):
    pass


class AcmeNotFound(AcmeAPIError, NotFoundError):
    pass


class AcmeRateLimit(AcmeAPIError, RateLimitError):
    pass


class AcmeClient(HTTPClient):
    error_map = build_error_map(AcmeError, AcmeAuthError, AcmeAPIError, AcmeNotFound, AcmeRateLimit)


@responses.activate
def test_product_error_classes(no_sleep: list) -> None:
    c = AcmeClient(BASE, max_retries=0)
    responses.get(f"{BASE}/nf", status=404)
    responses.get(f"{BASE}/rl", status=429, headers={"Retry-After": "2"})
    responses.get(f"{BASE}/5xx", status=500)
    responses.get(f"{BASE}/net", body=requests.ConnectionError())
    with pytest.raises(AcmeNotFound):
        c.get("nf")
    with pytest.raises(AcmeRateLimit) as rl:
        c.get("rl")
    assert rl.value.retry_after == 2.0
    with pytest.raises(AcmeAPIError) as se:
        c.get("5xx")
    assert isinstance(se.value, ServerError)  # synthesised AcmeAPIError + ServerError
    with pytest.raises(AcmeAPIError):
        c.get("net")
    with pytest.raises(AcmeError):
        c.url_for("https://elsewhere.example.org/")


class _FailingAuth(AuthStrategy):
    def __init__(self, exc: MSPError) -> None:
        self.exc = exc

    def apply(self, request: requests.PreparedRequest) -> None:
        raise self.exc


@responses.activate
def test_auth_errors_are_remapped() -> None:
    c = AcmeClient(BASE, _FailingAuth(AuthenticationError("token refused", 400, {"e": 1})))
    with pytest.raises(AcmeAuthError) as info:
        c.get("x")
    assert info.value.status_code == 400 and info.value.response == {"e": 1}

    c2 = AcmeClient(BASE, _FailingAuth(RateLimitError("slow", retry_after=4)))
    with pytest.raises(AcmeRateLimit) as rl:
        c2.get("x")
    assert rl.value.retry_after == 4

    already = AcmeAuthError("x")
    c3 = AcmeClient(BASE, _FailingAuth(already))
    with pytest.raises(AcmeAuthError) as same:
        c3.get("x")
    assert same.value is already


def test_logging_never_includes_query(caplog: pytest.LogCaptureFixture, no_sleep: list) -> None:
    with responses.RequestsMock() as rsps:
        rsps.get(f"{BASE}/x", status=429)
        rsps.get(f"{BASE}/x", json={})
        caplog.set_level("DEBUG")
        HTTPClient(BASE).get("x", params={"api_key": "SECRET"})
    assert "SECRET" not in caplog.text
    assert "/v1/x" in caplog.text
