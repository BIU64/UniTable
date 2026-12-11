#!/usr/bin/env python3
"""Unit tests for unified permission visibility, request_permission_change confirmation cards,
temporary one-turn auto-revert, persistent updates, WeChat confirmation, and denial escalation."""

from __future__ import annotations

import asyncio
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer
from unitable.tool_gateway import PlatformScope
from unitable.toolkit import build_tools_catalog_payload, lookup_toolkit_spec, validate_action_payload


class TestUnifiedPermissionChangeRequests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="unitable_perm_req_")
        self.base = pathlib.Path(self._tmp.name)
        self.app = V5AppServer(data_dir=self.base / "data", auto_scan_on_boot=False)
        self.db = self.app.db
        self.orch = self.app.orch
        self.ext = self.app.external_tools
        self.gw = self.app.tool_gateway

        self.db.upsert_software(
            {
                "id": "antigravity",
                "name": "Antigravity",
                "kind": "acp",
                "status": "connected",
                "models": ["hydrogen-medium"],
                "enabled_models": ["hydrogen-medium"],
                "default_model": "hydrogen-medium",
            }
        )
        self.db.upsert_software(
            {
                "id": "api-lite",
                "name": "纯推理接口",
                "kind": "openai_api",
                "status": "connected",
                "models": ["qwen-plus"],
                "enabled_models": ["qwen-plus"],
                "default_model": "qwen-plus",
            }
        )

        # Bind mock WeChat credentials so WeChat authorization tests work offline
        self.ext.secrets.set(
            "wechat_openclaw",
            {"bot_token": "tok-test-123", "ilink_user_id": "wx-owner-1"},
        )
        conn = self.db.get_external_connector("wechat_openclaw") or {}
        cfg = dict(conn.get("config") or {})
        cfg["authorized_group_ids"] = []
        cfg["authorized_butler"] = True
        cfg["context_tokens"] = {"wx-owner-1": "ctx-tok-1"}
        self.db.upsert_external_connector(
            "wechat_openclaw",
            kind="wechat_ilink",
            name="微信（OpenClaw 官方通道）",
            enabled=True,
            status="connected",
            replace_config=cfg,
        )

        self.proj = self.base / "proj_yuhuashi"
        self.proj.mkdir(parents=True)
        (self.proj / "南京雨花石收藏现状调研报告.md").write_text("# 调研报告\n内容正文\n", encoding="utf-8")

        self.grp = self.db.create_group(
            {
                "name": "南京雨花石调研组",
                "goal": "完成南京雨花石收藏现状调研报告",
                "folder_path": str(self.proj),
            }
        )
        self.owner = self.db.add_member(
            {
                "group_id": self.grp["id"],
                "name": "群主",
                "sw_id": "antigravity",
                "model": "hydrogen-medium",
                "effort": "medium",
                "perm": "write",
                "is_owner": True,
                "role_kind": "owner",
                "role_title": "统筹调研与终稿成文",
            }
        )
        self.worker = self.db.add_member(
            {
                "group_id": self.grp["id"],
                "name": "文案整理",
                "sw_id": "api-lite",
                "model": "qwen-plus",
                "effort": "low",
                "perm": "read",
                "is_owner": False,
                "role_kind": "worker",
                "role_title": "润色报告文字",
            }
        )
        self.grp = self.db.get_group(self.grp["id"]) or self.grp

    def tearDown(self) -> None:
        asyncio.run(self.app.shutdown())
        self.app.registry.close_all()
        self.db.close()
        self._tmp.cleanup()

    def test_01_group_detail_exposes_member_and_wechat_permissions(self) -> None:
        scope = PlatformScope(
            scope_kind="global_control",
            scope_id="butler",
            actor_role="butler",
            actor_name="全局管家",
        )
        res = self.gw.call_tool(scope, "group_detail", {"group": self.grp["name"]})
        self.assertTrue(res["ok"])
        md = res["text"]
        self.assertIn("能改文件", md)
        self.assertIn("`write`", md)
        self.assertIn("微信通道（未授权）", md)
        self.assertFalse(res["data"]["wechat_authorized"])
        owner_row = next(m for m in res["data"]["members"] if m["name"] == "群主")
        self.assertEqual(owner_row["perm"], "write")
        self.assertEqual(owner_row["direct_user_contact_scope"], "none")
        self.assertEqual(owner_row["connection_kind"], "native_app")

        det = self.app.butler_hub.inspect_group_detail(self.grp["id"])
        self.assertTrue(det["ok"])
        self.assertFalse(det["wechat_authorized"])

    def test_02_toolkit_spec_catalog_and_validation(self) -> None:
        ok_spec, doc = lookup_toolkit_spec("request_permission_change", scope_kind="global_control")
        self.assertTrue(ok_spec)
        self.assertIn("request_permission_change", doc)

        catalog = build_tools_catalog_payload()
        collab_ids = {t["id"] for t in catalog["platform_collab"]}
        self.assertIn("request_permission_change", collab_ids)

        ok_v, _ = validate_action_payload(
            {
                "type": "request_permission_change",
                "targetGroup": self.grp["name"],
                "targetMember": "群主",
                "permissionType": "member_perm",
                "requestedValue": "exec",
                "durationMode": "once",
                "reason": "需要转换 Markdown 为 PDF",
            },
            scope_kind="global_control",
            actor_role="butler",
        )
        self.assertTrue(ok_v)

        ok_bad, msg_bad = validate_action_payload(
            {
                "type": "request_permission_change",
                "permissionType": "member_perm",
                "requestedValue": "exec",
                "reason": "缺少目标群",
            },
            scope_kind="global_control",
            actor_role="butler",
        )
        self.assertFalse(ok_bad)
        self.assertIn("targetGroup", msg_bad)

        # api_only member cannot be elevated to exec
        card_bad, err_bad = self.orch._build_permission_change_confirm_card(
            {
                "targetGroup": self.grp["id"],
                "targetMember": "文案整理",
                "permissionType": "member_perm",
                "requestedValue": "exec",
                "reason": "尝试给纯推理接口提权",
            }
        )
        self.assertIsNone(card_bad)
        self.assertIn("纯推理接口", err_bad)

    def test_03_mandatory_confirm_once_temp_grant_and_auto_revert(self) -> None:
        async def _run() -> None:
            card, err = self.orch._build_permission_change_confirm_card(
                {
                    "targetGroup": self.grp["id"],
                    "targetMember": "群主",
                    "permissionType": "member_perm",
                    "requestedValue": "exec",
                    "durationMode": "once",
                    "reason": "运行本机 PDF 排版转换命令",
                },
                proposer="全局管家",
            )
            self.assertEqual(err, "")
            assert card is not None
            self.assertEqual(card["card_kind"], "action_confirm_card")
            self.assertEqual(card["status"], "pending")
            self.assertEqual(card["editable_fields"][0]["value"], "本次临时允许（任务完成后自动收回）")

            # Before confirmation, member permission MUST remain unchanged
            self.assertEqual((self.db.get_member(self.owner["id"]) or {}).get("perm"), "write")
            self.assertNotIn(self.owner["id"], self.orch._pending_temp_perm_grants)

            bmsg = self.db.add_butler_message({"sender": "butler", "text": "请确认权限调整", "card": card})
            res_cf = await self.orch.submit_butler_card_action(
                bmsg["id"],
                {"action": "confirm", "values": {"duration_mode": "本次临时允许（任务完成后自动收回）"}},
            )
            self.assertTrue(res_cf["ok"])
            self.assertEqual(res_cf["duration_mode"], "once")
            # DB perm is NOT permanently mutated (crash-safe!)
            self.assertEqual((self.db.get_member(self.owner["id"]) or {}).get("perm"), "write")
            self.assertIn(self.owner["id"], self.orch._pending_temp_perm_grants)

            # Simulate running one member turn and capture the effective_perm passed to the runner
            seen_perms: list[str] = []

            async def _fake_exec(**kwargs):
                seen_perms.append(str(kwargs.get("effective_perm_override") or ""))
                return {
                    "text": "已将报告转换为 PDF。",
                    "thought": "",
                    "tokens": 42,
                    "cached_tokens": 0,
                    "interrupted": False,
                    "timed_out": False,
                    "permission_denials": [],
                }

            orig_exec = self.orch._execute_member_llm_call
            self.orch._execute_member_llm_call = _fake_exec  # type: ignore[method-assign]
            try:
                # Turn 1: consumes temporary grant -> runs as exec, then auto-reverts in finally
                await self.orch._run_member_turn_pipeline(
                    group_id=self.grp["id"],
                    member_id=self.owner["id"],
                    user_msg_ids=[],
                    direct_texts=["把报告转成 PDF"],
                    quote_obj=None,
                    annotations=[],
                    attached_files=[],
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=True,
                )
                # Turn 2: temporary grant is gone -> back to write!
                await self.orch._run_member_turn_pipeline(
                    group_id=self.grp["id"],
                    member_id=self.owner["id"],
                    user_msg_ids=[],
                    direct_texts=["再检查一下目录"],
                    quote_obj=None,
                    annotations=[],
                    attached_files=[],
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=True,
                )
            finally:
                self.orch._execute_member_llm_call = orig_exec  # type: ignore[method-assign]

            self.assertEqual(seen_perms, ["exec", "write"])
            self.assertNotIn(self.owner["id"], self.orch._pending_temp_perm_grants)
            msgs = self.db.list_messages(self.grp["id"])
            self.assertTrue(any("临时权限已自动收回" in (m.get("text") or "") for m in msgs))

        asyncio.run(_run())

    def test_04_persistent_member_perm_direct_contact_and_external_tool(self) -> None:
        async def _run() -> None:
            # 1. Persistent member_perm
            card1, err1 = self.orch._build_permission_change_confirm_card(
                {
                    "targetGroup": self.grp["id"],
                    "targetMember": "群主",
                    "permissionType": "member_perm",
                    "requestedValue": "exec",
                    "durationMode": "once",
                    "reason": "长期需要跑排版命令",
                }
            )
            self.assertEqual(err1, "")
            assert card1 is not None
            bm1 = self.db.add_butler_message({"sender": "butler", "text": "权限卡1", "card": card1})
            res1 = await self.orch.submit_butler_card_action(
                bm1["id"],
                {"action": "confirm", "values": {"duration_mode": "后续持久生效"}},
            )
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["duration_mode"], "persistent")
            self.assertEqual((self.db.get_member(self.owner["id"]) or {}).get("perm"), "exec")

            # 2. Temporary direct_contact for ordinary member -> allowed then revoked
            card2, err2 = self.orch._build_permission_change_confirm_card(
                {
                    "targetGroup": self.grp["id"],
                    "targetMember": "文案整理",
                    "permissionType": "direct_contact",
                    "requestedValue": "all",
                    "durationMode": "once",
                    "reason": "本轮需要直接向用户确认终稿标题",
                }
            )
            self.assertEqual(err2, "")
            assert card2 is not None
            bm2 = self.db.add_butler_message({"sender": "butler", "text": "权限卡2", "card": card2})
            res2 = await self.orch.submit_butler_card_action(bm2["id"], {"action": "confirm"})
            self.assertTrue(res2["ok"])
            auth_tmp = self.app.user_comm.authorize_caller(
                caller_role="worker",
                caller_id=self.worker["id"],
                group_id=self.grp["id"],
                tier="L2",
            )
            self.assertEqual(auth_tmp["decision"], "allow_direct")
            self.assertEqual((self.db.get_member(self.worker["id"]) or {}).get("direct_user_contact_scope"), "none")

            # 3. Persistent external_tool (WeChat channel authorization)
            self.assertFalse(self.ext.is_scope_authorized(self.grp["id"]))
            card3, err3 = self.orch._build_permission_change_confirm_card(
                {
                    "targetGroup": self.grp["id"],
                    "permissionType": "external_tool",
                    "requestedValue": "authorize",
                    "connectorId": "wechat_openclaw",
                    "durationMode": "persistent",
                    "reason": "允许本组直接将终稿发到用户微信",
                }
            )
            self.assertEqual(err3, "")
            assert card3 is not None
            bm3 = self.db.add_butler_message({"sender": "butler", "text": "权限卡3", "card": card3})
            res3 = await self.orch.submit_butler_card_action(
                bm3["id"],
                {"action": "confirm", "values": {"duration_mode": "后续持久生效"}},
            )
            self.assertTrue(res3["ok"])
            self.assertTrue(self.ext.is_scope_authorized(self.grp["id"]))

        asyncio.run(_run())

    def test_05_runtime_denial_escalation_and_wechat_remote_confirm(self) -> None:
        async def _run() -> None:
            # Simulate a Butler-relayed message from WeChat that hits a shell exec permission denial
            relay_msg = self.db.add_message(
                {
                    "group_id": self.grp["id"],
                    "sender_id": "butler",
                    "sender_name": "全局管家",
                    "sender_role": "全局管家转达 · 来自微信",
                    "kind": "chat",
                    "text": "请把《南京雨花石收藏现状调研报告.md》转成 PDF。",
                    "exec_meta": {"butler_relay": True, "source_channel": "wechat"},
                }
            )

            esc_msg = await self.orch._handle_permission_denial_escalation(
                group=self.grp,
                member=self.owner,
                denials=[{"category": "exec_cmd", "required_perm": "exec", "detail": "pandoc report.md -o report.pdf", "reason": "run_command"}],
                user_msg_ids=[relay_msg["id"]],
                direct_texts=["请把《南京雨花石收藏现状调研报告.md》转成 PDF。"],
            )
            self.assertIsNotNone(esc_msg)
            assert esc_msg is not None
            card = esc_msg.get("card") or {}
            self.assertEqual(card.get("card_kind"), "action_confirm_card")
            self.assertEqual(card.get("status"), "pending")
            self.assertEqual(card["permission_change_meta"]["requestedValue" if "requestedValue" in card["permission_change_meta"] else "to_value"], "exec")

            # Confirm remotely from WeChat with "永久" -> should upgrade persistently!
            # Stub butler_hub.send_message_to_group_owner so we don't kick off a live runner turn
            relayed_calls: list[dict[str, str]] = []

            async def _fake_relay(**kwargs):
                relayed_calls.append({"text": str(kwargs.get("text") or ""), "group": str(kwargs.get("group_id_or_name") or "")})
                return {"ok": True, "status": "dispatched", "receipt": "ok"}

            orig_relay = self.app.butler_hub.send_message_to_group_owner
            self.app.butler_hub.send_message_to_group_owner = _fake_relay  # type: ignore[method-assign]
            try:
                handled, reply_txt, _ = await self.ext._try_handle_remote_approval_or_choice(
                    "永久", active_mode="butler", active_group_id=""
                )
            finally:
                self.app.butler_hub.send_message_to_group_owner = orig_relay  # type: ignore[method-assign]

            self.assertTrue(handled)
            self.assertIn("持久", reply_txt)
            self.assertEqual((self.db.get_member(self.owner["id"]) or {}).get("perm"), "exec")
            self.assertEqual(len(relayed_calls), 1)
            self.assertIn("PDF", relayed_calls[0]["text"])

            # Card is now confirmed and cannot be replayed
            refreshed = self.db.get_butler_message(esc_msg["id"])
            assert refreshed is not None
            self.assertEqual(refreshed["card"]["status"], "confirmed")

        asyncio.run(_run())

    def test_06_group_unauthorized_wechat_send_and_temp_ext_auto_revert(self) -> None:
        async def _run() -> None:
            self.assertFalse(self.ext.is_scope_authorized(self.grp["id"]))
            owner_msg = self.db.add_message(
                {
                    "group_id": self.grp["id"],
                    "sender_id": self.owner["id"],
                    "sender_name": self.owner["name"],
                    "kind": "chat",
                    "text": "准备把报告发到微信",
                }
            )
            await self.orch._handle_owner_actions(
                self.grp["id"],
                self.owner,
                owner_msg,
                [{"type": "wechat_send_message", "filePath": "南京雨花石收藏现状调研报告.md", "text": "报告已生成"}],
                direct_from_user=True,
            )
            msgs = self.db.list_messages(self.grp["id"])
            perm_card_msg = next(
                (
                    m
                    for m in reversed(msgs)
                    if isinstance(m.get("card"), dict)
                    and isinstance(m["card"].get("permission_change_meta"), dict)
                    and m["card"]["permission_change_meta"].get("permission_type") == "external_tool"
                ),
                None,
            )
            self.assertIsNotNone(perm_card_msg)
            assert perm_card_msg is not None

            # Confirm with default temporary once -> WeChat authorized during single turn, auto-revoked when turn exits
            orig_send_user = self.orch.send_user_message
            resumed_prompts: list[str] = []

            async def _fake_send_user(**kwargs):
                resumed_prompts.append(str(kwargs.get("text") or ""))
                return {}

            self.orch.send_user_message = _fake_send_user  # type: ignore[method-assign]
            try:
                res_w = await self.orch.submit_widget_card(
                    self.grp["id"],
                    perm_card_msg["id"],
                    {"action": "confirm", "values": {"duration_mode": "本次临时允许（任务完成后自动收回）"}},
                )
            finally:
                self.orch.send_user_message = orig_send_user  # type: ignore[method-assign]

            self.assertTrue(res_w["ok"])
            self.assertEqual(res_w["duration_mode"], "once")
            self.assertTrue(self.ext.is_scope_authorized(self.grp["id"]))
            self.assertEqual(len(resumed_prompts), 1)

            # Now simulate that one turn executing -> inside turn it's authorized; after turn it auto-reverts!
            seen_wx_auth: list[bool] = []

            async def _fake_exec(**kwargs):
                seen_wx_auth.append(self.ext.is_scope_authorized(self.grp["id"]))
                return {"text": "已发送。", "thought": "", "tokens": 20, "cached_tokens": 0, "interrupted": False, "timed_out": False, "permission_denials": []}

            orig_exec = self.orch._execute_member_llm_call
            self.orch._execute_member_llm_call = _fake_exec  # type: ignore[method-assign]
            try:
                await self.orch._run_member_turn_pipeline(
                    group_id=self.grp["id"],
                    member_id=self.owner["id"],
                    user_msg_ids=[],
                    direct_texts=["继续发微信"],
                    quote_obj=None,
                    annotations=[],
                    attached_files=[],
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=True,
                )
            finally:
                self.orch._execute_member_llm_call = orig_exec  # type: ignore[method-assign]

            self.assertEqual(seen_wx_auth, [True])
            self.assertFalse(self.ext.is_scope_authorized(self.grp["id"]))

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
