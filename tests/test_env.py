import pytest

from mspcore import ConfigurationError, read_env
from mspcore.env import env_name


def test_env_name() -> None:
    assert env_name("acme", "api_key") == "ACME_API_KEY"
    assert env_name("ACME_", "URL") == "ACME_URL"
    assert env_name("", "URL") == "URL"


def test_read_env() -> None:
    environ = {"ACME_URL": "https://x", "ACME_TIMEOUT": "5", "ACME_EMPTY": ""}
    values = read_env(
        "ACME",
        {"base_url": "URL", "timeout": "TIMEOUT", "empty": "EMPTY", "absent": "ABSENT"},
        required=["base_url"],
        converters={"timeout": float},
        environ=environ,
    )
    assert values == {"base_url": "https://x", "timeout": 5.0}


def test_read_env_missing_and_invalid() -> None:
    with pytest.raises(ConfigurationError, match="ACME_KEY, ACME_URL"):
        read_env("ACME", {"key": "KEY", "url": "URL"}, ["key", "url"], environ={})
    with pytest.raises(ConfigurationError, match="ACME_TIMEOUT"):
        read_env("ACME", {"t": "TIMEOUT"}, converters={"t": float}, environ={"ACME_TIMEOUT": "x"})


def test_read_env_uses_os_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZZTEST_URL", "u")
    assert read_env("zztest", {"url": "URL"}) == {"url": "u"}
