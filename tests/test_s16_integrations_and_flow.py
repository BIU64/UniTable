"""Comprehensive automated tests for `S16-v0.2` & `R13-v1.1`:
1. Standalone `unitable.integrations` module + backward-compatible `unitable.connectors` shim;
2. `WorkBuddy`, `豆包工作`, and `Google Flow` discovery, mode switching & Volcengine/Hunyuan presets;
3. `DesktopChatboxCdpRunner` against a live local mock CDP HTTP + WebSocket server;
4. `PtyInteractiveRunner` against a real OS pseudo-terminal (`pty`) interactive script;
5. `WebToolBrowserRunner` (`Google Flow` via Antigravity delegation & local Chrome CDP + login-wall pause + `.mp4`/`.png` artifact retrieval);
6. Workspace video/media metadata & HTTP `Range` (`206 Partial Content`) raw file serving;
7. Strict zero-coined-words & banned-phrases audit across codebase and `R13-v1.1` / `S16-v0.2` docs.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import pathlib
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUTER_ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer
import unitable.connectors as legacy_connectors
from unitable.db import UniTableDB
from unitable.integrations import (
    COMPATIBLE_API_PRESETS,
    WEB_TOOL_PRESETS,
    DesktopChatboxCdpRunner,
    PtyInteractiveRunner,
    SoftwareRegistry,
    WebToolBrowserRunner,
    collect_new_artifacts,
    snapshot_workspace_files,
)
from unitable.policy import (
    MANAGED_RUNNER_KINDS,
    can_join_isolated_readonly,
    classify_software_connection_kind,
)
from unitable.workspace import WorkspaceManager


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


class _MockCdpServer:
    """Minimal local HTTP + RFC 6455 WebSocket mock server simulating Electron / Chrome CDP."""

    def __init__(self, *, mode: str = "desktop_chat", download_file_bytes: bytes = b""):
        self.mode = mode
        self.download_file_bytes = download_file_bytes
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(8)
        self.port = self._srv.getsockname()[1]
        self._stop = False
        self.submitted_prompts: list[str] = []
        self.download_dir: str = ""
        self._poll_step = 0
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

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
            req_line = lines[0] if lines else ""
            headers: dict[str, str] = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if "GET /json/version" in req_line:
                body = json.dumps({"Browser": "Electron/Mock"}).encode("utf-8")
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + body
                )
                return

            if "GET /json/list" in req_line:
                page_url = (
                    "https://accounts.google.com/signin"
                    if self.mode == "web_login_required"
                    else ("https://labs.google/fx/tools/flow" if self.mode.startswith("web_") else "https://www.doubao.com/chat/")
                )
                targets = [
                    {
                        "id": "page-1",
                        "type": "page",
                        "title": "Mock Target",
                        "url": page_url,
                        "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/page/page-1",
                    }
                ]
                body = json.dumps(targets).encode("utf-8")
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + body
                )
                return

            if headers.get("upgrade", "").lower() == "websocket":
                sec_key = headers.get("sec-websocket-key", "")
                accept = base64.b64encode(
                    hashlib.sha1((sec_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                ).decode("ascii")
                resp = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                )
                conn.sendall(resp.encode("ascii"))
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
            reply = json.dumps({"id": req_id, "result": res_val}, ensure_ascii=False)
            conn.sendall(_ws_encode_server_text(reply))

    def _dispatch_rpc(self, method: str, params: dict) -> dict:
        if method in ("Browser.setDownloadBehavior", "Page.setDownloadBehavior"):
            self.download_dir = str(params.get("downloadPath") or "")
            return {}
        if method == "Input.insertText":
            self.submitted_prompts.append(str(params.get("text") or ""))
            return {}
        if method != "Runtime.evaluate":
            return {}

        expr = str(params.get("expression") or "")
        if self.mode == "desktop_chat":
            if "const msgSelectors" in expr:
                if not self.submitted_prompts:
                    return {"result": {"value": {"count": 1, "lastText": "历史欢迎语", "generating": False, "needsLogin": False}}}
                self._poll_step += 1
                if self._poll_step == 1:
                    return {"result": {"value": {"count": 2, "lastText": "豆包桌面端正在整理：", "generating": True, "needsLogin": False}}}
                return {
                    "result": {
                        "value": {
                            "count": 2,
                            "lastText": "豆包桌面端正在整理：已完成周报汇总。",
                            "generating": False,
                            "needsLogin": False,
                        }
                    }
                }
            if "kind: 'textarea'" in expr:
                return {"result": {"value": {"ok": True, "kind": "textarea"}}}
            if "submitted: true" in expr:
                self.submitted_prompts.append(expr)
                if self.download_dir and self.download_file_bytes:
                    out_f = pathlib.Path(self.download_dir) / "doubao-export.pdf"
                    out_f.parent.mkdir(parents=True, exist_ok=True)
                    out_f.write_bytes(self.download_file_bytes)
                return {"result": {"value": {"submitted": True, "via": "button"}}}

        if self.mode == "web_login_required":
            if "location.href" in expr and "onAuthHost" not in expr:
                return {"result": {"value": "https://labs.google/fx/tools/flow"}}
            if "onAuthHost" in expr:
                return {
                    "result": {
                        "value": {
                            "blocked": True,
                            "reason": "目标网页尚未登录账号，请在打开的浏览器窗口中完成登录后再发送任务。",
                        }
                    }
                }

        if self.mode == "web_flow_generate":
            if "location.href" in expr and "onAuthHost" not in expr:
                return {"result": {"value": "https://labs.google/fx/tools/flow"}}
            if "onAuthHost" in expr:
                return {"result": {"value": {"blocked": False, "hasInput": True}}}
            if "via: 'button'" in expr:
                self.submitted_prompts.append(expr)
                return {"result": {"value": {"ok": True, "via": "button"}}}
            if "unitableDownloaded" in expr:
                self._poll_step += 1
                if self._poll_step == 1 and self.download_dir:
                    out_vid = pathlib.Path(self.download_dir) / "flow-scene-01.mp4"
                    out_vid.parent.mkdir(parents=True, exist_ok=True)
                    out_vid.write_bytes(self.download_file_bytes or b"\x00\x00\x00\x18ftypmp42mockvideo")
                    return {"result": {"value": {"busy": True, "clickedDownload": True, "summary": "正在导出视频"}}}
                return {"result": {"value": {"busy": False, "clickedDownload": False, "summary": "Google Flow 已生成 1 段视频"}}}

        return {"result": {"value": {}}}


class TestS16IntegrationsAndFlow(unittest.TestCase):
    def test_01_standalone_integrations_package_and_legacy_shim(self) -> None:
        self.assertIs(legacy_connectors.SoftwareRegistry, SoftwareRegistry)
        self.assertIs(legacy_connectors.DesktopChatboxCdpRunner, DesktopChatboxCdpRunner)
        self.assertIs(legacy_connectors.WebToolBrowserRunner, WebToolBrowserRunner)
        self.assertIs(legacy_connectors.PtyInteractiveRunner, PtyInteractiveRunner)

        preset_ids = {p["preset_id"] for p in COMPATIBLE_API_PRESETS}
        self.assertIn("volcengine", preset_ids)
        self.assertIn("hunyuan", preset_ids)
        web_ids = {w["id"] for w in WEB_TOOL_PRESETS}
        self.assertIn("google-flow", web_ids)

        for k in ("desktop_cdp", "pty_cli", "web_browser"):
            self.assertIn(k, MANAGED_RUNNER_KINDS)

        # Permission honesty checks
        self.assertEqual(classify_software_connection_kind({"kind": "desktop_cdp"}), "desktop_chatbox")
        self.assertEqual(classify_software_connection_kind({"kind": "pty_cli"}), "desktop_chatbox")
        self.assertEqual(classify_software_connection_kind({"kind": "web_browser"}), "web_browser")
        ok_ro, reason_ro = can_join_isolated_readonly({"name": "豆包工作", "kind": "desktop_cdp"})
        self.assertFalse(ok_ro)
        self.assertIn("原软件自身控制", reason_ro)

    def test_02_registry_discovers_workbuddy_doubao_and_google_flow(self) -> None:
        from unitable.external_tools import ExternalToolsManager

        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                reg = SoftwareRegistry(db)
                softwares = reg.scan_local_softwares()
                by_id = {s["id"]: s for s in softwares}
                self.assertIn("workbuddy", by_id)
                self.assertIn("doubao-work", by_id)
                self.assertNotIn("google-flow", by_id)
                # Google Flow now lives in External Software Tools (`web_tool`)
                ext = ExternalToolsManager(db)
                flow = ext.web_tools.get_web_tool("google_flow")
                self.assertIsNotNone(flow)
                self.assertEqual(flow["target_url"], "https://labs.google/fx/tools/flow")
            finally:
                db.close()

    def test_03_desktop_chatbox_cdp_runner_background_streaming_and_artifacts(self) -> None:
        mock_srv = _MockCdpServer(mode="desktop_chat", download_file_bytes=b"%PDF-1.4 mock report")
        try:
            with tempfile.TemporaryDirectory() as ws:
                runner = DesktopChatboxCdpRunner(
                    "doubao-work",
                    ws,
                    cdp_port=mock_srv.port,
                    url_keywords=["doubao"],
                )
                deltas: list[str] = []
                res = asyncio.run(
                    runner.run_turn(
                        prompt_text="请帮我整理本周进展",
                        on_delta=deltas.append,
                        timeout=15.0,
                    )
                )
                self.assertEqual(res["text"], "豆包桌面端正在整理：已完成周报汇总。")
                self.assertEqual("".join(deltas), "豆包桌面端正在整理：已完成周报汇总。")
                self.assertIn("outputs/doubao-work/doubao-export.pdf", res["output_files"])
        finally:
            mock_srv.close()

    @unittest.skipIf(sys.platform == "win32", "POSIX PTY is not supported on Windows")
    def test_04_pty_interactive_runner_strips_ansi_and_streams_clean_text(self) -> None:
        with tempfile.TemporaryDirectory() as ws:
            ws_path = pathlib.Path(ws)
            repl_script = ws_path / "mock_doubao_cli.py"
            repl_script.write_text(
                "import sys, time\n"
                "sys.stdout.write('\\x1b[36mDoubao CLI Ready\\x1b[0m\\n> ')\n"
                "sys.stdout.flush()\n"
                "line = sys.stdin.readline()\n"
                "if line:\n"
                "    out_p = 'outputs/doubao-note.html'\n"
                "    import pathlib\n"
                "    pathlib.Path('outputs').mkdir(exist_ok=True)\n"
                "    pathlib.Path(out_p).write_text('<h1>Note</h1>', encoding='utf-8')\n"
                "    sys.stdout.write('\\x1b[32m豆包终端回复：已生成网页摘要\\x1b[0m\\n> ')\n"
                "    sys.stdout.flush()\n"
                "    time.sleep(0.3)\n",
                encoding="utf-8",
            )
            runner = PtyInteractiveRunner(
                "doubao-work",
                [sys.executable, "-u", str(repl_script)],
                ws,
                idle_settle_sec=0.5,
            )
            try:
                deltas: list[str] = []
                res = asyncio.run(runner.run_turn(prompt_text="生成摘要", on_delta=deltas.append, timeout=10.0))
                self.assertIn("豆包终端回复：已生成网页摘要", res["text"])
                self.assertNotIn("\x1b[", res["text"])
                self.assertIn("outputs/doubao-note.html", res["output_files"])
            finally:
                runner.close()

    def test_05_web_tool_browser_runner_antigravity_and_chrome_cdp_modes(self) -> None:
        # Subtest A: Antigravity built-in browser delegation + external downloaded file auto-import into `outputs/flow/`
        with tempfile.TemporaryDirectory() as ws, tempfile.TemporaryDirectory() as ext_dl:
            ext_img = pathlib.Path(ext_dl) / "flow-cover.png"
            ext_img.write_bytes(b"\x89PNG\r\n\x1a\nmockimage")

            class _FakeAgyDelegate:
                async def run_turn(self, **kwargs):
                    prompt = kwargs["prompt_text"]
                    assert "https://labs.google/fx/tools/flow" in prompt
                    vid = pathlib.Path(ws) / "outputs" / "flow" / "veo-clip.mp4"
                    vid.parent.mkdir(parents=True, exist_ok=True)
                    vid.write_bytes(b"\x00\x00\x00\x18ftypmp42veoclip")
                    if kwargs.get("on_delta"):
                        kwargs["on_delta"](f"已完成生成，封面位于 {ext_img}")
                    return {
                        "ext_session_id": "agy-conv-1",
                        "text": f"已完成生成，封面位于 {ext_img}",
                        "thought": "",
                        "tokens": 60,
                        "interrupted": False,
                        "quota": None,
                    }

            runner_a = WebToolBrowserRunner(
                "google-flow",
                "Google Flow",
                ws,
                target_url="https://labs.google/fx/tools/flow",
                browser_host="antigravity_browser",
                output_subdir="flow",
                agy_binary="/usr/bin/true",
                delegate_runner_factory=lambda _b, _c: _FakeAgyDelegate(),
            )
            res_a = asyncio.run(runner_a.run_turn(prompt_text="生成一段海浪日落镜头", timeout=15.0))
            self.assertIn("outputs/flow/veo-clip.mp4", res_a["output_files"])
            self.assertIn("outputs/flow/flow-cover.png", res_a["output_files"])
            self.assertTrue((pathlib.Path(ws) / "outputs/flow/flow-cover.png").exists())

        # Subtest B: Standalone Chrome CDP login-wall pause (never bypasses auth!)
        login_srv = _MockCdpServer(mode="web_login_required")
        try:
            with tempfile.TemporaryDirectory() as ws:
                runner_login = WebToolBrowserRunner(
                    "google-flow",
                    "Google Flow",
                    ws,
                    target_url="https://labs.google/fx/tools/flow",
                    browser_host="local_chrome_cdp",
                    cdp_port=login_srv.port,
                    output_subdir="flow",
                )
                res_login = asyncio.run(runner_login.run_turn(prompt_text="生成镜头", timeout=10.0))
                self.assertIn("尚未登录账号", res_login["text"])
                self.assertEqual(res_login["output_files"], [])
        finally:
            login_srv.close()

        # Subtest C: Standalone Chrome CDP end-to-end generation & `.mp4` download retrieval
        flow_srv = _MockCdpServer(mode="web_flow_generate", download_file_bytes=b"\x00\x00\x00\x18ftypmp42flowscene")
        try:
            with tempfile.TemporaryDirectory() as ws:
                runner_flow = WebToolBrowserRunner(
                    "google-flow",
                    "Google Flow",
                    ws,
                    target_url="https://labs.google/fx/tools/flow",
                    browser_host="local_chrome_cdp",
                    cdp_port=flow_srv.port,
                    output_subdir="flow",
                )
                res_flow = asyncio.run(runner_flow.run_turn(prompt_text="生成山间云海视频", timeout=15.0))
                self.assertIn("outputs/flow/flow-scene-01.mp4", res_flow["output_files"])
                self.assertIn("flow-scene-01.mp4", res_flow["text"])
        finally:
            flow_srv.close()

    def test_06_workspace_video_metadata_and_http_range_serving(self) -> None:
        async def _run_server_check() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                data_dir = pathlib.Path(tmp) / "data"
                ws_dir = pathlib.Path(tmp) / "group_ws"
                (ws_dir / "outputs" / "flow").mkdir(parents=True, exist_ok=True)
                sample_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
                (ws_dir / "outputs" / "flow" / "demo.mp4").write_bytes(sample_mp4)

                app = V5AppServer(data_dir=data_dir, auto_scan_on_boot=False)
                srv = None
                try:
                    grp = app.db.create_group(
                        {
                            "name": "视频预览测试组",
                            "goal": "验证生成视频预览",
                            "folder_path": str(ws_dir),
                            "is_default_folder": False,
                        }
                    )
                    app.db.update_group(
                        grp["id"],
                        {
                            "deliverables": [
                                {
                                    "id": "dlv-mp4",
                                    "title": "demo.mp4",
                                    "rel_path": "outputs/flow/demo.mp4",
                                    "author": "Google Flow",
                                    "msg_no": 2,
                                    "trust_status": "self_checked",
                                    "updated_at": "19:30",
                                }
                            ]
                        },
                    )
                    w_meta = app.workspace.read_workspace_file(grp["id"], "outputs/flow/demo.mp4")
                    self.assertTrue(w_meta["ok"])
                    self.assertEqual(w_meta["media_kind"], "video")
                    self.assertEqual(w_meta["size_bytes"], len(sample_mp4))

                    tree_info = app.workspace.list_workspace_files_and_tree(grp["id"])
                    g_rels = [f["rel_path"] for f in tree_info["group_files"]]
                    self.assertIn("outputs/flow/demo.mp4", g_rels)

                    srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                    port = srv.sockets[0].getsockname()[1]
                    url = f"http://127.0.0.1:{port}/api/groups/{grp['id']}/raw-file?path=outputs/flow/demo.mp4"
                    req = urllib.request.Request(url, headers={"Range": "bytes=0-15"})

                    def _fetch():
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            return resp.status, dict(resp.headers), resp.read()

                    loop = asyncio.get_running_loop()
                    st_code, hdrs, body = await loop.run_in_executor(None, _fetch)
                    self.assertEqual(st_code, 206)
                    low_hdrs = {k.lower(): v for k, v in hdrs.items()}
                    self.assertEqual(low_hdrs.get("content-type"), "video/mp4")
                    self.assertEqual(low_hdrs.get("accept-ranges"), "bytes")
                    self.assertEqual(body, sample_mp4[:16])
                finally:
                    if srv is not None:
                        srv.close()
                        await srv.wait_closed()
                    app.registry.close_all()
                    app.db.close()

        asyncio.run(_run_server_check())

    def test_07_strict_zero_coined_words_audit(self) -> None:
        banned_phrases = [
            "UniTable 本地群聊桥",
            "群聊桥",
            "会话桥",
            "双模底座",
            "三模态",
        ]
        targets: list[pathlib.Path] = [
            ROOT / "server.py",
            ROOT / "web" / "index.html",
            ROOT / "web" / "app.js",
            ROOT / "web" / "i18n.js",
            ROOT / "README.md",
        ]
        targets.extend((ROOT / "docs").rglob("*.md"))
        targets.extend((ROOT / "unitable").rglob("*.py"))

        violations: list[str] = []
        for path in targets:
            if not path.exists():
                continue
            txt = path.read_text(encoding="utf-8")
            for phrase in banned_phrases:
                if phrase in txt:
                    violations.append(f"{path.relative_to(OUTER_ROOT)} contains '{phrase}'")
        self.assertEqual(violations, [], f"Found banned coined phrases: {violations}")


if __name__ == "__main__":
    unittest.main()
