"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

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
    action: str
    remark: str | None = None


class RelockApplicationPayload(BaseModel):
    booking_ids: list[int] = Field(default_factory=list)
    target_lock: str
    relock_window: str
    owner: str | None = None
    remark: str | None = None


class SailingPlanPayload(BaseModel):
    vessel_id: int
    credential: str | None = None


class LockCapacityPayload(BaseModel):
    lock: str
    direction: str
    capacity: int


class PassageReceiptPayload(BaseModel):
    vessel_id: int
    lock: str
    direction: str
    window: str
    locked: bool = False
    voyage_id: int | None = None
    booking_id: int | None = None
