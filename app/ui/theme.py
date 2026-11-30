"""页面主题：统一的排版、卡片和状态样式。

Streamlit 默认样式偏“工具”，这里用一层 CSS 把它收敛成正式应用的样子：
- 统一的字体、间距和主色（#1f6feb）；
- 顶栏 hero：产品名 + 一句话 + 三个统计；
- 卡片圆角、细边框、轻阴影；
- 侧边栏分区更清楚，按钮更规整。
"""

from __future__ import annotations

import streamlit as st

_CSS = """
<style>
  :root {
    --am-accent: #1f6feb;
    --am-accent-soft: #e8f0fe;
    --am-ink: #111827;
    --am-muted: #6b7280;
    --am-line: #e5e7eb;
    --am-bg: #f6f7f9;
    --am-card: #ffffff;
  }

  html, body, [class*="css"] {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
                 "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  }

  .stApp {
    background: var(--am-bg);
    color: var(--am-ink);
  }

  /* 浏览器是深色模式时，Streamlit 会把正文文字设成浅色；
     我们固定了浅色底，所以这里显式把正文颜色拉回深色，避免“白底白字”。 */
  .stApp p, .stApp li, .stApp label, .stApp h1, .stApp h2,
  .stApp h3, .stApp h4, .stApp h5, .stApp h6,
  .stApp [data-testid="stMarkdownContainer"] {
    color: var(--am-ink);
  }

  header[data-testid="stHeader"] {
    background: transparent;
  }

  #MainMenu, footer { visibility: hidden; }

  .block-container {
    padding-top: 1.4rem;
    padding-bottom: 3rem;
    max-width: 1180px;
  }

  /* ---------- hero ---------- */
  .am-hero {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 24px;
    padding: 22px 26px;
    margin-bottom: 14px;
    border: 1px solid var(--am-line);
    border-radius: 16px;
    background: linear-gradient(135deg, #ffffff 0%, #f3f7ff 100%);
    box-shadow: 0 1px 2px rgba(17, 24, 39, .04);
  }
  .am-eyebrow {
    font-size: 11px;
    letter-spacing: .14em;
    color: var(--am-accent);
    font-weight: 600;
    text-transform: uppercase;
  }
  .am-hero h1 {
    margin: 4px 0 6px 0;
    font-size: 30px;
    letter-spacing: -.02em;
    color: var(--am-ink);
  }
  .am-hero p {
    margin: 0;
    color: var(--am-muted);
    font-size: 14px;
  }
  .am-stats { display: flex; gap: 10px; }
  .am-stat {
    min-width: 92px;
    padding: 10px 14px;
    border-radius: 12px;
    background: #fff;
    border: 1px solid var(--am-line);
    text-align: center;
  }
  .am-stat b {
    display: block;
    font-size: 20px;
    color: var(--am-ink);
    line-height: 1.2;
  }
  .am-stat span { font-size: 11px; color: var(--am-muted); }

  /* ---------- tabs ---------- */
  .stTabs [data-baseweb="tab-list"] {
    gap: 4px;
    border-bottom: 1px solid var(--am-line);
  }
  .stTabs [data-baseweb="tab"] {
    height: 40px;
    padding: 0 14px;
    border-radius: 8px 8px 0 0;
    color: var(--am-muted);
    font-size: 14px;
  }
  .stTabs [aria-selected="true"] {
    color: var(--am-accent);
    background: #fff;
    font-weight: 600;
  }

  /* ---------- cards ---------- */
  div[data-testid="stVerticalBlockBorderWrapper"] {
    background: var(--am-card);
    border: 1px solid var(--am-line) !important;
    border-radius: 14px !important;
    padding: 4px 2px;
    box-shadow: 0 1px 2px rgba(17, 24, 39, .03);
  }

  /* ---------- sidebar ---------- */
  section[data-testid="stSidebar"] {
    background: #fff;
    border-right: 1px solid var(--am-line);
  }
  section[data-testid="stSidebar"] .block-container { padding-top: 1.2rem; }
  section[data-testid="stSidebar"] h3 {
    font-size: 13px;
    letter-spacing: .04em;
    color: var(--am-muted);
    text-transform: uppercase;
  }

  /* ---------- buttons / inputs ---------- */
  .stButton > button, .stFormSubmitButton > button {
    border-radius: 9px;
    border: 1px solid var(--am-line);
    font-weight: 500;
  }
  .stButton > button[kind="primary"],
  .stFormSubmitButton > button[kind="primary"] {
    background: var(--am-accent);
    border-color: var(--am-accent);
  }
  div[data-baseweb="input"] input,
  div[data-baseweb="select"] > div {
    border-radius: 9px !important;
  }

  /* ---------- section heading ---------- */
  .am-section {
    display: flex;
    align-items: baseline;
    gap: 8px;
    margin: 6px 0 2px 0;
  }
  .am-section .am-title {
    font-size: 17px;
    font-weight: 650;
    color: var(--am-ink);
  }
  .am-section .am-hint {
    font-size: 12px;
    color: var(--am-muted);
  }

  .am-badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    background: var(--am-accent-soft);
    color: var(--am-accent);
  }

  /* 侧边栏“使用我的位置”：整页跳转的普通链接，样式做成按钮。 */
  a.am-geo {
    display: block;
    text-align: center;
    padding: 9px 14px;
    margin: 2px 0 6px 0;
    border: 1px solid var(--am-accent);
    border-radius: 9px;
    background: var(--am-accent-soft);
    color: var(--am-accent);
    font-weight: 600;
    font-size: 14px;
    text-decoration: none;
  }
  a.am-geo:hover {
    background: var(--am-accent);
    color: #fff;
    text-decoration: none;
  }
</style>
"""


def apply_theme() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def render_hero(
    city_name: str,
    *,
    event_count: int,
    venue_count: int,
    tavily_on: bool,
) -> None:
    """顶部产品栏：名字、一句话定位、三个关键数字。"""
    search_badge = "联网线索已开启" if tavily_on else "联网线索未配置"
    html = f"""
<div class="am-hero">
  <div>
    <div class="am-eyebrow">{city_name} · LOCAL DISCOVERY</div>
    <h1>AroundMe</h1>
    <p>把附近的活动、演出和好去处，整理成一份能直接去的清单。</p>
  </div>
  <div class="am-stats">
    <div class="am-stat"><b>{event_count}</b><span>条活动</span></div>
    <div class="am-stat"><b>{venue_count}</b><span>个场地</span></div>
    <div class="am-stat"><b>{"✓" if tavily_on else "—"}</b><span>{search_badge}</span></div>
  </div>
</div>
"""
    st.markdown(html, unsafe_allow_html=True)


def section(title: str, hint: str = "") -> None:
    hint_html = f'<span class="am-hint">{hint}</span>' if hint else ""
    st.markdown(
        f'<div class="am-section"><span class="am-title">{title}</span>'
        f"{hint_html}</div>",
        unsafe_allow_html=True,
    )
