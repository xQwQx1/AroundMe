"""LLM 层异常。"""

from __future__ import annotations


class LlmError(RuntimeError):
    """调用 LLM 失败：网络、超时、非 200、返回格式不对。"""
