"""自然语言入口的编排：/parse 与 /extract。

这一层负责回答两个问题：
1. 现在能不能用 LLM？（看开关和密钥）
2. 用哪个标签库、哪个时区？

解析和抽取本身都在 app/llm/ 里，方便单测时注入假客户端。
"""

from __future__ import annotations

from fastapi import HTTPException

from app.api.schemas import (
    ExtractedEventOut,
    ExtractRequest,
    ExtractResponse,
    ParsedQueryOut,
    ParseRequest,
    ParseResponse,
)
from app.application.catalog import list_tags
from app.application.social import clean_share_text
from app.config import Settings
from app.llm.extract import extract_event_from_text
from app.llm.query import parse_query_text
from app.llm.settings import chat_config_from_settings


def build_llm_config(settings: Settings):
    """兼容旧调用：真正的构造逻辑在 app.llm.settings。"""
    return chat_config_from_settings(settings)


def parse_text(settings: Settings, request: ParseRequest) -> ParseResponse:
    tags = [summary.tag for summary in list_tags(settings.database_path)]
    result = parse_query_text(
        request.text,
        tags=tags,
        llm_config=build_llm_config(settings),
    )
    return ParseResponse(
        source=result.source,
        query=ParsedQueryOut(**result.query.model_dump()),
        warnings=list(result.warnings),
    )


def extract_text(settings: Settings, request: ExtractRequest) -> ExtractResponse:
    config = build_llm_config(settings)
    if config is None:
        raise HTTPException(
            status_code=503,
            detail="未启用 LLM：请设置 AROUNDME_ENABLE_LLM=true 和 AROUNDME_LLM_API_KEY",
        )

    result = extract_event_from_text(
        clean_share_text(request.text),
        llm_config=config,
        default_timezone=settings.city.timezone,
    )
    return ExtractResponse(
        source="llm",
        event=ExtractedEventOut(**result.event.model_dump()),
        warnings=list(result.warnings),
    )
