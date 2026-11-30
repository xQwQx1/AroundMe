"""记忆与上下文的编排。

三件事：
1. 从用户这句话里抽长期偏好，写进 user_memory（重复出现会自动加权重）；
2. 把“长期偏好 + 反馈得到的兴趣”合成几行文字，注入 Agent 的系统提示；
3. 对话变长时，把较早的消息压成摘要，避免上下文无限膨胀。

这些都在主流程之外：任何一步失败都不该让用户拿不到回答。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.application.errors import DatabaseNotReadyError
from app.config import district_center
from app.infra.db.connection import connect
from app.infra.db.repositories.chat_repo import ChatRepository
from app.infra.db.repositories.memory_repo import MemoryItem, MemoryRepository
from app.infra.db.repositories.profile_repo import ProfileRepository
from app.llm.client import ChatConfig
from app.llm.memory import MemoryFact, extract_memory
from app.llm.summary import summarize_conversation

KIND_LABELS = {
    "interest": "兴趣",
    "area": "常去/常住",
    "budget": "预算",
    "habit": "习惯",
    "note": "备注",
}

# 历史只回放最近这么多条，更早的进摘要。
HISTORY_KEEP = 8
# 攒够这么多条“没被摘要覆盖”的旧消息，才值得多花一次模型调用。
SUMMARY_BATCH = 8


def remember_message(
    db_path: Path | str,
    profile_id: str,
    message: str,
    *,
    llm_config: ChatConfig | None,
    client=None,
    now: datetime | None = None,
) -> tuple[MemoryFact, ...]:
    """抽取并写入长期记忆。没有可记的内容时返回空元组。"""
    facts = extract_memory(message, llm_config=llm_config, client=client)
    if not facts:
        return ()

    path = _require_db(db_path)
    conn = connect(path)
    try:
        with conn:
            repo = MemoryRepository(conn)
            for fact in facts:
                repo.upsert(
                    profile_id,
                    kind=fact.kind,
                    value=_normalize_value(fact.kind, fact.value),
                    confidence=0.5,
                    source="chat",
                    now=now,
                )
    finally:
        conn.close()
    return facts


def _normalize_value(kind: str, value: str) -> str:
    """把“番禺”补成“番禺区”这类规范写法，避免同一件事存成两条记忆。"""
    text = value.strip()
    if kind != "area":
        return text
    for candidate in (text, f"{text}区", f"{text}市"):
        if district_center(candidate) is not None:
            return candidate
    return text


def memory_brief(
    db_path: Path | str, profile_id: str, *, limit: int = 8
) -> tuple[str, ...]:
    """合成给提示词看的几行偏好。

    来源有两处：user_memory（用户说过的话）和 user_profile.interests（收藏/隐藏累积的权重）。
    两处都为空时返回空元组，提示词里也就不会出现“长期偏好”这一段。
    """
    path = _require_db(db_path)
    conn = connect(path)
    try:
        items = MemoryRepository(conn).list(profile_id, limit=limit)
        profile = ProfileRepository(conn).get(profile_id)
    finally:
        conn.close()

    lines: list[str] = []
    seen: set[str] = set()
    for item in items:
        line = _format_memory(item)
        if line and line not in seen:
            seen.add(line)
            lines.append(line)

    if profile is not None:
        ranked = sorted(profile.interests, key=lambda pair: -pair[1])[:3]
        for tag, weight in ranked:
            if weight <= 0:
                continue
            line = f"兴趣：{tag}（来自收藏/隐藏反馈，权重 {weight:.2f}）"
            if line not in seen:
                seen.add(line)
                lines.append(line)

    return tuple(lines[:limit])


def conversation_summary(db_path: Path | str, session_id: str) -> str | None:
    """读已有的会话摘要（可能没有）。"""
    path = _require_db(db_path)
    conn = connect(path)
    try:
        payload = ChatRepository(conn).summary(session_id)
    finally:
        conn.close()
    return payload["summary"] if payload else None


def refresh_summary(
    db_path: Path | str,
    session_id: str,
    *,
    llm_config: ChatConfig | None,
    client=None,
    keep: int = HISTORY_KEEP,
    batch: int = SUMMARY_BATCH,
) -> str | None:
    """把超出回放窗口的旧消息并进摘要。

    返回新摘要（没有更新时返回 None）。判定条件：
    “总消息数 - 回放窗口 - 已覆盖条数 >= batch”，避免每轮都调一次模型。
    """
    if llm_config is None:
        return None

    path = _require_db(db_path)
    conn = connect(path)
    try:
        repo = ChatRepository(conn)
        messages = repo.all_messages(session_id, limit=400)
        existing = repo.summary(session_id)
    finally:
        conn.close()

    covered = int(existing["covered_count"]) if existing else 0
    cutoff = len(messages) - keep
    if cutoff - covered < batch:
        return None

    chunk = messages[covered:cutoff]
    summary = summarize_conversation(
        chunk,
        previous=existing["summary"] if existing else None,
        llm_config=llm_config,
        client=client,
    )
    if not summary:
        return None

    conn = connect(path)
    try:
        with conn:
            ChatRepository(conn).save_summary(
                session_id, summary, covered_count=cutoff
            )
    finally:
        conn.close()
    return summary


def _format_memory(item: MemoryItem) -> str:
    label = KIND_LABELS.get(item.kind, item.kind)
    value = item.value
    if item.kind == "budget" and value.isdigit():
        value = f"≤{value} 元"
    suffix = f"（提过 {item.hits} 次）" if item.hits > 1 else ""
    return f"{label}：{value}{suffix}"


def _require_db(db_path: Path | str) -> Path:
    path = Path(db_path)
    if not path.exists():
        raise DatabaseNotReadyError(f"数据库不存在：{path}")
    return path
