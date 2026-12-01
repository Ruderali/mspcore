"""pytest fixtures for clients built on mspcore.

Enable in a downstream ``tests/conftest.py``::

    pytest_plugins = ["mspcore.testing.pytest_plugin"]

(It is deliberately not auto-registered, so installing mspcore never changes anyone
else's test run.)
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import responses

from ..client import HTTPClient

__all__ = ["mocked_responses", "no_sleep", "fixture_dir"]


@pytest.fixture
def mocked_responses() -> Iterator[responses.RequestsMock]:
    """A ``responses.RequestsMock`` that fails the test if a registered call is unused."""
    with responses.RequestsMock(assert_all_requests_are_fired=True) as rsps:
        yield rsps


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Make every ``HTTPClient`` retry wait instantly; returns the list of waits requested."""
    waits: list[float] = []
    original_init = HTTPClient.__init__

    def patched_init(self: HTTPClient, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        self._sleep = waits.append

    monkeypatch.setattr(HTTPClient, "__init__", patched_init)
    return waits


@pytest.fixture
def fixture_dir(request: pytest.FixtureRequest) -> Path:
    """``<test file's directory>/fixtures``."""
    return Path(request.path).parent / "fixtures"
