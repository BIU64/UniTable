"""Authenticated browser-hosted web tool runner & generated file retriever (`S16-v0.2`).

Supports calling web-based creative/workflow tools such as Google Flow (`labs.google/fx/tools/flow`)
and retrieving generated videos, images, audio, or documents back into `<group_workspace>/outputs/`:

1. `antigravity_browser`: Reuses the user's logged-in browser inside Antigravity (`agy`) to execute
   the web task and save generated artifacts directly into `<cwd>/outputs/<subdir>/`.
2. `local_chrome_cdp`: Uses a persistent local Chrome/Edge profile (`~/.unitable/browser-profiles/<sw_id>`)
   with `Browser.setDownloadBehavior` pointed to `<cwd>/outputs/<subdir>/`.

Safety rule: If a login screen or verification challenge is encountered, pause immediately and ask
the user to complete login inside the visible browser window — never attempt to bypass authentication
or anti-bot challenges.
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import subprocess
import sys
import time
import urllib.parse
from typing import Any, Callable

from .artifacts import INCOMPLETE_DOWNLOAD_SUFFIXES, collect_new_artifacts, snapshot_workspace_files
from .cdp_client import LocalCdpConnection, is_cdp_port_open, list_cdp_targets, pick_best_page_target
from .providers import AGY_PATHS, _find_exec, find_local_chrome_binary


def get_browser_profile_dir(sw_id: str) -> pathlib.Path:
    safe_id = re.sub(r"[^a-zA-Z0-9._-]+", "-", sw_id or "web-tool").strip("-") or "web-tool"
    return pathlib.Path.home() / ".unitable" / "browser-profiles" / safe_id


def launch_standalone_chrome_profile(
    sw_id: str,
    target_url: str,
    cdp_port: int = 9231,
    *,
    wait_seconds: float = 5.0,
) -> dict[str, Any]:
    """Open a visible persistent local Chromium/Chrome/Edge window for user login & CDP task execution."""
    port = int(cdp_port)
    profile_dir = get_browser_profile_dir(sw_id)
    profile_dir.mkdir(parents=True, exist_ok=True)

    if is_cdp_port_open(port):
        return {
            "ok": True,
            "already_running": True,
            "cdp_port": port,
            "profile_dir": str(profile_dir),
            "note": f"本机独立浏览器窗口已连接（端口 {port}），若尚未登录请在该浏览器窗口内完成登录。",
        }

    chrome_bin = find_local_chrome_binary()
    if not chrome_bin:
        return {
            "ok": False,
            "cdp_port": port,
            "error": "未检测到本机 Chrome / Edge / Chromium 浏览器；你可以改选「复用 Antigravity 内置浏览器」或先安装浏览器。",
        }

    cmd = [
        chrome_bin,
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={port}",
        f"--remote-allow-origins=http://127.0.0.1:{port}",
        "--no-first-run",
        "--no-default-browser-check",
        target_url or "about:blank",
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
                "profile_dir": str(profile_dir),
                "note": f"已打开专属浏览器窗口并前往 {target_url}，请在窗口中完成一次账号登录（登录状态会自动保存）。",
            }
        time.sleep(0.3)

    return {
        "ok": False,
        "launched": True,
        "cdp_port": port,
        "error": f"已尝试打开浏览器，但调试端口 {port} 暂未响应，请稍后重试。",
    }


def build_antigravity_web_tool_prompt(
    *,
    tool_name: str,
    target_url: str,
    output_dir: pathlib.Path,
    user_prompt: str,
) -> str:
    """Construct the delegation instruction for Antigravity (`agy`) to run a web tool in its built-in browser."""
    return (
        f"[Web Tool Execution & Artifact Retrieval]\n"
        f"- Target web application: {tool_name} ({target_url})\n"
        f"- Required output directory: {output_dir}\n\n"
        f"Instructions:\n"
        f"1. Use your built-in browser to open {target_url}.\n"
        f"2. Check if the user is already signed in. If the page requires account sign-in, two-step verification, "
        f"or any human verification challenge, STOP immediately without attempting to bypass it, and clearly tell "
        f"the user in plain Chinese to sign in inside Antigravity's browser pane first.\n"
        f"3. Once inside the authenticated {tool_name} workspace, carry out the user's request below.\n"
        f"4. Export or download all generated videos (.mp4/.webm), images (.png/.webp/.jpg), audio, or files, "
        f"and copy or save every generated file into `{output_dir}` (create the directory if needed).\n"
        f"5. Summarize the result in plain Chinese and list the exact saved file paths inside `{output_dir}`.\n\n"
        f"User request:\n{user_prompt}"
    )


_WEB_AUTH_CHECK_JS = r"""
(() => {
  const href = String(location.href || '');
  const title = String(document.title || '');
  const body = document.body ? String(document.body.innerText || '') : '';
  const onAuthHost = /accounts\.google\.com|login\.|signin|passport\./i.test(href);
  const hasInput = Boolean(document.querySelector('textarea, [contenteditable="true"], [role="textbox"], input[type="text"]'));
  const hasCaptcha = Boolean(
    document.querySelector('iframe[src*="recaptcha"], iframe[src*="turnstile"], iframe[src*="hcaptcha"], .g-recaptcha')
  );
  if (hasCaptcha) {
    return { blocked: true, reason: '目标网页出现人工验证控件，已按安全规范暂停，请在可见浏览器窗口内自行完成后再试。' };
  }
  if (onAuthHost) {
    return { blocked: true, reason: '目标网页尚未登录账号，请在打开的浏览器窗口中完成登录后再发送任务。' };
  }
  if (!hasInput && /Sign in|登录账号|立即登录/i.test(body.slice(0, 1200))) {
    return { blocked: true, reason: '当前处于网页登录引导页，请先在可见浏览器窗口中登录账号并进入创作界面后再试。' };
  }
  return { blocked: false, href, title, hasInput };
})()
"""


def _build_web_submit_js(prompt_text: str) -> str:
    encoded = json.dumps(prompt_text, ensure_ascii=False)
    return f"""
(() => {{
  const text = {encoded};
  const inputs = Array.from(
    document.querySelectorAll('textarea, [contenteditable="true"], [role="textbox"], input[type="text"]')
  ).filter(el => !el.disabled && !el.readOnly);
  if (!inputs.length) {{
    return {{ ok: false, error: '未在当前网页中找到提示词输入框，请确认浏览器已进入工具主界面' }};
  }}
  const target = inputs[inputs.length - 1];
  target.focus();
  if (target.tagName === 'TEXTAREA' || target.tagName === 'INPUT') {{
    const proto = target.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    if (setter) setter.call(target, text);
    else target.value = text;
    target.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: text, inputType: 'insertText' }}));
    target.dispatchEvent(new Event('change', {{ bubbles: true }}));
  }} else {{
    target.textContent = text;
    target.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: text, inputType: 'insertText' }}));
  }}
  const btnSelectors = [
    'button[aria-label*="Create"]',
    'button[aria-label*="Generate"]',
    'button[aria-label*="Send"]',
    'button[aria-label*="生成"]',
    'button[aria-label*="创建"]',
    'button[aria-label*="发送"]',
    'button[type="submit"]',
    '[data-testid*="generate"]',
    '[data-testid*="submit"]'
  ];
  for (const sel of btnSelectors) {{
    const btns = Array.from(document.querySelectorAll(sel)).filter(b => !b.disabled);
    if (btns.length) {{
      btns[btns.length - 1].click();
      return {{ ok: true, via: 'button' }};
    }}
  }}
  const evOpts = {{ key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }};
  target.dispatchEvent(new KeyboardEvent('keydown', evOpts));
  target.dispatchEvent(new KeyboardEvent('keyup', evOpts));
  return {{ ok: true, via: 'enter' }};
}})()
"""


_WEB_RESULT_HARVEST_JS = r"""
(() => {
  // Click obvious Download / Export buttons for newly rendered results if present and not yet clicked
  const dlSelectors = [
    'a[download]',
    'button[aria-label*="Download"]',
    'button[aria-label*="下载"]',
    '[data-testid*="download"]'
  ];
  let clickedDownload = false;
  for (const sel of dlSelectors) {
    const els = Array.from(document.querySelectorAll(sel));
    if (els.length) {
      const last = els[els.length - 1];
      if (!last.dataset.unitableDownloaded) {
        last.dataset.unitableDownloaded = '1';
        last.click();
        clickedDownload = true;
        break;
      }
    }
  }
  const busy = Boolean(
    document.querySelector('[aria-busy="true"], [role="progressbar"], [class*="loading"], [class*="generating"]')
  );
  const statusNodes = Array.from(
    document.querySelectorAll('[data-testid*="status"], [data-testid*="result"], [role="status"], .result-summary')
  );
  const summary = statusNodes.map(n => (n.innerText || '').trim()).filter(Boolean).slice(-2).join('\n');
  return { busy, clickedDownload, summary };
})()
"""


class WebToolBrowserRunner:
    """Executes tasks on authenticated web tools (such as Google Flow) and retrieves generated files."""

    def __init__(
        self,
        sw_id: str,
        tool_name: str,
        cwd: str,
        *,
        target_url: str,
        browser_host: str = "antigravity_browser",
        cdp_port: int = 9231,
        output_subdir: str = "flow",
        agy_binary: str = "",
        delegate_runner_factory: Callable[[str, str], Any] | None = None,
    ):
        self.sw_id = sw_id
        self.tool_name = tool_name
        self.cwd = str(pathlib.Path(cwd).expanduser().resolve())
        self.target_url = target_url
        self.browser_host = browser_host or "antigravity_browser"
        self.cdp_port = int(cdp_port)
        self.output_subdir = re.sub(r"[^a-zA-Z0-9._-]+", "-", output_subdir or sw_id).strip("-") or "web"
        self.agy_binary = agy_binary or _find_exec(AGY_PATHS, "agy")
        self._delegate_factory = delegate_runner_factory
        self._delegate_runner: Any = None
        self._interrupted = False

    def inspect_liveness(self, ext_session_id: str = "") -> dict[str, Any]:
        if self.browser_host == "antigravity_browser":
            ok = bool(self.agy_binary)
            reason = "" if ok else "未找到 Antigravity 程序，无法复用其内置浏览器"
            return {
                "status": "healthy_waiting" if ok else "process_exited",
                "healthy": ok,
                "recoverable": not ok,
                "summary": "运行中 · 复用 Antigravity 内置浏览器" if ok else reason,
                "detail": reason,
                "runner_alive": ok,
                "session_ready": ok,
                "reason": reason,
            }
        ok = is_cdp_port_open(self.cdp_port)
        reason = "" if ok else f"本机独立浏览器端口 {self.cdp_port} 尚未打开"
        return {
            "status": "healthy_waiting" if ok else "dead_socket",
            "healthy": ok,
            "recoverable": not ok,
            "summary": f"运行中 · 本机独立浏览器端口 {self.cdp_port} 在线" if ok else reason,
            "detail": reason,
            "runner_alive": ok,
            "session_ready": ok,
            "reason": reason,
        }

    def interrupt(self) -> bool:
        self._interrupted = True
        if self._delegate_runner is not None and hasattr(self._delegate_runner, "interrupt"):
            try:
                return bool(self._delegate_runner.interrupt())
            except Exception:
                return True
        return True

    def close(self) -> None:
        if self._delegate_runner is not None and hasattr(self._delegate_runner, "close"):
            try:
                self._delegate_runner.close()
            except Exception:
                pass
            self._delegate_runner = None

    def _run_local_chrome_turn_blocking(
        self,
        *,
        prompt_text: str,
        on_delta: Callable[[str], None] | None,
        on_activity: Callable[[dict[str, Any]], None] | None,
        timeout_sec: float,
        allow_external_import: bool = True,
    ) -> dict[str, Any]:
        self._interrupted = False
        started_at = time.time()
        out_dir = pathlib.Path(self.cwd) / "outputs" / self.output_subdir
        out_dir.mkdir(parents=True, exist_ok=True)
        before_files = snapshot_workspace_files(self.cwd)

        if not is_cdp_port_open(self.cdp_port):
            launch_res = launch_standalone_chrome_profile(
                self.sw_id, self.target_url, self.cdp_port, wait_seconds=5.0
            )
            if not launch_res.get("ok"):
                raise RuntimeError(str(launch_res.get("error") or "无法启动本机独立浏览器"))

        parsed_target = urllib.parse.urlparse(self.target_url)
        host_kw = [parsed_target.netloc] if parsed_target.netloc else []
        targets = list_cdp_targets(self.cdp_port, timeout=2.5)
        target = pick_best_page_target(targets, host_kw)
        if not target or not target.get("webSocketDebuggerUrl"):
            raise RuntimeError("未找到可用的浏览器标签页，请在设置中心点击「打开浏览器登录」后再试。")

        with LocalCdpConnection(str(target["webSocketDebuggerUrl"]), connect_timeout=4.0) as conn:
            conn.call("Page.enable", {}, timeout=3.0)
            for dl_method in ("Browser.setDownloadBehavior", "Page.setDownloadBehavior"):
                try:
                    conn.call(
                        dl_method,
                        {"behavior": "allow", "downloadPath": str(out_dir), "eventsEnabled": True},
                        timeout=3.0,
                    )
                    break
                except Exception:
                    continue

            cur_href = str(conn.evaluate_js("location.href", timeout=3.0) or "")
            if parsed_target.netloc and parsed_target.netloc not in cur_href:
                if on_activity:
                    on_activity({"kind": "status", "label": f"正在打开 {self.tool_name} 网页…", "short": "打开网页…"})
                conn.call("Page.navigate", {"url": self.target_url}, timeout=8.0)
                time.sleep(1.2)

            auth_state = conn.evaluate_js(_WEB_AUTH_CHECK_JS, timeout=4.0) or {}
            if auth_state.get("blocked"):
                msg = str(auth_state.get("reason") or f"请先在可见浏览器窗口中登录 {self.tool_name} 后再继续。")
                if on_delta:
                    on_delta(msg)
                return {
                    "ext_session_id": f"web-{self.sw_id}",
                    "text": msg,
                    "thought": "",
                    "tokens": 30,
                    "interrupted": False,
                    "quota": None,
                    "output_files": [],
                }

            if on_activity:
                on_activity({"kind": "write", "label": f"正在向 {self.tool_name} 提交生成任务…", "short": "提交任务…"})
            sub_res = conn.evaluate_js(_build_web_submit_js(prompt_text), timeout=5.0) or {}
            if not sub_res.get("ok"):
                raise RuntimeError(str(sub_res.get("error") or f"未能在 {self.tool_name} 页面提交内容"))

            if on_activity:
                on_activity({"kind": "think", "label": f"{self.tool_name} 正在生成并等待取回文件…", "short": "生成与取回…"})

            deadline = time.monotonic() + timeout_sec
            summary_txt = ""
            idle_after_file_ticks = 0

            while time.monotonic() < deadline:
                if self._interrupted:
                    break
                time.sleep(0.4)
                harv = conn.evaluate_js(_WEB_RESULT_HARVEST_JS, timeout=4.0) or {}
                if harv.get("summary"):
                    summary_txt = str(harv["summary"])
                busy = bool(harv.get("busy"))

                # Check if any `.crdownload` is still in progress vs completed files in `out_dir`
                in_progress = any(
                    p.name.lower().endswith(INCOMPLETE_DOWNLOAD_SUFFIXES)
                    for p in out_dir.iterdir()
                    if p.is_file()
                )
                cur_new = collect_new_artifacts(
                    self.cwd,
                    before_files,
                    started_at=started_at,
                    output_subdir=self.output_subdir,
                )
                if cur_new and not in_progress and not busy:
                    idle_after_file_ticks += 1
                    if idle_after_file_ticks >= 2:
                        break
                elif not busy and summary_txt and not in_progress:
                    idle_after_file_ticks += 1
                    if idle_after_file_ticks >= 4:
                        break

        retrieved_files = collect_new_artifacts(
            self.cwd,
            before_files,
            reply_text=summary_txt,
            started_at=started_at,
            output_subdir=self.output_subdir,
            allow_external_import=allow_external_import,
        )
        if retrieved_files:
            files_bullet = "\n".join(f"- `{p}`" for p in retrieved_files)
            reply_body = (
                f"{summary_txt}\n\n已从 {self.tool_name} 取回生成文件并保存到当前协作组：\n{files_bullet}".strip()
            )
        else:
            reply_body = summary_txt or f"已在 {self.tool_name} 提交请求（暂未检测到新下载文件）。"

        if on_delta and reply_body:
            on_delta(reply_body)

        return {
            "ext_session_id": f"web-{self.sw_id}",
            "text": reply_body,
            "thought": "",
            "tokens": max(25, (len(prompt_text) + len(reply_body)) // 3),
            "interrupted": self._interrupted,
            "quota": None,
            "output_files": retrieved_files,
        }

    async def run_turn(
        self,
        *,
        prompt_text: str,
        ext_session_id: str = "",
        model: str = "",
        effort: str = "",
        effective_perm: str = "write",
        danger_patterns: list[str] | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_thought: Callable[[str], None] | None = None,
        on_read_file: Callable[[str], None] | None = None,
        on_activity: Callable[[dict[str, Any]], None] | None = None,
        external_activity_ts: Callable[[], float] | None = None,
        on_approval: Callable[[dict[str, Any]], asyncio.Future] | None = None,
        image_attachments: list[dict[str, str]] | None = None,
        on_session_id: Callable[[str], None] | None = None,
        on_session_recreated: Callable[[], str] | None = None,
        extra_read_roots: list[str] | None = None,
        denied_subpaths: list[str] | None = None,
        timeout: float = 240.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if self.browser_host == "antigravity_browser":
            started_at = time.time()
            out_dir = pathlib.Path(self.cwd) / "outputs" / self.output_subdir
            out_dir.mkdir(parents=True, exist_ok=True)
            before_files = snapshot_workspace_files(self.cwd)

            if self._delegate_runner is None:
                if self._delegate_factory is not None:
                    self._delegate_runner = self._delegate_factory(self.agy_binary, self.cwd)
                else:
                    if not self.agy_binary:
                        raise RuntimeError(
                            f"本机未找到 Antigravity 程序，无法复用其内置浏览器调用 {self.tool_name}。"
                            "请在设置中心将该工具切换为「本机独立浏览器」并点击登录。"
                        )
                    from .core_runners import AcpSessionRunner

                    self._delegate_runner = AcpSessionRunner(
                        "antigravity",
                        [self.agy_binary, "acp", "--stdio"],
                        self.cwd,
                    )

            delegated_prompt = build_antigravity_web_tool_prompt(
                tool_name=self.tool_name,
                target_url=self.target_url,
                output_dir=out_dir,
                user_prompt=prompt_text,
            )
            # Strictly respect caller's permission level (never silently escalate read-only members to write)
            delegate_perm = effective_perm
            allow_ext_import = effective_perm != "read"
            res = await self._delegate_runner.run_turn(
                prompt_text=delegated_prompt,
                ext_session_id=ext_session_id,
                model="",  # Let Antigravity use its active default model
                effort=effort,
                effective_perm=delegate_perm,
                danger_patterns=danger_patterns or [],
                on_delta=on_delta,
                on_thought=on_thought,
                on_read_file=on_read_file,
                on_activity=on_activity,
                external_activity_ts=external_activity_ts,
                on_approval=on_approval,
                image_attachments=image_attachments,
                on_session_id=on_session_id,
                on_session_recreated=on_session_recreated,
                extra_read_roots=extra_read_roots,
                denied_subpaths=denied_subpaths,
                timeout=timeout,
            )
            reply_txt = str(res.get("text") or "")
            retrieved = collect_new_artifacts(
                self.cwd,
                before_files,
                reply_text=reply_txt,
                started_at=started_at,
                output_subdir=self.output_subdir,
                allow_external_import=allow_ext_import,
            )
            existing_out = list(res.get("output_files") or [])
            merged_files = list(dict.fromkeys([*retrieved, *existing_out]))
            res["output_files"] = merged_files
            return res

        loop = asyncio.get_running_loop()

        def _safe_delta(chunk: str) -> None:
            if on_delta and chunk:
                loop.call_soon_threadsafe(on_delta, chunk)

        def _safe_activity(info: dict[str, Any]) -> None:
            if on_activity and info:
                loop.call_soon_threadsafe(on_activity, info)

        return await loop.run_in_executor(
            None,
            lambda: self._run_local_chrome_turn_blocking(
                prompt_text=prompt_text,
                on_delta=_safe_delta if on_delta else None,
                on_activity=_safe_activity if on_activity else None,
                timeout_sec=float(timeout or 240.0),
                allow_external_import=(effective_perm != "read"),
            ),
        )
