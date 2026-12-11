"""End-to-end tests for S17-v0.1 Phase 1: Global Butler Cross-Group Hub, Unified 'Contact User' Gate & Multi-Channel Delivery."""

from __future__ import annotations

import asyncio
import datetime as _dt
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer
from unitable.butler_hub import register_butler_event_brief


class TestS17ButlerAndUserComm(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="unitable_s17_")
        self.base = pathlib.Path(self._tmp.name)
        self.app = V5AppServer(data_dir=self.base / "data", auto_scan_on_boot=False)
        self.db = self.app.db
        self.orch = self.app.orch
        self.uc = self.app.user_comm
        self.bh = self.app.butler_hub
        self.ext = self.app.external_tools

        self.ws_events: list[dict] = []
        self.orig_broadcast = self.app.broadcast_ws

        def _capture_ws(ev: dict) -> None:
            self.ws_events.append(ev)

        self.app.broadcast_ws = _capture_ws  # type: ignore
        self.orch.set_broadcaster(_capture_ws)
        self.ext.attach_runtime(self.orch, _capture_ws, user_comm=self.uc)
        self.uc.attach_runtime(
            orch=self.orch,
            external_tools=self.ext,
            butler_hub=self.bh,
            broadcaster=_capture_ws,
            desktop_online_fn=lambda: True,
        )

        # Register mock connected software
        self.db.upsert_software(
            {
                "id": "antigravity",
                "name": "Antigravity",
                "kind": "acp",
                "status": "connected",
                "models": ["gemini-3.8-flash"],
                "enabled_models": ["gemini-3.8-flash"],
                "default_model": "gemini-3.8-flash",
            }
        )

        # Create two active collaboration groups
        self.f_alpha = self.base / "proj_alpha"
        self.f_beta = self.base / "proj_beta"
        self.f_alpha.mkdir(parents=True, exist_ok=True)
        self.f_beta.mkdir(parents=True, exist_ok=True)

        self.grp_a = self.db.create_group(
            {
                "name": "官网改版组",
                "goal": "完成官网首页与导航改版",
                "folder_path": str(self.f_alpha),
            }
        )
        self.owner_a = self.db.add_member(
            {
                "group_id": self.grp_a["id"],
                "sw_id": "antigravity",
                "name": "官网群主",
                "role_title": "群主",
                "is_owner": True,
                "role_kind": "owner",
                "model": "gemini-3.8-flash",
                "perm": "read",
            }
        )
        self.worker_a = self.db.add_member(
            {
                "group_id": self.grp_a["id"],
                "sw_id": "antigravity",
                "name": "前端实现",
                "role_title": "前端开发",
                "is_owner": False,
                "role_kind": "worker",
                "model": "gemini-3.8-flash",
                "perm": "write",
            }
        )

        self.grp_b = self.db.create_group(
            {
                "name": "数据分析组",
                "goal": "整理季度报表与异常指标",
                "folder_path": str(self.f_beta),
            }
        )
        self.owner_b = self.db.add_member(
            {
                "group_id": self.grp_b["id"],
                "sw_id": "antigravity",
                "name": "数据群主",
                "role_title": "群主",
                "is_owner": True,
                "role_kind": "owner",
                "model": "gemini-3.8-flash",
                "perm": "read",
            }
        )

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def _enable_mock_wechat(self) -> list[str]:
        sent_texts: list[str] = []
        self.ext.secrets.set(
            "wechat_openclaw",
            {"bot_token": "tok_mock_123", "ilink_user_id": "wx_owner_u1", "ilink_bot_id": "bot_1"},
        )
        self.db.upsert_external_connector(
            "wechat_openclaw",
            kind="wechat_ilink",
            name="微信（OpenClaw 官方通道）",
            enabled=True,
            status="connected",
            config_patch={"context_tokens": {"wx_owner_u1": "ctx_tok_1"}, "push_pending_cards": True},
        )

        async def _fake_send(*, to_user_id: str, text: str, actor: str = "", context_token_override: str = "") -> dict:
            sent_texts.append(text)
            return {"ok": True, "summary": f"已发往微信：{text[:40]}"}

        self.ext.send_wechat_text = _fake_send  # type: ignore
        return sent_texts

    def test_01_four_tier_permission_matrix_and_l1_bypass(self) -> None:
        async def _run() -> None:
            # 1. Ordinary worker blocked by default
            r_blk = await self.uc.dispatch_notification(
                caller_role="worker",
                caller_id=self.worker_a["id"],
                caller_name=self.worker_a["name"],
                group_id=self.grp_a["id"],
                tier="L2",
                title="首页配色确认",
                body="请选深灰还是浅灰背景。",
                action_type="confirm",
            )
            self.assertFalse(r_blk["ok"])
            self.assertEqual(r_blk["status"], "blocked")
            self.assertIn("本群群主", r_blk["error"])

            # 2. Group owner allowed directly by default
            r_allow = await self.uc.dispatch_notification(
                caller_role="owner",
                caller_id=self.owner_a["id"],
                caller_name=self.owner_a["name"],
                group_id=self.grp_a["id"],
                tier="L2",
                title="官网首屏方案待确认",
                body="两套首屏结构已完成对比，等待你选定。",
                action_type="confirm",
            )
            self.assertTrue(r_allow["ok"])
            self.assertEqual(r_allow["status"], "sent")

            # 3. Disable global owner direct contact -> L2 rerouted to Global Butler with receipt
            self.uc.update_policy({"allow_owner_direct_contact": False})
            # Stub background execution to prevent real runner invocation
            called_bg: list[str] = []

            def _stub_sched(event_type: str, snapshot: dict, *, group_id: str = "") -> str:
                called_bg.append(event_type)
                return self.db.add_butler_event_run(
                    {"event_type": event_type, "group_id": group_id, "input_snapshot": snapshot, "status": "queued"}
                )["id"]

            self.bh.schedule_background_event = _stub_sched  # type: ignore
            r_reroute = await self.uc.dispatch_notification(
                caller_role="owner",
                caller_id=self.owner_a["id"],
                caller_name=self.owner_a["name"],
                group_id=self.grp_a["id"],
                tier="L2",
                title="导航文案确认",
                body="导航栏保留 4 项还是 5 项？",
                action_type="confirm",
            )
            self.assertTrue(r_reroute["ok"])
            self.assertEqual(r_reroute["status"], "rerouted_butler")
            self.assertIn("已转交全局管家", r_reroute["receipt"])
            self.assertEqual(called_bg, ["owner_contact_escalation"])

            # 4. L1 high_risk_approval still bypasses Butler when checked in owner_blocked_allow_l1_types
            r_l1 = await self.uc.dispatch_notification(
                caller_role="owner",
                caller_id=self.owner_a["id"],
                caller_name=self.owner_a["name"],
                group_id=self.grp_a["id"],
                tier="L1",
                l1_subtype="high_risk_approval",
                title="请求运行高风险删除命令",
                body="拟清理旧构建目录 dist/",
                action_type="approval",
            )
            self.assertTrue(r_l1["ok"])
            self.assertEqual(r_l1["status"], "sent")

            # 5. Clearing all L1 exceptions sends even L1 to Global Butler
            self.uc.update_policy({"owner_blocked_allow_l1_types": []})
            r_l1_blk = await self.uc.dispatch_notification(
                caller_role="owner",
                caller_id=self.owner_a["id"],
                caller_name=self.owner_a["name"],
                group_id=self.grp_a["id"],
                tier="L1",
                l1_subtype="high_risk_approval",
                title="再次请求运行命令",
                body="需要人工审批",
                action_type="approval",
            )
            self.assertEqual(r_l1_blk["status"], "rerouted_butler")

            # 6. Per-group override='allow' lets Group Beta owner contact directly even while global switch is off
            self.db.update_group(self.grp_b["id"], {"owner_direct_contact_override": "allow"})
            r_b_ov = await self.uc.dispatch_notification(
                caller_role="owner",
                caller_id=self.owner_b["id"],
                caller_name=self.owner_b["name"],
                group_id=self.grp_b["id"],
                tier="L2",
                title="数据口径确认",
                body="请确认是否排除测试订单。",
                action_type="confirm",
            )
            self.assertEqual(r_b_ov["status"], "sent")

        asyncio.run(_run())

    def test_02_whitelisted_member_mandatory_group_audit_trail(self) -> None:
        async def _run() -> None:
            wx_sent = self._enable_mock_wechat()
            self.uc.update_policy({"delivery_mode": "broadcast_all"})

            # Whitelist worker_a via HTTP PATCH endpoint
            code, res = await self.app.route_api(
                "PATCH",
                f"/api/members/{self.worker_a['id']}",
                {},
                {"direct_user_contact_scope": "all"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(res["member"]["direct_user_contact_scope"], "all")

            # Confirm member appears in Settings whitelist overview
            st_full = self.uc.get_full_state()
            self.assertEqual(len(st_full["whitelisted_members"]), 1)
            self.assertEqual(st_full["whitelisted_members"][0]["member_id"], self.worker_a["id"])

            # Whitelisted member contacts user -> allowed AND leaves visible audit trail in parent group chat!
            r_send = await self.uc.dispatch_notification(
                caller_role="worker",
                caller_id=self.worker_a["id"],
                caller_name=self.worker_a["name"],
                group_id=self.grp_a["id"],
                tier="L2",
                title="接口返回字段变更确认",
                body="后端接口多了一个分页字段，是否直接适配？",
                action_type="confirm",
            )
            self.assertTrue(r_send["ok"])
            self.assertEqual(r_send["status"], "sent")
            self.assertTrue(wx_sent)
            sc = r_send["short_code"]
            self.assertTrue(sc.startswith("A"))

            msgs_after_out = self.db.list_messages(self.grp_a["id"])
            out_audit = [m for m in msgs_after_out if (m.get("exec_meta") or {}).get("direct_user_audit")]
            self.assertEqual(len(out_audit), 1)
            self.assertEqual(out_audit[0]["exec_meta"]["direction"], "outbound")

            # User replies remotely via WeChat targeting worker's short code -> inbound reply ALSO recorded in group chat!
            handled, reply_txt, _ = await self.ext._try_handle_remote_approval_or_choice(
                f"{sc} 好的，直接适配新分页字段",
                active_mode="butler",
                active_group_id="",
            )
            self.assertTrue(handled)
            self.assertIn("留痕", reply_txt)

            msgs_after_in = self.db.list_messages(self.grp_a["id"])
            in_audit = [
                m
                for m in msgs_after_in
                if (m.get("exec_meta") or {}).get("direct_user_audit")
                and (m.get("exec_meta") or {}).get("direction") == "inbound"
            ]
            self.assertEqual(len(in_audit), 1)
            self.assertIn("直接适配新分页字段", in_audit[0]["text"])

            # Revoke whitelist -> blocked again
            await self.app.route_api(
                "PATCH", f"/api/members/{self.worker_a['id']}", {}, {"direct_user_contact_scope": "none"}
            )
            r_again = await self.uc.dispatch_notification(
                caller_role="worker",
                caller_id=self.worker_a["id"],
                caller_name=self.worker_a["name"],
                group_id=self.grp_a["id"],
                tier="L2",
                title="再次尝试直联",
                body="测试收回后是否拦截",
                action_type="confirm",
            )
            self.assertFalse(r_again["ok"])
            self.assertEqual(r_again["status"], "blocked")

        asyncio.run(_run())

    def test_03_multi_channel_ordering_broadcast_and_dnd(self) -> None:
        async def _run() -> None:
            wx_sent = self._enable_mock_wechat()

            # 1. Ordered relay with desktop first & desktop online -> only desktop gets L2
            self.ws_events.clear()
            wx_sent.clear()
            self.uc.update_policy(
                {
                    "channels": [{"id": "desktop", "enabled": True}, {"id": "wechat_openclaw", "enabled": True}],
                    "delivery_mode": "ordered_relay",
                    "urgent_broadcast_all": True,
                }
            )
            r1 = await self.uc.dispatch_notification(
                caller_role="butler",
                caller_name="全局管家",
                group_id=self.grp_a["id"],
                tier="L2",
                title="仅桌面优先测试",
                body="桌面在线时微信不重复打扰。",
                action_type="info",
            )
            self.assertEqual(r1["delivered_channels"], ["desktop"])
            self.assertEqual(len(wx_sent), 0)

            # 2. Reorder WeChat to #1 -> ordered relay sends to WeChat first
            self.uc.update_policy(
                {"channels": [{"id": "wechat_openclaw", "enabled": True}, {"id": "desktop", "enabled": True}]}
            )
            r2 = await self.uc.dispatch_notification(
                caller_role="butler",
                caller_name="全局管家",
                group_id=self.grp_a["id"],
                tier="L2",
                title="微信优先测试",
                body="微信排第一时优先发微信。",
                action_type="info",
            )
            self.assertEqual(r2["delivered_channels"], ["wechat_openclaw"])
            self.assertEqual(len(wx_sent), 1)

            # 3. All-channel broadcast switch ON -> both channels receive L2 simultaneously
            wx_sent.clear()
            self.uc.update_policy({"delivery_mode": "broadcast_all"})
            r3 = await self.uc.dispatch_notification(
                caller_role="butler",
                caller_name="全局管家",
                group_id=self.grp_a["id"],
                tier="L2",
                title="全渠道同步提醒",
                body="桌面和微信应同时收到。",
                action_type="info",
            )
            self.assertEqual(set(r3["delivered_channels"]), {"desktop", "wechat_openclaw"})
            self.assertEqual(len(wx_sent), 1)

            # 4. Ordered relay + L1 urgent_broadcast_all=True -> L1 hits both channels
            wx_sent.clear()
            self.uc.update_policy({"delivery_mode": "ordered_relay", "urgent_broadcast_all": True})
            r4 = await self.uc.dispatch_notification(
                caller_role="butler",
                caller_name="全局管家",
                group_id=self.grp_a["id"],
                tier="L1",
                l1_subtype="unrecoverable_stall",
                title="任务卡死紧急阻断",
                body="自动重连 2 次均未恢复。",
                action_type="info",
            )
            self.assertEqual(set(r4["delivered_channels"]), {"desktop", "wechat_openclaw"})

            # 5. DND 23:00-08:00 at 01:30 local -> L2 deferred_digest, L1 still sent when dnd_allow_l1=True
            self.uc.update_policy({"dnd_enabled": True, "dnd_start": "23:00", "dnd_end": "08:00", "dnd_allow_l1": True})
            night_dt = _dt.datetime(2026, 11, 25, 1, 30)
            r_dnd_l2 = await self.uc.dispatch_notification(
                caller_role="butler",
                caller_name="全局管家",
                group_id=self.grp_a["id"],
                tier="L2",
                title="深夜普通确认",
                body="应静默暂存。",
                action_type="confirm",
                now_dt=night_dt,
            )
            self.assertEqual(r_dnd_l2["status"], "deferred_digest")

            r_dnd_l1 = await self.uc.dispatch_notification(
                caller_role="butler",
                caller_name="全局管家",
                group_id=self.grp_a["id"],
                tier="L1",
                l1_subtype="high_risk_approval",
                title="深夜紧急审批",
                body="允许穿透免打扰。",
                action_type="approval",
                now_dt=night_dt,
            )
            self.assertEqual(r_dnd_l1["status"], "sent")

            # 6. L3 milestone defaults to deferred_digest even during daytime
            day_dt = _dt.datetime(2026, 11, 25, 14, 0)
            r_l3 = await self.uc.dispatch_notification(
                caller_role="owner",
                caller_id=self.owner_a["id"],
                caller_name=self.owner_a["name"],
                group_id=self.grp_a["id"],
                tier="L3",
                title="步骤 2 已完成",
                body="已完成导航栏初稿。",
                action_type="info",
                now_dt=day_dt,
            )
            self.assertEqual(r_l3["status"], "deferred_digest")

        asyncio.run(_run())

    def test_04_global_short_codes_prevent_cross_group_collision(self) -> None:
        async def _run() -> None:
            # Create pending choice cards in BOTH Group A and Group B
            card_a = {
                "card_kind": "choice_card",
                "status": "pending",
                "title": "官网字体方案",
                "options": [{"id": "opt1", "label": "无衬线"}, {"id": "opt2", "label": "衬线"}],
            }
            msg_a = self.db.add_message(
                {
                    "group_id": self.grp_a["id"],
                    "sender_id": self.owner_a["id"],
                    "sender_name": self.owner_a["name"],
                    "text": "请选择字体方案",
                    "card": card_a,
                    "needs_me": True,
                }
            )
            card_b = {
                "card_kind": "choice_card",
                "status": "pending",
                "title": "报表导出格式",
                "options": [{"id": "csv", "label": "导出 CSV"}, {"id": "xlsx", "label": "导出 Excel"}],
            }
            msg_b = self.db.add_message(
                {
                    "group_id": self.grp_b["id"],
                    "sender_id": self.owner_b["id"],
                    "sender_name": self.owner_b["name"],
                    "text": "请选择报表格式",
                    "card": card_b,
                    "needs_me": True,
                }
            )

            na = await self.uc.dispatch_notification(
                caller_role="owner",
                caller_id=self.owner_a["id"],
                caller_name=self.owner_a["name"],
                group_id=self.grp_a["id"],
                tier="L2",
                title="官网字体方案",
                body="请选字体",
                action_type="choice",
                options=card_a["options"],
                ref_kind="widget_card",
                ref_id=msg_a["id"],
            )
            nb = await self.uc.dispatch_notification(
                caller_role="owner",
                caller_id=self.owner_b["id"],
                caller_name=self.owner_b["name"],
                group_id=self.grp_b["id"],
                tier="L2",
                title="报表导出格式",
                body="请选导出格式",
                action_type="choice",
                options=card_b["options"],
                ref_kind="widget_card",
                ref_id=msg_b["id"],
            )
            sc_a = na["short_code"]
            sc_b = nb["short_code"]
            self.assertNotEqual(sc_a, sc_b)

            # Avoid launching real LLM follow-ups when submit_widget_card calls send_user_message
            async def _noop_send_user(**kwargs) -> dict:
                return {"ok": True}

            self.orch.send_user_message = _noop_send_user  # type: ignore

            # 1. Ambiguous shorthand '选 1' while 2 groups have active short codes -> prompts with short codes, changes neither!
            h_amb, txt_amb, _ = await self.ext._try_handle_remote_approval_or_choice(
                "选 1", active_mode="butler", active_group_id=""
            )
            self.assertTrue(h_amb)
            self.assertIn(sc_a, txt_amb)
            self.assertIn(sc_b, txt_amb)
            self.assertEqual(self.db.get_message(msg_a["id"])["card"]["status"], "pending")
            self.assertEqual(self.db.get_message(msg_b["id"])["card"]["status"], "pending")

            # 2. Targeted short-code reply 'B1 选 2' -> ONLY Group B confirmed, Group A untouched!
            h_b, txt_b, _ = await self.ext._try_handle_remote_approval_or_choice(
                f"{sc_b} 选 2", active_mode="butler", active_group_id=""
            )
            self.assertTrue(h_b)
            self.assertIn("导出 Excel", txt_b)
            self.assertEqual(self.db.get_message(msg_b["id"])["card"]["status"], "confirmed")
            self.assertEqual(self.db.get_message(msg_a["id"])["card"]["status"], "pending")

            # 3. Now only Group A remains pending -> shorthand '选 1' works cleanly!
            h_a, txt_a, _ = await self.ext._try_handle_remote_approval_or_choice(
                "选 1", active_mode="butler", active_group_id=""
            )
            self.assertTrue(h_a)
            self.assertIn("无衬线", txt_a)
            self.assertEqual(self.db.get_message(msg_a["id"])["card"]["status"], "confirmed")

        asyncio.run(_run())

    def test_05_butler_three_layer_readonly_inspection_zero_waking(self) -> None:
        # Prepare plan, deliverables, S14 wiki index, and messages in Group A
        self.db.update_group(
            self.grp_a["id"],
            {
                "plan": [
                    {"title": "梳理信息架构", "owner": "官网群主", "status": "done", "evidence": "#2 已定稿"},
                    {"title": "实现响应式首页", "owner": "前端实现", "status": "doing", "evidence": ""},
                ],
                "deliverables": [{"path": "docs/ia.md", "title": "信息架构稿", "trust": "verified"}],
            },
        )
        wiki_dir = self.f_alpha / ".unitable" / "wiki"
        wiki_dir.mkdir(parents=True, exist_ok=True)
        (wiki_dir / "index.md").write_text("# 项目百科导读\n- 首页采用淡灰底色与双栏布局。\n", encoding="utf-8")
        self.db.add_message({"group_id": self.grp_a["id"], "sender_id": "user", "sender_name": "我", "text": "先确认首页结构"})
        self.db.add_message({"group_id": self.grp_a["id"], "sender_id": self.owner_a["id"], "sender_name": "官网群主", "text": "已定稿，采用双栏展示"})

        # Layer 1: thin overview
        ov = self.bh.get_groups_overview()
        self.assertEqual(len(ov), 2)
        alpha_ov = next(x for x in ov if x["group_id"] == self.grp_a["id"])
        self.assertEqual(alpha_ov["progress"], "1/2")

        # Layer 2: detail including S14 wiki excerpt
        det = self.bh.inspect_group_detail("官网改版")
        self.assertTrue(det["ok"])
        self.assertEqual(len(det["plan"]), 2)
        self.assertEqual(len(det["deliverables"]), 1)
        self.assertIn("淡灰底色与双栏布局", det["wiki_index_excerpt"])

        # Layer 3: targeted #msgNo excerpt
        ms = self.bh.read_group_messages("官网改版", msg_start=1, msg_end=2)
        self.assertTrue(ms["ok"])
        self.assertEqual(ms["count"], 2)
        self.assertIn("双栏展示", ms["messages"][1]["text"])

        # Verify zero members were woken
        for m in self.db.list_members(self.grp_a["id"]):
            self.assertEqual(m["state"], "idle")

        # Ambiguous name matching when 2 groups share keyword '组'
        amb = self.bh.resolve_group("组")
        self.assertEqual(amb["status"], "ambiguous")
        self.assertEqual(len(amb["candidates"]), 2)

    def test_06_butler_message_owner_audit_busy_queue_and_max_turns(self) -> None:
        async def _run() -> None:
            # 1. Busy owner -> queued without interrupting, AND leaves visible group chat audit trail!
            self.db.update_member(self.owner_a["id"], {"state": "running", "action_text": "正在写方案"})
            r_q = await self.bh.send_message_to_group_owner(
                group_id_or_name="官网改版组",
                text="用户通过微信要求：今晚先修登录问题，暂缓首页视觉调整。",
                intent="relay",
                source_channel="wechat",
                exchange_id="ex-demo-1",
            )
            self.assertTrue(r_q["ok"])
            self.assertEqual(r_q["status"], "queued")
            owner_now = self.db.get_member(self.owner_a["id"])
            self.assertEqual(owner_now["state"], "running")  # not interrupted
            self.assertEqual(len(owner_now["queue"]), 1)
            msgs = self.db.list_messages(self.grp_a["id"])
            relay_m = msgs[-1]
            self.assertTrue(relay_m["exec_meta"]["butler_relay"])
            self.assertIn("全局管家转达", relay_m["sender_role"])
            self.assertIn("来自微信", relay_m["sender_role"])

            # 2. Turn 2 on same exchange_id still allowed; Turn 3 hard-blocked!
            r_t2 = await self.bh.send_message_to_group_owner(
                group_id_or_name="官网改版组",
                text="补充确认一下登录修复大概需要多久？",
                intent="query",
                source_channel="wechat",
                exchange_id="ex-demo-1",
            )
            self.assertTrue(r_t2["ok"])
            self.assertEqual(r_t2["turn_index"], 2)

            r_t3 = await self.bh.send_message_to_group_owner(
                group_id_or_name="官网改版组",
                text="第三次追问应被硬拦截",
                intent="query",
                source_channel="wechat",
                exchange_id="ex-demo-1",
            )
            self.assertFalse(r_t3["ok"])
            self.assertEqual(r_t3["status"], "max_turns_reached")

        asyncio.run(_run())

    def test_07_scheme_c_background_event_isolation_and_extensibility(self) -> None:
        async def _run() -> None:
            before_butler_cnt = len(self.db.list_butler_messages())

            # Mock isolated background LLM prompt returning notify_now JSON
            async def _fake_bg_prompt(*, event_type: str, prompt: str) -> dict:
                if event_type == "owner_contact_escalation":
                    return {
                        "ok": True,
                        "text": '```json\n{"decision":"notify_now","summary_text":"官网群首屏方案待你选定，以免卡住今晚排期。","reason":"当前非免打扰时段且会阻断推进"}\n```',
                    }
                return {"ok": True, "text": '{"decision":"ok","reason":"自定义后台事件运行成功"}'}

            self.orch.run_butler_background_prompt = _fake_bg_prompt  # type: ignore

            # Create rerouted notification record and execute Scheme C background event
            notif = self.db.add_user_notification(
                {
                    "short_code": "A9",
                    "group_id": self.grp_a["id"],
                    "group_name": self.grp_a["name"],
                    "caller_role": "owner",
                    "caller_id": self.owner_a["id"],
                    "caller_name": self.owner_a["name"],
                    "tier": "L2",
                    "title": "首屏方案待定",
                    "body": "原群主消息",
                    "action_type": "confirm",
                    "status": "rerouted_butler",
                }
            )
            run_rec = self.db.add_butler_event_run(
                {
                    "event_type": "owner_contact_escalation",
                    "group_id": self.grp_a["id"],
                    "input_snapshot": {
                        "notification_id": notif["id"],
                        "short_code": "A9",
                        "group_id": self.grp_a["id"],
                        "group_name": self.grp_a["name"],
                        "tier": "L2",
                        "title": "首屏方案待定",
                        "body": "原群主消息",
                        "action_type": "confirm",
                        "in_dnd": False,
                    },
                    "status": "queued",
                }
            )
            res = await self.bh.execute_background_event(run_rec["id"])
            self.assertTrue(res["ok"])
            self.assertEqual(res["decision"]["decision"], "notify_now")

            # Foreground butler chat history MUST remain completely untouched!
            self.assertEqual(len(self.db.list_butler_messages()), before_butler_cnt)
            # Notification updated to sent with butler's concise reason
            fresh_n = self.db.get_user_notification(notif["id"])
            self.assertEqual(fresh_n["status"], "sent")
            self.assertIn("管家判断立即通知", fresh_n["butler_reason"])

            # Extensibility: register new future background event without touching foreground Butler prompt
            register_butler_event_brief(
                "custom_weekly_audit",
                title="每周巡检示例",
                brief="检查近一周异常并输出摘要。",
                output_schema='{"decision":"ok","reason":"..."}',
            )
            c_run = self.db.add_butler_event_run({"event_type": "custom_weekly_audit", "input_snapshot": {"week": 1}})
            c_res = await self.bh.execute_background_event(c_run["id"])
            self.assertTrue(c_res["ok"])
            self.assertEqual(c_res["decision"]["decision"], "ok")

        asyncio.run(_run())

    def test_08_http_endpoints_settings_ui_and_tools_catalog_linkage(self) -> None:
        async def _run() -> None:
            # 1. /api/bootstrap includes user_comm and contact_user tool with settings_link='notifications'
            c_boot, boot = await self.app.route_api("GET", "/api/bootstrap", {}, {})
            self.assertEqual(c_boot, 200)
            self.assertIn("user_comm", boot)
            plat_tools = boot["tools_catalog"]["platform_collab"]
            cu_tool = next((t for t in plat_tools if t["id"] == "contact_user"), None)
            self.assertIsNotNone(cu_tool)
            self.assertEqual(cu_tool["settings_link"], "notifications")

            # 2. PATCH /api/user-comm/settings persists channel order, all-channel broadcast & DND
            c_pat, pat = await self.app.route_api(
                "PATCH",
                "/api/user-comm/settings",
                {},
                {
                    "channels": [{"id": "wechat_openclaw", "enabled": True}, {"id": "desktop", "enabled": True}],
                    "delivery_mode": "broadcast_all",
                    "dnd_enabled": True,
                    "dnd_start": "22:30",
                    "dnd_end": "07:30",
                    "allow_owner_direct_contact": False,
                },
            )
            self.assertEqual(c_pat, 200)
            pol = pat["user_comm"]["policy"]
            self.assertEqual(pol["channels"][0]["id"], "wechat_openclaw")
            self.assertEqual(pol["delivery_mode"], "broadcast_all")
            self.assertTrue(pol["dnd_enabled"])
            self.assertFalse(pol["allow_owner_direct_contact"])

            # 3. Desktop channel test endpoint
            c_tst, tst = await self.app.route_api("POST", "/api/user-comm/channels/desktop/test", {}, {})
            self.assertEqual(c_tst, 200)
            self.assertTrue(tst["ok"])

            # 4. Butler inspect endpoint
            c_ins, ins = await self.app.route_api("GET", f"/api/butler/groups/{self.grp_a['id']}/inspect", {}, {})
            self.assertEqual(c_ins, 200)
            self.assertEqual(ins["name"], "官网改版组")

            # 5. HTML & JS UI sanity check
            html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
            self.assertIn('data-setsec="notifications"', html)
            self.assertIn("6. 通知与远程沟通", html)
            self.assertIn("7. 通用、备份与诊断", html)
            self.assertIn('id="setsec-notifications"', html)

            js_app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
            self.assertIn("function renderUserCommSettings()", js_app)
            self.assertIn("ms-direct-contact-en", js_app)
            self.assertIn("msg-audit-pill", js_app)

            js_v4 = (ROOT / "web" / "v4_workbench.js").read_text(encoding="utf-8")
            self.assertIn("js-jump-user-comm", js_v4)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
