-- 场地：公园、动物园、电影院这类“随时可去”的地方
--
-- 和 event 的区别：
-- 1. 没有开始时间，所以没有 status 和过期逻辑；
-- 2. is_free 是三态：1 免费、0 收费、NULL 未知；
-- 3. 来源仍然是必需的：场地也要能说清“这条数据是谁给的”。

CREATE TABLE venue (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    city TEXT NOT NULL CHECK (length(trim(city)) > 0),
    category TEXT NOT NULL CHECK (length(trim(category)) > 0),
    lat REAL NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lng REAL NOT NULL CHECK (lng BETWEEN -180 AND 180),
    coord_system TEXT NOT NULL DEFAULT 'WGS84'
        CHECK (coord_system IN ('WGS84', 'GCJ02', 'BD09')),
    address TEXT,
    district TEXT,
    tel TEXT,
    source_id TEXT NOT NULL REFERENCES source(id) ON DELETE CASCADE,
    external_id TEXT,
    source_url TEXT,
    is_free INTEGER CHECK (is_free IS NULL OR is_free IN (0, 1)),
    tags_json TEXT NOT NULL DEFAULT '[]',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    UNIQUE (source_id, external_id)
);

CREATE INDEX idx_venue_city_category ON venue(city, category);

CREATE INDEX idx_venue_geo ON venue(lat, lng);

CREATE INDEX idx_venue_name ON venue(name);
