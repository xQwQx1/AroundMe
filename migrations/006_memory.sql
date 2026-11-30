-- 可验证性 + 长期记忆
--
-- agent_run：每轮对话的轨迹摘要。chat_message 只存文本，
--   这张表补上“这轮用了什么工具、几步、多少 token、多久、有没有重规划”，
--   评估和回放都靠它。
--
-- chat_summary：长对话的滚动摘要。历史只回放最近 8 条，
--   更早的内容压成几行摘要，避免上下文越滚越大。
--
-- user_memory：从对话里沉淀的长期偏好（兴趣、常住区域、预算、习惯）。
--   user_profile.interests 存的是反馈累积的权重，这里存的是“用户说过的话”，
--   两者在注入提示词时合并使用。

CREATE TABLE agent_run (
    id TEXT PRIMARY KEY,
    session_id TEXT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL CHECK (mode IN ('agent', 'fallback')),
    steps INTEGER NOT NULL DEFAULT 0 CHECK (steps >= 0),
    tokens INTEGER NOT NULL DEFAULT 0 CHECK (tokens >= 0),
    tool_calls INTEGER NOT NULL DEFAULT 0 CHECK (tool_calls >= 0),
    replans INTEGER NOT NULL DEFAULT 0 CHECK (replans >= 0),
    stopped_reason TEXT,
    latency_ms INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
    created_at TEXT NOT NULL
);

CREATE INDEX idx_agent_run_created ON agent_run(created_at);

CREATE TABLE chat_summary (
    session_id TEXT PRIMARY KEY,
    summary TEXT NOT NULL,
    covered_count INTEGER NOT NULL DEFAULT 0 CHECK (covered_count >= 0),
    updated_at TEXT NOT NULL
);

CREATE TABLE user_memory (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('interest', 'area', 'budget', 'habit', 'note')),
    value TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.5 CHECK (confidence BETWEEN 0 AND 1),
    hits INTEGER NOT NULL DEFAULT 1 CHECK (hits >= 1),
    source TEXT NOT NULL DEFAULT 'chat' CHECK (source IN ('chat', 'feedback', 'manual')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (profile_id, kind, value)
);

CREATE INDEX idx_user_memory_profile ON user_memory(profile_id, confidence DESC);
