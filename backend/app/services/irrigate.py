"""灌溉安排领域服务：通用确认骨架 + 停灌现场关闸核验。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.stop_proxy import CLOSE_ACTIONS, stop_coordinator
from app.store import store


class IrrigateService(BaseModuleService):
    MODULE = "irrigate"
    ENTITY = "灌溉安排"
    OPERATION_TERM = "确认灌溉"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "灌溉日期",
        "灌溉方式",
        "水量方",
        "水源类型",
        "登记编号",
        "负责人",
        "生效版本",
        "渠号",
        "阀门编号",
        "停灌事件号",
        "凭证号",
        "实际经办人",
        "关闸时用水量",
        "实际关闸水量方",
        "关闸时间",
        "关闸事件号",
        "核验状态",
        "回执编号",
        "交接状态",
        "备注说明",
    ]
    REQUIRED_FIELDS = ["灌溉日期", "灌溉方式", "水量方"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认灌溉": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    @staticmethod
    def _is_stop_irrigation(entry: dict[str, Any], context: dict[str, Any]) -> bool:
        text = " ".join(str(entry.get(field, "")) for field in (
            "灌溉方式", "水源类型", "备注说明", "渠号", "阀门编号", "停灌事件号", "核验状态", "交接状态"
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

        if action in CLOSE_ACTIONS:
            return stop_coordinator.handle_module_action("irrigation", entry_id, action, context)

        # 前端/测试可能沿用“确认灌溉”按钮，并在请求上下文中携带联号、阀门或水量。
        if action == "确认灌溉" and (
            self._is_stop_irrigation(entry, context)
            and any(context.get(key) for key in ("coupon_no", "coupon_id", "valve_no", "water_volume", "actual_water_volume", "关闸用水量"))
        ):
            submission = {
                **context,
                "irrigation_id": entry_id,
                "side": "irrigation",
                "action": "核验现场关闸",
            }
            return stop_coordinator.handle_module_action("irrigation", entry_id, "核验现场关闸", submission)

        return super().run_action(entry_id, action, context)
