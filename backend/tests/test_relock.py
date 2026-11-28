"""整组改闸业务链路测试：同向批量改闸、容量、锁定凭证与发船计划。

覆盖调度现场的关键约束：
- 只能圈定同一原船闸、同一方向的已确认申请；
- 目标闸位置不足时先等候，锁定的旧凭证不能因改闸尝试释放；
- 同一船同一船闸同一方向最多一份当前通行回执；
- 已办成的船再次提交只返回原结果，等候的船仍可继续办理；
- 航次计划凭结果单编发船计划，新旧凭证分别可发船，并列出需回原闸候报的船。
"""
from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

_SEQ = {"value": 0}


def _unique(prefix: str) -> str:
    _SEQ["value"] += 1
    return f"{prefix}{_SEQ['value']:02d}"


def _post(path: str, payload: dict) -> dict:
    resp = client.post(path, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _get(path: str) -> dict:
    resp = client.get(path)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _create_vessel(name: str) -> int:
    data = _post("/api/vessel", {"values": {
        "船名": name, "船舶类型": "散货船", "载重吨位": "3000吨",
    }})
    assert data["ok"], data
    return int(data["entry"]["id"])


def _create_voyage(vessel_id: int, no: str) -> int:
    route = _post("/api/route", {"values": {
        "起点港": f"{no}起", "终点港": f"{no}终", "航程公里": "300公里",
    }})
    assert route["ok"], route
    data = _post("/api/voyage", {"values": {
        "航次编号": no, "计划开航": "2026-12-01", "预计到达": "2026-12-05",
        "vessel_id": vessel_id, "route_id": int(route["entry"]["id"]),
    }})
    assert data["ok"], data
    return int(data["entry"]["id"])


def _create_booking(voyage_id: int, lock: str, direction: str, window: str) -> int:
    data = _post("/api/lock_booking", {"values": {
        "船闸名称": lock, "航向": direction,
        "申请通过时间": window[:10], "通行时段": window, "voyage_id": voyage_id,
    }})
    assert data["ok"], data
    booking_id = int(data["entry"]["id"])
    action = _post(f"/api/lock_booking/{booking_id}/actions", {"action": "申报过闸"})
    assert action["ok"] and action["entry"]["status"] == "已确认", action
    return booking_id


def _register_receipt(vessel_id: int, voyage_id: int, lock: str, direction: str,
                      window: str, *, locked: bool = False) -> dict:
    return _post("/api/relock/receipts", {
        "vessel_id": vessel_id, "voyage_id": voyage_id, "lock": lock,
        "direction": direction, "window": window, "locked": locked,
    })


def _set_capacity(lock: str, direction: str, capacity: int) -> dict:
    return _post("/api/relock/capacities", {
        "lock": lock, "direction": direction, "capacity": capacity,
    })


def _make_fleet(count: int, *, direction: str = "上行", window: str = "2026-12-08 08:00-12:00",
                locked: bool = False) -> tuple[str, list[dict]]:
    """建一组同向申请，每艘船在原闸都有当前（或锁定）旧证。"""
    lock = f"{_unique('原闸')}"
    fleet: list[dict] = []
    for _ in range(count):
        vessel_id = _create_vessel(_unique("测试船"))
        voyage_id = _create_voyage(vessel_id, _unique("TEST-RELO-"))
        booking_id = _create_booking(voyage_id, lock, direction, window)
        receipt = _register_receipt(
            vessel_id, voyage_id, lock, direction, window, locked=locked)
        assert receipt["ok"], receipt
        fleet.append({
            "vessel_id": vessel_id, "voyage_id": voyage_id,
            "booking_id": booking_id, "receipt": receipt["entry"],
        })
    return lock, fleet


def _apply(lock: str, fleet: list[dict], target: str, window: str) -> dict:
    data = _post("/api/relock/applications", {
        "booking_ids": [item["booking_id"] for item in fleet],
        "target_lock": target,
        "relock_window": window,
    })
    assert data["ok"], data
    return data["entry"]


# ── 建组与校验 ───────────────────────────────────────────────────────

def test_batch_application_requires_same_direction_and_origin():
    lock_a, fleet_a = _make_fleet(2, direction="上行")
    lock_b, fleet_b = _make_fleet(1, direction="下行")
    target = _unique("目标闸")
    _set_capacity(target, "上行", 2)

    mixed = _post("/api/relock/applications", {
        "booking_ids": [fleet_a[0]["booking_id"], fleet_b[0]["booking_id"]],
        "target_lock": target, "relock_window": "2026-12-08 08:00-12:00",
    })
    assert not mixed["ok"] and "同一方向" in mixed["message"]

    other_origin = _make_fleet(1, direction="上行")[1]
    cross = _post("/api/relock/applications", {
        "booking_ids": [fleet_a[0]["booking_id"], other_origin[0]["booking_id"]],
        "target_lock": target, "relock_window": "2026-12-08 08:00-12:00",
    })
    assert not cross["ok"] and "同一原船闸" in cross["message"]

    ok = _post("/api/relock/applications", {
        "booking_ids": [item["booking_id"] for item in fleet_a],
        "target_lock": target, "relock_window": "2026-12-08 08:00-12:00",
    })
    assert ok["ok"], ok
    assert ok["entry"]["原船闸"] == lock_a
    assert ok["entry"]["航向"] == "上行"
    assert len(ok["entry"]["requests"]) == 2


def test_unconfirmed_booking_cannot_join_batch():
    _, fleet = _make_fleet(1, direction="上行")
    draft = _post("/api/lock_booking", {"values": {
        "船闸名称": fleet[0]["receipt"]["船闸名称"], "航向": "上行",
        "申请通过时间": "2026-12-08", "通行时段": "2026-12-08 08:00-12:00",
    }})
    target = _unique("目标闸")
    _set_capacity(target, "上行", 2)
    outcome = _post("/api/relock/applications", {
        "booking_ids": [fleet[0]["booking_id"], int(draft["entry"]["id"])],
        "target_lock": target, "relock_window": "2026-12-08 08:00-12:00",
    })
    assert not outcome["ok"] and "尚未确认" in outcome["message"]


# ── 容量不足与锁定旧证 ───────────────────────────────────────────────

def test_three_requests_target_only_fits_two_with_one_locked_credential():
    """三个改闸请求同时提交：目标闸只有两个位置，其中一艘旧证被原闸锁定。"""
    origin, fleet = _make_fleet(3, direction="上行")
    fleet[0]["receipt"]["锁定状态"] = "已锁定"  # 原闸临时锁定这一艘的通行凭证
    # 通过内部台账模拟船闸临时锁定：直接登记已锁定凭证（原证保持有效）
    # _make_fleet 已登记当前回执，这里把它置为锁定状态。
    from app.store import store
    receipt_id = fleet[0]["receipt"]["id"]
    store.find("passage_receipt", receipt_id)["status"] = "锁定"
    store.find("passage_receipt", receipt_id)["锁定状态"] = "已锁定"

    target = _unique("目标闸")
    _set_capacity(target, "上行", 2)
    application = _apply(origin, fleet, target, "2026-12-08 08:00-12:00")

    outcome = _post(f"/api/relock/applications/{application['id']}/process", {})
    assert outcome["ok"], outcome
    result = outcome["entry"]
    assert result["容量"] == 2
    assert result["已用位"] == 2
    assert result["成功数"] == 2
    assert result["受阻数"] == 1

    lines = {line["vessel_id"]: line for line in result["lines"]}
    locked_line = lines[fleet[0]["vessel_id"]]
    assert locked_line["结果"] == "原闸锁定"
    assert locked_line["需回原闸候报"] is True
    assert locked_line["新回执编号"] == ""
    # 被锁定的旧位置不能因改闸尝试而释放
    locked_receipt = store.find("passage_receipt", receipt_id)
    assert locked_receipt["status"] == "锁定"
    assert locked_receipt["锁定状态"] == "已锁定"
    # 改闸时段与原通行资格冲突要被写进结果单
    assert "冲突" in locked_line["说明"]

    for index in (1, 2):
        line = lines[fleet[index]["vessel_id"]]
        assert line["结果"] == "已办成"
        new_receipt = _get(f"/api/relock/receipts").get("items", [])
        issued = next(
            item for item in new_receipt if item["回执编号"] == line["新回执编号"])
        assert issued["船闸名称"] == target and issued["status"] == "当前"
        # 未锁定的旧证随改闸成功释放
        old = store.find("passage_receipt", fleet[index]["receipt"]["id"])
        assert old["status"] == "已失效"

    # 同一船同一船闸同一方向最多一份当前回执
    active_at_target = [
        item for item in _get("/api/relock/receipts")["items"]
        if item["船闸名称"] == target and item["status"] in {"当前", "锁定"}
    ]
    assert sorted(item["船号"] for item in active_at_target) == sorted(
        [fleet[1]["receipt"]["船号"], fleet[2]["receipt"]["船号"]])


def test_same_vessel_same_lock_direction_holds_single_current_receipt():
    _, fleet = _make_fleet(1, direction="上行")
    duplicate = _register_receipt(
        fleet[0]["vessel_id"], fleet[0]["voyage_id"],
        fleet[0]["receipt"]["船闸名称"], "上行", "2026-12-08 08:00-12:00")
    assert not duplicate["ok"]
    assert "最多一份" in duplicate["message"]


def test_target_lock_already_holds_receipt_for_vessel():
    """目标闸同方向已有该船当前回执时，不允许再发第二份。"""
    origin, fleet = _make_fleet(1, direction="上行")
    target = _unique("目标闸")
    _set_capacity(target, "上行", 3)
    pre = _register_receipt(
        fleet[0]["vessel_id"], fleet[0]["voyage_id"], target, "上行",
        "2026-12-08 09:00-11:00")
    assert pre["ok"], pre

    application = _apply(origin, fleet, target, "2026-12-08 08:00-12:00")
    result = _post(f"/api/relock/applications/{application['id']}/process", {})["entry"]
    line = result["lines"][0]
    assert line["结果"] == "回执冲突"
    assert line["新回执编号"] == ""
    assert line["需回原闸候报"] is True
    # 原本那份目标闸回执仍在，未被替换
    active = [
        item for item in _get("/api/relock/receipts")["items"]
        if item["船闸名称"] == target and item["vessel_id"] == fleet[0]["vessel_id"]
    ]
    assert len(active) == 1 and active[0]["回执编号"] == pre["entry"]["回执编号"]


# ── 已办成只回原结果，等候的船继续办理 ────────────────────────────────

def test_done_vessel_returns_original_result_while_waiting_continues():
    origin, fleet = _make_fleet(3, direction="上行")
    target = _unique("目标闸")
    _set_capacity(target, "上行", 1)
    application = _apply(origin, fleet, target, "2026-12-08 08:00-12:00")

    first = _post(f"/api/relock/applications/{application['id']}/process", {})["entry"]
    assert first["成功数"] == 1 and first["等候数"] == 2
    done = next(line for line in first["lines"] if line["结果"] == "已办成")
    waiting = [line for line in first["lines"] if line["结果"] == "等候余位"]

    # 已办成的船再次提交：只查到原结果，不再发新证
    requery = _get(
        f"/api/relock/results/{first['id']}/vessel/{done['vessel_id']}")
    assert requery["found"]
    assert requery["line"]["结果"] == "已办成"
    assert requery["line"]["新回执编号"] == done["新回执编号"]

    again = _post(f"/api/relock/applications/{application['id']}/process", {})["entry"]
    assert again["id"] == first["id"]
    assert again["成功数"] == 1 and again["等候数"] == 2
    assert [line["新回执编号"] for line in again["lines"]] == [
        line["新回执编号"] for line in first["lines"]]
    done_again = next(
        line for line in again["lines"] if line["vessel_id"] == done["vessel_id"])
    assert done_again["结果"] == "已办成" and done_again["新回执编号"] == done["新回执编号"]

    # 目标闸扩容后，等候的船仍能继续办理
    _set_capacity(target, "上行", 3)
    third = _post(f"/api/relock/applications/{application['id']}/process", {})["entry"]
    assert third["成功数"] == 3 and third["等候数"] == 0
    waiting_ids = {line["vessel_id"] for line in waiting}
    final = {line["vessel_id"]: line for line in third["lines"]}
    for vessel_id in waiting_ids:
        assert final[vessel_id]["结果"] == "已办成"
        assert final[vessel_id]["新回执编号"]
    # 已办成的那艘没有换过新证
    assert final[done["vessel_id"]]["新回执编号"] == done["新回执编号"]


# ── 发船计划 ─────────────────────────────────────────────────────────

def test_sailing_plan_from_new_and_old_credentials():
    """按收到的新旧凭证分别编发船计划，同一张船队申请再办理核对两边艘数。"""
    origin, fleet = _make_fleet(3, direction="上行", window="2026-12-08 06:00-10:00")
    from app.store import store
    receipt_id = fleet[0]["receipt"]["id"]
    store.find("passage_receipt", receipt_id)["status"] = "锁定"
    store.find("passage_receipt", receipt_id)["锁定状态"] = "已锁定"

    target = _unique("目标闸")
    _set_capacity(target, "上行", 2)
    application = _apply(origin, fleet, target, "2026-12-08 08:00-12:00")
    result = _post(f"/api/relock/applications/{application['id']}/process", {})["entry"]

    check = _get(f"/api/relock/results/{result['id']}/sailing-check")
    assert check["new_side"]["可发船数"] == 2
    assert check["old_side"]["可发船数"] == 1
    assert check["需回原闸候报"] == [fleet[0]["receipt"]["船号"]]
    # 逐条核对可发船时刻：新证用改闸时段，旧证沿用原通行时段
    for line in check["lines"]:
        assert line["可发船时刻"] == (
            "2026-12-08 08:00" if line["结果"] == "已办成" else "2026-12-08 06:00")
        if line["需回原闸候报"]:
            assert line["凭证类型"] == "旧证"

    # 新证两艘、旧证一艘分别编发计划
    for line in check["lines"]:
        plan = _post(f"/api/relock/results/{result['id']}/sailing-plans", {
            "vessel_id": line["vessel_id"],
            "credential": line["凭证类型"],
        })
        assert plan["ok"], plan
        assert plan["entry"]["凭证类型"] == line["凭证类型"]
        assert plan["entry"]["需回原闸候报"] == line["需回原闸候报"]
        voyage = _get(f"/api/voyage/{line['voyage_id']}")
        assert voyage["relock_result_id"] == result["id"]

    # 同一艘船重复编发：返回原计划，不生成第二张
    repeat = _post(f"/api/relock/results/{result['id']}/sailing-plans", {
        "vessel_id": check["lines"][0]["vessel_id"],
        "credential": check["lines"][0]["凭证类型"],
    })
    assert repeat["ok"] and "返回原计划" in repeat["message"]
    plans = _get(f"/api/relock/sailing-plans?result_id={result['id']}")
    assert plans["total"] == 3

    # 拿同一张船队申请再办理：两边合计仍只有 3 艘放得出，不重复计
    again = _post(f"/api/relock/applications/{application['id']}/process", {})["entry"]
    assert again["成功数"] == 2
    check2 = _get(f"/api/relock/results/{result['id']}/sailing-check")
    assert check2["new_side"]["可发船数"] + check2["old_side"]["可发船数"] == 3
    assert check2["new_side"]["已编发计划数"] == 2
    assert check2["old_side"]["已编发计划数"] == 1
    assert check2["已用位"] == 2


def test_plan_credential_must_match_current_credential():
    origin, fleet = _make_fleet(1, direction="上行")
    from app.store import store
    receipt_id = fleet[0]["receipt"]["id"]
    store.find("passage_receipt", receipt_id)["status"] = "锁定"
    store.find("passage_receipt", receipt_id)["锁定状态"] = "已锁定"
    target = _unique("目标闸")
    _set_capacity(target, "上行", 2)
    application = _apply(origin, fleet, target, "2026-12-08 08:00-12:00")
    result = _post(f"/api/relock/applications/{application['id']}/process", {})["entry"]

    wrong = _post(f"/api/relock/results/{result['id']}/sailing-plans", {
        "vessel_id": fleet[0]["vessel_id"], "credential": "新证"})
    assert not wrong["ok"] and "只能用旧证" in wrong["message"]


# ── 并发提交不超卖 ───────────────────────────────────────────────────

def test_concurrent_batch_submissions_do_not_oversell_target_lock():
    origin, fleet = _make_fleet(3, direction="上行", window="2026-12-08 08:00-12:00")
    target = _unique("目标闸")
    _set_capacity(target, "上行", 2)

    applications = [
        _apply(origin, [item], target, "2026-12-08 08:00-12:00")
        for item in fleet
    ]
    barrier = threading.Barrier(len(applications))
    outcomes: list[dict] = []

    def worker(application: dict) -> None:
        barrier.wait()
        outcomes.append(
            _post(f"/api/relock/applications/{application['id']}/process", {})["entry"])

    threads = [threading.Thread(target=worker, args=(item,)) for item in applications]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(outcomes) == 3
    winners = [item for item in outcomes if item["成功数"] == 1]
    waiters = [item for item in outcomes if item["等候数"] == 1]
    assert len(winners) == 2 and len(waiters) == 1
    assert sum(item["已用位"] for item in winners) == 2
    active = [
        item for item in _get("/api/relock/receipts")["items"]
        if item["船闸名称"] == target and item["status"] in {"当前", "锁定"}
    ]
    assert len(active) == 2
