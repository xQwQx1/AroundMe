"""用户画像：反馈如何改变兴趣权重。

用指数移动平均（EMA）：

    新权重 = (1 - α) × 旧权重 + α × 信号

- α = 0.2：一次反馈只挪动 20%，避免一次误点就改变画像；
- 收藏/去过 = +1，点击 = +0.3，隐藏 = -1；
- 权重夹在 0 到 1 之间。

为什么不用“加一减一”的计数？因为计数没有上限，老用户的一个标签会永远霸榜；
EMA 会遗忘，最近的行为影响更大。
"""

from __future__ import annotations

from dataclasses import replace

from app.domain.errors import DomainValidationError
from app.domain.models import Event, UserProfile

FEEDBACK_SIGNALS: dict[str, float] = {
    "save": 1.0,
    "visit": 1.0,
    "click": 0.3,
    "hide": -1.0,
}

DEFAULT_ALPHA = 0.2


def apply_feedback(
    profile: UserProfile,
    event: Event,
    action: str,
    *,
    alpha: float = DEFAULT_ALPHA,
) -> UserProfile:
    """根据一次反馈更新画像的兴趣权重。"""
    if action not in FEEDBACK_SIGNALS:
        raise DomainValidationError("action", f"未知反馈类型：{action}")
    if not 0 < alpha <= 1:
        raise DomainValidationError("alpha", "必须在 0 到 1 之间")

    signal = FEEDBACK_SIGNALS[action]
    weights = dict(profile.interests)

    for tag in event.tags:
        current = weights.get(tag, 0.0)
        updated = (1 - alpha) * current + alpha * signal
        updated = max(0.0, min(1.0, updated))
        if updated <= 0:
            weights.pop(tag, None)
        else:
            weights[tag] = updated

    return replace(profile, interests=tuple(sorted(weights.items())))


def top_interests(profile: UserProfile, limit: int = 5) -> dict[str, float]:
    """按权重取前几个兴趣，用于展示和搜索默认值。"""
    ordered = sorted(profile.interests, key=lambda item: (-item[1], item[0]))
    return dict(ordered[:limit])
