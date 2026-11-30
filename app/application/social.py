"""社交平台分享文案的清洗。

为什么要单独一层：
小红书/微博/公众号的“分享文案”长这样——

    【广州】周末去听场爵士吧🎷
    这周六 20:00，XX 爵士俱乐部，预售 120
    #广州周末 #爵士乐[话题]#
    点击链接打开小红书查看 → https://xhslink.com/xxxx 复制本条信息

里面混着表情、话题标签、分享口令和推广语。直接丢给模型，
它容易把“复制本条信息”当成活动内容，或者把话题标签当成活动名。
这里先用确定性规则去掉噪声，模型只负责抽取事实。

注意两个刻意的取舍：
1. 链接不丢：先抽出来，最后以“参考链接”附在末尾，模型仍能填 booking_url；
2. 只删方括号里的表情，不动【】：中文活动名常用【】包栏目名。
"""

from __future__ import annotations

import re

# 出现在分享文案里的固定噪声行。命中任意一个就整行丢弃。
_NOISE_MARKERS: tuple[str, ...] = (
    "点击链接",
    "复制本条信息",
    "打开小红书",
    "打开【小红书】",
    "长按识别",
    "长按复制",
    "保存图片",
    "来自小红书",
    "分享自",
    "网页链接",
    "查看详情请戳",
    "戳链接",
)

_URL = re.compile(r"https?://[^\s，。；;、）)】\]]+")
_TOPIC = re.compile(r"#([^#\s]{1,30})(?:\[话题\])?#")
_EMOJI = re.compile(r"\[[^\[\]]{1,10}\]")
_SPACES = re.compile(r"[ \t\u3000]+")


def clean_share_text(text: str) -> str:
    """去掉分享文案里的噪声，保留活动和链接。"""
    if not text:
        return ""

    urls = _URL.findall(text)
    lines: list[str] = []
    for line in text.splitlines():
        if any(marker in line for marker in _NOISE_MARKERS):
            continue
        lines.append(line)

    cleaned = "\n".join(lines)
    cleaned = _URL.sub("", cleaned)
    cleaned = _TOPIC.sub(r"\1", cleaned)
    cleaned = _EMOJI.sub("", cleaned)
    cleaned = _SPACES.sub(" ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    if urls:
        unique = list(dict.fromkeys(urls))[:3]
        cleaned = f"{cleaned}\n参考链接：{' '.join(unique)}"

    return cleaned
