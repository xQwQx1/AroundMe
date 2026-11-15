"""从全局配置构造 LLM 客户端配置。

放在这里而不是 config.py，是为了让 config 保持“不依赖任何模块”的定位。
"""

from __future__ import annotations

from app.config import Settings
from app.llm.client import ChatConfig


def chat_config_from_settings(settings: Settings) -> ChatConfig | None:
    """没开开关或没填密钥时返回 None，调用方据此降级。"""
    if not settings.enable_llm or not settings.llm_api_key:
        return None
    return ChatConfig(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        timeout=settings.llm_timeout_seconds,
    )
