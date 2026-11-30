from __future__ import annotations

from datetime import datetime, timezone

from app.domain.geo import GeoPoint
from app.infra.places import PlaceHit
from app.sources.venues import (
    SEED_CSV_PATH,
    TencentVenueSource,
    _drop_sub_pois,
    hit_to_record,
    load_seed_venues,
)

NOW = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)


def _hit(name: str, *, category: str = "旅游景点:公园", external_id: str = "1") -> PlaceHit:
    return PlaceHit(
        external_id=external_id,
        name=name,
        category=category,
        address="广州市越秀区某路1号",
        district="越秀区",
        point=GeoPoint(23.128, 113.26),
        tel="020-00000000",
    )


def test_hit_to_record_normalizes_category() -> None:
    record = hit_to_record(_hit("越秀公园"), seen_at=NOW, source_id="tencent-poi")

    assert record is not None
    assert record.venue.category == "公园"
    assert record.venue.source_id == "tencent-poi"
    assert record.venue.id == "tencent-poi-1"
    assert record.venue.is_free is None
    assert record.venue.geo.lat == 23.128


def test_hit_to_record_uses_platform_category_not_requested_keyword() -> None:
    # 用“公园”搜出来的文旅街区应该归到“景点”，而不是被硬套成公园。
    record = hit_to_record(
        _hit("北京路文化旅游区", category="旅游景点:景点"),
        seen_at=NOW,
        source_id="tencent-poi",
    )

    assert record is not None
    assert record.venue.category == "景点"


def test_hit_to_record_requires_external_id() -> None:
    assert (
        hit_to_record(_hit("人民公园", external_id=""), seen_at=NOW, source_id="x")
        is None
    )


def test_drop_sub_pois_keeps_parent() -> None:
    hits = [
        _hit("广州动物园", category="旅游景点:动物园", external_id="1"),
        _hit("广州动物园-猛兽区", category="旅游景点:动物园", external_id="2"),
        _hit("广州动物园-大熊猫馆", category="旅游景点:动物园", external_id="3"),
    ]

    kept = _drop_sub_pois(hits)

    assert [item.name for item in kept] == ["广州动物园"]


def test_drop_sub_pois_keeps_distinct_branches() -> None:
    hits = [
        _hit("万达影城(北京路店)", category="娱乐休闲:电影院", external_id="1"),
        _hit("万达影城(天河店)", category="娱乐休闲:电影院", external_id="2"),
    ]

    kept = _drop_sub_pois(hits)

    assert len(kept) == 2


def test_seed_csv_loads_and_is_valid() -> None:
    records = load_seed_venues(SEED_CSV_PATH, now=NOW)

    assert len(records) >= 30
    categories = {record.venue.category for record in records}
    assert {"公园", "动物园", "电影院"} <= categories
    for record in records:
        assert record.venue.city == "广州"
        assert record.venue.source_id == "seed-venues"
        assert 22.5 < record.venue.geo.lat < 24.0
        assert 112.9 < record.venue.geo.lng < 114.1


def test_tencent_source_dedupes_same_place() -> None:
    class FakeClient:
        def search(self, keyword: str, **kwargs):
            return [
                _hit("万达影城(北京路店)", category="娱乐休闲:电影院", external_id="a"),
                _hit("万达影城(北京路店)", category="娱乐休闲:电影院", external_id="b"),
            ]

    source = TencentVenueSource(
        client=FakeClient(),  # type: ignore[arg-type]
        categories=("电影院",),
    )

    records = source.fetch(now=NOW)

    assert len(records) == 1


def test_tencent_source_drops_nested_sub_pois_across_pages() -> None:
    class FakeClient:
        def search(self, keyword: str, **kwargs):
            return [
                _hit("广州动物园", category="旅游景点:动物园", external_id="1"),
                _hit("广州动物园-大熊猫馆", category="旅游景点:动物园", external_id="2"),
                _hit("广州动物园飞禽大观", category="旅游景点:动物园", external_id="3"),
            ]

    source = TencentVenueSource(
        client=FakeClient(),  # type: ignore[arg-type]
        categories=("动物园",),
    )

    records = source.fetch(now=NOW)

    assert [record.venue.name for record in records] == ["广州动物园"]


def test_tencent_source_collapses_sub_pois_without_parent() -> None:
    class FakeClient:
        def search(self, keyword: str, **kwargs):
            # 真实情况：一整页都是子景点，父级“广州动物园”不在结果里。
            return [
                _hit("广州动物园-大熊猫馆", category="旅游景点:动物园", external_id="1"),
                _hit("广州动物园-猛兽区", category="旅游景点:动物园", external_id="2"),
                _hit("广州动物园飞禽大观", category="旅游景点:动物园", external_id="3"),
            ]

    source = TencentVenueSource(
        client=FakeClient(),  # type: ignore[arg-type]
        categories=("动物园",),
    )

    records = source.fetch(now=NOW)

    assert [record.venue.name for record in records] == ["广州动物园"]


def test_tencent_source_uses_client_and_dedupes() -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def search(self, keyword: str, **kwargs):
            self.calls.append(keyword)
            return [
                _hit("人民公园", category="旅游景点:公园", external_id="p1"),
                _hit("流花湖公园", category="旅游景点:公园", external_id="p2"),
            ]

    client = FakeClient()
    source = TencentVenueSource(
        client=client,  # type: ignore[arg-type]
        center=GeoPoint(23.1291, 113.2644),
        radius_km=5,
        categories=("公园", "动物园"),
    )

    records = source.fetch(now=NOW)

    assert client.calls == ["公园", "动物园"]
    assert {record.venue.external_id for record in records} == {"p1", "p2"}
