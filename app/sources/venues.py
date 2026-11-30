"""场地数据源：腾讯地图 POI + 本地种子。

两种模式：
1. 在线（有地图 key）：按类目关键词搜“附近的公园/动物园/电影院”，
   一次刷新把结果写进 venue 表，之后搜索只读库，不再打地图接口；
2. 离线（没有 key / 额度用完）：用 data/seed/guangzhou_venues.csv 兜底，
   保证页面和测试都有数据可用。

坐标处理：腾讯给的是 GCJ-02，TencentPlaceClient 已经转成 WGS-84，
这里不再重复转换。
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT
from app.domain.geo import GeoPoint
from app.domain.venue import Venue, normalize_category
from app.infra.places import PlaceHit, TencentPlaceClient

SOURCE_ID = "tencent-poi"
SOURCE_NAME = "腾讯地图场地"
SEED_SOURCE_ID = "seed-venues"
SEED_SOURCE_NAME = "广州场地种子"
SEED_CSV_PATH = PROJECT_ROOT / "data" / "seed" / "guangzhou_venues.csv"

CITY = "广州"
DEFAULT_CATEGORIES: tuple[str, ...] = (
    "公园",
    "动物园",
    "植物园",
    "水族馆",
    "电影院",
    "博物馆",
    "美术馆",
    "剧院",
    "游乐场",
)

# 请求关键词 → 希望归到的类目。关键词用中文全称，腾讯的召回率最好。
CATEGORY_KEYWORDS: dict[str, str] = {
    "公园": "公园",
    "动物园": "动物园",
    "植物园": "植物园",
    "水族馆": "水族馆",
    "电影院": "电影院",
    "博物馆": "博物馆",
    "美术馆": "美术馆",
    "剧院": "剧院",
    "游乐场": "游乐场",
    "美食": "美食",
    "咖啡": "咖啡",
    "绿道": "绿道",
    "景点": "景点",
    "商场": "商场",
    "市场": "市场",
}

_SUB_POI_SPLIT = re.compile(r"[-—]")

# 交通站、停车场、出入口不是“可去的场地”；“公园前”是地铁站名，不是公园。
_NOT_A_VENUE = re.compile(r"(地铁站|公交站|停车场|售票处|[出入]口|公园前)")


@dataclass(frozen=True)
class VenueRecord:
    """一条场地记录。和 SeedRecord 一样，只是没有原始记录层。"""

    venue: Venue


@dataclass(frozen=True)
class TencentVenueSource:
    """按类目在线抓场地。client 可注入，测试时用假实现。"""

    client: TencentPlaceClient
    center: GeoPoint | None = None
    radius_km: float = 5.0
    categories: tuple[str, ...] = DEFAULT_CATEGORIES
    city: str = CITY
    page_size: int = 20
    source_id: str = SOURCE_ID

    def fetch(self, *, now: datetime | None = None) -> list[VenueRecord]:
        seen_at = now or datetime.now(timezone.utc)
        by_id: dict[str, VenueRecord] = {}
        by_place: set[tuple[str, int, int]] = set()

        for category in self.categories:
            keyword = CATEGORY_KEYWORDS.get(category, category)
            hits = self.client.search(
                keyword,
                center=self.center,
                radius_km=self.radius_km,
                city=self.city,
                page_size=self.page_size,
            )
            for hit in _drop_sub_pois(hits):
                record = hit_to_record(
                    hit,
                    seen_at=seen_at,
                    source_id=self.source_id,
                )
                if record is None:
                    continue
                # 同一个地方在腾讯库里有多个 POI id（不同来源合并而来），
                # 按“名字 + 约 10 米网格”再去一次重，列表里就不会出现两条一模一样的。
                place = (
                    record.venue.name,
                    round(record.venue.geo.lat, 4),
                    round(record.venue.geo.lng, 4),
                )
                if place in by_place:
                    continue
                by_place.add(place)
                by_id[record.venue.id] = record

        return _drop_nested(list(by_id.values()))


def _drop_nested(records: list[VenueRecord]) -> list[VenueRecord]:
    """把“广州动物园-大熊猫馆”这类馆内子景点收敛成一个“广州动物园”。

    腾讯的地点搜索经常一整页 20 条全是子景点，父级根本不在结果里，
    所以不能只做“父级存在就丢子级”，还要在没有父级时按名字前缀合并：
    同一前缀（至少 4 个字）的多条子景点，合成一条以该前缀命名的场地。
    只认“短横线前缀”，不做模糊匹配。
    """
    by_name = {record.venue.name: record for record in records}

    # 第一步：父级也在结果里，直接丢子级。
    leftovers = [
        record
        for record in records
        if not _has_parent(record.venue.name, by_name)
    ]

    # 第二步：没有父级的子景点，按前缀分组，合成一条。
    groups: dict[str, list[VenueRecord]] = {}
    singles: list[VenueRecord] = []
    for record in leftovers:
        parent = _prefix(record.venue.name)
        if parent is None:
            singles.append(record)
            continue
        groups.setdefault(parent, []).append(record)

    collapsed: list[VenueRecord] = list(singles)
    for parent, group in groups.items():
        if len(group) == 1:
            collapsed.append(group[0])
            continue
        collapsed.append(_rename(group[0], parent))

    # 第三步：合并出父级之后，再收一次“父级 + 后缀”的漏网之鱼。
    names = {record.venue.name for record in collapsed}
    return [
        record
        for record in collapsed
        if not _has_parent(record.venue.name, names)
    ]


def _prefix(name: str) -> str | None:
    """取短横线前的部分；太短（少于 4 字）不当作父级名。"""
    for separator in ("-", "—", "–"):
        if separator in name:
            head = name.split(separator, 1)[0].strip()
            if len(head) >= 4 and head != name:
                return head
    return None


def _has_parent(name: str, names: dict[str, VenueRecord] | set[str]) -> bool:
    for other in names:
        if other != name and len(other) >= 4 and name.startswith(other):
            return True
    return False


def _rename(record: VenueRecord, name: str) -> VenueRecord:
    """用合并后的名字重建场地，id 也按名字稳定生成。"""
    venue = record.venue
    return VenueRecord(
        venue=replace(
            venue,
            id=f"{venue.source_id}-{name}",
            name=name,
            external_id=f"group-{name}",
        )
    )


def _drop_sub_pois(hits: list[PlaceHit]) -> list[PlaceHit]:
    """去掉“广州动物园-猛兽区”这类子区域，只留“广州动物园”。

    只对带短横线的名字生效：万达影城(北京路店)/(天河店) 是两个真实门店，
    不能因为前缀相同就合并。
    """
    names = {hit.name for hit in hits}
    kept: list[PlaceHit] = []
    for hit in hits:
        if _SUB_POI_SPLIT.search(hit.name):
            parent = _SUB_POI_SPLIT.split(hit.name, maxsplit=1)[0].strip()
            if parent and parent in names and parent != hit.name:
                continue
        kept.append(hit)
    return kept


def hit_to_record(
    hit: PlaceHit,
    *,
    seen_at: datetime,
    source_id: str,
) -> VenueRecord | None:
    name = hit.name.strip()
    if not name or not hit.external_id:
        return None
    if _NOT_A_VENUE.search(name):
        return None

    # 用平台类目 + 名称判断，而不是拿我们请求的关键词硬套：
    # 否则“北京路文化旅游区”只要是用“公园”搜出来的，就会被当成公园。
    category = normalize_category(hit.category, name)
    if category == "其他":
        return None

    venue = Venue(
        id=f"{source_id}-{hit.external_id}",
        name=name,
        city=CITY,
        category=category,
        geo=hit.point,
        source_id=source_id,
        external_id=hit.external_id,
        address=hit.address,
        district=hit.district,
        tel=hit.tel,
        source_url=None,
        is_free=None,
        tags=(category, "场地"),
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )
    return VenueRecord(venue=venue)


def load_seed_venues(
    path: Path | str | None = None,
    *,
    now: datetime | None = None,
    source_id: str = SEED_SOURCE_ID,
) -> list[VenueRecord]:
    """读离线场地 CSV。列不全会直接报错，避免半份数据悄悄入库。"""
    csv_path = Path(path) if path is not None else SEED_CSV_PATH
    seen_at = now or datetime.now(timezone.utc)

    required = {"venue_id", "name", "category", "lat", "lng"}
    records: list[VenueRecord] = []
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"场地 CSV 缺少列：{', '.join(sorted(missing))}")

        for line_no, row in enumerate(reader, start=2):
            try:
                records.append(_row_to_record(row, seen_at, source_id))
            except ValueError as exc:
                raise ValueError(f"{csv_path.name} 第 {line_no} 行解析失败：{exc}") from exc

    return records


def _row_to_record(
    row: dict[str, str], seen_at: datetime, source_id: str
) -> VenueRecord:
    venue_id = _require(row.get("venue_id"), "venue_id")
    name = _require(row.get("name"), "name")
    category = _require(row.get("category"), "category")
    try:
        point = GeoPoint(float(_require(row.get("lat"), "lat")), float(_require(row.get("lng"), "lng")))
    except ValueError as exc:
        raise ValueError(f"坐标格式不对：{row.get('lat')!r}, {row.get('lng')!r}") from exc

    tags = tuple(
        tag.strip() for tag in (row.get("tags") or "").split("|") if tag.strip()
    )

    venue = Venue(
        id=f"{source_id}-{venue_id}",
        name=name,
        city=row.get("city", "").strip() or CITY,
        category=category,
        geo=point,
        source_id=source_id,
        external_id=venue_id,
        address=_optional(row.get("address")),
        district=_optional(row.get("district")),
        tel=_optional(row.get("tel")),
        source_url=_optional(row.get("source_url")),
        is_free=_parse_is_free(row.get("is_free")),
        tags=tags or (category,),
        first_seen_at=seen_at,
        last_seen_at=seen_at,
    )
    return VenueRecord(venue=venue)


def _require(value: Any, field: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{field} 不能为空")
    return text


def _optional(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_is_free(value: Any) -> bool | None:
    text = (value or "").strip().lower()
    if not text:
        return None
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n"}:
        return False
    raise ValueError(f"is_free 不是布尔值：{value!r}")
