"""场地领域模型：公园、动物园、电影院、博物馆这类“随时可去”的地方。

和 Event 的区别：
- Event 有开始时间，场地没有——它是一年四季都在的；
- 场地只关心“在哪、是什么、怎么去”，所以没有价格区间、没有状态机；
- 场地是否免费往往不确定（公园免费、动物园收费），所以 is_free 是三态：
  True 免费、False 收费、None 未知。宁可显示“未知”，也不假装免费。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse

from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint

# 我们对外承诺支持的场地类型。顺序也是页面上的展示顺序。
VENUE_CATEGORIES: tuple[str, ...] = (
    "美食",
    "咖啡",
    "公园",
    "绿道",
    "景点",
    "商场",
    "市场",
    "动物园",
    "植物园",
    "水族馆",
    "游乐场",
    "电影院",
    "博物馆",
    "美术馆",
    "展览馆",
    "剧院",
    "体育场馆",
    "图书馆",
    "书店",
    "其他",
)

# 腾讯返回的 category 形如「旅游景点:公园」「娱乐休闲:电影院」，
# 不同 POI 的写法不统一，所以用关键词匹配而不是精确比较。
# 顺序有讲究：更具体的品类放前面，避免“景点”把公园/动物园都吃掉。
_CATEGORY_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("美食", ("美食", "餐厅", "餐饮", "小吃", "火锅", "烧烤", "面馆", "粤菜", "茶餐厅")),
    ("咖啡", ("咖啡", "茶馆", "奶茶")),
    ("绿道", ("绿道", "步道", "滨江", "江边", "湖畔", "骑行")),
    ("动物园", ("动物园", "野生动物园")),
    ("植物园", ("植物园", "花卉园", "药用植物园")),
    ("水族馆", ("水族馆", "海洋馆", "极地馆")),
    ("游乐场", ("游乐场", "游乐园", "主题乐园", "水上乐园")),
    ("电影院", ("电影院", "影城", "影院", "剧场影院")),
    ("博物馆", ("博物馆", "博物院", "纪念馆", "科技馆")),
    ("美术馆", ("美术馆", "艺术馆", "画廊")),
    ("展览馆", ("展览馆", "会展中心", "博览")),
    ("剧院", ("剧院", "音乐厅", "大剧院", "戏院")),
    ("体育场馆", ("体育场", "体育馆", "游泳馆", "球场")),
    ("图书馆", ("图书馆", "书房", "阅读空间")),
    ("书店", ("书店", "书城", "书局")),
    ("商场", ("商场", "购物中心", "百货")),
    ("市场", ("市场", "菜市场", "集市")),
    ("景点", ("风景名胜", "景区", "旅游区", "名胜")),
    ("公园", ("公园", "绿地", "风景区")),
)


def normalize_category(*texts: str | None) -> str:
    """把 POI 的类目/名称归一到 VENUE_CATEGORIES 里的一个。

    调用方按“我们请求的关键词 → 平台给的类目 → 场地名称”的顺序传，
    先命中先返回，因此请求关键词的优先级最高。
    """
    combined = " ".join(text for text in texts if text)
    if not combined:
        return "其他"
    for category, keywords in _CATEGORY_ALIASES:
        if any(keyword in combined for keyword in keywords):
            return category
    return "其他"


def _require_text(value: str, field: str) -> None:
    if not value or value != value.strip():
        raise DomainValidationError(field, "不能为空，且不能有首尾空格")


@dataclass(frozen=True, kw_only=True)
class Venue:
    """一个可以去的地方。坐标统一 WGS-84。"""

    id: str
    name: str
    city: str
    category: str
    geo: GeoPoint
    source_id: str
    external_id: str | None = None
    address: str | None = None
    district: str | None = None
    tel: str | None = None
    source_url: str | None = None
    is_free: bool | None = None
    tags: tuple[str, ...] = ()
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None

    def __post_init__(self) -> None:
        _require_text(self.id, "id")
        _require_text(self.name, "name")
        _require_text(self.city, "city")
        _require_text(self.category, "category")
        _require_text(self.source_id, "source_id")

        if not isinstance(self.geo, GeoPoint):
            raise DomainValidationError("geo", "必须是 GeoPoint")

        for field_name in ("external_id", "address", "district", "tel"):
            value = getattr(self, field_name)
            if value is not None:
                _require_text(value, field_name)

        if self.source_url is not None:
            parsed = urlparse(self.source_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise DomainValidationError("source_url", "必须是 http 或 https 链接")

        if self.is_free is not None and not isinstance(self.is_free, bool):
            raise DomainValidationError("is_free", "必须是 True/False/None")

        seen: set[str] = set()
        for tag in self.tags:
            _require_text(tag, "tags")
            if tag in seen:
                raise DomainValidationError("tags", f"重复：{tag}")
            seen.add(tag)

        for field_name in ("first_seen_at", "last_seen_at"):
            value = getattr(self, field_name)
            if value is not None and (
                value.tzinfo is None or value.utcoffset() is None
            ):
                raise DomainValidationError(field_name, "必须带时区")
