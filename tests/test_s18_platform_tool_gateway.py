"""S18-v0.1 Verification Suite:
1. Dual-axis permission model (OS read-only vs. Platform Data Scopes)
2. Unified Scoped Local Platform Tool Gateway & MCP JSON-RPC 2.0 endpoint
3. Global Butler 3-tier progressive visibility (active-only Tier-0 overview + live Tier-1/2 drill-down + archived search)
4. Thin `unitable-tool` live loopback proxy with scope tokens stored outside project folders
5. Butler cross-group confirmed dispatch (`send_message` / `pause_all` / `resume`) + archived guard
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer  # noqa: E402
from unitable.harness import build_butler_prompt  # noqa: E402
from unitable.policy import classify_acp_permission_request, is_safe_unitable_tool_invocation  # noqa: E402
from unitable.tool_gateway import PlatformScope, build_active_groups_index_for_butler  # noqa: E402
from unitable.toolkit import sync_workspace_toolkit  # noqa: E402


def _http_post_json(url: str, body: dict, headers: dict[str, str] | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestS18PlatformToolGateway(unittest.TestCase):
    def test_01_tier0_active_only_overview_and_shared_folder_conflict(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                shared_ws = tmp_p / "hw_repo"
                shared_ws.mkdir()
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    g1 = app.db.create_group({"name": "硬件品牌", "goal": "梳理硬件品牌定位与产品线", "folder_path": str(shared_ws)})
                    g2 = app.db.create_group({"name": "外观设计", "goal": "完成首款设备工业设计稿", "folder_path": str(shared_ws)})
                    g_arch = app.db.create_group({"name": "旧版固件调研", "goal": "蓝牙协议对比", "folder_path": str(tmp_p / "old_fw")})
                    app.db.update_group(g1["id"], {"plan": [{"title": "竞品盘点", "status": "done"}, {"title": "命名提案", "status": "doing"}]})
                    app.db.update_group(g_arch["id"], {"archived": True})

                    md, rows = build_active_groups_index_for_butler(app.db)
                    self.assertEqual(len(rows), 2)
                    self.assertIn("硬件品牌", md)
                    self.assertIn("外观设计", md)
                    self.assertIn("1/2", md)
                    self.assertIn("SHARED WITH: 外观设计", md)
                    self.assertNotIn("旧版固件调研", md)
                    self.assertIn("1 archived group", md)

                    # Initial Butler prompt + incremental State Update carry Tier-0 overview
                    p_init, h1 = build_butler_prompt(
                        user_text="硬件品牌进展怎么样？",
                        recent_history=[],
                        connected_softwares=[],
                        prefs=app.db.get_current_preferences(),
                        active_groups_brief=md,
                    )
                    self.assertIn("硬件品牌", p_init)
                    self.assertIn("never run shell commands like `ls` or `cat`", p_init)
                    self.assertIn("butler_dispatch_card", p_init)

                    # Changing plan progress alters hash -> triggers compact [State Update]
                    app.db.update_group(g1["id"], {"plan": [{"title": "竞品盘点", "status": "done"}, {"title": "命名提案", "status": "done"}]})
                    md2, _ = build_active_groups_index_for_butler(app.db)
                    p_upd, h2 = build_butler_prompt(
                        user_text="再帮我看看进度",
                        recent_history=[],
                        connected_softwares=[],
                        prefs=app.db.get_current_preferences(),
                        has_active_session=True,
                        prev_butler_hash=h1,
                        active_groups_brief=md2,
                    )
                    self.assertNotEqual(h1, h2)
                    self.assertIn("[State Update]", p_upd)
                    self.assertIn("2/2", p_upd)
                    self.assertIn("group-detail", p_upd)

                    st, ov = await app.route_api("GET", "/api/butler/groups-overview", {}, {})
                    self.assertEqual(st, 200)
                    self.assertEqual(len(ov["groups"]), 2)
                finally:
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_02_dual_axis_scope_isolation_and_live_unitable_tool_proxy(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                ws_a = tmp_p / "ws_hw"
                ws_b = tmp_p / "ws_design"
                (ws_a / ".unitable" / "wiki").mkdir(parents=True)
                (ws_a / ".unitable" / "wiki" / "INDEX.md").write_text("# 硬件品牌百科\n核心受众：极客与创作者。\n", encoding="utf-8")
                ws_b.mkdir(parents=True)
                butler_ws = tmp_p / "data" / "workspaces" / "_butler"

                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                port = srv.sockets[0].getsockname()[1]
                gw_url = f"http://127.0.0.1:{port}"
                app.set_local_gateway_endpoint(gw_url)

                try:
                    g_a = app.db.create_group({"name": "硬件品牌", "goal": "制定品牌定位", "folder_path": str(ws_a)})
                    g_b = app.db.create_group({"name": "外观设计", "goal": "设计机身材质", "folder_path": str(ws_b)})
                    g_arch = app.db.create_group({"name": "旧版固件调研", "goal": "低功耗蓝牙芯片选型", "folder_path": str(tmp_p / "ws_old")})
                    app.db.update_group(g_arch["id"], {"archived": True, "consensus": ["优先选用低功耗芯片 X900。"]})
                    app.db.add_message({"group_id": g_a["id"], "sender_id": "m1", "sender_name": "策略成员", "kind": "text", "text": "初稿建议主打极简桌面硬件路线。"})
                    app.db.add_message({"group_id": g_arch["id"], "sender_id": "m2", "sender_name": "硬件成员", "kind": "text", "text": "旧版固件实测待机电流 12uA。"})

                    # Issue tokens & sync toolkit for Butler (global_control) and Group A (group_isolated)
                    b_kwargs = app.orch._toolkit_ext_kwargs(
                        "butler", scope_kind="global_control", actor_role="butler", actor_name="全局管家", workspace_root=str(butler_ws)
                    )
                    sync_workspace_toolkit(str(butler_ws), prefs=app.db.get_current_preferences(), **b_kwargs)

                    a_kwargs = app.orch._toolkit_ext_kwargs(
                        g_a["id"], scope_kind="group_isolated", group_id=g_a["id"], actor_role="worker", actor_name="策略成员", workspace_root=str(ws_a)
                    )
                    sync_workspace_toolkit(str(ws_a), prefs=app.db.get_current_preferences(), **a_kwargs)

                    # Scope token file lives strictly outside user project folder with 0600 perms
                    tok_file_a = pathlib.Path(a_kwargs["scope_token_file"])
                    self.assertTrue(tok_file_a.exists())
                    self.assertFalse(tok_file_a.resolve().is_relative_to(ws_a.resolve()))
                    if os.name != "nt":
                        self.assertEqual(stat.S_IMODE(os.stat(tok_file_a).st_mode), 0o600)

                    # Read-only policy allows new unitable-tool commands while blocking ls/cat
                    self.assertTrue(is_safe_unitable_tool_invocation("python3 .unitable/toolkit/bin/unitable-tool group-detail 硬件品牌", butler_ws))
                    self.assertTrue(is_safe_unitable_tool_invocation("python3 .unitable/toolkit/bin/unitable-tool search-groups 固件", butler_ws))
                    ls_cls = classify_acp_permission_request({"kind": "execute"}, {"command": "ls -la"}, "ls -la", str(butler_ws))
                    self.assertEqual(ls_cls["category"], "exec_cmd")

                    # Mutate DB AFTER toolkit sync to prove live real-time gateway (zero stale snapshot!)
                    app.db.add_message({"group_id": g_a["id"], "sender_id": "m1", "sender_name": "策略成员", "kind": "text", "text": "实时更新：已完成第 2 版命名清单。"})

                    loop = asyncio.get_running_loop()
                    b_tool = str(butler_ws / ".unitable" / "toolkit" / "bin" / "unitable-tool")
                    a_tool = str(ws_a / ".unitable" / "toolkit" / "bin" / "unitable-tool")

                    # Butler Tier-0, Tier-1, Tier-2 & archived search via real loopback HTTP
                    p_ov = await loop.run_in_executor(None, lambda: subprocess.run([sys.executable, b_tool, "groups-overview"], capture_output=True, text=True))
                    self.assertEqual(p_ov.returncode, 0, p_ov.stderr)
                    self.assertIn("硬件品牌", p_ov.stdout)
                    self.assertNotIn("旧版固件调研", p_ov.stdout)

                    p_det = await loop.run_in_executor(None, lambda: subprocess.run([sys.executable, b_tool, "group-detail", "硬件品牌"], capture_output=True, text=True))
                    self.assertEqual(p_det.returncode, 0, p_det.stderr)
                    self.assertIn("极客与创作者", p_det.stdout)

                    p_msg = await loop.run_in_executor(None, lambda: subprocess.run([sys.executable, b_tool, "group-messages", "硬件品牌", "1-5"], capture_output=True, text=True))
                    self.assertEqual(p_msg.returncode, 0, p_msg.stderr)
                    self.assertIn("已完成第 2 版命名清单", p_msg.stdout)

                    p_arch = await loop.run_in_executor(None, lambda: subprocess.run([sys.executable, b_tool, "search-groups", "12uA"], capture_output=True, text=True))
                    self.assertEqual(p_arch.returncode, 0, p_arch.stderr)
                    self.assertIn("旧版固件调研", p_arch.stdout)

                    # Group A isolated member: own group allowed, cross-group & overview BLOCKED (403)
                    p_self = await loop.run_in_executor(None, lambda: subprocess.run([sys.executable, a_tool, "group-detail"], capture_output=True, text=True))
                    self.assertEqual(p_self.returncode, 0, p_self.stderr)
                    self.assertIn("硬件品牌", p_self.stdout)

                    p_cross = await loop.run_in_executor(None, lambda: subprocess.run([sys.executable, a_tool, "group-detail", "外观设计"], capture_output=True, text=True))
                    self.assertNotEqual(p_cross.returncode, 0)
                    self.assertIn("隔离视野", p_cross.stderr)

                    p_ov_deny = await loop.run_in_executor(None, lambda: subprocess.run([sys.executable, a_tool, "groups-overview"], capture_output=True, text=True))
                    self.assertNotEqual(p_ov_deny.returncode, 0)

                    # Invalid token rejected with HTTP 403
                    st_bad, _ = await loop.run_in_executor(
                        None, lambda: _http_post_json(f"{gw_url}/api/platform-tools/rpc", {"tool": "groups_overview"}, {"X-Unitable-Scope-Token": "forged"})
                    )
                    self.assertEqual(st_bad, 403)
                finally:
                    srv.close()
                    await srv.wait_closed()
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_03_mcp_jsonrpc_endpoint_scoped_tool_discovery_and_execution(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    g_a = app.db.create_group({"name": "市场调研", "goal": "调研海外渠道"})
                    g_b = app.db.create_group({"name": "财务测算", "goal": "季度毛利表"})

                    b_tok, _ = app.tool_gateway.issue_token_for_scope(PlatformScope(scope_kind="global_control", scope_id="butler", actor_role="butler"))
                    a_tok, _ = app.tool_gateway.issue_token_for_scope(PlatformScope(scope_kind="group_isolated", scope_id=g_a["id"], group_id=g_a["id"], actor_role="worker"))

                    # Initialize & tools/list for Butler vs Group A
                    st_i, res_i = await app.route_api("POST", "/api/platform-tools/mcp", {}, {"jsonrpc": "2.0", "id": 1, "method": "initialize"}, headers={"x-unitable-scope-token": b_tok})
                    self.assertEqual(st_i, 200)
                    self.assertEqual(res_i["result"]["serverInfo"]["name"], "unitable-platform-tools")

                    _, res_bl = await app.route_api("POST", "/api/platform-tools/mcp", {}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers={"x-unitable-scope-token": b_tok})
                    b_names = {t["name"] for t in res_bl["result"]["tools"]}
                    self.assertIn("groups_overview", b_names)
                    self.assertIn("search_groups", b_names)

                    _, res_al = await app.route_api("POST", "/api/platform-tools/mcp", {}, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, headers={"x-unitable-scope-token": a_tok})
                    a_names = {t["name"] for t in res_al["result"]["tools"]}
                    self.assertNotIn("groups_overview", a_names)
                    self.assertNotIn("search_groups", a_names)

                    # Butler tools/call works; Group A cross-group call returns isError=True
                    _, res_bc = await app.route_api(
                        "POST",
                        "/api/platform-tools/mcp",
                        {},
                        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "groups_overview", "arguments": {}}},
                        headers={"authorization": f"Bearer {b_tok}"},
                    )
                    self.assertFalse(res_bc["result"]["isError"])
                    self.assertIn("市场调研", res_bc["result"]["content"][0]["text"])

                    _, res_ac = await app.route_api(
                        "POST",
                        "/api/platform-tools/mcp",
                        {},
                        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "group_detail", "arguments": {"group_ref": g_b["name"]}}},
                        headers={"x-unitable-scope-token": a_tok},
                    )
                    self.assertTrue(res_ac["result"]["isError"])
                    self.assertIn("权限拦截", res_ac["result"]["content"][0]["text"])
                finally:
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_04_butler_cross_group_confirmed_dispatch_send_pause_resume_and_archive_guard(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    grp = app.db.create_group({"name": "硬件品牌", "goal": "敲定硬件定位"})
                    gid = grp["id"]
                    owner = app.db.add_member({"group_id": gid, "name": "群主", "role_kind": "owner", "role_title": "协调人", "is_owner": True, "sw_id": "claude", "model": "sonnet"})
                    g_arch = app.db.create_group({"name": "已归档旧组", "goal": "历史存档"})
                    app.db.update_group(g_arch["id"], {"archived": True})

                    # Archived group rejected upfront
                    bad_card, bad_err = app.orch._build_butler_dispatch_confirm_card(
                        {"type": "butler_dispatch_card", "targetGroup": "已归档旧组", "operation": "send_message", "message": "继续"}
                    )
                    self.assertIsNone(bad_card)
                    self.assertIn("已归档", bad_err)

                    # Build pending confirmation card for active group (zero changes before confirm!)
                    card, err = app.orch._build_butler_dispatch_confirm_card(
                        {"type": "butler_dispatch_card", "targetGroup": "硬件品牌", "operation": "send_message", "message": "按方案 A 继续推进"}
                    )
                    self.assertEqual(err, "")
                    self.assertIsNotNone(card)
                    self.assertEqual(card["card_kind"], "action_confirm_card")
                    self.assertEqual(len(app.db.list_messages(gid)), 0)

                    # Confirm with edited text -> attributed relay message lands in target group
                    bmsg = app.db.add_butler_message({"sender": "butler", "text": "请确认是否转达", "card": card})
                    res_send = await app.orch.submit_butler_card_action(
                        bmsg["id"],
                        {"action": "confirm", "body_text": "按方案 A 继续推进，今晚前给我一版摘要"},
                    )
                    self.assertTrue(res_send["ok"])
                    self.assertEqual(res_send["message"]["card"]["status"], "confirmed")
                    msgs = app.db.list_messages(gid)
                    self.assertTrue(any("全局管家代用户确认转达" in str(m.get("text", "")) and "今晚前给我一版摘要" in str(m.get("text", "")) for m in msgs))

                    # Pause all via confirmed card
                    p_card, _ = app.orch._build_butler_dispatch_confirm_card(
                        {"type": "butler_dispatch_card", "targetGroup": "硬件品牌", "operation": "pause_all"}
                    )
                    bmsg_p = app.db.add_butler_message({"sender": "butler", "text": "确认暂停？", "card": p_card})
                    res_p = await app.orch.submit_butler_card_action(bmsg_p["id"], {"action": "confirm"})
                    self.assertTrue(res_p["ok"])
                    self.assertTrue(app.db.get_group(gid)["all_paused"])
                    ov_paused, _ = build_active_groups_index_for_butler(app.db)
                    self.assertIn("已暂停", ov_paused)

                    # Resume via confirmed card
                    r_card, _ = app.orch._build_butler_dispatch_confirm_card(
                        {"type": "butler_dispatch_card", "targetGroup": "硬件品牌", "operation": "resume"}
                    )
                    bmsg_r = app.db.add_butler_message({"sender": "butler", "text": "确认恢复？", "card": r_card})
                    res_r = await app.orch.submit_butler_card_action(bmsg_r["id"], {"action": "confirm"})
                    self.assertTrue(res_r["ok"])
                    self.assertFalse(app.db.get_group(gid)["all_paused"])
                finally:
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
