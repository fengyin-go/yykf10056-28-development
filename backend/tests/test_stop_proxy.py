"""停灌代办状态机的标准库 unittest 回归测试。

运行：
    cd backend && .venv/bin/python -m unittest tests.test_stop_proxy -v
"""
from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault(
    "WORKBENCH_DB",
    os.path.join(tempfile.mkdtemp(prefix="stop-proxy-test-"), "workbench.sqlite3"),
)

from app.services.stop_proxy import stop_coordinator  # noqa: E402


class StopProxyScenarioTests(unittest.TestCase):
    def setUp(self) -> None:
        stop_coordinator.bootstrap(reset=True, scenario="handover")

    def test_initial_roles_have_separate_permissions(self) -> None:
        original = stop_coordinator.my_context("原管水员")
        self.assertTrue(any(p["coupon_no"] == "CPN-ORIG-C08-001" for p in original["permissions"]))
        self.assertEqual(original["receipts"], [])

        substitute = stop_coordinator.list_permissions(person="新代班人")
        self.assertEqual(substitute["total"], 0)

    def test_proxy_scope_rejects_canal_nine_and_keeps_original_task(self) -> None:
        grant = stop_coordinator.grant_proxy({
            "change_id": 801,
            "granter": "主管",
            "grantee": "新代班人",
            "canal_no": "8号渠",
            "valve_no": "8号阀门",
        })
        self.assertTrue(grant["ok"], grant)
        coupon_no = grant["coupon"]["coupon_no"]
        self.assertEqual(grant["permission"]["scope_limit"].count("8号渠"), 1)

        denied = stop_coordinator.submit_closure({
            "change_id": 802,
            "canal_no": "9号渠",
            "valve_no": "9号阀门",
            "coupon_no": coupon_no,
            "operator": "新代班人",
            "water_volume": 12.3,
        })
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error_code"], "SCOPE_DENIED")

        c9 = stop_coordinator.find_change(802)
        self.assertEqual(c9["status"], "待确认")
        self.assertTrue(c9["pending"])
        self.assertNotIn("实际经办人", c9)
        todos = stop_coordinator.list_todos(canal_no="9")
        self.assertTrue(any(t["todo_id"] == "OP-C09-TASK-001" and t["status"] == "待办理" for t in todos["items"]))

    def test_one_closure_wins_and_receipt_is_idempotent(self) -> None:
        grant = stop_coordinator.grant_proxy({
            "change_id": 801,
            "granter": "主管",
            "grantee": "新代班人",
            "canal_no": "8号渠",
            "valve_no": "8号阀门",
        })
        proxy_coupon = grant["coupon"]["coupon_no"]

        original_close = stop_coordinator.submit_closure({
            "change_id": 801,
            "coupon_no": "CPN-ORIG-C08-001",
            "operator": "原管水员",
            "water_volume": "96.2立方米",
            "side": "change",
        })
        self.assertEqual(original_close["outcome"], "primary_closure")

        duplicate = stop_coordinator.submit_closure({
            "irrigation_id": 811,
            "coupon_no": proxy_coupon,
            "operator": "新代班人",
            "water_volume": 120,
            "side": "irrigation",
        })
        self.assertEqual(duplicate["outcome"], "duplicate_waiting")
        self.assertFalse(duplicate["valid_stop"])

        snapshot = stop_coordinator.snapshot()
        gates = [g for g in snapshot["gate_events"] if g["event_id"] == "EVT-STOP-C08-20261211"]
        self.assertEqual(len(gates), 1)
        self.assertEqual((gates[0]["actual_operator"], gates[0]["water_volume"]), ("原管水员", 96.2))

        proxy_sign = stop_coordinator.sign_change({
            "change_id": 801,
            "coupon_no": proxy_coupon,
            "signer": "新代班人",
        })
        self.assertFalse(proxy_sign["ok"])
        self.assertEqual(proxy_sign["error_code"], "NOT_WINNING_HANDLER")

        signed = stop_coordinator.sign_change({
            "change_id": 801,
            "coupon_no": "CPN-ORIG-C08-001",
            "signer": "原管水员",
        })
        self.assertTrue(signed["ok"], signed)
        receipt_no = signed["receipt"]["receipt_no"]
        self.assertTrue(signed["receipt"]["readonly"])
        self.assertEqual(signed["receipt"]["water_volume"], 96.2)

        repeated = stop_coordinator.sign_change({
            "change_id": 801,
            "coupon_no": "CPN-ORIG-C08-001",
            "signer": "原管水员",
        })
        self.assertTrue(repeated["idempotent"])
        self.assertEqual(repeated["receipt"]["receipt_no"], receipt_no)

        receipts = stop_coordinator.list_receipts(person="原管水员")
        self.assertEqual(receipts["total"], 1)
        self.assertTrue(all(item["readonly"] for item in receipts["items"]))

        reconciliation = stop_coordinator.reconcile(event_id="EVT-STOP-C08-20261211")["items"][0]
        self.assertEqual(reconciliation["decision"]["state"], "completed")
        self.assertEqual(reconciliation["decision"]["continuable_person"], "原管水员")

    def test_early_closure_before_grant_recovers_original_water(self) -> None:
        stop_coordinator.bootstrap(reset=True, scenario="early_closed")
        receipts = stop_coordinator.list_receipts(event_id="EVT-STOP-C08-20261211")
        self.assertEqual(receipts["total"], 1)
        receipt = receipts["items"][0]
        self.assertEqual(receipt["operator"], "原管水员")
        self.assertEqual(receipt["water_volume"], 78.6)

        recovered = stop_coordinator.recover({
            "event_id": "EVT-STOP-C08-20261211",
            "coupon_no": "CPN-ORIG-C08-001",
        })
        gate = recovered["reconciliation"]["gate_event"]
        self.assertEqual(gate["actual_operator"], "原管水员")
        self.assertEqual(gate["water_volume"], 78.6)


if __name__ == "__main__":
    unittest.main()
