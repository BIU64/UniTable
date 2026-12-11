"""Layer-1 Hard Security & Capability Policy Guards (`R09-v2.3` & `S09-v0.3`)."""

from __future__ import annotations

import copy
import os
import pathlib
import re
import shlex
from typing import Any

PERMISSIVE_OPEN_LICENSES = {
    "MIT",
    "APACHE-2.0",
    "APACHE 2.0",
    "BSD-2-CLAUSE",
    "BSD-3-CLAUSE",
    "BSD",
    "CC0-1.0",
    "CC0",
    "ISC",
    "UNLICENSE",
}

CAPABILITY_LABELS_CN = {
    "text_only": "纯文本分析（支持接收平台打包文本）",
    "fs_search_read": "需自行检索读取本地目录",
    "fs_write": "需修改本地文件",
    "shell_exec": "需运行终端命令",
}

CONNECTION_KIND_LABELS_CN = {
    "native_app": "受平台权限管控的本机软件",
    "desktop_chatbox": "连接桌面软件聊天框（文件读写由原软件控制）",
    "web_browser": "浏览器调用网页工具（自动取回生成文件）",
    "api_only": "纯推理模型接口（无本机工具）",
    "unrestricted_cli": "自定义命令行（不受平台权限限制）",
}

CONNECTION_KIND_LABELS_EN = {
    "native_app": "native_app (platform-controlled permissions)",
    "desktop_chatbox": "desktop_chatbox (permissions controlled by desktop app)",
    "web_browser": "web_browser (authenticated browser tool with file retrieval)",
    "api_only": "api_only (text-only API, no local tools)",
    "unrestricted_cli": "unrestricted_cli (outside platform permission checks; no protected read-only)",
}


NATIVE_RUNNER_KINDS = ("codex_app_server", "acp", "claude_code")
MANAGED_RUNNER_KINDS = ("codex_app_server", "acp", "claude_code", "desktop_cdp", "pty_cli", "web_browser")


def classify_software_connection_kind(sw: dict[str, Any] | None) -> str:
    """Classify a connected software into `native_app`, `desktop_chatbox`, `web_browser`, `api_only`, or `unrestricted_cli`."""
    if not sw:
        return "api_only"
    kind = str(sw.get("kind") or "").strip().lower()
    if kind in NATIVE_RUNNER_KINDS:
        return "native_app"
    if kind in ("desktop_cdp", "pty_cli"):
        return "desktop_chatbox"
    if kind == "web_browser":
        return "web_browser"
    if kind == "openai_api":
        return "api_only"
    return "unrestricted_cli"


def get_software_capabilities(sw: dict[str, Any] | None) -> set[str]:
    ck = classify_software_connection_kind(sw)
    if ck == "native_app":
        return {"text_only", "fs_search_read", "fs_write", "shell_exec"}
    if ck == "web_browser":
        return {"text_only", "fs_write"}
    if ck == "api_only":
        return {"text_only"}
    # Desktop chatbox / PTY CLI / Custom CLI execute inside their own app context
    return {"text_only", "fs_search_read", "fs_write", "shell_exec"}


def can_join_isolated_readonly(sw: dict[str, Any] | None) -> tuple[bool, str]:
    """Check if a software can participate as a protected read-only / blind-comparison member."""
    ck = classify_software_connection_kind(sw)
    if ck in ("unrestricted_cli", "desktop_chatbox"):
        sw_nm = sw.get("name", "该软件") if sw else "该工具"
        return (
            False,
            f"「{sw_nm}」的文件读写由原软件自身控制，平台无法在底层拦截其本地工具，不能作为受保护的「只能看」隔离对比成员。",
        )
    return True, ""


def validate_checklist_compatibility(
    sw: dict[str, Any] | None, required_capabilities: list[str] | None
) -> tuple[bool, str]:
    """Ensure checklists requiring local directory search, file write, or shell exec are not attached to `api_only`."""
    req = {str(x).strip() for x in (required_capabilities or ["text_only"]) if str(x).strip()}
    avail = get_software_capabilities(sw)
    missing = req - avail
    if not missing:
        return True, ""
    missing_cn = "、".join(CAPABILITY_LABELS_CN.get(k, k) for k in sorted(missing))
    sw_name = (sw or {}).get("name") or "当前纯推理接口"
    return (
        False,
        f"「{sw_name}」属于无本机工具的纯推理接口，不支持该清单所需的「{missing_cn}」能力；请改配给本机成熟软件成员，或选用纯文本分析类清单。",
    )


def redact_software_for_client(sw: dict[str, Any]) -> dict[str, Any]:
    """Strip plaintext `api_key` from software dicts before returning to browser/API responses."""
    out = copy.deepcopy(sw)
    extra = dict(out.get("extra") or {})
    raw_key = str(extra.pop("api_key", "") or "").strip()
    extra["has_api_key"] = bool(raw_key)
    if raw_key:
        tail = raw_key[-4:] if len(raw_key) >= 6 else "****"
        prefix = raw_key[:3] if len(raw_key) >= 6 else "key"
        extra["api_key_masked"] = f"{prefix}••••{tail}"
    else:
        extra["api_key_masked"] = ""
    out["extra"] = extra
    conn_kind = classify_software_connection_kind(out)
    out["connection_kind"] = conn_kind
    out["connection_kind_label"] = CONNECTION_KIND_LABELS_CN.get(conn_kind, conn_kind)
    out["supports_protected_readonly"] = conn_kind not in ("unrestricted_cli", "desktop_chatbox")
    return out


def _resolve_target(target_path: str | pathlib.Path, base_cwd: str | pathlib.Path) -> pathlib.Path | None:
    raw = str(target_path or "").strip()
    if not raw:
        return None
    base = pathlib.Path(base_cwd).expanduser().resolve()
    p = pathlib.Path(raw).expanduser()
    if not p.is_absolute():
        p = base / p
    try:
        return p.resolve()
    except Exception:
        return None


def is_within_allowed_roots(
    target_path: str | pathlib.Path,
    workspace_root: str | pathlib.Path,
    *,
    extra_roots: list[str | pathlib.Path] | None = None,
    denied_subpaths: list[str | pathlib.Path] | None = None,
) -> tuple[bool, str]:
    """
    Canonical path boundary check (`Path.resolve().is_relative_to`).
    - Prevents sibling-directory prefix bypass (`/work/proj-evil` vs `/work/proj`) and symlink escapes;
    - Blocks reading other members' unsubmitted `.unitable/blind_drafts/<round_id>/<other_member>/` paths!
    """
    if not workspace_root:
        return False, "未配置有效的工作目录路径。"
    ws_root = pathlib.Path(workspace_root).expanduser().resolve()
    resolved = _resolve_target(target_path, ws_root)
    if resolved is None:
        return False, "目标文件路径无效或无法解析。"

    # Check explicit denied subpaths first (e.g. other members' active blind-comparison drafts)
    for d_raw in denied_subpaths or []:
        if not d_raw:
            continue
        try:
            d_path = _resolve_target(d_raw, ws_root)
            if d_path and resolved.is_relative_to(d_path):
                return False, "多方独立对比尚未收齐方案，平台已屏蔽读取其他成员未完成的草稿目录。"
        except Exception:
            continue

    allowed_roots = [ws_root]
    for r_raw in extra_roots or []:
        if r_raw:
            try:
                allowed_roots.append(pathlib.Path(r_raw).expanduser().resolve())
            except Exception:
                continue

    if any(resolved.is_relative_to(ar) for ar in allowed_roots):
        return True, ""
    return False, f"目标路径超出当前项目允许范围（已拦截跨目录访问：{resolved.name}）。"


_SHELL_CHAIN_METACHARS_RE = re.compile(r"[;&|`><\n\r]|\$\(")


def _split_shell_tokens(cmd: str) -> list[str]:
    """Cross-platform shell tokenization that preserves Windows backslashes."""
    if os.name == "nt":
        raw_toks = shlex.split(cmd, posix=False)
        return [
            t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in ("'", '"') else t
            for t in raw_toks
        ]
    return shlex.split(cmd, posix=True)


def _strip_benign_cd_and_stderr(raw: str, ws_root: pathlib.Path) -> str | None:
    """Safely strip an optional leading `cd <ws_root> && ` and/or trailing `2>&1` from a `unitable-tool` call.
    Returns the inner command string, or None if anything outside that exact safe pattern appears.
    """
    s = (raw or "").strip()
    if not s:
        return None
    # Allow a single trailing `2>&1` (stdout/stderr merge only, never file redirection)
    if re.search(r"(?:^|\s)2>&1\s*$", s):
        s = re.sub(r"(?:^|\s)2>&1\s*$", "", s).strip()
    # Allow a single leading `cd <ws_root> && <cmd>` ONLY when target resolves strictly to `ws_root`
    if "&&" in s:
        parts = s.split("&&")
        if len(parts) != 2:
            return None
        cd_part = parts[0].strip()
        rest_part = parts[1].strip()
        if not cd_part or not rest_part or _SHELL_CHAIN_METACHARS_RE.search(cd_part):
            return None
        try:
            cd_toks = _split_shell_tokens(cd_part)
        except Exception:
            return None
        if len(cd_toks) != 2 or cd_toks[0] != "cd":
            return None
        cd_target = _resolve_target(cd_toks[1], ws_root)
        if cd_target != ws_root:
            return None
        s = rest_part
    if not s or _SHELL_CHAIN_METACHARS_RE.search(s):
        return None
    return s


def is_safe_unitable_tool_invocation(cmd_text: str, workspace_root: str | pathlib.Path) -> bool:
    """
    Return True ONLY if `cmd_text` is a clean, unchained invocation of `.unitable/toolkit/bin/unitable-tool`
    inside `workspace_root`, allowing `read`-only members to invoke platform tools safely.
    """
    ws_root = pathlib.Path(workspace_root).expanduser().resolve()
    clean_cmd = _strip_benign_cd_and_stderr(cmd_text, ws_root)
    if not clean_cmd:
        return False
    try:
        tokens = _split_shell_tokens(clean_cmd)
    except Exception:
        return False
    if not tokens:
        return False

    # Allow optional leading `python3` / `python` / Windows `py`
    idx = 0
    first_base = pathlib.Path(tokens[0]).name.lower()
    if (
        first_base in ("python", "python3", "python.exe", "python3.exe", "py", "py.exe")
        or re.match(r"^python3\.\d+(?:\.exe)?$", first_base)
    ):
        idx = 1
    if idx >= len(tokens):
        return False

    script_tok = tokens[idx]
    bin_dir = (ws_root / ".unitable" / "toolkit" / "bin").resolve()
    expected_tool = (bin_dir / "unitable-tool").resolve()
    resolved_script = _resolve_target(script_tok, ws_root)
    is_valid_bin = resolved_script == expected_tool or (
        resolved_script is not None
        and resolved_script.parent == bin_dir
        and resolved_script.name.startswith("unitable-tool-")
        and re.match(r"^unitable-tool-[a-zA-Z0-9_-]{1,48}$", resolved_script.name) is not None
    )
    if not is_valid_bin:
        return False

    # Subcommand must be one of the known safe platform subcommands
    allowed_subs = {
        "list",
        "--help",
        "-h",
        "spec",
        "read-messages",
        "search-history",
        "groups-overview",
        "group-detail",
        "group-messages",
        "search-groups",
        "group-files",
        "read-group-file",
        "ext-inbox",
        "extract-doc",
        "calc",
        "calc-col",
        "snapshot-list",
        "search-memory",
        "models",
        "assets",
        "read-asset",
        "validate",
        "emit",
    }
    sub_cmd = tokens[idx + 1] if idx + 1 < len(tokens) else ""
    if sub_cmd and sub_cmd not in allowed_subs:
        return False

    # Guard path-bearing subcommands against traversal, absolute paths, or blind-draft escapes
    sub_args = tokens[idx + 2 :] if idx + 2 < len(tokens) else []
    for a in sub_args:
        a_norm = a.replace("\\", "/").lower()
        if "blind_drafts" in a_norm:
            return False
    if sub_cmd in ("spec", "read-asset") and sub_args:
        first_arg = sub_args[0].strip()
        if (
            not first_arg
            or ".." in first_arg
            or "/" in first_arg
            or "\\" in first_arg
            or first_arg.startswith("~")
            or ":" in first_arg
        ):
            return False
    if sub_cmd in ("extract-doc", "calc-col") and sub_args:
        path_arg = sub_args[0].strip()
        ok_p, _ = is_within_allowed_roots(path_arg, ws_root)
        if not ok_p:
            return False
    if sub_cmd in ("group-files", "read-group-file") and len(sub_args) >= 2:
        rel_arg = sub_args[1].strip().replace("\\", "/")
        if ".." in rel_arg.split("/") or rel_arg.startswith("/") or rel_arg.startswith("~") or ".unitable" in rel_arg.lower():
            return False
    return True


def classify_acp_permission_request(
    tc: dict[str, Any],
    raw_in: dict[str, Any],
    title_str: str,
    workspace_root: str,
    *,
    extra_read_roots: list[str] | None = None,
    denied_subpaths: list[str] | None = None,
) -> dict[str, Any]:
    """
    Deterministic, fail-closed classifier for ACP `session/request_permission`.
    Returns `{category, cmd_detail, target_path, path_ok, path_reason}` where `category` is one of:
    - `unitable_tool_safe`: safe `.unitable/toolkit/bin/unitable-tool` call (allowed even in `read` mode!)
    - `read_only`: local read/search/list inside allowed roots
    - `file_edit`: file write/edit/create/delete/move
    - `exec_cmd`: shell/command execution
    - `unknown`: unrecognized tool operation (fail-closed: reject for `read`, ask approval or reject otherwise)
    """
    tc_kind = str(tc.get("kind") or "").strip().lower()
    combined_low = f"{tc_kind} {(title_str or '').lower()}"
    cmd_val = str(
        raw_in.get("command")
        or raw_in.get("cmd")
        or raw_in.get("CommandLine")
        or raw_in.get("commandLine")
        or raw_in.get("command_line")
        or raw_in.get("shell_command")
        or raw_in.get("script")
        or ""
    ).strip()
    if not cmd_val and isinstance(raw_in.get("args"), list) and raw_in["args"]:
        try:
            cmd_val = shlex.join(str(x) for x in raw_in["args"])
        except Exception:
            cmd_val = " ".join(str(x) for x in raw_in["args"])
    target_path = str(
        raw_in.get("file_path")
        or raw_in.get("path")
        or raw_in.get("Path")
        or raw_in.get("filename")
        or raw_in.get("file")
        or raw_in.get("target")
        or raw_in.get("target_path")
        or raw_in.get("destination")
        or raw_in.get("new_path")
        or raw_in.get("old_path")
        or raw_in.get("directory")
        or raw_in.get("dir")
        or raw_in.get("cwd")
        or raw_in.get("root")
        or ""
    ).strip()
    if not target_path:
        locs = tc.get("locations") or []
        if isinstance(locs, list) and locs and isinstance(locs[0], dict):
            target_path = str(locs[0].get("path") or "").strip()

    cmd_detail = cmd_val or target_path or title_str

    if cmd_val and is_safe_unitable_tool_invocation(cmd_val, workspace_root):
        return {
            "category": "unitable_tool_safe",
            "cmd_detail": cmd_detail,
            "target_path": target_path,
            "path_ok": True,
            "path_reason": "",
        }
    if not cmd_val and title_str and is_safe_unitable_tool_invocation(title_str, workspace_root):
        return {
            "category": "unitable_tool_safe",
            "cmd_detail": title_str,
            "target_path": target_path,
            "path_ok": True,
            "path_reason": "",
        }

    is_exec_cmd = (
        bool(cmd_val)
        or tc_kind == "execute"
        or any(k in combined_low for k in ("bash", "exec", "shell", "command", "terminal", "运行命令"))
    )
    if is_exec_cmd:
        return {
            "category": "exec_cmd",
            "cmd_detail": cmd_detail,
            "target_path": target_path,
            "path_ok": True,
            "path_reason": "",
        }

    has_write_word = tc_kind in ("edit", "write", "delete", "move") or any(
        k in combined_low for k in ("edit", "write", "create", "patch", "replace", "delete", "写入", "修改", "编辑", "新建", "删除")
    ) or (bool(target_path) and any(k in raw_in for k in ("content", "new_str", "new_string", "edits", "patch", "Replacement")))

    if has_write_word:
        p_ok, p_reason = (True, "")
        if target_path:
            p_ok, p_reason = is_within_allowed_roots(target_path, workspace_root, denied_subpaths=denied_subpaths)
        return {
            "category": "file_edit",
            "cmd_detail": cmd_detail,
            "target_path": target_path,
            "path_ok": p_ok,
            "path_reason": p_reason,
        }

    is_pure_think = tc_kind == "think"
    is_read_op = is_pure_think or tc_kind in ("read", "search") or any(
        k in combined_low for k in ("read_file", "read file", "search", "grep", "glob", "list_dir", "读取文件", "查看文件", "检索")
    )
    if is_read_op:
        p_ok, p_reason = (True, "")
        if target_path:
            p_ok, p_reason = is_within_allowed_roots(
                target_path,
                workspace_root,
                extra_roots=extra_read_roots,
                denied_subpaths=denied_subpaths,
            )
        return {
            "category": "read_only",
            "cmd_detail": cmd_detail,
            "target_path": target_path,
            "path_ok": p_ok,
            "path_reason": p_reason,
        }

    return {
        "category": "unknown",
        "cmd_detail": cmd_detail,
        "target_path": target_path,
        "path_ok": False,
        "path_reason": "未识别的外部操作类型，默认拦截保护。",
    }
