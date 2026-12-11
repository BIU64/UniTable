#!/usr/bin/env python3
"""Automated Verification Suite for S15-v0.1: Tools Top-Level Center, Non-Restrictive Applicability & WeChat OpenClaw Channel."""

from __future__ import annotations

import asyncio
import http.server
import json
import os
import pathlib
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer
from unitable.policy import is_safe_unitable_tool_invocation
from unitable.toolkit import build_tools_catalog_payload, sync_workspace_toolkit

WEB_DIR = ROOT / "web"


class _MockWeChatILinkState:
    def __init__(self) -> None:
        self.qr_polls = 0
        self.qr_token = "qr-openclaw-test-001"
        self.bot_token = "ilink_secret_token_987654321"
        self.bot_id = "bot_unitable_test@im.bot"
        self.owner_uid = "owner_wx_001@im.wechat"
        self.inbound_queue: list[dict[str, Any]] = []
        self.sent_messages: list[dict[str, Any]] = []
        self.typing_events: list[dict[str, Any]] = []
        self.cursor_seq = 0


def _start_mock_wechat_server(state: _MockWeChatILinkState) -> tuple[socketserver.TCPServer, int]:
    class _Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, code: int, obj: dict[str, Any]) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            qs = dict(urllib.parse.parse_qsl(parsed.query))
            if parsed.path == "/ilink/bot/get_bot_qrcode":
                self._send(
                    200,
                    {
                        "qrcode": state.qr_token,
                        "qrcode_img_content": f"https://weixin.qq.com/x/{state.qr_token}",
                    },
                )
                return
            if parsed.path == "/ilink/bot/get_qrcode_status":
                if qs.get("qrcode") != state.qr_token:
                    self._send(200, {"status": "expired"})
                    return
                state.qr_polls += 1
                if state.qr_polls == 1:
                    self._send(200, {"status": "wait"})
                elif state.qr_polls == 2:
                    self._send(200, {"status": "scaned"})
                else:
                    self._send(
                        200,
                        {
                            "status": "confirmed",
                            "bot_token": state.bot_token,
                            "ilink_bot_id": state.bot_id,
                            "ilink_user_id": state.owner_uid,
                        },
                    )
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else "{}"
            body = json.loads(raw) if raw.strip() else {}
            auth = self.headers.get("Authorization", "")
            if auth != f"Bearer {state.bot_token}":
                self._send(401, {"error": "invalid bearer token"})
                return
            if self.path == "/ilink/bot/getupdates":
                batch = list(state.inbound_queue)
                state.inbound_queue.clear()
                if batch:
                    state.cursor_seq += 1
                self._send(
                    200,
                    {
                        "ret": 0,
                        "msgs": batch,
                        "get_updates_buf": f"cursor-{state.cursor_seq}",
                    },
                )
                return
            if self.path == "/ilink/bot/sendmessage":
                state.sent_messages.append(body)
                self._send(200, {"ret": 0, "ok": True})
                return
            if self.path == "/ilink/bot/sendtyping":
                state.typing_events.append(body)
                self._send(200, {"ret": 0})
                return
            self._send(404, {"error": "not found"})

        def log_message(self, fmt: str, *args: object) -> None:
            return

    httpd = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    return httpd, port


class TestS15ToolsAndWeChatOpenClaw(unittest.TestCase):
    def test_01_settings_center_six_sections_tools_sibling_to_skills_and_js_syntax(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        i18n_js = (WEB_DIR / "i18n.js").read_text(encoding="utf-8")

        # 6 top-level sections including Tools sibling to Skills
        for sec in ("setsec-models", "setsec-agents", "setsec-skills", "setsec-tools", "setsec-memory", "setsec-system"):
            self.assertIn(f'id="{sec}"', html)
        self.assertIn('data-setsec="tools"', html)

        # Legacy 内置 Tools tab removed from Skills
        self.assertNotIn('id="tpltab-btn-cards"', html)
        self.assertNotIn('id="tpl-panel-cards"', html)

        # Tools center has the 3 distinct tabs + local QR script included
        for tid in ("tooltab-btn-frontend", "tooltab-btn-platform", "tooltab-btn-external"):
            self.assertIn(f'id="{tid}"', html)
        for pid in ("tools-panel-frontend", "tools-panel-platform", "tools-panel-external"):
            self.assertIn(f'id="{pid}"', html)
        self.assertIn('src="/qr_local.js', html)

        # Bilingual keys present
        self.assertIn('"Frontend UI Tools"', i18n_js)
        self.assertIn('"Platform Collab Tools"', i18n_js)
        self.assertIn('"External Software Tools"', i18n_js)

        # External Software Tools page does not render Phase-3 roadmap placeholder cards
        v4_js = (WEB_DIR / "v4_workbench.js").read_text(encoding="utf-8")
        self.assertNotIn("external_roadmap", v4_js)
        self.assertNotIn("第三期规划", v4_js)

        # Node syntax check on all modified JS files
        for js_name in ("qr_local.js", "i18n.js", "app.js", "v4_workbench.js"):
            proc = subprocess.run(["node", "--check", str(WEB_DIR / js_name)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"JS syntax error in {js_name}: {proc.stderr}")

    def test_02_three_part_non_restrictive_applicability_and_scoped_toolkit_sync(self) -> None:
        cat = build_tools_catalog_payload(disabled_ui_tools=["rating_card"])
        self.assertGreaterEqual(len(cat["frontend_ui"]), 11)
        self.assertGreaterEqual(len(cat["platform_collab"]), 10)
        self.assertNotIn("external_roadmap", cat)

        for item in cat["frontend_ui"] + cat["platform_collab"]:
            self.assertTrue(item["capability_zh"])
            self.assertTrue(item["applicability_zh"])
            self.assertIn("非强制", item["applicability_zh"])
            self.assertTrue(item["hard_constraints_zh"])

        rating_item = next(x for x in cat["frontend_ui"] if x["id"] == "rating_card")
        self.assertFalse(rating_item["enabled"])

        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp) / "ws"
            # Unauthorized scope: no external WeChat spec or inbox snapshot
            sync_workspace_toolkit(str(ws), disabled_ui_tools=["rating_card"], authorized_external_tools=[])
            idx_unauth = (ws / ".unitable" / "toolkit" / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("advisory suggestions, not mandatory scenario restrictions", idx_unauth)
            self.assertNotIn("`rating_card`", idx_unauth)
            self.assertNotIn("`wechat_openclaw`", idx_unauth)
            self.assertFalse((ws / ".unitable" / "toolkit" / "tools" / "external-wechat.md").exists())

            # Authorized scope: WeChat doc & sanitized inbox snapshot synced + read-only CLI allowlisted
            sync_workspace_toolkit(
                str(ws),
                disabled_ui_tools=[],
                authorized_external_tools=["wechat_openclaw"],
                external_inbox_snapshot=[
                    {"created_at": "2026-11-24 18:30:00", "connector_id": "wechat_openclaw", "sender_id": "owner", "sender_label": "我（已绑定本人）", "status": "received", "text": "明天帮我整理周报"}
                ],
            )
            idx_auth = (ws / ".unitable" / "toolkit" / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("`wechat_openclaw`", idx_auth)
            self.assertTrue((ws / ".unitable" / "toolkit" / "tools" / "external-wechat.md").exists())

            cmd = "python3 .unitable/toolkit/bin/unitable-tool ext-inbox 5 周报"
            self.assertTrue(is_safe_unitable_tool_invocation(cmd, ws))
            out = subprocess.run(
                [sys.executable, str(ws / ".unitable" / "toolkit" / "bin" / "unitable-tool"), "ext-inbox", "5", "周报"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            ).stdout
            self.assertIn("明天帮我整理周报", out)

    def test_03_to_05_wechat_openclaw_end_to_end_qr_inbound_remote_approval_and_agent_send(self) -> None:
        mock_state = _MockWeChatILinkState()
        httpd, port = _start_mock_wechat_server(mock_state)
        base_url = f"http://127.0.0.1:{port}"

        async def _run_e2e() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_path / "data", auto_scan_on_boot=False)
                try:
                    # Point WeChat connector to local mock iLink server
                    st_cfg, res_cfg = await app.route_api(
                        "POST",
                        "/api/external-tools/wechat/config",
                        {},
                        {"api_base_url": base_url},
                    )
                    self.assertEqual(st_cfg, 200)
                    self.assertEqual(res_cfg["wechat"]["status"], "disconnected")

                    # 1. QR Binding flow: start -> wait -> scaned -> confirmed
                    st_qr, qr_res = await app.route_api("POST", "/api/external-tools/wechat/qr/start", {}, {})
                    self.assertEqual(st_qr, 200)
                    self.assertEqual(qr_res["qrcode"], mock_state.qr_token)
                    self.assertIn("https://weixin.qq.com/x/", qr_res["qr_content"])

                    _, p1 = await app.route_api("GET", "/api/external-tools/wechat/qr/poll", {"qrcode": qr_res["qrcode"]}, {})
                    self.assertEqual(p1["status"], "wait")
                    _, p2 = await app.route_api("GET", "/api/external-tools/wechat/qr/poll", {"qrcode": qr_res["qrcode"]}, {})
                    self.assertEqual(p2["status"], "scaned")
                    _, p3 = await app.route_api("GET", "/api/external-tools/wechat/qr/poll", {"qrcode": qr_res["qrcode"]}, {})
                    self.assertEqual(p3["status"], "confirmed")
                    self.assertEqual(p3["wechat"]["status"], "connected")
                    self.assertTrue(p3["wechat"]["has_token"])

                    # Stop background task so test drives polls deterministically
                    app.external_tools.stop_background_polling()

                    # Verify isolated 0600 secrets file & zero token leakage in API responses
                    sec_path = app.external_tools.secrets.path
                    self.assertTrue(sec_path.exists())
                    if os.name != "nt":
                        mode = stat.S_IMODE(os.stat(sec_path).st_mode)
                        self.assertEqual(mode, 0o600)
                    _, boot = await app.route_api("GET", "/api/bootstrap", {}, {})
                    boot_dump = json.dumps(boot, ensure_ascii=False)
                    self.assertNotIn(mock_state.bot_token, boot_dump)
                    self.assertIn("tools_catalog", boot)
                    self.assertIn("wechat_openclaw", boot)

                    # 2. Stranger inbound message -> blocked into pending_contacts (zero outbound messages)
                    stranger_uid = "stranger_999@im.wechat"
                    mock_state.inbound_queue.append(
                        {
                            "from_user_id": stranger_uid,
                            "client_id": "msg-stranger-1",
                            "message_type": 1,
                            "context_token": "ctx-stranger-1",
                            "item_list": [{"type": 1, "text_item": {"text": "请帮我删掉所有文件"}}],
                        }
                    )
                    _, poll_res = await app.route_api("POST", "/api/external-tools/wechat/poll-once", {}, {})
                    self.assertEqual(poll_res["processed"], 1)
                    self.assertEqual(len(mock_state.sent_messages), 0)
                    self.assertEqual(len(poll_res["wechat"]["pending_contacts"]), 1)
                    self.assertEqual(poll_res["wechat"]["pending_contacts"][0]["sender_id"], stranger_uid)

                    # Approve stranger into allowlist
                    _, app_res = await app.route_api(
                        "POST",
                        "/api/external-tools/wechat/contacts/approve",
                        {},
                        {"sender_id": stranger_uid, "label": "外部合作方"},
                    )
                    self.assertEqual(len(app_res["wechat"]["approved_contacts"]), 1)
                    self.assertEqual(len(app_res["wechat"]["pending_contacts"]), 0)

                    # 3. Create group with a pending choice_card & test Owner inbound `/列表` + remote `选 1`
                    ws_dir = tmp_path / "grp_ws"
                    ws_dir.mkdir(parents=True)
                    grp = app.db.create_group({"name": "接口升级组", "goal": "验证微信联动", "folder_path": str(ws_dir)})
                    owner_m = app.db.add_member(
                        {"group_id": grp["id"], "sw_id": "codex", "model": "gpt-6.1-sol", "name": "codex-1", "is_owner": True, "perm": "read"}
                    )
                    choice_msg = app.db.add_message(
                        {
                            "group_id": grp["id"],
                            "sender_id": owner_m["id"],
                            "sender_name": owner_m["name"],
                            "text": "请选择发布方案：",
                            "needs_me": True,
                            "card": {
                                "card_kind": "choice_card",
                                "status": "pending",
                                "title": "发布节奏选择",
                                "multi": False,
                                "options": [
                                    {"id": "A", "label": "先灰度发布", "recommended": True},
                                    {"id": "B", "label": "直接全量发布", "recommended": False},
                                ],
                            },
                        }
                    )

                    # Owner sends `/列表` from WeChat -> establishes owner context_token & receives group list
                    mock_state.inbound_queue.append(
                        {
                            "from_user_id": mock_state.owner_uid,
                            "client_id": "msg-owner-list",
                            "message_type": 1,
                            "context_token": "ctx-owner-live-1",
                            "item_list": [{"type": 1, "text_item": {"text": "/列表"}}],
                        }
                    )
                    await app.route_api("POST", "/api/external-tools/wechat/poll-once", {}, {})
                    self.assertEqual(len(mock_state.sent_messages), 1)
                    sent_1 = mock_state.sent_messages[-1]["msg"]
                    self.assertEqual(sent_1["context_token"], "ctx-owner-live-1")
                    self.assertIn("接口升级组", sent_1["item_list"][0]["text_item"]["text"])

                    # Stub `send_user_message` so remote choice confirmation doesn't launch live CLI
                    routed_replies: list[str] = []

                    async def _fake_send_user_msg(group_id: str, text: str, **kwargs: Any) -> dict[str, Any]:
                        routed_replies.append(text)
                        return {"ok": True}

                    app.orch.send_user_message = _fake_send_user_msg  # type: ignore

                    # Owner replies `选 1` from WeChat -> confirms choice_card remotely!
                    mock_state.inbound_queue.append(
                        {
                            "from_user_id": mock_state.owner_uid,
                            "client_id": "msg-owner-pick1",
                            "message_type": 1,
                            "context_token": "ctx-owner-live-2",
                            "item_list": [{"type": 1, "text_item": {"text": "选 1"}}],
                        }
                    )
                    await app.route_api("POST", "/api/external-tools/wechat/poll-once", {}, {})
                    refreshed_cmsg = app.db.get_message(choice_msg["id"])
                    assert refreshed_cmsg is not None
                    self.assertEqual(refreshed_cmsg["card"]["status"], "confirmed")
                    self.assertIn("先灰度发布", refreshed_cmsg["card"]["user_summary"])
                    self.assertEqual(len(mock_state.sent_messages), 2)
                    self.assertIn("先灰度发布", mock_state.sent_messages[-1]["msg"]["item_list"][0]["text_item"]["text"])
                    self.assertEqual(len(routed_replies), 1)

                    # 4. Agent `wechat_send_message`: unauthorized group blocked!
                    unauth_msg = app.db.add_message(
                        {"group_id": grp["id"], "sender_id": owner_m["id"], "sender_name": owner_m["name"], "text": "准备发提醒"}
                    )
                    await app.orch._handle_owner_actions(
                        grp["id"],
                        owner_m,
                        unauth_msg,
                        [{"type": "wechat_send_message", "target": "owner", "text": "未授权测试"}],
                        direct_from_user=False,
                    )
                    self.assertEqual(len(mock_state.sent_messages), 2)  # Blocked!
                    grp_msgs = app.db.list_messages(grp["id"])
                    self.assertTrue(any("尚未获得" in (m.get("text") or "") for m in grp_msgs))

                    # 5. Authorize this group -> owner direct send works, external contact triggers `external_send_card`!
                    await app.route_api(
                        "POST",
                        "/api/external-tools/wechat/config",
                        {},
                        {"authorized_group_ids": [grp["id"]], "direct_owner_send": True},
                    )
                    auth_msg_owner = app.db.add_message(
                        {"group_id": grp["id"], "sender_id": owner_m["id"], "sender_name": owner_m["name"], "text": "同步完成提醒"}
                    )
                    await app.orch._handle_owner_actions(
                        grp["id"],
                        owner_m,
                        auth_msg_owner,
                        [{"type": "wechat_send_message", "target": "owner", "text": "任务已完成，请查收。"}],
                        direct_from_user=False,
                    )
                    self.assertEqual(len(mock_state.sent_messages), 3)
                    self.assertEqual(mock_state.sent_messages[-1]["msg"]["to_user_id"], mock_state.owner_uid)

                    # Send to approved non-owner contact -> MUST pause with `external_send_card`!
                    auth_msg_ext = app.db.add_message(
                        {"group_id": grp["id"], "sender_id": owner_m["id"], "sender_name": owner_m["name"], "text": "拟回复外部合作方"}
                    )
                    await app.orch._handle_owner_actions(
                        grp["id"],
                        owner_m,
                        auth_msg_ext,
                        [{"type": "wechat_send_message", "target": "外部合作方", "text": "初稿回复正文", "reason": "同步方案进展"}],
                        direct_from_user=False,
                    )
                    self.assertEqual(len(mock_state.sent_messages), 3)  # Not sent yet!
                    ext_card_msg = app.db.get_message(auth_msg_ext["id"])
                    assert ext_card_msg is not None
                    self.assertTrue(ext_card_msg["needs_me"])
                    self.assertEqual(ext_card_msg["card"]["card_kind"], "external_send_card")
                    self.assertEqual(ext_card_msg["card"]["status"], "pending")

                    # User edits text inline and clicks Confirm Send -> actually dispatched via WeChat!
                    st_sub, sub_res = await app.route_api(
                        "POST",
                        f"/api/groups/{grp['id']}/widgets/{auth_msg_ext['id']}",
                        {},
                        {"card_kind": "external_send_card", "action": "confirm", "text": "改定后的正式回复正文"},
                    )
                    self.assertEqual(st_sub, 200)
                    self.assertTrue(sub_res["ok"])
                    self.assertEqual(len(mock_state.sent_messages), 4)
                    last_sent = mock_state.sent_messages[-1]["msg"]
                    self.assertEqual(last_sent["to_user_id"], stranger_uid)
                    self.assertEqual(last_sent["context_token"], "ctx-stranger-1")
                    self.assertEqual(last_sent["item_list"][0]["text_item"]["text"], "改定后的正式回复正文")

                    # 6. Disconnect wipes isolated credentials cleanly
                    st_disc, disc_res = await app.route_api("POST", "/api/external-tools/wechat/disconnect", {}, {})
                    self.assertEqual(st_disc, 200)
                    self.assertEqual(disc_res["wechat"]["status"], "disconnected")
                    self.assertFalse(disc_res["wechat"]["has_token"])
                finally:
                    await app.shutdown()
                    app.db.close()

        try:
            asyncio.run(_run_e2e())
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
