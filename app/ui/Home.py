"""AroundMe 首页：搜索附近活动。

页面只做三件事：收集条件、调用 API、渲染结果。
所有业务逻辑都在 API 后面，页面不直接读数据库。
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from app.config import Settings, get_settings
from app.ui.api_client import ApiError, fetch_health, fetch_tags, search_events

RESULT_KEY = "search_result"
ERROR_KEY = "search_error"
TAG_KEY = "tag_options"

TRUST_STYLES = {
    "A": ("green", "可信"),
    "B": ("blue", "较可信"),
    "C": ("orange", "待核实"),
    "D": ("red", "存疑"),
}


def main() -> None:
    st.set_page_config(page_title="AroundMe", page_icon="📍", layout="wide")

    settings = get_settings()
    city = settings.city

    st.title("AroundMe")
    st.caption(f"{city.name} · 兴趣活动发现 Agent")

    _render_status(settings)
    tag_options = _load_tag_options(settings)
    _render_sidebar(settings, tag_options)

    error = st.session_state.get(ERROR_KEY)
    response = st.session_state.get(RESULT_KEY)

    if error:
        st.error(error)
    elif response is not None:
        _render_results(response, city.timezone)
    else:
        st.info("在左侧选好兴趣和范围，然后点“搜索”。")


def _render_status(settings: Settings) -> None:
    with st.sidebar:
        try:
            health = fetch_health(settings.api_base_url)
        except ApiError as exc:
            st.error(f"API 连接失败：{exc}")
            st.caption("先在另一个终端运行：uvicorn app.main:app --reload")
            return

        if health.get("status") == "ok":
            st.caption(f"API 正常 · 共 {health.get('event_count', 0)} 条活动")
        else:
            st.warning(f"API 降级：{health.get('detail') or health.get('database')}")


def _load_tag_options(settings: Settings) -> list[str]:
    """标签只在第一次加载时请求一次，之后从 session_state 取。"""
    if TAG_KEY in st.session_state:
        return st.session_state[TAG_KEY]

    try:
        payload = fetch_tags(settings.api_base_url)
    except ApiError:
        return []

    tags = [item["tag"] for item in payload.get("items", [])]
    st.session_state[TAG_KEY] = tags
    return tags


def _render_sidebar(settings: Settings, tag_options: list[str]) -> None:
    city = settings.city

    with st.sidebar:
        st.divider()

        # 用 form 把多个输入合并成一次提交，避免每改一个滑块就发一次请求。
        with st.form("search_form"):
            st.subheader("搜索条件")
            interests = st.multiselect("兴趣", options=tag_options, default=[])
            radius = st.slider(
                "半径（公里）",
                min_value=1.0,
                max_value=30.0,
                value=float(city.default_radius_km),
                step=0.5,
            )
            budget = st.number_input(
                "预算上限（元，0 = 不限）", min_value=0, value=0, step=10
            )
            days = st.number_input(
                "未来几天内（0 = 不限）", min_value=0, max_value=365, value=0, step=1
            )
            with st.expander("中心点"):
                lat = st.number_input(
                    "纬度", value=city.center_lat, format="%.4f", step=0.001
                )
                lng = st.number_input(
                    "经度", value=city.center_lng, format="%.4f", step=0.001
                )
            submitted = st.form_submit_button("搜索", type="primary")

    if submitted:
        _run_search(settings, interests, radius, budget, days, lat, lng)


def _run_search(
    settings: Settings,
    interests: list[str],
    radius: float,
    budget: int,
    days: int,
    lat: float,
    lng: float,
) -> None:
    try:
        response = search_events(
            settings.api_base_url,
            lat=lat,
            lng=lng,
            radius_km=radius,
            interests=interests,
            budget_max_yuan=budget if budget > 0 else None,
            days=days if days > 0 else None,
        )
    except ApiError as exc:
        st.session_state[RESULT_KEY] = None
        st.session_state[ERROR_KEY] = str(exc)
        return

    st.session_state[RESULT_KEY] = response
    st.session_state[ERROR_KEY] = None


def _render_results(response: dict, timezone_name: str) -> None:
    stats = response.get("stats", {})
    items = response.get("items", [])

    st.subheader(f"找到 {response.get('count', 0)} 个活动")
    st.caption(
        f"候选 {stats.get('candidates', 0)} 条 · "
        f"排除：超距离 {stats.get('excluded_distance', 0)}、"
        f"超预算 {stats.get('excluded_price', 0)}、"
        f"时间不符 {stats.get('excluded_time', 0)}、"
        f"状态无效 {stats.get('excluded_status', 0)}"
    )

    if not items:
        st.info("没有符合条件的活动。试试放大半径、提高预算，或少选几个兴趣。")
        return

    for index, item in enumerate(items, start=1):
        _render_item(index, item, timezone_name)


def _render_item(index: int, item: dict, timezone_name: str) -> None:
    with st.container(border=True):
        st.markdown(f"#### {index}. {item['title']}")

        meta = " · ".join(
            (
                _format_time(item["start_at"], timezone_name),
                f"{item['distance_km']:.1f} 公里",
                _format_price(item),
            )
        )
        st.caption(meta)

        trust = item.get("trust")
        if trust:
            color, label = TRUST_STYLES.get(trust["level"], ("gray", "未知"))
            st.markdown(
                f":{color}[可信度 {trust['level']} · {label}]　{trust['score']} 分"
            )

        if item.get("matched_tags"):
            st.caption("匹配兴趣：" + "、".join(item["matched_tags"]))

        place = " · ".join(
            part for part in (item.get("venue_name"), item.get("district")) if part
        )
        if place:
            st.caption(f"地点：{place}")

        with st.expander("详情与来源"):
            st.write(item.get("summary") or "（暂无简介）")

            if item.get("tags"):
                st.caption("标签：" + "、".join(item["tags"]))

            if trust and trust.get("reasons"):
                st.markdown("**可信度依据**")
                for reason in trust["reasons"]:
                    st.markdown(f"- {reason}")

            sources = [
                source
                for source in item.get("sources", [])
                if source.get("source_url")
            ]
            if sources:
                st.markdown("**来源**")
                for source in sources:
                    st.markdown(
                        f"- [{source['source_id']}]({source['source_url']})"
                    )

            st.caption(f"活动 id：{item['id']}")


def _format_time(value: str, timezone_name: str) -> str:
    moment = datetime.fromisoformat(value)
    return moment.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d %H:%M")


def _format_price(item: dict) -> str:
    if item.get("is_free"):
        return "免费"

    low = item["price_min_cents"] / 100
    high = item.get("price_max_cents")
    if high is None:
        return f"¥{low:g} 起"
    if high == item["price_min_cents"]:
        return f"¥{low:g}"
    return f"¥{low:g}-{high / 100:g}"
