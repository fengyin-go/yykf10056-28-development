"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    action: str
    remark: str | None = None
    # 停灌代办等跨模块动作通过 context 携带经办人、联号、渠号、水量等字段；
    # 顶层额外字段也会被合并进 context，方便测试和前端直接提交。
    context: dict[str, Any] = Field(default_factory=dict)

    def workflow_context(self) -> dict[str, Any]:
        context = dict(self.context)
        for key, value in self.model_dump(exclude={"action", "remark", "context"}).items():
            context.setdefault(key, value)
        if self.remark and "remark" not in context:
            context["remark"] = self.remark
        return context
