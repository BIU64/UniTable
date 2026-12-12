"""Unified runtime path resolution for both source-tree and standalone frozen bundles."""

from __future__ import annotations

import os
import pathlib
import sys


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller (or similar) standalone bundle."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_root() -> pathlib.Path:
    """Directory holding bundled read-only assets (`web/`, `unitable/data/`)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            return pathlib.Path(meipass).resolve()
        return pathlib.Path(sys.executable).resolve().parent
    return pathlib.Path(__file__).resolve().parent.parent


def get_install_root() -> pathlib.Path:
    """Directory where the application executable or source checkout resides."""
    if is_frozen():
        return pathlib.Path(sys.executable).resolve().parent
    return pathlib.Path(__file__).resolve().parent.parent


def get_web_dir() -> pathlib.Path:
    """Resolved path to the static web workbench assets."""
    return get_bundle_root() / "web"


def get_package_data_dir() -> pathlib.Path:
    """Resolved path to bundled package data (`model_eval_baseline.json`, etc.)."""
    return get_bundle_root() / "unitable" / "data"


def get_default_data_dir() -> pathlib.Path:
    """Default local user-data directory.

    - Respects `UNITABLE_DATA_DIR` if explicitly configured.
    - Standalone frozen bundles store user data under `~/UniTableData` (never inside the read-only bundle).
    - Source checkouts default to `./.unitable_data` for backward compatibility.
    """
    env_dir = (os.environ.get("UNITABLE_DATA_DIR") or "").strip()
    if env_dir:
        return pathlib.Path(env_dir).expanduser()
    if is_frozen():
        return pathlib.Path.home() / "UniTableData"
    return get_install_root() / ".unitable_data"
