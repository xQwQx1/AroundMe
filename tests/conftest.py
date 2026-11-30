"""测试全局隔离。

开发者本地有 `.env`（真实密钥）时，`get_settings()` 仍会读它，
这会让“没有配置 key 时应降级”的用例变成真实网络调用。
这里用环境变量把密钥置空、开关关掉：环境变量优先级高于 `.env`。
需要特定配置的用例可以在测试里用 monkeypatch 再覆盖。
"""

from __future__ import annotations

import pytest

from app.config import get_settings


@pytest.fixture(autouse=True)
def _neutralize_local_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AROUNDME_LLM_API_KEY", "")
    monkeypatch.setenv("AROUNDME_TENCENT_MAP_KEY", "")
    monkeypatch.setenv("AROUNDME_ENABLE_LLM", "false")
    monkeypatch.setenv("AROUNDME_ENABLE_AGENT", "false")
    # 测试环境：服务启动时不做过期清理，测试数据的时间才有确定性。
    monkeypatch.setenv("AROUNDME_ENV", "test")
    # 测试仍然需要合成种子数据来验证 ingest / eval / CLI 链路。
    monkeypatch.setenv("AROUNDME_ENABLE_DEMO_SOURCES", "true")
    # 测试不访问外网：ingest 只跑本地源。
    monkeypatch.setenv("AROUNDME_ENABLE_LIVE_SOURCES", "false")
    get_settings.cache_clear()

    yield

    get_settings.cache_clear()
