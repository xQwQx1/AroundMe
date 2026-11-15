-- 002: 记录每个来源本次合并了多少条重复活动
--
-- P2 之前只有“新增/拒绝”，现在导入会做去重合并，
-- 所以需要单独一列，否则统计会失真。

ALTER TABLE ingestion_run ADD COLUMN merged INTEGER NOT NULL DEFAULT 0 CHECK (merged >= 0);
