"""AroundMe 首页：一句话搜索 + 条件搜索 + 粘贴抽取。

页面只做三件事：收集输入、调用 API、渲染结果。
所有业务逻辑都在 API 后面，页面不直接读数据库。
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from app.config import Settings, get_settings
from app.ui.api_client import (
    ApiError,
    extract_event,
    fetch_health,
    fetch_profile,
    fetch_sources,
    fetch_tags,
    parse_query,
    post_feedback,
    run_agent,
    search_events,
)

PROFILE_ID = "demo-user"

RESULT_KEY = "search_result"
ERROR_KEY = "search_error"
TAG_KEY = "tag_options"
PARSE_KEY = "parse_result"
EXTRACT_KEY = "extract_result"
INTEREST_KEY = "search_interests"
AGENT_KEY = "agent_result"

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

    _render_sentence_search(settings)
    _render_parse_summary()

    error = st.session_state.get(ERROR_KEY)
    response = st.session_state.get(RESULT_KEY)
    agent_result = st.session_state.get(AGENT_KEY)

    if error:
        st.error(error)
    elif agent_result is not None:
        _render_agent(agent_result, city.timezone)
    elif response is not None:
        _render_results(
            response,
            city.timezone,
            has_interests=bool(st.session_state.get(INTEREST_KEY)),
        )
    else:
        st.info("用一句话描述，或在左侧选条件，然后点搜索。")

    # 画像放在结果之后渲染：用户点“收藏/隐藏”后，同一轮就能看到权重变化。
    _render_profile_sidebar(settings)

    _render_paste(settings, city.timezone)
    _render_sources(settings)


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


def _render_sentence_search(settings: Settings) -> None:
    with st.form("sentence_form"):
        sentence = st.text_input(
            "一句话描述你想要的活动",
            placeholder="例：这周末想听点爵士，预算 200 以内，别太远",
        )
        use_agent = st.checkbox(
            "Agent 模式：让模型自己决定是否调整条件（需要 LLM）",
            value=False,
        )
        submitted = st.form_submit_button("智能搜索", type="primary")

    if not submitted:
        return

    if not sentence.strip():
        st.warning("先写一句话，再点智能搜索。")
        return

    _run_text_search(settings, sentence.strip(), use_agent=use_agent)


def _render_profile_sidebar(settings: Settings) -> None:
    with st.sidebar:
        st.divider()
        st.subheader("我的画像")
        try:
            profile = fetch_profile(settings.api_base_url, PROFILE_ID)
        except ApiError as exc:
            st.caption(f"读取画像失败：{exc}")
            return

        interests = profile.get("interests", {})
        if not interests:
            st.caption("还没有反馈。点结果里的“收藏/隐藏”，画像会慢慢长出来。")
            return

        top = sorted(interests.items(), key=lambda item: (-item[1], item[0]))[:5]
        for tag, weight in top:
            st.progress(min(1.0, float(weight)), text=f"{tag} {weight:.2f}")


def _send_feedback(event_id: str, action: str) -> None:
    try:
        post_feedback(
            get_settings().api_base_url,
            profile_id=PROFILE_ID,
            event_id=event_id,
            action=action,
        )
    except ApiError as exc:
        st.error(f"反馈失败：{exc}")
        return

    st.toast("已记录，下次搜索会参考你的偏好")


def _run_text_search(settings: Settings, text: str, *, use_agent: bool) -> None:
    """先解析，再用解析出的条件搜索。

    两步分开的好处：解析结果可以展示给用户核对，
    也能在解析失败时退回默认条件，而不是整个搜索失败。
    """
    if use_agent:
        _run_agent_search(settings, text)
        return

    try:
        parsed = parse_query(settings.api_base_url, text)
        query = parsed.get("query", {})
        response = search_events(
            settings.api_base_url,
            lat=query.get("lat"),
            lng=query.get("lng"),
            radius_km=query.get("radius_km") or settings.city.default_radius_km,
            interests=query.get("interests") or [],
            budget_max_yuan=query.get("budget_max_yuan"),
            days=query.get("days"),
            profile_id=PROFILE_ID,
        )
    except ApiError as exc:
        st.session_state[RESULT_KEY] = None
        st.session_state[PARSE_KEY] = None
        st.session_state[AGENT_KEY] = None
        st.session_state[ERROR_KEY] = str(exc)
        return

    st.session_state[RESULT_KEY] = response
    st.session_state[PARSE_KEY] = parsed
    st.session_state[INTEREST_KEY] = query.get("interests") or []
    st.session_state[AGENT_KEY] = None
    st.session_state[ERROR_KEY] = None


def _run_agent_search(settings: Settings, text: str) -> None:
    try:
        result = run_agent(settings.api_base_url, text)
    except ApiError as exc:
        st.session_state[AGENT_KEY] = None
        st.session_state[RESULT_KEY] = None
        st.session_state[PARSE_KEY] = None
        st.session_state[ERROR_KEY] = str(exc)
        return

    st.session_state[AGENT_KEY] = result
    st.session_state[RESULT_KEY] = None
    st.session_state[PARSE_KEY] = None
    st.session_state[ERROR_KEY] = None


def _render_parse_summary() -> None:
    parsed = st.session_state.get(PARSE_KEY)
    if not parsed:
        return

    query = parsed.get("query", {})
    with st.expander("我理解到的条件", expanded=True):
        source = "LLM" if parsed.get("source") == "llm" else "规则"
        st.caption(f"解析方式：{source}")

        parts = []
        if query.get("interests"):
            parts.append("兴趣：" + "、".join(query["interests"]))
        if query.get("budget_max_yuan") is not None:
            parts.append(f"预算：¥{query['budget_max_yuan']:g}")
        if query.get("days"):
            parts.append(f"未来 {query['days']} 天")
        if query.get("radius_km"):
            parts.append(f"半径 {query['radius_km']:g} 公里")

        st.write("　".join(parts) if parts else "没有解析出具体条件，按默认条件搜索。")

        for warning in parsed.get("warnings", []):
            st.warning(warning)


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
        _run_form_search(settings, interests, radius, budget, days, lat, lng)


def _run_form_search(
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
            profile_id=PROFILE_ID,
        )
    except ApiError as exc:
        st.session_state[RESULT_KEY] = None
        st.session_state[PARSE_KEY] = None
        st.session_state[ERROR_KEY] = str(exc)
        return

    st.session_state[RESULT_KEY] = response
    st.session_state[PARSE_KEY] = None
    st.session_state[INTEREST_KEY] = interests
    st.session_state[AGENT_KEY] = None
    st.session_state[ERROR_KEY] = None


def _render_agent(result: dict, timezone_name: str) -> None:
    mode = result.get("mode")
    label = "Agent" if mode == "agent" else "降级（规则管道）"

    st.subheader("Agent 结果")
    st.caption(
        f"模式：{label} · 步数 {result.get('steps', 0)} · "
        f"tokens {result.get('tokens', 0)}"
    )

    if result.get("stopped_reason"):
        st.caption(f"停止原因：{result['stopped_reason']}")

    st.markdown(result.get("answer", ""))

    trace = result.get("trace", [])
    if trace:
        with st.expander(f"执行过程（{len(trace)} 次工具调用）"):
            for entry in trace:
                st.markdown(
                    f"- 第 {entry['step']} 步 `{entry['tool']}` · "
                    f"{entry['status']} · {entry['latency_ms']} ms"
                )
            st.json(trace)

    items = result.get("items", [])
    if items:
        st.divider()
        for index, item in enumerate(items, start=1):
            _render_item(index, item, timezone_name)


def _render_results(
    response: dict, timezone_name: str, *, has_interests: bool = False
) -> None:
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

    # 用户点名了兴趣，但范围内一个都没命中：说清楚原因，而不是装作没事。
    if has_interests and not any(item.get("matched_tags") for item in items):
        st.info(
            "当前范围里没有命中兴趣的活动，下面按距离和可信度排序。"
            "可以放大半径再看看。"
        )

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

        reasons = item.get("reasons") or []
        if reasons:
            st.caption("推荐理由：" + "；".join(reasons))

        actions = st.columns([1, 1, 5])
        if actions[0].button("收藏", key=f"save-{item['id']}"):
            _send_feedback(item["id"], "save")
        if actions[1].button("隐藏", key=f"hide-{item['id']}"):
            _send_feedback(item["id"], "hide")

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


def _render_paste(settings: Settings, timezone_name: str) -> None:
    with st.expander("粘贴一条活动，自动抽取字段"):
        text = st.text_area(
            "活动介绍",
            height=160,
            placeholder="把活动海报文案、公众号段落或报名页内容粘贴到这里",
        )
        if st.button("抽取"):
            if not text.strip():
                st.warning("先粘贴一段文本。")
            else:
                try:
                    st.session_state[EXTRACT_KEY] = extract_event(
                        settings.api_base_url, text.strip()
                    )
                except ApiError as exc:
                    st.error(str(exc))

        result = st.session_state.get(EXTRACT_KEY)
        if result:
            _render_extracted(result, timezone_name)


def _render_extracted(result: dict, timezone_name: str) -> None:
    event = result.get("event", {})

    st.markdown(f"**{event.get('title', '未命名')}**")
    st.caption(f"开始：{_format_time(event['start_at'], timezone_name)}")

    place = " · ".join(
        part for part in (event.get("venue_name"), event.get("address")) if part
    )
    if place:
        st.caption(f"地点：{place}")

    st.caption(
        f"价格：{_format_price(event)}　"
        f"抽取置信度：{event.get('confidence', 0):.2f}"
    )

    if event.get("tags"):
        st.caption("标签：" + "、".join(event["tags"]))

    for warning in result.get("warnings", []):
        st.warning(warning)


def _render_sources(settings: Settings) -> None:
    with st.expander("数据源健康"):
        try:
            payload = fetch_sources(settings.api_base_url)
        except ApiError as exc:
            st.warning(f"读取数据源失败：{exc}")
            return

        labels = {"ok": "正常", "degraded": "有失败", "open": "熔断"}
        rows = [
            {
                "数据源": item["id"],
                "名称": item["name"],
                "类型": item["kind"],
                "活动数": item["event_count"],
                "状态": labels.get(item["status"], item["status"]),
                "连续失败": item["consecutive_failures"],
            }
            for item in payload.get("items", [])
        ]
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")
        else:
            st.caption("还没有数据源记录，先运行 python -m app.cli ingest")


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
