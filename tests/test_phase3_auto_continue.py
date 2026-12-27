"""Offline tests for Phase 3: Quota-Aware Scheduled Auto-Wakeup, 5 Safety Guardrails & Slash Commands."""

from __future__ import annotations

import asyncio
import pathlib
import tempfile
import time
import unittest
from unittest import mock

import server as srv_mod
from unitable.plan_engine import pick_next_ready_plan_items
from unitable.quota_tracker import QUOTA_WAKE_BUFFER_SEC, evaluate_auto_resume_readiness


class Phase3AutoContinueTests(unittest.TestCase):
    def test_01_quota_readiness_reserve_floor_and_multipool(self) -> None:
        now = 1_750_000_000.0
        # Single-window account at 12% (below 15% default floor) -> must wait until reset + buffer
        q_low = {
            "supported": True,
            "quota_kind": "window_pct",
            "remaining_5h_pct": 12,
            "resets_5h_at": now + 3600,
            "remaining_7d_pct": 70,
            "resets_7d_at": now + 86400 * 3,
            "reserve_floor_pct": 15,
        }
        rd_low = evaluate_auto_resume_readiness(q_low, now_ts=now)
        self.assertFalse(rd_low["can_run"])
        self.assertTrue(rd_low["recoverable"])
        self.assertAlmostEqual(rd_low["next_wake_at"], now + 3600 + QUOTA_WAKE_BUFFER_SEC, places=1)

        # Same account with custom 10% floor -> allowed!
        rd_ok = evaluate_auto_resume_readiness(q_low, reserve_floor_pct=10, now_ts=now)
        self.assertTrue(rd_ok["can_run"])
        self.assertEqual(rd_ok["remaining_pct"], 12)

        # Multi-pool Antigravity: Claude pool exhausted (0%) while Gemini pool has 85%
        q_multi = {
            "supported": True,
            "quota_kind": "window_pct",
            "reserve_floor_pct": 15,
            "pools": [
                {"name": "Gemini Models", "models_desc": "gemini-2.5-pro", "remaining_5h_pct": 85, "resets_5h_at": now + 7200, "remaining_7d_pct": 90},
                {"name": "Claude and GPT models", "models_desc": "claude-sonnet-4", "remaining_5h_pct": 0, "five_hour_disabled": True, "remaining_7d_pct": 0, "resets_7d_at": now + 86400},
            ],
        }
        self.assertTrue(evaluate_auto_resume_readiness(q_multi, model_name="gemini-2.5-pro", now_ts=now)["can_run"])
        rd_cl = evaluate_auto_resume_readiness(q_multi, model_name="claude-sonnet-4", now_ts=now)
        self.assertFalse(rd_cl["can_run"])
        self.assertAlmostEqual(rd_cl["next_wake_at"], now + 86400 + QUOTA_WAKE_BUFFER_SEC, places=1)

        # Exhausted wallet balance -> unrecoverable (must stop cleanly, not loop forever)
        rd_wallet = evaluate_auto_resume_readiness(
            {"supported": True, "quota_kind": "wallet_balance", "balance": {"is_available": False, "amount_text": "$0.00"}},
            now_ts=now,
        )
        self.assertFalse(rd_wallet["can_run"])
        self.assertFalse(rd_wallet["recoverable"])
        self.assertIsNone(rd_wallet["next_wake_at"])

        # Unsupported software with parsed rate-limit cooldown still respects cooldown!
        rd_unsup = evaluate_auto_resume_readiness(
            {"supported": False, "quota_kind": "unsupported", "next_reset_at": now + 600},
            now_ts=now,
        )
        self.assertFalse(rd_unsup["can_run"])
        self.assertAlmostEqual(rd_unsup["next_wake_at"], now + 600 + QUOTA_WAKE_BUFFER_SEC, places=1)

    def test_02_persistent_wakeup_survives_restart_and_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = pathlib.Path(tmp) / "data"
            ws_dir = pathlib.Path(tmp) / "ws"
            ws_dir.mkdir()
            srv = srv_mod.V5AppServer(data_dir, auto_scan_on_boot=False)
            try:
                grp = srv.db.create_group({"name": "持久化测试", "goal": "测试重启恢复", "folder_path": str(ws_dir)})
                m = srv.db.add_member({"group_id": grp["id"], "name": "群主", "sw_id": "codex", "model": "gpt-5", "is_owner": True})
                normal_f = srv.db.create_followup(
                    {
                        "group_id": grp["id"],
                        "member_id": m["id"],
                        "member_name": m["name"],
                        "title": "普通跟进",
                        "interval_sec": 60,
                        "max_attempts": 5,
                        "expected_action": "检查文件",
                        "persist_across_restart": False,
                    }
                )
                persist_f = srv.db.upsert_persistent_wakeup(
                    {
                        "group_id": grp["id"],
                        "member_id": m["id"],
                        "member_name": m["name"],
                        "title": "额度恢复唤醒",
                        "interval_sec": 300,
                        "max_attempts": 10,
                        "trigger_kind": "quota_resume",
                        "target_sw_id": "codex",
                        "next_run_at": time.time() + 1200,
                    }
                )
                # Upserting same (group_id, trigger_kind, target_sw_id) deduplicates instead of creating a 2nd row
                persist_f2 = srv.db.upsert_persistent_wakeup(
                    {
                        "group_id": grp["id"],
                        "member_id": m["id"],
                        "member_name": m["name"],
                        "title": "额度恢复唤醒-更新",
                        "interval_sec": 600,
                        "max_attempts": 10,
                        "trigger_kind": "quota_resume",
                        "target_sw_id": "codex",
                        "next_run_at": time.time() + 1800,
                    }
                )
                self.assertEqual(persist_f["id"], persist_f2["id"])
                srv.db.update_followup(persist_f["id"], {"status": "waking"})

                # Simulate server restart recovery
                srv.db.recover_orphaned_runtime_state()
                self.assertEqual(srv.db.get_followup(normal_f["id"])["status"], "paused")
                healed = srv.db.get_followup(persist_f["id"])
                self.assertEqual(healed["status"], "active")
                self.assertTrue(healed["persist_across_restart"])
            finally:
                srv.db.close()

    def test_03_propose_card_confirm_reserve_defer_and_stop_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = pathlib.Path(tmp) / "data"
            ws_dir = pathlib.Path(tmp) / "ws"
            ws_dir.mkdir()
            srv = srv_mod.V5AppServer(data_dir, auto_scan_on_boot=False)
            try:
                now = time.time()
                srv.db.upsert_software(
                    {
                        "id": "codex",
                        "name": "Codex",
                        "kind": "cli",
                        "status": "connected",
                        "models": ["gpt-5"],
                        "default_model": "gpt-5",
                        "quota": {
                            "supported": True,
                            "quota_kind": "window_pct",
                            "remaining_5h_pct": 12,
                            "resets_5h_at": now + 3600,
                            "remaining_7d_pct": 80,
                            "reserve_floor_pct": 15,
                        },
                    }
                )
                grp = srv.db.create_group({"name": "无人值守测试", "goal": "自动续跑", "folder_path": str(ws_dir)})
                m = srv.db.add_member({"group_id": grp["id"], "name": "群主", "sw_id": "codex", "model": "gpt-5", "is_owner": True})
                th = srv.orch.create_plan_item_api(grp["id"], {"title": "主题一"})["item"]
                t1 = srv.orch.create_plan_item_api(grp["id"], {"parent_id": th["id"], "title": "任务 A", "assignee_name": "群主"})["item"]
                t2 = srv.orch.create_plan_item_api(
                    grp["id"],
                    {"parent_id": th["id"], "title": "任务 B", "assignee_name": "群主", "depends_on": [t1["id"]]},
                )["item"]

                # Only Task A is dependency-ready right now
                ready = pick_next_ready_plan_items(srv.db.list_plan_items(grp["id"]))
                self.assertEqual([x["id"] for x in ready], [t1["id"]])

                # Step 1: `/持续完成` proposes unified `form_card` with 15% default slider
                code, prop = asyncio.run(
                    srv.route_api("POST", f"/api/groups/{grp['id']}/auto-continue/propose", {}, {"reason": "晚间持续完成"})
                )
                self.assertEqual(code, 200)
                self.assertTrue(prop["ok"])
                card = prop["message"]["card"]
                self.assertEqual(card["card_kind"], "form_card")
                range_f = next(f for f in card["fields"] if f["key"] == "reserve_floor_pct")
                self.assertEqual(range_f["kind"], "range")
                self.assertEqual(range_f["value"], 15)

                # Step 2: Confirm card with 20% floor -> below 20% -> defers to quota_resume with 0 LLM calls!
                code_ok, res_ok = asyncio.run(
                    srv.route_api(
                        "POST",
                        f"/api/groups/{grp['id']}/widgets/{prop['message']['id']}",
                        {},
                        {
                            "card_kind": "form_card",
                            "action": "confirm",
                            "values": {
                                "reserve_floor_pct": 20,
                                "max_steps_per_wake": "3 步（推荐默认）",
                                f"mem_{m['id']}": True,
                            },
                        },
                    )
                )
                self.assertEqual(code_ok, 200)
                self.assertTrue(res_ok["ok"])
                grp_after = srv.db.get_group(grp["id"])
                self.assertTrue(grp_after["auto_continue"]["enabled"])
                self.assertEqual(grp_after["auto_continue"]["reserve_floor_pct"], 20)
                # Software reserve floor synced to 20%
                self.assertEqual(srv.db.get_software("codex")["quota"]["reserve_floor_pct"], 20)
                # Task A moved to waiting_quota; Task B untouched
                items_map = {x["id"]: x for x in srv.db.list_plan_items(grp["id"])}
                self.assertEqual(items_map[t1["id"]]["status"], "waiting_quota")
                self.assertEqual(items_map[t2["id"]]["status"], "todo")
                # Persistent quota_resume timer created
                fups = srv.db.list_followups(grp["id"], active_only=True)
                qr = [f for f in fups if f["trigger_kind"] == "quota_resume"]
                self.assertEqual(len(qr), 1)
                self.assertTrue(qr[0]["persist_across_restart"])

                # Step 3: `/停止持续完成` disables unattended mode & pauses persistent timer
                code_st, res_st = asyncio.run(srv.route_api("POST", f"/api/groups/{grp['id']}/auto-continue/stop", {}, {}))
                self.assertEqual(code_st, 200)
                self.assertFalse(srv.db.get_group(grp["id"])["auto_continue"]["enabled"])
                self.assertEqual(srv.db.get_followup(qr[0]["id"])["status"], "paused")
            finally:
                srv.db.close()

    def test_04_monitor_guardrails_pending_approval_and_quota_recovery_wake(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = pathlib.Path(tmp) / "data"
            ws_dir = pathlib.Path(tmp) / "ws"
            ws_dir.mkdir()
            srv = srv_mod.V5AppServer(data_dir, auto_scan_on_boot=False)
            try:
                now = time.time()
                srv.db.upsert_software(
                    {
                        "id": "codex",
                        "name": "Codex",
                        "kind": "cli",
                        "status": "connected",
                        "models": ["gpt-5"],
                        "default_model": "gpt-5",
                        "quota": {
                            "supported": True,
                            "quota_kind": "window_pct",
                            "remaining_5h_pct": 88,
                            "resets_5h_at": now + 18000,
                            "remaining_7d_pct": 90,
                            "reserve_floor_pct": 15,
                        },
                    }
                )
                grp = srv.db.create_group({"name": "守卫测试", "goal": "验证 5 条护栏", "folder_path": str(ws_dir)})
                m = srv.db.add_member({"group_id": grp["id"], "name": "群主", "sw_id": "codex", "model": "gpt-5", "is_owner": True})
                th = srv.orch.create_plan_item_api(grp["id"], {"title": "主题"})["item"]
                t1 = srv.orch.create_plan_item_api(
                    grp["id"], {"parent_id": th["id"], "title": "待恢复任务", "assignee_name": "群主", "status": "waiting_quota"}
                )["item"]
                srv.db.update_group(
                    grp["id"],
                    {
                        "auto_continue": {"enabled": True, "reserve_floor_pct": 15, "max_steps_per_wake": 3, "member_ids": [m["id"]]},
                        "pending_approval": {"id": "ap-1", "command": "rm -rf /tmp/demo", "member_name": "群主"},
                    },
                )
                fup = srv.db.upsert_persistent_wakeup(
                    {
                        "group_id": grp["id"],
                        "member_id": m["id"],
                        "member_name": m["name"],
                        "title": "额度恢复唤醒",
                        "interval_sec": 300,
                        "max_attempts": 10,
                        "trigger_kind": "quota_resume",
                        "target_sw_id": "codex",
                        "target_plan_item_id": t1["id"],
                        "next_run_at": now - 10,
                    }
                )
                # Guardrail 5: Pending approval MUST block unattended wakeup!
                with mock.patch.object(srv.registry, "refresh_quotas", return_value=[]):
                    with mock.patch.object(srv.orch, "_run_member_turn_pipeline", new_callable=mock.AsyncMock) as m_pipe:
                        asyncio.run(srv.orch._process_due_followups())
                        m_pipe.assert_not_called()
                        self.assertIn("待你亲自审批", srv.db.get_followup(fup["id"])["last_probe_summary"])

                        # Clear pending approval & make timer due again -> now wakes cleanly and flips waiting_quota -> todo!
                        srv.db.update_group(grp["id"], {"pending_approval": None})
                        srv.db.update_followup(fup["id"], {"next_run_at": now - 5, "meta": {}})
                        asyncio.run(srv.orch._process_due_followups())
                        # Give scheduled create_task a tick inside a clean event loop? Check task status directly:
                        refreshed_t1 = next(x for x in srv.db.list_plan_items(grp["id"]) if x["id"] == t1["id"])
                        self.assertEqual(refreshed_t1["status"], "todo")
            finally:
                srv.db.close()

    def test_05_rate_limit_error_auto_defers_and_frontend_slash_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = pathlib.Path(tmp) / "data"
            ws_dir = pathlib.Path(tmp) / "ws"
            ws_dir.mkdir()
            srv = srv_mod.V5AppServer(data_dir, auto_scan_on_boot=False)
            try:
                srv.db.upsert_software(
                    {"id": "codex", "name": "Codex", "kind": "cli", "status": "connected", "models": ["gpt-5"], "default_model": "gpt-5"}
                )
                grp = srv.db.create_group({"name": "限流自动挂起测试", "goal": "测试", "folder_path": str(ws_dir)})
                m = srv.db.add_member({"group_id": grp["id"], "name": "开发", "sw_id": "codex", "model": "gpt-5", "is_owner": True})
                th = srv.orch.create_plan_item_api(grp["id"], {"title": "主题"})["item"]
                t1 = srv.orch.create_plan_item_api(
                    grp["id"], {"parent_id": th["id"], "title": "核心开发", "assignee_name": "开发", "status": "doing"}
                )["item"]
                srv.db.update_group(
                    grp["id"],
                    {"auto_continue": {"enabled": True, "reserve_floor_pct": 15, "max_steps_per_wake": 3, "member_ids": [m["id"]]}},
                )
                srv.orch._record_software_quota_error(
                    "codex",
                    "HTTP 429 rate limit exceeded, resets in 2h 30m",
                    group_id=grp["id"],
                    member_id=m["id"],
                )
                refreshed_t1 = next(x for x in srv.db.list_plan_items(grp["id"]) if x["id"] == t1["id"])
                self.assertEqual(refreshed_t1["status"], "waiting_quota")
                fups = [f for f in srv.db.list_followups(grp["id"], active_only=True) if f["trigger_kind"] == "quota_resume"]
                self.assertEqual(len(fups), 1)
                self.assertTrue(fups[0]["persist_across_restart"])
            finally:
                srv.db.close()

        root = pathlib.Path(__file__).resolve().parent.parent
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
        wb_js = (root / "web" / "v4_workbench.js").read_text(encoding="utf-8")
        self.assertIn('id="slash-dropdown"', html)
        self.assertIn('id="btn-insert-slash"', html)
        self.assertIn('id="auto-continue-status-bar"', html)
        self.assertIn("/持续完成", app_js)
        self.assertIn("/停止持续完成", app_js)
        self.assertIn("/记入需求池", app_js)
        self.assertIn("/刷新额度", app_js)
        self.assertIn("quota_resume", wb_js)


if __name__ == "__main__":
    unittest.main()
