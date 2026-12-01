import base64
import threading
from urllib.parse import parse_qs

import pytest
import requests
import responses

from mspcore import (
    APIError,
    AuthenticationError,
    BasicAuth,
    ConfigurationError,
    HeaderAuth,
    HTTPClient,
    MultiHeaderAuth,
    OAuth2ClientCredentials,
    OAuth2PasswordGrant,
    RateLimitError,
    SecretString,
    ServerError,
)
from mspcore.auth import AuthStrategy, OAuth2Auth, basic_auth_header

BASE = "https://api.example.com/v1"
TOKEN_URL = "https://login.example.com/oauth/token"


def _prepared(auth: AuthStrategy) -> requests.PreparedRequest:
    return requests.Request("GET", BASE, auth=auth).prepare()


def _form(call: responses.Call) -> dict:
    body = call.request.body
    text = body.decode() if isinstance(body, bytes) else str(body)
    return {k: v[0] for k, v in parse_qs(text).items()}


def test_base_strategy() -> None:
    with pytest.raises(NotImplementedError):
        _prepared(AuthStrategy())
    assert AuthStrategy().invalidate() is False
    assert repr(AuthStrategy()) == "AuthStrategy(***)"


def test_header_auth() -> None:
    r = _prepared(HeaderAuth("x-api-key", "k1"))
    assert r.headers["x-api-key"] == "k1"
    r = _prepared(HeaderAuth.bearer(SecretString("t")))
    assert r.headers["Authorization"] == "Bearer t"
    auth = HeaderAuth("x-api-key", "supersecret")
    assert "supersecret" not in repr(auth)
    assert auth.invalidate() is False
    with pytest.raises(ConfigurationError):
        HeaderAuth("", "v")
    with pytest.raises(ConfigurationError):
        HeaderAuth("h", "")


def test_multi_header_auth() -> None:
    auth = MultiHeaderAuth({"ApiIntegrationCode": "C", "UserName": "u@x", "Secret": "S"})
    r = _prepared(auth)
    assert (r.headers["ApiIntegrationCode"], r.headers["UserName"], r.headers["Secret"]) == (
        "C",
        "u@x",
        "S",
    )
    assert auth.header_names == ["ApiIntegrationCode", "UserName", "Secret"]
    assert "S'" not in repr(auth) and "u@x" not in repr(auth)
    with pytest.raises(ConfigurationError):
        MultiHeaderAuth({})
    with pytest.raises(ConfigurationError):
        MultiHeaderAuth({"A": None})  # type: ignore[dict-item]


def test_basic_auth() -> None:
    r = _prepared(BasicAuth("user", "pässword"))
    encoded = r.headers["Authorization"].split()[1]
    assert base64.b64decode(encoded).decode() == "user:pässword"
    assert repr(BasicAuth("user", "pw")) == "BasicAuth(username='user')"
    assert basic_auth_header("a", "b") == "Basic YTpi"
    with pytest.raises(ConfigurationError):
        BasicAuth("", "pw")


# ------------------------------------------------------------------ client credentials


def _cc(**kwargs: object) -> OAuth2ClientCredentials:
    return OAuth2ClientCredentials(
        TOKEN_URL, client_id="cid", client_secret="csecret", **kwargs  # type: ignore[arg-type]
    )


def test_client_credentials_validation() -> None:
    with pytest.raises(ConfigurationError):
        OAuth2ClientCredentials(TOKEN_URL, client_id="", client_secret="s")
    with pytest.raises(ConfigurationError):
        OAuth2ClientCredentials(TOKEN_URL, client_id="c", client_secret="")
    with pytest.raises(ConfigurationError):
        OAuth2ClientCredentials("", client_id="c", client_secret="s")
    with pytest.raises(ConfigurationError):
        _cc(client_auth="header")
    with pytest.raises(NotImplementedError):
        OAuth2Auth(TOKEN_URL)._grant_data()


@responses.activate
def test_client_credentials_fetch_and_cache() -> None:
    responses.post(
        TOKEN_URL,
        json={"access_token": "AT1", "token_type": "bearer", "expires_in": "3600", "x": 1},
    )
    responses.get(
        f"{BASE}/me",
        json={},
        match=[responses.matchers.header_matcher({"Authorization": "Bearer AT1"})],
    )
    auth = _cc(scope=["a.read", "b.read"], extra_params={"resource": "api://x"})
    client = HTTPClient(BASE, auth)
    client.get("me")
    client.get("me")
    token_calls = [c for c in responses.calls if c.request.url == TOKEN_URL]
    assert len(token_calls) == 1
    form = _form(token_calls[0])
    assert form == {
        "grant_type": "client_credentials",
        "scope": "a.read b.read",
        "resource": "api://x",
        "client_id": "cid",
        "client_secret": "csecret",
    }
    tok = auth.token
    assert tok.expires_in == 3600.0 and tok.raw == {
        "token_type": "bearer",
        "expires_in": "3600",
        "x": 1,
    }
    assert tok.expires_at > tok.obtained_at
    assert "AT1" not in repr(tok) and "csecret" not in repr(auth)


@responses.activate
def test_client_credentials_basic_client_auth_and_custom_token_type() -> None:
    responses.post(TOKEN_URL, json={"access_token": "AT", "token_type": "MAC", "expires_in": None})
    auth = _cc(client_auth="basic")
    r = _prepared(auth)
    assert r.headers["Authorization"] == "MAC AT"
    call = responses.calls[0]
    assert call.request.headers["Authorization"] == basic_auth_header("cid", "csecret")
    assert "client_secret" not in _form(call)
    assert auth.token.expires_in == 3600.0  # default when missing


@responses.activate
def test_token_expiry_refetches(monkeypatch: pytest.MonkeyPatch) -> None:
    responses.post(TOKEN_URL, json={"access_token": "AT1", "expires_in": 120})
    responses.post(TOKEN_URL, json={"access_token": "AT2", "expires_in": "bogus"})
    clock = [1000.0]
    monkeypatch.setattr("mspcore.auth._now", lambda: clock[0])
    auth = _cc(expiry_leeway=60)
    assert auth.get_token() == "AT1"
    clock[0] += 59
    assert auth.get_token() == "AT1"
    clock[0] += 2  # past expires_in - leeway
    assert auth.get_token() == "AT2"
    assert auth.token.expires_in == 3600.0


@responses.activate
def test_invalidate_refetches() -> None:
    responses.post(TOKEN_URL, json={"access_token": "AT1"})
    responses.post(TOKEN_URL, json={"access_token": "AT2"})
    auth = _cc()
    assert auth.get_token() == "AT1"
    assert auth.invalidate() is True
    assert auth.get_token() == "AT2"


@responses.activate
def test_401_on_api_triggers_token_refresh() -> None:
    responses.post(TOKEN_URL, json={"access_token": "AT1"})
    responses.post(TOKEN_URL, json={"access_token": "AT2"})
    responses.get(f"{BASE}/x", status=401)
    responses.get(
        f"{BASE}/x",
        json={"ok": 1},
        match=[responses.matchers.header_matcher({"Authorization": "Bearer AT2"})],
    )
    assert HTTPClient(BASE, _cc()).get("x") == {"ok": 1}


@pytest.mark.parametrize(
    ("status", "exc"),
    [
        (400, AuthenticationError),
        (401, AuthenticationError),
        (429, RateLimitError),
        (503, ServerError),
    ],
)
@responses.activate
def test_token_errors(status: int, exc: type) -> None:
    responses.post(
        TOKEN_URL, json={"error": "invalid_client", "error_description": "bad id"}, status=status
    )
    with pytest.raises(exc, match="bad id") as info:
        _cc().get_token()
    assert info.value.status_code == status


@responses.activate
def test_token_response_without_access_token() -> None:
    responses.post(TOKEN_URL, json={"token_type": "bearer"})
    with pytest.raises(AuthenticationError, match="access_token"):
        _cc().get_token()
    responses.post(TOKEN_URL, body="<html/>", content_type="text/html")
    with pytest.raises(AuthenticationError):
        _cc().get_token()


@responses.activate
def test_token_network_error() -> None:
    responses.post(TOKEN_URL, body=requests.ConnectionError("dns"))
    with pytest.raises(APIError, match="Token request"):
        _cc().get_token()


@responses.activate
def test_shared_session_and_thread_safety() -> None:
    responses.post(TOKEN_URL, json={"access_token": "AT"})
    session = requests.Session()
    auth = _cc(session=session)
    assert auth.session is session
    results: list[str] = []
    threads = [threading.Thread(target=lambda: results.append(auth.get_token())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["AT"] * 8
    assert len(responses.calls) == 1


# ------------------------------------------------------------------ password grant


def _pw(**kwargs: object) -> OAuth2PasswordGrant:
    return OAuth2PasswordGrant(
        TOKEN_URL,
        username="api-user",
        password="api-pass",
        client_id="public-client",
        client_secret="public",
        client_auth="basic",
        **kwargs,  # type: ignore[arg-type]
    )


def test_password_grant_validation() -> None:
    with pytest.raises(ConfigurationError):
        OAuth2PasswordGrant(TOKEN_URL, username="", password="p")
    with pytest.raises(ConfigurationError):
        OAuth2PasswordGrant(TOKEN_URL, username="u", password="")


@responses.activate
def test_password_grant_and_refresh() -> None:
    responses.post(
        TOKEN_URL, json={"access_token": "AT1", "refresh_token": "RT1", "expires_in": 100}
    )
    responses.post(TOKEN_URL, json={"access_token": "AT2", "expires_in": 100})
    auth = _pw(scope="all")
    assert auth.get_token() == "AT1"
    first = _form(responses.calls[0])
    assert first == {
        "grant_type": "password",
        "username": "api-user",
        "password": "api-pass",
        "scope": "all",
    }
    assert responses.calls[0].request.headers["Authorization"] == basic_auth_header(
        "public-client", "public"
    )

    auth._cache.clear()  # simulate expiry
    assert auth.get_token() == "AT2"
    assert _form(responses.calls[1]) == {
        "grant_type": "refresh_token",
        "refresh_token": "RT1",
        "scope": "all",
    }
    assert "api-pass" not in repr(auth)


@responses.activate
def test_password_grant_refresh_failure_falls_back() -> None:
    responses.post(TOKEN_URL, json={"access_token": "AT1", "refresh_token": "RT1"})
    responses.post(TOKEN_URL, json={"error": "invalid_grant"}, status=400)
    responses.post(TOKEN_URL, json={"access_token": "AT3"})
    auth = _pw()
    auth.get_token()
    auth._cache.clear()
    assert auth.get_token() == "AT3"
    assert _form(responses.calls[2])["grant_type"] == "password"


@responses.activate
def test_password_grant_invalidate_drops_refresh_token() -> None:
    responses.post(TOKEN_URL, json={"access_token": "AT1", "refresh_token": "RT1"})
    responses.post(TOKEN_URL, json={"access_token": "AT2"})
    auth = _pw()
    auth.get_token()
    assert auth.invalidate() is True
    assert auth.get_token() == "AT2"
    assert _form(responses.calls[1])["grant_type"] == "password"


@responses.activate
def test_password_grant_body_client_auth_without_secret() -> None:
    responses.post(TOKEN_URL, json={"access_token": "AT"})
    auth = OAuth2PasswordGrant(TOKEN_URL, username="u", password="p", client_id="cid")
    auth.get_token()
    form = _form(responses.calls[0])
    assert form["client_id"] == "cid" and "client_secret" not in form
