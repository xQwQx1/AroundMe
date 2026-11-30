-- 对话记录：多轮会话的上下文
--
-- 只存 user/assistant 的文本，不存工具调用细节（那些在 tool_call 表里）。
-- 这样下一轮把最近几条消息塞回 prompt 就能保持上下文，表也不会膨胀。

CREATE TABLE chat_message (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX idx_chat_session ON chat_message(session_id, created_at);
