# mspcore API reference (v0.1.0)

Everything listed here is public and covered by semantic versioning: within `0.1.x`,
nothing below is removed or changes meaning. Downstream clients should pin
`mspcore>=0.1,<0.2`. Names starting with `_` are private.

All names in the "top level" column can be imported from `mspcore` directly.

| Module | Public names | Top level? |
|---|---|---|
| `mspcore.client` | `HTTPClient`, `response_body`, `error_message`, `exception_for_status`, `parse_retry_after`, `IDEMPOTENT_METHODS` | `HTTPClient`, `response_body`, `error_message` |
| `mspcore.exceptions` | `MSPError`, `AuthenticationError`, `ForbiddenError`, `APIError`, `NotFoundError`, `RateLimitError`, `ServerError`, `ValidationError`, `ConfigurationError`, `build_error_map`, `resolve_error_class`, `CORE_EXCEPTIONS` | all except the last two |
| `mspcore.secret` | `SecretString`, `reveal` | `SecretString` |
| `mspcore.auth` | `AuthStrategy`, `HeaderAuth`, `MultiHeaderAuth`, `BasicAuth`, `OAuth2Auth`, `OAuth2ClientCredentials`, `OAuth2PasswordGrant`, `OAuth2Token`, `basic_auth_header` | all except `basic_auth_header` |
| `mspcore.pagination` | `Paginator`, `Page`, `PagePaginator`, `NextPageUrlPaginator`, `JSONAPIPaginator`, `ODataPaginator`, `ContinuationTokenPaginator`, `SupportsRequestRaw`, `get_path` | all except the last two |
| `mspcore.models` | `FromDictMixin`, `model_field`, `jsonapi_flatten`, `camel_case`, `pascal_case`, `kebab_case`, `snake_case` | first three |
| `mspcore.datetimes` | `UTC`, `parse_datetime`, `parse_date`, `format_datetime`, `ensure_aware`, `to_utc`, `utcnow`, `get_timezone` | all |
| `mspcore.env` | `read_env`, `env_name` | `read_env` |
| `mspcore.testing` | `ModelFactory`, `jsonapi_page`, `odata_page`, `next_page_url_page`, `Sanitiser`, `FixtureRecorder`, `record_response`, `load_fixture`, `add_fixture`, `REDACTED`, `DEFAULT_REDACT_KEYS`, `DEFAULT_REDACT_HEADERS` | no (needs `mspcore[testing]`) |
| `mspcore.testing.pytest_plugin` | fixtures `mocked_responses`, `no_sleep`, `fixture_dir` | no |

Also: `mspcore.__version__`.

---

## mspcore.client

### `class HTTPClient`

```python
HTTPClient(
    base_url: str,
    auth: requests.auth.AuthBase | None = None,
    *,
    timeout: float = 30.0,
    max_retries: int = 3,
    retry_backoff_base: float = 2.0,
    max_retry_wait: float = 60.0,
    session: requests.Session | None = None,
    headers: Mapping[str, str] | None = None,
    verify: bool | str = True,
)
```

Base class for product clients. Raises `ConfigurationError` for an empty `base_url` or
negative `max_retries`. A trailing `/` on `base_url` is stripped. When it creates the
session itself it sets `User-Agent` (from the `user_agent` class attribute) and
`Accept: application/json`; `headers` are added on top. A session you pass in is used
as-is apart from `headers`.

**Class attributes (override in subclasses)**

| Attribute | Default | Purpose |
|---|---|---|
| `error_map` | `{}` | From `build_error_map(...)`. Errors raised by the client are instances of these classes. |
| `env_prefix` | `None` | Default prefix for `from_env()`. |
| `env_vars` | `{"base_url": "BASE_URL", "timeout": "TIMEOUT", "max_retries": "MAX_RETRIES"}` | `{constructor kwarg: env suffix}`. Extend with `{**HTTPClient.env_vars, ...}`. |
| `env_required` | `("base_url",)` | Kwargs `from_env()` must find (unless passed as overrides). |
| `env_converters` | `{"timeout": float, "max_retries": int}` | Per-kwarg converters for env strings. |
| `user_agent` | `"mspcore/<version>"` | Set to `"<product>/<version>"`. |

**Instance attributes:** `base_url`, `auth`, `timeout`, `max_retries`,
`retry_backoff_base`, `max_retry_wait`, `verify`, `session`, `logger`.

**Methods**

| Method | Returns | Notes |
|---|---|---|
| `from_env(prefix=None, *, environ=None, **overrides)` *(classmethod)* | instance | Reads `<PREFIX>_<SUFFIX>` per `env_vars`; overrides win and satisfy required vars. Empty strings count as unset. `ConfigurationError` (product-mapped) if no prefix or a required/invalid variable. |
| `request(method, path, *, params=None, json=None, data=None, headers=None, files=None, timeout=None)` | parsed body | `response_body()` of the final response. |
| `request_raw(..., raise_for_status=True)` | `requests.Response` | Same arguments as `request`. With `raise_for_status=False` an error response is returned instead of raised (retries still apply). |
| `get(path, params=None, **kw)` / `delete(path, params=None, **kw)` | parsed body | `delete` of a 204 returns `None`. |
| `post(path, json=None, **kw)` / `put(...)` / `patch(...)` | parsed body | `**kw` as for `request` (e.g. `data=`, `headers=`). |
| `url_for(path)` | `str` | Joins relative paths to `base_url`; an absolute URL must match `base_url`'s scheme and host, else `APIError`. |
| `raise_for_status(response)` | `None` | Raises the mapped error for a non-2xx response. |
| `close()`; `with client:` | | Closes the session. |

**Retry rules** (`attempt` counts retries made so far, starting at 0):

1. A 401, when `auth.invalidate()` returns `True` (the OAuth2 strategies), is retried
   **once** with fresh credentials. That retry does not count toward `max_retries`.
2. A 429 is retried for any method. Network errors (`ConnectionError`, `Timeout`) and
   502/503/504 are retried only for methods in `IDEMPOTENT_METHODS`
   (`GET HEAD OPTIONS PUT DELETE`).
3. Wait = `Retry-After` (seconds or HTTP-date) if present, else
   `min(max_retry_wait, retry_backoff_base ** (attempt + 1))`. That gives 2, 4, 8 s by
   default.
4. If `Retry-After` exceeds `max_retry_wait`, no retry: the error is raised at once
   (`RateLimitError.retry_after` holds the requested wait).
5. When retries run out, the error for the last response is raised.

**Status → exception:** 401 `AuthenticationError`, 403 `ForbiddenError`, 404
`NotFoundError`, 429 `RateLimitError`, ≥500 `ServerError`, any other non-2xx `APIError`.
Network failures raise `APIError`, with the `requests` exception as `__cause__`. Error
messages look like `"<message from body> (<METHOD> <url without query>)"`. Errors
raised inside an auth strategy (e.g. a failed token fetch) are re-raised as the product's
class for the same mspcore class.

### Functions

- `response_body(response) -> Any`: JSON (by `Content-Type`, or a body starting with
  `{`/`[`) parsed to `dict`/`list`; otherwise text; empty → `None`. Never raises.
- `error_message(body, default="") -> str`: picks a message out of `message`/`Message`,
  `error_description`, `detail`, `title`, `error` (string or OData object), `errors` (list
  of objects → joined with `"; "`, or ASP.NET `{field: [msgs]}`), or a text body (first
  500 chars).
- `exception_for_status(status_code) -> type[MSPError]`: the table above.
- `parse_retry_after(value, now=None) -> float | None`: seconds, never negative.
- `IDEMPOTENT_METHODS: frozenset[str]`.

---

## mspcore.exceptions

```
MSPError(message="", status_code=None, response=None)
├── AuthenticationError
├── ForbiddenError
├── APIError
│   ├── NotFoundError
│   ├── RateLimitError(message="", status_code=429, response=None, retry_after=None)
│   └── ServerError
├── ValidationError        (also ValueError)
└── ConfigurationError     (also ValueError)
```

Attributes on every error: `message`, `status_code`, `response`; `RateLimitError` adds
`retry_after: float | None`. `str(err)` is `"[status] message"` when there's a status.
Errors pickle correctly.

- `build_error_map(*classes) -> dict[type, type]`: maps each mspcore class to the given
  product class that inherits from it most directly. `TypeError` if a class doesn't
  inherit from an mspcore exception, or two classes claim the same one.
- `resolve_error_class(error_map, core) -> type`: the class `HTTPClient` raises for `core`.
  If `core` isn't mapped, it builds (and caches) `type(core.__name__, (nearest mapped
  ancestor, core), {})`.
- `CORE_EXCEPTIONS`: the mspcore classes, most specific first.

**Product pattern:** `class XError(MSPError)`, then `class NotFoundError(XAPIError,
mspcore.NotFoundError)` and so on, then `error_map = build_error_map(...)` on the client.
Keep the product's own public names (`AuthenticationError`, `NotFoundError`, ...) so
callers never import from mspcore.

---

## mspcore.secret

- `SecretString(value: str | SecretString)`: `get_secret_value() -> str`. `repr`/`str` are
  masked. `len()` and `bool()` work. `==` is constant-time and only true against another
  `SecretString`. It is not hashable, and it pickles. Passing a non-string raises
  `TypeError`.
- `reveal(value: str | SecretString | None) -> str | None`: unwraps either.

---

## mspcore.auth

All strategies subclass `AuthStrategy(requests.auth.AuthBase)`: `apply(prepared_request)`
mutates headers; `invalidate() -> bool` (default `False`); `repr()` never shows secrets.
Empty or `None` credentials raise `ConfigurationError` at construction.

| Class | Signature | Sends |
|---|---|---|
| `HeaderAuth` | `(header, value, *, scheme=None)`; `HeaderAuth.bearer(token)` | `header: [scheme ]value` |
| `MultiHeaderAuth` | `(headers: Mapping[str, str \| SecretString])`; `.header_names` | each header |
| `BasicAuth` | `(username, password)` | `Authorization: Basic …` (UTF-8) |
| `OAuth2ClientCredentials` | `(token_url, *, client_id, client_secret, **OAuth2Auth kwargs)` | `Authorization: Bearer <token>` |
| `OAuth2PasswordGrant` | `(token_url, *, username, password, **OAuth2Auth kwargs)` | `Authorization: Bearer <token>` |

`OAuth2Auth` keyword arguments (shared): `client_id=None`, `client_secret=None`,
`scope: str | list[str] | None` (lists are space-joined), `extra_params: Mapping | None`
(extra form fields such as `resource` or `audience`), `client_auth="body" | "basic"`,
`timeout=30.0`, `expiry_leeway=60.0`, `default_expires_in=3600.0`, `session=None`,
`verify=True`.

OAuth2 behaviour:

- The token is fetched lazily, form-encoded, and cached in a `cachetools.TLRUCache` until
  `expires_in - expiry_leeway`. Thread-safe. A non-`Bearer` `token_type` is sent as given.
- `get_token() -> str`, `token -> OAuth2Token`, `invalidate() -> True` (clears the cache).
- Token endpoint failures: 4xx (except 429) → `AuthenticationError`; 429 →
  `RateLimitError`; 5xx → `ServerError`; network → `APIError`; a 2xx without
  `access_token` → `AuthenticationError`. Messages come from `error_description`/`error`.
- Password grant: if a `refresh_token` is issued, expiry is handled with
  `grant_type=refresh_token` first, falling back to the password grant if that fails.
  `invalidate()` also discards the refresh token.
- `client_auth="basic"` sends `client_id:client_secret` as HTTP basic (an empty secret is
  allowed); `"body"` sends them as form fields (`client_secret` only if given).

`OAuth2Token` (frozen dataclass): `access_token: SecretString`, `token_type`,
`expires_in: float`, `refresh_token: SecretString | None`, `scope`, `obtained_at`
(monotonic), `raw` (response minus the token values), `expires_at`.

`basic_auth_header(username, password) -> str`.

---

## mspcore.pagination

```python
Paginator(client, path, *, method="GET", params=None, json=None, items_key=<style default>,
          max_pages=None, max_items=None, headers=None)
```

- `client`: anything with `request_raw(method, path, *, params, json, headers)`
  (`SupportsRequestRaw`). Normally the product client itself (`self` inside a mixin).
- Iterating yields **items**. `pages()` yields `Page(number, items, body, response)`.
  `all() -> list`, `first() -> item | None` (fetches at most one page).
- `items_key`: dotted key (`"data"`, `"pageDetails.items"`), a callable
  `body -> iterable`, or `None` (the body is the list). Missing/`null` → no items. A
  mapping or string where a list should be → `ValidationError`.
- A request identical to one already made (same method, URL, params, body, headers) ends
  iteration, which guards against servers that return the same next link forever.
- Fetching is lazy; re-iterating starts again from the first page.

| Class | Extra arguments | Defaults | Stops when |
|---|---|---|---|
| `PagePaginator` | `page_param="page"`, `size_param="pageSize"`, `page_size=100`, `first_page=1`, `location="params"\|"json"`, `total_key=None`, `total_pages_key=None` | `items_key=None` | empty page; fewer than `page_size` items; `total_key` count reached; `total_pages_key` pages done |
| `NextPageUrlPaginator` | `next_key="pageDetails.nextPageUrl"`, `next_method="GET"` | `items_key="items"` | next URL empty/missing |
| `JSONAPIPaginator` | `page_size=None` (sent as `page[size]`) | `items_key="data"`, `next_key="links.next"` | as above (`{"href": ...}` links supported) |
| `ODataPaginator` | `page_size=None` (sent as `$top`) | `items_key="value"`, `next_key="@odata.nextLink"` | as above |
| `ContinuationTokenPaginator` | `token_key="continuationToken"`, `token_header=None`, `token_param="continuationToken"`, `location="params"\|"json"\|"header"` | `items_key="items"` | no token returned |

Notes: with `location="json"`, dotted `page_param`/`size_param`/`token_param` write nested
keys (`"paging.pageNumber"`), and your original `json` is never mutated. Next-page links
are resolved against the URL just fetched (relative links work) and then go through
`HTTPClient.url_for`'s same-origin check. `NextPageUrlPaginator.next_url(page)` and
`ContinuationTokenPaginator.next_token(page)` are public for subclassing.

`get_path(data, "a.b.c", default=None)` is the dotted lookup used throughout. A key that
contains dots (`"@odata.nextLink"`) is matched whole first.

---

## mspcore.models

`FromDictMixin`, for use on `@dataclass` classes:

- `from_dict(data: Mapping) -> Self`:
  - Each field is looked up by `alias` (if set via `model_field`), else by its name, then its
    `camelCase`, `PascalCase` and `kebab-case` forms.
  - Unknown keys are ignored. Fields with `init=False` are skipped.
  - A missing field with a default keeps the default. A missing `Optional[...]` (or `Any`)
    field becomes `None`. A missing required field raises `ValidationError` naming all
    missing fields.
  - Conversion by annotation: `datetime` → `parse_datetime`; `date` → `parse_date`; nested
    `FromDictMixin` and `list`/`tuple`/`set`/`frozenset` of them; `Enum(value)`;
    `int`/`float`/`bool` from strings (and integral floats to `int`). A value that fails
    to convert is **kept as-is**, never raised.
  - A non-mapping input raises `ValidationError`. A non-dataclass subclass raises `TypeError`.
  - Annotations are read with `typing.get_type_hints`. On Python 3.9, write `Optional[X]`,
    not `X | None`, in models. If hints can't be resolved, values pass through unconverted.
- `from_list(items | None) -> list[Self]`
- `to_dict(*, by_alias=True, exclude_none=False) -> dict`: nested models, lists and dicts
  recurse; `datetime` → `"YYYY-MM-DDTHH:MM:SSZ"` (UTC); `date` → ISO; `Enum` → `.value`.

`model_field(*, alias=None, parser=None, default=MISSING, default_factory=MISSING, **field_kwargs)`
is `dataclasses.field` plus metadata. `parser(raw)` replaces annotation-based conversion.

`jsonapi_flatten(resource) -> dict`: `attributes` merged with top-level `id` and `type`
(those two win), plus `relationships`, `links` and `meta` if present.

Case helpers: `camel_case`, `pascal_case`, `kebab_case` (from snake), and `snake_case` (from any).

---

## mspcore.datetimes

- `UTC = datetime.timezone.utc`
- `parse_datetime(value, *, default_tz=UTC, strict=False) -> datetime | None`: accepts
  ISO 8601 (`Z`, `±hh:mm`, `±hhmm`, `±hh`, `T` or space, any number of fraction digits),
  bare dates, epoch seconds or milliseconds (≥ 1e11 is treated as ms; digit strings of 9+
  digits too), .NET `/Date(ms[±hhmm])/`, and `datetime`/`date` objects. Naive input is
  read in `default_tz`. Always returns an aware datetime. `None`/blank → `None`. Garbage →
  `None`, or `ValidationError` when `strict=True`.
- `parse_date(value, *, strict=False) -> date | None`: the date in the value's own offset.
- `format_datetime(dt, *, assume_tz=UTC, timespec="seconds") -> str`: UTC ISO 8601 with a `Z`.
- `ensure_aware(dt, tz=UTC)`, `to_utc(dt, assume_tz=UTC)`, `utcnow()`.
- `get_timezone(name | tzinfo | None) -> tzinfo`: IANA names via `zoneinfo` (Windows
  needs `pip install tzdata`); unknown → `ConfigurationError`.

---

## mspcore.env

- `read_env(prefix, variables, required=(), *, converters=None, environ=None) -> dict`
  reads `{kwarg: SUFFIX}` as `PREFIX_SUFFIX`. A missing required variable (all of them
  are listed together) or a failed converter raises `ConfigurationError`.
- `env_name(prefix, suffix) -> str`: upper-cases both; a trailing `_` on the prefix is
  optional.

---

## mspcore.testing (`pip install mspcore[testing]`)

- `ModelFactory(model | None, defaults=None, *, start=1)`: `payload(**over)`,
  `payloads(n, **over)`, `build(**over)`, `batch(n, **over)`, `reset()`. A default can be
  a value (deep-copied), a string containing `{n}`, or a callable `n -> value`.
- Page builders: `jsonapi_page(items, *, next_url=None, resource_type=None, meta=None)`,
  `odata_page(items, *, next_link=None)`,
  `next_page_url_page(items, *, next_url=None, items_key="items")`.
- `Sanitiser(*, redact_keys=None, extra_redact_keys=(), replacements=None, patterns=(),
  scrub_emails=True, drop_headers=None)`, with methods `data()`, `text()`, `url()`,
  `headers()` and `is_sensitive_key()`. Key matching ignores case, `-` and `_`, and
  matches fragments (`DEFAULT_REDACT_KEYS`: password, secret, token, apikey, privatekey,
  authorization, credential, sessionid, cookie, integrationcode, otp, mfa, …).
  Replacements are case-insensitive, longest first. Volatile headers (`Date`, request IDs,
  …) are always dropped.
- `record_response(response, path, sanitiser=None) -> dict`: writes
  `{"request": {"method", "url"}, "response": {"status", "headers", "body"}}` as JSON.
- `FixtureRecorder(client_or_session, directory, *, sanitiser=None, name=None)`: a context
  manager that records every response. Default file names look like
  `get_<path_slug>[_N].json`; `.paths` lists the files written.
- `load_fixture(path) -> dict`, and `add_fixture(mock, fixture_or_path, *, url=None,
  method=None)`, which registers the fixture with a `responses.RequestsMock`.

### mspcore.testing.pytest_plugin

Enable it with `pytest_plugins = ["mspcore.testing.pytest_plugin"]` in `conftest.py`. It is
not auto-registered.

- `mocked_responses`: a `responses.RequestsMock` that fails the test if a registered
  response goes unused.
- `no_sleep`: retry waits become instant; returns the list of requested waits.
- `fixture_dir`: `<test file dir>/fixtures`.
