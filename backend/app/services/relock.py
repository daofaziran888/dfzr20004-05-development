"""整组改闸领域服务：同向一组过闸申请批量改到目标船闸。

业务约束（与调度现场一致）：

- 调度员圈定同一原船闸、同一航向的一组已确认过闸申请，整组提交改闸。
- 目标船闸按“船闸 + 航向”登记容量，位置按当前/锁定的通行回执实时占用。
- 一艘船在同一船闸同一方向最多持有一份当前通行回执（含锁定凭证）。
- 原船闸锁定的旧位置不能因为改闸尝试而释放，改闸时段与原通行资格冲突时
  该船只能继续持旧证回原船闸候报。
- 已经办成的船再次办理只返回原结果；等候余位的船仍可继续办理（有位置时补上）。
- 航次计划凭改闸结果单编发发船计划，旧证计划标注“需回原闸候报”。
"""
from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta
from typing import Any

from app.store import store

# 内存仓库不是线程安全的；整组办理涉及“查容量-占位置-发回执”多步，
# 用一把模块级锁把一次办理串行化，避免同组请求并发时超卖目标闸位置。
_MUTATION_LOCK = threading.Lock()

ACTIVE_RECEIPT_STATUSES = {"当前", "锁定"}
_WINDOW_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})-(\d{2}:\d{2})")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _next_id(module: str) -> int:
    return max((int(row.get("id", 0)) for row in store.rows(module)), default=0) + 1


def _parse_window(text: Any) -> tuple[datetime, datetime] | None:
    matched = _WINDOW_RE.search(str(text or ""))
    if not matched:
        return None
    day, start_text, end_text = matched.groups()
    start = datetime.strptime(f"{day} {start_text}", "%Y-%m-%d %H:%M")
    end = datetime.strptime(f"{day} {end_text}", "%Y-%m-%d %H:%M")
    if end <= start:
        end += timedelta(days=1)
    return start, end


def _window_start(text: Any) -> str:
    window = _parse_window(text)
    return window[0].strftime("%Y-%m-%d %H:%M") if window else ""


def _window_text(window: tuple[datetime, datetime] | None) -> str:
    if not window:
        return ""
    return f"{window[0].strftime('%H:%M')}-{window[1].strftime('%H:%M')}"


def _overlap(left: Any, right: Any) -> tuple[datetime, datetime] | None:
    one, other = _parse_window(left), _parse_window(right)
    if not one or not other:
        return None
    start, end = max(one[0], other[0]), min(one[1], other[1])
    return (start, end) if start < end else None


def _receipt_by_code(code: Any) -> dict[str, Any] | None:
    if not code:
        return None
    for row in store.rows("passage_receipt"):
        if row.get("回执编号") == code:
            return row
    return None


def _is_locked(receipt: dict[str, Any] | None) -> bool:
    return bool(
        receipt
        and (receipt.get("锁定状态") == "已锁定" or receipt.get("status") == "锁定")
    )


def _active_receipts(lock: str, direction: str, vessel_id: int | None = None) -> list[dict[str, Any]]:
    rows = [
        row for row in store.rows("passage_receipt")
        if row.get("船闸名称") == lock
        and row.get("航向") == direction
        and row.get("status") in ACTIVE_RECEIPT_STATUSES
    ]
    if vessel_id is not None:
        rows = [row for row in rows if row.get("vessel_id") == vessel_id]
    return rows


def _capacity(lock: str, direction: str) -> int | None:
    for row in store.rows("lock_capacity"):
        if (
            row.get("船闸名称") == lock
            and row.get("航向") == direction
            and row.get("status") == "已确认"
        ):
            try:
                return int(row.get("容量"))
            except (TypeError, ValueError):
                return 0
    return None


def _old_receipt(vessel_id: int | None, lock: str, direction: str) -> dict[str, Any] | None:
    """原闸上该船同方向仍在效的通行凭证；锁定凭证优先返回。"""
    if not vessel_id:
        return None
    candidates = _active_receipts(lock, direction, vessel_id)
    if not candidates:
        return None
    return sorted(
        candidates,
        key=lambda row: (bool(_is_locked(row)), int(row.get("id", 0))),
        reverse=True,
    )[0]


def _requests_of(application_id: int) -> list[dict[str, Any]]:
    return [
        row for row in store.rows("relock_request")
        if row.get("application_id") == application_id
    ]


def _vessel_of_booking(booking: dict[str, Any]) -> dict[str, Any] | None:
    voyage = store.find("voyage", booking.get("voyage_id")) if booking.get("voyage_id") else None
    if not voyage or not voyage.get("vessel_id"):
        return None
    return store.find("vessel", voyage["vessel_id"])


def _find_result_for_application(application_id: int) -> dict[str, Any] | None:
    for row in store.rows("relock_result"):
        if row.get("application_id") == application_id:
            return row
    return None


# ── 整组改闸申请 ─────────────────────────────────────────────────────

def create_application(payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """调度员圈定同向一组过闸申请，登记一张整组改闸申请。"""
    booking_ids: list[int] = []
    for value in payload.get("booking_ids") or []:
        try:
            booking_id = int(value)
        except (TypeError, ValueError):
            return None, f"过闸申请编号 {value} 不是有效整数"
        if booking_id not in booking_ids:
            booking_ids.append(booking_id)
    target_lock = str(payload.get("target_lock") or "").strip()
    relock_window = str(payload.get("relock_window") or "").strip()

    if not booking_ids:
        return None, "请先圈定至少一份过闸申请"
    if not target_lock:
        return None, "目标船闸不能为空"
    if _parse_window(relock_window) is None:
        return None, "改闸时段格式应为 YYYY-MM-DD HH:MM-HH:MM"

    bookings: list[dict[str, Any]] = []
    for booking_id in booking_ids:
        booking = store.find("lock_booking", booking_id)
        if booking is None:
            return None, f"过闸申请 {booking_id} 不存在或已归档"
        if booking.get("status") != "已确认":
            return None, f"过闸申请 {booking.get('登记编号') or booking_id} 尚未确认，不能整组改闸"
        bookings.append(booking)

    directions = {str(booking.get("航向") or "") for booking in bookings}
    origin_locks = {str(booking.get("船闸名称") or "") for booking in bookings}
    if len(directions) != 1 or "" in directions:
        return None, "整组改闸只能圈定同一方向的过闸申请"
    if len(origin_locks) != 1 or "" in origin_locks:
        return None, "整组改闸只能圈定同一原船闸的过闸申请"
    direction = directions.pop()
    origin_lock = origin_locks.pop()
    if target_lock == origin_lock:
        return None, "目标船闸不能与原船闸相同"

    capacity = _capacity(target_lock, direction)
    if capacity is None:
        return None, f"目标闸「{target_lock}」未登记{direction}容量，不能办理整组改闸"

    prepared: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    seen_vessels: set[int] = set()
    for booking in bookings:
        vessel = _vessel_of_booking(booking)
        if vessel is None:
            return None, f"过闸申请 {booking.get('登记编号') or booking.get('id')} 未关联船舶，不能整组改闸"
        vessel_id = int(vessel.get("id"))
        if vessel_id in seen_vessels:
            return None, f"船舶「{vessel.get('船名')}」在同一次整组改闸中重复出现"
        seen_vessels.add(vessel_id)
        prepared.append((booking, vessel, store.find("voyage", booking.get("voyage_id"))))

    with _MUTATION_LOCK:
        application_id = _next_id("relock_application")
        application = {
            "id": application_id,
            "status": "待办理",
            "pending": True,
            "abnormal": False,
            "申请编号": f"ZGSQ-{datetime.now().year}-{application_id:03d}",
            "原船闸": origin_lock,
            "目标船闸": target_lock,
            "航向": direction,
            "改闸时段": relock_window,
            "申请船数": len(prepared),
            "结果单号": None,
            "登记编号": f"RELO-{application_id:04d}",
            "负责人": str(payload.get("owner") or "调度员"),
            "生效版本": "v1.0",
            "备注说明": str(payload.get("remark") or f"{origin_lock}{direction}整组改闸至{target_lock}"),
        }
        store.rows("relock_application").append(application)

        for booking, vessel, voyage in prepared:
            old_receipt = _old_receipt(vessel.get("id"), origin_lock, direction)
            request_id = _next_id("relock_request")
            request = {
                "id": request_id,
                "status": "待办理",
                "pending": True,
                "abnormal": False,
                "application_id": application_id,
                "booking_id": booking.get("id"),
                "voyage_id": booking.get("voyage_id"),
                "vessel_id": vessel.get("id"),
                "船号": vessel.get("船名", "—"),
                "航次编号": voyage.get("航次编号", "—") if voyage else "—",
                "原船闸": origin_lock,
                "目标船闸": target_lock,
                "航向": direction,
                "原回执编号": old_receipt.get("回执编号", "") if old_receipt else "",
                "原通行时段": old_receipt.get("通行时段", "") if old_receipt else "",
                "改闸时段": relock_window,
                "新回执编号": "",
                "可发船时刻": _window_start(old_receipt.get("通行时段")) if old_receipt else "",
                "需回原闸候报": True,
                "结果单号": None,
                "结果说明": "",
                "最近办理时间": "",
            }
            store.rows("relock_request").append(request)

        # 返回时带上已解析的航次编号，便于圈选后直接核对。
        application["requests"] = _requests_of(application_id)
        for item in application["requests"]:
            voyage = store.find("voyage", item.get("voyage_id")) if item.get("voyage_id") else None
            item["航次编号"] = voyage.get("航次编号", "—") if voyage else item.get("航次编号", "—")
        return application, f"整组改闸申请 {application['申请编号']} 已登记，待调度办理"


# ── 办理整组改闸 ─────────────────────────────────────────────────────

def _get_or_create_result(application: dict[str, Any]) -> dict[str, Any]:
    existing = _find_result_for_application(int(application["id"]))
    if existing:
        return existing
    result_id = _next_id("relock_result")
    result = {
        "id": result_id,
        "status": "已出具",
        "pending": False,
        "abnormal": False,
        "结果单号": f"RELO-R-{result_id:04d}",
        "application_id": application["id"],
        "申请编号": application.get("申请编号", ""),
        "原船闸": application.get("原船闸", ""),
        "目标船闸": application.get("目标船闸", ""),
        "航向": application.get("航向", ""),
        "改闸时段": application.get("改闸时段", ""),
        "容量": _capacity(application.get("目标船闸", ""), application.get("航向", "")) or 0,
        "已用位": 0,
        "成功数": 0,
        "等候数": 0,
        "受阻数": 0,
        "办理次数": 0,
        "出具时间": "",
        "登记编号": f"RELOR-{result_id:04d}",
        "负责人": application.get("负责人", "调度员"),
        "生效版本": "v1.0",
        "备注说明": f"{application.get('申请编号')} 整组改闸结果单",
    }
    store.rows("relock_result").append(result)
    application["结果单号"] = result["id"]
    return result


def _issue_receipt(
    application: dict[str, Any],
    result: dict[str, Any],
    request: dict[str, Any],
) -> dict[str, Any]:
    receipt_id = _next_id("passage_receipt")
    receipt = {
        "id": receipt_id,
        "status": "当前",
        "pending": False,
        "abnormal": False,
        "vessel_id": request.get("vessel_id"),
        "voyage_id": request.get("voyage_id"),
        "booking_id": request.get("booking_id"),
        "船号": request.get("船号"),
        "船闸名称": application.get("目标船闸"),
        "航向": application.get("航向"),
        "通行时段": application.get("改闸时段"),
        "回执编号": f"RCPT-{receipt_id:04d}",
        "锁定状态": "未锁定",
        "来源": "整组改闸结果单",
        "结果单号": result["结果单号"],
        "原回执编号": request.get("原回执编号", ""),
        "登记编号": f"PASS-{receipt_id:04d}",
        "负责人": application.get("负责人", "调度员"),
        "生效版本": "v1.0",
        "备注说明": f"{result['结果单号']} 整组改闸取得目标闸位置",
    }
    store.rows("passage_receipt").append(receipt)
    return receipt


def _evaluate_request(
    application: dict[str, Any],
    result: dict[str, Any],
    request: dict[str, Any],
) -> None:
    request["结果单号"] = result["id"]
    request["最近办理时间"] = _now()

    old_receipt = _receipt_by_code(request.get("原回执编号"))
    if old_receipt is None and request.get("vessel_id"):
        old_receipt = _old_receipt(
            request["vessel_id"], application.get("原船闸", ""), application.get("航向", ""))
        if old_receipt:
            request["原回执编号"] = old_receipt.get("回执编号", "")
            request["原通行时段"] = old_receipt.get("通行时段", "")

    # 1) 旧证被原船闸锁定：位置不能释放，改闸时段与原通行资格冲突的必须回原闸候报。
    if _is_locked(old_receipt):
        overlap = _overlap(old_receipt.get("通行时段"), application.get("改闸时段"))
        conflict = f"，改闸时段与原通行资格冲突（重叠 {_window_text(overlap)}）" if overlap else ""
        request.update({
            "status": "原闸锁定",
            "新回执编号": "",
            "可发船时刻": _window_start(old_receipt.get("通行时段")),
            "需回原闸候报": True,
            "结果说明": (
                f"原船闸锁定凭证 {old_receipt.get('回执编号')} 不能因改闸尝试而释放"
                f"{conflict}，须回原船闸候报"
            ),
        })
        _trace_booking(request, result, "原闸锁定")
        return

    # 2) 同一船、同一船闸、同一方向最多一份当前回执：目标闸已有当前凭证则不能再发。
    existing = _active_receipts(
        application.get("目标船闸", ""), application.get("航向", ""), request.get("vessel_id"))
    if existing:
        request.update({
            "status": "回执冲突",
            "新回执编号": "",
            "可发船时刻": _window_start(old_receipt.get("通行时段")) if old_receipt else "",
            "需回原闸候报": bool(old_receipt),
            "结果说明": (
                f"该船在目标闸同方向已持有当前通行回执 {existing[0].get('回执编号')}，"
                "不得再发第二份；沿用原凭证"
            ),
        })
        _trace_booking(request, result, "回执冲突")
        return

    capacity = _capacity(application.get("目标船闸", ""), application.get("航向", "")) or 0
    occupied = len(_active_receipts(application.get("目标船闸", ""), application.get("航向", "")))

    # 3) 目标闸位置不足：本次先等候，旧证仍然有效，继续办理时按顺序补位。
    if occupied >= capacity:
        request.update({
            "status": "等候余位",
            "新回执编号": "",
            "可发船时刻": _window_start(old_receipt.get("通行时段")) if old_receipt else "",
            "需回原闸候报": bool(old_receipt),
            "结果说明": (
                f"目标闸{application.get('航向')}仅 {capacity} 个位置，当前已占满；"
                "本次改闸等候，仍凭原证回原船闸候报"
            ),
        })
        _trace_booking(request, result, "等候余位")
        return

    # 4) 改闸成功：发目标闸新回执，未锁定的旧回执随改闸失效释放。
    receipt = _issue_receipt(application, result, request)
    if old_receipt is not None:
        old_receipt["status"] = "已失效"
        old_receipt["pending"] = False
        old_receipt["备注说明"] = f"{result['结果单号']} 整组改闸成功，原位置释放"
        old_receipt["失效原因"] = f"{result['结果单号']} 整组改闸"
    request.update({
        "status": "已办成",
        "新回执编号": receipt["回执编号"],
        "可发船时刻": _window_start(application.get("改闸时段")),
        "需回原闸候报": False,
        "结果说明": "整组改闸成功，已取得目标闸通行回执，凭新证编发船计划",
    })
    _trace_booking(request, result, "已办成")


def _trace_booking(request: dict[str, Any], result: dict[str, Any], outcome: str) -> None:
    booking = store.find("lock_booking", request.get("booking_id"))
    if booking is None:
        return
    booking["改闸结果单号"] = result["结果单号"]
    booking["改闸状态"] = outcome
    if outcome == "已办成":
        booking["改闸后通行时段"] = result.get("改闸时段")


def _refresh_result(result: dict[str, Any], application: dict[str, Any]) -> list[dict[str, Any]]:
    requests = _requests_of(int(application["id"]))
    result["成功数"] = sum(1 for row in requests if row.get("status") == "已办成")
    result["等候数"] = sum(1 for row in requests if row.get("status") == "等候余位")
    result["受阻数"] = sum(
        1 for row in requests if row.get("status") in {"原闸锁定", "回执冲突"})
    # 已用位 = 本结果单实际占住的目标闸位置；目标闸整体占用另由台账单独给出。
    result["已用位"] = result["成功数"]
    result["abnormal"] = result["受阻数"] > 0 or result["等候数"] > 0
    application["abnormal"] = result["abnormal"]
    application["结果单号"] = result["id"]
    application["status"] = "已完成" if result["成功数"] == len(requests) else "办理中"
    application["pending"] = application["status"] != "已完成"
    return requests


def _lines(application: dict[str, Any], result: dict[str, Any]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    ordered = sorted(_requests_of(int(application["id"])), key=lambda row: int(row["id"]))
    for index, request in enumerate(ordered, start=1):
        voyage = store.find("voyage", request.get("voyage_id")) if request.get("voyage_id") else None
        voyage_no = (voyage.get("航次编号") if voyage else None) or request.get("航次编号") or "—"
        lines.append({
            "序号": index,
            "请求id": request.get("id"),
            "船号": request.get("船号"),
            "vessel_id": request.get("vessel_id"),
            "voyage_id": request.get("voyage_id"),
            "航次编号": voyage_no,
            "原船闸": request.get("原船闸"),
            "原回执编号": request.get("原回执编号"),
            "原通行时段": request.get("原通行时段"),
            "目标船闸": request.get("目标船闸"),
            "改闸时段": request.get("改闸时段"),
            "新回执编号": request.get("新回执编号", ""),
            "结果": request.get("status"),
            "说明": request.get("结果说明", ""),
            "可发船时刻": request.get("可发船时刻", ""),
            "需回原闸候报": bool(request.get("需回原闸候报")),
            "结果单号": result.get("结果单号"),
            "最近办理时间": request.get("最近办理时间", ""),
        })
    return lines


def _result_payload(result: dict[str, Any], application: dict[str, Any]) -> dict[str, Any]:
    return {
        **result,
        "application_status": application.get("status"),
        "lines": _lines(application, result),
    }


def process_application(application_id: int) -> tuple[dict[str, Any] | None, str]:
    """办理整组改闸：容量内逐船发新证，锁定的旧证保持锁定，余船等候。"""
    with _MUTATION_LOCK:
        application = store.find("relock_application", application_id)
        if application is None:
            return None, f"整组改闸申请 {application_id} 不存在或已归档"
        result = _get_or_create_result(application)
        actionable = [
            row for row in _requests_of(application_id)
            if row.get("status") != "已办成"
        ]
        if not actionable:
            _refresh_result(result, application)
            return (
                _result_payload(result, application),
                f"整组改闸已全部办成，仅可查询原结果单 {result['结果单号']}",
            )

        result["办理次数"] = int(result.get("办理次数") or 0) + 1
        result["出具时间"] = _now()
        for request in sorted(actionable, key=lambda row: int(row["id"])):
            _evaluate_request(application, result, request)

        requests = _refresh_result(result, application)
        done = result["成功数"]
        waiting = result["等候数"]
        blocked = result["受阻数"]
        return (
            _result_payload(result, application),
            f"改闸结果单 {result['结果单号']} 已出具：成功 {done} 艘，"
            f"等候 {waiting} 艘，原闸锁定 {blocked} 艘（共 {len(requests)} 艘）",
        )


# ── 结果单查询 ───────────────────────────────────────────────────────

def list_applications(status: str | None = None, keyword: str | None = None) -> list[dict[str, Any]]:
    rows = list(store.rows("relock_application"))
    if status:
        rows = [row for row in rows if row.get("status") == status]
    if keyword:
        rows = [
            row for row in rows
            if keyword.casefold() in str(row.get("申请编号", "")).casefold()
        ]
    return [{**row, "requests": _requests_of(int(row["id"]))} for row in rows]


def get_application(application_id: int) -> dict[str, Any] | None:
    application = store.find("relock_application", application_id)
    if application is None:
        return None
    result = _find_result_for_application(application_id)
    return {
        **application,
        "requests": _requests_of(application_id),
        "result": _result_payload(result, application) if result else None,
    }


def list_results() -> list[dict[str, Any]]:
    return [dict(row) for row in store.rows("relock_result")]


def get_result(result_id: int) -> dict[str, Any] | None:
    result = store.find("relock_result", result_id)
    if result is None:
        return None
    application = store.find("relock_application", result.get("application_id"))
    if application is None:
        return None
    return _result_payload(result, application)


def vessel_result(result_id: int, vessel_id: int) -> dict[str, Any] | None:
    """单船查询：已经办成的船再次提交时仍返回第一次的结果。"""
    result = store.find("relock_result", result_id)
    if result is None:
        return None
    application = store.find("relock_application", result.get("application_id"))
    if application is None:
        return None
    line = next(
        (item for item in _lines(application, result) if item.get("vessel_id") == vessel_id),
        None,
    )
    if line is None:
        return None
    plan = next(
        (
            dict(row) for row in store.rows("sailing_plan")
            if row.get("relock_result_id") == result_id and row.get("vessel_id") == vessel_id
        ),
        None,
    )
    return {
        "found": True,
        "result_id": result_id,
        "结果单号": result.get("结果单号"),
        "line": line,
        "plan": plan,
    }


# ── 发船计划 ─────────────────────────────────────────────────────────

def _plan_for_vessel(result_id: int, vessel_id: int) -> dict[str, Any] | None:
    for row in store.rows("sailing_plan"):
        if row.get("relock_result_id") == result_id and row.get("vessel_id") == vessel_id:
            return row
    return None


def _credential_for_line(
    result: dict[str, Any],
    line: dict[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    """返回该条结果当前可用的凭证与凭证类型。"""
    if line.get("结果") == "已办成":
        receipt = _receipt_by_code(line.get("新回执编号"))
        if receipt and receipt.get("status") in ACTIVE_RECEIPT_STATUSES:
            return receipt, "新证"
        return None, ""
    receipt = _receipt_by_code(line.get("原回执编号"))
    if receipt and receipt.get("status") in ACTIVE_RECEIPT_STATUSES:
        return receipt, "旧证"
    return None, ""


def sailing_check(result_id: int) -> dict[str, Any] | None:
    """逐条核对凭新旧凭证可发船的时刻，并列出仍需回原船闸候报的船。"""
    result = store.find("relock_result", result_id)
    if result is None:
        return None
    application = store.find("relock_application", result.get("application_id"))
    if application is None:
        return None

    lines = _lines(application, result)
    new_side: list[dict[str, Any]] = []
    old_side: list[dict[str, Any]] = []
    report_vessels: list[str] = []
    plan_count: dict[str, int] = {"新证": 0, "旧证": 0}

    for line in lines:
        receipt, credential = _credential_for_line(result, line)
        plan = _plan_for_vessel(result_id, int(line["vessel_id"]))
        if plan:
            plan_count[plan.get("凭证类型", "旧证")] = plan_count.get(plan.get("凭证类型", "旧证"), 0) + 1
        entry = {
            "船号": line["船号"],
            "vessel_id": line["vessel_id"],
            "结果": line["结果"],
            "凭证类型": credential or "—",
            "凭证编号": receipt.get("回执编号", "") if receipt else "",
            "通行时段": receipt.get("通行时段", "") if receipt else "",
            "可发船时刻": _window_start(receipt.get("通行时段")) if receipt else "",
            "可发船": receipt is not None,
            "需回原闸候报": bool(line["需回原闸候报"]),
            "计划编号": plan.get("计划编号") if plan else "",
        }
        line["凭证类型"] = entry["凭证类型"]
        line["凭证编号"] = entry["凭证编号"]
        line["可发船"] = entry["可发船"]
        line["计划编号"] = entry["计划编号"]

        if credential == "新证":
            new_side.append(entry)
        elif credential == "旧证":
            old_side.append(entry)
            report_vessels.append(line["船号"])
        elif line["需回原闸候报"]:
            report_vessels.append(line["船号"])

    return {
        "found": True,
        "result_id": result_id,
        "结果单号": result.get("结果单号"),
        "application_id": application.get("id"),
        "申请编号": application.get("申请编号"),
        "原船闸": result.get("原船闸"),
        "目标船闸": result.get("目标船闸"),
        "航向": result.get("航向"),
        "改闸时段": result.get("改闸时段"),
        "容量": result.get("容量"),
        "已用位": result.get("已用位", 0),
        "目标闸占用": len(_active_receipts(result.get("目标船闸", ""), result.get("航向", ""))),
        "new_side": {
            "凭证类型": "新证",
            "可发船数": len(new_side),
            "已编发计划数": plan_count.get("新证", 0),
            "船只": [item["船号"] for item in new_side],
        },
        "old_side": {
            "凭证类型": "旧证",
            "可发船数": len(old_side),
            "已编发计划数": plan_count.get("旧证", 0),
            "船只": [item["船号"] for item in old_side],
        },
        "需回原闸候报": report_vessels,
        "lines": lines,
    }


def issue_sailing_plan(
    result_id: int,
    vessel_id: int,
    credential: str | None = None,
) -> tuple[dict[str, Any] | None, str, bool]:
    """凭改闸结果单编发船计划；新证与旧证分别编发，同船同结果单只发一次。"""
    with _MUTATION_LOCK:
        result = store.find("relock_result", result_id)
        if result is None:
            return None, f"改闸结果单 {result_id} 不存在或已出具失败", False
        application = store.find("relock_application", result.get("application_id"))
        if application is None:
            return None, "改闸结果单未关联有效申请", False
        line = next(
            (item for item in _lines(application, result) if item.get("vessel_id") == vessel_id),
            None,
        )
        if line is None:
            return None, f"船舶 {vessel_id} 不在结果单 {result.get('结果单号')} 内", False

        existing = _plan_for_vessel(result_id, vessel_id)
        if existing is not None:
            return existing, (
                f"该船已凭结果单 {result.get('结果单号')} 编发计划 {existing.get('计划编号')}，返回原计划"
            ), True

        receipt, available = _credential_for_line(result, line)
        if receipt is None:
            return None, f"船舶「{line['船号']}」当前没有可用的新旧通行凭证，暂不能编发船计划", False
        if credential and str(credential).strip() not in {"", available}:
            return None, (
                f"船舶「{line['船号']}」当前只能用{available}编发计划，"
                f"不能使用{credential}"
            ), False

        voyage = store.find("voyage", line.get("voyage_id"))
        if voyage is None:
            return None, f"船舶「{line['船号']}」的结果未关联航次，不能编发船计划", False
        bound_result = voyage.get("relock_result_id")
        if bound_result and int(bound_result) != result_id:
            return None, (
                f"航次 {voyage.get('航次编号')} 已凭改闸结果单 {bound_result} 编发计划，"
                "不能重复挂靠其他结果单"
            ), False

        plan_id = _next_id("sailing_plan")
        plan = {
            "id": plan_id,
            "status": "已编发",
            "pending": False,
            "abnormal": bool(line["需回原闸候报"]),
            "relock_result_id": result_id,
            "结果单号": result.get("结果单号"),
            "application_id": application.get("id"),
            "vessel_id": vessel_id,
            "voyage_id": voyage.get("id"),
            "船号": line["船号"],
            "航次编号": voyage.get("航次编号", "—"),
            "凭证类型": available,
            "凭证编号": receipt.get("回执编号"),
            "通行时段": receipt.get("通行时段"),
            "可发船时刻": _window_start(receipt.get("通行时段")),
            "需回原闸候报": bool(line["需回原闸候报"]),
            "计划编号": f"SAIL-{plan_id:04d}",
            "登记编号": f"SAIL-{plan_id:04d}",
            "负责人": application.get("负责人", "调度员"),
            "生效版本": "v1.0",
            "备注说明": (
                f"凭{result.get('结果单号')}{available}编发"
                + ("；旧证仍有效，需回原闸候报" if line["需回原闸候报"] else "")
            ),
        }
        store.rows("sailing_plan").append(plan)
        voyage["relock_result_id"] = result_id
        voyage["relock_result_no"] = result.get("结果单号")
        return plan, (
            f"已凭{available} {receipt.get('回执编号')} 为「{line['船号']}」"
            f"编发船计划 {plan['计划编号']}"
        ), True


def list_sailing_plans(result_id: int | None = None) -> list[dict[str, Any]]:
    rows = list(store.rows("sailing_plan"))
    if result_id is not None:
        rows = [row for row in rows if row.get("relock_result_id") == result_id]
    return [dict(row) for row in rows]


def list_receipts(lock: str | None = None, direction: str | None = None) -> list[dict[str, Any]]:
    rows = [dict(row) for row in store.rows("passage_receipt")]
    if lock:
        rows = [row for row in rows if row.get("船闸名称") == lock]
    if direction:
        rows = [row for row in rows if row.get("航向") == direction]
    return rows


def list_capacities() -> list[dict[str, Any]]:
    return [
        dict(row) for row in store.rows("lock_capacity")
        if row.get("status") == "已确认"
    ]


def upsert_capacity(lock: str, direction: str, capacity: int) -> dict[str, Any]:
    """登记或调整目标闸某方向的容量（闸室调度调整）。"""
    lock = str(lock or "").strip()
    direction = str(direction or "").strip()
    if not lock or not direction:
        raise ValueError("船闸名称和航向不能为空")
    if int(capacity) < 0:
        raise ValueError("容量不能为负数")
    with _MUTATION_LOCK:
        for row in store.rows("lock_capacity"):
            if (row.get("船闸名称") == lock and row.get("航向") == direction
                    and row.get("status") == "已确认"):
                row["容量"] = int(capacity)
                return dict(row)
        row_id = _next_id("lock_capacity")
        row = {
            "id": row_id,
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "船闸名称": lock,
            "航向": direction,
            "容量": int(capacity),
            "登记编号": f"CAPA-{row_id:04d}",
            "负责人": "调度员",
            "生效版本": "v1.0",
            "备注说明": f"{lock}{direction}闸室容量",
        }
        store.rows("lock_capacity").append(row)
        return dict(row)


def register_receipt(
    vessel_id: int,
    lock: str,
    direction: str,
    window: str,
    *,
    locked: bool = False,
    voyage_id: int | None = None,
    booking_id: int | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """登记旧通行凭证（历史导入/船闸临时锁定）。

    同一船、同一船闸、同一方向只允许一份当前（当前或锁定）回执。
    """
    vessel = store.find("vessel", vessel_id)
    if vessel is None:
        return None, f"船舶 {vessel_id} 不存在或已归档"
    if _parse_window(window) is None:
        return None, "通行时段格式应为 YYYY-MM-DD HH:MM-HH:MM"
    lock = str(lock or "").strip()
    direction = str(direction or "").strip()
    if not lock or not direction:
        return None, "船闸名称和航向不能为空"
    with _MUTATION_LOCK:
        existing = _active_receipts(lock, direction, vessel_id)
        if existing:
            return None, (
                f"船舶「{vessel.get('船名')}」在{lock}{direction}已持有当前通行回执 "
                f"{existing[0].get('回执编号')}，同一船闸同一方向最多一份"
            )
        receipt_id = _next_id("passage_receipt")
        receipt = {
            "id": receipt_id,
            "status": "锁定" if locked else "当前",
            "pending": False,
            "abnormal": False,
            "vessel_id": vessel_id,
            "voyage_id": voyage_id,
            "booking_id": booking_id,
            "船号": vessel.get("船名"),
            "船闸名称": lock,
            "航向": direction,
            "通行时段": window,
            "回执编号": f"RCPT-{receipt_id:04d}",
            "锁定状态": "已锁定" if locked else "未锁定",
            "来源": "历史凭证登记",
            "登记编号": f"PASS-{receipt_id:04d}",
            "负责人": vessel.get("负责人", "调度员"),
            "生效版本": "v1.0",
            "备注说明": "船闸临时锁定" if locked else "历史通行凭证",
        }
        store.rows("passage_receipt").append(receipt)
        return receipt, f"已登记通行回执 {receipt['回执编号']}"
