"""停灌代办跨班交接领域服务。

该服务把“临时代班权限 / 停灌代办生效联 / 现场关闸事件 / 变更签收回执”
放在同一个串行化流程集合中管理，并回写通用的 ``change`` 与 ``irrigate``
记录。核心不变量是：

* 临时代办凭据只能访问其授权的渠号与本次停灌事件；
* 同一 ``事件 + 阀门`` 只允许产生一笔权威现场关闸；
* 先提交的有效关闸成为主事件，另一边的同阀提交只进入待办核对；
* 已完成签收的事实以只读回执保留，重复请求按原回执幂等返回；
* 交接窗口可按原变更单恢复未完成办理。
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.stop_scenario import ORIGINAL_C08, canonical_flow_rows
from app.store import store

FLOW_MODULE = "stop_proxy_flow"
CST = timezone(timedelta(hours=8))

GRANT_ACTIONS = {
    "授予临时代办",
    "签发停灌代办生效联",
    "新增临时代班签收权限",
    "授予代办权限",
    "临时授权",
}
PREPARE_ACTIONS = {"提交关闸准备", "关闸准备", "提交准备"}
CLOSE_ACTIONS = {
    "实际提交关闸",
    "提交关闸",
    "凭原联提交关闸",
    "核验现场关闸",
    "代班提交关闸",
    "确认关闸",
}
RECOVER_ACTIONS = {"恢复原单办理", "恢复办理", "从原单恢复"}
SIGN_ACTIONS = {"签收变更", "停灌代办签收", "凭联签收变更"}


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def compact(value: Any) -> str:
    """去掉空白和常见标点后做宽松人员/编号匹配。"""
    return re.sub(r"[\s·•・_\-—/\\（）()【】\[\]、，,。.:：]+", "", str(value or "")).casefold()


def norm_canal(value: Any) -> str:
    """把 ``8号渠``、``C08``、``CANAL-8`` 统一成 ``8``。"""
    if value is None:
        return ""
    text = str(value).strip()
    match = re.search(r"\d+", text)
    if match:
        return str(int(match.group(0)))
    return compact(text)


def norm_valve(value: Any) -> str:
    """把 ``8号阀门``、``V-08``、``VALVE08`` 统一成 ``V8``。"""
    digits = norm_canal(value)
    return f"V{digits}" if digits.isdigit() else compact(value)


def merge_context(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    merged = dict(data)
    context = data.get("context")
    if isinstance(context, dict):
        for key, value in context.items():
            merged.setdefault(key, value)
    return merged


def first_value(data: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        value = data.get(key)
        if value is not None and str(value).strip() != "":
            return value
    return default


def parse_water(value: Any) -> tuple[float | None, str, str]:
    if isinstance(value, bool):
        return None, str(value), "立方米"
    if isinstance(value, (int, float)):
        return float(value), str(value), "立方米"
    text = str(value or "")
    match = re.search(r"\d+(?:\.\d+)?", text.replace(",", ""))
    if not match:
        return None, text, "立方米"
    amount = float(match.group(0))
    if re.search(r"(升|l|L)(?![a-zA-Z])", text) and not re.search(r"(立方米|m3|m³|方)", text):
        unit = "升"
    else:
        unit = "立方米"
    return amount, text, unit


def person_matches(query: Any, *fields: Any) -> bool:
    q = compact(query)
    if not q:
        return False
    for field in fields:
        if field is None:
            continue
        candidates = field if isinstance(field, (list, tuple, set)) else [field]
        for candidate in candidates:
            c = compact(candidate)
            if not c:
                continue
            if c == q or q in c or c in q:
                return True
    return False


class StopIrrigationCoordinator:
    """停灌代办流程的唯一状态机与一致性闸门。"""

    # ---------- 基础读取 ----------

    def rows(self) -> list[dict[str, Any]]:
        return store.rows(FLOW_MODULE)

    def _kind_rows(self, kind: str) -> list[dict[str, Any]]:
        return [row for row in self.rows() if row.get("kind") == kind]

    def _next_no(self, rows: list[dict[str, Any]], kind: str, prefix: str) -> str:
        used = {
            str(row.get(f"{kind}_no") or row.get("id") or "")
            for row in rows
            if row.get("kind") == kind
        }
        index = 1
        while f"{prefix}-{index:03d}" in used:
            index += 1
        return f"{prefix}-{index:03d}"

    def _patch_module(self, module: str, entry_id: int, changes: dict[str, Any]) -> dict[str, Any] | None:
        with store.edit(module):
            rows = store.rows(module)
            row = next((item for item in rows if item.get("id") == entry_id), None)
            if row is None:
                return None
            row.update(changes)
            return dict(row)

    def _upsert_canonical_module(self, module: str, canonical: list[dict[str, Any]]) -> None:
        with store.edit(module):
            rows = store.rows(module)
            by_id = {row.get("id"): row for row in rows if "id" in row}
            for incoming in canonical:
                target = by_id.get(incoming["id"])
                if target is None:
                    rows.append(dict(incoming))
                else:
                    target.clear()
                    target.update(dict(incoming))

    def find_change(self, ref: Any) -> dict[str, Any] | None:
        if ref is None:
            return None
        if isinstance(ref, int) and not isinstance(ref, bool):
            return store.find("change", ref)
        text = str(ref).strip()
        if text.isdigit():
            return store.find("change", int(text))
        for row in store.rows("change"):
            exact = {
                str(row.get("登记编号", "")),
                str(row.get("停灌事件号", "")),
                str(row.get("id", "")),
                str(row.get("生效版本", "")),
                str(row.get("变更事项", "")),
            }
            if text in exact:
                return row
        return None

    def find_irrigation(self, ref: Any) -> dict[str, Any] | None:
        if ref is None:
            return None
        if isinstance(ref, int) and not isinstance(ref, bool):
            return store.find("irrigate", ref)
        text = str(ref).strip()
        if text.isdigit():
            return store.find("irrigate", int(text))
        for row in store.rows("irrigate"):
            exact = {
                str(row.get("登记编号", "")),
                str(row.get("停灌事件号", "")),
                str(row.get("id", "")),
                str(row.get("生效版本", "")),
                str(row.get("灌溉方式", "")),
            }
            if text in exact:
                return row
        return None

    def resolve_scope(self, data: dict[str, Any]) -> dict[str, Any]:
        data = merge_context(data)
        change_ref = first_value(
            data,
            ("change_id", "changeId", "change_no", "change_code", "change_ref", "变更单ID", "变更单编号"),
        )
        irrigation_ref = first_value(
            data,
            ("irrigation_id", "irrigate_id", "irrigation_no", "irrigation_code", "irrigate_ref", "灌溉单ID", "灌溉安排编号"),
        )
        change = self.find_change(change_ref) if change_ref is not None else None
        irrigation = self.find_irrigation(irrigation_ref) if irrigation_ref is not None else None

        event_id = first_value(
            data,
            ("event_id", "event_no", "stop_event_id", "stop_event_no", "停灌事件号", "事件号"),
        )
        if not event_id:
            event_id = (change or {}).get("停灌事件号") or (irrigation or {}).get("停灌事件号")

        canal_raw = first_value(
            data,
            ("canal_no", "canal", "canal_code", "channel_no", "渠号", "渠道编号"),
        )
        if not canal_raw:
            canal_raw = (change or {}).get("渠号") or (change or {}).get("canal_no") or (irrigation or {}).get("渠号") or (irrigation or {}).get("canal_no")
        canal_key = norm_canal(canal_raw)

        valve_raw = first_value(
            data,
            ("valve_no", "valve", "valve_code", "gate_valve", "阀门编号", "阀号"),
        )
        if not valve_raw:
            valve_raw = (change or {}).get("阀门编号") or (change or {}).get("valve_no") or (irrigation or {}).get("阀门编号") or (irrigation or {}).get("valve_no")
        valve_key = norm_valve(valve_raw)

        return {
            "data": data,
            "change": change,
            "irrigation": irrigation,
            "change_id": change.get("id") if change else first_value(data, ("change_id",), None),
            "irrigation_id": irrigation.get("id") if irrigation else first_value(data, ("irrigation_id", "irrigate_id"), None),
            "event_id": str(event_id) if event_id else (f"EVT-STOP-C{canal_key}" if canal_key else None),
            "canal_raw": str(canal_raw) if canal_raw is not None else "",
            "canal_key": canal_key,
            "canal_label": str(canal_raw) if canal_raw else (f"{canal_key}号渠" if canal_key else ""),
            "valve_raw": str(valve_raw) if valve_raw is not None else "",
            "valve_key": valve_key,
            "valve_label": str(valve_raw) if valve_raw else (valve_key if valve_key else ""),
        }

    def _fail(self, code: str, message: str, **extra: Any) -> dict[str, Any]:
        return {"ok": False, "error_code": code, "message": message, **extra}

    def _credential_denial(self, error: str | None, coupon: dict[str, Any] | None) -> dict[str, Any]:
        code = "SCOPE_DENIED" if error and any(token in error for token in ("越渠", "越事件", "阀门不一致")) else "CREDENTIAL_DENIED"
        return self._fail(code, error or "凭据无效", coupon_no=coupon.get("coupon_no") if coupon else None)

    def _get_or_create_case(self, rows: list[dict[str, Any]], scope: dict[str, Any]) -> dict[str, Any]:
        event_id = scope.get("event_id")
        canal_key = scope.get("canal_key")
        case = next(
            (
                row for row in rows
                if row.get("kind") == "case"
                and (not event_id or row.get("event_id") == event_id)
                and (not canal_key or norm_canal(row.get("canal_no") or row.get("canal_label")) == canal_key)
            ),
            None,
        )
        if case is None and scope.get("change_id") is not None:
            case = next(
                (row for row in rows if row.get("kind") == "case" and row.get("change_id") == scope["change_id"]),
                None,
            )
        if case is None and canal_key:
            active_cases = [
                row for row in rows
                if row.get("kind") == "case"
                and norm_canal(row.get("canal_no") or row.get("canal_label")) == canal_key
                and row.get("status") != "completed"
            ]
            if len(active_cases) == 1:
                case = active_cases[0]
        if case is None:
            case_no = self._next_no(rows, "case", "CASE-STOP")
            case = {
                "kind": "case",
                "id": case_no,
                "case_no": case_no,
                "case_title": f"{scope.get('canal_label') or '停灌'}交接单",
                "event_id": event_id,
                "canal_no": canal_key,
                "canal_label": scope.get("canal_label"),
                "valve_no": scope.get("valve_key"),
                "valve_label": scope.get("valve_label"),
                "change_id": scope.get("change_id"),
                "irrigation_id": scope.get("irrigation_id"),
                "status": "handover_window",
                "phase": "created",
                "original_operator": (scope.get("change") or {}).get("负责人"),
                "proxy_operator": None,
                "original_coupon_no": (scope.get("change") or {}).get("权限凭证号"),
                "proxy_coupon_no": None,
                "gate_event_id": None,
                "winning_operation_id": None,
                "receipt_id": None,
                "created_at": now_iso(),
                "updated_at": now_iso(),
            }
            rows.append(case)
        return case

    def _find_coupon(self, rows: list[dict[str, Any]], ref: Any) -> dict[str, Any] | None:
        if ref is None or str(ref).strip() == "":
            return None
        text = str(ref).strip()
        coupon = next(
            (
                row for row in rows
                if row.get("kind") == "coupon"
                and text in {str(row.get("coupon_no", "")), str(row.get("id", "")), str(row.get("code", ""))}
            ),
            None,
        )
        if coupon:
            return coupon
        permission = next(
            (
                row for row in rows
                if row.get("kind") == "permission"
                and text in {str(row.get("permission_no", "")), str(row.get("id", "")), str(row.get("grant_no", ""))}
            ),
            None,
        )
        if permission:
            return next(
                (row for row in rows if row.get("kind") == "coupon" and row.get("coupon_no") == permission.get("coupon_no")),
                None,
            )
        return None

    def _resolve_coupon(
        self,
        rows: list[dict[str, Any]],
        ref: Any,
        case: dict[str, Any],
        operator: Any,
    ) -> dict[str, Any] | None:
        coupon = self._find_coupon(rows, ref)
        if coupon:
            return coupon
        # 显式传入了联号但查无此联时，不能自动改用同事件的其他凭据，
        # 否则越渠/错联请求可能被宽松兜底成合法经办人。
        if ref is not None and str(ref).strip() != "":
            return None
        event_id = case.get("event_id")
        if operator:
            matched = next(
                (
                    row for row in rows
                    if row.get("kind") == "coupon"
                    and row.get("event_id") == event_id
                    and person_matches(operator, row.get("holder_name"), row.get("holder_display"), row.get("aliases"))
                ),
                None,
            )
            if matched:
                return matched
        if not operator:
            original = next(
                (
                    row for row in rows
                    if row.get("kind") == "coupon"
                    and row.get("event_id") == event_id
                    and row.get("coupon_type") == "original"
                ),
                None,
            )
            if original:
                return original
        return next((row for row in rows if row.get("kind") == "coupon" and row.get("event_id") == event_id), None)

    def _credential_error(self, coupon: dict[str, Any] | None, scope: dict[str, Any]) -> str | None:
        if coupon is None:
            return "缺少有效的停灌代办生效联或原联，不能核验现场关闸。"
        status = str(coupon.get("status", "有效"))
        if status in {"已撤销", "revoked", "expired", "已过期"}:
            return f"凭据 {coupon.get('coupon_no')} 状态为{status}，不能办理。"
        coupon_canal = norm_canal(coupon.get("canal_no") or coupon.get("canal_label"))
        if scope.get("canal_key") and coupon_canal and coupon_canal != scope["canal_key"]:
            return (
                f"越渠拒绝：{coupon.get('coupon_no')} 仅覆盖{coupon.get('canal_label') or coupon_canal + '号渠'}，"
                f"不能办理{scope.get('canal_label') or scope.get('canal_key') + '号渠'}的停灌任务。"
            )
        coupon_event = coupon.get("event_id")
        if coupon_event and scope.get("event_id") and str(coupon_event) != str(scope["event_id"]):
            return (
                f"越事件拒绝：凭据 {coupon.get('coupon_no')} 仅覆盖 {coupon_event}，"
                f"不能办理本次事件 {scope['event_id']}。"
            )
        coupon_valve = norm_valve(coupon.get("valve_no") or coupon.get("valve_label"))
        if scope.get("valve_key") and coupon_valve and coupon_valve != scope["valve_key"]:
            return (
                f"阀门不一致：凭据覆盖 {coupon.get('valve_label') or coupon_valve}，"
                f"提交阀门为 {scope.get('valve_label') or scope['valve_key']}。"
            )
        return None

    # ---------- 主管授权 ----------

    def grant_proxy(self, data: dict[str, Any]) -> dict[str, Any]:
        data = merge_context(data)
        scope = self.resolve_scope(data)
        change = scope.get("change")
        if change is None:
            return self._fail("CHANGE_NOT_FOUND", "未找到要授予临时代办权限的停灌变更单。")
        if not scope.get("canal_key"):
            return self._fail("CANAL_REQUIRED", "授权必须明确覆盖渠号（如 8号渠）。")

        grantee = first_value(
            data,
            ("grantee", "delegate", "proxy_person", "new_operator", "new_proxy", "assignee", "代班人", "新代班人", "接收人"),
        )
        if not grantee:
            return self._fail("GRANTEE_REQUIRED", "缺少新代班人，不能签发停灌代办生效联。")
        granter = first_value(data, ("granter", "grantor", "supervisor", "主管", "授权人", "actor")) or "主管"
        grantee_post = first_value(
            data, ("grantee_post", "delegate_post", "post", "role", "岗位", "代班岗位"), "跨班接收代班"
        )
        reason = first_value(data, ("reason", "remark", "授权原因", "备注"), "跨班接收8号渠本次停灌")
        valid_until = first_value(data, ("valid_until", "expires_at", "有效期至"), "本次停灌完成时失效")
        raw_scopes = data.get("scope") or data.get("scopes")
        if isinstance(raw_scopes, str):
            scopes = [item.strip() for item in re.split(r"[,，、;；]", raw_scopes) if item.strip()]
        elif isinstance(raw_scopes, list):
            scopes = [str(item) for item in raw_scopes]
        else:
            scopes = ["停灌变更签收", "现场关闸提交", "灌溉安排核验"]

        with store.edit(FLOW_MODULE):
            rows = self.rows()
            case = self._get_or_create_case(rows, scope)
            existing = next(
                (
                    row for row in rows
                    if row.get("kind") == "permission"
                    and row.get("permission_type") == "temporary_proxy"
                    and row.get("event_id") == case.get("event_id")
                    and person_matches(grantee, row.get("holder_name"), row.get("holder_display"), row.get("aliases"))
                    and row.get("status") == "有效"
                ),
                None,
            )
            if existing is not None:
                coupon = next((row for row in rows if row.get("kind") == "coupon" and row.get("coupon_no") == existing.get("coupon_no")), None)
                todo = next((row for row in rows if row.get("kind") == "operation" and row.get("permission_no") == existing.get("permission_no") and row.get("task_type") == "proxy_handle_closure"), None)
                result = {
                    "ok": True,
                    "idempotent": True,
                    "message": f"{grantee}已持有 {existing.get('coupon_no')} 停灌代办生效联，授权不重复签发。",
                    "permission": existing,
                    "coupon": coupon,
                    "grant": next((row for row in rows if row.get("kind") == "grant" and row.get("permission_no") == existing.get("permission_no")), None),
                    "todo": todo,
                    "case": case,
                }
            else:
                perm_no = self._next_no(rows, "permission", f"PERM-PROXY-C{scope['canal_key']}")
                grant_no = self._next_no(rows, "grant", f"GRANT-PROXY-C{scope['canal_key']}")
                coupon_no = first_value(data, ("coupon_no", "coupon_code", "生效联编号"), None) or self._next_no(
                    rows, "coupon", f"CPN-PROXY-C{scope['canal_key']}"
                )
                op_no = self._next_no(rows, "operation", f"OP-PROXY-C{scope['canal_key']}")
                issued_at = now_iso()

                permission = {
                    "kind": "permission",
                    "id": perm_no,
                    "permission_no": perm_no,
                    "permission_type": "temporary_proxy",
                    "title": "临时代班签收权限",
                    "holder_id": f"P-PROXY-C{scope['canal_key']}-{compact(grantee)[:12]}",
                    "holder_name": str(grantee),
                    "holder_display": str(grantee),
                    "holder_post": str(grantee_post),
                    "aliases": [str(grantee)],
                    "granter": str(granter),
                    "grant_no": grant_no,
                    "event_id": case.get("event_id"),
                    "case_id": case.get("id"),
                    "change_id": change.get("id"),
                    "irrigation_id": scope.get("irrigation_id"),
                    "canal_no": scope["canal_key"],
                    "canal_label": scope.get("canal_label") or f"{scope['canal_key']}号渠",
                    "valve_no": scope.get("valve_key"),
                    "valve_label": scope.get("valve_label"),
                    "scope": scopes,
                    "scope_limit": f"仅覆盖{scope.get('canal_label') or scope['canal_key'] + '号渠'}及本次停灌 {case.get('event_id')}",
                    "status": "有效",
                    "active": True,
                    "issued_at": issued_at,
                    "valid_from": issued_at,
                    "valid_until": str(valid_until),
                    "coupon_no": coupon_no,
                    "reason": str(reason),
                    "source": "主管跨班授权",
                }
                grant = {
                    "kind": "grant",
                    "id": grant_no,
                    "grant_no": grant_no,
                    "permission_no": perm_no,
                    "coupon_no": coupon_no,
                    "granter": str(granter),
                    "grantee": str(grantee),
                    "grantee_post": str(grantee_post),
                    "event_id": case.get("event_id"),
                    "case_id": case.get("id"),
                    "change_id": change.get("id"),
                    "canal_no": scope["canal_key"],
                    "canal_label": permission["canal_label"],
                    "valve_no": scope.get("valve_key"),
                    "valve_label": scope.get("valve_label"),
                    "scope": scopes,
                    "status": "有效",
                    "issued_at": issued_at,
                    "reason": str(reason),
                }
                coupon = {
                    "kind": "coupon",
                    "id": coupon_no,
                    "coupon_no": coupon_no,
                    "title": "停灌代办生效联",
                    "coupon_type": "proxy_effective",
                    "permission_no": perm_no,
                    "grant_no": grant_no,
                    "holder_id": permission["holder_id"],
                    "holder_name": str(grantee),
                    "holder_display": str(grantee),
                    "holder_post": str(grantee_post),
                    "aliases": [str(grantee)],
                    "event_id": case.get("event_id"),
                    "case_id": case.get("id"),
                    "change_id": change.get("id"),
                    "irrigation_id": scope.get("irrigation_id"),
                    "canal_no": scope["canal_key"],
                    "canal_label": permission["canal_label"],
                    "valve_no": scope.get("valve_key"),
                    "valve_label": scope.get("valve_label"),
                    "scope": scopes,
                    "scope_limit": permission["scope_limit"],
                    "status": "有效",
                    "active": True,
                    "issued_at": issued_at,
                    "used_at": None,
                    "note": "主管增授同时生成新经办实际办理原关闸的待办。",
                }
                todo = {
                    "kind": "operation",
                    "id": op_no,
                    "operation_no": op_no,
                    "case_id": case.get("id"),
                    "event_id": case.get("event_id"),
                    "change_id": change.get("id"),
                    "irrigation_id": scope.get("irrigation_id"),
                    "side": "change",
                    "module": "change",
                    "task_type": "proxy_handle_closure",
                    "title": f"{grantee}凭代办生效联实际办理{permission['canal_label']}原关闸",
                    "operator": str(grantee),
                    "operator_display": str(grantee),
                    "coupon_no": coupon_no,
                    "permission_no": perm_no,
                    "status": "待办理",
                    "pending": True,
                    "stage": "closure",
                    "submitted_at": issued_at,
                    "note": "增授后新经办必须实际办理原关闸；可在变更侧提交，也可在灌溉安排提交同一阀门。",
                    "gate_event_id": None,
                    "outcome": "awaiting_proxy_closure",
                    "can_continue": True,
                    "waiting_for": None,
                }
                rows.extend([permission, grant, coupon, todo])
                case.update({
                    "status": "handover_window",
                    "phase": "proxy_granted_awaiting_closure",
                    "proxy_operator": str(grantee),
                    "proxy_permission_no": perm_no,
                    "proxy_coupon_no": coupon_no,
                    "updated_at": issued_at,
                })
                result = {
                    "ok": True,
                    "message": f"主管已为{grantee}签发 {coupon_no} 停灌代办生效联；权限仅限{permission['canal_label']}及本次停灌，并已生成实际办理原关闸待办。",
                    "permission": permission,
                    "grant": grant,
                    "coupon": coupon,
                    "todo": todo,
                    "case": case,
                }

        self._patch_module("change", change["id"], {
            "代办人": str(grantee),
            "代办岗位": str(grantee_post),
            "代办权限编号": result["permission"].get("permission_no"),
            "停灌代办生效联": result["coupon"].get("coupon_no") if result.get("coupon") else None,
            "授权主管": str(granter),
            "交接状态": f"{granter}已授权{grantee}处理{scope.get('canal_label')}本次停灌；新代班人须实际办理原关闸。",
            "pending": True,
        })
        updated_change = self.find_change(change["id"])
        result["change"] = updated_change
        return result

    # ---------- 现场关闸提交 ----------

    def submit_closure(self, data: dict[str, Any]) -> dict[str, Any]:
        data = merge_context(data)
        scope = self.resolve_scope(data)
        if not scope.get("change") and not scope.get("irrigation") and not scope.get("canal_key"):
            return self._fail("TARGET_REQUIRED", "提交关闸必须指定变更单、灌溉安排或渠号/事件。")

        action = str(data.get("action") or "")
        stage_value = str(first_value(data, ("stage", "phase", "submit_stage"), "") or "")
        prepare_only = bool(data.get("prepare_only") or data.get("prepare"))
        is_prepare = prepare_only or stage_value in {"prepare", "preparation", "gate_prepare", "准备"} or "准备" in action
        source_side = str(first_value(data, ("side", "source_side", "submitted_side"), "change") or "change")
        if source_side not in {"change", "irrigation"}:
            source_side = "change"

        with store.edit(FLOW_MODULE):
            rows = self.rows()
            result, patches = self._submit_in_transaction(rows, data, scope, is_prepare, source_side)

        if not result.get("ok"):
            return result
        for module, entry_id, changes in patches:
            if entry_id is not None:
                self._patch_module(module, int(entry_id), changes)
        if scope.get("change_id") is not None:
            result["change"] = self.find_change(int(scope["change_id"]))
        if scope.get("irrigation_id") is not None:
            result["irrigation"] = self.find_irrigation(int(scope["irrigation_id"]))
        return result

    def _submit_in_transaction(
        self,
        rows: list[dict[str, Any]],
        data: dict[str, Any],
        scope: dict[str, Any],
        is_prepare: bool,
        source_side: str,
    ) -> tuple[dict[str, Any], list[tuple[str, int, dict[str, Any]]]]:
        case = self._get_or_create_case(rows, scope)
        operator = first_value(
            data,
            ("operator", "actor", "person", "submitter", "handler", "actual_operator", "经办人", "实际经办人", "提交人"),
        )
        coupon_ref = first_value(
            data,
            ("coupon_no", "coupon_id", "coupon_code", "credential_no", "credential_id", "effective_coupon", "停灌代办生效联", "生效联编号", "凭证号", "原联编号"),
        )
        coupon = self._resolve_coupon(rows, coupon_ref, case, operator)
        idempotency_key = first_value(data, ("idempotency_key", "request_id", "client_request_id", "幂等键"), None)
        closed_at = first_value(data, ("closed_at", "occurred_at", "submitted_at", "close_time", "关闸时间", "发生时间"), now_iso())

        if idempotency_key:
            replay_op = next((row for row in rows if row.get("kind") == "operation" and row.get("idempotency_key") == idempotency_key), None)
            if replay_op:
                gate = next((row for row in rows if row.get("kind") == "gate_event" and row.get("gate_no") == replay_op.get("gate_event_id")), None)
                return {
                    "ok": True,
                    "idempotent": True,
                    "replayed": True,
                    "message": "同一幂等请求已处理，返回原关闸记录。",
                    "operation": replay_op,
                    "gate_event": gate,
                    "case": case,
                    "outcome": replay_op.get("outcome"),
                    "valid_stop": replay_op.get("outcome") == "primary_closure",
                }, []

        gate = next(
            (
                row for row in rows
                if row.get("kind") == "gate_event"
                and row.get("event_id") == case.get("event_id")
                and row.get("valve_key") == scope.get("valve_key")
                and row.get("status") == "已关闸"
            ),
            None,
        )

        if is_prepare:
            error = self._credential_error(coupon, scope)
            if error:
                return self._credential_denial(error, coupon), []
            existing_prep = next(
                (
                    row for row in rows
                    if row.get("kind") == "operation"
                    and row.get("case_id") == case.get("id")
                    and row.get("task_type") == "gate_prepare"
                    and row.get("status") == "已提交准备"
                    and (not operator or person_matches(operator, row.get("operator")))
                ),
                None,
            )
            if existing_prep:
                return {
                    "ok": True,
                    "idempotent": True,
                    "message": "关闸准备已提交，当前仍以现场实际关闸事件为准。",
                    "operation": existing_prep,
                    "case": case,
                    "outcome": "prepared",
                    "valid_stop": False,
                }, []
            op_no = self._next_no(rows, "operation", "OP-PREP")
            op = {
                "kind": "operation",
                "id": op_no,
                "operation_no": op_no,
                "case_id": case.get("id"),
                "event_id": case.get("event_id"),
                "change_id": case.get("change_id"),
                "irrigation_id": case.get("irrigation_id"),
                "side": source_side if source_side in {"change", "irrigation"} else "change",
                "module": source_side,
                "task_type": "gate_prepare",
                "title": f"{operator or coupon.get('holder_name') if coupon else '现场人员'}提交{scope.get('valve_label') or scope.get('valve_key')}关闸准备",
                "operator": str(operator or (coupon or {}).get("holder_name") or ""),
                "coupon_no": coupon.get("coupon_no") if coupon else None,
                "permission_no": coupon.get("permission_no") if coupon else None,
                "status": "已提交准备",
                "pending": True,
                "stage": "prepare",
                "submitted_at": str(closed_at),
                "location": first_value(data, ("location", "site", "现场位置"), f"{scope.get('canal_label')} {scope.get('valve_label')}"),
                "note": "已提交关闸准备，但尚未形成实际关闸事件和用水量。",
                "gate_event_id": None,
                "outcome": "prepared",
                "can_continue": True,
                "waiting_for": None,
                "idempotency_key": idempotency_key,
            }
            rows.append(op)
            case.update({"phase": "preparation_submitted", "updated_at": now_iso()})
            patches = []
            prep_status = "现场关闸准备已提交，尚未实际关闸。"
            if case.get("change_id") is not None:
                patches.append(("change", int(case["change_id"]), {"交接状态": prep_status, "关闸准备时间": str(closed_at)}))
            if case.get("irrigation_id") is not None:
                patches.append(("irrigate", int(case["irrigation_id"]), {"核验状态": "关闸准备已提交", "交接状态": prep_status}))
            return {
                "ok": True,
                "message": "关闸准备已登记；准备不等于关闸，仍需凭联提交实际关闸和用水量。",
                "operation": op,
                "case": case,
                "outcome": "prepared",
                "valid_stop": False,
            }, patches

        water_amount, water_raw, water_unit = parse_water(
            first_value(data, ("water_volume", "actual_water_volume", "water_usage", "water_amount", "water_reading", "关闸用水量", "实际水量", "用水量", "水量方"))
        )

        # 同一持联人/同一主事件的重复提交按原关闸幂等返回。
        if gate is not None and coupon is not None and coupon.get("coupon_no") == gate.get("coupon_no") and (
            not operator or person_matches(operator, gate.get("actual_operator"))
        ):
            winning_op = next((row for row in rows if row.get("kind") == "operation" and row.get("gate_event_id") == gate.get("gate_no")), None)
            return {
                "ok": True,
                "idempotent": True,
                "replayed": True,
                "message": f"同一笔关闸已由 {gate.get('actual_operator')} 登记，实际水量 {gate.get('water_volume')}{gate.get('water_unit')}，按原记录返回。",
                "gate_event": gate,
                "operation": winning_op,
                "case": case,
                "outcome": "primary_closure",
                "valid_stop": True,
            }, []

        credential_error = self._credential_error(coupon, scope)
        if credential_error:
            return self._credential_denial(credential_error, coupon), []

        operator_name = str(operator or (coupon or {}).get("holder_name") or "")
        if not operator_name:
            return self._fail("OPERATOR_REQUIRED", "请填写实际提交关闸的经办人。"), []
        if water_amount is None:
            return self._fail("WATER_REQUIRED", "实际关闸必须登记关闸时的用水量（如 86.4 立方米）。"), []

        if gate is None:
            gate_no = self._next_no(rows, "gate_event", f"GATE-C{scope['canal_key']}")
            op_no = self._next_no(rows, "operation", f"OP-CLOSE-C{scope['canal_key']}")
            gate = {
                "kind": "gate_event",
                "id": gate_no,
                "gate_no": gate_no,
                "case_id": case.get("id"),
                "event_id": case.get("event_id"),
                "change_id": case.get("change_id"),
                "irrigation_id": case.get("irrigation_id"),
                "canal_no": scope.get("canal_key"),
                "canal_label": scope.get("canal_label"),
                "valve_no": scope.get("valve_key"),
                "valve_key": scope.get("valve_key"),
                "valve_label": scope.get("valve_label"),
                "physical_key": f"{case.get('event_id')}::{scope.get('valve_key')}",
                "status": "已关闸",
                "authoritative": True,
                "actual_operator": operator_name,
                "operator_source": "request" if operator else "coupon_holder",
                "coupon_no": coupon.get("coupon_no"),
                "coupon_type": coupon.get("coupon_type"),
                "permission_no": coupon.get("permission_no"),
                "water_volume": water_amount,
                "water_raw": water_raw or str(water_amount),
                "water_unit": water_unit,
                "closed_at": str(closed_at),
                "source_side": source_side,
                "created_at": now_iso(),
                "receipt_id": None,
                "signed": False,
                "duplicate_operation_ids": [],
            }
            op = {
                "kind": "operation",
                "id": op_no,
                "operation_no": op_no,
                "case_id": case.get("id"),
                "event_id": case.get("event_id"),
                "change_id": case.get("change_id"),
                "irrigation_id": case.get("irrigation_id"),
                "side": source_side,
                "module": source_side,
                "task_type": "gate_closure_submission",
                "title": f"{operator_name}凭{coupon.get('title') or coupon.get('coupon_no')}提交{scope.get('valve_label')}关闸",
                "operator": operator_name,
                "coupon_no": coupon.get("coupon_no"),
                "permission_no": coupon.get("permission_no"),
                "status": "关闸已核验，待变更签收",
                "pending": True,
                "stage": "closure",
                "submitted_at": str(closed_at),
                "water_volume": water_amount,
                "water_unit": water_unit,
                "gate_event_id": gate_no,
                "outcome": "primary_closure",
                "can_continue": True,
                "next_action": "sign_change",
                "waiting_for": None,
                "idempotency_key": idempotency_key,
            }
            rows.extend([gate, op])
            for prep_op in rows:
                if (
                    prep_op.get("kind") == "operation"
                    and prep_op.get("case_id") == case.get("id")
                    and prep_op.get("task_type") == "gate_prepare"
                    and prep_op.get("status") == "已提交准备"
                ):
                    prep_op.update({
                        "status": "关闸准备已转为实际关闸",
                        "pending": False,
                        "outcome": "prepared_converted",
                        "can_continue": False,
                    })
            for proxy_todo in rows:
                if (
                    proxy_todo.get("kind") == "operation"
                    and proxy_todo.get("task_type") == "proxy_handle_closure"
                    and proxy_todo.get("case_id") == case.get("id")
                    and (not coupon or proxy_todo.get("coupon_no") == coupon.get("coupon_no"))
                    and (not operator or person_matches(operator, proxy_todo.get("operator")))
                ):
                    proxy_todo.update({
                        "status": "新代班已实际办理原关闸，待变更签收",
                        "outcome": "primary_closure",
                        "gate_event_id": gate_no,
                        "can_continue": True,
                        "next_action": "sign_change",
                    })
            case.update({
                "status": "gate_closed_pending_signoff",
                "phase": "gate_closed_pending_signoff",
                "gate_event_id": gate_no,
                "winning_operation_id": op_no,
                "actual_operator": operator_name,
                "water_volume": water_amount,
                "water_unit": water_unit,
                "updated_at": now_iso(),
            })
            patches: list[tuple[str, int, dict[str, Any]]] = []
            closure_text = f"{operator_name}已凭{coupon.get('coupon_no')}核验{scope.get('canal_label')}{scope.get('valve_label')}关闸，用水量 {water_amount:g}{water_unit}。"
            if case.get("change_id") is not None:
                patches.append(("change", int(case["change_id"]), {
                    "实际经办人": operator_name,
                    "关闸时用水量": f"{water_amount:g}{water_unit}",
                    "实际关闸水量方": water_amount,
                    "关闸时间": str(closed_at),
                    "关闸事件号": gate_no,
                    "关闸核验联": coupon.get("coupon_no"),
                    "核验状态": "已核验现场关闸",
                    "交接状态": f"{closure_text}可继续变更签收。",
                    "pending": True,
                }))
            if case.get("irrigation_id") is not None:
                patches.append(("irrigate", int(case["irrigation_id"]), {
                    "实际经办人": operator_name,
                    "关闸时用水量": f"{water_amount:g}{water_unit}",
                    "实际关闸水量方": water_amount,
                    "关闸时间": str(closed_at),
                    "关闸事件号": gate_no,
                    "凭证号": coupon.get("coupon_no"),
                    "核验状态": "已核验现场关闸",
                    "交接状态": closure_text,
                }))
            return {
                "ok": True,
                "accepted": True,
                "valid_stop": True,
                "outcome": "primary_closure",
                "decision": "first_closure_wins",
                "can_continue": True,
                "next_action": "sign_change",
                "message": closure_text + "实际经办人与关闸用水量已关联到变更签收。",
                "gate_event": gate,
                "operation": op,
                "case": case,
                "winner": {"operator": operator_name, "operation_id": op_no, "side": source_side, "coupon_no": coupon.get("coupon_no")},
                "patches_applied_after_commit": True,
            }, patches

        # 同一阀门已有权威关闸：本次提交只形成核对待办，绝不写第二笔有效停灌。
        op_no = self._next_no(rows, "operation", f"OP-DUP-C{scope['canal_key']}")
        duplicate_op = {
            "kind": "operation",
            "id": op_no,
            "operation_no": op_no,
            "case_id": case.get("id"),
            "event_id": case.get("event_id"),
            "change_id": case.get("change_id"),
            "irrigation_id": case.get("irrigation_id"),
            "side": source_side,
            "module": source_side,
            "task_type": "duplicate_gate_submission",
            "title": f"{operator_name}从{source_side}提交同一{scope.get('valve_label')}阀门",
            "operator": operator_name,
            "coupon_no": coupon.get("coupon_no"),
            "permission_no": coupon.get("permission_no"),
            "status": "重复提交已关联主关闸，等待现场回复",
            "pending": True,
            "stage": "closure",
            "submitted_at": str(closed_at),
            "reported_water_volume": water_amount,
            "reported_water_unit": water_unit,
            "gate_event_id": gate.get("gate_no"),
            "outcome": "duplicate_waiting",
            "valid_stop": False,
            "can_continue": False,
            "next_action": "wait_site_reply",
            "waiting_for": f"等待现场回复：核对同一阀门是否已由 {gate.get('actual_operator')} 关闸",
            "canonical_operator": gate.get("actual_operator"),
            "canonical_water_volume": gate.get("water_volume"),
            "canonical_water_unit": gate.get("water_unit"),
            "idempotency_key": idempotency_key,
        }
        gate.setdefault("duplicate_operation_ids", []).append(op_no)
        gate["duplicate_count"] = len(gate.get("duplicate_operation_ids", []))
        for proxy_todo in rows:
            if (
                proxy_todo.get("kind") == "operation"
                and proxy_todo.get("task_type") == "proxy_handle_closure"
                and proxy_todo.get("case_id") == case.get("id")
                and proxy_todo.get("coupon_no") == coupon.get("coupon_no")
                and person_matches(operator_name, proxy_todo.get("operator"))
            ):
                proxy_todo.update({
                    "status": "新代班已提交同一阀门，等待现场回复核对",
                    "outcome": "duplicate_waiting",
                    "can_continue": False,
                    "next_action": "wait_site_reply",
                    "waiting_for": f"等待现场回复：核对同一阀门是否已由 {gate.get('actual_operator')} 关闸",
                    "gate_event_id": gate.get("gate_no"),
                })
        rows.append(duplicate_op)
        case.update({"last_duplicate_operation_id": op_no, "updated_at": now_iso()})
        patches = []
        canonical_text = (
            f"同一阀门已有有效关闸：{gate.get('actual_operator')} / "
            f"{gate.get('water_volume')}{gate.get('water_unit')}（{gate.get('gate_no')}）。"
        )
        if case.get("change_id") is not None:
            patches.append(("change", int(case["change_id"]), {
                "核验状态": "同一关闸事件已核对，重复提交不另立停灌",
                "交接状态": canonical_text + f" {operator_name} 的{source_side}提交进入等待现场回复。",
            }))
        if case.get("irrigation_id") is not None:
            patches.append(("irrigate", int(case["irrigation_id"]), {
                "核验状态": "重复阀门提交已关联主关闸",
                "交接状态": canonical_text,
            }))
        return {
            "ok": True,
            "accepted": True,
            "valid_stop": False,
            "outcome": "duplicate_waiting",
            "decision": "attach_to_existing_closure",
            "can_continue": False,
            "next_action": "wait_site_reply",
            "message": canonical_text + f" 本次 {operator_name} 在{('灌溉安排' if source_side == 'irrigation' else '变更签收')}的同阀提交只进入两边待办核对，不生成第二笔有效停灌。",
            "gate_event": gate,
            "operation": duplicate_op,
            "case": case,
            "winner": {
                "operator": gate.get("actual_operator"),
                "operation_id": case.get("winning_operation_id"),
                "side": gate.get("source_side"),
                "coupon_no": gate.get("coupon_no"),
                "water_volume": gate.get("water_volume"),
                "water_unit": gate.get("water_unit"),
            },
            "waiter": {"operator": operator_name, "operation_id": op_no, "side": source_side, "coupon_no": coupon.get("coupon_no")},
        }, patches

    # ---------- 签收与只读回执 ----------

    def sign_change(self, data: dict[str, Any]) -> dict[str, Any]:
        data = merge_context(data)
        scope = self.resolve_scope(data)
        with store.edit(FLOW_MODULE):
            rows = self.rows()
            result, patches = self._sign_in_transaction(rows, data, scope)
        if not result.get("ok"):
            return result
        for module, entry_id, changes in patches:
            if entry_id is not None:
                self._patch_module(module, int(entry_id), changes)
        if scope.get("change_id") is not None:
            result["change"] = self.find_change(int(scope["change_id"]))
        return result

    def _sign_in_transaction(
        self,
        rows: list[dict[str, Any]],
        data: dict[str, Any],
        scope: dict[str, Any],
    ) -> tuple[dict[str, Any], list[tuple[str, int, dict[str, Any]]]]:
        case = self._get_or_create_case(rows, scope)
        existing_receipt = next(
            (
                row for row in rows
                if row.get("kind") == "receipt"
                and (row.get("case_id") == case.get("id") or row.get("event_id") == case.get("event_id") or row.get("change_id") == case.get("change_id"))
            ),
            None,
        )
        if existing_receipt is not None:
            return {
                "ok": True,
                "idempotent": True,
                "receipt": existing_receipt,
                "case": case,
                "message": f"原签收事实已存在：{existing_receipt.get('receipt_no')} 为只读旧回执，按原请求取回，不重复签收。",
            }, [("change", int(case["change_id"]), {"status": "已确认", "pending": False})] if case.get("change_id") else []

        gate = next(
            (row for row in rows if row.get("kind") == "gate_event" and row.get("case_id") == case.get("id") and row.get("status") == "已关闸"),
            None,
        )
        if gate is None:
            return self._fail("GATE_NOT_CLOSED", "现场尚未形成有效关闸事件，不能完成停灌变更签收。"), []

        signer = first_value(
            data,
            ("signer", "operator", "actor", "person", "sign_off_person", "经办人", "签收人"),
            gate.get("actual_operator"),
        )
        coupon_ref = first_value(
            data,
            ("coupon_no", "coupon_id", "credential_no", "effective_coupon", "停灌代办生效联", "生效联编号", "凭证号", "原联编号"),
        )
        coupon = self._resolve_coupon(rows, coupon_ref, case, signer)
        credential_error = self._credential_error(coupon, scope)
        if credential_error:
            return self._credential_denial(credential_error, coupon), []

        winner_operator = gate.get("actual_operator")
        winner_coupon = gate.get("coupon_no")
        is_winner_operator = person_matches(signer, winner_operator)
        is_winner_coupon = bool(coupon and coupon.get("coupon_no") == winner_coupon)
        if not is_winner_operator and not is_winner_coupon:
            return self._fail(
                "NOT_WINNING_HANDLER",
                f"同一阀门的有效关闸由 {winner_operator}（{winner_coupon}）实际办理；"
                f"{signer} 的另一边办理应等待现场回复并从原单恢复，不能独立办成停灌签收。",
                winner={"operator": winner_operator, "coupon_no": winner_coupon, "gate_event_no": gate.get("gate_no")},
            ), []

        receipt_no = self._next_no(rows, "receipt", f"RCP-STOP-C{scope.get('canal_key') or 'X'}")
        signed_at = now_iso()
        receipt = {
            "kind": "receipt",
            "id": receipt_no,
            "receipt_no": receipt_no,
            "title": "停灌变更签收旧回执",
            "readonly": True,
            "immutable": True,
            "status": "已签收",
            "case_id": case.get("id"),
            "event_id": case.get("event_id"),
            "change_id": case.get("change_id"),
            "irrigation_id": case.get("irrigation_id"),
            "change_no": (scope.get("change") or {}).get("登记编号"),
            "change_title": (scope.get("change") or {}).get("变更事项"),
            "canal_no": case.get("canal_no"),
            "canal_label": case.get("canal_label"),
            "valve_no": case.get("valve_no"),
            "valve_label": case.get("valve_label"),
            "operator": winner_operator,
            "actual_operator": winner_operator,
            "closure_coupon_no": winner_coupon,
            "signer": str(signer),
            "sign_coupon_no": coupon.get("coupon_no") if coupon else winner_coupon,
            "water_volume": gate.get("water_volume"),
            "water_raw": gate.get("water_raw"),
            "water_unit": gate.get("water_unit"),
            "closed_at": gate.get("closed_at"),
            "signed_at": signed_at,
            "gate_event_no": gate.get("gate_no"),
            "source_side": gate.get("source_side"),
            "evidence": {
                "gate_event": gate.get("gate_no"),
                "operation": case.get("winning_operation_id"),
                "coupon": winner_coupon,
                "one_closure_rule": "event_id+valve_key 唯一权威关闸",
            },
        }
        rows.append(receipt)
        gate.update({"receipt_id": receipt_no, "signed": True, "signed_at": signed_at})
        winning_op = next((row for row in rows if row.get("kind") == "operation" and row.get("operation_no") == case.get("winning_operation_id")), None)
        if winning_op:
            winning_op.update({"status": "已完成停灌签收", "pending": False, "completed_at": signed_at, "receipt_no": receipt_no})
        for op in rows:
            if (
                op.get("kind") == "operation"
                and op.get("case_id") == case.get("id")
                and op.get("outcome") == "primary_closure"
            ):
                op.update({"status": "已完成停灌签收", "pending": False, "completed_at": signed_at, "receipt_no": receipt_no})
        for row in rows:
            if row.get("kind") in {"permission", "coupon"} and row.get("event_id") == case.get("event_id"):
                row.update({"status": "已完成（本次停灌结束）", "active": False, "consumed_at": signed_at})
        for op in rows:
            if op.get("kind") == "operation" and op.get("case_id") == case.get("id") and op.get("outcome") == "duplicate_waiting":
                op.update({"status": "重复提交已随主单归档，等待现场回复结束", "pending": False, "resolution": "attached_to_primary_receipt"})
        case.update({"status": "completed", "phase": "change_signed", "receipt_id": receipt_no, "updated_at": signed_at})

        patches: list[tuple[str, int, dict[str, Any]]] = []
        if case.get("change_id") is not None:
            patches.append(("change", int(case["change_id"]), {
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                "签收人": str(signer),
                "签收时间": signed_at,
                "回执编号": receipt_no,
                "签收凭证号": receipt["sign_coupon_no"],
                "核验状态": "已核验并签收",
                "交接状态": f"停灌已完成：{winner_operator}实际关闸，水量 {gate.get('water_volume')}{gate.get('water_unit')}；回执 {receipt_no} 只读归档。",
            }))
        if case.get("irrigation_id") is not None:
            patches.append(("irrigate", int(case["irrigation_id"]), {
                "核验状态": "关闸核验与变更签收已完成",
                "回执编号": receipt_no,
                "签收时间": signed_at,
                "交接状态": f"灌溉安排核验完成，关联回执 {receipt_no}。",
            }))
        return {
            "ok": True,
            "message": f"停灌变更已凭 {receipt_no} 完成签收；实际经办人 {winner_operator}，关闸用水量 {gate.get('water_volume')}{gate.get('water_unit')} 已固化到只读旧回执。",
            "receipt": receipt,
            "gate_event": gate,
            "case": case,
            "decision": "winning_handler_continues",
        }, patches

    # ---------- 查询、待办、对账与恢复 ----------

    def list_permissions(self, person: str | None = None, canal_no: str | None = None, event_id: str | None = None) -> dict[str, Any]:
        items = self._kind_rows("permission")
        if person:
            items = [row for row in items if person_matches(person, row.get("holder_name"), row.get("holder_display"), row.get("holder_post"), row.get("aliases"), row.get("granter"))]
        if canal_no:
            key = norm_canal(canal_no)
            items = [row for row in items if norm_canal(row.get("canal_no") or row.get("canal_label")) == key]
        if event_id:
            items = [row for row in items if row.get("event_id") == event_id]
        coupons = {row.get("coupon_no"): row for row in self._kind_rows("coupon")}
        for item in items:
            item["coupon"] = coupons.get(item.get("coupon_no"))
        return {"ok": True, "items": items, "total": len(items), "person": person}

    def list_receipts(self, person: str | None = None, event_id: str | None = None, change_id: int | str | None = None, canal_no: str | None = None) -> dict[str, Any]:
        items = self._kind_rows("receipt")
        if person:
            items = [
                row for row in items
                if person_matches(person, row.get("operator"), row.get("actual_operator"), row.get("signer"), row.get("change_title"))
            ]
        if event_id:
            items = [row for row in items if row.get("event_id") == event_id]
        if change_id is not None and str(change_id) != "":
            items = [row for row in items if str(row.get("change_id")) == str(change_id) or row.get("change_no") == str(change_id)]
        if canal_no:
            key = norm_canal(canal_no)
            items = [row for row in items if norm_canal(row.get("canal_no") or row.get("canal_label")) == key]
        for item in items:
            item["readonly"] = True
        return {"ok": True, "items": items, "total": len(items), "person": person}

    def get_receipt(self, receipt_no: str) -> dict[str, Any] | None:
        return next((row for row in self._kind_rows("receipt") if row.get("receipt_no") == receipt_no or row.get("id") == receipt_no), None)

    def _todo_from_operation(self, op: dict[str, Any], case: dict[str, Any] | None, gate: dict[str, Any] | None) -> dict[str, Any]:
        outcome = op.get("outcome")
        if outcome == "primary_closure":
            can_continue = bool(op.get("pending", True))
            next_action = "sign_change" if can_continue else "completed"
        elif outcome == "duplicate_waiting":
            can_continue = False
            next_action = "wait_site_reply"
        elif outcome == "prepared_converted" or not op.get("pending", True):
            can_continue = False
            next_action = "completed_or_attach_primary"
        elif op.get("task_type") == "change_signoff":
            can_continue = True
            next_action = "sign_change"
        elif op.get("task_type") == "gate_prepare":
            can_continue = True
            next_action = "submit_actual_gate_closure"
        elif op.get("task_type") == "proxy_handle_closure":
            can_continue = True
            next_action = "submit_same_valve_closure"
        else:
            can_continue = bool(op.get("pending", True))
            next_action = "resume_original_order"
        return {
            "todo_id": op.get("operation_no"),
            "task_type": op.get("task_type"),
            "side": op.get("side"),
            "module": op.get("module") or op.get("side"),
            "case_id": op.get("case_id"),
            "event_id": op.get("event_id"),
            "change_id": op.get("change_id"),
            "irrigation_id": op.get("irrigation_id"),
            "title": op.get("title"),
            "operator": op.get("operator"),
            "coupon_no": op.get("coupon_no"),
            "permission_no": op.get("permission_no"),
            "status": op.get("status"),
            "pending": bool(op.get("pending")),
            "outcome": outcome,
            "can_continue": can_continue,
            "next_action": next_action,
            "waiting_for": op.get("waiting_for"),
            "gate_event_id": op.get("gate_event_id"),
            "submitted_at": op.get("submitted_at"),
            "readonly": False,
        }

    def list_todos(self, person: str | None = None, event_id: str | None = None, canal_no: str | None = None) -> dict[str, Any]:
        rows = self.rows()
        cases = {row.get("id"): row for row in rows if row.get("kind") == "case"}
        gates = {row.get("gate_no"): row for row in rows if row.get("kind") == "gate_event"}
        operations = self._kind_rows("operation")
        if event_id:
            operations = [row for row in operations if row.get("event_id") == event_id]
        if canal_no:
            key = norm_canal(canal_no)
            operations = [row for row in operations if norm_canal((cases.get(row.get("case_id")) or {}).get("canal_no") or (cases.get(row.get("case_id")) or {}).get("canal_label")) == key]
        if person:
            operations = [row for row in operations if person_matches(person, row.get("operator"), row.get("operator_display"))]
        items = [
            self._todo_from_operation(op, cases.get(op.get("case_id")), gates.get(op.get("gate_event_id")))
            for op in operations
        ]
        module_todos: list[dict[str, Any]] = []
        for change in store.rows("change"):
            if change.get("status") != "待确认":
                continue
            if event_id and change.get("停灌事件号") != event_id:
                continue
            if canal_no and norm_canal(change.get("渠号") or change.get("canal_no")) != norm_canal(canal_no):
                continue
            if not ("停灌" in str(change.get("变更事项", "")) or change.get("停灌事件号") or change.get("渠号")):
                continue
            module_todos.append({
                "todo_id": f"CHANGE-{change['id']}",
                "module": "change",
                "entry_id": change["id"],
                "title": f"变更单待签收：{change.get('变更事项')}",
                "owner": change.get("负责人"),
                "status": change.get("status"),
                "can_continue": True,
                "next_action": "sign_change",
                "event_id": change.get("停灌事件号"),
                "canal_no": change.get("渠号"),
            })
        for irrigation in store.rows("irrigate"):
            if irrigation.get("status") not in {"待确认", "草稿"}:
                continue
            if event_id and irrigation.get("停灌事件号") != event_id:
                continue
            if canal_no and norm_canal(irrigation.get("渠号") or irrigation.get("canal_no")) != norm_canal(canal_no):
                continue
            if not ("停灌" in str(irrigation.get("灌溉方式", "")) or irrigation.get("停灌事件号") or irrigation.get("渠号")):
                continue
            module_todos.append({
                "todo_id": f"IRRIGATE-{irrigation['id']}",
                "module": "irrigate",
                "entry_id": irrigation["id"],
                "title": f"灌溉安排待关闸核验：{irrigation.get('登记编号')}",
                "owner": irrigation.get("负责人"),
                "status": irrigation.get("status"),
                "can_continue": True,
                "next_action": "submit_gate_verification",
                "event_id": irrigation.get("停灌事件号"),
                "canal_no": irrigation.get("渠号"),
            })
        return {"ok": True, "items": items, "module_todos": module_todos, "total": len(items)}

    def reconcile_case(self, case: dict[str, Any], rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        rows = rows or self.rows()
        case_id = case.get("id")
        operations = sorted(
            [row for row in rows if row.get("kind") == "operation" and row.get("case_id") == case_id],
            key=lambda row: str(row.get("submitted_at") or row.get("id")),
        )
        gate = next((row for row in rows if row.get("kind") == "gate_event" and row.get("case_id") == case_id and row.get("status") == "已关闸"), None)
        receipt = next((row for row in rows if row.get("kind") == "receipt" and row.get("case_id") == case_id), None)
        todos = [self._todo_from_operation(op, case, gate) for op in operations]
        winner_op = next((op for op in operations if op.get("outcome") == "primary_closure"), None)
        duplicate_ops = [op for op in operations if op.get("outcome") == "duplicate_waiting"]

        if receipt:
            decision = {
                "state": "completed",
                "winner_operator": receipt.get("operator"),
                "winner_coupon_no": receipt.get("closure_coupon_no"),
                "continuable_person": receipt.get("signer"),
                "waiting_persons": [op.get("operator") for op in duplicate_ops],
                "receipt_no": receipt.get("receipt_no"),
                "reason": "主关闸已完成签收，只读回执可按原请求取回；重复提交不另立有效停灌。",
            }
        elif gate and winner_op:
            decision = {
                "state": "closed_pending_signoff",
                "winner_operation_id": winner_op.get("operation_no"),
                "winner_side": winner_op.get("side"),
                "winner_operator": gate.get("actual_operator"),
                "winner_coupon_no": gate.get("coupon_no"),
                "continuable_person": gate.get("actual_operator"),
                "waiting_persons": [op.get("operator") for op in duplicate_ops],
                "waiting_operation_ids": [op.get("operation_no") for op in duplicate_ops],
                "next_action": "winner_sign_change",
                "reason": "同一事件和阀门已有一次有效关闸；主提交方可继续签收，另一边同阀提交等待现场回复。",
            }
        elif any(op.get("task_type") == "gate_prepare" for op in operations) or any(op.get("task_type") == "proxy_handle_closure" for op in operations):
            decision = {
                "state": "handover_window_not_closed",
                "winner_operation_id": None,
                "winner_operator": None,
                "continuable_person": case.get("original_operator"),
                "preferred_operator": case.get("original_operator"),
                "proxy_operator": case.get("proxy_operator"),
                "waiting_persons": [],
                "next_action": "submit_actual_gate_closure",
                "reason": "已有关闸准备或代办待办，但现场尚未实际关闸；可从原单恢复办理，任何一边先形成权威关闸后另一边只能对账。",
            }
        else:
            decision = {
                "state": "waiting_original_task",
                "continuable_person": case.get("original_operator"),
                "waiting_persons": [],
                "next_action": "resume_original_order",
                "reason": "原任务尚未进入关闸交接。",
            }
        return {
            "ok": True,
            "case_id": case_id,
            "event_id": case.get("event_id"),
            "canal_no": case.get("canal_no"),
            "canal_label": case.get("canal_label"),
            "valve_label": case.get("valve_label"),
            "gate_event": gate,
            "receipt": receipt,
            "todos": todos,
            "decision": decision,
            "one_closure_rule": {"identity": f"{case.get('event_id')}::{case.get('valve_no')}", "authoritative_count": 1 if gate else 0},
        }

    def reconcile(self, event_id: str | None = None, canal_no: str | None = None, change_id: int | str | None = None) -> dict[str, Any]:
        scope = self.resolve_scope({"event_id": event_id, "canal_no": canal_no, "change_id": change_id})
        rows = self.rows()
        cases = [row for row in rows if row.get("kind") == "case"]
        if scope.get("event_id"):
            exact = [row for row in cases if row.get("event_id") == scope["event_id"]]
            if exact:
                cases = exact
        if scope.get("change_id") is not None:
            exact = [row for row in cases if str(row.get("change_id")) == str(scope["change_id"])]
            if exact:
                cases = exact
        if scope.get("canal_key"):
            filtered = [row for row in cases if norm_canal(row.get("canal_no") or row.get("canal_label")) == scope["canal_key"]]
            if filtered:
                cases = filtered
        items = [self.reconcile_case(case, rows) for case in cases]
        return {"ok": True, "items": items, "total": len(items)}

    def recover(self, data: dict[str, Any]) -> dict[str, Any]:
        data = merge_context(data)
        scope = self.resolve_scope(data)
        with store.edit(FLOW_MODULE):
            rows = self.rows()
            case = self._get_or_create_case(rows, scope)
            case["last_recovered_at"] = now_iso()
            case["recovery_request"] = first_value(data, ("request_id", "recovery_request_id", "恢复请求号"), None)
            rows  # active transaction persists case update
        reconciliation = self.reconcile(
            event_id=case.get("event_id"),
            canal_no=case.get("canal_no"),
            change_id=case.get("change_id"),
        )
        detail = reconciliation["items"][0] if reconciliation.get("items") else None
        return {
            "ok": True,
            "recovered": True,
            "message": "已从原变更单恢复交接窗口中的未完成办理；状态以同一事件/阀门的权威关闸为准。",
            "case": case,
            "reconciliation": detail,
            "permissions": [row for row in self._kind_rows("permission") if row.get("case_id") == case.get("id")],
            "coupons": [row for row in self._kind_rows("coupon") if row.get("case_id") == case.get("id")],
            "receipts": [row for row in self._kind_rows("receipt") if row.get("case_id") == case.get("id")],
            "change": self.find_change(case.get("change_id")) if case.get("change_id") else None,
            "irrigation": self.find_irrigation(case.get("irrigation_id")) if case.get("irrigation_id") else None,
        }

    def my_context(self, person: str) -> dict[str, Any]:
        permissions = self.list_permissions(person=person)
        receipts = self.list_receipts(person=person)
        todos = self.list_todos(person=person)
        return {
            "ok": True,
            "person": person,
            "permissions": permissions["items"],
            "receipts": receipts["items"],
            "todos": todos["items"],
            "message": "权限可按授权范围办理；旧回执只读，不能在回执上直接改办。",
        }

    def snapshot(self) -> dict[str, Any]:
        rows = self.rows()
        return {
            "ok": True,
            "module": FLOW_MODULE,
            "count": len(rows),
            "cases": [row for row in rows if row.get("kind") == "case"],
            "permissions": [row for row in rows if row.get("kind") == "permission"],
            "grants": [row for row in rows if row.get("kind") == "grant"],
            "coupons": [row for row in rows if row.get("kind") == "coupon"],
            "operations": [row for row in rows if row.get("kind") == "operation"],
            "gate_events": [row for row in rows if row.get("kind") == "gate_event"],
            "receipts": [row for row in rows if row.get("kind") == "receipt"],
            "todos": self.list_todos()["items"],
            "module_todos": self.list_todos()["module_todos"],
            "reconciliation": self.reconcile()["items"],
        }

    def bootstrap(self, reset: bool = True, scenario: str = "handover") -> dict[str, Any]:
        from app.stop_scenario import canonical_change_rows, canonical_irrigate_rows

        self._upsert_canonical_module("change", canonical_change_rows())
        self._upsert_canonical_module("irrigate", canonical_irrigate_rows())
        with store.edit(FLOW_MODULE):
            rows = self.rows()
            if reset:
                rows.clear()
                rows.extend(canonical_flow_rows())
            else:
                existing_ids = {row.get("id") for row in rows}
                for row in canonical_flow_rows():
                    if row.get("id") not in existing_ids:
                        rows.append(dict(row))
        if scenario == "early_closed":
            self.submit_closure({
                "change_id": 801,
                "irrigation_id": 811,
                "event_id": "EVT-STOP-C08-20261211",
                "canal_no": "8号渠",
                "valve_no": "8号阀门",
                "coupon_no": "CPN-ORIG-C08-001",
                "operator": ORIGINAL_C08,
                "water_volume": 78.6,
                "closed_at": "2026-12-11T21:40:00+08:00",
                "side": "change",
                "action": "实际提交关闸",
            })
            self.sign_change({
                "change_id": 801,
                "coupon_no": "CPN-ORIG-C08-001",
                "signer": ORIGINAL_C08,
            })
        return self.snapshot()

    # ---------- 通用资源动作适配 ----------

    def handle_module_action(self, side: str, entry_id: int, action: str, context: dict[str, Any] | None) -> tuple[dict[str, Any] | None, str]:
        data = merge_context(context or {})
        data["action"] = action
        if side == "change":
            data["change_id"] = entry_id
            module = "change"
            entity = "变更单"
        else:
            data["irrigation_id"] = entry_id
            module = "irrigate"
            entity = "灌溉安排"

        entry = store.find(module, entry_id)
        if entry is None:
            return None, f"{entity} {entry_id} 不存在或已归档"

        if action in GRANT_ACTIONS:
            result = self.grant_proxy(data)
        elif action in PREPARE_ACTIONS:
            result = self.submit_closure({**data, "stage": "prepare"})
        elif action in CLOSE_ACTIONS:
            result = self.submit_closure(data)
        elif action in SIGN_ACTIONS:
            result = self.sign_change(data)
        elif action in RECOVER_ACTIONS:
            result = self.recover(data)
        else:
            return None, f"动作「{action}」不属于停灌代办流程"

        if not result.get("ok"):
            return None, str(result.get("message") or "停灌代办操作被拒绝")
        updated = store.find(module, entry_id)
        return updated, str(result.get("message") or f"{entity}已处理{action}")


stop_coordinator = StopIrrigationCoordinator()
