"""Platform-Level Continuous Follow-up & Heartbeat Check Engine (`R09-v2.3` Topic E & `S09-v0.3`)."""

from __future__ import annotations

import os
import pathlib
import re
import shlex
import socket
import subprocess
import time
from typing import Any

MIN_FOLLOWUP_INTERVAL_SEC = 30
MAX_FOLLOWUP_ATTEMPTS_CAP = 48

_UNSAFE_PROBE_METACHARS_RE = re.compile(r"[;&|`><\n\r]|\$\(")

# Strict allowlist of read-only binaries allowed for `readonly_cmd` followup probes (no shell=True!)
_SAFE_PROBE_BINARIES = {
    "ls",
    "dir",
    "pwd",
    "echo",
    "wc",
    "head",
    "tail",
    "cat",
    "stat",
    "test",
    "ps",
    "pgrep",
    "lsof",
    "ss",
    "netstat",
    "df",
    "uptime",
    "date",
    "uname",
    "whoami",
    "hostname",
    "git",
}

_SAFE_GIT_SUBCOMMANDS = {
    "status",
    "rev-parse",
    "log",
    "branch",
    "diff",
    "show",
    "describe",
    "ls-files",
}


def _parse_safe_readonly_probe_argv(cmd_s: str, workspace_root: str = "") -> tuple[bool, list[str], str]:
    """Validate and split a `readonly_cmd` probe into a safe argv list (never executed via shell=True)."""
    raw = (cmd_s or "").strip()
    if not raw or _UNSAFE_PROBE_METACHARS_RE.search(raw):
        return False, [], "跟进回查命令仅限单条只读状态查询，禁止包含管道、重定向、换行或命令拼接。"
    try:
        argv = shlex.split(raw, posix=(os.name != "nt"))
    except ValueError as exc:
        return False, [], f"跟进回查命令参数格式无效：{exc}"
    if not argv:
        return False, [], "跟进回查命令不能为空。"

    bin_name = pathlib.Path(argv[0]).name.lower()
    if bin_name.endswith(".exe"):
        bin_name = bin_name[:-4]
    if bin_name not in _SAFE_PROBE_BINARIES:
        return (
            False,
            [],
            f"出于安全限制，跟进回查命令行探针不支持「{argv[0]}」，仅允许白名单内的只读状态检查命令（如 git status/log、ls、ps、pgrep、lsof、wc 等）。",
        )

    if bin_name == "git":
        sub = next((tok for tok in argv[1:] if not tok.startswith("-")), "")
        if sub.lower() not in _SAFE_GIT_SUBCOMMANDS:
            return False, [], "git 探针仅允许只读子命令（status / rev-parse / log / branch / diff / show / describe / ls-files）。"

    # Reject path traversal or absolute paths outside workspace for file-reading commands
    ws_resolved = pathlib.Path(workspace_root).expanduser().resolve() if workspace_root else None
    for tok in argv[1:]:
        if tok == "--" or tok.startswith("-"):
            continue
        if ".." in tok or tok.startswith("~"):
            return False, [], "跟进回查命令参数禁止包含跨目录路径（.. 或 ~）。"
        if bin_name in ("cat", "head", "tail", "wc", "stat", "ls", "dir", "test"):
            p = pathlib.Path(tok)
            if p.is_absolute():
                if ws_resolved is None:
                    return False, [], "跟进回查文件命令禁止使用工作区外的绝对路径。"
                try:
                    if not p.resolve().is_relative_to(ws_resolved):
                        return False, [], "跟进回查文件命令路径超出当前工作区范围。"
                except Exception:
                    return False, [], "跟进回查文件命令路径无效。"
    return True, argv, ""


def validate_followup_spec(
    raw: dict[str, Any],
    *,
    member_perm: str = "read",
) -> tuple[bool, str, dict[str, Any]]:
    """
    Validate and normalize a `schedule_followup` request (Layer-1 hard guard):
    - Enforces `interval_sec >= 30` and `1 <= max_attempts <= 48`;
    - Requires non-empty `title` / `expected_action`;
    - Ensures `read`-only members cannot register write/destructive shell probes!
    """
    try:
        interval_sec = int(raw.get("intervalSec") or raw.get("interval_sec") or 0)
    except Exception:
        interval_sec = 0
    if interval_sec < MIN_FOLLOWUP_INTERVAL_SEC:
        return (
            False,
            f"持续跟进回查间隔不能少于 {MIN_FOLLOWUP_INTERVAL_SEC} 秒（当前填为 {interval_sec} 秒），请调大间隔后重试。",
            {},
        )

    try:
        max_attempts = int(raw.get("maxAttempts") or raw.get("max_attempts") or 0)
    except Exception:
        max_attempts = 0
    if max_attempts < 1 or max_attempts > MAX_FOLLOWUP_ATTEMPTS_CAP:
        return (
            False,
            f"持续跟进回查必须填明合理的最大次数上限（1～{MAX_FOLLOWUP_ATTEMPTS_CAP} 次），防止无限循环消耗额度。",
            {},
        )

    title = str(raw.get("title") or raw.get("target") or "").strip()
    expected_action = str(raw.get("expectedAction") or raw.get("expected_action") or "").strip()
    if not title or not expected_action:
        return (
            False,
            "登记持续跟进回查必须写明「检查目标（title）」与「到期后的预期处理方式（expectedAction）」。",
            {},
        )

    probe = raw.get("probe") or raw.get("probe_spec") or {}
    if not isinstance(probe, dict):
        probe = {}
    probe_kind = str(probe.get("kind") or "none").strip().lower()
    if probe_kind not in ("none", "file_exists", "tcp_port", "readonly_cmd"):
        probe_kind = "none"

    if probe_kind == "readonly_cmd":
        cmd_s = str(probe.get("cmd") or "").strip()
        if member_perm != "exec":
            return (
                False,
                "只有拥有「能执行命令（exec）」权限的成员才能登记命令行探针；当前成员请改用文件检查（file_exists）、端口检查（tcp_port）或纯定时唤醒。",
                {},
            )
        ok_cmd, _, err_cmd = _parse_safe_readonly_probe_argv(cmd_s)
        if not ok_cmd:
            return False, err_cmd, {}

    normalized = {
        "title": title[:120],
        "interval_sec": interval_sec,
        "max_attempts": max_attempts,
        "expected_action": expected_action[:400],
        "step_index": int(raw.get("stepIndex", raw.get("step_index", -1))),
        "probe_spec": {
            "kind": probe_kind,
            "path": str(probe.get("path") or "").strip(),
            "host": str(probe.get("host") or "127.0.0.1").strip() or "127.0.0.1",
            "port": int(probe.get("port") or 0) if str(probe.get("port") or "").isdigit() else 0,
            "cmd": str(probe.get("cmd") or "").strip(),
            "wake_on": str(probe.get("wake_on") or "change_or_ready").strip(),
        },
    }
    return True, "", normalized


def run_followup_probe(probe_spec: dict[str, Any] | None, workspace_root: str) -> dict[str, Any]:
    """
    Execute a zero-LLM-token local check before deciding whether to wake the model:
    Returns `{kind, ok, summary, should_wake, early_ready}`.
    """
    spec = probe_spec or {}
    kind = str(spec.get("kind") or "none").lower()

    if kind == "file_exists":
        rel = str(spec.get("path") or "").strip()
        if not rel or not workspace_root:
            return {"kind": kind, "ok": False, "summary": "未指定待检查文件路径", "should_wake": True, "early_ready": False}
        ws = pathlib.Path(workspace_root).expanduser().resolve()
        target = (ws / rel).resolve()
        if not target.is_relative_to(ws):
            return {"kind": kind, "ok": False, "summary": "路径超出工作区范围", "should_wake": True, "early_ready": False}
        exists = target.exists() and target.stat().st_size > 0
        wake_on = str(spec.get("wake_on") or "ready")
        if exists:
            return {
                "kind": kind,
                "ok": True,
                "summary": f"目标文件 `{rel}` 已生成（{target.stat().st_size} 字节）",
                "should_wake": True,
                "early_ready": True,
            }
        return {
            "kind": kind,
            "ok": False,
            "summary": f"目标文件 `{rel}` 尚未生成",
            "should_wake": wake_on == "always",
            "early_ready": False,
        }

    if kind == "tcp_port":
        host = str(spec.get("host") or "127.0.0.1")
        port = int(spec.get("port") or 0)
        if port <= 0 or port > 65535:
            return {"kind": kind, "ok": False, "summary": "端口号无效", "should_wake": True, "early_ready": False}
        is_open = False
        try:
            with socket.create_connection((host, port), timeout=1.5):
                is_open = True
        except Exception:
            is_open = False
        wake_on = str(spec.get("wake_on") or "down")
        if wake_on == "down":
            # Service monitoring: stay quiet when port is healthy, wake immediately if down!
            return {
                "kind": kind,
                "ok": is_open,
                "summary": f"端口 {host}:{port} {'正常在线' if is_open else '连接失败/已断开'}",
                "should_wake": not is_open,
                "early_ready": False,
            }
        return {
            "kind": kind,
            "ok": is_open,
            "summary": f"端口 {host}:{port} {'已就绪' if is_open else '尚未启动'}",
            "should_wake": is_open or wake_on == "always",
            "early_ready": is_open,
        }

    if kind == "readonly_cmd":
        cmd_s = str(spec.get("cmd") or "").strip()
        ok_cmd, argv, err_cmd = _parse_safe_readonly_probe_argv(cmd_s, workspace_root=workspace_root)
        if not ok_cmd:
            return {"kind": kind, "ok": False, "summary": err_cmd or "探针命令未通过安全检查", "should_wake": True, "early_ready": False}
        try:
            proc = subprocess.run(
                argv,
                shell=False,
                cwd=workspace_root or None,
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            out_snip = ((proc.stdout or "") + (proc.stderr or "")).strip()[:280]
            ok = proc.returncode == 0
            return {
                "kind": kind,
                "ok": ok,
                "summary": f"命令返回码 {proc.returncode}：{out_snip or '无输出'}",
                "should_wake": True,
                "early_ready": False,
            }
        except Exception as exc:
            return {"kind": kind, "ok": False, "summary": f"探针执行超时或出错：{exc}", "should_wake": True, "early_ready": False}

    # `none`: pure timer wakeup
    return {
        "kind": "none",
        "ok": True,
        "summary": f"到达预定回查时间（{time.strftime('%H:%M:%S')}）",
        "should_wake": True,
        "early_ready": False,
    }


def build_followup_wakeup_prompt(
    followup: dict[str, Any],
    probe_result: dict[str, Any],
    *,
    fallback_to_owner: bool = False,
) -> str:
    """Build the wakeup message carrying the original `expected_action` intent package so the agent never forgets (#13)."""
    fid = followup.get("id", "")
    att = int(followup.get("attempts_used") or 0) + 1
    max_a = int(followup.get("max_attempts") or 1)
    owner_note = (
        f"Note: Assigned member `{followup.get('member_name', '')}` is offline or unresponsive; this check was routed to you as Group Owner to inspect and decide.\n"
        if fallback_to_owner
        else ""
    )
    return (
        f"## [Scheduled Follow-Up Wakeup · ID `{fid}` · Attempt {att}/{max_a}]\n"
        f"{owner_note}"
        f"- Target: {followup.get('title', '')}\n"
        f"- Agreed Handling Rule: {followup.get('expected_action', '')}\n"
        f"- Local Probe Result: {probe_result.get('summary', '')}\n\n"
        "Verify current status and choose one closing action:\n"
        f"1. Still running normally with no error and attempts remain (`{att} < {max_a}`): write 1–2 concise lines in plain Chinese (do not spam logs) and emit `action: \"defer\"`.\n"
        "2. Target completed as expected: confirm concisely in plain Chinese and emit `action: \"complete\"`.\n"
        f"3. Error detected, service down, or this is the final attempt (`{att} >= {max_a}`) without completion: do not choose `defer` (deferring on the final attempt wrongly closes the task); explain the concrete root cause in plain Chinese and emit `action: \"alert_user\"`.\n\n"
        "Append one valid `unitable-action` block at the end (`summary` in plain daily Chinese):\n"
        "```unitable-action\n"
        f'{{"type":"resolve_followup","followupId":"{fid}","action":"complete","summary":"一句话写明核查结论或需用户处理的具体报错根因"}}\n'
        "```"
    )


def check_followup_closing_action(
    parsed_actions: list[dict[str, Any]],
    followup_id: str,
) -> dict[str, Any] | None:
    """Return the matching `resolve_followup` action dict if emitted, else None (triggers 1-shot enforcement!)."""
    for act in parsed_actions or []:
        if act.get("type") == "resolve_followup":
            fid = str(act.get("followupId") or act.get("followup_id") or "").strip()
            if not fid or fid == followup_id:
                choice = str(act.get("action") or "complete").strip().lower()
                if choice not in ("defer", "complete", "alert_user"):
                    choice = "alert_user"
                return {
                    "followup_id": followup_id,
                    "action": choice,
                    "summary": str(act.get("summary") or "已完成本次跟进回查").strip(),
                }
    return None
