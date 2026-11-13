"""规则解析：不调用 LLM 时的兜底。

规则永远比 LLM 笨，但它有三个优点：快、免费、结果确定。
所以即使以后全程用 LLM，这一层也要保留——LLM 挂了服务还能用。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.llm.schema import ParsedQuery

# 同义词 → 标签。只有目标标签真实存在时才生效。
SYNONYMS: dict[str, str] = {
    "音乐会": "音乐",
    "听歌": "音乐",
    "看展": "展览",
    "看戏": "戏剧",
    "夜跑": "跑步",
    "爬山": "徒步",
    "遛狗": "宠物",
    "带娃": "亲子",
    "看书": "读书",
    "拍照": "摄影",
    "喝咖啡": "咖啡",
}

# 这些标签是筛选条件或时间词，不该被当成兴趣。
FILTER_TAGS = {"免费", "周末"}

# 顺序很重要：先匹配更具体的说法。
DAY_RULES: tuple[tuple[str, int], ...] = (
    ("今天", 1),
    ("今日", 1),
    ("明天", 2),
    ("明日", 2),
    ("后天", 3),
    ("周末", 7),
    ("这周", 7),
    ("本周", 7),
    ("下周", 14),
    ("一个月", 30),
)

BUDGET_PATTERNS: tuple[str, ...] = (
    r"预算\s*(\d+(?:\.\d+)?)",
    r"不超过\s*(\d+(?:\.\d+)?)",
    r"(\d+(?:\.\d+)?)\s*元",
    r"(\d+(?:\.\d+)?)\s*块",
)

RADIUS_PATTERN = r"(\d+(?:\.\d+)?)\s*(?:公里|千米|km|KM|Km)"

FREE_WORDS = ("免费", "不要钱", "白嫖")
NEARBY_WORDS = ("附近", "周边", "旁边")


def parse_with_rules(text: str, *, tags: Sequence[str] = ()) -> ParsedQuery:
    return ParsedQuery(
        interests=_interests(text, tags),
        radius_km=_radius(text),
        budget_max_yuan=_budget(text),
        days=_days(text),
    )


def _interests(text: str, tags: Sequence[str]) -> list[str]:
    vocabulary = [tag for tag in tags if tag not in FILTER_TAGS]
    positions: dict[str, int] = {}

    for tag in vocabulary:
        index = text.find(tag)
        if index >= 0:
            positions[tag] = min(positions.get(tag, index), index)

    for word, tag in SYNONYMS.items():
        if tag not in vocabulary:
            continue
        index = text.find(word)
        if index >= 0:
            positions[tag] = min(positions.get(tag, index), index)

    # 按在句子里出现的先后排序，结果更稳定也更好解释。
    ordered = sorted(positions.items(), key=lambda item: (item[1], item[0]))
    return [tag for tag, _ in ordered][:5]


def _days(text: str) -> int | None:
    match = re.search(r"(\d+)\s*天", text)
    if match:
        value = int(match.group(1))
        return value if 1 <= value <= 365 else None

    for word, days in DAY_RULES:
        if word in text:
            return days
    return None


def _budget(text: str) -> float | None:
    if any(word in text for word in FREE_WORDS):
        return 0.0

    for pattern in BUDGET_PATTERNS:
        match = re.search(pattern, text)
        if match:
            value = float(match.group(1))
            return value if value >= 0 else None
    return None


def _radius(text: str) -> float | None:
    match = re.search(RADIUS_PATTERN, text)
    if match:
        value = float(match.group(1))
        if 0.5 <= value <= 50:
            return value

    if any(word in text for word in NEARBY_WORDS):
        return 3.0
    return None
