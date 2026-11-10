"""AroundMe 首页：显示 API 与数据库状态。"""

from __future__ import annotations

import streamlit as st

from app.config import get_settings
from app.ui.api_client import ApiError, fetch_health


def main() -> None:
    st.set_page_config(page_title="AroundMe", page_icon="📍", layout="centered")

    settings = get_settings()

    st.title("AroundMe")
    st.caption("广州 · 兴趣活动发现 Agent")

    with st.sidebar:
        st.subheader("API 地址")
        st.code(settings.api_base_url, language="text")
        st.button("刷新状态")

    try:
        health = fetch_health(settings.api_base_url)
    except ApiError as exc:
        st.error(f"连接失败：{exc}")
        st.info("请先在另一个终端运行：uvicorn app.main:app --reload")
        st.stop()

    if health.get("status") == "ok":
        st.success(f"API 正常，数据库里有 {health.get('event_count', 0)} 条活动")
    else:
        st.warning(f"API 降级：{health.get('detail') or health.get('database')}")

    col1, col2, col3 = st.columns(3)
    col1.metric("城市", health.get("city", "-"))
    col2.metric("活动数", health.get("event_count", 0))
    col3.metric("数据库", health.get("database", "-"))

    with st.expander("原始响应"):
        st.json(health)
