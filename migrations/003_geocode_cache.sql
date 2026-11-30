-- 地理编码缓存
--
-- 同一句地点不需要反复向地图服务要坐标：
-- 1. 省免费配额（个人开发者按日/月计数）；
-- 2. 少一次网络往返，搜索更快。
-- 只缓存成功结果；失败不缓存，避免一次网络抖动把地址永久钉死。

CREATE TABLE geocode_cache (
    query_text TEXT NOT NULL,
    city TEXT NOT NULL,
    lat REAL NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lng REAL NOT NULL CHECK (lng BETWEEN -180 AND 180),
    formatted_address TEXT,
    district TEXT,
    provider TEXT NOT NULL DEFAULT 'tencent',
    created_at TEXT NOT NULL,
    PRIMARY KEY (query_text, city)
);
