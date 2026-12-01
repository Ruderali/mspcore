"""Test helpers for clients built on mspcore. Install with ``pip install mspcore[testing]``.

* :class:`ModelFactory` — build payload dicts and model instances with sequenced defaults.
* :class:`Sanitiser`, :func:`record_response`, :class:`FixtureRecorder` — capture a real
  API call once, scrub secrets and identifying values, and save it as a JSON fixture.
* :func:`load_fixture`, :func:`add_fixture` — replay a saved fixture with ``responses``.
* :func:`jsonapi_page`, :func:`odata_page`, :func:`next_page_url_page` — fake page bodies.
* ``mspcore.testing.pytest_plugin`` — pytest fixtures (``mocked_responses``,
  ``no_sleep``, ``fixture_dir``). Enable with ``pytest_plugins = ["mspcore.testing.pytest_plugin"]``
  in your ``conftest.py``.
"""

from .factory import ModelFactory, jsonapi_page, next_page_url_page, odata_page
from .recorder import (
    DEFAULT_REDACT_HEADERS,
    DEFAULT_REDACT_KEYS,
    REDACTED,
    FixtureRecorder,
    Sanitiser,
    add_fixture,
    load_fixture,
    record_response,
)

__all__ = [
    "ModelFactory",
    "jsonapi_page",
    "odata_page",
    "next_page_url_page",
    "Sanitiser",
    "FixtureRecorder",
    "record_response",
    "load_fixture",
    "add_fixture",
    "REDACTED",
    "DEFAULT_REDACT_KEYS",
    "DEFAULT_REDACT_HEADERS",
]
