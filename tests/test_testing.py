import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pytest
import requests
import responses

from mspcore import FromDictMixin, HTTPClient
from mspcore.testing import (
    REDACTED,
    FixtureRecorder,
    ModelFactory,
    Sanitiser,
    add_fixture,
    jsonapi_page,
    load_fixture,
    next_page_url_page,
    odata_page,
    record_response,
)

BASE = "https://acme-tenant.example.net/api"


@dataclass
class Org(FromDictMixin):
    id: int
    name: str
    tags: Optional[list] = None


# ------------------------------------------------------------------ factory


def test_factory_sequences_and_overrides() -> None:
    f = ModelFactory(Org, {"id": lambda n: n * 10, "name": "Org {n}", "tags": ["a"]})
    first = f.payload()
    assert first == {"id": 10, "name": "Org 1", "tags": ["a"]}
    first["tags"].append("mutated")
    assert f.payload(name="Fixed {n}") == {"id": 20, "name": "Fixed 2", "tags": ["a"]}
    assert f.build(tags=None) == Org(30, "Org 3", None)
    assert [o.id for o in f.batch(2)] == [40, 50]
    assert [p["id"] for p in f.payloads(2)] == [60, 70]
    f.reset()
    assert f.payload()["id"] == 10


def test_factory_without_model() -> None:
    f: ModelFactory = ModelFactory(None, {"x": 1}, start=5)
    assert f.payload(y="{n}") == {"x": 1, "y": "5"}
    with pytest.raises(TypeError):
        f.build()


def test_page_builders() -> None:
    page = jsonapi_page([{"id": 1, "name": "A"}], resource_type="orgs", next_url="n", meta={"t": 1})
    assert page == {
        "data": [{"id": "1", "type": "orgs", "attributes": {"name": "A"}}],
        "links": {"next": "n"},
        "meta": {"t": 1},
    }
    assert jsonapi_page([{"id": 1}]) == {"data": [{"id": 1}], "links": {}}
    assert odata_page([1], next_link="n") == {"value": [1], "@odata.nextLink": "n"}
    assert odata_page([]) == {"value": []}
    assert next_page_url_page([1], items_key="devices") == {
        "devices": [1],
        "pageDetails": {"count": 1, "nextPageUrl": None},
    }


# ------------------------------------------------------------------ sanitiser


def test_sanitiser_data() -> None:
    s = Sanitiser(
        replacements={"Acme Pty Ltd": "Example Co", "acme": "example"}, extra_redact_keys=["phone"]
    )
    cleaned = s.data(
        {
            "name": "ACME Pty Ltd",
            "host": "acme-tenant.example.net",
            "contact": "jane.doe@acme.com.au",
            "api_key": "k-123",
            "AccessToken": "t",
            "password": "",
            "mobilePhone": "0400 000 000",
            "nested": [{"clientSecret": "s", "ok": 1}],
            "count": 3,
            "acme_field": True,
        }
    )
    assert cleaned == {
        "name": "Example Co",
        "host": "example-tenant.example.net",
        "contact": "user@example.com",
        "api_key": REDACTED,
        "AccessToken": REDACTED,
        "password": "",
        "mobilePhone": REDACTED,
        "nested": [{"clientSecret": REDACTED, "ok": 1}],
        "count": 3,
        "example_field": True,
    }


def test_sanitiser_options() -> None:
    s = Sanitiser(redact_keys=["ssn"], patterns=[(r"\d{3}-\d{4}", "000-0000")], scrub_emails=False)
    assert s.data({"ssn": "1", "password": "visible", "p": "555-1234 a@b.co"}) == {
        "ssn": REDACTED,
        "password": "visible",
        "p": "000-0000 a@b.co",
    }


def test_sanitiser_url_and_headers() -> None:
    s = Sanitiser(replacements={"acme-tenant": "tenant"})
    url = s.url(f"{BASE}/orgs?page[size]=5&apikey=abc&q=x#frag")
    assert url == f"https://tenant.example.net/api/orgs?page[size]=5&apikey={REDACTED}&q=x"
    headers = s.headers(
        {
            "Content-Type": "application/json",
            "Set-Cookie": "sid=1",
            "Date": "now",
            "X-Session-Token": "t",
            "X-RateLimit-Remaining": "9",
            "Location": f"{BASE}/x",
        }
    )
    assert headers == {
        "Content-Type": "application/json",
        "X-Session-Token": REDACTED,
        "X-RateLimit-Remaining": "9",
        "Location": "https://tenant.example.net/api/x",
    }
    assert Sanitiser(drop_headers=[]).headers({"Set-Cookie": "sid=1"}) == {"Set-Cookie": REDACTED}


# ------------------------------------------------------------------ recording & replay


@responses.activate
def test_record_and_replay(tmp_path: Path) -> None:
    responses.get(
        f"{BASE}/orgs",
        json={"data": [{"id": 1, "name": "Acme", "token": "t"}]},
        headers={"Set-Cookie": "x", "X-Total": "1"},
    )
    client = HTTPClient(BASE)
    scrub = Sanitiser(
        replacements={"acme-tenant.example.net": "api.example.com", "Acme": "Example"}
    )
    with FixtureRecorder(client, tmp_path / "fx", sanitiser=scrub) as rec:
        client.get("orgs", params={"api_key": "SECRET"})
        client.get("orgs")
    assert [p.name for p in rec.paths] == ["get_api_orgs.json", "get_api_orgs_2.json"]
    assert len(client.session.hooks["response"]) == 0
    text = rec.paths[0].read_text(encoding="utf-8")
    assert "SECRET" not in text and "Acme" not in text and "acme-tenant" not in text
    fixture = load_fixture(rec.paths[0])
    assert fixture["request"] == {
        "method": "GET",
        "url": f"https://api.example.com/api/orgs?api_key={REDACTED}",
    }
    assert fixture["response"]["headers"] == {"Content-Type": "application/json", "X-Total": "1"}
    assert fixture["response"]["body"]["data"][0] == {"id": 1, "name": "Example", "token": REDACTED}

    with responses.RequestsMock() as rsps:
        add_fixture(rsps, rec.paths[1], url="https://api.example.com/api/orgs")
        assert HTTPClient("https://api.example.com/api").get("orgs")["data"][0]["id"] == 1


def test_record_response_text_and_replay(tmp_path: Path) -> None:
    with responses.RequestsMock() as rsps:
        rsps.post(f"{BASE}/ping", body="pong from acme", status=202, content_type="text/plain")
        resp = requests.post(f"{BASE}/ping")
    path = tmp_path / "deep" / "ping.json"
    fixture = record_response(resp, path, Sanitiser(replacements={"acme": "example"}))
    assert json.loads(path.read_text(encoding="utf-8")) == fixture
    assert fixture["response"]["body"] == "pong from example"

    with responses.RequestsMock() as rsps:
        add_fixture(rsps, fixture)
        replay = requests.post(f"{BASE.replace('acme', 'example')}/ping")
        assert (replay.status_code, replay.text) == (202, "pong from example")
        assert replay.headers["Content-Type"].startswith("text/plain")

    empty = {
        "request": {"method": "DELETE", "url": "https://x.example/a"},
        "response": {"status": 204, "body": None},
    }
    with responses.RequestsMock() as rsps:
        add_fixture(rsps, empty)
        assert requests.delete("https://x.example/a").status_code == 204


def test_recorder_accepts_session_and_custom_name(tmp_path: Path) -> None:
    session = requests.Session()
    with responses.RequestsMock() as rsps:
        rsps.get("https://x.example/", json={})
        with FixtureRecorder(session, tmp_path, name=lambda r, i: f"custom_{i}.json") as rec:
            session.get("https://x.example/")
    assert rec.paths == [tmp_path / "custom_1.json"]
    with pytest.raises(TypeError):
        FixtureRecorder(object(), tmp_path)


# ------------------------------------------------------------------ pytest plugin


def test_mocked_responses_fixture(mocked_responses: responses.RequestsMock) -> None:
    mocked_responses.get("https://x.example/a", json={"ok": True})
    assert requests.get("https://x.example/a").json() == {"ok": True}


def test_fixture_dir(fixture_dir: Path) -> None:
    assert fixture_dir == Path(__file__).parent / "fixtures"
