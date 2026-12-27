"""External Web Tools Category & Async Job Monitor Engine (Google Flow & extensible browser tools).

Separates external browser-based creative/processing tools (like Google Flow) from conversational AI members:
- Shared local Chrome connection (`chrome_daily_cdp` via Chrome 144+ remote debugging, or shared `local_chrome_cdp`);
- Explicit per-group authorization & optional pre-submit confirmation card (default ON for quota-bearing web tools);
- Persistent `external_tool_jobs` rendered as live interactive in-chat `external_job_card` components (never clogging
  the top AI-thinking bar);
- Non-blocking background polling that retrieves generated media/files into `<group_workspace>/outputs/<subdir>/`,
  registers deliverables, alerts the user on auth/captcha blockers, and wakes the Group Owner upon completion or failure.
"""

from __future__ import annotations

import asyncio
import pathlib
import re
import time
from typing import Any, Callable

from .db import UniTableDB, now_hm, now_iso
from .integrations.artifacts import snapshot_workspace_files
from .integrations.cdp_client import probe_browser_cdp_connection
from .integrations.providers import SHARED_WEB_BROWSER_PORT
from .integrations.web_browser import (
    CHROME_REMOTE_DEBUG_URL,
    open_or_focus_web_tab,
    poll_web_tool_task,
    submit_web_tool_task,
)

BROWSER_BRIDGE_CONNECTOR_ID = "browser_bridge"
GOOGLE_FLOW_TOOL_ID = "google_flow"

ACTIVE_JOB_STATUSES = ("queued", "submitting", "running")
TERMINAL_JOB_STATUSES = ("completed", "failed", "cancelled")

JOB_STATUS_LABELS_ZH = {
    "queued": "等待提交",
    "submitting": "正在提交到网页",
    "running": "网页处理中",
    "needs_user_action": "需要你手动处理",
    "completed": "已完成",
    "failed": "未成功",
    "cancelled": "已取消",
}

BUILTIN_EXTERNAL_WEB_TOOLS: list[dict[str, Any]] = [
    {
        "id": GOOGLE_FLOW_TOOL_ID,
        "name_zh": "Google Flow 网页创作工具",
        "name_en": "Google Flow Web Studio",
        "target_url": "https://labs.google/fx/tools/flow",
        "url_keywords": ["labs.google/fx/tools/flow", "labs.google"],
        "output_subdir": "flow",
        "require_confirm": True,
        "poll_interval_sec": 15,
        "timeout_sec": 600,
        "authorized_butler": False,
        "authorized_group_ids": [],
        "description_zh": "Google 网页版视频与画面创作工具。由群主按需发起任务，在群聊中以「外部任务卡」持续监视进展，成品自动拉回协作组并通知群主。",
        "description_en": "Google web video/scene creation studio. Invoked by Group Owner as an external tool with a live job card, background monitoring, and automatic deliverable retrieval.",
    },
]


def _default_browser_bridge_config() -> dict[str, Any]:
    return {
        "host_mode": "chrome_daily_cdp",  # "chrome_daily_cdp" | "local_chrome_cdp"
        "cdp_port": SHARED_WEB_BROWSER_PORT,
    }


def _slugify_tool_id(raw: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", str(raw or "").strip().lower()).strip("_")
    return s or f"web_tool_{int(time.time())}"


class ExternalWebToolsEngine:
    """Manages shared browser bridge settings, external web tools catalog, and async external web jobs."""

    def __init__(
        self,
        db: UniTableDB,
        *,
        on_state_change: Callable[[], None] | None = None,
        submit_fn: Callable[..., dict[str, Any]] | None = None,
        poll_fn: Callable[..., dict[str, Any]] | None = None,
        open_tab_fn: Callable[..., dict[str, Any]] | None = None,
    ):
        self.db = db
        self._on_state_change = on_state_change
        self._submit_fn = submit_fn or submit_web_tool_task
        self._poll_fn = poll_fn or poll_web_tool_task
        self._open_tab_fn = open_tab_fn or open_or_focus_web_tab
        self._orch: Any = None
        self._user_comm: Any = None
        self._broadcaster: Callable[[dict[str, Any]], None] | None = None
        self._monitor_task: asyncio.Task[None] | None = None
        self._temp_authorized: dict[tuple[str, str], dict[str, Any]] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._ensure_defaults()

    def attach_runtime(
        self,
        orch: Any,
        broadcaster: Callable[[dict[str, Any]], None] | None = None,
        *,
        user_comm: Any = None,
    ) -> None:
        self._orch = orch
        self._broadcaster = broadcaster
        if user_comm is not None:
            self._user_comm = user_comm

    def _emit_ws(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._broadcaster:
            try:
                self._broadcaster({"type": event_type, **payload})
            except Exception:
                pass

    def _notify_state_changed(self) -> None:
        if self._on_state_change:
            try:
                self._on_state_change()
            except Exception:
                pass

    def _ensure_defaults(self) -> None:
        # 1. Shared browser bridge settings
        cur_bridge = self.db.get_external_connector(BROWSER_BRIDGE_CONNECTOR_ID)
        if not cur_bridge:
            self.db.upsert_external_connector(
                BROWSER_BRIDGE_CONNECTOR_ID,
                kind="browser_bridge",
                name="本机 Chrome 共享连接",
                enabled=True,
                status="disconnected",
                replace_config=_default_browser_bridge_config(),
            )
        # 2. Built-in external web tools (Google Flow)
        for preset in BUILTIN_EXTERNAL_WEB_TOOLS:
            tid = preset["id"]
            existing = self.db.get_external_connector(tid)
            if not existing:
                cfg = {
                    "target_url": preset["target_url"],
                    "url_keywords": list(preset["url_keywords"]),
                    "output_subdir": preset["output_subdir"],
                    "require_confirm": bool(preset["require_confirm"]),
                    "poll_interval_sec": int(preset["poll_interval_sec"]),
                    "timeout_sec": int(preset["timeout_sec"]),
                    "authorized_butler": bool(preset["authorized_butler"]),
                    "authorized_group_ids": list(preset["authorized_group_ids"]),
                    "description_zh": preset["description_zh"],
                    "description_en": preset["description_en"],
                    "name_en": preset["name_en"],
                    "builtin": True,
                }
                self.db.upsert_external_connector(
                    tid,
                    kind="web_tool",
                    name=preset["name_zh"],
                    enabled=True,
                    status="ready",
                    replace_config=cfg,
                )

    # -------------------- Shared Browser Bridge Config & Probing --------------------
    def get_browser_bridge_config(self) -> dict[str, Any]:
        conn = self.db.get_external_connector(BROWSER_BRIDGE_CONNECTOR_ID)
        cfg = _default_browser_bridge_config()
        if conn and isinstance(conn.get("config"), dict):
            cfg.update(conn["config"])
        if cfg.get("host_mode") not in ("chrome_daily_cdp", "local_chrome_cdp"):
            cfg["host_mode"] = "chrome_daily_cdp"
        cfg["cdp_port"] = int(cfg.get("cdp_port") or SHARED_WEB_BROWSER_PORT)
        return cfg

    def get_browser_bridge_status(self, *, probe: bool = False, interactive: bool = False) -> dict[str, Any]:
        cfg = self.get_browser_bridge_config()
        conn = self.db.get_external_connector(BROWSER_BRIDGE_CONNECTOR_ID) or {}
        last_probe = dict((conn.get("config") or {}).get("last_probe") or {})
        if probe:
            res = probe_browser_cdp_connection(
                host_mode=cfg["host_mode"],
                cdp_port=cfg["cdp_port"],
                timeout=3.0 if interactive else 2.0,
                interactive=interactive,
            )
            last_probe = {
                "ok": bool(res.get("ok")),
                "connected": bool(res.get("connected")),
                "browser_name": str(res.get("browser_name") or ""),
                "port": int(res.get("port") or 0),
                "page_count": int(res.get("page_count") or 0),
                "detail": str(res.get("detail") or ""),
                "checked_at": now_iso(),
            }
            self.db.upsert_external_connector(
                BROWSER_BRIDGE_CONNECTOR_ID,
                kind="browser_bridge",
                name="本机 Chrome 共享连接",
                enabled=True,
                status="connected" if last_probe["connected"] else "disconnected",
                config_patch={"last_probe": last_probe},
            )
        return {
            "id": BROWSER_BRIDGE_CONNECTOR_ID,
            "host_mode": cfg["host_mode"],
            "cdp_port": cfg["cdp_port"],
            "debug_url": CHROME_REMOTE_DEBUG_URL,
            "connected": bool(last_probe.get("connected")),
            "browser_name": str(last_probe.get("browser_name") or ""),
            "page_count": int(last_probe.get("page_count") or 0),
            "detail": str(
                last_probe.get("detail")
                or (
                    "尚未检测：请先在日常 Chrome 打开 chrome://inspect/#remote-debugging 勾选开启，再点「测试连接」"
                    if cfg["host_mode"] == "chrome_daily_cdp"
                    else f"共享独立 Chrome 端口 {cfg['cdp_port']} 尚未检测"
                )
            ),
            "checked_at": str(last_probe.get("checked_at") or ""),
        }

    def update_browser_bridge_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cfg = self.get_browser_bridge_config()
        if "host_mode" in patch and patch["host_mode"] in ("chrome_daily_cdp", "local_chrome_cdp"):
            cfg["host_mode"] = str(patch["host_mode"])
        if "cdp_port" in patch:
            try:
                p = int(patch["cdp_port"])
                if 1024 <= p <= 65535:
                    cfg["cdp_port"] = p
            except Exception:
                pass
        self.db.upsert_external_connector(
            BROWSER_BRIDGE_CONNECTOR_ID,
            kind="browser_bridge",
            name="本机 Chrome 共享连接",
            enabled=True,
            config_patch={"host_mode": cfg["host_mode"], "cdp_port": cfg["cdp_port"]},
        )
        status = self.get_browser_bridge_status(probe=True, interactive=True)
        self._notify_state_changed()
        return status

    # -------------------- External Web Tools Config & Authorization --------------------
    def _format_web_tool_row(self, row: dict[str, Any], bridge_status: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = dict(row.get("config") or {})
        bridge = bridge_status or self.get_browser_bridge_status(probe=False)
        jobs = self.db.list_external_jobs(limit=30)
        tool_jobs = [j for j in jobs if j.get("tool_id") == row["id"]]
        active_cnt = sum(1 for j in tool_jobs if j.get("status") in (*ACTIVE_JOB_STATUSES, "needs_user_action"))
        return {
            "id": row["id"],
            "kind": "web_tool",
            "name_zh": str(row.get("name") or row["id"]),
            "name_en": str(cfg.get("name_en") or row.get("name") or row["id"]),
            "enabled": bool(row.get("enabled", True)),
            "status": "connected" if (row.get("enabled", True) and bridge.get("connected")) else ("ready" if row.get("enabled", True) else "disabled"),
            "target_url": str(cfg.get("target_url") or ""),
            "url_keywords": list(cfg.get("url_keywords") or []),
            "output_subdir": str(cfg.get("output_subdir") or row["id"]),
            "require_confirm": bool(cfg.get("require_confirm", True)),
            "poll_interval_sec": max(5, min(120, int(cfg.get("poll_interval_sec") or 15))),
            "timeout_sec": max(60, min(3600, int(cfg.get("timeout_sec") or 600))),
            "authorized_butler": bool(cfg.get("authorized_butler", False)),
            "authorized_group_ids": list(cfg.get("authorized_group_ids") or []),
            "description_zh": str(cfg.get("description_zh") or ""),
            "description_en": str(cfg.get("description_en") or ""),
            "builtin": bool(cfg.get("builtin", False)),
            "active_jobs_count": active_cnt,
            "recent_jobs": tool_jobs[:8],
            "audit_logs": self.db.list_external_audit_logs(row["id"], limit=20),
            "updated_at": str(row.get("updated_at") or ""),
        }

    def list_web_tools(self, *, probe_bridge: bool = False) -> list[dict[str, Any]]:
        self._ensure_defaults()
        bridge = self.get_browser_bridge_status(probe=probe_bridge)
        rows = [c for c in self.db.list_external_connectors() if c.get("kind") == "web_tool"]
        return [self._format_web_tool_row(r, bridge_status=bridge) for r in rows]

    def get_web_tool(self, tool_id: str) -> dict[str, Any] | None:
        self._ensure_defaults()
        row = self.db.get_external_connector(tool_id)
        if not row or row.get("kind") != "web_tool":
            return None
        return self._format_web_tool_row(row)

    def update_web_tool_config(self, tool_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        row = self.db.get_external_connector(tool_id)
        if not row or row.get("kind") != "web_tool":
            raise ValueError(f"未找到外部网页工具：{tool_id}")
        cfg = dict(row.get("config") or {})
        enabled = bool(patch["enabled"]) if "enabled" in patch else bool(row.get("enabled", True))
        name = str(patch.get("name") or patch.get("name_zh") or row.get("name") or tool_id).strip()
        if "target_url" in patch and str(patch["target_url"] or "").strip():
            cfg["target_url"] = str(patch["target_url"]).strip()
        if "output_subdir" in patch and str(patch["output_subdir"] or "").strip():
            cfg["output_subdir"] = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(patch["output_subdir"]).strip()).strip("-") or tool_id
        if "require_confirm" in patch:
            cfg["require_confirm"] = bool(patch["require_confirm"])
        if "poll_interval_sec" in patch:
            try:
                cfg["poll_interval_sec"] = max(5, min(120, int(patch["poll_interval_sec"])))
            except Exception:
                pass
        if "timeout_sec" in patch:
            try:
                cfg["timeout_sec"] = max(60, min(3600, int(patch["timeout_sec"])))
            except Exception:
                pass
        if "authorized_butler" in patch:
            cfg["authorized_butler"] = bool(patch["authorized_butler"])
        if "authorized_group_ids" in patch and isinstance(patch["authorized_group_ids"], list):
            cfg["authorized_group_ids"] = [str(x).strip() for x in patch["authorized_group_ids"] if str(x).strip()]
        if "description_zh" in patch:
            cfg["description_zh"] = str(patch["description_zh"] or "").strip()

        self.db.upsert_external_connector(
            tool_id,
            kind="web_tool",
            name=name,
            enabled=enabled,
            status="ready" if enabled else "disabled",
            replace_config=cfg,
        )
        self.db.add_external_audit_log(
            tool_id,
            direction="tool_call",
            actor="user",
            target=tool_id,
            summary=f"更新外部网页工具配置（启用={enabled}，发前确认={cfg.get('require_confirm', True)}，授权群={len(cfg.get('authorized_group_ids') or [])}个）",
            status="ok",
        )
        self._notify_state_changed()
        out = self.get_web_tool(tool_id)
        assert out is not None
        return out

    def add_custom_web_tool(self, body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name") or body.get("name_zh") or "").strip()
        target_url = str(body.get("target_url") or "").strip()
        if not name or not target_url:
            raise ValueError("请填写外部网页工具的名称和网址。")
        tid = _slugify_tool_id(body.get("id") or f"web_{name}")
        if self.db.get_external_connector(tid):
            tid = f"{tid}_{int(time.time()) % 10000}"
        cfg = {
            "target_url": target_url,
            "url_keywords": list(body.get("url_keywords") or []),
            "output_subdir": re.sub(r"[^a-zA-Z0-9._-]+", "-", str(body.get("output_subdir") or tid)).strip("-") or tid,
            "require_confirm": bool(body.get("require_confirm", True)),
            "poll_interval_sec": max(5, min(120, int(body.get("poll_interval_sec") or 15))),
            "timeout_sec": max(60, min(3600, int(body.get("timeout_sec") or 600))),
            "authorized_butler": bool(body.get("authorized_butler", False)),
            "authorized_group_ids": list(body.get("authorized_group_ids") or []),
            "description_zh": str(body.get("description_zh") or f"外部网页创作/处理工具（{target_url}）").strip(),
            "description_en": str(body.get("description_en") or f"External web tool ({target_url})").strip(),
            "name_en": str(body.get("name_en") or name).strip(),
            "builtin": False,
        }
        self.db.upsert_external_connector(
            tid,
            kind="web_tool",
            name=name,
            enabled=True,
            status="ready",
            replace_config=cfg,
        )
        self._notify_state_changed()
        out = self.get_web_tool(tid)
        assert out is not None
        return out

    def is_web_tool_authorized(self, tool_id: str, scope_id: str) -> bool:
        tool = self.get_web_tool(tool_id)
        if not tool or not tool.get("enabled"):
            return False
        if scope_id == "butler":
            return bool(tool.get("authorized_butler"))
        sid = str(scope_id or "").strip()
        if not sid:
            return False
        if (tool_id, sid) in self._temp_authorized:
            return True
        return sid in set(str(x) for x in (tool.get("authorized_group_ids") or []))

    def get_authorized_web_tool_ids_for_scope(self, scope_id: str) -> list[str]:
        out: list[str] = []
        for t in self.list_web_tools(probe_bridge=False):
            if self.is_web_tool_authorized(t["id"], scope_id):
                out.append(t["id"])
        return out

    def set_group_web_tool_authorization(self, tool_id: str, group_id: str, authorized: bool) -> dict[str, Any]:
        tool = self.get_web_tool(tool_id)
        if not tool:
            return {"ok": False, "error": f"未找到外部网页工具：{tool_id}"}
        gid = str(group_id or "").strip()
        if not gid:
            return {"ok": False, "error": "缺少协作组编号"}
        cur_ids = [str(x) for x in (tool.get("authorized_group_ids") or []) if str(x).strip()]
        if authorized:
            if gid not in cur_ids:
                cur_ids.append(gid)
        else:
            cur_ids = [x for x in cur_ids if x != gid]
            self._temp_authorized.pop((tool_id, gid), None)
        self.update_web_tool_config(tool_id, {"authorized_group_ids": cur_ids})
        return {"ok": True, "tool_id": tool_id, "group_id": gid, "authorized": bool(authorized)}

    def grant_temp_web_tool_authorization(self, tool_id: str, scope_id: str, *, reason: str = "") -> None:
        sid = str(scope_id or "").strip()
        if tool_id and sid:
            self._temp_authorized[(tool_id, sid)] = {"reason": str(reason or ""), "at": now_iso()}
            self._notify_state_changed()

    def revoke_temp_web_tool_authorization(self, scope_id: str, tool_id: str = "") -> int:
        sid = str(scope_id or "").strip()
        removed = 0
        for key in list(self._temp_authorized.keys()):
            if key[1] == sid and (not tool_id or key[0] == tool_id):
                self._temp_authorized.pop(key, None)
                removed += 1
        if removed:
            self._notify_state_changed()
        return removed

    def open_web_tool_page(self, tool_id: str) -> dict[str, Any]:
        tool = self.get_web_tool(tool_id)
        if not tool:
            return {"ok": False, "error": f"未找到外部网页工具：{tool_id}"}
        bridge = self.get_browser_bridge_config()
        res = self._open_tab_fn(
            target_url=tool["target_url"],
            host_mode=bridge["host_mode"],
            cdp_port=bridge["cdp_port"],
            url_keywords=tool.get("url_keywords") or [],
            sw_id=tool_id,
        )
        if res.get("ok"):
            self.get_browser_bridge_status(probe=True)
            self._notify_state_changed()
        return res

    # -------------------- Job Card Serialization & Synchronization --------------------
    def build_job_card_dict(self, job: dict[str, Any]) -> dict[str, Any]:
        status = str(job.get("status") or "queued")
        return {
            "card_kind": "external_job_card",
            "job_id": job["id"],
            "group_id": job["group_id"],
            "tool_id": job["tool_id"],
            "tool_name": job.get("tool_name") or job["tool_id"],
            "title": job.get("title") or f"{job.get('tool_name') or job['tool_id']} 外部任务",
            "prompt_text": job.get("prompt_text") or "",
            "params": job.get("params") or {},
            "status": status,
            "status_label": JOB_STATUS_LABELS_ZH.get(status, status),
            "progress_text": job.get("progress_text") or "",
            "tab_target_id": job.get("tab_target_id") or "",
            "tab_url": job.get("tab_url") or "",
            "output_dir": job.get("output_dir") or "",
            "output_files": list(job.get("output_files") or []),
            "needs_user_action": bool(job.get("needs_user_action")),
            "user_action_reason": job.get("user_action_reason") or "",
            "error_text": job.get("error_text") or "",
            "actor_name": job.get("actor_name") or "",
            "started_ts": float(job.get("started_ts") or 0.0),
            "created_at": job.get("created_at") or "",
            "updated_at": job.get("updated_at") or "",
            "finished_at": job.get("finished_at") or "",
        }

    def _sync_job_to_chat_and_ws(self, job: dict[str, Any]) -> dict[str, Any]:
        card = self.build_job_card_dict(job)
        needs_me = bool(job.get("needs_user_action")) or job.get("status") == "needs_user_action"
        msg_id = str(job.get("msg_id") or "").strip()
        if msg_id:
            upd_msg = self.db.update_message(msg_id, {"card": card, "needs_me": needs_me})
            if upd_msg:
                self._emit_ws("message_updated", {"group_id": job["group_id"], "message": upd_msg})
        self._emit_ws("external_job_updated", {"group_id": job["group_id"], "job": job})
        if self._orch:
            try:
                self._orch.recompute_group_status(job["group_id"])
            except Exception:
                pass
        return job

    # -------------------- Agent Tool Evaluation & Submission --------------------
    def evaluate_agent_web_tool_call(
        self,
        *,
        group_id: str,
        tool_id: str,
        actor_member_id: str,
        actor_name: str,
        title: str,
        prompt_text: str,
        reference_file: str = "",
        extra_params: dict[str, Any] | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        tid = str(tool_id or "").strip().lower().replace("-", "_")
        tool = self.get_web_tool(tid)
        if not tool:
            return {"mode": "blocked", "error": f"未找到名为「{tool_id}」的外部网页工具。"}
        if not tool.get("enabled"):
            return {"mode": "blocked", "error": f"外部网页工具「{tool['name_zh']}」当前处于停用状态，请先在设置中启用。"}
        if not self.is_web_tool_authorized(tid, group_id):
            return {
                "mode": "unauthorized",
                "tool": tool,
                "error": f"当前协作组尚未获得「{tool['name_zh']}」的调用授权。",
            }
        clean_prompt = str(prompt_text or "").strip()
        if not clean_prompt:
            return {"mode": "blocked", "error": f"调用「{tool['name_zh']}」时必须提供明确的任务提示词（prompt）。"}
        clean_title = str(title or "").strip() or f"{tool['name_zh']} 任务"
        params = dict(extra_params or {})
        if reference_file:
            params["reference_file"] = str(reference_file).strip()

        if tool.get("require_confirm", True):
            editable_fields = [
                {"key": "title", "label": "任务名称", "kind": "text", "value": clean_title},
            ]
            if reference_file or tid == GOOGLE_FLOW_TOOL_ID:
                editable_fields.append(
                    {
                        "key": "reference_file",
                        "label": "参考素材相对路径（可选）",
                        "kind": "text",
                        "value": str(reference_file or "").strip(),
                    }
                )
            card = {
                "card_kind": "action_confirm_card",
                "status": "pending",
                "connector_id": "web_tool",
                "web_tool_id": tid,
                "title": f"确认提交给外部网页工具：{tool['name_zh']}",
                "target_app": tool["name_zh"],
                "recipient": f"成品将自动保存至 outputs/{tool['output_subdir']}/",
                "risk_level": "external_send",
                "action_summary": reason or f"由「{actor_name}」发起，提交后将在群聊中通过外部任务卡持续监视进展，不阻塞当前对话。",
                "body_text": clean_prompt,
                "editable_fields": editable_fields,
                "confirm_label": "确认并提交给网页工具",
                "allow_draft_save": False,
                "web_tool_meta": {
                    "group_id": group_id,
                    "tool_id": tid,
                    "actor_member_id": actor_member_id,
                    "actor_name": actor_name,
                    "title": clean_title,
                    "params": params,
                    "reason": reason,
                },
            }
            return {"mode": "needs_confirm", "tool": tool, "card": card}

        return {
            "mode": "execute_now",
            "tool": tool,
            "job_request": {
                "group_id": group_id,
                "tool_id": tid,
                "actor_member_id": actor_member_id,
                "actor_name": actor_name,
                "title": clean_title,
                "prompt_text": clean_prompt,
                "params": params,
            },
        }

    def _track_bg_task(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def start_web_tool_job(
        self,
        *,
        group_id: str,
        tool_id: str,
        actor_member_id: str,
        actor_name: str,
        title: str,
        prompt_text: str,
        params: dict[str, Any] | None = None,
        run_submit_inline: bool = False,
    ) -> dict[str, Any]:
        tool = self.get_web_tool(tool_id)
        if not tool:
            return {"ok": False, "error": f"未找到外部网页工具：{tool_id}"}
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到对应的协作组"}
        folder = str(grp.get("folder_path") or "").strip()
        if not folder:
            folder = str(self.db.workspaces_dir / group_id)
        pathlib.Path(folder).mkdir(parents=True, exist_ok=True)
        out_dir = str(pathlib.Path(folder).resolve() / "outputs" / tool["output_subdir"])
        before_files = sorted(snapshot_workspace_files(folder))

        job = self.db.create_external_job(
            {
                "group_id": group_id,
                "tool_id": tool_id,
                "tool_name": tool["name_zh"],
                "actor_member_id": actor_member_id,
                "actor_name": actor_name,
                "title": title or f"{tool['name_zh']} 任务",
                "prompt_text": prompt_text,
                "params": params or {},
                "status": "submitting",
                "progress_text": f"正在后台连接浏览器并向 {tool['name_zh']} 提交任务…",
                "tab_url": tool["target_url"],
                "output_dir": out_dir,
                "before_files": before_files,
                "started_ts": time.time(),
            }
        )

        # Create the persistent live in-chat `external_job_card` message
        job_card = self.build_job_card_dict(job)
        msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": actor_member_id or "system",
                "sender_name": actor_name or tool["name_zh"],
                "sender_role": "外部网页工具任务",
                "kind": "text",
                "needs_me": False,
                "text": f"已发起外部网页任务「{job['title']}」（{tool['name_zh']}），后台将持续监视进展并在完成后自动取回结果：",
                "card": job_card,
            }
        )
        job = self.db.update_external_job(job["id"], {"msg_id": msg["id"]}) or job
        if self._orch:
            self._orch._append_and_emit_message(grp, msg)
        else:
            self._emit_ws("message_added", {"group_id": group_id, "message": msg})
        self._emit_ws("external_job_updated", {"group_id": group_id, "job": job})

        self.db.add_external_audit_log(
            tool_id,
            direction="tool_call",
            actor=actor_name or "owner",
            target=group_id,
            summary=f"发起外部网页任务「{job['title']}」：{prompt_text[:100]}",
            status="ok",
        )
        self.start_monitor()

        if run_submit_inline:
            job = await self._submit_job_to_browser(job["id"])
        else:
            self._track_bg_task(self._submit_job_to_browser(job["id"]))
        return {"ok": True, "job": job, "message": msg}

    async def execute_confirmed_web_tool_call(
        self,
        card: dict[str, Any],
        *,
        values: dict[str, Any] | None = None,
        edited_body: str = "",
        run_submit_inline: bool = False,
    ) -> dict[str, Any]:
        meta = dict(card.get("web_tool_meta") or {})
        vals = dict(values or {})
        group_id = str(meta.get("group_id") or "")
        tool_id = str(card.get("web_tool_id") or meta.get("tool_id") or "")
        title = str(vals.get("title") or meta.get("title") or "").strip()
        prompt_text = str(edited_body or card.get("body_text") or "").strip()
        params = dict(meta.get("params") or {})
        if "reference_file" in vals:
            params["reference_file"] = str(vals["reference_file"] or "").strip()
        if not prompt_text:
            return {"ok": False, "error": "任务提示词不能为空"}
        return await self.start_web_tool_job(
            group_id=group_id,
            tool_id=tool_id,
            actor_member_id=str(meta.get("actor_member_id") or ""),
            actor_name=str(meta.get("actor_name") or "群主"),
            title=title,
            prompt_text=prompt_text,
            params=params,
            run_submit_inline=run_submit_inline,
        )

    async def _submit_job_to_browser(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_external_job(job_id)
        if not job or job.get("status") in TERMINAL_JOB_STATUSES:
            return job or {}
        tool = self.get_web_tool(job["tool_id"])
        grp = self.db.get_group(job["group_id"])
        if not tool or not grp:
            return self.db.update_external_job(job_id, {"status": "failed", "error_text": "工具或协作组已不存在"}) or job

        bridge = self.get_browser_bridge_config()
        folder = str(grp.get("folder_path") or (self.db.workspaces_dir / job["group_id"]))
        loop = asyncio.get_running_loop()

        submit_prompt = job["prompt_text"]
        ref_file = str((job.get("params") or {}).get("reference_file") or "").strip()
        if ref_file:
            submit_prompt = f"{submit_prompt}\n(Reference asset: {ref_file})"

        res = await loop.run_in_executor(
            None,
            lambda: self._submit_fn(
                tool_id=job["tool_id"],
                tool_name=tool["name_zh"],
                target_url=tool["target_url"],
                prompt_text=submit_prompt,
                workspace_dir=folder,
                output_subdir=tool["output_subdir"],
                host_mode=bridge["host_mode"],
                cdp_port=bridge["cdp_port"],
                preferred_target_id=job.get("tab_target_id") or "",
                url_keywords=tool.get("url_keywords") or [],
            ),
        )

        if res.get("ok"):
            updated = self.db.update_external_job(
                job_id,
                {
                    "status": "running",
                    "submitted_at": now_iso(),
                    "tab_target_id": str(res.get("tab_target_id") or job.get("tab_target_id") or ""),
                    "tab_url": str(res.get("tab_url") or tool["target_url"]),
                    "progress_text": str(res.get("progress_text") or f"已提交到 {tool['name_zh']}，后台监视进展中…"),
                    "needs_user_action": False,
                    "user_action_reason": "",
                    "error_text": "",
                },
            )
            assert updated is not None
            return self._sync_job_to_chat_and_ws(updated)

        reason = str(res.get("reason") or res.get("error") or f"向 {tool['name_zh']} 提交任务失败，请点击「切到网页查看」检查页面状态。")
        updated = self.db.update_external_job(
            job_id,
            {
                "status": "needs_user_action",
                "tab_target_id": str(res.get("tab_target_id") or job.get("tab_target_id") or ""),
                "tab_url": str(res.get("tab_url") or tool["target_url"]),
                "needs_user_action": True,
                "user_action_reason": reason,
                "progress_text": f"已暂停等待你处理：{reason}",
            },
        )
        assert updated is not None
        self._sync_job_to_chat_and_ws(updated)
        await self._notify_user_action_needed(updated, reason)
        return updated

    # -------------------- Background Polling & Completion Handoff --------------------
    def start_monitor(self) -> None:
        if self._monitor_task and not self._monitor_task.done():
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _loop() -> None:
            while True:
                try:
                    await self.poll_active_jobs_once()
                    await asyncio.sleep(5.0)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    self.db.log_diagnostic("外部网页任务巡检异常", str(exc), level="warn")
                    await asyncio.sleep(10.0)

        self._monitor_task = asyncio.create_task(_loop())

    def stop_monitor(self) -> None:
        if self._monitor_task and not self._monitor_task.done():
            self._monitor_task.cancel()
        self._monitor_task = None

    async def poll_active_jobs_once(self, *, force: bool = False) -> list[dict[str, Any]]:
        active = self.db.list_external_jobs(statuses=["running"], limit=30)
        results: list[dict[str, Any]] = []
        now_ts = time.time()
        for job in active:
            tool = self.get_web_tool(job["tool_id"])
            interval = int((tool or {}).get("poll_interval_sec") or 15)
            # Check updated_at spacing unless forced
            if not force and job.get("updated_at"):
                try:
                    import datetime as _dt
                    dt_upd = _dt.datetime.strptime(job["updated_at"], "%Y-%m-%d %H:%M:%S")
                    if (now_ts - dt_upd.timestamp()) < interval:
                        continue
                except Exception:
                    pass
            res = await self.poll_single_job(job["id"])
            if res:
                results.append(res)
        return results

    async def poll_single_job(self, job_id: str) -> dict[str, Any] | None:
        job = self.db.get_external_job(job_id)
        if not job or job.get("status") in TERMINAL_JOB_STATUSES:
            return job
        tool = self.get_web_tool(job["tool_id"])
        grp = self.db.get_group(job["group_id"])
        if not tool or not grp:
            return job

        # Timeout check
        timeout_sec = int(tool.get("timeout_sec") or 600)
        if job.get("started_ts") and (time.time() - float(job["started_ts"])) > timeout_sec:
            updated = self.db.update_external_job(
                job_id,
                {
                    "status": "failed",
                    "error_text": f"超过最长等待时间（{timeout_sec // 60} 分钟），网页端尚未完成产出。你可以点「切到网页查看」确认或点「重试」。",
                    "progress_text": "等待超时",
                    "needs_user_action": False,
                    "finished_at": now_iso(),
                },
            )
            assert updated is not None
            self._sync_job_to_chat_and_ws(updated)
            await self._notify_owner_job_outcome(updated)
            return updated

        bridge = self.get_browser_bridge_config()
        folder = str(grp.get("folder_path") or (self.db.workspaces_dir / job["group_id"]))
        before_set = set(str(x) for x in (job.get("before_files") or []))
        loop = asyncio.get_running_loop()

        poll_res = await loop.run_in_executor(
            None,
            lambda: self._poll_fn(
                tool_id=job["tool_id"],
                tool_name=tool["name_zh"],
                target_url=tool["target_url"],
                workspace_dir=folder,
                output_subdir=tool["output_subdir"],
                before_files=before_set,
                started_at=float(job.get("started_ts") or time.time()),
                host_mode=bridge["host_mode"],
                cdp_port=bridge["cdp_port"],
                tab_target_id=job.get("tab_target_id") or "",
                url_keywords=tool.get("url_keywords") or [],
                allow_external_import=True,
            ),
        )

        st = str(poll_res.get("state") or "running")
        out_files = list(poll_res.get("output_files") or [])
        merged_files = list(dict.fromkeys([*(job.get("output_files") or []), *out_files]))

        if st == "completed":
            updated = self.db.update_external_job(
                job_id,
                {
                    "status": "completed",
                    "progress_text": str(poll_res.get("progress_text") or f"已完成并取回 {len(merged_files)} 个成品文件"),
                    "tab_target_id": str(poll_res.get("tab_target_id") or job.get("tab_target_id") or ""),
                    "tab_url": str(poll_res.get("tab_url") or job.get("tab_url") or tool["target_url"]),
                    "output_files": merged_files,
                    "needs_user_action": False,
                    "user_action_reason": "",
                    "error_text": "",
                    "finished_at": now_iso(),
                },
            )
            assert updated is not None
            self._register_job_deliverables(grp, updated)
            self._sync_job_to_chat_and_ws(updated)
            self.db.add_external_audit_log(
                job["tool_id"],
                direction="tool_call",
                actor=job.get("actor_name") or "monitor",
                target=job["group_id"],
                summary=f"外部任务「{job['title']}」完成，取回 {len(merged_files)} 个文件",
                status="ok",
            )
            await self._notify_owner_job_outcome(updated)
            return updated

        if st == "failed":
            err_msg = str(poll_res.get("error") or f"{tool['name_zh']} 页面执行未成功")
            updated = self.db.update_external_job(
                job_id,
                {
                    "status": "failed",
                    "progress_text": str(poll_res.get("progress_text") or "执行失败"),
                    "error_text": err_msg,
                    "tab_target_id": str(poll_res.get("tab_target_id") or job.get("tab_target_id") or ""),
                    "tab_url": str(poll_res.get("tab_url") or job.get("tab_url") or tool["target_url"]),
                    "needs_user_action": False,
                    "finished_at": now_iso(),
                },
            )
            assert updated is not None
            self._sync_job_to_chat_and_ws(updated)
            await self._notify_owner_job_outcome(updated)
            return updated

        if st == "needs_user_action":
            reason = str(poll_res.get("reason") or f"{tool['name_zh']} 需要你在浏览器中手动处理后继续")
            was_already_paused = job.get("status") == "needs_user_action"
            updated = self.db.update_external_job(
                job_id,
                {
                    "status": "needs_user_action",
                    "needs_user_action": True,
                    "user_action_reason": reason,
                    "progress_text": f"暂停等待处理：{reason}",
                    "tab_target_id": str(poll_res.get("tab_target_id") or job.get("tab_target_id") or ""),
                    "tab_url": str(poll_res.get("tab_url") or job.get("tab_url") or tool["target_url"]),
                },
            )
            assert updated is not None
            self._sync_job_to_chat_and_ws(updated)
            if not was_already_paused:
                await self._notify_user_action_needed(updated, reason)
            return updated

        # Still running — update progress in place
        updated = self.db.update_external_job(
            job_id,
            {
                "status": "running",
                "progress_text": str(poll_res.get("progress_text") or job.get("progress_text") or "网页处理中…"),
                "tab_target_id": str(poll_res.get("tab_target_id") or job.get("tab_target_id") or ""),
                "tab_url": str(poll_res.get("tab_url") or job.get("tab_url") or tool["target_url"]),
                "output_files": merged_files,
                "needs_user_action": False,
            },
        )
        assert updated is not None
        return self._sync_job_to_chat_and_ws(updated)

    def _register_job_deliverables(self, grp: dict[str, Any], job: dict[str, Any]) -> None:
        files = list(job.get("output_files") or [])
        if not files:
            return
        fresh_grp = self.db.get_group(grp["id"]) or grp
        dlvs = list(fresh_grp.get("deliverables") or [])
        existing_paths = {str(d.get("rel_path") or "") for d in dlvs}
        msg_no = 0
        if job.get("msg_id"):
            m_row = self.db.get_message(job["msg_id"])
            if m_row:
                msg_no = int(m_row.get("msg_no") or 0)
        changed = False
        for rel_p in files:
            rp = str(rel_p or "").strip()
            if not rp or rp in existing_paths:
                continue
            dlvs.append(
                {
                    "id": f"dlv-{job['id']}-{len(dlvs)+1}",
                    "title": pathlib.Path(rp).name,
                    "rel_path": rp,
                    "author": job.get("tool_name") or job["tool_id"],
                    "msg_no": msg_no,
                    "trust_status": "self_checked",
                    "updated_at": now_hm(),
                }
            )
            existing_paths.add(rp)
            changed = True
        if changed:
            upd_g = self.db.update_group(grp["id"], {"deliverables": dlvs})
            if upd_g:
                self._emit_ws("group_updated", {"group": upd_g})

    async def _notify_user_action_needed(self, job: dict[str, Any], reason: str) -> None:
        grp = self.db.get_group(job["group_id"])
        gname = (grp or {}).get("name") or job["group_id"]
        if self._user_comm:
            try:
                await self._user_comm.dispatch_notification(
                    group_id=job["group_id"],
                    group_name=gname,
                    caller_role="system",
                    caller_id=job["tool_id"],
                    caller_name=job.get("tool_name") or job["tool_id"],
                    tier="L2",
                    title=f"外部网页任务「{job['title']}」需要你处理",
                    body=f"{reason}\n请回到 UniTable 点击任务卡上的「切到网页查看」处理完成后点「处理好了，继续」。",
                    action_type="confirm",
                    ref_kind="external_job",
                    ref_id=job["id"],
                )
            except Exception:
                pass
        elif self._orch:
            try:
                self._orch.notify_system("cards", f"{gname} 外部网页任务需处理", reason[:100], job["group_id"])
            except Exception:
                pass

    async def _notify_owner_job_outcome(self, job: dict[str, Any]) -> None:
        if job.get("owner_notified"):
            return
        self.db.update_external_job(job["id"], {"owner_notified": True})
        if not self._orch:
            return
        grp = self.db.get_group(job["group_id"])
        if not grp or grp.get("archived"):
            return
        owner = next((m for m in (grp.get("members") or []) if m.get("is_owner")), None)
        if not owner:
            return
        if job.get("status") == "completed":
            files = list(job.get("output_files") or [])
            files_txt = "\n".join(f"- `{p}`" for p in files) if files else "（网页端已显示完成，暂未检测到新下载文件）"
            handoff_text = (
                f"@{owner['name']} 【外部网页任务已完成】\n"
                f"- 工具：{job.get('tool_name') or job['tool_id']}\n"
                f"- 任务：{job.get('title')}\n"
                f"- 进展摘要：{job.get('progress_text') or '已完成'}\n"
                f"- 已取回本协作组目录的文件：\n{files_txt}\n\n"
                f"请向用户简明汇报上述外部任务成果，并决定是否推进下一步。"
            )
        else:
            handoff_text = (
                f"@{owner['name']} 【外部网页任务未成功】\n"
                f"- 工具：{job.get('tool_name') or job['tool_id']}\n"
                f"- 任务：{job.get('title')}\n"
                f"- 失败原因：{job.get('error_text') or '网页端执行异常'}\n\n"
                f"请向用户说明情况，并视情况建议调整提示词重试或切换其他方案。"
            )
        try:
            await self._orch.send_user_message(
                group_id=job["group_id"],
                text=handoff_text,
                explicit_targets=[owner["name"]],
            )
        except Exception as exc:
            self.db.log_diagnostic("外部网页任务完成后唤醒群主失败", str(exc), level="warn")

    # -------------------- User Interactive Actions on a Job Card --------------------
    async def focus_job_tab(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_external_job(job_id)
        if not job:
            return {"ok": False, "error": "未找到对应的外部任务"}
        tool = self.get_web_tool(job["tool_id"])
        bridge = self.get_browser_bridge_config()
        target_url = job.get("tab_url") or (tool or {}).get("target_url") or ""
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self._open_tab_fn(
                target_url=target_url,
                host_mode=bridge["host_mode"],
                cdp_port=bridge["cdp_port"],
                preferred_target_id=job.get("tab_target_id") or "",
                url_keywords=(tool or {}).get("url_keywords") or [],
                sw_id=job["tool_id"],
            ),
        )
        if res.get("ok") and res.get("target_id"):
            self.db.update_external_job(job_id, {"tab_target_id": str(res["target_id"])})
        return res

    async def refresh_job(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_external_job(job_id)
        if not job:
            return {"ok": False, "error": "未找到对应的外部任务"}
        if job.get("status") in TERMINAL_JOB_STATUSES:
            return {"ok": True, "job": job}
        updated = await self.poll_single_job(job_id)
        return {"ok": True, "job": updated or job}

    async def resume_job(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_external_job(job_id)
        if not job:
            return {"ok": False, "error": "未找到对应的外部任务"}
        if not job.get("submitted_at"):
            self.db.update_external_job(
                job_id,
                {
                    "status": "submitting",
                    "needs_user_action": False,
                    "user_action_reason": "",
                    "error_text": "",
                    "progress_text": "正在重新向网页提交任务…",
                },
            )
            updated = await self._submit_job_to_browser(job_id)
            return {"ok": True, "job": updated}
        self.db.update_external_job(
            job_id,
            {
                "status": "running",
                "needs_user_action": False,
                "user_action_reason": "",
                "progress_text": "已恢复监视，正在检查网页最新进展…",
            },
        )
        updated = await self.poll_single_job(job_id)
        return {"ok": True, "job": updated or job}

    async def retry_job(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_external_job(job_id)
        if not job:
            return {"ok": False, "error": "未找到对应的外部任务"}
        grp = self.db.get_group(job["group_id"])
        folder = str((grp or {}).get("folder_path") or (self.db.workspaces_dir / job["group_id"]))
        self.db.update_external_job(
            job_id,
            {
                "status": "submitting",
                "submitted_at": "",
                "needs_user_action": False,
                "user_action_reason": "",
                "error_text": "",
                "finished_at": "",
                "owner_notified": False,
                "started_ts": time.time(),
                "before_files": sorted(snapshot_workspace_files(folder)),
                "progress_text": "正在重新提交到外部网页工具…",
            },
        )
        updated = await self._submit_job_to_browser(job_id)
        return {"ok": True, "job": updated}

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_external_job(job_id)
        if not job:
            return {"ok": False, "error": "未找到对应的外部任务"}
        updated = self.db.update_external_job(
            job_id,
            {
                "status": "cancelled",
                "needs_user_action": False,
                "user_action_reason": "",
                "progress_text": "已由用户取消监视",
                "finished_at": now_iso(),
            },
        )
        assert updated is not None
        self._sync_job_to_chat_and_ws(updated)
        return {"ok": True, "job": updated}
