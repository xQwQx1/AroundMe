from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.sources.gzwglj import (
    GzwgljSource,
    approval_to_record,
    has_show_name,
    parse_approvals,
    parse_list,
    parse_period,
    show_title,
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "gzwglj_week.html"
NOW = datetime(2026, 11, 18, 2, 0, tzinfo=timezone.utc)
ZONE = ZoneInfo("Asia/Shanghai")


def test_parse_list_only_keeps_performance_weeks() -> None:
    html = (
        '<a href="http://x/content/post_1.html">2026年11月行政许可事项（营业性演出）</a>'
        '<a href="http://x/content/post_2.html">演出经纪机构《营业性演出许可证》公示</a>'
    )

    assert parse_list(html) == [("http://x/content/post_1.html", "1")]


def test_parse_approvals_reads_table_by_header() -> None:
    rows = parse_approvals(
        FIXTURE.read_text(encoding="utf-8"), post_url="http://x/post_1.html"
    )

    assert len(rows) == 3  # 第 4 行没有演出时间，被跳过
    first = rows[0]
    assert first.permit_no == "440100522026001790"
    assert first.organizer == "广州乐梦文化传媒有限公司"
    assert first.venue == "广州乐梦文化传媒有限公司"
    assert first.start_at.date() == datetime(2026, 12, 12).date()
    assert first.start_at.hour == 0
    assert first.end_at.hour == 23 and first.end_at.minute == 59


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (
            "加拿大QIAN SHAO HUI一行180人到星海音乐厅交响乐演奏大厅演出交响套曲《珠江》音乐会",
            "交响套曲《珠江》音乐会",
        ),
        (
            "哈萨克斯坦TATSENKO ALYONA等一行61人到广州白云国际会议中心有限公司演出"
            "（俄罗斯芭蕾国家剧院芭蕾舞剧《胡桃夹子》）",
            "俄罗斯芭蕾国家剧院芭蕾舞剧《胡桃夹子》",
        ),
        (
            "中国香港演员陈韵红等一行14人到广州粤剧院有限公司（红线女大剧院）演出《涧松晚翠》",
            "涧松晚翠",
        ),
        (
            "中国澳门艺人朱浩聪等一行 27人到广州乐梦文化传媒有限公司演出",
            "中国澳门艺人朱浩聪等一行 27人到广州乐梦文化传媒有限公司演出",
        ),
    ],
)
def test_show_title_extraction(item: str, expected: str) -> None:
    assert show_title(item) == expected


def test_parse_period_supports_multi_day_ranges() -> None:
    start, end = parse_period("2026年11月24日至2027年05月22日")

    assert start == datetime(2026, 11, 24, tzinfo=ZONE)
    assert end.date() == datetime(2027, 5, 22).date()
    assert parse_period("长期") is None


def test_approval_to_record_builds_commercial_event() -> None:
    approval = parse_approvals(
        FIXTURE.read_text(encoding="utf-8"), post_url="http://x/post_1.html"
    )[1]

    record = approval_to_record(approval, NOW, source_id="gzwglj")

    assert record is not None
    event = record.event
    assert event.id == "gzwglj-440100522026001792"
    assert event.title == "交响套曲《珠江》音乐会"
    assert event.venue_name == "广东省星海音乐厅"
    assert event.geo is None
    assert event.is_free is False
    assert event.price_min_cents == 0
    assert "商业演出" in event.tags
    assert "官方审批" in event.tags
    assert "价格未知" in event.tags
    assert event.category == "音乐会"
    assert event.booking_url == "http://x/post_1.html"


def test_source_id_is_stable_per_permit() -> None:
    approval = parse_approvals(
        FIXTURE.read_text(encoding="utf-8"), post_url="http://x/post_1.html"
    )[1]

    first = approval_to_record(approval, NOW, source_id="gzwglj")
    second = approval_to_record(approval, NOW, source_id="gzwglj")

    assert first is not None and second is not None
    assert first.event.id == second.event.id
    assert first.raw.content_hash == second.raw.content_hash


def test_personnel_only_approval_is_skipped() -> None:
    # 第 1 条只有“某艺人一行 27 人到某公司演出”，没有演出名，不该入库。
    approvals = parse_approvals(
        FIXTURE.read_text(encoding="utf-8"), post_url="http://x/post_1.html"
    )

    assert approval_to_record(approvals[0], NOW, source_id="gzwglj") is None


@pytest.mark.parametrize(
    ("item", "usable"),
    [
        ("某艺人一行 27 人到某公司演出", False),
        ("某艺人等一行9人到某场馆演出", False),
        ("到星海音乐厅演出交响套曲《珠江》音乐会", True),
        ("到中山纪念堂演出（《爱乐之城》音乐会）", True),
        ("到某公司进行驻场演出", False),
    ],
)
def test_has_show_name(item: str, usable: bool) -> None:
    assert has_show_name(item) is usable
