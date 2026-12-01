import json
from typing import Any

import pytest
import responses
from responses import matchers

from mspcore import (
    APIError,
    ContinuationTokenPaginator,
    HTTPClient,
    JSONAPIPaginator,
    NextPageUrlPaginator,
    ODataPaginator,
    PagePaginator,
    Paginator,
    ValidationError,
)
from mspcore.pagination import get_path
from mspcore.testing import jsonapi_page, next_page_url_page, odata_page

BASE = "https://api.example.com/v1"


@pytest.fixture
def client() -> HTTPClient:
    return HTTPClient(BASE)


def test_get_path() -> None:
    data = {"a": {"b": {"c": 1}}, "@odata.nextLink": "n", "x.y": {"z": 2}, "x": {"q": 3}}
    assert get_path(data, "a.b.c") == 1
    assert get_path(data, "@odata.nextLink") == "n"
    assert get_path(data, "x.y.z") == 2
    assert get_path(data, "x.q") == 3
    assert get_path(data, "a.missing", "d") == "d"
    assert get_path([1], "a") is None


def test_base_paginator_is_abstract(client: HTTPClient) -> None:
    with responses.RequestsMock() as rsps:
        rsps.get(f"{BASE}/x", json=[1])
        with pytest.raises(NotImplementedError):
            list(Paginator(client, "x"))


# ------------------------------------------------------------------ page/size


@responses.activate
def test_page_paginator_short_page(client: HTTPClient) -> None:
    for page, items in ((1, [1, 2]), (2, [3, 4]), (3, [5])):
        responses.get(
            f"{BASE}/devices",
            json={"data": items},
            match=[matchers.query_param_matcher({"page": str(page), "pageSize": "2", "q": "x"})],
        )
    pager = PagePaginator(client, "devices", params={"q": "x"}, page_size=2, items_key="data")
    assert pager.all() == [1, 2, 3, 4, 5]


@responses.activate
def test_page_paginator_empty_page_and_list_body(client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", json=[1, 2])
    responses.get(f"{BASE}/x", json=[])
    pager = PagePaginator(client, "x", page_size=None, size_param=None, first_page=0)
    assert list(pager) == [1, 2]
    assert responses.calls[0].request.params == {"page": "0"}


@responses.activate
def test_page_paginator_totals(client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", json={"data": [1, 2], "totalItems": 4, "totalPages": 9})
    responses.get(f"{BASE}/x", json={"data": [3, 4], "totalItems": 4, "totalPages": 9})
    assert PagePaginator(
        client, "x", page_size=2, items_key="data", total_key="totalItems"
    ).all() == [1, 2, 3, 4]

    responses.get(f"{BASE}/y", json={"data": [1, 2], "meta": {"pages": 2}})
    responses.get(f"{BASE}/y", json={"data": [3, 4], "meta": {"pages": "2"}})
    pager = PagePaginator(client, "y", page_size=2, items_key="data", total_pages_key="meta.pages")
    assert pager.all() == [1, 2, 3, 4]
    assert len(responses.calls) == 4


@responses.activate
def test_page_paginator_in_json_body(client: HTTPClient) -> None:
    for page, items in ((1, [{"id": 1}, {"id": 2}]), (2, [])):
        responses.post(
            f"{BASE}/search",
            json=items,
            match=[
                matchers.json_params_matcher(
                    {"filter": {"name": "a"}, "paging": {"pageNumber": page, "pageSize": 2}}
                )
            ],
        )
    pager = PagePaginator(
        client,
        "search",
        method="POST",
        json={"filter": {"name": "a"}},
        page_param="paging.pageNumber",
        size_param="paging.pageSize",
        page_size=2,
        location="json",
    )
    assert [d["id"] for d in pager] == [1, 2]
    assert pager.json == {"filter": {"name": "a"}}  # original body untouched


def test_page_paginator_validation(client: HTTPClient) -> None:
    with pytest.raises(ValidationError):
        PagePaginator(client, "x", location="header")
    pager = PagePaginator(client, "x", method="POST", json=[1], location="json")
    with pytest.raises(ValidationError):
        list(pager)


@responses.activate
def test_max_pages_and_max_items(client: HTTPClient) -> None:
    for _ in range(3):
        responses.get(f"{BASE}/x", json=[1, 2])
    assert PagePaginator(client, "x", page_size=2, max_pages=2).all() == [1, 2, 1, 2]
    assert PagePaginator(client, "x", page_size=2, max_items=1).all() == [1]
    assert len(responses.calls) == 3


@responses.activate
def test_first_and_pages(client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", json=[7, 8])
    pager = PagePaginator(client, "x", page_size=10)
    assert pager.first() == 7
    responses.get(f"{BASE}/y", json=[])
    assert PagePaginator(client, "y").first() is None
    responses.get(f"{BASE}/z", json=[1])
    pages = list(PagePaginator(client, "z").pages())
    assert pages[0].number == 1 and pages[0].body == [1] and pages[0].response.status_code == 200


@responses.activate
def test_extract_items_variants(client: HTTPClient) -> None:
    pager = PagePaginator(client, "x", items_key=lambda body: (i for i in body["rows"]))
    assert pager.extract_items({"rows": [1]}) == [1]
    assert PagePaginator(client, "x", items_key="rows").extract_items({}) == []
    with pytest.raises(ValidationError):
        PagePaginator(client, "x", items_key="rows").extract_items({"rows": {"a": 1}})


# ------------------------------------------------------------------ next URL styles


@responses.activate
def test_next_page_url(client: HTTPClient) -> None:
    responses.post(
        f"{BASE}/Tickets/query",
        json=next_page_url_page([1, 2], next_url=f"{BASE}/Tickets/query/next?paging=abc"),
    )
    responses.get(
        f"{BASE}/Tickets/query/next",
        json=next_page_url_page([3]),
        match=[matchers.query_param_matcher({"paging": "abc"})],
    )
    pager = NextPageUrlPaginator(client, "Tickets/query", method="POST", json={"filter": []})
    assert pager.all() == [1, 2, 3]
    assert responses.calls[1].request.method == "GET"


@responses.activate
def test_next_page_url_relative_and_custom_keys(client: HTTPClient) -> None:
    responses.get(
        f"{BASE}/account/sites",
        json={"sites": [1], "pageDetails": {"nextPageUrl": "/v1/account/sites?page=1"}},
    )
    responses.get(
        f"{BASE}/account/sites",
        json={"sites": [2], "pageDetails": {"nextPageUrl": None}},
        match=[matchers.query_param_matcher({"page": "1"})],
    )
    pager = NextPageUrlPaginator(client, "account/sites", items_key="sites")
    assert pager.all() == [1, 2]


@responses.activate
def test_next_url_to_other_origin_is_refused(client: HTTPClient) -> None:
    responses.get(
        f"{BASE}/x",
        json={"items": [1], "pageDetails": {"nextPageUrl": "https://evil.example.org/x"}},
    )
    with pytest.raises(APIError, match="another origin"):
        list(NextPageUrlPaginator(client, "x"))


@responses.activate
def test_repeated_next_link_stops(client: HTTPClient) -> None:
    body = {"items": [1], "pageDetails": {"nextPageUrl": f"{BASE}/x"}}
    responses.get(f"{BASE}/x", json=body)
    assert NextPageUrlPaginator(client, f"{BASE}/x").all() == [1]


@responses.activate
def test_jsonapi(client: HTTPClient) -> None:
    responses.get(
        f"{BASE}/organizations",
        json=jsonapi_page(
            [{"id": 1, "name": "A"}],
            resource_type="organizations",
            next_url=f"{BASE}/organizations?page%5Bnumber%5D=2&page%5Bsize%5D=1",
            meta={"total": 2},
        ),
        match=[matchers.query_param_matcher({"page[size]": "1"})],
    )
    responses.get(
        f"{BASE}/organizations",
        json={
            "data": [{"id": "2", "type": "organizations", "attributes": {"name": "B"}}],
            "links": {"next": {"href": None}},
        },
        match=[matchers.query_param_matcher({"page[number]": "2", "page[size]": "1"})],
    )
    names = [
        o["attributes"]["name"] for o in JSONAPIPaginator(client, "organizations", page_size=1)
    ]
    assert names == ["A", "B"]


@responses.activate
def test_odata(client: HTTPClient) -> None:
    responses.get(
        f"{BASE}/Companies",
        json=odata_page([{"Id": 1}], next_link=f"{BASE}/Companies?$skip=1"),
        match=[matchers.query_param_matcher({"$top": "1"})],
    )
    responses.get(
        f"{BASE}/Companies",
        json=odata_page([{"Id": 2}]),
        match=[matchers.query_param_matcher({"$skip": "1"})],
    )
    assert [c["Id"] for c in ODataPaginator(client, "Companies", page_size=1)] == [1, 2]


# ------------------------------------------------------------------ continuation token


@responses.activate
def test_continuation_token_in_params(client: HTTPClient) -> None:
    responses.get(
        f"{BASE}/logs",
        json={"items": [1], "continuationToken": "t1"},
        match=[matchers.query_param_matcher({"q": "a"})],
    )
    responses.get(
        f"{BASE}/logs",
        json={"items": [2], "continuationToken": None},
        match=[matchers.query_param_matcher({"q": "a", "continuationToken": "t1"})],
    )
    assert ContinuationTokenPaginator(client, "logs", params={"q": "a"}).all() == [1, 2]


@responses.activate
def test_continuation_token_in_json(client: HTTPClient) -> None:
    responses.post(f"{BASE}/search", json={"results": [1], "meta": {"next": "t1"}})
    responses.post(
        f"{BASE}/search",
        json={"results": [2], "meta": {}},
        match=[matchers.json_params_matcher({"paging": {"token": "t1"}})],
    )
    pager = ContinuationTokenPaginator(
        client,
        "search",
        method="POST",
        items_key="results",
        token_key="meta.next",
        token_param="paging.token",
        location="json",
    )
    assert pager.all() == [1, 2]
    assert json.loads(responses.calls[0].request.body or b"null") is None


@responses.activate
def test_continuation_token_via_headers(client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", json=[1], headers={"X-Continuation": "abc"})
    responses.get(
        f"{BASE}/x",
        json=[2],
        match=[matchers.header_matcher({"X-Continuation": "abc", "X-Base": "1"})],
    )
    pager = ContinuationTokenPaginator(
        client,
        "x",
        items_key=None,
        token_key=None,
        token_header="X-Continuation",
        token_param="X-Continuation",
        location="header",
        headers={"X-Base": "1"},
    )
    assert pager.all() == [1, 2]
    # re-iterating starts again from the base headers
    responses.get(f"{BASE}/x", json=[9])
    assert pager.first() == 9


def test_continuation_validation(client: HTTPClient) -> None:
    with pytest.raises(ValidationError):
        ContinuationTokenPaginator(client, "x", location="cookie")
    with pytest.raises(ValidationError):
        ContinuationTokenPaginator(client, "x", token_key=None)


@responses.activate
def test_continuation_json_location_needs_object(client: HTTPClient) -> None:
    responses.post(f"{BASE}/x", json={"items": [1], "continuationToken": "t"})
    pager = ContinuationTokenPaginator(client, "x", method="POST", json=[1], location="json")
    with pytest.raises(ValidationError):
        list(pager)


class _FakeClient:
    """Paginators accept anything with request_raw."""

    def __init__(self, inner: HTTPClient) -> None:
        self.inner = inner
        self.calls = 0

    def request_raw(self, method: str, path: str, **kwargs: Any) -> Any:
        self.calls += 1
        return self.inner.request_raw(method, path, **kwargs)


@responses.activate
def test_duck_typed_client(client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", json=odata_page([1]))
    fake = _FakeClient(client)
    assert ODataPaginator(fake, "x").all() == [1]
    assert fake.calls == 1


@responses.activate
def test_max_items_on_page_boundary_and_bad_totals(client: HTTPClient) -> None:
    responses.get(f"{BASE}/x", json={"data": [1, 2]})
    assert PagePaginator(client, "x", page_size=2, items_key="data", max_items=2).all() == [1, 2]
    assert len(responses.calls) == 1
    responses.get(f"{BASE}/y", json={"data": [1, 2], "total": "lots"})
    responses.get(f"{BASE}/y", json={"data": [], "total": "lots"})
    pager = PagePaginator(client, "y", page_size=2, items_key="data", total_key="total")
    assert pager.all() == [1, 2]
    assert len(responses.calls) == 3
