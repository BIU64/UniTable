"""UniTable Release Readiness & Security Regression Suite."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer  # noqa: E402
from unitable.followup_engine import validate_followup_spec  # noqa: E402
from unitable.toolkit import sync_workspace_toolkit  # noqa: E402


def _raw_http(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: dict | str | bytes | None = None,
) -> tuple[int, str, dict[str, str], bytes]:
    hdrs = dict(headers or {})
    body_b = b""
    if body is not None:
        if isinstance(body, dict):
            body_b = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            body_b = body.encode("utf-8")
        else:
            body_b = body
        hdrs["Content-Length"] = str(len(body_b))
    hdrs.setdefault("Host", f"127.0.0.1:{port}")
    hdrs.setdefault("Connection", "close")
    req_lines = [f"{method} {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in hdrs.items()]
    raw_req = ("\r\n".join(req_lines) + "\r\n\r\n").encode("utf-8") + body_b
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(raw_req)
        chunks: list[bytes] = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    raw_resp = b"".join(chunks)
    head, _, payload = raw_resp.partition(b"\r\n\r\n")
    head_lines = head.decode("utf-8", errors="replace").split("\r\n")
    status_line = head_lines[0] if head_lines else ""
    parts = status_line.split(" ", 2)
    status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    resp_hdrs: dict[str, str] = {}
    for hl in head_lines[1:]:
        if ":" in hl:
            k, v = hl.split(":", 1)
            resp_hdrs[k.strip().lower()] = v.strip()
    return status, status_line, resp_hdrs, payload


def _ws_handshake(port: int, path: str = "/ws", extra_headers: dict[str, str] | None = None) -> tuple[int, str, bytes]:
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    hdrs = {
        "Host": f"127.0.0.1:{port}",
        "Upgrade": "websocket",
        "Connection": "Upgrade",
        "Sec-WebSocket-Key": key,
        "Sec-WebSocket-Version": "13",
    }
    if extra_headers:
        hdrs.update(extra_headers)
    req = ("\r\n".join([f"GET {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in hdrs.items()]) + "\r\n\r\n").encode("utf-8")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.settimeout(3.0)
        sock.sendall(req)
        data = sock.recv(4096)
    head, _, body = data.partition(b"\r\n\r\n")
    status_line = head.decode("utf-8", errors="replace").split("\r\n")[0] if head else ""
    parts = status_line.split(" ", 2)
    status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    return status, status_line, body


class TestUniTableReleaseReadiness(unittest.TestCase):
    def test_01_loopback_host_origin_security_headers_and_debug_gate(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_path / "data", auto_scan_on_boot=False, debug_mode=False)
                grp = app.db.create_group({"name": "安全实测组", "goal": "验证跨站防护", "folder_path": str(tmp_path / "ws")})
                app.db.add_member({"group_id": grp["id"], "sw_id": "codex", "model": "gpt-5.4", "name": "群主", "is_owner": True})
                srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                port = srv.sockets[0].getsockname()[1]
                loop = asyncio.get_running_loop()
                try:
                    # 1. Normal loopback GET / & /api/bootstrap carry nosniff + X-Frame-Options
                    st_idx, _, hdr_idx, _ = await loop.run_in_executor(None, lambda: _raw_http(port, "GET", "/"))
                    self.assertEqual(st_idx, 200)
                    self.assertEqual(hdr_idx.get("x-content-type-options"), "nosniff")
                    self.assertEqual(hdr_idx.get("x-frame-options"), "DENY")

                    st_boot, _, hdr_boot, _ = await loop.run_in_executor(None, lambda: _raw_http(port, "GET", "/api/bootstrap"))
                    self.assertEqual(st_boot, 200)
                    self.assertEqual(hdr_boot.get("x-content-type-options"), "nosniff")
                    self.assertEqual(hdr_boot.get("x-frame-options"), "DENY")

                    # 2. Evil Host (DNS rebinding) -> 403
                    st_host, _, _, _ = await loop.run_in_executor(
                        None,
                        lambda: _raw_http(port, "GET", "/api/bootstrap", headers={"Host": "evil.example"}),
                    )
                    self.assertEqual(st_host, 403)

                    # 3. Cross-site Origin on GET, POST, and WebSocket -> 403
                    st_org_get, _, _, _ = await loop.run_in_executor(
                        None,
                        lambda: _raw_http(port, "GET", "/api/bootstrap", headers={"Origin": "https://evil.example"}),
                    )
                    self.assertEqual(st_org_get, 403)

                    st_org_post, _, _, _ = await loop.run_in_executor(
                        None,
                        lambda: _raw_http(
                            port,
                            "POST",
                            "/api/settings",
                            headers={"Origin": "https://evil.example"},
                            body={"ui_lang": "en"},
                        ),
                    )
                    self.assertEqual(st_org_post, 403)

                    ws_evil_st, _, _ = await loop.run_in_executor(
                        None,
                        lambda: _ws_handshake(port, "/ws", extra_headers={"Origin": "https://evil.example"}),
                    )
                    self.assertEqual(ws_evil_st, 403)

                    # 4. Forged X-Unitable-Debug header is rejected when debug_mode=False
                    st_dbg, _, _, body_dbg = await loop.run_in_executor(
                        None,
                        lambda: _raw_http(
                            port,
                            "POST",
                            f"/api/groups/{grp['id']}/demo-event",
                            headers={"X-Unitable-Debug": "1"},
                            body={"scenario": "widgets_demo"},
                        ),
                    )
                    self.assertEqual(st_dbg, 403)
                    self.assertFalse(json.loads(body_dbg.decode("utf-8"))["ok"])
                finally:
                    srv.close()
                    await srv.wait_closed()
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_02_auth_token_full_lifecycle(self) -> None:
        async def _run() -> None:
            token = "unitable-secret-token-2026"
            with tempfile.TemporaryDirectory() as tmp:
                app = V5AppServer(data_dir=pathlib.Path(tmp) / "data", auto_scan_on_boot=False, auth_token=token)
                srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                port = srv.sockets[0].getsockname()[1]
                loop = asyncio.get_running_loop()
                try:
                    # 1. Static shell & JS/CSS stay 200 without token so login modal can render
                    for asset in ("/", "/styles.css", "/app.js", "/i18n.js", "/qr_local.js", "/v4_workbench.js"):
                        st_s, _, _, _ = await loop.run_in_executor(None, lambda p=asset: _raw_http(port, "GET", p))
                        self.assertEqual(st_s, 200, f"Static asset {asset} should be 200 under auth-token mode")

                    # 2. /api/* & /ws without token -> HTTP/1.1 401 Unauthorized + code=auth_required
                    st_no, sl_no, _, body_no = await loop.run_in_executor(None, lambda: _raw_http(port, "GET", "/api/bootstrap"))
                    self.assertEqual(st_no, 401)
                    self.assertIn("401 Unauthorized", sl_no)
                    obj_no = json.loads(body_no.decode("utf-8"))
                    self.assertEqual(obj_no.get("code"), "auth_required")

                    st_ws_no, sl_ws_no, body_ws_no = await loop.run_in_executor(None, lambda: _ws_handshake(port, "/ws"))
                    self.assertEqual(st_ws_no, 401)
                    self.assertIn("401 Unauthorized", sl_ws_no)
                    self.assertEqual(json.loads(body_ws_no.decode("utf-8")).get("code"), "auth_required")

                    # 3. Wrong token -> 401
                    st_bad, _, _, _ = await loop.run_in_executor(
                        None,
                        lambda: _raw_http(port, "GET", "/api/bootstrap", headers={"X-Unitable-Token": "wrong"}),
                    )
                    self.assertEqual(st_bad, 401)

                    # 4. Valid token via X-Unitable-Token / Bearer / ?token= -> 200, WS -> 101
                    for req_path, req_hdrs in (
                        ("/api/bootstrap", {"X-Unitable-Token": token}),
                        ("/api/bootstrap", {"Authorization": f"Bearer {token}"}),
                        (f"/api/bootstrap?token={token}", {}),
                    ):
                        st_ok, _, _, b_ok = await loop.run_in_executor(
                            None,
                            lambda p=req_path, h=req_hdrs: _raw_http(port, "GET", p, headers=h),
                        )
                        self.assertEqual(st_ok, 200, f"Valid auth failed for {req_path} / {req_hdrs}")
                        self.assertTrue(json.loads(b_ok.decode("utf-8")).get("ok"))

                    st_ws_ok, sl_ws_ok, _ = await loop.run_in_executor(
                        None,
                        lambda: _ws_handshake(port, f"/ws?token={token}"),
                    )
                    self.assertEqual(st_ws_ok, 101, f"WS with valid token failed: {sl_ws_ok}")
                finally:
                    srv.close()
                    await srv.wait_closed()
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_03_followup_engine_and_unitable_tool_security_guards(self) -> None:
        # 1. followup_engine blocks read/write members from registering readonly_cmd probes
        base_spec = {
            "title": "检查构建状态",
            "intervalSec": 60,
            "maxAttempts": 3,
            "expectedAction": "就绪后通知群主",
            "probe": {"kind": "readonly_cmd", "cmd": "ls"},
        }
        for perm in ("read", "write"):
            ok, err, _ = validate_followup_spec(base_spec, member_perm=perm)
            self.assertFalse(ok, f"member_perm={perm} must not register readonly_cmd")
            self.assertTrue(err)

        # Even exec members cannot inject shell metacharacters, newlines, or code-exec commands
        for bad_cmd in (
            "ls; id",
            "ls | cat /etc/passwd",
            "python3 -c 'import os; print(1)'",
            "sh -c 'ls'",
            "rm -rf /tmp/x",
            "ls\nid",
        ):
            bad_spec = {**base_spec, "probe": {"kind": "readonly_cmd", "cmd": bad_cmd}}
            ok_bad, _, _ = validate_followup_spec(bad_spec, member_perm="exec")
            self.assertFalse(ok_bad, f"Dangerous probe command should be rejected: {bad_cmd!r}")

        # Safe allowlisted read-only command passes for exec member
        ok_good, err_good, _ = validate_followup_spec(base_spec, member_perm="exec")
        self.assertTrue(ok_good, f"Safe readonly_cmd should pass for exec: {err_good}")

        # 2. unitable-tool blocks path traversal (`spec`, `read-asset`) and blind draft snooping (`extract-doc`)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            ws = tmp_path / "workspace"
            ws.mkdir()
            outside_secret = tmp_path / "outside_secret.md"
            outside_secret.write_text("TOP_SECRET_OUTSIDE_CONTENT", encoding="utf-8")

            blind_dir = ws / ".unitable" / "blind_drafts"
            blind_dir.mkdir(parents=True)
            (blind_dir / "peer_draft.md").write_text("BLIND_PEER_SECRET_DRAFT", encoding="utf-8")

            sync_workspace_toolkit(
                folder_path=str(ws),
                member_id="mem-ro-1",
                denied_subpaths=[".unitable/blind_drafts"],
            )
            member_cli = ws / ".unitable" / "toolkit" / "bin" / "unitable-tool-mem-ro-1"
            cli_bin = str(member_cli if member_cli.exists() else (ws / ".unitable" / "toolkit" / "bin" / "unitable-tool"))

            for args in (
                ["spec", "../../../outside_secret.md"],
                ["spec", str(outside_secret)],
                ["read-asset", "../../../outside_secret"],
                ["extract-doc", ".unitable/blind_drafts/peer_draft.md"],
            ):
                r = subprocess.run([sys.executable, cli_bin, *args], cwd=str(ws), capture_output=True, text=True)
                combined = r.stdout + "\n" + r.stderr
                self.assertNotEqual(r.returncode, 0, f"unitable-tool {args} must be rejected, got stdout={r.stdout!r}")
                self.assertNotIn("TOP_SECRET_OUTSIDE_CONTENT", combined)
                self.assertNotIn("BLIND_PEER_SECRET_DRAFT", combined)

    def test_04_attachment_sandbox_and_export_scan_boundaries(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                ws = tmp_path / "proj"
                ws.mkdir()
                (ws / "evil.html").write_text("<script>alert(1)</script>", encoding="utf-8")
                (ws / "evil.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', encoding="utf-8")

                app = V5AppServer(data_dir=tmp_path / "data", auto_scan_on_boot=False)
                grp = app.db.create_group({"name": "附件隔离组", "goal": "测试附件安全头", "folder_path": str(ws)})
                srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                port = srv.sockets[0].getsockname()[1]
                loop = asyncio.get_running_loop()
                try:
                    for fname in ("evil.html", "evil.svg"):
                        st, _, hdrs, _ = await loop.run_in_executor(
                            None,
                            lambda f=fname: _raw_http(port, "GET", f"/api/groups/{grp['id']}/raw-file?path={f}"),
                        )
                        self.assertEqual(st, 200)
                        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
                        self.assertIn("sandbox", hdrs.get("content-security-policy", "").lower())
                        self.assertIn("attachment", hdrs.get("content-disposition", "").lower())

                    # export-agents-md outside bound workspaces -> 403 and no file created
                    with tempfile.TemporaryDirectory() as other_tmp:
                        outside_target = pathlib.Path(other_tmp) / "unregistered_outside" / "AGENTS.md"
                        st_exp, res_exp = await app.route_api(
                            "POST",
                            "/api/preferences/export-agents-md",
                            {},
                            {"target_path": str(outside_target)},
                        )
                        self.assertEqual(st_exp, 403)
                        self.assertFalse(res_exp.get("ok"))
                        self.assertFalse(outside_target.exists())

                    # scan-external-rules on sensitive system directory -> 403
                    st_scan, res_scan = await app.route_api(
                        "GET",
                        "/api/preferences/scan-external-rules",
                        {"folder": "/etc"},
                        {},
                    )
                    self.assertEqual(st_scan, 403)
                    self.assertFalse(res_scan.get("ok"))
                finally:
                    srv.close()
                    await srv.wait_closed()
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_05_wechat_owner_only_and_base_url_whitelist(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_path / "data", auto_scan_on_boot=False)
                try:
                    # 1. Malicious api_base_url rejected (SSRF / token exfil protection)
                    with self.assertRaises(ValueError):
                        app.external_tools.update_wechat_config({"api_base_url": "https://evil.example/steal"})

                    # 2. Non-owner approved contact cannot run owner commands or approve actions
                    grp = app.db.create_group({"name": "私密项目组", "goal": "内部方案", "folder_path": str(tmp_path / "p")})
                    owner_m = app.db.add_member({"group_id": grp["id"], "sw_id": "codex", "model": "gpt-5.4", "name": "群主", "is_owner": True})
                    loop = asyncio.get_running_loop()
                    ap_fut: asyncio.Future[dict] = loop.create_future()
                    ap_obj = {
                        "id": "ap-wx-1",
                        "group_id": grp["id"],
                        "member_id": owner_m["id"],
                        "member_name": owner_m["name"],
                        "command": "rm -rf build",
                    }
                    app.orch._approval_futures["ap-wx-1"] = ap_fut
                    app.db.update_group(grp["id"], {"pending_approvals": [ap_obj], "pending_approval": ap_obj})

                    cfg = {
                        "routing_mode": "group",
                        "target_group_id": grp["id"],
                        "active_route_by_sender": {},
                    }
                    for cmd in ("/列表", "/切 私密项目组", "/管家"):
                        reply, _ = await app.external_tools._route_authorized_wechat_text(
                            sender_id="guest-user-1",
                            sender_label="外部联系人",
                            is_owner=False,
                            text=cmd,
                            cfg=cfg,
                            ctx_token="",
                        )
                        self.assertIn("本人", reply, f"Non-owner command {cmd} should be refused: {reply}")
                        self.assertNotIn("私密项目组", reply)

                    # Approval shortcut is NOT triggered when non-owner sends "允许"
                    app.external_tools.db.upsert_external_connector(
                        "wechat_openclaw",
                        kind="wechat_ilink",
                        name="微信（OpenClaw 官方通道）",
                        enabled=True,
                        status="connected",
                        replace_config={
                            "owner_user_id": "owner-wx-id",
                            "approved_contacts": [{"sender_id": "guest-user-1", "label": "外部访客"}],
                            "routing_mode": "group",
                            "target_group_id": grp["id"],
                            "receive_enabled": True,
                        },
                    )
                    sent_replies: list[str] = []

                    async def _fake_reply(**kw):
                        sent_replies.append(str(kw.get("text") or ""))
                        return True

                    app.external_tools._send_wechat_reply = _fake_reply  # type: ignore[method-assign]
                    await app.external_tools.handle_inbound_wechat_message(
                        {
                            "from_user_id": "guest-user-1",
                            "message_id": "wx-msg-guest-approve",
                            "item_list": [{"type": 1, "text_item": {"text": "允许"}}],
                        }
                    )
                    self.assertFalse(ap_fut.done(), "Non-owner WeChat contact must NOT resolve pending approval!")
                finally:
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_06_delete_group_preserves_folders_and_blocks_shared_external(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_path / "data", auto_scan_on_boot=False)
                try:
                    # 1. Default DELETE /api/groups/<id> preserves folder on disk (delete_folder=False)
                    f1 = tmp_path / "proj_default_keep"
                    f1.mkdir()
                    (f1 / "important.txt").write_text("keep me", encoding="utf-8")
                    g1 = app.db.create_group({"name": "默认保目录组", "goal": "测试", "folder_path": str(f1)})
                    st1, res1 = await app.route_api("DELETE", f"/api/groups/{g1['id']}", {}, {})
                    self.assertEqual(st1, 200)
                    self.assertTrue(res1["ok"])
                    self.assertTrue((f1 / "important.txt").exists(), "Default group deletion must keep workspace folder")

                    # 2. Shared folder between two groups is preserved even when delete_folder=True
                    f_shared = tmp_path / "shared_proj"
                    f_shared.mkdir()
                    (f_shared / "code.py").write_text("print('ok')\n", encoding="utf-8")
                    ga = app.db.create_group({"name": "共用组A", "goal": "A", "folder_path": str(f_shared)})
                    gb = app.db.create_group({"name": "共用组B", "goal": "B", "folder_path": str(f_shared)})
                    st2, res2 = await app.route_api("DELETE", f"/api/groups/{ga['id']}", {"delete_folder": "1"}, {})
                    self.assertEqual(st2, 200)
                    self.assertTrue(res2["ok"])
                    self.assertTrue((f_shared / "code.py").exists(), "Shared workspace folder must never be deleted")
                    self.assertIsNotNone(app.db.get_group(gb["id"]))

                    # 3. Protected external directory (e.g. repo root) is refused even with delete_folder=True
                    g_ext = app.db.create_group({"name": "外部仓库组", "goal": "只读分析", "folder_path": str(ROOT)})
                    res_ext = await app.orch.delete_group_completely(g_ext["id"], delete_folder=True)
                    self.assertTrue(res_ext["ok"])
                    self.assertTrue((ROOT / "server.py").exists(), "External/protected project directory must never be deleted")
                finally:
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_07_pure_api_member_retains_history_across_two_turns(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                ws = tmp_path / "api_ws"
                ws.mkdir()
                app = V5AppServer(data_dir=tmp_path / "data", auto_scan_on_boot=False)
                try:
                    app.db.upsert_software(
                        {
                            "id": "custom-openai",
                            "name": "OpenAI Compatible",
                            "kind": "openai_api",
                            "status": "connected",
                            "models": ["gpt-5.4"],
                            "enabled_models": ["gpt-5.4"],
                            "default_model": "gpt-5.4",
                            "extra": {"base_url": "http://127.0.0.1:1/v1", "api_key": "sk-test-local"},
                        }
                    )
                    grp = app.db.create_group(
                        {
                            "name": "纯接口连续记忆组",
                            "goal": "验证多轮历史保留",
                            "folder_path": str(ws),
                            "dispatch_mode": "manual",
                        }
                    )
                    member = app.db.add_member(
                        {
                            "group_id": grp["id"],
                            "sw_id": "custom-openai",
                            "model": "gpt-5.4",
                            "name": "群主",
                            "role_title": "群主",
                            "perm": "read",
                            "is_owner": True,
                            "state": "idle",
                        }
                    )

                    captured: list[dict] = []

                    async def _fake_api_turn(**kw):
                        captured.append(
                            {
                                "prompt_text": kw.get("prompt_text", ""),
                                "system_prompt": kw.get("system_prompt", ""),
                                "history_messages": list(kw.get("history_messages") or []),
                            }
                        )
                        idx = len(captured)
                        return {"text": f"第{idx}轮回复：记住暗号 ALPHA-77。", "tokens": 25}

                    app.registry.run_custom_software_turn = _fake_api_turn  # type: ignore[method-assign]

                    r1 = await app.orch.send_user_message(group_id=grp["id"], text="第一轮：请记住暗号 ALPHA-77")
                    self.assertTrue(r1["ok"])
                    for t in list(app.orch._member_tasks.values()):
                        if not t.done():
                            await t

                    # Pure API member stays stateless (`ext_session_id == ""`) so Turn 2 must replay history + rules
                    m_after_1 = app.db.get_member(member["id"])
                    self.assertEqual(m_after_1.get("ext_session_id", ""), "")

                    r2 = await app.orch.send_user_message(group_id=grp["id"], text="第二轮：刚才的暗号是什么？")
                    self.assertTrue(r2["ok"])
                    for t in list(app.orch._member_tasks.values()):
                        if not t.done():
                            await t

                    self.assertEqual(len(captured), 2)
                    turn2 = captured[1]
                    hist_joined = "\n".join(str(h.get("content") or "") for h in turn2["history_messages"])
                    self.assertTrue(turn2["history_messages"], "Turn 2 of pure API member must receive prior history_messages")
                    self.assertIn("ALPHA-77", hist_joined, "Turn 2 history must retain Turn 1 conversation context")
                    self.assertTrue(
                        bool(turn2["system_prompt"]) or "协作" in turn2["prompt_text"] or "Goal" in turn2["prompt_text"],
                        "Turn 2 must preserve system/group rules context",
                    )
                finally:
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_08_public_repo_zero_privacy_and_zero_internal_codenames(self) -> None:
        # Generic personal home-path guard (never embeds any real local username)
        priv_re = re.compile(
            r"(/Users/(?!demo\b|user\b|example\b|yourname\b|<)[A-Za-z0-9._-]+/"
            r"|file://"
            r"/Users/"
            r"|C:\\\\Users\\\\(?!demo\b|user\b|example\b|yourname\b|<)[A-Za-z0-9._-]+\\\\)",
            re.I,
        )
        cjk_re = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
        codename_re = re.compile(
            r"\b("
            + "|".join(
                [
                    "gpt-6\\.1-sol",
                    "gpt-6-astra",
                    "gpt-6-mini",
                    "gpt-6-sol",
                    "gpt-5\\.6-terra",
                    "claude-opus-5-5",
                    "claude-sonnet-5-5",
                    "gemini-4-carbon",
                    "gemini-4-neon",
                    "gemini-4-argon",
                    "gemini-4-hydrogen",
                    "gemini-3\\.8-flash",
                    "gemini-3\\.7-pro",
                ]
            )
            + r")\b"
        )
        legacy_brand_re = re.compile(r"\x73\x69\x6c\x69\x75|\u601d\u6d41", re.I)

        # Ensure excluded Chinese/internal/dev docs do not exist in the public English release
        for forbidden_rel in (
            "README_zh.md",
            "docs/QUICKSTART_zh.md",
            "docs/PROMPT-REFERENCE.md",
            "docs/VERSION_MANAGEMENT.md",
            "docs/v5.0",
            "docs/v4.0",
            "branch-c-v5.0",
            "versions",
            "start_dev.sh",
            ".dev_data",
        ):
            self.assertFalse((ROOT / forbidden_rel).exists(), f"Excluded path must not exist: {forbidden_rel}")

        ls_proc = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        public_files = [ROOT / rel for rel in ls_proc.stdout.splitlines() if rel.strip()]

        public_doc_roots = {
            "README.md",
            "AGENTS.md",
            "CONTRIBUTING.md",
            "SECURITY.md",
            "CHANGELOG.md",
            "NOTICE",
            "LICENSE",
            "pyproject.toml",
            ".gitignore",
        }
        priv_hits: list[str] = []
        codename_hits: list[str] = []
        doc_cjk_hits: list[str] = []
        legacy_brand_hits: list[str] = []
        self_path = pathlib.Path(__file__).resolve()

        for p in public_files:
            if not p.is_file() or p.resolve() == self_path:
                continue
            if p.suffix.lower() in (".pyc", ".png", ".jpg", ".jpeg", ".webp", ".mp4", ".db", ".sqlite", ".zip"):
                continue
            rel = p.relative_to(ROOT).as_posix()
            txt = p.read_text(encoding="utf-8", errors="replace")
            if rel != ".github/workflows/ci.yml" and priv_re.search(txt):
                priv_hits.append(rel)
            if (rel in public_doc_roots or rel.startswith(("docs/", ".github/"))) and cjk_re.search(txt):
                doc_cjk_hits.append(rel)
            if legacy_brand_re.search(txt):
                legacy_brand_hits.append(rel)
            # Enforce zero internal codenames across all shipped code & public docs (excluding test fixtures)
            if not rel.startswith("tests/"):
                found = sorted(set(codename_re.findall(txt)))
                if found:
                    codename_hits.append(f"{rel}: {found}")

        self.assertEqual(priv_hits, [], f"Found personal home path in public repo files: {priv_hits}")
        self.assertEqual(doc_cjk_hits, [], f"Found Chinese/CJK characters in public docs or root configs: {doc_cjk_hits}")
        self.assertEqual(codename_hits, [], f"Found unreleased internal model codenames in public files: {codename_hits}")
        self.assertEqual(legacy_brand_hits, [], f"Found legacy brand references in public repo files: {legacy_brand_hits}")


if __name__ == "__main__":
    unittest.main()
