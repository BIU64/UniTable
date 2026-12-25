"""Workspace File Lock, Snapshot Backup, Unified Diff, Rollback & Public Log Manager (Branch C V5.0)."""

from __future__ import annotations

import asyncio
import base64
import difflib
import hashlib
import json
import os
import pathlib
import re
import shutil
import tempfile
import time
import urllib.parse
from typing import Any

from .db import UniTableDB, now_hm
from .toolkit import sync_workspace_toolkit

IGNORED_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".unitable_data",
    "dist",
    "build",
}
MAX_SNAPSHOT_FILE_BYTES = 512 * 1024


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "-", (name or "group").strip()).strip("-")
    return cleaned[:48] or "group"


def make_unified_diff(rel_path: str, before: str | None, after: str | None) -> str:
    old_lines = (before or "").splitlines(keepends=True)
    new_lines = (after or "").splitlines(keepends=True)
    diff = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"修改前/{rel_path}",
        tofile=f"修改后/{rel_path}",
        lineterm="",
    )
    return "\n".join(ln.rstrip("\r\n") for ln in diff)


class WorkspaceManager:
    """Manages per-folder single-writer lock, pre-write backups, diffs, stale-read tracking, and .unitable public log."""

    def __init__(self, db: UniTableDB):
        self.db = db
        self._locks: dict[str, asyncio.Lock] = {}
        self._holders: dict[str, dict[str, str]] = {}
        self._waiters: dict[str, list[dict[str, str]]] = {}
        self._last_modified_by: dict[tuple[str, str], dict[str, Any]] = {}

    def _norm_folder(self, folder_path: str) -> str:
        return str(pathlib.Path(folder_path).expanduser().resolve())

    def get_lock_status(self, folder_path: str) -> dict[str, Any]:
        if not folder_path:
            return {"holder": None, "waiters": []}
        key = self._norm_folder(folder_path)
        return {
            "holder": self._holders.get(key),
            "waiters": list(self._waiters.get(key, [])),
        }

    async def acquire_write_lock(
        self,
        folder_path: str,
        member_id: str,
        member_name: str,
        on_waiting_cb=None,
    ) -> None:
        key = self._norm_folder(folder_path)
        lock = self._locks.setdefault(key, asyncio.Lock())
        waiter_info = {"member_id": member_id, "member_name": member_name}
        added_waiter = False
        try:
            if lock.locked():
                self._waiters.setdefault(key, []).append(waiter_info)
                added_waiter = True
                if on_waiting_cb:
                    holder = self._holders.get(key)
                    cb_res = on_waiting_cb(holder)
                    if asyncio.iscoroutine(cb_res):
                        await cb_res
            await lock.acquire()
        finally:
            if added_waiter and key in self._waiters:
                self._waiters[key] = [w for w in self._waiters[key] if w["member_id"] != member_id]
        self._holders[key] = {"member_id": member_id, "member_name": member_name}

    def release_write_lock(self, folder_path: str, member_id: str) -> None:
        key = self._norm_folder(folder_path)
        holder = self._holders.get(key)
        if holder and holder.get("member_id") == member_id:
            self._holders.pop(key, None)
            lock = self._locks.get(key)
            if lock and lock.locked():
                lock.release()

    # -------------------- Public Log (.unitable/群聊记录-<组名>.md + .gitignore) --------------------
    def public_log_rel_path(self, group_name: str) -> str:
        return f".unitable/群聊记录-{sanitize_filename(group_name)}.md"

    def ensure_public_log(self, folder_path: str, group_name: str, goal: str = "") -> pathlib.Path:
        root = pathlib.Path(folder_path).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        unitable_dir = root / ".unitable"
        unitable_dir.mkdir(parents=True, exist_ok=True)

        # Ensure .unitable/ is in .gitignore (D-26)
        gitignore = root / ".gitignore"
        try:
            existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
            lines = [ln.strip() for ln in existing.splitlines()]
            if ".unitable/" not in lines and ".unitable" not in lines:
                prefix = "" if (not existing or existing.endswith("\n")) else "\n"
                gitignore.write_text(existing + f"{prefix}.unitable/\n", encoding="utf-8")
        except Exception:
            pass

        log_path = root / self.public_log_rel_path(group_name)
        if not log_path.exists():
            header = (
                f"# 协作组群聊公共记录：{group_name}\n\n"
                f"> 本文件由平台自动追加记录，供组内成员按 `## #编号` 查阅历史原文。\n"
                f"> 本协作组主目标：{goal or '待确认'}\n\n---\n\n"
            )
            log_path.write_text(header, encoding="utf-8")
        try:
            sync_workspace_toolkit(str(root), prefs=self.db.get_current_preferences())
        except Exception:
            pass
        return log_path

    def append_public_log(
        self,
        folder_path: str,
        group_name: str,
        msg_no: int,
        sender_name: str,
        sender_role: str,
        time_str: str,
        text: str,
        brief: dict[str, Any] | None = None,
    ) -> str:
        log_path = self.ensure_public_log(folder_path, group_name)
        role_part = f"（{sender_role}）" if sender_role else ""
        entry_lines = [f"## #{msg_no} {sender_name}{role_part} · {time_str}", "", (text or "").strip()]
        if brief:
            entry_lines.extend(
                [
                    "",
                    "### 附：群主任务简报",
                    f"- 任务：{brief.get('task', '')}",
                    f"- 验收标准：{brief.get('criteria', '')}",
                    f"- 注意事项：{brief.get('notes', '')}",
                ]
            )
            for q in brief.get("quotes", []):
                entry_lines.append(f"- 关键原话（#{q.get('msgNo')} {q.get('speaker', '')}）：「{q.get('text', '')}」")
        entry_lines.extend(["", "---", ""])
        with log_path.open("a", encoding="utf-8") as f:
            f.write("\n".join(entry_lines))
        return self.public_log_rel_path(group_name)

    # -------------------- Workspace Scanning & Snapshots --------------------
    def capture_workspace_state(self, folder_path: str) -> dict[str, tuple[float, str]]:
        """Capture {rel_path: (mtime, text_content)} for text files in folder_path (excluding .unitable/ and ignored dirs)."""
        root = pathlib.Path(folder_path).expanduser().resolve()
        if not root.exists():
            return {}
        state: dict[str, tuple[float, str]] = {}
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                d for d in dirnames if d not in IGNORED_DIRS and d != ".unitable" and not d.startswith(".git")
            ]
            for fn in filenames:
                if fn in {".DS_Store", ".gitignore"}:
                    continue
                full = pathlib.Path(dirpath) / fn
                try:
                    if full.is_symlink():
                        resolved_sym = full.resolve()
                        if not resolved_sym.is_relative_to(root):
                            continue
                    st = full.stat()
                    if st.st_size > MAX_SNAPSHOT_FILE_BYTES:
                        continue
                    content = full.read_text(encoding="utf-8")
                    rel = full.relative_to(root).as_posix()
                    state[rel] = (st.st_mtime, content)
                except (UnicodeDecodeError, OSError):
                    continue
        return state

    def record_turn_changes(
        self,
        *,
        group_id: str,
        folder_path: str,
        before_state: dict[str, tuple[float, str]],
        member_id: str,
        member_name: str,
        msg_no: int,
        external_interleaved: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Compare workspace after a member turn against before_state, store snapshots & return changed file items."""
        after_state = self.capture_workspace_state(folder_path)
        changed: list[dict[str, Any]] = []
        norm_root = self._norm_folder(folder_path)
        all_paths = sorted(set(before_state.keys()) | set(after_state.keys()))

        for rel in all_paths:
            b_tup = before_state.get(rel)
            a_tup = after_state.get(rel)
            b_text = b_tup[1] if b_tup else None
            a_text = a_tup[1] if a_tup else None
            if b_text == a_text:
                continue
            if b_text is None and a_text is not None:
                action = "added"
            elif b_text is not None and a_text is None:
                action = "deleted"
            else:
                action = "modified"

            conflict_text = (external_interleaved or {}).get(rel)
            diff_str = make_unified_diff(rel, b_text, a_text)
            snap = self.db.add_file_snapshot(
                {
                    "group_id": group_id,
                    "rel_path": rel,
                    "member_id": member_id,
                    "member_name": member_name,
                    "msg_no": msg_no,
                    "action_type": action,
                    "before_content": b_text,
                    "after_content": a_text,
                    "diff_text": diff_str,
                    "conflict_content": conflict_text,
                    "time_str": now_hm(),
                }
            )
            self._last_modified_by[(norm_root, rel)] = {
                "by_id": member_id,
                "by_name": member_name,
                "ts": time.time(),
                "msg_no": msg_no,
            }
            changed.append(snap)
        return changed

    def record_external_edit(self, group_id: str, folder_path: str, rel_path: str, before_text: str | None, after_text: str | None) -> dict[str, Any]:
        """Record an edit made directly by the user / outside editor (S03 Ch 4.2)."""
        norm_root = self._norm_folder(folder_path)
        diff_str = make_unified_diff(rel_path, before_text, after_text)
        snap = self.db.add_file_snapshot(
            {
                "group_id": group_id,
                "rel_path": rel_path,
                "member_id": "user",
                "member_name": "我（外部编辑）",
                "msg_no": 0,
                "action_type": "modified" if before_text is not None else "added",
                "before_content": before_text,
                "after_content": after_text,
                "diff_text": diff_str,
                "time_str": now_hm(),
            }
        )
        self._last_modified_by[(norm_root, rel_path)] = {
            "by_id": "user",
            "by_name": "你",
            "ts": time.time(),
            "msg_no": 0,
        }
        return snap

    def mark_member_read_files(self, member_id: str, rel_paths: list[str]) -> None:
        m = self.db.get_member(member_id)
        if not m:
            return
        rf = dict(m.get("read_files") or {})
        now = time.time()
        for rp in rel_paths:
            rf[rp] = now
        self.db.update_member(member_id, {"read_files": rf})

    def get_stale_file_reminders(self, folder_path: str, member: dict[str, Any]) -> list[str]:
        """Return reminders for files read earlier by `member` that were subsequently modified by someone else."""
        if not folder_path:
            return []
        norm_root = self._norm_folder(folder_path)
        read_map: dict[str, float] = member.get("read_files") or {}
        reminders: list[str] = []
        for rel_path, last_read_ts in read_map.items():
            mod = self._last_modified_by.get((norm_root, rel_path))
            if mod and mod["ts"] > last_read_ts and mod["by_id"] != member["id"]:
                reminders.append(f"`{rel_path}` 在你上次读取后已被 {mod['by_name']} 修改过，请先重新读取最新内容再处理。")
        return reminders

    # -------------------- Restore & Undo-Decision Rollback --------------------
    def restore_snapshot(self, group_id: str, snapshot_id: str, force: bool = False) -> dict[str, Any]:
        snap = self.db.get_file_snapshot(snapshot_id)
        group = self.db.get_group(group_id)
        if not snap or not group:
            return {"ok": False, "error": "未找到对应的文件修改备份"}

        rel_path = snap["rel_path"]
        later = [
            s
            for s in self.db.list_file_snapshots(group_id, rel_path)
            if s["created_at"] > snap["created_at"] and s["id"] != snapshot_id
        ]
        if later and not force:
            return {
                "ok": False,
                "needs_confirm": True,
                "later_changes": [
                    {"id": s["id"], "member_name": s["member_name"], "msg_no": s["msg_no"], "time_str": s["time_str"]}
                    for s in later
                ],
                "message": f"{rel_path} 在这次备份之后又被修改过 {len(later)} 次，恢复后会覆盖这些后续改动，是否继续恢复？",
            }

        root = pathlib.Path(group["folder_path"]).expanduser().resolve()
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root):
            return {"ok": False, "error": "文件路径超出项目文件夹范围"}

        cur_text = target.read_text(encoding="utf-8") if target.exists() else None
        before_content = snap["before_content"]
        if before_content is None:
            if target.exists():
                target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(before_content, encoding="utf-8")

        restored_snap = self.db.add_file_snapshot(
            {
                "group_id": group_id,
                "rel_path": rel_path,
                "member_id": "user",
                "member_name": "恢复修改前版本",
                "msg_no": snap["msg_no"],
                "action_type": "restored",
                "before_content": cur_text,
                "after_content": before_content,
                "diff_text": make_unified_diff(rel_path, cur_text, before_content),
                "time_str": now_hm(),
            }
        )
        norm_root = self._norm_folder(group["folder_path"])
        self._last_modified_by[(norm_root, rel_path)] = {
            "by_id": "user",
            "by_name": "恢复修改前版本",
            "ts": time.time(),
            "msg_no": snap["msg_no"],
        }
        return {"ok": True, "rel_path": rel_path, "snapshot": restored_snap}

    def rollback_files_after_decision(
        self, group_id: str, decision_msg_no: int, selected_rel_paths: list[str]
    ) -> list[str]:
        """Rollback each selected file to its `before_content` of the earliest change after `decision_msg_no` (S03 Ch 8)."""
        group = self.db.get_group(group_id)
        if not group:
            return []
        snaps = self.db.list_snapshots_after_msg(group_id, decision_msg_no)
        earliest_by_path: dict[str, dict[str, Any]] = {}
        for s in snaps:
            rp = s["rel_path"]
            if rp in selected_rel_paths and rp not in earliest_by_path:
                earliest_by_path[rp] = s

        root = pathlib.Path(group["folder_path"]).expanduser().resolve()
        norm_root = self._norm_folder(group["folder_path"])
        rolled_back: list[str] = []
        for rp, snap in earliest_by_path.items():
            target = (root / rp).resolve()
            if not target.is_relative_to(root):
                continue
            cur_text = target.read_text(encoding="utf-8") if target.exists() else None
            before_text = snap["before_content"]
            if before_text is None:
                if target.exists():
                    target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(before_text, encoding="utf-8")
            self.db.add_file_snapshot(
                {
                    "group_id": group_id,
                    "rel_path": rp,
                    "member_id": "user",
                    "member_name": "撤回决定回滚",
                    "msg_no": decision_msg_no,
                    "action_type": "restored",
                    "before_content": cur_text,
                    "after_content": before_text,
                    "diff_text": make_unified_diff(rp, cur_text, before_text),
                    "time_str": now_hm(),
                }
            )
            self._last_modified_by[(norm_root, rp)] = {
                "by_id": "user",
                "by_name": "撤回决定回滚",
                "ts": time.time(),
                "msg_no": decision_msg_no,
            }
            rolled_back.append(rp)
        return rolled_back

    # -------------------- Directory Tree & File Reading (U-15) --------------------
    def list_workspace_files_and_tree(self, group_id: str) -> dict[str, Any]:
        group = self.db.get_group(group_id)
        if not group:
            return {"folder_path": "", "tree": [], "group_files": [], "lock": {"holder": None, "waiters": []}}
        folder_path = group["folder_path"]
        root = pathlib.Path(folder_path).expanduser().resolve()
        self.ensure_public_log(folder_path, group["name"], group["goal"])

        snaps = self.db.list_file_snapshots(group_id)
        latest_snap_by_path: dict[str, dict[str, Any]] = {}
        for s in snaps:
            if s["rel_path"] not in latest_snap_by_path:
                latest_snap_by_path[s["rel_path"]] = s

        # Check stale status across group members
        stale_paths: set[str] = set()
        norm_root = self._norm_folder(folder_path)
        for m in group.get("members", []):
            for rp, r_ts in (m.get("read_files") or {}).items():
                mod = self._last_modified_by.get((norm_root, rp))
                if mod and mod["ts"] > r_ts and mod["by_id"] != m["id"]:
                    stale_paths.add(rp)

        def build_nodes(dir_path: pathlib.Path, depth: int = 0) -> list[dict[str, Any]]:
            if depth > 5 or not dir_path.exists():
                return []
            entries = sorted(dir_path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            nodes: list[dict[str, Any]] = []
            for entry in entries:
                if entry.name in IGNORED_DIRS or entry.name == ".DS_Store":
                    continue
                rel = entry.relative_to(root).as_posix()
                if entry.is_dir():
                    children = build_nodes(entry, depth + 1)
                    nodes.append(
                        {
                            "type": "dir",
                            "name": entry.name,
                            "rel_path": rel,
                            "children": children,
                        }
                    )
                else:
                    ls = latest_snap_by_path.get(rel)
                    badge = ""
                    by_who = ""
                    if ls:
                        badge = (
                            "新增"
                            if ls["action_type"] == "added"
                            else ("已恢复" if ls["action_type"] == "restored" else "已修改")
                        )
                        by_who = ls["member_name"]
                    nodes.append(
                        {
                            "type": "file",
                            "name": entry.name,
                            "rel_path": rel,
                            "badge": badge,
                            "by_who": by_who,
                            "stale": rel in stale_paths,
                            "snapshot_id": ls["id"] if ls else "",
                        }
                    )
            return nodes

        pub_rel = self.public_log_rel_path(group["name"])
        group_files: list[dict[str, Any]] = [
            {
                "rel_path": pub_rel,
                "is_public_log": True,
                "badge": "公共记录",
                "member_name": "平台自动维护",
                "msg_no": 0,
                "time_str": now_hm(),
                "snapshot_id": "",
            }
        ]
        seen = {pub_rel}
        for s in snaps:
            rp = s["rel_path"]
            if rp in seen:
                continue
            seen.add(rp)
            group_files.append(
                {
                    "rel_path": rp,
                    "is_public_log": False,
                    "badge": "新增" if s["action_type"] == "added" else ("已恢复" if s["action_type"] == "restored" else "已修改"),
                    "member_name": s["member_name"],
                    "msg_no": s["msg_no"],
                    "time_str": s["time_str"],
                    "snapshot_id": s["id"],
                    "stale": rp in stale_paths,
                }
            )
        for dlv in group.get("deliverables") or []:
            rp_d = str(dlv.get("rel_path") or "").strip()
            if not rp_d or rp_d in seen:
                continue
            cand_p = (root / rp_d).resolve()
            if not cand_p.is_relative_to(root) or not cand_p.exists() or not cand_p.is_file():
                continue
            seen.add(rp_d)
            group_files.append(
                {
                    "rel_path": rp_d,
                    "is_public_log": False,
                    "badge": "生成文件" if rp_d.startswith("outputs/") else "新增",
                    "member_name": str(dlv.get("author") or "自动取回"),
                    "msg_no": int(dlv.get("msg_no") or 0),
                    "time_str": str(dlv.get("updated_at") or now_hm()),
                    "snapshot_id": "",
                    "stale": False,
                }
            )
        outputs_dir = root / "outputs"
        if outputs_dir.exists() and outputs_dir.is_dir():
            for out_f in sorted(outputs_dir.rglob("*")):
                if not out_f.is_file() or out_f.name.startswith("."):
                    continue
                rel_o = out_f.relative_to(root).as_posix()
                if rel_o in seen:
                    continue
                seen.add(rel_o)
                group_files.append(
                    {
                        "rel_path": rel_o,
                        "is_public_log": False,
                        "badge": "生成文件",
                        "member_name": "自动取回",
                        "msg_no": 0,
                        "time_str": now_hm(),
                        "snapshot_id": "",
                        "stale": False,
                    }
                )

        return {
            "folder_path": str(root),
            "is_default_folder": group["is_default_folder"],
            "tree": build_nodes(root),
            "group_files": group_files,
            "lock": self.get_lock_status(folder_path),
            "isolated_copies": self.inspect_isolated_copies(group_id, _group_obj=group),
        }

    def read_workspace_file(self, group_id: str, rel_path: str) -> dict[str, Any]:
        group = self.db.get_group(group_id)
        if not group:
            return {"ok": False, "error": "未找到协作组"}
        root = pathlib.Path(group["folder_path"]).expanduser().resolve()
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root):
            return {"ok": False, "error": "路径超出项目文件夹范围"}
        content = ""
        exists = target.exists() and target.is_file()
        size_bytes = 0
        ext = target.suffix.lower()
        if ext in {".mp4", ".webm", ".mov", ".m4v"}:
            media_kind = "video"
        elif ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}:
            media_kind = "image"
        elif ext in {".mp3", ".wav", ".m4a", ".ogg"}:
            media_kind = "audio"
        elif ext == ".pdf":
            media_kind = "pdf"
        else:
            media_kind = "text"

        if exists:
            try:
                size_bytes = target.stat().st_size
            except OSError:
                size_bytes = 0
            if media_kind == "text":
                try:
                    content = target.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    media_kind = "binary"
                    content = "（二进制文件，可直接点击上方打开所在目录查看）"
            elif ext == ".svg":
                try:
                    content = target.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    content = ""
        snaps = self.db.list_file_snapshots(group_id, rel_path)
        latest = snaps[0] if snaps else None
        raw_url = f"/api/groups/{urllib.parse.quote(group_id)}/raw-file?path={urllib.parse.quote(rel_path)}"
        norm_rel = str(rel_path or "").replace("\\", "/").lstrip("/")
        is_readonly = bool(group.get("archived")) or norm_rel == ".unitable" or norm_rel.startswith(".unitable/")
        content_sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest() if (exists and media_kind == "text") else ""
        return {
            "ok": True,
            "rel_path": rel_path,
            "exists": exists,
            "media_kind": media_kind,
            "size_bytes": size_bytes,
            "raw_url": raw_url,
            "content": content,
            "content_sha256": content_sha256,
            "is_readonly": is_readonly,
            "latest_snapshot": latest,
            "history": [
                {
                    "id": s["id"],
                    "member_name": s["member_name"],
                    "msg_no": s["msg_no"],
                    "action_type": s["action_type"],
                    "time_str": s["time_str"],
                    "diff_text": s["diff_text"],
                    "has_conflict": bool(s.get("conflict_content")),
                    "conflict_content": s.get("conflict_content"),
                }
                for s in snaps[:15]
            ],
        }

    def write_workspace_markdown_file(
        self,
        group_id: str,
        rel_path: str,
        content: str,
        *,
        expected_sha256: str = "",
        force: bool = False,
        merge_recent_user_snapshot: bool = False,
    ) -> dict[str, Any]:
        """Save user edits to a workspace Markdown file with pre-write snapshot and conflict check (S13 Y-11 / D-52)."""
        group = self.db.get_group(group_id)
        if not group:
            return {"ok": False, "error": "未找到协作组"}
        if group.get("archived"):
            return {"ok": False, "error": "已归档协作组当前为只读状态，无法保存修改。"}
        folder_path = str(group.get("folder_path") or "").strip()
        if not folder_path:
            return {"ok": False, "error": "当前协作组未绑定项目文件夹。"}

        raw_rel = str(rel_path or "").strip().replace("\\", "/")
        while raw_rel.startswith("./"):
            raw_rel = raw_rel[2:]
        raw_rel = raw_rel.lstrip("/")
        if not raw_rel:
            return {"ok": False, "error": "文件路径不能为空。"}

        root = pathlib.Path(folder_path).expanduser().resolve()
        target = (root / raw_rel).resolve()
        if not target.is_relative_to(root):
            return {"ok": False, "error": "文件路径超出项目文件夹范围。"}
        norm_rel = target.relative_to(root).as_posix()
        if norm_rel == ".unitable" or norm_rel.startswith(".unitable/"):
            return {"ok": False, "error": "平台自动维护的群聊记录与内部文件为只读，不能直接编辑。"}
        if target.suffix.lower() != ".md":
            return {"ok": False, "error": "当前仅支持直接编辑 Markdown（.md）文档。"}
        if target.exists() and target.is_dir():
            return {"ok": False, "error": "目标路径是文件夹，无法作为文档保存。"}

        cur_text: str | None = None
        cur_sha256 = ""
        if target.exists():
            try:
                cur_text = target.read_text(encoding="utf-8")
                cur_sha256 = hashlib.sha256(cur_text.encode("utf-8")).hexdigest()
            except UnicodeDecodeError:
                return {"ok": False, "error": "该文件不是有效的 UTF-8 文本，无法直接编辑。"}
            except OSError as exc:
                return {"ok": False, "error": f"读取原文件失败：{exc}"}

        if expected_sha256 and cur_sha256 != expected_sha256 and not force:
            return {
                "ok": False,
                "needs_confirm": True,
                "conflict": True,
                "rel_path": norm_rel,
                "current_sha256": cur_sha256,
                "current_content": cur_text if cur_text is not None else "",
                "message": f"{norm_rel} 在你编辑期间已被外部或群内成员更新。你可以选择覆盖保存，或先放弃修改重新读取最新内容。",
            }

        next_text = str(content if content is not None else "")
        if cur_text is not None and cur_text == next_text:
            return {
                "ok": True,
                "unchanged": True,
                "rel_path": norm_rel,
                "file": self.read_workspace_file(group_id, norm_rel),
            }

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(next_text, encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"保存文件失败：{exc}"}

        snap = None
        if merge_recent_user_snapshot:
            recent_snaps = self.db.list_file_snapshots(group_id, norm_rel)
            if recent_snaps:
                latest_snap = recent_snaps[0]
                if (
                    latest_snap.get("member_id") == "user"
                    and (time.time() - float(latest_snap.get("created_at") or 0.0)) <= 300.0
                ):
                    merged_diff = make_unified_diff(norm_rel, latest_snap.get("before_content"), next_text)
                    snap = self.db.update_file_snapshot(
                        str(latest_snap["id"]),
                        after_content=next_text,
                        diff_text=merged_diff,
                        time_str=now_hm(),
                    )
        if snap is None:
            diff_str = make_unified_diff(norm_rel, cur_text, next_text)
            snap = self.db.add_file_snapshot(
                {
                    "group_id": group_id,
                    "rel_path": norm_rel,
                    "member_id": "user",
                    "member_name": "我（工作台编辑）",
                    "msg_no": 0,
                    "action_type": "modified" if cur_text is not None else "added",
                    "before_content": cur_text,
                    "after_content": next_text,
                    "diff_text": diff_str,
                    "time_str": now_hm(),
                }
            )
        norm_root = self._norm_folder(folder_path)
        self._last_modified_by[(norm_root, norm_rel)] = {
            "by_id": "user",
            "by_name": "你",
            "ts": time.time(),
            "msg_no": 0,
        }
        return {
            "ok": True,
            "unchanged": False,
            "rel_path": norm_rel,
            "snapshot": snap,
            "file": self.read_workspace_file(group_id, norm_rel),
        }


    # -------------------- Phase-2: Multi-Writer Isolated Workspaces & 3-Way Merge (D-34) --------------------
    def _copy_paths(self, main_folder: str, member_id: str, member_name: str) -> tuple[pathlib.Path, pathlib.Path]:
        root = pathlib.Path(main_folder).expanduser().resolve()
        root_str = str(root)
        # Keep isolated copies outside dot-directories so CLI tools (glob/rg/dsh/codex) never skip or flag hidden paths!
        if any(seg in root_str for seg in ("/tmp/", "/var/folders/")):
            copies_root = root.parent / "isolated_copies"
        else:
            copies_root = pathlib.Path.home() / "Documents" / "UniTable-Workspaces" / "Isolated-Copies"
        copies_root.mkdir(parents=True, exist_ok=True)
        tag = hashlib.sha1(root_str.encode("utf-8")).hexdigest()[:6]
        key = f"{sanitize_filename(member_name)}-{member_id[-4:]}-{tag}"
        return copies_root / key, copies_root / f"{key}.base.json"

    def _load_base_map(self, base_json_path: pathlib.Path) -> dict[str, str]:
        if not base_json_path.exists():
            return {}
        try:
            return json.loads(base_json_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_base_map(self, base_json_path: pathlib.Path, data: dict[str, str]) -> None:
        base_json_path.parent.mkdir(parents=True, exist_ok=True)
        base_json_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _sync_public_log_into_copy(self, main_folder: str, group_name: str, copy_dir: pathlib.Path) -> None:
        main_log = pathlib.Path(main_folder).expanduser().resolve() / self.public_log_rel_path(group_name)
        if main_log.exists():
            dst_log = copy_dir / self.public_log_rel_path(group_name)
            dst_log.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(main_log, dst_log)

    def ensure_member_workspace(self, group: dict[str, Any], member: dict[str, Any]) -> str:
        """Return effective working directory for `member` (shared main folder vs Phase-2 isolated copy)."""
        main_folder = str(pathlib.Path(group["folder_path"]).expanduser().resolve())
        cur_prefs = self.db.get_current_preferences()
        try:
            sync_workspace_toolkit(main_folder, prefs=cur_prefs)
        except Exception:
            pass
        if member.get("workspace_mode") != "isolated" or member.get("perm") not in ("write", "exec"):
            return main_folder

        copy_dir, base_file = self._copy_paths(main_folder, member["id"], member["name"])
        main_state = {rp: tup[1] for rp, tup in self.capture_workspace_state(main_folder).items()}

        if not copy_dir.exists() or not base_file.exists():
            copy_dir.mkdir(parents=True, exist_ok=True)
            for rel, txt in main_state.items():
                dst = copy_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(txt, encoding="utf-8")
            self._save_base_map(base_file, main_state)
        else:
            # Auto fast-forward files untouched in the copy when main has newer merged changes
            base_map = self._load_base_map(base_file)
            copy_state = {rp: tup[1] for rp, tup in self.capture_workspace_state(str(copy_dir)).items()}
            changed_base = False
            for rel, m_txt in main_state.items():
                b_txt = base_map.get(rel)
                c_txt = copy_state.get(rel)
                if c_txt == b_txt and m_txt != b_txt:
                    dst = copy_dir / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_text(m_txt, encoding="utf-8")
                    base_map[rel] = m_txt
                    changed_base = True
            if changed_base:
                self._save_base_map(base_file, base_map)

        self._sync_public_log_into_copy(main_folder, group["name"], copy_dir)
        try:
            sync_workspace_toolkit(str(copy_dir), prefs=cur_prefs)
        except Exception:
            pass
        if member.get("isolated_path") != str(copy_dir):
            self.db.update_member(member["id"], {"isolated_path": str(copy_dir)})
        return str(copy_dir)

    def inspect_isolated_copies(self, group_id: str, _group_obj: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Inspect all isolated member workspaces in `group_id` and compute 3-way diff & conflict status."""
        group = _group_obj or self.db.get_group(group_id)
        if not group:
            return []
        main_folder = str(pathlib.Path(group["folder_path"]).expanduser().resolve())
        main_map = {rp: tup[1] for rp, tup in self.capture_workspace_state(main_folder).items()}
        reports: list[dict[str, Any]] = []

        for m in group.get("members", []):
            is_iso_mode = m.get("workspace_mode") == "isolated"
            copy_dir, base_file = self._copy_paths(main_folder, m["id"], m["name"])
            if not copy_dir.exists():
                if is_iso_mode:
                    reports.append(
                        {
                            "member_id": m["id"],
                            "member_name": m["name"],
                            "role_title": m.get("role_title") or "",
                            "copy_path": str(copy_dir),
                            "is_legacy_unmerged": False,
                            "files": [],
                            "clean_count": 0,
                            "conflict_count": 0,
                        }
                    )
                continue

            base_map = self._load_base_map(base_file)
            copy_map = {rp: tup[1] for rp, tup in self.capture_workspace_state(str(copy_dir)).items()}
            all_rels = sorted(set(base_map.keys()) | set(copy_map.keys()))
            file_items: list[dict[str, Any]] = []
            clean_cnt = 0
            conflict_cnt = 0

            for rel in all_rels:
                b_txt = base_map.get(rel)
                c_txt = copy_map.get(rel)
                m_txt = main_map.get(rel)
                if c_txt == b_txt or c_txt == m_txt:
                    continue
                action = "added" if b_txt is None else ("deleted" if c_txt is None else "modified")
                is_conflict = m_txt != b_txt and m_txt != c_txt
                if is_conflict:
                    conflict_cnt += 1
                else:
                    clean_cnt += 1
                file_items.append(
                    {
                        "rel_path": rel,
                        "action": action,
                        "status": "conflict" if is_conflict else "clean",
                        "diff_vs_main": make_unified_diff(rel, m_txt, c_txt),
                        "diff_vs_base": make_unified_diff(rel, b_txt, c_txt),
                    }
                )

            if not is_iso_mode and (clean_cnt + conflict_cnt) == 0:
                continue

            reports.append(
                {
                    "member_id": m["id"],
                    "member_name": m["name"],
                    "role_title": m.get("role_title") or "",
                    "copy_path": str(copy_dir),
                    "is_legacy_unmerged": not is_iso_mode,
                    "files": file_items,
                    "clean_count": clean_cnt,
                    "conflict_count": conflict_cnt,
                }
            )
        return reports

    def merge_isolated_copy(
        self,
        group_id: str,
        member_id: str,
        *,
        rel_paths: list[str] | None = None,
        resolution: str = "only_clean",
        msg_no: int = 0,
    ) -> dict[str, Any]:
        """
        Merge or resolve changes from a member's isolated copy (`D-34`):
        - `resolution == "only_clean"`: merge all clean files; leave conflicting files untouched and return conflict list.
        - `resolution == "take_copy"`: apply copy's version to main even on conflict (saving pre-merge snapshot first!).
        - `resolution == "keep_main"`: discard copy's edits on target files and reset copy + base to main's version.
        - `resolution == "sync_from_main"`: fast-forward/reset entire copy to match main.
        """
        group = self.db.get_group(group_id)
        member = self.db.get_member(member_id)
        if not group or not member:
            return {"ok": False, "error": "未找到协作组或成员"}

        main_root = pathlib.Path(group["folder_path"]).expanduser().resolve()
        norm_root = self._norm_folder(str(main_root))
        copy_dir, base_file = self._copy_paths(str(main_root), member["id"], member["name"])
        main_map = {rp: tup[1] for rp, tup in self.capture_workspace_state(str(main_root)).items()}

        if resolution == "sync_from_main":
            if copy_dir.exists():
                shutil.rmtree(copy_dir)
            copy_dir.mkdir(parents=True, exist_ok=True)
            for rel, txt in main_map.items():
                dst = copy_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(txt, encoding="utf-8")
            self._save_base_map(base_file, main_map)
            self._sync_public_log_into_copy(str(main_root), group["name"], copy_dir)
            return {"ok": True, "merged": [], "discarded": [], "skipped_conflicts": []}

        if not copy_dir.exists():
            return {"ok": False, "error": "该成员尚无独立工作副本目录"}

        base_map = self._load_base_map(base_file)
        copy_map = {rp: tup[1] for rp, tup in self.capture_workspace_state(str(copy_dir)).items()}
        candidates = sorted(set(rel_paths) if rel_paths else (set(base_map.keys()) | set(copy_map.keys())))

        merged: list[str] = []
        discarded: list[str] = []
        skipped_conflicts: list[str] = []

        for rel in candidates:
            b_txt = base_map.get(rel)
            c_txt = copy_map.get(rel)
            m_txt = main_map.get(rel)
            if c_txt == b_txt or (c_txt == m_txt and resolution != "keep_main"):
                if c_txt == m_txt and m_txt is not None:
                    base_map[rel] = m_txt
                continue

            is_conflict = m_txt != b_txt and m_txt != c_txt
            if resolution == "keep_main":
                c_target = (copy_dir / rel).resolve()
                if not c_target.is_relative_to(copy_dir.resolve()):
                    continue
                if m_txt is None:
                    if c_target.exists():
                        c_target.unlink()
                    base_map.pop(rel, None)
                else:
                    c_target.parent.mkdir(parents=True, exist_ok=True)
                    c_target.write_text(m_txt, encoding="utf-8")
                    base_map[rel] = m_txt
                discarded.append(rel)
                continue

            if is_conflict and resolution == "only_clean":
                skipped_conflicts.append(rel)
                continue

            # Safe write into main folder with automatic pre-merge snapshot!
            m_target = (main_root / rel).resolve()
            if not m_target.is_relative_to(main_root):
                continue
            action = "added" if m_txt is None else ("deleted" if c_txt is None else "modified")
            if c_txt is None:
                if m_target.exists():
                    m_target.unlink()
                base_map.pop(rel, None)
            else:
                m_target.parent.mkdir(parents=True, exist_ok=True)
                m_target.write_text(c_txt, encoding="utf-8")
                base_map[rel] = c_txt

            self.db.add_file_snapshot(
                {
                    "group_id": group_id,
                    "rel_path": rel,
                    "member_id": member["id"],
                    "member_name": f"{member['name']}（副本合并）",
                    "msg_no": msg_no,
                    "action_type": action,
                    "before_content": m_txt,
                    "after_content": c_txt,
                    "diff_text": make_unified_diff(rel, m_txt, c_txt),
                    "conflict_content": m_txt if is_conflict else None,
                    "time_str": now_hm(),
                }
            )
            self._last_modified_by[(norm_root, rel)] = {
                "by_id": member["id"],
                "by_name": member["name"],
                "ts": time.time(),
                "msg_no": msg_no,
            }
            merged.append(rel)

        self._save_base_map(base_file, base_map)
        return {
            "ok": True,
            "merged": merged,
            "discarded": discarded,
            "skipped_conflicts": skipped_conflicts,
        }


    def save_uploaded_attachments_with_meta(self, group_id: str, raw_files: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Save user-selected/pasted/dropped files & images into `<folder_path>/attachments/` (`P-06`, `D-44`)."""
        import mimetypes

        group = self.db.get_group(group_id)
        if not group:
            return []
        main_root = pathlib.Path(group["folder_path"]).expanduser().resolve()
        att_dir = main_root / "attachments"
        att_dir.mkdir(parents=True, exist_ok=True)
        saved_items: list[dict[str, Any]] = []

        for item in raw_files:
            if not isinstance(item, dict):
                continue
            orig_name = os.path.basename(str(item.get("name") or "attachment.bin")).strip()
            safe_name = re.sub(r'[\\/:*?"<>|]+', "_", orig_name).strip(". ") or "attachment.bin"
            if safe_name in (".", ".."):
                safe_name = "attachment.bin"
            # Support BOTH `content_b64` (frontend) and `content_base64` (legacy tests) — fixes 0-byte bug (`D-44`)!
            b64 = str(item.get("content_b64") or item.get("content_base64") or "")
            if "," in b64 and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1]
            try:
                raw_bytes = base64.b64decode(b64) if b64 else b""
            except Exception:
                raw_bytes = b""
            if len(raw_bytes) > 20 * 1024 * 1024:
                continue  # cap individual attachment at 20 MB
            target = (att_dir / safe_name).resolve()
            if not target.is_relative_to(att_dir.resolve()):
                continue
            if target.exists() and target.read_bytes() != raw_bytes:
                stem, suf = target.stem, target.suffix
                idx = 2
                while (att_dir / f"{stem}-{idx}{suf}").exists():
                    idx += 1
                target = att_dir / f"{stem}-{idx}{suf}"
            target.write_bytes(raw_bytes)
            rel_path = target.relative_to(main_root).as_posix()

            # Mirror into any existing isolated copies so isolated writers can read the attachment too!
            for m in group.get("members", []):
                if m.get("workspace_mode") == "isolated":
                    c_dir, _ = self._copy_paths(str(main_root), m["id"], m["name"])
                    if c_dir.exists():
                        c_dst = c_dir / rel_path
                        c_dst.parent.mkdir(parents=True, exist_ok=True)
                        c_dst.write_bytes(raw_bytes)

            guessed_mime, _ = mimetypes.guess_type(target.name)
            mime_str = str(item.get("mime_type") or guessed_mime or "application/octet-stream")
            is_img = mime_str.startswith("image/") or target.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
            saved_items.append(
                {
                    "rel_path": rel_path,
                    "name": target.name,
                    "size_bytes": len(raw_bytes),
                    "mime_type": mime_str,
                    "is_image": is_img,
                }
            )
        return saved_items

    def save_uploaded_attachments(self, group_id: str, raw_files: list[dict[str, Any]]) -> list[str]:
        """Backwards-compatible wrapper returning relative paths (`['attachments/foo.png', ...]`)."""
        return [x["rel_path"] for x in self.save_uploaded_attachments_with_meta(group_id, raw_files)]

    def save_butler_attachments(self, raw_files: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Save pasted/dropped files & images for Global Butler into `<data_dir>/butler_attachments/` (`D-44`)."""
        import mimetypes

        att_dir = (self.db.data_dir / "butler_attachments").resolve()
        att_dir.mkdir(parents=True, exist_ok=True)
        saved_items: list[dict[str, Any]] = []
        for item in raw_files:
            if not isinstance(item, dict):
                continue
            orig_name = os.path.basename(str(item.get("name") or "attachment.bin")).strip()
            safe_name = re.sub(r'[\\/:*?"<>|]+', "_", orig_name).strip(". ") or "attachment.bin"
            if safe_name in (".", ".."):
                safe_name = "attachment.bin"
            b64 = str(item.get("content_b64") or item.get("content_base64") or "")
            if "," in b64 and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1]
            try:
                raw_bytes = base64.b64decode(b64) if b64 else b""
            except Exception:
                raw_bytes = b""
            if len(raw_bytes) > 20 * 1024 * 1024:
                continue
            target = (att_dir / safe_name).resolve()
            if not target.is_relative_to(att_dir.resolve()):
                continue
            if target.exists() and target.read_bytes() != raw_bytes:
                stem, suf = target.stem, target.suffix
                idx = 2
                while (att_dir / f"{stem}-{idx}{suf}").exists():
                    idx += 1
                target = att_dir / f"{stem}-{idx}{suf}"
            target.write_bytes(raw_bytes)
            guessed_mime, _ = mimetypes.guess_type(target.name)
            mime_str = str(item.get("mime_type") or guessed_mime or "application/octet-stream")
            is_img = mime_str.startswith("image/") or target.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
            saved_items.append(
                {
                    "rel_path": f"butler_attachments/{target.name}",
                    "name": target.name,
                    "abs_path": str(target),
                    "size_bytes": len(raw_bytes),
                    "mime_type": mime_str,
                    "is_image": is_img,
                }
            )
        return saved_items

    @staticmethod
    def normalize_local_file_path(raw: str) -> pathlib.Path | None:
        """Decode a `file://` URI or local OS path (with optional quotes / shell escapes) into a Path."""
        s = str(raw or "").strip()
        if not s:
            return None
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
            s = s[1:-1].strip()
        if not s:
            return None
        low = s.lower()
        if low.startswith("file://"):
            parsed = urllib.parse.urlparse(s)
            if parsed.scheme.lower() != "file":
                return None
            if parsed.netloc and parsed.netloc.lower() not in ("", "localhost"):
                return None
            decoded = urllib.parse.unquote(parsed.path or "")
            # Windows file:///C:/path -> C:/path
            if re.match(r"^/[A-Za-z]:[\\/]", decoded):
                decoded = decoded[1:]
            if not decoded:
                return None
            s = decoded
        else:
            # Unescape macOS/Linux terminal backslash-escaped spaces/specials if path doesn't exist raw
            if "\\" in s and not re.match(r"^[A-Za-z]:\\", s):
                unesc = re.sub(r"\\([ ()'\"&;,$\[\]])", r"\1", s)
                if unesc != s:
                    cand_raw = pathlib.Path(s).expanduser()
                    cand_unesc = pathlib.Path(unesc).expanduser()
                    if not cand_raw.exists() and cand_unesc.exists():
                        s = unesc
        is_abs_like = s.startswith("/") or s.startswith("~/") or bool(re.match(r"^[A-Za-z]:[\\/]", s))
        if not is_abs_like:
            return None
        try:
            return pathlib.Path(s).expanduser().resolve()
        except Exception:
            return None

    @staticmethod
    def is_sensitive_import_path(resolved: pathlib.Path) -> bool:
        """Block importing private keys, credentials, or system secrets via drag-drop/paste path import."""
        home = pathlib.Path.home().resolve()
        sensitive_dirs = (
            home / ".ssh",
            home / ".gnupg",
            home / ".aws",
            home / ".kube",
            home / ".docker",
            home / ".config" / "gh",
            home / "Library" / "Keychains",
            pathlib.Path("/etc"),
            pathlib.Path("/private/etc"),
            pathlib.Path("/var/db"),
            pathlib.Path("/System"),
        )
        for sdir in sensitive_dirs:
            try:
                sdir_res = sdir.resolve()
            except Exception:
                sdir_res = sdir
            if resolved == sdir_res or resolved.is_relative_to(sdir_res):
                return True
        name_low = resolved.name.lower()
        if name_low in {
            ".env",
            ".env.local",
            ".env.production",
            ".env.development",
            ".npmrc",
            ".netrc",
            ".pypirc",
            "id_rsa",
            "id_ed25519",
            "id_ecdsa",
            "credentials.json",
            "external_secrets.json",
            "shadow",
            "passwd",
        }:
            return True
        if resolved.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".jks"}:
            return True
        return False

    def import_local_file_paths(
        self,
        raw_paths: list[str],
        *,
        group_id: str | None = None,
    ) -> dict[str, Any]:
        """Safely copy user-dropped/pasted local files into the active workspace or butler attachment folder."""
        import mimetypes

        max_bytes = 20 * 1024 * 1024
        saved_items: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        seen_resolved: set[pathlib.Path] = set()

        group = self.db.get_group(group_id) if group_id else None
        if group_id and not group:
            return {"saved_items": [], "skipped": [{"path": "", "code": "group_not_found", "reason": "协作组不存在"}]}

        main_root = pathlib.Path(group["folder_path"]).expanduser().resolve() if group else None
        att_dir = (
            (main_root / "attachments").resolve()
            if main_root is not None
            else (self.db.data_dir / "butler_attachments").resolve()
        )
        att_dir.mkdir(parents=True, exist_ok=True)

        for raw in (raw_paths or [])[:20]:
            raw_str = str(raw or "").strip()
            if not raw_str:
                continue
            resolved = self.normalize_local_file_path(raw_str)
            if resolved is None:
                skipped.append({"path": raw_str, "code": "invalid_path", "reason": "不是有效的本机文件路径"})
                continue
            if resolved in seen_resolved:
                continue
            seen_resolved.add(resolved)
            if not resolved.exists():
                skipped.append({"path": raw_str, "code": "not_found", "reason": "文件不存在或已移动"})
                continue
            if resolved.is_dir():
                skipped.append(
                    {
                        "path": str(resolved),
                        "code": "is_directory",
                        "reason": "暂不支持直接导入整个文件夹，请拖入具体文件或将协作组工作区直接绑定到该目录",
                    }
                )
                continue
            if not resolved.is_file():
                skipped.append({"path": str(resolved), "code": "not_file", "reason": "该路径不是普通文件"})
                continue
            if self.is_sensitive_import_path(resolved):
                skipped.append(
                    {
                        "path": str(resolved),
                        "code": "sensitive_blocked",
                        "reason": "涉及本机密钥或系统敏感配置，已按安全策略拦截",
                    }
                )
                continue
            try:
                size_bytes = resolved.stat().st_size
            except OSError:
                skipped.append({"path": str(resolved), "code": "unreadable", "reason": "无法读取该文件状态"})
                continue
            if size_bytes > max_bytes:
                skipped.append(
                    {
                        "path": str(resolved),
                        "code": "too_large",
                        "reason": "文件超过 20 MB 限制，建议直接复制到工作区目录",
                    }
                )
                continue
            try:
                raw_bytes = resolved.read_bytes()
            except OSError:
                skipped.append({"path": str(resolved), "code": "unreadable", "reason": "无权读取该文件"})
                continue

            # If the file is already inside the group's own workspace, reference it directly without duplicating!
            if main_root is not None and resolved.is_relative_to(main_root):
                rel_path = resolved.relative_to(main_root).as_posix()
                for m in group.get("members", []):
                    if m.get("workspace_mode") == "isolated":
                        c_dir, _ = self._copy_paths(str(main_root), m["id"], m["name"])
                        if c_dir.exists():
                            c_dst = c_dir / rel_path
                            c_dst.parent.mkdir(parents=True, exist_ok=True)
                            if not c_dst.exists() or c_dst.read_bytes() != raw_bytes:
                                c_dst.write_bytes(raw_bytes)
                guessed_mime, _ = mimetypes.guess_type(resolved.name)
                mime_str = str(guessed_mime or "application/octet-stream")
                is_img = mime_str.startswith("image/") or resolved.suffix.lower() in {
                    ".png",
                    ".jpg",
                    ".jpeg",
                    ".gif",
                    ".webp",
                    ".svg",
                }
                saved_items.append(
                    {
                        "rel_path": rel_path,
                        "name": resolved.name,
                        "size_bytes": len(raw_bytes),
                        "mime_type": mime_str,
                        "is_image": is_img,
                        "source_path": str(resolved),
                        "reused_in_workspace": True,
                    }
                )
                continue

            safe_name = re.sub(r'[\\/:*?"<>|]+', "_", resolved.name).strip(". ") or "attachment.bin"
            if safe_name in (".", ".."):
                safe_name = "attachment.bin"
            target = (att_dir / safe_name).resolve()
            if not target.is_relative_to(att_dir):
                skipped.append({"path": str(resolved), "code": "invalid_name", "reason": "文件名不合法"})
                continue
            if target.exists() and target.read_bytes() != raw_bytes:
                stem, suf = target.stem, target.suffix
                idx = 2
                while (att_dir / f"{stem}-{idx}{suf}").exists():
                    idx += 1
                target = att_dir / f"{stem}-{idx}{suf}"
            target.write_bytes(raw_bytes)

            if main_root is not None and group is not None:
                rel_path = target.relative_to(main_root).as_posix()
                for m in group.get("members", []):
                    if m.get("workspace_mode") == "isolated":
                        c_dir, _ = self._copy_paths(str(main_root), m["id"], m["name"])
                        if c_dir.exists():
                            c_dst = c_dir / rel_path
                            c_dst.parent.mkdir(parents=True, exist_ok=True)
                            c_dst.write_bytes(raw_bytes)
            else:
                rel_path = f"butler_attachments/{target.name}"

            try:
                self.db.log_privacy_access(str(resolved.parent), "local-import", "用户拖入/粘贴导入", "read")
            except Exception:
                pass

            guessed_mime, _ = mimetypes.guess_type(target.name)
            mime_str = str(guessed_mime or "application/octet-stream")
            is_img = mime_str.startswith("image/") or target.suffix.lower() in {
                ".png",
                ".jpg",
                ".jpeg",
                ".gif",
                ".webp",
                ".svg",
            }
            item_meta: dict[str, Any] = {
                "rel_path": rel_path,
                "name": target.name,
                "size_bytes": len(raw_bytes),
                "mime_type": mime_str,
                "is_image": is_img,
                "source_path": str(resolved),
            }
            if main_root is None:
                item_meta["abs_path"] = str(target)
            saved_items.append(item_meta)

        return {"saved_items": saved_items, "skipped": skipped}

    @staticmethod
    def is_protected_system_path(folder_path: str) -> bool:
        """Guard top-level OS / user home / credential / UniTable source directories against accidental whole-directory deletion."""
        if not folder_path:
            return True
        p = pathlib.Path(folder_path).expanduser().resolve()
        # Drive / filesystem root on any OS (e.g. `/`, `C:\`)
        if p == p.parent:
            return True
        home = pathlib.Path.home().resolve()
        from .runtime_paths import get_install_root

        app_root = get_install_root()
        outer_repo = app_root.parent
        sys_tmp = pathlib.Path(tempfile.gettempdir()).resolve()
        protected = {
            pathlib.Path("/"),
            pathlib.Path("/Users"),
            pathlib.Path("/Applications"),
            pathlib.Path("/System"),
            pathlib.Path("/var"),
            pathlib.Path("/etc"),
            pathlib.Path("/usr"),
            pathlib.Path("/bin"),
            pathlib.Path("/sbin"),
            pathlib.Path("/home"),
            pathlib.Path("/root"),
            pathlib.Path("/opt"),
            pathlib.Path("/tmp").resolve(),
            sys_tmp,
            home,
            home / "Desktop",
            home / "Documents",
            home / "Downloads",
            home / ".ssh",
            home / ".gnupg",
            home / ".aws",
            home / ".config",
            home / "Documents" / "UniTable-Workspaces",
            home / "Documents" / "UniTable-Workspaces" / "Isolated-Copies",
            home / "Documents" / "UniTable-Workspaces",
            home / "Documents" / "UniTable-Workspaces" / "Isolated-Copies",
            app_root,
            outer_repo,
        }
        if os.name == "nt":
            sys_drive = os.environ.get("SystemDrive", "C:") + "\\"
            for win_sub in ("Windows", "Users", "Program Files", "Program Files (x86)", "ProgramData"):
                try:
                    protected.add(pathlib.Path(sys_drive, win_sub).resolve())
                except Exception:
                    pass
        if p in protected:
            return True
        # Never allow deleting sensitive dotfiles/credential directories or any ancestor of app_root
        for guard_dir in (home / ".ssh", home / ".gnupg", home / ".aws"):
            try:
                if p.is_relative_to(guard_dir):
                    return True
            except Exception:
                pass
        try:
            if app_root.is_relative_to(p):
                return True
        except Exception:
            pass
        return False

    def cleanup_group_workspaces(
        self,
        group: dict[str, Any],
        *,
        delete_main_folder: bool = False,
        shared_with_other_groups: bool = False,
    ) -> dict[str, Any]:
        """Remove all isolated copies for `group` and (only when explicitly allowed & safe) delete `group['folder_path']`."""
        folder_raw = (group.get("folder_path") or "").strip()
        removed_copies = 0
        folder_deleted = False
        unitable_only_deleted = False
        protected_skipped = False

        if folder_raw:
            key = self._norm_folder(folder_raw)
            self._holders.pop(key, None)
            self._waiters.pop(key, None)
            self._locks.pop(key, None)

            for m in group.get("members") or []:
                try:
                    c_dir, base_f = self._copy_paths(folder_raw, m["id"], m["name"])
                    if c_dir.exists():
                        shutil.rmtree(c_dir, ignore_errors=True)
                        removed_copies += 1
                    base_f.unlink(missing_ok=True)
                except Exception:
                    pass

            root = pathlib.Path(folder_raw).expanduser().resolve()
            if root.exists() and root.is_dir():
                if shared_with_other_groups:
                    protected_skipped = bool(delete_main_folder)
                elif delete_main_folder and not self.is_protected_system_path(str(root)):
                    shutil.rmtree(root, ignore_errors=True)
                    folder_deleted = not root.exists()
                else:
                    if delete_main_folder and self.is_protected_system_path(str(root)):
                        protected_skipped = True
                    unitable_sub = root / ".unitable"
                    if unitable_sub.exists():
                        shutil.rmtree(unitable_sub, ignore_errors=True)
                        unitable_only_deleted = True

        return {
            "removed_isolated_copies": removed_copies,
            "folder_deleted": folder_deleted,
            "deleted_main_folder": folder_deleted,
            "protected_skipped": protected_skipped,
            "shared_folder_skipped": bool(shared_with_other_groups),
            "unitable_only_deleted": unitable_only_deleted,
        }
