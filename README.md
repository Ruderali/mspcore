# mspcore

Shared plumbing for small, typed Python clients of MSP platform APIs (RMM, PSA,
documentation, security and portal products).

Every API client needs the same handful of things: a session with timeouts, retries that
respect `429 Retry-After`, a sensible exception tree, credentials that never end up in a
log, three or four kinds of auth, four or five kinds of pagination, and dataclass models
that don't break when the vendor adds a field. `mspcore` is those pieces, once, so each
product client can be mostly endpoint code.

```
pip install mspcore             # runtime: requests + cachetools
pip install "mspcore[testing]"  # adds responses + pytest helpers for your test suite
```

Python 3.9+. MIT licensed.

## What's in the box

| Module | What it gives you |
|---|---|
| `mspcore.client` | `HTTPClient`: one `requests.Session`, per-request timeout, retries (429 on any method; network errors and 502/503/504 on idempotent methods) with exponential backoff that honours `Retry-After`, a one-shot token refresh on 401, status → exception mapping, `from_env()`, same-origin guard for absolute URLs, and a `NullHandler`-friendly logger that never logs query strings. Also `response_body()` and `error_message()`. |
| `mspcore.exceptions` | `MSPError` → `AuthenticationError`, `ForbiddenError`, `APIError` (→ `NotFoundError`, `RateLimitError`, `ServerError`), `ValidationError`, `ConfigurationError`; `build_error_map()` so a product raises its *own* classes. |
| `mspcore.secret` | `SecretString`: masked `repr`/`str`, constant-time equality, unhashable. |
| `mspcore.auth` | `HeaderAuth` (incl. `HeaderAuth.bearer`), `MultiHeaderAuth`, `BasicAuth`, `OAuth2ClientCredentials`, `OAuth2PasswordGrant` (tokens cached until expiry, refresh tokens used when issued). All are `requests` auth objects. |
| `mspcore.pagination` | `PagePaginator` (query or JSON body), `NextPageUrlPaginator`, `JSONAPIPaginator`, `ODataPaginator`, `ContinuationTokenPaginator`. Lazy, iterate items or pages, `max_pages`/`max_items`, loop guard. |
| `mspcore.models` | `FromDictMixin` (tolerant `from_dict`, `from_list`, `to_dict`), `model_field(alias=, parser=)`, `jsonapi_flatten()`. |
| `mspcore.datetimes` | `parse_datetime` (ISO 8601 incl. 7-digit fractions on 3.9, epoch s/ms, `/Date(...)/`), `parse_date`, `format_datetime`, `ensure_aware`, `to_utc`, `utcnow`, `get_timezone`, `UTC`. |
| `mspcore.env` | `read_env()` behind `HTTPClient.from_env()`. |
| `mspcore.testing` | `ModelFactory`, fake page builders, `Sanitiser` + `FixtureRecorder` to capture a real call as a scrubbed fixture, `add_fixture()` to replay it, and a pytest plugin. |

Full signatures: [docs/api-reference.md](docs/api-reference.md). Guidance for AI coding
agents building on mspcore: [docs/agents.md](docs/agents.md).

## Building a product client

A product client is a package of its own (`widgetly` below) with the usual layout:

```
src/widgetly/
    __init__.py        # public names + NullHandler on the "widgetly" logger
    exceptions.py      # WidgetlyError and friends
    client.py          # WidgetlyClient(…Mixin, HTTPClient)
    mixins/            # one *Mixin per API domain; methods return models
    models/            # @dataclass models using FromDictMixin
```

Pin mspcore to a minor version: `mspcore>=0.1,<0.2`.

### Worked example

This is a complete client for an imaginary JSON:API product. It is copied from
[tests/test_readme_example.py](tests/test_readme_example.py), which runs it against
mocked responses on every test run.

```python
# widgetly/exceptions.py — public names stay the product's own
import mspcore
from mspcore import MSPError


class WidgetlyError(MSPError):
    """Base for every Widgetly error."""

class AuthenticationError(WidgetlyError, mspcore.AuthenticationError): ...
class ForbiddenError(WidgetlyError, mspcore.ForbiddenError): ...
class APIError(WidgetlyError, mspcore.APIError): ...
class NotFoundError(APIError, mspcore.NotFoundError): ...
class RateLimitError(APIError, mspcore.RateLimitError): ...
class ValidationError(WidgetlyError, mspcore.ValidationError): ...
```

```python
# widgetly/models/organisation.py
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from mspcore import FromDictMixin, model_field


@dataclass
class Organisation(FromDictMixin):
    id: int
    name: str
    short_name: Optional[str] = None        # found under "short-name" automatically
    created_at: Optional[datetime] = None   # "created-at" parsed to an aware datetime
    psa_id: Optional[str] = model_field(alias="psa-integration-id", default=None)
```

```python
# widgetly/mixins/organisations.py
from collections.abc import Iterator
from typing import TYPE_CHECKING

from mspcore import HTTPClient, JSONAPIPaginator, jsonapi_flatten

from ..models.organisation import Organisation

if TYPE_CHECKING:  # mixins see HTTPClient's methods when type-checking only
    _Base = HTTPClient
else:
    _Base = object


class OrganisationsMixin(_Base):
    def iter_organisations(self, **filters: str) -> Iterator[Organisation]:
        params = {f"filter[{k}]": v for k, v in filters.items()}
        for resource in JSONAPIPaginator(self, "organizations", params=params, page_size=100):
            yield Organisation.from_dict(jsonapi_flatten(resource))

    def get_organisation(self, org_id: int) -> Organisation:
        body = self.get(f"organizations/{org_id}")
        return Organisation.from_dict(jsonapi_flatten(body["data"]))
```

```python
# widgetly/client.py
from typing import Any, Union

from mspcore import HeaderAuth, HTTPClient, SecretString, build_error_map

from .exceptions import (APIError, AuthenticationError, ForbiddenError, NotFoundError,
                         RateLimitError, ValidationError, WidgetlyError)
from .mixins.organisations import OrganisationsMixin


class WidgetlyClient(OrganisationsMixin, HTTPClient):
    error_map = build_error_map(
        WidgetlyError, AuthenticationError, ForbiddenError, APIError,
        NotFoundError, RateLimitError, ValidationError,
    )
    env_prefix = "WIDGETLY"
    env_vars = {**HTTPClient.env_vars, "api_key": "API_KEY"}
    env_required = ("api_key",)
    user_agent = "widgetly/0.1.0"

    def __init__(
        self,
        api_key: Union[str, SecretString],
        base_url: str = "https://api.widgetly.example",
        **kwargs: Any,
    ) -> None:
        super().__init__(base_url, HeaderAuth("x-api-key", api_key), **kwargs)
```

Using it:

```python
from widgetly import WidgetlyClient, NotFoundError

client = WidgetlyClient.from_env()          # WIDGETLY_API_KEY, optional WIDGETLY_BASE_URL,
                                            # WIDGETLY_TIMEOUT, WIDGETLY_MAX_RETRIES
for org in client.iter_organisations(name="Contoso"):
    print(org.id, org.name, org.created_at)

try:
    client.get_organisation(99)
except NotFoundError as exc:                # also an mspcore.NotFoundError and a WidgetlyError
    print(exc.status_code, exc.response)
```

### Things worth knowing

- **Errors.** Every error carries `status_code` and `response` (the parsed body).
  `build_error_map()` matches each product class to the mspcore class it inherits from.
  Anything you don't map (above, `ServerError` and `ConfigurationError`) is synthesised
  on the fly as a subclass of both your nearest mapped class and the mspcore class, so
  `except WidgetlyError` always works.
- **Mixins.** Don't declare stub methods on a mixin to keep the type checker happy: a
  stub `def get(...)` earlier in the MRO *replaces* `HTTPClient.get`. Use the
  `TYPE_CHECKING` base shown above.
- **Low-level vs model methods.** `HTTPClient.get/post/put/patch/delete` return the parsed
  body (`dict`, `list`, `str` or `None`); mixin methods turn that into models.
  `request_raw()` returns the `requests.Response` when you need headers.
- **Retries.** 429 is retried for every method (the server didn't act on it). Network
  errors and 502/503/504 are retried only for `GET`, `HEAD`, `OPTIONS`, `PUT` and
  `DELETE`. If `Retry-After` asks for longer than `max_retry_wait` (default 60 s), the
  client raises `RateLimitError` (with `.retry_after`) instead of sleeping.
- **OAuth2.** A 401 makes the client call `auth.invalidate()` and retry once with a fresh
  token. Token endpoint errors surface as the product's `AuthenticationError`.
- **Logging.** Each client logs to `logging.getLogger(type(self).__module__)`, e.g.
  `widgetly.client`. Add `logging.getLogger("widgetly").addHandler(logging.NullHandler())`
  in your package `__init__`. URLs are logged without query strings.
- **Absolute URLs** passed to the client (like a `nextPageUrl`) must be on the same scheme
  and host as `base_url`, so credentials can't leak to another origin.

## Testing a product client

```python
# tests/conftest.py
pytest_plugins = ["mspcore.testing.pytest_plugin"]   # mocked_responses, no_sleep, fixture_dir
```

```python
from mspcore.testing import ModelFactory, jsonapi_page

orgs = ModelFactory(Organisation, {"id": lambda n: n, "name": "Org {n}"})

def test_list(mocked_responses, no_sleep):
    mocked_responses.get(
        "https://api.widgetly.example/organizations",
        json=jsonapi_page(orgs.payloads(3), resource_type="organizations"),
    )
    assert len(list(WidgetlyClient("key").iter_organisations())) == 3
```

The day a client first meets a live system, record real responses as scrubbed fixtures:

```python
from mspcore.testing import FixtureRecorder, Sanitiser

scrub = Sanitiser(replacements={"mytenant.widgetly.example": "api.widgetly.example",
                                "Real Customer Ltd": "Example Customer"})
with FixtureRecorder(client, "tests/fixtures", sanitiser=scrub):
    client.get("organizations")        # -> tests/fixtures/get_organizations.json
```

The sanitiser redacts credential-looking keys and query parameters, drops cookies and auth
headers, scrubs email addresses and applies your replacements. **Read every fixture before
committing it**: no sanitiser knows every identifying value in a payload. Replay with
`add_fixture(mocked_responses, "tests/fixtures/get_organizations.json")`.

## Development

```
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"     # .venv/bin/python on Linux/macOS
.venv/Scripts/python -m pytest
.venv/Scripts/ruff check src tests
.venv/Scripts/black --check src tests
.venv/Scripts/mypy
```

Change requests from downstream clients go in [REQUESTS.md](REQUESTS.md).

## License

MIT. See [LICENSE](LICENSE).
