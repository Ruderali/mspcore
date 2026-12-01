"""mspcore - shared plumbing for small Python clients of MSP platform APIs.

The pieces a product client needs, in one place:

* :class:`HTTPClient` — session, timeout, 429/5xx retries honouring ``Retry-After``,
  status → exception mapping, ``from_env()``.
* :mod:`mspcore.exceptions` — the ``MSPError`` tree products subclass.
* :mod:`mspcore.auth` — header, multi-header, basic and OAuth2 auth strategies.
* :mod:`mspcore.pagination` — page-number, next-URL, JSON:API, OData and
  continuation-token iterators.
* :mod:`mspcore.models` — ``FromDictMixin`` for tolerant dataclass models.
* :mod:`mspcore.datetimes` — parsing and timezone helpers.
* :mod:`mspcore.testing` — fixtures, factories and a fixture recorder (``mspcore[testing]``).
"""

import logging

from ._version import __version__
from .auth import (
    AuthStrategy,
    BasicAuth,
    HeaderAuth,
    MultiHeaderAuth,
    OAuth2Auth,
    OAuth2ClientCredentials,
    OAuth2PasswordGrant,
    OAuth2Token,
)
from .client import HTTPClient, error_message, response_body
from .datetimes import (
    UTC,
    ensure_aware,
    format_datetime,
    get_timezone,
    parse_date,
    parse_datetime,
    to_utc,
    utcnow,
)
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
    ValidationError,
    build_error_map,
)
from .models import FromDictMixin, jsonapi_flatten, model_field
from .pagination import (
    ContinuationTokenPaginator,
    JSONAPIPaginator,
    NextPageUrlPaginator,
    ODataPaginator,
    Page,
    PagePaginator,
    Paginator,
)
from .secret import SecretString

logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    "__version__",
    # client
    "HTTPClient",
    "response_body",
    "error_message",
    "read_env",
    # secrets
    "SecretString",
    # exceptions
    "MSPError",
    "AuthenticationError",
    "ForbiddenError",
    "APIError",
    "NotFoundError",
    "RateLimitError",
    "ServerError",
    "ValidationError",
    "ConfigurationError",
    "build_error_map",
    # auth
    "AuthStrategy",
    "HeaderAuth",
    "MultiHeaderAuth",
    "BasicAuth",
    "OAuth2Auth",
    "OAuth2ClientCredentials",
    "OAuth2PasswordGrant",
    "OAuth2Token",
    # pagination
    "Paginator",
    "Page",
    "PagePaginator",
    "NextPageUrlPaginator",
    "JSONAPIPaginator",
    "ODataPaginator",
    "ContinuationTokenPaginator",
    # models
    "FromDictMixin",
    "model_field",
    "jsonapi_flatten",
    # datetimes
    "UTC",
    "parse_datetime",
    "parse_date",
    "format_datetime",
    "ensure_aware",
    "to_utc",
    "utcnow",
    "get_timezone",
]
