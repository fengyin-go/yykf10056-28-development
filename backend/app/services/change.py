"""变更签收领域服务：通用签收骨架 + 停灌跨班代办流程。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.stop_proxy import (
    CLOSE_ACTIONS,
    GRANT_ACTIONS,
    PREPARE_ACTIONS,
    RECOVER_ACTIONS,
    SIGN_ACTIONS,
    stop_coordinator,
)
from app.store import store


class ChangeService(BaseModuleService):
    MODULE = "change"
    ENTITY = "变更单"
    OPERATION_TERM = "签收变更"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "变更事项",
        "影响田块",
        "生效日期",
        "签收期限",
        "登记编号",
        "负责人",
        "生效版本",
        "渠号",
        "阀门编号",
        "停灌事件号",
        "经办岗位",
        "权限凭证号",
        "代办权限编号",
        "停灌代办生效联",
        "实际经办人",
        "关闸时用水量",
        "关闸时间",
        "核验状态",
        "交接状态",
        "回执编号",
        "备注说明",
    ]
    REQUIRED_FIELDS = ["变更事项", "影响田块", "生效日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签收变更": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    @staticmethod
    def _is_stop_change(entry: dict[str, Any], context: dict[str, Any]) -> bool:
        text = " ".join(str(entry.get(field, "")) for field in (
            "变更事项", "影响田块", "备注说明", "渠号", "阀门编号", "停灌事件号", "交接状态"
        ))
        return (
            "停灌" in text
            or "关闸" in text
            or bool(entry.get("停灌事件号") or entry.get("渠号") or entry.get("canal_no"))
            or bool(context.get("canal_no") or context.get("event_id") or context.get("coupon_no"))
        )

    def run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        context = context or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action in GRANT_ACTIONS or action in PREPARE_ACTIONS or action in CLOSE_ACTIONS or action in RECOVER_ACTIONS:
            return stop_coordinator.handle_module_action("change", entry_id, action, context)

        if action in SIGN_ACTIONS and self._is_stop_change(entry, context):
            return stop_coordinator.handle_module_action("change", entry_id, "签收变更", context)

        # 带停灌核验上下文的“签收变更”也必须走一致性闸门。
        if action == "签收变更" and (
            context.get("coupon_no") or context.get("gate_event_no") or context.get("water_volume")
        ):
            return stop_coordinator.handle_module_action("change", entry_id, "签收变更", context)

        return super().run_action(entry_id, action, context)

    def check_hold_plan(self) -> dict:
        """变更签收 → 种植计划 action_hold：列出被未签收变更阻塞的种植计划。"""
        changes = store.rows(self.MODULE)
        pending_changes = [c for c in changes if c.get("status") == "待确认"]
        plans = store.rows("seasonplan")
        blocked = []
        for plan in plans:
            version = plan.get("生效版本", "")
            if any(c.get("生效版本", "") == version for c in pending_changes):
                blocked.append({"plan_id": plan["id"], "version": version, "status": plan.get("status")})
        return {
            "ok": True,
            "pending_change_count": len(pending_changes),
            "blocked_plans": blocked,
            "blocked_count": len(blocked),
            "message": "本季还有待确认的变更单，请先签收变更。" if blocked else "所有变更已签收",
        }
