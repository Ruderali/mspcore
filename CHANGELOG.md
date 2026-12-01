# Changelog

## 0.1.0 — 2026-12-01

First release.

- `HTTPClient`: session, timeout, retries (429 on any method; network errors and
  502/503/504 on idempotent methods) honouring `Retry-After`, a one-shot token refresh on
  401, status → exception mapping, `from_env()`, same-origin guard, `NullHandler` logging.
- `MSPError` exception tree, `build_error_map()` for product-specific classes.
- `SecretString`.
- Auth strategies: `HeaderAuth`, `MultiHeaderAuth`, `BasicAuth`, `OAuth2ClientCredentials`,
  `OAuth2PasswordGrant`.
- Paginators: `PagePaginator`, `NextPageUrlPaginator`, `JSONAPIPaginator`,
  `ODataPaginator`, `ContinuationTokenPaginator`.
- `FromDictMixin`, `model_field`, `jsonapi_flatten`; datetime/timezone helpers.
- `mspcore[testing]`: `ModelFactory`, page builders, `Sanitiser`, `FixtureRecorder`,
  `add_fixture`, pytest plugin.
