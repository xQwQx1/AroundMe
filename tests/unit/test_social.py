from __future__ import annotations

from app.application.social import clean_share_text

SHARE_TEXT = """【广州】周末去听场爵士吧🎷
这周六 20:00，爵士俱乐部，预售 120
#广州周末[话题]# #爵士乐[话题]#
点击链接打开小红书查看 → https://xhslink.com/abc 复制本条信息
"""


def test_clean_removes_share_noise_and_keeps_facts() -> None:
    cleaned = clean_share_text(SHARE_TEXT)

    assert "点击链接" not in cleaned
    assert "复制本条信息" not in cleaned
    assert "小红书" not in cleaned
    assert "这周六 20:00，爵士俱乐部，预售 120" in cleaned
    # 话题标签只留文字，去掉 # 和 [话题]
    assert "广州周末" in cleaned
    assert "[话题]" not in cleaned


def test_clean_keeps_links_at_the_end() -> None:
    cleaned = clean_share_text(SHARE_TEXT)

    assert cleaned.rstrip().endswith("https://xhslink.com/abc")
    assert "参考链接" in cleaned


def test_clean_removes_emoji_but_keeps_bracketed_titles() -> None:
    text = "【独家】话剧《雷雨》[笑哭R] 11月20日 19:30 广州大剧院"

    cleaned = clean_share_text(text)

    assert "【独家】" in cleaned
    assert "话剧《雷雨》" in cleaned
    assert "[笑哭R]" not in cleaned


def test_clean_handles_empty_text() -> None:
    assert clean_share_text("") == ""
