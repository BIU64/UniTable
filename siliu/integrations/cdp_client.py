"""Zero-dependency local Chrome DevTools Protocol (CDP) HTTP & WebSocket client (`S16-v0.2`)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time
import urllib.parse
import urllib.request
from typing import Any


def is_cdp_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.8) -> bool:
    """Return True if a local CDP HTTP endpoint responds at `http://{host}:{port}/json/version`."""
    try:
        url = f"http://{host}:{int(port)}/json/version"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def list_cdp_targets(port: int, host: str = "127.0.0.1", timeout: float = 1.5) -> list[dict[str, Any]]:
    """Fetch inspectable targets from `http://{host}:{port}/json/list`."""
    url = f"http://{host}:{int(port)}/json/list"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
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
            f"Origin: http://{host}:{port}\r\n"
            f"Sec-WebSocket-Key: {sec_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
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

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
        """Send a CDP JSON-RPC method call and return its `result` dictionary."""
        self.connect()
        self._next_id += 1
        req_id = self._next_id
        msg = json.dumps({"id": req_id, "method": method, "params": params or {}}, ensure_ascii=False).encode("utf-8")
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

    def evaluate_js(self, expression: str, *, await_promise: bool = True, timeout: float = 10.0) -> Any:
        """Evaluate JavaScript in the page context and return the serialized value (`returnByValue=True`)."""
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
            timeout=timeout,
        )
        if "exceptionDetails" in res:
            exc_d = res["exceptionDetails"] or {}
            txt = exc_d.get("text") or "JS 执行异常"
            raise RuntimeError(f"页面脚本执行异常：{txt}")
        inner = res.get("result") or {}
        return inner.get("value")
