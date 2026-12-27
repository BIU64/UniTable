"""Automated offline tests for External Web Tools & Shared Chrome Browser Bridge:
1. Daily Chrome `DevToolsActivePort` discovery, browser-level CDP (`Target.*` + flattened `sessionId`),
   and strict host/path tab matching (never mis-focusing unrelated tabs mentioning a URL in title/query);
2. External Web Tools category (`google_flow` & custom external web tools): per-group authorization,
   owner `external_web_tool_run` action -> editable confirmation card -> live `external_job_card`,
   background polling (`needs_user_action` pause -> resume -> `completed`), deliverable registration,
   automatic Group Owner wakeup, `ext_jobs` gateway tool, and custom web tool extensibility.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import pathlib
import socket
import struct
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer
from unitable.integrations.cdp_client import (
    BrowserTabSession,
    close_all_pooled_cdp_connections,
    discover_daily_chrome_devtools,
    probe_browser_cdp_connection,
)
from unitable.tool_gateway import PlatformScope, PlatformToolGateway
from unitable.toolkit import build_toolkit_index_markdown, validate_action_payload


def _ws_encode_server_text(text: str) -> bytes:
    data = text.encode("utf-8")
    length = len(data)
    out = bytearray([0x81])
    if length < 126:
        out.append(length)
    elif length < 65536:
        out.append(126)
        out.extend(struct.pack("!H", length))
    else:
        out.append(127)
        out.extend(struct.pack("!Q", length))
    out.extend(data)
    return bytes(out)


def _ws_recv_client_text(conn: socket.socket) -> str | None:
    hdr = conn.recv(2)
    if len(hdr) < 2:
        return None
    opcode = hdr[0] & 0x0F
    if opcode == 0x8:
        return None
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", conn.recv(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", conn.recv(8))[0]
    mask = conn.recv(4) if masked else b""
    payload = bytearray()
    while len(payload) < length:
        chunk = conn.recv(length - len(payload))
        if not chunk:
            break
        payload.extend(chunk)
    if masked:
        payload = bytearray(b ^ mask[i & 3] for i, b in enumerate(payload))
    return bytes(payload).decode("utf-8", errors="replace")


class _MockDailyBrowserCdpServer:
    """Simulates Chrome 144+ browser-level CDP (`Target.*` + flattened `sessionId`)."""

    def __init__(self):
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(8)
        self.port = self._srv.getsockname()[1]
        self.ws_path = "/devtools/browser/mock-daily-uuid-0001"
        self._stop = False
        self.created_targets: list[str] = []
        self.activated_targets: list[str] = []
        self._targets = [
            {
                "targetId": "tab-unrelated-search",
                "type": "page",
                "title": "How to use labs.google/fx/tools/flow",
                "url": "https://www.google.com/search?q=labs.google/fx/tools/flow",
            }
        ]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def write_devtools_active_port(self, user_data_dir: pathlib.Path) -> pathlib.Path:
        user_data_dir.mkdir(parents=True, exist_ok=True)
        pf = user_data_dir / "DevToolsActivePort"
        pf.write_text(f"{self.port}\n{self.ws_path}\n", encoding="utf-8")
        return pf

    def close(self) -> None:
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass

    def _accept_loop(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        conn.settimeout(5.0)
        try:
            raw = b""
            while b"\r\n\r\n" not in raw:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                raw += chunk
            head_txt = raw.split(b"\r\n\r\n", 1)[0].decode("latin-1", errors="replace")
            lines = head_txt.splitlines()
            headers: dict[str, str] = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if headers.get("upgrade", "").lower() == "websocket":
                sec_key = headers.get("sec-websocket-key", "")
                accept = base64.b64encode(
                    hashlib.sha1((sec_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                ).decode("ascii")
                conn.sendall(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                    ).encode("ascii")
                )
                self._ws_loop(conn)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _ws_loop(self, conn: socket.socket) -> None:
        while not self._stop:
            txt = _ws_recv_client_text(conn)
            if txt is None:
                break
            req = json.loads(txt)
            req_id = req.get("id")
            method = req.get("method", "")
            params = req.get("params") or {}
            res_val = self._dispatch_rpc(method, params)
            conn.sendall(_ws_encode_server_text(json.dumps({"id": req_id, "result": res_val}, ensure_ascii=False)))

    def _dispatch_rpc(self, method: str, params: dict) -> dict:
        if method == "Target.getTargets":
            return {"targetInfos": list(self._targets)}
        if method == "Target.createTarget":
            new_id = f"tab-created-{len(self._targets) + 1}"
            url = str(params.get("url") or "about:blank")
            self.created_targets.append(url)
            self._targets.append({"targetId": new_id, "type": "page", "title": "Google Flow", "url": url})
            return {"targetId": new_id}
        if method == "Target.attachToTarget":
            return {"sessionId": f"sess-{params.get('targetId', '1')}"}
        if method == "Target.activateTarget":
            self.activated_targets.append(str(params.get("targetId") or ""))
            return {}
        if method == "Target.detachFromTarget":
            return {}
        return {}


class TestExternalWebTools(unittest.TestCase):
    def tearDown(self) -> None:
        close_all_pooled_cdp_connections()

    def test_01_daily_chrome_strict_host_matching_and_tab_creation(self) -> None:
        mock = _MockDailyBrowserCdpServer()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                ud_dir = pathlib.Path(tmp) / "ChromeUserData"
                mock.write_devtools_active_port(ud_dir)
                dirs = [("Google Chrome", ud_dir)]

                disc = discover_daily_chrome_devtools(user_data_dirs=dirs)
                self.assertTrue(disc["found"])
                self.assertEqual(disc["port"], mock.port)

                probe = probe_browser_cdp_connection(host_mode="chrome_daily_cdp", user_data_dirs=dirs)
                self.assertTrue(probe["ok"])
                self.assertTrue(probe["connected"])
                self.assertEqual(probe["page_count"], 1)

                # Must NOT match the unrelated google.com/search tab that mentions labs.google/fx/tools/flow!
                with BrowserTabSession(
                    host_mode="chrome_daily_cdp",
                    target_url="https://labs.google/fx/tools/flow",
                    url_keywords=["labs.google/fx/tools/flow"],
                    create_if_missing=True,
                    activate=False,
                    user_data_dirs=dirs,
                ) as sess:
                    self.assertTrue(sess.created_new_tab)
                    self.assertNotEqual(sess.target_id, "tab-unrelated-search")
                    self.assertIn("https://labs.google/fx/tools/flow", mock.created_targets)
                    self.assertTrue(sess.activate_tab())
                    self.assertIn(sess.target_id, mock.activated_targets)
        finally:
            mock.close()

    def test_02_external_web_tool_lifecycle_confirm_monitor_resume_deliverables_and_owner_wakeup(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                data_dir = pathlib.Path(tmp) / "data"
                ws_dir = pathlib.Path(tmp) / "project_ws"
                ws_dir.mkdir(parents=True, exist_ok=True)

                app = V5AppServer(data_dir=data_dir, auto_scan_on_boot=False)
                try:
                    grp = app.db.create_group(
                        {
                            "name": "宣传片协作组",
                            "goal": "产出 5 秒海边日落开场视频",
                            "folder_path": str(ws_dir),
                            "is_default_folder": False,
                        }
                    )
                    owner = app.db.add_member(
                        {
                            "group_id": grp["id"],
                            "sw_id": "antigravity",
                            "name": "群主",
                            "model": "gemini-2.5-flash",
                            "perm": "write",
                            "is_owner": True,
                            "role_kind": "owner",
                            "role_title": "群主",
                        }
                    )

                    woken_messages: list[tuple[str, str, list[str]]] = []

                    async def _fake_send_user_msg(group_id: str, text: str, explicit_targets=None, **_kw):
                        woken_messages.append((group_id, text, list(explicit_targets or [])))
                        return {"ok": True}

                    app.orch.send_user_message = _fake_send_user_msg  # type: ignore[assignment]

                    poll_phase = {"step": 0}

                    def _fake_submit(**kwargs):
                        return {
                            "ok": True,
                            "tab_target_id": "tab-flow-99",
                            "tab_url": "https://labs.google/fx/tools/flow/project/1",
                            "progress_text": "已提交到 Google Flow，网页排队生成中…",
                        }

                    def _fake_poll(**kwargs):
                        poll_phase["step"] += 1
                        if poll_phase["step"] == 1:
                            return {
                                "state": "needs_user_action",
                                "reason": "Google Flow 页面出现人工验证，请先点「切到网页查看」完成后继续。",
                                "tab_target_id": "tab-flow-99",
                                "tab_url": "https://labs.google/fx/tools/flow/project/1",
                                "output_files": [],
                            }
                        out_mp4 = ws_dir / "outputs" / "flow" / "sunset-opening.mp4"
                        out_mp4.parent.mkdir(parents=True, exist_ok=True)
                        out_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42mockflowvideo")
                        return {
                            "state": "completed",
                            "progress_text": "Google Flow 已生成并下载 1 段高清视频",
                            "tab_target_id": "tab-flow-99",
                            "tab_url": "https://labs.google/fx/tools/flow/project/1",
                            "output_files": ["outputs/flow/sunset-opening.mp4"],
                        }

                    wt = app.external_tools.web_tools
                    wt._submit_fn = _fake_submit
                    wt._poll_fn = _fake_poll

                    # 1. Unauthorized group is blocked cleanly
                    eval_unauth = wt.evaluate_agent_web_tool_call(
                        group_id=grp["id"],
                        tool_id="google_flow",
                        actor_member_id=owner["id"],
                        actor_name=owner["name"],
                        title="生成开场 5 秒海边日落镜头",
                        prompt_text="Golden sunset ocean waves, cinematic 5s",
                    )
                    self.assertEqual(eval_unauth["mode"], "unauthorized")

                    # 2. Authorize group for `google_flow` -> appears in toolkit index & gateway
                    wt.set_group_web_tool_authorization("google_flow", grp["id"], True)
                    auth_ids = app.external_tools.get_authorized_external_tools_for_scope(grp["id"])
                    self.assertIn("google_flow", auth_ids)
                    idx_md = build_toolkit_index_markdown(authorized_external_tools=auth_ids)
                    self.assertIn("`google_flow`", idx_md)
                    ok_val, _ = validate_action_payload(
                        {
                            "type": "external_web_tool_run",
                            "toolId": "google_flow",
                            "title": "开场镜头",
                            "prompt": "Golden sunset waves",
                        },
                        actor_role="owner",
                    )
                    self.assertTrue(ok_val)

                    # 3. Default `require_confirm=True` returns editable `action_confirm_card`
                    eval_ok = wt.evaluate_agent_web_tool_call(
                        group_id=grp["id"],
                        tool_id="google_flow",
                        actor_member_id=owner["id"],
                        actor_name=owner["name"],
                        title="生成开场 5 秒海边日落镜头",
                        prompt_text="Golden sunset ocean waves, cinematic 5s",
                        reason="按分镜生成开场预览",
                    )
                    self.assertEqual(eval_ok["mode"], "needs_confirm")
                    confirm_card = eval_ok["card"]
                    self.assertEqual(confirm_card["card_kind"], "action_confirm_card")
                    self.assertEqual(confirm_card["connector_id"], "web_tool")

                    # 4. User confirms card -> creates job + live `external_job_card` in chat
                    exec_res = await wt.execute_confirmed_web_tool_call(
                        confirm_card,
                        values={"title": "开场 5 秒海边日落（定稿）"},
                        edited_body="Golden sunset ocean waves, slow dolly-in, 5s",
                        run_submit_inline=True,
                    )
                    self.assertTrue(exec_res["ok"])
                    job = exec_res["job"]
                    self.assertEqual(job["status"], "running")
                    self.assertEqual(job["tab_target_id"], "tab-flow-99")
                    chat_msg = app.db.get_message(job["msg_id"])
                    self.assertIsNotNone(chat_msg)
                    self.assertEqual(chat_msg["card"]["card_kind"], "external_job_card")
                    self.assertEqual(chat_msg["card"]["status"], "running")

                    # 5. Poll step 1 -> pauses cleanly on `needs_user_action` and marks `needs_me=True`
                    paused = await wt.poll_single_job(job["id"])
                    self.assertEqual(paused["status"], "needs_user_action")
                    self.assertTrue(paused["needs_user_action"])
                    msg_paused = app.db.get_message(job["msg_id"])
                    self.assertTrue(msg_paused["needs_me"])
                    self.assertEqual(msg_paused["card"]["status"], "needs_user_action")

                    # 6. User handles verification and clicks resume -> completes, registers deliverable & wakes owner!
                    resumed = await wt.resume_job(job["id"])
                    self.assertTrue(resumed["ok"])
                    done_job = resumed["job"]
                    self.assertEqual(done_job["status"], "completed")
                    self.assertIn("outputs/flow/sunset-opening.mp4", done_job["output_files"])
                    msg_done = app.db.get_message(job["msg_id"])
                    self.assertFalse(msg_done["needs_me"])
                    self.assertEqual(msg_done["card"]["status"], "completed")
                    self.assertIn("outputs/flow/sunset-opening.mp4", msg_done["card"]["output_files"])

                    # Deliverable registered automatically
                    fresh_grp = app.db.get_group(grp["id"])
                    dlv_paths = [d["rel_path"] for d in (fresh_grp.get("deliverables") or [])]
                    self.assertIn("outputs/flow/sunset-opening.mp4", dlv_paths)

                    # Group Owner woken up automatically with file path
                    self.assertEqual(len(woken_messages), 1)
                    self.assertEqual(woken_messages[0][0], grp["id"])
                    self.assertIn("sunset-opening.mp4", woken_messages[0][1])
                    self.assertEqual(woken_messages[0][2], ["群主"])

                    # 7. Gateway `ext_jobs` tool returns formatted job summary
                    gw = PlatformToolGateway(app.db, data_dir, app.external_tools)
                    scope = PlatformScope(
                        scope_kind="group_isolated",
                        scope_id=grp["id"],
                        group_id=grp["id"],
                        actor_role="owner",
                        actor_name="群主",
                        workspace_root=str(ws_dir),
                        authorized_external_tools=("google_flow",),
                    )
                    tool_names = [t["name"] for t in gw.list_tools_for_scope(scope)]
                    self.assertIn("ext_jobs", tool_names)
                    gw_res = gw.call_tool(scope, "ext_jobs", {})
                    self.assertTrue(gw_res["ok"])
                    self.assertIn("sunset-opening.mp4", gw_res["text"])

                    # 8. Adding a custom external web tool works cleanly with zero core code changes
                    custom_t = wt.add_custom_web_tool(
                        {
                            "name": "即梦网页创作",
                            "target_url": "https://jimeng.jianying.com/",
                            "description_zh": "中文短视频与配图生成",
                        }
                    )
                    self.assertTrue(custom_t["enabled"])
                    self.assertEqual(custom_t["target_url"], "https://jimeng.jianying.com/")
                finally:
                    app.external_tools.stop_background_polling()
                    app.registry.close_all()
                    app.db.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
