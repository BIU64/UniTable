#!/usr/bin/env python3
"""Deterministic Core Mechanism Verification Suite for UniTable V5.0 (Branch C)."""

from __future__ import annotations

import asyncio
import pathlib
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from unitable.connectors import SoftwareRegistry
from unitable.db import UniTableDB
from unitable.harness import build_delivery_package, extract_unitable_actions, verify_brief_quotes
from unitable.orchestrator import V5Orchestrator
from unitable.toolkit import drain_toolkit_outbox, normalize_to_outline, summarize_message_for_fold, sync_workspace_toolkit
from unitable.workspace import WorkspaceManager


class TestV5CoreMechanisms(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="unitable_v5_core_")
        self.base = pathlib.Path(self._tmp.name)
        self.db = UniTableDB(self.base / "data")
        self.ws = WorkspaceManager(self.db)
        self.reg = SoftwareRegistry(self.db)
        self.orch = V5Orchestrator(self.db, self.reg, self.ws)

    def tearDown(self) -> None:
        self.reg.close_all()
        self.db.close()
        self._tmp.cleanup()

    def test_01_public_log_and_gitignore(self) -> None:
        proj = self.base / "proj_a"
        proj.mkdir(parents=True, exist_ok=True)
        (proj / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
        log_path = self.ws.ensure_public_log(str(proj), "支付改造组", "完成防重复退款")
        self.assertTrue(log_path.exists())
        gi = (proj / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".unitable/", gi)

        rel = self.ws.append_public_log(str(proj), "支付改造组", 1, "我", "", "10:05", "请先检查 refund.py")
        self.assertEqual(rel, ".unitable/群聊记录-支付改造组.md")
        txt = log_path.read_text(encoding="utf-8")
        self.assertIn("#1", txt)
        self.assertIn("请先检查 refund.py", txt)

    def test_02_three_layer_context_fold_fullscope_and_pure_turn(self) -> None:
        grp = self.db.create_group({"name": "上下文组", "goal": "测试三层按需组装", "consensus": ["统一返回 JSON"]})
        m_rel = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-1", "perm": "write", "msg_scope": "related"})
        m_full = self.db.add_member({"group_id": grp["id"], "sw_id": "deepseek", "name": "deepseek-1", "perm": "read", "msg_scope": "full"})
        grp = self.db.get_group(grp["id"])
        assert grp is not None

        long_unrelated = "无直接关联的长讨论内容" * 45  # > 300 chars
        m1 = self.db.add_message({"group_id": grp["id"], "sender_id": "other", "sender_name": "antigravity-1", "text": long_unrelated})
        m2 = self.db.add_message({"group_id": grp["id"], "sender_id": "user", "sender_name": "我", "text": "@codex-1 请处理接口"})
        all_msgs = self.db.list_messages(grp["id"])

        # 1) Related scope folds >300-char unrelated message in Layer 2 with inline pointer to .unitable/ log, and never puts user turn in Layer 1
        pkg_rel = build_delivery_package(
            group=grp,
            member=m_rel,
            all_messages=all_msgs,
            direct_user_texts=["请按要求修改"],
            public_log_rel_path=".unitable/群聊记录-上下文组.md",
            pref_summary="偏好简洁",
        )
        self.assertEqual(pkg_rel["parts"]["version"], "v2_3layer")
        self.assertNotIn("请按要求修改", pkg_rel["parts"]["layer_state"])
        self.assertIn("[Folded unrelated long message]", pkg_rel["parts"]["layer_missed"])
        self.assertIn(".unitable/群聊记录-上下文组.md", pkg_rel["parts"]["layer_missed"])
        self.assertIn("@codex-1 请处理接口", pkg_rel["parts"]["layer_missed"])
        self.assertIn("请按要求修改", pkg_rel["parts"]["layer_turn"])

        # 2) Full scope (`完整内容`) never folds in Layer 2
        pkg_full = build_delivery_package(
            group=grp,
            member=m_full,
            all_messages=all_msgs,
            direct_user_texts=["请全局把关"],
            public_log_rel_path=".unitable/群聊记录-上下文组.md",
        )
        self.assertNotIn("[Folded unrelated long message]", pkg_full["parts"]["layer_missed"])
        self.assertIn(long_unrelated, pkg_full["parts"]["layer_missed"])

        # 3) Multi-select forward (`U-08`) puts full text of selected messages into Layer 3 (`layer_turn`), never Layer 1
        pkg_fwd = build_delivery_package(
            group=grp,
            member=m_rel,
            all_messages=all_msgs,
            direct_user_texts=["请参考我转发的 #1"],
            forwarded_msg_nos=[m1["msg_no"], m2["msg_no"]],
        )
        self.assertIn(long_unrelated, pkg_fwd["parts"]["layer_turn"])
        self.assertNotIn("请参考我转发的 #1", pkg_fwd["parts"]["layer_state"])

        # 4) Turn 2 with unchanged state & zero missed messages sends pure raw user text (`D-38`)
        self.db.update_member(m_rel["id"], {"last_seen_msg_no": m2["msg_no"], "synced_context": pkg_rel["new_synced_context"]})
        grp_t2 = self.db.get_group(grp["id"])
        assert grp_t2 is not None
        m_rel_t2 = next(x for x in grp_t2["members"] if x["id"] == m_rel["id"])
        m3 = self.db.add_message({"group_id": grp["id"], "sender_id": "user", "sender_name": "我", "text": "第二轮直接追问"})
        pkg_pure = build_delivery_package(
            group=grp_t2,
            member=m_rel_t2,
            all_messages=self.db.list_messages(grp["id"]),
            direct_user_texts=["第二轮直接追问"],
            public_log_rel_path=".unitable/群聊记录-上下文组.md",
            pref_summary="偏好简洁",
        )
        self.assertEqual(pkg_pure["parts"]["layer_state"], "")
        self.assertEqual(pkg_pure["parts"]["layer_missed"], "")
        self.assertEqual(pkg_pure["full_prompt"], "第二轮直接追问")

    def test_03_verbatim_quote_verification_and_fallback(self) -> None:
        grp = self.db.create_group({"name": "核对组", "goal": "防失真"})
        orig = self.db.add_message(
            {"group_id": grp["id"], "sender_id": "user", "sender_name": "我", "text": "退款超时时间必须设为 15 秒，不能改短。"}
        )
        msgs = self.db.list_messages(grp["id"])

        # Exact substring -> verified True
        ok_brief, ok_fallbacks = verify_brief_quotes(
            {"assignee": "codex-1", "task": "改配置", "quotes": [{"msgNo": orig["msg_no"], "speaker": "我", "text": "退款超时时间必须设为 15 秒"}]},
            msgs,
        )
        self.assertFalse(ok_brief["has_mismatch"])
        self.assertEqual(len(ok_fallbacks), 0)

        # 1-char alteration ("15 秒" -> "30 秒") -> mismatch detected + full fallback attached!
        bad_brief, bad_fallbacks = verify_brief_quotes(
            {"assignee": "codex-1", "task": "改配置", "quotes": [{"msgNo": orig["msg_no"], "speaker": "我", "text": "退款超时时间必须设为 30 秒"}]},
            msgs,
        )
        self.assertTrue(bad_brief["has_mismatch"])
        self.assertFalse(bad_brief["quotes"][0]["verified"])
        self.assertEqual(bad_fallbacks, [orig["msg_no"]])
        self.assertIn("退款超时时间必须设为 15 秒，不能改短。", bad_brief["quotes"][0]["full_fallback"])

    def test_04_single_writer_lock_snapshot_diff_restore_and_undo_rollback(self) -> None:
        proj = self.base / "proj_lock"
        proj.mkdir(parents=True, exist_ok=True)
        cfg = proj / "service.py"
        cfg.write_text("RETRY = 1\n", encoding="utf-8")

        grp = self.db.create_group({"name": "文件安全组", "goal": "测试锁与回滚", "folder_path": str(proj)})
        gid = grp["id"]

        # Single-writer lock serialization check
        order: list[str] = []

        async def run_locks() -> None:
            await self.ws.acquire_write_lock(str(proj), "m1", "codex-1")
            order.append("m1_acquired")

            async def m2_job() -> None:
                def on_wait(holder: dict | None) -> None:
                    order.append(f"m2_wait_on_{holder['member_name'] if holder else 'none'}")

                await self.ws.acquire_write_lock(str(proj), "m2", "antigravity-2", on_waiting_cb=on_wait)
                order.append("m2_acquired")
                self.ws.release_write_lock(str(proj), "m2")

            t2 = asyncio.create_task(m2_job())
            await asyncio.sleep(0.05)
            self.ws.release_write_lock(str(proj), "m1")
            order.append("m1_released")
            await t2

        asyncio.run(run_locks())
        self.assertEqual(order, ["m1_acquired", "m2_wait_on_codex-1", "m1_released", "m2_acquired"])

        # Snapshot + unified diff + restore + undo-decision rollback
        before = self.ws.capture_workspace_state(str(proj))
        cfg.write_text("RETRY = 3\nTIMEOUT = 10\n", encoding="utf-8")
        snaps = self.ws.record_turn_changes(
            group_id=gid, folder_path=str(proj), before_state=before, member_id="m1", member_name="codex-1", msg_no=5
        )
        self.assertEqual(len(snaps), 1)
        self.assertIn("+RETRY = 3", snaps[0]["diff_text"])

        # Restore snapshot
        res = self.ws.restore_snapshot(gid, snaps[0]["id"])
        self.assertTrue(res["ok"])
        self.assertEqual(cfg.read_text(encoding="utf-8"), "RETRY = 1\n")

        # Simulate auto-decision at #8 followed by file modification at #9, then Undo Decision!
        d_msg = self.db.add_message(
            {
                "group_id": gid,
                "sender_id": "m0",
                "sender_name": "owner-1",
                "card": {"card_kind": "disagree_card", "status": "auto_decided", "selected_id": "A", "options": [{"id": "A", "label": "方案A"}]},
            }
        )
        n_msg = self.db.add_message(
            {
                "group_id": gid,
                "sender_id": "m0",
                "sender_name": "owner-1",
                "kind": "notice",
                "card": {
                    "card_kind": "notice",
                    "summary": "代选方案A",
                    "undo_decision": {"disagree_msg_id": d_msg["id"], "decision_msg_no": d_msg["msg_no"], "consensus_entry": "选用方案A", "undone": False},
                },
            }
        )
        before2 = self.ws.capture_workspace_state(str(proj))
        cfg.write_text("RETRY = 99\n", encoding="utf-8")
        self.ws.record_turn_changes(
            group_id=gid, folder_path=str(proj), before_state=before2, member_id="m1", member_name="codex-1", msg_no=n_msg["msg_no"] + 1
        )
        prev = self.orch.preview_undo_decision(gid, n_msg["id"])
        self.assertEqual([f["rel_path"] for f in prev["modified_files"]], ["service.py"])

        exec_res = self.orch.execute_undo_decision(gid, n_msg["id"], ["service.py"])
        self.assertTrue(exec_res["ok"])
        self.assertEqual(cfg.read_text(encoding="utf-8"), "RETRY = 1\n")
        reopened = self.db.get_message(d_msg["id"])
        self.assertEqual(reopened["card"]["status"], "pending")

    def test_05_dispatch_hard_gate_evidence_and_manual_block(self) -> None:
        grp = self.db.create_group(
            {
                "name": "硬门控组",
                "goal": "测试档位拦截",
                "dispatch_mode": "manual",
                "plan": [{"id": "s1", "title": "第一步", "owner": "codex-1", "criteria": "通过", "status": "doing", "evidence": ""}],
            }
        )
        owner = self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "antigravity-1", "is_owner": True})
        worker = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-1", "is_owner": False})
        owner_msg = self.db.add_message({"group_id": grp["id"], "sender_id": owner["id"], "sender_name": owner["name"], "text": "检查"})

        # 1) Marking step `done` WITHOUT `evidenceMsgNo` MUST be rejected (`D-13`, `S03` Ch 1.3),
        #    and `dispatch_step` in `manual` mode MUST be intercepted!
        asyncio.run(
            self.orch._handle_owner_actions(
                grp["id"],
                owner,
                owner_msg,
                [
                    {"type": "update_plan", "stepIndex": 0, "status": "done"},  # missing evidenceMsgNo!
                    {"type": "dispatch_step", "targetMember": worker["name"], "stepIndex": 0, "brief": {"task": "偷跑派活", "criteria": "x"}},
                ],
                direct_from_user=True,
            )
        )
        after_grp = self.db.get_group(grp["id"])
        self.assertEqual(after_grp["plan"][0]["status"], "doing")  # blocked!
        msgs = self.db.list_messages(grp["id"])
        self.assertTrue(any("未附消息编号依据" in (m.get("text") or "") for m in msgs))
        self.assertTrue(any("当前自动调度为「手动」档" in (m.get("text") or "") for m in msgs))
        self.assertFalse(any(m.get("brief") for m in msgs))

    def test_06_preferences_versioning_and_db_backup_restore(self) -> None:
        p0 = self.db.get_current_preferences()
        p1 = self.db.save_new_preference_version(
            version_label="v1.1 测试版",
            fixed_rules=["新规矩1"],
            summary_text="更新后的偏好摘要",
            topics=p0["topics"],
        )
        self.assertEqual(self.db.get_current_preferences()["id"], p1["id"])
        restored = self.db.restore_preference_version(p0["id"])
        self.assertIsNotNone(restored)
        self.assertEqual(self.db.get_current_preferences()["summary_text"], p0["summary_text"])
        self.assertEqual(self.db.get_current_preferences()["fixed_rules"], p0["fixed_rules"])

        bk = self.db.create_backup("单元测试备份")
        self.db.create_group({"name": "备份后临时组", "goal": "会被还原掉"})
        self.assertEqual(len(self.db.list_groups()), 1)
        ok = self.db.restore_backup(bk["name"])
        self.assertTrue(ok)
        self.assertEqual(len(self.db.list_groups()), 0)

    def test_07_dynamic_slot_sync_propagation(self) -> None:
        """Verify non-hardcoded per-member module change sync (D-30)."""
        grp = self.db.create_group(
            {
                "name": "动态增量校验组",
                "goal": "目标版本A：先完成基础登录",
                "consensus": ["共识1：仅用标准库"],
            }
        )
        self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "ag-owner", "is_owner": True, "perm": "read"})
        m_codex = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-1", "perm": "write"})
        m_ds = self.db.add_member({"group_id": grp["id"], "sw_id": "deepseek", "name": "ds-1", "perm": "read"})
        grp = self.db.get_group(grp["id"])
        assert grp is not None

        pref_txt = self.db.get_current_preferences()["summary_text"]
        u1 = self.db.add_message({"group_id": grp["id"], "sender_id": "user", "sender_name": "我", "text": "@codex-1 @ds-1 开工"})
        msgs = self.db.list_messages(grp["id"])

        # Turn 1 for both codex-1 and ds-1 -> initial delivery of group_goal & group_consensus
        pkg_c1 = build_delivery_package(group=grp, member=m_codex, all_messages=msgs, direct_user_texts=["开工"], pref_summary=pref_txt)
        pkg_d1 = build_delivery_package(group=grp, member=m_ds, all_messages=msgs, direct_user_texts=["开工"], pref_summary=pref_txt)
        c1_states = {x["key"]: x["status"] for x in pkg_c1["sync_manifest"]}
        self.assertEqual(c1_states["group_goal"], "initial")
        self.assertEqual(c1_states["group_consensus"], "initial")
        self.db.update_member(m_codex["id"], {"last_seen_msg_no": u1["msg_no"], "synced_context": pkg_c1["new_synced_context"]})
        self.db.update_member(m_ds["id"], {"last_seen_msg_no": u1["msg_no"], "synced_context": pkg_d1["new_synced_context"]})

        # Turn 2 for codex-1 with NO module changes -> all modules unchanged & omitted!
        grp2 = self.db.get_group(grp["id"])
        assert grp2 is not None
        m_codex = next(m for m in grp2["members"] if m["name"] == "codex-1")
        u2 = self.db.add_message({"group_id": grp["id"], "sender_id": "user", "sender_name": "我", "text": "@codex-1 继续"})
        msgs = self.db.list_messages(grp["id"])
        pkg_c2 = build_delivery_package(group=grp2, member=m_codex, all_messages=msgs, direct_user_texts=["继续"], pref_summary=pref_txt)
        c2_states = {x["key"]: x["status"] for x in pkg_c2["sync_manifest"]}
        self.assertEqual(c2_states["group_goal"], "unchanged")
        self.assertEqual(c2_states["rules"], "unchanged")
        self.assertEqual(c2_states["group_consensus"], "unchanged")
        self.assertNotIn("目标版本A", pkg_c2["full_prompt"])
        self.db.update_member(m_codex["id"], {"last_seen_msg_no": u2["msg_no"], "synced_context": pkg_c2["new_synced_context"]})

        # Now update group goal AND append consensus item #2!
        self.db.update_group(
            grp["id"],
            {
                "goal": "目标版本B：支持扫码与短信双登录",
                "consensus": ["共识1：仅用标准库", "共识2：验证码有效期5分钟"],
            },
        )
        grp3 = self.db.get_group(grp["id"])
        assert grp3 is not None
        m_codex = next(m for m in grp3["members"] if m["name"] == "codex-1")
        m_ds = next(m for m in grp3["members"] if m["name"] == "ds-1")
        u3 = self.db.add_message({"group_id": grp["id"], "sender_id": "user", "sender_name": "我", "text": "按新目标推进"})
        msgs = self.db.list_messages(grp["id"])

        # Both codex-1 AND ds-1 must receive the updated goal and only the newly appended consensus2!
        pkg_c3 = build_delivery_package(group=grp3, member=m_codex, all_messages=msgs, direct_user_texts=["按新目标推进"], pref_summary=pref_txt)
        c3_states = {x["key"]: x["status"] for x in pkg_c3["sync_manifest"]}
        self.assertEqual(c3_states["group_goal"], "updated")
        self.assertEqual(c3_states["group_consensus"], "updated")
        self.assertEqual(c3_states["rules"], "unchanged")
        self.assertIn("目标版本B：支持扫码与短信双登录", pkg_c3["full_prompt"])
        self.assertIn("共识2：验证码有效期5分钟", pkg_c3["full_prompt"])
        self.assertNotIn("共识1：仅用标准库", pkg_c3["parts"]["layer_state"])  # smart append-only diff!
        self.db.update_member(m_codex["id"], {"last_seen_msg_no": u3["msg_no"], "synced_context": pkg_c3["new_synced_context"]})

        # ds-1 had NOT spoken since Turn 1 -> on its next turn it STILL gets the updated goal & consensus!
        pkg_d3 = build_delivery_package(group=grp3, member=m_ds, all_messages=msgs, direct_user_texts=["按新目标推进"], pref_summary=pref_txt)
        d3_states = {x["key"]: x["status"] for x in pkg_d3["sync_manifest"]}
        self.assertEqual(d3_states["group_goal"], "updated")
        self.assertEqual(d3_states["group_consensus"], "updated")
        self.assertIn("目标版本B：支持扫码与短信双登录", pkg_d3["full_prompt"])

    def test_08_phase2_isolated_copies_3way_diff_and_merge(self) -> None:
        """Verify Phase-2 lock-free isolated copies, clean merge, conflict detection, and pre-merge backup (D-34)."""
        proj = self.base / "proj_iso"
        proj.mkdir(parents=True, exist_ok=True)
        (proj / "a.py").write_text("x = 1\n", encoding="utf-8")
        (proj / "b.py").write_text("y = 1\n", encoding="utf-8")
        (proj / "shared.py").write_text("v = 'init'\n", encoding="utf-8")

        grp = self.db.create_group({"name": "并行副本测试组", "goal": "双副本并行修改与冲突合并", "folder_path": str(proj)})
        self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "ag-owner", "is_owner": True, "perm": "read"})
        m_a = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-a", "perm": "write", "workspace_mode": "isolated"})
        m_b = self.db.add_member({"group_id": grp["id"], "sw_id": "deepseek", "name": "ds-b", "perm": "write", "workspace_mode": "isolated"})
        grp = self.db.get_group(grp["id"])
        assert grp is not None

        dir_a = pathlib.Path(self.ws.ensure_member_workspace(grp, m_a))
        dir_b = pathlib.Path(self.ws.ensure_member_workspace(grp, m_b))
        self.assertNotEqual(dir_a, proj.resolve())
        self.assertNotEqual(dir_b, proj.resolve())
        self.assertNotEqual(dir_a, dir_b)

        # Parallel edits to disjoint files
        (dir_a / "a.py").write_text("x = 42\n", encoding="utf-8")
        (dir_b / "b.py").write_text("y = 99\n", encoding="utf-8")

        copies = self.ws.inspect_isolated_copies(grp["id"])
        by_name = {c["member_name"]: c for c in copies}
        self.assertEqual(by_name["codex-a"]["clean_count"], 1)
        self.assertEqual(by_name["ds-b"]["clean_count"], 1)

        r1 = self.ws.merge_isolated_copy(grp["id"], m_a["id"], resolution="only_clean")
        r2 = self.ws.merge_isolated_copy(grp["id"], m_b["id"], resolution="only_clean")
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertEqual((proj / "a.py").read_text("utf-8"), "x = 42\n")
        self.assertEqual((proj / "b.py").read_text("utf-8"), "y = 99\n")

        # Simulate concurrent conflicting edit on shared.py (both main and codex-a copy diverge from base)
        (proj / "shared.py").write_text("v = 'main_edit'\n", encoding="utf-8")
        (dir_a / "shared.py").write_text("v = 'copy_edit'\n", encoding="utf-8")
        copies_conf = self.ws.inspect_isolated_copies(grp["id"])
        ca = next(c for c in copies_conf if c["member_name"] == "codex-a")
        self.assertEqual(ca["conflict_count"], 1)

        # only_clean must NOT overwrite conflicting file
        skip_res = self.ws.merge_isolated_copy(grp["id"], m_a["id"], resolution="only_clean")
        self.assertEqual((proj / "shared.py").read_text("utf-8"), "v = 'main_edit'\n")
        self.assertEqual(len(skip_res["skipped_conflicts"]), 1)

        # Explicit take_copy resolves conflict AND records snapshot of main_edit
        take_res = self.ws.merge_isolated_copy(
            grp["id"], m_a["id"], resolution="take_copy", rel_paths=["shared.py"]
        )
        self.assertTrue(take_res["ok"])
        self.assertEqual((proj / "shared.py").read_text("utf-8"), "v = 'copy_edit'\n")
        snaps = self.db.list_file_snapshots(grp["id"], "shared.py")
        self.assertTrue(any("main_edit" in (s.get("before_content") or "") for s in snaps))

    def test_09_phase2_pm_board_and_owner_update_member(self) -> None:
        """Verify Phase-2 PM progress board & Owner update_member action (D-33, D-35)."""
        grp = self.db.create_group({"name": "项目经理协同组", "goal": "完成接口与压测"})
        owner = self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "ag-owner", "is_owner": True, "perm": "read"})
        pm = self.db.add_member({"group_id": grp["id"], "sw_id": "deepseek", "name": "ds-pm", "perm": "read", "role_kind": "pm", "role_title": "项目经理"})
        worker = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-1", "perm": "write", "effort": "low"})
        pm_msg = self.db.add_message({"group_id": grp["id"], "sender_id": pm["id"], "sender_name": pm["name"], "text": "更新进展看板"})
        own_msg = self.db.add_message({"group_id": grp["id"], "sender_id": owner["id"], "sender_name": owner["name"], "text": "调整推理档位"})

        # 1. PM emits pm_board action
        asyncio.run(
            self.orch._handle_owner_actions(
                grp["id"],
                pm,
                pm_msg,
                [
                    {
                        "type": "pm_board",
                        "goalProgress": "接口代码已合并，等待压测验收",
                        "stepSummary": "已完成 1/2 步",
                        "risks": "无偏题风险",
                        "needsUser": "确认压测并发参数",
                    }
                ],
                direct_from_user=False,
            )
        )
        g_after = self.db.get_group(grp["id"])
        assert g_after is not None
        self.assertEqual(g_after["pm_board"]["goal_progress"], "接口代码已合并，等待压测验收")
        self.assertEqual(g_after["pm_board"]["updated_by"], "ds-pm")

        # 2. Group Owner emits update_member action to adjust codex-1's effort to high
        asyncio.run(
            self.orch._handle_owner_actions(
                grp["id"],
                owner,
                own_msg,
                [
                    {
                        "type": "update_member",
                        "targetMember": "codex-1",
                        "effort": "high",
                    }
                ],
                direct_from_user=True,
            )
        )
        w_after = self.db.get_member(worker["id"])
        assert w_after is not None
        self.assertEqual(w_after["effort"], "high")

    def test_10_owner_exclusive_add_member_skill_and_role_gate(self) -> None:
        """Verify D-36: Owner-only propose_add_member role gate + cross-model skill_catalog incremental sync + 1-owner lineup."""
        lineups = self.db.list_templates("lineup")
        self.assertTrue(any(t["id"] == "tpl-lineup-owner1" and len(t["lineup_members"]) == 1 for t in lineups))

        # Seed connected softwares so any model acting as Group Owner receives skill_catalog
        self.db.upsert_software({"id": "codex", "name": "Codex", "kind": "codex_app_server", "status": "connected", "models": ["gpt-6.1-sol"], "default_model": "gpt-6.1-sol"})
        self.db.upsert_software({"id": "deepseek", "name": "DeepSeek", "kind": "acp", "status": "connected", "models": ["deepseek-chat"], "default_model": "deepseek-chat"})

        # Create group where DeepSeek is the Group Owner (proving cross-model Owner universality!)
        grp = self.db.create_group({"name": "单群主起步组", "goal": "按需拉人协作"})
        owner = self.db.add_member({"group_id": grp["id"], "sw_id": "deepseek", "name": "ds-owner", "is_owner": True, "perm": "read"})
        worker = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-1", "is_owner": False, "perm": "write"})
        grp_full = self.db.get_group(grp["id"])
        assert grp_full is not None

        pkg1 = build_delivery_package(
            group=grp_full,
            member=owner,
            all_messages=[],
            direct_user_texts=["请拉一个写测试的帮手"],
            connected_softwares=self.db.list_softwares(),
            role_templates=self.db.list_templates("role"),
        )
        self.assertIn("You are the sole Group Owner", pkg1["full_prompt"])
        self.assertIn("propose_add_member", pkg1["full_prompt"])
        self.assertIn("gpt-6.1-sol", pkg1["full_prompt"])
        s1 = {x["key"]: x["status"] for x in pkg1["sync_manifest"]}
        self.assertEqual(s1["skill_catalog"], "initial")

        # Turn 2 for Owner: skill_catalog unchanged -> omitted!
        self.db.update_member(owner["id"], {"synced_context": pkg1["new_synced_context"]})
        owner_t2 = self.db.get_member(owner["id"])
        assert owner_t2 is not None
        pkg2 = build_delivery_package(
            group=grp_full,
            member=owner_t2,
            all_messages=[],
            direct_user_texts=["继续"],
            connected_softwares=self.db.list_softwares(),
            role_templates=self.db.list_templates("role"),
        )
        s2 = {x["key"]: x["status"] for x in pkg2["sync_manifest"]}
        self.assertEqual(s2["skill_catalog"], "unchanged")

        # Non-owner worker tries to emit propose_add_member -> MUST BE BLOCKED!
        w_msg = self.db.add_message({"group_id": grp["id"], "sender_id": worker["id"], "sender_name": worker["name"], "text": "越权拉人尝试"})
        asyncio.run(
            self.orch._handle_owner_actions(
                grp["id"],
                worker,
                w_msg,
                [{"type": "propose_add_member", "swId": "codex", "model": "gpt-6.1-sol", "roleTitle": "越权成员"}],
                direct_from_user=True,
            )
        )
        w_msg_after = self.db.get_message(w_msg["id"])
        assert w_msg_after is not None
        self.assertIsNone(w_msg_after.get("card"))
        self.assertEqual(len(self.db.list_members(grp["id"])), 2)

        # Group Owner emits propose_add_member -> creates propose_member_card, and confirming adds the new member!
        o_msg = self.db.add_message({"group_id": grp["id"], "sender_id": owner["id"], "sender_name": owner["name"], "text": "我为你推荐一名测试帮手"})
        asyncio.run(
            self.orch._handle_owner_actions(
                grp["id"],
                owner,
                o_msg,
                [{"type": "propose_add_member", "swId": "codex", "model": "gpt-6.1-sol", "perm": "exec", "roleTitle": "测试核验", "rolePrompt": "负责编写单测"}],
                direct_from_user=True,
            )
        )
        o_msg_after = self.db.get_message(o_msg["id"])
        assert o_msg_after is not None and o_msg_after.get("card") is not None
        self.assertEqual(o_msg_after["card"]["card_kind"], "propose_member_card")
        res_conf = asyncio.run(self.orch.confirm_propose_member_card(grp["id"], o_msg["id"], {"action": "confirm"}))
        self.assertTrue(res_conf["ok"])
        self.assertEqual(len(self.db.list_members(grp["id"])), 3)

    def test_11_dual_entry_ai_draft_plan_step(self) -> None:
        """Verify D-37: Worker/Owner chat propose_plan_step confirmation card + step insertion."""
        grp = self.db.create_group({"name": "步骤代拟测试组", "goal": "实现严格核验", "plan": [{"id": "s1", "title": "编写初版", "owner": "codex-1", "criteria": "跑通主流程", "status": "todo"}]})
        self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "ag-owner", "is_owner": True, "perm": "read"})
        worker = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-1", "is_owner": False, "perm": "write", "model": "gpt-old"})

        w_msg = self.db.add_message({"group_id": grp["id"], "sender_id": worker["id"], "sender_name": worker["name"], "text": "建议增加并发边界检查步骤"})
        # Simulate worker follow-up emitting propose_plan_step
        card_payload = {
            "card_kind": "propose_step_card",
            "status": "pending",
            "proposed_by": worker["name"],
            "title": "高并发重复提交核验",
            "after_step_index": 0,
            "owner": "codex-1",
            "recommended_model": "gpt-6.1-sol",
            "criteria": "并发10次请求仅成功入账1次并附单测结果编号",
            "reason": "防止并发重入",
        }
        self.db.update_message(w_msg["id"], {"card": card_payload, "needs_me": True})
        res = self.orch.confirm_propose_step_card(grp["id"], w_msg["id"], {"action": "confirm", "apply_recommended_model": True})
        self.assertTrue(res["ok"])
        g_after = self.db.get_group(grp["id"])
        assert g_after is not None
        self.assertEqual(len(g_after["plan"]), 2)
        self.assertEqual(g_after["plan"][1]["title"], "高并发重复提交核验")
        w_after = self.db.get_member(worker["id"])
        assert w_after is not None
        self.assertEqual(w_after["model"], "gpt-6.1-sol")

    def test_12_eval_report_regressions_p01_to_p14(self) -> None:
        """Verify key evaluation report fixes: search_all wildcards, file-as-folder guard, rename cascade, external attachments, builtin template guard."""
        # P-04: Passing a regular file as folder_path raises friendly ValueError
        f_bad = self.base / "not_a_dir.txt"
        f_bad.write_text("hi", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.db.create_group({"name": "错误路径组", "goal": "测试", "folder_path": str(f_bad)})

        # P-12: Member rename rejects whitespace & duplicates, and cascades to plan[i]["owner"]
        grp = self.db.create_group({"name": "改名联动组", "goal": "测试", "plan": [{"id": "s1", "title": "步骤一", "owner": "codex-1", "criteria": "ok", "status": "todo"}]})
        self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "ag-owner", "is_owner": True})
        m_c = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-1", "is_owner": False})
        with self.assertRaises(ValueError):
            self.db.update_member(m_c["id"], {"name": "bad name"})
        with self.assertRaises(ValueError):
            self.db.update_member(m_c["id"], {"name": "ag-owner"})
        self.db.update_member(m_c["id"], {"name": "codex-fast"})
        g_ren = self.db.get_group(grp["id"])
        assert g_ren is not None
        self.assertEqual(g_ren["plan"][0]["owner"], "codex-fast")

        # P-06: External attachments saved into <folder_path>/attachments/
        import base64
        saved = self.ws.save_uploaded_attachments(grp["id"], [{"name": "spec.md", "content_b64": base64.b64encode(b"# Spec\n").decode("ascii")}])
        self.assertEqual(saved, ["attachments/spec.md"])
        self.assertTrue((pathlib.Path(g_ren["folder_path"]) / "attachments/spec.md").exists())

        # P-01: search_all escapes % and _ properly
        self.db.add_message({"group_id": grp["id"], "sender_id": "user", "sender_name": "我", "text": "正常消息不含百分号"})
        s_res = self.db.search_all("100%")
        self.assertEqual(len(s_res["groups"]), 0)

        # P-14: Built-in templates cannot be deleted
        with self.assertRaises(ValueError):
            self.db.delete_template("tpl-owner-default")

    def test_13_three_level_outline_and_smart_fold_summary(self) -> None:
        """Verify S08 Ch 1 & Ch 4: bracket-safe 3-level outline normalizer + headline/file smart fold summary."""
        dense_brief_task = (
            "执行【第 3b 小步：补完 js/enemies.js 下半部分（命中判定、绕箱寻路开火与范围伤害管理器）】。"
            "在现有 js/enemies.js 中补充 createManager(scene) 并导出到 ns.Enemies，新增代码严格控制在 95~115 行以内："
            "1. spawn(type, spawnIdx)：在 Map.ENEMY_SPAWNS 对应出口生成敌人并绑定初始路点 wp；"
            "2. raycastHit(origin, dir, maxDist)：纯数学检测所有存活敌人的头部球体（y+1.56*scale, r=0.24*scale，记 headshot:true）"
            "和身体盒（记 headshot:false），返回最近命中 { enemy, distance, point, headshot } 或 null；"
            "3. applyDamage(enemy, amount, headshot) 与 damageInRadius(center, radius, maxDmg)（手雷爆炸按距离衰减扣血）；"
            "4. update(dt, playerState, onShootPlayer)：阵亡敌兵播放仰倒消失；存活敌兵通过 Map.hasLineOfSight 检测玩家视线——"
            "被集装箱挡住时沿 Map.WAYPOINTS 推进，看到玩家时转向横移点射，全程调 Map.resolveCylinder 防穿墙；"
            "5. 提供 getAliveCount() 与 reset()。"
        )
        out = normalize_to_outline(dense_brief_task)
        self.assertIn("createManager(scene)", out["summary"])
        self.assertEqual(len(out["items"]), 5)
        self.assertTrue(out["items"][0]["text"].startswith("spawn(type, spawnIdx)"))
        # Function signature commas/semicolons inside parentheses or braces must stay intact!
        self.assertIn("raycastHit(origin, dir, maxDist)", out["items"][1]["text"])
        # Item 4 has Lv2 children AND Lv3 grandchildren (`——` split into conditional sub-points), capped at 3 levels
        self.assertGreaterEqual(len(out["items"][3]["children"]), 2)
        self.assertGreaterEqual(len(out["items"][3]["children"][-1]["children"]), 2)

        long_msg = {
            "text": "## 1. 完成碰撞检测重构\n这里是详细实现过程说明…\n## 2. 补齐边界测试\n单测全部通过。",
            "files": ["js/enemies.js", "tests/test_enemies.js（独立副本待合并）"],
        }
        fold_sum = summarize_message_for_fold(long_msg)
        self.assertIn("完成碰撞检测重构", fold_sum)
        self.assertIn("补齐边界测试", fold_sum)
        self.assertIn("js/enemies.js", fold_sum)

    def test_14_progressive_toolkit_cli_and_universal_widget_callback(self) -> None:
        """Verify S08 Ch 2 & Ch 3: `.unitable/toolkit/` progressive files, `unitable-tool` CLI, worker `choice_card` without waking Owner, and callback."""
        import subprocess

        grp = self.db.create_group({"name": "组件库验证组", "goal": "验证全员组件库与按需目录", "dispatch_mode": "plan"})
        owner = self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "ag-owner", "is_owner": True, "perm": "read"})
        worker = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "name": "codex-1", "is_owner": False, "perm": "exec"})
        prefs = self.db.get_current_preferences()
        self.ws.ensure_public_log(grp["folder_path"], grp["name"], grp["goal"])
        sync_workspace_toolkit(grp["folder_path"], prefs=prefs)
        m1 = self.db.add_message({"group_id": grp["id"], "sender_id": "user", "sender_name": "我", "text": "第一条测试消息内容"})
        self.ws.append_public_log(grp["folder_path"], grp["name"], m1["msg_no"], m1["sender_name"], "", m1["time_str"], m1["text"])

        tk_dir = pathlib.Path(grp["folder_path"]) / ".unitable" / "toolkit"
        self.assertTrue((tk_dir / "INDEX.md").exists())
        self.assertTrue((tk_dir / "ui" / "choice-card.md").exists())
        self.assertTrue((tk_dir / "prefs" / "PREFS_INDEX.md").exists())
        cli_bin = tk_dir / "bin" / "unitable-tool"
        self.assertTrue(cli_bin.exists())

        # 1) Test `unitable-tool read-messages 1`
        r_read = subprocess.run([sys.executable, str(cli_bin), "read-messages", "1"], capture_output=True, text=True, check=True)
        self.assertIn("第一条测试消息内容", r_read.stdout)

        # 2) Test `unitable-tool validate` catches missing required fields
        r_bad = subprocess.run([sys.executable, str(cli_bin), "validate", '{"type":"choice_card","title":"缺选项"}'], capture_output=True, text=True)
        self.assertNotEqual(r_bad.returncode, 0)
        self.assertIn("缺少必填字段", r_bad.stderr)

        # 3) Test `unitable-tool emit` + `drain_toolkit_outbox` + worker emitting `choice_card`
        valid_json = '{"type":"choice_card","title":"存储路线选择","options":[{"id":"A","label":"SQLite","recommended":true},{"id":"B","label":"JSON"}]}'
        r_emit = subprocess.run([sys.executable, str(cli_bin), "emit", valid_json], capture_output=True, text=True, check=True)
        self.assertIn("已校验并提交", r_emit.stdout)
        drained = drain_toolkit_outbox(grp["folder_path"])
        self.assertEqual(len(drained), 1)

        w_msg = self.db.add_message({"group_id": grp["id"], "sender_id": worker["id"], "sender_name": worker["name"], "text": "请拍板存储方案："})
        asyncio.run(self.orch._handle_owner_actions(grp["id"], worker, w_msg, drained, direct_from_user=False))
        w_msg_after = self.db.get_message(w_msg["id"])
        assert w_msg_after is not None and w_msg_after.get("card") is not None
        self.assertEqual(w_msg_after["card"]["card_kind"], "choice_card")
        self.assertTrue(w_msg_after["needs_me"])

        # Worker finished with a pending `needs_me` card MUST NOT wake Group Owner prematurely (`S08` Ch 4)!
        asyncio.run(self.orch._after_worker_finished(grp["id"], worker, w_msg_after))
        self.assertEqual(len(self.orch._member_tasks), 0)

        # User confirms `choice_card` -> card collapses (`confirmed`) and sends structured confirmation message to `@codex-1`
        sub_res = asyncio.run(
            self.orch.submit_widget_card(grp["id"], w_msg["id"], {"card_kind": "choice_card", "action": "confirm", "selected_id": "A", "note": "保持单文件"})
        )
        self.assertTrue(sub_res["ok"])
        self.assertEqual(sub_res["message"]["card"]["status"], "confirmed")
        self.assertFalse(sub_res["message"]["needs_me"])
        all_msgs = self.db.list_messages(grp["id"])
        self.assertTrue(any("@codex-1" in (m.get("text") or "") and "SQLite" in (m.get("text") or "") for m in all_msgs))

        # Also verify `unitable-ui` fence extraction
        clean_t, acts = extract_unitable_actions('请看预览：\n```unitable-ui\n{"type":"sandbox_preview","title":"HUD","html":"<b>OK</b>"}\n```')
        self.assertEqual(clean_t, "请看预览：")
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["type"], "sandbox_preview")

    def test_15_group_delete_cascade_and_folder_protection(self) -> None:
        """Verify D-40 & S08 Ch 4: complete group deletion cleans DB, isolated copies, and group folder while protecting OS roots."""
        proj_dir = self.base / "to_be_deleted_project"
        proj_dir.mkdir(parents=True, exist_ok=True)
        (proj_dir / "main.py").write_text("print('hello')\n", encoding="utf-8")

        grp = self.db.create_group({"name": "待彻底删除组", "goal": "验证连带文件夹删除", "folder_path": str(proj_dir)})
        self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "ag-owner", "is_owner": True, "perm": "read"})
        iso_m = self.db.add_member(
            {"group_id": grp["id"], "sw_id": "codex", "name": "codex-iso", "is_owner": False, "perm": "write", "workspace_mode": "isolated"}
        )
        iso_path = pathlib.Path(self.ws.ensure_member_workspace(grp, iso_m))
        self.assertTrue(iso_path.exists())

        # Create a Butler card pointing to this group so we verify its status updates to `group_deleted`
        bm = self.db.add_butler_message(
            {
                "sender": "butler",
                "text": "已为你推荐建群",
                "card": {"card_kind": "butler_group_card", "status": "confirmed", "group_name": grp["name"], "created_group_id": grp["id"]},
            }
        )

        # Protected OS roots MUST NEVER be deleted
        self.assertTrue(self.ws.is_protected_system_path(str(pathlib.Path.home())))
        self.assertTrue(self.ws.is_protected_system_path(str(pathlib.Path.home() / "Documents")))
        self.assertFalse(self.ws.is_protected_system_path(str(proj_dir)))

        res = asyncio.run(self.orch.delete_group_completely(grp["id"], delete_folder=True))
        self.assertTrue(res["ok"])
        self.assertTrue(res["workspace_cleanup"]["deleted_main_folder"])
        self.assertFalse(proj_dir.exists())
        self.assertFalse(iso_path.exists())
        self.assertIsNone(self.db.get_group(grp["id"]))
        self.assertEqual(len(self.db.list_members(grp["id"])), 0)
        self.assertEqual(len(self.db.list_messages(grp["id"])), 0)

        bm_after = next(x for x in self.db.list_butler_messages() if x["id"] == bm["id"])
        self.assertEqual(bm_after["card"]["status"], "group_deleted")

    def test_16_boot_orphan_recovery_live_progress_and_retry(self) -> None:
        """Verify D-41: boot orphan healing, ACP/Codex tool telemetry summaries, and 1-click retry_member_message."""
        from unitable.connectors import _summarize_acp_tool_event, _summarize_codex_item_event

        acp_info = _summarize_acp_tool_event(
            {"sessionUpdate": "tool_call", "title": "Write file", "kind": "edit", "locations": [{"path": "/tmp/proj/js/enemies.js"}]},
            "/tmp/proj",
        )
        assert acp_info is not None
        self.assertIn("enemies.js", acp_info["label"])

        codex_info = _summarize_codex_item_event(
            "item/started",
            {"item": {"type": "commandExecution", "command": "node --check js/enemies.js"}},
            "/tmp/proj",
        )
        assert codex_info is not None
        self.assertIn("node --check", codex_info["label"])

        # Seed a simulated orphaned empty-text mid-turn message & stale running member, then re-open DB
        proj_dir = self.base / "cs_game_proj"
        proj_dir.mkdir(parents=True, exist_ok=True)
        self.db.upsert_software(
            {"id": "antigravity", "name": "Antigravity", "kind": "custom_cli", "status": "connected", "models": ["gemini-3.8-flash"], "default_model": "gemini-3.8-flash"}
        )
        grp = self.db.create_group({"name": "网页射击游戏组", "goal": "实现射击场景", "folder_path": str(proj_dir)})
        owner = self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "name": "antig-1", "is_owner": True, "perm": "read"})
        worker = self.db.add_member(
            {"group_id": grp["id"], "sw_id": "antigravity", "name": "antig-2", "is_owner": False, "perm": "write", "state": "running", "action_text": "正在回复"}
        )
        self.db.add_message(
            {
                "group_id": grp["id"],
                "sender_id": owner["id"],
                "sender_name": owner["name"],
                "sender_role": "群主",
                "text": "@antig-2 请完成武器与敌人模块",
                "brief": {"assignee": "antig-2", "task": "实现 js/weapons.js", "criteria": "node --check 通过"},
            }
        )
        orphan_msg = self.db.add_message(
            {
                "group_id": grp["id"],
                "sender_id": worker["id"],
                "sender_name": worker["name"],
                "sender_role": "主力代码实现",
                "text": "",
                "exec_meta": {"active": True, "phase": "正在处理…"},
            }
        )

        # Re-opening DB triggers recover_orphaned_runtime_state() automatically
        db2 = UniTableDB(self.base / "data")
        try:
            healed_mem = db2.get_member(worker["id"])
            assert healed_mem is not None
            self.assertEqual(healed_mem["state"], "idle")

            healed_msg = db2.get_message(orphan_msg["id"])
            assert healed_msg is not None
            self.assertTrue(healed_msg["interrupted"])
            self.assertIn("中断", healed_msg["text"])
            self.assertFalse(healed_msg["exec_meta"]["active"])
        finally:
            db2.close()

        # Verify retry_member_message matches the preceding brief and launches a new turn cleanly
        emitted_events: list[tuple[str, dict]] = []
        self.orch.set_broadcaster(lambda ev: emitted_events.append((ev["type"], ev)))

        async def _fake_custom_turn(**kwargs):
            on_delta = kwargs.get("on_delta")
            if on_delta:
                on_delta("已完成武器与敌人模块补齐。")
            return {"text": "已完成武器与敌人模块补齐。", "tokens": 55}

        self.reg.run_custom_software_turn = _fake_custom_turn  # type: ignore[method-assign]

        async def _run_retry() -> dict:
            r = await self.orch.retry_member_message(grp["id"], orphan_msg["id"], reset_session=True)
            t = self.orch._member_tasks.get(worker["id"])
            if t:
                await t
            for ot in list(self.orch._member_tasks.values()):
                if not ot.done():
                    await ot
            await asyncio.sleep(0.12)
            return r

        retry_res = asyncio.run(_run_retry())
        self.assertTrue(retry_res["ok"])
        msgs_after = self.db.list_messages(grp["id"])
        self.assertGreaterEqual(len(msgs_after), 3)
        worker_retry_msg = next(m for m in msgs_after if m["sender_id"] == worker["id"] and m["id"] != orphan_msg["id"])
        self.assertIn("已完成武器与敌人模块补齐", worker_retry_msg["text"])
        self.assertFalse(worker_retry_msg["exec_meta"]["active"])
        self.assertTrue(any(ev_t == "message_progress" for ev_t, _ in emitted_events))

    def test_17_butler_and_opening_member_model_effort_customization(self) -> None:
        """Verify D-42: Butler group card & Opening card preserve user-selected non-default model, software & reasoning effort."""
        self.db.upsert_software(
            {
                "id": "antigravity",
                "name": "Antigravity",
                "kind": "custom_cli",
                "status": "connected",
                "models": ["gemini-2.5-flash", "claude-sonnet-4-6", "gemini-2.5-pro-medium"],
                "enabled_models": ["gemini-2.5-flash", "claude-sonnet-4-6", "gemini-2.5-pro-medium"],
                "default_model": "gemini-2.5-flash",
            }
        )
        self.db.upsert_software(
            {
                "id": "codex",
                "name": "Codex",
                "kind": "custom_cli",
                "status": "connected",
                "models": ["gpt-5-mini", "gpt-5.4"],
                "enabled_models": ["gpt-5-mini", "gpt-5.4"],
                "default_model": "gpt-5-mini",
            }
        )

        # Normalize recommended members fills default model + medium effort when omitted
        norm = self.orch._normalize_recommended_members(
            [{"swId": "antigravity", "roleTitle": "群主", "perm": "write"}, {"swId": "codex", "roleTitle": "工程实现", "perm": "read"}],
            self.db.list_softwares(),
        )
        self.assertEqual(norm[0]["model"], "gemini-2.5-flash")
        self.assertEqual(norm[0]["effort"], "medium")
        self.assertEqual(norm[1]["model"], "gpt-5-mini")

        # User switches models & reasoning effort in Butler recommended group card before confirming
        bmsg = self.db.add_butler_message(
            {
                "sender": "butler",
                "text": "建议创建以下协作组",
                "card": {
                    "card_kind": "butler_group_card",
                    "status": "pending",
                    "group_name": "产品流程讨论组",
                    "goal": "审视产品流程与改进方案",
                    "recommended_members": norm,
                },
            }
        )

        async def _fake_turn(**_kw):
            return {"text": "已就绪", "tokens": 20}

        self.reg.run_custom_software_turn = _fake_turn  # type: ignore[method-assign]

        async def _confirm_butler_and_opening() -> tuple[dict, list[dict]]:
            res_b = await self.orch.submit_butler_card_action(
                bmsg["id"],
                {
                    "action": "confirm",
                    "group_name": "产品流程讨论组",
                    "goal": "审视产品流程与改进方案",
                    "dispatch_mode": "manual",
                    "members": [
                        {
                            "swId": "antigravity",
                            "model": "claude-sonnet-4-6",
                            "effort": "high",
                            "perm": "write",
                            "isOwner": True,
                            "roleTitle": "群主",
                        },
                        {
                            "swId": "codex",
                            "model": "gpt-5.4",
                            "effort": "xhigh",
                            "perm": "read",
                            "isOwner": False,
                            "roleTitle": "工程实现",
                        },
                    ],
                },
            )
            await asyncio.sleep(0.25)
            gid = res_b["group"]["id"]
            mems_initial = self.db.list_members(gid)
            # Also test switching software + model + effort inside opening_card!
            open_msg = self.db.add_message(
                {
                    "group_id": gid,
                    "sender_id": mems_initial[0]["id"],
                    "sender_name": mems_initial[0]["name"],
                    "kind": "chat",
                    "text": "请确认开场分工",
                    "card": {"card_kind": "opening_card", "status": "pending", "goal": "审视产品流程", "plan": [], "members": mems_initial},
                }
            )
            await self.orch.apply_opening_confirmation(
                gid,
                open_msg["id"],
                {
                    "goal": "审视产品流程",
                    "plan": [{"title": "第一步盘点", "owner": mems_initial[1]["name"], "criteria": "输出清单"}],
                    "members": [
                        {**mems_initial[0], "effort": "low"},
                        {**mems_initial[1], "sw_id": "antigravity", "model": "gemini-2.5-flash", "effort": "high"},
                    ],
                },
            )
            await asyncio.sleep(0.1)
            return res_b["group"], self.db.list_members(gid)

        grp_created, mems_final = asyncio.run(_confirm_butler_and_opening())
        # Initial Butler confirmation preserved custom non-default models & efforts
        init_owner = next(m for m in grp_created["members"] if m["is_owner"])
        init_worker = next(m for m in grp_created["members"] if not m["is_owner"])
        self.assertEqual(init_owner["model"], "claude-sonnet-4-6")
        self.assertEqual(init_owner["effort"], "high")
        self.assertEqual(init_worker["model"], "gpt-5.4")
        self.assertEqual(init_worker["effort"], "xhigh")

        # Opening card confirmation also persisted software switch + model + effort
        fin_worker = next(m for m in mems_final if not m["is_owner"])
        self.assertEqual(fin_worker["sw_id"], "antigravity")
        self.assertEqual(fin_worker["model"], "gemini-2.5-flash")
        self.assertEqual(fin_worker["effort"], "high")

    def test_18_model_capability_specs_and_staged_sequential_queue(self) -> None:
        """Verify D-43: Per-model exact effort capability table + composer top staged queue sequential 1-by-1 drain."""
        from unitable.model_catalog import build_software_model_specs, resolve_member_model_and_effort

        agy_sw = {
            "id": "antigravity",
            "kind": "acp",
            "models": [
                "gemini-4-carbon-medium",
                "gemini-3.8-flash-medium",
                "gemini-3.8-flash-high",
                "gemini-4-hydrogen-low",
                "gemini-4-hydrogen-medium",
                "gemini-4-hydrogen-high",
                "gemini-4-hydrogen-xhigh",
                "gemini-pro-orchestrator",
            ],
            "enabled_models": [
                "gemini-4-carbon-medium",
                "gemini-3.8-flash-medium",
                "gemini-3.8-flash-high",
                "gemini-4-hydrogen-low",
                "gemini-4-hydrogen-medium",
                "gemini-4-hydrogen-high",
                "gemini-4-hydrogen-xhigh",
                "gemini-pro-orchestrator",
            ],
            "default_model": "gemini-4-carbon-medium",
        }
        specs = {sp["id"]: sp for sp in build_software_model_specs(agy_sw)}
        # 1-fixed-tier & 0-tier models expose empty configurable efforts (no fake low/medium/high!)
        self.assertEqual(specs["gemini-4-carbon-medium"]["efforts"], [])
        self.assertEqual(specs["gemini-pro-orchestrator"]["efforts"], [])
        # 2-tier model exposes only medium & high
        self.assertEqual([e["id"] for e in specs["gemini-3.8-flash"]["efforts"]], ["medium", "high"])
        # 4-tier model exposes low, medium, high, xhigh
        self.assertEqual([e["id"] for e in specs["gemini-4-hydrogen"]["efforts"]], ["low", "medium", "high", "xhigh"])
        # Variant resolution maps base + effort -> exact suffixed CLI model ID
        self.assertEqual(
            resolve_member_model_and_effort(agy_sw, "gemini-3.8-flash", "high"),
            ("gemini-3.8-flash-high", "high"),
        )
        self.assertEqual(
            resolve_member_model_and_effort(agy_sw, "gemini-4-carbon-medium", "high"),
            ("gemini-4-carbon-medium", "medium"),
        )

        # DeepSeek exposes 4 tiers (off/low/high/max, no medium) & Gemini CLI exposes 0 tiers
        ds_specs = build_software_model_specs({"id": "deepseek", "kind": "acp", "models": ["deepseek-reasoner", "deepseek-chat"]})
        self.assertEqual([e["id"] for e in ds_specs[0]["efforts"]], ["off", "low", "high", "max"])
        self.assertEqual(ds_specs[1]["efforts"], [])
        gem_specs = build_software_model_specs({"id": "gemini-cli", "kind": "acp", "models": ["gemini-3.5-pro"]})
        self.assertEqual(gem_specs[0]["efforts"], [])

        # Part 2: Staged composer queue + sequential 1-by-1 dispatch
        self.db.upsert_software(
            {
                "id": "codex",
                "name": "Codex",
                "kind": "custom_cli",
                "status": "connected",
                "models": ["gpt-6.1-sol"],
                "enabled_models": ["gpt-6.1-sol"],
                "default_model": "gpt-6.1-sol",
            }
        )
        grp = self.db.create_group(
            {
                "name": "排队暂存测试组",
                "goal": "测试暂存队列逐条发送",
                "folder_path": str(self.base / "qtest"),
                "dispatch_mode": "manual",
            }
        )
        owner = self.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "codex-1",
                "role_title": "群主",
                "model": "gpt-6.1-sol",
                "effort": "medium",
                "perm": "write",
                "is_owner": True,
                "state": "running",
                "action_text": "执行第 0 轮任务",
            }
        )

        executed_prompts: list[str] = []
        turn1_started = asyncio.Event()
        release_turn1 = asyncio.Event()

        async def _controlled_turn(**kw):
            prompt = kw.get("prompt") or kw.get("prompt_text") or ""
            executed_prompts.append(prompt)
            if "排队指令一" in prompt:
                turn1_started.set()
                await release_turn1.wait()
            return {"text": f"已完成：{len(executed_prompts)}", "tokens": 15}

        self.reg.run_custom_software_turn = _controlled_turn  # type: ignore[method-assign]

        async def _exercise_staged_queue() -> None:
            # Park 3 items while owner is running
            r1 = await self.orch.send_user_message(group_id=grp["id"], text="排队指令一：先补单测", queue_mode=True)
            r2 = await self.orch.send_user_message(group_id=grp["id"], text="排队指令二：再改样式", queue_mode=True)
            r3 = await self.orch.send_user_message(group_id=grp["id"], text="排队指令三：临时撤回项", queue_mode=True)
            self.assertTrue(r1["queued"] and r2["queued"] and r3["queued"])
            # None of the staged items prematurely entered group chat messages!
            self.assertEqual(len(self.db.list_messages(grp["id"])), 0)
            m_now = self.db.get_member(owner["id"])
            self.assertEqual(len(m_now["queue"]), 3)

            # Remove item #3 (`[取回修改]` / `[移除]`)
            rm_res = self.orch.remove_composer_queue_item(grp["id"], owner["id"], r3["staged_items"][0]["id"])
            self.assertTrue(rm_res["ok"])
            self.assertEqual(rm_res["removed_item"]["text"], "排队指令三：临时撤回项")
            self.assertEqual(len(self.db.get_member(owner["id"])["queue"]), 2)

            # Finish initial turn 0 -> ONLY item #1 should pop & start running; item #2 MUST stay parked!
            self.db.update_member(owner["id"], {"state": "idle", "action_text": "空闲"})
            await self.orch._drain_after_turn_finished(grp["id"], owner["id"])
            await asyncio.wait_for(turn1_started.wait(), timeout=2.0)

            q_mid = self.db.get_member(owner["id"])["queue"]
            self.assertEqual(len(q_mid), 1)
            self.assertEqual(q_mid[0]["text"], "排队指令二：再改样式")
            user_msgs_mid = [m for m in self.db.list_messages(grp["id"]) if m["sender_id"] == "user"]
            self.assertEqual([m["text"] for m in user_msgs_mid], ["排队指令一：先补单测"])

            # Release turn 1 -> item #2 automatically pops & dispatches!
            release_turn1.set()
            for _ in range(30):
                if len(self.db.get_member(owner["id"])["queue"]) == 0 and len(executed_prompts) >= 2:
                    break
                await asyncio.sleep(0.05)
            for t in list(self.orch._member_tasks.values()):
                if not t.done():
                    await t

            self.assertEqual(len(self.db.get_member(owner["id"])["queue"]), 0)
            user_msgs_end = [m for m in self.db.list_messages(grp["id"]) if m["sender_id"] == "user"]
            self.assertEqual([m["text"] for m in user_msgs_end], ["排队指令一：先补单测", "排队指令二：再改样式"])

        asyncio.run(_exercise_staged_queue())

    def test_19_multi_scenario_worker_protection_and_owner_realtime_interrupt(self) -> None:
        """
        Verify `S03-v1.3` Ch 3 & `S02-v2.1` Ch 5.2 multi-scenario message rules:
        1) Unmentioned message (even with `interrupt=True`) NEVER interrupts a running worker; idle Owner responds immediately.
        2) Worker finishing while Owner handles user's plain-text interjection is deferred & replayed right after Owner finishes.
        3) Busy Owner (non-write-locked) is auto-interrupted by normal user message (`queue_mode=False`), while write-locked Owner queues safely.
        4) Explicit `@worker1` queues on `interrupt=False` and interrupts ONLY `worker1` on `interrupt=True` (leaving `worker2` running).
        5) Unmentioned quote/annotation on a busy worker & busy custom `default_reply_to` route to Owner in real time without disturbing the worker.
        6) Interrupting `@worker` in `waiting_approval` resolves its pending approval future & clears banner; Owner `stop_member` stops target worker.
        """
        folder = str(self.base / "s03_v13_multi_scenario")
        import os

        os.makedirs(folder, exist_ok=True)
        self.db.upsert_software(
            {
                "id": "codex",
                "name": "Codex",
                "kind": "custom_cli",
                "status": "connected",
                "models": ["gpt-6.1-sol"],
                "enabled_models": ["gpt-6.1-sol"],
                "default_model": "gpt-6.1-sol",
            }
        )
        grp = self.db.create_group(
            {
                "name": "多情境消息保护组",
                "goal": "验证普通成员免打断与群主实时打断响应",
                "folder_path": folder,
                "dispatch_mode": "plan",
                "plan": [{"id": "s1", "title": "第一步", "owner": "codex-1", "criteria": "完成", "status": "doing", "evidence": ""}],
            }
        )
        owner = self.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "owner-ag",
                "role_title": "群主",
                "model": "gpt-6.1-sol",
                "perm": "write",
                "is_owner": True,
                "state": "idle",
            }
        )
        w1 = self.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "codex-1",
                "role_title": "负责后端实现",
                "model": "gpt-6.1-sol",
                "perm": "write",
                "workspace_mode": "isolated",
                "is_owner": False,
                "state": "idle",
            }
        )
        w2 = self.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "deeps-2",
                "role_title": "负责检查核对",
                "model": "gpt-6.1-sol",
                "perm": "read",
                "is_owner": False,
                "state": "idle",
            }
        )

        interrupted_runners: list[str] = []
        orig_interrupt = self.reg.interrupt_runner

        def _spy_interrupt(runner_key: str) -> bool:
            interrupted_runners.append(runner_key)
            return orig_interrupt(runner_key)

        self.reg.interrupt_runner = _spy_interrupt  # type: ignore[method-assign]

        w1_started = asyncio.Event()
        release_w1 = asyncio.Event()
        owner_interject_started = asyncio.Event()
        release_owner_interject = asyncio.Event()
        owner_audit_prompts: list[str] = []
        owner_busy_started = asyncio.Event()
        release_owner_busy = asyncio.Event()
        owner_realtime_prompts: list[str] = []

        async def _scenario_turn(**kw):
            rkey = kw.get("runner_key", "")
            prompt = kw.get("prompt") or kw.get("prompt_text") or ""
            if rkey == f"member:{w1['id']}":
                w1_started.set()
                await release_w1.wait()
                return {"text": "codex-1 已完成第一步代码修改与自测", "tokens": 20}
            if rkey == f"member:{owner['id']}":
                if "顺便问下整体思路" in prompt:
                    owner_interject_started.set()
                    await release_owner_interject.wait()
                    # Plain-text reply with NO unitable-action (`actions == []`)!
                    return {"text": "整体思路是先完成接口层再做回归验证。", "tokens": 18}
                if "just finished turn #" in prompt or "finished their turns while you were responding" in prompt:
                    owner_audit_prompts.append(prompt)
                    return {"text": "已收到 codex-1 的完工汇报并完成核验。", "tokens": 16}
                if "群主长总结旧回合" in prompt:
                    owner_busy_started.set()
                    await release_owner_busy.wait()
                    return {"text": "这段旧总结应该被新消息实时打断", "tokens": 12}
                owner_realtime_prompts.append(prompt)
                return {"text": "群主已实时收到你的最新指令。", "tokens": 15}
            return {"text": "ok", "tokens": 10}

        self.reg.run_custom_software_turn = _scenario_turn  # type: ignore[method-assign]

        async def _run_all() -> None:
            # --- Scenario 1 & 2: Worker `w1` is running; user speaks without `@` (even with `interrupt=True`!) ---
            t_w1 = asyncio.create_task(
                self.orch._run_member_turn_pipeline(
                    group_id=grp["id"],
                    member_id=w1["id"],
                    user_msg_ids=[],
                    direct_texts=["执行第一步"],
                    quote_obj=None,
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=False,
                )
            )
            self.orch._member_tasks[w1["id"]] = t_w1
            await asyncio.wait_for(w1_started.wait(), timeout=2.0)
            self.assertEqual(self.db.get_member(w1["id"])["state"], "running")

            # Send unmentioned user message (even passing interrupt=True to verify hard Layer-1 worker protection!)
            res_u1 = await self.orch.send_user_message(
                group_id=grp["id"],
                text="顺便问下整体思路是什么？",
                interrupt=True,
                queue_mode=False,
            )
            self.assertTrue(res_u1["ok"])
            self.assertFalse(res_u1.get("queued", False))
            # Worker `w1` MUST NOT be interrupted!
            self.assertNotIn(f"member:{w1['id']}", interrupted_runners)
            self.assertEqual(self.db.get_member(w1["id"])["state"], "running")
            self.assertTrue(self.db.get_group(grp["id"])["auto_paused_for_user"])

            # Wait until Owner starts replying to the user's interjection
            await asyncio.wait_for(owner_interject_started.wait(), timeout=2.0)

            # Now `w1` finishes WHILE `auto_paused_for_user` is True AND Owner is busy!
            release_w1.set()
            await asyncio.wait_for(t_w1, timeout=2.0)
            self.assertEqual(len(owner_audit_prompts), 0)
            self.assertTrue(bool(self.orch._deferred_worker_completions.get(grp["id"])))

            # Release Owner's plain-text reply (`actions == []`) -> `auto_paused_for_user` MUST clear AND deferred completion MUST wake Owner!
            release_owner_interject.set()
            for _ in range(40):
                if len(owner_audit_prompts) >= 1:
                    break
                await asyncio.sleep(0.05)
            for t in list(self.orch._member_tasks.values()):
                if not t.done():
                    await t
            self.assertFalse(self.db.get_group(grp["id"])["auto_paused_for_user"])
            self.assertEqual(len(owner_audit_prompts), 1)

            # --- Scenario 3: Busy Owner auto-interrupted in real time (unless holding shared file write lock) ---
            interrupted_runners.clear()
            t_ow_busy = asyncio.create_task(
                self.orch._run_member_turn_pipeline(
                    group_id=grp["id"],
                    member_id=owner["id"],
                    user_msg_ids=[],
                    direct_texts=["群主长总结旧回合"],
                    quote_obj=None,
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=False,
                    effective_perm_override="read",
                )
            )
            self.orch._member_tasks[owner["id"]] = t_ow_busy
            await asyncio.wait_for(owner_busy_started.wait(), timeout=2.0)

            # Normal user message (`interrupt=False, queue_mode=False`) MUST auto-interrupt Owner and deliver immediately!
            res_rt = await self.orch.send_user_message(
                group_id=grp["id"],
                text="先别总结了，直接看新需求",
                interrupt=False,
                queue_mode=False,
            )
            self.assertTrue(res_rt["ok"])
            self.assertFalse(res_rt.get("queued", False))
            self.assertIn(f"member:{owner['id']}", interrupted_runners)
            for _ in range(30):
                if any("先别总结了，直接看新需求" in p for p in owner_realtime_prompts):
                    break
                await asyncio.sleep(0.05)
            for t in list(self.orch._member_tasks.values()):
                if not t.done():
                    await t
            self.assertTrue(any("先别总结了，直接看新需求" in p for p in owner_realtime_prompts))

            # Now if Owner IS holding the shared workspace write lock, `queue_mode=False` safely stages instead of corrupting files!
            await self.ws.acquire_write_lock(folder, owner["id"], owner["name"])
            self.db.update_member(owner["id"], {"state": "running", "action_text": "正在写主目录文件"})
            try:
                res_locked = await self.orch.send_user_message(
                    group_id=grp["id"],
                    text="写锁保护期间的消息",
                    interrupt=False,
                    queue_mode=False,
                )
                self.assertTrue(res_locked.get("queued"))
                self.assertEqual(len(self.db.get_member(owner["id"])["queue"]), 1)
                self.db.update_member(owner["id"], {"queue": [], "state": "idle"})
            finally:
                self.ws.release_write_lock(folder, owner["id"])

            # --- Scenario 4: Both `w1` and `w2` running -> `@codex-1` queues on `interrupt=False`, interrupts ONLY `w1` on `interrupt=True` ---
            interrupted_runners.clear()
            self.db.update_member(w1["id"], {"state": "running", "action_text": "写代码中"})
            self.db.update_member(w2["id"], {"state": "running", "action_text": "核查文档中"})

            res_q_w1 = await self.orch.send_user_message(
                group_id=grp["id"],
                text="@codex-1 做完这步顺便加个注释",
                interrupt=False,
                queue_mode=False,
            )
            self.assertTrue(res_q_w1.get("queued"))
            self.assertEqual(len(interrupted_runners), 0)
            self.assertEqual(self.db.get_member(w1["id"])["state"], "running")
            self.assertEqual(self.db.get_member(w2["id"])["state"], "running")
            self.db.update_member(w1["id"], {"queue": []})

            # Explicit `@codex-1` + `interrupt=True` -> interrupts ONLY `w1`; `w2` stays `running`!
            res_int_w1 = await self.orch.send_user_message(
                group_id=grp["id"],
                text="@codex-1 停一下改走新接口",
                interrupt=True,
                queue_mode=False,
            )
            self.assertTrue(res_int_w1["ok"])
            self.assertIn(f"member:{w1['id']}", interrupted_runners)
            self.assertNotIn(f"member:{w2['id']}", interrupted_runners)
            self.assertEqual(self.db.get_member(w2["id"])["state"], "running")
            for t in list(self.orch._member_tasks.values()):
                if not t.done():
                    release_w1.set()
                    await t

            # --- Scenario 5: Unmentioned quote on busy `w2` & busy `default_reply_to` route to Owner without touching `w2` ---
            interrupted_runners.clear()
            owner_realtime_prompts.clear()
            self.db.update_member(w2["id"], {"state": "running", "action_text": "仍在核查中"})
            res_quote = await self.orch.send_user_message(
                group_id=grp["id"],
                text="这段结论帮我解释一下",
                quote={"msgNo": 2, "author": w2["name"], "snippet": "测试结论"},
                interrupt=False,
                queue_mode=False,
            )
            self.assertTrue(res_quote["ok"])
            self.assertFalse(res_quote.get("queued", False))
            self.assertNotIn(f"member:{w2['id']}", interrupted_runners)
            self.assertEqual(self.db.get_member(w2["id"])["state"], "running")
            self.assertIn(owner["name"], res_quote["message"]["delivery"])
            for t in list(self.orch._member_tasks.values()):
                if not t.done():
                    await t

            # --- Scenario 6: `waiting_approval` cleanup on `@w2` interrupt + Owner `stop_member` action ---
            loop = asyncio.get_running_loop()
            ap_fut: asyncio.Future[dict] = loop.create_future()
            ap_obj = {"id": "ap-test99", "group_id": grp["id"], "member_id": w2["id"], "member_name": w2["name"], "command": "pytest"}
            self.orch._approval_futures["ap-test99"] = ap_fut
            self.db.update_group(grp["id"], {"pending_approvals": [ap_obj], "pending_approval": ap_obj})
            self.db.update_member(w2["id"], {"state": "waiting_approval", "action_text": "等待批准命令"})

            owner_msg_stop = self.db.add_message({"group_id": grp["id"], "sender_id": owner["id"], "sender_name": owner["name"], "text": "正在按你的要求停止 deeps-2"})
            await self.orch._handle_owner_actions(
                grp["id"],
                owner,
                owner_msg_stop,
                [{"type": "stop_member", "targetMember": w2["name"], "reason": "按你的要求切换核查重点"}],
                direct_from_user=True,
            )
            self.assertTrue(ap_fut.done())
            self.assertFalse(ap_fut.result()["allow"])
            self.assertIsNone(self.db.get_group(grp["id"])["pending_approval"])
            self.assertEqual(self.db.get_member(w2["id"])["state"], "idle")
            await asyncio.sleep(0.12)

        asyncio.run(_run_all())

    def test_20_owner_delegation_idle_wakeup_vs_busy_queue_with_manual_interrupt(self) -> None:
        """
        Verify `S03-v1.4` Ch 3.3 & `S02-v2.2` Ch 5.2 (user unmentioned task request routed via Group Owner):
        1) Owner prompt receives `Live Member Status Right Now` showing which members are RUNNING vs IDLE.
        2) Idle target member: Owner delegates (via `dispatch_step` or line-leading `@member`) -> wakes member immediately with `@` visible.
        3) Running target member: Owner delegates -> does NOT interrupt running member; generates visible `@member` message + `brief`
           with `delivery.status == "queued"`; user clicking manual `promote_queued_to_interrupt` interrupts ONLY that member
           and runs it immediately with the full `[Dispatched Task Brief]` intact!
        4) Plain status mention ("目前 codex-1 正在执行...") does NOT enqueue a bogus task.
        """
        import os

        folder = str(self.base / "s03_v14_owner_delegation")
        os.makedirs(folder, exist_ok=True)
        self.db.upsert_software(
            {
                "id": "codex",
                "name": "Codex",
                "kind": "custom_cli",
                "status": "connected",
                "models": ["gpt-6.1-sol"],
                "enabled_models": ["gpt-6.1-sol"],
                "default_model": "gpt-6.1-sol",
            }
        )
        grp = self.db.create_group(
            {
                "name": "群主按忙闲代派组",
                "goal": "验证未指定成员时群主空闲唤起与运行中排队加手动打断",
                "folder_path": folder,
                "dispatch_mode": "plan",
            }
        )
        owner = self.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "owner-ag",
                "role_title": "群主",
                "model": "gpt-6.1-sol",
                "perm": "read",
                "is_owner": True,
                "state": "idle",
            }
        )
        w_code = self.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "codex-1",
                "role_title": "负责接口开发",
                "model": "gpt-6.1-sol",
                "perm": "write",
                "workspace_mode": "isolated",
                "is_owner": False,
                "state": "idle",
            }
        )
        w_rev = self.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "deeps-2",
                "role_title": "负责测试核对",
                "model": "gpt-6.1-sol",
                "perm": "read",
                "is_owner": False,
                "state": "idle",
            }
        )

        interrupted_runners: list[str] = []
        orig_interrupt = self.reg.interrupt_runner

        def _spy_interrupt(runner_key: str) -> bool:
            interrupted_runners.append(runner_key)
            return orig_interrupt(runner_key)

        self.reg.interrupt_runner = _spy_interrupt  # type: ignore[method-assign]

        captured_prompts: dict[str, list[str]] = {owner["id"]: [], w_code["id"]: [], w_rev["id"]: []}
        w_code_old_started = asyncio.Event()
        release_w_code_old = asyncio.Event()
        w_code_new_done = asyncio.Event()
        w_rev_done = asyncio.Event()

        async def _mock_turn(**kw):
            rkey = kw.get("runner_key", "")
            prompt = kw.get("prompt") or kw.get("prompt_text") or ""
            if rkey == f"member:{owner['id']}":
                captured_prompts[owner["id"]].append(prompt)
                if "帮我核查一下测试报告" in prompt:
                    # Line-leading `@deeps-2` prose delegation (without `dispatch_step`) when `deeps-2` is IDLE!
                    return {"text": "好的，马上安排核查。\n@deeps-2 请核对最新测试报告并列出结论。", "tokens": 18}
                if "把登录接口超时改成30秒" in prompt:
                    # Structured `dispatch_step` while `codex-1` is RUNNING!
                    return {
                        "text": "收到，codex-1 当前正在忙，我先生成指向它的交办任务排入队列，你可以等它做完自动接续，也可以手动点立刻打断发送。\n"
                        "```unitable-action\n"
                        '{"type":"dispatch_step","targetMember":"codex-1","stepIndex":0,"brief":{"task":"把登录接口超时时间调整为 30 秒","criteria":"配置改为 30 秒并通过单测"}}\n'
                        "```",
                        "tokens": 25,
                    }
                if "现在谁在干活" in prompt:
                    # Pure status report without `@` command or `dispatch_step`
                    return {"text": "目前 codex-1 正在执行旧任务，deeps-2 空闲中。", "tokens": 12}
                return {"text": "已处理。", "tokens": 10}
            if rkey == f"member:{w_rev['id']}":
                captured_prompts[w_rev["id"]].append(prompt)
                w_rev_done.set()
                return {"text": "已完成测试报告核对，无异常。", "tokens": 14}
            if rkey == f"member:{w_code['id']}":
                captured_prompts[w_code["id"]].append(prompt)
                if "原始长耗时任务" in prompt:
                    w_code_old_started.set()
                    await release_w_code_old.wait()
                    return {"text": "原始长耗时任务已完成", "tokens": 15}
                w_code_new_done.set()
                return {"text": "已按新简报将登录接口超时改为 30 秒。", "tokens": 18}
            return {"text": "ok", "tokens": 10}

        self.reg.run_custom_software_turn = _mock_turn  # type: ignore[method-assign]

        async def _exercise() -> None:
            # 1) `deeps-2` is IDLE: user sends unmentioned task -> Owner `@deeps-2` -> wakes `deeps-2` immediately!
            await self.orch.send_user_message(group_id=grp["id"], text="帮我核查一下测试报告")
            await asyncio.wait_for(w_rev_done.wait(), timeout=2.5)
            for t in list(self.orch._member_tasks.values()):
                if not t.done():
                    await t
            self.assertEqual(len(captured_prompts[w_rev["id"]]), 1)
            owner_msgs_1 = [m for m in self.db.list_messages(grp["id"]) if m["sender_id"] == owner["id"]]
            self.assertTrue(any("@deeps-2" in (m.get("text") or "") and (m.get("delivery") or {}).get("deeps-2", {}).get("status") == "delivered" for m in owner_msgs_1))

            # 2) Start `codex-1` on a running task
            t_old = asyncio.create_task(
                self.orch._run_member_turn_pipeline(
                    group_id=grp["id"],
                    member_id=w_code["id"],
                    user_msg_ids=[],
                    direct_texts=["原始长耗时任务"],
                    quote_obj=None,
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=False,
                )
            )
            self.orch._member_tasks[w_code["id"]] = t_old
            await asyncio.wait_for(w_code_old_started.wait(), timeout=2.0)
            interrupted_runners.clear()

            # 2a) Pure status question -> Owner reports plain `codex-1` -> NO bogus queue item on `codex-1`!
            await self.orch.send_user_message(group_id=grp["id"], text="现在谁在干活？")
            for _ in range(30):
                if any("现在谁在干活" in p for p in captured_prompts[owner["id"]]):
                    ow_t = self.orch._member_tasks.get(owner["id"])
                    if ow_t and ow_t.done():
                        break
                await asyncio.sleep(0.05)
            self.assertIn("Live Member Status Right Now", captured_prompts[owner["id"]][-1])
            self.assertEqual(len(self.db.get_member(w_code["id"])["queue"]), 0)
            self.assertNotIn(f"member:{w_code['id']}", interrupted_runners)

            # 2b) User sends unmentioned task belonging to busy `codex-1` ->
            #     Owner emits `dispatch_step` -> `codex-1` stays undisturbed, `@codex-1` message + `brief` appears in chat with `queued` delivery!
            await self.orch.send_user_message(group_id=grp["id"], text="把登录接口超时改成30秒")
            queued_owner_msg = None
            for _ in range(40):
                cand = [
                    m
                    for m in self.db.list_messages(grp["id"])
                    if m["sender_id"] == owner["id"] and (m.get("delivery") or {}).get("codex-1", {}).get("status") == "queued"
                ]
                if cand:
                    queued_owner_msg = cand[-1]
                    break
                await asyncio.sleep(0.05)
            self.assertIsNotNone(queued_owner_msg)
            assert queued_owner_msg is not None
            # `codex-1` was NOT disturbed!
            self.assertNotIn(f"member:{w_code['id']}", interrupted_runners)
            self.assertEqual(self.db.get_member(w_code["id"])["state"], "running")
            # Visible `@codex-1` + verified `brief` on Owner's message + `from_owner` queue entry
            self.assertIn("@codex-1", queued_owner_msg["text"])
            self.assertIsNotNone(queued_owner_msg.get("brief"))
            q_entries = self.db.get_member(w_code["id"])["queue"]
            self.assertEqual(len(q_entries), 1)
            self.assertTrue(q_entries[0].get("from_owner"))
            self.assertIsNotNone(q_entries[0].get("brief"))

            # 3) Now user manually clicks `[立刻打断并发送]` on that Owner message (`promote_queued_to_interrupt`) ->
            #    Interrupts ONLY `codex-1`, updates `delivery` to `delivered`, and launches `codex-1` with `[Dispatched Task Brief]`!
            prom_res = await self.orch.promote_queued_to_interrupt(grp["id"], queued_owner_msg["id"], w_code["id"])
            self.assertTrue(prom_res["ok"])
            self.assertIn(f"member:{w_code['id']}", interrupted_runners)
            await asyncio.wait_for(w_code_new_done.wait(), timeout=2.5)
            release_w_code_old.set()
            for t in list(self.orch._member_tasks.values()):
                if not t.done():
                    try:
                        await t
                    except Exception:
                        pass

            updated_owner_msg = self.db.get_message(queued_owner_msg["id"])
            self.assertEqual(updated_owner_msg["delivery"]["codex-1"]["status"], "delivered")
            self.assertIn("[Dispatched Task Brief]", captured_prompts[w_code["id"]][-1])
            self.assertIn("把登录接口超时时间调整为 30 秒", captured_prompts[w_code["id"]][-1])
            await asyncio.sleep(0.12)

        asyncio.run(_exercise())


if __name__ == "__main__":
    unittest.main(verbosity=2)
