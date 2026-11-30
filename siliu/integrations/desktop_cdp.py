"""Direct desktop-app chatbox runner via background Electron CDP (`S16-v0.2`).

Connects to local Electron desktop clients (such as 豆包工作 / 豆包桌面端 and WorkBuddy)
over `127.0.0.1:<cdp_port>` without stealing OS window focus or mouse/keyboard control.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess
import sys
import time
from typing import Any, Callable

from .artifacts import collect_new_artifacts, snapshot_workspace_files
from .cdp_client import LocalCdpConnection, is_cdp_port_open, list_cdp_targets, pick_best_page_target
from .providers import resolve_macos_app_executable


def launch_app_with_cdp(
    app_path: str | pathlib.Path,
    cdp_port: int,
    *,
    extra_args: list[str] | None = None,
    wait_seconds: float = 5.5,
) -> dict[str, Any]:
    """Launch a local Electron `.app` (or executable) with `--remote-debugging-port=<cdp_port>`."""
    port = int(cdp_port)
    if is_cdp_port_open(port):
        return {
            "ok": True,
            "already_running": True,
            "cdp_port": port,
            "note": f"桌面端聊天框连接已就绪（本地端口 {port}）。",
        }

    exe = resolve_macos_app_executable(app_path)
    if not exe:
        return {
            "ok": False,
            "cdp_port": port,
            "error": f"未找到可启动的桌面程序：{app_path}",
        }

    cmd = [
        exe,
        f"--remote-debugging-port={port}",
        f"--remote-allow-origins=http://127.0.0.1:{port}",
        *(extra_args or []),
    ]
    popen_kw: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    else:
        popen_kw["start_new_session"] = True
    subprocess.Popen(cmd, **popen_kw)

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if is_cdp_port_open(port, timeout=0.5):
            return {
                "ok": True,
                "launched": True,
                "cdp_port": port,
                "note": f"已启动桌面软件并连上聊天框（本地端口 {port}）。",
            }
        time.sleep(0.3)

    return {
        "ok": False,
        "launched": True,
        "cdp_port": port,
        "error": (
            f"已尝试启动桌面端，但本地端口 {port} 尚未响应。"
            "若该软件此前已在运行，请先完全退出原窗口后再点一次「启动并连接桌面端」。"
        ),
    }


_DOM_SNAPSHOT_JS = r"""
(() => {
  const msgSelectors = [
    '[data-testid*="message_text"]',
    '[data-testid*="assistant"]',
    '[data-role="assistant"]',
    '.markdown-body',
    '[class*="markdown"]',
    '[class*="assistant-message"]',
    '[class*="bot-message"]',
    '[class*="message-content"]'
  ];
  const seen = new Set();
  const blocks = [];
  for (const sel of msgSelectors) {
    for (const el of document.querySelectorAll(sel)) {
      if (seen.has(el)) continue;
      seen.add(el);
      const txt = (el.innerText || el.textContent || '').trim();
      if (txt) blocks.push(txt);
    }
  }
  const stopSelectors = [
    'button[aria-label*="停止"]',
    'button[aria-label*="Stop"]',
    '[data-testid*="stop"]',
    '[data-testid*="cancel"]',
    'button[class*="stop"]'
  ];
  let generating = false;
  for (const sel of stopSelectors) {
    const btn = document.querySelector(sel);
    if (btn && !btn.disabled && btn.offsetParent !== null) {
      generating = true;
      break;
    }
  }
  const bodyText = document.body ? (document.body.innerText || '') : '';
  const needsLogin = /扫码登录|手机号登录|请先登录|Sign\s*in\s*to\s*continue/i.test(bodyText)
    && !document.querySelector('textarea, [contenteditable="true"], [role="textbox"]');
  return {
    count: blocks.length,
    lastText: blocks.length ? blocks[blocks.length - 1] : '',
    allTail: blocks.slice(-3),
    generating,
    needsLogin,
    title: document.title || ''
  };
})()
"""


def _build_focus_input_js() -> str:
    return r"""
(() => {
  const candidates = Array.from(
    document.querySelectorAll('textarea, [contenteditable="true"], [role="textbox"]')
  ).filter(el => !el.disabled && !el.readOnly);
  if (!candidates.length) {
    return { ok: false, reason: '未在桌面窗口中找到可输入的聊天框（请确认已进入对话页并完成登录）' };
  }
  const target = candidates[candidates.length - 1];
  target.focus();
  if (target.tagName === 'TEXTAREA' || target.tagName === 'INPUT') {
    const proto = target.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    if (setter) setter.call(target, '');
    else target.value = '';
    target.dispatchEvent(new Event('input', { bubbles: true }));
    return { ok: true, kind: 'textarea' };
  }
  const range = document.createRange();
  range.selectNodeContents(target);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  document.execCommand('delete', false, null);
  return { ok: true, kind: 'contenteditable' };
})()
"""


def _build_set_textarea_and_submit_js(prompt_text: str) -> str:
    encoded = json.dumps(prompt_text, ensure_ascii=False)
    return f"""
(() => {{
  const text = {encoded};
  const candidates = Array.from(
    document.querySelectorAll('textarea, [contenteditable="true"], [role="textbox"]')
  ).filter(el => !el.disabled && !el.readOnly);
  if (!candidates.length) return {{ submitted: false, error: '未找到聊天输入框' }};
  const target = candidates[candidates.length - 1];
  if (target.tagName === 'TEXTAREA' || target.tagName === 'INPUT') {{
    const proto = target.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    if (setter) setter.call(target, text);
    else target.value = text;
    target.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: text, inputType: 'insertText' }}));
    target.dispatchEvent(new Event('change', {{ bubbles: true }}));
  }}
  const sendSelectors = [
    '[data-testid*="send"]',
    '[data-testid*="submit"]',
    'button[aria-label*="发送"]',
    'button[aria-label*="Send"]',
    'button[type="submit"]',
    'button[class*="send"]'
  ];
  for (const sel of sendSelectors) {{
    const btns = Array.from(document.querySelectorAll(sel)).filter(b => !b.disabled);
    if (btns.length) {{
      btns[btns.length - 1].click();
      return {{ submitted: true, via: 'button' }};
    }}
  }}
  const evOpts = {{ key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }};
  target.dispatchEvent(new KeyboardEvent('keydown', evOpts));
  target.dispatchEvent(new KeyboardEvent('keypress', evOpts));
  target.dispatchEvent(new KeyboardEvent('keyup', evOpts));
  return {{ submitted: true, via: 'enter_key' }};
}})()
"""


_CLICK_STOP_JS = r"""
(() => {
  const stopSelectors = [
    'button[aria-label*="停止"]',
    'button[aria-label*="Stop"]',
    '[data-testid*="stop"]',
    '[data-testid*="cancel"]',
    'button[class*="stop"]'
  ];
  for (const sel of stopSelectors) {
    const btn = document.querySelector(sel);
    if (btn && !btn.disabled) {
      btn.click();
      return true;
    }
  }
  return false;
})()
"""


class DesktopChatboxCdpRunner:
    """Drives a desktop software's real chatbox in the background via local CDP."""

    def __init__(
        self,
        sw_id: str,
        cwd: str,
        *,
        cdp_port: int = 9225,
        app_path: str = "",
        url_keywords: list[str] | None = None,
    ):
        self.sw_id = sw_id
        self.cwd = str(pathlib.Path(cwd).expanduser().resolve())
        self.cdp_port = int(cdp_port)
        self.app_path = app_path
        self.url_keywords = url_keywords or []
        self._interrupted = False

    def inspect_liveness(self, ext_session_id: str = "") -> dict[str, Any]:
        alive = is_cdp_port_open(self.cdp_port)
        reason = "" if alive else f"桌面端调试端口 {self.cdp_port} 未开启"
        return {
            "status": "healthy_waiting" if alive else "dead_socket",
            "healthy": alive,
            "recoverable": not alive,
            "summary": f"运行中 · 桌面端调试端口 {self.cdp_port} 在线" if alive else reason,
            "detail": reason,
            "runner_alive": alive,
            "session_ready": alive,
            "reason": reason,
        }

    def interrupt(self) -> bool:
        self._interrupted = True
        try:
            targets = list_cdp_targets(self.cdp_port, timeout=1.0)
            target = pick_best_page_target(targets, self.url_keywords)
            if target and target.get("webSocketDebuggerUrl"):
                with LocalCdpConnection(target["webSocketDebuggerUrl"], connect_timeout=1.5) as conn:
                    conn.evaluate_js(_CLICK_STOP_JS, timeout=2.0)
            return True
        except Exception:
            return True

    def close(self) -> None:
        pass

    def _run_turn_blocking(
        self,
        *,
        prompt_text: str,
        on_delta: Callable[[str], None] | None,
        on_activity: Callable[[dict[str, Any]], None] | None,
        timeout_sec: float = 180.0,
        allow_external_import: bool = True,
    ) -> dict[str, Any]:
        self._interrupted = False
        started_at = time.time()
        before_files = snapshot_workspace_files(self.cwd)

        if not is_cdp_port_open(self.cdp_port) and self.app_path:
            launch_res = launch_app_with_cdp(self.app_path, self.cdp_port, wait_seconds=5.0)
            if not launch_res.get("ok"):
                raise RuntimeError(str(launch_res.get("error") or "无法连接桌面客户端聊天框"))

        targets = list_cdp_targets(self.cdp_port, timeout=2.5)
        target = pick_best_page_target(targets, self.url_keywords)
        if not target or not target.get("webSocketDebuggerUrl"):
            raise RuntimeError(
                f"未在端口 {self.cdp_port} 找到可用的桌面聊天窗口。请在设置中心点击「启动并连接桌面端」后再试。"
            )

        ws_url = str(target["webSocketDebuggerUrl"])
        with LocalCdpConnection(ws_url, connect_timeout=4.0) as conn:
            if on_activity:
                on_activity({"kind": "status", "label": "已连上桌面软件聊天框，正在后台填入消息…", "short": "填入消息…"})

            # Bind browser downloads inside desktop webview to `<cwd>/outputs/` where supported
            out_dir = pathlib.Path(self.cwd) / "outputs" / self.sw_id
            out_dir.mkdir(parents=True, exist_ok=True)
            for dl_method in ("Browser.setDownloadBehavior", "Page.setDownloadBehavior"):
                try:
                    conn.call(
                        dl_method,
                        {"behavior": "allow", "downloadPath": str(out_dir)},
                        timeout=2.0,
                    )
                    break
                except Exception:
                    continue

            before_dom = conn.evaluate_js(_DOM_SNAPSHOT_JS, timeout=5.0) or {}
            if before_dom.get("needsLogin"):
                raise RuntimeError("桌面客户端当前处于未登录状态，请先在可见的桌面软件窗口里登录账号后再发送消息。")

            focus_info = conn.evaluate_js(_build_focus_input_js(), timeout=5.0) or {}
            if not focus_info.get("ok"):
                raise RuntimeError(str(focus_info.get("reason") or "未找到桌面软件聊天输入框"))

            if focus_info.get("kind") == "contenteditable":
                conn.call("Input.insertText", {"text": prompt_text}, timeout=6.0)

            sub_info = conn.evaluate_js(_build_set_textarea_and_submit_js(prompt_text), timeout=6.0) or {}
            if not sub_info.get("submitted"):
                raise RuntimeError(str(sub_info.get("error") or "消息未能提交到桌面聊天框"))

            if on_activity:
                on_activity({"kind": "think", "label": "桌面端正在生成回复…", "short": "生成回复…"})

            prev_count = int(before_dom.get("count") or 0)
            prev_last = str(before_dom.get("lastText") or "")
            emitted_len = 0
            latest_reply = ""
            stable_ticks = 0
            deadline = time.monotonic() + timeout_sec

            while time.monotonic() < deadline:
                if self._interrupted:
                    try:
                        conn.evaluate_js(_CLICK_STOP_JS, timeout=2.0)
                    except Exception:
                        pass
                    break

                time.sleep(0.25)
                snap = conn.evaluate_js(_DOM_SNAPSHOT_JS, timeout=5.0) or {}
                cur_count = int(snap.get("count") or 0)
                cur_last = str(snap.get("lastText") or "")
                generating = bool(snap.get("generating"))

                # Detect new assistant bubble (or updated last bubble that differs from prompt_text & prev_last)
                has_new_reply = False
                if cur_count > prev_count and cur_last.strip() and cur_last.strip() != prompt_text.strip():
                    has_new_reply = True
                elif cur_last and cur_last != prev_last and cur_last.strip() != prompt_text.strip():
                    has_new_reply = True

                if has_new_reply:
                    if cur_last != latest_reply:
                        if cur_last.startswith(latest_reply):
                            delta = cur_last[emitted_len:]
                        else:
                            delta = cur_last
                            emitted_len = 0
                        latest_reply = cur_last
                        emitted_len = len(latest_reply)
                        stable_ticks = 0
                        if delta and on_delta:
                            on_delta(delta)
                    else:
                        stable_ticks += 1
                        # Consider complete once generating indicator disappears and text hasn't grown for ~1.25s
                        if not generating and stable_ticks >= 5 and latest_reply.strip():
                            break
                        # Fallback settle if stop button selector wasn't matched (~3.0s idle)
                        if stable_ticks >= 12 and latest_reply.strip():
                            break

        new_files = collect_new_artifacts(
            self.cwd,
            before_files,
            reply_text=latest_reply,
            started_at=started_at,
            output_subdir=self.sw_id,
            allow_external_import=allow_external_import,
        )
        return {
            "ext_session_id": f"cdp-{self.sw_id}-{self.cdp_port}",
            "text": latest_reply,
            "thought": "",
            "tokens": max(20, (len(prompt_text) + len(latest_reply)) // 3),
            "interrupted": self._interrupted,
            "quota": None,
            "output_files": new_files,
        }

    async def run_turn(
        self,
        *,
        prompt_text: str,
        ext_session_id: str = "",
        model: str = "",
        effort: str = "",
        effective_perm: str = "read",
        danger_patterns: list[str] | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_thought: Callable[[str], None] | None = None,
        on_read_file: Callable[[str], None] | None = None,
        on_activity: Callable[[dict[str, Any]], None] | None = None,
        external_activity_ts: Callable[[], float] | None = None,
        on_approval: Callable[[dict[str, Any]], asyncio.Future] | None = None,
        image_attachments: list[dict[str, str]] | None = None,
        on_session_recreated: Callable[[], str] | None = None,
        extra_read_roots: list[str] | None = None,
        denied_subpaths: list[str] | None = None,
        timeout: float = 180.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()

        def _safe_delta(chunk: str) -> None:
            if on_delta and chunk:
                loop.call_soon_threadsafe(on_delta, chunk)

        def _safe_activity(info: dict[str, Any]) -> None:
            if on_activity and info:
                loop.call_soon_threadsafe(on_activity, info)

        return await loop.run_in_executor(
            None,
            lambda: self._run_turn_blocking(
                prompt_text=prompt_text,
                on_delta=_safe_delta if on_delta else None,
                on_activity=_safe_activity if on_activity else None,
                timeout_sec=float(timeout or 180.0),
                allow_external_import=(effective_perm != "read"),
            ),
        )
