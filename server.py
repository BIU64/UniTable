#!/usr/bin/env python3
"""UniTable Cross-AI Cowork Platform — Pure Stdlib Async HTTP + WebSocket Server."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import mimetypes
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import webbrowser
from typing import Any

from unitable.asset_registry import (
    BUILTIN_CHECKLISTS,
    BUILTIN_MEMBER_TEMPLATES,
    build_model_intelligence_report,
    clean_and_scan_external_asset,
)
from unitable.data_lock import DataDirLock, DataDirLockError
from unitable.workflow_skills import list_workflow_skills, set_workflow_skill_state
from unitable.integrations import (
    BUILTIN_SOFTWARE_LABELS,
    COMPATIBLE_API_PRESETS,
    WEB_TOOL_PRESETS,
    SoftwareRegistry,
    probe_openai_compatible_models,
    sanitize_process_environment,
)
from unitable.db import DEFAULT_BUTLER_WELCOME_TEXT, DEFAULT_BUTLER_WELCOME_TEXT_EN, UniTableDB, now_hm, now_iso
from unitable.external_tools import ExternalToolsManager
from unitable.followup_engine import validate_followup_spec
from unitable.harness import CARDS_INDEX_DOC, MEMBER_GROUP_RULES_TEXT, build_delivery_package
from unitable.model_catalog import enrich_software_with_model_specs, resolve_member_model_and_effort
from unitable.model_profiles import (
    EVAL_DIMENSIONS,
    MODEL_TASK_CATEGORIES,
    canonicalize_model_id,
    classify_model_family,
    export_model_prompt_markdown,
    import_model_prompt_markdown,
    render_model_adaptation_layer,
    resolve_model_profile,
)
from unitable.orchestrator import V5Orchestrator
from unitable.memory_engine import (
    ProjectWikiStore,
    export_agents_md_content,
    scan_local_external_rule_files,
    should_enable_project_wiki,
)
from unitable.platform_tools_p2 import (
    create_workspace_checkpoint,
    extract_workspace_document,
    list_workspace_checkpoints,
    record_memory_note,
    restore_workspace_checkpoint,
    safe_evaluate_calc,
    search_layered_memory,
    summarize_table_column,
)
from unitable.policy import redact_software_for_client, validate_checklist_compatibility
from unitable.prompt_library import (
    PromptValidationError,
    get_prompt_detail,
    list_prompts_summary,
    render_prompt,
    reset_prompt_override,
    restore_prev_prompt_override,
    save_prompt_override,
)
from unitable.toolkit import get_effective_cards_index
from unitable.runtime_paths import (
    get_default_data_dir,
    get_install_root,
    get_web_dir,
    is_frozen,
)
from unitable.skills_engine import discover_all_skills, to_dsh_kebab_name, write_custom_skill_bundle
from unitable.butler_hub import ButlerHub
from unitable.tool_gateway import PlatformToolGateway, build_active_groups_index_for_butler
from unitable.toolkit import build_tools_catalog_payload
from unitable.user_comm import UserCommManager
from unitable.workspace import WorkspaceManager
from unitable.ws_protocol import compute_accept_key, encode_ws_frame, read_ws_frame

ROOT_DIR = get_install_root()
WEB_DIR = get_web_dir()

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
MAX_HTTP_HEADERS = 100
MAX_HTTP_HEADER_LINE_BYTES = 16 * 1024
MAX_HTTP_BODY_BYTES = 32 * 1024 * 1024
PUBLIC_AUTH_STATIC_PATHS = {
    "",
    "/",
    "/index.html",
    "/styles.css",
    "/app.js",
    "/i18n.js",
    "/qr_local.js",
    "/v4_workbench.js",
    "/favicon.ico",
}
_ACTIVE_ATTACHMENT_EXTS = {".html", ".htm", ".xhtml", ".svg", ".xml", ".js", ".mjs"}

_EN_ERROR_MAP = {
    "未找到该协作组": "Collaboration group not found.",
    "未找到协作组": "Collaboration group not found.",
    "未找到该成员": "Member not found.",
    "请求参数格式应为键值对象": "Request body must be a JSON object.",
    "仅在调试模式下允许触发演示事件": "Demo events are only allowed when the server is started with --debug.",
    "已归档协作组当前为只读状态": "Archived collaboration groups are read-only.",
    "已归档协作组当前为只读状态，如需修改请先点顶部「恢复到活动列表」": "Archived collaboration groups are read-only. Restore the group to active first.",
    "缺少或无效的平台视野令牌，已拒绝访问本地平台工具网关。": "Missing or invalid platform scope token.",
    "非本机监听模式需提供有效访问令牌": "Authentication required.",
}


def _extract_host_from_header(val: str, *, is_origin: bool = False) -> tuple[str, str]:
    """Return `(scheme, lowercase_hostname)` from an HTTP `Host` or `Origin` header."""
    raw = (val or "").strip()
    if not raw or raw.lower() == "null":
        return "", ""
    target = raw if is_origin else f"http://{raw}"
    try:
        parsed = urllib.parse.urlsplit(target)
        return (parsed.scheme or "").lower(), (parsed.hostname or "").lower()
    except Exception:
        return "", ""


def _open_in_os_file_manager(target_path: str) -> tuple[bool, str]:
    """Open a local folder in macOS Finder / Linux file manager / Windows Explorer."""
    norm_path = pathlib.Path(target_path).expanduser().resolve()
    if not norm_path.exists():
        return False, "目标文件夹不存在"
    norm = str(norm_path)
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", norm], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, ""
        if sys.platform == "win32":
            os.startfile(norm)  # type: ignore[attr-defined]
            return True, ""
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen([opener, norm], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, ""
        return False, "未找到可用的系统文件管理器打开命令"
    except Exception as exc:
        return False, str(exc)


def _resolve_workspace_html_file(folder_path: str, rel_path: str) -> tuple[pathlib.Path | None, str]:
    """Resolve an .html/.htm file safely inside the group workspace (with bounded basename fallback)."""
    rel_clean = str(rel_path or "").strip().lstrip("/")
    if not rel_clean:
        return None, "缺少文件路径"
    root_dir = pathlib.Path(folder_path).expanduser().resolve()
    if not root_dir.exists() or not root_dir.is_dir():
        return None, "项目文件夹不存在"
    direct = (root_dir / rel_clean).resolve()
    if direct.is_relative_to(root_dir) and direct.exists() and direct.is_file():
        if direct.suffix.lower() not in {".html", ".htm"}:
            return None, "仅支持用浏览器直接打开 HTML 文件"
        return direct, ""
    if pathlib.Path(rel_clean).suffix.lower() not in {".html", ".htm"}:
        return None, "仅支持用浏览器直接打开 HTML 文件"
    skip_dirs = {".git", "node_modules", ".unitable", "__pycache__", ".venv", "venv"}
    norm_want = rel_clean.replace("\\", "/")
    want_name = pathlib.Path(norm_want).name.lower()
    matches: list[pathlib.Path] = []
    scanned = 0
    for cur_root, dirs, files in os.walk(root_dir):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fn in files:
            scanned += 1
            if scanned > 3000:
                break
            if fn.lower() != want_name:
                continue
            cand = (pathlib.Path(cur_root) / fn).resolve()
            if not cand.is_relative_to(root_dir) or not cand.is_file():
                continue
            rel_cand = cand.relative_to(root_dir).as_posix()
            if rel_cand == norm_want or rel_cand.endswith("/" + norm_want) or "/" not in norm_want:
                matches.append(cand)
        if scanned > 3000:
            break
    if not matches:
        return None, f"未在项目文件夹中找到 {rel_clean}"
    matches.sort(key=lambda p: (len(p.relative_to(root_dir).parts), len(p.as_posix())))
    return matches[0], ""


def _open_html_in_os_browser(target: pathlib.Path) -> tuple[bool, str]:
    """Open a local workspace HTML file directly in the user's default web browser."""
    try:
        uri = target.resolve().as_uri()
        ok = webbrowser.open(uri, new=2)
        if ok:
            return True, ""
        if sys.platform == "darwin":
            subprocess.Popen(["open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, ""
        return False, "未能唤起系统默认浏览器"
    except Exception as exc:
        return False, str(exc)


def _open_macos_app_if_available(app_name: str) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        subprocess.Popen(["open", "-a", app_name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


class V5AppServer:
    def __init__(
        self,
        data_dir: pathlib.Path,
        auto_scan_on_boot: bool = True,
        auth_token: str = "",
        debug_mode: bool = False,
        listen_host: str = "127.0.0.1",
    ):
        self.db = UniTableDB(data_dir)
        self.workspace = WorkspaceManager(self.db)
        self.registry = SoftwareRegistry(self.db)
        self.orch = V5Orchestrator(self.db, self.registry, self.workspace)
        self.external_tools = ExternalToolsManager(self.db)
        self.tool_gateway = PlatformToolGateway(self.db, data_dir, self.external_tools)
        self.user_comm = UserCommManager(self.db)
        self.butler_hub = ButlerHub(self.db, self.orch, self.user_comm)
        self._auth_token = (auth_token or "").strip()
        self._debug_mode = bool(debug_mode)
        self._listen_host = (listen_host or "127.0.0.1").strip()
        self._ws_clients: set[asyncio.StreamWriter] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._model_discovery_task: asyncio.Task[None] | None = None
        self.orch.set_broadcaster(self.broadcast_ws)
        self.orch.set_external_tools(self.external_tools)
        self.orch.set_tool_gateway(self.tool_gateway)
        self.orch.set_user_comm(self.user_comm)
        self.orch.set_butler_hub(self.butler_hub)
        self.external_tools.attach_runtime(self.orch, self.broadcast_ws, user_comm=self.user_comm)
        self.user_comm.attach_runtime(
            orch=self.orch,
            external_tools=self.external_tools,
            butler_hub=self.butler_hub,
            broadcaster=self.broadcast_ws,
            desktop_online_fn=lambda: len(self._ws_clients) > 0,
        )
        if auto_scan_on_boot and not self.db.list_softwares():
            self.registry.scan_local_softwares(mode="bootstrap")

    def set_local_gateway_endpoint(self, url: str) -> None:
        self.tool_gateway.set_gateway_url(url)

    def _build_tools_catalog(self) -> dict[str, Any]:
        settings = self.db.get_settings()
        wx_list = self.external_tools.list_connectors_for_catalog()
        wx_status = wx_list[0] if wx_list else self.external_tools.get_wechat_status()
        wf_items = list_workflow_skills(
            self.db,
            softwares=self.db.list_softwares(),
            wechat_status=wx_status,
            groups=self.db.list_groups(),
        )
        return build_tools_catalog_payload(
            disabled_ui_tools=list(settings.get("disabled_ui_tools") or []),
            external_connectors=wx_list,
            workflow_skills=wf_items,
        )

    def start_background_model_discovery(self, interval_sec: float = 21600.0) -> None:
        """Refresh local softwares & upstream models 2s after startup and every 6 hours without consuming tokens (`S12-v0.2` Ch 4)."""
        if self._model_discovery_task and not self._model_discovery_task.done():
            return

        async def _loop_runner() -> None:
            await asyncio.sleep(2.0)
            first_pass = True
            while True:
                try:
                    loop = asyncio.get_running_loop()
                    # First pass after startup (`boot`) refreshes connected softwares AND retries
                    # previously connected softwares carrying a disconnect alert; subsequent 6h
                    # passes (`periodic`) only refresh currently connected softwares.
                    scan_mode = "boot" if first_pass else "periodic"
                    first_pass = False
                    await loop.run_in_executor(None, lambda m=scan_mode: self.registry.scan_local_softwares(mode=m))
                    new_map = dict(self.registry.last_new_models or {})
                    disconn_list = list(self.registry.last_disconnected_softwares or [])
                    sw_payload = self._softwares_with_members()
                    self.broadcast_ws(
                        {
                            "type": "software_updated",
                            "softwares": sw_payload,
                            "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
                        }
                    )
                    if disconn_list:
                        names = "、".join(str(x.get("name") or x.get("id")) for x in disconn_list[:3])
                        self.broadcast_ws(
                            {
                                "type": "software_disconnected",
                                "disconnected": disconn_list,
                                "softwares": sw_payload,
                                "summary": f"{names} 已掉线，请前往软件管理检查并重新连接",
                            }
                        )
                    if new_map:
                        parts = [f"{sw_n} ({', '.join(ms[:3])}{'…' if len(ms) > 3 else ''})" for sw_n, ms in new_map.items()]
                        self.broadcast_ws(
                            {
                                "type": "models_discovered",
                                "new_models": new_map,
                                "summary": "；".join(parts),
                            }
                        )
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    self.db.log_diagnostic("后台模型自动巡检异常", str(exc), level="warn")
                await asyncio.sleep(max(60.0, interval_sec))

        self._model_discovery_task = asyncio.create_task(_loop_runner())

    def broadcast_ws(self, event: dict[str, Any]) -> None:
        if not self._ws_clients:
            return
        frame = encode_ws_frame(json.dumps(event, ensure_ascii=False))
        dead: list[asyncio.StreamWriter] = []
        for w in list(self._ws_clients):
            try:
                w.write(frame)
            except Exception:
                dead.append(w)
        for d in dead:
            self._ws_clients.discard(d)

    async def shutdown(self) -> None:
        if self._model_discovery_task and not self._model_discovery_task.done():
            self._model_discovery_task.cancel()
        self.external_tools.stop_background_polling()
        await self.orch.shutdown()
        for w in list(self._ws_clients):
            try:
                w.close()
            except Exception:
                pass
        self._ws_clients.clear()
        try:
            self.db.close()
        except Exception:
            pass

    async def handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            req_line_b = await asyncio.wait_for(reader.readline(), timeout=15.0)
        except Exception:
            writer.close()
            return
        if not req_line_b:
            writer.close()
            return

        try:
            req_line = req_line_b.decode("utf-8", errors="replace").strip()
            parts = req_line.split(" ")
            if len(parts) < 2:
                writer.close()
                return
            method, raw_target = parts[0].upper(), parts[1]
        except Exception:
            writer.close()
            return

        headers: dict[str, str] = {}
        hdr_deadline = time.monotonic() + 10.0
        hdr_count = 0
        while True:
            rem_hdr = hdr_deadline - time.monotonic()
            if rem_hdr <= 0:
                await self._send_json(writer, 400, {"ok": False, "error": "Request header timeout"})
                writer.close()
                return
            try:
                hline_b = await asyncio.wait_for(reader.readline(), timeout=rem_hdr)
            except Exception:
                writer.close()
                return
            if not hline_b or hline_b in (b"\r\n", b"\n"):
                break
            if len(hline_b) > MAX_HTTP_HEADER_LINE_BYTES:
                await self._send_json(writer, 431, {"ok": False, "error": "Request header line too large"})
                writer.close()
                return
            hdr_count += 1
            if hdr_count > MAX_HTTP_HEADERS:
                await self._send_json(writer, 431, {"ok": False, "error": "Too many request headers"})
                writer.close()
                return
            hline = hline_b.decode("utf-8", errors="replace").strip()
            if ":" in hline:
                k, v = hline.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        parsed_url = urllib.parse.urlsplit(raw_target)
        path = parsed_url.path
        query = dict(urllib.parse.parse_qsl(parsed_url.query))

        # Loopback Host & Origin validation (anti-DNS-rebinding, anti-CSRF, anti-CSWSH)
        is_loopback_listener = self._listen_host in LOOPBACK_HOSTS
        req_host_hdr = headers.get("host", "")
        if is_loopback_listener and req_host_hdr:
            _, host_name = _extract_host_from_header(req_host_hdr, is_origin=False)
            if host_name not in LOOPBACK_HOSTS:
                await self._send_json(writer, 403, {"ok": False, "error": "Forbidden Host header", "code": "forbidden_host"})
                writer.close()
                return

        origin_hdr = headers.get("origin", "")
        if origin_hdr:
            orig_scheme, orig_host = _extract_host_from_header(origin_hdr, is_origin=True)
            _, req_host_only = _extract_host_from_header(req_host_hdr, is_origin=False)
            origin_ok = False
            if orig_scheme in ("http", "https") and orig_host:
                if is_loopback_listener:
                    origin_ok = orig_host in LOOPBACK_HOSTS
                else:
                    origin_ok = bool(req_host_only and orig_host == req_host_only) or (orig_host in LOOPBACK_HOSTS)
            if not origin_ok:
                await self._send_json(writer, 403, {"ok": False, "error": "Cross-origin request blocked", "code": "forbidden_origin"})
                writer.close()
                return

        if self._auth_token:
            is_public_static = method in ("GET", "HEAD") and path in PUBLIC_AUTH_STATIC_PATHS
            if not is_public_static:
                bearer_val = headers.get("authorization", "")
                bearer_tok = bearer_val[7:].strip() if bearer_val.lower().startswith("bearer ") else ""
                scope_tok = headers.get("x-unitable-scope-token") or bearer_tok
                is_valid_scope_rpc = path.startswith("/api/platform-tools/") and bool(self.tool_gateway.verify_token(scope_tok))
                supplied = (
                    headers.get("x-unitable-token")
                    or bearer_tok
                    or query.get("token", "")
                ).strip()
                if not is_valid_scope_rpc and not (supplied and hmac.compare_digest(supplied, self._auth_token)):
                    await self._send_json(
                        writer,
                        401,
                        {"ok": False, "error": "Authentication required", "code": "auth_required"},
                    )
                    writer.close()
                    return

        # Handle WebSocket Upgrade on /ws
        if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
            ws_key = headers.get("sec-websocket-key", "")
            accept = compute_accept_key(ws_key)
            handshake = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            )
            writer.write(handshake.encode("ascii"))
            await writer.drain()
            self._ws_clients.add(writer)
            try:
                while True:
                    frame = await read_ws_frame(reader)
                    if frame is None:
                        break
                    opcode, payload = frame
                    if opcode == 0x8:  # Close
                        break
                    elif opcode == 0x9:  # Ping -> Pong
                        writer.write(encode_ws_frame(payload, opcode=0xA))
                        await writer.drain()
            finally:
                self._ws_clients.discard(writer)
                writer.close()
            return

        # Read HTTP body safely with size and timeout caps
        try:
            content_len = int(headers.get("content-length", "0") or 0)
        except ValueError:
            await self._send_json(writer, 400, {"ok": False, "error": "Invalid Content-Length header"})
            writer.close()
            return
        if content_len < 0:
            await self._send_json(writer, 400, {"ok": False, "error": "Invalid negative Content-Length"})
            writer.close()
            return
        if content_len > MAX_HTTP_BODY_BYTES:
            await self._send_json(writer, 413, {"ok": False, "error": "Request body too large"})
            writer.close()
            return

        # Block cross-origin simple-request writes (e.g., Content-Type: text/plain) on state-changing API endpoints
        if path.startswith("/api/") and method in ("POST", "PUT", "PATCH", "DELETE") and content_len > 0:
            ctype_req = headers.get("content-type", "").lower()
            if origin_hdr and "application/json" not in ctype_req:
                await self._send_json(writer, 415, {"ok": False, "error": "Content-Type must be application/json"})
                writer.close()
                return

        try:
            body_bytes = (
                await asyncio.wait_for(reader.readexactly(content_len), timeout=30.0)
                if content_len > 0
                else b""
            )
        except Exception:
            await self._send_json(writer, 400, {"ok": False, "error": "Incomplete or timed-out request body"})
            writer.close()
            return

        try:
            if method == "GET" and (path == "/api/butler/raw-file" or (path.startswith("/api/groups/") and path.endswith("/raw-file"))):
                await self._serve_raw_attachment(writer, path, query, headers=headers)
                return
            if path.startswith("/api/"):
                body_json = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
                if not isinstance(body_json, dict):
                    await self._send_json(writer, 400, {"ok": False, "error": "请求参数格式应为键值对象"})
                    return
                status_code, resp_obj = await self.route_api(method, path, query, body_json, headers=headers)
                await self._send_json(writer, status_code, resp_obj)
            else:
                await self._serve_static(writer, path)
        except (ConnectionResetError, BrokenPipeError):
            pass
        except ValueError as v_exc:
            try:
                await self._send_json(writer, 400, {"ok": False, "error": str(v_exc)})
            except Exception:
                pass
        except Exception as exc:
            try:
                await self._send_json(writer, 500, {"ok": False, "error": str(exc)})
            except Exception:
                pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    def _localize_error_if_en(self, data: Any) -> Any:
        if not isinstance(data, dict) or not data.get("error"):
            return data
        try:
            lang = str(self.db.get_settings().get("ui_lang") or "zh").lower()
        except Exception:
            lang = "zh"
        if lang.startswith("en"):
            err_s = str(data.get("error") or "")
            if err_s in _EN_ERROR_MAP:
                out = dict(data)
                out["error"] = _EN_ERROR_MAP[err_s]
                return out
        return data

    async def _send_json(self, writer: asyncio.StreamWriter, status: int, data: Any) -> None:
        payload_obj = self._localize_error_if_en(data)
        raw = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")
        reason = {
            200: "OK",
            201: "Created",
            400: "Bad Request",
            401: "Unauthorized",
            403: "Forbidden",
            404: "Not Found",
            405: "Method Not Allowed",
            413: "Payload Too Large",
            415: "Unsupported Media Type",
            431: "Request Header Fields Too Large",
            500: "Internal Server Error",
            502: "Bad Gateway",
        }.get(status, "OK")
        hdr = (
            f"HTTP/1.1 {status} {reason}\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Cache-Control: no-store\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "X-Frame-Options: DENY\r\n"
            "Referrer-Policy: no-referrer\r\n"
            f"Content-Length: {len(raw)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(hdr + raw)
        await writer.drain()

    async def _serve_raw_attachment(
        self,
        writer: asyncio.StreamWriter,
        path: str,
        query: dict[str, str],
        headers: dict[str, str] | None = None,
    ) -> None:
        rel_q = (query.get("path") or query.get("name") or "").strip().lstrip("/")
        if not rel_q:
            await self._send_json(writer, 404, {"ok": False, "error": "Missing path"})
            return
        if path == "/api/butler/raw-file":
            root_dir = (self.db.data_dir / "butler_attachments").resolve()
            fname = os.path.basename(rel_q)
            target = (root_dir / fname).resolve()
        else:
            segs = [s for s in path.split("/") if s]
            gid = segs[2] if len(segs) >= 4 else ""
            grp = self.db.get_group(gid)
            if not grp:
                await self._send_json(writer, 404, {"ok": False, "error": "Group not found"})
                return
            root_dir = pathlib.Path(grp["folder_path"]).expanduser().resolve()
            target = (root_dir / rel_q).resolve()
            if not target.exists():
                alt = (root_dir / "attachments" / os.path.basename(rel_q)).resolve()
                if alt.exists():
                    target = alt
        if not target.is_relative_to(root_dir) or not target.exists() or not target.is_file():
            await self._send_json(writer, 404, {"ok": False, "error": "File not found"})
            return
        ext_mime_map = {
            ".mp4": "video/mp4",
            ".m4v": "video/mp4",
            ".webm": "video/webm",
            ".mov": "video/quicktime",
            ".webp": "image/webp",
            ".svg": "image/svg+xml",
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".m4a": "audio/mp4",
            ".ogg": "audio/ogg",
            ".pdf": "application/pdf",
        }
        ext_low = target.suffix.lower()
        ctype = ext_mime_map.get(ext_low) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        is_active_web = ext_low in _ACTIVE_ATTACHMENT_EXTS
        safe_disp_name = "".join(ch if (32 <= ord(ch) < 127 and ch not in '"\\;') else "_" for ch in target.name) or "file"
        sec_hdrs = "X-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\n"
        if is_active_web:
            sec_hdrs += (
                "Content-Security-Policy: sandbox\r\n"
                f'Content-Disposition: attachment; filename="{safe_disp_name}"\r\n'
                "X-Frame-Options: DENY\r\n"
            )
        else:
            sec_hdrs += "X-Frame-Options: SAMEORIGIN\r\n"
        total_size = target.stat().st_size
        range_hdr = str((headers or {}).get("range") or "").strip()
        if range_hdr.startswith("bytes=") and total_size > 0:
            try:
                spec = range_hdr[len("bytes=") :].split(",")[0].strip()
                s_str, e_str = spec.split("-", 1)
                if s_str == "":
                    suffix_len = int(e_str)
                    start = max(0, total_size - suffix_len)
                    end = total_size - 1
                else:
                    start = int(s_str)
                    end = int(e_str) if e_str else (total_size - 1)
                start = max(0, min(start, total_size - 1))
                end = max(start, min(end, total_size - 1))
                chunk_len = end - start + 1
                with target.open("rb") as fp:
                    fp.seek(start)
                    chunk_bytes = fp.read(chunk_len)
                hdr = (
                    f"HTTP/1.1 206 Partial Content\r\n"
                    f"Content-Type: {ctype}\r\n"
                    f"Accept-Ranges: bytes\r\n"
                    f"Content-Range: bytes {start}-{end}/{total_size}\r\n"
                    "Cache-Control: no-store\r\n"
                    f"{sec_hdrs}"
                    f"Content-Length: {len(chunk_bytes)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
                writer.write(hdr + chunk_bytes)
                await writer.drain()
                return
            except Exception:
                pass
        raw = target.read_bytes()
        hdr = (
            f"HTTP/1.1 200 OK\r\nContent-Type: {ctype}\r\n"
            "Accept-Ranges: bytes\r\n"
            "Cache-Control: no-store\r\n"
            f"{sec_hdrs}"
            f"Content-Length: {len(raw)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(hdr + raw)
        await writer.drain()

    async def _serve_static(self, writer: asyncio.StreamWriter, req_path: str) -> None:
        rel = "index.html" if req_path in ("", "/") else req_path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if not target.is_relative_to(WEB_DIR.resolve()) or not target.exists() or not target.is_file():
            await self._send_json(writer, 404, {"ok": False, "error": "Not found"})
            return
        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        raw = target.read_bytes()
        hdr = (
            f"HTTP/1.1 200 OK\r\nContent-Type: {ctype or 'application/octet-stream'}\r\n"
            "Cache-Control: no-store\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "X-Frame-Options: DENY\r\n"
            "Referrer-Policy: no-referrer\r\n"
            f"Content-Length: {len(raw)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(hdr + raw)
        await writer.drain()

    # -------------------- REST API Router --------------------
    async def route_api(
        self,
        method: str,
        path: str,
        query: dict[str, str],
        body: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        if body is not None and not isinstance(body, dict):
            return 400, {"ok": False, "error": "请求参数格式应为键值对象"}
        try:
            return await self._route_api_inner(method, path, query, body or {}, headers=headers or {})
        except ValueError as ve:
            return 400, {"ok": False, "error": str(ve)}

    async def _route_api_inner(
        self,
        method: str,
        path: str,
        query: dict[str, str],
        body: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        segs = [s for s in path.split("/") if s]  # ['api', ...]
        req_headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}

        # GET /api/bootstrap
        if method == "GET" and path == "/api/bootstrap":
            groups = [self.orch._enrich_group_for_client(g) for g in self.db.list_groups(include_archived=True)]
            assets_payload = self._build_assets_payload(compact=True)
            safe_set = self._safe_settings()
            butler_msgs = self.db.list_butler_messages()
            if (
                str(safe_set.get("ui_lang") or "zh").lower().startswith("en")
                and len(butler_msgs) == 1
                and butler_msgs[0].get("sender") == "butler"
                and butler_msgs[0].get("text") == DEFAULT_BUTLER_WELCOME_TEXT
            ):
                butler_msgs = [{**butler_msgs[0], "text": DEFAULT_BUTLER_WELCOME_TEXT_EN, "model_label": "Global Butler"}]
            return 200, {
                "ok": True,
                "debug_mode": self._debug_mode,
                "settings": safe_set,
                "softwares": self._softwares_with_members(),
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
                "groups": groups,
                "folder_conflicts": self.orch.detect_folder_conflicts(),
                "butler_messages": butler_msgs,
                "butler_queue": self.db.get_butler_queue(),
                "butler_running": self.orch.is_butler_running(),
                "preferences": self.db.get_current_preferences(),
                "preference_versions": self.db.list_preference_versions(),
                "templates": self.db.list_templates(),
                "assets": assets_payload,
                "api_presets": COMPATIBLE_API_PRESETS,
                "web_tool_presets": WEB_TOOL_PRESETS,
                "group_rules_text": render_prompt(
                    "role_member_rules",
                    {"py_cmd": "python" if sys.platform == "win32" else "python3"},
                    db=self.db,
                ),
                "cards_index": get_effective_cards_index(self.db),
                "tools_catalog": self._build_tools_catalog(),
                "wechat_openclaw": self.external_tools.get_wechat_status(),
                "browser_bridge": self.external_tools.web_tools.get_browser_bridge_status(probe=False),
                "web_tools": self.external_tools.web_tools.list_web_tools(probe_bridge=False),
                "external_jobs": self.db.list_external_jobs(limit=60),
                "user_comm": self.user_comm.get_full_state(notif_limit=50),
                "local_projects": self.db.discover_local_project_folders(),
                "model_profiles": self.orch.build_model_profiles_catalog(),
                "model_eval_dimensions": EVAL_DIMENSIONS,
                "model_task_categories": MODEL_TASK_CATEGORIES,
            }

        # Tools Center Catalog, UI Tool Toggles & External Software Tools (`S15-v0.1`)
        if method == "GET" and path == "/api/tools/catalog":
            return 200, {
                "ok": True,
                "tools_catalog": self._build_tools_catalog(),
                "wechat_openclaw": self.external_tools.get_wechat_status(),
                "browser_bridge": self.external_tools.web_tools.get_browser_bridge_status(probe=False),
                "web_tools": self.external_tools.web_tools.list_web_tools(probe_bridge=False),
            }

        # Unified Scoped Local Platform Tool Gateway & MCP JSON-RPC (`S18-v0.1`)
        if method == "POST" and path == "/api/platform-tools/rpc":
            req_hdrs = {k.lower(): v for k, v in (headers or {}).items()}
            scope_tok = req_hdrs.get("x-unitable-scope-token") or req_hdrs.get("authorization", "").removeprefix("Bearer ").strip()
            scope = self.tool_gateway.verify_token(scope_tok)
            if not scope:
                return 403, {"ok": False, "error": "缺少或无效的平台视野令牌，已拒绝访问本地平台工具网关。"}
            tool_name = str(body.get("tool") or "").strip()
            tool_args = body.get("arguments") or {}
            try:
                out = self.tool_gateway.call_tool(scope, tool_name, tool_args if isinstance(tool_args, dict) else {})
                return 200, out
            except PermissionError as exc:
                return 403, {"ok": False, "error": str(exc)}
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}

        if method == "POST" and path == "/api/platform-tools/mcp":
            req_hdrs = {k.lower(): v for k, v in (headers or {}).items()}
            scope_tok = req_hdrs.get("x-unitable-scope-token") or req_hdrs.get("authorization", "").removeprefix("Bearer ").strip()
            scope = self.tool_gateway.verify_token(scope_tok)
            if not scope:
                return 403, {
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "error": {"code": -32001, "message": "Invalid or missing UniTable platform scope token."},
                }
            return 200, self.tool_gateway.handle_mcp_rpc(scope, body)

        if method == "GET" and path == "/api/butler/groups-overview":
            md_tbl, rows = build_active_groups_index_for_butler(self.db)
            return 200, {"ok": True, "markdown": md_tbl, "groups": rows, "overview": self.butler_hub.get_groups_overview()}

        # Unified 'Contact User' & Notification Policy Center (`S17-v0.1`)
        if method == "GET" and path == "/api/user-comm/settings":
            st_f = str(query.get("status") or "").strip()
            lim_f = int(query.get("limit") or 50)
            return 200, {"ok": True, "user_comm": self.user_comm.get_full_state(status_filter=st_f, notif_limit=lim_f)}

        if method == "PATCH" and path == "/api/user-comm/settings":
            self.user_comm.update_policy(body if isinstance(body, dict) else {})
            return 200, {
                "ok": True,
                "user_comm": self.user_comm.get_full_state(notif_limit=50),
                "settings": self._safe_settings(),
            }

        if method == "GET" and path == "/api/user-comm/notifications":
            st_f = str(query.get("status") or "").strip()
            gid_f = str(query.get("group_id") or "").strip()
            lim_f = int(query.get("limit") or 50)
            return 200, {
                "ok": True,
                "notifications": self.db.list_user_notifications(status=st_f, group_id=gid_f, limit=lim_f),
            }

        if method == "POST" and path == "/api/user-comm/presence":
            ts = self.user_comm.record_desktop_presence()
            return 200, {"ok": True, "ts": ts}

        if len(segs) == 5 and segs[1] == "user-comm" and segs[2] == "channels" and segs[4] == "test" and method == "POST":
            res_t = await self.user_comm.test_channel(segs[3])
            return (200 if res_t.get("ok") else 400), res_t

        if len(segs) == 5 and segs[1] == "butler" and segs[2] == "groups" and segs[4] == "inspect" and method == "GET":
            det = self.butler_hub.inspect_group_detail(segs[3])
            return (200 if det.get("ok") else 404), det

        if len(segs) == 5 and segs[1] == "butler" and segs[2] == "groups" and segs[4] == "messages" and method == "GET":
            s_no = int(query["start"]) if query.get("start") else None
            e_no = int(query["end"]) if query.get("end") else None
            kw = str(query.get("q") or "").strip()
            lim = int(query.get("limit") or 20)
            res_m = self.butler_hub.read_group_messages(segs[3], msg_start=s_no, msg_end=e_no, keyword=kw, limit=lim)
            return (200 if res_m.get("ok") else 404), res_m

        if len(segs) == 5 and segs[1] == "butler" and segs[2] == "groups" and segs[4] == "message-owner" and method == "POST":
            res_r = await self.butler_hub.send_message_to_group_owner(
                group_id_or_name=segs[3],
                text=str(body.get("text") or ""),
                intent=str(body.get("intent") or "relay"),
                source_channel=str(body.get("source_channel") or "desktop"),
                exchange_id=str(body.get("exchange_id") or ""),
                turn_index=int(body["turn_index"]) if body.get("turn_index") else None,
                wait_for_reply=bool(body.get("wait_for_reply", False)),
            )
            return (200 if res_r.get("ok") else 400), res_r

        if method == "GET" and path == "/api/butler/events":
            ev_t = str(query.get("event_type") or "").strip()
            lim = int(query.get("limit") or 30)
            return 200, {"ok": True, "events": self.db.list_butler_event_runs(event_type=ev_t, limit=lim)}

        if method == "POST" and path == "/api/tools/ui-toggle":
            tool_id = str(body.get("tool_id") or "").strip()
            enabled = bool(body.get("enabled", True))
            if not tool_id:
                return 400, {"ok": False, "error": "缺少工具编号 tool_id"}
            cur_disabled = set(str(x) for x in (self.db.get_settings().get("disabled_ui_tools") or []))
            if enabled:
                cur_disabled.discard(tool_id)
            else:
                cur_disabled.add(tool_id)
            self.db.set_setting("disabled_ui_tools", sorted(cur_disabled))
            cat = self._build_tools_catalog()
            self.broadcast_ws({"type": "tools_catalog_updated", "tools_catalog": cat})
            return 200, {"ok": True, "tools_catalog": cat}

        if method == "POST" and path == "/api/tools/workflow-toggle":
            wf_id = str(body.get("workflow_id") or "").strip()
            enabled = bool(body.get("enabled", True))
            if not wf_id:
                return 400, {"ok": False, "error": "缺少流程编号 workflow_id"}
            try:
                set_workflow_skill_state(self.db, wf_id, enabled=enabled)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}
            cat = self._build_tools_catalog()
            self.broadcast_ws({"type": "tools_catalog_updated", "tools_catalog": cat})
            return 200, {"ok": True, "tools_catalog": cat}

        if method == "POST" and path == "/api/tools/workflow-state":
            wf_id = str(body.get("workflow_id") or "").strip()
            status = str(body.get("status") or "").strip()
            if not wf_id or not status:
                return 400, {"ok": False, "error": "缺少 workflow_id 或 status"}
            try:
                set_workflow_skill_state(self.db, wf_id, status=status)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}
            cat = self._build_tools_catalog()
            self.broadcast_ws({"type": "tools_catalog_updated", "tools_catalog": cat})
            return 200, {"ok": True, "tools_catalog": cat}

        if len(segs) == 4 and segs[1] == "workflows" and segs[3] == "run" and method == "POST":
            wf_id = segs[2]
            auto_triggered = bool(body.get("auto_triggered", False))
            try:
                res_wf = self.orch.launch_workflow_skill(wf_id, auto_triggered=auto_triggered)
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}
            cat = self._build_tools_catalog()
            self.broadcast_ws({"type": "tools_catalog_updated", "tools_catalog": cat})
            return 200, {**res_wf, "tools_catalog": cat}

        if method == "GET" and path == "/api/external-tools/wechat/status":
            return 200, {"ok": True, "wechat": self.external_tools.get_wechat_status()}

        if method == "POST" and path == "/api/external-tools/wechat/qr/start":
            try:
                res_qr = await self.external_tools.start_wechat_qr()
                return 200, res_qr
            except Exception as exc:
                return 502, {"ok": False, "error": str(exc)}

        if method == "GET" and path == "/api/external-tools/wechat/qr/poll":
            try:
                res_poll = await self.external_tools.poll_wechat_qr(str(query.get("qrcode") or ""))
                return 200, res_poll
            except Exception as exc:
                return 502, {"ok": False, "error": str(exc)}

        if method == "POST" and path == "/api/external-tools/wechat/config":
            wx = self.external_tools.update_wechat_config(body)
            return 200, {"ok": True, "wechat": wx, "tools_catalog": self._build_tools_catalog()}

        if method == "POST" and path == "/api/external-tools/wechat/disconnect":
            wx = self.external_tools.disconnect_wechat()
            return 200, {"ok": True, "wechat": wx, "tools_catalog": self._build_tools_catalog()}

        if method == "POST" and path == "/api/external-tools/wechat/send-test":
            res_t = await self.external_tools.send_wechat_test(str(body.get("text") or ""))
            code = 200 if res_t.get("ok") else 400
            return code, {**res_t, "wechat": self.external_tools.get_wechat_status()}

        if method == "POST" and path == "/api/external-tools/wechat/contacts/approve":
            wx = self.external_tools.approve_wechat_contact(str(body.get("sender_id") or ""), str(body.get("label") or ""))
            return 200, {"ok": True, "wechat": wx}

        if method == "POST" and path == "/api/external-tools/wechat/contacts/remove":
            wx = self.external_tools.remove_wechat_contact(str(body.get("sender_id") or ""))
            return 200, {"ok": True, "wechat": wx}

        if method == "POST" and path == "/api/external-tools/wechat/contacts/ignore":
            wx = self.external_tools.ignore_wechat_pending(str(body.get("sender_id") or ""))
            return 200, {"ok": True, "wechat": wx}

        if method == "POST" and path == "/api/external-tools/wechat/poll-once":
            res_p = await self.external_tools.poll_wechat_once()
            return 200, {**res_p, "wechat": self.external_tools.get_wechat_status()}

        # Shared Chrome Browser Bridge & External Web Tools (`google_flow` & extensible browser tools)
        if method == "GET" and path == "/api/external-tools/browser-bridge":
            do_probe = str(query.get("probe") or "").strip().lower() in ("1", "true", "yes")
            loop = asyncio.get_running_loop()
            bridge = await loop.run_in_executor(
                None, lambda: self.external_tools.web_tools.get_browser_bridge_status(probe=do_probe, interactive=do_probe)
            )
            return 200, {
                "ok": True,
                "browser_bridge": bridge,
                "web_tools": self.external_tools.web_tools.list_web_tools(probe_bridge=False),
            }

        if method == "POST" and path == "/api/external-tools/browser-bridge":
            loop = asyncio.get_running_loop()
            bridge = await loop.run_in_executor(
                None, lambda: self.external_tools.web_tools.update_browser_bridge_config(body)
            )
            return 200, {
                "ok": True,
                "browser_bridge": bridge,
                "web_tools": self.external_tools.web_tools.list_web_tools(probe_bridge=False),
            }

        if method == "GET" and path == "/api/external-tools/web-tools":
            return 200, {
                "ok": True,
                "browser_bridge": self.external_tools.web_tools.get_browser_bridge_status(probe=False),
                "web_tools": self.external_tools.web_tools.list_web_tools(probe_bridge=False),
            }

        if method == "POST" and path == "/api/external-tools/web-tools":
            try:
                created = self.external_tools.web_tools.add_custom_web_tool(body)
                return 200, {
                    "ok": True,
                    "tool": created,
                    "web_tools": self.external_tools.web_tools.list_web_tools(probe_bridge=False),
                    "tools_catalog": self._build_tools_catalog(),
                }
            except ValueError as exc:
                return 400, {"ok": False, "error": str(exc)}

        if len(segs) == 5 and segs[1] == "external-tools" and segs[2] == "web-tools" and method == "POST":
            tid = segs[3]
            act_name = segs[4]
            if act_name == "config":
                try:
                    updated = self.external_tools.web_tools.update_web_tool_config(tid, body)
                    return 200, {
                        "ok": True,
                        "tool": updated,
                        "web_tools": self.external_tools.web_tools.list_web_tools(probe_bridge=False),
                        "tools_catalog": self._build_tools_catalog(),
                    }
                except ValueError as exc:
                    return 404, {"ok": False, "error": str(exc)}
            if act_name == "open":
                loop = asyncio.get_running_loop()
                open_res = await loop.run_in_executor(None, lambda: self.external_tools.web_tools.open_web_tool_page(tid))
                return 200, {
                    **open_res,
                    "browser_bridge": self.external_tools.web_tools.get_browser_bridge_status(probe=False),
                    "web_tools": self.external_tools.web_tools.list_web_tools(probe_bridge=False),
                }

        if method == "GET" and path == "/api/external-tools/jobs":
            gid_q = str(query.get("group_id") or "").strip()
            return 200, {
                "ok": True,
                "jobs": self.db.list_external_jobs(group_id=gid_q, limit=60),
            }

        if len(segs) == 5 and segs[1] == "external-tools" and segs[2] == "jobs" and method == "POST":
            jid = segs[3]
            act_name = segs[4]
            if act_name == "focus":
                res_j = await self.external_tools.web_tools.focus_job_tab(jid)
                return 200, res_j
            if act_name == "refresh":
                res_j = await self.external_tools.web_tools.refresh_job(jid)
                return 200, res_j
            if act_name == "resume":
                res_j = await self.external_tools.web_tools.resume_job(jid)
                return 200, res_j
            if act_name == "retry":
                res_j = await self.external_tools.web_tools.retry_job(jid)
                return 200, res_j
            if act_name == "cancel":
                res_j = self.external_tools.web_tools.cancel_job(jid)
                return 200, res_j

        # Assets, Skills (`SKILL.md` DeepSeek Harness compatible), External Cleaner & Model Tips (`S19-v0.1`)
        if method == "GET" and path == "/api/assets":
            ws_q = str(query.get("workspace_root") or "").strip()
            return 200, {"ok": True, "assets": self._build_assets_payload(workspace_root=ws_q)}

        if method == "POST" and path == "/api/assets/skills/rescan":
            ws_q = str(body.get("workspace_root") or "").strip()
            return 200, {"ok": True, "assets": self._build_assets_payload(workspace_root=ws_q, force_refresh=True)}

        if method == "POST" and path == "/api/assets/skills/toggle":
            sk_key = str(body.get("skill_key") or body.get("skill_id") or body.get("name") or "").strip().lower()
            if not sk_key:
                return 400, {"ok": False, "error": "缺少 Skill 名称或标识"}
            enabled = bool(body.get("enabled", True))
            cur_disabled = [str(x).strip().lower() for x in (self.db.get_settings().get("disabled_skills") or []) if str(x).strip()]
            if enabled:
                next_disabled = [x for x in cur_disabled if x != sk_key]
            else:
                next_disabled = list(dict.fromkeys([*cur_disabled, sk_key]))
            self.db.set_setting("disabled_skills", next_disabled)
            return 200, {
                "ok": True,
                "disabled_skills": next_disabled,
                "settings": self._safe_settings(),
                "assets": self._build_assets_payload(force_refresh=True),
            }

        if method == "POST" and path == "/api/assets/skills":
            title = str(body.get("title") or body.get("name") or "").strip()
            if not title:
                return 400, {"ok": False, "error": "请填写 Skill 名称"}
            raw_slug = str(body.get("name") or body.get("slug") or title).strip()
            kebab_name = to_dsh_kebab_name(raw_slug, fallback=f"skill-{int(time.time()) % 100000}")
            description = str(body.get("description") or body.get("summary") or title).strip()
            when_to_use = str(body.get("whenToUse") or body.get("when_to_use") or description).strip()
            req_perm = str(body.get("requires_permission") or "read").strip().lower()
            if req_perm not in ("read", "write", "exec"):
                req_perm = "read"
            caps_map = {"read": ["fs_search_read"], "write": ["fs_write"], "exec": ["fs_write", "shell_exec"]}
            caps = list(body.get("required_capabilities") or caps_map.get(req_perm, ["text_only"]))
            disable_model = bool(body.get("disable_model_invocation", False))
            user_invocable = bool(body.get("user_invocable", True))
            instructions_md = str(body.get("instructions_md") or body.get("body") or "").strip()
            steps = [str(s).strip() for s in (body.get("steps") or []) if str(s).strip()]
            if not instructions_md and not steps:
                return 400, {"ok": False, "error": "请填写 Skill 的具体说明正文或执行步骤"}
            aid = str(body.get("id") or f"cust-{kebab_name}").strip()
            skill_payload = {
                "id": aid,
                "kind": "checklist",
                "name": kebab_name,
                "slug": kebab_name,
                "title": title,
                "category": str(body.get("category") or "自建技能").strip(),
                "description": description,
                "summary": description,
                "whenToUse": when_to_use,
                "when_to_use": when_to_use,
                "disable_model_invocation": disable_model,
                "user_invocable": user_invocable,
                "requires_permission": req_perm,
                "required_capabilities": caps,
                "recommended_model_trait": str(body.get("recommended_model_trait") or "均衡推理型"),
                "license": str(body.get("license") or "MIT"),
                "instructions_md": instructions_md,
                "steps": steps or [description],
                "anti_examples": [str(a).strip() for a in (body.get("anti_examples") or []) if str(a).strip()],
                "verification_items": [str(v).strip() for v in (body.get("verification_items") or []) if str(v).strip()],
            }
            saved_asset = self.db.save_custom_asset(skill_payload)
            skill_file = write_custom_skill_bundle(self.db.data_dir, {**saved_asset, "requires_permission": req_perm})
            return 200, {
                "ok": True,
                "saved": saved_asset,
                "skill_file": str(skill_file),
                "assets": self._build_assets_payload(force_refresh=True),
            }

        if method == "POST" and path == "/api/assets/preview-import":
            res_clean = clean_and_scan_external_asset(
                raw_text=str(body.get("raw_text") or ""),
                title_hint=str(body.get("title") or ""),
                source_url=str(body.get("source_url") or ""),
                author=str(body.get("author") or ""),
                license_name=str(body.get("license") or ""),
                target_kind=str(body.get("kind") or "checklist"),
            )
            return 200, {"ok": True, **res_clean}

        if method == "POST" and path == "/api/assets/import":
            res_clean = clean_and_scan_external_asset(
                raw_text=str(body.get("raw_text") or ""),
                title_hint=str(body.get("title") or ""),
                source_url=str(body.get("source_url") or ""),
                author=str(body.get("author") or ""),
                license_name=str(body.get("license") or ""),
                target_kind=str(body.get("kind") or "checklist"),
            )
            if not res_clean["report"]["security_passed"] and not body.get("confirm_risky"):
                return 400, {
                    "ok": False,
                    "error": "静态安全检查发现潜在风险项（如跨目录访问或外部下载指令），请先核查清理或勾选确认仅作只读文本保存。",
                    "report": res_clean["report"],
                }
            saved_asset = self.db.save_custom_asset(res_clean["asset"])
            if saved_asset.get("kind") == "checklist":
                try:
                    write_custom_skill_bundle(self.db.data_dir, saved_asset)
                except Exception:
                    pass
            return 200, {"ok": True, "saved": saved_asset, "report": res_clean["report"], "assets": self._build_assets_payload(force_refresh=True)}

        if len(segs) == 3 and segs[1] == "assets" and method == "DELETE":
            aid = urllib.parse.unquote(segs[2])
            if aid.startswith(("chk-", "mtpl-")):
                return 400, {"ok": False, "error": "平台内置 Skills 与 Agent 预设不可删除"}
            # Also remove `<data_dir>/skills/<slug>/` bundle if user created/imported it
            existing_cust = next((c for c in self.db.list_custom_assets() if c["id"] == aid or c.get("slug") == aid), None)
            self.db.delete_custom_asset(aid)
            for cand_slug in filter(None, [existing_cust.get("slug") if existing_cust else "", aid.removeprefix("cust-"), aid.removeprefix("skill:")]):
                cand_dir = self.db.data_dir / "skills" / to_dsh_kebab_name(cand_slug, fallback="__none__")
                if cand_dir.exists() and cand_dir.is_dir():
                    import shutil as _shutil

                    _shutil.rmtree(cand_dir, ignore_errors=True)
            return 200, {"ok": True, "assets": self._build_assets_payload(force_refresh=True)}

        if method == "POST" and path == "/api/model-tips":
            tip = self.db.add_model_tip(str(body.get("sw_id") or "all"), str(body.get("text") or ""))
            return 200, {"ok": True, "tip": tip, "assets": self._build_assets_payload()}

        if len(segs) == 3 and segs[1] == "model-tips" and method == "DELETE":
            self.db.delete_model_tip(segs[2])
            return 200, {"ok": True, "assets": self._build_assets_payload()}

        # Model Profiles, Eval Metadata, Dedicated .md Prompt Files & Per-Task Subtle Preferences (`S15-v0.2`)
        if method == "GET" and path == "/api/model-profiles":
            return 200, {
                "ok": True,
                "profiles": self.orch.build_model_profiles_catalog(),
                "dimensions": EVAL_DIMENSIONS,
                "task_categories": MODEL_TASK_CATEGORIES,
                "settings": self._safe_settings(),
            }

        if method == "POST" and path == "/api/model-profiles/sync-evals":
            summary = await self.orch.run_periodic_eval_sync(force=True)
            return 200, {
                "ok": bool(summary.get("ok", True)),
                "sync_summary": summary,
                "profiles": self.orch.build_model_profiles_catalog(),
                "settings": self._safe_settings(),
            }

        if method == "POST" and path == "/api/model-profiles/butler-review":
            res_rev = await self.orch.run_butler_model_assessment(scheduled=False)
            return 200, {
                **res_rev,
                "profiles": self.orch.build_model_profiles_catalog(),
                "settings": self._safe_settings(),
            }

        if method == "POST" and path == "/api/model-profiles/feedback":
            cid = str(body.get("canonical_model_id") or body.get("model_id") or "").strip()
            if not cid:
                return 400, {"ok": False, "error": "缺少模型标识"}
            rec = self.db.record_model_task_feedback(
                canonical_model_id=cid,
                task_category=str(body.get("task_category") or "coding"),
                signal_type=str(body.get("signal_type") or "thumbs_up"),
                sw_id=str(body.get("sw_id") or ""),
                effort=str(body.get("effort") or ""),
                group_id=str(body.get("group_id") or ""),
                msg_no=int(body.get("msg_no") or 0),
                note=str(body.get("note") or ""),
            )
            return 200, {
                "ok": True,
                "feedback": rec,
                "profiles": self.orch.build_model_profiles_catalog(),
            }

        if len(segs) >= 3 and segs[1] == "model-profiles":
            raw_key = urllib.parse.unquote(segs[2]).strip()
            canon_key = raw_key.lower() if raw_key.lower().startswith("family:") else canonicalize_model_id(raw_key)
            if not canon_key:
                return 400, {"ok": False, "error": "无效的模型档案标识"}

            def _resolve_single_profile(key_str: str) -> dict[str, Any]:
                catalog = self.orch.build_model_profiles_catalog()
                found = next(
                    (p for p in catalog if p["profile_key"].lower() == key_str or p["canonical_model_id"].lower() == key_str),
                    None,
                )
                if found:
                    return found
                settings = self.db.get_settings()
                fam_id = key_str[7:] if key_str.startswith("family:") else classify_model_family(key_str)
                custom_map = self.db.list_model_profiles_custom()
                eval_map = self.db.list_model_eval_snapshots()
                tp_map = self.db.get_model_task_preference_summary(key_str)
                rs_map = self.db.get_model_run_stats_by_canonical()
                return resolve_model_profile(
                    key_str,
                    connection_kind="native_app",
                    custom_override=custom_map.get(key_str),
                    family_override=custom_map.get(f"family:{fam_id}"),
                    eval_snapshot=eval_map.get(key_str),
                    task_prefs=tp_map.get(key_str),
                    run_stats=rs_map.get(key_str),
                    global_enabled=bool(settings.get("model_adaptation_enabled", True)),
                )

            if len(segs) == 3 and method == "GET":
                prof = _resolve_single_profile(canon_key)
                prev_native = render_model_adaptation_layer(
                    prof, connection_kind="native_app", effort=str(query.get("effort") or ""), workspace_root=str(self.db.workspaces_dir / "_preview")
                )
                prev_api = render_model_adaptation_layer(
                    prof, connection_kind="api_only", effort=str(query.get("effort") or ""), workspace_root=""
                )
                return 200, {
                    "ok": True,
                    "profile": prof,
                    "preview_native": prev_native,
                    "preview_api": prev_api,
                    "recent_feedback": self.db.list_model_task_feedback(canon_key, limit=30),
                }

            if len(segs) == 3 and method == "PUT":
                self.db.upsert_model_profile_custom(canon_key, body)
                catalog = self.orch.build_model_profiles_catalog()
                updated_prof = next(
                    (p for p in catalog if p["profile_key"].lower() == canon_key or p["canonical_model_id"].lower() == canon_key),
                    _resolve_single_profile(canon_key),
                )
                return 200, {"ok": True, "profile": updated_prof, "profiles": catalog}

            if len(segs) == 4 and segs[3] == "download" and method == "GET":
                prof = _resolve_single_profile(canon_key)
                fname, md_text = export_model_prompt_markdown(prof)
                return 200, {"ok": True, "filename": fname, "markdown": md_text}

            if len(segs) == 4 and segs[3] == "import" and method == "POST":
                prof = _resolve_single_profile(canon_key)
                imp = import_model_prompt_markdown(
                    str(body.get("raw_text") or body.get("markdown") or ""),
                    existing_md=str(prof.get("full_markdown") or ""),
                    mode=str(body.get("mode") or "replace"),
                    run_cleaner=bool(body.get("run_cleaner", True)),
                )
                if not imp.get("ok"):
                    return 400, {
                        "ok": False,
                        "blocked": bool(imp.get("blocked")),
                        "error": imp.get("error") or "导入失败",
                        "security": imp.get("security") or {},
                    }
                self.db.upsert_model_profile_custom(
                    canon_key,
                    {"custom_md": imp["merged_md"]},
                )
                catalog = self.orch.build_model_profiles_catalog()
                updated_prof = next(
                    (p for p in catalog if p["profile_key"].lower() == canon_key or p["canonical_model_id"].lower() == canon_key),
                    _resolve_single_profile(canon_key),
                )
                return 200, {
                    "ok": True,
                    "profile": updated_prof,
                    "profiles": catalog,
                    "import_report": {
                        "stripped_fluff_count": imp.get("stripped_fluff_count", 0),
                        "word_count": imp.get("word_count", 0),
                        "token_estimate": imp.get("token_estimate", 0),
                        "security": imp.get("security") or {},
                    },
                }

            if len(segs) == 4 and segs[3] == "reset" and method == "POST":
                rst_mode = str(body.get("mode") or "builtin").strip().lower()
                self.db.reset_model_profile_custom(canon_key, mode=("prev" if rst_mode == "prev" else "builtin"))
                catalog = self.orch.build_model_profiles_catalog()
                updated_prof = next(
                    (p for p in catalog if p["profile_key"].lower() == canon_key or p["canonical_model_id"].lower() == canon_key),
                    _resolve_single_profile(canon_key),
                )
                return 200, {"ok": True, "profile": updated_prof, "profiles": catalog}

        # Unified Prompt Library REST API
        if method == "GET" and path == "/api/prompts":
            return 200, {"ok": True, "prompts": list_prompts_summary(db=self.db)}

        if method == "GET" and path == "/api/prompts/preview-targets":
            targets: list[dict[str, Any]] = []
            for grp in self.db.list_groups(include_archived=False):
                gid = str(grp.get("id") or "")
                gname = str(grp.get("name") or gid)
                for m in grp.get("members") or []:
                    role = "owner" if m.get("is_owner") else str(m.get("role_kind") or "worker")
                    targets.append(
                        {
                            "group_id": gid,
                            "group_name": gname,
                            "member_id": str(m.get("id") or ""),
                            "member_name": str(m.get("name") or m.get("id") or ""),
                            "role": role,
                        }
                    )
            return 200, {"ok": True, "targets": targets}

        if len(segs) >= 3 and segs[1] == "prompts":
            prompt_id = urllib.parse.unquote(segs[2]).strip()
            if len(segs) == 3 and method == "GET":
                detail = get_prompt_detail(prompt_id, db=self.db)
                if not detail:
                    return 404, {"ok": False, "error": f"未找到提示词：{prompt_id}"}
                return 200, {"ok": True, "prompt": detail, **detail}

            if len(segs) == 3 and method == "PUT":
                if not get_prompt_detail(prompt_id, db=self.db):
                    return 404, {"ok": False, "error": f"未找到提示词：{prompt_id}"}
                raw_custom = body.get("custom_text")
                if not isinstance(raw_custom, str) or not raw_custom.strip():
                    return 400, {"ok": False, "error": "缺少或为空的自定义提示词内容（custom_text）"}
                try:
                    detail = save_prompt_override(prompt_id, raw_custom, db=self.db)
                except PromptValidationError as pve:
                    return 400, {
                        "ok": False,
                        "error": str(pve),
                        "missing_placeholders": list(pve.missing_placeholders),
                    }
                except KeyError as ke:
                    return 404, {"ok": False, "error": str(ke)}
                except ValueError as ve:
                    return 400, {"ok": False, "error": str(ve)}
                return 200, {"ok": True, "prompt": detail, **detail}

            if len(segs) == 4 and segs[3] == "reset" and method == "POST":
                if not get_prompt_detail(prompt_id, db=self.db):
                    return 404, {"ok": False, "error": f"未找到提示词：{prompt_id}"}
                try:
                    detail = reset_prompt_override(prompt_id, db=self.db)
                except KeyError as ke:
                    return 404, {"ok": False, "error": str(ke)}
                except ValueError as ve:
                    return 400, {"ok": False, "error": str(ve)}
                return 200, {"ok": True, "prompt": detail, **detail}

            if len(segs) == 4 and segs[3] == "restore-prev" and method == "POST":
                if not get_prompt_detail(prompt_id, db=self.db):
                    return 404, {"ok": False, "error": f"未找到提示词：{prompt_id}"}
                try:
                    detail = restore_prev_prompt_override(prompt_id, db=self.db)
                except KeyError as ke:
                    return 404, {"ok": False, "error": str(ke)}
                except ValueError as ve:
                    return 400, {"ok": False, "error": str(ve)}
                return 200, {"ok": True, "prompt": detail, **detail}

        if method == "GET" and path == "/api/local-projects":
            return 200, {"ok": True, "local_projects": self.db.discover_local_project_folders()}

        # POST /api/settings
        if method == "POST" and path == "/api/settings":
            for k, v in body.items():
                if k in ("has_aa_api_key", "aa_api_key_masked"):
                    continue
                self.db.set_setting(k, v)
            return 200, {"ok": True, "settings": self._safe_settings()}

        # Softwares
        if method == "POST" and path == "/api/softwares/scan":
            loop = asyncio.get_running_loop()
            target_id = str(body.get("sw_id") or "").strip()
            if target_id:
                await loop.run_in_executor(None, self.registry.scan_single_software, target_id)
            else:
                await loop.run_in_executor(None, lambda: self.registry.scan_local_softwares(mode="manual"))
            return 200, {
                "ok": True,
                "softwares": self._softwares_with_members(),
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
                "new_models": dict(self.registry.last_new_models or {}),
                "disconnected": list(self.registry.last_disconnected_softwares or []),
                "settings": self._safe_settings(),
            }

        if method == "POST" and path == "/api/softwares/quota/refresh":
            loop = asyncio.get_running_loop()
            target_id = str(body.get("sw_id") or "").strip()
            await loop.run_in_executor(None, lambda: self.registry.refresh_quotas(sw_id=target_id))
            all_sw = self._softwares_with_members()
            for s in all_sw:
                if not target_id or s["id"] == target_id:
                    self.orch._emit_software_with_members(s["id"])
            return 200, {
                "ok": True,
                "softwares": all_sw,
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
            }

        if len(segs) == 4 and segs[1] == "softwares" and segs[3] == "quota-config" and method == "PATCH":
            from unitable.quota_tracker import clamp_reserve_floor_pct, evaluate_quota_view

            sw_id = segs[2]
            cur_sw = self.db.get_software(sw_id)
            if not cur_sw:
                return 404, {"ok": False, "error": "未找到对应软件"}
            q_cur = evaluate_quota_view(cur_sw.get("quota"))
            if not q_cur.get("supported") or q_cur.get("quota_kind") != "window_pct":
                return 400, {"ok": False, "error": "该软件暂不支持百分比额度保底设置"}
            if "reserve_floor_pct" not in body:
                return 400, {"ok": False, "error": "缺少保底预留百分比参数"}
            floor_pct = clamp_reserve_floor_pct(body.get("reserve_floor_pct"))
            q_next = dict(cur_sw.get("quota") or {})
            q_next["reserve_floor_pct"] = floor_pct
            self.db.update_software_config(sw_id, {"quota": evaluate_quota_view(q_next)})
            self.orch._emit_software_with_members(sw_id)
            all_sw = self._softwares_with_members()
            updated_sw = next((s for s in all_sw if s["id"] == sw_id), None)
            return 200, {
                "ok": True,
                "software": updated_sw,
                "softwares": all_sw,
            }

        if method == "POST" and path == "/api/softwares/probe-models":
            burl = str(body.get("base_url") or "").strip()
            akey = str(body.get("api_key") or "").strip()
            afmt = str(body.get("api_format") or "auto").strip()
            if not burl:
                return 400, {"ok": False, "error": "请先填写接口 Base URL"}
            loop = asyncio.get_running_loop()
            try:
                probed = await loop.run_in_executor(None, lambda: probe_openai_compatible_models(burl, akey, 5.0, api_format=afmt))
            except Exception as exc:
                return 400, {"ok": False, "error": f"拉取模型列表失败：{str(exc)[:120]}"}
            return 200, {"ok": True, "models": probed}

        if method == "GET" and path == "/api/softwares":
            return 200, {
                "ok": True,
                "softwares": self._softwares_with_members(),
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
            }

        if method == "POST" and path == "/api/softwares/manual":
            sw_id = body.get("id") or f"custom-{int(time.time())}"
            name = (body.get("name") or "自定义软件").strip()
            kind = str(body.get("kind") or "custom_cli").strip()
            base_url = str(body.get("base_url") or "").strip()
            api_format = str(body.get("api_format") or "auto").strip()
            target_url = str(body.get("target_url") or "").strip()
            browser_host = str(body.get("browser_host") or "chrome_daily_cdp").strip()
            cdp_port = int(body.get("cdp_port") or (9231 if kind == "web_browser" else 9228))
            api_key = str(body.get("api_key") or "").strip()
            raw_models = body.get("models")
            models: list[str] = []
            if isinstance(raw_models, list):
                models = [str(m).strip() for m in raw_models if str(m).strip()]
            elif isinstance(raw_models, str):
                models = [m.strip() for m in raw_models.split(",") if m.strip()]
            if not models and kind == "openai_api" and base_url:
                loop = asyncio.get_running_loop()
                try:
                    models = await loop.run_in_executor(None, lambda: probe_openai_compatible_models(base_url, api_key, 4.5, api_format=api_format))
                except Exception:
                    models = []
            if not models:
                models = ["web-generate"] if kind == "web_browser" else ["default"]
            extra_obj: dict[str, Any] = {"base_url": base_url, "api_key": api_key, "api_format": api_format}
            fmt_tag = "Claude 格式" if api_format == "anthropic" else ("OpenAI 兼容格式" if api_format == "openai" else "自动识别格式")
            detail_txt = f"直连推理接口（{fmt_tag} · 可用模型 {len(models)} 个）" if kind == "openai_api" else f"手动添加（可用模型 {len(models)} 个）"
            if kind == "web_browser":
                extra_obj.update(
                    {
                        "target_url": target_url or base_url or "https://labs.google/fx/tools/flow",
                        "browser_host": browser_host,
                        "available_hosts": ["chrome_daily_cdp", "local_chrome_cdp"],
                        "cdp_port": cdp_port,
                        "output_subdir": sw_id,
                    }
                )
                detail_txt = "已添加网页工具，生成文件将自动取回协作组"
            elif kind == "desktop_cdp":
                extra_obj.update({"cdp_port": cdp_port, "app_path": str(body.get("binary_path") or "").strip()})
                detail_txt = f"桌面软件聊天框连接（本地端口 {cdp_port}）"
            self.db.upsert_software(
                {
                    "id": sw_id,
                    "name": name,
                    "icon_text": name[:2].upper(),
                    "icon_bg": "#dcfce7" if kind == "web_browser" else "#f3e8ff",
                    "icon_fg": "#14532d" if kind == "web_browser" else "#6b21a8",
                    "kind": kind,
                    "binary_path": body.get("binary_path", ""),
                    "status": "connected" if kind in ("openai_api", "custom_cli") else "needs_login",
                    "status_detail": detail_txt,
                    "models": models,
                    "enabled_models": models,
                    "default_model": models[0],
                    "quota": {"supported": False},
                    "extra": extra_obj,
                }
            )
            if kind in ("web_browser", "desktop_cdp"):
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, self.registry.scan_single_software, sw_id)
            return 200, {
                "ok": True,
                "softwares": self._softwares_with_members(),
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
            }

        if len(segs) == 3 and segs[1] == "softwares":
            sw_id = segs[2]
            if method == "PATCH":
                if "preferred_mode" in body and body["preferred_mode"] in ("acp", "desktop_cdp", "pty_cli"):
                    body = {**body, "kind": body["preferred_mode"]}
                self.db.update_software_config(sw_id, body)
                if any(k in body for k in ("preferred_mode", "browser_host", "cdp_port", "target_url", "api_format", "base_url")):
                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(None, self.registry.scan_single_software, sw_id)
                return 200, {
                    "ok": True,
                    "softwares": self._softwares_with_members(),
                    "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
                }
            if method == "DELETE":
                m_action = query.get("member_action", "pause")
                affected = self.db.list_members(sw_id=sw_id)
                for m in affected:
                    if m_action == "remove" and not m.get("is_owner"):
                        self.orch.remove_group_member(m["group_id"], m["id"])
                    else:
                        self.db.update_member(m["id"], {"state": "paused", "action_text": "已暂停"})
                        self.orch.recompute_group_status(m["group_id"])
                self.registry.close_runners_for_software(sw_id)
                self.db.delete_software(sw_id)
                if sw_id in BUILTIN_SOFTWARE_LABELS:
                    self.db.dismiss_software(sw_id)
                cur_set = self.db.get_settings()
                if cur_set.get("butler_sw_id") == sw_id:
                    rem_conn = [s for s in self.db.list_softwares() if s["status"] == "connected"]
                    if rem_conn:
                        self.db.set_setting("butler_sw_id", rem_conn[0]["id"])
                        self.db.set_setting("butler_model", rem_conn[0]["default_model"])
                    else:
                        self.db.set_setting("butler_sw_id", "")
                return 200, {
                    "ok": True,
                    "softwares": self._softwares_with_members(),
                    "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
                    "settings": self._safe_settings(),
                }

        if len(segs) == 4 and segs[1] == "softwares" and segs[3] == "check" and method == "POST":
            sw_id = segs[2]
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self.registry.scan_single_software, sw_id)
            all_sw = self._softwares_with_members()
            checked = next((s for s in all_sw if s["id"] == sw_id), None)
            return 200, {
                "ok": True,
                "software": checked,
                "softwares": all_sw,
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
                "disconnected": list(self.registry.last_disconnected_softwares or []),
                "settings": self._safe_settings(),
            }

        if len(segs) == 4 and segs[1] == "softwares" and segs[3] == "restore" and method == "POST":
            sw_id = segs[2]
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self.registry.scan_single_software, sw_id)
            all_sw = self._softwares_with_members()
            restored = next((s for s in all_sw if s["id"] == sw_id), None)
            return 200, {
                "ok": True,
                "software": restored,
                "softwares": all_sw,
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
                "settings": self._safe_settings(),
            }

        if len(segs) == 4 and segs[1] == "softwares" and segs[3] == "dismiss-alert" and method == "POST":
            sw_id = segs[2]
            if sw_id == "all":
                for s in self.db.list_softwares():
                    if (s.get("extra") or {}).get("disconnected_alert"):
                        self.db.update_software_config(s["id"], {"dismiss_disconnect_alert": True})
            else:
                self.db.update_software_config(sw_id, {"dismiss_disconnect_alert": True})
            return 200, {
                "ok": True,
                "softwares": self._softwares_with_members(),
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
            }

        if len(segs) == 4 and segs[1] == "softwares" and segs[3] == "login" and method == "POST":
            sw_id = segs[2]
            sw = self.db.get_software(sw_id)
            hint = "请在对应软件客户端或终端完成登录后点击「测试并连接」。"
            if sw and sw.get("kind") in ("desktop_cdp", "web_browser", "pty_cli"):
                loop = asyncio.get_running_loop()
                launch_res = await loop.run_in_executor(None, self.registry.launch_or_connect_software, sw, "")
                hint = str(launch_res.get("note") or launch_res.get("error") or hint)
                return 200, {
                    "ok": bool(launch_res.get("ok", True)),
                    "hint": hint,
                    "softwares": self._softwares_with_members(),
                    "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
                }
            if sw_id == "deepseek":
                if _open_macos_app_if_available("DeepSeek Harness"):
                    hint = "已为你打开 DeepSeek Harness 桌面客户端，登录账号后点「测试并连接」即可连上。"
                else:
                    hint = "请手动打开 DeepSeek Harness 桌面客户端完成登录，然后点「测试并连接」。"
            elif sw_id == "codex":
                if _open_macos_app_if_available("ChatGPT"):
                    hint = "已为你打开 ChatGPT 客户端，登录完成后点「测试并连接」。"
                else:
                    hint = "请在终端运行 `codex login` 或打开 ChatGPT 客户端完成登录后点「测试并连接」。"
            elif sw_id == "workbuddy":
                if _open_macos_app_if_available("WorkBuddy"):
                    hint = "已尝试打开 WorkBuddy 桌面端；也可在终端配置 codebuddy 后点「测试并连接」。"
                else:
                    hint = "请手动打开 WorkBuddy 桌面端或在终端配置 codebuddy 后点「测试并连接」。"
            elif sw_id == "gemini-cli" and sw and sw.get("binary_path"):
                hint = "Gemini CLI 个人账号通道已停服，请在下方填入开发者 API 密钥后点「保存密钥并连接」（或直接使用 Antigravity）。"
            elif sw_id == "claude-code" and sw and sw.get("binary_path"):
                hint = f"请在终端运行 `{sw['binary_path']} auth login` 完成登录，或在下方直接填入密钥后点「保存密钥并连接」。"
            elif sw_id == "hermes" and sw and sw.get("binary_path"):
                hint = f"请在终端运行 `{sw['binary_path']} setup` 配置模型服务商后点「测试并连接」。"
            elif sw_id == "grok" and sw and sw.get("binary_path"):
                hint = f"请在终端运行 `{sw['binary_path']} login` 或在设置中填入 xAI 密钥后点「保存密钥并连接」。"
            return 200, {
                "ok": True,
                "hint": hint,
                "softwares": self._softwares_with_members(),
                "dismissed_softwares": self.registry.list_dismissed_builtin_softwares(),
            }

        # Global Butler
        if method == "POST" and path == "/api/butler/attachments":
            saved_items = self.workspace.save_butler_attachments(body.get("files") or [])
            skipped_local: list[dict[str, str]] = []
            raw_local_paths = body.get("local_paths") or []
            if isinstance(raw_local_paths, list) and raw_local_paths:
                imp = self.workspace.import_local_file_paths(raw_local_paths, group_id=None)
                saved_items.extend(imp.get("saved_items") or [])
                skipped_local = imp.get("skipped") or []
            return 200, {
                "ok": True,
                "saved_items": saved_items,
                "saved_paths": [x["rel_path"] for x in saved_items],
                "skipped": skipped_local,
            }

        if method == "POST" and path == "/api/butler/messages":
            text = (body.get("text") or "").strip()
            mode = body.get("mode", "chat")
            b_files = body.get("files") or []
            if mode == "chat" and not text and not b_files:
                return 400, {"ok": False, "error": "请输入想跟全局管家说的内容或添加附件"}
            is_async = bool(body.get("async") or body.get("queue_mode") or body.get("interrupt"))
            res = await self.orch.submit_butler_message(
                text or "请查看我附带的图片/文件并协助处理",
                mode=mode,
                files=b_files,
                interrupt=bool(body.get("interrupt")),
                queue_mode=bool(body.get("queue_mode")),
                wait_completion=not is_async,
            )
            return 200, res

        if method == "POST" and path == "/api/butler/interrupt":
            return 200, await self.orch.interrupt_butler()

        if len(segs) == 5 and segs[1] == "butler" and segs[2] == "messages" and segs[4] == "retry" and method == "POST":
            return 200, await self.orch.retry_butler_message(segs[3], reset_session=bool(body.get("reset_session")))

        if method == "POST" and path == "/api/butler/queue/reorder":
            return 200, self.orch.reorder_butler_queue(body.get("ordered_ids") or [])

        if len(segs) == 4 and segs[1] == "butler" and segs[2] == "queue" and method == "PATCH":
            return 200, self.orch.edit_butler_queue_item(segs[3], body.get("text") or "")

        if len(segs) == 5 and segs[1] == "butler" and segs[2] == "queue" and segs[4] == "remove" and method == "POST":
            return 200, self.orch.remove_butler_queue_item(segs[3])

        if len(segs) == 5 and segs[1] == "butler" and segs[2] == "queue" and segs[4] == "send-now" and method == "POST":
            return 200, await self.orch.send_butler_queue_item_now(segs[3])

        if method == "POST" and path == "/api/butler/score-card":
            msg = self.orch.trigger_butler_score_card()
            return 200, {"ok": True, "message": msg}

        if len(segs) == 4 and segs[1] == "butler" and segs[2] == "cards" and method == "POST":
            res = await self.orch.submit_butler_card_action(segs[3], body)
            return 200, res

        # Groups
        if method == "POST" and path == "/api/groups":
            if not isinstance(body, dict):
                return 400, {"ok": False, "error": "请求参数格式应为键值对象"}
            try:
                grp = await self.orch.create_group_with_onboarding(
                    name=(body.get("name") or "新协作组").strip(),
                    goal=(body.get("goal") or "").strip(),
                    folder_path=(body.get("folder_path") or "").strip(),
                    dispatch_mode=body.get("dispatch_mode", "plan"),
                    members_spec=body.get("members") or [],
                    created_from=body.get("created_from", "direct"),
                    default_reply_to=body.get("default_reply_to", "owner"),
                    summary_freq=body.get("summary_freq", "per_step"),
                    fallback_model=body.get("fallback_model", ""),
                    group_prompt=body.get("group_prompt", ""),
                )
            except ValueError as v_err:
                return 400, {"ok": False, "error": str(v_err)}
            return 201, {"ok": True, "group": self.orch._enrich_group_for_client(grp)}

        if method == "POST" and path == "/api/groups/reorder":
            self.db.reorder_groups(body.get("ordered_ids") or [])
            return 200, {"ok": True}

        if len(segs) >= 3 and segs[1] == "groups":
            gid = segs[2]
            grp = self.db.get_group(gid)
            if not grp:
                return 404, {"ok": False, "error": "未找到该协作组"}

            if len(segs) == 3 and method == "GET":
                self.db.update_group(gid, {"unread_count": 0})
                fresh = self.orch.recompute_group_status(gid) or grp
                return 200, {
                    "ok": True,
                    "group": self.orch._enrich_group_for_client(fresh),
                    "messages": self.db.list_messages(gid),
                    "files": self.workspace.list_workspace_files_and_tree(gid),
                }

            if len(segs) == 3 and method == "DELETE":
                del_folder = query.get("delete_folder", "0").strip().lower() in ("1", "true", "yes")
                if "delete_folder" in body:
                    del_folder = bool(body["delete_folder"])
                return 200, await self.orch.delete_group_completely(gid, delete_folder=del_folder)

            if len(segs) == 4 and segs[3] == "delete" and method == "POST":
                del_folder = bool(body.get("delete_folder", False))
                return 200, await self.orch.delete_group_completely(gid, delete_folder=del_folder)

            if len(segs) == 3 and method == "PATCH":
                if grp.get("archived") and body.get("archived") is not False:
                    return 400, {"ok": False, "error": "已归档协作组当前为只读状态，如需修改请先点顶部「恢复到活动列表」"}
                old_mode = grp.get("dispatch_mode")
                old_folder = grp.get("folder_path")
                folder_changed = False
                if "folder_path" in body and body["folder_path"]:
                    p_obj = pathlib.Path(body["folder_path"]).expanduser().resolve()
                    if self.workspace.is_protected_system_path(str(p_obj)):
                        return 400, {"ok": False, "error": "出于安全保护，不能把系统目录、用户主目录或凭据目录绑定为项目文件夹"}
                    if p_obj.exists() and not p_obj.is_dir():
                        return 400, {"ok": False, "error": "所填项目路径是一个文件而不是文件夹，请填写文件夹路径"}
                    p_obj.mkdir(parents=True, exist_ok=True)
                    fp = str(p_obj)
                    folder_changed = fp != old_folder
                    body["folder_path"] = fp
                    body["is_default_folder"] = False

                updated = self.db.update_group(gid, body)
                assert updated is not None
                if "owner_direct_contact_override" in body:
                    self.user_comm._emit_updated()

                if folder_changed:
                    self.workspace.ensure_public_log(updated["folder_path"], updated["name"], updated["goal"])
                    for gm in updated.get("members", []):
                        self.registry.close_runner(f"member:{gm['id']}")
                        self.db.update_member(gm["id"], {"ext_session_id": "", "synced_context": {}, "isolated_path": ""})
                        if gm.get("workspace_mode") == "isolated" and gm.get("perm") in ("write", "exec"):
                            self.workspace.ensure_member_workspace(updated, gm)
                    updated = self.db.get_group(gid) or updated
                    self.orch.emit("files_updated", {"group_id": gid, "files": self.workspace.list_workspace_files_and_tree(gid)})

                # Leave notice when switching dispatch_mode (`D-23`, `S02-v0.6` Ch 3.1)
                if "dispatch_mode" in body and body["dispatch_mode"] != old_mode:
                    mode_names = {"manual": "手动", "plan": "按计划执行", "decide": "代做常规决定", "full": "全自动"}
                    n_msg = self.db.add_message(
                        {
                            "group_id": gid,
                            "sender_id": "system",
                            "sender_name": "群通知",
                            "kind": "notice",
                            "text": f"自动调度档位已从「{mode_names.get(old_mode, old_mode)}」切换为「{mode_names.get(body['dispatch_mode'], body['dispatch_mode'])}」，从群主下一轮开始生效。",
                            "card": {
                                "card_kind": "notice",
                                "level": "important",
                                "summary": f"自动调度已切换为「{mode_names.get(body['dispatch_mode'], body['dispatch_mode'])}」（从下一轮生效，不影响成员文件权限）",
                                "detail": "",
                            },
                        }
                    )
                    self.orch._append_and_emit_message(updated, n_msg)

                # Leave notice & clear consensus hash when user edits plan or consensus (`U-16`)
                if ("plan" in body or "consensus" in body or "goal" in body) and body.get("_notify_change", True):
                    for m in updated.get("members", []):
                        self.db.update_member(m["id"], {"last_sent_consensus_hash": ""})
                    if body.get("_change_note"):
                        c_msg = self.db.add_message(
                            {
                                "group_id": gid,
                                "sender_id": "system",
                                "sender_name": "群通知",
                                "kind": "notice",
                                "text": str(body["_change_note"]),
                                "card": {
                                    "card_kind": "notice",
                                    "level": "info",
                                    "summary": str(body["_change_note"]),
                                    "detail": "群主与相关成员将在下一轮收到更新后的规划与本组共识。",
                                },
                            }
                        )
                        self.orch._append_and_emit_message(updated, c_msg)

                # Archive consolidation hook (`S14-v0.2` Ch 5.2): distill durable outcomes into Project Wiki on group archive
                if body.get("archived") is True and not grp.get("archived") and should_enable_project_wiki(updated):
                    try:
                        await self.orch.run_project_wiki_consolidation(
                            group_id=gid,
                            trigger="group_archive",
                            mode="fast",
                            force=False,
                        )
                    except Exception as exc:
                        self.db.log_diagnostic("协作组归档触发项目百科整理异常", str(exc), group_id=gid, level="warn")

                recomp = self.orch.recompute_group_status(gid) or updated
                return 200, {"ok": True, "group": self.orch._enrich_group_for_client(recomp)}

            if len(segs) == 4 and segs[3] == "pause-all" and method == "POST":
                return 200, await self.orch.pause_or_resume_all(gid, bool(body.get("pause", True)))

            if len(segs) == 4 and segs[3] == "open-finder" and method == "POST":
                ok_open, err_open = _open_in_os_file_manager(str(grp.get("folder_path") or ""))
                if not ok_open:
                    return 400, {"ok": False, "error": err_open or "无法打开系统文件管理器"}
                return 200, {"ok": True}

            if len(segs) == 4 and segs[3] == "open-browser" and method == "POST":
                rel_req = str(body.get("path") or body.get("rel_path") or "").strip()
                folder_p = str(grp.get("folder_path") or "")
                target_file, err_res = _resolve_workspace_html_file(folder_p, rel_req)
                if not target_file:
                    return 400, {"ok": False, "error": err_res or "未找到可打开的 HTML 文件"}
                ok_open, err_open = _open_html_in_os_browser(target_file)
                if not ok_open:
                    return 500, {"ok": False, "error": err_open or "无法用浏览器打开该文件"}
                rel_norm = target_file.relative_to(pathlib.Path(folder_p).expanduser().resolve()).as_posix()
                return 200, {"ok": True, "rel_path": rel_norm, "url": target_file.as_uri()}

            if len(segs) == 4 and segs[3] == "export" and method == "GET":
                msgs = self.db.list_messages(gid)
                md_lines = [
                    f"# 协作组导出记录：{grp['name']}",
                    f"- 导出时间：{now_iso()}",
                    f"- 本协作组主目标：{grp['goal']}",
                    f"- 项目文件夹：{grp['folder_path']}",
                    "\n## 当前任务规划",
                ]
                for i, s in enumerate(grp.get("plan") or [], 1):
                    md_lines.append(f"{i}. [{s.get('status')}] {s.get('title')}（负责人：{s.get('owner')}，依据：{s.get('evidence') or '无'}）")
                md_lines.append("\n## 本组共识")
                for c in grp.get("consensus") or []:
                    md_lines.append(f"- {c}")
                md_lines.append("\n## 群聊完整记录")
                for m in msgs:
                    md_lines.append(f"\n### #{m['msg_no']} {m['sender_name']} · {m['time_str']}\n{m['text']}")
                return 200, {"ok": True, "filename": f"{grp['name']}-导出记录.md", "markdown": "\n".join(md_lines)}

            # Group Members
            if len(segs) == 4 and segs[3] == "members" and method == "POST":
                if grp.get("archived"):
                    return 400, {"ok": False, "error": "已归档协作组当前为只读状态"}
                return 200, await self.orch.add_member_mid_group(gid, body)

            if len(segs) == 5 and segs[3] == "members" and method == "DELETE":
                if grp.get("archived"):
                    return 400, {"ok": False, "error": "已归档协作组当前为只读状态"}
                return 200, self.orch.remove_group_member(gid, segs[4])

            # AI Drafter Skills & External File Attachment Upload (`D-36, D-37, P-06`)
            if len(segs) == 4 and segs[3] == "ai-draft-member" and method == "POST":
                if grp.get("archived"):
                    return 400, {"ok": False, "error": "已归档协作组当前为只读状态"}
                return 200, await self.orch.ai_draft_member(gid, str(body.get("instruction") or ""))

            if len(segs) == 4 and segs[3] == "ai-draft-step" and method == "POST":
                if grp.get("archived"):
                    return 400, {"ok": False, "error": "已归档协作组当前为只读状态"}
                return 200, await self.orch.ai_draft_step(
                    gid,
                    str(body.get("drafter_member_id") or ""),
                    str(body.get("instruction") or ""),
                    body.get("current_draft") if isinstance(body.get("current_draft"), dict) else None,
                )

            if len(segs) == 4 and segs[3] == "attachments" and method == "POST":
                if grp.get("archived"):
                    return 400, {"ok": False, "error": "已归档协作组当前为只读状态"}
                saved_items = self.workspace.save_uploaded_attachments_with_meta(gid, body.get("files") or [])
                skipped_local: list[dict[str, str]] = []
                raw_local_paths = body.get("local_paths") or []
                if isinstance(raw_local_paths, list) and raw_local_paths:
                    imp = self.workspace.import_local_file_paths(raw_local_paths, group_id=gid)
                    saved_items.extend(imp.get("saved_items") or [])
                    skipped_local = imp.get("skipped") or []
                saved_rels = [x["rel_path"] for x in saved_items]
                if saved_items:
                    self.orch.emit("files_updated", {"group_id": gid, "files": self.workspace.list_workspace_files_and_tree(gid)})
                return 200, {
                    "ok": True,
                    "saved_paths": saved_rels,
                    "saved_items": saved_items,
                    "skipped": skipped_local,
                }

            # Group Messages & Queue Controls
            if len(segs) == 4 and segs[3] == "messages" and method == "POST":
                res = await self.orch.send_user_message(
                    group_id=gid,
                    text=(body.get("text") or "").strip(),
                    quote=body.get("quote"),
                    annotations=body.get("annotations"),
                    forwarded_msg_nos=body.get("forwarded_msg_nos"),
                    explicit_targets=body.get("explicit_targets"),
                    interrupt=bool(body.get("interrupt", False)),
                    queue_mode=bool(body.get("queue_mode", False)),
                    files=body.get("files"),
                )
                return 200, res

            if len(segs) == 5 and segs[3] == "queue" and segs[4] == "reorder" and method == "POST":
                return 200, self.orch.reorder_composer_queue(gid, body.get("ordered_ids") or [])

            if len(segs) == 5 and segs[3] == "queue" and method == "PATCH":
                q_id = segs[4]
                return 200, self.orch.update_composer_queue_item(gid, body.get("member_id", ""), q_id, body)

            if len(segs) == 6 and segs[3] == "queue" and method == "POST":
                q_id, sub_q = segs[4], segs[5]
                mem_id = body.get("member_id", "")
                if sub_q == "remove":
                    return 200, self.orch.remove_composer_queue_item(gid, mem_id, q_id)
                if sub_q == "send-now":
                    return 200, await self.orch.send_composer_queue_item_now(gid, mem_id, q_id)

            if len(segs) == 6 and segs[3] == "messages" and method == "POST":
                msg_id, sub_act = segs[4], segs[5]
                if sub_act == "withdraw":
                    return 200, self.orch.withdraw_queued_message(gid, msg_id, body.get("member_id", ""))
                if sub_act == "promote-interrupt":
                    return 200, await self.orch.promote_queued_to_interrupt(gid, msg_id, body.get("member_id", ""))
                if sub_act == "reroute":
                    return 200, await self.orch.reroute_queued_message(gid, msg_id, body.get("from_member_id", ""), body.get("to_member_id", ""))
                if sub_act == "retry":
                    return 200, await self.orch.retry_member_message(
                        gid, msg_id, reset_session=bool(body.get("reset_session", False))
                    )
                if sub_act == "dislike-memory":
                    return 200, self.orch.record_message_dislike_memory(
                        gid, msg_id, str(body.get("reason") or "")
                    )

            # Group Cards (`opening_card`, `add_member_card`, `propose_member_card`, `propose_step_card`, `disagree_card`, `pref_vote`)
            if len(segs) == 5 and segs[3] == "cards" and method == "POST":
                msg_id = segs[4]
                ck = body.get("card_kind")
                if ck == "opening_card":
                    return 200, await self.orch.apply_opening_confirmation(gid, msg_id, body)
                if ck == "add_member_card":
                    return 200, self.orch.confirm_add_member_card(gid, msg_id, body)
                if ck == "propose_member_card":
                    return 200, await self.orch.confirm_propose_member_card(gid, msg_id, body)
                if ck == "propose_step_card":
                    return 200, self.orch.confirm_propose_step_card(gid, msg_id, body)
                if ck == "disagree_card":
                    return 200, await self.orch.resolve_disagree_card(gid, msg_id, body.get("selected_id", "A"), body.get("note", ""))
                if ck == "pref_vote":
                    return 200, self.orch.vote_preference_observation(gid, msg_id, bool(body.get("accept", True)))
                if ck in (
                    "choice_card",
                    "form_card",
                    "checklist_card",
                    "matrix_card",
                    "rating_card",
                    "external_send_card",
                    "action_confirm_card",
                    "diff_review_card",
                    "resource_picker_card",
                    "data_view_card",
                    "plan_card",
                ):
                    return 200, await self.orch.submit_widget_card(gid, msg_id, body)

            # Universal Declarative Widget Submission (`S08-v0.1`)
            if len(segs) == 5 and segs[3] == "widgets" and method == "POST":
                return 200, await self.orch.submit_widget_card(gid, segs[4], body)

            # Command Approval (`U-17` & `v4.0` concurrent request_id queue)
            if len(segs) == 4 and segs[3] == "approval" and method == "POST":
                return 200, self.orch.resolve_command_approval(
                    gid,
                    bool(body.get("allow", False)),
                    body.get("note", ""),
                    approval_id=str(body.get("approval_id") or ""),
                )

            # Quick Collaboration Buttons (`[分别出方案，再帮我比]` / `[按这个方向做出来]` / `[找另一位帮我核对一遍]`)
            if len(segs) == 4 and segs[3] == "quick-collab" and method == "POST":
                res_qc = await self.orch.run_quick_collab_action(
                    gid,
                    action_kind=str(body.get("action_kind") or "execute_direction"),
                    prompt_text=str(body.get("prompt_text") or ""),
                    member_names=body.get("member_names"),
                    target_rel_path=str(body.get("target_rel_path") or ""),
                    pre_edit_readonly=body.get("pre_edit_readonly"),
                    timeout_sec=int(body.get("timeout_sec") or 180),
                )
                return (200 if res_qc.get("ok") else 400), res_qc

            # Matter Ledger & 4-Tier Deliverable Status (`S02-v1.6` Ch 10.3)
            if len(segs) == 4 and segs[3] == "ledger" and method == "POST":
                return 200, self.orch.update_matter_ledger(gid, body)

            if len(segs) == 4 and segs[3] == "deliverables" and method == "POST":
                res_dlv = self.orch.update_deliverable_status(
                    gid,
                    str(body.get("id") or body.get("rel_path") or ""),
                    str(body.get("trust_status") or "accepted"),
                    note=str(body.get("note") or ""),
                )
                return (200 if res_dlv.get("ok") else 400), res_dlv

            # Shared 3-Level Task Plan & Unassigned Backlog (`Phase 2`)
            if len(segs) == 4 and segs[3] == "plan" and method == "GET":
                return 200, self.orch.get_group_plan_payload(gid)

            if len(segs) == 5 and segs[3] == "plan" and segs[4] == "items" and method == "POST":
                res_pi = self.orch.create_plan_item_api(gid, body)
                return (200 if res_pi.get("ok") else 400), res_pi

            if len(segs) == 6 and segs[3] == "plan" and segs[4] == "items":
                iid = segs[5]
                if method == "PATCH":
                    res_pu = self.orch.update_plan_item_api(gid, iid, body, reason=str(body.get("reason") or ""))
                    return (200 if res_pu.get("ok") else 400), res_pu
                if method == "DELETE":
                    res_pd = self.orch.delete_plan_item_api(gid, iid)
                    return (200 if res_pd.get("ok") else 400), res_pd

            if len(segs) == 7 and segs[3] == "plan" and segs[4] == "items" and segs[6] == "promote" and method == "POST":
                res_pr = self.orch.promote_backlog_item_api(gid, segs[5], body)
                return (200 if res_pr.get("ok") else 400), res_pr

            if len(segs) == 7 and segs[3] == "plan" and segs[4] == "items" and segs[6] == "review-change" and method == "POST":
                res_rv = self.orch.review_plan_change_api(
                    gid,
                    segs[5],
                    decision=str(body.get("decision") or "approve"),
                    note=str(body.get("note") or ""),
                )
                return (200 if res_rv.get("ok") else 400), res_rv

            if len(segs) == 5 and segs[3] == "plan" and segs[4] == "revisions" and method == "GET":
                iid_f = str(query.get("item_id") or "").strip()
                return 200, {"ok": True, "revisions": self.db.list_plan_revisions(gid, item_id=iid_f, limit=80)}

            if len(segs) == 7 and segs[3] == "plan" and segs[4] == "revisions" and segs[6] == "rollback" and method == "POST":
                res_rb = self.orch.rollback_plan_revision_api(gid, segs[5])
                return (200 if res_rb.get("ok") else 400), res_rb

            # Continuous Follow-ups (`S03-v1.1` Ch 12)
            if len(segs) == 4 and segs[3] == "followups" and method == "GET":
                return 200, {"ok": True, "followups": self.db.list_followups(gid)}

            if len(segs) == 4 and segs[3] == "followups" and method == "POST":
                grp_f = self.db.get_group(gid)
                if not grp_f:
                    return 404, {"ok": False, "error": "未找到协作组"}
                mems_f = grp_f.get("members") or []
                req_mid = str(body.get("member_id") or "")
                picked_m = next((x for x in mems_f if x["id"] == req_mid), None) or (mems_f[0] if mems_f else None)
                if not picked_m:
                    return 400, {"ok": False, "error": "本组暂无可用成员"}
                ok_f, err_f, norm_f = validate_followup_spec(body, member_perm=picked_m.get("perm", "read"))
                if not ok_f:
                    return 400, {"ok": False, "error": err_f}
                created_f = self.db.create_followup(
                    {
                        "group_id": gid,
                        "member_id": picked_m["id"],
                        "member_name": picked_m["name"],
                        **norm_f,
                    }
                )
                upd_gf = self.orch.recompute_group_status(gid)
                return 200, {"ok": True, "followup": created_f, "group": self.orch._enrich_group_for_client(upd_gf) if upd_gf else None}

            if len(segs) == 5 and segs[3] == "followups" and method == "PATCH":
                return 200, self.orch.manage_followup_item(gid, segs[4], str(body.get("action") or "pause"))

            # Phase 3: Quota-Aware Unattended Auto-Continue (`/持续完成` & `/停止持续完成`)
            if len(segs) == 5 and segs[3] == "auto-continue" and segs[4] == "propose" and method == "POST":
                res_ac = self.orch.propose_auto_continue_card(
                    gid,
                    initiated_by_name=str(body.get("initiated_by") or "我"),
                    reason=str(body.get("reason") or ""),
                    default_reserve_pct=body.get("reserve_floor_pct", 15),
                )
                return (200 if res_ac.get("ok") else 400), res_ac

            if len(segs) == 5 and segs[3] == "auto-continue" and segs[4] == "stop" and method == "POST":
                res_st = self.orch.stop_auto_continue(gid, reason=str(body.get("reason") or "已由你手动停止无人值守续跑"))
                return (200 if res_st.get("ok") else 400), res_st

            # Undo Auto-Decision (`S03` Ch 8)
            if len(segs) == 5 and segs[3] == "undo-preview" and method == "GET":
                return 200, self.orch.preview_undo_decision(gid, segs[4])

            if len(segs) == 5 and segs[3] == "undo-execute" and method == "POST":
                return 200, self.orch.execute_undo_decision(gid, segs[4], body.get("rollback_paths") or [])

            # Files, Tree, Diff & Restore (`U-15`)
            if len(segs) == 4 and segs[3] == "files" and method == "GET":
                return 200, {"ok": True, "files": self.workspace.list_workspace_files_and_tree(gid)}

            if len(segs) == 4 and segs[3] == "file-content" and method == "GET":
                return 200, self.workspace.read_workspace_file(gid, query.get("path", ""))

            if len(segs) == 4 and segs[3] == "file-content" and method == "PUT":
                res = self.workspace.write_workspace_markdown_file(
                    gid,
                    str(body.get("path") or ""),
                    str(body.get("content") if body.get("content") is not None else ""),
                    expected_sha256=str(body.get("expected_sha256") or ""),
                    force=bool(body.get("force", False)),
                    merge_recent_user_snapshot=bool(body.get("auto_save", False)),
                )
                if res.get("ok"):
                    files_data = self.workspace.list_workspace_files_and_tree(gid)
                    if not res.get("unchanged"):
                        self.orch.emit(
                            "files_updated",
                            {
                                "group_id": gid,
                                "files": files_data,
                                "saved_by_user": True,
                                "rel_path": res.get("rel_path", ""),
                                "content_sha256": (res.get("file") or {}).get("content_sha256", ""),
                            },
                        )
                    res["files"] = files_data
                    return 200, res
                if res.get("needs_confirm"):
                    return 200, res
                return 400, res

            if len(segs) == 4 and segs[3] == "file-restore" and method == "POST":
                snap_id = str(body.get("snapshot_id", "") or "")
                snaps_before = self.db.list_file_snapshots(gid)
                target_snap = next((sn for sn in snaps_before if sn.get("id") == snap_id), None)
                res = self.workspace.restore_snapshot(gid, snap_id, force=bool(body.get("force", False)))
                if res.get("ok"):
                    self.orch.emit("files_updated", {"group_id": gid, "files": self.workspace.list_workspace_files_and_tree(gid)})
                    if target_snap and target_snap.get("member_id"):
                        sm = self.db.get_member(str(target_snap["member_id"]))
                        if sm:
                            self.orch.record_subtle_model_feedback(
                                sw_id=sm.get("sw_id", ""),
                                model_id=sm.get("model", ""),
                                effort=sm.get("effort", ""),
                                role_kind=sm.get("role_kind", "worker"),
                                role_title=sm.get("role_title", ""),
                                text=str(target_snap.get("rel_path") or ""),
                                signal_type="file_rollback",
                                group_id=gid,
                                msg_no=int(target_snap.get("msg_no") or 0),
                                note=f"恢复修改前版本：{target_snap.get('rel_path', '')}",
                            )
                return 200, res

            # Phase-2 Platform Tools: Multi-File Checkpoints, Offline Doc Extractor, Calc & Layered Memory (`S15-v0.2`)
            if len(segs) == 4 and segs[3] == "checkpoints" and method == "GET":
                grp_c = self.db.get_group(gid)
                if not grp_c:
                    return 404, {"ok": False, "error": "未找到协作组"}
                folder_c = str(grp_c.get("folder_path") or "").strip()
                if not folder_c:
                    return 200, {"ok": True, "checkpoints": []}
                return 200, {"ok": True, "checkpoints": list_workspace_checkpoints(folder_c)}

            if len(segs) == 4 and segs[3] == "checkpoints" and method == "POST":
                grp_c = self.db.get_group(gid)
                if not grp_c:
                    return 404, {"ok": False, "error": "未找到协作组"}
                folder_c = str(grp_c.get("folder_path") or "").strip()
                if not folder_c:
                    return 400, {"ok": False, "error": "当前协作组未绑定项目文件夹，无法创建安全快照。"}
                try:
                    raw_paths = body.get("paths") or body.get("rel_paths") or None
                    ckpt = create_workspace_checkpoint(
                        folder_c,
                        label=str(body.get("label") or "手动安全快照"),
                        rel_paths=raw_paths if isinstance(raw_paths, list) else None,
                        actor=str(body.get("actor") or "user"),
                    )
                    return 200, {"ok": True, "checkpoint": ckpt}
                except ValueError as exc:
                    return 400, {"ok": False, "error": str(exc)}

            if len(segs) == 6 and segs[3] == "checkpoints" and segs[5] == "restore" and method == "POST":
                grp_c = self.db.get_group(gid)
                if not grp_c:
                    return 404, {"ok": False, "error": "未找到协作组"}
                if grp_c.get("archived"):
                    return 400, {"ok": False, "error": "已归档协作组当前为只读状态。"}
                folder_c = str(grp_c.get("folder_path") or "").strip()
                if not folder_c:
                    return 400, {"ok": False, "error": "当前协作组未绑定项目文件夹。"}
                ckpt_id = segs[4]
                try:
                    res_r = restore_workspace_checkpoint(
                        folder_c,
                        ckpt_id,
                        actor=str(body.get("actor") or "user"),
                        create_safety_backup=bool(body.get("create_safety_backup", True)),
                    )
                except ValueError as exc:
                    return 400, {"ok": False, "error": str(exc)}
                self.orch.emit("files_updated", {"group_id": gid, "files": self.workspace.list_workspace_files_and_tree(gid)})
                card_msg_id = str(body.get("msg_id") or "").strip()
                if card_msg_id:
                    cm = self.db.get_message(card_msg_id)
                    if cm and isinstance(cm.get("card"), dict) and cm["card"].get("card_kind") == "snapshot_card":
                        c_upd = dict(cm["card"])
                        c_upd["restored_at"] = res_r["restored_at"]
                        c_upd["backup_checkpoint_id"] = res_r.get("backup_checkpoint_id") or ""
                        upd_m = self.db.update_message(card_msg_id, {"card": c_upd})
                        if upd_m:
                            self.orch.emit("message_updated", {"group_id": gid, "message": upd_m})
                bk_hint = f"（恢复前已自动备份至 {res_r['backup_checkpoint_id']}）" if res_r.get("backup_checkpoint_id") else ""
                n_txt = f"已将工作区恢复至安全快照「{res_r['label']}」，共还原 {res_r['restored_count']} 个文件{bk_hint}。"
                n_msg = self.db.add_message(
                    {
                        "group_id": gid,
                        "sender_id": "system",
                        "sender_name": "安全快照回滚",
                        "kind": "notice",
                        "text": n_txt,
                        "card": {"card_kind": "notice", "level": "important", "summary": n_txt, "detail": "、".join(res_r["restored_files"][:20])},
                    }
                )
                self.orch._append_and_emit_message(grp_c, n_msg)
                return 200, res_r

            if len(segs) == 5 and segs[3] == "tools" and segs[4] == "extract-doc" and method == "POST":
                grp_t = self.db.get_group(gid)
                if not grp_t:
                    return 404, {"ok": False, "error": "未找到协作组"}
                folder_t = str(grp_t.get("folder_path") or "").strip()
                if not folder_t:
                    return 400, {"ok": False, "error": "当前协作组未绑定项目文件夹。"}
                try:
                    doc_res = extract_workspace_document(
                        folder_t,
                        str(body.get("rel_path") or body.get("path") or ""),
                        sheet=str(body.get("sheet") or ""),
                        start=int(body.get("start") or 0),
                        limit=int(body.get("limit") or 80),
                    )
                    return 200, doc_res
                except ValueError as exc:
                    return 400, {"ok": False, "error": str(exc)}

            if len(segs) == 5 and segs[3] == "tools" and segs[4] == "calc" and method == "POST":
                grp_t = self.db.get_group(gid)
                if not grp_t:
                    return 404, {"ok": False, "error": "未找到协作组"}
                try:
                    rel_p = str(body.get("rel_path") or "").strip()
                    col_k = str(body.get("column") or "").strip()
                    if rel_p and col_k:
                        folder_t = str(grp_t.get("folder_path") or "").strip()
                        if not folder_t:
                            return 400, {"ok": False, "error": "当前协作组未绑定项目文件夹。"}
                        return 200, summarize_table_column(folder_t, rel_p, col_k, sheet=str(body.get("sheet") or ""))
                    return 200, safe_evaluate_calc(str(body.get("expr") or ""))
                except Exception as exc:
                    return 400, {"ok": False, "error": str(exc)}

            if len(segs) == 5 and segs[3] == "tools" and segs[4] == "search-memory" and method == "GET":
                grp_t = self.db.get_group(gid)
                if not grp_t:
                    return 404, {"ok": False, "error": "未找到协作组"}
                try:
                    mem_res = search_layered_memory(
                        db=self.db,
                        workspace_root=str(grp_t.get("folder_path") or ""),
                        group_id=gid,
                        query=str(query.get("q") or query.get("query") or ""),
                        scope=str(query.get("scope") or "all"),
                        limit=int(query.get("limit") or 15),
                    )
                    return 200, mem_res
                except ValueError as exc:
                    return 400, {"ok": False, "error": str(exc)}

            if len(segs) == 5 and segs[3] == "tools" and segs[4] == "record-memory" and method == "POST":
                grp_t = self.db.get_group(gid)
                if not grp_t:
                    return 404, {"ok": False, "error": "未找到协作组"}
                try:
                    rec_res = record_memory_note(
                        db=self.db,
                        workspace_root=str(grp_t.get("folder_path") or ""),
                        group_id=gid,
                        scope=str(body.get("scope") or "project"),
                        category=str(body.get("category") or "note"),
                        text=str(body.get("text") or ""),
                        msg_no=int(body.get("msg_no") or 0),
                        actor=str(body.get("actor") or "user"),
                    )
                    return 200, rec_res
                except ValueError as exc:
                    return 400, {"ok": False, "error": str(exc)}

            # Project Wiki & Finding Aid APIs (`S14-v0.3` Ch 3 & Ch 5)
            if len(segs) >= 4 and segs[3] == "wiki":
                grp_w = self.db.get_group(gid)
                if not grp_w:
                    return 404, {"ok": False, "error": "未找到协作组"}
                max_lines = int(self.db.get_settings().get("dream_max_index_lines") or 150)
                if len(segs) == 5 and segs[4] == "enable" and method == "POST":
                    res_en = await self.orch.run_project_wiki_consolidation(
                        workspace_root=str(grp_w["folder_path"]),
                        trigger="manual_enable",
                        mode="fast",
                        force=True,
                    )
                    refreshed_w = self.db.get_group(gid) or grp_w
                    self.orch.emit("group_updated", {"group": self.orch._enrich_group_for_client(refreshed_w)})
                    ov_en = res_en.get("overview") or ProjectWikiStore(str(refreshed_w["folder_path"])).get_overview(max_index_lines=max_lines)
                    return 200, {"ok": True, **ov_en}
                if not should_enable_project_wiki(grp_w):
                    return 200, {
                        "ok": True,
                        "enabled": False,
                        "initialized": False,
                        "reason": "当前协作组为纯临时问答且尚无项目文件或规划，默认收起项目百科。",
                    }
                store = ProjectWikiStore(str(grp_w["folder_path"]))

                if len(segs) == 4 and method == "GET":
                    return 200, {"ok": True, **store.get_overview(max_index_lines=max_lines)}

                if len(segs) == 5 and segs[4] == "page" and method == "GET":
                    rel_p = str(query.get("path") or "INDEX.md").strip()
                    try:
                        return 200, {"ok": True, **store.read_page(rel_p)}
                    except (FileNotFoundError, PermissionError, ValueError) as exc:
                        return 400, {"ok": False, "error": str(exc)}

                if len(segs) == 5 and segs[4] == "page" and method == "PUT":
                    rel_p = str(body.get("path") or "INDEX.md").strip()
                    content = str(body.get("content") or "")
                    summary = str(body.get("summary") or "手动编辑项目百科")
                    try:
                        ov = store.write_page(rel_p, content, summary=summary, create_snap=True)
                        return 200, {"ok": True, "overview": ov}
                    except (PermissionError, ValueError) as exc:
                        return 400, {"ok": False, "error": str(exc)}

                if len(segs) == 5 and segs[4] == "consolidate" and method == "POST":
                    mode_c = "deep" if str(body.get("mode") or "fast") == "deep" else "fast"
                    force_c = bool(body.get("force", True))
                    res_c = await self.orch.run_project_wiki_consolidation(
                        group_id=gid,
                        trigger="manual",
                        mode=mode_c,
                        force=force_c,
                    )
                    return (200 if res_c.get("ok") else 400), res_c

                if len(segs) == 5 and segs[4] == "restore" and method == "POST":
                    snap_id = str(body.get("snapshot_id") or "").strip()
                    try:
                        ov = store.restore_snapshot(snap_id)
                        return 200, {"ok": True, "overview": ov}
                    except (FileNotFoundError, ValueError) as exc:
                        return 400, {"ok": False, "error": str(exc)}

                if len(segs) == 5 and segs[4] == "resolve-conflict" and method == "POST":
                    cid = str(body.get("conflict_id") or "").strip()
                    opt = str(body.get("chosen_option") or "a").strip()
                    custom_res = str(body.get("custom_resolution") or "").strip()
                    try:
                        ov = store.resolve_conflict(cid, opt, custom_resolution=custom_res)
                        return 200, {"ok": True, "overview": ov}
                    except KeyError as exc:
                        return 404, {"ok": False, "error": str(exc)}

                if len(segs) == 5 and segs[4] == "export-agents-md" and method == "POST":
                    prefs = self.db.get_current_preferences()
                    idx_md = store.index_path.read_text(encoding="utf-8", errors="replace") if store.exists() else ""
                    proj_name = pathlib.Path(str(grp_w["folder_path"])).name
                    md_out = export_agents_md_content(prefs, project_wiki_index_md=idx_md, project_name=proj_name)
                    written_path = ""
                    if bool(body.get("write_to_project", False)):
                        target_ag = pathlib.Path(str(grp_w["folder_path"])).expanduser().resolve() / "AGENTS.md"
                        target_ag.write_text(md_out, encoding="utf-8")
                        written_path = str(target_ag)
                    return 200, {"ok": True, "markdown": md_out, "written_path": written_path}

            # Phase-2: Isolated Workspace Merge & Conflict Resolution (`D-34`)
            if len(segs) == 4 and segs[3] == "copy-merge" and method == "POST":
                target_mid = body.get("member_id", "")
                rel_paths = body.get("rel_paths")
                resolution = body.get("resolution", "only_clean")
                msgs = self.db.list_messages(gid)
                last_no = msgs[-1]["msg_no"] if msgs else 0
                m_res = self.workspace.merge_isolated_copy(
                    gid, target_mid, rel_paths=rel_paths, resolution=resolution, msg_no=last_no
                )
                if m_res.get("ok"):
                    mem_obj = self.db.get_member(target_mid)
                    grp_obj = self.db.get_group(gid)
                    if grp_obj and mem_obj and m_res.get("merged"):
                        merged_cnt = len(m_res["merged"])
                        n_msg = self.db.add_message(
                            {
                                "group_id": gid,
                                "sender_id": "system",
                                "sender_name": "副本合并",
                                "kind": "notice",
                                "text": f"已将 {mem_obj['name']} 独立工作副本中的 {merged_cnt} 个文件合并回主项目文件夹：{', '.join(m_res['merged'])}。",
                                "card": {
                                    "card_kind": "notice",
                                    "level": "info",
                                    "summary": f"已合并 {mem_obj['name']} 的独立副本（{merged_cnt} 个文件）",
                                    "detail": "合并前已自动保存主目录文件快照，如需回退可在文件阅读区点「恢复修改前版本」。",
                                },
                            }
                        )
                        self.orch._append_and_emit_message(grp_obj, n_msg)
                    files_payload = self.workspace.list_workspace_files_and_tree(gid)
                    self.orch.emit("files_updated", {"group_id": gid, "files": files_payload})
                    upd_g = self.orch.recompute_group_status(gid)
                    m_res["files"] = files_payload
                    m_res["group"] = self.orch._enrich_group_for_client(upd_g) if upd_g else None
                return 200, m_res

            # Phase-2: Project Manager Board Refresh (`D-35`)
            if len(segs) == 4 and segs[3] == "pm-refresh" and method == "POST":
                return 200, await self.orch.request_pm_board_refresh(gid)

            # Corner Debug/Demo Event Injector (`U-01`, `D-47` Debug-Mode Only)
            if len(segs) == 4 and segs[3] == "demo-event" and method == "POST":
                if not self._debug_mode:
                    return 403, {"ok": False, "error": "仅在调试模式下允许触发演示事件"}
                return 200, await self._inject_demo_event(gid, body.get("scenario", ""))

        # Member Settings & Full Dialog History (`D-08`, `S02-v0.6` Ch 3.3)
        if len(segs) >= 3 and segs[1] == "members":
            mid = segs[2]
            m = self.db.get_member(mid)
            if not m:
                return 404, {"ok": False, "error": "未找到该成员"}

            if len(segs) == 3 and method == "PATCH":
                grp_check = self.db.get_group(m["group_id"])
                if grp_check and grp_check.get("archived"):
                    return 400, {"ok": False, "error": "已归档协作组当前为只读状态"}
                body = dict(body)
                body.pop("is_owner", None)  # Owner identity cannot be flipped via generic member patch
                if "checklists" in body and isinstance(body["checklists"], list):
                    eff_sw_chk = self.db.get_software(body.get("sw_id") or m["sw_id"])
                    all_chk_map = {
                        c["id"]: c
                        for c in (list(BUILTIN_CHECKLISTS) + self.db.list_custom_assets("checklist"))
                    }
                    for cid in body["checklists"]:
                        cobj = all_chk_map.get(str(cid))
                        if cobj:
                            ok_c, err_c = validate_checklist_compatibility(eff_sw_chk, cobj.get("required_capabilities"))
                            if not ok_c:
                                return 400, {"ok": False, "error": err_c}
                perm_order = {"read": 0, "write": 1, "exec": 2}
                if "perm" in body and perm_order.get(body["perm"], 0) < perm_order.get(m["perm"], 0) and m["state"] in ("running", "waiting_write"):
                    # S03 Ch 5.3: Lowering permission while running immediately stops current turn
                    await self.orch.interrupt_member(m["group_id"], mid)

                sw_changed = "sw_id" in body and body["sw_id"] and body["sw_id"] != m["sw_id"]
                if sw_changed:
                    self.registry.close_runner(f"member:{mid}")
                    body["ext_session_id"] = ""
                    body["synced_context"] = {}
                    new_sw_obj = self.db.get_software(body["sw_id"])
                    if new_sw_obj and new_sw_obj.get("status") == "connected" and m["state"] == "disconnected":
                        body["state"] = "idle"
                        body["action_text"] = "空闲"

                if "sw_id" in body or "model" in body or "effort" in body:
                    eff_sw = self.db.get_software(body.get("sw_id") or m["sw_id"])
                    norm_m, norm_eff = resolve_member_model_and_effort(
                        eff_sw,
                        str(body.get("model", m["model"])),
                        str(body.get("effort", m["effort"])),
                    )
                    body["model"] = norm_m
                    body["effort"] = norm_eff

                was_paused = m["state"] == "paused"
                updated_m = self.db.update_member(mid, body)
                assert updated_m is not None

                # Post subtle group notice on config change
                changes = []
                if sw_changed:
                    sw_lbl = (self.db.get_software(updated_m["sw_id"]) or {}).get("name") or updated_m["sw_id"]
                    changes.append(f"所属软件切换为 {sw_lbl}")
                if "model" in body and body["model"] != m["model"]:
                    changes.append(f"模型切换为 {updated_m['model']}")
                    if len(self.db.list_member_dialogs(mid)) > 0:
                        self.orch.record_subtle_model_feedback(
                            sw_id=m.get("sw_id", ""),
                            model_id=m.get("model", ""),
                            effort=m.get("effort", ""),
                            role_kind=m.get("role_kind", "worker"),
                            role_title=m.get("role_title", ""),
                            signal_type="mid_switch_away",
                            group_id=m["group_id"],
                            note=f"中途切换模型：{m['model']} -> {updated_m['model']}",
                        )
                if "effort" in body and body["effort"] != m["effort"]:
                    changes.append(f"推理档位改为 {body['effort']}")
                if "perm" in body and body["perm"] != m["perm"]:
                    p_cn = {"read": "只能看", "write": "能改文件", "exec": "能执行命令"}.get(body["perm"], body["perm"])
                    changes.append(f"权限改为「{p_cn}」")
                if "role_kind" in body and body["role_kind"] != m.get("role_kind"):
                    rk_cn = "项目经理" if body["role_kind"] == "pm" else "普通成员"
                    changes.append(f"协作身份改为「{rk_cn}」")
                if "workspace_mode" in body and body["workspace_mode"] != m.get("workspace_mode"):
                    wm_cn = "独立工作副本" if body["workspace_mode"] == "isolated" else "共用项目文件夹"
                    changes.append(f"目录方式改为「{wm_cn}」")
                    # Switching cwd requires opening a fresh runner session bound to the new folder
                    self.registry.close_runner(f"member:{mid}")
                    updated_m = self.db.update_member(mid, {"ext_session_id": "", "synced_context": {}}) or updated_m
                if "direct_user_contact_scope" in body and body["direct_user_contact_scope"] != m.get("direct_user_contact_scope"):
                    dc_cn = {"none": "关闭直接联系用户", "desktop": "允许仅桌面直联用户（群内留痕）", "all": "允许桌面与远程直联用户（群内留痕）"}.get(
                        str(body["direct_user_contact_scope"]), str(body["direct_user_contact_scope"])
                    )
                    changes.append(dc_cn)
                    self.user_comm._emit_updated()

                grp_cur = self.db.get_group(m["group_id"])
                if grp_cur and updated_m.get("workspace_mode") == "isolated" and updated_m.get("perm") in ("write", "exec"):
                    self.workspace.ensure_member_workspace(grp_cur, updated_m)
                    self.orch.emit("files_updated", {"group_id": grp_cur["id"], "files": self.workspace.list_workspace_files_and_tree(grp_cur["id"])})
                if changes:
                    grp = self.db.get_group(m["group_id"])
                    if grp:
                        n_msg = self.db.add_message(
                            {
                                "group_id": m["group_id"],
                                "sender_id": "system",
                                "sender_name": "群通知",
                                "kind": "notice",
                                "text": f"{updated_m['name']} 设置已更新：{'，'.join(changes)}（下一轮生效）。",
                                "card": {
                                    "card_kind": "notice",
                                    "level": "info",
                                    "summary": f"{updated_m['name']}：{'，'.join(changes)}（下一轮生效）",
                                    "detail": "",
                                },
                            }
                        )
                        self.orch._append_and_emit_message(grp, n_msg)

                if was_paused and updated_m["state"] == "idle" and updated_m.get("queue"):
                    asyncio.create_task(self.orch._drain_member_queue(updated_m["group_id"], mid))

                grp_after = self.orch.recompute_group_status(updated_m["group_id"])
                return 200, {
                    "ok": True,
                    "member": updated_m,
                    "group": self.orch._enrich_group_for_client(grp_after) if grp_after else None,
                    "softwares": self._softwares_with_members(),
                }

            if len(segs) == 4 and segs[3] == "dialogs" and method == "GET":
                grp = self.db.get_group(m["group_id"])
                preview_pkg = {}
                if grp:
                    prefs = self.db.get_current_preferences()
                    sw_m = self.db.get_software(m["sw_id"])
                    preview_ma = self.orch.resolve_member_model_adaptation(
                        sw=sw_m,
                        model_id=m.get("model") or (sw_m.get("default_model", "") if sw_m else ""),
                        effort=m.get("effort") or "",
                        workspace_root=grp.get("folder_path") or "",
                        member_enabled=bool(m.get("model_adaptation_enabled", True)),
                    )
                    preview_pkg = build_delivery_package(
                        group=grp,
                        member=m,
                        all_messages=self.db.list_messages(grp["id"]),
                        direct_user_texts=["（示例：你在下一轮发给它的内容）"],
                        stale_reminders=self.workspace.get_stale_file_reminders(grp["folder_path"], m),
                        public_log_rel_path=self.workspace.public_log_rel_path(grp["name"]),
                        need_reply=True,
                        include_entry_rules=(len(self.db.list_member_dialogs(mid)) == 0),
                        pref_summary=prefs.get("summary_text", ""),
                        connected_softwares=self.db.list_softwares(),
                        role_templates=self.db.list_templates("role"),
                        member_software=sw_m,
                        model_adaptation=preview_ma,
                    )["parts"]
                return 200, {
                    "ok": True,
                    "member": m,
                    "dialogs": self.db.list_member_dialogs(mid),
                    "next_turn_preview": preview_pkg,
                }

            if len(segs) == 4 and segs[3] == "open-native" and method == "POST":
                grp = self.db.get_group(m["group_id"])
                sw = self.db.get_software(m["sw_id"])
                if not grp or not sw:
                    return 404, {"ok": False, "error": "未找到对应软件或协作组"}
                target_dir = m.get("isolated_path") if (m.get("workspace_mode") == "isolated" and m.get("isolated_path")) else grp["folder_path"]
                res_open = self.registry.open_in_native_app(sw, target_dir, m.get("ext_session_id", ""))
                return 200, res_open

            if len(segs) == 4 and segs[3] == "handoff-session" and method == "POST":
                res_ho = await self.orch.trigger_member_session_handoff(
                    m["group_id"],
                    mid,
                    reason=str(body.get("reason") or "手动触发成员亲手写转交说明并换开新会话"),
                )
                return (200 if res_ho.get("ok") else 400), res_ho

        # Preferences & 5-Block Global User Profile (`U-19`, `S14-v0.2` Ch 4)
        if method == "GET" and path == "/api/preferences":
            s_cur = self.db.get_settings()
            dream_cfg = {
                "dream_auto_enabled": bool(s_cur.get("dream_auto_enabled", True)),
                "dream_interval_hours": int(s_cur.get("dream_interval_hours", 12)),
                "dream_min_delta_messages": int(s_cur.get("dream_min_delta_messages", 20)),
                "dream_min_inbox_notes": int(s_cur.get("dream_min_inbox_notes", 5)),
                "dream_sw_id": str(s_cur.get("dream_sw_id") or ""),
                "dream_model": str(s_cur.get("dream_model") or ""),
                "dream_effort": str(s_cur.get("dream_effort") or "low"),
                "dream_max_index_lines": int(s_cur.get("dream_max_index_lines") or 150),
            }
            return 200, {
                "ok": True,
                "preferences": self.db.get_current_preferences(),
                "versions": self.db.list_preference_versions(),
                "dream_settings": dream_cfg,
            }

        if method == "PUT" and path == "/api/preferences":
            cur = self.db.get_current_preferences()
            ver_cnt = len(self.db.list_preference_versions())
            if isinstance(body.get("dream_settings"), dict):
                for dk, dv in body["dream_settings"].items():
                    if dk.startswith("dream_"):
                        self.db.set_setting(dk, dv)
            saved = self.db.save_new_preference_version(
                version_label=body.get("version_label") or f"v1.{ver_cnt} 手动编辑",
                fixed_rules=body.get("fixed_rules") if "fixed_rules" in body else None,
                summary_text=body.get("summary_text", cur["summary_text"]),
                topics=body.get("topics") if "topics" in body else None,
                profile_sections=body.get("profile_sections") if isinstance(body.get("profile_sections"), dict) else None,
                allow_user_unlock=True,
            )
            for m in self.db.list_members():
                self.db.update_member(m["id"], {"last_sent_consensus_hash": ""})
            return 200, {"ok": True, "preferences": saved, "versions": self.db.list_preference_versions()}

        if method == "POST" and path == "/api/preferences/restore":
            restored = self.db.restore_preference_version(body.get("pref_id", ""))
            return 200, {"ok": bool(restored), "preferences": restored, "versions": self.db.list_preference_versions()}

        if method == "GET" and path == "/api/preferences/scan-external-rules":
            raw_folder = str(query.get("folder") or "").strip()
            extra_p: list[str] = []
            if raw_folder:
                try:
                    fp_scan = pathlib.Path(raw_folder).expanduser().resolve()
                except Exception:
                    return 400, {"ok": False, "error": "目录路径格式不合法"}
                home_dir = pathlib.Path.home().resolve()
                blocked_scan_dirs = [pathlib.Path("/etc").resolve(), home_dir / ".ssh", home_dir / ".gnupg", home_dir / ".aws"]
                if any(fp_scan == b or fp_scan.is_relative_to(b) for b in blocked_scan_dirs):
                    return 403, {"ok": False, "error": "安全限制：禁止扫描系统配置或密钥目录"}
                if not fp_scan.exists() or not fp_scan.is_dir():
                    return 400, {"ok": False, "error": "请提供已存在的本地文件夹路径"}
                extra_p = [str(fp_scan)]
            found = scan_local_external_rule_files(extra_p or None)
            return 200, {"ok": True, "candidates": found}

        if method == "POST" and path == "/api/preferences/export-agents-md":
            prefs = self.db.get_current_preferences()
            md_out = export_agents_md_content(prefs)
            target_path = str(body.get("target_path") or "").strip()
            written_p = ""
            if target_path:
                try:
                    tp = pathlib.Path(target_path).expanduser().resolve()
                except Exception:
                    return 400, {"ok": False, "error": "导出路径格式不合法"}
                if tp.is_dir() or tp.suffix.lower() != ".md":
                    tp = tp / "AGENTS.md"
                if self.workspace.is_protected_system_path(str(tp)) or not self._is_allowed_export_path(tp):
                    return 403, {"ok": False, "error": "安全限制：仅允许导出到已绑定项目文件夹或本地工作区目录内"}
                tp.parent.mkdir(parents=True, exist_ok=True)
                tp.write_text(md_out, encoding="utf-8")
                written_p = str(tp)
            return 200, {"ok": True, "markdown": md_out, "written_path": written_p}

        if method == "POST" and path == "/api/memory/dream-run":
            res_d = await self.orch.run_scheduled_dream_pass(
                manual_force=bool(body.get("manual_force", True))
            )
            return 200, res_d

        # Templates (`U-19`)
        if method == "GET" and path == "/api/templates":
            return 200, {"ok": True, "templates": self.db.list_templates(query.get("category"))}

        if method == "POST" and path == "/api/templates":
            saved = self.db.upsert_template(body)
            return 200, {"ok": True, "template": saved, "templates": self.db.list_templates()}

        if len(segs) == 4 and segs[1] == "templates" and segs[3] == "reset" and method == "POST":
            reset_tpl = self.db.reset_builtin_template(urllib.parse.unquote(segs[2]))
            return 200, {"ok": True, "template": reset_tpl, "templates": self.db.list_templates()}

        if len(segs) == 3 and segs[1] == "templates" and method == "DELETE":
            ok_del = self.db.delete_template(segs[2])
            if not ok_del:
                return 400, {"ok": False, "error": "系统内置模板不可删除，你可基于它新建自定义模板"}
            return 200, {"ok": True, "templates": self.db.list_templates()}

        # Search, Diagnostics, Usage, Privacy, Storage & Backups (`S02` Ch 9)
        if method == "GET" and path == "/api/search":
            return 200, {"ok": True, "results": self.db.search_all(query.get("q", ""))}

        if method == "GET" and path == "/api/diagnostics":
            return 200, {
                "ok": True,
                "softwares": [redact_software_for_client(s) for s in self.db.list_softwares()],
                "logs": self.db.list_diagnostics(),
            }

        if method == "GET" and path == "/api/usage":
            softwares = [redact_software_for_client(s) for s in self.db.list_softwares()]
            groups = self.db.list_groups(include_archived=True)
            group_usage = []
            for g in groups:
                total_g = sum(int(m.get("usage_tokens", 0)) for m in g.get("members", []))
                owner_g = sum(int(m.get("usage_tokens", 0)) for m in g.get("members", []) if m.get("is_owner"))
                group_usage.append({"id": g["id"], "name": g["name"], "total_tokens": total_g, "owner_tokens": owner_g, "members": g.get("members", [])})
            return 200, {"ok": True, "softwares": softwares, "groups": group_usage}

        if method == "GET" and path == "/api/privacy":
            return 200, {"ok": True, "records": self.db.list_privacy_access()}

        if method == "GET" and path == "/api/storage":
            return 200, {"ok": True, "storage": self.db.storage_stats()}

        if method == "POST" and path == "/api/backups":
            bk = self.db.create_backup(body.get("label", "手动备份"))
            return 200, {"ok": True, "backup": bk, "storage": self.db.storage_stats()}

        if method == "POST" and path == "/api/backups/restore":
            ok = self.db.restore_backup(body.get("name", ""))
            return 200, {"ok": ok, "storage": self.db.storage_stats()}

        if method == "POST" and path == "/api/snapshots/cleanup":
            removed = self.db.cleanup_old_snapshots(int(body.get("days", 7)))
            return 200, {"ok": True, "removed": removed, "storage": self.db.storage_stats()}

        return 404, {"ok": False, "error": f"Unknown API endpoint: {method} {path}"}

    def _is_allowed_export_path(self, target_path: pathlib.Path) -> bool:
        """Restrict AGENTS.md export writes to registered group folders or local workspaces."""
        try:
            tp = target_path.expanduser().resolve()
        except Exception:
            return False
        allowed_roots: list[pathlib.Path] = [
            self.db.data_dir.expanduser().resolve(),
            self.db.workspaces_dir.expanduser().resolve(),
            (pathlib.Path.home() / "Documents" / "UniTable-Workspaces").resolve(),
        ]
        try:
            sys_tmp = pathlib.Path(tempfile.gettempdir()).resolve()
            if self.db.data_dir.expanduser().resolve().is_relative_to(sys_tmp):
                allowed_roots.append(self.db.data_dir.expanduser().resolve().parent)
        except Exception:
            pass
        for g in self.db.list_groups(include_archived=True):
            fp = str(g.get("folder_path") or "").strip()
            if fp:
                try:
                    allowed_roots.append(pathlib.Path(fp).expanduser().resolve())
                except Exception:
                    pass
        for root in allowed_roots:
            try:
                if tp == root or tp.is_relative_to(root):
                    return True
            except Exception:
                continue
        return False

    def _build_assets_payload(
        self,
        *,
        workspace_root: str = "",
        force_refresh: bool = False,
        compact: bool = False,
    ) -> dict[str, Any]:
        custom_chks = self.db.list_custom_assets("checklist")
        custom_mems = self.db.list_custom_assets("member")
        settings = self.db.get_settings()
        active_ws = workspace_root
        if not active_ws:
            active_grps = [g for g in self.db.list_groups(include_archived=False) if should_enable_project_wiki(g)]
            if active_grps:
                active_ws = str(active_grps[0].get("folder_path") or "")
        discovered_skills = discover_all_skills(
            workspace_root=active_ws,
            data_dir=self.db.data_dir,
            custom_checklists=custom_chks,
            disabled_skills=list(settings.get("disabled_skills") or []),
            usage_counts=self.db.get_skill_usage_counts(),
            force_refresh=force_refresh,
        )
        intel = build_model_intelligence_report(
            self.db.list_softwares(),
            self.db.get_software_run_stats(),
            self.db.list_model_tips(),
        )
        if compact:
            slim_skills: list[dict[str, Any]] = []
            slim_checklists: list[dict[str, Any]] = []
            for sk in discovered_skills:
                if not isinstance(sk, dict):
                    continue
                item = {k: v for k, v in sk.items() if k not in ("instructions_md", "body")}
                item["has_instructions"] = bool(sk.get("instructions_md") or sk.get("body"))
                slim_skills.append(item)
                slim_checklists.append(
                    {
                        "id": sk.get("id", ""),
                        "name": sk.get("name", ""),
                        "slug": sk.get("slug", ""),
                        "title": sk.get("title", ""),
                        "title_en": sk.get("title_en", ""),
                        "category": sk.get("category", ""),
                        "summary": sk.get("summary", ""),
                        "description": sk.get("description", ""),
                        "enabled": sk.get("enabled", True),
                        "source_group": sk.get("source_group", ""),
                        "requires_permission": sk.get("requires_permission", ""),
                        "required_capabilities": sk.get("required_capabilities", []),
                        "is_builtin": sk.get("is_builtin", False),
                        "usage_count": sk.get("usage_count", 0),
                    }
                )
            return {
                "skills": slim_skills,
                "checklists": slim_checklists,
                "member_templates": list(BUILTIN_MEMBER_TEMPLATES) + custom_mems,
                "model_intelligence": intel,
            }
        return {
            "skills": discovered_skills,
            "checklists": discovered_skills,
            "member_templates": list(BUILTIN_MEMBER_TEMPLATES) + custom_mems,
            "model_intelligence": intel,
        }

    def _safe_settings(self) -> dict[str, Any]:
        s = dict(self.db.get_settings() or {})
        raw_aa = str(s.pop("artificial_analysis_api_key", "") or "").strip()
        s["has_aa_api_key"] = bool(raw_aa)
        s["aa_api_key_masked"] = (f"{raw_aa[:4]}…{raw_aa[-4:]}" if len(raw_aa) >= 10 else ("••••" if raw_aa else ""))
        return s

    def _softwares_with_members(self) -> list[dict[str, Any]]:
        from unitable.quota_tracker import evaluate_quota_view

        groups_map = {g["id"]: g["name"] for g in self.db.list_groups(include_archived=True)}
        out = []
        for sw in self.db.list_softwares():
            mems = self.db.list_members(sw_id=sw["id"])
            for m in mems:
                m["group_name"] = groups_map.get(m["group_id"], "未知组")
            item = redact_software_for_client(enrich_software_with_model_specs(sw))
            item["quota"] = evaluate_quota_view(item.get("quota"))
            item["members"] = mems
            out.append(item)
        return out

    async def _inject_demo_event(self, group_id: str, scenario: str) -> dict[str, Any]:
        """Support corner debug drawer one-click inspection of special UI states (`U-01`)."""
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "请先选择或创建一个协作组"}
        members = grp.get("members") or []
        owner = next((m for m in members if m.get("is_owner")), members[0] if members else None)
        worker = next((m for m in members if not m.get("is_owner")), owner)
        if not owner or not worker:
            return {"ok": False, "error": "该协作组暂无可用成员"}

        if scenario == "approval":
            ap = {
                "id": f"ap-demo-{int(time.time())}",
                "member_id": worker["id"],
                "member_name": worker["name"],
                "command": "rm -rf ./tmp_build && pytest tests/ -v",
                "cwd": grp["folder_path"],
                "reason": "检测到包含删除操作命令，按群规则需经你批准后执行",
                "created_at": now_hm(),
            }
            self.db.update_group(group_id, {"pending_approval": ap})
            upd = self.orch.recompute_group_status(group_id)
            return {"ok": True, "group": self.orch._enrich_group_for_client(upd) if upd else None}

        if scenario == "disagree_auto":
            # Create a disagreement card + auto-decision + modified file so Undo + File Rollback can be tested in 1 click!
            demo_file = pathlib.Path(grp["folder_path"]) / "refund_config.py"
            before_txt = "IDEMPOTENCY_STORAGE = 'memory_dict'\nTIMEOUT_SECONDS = 5\n"
            after_txt = "IDEMPOTENCY_STORAGE = 'sqlite_unique_key'\nTIMEOUT_SECONDS = 15\n"
            demo_file.parent.mkdir(parents=True, exist_ok=True)
            demo_file.write_text(after_txt, encoding="utf-8")

            d_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": owner["id"],
                    "sender_name": owner["name"],
                    "sender_role": "群主",
                    "sw_id": owner["sw_id"],
                    "model_label": owner["model"],
                    "kind": "chat",
                    "text": "两位成员对防重复记录存放方式有不同意见，我已整理对比并按当前档位代你选定方案 A：",
                    "card": {
                        "card_kind": "disagree_card",
                        "status": "auto_decided",
                        "title": "防重复记录存放方案对比",
                        "options": [
                            {
                                "id": "A",
                                "label": "方案 A：本地数据库唯一键",
                                "author": worker["name"],
                                "approach": "直接在本地库建唯一索引防重",
                                "pros": "不加外部依赖，重启不丢记录",
                                "cons": "超高并发下写入略慢",
                                "prefFit": "符合你「不引入多余重型依赖」的固定规矩",
                            },
                            {
                                "id": "B",
                                "label": "方案 B：额外部署缓存服务",
                                "author": owner["name"],
                                "approach": "单独启动外部缓存服务做分布式锁",
                                "pros": "吞吐高、自动过期",
                                "cons": "需要额外安装维护新服务",
                                "prefFit": "与简洁无冗余依赖偏好相悖",
                            },
                        ],
                        "recommended_id": "A",
                        "selected_id": "A",
                        "reason": "方案 A 完全满足单机与中小规模需求，且贴合你不引入多余重型依赖的偏好。",
                    },
                    "pref_tag": {"id": f"pobs-{int(time.time())}", "text": "优先使用现有轻量数据库，不额外引入独立缓存服务", "vote": None},
                }
            )
            self.orch._append_and_emit_message(grp, d_msg)

            # Record file modification after decision_msg_no
            self.workspace.record_turn_changes(
                group_id=group_id,
                folder_path=grp["folder_path"],
                before_state={"refund_config.py": (time.time() - 10, before_txt)},
                member_id=worker["id"],
                member_name=worker["name"],
                msg_no=d_msg["msg_no"] + 1,
            )
            u_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": owner["id"],
                    "sender_name": owner["name"],
                    "sender_role": "群主",
                    "kind": "notice",
                    "text": "群主已代你选择「方案 A：本地数据库唯一键」，之后修改了 refund_config.py。",
                    "card": {
                        "card_kind": "notice",
                        "level": "important",
                        "summary": "群主已代你选择：方案 A（本地数据库唯一键）",
                        "detail": "点击「撤回这个决定」可查看并一键回滚该决定之后修改过的 refund_config.py。",
                        "undo_decision": {
                            "disagree_msg_id": d_msg["id"],
                            "decision_msg_no": d_msg["msg_no"],
                            "consensus_entry": f"【群主代做决定 #{d_msg['msg_no']}】选用方案 A",
                            "undone": False,
                        },
                    },
                }
            )
            self.orch._append_and_emit_message(grp, u_msg)
            self.orch.emit("files_updated", {"group_id": group_id, "files": self.workspace.list_workspace_files_and_tree(group_id)})
            upd = self.orch.recompute_group_status(group_id)
            return {"ok": True, "group": self.orch._enrich_group_for_client(upd) if upd else None}

        if scenario == "mismatch_brief":
            # Inject a dispatch brief where quote #1 has a deliberate 1-word alteration so verbatim verification warning is visible!
            msgs = self.db.list_messages(group_id)
            ref_m = msgs[0] if msgs else d_msg
            raw_brief = {
                "assignee": worker["name"],
                "task": "核对关键原话防失真检查演示",
                "criteria": "当群主摘录字句与原消息不完全一致时，自动标黄警告并附原消息全文",
                "notes": "只读检查演示",
                "quotes": [
                    {
                        "msgNo": ref_m["msg_no"],
                        "speaker": ref_m["sender_name"],
                        "text": "这是一句被群主不小心改写过字眼的内容（与原消息逐字比对不一致）",
                    }
                ],
                "materials": [],
            }
            v_brief, _ = build_delivery_package(
                group=grp,
                member=worker,
                all_messages=msgs,
                direct_user_texts=["演示核对"],
                brief=raw_brief,
            )["verified_brief"], []
            b_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": owner["id"],
                    "sender_name": owner["name"],
                    "sender_role": "群主",
                    "sw_id": owner["sw_id"],
                    "model_label": owner["model"],
                    "kind": "chat",
                    "text": f"@{worker['name']} 请按下方任务简报核对（演示关键原话不一致时自动展开提醒）：",
                    "brief": v_brief,
                }
            )
            self.orch._append_and_emit_message(grp, b_msg)
            return {"ok": True, "message": b_msg}

        if scenario == "widgets_demo":
            w_msg1 = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": worker["id"],
                    "sender_name": worker["name"],
                    "sender_role": worker.get("role_title") or "代码实现",
                    "sw_id": worker["sw_id"],
                    "model_label": worker["model"],
                    "kind": "chat",
                    "text": "我已经按规范梳理好两个待你拍板的实现细节，请直接在下方交互卡点选：",
                    "needs_me": True,
                    "card": {
                        "card_kind": "choice_card",
                        "status": "pending",
                        "title": "碰撞检测实现方式拍板",
                        "prompt": "请选择本模块采用的碰撞与寻路方式（选完后结果会自动回传给我继续编码）：",
                        "multi": False,
                        "allow_other": True,
                        "proposer": worker["name"],
                        "options": [
                            {
                                "id": "math",
                                "label": "纯数学圆柱与球体检测",
                                "summary": "不引入外部物理引擎，新增代码约 65 行",
                                "pros": "帧率稳定、体积小、易排查",
                                "cons": "暂不支持复杂斜面弹跳",
                                "recommended": True,
                            },
                            {
                                "id": "mesh",
                                "label": "三角网格精确射线检测",
                                "summary": "支持任意复杂集装箱造型",
                                "pros": "后续加新地图无需手调碰撞盒",
                                "cons": "每帧计算量略高",
                                "recommended": False,
                            },
                        ],
                    },
                }
            )
            self.orch._append_and_emit_message(grp, w_msg1)
            upd = self.orch.recompute_group_status(group_id)
            return {"ok": True, "message": w_msg1, "group": self.orch._enrich_group_for_client(upd) if upd else None}

        if scenario == "long_task_demo":
            t0 = time.time()
            init_meta = {
                "active": True,
                "started_at": round(t0, 2),
                "last_signal_at": round(t0, 2),
                "elapsed_secs": 0.1,
                "thought_chars": 0,
                "phase": "已整理上下文并送达本机软件，等待响应…",
                "steps": [{"time": time.strftime("%H:%M:%S"), "label": "已整理上下文并送达本机软件"}],
            }
            p_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": worker["id"],
                    "sender_name": worker["name"],
                    "sender_role": worker.get("role_title") or "代码实现",
                    "sw_id": worker["sw_id"],
                    "model_label": worker["model"],
                    "kind": "chat",
                    "text": "",
                    "exec_meta": init_meta,
                }
            )
            self.db.update_member(worker["id"], {"state": "running", "action_text": "读取项目文件"})
            self.orch.emit("message_added", {"group_id": group_id, "message": p_msg})
            self.orch.recompute_group_status(group_id)

            async def _sim_long_turn() -> None:
                steps_acc = list(init_meta["steps"])
                sim_events = [
                    (0.7, "读取文件：js/map.js、js/weapons.js", "读取 map.js", "先核对现有碰撞盒坐标与弹道射线返回结构…"),
                    (0.9, "正在思考推演实现细节（已生成 128 字）", "思考推演…", "头部球体判定采用 y+1.56*scale，需避免集装箱转角穿模。"),
                    (0.9, "刚刚写入文件：js/enemies.js（当前 106 行）", "写入 enemies.js", ""),
                    (0.8, "运行命令：node --check js/enemies.js（已完成）", "运行自检命令", ""),
                ]
                th_acc = ""
                for delay_s, lbl, short_t, th_delta in sim_events:
                    await asyncio.sleep(delay_s)
                    cur_m = self.db.get_message(p_msg["id"])
                    if not cur_m or cur_m.get("interrupted"):
                        return
                    now_ts = time.time()
                    steps_acc.append({"time": time.strftime("%H:%M:%S"), "label": lbl})
                    if th_delta:
                        th_acc += th_delta
                        self.orch.emit("message_thought", {"group_id": group_id, "msg_id": p_msg["id"], "delta": th_delta})
                    meta_now = {
                        "active": True,
                        "started_at": round(t0, 2),
                        "last_signal_at": round(now_ts, 2),
                        "elapsed_secs": round(now_ts - t0, 1),
                        "thought_chars": len(th_acc),
                        "phase": lbl,
                        "steps": list(steps_acc),
                    }
                    self.db.update_message(p_msg["id"], {"exec_meta": meta_now, "thought_text": th_acc})
                    self.db.update_member(worker["id"], {"state": "running", "action_text": short_t})
                    self.orch.emit(
                        "message_progress",
                        {"group_id": group_id, "msg_id": p_msg["id"], "member_id": worker["id"], "exec_meta": meta_now},
                    )
                    self.orch.recompute_group_status(group_id)

                await asyncio.sleep(0.6)
                cur_m2 = self.db.get_message(p_msg["id"])
                if not cur_m2 or cur_m2.get("interrupted"):
                    return
                done_ts = time.time()
                steps_acc.append({"time": time.strftime("%H:%M:%S"), "label": "已完成本轮执行"})
                done_meta = {
                    "active": False,
                    "started_at": round(t0, 2),
                    "last_signal_at": round(done_ts, 2),
                    "elapsed_secs": round(done_ts - t0, 1),
                    "thought_chars": len(th_acc),
                    "phase": "已完成本轮执行",
                    "steps": list(steps_acc),
                }
                final_txt = (
                    "### 已完成 `js/enemies.js` 命中判定与寻路自检\n"
                    "- **核心实现**\n"
                    "  - 补齐 `spawn`、`raycastHit` 与 `damageInRadius` 范围衰减计算\n"
                    "  - 增加 `Map.hasLineOfSight` 视线遮挡绕箱推进与防重叠推开\n"
                    "- **语法自检**\n"
                    "  - 已运行 `node --check js/enemies.js`，无语法报错"
                )
                upd_m = self.db.update_message(
                    p_msg["id"],
                    {"text": final_txt, "thought_text": th_acc, "exec_meta": done_meta},
                )
                self.db.update_member(worker["id"], {"state": "idle", "action_text": "空闲"})
                self.orch.emit("message_updated", {"group_id": group_id, "message": upd_m})
                self.orch.recompute_group_status(group_id)

            asyncio.create_task(_sim_long_turn())
            upd_g = self.orch.recompute_group_status(group_id)
            return {"ok": True, "message": p_msg, "group": self.orch._enrich_group_for_client(upd_g) if upd_g else None}

        return {"ok": False, "error": "未知演示场景"}


def _env_truthy(val: str) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


async def run_server(
    host: str,
    port: int,
    data_dir: pathlib.Path,
    auto_scan: bool = True,
    auth_token: str = "",
    debug_mode: bool = False,
    open_browser: bool = False,
) -> None:
    if host not in LOOPBACK_HOSTS and not (auth_token or "").strip():
        raise ValueError("安全限制：监听非本机回环地址时必须通过 --auth-token 或环境变量 UNITABLE_AUTH_TOKEN 设置访问令牌。")
    stripped_env = sanitize_process_environment()
    if stripped_env:
        print(f"[UniTable] Cleared {len(stripped_env)} stale host/proxy environment variable(s) on startup.", flush=True)
    dir_lock = DataDirLock(data_dir, host=host, port=port)
    dir_lock.acquire()
    app: V5AppServer | None = None
    try:
        app = V5AppServer(
            data_dir=data_dir,
            auto_scan_on_boot=auto_scan,
            auth_token=auth_token,
            debug_mode=debug_mode,
            listen_host=host,
        )
        app.orch.start_background_monitor()
        app.external_tools.start_background_polling()
        if auto_scan:
            app.start_background_model_discovery()
        srv = await asyncio.start_server(app.handle_connection, host, port)
        bound_port = srv.sockets[0].getsockname()[1] if srv.sockets else port
        dir_lock.update_port(bound_port)
        gw_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        endpoint_url = f"http://{gw_host}:{bound_port}"
        app.set_local_gateway_endpoint(endpoint_url)
        debug_tag = " [DEBUG MODE]" if debug_mode else ""
        print(f"[UniTable]{debug_tag} Listening on http://{host}:{bound_port}  (data: {data_dir})", flush=True)
        if is_frozen():
            print("[UniTable] Keep this window open while using UniTable. Press Ctrl+C or close the window to stop.", flush=True)
        if open_browser:
            try:
                webbrowser.open(endpoint_url)
            except Exception:
                pass
        async with srv:
            await srv.serve_forever()
    finally:
        if app is not None:
            await app.shutdown()
            app.db.close()
        dir_lock.release()


def _try_open_existing_instance(data_dir: pathlib.Path) -> str:
    """When double-clicking UniTable while already running, open the live URL in the default browser."""
    lock_path = pathlib.Path(data_dir).expanduser().resolve() / ".server.lock"
    if not lock_path.is_file():
        return ""
    try:
        info = json.loads(lock_path.read_text(encoding="utf-8"))
        host = str(info.get("host") or "127.0.0.1").strip()
        port = int(info.get("port") or 0)
        if not port:
            return ""
        open_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        url = f"http://{open_host}:{port}"
        webbrowser.open(url)
        return url
    except Exception:
        return ""


def main(argv: list[str] | None = None) -> None:
    for _stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(_stream, "reconfigure"):
                _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    frozen = is_frozen()
    parser = argparse.ArgumentParser(description="UniTable — Local Multi-AI Collaboration Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("UNITABLE_PORT", "8768") or "8768"))
    parser.add_argument(
        "--data-dir",
        default=str(get_default_data_dir()),
    )
    parser.add_argument(
        "--auth-token",
        default=os.environ.get("UNITABLE_AUTH_TOKEN", ""),
    )
    parser.add_argument("--skip-boot-scan", action="store_true")
    open_group = parser.add_mutually_exclusive_group()
    open_group.add_argument(
        "--open",
        dest="open_browser",
        action="store_true",
        default=frozen,
        help="Open UniTable in the default browser automatically after startup (default for standalone packages)",
    )
    open_group.add_argument(
        "--no-open",
        dest="open_browser",
        action="store_false",
        help="Do not open a browser window automatically on startup",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        default=_env_truthy(os.environ.get("UNITABLE_DEBUG", "")),
        help="Enable debug mode (shows demo and diagnostic tools in Settings)",
    )
    args = parser.parse_args(argv)
    target_data_dir = pathlib.Path(args.data_dir)
    try:
        asyncio.run(
            run_server(
                args.host,
                args.port,
                target_data_dir,
                auto_scan=not args.skip_boot_scan,
                auth_token=args.auth_token,
                debug_mode=args.debug,
                open_browser=args.open_browser,
            )
        )
    except KeyboardInterrupt:
        print("\n[UniTable] Stopped.", flush=True)
    except DataDirLockError as exc:
        if args.open_browser:
            existing_url = _try_open_existing_instance(target_data_dir)
            if existing_url:
                print(f"[UniTable] Already running at {existing_url} — opened in your browser.", flush=True)
                return
        print(f"[UniTable] 启动已阻止：{exc}", file=sys.stderr, flush=True)
        sys.exit(2)


if __name__ == "__main__":
    main()
