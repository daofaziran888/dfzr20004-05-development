"""整组改闸路由：同向一组过闸申请批量改闸、出具结果单、凭结果单编发船计划。

走的是过闸排班的专用入口，不占用通用 `/{module}` 资源路由，
避免把“按船号逐一办理”的旧入口和“整组改闸”混在一起。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import (
    ActionResult,
    LockCapacityPayload,
    PassageReceiptPayload,
    RelockApplicationPayload,
    SailingPlanPayload,
)
from app.services import relock

router = APIRouter(prefix="/api/relock", tags=["整组改闸"])


@router.get("/capacities")
def list_capacities() -> dict[str, Any]:
    """目标闸容量按船闸+航向登记，位置占用由通行回执实时计算。"""
    return {"items": relock.list_capacities()}


@router.post("/capacities", response_model=ActionResult)
def set_capacity(payload: LockCapacityPayload) -> ActionResult:
    try:
        entry = relock.upsert_capacity(payload.lock, payload.direction, payload.capacity)
    except ValueError as error:
        return ActionResult(ok=False, message=str(error))
    return ActionResult(ok=True, message="目标闸容量已登记", entry=entry)


@router.post("/receipts", response_model=ActionResult)
def register_receipt(payload: PassageReceiptPayload) -> ActionResult:
    entry, message = relock.register_receipt(
        payload.vessel_id, payload.lock, payload.direction, payload.window,
        locked=payload.locked, voyage_id=payload.voyage_id, booking_id=payload.booking_id,
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/applications")
def list_applications(
    status: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
) -> dict[str, Any]:
    items = relock.list_applications(status=status, keyword=keyword)
    return {"items": items, "total": len(items)}


@router.get("/receipts")
def list_receipts(
    lock: str | None = Query(default=None),
    direction: str | None = Query(default=None),
) -> dict[str, Any]:
    """通行回执台账：当前/锁定凭证由整组改闸与历史登记共同维护。"""
    items = relock.list_receipts(lock, direction)
    return {"items": items, "total": len(items)}


@router.post("/applications", response_model=ActionResult)
def create_application(payload: RelockApplicationPayload) -> ActionResult:
    entry, message = relock.create_application(payload.model_dump())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/applications/{application_id}")
def get_application(application_id: int) -> dict[str, Any]:
    application = relock.get_application(application_id)
    if application is None:
        raise HTTPException(status_code=404, detail=f"整组改闸申请 {application_id} 不存在或已归档")
    return application


@router.post("/applications/{application_id}/process", response_model=ActionResult)
def process_application(application_id: int) -> ActionResult:
    """办理整组改闸：容量内发新证，锁定的旧证保持锁定，余船继续等候。"""
    result, message = relock.process_application(application_id)
    return ActionResult(ok=result is not None, message=message, entry=result)


@router.get("/results")
def list_results() -> dict[str, Any]:
    items = relock.list_results()
    return {"items": items, "total": len(items)}


@router.get("/results/{result_id}")
def get_result(result_id: int) -> dict[str, Any]:
    result = relock.get_result(result_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"改闸结果单 {result_id} 不存在")
    return result


@router.get("/results/{result_id}/sailing-check")
def sailing_check(result_id: int) -> dict[str, Any]:
    """逐条核对新旧凭证可发船的时刻，并列出仍需回原船闸候报的船。"""
    check = relock.sailing_check(result_id)
    if check is None:
        raise HTTPException(status_code=404, detail=f"改闸结果单 {result_id} 不存在")
    return check


@router.get("/results/{result_id}/vessel/{vessel_id}")
def vessel_result(result_id: int, vessel_id: int) -> dict[str, Any]:
    """单船查询：已办成的船再次提交时只返回第一次的结果。"""
    outcome = relock.vessel_result(result_id, vessel_id)
    if outcome is None:
        raise HTTPException(status_code=404, detail="结果单中没有该船的办理记录")
    return outcome


@router.post("/results/{result_id}/sailing-plans", response_model=ActionResult)
def issue_sailing_plan(result_id: int, payload: SailingPlanPayload) -> ActionResult:
    """凭结果单编发船计划；新证与旧证分别按各自凭证编发。"""
    plan, message, _created = relock.issue_sailing_plan(
        result_id, payload.vessel_id, payload.credential)
    return ActionResult(ok=plan is not None, message=message, entry=plan)


@router.get("/sailing-plans")
def list_sailing_plans(result_id: int | None = Query(default=None)) -> dict[str, Any]:
    items = relock.list_sailing_plans(result_id)
    return {"items": items, "total": len(items)}
