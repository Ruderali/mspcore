import pickle

import pytest

import mspcore
from mspcore.exceptions import (
    APIError,
    AuthenticationError,
    ConfigurationError,
    MSPError,
    NotFoundError,
    RateLimitError,
    ServerError,
    ValidationError,
    build_error_map,
    resolve_error_class,
)


class AcmeError(MSPError):
    pass


class AcmeAPIError(AcmeError, APIError):
    pass


class AcmeNotFound(AcmeAPIError, NotFoundError):
    pass


class AcmeAuth(AcmeError, AuthenticationError):
    pass


def test_attributes_and_str() -> None:
    e = APIError("boom", 500, {"a": 1})
    assert e.status_code == 500 and e.response == {"a": 1}
    assert str(e) == "[500] boom"
    assert str(MSPError("plain")) == "plain"
    assert "status_code=500" in repr(e)


def test_value_error_compat() -> None:
    assert issubclass(ValidationError, ValueError)
    assert issubclass(ConfigurationError, ValueError)


def test_rate_limit_retry_after_and_pickle() -> None:
    e = RateLimitError("slow", retry_after=5)
    assert e.status_code == 429 and e.retry_after == 5
    e2 = pickle.loads(pickle.dumps(e))
    assert e2.retry_after == 5 and e2.message == "slow"
    e3 = pickle.loads(pickle.dumps(NotFoundError("x", 404, {"b": 2})))
    assert e3.status_code == 404 and e3.response == {"b": 2}


def test_build_error_map() -> None:
    m = build_error_map(AcmeError, AcmeAPIError, AcmeNotFound, AcmeAuth)
    assert m[MSPError] is AcmeError
    assert m[APIError] is AcmeAPIError
    assert m[NotFoundError] is AcmeNotFound
    assert m[AuthenticationError] is AcmeAuth


def test_build_error_map_rejects_bad_input() -> None:
    class Unrelated(Exception):
        pass

    with pytest.raises(TypeError):
        build_error_map(Unrelated)  # type: ignore[arg-type]

    class Other(AcmeError):
        pass

    with pytest.raises(TypeError):
        build_error_map(AcmeError, Other)


def test_resolve_synthesises_missing_classes() -> None:
    m = build_error_map(AcmeError, AcmeAPIError, AcmeNotFound)
    assert resolve_error_class(m, NotFoundError) is AcmeNotFound
    server = resolve_error_class(m, ServerError)
    assert issubclass(server, AcmeAPIError) and issubclass(server, ServerError)
    assert server.__name__ == "ServerError"
    assert resolve_error_class(m, ServerError) is server  # cached
    rate = resolve_error_class(m, RateLimitError)
    err = rate("x", retry_after=3)  # type: ignore[call-arg]
    assert isinstance(err, AcmeError) and err.retry_after == 3  # type: ignore[attr-defined]
    assert resolve_error_class({}, ServerError) is ServerError


def test_public_names() -> None:
    for name in mspcore.__all__:
        assert hasattr(mspcore, name), name
