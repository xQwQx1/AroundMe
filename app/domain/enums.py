"""领域枚举。

用 str 和 Enum 混搭：序列化成 JSON 时直接是字符串，方便存库和传输。
"""

from __future__ import annotations

from enum import Enum


class EventStatus(str, Enum):
    """活动状态。"""

    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class TrustLevel(str, Enum):
    """可信度等级。分数到等级的映射见 app.domain.trust。"""

    A = "A"
    B = "B"
    C = "C"
    D = "D"


class SourceKind(str, Enum):
    """数据源类型。"""

    SEED = "seed"
    MANUAL = "manual"
    API = "api"
    RSS = "rss"
    HTML = "html"


class BudgetLevel(str, Enum):
    """用户预算档位，用于冷启动时给推荐排序一个先验。"""

    FREE = "free"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ParseStatus(str, Enum):
    """原始记录的解析状态。"""

    PENDING = "pending"
    PARSED = "parsed"
    FAILED = "failed"
