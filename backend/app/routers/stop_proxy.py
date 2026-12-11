"""停灌代办跨班交接 API。

同时挂在两个前缀下：

* ``/api/stop-proxy/*``：专用于停灌代办控制台；
* ``/api/business/stop-proxy/*``：与现有跨模块业务接口保持同一命名空间。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query

from app.services.stop_proxy import stop_coordinator

router = APIRouter(prefix="/api/stop-proxy", tags=["停灌代办"])
business_router = APIRouter(prefix="/api/business/stop-proxy", tags=["跨模块-停灌代办"])


@router.get("/health")
@business_router.get("/health")
def stop_proxy_health() -> dict[str, Any]:
    return {"ok": True, "service": "stop-irrigation-proxy", "flow_module": "stop_proxy_flow"}


@router.post("/bootstrap")
@business_router.post("/bootstrap")
def bootstrap(
    body: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    reset = bool(body.get("reset", True))
    scenario = str(body.get("scenario", "handover") or "handover")
    return stop_coordinator.bootstrap(reset=reset, scenario=scenario)


@router.post("/reset")
@business_router.post("/reset")
def reset_scenario(
    body: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    scenario = str(body.get("scenario", "handover") or "handover")
    return stop_coordinator.bootstrap(reset=True, scenario=scenario)


@router.get("/snapshot")
@business_router.get("/snapshot")
def snapshot() -> dict[str, Any]:
    return stop_coordinator.snapshot()


@router.get("/my-context")
@business_router.get("/my-context")
def my_context(person: str = Query(..., description="岗位人员姓名/工号/别名")) -> dict[str, Any]:
    return stop_coordinator.my_context(person)


@router.get("/permissions")
@business_router.get("/permissions")
def list_permissions(
    person: str | None = Query(default=None),
    canal_no: str | None = Query(default=None),
    event_id: str | None = Query(default=None),
) -> dict[str, Any]:
    return stop_coordinator.list_permissions(person=person, canal_no=canal_no, event_id=event_id)


@router.get("/receipts")
@business_router.get("/receipts")
def list_receipts(
    person: str | None = Query(default=None),
    event_id: str | None = Query(default=None),
    change_id: int | str | None = Query(default=None),
    canal_no: str | None = Query(default=None),
) -> dict[str, Any]:
    return stop_coordinator.list_receipts(
        person=person, event_id=event_id, change_id=change_id, canal_no=canal_no
    )


@router.get("/receipts/{receipt_no}")
@business_router.get("/receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    receipt = stop_coordinator.get_receipt(receipt_no)
    if receipt is None:
        return {"ok": False, "message": f"旧回执 {receipt_no} 不存在"}
    receipt["readonly"] = True
    return {"ok": True, "receipt": receipt}


@router.get("/todos")
@business_router.get("/todos")
def list_todos(
    person: str | None = Query(default=None),
    event_id: str | None = Query(default=None),
    canal_no: str | None = Query(default=None),
) -> dict[str, Any]:
    return stop_coordinator.list_todos(person=person, event_id=event_id, canal_no=canal_no)


@router.get("/reconcile")
@business_router.get("/reconcile")
def reconcile(
    event_id: str | None = Query(default=None),
    canal_no: str | None = Query(default=None),
    change_id: int | str | None = Query(default=None),
) -> dict[str, Any]:
    return stop_coordinator.reconcile(event_id=event_id, canal_no=canal_no, change_id=change_id)


@router.get("/recover")
@business_router.get("/recover")
def recover_get(
    event_id: str | None = Query(default=None),
    change_id: int | str | None = Query(default=None),
    irrigation_id: int | str | None = Query(default=None),
    canal_no: str | None = Query(default=None),
    person: str | None = Query(default=None),
    coupon_no: str | None = Query(default=None),
) -> dict[str, Any]:
    return stop_coordinator.recover({
        "event_id": event_id,
        "change_id": change_id,
        "irrigation_id": irrigation_id,
        "canal_no": canal_no,
        "person": person,
        "coupon_no": coupon_no,
    })


@router.post("/recover")
@business_router.post("/recover")
def recover_post(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return stop_coordinator.recover(body)


@router.post("/grants")
@router.post("/authorizations")
@business_router.post("/grants")
@business_router.post("/authorizations")
def grant_proxy(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return stop_coordinator.grant_proxy(body)


@router.post("/coupons/issue")
@business_router.post("/coupons/issue")
def issue_coupon(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    # 签发生效联是授权动作的一部分；允许只传受权人而不带目标时，仍走同一状态机。
    return stop_coordinator.grant_proxy(body)


@router.post("/verify-coupon")
@business_router.post("/verify-coupon")
def verify_coupon(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    scope = stop_coordinator.resolve_scope(body)
    rows = stop_coordinator.rows()
    coupon = stop_coordinator._find_coupon(rows, body.get("coupon_no") or body.get("coupon_id"))  # noqa: SLF001
    error = stop_coordinator._credential_error(coupon, scope)  # noqa: SLF001
    if error:
        denial = stop_coordinator._credential_denial(error, coupon)  # noqa: SLF001
        return {"valid": False, **denial}
    return {"ok": True, "valid": True, "message": "停灌代办生效联在授权渠号和本次事件范围内有效。", "coupon": coupon, "scope": {
        "event_id": scope["event_id"], "canal_no": scope["canal_key"], "valve_no": scope["valve_key"]
    }}


@router.post("/prepare")
@business_router.post("/prepare")
def submit_prepare(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return stop_coordinator.submit_closure({**body, "prepare_only": True, "stage": "prepare"})


@router.post("/gate-submissions")
@router.post("/close-gate")
@router.post("/gate-close")
@business_router.post("/gate-submissions")
@business_router.post("/close-gate")
@business_router.post("/gate-close")
def submit_gate(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return stop_coordinator.submit_closure(body)


@router.post("/sign-offs")
@router.post("/sign-change")
@business_router.post("/sign-offs")
@business_router.post("/sign-change")
def sign_off(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return stop_coordinator.sign_change(body)


@router.post("/commands")
@business_router.post("/commands")
def command(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """统一命令入口，便于脚本和外部验收按 command 分派。"""
    name = str(body.get("command") or body.get("action") or "").strip()
    payload = {key: value for key, value in body.items() if key not in {"command", "action"}}
    if name in {"grant", "grant_proxy", "授予临时代办", "签发停灌代办生效联"}:
        return stop_coordinator.grant_proxy(payload)
    if name in {"prepare", "submit_prepare", "提交关闸准备"}:
        return stop_coordinator.submit_closure({**payload, "prepare_only": True, "stage": "prepare"})
    if name in {"close", "submit_gate", "close_gate", "实际提交关闸", "提交关闸", "核验现场关闸"}:
        return stop_coordinator.submit_closure(payload)
    if name in {"sign", "sign_change", "签收变更", "停灌代办签收"}:
        return stop_coordinator.sign_change(payload)
    if name in {"recover", "恢复原单办理"}:
        return stop_coordinator.recover(payload)
    if name in {"reconcile", "核对待办"}:
        return stop_coordinator.reconcile(
            event_id=payload.get("event_id"),
            canal_no=payload.get("canal_no"),
            change_id=payload.get("change_id"),
        )
    return {"ok": False, "message": f"未知停灌命令：{name}"}
