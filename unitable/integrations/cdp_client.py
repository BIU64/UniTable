"""Zero-dependency local Chrome DevTools Protocol (CDP) HTTP & WebSocket client (`S16-v0.2`)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import pathlib
import socket
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOOPBACK_ONLY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_POOL_GUARD = threading.Lock()
_BROWSER_CDP_POOL: dict[str, tuple[threading.RLock, "LocalCdpConnection"]] = {}


def _open_cdp_http(req: urllib.request.Request, host: str, timeout: float):
    """Only skip proxy for local loopback CDP ports; any non-loopback traffic always follows system proxy."""
    if (host or "").strip().lower() in _LOOPBACK_HOSTS:
        return _LOOPBACK_ONLY_OPENER.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _is_tcp_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def get_default_chrome_user_data_dirs() -> list[tuple[str, pathlib.Path]]:
    """Return candidate `(browser_name, user_data_dir)` locations for daily Chrome / Chromium / Edge / Brave."""
    home = pathlib.Path.home()
    out: list[tuple[str, pathlib.Path]] = []
    if sys.platform == "darwin":
        app_sup = home / "Library" / "Application Support"
        out.extend(
            [
                ("Google Chrome", app_sup / "Google" / "Chrome"),
                ("Google Chrome Canary", app_sup / "Google" / "Chrome Canary"),
                ("Microsoft Edge", app_sup / "Microsoft Edge"),
                ("Chromium", app_sup / "Chromium"),
                ("Brave Browser", app_sup / "BraveSoftware" / "Brave-Browser"),
            ]
        )
    elif sys.platform == "win32":
        local_app = pathlib.Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        out.extend(
            [
                ("Google Chrome", local_app / "Google" / "Chrome" / "User Data"),
                ("Microsoft Edge", local_app / "Microsoft" / "Edge" / "User Data"),
                ("Chromium", local_app / "Chromium" / "User Data"),
                ("Brave Browser", local_app / "BraveSoftware" / "Brave-Browser" / "User Data"),
            ]
        )
    else:
        cfg = home / ".config"
        out.extend(
            [
                ("Google Chrome", cfg / "google-chrome"),
                ("Chromium", cfg / "chromium"),
                ("Microsoft Edge", cfg / "microsoft-edge"),
                ("Brave Browser", cfg / "BraveSoftware" / "Brave-Browser"),
            ]
        )
    return out


def discover_daily_chrome_devtools(
    user_data_dirs: list[tuple[str, pathlib.Path]] | None = None,
) -> dict[str, Any]:
    """Discover Chrome 144+ daily remote debugging via `DevToolsActivePort` or live `127.0.0.1:9222/devtools/browser`."""
    candidates = user_data_dirs if user_data_dirs is not None else get_default_chrome_user_data_dirs()
    for browser_name, ud_dir in candidates:
        port_file = pathlib.Path(ud_dir) / "DevToolsActivePort"
        try:
            if not port_file.is_file():
                continue
            lines = [ln.strip() for ln in port_file.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            if len(lines) < 2:
                continue
            port = int(lines[0])
            ws_path = lines[1]
            if port <= 0 or port > 65535 or not ws_path.startswith("/"):
                continue
            return {
                "found": True,
                "browser_name": browser_name,
                "port": port,
                "ws_path": ws_path,
                "ws_url": f"ws://127.0.0.1:{port}{ws_path}",
                "port_file": str(port_file),
            }
        except OSError:
            # macOS TCC App Data protection may block reading Chrome's Application Support folder
            continue
        except Exception:
            continue

    # Fallback when `DevToolsActivePort` is unreadable (e.g. macOS TCC) or Chrome 144+ listens directly on 127.0.0.1:9222
    if user_data_dirs is None and _is_tcp_port_open(9222, timeout=0.3):
        ver = fetch_cdp_version_info(9222, timeout=0.6)
        if ver.get("webSocketDebuggerUrl"):
            ws_u = str(ver["webSocketDebuggerUrl"])
            parsed = urllib.parse.urlparse(ws_u)
            return {
                "found": True,
                "browser_name": str(ver.get("Browser") or "Google Chrome"),
                "port": int(parsed.port or 9222),
                "ws_path": parsed.path or "/devtools/browser",
                "ws_url": ws_u,
                "port_file": "",
            }
        # Chrome 144-159 `chrome://inspect/#remote-debugging` returns 404 on `/json/version`
        # and accepts browser-level CDP WebSockets directly at `ws://127.0.0.1:9222/devtools/browser`.
        return {
            "found": True,
            "browser_name": "Google Chrome",
            "port": 9222,
            "ws_path": "/devtools/browser",
            "ws_url": "ws://127.0.0.1:9222/devtools/browser",
            "port_file": "",
        }
    return {"found": False, "browser_name": "", "port": 0, "ws_path": "", "ws_url": "", "port_file": ""}


def fetch_cdp_version_info(port: int, host: str = "127.0.0.1", timeout: float = 1.0) -> dict[str, Any]:
    """Fetch JSON metadata from `http://{host}:{port}/json/version`."""
    try:
        url = f"http://{host}:{int(port)}/json/version"
        req = urllib.request.Request(url, method="GET")
        with _open_cdp_http(req, host, timeout=timeout) as resp:
            if resp.status != 200:
                return {}
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def is_cdp_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.8) -> bool:
    """Return True if a local CDP HTTP endpoint responds at `http://{host}:{port}/json/version`."""
    return bool(fetch_cdp_version_info(port, host=host, timeout=timeout))


def list_cdp_targets(port: int, host: str = "127.0.0.1", timeout: float = 1.5) -> list[dict[str, Any]]:
    """Fetch inspectable targets from `http://{host}:{port}/json/list`."""
    url = f"http://{host}:{int(port)}/json/list"
    req = urllib.request.Request(url, method="GET")
    with _open_cdp_http(req, host, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return data if isinstance(data, list) else []


def pick_best_page_target(
    targets: list[dict[str, Any]],
    url_keywords: list[str] | None = None,
) -> dict[str, Any] | None:
    """Select the primary interactive `page` target (excluding DevTools and extension background pages)."""
    pages: list[dict[str, Any]] = []
    for item in targets:
        if not isinstance(item, dict):
            continue
        ws_url = str(item.get("webSocketDebuggerUrl") or "").strip()
        if not ws_url:
            continue
        t_type = str(item.get("type") or "").lower()
        t_url = str(item.get("url") or "").lower()
        if t_type not in ("page", "webview", "app"):
            continue
        if t_url.startswith(("devtools://", "chrome-extension://")):
            continue
        pages.append(item)

    if not pages:
        return None

    if url_keywords:
        lowered_kw = [k.lower() for k in url_keywords if k]
        for pg in pages:
            combined = f"{pg.get('url', '')} {pg.get('title', '')}".lower()
            if any(kw in combined for kw in lowered_kw):
                return pg

    return pages[0]


class LocalCdpConnection:
    """Minimal RFC 6455 WebSocket client tailored for `ws://127.0.0.1:<port>/devtools/...` JSON-RPC."""

    def __init__(self, ws_url: str, connect_timeout: float = 4.0):
        self.ws_url = ws_url
        self._connect_timeout = connect_timeout
        self._sock: socket.socket | None = None
        self._next_id = 0
        self._rx_buffer = bytearray()

    def connect(self) -> None:
        if self._sock is not None:
            return
        parsed = urllib.parse.urlparse(self.ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        sock = socket.create_connection((host, port), timeout=self._connect_timeout)
        key_bytes = os.urandom(16)
        sec_key = base64.b64encode(key_bytes).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1((sec_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")

        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {sec_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.settimeout(self._connect_timeout)
        sock.sendall(handshake.encode("ascii"))

        header_buf = bytearray()
        while b"\r\n\r\n" not in header_buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise ConnectionError("CDP WebSocket 握手未收到完整响应")
            header_buf.extend(chunk)

        sep_idx = header_buf.index(b"\r\n\r\n")
        raw_headers = bytes(header_buf[:sep_idx]).decode("latin-1", errors="replace")
        self._rx_buffer = bytearray(header_buf[sep_idx + 4 :])

        status_line = raw_headers.splitlines()[0] if raw_headers else ""
        if "101" not in status_line:
            sock.close()
            raise ConnectionError(f"CDP WebSocket 握手被拒绝：{status_line}")
        if expected_accept not in raw_headers:
            sock.close()
            raise ConnectionError("CDP WebSocket 校验签名不匹配")

        self._sock = sock

    def close(self) -> None:
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                self._send_frame(0x8, b"")
            except Exception:
                pass
            try:
                sock.close()
            except Exception:
                pass

    def __enter__(self) -> LocalCdpConnection:
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _recv_exact(self, n: int, deadline: float) -> bytes:
        assert self._sock is not None
        while len(self._rx_buffer) < n:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError("等待 CDP 响应超时")
            self._sock.settimeout(max(0.05, rem))
            chunk = self._sock.recv(max(4096, n - len(self._rx_buffer)))
            if not chunk:
                raise ConnectionError("CDP WebSocket 连接已关闭")
            self._rx_buffer.extend(chunk)
        out = bytes(self._rx_buffer[:n])
        del self._rx_buffer[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._sock is None:
            raise ConnectionError("CDP WebSocket 未连接")
        mask_key = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_text_message(self, deadline: float) -> str:
        fragments: list[bytes] = []
        while True:
            hdr = self._recv_exact(2, deadline)
            fin = bool(hdr[0] & 0x80)
            opcode = hdr[0] & 0x0F
            masked = bool(hdr[1] & 0x80)
            length = hdr[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2, deadline))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8, deadline))[0]
            mask_key = self._recv_exact(4, deadline) if masked else b""
            payload = self._recv_exact(length, deadline) if length > 0 else b""
            if masked and payload:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:  # close
                raise ConnectionError("桌面端关闭了 CDP 调试连接")
            if opcode == 0x9:  # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode in (0x1, 0x0):
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 10.0,
        *,
        session_id: str = "",
    ) -> dict[str, Any]:
        """Send a CDP JSON-RPC method call (optionally scoped to a flattened `sessionId`) and return its `result`."""
        self.connect()
        self._next_id += 1
        req_id = self._next_id
        req_obj: dict[str, Any] = {"id": req_id, "method": method, "params": params or {}}
        if session_id:
            req_obj["sessionId"] = session_id
        msg = json.dumps(req_obj, ensure_ascii=False).encode("utf-8")
        self._send_frame(0x1, msg)
        deadline = time.monotonic() + timeout
        while True:
            raw_txt = self._recv_text_message(deadline)
            try:
                obj = json.loads(raw_txt)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("id") != req_id:
                # Asynchronous CDP event; ignore while waiting for matching RPC response
                continue
            if "error" in obj:
                err_info = obj["error"]
                err_msg = err_info.get("message") if isinstance(err_info, dict) else str(err_info)
                raise RuntimeError(f"CDP 调用 {method} 失败：{err_msg}")
            res = obj.get("result")
            return res if isinstance(res, dict) else {}

    def evaluate_js(
        self,
        expression: str,
        *,
        await_promise: bool = True,
        timeout: float = 10.0,
        session_id: str = "",
    ) -> Any:
        """Evaluate JavaScript in the page context and return the serialized value (`returnByValue=True`)."""
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
            timeout=timeout,
            session_id=session_id,
        )
        if "exceptionDetails" in res:
            exc_d = res["exceptionDetails"] or {}
            txt = exc_d.get("text") or "JS 执行异常"
            raise RuntimeError(f"页面脚本执行异常：{txt}")
        inner = res.get("result") or {}
        return inner.get("value")


def _get_pooled_browser_entry(ws_url: str, *, connect_timeout: float = 10.0) -> tuple[threading.RLock, LocalCdpConnection]:
    with _POOL_GUARD:
        entry = _BROWSER_CDP_POOL.get(ws_url)
        if entry is None:
            lock = threading.RLock()
            conn = LocalCdpConnection(ws_url, connect_timeout=connect_timeout)
            entry = (lock, conn)
            _BROWSER_CDP_POOL[ws_url] = entry
        else:
            entry[1]._connect_timeout = connect_timeout
        return entry


def _drop_pooled_browser_conn(ws_url: str) -> None:
    with _POOL_GUARD:
        entry = _BROWSER_CDP_POOL.pop(ws_url, None)
    if entry is not None:
        try:
            entry[1].close()
        except Exception:
            pass


def close_all_pooled_cdp_connections() -> None:
    with _POOL_GUARD:
        items = list(_BROWSER_CDP_POOL.values())
        _BROWSER_CDP_POOL.clear()
    for _lock, conn in items:
        try:
            conn.close()
        except Exception:
            pass


def probe_browser_cdp_connection(
    *,
    host_mode: str = "chrome_daily_cdp",
    cdp_port: int = 9231,
    timeout: float = 2.0,
    interactive: bool = False,
    user_data_dirs: list[tuple[str, pathlib.Path]] | None = None,
) -> dict[str, Any]:
    """Probe either daily Chrome (`DevToolsActivePort` / `127.0.0.1:9222/devtools/browser`) or standalone Chrome.

    Keeps the authorized daily Chrome root WebSocket alive in `_BROWSER_CDP_POOL` so the user only needs
    to click Chrome's "Allow remote debugging" prompt once!
    """
    mode = (host_mode or "chrome_daily_cdp").strip()
    if mode == "chrome_daily_cdp":
        disc = discover_daily_chrome_devtools(user_data_dirs=user_data_dirs)
        ws_url = str(disc.get("ws_url") or "")
        browser_name = str(disc.get("browser_name") or "Google Chrome")
        port = int(disc.get("port") or 0)
        if not ws_url:
            return {
                "ok": False,
                "connected": False,
                "host_mode": mode,
                "browser_name": "",
                "port": 0,
                "ws_url": "",
                "page_count": 0,
                "detail": "尚未在日常 Chrome 开启远程调试开关（打开 chrome://inspect/#remote-debugging 勾选开启后再点测试）",
            }

        # Check if we already hold an authorized persistent connection for this ws_url
        existing_entry = None
        with _POOL_GUARD:
            existing_entry = _BROWSER_CDP_POOL.get(ws_url)
        if existing_entry is not None and existing_entry[1]._sock is not None:
            lock, conn = existing_entry
            with lock:
                try:
                    t_res = conn.call("Target.getTargets", {}, timeout=min(3.0, max(1.5, timeout)))
                    infos = [
                        t
                        for t in (t_res.get("targetInfos") or [])
                        if isinstance(t, dict)
                        and str(t.get("type") or "").lower() == "page"
                        and not str(t.get("url") or "").startswith(("devtools://", "chrome-extension://"))
                    ]
                    return {
                        "ok": True,
                        "connected": True,
                        "host_mode": mode,
                        "browser_name": browser_name,
                        "port": port,
                        "ws_url": ws_url,
                        "page_count": len(infos),
                        "detail": f"已直连日常 {browser_name}（当前可见 {len(infos)} 个网页标签，后续无需重复授权）",
                    }
                except Exception:
                    _drop_pooled_browser_conn(ws_url)

        # In passive background scans (when using the consent-gated `/devtools/browser` endpoint),
        # do NOT unexpectedly pop up Chrome's approval dialog; tell the user clearly to click Test & Connect!
        if not interactive and user_data_dirs is None and disc.get("ws_path") == "/devtools/browser":
            return {
                "ok": False,
                "connected": False,
                "host_mode": mode,
                "browser_name": browser_name,
                "port": port,
                "ws_url": ws_url,
                "page_count": 0,
                "detail": f"已检测到日常 {browser_name} 已开启远程调试（端口 {port}），请点「测试并连接 Chrome」并在 Chrome 弹窗点击「允许」完成一次授权",
            }

        connect_wait = max(float(timeout), 35.0) if interactive else float(timeout)
        lock, conn = _get_pooled_browser_entry(ws_url, connect_timeout=connect_wait)
        with lock:
            try:
                conn.connect()
                t_res = conn.call("Target.getTargets", {}, timeout=max(4.0, float(timeout)))
                infos = [
                    t
                    for t in (t_res.get("targetInfos") or [])
                    if isinstance(t, dict)
                    and str(t.get("type") or "").lower() == "page"
                    and not str(t.get("url") or "").startswith(("devtools://", "chrome-extension://"))
                ]
                return {
                    "ok": True,
                    "connected": True,
                    "host_mode": mode,
                    "browser_name": browser_name,
                    "port": port,
                    "ws_url": ws_url,
                    "page_count": len(infos),
                    "detail": f"已直连日常 {browser_name}（当前可见 {len(infos)} 个网页标签，后续无需重复授权）",
                }
            except Exception as exc:
                _drop_pooled_browser_conn(ws_url)
                err_s = str(exc)
                hint = (
                    "已向日常 Chrome 发起连接，但等待授权超时或被拒绝：请留意 Chrome 顶部/弹窗中的「允许远程调试」提示，点「允许」即可连上"
                    if any(k in err_s.lower() for k in ("refused", "403", "denied", "timeout", "timed out", "超时", "关闭"))
                    else f"日常 Chrome 连接失败：{err_s[:80]}"
                )
                return {
                    "ok": False,
                    "connected": False,
                    "host_mode": mode,
                    "browser_name": browser_name,
                    "port": port,
                    "ws_url": ws_url,
                    "page_count": 0,
                    "detail": hint,
                }

    # Standalone local Chrome CDP mode
    port = int(cdp_port or 9231)
    ver = fetch_cdp_version_info(port, timeout=min(1.0, timeout))
    if not ver:
        return {
            "ok": False,
            "connected": False,
            "host_mode": "local_chrome_cdp",
            "browser_name": "",
            "port": port,
            "ws_url": "",
            "page_count": 0,
            "detail": f"本机独立浏览器窗口尚未启动（端口 {port}）",
        }
    pages = []
    try:
        pages = [
            t
            for t in list_cdp_targets(port, timeout=min(1.5, timeout))
            if isinstance(t, dict) and str(t.get("type") or "").lower() in ("page", "webview", "app")
        ]
    except Exception:
        pass
    return {
        "ok": True,
        "connected": True,
        "host_mode": "local_chrome_cdp",
        "browser_name": str(ver.get("Browser") or "Chrome"),
        "port": port,
        "ws_url": str(ver.get("webSocketDebuggerUrl") or ""),
        "page_count": len(pages),
        "detail": f"本机共享独立 Chrome 已连接（端口 {port}，{len(pages)} 个标签页）",
    }


class BrowserTabSession:
    """Unified tab session supporting both Chrome 144+ browser-level CDP (`Target.*` + `sessionId`) and page-level CDP."""

    def __init__(
        self,
        *,
        host_mode: str = "chrome_daily_cdp",
        cdp_port: int = 9231,
        target_url: str = "",
        url_keywords: list[str] | None = None,
        preferred_target_id: str = "",
        create_if_missing: bool = True,
        activate: bool = False,
        connect_timeout: float = 4.0,
        user_data_dirs: list[tuple[str, pathlib.Path]] | None = None,
    ):
        self.host_mode = (host_mode or "chrome_daily_cdp").strip()
        self.cdp_port = int(cdp_port or 9231)
        self.target_url = target_url
        self.url_keywords = [k for k in (url_keywords or []) if k]
        self.preferred_target_id = (preferred_target_id or "").strip()
        self.create_if_missing = create_if_missing
        self.activate = activate
        self.connect_timeout = connect_timeout
        self.user_data_dirs = user_data_dirs

        self._conn: LocalCdpConnection | None = None
        self._pool_lock: threading.RLock | None = None
        self._pooled_ws_url: str = ""
        self._browser_level = False
        self.session_id: str = ""
        self.target_id: str = ""
        self.tab_url: str = ""
        self.created_new_tab: bool = False

    def connect(self) -> BrowserTabSession:
        browser_ws_url = ""
        use_pool = False
        if self.host_mode == "chrome_daily_cdp":
            disc = discover_daily_chrome_devtools(user_data_dirs=self.user_data_dirs)
            browser_ws_url = str(disc.get("ws_url") or "")
            if not browser_ws_url:
                raise RuntimeError(
                    "未检测到日常 Chrome 的远程调试连接。请在 Chrome 地址栏打开 chrome://inspect/#remote-debugging 勾选开启后重试。"
                )
            use_pool = True
        else:
            ver = fetch_cdp_version_info(self.cdp_port, timeout=1.2)
            browser_ws_url = str(ver.get("webSocketDebuggerUrl") or "")

        if browser_ws_url:
            if use_pool:
                wait_sec = max(self.connect_timeout, 25.0)
                lock, conn = _get_pooled_browser_entry(browser_ws_url, connect_timeout=wait_sec)
                lock.acquire()
                self._pool_lock = lock
                self._pooled_ws_url = browser_ws_url
                try:
                    conn.connect()
                    self._conn = conn
                    self._browser_level = True
                    self._attach_browser_level_target()
                    return self
                except Exception:
                    self._conn = None
                    _drop_pooled_browser_conn(browser_ws_url)
                    self._pooled_ws_url = ""
                    lock.release()
                    self._pool_lock = None
                    raise
            conn = LocalCdpConnection(browser_ws_url, connect_timeout=self.connect_timeout)
            conn.connect()
            self._conn = conn
            self._browser_level = True
            self._attach_browser_level_target()
            return self

        # Fallback: page-level CDP via `/json/list` (compatible with lightweight / mock CDP endpoints)
        targets = list_cdp_targets(self.cdp_port, timeout=2.5)
        chosen: dict[str, Any] | None = None
        if self.preferred_target_id:
            chosen = next((t for t in targets if str(t.get("id") or "") == self.preferred_target_id), None)
        if chosen is None:
            chosen = pick_best_page_target(targets, self.url_keywords)
        if not chosen or not chosen.get("webSocketDebuggerUrl"):
            raise RuntimeError(f"未在端口 {self.cdp_port} 找到可用的浏览器标签页。")
        self.target_id = str(chosen.get("id") or "")
        self.tab_url = str(chosen.get("url") or "")
        conn = LocalCdpConnection(str(chosen["webSocketDebuggerUrl"]), connect_timeout=self.connect_timeout)
        conn.connect()
        self._conn = conn
        self._browser_level = False
        self.session_id = ""
        return self

    def _attach_browser_level_target(self) -> None:
        assert self._conn is not None
        res = self._conn.call("Target.getTargets", {}, timeout=5.0)
        raw_targets = [
            t
            for t in (res.get("targetInfos") or [])
            if isinstance(t, dict)
            and str(t.get("type") or "").lower() == "page"
            and not str(t.get("url") or "").lower().startswith(("devtools://", "chrome-extension://"))
        ]
        chosen: dict[str, Any] | None = None
        if self.preferred_target_id:
            chosen = next((t for t in raw_targets if str(t.get("targetId") or "") == self.preferred_target_id), None)
        if chosen is None and (self.target_url or self.url_keywords):
            # Strictly match by URL host (+ optional path prefix), never by page title or query string,
            # so unrelated open tabs that merely mention the URL are never wrongly focused.
            parsed_want = urllib.parse.urlparse(self.target_url or "")
            want_host = (parsed_want.hostname or "").lower()
            want_path = (parsed_want.path or "").rstrip("/").lower()
            host_only_fallback: dict[str, Any] | None = None
            for t in raw_targets:
                t_url = str(t.get("url") or "")
                parsed_t = urllib.parse.urlparse(t_url)
                t_host = (parsed_t.hostname or "").lower()
                t_path = (parsed_t.path or "").rstrip("/").lower()
                if not t_host:
                    continue
                if want_host and (t_host == want_host or t_host.endswith("." + want_host)):
                    if want_path and want_path != "/":
                        if t_path == want_path or t_path.startswith(want_path + "/"):
                            chosen = t
                            break
                    elif host_only_fallback is None:
                        host_only_fallback = t
                elif not want_host and self.url_keywords:
                    for kw in self.url_keywords:
                        kw_clean = kw.strip().lower()
                        if not kw_clean:
                            continue
                        kw_host = kw_clean.split("/", 1)[0]
                        if t_host == kw_host or t_host.endswith("." + kw_host):
                            chosen = t
                            break
                    if chosen is not None:
                        break
            if chosen is None and host_only_fallback is not None and (not want_path or want_path == "/"):
                chosen = host_only_fallback
        if chosen is None and self.create_if_missing and self.target_url:
            create_params: dict[str, Any] = {"url": self.target_url}
            if not self.activate:
                create_params["background"] = True
            try:
                created = self._conn.call("Target.createTarget", create_params, timeout=6.0)
            except Exception:
                # Some Chromium builds reject `background` param; retry plain createTarget
                created = self._conn.call("Target.createTarget", {"url": self.target_url}, timeout=6.0)
            tid = str(created.get("targetId") or "")
            if not tid:
                raise RuntimeError("未能自动在 Chrome 中打开目标网页标签。")
            self.target_id = tid
            self.tab_url = self.target_url
            self.created_new_tab = True
        elif chosen is not None:
            self.target_id = str(chosen.get("targetId") or "")
            self.tab_url = str(chosen.get("url") or "")
        elif raw_targets:
            self.target_id = str(raw_targets[0].get("targetId") or "")
            self.tab_url = str(raw_targets[0].get("url") or "")
        else:
            raise RuntimeError("未找到可用的浏览器网页标签。")

        if self.activate and self.target_id:
            try:
                self._conn.call("Target.activateTarget", {"targetId": self.target_id}, timeout=3.0)
            except Exception:
                pass

        att = self._conn.call("Target.attachToTarget", {"targetId": self.target_id, "flatten": True}, timeout=5.0)
        self.session_id = str(att.get("sessionId") or "")
        if not self.session_id:
            raise RuntimeError("无法附着到 Chrome 网页标签会话。")

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
        assert self._conn is not None
        if self._browser_level and method.startswith(("Browser.", "Target.")):
            return self._conn.call(method, params, timeout=timeout)
        return self._conn.call(method, params, timeout=timeout, session_id=self.session_id)

    def evaluate_js(self, expression: str, *, await_promise: bool = True, timeout: float = 10.0) -> Any:
        assert self._conn is not None
        return self._conn.evaluate_js(
            expression,
            await_promise=await_promise,
            timeout=timeout,
            session_id=self.session_id,
        )

    def activate_tab(self) -> bool:
        if not self._conn or not self.target_id:
            return False
        if self._browser_level:
            try:
                self._conn.call("Target.activateTarget", {"targetId": self.target_id}, timeout=3.0)
                return True
            except Exception:
                return False
        try:
            self._conn.call("Page.bringToFront", {}, timeout=3.0)
            return True
        except Exception:
            return False

    def set_download_dir(self, out_dir: str | pathlib.Path) -> None:
        out_str = str(pathlib.Path(out_dir).expanduser().resolve())
        for method in ("Browser.setDownloadBehavior", "Page.setDownloadBehavior"):
            try:
                params: dict[str, Any] = {"behavior": "allow", "downloadPath": out_str}
                if method == "Browser.setDownloadBehavior":
                    params["eventsEnabled"] = True
                self.call(method, params, timeout=2.5)
                return
            except Exception:
                continue

    def close(self) -> None:
        conn = self._conn
        self._conn = None
        pooled_url = self._pooled_ws_url
        lock = self._pool_lock
        self._pooled_ws_url = ""
        self._pool_lock = None
        try:
            if conn is not None:
                if self._browser_level and self.session_id:
                    try:
                        conn.call("Target.detachFromTarget", {"sessionId": self.session_id}, timeout=1.5)
                    except Exception:
                        if pooled_url:
                            _drop_pooled_browser_conn(pooled_url)
                if not pooled_url:
                    conn.close()
        finally:
            self.session_id = ""
            if lock is not None:
                try:
                    lock.release()
                except Exception:
                    pass

    def __enter__(self) -> BrowserTabSession:
        return self.connect()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
