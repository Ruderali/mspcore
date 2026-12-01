import enum
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Optional

import pytest

from mspcore import UTC, FromDictMixin, ValidationError, jsonapi_flatten, model_field
from mspcore.models import camel_case, kebab_case, pascal_case, snake_case


class Status(enum.Enum):
    ONLINE = "online"
    OFFLINE = "offline"


@dataclass
class Site(FromDictMixin):
    id: int
    name: str


@dataclass
class Device(FromDictMixin):
    id: int
    host_name: str
    site: Optional[Site]
    online: bool = False
    cpu_load: Optional[float] = None
    last_seen: Optional[datetime] = None
    warranty_end: Optional[date] = None
    status: Optional[Status] = None
    tags: list[str] = field(default_factory=list)
    sites: list[Site] = field(default_factory=list)
    pair: tuple[int, ...] = ()
    display: Optional[str] = model_field(alias="siteDisplayName", default=None)
    upper: Optional[str] = model_field(parser=lambda v: str(v).upper(), default=None)
    computed: int = field(default=0, init=False)
    anything: Any = None


def test_case_helpers() -> None:
    assert camel_case("last_seen_at") == "lastSeenAt"
    assert pascal_case("last_seen_at") == "LastSeenAt"
    assert kebab_case("last_seen_at") == "last-seen-at"
    assert snake_case("lastSeenAt") == "last_seen_at"
    assert snake_case("last-seen-at") == "last_seen_at"
    assert snake_case("LastSeenAt") == "last_seen_at"
    assert snake_case("deviceUID") == "device_uid"


def test_from_dict_full() -> None:
    d = Device.from_dict(
        {
            "id": "7",
            "hostName": "pc-1",
            "Site": {"id": 1, "name": "HQ", "extra": True},
            "online": "true",
            "cpu-load": "0.5",
            "lastSeen": 1767225600000,
            "warrantyEnd": "2027-06-30",
            "status": "online",
            "tags": ["a"],
            "sites": [{"id": 2, "name": "B"}],
            "pair": [1, "2"],
            "siteDisplayName": "Head Office",
            "upper": "abc",
            "computed": 99,
            "unknown_field": "ignored",
        }
    )
    assert d.id == 7 and d.host_name == "pc-1"
    assert d.site == Site(1, "HQ")
    assert d.online is True and d.cpu_load == 0.5
    assert d.last_seen == datetime(2026, 1, 1, tzinfo=UTC)
    assert d.warranty_end == date(2027, 6, 30)
    assert d.status is Status.ONLINE
    assert d.sites == [Site(2, "B")] and d.pair == (1, 2)
    assert d.display == "Head Office" and d.upper == "ABC"
    assert d.computed == 0


def test_missing_optionals_and_tolerance() -> None:
    d = Device.from_dict(
        {
            "id": 1.0,
            "host_name": "x",
            "online": "maybe",
            "cpu_load": "n/a",
            "last_seen": "garbage",
            "warranty_end": "garbage",
            "status": "rebooting",
            "sites": None,
        }
    )
    assert d.id == 1 and d.site is None
    assert d.online == "maybe" and d.cpu_load == "n/a"  # kept raw rather than raising
    assert d.last_seen == "garbage" and d.warranty_end == "garbage"
    assert d.status == "rebooting"
    assert d.sites is None
    assert Device.from_dict({"id": 1, "host_name": "x", "online": "0"}).online is False
    assert Device.from_dict({"id": 1, "host_name": "x", "online": "no"}).online is False


def test_missing_required_raises() -> None:
    with pytest.raises(ValidationError, match="id, host_name"):
        Device.from_dict({})
    with pytest.raises(ValidationError, match="expected a mapping"):
        Device.from_dict(["not", "a", "dict"])  # type: ignore[arg-type]


def test_not_a_dataclass() -> None:
    class Plain(FromDictMixin):
        pass

    with pytest.raises(TypeError):
        Plain.from_dict({})


def test_unresolvable_hints_fall_back() -> None:
    @dataclass
    class Fwd(FromDictMixin):
        a: "DoesNotExist"  # type: ignore[name-defined] # noqa: F821
        b: int = 0

    f = Fwd.from_dict({"a": {"x": 1}, "b": "2"})
    assert f.a == {"x": 1} and f.b == "2"  # no conversion without hints
    assert Fwd.from_dict({}).a is None  # unknown type treated as optional


def test_from_list() -> None:
    assert Site.from_list([{"id": 1, "name": "a"}]) == [Site(1, "a")]
    assert Site.from_list(None) == []


def test_to_dict() -> None:
    d = Device.from_dict(
        {
            "id": 1,
            "host_name": "h",
            "site": {"id": 2, "name": "s"},
            "lastSeen": "2026-01-01T10:00:00+10:00",
            "warrantyEnd": "2026-02-01",
            "status": "offline",
            "siteDisplayName": "D",
            "anything": {"k": [Site(3, "t")]},
        }
    )
    out = d.to_dict()
    assert out["site"] == {"id": 2, "name": "s"}
    assert out["last_seen"] == "2026-01-01T00:00:00Z"
    assert out["warranty_end"] == "2026-02-01"
    assert out["status"] == "offline"
    assert out["siteDisplayName"] == "D" and "display" not in out
    assert out["anything"] == {"k": [{"id": 3, "name": "t"}]}
    assert d.to_dict(by_alias=False)["display"] == "D"
    slim = d.to_dict(exclude_none=True)
    assert "cpu_load" not in slim and "upper" not in slim


def test_jsonapi_flatten() -> None:
    resource = {
        "id": "1",
        "type": "orgs",
        "attributes": {"name": "A", "id": "shadowed"},
        "relationships": {"x": {}},
    }
    assert jsonapi_flatten(resource) == {
        "id": "1",
        "name": "A",
        "type": "orgs",
        "relationships": {"x": {}},
    }
    assert jsonapi_flatten({"id": "2", "type": "t"}) == {"id": "2", "type": "t"}


def test_collection_conversions() -> None:

    @dataclass
    class Coll(FromDictMixin):
        ids: Optional[set[int]] = None
        frozen: Optional[frozenset[str]] = None
        when: Optional[list[datetime]] = None

    c = Coll.from_dict({"ids": ["1", 2], "frozen": ["a"], "when": "not-a-list"})
    assert c.ids == {1, 2} and c.frozen == frozenset({"a"}) and c.when == "not-a-list"
    assert Coll.from_dict({"when": [0]}).when == [datetime(1970, 1, 1, tzinfo=UTC)]
