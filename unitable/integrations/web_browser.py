"""Authenticated browser runners for External Web Tools (Google Flow & extensible browser apps).

Supports two shared local browser hosts (reused across all external web tools):
1. `chrome_daily_cdp` (Recommended default): Connects directly to the user's everyday Google Chrome
   via Chrome 144+ `chrome://inspect/#remote-debugging` (`DevToolsActivePort`) — zero re-login,
   zero third-party AI token burn, background tab operation without stealing OS focus.
2. `local_chrome_cdp` (Fallback): Launches a single shared persistent standalone Chrome window
   (`~/.unitable/browser-profiles/shared-web`) so logging in once serves Google Flow and any future external web tools together.
3. `antigravity_browser` (Legacy compatibility only): Delegates to `agy` when explicitly configured.

Safety rule: If a login screen or verification challenge is encountered, pause immediately and ask
the user to complete it inside the visible browser window — never attempt to bypass authentication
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
from .cdp_client import (
    BrowserTabSession,
    LocalCdpConnection,
    is_cdp_port_open,
    list_cdp_targets,
    pick_best_page_target,
    probe_browser_cdp_connection,
)
from .providers import AGY_PATHS, SHARED_WEB_BROWSER_PORT, _find_exec, find_local_chrome_binary

CHROME_REMOTE_DEBUG_URL = "chrome://inspect/#remote-debugging"


def get_shared_browser_profile_dir() -> pathlib.Path:
    """Single shared persistent Chrome profile directory reused across all external web tools."""
    return pathlib.Path.home() / ".unitable" / "browser-profiles" / "shared-web"


def get_browser_profile_dir(sw_id: str) -> pathlib.Path:
    """Return shared persistent Chrome profile dir (legacy per-sw signature kept for compatibility)."""
    _ = sw_id
    return get_shared_browser_profile_dir()


def launch_standalone_chrome_profile(
    sw_id: str,
    target_url: str,
    cdp_port: int = SHARED_WEB_BROWSER_PORT,
    *,
    wait_seconds: float = 5.0,
) -> dict[str, Any]:
    """Open (or reuse) the visible shared persistent local Chromium/Chrome/Edge window for login & CDP."""
    port = int(cdp_port or SHARED_WEB_BROWSER_PORT)
    profile_dir = get_shared_browser_profile_dir()
    profile_dir.mkdir(parents=True, exist_ok=True)

    if is_cdp_port_open(port):
        # If already running, try opening or focusing target_url inside that window
        opened_tab = ""
        if target_url:
            try:
                parsed = urllib.parse.urlparse(target_url)
                kws = [parsed.netloc] if parsed.netloc else []
                with BrowserTabSession(
                    host_mode="local_chrome_cdp",
                    cdp_port=port,
                    target_url=target_url,
                    url_keywords=kws,
                    create_if_missing=True,
                    activate=True,
                    connect_timeout=2.5,
                ) as sess:
                    opened_tab = sess.target_id
            except Exception:
                pass
        return {
            "ok": True,
            "already_running": True,
            "cdp_port": port,
            "profile_dir": str(profile_dir),
            "target_id": opened_tab,
            "note": f"共享独立浏览器窗口已连接（端口 {port}），已定位到目标页面。若尚未登录请在该窗口内完成一次登录。",
        }

    chrome_bin = find_local_chrome_binary()
    if not chrome_bin:
        return {
            "ok": False,
            "cdp_port": port,
            "error": "未检测到本机 Chrome / Edge / Chromium 浏览器，请先安装 Google Chrome 或改用已开启远程调试的浏览器。",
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
                "note": f"已打开共享独立 Chrome 窗口并前往 {target_url}。登录一次账号后，所有外部网页工具可直接共用。",
            }
        time.sleep(0.3)

    return {
        "ok": False,
        "launched": True,
        "cdp_port": port,
        "error": f"已尝试打开共享独立 Chrome，但本地调试端口 {port} 暂未响应，请稍后重试。",
    }


def open_or_focus_web_tab(
    *,
    target_url: str,
    host_mode: str = "chrome_daily_cdp",
    cdp_port: int = SHARED_WEB_BROWSER_PORT,
    preferred_target_id: str = "",
    url_keywords: list[str] | None = None,
    sw_id: str = "shared-web",
) -> dict[str, Any]:
    """Open or bring to front the matching browser tab inside either daily Chrome or shared standalone Chrome."""
    mode = (host_mode or "chrome_daily_cdp").strip()
    parsed = urllib.parse.urlparse(target_url or "")
    kws = list(url_keywords or ([parsed.netloc] if parsed.netloc else []))

    if mode == "local_chrome_cdp":
        if not is_cdp_port_open(cdp_port):
            return launch_standalone_chrome_profile(sw_id, target_url, cdp_port=cdp_port)
        try:
            with BrowserTabSession(
                host_mode="local_chrome_cdp",
                cdp_port=cdp_port,
                target_url=target_url,
                url_keywords=kws,
                preferred_target_id=preferred_target_id,
                create_if_missing=True,
                activate=True,
                connect_timeout=3.0,
            ) as sess:
                sess.activate_tab()
                return {
                    "ok": True,
                    "host_mode": mode,
                    "target_id": sess.target_id,
                    "tab_url": sess.tab_url or target_url,
                    "note": "已在共享独立 Chrome 窗口中打开并切换到对应网页标签。",
                }
        except Exception as exc:
            return {"ok": False, "host_mode": mode, "error": f"切换独立浏览器标签失败：{exc}"}

    # Default: daily Chrome via `chrome://inspect/#remote-debugging`
    probe = probe_browser_cdp_connection(host_mode="chrome_daily_cdp", timeout=3.0, interactive=True)
    if not probe.get("ok"):
        return {
            "ok": False,
            "host_mode": "chrome_daily_cdp",
            "needs_chrome_debug_toggle": True,
            "debug_url": CHROME_REMOTE_DEBUG_URL,
            "error": (
                f"尚未连上你的日常 Chrome。请先在日常 Chrome 地址栏打开 {CHROME_REMOTE_DEBUG_URL} "
                "勾选开启远程调试，再点击「测试连接」（首次连接请在 Chrome 弹窗点「允许」）。"
            ),
        }
    try:
        with BrowserTabSession(
            host_mode="chrome_daily_cdp",
            target_url=target_url,
            url_keywords=kws,
            preferred_target_id=preferred_target_id,
            create_if_missing=True,
            activate=True,
            connect_timeout=4.0,
        ) as sess:
            sess.activate_tab()
            return {
                "ok": True,
                "host_mode": "chrome_daily_cdp",
                "target_id": sess.target_id,
                "tab_url": sess.tab_url or target_url,
                "note": "已在你的日常 Chrome 中定位并切换到该网页标签（直接复用已登录账号）。",
            }
    except Exception as exc:
        return {"ok": False, "host_mode": "chrome_daily_cdp", "error": f"在日常 Chrome 打开标签失败：{exc}"}


def build_antigravity_web_tool_prompt(
    *,
    tool_name: str,
    target_url: str,
    output_dir: pathlib.Path,
    user_prompt: str,
) -> str:
    """Construct legacy delegation instruction for Antigravity (`agy`) when explicitly selected."""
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


# ==============================================================================
# Shared DOM Helpers (Shadow-DOM aware, Auth/Captcha Safe-Stop)
# ==============================================================================

_WEB_AUTH_CHECK_JS = r"""
(() => {
  const href = String(location.href || '');
  const title = String(document.title || '');
  const body = document.body ? String(document.body.innerText || '') : '';
  const onAuthHost = /accounts\.google\.com|login\.|signin|passport\./i.test(href);
  function queryDeepAll(sel, root = document) {
    const out = [];
    const stack = [root];
    while (stack.length) {
      const cur = stack.pop();
      if (!cur || !cur.querySelectorAll) continue;
      for (const el of cur.querySelectorAll(sel)) out.push(el);
      for (const el of cur.querySelectorAll('*')) {
        if (el.shadowRoot) stack.push(el.shadowRoot);
      }
    }
    return out;
  }
  const hasInput = queryDeepAll('textarea, [contenteditable="true"], [role="textbox"], div.ql-editor, input[type="text"]').some(
    el => !el.disabled && !el.readOnly
  );
  const hasCaptcha = Boolean(
    document.querySelector('iframe[src*="recaptcha"], iframe[src*="turnstile"], iframe[src*="hcaptcha"], .g-recaptcha')
  );
  if (hasCaptcha) {
    return { blocked: true, kind: 'captcha', href, title, reason: '目标网页出现人工验证控件，已按安全规范暂停，请在可见浏览器窗口内自行完成后再试。' };
  }
  if (onAuthHost) {
    return { blocked: true, kind: 'login', href, title, reason: '目标网页尚未登录账号，请在打开的浏览器窗口中完成登录后再发送任务。' };
  }
  if (!hasInput && /Sign in|登录账号|立即登录/i.test(body.slice(0, 1400))) {
    return { blocked: true, kind: 'login', href, title, reason: '当前处于网页登录引导页，请先在可见浏览器窗口中登录账号并进入主界面后再试。' };
  }
  return { blocked: false, kind: '', href, title, hasInput };
})()
"""


def _build_web_submit_js(prompt_text: str) -> str:
    encoded = json.dumps(prompt_text, ensure_ascii=False)
    return f"""
(() => {{
  const text = {encoded};
  function queryDeepAll(sel, root = document) {{
    const out = [];
    const stack = [root];
    while (stack.length) {{
      const cur = stack.pop();
      if (!cur || !cur.querySelectorAll) continue;
      for (const el of cur.querySelectorAll(sel)) out.push(el);
      for (const el of cur.querySelectorAll('*')) {{
        if (el.shadowRoot) stack.push(el.shadowRoot);
      }}
    }}
    return out;
  }}
  const inputs = queryDeepAll('textarea, [contenteditable="true"], [role="textbox"], input[type="text"]').filter(
    el => !el.disabled && !el.readOnly && el.offsetParent !== null
  );
  if (!inputs.length) {{
    return {{ ok: false, error: '未在当前网页中找到提示词输入框，请确认浏览器已进入工具创作界面' }};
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
    const btns = queryDeepAll(sel).filter(b => !b.disabled && b.getAttribute('aria-disabled') !== 'true' && b.offsetParent !== null);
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
  function queryDeepAll(sel, root = document) {
    const out = [];
    const stack = [root];
    while (stack.length) {
      const cur = stack.pop();
      if (!cur || !cur.querySelectorAll) continue;
      for (const el of cur.querySelectorAll(sel)) out.push(el);
      for (const el of cur.querySelectorAll('*')) {
        if (el.shadowRoot) stack.push(el.shadowRoot);
      }
    }
    return out;
  }
  const dlSelectors = [
    'a[download]',
    'button[aria-label*="Download"]',
    'button[aria-label*="下载"]',
    'button[aria-label*="Export"]',
    '[data-testid*="download"]'
  ];
  let clickedDownload = false;
  for (const sel of dlSelectors) {
    const els = queryDeepAll(sel).filter(e => !e.disabled && e.offsetParent !== null);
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
  const busy = queryDeepAll('[aria-busy="true"], [role="progressbar"], [class*="loading"], [class*="generating"]').some(
    e => e.offsetParent !== null
  );
  const errNodes = queryDeepAll('[role="alert"], [class*="error-banner"], [class*="error-message"]').filter(
    e => e.offsetParent !== null && (e.innerText || '').trim().length > 2
  );
  const errorText = errNodes.map(n => (n.innerText || '').trim()).slice(-1)[0] || '';
  const statusNodes = queryDeepAll('[data-testid*="status"], [data-testid*="result"], [role="status"], .result-summary');
  const summary = statusNodes.map(n => (n.innerText || '').trim()).filter(Boolean).slice(-2).join('\n');
  const mediaCount = queryDeepAll('video[src], video source[src], img[src^="blob:"], img[src*="googleusercontent"]').length;
  return {
    busy,
    clickedDownload,
    summary,
    errorText,
    mediaCount,
    href: String(document.URL || '')
  };
})()
"""


# ==============================================================================
# 2. External Web Tool Async Submission & Polling Primitives (Google Flow, etc.)
# ==============================================================================

def submit_web_tool_task(
    *,
    tool_id: str,
    tool_name: str,
    target_url: str,
    prompt_text: str,
    workspace_dir: str,
    output_subdir: str = "flow",
    host_mode: str = "chrome_daily_cdp",
    cdp_port: int = SHARED_WEB_BROWSER_PORT,
    preferred_target_id: str = "",
    url_keywords: list[str] | None = None,
) -> dict[str, Any]:
    """Submit a non-blocking task to an external web tool tab and return tab handle for background polling."""
    out_sub = re.sub(r"[^a-zA-Z0-9._-]+", "-", output_subdir or tool_id).strip("-") or "web"
    out_dir = pathlib.Path(workspace_dir).expanduser().resolve() / "outputs" / out_sub
    out_dir.mkdir(parents=True, exist_ok=True)
    parsed = urllib.parse.urlparse(target_url or "")
    kws = list(url_keywords or ([parsed.netloc] if parsed.netloc else []))

    if host_mode == "local_chrome_cdp" and not is_cdp_port_open(cdp_port):
        lres = launch_standalone_chrome_profile(tool_id, target_url, cdp_port=cdp_port, wait_seconds=5.0)
        if not lres.get("ok"):
            return {
                "ok": False,
                "needs_user_action": True,
                "reason": str(lres.get("error") or "无法启动本机共享独立 Chrome"),
                "output_dir": str(out_dir),
            }

    try:
        with BrowserTabSession(
            host_mode=host_mode,
            cdp_port=cdp_port,
            target_url=target_url,
            url_keywords=kws,
            preferred_target_id=preferred_target_id,
            create_if_missing=True,
            activate=False,
            connect_timeout=4.0,
        ) as sess:
            if sess.created_new_tab:
                time.sleep(1.5)
            try:
                sess.call("Page.enable", {}, timeout=3.0)
            except Exception:
                pass
            sess.set_download_dir(out_dir)

            cur_href = str(sess.evaluate_js("location.href", timeout=3.5) or "")
            if parsed.netloc and parsed.netloc not in cur_href:
                sess.call("Page.navigate", {"url": target_url}, timeout=8.0)
                time.sleep(1.5)
                cur_href = str(sess.evaluate_js("location.href", timeout=3.5) or target_url)

            auth_state = sess.evaluate_js(_WEB_AUTH_CHECK_JS, timeout=4.5) or {}
            if auth_state.get("blocked"):
                return {
                    "ok": False,
                    "needs_user_action": True,
                    "reason": str(auth_state.get("reason") or f"请先在浏览器中登录 {tool_name} 或完成验证"),
                    "tab_target_id": sess.target_id,
                    "tab_url": str(auth_state.get("href") or cur_href or target_url),
                    "output_dir": str(out_dir),
                }

            sub_res = sess.evaluate_js(_build_web_submit_js(prompt_text), timeout=6.0) or {}
            if not sub_res.get("ok"):
                return {
                    "ok": False,
                    "needs_user_action": True,
                    "reason": str(sub_res.get("error") or f"未能在 {tool_name} 页面自动提交提示词，请点「切到网页查看」确认界面"),
                    "tab_target_id": sess.target_id,
                    "tab_url": cur_href or target_url,
                    "output_dir": str(out_dir),
                }

            return {
                "ok": True,
                "needs_user_action": False,
                "tab_target_id": sess.target_id,
                "tab_url": cur_href or target_url,
                "output_dir": str(out_dir),
                "progress_text": f"已提交到 {tool_name} 网页，正在后台持续监视生成进展…",
            }
    except Exception as exc:
        return {
            "ok": False,
            "needs_user_action": True,
            "reason": str(exc),
            "output_dir": str(out_dir),
        }


def poll_web_tool_task(
    *,
    tool_id: str,
    tool_name: str,
    target_url: str,
    workspace_dir: str,
    output_subdir: str,
    before_files: set[str],
    started_at: float,
    host_mode: str = "chrome_daily_cdp",
    cdp_port: int = SHARED_WEB_BROWSER_PORT,
    tab_target_id: str = "",
    url_keywords: list[str] | None = None,
    allow_external_import: bool = True,
) -> dict[str, Any]:
    """Perform one non-blocking status inspection & download harvest on an active external web tool tab."""
    out_sub = re.sub(r"[^a-zA-Z0-9._-]+", "-", output_subdir or tool_id).strip("-") or "web"
    out_dir = pathlib.Path(workspace_dir).expanduser().resolve() / "outputs" / out_sub
    out_dir.mkdir(parents=True, exist_ok=True)
    parsed = urllib.parse.urlparse(target_url or "")
    kws = list(url_keywords or ([parsed.netloc] if parsed.netloc else []))

    try:
        with BrowserTabSession(
            host_mode=host_mode,
            cdp_port=cdp_port,
            target_url=target_url,
            url_keywords=kws,
            preferred_target_id=tab_target_id,
            create_if_missing=False,
            activate=False,
            connect_timeout=3.5,
        ) as sess:
            sess.set_download_dir(out_dir)
            auth_state = sess.evaluate_js(_WEB_AUTH_CHECK_JS, timeout=4.0) or {}
            if auth_state.get("blocked"):
                return {
                    "state": "needs_user_action",
                    "reason": str(auth_state.get("reason") or f"{tool_name} 页面需要你完成登录或验证"),
                    "tab_target_id": sess.target_id,
                    "tab_url": str(auth_state.get("href") or target_url),
                    "output_files": [],
                }

            harv_raw = sess.evaluate_js(_WEB_RESULT_HARVEST_JS, timeout=4.5)
            harv = harv_raw if isinstance(harv_raw, dict) else {}
            busy = bool(harv.get("busy"))
            summary = str(harv.get("summary") or "").strip()
            err_txt = str(harv.get("errorText") or "").strip()
            cur_href = str(harv.get("href") or sess.tab_url or target_url)

            in_progress = any(
                p.name.lower().endswith(INCOMPLETE_DOWNLOAD_SUFFIXES)
                for p in out_dir.iterdir()
                if p.is_file()
            )
            retrieved = collect_new_artifacts(
                workspace_dir,
                before_files,
                reply_text=summary,
                started_at=started_at,
                output_subdir=out_sub,
                allow_external_import=allow_external_import,
            )

            if err_txt and not busy and not retrieved:
                return {
                    "state": "failed",
                    "error": f"{tool_name} 页面提示异常：{err_txt[:160]}",
                    "progress_text": summary,
                    "tab_target_id": sess.target_id,
                    "tab_url": cur_href,
                    "output_files": [],
                }

            if retrieved and not in_progress and not busy:
                return {
                    "state": "completed",
                    "progress_text": summary or f"已从 {tool_name} 取回 {len(retrieved)} 个生成文件",
                    "tab_target_id": sess.target_id,
                    "tab_url": cur_href,
                    "output_files": retrieved,
                }

            if harv.get("clickedDownload"):
                prog = f"{tool_name} 成品已就绪，正在自动下载回本协作组目录…"
            elif in_progress:
                prog = f"正在下载 {tool_name} 生成文件到协作组目录…"
            elif busy:
                prog = summary or f"{tool_name} 网页正在排队或生成中…"
            elif summary:
                prog = summary
            else:
                prog = f"{tool_name} 网页运行中，持续监视成品状态…"

            return {
                "state": "running",
                "progress_text": prog,
                "tab_target_id": sess.target_id,
                "tab_url": cur_href,
                "output_files": retrieved,
            }
    except Exception as exc:
        # Even if tab was closed after download finished, check if files already landed on disk
        retrieved = collect_new_artifacts(
            workspace_dir,
            before_files,
            started_at=started_at,
            output_subdir=out_sub,
            allow_external_import=allow_external_import,
        )
        if retrieved:
            return {
                "state": "completed",
                "progress_text": f"已检测到 {len(retrieved)} 个新生成文件落盘",
                "tab_target_id": tab_target_id,
                "tab_url": target_url,
                "output_files": retrieved,
            }
        return {
            "state": "needs_user_action",
            "reason": f"暂时无法连接到 {tool_name} 网页标签（{str(exc)[:80]}），请检查 Chrome 是否仍在运行或点「切到网页查看」。",
            "tab_target_id": tab_target_id,
            "tab_url": target_url,
            "output_files": [],
        }


# ==============================================================================
# 3. Legacy/Direct WebToolBrowserRunner (supports daily Chrome, standalone Chrome & legacy agy)
# ==============================================================================

class WebToolBrowserRunner:
    """Executes tasks on authenticated web tools (such as Google Flow) and retrieves generated files."""

    def __init__(
        self,
        sw_id: str,
        tool_name: str,
        cwd: str,
        *,
        target_url: str,
        browser_host: str = "chrome_daily_cdp",
        cdp_port: int = SHARED_WEB_BROWSER_PORT,
        output_subdir: str = "flow",
        agy_binary: str = "",
        delegate_runner_factory: Callable[[str, str], Any] | None = None,
    ):
        self.sw_id = sw_id
        self.tool_name = tool_name
        self.cwd = str(pathlib.Path(cwd).expanduser().resolve())
        self.target_url = target_url
        self.browser_host = browser_host or "chrome_daily_cdp"
        self.cdp_port = int(cdp_port or SHARED_WEB_BROWSER_PORT)
        self.output_subdir = re.sub(r"[^a-zA-Z0-9._-]+", "-", output_subdir or sw_id).strip("-") or "web"
        self.agy_binary = agy_binary or _find_exec(AGY_PATHS, "agy")
        self._delegate_factory = delegate_runner_factory
        self._delegate_runner: Any = None
        self._interrupted = False

    def inspect_liveness(self, ext_session_id: str = "") -> dict[str, Any]:
        _ = ext_session_id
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
        probe = probe_browser_cdp_connection(host_mode=self.browser_host, cdp_port=self.cdp_port, timeout=1.5)
        ok = bool(probe.get("ok"))
        detail = str(probe.get("detail") or "")
        return {
            "status": "healthy_waiting" if ok else "dead_socket",
            "healthy": ok,
            "recoverable": not ok,
            "summary": detail if ok else (detail or f"浏览器连接未就绪（端口 {self.cdp_port}）"),
            "detail": detail,
            "runner_alive": ok,
            "session_ready": ok,
            "reason": "" if ok else detail,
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

        if self.browser_host == "local_chrome_cdp" and not is_cdp_port_open(self.cdp_port):
            launch_res = launch_standalone_chrome_profile(
                self.sw_id, self.target_url, self.cdp_port, wait_seconds=5.0
            )
            if not launch_res.get("ok"):
                raise RuntimeError(str(launch_res.get("error") or "无法启动本机独立浏览器"))

        parsed_target = urllib.parse.urlparse(self.target_url)
        host_kw = [parsed_target.netloc] if parsed_target.netloc else []

        with BrowserTabSession(
            host_mode=self.browser_host,
            cdp_port=self.cdp_port,
            target_url=self.target_url,
            url_keywords=host_kw,
            create_if_missing=True,
            activate=False,
            connect_timeout=4.0,
        ) as sess:
            try:
                sess.call("Page.enable", {}, timeout=3.0)
            except Exception:
                pass
            sess.set_download_dir(out_dir)

            cur_href = str(sess.evaluate_js("location.href", timeout=3.0) or "")
            if parsed_target.netloc and parsed_target.netloc not in cur_href:
                if on_activity:
                    on_activity({"kind": "status", "label": f"正在打开 {self.tool_name} 网页…", "short": "打开网页…"})
                sess.call("Page.navigate", {"url": self.target_url}, timeout=8.0)
                time.sleep(1.2)

            auth_state = sess.evaluate_js(_WEB_AUTH_CHECK_JS, timeout=4.0) or {}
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
            sub_res = sess.evaluate_js(_build_web_submit_js(prompt_text), timeout=5.0) or {}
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
                harv_raw = sess.evaluate_js(_WEB_RESULT_HARVEST_JS, timeout=4.0)
                harv = harv_raw if isinstance(harv_raw, dict) else {}
                if harv.get("summary"):
                    summary_txt = str(harv["summary"])
                busy = bool(harv.get("busy"))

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
                            f"本机未找到 Antigravity 程序，建议切换为「直连日常 Chrome」或「共享独立 Chrome」调用 {self.tool_name}。"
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
            delegate_perm = effective_perm
            allow_ext_import = effective_perm != "read"
            res = await self._delegate_runner.run_turn(
                prompt_text=delegated_prompt,
                ext_session_id=ext_session_id,
                model="",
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
