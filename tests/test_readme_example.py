"""The README's worked example, kept runnable so it cannot rot."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

import pytest
import responses

import mspcore
from mspcore import (
    FromDictMixin,
    HeaderAuth,
    HTTPClient,
    JSONAPIPaginator,
    MSPError,
    SecretString,
    build_error_map,
    jsonapi_flatten,
    model_field,
)
from mspcore.testing import ModelFactory, jsonapi_page

# ---- widgetly/exceptions.py ------------------------------------------------------------


class WidgetlyError(MSPError):
    """Base for every Widgetly error."""


class AuthenticationError(WidgetlyError, mspcore.AuthenticationError): ...


class ForbiddenError(WidgetlyError, mspcore.ForbiddenError): ...


class APIError(WidgetlyError, mspcore.APIError): ...


class NotFoundError(APIError, mspcore.NotFoundError): ...


class RateLimitError(APIError, mspcore.RateLimitError): ...


class ValidationError(WidgetlyError, mspcore.ValidationError): ...


# ---- widgetly/models/organisation.py ---------------------------------------------------


@dataclass
class Organisation(FromDictMixin):
    id: int
    name: str
    short_name: Optional[str] = None  # found under "short-name" automatically
    created_at: Optional[datetime] = None  # "created-at" parsed to an aware datetime
    psa_id: Optional[str] = model_field(alias="psa-integration-id", default=None)


# ---- widgetly/mixins/organisations.py --------------------------------------------------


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


# ---- widgetly/client.py ----------------------------------------------------------------


class WidgetlyClient(OrganisationsMixin, HTTPClient):
    error_map = build_error_map(
        WidgetlyError,
        AuthenticationError,
        ForbiddenError,
        APIError,
        NotFoundError,
        RateLimitError,
        ValidationError,
    )
    env_prefix = "WIDGETLY"
    env_vars = {**HTTPClient.env_vars, "api_key": "API_KEY"}
    env_required = ("api_key",)
    user_agent = "widgetly/0.1.0"

    def __init__(
        self,
        api_key: str | SecretString,
        base_url: str = "https://api.widgetly.example",
        **kwargs: Any,
    ) -> None:
        super().__init__(base_url, HeaderAuth("x-api-key", api_key), **kwargs)


# ---- tests -----------------------------------------------------------------------------

BASE = "https://api.widgetly.example"
orgs: ModelFactory[Any] = ModelFactory(
    None, {"id": lambda n: n, "name": "Org {n}", "created-at": "2026-01-0{n}T00:00:00Z"}
)


def test_worked_example(mocked_responses: responses.RequestsMock) -> None:
    mocked_responses.get(
        f"{BASE}/organizations",
        json=jsonapi_page(
            orgs.payloads(2), resource_type="organizations", next_url=f"{BASE}/organizations?page=2"
        ),
    )
    mocked_responses.get(
        f"{BASE}/organizations",
        json=jsonapi_page(orgs.payloads(1), resource_type="organizations"),
        match=[responses.matchers.query_param_matcher({"page": "2"})],
    )
    mocked_responses.get(
        f"{BASE}/organizations/99", status=404, json={"errors": [{"title": "Not found"}]}
    )

    client = WidgetlyClient.from_env(environ={"WIDGETLY_API_KEY": "k"})
    found = list(client.iter_organisations(name="Org"))
    assert [o.name for o in found] == ["Org 1", "Org 2", "Org 3"]
    assert found[0].created_at == datetime(2026, 1, 1, tzinfo=mspcore.UTC)
    assert mocked_responses.calls[0].request.headers["x-api-key"] == "k"

    with pytest.raises(NotFoundError) as info:
        client.get_organisation(99)
    assert isinstance(info.value, WidgetlyError) and isinstance(info.value, mspcore.NotFoundError)
    assert str(info.value).startswith("[404] Not found")
