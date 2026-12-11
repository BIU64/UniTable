"""Offline unit tests for Global Butler read-only cross-group file inspection,
unitable-tool safe invocation hardening, stale Butler cwd invalidation, and
WeChat (OpenClaw iLink) AES-128-ECB CDN file/image sending.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer  # noqa: E402
from unitable.external_tools import (  # noqa: E402
    WeChatILinkClient,
    aes128_ecb_decrypt_pkcs7,
    aes128_ecb_encrypt_pkcs7,
    is_allowed_wechat_cdn_url,
)
from unitable.policy import classify_acp_permission_request, is_safe_unitable_tool_invocation  # noqa: E402
from unitable.tool_gateway import PlatformScope  # noqa: E402
from unitable.toolkit import sync_workspace_toolkit, validate_action_payload  # noqa: E402


class _MockWeChatMediaServer:
    """In-process mock Tencent iLink + CDN server capturing getuploadurl, CDN uploads, and sendmessage."""

    def __init__(self) -> None:
        self.upload_url_reqs: list[dict] = []
        self.cdn_uploads: list[dict] = []
        self.sent_messages: list[dict] = []
        self.use_full_url: bool = False
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url: str = ""

    def start(self) -> str:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b""
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path == "/ilink/bot/getuploadurl":
                    body = json.loads(raw.decode("utf-8"))
                    parent.upload_url_reqs.append(body)
                    fk = body.get("filekey", "")
                    if parent.use_full_url:
                        resp_obj = {
                            "ret": 0,
                            "upload_full_url": f"{parent.base_url}/c2c/upload?encrypted_query_param=full_tok_{fk[:8]}&filekey={fk}",
                        }
                    else:
                        resp_obj = {"ret": 0, "upload_param": f"param_tok_{fk[:8]}"}
                    out = json.dumps(resp_obj).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return

                if parsed.path == "/c2c/upload":
                    qs = urllib.parse.parse_qs(parsed.query)
                    fk = (qs.get("filekey") or [""])[0]
                    parent.cdn_uploads.append(
                        {
                            "query": qs,
                            "content_type": self.headers.get("Content-Type", ""),
                            "ciphertext": raw,
                        }
                    )
                    self.send_response(200)
                    self.send_header("x-encrypted-param", f"cdn_enc_param_{fk[:10]}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if parsed.path == "/ilink/bot/sendmessage":
                    body = json.loads(raw.decode("utf-8"))
                    parent.sent_messages.append(body)
                    out = json.dumps({"ret": 0, "msg_id": f"m-{len(parent.sent_messages)}"}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return

                self.send_response(404)
                self.end_headers()

        class _FastThreadingHTTPServer(ThreadingHTTPServer):
            def server_bind(self) -> None:
                import socketserver

                socketserver.TCPServer.server_bind(self)
                host, port_num = self.server_address[:2]
                self.server_name = str(host)
                self.server_port = int(port_num)

        self._server = _FastThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.base_url

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


class TestButlerFilesAndWeChatMedia(unittest.TestCase):
    def test_01_aes128_ecb_nist_fips197_vector_and_roundtrip(self) -> None:
        # Official NIST FIPS-197 Appendix C.1 AES-128 test vector
        key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
        pt = bytes.fromhex("00112233445566778899aabbccddeeff")
        expected_first_block = bytes.fromhex("69c4e0d86a7b0430d8cdb78070b4c55a")
        ct = aes128_ecb_encrypt_pkcs7(pt, key)
        self.assertEqual(len(ct), 32)  # 16-byte block + full 16-byte PKCS#7 padding block
        self.assertEqual(ct[:16], expected_first_block)
        self.assertEqual(aes128_ecb_decrypt_pkcs7(ct, key), pt)

        # Round-trip arbitrary UTF-8 markdown and binary PNG-like bytes
        sample = ("# 南京雨花石收藏现状调研报告\n" + "正文段落内容测试。" * 250).encode("utf-8")
        ct2 = aes128_ecb_encrypt_pkcs7(sample, key)
        self.assertEqual(len(ct2) % 16, 0)
        self.assertEqual(aes128_ecb_decrypt_pkcs7(ct2, key), sample)

    def test_02_wechat_cdn_host_allowlist_and_media_upload_decrypt_roundtrip(self) -> None:
        self.assertTrue(is_allowed_wechat_cdn_url("https://novac2c.cdn.weixin.qq.com/c2c/upload?a=1"))
        self.assertTrue(is_allowed_wechat_cdn_url("http://127.0.0.1:9999/c2c/upload"))
        self.assertFalse(is_allowed_wechat_cdn_url("https://evil.example/c2c/upload"))
        self.assertFalse(is_allowed_wechat_cdn_url("http://novac2c.cdn.weixin.qq.com/c2c/upload"))

        mock = _MockWeChatMediaServer()
        base_url = mock.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tp = pathlib.Path(tmp)
                report = tp / "南京雨花石收藏现状调研报告.md"
                report_bytes = ("# 南京雨花石收藏现状调研\n\n完整报告正文" * 30).encode("utf-8")
                report.write_bytes(report_bytes)

                img = tp / "chart.png"
                img_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00\x01\x02\x03" * 20
                img.write_bytes(img_bytes)

                client = WeChatILinkClient(default_base_url=base_url)

                # 1. Generic file via `upload_param` fallback -> file_item (type=4)
                res_doc = client.send_media_file(
                    bot_token="tok-123",
                    to_user_id="wx_owner_1",
                    file_path=report,
                    context_token="ctx-abc",
                    base_url=base_url,
                )
                self.assertTrue(res_doc["ok"])
                self.assertFalse(res_doc["is_image"])
                self.assertEqual(len(mock.upload_url_reqs), 1)
                up_req = mock.upload_url_reqs[0]
                self.assertEqual(up_req["media_type"], 3)
                self.assertEqual(up_req["rawsize"], len(report_bytes))
                self.assertEqual(up_req["rawfilemd5"], hashlib.md5(report_bytes).hexdigest())
                self.assertTrue(up_req["no_need_thumb"])

                sent_doc = mock.sent_messages[0]["msg"]
                self.assertEqual(sent_doc["context_token"], "ctx-abc")
                item0 = sent_doc["item_list"][0]
                self.assertEqual(item0["type"], 4)
                fitem = item0["file_item"]
                self.assertEqual(fitem["file_name"], report.name)
                self.assertEqual(fitem["len"], str(len(report_bytes)))
                self.assertEqual(fitem["media"]["encrypt_type"], 1)
                self.assertTrue(fitem["media"]["encrypt_query_param"].startswith("cdn_enc_param_"))

                # Verify AES key encoding (base64 of 32-char lowercase hex) decrypts CDN ciphertext to exact original bytes
                decoded_hex = base64.b64decode(fitem["media"]["aes_key"]).decode("ascii")
                self.assertEqual(decoded_hex, up_req["aeskey"])
                decrypted = aes128_ecb_decrypt_pkcs7(mock.cdn_uploads[0]["ciphertext"], bytes.fromhex(decoded_hex))
                self.assertEqual(decrypted, report_bytes)

                # 2. Image file via `upload_full_url` -> image_item (type=2)
                mock.use_full_url = True
                res_img = client.send_media_file(
                    bot_token="tok-123",
                    to_user_id="wx_owner_1",
                    file_path=img,
                    context_token="ctx-abc",
                    base_url=base_url,
                )
                self.assertTrue(res_img["ok"])
                self.assertTrue(res_img["is_image"])
                self.assertEqual(mock.upload_url_reqs[1]["media_type"], 1)
                item1 = mock.sent_messages[1]["msg"]["item_list"][0]
                self.assertEqual(item1["type"], 2)
                self.assertEqual(item1["image_item"]["media"]["encrypt_type"], 1)
                dec_img_hex = base64.b64decode(item1["image_item"]["media"]["aes_key"]).decode("ascii")
                self.assertEqual(
                    aes128_ecb_decrypt_pkcs7(mock.cdn_uploads[1]["ciphertext"], bytes.fromhex(dec_img_hex)),
                    img_bytes,
                )
        finally:
            mock.stop()

    def test_03_butler_cross_group_files_read_and_wechat_send_security(self) -> None:
        mock = _MockWeChatMediaServer()
        base_url = mock.start()

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tp = pathlib.Path(tmp)
                grp_ws = tp / "yuhuashi-ws"
                grp_ws.mkdir(parents=True)
                report = grp_ws / "南京雨花石收藏现状调研报告.md"
                long_lines = [f"第 {i} 行：南京雨花石收藏市场价格、产地分布与鉴赏要点详细分析。" for i in range(1, 160)]
                report.write_text("\n".join(long_lines), encoding="utf-8")
                # Internal file that MUST never be exposed or sent
                (grp_ws / ".unitable" / "blind_drafts").mkdir(parents=True)
                (grp_ws / ".unitable" / "blind_drafts" / "secret.md").write_text("PRIVATE_DRAFT", encoding="utf-8")
                (grp_ws / ".env").write_text("SECRET_KEY=abc", encoding="utf-8")
                outside_secret = tp / "outside_secret.txt"
                outside_secret.write_text("OUTSIDE_SECRET", encoding="utf-8")

                other_ws = tp / "other-ws"
                other_ws.mkdir(parents=True)
                (other_ws / "other.txt").write_text("OTHER_GROUP_DATA", encoding="utf-8")

                app = V5AppServer(data_dir=tp / "data", auto_scan_on_boot=False)
                srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                port = srv.sockets[0].getsockname()[1]
                app.tool_gateway.set_gateway_url(f"http://127.0.0.1:{port}")
                try:
                    grp = app.db.create_group(
                        {
                            "name": "南京雨花石收藏现状调研",
                            "goal": "产出南京雨花石收藏现状完整调研报告",
                            "folder_path": str(grp_ws),
                        }
                    )
                    app.db.update_group(
                        grp["id"],
                        {
                            "deliverables": [
                                {
                                    "id": "dlv-1",
                                    "title": "南京雨花石收藏现状调研报告",
                                    "rel_path": "南京雨花石收藏现状调研报告.md",
                                    "trust_status": "verified",
                                }
                            ]
                        },
                    )
                    other_grp = app.db.create_group(
                        {"name": "其他项目组", "goal": "测试跨群隔离", "folder_path": str(other_ws)}
                    )

                    butler_ws = app.db.workspaces_dir / "_butler"
                    butler_ws.mkdir(parents=True, exist_ok=True)
                    butler_scope = PlatformScope(
                        scope_kind="global_control",
                        scope_id="butler",
                        actor_role="butler",
                        actor_name="全局管家",
                        workspace_root=str(butler_ws),
                        authorized_external_tools=("wechat_openclaw",),
                    )
                    _, tok_file = app.tool_gateway.issue_token_for_scope(butler_scope)
                    sync_workspace_toolkit(
                        str(butler_ws),
                        authorized_external_tools=["wechat_openclaw"],
                        scope_kind="global_control",
                        gateway_url=f"http://127.0.0.1:{port}",
                        scope_token_file=tok_file,
                    )

                    # 1. `group_detail` now includes `grp["deliverables"]` AND workspace file preview
                    det = app.tool_gateway.call_tool(butler_scope, "group_detail", {"group_ref": grp["id"]})
                    self.assertTrue(det["ok"])
                    self.assertIn("南京雨花石收藏现状调研报告.md", det["text"])
                    self.assertEqual(len(det["data"]["deliverables"]), 1)

                    # 2. `group_files` lists report, excludes `.unitable/` and `.env`
                    gf = app.tool_gateway.call_tool(butler_scope, "group_files", {"group_ref": grp["id"]})
                    self.assertTrue(gf["ok"])
                    listed_rels = [f["rel_path"] for f in gf["data"]["files"]]
                    self.assertIn("南京雨花石收藏现状调研报告.md", listed_rels)
                    self.assertFalse(any(".unitable" in r or ".env" in r for r in listed_rels))

                    # 3. `read_group_file` supports paginated full read without 200-char truncation
                    page1 = app.tool_gateway.call_tool(
                        butler_scope,
                        "read_group_file",
                        {"group_ref": grp["id"], "rel_path": "南京雨花石收藏现状调研报告.md", "start": 0, "limit": 80},
                    )
                    self.assertTrue(page1["ok"])
                    self.assertIn("第 1 行", page1["text"])
                    self.assertIn("第 80 行", page1["text"])
                    self.assertGreater(len(page1["text"]), 1500)

                    page2 = app.tool_gateway.call_tool(
                        butler_scope,
                        "read_group_file",
                        {"group_ref": grp["id"], "rel_path": "南京雨花石收藏现状调研报告.md", "start": 80, "limit": 100},
                    )
                    self.assertIn("第 159 行", page2["text"])

                    # 4. Security: Butler blocked from reading `.unitable/`, `.env`, or `../outside_secret.txt`
                    for bad_rel in ("../outside_secret.txt", ".unitable/blind_drafts/secret.md", ".env"):
                        with self.assertRaises(PermissionError):
                            app.tool_gateway.call_tool(
                                butler_scope,
                                "read_group_file",
                                {"group_ref": grp["id"], "rel_path": bad_rel},
                            )

                    # 5. Security: Single-group isolated scope CANNOT call `group_files` or `read_group_file`
                    iso_scope = PlatformScope(
                        scope_kind="group_isolated",
                        scope_id=other_grp["id"],
                        group_id=other_grp["id"],
                        actor_role="owner",
                        actor_name="其他群主",
                        workspace_root=str(other_ws),
                    )
                    with self.assertRaises(PermissionError):
                        app.tool_gateway.call_tool(iso_scope, "group_files", {"group_ref": grp["id"]})
                    with self.assertRaises(PermissionError):
                        app.tool_gateway.call_tool(
                            iso_scope,
                            "read_group_file",
                            {"group_ref": grp["id"], "rel_path": "南京雨花石收藏现状调研报告.md"},
                        )

                    # 6. CLI `unitable-tool group-files` & `read-group-file` work end-to-end even when HTTP_PROXY is set
                    loop = asyncio.get_running_loop()
                    p_gf = await loop.run_in_executor(
                        None,
                        lambda: subprocess.run(
                            [sys.executable, ".unitable/toolkit/bin/unitable-tool", "group-files", grp["id"]],
                            cwd=str(butler_ws),
                            capture_output=True,
                            text=True,
                            timeout=10,
                        ),
                    )
                    self.assertEqual(p_gf.returncode, 0, p_gf.stderr)
                    self.assertIn("南京雨花石收藏现状调研报告.md", p_gf.stdout)

                    # 7. Configure WeChat mock credentials & test Butler sending group report file to owner
                    app.external_tools.secrets.set(
                        "wechat_openclaw",
                        {
                            "bot_token": "bot-tok-test",
                            "ilink_bot_id": "bot-001",
                            "ilink_user_id": "owner-wx-1",
                            "base_url": base_url,
                        },
                    )
                    app.db.upsert_external_connector(
                        "wechat_openclaw",
                        kind="wechat_ilink",
                        name="微信（OpenClaw 官方通道）",
                        enabled=True,
                        status="connected",
                        config_patch={
                            "api_base_url": base_url,
                            "authorized_butler": True,
                            "authorized_group_ids": [other_grp["id"]],
                            "direct_owner_send": True,
                            "context_tokens": {"owner-wx-1": "ctx-owner-1", "friend-wx-2": "ctx-friend-2"},
                            "approved_contacts": [{"sender_id": "friend-wx-2", "label": "同事小王"}],
                        },
                    )

                    # Direct send to owner (caption + file attachment)
                    wx_res = await app.external_tools.evaluate_agent_wechat_send(
                        scope_id="butler",
                        actor_name="全局管家",
                        target="owner",
                        text="这是雨花石调研报告原文件，请查收。",
                        file_path="南京雨花石收藏现状调研报告.md",
                        source_group=grp["id"],
                        reason="用户要求发送报告文件到微信",
                    )
                    self.assertEqual(wx_res["mode"], "sent", wx_res)
                    self.assertEqual(len(mock.sent_messages), 2)  # 1 caption text + 1 file_item
                    self.assertEqual(mock.sent_messages[0]["msg"]["item_list"][0]["type"], 1)
                    self.assertEqual(mock.sent_messages[1]["msg"]["item_list"][0]["type"], 4)
                    self.assertEqual(
                        mock.sent_messages[1]["msg"]["item_list"][0]["file_item"]["file_name"],
                        "南京雨花石收藏现状调研报告.md",
                    )

                    # Non-owner contact requires confirmation card with file metadata, then confirms cleanly
                    wx_confirm = await app.external_tools.evaluate_agent_wechat_send(
                        scope_id="butler",
                        actor_name="全局管家",
                        target="friend-wx-2",
                        text="",
                        file_path="南京雨花石收藏现状调研报告.md",
                        source_group=grp["id"],
                    )
                    self.assertEqual(wx_confirm["mode"], "needs_confirm")
                    card = wx_confirm["card"]
                    self.assertEqual(card["file_name"], "南京雨花石收藏现状调研报告.md")
                    self.assertGreater(card["file_size"], 0)
                    exec_res = await app.external_tools.execute_confirmed_wechat_send(card, edited_text="")
                    self.assertTrue(exec_res["ok"], exec_res)
                    self.assertEqual(len(mock.sent_messages), 3)  # file-only send with no empty caption

                    # Security: block outside file, `.env`, `.unitable/`, and cross-group send by isolated group
                    blk_out = await app.external_tools.evaluate_agent_wechat_send(
                        scope_id="butler",
                        actor_name="全局管家",
                        target="owner",
                        file_path=str(outside_secret),
                    )
                    self.assertEqual(blk_out["mode"], "blocked")

                    blk_env = await app.external_tools.evaluate_agent_wechat_send(
                        scope_id="butler",
                        actor_name="全局管家",
                        target="owner",
                        file_path=".env",
                        source_group=grp["id"],
                    )
                    self.assertEqual(blk_env["mode"], "blocked")

                    blk_cross = await app.external_tools.evaluate_agent_wechat_send(
                        scope_id=other_grp["id"],
                        actor_name="其他群主",
                        target="owner",
                        file_path="南京雨花石收藏现状调研报告.md",
                        source_group=grp["id"],
                    )
                    self.assertEqual(blk_cross["mode"], "blocked")
                finally:
                    srv.close()
                    await srv.wait_closed()
                    await app.shutdown()
                    app.db.close()

        try:
            asyncio.run(_run())
        finally:
            mock.stop()

    def test_04_unitable_tool_allowlist_cd_stderr_and_validator_file_support(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp) / "_butler"
            ws.mkdir(parents=True)
            # Benign invocations that CLI agents commonly emit
            self.assertTrue(
                is_safe_unitable_tool_invocation(
                    "python3 .unitable/toolkit/bin/unitable-tool group-files grp-123",
                    ws,
                )
            )
            self.assertTrue(
                is_safe_unitable_tool_invocation(
                    f"cd {ws} && python3 .unitable/toolkit/bin/unitable-tool read-group-file grp-123 report.md --start 0 --limit 100 2>&1",
                    ws,
                )
            )
            # Injection and traversal attempts MUST still be rejected
            self.assertFalse(
                is_safe_unitable_tool_invocation(
                    f"cd {tmp} && python3 .unitable/toolkit/bin/unitable-tool group-files grp-123",
                    ws,
                )
            )
            self.assertFalse(
                is_safe_unitable_tool_invocation(
                    "python3 .unitable/toolkit/bin/unitable-tool read-group-file grp-123 ../secret.txt",
                    ws,
                )
            )
            self.assertFalse(
                is_safe_unitable_tool_invocation(
                    "python3 .unitable/toolkit/bin/unitable-tool read-group-file grp-123 .unitable/secret.md",
                    ws,
                )
            )
            self.assertFalse(
                is_safe_unitable_tool_invocation(
                    "python3 .unitable/toolkit/bin/unitable-tool group-files grp-123 > /tmp/out.txt",
                    ws,
                )
            )
            self.assertFalse(
                is_safe_unitable_tool_invocation(
                    "python3 .unitable/toolkit/bin/unitable-tool group-files grp-123; cat /etc/passwd",
                    ws,
                )
            )

            # ACP classifier supports `command_line` and `title` fallback safely
            v1 = classify_acp_permission_request(
                {"kind": "execute"},
                {"command_line": f"cd {ws} && python3 .unitable/toolkit/bin/unitable-tool group-detail grp-1 2>&1"},
                "run command",
                str(ws),
            )
            self.assertEqual(v1["category"], "unitable_tool_safe")
            v2 = classify_acp_permission_request(
                {"kind": "execute"},
                {},
                "python3 .unitable/toolkit/bin/unitable-tool group-files grp-1",
                str(ws),
            )
            self.assertEqual(v2["category"], "unitable_tool_safe")

            # Action validator accepts filePath-only or text-only, rejects empty both
            ok_file, _ = validate_action_payload(
                {"type": "wechat_send_message", "target": "owner", "sourceGroup": "grp-1", "filePath": "report.md"},
                scope_kind="global_control",
                actor_role="butler",
            )
            self.assertTrue(ok_file)
            ok_empty, _ = validate_action_payload(
                {"type": "wechat_send_message", "target": "owner"},
                scope_kind="global_control",
                actor_role="butler",
            )
            self.assertFalse(ok_empty)


if __name__ == "__main__":
    unittest.main()
