from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.domain.venue import Venue, normalize_category

NOW = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)


def _venue(**overrides) -> Venue:
    values = {
        "id": "seed-venues-gz-001",
        "name": "越秀公园",
        "city": "广州",
        "category": "公园",
        "geo": GeoPoint(23.1428, 113.2603),
        "source_id": "seed-venues",
        "external_id": "gz-001",
        "address": "广州市越秀区解放北路988号",
        "district": "越秀区",
        "is_free": True,
        "tags": ("公园", "广州"),
        "first_seen_at": NOW,
        "last_seen_at": NOW,
    }
    values.update(overrides)
    return Venue(**values)


def test_normalize_category_matches_tencent_style_labels() -> None:
    assert normalize_category("旅游景点:公园") == "公园"
    assert normalize_category("娱乐休闲:电影院") == "电影院"
    assert normalize_category("旅游景点:动物园", "广州动物园") == "动物园"
    assert normalize_category("科技文化:博物馆") == "博物馆"


def test_normalize_category_uses_requested_keyword_first() -> None:
    # 平台把“星海音乐厅”归到“文化场馆”，但我们请求的就是剧院。
    assert normalize_category("剧院", "文化场馆", "星海音乐厅") == "剧院"


def test_normalize_category_falls_back_to_other() -> None:
    assert normalize_category("公司企业:写字楼") == "其他"
    assert normalize_category() == "其他"


def test_venue_accepts_unknown_free_status() -> None:
    venue = _venue(is_free=None)

    assert venue.is_free is None


def test_venue_rejects_blank_name() -> None:
    with pytest.raises(DomainValidationError):
        _venue(name="  ")


def test_venue_rejects_non_http_source_url() -> None:
    with pytest.raises(DomainValidationError):
        _venue(source_url="javascript:alert(1)")


def test_venue_rejects_duplicate_tags() -> None:
    with pytest.raises(DomainValidationError):
        _venue(tags=("公园", "公园"))
