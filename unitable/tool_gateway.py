"""Unified Scoped Local Platform Tool Gateway & MCP JSON-RPC Server (`S18-v0.1`).

Separates OS filesystem/shell permissions from UniTable Platform Data Scopes:
- `global_control`: Global Butler (active groups overview, on-demand group detail & message slices,
  archived group search, cross-layer memory, authorized external inbox).
- `group_isolated`: Single-group Owner / PM / Worker (strictly confined to own `group_id` and
  `workspace_root`; cross-group queries are rejected by backend code).
- `network_parent`: Reserved for future P2 parent-child group milestone visibility.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import secrets
import threading
from dataclasses import dataclass
from typing import Any

from .policy import classify_software_connection_kind, is_within_allowed_roots
from .platform_tools_p2 import (
    extract_workspace_document,
    list_workspace_checkpoints,
    safe_evaluate_calc,
    search_layered_memory,
    summarize_table_column,
)
from .toolkit import (
    build_toolkit_index_markdown,
    list_toolkit_assets,
    lookup_toolkit_spec,
    read_toolkit_asset,
    validate_action_payload,
)


@dataclass(frozen=True)
class PlatformScope:
    scope_kind: str  # "global_control" | "group_isolated" | "network_parent"
    scope_id: str  # "butler" or group_id
    group_id: str = ""
    actor_role: str = "worker"  # "butler" | "owner" | "pm" | "worker"
    actor_name: str = ""
    workspace_root: str = ""
    authorized_external_tools: tuple[str, ...] = ()
    child_group_ids: tuple[str, ...] = ()
    member_id: str = ""
    denied_subpaths: tuple[str, ...] = ()

    def cache_key(self) -> str:
        raw = json.dumps(
            {
                "k": self.scope_kind,
                "s": self.scope_id,
                "g": self.group_id,
                "r": self.actor_role,
                "a": self.actor_name,
                "m": self.member_id,
                "w": self.workspace_root,
                "e": list(self.authorized_external_tools),
                "c": list(self.child_group_ids),
                "d": list(self.denied_subpaths),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _write_text_mode_0600(path: pathlib.Path, content: str) -> None:
    """Atomically write sensitive JSON file with 0600 permissions on POSIX from creation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    raw = content.encode("utf-8")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, raw)
        finally:
            os.close(fd)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class ScopeTokenStore:
    """Process-scoped loopback tokens stored under `<data_dir>/runtime_scopes/` (0600, outside project folders)."""

    def __init__(self, data_dir: pathlib.Path):
        self._dir = pathlib.Path(data_dir).expanduser().resolve() / "runtime_scopes"
        self._lock = threading.Lock()
        self._by_token: dict[str, PlatformScope] = {}
        self._token_by_key: dict[str, str] = {}
        self._issued_files: set[pathlib.Path] = set()
        self._prune_stale_files()

    def _prune_stale_files(self) -> None:
        """Remove stale scope token files left behind by previous server processes."""
        if not self._dir.exists():
            return
        try:
            for p in self._dir.glob("*.json"):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
        except OSError:
            pass

    def cleanup(self) -> None:
        with self._lock:
            files = list(self._issued_files)
            self._issued_files.clear()
            self._by_token.clear()
            self._token_by_key.clear()
        for p in files:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    def issue(self, scope: PlatformScope, gateway_url: str = "") -> tuple[str, str]:
        with self._lock:
            self._dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self._dir, 0o700)
            except OSError:
                pass
            skey = scope.cache_key()
            tok = self._token_by_key.get(skey)
            if not tok or tok not in self._by_token:
                tok = f"slt_{secrets.token_hex(24)}"
                self._by_token[tok] = scope
                self._token_by_key[skey] = tok
            safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{scope.scope_kind}_{scope.scope_id}_{skey[:8]}")
            tok_path = self._dir / f"{safe_name}.json"
            payload = {
                "token": tok,
                "gateway_url": (gateway_url or "").rstrip("/"),
                "scope_kind": scope.scope_kind,
                "scope_id": scope.scope_id,
                "group_id": scope.group_id,
                "actor_role": scope.actor_role,
                "member_id": scope.member_id,
            }
            _write_text_mode_0600(tok_path, json.dumps(payload, ensure_ascii=False))
            self._issued_files.add(tok_path)
            return tok, str(tok_path)

    def verify(self, token: str) -> PlatformScope | None:
        t = (token or "").strip()
        if not t:
            return None
        with self._lock:
            return self._by_token.get(t)


_FORBIDDEN_CROSS_GROUP_PARTS = frozenset({".unitable", "blind_drafts", "runtime_scopes", ".git", "node_modules", "__pycache__", ".venv", "venv"})
_FORBIDDEN_CROSS_GROUP_NAMES = frozenset({"external_secrets.json", ".env", ".env.local"})


def _is_hidden_or_forbidden_rel(rel_parts: tuple[str, ...]) -> bool:
    for p in rel_parts:
        low = p.lower()
        if low in _FORBIDDEN_CROSS_GROUP_PARTS or p.startswith("."):
            return True
    if rel_parts:
        nm = rel_parts[-1].lower()
        if nm in _FORBIDDEN_CROSS_GROUP_NAMES or nm.endswith(".db"):
            return True
    return False


def _merge_group_deliverables(grp: dict[str, Any]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    ledger = grp.get("matter_ledger") or {}
    for pool in (grp.get("deliverables") or [], ledger.get("deliverables") or []):
        for dl in pool:
            if not isinstance(dl, dict):
                continue
            rp = str(dl.get("rel_path") or dl.get("path") or "").strip()
            key = rp or str(dl.get("id") or dl.get("title") or "")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            out.append(dl)
    return out


def _norm_folder(path_str: str) -> str:
    raw = (path_str or "").strip()
    if not raw:
        return ""
    try:
        return str(pathlib.Path(raw).expanduser().resolve())
    except Exception:
        return raw


def _group_status_summary(db: Any, g: dict[str, Any]) -> dict[str, Any]:
    gid = g["id"]
    members = g.get("members") or db.list_members(group_id=gid)
    msgs = db.list_messages(gid)
    plan = g.get("plan") or []
    done_cnt = sum(1 for s in plan if isinstance(s, dict) and s.get("status") == "done")
    total_cnt = len(plan)
    running_names = [m["name"] for m in members if m.get("state") in ("running", "thinking", "busy")]
    paused_all = bool(g.get("all_paused")) or (bool(members) and all(m.get("state") == "paused" for m in members))

    pending_cards: list[dict[str, Any]] = []
    for m in msgs:
        card = m.get("card")
        if isinstance(card, dict) and card.get("status") == "pending":
            ck = str(card.get("card_kind") or "")
            if ck not in ("sandbox_preview", "notice", "snapshot_card"):
                pending_cards.append(
                    {
                        "msg_no": m.get("msg_no", 0),
                        "msg_id": m.get("id", ""),
                        "card_kind": ck,
                        "title": str(card.get("title") or card.get("question") or card.get("group_name") or ck),
                    }
                )

    last_msg = msgs[-1] if msgs else None
    last_time = str((last_msg or {}).get("created_at") or g.get("updated_at") or g.get("created_at") or "")
    if g.get("archived"):
        state_lbl = "已归档"
    elif pending_cards or g.get("needs_me"):
        state_lbl = "等你确认"
    elif running_names:
        state_lbl = f"运行中({len(running_names)}人)"
    elif paused_all:
        state_lbl = "已暂停"
    elif total_cnt > 0 and done_cnt == total_cnt:
        state_lbl = "已完成"
    else:
        state_lbl = "空闲"

    return {
        "group_id": gid,
        "name": g.get("name", ""),
        "goal": str(g.get("goal") or "")[:120],
        "archived": bool(g.get("archived")),
        "folder_path": str(g.get("folder_path") or ""),
        "norm_folder": _norm_folder(str(g.get("folder_path") or "")),
        "status_label": state_lbl,
        "status_text": str(g.get("status_text") or ""),
        "plan_done": done_cnt,
        "plan_total": total_cnt,
        "pending_count": len(pending_cards),
        "pending_cards": pending_cards[:6],
        "running_count": len(running_names),
        "running_members": running_names,
        "member_count": len(members),
        "message_count": len(msgs),
        "pm_board": g.get("pm_board"),
        "updated_at": last_time[:19],
    }


def build_active_groups_index_for_butler(db: Any) -> tuple[str, list[dict[str, Any]]]:
    """Tier-0 thin active-groups index for Global Butler (omits archived groups; flags shared-folder overlaps)."""
    all_groups = db.list_groups(include_archived=True)
    active_raw = [g for g in all_groups if not g.get("archived")]
    archived_cnt = len(all_groups) - len(active_raw)

    rows = [_group_status_summary(db, g) for g in active_raw]
    folder_groups: dict[str, list[str]] = {}
    for r in rows:
        nf = r["norm_folder"]
        if nf:
            folder_groups.setdefault(nf, []).append(r["name"])

    for r in rows:
        nf = r["norm_folder"]
        peers = [nm for nm in folder_groups.get(nf, []) if nm != r["name"]] if nf else []
        r["shared_folder_peers"] = peers

    if not rows:
        lines = ["- (No active collaboration groups yet)"]
    else:
        lines = [
            "| Group ID | Name | Status | Plan | Pending | Folder | Goal | Updated |",
            "| :--- | :--- | :--- | :---: | :---: | :--- | :--- | :--- |",
        ]
        for r in rows[:30]:
            plan_s = f"{r['plan_done']}/{r['plan_total']}" if r["plan_total"] else "-"
            pend_s = str(r["pending_count"]) if r["pending_count"] else "0"
            folder_short = pathlib.Path(r["folder_path"]).name if r["folder_path"] else "-"
            if r["shared_folder_peers"]:
                folder_short += f" [SHARED WITH: {', '.join(r['shared_folder_peers'][:3])}]"
            goal_s = r["goal"].replace("|", " ").replace("\n", " ")[:60]
            lines.append(
                f"| `{r['group_id']}` | {r['name']} | {r['status_label']} | {plan_s} | {pend_s} | {folder_short} | {goal_s} | {r['updated_at']} |"
            )

    if archived_cnt > 0:
        lines.append(
            f"(Note: {archived_cnt} archived group(s) are omitted from this active overview; use `search-groups` on demand if the user asks about past/archived work.)"
        )
    return "\n".join(lines), rows


class PlatformToolGateway:
    """Single real-time backend gateway serving both MCP JSON-RPC and thin `unitable-tool` CLI calls."""

    def __init__(self, db: Any, data_dir: pathlib.Path, external_tools: Any = None):
        self.db = db
        self.data_dir = pathlib.Path(data_dir).expanduser().resolve()
        self.external_tools = external_tools
        self.token_store = ScopeTokenStore(data_dir)
        self._gateway_url = ""
        self._loaded_skills_lock = threading.Lock()
        self._loaded_skills_by_scope: dict[str, list[dict[str, str]]] = {}
        self._emitted_actions_by_scope: dict[str, list[dict[str, Any]]] = {}

    def drain_loaded_skills(self, scope: PlatformScope) -> list[dict[str, str]]:
        with self._loaded_skills_lock:
            return list(self._loaded_skills_by_scope.pop(scope.cache_key(), []))

    def drain_emitted_actions(self, scope: PlatformScope) -> list[dict[str, Any]]:
        with self._loaded_skills_lock:
            return list(self._emitted_actions_by_scope.pop(scope.cache_key(), []))

    def cleanup(self) -> None:
        self.token_store.cleanup()

    def set_external_tools(self, manager: Any) -> None:
        self.external_tools = manager

    def set_gateway_url(self, url: str) -> None:
        self._gateway_url = (url or "").rstrip("/")

    def get_gateway_url(self) -> str:
        return self._gateway_url

    def issue_token_for_scope(self, scope: PlatformScope) -> tuple[str, str]:
        return self.token_store.issue(scope, gateway_url=self._gateway_url)

    def verify_token(self, token: str) -> PlatformScope | None:
        return self.token_store.verify(token)

    def _resolve_group_by_ref(self, group_ref: str, *, include_archived: bool = True) -> dict[str, Any]:
        ref = (group_ref or "").strip()
        if not ref:
            raise ValueError("请指定目标协作组的名称或编号。")
        direct = self.db.get_group(ref)
        if direct and (include_archived or not direct.get("archived")):
            return direct
        groups = self.db.list_groups(include_archived=include_archived)
        low = ref.lower()
        exact = [g for g in groups if str(g.get("name") or "").strip().lower() == low]
        if len(exact) == 1:
            return exact[0]
        partial = [g for g in groups if low in str(g.get("name") or "").lower() or low in str(g.get("id") or "").lower()]
        if len(partial) == 1:
            return partial[0]
        if len(partial) > 1:
            choices = "、".join(f"「{g['name']}」({g['id']})" for g in partial[:6])
            raise ValueError(f"找到多个名称相近的协作组：{choices}，请指定更准确的群名或编号。")
        raise ValueError(f"未找到与「{ref}」匹配的协作组。")

    def _assert_can_read_group(self, scope: PlatformScope, target_group_id: str, *, need_messages: bool = False) -> None:
        if scope.scope_kind == "global_control":
            return
        if scope.scope_kind == "group_isolated":
            if target_group_id != scope.group_id:
                raise PermissionError("当前成员仅具备本协作组隔离视野，平台已拦截跨组读取请求。")
            return
        if scope.scope_kind == "network_parent":
            if target_group_id == scope.group_id:
                return
            if target_group_id in scope.child_group_ids:
                if need_messages:
                    raise PermissionError("父子委托视野仅允许查看子协作组里程碑与交付物，不允许直接读取子群过程聊天。")
                return
            raise PermissionError("目标协作组不在当前委托视野范围内。")
        raise PermissionError("未知的平台数据视野类型，默认拒绝访问。")

    def list_tools_for_scope(self, scope: PlatformScope) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        if scope.scope_kind == "global_control":
            tools.extend(
                [
                    {
                        "name": "groups_overview",
                        "description": "List live status, plan progress, pending card count, and folder overlap of active collaboration groups (pass include_archived=true to also list archived groups).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "include_archived": {"type": "boolean", "default": False},
                            },
                        },
                    },
                    {
                        "name": "group_detail",
                        "description": "Inspect live structured detail of a collaboration group by name or ID (plan steps, PM board, member states, pending confirmation cards, deliverables, consensus, and project wiki index). Read-only; wakes no member.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "group_ref": {"type": "string", "description": "Group name or ID"},
                            },
                            "required": ["group_ref"],
                        },
                    },
                    {
                        "name": "group_messages",
                        "description": "Read a verbatim slice of messages from a collaboration group (active or archived) by #start-#end range, keyword, or latest N messages.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "group_ref": {"type": "string", "description": "Group name or ID"},
                                "range_expr": {"type": "string", "description": "Optional message range like '12' or '10-20'"},
                                "keyword": {"type": "string", "description": "Optional keyword filter"},
                                "limit": {"type": "integer", "default": 12},
                            },
                            "required": ["group_ref"],
                        },
                    },
                    {
                        "name": "search_groups",
                        "description": "Search across both active and archived collaboration groups by keyword matching group name, goal, consensus, or message text.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "Search keyword"},
                                "include_archived": {"type": "boolean", "default": True},
                                "limit": {"type": "integer", "default": 15},
                            },
                            "required": ["query"],
                        },
                    },
                    {
                        "name": "group_files",
                        "description": "List registered deliverables and readable workspace files inside a specific collaboration group (read-only; excludes internal `.unitable/` and secret files).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "group_ref": {"type": "string", "description": "Group name or ID"},
                                "subdir": {"type": "string", "default": "", "description": "Optional relative subdirectory inside the group workspace"},
                                "limit": {"type": "integer", "default": 40},
                            },
                            "required": ["group_ref"],
                        },
                    },
                    {
                        "name": "read_group_file",
                        "description": "Read a deliverable or workspace file from a collaboration group in paginated chunks without 200-char truncation (read-only; supports .md, .txt, .pdf, .docx, .xlsx, .csv, etc.).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "group_ref": {"type": "string", "description": "Group name or ID"},
                                "rel_path": {"type": "string", "description": "Relative path of the file inside the target group's workspace (check `group_files` first)"},
                                "sheet": {"type": "string", "default": ""},
                                "start": {"type": "integer", "default": 0, "description": "Starting line/row index (0-based)"},
                                "limit": {"type": "integer", "default": 120, "description": "Number of lines/rows to read per page (max 300)"},
                            },
                            "required": ["group_ref", "rel_path"],
                        },
                    },
                ]
            )
        else:
            tools.extend(
                [
                    {
                        "name": "group_detail",
                        "description": "Inspect structured status, plan steps, deliverables, and consensus of the current collaboration group.",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                    {
                        "name": "group_messages",
                        "description": "Read messages from the current collaboration group by #start-#end range, keyword, or latest N.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "range_expr": {"type": "string"},
                                "keyword": {"type": "string"},
                                "limit": {"type": "integer", "default": 12},
                            },
                        },
                    },
                ]
            )

        tools.append(
            {
                "name": "search_memory",
                "description": "Search across global personal preferences, project wiki, and group consensus/history within the current scope.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "scope": {"type": "string", "enum": ["all", "global", "project"], "default": "all"},
                        "group_ref": {"type": "string"},
                        "limit": {"type": "integer", "default": 15},
                    },
                    "required": ["query"],
                },
            }
        )

        tools.append(
            {
                "name": "plan_get",
                "description": "Read the shared 3-level project task plan, teammates' assignments, unassigned backlog pool, or plan revision history for a group (read-only).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "view": {
                            "type": "string",
                            "enum": ["summary", "tree", "mine", "backlog", "revisions"],
                            "default": "tree",
                        },
                        "item_id": {"type": "string", "description": "Optional specific plan item ID"},
                        "assignee": {"type": "string", "description": "Optional member name filter"},
                        "group_ref": {"type": "string", "description": "Group name or ID (optional inside a group; required for Global Butler)"},
                    },
                },
            }
        )

        tools.append(
            {
                "name": "account_quota_status",
                "description": "Read-only summary of connected AI accounts' current quota, 5-hour/7-day reset windows, wallet balance, and reserve floor (never exposes credentials).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "sw_id": {"type": "string", "description": "Optional specific software ID to filter"},
                    },
                },
            }
        )

        if scope.authorized_external_tools:
            if "wechat_openclaw" in scope.authorized_external_tools:
                tools.append(
                    {
                        "name": "ext_inbox",
                        "description": "Read recent inbound messages from authorized external software connectors (e.g. WeChat OpenClaw).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "limit": {"type": "integer", "default": 10},
                                "keyword": {"type": "string", "default": ""},
                            },
                        },
                    }
                )
            if any(t != "wechat_openclaw" for t in scope.authorized_external_tools):
                tools.append(
                    {
                        "name": "ext_jobs",
                        "description": "Inspect live status, progress, and retrieved files of external web tool jobs (e.g. Google Flow) for the current group or scope.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "limit": {"type": "integer", "default": 15},
                            },
                        },
                    }
                )

        if scope.scope_kind == "group_isolated" and scope.workspace_root:
            tools.extend(
                [
                    {
                        "name": "extract_doc",
                        "description": "Extract readable text or tables from a local workspace file (.docx, .xlsx, .csv, .tsv, .pdf, .rtf, text).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "rel_path": {"type": "string"},
                                "sheet": {"type": "string"},
                                "start": {"type": "integer", "default": 0},
                                "limit": {"type": "integer", "default": 80},
                            },
                            "required": ["rel_path"],
                        },
                    },
                    {
                        "name": "calc",
                        "description": "Evaluate an arithmetic, statistical, or date expression deterministically via AST whitelist.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"expr": {"type": "string"}},
                            "required": ["expr"],
                        },
                    },
                    {
                        "name": "calc_col",
                        "description": "Compute sum/avg/median/min/max on a numeric column in a local .csv/.tsv/.xlsx file.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "rel_path": {"type": "string"},
                                "column": {"type": "string"},
                                "sheet": {"type": "string"},
                            },
                            "required": ["rel_path", "column"],
                        },
                    },
                    {
                        "name": "snapshot_list",
                        "description": "List named pre-change multi-file safety checkpoints in the current workspace.",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                ]
            )

        # Unified toolkit capabilities (same catalog, spec, Skills & validation entry as `unitable-tool`)
        tools.extend(
            [
                {
                    "name": "toolkit_list",
                    "description": "List all enabled frontend UI widgets, platform collaboration tools, and authorized external tools for the current scope (equivalent to `unitable-tool list`).",
                    "inputSchema": {"type": "object", "properties": {}},
                },
                {
                    "name": "toolkit_spec",
                    "description": "Read the exact camelCase field schema and example for any UI widget or platform action (e.g. `choice_card`, `form_card`, `matrix_card`, `checklist_card`, `butler_group_card`, `butler_dispatch_card`, `request_permission_change`, `contact_user`; equivalent to `unitable-tool spec`).",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Widget or platform tool ID"},
                        },
                        "required": ["name"],
                    },
                },
                {
                    "name": "toolkit_assets",
                    "description": "List available Skills/checklists with optional keyword filter (equivalent to `unitable-tool assets`).",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "keyword": {"type": "string", "default": ""},
                        },
                    },
                },
                {
                    "name": "toolkit_read_asset",
                    "description": "Read the full steps of a specific Skill/checklist by ID (equivalent to `unitable-tool read-asset`).",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "asset_id": {"type": "string", "description": "Skill/checklist ID"},
                        },
                        "required": ["asset_id"],
                    },
                },
                {
                    "name": "toolkit_emit",
                    "description": "Validate and submit any UniTable frontend UI widget or platform action payload using the exact same JSON schema as `unitable-tool emit` / `unitable-action` (e.g. `choice_card`, `form_card`, `matrix_card`, `butler_group_card`, `butler_dispatch_card`, `butler_message_owner`, `request_permission_change`, `contact_user`, `dispatch_step`, `update_plan`). Call `toolkit_spec` first if unsure of exact camelCase fields; returns immediate validation feedback so you can fix mistakes in-turn.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "payload": {
                                "type": "object",
                                "description": "Action or UI widget JSON object containing `type` and its required camelCase fields.",
                            },
                        },
                        "required": ["payload"],
                    },
                },
            ]
        )
        return tools

    def call_tool(self, scope: PlatformScope, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        name = (tool_name or "").strip().replace("-", "_")

        if name == "plan_get":
            from .plan_engine import build_plan_tree, format_plan_markdown

            ref = str(args.get("group_ref") or args.get("group") or scope.group_id or "").strip()
            if scope.scope_kind == "group_isolated" and not ref:
                ref = scope.group_id
            grp = self._resolve_group_by_ref(ref, include_archived=True)
            self._assert_can_read_group(scope, grp["id"], need_messages=False)
            items = self.db.list_plan_items(grp["id"])
            revs = self.db.list_plan_revisions(grp["id"], item_id=str(args.get("item_id") or "").strip(), limit=40)
            view = str(args.get("view") or "tree").strip().lower()
            assignee = str(args.get("assignee") or "").strip()
            if view == "mine" and not assignee:
                assignee = scope.actor_name
            md = format_plan_markdown(
                items,
                revs,
                view="tree" if view == "mine" else view,
                item_id=str(args.get("item_id") or "").strip(),
                assignee=assignee,
            )
            tree = build_plan_tree(items)
            return {
                "ok": True,
                "text": md,
                "data": {
                    "group_id": grp["id"],
                    "themes": tree["themes"],
                    "backlog": tree["backlog"],
                    "summary": tree["summary"],
                    "revisions": revs[:20],
                },
            }

        if name == "account_quota_status":
            from .quota_tracker import summarize_softwares_quota_for_agent

            sw_filter = str(args.get("sw_id") or "").strip()
            all_sw = self.db.list_softwares()
            if sw_filter:
                all_sw = [s for s in all_sw if s.get("id") == sw_filter]
            summary = summarize_softwares_quota_for_agent(all_sw)
            return {"ok": True, "text": summary["text"], "data": summary}

        if name == "groups_overview":
            if scope.scope_kind != "global_control":
                raise PermissionError("只有全局总控视野可以查看全平台协作组总览。")
            inc_arch = bool(args.get("include_archived", False))
            if not inc_arch:
                md, rows = build_active_groups_index_for_butler(self.db)
                return {"ok": True, "text": md, "data": {"groups": rows}}
            all_g = self.db.list_groups(include_archived=True)
            rows = [_group_status_summary(self.db, g) for g in all_g]
            lines = [
                f"- `{r['group_id']}` | {r['name']} | {r['status_label']} | 规划 {r['plan_done']}/{r['plan_total']} | 待确认 {r['pending_count']} | {r['goal']}"
                for r in rows
            ]
            return {"ok": True, "text": "\n".join(lines) or "当前暂无任何协作组。", "data": {"groups": rows}}

        if name == "group_detail":
            ref = str(args.get("group_ref") or args.get("group") or scope.group_id or "").strip()
            if scope.scope_kind == "group_isolated" and not ref:
                ref = scope.group_id
            grp = self._resolve_group_by_ref(ref, include_archived=True)
            self._assert_can_read_group(scope, grp["id"], need_messages=False)
            detail = self._build_group_detail(grp)
            return {"ok": True, "text": detail["markdown"], "data": detail["data"]}

        if name == "group_messages":
            ref = str(args.get("group_ref") or args.get("group") or scope.group_id or "").strip()
            if scope.scope_kind == "group_isolated" and not ref:
                ref = scope.group_id
            grp = self._resolve_group_by_ref(ref, include_archived=True)
            self._assert_can_read_group(scope, grp["id"], need_messages=True)
            range_expr = str(args.get("range_expr") or args.get("range") or "").strip()
            keyword = str(args.get("keyword") or "").strip()
            limit = max(1, min(40, int(args.get("limit") or 12)))
            res_m = self._read_group_messages(grp, range_expr=range_expr, keyword=keyword, limit=limit)
            return {"ok": True, "text": res_m["text"], "data": res_m["data"]}

        if name == "search_groups":
            if scope.scope_kind != "global_control":
                raise PermissionError("只有全局总控视野可以跨协作组（含已归档）检索。")
            q = str(args.get("query") or "").strip()
            if not q:
                raise ValueError("检索关键词不能为空。")
            inc_arch = bool(args.get("include_archived", True))
            limit = max(1, min(40, int(args.get("limit") or 15)))
            res_s = self._search_across_groups(q, include_archived=inc_arch, limit=limit)
            return {"ok": True, "text": res_s["text"], "data": res_s["data"]}

        if name == "group_files":
            if scope.scope_kind != "global_control":
                raise PermissionError("只有全局管家可以跨协作组只读查看成品与文件列表。")
            ref = str(args.get("group_ref") or args.get("group") or "").strip()
            grp = self._resolve_group_by_ref(ref, include_archived=True)
            subdir = str(args.get("subdir") or "").strip()
            limit = max(1, min(100, int(args.get("limit") or 40)))
            res_f = self._list_group_files(grp, subdir=subdir, limit=limit)
            return {"ok": True, "text": res_f["text"], "data": res_f["data"]}

        if name == "read_group_file":
            if scope.scope_kind != "global_control":
                raise PermissionError("只有全局管家可以跨协作组只读查看成品文件内容。")
            ref = str(args.get("group_ref") or args.get("group") or "").strip()
            rel_p = str(args.get("rel_path") or args.get("path") or "").strip()
            if not rel_p:
                raise ValueError("请指定要读取的文件相对路径 rel_path（可先运行 group-files 查看文件名）。")
            grp = self._resolve_group_by_ref(ref, include_archived=True)
            folder = str(grp.get("folder_path") or "").strip()
            if not folder:
                raise ValueError(f"协作组「{grp['name']}」未绑定本地目录。")
            ws_root = pathlib.Path(folder).expanduser().resolve()
            ok_p, reason_p = is_within_allowed_roots(rel_p, ws_root)
            if not ok_p:
                raise PermissionError(reason_p or "目标文件超出该协作组目录边界，已拦截。")
            cand = (ws_root / rel_p).resolve() if not pathlib.Path(rel_p).is_absolute() else pathlib.Path(rel_p).resolve()
            try:
                rel_parts = cand.relative_to(ws_root).parts
            except Exception as exc:
                raise PermissionError("目标文件超出该协作组目录边界，已拦截。") from exc
            if _is_hidden_or_forbidden_rel(rel_parts):
                raise PermissionError("出于隐私与隔离安全，不允许跨群读取内部目录或凭据文件。")
            start_i = max(0, int(args.get("start") or 0))
            limit_i = max(1, min(300, int(args.get("limit") or 120)))
            res = extract_workspace_document(
                ws_root,
                cand.relative_to(ws_root).as_posix(),
                sheet=str(args.get("sheet") or ""),
                start=start_i,
                limit=limit_i,
            )
            header = (
                f"# 协作组「{grp['name']}」(`{grp['id']}`) 文件只读预览：{res.get('rel_path')}（类型：{res.get('kind')}）\n"
                f"- 提示：如需通过微信将此文件作为附件发给用户，可在 `wechat_send_message` 中传入 `sourceGroup: \"{grp['id']}\"` 与 `filePath: \"{res.get('rel_path')}\"`。"
            )
            if res.get("sheets"):
                header += f"\n- 工作表：{', '.join(res['sheets'])}（当前：{res.get('active_sheet')}）"
            if res.get("truncated") or (int(res.get("total_rows") or 0) > start_i + limit_i):
                next_off = start_i + limit_i
                header += f"\n- 分页提示：当前仅显示第 {start_i}~{next_off} 段，如需继续阅读后文请传入 `--start {next_off} --limit {limit_i}`。"
            return {"ok": True, "text": f"{header}\n\n{res.get('text', '')}", "data": {"group_id": grp["id"], "group_name": grp["name"], **res}}

        if name == "search_memory":
            q = str(args.get("query") or "").strip()
            sc = str(args.get("scope") or "all").strip().lower()
            limit = max(1, min(40, int(args.get("limit") or 15)))
            target_gid = scope.group_id
            target_ws = scope.workspace_root
            gref = str(args.get("group_ref") or "").strip()
            if gref:
                grp = self._resolve_group_by_ref(gref, include_archived=True)
                self._assert_can_read_group(scope, grp["id"], need_messages=False)
                target_gid = grp["id"]
                target_ws = str(grp.get("folder_path") or "")
            res = search_layered_memory(
                db=self.db,
                workspace_root=target_ws,
                group_id=target_gid,
                query=q,
                scope=sc,
                limit=limit,
            )
            hits = res.get("hits") or []
            txt = (
                "\n".join(
                    f"- [{h['layer']}{' · ' + h['status'] if h.get('status') else ''}] {h['source']}: {h['snippet']}"
                    for h in hits
                )
                or f"未搜到与「{q}」相关的记忆条目。"
            )
            return {"ok": True, "text": txt, "data": res}

        if name == "ext_inbox":
            if not scope.authorized_external_tools:
                raise PermissionError("当前作用域未授权访问外部软件收件箱。")
            limit = max(1, min(50, int(args.get("limit") or 10)))
            kw = str(args.get("keyword") or "").strip().lower()
            rows = (
                self.external_tools.get_sanitized_inbox_snapshot(scope.scope_id, limit=50)
                if self.external_tools
                else []
            )
            if kw:
                rows = [
                    r
                    for r in rows
                    if kw in str(r.get("text") or "").lower()
                    or kw in str(r.get("sender_label") or "").lower()
                    or kw in str(r.get("sender_id") or "").lower()
                ]
            rows = rows[:limit]
            txt = (
                "\n".join(
                    f"[{r.get('created_at','')}] ({r.get('connector_id','wechat')}) {r.get('sender_label') or r.get('sender_id')} [{r.get('status','')}]: {r.get('text','')}"
                    for r in rows
                )
                or "暂无匹配的外部软件收件箱消息。"
            )
            return {"ok": True, "text": txt, "data": {"items": rows}}

        if name == "ext_jobs":
            limit = max(1, min(50, int(args.get("limit") or 15)))
            target_gid = "" if scope.scope_kind == "global_control" else scope.group_id
            jobs = self.db.list_external_jobs(group_id=target_gid, limit=limit)
            if not jobs:
                return {"ok": True, "text": "当前暂无外部网页工具任务记录。", "data": {"jobs": []}}
            lines = []
            for j in jobs:
                files_s = f" | 成品：{', '.join(j['output_files'])}" if j.get("output_files") else ""
                err_s = f" | 需处理：{j['user_action_reason']}" if j.get("needs_user_action") else (f" | 原因：{j['error_text']}" if j.get("error_text") else "")
                lines.append(
                    f"- `{j['id']}` | {j.get('tool_name') or j['tool_id']} | {j.get('title') or '未命名任务'} | 状态：{j.get('status')} | {j.get('progress_text') or ''}{files_s}{err_s}"
                )
            return {"ok": True, "text": "\n".join(lines), "data": {"jobs": jobs}}

        if name in ("extract_doc", "calc", "calc_col", "snapshot_list"):
            if name == "calc":
                res = safe_evaluate_calc(str(args.get("expr") or ""))
                return {"ok": True, "text": f"{res['expr']} = {res['formatted']}", "data": res}
            if not scope.workspace_root:
                raise ValueError("当前作用域未绑定本地工作区目录。")
            if name == "extract_doc":
                rel_p = str(args.get("rel_path") or "")
                ok_p, reason_p = is_within_allowed_roots(
                    rel_p,
                    scope.workspace_root,
                    denied_subpaths=list(scope.denied_subpaths),
                )
                if not ok_p:
                    raise PermissionError(reason_p)
                res = extract_workspace_document(
                    scope.workspace_root,
                    rel_p,
                    sheet=str(args.get("sheet") or ""),
                    start=int(args.get("start") or 0),
                    limit=int(args.get("limit") or 80),
                )
                header = f"# 文档解析：{res.get('rel_path')}（类型：{res.get('kind')}）"
                if res.get("sheets"):
                    header += f"\n工作表：{', '.join(res['sheets'])}（当前：{res.get('active_sheet')}）"
                return {"ok": True, "text": f"{header}\n{res.get('text', '')}", "data": res}
            if name == "calc_col":
                rel_p = str(args.get("rel_path") or "")
                ok_p, reason_p = is_within_allowed_roots(
                    rel_p,
                    scope.workspace_root,
                    denied_subpaths=list(scope.denied_subpaths),
                )
                if not ok_p:
                    raise PermissionError(reason_p)
                res = summarize_table_column(
                    scope.workspace_root,
                    rel_p,
                    str(args.get("column") or ""),
                    sheet=str(args.get("sheet") or ""),
                )
                return {"ok": True, "text": json.dumps(res, ensure_ascii=False, indent=2), "data": res}
            if name == "snapshot_list":
                items = list_workspace_checkpoints(scope.workspace_root, limit=20)
                txt = (
                    "\n".join(
                        f"- {it['id']} | {it.get('label','')} | {it.get('file_count',0)} 个文件 | {it.get('created_at','')} (by {it.get('actor','')})"
                        for it in items
                    )
                    or "当前工作区暂无命名安全快照。"
                )
                return {"ok": True, "text": txt, "data": {"checkpoints": items}}

        if name in ("toolkit_list", "list"):
            settings = self.db.get_settings() if hasattr(self.db, "get_settings") else {}
            disabled_ui = list((settings or {}).get("disabled_ui_tools") or [])
            prefs = self.db.get_current_preferences() if hasattr(self.db, "get_current_preferences") else {}
            has_topics = bool((prefs or {}).get("topics_en") or (prefs or {}).get("topics") or (prefs or {}).get("fixed_rules"))
            md = build_toolkit_index_markdown(
                has_pref_topics=has_topics,
                disabled_ui_tools=disabled_ui,
                authorized_external_tools=list(scope.authorized_external_tools),
                scope_kind=scope.scope_kind,
            )
            return {"ok": True, "text": md, "data": {"scope_kind": scope.scope_kind}}

        if name in ("toolkit_spec", "spec"):
            settings = self.db.get_settings() if hasattr(self.db, "get_settings") else {}
            disabled_ui = list((settings or {}).get("disabled_ui_tools") or [])
            target_name = str(args.get("name") or args.get("widget_type") or args.get("tool") or "").strip()
            ok, doc_or_err = lookup_toolkit_spec(
                target_name,
                disabled_ui_tools=disabled_ui,
                authorized_external_tools=list(scope.authorized_external_tools),
                scope_kind=scope.scope_kind,
            )
            if not ok:
                raise ValueError(doc_or_err)
            return {"ok": True, "text": doc_or_err, "data": {"name": target_name}}

        if name in ("toolkit_assets", "assets"):
            settings = self.db.get_settings() if hasattr(self.db, "get_settings") else {}
            disabled_sk = list((settings or {}).get("disabled_skills") or [])
            custom_chks = self.db.list_custom_assets("checklist") if hasattr(self.db, "list_custom_assets") else []
            kw = str(args.get("keyword") or args.get("query") or "").strip()
            md = list_toolkit_assets(
                custom_checklists=custom_chks,
                keyword=kw,
                workspace_root=scope.workspace_root,
                data_dir=self.data_dir,
                disabled_skills=disabled_sk,
            )
            return {"ok": True, "text": md, "data": {"keyword": kw}}

        if name in ("toolkit_read_asset", "read_asset"):
            from .skills_engine import lookup_and_render_skill

            settings = self.db.get_settings() if hasattr(self.db, "get_settings") else {}
            disabled_sk = list((settings or {}).get("disabled_skills") or [])
            custom_chks = self.db.list_custom_assets("checklist") if hasattr(self.db, "list_custom_assets") else []
            aid = str(args.get("asset_id") or args.get("id") or args.get("name") or "").strip()
            ok, content_or_err, sk_obj = lookup_and_render_skill(
                aid,
                workspace_root=scope.workspace_root,
                data_dir=self.data_dir,
                custom_checklists=custom_chks,
                disabled_skills=disabled_sk,
            )
            if not ok:
                raise ValueError(content_or_err)
            if sk_obj:
                sk_entry = {
                    "id": str(sk_obj.get("id") or aid),
                    "name": str(sk_obj.get("name") or aid),
                    "title": str(sk_obj.get("title") or sk_obj.get("name") or aid),
                }
                with self._loaded_skills_lock:
                    lst = self._loaded_skills_by_scope.setdefault(scope.cache_key(), [])
                    if all(x["name"] != sk_entry["name"] for x in lst):
                        lst.append(sk_entry)
                if hasattr(self.db, "increment_skill_usage"):
                    try:
                        self.db.increment_skill_usage([sk_entry["id"], sk_entry["name"]])
                    except Exception:
                        pass
            return {"ok": True, "text": content_or_err, "data": {"asset_id": aid, "skill": sk_obj.get("name") if sk_obj else aid}}

        if name in ("toolkit_emit", "emit"):
            settings = self.db.get_settings() if hasattr(self.db, "get_settings") else {}
            disabled_ui = list((settings or {}).get("disabled_ui_tools") or [])
            raw_payload = args.get("payload")
            if isinstance(raw_payload, str):
                try:
                    raw_payload = json.loads(raw_payload)
                except Exception as exc:
                    raise ValueError(f"payload 不是合法 JSON：{exc}") from exc
            if raw_payload is None and ("type" in args or "card_kind" in args):
                raw_payload = dict(args)
            if not isinstance(raw_payload, dict):
                raise ValueError("请提供合法的 payload 对象，且包含必填的 type 字段（如 choice_card、butler_group_card）。")
            payload = dict(raw_payload)
            if not payload.get("type") and payload.get("card_kind"):
                payload["type"] = payload["card_kind"]
            ok, msg = validate_action_payload(
                payload,
                disabled_ui_tools=disabled_ui,
                scope_kind=scope.scope_kind,
                actor_role=scope.actor_role,
                sender_name=scope.actor_name or "助手",
            )
            if not ok:
                if "仅限" in msg or "无权" in msg:
                    raise PermissionError(msg)
                raise ValueError(msg)

            atype = str(payload.get("type") or "").strip()
            if atype in ("butler_dispatch_card", "butler_message_owner"):
                t_ref = str(payload.get("targetGroup") or payload.get("groupId") or payload.get("groupName") or "").strip()
                grp = self._resolve_group_by_ref(t_ref, include_archived=True)
                if grp.get("archived"):
                    raise ValueError(f"协作组「{grp['name']}」已归档，平台不允许向已归档协作组发送指令或操作。")
                payload["targetGroup"] = grp["id"]

            with self._loaded_skills_lock:
                self._emitted_actions_by_scope.setdefault(scope.cache_key(), []).append(dict(payload))

            return {
                "ok": True,
                "text": f"已通过统一校验并提交「{atype}」，将在本轮回复结束后自动渲染或执行，无需在正文中重复手写 unitable-action 代码块。",
                "data": {"action": payload},
                "emitted_action": payload,
            }

        raise ValueError(f"未知的平台工具：{tool_name}")

    def _build_group_detail(self, grp: dict[str, Any]) -> dict[str, Any]:
        summary = _group_status_summary(self.db, grp)
        gid = grp["id"]
        members = grp.get("members") or self.db.list_members(group_id=gid)
        plan = grp.get("plan") or []
        consensus = grp.get("consensus") or []
        deliverables = _merge_group_deliverables(grp)
        pm_board = grp.get("pm_board") or {}

        wechat_authorized = bool(self.external_tools and self.external_tools.is_scope_authorized(gid))
        sw_cache: dict[str, dict[str, Any]] = {
            str(s.get("id") or ""): s for s in (self.db.list_softwares() or []) if isinstance(s, dict)
        }
        perm_cn_map = {"read": "只能看", "write": "能改文件", "exec": "能执行命令"}
        dc_cn_map = {"none": "关闭", "desktop": "仅桌面", "all": "桌面与远程"}

        lines = [
            f"# 协作组详情：{grp['name']}（`{gid}` · {summary['status_label']}）",
            f"- **主目标**：{grp.get('goal') or '（未填写）'}",
            f"- **绑定目录**：{grp.get('folder_path') or '（无独立目录）'}",
            f"- **外部软件授权**：微信通道（{'已授权' if wechat_authorized else '未授权'}）",
            f"- **总体状态**：{summary['status_text'] or summary['status_label']}（共 {summary['message_count']} 条消息，最近更新：{summary['updated_at']}）",
        ]
        if plan:
            lines.append("\n## 当前任务规划")
            for idx, st in enumerate(plan, 1):
                if not isinstance(st, dict):
                    continue
                ev = f" [依据 #{st['evidence_msg_no']}]" if st.get("evidence_msg_no") else ""
                owner_s = f" · 负责：{st['owner']}" if st.get("owner") else ""
                lines.append(f"{idx}. [{st.get('status','todo')}] {st.get('title','')}{owner_s}{ev}")
        if pm_board:
            lines.append("\n## 项目经理最新播报")
            if pm_board.get("goal_progress"):
                lines.append(f"- 进度：{pm_board['goal_progress']}")
            if pm_board.get("step_summary"):
                lines.append(f"- 摘要：{pm_board['step_summary']}")
            if pm_board.get("risks"):
                lines.append(f"- 风险：{pm_board['risks']}")
            if pm_board.get("needs_user"):
                lines.append(f"- 待你处理：{pm_board['needs_user']}")
        if summary["pending_cards"]:
            lines.append("\n## 待你确认事项")
            for pc in summary["pending_cards"]:
                lines.append(f"- #{pc['msg_no']} [{pc['card_kind']}] {pc['title']}")
        members_data: list[dict[str, Any]] = []
        if members:
            lines.append("\n## 成员当前状态与权限")
            for m in members:
                rk = "群主" if m.get("is_owner") else ("项目经理" if m.get("role_kind") == "pm" else "成员")
                m_perm = str(m.get("perm") or "read")
                m_dc = str(m.get("direct_user_contact_scope") or "none")
                m_sw_id = str(m.get("sw_id") or "")
                m_conn_kind = classify_software_connection_kind(sw_cache.get(m_sw_id))
                lines.append(
                    f"- {m['name']}（{rk} · 权限：{perm_cn_map.get(m_perm, m_perm)} [`{m_perm}`] · "
                    f"直联用户：{dc_cn_map.get(m_dc, m_dc)} [`{m_dc}`] · 软件：`{m_sw_id}` [{m_conn_kind}] · "
                    f"{m.get('state','idle')} · {m.get('action_text','空闲')}）"
                )
                members_data.append(
                    {
                        "id": m["id"],
                        "name": m["name"],
                        "role_kind": m.get("role_kind"),
                        "is_owner": bool(m.get("is_owner")),
                        "state": m.get("state"),
                        "action_text": m.get("action_text"),
                        "perm": m_perm,
                        "direct_user_contact_scope": m_dc,
                        "sw_id": m_sw_id,
                        "connection_kind": m_conn_kind,
                    }
                )
        if deliverables:
            lines.append("\n## 已登记交付物")
            for dl in deliverables[:15]:
                if isinstance(dl, dict):
                    rp = str(dl.get("rel_path") or dl.get("path") or "").strip()
                    title_s = str(dl.get("title") or rp or dl.get("id") or "")
                    rp_tag = f" (`{rp}`)" if rp and rp != title_s else ""
                    lines.append(f"- {title_s}{rp_tag} [{dl.get('trust_status') or dl.get('trust') or 'draft'}]")
        ws_files_preview = self._list_group_files(grp, limit=12).get("data", {}).get("files") or []
        if ws_files_preview:
            lines.append("\n## 工作区可读文件（可用 `group-files` / `read-group-file` 只读查看）")
            for fi in ws_files_preview[:12]:
                lines.append(f"- `{fi['rel_path']}`（{fi['size_label']}）")
        if consensus:
            lines.append("\n## 已确认共识")
            for c in consensus[-8:]:
                lines.append(f"- {str(c)[:180]}")

        wiki_excerpt = ""
        folder = str(grp.get("folder_path") or "").strip()
        if folder:
            for cand in (pathlib.Path(folder) / ".unitable" / "wiki" / "INDEX.md", pathlib.Path(folder) / ".unitable" / "wiki" / "index.md"):
                if cand.exists() and cand.is_file():
                    try:
                        wiki_excerpt = cand.read_text(encoding="utf-8", errors="replace")[:2500].strip()
                    except Exception:
                        wiki_excerpt = ""
                    break
        if wiki_excerpt:
            lines.append("\n## 项目百科导读（节选）")
            lines.append(wiki_excerpt)

        return {
            "markdown": "\n".join(lines),
            "data": {
                "summary": summary,
                "plan": plan,
                "pm_board": pm_board,
                "members": members_data,
                "wechat_authorized": wechat_authorized,
                "deliverables": deliverables[:20],
                "consensus": consensus[-10:],
                "has_wiki": bool(wiki_excerpt),
            },
        }

    def _read_group_messages(
        self,
        grp: dict[str, Any],
        *,
        range_expr: str = "",
        keyword: str = "",
        limit: int = 12,
    ) -> dict[str, Any]:
        msgs = self.db.list_messages(grp["id"])
        selected: list[dict[str, Any]] = []
        if range_expr:
            m = re.match(r"^#?(\d+)(?:\s*[-~]\s*#?(\d+))?$", range_expr)
            if m:
                s_no = int(m.group(1))
                e_no = int(m.group(2) or s_no)
                selected = [x for x in msgs if s_no <= int(x.get("msg_no") or 0) <= e_no]
            else:
                keyword = keyword or range_expr
        if keyword:
            kw_low = keyword.lower()
            pool = selected if selected else msgs
            selected = [
                x
                for x in pool
                if kw_low in str(x.get("text") or "").lower()
                or kw_low in str(x.get("sender_name") or "").lower()
                or kw_low in json.dumps(x.get("card") or {}, ensure_ascii=False).lower()
            ][-limit:]
        elif not range_expr:
            selected = msgs[-limit:]
        else:
            selected = selected[:limit]

        lines = [f"# 协作组「{grp['name']}」消息切片（共命中 {len(selected)} 条）"]
        compact: list[dict[str, Any]] = []
        # When an explicit message range is requested, allow richer text instead of 320-char truncation.
        per_msg_limit = 2500 if range_expr else 400
        total_budget = 14000
        used_chars = 0
        for x in selected:
            raw_t = str(x.get("text") or "").strip()
            txt = raw_t if range_expr else re.sub(r"\s+", " ", raw_t)
            rem = max(320, total_budget - used_chars)
            eff_cap = min(per_msg_limit, rem)
            clipped = txt[:eff_cap] + ("…" if len(txt) > eff_cap else "")
            used_chars += len(clipped)
            card = x.get("card")
            c_hint = f" [卡片:{card.get('card_kind')}/{card.get('status','')}: {card.get('title') or card.get('question') or ''}]" if isinstance(card, dict) else ""
            lines.append(f"- **#{x.get('msg_no')}** [{x.get('time_str','')}] {x.get('sender_name','')}: {clipped}{c_hint}")
            compact.append(
                {
                    "msg_no": x.get("msg_no"),
                    "sender_name": x.get("sender_name"),
                    "time_str": x.get("time_str"),
                    "text": clipped,
                    "card_kind": card.get("card_kind") if isinstance(card, dict) else "",
                }
            )
        if not selected:
            lines.append("（该范围内暂无匹配消息。）")
        return {"text": "\n".join(lines), "data": {"group_id": grp["id"], "group_name": grp["name"], "messages": compact}}

    def _list_group_files(self, grp: dict[str, Any], *, subdir: str = "", limit: int = 40) -> dict[str, Any]:
        gid = grp["id"]
        gname = str(grp.get("name") or gid)
        folder = str(grp.get("folder_path") or "").strip()
        deliverables = _merge_group_deliverables(grp)
        dlv_by_rel = {
            str(d.get("rel_path") or d.get("path") or "").strip().replace("\\", "/"): d
            for d in deliverables
            if isinstance(d, dict) and str(d.get("rel_path") or d.get("path") or "").strip()
        }
        if not folder:
            return {
                "text": f"协作组「{gname}」（`{gid}`）未绑定本地项目目录。",
                "data": {"group_id": gid, "group_name": gname, "deliverables": deliverables, "files": []},
            }
        ws_root = pathlib.Path(folder).expanduser().resolve()
        if not ws_root.exists() or not ws_root.is_dir():
            return {
                "text": f"协作组「{gname}」（`{gid}`）绑定的本地目录不存在。",
                "data": {"group_id": gid, "group_name": gname, "deliverables": deliverables, "files": []},
            }
        scan_root = ws_root
        if subdir:
            ok_s, reason_s = is_within_allowed_roots(subdir, ws_root)
            if not ok_s:
                raise PermissionError(reason_s or "子目录超出该协作组工作区范围。")
            cand_dir = (ws_root / subdir).resolve()
            if not cand_dir.is_relative_to(ws_root) or _is_hidden_or_forbidden_rel(cand_dir.relative_to(ws_root).parts):
                raise PermissionError("不允许列出协作组内部或隐藏目录。")
            if not cand_dir.exists() or not cand_dir.is_dir():
                raise ValueError(f"子目录不存在：{subdir}")
            scan_root = cand_dir

        entries: list[dict[str, Any]] = []
        for dirpath, dirnames, filenames in os.walk(scan_root):
            cur_p = pathlib.Path(dirpath).resolve()
            if not cur_p.is_relative_to(ws_root):
                dirnames[:] = []
                continue
            # Prune forbidden / hidden directories in-place
            dirnames[:] = sorted(
                d for d in dirnames
                if not d.startswith(".") and d.lower() not in _FORBIDDEN_CROSS_GROUP_PARTS
            )
            for fn in sorted(filenames):
                fp = (cur_p / fn)
                try:
                    resolved = fp.resolve()
                    if not resolved.is_relative_to(ws_root) or not resolved.is_file():
                        continue
                    rel = resolved.relative_to(ws_root)
                except Exception:
                    continue
                if _is_hidden_or_forbidden_rel(rel.parts):
                    continue
                rel_s = rel.as_posix()
                try:
                    st = resolved.stat()
                    sz = int(st.st_size)
                    mtime = float(st.st_mtime)
                except OSError:
                    continue
                if sz < 1024:
                    sz_lbl = f"{sz} B"
                elif sz < 1024 * 1024:
                    sz_lbl = f"{sz / 1024:.1f} KB"
                else:
                    sz_lbl = f"{sz / (1024 * 1024):.1f} MB"
                dlv = dlv_by_rel.get(rel_s)
                entries.append(
                    {
                        "rel_path": rel_s,
                        "name": resolved.name,
                        "size": sz,
                        "size_label": sz_lbl,
                        "mtime": mtime,
                        "is_deliverable": bool(dlv),
                        "trust_status": str((dlv or {}).get("trust_status") or (dlv or {}).get("trust") or ""),
                        "title": str((dlv or {}).get("title") or ""),
                    }
                )
        # Put registered deliverables first, then most recently modified files.
        entries.sort(key=lambda x: (0 if x["is_deliverable"] else 1, -x["mtime"], x["rel_path"]))
        shown = entries[:limit]
        lines = [f"# 协作组「{gname}」（`{gid}`）可读文件列表（共 {len(entries)} 个，显示前 {len(shown)} 个）"]
        for it in shown:
            tag = f" [已登记交付物 · {it['trust_status'] or 'draft'}]" if it["is_deliverable"] else ""
            lines.append(f"- `{it['rel_path']}`（{it['size_label']}）{tag}")
        if not shown:
            lines.append("（该协作组工作区下暂无可读文件。）")
        else:
            lines.append(
                f"\n提示：可用 `read-group-file {gid} <相对路径>` 只读查看文件内容，或在 `wechat_send_message` 中传入 `sourceGroup: \"{gid}\"` 与 `filePath: \"<相对路径>\"` 将文件发送到微信。"
            )
        return {
            "text": "\n".join(lines),
            "data": {
                "group_id": gid,
                "group_name": gname,
                "total_count": len(entries),
                "deliverables": deliverables,
                "files": shown,
            },
        }

    def _search_across_groups(self, query: str, *, include_archived: bool = True, limit: int = 15) -> dict[str, Any]:
        ql = query.lower()
        groups = self.db.list_groups(include_archived=include_archived)
        hits: list[dict[str, Any]] = []
        for g in groups:
            gid = g["id"]
            gname = str(g.get("name") or "")
            arch_tag = "已归档" if g.get("archived") else "活跃"
            if ql in gname.lower() or ql in str(g.get("goal") or "").lower():
                hits.append(
                    {
                        "group_id": gid,
                        "group_name": gname,
                        "archived": bool(g.get("archived")),
                        "source": f"协作组信息（{arch_tag}）",
                        "snippet": f"主目标：{str(g.get('goal') or '')[:160]}",
                    }
                )
            for idx, c in enumerate(g.get("consensus") or [], 1):
                if ql in str(c).lower():
                    hits.append(
                        {
                            "group_id": gid,
                            "group_name": gname,
                            "archived": bool(g.get("archived")),
                            "source": f"本组共识 #{idx}（{arch_tag}）",
                            "snippet": str(c)[:180],
                        }
                    )
            for m in reversed(self.db.list_messages(gid)):
                txt = str(m.get("text") or "")
                if ql in txt.lower():
                    hits.append(
                        {
                            "group_id": gid,
                            "group_name": gname,
                            "archived": bool(g.get("archived")),
                            "source": f"#{m.get('msg_no')} {m.get('sender_name','')}（{arch_tag}）",
                            "snippet": re.sub(r"\s+", " ", txt)[:180],
                        }
                    )
                    break
            if len(hits) >= limit:
                break
        hits = hits[:limit]
        lines = [
            f"- [{h['group_name']} `{h['group_id']}`] {h['source']}: {h['snippet']}"
            for h in hits
        ]
        txt = "\n".join(lines) if lines else f"在全部{'（含已归档）' if include_archived else '活跃'}协作组中未搜到「{query}」。"
        return {"text": txt, "data": {"query": query, "hits": hits}}

    def handle_mcp_rpc(self, scope: PlatformScope, rpc_body: dict[str, Any]) -> dict[str, Any]:
        """Standard Streamable HTTP MCP JSON-RPC 2.0 handler scoped strictly to `scope`."""
        rpc_id = rpc_body.get("id")
        method = str(rpc_body.get("method") or "").strip()
        params = rpc_body.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "unitable-platform-tools", "version": "1.0.0"},
                },
            }
        if method in ("notifications/initialized", "ping"):
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"tools": self.list_tools_for_scope(scope)},
            }
        if method == "tools/call":
            t_name = str(params.get("name") or "").strip()
            t_args = params.get("arguments") or {}
            try:
                out = self.call_tool(scope, t_name, t_args if isinstance(t_args, dict) else {})
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [{"type": "text", "text": out.get("text", "")}],
                        "structuredContent": out.get("data", {}),
                        "isError": False,
                    },
                }
            except PermissionError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [{"type": "text", "text": f"权限拦截：{exc}"}],
                        "isError": True,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [{"type": "text", "text": f"工具执行失败：{exc}"}],
                        "isError": True,
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
