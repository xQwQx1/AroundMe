"""提示词。

两个原则：
1. 把“输出什么”写死成字段清单，模型不需要猜；
2. 明确说“没提到就不要输出”，否则模型很爱补全。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

QUERY_SYSTEM_PROMPT = """你是“AroundMe”活动搜索助手。把用户的一句话转换成搜索条件，只输出一个 JSON 对象，不要解释。

可用字段：
- interests：字符串数组，只能从下方“可用兴趣标签”里选，最多 5 个
- radius_km：数字，搜索半径（公里），范围 0.5-50
- budget_max_yuan：数字，预算上限（元），0 表示只看免费
- days：整数，只看未来几天内，范围 1-365
- lat、lng：数字，只有用户明确给出坐标时才填

规则：
1. 用户没提到的字段不要输出，不要编造。
2. “免费”“不要钱”对应 budget_max_yuan = 0。
3. “周末”“这周”“本周”对应 days = 7，“明天”对应 days = 2，“今天”对应 days = 1。
4. interests 必须严格使用标签列表里的写法，不要自创同义词。
5. “周末”“免费”这类时间或筛选词不要放进 interests。
6. 只输出一个 JSON 对象。
"""

EVENT_SYSTEM_PROMPT = """你是活动信息抽取助手。从用户粘贴的文本中抽取一场活动，只输出一个 JSON 对象。
字段：
- title：活动名称，字符串，必填
- summary：一句话简介，没有就空字符串
- start_at、end_at：ISO 8601 时间，必须带 +08:00 时区；没有结束时间就填 null
- venue_name、address、city：场馆名、详细地址、城市
- price_min_yuan、price_max_yuan：数字，单位元；免费填 0
- is_free：布尔，是否免费
- tags：字符串数组，2-5 个中文标签
- booking_url、organizer：报名链接、主办方
- confidence：0-1 的数字，表示你对这次抽取的把握

规则：
1. 文本里没有的信息填 null，不要编造。
2. 时间必须能解析，不确定就填 null。
3. 只输出一个 JSON 对象。
4. “本周六”“下周五”“明天”这类相对时间，要用“当前时间”换算成具体日期，
   年份和月份以当前时间为准，不要写过去的年份。
5. 如果文本来自社交平台分享（小红书、微博、公众号），忽略表情、话题标签、
   “复制本条信息”这类推广噪声，只抽活动事实；话题词可以放进 tags。
6. 文本末尾的“参考链接”是原文里的链接，可用作 booking_url。
"""


def build_query_messages(
    text: str, tags: Sequence[str]
) -> list[dict[str, str]]:
    available = "、".join(tags) if tags else "（暂无标签）"
    system = f"{QUERY_SYSTEM_PROMPT}\n可用兴趣标签：{available}"
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": text},
    ]


RESEARCH_EXPAND_PROMPT = """你是活动检索助手。把用户的需求扩展成一组用于检索本地活动库的关键词，只输出一个 JSON 对象。

字段：
- keywords：字符串数组，3-8 个中文关键词，尽量具体（如 爵士、livehouse、话剧、展览、市集、亲子、夜游）
- interests：字符串数组，最多 5 个，只能从下方“可用兴趣标签”里选
- reason：一句话说明你是怎么理解这个需求的

规则：
1. 只做检索词扩展，不要编造活动名称、时间或地点。
2. 关键词覆盖同义词和邻近品类，但不要跑题（用户要“安静”就别加“电音”）。
3. 用户没提城市、预算、时间时不要臆测。
4. 只输出一个 JSON 对象。
"""

JUDGE_SYSTEM_PROMPT = """你是活动推荐评审。根据用户需求，对给定的候选活动逐条打分，只输出一个 JSON 对象。

字段：
- judgments：数组，每项包含
  - id：候选活动的 id，必须原样返回
  - relevance：0-1 的数字，表示这条活动有多符合用户需求
  - verdict：recommend / maybe / skip 三选一
  - reason：一句话理由，不超过 40 字，必须基于候选给出的字段

规则：
1. 只依据候选里给出的事实判断，不要脑补票价、时间、场地。
2. 与需求无关、明显不符（时间/预算/地点）的给低分并 skip。
3. 信息不足但方向对的给 maybe，不要直接判死。
4. “价格未知”只表示没有票价信息，不代表贵或免费，不要因此扣分。
5. 打分参考：0.8-1.0 明确符合（类型/主题直接对上）；0.5-0.7 只是同一大类、
   主题不同（用户要爵士却给了音乐剧）；0.2-0.4 泛泛相关；0.2 以下无关。
   标题里碰巧有“音乐”“演出”不等于符合，不要因此给 0.6 以上。
6. 不要新增候选，也不要漏掉候选。
7. 只输出一个 JSON 对象。
"""


def build_expand_messages(
    text: str, tags: Sequence[str]
) -> list[dict[str, str]]:
    available = "、".join(tags) if tags else "（暂无标签）"
    system = f"{RESEARCH_EXPAND_PROMPT}\n可用兴趣标签：{available}"
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": text},
    ]


def build_judge_messages(
    question: str, candidates: Sequence[dict[str, object]]
) -> list[dict[str, str]]:
    lines = [JUDGE_SYSTEM_PROMPT, "候选活动（JSON 数组）："]
    for item in candidates:
        lines.append(
            "- id={id}｜{title}｜{start_at}｜{venue}｜{price}｜{tags}".format(
                id=item.get("id", ""),
                title=item.get("title", ""),
                start_at=item.get("start_at", ""),
                venue=item.get("venue", "") or "场馆未知",
                price=item.get("price", ""),
                tags="、".join(item.get("tags", []) or []),
            )
        )
    return [
        {"role": "system", "content": "\n".join(lines)},
        {"role": "user", "content": question},
    ]


WEB_EXTRACT_PROMPT = """你是活动线索抽取助手。下面是从搜索引擎拿到的结果，请从中抽取“在广州举办的活动或可去的场地”，只输出一个 JSON 对象。

字段：
- leads：数组，每项包含
  - title：活动名，必填
  - start_at、end_at：ISO 8601 时间，带 +08:00；只知道日期就写到当天 00:00，不清楚填 null
  - venue_name、address：场馆名、地址
  - price_text：票价原文，如“预售 120 元”“免费”，不清楚填 null
  - summary：一句话说明
  - booking_url：只在结果里明确给出购票/报名链接时填，否则 null
  - confidence：0-1，表示这条线索有多可靠
  - source_index：这条信息来自第几条搜索结果（从 0 开始）

规则：
1. 只能使用搜索结果里出现的信息，不要补充你记得但不在这段文本里的内容。
2. 不是广州的、不是活动的（新闻、攻略、广告）不要输出。
3. 时间不明确就填 null，不要猜年份；相对时间（“本周六”）按“当前日期”换算，
   而且只保留当前日期之后的日期。
4. 最多 8 条，按可信度从高到低。
5. 只输出一个 JSON 对象。
"""


def build_web_extract_messages(
    question: str,
    results: Sequence[dict[str, str]],
    *,
    now: datetime | None = None,
    city_name: str = "广州",
    timezone_name: str = "Asia/Shanghai",
) -> list[dict[str, str]]:
    moment = now or datetime.now(timezone.utc)
    stamp = moment.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d")
    lines = [
        WEB_EXTRACT_PROMPT,
        "",
        f"当前日期：{stamp}（{timezone_name}），目标城市：{city_name}。",
        f"用户需求：{question}",
        "",
        "搜索结果：",
    ]
    for index, item in enumerate(results):
        lines.append(
            f"[{index}] {item.get('title', '')}\n"
            f"URL: {item.get('url', '')}\n"
            f"摘要: {item.get('content', '')}"
        )
    return [
        {"role": "system", "content": "\n".join(lines)},
        {"role": "user", "content": "请按规则抽取活动线索。"},
    ]


def build_event_messages(
    text: str,
    *,
    now: datetime | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> list[dict[str, str]]:
    """抽取提示词。

    必须把“当前时间”告诉模型：否则它会把“本周六”猜成别的年份，
    抽出来就是一个已经过期的活动。
    """
    moment = now or datetime.now(timezone.utc)
    local = moment.astimezone(ZoneInfo(timezone_name))
    stamp = local.strftime("%Y-%m-%d %H:%M")

    system = (
        f"{EVENT_SYSTEM_PROMPT}\n"
        f"当前时间：{stamp}（{timezone_name}）。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": text},
    ]
