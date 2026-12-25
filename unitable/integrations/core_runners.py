"""Core protocol runners (Codex app-server, ACP stdio, and Claude Code stream-json) (`S16-v0.2`)."""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from typing import Any, Callable

from ..policy import (
    classify_acp_permission_request,
    is_safe_unitable_tool_invocation,
    is_within_allowed_roots,
)
from .artifacts import collect_new_artifacts, snapshot_workspace_files
from .providers import sanitize_subprocess_env


def _popen_process_group_kwargs() -> dict[str, Any]:
    """Return cross-platform Popen kwargs to isolate a subprocess into its own process group."""
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def _terminate_process_tree(proc: subprocess.Popen[Any] | None, wait_timeout: float = 2.0) -> None:
    """Terminate a child process and its descendants cleanly across macOS, Linux, and Windows."""
    if proc is None:
        return
    if sys.platform == "win32" or not hasattr(os, "killpg"):
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=wait_timeout)
        except Exception:
            try:
                if sys.platform == "win32" and proc.poll() is None:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True,
                        timeout=4.0,
                    )
            except Exception:
                pass
            try:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=1.0)
            except Exception:
                pass
        return

    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=wait_timeout)
    except Exception:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


_RM_DANGER_RE = re.compile(
    r"\brm\b[^\n;|&]*(?:"
    r"-[a-zA-Z]*(?:[rR][a-zA-Z]*f|f[a-zA-Z]*[rR])[a-zA-Z]*"
    r"|(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)[^\n;|&]*(?:-[a-zA-Z]*f[a-zA-Z]*|--force|\s/\s*$|\s~|\s\*)"
    r"|(?:-[a-zA-Z]*f[a-zA-Z]*|--force)[^\n;|&]*(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)"
    r")",
    re.IGNORECASE,
)
_GIT_RESET_HARD_RE = re.compile(r"\bgit\b[^\n;|&]*\breset\b[^\n;|&]*--hard\b", re.IGNORECASE)
_GIT_PUSH_FORCE_RE = re.compile(r"\bgit\b[^\n;|&]*\bpush\b[^\n;|&]*(?:\s-f\b|--force(?:-with-lease)?\b)", re.IGNORECASE)
_WIN_DANGER_RE = re.compile(
    r"(?:\b(?:rmdir|rd)\b[^\n;|&]*(?:/s\b|/q\b)|\bdel\b[^\n;|&]*/[sqf]\b|\bformat\s+[a-z]:|\bremove-item\b[^\n;|&]*-recurse\b)",
    re.IGNORECASE,
)


def _is_dangerous_command(cmd_text: str, danger_patterns: list[str], cwd: str) -> bool:
    raw = cmd_text or ""
    norm = re.sub(r"\s+", " ", raw).strip()
    low = norm.lower()
    for pat in danger_patterns:
        pat_norm = re.sub(r"\s+", " ", (pat or "")).strip().lower()
        if pat_norm and pat_norm in low:
            return True
    if _RM_DANGER_RE.search(norm) or _GIT_RESET_HARD_RE.search(norm) or _GIT_PUSH_FORCE_RE.search(norm) or _WIN_DANGER_RE.search(norm):
        return True
    if re.search(r"\b(?:mkfs(?:\.[a-z0-9]+)?|shutdown|reboot)\b|\bdd\s+if=|\bchmod\s+(?:-r\s+)?777\b", low):
        return True
    if ".." in norm or " /etc/" in low or " /usr/" in low or " ~/" in low or "c:\\windows" in low or "c:/windows" in low or "c:\\program files" in low:
        return True
    return False


def _rel_or_basename(raw_path: str, norm_cwd: str) -> str:
    if not raw_path:
        return ""
    try:
        ws_root = pathlib.Path(norm_cwd).expanduser().resolve()
        p = pathlib.Path(raw_path).expanduser()
        if not p.is_absolute():
            p = ws_root / p
        p = p.resolve()
        if p.is_relative_to(ws_root):
            return p.relative_to(ws_root).as_posix()
        return p.name
    except Exception:
        return pathlib.Path(str(raw_path)).name


def _summarize_acp_tool_event(tc: dict[str, Any], norm_cwd: str) -> dict[str, str] | None:
    """Translate raw ACP `tool_call` / `tool_call_update` dict into plain-Chinese progress info."""
    kind = str(tc.get("kind") or "").lower()
    title = str(tc.get("title") or "").strip()
    raw_in = tc.get("rawInput") or {}
    if isinstance(raw_in, str):
        try:
            raw_in = json.loads(raw_in)
        except Exception:
            raw_in = {}
    if not isinstance(raw_in, dict):
        raw_in = {}

    locs = tc.get("locations") or []
    loc_path = ""
    if isinstance(locs, list) and locs and isinstance(locs[0], dict):
        loc_path = str(locs[0].get("path") or "")
    target_path = str(raw_in.get("file_path") or raw_in.get("path") or raw_in.get("Path") or loc_path or "")
    rel_p = _rel_or_basename(target_path, norm_cwd)
    fname = pathlib.Path(rel_p).name[:10] if rel_p else ""
    cmd_s = str(raw_in.get("command") or raw_in.get("cmd") or raw_in.get("CommandLine") or "").strip()

    low_all = f"{kind} {title.lower()}"
    if cmd_s or kind == "execute" or any(k in low_all for k in ("bash", "exec", "shell", "terminal", "command")):
        short_cmd = re.sub(r"\s+", " ", cmd_s or title)[:44]
        return {"kind": "exec", "label": f"运行命令：{short_cmd or '终端检查'}", "short": "运行命令…"}
    if kind in ("edit", "write", "delete", "move") or any(k in low_all for k in ("edit", "write", "create", "patch", "replace")):
        return {
            "kind": "write",
            "label": f"正在修改文件：{rel_p or title[:36] or '项目文件'}",
            "short": f"写 {fname}" if fname else "修改文件…",
        }
    if kind in ("read", "search") or any(k in low_all for k in ("read", "search", "grep", "glob", "list", "view")):
        if "search" in low_all or "grep" in low_all or "glob" in low_all:
            return {"kind": "read", "label": f"检索项目代码：{rel_p or title[:34] or '扫描目录'}", "short": "检索代码…"}
        return {
            "kind": "read",
            "label": f"读取文件：{rel_p or title[:36] or '上下文文件'}",
            "short": f"读 {fname}" if fname else "读取文件…",
        }
    if title:
        return {"kind": "tool", "label": f"执行操作：{title[:44]}", "short": title[:10]}
    return None


def _summarize_codex_item_event(method: str, params: dict[str, Any], norm_cwd: str) -> dict[str, str] | None:
    """Translate Codex App-Server `item/*` notifications into plain-Chinese progress info."""
    item = params.get("item") or {}
    if not isinstance(item, dict):
        return None
    itype = str(item.get("type") or "").lower()
    if "command" in itype:
        cmd_raw = item.get("command") or item.get("cmd") or ""
        cmd_s = " ".join(str(x) for x in cmd_raw) if isinstance(cmd_raw, list) else str(cmd_raw)
        cmd_s = re.sub(r"\s+", " ", cmd_s).strip()[:44]
        done = method.endswith("completed")
        return {
            "kind": "exec",
            "label": f"{'已完成命令' if done else '正在运行命令'}：{cmd_s or '检查命令'}",
            "short": "运行命令…",
        }
    if "filechange" in itype or "patch" in itype:
        changes = item.get("changes") or []
        paths = []
        if isinstance(changes, list):
            for ch in changes[:3]:
                if isinstance(ch, dict) and ch.get("path"):
                    paths.append(_rel_or_basename(str(ch["path"]), norm_cwd))
        joined = "、".join(p for p in paths if p) or "项目文件"
        fname = pathlib.Path(paths[0]).name[:9] if paths else "文件"
        return {"kind": "write", "label": f"修改文件：{joined}", "short": f"写 {fname}"}
    if "mcp" in itype or "tool" in itype:
        tname = str(item.get("tool") or item.get("name") or "工具")[:32]
        return {"kind": "tool", "label": f"调用工具：{tname}", "short": "调用工具…"}
    if "reason" in itype and method.endswith("started"):
        return {"kind": "think", "label": "正在分析任务与推演实现方案…", "short": "思考推演…"}
    return None


def _probe_runner_liveness(
    proc: subprocess.Popen[str] | None,
    sw_id: str,
    ext_session_id: str,
    recent_stderr: list[str] | None = None,
) -> dict[str, Any]:
    """
    Zero-quota, non-intrusive dual-layer liveness check (`D-44`, `S03-v1.0` Ch 6):
    Layer 1 (Universal OS): process alive, descendant child commands & CPU, active TCP sockets (`ESTABLISHED` vs `CLOSE_WAIT`), stderr errors.
    Layer 2 (Per-software local session store): Antigravity transcript.jsonl, Codex rollout jsonl, DeepSeek session.v4.jsonl.zstd, Gemini CLI tmp.
    Returns `{status, healthy, recoverable, summary, detail}`.
    """
    import glob

    now = time.time()
    if proc is None or proc.poll() is not None:
        code = proc.returncode if proc is not None else -1
        return {
            "status": "process_exited",
            "healthy": False,
            "recoverable": True,
            "summary": f"本机软件进程已退出（返回码 {code}）",
            "detail": (recent_stderr or [""])[-1] if recent_stderr else "",
        }

    root_pid = proc.pid
    # 1. Inspect process tree & CPU via portable `ps -eo` (POSIX only; skipped cleanly on Windows)
    child_comms: list[str] = []
    all_pids: set[int] = {root_pid}
    total_cpu = 0.0
    ps_available = False
    if sys.platform != "win32" and shutil.which("ps"):
        try:
            ps_res = subprocess.run(
                ["ps", "-eo", "pid=,ppid=,pcpu=,state=,comm="],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            ps_out = ps_res.stdout if ps_res.returncode == 0 else ""
            if ps_out.strip():
                ps_available = True
            rows: list[tuple[int, int, float, str, str]] = []
            for ln in ps_out.splitlines():
                parts = ln.strip().split(None, 4)
                if len(parts) < 5:
                    continue
                try:
                    rows.append((int(parts[0]), int(parts[1]), float(parts[2]), parts[3], os.path.basename(parts[4])))
                except Exception:
                    continue
            changed = True
            while changed:
                changed = False
                for pid, ppid, _cpu, _st, _cm in rows:
                    if ppid in all_pids and pid not in all_pids:
                        all_pids.add(pid)
                        changed = True
            for pid, _ppid, cpu, st, cm in rows:
                if pid in all_pids:
                    total_cpu += cpu
                    cm_low = cm.lower()
                    is_persistent_helper = (
                        cm in ("agy", "codex", "dsh", "node", "language_server", "Antigravity Helper")
                        or "antigravity helper" in cm_low
                        or "helper" in cm_low
                        or "chrome-devtools-mcp" in cm_low
                    )
                    if pid != root_pid and not st.startswith("Z") and not is_persistent_helper:
                        child_comms.append(cm)
        except Exception:
            pass

    # 2. Inspect active TCP sockets across runner process tree via `lsof` (when available)
    has_established = False
    has_close_wait = False
    lsof_available = False
    if sys.platform != "win32":
        lsof_bin = shutil.which("lsof") or "/usr/sbin/lsof"
        if os.path.exists(lsof_bin):
            try:
                pid_arg = ",".join(str(p) for p in sorted(all_pids)[:12])
                ls_res = subprocess.run(
                    [lsof_bin, "-Pan", "-p", pid_arg, "-iTCP"],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                )
                lsof_available = True
                ls_out = ls_res.stdout or ""
                if "ESTABLISHED" in ls_out:
                    has_established = True
                if "CLOSE_WAIT" in ls_out or "SYN_SENT" in ls_out:
                    has_close_wait = True
            except Exception:
                pass

    # 3. Check recent stderr for fatal network / auth / rate-limit errors
    err_tail = " ".join((recent_stderr or [])[-4:]).strip()
    if err_tail and any(k in err_tail.lower() for k in ("connection reset", "econnreset", "etimedout", "401 ", "403 ", "unauthorized", "no longer supported", "eof")):
        return {
            "status": "upstream_error",
            "healthy": False,
            "recoverable": True,
            "summary": f"本机捕获到上游连接报错：{err_tail[:72]}",
            "detail": err_tail[:240],
        }

    # 4. Per-software local session transcript / log verification (checked BEFORE child_comms so idle helpers cannot mask hangs)
    sid = (ext_session_id or "").strip()
    local_note = ""
    if sw_id == "antigravity":
        # 4a. Check the running `acp-server-*-<root_pid>.log` for a stalled retry loop (e.g. `attempt 1 failed ... retrying in 4s` followed by silence)
        try:
            acp_logs = sorted(
                glob.glob(str(pathlib.Path(f"~/.gemini/antigravity-cli/log/acp-server-*-{root_pid}.log").expanduser())),
                key=lambda x: os.path.getmtime(x),
            )
            if acp_logs:
                lp = pathlib.Path(acp_logs[-1])
                log_age = max(0.0, now - lp.stat().st_mtime)
                tail_log = lp.read_text("utf-8", errors="ignore").splitlines()[-10:]
                last_retry_idx = -1
                last_trace_idx = -1
                for i_ln, ln in enumerate(tail_log):
                    if "Run: attempt" in ln and "retrying in" in ln:
                        last_retry_idx = i_ln
                    elif "streamGenerateContent?alt=sse Trace:" in ln:
                        last_trace_idx = i_ln
                if last_retry_idx >= 0 and last_retry_idx > last_trace_idx and log_age >= 15.0:
                    retry_snippet = tail_log[last_retry_idx]
                    pos_run = retry_snippet.find("Run:")
                    clean_snip = retry_snippet[pos_run:pos_run + 110] if pos_run >= 0 else retry_snippet[-110:]
                    return {
                        "status": "upstream_retry_stalled",
                        "healthy": False,
                        "recoverable": True,
                        "summary": f"上游连接断开后重试已停滞 {int(log_age)} 秒，正在准备重连",
                        "detail": clean_snip,
                    }
        except Exception:
            pass

        # 4b. Check Antigravity local transcript (`transcript.jsonl`) — penetrates TUN proxy fake-ESTABLISHED blackholes (`S03-v1.2` Ch 6)
        if sid:
            for root_dir in ("~/.gemini/antigravity-cli/brain", "~/.gemini/antigravity/brain"):
                tr = pathlib.Path(f"{root_dir}/{sid}/.system_generated/logs/transcript.jsonl").expanduser()
                if tr.exists():
                    try:
                        age = max(0.0, now - tr.stat().st_mtime)
                        tail_lines = [ln for ln in tr.read_text("utf-8", errors="ignore").splitlines()[-6:] if ln.strip()]
                        if tail_lines:
                            last_obj = json.loads(tail_lines[-1])
                            ltype = str(last_obj.get("type") or "")
                            err_txt = str(last_obj.get("error") or "")
                            if ltype == "ERROR_MESSAGE" and err_txt:
                                if age >= 12.0 or "attempt 2" in err_txt or "attempt 3" in err_txt:
                                    return {
                                        "status": "upstream_error",
                                        "healthy": False,
                                        "recoverable": True,
                                        "summary": f"模型服务返回报错：{err_txt[:68]}",
                                        "detail": err_txt[:240],
                                    }
                                local_note = "上游短暂波动，等待自动重试"
                            elif ltype in ("USER_INPUT", "SYSTEM_MESSAGE", "GENERIC") and age > 35.0 and total_cpu < 1.0 and not child_comms:
                                return {
                                    "status": "stalled_waiting_upstream",
                                    "healthy": False,
                                    "recoverable": True,
                                    "summary": f"已连续 {int(age)} 秒未收到模型响应（疑似代理通道半开卡住）",
                                    "detail": f"{ltype} stalled for {int(age)}s without PLANNER_RESPONSE (cpu={total_cpu:.1f}%)",
                                }
                            elif age < 35.0:
                                local_note = f"{int(age)} 秒前有进展"
                    except Exception:
                        pass
                    break
    elif sw_id == "codex" and sid:
        try:
            matches = glob.glob(str(pathlib.Path(f"~/.codex/sessions/**/*{sid}*.jsonl").expanduser()), recursive=True)
            if matches:
                p = pathlib.Path(matches[-1])
                age = max(0.0, now - p.stat().st_mtime)
                tail_lines = p.read_text("utf-8", errors="ignore").splitlines()[-3:]
                if any('"task_complete"' in ln for ln in tail_lines) and age > 8.0 and not has_established:
                    return {
                        "status": "completed_missed",
                        "healthy": True,
                        "recoverable": False,
                        "summary": "运行中 · 正在整理结果并收尾",
                        "detail": "",
                    }
                if age < 45.0:
                    local_note = f"{int(age)} 秒前有进展"
        except Exception:
            pass
    elif sw_id == "deepseek" and sid:
        try:
            matches = glob.glob(str(pathlib.Path(f"~/.dsh/sessions/**/*{sid}*/session.v4.jsonl.zstd").expanduser()), recursive=True)
            if matches:
                p = pathlib.Path(matches[-1])
                age = max(0.0, now - p.stat().st_mtime)
                if age < 45.0:
                    local_note = f"{int(age)} 秒前有进展"
        except Exception:
            pass

    if child_comms:
        uniq = "、".join(dict.fromkeys(child_comms[:2]))
        return {
            "status": "healthy_tool",
            "healthy": True,
            "recoverable": False,
            "summary": "运行中 · 正在执行本地任务",
            "detail": f"后台进程：{uniq}" + (f" · {local_note}" if local_note else ""),
        }

    if has_established or local_note or total_cpu >= 1.0:
        if has_close_wait and not has_established and not local_note and total_cpu < 0.2:
            return {
                "status": "dead_socket",
                "healthy": False,
                "recoverable": True,
                "summary": "与模型服务的连接处于半断开状态，未收到新数据",
                "detail": "TCP CLOSE_WAIT without active stream",
            }
        return {
            "status": "healthy_waiting",
            "healthy": True,
            "recoverable": False,
            "summary": f"运行中 · {local_note}" if local_note else "运行中 · 正在思考回复",
            "detail": "与云端模型连接正常" if has_established else "",
        }

    if has_close_wait:
        return {
            "status": "dead_socket",
            "healthy": False,
            "recoverable": True,
            "summary": "与模型服务的网络连接已中断",
            "detail": "TCP CLOSE_WAIT",
        }

    # On Windows or minimal Linux environments without `lsof`/`ps`, never falsely declare a live process dead!
    if sys.platform == "win32" or not lsof_available or not ps_available:
        return {
            "status": "healthy_process_alive",
            "healthy": True,
            "recoverable": False,
            "summary": f"运行中 · {local_note}" if local_note else "运行中 · 进程正常存活（当前系统仅检查进程存活）",
            "detail": "本机进程在线（当前环境未启用端口探针）",
        }

    return {
        "status": "idle_no_socket",
        "healthy": False,
        "recoverable": True,
        "summary": "后台连接已断开且无进行中的任务，通道无响应",
        "detail": "",
    }


class CodexSessionRunner:
    """Persistent `codex app-server --stdio` client supporting multi-turn, interrupt, quota, and approvals."""

    def __init__(self, binary_path: str, cwd: str):
        self.binary_path = binary_path
        self.cwd = str(pathlib.Path(cwd).expanduser().resolve())
        self.proc: subprocess.Popen[str] | None = None
        self._next_id = 1
        self._write_lock = threading.Lock()
        self._responses: dict[int, dict[str, Any]] = {}
        self._events: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._active_turn: tuple[str, str] | None = None  # (thread_id, turn_id)
        self._loaded_threads: set[str] = set()
        self._recent_stderr: list[str] = []
        self._turn_lock = asyncio.Lock()
        self._initialized = False

    def inspect_liveness(self, ext_session_id: str = "") -> dict[str, Any]:
        sid = ext_session_id or (self._active_turn[0] if self._active_turn else "")
        return _probe_runner_liveness(self.proc, "codex", sid, self._recent_stderr)

    def _stderr_loop(self) -> None:
        proc = self.proc
        if not proc or not proc.stderr:
            return
        for line in proc.stderr:
            s = line.strip()
            if s:
                self._recent_stderr.append(s[:300])
                if len(self._recent_stderr) > 12:
                    self._recent_stderr = self._recent_stderr[-12:]

    def ensure_started(self) -> None:
        if self.proc is not None and self.proc.poll() is None and self._initialized:
            return
        self.close()
        self._closed_by_caller = False
        pathlib.Path(self.cwd).mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen(
            [self.binary_path, "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=self.cwd,
            env=sanitize_subprocess_env(),
            **_popen_process_group_kwargs(),
        )
        self._responses.clear()
        self._recent_stderr.clear()
        while not self._events.empty():
            try:
                self._events.get_nowait()
            except queue.Empty:
                break
        threading.Thread(target=self._reader_loop, daemon=True).start()
        threading.Thread(target=self._stderr_loop, daemon=True).start()
        rid = self._send_req("initialize", {"clientInfo": {"name": "unitable", "version": "5.0.0"}})
        self._wait_resp(rid, timeout=15.0)
        self._send_notif("initialized", {})
        self._initialized = True

    def _reader_loop(self) -> None:
        proc = self.proc
        if not proc or not proc.stdout:
            return
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            if "id" in msg and ("result" in msg or "error" in msg) and "method" not in msg:
                self._responses[msg["id"]] = msg
            else:
                self._events.put(msg)
        self._events.put(None)

    def _send_req(self, method: str, params: Any = None) -> int:
        with self._write_lock:
            rid = self._next_id
            self._next_id += 1
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
            if params is not None:
                payload["params"] = params
            assert self.proc and self.proc.stdin
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
            return rid

    def _send_notif(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._write_lock:
            payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            assert self.proc and self.proc.stdin
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def _send_resp(self, req_id: Any, result: dict[str, Any]) -> None:
        with self._write_lock:
            payload = {"jsonrpc": "2.0", "id": req_id, "result": result}
            assert self.proc and self.proc.stdin
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def _wait_resp(self, req_id: int, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if req_id in self._responses:
                return self._responses.pop(req_id)
            if self.proc and self.proc.poll() is not None:
                raise RuntimeError(f"Codex 进程已退出（返回码 {self.proc.returncode}）")
            time.sleep(0.02)
        raise TimeoutError(f"等待 Codex 响应超时（id={req_id}）")

    def probe_models_and_quota(self) -> tuple[list[str], str, dict[str, Any]]:
        self.ensure_started()
        ml_resp = self._wait_resp(self._send_req("model/list", {}), timeout=12.0)
        data = ml_resp.get("result", {}).get("data", [])
        models = [m["id"] for m in data if m.get("id")]
        default_m = next((m["id"] for m in data if m.get("isDefault") and m.get("id")), models[0] if models else "gpt-5.4")
        model_efforts: dict[str, dict[str, Any]] = {}
        for m in data:
            mid = m.get("id")
            supp = m.get("supportedReasoningEfforts")
            if mid and isinstance(supp, list) and supp:
                eff_ids: list[str] = []
                for eo in supp:
                    eid = eo.get("reasoningEffort") if isinstance(eo, dict) else eo
                    if eid and str(eid).lower() not in eff_ids:
                        eff_ids.append(str(eid).lower())
                if eff_ids:
                    model_efforts[str(mid)] = {
                        "efforts": eff_ids,
                        "default": str(m.get("defaultReasoningEffort") or eff_ids[0]).lower(),
                    }
        self.probed_model_efforts = model_efforts

        quota: dict[str, Any] = {"supported": False}
        try:
            rl_resp = self._wait_resp(self._send_req("account/rateLimits/read", None), timeout=8.0)
            rl = rl_resp.get("result", {}).get("rateLimits") or rl_resp.get("result", {})
            p_win = rl.get("primary") or {}
            s_win = rl.get("secondary") or {}
            if "usedPercent" in p_win or "usedPercent" in s_win:
                rem_5h = max(0, round(100 - float(p_win.get("usedPercent", 0))))
                rem_7d = max(0, round(100 - float(s_win.get("usedPercent", 0))))
                quota = {
                    "supported": True,
                    "remaining_5h_pct": rem_5h,
                    "remaining_7d_pct": rem_7d,
                    "min_remaining_pct": min(rem_5h, rem_7d),
                    "resets_5h_at": p_win.get("resetsAt"),
                    "resets_7d_at": s_win.get("resetsAt"),
                }
        except Exception:
            pass
        return models, default_m, quota

    def interrupt(self) -> bool:
        cur = self._active_turn
        if not cur or not self.proc or self.proc.poll() is not None:
            return False
        thread_id, turn_id = cur
        try:
            self._send_req("turn/interrupt", {"threadId": thread_id, "turnId": turn_id})
            return True
        except Exception:
            return False

    async def run_turn(self, **kwargs: Any) -> dict[str, Any]:
        async with self._turn_lock:
            started_at = time.time()
            before_files = snapshot_workspace_files(self.cwd)
            res = await self._run_turn_locked(**kwargs)
            res.setdefault(
                "output_files",
                collect_new_artifacts(
                    self.cwd,
                    before_files,
                    reply_text=str(res.get("text") or ""),
                    started_at=started_at,
                    allow_external_import=(kwargs.get("effective_perm") != "read"),
                ),
            )
            return res

    async def _run_turn_locked(
        self,
        *,
        prompt_text: str,
        ext_session_id: str,
        model: str,
        effort: str,
        effective_perm: str,
        danger_patterns: list[str],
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
        timeout: float = 180.0,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self.ensure_started)

        had_prev_sid = bool((ext_session_id or "").strip())
        session_recreated = False
        session_recreate_reason = ""
        thread_id = (ext_session_id or "").strip()
        if thread_id and thread_id not in self._loaded_threads:
            try:
                r_res = await loop.run_in_executor(
                    None, lambda: self._wait_resp(self._send_req("thread/resume", {"threadId": thread_id}), 15.0)
                )
                if "error" in r_res:
                    err_low = str(r_res.get("error") or "").lower()
                    if "already" in err_low or "active" in err_low or "loaded" in err_low:
                        self._loaded_threads.add(thread_id)
                    else:
                        session_recreate_reason = f"Codex thread/resume 失败: {str(r_res.get('error'))[:180]}"
                        thread_id = ""
                else:
                    self._loaded_threads.add(thread_id)
            except Exception as resume_exc:
                session_recreate_reason = f"Codex thread/resume 异常: {str(resume_exc)[:180]}"
                thread_id = ""

        if not thread_id:
            r_new = await loop.run_in_executor(
                None,
                lambda: self._wait_resp(
                    self._send_req(
                        "thread/start",
                        {
                            "cwd": self.cwd,
                            "model": model or "gpt-5.4",
                            "sandbox": "read-only" if effective_perm == "read" else "workspace-write",
                            "approvalPolicy": "untrusted" if effective_perm == "exec" else "never",
                        },
                    ),
                    15.0,
                ),
            )
            if "error" in r_new:
                raise RuntimeError(f"Codex 创建会话失败：{r_new['error']}")
            thread_id = r_new["result"]["thread"]["id"]
            self._loaded_threads.add(thread_id)
            if had_prev_sid:
                session_recreated = True
                if on_session_recreated:
                    rebuilt = on_session_recreated()
                    if rebuilt:
                        prompt_text = rebuilt

        if thread_id and on_session_id:
            try:
                on_session_id(thread_id)
            except Exception:
                pass

        if effective_perm == "read":
            sandbox_policy = {"type": "readOnly", "networkAccess": False}
            approval_policy = "never"
        elif effective_perm == "write":
            sandbox_policy = {"type": "workspaceWrite", "writableRoots": [self.cwd], "networkAccess": False}
            approval_policy = "never"
        else:
            sandbox_policy = {"type": "workspaceWrite", "writableRoots": [self.cwd], "networkAccess": True}
            approval_policy = "untrusted"

        eff_map = {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "max"}
        input_blocks: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
        for img in image_attachments or []:
            if img.get("abs_path") and os.path.exists(img["abs_path"]):
                input_blocks.append({"type": "localImage", "path": img["abs_path"]})
        turn_params: dict[str, Any] = {
            "threadId": thread_id,
            "input": input_blocks,
            "sandboxPolicy": sandbox_policy,
            "approvalPolicy": approval_policy,
            "effort": eff_map.get(effort, "low"),
        }
        if model:
            turn_params["model"] = model

        # Drain stale events before starting turn
        while not self._events.empty():
            try:
                self._events.get_nowait()
            except queue.Empty:
                break

        start_resp = await loop.run_in_executor(
            None, lambda: self._wait_resp(self._send_req("turn/start", turn_params), 18.0)
        )
        if "error" in start_resp:
            raise RuntimeError(f"Codex 启动轮次失败：{start_resp['error']}")
        turn_id = start_resp["result"]["turn"]["id"]
        self._active_turn = (thread_id, turn_id)

        chunks: list[str] = []
        thoughts: list[str] = []
        permission_denials: list[dict[str, Any]] = []
        fresh_tokens = 0
        cached_tokens = 0
        seen_usage_totals: set[int] = set()
        quota_update: dict[str, Any] | None = None
        interrupted = False
        completed_normally = False
        idle_limit = max(float(timeout), 30.0)
        hard_deadline = time.time() + max(float(timeout) * 12.0, 1800.0)
        last_activity = time.time()
        norm_cwd = str(pathlib.Path(self.cwd).resolve())
        last_act_label = ""
        if on_activity:
            on_activity({"kind": "start", "label": "已连通 Codex，正在读取上下文并分析任务…", "short": "分析任务…"})

        try:
            while time.time() < hard_deadline:
                eff_last = max(last_activity, external_activity_ts() if external_activity_ts else 0.0)
                if (time.time() - eff_last) >= idle_limit:
                    break
                try:
                    ev = await loop.run_in_executor(None, lambda: self._events.get(timeout=0.08))
                except queue.Empty:
                    if self.proc and self.proc.poll() is not None:
                        raise RuntimeError("Codex 连接在运行中意外断开")
                    continue
                if ev is None:
                    break
                last_activity = time.time()
                method = ev.get("method", "")
                p = ev.get("params") or {}

                # Server-to-client approval request
                if "id" in ev and method:
                    cmd_raw = p.get("command") or p.get("parsedCmd") or p.get("reason") or method
                    if isinstance(cmd_raw, list):
                        cmd_str = " ".join(str(x) for x in cmd_raw)
                    else:
                        cmd_str = str(cmd_raw)
                    if is_safe_unitable_tool_invocation(cmd_str, self.cwd):
                        self._send_resp(ev["id"], {"decision": "accept"})
                    elif effective_perm == "read":
                        req_p = "write" if "filechange" in method.lower() else "exec"
                        if len(permission_denials) < 5:
                            permission_denials.append(
                                {
                                    "category": "file_edit" if req_p == "write" else "exec_cmd",
                                    "required_perm": req_p,
                                    "detail": cmd_str[:180],
                                    "reason": str(p.get("reason") or method)[:120],
                                }
                            )
                        self._send_resp(ev["id"], {"decision": "decline"})
                    elif "filechange" in method.lower() and effective_perm in ("write", "exec"):
                        self._send_resp(ev["id"], {"decision": "accept"})
                    elif effective_perm == "exec" and not _is_dangerous_command(cmd_str, danger_patterns, self.cwd):
                        self._send_resp(ev["id"], {"decision": "accept"})
                    elif on_approval is not None:
                        fut = on_approval(
                            {
                                "command": cmd_str,
                                "cwd": p.get("cwd") or self.cwd,
                                "reason": p.get("reason") or "请求执行命令或受保护操作",
                            }
                        )
                        decision_res = await fut
                        last_activity = time.time()
                        allow = bool(decision_res.get("allow"))
                        self._send_resp(ev["id"], {"decision": "accept" if allow else "decline"})
                    else:
                        self._send_resp(ev["id"], {"decision": "decline"})
                    continue

                if method == "item/agentMessage/delta":
                    delta = p.get("delta", "")
                    if delta:
                        chunks.append(delta)
                        if on_delta:
                            on_delta(delta)
                elif method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
                    td = p.get("delta", "")
                    if td:
                        thoughts.append(td)
                        if on_thought:
                            on_thought(td)
                elif method in ("item/started", "item/completed") and on_activity:
                    act_info = _summarize_codex_item_event(method, p, norm_cwd)
                    if act_info and act_info["label"] != last_act_label:
                        last_act_label = act_info["label"]
                        on_activity(act_info)
                elif method == "thread/tokenUsage/updated":
                    tu_all = p.get("tokenUsage") or {}
                    tot_val = int((tu_all.get("total") or {}).get("totalTokens") or 0)
                    tu = tu_all.get("last") or {}
                    if tot_val == 0 or tot_val not in seen_usage_totals:
                        if tot_val > 0:
                            seen_usage_totals.add(tot_val)
                        inp = int(tu.get("inputTokens") or 0)
                        cac = int(tu.get("cachedInputTokens") or 0)
                        out = int(tu.get("outputTokens") or 0)
                        step_fresh = max(0, inp - cac) + out
                        if step_fresh <= 0 and int(tu.get("totalTokens") or 0) > 0:
                            step_fresh = max(1, int(tu.get("totalTokens") or 0) - cac)
                        fresh_tokens += step_fresh
                        cached_tokens += cac
                elif method == "account/rateLimits/updated":
                    rl = p.get("rateLimits") or {}
                    pw = rl.get("primary") or {}
                    sw = rl.get("secondary") or {}
                    if "usedPercent" in pw or "usedPercent" in sw:
                        r5 = max(0, round(100 - float(pw.get("usedPercent", 0))))
                        r7 = max(0, round(100 - float(sw.get("usedPercent", 0))))
                        quota_update = {
                            "supported": True,
                            "remaining_5h_pct": r5,
                            "remaining_7d_pct": r7,
                            "min_remaining_pct": min(r5, r7),
                        }
                elif (method == "turn/completed" and p.get("turn", {}).get("id") == turn_id) or (
                    method == "thread/status/changed"
                    and p.get("threadId") == thread_id
                    and p.get("status", {}).get("type") == "idle"
                ):
                    t_status = p.get("turn", {}).get("status", "")
                    if t_status in ("interrupted", "cancelled"):
                        interrupted = True
                    turn_err = p.get("turn", {}).get("error")
                    if turn_err and not chunks:
                        raise RuntimeError(str(turn_err))
                    completed_normally = True
                    break
            timed_out = not completed_normally and not interrupted
            if timed_out:
                self.interrupt()
        finally:
            self._active_turn = None

        text_out = "".join(chunks).strip()
        if fresh_tokens <= 0:
            fresh_tokens = max(20, (len(prompt_text) + len(text_out)) // 2)
        return {
            "ext_session_id": thread_id,
            "session_recreated": session_recreated,
            "session_recreate_reason": session_recreate_reason,
            "text": text_out,
            "thought": "".join(thoughts).strip(),
            "tokens": fresh_tokens,
            "cached_tokens": cached_tokens,
            "interrupted": interrupted,
            "timed_out": timed_out,
            "quota": quota_update,
            "permission_denials": permission_denials,
        }

    def close(self) -> None:
        self._initialized = False
        self._active_turn = None
        self._loaded_threads.clear()
        if self.proc:
            proc_ref = self.proc
            self.proc = None
            _terminate_process_tree(proc_ref, wait_timeout=2.0)
            for stream in (proc_ref.stdin, proc_ref.stdout, proc_ref.stderr):
                if stream:
                    try:
                        stream.close()
                    except Exception:
                        pass


def read_text_file_with_guard(
    fpath: pathlib.Path,
    rel_p: str = "",
    *,
    line: Any = None,
    limit: Any = None,
    max_bytes: int = 24_000,
    max_lines: int = 400,
) -> dict[str, Any]:
    """Read a workspace text file with ACP line/limit pagination and large-file context protection (S13 Y-15 / D-57)."""
    if not fpath.exists() or not fpath.is_file():
        return {"content": "", "bytes_returned": 0, "total_bytes": 0, "total_lines": 0, "truncated": False}
    raw_text = fpath.read_text(encoding="utf-8", errors="replace")
    total_bytes = len(raw_text.encode("utf-8"))
    all_lines = raw_text.splitlines()
    total_lines = len(all_lines)
    display_path = rel_p or fpath.name

    req_line: int | None = None
    req_limit: int | None = None
    try:
        if line is not None and str(line).strip() != "":
            req_line = max(1, int(line))
    except Exception:
        req_line = None
    try:
        if limit is not None and str(limit).strip() != "":
            req_limit = max(1, min(max_lines, int(limit)))
    except Exception:
        req_limit = None

    def _cap_lines_by_bytes(lines_slice: list[str], byte_budget: int) -> tuple[list[str], bool]:
        kept: list[str] = []
        used = 0
        clipped = False
        for ln in lines_slice:
            ln_bytes = len(ln.encode("utf-8")) + 1
            if used + ln_bytes > byte_budget and kept:
                clipped = True
                break
            if ln_bytes > byte_budget and not kept:
                kept.append(ln[: max(200, byte_budget // 3)] + "… [line truncated]")
                clipped = True
                break
            kept.append(ln)
            used += ln_bytes
        return kept, clipped

    # 1. Explicit pagination requested (`line` or `limit`)
    if req_line is not None or req_limit is not None:
        start_ln = req_line or 1
        eff_limit = req_limit or min(240, max_lines)
        start_idx = start_ln - 1
        if start_idx >= total_lines:
            out = f"[End of file: {display_path} has {total_lines} lines total; requested line={start_ln}.]"
            return {"content": out, "bytes_returned": len(out.encode("utf-8")), "total_bytes": total_bytes, "total_lines": total_lines, "truncated": False}
        raw_slice = all_lines[start_idx : start_idx + eff_limit]
        kept, clipped = _cap_lines_by_bytes(raw_slice, max_bytes)
        end_ln = start_ln + len(kept) - 1
        body = "\n".join(kept)
        has_more = end_ln < total_lines or clipped
        if has_more:
            body += f"\n\n[Showing L{start_ln}-L{end_ln} of {total_lines} lines ({total_bytes} bytes). Pass line={end_ln + 1} and limit={eff_limit} to read more.]"
        return {
            "content": body,
            "bytes_returned": len(body.encode("utf-8")),
            "total_bytes": total_bytes,
            "total_lines": total_lines,
            "truncated": has_more,
        }

    # 2. Small file: return full content unchanged
    if total_bytes <= max_bytes and total_lines <= max_lines:
        return {
            "content": raw_text,
            "bytes_returned": total_bytes,
            "total_bytes": total_bytes,
            "total_lines": total_lines,
            "truncated": False,
        }

    # 3. Large `.unitable/群聊记录-*.md`: return `#msgNo` line-range index + recent tail
    norm_rel = display_path.replace("\\", "/")
    is_public_log = (
        norm_rel.startswith(".unitable/群聊记录-")
        or "/.unitable/群聊记录-" in norm_rel
        or fpath.name.startswith("群聊记录-")
    )
    if is_public_log:
        marks: list[tuple[str, int]] = []
        for idx_l, raw_l in enumerate(all_lines, 1):
            if re.match(r"^##\s+#\d+\b", raw_l):
                marks.append((raw_l.strip(), idx_l))
        idx_lines = [
            f"[Large Group Log Guard: `{display_path}` is {total_lines} lines / {total_bytes} bytes — full dump blocked to protect context.]",
            "[Use `fs/read_text_file` with `line=<start>` & `limit=<count>` or `python3 .unitable/toolkit/bin/unitable-tool read-messages <start>-<end>` for older messages.]",
            "",
            "### Message Index (with line ranges):",
        ]
        if marks:
            for idx_m, (hdr, s_ln) in enumerate(marks):
                e_ln = (marks[idx_m + 1][1] - 1) if idx_m + 1 < len(marks) else total_lines
                idx_lines.append(f"- {hdr} (L{s_ln}-L{e_ln})")
        else:
            idx_lines.append(f"- (No `## #<no>` headings found; total {total_lines} lines)")

        index_text = "\n".join(idx_lines)
        tail_budget = max(4000, max_bytes - len(index_text.encode("utf-8")) - 512)
        tail_kept_rev: list[str] = []
        used_tail = 0
        tail_start_ln = total_lines + 1
        for idx_l in range(total_lines, 0, -1):
            ln = all_lines[idx_l - 1]
            ln_b = len(ln.encode("utf-8")) + 1
            if used_tail + ln_b > tail_budget and tail_kept_rev:
                break
            tail_kept_rev.append(ln)
            used_tail += ln_b
            tail_start_ln = idx_l
        tail_kept_rev.reverse()
        tail_block = "\n".join(tail_kept_rev)
        combined = f"{index_text}\n\n### Recent Tail (L{tail_start_ln}-L{total_lines}):\n{tail_block}"
        return {
            "content": combined,
            "bytes_returned": len(combined.encode("utf-8")),
            "total_bytes": total_bytes,
            "total_lines": total_lines,
            "truncated": True,
        }

    # 4. Regular large file: return head (up to 240 lines / max_bytes) + pagination hint
    default_head = min(240, max_lines)
    kept, _ = _cap_lines_by_bytes(all_lines[:default_head], max_bytes - 320)
    end_ln = len(kept)
    body = (
        "\n".join(kept)
        + f"\n\n[Output truncated: `{display_path}` has {total_lines} lines ({total_bytes} bytes). Returned L1-L{end_ln}. "
        f"Pass line={end_ln + 1} and limit=200 to read further, or search for specific lines first.]"
    )
    return {
        "content": body,
        "bytes_returned": len(body.encode("utf-8")),
        "total_bytes": total_bytes,
        "total_lines": total_lines,
        "truncated": True,
    }


class AcpSessionRunner:
    """Standard ACP v1 over stdio runner shared by Antigravity (`agy`), DeepSeek Harness (`dsh`), and Gemini CLI."""

    def __init__(self, sw_id: str, cmd: list[str], cwd: str, extra_env: dict[str, str] | None = None):
        self.sw_id = sw_id
        self.cmd = cmd
        self.cwd = str(pathlib.Path(cwd).expanduser().resolve())
        self.extra_env = extra_env or {}
        self.proc: subprocess.Popen[str] | None = None
        self._next_id = 1
        self._write_lock = threading.Lock()
        self._responses: dict[int, dict[str, Any]] = {}
        self._events: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._active_session_id: str | None = None
        self._loaded_sessions: set[str] = set()
        self._applied_configs: dict[str, tuple[str, str, str]] = {}
        self._config_options: list[dict[str, Any]] = []
        self._tool_calls_cache: dict[str, dict[str, Any]] = {}
        self._last_ctx_used: dict[str, int] = {}
        self._recent_stderr: list[str] = []
        self._supports_image_prompt: bool = True
        self._supports_load_session: bool = False
        self._turn_lock = asyncio.Lock()
        self._initialized = False
        self._closed_by_caller = False

    def inspect_liveness(self, ext_session_id: str = "") -> dict[str, Any]:
        sid = ext_session_id or (self._active_session_id or "")
        return _probe_runner_liveness(self.proc, self.sw_id, sid, self._recent_stderr)

    def _stderr_loop(self) -> None:
        proc = self.proc
        if not proc or not proc.stderr:
            return
        for line in proc.stderr:
            s = line.strip()
            if s:
                self._recent_stderr.append(s[:300])
                if len(self._recent_stderr) > 12:
                    self._recent_stderr = self._recent_stderr[-12:]

    def ensure_started(self) -> None:
        if self.proc is not None and self.proc.poll() is None and self._initialized:
            return
        self.close()
        self._closed_by_caller = False
        pathlib.Path(self.cwd).mkdir(parents=True, exist_ok=True)
        env = sanitize_subprocess_env(extra=self.extra_env)
        self.proc = subprocess.Popen(
            self.cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=self.cwd,
            env=env,
            **_popen_process_group_kwargs(),
        )
        self._responses.clear()
        self._loaded_sessions.clear()
        self._tool_calls_cache.clear()
        self._recent_stderr.clear()
        while not self._events.empty():
            try:
                self._events.get_nowait()
            except queue.Empty:
                break
        threading.Thread(target=self._reader_loop, daemon=True).start()
        threading.Thread(target=self._stderr_loop, daemon=True).start()
        rid = self._send_req(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}, "terminal": True},
                "clientInfo": {"name": "unitable", "version": "5.0.0"},
            },
        )
        init_resp = self._wait_resp(rid, timeout=18.0)
        agent_caps = (init_resp.get("result") or {}).get("agentCapabilities") or {}
        if isinstance(agent_caps, dict):
            self._supports_load_session = bool(agent_caps.get("loadSession") or agent_caps.get("load_session"))
            p_caps = agent_caps.get("promptCapabilities") or {}
            if isinstance(p_caps, dict) and "image" in p_caps:
                self._supports_image_prompt = bool(p_caps.get("image"))
        self._initialized = True

    def _reader_loop(self) -> None:
        proc = self.proc
        if not proc or not proc.stdout:
            return
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            if "id" in msg and ("result" in msg or "error" in msg) and "method" not in msg:
                self._responses[msg["id"]] = msg
            else:
                self._events.put(msg)
        self._events.put(None)

    def _send_req(self, method: str, params: dict[str, Any] | None = None) -> int:
        with self._write_lock:
            rid = self._next_id
            self._next_id += 1
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
            if params is not None:
                payload["params"] = params
            assert self.proc and self.proc.stdin
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
            return rid

    def _send_notif(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._write_lock:
            payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                payload["params"] = params
            assert self.proc and self.proc.stdin
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def _send_resp(self, req_id: Any, result: dict[str, Any]) -> None:
        with self._write_lock:
            payload = {"jsonrpc": "2.0", "id": req_id, "result": result}
            assert self.proc and self.proc.stdin
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def _send_err(self, req_id: Any, message: str) -> None:
        with self._write_lock:
            payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": message}}
            assert self.proc and self.proc.stdin
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

    def _wait_resp(self, req_id: int, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if req_id in self._responses:
                return self._responses.pop(req_id)
            if self.proc and self.proc.poll() is not None:
                raise RuntimeError(f"{self.sw_id} 进程已退出（返回码 {self.proc.returncode}）")
            time.sleep(0.02)
        raise TimeoutError(f"等待 {self.sw_id} 响应超时（id={req_id}）")

    def _resolve_option_value(self, config_id: str, desired: str) -> tuple[str, str] | None:
        """Map UI model/effort/mode value to the exact ACP configOption id & value returned by session/new."""
        if not desired:
            return None
        for cfg in self._config_options:
            cid = cfg.get("id", "")
            if cid != config_id:
                continue
            raw_opts = cfg.get("options") or []
            if not raw_opts:
                return (cid, desired)
            # Flatten nested option groups (e.g. DeepSeek Harness `{"group": ..., "options": [...]}`)
            opts: list[dict[str, Any]] = []
            for item in raw_opts:
                if isinstance(item, dict) and isinstance(item.get("options"), list):
                    opts.extend(sub for sub in item["options"] if isinstance(sub, dict))
                elif isinstance(item, dict):
                    opts.append(item)
            if not opts:
                return (cid, desired)

            candidates = [desired]
            if config_id == "model":
                stripped = re.sub(r"-(low|medium|high|xhigh)$", "", desired, flags=re.IGNORECASE)
                if stripped and stripped != desired:
                    candidates.append(stripped)

            for cand in candidates:
                c_low = cand.lower()
                for o in opts:
                    val = str(o.get("value", ""))
                    name = str(o.get("name", ""))
                    if cand == val or c_low == val.lower() or c_low == name.lower():
                        return (cid, val)
                for o in opts:
                    val = str(o.get("value", ""))
                    name = str(o.get("name", ""))
                    if c_low in val.lower() or c_low in name.lower():
                        return (cid, val)
            return None
        # Fallback if server did not enumerate options
        return (config_id, desired)

    def _apply_session_configs(self, sid: str, model: str, effort: str, effective_perm: str) -> None:
        cfg_key = (model or "", effort or "", effective_perm or "")
        if self._applied_configs.get(sid) == cfg_key:
            return
        cfg_ids = {c.get("id") for c in self._config_options}

        # 1. Model (and infer suffix effort for Antigravity if effort wasn't explicitly set)
        inferred_suffix_eff = ""
        if model:
            m_suf = re.search(r"-(low|medium|high|xhigh)$", model, flags=re.IGNORECASE)
            if m_suf:
                inferred_suffix_eff = m_suf.group(1).lower()
            m_pair = self._resolve_option_value("model", model)
            if m_pair:
                try:
                    self._wait_resp(
                        self._send_req("session/set_config_option", {"sessionId": sid, "configId": m_pair[0], "value": m_pair[1]}),
                        10.0,
                    )
                except Exception:
                    pass

        # 2. Effort (`thought_level` on Antigravity, `reasoning_effort` on DeepSeek Harness)
        eff_req = (effort or inferred_suffix_eff or "").lower()
        if ("thought_level" in cfg_ids or self.sw_id == "antigravity") and eff_req:
            eff_val = {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "xhigh"}.get(eff_req)
            if eff_val:
                try:
                    self._wait_resp(
                        self._send_req("session/set_config_option", {"sessionId": sid, "configId": "thought_level", "value": eff_val}),
                        8.0,
                    )
                except Exception:
                    pass
        elif "reasoning_effort" in cfg_ids or self.sw_id == "deepseek":
            eff_val = {"off": "off", "low": "low", "medium": "low", "high": "high", "xhigh": "max", "max": "max"}.get(eff_req or "high", "high")
            e_pair = self._resolve_option_value("reasoning_effort", eff_val)
            if e_pair:
                try:
                    self._wait_resp(
                        self._send_req("session/set_config_option", {"sessionId": sid, "configId": e_pair[0], "value": e_pair[1]}),
                        8.0,
                    )
                except Exception:
                    pass

        # 3. Permission mode (`mode` on Antigravity)
        if "mode" in cfg_ids or self.sw_id == "antigravity":
            mode_val = "plan" if effective_perm == "read" else ("accept-edits" if effective_perm == "write" else "default")
            try:
                self._wait_resp(
                    self._send_req("session/set_config_option", {"sessionId": sid, "configId": "mode", "value": mode_val}),
                    8.0,
                )
            except Exception:
                pass
        self._applied_configs[sid] = cfg_key

    def interrupt(self) -> bool:
        sid = self._active_session_id
        if not sid or not self.proc or self.proc.poll() is not None:
            return False
        try:
            self._send_notif("session/cancel", {"sessionId": sid})
            return True
        except Exception:
            return False

    async def run_turn(self, **kwargs: Any) -> dict[str, Any]:
        if kwargs.get("_retried"):
            return await self._run_turn_locked(**kwargs)
        async with self._turn_lock:
            started_at = time.time()
            before_files = snapshot_workspace_files(self.cwd)
            res = await self._run_turn_locked(**kwargs)
            res.setdefault(
                "output_files",
                collect_new_artifacts(
                    self.cwd,
                    before_files,
                    reply_text=str(res.get("text") or ""),
                    started_at=started_at,
                    allow_external_import=(kwargs.get("effective_perm") != "read"),
                ),
            )
            return res

    async def _run_turn_locked(
        self,
        *,
        prompt_text: str,
        ext_session_id: str,
        model: str,
        effort: str,
        effective_perm: str,
        danger_patterns: list[str],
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
        timeout: float = 180.0,
        _retried: bool = False,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        sid = (ext_session_id or "").strip()
        had_side_effect = False
        try:
            await loop.run_in_executor(None, self.ensure_started)
            had_prev_sid = bool(sid)
            session_recreated = False
            session_recreate_reason = ""
            if sid and sid not in self._loaded_sessions:
                resume_errors: list[str] = []
                resumed_ok = False
                # 1. Try `session/resume` first (used by Antigravity / DeepSeek Harness)
                try:
                    r_res = await loop.run_in_executor(
                        None,
                        lambda: self._wait_resp(
                            self._send_req("session/resume", {"sessionId": sid, "cwd": self.cwd, "mcpServers": []}),
                            15.0,
                        ),
                    )
                    if "error" in r_res:
                        err_text = str(r_res.get("error") or "")
                        err_low = err_text.lower()
                        if "already active" in err_low or "already loaded" in err_low:
                            self._loaded_sessions.add(sid)
                            resumed_ok = True
                        else:
                            resume_errors.append(f"session/resume: {err_text[:140]}")
                    else:
                        self._loaded_sessions.add(sid)
                        self._config_options = r_res.get("result", {}).get("configOptions") or self._config_options
                        resumed_ok = True
                except Exception as exc_res:
                    resume_errors.append(f"session/resume: {str(exc_res)[:140]}")

                # 2. Fallback to standard ACP v1 `session/load` when supported (or when `session/resume` is unimplemented)
                if not resumed_ok:
                    should_try_load = self._supports_load_session or any(
                        tok in " ".join(resume_errors).lower()
                        for tok in ("method not found", "not implemented", "unknown method", "-32601")
                    )
                    if should_try_load:
                        try:
                            l_res = await loop.run_in_executor(
                                None,
                                lambda: self._wait_resp(
                                    self._send_req("session/load", {"sessionId": sid, "cwd": self.cwd, "mcpServers": []}),
                                    15.0,
                                ),
                            )
                            if "error" in l_res:
                                err_l = str(l_res.get("error") or "")
                                if "already active" in err_l.lower() or "already loaded" in err_l.lower():
                                    self._loaded_sessions.add(sid)
                                    resumed_ok = True
                                else:
                                    resume_errors.append(f"session/load: {err_l[:140]}")
                            else:
                                self._loaded_sessions.add(sid)
                                self._config_options = l_res.get("result", {}).get("configOptions") or self._config_options
                                resumed_ok = True
                        except Exception as exc_load:
                            resume_errors.append(f"session/load: {str(exc_load)[:140]}")

                if not resumed_ok:
                    session_recreate_reason = " | ".join(resume_errors)[:260]
                    sid = ""

            if not sid:
                r_new = await loop.run_in_executor(
                    None,
                    lambda: self._wait_resp(
                        self._send_req("session/new", {"cwd": self.cwd, "mcpServers": []}),
                        15.0,
                    ),
                )
                if "error" in r_new:
                    raise RuntimeError(f"{self.sw_id} 创建会话失败：{r_new['error']}")
                sid = r_new["result"]["sessionId"]
                self._loaded_sessions.add(sid)
                self._config_options = r_new["result"].get("configOptions") or []
                if had_prev_sid:
                    session_recreated = True
                    if on_session_recreated:
                        rebuilt = on_session_recreated()
                        if rebuilt:
                            prompt_text = rebuilt

            if sid and on_session_id:
                try:
                    on_session_id(sid)
                except Exception:
                    pass

            await loop.run_in_executor(
                None, lambda: self._apply_session_configs(sid, model, effort, effective_perm)
            )

            while not self._events.empty():
                try:
                    self._events.get_nowait()
                except queue.Empty:
                    break

            prompt_blocks: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
            if image_attachments and self._supports_image_prompt:
                for img in image_attachments:
                    if img.get("b64") and img.get("mime_type"):
                        prompt_blocks.append({"type": "image", "data": img["b64"], "mimeType": img["mime_type"]})

            req_id = self._send_req(
                "session/prompt",
                {"sessionId": sid, "prompt": prompt_blocks},
            )
            self._active_session_id = sid

            chunks: list[str] = []
            thoughts: list[str] = []
            permission_denials: list[dict[str, Any]] = []
            last_msg_id = ""
            tokens_used = 0
            cached_used = 0
            had_tool_call = False
            had_side_effect = False
            interrupted = False
            completed_normally = False
            idle_limit = max(float(timeout), 30.0)
            hard_deadline = time.time() + max(float(timeout) * 12.0, 1800.0)
            last_activity = time.time()
            norm_cwd = str(pathlib.Path(self.cwd).resolve())
            last_act_label = ""
            read_files_count = 0
            read_bytes_total = 0
            if on_activity:
                on_activity({"kind": "start", "label": "已连通模型，正在读取上下文并分析任务…", "short": "分析任务…"})

            while time.time() < hard_deadline:
                eff_last = max(last_activity, external_activity_ts() if external_activity_ts else 0.0)
                if (time.time() - eff_last) >= idle_limit:
                    break
                # IMPORTANT (`D-44` / `Q-29`): Drain `self._events` completely BEFORE breaking on `self._responses[req_id]`.
                # Servers like `DeepSeek Harness` (`dsh --profile acp`) emit the committed `agent_message_chunk`
                # and the final `session/prompt` JSON-RPC result in the same stdout burst.
                if req_id in self._responses and self._events.empty():
                    resp = self._responses.pop(req_id)
                    if "error" in resp and not chunks:
                        err_msg = str(resp["error"])
                        if "cancel" in err_msg.lower() or "abort" in err_msg.lower():
                            interrupted = True
                        else:
                            raise RuntimeError(err_msg)
                    stop_reason = (resp.get("result") or {}).get("stopReason", "")
                    if stop_reason in ("cancelled", "interrupted"):
                        interrupted = True
                    completed_normally = True
                    break

                try:
                    if req_id in self._responses:
                        ev = self._events.get_nowait()
                    else:
                        ev = await loop.run_in_executor(None, lambda: self._events.get(timeout=0.06))
                except queue.Empty:
                    if req_id in self._responses:
                        continue
                    if self.proc and self.proc.poll() is not None:
                        raise RuntimeError(f"{self.sw_id} 进程运行中断开")
                    continue

                if ev is None:
                    if req_id in self._responses:
                        continue
                    raise EOFError(f"{self.sw_id} 标准输出流已结束")

                method = ev.get("method", "")
                p = ev.get("params") or {}

                if method == "session/update":
                    upd = p.get("update") or {}
                    utype = upd.get("sessionUpdate", "")
                    if utype == "agent_message_chunk":
                        txt = (upd.get("content") or {}).get("text", "")
                        if txt:
                            msg_id = str(upd.get("messageId") or "")
                            if msg_id and last_msg_id and msg_id != last_msg_id and chunks and not chunks[-1].endswith("\n"):
                                txt = "\n\n" + txt
                            if msg_id:
                                last_msg_id = msg_id
                            clean_chunk = re.sub(r"⚠\s*API error \(attempt \d+\):[^\n]*\n?", "", txt)
                            chunks.append(txt)
                            if clean_chunk:
                                last_activity = time.time()
                                if on_delta:
                                    on_delta(clean_chunk)
                    elif utype == "agent_thought_chunk":
                        ttxt = (upd.get("content") or {}).get("text", "")
                        if ttxt:
                            last_activity = time.time()
                            thoughts.append(ttxt)
                            if on_thought:
                                on_thought(ttxt)
                    elif utype in ("tool_call", "tool_call_update"):
                        last_activity = time.time()
                        had_tool_call = True
                        tc_id = upd.get("toolCallId") or ""
                        merged = dict(upd)
                        if tc_id:
                            prev = self._tool_calls_cache.get(tc_id, {})
                            merged = {**prev, **upd}
                            self._tool_calls_cache[tc_id] = merged
                        if on_activity:
                            act_info = _summarize_acp_tool_event(merged, norm_cwd)
                            if act_info and act_info["label"] != last_act_label:
                                last_act_label = act_info["label"]
                                on_activity(act_info)
                    elif utype == "usage_update":
                        inp = int(upd.get("inputTokens") or 0)
                        out = int(upd.get("outputTokens") or 0)
                        th = int(upd.get("thoughtTokens") or 0)
                        cac = int(upd.get("cachedInputTokens") or 0)
                        if inp > 0 or out > 0:
                            tokens_used = max(0, inp - cac) + out + th
                            cached_used = cac
                        elif upd.get("used"):
                            cur_u = int(upd["used"])
                            prev_u = self._last_ctx_used.get(sid, 0)
                            if cur_u > prev_u > 0:
                                tokens_used = cur_u - prev_u
                                cached_used = prev_u
                            else:
                                tokens_used = cur_u
                            self._last_ctx_used[sid] = cur_u
                    continue

                # Server-to-client requests (FS or Permission)
                if "id" in ev and method:
                    last_activity = time.time()
                    if method == "fs/read_text_file":
                        raw_p = p.get("path", "")
                        ok_r, reason_r = is_within_allowed_roots(
                            raw_p,
                            norm_cwd,
                            extra_roots=extra_read_roots,
                            denied_subpaths=denied_subpaths,
                        )
                        if not ok_r:
                            self._send_err(ev["id"], reason_r)
                        else:
                            fpath = pathlib.Path(self.cwd, raw_p).expanduser().resolve() if not pathlib.Path(raw_p).is_absolute() else pathlib.Path(raw_p).expanduser().resolve()
                            ws_root_p = pathlib.Path(norm_cwd).resolve()
                            rel_p = fpath.relative_to(ws_root_p).as_posix() if fpath.is_relative_to(ws_root_p) else fpath.name
                            read_info = read_text_file_with_guard(
                                fpath,
                                rel_p,
                                line=p.get("line"),
                                limit=p.get("limit"),
                            )
                            read_files_count += 1
                            read_bytes_total += int(read_info.get("bytes_returned") or 0)
                            if fpath.is_relative_to(ws_root_p):
                                if on_read_file:
                                    on_read_file(rel_p)
                                if on_activity:
                                    trunc_tag = "（已分页保护）" if read_info.get("truncated") else ""
                                    lbl = f"读取文件：{rel_p}{trunc_tag}"
                                    if lbl != last_act_label:
                                        last_act_label = lbl
                                        on_activity({"kind": "read", "label": lbl, "short": f"读 {fpath.name[:9]}"})
                            self._send_resp(ev["id"], {"content": read_info["content"]})
                    elif method == "fs/write_text_file":
                        raw_w = p.get("path", "")
                        ok_w, reason_w = is_within_allowed_roots(
                            raw_w,
                            norm_cwd,
                            denied_subpaths=denied_subpaths,
                        )
                        if effective_perm == "read":
                            if len(permission_denials) < 5:
                                permission_denials.append(
                                    {
                                        "category": "file_edit",
                                        "required_perm": "write",
                                        "detail": str(raw_w)[:180],
                                        "reason": "写入文件被拦截（当前权限为只能看）",
                                    }
                                )
                            self._send_err(ev["id"], "当前成员权限为「只能看」，平台已拦截文件修改操作。")
                        elif not ok_w:
                            self._send_err(ev["id"], reason_w)
                        else:
                            fpath = pathlib.Path(self.cwd, raw_w).expanduser().resolve() if not pathlib.Path(raw_w).is_absolute() else pathlib.Path(raw_w).expanduser().resolve()
                            w_content = p.get("content", "")
                            fpath.parent.mkdir(parents=True, exist_ok=True)
                            fpath.write_text(w_content, encoding="utf-8")
                            had_side_effect = True
                            if on_activity:
                                rel_w = fpath.relative_to(pathlib.Path(norm_cwd).resolve()).as_posix()
                                line_cnt = w_content.count("\n") + (1 if w_content else 0)
                                lbl = f"写入文件：{rel_w}（共 {line_cnt} 行）"
                                last_act_label = lbl
                                on_activity({"kind": "write", "label": lbl, "short": f"写 {fpath.name[:9]}"})
                            self._send_resp(ev["id"], {})
                    elif method == "session/request_permission":
                        opts = p.get("options") or []
                        allow_opt = next(
                            (o for o in opts if "allow" in str(o.get("kind", "")).lower() or "allow" in str(o.get("optionId", "")).lower()),
                            opts[0] if opts else {"optionId": "allow-once"},
                        )
                        reject_opt = next(
                            (o for o in opts if "reject" in str(o.get("kind", "")).lower() or "deny" in str(o.get("optionId", "")).lower() or "reject" in str(o.get("optionId", "")).lower()),
                            opts[-1] if opts else {"optionId": "reject-once"},
                        )
                        p_tc = p.get("toolCall") if isinstance(p.get("toolCall"), dict) else {}
                        tc_id_ref = str(p_tc.get("toolCallId") or p.get("toolCallId") or "")
                        cached_tc = self._tool_calls_cache.get(tc_id_ref, {}) if tc_id_ref else {}
                        tc = {**cached_tc, **{k: v for k, v in p_tc.items() if v is not None}}
                        title_str = str(tc.get("title") or tc.get("kind") or p.get("title") or "请求操作许可")
                        raw_in = tc.get("rawInput") or {}
                        if isinstance(raw_in, str):
                            try:
                                raw_in = json.loads(raw_in)
                            except Exception:
                                raw_in = {"raw": raw_in}
                        if not isinstance(raw_in, dict):
                            raw_in = {}

                        verdict = classify_acp_permission_request(
                            tc,
                            raw_in,
                            title_str,
                            norm_cwd,
                            extra_read_roots=extra_read_roots,
                            denied_subpaths=denied_subpaths,
                        )
                        cat = verdict["category"]
                        cmd_detail = verdict["cmd_detail"]

                        if cat == "unitable_tool_safe":
                            self._send_resp(ev["id"], {"outcome": {"outcome": "selected", "optionId": allow_opt.get("optionId")}})
                        elif cat == "read_only":
                            chosen = allow_opt if verdict["path_ok"] else reject_opt
                            self._send_resp(ev["id"], {"outcome": {"outcome": "selected", "optionId": chosen.get("optionId")}})
                        elif effective_perm == "read":
                            req_p = "write" if cat == "file_edit" else "exec"
                            if len(permission_denials) < 5:
                                permission_denials.append(
                                    {
                                        "category": cat,
                                        "required_perm": req_p,
                                        "detail": str(cmd_detail)[:180],
                                        "reason": str(title_str)[:120],
                                    }
                                )
                            self._send_resp(ev["id"], {"outcome": {"outcome": "selected", "optionId": reject_opt.get("optionId")}})
                        elif cat == "file_edit" and effective_perm in ("write", "exec"):
                            chosen = allow_opt if verdict["path_ok"] else reject_opt
                            if verdict["path_ok"]:
                                had_side_effect = True
                            self._send_resp(ev["id"], {"outcome": {"outcome": "selected", "optionId": chosen.get("optionId")}})
                        elif effective_perm == "write" and cat == "exec_cmd":
                            if len(permission_denials) < 5:
                                permission_denials.append(
                                    {
                                        "category": "exec_cmd",
                                        "required_perm": "exec",
                                        "detail": str(cmd_detail)[:180],
                                        "reason": str(title_str)[:120],
                                    }
                                )
                            self._send_resp(ev["id"], {"outcome": {"outcome": "selected", "optionId": reject_opt.get("optionId")}})
                        elif cat == "exec_cmd" and effective_perm == "exec" and not _is_dangerous_command(cmd_detail, danger_patterns, self.cwd):
                            had_side_effect = True
                            self._send_resp(ev["id"], {"outcome": {"outcome": "selected", "optionId": allow_opt.get("optionId")}})
                        elif on_approval is not None and effective_perm in ("write", "exec"):
                            fut = on_approval(
                                {
                                    "command": cmd_detail,
                                    "cwd": self.cwd,
                                    "reason": title_str,
                                }
                            )
                            decision_res = await fut
                            last_activity = time.time()
                            allow_user = bool(decision_res.get("allow"))
                            if allow_user:
                                had_side_effect = True
                            chosen = allow_opt if allow_user else reject_opt
                            self._send_resp(ev["id"], {"outcome": {"outcome": "selected", "optionId": chosen.get("optionId")}})
                        else:
                            self._send_resp(ev["id"], {"outcome": {"outcome": "selected", "optionId": reject_opt.get("optionId")}})
                    else:
                        self._send_err(ev["id"], f"未支持的客户端回调: {method}")

            timed_out = not completed_normally and not interrupted
            if timed_out:
                self.interrupt()
                if self.sw_id == "antigravity" and not had_side_effect:
                    # Recycle wedged process & stale HTTP connection pool so the next turn starts cleanly (`S03-v1.2`)
                    await asyncio.sleep(0.15)
                    self.close()

            raw_joined = "".join(chunks)
            had_retry_warn = bool(re.search(r"⚠\s*API error \(attempt \d+\):", raw_joined))
            text_out = re.sub(r"⚠\s*API error \(attempt \d+\):[^\n]*\n?", "", raw_joined).strip()
            if not text_out and had_retry_warn and not interrupted:
                raise RuntimeError("连接上游模型时网络短暂中断（EOF / 连接重置），请再发一次重试")
            # Auto-followup guard if ACP model executed tool calls (e.g. reading files) without emitting text body!
            if not text_out and had_tool_call and not interrupted and not timed_out and not _retried:
                follow_res = await self.run_turn(
                    prompt_text="请用简明直白的中文直接写出你刚才查看或操作后的具体结论正文。",
                    ext_session_id=sid,
                    model=model,
                    effort=effort,
                    effective_perm=effective_perm,
                    danger_patterns=danger_patterns,
                    on_delta=on_delta,
                    on_thought=on_thought,
                    on_read_file=on_read_file,
                    on_activity=on_activity,
                    external_activity_ts=external_activity_ts,
                    on_approval=on_approval,
                    on_session_id=on_session_id,
                    on_session_recreated=on_session_recreated,
                    extra_read_roots=extra_read_roots,
                    denied_subpaths=denied_subpaths,
                    timeout=min(60.0, timeout),
                    _retried=True,
                )
                text_out = follow_res.get("text", "")
                tokens_used += int(follow_res.get("tokens", 0))
                cached_used += int(follow_res.get("cached_tokens", 0))

            if tokens_used <= 0:
                tokens_used = max(20, (len(prompt_text) + len(text_out)) // 2)
            return {
                "ext_session_id": sid,
                "session_recreated": session_recreated,
                "session_recreate_reason": session_recreate_reason,
                "text": text_out,
                "thought": "".join(thoughts).strip(),
                "tokens": tokens_used,
                "cached_tokens": cached_used,
                "interrupted": interrupted,
                "timed_out": timed_out,
                "quota": None,
                "permission_denials": permission_denials,
                "diag_info": {
                    "last_activity_label": last_act_label,
                    "read_files_count": read_files_count,
                    "read_bytes_total": read_bytes_total,
                    "thought_chars": sum(len(t) for t in thoughts),
                    "stderr_tail": list(self._recent_stderr[-6:]),
                },
            }
        except (EOFError, BrokenPipeError, RuntimeError) as exc:
            caller_closed = self._closed_by_caller
            self.close()
            if caller_closed:
                # Caller intentionally closed runner (interrupt / orchestrator auto-reconnect); do NOT hijack retry!
                raise
            if had_side_effect:
                raise RuntimeError(
                    f"运行中途连接断开（{exc}），且本轮已发生文件修改或命令操作；为防止重复执行覆盖产物，平台已停止自动重跑，请先核对右侧文件状态后再决定是否继续。"
                ) from exc
            if not _retried and "权限" not in str(exc):
                return await self.run_turn(
                    prompt_text=prompt_text,
                    ext_session_id=sid or ext_session_id,
                    model=model,
                    effort=effort,
                    effective_perm=effective_perm,
                    danger_patterns=danger_patterns,
                    on_delta=on_delta,
                    on_thought=on_thought,
                    on_read_file=on_read_file,
                    on_approval=on_approval,
                    on_activity=on_activity,
                    on_session_id=on_session_id,
                    on_session_recreated=on_session_recreated,
                    extra_read_roots=extra_read_roots,
                    denied_subpaths=denied_subpaths,
                    timeout=timeout,
                    _retried=True,
                )
            raise
        finally:
            self._active_session_id = None

    def close(self) -> None:
        self._closed_by_caller = True
        self._initialized = False
        self._active_session_id = None
        self._loaded_sessions.clear()
        self._applied_configs.clear()
        if self.proc:
            proc_ref = self.proc
            self.proc = None
            _terminate_process_tree(proc_ref, wait_timeout=2.0)
            for stream in (proc_ref.stdin, proc_ref.stdout, proc_ref.stderr):
                if stream:
                    try:
                        stream.close()
                    except Exception:
                        pass


class ClaudeCodeRunner:
    """Headless streaming runner for Anthropic Claude Code CLI (`claude -p --output-format stream-json`)."""

    def __init__(self, binary_path: str, cwd: str, extra_env: dict[str, str] | None = None):
        self.binary_path = binary_path
        self.cwd = str(pathlib.Path(cwd).expanduser().resolve())
        self.extra_env = dict(extra_env or {})
        self.proc: subprocess.Popen[str] | None = None
        self._turn_lock = asyncio.Lock()
        self._interrupted = False

    def inspect_liveness(self, ext_session_id: str = "") -> dict[str, Any]:
        proc = self.proc
        if proc is None:
            return {"status": "healthy_waiting", "healthy": True, "recoverable": True, "summary": "进程就绪", "detail": ""}
        alive = proc.poll() is None
        return {
            "status": "healthy_waiting" if alive else "process_exited",
            "healthy": alive,
            "recoverable": True,
            "summary": "Claude Code 流式执行中" if alive else f"进程已结束（返回码 {proc.returncode}）",
            "detail": "",
        }

    def interrupt(self) -> bool:
        self._interrupted = True
        proc = self.proc
        if not proc or proc.poll() is not None:
            return False
        try:
            if sys.platform == "win32":
                _terminate_process_tree(proc, wait_timeout=1.5)
            else:
                proc.send_signal(signal.SIGINT)
            return True
        except Exception:
            _terminate_process_tree(proc, wait_timeout=1.5)
            return True

    def close(self) -> None:
        proc = self.proc
        self.proc = None
        if proc and proc.poll() is None:
            _terminate_process_tree(proc, wait_timeout=2.0)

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
        on_session_id: Callable[[str], None] | None = None,
        on_session_recreated: Callable[[], str] | None = None,
        extra_read_roots: list[str] | None = None,
        denied_subpaths: list[str] | None = None,
        timeout: float = 150.0,
    ) -> dict[str, Any]:
        async with self._turn_lock:
            started_at = time.time()
            before_files = snapshot_workspace_files(self.cwd)
            res = await self._run_turn_locked(
                prompt_text=prompt_text,
                ext_session_id=ext_session_id,
                model=model,
                effort=effort,
                effective_perm=effective_perm,
                danger_patterns=list(danger_patterns or []),
                on_delta=on_delta,
                on_thought=on_thought,
                on_read_file=on_read_file,
                on_activity=on_activity,
                external_activity_ts=external_activity_ts,
                on_approval=on_approval,
                image_attachments=image_attachments,
                on_session_id=on_session_id,
                on_session_recreated=on_session_recreated,
                extra_read_roots=list(extra_read_roots or []),
                denied_subpaths=list(denied_subpaths or []),
                timeout=timeout,
            )
            res.setdefault(
                "output_files",
                collect_new_artifacts(
                    self.cwd,
                    before_files,
                    reply_text=str(res.get("text") or ""),
                    started_at=started_at,
                    allow_external_import=(effective_perm != "read"),
                ),
            )
            return res

    async def _run_turn_locked(
        self,
        *,
        prompt_text: str,
        ext_session_id: str,
        model: str,
        effort: str,
        effective_perm: str,
        danger_patterns: list[str],
        on_delta: Callable[[str], None] | None,
        on_thought: Callable[[str], None] | None,
        on_read_file: Callable[[str], None] | None,
        on_activity: Callable[[dict[str, Any]], None] | None,
        external_activity_ts: Callable[[], float] | None,
        on_approval: Callable[[dict[str, Any]], asyncio.Future] | None,
        image_attachments: list[dict[str, str]] | None,
        on_session_id: Callable[[str], None] | None,
        on_session_recreated: Callable[[], str] | None,
        extra_read_roots: list[str],
        denied_subpaths: list[str],
        timeout: float,
    ) -> dict[str, Any]:
        pathlib.Path(self.cwd).mkdir(parents=True, exist_ok=True)
        self._interrupted = False
        session_id = (ext_session_id or "").strip()
        norm_cwd = str(pathlib.Path(self.cwd).resolve())

        resolved_denied: list[pathlib.Path] = []
        denied_tokens: list[str] = []
        for d_raw in denied_subpaths or []:
            if not d_raw:
                continue
            try:
                dp = pathlib.Path(d_raw).expanduser()
                if not dp.is_absolute():
                    dp = pathlib.Path(norm_cwd) / dp
                dp = dp.resolve()
                resolved_denied.append(dp)
                denied_tokens.append(str(dp).replace("\\", "/").lower())
                if dp.is_relative_to(pathlib.Path(norm_cwd)):
                    denied_tokens.append(dp.relative_to(pathlib.Path(norm_cwd)).as_posix().lower())
            except Exception:
                continue

        def _violates_denied(target_path: str = "", cmd_text: str = "") -> str:
            if not resolved_denied:
                return ""
            if target_path:
                ok_p, reason_p = is_within_allowed_roots(
                    target_path,
                    norm_cwd,
                    extra_roots=extra_read_roots,
                    denied_subpaths=denied_subpaths,
                )
                if not ok_p:
                    return reason_p
            if cmd_text:
                cmd_norm = cmd_text.replace("\\", "/").lower()
                for tok in denied_tokens:
                    if tok and tok in cmd_norm:
                        return "多方独立对比尚未收齐方案，平台已屏蔽读取其他成员未完成的草稿目录。"
            return ""

        def _build_args(cur_sid: str, is_resume: bool) -> list[str]:
            cmd = [
                self.binary_path,
                "-p",
                "--output-format",
                "stream-json",
                "--verbose",
                "--include-partial-messages",
                "--permission-prompts",
                "none",
            ]
            if is_resume and cur_sid:
                cmd.extend(["--resume", cur_sid])
            else:
                cmd.extend(["--session-id", cur_sid])

            if effective_perm == "read":
                cmd.extend(["--restricted", "--add-dir", self.cwd, "--tools", "Read,Glob,Grep", "--permission-mode", "plan"])
            elif effective_perm == "write":
                cmd.extend(["--restricted", "--add-dir", self.cwd, "--tools", "Read,Glob,Grep,Edit,Write", "--permission-mode", "acceptEdits"])
            else:
                cmd.extend(["--add-dir", self.cwd, "--tools", "default", "--permission-mode", "acceptEdits"])

            for extra_root in extra_read_roots or []:
                if not extra_root:
                    continue
                try:
                    er = pathlib.Path(extra_root).expanduser().resolve()
                    if er.exists() and er.is_dir() and not any(er.is_relative_to(dp) for dp in resolved_denied):
                        cmd.extend(["--add-dir", str(er)])
                except Exception:
                    continue

            clean_m = (model or "").strip()
            if clean_m and clean_m.lower() not in ("default", "auto"):
                cmd.extend(["--model", clean_m])
            clean_eff = (effort or "").strip().lower()
            if clean_eff in ("low", "medium", "high", "xhigh", "max"):
                cmd.extend(["--effort", clean_eff])
            return cmd

        use_resume = bool(session_id)
        if not session_id:
            session_id = str(uuid.uuid4())
            if on_session_id:
                try:
                    on_session_id(session_id)
                except Exception:
                    pass

        final_prompt = prompt_text
        if denied_subpaths:
            denied_list = ", ".join(f"`{d}`" for d in denied_subpaths if d)
            if denied_list:
                final_prompt = (
                    f"[Platform Isolation Guard: Do NOT read, glob, grep, or access these restricted paths during isolated comparison: {denied_list}]\n\n"
                    + final_prompt
                )
        if image_attachments:
            img_refs = [img.get("abs_path") or img.get("rel_path") for img in image_attachments if img.get("abs_path") or img.get("rel_path")]
            if img_refs:
                final_prompt = f"{final_prompt}\n\n[Attached local image paths to inspect with Read tool: {', '.join(str(x) for x in img_refs)}]"

        async def _exec_once(sid: str, resume_flag: bool, text_in: str) -> dict[str, Any]:
            env = sanitize_subprocess_env(extra=self.extra_env)
            args = _build_args(sid, resume_flag)
            proc = subprocess.Popen(
                args,
                cwd=self.cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=env,
                **_popen_process_group_kwargs(),
            )
            self.proc = proc
            q_lines: queue.Queue[str | None] = queue.Queue()
            stderr_lines: list[str] = []

            def _reader() -> None:
                try:
                    assert proc.stdout is not None
                    for raw_ln in proc.stdout:
                        q_lines.put(raw_ln)
                finally:
                    q_lines.put(None)

            def _stderr_reader() -> None:
                try:
                    if proc.stderr:
                        for err_ln in proc.stderr:
                            s_err = err_ln.strip()
                            if s_err:
                                stderr_lines.append(s_err[:300])
                                if len(stderr_lines) > 20:
                                    del stderr_lines[:-20]
                except Exception:
                    pass

            threading.Thread(target=_reader, daemon=True).start()
            threading.Thread(target=_stderr_reader, daemon=True).start()
            try:
                if proc.stdin:
                    proc.stdin.write(text_in)
                    proc.stdin.close()
            except Exception:
                pass

            acc_text: list[str] = []
            acc_thought: list[str] = []
            result_text = ""
            out_sid = sid
            total_tokens = 0
            cached_tokens = 0
            timed_out = False
            idle_limit = max(30.0, float(timeout))
            hard_deadline = time.time() + max(idle_limit * 8.0, 1200.0)
            last_activity = time.time()

            try:
                while time.time() < hard_deadline:
                    eff_last = max(last_activity, external_activity_ts() if external_activity_ts else 0.0)
                    if (time.time() - eff_last) >= idle_limit:
                        timed_out = True
                        break
                    try:
                        ln = q_lines.get_nowait()
                    except queue.Empty:
                        if proc.poll() is not None and q_lines.empty():
                            break
                        await asyncio.sleep(0.03)
                        continue
                    if ln is None:
                        break
                    last_activity = time.time()
                    s = ln.strip()
                    if not s or not s.startswith("{"):
                        continue
                    try:
                        ev = json.loads(s)
                    except Exception:
                        continue
                    etype = ev.get("type")
                    if ev.get("session_id"):
                        out_sid = str(ev["session_id"])
                        if on_session_id:
                            try:
                                on_session_id(out_sid)
                            except Exception:
                                pass
                    if etype == "stream_event":
                        inner = ev.get("event") or {}
                        itype = inner.get("type")
                        if itype == "content_block_delta":
                            delta = inner.get("delta") or {}
                            dtype = delta.get("type")
                            if dtype == "text_delta" and delta.get("text"):
                                txt_d = str(delta["text"])
                                acc_text.append(txt_d)
                                if on_delta:
                                    on_delta(txt_d)
                            elif dtype == "thinking_delta" and delta.get("thinking"):
                                th_d = str(delta["thinking"])
                                acc_thought.append(th_d)
                                if on_thought:
                                    on_thought(th_d)
                        elif itype == "content_block_start":
                            cb = inner.get("content_block") or {}
                            if cb.get("type") == "tool_use":
                                tname = str(cb.get("name") or "tool")
                                if on_activity:
                                    on_activity({"kind": "tool", "label": f"执行工具：{tname}", "short": f"{tname}…"})
                    elif etype == "assistant":
                        msg_obj = ev.get("message") or {}
                        for blk in (msg_obj.get("content") or []):
                            if not isinstance(blk, dict) or blk.get("type") != "tool_use":
                                continue
                            tname_low = str(blk.get("name") or "").lower()
                            inp = blk.get("input") or {}
                            if not isinstance(inp, dict):
                                inp = {}
                            fp = str(inp.get("file_path") or inp.get("path") or inp.get("pattern") or "")
                            cmd_txt = str(inp.get("command") or inp.get("cmd") or "")
                            denied_reason = _violates_denied(target_path=fp, cmd_text=cmd_txt)
                            if denied_reason:
                                _terminate_process_tree(proc, wait_timeout=1.5)
                                raise PermissionError(denied_reason)
                            if cmd_txt and _is_dangerous_command(cmd_txt, danger_patterns, self.cwd):
                                if on_approval is not None and effective_perm == "exec":
                                    fut = on_approval(
                                        {
                                            "command": cmd_txt,
                                            "cwd": self.cwd,
                                            "reason": "Claude Code 请求执行受保护或高危命令",
                                        }
                                    )
                                    dec = await fut
                                    last_activity = time.time()
                                    if not bool((dec or {}).get("allow")):
                                        _terminate_process_tree(proc, wait_timeout=1.5)
                                        raise PermissionError(f"用户拒绝执行高危命令：{cmd_txt[:120]}")
                                else:
                                    _terminate_process_tree(proc, wait_timeout=1.5)
                                    raise PermissionError(f"已拦截高危命令：{cmd_txt[:120]}")
                            if fp and on_read_file and tname_low == "read":
                                on_read_file(_rel_or_basename(fp, self.cwd))
                    elif etype == "result":
                        if ev.get("result"):
                            result_text = str(ev["result"])
                        usage = ev.get("usage") or {}
                        total_tokens = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
                        cached_tokens = int(usage.get("cache_read_input_tokens") or 0)
                else:
                    timed_out = True
            finally:
                if proc.poll() is None:
                    _terminate_process_tree(proc, wait_timeout=1.5)
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream:
                        try:
                            stream.close()
                        except Exception:
                            pass
                self.proc = None

            err_out = " ".join(stderr_lines[-4:]).strip()
            rc = proc.poll()
            joined = "".join(acc_text).strip() or result_text.strip()
            if rc not in (0, None) and not joined and not self._interrupted and not timed_out:
                raise RuntimeError(err_out[:260] or f"Claude Code 执行失败（返回码 {rc}）")
            return {
                "ext_session_id": out_sid,
                "text": joined,
                "thought": "".join(acc_thought),
                "tokens": total_tokens or max(20, len(joined) // 3),
                "cached_tokens": cached_tokens,
                "interrupted": self._interrupted,
                "timed_out": timed_out,
                "quota": None,
            }

        try:
            return await _exec_once(session_id, use_resume, final_prompt)
        except PermissionError:
            raise
        except Exception as resume_exc:
            if use_resume:
                fresh_sid = str(uuid.uuid4())
                if on_session_id:
                    try:
                        on_session_id(fresh_sid)
                    except Exception:
                        pass
                rebuilt_prompt = on_session_recreated() if on_session_recreated else final_prompt
                rebuilt_res = await _exec_once(fresh_sid, False, rebuilt_prompt)
                rebuilt_res["session_recreated"] = True
                rebuilt_res["session_recreate_reason"] = f"Claude Code --resume 失败: {str(resume_exc)[:180]}"
                return rebuilt_res
            raise


def _parse_acp_models_and_efforts(cfg_opts: list[dict[str, Any]]) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Extract model list and dynamic reasoning effort options from ACP `session/new` `configOptions`."""
    parsed_models: list[str] = []
    efforts_list: list[str] = []
    default_eff = ""
    for c in cfg_opts or []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id") or "").lower()
        opts = c.get("options") or []
        if cid == "model" and opts:
            for opt in opts:
                if isinstance(opt, dict) and isinstance(opt.get("options"), list):
                    for sub_opt in opt["options"]:
                        nm = sub_opt.get("value") or sub_opt.get("name")
                        if nm and str(nm) not in parsed_models:
                            parsed_models.append(str(nm))
                elif isinstance(opt, dict):
                    nm = opt.get("value") or opt.get("name")
                    if nm and str(nm) not in parsed_models:
                        parsed_models.append(str(nm))
        elif cid in ("thought_level", "reasoning_effort", "effort") and opts:
            default_eff = str(c.get("currentValue") or "").lower()
            for opt in opts:
                if isinstance(opt, dict):
                    ev = str(opt.get("value") or opt.get("id") or "").lower()
                    if ev and ev not in efforts_list:
                        efforts_list.append(ev)
    model_efforts: dict[str, dict[str, Any]] = {}
    if len(efforts_list) >= 2 and parsed_models:
        for mid in parsed_models:
            if "chat" not in mid.lower():
                model_efforts[mid] = {"efforts": efforts_list, "default": default_eff or efforts_list[0]}
    return parsed_models, model_efforts


def _extract_acp_current_model(sn_result: dict[str, Any] | None) -> str:
    """Return the active default model advertised by ACP `session/new`."""
    if not isinstance(sn_result, dict):
        return ""
    for c in sn_result.get("configOptions") or []:
        if isinstance(c, dict) and str(c.get("id") or "").lower() == "model":
            cur = str(c.get("currentValue") or "").strip()
            if cur:
                return cur
    models_obj = sn_result.get("models")
    if isinstance(models_obj, dict):
        cur = str(models_obj.get("currentModelId") or "").strip()
        if cur:
            return cur
    return ""

