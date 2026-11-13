"""解析缓存：同一句话不重复调用 LLM。

缓存键由“文本 + 标签集合 + 模型名”算出：
- 文本变了要重算；
- 标签库变了（比如新导入了活动）也要重算；
- 换模型也要重算。

进程内缓存，重启即失效。数据量小，暂时不落库。
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from collections.abc import Sequence

from app.llm.schema import ParseResult

MAX_ENTRIES = 256

_CACHE: OrderedDict[str, ParseResult] = OrderedDict()


def make_key(text: str, tags: Sequence[str], model: str) -> str:
    payload = "\u0001".join((text, "|".join(sorted(tags)), model))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def get(key: str) -> ParseResult | None:
    result = _CACHE.get(key)
    if result is not None:
        # 命中后移到末尾，保证常用结果不被先淘汰。
        _CACHE.move_to_end(key)
    return result


def put(key: str, result: ParseResult) -> None:
    _CACHE[key] = result
    _CACHE.move_to_end(key)
    while len(_CACHE) > MAX_ENTRIES:
        _CACHE.popitem(last=False)


def clear() -> None:
    """测试和“换标签库”时清空。"""
    _CACHE.clear()
