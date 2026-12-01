import pytest

from mspcore import HTTPClient

pytest_plugins = ["mspcore.testing.pytest_plugin"]

BASE = "https://api.example.com/v1"


@pytest.fixture
def client(no_sleep: list) -> HTTPClient:
    return HTTPClient(BASE, max_retries=3)
