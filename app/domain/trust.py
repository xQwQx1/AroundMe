"""可信度：分数到等级的映射，以及评估结果对象。"""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.enums import TrustLevel
from app.domain.errors import DomainValidationError


def trust_level_from_score(score: int) -> TrustLevel:
    """把 0-100 的分数映射成 A/B/C/D 等级。

    边界取“下包含”：80 分是 A，79 分是 B；60 分是 B，59 分是 C。
    """
    if not 0 <= score <= 100:
        raise DomainValidationError("trust_score", "可信度分数必须在 0 到 100 之间")
    if score >= 80:
        return TrustLevel.A
    if score >= 60:
        return TrustLevel.B
    if score >= 40:
        return TrustLevel.C
    return TrustLevel.D


@dataclass(frozen=True)
class TrustAssessment:
    """一次可信度评估的结果。

    等级不单独存，永远由分数推导，避免分数和等级对不上。
    """

    score: int
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        trust_level_from_score(self.score)
        for reason in self.reasons:
            if not reason.strip():
                raise DomainValidationError("trust_reasons", "理由不能为空")

    @property
    def level(self) -> TrustLevel:
        return trust_level_from_score(self.score)
