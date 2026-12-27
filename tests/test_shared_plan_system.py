"""Offline tests for Phase 2: 3-Level Shared Task Plan, Collapsible Plan Card & Unassigned Backlog."""

from __future__ import annotations

import asyncio
import pathlib
import tempfile
import unittest

import server as server_mod
from unitable.harness import build_delivery_package
from unitable.plan_engine import (
    MAX_PLAN_DEPTH,
    build_compact_plan_context_for_member,
    build_plan_tree,
)
from unitable.tool_gateway import PlatformScope, PlatformToolGateway
from unitable.toolkit import ALL_UI_WIDGET_SPECS, UI_WIDGET_TYPES, build_normalized_widget_card


class SharedPlanSystemTests(unittest.TestCase):
    def _setup_group(self, srv: server_mod.V5AppServer) -> tuple[dict, dict, dict]:
        grp = srv.db.create_group(
            {
                "name": "共享计划测试组",
                "goal": "验证三层共享计划与待分配需求池",
                "folder_path": str(srv.db.workspaces_dir / "plan-test"),
            }
        )
        owner = srv.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "群主",
                "role_title": "统筹规划与验收",
                "is_owner": True,
                "role_kind": "owner",
                "perm": "exec",
            }
        )
        worker = srv.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "后端开发",
                "role_title": "核心逻辑实现",
                "is_owner": False,
                "role_kind": "worker",
                "perm": "write",
            }
        )
        return srv.db.get_group(grp["id"]) or grp, owner, worker

    def test_01_three_level_depth_guard_and_legacy_migration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = server_mod.V5AppServer(pathlib.Path(td), auto_scan_on_boot=False)
            try:
                grp = srv.db.create_group(
                    {
                        "name": "存量老群迁移测试",
                        "goal": "老群扁平步骤自动迁入三层计划",
                        "plan": [
                            {"title": "第一步：摸底代码", "owner": "后端开发", "criteria": "输出清单", "status": "done", "evidence": "#3"},
                            {"title": "第二步：补齐测试", "owner": "后端开发", "criteria": "全绿通过", "status": "doing", "evidence": ""},
                        ],
                    }
                )
                # Auto-migrates legacy flat steps into L1 default theme + L2 tasks
                items = srv.db.list_plan_items(grp["id"])
                tree = build_plan_tree(items)
                self.assertEqual(len(tree["themes"]), 1)
                self.assertEqual(len(tree["themes"][0]["children"]), 2)
                l2_first = tree["themes"][0]["children"][0]
                self.assertEqual(l2_first["depth"], 2)
                self.assertEqual(l2_first["status"], "done")
                self.assertEqual(l2_first["evidence_msg_no"], 3)

                # Adding L3 detail succeeds; adding L4 is strictly blocked!
                l3 = srv.db.create_plan_item(
                    {
                        "group_id": grp["id"],
                        "bucket": "plan",
                        "parent_id": l2_first["id"],
                        "title": "三级关键细节：核对边界异常",
                        "importance": "high",
                    }
                )
                self.assertEqual(l3["depth"], MAX_PLAN_DEPTH)
                with self.assertRaises(ValueError):
                    srv.db.create_plan_item(
                        {
                            "group_id": grp["id"],
                            "bucket": "plan",
                            "parent_id": l3["id"],
                            "title": "不允许的第四层",
                        }
                    )
            finally:
                srv.db.close()

    def test_02_worker_minor_vs_major_adjustment_and_card_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = server_mod.V5AppServer(pathlib.Path(td), auto_scan_on_boot=False)
            try:
                grp, owner, worker = self._setup_group(srv)
                # Owner creates L1 theme -> L2 task -> L3 detail
                th = srv.orch.create_plan_item_api(
                    grp["id"],
                    {"title": "账号额度与计划联动", "importance": "critical"},
                    actor_id=owner["id"],
                    actor_name=owner["name"],
                    actor_role="owner",
                )["item"]
                t2 = srv.orch.create_plan_item_api(
                    grp["id"],
                    {
                        "parent_id": th["id"],
                        "title": "实现共享计划后端接口",
                        "importance": "high",
                        "assignee_name": worker["name"],
                        "criteria": "接口单测通过",
                    },
                    actor_id=owner["id"],
                    actor_name=owner["name"],
                    actor_role="owner",
                )["item"]
                t3 = srv.orch.create_plan_item_api(
                    grp["id"],
                    {
                        "parent_id": t2["id"],
                        "title": "补齐三层深度拦截校验",
                        "assignee_name": worker["name"],
                    },
                    actor_id=worker["id"],
                    actor_name=worker["name"],
                    actor_role="worker",
                )["item"]

                # Minor worker adjustment on own L3 detail -> auto_applied + collapsed plan_card posted to group!
                minor_res = srv.orch.update_plan_item_api(
                    grp["id"],
                    t3["id"],
                    {"status": "blocked", "blocker_reason": "等待前置表结构迁移"},
                    actor_id=worker["id"],
                    actor_name=worker["name"],
                    actor_role="worker",
                    reason="执行中发现前置依赖未就绪",
                )
                self.assertTrue(minor_res["ok"])
                self.assertEqual(minor_res["approval_status"], "auto_applied")
                msgs_after_minor = srv.db.list_messages(grp["id"])
                minor_cards = [m.get("card") for m in msgs_after_minor if (m.get("card") or {}).get("card_kind") == "plan_card"]
                self.assertTrue(minor_cards)
                self.assertTrue(minor_cards[-1]["collapsed"])
                self.assertEqual(minor_cards[-1]["level"], 3)

                # Major worker adjustment (changing L2 criteria & importance) -> pending_owner + confirmation card!
                major_res = srv.orch.update_plan_item_api(
                    grp["id"],
                    t2["id"],
                    {"criteria": "仅做最小接口，不做回退", "importance": "low"},
                    actor_id=worker["id"],
                    actor_name=worker["name"],
                    actor_role="worker",
                    reason="范围过大建议缩减",
                )
                self.assertTrue(major_res["ok"])
                self.assertEqual(major_res["approval_status"], "pending_owner")
                # Original criteria must NOT be overwritten yet
                t2_before = srv.db.get_plan_item(t2["id"])
                assert t2_before is not None
                self.assertEqual(t2_before["criteria"], "接口单测通过")
                self.assertIsNotNone(t2_before["pending_change"])

                # Approve via unified widget card submission!
                pending_msg = next(
                    m for m in reversed(srv.db.list_messages(grp["id"]))
                    if (m.get("card") or {}).get("card_kind") == "plan_card"
                    and (m.get("card") or {}).get("approval_status") == "pending_owner"
                )
                sub_res = asyncio.run(
                    srv.orch.submit_widget_card(grp["id"], pending_msg["id"], {"card_kind": "plan_card", "action": "confirm"})
                )
                self.assertTrue(sub_res["ok"])
                t2_after = srv.db.get_plan_item(t2["id"])
                assert t2_after is not None
                self.assertEqual(t2_after["criteria"], "仅做最小接口，不做回退")
                self.assertEqual(t2_after["importance"], "low")
                self.assertIsNone(t2_after["pending_change"])
            finally:
                srv.db.close()

    def test_03_backlog_promote_gateway_plan_get_and_harness_visibility(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = server_mod.V5AppServer(pathlib.Path(td), auto_scan_on_boot=False)
            try:
                grp, owner, worker = self._setup_group(srv)
                # Add item to unassigned backlog pool via REST
                st_add, body_add = asyncio.run(
                    srv.route_api(
                        "POST",
                        f"/api/groups/{grp['id']}/plan/items",
                        {},
                        {"bucket": "backlog", "title": "支持导出周报 PDF", "importance": "low", "description": "以后再做"},
                    )
                )
                self.assertEqual(st_add, 200)
                bl_item = body_add["item"]
                self.assertEqual(bl_item["bucket"], "backlog")

                # Worker can query backlog & team plan via PlatformToolGateway `plan_get`
                gw = PlatformToolGateway(srv.db, pathlib.Path(td))
                w_scope = PlatformScope(
                    scope_kind="group_isolated",
                    scope_id=grp["id"],
                    group_id=grp["id"],
                    actor_role="worker",
                    actor_name=worker["name"],
                )
                self.assertIn("plan_get", [t["name"] for t in gw.list_tools_for_scope(w_scope)])
                bl_out = gw.call_tool(w_scope, "plan_get", {"view": "backlog"})
                self.assertTrue(bl_out["ok"])
                self.assertIn("支持导出周报 PDF", bl_out["text"])

                # Promote backlog item into formal plan via REST
                st_pr, body_pr = asyncio.run(
                    srv.route_api(
                        "POST",
                        f"/api/groups/{grp['id']}/plan/items/{bl_item['id']}/promote",
                        {},
                        {"assignee_name": worker["name"], "importance": "high"},
                    )
                )
                self.assertEqual(st_pr, 200)
                self.assertEqual(body_pr["item"]["bucket"], "plan")
                self.assertEqual(body_pr["item"]["depth"], 2)
                self.assertEqual(body_pr["item"]["assignee_name"], worker["name"])

                # Slot 6 compact context gives worker full visibility of own tasks + backlog count
                fresh_grp = srv.db.get_group(grp["id"])
                assert fresh_grp is not None
                ctx_txt, _ = build_compact_plan_context_for_member(
                    fresh_grp["plan_items"], worker["name"], is_coord=False
                )
                self.assertIn("支持导出周报 PDF", ctx_txt)
                self.assertIn("plan_get", ctx_txt)

                pkg = build_delivery_package(
                    group=fresh_grp,
                    member=worker,
                    all_messages=[],
                    direct_user_texts=["查看规划"],
                )
                self.assertIn("支持导出周报 PDF", pkg.get("full_prompt", ""))
            finally:
                srv.db.close()

    def test_04_plan_card_widget_spec_and_frontend_hooks(self) -> None:
        self.assertIn("plan_card", UI_WIDGET_TYPES)
        self.assertTrue(any(s.get("id") == "plan_card" and s.get("category") == "frontend_ui" for s in ALL_UI_WIDGET_SPECS))
        norm_pc = build_normalized_widget_card(
            {"type": "plan_card", "level": 3, "title": "三级细节子计划", "items": [{"title": "检查空值", "depth": 3}]},
            sender_name="后端开发",
        )
        self.assertIsNotNone(norm_pc)
        assert norm_pc is not None
        self.assertEqual(norm_pc["card_kind"], "plan_card")
        self.assertTrue(norm_pc["collapsed"])
        self.assertEqual(norm_pc["level"], 3)

        # Verify `form_card` range slider normalization works for Phase 3 readiness
        norm_fc = build_normalized_widget_card(
            {
                "type": "form_card",
                "title": "无人值守确认",
                "fields": [{"key": "reserve_floor_pct", "label": "保底预留余量", "kind": "range", "value": 15, "min": 0, "max": 50}],
            },
            sender_name="群主",
        )
        self.assertIsNotNone(norm_fc)
        assert norm_fc is not None
        self.assertEqual(norm_fc["fields"][0]["kind"], "range")

        root = pathlib.Path(__file__).resolve().parent.parent
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="wide-plan-dialog"', html)
        self.assertIn('id="inp-quick-backlog"', html)
        self.assertIn('id="btn-open-wide-plan"', html)
        self.assertIn('c.card_kind === "plan_card"', app_js)
        self.assertIn("openWidePlanModal", app_js)


if __name__ == "__main__":
    unittest.main()
