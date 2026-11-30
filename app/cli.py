"""AroundMe 命令行入口。"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.application.curation import (
    expire_past_events,
    purge_data,
    refresh_trust,
)
from app.application.enrichment import geocode_missing_events
from app.application.errors import GeocodingError, VenueSearchError
from app.application.geocoding import geocode_text
from app.application.ingest import ingest_csv
from app.application.multi_ingest import ingest_all
from app.application.search import (
    DatabaseNotReadyError,
    SearchResult,
    search_events,
)
from app.application.source_health import load_health
from app.application.venue_service import (
    nearby_venues,
    refresh_venues,
    seed_venues,
)
from app.config import CityProfile, Settings, get_settings
from app.domain.errors import DomainValidationError
from app.domain.geo import GeoPoint
from app.domain.models import Event, TimeWindow, UserQuery
from app.infra.db.migrate import migrate
from app.infra.geocoding import geocoder_from_settings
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

    seeded = seed_venues(settings.database_path)
    print(
        f"场地种子：{seeded.fetched} 条（新增 {seeded.inserted}，"
        f"更新 {seeded.updated}）"
    )

    report = ingest_all(settings)
    _print_ingest(report)
    print(f"合计新增 {report.accepted} 条")
    return 0 if report.failed == 0 else 1


def _print_ingest(report) -> None:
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


def _refresh(_args: argparse.Namespace) -> int:
    """日常维护：抓取 → 补坐标 → 标记过期 → 重算可信度。

    这一条命令就是“养数据”的全部动作，可以配到计划任务里定时跑。
    """
    settings = get_settings()
    migrate(settings.database_path)

    seeded = seed_venues(settings.database_path)
    report = ingest_all(settings)
    _print_ingest(report)

    if settings.enable_geo_enrichment:
        enriched = geocode_missing_events(
            settings.database_path,
            settings.city,
            geocoder=geocoder_from_settings(settings),
            limit=settings.geo_enrichment_limit,
        )
        if enriched.unavailable:
            print("补坐标：跳过（没有配置腾讯地图 key）")
        else:
            print(
                f"补坐标：候选 {enriched.candidates} 条，成功 {enriched.geocoded} 条，"
                f"失败 {enriched.failed} 条"
            )

    expired = expire_past_events(settings.database_path)
    trust = refresh_trust(
        settings.database_path, city_bbox=settings.city.bbox
    )

    print(
        f"新增 {report.accepted} 条，过期 {expired.expired} 条，"
        f"剩余有效 {expired.remaining_active} 条，"
        f"场地 {seeded.fetched} 条"
    )
    labels = {"A": "可信", "B": "较可信", "C": "待核实", "D": "存疑"}
    parts = [
        f"{level} {labels[level]} {trust.distribution[level]}"
        for level in ("A", "B", "C", "D")
    ]
    print("可信度分布：" + "　".join(parts))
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


def _purge(_args: argparse.Namespace) -> int:
    """删掉合成数据、已结束活动和重复场地，让库里只剩“现在还能去”的内容。"""
    settings = get_settings()
    report = purge_data(settings.database_path)

    print(
        f"清理完成：合成活动 {report.test_events} 条、"
        f"已结束 {report.expired_events} 条、"
        f"低质量标题 {report.low_quality_events} 条、"
        f"重复场地 {report.duplicate_venues} 个、"
        f"无主原始记录 {report.orphan_raw_records} 条"
    )
    print(
        f"剩余：活动 {report.remaining_events} 条，"
        f"场地 {report.remaining_venues} 个"
    )
    return 0


def _locate(args: argparse.Namespace) -> int:
    settings = get_settings()
    try:
        result = geocode_text(
            settings.database_path,
            settings.city,
            args.text,
            geocoder=geocoder_from_settings(settings),
        )
    except GeocodingError as exc:
        print(f"地点解析失败：{exc}")
        return 1
    except DomainValidationError as exc:
        print(f"参数不合法：{exc.field} {exc.message}")
        return 2

    print(f"地点：{result.query}")
    print(
        f"坐标：{result.point.lat:.6f}, {result.point.lng:.6f}（WGS-84）"
    )
    if result.formatted_address:
        print(f"地址：{result.formatted_address}")
    if result.district:
        print(f"区县：{result.district}")
    print(f"来源：{'缓存' if result.source == 'cache' else result.provider}")
    return 0


def _search(args: argparse.Namespace) -> int:
    settings = get_settings()
    city = settings.city

    center: GeoPoint | None = None
    try:
        if args.place:
            if args.lat is not None or args.lng is not None:
                print("--place 与 --lat/--lng 只能二选一")
                return 2

            located = geocode_text(
                settings.database_path,
                city,
                args.place,
                geocoder=geocoder_from_settings(settings),
            )
            center = located.point
            print(
                f"按地点搜索：{located.formatted_address or located.query}"
                f"（{center.lat:.4f}, {center.lng:.4f}）"
            )

        query = _build_query(args, city, center=center)
        result = search_events(settings.database_path, query)
    except GeocodingError as exc:
        print(f"地点解析失败：{exc}")
        return 1
    except DatabaseNotReadyError as exc:
        print(f"搜索失败：{exc}")
        print("请先运行：python -m app.cli init-db 和 python -m app.cli seed")
        return 1
    except DomainValidationError as exc:
        print(f"参数不合法：{exc.field} {exc.message}")
        return 2

    _print_result(result, city.timezone)
    return 0


def _build_query(
    args: argparse.Namespace,
    city: CityProfile,
    *,
    center: GeoPoint | None = None,
) -> UserQuery:
    """把命令行参数转换成 UserQuery，非法值由 UserQuery 自己把关。"""
    now = datetime.now(timezone.utc)
    time_window = (
        TimeWindow(start=now, end=now + timedelta(days=args.days))
        if args.days is not None
        else None
    )

    if center is None:
        center = GeoPoint(
            city.center_lat if args.lat is None else args.lat,
            city.center_lng if args.lng is None else args.lng,
        )

    return UserQuery(
        center=center,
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


def _center_for(
    args: argparse.Namespace, settings: "Settings"
) -> GeoPoint:
    """命令行里的中心点：--place 优先，其次 --lat/--lng，最后城市中心。"""
    city = settings.city
    if args.place:
        if args.lat is not None or args.lng is not None:
            raise DomainValidationError("place", "--place 与 --lat/--lng 只能二选一")

        located = geocode_text(
            settings.database_path,
            city,
            args.place,
            geocoder=geocoder_from_settings(settings),
        )
        print(
            f"按地点搜索：{located.formatted_address or located.query}"
            f"（{located.point.lat:.4f}, {located.point.lng:.4f}）"
        )
        return located.point

    return GeoPoint(
        city.center_lat if args.lat is None else args.lat,
        city.center_lng if args.lng is None else args.lng,
    )


def _venues(args: argparse.Namespace) -> int:
    settings = get_settings()
    city = settings.city
    try:
        center = _center_for(args, settings)
        hits = nearby_venues(
            settings.database_path,
            center=center,
            radius_km=city.default_radius_km if args.radius is None else args.radius,
            categories=tuple(dict.fromkeys(args.category or ())),
            limit=args.limit,
            city=city.name,
        )
    except GeocodingError as exc:
        print(f"地点解析失败：{exc}")
        return 1
    except DatabaseNotReadyError as exc:
        print(f"查询失败：{exc}")
        print("请先运行：python -m app.cli init-db 和 python -m app.cli venues-seed")
        return 1
    except DomainValidationError as exc:
        print(f"参数不合法：{exc.field} {exc.message}")
        return 2

    _print_venues(hits, city.timezone)
    return 0


def _venues_refresh(args: argparse.Namespace) -> int:
    settings = get_settings()
    city = settings.city
    migrate(settings.database_path)
    try:
        center = _center_for(args, settings)
        result = refresh_venues(
            settings,
            center=center,
            radius_km=city.default_radius_km if args.radius is None else args.radius,
            categories=tuple(dict.fromkeys(args.category or ())),
        )
    except GeocodingError as exc:
        print(f"地点解析失败：{exc}")
        return 1
    except VenueSearchError as exc:
        print(f"刷新失败：{exc}")
        return 1
    except DomainValidationError as exc:
        print(f"参数不合法：{exc.field} {exc.message}")
        return 2

    print(
        f"抓取 {result.fetched} 个场地：新增 {result.inserted}，"
        f"更新 {result.updated}"
    )
    return 0


def _venues_seed(_args: argparse.Namespace) -> int:
    settings = get_settings()
    migrate(settings.database_path)
    result = seed_venues(settings.database_path)
    print(
        f"场地种子：读取 {result.fetched} 条，新增 {result.inserted} 条，"
        f"更新 {result.updated} 条"
    )
    return 0


def _print_venues(hits, timezone_name: str) -> None:
    if not hits:
        print("附近没有符合条件的场地。可以放大半径，或换一个类目。")
        return

    print(f"附近场地：{len(hits)} 个")
    print()
    for index, hit in enumerate(hits, start=1):
        venue = hit.venue
        free = "未知" if venue.is_free is None else ("免费" if venue.is_free else "收费")
        place = " · ".join(
            part for part in (venue.district, venue.address) if part
        )
        print(
            f"{index}. {venue.name}　{venue.category}　"
            f"{hit.distance_km:.1f} 公里　{free}"
        )
        if place:
            print(f"   {place}")
        if venue.tel:
            print(f"   电话：{venue.tel}")


def _eval_agent(args: argparse.Namespace) -> int:
    """离线评估 Agent：成功率、失败分类、成本、延迟，可选对比 critic 开关。"""
    from eval.run_agent_eval import run_and_report

    return run_and_report(
        tasks_path=args.tasks,
        db_path=args.db,
        replans=args.replans,
        repeat=args.repeat,
        limit=args.limit,
        no_llm=args.no_llm,
        json_path=args.json,
        min_success=args.min_success,
    )


def _format_time(value: datetime, timezone_name: str) -> str:
    return value.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d %H:%M")


def _format_price(event: Event) -> str:
    if event.is_free:
        return "免费"

    low = event.price_min_cents / 100
    if event.price_min_cents == 0 and event.price_max_cents in (None, 0):
        return "价格未知"
    if event.price_max_cents is None:
        return f"¥{low:g} 起"
    if event.price_max_cents == event.price_min_cents:
        return f"¥{low:g}"
    return f"¥{low:g}-{event.price_max_cents / 100:g}"


def main(argv: list[str] | None = None) -> int:
    # Windows 在管道/重定向时默认用 GBK，打印 “¥” 会 UnicodeEncodeError。
    # 统一改成 UTF-8，控制台和重定向都不会再因为符号崩掉。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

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

    purge_parser = subparsers.add_parser(
        "purge",
        help="清理合成数据、已结束活动和重复场地",
    )
    purge_parser.set_defaults(handler=_purge)

    refresh_parser = subparsers.add_parser(
        "refresh", help="日常维护：抓取 → 标记过期 → 重算可信度"
    )
    refresh_parser.set_defaults(handler=_refresh)

    locate_parser = subparsers.add_parser(
        "locate", help="把地点文本解析成坐标（需要腾讯地图 key）"
    )
    locate_parser.add_argument("--text", required=True, help="地点名称或地址")
    locate_parser.set_defaults(handler=_locate)

    search_parser = subparsers.add_parser("search", help="按位置、兴趣、预算搜索活动")
    search_parser.add_argument(
        "--place", default=None, help="地点名称，如“珠江新城”（需要地图 key）"
    )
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

    venues_parser = subparsers.add_parser(
        "venues", help="找附近的公园、动物园、电影院等场地"
    )
    venues_parser.add_argument(
        "--place", default=None, help="地点名称，如“珠江新城”（需要地图 key）"
    )
    venues_parser.add_argument("--lat", type=float, default=None, help="中心点纬度")
    venues_parser.add_argument("--lng", type=float, default=None, help="中心点经度")
    venues_parser.add_argument(
        "--radius", type=float, default=None, help="半径（公里），默认城市默认半径"
    )
    venues_parser.add_argument(
        "--category", action="append", default=None, help="类目，可重复，如 公园"
    )
    venues_parser.add_argument("--limit", type=int, default=10, help="最多返回几个")
    venues_parser.set_defaults(handler=_venues)

    venues_refresh_parser = subparsers.add_parser(
        "venues-refresh", help="从地图在线抓一批附近场地入库（需要地图 key）"
    )
    venues_refresh_parser.add_argument("--place", default=None, help="地点名称")
    venues_refresh_parser.add_argument("--lat", type=float, default=None, help="纬度")
    venues_refresh_parser.add_argument("--lng", type=float, default=None, help="经度")
    venues_refresh_parser.add_argument(
        "--radius", type=float, default=None, help="半径（公里）"
    )
    venues_refresh_parser.add_argument(
        "--category", action="append", default=None, help="只抓这些类目，可重复"
    )
    venues_refresh_parser.set_defaults(handler=_venues_refresh)

    venues_seed_parser = subparsers.add_parser(
        "venues-seed", help="导入离线场地种子（不需要地图 key）"
    )
    venues_seed_parser.set_defaults(handler=_venues_seed)

    eval_agent_parser = subparsers.add_parser(
        "eval-agent", help="离线评估 Agent（成功率/失败分类/成本/延迟）"
    )
    eval_agent_parser.add_argument("--tasks", default=None, help="任务集 JSONL")
    eval_agent_parser.add_argument("--db", default=None, help="数据库路径")
    eval_agent_parser.add_argument(
        "--replans",
        type=int,
        action="append",
        default=None,
        help="覆盖最大重规划次数；给两次（0 和 1）对比 critic 收益",
    )
    eval_agent_parser.add_argument(
        "--repeat", type=int, default=1, help="每个任务重复几次"
    )
    eval_agent_parser.add_argument("--limit", type=int, default=None, help="只跑前 N 个")
    eval_agent_parser.add_argument(
        "--no-llm", action="store_true", help="关掉 LLM，只评固定管道"
    )
    eval_agent_parser.add_argument("--json", default=None, help="报告输出路径")
    eval_agent_parser.add_argument(
        "--min-success", type=float, default=0.0, help="成功率低于它时返回非 0"
    )
    eval_agent_parser.set_defaults(handler=_eval_agent)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
