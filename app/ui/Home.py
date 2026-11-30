"""AroundMe 首页：地图 + 常驻对话 + 条件搜索 + 数据管理。

页面只做三件事：收集输入、调用 API、渲染结果。
所有业务逻辑都在 API 后面，页面不直接读数据库。
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import streamlit as st

from app.config import Settings, district_center, get_settings
from app.domain.geo import GeoPoint
from app.ui.api_client import (
    ApiError,
    extract_event,
    fetch_chat_history,
    fetch_health,
    fetch_profile,
    fetch_sources,
    fetch_tags,
    post_feedback,
    refresh_venues,
    save_event,
    search_events,
    search_venues,
    stream_chat,
)
from app.ui.location_state import parse_coords, pick_center, pick_map_center
from app.ui.map_view import render_map
from app.ui.theme import apply_theme, render_hero, section

PROFILE_ID = "demo-user"

RESULT_KEY = "search_result"
ERROR_KEY = "search_error"
TAG_KEY = "tag_options"
EXTRACT_KEY = "extract_result"
INTEREST_KEY = "search_interests"
VENUE_KEY = "venue_result"
GEO_KEY = "geo_center"
GEO_LABEL_KEY = "geo_label"
GEO_SOURCE_KEY = "geo_source"
GEO_LAST_KEY = "geo_last_params"
GEO_MANUAL_KEY = "geo_manual_seen"
GEO_DISTRICT_KEY = "geo_district_seen"
CHAT_KEY = "chat_messages"
CHAT_SESSION = "chat_session"
# 会话 id 放在地址栏里：整页刷新（包括浏览器定位跳回来）之后还能接上原来的对话。
SESSION_PARAM = "s"

VENUE_CATEGORY_OPTIONS = [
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
    "电影院",
    "博物馆",
    "美术馆",
    "剧院",
    "游乐场",
    "图书馆",
    "书店",
]

TRUST_STYLES = {
    "A": ("green", "可信"),
    "B": ("blue", "较可信"),
    "C": ("orange", "待核实"),
    "D": ("red", "存疑"),
}


def main() -> None:
    st.set_page_config(page_title="AroundMe", page_icon="📍", layout="wide")
    apply_theme()

    settings = get_settings()
    city = settings.city

    health = _render_status(settings)
    render_hero(
        city.name,
        event_count=int((health or {}).get("event_count", 0)),
        venue_count=int((health or {}).get("venue_count", 0)),
        tavily_on=settings.tavily_api_key is not None,
    )

    tag_options = _load_tag_options(settings)
    location = _render_location_input(settings)
    _render_sidebar(settings, tag_options, location)

    # 地图置顶：先看“我在哪、周围有什么”。
    _render_map_section(settings, location)

    # 地图下面就是对话：提问 → 助手回答 → 结果，一条纵向动线。
    _render_chat(settings, city.timezone, location)
    _render_result_panel(settings, city)

    # 其他功能集中在一处，不跟主流程抢位置。
    _render_functions(settings, city, location)

    # 画像放在最后渲染：用户点“收藏/隐藏”后，同一轮就能看到权重变化。
    _render_profile_sidebar(settings)


def _render_functions(settings: Settings, city, location: str) -> None:
    """条件搜索、附近好去处、数据管理：集中在一个折叠区里。"""
    with st.expander("更多功能（附近好去处 / 数据管理）", expanded=False):
        venue_tab, data_tab = st.tabs(["附近好去处", "数据管理"])
        with venue_tab:
            _render_venues(settings, location)
        with data_tab:
            _render_paste(settings, city.timezone)
            _render_sources(settings)


def _render_result_panel(settings: Settings, city) -> None:
    """条件搜索的结果区（对话结果在聊天气泡里展示）。"""
    error = st.session_state.get(ERROR_KEY)
    response = st.session_state.get(RESULT_KEY)

    if not (error or response):
        return

    section("搜索结果", "来自条件搜索")

    if error:
        st.error(error)
    elif response is not None:
        _render_results(
            response,
            city.timezone,
            has_interests=bool(st.session_state.get(INTEREST_KEY)),
        )


def _render_status(settings: Settings) -> dict | None:
    with st.sidebar:
        try:
            health = fetch_health(settings.api_base_url)
        except ApiError as exc:
            st.error(f"API 连接失败：{exc}")
            st.caption("先在另一个终端运行：uvicorn app.main:app --reload")
            return None

        if health.get("status") == "ok":
            st.caption(
                f"API 正常 · {health.get('event_count', 0)} 条活动 · "
                f"{health.get('venue_count', 0)} 个场地"
            )
        else:
            st.warning(f"API 降级：{health.get('detail') or health.get('database')}")
        return health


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


def _render_location_input(settings: Settings) -> str:
    """地点输入放在表单外，这样表单搜索和对话都能用到。

    优先级：手填地点 > 最后一次改动的定位来源 > 城市中心。

    “最后一次改动”靠对比控件值实现：只有坐标/区域真的变了才覆盖当前中心。
    之前的实现每次重跑都把区域重新应用一遍，于是选过区域之后，
    粘贴坐标或浏览器定位永远被区域盖掉——表现就是“定位一直不变”。
    """
    with st.sidebar:
        st.divider()
        st.subheader("地点")
        text = st.text_input(
            "从哪里出发（可选）",
            placeholder="例如：番禺广场、广州南站",
            key="location_text",
        )
        st.caption("留空则用下面的定位/区域。")

        # 浏览器定位跳回来时，地址栏里带着 ?lat=&lng=&acc=：只接收一次。
        _absorb_browser_location()

        st.markdown(
            f'<a class="am-geo" href="{_locate_href(settings)}">📍 使用我的位置</a>',
            unsafe_allow_html=True,
        )
        st.caption(
            "会打开一个定位页，拿到坐标后自动回到这里（对话会接着之前的）。"
        )

        manual = st.text_input(
            "或粘贴坐标（lat,lng）",
            placeholder="22.9380,113.3840",
            key="geo_text",
        )
        cleaned = manual.strip()
        if cleaned and cleaned != st.session_state.get(GEO_MANUAL_KEY):
            # 只有内容变了才生效：否则每次重跑都把手动坐标盖到区域选择上。
            st.session_state[GEO_MANUAL_KEY] = cleaned
            parsed = _parse_coords(cleaned)
            if parsed is None:
                st.warning("坐标格式应为：22.9380,113.3840（或 22.9380，113.3840）")
            else:
                _set_geo(parsed[0], parsed[1], "手填坐标", source="manual")
                _reset_district_pick()

        district = st.selectbox(
            "或选区域",
            ["自动"] + list(settings.city.districts),
            key="district_pick",
        )
        if district != st.session_state.get(GEO_DISTRICT_KEY):
            st.session_state[GEO_DISTRICT_KEY] = district
            if district == "自动":
                # 切回“自动”就等于放弃区域中心，回到当前定位/城市中心。
                if st.session_state.get(GEO_SOURCE_KEY) == "district":
                    _clear_geo()
            else:
                center = district_center(district)
                if center is not None:
                    _set_geo(center[0], center[1], district, source="district")

        label, lat, lng = _current_center(settings)
        if text.strip():
            st.caption(f"本次按你填的地点「{text.strip()}」出发（优先于区域/定位）。")
        st.caption(f"当前中心：{label}（{lat:.4f}, {lng:.4f}）")

        st.button(
            "清除定位/区域",
            key="clear_geo",
            on_click=_clear_location_callback,
            help="清掉定位和区域，回到城市中心",
        )

    return text.strip() if text else ""


def _query_str(name: str) -> str | None:
    """地址栏参数取出一个字符串；重复参数时取第一个。"""
    value = st.query_params.get(name)
    if isinstance(value, list):
        value = value[0] if value else None
    text = (value or "").strip()
    return text or None


def _absorb_browser_location() -> None:
    """接收 /locate 跳回来时带的坐标，并立刻从地址栏清掉。"""
    lat_param, lng_param = _query_str("lat"), _query_str("lng")
    if not lat_param or not lng_param:
        return

    try:
        incoming = (float(lat_param), float(lng_param))
    except ValueError:
        st.warning("URL 里的定位坐标格式不对，已忽略。")
    else:
        if st.session_state.get(GEO_LAST_KEY) != incoming:
            label = "浏览器定位"
            try:
                accuracy = float(_query_str("acc") or 0)
            except ValueError:
                accuracy = 0.0
            if accuracy > 0:
                label = f"浏览器定位（约 {accuracy:.0f} 米）"
            _set_geo(incoming[0], incoming[1], label, source="browser")
            st.session_state[GEO_LAST_KEY] = incoming
            # 定位比区域更具体：把区域选择复位，避免界面上显示“番禺区”
            # 但实际用的是浏览器坐标，用户没法判断哪个在生效。
            _reset_district_pick()

    _drop_geo_params()


def _drop_geo_params() -> None:
    """只删定位参数，保留会话 id（刷新后靠它恢复对话）。"""
    session_id = _query_str(SESSION_PARAM)
    st.query_params.clear()
    if session_id:
        st.query_params[SESSION_PARAM] = session_id


def _reset_district_pick() -> None:
    """把区域选择复位成“自动”（必须在控件实例化之前调用）。"""
    st.session_state["district_pick"] = "自动"
    st.session_state[GEO_DISTRICT_KEY] = "自动"


def _locate_href(settings: Settings) -> str:
    """定位页链接：取到坐标后跳回当前页面地址，并带上会话 id。"""
    ui = urlsplit(settings.ui_url)
    query = dict(parse_qsl(ui.query))
    session_id = st.session_state.get(CHAT_SESSION)
    if session_id:
        query[SESSION_PARAM] = str(session_id)
    target = urlunsplit(
        (ui.scheme, ui.netloc, ui.path or "/", urlencode(query), ui.fragment)
    )
    return f"{settings.api_base_url.rstrip('/')}/locate?" + urlencode(
        {"return": target}
    )


def _set_geo(
    lat: float, lng: float, label: str, *, source: str = "manual"
) -> None:
    st.session_state[GEO_KEY] = (lat, lng)
    st.session_state[GEO_LABEL_KEY] = label
    st.session_state[GEO_SOURCE_KEY] = source


def _clear_geo() -> None:
    st.session_state.pop(GEO_KEY, None)
    st.session_state.pop(GEO_LABEL_KEY, None)
    st.session_state.pop(GEO_SOURCE_KEY, None)


def _clear_location_callback() -> None:
    """按钮回调：控件已经实例化的状态下也能安全复位。"""
    _clear_geo()
    st.session_state.pop(GEO_LAST_KEY, None)
    st.session_state.pop(GEO_MANUAL_KEY, None)
    st.session_state[GEO_DISTRICT_KEY] = "自动"
    st.session_state["geo_text"] = ""
    st.session_state["district_pick"] = "自动"
    _drop_geo_params()


def _current_center(settings: Settings) -> tuple[str, float, float]:
    """侧边栏显示的“当前中心”：当前定位 > 城市中心（不看旧搜索结果）。"""
    city = settings.city
    return pick_center(
        st.session_state.get(GEO_KEY),
        st.session_state.get(GEO_LABEL_KEY),
        (),
        city_center=(city.center_lat, city.center_lng),
        city_label="城市中心（越秀/天河一带）",
    )


def _explicit_center() -> tuple[str, float, float] | None:
    """用户真的选过/定位过才有中心；没选过就不要让模型假装知道位置。"""
    geo = st.session_state.get(GEO_KEY)
    if not geo:
        return None
    label = st.session_state.get(GEO_LABEL_KEY) or "当前定位"
    return (str(label), float(geo[0]), float(geo[1]))


def _geo_center() -> tuple[float, float] | None:
    return st.session_state.get(GEO_KEY)


def _parse_coords(text: str) -> tuple[float, float] | None:
    return parse_coords(text)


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


def _render_chat(settings: Settings, timezone_name: str, location: str = "") -> None:
    """多轮对话：同一 session 内的消息会带给模型，能追问和改条件。

    每一轮都会把界面上当前定位一起发给 Agent：
    模型因此能直接回答“我在哪”，搜索也以这个点为圆心，不会自己猜坐标。
    """
    section("和助手对话", "先说想做什么，助手会查真实数据再回答")

    web_ready = settings.tavily_api_key is not None
    allow_web = st.checkbox(
        "允许联网搜索（Tavily）",
        value=web_ready,
        disabled=not web_ready,
        help=(
            "打开后，助手可以在本地数据不够时调用 web_search 查公开网页。"
            if web_ready
            else "还没配置 AROUNDME_TAVILY_API_KEY"
        ),
    )

    center = _explicit_center()
    if center is not None:
        label, lat, lng = center
        st.caption(f"当前定位：{label}（{lat:.4f}, {lng:.4f}）　·　助手回答会以这里为中心")
    elif location:
        st.caption(f"出发地点：{location}　·　助手需要坐标时会自己解析这个地点")
    else:
        st.caption(
            "当前没有定位：助手不知道你在哪，只能按城市中心找。"
            "左侧选区域、用「使用我的位置」或粘贴坐标，回答会准很多。"
        )

    messages = _load_chat_messages(settings)

    # 这里一次渲染完，不再 st.rerun()：
    # 先等流结束再重跑，会让同一段回答先“出现”再“重画一遍”，看起来像重复。
    prompt = st.chat_input("问点什么，例如：番禺附近适合散步的地方")
    if prompt:
        messages.append({"role": "user", "content": prompt})

    for message in messages:
        _render_message(message, timezone_name)

    if not prompt:
        return

    with st.chat_message("assistant"):
        reply = _stream_reply(
            settings,
            prompt,
            center=center,
            location=location,
            allow_web=allow_web,
        )
        message = _assistant_message(reply)
        if reply is None or reply.get("error"):
            st.markdown(message["content"])
        _render_message_extras(message, timezone_name)
        messages.append(message)

    if reply and reply.get("session_id"):
        st.session_state[CHAT_SESSION] = reply["session_id"]


def _assistant_message(reply: dict | None) -> dict:
    """把 done 负载（或错误）变成一条可存储的 assistant 消息。"""
    if reply is None:
        return {
            "role": "assistant",
            "content": "这次没有拿到完整结果，可以再问一次。",
        }
    if reply.get("error"):
        return {"role": "assistant", "content": f"出错了：{reply['error']}"}
    return {
        "role": "assistant",
        "content": reply.get("answer", ""),
        "items": reply.get("items", []),
        "places": reply.get("places", []),
        "plan": reply.get("plan", []),
        "replans": reply.get("replans", []),
        "trace": reply.get("trace", []),
    }


def _render_message(message: dict, timezone_name: str) -> None:
    with st.chat_message(message["role"]):
        st.markdown(message.get("content", ""))
        _render_message_extras(message, timezone_name)


def _render_message_extras(message: dict, timezone_name: str) -> None:
    """一条消息的折叠区：活动卡片、去处、计划、重规划、工具轨迹。"""
    items = message.get("items") or []
    if items:
        with st.expander(f"查看 {len(items)} 条活动"):
            for index, item in enumerate(items, start=1):
                _render_item(index, item, timezone_name)
    places = message.get("places") or []
    if places:
        with st.expander(f"查看 {len(places)} 个去处"):
            for place in places:
                _render_venue(place)
    plan = message.get("plan") or []
    if plan:
        with st.expander("执行计划"):
            for line in plan:
                st.markdown(f"- {line}")
    replans = message.get("replans") or []
    if replans:
        with st.expander(f"重规划（{len(replans)} 次）"):
            for item in replans:
                problems = "；".join(item.get("problems") or [])
                st.markdown(
                    f"**第 {item.get('round', 1)} 轮结果不足**：{problems}"
                )
                if item.get("hint"):
                    st.caption(f"评审建议：{item['hint']}")
                for step in item.get("plan") or []:
                    st.markdown(f"- {step}")
    trace = message.get("trace") or []
    if trace:
        with st.expander(f"执行过程（{len(trace)} 次工具调用）"):
            for entry in trace:
                st.markdown(
                    f"- `{entry['tool']}` · {entry['status']} · "
                    f"{entry['latency_ms']} ms · {entry['summary'][:80]}"
                )


def _stream_reply(
    settings: Settings,
    prompt: str,
    *,
    center: tuple[str, float, float] | None,
    location: str,
    allow_web: bool,
) -> dict | None:
    """流式接收：只显示一行“正在做什么”和最终回答。

    过程细节（计划、工具名、重规划理由）不在回答里刷屏，
    它们随 done 一起返回，收在气泡下方的折叠区。
    """
    progress = st.empty()
    placeholder = st.empty()
    text = ""
    final: dict | None = None
    progress.caption("· 正在思考…")

    try:
        for event in stream_chat(
            settings.api_base_url,
            prompt,
            session_id=st.session_state.get(CHAT_SESSION),
            allow_web=allow_web,
            lat=center[1] if center else None,
            lng=center[2] if center else None,
            location_label=center[0] if center else None,
            location_text=location or None,
            profile_id=PROFILE_ID,
        ):
            kind = event.get("event")
            if kind == "delta":
                text += event.get("text", "")
                placeholder.markdown(text)
            elif kind == "tool":
                progress.caption(f"· 正在查数据…（{event.get('tool')}）")
            elif kind == "error":
                progress.empty()
                return {"error": event.get("message") or "Agent 出错"}
            elif kind == "done":
                final = event
    except ApiError as exc:
        progress.empty()
        return {"error": str(exc)}

    progress.empty()
    if final is None:
        return None

    placeholder.markdown(final.get("answer") or text)
    return final


def _load_chat_messages(settings: Settings) -> list[dict]:
    """首次加载时，如果地址栏里有会话 id，就把文本历史接回来。

    浏览器定位是整页跳转，刷新后 Streamlit 会话是新的；没有这一步，
    一按“使用我的位置”之前的对话就全没了。
    """
    if CHAT_KEY in st.session_state:
        return st.session_state[CHAT_KEY]

    session_id = _query_str(SESSION_PARAM)
    messages: list[dict] = []
    if session_id:
        try:
            payload = fetch_chat_history(settings.api_base_url, session_id)
        except ApiError:
            payload = {}
        messages = [
            {"role": item["role"], "content": item["content"]}
            for item in payload.get("messages", [])
            if item.get("content")
        ]
        if messages:
            st.session_state[CHAT_SESSION] = session_id

    st.session_state[CHAT_KEY] = messages
    return messages


def _render_sidebar(
    settings: Settings, tag_options: list[str], location: str
) -> None:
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
            sort_label = st.radio(
                "排序",
                ["距离优先", "综合推荐"],
                horizontal=True,
                help="距离优先：先看近的，距离相近时兴趣匹配高的在前；综合推荐：八分量加权得分",
            )
            with st.expander("中心点（没填地点时使用）"):
                lat = st.number_input(
                    "纬度", value=city.center_lat, format="%.4f", step=0.001
                )
                lng = st.number_input(
                    "经度", value=city.center_lng, format="%.4f", step=0.001
                )
            submitted = st.form_submit_button("搜索", type="primary")

    if submitted:
        _run_form_search(
            settings,
            interests,
            radius,
            budget,
            days,
            lat,
            lng,
            location,
            sort="distance" if sort_label == "距离优先" else "relevance",
        )


def _run_form_search(
    settings: Settings,
    interests: list[str],
    radius: float,
    budget: int,
    days: int,
    lat: float,
    lng: float,
    location: str = "",
    sort: str = "distance",
) -> None:
    try:
        geo = _geo_center()
        response = search_events(
            settings.api_base_url,
            # 填了地点就让服务端解析，不再传经纬度。
            location_text=location or None,
            lat=None if location else (geo[0] if geo else lat),
            lng=None if location else (geo[1] if geo else lng),
            radius_km=radius,
            interests=interests,
            budget_max_yuan=budget if budget > 0 else None,
            days=days if days > 0 else None,
            sort=sort,
            profile_id=PROFILE_ID,
        )
    except ApiError as exc:
        st.session_state[RESULT_KEY] = None
        st.session_state[ERROR_KEY] = str(exc)
        return

    st.session_state[RESULT_KEY] = response
    st.session_state[INTEREST_KEY] = interests
    st.session_state[ERROR_KEY] = None


def _render_results(
    response: dict, timezone_name: str, *, has_interests: bool = False
) -> None:
    stats = response.get("stats", {})
    items = response.get("items", [])

    st.subheader(f"找到 {response.get('count', 0)} 个活动")
    if response.get("location_label"):
        st.caption(f"按地点搜索：{response['location_label']}")
    if response.get("center_lat") is not None:
        st.caption(
            f"搜索中心：{response['center_lat']:.4f}, "
            f"{response['center_lng']:.4f}"
        )
    sort_label = "距离优先（近的在前，距离相近时兴趣优先）"
    if response.get("sort") == "relevance":
        sort_label = "综合推荐（八分量加权）"
    st.caption(f"排序：{sort_label}")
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


def _render_venues(settings: Settings, location: str) -> None:
    """附近场地：公园、动物园、电影院这类“随时可去”的地方。"""
    city = settings.city

    st.divider()
    section("附近好去处", "公园 / 绿道 / 美食 / 电影院等")
    st.caption(
        "没有地图 key 时用离线种子数据，配置 key 后可以从地图刷新。"
    )

    with st.form("venue_form"):
        left, middle, right = st.columns([3, 2, 1])
        categories = left.multiselect(
            "类型",
            options=VENUE_CATEGORY_OPTIONS,
            default=["公园", "动物园", "电影院"],
        )
        radius = middle.slider(
            "半径（公里）", min_value=1.0, max_value=20.0, value=5.0, step=0.5
        )
        submitted = right.form_submit_button("查找场地")

    refresh = st.button(
        "从地图刷新附近场地",
        help="按当前地点重新抓取，会消耗腾讯地图额度",
    )

    if submitted or refresh or VENUE_KEY not in st.session_state:
        _fetch_venues(
            settings,
            location,
            categories=categories,
            radius=radius,
            refresh=refresh,
        )

    result = st.session_state.get(VENUE_KEY)
    if not result:
        return

    if result.get("location_label"):
        st.caption(f"按地点搜索：{result['location_label']}")
    if result.get("center_lat") is not None:
        st.caption(
            f"搜索中心：{result['center_lat']:.4f}, "
            f"{result['center_lng']:.4f}"
        )

    items = result.get("items", [])
    if not items:
        st.info("附近没有符合条件的场地。放大半径，或少选几个类型再试。")
        return

    st.caption(f"共 {len(items)} 个场地")
    for item in items:
        _render_venue(item)


def _fetch_venues(
    settings: Settings,
    location: str,
    *,
    categories: list[str],
    radius: float,
    refresh: bool,
) -> None:
    city = settings.city
    geo = _geo_center()
    common = {
        "radius_km": float(radius),
        "categories": categories,
        "limit": 20,
    }
    try:
        if location:
            payload = (
                refresh_venues if refresh else search_venues
            )(settings.api_base_url, location_text=location, **common)
        elif geo:
            payload = (refresh_venues if refresh else search_venues)(
                settings.api_base_url,
                lat=geo[0],
                lng=geo[1],
                **common,
            )
        else:
            # 没填地点就用城市中心，不需要地理编码，也就不会因为没 key 而失败。
            payload = (refresh_venues if refresh else search_venues)(
                settings.api_base_url,
                lat=city.center_lat,
                lng=city.center_lng,
                **common,
            )
    except ApiError as exc:
        st.warning(f"场地查询失败：{exc}")
        return

    if refresh:
        st.success(
            f"已刷新：抓取 {payload.get('fetched', 0)} 个，"
            f"新增 {payload.get('inserted', 0)}，更新 {payload.get('updated', 0)}"
        )

    st.session_state[VENUE_KEY] = payload


def _render_venue(item: dict) -> None:
    with st.container(border=True):
        st.markdown(f"**{item['name']}**　`{item['category']}`")

        meta = [f"{item['distance_km']:.1f} 公里"]
        if item.get("district"):
            meta.append(item["district"])
        if item.get("is_free") is True:
            meta.append("免费")
        elif item.get("is_free") is False:
            meta.append("收费")
        st.caption(" · ".join(meta))

        if item.get("address"):
            st.caption(item["address"])

        links = []
        if item.get("tel"):
            links.append(f"电话 {item['tel']}")
        if item.get("map_url"):
            links.append(f"[打开地图]({item['map_url']})")
        if links:
            st.caption("　".join(links))


def _render_map_section(settings: Settings, location: str = "") -> None:
    """顶部地图：当前中心 + 半径 + 活动/场地。

    即使没有搜索结果也画：否则换了区域或粘了坐标，页面上什么都看不见，
    看起来就像“定位没生效”。地图中心优先级：当前定位 > 上次搜索圆心 > 城市中心。
    """
    city = settings.city
    venue_payload = st.session_state.get(VENUE_KEY) or {}
    payloads = [st.session_state.get(RESULT_KEY)]

    events: list[dict] = []
    for payload in payloads:
        for item in (payload or {}).get("items", []):
            events.append(
                {
                    "name": item.get("title"),
                    "lat": item.get("lat"),
                    "lng": item.get("lng"),
                    "venue_name": item.get("venue_name"),
                    "address": item.get("address"),
                }
            )

    places: list[dict] = list(venue_payload.get("items", []))
    # 对话里查到的活动和去处也要上图，不然“聊出来的结果”在哪儿看不到。
    for message in st.session_state.get(CHAT_KEY, []):
        for item in message.get("items") or []:
            events.append(
                {
                    "name": item.get("title"),
                    "lat": item.get("lat"),
                    "lng": item.get("lng"),
                    "venue_name": item.get("venue_name"),
                    "address": item.get("address"),
                }
            )
        for place in message.get("places") or []:
            places.append(
                {
                    "name": place.get("name"),
                    "lat": place.get("lat"),
                    "lng": place.get("lng"),
                    "address": place.get("address"),
                    "district": place.get("district"),
                    "category": place.get("category"),
                }
            )

    label, center_lat, center_lng = pick_map_center(
        st.session_state.get(GEO_KEY),
        st.session_state.get(GEO_LABEL_KEY),
        (venue_payload, *payloads),
        location_text=location or None,
        city_center=(city.center_lat, city.center_lng),
        city_label="城市中心（越秀/天河一带）",
    )

    section("周边地图", "红点活动 · 绿点去处 · 蓝圈搜索半径")
    st.caption(
        f"中心：{label}　·　左侧换区域或贴坐标，地图会立刻跟过去；"
        "底图默认高德，可用 AROUNDME_MAP_TILES 切成 OSM。"
    )
    render_map(
        GeoPoint(center_lat, center_lng),
        radius_km=city.default_radius_km,
        events=events,
        venues=places,
        tiles=settings.map_tiles,
        center_label=label,
    )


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
            _render_extracted(result, timezone_name, settings)


def _render_extracted(result: dict, timezone_name: str, settings: Settings) -> None:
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

    if st.button("确认并保存到活动库", key="save-extracted", type="primary"):
        _save_extracted(settings, event)


def _save_extracted(settings: Settings, event: dict) -> None:
    """把抽取结果写库。重复活动会合并，不会产生第二条。"""
    fields = (
        "title",
        "start_at",
        "end_at",
        "summary",
        "venue_name",
        "address",
        "city",
        "price_min_cents",
        "price_max_cents",
        "is_free",
        "tags",
        "booking_url",
        "organizer",
    )
    payload = {name: event.get(name) for name in fields if name in event}
    payload["source_url"] = event.get("booking_url")
    payload["location_text"] = event.get("address") or event.get("venue_name")

    try:
        saved = save_event(settings.api_base_url, payload)
    except ApiError as exc:
        st.error(f"保存失败：{exc}")
        return

    if saved.get("merged"):
        st.success(f"已存在同一活动，已合并：{saved['event_id']}")
    else:
        st.success(f"已保存：{saved['event_id']}")

    if saved.get("geocoded"):
        st.caption("已按地址解析坐标，可以参与距离搜索。")
    else:
        st.caption("没有解析到坐标，这条活动只能按条件筛选，不参与距离排序。")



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
    if low == 0 and high in (None, 0):
        # 审批表等来源没有票价：显示“未知”，不要写成 0 元。
        return "价格未知"
    if high is None:
        return f"¥{low:g} 起"
    if high == item["price_min_cents"]:
        return f"¥{low:g}"
    return f"¥{low:g}-{high / 100:g}"
