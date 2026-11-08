"""领域层异常。

领域层不依赖 Web 框架和数据库；业务规则不满足时，统一抛这里的异常。
"""

from __future__ import annotations


class DomainError(Exception):
    """所有领域异常的基类。"""


class DomainValidationError(DomainError):
    """输入不符合业务规则。

    field 指出是哪个字段出了问题，方便上层转换成用户可读的提示。
    """

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")
