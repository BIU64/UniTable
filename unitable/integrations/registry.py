"""Unified Software & Web-Tool Registry (`S16-v0.2`).

Discovers local CLI tools, Electron desktop apps (WorkBuddy, 豆包工作), authenticated web tools
(Google Flow & custom browser tools), and compatible HTTP model endpoints, while managing runner
lifecycles and automatic output artifact retrieval.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

from ..db import UniTableDB
from .api_runner import InferenceApiRunner
from .artifacts import collect_new_artifacts, snapshot_workspace_files
from .cdp_client import is_cdp_port_open, probe_browser_cdp_connection
from .core_runners import (
    AcpSessionRunner,
    ClaudeCodeRunner,
    CodexSessionRunner,
    _extract_acp_current_model,
    _parse_acp_models_and_efforts,
)
from .desktop_cdp import DesktopChatboxCdpRunner, launch_app_with_cdp
from .providers import (
    AGY_IDE_APP,
    AGY_PATHS,
    CLAUDE_DESKTOP_APP,
    CLAUDE_PATHS,
    CODEX_PATHS,
    DESKTOP_CHATBOX_DEFAULTS,
    DOUBAO_APP_PATHS,
    DOUBAO_CLI_PATHS,
    DSH_PATHS,
    GEMINI_PATHS,
    GROK_PATHS,
    HERMES_PATHS,
    KIMI_PATHS,
    LMS_PATHS,
    OLLAMA_PATHS,
    OPENCLAW_PATHS,
    OPENCODE_PATHS,
    QWEN_PATHS,
    SHARED_WEB_BROWSER_PORT,
    WEB_TOOL_PRESETS,
    WORKBUDDY_APP_PATHS,
    WORKBUDDY_CLI_PATHS,
    _find_exec,
    find_existing_app_bundle,
    find_local_chrome_binary,
    probe_openai_compatible_models,
    sanitize_subprocess_env,
)
from .pty_runner import PtyInteractiveRunner
from .web_browser import (
    WebToolBrowserRunner,
    launch_standalone_chrome_profile,
    open_or_focus_web_tab,
)

RunnerInstance = (
    CodexSessionRunner
    | AcpSessionRunner
    | ClaudeCodeRunner
    | DesktopChatboxCdpRunner
    | PtyInteractiveRunner
    | WebToolBrowserRunner
)

_HERMES_NONCHAT_RE = re.compile(
    r"(?:^|[-_/])(asr|tts|whisper|embedding|rerank|voiceclone|voicedesign)(?:$|[-_/])",
    re.IGNORECASE,
)

# Force non-interactive behavior during background software probes so local CLIs
# never launch browser OAuth popups or hang waiting for terminal consent.
_NON_INTERACTIVE_PROBE_ENV: dict[str, str] = {
    "NO_BROWSER": "true",
    "BROWSER": "false",
    "CI": "1",
}

BUILTIN_SOFTWARE_LABELS: dict[str, str] = {
    "antigravity": "Antigravity",
    "codex": "Codex",
    "claude-code": "Claude Code",
    "deepseek": "DeepSeek Harness",
    "gemini-cli": "Gemini CLI",
    "workbuddy": "WorkBuddy",
    "doubao-work": "豆包工作",
    "hermes": "Hermes Agent",
    "grok": "Grok Build",
    "openclaw": "OpenClaw",
    "opencode": "OpenCode",
    "qwen-code": "Qwen Code",
    "kimi-cli": "Kimi CLI",
    "lmstudio": "LM Studio",
    "ollama": "Ollama",
}


def _merge_non_interactive_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    merged_extra = dict(_NON_INTERACTIVE_PROBE_ENV)
    if extra:
        merged_extra.update(extra)
    return sanitize_subprocess_env(extra=merged_extra)


def _open_folder_in_os(folder_path: str) -> bool:
    """Open a local folder in the OS file manager safely across macOS, Linux, and Windows."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", folder_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if sys.platform == "win32":
            if hasattr(os, "startfile"):
                os.startfile(folder_path)  # type: ignore[attr-defined]
                return True
            subprocess.Popen(["explorer", folder_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        xdg = shutil.which("xdg-open")
        if xdg:
            subprocess.Popen([xdg, folder_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception:
        pass
    return False


def _open_app_in_os(app_name_or_path: str, folder_path: str = "") -> bool:
    """Launch a desktop app (optionally targeting a folder) safely across macOS, Linux, and Windows."""
    try:
        if sys.platform == "darwin":
            cmd = ["open", "-a", app_name_or_path]
            if folder_path:
                cmd.append(folder_path)
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        target = pathlib.Path(app_name_or_path)
        if target.is_file():
            cmd = [str(target)]
            if folder_path:
                cmd.append(folder_path)
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        found = shutil.which(app_name_or_path)
        if found:
            cmd = [found]
            if folder_path:
                cmd.append(folder_path)
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception:
        pass
    return False


def _split_hermes_choice(choice_id: str) -> tuple[str, str]:
    raw = str(choice_id or "").strip()
    if raw.lower().startswith("custom:") and raw.count(":") >= 2:
        p0, p1, tail = raw.split(":", 2)
        return f"{p0}:{p1}".lower(), tail.strip()
    if ":" in raw:
        pref, tail = raw.split(":", 1)
        return pref.strip().lower(), tail.strip()
    return "", raw


def _is_hermes_junk_or_nonchat(choice_id: str) -> bool:
    _, tail = _split_hermes_choice(choice_id)
    tl = tail.lower()
    if not tl or tl in {"default", "supported"}:
        return True
    return bool(_HERMES_NONCHAT_RE.search(tl))


def _url_host(url_str: str) -> str:
    s = str(url_str or "").strip()
    if not s:
        return ""
    try:
        return (urllib.parse.urlparse(s).hostname or "").strip().lower()
    except Exception:
        return ""


def _read_hermes_local_config(hermes_home: pathlib.Path) -> dict[str, Any]:
    """Read non-secret model & provider declarations from `~/.hermes/config.yaml` and `.env`."""
    env_urls: dict[str, str] = {}
    env_p = hermes_home / ".env"
    if env_p.is_file():
        try:
            for raw_ln in env_p.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = raw_ln.strip()
                if not ln or ln.startswith("#") or "=" not in ln:
                    continue
                k, v = ln.split("=", 1)
                ku = k.strip().upper()
                if any(sec in ku for sec in ("KEY", "TOKEN", "SECRET", "PASS", "COOKIE", "AUTH")):
                    continue
                if ku.endswith(("_BASE", "_BASE_URL", "_MODEL")):
                    env_urls[ku] = v.strip().strip('"').strip("'")
        except Exception:
            pass

    active_provider = ""
    active_model = ""
    providers: dict[str, dict[str, Any]] = {}
    cfg_p = hermes_home / "config.yaml"
    if cfg_p.is_file():
        try:
            top_sec = ""
            cur_prov = ""
            in_prov_models = False
            in_prov_supported = False
            for raw_ln in cfg_p.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = raw_ln.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                indent = len(raw_ln) - len(raw_ln.lstrip(" "))
                if indent == 0:
                    cur_prov = ""
                    in_prov_models = False
                    in_prov_supported = False
                    m_top = re.match(r"^([A-Za-z0-9_.-]+):\s*(.*)$", stripped)
                    top_sec = m_top.group(1) if m_top else ""
                    continue

                if top_sec == "model" and indent <= 4:
                    m_kv = re.match(r"^([A-Za-z0-9_.-]+):\s*(.*)$", stripped)
                    if m_kv:
                        mk, mv = m_kv.group(1), m_kv.group(2).strip().strip('"').strip("'")
                        if mk == "default" and mv:
                            active_model = mv
                        elif mk == "provider" and mv:
                            active_provider = mv.lower()
                elif top_sec == "providers":
                    if indent == 2 and stripped.endswith(":"):
                        cur_prov = stripped[:-1].strip().strip('"').strip("'")
                        providers.setdefault(cur_prov, {"enabled": True, "base_url": "", "models": []})
                        in_prov_models = False
                        in_prov_supported = False
                    elif cur_prov:
                        p_entry = providers[cur_prov]
                        if indent == 4:
                            in_prov_models = False
                            in_prov_supported = False
                            m_kv = re.match(r"^([A-Za-z0-9_.-]+):\s*(.*)$", stripped)
                            if m_kv:
                                pk, pv = m_kv.group(1), m_kv.group(2).strip().strip('"').strip("'")
                                if pk == "enabled" and pv.lower() == "false":
                                    p_entry["enabled"] = False
                                elif pk == "base_url" and pv:
                                    p_entry["base_url"] = pv
                                elif pk == "models":
                                    in_prov_models = True
                        elif in_prov_models and indent >= 6:
                            if stripped.startswith("- "):
                                item = stripped[2:].strip().strip('"').strip("'")
                                if item and item not in p_entry["models"]:
                                    p_entry["models"].append(item)
                            elif indent == 6:
                                in_prov_supported = False
                                m_kv = re.match(r"^([A-Za-z0-9_.-]+):\s*(.*)$", stripped)
                                if m_kv:
                                    mk, mv = m_kv.group(1), m_kv.group(2).strip().strip('"').strip("'")
                                    if mk == "default" and mv and mv not in p_entry["models"]:
                                        p_entry["models"].append(mv)
                                    elif mk == "supported":
                                        in_prov_supported = True
                            elif in_prov_supported and stripped.startswith("- "):
                                item = stripped[2:].strip().strip('"').strip("'")
                                if item and item not in p_entry["models"]:
                                    p_entry["models"].append(item)
        except Exception:
            pass

    return {
        "env": env_urls,
        "active_provider": active_provider,
        "active_model": active_model,
        "providers": providers,
    }


def filter_hermes_acp_models(
    raw_models: list[str],
    current_model: str = "",
    hermes_home: pathlib.Path | None = None,
) -> tuple[list[str], str]:
    """Filter Hermes ACP's static upstream catalog down to locally configured, valid chat models (`Y-09`)."""
    cleaned = list(
        dict.fromkeys(
            str(m).strip()
            for m in (raw_models or [])
            if str(m).strip() and not _is_hermes_junk_or_nonchat(str(m).strip())
        )
    )
    if not cleaned:
        return [], str(current_model or "").strip()

    home = hermes_home or (pathlib.Path.home() / ".hermes")
    cfg = _read_hermes_local_config(home)
    env_urls: dict[str, str] = cfg.get("env") or {}
    providers_cfg: dict[str, dict[str, Any]] = cfg.get("providers") or {}

    openai_base = env_urls.get("OPENAI_API_BASE") or env_urls.get("OPENAI_BASE_URL") or ""
    openai_host = _url_host(openai_base)
    drop_openai_catalog = bool(openai_host and openai_host != "api.openai.com" and not openai_host.endswith(".openai.com"))
    openai_model = (env_urls.get("OPENAI_MODEL") or "").strip().lower()

    # Map each config.yaml provider entry to all ACP prefixes it governs
    governed_prefixes: set[str] = set()
    declared_selected: list[str] = []
    cur_norm = str(current_model or "").strip()

    for pkey, pinfo in providers_cfg.items():
        pl = pkey.strip().lower()
        p_host = _url_host(pinfo.get("base_url") or "")
        prefixes = {pl, f"custom:{pl}"}
        if (
            pl.startswith(("glm", "zai", "zhipu"))
            or p_host in ("open.bigmodel.cn", "api.z.ai")
            or (p_host and p_host == _url_host(env_urls.get("GLM_BASE_URL") or env_urls.get("ZAI_BASE_URL") or ""))
        ):
            prefixes.add("zai")
        if pl.startswith("deepseek") or p_host == "api.deepseek.com" or (p_host and p_host == _url_host(env_urls.get("DEEPSEEK_BASE_URL") or "")):
            prefixes.add("deepseek")
        if pl.startswith("xiaomi") or "xiaomimimo.com" in p_host or (p_host and p_host == _url_host(env_urls.get("XIAOMI_BASE_URL") or "")):
            prefixes.add("xiaomi")
        if pl.startswith("kimi") or "moonshot" in p_host or (p_host and p_host == _url_host(env_urls.get("KIMI_BASE_URL") or "")):
            prefixes.update({"kimi", "kimi-coding"})
        if pl.startswith("minimax") or "minimax" in p_host or (p_host and p_host == _url_host(env_urls.get("MINIMAX_BASE_URL") or "")):
            prefixes.add("minimax")

        declared_models: list[str] = list(pinfo.get("models") or [])
        if not pinfo.get("enabled", True):
            governed_prefixes.update(prefixes)
            continue
        if not declared_models:
            continue

        governed_prefixes.update(prefixes)
        for dm in declared_models:
            dm_low = dm.strip().lower()
            matches = [
                cid
                for cid in cleaned
                if _split_hermes_choice(cid)[0] in prefixes and _split_hermes_choice(cid)[1].lower() == dm_low
            ]
            if not matches:
                continue
            # Prefer exact ACP currentValue, then built-in `<pkey>:<m>`, then `custom:<pkey>:<m>`, then first match
            best = matches[0]
            for cand in matches:
                if cur_norm and cand == cur_norm:
                    best = cand
                    break
            else:
                for cand in matches:
                    if _split_hermes_choice(cand)[0] == pl:
                        best = cand
                        break
                else:
                    for cand in matches:
                        if _split_hermes_choice(cand)[0] == f"custom:{pl}":
                            best = cand
                            break
            if best not in declared_selected:
                declared_selected.append(best)

    # Keep models from other configured-key .env providers (excluding invalid openai-api catalog & custom: shadows)
    non_custom_pairs = {
        (_split_hermes_choice(cid)[0], _split_hermes_choice(cid)[1].lower())
        for cid in cleaned
        if not _split_hermes_choice(cid)[0].startswith("custom:")
    }
    other_selected: list[str] = []
    for cid in cleaned:
        pref, tail = _split_hermes_choice(cid)
        if pref in governed_prefixes:
            continue
        if pref == "openai-api" and drop_openai_catalog and (not openai_model or tail.lower() != openai_model):
            continue
        if pref.startswith("custom:"):
            base_p = pref.split(":", 1)[1]
            if (base_p, tail.lower()) in non_custom_pairs:
                continue
        if cid not in declared_selected and cid not in other_selected:
            other_selected.append(cid)

    combined = list(dict.fromkeys([*declared_selected, *other_selected]))
    if not combined:
        combined = list(cleaned)

    resolved_default = ""
    if cur_norm and cur_norm in combined:
        resolved_default = cur_norm
    elif cur_norm and not _is_hermes_junk_or_nonchat(cur_norm):
        cur_tail = _split_hermes_choice(cur_norm)[1].lower()
        for cid in combined:
            if _split_hermes_choice(cid)[1].lower() == cur_tail:
                resolved_default = cid
                break
    if not resolved_default and cfg.get("active_model"):
        am_low = str(cfg["active_model"]).lower()
        ap_low = str(cfg.get("active_provider") or "").lower()
        for cid in combined:
            cp, ct = _split_hermes_choice(cid)
            if ct.lower() == am_low and (not ap_low or cp == ap_low or cp == f"custom:{ap_low}"):
                resolved_default = cid
                break
    if not resolved_default:
        resolved_default = combined[0]

    if resolved_default in combined:
        combined = [resolved_default, *[m for m in combined if m != resolved_default]]
    return combined, resolved_default


class SoftwareRegistry:
    """Discovers local softwares, desktop chatboxes, and web tools, and manages active runners."""

    def __init__(self, db: UniTableDB):
        self.db = db
        self._runners: dict[str, RunnerInstance] = {}
        self._api_runner = InferenceApiRunner()
        self._lock = threading.Lock()
        self.last_new_models: dict[str, list[str]] = {}
        self.last_disconnected_softwares: list[dict[str, Any]] = []

    def list_dismissed_builtin_softwares(self) -> list[dict[str, str]]:
        """Return user-removed built-in softwares so the UI can offer one-click restore."""
        dismissed = self.db.get_dismissed_softwares()
        out: list[dict[str, str]] = []
        for sid in dismissed:
            if sid in BUILTIN_SOFTWARE_LABELS:
                out.append({"id": sid, "name": BUILTIN_SOFTWARE_LABELS[sid]})
        return out

    def close_runners_for_software(self, sw_id: str) -> None:
        """Close cached runners bound to a specific software so stale sessions are discarded."""
        sid = str(sw_id or "").strip()
        if not sid:
            return
        with self._lock:
            keys = [k for k, r in self._runners.items() if getattr(r, "sw_id", "") == sid or sid in k]
            runners = [self._runners.pop(k) for k in keys]
        for r in runners:
            try:
                r.close()
            except Exception:
                pass

    def mark_software_disconnected(
        self,
        sw_id: str,
        reason: str,
        *,
        status: str = "needs_login",
    ) -> dict[str, Any] | None:
        """Downgrade a previously connected software to offline/needs_login and raise a UI alert."""
        sid = str(sw_id or "").strip()
        if not sid:
            return None
        cur = self.db.get_software(sid)
        if not cur or cur.get("status") != "connected":
            return None
        clean_reason = str(reason or "连接已断开，请重新登录后再试").strip()[:160]
        self.close_runners_for_software(sid)
        self.db.upsert_software(
            {
                **cur,
                "status": status,
                "status_detail": clean_reason,
                "extra": {
                    **(cur.get("extra") or {}),
                    "ever_connected": True,
                    "disconnected_alert": True,
                    "disconnected_reason": clean_reason,
                    "disconnected_at": round(time.time(), 2),
                },
            }
        )
        self.db.log_diagnostic(
            f"{cur.get('name') or sid} 已掉线：{clean_reason}",
            f"原状态：已连接 -> 当前状态：{status}",
            level="warn",
            sw_id=sid,
        )
        updated = self.db.get_software(sid)
        self.last_disconnected_softwares = [
            {
                "id": sid,
                "name": (updated or cur).get("name") or sid,
                "status": status,
                "reason": clean_reason,
            }
        ]
        return updated

    def scan_single_software(self, sw_id: str) -> list[dict[str, Any]]:
        """Explicitly probe and refresh one software on user action (restoring it if dismissed
        and closing stale cached runners so same-device account switches take effect immediately).
        """
        sid = str(sw_id or "").strip()
        if not sid:
            return self.db.list_softwares()
        self.close_runners_for_software(sid)
        self.db.restore_dismissed_software(sid)
        return self.scan_local_softwares(mode="single", target_sw_ids={sid})

    def scan_local_softwares(
        self,
        *,
        mode: str = "auto",
        target_sw_ids: set[str] | list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Discover local CLI tools, desktop apps, web tools, and HTTP model servers safely.

        Modes:
        - ``boot``: one-time startup check — probes softwares currently ``connected`` AND any
          software previously connected with an active ``disconnected_alert`` so transient
          outages recover automatically on restart without waking never-connected CLIs.
        - ``periodic``: background 6-hour refresh — ONLY probes softwares currently in
          ``connected`` state to sync new models/quotas and detect unexpected logouts.
          Never spawns unconnected or unconfigured CLIs.
        - ``single``: explicit user-triggered check for ``target_sw_ids`` only.
        - ``auto`` / ``manual`` / ``bootstrap``: detects binary presence for all non-dismissed
          built-ins, but only actively spawns probe processes for softwares that are already
          connected, have a saved API key, or support non-interactive local status checks.
        """
        norm_mode = str(mode or "auto").strip().lower()
        target_set = {str(x).strip() for x in target_sw_ids if str(x).strip()} if target_sw_ids else None
        existing_all = self.db.list_softwares()
        existing_map = {s["id"]: s for s in existing_all}
        is_bootstrap = len(existing_all) == 0
        dismissed_set = set(self.db.get_dismissed_softwares())
        if target_set:
            dismissed_set -= target_set

        def _is_disconnected_recoverable(prev_sw: dict[str, Any] | None) -> bool:
            if not prev_sw or prev_sw.get("status") == "connected":
                return False
            ex = prev_sw.get("extra") or {}
            return bool(ex.get("ever_connected") and ex.get("disconnected_alert"))

        def _should_include(sw_id: str) -> bool:
            if target_set is not None:
                return sw_id in target_set
            if sw_id in dismissed_set:
                return False
            if norm_mode == "periodic":
                prev = existing_map.get(sw_id)
                return bool(prev and prev.get("status") == "connected")
            if norm_mode == "boot":
                prev = existing_map.get(sw_id)
                return bool(prev and (prev.get("status") == "connected" or _is_disconnected_recoverable(prev)))
            return True

        def _should_active_probe(sw_id: str, prev_sw: dict[str, Any] | None, *, safe_readonly: bool = False) -> bool:
            if norm_mode == "single" and (target_set is None or sw_id in target_set):
                return True
            if prev_sw and prev_sw.get("status") == "connected":
                return True
            if norm_mode == "boot" and _is_disconnected_recoverable(prev_sw):
                return True
            if prev_sw and str((prev_sw.get("extra") or {}).get("api_key") or "").strip():
                return True
            if norm_mode in ("periodic", "boot"):
                return False
            if safe_readonly:
                return True
            return False

        def _probe_agy() -> dict[str, Any]:
            agy_bin = _find_exec(AGY_PATHS, "agy")
            prev_agy = existing_map.get("antigravity")
            if not agy_bin:
                return {
                    "id": "antigravity", "name": "Antigravity", "icon_text": "Ag", "icon_bg": "#e0e7ff", "icon_fg": "#3730a3",
                    "kind": "acp", "binary_path": "", "status": "not_found", "status_detail": "本机未找到 agy 程序",
                    "models": [], "default_model": "", "quota": {"supported": False}, "sort_order": 1,
                }
            if not _should_active_probe("antigravity", prev_agy, safe_readonly=True):
                return {
                    **(prev_agy or {}),
                    "id": "antigravity", "name": "Antigravity", "icon_text": "Ag", "icon_bg": "#e0e7ff", "icon_fg": "#3730a3",
                    "kind": "acp", "binary_path": agy_bin,
                    "status": (prev_agy or {}).get("status") or "needs_login",
                    "status_detail": (prev_agy or {}).get("status_detail") or "已安装，需要登录",
                    "models": (prev_agy or {}).get("models") or ["gemini-2.5-flash", "gemini-2.5-pro"],
                    "default_model": (prev_agy or {}).get("default_model") or "gemini-2.5-flash",
                    "quota": {"supported": False}, "sort_order": 1,
                }
            prev_models = [m for m in ((prev_agy or {}).get("models") or []) if m]
            fallback_models = prev_models or ["gemini-2.5-flash", "gemini-2.5-pro"]
            fallback_default = (
                (prev_agy or {}).get("default_model")
                if (prev_agy or {}).get("default_model") in fallback_models
                else ("gemini-2.5-flash" if "gemini-2.5-flash" in fallback_models else fallback_models[0])
            )
            failure_detail = "已安装，需要登录"
            try:
                agy_env = _merge_non_interactive_env()
                cur_gd = agy_env.get("GODEBUG", "").strip()
                if "http2client=0" not in cur_gd:
                    agy_env["GODEBUG"] = f"{cur_gd},http2client=0" if cur_gd else "http2client=0"
                res = subprocess.run(
                    [agy_bin, "models"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    env=agy_env,
                )
                lines = [
                    ln.split("\t")[0].strip()
                    for ln in res.stdout.splitlines()
                    if ln.strip() and not ln.strip().startswith("⠋") and " " not in ln.split("\t")[0].strip()
                ]
                if res.returncode == 0 and lines:
                    from ..quota_tracker import probe_antigravity_quota

                    pref_default = "gemini-2.5-flash" if "gemini-2.5-flash" in lines else lines[0]
                    if norm_mode in ("manual", "single", "bootstrap"):
                        agy_quota = probe_antigravity_quota(agy_bin, env=agy_env, timeout=10.0) or {"supported": False}
                    else:
                        agy_quota = (prev_agy or {}).get("quota") or {"supported": False}
                    q_note = (
                        f"，5小时余 {agy_quota['remaining_5h_pct']}%"
                        if agy_quota.get("supported") and agy_quota.get("remaining_5h_pct") is not None
                        else ""
                    )
                    return {
                        "id": "antigravity", "name": "Antigravity", "icon_text": "Ag", "icon_bg": "#e0e7ff", "icon_fg": "#3730a3",
                        "kind": "acp", "binary_path": agy_bin, "status": "connected",
                        "status_detail": f"已连接，可用模型 {len(lines)} 个{q_note}", "models": lines, "default_model": pref_default,
                        "quota": agy_quota, "sort_order": 1,
                    }
                err_out = f"{res.stderr or ''}\n{res.stdout or ''}".lower()
                if any(
                    tok in err_out
                    for tok in ("connection refused", "timed out", "timeout", "proxy", "dial tcp", "tls", "certificate", "no such host", "network is unreachable")
                ):
                    failure_detail = "网络连接异常（请检查网络或代理设置后重新检测）"
            except subprocess.TimeoutExpired as e:
                failure_detail = "检测超时（本机网络或代理暂时不可达，非账号掉线）"
                self.db.log_diagnostic("Antigravity 检查异常", str(e), level="warn", sw_id="antigravity")
            except Exception as e:
                failure_detail = "检测异常（请点击重新检测连接）"
                self.db.log_diagnostic("Antigravity 检查异常", str(e), level="warn", sw_id="antigravity")
            return {
                "id": "antigravity", "name": "Antigravity", "icon_text": "Ag", "icon_bg": "#e0e7ff", "icon_fg": "#3730a3",
                "kind": "acp", "binary_path": agy_bin, "status": "needs_login", "status_detail": failure_detail,
                "models": fallback_models, "default_model": fallback_default,
                "quota": {"supported": False}, "sort_order": 1,
            }

        def _probe_codex() -> dict[str, Any]:
            codex_bin = _find_exec(CODEX_PATHS, "codex")
            prev_cx = existing_map.get("codex")
            if not codex_bin:
                return {
                    "id": "codex", "name": "Codex", "icon_text": "Cx", "icon_bg": "#dcfce7", "icon_fg": "#166534",
                    "kind": "codex_app_server", "binary_path": "", "status": "not_found", "status_detail": "未找到 Codex 程序",
                    "models": [], "default_model": "", "quota": {"supported": False}, "sort_order": 2,
                }
            if not _should_active_probe("codex", prev_cx, safe_readonly=True):
                return {
                    **(prev_cx or {}),
                    "id": "codex", "name": "Codex", "icon_text": "Cx", "icon_bg": "#dcfce7", "icon_fg": "#166534",
                    "kind": "codex_app_server", "binary_path": codex_bin,
                    "status": (prev_cx or {}).get("status") or "needs_login",
                    "status_detail": (prev_cx or {}).get("status_detail") or "已安装，需要登录 ChatGPT 账号",
                    "models": (prev_cx or {}).get("models") or ["gpt-5.4", "gpt-5.3-codex"],
                    "default_model": (prev_cx or {}).get("default_model") or "gpt-5.4",
                    "quota": {"supported": False}, "sort_order": 2,
                }
            try:
                lres = subprocess.run(
                    [codex_bin, "login", "status"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=6,
                    env=_merge_non_interactive_env(),
                )
                out = (lres.stdout + lres.stderr).strip()
                logged_in = lres.returncode == 0 and ("logged in" in out.lower() or "chatgpt" in out.lower())
                if logged_in:
                    probe_runner = CodexSessionRunner(codex_bin, str(self.db.workspaces_dir))
                    model_efforts: dict[str, Any] = {}
                    try:
                        models, def_m, quota = probe_runner.probe_models_and_quota()
                        model_efforts = getattr(probe_runner, "probed_model_efforts", {}) or {}
                    finally:
                        probe_runner.close()
                    if not models:
                        models = ["gpt-5.4", "gpt-5.3-codex", "o3"]
                        def_m = models[0]
                    q_note = f"，窗口余 {quota['min_remaining_pct']}%" if quota.get("supported") else ""
                    return {
                        "id": "codex", "name": "Codex", "icon_text": "Cx", "icon_bg": "#dcfce7", "icon_fg": "#166534",
                        "kind": "codex_app_server", "binary_path": codex_bin, "status": "connected",
                        "status_detail": f"已连接，可用模型 {len(models)} 个{q_note}", "models": models, "default_model": def_m,
                        "quota": quota, "extra": {"model_efforts": model_efforts} if model_efforts else {}, "sort_order": 2,
                    }
            except Exception as e:
                self.db.log_diagnostic("Codex 检查异常", str(e), level="warn", sw_id="codex")
            return {
                "id": "codex", "name": "Codex", "icon_text": "Cx", "icon_bg": "#dcfce7", "icon_fg": "#166534",
                "kind": "codex_app_server", "binary_path": codex_bin, "status": "needs_login",
                "status_detail": "已安装，需要登录 ChatGPT 账号", "models": ["gpt-5.4", "gpt-5.3-codex"],
                "default_model": "gpt-5.4", "quota": {"supported": False}, "sort_order": 2,
            }

        def _probe_claude_code() -> dict[str, Any]:
            claude_bin = _find_exec(CLAUDE_PATHS, "claude")
            prev_c = existing_map.get("claude-code") or {}
            c_extra = dict(prev_c.get("extra") or {})
            saved_key = str(c_extra.get("api_key") or "").strip()
            if not claude_bin:
                return {
                    "id": "claude-code", "name": "Claude Code", "icon_text": "Cl", "icon_bg": "#ffedd5", "icon_fg": "#9a3412",
                    "kind": "claude_code", "binary_path": "", "status": "not_found", "status_detail": "未找到 Claude Code",
                    "models": [], "default_model": "", "quota": {"supported": False}, "sort_order": 3,
                }
            models = ["sonnet", "opus", "haiku"]
            c_env = _merge_non_interactive_env({"ANTHROPIC_API_KEY": saved_key} if saved_key else None)
            logged_in = bool(saved_key)
            detail_msg = "已连接（已配置密钥），可用模型 3 个"
            if not logged_in and _should_active_probe("claude-code", prev_c or None, safe_readonly=True):
                try:
                    ares = subprocess.run(
                        [claude_bin, "auth", "status"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=5,
                        env=c_env,
                    )
                    out = (ares.stdout + ares.stderr).strip()
                    low = out.lower()
                    if ares.returncode == 0 and ("logged in" in low or '"loggedin":true' in low.replace(" ", "") or "subscription" in low or "api" in low) and "not logged in" not in low:
                        logged_in = True
                        detail_msg = f"已连接，可用模型 {len(models)} 个"
                except Exception:
                    pass
            return {
                "id": "claude-code", "name": "Claude Code", "icon_text": "Cl", "icon_bg": "#ffedd5", "icon_fg": "#9a3412",
                "kind": "claude_code", "binary_path": claude_bin,
                "status": "connected" if logged_in else "needs_login",
                "status_detail": detail_msg if logged_in else "已安装，请在终端运行 claude auth login 或在设置填入密钥",
                "models": models, "default_model": "sonnet", "quota": {"supported": False},
                "extra": c_extra, "sort_order": 3,
            }

        def _probe_deepseek() -> dict[str, Any]:
            dsh_bin = _find_exec(DSH_PATHS, "dsh")
            prev_dsh = existing_map.get("deepseek")
            if not dsh_bin:
                return {
                    "id": "deepseek", "name": "DeepSeek Harness", "icon_text": "DS", "icon_bg": "#dbeafe", "icon_fg": "#1d4ed8",
                    "kind": "acp", "binary_path": "", "status": "not_found", "status_detail": "未找到 DeepSeek Harness",
                    "models": [], "default_model": "", "quota": {"supported": False}, "sort_order": 4,
                }
            dsh_models = list((prev_dsh or {}).get("models") or ["deepseek-flash", "deepseek-chat", "deepseek-reasoner"])
            if not _should_active_probe("deepseek", prev_dsh, safe_readonly=is_bootstrap):
                return {
                    "id": "deepseek", "name": "DeepSeek Harness", "icon_text": "DS", "icon_bg": "#dbeafe", "icon_fg": "#1d4ed8",
                    "kind": "acp", "binary_path": dsh_bin,
                    "status": (prev_dsh or {}).get("status") or "needs_login",
                    "status_detail": (prev_dsh or {}).get("status_detail") or "已安装，尚未接入（点「测试并连接」或打开桌面端登录后启用）",
                    "models": dsh_models,
                    "default_model": (prev_dsh or {}).get("default_model") or dsh_models[0],
                    "quota": {"supported": False},
                    "extra": dict((prev_dsh or {}).get("extra") or {}),
                    "sort_order": 4,
                }
            dsh_status = "connected"
            dsh_detail = "已连接（复用桌面端登录账号），可用模型 3 个"
            dsh_efforts: dict[str, Any] = {}
            try:
                probe = AcpSessionRunner(
                    "deepseek", [dsh_bin, "--profile", "acp"], str(self.db.workspaces_dir),
                    extra_env={**_NON_INTERACTIVE_PROBE_ENV, "DSH_PERMISSION_MODE": "read-only"},
                )
                try:
                    probe.ensure_started()
                    r_new = probe._wait_resp(
                        probe._send_req("session/new", {"cwd": str(self.db.workspaces_dir), "mcpServers": []}), 10.0,
                    )
                    cfg_opts = (r_new.get("result") or {}).get("configOptions") or []
                    parsed_models, dsh_efforts = _parse_acp_models_and_efforts(cfg_opts)
                    if parsed_models:
                        dsh_models = parsed_models
                        dsh_detail = f"已连接，可用模型 {len(dsh_models)} 个"
                finally:
                    probe.close()
            except Exception as e:
                dsh_status = "needs_login"
                dsh_detail = f"需要打开 DeepSeek Harness 登录（{str(e)[:40]}）"
            return {
                "id": "deepseek", "name": "DeepSeek Harness", "icon_text": "DS", "icon_bg": "#dbeafe", "icon_fg": "#1d4ed8",
                "kind": "acp", "binary_path": dsh_bin, "status": dsh_status, "status_detail": dsh_detail,
                "models": dsh_models, "default_model": dsh_models[-1] if "Flash" in dsh_models[-1] else dsh_models[0],
                "quota": {"supported": False}, "extra": {"model_efforts": dsh_efforts} if dsh_efforts else {}, "sort_order": 4,
            }

        def _probe_gemini() -> dict[str, Any]:
            gem_bin = _find_exec(GEMINI_PATHS, "gemini")
            prev_gem = existing_map.get("gemini-cli") or {}
            gem_extra = dict(prev_gem.get("extra") or {})
            saved_gem_key = str(gem_extra.get("api_key") or "").strip()
            env_gem_key = str(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
            effective_key = saved_gem_key or env_gem_key
            if not gem_bin:
                return {
                    "id": "gemini-cli", "name": "Gemini CLI", "icon_text": "Gm", "icon_bg": "#fef3c7", "icon_fg": "#92400e",
                    "kind": "acp", "binary_path": "", "status": "not_found", "status_detail": "未找到 Gemini CLI",
                    "models": [], "default_model": "", "quota": {"supported": False}, "sort_order": 5,
                }
            g_models = list(prev_gem.get("models") or ["Auto", "gemini-2.5-pro", "gemini-2.5-flash"])
            # Never spawn Gemini CLI without an API key — its consumer OAuth channel is shut down
            # and spawning it without a key repeatedly pops up Google browser login windows.
            if not effective_key:
                return {
                    "id": "gemini-cli", "name": "Gemini CLI", "icon_text": "Gm", "icon_bg": "#fef3c7", "icon_fg": "#92400e",
                    "kind": "acp", "binary_path": gem_bin, "status": "needs_login",
                    "status_detail": "已安装，个人账号通道已停服，请先在下方填入开发者密钥后再连接（或直接使用 Antigravity）",
                    "models": g_models, "default_model": prev_gem.get("default_model") or g_models[0],
                    "quota": {"supported": False}, "extra": gem_extra, "sort_order": 5,
                }
            if not _should_active_probe("gemini-cli", prev_gem or None, safe_readonly=False):
                return {
                    "id": "gemini-cli", "name": "Gemini CLI", "icon_text": "Gm", "icon_bg": "#fef3c7", "icon_fg": "#92400e",
                    "kind": "acp", "binary_path": gem_bin,
                    "status": prev_gem.get("status") or "needs_login",
                    "status_detail": prev_gem.get("status_detail") or "已安装，尚未接入（点「测试并连接」验证开发者密钥后启用）",
                    "models": g_models, "default_model": prev_gem.get("default_model") or g_models[0],
                    "quota": {"supported": False}, "extra": gem_extra, "sort_order": 5,
                }
            gem_env: dict[str, str] = {
                **_NON_INTERACTIVE_PROBE_ENV,
                "GEMINI_API_KEY": effective_key,
                "GOOGLE_API_KEY": effective_key,
            }
            try:
                mres = subprocess.run(
                    [gem_bin, "models", "-o", "json"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    env=_merge_non_interactive_env(gem_env),
                )
                if mres.returncode == 0 and mres.stdout.strip().startswith("["):
                    arr = json.loads(mres.stdout)
                    names = [x.get("name") or x.get("id") for x in arr if isinstance(x, dict) and (x.get("name") or x.get("id"))]
                    if names:
                        g_models = names
            except Exception:
                pass
            gem_status = "needs_login"
            gem_detail = "已安装，需要配置可用开发者密钥"
            probe_cwd = tempfile.gettempdir()
            probe_g = AcpSessionRunner("gemini-cli", [gem_bin, "--acp", "--skip-trust"], probe_cwd, extra_env=gem_env)
            try:
                probe_g.ensure_started()
                sn_resp = probe_g._wait_resp(probe_g._send_req("session/new", {"cwd": probe_cwd, "mcpServers": []}), timeout=7.0)
                if "error" in sn_resp:
                    err_str = str((sn_resp["error"] or {}).get("message") or sn_resp["error"])
                    if "no longer supported" in err_str.lower() or "antigravity" in err_str.lower():
                        gem_detail = "个人账号通道已停服（请用 Antigravity 或在设置填入密钥）"
                    else:
                        gem_detail = f"密钥验证失败或连接超时（{err_str[:46]}）"
                else:
                    gem_status = "connected"
                    gem_detail = f"已连接，可用模型 {len(g_models)} 个"
            except Exception as exc:
                gem_detail = f"密钥验证失败或连接超时（{str(exc)[:42]}）"
            finally:
                probe_g.close()
            return {
                "id": "gemini-cli", "name": "Gemini CLI", "icon_text": "Gm", "icon_bg": "#fef3c7", "icon_fg": "#92400e",
                "kind": "acp", "binary_path": gem_bin, "status": gem_status, "status_detail": gem_detail,
                "models": g_models, "default_model": g_models[0], "quota": {"supported": False},
                "extra": gem_extra, "sort_order": 5,
            }

        def _probe_generic_acp(
            *,
            sw_id: str,
            name: str,
            icon_text: str,
            icon_bg: str,
            icon_fg: str,
            candidates: list[pathlib.Path],
            bin_name: str,
            acp_args: list[str],
            fallback_models: list[str],
            sort_order: int,
            models_cmd: list[str] | None = None,
            check_cmd: list[str] | None = None,
            key_env_names: list[str] | None = None,
        ) -> dict[str, Any]:
            bpath = _find_exec(candidates, bin_name)
            prev_sw = existing_map.get(sw_id) or {}
            sw_extra = dict(prev_sw.get("extra") or {})
            saved_key = str(sw_extra.get("api_key") or "").strip()
            if not bpath:
                return {
                    "id": sw_id, "name": name, "icon_text": icon_text, "icon_bg": icon_bg, "icon_fg": icon_fg,
                    "kind": "acp", "binary_path": "", "status": "not_found", "status_detail": f"未安装 {bin_name}",
                    "models": [], "default_model": "", "quota": {"supported": False}, "sort_order": sort_order,
                }
            models = list(prev_sw.get("models") or fallback_models)
            if not _should_active_probe(sw_id, prev_sw or None, safe_readonly=False):
                return {
                    "id": sw_id, "name": name, "icon_text": icon_text, "icon_bg": icon_bg, "icon_fg": icon_fg,
                    "kind": "acp", "binary_path": bpath,
                    "status": prev_sw.get("status") or "needs_login",
                    "status_detail": prev_sw.get("status_detail") or f"已安装 {name}，尚未接入（点「测试并连接」后启用）",
                    "models": models, "default_model": prev_sw.get("default_model") or (models[0] if models else "default"),
                    "quota": {"supported": False}, "extra": sw_extra, "sort_order": sort_order,
                }
            extra_env: dict[str, str] = dict(_NON_INTERACTIVE_PROBE_ENV)
            if saved_key and key_env_names:
                for env_k in key_env_names:
                    extra_env[env_k] = saved_key

            if models_cmd:
                try:
                    full_env = _merge_non_interactive_env(extra_env)
                    mres = subprocess.run(
                        [bpath, *models_cmd],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=5,
                        env=full_env,
                    )
                    if mres.returncode == 0 and mres.stdout.strip():
                        parsed = [
                            ln.split()[0].strip()
                            for ln in mres.stdout.splitlines()
                            if ln.strip() and not ln.strip().startswith(("#", "-", "Model", "ID", "─", "⠋"))
                        ]
                        if parsed:
                            models = list(dict.fromkeys(parsed))
                except Exception:
                    pass

            if check_cmd:
                try:
                    cres = subprocess.run(
                        [bpath, *check_cmd],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=5,
                        env=_merge_non_interactive_env(extra_env),
                    )
                    if cres.returncode != 0:
                        return {
                            "id": sw_id, "name": name, "icon_text": icon_text, "icon_bg": icon_bg, "icon_fg": icon_fg,
                            "kind": "acp", "binary_path": bpath, "status": "needs_login",
                            "status_detail": f"已安装，需完成 {bin_name} 初始化配置",
                            "models": models, "default_model": models[0] if models else "default",
                            "quota": {"supported": False}, "extra": sw_extra, "sort_order": sort_order,
                        }
                except Exception:
                    pass

            status = "needs_login"
            detail = f"已安装 {name}，需要完成账号或模型配置"
            dyn_efforts: dict[str, Any] = {}
            resolved_default = ""
            probe_cwd = tempfile.gettempdir()
            probe = AcpSessionRunner(sw_id, [bpath, *acp_args], probe_cwd, extra_env=extra_env)
            try:
                probe.ensure_started()
                sn = probe._wait_resp(probe._send_req("session/new", {"cwd": probe_cwd, "mcpServers": []}), timeout=7.0)
                if "error" not in sn:
                    status = "connected"
                    sn_res = sn.get("result") or {}
                    cfg_opts = sn_res.get("configOptions") or []
                    p_models, dyn_efforts = _parse_acp_models_and_efforts(cfg_opts)
                    acp_current = _extract_acp_current_model(sn_res)
                    if p_models:
                        if sw_id == "hermes":
                            models, resolved_default = filter_hermes_acp_models(p_models, current_model=acp_current)
                        else:
                            models = p_models
                            if acp_current and acp_current in models:
                                resolved_default = acp_current
                                models = [acp_current, *[m for m in models if m != acp_current]]
                    if dyn_efforts and models:
                        model_set = set(models)
                        dyn_efforts = {k: v for k, v in dyn_efforts.items() if k in model_set}
                    detail = f"已连接，可用模型 {len(models)} 个"
                else:
                    err_m = str((sn["error"] or {}).get("message") or sn["error"])[:44]
                    detail = f"需要登录或配置（{err_m}）"
            except Exception as exc:
                detail = f"需要登录或启动后台服务（{str(exc)[:40]}）"
            finally:
                probe.close()

            if dyn_efforts:
                sw_extra["model_efforts"] = dyn_efforts
            final_default = resolved_default or (models[0] if models else "default")
            return {
                "id": sw_id, "name": name, "icon_text": icon_text, "icon_bg": icon_bg, "icon_fg": icon_fg,
                "kind": "acp", "binary_path": bpath, "status": status, "status_detail": detail,
                "models": models, "default_model": final_default,
                "quota": {"supported": False}, "extra": sw_extra, "sort_order": sort_order,
            }

        def _probe_workbuddy() -> dict[str, Any]:
            wb_cli = _find_exec(WORKBUDDY_CLI_PATHS, "codebuddy")
            wb_app = find_existing_app_bundle(WORKBUDDY_APP_PATHS)
            prev_wb = self.db.get_software("workbuddy") or {}
            wb_extra = dict(prev_wb.get("extra") or {})
            cdp_port = int(wb_extra.get("cdp_port") or DESKTOP_CHATBOX_DEFAULTS["workbuddy"]["cdp_port"])
            wb_extra["cdp_port"] = cdp_port
            wb_extra["available_modes"] = ["acp", "desktop_cdp"]
            if wb_app:
                wb_extra["app_path"] = str(wb_app)

            pref_mode = str(wb_extra.get("preferred_mode") or "").strip()
            if pref_mode not in ("acp", "desktop_cdp"):
                pref_mode = "acp" if wb_cli else "desktop_cdp"
            wb_extra["preferred_mode"] = pref_mode
            default_models = list(DESKTOP_CHATBOX_DEFAULTS["workbuddy"]["models"])

            if is_cdp_port_open(cdp_port) and (pref_mode == "desktop_cdp" or not wb_cli):
                return {
                    "id": "workbuddy", "name": "WorkBuddy", "icon_text": "WB", "icon_bg": "#dbeafe", "icon_fg": "#1e40af",
                    "kind": "desktop_cdp", "binary_path": str(wb_app or ""), "status": "connected",
                    "status_detail": f"已连上桌面软件聊天框（本地端口 {cdp_port}）",
                    "models": default_models, "default_model": default_models[0],
                    "quota": {"supported": False}, "extra": wb_extra, "sort_order": 6,
                }

            if pref_mode == "acp" and wb_cli:
                acp_item = _probe_generic_acp(
                    sw_id="workbuddy", name="WorkBuddy", icon_text="WB", icon_bg="#dbeafe", icon_fg="#1e40af",
                    candidates=WORKBUDDY_CLI_PATHS, bin_name="codebuddy", acp_args=["--acp"],
                    fallback_models=default_models, sort_order=6,
                    key_env_names=["CODEBUDDY_API_KEY", "HUNYUAN_API_KEY"],
                )
                merged_extra = {**wb_extra, **(acp_item.get("extra") or {})}
                acp_item["extra"] = merged_extra
                return acp_item

            if wb_app:
                return {
                    "id": "workbuddy", "name": "WorkBuddy", "icon_text": "WB", "icon_bg": "#dbeafe", "icon_fg": "#1e40af",
                    "kind": "desktop_cdp", "binary_path": str(wb_app), "status": "needs_login",
                    "status_detail": "已检测到桌面端，点击「启动并连接桌面端」即可连上聊天框",
                    "models": default_models, "default_model": default_models[0],
                    "quota": {"supported": False}, "extra": wb_extra, "sort_order": 6,
                }

            return {
                "id": "workbuddy", "name": "WorkBuddy", "icon_text": "WB", "icon_bg": "#dbeafe", "icon_fg": "#1e40af",
                "kind": "acp" if pref_mode == "acp" else "desktop_cdp", "binary_path": "", "status": "not_found",
                "status_detail": "未安装 WorkBuddy 桌面端或 codebuddy 命令行",
                "models": [], "default_model": "", "quota": {"supported": False},
                "extra": wb_extra, "sort_order": 6,
            }

        def _probe_doubao_work() -> dict[str, Any]:
            db_app = find_existing_app_bundle(DOUBAO_APP_PATHS)
            db_cli = _find_exec(DOUBAO_CLI_PATHS, "doubao")
            prev_db = self.db.get_software("doubao-work") or {}
            db_extra = dict(prev_db.get("extra") or {})
            cdp_port = int(db_extra.get("cdp_port") or DESKTOP_CHATBOX_DEFAULTS["doubao-work"]["cdp_port"])
            db_extra["cdp_port"] = cdp_port
            db_extra["available_modes"] = ["desktop_cdp", "pty_cli"]
            if db_app:
                db_extra["app_path"] = str(db_app)

            pref_mode = str(db_extra.get("preferred_mode") or "").strip()
            if pref_mode not in ("desktop_cdp", "pty_cli"):
                pref_mode = "pty_cli" if (db_cli and not db_app and not is_cdp_port_open(cdp_port)) else "desktop_cdp"
            db_extra["preferred_mode"] = pref_mode
            default_models = list(DESKTOP_CHATBOX_DEFAULTS["doubao-work"]["models"])

            if is_cdp_port_open(cdp_port) and pref_mode == "desktop_cdp":
                return {
                    "id": "doubao-work", "name": "豆包工作", "icon_text": "豆", "icon_bg": "#e0f2fe", "icon_fg": "#0369a1",
                    "kind": "desktop_cdp", "binary_path": str(db_app or ""), "status": "connected",
                    "status_detail": f"已连上豆包桌面聊天框（本地端口 {cdp_port}）",
                    "models": default_models, "default_model": default_models[0],
                    "quota": {"supported": False}, "extra": db_extra, "sort_order": 7,
                }

            if pref_mode == "pty_cli" and db_cli:
                cli_ok = False
                if _should_active_probe("doubao-work", prev_db or None, safe_readonly=False):
                    try:
                        ares = subprocess.run(
                            [db_cli, "auth", "status", "--verify"],
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            text=True,
                            timeout=4,
                            env=_merge_non_interactive_env(),
                        )
                        out_low = (ares.stdout + ares.stderr).lower()
                        if ares.returncode == 0 and "not" not in out_low and "未登录" not in out_low:
                            cli_ok = True
                    except Exception:
                        pass
                return {
                    "id": "doubao-work", "name": "豆包工作", "icon_text": "豆", "icon_bg": "#e0f2fe", "icon_fg": "#0369a1",
                    "kind": "pty_cli", "binary_path": db_cli,
                    "status": "connected" if cli_ok else "needs_login",
                    "status_detail": "已连接豆包官方终端工具" if cli_ok else "已安装 doubao 终端工具，请在终端运行 doubao login 扫码登录后点「测试并连接」",
                    "models": default_models, "default_model": default_models[0],
                    "quota": {"supported": False}, "extra": db_extra, "sort_order": 7,
                }

            if db_app:
                return {
                    "id": "doubao-work", "name": "豆包工作", "icon_text": "豆", "icon_bg": "#e0f2fe", "icon_fg": "#0369a1",
                    "kind": "desktop_cdp", "binary_path": str(db_app), "status": "needs_login",
                    "status_detail": "已检测到豆包桌面客户端，点击「启动并连接桌面端」即可后台收发消息",
                    "models": default_models, "default_model": default_models[0],
                    "quota": {"supported": False}, "extra": db_extra, "sort_order": 7,
                }

            return {
                "id": "doubao-work", "name": "豆包工作", "icon_text": "豆", "icon_bg": "#e0f2fe", "icon_fg": "#0369a1",
                "kind": "desktop_cdp", "binary_path": "", "status": "not_found",
                "status_detail": "未安装豆包工作桌面端或 doubao 终端工具（也可在下方添加火山方舟接口）",
                "models": [], "default_model": "", "quota": {"supported": False},
                "extra": db_extra, "sort_order": 7,
            }

        def _probe_local_http_engine(
            *,
            sw_id: str,
            name: str,
            icon_text: str,
            icon_bg: str,
            icon_fg: str,
            base_url: str,
            cli_candidates: list[pathlib.Path],
            cli_name: str,
            sort_order: int,
        ) -> dict[str, Any] | None:
            cli_bin = _find_exec(cli_candidates, cli_name)
            try:
                models = probe_openai_compatible_models(base_url, timeout=1.6)
                if models:
                    return {
                        "id": sw_id, "name": name, "icon_text": icon_text, "icon_bg": icon_bg, "icon_fg": icon_fg,
                        "kind": "openai_api", "binary_path": cli_bin, "status": "connected",
                        "status_detail": f"本地服务运行中，已载入模型 {len(models)} 个（纯文本模式）",
                        "models": models, "default_model": models[0],
                        "quota": {"supported": False}, "extra": {"base_url": base_url}, "sort_order": sort_order,
                    }
            except Exception:
                pass
            if cli_bin:
                return {
                    "id": sw_id, "name": name, "icon_text": icon_text, "icon_bg": icon_bg, "icon_fg": icon_fg,
                    "kind": "openai_api", "binary_path": cli_bin, "status": "needs_login",
                    "status_detail": f"已安装 {name}，启动本地服务并加载模型后即可使用",
                    "models": [], "default_model": "", "quota": {"supported": False},
                    "extra": {"base_url": base_url}, "sort_order": sort_order,
                }
            return None

        task_specs: list[tuple[str, Callable[[], dict[str, Any] | None]]] = [
            ("antigravity", _probe_agy),
            ("codex", _probe_codex),
            ("claude-code", _probe_claude_code),
            ("deepseek", _probe_deepseek),
            ("gemini-cli", _probe_gemini),
            ("workbuddy", _probe_workbuddy),
            ("doubao-work", _probe_doubao_work),
            (
                "hermes",
                lambda: _probe_generic_acp(
                    sw_id="hermes", name="Hermes Agent", icon_text="Hm", icon_bg="#fae8ff", icon_fg="#86198f",
                    candidates=HERMES_PATHS, bin_name="hermes", acp_args=["acp", "--accept-hooks"],
                    fallback_models=["default"], sort_order=8, check_cmd=["acp", "--check"],
                ),
            ),
            (
                "grok",
                lambda: _probe_generic_acp(
                    sw_id="grok", name="Grok Build", icon_text="Gk", icon_bg="#f1f5f9", icon_fg="#0f172a",
                    candidates=GROK_PATHS, bin_name="grok", acp_args=["agent", "stdio"],
                    fallback_models=["grok-4", "grok-4-fast", "grok-3-mini"], sort_order=9,
                    models_cmd=["models"], key_env_names=["XAI_API_KEY", "GROK_API_KEY"],
                ),
            ),
            (
                "openclaw",
                lambda: _probe_generic_acp(
                    sw_id="openclaw", name="OpenClaw", icon_text="OC", icon_bg="#ffe4e6", icon_fg="#9f1239",
                    candidates=OPENCLAW_PATHS, bin_name="openclaw", acp_args=["acp"],
                    fallback_models=["default"], sort_order=10,
                ),
            ),
            (
                "opencode",
                lambda: _probe_generic_acp(
                    sw_id="opencode", name="OpenCode", icon_text="Op", icon_bg="#e0f2fe", icon_fg="#075985",
                    candidates=OPENCODE_PATHS, bin_name="opencode", acp_args=["acp"],
                    fallback_models=["default"], sort_order=11, models_cmd=["models"],
                ),
            ),
            (
                "qwen-code",
                lambda: _probe_generic_acp(
                    sw_id="qwen-code", name="Qwen Code", icon_text="Qw", icon_bg="#ede9fe", icon_fg="#5b21b6",
                    candidates=QWEN_PATHS, bin_name="qwen", acp_args=["--acp"],
                    fallback_models=["qwen3-coder-plus"], sort_order=12,
                ),
            ),
            (
                "kimi-cli",
                lambda: _probe_generic_acp(
                    sw_id="kimi-cli", name="Kimi CLI", icon_text="Km", icon_bg="#ccfbf1", icon_fg="#115e59",
                    candidates=KIMI_PATHS, bin_name="kimi", acp_args=["acp"],
                    fallback_models=["kimi-k2"], sort_order=13,
                ),
            ),
            (
                "lmstudio",
                lambda: _probe_local_http_engine(
                    sw_id="lmstudio", name="LM Studio", icon_text="LM", icon_bg="#ecfccb", icon_fg="#3f6212",
                    base_url="http://127.0.0.1:1234/v1", cli_candidates=LMS_PATHS, cli_name="lms", sort_order=14,
                ),
            ),
            (
                "ollama",
                lambda: _probe_local_http_engine(
                    sw_id="ollama", name="Ollama", icon_text="Ol", icon_bg="#f3f4f6", icon_fg="#1f2937",
                    base_url="http://127.0.0.1:11434/v1", cli_candidates=OLLAMA_PATHS, cli_name="ollama", sort_order=15,
                ),
            ),
        ]

        active_tasks = [fn for sid, fn in task_specs if _should_include(sid)]
        discovered: list[dict[str, Any]] = []
        if active_tasks:
            with ThreadPoolExecutor(max_workers=min(6, len(active_tasks))) as pool:
                futs = [pool.submit(fn) for fn in active_tasks]
                for fut in futs:
                    try:
                        res_item = fut.result(timeout=18)
                        if res_item:
                            discovered.append(res_item)
                    except Exception as exc:
                        self.db.log_diagnostic("本机软件扫描异常", str(exc), level="warn")

        # Shared browser host settings (used for any legacy `web_browser` rows & external web tools)
        bridge_conn = self.db.get_external_connector("browser_bridge") or {}
        bridge_cfg = dict(bridge_conn.get("config") or {})
        shared_host = str(bridge_cfg.get("host_mode") or "chrome_daily_cdp").strip()
        if shared_host not in ("chrome_daily_cdp", "local_chrome_cdp"):
            shared_host = "chrome_daily_cdp"
        shared_port = int(bridge_cfg.get("cdp_port") or SHARED_WEB_BROWSER_PORT)

        # Clean up legacy `google-flow` and removed `gemini-web` rows from AI software list if unused
        if norm_mode != "single":
            for legacy_id in ("google-flow", "gemini-web"):
                if legacy_id in existing_map:
                    try:
                        in_use_groups = [
                            g for g in self.db.list_groups(include_archived=True)
                            if any(m.get("software_id") == legacy_id for m in (g.get("members") or []))
                        ]
                        if not in_use_groups:
                            self.db.delete_software(legacy_id)
                            existing_map.pop(legacy_id, None)
                    except Exception:
                        pass

        agy_discovered = next((x for x in discovered if x["id"] == "antigravity"), None) or existing_map.get("antigravity")

        # Refresh manually added `openai_api`, `web_browser`, and `desktop_cdp` entries
        builtin_ids = {item["id"] for item in discovered} | set(BUILTIN_SOFTWARE_LABELS.keys())
        for existing_sw in existing_all:
            eid = existing_sw["id"]
            if eid in builtin_ids:
                continue
            if not _should_include(eid):
                continue
            ekind = existing_sw.get("kind")
            ex = dict(existing_sw.get("extra") or {})
            if ekind == "openai_api":
                burl = str(ex.get("base_url") or "").strip()
                akey = str(ex.get("api_key") or "").strip()
                if not burl:
                    continue
                try:
                    from ..quota_tracker import probe_official_balance_api

                    afmt = str(ex.get("api_format") or "auto")
                    live_models = probe_openai_compatible_models(burl, akey, timeout=4.0, api_format=afmt)
                    if live_models:
                        api_quota = probe_official_balance_api(burl, akey, timeout=5.0) if akey else None
                        item_upd: dict[str, Any] = {
                            **existing_sw,
                            "status": "connected",
                            "status_detail": f"已连接，自动同步模型 {len(live_models)} 个",
                            "models": live_models,
                        }
                        if api_quota:
                            item_upd["quota"] = api_quota
                        discovered.append(item_upd)
                except Exception as api_probe_exc:
                    err_low = str(api_probe_exc).lower()
                    if any(tok in err_low for tok in ("401", "403", "unauthorized", "invalid_api_key", "authentication", "forbidden")):
                        discovered.append(
                            {
                                **existing_sw,
                                "status": "needs_login",
                                "status_detail": f"接口密钥失效或无权限（{str(api_probe_exc)[:48]}）",
                            }
                        )
                    elif norm_mode == "single":
                        discovered.append(
                            {
                                **existing_sw,
                                "status": "needs_login",
                                "status_detail": f"接口连接失败（{str(api_probe_exc)[:48]}）",
                            }
                        )
            elif ekind == "web_browser":
                bhost = str(ex.get("browser_host") or shared_host)
                cport = int(ex.get("cdp_port") or shared_port)
                w_st, w_dt, w_bp = self._evaluate_web_tool_status(
                    tool_name=existing_sw.get("name", "网页工具"),
                    browser_host=bhost,
                    cdp_port=cport,
                    agy_item=agy_discovered,
                )
                discovered.append(
                    {
                        **existing_sw,
                        "binary_path": w_bp,
                        "status": w_st,
                        "status_detail": w_dt,
                    }
                )
            elif ekind == "desktop_cdp":
                cport = int(ex.get("cdp_port") or 9228)
                port_ok = is_cdp_port_open(cport)
                discovered.append(
                    {
                        **existing_sw,
                        "status": "connected" if port_ok else "needs_login",
                        "status_detail": f"已连上桌面聊天框（端口 {cport}）" if port_ok else f"等待桌面端调试端口 {cport} 启动",
                    }
                )

        new_models_map: dict[str, list[str]] = {}
        disconnected_list: list[dict[str, Any]] = []
        for item in discovered:
            prev_item = existing_map.get(item["id"])
            prev_status = str((prev_item or {}).get("status") or "")
            arrivals = self.db.upsert_software(item)
            if arrivals:
                new_models_map[item["name"]] = arrivals
            if prev_status == "connected" and item.get("status") != "connected":
                self.close_runners_for_software(item["id"])
                disconnected_list.append(
                    {
                        "id": item["id"],
                        "name": item.get("name") or item["id"],
                        "status": item.get("status") or "needs_login",
                        "reason": str(item.get("status_detail") or "连接已断开，请重新登录")[:120],
                    }
                )
            elif prev_status != "connected" and item.get("status") == "connected":
                self.close_runners_for_software(item["id"])
            if item["status"] != "not_found":
                self.db.log_diagnostic(
                    f"扫描 {item['name']}：{item['status_detail']}",
                    f"路径: {item['binary_path'] or ((item.get('extra') or {}).get('target_url') or (item.get('extra') or {}).get('base_url') or '未找到')}",
                    level="info" if item["status"] == "connected" else "warn",
                    sw_id=item["id"],
                )
        self.last_new_models = new_models_map
        self.last_disconnected_softwares = disconnected_list

        # Ensure butler software points to a connected general-purpose AI software (not a single-purpose web media tool)
        all_sw = self.db.list_softwares()
        settings = self.db.get_settings()
        cur_butler_sw = settings.get("butler_sw_id", "antigravity")
        sw_map = {s["id"]: s for s in all_sw}
        if cur_butler_sw not in sw_map or sw_map[cur_butler_sw]["status"] != "connected" or sw_map[cur_butler_sw]["kind"] == "web_browser":
            first_conn = next(
                (s for s in all_sw if s["status"] == "connected" and s.get("kind") != "web_browser"),
                None,
            )
            if first_conn:
                self.db.set_setting("butler_sw_id", first_conn["id"])
                self.db.set_setting("butler_model", first_conn["default_model"])

        return self.db.list_softwares()

    def refresh_quotas(self, sw_id: str = "") -> list[dict[str, Any]]:
        """Lightweight official quota refresh for connected softwares (no full binary scan, no token cost)."""
        from ..quota_tracker import (
            merge_quota_preserving_config,
            probe_antigravity_quota,
            probe_official_balance_api,
        )

        target_id = (sw_id or "").strip()
        all_sw = self.db.list_softwares()
        targets = [
            s for s in all_sw
            if s.get("status") == "connected" and (not target_id or s.get("id") == target_id)
        ]
        if not targets:
            return all_sw

        probe_env = sanitize_subprocess_env(extra=_NON_INTERACTIVE_PROBE_ENV)

        def _refresh_one(sw: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
            sid = str(sw.get("id") or "")
            kind = str(sw.get("kind") or "")
            ex = dict(sw.get("extra") or {})
            try:
                if sid == "antigravity" or (kind == "acp" and pathlib.Path(str(sw.get("binary_path") or "")).name.lower().startswith("agy")):
                    agy_bin = str(sw.get("binary_path") or "") or _find_exec(AGY_PATHS, "agy")
                    if agy_bin:
                        q = probe_antigravity_quota(agy_bin, env=probe_env, timeout=12.0)
                        if q:
                            return sid, q
                elif sid == "codex" or kind == "codex_app_server":
                    cx_bin = str(sw.get("binary_path") or "") or _find_exec(CODEX_PATHS, "codex")
                    if cx_bin:
                        probe_runner = CodexSessionRunner(cx_bin, str(self.db.workspaces_dir))
                        try:
                            _, _, q = probe_runner.probe_models_and_quota()
                        finally:
                            probe_runner.close()
                        if q and q.get("supported"):
                            return sid, q
                elif kind == "openai_api":
                    burl = str(ex.get("base_url") or "").strip()
                    akey = str(ex.get("api_key") or "").strip()
                    if burl and akey:
                        q = probe_official_balance_api(burl, akey, timeout=6.0)
                        if q:
                            return sid, q
            except Exception as exc:
                self.db.log_diagnostic(f"刷新 {sw.get('name', sid)} 额度失败", str(exc), level="warn", sw_id=sid)
            return sid, None

        with ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
            futs = [pool.submit(_refresh_one, s) for s in targets]
            for fut in futs:
                try:
                    sid, fresh_q = fut.result(timeout=18)
                except Exception:
                    continue
                cur_sw = self.db.get_software(sid)
                if not cur_sw:
                    continue
                if fresh_q:
                    merged = merge_quota_preserving_config(cur_sw.get("quota"), fresh_q)
                    upd_patch: dict[str, Any] = {"quota": merged}
                    old_detail = str(cur_sw.get("status_detail") or "")
                    base_detail = re.sub(r"[，,]\s*(?:窗口余|5小时余)\s*\d+%", "", old_detail).strip()
                    if merged.get("supported") and merged.get("quota_kind") == "window_pct":
                        pct_val = merged.get("remaining_5h_pct")
                        if pct_val is None:
                            pct_val = merged.get("min_remaining_pct")
                        if pct_val is not None and base_detail:
                            upd_patch["status_detail"] = f"{base_detail}，5小时余 {pct_val}%"
                    self.db.update_software_config(sid, upd_patch)
                elif (cur_sw.get("quota") or {}).get("supported"):
                    # Re-evaluate time-dependent recovery status
                    merged = merge_quota_preserving_config(cur_sw.get("quota"), None)
                    self.db.update_software_config(sid, {"quota": merged})

        return self.db.list_softwares()

    def _evaluate_web_tool_status(
        self,
        *,
        tool_name: str,
        browser_host: str,
        cdp_port: int,
        agy_item: dict[str, Any] | None,
    ) -> tuple[str, str, str]:
        if browser_host == "antigravity_browser":
            agy_bin = (agy_item or {}).get("binary_path") or _find_exec(AGY_PATHS, "agy")
            if agy_item and agy_item.get("status") == "connected":
                return (
                    "connected",
                    "复用 Antigravity 内置浏览器已登录环境，生成文件自动取回协作组",
                    str(agy_bin),
                )
            if agy_bin:
                return (
                    "needs_login",
                    f"请先在 Antigravity 登录账号，并在内置浏览器里登录 {tool_name}",
                    str(agy_bin),
                )
            chrome_bin = find_local_chrome_binary()
            if chrome_bin:
                return (
                    "needs_login",
                    "建议切换为「直连日常 Chrome」或「共享独立 Chrome」",
                    "",
                )
            return ("not_found", "未检测到可用的浏览器执行环境", "")

        chrome_bin = find_local_chrome_binary()
        probe = probe_browser_cdp_connection(host_mode=browser_host, cdp_port=cdp_port, timeout=1.5)
        if probe.get("ok"):
            return (
                "connected",
                f"{probe.get('detail') or '浏览器已连接'}，生成文件自动取回协作组",
                chrome_bin,
            )
        if chrome_bin:
            return (
                "needs_login",
                "请在日常 Chrome 开启远程调试或点击「打开浏览器登录」完成一次账号登录",
                chrome_bin,
            )
        return ("not_found", "未找到本机 Chrome / Edge 浏览器", "")

    def get_or_create_runner(self, runner_key: str, sw: dict[str, Any], cwd: str) -> RunnerInstance:
        norm_cwd = str(pathlib.Path(cwd).expanduser().resolve())
        with self._lock:
            existing = self._runners.get(runner_key)
            if existing is not None and existing.cwd == norm_cwd:
                return existing
            if existing is not None:
                existing.close()

            kind = sw["kind"]
            sw_id = sw["id"]
            bpath = sw.get("binary_path") or ""
            extra = sw.get("extra") or {}
            saved_key = str(extra.get("api_key") or "").strip()

            if kind == "codex_app_server":
                runner: RunnerInstance = CodexSessionRunner(bpath, norm_cwd)
            elif kind == "claude_code" or sw_id == "claude-code":
                c_env = {"ANTHROPIC_API_KEY": saved_key} if saved_key else {}
                runner = ClaudeCodeRunner(bpath, norm_cwd, extra_env=c_env)
            elif kind == "desktop_cdp":
                defaults = DESKTOP_CHATBOX_DEFAULTS.get(sw_id, {})
                cport = int(extra.get("cdp_port") or defaults.get("cdp_port") or 9225)
                app_path = str(extra.get("app_path") or bpath or "")
                url_kw = list(extra.get("url_keywords") or defaults.get("url_keywords") or [])
                runner = DesktopChatboxCdpRunner(
                    sw_id,
                    norm_cwd,
                    cdp_port=cport,
                    app_path=app_path,
                    url_keywords=url_kw,
                )
            elif kind == "pty_cli":
                runner = PtyInteractiveRunner(sw_id, [bpath], norm_cwd)
            elif kind == "web_browser":
                runner = WebToolBrowserRunner(
                    sw_id,
                    sw.get("name") or sw_id,
                    norm_cwd,
                    target_url=str(extra.get("target_url") or "https://labs.google/fx/tools/flow"),
                    browser_host=str(extra.get("browser_host") or "chrome_daily_cdp"),
                    cdp_port=int(extra.get("cdp_port") or SHARED_WEB_BROWSER_PORT),
                    output_subdir=str(extra.get("output_subdir") or sw_id),
                )
            elif sw_id == "deepseek":
                runner = AcpSessionRunner(
                    "deepseek",
                    [bpath, "--profile", "acp"],
                    norm_cwd,
                    extra_env={"DSH_PERMISSION_MODE": "read-only"},
                )
            elif sw_id == "gemini-cli":
                gem_env = dict(_NON_INTERACTIVE_PROBE_ENV)
                if saved_key:
                    gem_env["GEMINI_API_KEY"] = saved_key
                    gem_env["GOOGLE_API_KEY"] = saved_key
                runner = AcpSessionRunner("gemini-cli", [bpath, "--acp", "--skip-trust"], norm_cwd, extra_env=gem_env)
            elif sw_id == "workbuddy":
                wb_env = {"CODEBUDDY_API_KEY": saved_key, "HUNYUAN_API_KEY": saved_key} if saved_key else {}
                runner = AcpSessionRunner("workbuddy", [bpath, "--acp"], norm_cwd, extra_env=wb_env)
            elif sw_id == "hermes":
                runner = AcpSessionRunner("hermes", [bpath, "acp", "--accept-hooks"], norm_cwd)
            elif sw_id == "grok":
                g_env = {"XAI_API_KEY": saved_key, "GROK_API_KEY": saved_key} if saved_key else {}
                runner = AcpSessionRunner("grok", [bpath, "agent", "stdio"], norm_cwd, extra_env=g_env)
            elif sw_id in ("openclaw", "opencode", "kimi-cli"):
                runner = AcpSessionRunner(sw_id, [bpath, "acp"], norm_cwd)
            elif sw_id == "qwen-code":
                runner = AcpSessionRunner(sw_id, [bpath, "--acp"], norm_cwd)
            elif sw_id == "antigravity":
                cur_gd = os.environ.get("GODEBUG", "").strip()
                gd_val = cur_gd if "http2client=0" in cur_gd else (f"{cur_gd},http2client=0" if cur_gd else "http2client=0")
                runner = AcpSessionRunner(
                    "antigravity",
                    [bpath, "acp", "--stdio", "--disable-telemetry"],
                    norm_cwd,
                    extra_env={"GODEBUG": gd_val},
                )
            else:
                runner = AcpSessionRunner(sw_id, [bpath, "acp", "--stdio"], norm_cwd)
            self._runners[runner_key] = runner
            return runner

    def inspect_runner_liveness(self, runner_key: str, ext_session_id: str = "") -> dict[str, Any] | None:
        with self._lock:
            runner = self._runners.get(runner_key)
        if runner is None or not hasattr(runner, "inspect_liveness"):
            return None
        return runner.inspect_liveness(ext_session_id)

    def launch_or_connect_software(self, sw: dict[str, Any], folder_path: str = "") -> dict[str, Any]:
        """Interactive helper for Settings Center '启动并连接桌面端' / '打开浏览器登录' actions (`S16-v0.2`)."""
        kind = sw.get("kind")
        sw_id = sw.get("id", "")
        extra = dict(sw.get("extra") or {})

        if kind == "desktop_cdp":
            defaults = DESKTOP_CHATBOX_DEFAULTS.get(sw_id, {})
            cport = int(extra.get("cdp_port") or defaults.get("cdp_port") or 9225)
            app_path = str(extra.get("app_path") or sw.get("binary_path") or "")
            res = launch_app_with_cdp(app_path, cport)
            if res.get("ok"):
                models = sw.get("models") or list(defaults.get("models") or ["default"])
                self.db.upsert_software(
                    {
                        **sw,
                        "status": "connected",
                        "status_detail": f"已连上桌面软件聊天框（本地端口 {cport}）",
                        "models": models,
                        "default_model": sw.get("default_model") or models[0],
                    }
                )
            return res

        if kind == "web_browser":
            bhost = str(extra.get("browser_host") or "chrome_daily_cdp")
            turl = str(extra.get("target_url") or "https://labs.google/fx/tools/flow")
            cport = int(extra.get("cdp_port") or SHARED_WEB_BROWSER_PORT)
            if bhost == "antigravity_browser":
                norm_dir = str(pathlib.Path(folder_path or self.db.workspaces_dir).expanduser().resolve())
                if AGY_IDE_APP.exists() and _open_app_in_os(str(AGY_IDE_APP) if sys.platform != "darwin" else "Antigravity", norm_dir):
                    return {
                        "ok": True,
                        "launched": True,
                        "note": "已打开 Antigravity 桌面客户端。建议改用「直连日常 Chrome」以获得更顺畅的网页控制体验。",
                    }
                return {
                    "ok": False,
                    "error": "未找到 Antigravity 桌面客户端，请切换为「直连日常 Chrome」或「共享独立 Chrome」。",
                }
            res = open_or_focus_web_tab(
                target_url=turl,
                host_mode=bhost,
                cdp_port=cport,
                url_keywords=list(extra.get("url_keywords") or []),
                sw_id=sw_id,
            )
            if res.get("ok"):
                self.db.upsert_software(
                    {
                        **sw,
                        "status": "connected",
                        "status_detail": "浏览器已连接，生成文件自动取回协作组",
                    }
                )
            return res

        if kind == "pty_cli":
            bpath = sw.get("binary_path") or "doubao"
            return {
                "ok": True,
                "launched": False,
                "cli_cmd": f'"{bpath}" login',
                "note": f"请在终端运行 `{bpath} login` 完成扫码登录，随后点击「刷新检测」即可连接。",
            }

        return self.open_in_native_app(sw, folder_path or str(self.db.workspaces_dir))

    def open_in_native_app(self, sw: dict[str, Any], folder_path: str, ext_session_id: str = "") -> dict[str, Any]:
        """Launch or guide opening the member's project/session in its native local app (`D-33` & `S16-v0.2`)."""
        norm_dir = str(pathlib.Path(folder_path).expanduser().resolve())
        pathlib.Path(norm_dir).mkdir(parents=True, exist_ok=True)
        sw_id = sw.get("id", "")
        kind = sw.get("kind", "")
        bpath = sw.get("binary_path", "")

        if kind in ("desktop_cdp", "web_browser"):
            return self.launch_or_connect_software(sw, norm_dir)

        if sw_id == "codex" and bpath:
            launched = False
            try:
                subprocess.Popen([bpath, "app", norm_dir], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                launched = True
            except Exception:
                launched = _open_folder_in_os(norm_dir)
            cmd_hint = f'"{bpath}" resume {ext_session_id}' if ext_session_id else f'"{bpath}" app "{norm_dir}"'
            return {
                "ok": True,
                "launched": launched,
                "note": "已唤起 Codex 桌面软件并定位到当前协作组文件夹，你可以在左侧对应项目下直接看到此对话。",
                "cli_cmd": cmd_hint,
                "folder_path": norm_dir,
            }

        if sw_id == "claude-code" and bpath:
            launched = False
            if CLAUDE_DESKTOP_APP.exists() and ext_session_id:
                try:
                    subprocess.Popen([bpath, "--desktop", "--resume", ext_session_id], cwd=norm_dir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    launched = True
                except Exception:
                    launched = _open_folder_in_os(norm_dir)
            else:
                launched = _open_folder_in_os(norm_dir)
            cli_cmd = f'cd "{norm_dir}" && "{bpath}" --resume {ext_session_id}' if ext_session_id else f'cd "{norm_dir}" && "{bpath}" -c'
            return {
                "ok": True,
                "launched": launched,
                "note": "已为你打开项目目录（若已安装 Claude 桌面客户端会自动唤起续看会话），你也可复制下方终端命令恢复该会话。",
                "cli_cmd": cli_cmd,
                "folder_path": norm_dir,
            }

        if sw_id == "deepseek":
            launched = _open_app_in_os("DeepSeek Harness", norm_dir) or _open_folder_in_os(norm_dir)
            return {
                "ok": True,
                "launched": launched,
                "note": "已唤起 DeepSeek Harness 桌面软件并打开当前协作组文件夹。" if launched else "请手动打开 DeepSeek Harness 并定位到当前协作组文件夹。",
                "cli_cmd": f'cd "{norm_dir}" && "{bpath}"' if bpath else "",
                "folder_path": norm_dir,
            }

        if sw_id == "workbuddy":
            wb_app = find_existing_app_bundle(WORKBUDDY_APP_PATHS)
            if wb_app:
                launched = _open_app_in_os(str(wb_app), norm_dir) or _open_folder_in_os(norm_dir)
            else:
                launched = _open_folder_in_os(norm_dir)
            return {
                "ok": True,
                "launched": launched,
                "note": "已打开 WorkBuddy 与当前协作组文件夹。" if wb_app else "已在系统文件管理器中打开当前协作组文件夹。",
                "cli_cmd": f'cd "{norm_dir}" && "{bpath}"' if bpath else f'cd "{norm_dir}"',
                "folder_path": norm_dir,
            }

        if sw_id == "antigravity":
            launched = False
            if AGY_IDE_APP.exists():
                launched = _open_app_in_os(str(AGY_IDE_APP) if sys.platform != "darwin" else "Antigravity", norm_dir)
            if not launched:
                launched = _open_folder_in_os(norm_dir)
            cli_cmd = f'cd "{norm_dir}" && "{bpath}" --conversation {ext_session_id}' if (bpath and ext_session_id) else f'cd "{norm_dir}" && "{bpath}" -c'
            return {
                "ok": True,
                "launched": launched,
                "note": "说明：Antigravity 命令行默认把后台会话保存在独立的 antigravity-cli 目录（不直接混入桌面端侧边栏列表，避免锁冲突）。已为你打开该项目目录，你也可以复制下方命令在终端继续查看该会话，或直接在本平台的「对话记录」中查看每轮详情。",
                "cli_cmd": cli_cmd,
                "folder_path": norm_dir,
            }

        opened = _open_folder_in_os(norm_dir)
        cli_hint = f'cd "{norm_dir}" && "{bpath}"' if bpath else f'cd "{norm_dir}"'
        return {
            "ok": True,
            "launched": opened,
            "note": "已在系统文件管理器中打开该协作组文件夹。" if opened else "当前环境未能自动打开文件管理器，请直接前往下方目录路径。",
            "cli_cmd": cli_hint,
            "folder_path": norm_dir,
        }

    def interrupt_runner(self, runner_key: str) -> bool:
        aborted_api = self._api_runner.interrupt(runner_key)
        with self._lock:
            runner = self._runners.get(runner_key)
        if not runner:
            return aborted_api
        return runner.interrupt() or aborted_api

    def close_runner(self, runner_key: str) -> None:
        self._api_runner.interrupt(runner_key)
        with self._lock:
            runner = self._runners.pop(runner_key, None)
        if runner:
            runner.close()

    def close_all(self) -> None:
        with self._lock:
            runners = list(self._runners.values())
            self._runners.clear()
        for r in runners:
            r.close()

    async def run_custom_software_turn(
        self,
        *,
        sw: dict[str, Any],
        prompt_text: str,
        model: str,
        cwd: str,
        runner_key: str = "",
        effort: str = "low",
        system_prompt: str = "",
        history_messages: list[dict[str, Any]] | None = None,
        image_attachments: list[dict[str, str]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_thought: Callable[[str], None] | None = None,
        on_tool_step: Callable[[str], None] | None = None,
        is_interrupted: Callable[[], bool] | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Support manually added CLI command or OpenAI/Claude inference HTTP endpoints."""
        if sw["kind"] == "openai_api":
            return await self._api_runner.run_turn(
                runner_key=runner_key or f"api:{sw.get('id', 'custom')}",
                sw=sw,
                prompt_text=prompt_text,
                model=model,
                effort=effort,
                system_prompt=system_prompt,
                history_messages=history_messages,
                image_attachments=image_attachments,
                tools=tools,
                tool_executor=tool_executor,
                on_delta=on_delta,
                on_thought=on_thought,
                on_tool_step=on_tool_step,
                is_interrupted=is_interrupted,
                timeout=timeout,
            )

        # Custom CLI command (also tracks newly generated output files in `cwd`)
        started_at = time.time()
        before_files = snapshot_workspace_files(cwd)
        cmd_tpl = sw["binary_path"]
        proc = await asyncio.create_subprocess_shell(
            cmd_tpl,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
        try:
            out_b, err_b = await asyncio.wait_for(
                proc.communicate(prompt_text.encode("utf-8")),
                timeout=max(10.0, float(timeout or 90.0)),
            )
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except Exception:
                pass
            raise TimeoutError(f"自定义命令行执行超时（超过 {int(max(10.0, float(timeout or 90.0)))} 秒）已自动终止进程")
        txt = out_b.decode("utf-8", errors="replace").strip()
        if not txt and err_b:
            raise RuntimeError(err_b.decode("utf-8", errors="replace").strip()[:300])
        if on_delta and txt:
            on_delta(txt)
        new_files = collect_new_artifacts(cwd, before_files, reply_text=txt, started_at=started_at)
        return {
            "ext_session_id": "",
            "text": txt,
            "thought": "",
            "tokens": max(20, len(txt) // 3),
            "interrupted": False,
            "quota": None,
            "output_files": new_files,
        }
