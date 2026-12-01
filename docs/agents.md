# Using mspcore from an AI coding agent

This page is for agents (and people) building a product client on top of mspcore.

## Rules of thumb

1. **Depend, don't copy.** Add `mspcore>=0.1,<0.2` to `dependencies`. Do not vendor or
   edit mspcore. If it's missing something, write the workaround in your own package and
   file a request in mspcore's `REQUESTS.md`.
2. **Your public API never exposes mspcore names.** Define `<Product>Error(MSPError)` and
   product subclasses of each mspcore error you raise. Wire them in with
   `error_map = build_error_map(...)`. Callers import from your package only.
3. **One client class:** `class <Product>Client(<Domain>Mixin, ..., HTTPClient)`. Build the
   auth strategy in `__init__` from plain constructor arguments (`api_key`, `client_id`,
   ...) so `from_env()` can fill them in. Set `env_prefix`, `env_vars`, `env_required`,
   `user_agent`.
4. **Mixins** use the `TYPE_CHECKING` base trick from the README. Never define stub methods
   on a mixin: they shadow `HTTPClient` methods at runtime.
5. **Models** are `@dataclass` + `FromDictMixin`. Write `Optional[X]`, not `X | None`
   (Python 3.9). Use `model_field(alias=...)` only when the automatic
   snake/camel/Pascal/kebab matching doesn't find the key.
6. **Pagination:** pick the paginator that matches the API, and pass `self` as the client.
   Return iterators from `iter_*` methods and lists from `list_*` methods if you want both.
7. **Credentials** go in `SecretString`, or straight into an auth strategy, which wraps
   them for you. Never log them, and never put them in a URL you log.
8. **Tests:** `pytest_plugins = ["mspcore.testing.pytest_plugin"]`, use `mocked_responses`
   and `no_sleep`, build payloads with `ModelFactory`, and record real fixtures with
   `FixtureRecorder` + `Sanitiser`. Read each fixture before committing it.

## Choosing an auth strategy

| API sends credentials as | Use |
|---|---|
| one header (`x-api-key`, `Authorization: Bearer <static token>`) | `HeaderAuth` / `HeaderAuth.bearer` |
| several headers (integration code + user + secret) | `MultiHeaderAuth` |
| HTTP basic | `BasicAuth` |
| OAuth2 client credentials | `OAuth2ClientCredentials` |
| OAuth2 password grant (possibly with a fixed public client in a basic header) | `OAuth2PasswordGrant(..., client_auth="basic")` |
| something else (signed requests, query-string keys, ...) | subclass `AuthStrategy` and implement `apply()` (and `invalidate()` if it can refresh) |

## Choosing a paginator

| Response looks like | Use |
|---|---|
| `?page=N&pageSize=M`, or the same in a POST body | `PagePaginator` (`location="json"` for bodies) |
| `{"items": [...], "pageDetails": {"nextPageUrl": ...}}` | `NextPageUrlPaginator` (set `items_key` if the list has another name) |
| JSON:API `{"data": [...], "links": {"next": ...}}` | `JSONAPIPaginator` (+ `jsonapi_flatten` for models) |
| OData `{"value": [...], "@odata.nextLink": ...}` | `ODataPaginator` |
| an opaque token in the body or a header | `ContinuationTokenPaginator` |
| offset/limit, cursors in `Link` headers, ... | subclass `Paginator`, implement `_next_request` (or file a request) |
