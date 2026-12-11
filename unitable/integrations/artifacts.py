"""Automatic workspace & browser-download artifact detection and retrieval (`S16-v0.2`)."""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import tempfile
import time
from typing import Any

ARTIFACT_EXTENSIONS: set[str] = {
    ".mp4",
    ".webm",
    ".mov",
    ".m4v",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".svg",
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",
    ".pdf",
    ".docx",
    ".xlsx",
    ".pptx",
    ".csv",
    ".html",
}

INCOMPLETE_DOWNLOAD_SUFFIXES: tuple[str, ...] = (
    ".crdownload",
    ".part",
    ".partial",
    ".tmp",
    ".download",
)

IGNORED_DIR_NAMES: set[str] = {
    ".git",
    ".unitable",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".next",
    "dist",
    "build",
}

MAX_RETRIEVABLE_FILE_BYTES = 512 * 1024 * 1024  # 512 MB cap

_ABS_PATH_RE = re.compile(
    r"(?:file:///)?(?:"
    r"/(?:Users|tmp|var|private|home|mnt)/[^\s\"'`<>()\[\]{}]+?\.[A-Za-z0-9]{2,5}"
    r"|[A-Za-z]:[\\/][^\s\"'`<>()\[\]{}]+?\.[A-Za-z0-9]{2,5}"
    r")"
)


def _strip_file_scheme(raw_match: str) -> str:
    s = raw_match
    if s.startswith("file:///"):
        rest = s[8:]
        if re.match(r"^[A-Za-z]:[\\/]", rest):
            return rest
        return "/" + rest
    if s.startswith("file://"):
        return s[7:]
    return s


def _is_ignored_or_incomplete(name: str) -> bool:
    if not name or name.startswith("."):
        return True
    low = name.lower()
    return low.endswith(INCOMPLETE_DOWNLOAD_SUFFIXES)


def snapshot_workspace_files(cwd: str | pathlib.Path) -> dict[str, tuple[int, int]]:
    """Record `{rel_posix_path: (mtime_ns, size)}` for trackable files inside `cwd` before a turn."""
    root = pathlib.Path(cwd).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        return {}
    snap: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIR_NAMES and not d.startswith(".")]
        rel_dir = pathlib.Path(dirpath).resolve().relative_to(root)
        in_outputs = len(rel_dir.parts) > 0 and rel_dir.parts[0] == "outputs"
        for fn in filenames:
            if _is_ignored_or_incomplete(fn):
                continue
            ext = pathlib.Path(fn).suffix.lower()
            if not in_outputs and ext not in ARTIFACT_EXTENSIONS:
                continue
            fpath = pathlib.Path(dirpath) / fn
            try:
                st = fpath.stat()
            except OSError:
                continue
            if not os.path.isfile(fpath):
                continue
            rel_posix = (rel_dir / fn).as_posix() if str(rel_dir) != "." else fn
            snap[rel_posix] = (st.st_mtime_ns, st.st_size)
    return snap


def _copy_external_artifact_into_outputs(
    src_path: pathlib.Path,
    ws_root: pathlib.Path,
    subdir: str = "",
) -> str | None:
    """Copy an external downloaded/generated media or document file into `<ws_root>/outputs/[subdir]`."""
    try:
        resolved = src_path.expanduser().resolve()
    except OSError:
        return None
    if not resolved.exists() or not resolved.is_file():
        return None
    if _is_ignored_or_incomplete(resolved.name):
        return None
    ext = resolved.suffix.lower()
    if ext not in ARTIFACT_EXTENSIONS:
        return None
    try:
        st = resolved.stat()
    except OSError:
        return None
    if st.st_size <= 0 or st.st_size > MAX_RETRIEVABLE_FILE_BYTES:
        return None
    if resolved.is_relative_to(ws_root):
        return resolved.relative_to(ws_root).as_posix()

    out_dir = ws_root / "outputs" / subdir if subdir else ws_root / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / resolved.name
    if dest.exists():
        try:
            if dest.stat().st_size == st.st_size and abs(dest.stat().st_mtime - st.st_mtime) < 1.0:
                return dest.relative_to(ws_root).as_posix()
        except OSError:
            pass
        stem = resolved.stem
        dest = out_dir / f"{stem}_{int(time.time())}{ext}"
    shutil.copy2(resolved, dest)
    return dest.relative_to(ws_root).as_posix()


def collect_new_artifacts(
    cwd: str | pathlib.Path,
    before_snapshot: dict[str, tuple[int, int]],
    *,
    reply_text: str = "",
    extra_search_dirs: list[str | pathlib.Path] | None = None,
    started_at: float | None = None,
    output_subdir: str = "",
    allow_external_import: bool = True,
) -> list[str]:
    """
    Detect newly created or updated deliverable/media files after a software or web-tool turn,
    importing any referenced external downloaded artifacts into `<cwd>/outputs/` automatically.
    When `allow_external_import=False` (e.g. read-only member), never copy host files outside `cwd`.
    Returns workspace-relative POSIX paths (with `outputs/...` prioritized first).
    """
    ws_root = pathlib.Path(cwd).expanduser().resolve()
    if not ws_root.exists():
        return []

    collected: list[str] = []

    # 1. Inspect external download directories (e.g., browser download staging folder) if allowed
    min_mtime = (started_at - 1.5) if started_at is not None else None
    if allow_external_import:
        for raw_dir in extra_search_dirs or []:
            if not raw_dir:
                continue
            ext_dir = pathlib.Path(raw_dir).expanduser()
            if not ext_dir.exists() or not ext_dir.is_dir():
                continue
            try:
                entries = list(ext_dir.iterdir())
            except OSError:
                continue
            for entry in entries:
                if not entry.is_file() or _is_ignored_or_incomplete(entry.name):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                if min_mtime is not None and st.st_mtime < min_mtime:
                    continue
                rel = _copy_external_artifact_into_outputs(entry, ws_root, subdir=output_subdir)
                if rel and rel not in collected:
                    collected.append(rel)

    # 2. Inspect reply_text for newly generated external file paths (skipped for read-only members)
    if reply_text and allow_external_import:
        sys_tmp_norm = str(pathlib.Path(tempfile.gettempdir()).resolve()).replace("\\", "/").lower()
        for match in _ABS_PATH_RE.finditer(reply_text):
            raw_cand = _strip_file_scheme(match.group(0))
            cand = pathlib.Path(raw_cand)
            try:
                if not cand.exists() or not cand.is_file():
                    continue
                st = cand.stat()
            except OSError:
                continue
            # Only pull external files that were created/modified around this turn (or inside temp/downloads)
            cand_norm = str(cand).replace("\\", "/").lower()
            is_temp_or_download = any(
                seg in cand_norm for seg in ("/downloads/", "/browser_sandbox/", "/tmp/", "/var/folders/", "/appdata/local/temp/")
            ) or (bool(sys_tmp_norm) and cand_norm.startswith(sys_tmp_norm))
            if not cand.resolve().is_relative_to(ws_root):
                if min_mtime is not None and st.st_mtime < min_mtime and not is_temp_or_download:
                    continue
                if started_at is not None and st.st_mtime < (started_at - 300.0):
                    continue
            rel = _copy_external_artifact_into_outputs(cand, ws_root, subdir=output_subdir)
            if rel and rel not in collected:
                collected.append(rel)

    # 3. Diff workspace snapshot before vs after turn
    after_snapshot = snapshot_workspace_files(ws_root)
    for rel_posix, (mtime_ns, size) in after_snapshot.items():
        if size <= 0:
            continue
        prev = before_snapshot.get(rel_posix)
        if prev is None or prev != (mtime_ns, size):
            if rel_posix not in collected:
                collected.append(rel_posix)

    # Sort with `outputs/` items first, then by path
    collected.sort(key=lambda p: (0 if p.startswith("outputs/") else 1, p))
    return collected
