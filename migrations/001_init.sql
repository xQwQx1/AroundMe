-- AroundMe 初始数据库结构
--
-- 约定：
-- 1. 所有时间存 UTC ISO 8601 字符串，例如 2026-11-15T12:00:00+00:00。
--    统一用 UTC 后，字符串排序就等于时间排序。
-- 2. 金额用“分”存整数，避免浮点误差。
-- 3. 坐标统一 WGS-84；GCJ-02 在数据源适配器边界转换。
-- 4. 没有来源的活动不允许入库，event_source 是必需的证据链。

CREATE TABLE source (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('seed', 'manual', 'api', 'rss', 'html')),
    reliability_prior REAL NOT NULL DEFAULT 0.5 CHECK (reliability_prior BETWEEN 0 AND 1),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    config_json TEXT NOT NULL DEFAULT '{}',
    last_ok_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE raw_record (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES source(id) ON DELETE CASCADE,
    external_id TEXT,
    fetched_at TEXT NOT NULL,
    query_snapshot TEXT,
    payload_json TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    parse_status TEXT NOT NULL DEFAULT 'pending' CHECK (parse_status IN ('pending', 'parsed', 'failed')),
    created_at TEXT NOT NULL,
    UNIQUE (source_id, content_hash)
);

CREATE TABLE event (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    summary TEXT NOT NULL DEFAULT '',
    category TEXT,
    start_at TEXT NOT NULL,
    end_at TEXT,
    timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
    venue_name TEXT,
    address TEXT,
    city TEXT NOT NULL CHECK (length(trim(city)) > 0),
    district TEXT,
    lat REAL CHECK (lat IS NULL OR (lat BETWEEN -90 AND 90)),
    lng REAL CHECK (lng IS NULL OR (lng BETWEEN -180 AND 180)),
    coord_system TEXT NOT NULL DEFAULT 'WGS84' CHECK (coord_system IN ('WGS84', 'GCJ02', 'BD09')),
    price_min_cents INTEGER NOT NULL DEFAULT 0 CHECK (price_min_cents >= 0),
    price_max_cents INTEGER,
    currency TEXT NOT NULL DEFAULT 'CNY' CHECK (length(currency) = 3 AND currency = upper(currency)),
    is_free INTEGER NOT NULL DEFAULT 0 CHECK (is_free IN (0, 1)),
    booking_url TEXT,
    organizer TEXT,
    image_url TEXT,
    trust_score INTEGER CHECK (trust_score IS NULL OR (trust_score BETWEEN 0 AND 100)),
    trust_level TEXT CHECK (trust_level IS NULL OR trust_level IN ('A', 'B', 'C', 'D')),
    trust_reasons_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired', 'cancelled', 'unknown')),
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    CHECK (end_at IS NULL OR end_at >= start_at),
    CHECK (price_max_cents IS NULL OR price_max_cents >= price_min_cents),
    CHECK (is_free = 0 OR (price_min_cents = 0 AND (price_max_cents IS NULL OR price_max_cents = 0)))
);

CREATE TABLE event_source (
    event_id TEXT NOT NULL REFERENCES event(id) ON DELETE CASCADE,
    raw_record_id TEXT NOT NULL REFERENCES raw_record(id) ON DELETE CASCADE,
    source_url TEXT,
    match_confidence REAL NOT NULL DEFAULT 1.0 CHECK (match_confidence BETWEEN 0 AND 1),
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
    PRIMARY KEY (event_id, raw_record_id)
);

CREATE TABLE event_tag (
    event_id TEXT NOT NULL REFERENCES event(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0 CHECK (weight BETWEEN 0 AND 1),
    origin TEXT NOT NULL DEFAULT 'rule' CHECK (origin IN ('rule', 'llm', 'user')),
    PRIMARY KEY (event_id, tag)
);

CREATE TABLE user_profile (
    id TEXT PRIMARY KEY,
    home_lat REAL CHECK (home_lat IS NULL OR (home_lat BETWEEN -90 AND 90)),
    home_lng REAL CHECK (home_lng IS NULL OR (home_lng BETWEEN -180 AND 180)),
    interests_json TEXT NOT NULL DEFAULT '{}',
    budget_level TEXT NOT NULL DEFAULT 'medium' CHECK (budget_level IN ('free', 'low', 'medium', 'high')),
    default_radius_km REAL NOT NULL DEFAULT 5.0 CHECK (default_radius_km BETWEEN 0.5 AND 50),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE search_session (
    id TEXT PRIMARY KEY,
    profile_id TEXT REFERENCES user_profile(id) ON DELETE SET NULL,
    query_json TEXT NOT NULL,
    result_ids_json TEXT NOT NULL DEFAULT '[]',
    source_status_json TEXT NOT NULL DEFAULT '[]',
    latency_ms INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
    created_at TEXT NOT NULL
);

CREATE TABLE feedback (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES user_profile(id) ON DELETE CASCADE,
    event_id TEXT NOT NULL REFERENCES event(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('click', 'save', 'hide', 'visit')),
    created_at TEXT NOT NULL
);

CREATE TABLE ingestion_run (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES source(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    fetched INTEGER NOT NULL DEFAULT 0 CHECK (fetched >= 0),
    accepted INTEGER NOT NULL DEFAULT 0 CHECK (accepted >= 0),
    rejected INTEGER NOT NULL DEFAULT 0 CHECK (rejected >= 0),
    error TEXT
);

CREATE TABLE tool_call (
    id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES search_session(id) ON DELETE SET NULL,
    step INTEGER NOT NULL CHECK (step >= 1),
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL DEFAULT '{}',
    result_summary TEXT,
    latency_ms INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
    tokens INTEGER CHECK (tokens IS NULL OR tokens >= 0),
    status TEXT NOT NULL CHECK (status IN ('ok', 'error', 'timeout')),
    created_at TEXT NOT NULL
);

CREATE INDEX idx_event_status_start ON event(status, start_at);

CREATE INDEX idx_event_city_district_start ON event(city, district, start_at);

CREATE INDEX idx_event_geo ON event(lat, lng);

CREATE INDEX idx_event_category ON event(category);

CREATE INDEX idx_event_source_raw ON event_source(raw_record_id);

CREATE UNIQUE INDEX uq_event_source_primary ON event_source(event_id) WHERE is_primary = 1;

CREATE INDEX idx_event_tag_tag ON event_tag(tag);

CREATE INDEX idx_search_session_profile ON search_session(profile_id, created_at);

CREATE INDEX idx_feedback_profile_event ON feedback(profile_id, event_id);

CREATE INDEX idx_feedback_event_action ON feedback(event_id, action);

CREATE INDEX idx_ingestion_run_source ON ingestion_run(source_id, started_at);

CREATE INDEX idx_tool_call_session ON tool_call(session_id, step);
