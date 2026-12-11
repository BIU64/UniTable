"""Declarative catalog of local CLI tools, desktop apps, web tools, and API presets (`S16-v0.2`)."""

from __future__ import annotations

import json
import os
import pathlib
import plistlib
import shutil
import sys
import urllib.request
from typing import Any

_HOME = pathlib.Path.home()
_LOCAL_APPDATA = pathlib.Path(os.environ.get("LOCALAPPDATA") or (_HOME / "AppData" / "Local"))
_APPDATA = pathlib.Path(os.environ.get("APPDATA") or (_HOME / "AppData" / "Roaming"))
_PROGRAM_FILES = pathlib.Path(os.environ.get("ProgramFiles") or "C:/Program Files")
_PROGRAM_FILES_X86 = pathlib.Path(os.environ.get("ProgramFiles(x86)") or "C:/Program Files (x86)")


_HOST_AGENT_ENV_PREFIXES = ("ANTIGRAVITY_", "AGY_REQUIRE_")
_HOST_AGENT_ENV_EXACT = frozenset({"CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"})


def sanitize_subprocess_env(
    base_env: dict[str, str] | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return a clean subprocess env stripped of nested host-agent control variables."""
    src = os.environ if base_env is None else base_env
    cleaned = {
        k: v
        for k, v in src.items()
        if k not in _HOST_AGENT_ENV_EXACT
        and not any(k.startswith(pfx) for pfx in _HOST_AGENT_ENV_PREFIXES)
    }
    if extra:
        cleaned.update(extra)
    return cleaned


def _cli_candidates(bin_name: str, extra: list[pathlib.Path] | None = None) -> list[pathlib.Path]:
    out: list[pathlib.Path] = list(extra or [])
    out.extend(
        [
            _HOME / ".local" / "bin" / bin_name,
            _HOME / ".npm-global" / "bin" / bin_name,
            pathlib.Path("/opt/homebrew/bin") / bin_name,
            pathlib.Path("/usr/local/bin") / bin_name,
            pathlib.Path("/usr/bin") / bin_name,
            pathlib.Path("/snap/bin") / bin_name,
        ]
    )
    if sys.platform == "win32":
        for ext in (".exe", ".cmd", ".bat"):
            out.extend(
                [
                    _HOME / ".local" / "bin" / f"{bin_name}{ext}",
                    _APPDATA / "npm" / f"{bin_name}{ext}",
                    _LOCAL_APPDATA / "Programs" / bin_name / f"{bin_name}{ext}",
                    _PROGRAM_FILES / bin_name / f"{bin_name}{ext}",
                ]
            )
    return out


CODEX_PATHS = _cli_candidates(
    "codex",
    [
        pathlib.Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
        _LOCAL_APPDATA / "Programs" / "Codex" / "codex.exe",
    ],
)
AGY_PATHS = _cli_candidates(
    "agy",
    [
        _HOME / ".gemini" / "bin" / ("agy.exe" if sys.platform == "win32" else "agy"),
    ],
)
AGY_IDE_APP = (
    _LOCAL_APPDATA / "Programs" / "Antigravity" / "Antigravity.exe"
    if sys.platform == "win32"
    else pathlib.Path("/Applications/Antigravity.app")
)
DSH_PATHS = _cli_candidates(
    "dsh",
    [
        pathlib.Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"),
        _LOCAL_APPDATA / "Programs" / "DeepSeek Harness" / "resources" / "runtime" / "cli" / "bin" / "dsh.exe",
    ],
)
GEMINI_PATHS = _cli_candidates("gemini")
CLAUDE_PATHS = _cli_candidates("claude")
CLAUDE_DESKTOP_APP = (
    _LOCAL_APPDATA / "AnthropicClaude" / "claude.exe"
    if sys.platform == "win32"
    else pathlib.Path("/Applications/Claude.app")
)
HERMES_PATHS = _cli_candidates("hermes")
OPENCLAW_PATHS = _cli_candidates("openclaw", [_HOME / ".openclaw" / "bin" / "openclaw"])
GROK_PATHS = _cli_candidates("grok", [_HOME / ".grok" / "bin" / "grok"])
OPENCODE_PATHS = _cli_candidates("opencode", [_HOME / ".opencode" / "bin" / "opencode"])
QWEN_PATHS = _cli_candidates("qwen")
KIMI_PATHS = _cli_candidates("kimi")
LMS_PATHS = _cli_candidates(
    "lms",
    [
        _HOME / ".lmstudio" / "bin" / ("lms.exe" if sys.platform == "win32" else "lms"),
        _HOME / ".cache" / "lm-studio" / "bin" / ("lms.exe" if sys.platform == "win32" else "lms"),
    ],
)
OLLAMA_PATHS = _cli_candidates(
    "ollama",
    [
        _LOCAL_APPDATA / "Programs" / "Ollama" / "ollama.exe",
    ],
)

# Tencent WorkBuddy (Desktop App + Companion CLI `codebuddy`)
WORKBUDDY_APP_PATHS = [
    pathlib.Path("/Applications/WorkBuddy.app"),
    _HOME / "Applications/WorkBuddy.app",
    _LOCAL_APPDATA / "Programs" / "WorkBuddy" / "WorkBuddy.exe",
    _PROGRAM_FILES / "WorkBuddy" / "WorkBuddy.exe",
]
WORKBUDDY_CLI_PATHS = _cli_candidates(
    "codebuddy",
    [
        pathlib.Path("/Applications/WorkBuddy.app/Contents/Resources/cli/bin/codebuddy"),
        pathlib.Path("/Applications/WorkBuddy.app/Contents/Resources/bin/codebuddy"),
        pathlib.Path("/Applications/WorkBuddy.app/Contents/MacOS/codebuddy"),
        _HOME / ".workbuddy" / "bin" / "codebuddy",
        _HOME / ".codebuddy" / "bin" / "codebuddy",
    ],
)

# ByteDance Doubao Work / Doubao Desktop + Official `@bytedance/doubao-cli`
DOUBAO_APP_PATHS = [
    pathlib.Path("/Applications/Doubao Work.app"),
    pathlib.Path("/Applications/豆包工作.app"),
    pathlib.Path("/Applications/Doubao.app"),
    pathlib.Path("/Applications/豆包.app"),
    _HOME / "Applications/Doubao Work.app",
    _HOME / "Applications/豆包工作.app",
    _HOME / "Applications/Doubao.app",
    _HOME / "Applications/豆包.app",
    _LOCAL_APPDATA / "Programs" / "Doubao" / "Doubao.exe",
    _LOCAL_APPDATA / "Doubao" / "Doubao.exe",
    _PROGRAM_FILES / "Doubao" / "Doubao.exe",
]
DOUBAO_CLI_PATHS = _cli_candidates("doubao")

# Local Chromium-based browsers for standalone persistent web-tool login profiles
CHROME_APP_BINARIES = [
    pathlib.Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    pathlib.Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    pathlib.Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    pathlib.Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
    # Linux standard paths
    pathlib.Path("/usr/bin/google-chrome"),
    pathlib.Path("/usr/bin/google-chrome-stable"),
    pathlib.Path("/usr/bin/chromium"),
    pathlib.Path("/usr/bin/chromium-browser"),
    pathlib.Path("/usr/bin/microsoft-edge"),
    pathlib.Path("/usr/bin/brave-browser"),
    # Windows standard paths
    _PROGRAM_FILES / "Google" / "Chrome" / "Application" / "chrome.exe",
    _PROGRAM_FILES_X86 / "Google" / "Chrome" / "Application" / "chrome.exe",
    _LOCAL_APPDATA / "Google" / "Chrome" / "Application" / "chrome.exe",
    _PROGRAM_FILES / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    _PROGRAM_FILES_X86 / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    _PROGRAM_FILES / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
]

DESKTOP_CHATBOX_DEFAULTS: dict[str, dict[str, Any]] = {
    "doubao-work": {
        "cdp_port": 9225,
        "url_keywords": ["doubao", "volces", "chat", "index.html"],
        "models": ["doubao-desktop-chat", "doubao-deep-thinking"],
    },
    "workbuddy": {
        "cdp_port": 9226,
        "url_keywords": ["workbuddy", "codebuddy", "index.html", "workbench"],
        "models": ["hunyuan-turbos", "deepseek-v3", "claude-sonnet-4"],
    },
}

WEB_TOOL_PRESETS: list[dict[str, Any]] = [
    {
        "id": "google-flow",
        "name": "Google Flow",
        "icon_text": "Fl",
        "icon_bg": "#dcfce7",
        "icon_fg": "#14532d",
        "target_url": "https://labs.google/fx/tools/flow",
        "default_browser_host": "antigravity_browser",
        "cdp_port": 9231,
        "models": ["flow-veo-video", "flow-imagen-scene"],
        "default_model": "flow-veo-video",
        "output_subdir": "flow",
        "description_cn": "Google 网页版视频与画面创作工具，支持复用 Antigravity 内置浏览器或本机独立浏览器登录并自动取回生成视频与图片",
    },
]

COMPATIBLE_API_PRESETS: list[dict[str, Any]] = [
    {
        "preset_id": "openai",
        "name": "OpenAI API",
        "base_url": "https://api.openai.com/v1",
        "api_format": "openai",
        "needs_key": True,
        "fallback_models": ["gpt-4.1", "gpt-4o", "o3-mini"],
    },
    {
        "preset_id": "anthropic",
        "name": "Anthropic Claude API",
        "base_url": "https://api.anthropic.com/v1",
        "api_format": "anthropic",
        "needs_key": True,
        "fallback_models": ["claude-sonnet-4-6", "claude-opus-4-6", "claude-sonnet-4-20250514", "claude-3-5-haiku-20241022"],
    },
    {
        "preset_id": "deepseek_api",
        "name": "DeepSeek API",
        "base_url": "https://api.deepseek.com/v1",
        "api_format": "openai",
        "needs_key": True,
        "fallback_models": ["deepseek-chat", "deepseek-reasoner"],
    },
    {
        "preset_id": "volcengine",
        "name": "豆包 / 火山方舟接口",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "api_format": "openai",
        "needs_key": True,
        "fallback_models": ["doubao-seed-1-6-250615", "doubao-1-5-pro-32k-250115", "deepseek-r1-250528"],
    },
    {
        "preset_id": "hunyuan",
        "name": "腾讯混元接口",
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
        "api_format": "openai",
        "needs_key": True,
        "fallback_models": ["hunyuan-turbos-latest", "hunyuan-t1-latest"],
    },
    {
        "preset_id": "xai",
        "name": "xAI Grok API",
        "base_url": "https://api.x.ai/v1",
        "api_format": "openai",
        "needs_key": True,
        "fallback_models": ["grok-4", "grok-4-fast", "grok-3-mini"],
    },
    {
        "preset_id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "api_format": "openai",
        "needs_key": True,
        "fallback_models": ["anthropic/claude-sonnet-4", "x-ai/grok-4", "deepseek/deepseek-r1"],
    },
    {
        "preset_id": "lmstudio",
        "name": "LM Studio (本地服务)",
        "base_url": "http://127.0.0.1:1234/v1",
        "api_format": "openai",
        "needs_key": False,
        "fallback_models": [],
    },
    {
        "preset_id": "ollama",
        "name": "Ollama (本地服务)",
        "base_url": "http://127.0.0.1:11434/v1",
        "api_format": "openai",
        "needs_key": False,
        "fallback_models": [],
    },
]


def _find_exec(candidates: list[pathlib.Path], which_name: str) -> str:
    for p in candidates:
        if p.is_file() and (sys.platform == "win32" or os.access(p, os.X_OK)):
            return str(p)
    if which_name:
        found = shutil.which(which_name)
        if found:
            return found
    return ""


def find_existing_app_bundle(candidates: list[pathlib.Path]) -> pathlib.Path | None:
    for app_p in candidates:
        if app_p.exists() and (app_p.is_dir() or app_p.is_file()):
            return app_p
    return None


def resolve_macos_app_executable(app_bundle: str | pathlib.Path) -> str:
    """Resolve the main executable from a macOS `.app` bundle, Windows `.exe`, or direct binary path."""
    bundle = pathlib.Path(app_bundle).expanduser()
    if bundle.is_file() and (sys.platform == "win32" or os.access(bundle, os.X_OK)):
        return str(bundle)
    info_plist = bundle / "Contents" / "Info.plist"
    macos_dir = bundle / "Contents" / "MacOS"
    if info_plist.exists():
        try:
            with info_plist.open("rb") as fp:
                plist_data = plistlib.load(fp)
            exe_name = str(plist_data.get("CFBundleExecutable") or "").strip()
            if exe_name:
                cand = macos_dir / exe_name
                if cand.exists() and os.access(cand, os.X_OK):
                    return str(cand)
        except Exception:
            pass
    if macos_dir.exists() and macos_dir.is_dir():
        for child in sorted(macos_dir.iterdir()):
            if child.is_file() and os.access(child, os.X_OK):
                return str(child)
    return ""


def find_local_chrome_binary() -> str:
    for cand in CHROME_APP_BINARIES:
        if cand.is_file() and (sys.platform == "win32" or os.access(cand, os.X_OK)):
            return str(cand)
    for which_nm in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge", "chrome", "brave-browser"):
        found = shutil.which(which_nm)
        if found:
            return found
    return ""


def probe_openai_compatible_models(
    base_url: str,
    api_key: str = "",
    timeout: float = 3.5,
    api_format: str = "auto",
) -> list[str]:
    """Query `GET {base_url}/models` to auto-discover models (OpenAI-compatible or Anthropic Claude)."""
    from .api_runner import probe_api_models

    return probe_api_models(base_url, api_key=api_key, api_format=api_format, timeout=timeout)
