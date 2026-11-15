"""AroundMe 命令行入口。"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.application.curation import refresh_trust
from app.application.ingest import ingest_csv
from app.application.multi_ingest import ingest_all
from app.application.search import (
    DatabaseNotReadyError,
    SearchResult,
    search_events,
)
from app.application.source_health import load_health
from app.config import CityProfile, get_settings
from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.domain.models import Event, TimeWindow, UserQuery
from app.infra.db.migrate import migrate
from app.sources.seed import ALT_CSV_PATH, SEED_CSV_PATH, SEED_SOURCE_ID


def _init_db(_args: argparse.Namespace) -> int:
    settings = get_settings()
    applied = migrate(settings.database_path)

    if applied:
        print(f"已执行迁移：{', '.join(applied)}")
    else:
        print("数据库已是最新版本，无需迁移")
    print(f"数据库：{settings.database_path}")
    return 0


def _seed(_args: argparse.Namespace) -> int:
    settings = get_settings()
    migrate(settings.database_path)

    # 两个 CSV 来源：第二个来源有一部分活动和第一个重复，用来验证去重和跨源印证。
    sources = (
        ("主种子", SEED_CSV_PATH, SEED_SOURCE_ID, "广州种子数据", "seed", 0.8),
        ("补充来源", ALT_CSV_PATH, "manual-gz", "广州活动补充", "manual", 0.6),
    )
    for label, csv_path, source_id, source_name, kind, prior in sources:
        result = ingest_csv(
            settings.database_path,
            csv_path,
            source_id=source_id,
            source_name=source_name,
            kind=kind,
            reliability_prior=prior,
            city_bbox=settings.city.bbox,
        )
        print(
            f"{label}：读取 {result.fetched} 条，新增 {result.accepted} 条，"
            f"合并 {result.merged} 条，补全字段 {result.filled} 处，"
            f"冲突 {result.conflicts} 处"
        )
    return 0


def _ingest(_args: argparse.Namespace) -> int:
    settings = get_settings()
    migrate(settings.database_path)

    report = ingest_all(settings)
    for outcome in report.outcomes:
        if outcome.status == "ok":
            print(
                f"{outcome.source_id:<10} ok      "
                f"{outcome.fetched:>3} 条  新增 {outcome.accepted:>2}  "
                f"合并 {outcome.merged:>2}  {outcome.duration_ms} ms"
            )
        else:
            print(
                f"{outcome.source_id:<10} {outcome.status:<7} {outcome.error}"
            )

    print(f"合计新增 {report.accepted} 条")
    return 0 if report.failed == 0 else 1


def _sources(_args: argparse.Namespace) -> int:
    settings = get_settings()
    health = load_health(settings.database_path)
    if not health:
        print("还没有数据源记录，先运行 python -m app.cli ingest")
        return 0

    zone = ZoneInfo(settings.city.timezone)
    for state in sorted(health.values(), key=lambda item: item.source_id):
        if state.is_open:
            status = "熔断"
        elif state.consecutive_failures:
            status = "有失败"
        else:
            status = "正常"

        last_ok = (
            state.last_ok_at.astimezone(zone).strftime("%Y-%m-%d %H:%M")
            if state.last_ok_at
            else "从未成功"
        )
        print(
            f"{state.source_id:<10} {status:<4} "
            f"连续失败 {state.consecutive_failures}  上次成功 {last_ok}"
        )
        if state.is_open and state.last_error:
            print(f"           最近错误：{state.last_error[:80]}")
    return 0


def _trust(_args: argparse.Namespace) -> int:
    settings = get_settings()
    report = refresh_trust(
        settings.database_path, city_bbox=settings.city.bbox
    )

    print(f"重算可信度：共 {report.total} 条，更新 {report.changed} 条")
    labels = {"A": "可信", "B": "较可信", "C": "待核实", "D": "存疑"}
    parts = [
        f"{level} {labels[level]} {report.distribution[level]}"
        for level in ("A", "B", "C", "D")
    ]
    print("　".join(parts))
    return 0


def _search(args: argparse.Namespace) -> int:
    settings = get_settings()
    city = settings.city

    try:
        query = _build_query(args, city)
        result = search_events(settings.database_path, query)
    except DatabaseNotReadyError as exc:
        print(f"搜索失败：{exc}")
        print("请先运行：python -m app.cli init-db 和 python -m app.cli seed")
        return 1
    except DomainValidationError as exc:
        print(f"参数不合法：{exc.field} {exc.message}")
        return 2

    _print_result(result, city.timezone)
    return 0


def _build_query(args: argparse.Namespace, city: CityProfile) -> UserQuery:
    """把命令行参数转换成 UserQuery，非法值由 UserQuery 自己把关。"""
    now = datetime.now(timezone.utc)
    time_window = (
        TimeWindow(start=now, end=now + timedelta(days=args.days))
        if args.days is not None
        else None
    )

    return UserQuery(
        center=GeoPoint(
            city.center_lat if args.lat is None else args.lat,
            city.center_lng if args.lng is None else args.lng,
        ),
        city=city.name,
        radius_km=city.default_radius_km if args.radius is None else args.radius,
        # 重复的兴趣只保留一个，顺序不变。
        interests=tuple(dict.fromkeys(args.interest or ())),
        budget_max_cents=(
            None if args.budget is None else int(round(args.budget * 100))
        ),
        time_window=time_window,
        limit=args.limit,
    )


def _print_result(result: SearchResult, timezone_name: str) -> None:
    query = result.query
    stats = result.stats

    budget = (
        "不限"
        if query.budget_max_cents is None
        else f"¥{query.budget_max_cents / 100:g}"
    )
    if query.time_window is None:
        window = "不限"
    else:
        window = (
            f"{_format_time(query.time_window.start, timezone_name)} 起、"
            f"{_format_time(query.time_window.end, timezone_name)} 前"
        )
    interests = "、".join(query.interests) if query.interests else "未指定"

    print(f"搜索：{query.city}，半径 {query.radius_km:g} 公里")
    print(f"兴趣：{interests}　预算：{budget}　时间：{window}")
    print(
        f"候选 {stats.candidates} 条，命中 {stats.matched} 条（"
        f"排除：状态 {stats.excluded_status}、"
        f"缺坐标 {stats.excluded_no_geo}、"
        f"超距离 {stats.excluded_distance}、"
        f"超预算 {stats.excluded_price}、"
        f"时间不符 {stats.excluded_time}）"
    )

    if not result.items:
        print("没有符合条件的活动。")
        return

    print()
    for index, item in enumerate(result.items, start=1):
        event = item.event
        trust = event.trust.level.value if event.trust else "未知"
        place = " · ".join(part for part in (event.venue_name, event.district) if part)

        print(f"{index}. {event.title}　得分 {item.total:.2f}　可信度 {trust}")
        print(
            f"   时间：{_format_time(event.start_at, timezone_name)}"
            f"　距离：{item.distance_km:.1f} 公里"
            f"　价格：{_format_price(event)}"
        )
        if place:
            print(f"   地点：{place}")
        if item.matched_tags:
            print(f"   匹配：{'、'.join(item.matched_tags)}")
        print()


def _format_time(value: datetime, timezone_name: str) -> str:
    return value.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d %H:%M")


def _format_price(event: Event) -> str:
    if event.is_free:
        return "免费"

    low = event.price_min_cents / 100
    if event.price_max_cents is None:
        return f"¥{low:g} 起"
    if event.price_max_cents == event.price_min_cents:
        return f"¥{low:g}"
    return f"¥{low:g}-{event.price_max_cents / 100:g}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aroundme")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init-db", help="创建数据库并执行所有迁移")
    init_parser.set_defaults(handler=_init_db)

    seed_parser = subparsers.add_parser("seed", help="导入广州种子数据")
    seed_parser.set_defaults(handler=_seed)

    ingest_parser = subparsers.add_parser(
        "ingest", help="并发导入所有已启用的数据源"
    )
    ingest_parser.set_defaults(handler=_ingest)

    sources_parser = subparsers.add_parser("sources", help="查看数据源健康状态")
    sources_parser.set_defaults(handler=_sources)

    trust_parser = subparsers.add_parser("trust", help="重算全部活动的可信度")
    trust_parser.set_defaults(handler=_trust)

    search_parser = subparsers.add_parser("search", help="按位置、兴趣、预算搜索活动")
    search_parser.add_argument(
        "--lat", type=float, default=None, help="中心点纬度，默认城市中心"
    )
    search_parser.add_argument(
        "--lng", type=float, default=None, help="中心点经度，默认城市中心"
    )
    search_parser.add_argument(
        "--radius", type=float, default=None, help="半径（公里），默认城市默认半径"
    )
    search_parser.add_argument(
        "--interest", action="append", default=None, help="兴趣标签，可重复"
    )
    search_parser.add_argument(
        "--budget", type=float, default=None, help="最高预算（元）"
    )
    search_parser.add_argument(
        "--days", type=int, default=None, help="只看未来 N 天内的活动"
    )
    search_parser.add_argument("--limit", type=int, default=5, help="最多返回几条")
    search_parser.set_defaults(handler=_search)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
