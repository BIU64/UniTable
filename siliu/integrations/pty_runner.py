"""Interactive PTY terminal runner for CLI tools without a non-interactive JSON/ACP mode (`S16-v0.2`).

Used for tools such as `@bytedance/doubao-cli` (`doubao`) that require a real pseudo-terminal.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
import re
import select
import signal
import subprocess
import sys
import time
from typing import Any, Callable

try:
    import pty as _pty  # type: ignore[import-not-found]
except ImportError:  # Windows does not provide POSIX `pty`
    _pty = None

try:
    import termios as _termios  # noqa: F401
except ImportError:
    _termios = None

try:
    import fcntl as _fcntl  # noqa: F401
except ImportError:
    _fcntl = None

from .artifacts import collect_new_artifacts, snapshot_workspace_files

_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-9;?]*[A-Za-z]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])|\r"
)


def strip_ansi(raw: str) -> str:
    """Remove ANSI escape codes, OSC sequences, and carriage returns from PTY output."""
    cleaned = _ANSI_ESCAPE_RE.sub("", raw or "")
    # Collapse excessive blank lines
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned


class PtyInteractiveRunner:
    """Runs an interactive CLI inside a local pseudo-terminal and extracts clean text replies."""

    def __init__(
        self,
        sw_id: str,
        cmd: list[str],
        cwd: str,
        *,
        extra_env: dict[str, str] | None = None,
        idle_settle_sec: float = 1.4,
    ):
        self.sw_id = sw_id
        self.cmd = list(cmd)
        self.cwd = str(pathlib.Path(cwd).expanduser().resolve())
        self.extra_env = dict(extra_env or {})
        self.idle_settle_sec = idle_settle_sec
        self._proc: subprocess.Popen[bytes] | None = None
        self._master_fd: int | None = None
        self._interrupted = False

    def _ensure_started(self) -> None:
        if _pty is None or sys.platform == "win32":
            raise RuntimeError(
                "当前 Windows 系统不支持 POSIX 交互式终端（PTY）模式；请在设置中改用桌面端聊天框连接或标准模型接口。"
            )
        if self._proc is not None and self._proc.poll() is None and self._master_fd is not None:
            return
        self.close()
        pathlib.Path(self.cwd).mkdir(parents=True, exist_ok=True)
        master_fd, slave_fd = _pty.openpty()
        env = {**os.environ, "TERM": "xterm-256color", "NO_COLOR": "1", **self.extra_env}
        try:
            proc = subprocess.Popen(
                self.cmd,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=self.cwd,
                env=env,
                close_fds=True,
                start_new_session=True,
            )
        except Exception:
            os.close(master_fd)
            os.close(slave_fd)
            raise
        os.close(slave_fd)
        if hasattr(os, "set_blocking"):
            os.set_blocking(master_fd, False)
        self._proc = proc
        self._master_fd = master_fd
        # Drain initial welcome banner briefly
        self._drain_available(max_wait=0.45)

    def _drain_available(self, max_wait: float = 0.25) -> str:
        if self._master_fd is None:
            return ""
        chunks: list[bytes] = []
        deadline = time.monotonic() + max_wait
        while time.monotonic() < deadline:
            rlist, _, _ = select.select([self._master_fd], [], [], 0.08)
            if not rlist:
                break
            try:
                data = os.read(self._master_fd, 8192)
                if not data:
                    break
                chunks.append(data)
            except BlockingIOError:
                break
            except OSError:
                break
        return strip_ansi(b"".join(chunks).decode("utf-8", errors="replace"))

    def inspect_liveness(self, ext_session_id: str = "") -> dict[str, Any]:
        if _pty is None or sys.platform == "win32":
            return {
                "status": "unsupported_os",
                "healthy": False,
                "recoverable": False,
                "summary": "当前系统不支持 PTY 交互式终端模式",
                "detail": "POSIX pty module is unavailable on Windows",
                "runner_alive": False,
                "session_ready": False,
                "reason": "当前系统不支持 PTY 交互式终端模式",
            }
        alive = self._proc is not None and self._proc.poll() is None
        return {
            "status": "healthy_waiting" if alive else "process_exited",
            "healthy": alive,
            "recoverable": not alive,
            "summary": "运行中 · 终端进程正常存活" if alive else "终端会话尚未启动或已退出",
            "detail": "",
            "runner_alive": alive,
            "session_ready": alive,
            "reason": "" if alive else "终端会话尚未启动或已退出",
        }

    def interrupt(self) -> bool:
        self._interrupted = True
        if self._proc is not None and self._proc.poll() is None:
            try:
                if hasattr(os, "killpg") and hasattr(os, "getpgid"):
                    os.killpg(os.getpgid(self._proc.pid), signal.SIGINT)
                else:
                    self._proc.terminate()
                return True
            except Exception:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
        return True

    def close(self) -> None:
        fd = self._master_fd
        self._master_fd = None
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1)
                except Exception:
                    pass
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def _run_turn_blocking(
        self,
        *,
        prompt_text: str,
        on_delta: Callable[[str], None] | None,
        on_activity: Callable[[dict[str, Any]], None] | None,
        timeout_sec: float = 120.0,
        allow_external_import: bool = True,
    ) -> dict[str, Any]:
        self._interrupted = False
        started_at = time.time()
        before_files = snapshot_workspace_files(self.cwd)

        self._ensure_started()
        assert self._master_fd is not None
        self._drain_available(max_wait=0.15)

        if on_activity:
            on_activity({"kind": "think", "label": "已向后台终端发送消息，等待回复…", "short": "等待回复…"})

        # Collapse multiline prompt safely so single-line REPLs receive one coherent turn
        single_line_prompt = re.sub(r"\r?\n+", "  ", prompt_text.strip())
        os.write(self._master_fd, (single_line_prompt + "\n").encode("utf-8"))

        raw_accum = bytearray()
        emitted_clean_len = 0
        last_rx_ts = time.monotonic()
        got_content = False
        deadline = time.monotonic() + timeout_sec

        while time.monotonic() < deadline:
            if self._interrupted:
                break
            rlist, _, _ = select.select([self._master_fd], [], [], 0.15)
            if rlist:
                try:
                    chunk = os.read(self._master_fd, 8192)
                except BlockingIOError:
                    chunk = b""
                except OSError:
                    break
                if not chunk:
                    break
                raw_accum.extend(chunk)
                last_rx_ts = time.monotonic()
                cleaned = strip_ansi(raw_accum.decode("utf-8", errors="replace"))
                # Strip echoed prompt prefix if present
                if cleaned.lstrip().startswith(single_line_prompt):
                    cleaned = cleaned.lstrip()[len(single_line_prompt) :].lstrip("\n ")
                # Strip trailing REPL prompt glyph (`> `, `>>> `) when streaming
                cleaned_body = re.sub(r"(?:\n|^)[❯>$%]+\s*$", "", cleaned).strip()
                if len(cleaned_body) > emitted_clean_len:
                    delta = cleaned_body[emitted_clean_len:]
                    emitted_clean_len = len(cleaned_body)
                    got_content = True
                    if on_delta and delta:
                        on_delta(delta)
            else:
                if self._proc is not None and self._proc.poll() is not None:
                    break
                if got_content and (time.monotonic() - last_rx_ts) >= self.idle_settle_sec:
                    break

        final_clean = strip_ansi(raw_accum.decode("utf-8", errors="replace"))
        if final_clean.lstrip().startswith(single_line_prompt):
            final_clean = final_clean.lstrip()[len(single_line_prompt) :].lstrip("\n ")
        final_clean = re.sub(r"(?:\n|^)[❯>$%]+\s*$", "", final_clean).strip()

        new_files = collect_new_artifacts(
            self.cwd,
            before_files,
            reply_text=final_clean,
            started_at=started_at,
            output_subdir=self.sw_id,
            allow_external_import=allow_external_import,
        )
        return {
            "ext_session_id": f"pty-{self.sw_id}",
            "text": final_clean,
            "thought": "",
            "tokens": max(20, (len(prompt_text) + len(final_clean)) // 3),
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
        timeout: float = 120.0,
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
                timeout_sec=float(timeout or 120.0),
                allow_external_import=(effective_perm != "read"),
            ),
        )
