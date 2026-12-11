"""Cross-platform single-instance lock for a UniTable data directory.

Prevents two server processes (for example an older background process and a newly
started process) from writing to the same SQLite database or polling the same
WeChat OpenClaw channel concurrently.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
import time
from typing import Any

try:
    import fcntl
except Exception:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore

_IN_PROCESS_LOCK_GUARD = threading.Lock()
_IN_PROCESS_HELD_PATHS: set[pathlib.Path] = set()


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class DataDirLockError(RuntimeError):
    """Raised when another live UniTable process already owns the target data directory."""


class DataDirLock:
    """Exclusive PID lock file stored at `<data_dir>/.server.lock`."""

    def __init__(self, data_dir: pathlib.Path, *, host: str = "127.0.0.1", port: int = 8768):
        self.data_dir = pathlib.Path(data_dir).expanduser().resolve()
        self.lock_path = self.data_dir / ".server.lock"
        self.host = host
        self.port = int(port)
        self._fp: Any = None
        self._acquired = False

    def _read_existing_info(self) -> dict[str, Any]:
        if not self.lock_path.exists():
            return {}
        try:
            raw = self.lock_path.read_text(encoding="utf-8").strip()
            data = json.loads(raw) if raw else {}
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def acquire(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with _IN_PROCESS_LOCK_GUARD:
            if self.lock_path in _IN_PROCESS_HELD_PATHS:
                info = self._read_existing_info()
                old_pid = info.get("pid") or os.getpid()
                old_port = info.get("port") or "未知"
                raise DataDirLockError(
                    f"数据目录 {self.data_dir} 已被另一个正在运行的 UniTable 实例占用（PID={old_pid}，端口={old_port}）。"
                )
        fp = open(self.lock_path, "a+", encoding="utf-8")
        try:
            if fcntl is not None:
                try:
                    fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    info = self._read_existing_info()
                    old_pid = info.get("pid") or "未知"
                    old_port = info.get("port") or "未知"
                    old_code = info.get("code_dir") or ""
                    detail = f"（PID={old_pid}，端口={old_port}" + (f"，目录={old_code}" if old_code else "") + "）"
                    raise DataDirLockError(
                        f"数据目录 {self.data_dir} 已被另一个正在运行的 UniTable 实例占用{detail}。"
                        f"请先停止旧进程，或改用不同的 --data-dir 启动，避免多实例同时抢占数据库与微信通道。"
                    ) from exc
            else:
                info = self._read_existing_info()
                old_pid = int(info.get("pid") or 0)
                if old_pid and old_pid != os.getpid() and _pid_is_alive(old_pid):
                    old_port = info.get("port") or "未知"
                    raise DataDirLockError(
                        f"数据目录 {self.data_dir} 已被另一个正在运行的 UniTable 实例占用（PID={old_pid}，端口={old_port}）。"
                    )

            payload = {
                "pid": os.getpid(),
                "host": self.host,
                "port": self.port,
                "code_dir": str(pathlib.Path(__file__).resolve().parent.parent),
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "platform": sys.platform,
            }
            fp.seek(0)
            fp.truncate()
            fp.write(json.dumps(payload, ensure_ascii=False, indent=2))
            fp.flush()
            self._fp = fp
            self._acquired = True
            with _IN_PROCESS_LOCK_GUARD:
                _IN_PROCESS_HELD_PATHS.add(self.lock_path)
        except Exception:
            try:
                fp.close()
            except Exception:
                pass
            raise

    def update_port(self, bound_port: int) -> None:
        self.port = int(bound_port)
        if not self._acquired or not self._fp:
            return
        try:
            payload = {
                "pid": os.getpid(),
                "host": self.host,
                "port": self.port,
                "code_dir": str(pathlib.Path(__file__).resolve().parent.parent),
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "platform": sys.platform,
            }
            self._fp.seek(0)
            self._fp.truncate()
            self._fp.write(json.dumps(payload, ensure_ascii=False, indent=2))
            self._fp.flush()
        except Exception:
            pass

    def release(self) -> None:
        if not self._acquired:
            return
        self._acquired = False
        with _IN_PROCESS_LOCK_GUARD:
            _IN_PROCESS_HELD_PATHS.discard(self.lock_path)
        fp = self._fp
        self._fp = None
        if fp is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fp.close()
            except Exception:
                pass
        try:
            info = self._read_existing_info()
            if int(info.get("pid") or 0) == os.getpid():
                self.lock_path.unlink(missing_ok=True)
        except Exception:
            pass
