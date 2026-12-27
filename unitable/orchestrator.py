"""V5.0 Core Orchestrator: Butler, Group Onboarding, 4-Tier Dispatch Gate, Queue Merge, Interrupt & File Safety."""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import subprocess
import time
import uuid
from typing import Any, Callable

from .asset_registry import (
    BUILTIN_CHECKLISTS,
    BUILTIN_MEMBER_TEMPLATES,
    build_model_intelligence_report,
)
from .connectors import SoftwareRegistry
from .db import (
    UniTableDB,
    clean_short_duty,
    derive_role_nickname,
    now_hm,
    now_iso,
    sanitize_member_nickname,
)
from .followup_engine import (
    build_followup_wakeup_prompt,
    build_quota_resume_wakeup_prompt,
    check_followup_closing_action,
    run_followup_probe,
    validate_followup_spec,
)
from .harness import (
    build_ai_draft_step_prompt,
    build_butler_prompt,
    build_delivery_package,
    build_owner_coordinator_prompt,
    build_owner_draft_member_prompt,
    build_owner_opening_prompt,
    extract_unitable_actions,
    extract_unitable_actions_detailed,
    verify_brief_quotes,
)
from .model_catalog import enrich_software_with_model_specs, resolve_member_model_and_effort
from .model_eval_sync import is_eval_sync_due, sync_model_eval_snapshots
from .model_profiles import (
    build_all_model_profiles_catalog,
    build_butler_model_assessment_prompt,
    build_deterministic_model_pref_card,
    build_models_profiles_brief_for_coordinator,
    canonicalize_model_id,
    classify_model_family,
    collect_butler_model_assessment_dossier,
    infer_task_category,
    is_butler_model_review_due,
    render_model_adaptation_layer,
    resolve_model_profile,
)
from .platform_tools_p2 import (
    create_workspace_checkpoint,
    record_memory_note,
)
from .prompt_library import (
    get_effective_prompt,
    parse_execute_direction_prompt,
    render_prompt,
)
from .workflow_skills import (
    build_butler_workflow_skills_prompt_block,
    build_instant_workflow_card,
    get_matched_enabled_workflow,
    set_workflow_skill_state,
)
from .policy import (
    MANAGED_RUNNER_KINDS,
    NATIVE_RUNNER_KINDS,
    can_join_isolated_readonly,
    classify_software_connection_kind,
    redact_software_for_client,
    validate_checklist_compatibility,
)
from .session_relay import (
    archive_member_turn_to_workspace,
    build_self_handoff_prompt,
    save_self_handoff_file,
    should_auto_relay_session,
)
from .tool_gateway import (
    PlatformScope,
    PlatformToolGateway,
    build_active_groups_index_for_butler,
)
from .toolkit import (
    UI_WIDGET_TYPES,
    build_normalized_widget_card,
    drain_toolkit_outbox,
    sync_workspace_toolkit,
)
from .memory_engine import (
    ProjectWikiStore,
    build_compact_user_profile_baseline,
    collect_global_profile_candidates_across_groups,
    collect_project_incremental_delta,
    is_ephemeral_task_constraint,
    normalize_global_profile_sections,
    run_project_dream_consolidation,
    sanitize_objective_profile_text,
    should_enable_project_wiki,
)
from .workspace import WorkspaceManager


class V5Orchestrator:
    """Coordinates real local AI turns, 4-part context delivery, workspace locks, approvals, and undo rollbacks."""

    def __init__(self, db: UniTableDB, registry: SoftwareRegistry, workspace: WorkspaceManager):
        self.db = db
        self.registry = registry
        self.workspace = workspace
        self._ws_broadcast: Callable[[dict[str, Any]], None] | None = None
        self._member_tasks: dict[str, asyncio.Task[Any]] = {}
        self._active_msg_by_member: dict[str, str] = {}
        self._interrupted_msg_ids: set[str] = set()
        self._approval_futures: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pingpong_counter: dict[str, int] = {}
        self._empty_timeout_streak: dict[str, int] = {}
        self._stall_woken_groups: set[str] = set()
        self._onboarding_groups: set[str] = set()
        self._deferred_worker_completions: dict[str, list[tuple[str, str]]] = {}
        self._active_disk_write_members: set[str] = set()
        self._pending_temp_perm_grants: dict[str, dict[str, Any]] = {}
        self._pending_temp_direct_contact_grants: dict[str, dict[str, Any]] = {}
        self._pending_temp_ext_grants: dict[str, dict[str, Any]] = {}
        self._butler_lock = asyncio.Lock()
        self._butler_task: asyncio.Task[Any] | None = None
        self._active_butler_msg_id: str = ""
        self._active_butler_sw_id: str = ""
        self._interrupted_butler_msg_ids: set[str] = set()
        self._monitor_task: asyncio.Task[Any] | None = None
        self._eval_sync_running: bool = False
        self._butler_review_running: bool = False
        self._dream_running: bool = False
        self.external_tools: Any = None
        self.tool_gateway: PlatformToolGateway | None = None
        self.user_comm: Any = None
        self.butler_hub: Any = None

    def set_external_tools(self, manager: Any) -> None:
        self.external_tools = manager

    def set_tool_gateway(self, gateway: PlatformToolGateway) -> None:
        self.tool_gateway = gateway

    def set_user_comm(self, manager: Any) -> None:
        self.user_comm = manager

    def set_butler_hub(self, hub: Any) -> None:
        self.butler_hub = hub

    def _toolkit_ext_kwargs(
        self,
        scope_id: str,
        *,
        scope_kind: str = "group_isolated",
        group_id: str = "",
        actor_role: str = "worker",
        actor_name: str = "",
        workspace_root: str = "",
        member_id: str = "",
        denied_subpaths: list[str] | None = None,
    ) -> dict[str, Any]:
        settings = self.db.get_settings()
        disabled_ui = list(settings.get("disabled_ui_tools") or [])
        auth_ext: list[str] = []
        inbox_snap: list[dict[str, Any]] | None = None
        if self.external_tools:
            auth_ext = self.external_tools.get_authorized_external_tools_for_scope(scope_id)
            if auth_ext and not (self.tool_gateway and self.tool_gateway.get_gateway_url()):
                inbox_snap = self.external_tools.get_sanitized_inbox_snapshot(scope_id)
        gw_url = ""
        tok_file = ""
        denied_list = [str(x) for x in (denied_subpaths or []) if str(x).strip()]
        if self.tool_gateway:
            gw_url = self.tool_gateway.get_gateway_url()
            scope_obj = PlatformScope(
                scope_kind=scope_kind,
                scope_id=scope_id,
                group_id=group_id or ("" if scope_kind == "global_control" else scope_id),
                actor_role=actor_role,
                actor_name=actor_name,
                workspace_root=workspace_root,
                authorized_external_tools=tuple(auth_ext),
                member_id=member_id,
                denied_subpaths=tuple(denied_list),
            )
            _, tok_file = self.tool_gateway.issue_token_for_scope(scope_obj)
        return {
            "disabled_ui_tools": disabled_ui,
            "authorized_external_tools": auth_ext,
            "external_inbox_snapshot": inbox_snap,
            "scope_kind": scope_kind,
            "gateway_url": gw_url,
            "scope_token_file": tok_file,
            "member_id": member_id,
            "denied_subpaths": denied_list,
        }

    def _get_aux_session_id(self, purpose: str, sw_id: str) -> str:
        """Return reusable downstream session ID for a background auxiliary purpose on a given software."""
        if not purpose or not sw_id:
            return ""
        return str(self.db.get_settings().get(f"aux_sid_{purpose}_{sw_id}", "") or "").strip()

    def _save_aux_session_id(self, purpose: str, sw_id: str, sid: str) -> None:
        """Persist reusable downstream session ID for a background auxiliary purpose immediately."""
        clean_sid = str(sid or "").strip()
        if not purpose or not sw_id or not clean_sid:
            return
        key = f"aux_sid_{purpose}_{sw_id}"
        if str(self.db.get_settings().get(key, "") or "").strip() != clean_sid:
            self.db.set_setting(key, clean_sid)

    def _emit_software_with_members(self, sw_id: str) -> None:
        from .quota_tracker import evaluate_quota_view

        fresh_sw = self.db.get_software(sw_id)
        if not fresh_sw:
            return
        groups_map = {g["id"]: g["name"] for g in self.db.list_groups(include_archived=True)}
        mems = self.db.list_members(sw_id=sw_id)
        for m in mems:
            m["group_name"] = groups_map.get(m["group_id"], "未知组")
        payload = redact_software_for_client(enrich_software_with_model_specs(fresh_sw))
        payload["quota"] = evaluate_quota_view(payload.get("quota"))
        payload["members"] = mems
        self.emit("software_updated", {"software": payload})

    def _record_software_quota_update(self, sw_id: str, new_quota: dict[str, Any] | None) -> None:
        if not sw_id or not isinstance(new_quota, dict):
            return
        from .quota_tracker import merge_quota_preserving_config

        cur_sw = self.db.get_software(sw_id)
        if not cur_sw:
            return
        merged = merge_quota_preserving_config(cur_sw.get("quota"), new_quota)
        self.db.update_software_config(sw_id, {"quota": merged})

    def _record_software_quota_error(
        self,
        sw_id: str,
        err_text: str,
        *,
        group_id: str = "",
        member_id: str = "",
    ) -> None:
        if not sw_id or not err_text:
            return
        from .quota_tracker import parse_rate_limit_error

        cur_sw = self.db.get_software(sw_id)
        if not cur_sw:
            return
        parsed = parse_rate_limit_error(err_text, prev_quota=cur_sw.get("quota"))
        if parsed:
            self.db.update_software_config(sw_id, {"quota": parsed})
            self._emit_software_with_members(sw_id)
            if group_id:
                self._defer_group_for_quota_recovery(group_id, member_id, sw_id, parsed)

    def set_broadcaster(self, fn: Callable[[dict[str, Any]], None]) -> None:
        self._ws_broadcast = fn

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._ws_broadcast:
            self._ws_broadcast({"type": event_type, **payload})

    def notify_system(self, category: str, title: str, body: str, group_id: str = "") -> None:
        settings = self.db.get_settings()
        key_map = {
            "cards": "notif_cards",
            "approvals": "notif_approvals",
            "done": "notif_done",
            "errors": "notif_errors",
        }
        if not settings.get(key_map.get(category, "notif_cards"), True):
            return
        self.emit("system_notif", {"category": category, "title": title, "body": body, "group_id": group_id})
        if self.user_comm:
            try:
                self.user_comm._maybe_trigger_macos_notification(title=title, body=body)
            except Exception:
                pass

    def start_background_monitor(self) -> None:
        if self._monitor_task is None or self._monitor_task.done():
            self._monitor_task = asyncio.create_task(self._monitor_loop())

    async def shutdown(self) -> None:
        if self._monitor_task and not self._monitor_task.done():
            self._monitor_task.cancel()
        if self._butler_task and not self._butler_task.done():
            self._butler_task.cancel()
        for t in list(self._member_tasks.values()):
            if not t.done():
                t.cancel()
        if self.butler_hub and hasattr(self.butler_hub, "_bg_tasks"):
            for bt in list(self.butler_hub._bg_tasks):
                if not bt.done():
                    bt.cancel()
        if self.tool_gateway and hasattr(self.tool_gateway, "cleanup"):
            try:
                self.tool_gateway.cleanup()
            except Exception:
                pass
        self.registry.close_all()

    # -------------------- Status & Sidebar Subtitle Computation (U-02, U-14) --------------------
    def recompute_group_status(self, group_id: str) -> dict[str, Any] | None:
        g = self.db.get_group(group_id)
        if not g:
            return None
        members = g.get("members") or []
        plan = g.get("plan") or []
        msgs = self.db.list_messages(group_id)
        total_steps = len(plan)
        done_steps = sum(1 for s in plan if s.get("status") == "done")
        prog_suffix = f"（已完成 {done_steps}/{total_steps}）" if total_steps else ""
        short_prog = f"{done_steps}/{total_steps}" if total_steps else ""

        needs_me_msgs = [m for m in msgs if m.get("needs_me")]
        running_members = [m for m in members if m.get("state") in ("running", "waiting_write")]

        if g.get("all_paused"):
            status_text = f"已全部暂停{prog_suffix}"
            dot_state = "idle"
        elif g.get("pending_approval"):
            ap = g["pending_approval"]
            status_text = f"等你批准命令：{ap.get('member_name', '')}"
            dot_state = "need_me"
        elif any((m.get("card") or {}).get("card_kind") == "opening_card" and m.get("needs_me") for m in msgs):
            status_text = "等你确认开场规划与分工"
            dot_state = "need_me"
        elif needs_me_msgs:
            status_text = f"等你处理 {len(needs_me_msgs)} 件事" + (f" · {short_prog}" if short_prog else "")
            dot_state = "need_me"
        elif total_steps > 0 and done_steps == total_steps and not running_members:
            status_text = f"已完成全部步骤（{done_steps}/{total_steps}）"
            dot_state = "just_done" if g.get("unread_count", 0) > 0 else "idle"
        elif running_members:
            rm = running_members[0]
            doing_idx = next((i for i, s in enumerate(plan) if s.get("status") == "doing"), -1)
            if doing_idx >= 0:
                status_text = f"正在进行第 {doing_idx + 1} 步：{plan[doing_idx].get('title', '')[:16]}{prog_suffix}"
            else:
                status_text = f"{rm['name']} 正在处理" + (f" · {short_prog}" if short_prog else "")
            dot_state = "running"
        else:
            doing_idx = next((i for i, s in enumerate(plan) if s.get("status") == "doing"), -1)
            if doing_idx >= 0:
                status_text = f"第 {doing_idx + 1} 步进行中{prog_suffix}"
                dot_state = "running"
            else:
                status_text = f"等待推进{prog_suffix}" if total_steps else "等待开工"
                dot_state = "idle"

        updated = self.db.update_group(group_id, {"status_text": status_text, "dot_state": dot_state})
        if updated:
            self.emit("group_updated", {"group": self._enrich_group_for_client(updated)})
        return updated

    def _enrich_group_for_client(self, g: dict[str, Any]) -> dict[str, Any]:
        plan = g.get("plan") or []
        done_steps = sum(1 for s in plan if s.get("status") == "done")
        total_steps = len(plan)
        short_prog = f"{done_steps}/{total_steps}" if total_steps else ""
        running = [m for m in g.get("members", []) if m.get("state") == "running"]
        if g.get("archived"):
            sub = f"已归档 · {short_prog or '历史记录'}"
        elif g.get("pending_approval"):
            sub = "等你批准命令"
        elif g.get("dot_state") == "need_me":
            sub = f"等你拍板{(' · ' + short_prog) if short_prog else ''}"
        elif total_steps > 0 and done_steps == total_steps and not running:
            sub = f"已完成 {done_steps}/{total_steps}"
        elif running:
            sub = f"{running[0]['name']} 运行中{(' · ' + short_prog) if short_prog else ''}"
        elif g.get("all_paused"):
            sub = f"已暂停{(' · ' + short_prog) if short_prog else ''}"
        else:
            sub = f"空闲{(' · ' + short_prog) if short_prog else ''}"
        out = dict(g)
        copies = self.workspace.inspect_isolated_copies(g["id"], _group_obj=g)
        pending_merge_files = sum(len(c.get("files", [])) for c in copies)
        if pending_merge_files > 0 and not g.get("archived"):
            sub = f"{sub} · {pending_merge_files}处待合并"
        out["short_subtitle"] = sub
        out["pending_merge_count"] = pending_merge_files
        ws_lock = dict(self.workspace.get_lock_status(g.get("folder_path", "")) or {})
        ws_lock["active_disk_write_member_ids"] = sorted(self._active_disk_write_members)
        out["workspace_lock"] = ws_lock
        out["followups"] = self.db.list_followups(g["id"], active_only=False)
        out["wiki_enabled"] = should_enable_project_wiki(g)
        from .plan_engine import build_plan_tree

        p_items = g.get("plan_items")
        if p_items is None:
            p_items = self.db.list_plan_items(g["id"])
        p_tree = build_plan_tree(p_items)
        out["plan_items"] = p_items
        out["plan_tree"] = p_tree["themes"]
        out["plan_backlog"] = p_tree["backlog"]
        out["plan_dependency_graph"] = p_tree["dependency_graph"]
        out["plan_summary"] = p_tree["summary"]
        return out

    def _compute_denied_blind_subpaths(self, group: dict[str, Any], member: dict[str, Any]) -> list[str]:
        """Return active blind-comparison draft directories of OTHER members that `member` must not read yet."""
        denied: list[str] = []
        ws_root = group.get("folder_path") or ""
        if not ws_root:
            return denied
        for br in group.get("blind_rounds") or []:
            if br.get("status") != "collecting":
                continue
            rid = br.get("id") or ""
            for p_name in br.get("member_names") or []:
                if p_name and p_name != member.get("name"):
                    denied.append(str(pathlib.Path(ws_root) / ".unitable" / "blind_drafts" / rid / p_name))
        return denied

    def build_model_profiles_catalog(self) -> list[dict[str, Any]]:
        """Build unified catalog of local & built-in model profiles merged with DB custom files, evals, and per-task user preferences."""
        settings = self.db.get_settings()
        global_enabled = bool(settings.get("model_adaptation_enabled", True))
        return build_all_model_profiles_catalog(
            softwares=self.db.list_softwares(),
            custom_overrides=self.db.list_model_profiles_custom(),
            eval_snapshots=self.db.list_model_eval_snapshots(),
            task_prefs_by_model=self.db.get_model_task_preference_summary(),
            run_stats_by_model=self.db.get_model_run_stats_by_canonical(),
            global_enabled=global_enabled,
        )

    def resolve_member_model_adaptation(
        self,
        *,
        sw: dict[str, Any] | None,
        model_id: str,
        effort: str = "",
        workspace_root: str = "",
        member_enabled: bool = True,
    ) -> dict[str, Any]:
        """Resolve and render the independent Layer-2 model adaptation payload (dual inline / file_reference mode)."""
        settings = self.db.get_settings()
        global_enabled = bool(settings.get("model_adaptation_enabled", True))
        sw_id = str((sw or {}).get("id") or "")
        conn_kind = classify_software_connection_kind(sw or {})
        canon = canonicalize_model_id(model_id)
        fam_id = classify_model_family(canon or model_id, sw_id=sw_id)
        custom_map = self.db.list_model_profiles_custom()
        eval_map = self.db.list_model_eval_snapshots()
        profile = resolve_model_profile(
            model_id,
            sw_id=sw_id,
            connection_kind=conn_kind,
            effort=effort,
            custom_override=custom_map.get(canon),
            family_override=custom_map.get(f"family:{fam_id}"),
            eval_snapshot=eval_map.get(canon),
            global_enabled=global_enabled,
        )
        return render_model_adaptation_layer(
            profile,
            connection_kind=conn_kind,
            effort=effort,
            workspace_root=workspace_root,
            member_enabled=member_enabled,
        )

    def record_subtle_model_feedback(
        self,
        *,
        sw_id: str = "",
        model_id: str = "",
        effort: str = "",
        role_kind: str = "",
        role_title: str = "",
        text: str = "",
        task_category: str = "",
        signal_type: str = "thumbs_up",
        group_id: str = "",
        msg_no: int = 0,
        note: str = "",
    ) -> dict[str, Any] | None:
        """Zero-Token local subtle feedback logger for per-(model, task_category) user acceptance/preference."""
        cid = canonicalize_model_id(model_id)
        if not cid:
            return None
        cat = task_category.strip().lower() if task_category else infer_task_category(role_kind, role_title, text)
        try:
            return self.db.record_model_task_feedback(
                canonical_model_id=cid,
                task_category=cat,
                signal_type=signal_type,
                sw_id=sw_id,
                effort=effort,
                group_id=group_id,
                msg_no=msg_no,
                note=note,
            )
        except Exception:
            return None

    async def run_periodic_eval_sync(
        self,
        *,
        force: bool = False,
        fetcher: Any = None,
        urls: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Batch 2 (`S15-v0.2`): Zero-Token periodic/manual sync of external objective specs & benchmarks."""
        if self._eval_sync_running:
            return {"ok": True, "status": "already_running", "skipped": True}
        settings = self.db.get_settings()
        if not force and not is_eval_sync_due(settings):
            return {"ok": True, "status": "not_due", "skipped": True}
        self._eval_sync_running = True
        try:
            loop = asyncio.get_running_loop()
            summary = await loop.run_in_executor(
                None,
                lambda: sync_model_eval_snapshots(self.db, fetcher=fetcher, urls=urls),
            )
            self.db.log_diagnostic(
                "客观模型评测与规格已同步",
                f"零 Token 同步完成：更新 {summary.get('updated_count', 0)} 个模型（联网成功数据源 {summary.get('remote_ok_sources', 0)} 个）",
                level="info",
            )
            self.emit("model_profiles_updated", {"profiles": self.build_model_profiles_catalog(), "sync_summary": summary})
            return summary
        except Exception as exc:
            self.db.log_diagnostic("客观模型评测同步异常", str(exc), level="warn")
            return {"ok": False, "error": str(exc)}
        finally:
            self._eval_sync_running = False

    async def run_butler_model_assessment(
        self,
        *,
        scheduled: bool = False,
        evaluator_override: Any = None,
    ) -> dict[str, Any]:
        """Batch 3 (`S15-v0.2` Ch 5.2): Scheduled/manual Global Butler model-preference & profile assessment.

        Restraint rule: The timer only asks Global Butler to evaluate. If Butler judges no update is warranted
        (or no actionable signals exist on a scheduled run), it stays completely silent without creating any chat card.
        Only when warranted does it emit a standard `pref_confirm_card` in Butler chat for user approval.
        """
        if self._butler_review_running:
            return {"ok": True, "status": "already_running", "card_created": False}
        settings = self.db.get_settings()
        if scheduled and not is_butler_model_review_due(settings):
            return {"ok": True, "status": "not_due", "card_created": False}

        # Avoid stacking duplicate unconfirmed model preference cards during scheduled runs
        if scheduled:
            existing_pending = any(
                isinstance(bm.get("card"), dict)
                and bm["card"].get("card_kind") == "pref_confirm_card"
                and bm["card"].get("card_scope") == "model_preference"
                and bm["card"].get("status") == "pending"
                for bm in self.db.list_butler_messages()
            )
            if existing_pending:
                return {"ok": True, "status": "pending_card_exists", "card_created": False}

        self._butler_review_running = True
        try:
            profiles = self.build_model_profiles_catalog()
            last_review_at = str(settings.get("butler_model_last_review_at") or "")
            recent_fb = self.db.list_model_task_feedback(limit=200)
            dossier = collect_butler_model_assessment_dossier(
                profiles=profiles,
                recent_feedback=recent_fb,
                last_review_at=last_review_at,
            )
            now_str = now_iso()
            now_ts = time.time()

            # Zero-Token pre-filter for automatic scheduled runs: stay silent if nothing changed!
            if scheduled and not dossier.get("has_actionable_signals"):
                summary_txt = "定时评估完成：暂无新模型且无显著偏好变化，无需改动"
                self.db.set_setting("butler_model_last_review_at", now_str)
                self.db.set_setting("butler_model_last_review_ts", now_ts)
                self.db.set_setting("butler_model_last_review_summary", summary_txt)
                self.db.log_diagnostic("平台管家定时模型评估（静默）", summary_txt, level="info")
                return {"ok": True, "status": "silent_no_change", "card_created": False, "summary": summary_txt}

            assess_prompt = build_butler_model_assessment_prompt(dossier)
            raw_reply = ""
            used_live_butler = False

            if callable(evaluator_override):
                maybe_res = evaluator_override(assess_prompt, dossier)
                raw_reply = str(await maybe_res if asyncio.iscoroutine(maybe_res) else maybe_res)
                used_live_butler = True
            else:
                softwares = self.db.list_softwares()
                sw_id = settings.get("butler_sw_id", "antigravity")
                sw = next((s for s in softwares if s["id"] == sw_id and s["status"] == "connected"), None)
                if not sw:
                    sw = next((s for s in softwares if s["status"] == "connected"), None)
                if sw and sw.get("kind") in MANAGED_RUNNER_KINDS and not self._butler_lock.locked():
                    use_model = settings.get("butler_model") or sw.get("default_model", "")
                    use_effort = settings.get("butler_effort", "low")
                    butler_cwd = str(self.db.workspaces_dir / "_butler")
                    try:
                        async with self._butler_lock:
                            runner = self.registry.get_or_create_runner(f"butler_bg:{sw['id']}", sw, butler_cwd)
                            res = await runner.run_turn(
                                prompt_text=assess_prompt,
                                ext_session_id=self._get_aux_session_id("butler_bg", sw["id"]),
                                model=use_model,
                                effort=use_effort,
                                effective_perm="read",
                                danger_patterns=settings.get("danger_commands", []),
                                on_session_id=lambda sid: self._save_aux_session_id("butler_bg", sw["id"], sid),
                            )
                            if res.get("ext_session_id"):
                                self._save_aux_session_id("butler_bg", sw["id"], str(res["ext_session_id"]))
                            raw_reply = str(res.get("text") or "")
                            used_live_butler = True
                    except Exception as exc:
                        self.db.log_diagnostic("管家定时模型评估调用异常，回退本地评估", str(exc), level="warn")

            card_obj: dict[str, Any] | None = None
            clean_reply = ""
            noop_reason = ""

            if used_live_butler and raw_reply.strip():
                clean_reply, acts = extract_unitable_actions(raw_reply)
                noop_act = next((a for a in acts if a.get("type") == "model_assessment_noop"), None)
                pref_act = next((a for a in acts if a.get("type") == "pref_confirm_card"), None)
                if pref_act and (pref_act.get("items") or []):
                    card_obj = {
                        "card_kind": "pref_confirm_card",
                        "card_scope": "model_preference",
                        "status": "pending",
                        "title": pref_act.get("title") or "模型偏好与优化提示词更新确认",
                        "summary_after": pref_act.get("summary_after") or "",
                        "items": [{**it, "checked": True} for it in (pref_act.get("items") or [])],
                    }
                elif noop_act:
                    noop_reason = str(noop_act.get("reason") or "当前模型档案与偏好无需改动")
                else:
                    noop_reason = "管家评估后未发现必须变更的条目"
            else:
                # Offline / no live Butler connected: apply strict deterministic evidence threshold
                card_obj = build_deterministic_model_pref_card(dossier)
                if card_obj:
                    clean_reply = "我刚完成了近期本机模型偏好与新模型情况的评估，发现以下值得更新的条目，请你确认后再写入："
                else:
                    noop_reason = "本机反馈样本尚不足以形成稳定偏好结论，暂无需改动"

            self.db.set_setting("butler_model_last_review_at", now_str)
            self.db.set_setting("butler_model_last_review_ts", now_ts)

            if not card_obj:
                summary_txt = f"评估完成（无需确认）：{noop_reason}"
                self.db.set_setting("butler_model_last_review_summary", summary_txt)
                self.db.log_diagnostic("平台管家定时模型评估（无需改动）", summary_txt, level="info")
                return {"ok": True, "status": "butler_judged_noop", "card_created": False, "summary": summary_txt}

            # Butler judged an update IS warranted -> emit unified `pref_confirm_card` in Global Butler!
            bmsg = self.db.add_butler_message(
                {
                    "sender": "butler",
                    "sw_id": str(settings.get("butler_sw_id") or ""),
                    "model_label": "全局管家 · 模型偏好评估",
                    "text": clean_reply or "根据近期本机各任务细微反馈与新模型情况，我整理了以下模型偏好与优化提示词更新建议，请你勾选确认：",
                    "card": card_obj,
                }
            )
            self.emit("butler_message", {"message": bmsg})
            self.notify_system(
                "cards",
                "全局管家：模型偏好与档案有更新建议",
                f"共 {len(card_obj.get('items') or [])} 项待你确认后写入",
            )
            summary_txt = f"管家已发起确认请求（{len(card_obj.get('items') or [])} 项待你确认）"
            self.db.set_setting("butler_model_last_review_summary", summary_txt)
            return {
                "ok": True,
                "status": "confirmation_requested",
                "card_created": True,
                "message": bmsg,
                "summary": summary_txt,
            }
        finally:
            self._butler_review_running = False

    def _build_models_summary_md(self) -> str:
        intel = build_model_intelligence_report(
            self.db.list_softwares(),
            self.db.get_software_run_stats(),
            self.db.list_model_tips(),
        )
        lines = ["# Connected Local AI Software & Model Tips\n"]
        for item in intel:
            st_lbl = "connected" if item["status"] == "connected" else f"unavailable ({item['status_detail']})"
            pass_s = f", pass rate {item['stats']['pass_rate_pct']}%" if item["stats"]["pass_rate_pct"] is not None else ""
            ck_en = item.get("connection_kind") or item.get("connection_kind_label") or ""
            lines.append(f"## {item['name']} (`{item['sw_id']}`) · {st_lbl} · {ck_en}{pass_s}")
            lines.append(f"- Default model: `{item['default_model']}` | Enabled: {', '.join(item['enabled_models'][:6])}")
            for t in (item.get("builtin_tips_en") or item.get("builtin_tips") or []):
                lines.append(f"- Tip: {t}")
            for ut in item["user_tips"]:
                lines.append(f"- User note: {ut['text']}")
            lines.append("")
        try:
            local_profs = [p for p in self.build_model_profiles_catalog() if p.get("is_connected") or p.get("is_local")]
            brief = build_models_profiles_brief_for_coordinator(local_profs, max_models=12)
            if brief:
                lines.append(brief)
                lines.append("")
        except Exception:
            pass
        return "\n".join(lines)

    # -------------------- Global Butler (S02 Ch 8, S03-v1.2 Ch 3 & Ch 6: reuses group tracking/liveness/queue) --------------------
    def is_butler_running(self) -> bool:
        return bool(self._butler_task and not self._butler_task.done())

    def _emit_butler_state(self) -> None:
        self.emit(
            "butler_queue_updated",
            {
                "running": self.is_butler_running(),
                "active_msg_id": self._active_butler_msg_id,
                "queue": self.db.get_butler_queue(),
            },
        )

    def _resolve_butler_target(self) -> tuple[dict[str, Any] | None, str, str, list[dict[str, Any]]]:
        settings = self.db.get_settings()
        sw_id = settings.get("butler_sw_id", "")
        model = settings.get("butler_model", "")
        effort = settings.get("butler_effort", "low")
        softwares = self.db.list_softwares()
        sw = next((s for s in softwares if s["id"] == sw_id and s["status"] == "connected"), None)
        if not sw:
            sw = next((s for s in softwares if s["status"] == "connected" and s.get("kind") != "web_browser"), None)
        if not sw:
            sw = next((s for s in softwares if s["status"] == "connected"), None)
        use_model = ""
        use_effort = effort
        if sw:
            avail_models = sw.get("enabled_models") or sw.get("models") or []
            use_model = model if (model and (model in sw.get("models", []) or model in avail_models)) else sw["default_model"]
            if model != use_model:
                self.db.set_setting("butler_model", use_model)
            # If the selected model encodes an explicit effort suffix (e.g. `gpt-5-medium`), respect it!
            m_suf = re.search(r"-(low|medium|high|xhigh)$", str(use_model or ""), flags=re.IGNORECASE)
            if m_suf:
                use_effort = m_suf.group(1).lower()
        return sw, use_model, use_effort, softwares

    def _enqueue_butler_item(self, user_text: str, mode: str = "chat", files: list[Any] | None = None) -> dict[str, Any]:
        q = self.db.get_butler_queue()
        now_ts = time.time()
        max_order = max((float(x.get("sort_order", x.get("queued_at", 0))) for x in q), default=0.0)
        item = {
            "id": f"bq-{uuid.uuid4().hex[:8]}",
            "text": user_text,
            "mode": mode,
            "files": list(files or []),
            "queued_at": now_ts,
            "sort_order": round(max(now_ts, max_order + 0.01), 4),
        }
        q.append(item)
        self.db.set_butler_queue(q)
        self._emit_butler_state()
        return item

    def _launch_butler_turn_now(
        self,
        *,
        user_text: str,
        mode: str = "chat",
        files: list[Any] | None = None,
        emit_user_msg: bool = True,
        source_channel: str = "desktop",
    ) -> tuple[dict[str, Any], asyncio.Task[dict[str, Any]]]:
        file_list = list(files or [])
        if mode == "chat" and emit_user_msg:
            u_msg = self.db.add_butler_message({"sender": "user", "text": user_text, "files": file_list})
            self.emit("butler_message", {"message": u_msg})

        sw, use_model, use_effort, softwares = self._resolve_butler_target()
        now_ts = time.time()
        init_meta: dict[str, Any] = (
            {
                "active": True,
                "started_at": round(now_ts, 2),
                "last_signal_at": round(now_ts, 2),
                "elapsed_secs": 0.1,
                "thought_chars": 0,
                "phase": "已送达本机软件，等待响应…",
                "steps": [{"time": time.strftime("%H:%M:%S"), "label": "已整理上下文并送达本机软件"}],
            }
            if sw
            else {"active": False}
        )
        placeholder = self.db.add_butler_message(
            {
                "sender": "butler",
                "sw_id": sw["id"] if sw else "",
                "model_label": f"{sw['name']} · {use_model}" if sw else "全局管家",
                "text": "",
                "exec_meta": init_meta,
            }
        )
        self.emit("butler_message", {"message": placeholder})

        self._active_butler_msg_id = placeholder["id"]
        self._active_butler_sw_id = sw["id"] if sw else ""
        task: asyncio.Task[dict[str, Any]] = asyncio.create_task(
            self._run_butler_turn_task(
                placeholder=placeholder,
                user_text=user_text,
                mode=mode,
                file_list=file_list,
                sw=sw,
                use_model=use_model,
                use_effort=use_effort,
                softwares=softwares,
                source_channel=source_channel,
            )
        )
        self._butler_task = task
        self._emit_butler_state()
        return placeholder, task

    async def submit_butler_message(
        self,
        user_text: str,
        mode: str = "chat",
        files: list[Any] | None = None,
        *,
        interrupt: bool = False,
        queue_mode: bool = False,
        wait_completion: bool = False,
        source_channel: str = "desktop",
    ) -> dict[str, Any]:
        """Unified entry matching group chat send semantics: idle -> run immediately; busy -> queue (or interrupt if requested)."""
        if self.is_butler_running():
            if interrupt:
                await self.interrupt_butler()
            elif not wait_completion or queue_mode:
                q_item = self._enqueue_butler_item(user_text, mode=mode, files=files)
                return {
                    "ok": True,
                    "queued": True,
                    "queue_item": q_item,
                    "queue": self.db.get_butler_queue(),
                    "running": True,
                }
            else:
                prev_t = self._butler_task
                if prev_t and not prev_t.done():
                    try:
                        await prev_t
                    except Exception:
                        pass

        placeholder, task = self._launch_butler_turn_now(
            user_text=user_text,
            mode=mode,
            files=files,
            emit_user_msg=True,
            source_channel=source_channel,
        )
        if wait_completion:
            final_msg = await task
            return {"ok": True, "queued": False, "message": final_msg, "running": self.is_butler_running(), "queue": self.db.get_butler_queue()}
        return {"ok": True, "queued": False, "message": placeholder, "running": True, "queue": self.db.get_butler_queue()}

    async def send_butler_message(
        self,
        user_text: str,
        mode: str = "chat",
        files: list[Any] | None = None,
        *,
        source_channel: str = "desktop",
    ) -> dict[str, Any]:
        """Backwards-compatible awaiting wrapper for external callers (WeChat bridge, live e2e tests, card follow-ups)."""
        res = await self.submit_butler_message(
            user_text,
            mode=mode,
            files=files,
            wait_completion=True,
            source_channel=source_channel,
        )
        return res["message"]

    async def run_butler_background_prompt(self, *, event_type: str, prompt: str) -> dict[str, Any]:
        """Run an isolated Scheme C background event turn without polluting foreground `butler_messages` (`S17-v0.1` Ch 2.4)."""
        sw, use_model, use_effort, _ = self._resolve_butler_target()
        if not sw:
            return {"ok": False, "text": "", "error": "当前暂无已连接的本机 AI 软件"}
        bg_cwd = str(self.db.workspaces_dir / "_butler")
        pathlib.Path(bg_cwd).mkdir(parents=True, exist_ok=True)
        try:
            res = await self._execute_tracked_turn(
                runner_key=f"butler_bg:{sw['id']}",
                sw=sw,
                target_cwd=bg_cwd,
                prompt_text=prompt,
                get_ext_session_id=lambda: self._get_aux_session_id("butler_bg", sw["id"]),
                on_session_id=lambda sid: self._save_aux_session_id("butler_bg", sw["id"], sid),
                model=use_model,
                effort="low" if use_effort in ("high", "xhigh", "max") else use_effort,
                effective_perm="read",
                danger_patterns=[],
                timeout=60.0,
                enable_health_watcher=False,
            )
            if res.get("ext_session_id"):
                self._save_aux_session_id("butler_bg", sw["id"], str(res["ext_session_id"]))
            self.db.add_software_usage(sw["id"], int(res.get("tokens", 30)), cached_tokens=int(res.get("cached_tokens", 0)))
            return {"ok": True, "text": str(res.get("text") or ""), "error": ""}
        except Exception as exc:
            self.db.log_diagnostic(f"全局管家后台事件 {event_type} 执行异常", str(exc), level="warn", sw_id=sw["id"])
            return {"ok": False, "text": "", "error": str(exc)}

    async def interrupt_butler(self) -> dict[str, Any]:
        """Stop the active Global Butler turn cleanly (`S03-v1.2` Ch 6, mirroring `interrupt_member`)."""
        active_id = self._active_butler_msg_id
        sw_id = self._active_butler_sw_id or self.db.get_settings().get("butler_sw_id", "antigravity")
        if active_id:
            self._interrupted_butler_msg_ids.add(active_id)
        if sw_id:
            self.registry.interrupt_runner(f"butler:{sw_id}")
        prev_task = self._butler_task
        if prev_task and not prev_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(prev_task), timeout=0.65)
            except asyncio.TimeoutError:
                prev_task.cancel()
                if sw_id:
                    self.registry.close_runner(f"butler:{sw_id}")
                try:
                    await prev_task
                except (asyncio.CancelledError, Exception):
                    pass
            except Exception:
                pass
        if active_id:
            cur_msg = self.db.get_butler_message(active_id)
            if cur_msg:
                i_meta = dict(cur_msg.get("exec_meta") or {})
                i_meta["active"] = False
                if i_meta.get("started_at"):
                    i_meta["elapsed_secs"] = round(max(0.1, time.time() - float(i_meta["started_at"])), 1)
                partial = (cur_msg.get("text") or "").strip()
                if not partial or partial == "正在思考…":
                    partial = "（已停止当前输出，可点下方重试或继续提问）"
                updated = self.db.update_butler_message(
                    active_id,
                    {"text": partial, "interrupted": True, "exec_meta": i_meta},
                )
                self.emit("butler_message_updated", {"message": updated})
        self._active_butler_msg_id = ""
        self._active_butler_sw_id = ""
        self._emit_butler_state()
        return {"ok": True, "running": self.is_butler_running(), "queue": self.db.get_butler_queue()}

    async def retry_butler_message(self, bid: str, *, reset_session: bool = False) -> dict[str, Any]:
        """One-click retry / reset-and-retry for a stalled or interrupted Global Butler turn (mirrors `retry_member_message`)."""
        msg = self.db.get_butler_message(bid)
        if not msg or msg.get("sender") != "butler":
            return {"ok": False, "error": "未找到对应的全局管家消息"}
        if self.is_butler_running():
            await self.interrupt_butler()

        sw_id = msg.get("sw_id") or self.db.get_settings().get("butler_sw_id", "antigravity")
        if reset_session and sw_id:
            self.registry.close_runner(f"butler:{sw_id}")
            self.db.set_setting(f"butler_sid_{sw_id}", "")
            self.db.set_setting(f"butler_hash_{sw_id}", "")

        all_msgs = self.db.list_butler_messages()
        target_ts = float(msg.get("created_at") or 0)
        prev_user = next(
            (m for m in reversed(all_msgs) if m.get("sender") == "user" and float(m.get("created_at") or 0) <= target_ts + 0.001 and (m.get("text") or "").strip()),
            None,
        )
        retry_text = prev_user["text"] if prev_user else "请继续完成上一轮未完成的回答。"
        retry_files = list(prev_user.get("files") or []) if prev_user else []

        old_meta = dict(msg.get("exec_meta") or {})
        old_meta["active"] = False
        old_meta["retried"] = True
        cur_txt = (msg.get("text") or "").strip()
        if not cur_txt or cur_txt == "正在思考…" or cur_txt.startswith("（"):
            cur_txt = "（本条执行未完成，已在下方发起重新执行）"
        upd_old = self.db.update_butler_message(bid, {"text": cur_txt, "interrupted": True, "exec_meta": old_meta})
        self.emit("butler_message_updated", {"message": upd_old})

        placeholder, _task = self._launch_butler_turn_now(
            user_text=retry_text,
            mode="chat",
            files=retry_files,
            emit_user_msg=False,
        )
        return {"ok": True, "message": placeholder, "running": True, "queue": self.db.get_butler_queue()}

    def reorder_butler_queue(self, ordered_ids: list[str]) -> dict[str, Any]:
        q = self.db.get_butler_queue()
        rank_map = {str(qid): idx for idx, qid in enumerate(ordered_ids or [])}
        q.sort(key=lambda it: (rank_map.get(str(it.get("id") or ""), 10**6), float(it.get("sort_order", it.get("queued_at", 0)))))
        base_ts = time.time()
        for idx, it in enumerate(q):
            it["sort_order"] = round(base_ts + idx * 0.01, 4)
        self.db.set_butler_queue(q)
        self._emit_butler_state()
        return {"ok": True, "queue": q, "running": self.is_butler_running()}

    def edit_butler_queue_item(self, qid: str, new_text: str) -> dict[str, Any]:
        clean = (new_text or "").strip()
        if not clean:
            return {"ok": False, "error": "消息内容不能为空"}
        q = self.db.get_butler_queue()
        found = False
        for it in q:
            if str(it.get("id") or "") == str(qid):
                it["text"] = clean
                found = True
                break
        if not found:
            return {"ok": False, "error": "该排队消息可能已发出或已移除"}
        self.db.set_butler_queue(q)
        self._emit_butler_state()
        return {"ok": True, "queue": q, "running": self.is_butler_running()}

    def remove_butler_queue_item(self, qid: str) -> dict[str, Any]:
        q = self.db.get_butler_queue()
        removed: dict[str, Any] | None = None
        new_q: list[dict[str, Any]] = []
        for it in q:
            if str(it.get("id") or "") == str(qid) and removed is None:
                removed = it
            else:
                new_q.append(it)
        if removed is None:
            return {"ok": False, "error": "未找到对应的排队消息"}
        self.db.set_butler_queue(new_q)
        self._emit_butler_state()
        return {"ok": True, "removed_item": removed, "queue": new_q, "running": self.is_butler_running()}

    async def send_butler_queue_item_now(self, qid: str) -> dict[str, Any]:
        rm = self.remove_butler_queue_item(qid)
        if not rm.get("ok"):
            return rm
        item = rm["removed_item"]
        return await self.submit_butler_message(
            item.get("text", ""),
            mode=item.get("mode", "chat"),
            files=item.get("files") or [],
            interrupt=True,
            wait_completion=False,
        )

    def _drain_next_butler_queue_item(self) -> None:
        if self.is_butler_running():
            return
        q = self.db.get_butler_queue()
        if not q:
            return
        q.sort(key=lambda it: float(it.get("sort_order", it.get("queued_at", 0))))
        nxt = q.pop(0)
        self.db.set_butler_queue(q)
        self._launch_butler_turn_now(
            user_text=str(nxt.get("text") or ""),
            mode=str(nxt.get("mode") or "chat"),
            files=list(nxt.get("files") or []),
            emit_user_msg=True,
        )

    async def _run_butler_turn_task(
        self,
        *,
        placeholder: dict[str, Any],
        user_text: str,
        mode: str,
        file_list: list[Any],
        sw: dict[str, Any] | None,
        use_model: str,
        use_effort: str,
        softwares: list[dict[str, Any]],
        source_channel: str = "desktop",
    ) -> dict[str, Any]:
        bid = placeholder["id"]
        if not sw:
            err_txt = "当前还没有已连接的本机 AI 软件。请先在左下角点「设置」完成软件登录或手动添加，连上后我就能帮你梳理任务并组队了。"
            done_msg = self.db.update_butler_message(bid, {"text": err_txt, "exec_meta": {"active": False}, "interrupted": True})
            self.emit("butler_message_updated", {"message": done_msg})
            self._active_butler_msg_id = ""
            self._active_butler_sw_id = ""
            self._emit_butler_state()
            return done_msg  # type: ignore

        acc_thought: list[str] = []
        turn_err = ""
        res: dict[str, Any] = {}
        final_meta: dict[str, Any] = {"active": False}
        prefs = self.db.get_current_preferences()
        try:
            async with self._butler_lock:
                settings = self.db.get_settings()
                prefs = self.db.get_current_preferences()
                history = [m for m in self.db.list_butler_messages() if m["id"] != bid]
                ext_sid = str(settings.get(f"butler_sid_{sw['id']}", "") or "")
                prev_b_hash = str(settings.get(f"butler_hash_{sw['id']}", "") or "")
                butler_dir = (self.db.workspaces_dir / "_butler").expanduser().resolve()
                butler_dir.mkdir(parents=True, exist_ok=True)
                butler_cwd = str(butler_dir)
                prev_b_cwd = str(settings.get(f"butler_cwd_{sw['id']}", "") or "")
                if ext_sid and (not prev_b_cwd or prev_b_cwd != butler_cwd):
                    ext_sid = ""
                    prev_b_hash = ""
                    self.db.set_setting(f"butler_sid_{sw['id']}", "")
                    self.db.set_setting(f"butler_hash_{sw['id']}", "")
                    self.db.set_setting(f"butler_cwd_{sw['id']}", butler_cwd)
                butler_ma = self.resolve_member_model_adaptation(
                    sw=sw,
                    model_id=use_model,
                    effort=use_effort,
                    workspace_root=butler_cwd,
                    member_enabled=True,
                )
                try:
                    local_profs = [p for p in self.build_model_profiles_catalog() if p.get("is_connected") or p.get("is_local")]
                    butler_mp_brief = build_models_profiles_brief_for_coordinator(local_profs, max_models=10)
                except Exception:
                    butler_mp_brief = ""
                try:
                    active_groups_brief, _ = build_active_groups_index_for_butler(self.db)
                except Exception:
                    active_groups_brief = ""
                try:
                    wx_st_now = self.external_tools.get_wechat_status() if self.external_tools else None
                    workflow_skills_block = build_butler_workflow_skills_prompt_block(
                        self.db,
                        user_text=user_text,
                        softwares=softwares,
                        wechat_status=wx_st_now,
                    )
                except Exception:
                    workflow_skills_block = ""
                pending_butler_handoff = str(settings.get(f"butler_handoff_{sw['id']}", "") or "").strip() if not ext_sid else ""
                prompt, new_b_hash = build_butler_prompt(
                    user_text=user_text,
                    recent_history=history,
                    connected_softwares=softwares,
                    prefs=prefs,
                    mode=mode,
                    has_active_session=bool(ext_sid),
                    prev_butler_hash=prev_b_hash,
                    model_adaptation=butler_ma,
                    model_profiles_brief=butler_mp_brief,
                    active_groups_brief=active_groups_brief,
                    workflow_skills_block=workflow_skills_block,
                    handoff_note=pending_butler_handoff,
                )
                att_sum, butler_imgs = self._prepare_attachments_for_turn(str(self.db.data_dir), file_list)
                if att_sum:
                    prompt = f"{prompt}\n\n### 用户随消息附带的图片或文件\n{att_sum}"

                def _rebuild_butler_full_prompt() -> str:
                    fresh_p, _ = build_butler_prompt(
                        user_text=user_text,
                        recent_history=history,
                        connected_softwares=softwares,
                        prefs=prefs,
                        mode=mode,
                        has_active_session=False,
                        prev_butler_hash="",
                        model_adaptation=butler_ma,
                        model_profiles_brief=butler_mp_brief,
                        active_groups_brief=active_groups_brief,
                        workflow_skills_block=workflow_skills_block,
                        handoff_note=pending_butler_handoff,
                    )
                    if att_sum:
                        fresh_p = f"{fresh_p}\n\n### 用户随消息附带的图片或文件\n{att_sum}"
                    return fresh_p

                butler_tk_kwargs = self._toolkit_ext_kwargs(
                    "butler",
                    scope_kind="global_control",
                    actor_role="butler",
                    actor_name="全局管家",
                    workspace_root=butler_cwd,
                )
                sync_workspace_toolkit(butler_cwd, prefs=prefs, **butler_tk_kwargs)

                butler_api_system = ""
                butler_api_history: list[dict[str, Any]] | None = None
                butler_api_scope: PlatformScope | None = None
                effective_prompt = prompt
                if sw.get("kind") == "openai_api":
                    butler_api_scope = PlatformScope(
                        scope_kind="global_control",
                        scope_id="butler",
                        actor_role="butler",
                        actor_name="全局管家",
                        workspace_root=butler_cwd,
                        authorized_external_tools=tuple(butler_tk_kwargs.get("authorized_external_tools") or ()),
                    )
                    if mode == "chat":
                        raw_sys, _ = build_butler_prompt(
                            user_text="",
                            recent_history=[],
                            connected_softwares=softwares,
                            prefs=prefs,
                            mode="chat",
                            has_active_session=False,
                            prev_butler_hash="",
                            model_adaptation=butler_ma,
                            model_profiles_brief=butler_mp_brief,
                            active_groups_brief=active_groups_brief,
                            workflow_skills_block=workflow_skills_block,
                        )
                        butler_api_system = (
                            raw_sys.split("[User Message]", 1)[0].strip()
                            + "\n\n"
                            + get_effective_prompt("api_butler_tools_note", db=self.db)
                        )
                        hist_pool = list(history)
                        if hist_pool and hist_pool[-1].get("sender") == "user" and str(hist_pool[-1].get("text") or "").strip() == user_text.strip():
                            hist_pool = hist_pool[:-1]
                        status_cn_map = {
                            "pending": "待用户确认",
                            "confirmed": "用户已确认",
                            "submitted": "用户已提交",
                            "cancelled": "用户已取消",
                            "dismissed": "用户已关闭",
                            "ready": "已展示",
                        }
                        butler_api_history = []
                        for hm in hist_pool[-16:]:
                            h_txt = str(hm.get("text") or "").strip()
                            h_card = hm.get("card")
                            if isinstance(h_card, dict) and (h_card.get("card_kind") or h_card.get("title") or h_card.get("group_name") or h_card.get("question")):
                                c_kind = str(h_card.get("card_kind") or "")
                                c_status_raw = str(h_card.get("status") or "")
                                c_status = status_cn_map.get(c_status_raw, c_status_raw or "未知状态")
                                if c_kind == "butler_group_card":
                                    g_nm = str(h_card.get("group_name") or "新协作组")
                                    c_note = f"\n[新建协作组卡片：「{g_nm}」（状态：{c_status}）"
                                    if h_card.get("created_group_id"):
                                        c_note += f"，已正式创建协作组 {h_card['created_group_id']}（请勿误以为未建组）"
                                    c_note += "]"
                                else:
                                    c_label = str(h_card.get("title") or h_card.get("question") or h_card.get("group_name") or c_kind)
                                    c_note = f"\n[卡片：{c_label}（状态：{c_status}）]"
                                if h_card.get("user_summary"):
                                    c_note += f" {h_card['user_summary']}"
                                h_txt = (h_txt + c_note).strip()
                            if not h_txt:
                                continue
                            butler_api_history.append(
                                {
                                    "role": "user" if hm.get("sender") == "user" else "assistant",
                                    "content": h_txt[:3000],
                                }
                            )
                        effective_prompt = user_text
                        if att_sum:
                            effective_prompt = f"{user_text}\n\n### 用户随消息附带的图片或文件\n{att_sum}"

                def _persist_butler_meta(meta: dict[str, Any], should_write_db: bool) -> None:
                    if should_write_db:
                        self.db.update_butler_message(bid, {"exec_meta": meta})
                    self.emit("butler_progress", {"id": bid, "exec_meta": meta})

                def _emit_butler_delta(d: str) -> None:
                    self.emit("butler_stream", {"id": bid, "delta": d})

                def _emit_butler_thought(td: str) -> None:
                    acc_thought.append(td)
                    self.emit("butler_thought", {"id": bid, "delta": td})

                def _on_butler_sid(new_sid: str) -> None:
                    clean_sid = str(new_sid or "").strip()
                    if clean_sid:
                        self.db.set_setting(f"butler_sid_{sw['id']}", clean_sid)
                        self.db.set_setting(f"butler_cwd_{sw['id']}", butler_cwd)

                try:
                    res = await self._execute_tracked_turn(
                        runner_key=f"butler:{sw['id']}",
                        sw=sw,
                        target_cwd=butler_cwd,
                        prompt_text=effective_prompt,
                        model=use_model,
                        effort=use_effort,
                        effective_perm="read",
                        danger_patterns=settings.get("danger_commands", []),
                        get_ext_session_id=lambda: str(self.db.get_settings().get(f"butler_sid_{sw['id']}", "") or ""),
                        on_session_id=_on_butler_sid,
                        on_progress_meta=_persist_butler_meta,
                        on_delta_emit=_emit_butler_delta,
                        on_thought_emit=_emit_butler_thought,
                        on_session_recreated=_rebuild_butler_full_prompt,
                        is_user_interrupted=lambda: bid in self._interrupted_butler_msg_ids,
                        image_attachments=butler_imgs,
                        api_system_prompt=butler_api_system,
                        api_history=butler_api_history,
                        api_scope=butler_api_scope,
                        timeout=120.0,
                    )
                    final_meta = dict(res.get("exec_meta") or {"active": False})
                    final_meta["active"] = False
                    if res.get("ext_session_id"):
                        self.db.set_setting(f"butler_sid_{sw['id']}", res["ext_session_id"])
                        self.db.set_setting(f"butler_hash_{sw['id']}", new_b_hash)
                        self.db.set_setting(f"butler_cwd_{sw['id']}", butler_cwd)
                        if pending_butler_handoff:
                            self.db.set_setting(f"butler_handoff_{sw['id']}", "")
                    if res.get("session_recreated") and res.get("session_recreate_reason"):
                        self.db.log_diagnostic(
                            "全局管家下游会话未能恢复，已新建干净会话",
                            str(res["session_recreate_reason"]),
                            level="warn",
                            sw_id=sw["id"],
                        )
                    self.db.add_software_usage(
                        sw["id"],
                        int(res.get("tokens", 40)),
                        is_owner=True,
                        cached_tokens=int(res.get("cached_tokens", 0)),
                    )
                    if res.get("quota"):
                        self._record_software_quota_update(sw["id"], res["quota"])
                    self._emit_software_with_members(sw["id"])
                except asyncio.CancelledError:
                    self._interrupted_butler_msg_ids.add(bid)
                    raise
                except Exception as exc:
                    turn_err = str(exc)
                    self._record_software_quota_error(sw["id"], turn_err)
                    self.db.log_diagnostic("全局管家调用失败", turn_err, level="error", sw_id=sw["id"])
                    cur_b = self.db.get_butler_message(bid) or {}
                    final_meta = dict(cur_b.get("exec_meta") or {})
                    final_meta["active"] = False

            raw_reply = str(res.get("text") or "")
            was_user_interrupted = bid in self._interrupted_butler_msg_ids or bool(res.get("interrupted"))
            was_timed_out = bool(res.get("timed_out"))

            clean_text, parsed_actions, action_parse_errors = (
                extract_unitable_actions_detailed(raw_reply) if raw_reply else ("", [], [])
            )
            outbox_acts = drain_toolkit_outbox(str(self.db.workspaces_dir / "_butler")) if not was_user_interrupted else []
            api_emitted_acts = list(res.get("emitted_actions") or []) if not was_user_interrupted else []
            actions: list[dict[str, Any]] = []
            seen_act_sigs: set[str] = set()
            for cand_act in api_emitted_acts + outbox_acts + parsed_actions:
                sig = json.dumps(cand_act, ensure_ascii=False, sort_keys=True)
                if sig not in seen_act_sigs:
                    seen_act_sigs.add(sig)
                    actions.append(cand_act)
            card_obj: dict[str, Any] | None = None
            for act in actions:
                atype = act.get("type") or act.get("card_kind")
                if atype == "butler_group_card":
                    raw_recs = act.get("recommendedMembers") or self._default_recommended_members(softwares)
                    card_obj = {
                        "card_kind": "butler_group_card",
                        "status": "pending",
                        "group_name": act.get("groupName") or "新协作组",
                        "folder_path": str(act.get("folderPath") or act.get("folder_path") or "").strip(),
                        "goal": act.get("goal") or user_text[:80],
                        "recommended_members": self._normalize_recommended_members(raw_recs, softwares),
                    }
                elif atype == "butler_dispatch_card":
                    built_d, err_d = self._build_butler_dispatch_confirm_card(act)
                    if built_d:
                        card_obj = built_d
                    elif err_d:
                        clean_text = (clean_text + f"\n\n（跨群指令未生成确认卡：{err_d}）").strip()
                elif atype == "request_permission_change":
                    built_p, err_p = self._build_permission_change_confirm_card(
                        act,
                        proposer="全局管家",
                        source_channel=source_channel,
                    )
                    if built_p:
                        card_obj = built_p
                    elif err_p:
                        clean_text = (clean_text + f"\n\n（权限调整申请未生成确认卡：{err_p}）").strip()
                elif atype == "butler_message_owner" and self.butler_hub:
                    relay_res = await self.butler_hub.send_message_to_group_owner(
                        group_id_or_name=str(act.get("targetGroup") or act.get("groupId") or act.get("groupName") or ""),
                        text=str(act.get("text") or act.get("message") or ""),
                        intent=str(act.get("intent") or "relay"),
                        source_channel=source_channel,
                        exchange_id=str(act.get("exchangeId") or ""),
                        turn_index=int(act["turnIndex"]) if act.get("turnIndex") else None,
                    )
                    if relay_res.get("ok"):
                        clean_text = (clean_text + f"\n\n（{relay_res.get('receipt', '已转达目标群主并留痕')}）").strip()
                    else:
                        clean_text = (clean_text + f"\n\n（转达未执行：{relay_res.get('error', '')}）").strip()
                elif atype == "contact_user" and self.user_comm:
                    cu_res = await self.user_comm.dispatch_notification(
                        caller_role="butler",
                        caller_id="butler",
                        caller_name="全局管家",
                        group_id=str(act.get("groupId") or ""),
                        tier=str(act.get("tier") or "L2"),
                        l1_subtype=str(act.get("l1Subtype") or ""),
                        title=str(act.get("title") or "全局管家提醒"),
                        body=str(act.get("body") or act.get("text") or ""),
                        action_type=str(act.get("actionType") or "info"),
                        options=list(act.get("options") or []),
                        ref_kind="butler_message",
                        ref_id=bid,
                        force_send_l3=bool(act.get("forceDigest")),
                    )
                    if cu_res.get("ok"):
                        clean_text = (clean_text + f"\n\n（{cu_res.get('receipt', '已联系用户')}）").strip()
                    else:
                        clean_text = (clean_text + f"\n\n（联系用户未执行：{cu_res.get('error', '')}）").strip()
                elif atype == "pref_confirm_card":
                    card_obj = {
                        "card_kind": "pref_confirm_card",
                        "status": "pending",
                        "title": act.get("title") or "个人偏好修改确认",
                        "summary_after": act.get("summary_after") or prefs["summary_text"],
                        "items": [{**it, "checked": True} for it in (act.get("items") or [])],
                    }
                elif atype == "wechat_send_message" and self.external_tools:
                    wx_res = await self.external_tools.evaluate_agent_wechat_send(
                        scope_id="butler",
                        actor_name="全局管家",
                        target=str(act.get("target") or "owner"),
                        text=str(act.get("text") or ""),
                        reason=str(act.get("reason") or ""),
                        file_path=str(act.get("filePath") or act.get("file_path") or ""),
                        source_group=str(act.get("sourceGroup") or act.get("source_group") or act.get("groupId") or ""),
                    )
                    if wx_res.get("mode") == "needs_confirm":
                        card_obj = wx_res.get("card")
                    elif wx_res.get("mode") == "sent":
                        clean_text = (clean_text + f"\n\n（{wx_res.get('summary','已通过微信发送')}）").strip()
                    elif wx_res.get("mode") == "blocked":
                        clean_text = (clean_text + f"\n\n（微信发送未执行：{wx_res.get('error','')}）").strip()
                elif atype == "handoff_fresh_session" and sw:
                    h_note = str(act.get("handoffNote") or act.get("handoff_note") or act.get("summary") or "").strip()
                    h_reason = str(act.get("reason") or "当前管家对话上下文已较长，切换干净新会话").strip()
                    self.registry.close_runner(f"butler:{sw['id']}")
                    self.db.set_setting(f"butler_sid_{sw['id']}", "")
                    self.db.set_setting(f"butler_hash_{sw['id']}", "")
                    self.db.set_setting(f"butler_handoff_{sw['id']}", h_note or f"上一轮全局管家主动切换新会话（原因：{h_reason}）。")
                    clean_text = (clean_text + f"\n\n（已按你的当前上下文情况归档旧对话，下一轮将自动开启干净新对话：{h_reason}）").strip()
                elif atype == "record_memory":
                    try:
                        rec_res = record_memory_note(
                            db=self.db,
                            workspace_root="",
                            group_id="",
                            scope="global",
                            category=str(act.get("category") or "preference"),
                            text=str(act.get("text") or ""),
                            actor="全局管家",
                        )
                        clean_text = (clean_text + f"\n\n（已投递一条个人偏好笔记至{rec_res.get('destination','待整理队列')}）").strip()
                    except Exception as exc:
                        clean_text = (clean_text + f"\n\n（记忆笔记投递未完成：{exc}）").strip()
                elif atype == "butler_scan_card":
                    card_obj = {
                        "card_kind": "butler_scan_card",
                        "status": "active",
                        "title": str(act.get("title") or "本机 AI 软件扫描与连接状态"),
                        "subtitle": str(act.get("subtitle") or "可直接重新扫描本机软件、登录已有客户端，或快捷添加云端 API 接口。"),
                        "auto_scan": bool(act.get("autoScan") or act.get("auto_scan")),
                        "show_api_shortcut": bool(act.get("showApiShortcut", act.get("show_api_shortcut", True))),
                        "show_wechat_shortcut": bool(act.get("showWechatShortcut", act.get("show_wechat_shortcut", False))),
                        "workflow_id": str(act.get("workflowId") or act.get("workflow_id") or ""),
                    }
                elif atype == "butler_api_key_card":
                    card_obj = {
                        "card_kind": "butler_api_key_card",
                        "status": "active",
                        "title": str(act.get("title") or "安全接入兼容 API 接口"),
                        "subtitle": str(act.get("subtitle") or "密钥由页面直连本机加密保存，绝不会写入聊天记录或传给任何 AI 模型。"),
                        "preset": str(act.get("preset") or ""),
                        "workflow_id": str(act.get("workflowId") or act.get("workflow_id") or ""),
                    }
                elif atype == "butler_wechat_card":
                    card_obj = {
                        "card_kind": "butler_wechat_card",
                        "status": "active",
                        "title": str(act.get("title") or "微信（OpenClaw 官方通道）绑定与管理"),
                        "subtitle": str(act.get("subtitle") or "二维码在本地浏览器生成；支持首次绑定、重新扫码换绑、断开重连与测试发送。"),
                        "show_notifications_jump": bool(act.get("showNotificationsJump", act.get("show_notifications_jump", True))),
                        "workflow_id": str(act.get("workflowId") or act.get("workflow_id") or ""),
                    }
                elif atype == "butler_settings_jump_card":
                    raw_targets = act.get("targets") if isinstance(act.get("targets"), list) else []
                    norm_targets = []
                    for tg in raw_targets:
                        if isinstance(tg, dict) and str(tg.get("section") or "").strip():
                            norm_targets.append(
                                {
                                    "label": str(tg.get("label") or "前往对应设置 →"),
                                    "section": str(tg.get("section") or "").strip(),
                                    "subtab": str(tg.get("subtab") or "").strip(),
                                    "highlightSelector": str(tg.get("highlightSelector") or tg.get("highlight_selector") or "").strip(),
                                }
                            )
                    if not norm_targets and str(act.get("section") or "").strip():
                        norm_targets.append(
                            {
                                "label": str(act.get("label") or "前往对应设置 →"),
                                "section": str(act.get("section") or "").strip(),
                                "subtab": str(act.get("subtab") or "").strip(),
                                "highlightSelector": str(act.get("highlightSelector") or act.get("highlight_selector") or "").strip(),
                            }
                        )
                    if norm_targets:
                        card_obj = {
                            "card_kind": "butler_settings_jump_card",
                            "status": "active",
                            "title": str(act.get("title") or "直达对应设置项"),
                            "subtitle": str(act.get("subtitle") or "点击下方按钮将自动打开设置中心并高亮定位到目标区域。"),
                            "targets": norm_targets,
                            "workflow_id": str(act.get("workflowId") or act.get("workflow_id") or ""),
                        }
                elif atype in UI_WIDGET_TYPES:
                    w_built = build_normalized_widget_card(act, sender_name="全局管家")
                    if w_built:
                        card_obj = w_built

            if action_parse_errors and not card_obj and not actions and not was_user_interrupted:
                self.db.log_diagnostic(
                    "全局管家卡片块解析失败",
                    "；".join(action_parse_errors),
                    level="warn",
                    sw_id=sw["id"] if sw else "",
                )
                clean_text = (
                    clean_text
                    + "\n\n（系统提示：本轮卡片内容格式解析未通过，已记录诊断日志；你可以直接回复「重发卡片」让我重新生成。）"
                ).strip()

            if mode == "chat" and not card_obj and not was_user_interrupted and not was_timed_out and not turn_err:
                try:
                    wx_st_fb = self.external_tools.get_wechat_status() if self.external_tools else None
                    matched_wf = get_matched_enabled_workflow(
                        self.db, user_text, softwares=softwares, wechat_status=wx_st_fb
                    )
                    if matched_wf and matched_wf.get("default_opening_card"):
                        _, fb_card = build_instant_workflow_card(
                            matched_wf["id"], softwares=softwares, wechat_status=wx_st_fb
                        )
                        if fb_card:
                            card_obj = fb_card
                except Exception:
                    pass

            if mode == "organize_prefs" and not card_obj and not was_user_interrupted and not was_timed_out and not turn_err:
                notes = prefs.get("pending_notes") or []
                items = [
                    {
                        "topic": "近期协作习惯",
                        "before": "（新增条目）",
                        "after": n.get("text", ""),
                        "reason": n.get("source", "根据近期群内反馈整理"),
                        "checked": True,
                    }
                    for n in notes
                ] or [
                    {
                        "topic": "沟通与交付习惯",
                        "before": prefs["summary_text"][:60],
                        "after": "先给结论与验收条件，再用简短步骤落实改动，避免冗余铺垫。",
                        "reason": "根据近期全局管家对话整理",
                        "checked": True,
                    }
                ]
                card_obj = {
                    "card_kind": "pref_confirm_card",
                    "status": "pending",
                    "title": "个人偏好修改方案确认",
                    "summary_after": prefs["summary_text"],
                    "items": items,
                }

            # Explicit failure / timeout / interrupt handling (`S03-v1.2` Ch 6) — never mask empty failure as a card prompt!
            mark_interrupted = False
            if was_user_interrupted:
                mark_interrupted = True
                final_text = clean_text or "（已停止当前输出，可点下方重试或继续提问）"
            elif turn_err and not clean_text and not card_obj:
                mark_interrupted = True
                final_text = f"与 {sw['name']} 通信出现中断（{turn_err[:120]}），可点下方「重新执行本轮」或「重置连接并重跑」，也可在顶栏切换其他模型。"
            elif was_timed_out and not clean_text and not card_obj:
                mark_interrupted = True
                final_text = "（本轮长时间未收到新响应已超时停止，尚未生成正文；可点下方「重新执行本轮」或「重置连接并重跑」）"
                _b_diag = res.get("diag_info") or {}
                _b_stderr = " | ".join(str(x) for x in (_b_diag.get("stderr_tail") or [])[-4:])
                self.db.log_diagnostic(
                    f"全局管家（{sw['name']}）超时停止",
                    f"模型={sw.get('default_model', '')}；最后动作={_b_diag.get('last_activity_label') or '无'}；"
                    f"读文件={_b_diag.get('read_files_count', 0)}次({_b_diag.get('read_bytes_total', 0)}B)；"
                    f"思考字数={_b_diag.get('thought_chars', 0)}；stderr={_b_stderr or '无'}",
                    level="warn",
                    sw_id=sw["id"],
                )
            elif not clean_text and not card_obj:
                mark_interrupted = True
                final_text = "（本轮未收到模型返回正文，可点下方「重新执行本轮」或「重置连接并重跑」）"
            else:
                final_text = clean_text or "已为你整理好建议，请确认下方卡片："

            thought_joined = "".join(acc_thought) or str(res.get("thought") or "")
            final_msg = self.db.update_butler_message(
                bid,
                {
                    "text": final_text,
                    "thought_text": thought_joined,
                    "card": card_obj,
                    "exec_meta": final_meta,
                    "interrupted": mark_interrupted,
                },
            )
            if isinstance(card_obj, dict) and card_obj.get("card_kind") in ("butler_group_card", "pref_confirm_card"):
                superseded = self.db.supersede_pending_butler_cards(
                    str(card_obj["card_kind"]),
                    exclude_bmsg_id=bid,
                    reason="superseded_by_newer",
                )
                for old_msg in superseded:
                    self.emit("butler_message_updated", {"message": old_msg})
            self.emit("butler_message_updated", {"message": final_msg})
            return final_msg  # type: ignore
        finally:
            was_explicit_cancel = bid in self._interrupted_butler_msg_ids
            self._interrupted_butler_msg_ids.discard(bid)
            if self._active_butler_msg_id == bid:
                self._active_butler_msg_id = ""
                self._active_butler_sw_id = ""
            if self._butler_task is asyncio.current_task():
                self._butler_task = None
            self._emit_butler_state()
            # Drain next queued butler message sequentially (FIFO), identical to group `_drain_member_queue`!
            if not was_explicit_cancel:
                try:
                    self._drain_next_butler_queue_item()
                except Exception:
                    pass

    def _normalize_recommended_members(
        self, raw_members: list[dict[str, Any]], softwares: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        conn = [s for s in softwares if s["status"] == "connected"]
        pool = conn or softwares
        sw_map = {s["id"]: s for s in softwares}
        out: list[dict[str, Any]] = []
        used_names: set[str] = set()
        for idx, rm in enumerate(raw_members or []):
            if not isinstance(rm, dict):
                continue
            req_sw = rm.get("swId") or rm.get("sw_id") or ""
            sw = sw_map.get(req_sw) or (pool[idx % len(pool)] if pool else None)
            sw_id = sw["id"] if sw else (req_sw or "antigravity")
            chosen_m, eff = resolve_member_model_and_effort(
                sw,
                str(rm.get("model") or ""),
                str(rm.get("effort") or ""),
            )
            perm = str(rm.get("perm") or "read").strip()
            if perm not in ("read", "write", "exec"):
                perm = "read"
            is_owner = idx == 0 or bool(rm.get("isOwner") or rm.get("is_owner"))
            role_kind = "owner" if is_owner else (rm.get("roleKind") or rm.get("role_kind") or "worker")
            chk_ids = [str(x).strip() for x in (rm.get("checklists") or rm.get("checklistIds") or []) if str(x).strip()]
            raw_rt = str(rm.get("roleTitle") or rm.get("role_title") or "").strip()
            raw_rp = str(rm.get("rolePrompt") or rm.get("role_prompt") or "").strip()
            clean_rt = clean_short_duty(raw_rt, is_owner=is_owner, role_kind=role_kind, role_prompt=raw_rp) or raw_rt
            if not clean_rt:
                clean_rt = "统筹规划、分工与验收" if is_owner else ("跟进步骤进度与交付验收" if role_kind == "pm" else "落实分步任务与交付")
            raw_name = sanitize_member_nickname(str(rm.get("name") or rm.get("memberName") or ""))
            base_name = (
                "群主"
                if (is_owner and not raw_name)
                else (raw_name or derive_role_nickname(raw_rt or clean_rt, is_owner=is_owner, role_kind=role_kind, role_prompt=raw_rp))
            )
            final_name = base_name
            if final_name in used_names:
                seq = 2
                while f"{base_name}-{seq}" in used_names:
                    seq += 1
                final_name = f"{base_name}-{seq}"
            used_names.add(final_name)
            out.append(
                {
                    **rm,
                    "name": final_name,
                    "swId": sw_id,
                    "model": chosen_m,
                    "effort": eff,
                    "perm": perm,
                    "isOwner": is_owner,
                    "roleKind": role_kind,
                    "checklists": chk_ids,
                    "roleTitle": clean_rt,
                    "rolePrompt": raw_rp,
                }
            )
        return out or self._default_recommended_members(softwares)

    def _default_recommended_members(self, softwares: list[dict[str, Any]]) -> list[dict[str, Any]]:
        conn = [s for s in softwares if s["status"] == "connected"]
        if not conn:
            return []
        owner_sw = conn[0]
        worker_sw = conn[1] if len(conn) > 1 else conn[0]
        res = [
            {
                "name": "群主",
                "swId": owner_sw["id"],
                "model": owner_sw["default_model"],
                "effort": "medium",
                "perm": "exec",
                "isOwner": True,
                "roleKind": "owner",
                "roleTitle": "统筹拆解步骤、分工与验收",
                "rolePrompt": "负责拆解任务步骤、派发任务简报并核对完成依据。",
            },
            {
                "name": "开发实现",
                "swId": worker_sw["id"],
                "model": worker_sw["default_model"],
                "effort": "medium",
                "perm": "write",
                "isOwner": False,
                "roleKind": "worker",
                "roleTitle": "落实方案或文件修改并自测",
                "rolePrompt": "负责按任务简报落实具体方案或文件修改并完成自测。",
            },
        ]
        if len(conn) > 2:
            rev_sw = conn[2]
            res.append(
                {
                    "swId": rev_sw["id"],
                    "model": rev_sw["default_model"],
                    "effort": "low",
                    "perm": "read",
                    "isOwner": False,
                    "roleTitle": "检查挑错",
                    "rolePrompt": "负责只读审阅产出内容，指出遗漏或风险，不直接修改他人文件。",
                }
            )
        return res

    def trigger_butler_score_card(self) -> dict[str, Any]:
        """Insert an interactive 1~10 preference experience score card in Global Butler (`U-19`, Component B)."""
        msg = self.db.add_butler_message(
            {
                "sender": "butler",
                "sw_id": "antigravity",
                "model_label": "偏好体验回访",
                "text": "想请教你：最近各协作组对《我的个人偏好》的遵守程度，你觉得能打几分？打完分我会据此复盘调整。",
                "card": {
                    "card_kind": "score_card",
                    "status": "pending",
                    "question": "近期 AI 成员对《我的个人偏好》的贴合度评分（1~10 分）",
                    "low_label": "1 分（经常忘掉或违背）",
                    "high_label": "10 分（非常贴合习惯）",
                    "score": 8,
                    "comment": "",
                },
            }
        )
        self.emit("butler_message", {"message": msg})
        return msg

    def launch_workflow_skill(self, wf_id: str, *, auto_triggered: bool = False) -> dict[str, Any]:
        """Launch a built-in Workflow Skill immediately inside Global Butler chat with its opening interactive card."""
        softwares = self.db.list_softwares()
        wx_status = self.external_tools.get_wechat_status() if self.external_tools else None
        text, card = build_instant_workflow_card(wf_id, softwares=softwares, wechat_status=wx_status)
        wf_state = set_workflow_skill_state(self.db, wf_id, status="in_progress", increment_runs=True)
        msg = self.db.add_butler_message(
            {
                "sender": "butler",
                "text": text,
                "sw_id": "workflow_skill",
                "model_label": "Workflow Skill 引导",
                "card": card,
                "exec_meta": {
                    "workflow_id": wf_id,
                    "auto_triggered": bool(auto_triggered),
                    "active": False,
                    "phase": "流程引导已就绪",
                },
            }
        )
        self.emit("butler_message", {"message": msg})
        return {"ok": True, "message": msg, "workflow_state": wf_state}

    async def submit_butler_card_action(self, bmsg_id: str, action_payload: dict[str, Any]) -> dict[str, Any]:
        bmsg = self.db.get_butler_message(bmsg_id)
        if not bmsg or not bmsg.get("card"):
            return {"ok": False, "error": "未找到对应卡片"}
        card = dict(bmsg["card"])
        kind = card.get("card_kind")
        act = action_payload.get("action", "confirm")

        if act == "cancel":
            card["status"] = "cancelled"
            updated = self.db.update_butler_message(bmsg_id, {"card": card})
            self.emit("butler_message_updated", {"message": updated})
            return {"ok": True, "message": updated}

        if kind == "butler_group_card":
            g_name = action_payload.get("group_name") or card.get("group_name") or "新协作组"
            goal = action_payload.get("goal") or card.get("goal") or ""
            folder_path = action_payload.get("folder_path") or ""
            rec_members = action_payload.get("members") or card.get("recommended_members") or []
            grp = await self.create_group_with_onboarding(
                name=g_name,
                goal=goal,
                folder_path=folder_path,
                dispatch_mode=action_payload.get("dispatch_mode", "plan"),
                members_spec=rec_members,
                created_from="butler",
            )
            card["status"] = "confirmed"
            card["created_group_id"] = grp["id"]
            card["recommended_members"] = rec_members
            updated = self.db.update_butler_message(bmsg_id, {"card": card})
            for old_msg in self.db.supersede_pending_butler_cards(
                "butler_group_card",
                exclude_bmsg_id=bmsg_id,
                before_created_at=float(bmsg.get("created_at") or 0) or None,
                reason="superseded_by_confirmed",
                matched_group_id=grp["id"],
            ):
                self.emit("butler_message_updated", {"message": old_msg})
            self.emit("butler_message_updated", {"message": updated})
            return {"ok": True, "group": self._enrich_group_for_client(grp)}

        if kind == "pref_confirm_card":
            cur_pref = self.db.get_current_preferences()
            accepted_items = [it for it in (action_payload.get("items") or card.get("items") or []) if it.get("checked", True)]
            topics = list(cur_pref["topics"])
            p_sec = normalize_global_profile_sections(cur_pref)
            updated_model_keys: list[str] = []
            general_items: list[dict[str, Any]] = []
            for it in accepted_items:
                mu = it.get("model_update")
                if isinstance(mu, dict) and (mu.get("profile_key") or mu.get("canonical_model_id")):
                    pkey = canonicalize_model_id(str(mu.get("profile_key") or mu.get("canonical_model_id") or ""))
                    if pkey:
                        cur_cust = self.db.get_model_profile_custom(pkey) or {}
                        cur_meta = dict(cur_cust.get("custom_meta") or {})
                        patch_mp: dict[str, Any] = {}
                        if mu.get("task_category") and mu.get("manual_level") in ("high", "balanced", "low"):
                            mp_prefs = dict(cur_meta.get("manual_task_prefs") or {})
                            mp_prefs[str(mu["task_category"])] = str(mu["manual_level"])
                            patch_mp["manual_task_prefs"] = mp_prefs
                        if isinstance(mu.get("strengths_zh"), list) and mu["strengths_zh"]:
                            patch_mp["strengths_zh"] = [str(x) for x in mu["strengths_zh"] if str(x).strip()]
                        if isinstance(mu.get("weaknesses_zh"), list) and mu["weaknesses_zh"]:
                            patch_mp["weaknesses_zh"] = [str(x) for x in mu["weaknesses_zh"] if str(x).strip()]
                        append_md = str(mu.get("append_md") or "").strip()
                        replace_md = str(mu.get("custom_md") or "").strip()
                        if replace_md:
                            patch_mp["custom_md"] = replace_md + "\n"
                        elif append_md or mu.get("init_dedicated_file"):
                            existing_full = str(cur_cust.get("custom_md") or "").strip()
                            if not existing_full:
                                fam_id = classify_model_family(pkey)
                                base_p = resolve_model_profile(pkey, custom_override=cur_cust, family_override=self.db.get_model_profile_custom(f"family:{fam_id}"))
                                existing_full = str(base_p.get("full_markdown") or "").strip()
                            patch_mp["custom_md"] = (existing_full + "\n\n" + append_md + "\n") if append_md else (existing_full + "\n")
                        if patch_mp:
                            self.db.upsert_model_profile_custom(pkey, patch_mp)
                            updated_model_keys.append(pkey)
                    # Also record concise trace inside the unified "模型使用偏好" topic of personal preferences
                    after_m = (it.get("after") or "").strip()
                    if after_m:
                        matched_mp = next((t for t in topics if t["title"] == "模型使用偏好"), None)
                        if matched_mp:
                            if after_m not in matched_mp["content"]:
                                matched_mp["content"] = matched_mp["content"].rstrip("。；") + f"；{after_m}"
                        else:
                            topics.append({"id": f"topic-{uuid.uuid4().hex[:6]}", "title": "模型使用偏好", "content": after_m})
                    continue

                general_items.append(it)
                cat_key = str(it.get("category") or "").strip().lower()
                t_name = str(it.get("topic") or "补充偏好").strip()
                after_txt = sanitize_objective_profile_text((it.get("after") or "").strip())
                if not after_txt:
                    continue
                if cat_key == "forbidden" or "禁止" in t_name or "红线" in t_name:
                    if not any(r.get("text") == after_txt for r in p_sec["forbidden_rules"]):
                        p_sec["forbidden_rules"].append({"id": f"forbid-{uuid.uuid4().hex[:6]}", "text": after_txt, "locked": True})
                elif cat_key == "dislike" or "排斥" in t_name or "厌恶" in t_name or "反感" in t_name:
                    if after_txt not in p_sec["dislikes"]:
                        p_sec["dislikes"].append(after_txt)
                elif cat_key == "habit" or "做事习惯" in t_name or "决策" in t_name:
                    if after_txt not in p_sec["work_habits"]:
                        p_sec["work_habits"].append(after_txt)
                elif cat_key == "background" or "个人背景" in t_name or "画像" in t_name:
                    cur_dom = p_sec["user_background"].get("role_and_domain", "")
                    p_sec["user_background"]["role_and_domain"] = f"{cur_dom}；{after_txt}".strip("；") if cur_dom else after_txt
                else:
                    matched = next((t for t in topics if t["title"] == t_name), None)
                    if matched:
                        matched["content"] = matched["content"].rstrip("。") + f"；{after_txt}"
                    else:
                        topics.append({"id": f"topic-{uuid.uuid4().hex[:6]}", "title": t_name, "content": after_txt})

            p_sec["specialty_topics"] = topics
            new_summary = sanitize_objective_profile_text((action_payload.get("summary_after") or card.get("summary_after") or cur_pref["summary_text"]).strip())
            if general_items:
                extra_brief = "；".join(sanitize_objective_profile_text(it.get("after", ""))[:40] for it in general_items if it.get("after"))
                if extra_brief and extra_brief not in new_summary:
                    new_summary = f"{new_summary.rstrip('。；')}；{extra_brief}"
            ver_num = len(self.db.list_preference_versions()) + 1
            ver_lbl = f"v1.{ver_num - 1} 管家模型偏好确认" if (updated_model_keys and not general_items) else f"v1.{ver_num - 1} 管家确认更新"
            new_pref = self.db.save_new_preference_version(
                version_label=ver_lbl,
                fixed_rules=[r["text"] for r in p_sec["forbidden_rules"]],
                summary_text=new_summary,
                topics=topics,
                pending_notes=[] if general_items else list(cur_pref.get("pending_notes") or []),
                profile_sections=p_sec,
                allow_user_unlock=False,
            )
            # Reset consensus hash on members so they receive the updated preference summary next turn (S02 Ch 8)
            for m in self.db.list_members():
                self.db.update_member(m["id"], {"last_sent_consensus_hash": ""})
            card["status"] = "confirmed"
            card["updated_models"] = updated_model_keys
            updated = self.db.update_butler_message(bmsg_id, {"card": card})
            for old_msg in self.db.supersede_pending_butler_cards(
                "pref_confirm_card",
                exclude_bmsg_id=bmsg_id,
                before_created_at=float(bmsg.get("created_at") or 0) or None,
                reason="superseded_by_confirmed",
            ):
                self.emit("butler_message_updated", {"message": old_msg})
            self.emit("butler_message_updated", {"message": updated})
            self.emit("preferences_updated", {"preferences": new_pref})
            if updated_model_keys:
                self.emit("model_profiles_updated", {"profiles": self.build_model_profiles_catalog(), "updated_models": updated_model_keys})
            return {"ok": True, "preferences": new_pref, "updated_models": updated_model_keys}

        if kind == "score_card":
            score = int(action_payload.get("score", 8))
            comment = (action_payload.get("comment") or "").strip()
            card["status"] = "confirmed"
            card["score"] = score
            card["comment"] = comment
            updated = self.db.update_butler_message(bmsg_id, {"card": card})
            self.emit("butler_message_updated", {"message": updated})
            if score <= 7 or comment:
                cur_pref = self.db.get_current_preferences()
                notes = list(cur_pref.get("pending_notes") or [])
                notes.append({"id": f"pn-{uuid.uuid4().hex[:6]}", "text": f"偏好体验打分 {score}/10：{comment or '希望更严格遵守已有偏好'}", "source": "偏好打分卡"})
                self.db.update_pending_preference_notes(notes)
                asyncio.create_task(self.send_butler_message(f"我刚提交了偏好体验打分 {score}/10，补充感受：{comment or '请帮我复盘优化'}", mode="organize_prefs"))
            return {"ok": True, "message": updated}

        if kind == "external_send_card":
            edited_text = str(action_payload.get("text") if "text" in action_payload else (card.get("text") or "")).strip()
            if self.external_tools:
                sent = await self.external_tools.execute_confirmed_wechat_send(card, edited_text=edited_text, actor="butler_confirmed")
                if not sent.get("ok"):
                    return {"ok": False, "error": sent.get("error") or "微信发送失败"}
            card["status"] = "confirmed"
            card["text"] = edited_text
            fname_note = f"文件「{card['file_name']}」" if card.get("file_name") else ""
            text_note = f"：{edited_text[:60]}" if edited_text else ""
            card["user_summary"] = f"已确认通过微信发给「{card.get('target_label','对象')}」{fname_note}{text_note}"
            updated = self.db.update_butler_message(bmsg_id, {"card": card})
            self.emit("butler_message_updated", {"message": updated})
            return {"ok": True, "message": updated}

        if kind in UI_WIDGET_TYPES:
            if kind == "action_confirm_card":
                edited_body = str(action_payload.get("body_text") if "body_text" in action_payload else card.get("body_text") or "")
                card["body_text"] = edited_body
                if isinstance(action_payload.get("values"), dict):
                    vals = action_payload["values"]
                    for ef in card.get("editable_fields") or []:
                        if ef.get("key") in vals:
                            ef["value"] = str(vals[ef["key"]])
                if act == "draft":
                    summary_txt = self._summarize_widget_submission(card, {**action_payload, "action": "draft"})
                    card["status"] = "draft_saved"
                    card["submission"] = action_payload
                    card["user_summary"] = summary_txt
                    updated = self.db.update_butler_message(bmsg_id, {"card": card})
                    self.emit("butler_message_updated", {"message": updated})
                    asyncio.create_task(self.send_butler_message(f"我在卡片「{card.get('title') or '操作确认卡'}」选择了仅保存草稿：{summary_txt}。请暂不对外发送，按草稿继续。"))
                    return {"ok": True, "message": updated}
                if card.get("connector_id") == "wechat_openclaw" and self.external_tools:
                    sent = await self.external_tools.execute_confirmed_wechat_send(card, edited_text=edited_body, actor="butler_confirmed")
                    if not sent.get("ok"):
                        return {"ok": False, "error": sent.get("error") or "微信发送失败"}
                if isinstance(card.get("dispatch_meta"), dict):
                    disp_res = await self._execute_butler_group_dispatch(card["dispatch_meta"], edited_body=edited_body)
                    if not disp_res.get("ok"):
                        return {"ok": False, "error": disp_res.get("error") or "跨群指令下发失败"}
                    card["status"] = "confirmed"
                    card["submission"] = action_payload
                    card["user_summary"] = disp_res.get("summary") or "已下发到目标协作组"
                    updated = self.db.update_butler_message(bmsg_id, {"card": card})
                    self.emit("butler_message_updated", {"message": updated})
                    return {"ok": True, "message": updated, "target_group_id": disp_res.get("group_id", "")}
                if isinstance(card.get("permission_change_meta"), dict):
                    perm_res = await self._execute_confirmed_permission_change(
                        card["permission_change_meta"],
                        values=action_payload.get("values") if isinstance(action_payload.get("values"), dict) else None,
                        edited_body=edited_body,
                        actor="butler_confirmed",
                    )
                    if not perm_res.get("ok"):
                        return {"ok": False, "error": perm_res.get("error") or "权限调整执行失败"}
                    card["status"] = "confirmed"
                    card["submission"] = action_payload
                    card["user_summary"] = perm_res.get("summary") or "已按确认调整权限"
                    updated = self.db.update_butler_message(bmsg_id, {"card": card})
                    self.emit("butler_message_updated", {"message": updated})
                    if self.user_comm:
                        self.user_comm.mark_handled(ref_id=bmsg_id, handled_via="desktop")
                    return {
                        "ok": True,
                        "message": updated,
                        "target_group_id": perm_res.get("group_id", ""),
                        "duration_mode": perm_res.get("duration_mode", "once"),
                    }
            summary_txt = self._summarize_widget_submission(card, action_payload)
            card["status"] = "confirmed"
            card["submission"] = action_payload
            card["user_summary"] = summary_txt
            updated = self.db.update_butler_message(bmsg_id, {"card": card})
            self.emit("butler_message_updated", {"message": updated})
            asyncio.create_task(self.send_butler_message(f"我在刚才的卡片「{card.get('title') or card.get('question') or '确认卡'}」中已确认：{summary_txt}。请继续。"))
            return {"ok": True, "message": updated}

        return {"ok": False, "error": "未知的管家卡片类型"}

    def _build_butler_dispatch_confirm_card(self, act: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """Normalize `butler_dispatch_card` into a user-confirmed `action_confirm_card` (`S18-v0.1`)."""
        ref = str(act.get("targetGroup") or act.get("target_group") or act.get("groupId") or act.get("group_id") or "").strip()
        if not ref:
            return None, "缺少目标协作组名称或编号"
        try:
            if self.tool_gateway:
                grp = self.tool_gateway._resolve_group_by_ref(ref, include_archived=True)
            else:
                grp = self.db.get_group(ref) or next(
                    (g for g in self.db.list_groups(include_archived=True) if ref.lower() in str(g.get("name") or "").lower()),
                    None,
                )
                if not grp:
                    raise ValueError(f"未找到与「{ref}」匹配的协作组。")
        except Exception as exc:
            return None, str(exc)

        if grp.get("archived"):
            return None, f"协作组「{grp['name']}」已归档，当前为只读状态，无法下发新指令。"

        op = str(act.get("operation") or act.get("op") or "send_message").strip().lower()
        if op not in ("send_message", "pause_all", "resume"):
            op = "send_message"
        target_member = str(act.get("targetMember") or act.get("target_member") or "").strip()
        op_labels = {
            "send_message": "向协作组转达指令",
            "pause_all": "暂停该协作组全部成员",
            "resume": "恢复该协作组运行",
        }
        body_text = str(act.get("message") or act.get("text") or act.get("bodyText") or "").strip()
        if op == "pause_all" and not body_text:
            body_text = f"暂停协作组「{grp['name']}」内全部成员的当前运行。"
        elif op == "resume" and not body_text:
            body_text = f"恢复协作组「{grp['name']}」内成员的运行。"
        recipient = f"{grp['name']} · @{target_member}" if target_member else f"{grp['name']} · 群主"
        return {
            "card_kind": "action_confirm_card",
            "status": "pending",
            "title": str(act.get("title") or f"确认{op_labels[op]}：{grp['name']}"),
            "target_app": "UniTable 协作组",
            "recipient": recipient,
            "action_summary": f"动作类型：{op_labels[op]}（确认后会在目标群聊留痕，对方正忙时自动排队，不强行打断）",
            "risk_level": "destructive" if op == "pause_all" else "external_send",
            "body_text": body_text,
            "editable_fields": [],
            "allow_draft_save": False,
            "confirm_label": "确认下发到该协作组",
            "proposer": "全局管家",
            "dispatch_meta": {
                "group_id": grp["id"],
                "group_name": grp["name"],
                "operation": op,
                "target_member": target_member,
            },
        }, ""

    async def _execute_butler_group_dispatch(self, meta: dict[str, Any], *, edited_body: str = "") -> dict[str, Any]:
        """Execute a user-confirmed cross-group command from Global Butler with full transparency in the target group."""
        target_gid = str(meta.get("group_id") or "").strip()
        grp = self.db.get_group(target_gid)
        if not grp:
            return {"ok": False, "error": "目标协作组不存在或已被删除。"}
        if grp.get("archived"):
            return {"ok": False, "error": f"协作组「{grp['name']}」已归档，当前为只读状态。"}

        op = str(meta.get("operation") or "send_message").strip().lower()
        target_member = str(meta.get("target_member") or "").strip()

        if op == "pause_all":
            await self.pause_or_resume_all(target_gid, True)
            n_txt = "【全局管家代用户确认执行】已暂停本协作组全部成员运行。"
            n_msg = self.db.add_message(
                {
                    "group_id": target_gid,
                    "sender_id": "system",
                    "sender_name": "全局管家代转达",
                    "kind": "notice",
                    "text": n_txt,
                    "card": {"card_kind": "notice", "level": "important", "summary": n_txt, "detail": edited_body},
                }
            )
            self._append_and_emit_message(grp, n_msg)
            return {"ok": True, "group_id": target_gid, "summary": f"已暂停「{grp['name']}」全部成员并在群内留痕"}

        if op == "resume":
            await self.pause_or_resume_all(target_gid, False)
            n_txt = "【全局管家代用户确认执行】已恢复本协作组运行。"
            n_msg = self.db.add_message(
                {
                    "group_id": target_gid,
                    "sender_id": "system",
                    "sender_name": "全局管家代转达",
                    "kind": "notice",
                    "text": n_txt,
                    "card": {"card_kind": "notice", "level": "info", "summary": n_txt, "detail": edited_body},
                }
            )
            self._append_and_emit_message(grp, n_msg)
            return {"ok": True, "group_id": target_gid, "summary": f"已恢复「{grp['name']}」运行并在群内留痕"}

        clean_body = (edited_body or "").strip()
        if not clean_body:
            return {"ok": False, "error": "转达指令内容不能为空。"}
        members = grp.get("members") or self.db.list_members(group_id=target_gid)
        target_m = None
        if target_member:
            target_m = next((m for m in members if m["name"] == target_member), None)
        if not target_m:
            target_m = next((m for m in members if m.get("is_owner")), None) or (members[0] if members else None)
        explicit = [target_m["name"]] if target_m else None
        prefix = f"@{target_m['name']} " if target_m else ""
        relay_text = f"{prefix}【全局管家代用户确认转达】{clean_body}"
        await self.send_user_message(
            group_id=target_gid,
            text=relay_text,
            explicit_targets=explicit,
        )
        tgt_lbl = target_m["name"] if target_m else "群主"
        return {
            "ok": True,
            "group_id": target_gid,
            "summary": f"已转达给「{grp['name']}」的 {tgt_lbl}：{clean_body[:60]}",
        }

    # -------------------- Unified Permission Change Request & Mandatory Confirmation Executor --------------------
    def _build_permission_change_confirm_card(
        self,
        act: dict[str, Any],
        *,
        default_group_id: str = "",
        default_member_name: str = "",
        proposer: str = "全局管家",
        source_channel: str = "desktop",
    ) -> tuple[dict[str, Any] | None, str]:
        """Build a standardized user-confirmed `action_confirm_card` for any permission adjustment proposal."""
        ref = str(
            act.get("targetGroup")
            or act.get("target_group")
            or act.get("groupId")
            or act.get("group_id")
            or default_group_id
            or ""
        ).strip()
        if not ref:
            return None, "缺少目标协作组名称或编号"
        try:
            if self.tool_gateway:
                grp = self.tool_gateway._resolve_group_by_ref(ref, include_archived=True)
            else:
                grp = self.db.get_group(ref) or next(
                    (g for g in self.db.list_groups(include_archived=True) if ref.lower() in str(g.get("name") or "").lower()),
                    None,
                )
                if not grp:
                    raise ValueError(f"未找到与「{ref}」匹配的协作组。")
        except Exception as exc:
            return None, str(exc)

        if grp.get("archived"):
            return None, f"协作组「{grp['name']}」已归档，当前为只读状态，无法调整权限。"

        perm_type = str(act.get("permissionType") or act.get("permission_type") or "").strip().lower()
        req_val = str(act.get("requestedValue") or act.get("requested_value") or "").strip().lower()
        reason = str(act.get("reason") or "").strip() or "当前任务需要对应操作权限"
        resume_instruction = str(
            act.get("resumeInstruction") or act.get("resume_instruction") or act.get("message") or ""
        ).strip()
        req_dur = str(act.get("durationMode") or act.get("duration_mode") or "once").strip().lower()
        if req_dur not in ("once", "persistent"):
            req_dur = "once"

        opt_once = "本次临时允许（任务完成后自动收回）"
        opt_persist = "后续持久生效"

        perm_cn = {"read": "只能看", "write": "能改文件", "exec": "能执行命令"}
        dc_cn = {"none": "关闭直联", "desktop": "仅桌面直联", "all": "桌面与远程直联"}
        ext_cn = {"authorize": "允许使用微信通道", "revoke": "收回微信通道授权"}

        members = grp.get("members") or self.db.list_members(group_id=grp["id"])
        target_m: dict[str, Any] | None = None
        connector_id = str(act.get("connectorId") or act.get("connector_id") or "wechat_openclaw").strip() or "wechat_openclaw"
        from_val = ""
        from_label = ""
        to_label = ""
        target_label = ""
        force_persistent = False

        if perm_type in ("member_perm", "direct_contact"):
            raw_mname = str(act.get("targetMember") or act.get("target_member") or default_member_name or "").lstrip("@").strip()
            if raw_mname:
                target_m = next((m for m in members if m["name"] == raw_mname or m["id"] == raw_mname), None)
            if not target_m and not raw_mname:
                target_m = next((m for m in members if m.get("is_owner")), None) or (members[0] if members else None)
            if not target_m:
                return None, f"协作组「{grp['name']}」中未找到成员「{raw_mname or '群主'}」。"
            target_label = target_m["name"]

            if perm_type == "member_perm":
                if req_val not in ("read", "write", "exec"):
                    return None, "member_perm 仅支持 read / write / exec。"
                sw = self.db.get_software(target_m.get("sw_id", ""))
                conn_kind = classify_software_connection_kind(sw)
                if conn_kind == "api_only" and req_val in ("write", "exec"):
                    return None, f"成员「{target_m['name']}」绑定的是纯推理接口（不支持本机文件与命令操作），无法调高为「{perm_cn[req_val]}」。"
                from_val = str(target_m.get("perm") or "read")
                if from_val == req_val:
                    return None, f"成员「{target_m['name']}」当前已是「{perm_cn.get(req_val, req_val)}」权限，无需重复调整。"
                from_label = perm_cn.get(from_val, from_val)
                to_label = perm_cn.get(req_val, req_val)
                perm_order = {"read": 0, "write": 1, "exec": 2}
                if perm_order.get(req_val, 0) < perm_order.get(from_val, 0):
                    force_persistent = True
            else:
                if req_val not in ("none", "desktop", "all"):
                    return None, "direct_contact 仅支持 none / desktop / all。"
                if target_m.get("is_owner"):
                    ov = str(grp.get("owner_direct_contact_override") or "inherit")
                    from_val = "all" if ov == "allow" else ("none" if ov == "butler" else str(target_m.get("direct_user_contact_scope") or "none"))
                else:
                    from_val = str(target_m.get("direct_user_contact_scope") or "none")
                if (not target_m.get("is_owner")) and from_val == req_val:
                    return None, f"成员「{target_m['name']}」当前已是「{dc_cn.get(req_val, req_val)}」，无需重复调整。"
                from_label = dc_cn.get(from_val, from_val)
                to_label = dc_cn.get(req_val, req_val)
                if req_val == "none":
                    force_persistent = True
        elif perm_type == "external_tool":
            if req_val not in ("authorize", "revoke"):
                return None, "external_tool 仅支持 authorize 或 revoke。"
            if connector_id == "wechat_openclaw":
                target_label = "微信通道"
                is_auth_now = bool(self.external_tools and self.external_tools.is_scope_authorized(grp["id"]))
            else:
                wt_obj = self.external_tools.web_tools.get_web_tool(connector_id) if self.external_tools else None
                target_label = str((wt_obj or {}).get("name_zh") or connector_id)
                is_auth_now = bool(
                    self.external_tools and self.external_tools.web_tools.is_web_tool_authorized(connector_id, grp["id"])
                )
            if req_val == "authorize" and is_auth_now:
                return None, f"协作组「{grp['name']}」已获得「{target_label}」授权，无需重复申请。"
            if req_val == "revoke" and not is_auth_now:
                return None, f"协作组「{grp['name']}」当前未开启「{target_label}」授权，无需收回。"
            from_val = "authorize" if is_auth_now else "revoke"
            from_label = f"已授权使用{target_label}" if is_auth_now else f"未授权使用{target_label}"
            to_label = f"授权使用{target_label}" if req_val == "authorize" else f"收回{target_label}授权"
            if req_val == "revoke":
                force_persistent = True
        else:
            return None, "不支持的权限类型（仅支持 member_perm、direct_contact 或 external_tool）。"

        default_opt = opt_persist if (force_persistent or req_dur == "persistent") else opt_once
        dur_options = [opt_persist] if force_persistent else [opt_once, opt_persist]
        title_str = str(act.get("title") or "").strip() or f"申请调整权限：{grp['name']} · {target_label}"
        summary_str = f"当前「{from_label}」 → 申请调整为「{to_label}」｜原因：{reason}"
        return {
            "card_kind": "action_confirm_card",
            "status": "pending",
            "title": title_str,
            "target_app": "UniTable 权限管控",
            "recipient": f"{grp['name']} · {target_label}",
            "action_summary": summary_str,
            "risk_level": "destructive",
            "body_text": resume_instruction,
            "editable_fields": [
                {
                    "key": "duration_mode",
                    "label": "生效方式",
                    "kind": "select",
                    "value": default_opt,
                    "options": dur_options,
                }
            ],
            "allow_draft_save": False,
            "confirm_label": "确认调整权限",
            "proposer": proposer,
            "permission_change_meta": {
                "request_id": f"permreq-{uuid.uuid4().hex[:8]}",
                "group_id": grp["id"],
                "group_name": grp["name"],
                "permission_type": perm_type,
                "member_id": target_m["id"] if target_m else "",
                "member_name": target_m["name"] if target_m else "",
                "connector_id": connector_id,
                "from_value": from_val,
                "to_value": req_val,
                "from_label": from_label,
                "to_label": to_label,
                "default_duration_mode": "persistent" if (force_persistent or req_dur == "persistent") else "once",
                "reason": reason,
                "resume_instruction": resume_instruction,
                "source_channel": source_channel,
                "proposer": proposer,
            },
        }, ""

    async def _execute_confirmed_permission_change(
        self,
        meta: dict[str, Any],
        *,
        values: dict[str, Any] | None = None,
        edited_body: str = "",
        actor: str = "user_confirmed",
    ) -> dict[str, Any]:
        """Execute a permission change ONLY after explicit user confirmation on a pending `action_confirm_card`."""
        gid = str(meta.get("group_id") or "").strip()
        grp = self.db.get_group(gid)
        if not grp:
            return {"ok": False, "error": "目标协作组不存在或已被删除。"}
        if grp.get("archived"):
            return {"ok": False, "error": f"协作组「{grp['name']}」已归档，当前为只读状态。"}

        perm_type = str(meta.get("permission_type") or "").strip().lower()
        to_val = str(meta.get("to_value") or "").strip().lower()
        from_val = str(meta.get("from_value") or "").strip().lower()
        to_label = str(meta.get("to_label") or to_val)
        from_label = str(meta.get("from_label") or from_val)
        reason = str(meta.get("reason") or "").strip()
        mid = str(meta.get("member_id") or "").strip()
        m_name = str(meta.get("member_name") or "").strip()
        connector_id = str(meta.get("connector_id") or "wechat_openclaw").strip() or "wechat_openclaw"

        raw_dur = ""
        if isinstance(values, dict):
            raw_dur = str(values.get("duration_mode") or "").strip()
        if not raw_dur:
            raw_dur = "persistent" if meta.get("default_duration_mode") == "persistent" else "once"
        dur_low = raw_dur.lower()
        duration_mode = "persistent" if any(k in dur_low for k in ("持久", "永久", "长期", "persistent", "permanent")) else "once"

        target_m = self.db.get_member(mid) if mid else None
        if perm_type in ("member_perm", "direct_contact") and not target_m:
            return {"ok": False, "error": f"未找到目标成员「{m_name or mid}」。"}

        dur_cn = "后续持久生效" if duration_mode == "persistent" else "本次临时允许（任务完成后自动收回）"
        notice_text = ""

        if perm_type == "member_perm" and target_m:
            perm_order = {"read": 0, "write": 1, "exec": 2}
            if perm_order.get(to_val, 0) < perm_order.get(str(target_m.get("perm") or "read"), 0):
                duration_mode = "persistent"
                dur_cn = "后续持久生效"
            if duration_mode == "persistent":
                if perm_order.get(to_val, 0) < perm_order.get(str(target_m.get("perm") or "read"), 0) and target_m.get("state") in ("running", "waiting_write"):
                    await self.interrupt_member(gid, target_m["id"])
                upd_m = self.db.update_member(target_m["id"], {"perm": to_val}) or target_m
                if upd_m.get("workspace_mode") == "isolated" and to_val in ("write", "exec"):
                    self.workspace.ensure_member_workspace(grp, upd_m)
                self._pending_temp_perm_grants.pop(target_m["id"], None)
            else:
                self._pending_temp_perm_grants[target_m["id"]] = {
                    "group_id": gid,
                    "member_id": target_m["id"],
                    "member_name": target_m["name"],
                    "from_value": from_val or str(target_m.get("perm") or "read"),
                    "from_label": from_label,
                    "to_value": to_val,
                    "to_label": to_label,
                    "reason": reason,
                }
            notice_text = f"【已按用户确认调整权限】成员「{target_m['name']}」的权限已调整为「{to_label}」（{dur_cn}）。"
        elif perm_type == "direct_contact" and target_m:
            if to_val == "none":
                duration_mode = "persistent"
                dur_cn = "后续持久生效"
            if duration_mode == "persistent":
                if target_m.get("is_owner"):
                    ov_val = "allow" if to_val in ("desktop", "all") else "butler"
                    self.db.update_group(gid, {"owner_direct_contact_override": ov_val})
                self.db.update_member(target_m["id"], {"direct_user_contact_scope": to_val})
                if self.user_comm:
                    self.user_comm.revoke_temp_direct_contact(target_m["id"])
                    self.user_comm._emit_updated()
                self._pending_temp_direct_contact_grants.pop(target_m["id"], None)
            else:
                if self.user_comm:
                    self.user_comm.grant_temp_direct_contact(target_m["id"], to_val)
                self._pending_temp_direct_contact_grants[target_m["id"]] = {
                    "group_id": gid,
                    "member_id": target_m["id"],
                    "member_name": target_m["name"],
                    "from_value": from_val,
                    "from_label": from_label,
                    "to_value": to_val,
                    "to_label": to_label,
                }
            notice_text = f"【已按用户确认调整权限】成员「{target_m['name']}」的直联权限已调整为「{to_label}」（{dur_cn}）。"
        elif perm_type == "external_tool":
            if not self.external_tools:
                return {"ok": False, "error": "外部软件工具模块未启用。"}
            if to_val == "revoke":
                duration_mode = "persistent"
                dur_cn = "后续持久生效"
            if duration_mode == "persistent":
                if connector_id == "wechat_openclaw":
                    res_ext = self.external_tools.set_group_wechat_authorization(gid, authorized=(to_val == "authorize"))
                else:
                    res_ext = self.external_tools.web_tools.set_group_web_tool_authorization(
                        connector_id, gid, authorized=(to_val == "authorize")
                    )
                if not res_ext.get("ok"):
                    return {"ok": False, "error": res_ext.get("error") or "外部工具授权修改失败"}
                self._pending_temp_ext_grants.pop(gid, None)
            else:
                if connector_id == "wechat_openclaw":
                    self.external_tools.grant_temp_scope_authorization(gid, reason=reason)
                else:
                    self.external_tools.web_tools.grant_temp_web_tool_authorization(connector_id, gid, reason=reason)
                self._pending_temp_ext_grants[gid] = {
                    "group_id": gid,
                    "group_name": grp["name"],
                    "connector_id": connector_id,
                    "reason": reason,
                }
            notice_text = f"【已按用户确认调整权限】本协作组已调整外部工具权限：「{to_label}」（{dur_cn}）。"
        else:
            return {"ok": False, "error": "未知的权限调整类型。"}

        n_msg = self.db.add_message(
            {
                "group_id": gid,
                "sender_id": "system",
                "sender_name": "权限调整通知",
                "kind": "notice",
                "text": notice_text,
                "card": {
                    "card_kind": "notice",
                    "level": "important",
                    "summary": notice_text,
                    "detail": f"原因：{reason}" if reason else "",
                },
            }
        )
        self._append_and_emit_message(grp, n_msg)
        self.recompute_group_status(gid)

        resume_txt = str(edited_body if edited_body else (meta.get("resume_instruction") or "")).strip()
        resumed = False
        if resume_txt:
            members = grp.get("members") or self.db.list_members(group_id=gid)
            dispatch_m = target_m or next((m for m in members if m.get("is_owner")), None) or (members[0] if members else None)
            if dispatch_m:
                if actor == "butler_confirmed" and dispatch_m.get("is_owner") and self.butler_hub:
                    await self.butler_hub.send_message_to_group_owner(
                        group_id_or_name=gid,
                        text=f"用户已确认调整权限（{to_label}，{dur_cn}），请继续完成以下任务：\n{resume_txt}",
                        intent="relay",
                        source_channel=str(meta.get("source_channel") or "butler"),
                    )
                    resumed = True
                else:
                    await self.send_user_message(
                        group_id=gid,
                        text=f"@{dispatch_m['name']} 权限已按确认调整为「{to_label}」（{dur_cn}），请继续执行：{resume_txt}",
                        explicit_targets=[dispatch_m["name"]],
                    )
                    resumed = True

        summary_tail = "，已自动继续刚才的任务" if resumed else ""
        return {
            "ok": True,
            "group_id": gid,
            "duration_mode": duration_mode,
            "resumed": resumed,
            "summary": f"已调整「{grp['name']}」权限为「{to_label}」（{dur_cn}）{summary_tail}",
        }

    async def _handle_permission_denial_escalation(
        self,
        *,
        group: dict[str, Any],
        member: dict[str, Any],
        denials: list[dict[str, Any]],
        user_msg_ids: list[str],
        direct_texts: list[str],
    ) -> dict[str, Any] | None:
        """Turn a runtime permission denial into a mandatory user-confirmed permission card (Butler + WeChat or Group)."""
        if not denials:
            return None
        req_perm = "exec" if any(d.get("required_perm") == "exec" for d in denials) else "write"
        first_detail = str(denials[0].get("detail") or denials[0].get("reason") or "受限本机操作").strip()
        perm_cn = {"read": "只能看", "write": "能改文件", "exec": "能执行命令"}.get(req_perm, req_perm)
        reason = f"执行任务时因缺少「{perm_cn}」权限被平台拦截（受阻操作：{first_detail[:90]}）"

        # Determine whether this turn originated from Global Butler / WeChat relay
        from_butler_relay = False
        source_channel = "desktop"
        orig_text = ""
        for uid in reversed(user_msg_ids or []):
            um = self.db.get_message(uid)
            if um:
                em = um.get("exec_meta") or {}
                if em.get("butler_relay"):
                    from_butler_relay = True
                    source_channel = str(em.get("source_channel") or "butler")
                if not orig_text and (um.get("text") or "").strip():
                    orig_text = str(um.get("text") or "").strip()
        if not orig_text and direct_texts:
            orig_text = "\n".join(str(x).strip() for x in direct_texts if str(x).strip())[:500]

        card, err = self._build_permission_change_confirm_card(
            {
                "targetGroup": group["id"],
                "targetMember": member["name"],
                "permissionType": "member_perm",
                "requestedValue": req_perm,
                "durationMode": "once",
                "reason": reason,
                "resumeInstruction": orig_text[:600],
            },
            default_group_id=group["id"],
            default_member_name=member["name"],
            proposer="全局管家" if from_butler_relay else member["name"],
            source_channel=source_channel,
        )
        if not card:
            return None

        if from_butler_relay:
            b_text = (
                f"协作组「{group['name']}」的「{member['name']}」在执行刚才的任务时，因缺少「{perm_cn}」权限被系统拦截（{first_detail[:80]}）。\n"
                f"需要你明确确认后再放行：默认「本次临时允许（任务完成后自动收回）」，也可以在卡片里切换为「后续持久生效」。确认后会自动续跑刚才的任务。"
            )
            bmsg = self.db.add_butler_message(
                {
                    "sender": "butler",
                    "text": b_text,
                    "card": card,
                }
            )
            self.emit("butler_message_added", {"message": bmsg})
            try:
                self.db.add_butler_event_run(
                    {
                        "event_type": "permission_blocked_escalation",
                        "group_id": group["id"],
                        "input_snapshot": {"member_id": member["id"], "required_perm": req_perm, "detail": first_detail[:180]},
                        "decision": {"decision": "notify_now", "butler_msg_id": bmsg["id"]},
                        "status": "done",
                        "finished_at": now_iso(),
                    }
                )
            except Exception:
                pass
            if self.user_comm:
                await self.user_comm.dispatch_notification(
                    caller_role="butler",
                    caller_id="butler",
                    caller_name="全局管家",
                    group_id=group["id"],
                    group_name=group["name"],
                    tier="L1",
                    l1_subtype="high_risk_approval",
                    title=card["title"],
                    body=(
                        f"「{group['name']}」的 {member['name']} 执行任务时因缺少「{perm_cn}」权限被拦截。"
                        f"回复「确认」可本次临时允许（任务后自动收回），回复「永久」可后续持久生效，回复「取消」则保持原权限。"
                    ),
                    action_type="confirm",
                    ref_kind="butler_message",
                    ref_id=bmsg["id"],
                )
            return bmsg

        g_msg = self.db.add_message(
            {
                "group_id": group["id"],
                "sender_id": "system",
                "sender_name": "权限调整申请",
                "kind": "text",
                "needs_me": True,
                "text": f"「{member['name']}」刚才因缺少「{perm_cn}」权限被平台拦截。如需继续，请在下方选择「本次临时允许」或「后续持久生效」并确认：",
                "card": card,
            }
        )
        self._append_and_emit_message(group, g_msg)
        self.recompute_group_status(group["id"])
        if self.user_comm:
            await self.user_comm.dispatch_notification(
                caller_role="system",
                caller_id="system",
                caller_name="权限调整申请",
                group_id=group["id"],
                group_name=group["name"],
                tier="L2",
                title=card["title"],
                body=(
                    f"「{group['name']}」的 {member['name']} 缺少「{perm_cn}」权限被拦截。"
                    f"回复「确认」可本次临时允许（任务后自动收回），回复「永久」可后续持久生效，回复「取消」则不调整。"
                ),
                action_type="confirm",
                ref_kind="group_message",
                ref_id=g_msg["id"],
            )
        return g_msg

    # -------------------- Group Creation & Auto-Test Onboarding (S03 Ch 2, U-11, U-12) --------------------
    async def create_group_with_onboarding(
        self,
        *,
        name: str,
        goal: str,
        folder_path: str = "",
        dispatch_mode: str = "plan",
        members_spec: list[dict[str, Any]],
        created_from: str = "direct",
        default_reply_to: str = "owner",
        summary_freq: str = "per_step",
        fallback_model: str = "",
        group_prompt: str = "",
    ) -> dict[str, Any]:
        grp = self.db.create_group(
            {
                "name": name,
                "goal": goal,
                "folder_path": folder_path,
                "dispatch_mode": dispatch_mode,
                "created_from": created_from,
                "default_reply_to": default_reply_to,
                "summary_freq": summary_freq,
                "fallback_model": fallback_model,
                "group_prompt": group_prompt,
            }
        )
        gid = grp["id"]
        self.workspace.ensure_public_log(grp["folder_path"], grp["name"], grp["goal"])

        softwares = {s["id"]: s for s in self.db.list_softwares()}
        if not members_spec:
            members_spec = self._default_recommended_members(list(softwares.values()))

        # Ensure exactly one owner
        has_owner = any(bool(ms.get("isOwner") or ms.get("is_owner")) for ms in members_spec)
        for i, ms in enumerate(members_spec):
            sw_id = ms.get("swId") or ms.get("sw_id") or "antigravity"
            sw = softwares.get(sw_id)
            default_m = sw["default_model"] if sw else ""
            is_owner = bool(ms.get("isOwner") or ms.get("is_owner")) or (not has_owner and i == 0)
            if is_owner:
                has_owner = True
            role_kind = "owner" if is_owner else (ms.get("roleKind") or ms.get("role_kind") or "worker")
            ws_mode = ms.get("workspaceMode") or ms.get("workspace_mode") or "shared"
            res_model, res_effort = resolve_member_model_and_effort(
                sw,
                str(ms.get("model") or default_m),
                str(ms.get("effort") or ""),
            )
            raw_chks = ms.get("checklists") or ms.get("checklistIds") or []
            chk_ids = [str(x).strip() for x in raw_chks if str(x).strip()] if isinstance(raw_chks, list) else []
            raw_rt = str(ms.get("roleTitle") or ms.get("role_title") or "").strip()
            raw_rp = str(ms.get("rolePrompt") or ms.get("role_prompt") or "").strip()
            clean_rt = (
                clean_short_duty(raw_rt, is_owner=is_owner, role_kind=role_kind, role_prompt=raw_rp)
                if (is_owner and raw_rt in ("", "群主")) or (not raw_rt)
                else raw_rt
            )
            m_created = self.db.add_member(
                {
                    "group_id": gid,
                    "sw_id": sw_id,
                    "name": ms.get("name") or ms.get("memberName") or "",
                    "role_title": clean_rt,
                    "is_owner": is_owner,
                    "role_kind": role_kind,
                    "workspace_mode": ws_mode,
                    "model": res_model,
                    "effort": res_effort,
                    "perm": ms.get("perm") or ("exec" if is_owner else "read"),
                    "msg_scope": ms.get("msg_scope") or "related",
                    "role_prompt": raw_rp,
                    "checklists": chk_ids,
                    "state": "idle",
                    "action_text": "等待试连",
                }
            )
            if ws_mode == "isolated" and m_created["perm"] in ("write", "exec"):
                self.workspace.ensure_member_workspace(grp, m_created)

        full_grp = self.db.get_group(gid)
        assert full_grp is not None
        self.emit("group_created", {"group": self._enrich_group_for_client(full_grp)})
        asyncio.create_task(self._run_group_onboarding(gid))
        return full_grp

    async def _run_group_onboarding(self, group_id: str) -> None:
        self._onboarding_groups.add(group_id)
        try:
            await self._run_group_onboarding_inner(group_id)
        finally:
            self._onboarding_groups.discard(group_id)
            grp = self.db.get_group(group_id)
            owner = next((m for m in (grp.get("members") or []) if m.get("is_owner")), None) if grp else None
            if owner and owner.get("queue"):
                asyncio.create_task(self._drain_member_queue(group_id, owner["id"]))

    async def _run_group_onboarding_inner(self, group_id: str) -> None:
        grp = self.db.get_group(group_id)
        if not grp:
            return
        members = grp.get("members") or []
        softwares = {s["id"]: s for s in self.db.list_softwares()}
        total = len(members)

        # Step 2 of S03 Ch 2.1: Automatic connection verification per member
        failed_notes: list[str] = []
        for idx, m in enumerate(members, 1):
            self.db.update_group(group_id, {"status_text": f"正在自动连接成员 {idx}/{total}（{m['name']}）…"})
            self.emit("group_updated", {"group": self._enrich_group_for_client(self.db.get_group(group_id) or grp)})
            sw = softwares.get(m["sw_id"])
            if not sw or sw["status"] != "connected":
                reason = sw["status_detail"] if sw else "未找到该软件"
                self.db.update_member(m["id"], {"state": "disconnected", "action_text": "未连接"})
                failed_notes.append(f"{m['name']}（{m['sw_id']}）暂未连上：{reason}")
            else:
                self.db.update_member(m["id"], {"state": "idle", "action_text": "已就绪"})
                self.db.log_privacy_access(grp["folder_path"], sw["id"], sw["name"], "read")
            await asyncio.sleep(0.05)

        if failed_notes:
            warn_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": "system",
                    "sender_name": "平台提示",
                    "kind": "notice",
                    "text": "部分成员试连未通过：" + "；".join(failed_notes),
                    "card": {
                        "card_kind": "notice",
                        "level": "warn",
                        "summary": "⚠️ 部分成员暂未连接，不影响其余成员先开工",
                        "detail": "\n".join(failed_notes) + "\n可在左下角「AI 软件管理」完成登录，或在下方开场确认卡里更换模型/移出该成员。",
                    },
                }
            )
            self._append_and_emit_message(grp, warn_msg)

        # Step 3 & 4: Group Owner opening introduction + structured `opening_card`
        grp = self.db.get_group(group_id) or grp
        owner = next((m for m in grp["members"] if m.get("is_owner")), grp["members"][0] if grp["members"] else None)
        if not owner:
            return
        sw_owner = softwares.get(owner["sw_id"])
        prefs = self.db.get_current_preferences()

        clean_intro = ""
        opening_thought = ""
        done_opening_meta: dict[str, Any] = {"active": False}
        parsed_opening: dict[str, Any] | None = None
        all_sw_list = list(softwares.values())
        role_tpls = self.db.list_templates("role")

        intro_msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": owner["id"],
                "sender_name": owner["name"],
                "sender_role": owner.get("role_title") or "统筹规划、分工与验收",
                "sw_id": owner["sw_id"],
                "model_label": owner["model"],
                "kind": "chat",
                "text": "成员试连已完成，群主正在结合本组主目标起草开场分步规划…",
                "exec_meta": {"active": False, "model_effort": owner.get("effort") or ""},
                "needs_me": False,
            }
        )
        self.emit("message_added", {"group_id": group_id, "message": intro_msg})

        if sw_owner and sw_owner["status"] == "connected":
            self.db.update_member(owner["id"], {"state": "running", "action_text": "起草开场规划"})
            self.db.update_group(group_id, {"status_text": f"成员已就绪，群主 {owner['name']} 正在起草开场分步规划…"})
            self.emit("group_updated", {"group": self._enrich_group_for_client(self.db.get_group(group_id) or grp)})
            owner_ma = self.resolve_member_model_adaptation(
                sw=sw_owner,
                model_id=owner.get("model") or sw_owner.get("default_model", ""),
                effort=owner.get("effort") or "",
                workspace_root=grp.get("folder_path") or "",
                member_enabled=bool(owner.get("model_adaptation_enabled", True)),
            )
            opening_prompt = build_owner_opening_prompt(
                grp, prefs, connected_softwares=all_sw_list, model_adaptation=owner_ma
            )
            try:
                # Clear placeholder text right before streaming real deltas
                self.db.update_message(intro_msg["id"], {"text": ""})
                res = await self._execute_member_llm_call(
                    group=grp,
                    member=owner,
                    sw=sw_owner,
                    prompt_text=opening_prompt,
                    turn_type="opening",
                    msg_no_ref=intro_msg["msg_no"],
                    stream_msg_id=intro_msg["id"],
                )
                raw_text = res.get("text", "")
                opening_thought = str(res.get("thought") or "")
                done_opening_meta = dict(res.get("exec_meta") or {})
                done_opening_meta["active"] = False
                clean_intro, acts = extract_unitable_actions(raw_text)
                parsed_opening = next((a for a in acts if a.get("type") == "opening_card"), None)
                fresh_owner = self.db.get_member(owner["id"]) or owner
                seed_pkg = build_delivery_package(
                    group=self.db.get_group(group_id) or grp,
                    member=fresh_owner,
                    all_messages=self.db.list_messages(group_id),
                    direct_user_texts=[],
                    pref_summary=build_compact_user_profile_baseline(prefs),
                    include_entry_rules=True,
                    connected_softwares=all_sw_list,
                    role_templates=role_tpls,
                    member_software=sw_owner,
                    model_adaptation=owner_ma,
                )
                seed_ctx = dict(seed_pkg["new_synced_context"])
                # `opening_prompt` does not include the available skills catalog; do not falsely mark it synced yet
                seed_slots = dict(seed_ctx.get("slots") or {})
                seed_slots.pop("member_checklists", None)
                seed_ctx["slots"] = seed_slots
                seed_ctx["synced_skill_names"] = []
                seed_ctx["synced_prio_ids"] = []
                seed_ctx["_ext_sid"] = fresh_owner.get("ext_session_id", "")
                self.db.update_member(owner["id"], {"state": "idle", "action_text": "空闲", "synced_context": seed_ctx, "last_seen_msg_no": intro_msg["msg_no"]})
            except Exception as exc:
                self.db.log_diagnostic("群主开场规划调用异常", str(exc), level="warn", sw_id=owner["sw_id"], group_id=group_id, member_id=owner["id"])
                cur_im = self.db.get_message(intro_msg["id"]) or {}
                done_opening_meta = dict(cur_im.get("exec_meta") or {})
                done_opening_meta["active"] = False
                self.db.update_member(owner["id"], {"state": "idle", "action_text": "空闲"})

        # Build structured editable opening card (with solid fallback & Owner-conceived role nicknames `D-51`)
        mp_list = [x for x in ((parsed_opening or {}).get("memberPrompts") or []) if isinstance(x, dict)]
        mp_map = {
            str(x.get("memberName") or "").lstrip("@").strip(): x
            for x in mp_list
            if str(x.get("memberName") or "").strip()
        }
        old_to_new_name: dict[str, str] = {}
        used_open_names: set[str] = set()
        member_rows = []
        for idx_m, m in enumerate(grp["members"]):
            draft = mp_map.get(m["name"]) or (mp_list[idx_m] if idx_m < len(mp_list) and not mp_map else {})
            role_prompt = m.get("role_prompt") or draft.get("rolePrompt") or (
                "负责统筹任务规划、派发简报与验收把关。" if m.get("is_owner") else "负责按分工高质量完成本组任务并独立核查。"
            )
            raw_cur_rt = str(m.get("role_title") or "").strip()
            raw_draft_rt = str(draft.get("roleTitle") or "").strip()
            if raw_draft_rt and raw_draft_rt not in ("群主", "成员", "新成员"):
                role_title = clean_short_duty(
                    raw_draft_rt,
                    is_owner=bool(m.get("is_owner")),
                    role_kind=m.get("role_kind", "worker"),
                    role_prompt=role_prompt,
                ) or raw_draft_rt
            else:
                role_title = clean_short_duty(
                    raw_cur_rt,
                    is_owner=bool(m.get("is_owner")),
                    role_kind=m.get("role_kind", "worker"),
                    role_prompt=role_prompt,
                ) or raw_cur_rt

            cur_name = str(m["name"] or "")
            if m.get("is_owner"):
                proposed_name = cur_name or "群主"
            else:
                draft_new = sanitize_member_nickname(str(draft.get("newName") or draft.get("displayName") or ""))
                if draft_new and draft_new != "群主":
                    proposed_name = draft_new
                elif re.match(r"^[a-z]{2,8}-\d+$", cur_name, re.I) or cur_name in ("成员", "协作员", "主力执行", "开发实现"):
                    proposed_name = derive_role_nickname(
                        role_title or raw_draft_rt,
                        is_owner=False,
                        role_kind=m.get("role_kind", "worker"),
                        role_prompt=role_prompt,
                    )
                else:
                    proposed_name = cur_name
            if proposed_name in used_open_names:
                seq = 2
                while f"{proposed_name}-{seq}" in used_open_names:
                    seq += 1
                proposed_name = f"{proposed_name}-{seq}"
            used_open_names.add(proposed_name)
            old_to_new_name[cur_name] = proposed_name

            member_rows.append(
                {
                    "member_id": m["id"],
                    "name": proposed_name,
                    "original_name": cur_name,
                    "sw_id": m["sw_id"],
                    "is_owner": m["is_owner"],
                    "role_kind": m.get("role_kind", "owner" if m.get("is_owner") else "worker"),
                    "model": m["model"],
                    "effort": m["effort"],
                    "perm": m["perm"],
                    "role_title": role_title,
                    "role_prompt": role_prompt,
                    "remove": False,
                }
            )

        workers_rows = [r for r in member_rows if not r.get("is_owner")]
        first_worker = workers_rows[0]["name"] if workers_rows else member_rows[0]["name"]
        second_worker = workers_rows[1]["name"] if len(workers_rows) > 1 else first_worker

        raw_plan = (parsed_opening or {}).get("plan") or [
            {"title": f"梳理并落实「{grp['goal'][:24] or grp['name']}」核心实现", "ownerName": first_worker, "criteria": "完成产出并给出清晰说明"},
            {"title": "交叉检查结果与边界情况并汇总定稿", "ownerName": second_worker, "criteria": "确认无遗漏问题并达成验收条件"},
        ]
        structured_plan = []
        for i, s in enumerate(raw_plan):
            raw_o = str(s.get("ownerName") or s.get("owner") or "").lstrip("@").strip()
            mapped_o = old_to_new_name.get(raw_o) or (raw_o if raw_o in used_open_names else first_worker)
            structured_plan.append(
                {
                    "id": f"step-{i + 1}",
                    "title": s.get("title", f"步骤 {i + 1}"),
                    "owner": mapped_o,
                    "criteria": s.get("criteria", "符合本组主目标要求"),
                    "status": "todo",
                    "evidence": "",
                }
            )

        done_opening_meta["model_effort"] = owner.get("effort") or ""

        if not clean_intro:
            clean_intro = (
                f"大家好，我是本组群主 **{owner['name']}**。我已经结合本组主目标「{grp['goal'] or grp['name']}」"
                f"拟好了初步分步规划与各成员职责分工，请你在下方卡片确认（可直接修改任意步骤、切换模型或调整提示词）："
            )

        is_full_auto = grp.get("dispatch_mode") == "full"
        card_data = {
            "card_kind": "opening_card",
            "status": "auto_confirmed" if is_full_auto else "pending",
            "created_from": grp.get("created_from", "direct"),
            "goal": grp.get("goal", ""),
            "plan": structured_plan,
            "members": member_rows,
        }
        intro_msg = self.db.update_message(
            intro_msg["id"],
            {
                "text": clean_intro,
                "thought_text": opening_thought,
                "exec_meta": done_opening_meta,
                "card": card_data,
                "needs_me": not is_full_auto,
            },
        ) or intro_msg
        self.workspace.append_public_log(
            grp["folder_path"], grp["name"], intro_msg["msg_no"], intro_msg["sender_name"], intro_msg["sender_role"], intro_msg["time_str"], intro_msg["text"]
        )
        self.emit("message_updated", {"group_id": group_id, "message": intro_msg})

        if is_full_auto:
            await self.apply_opening_confirmation(group_id, intro_msg["id"], card_data, auto_triggered=True)
        else:
            self.recompute_group_status(group_id)
            self.notify_system("cards", f"{grp['name']} 等你确认开场规划", clean_intro[:60], group_id)

    async def apply_opening_confirmation(
        self, group_id: str, msg_id: str, payload: dict[str, Any], auto_triggered: bool = False
    ) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        msg = self.db.get_message(msg_id)
        if not grp or not msg:
            return {"ok": False, "error": "未找到开场确认卡"}
        existing_card = msg.get("card") or {}
        if not auto_triggered and existing_card.get("status") in ("confirmed", "auto_confirmed"):
            return {"ok": True, "group": self._enrich_group_for_client(grp)}

        new_goal = (payload.get("goal") if "goal" in payload else grp["goal"]) or grp["goal"]
        raw_plan = payload.get("plan") or (msg.get("card") or {}).get("plan") or []
        clean_plan: list[dict[str, Any]] = []
        for idx, s in enumerate(raw_plan):
            title = (s.get("title") or "").strip()
            if not title:
                continue
            clean_plan.append(
                {
                    "id": s.get("id") or f"step-{idx + 1}",
                    "title": title,
                    "owner": s.get("owner") or "",
                    "criteria": s.get("criteria") or "",
                    "status": "doing" if idx == 0 and grp.get("dispatch_mode") != "manual" else "todo",
                    "evidence": "",
                }
            )

        # Apply member updates / removals from opening card (U-12 & D-51 nickname update)
        rename_map: dict[str, str] = {}
        updated_card_members: list[dict[str, Any]] = []
        for m_row in payload.get("members") or []:
            mid = m_row.get("member_id") or m_row.get("id")
            if not mid:
                continue
            existing_m = self.db.get_member(mid)
            if not existing_m:
                continue
            if m_row.get("remove") and not existing_m.get("is_owner"):
                self.db.delete_member(mid)
            else:
                new_sw_id = m_row.get("sw_id") or m_row.get("swId") or existing_m["sw_id"]
                sw_obj = self.db.get_software(new_sw_id)
                res_m, res_eff = resolve_member_model_and_effort(
                    sw_obj,
                    str(m_row.get("model", existing_m["model"])),
                    str(m_row.get("effort", existing_m["effort"])),
                )
                patch_m: dict[str, Any] = {
                    "sw_id": new_sw_id,
                    "model": res_m,
                    "effort": res_eff,
                    "perm": m_row.get("perm", existing_m["perm"]),
                    "role_title": m_row.get("role_title", existing_m["role_title"]),
                    "role_prompt": m_row.get("role_prompt", existing_m["role_prompt"]),
                }
                req_name = sanitize_member_nickname(str(m_row.get("name") or ""))
                if req_name and req_name != existing_m["name"]:
                    cur_names = {x["name"] for x in (self.db.get_group(group_id) or {}).get("members", []) if x["id"] != mid}
                    final_n = req_name
                    if final_n in cur_names:
                        seq = 2
                        while f"{req_name}-{seq}" in cur_names:
                            seq += 1
                        final_n = f"{req_name}-{seq}"
                    patch_m["name"] = final_n
                    rename_map[existing_m["name"]] = final_n
                    if m_row.get("original_name"):
                        rename_map[str(m_row["original_name"])] = final_n
                if new_sw_id != existing_m["sw_id"]:
                    self.registry.close_runner(f"member:{mid}")
                    patch_m["ext_session_id"] = ""
                    patch_m["synced_context"] = {}
                upd_mem = self.db.update_member(mid, patch_m) or existing_m
                updated_card_members.append({**m_row, "name": upd_mem["name"], "role_title": upd_mem["role_title"]})

        if rename_map:
            for st in clean_plan:
                if st.get("owner") in rename_map:
                    st["owner"] = rename_map[st["owner"]]

        consensus = list(grp.get("consensus") or [])
        if not consensus:
            consensus.append(f"开场规划已确认（共 {len(clean_plan)} 步），各成员按职责与验收标准推进。")

        self.db.update_group(group_id, {"goal": new_goal, "plan": clean_plan, "consensus": consensus})

        card = dict(msg.get("card") or {})
        card["status"] = "auto_confirmed" if auto_triggered else "confirmed"
        card["plan"] = clean_plan
        card["goal"] = new_goal
        if updated_card_members:
            card["members"] = updated_card_members
        fresh_owner_row = next((m for m in (self.db.get_group(group_id) or {}).get("members", []) if m.get("is_owner")), None)
        msg_patch: dict[str, Any] = {"card": card, "needs_me": False}
        if fresh_owner_row and msg.get("sender_id") == fresh_owner_row["id"]:
            msg_patch["sender_name"] = fresh_owner_row["name"]
            if fresh_owner_row.get("role_title"):
                msg_patch["sender_role"] = fresh_owner_row["role_title"]
        updated_msg = self.db.update_message(msg_id, msg_patch)
        self.emit("message_updated", {"group_id": group_id, "message": updated_msg})

        grp = self.db.get_group(group_id) or grp
        if auto_triggered:
            n_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": "system",
                    "sender_name": "群通知",
                    "kind": "notice",
                    "text": "当前为「全自动」档，已自动确认开场安排并开始推进第 1 步（你随时可在右侧栏调整规划）。",
                    "card": {
                        "card_kind": "notice",
                        "level": "important",
                        "summary": "全自动档已直接开工：正在推进第 1 步",
                        "detail": "你随时可以点击右侧「规划与共识」修改步骤，或切换自动调度档位。",
                    },
                }
            )
            self._append_and_emit_message(grp, n_msg)

        self.recompute_group_status(group_id)

        # Kick off Step 1 if dispatch_mode is plan / decide / full!
        if grp.get("dispatch_mode") != "manual" and clean_plan:
            step0 = clean_plan[0]
            target_m = next((m for m in grp["members"] if m["name"] == step0["owner"]), None)
            owner_m = next((m for m in grp["members"] if m.get("is_owner")), None)
            if target_m and owner_m and not target_m.get("is_owner"):
                brief = {
                    "assignee": target_m["name"],
                    "task": step0["title"],
                    "criteria": step0["criteria"] or "按主目标完成并说明验证结果",
                    "notes": f"当前权限为「{'只能看' if target_m['perm']=='read' else ('能改文件' if target_m['perm']=='write' else '能执行命令')}」，请严格在职责范围内处理。",
                    "quotes": [
                        {
                            "msgNo": updated_msg["msg_no"] if updated_msg else 1,
                            "speaker": owner_m["name"],
                            "text": (updated_msg["text"][:48] if updated_msg and updated_msg.get("text") else new_goal[:48]),
                        }
                    ],
                    "materials": [],
                }
                await self._dispatch_owner_brief_to_member(grp, owner_m, target_m, 0, brief)
            elif owner_m:
                asyncio.create_task(self._trigger_owner_followup(group_id, "用户已确认开场规划，请开始执行第 1 步。"))

        return {"ok": True, "group": self._enrich_group_for_client(self.db.get_group(group_id) or grp)}

    # -------------------- Mid-Group Member Add & Remove (U-13) --------------------
    async def add_member_mid_group(self, group_id: str, spec: dict[str, Any]) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        sw = self.db.get_software(spec["sw_id"])
        is_conn = bool(sw and sw["status"] == "connected")
        new_m = self.db.add_member(
            {
                "group_id": group_id,
                "sw_id": spec["sw_id"],
                "name": spec.get("name") or "",
                "role_title": spec.get("role_title") or "",
                "is_owner": False,
                "role_kind": spec.get("role_kind") or "worker",
                "workspace_mode": spec.get("workspace_mode") or "shared",
                "model": spec.get("model") or (sw["default_model"] if sw else ""),
                "effort": spec.get("effort") or "medium",
                "perm": spec.get("perm") or "read",
                "msg_scope": spec.get("msg_scope") or "related",
                "role_prompt": spec.get("role_prompt") or f"配合本组主目标「{grp['goal'][:30]}」完成专业分工。",
                "state": "idle" if is_conn else "disconnected",
                "action_text": "空闲" if is_conn else "未连接",
            }
        )
        if new_m.get("workspace_mode") == "isolated" and new_m.get("perm") in ("write", "exec"):
            self.workspace.ensure_member_workspace(grp, new_m)
        grp = self.db.get_group(group_id) or grp
        owner = next((m for m in grp["members"] if m.get("is_owner")), None)
        is_full = grp.get("dispatch_mode") == "full"

        card = {
            "card_kind": "add_member_card",
            "status": "auto_confirmed" if is_full else "pending",
            "member_id": new_m["id"],
            "member_name": new_m["name"],
            "sw_id": new_m["sw_id"],
            "model": new_m["model"],
            "effort": new_m["effort"],
            "perm": new_m["perm"],
            "role_title": new_m["role_title"] or "新成员",
            "role_prompt": new_m["role_prompt"],
        }
        msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": owner["id"] if owner else "system",
                "sender_name": owner["name"] if owner else "群通知",
                "sender_role": "群主" if owner else "",
                "sw_id": owner["sw_id"] if owner else "",
                "model_label": owner["model"] if owner else "",
                "kind": "chat",
                "text": f"新成员 **{new_m['name']}**（{new_m['model']}）试连{'已通过' if is_conn else '待登录'}。"
                + ("全自动档已直接纳入本组分工。" if is_full else "请确认或微调它的 System Prompt 后正式入群："),
                "card": card,
                "needs_me": not is_full,
            }
        )
        self._append_and_emit_message(grp, msg)
        self.recompute_group_status(group_id)
        return {"ok": True, "member": new_m, "group": self._enrich_group_for_client(self.db.get_group(group_id) or grp)}

    def confirm_add_member_card(self, group_id: str, msg_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        msg = self.db.get_message(msg_id)
        if not msg or not msg.get("card"):
            return {"ok": False, "error": "未找到成员确认卡"}
        card = dict(msg["card"])
        mid = card.get("member_id", "")
        if payload.get("action") == "cancel":
            if mid:
                self.db.delete_member(mid)
            card["status"] = "cancelled"
        else:
            if mid:
                am_patch: dict[str, Any] = {
                    "role_title": payload.get("role_title", card.get("role_title", "")),
                    "role_prompt": payload.get("role_prompt", card.get("role_prompt", "")),
                    "perm": payload.get("perm", card.get("perm", "read")),
                }
                req_nm = sanitize_member_nickname(str(payload.get("name") or payload.get("member_name") or ""))
                if req_nm:
                    existing_m = self.db.get_member(mid)
                    if existing_m and req_nm != existing_m["name"]:
                        cur_names = {x["name"] for x in (self.db.get_group(group_id) or {}).get("members", []) if x["id"] != mid}
                        if req_nm not in cur_names:
                            am_patch["name"] = req_nm
                upd_am = self.db.update_member(mid, am_patch)
                if upd_am:
                    card["member_name"] = upd_am["name"]
            card["status"] = "confirmed"
            card["role_title"] = payload.get("role_title", card.get("role_title", ""))
            card["role_prompt"] = payload.get("role_prompt", card.get("role_prompt", ""))
        updated = self.db.update_message(msg_id, {"card": card, "needs_me": False})
        self.emit("message_updated", {"group_id": group_id, "message": updated})
        grp = self.recompute_group_status(group_id)
        return {"ok": True, "group": self._enrich_group_for_client(grp) if grp else None}

    def remove_group_member(self, group_id: str, member_id: str) -> dict[str, Any]:
        m = self.db.get_member(member_id)
        grp = self.db.get_group(group_id)
        if not m or not grp:
            return {"ok": False, "error": "未找到该成员"}
        if m.get("is_owner"):
            return {"ok": False, "error": "群主不能直接移出，如需更换请修改群主的模型或群主预设"}
        self.registry.interrupt_runner(f"member:{member_id}")
        self.registry.close_runner(f"member:{member_id}")
        self.workspace.release_write_lock(grp["folder_path"], member_id)
        self.db.delete_member(member_id)
        n_msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": "system",
                "sender_name": "群通知",
                "kind": "notice",
                "text": f"已将成员 {m['name']} 移出本协作组（历史发言已保留）。",
                "card": {
                    "card_kind": "notice",
                    "level": "info",
                    "summary": f"已将 {m['name']} 移出本组（历史发言记录保留）",
                    "detail": "",
                },
            }
        )
        self._append_and_emit_message(grp, n_msg)
        updated = self.recompute_group_status(group_id)
        return {"ok": True, "group": self._enrich_group_for_client(updated) if updated else None}

    # -------------------- 14 Message Routing Rules, Queue Merge & Single-Member Interrupt --------------------
    def _is_member_busy_now(self, group_id: str, mem_obj: dict[str, Any]) -> bool:
        return mem_obj.get("state") in ("running", "waiting_write", "waiting_approval") or (
            bool(mem_obj.get("is_owner")) and group_id in self._onboarding_groups
        )

    def _is_owner_holding_write_lock(self, grp: dict[str, Any], mem_obj: dict[str, Any]) -> bool:
        if not mem_obj.get("is_owner"):
            return False
        if mem_obj.get("perm") not in ("write", "exec"):
            return False
        if str(mem_obj.get("workspace_mode") or "shared") == "isolated":
            return False
        mid = str(mem_obj.get("id") or "")
        if mid in self._active_disk_write_members:
            return True
        if mid in self._active_msg_by_member:
            # Active pipeline turn that has NOT modified any file on disk yet -> safe to auto-interrupt Owner in real time!
            return False
        folder = str(grp.get("folder_path") or "")
        if not folder:
            return False
        holder = (self.workspace.get_lock_status(folder) or {}).get("holder") or {}
        return str(holder.get("member_id") or "") == mid

    def resolve_user_message_targets(
        self,
        grp: dict[str, Any],
        text: str,
        explicit_targets: list[str] | None = None,
        quote: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Resolve target members (`S03-v1.3` Ch 3 12-scenario matrix):
        1) Explicit `@all` / `@member_name` in `explicit_targets` or `text`
        2) Unmentioned quote/annotation author (`U-07`): route to author ONLY if idle (or is Owner);
           if author is a busy/paused/disconnected non-Owner member, fall back to Group Owner for real-time response without interrupting the busy member.
        3) Group's `default_reply_to` (`owner` | `all` | `<member_id>`): if custom non-Owner member is busy/paused/disconnected, fall back to Group Owner.
        """
        group_id = str(grp.get("id") or "")
        members = [self.db.get_member(m["id"]) or m for m in (grp.get("members") or [])]
        by_name = {m["name"]: m for m in members}
        owner = next((m for m in members if m.get("is_owner")), members[0] if members else None)

        targets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        explicitly_mentioned_ids: set[str] = set()

        def _add_t(mem: dict[str, Any] | None, *, explicit: bool = False) -> None:
            if not mem:
                return
            if explicit:
                explicitly_mentioned_ids.add(mem["id"])
            if mem["id"] not in seen_ids:
                seen_ids.add(mem["id"])
                targets.append(mem)

        if explicit_targets:
            if "@all" in explicit_targets or "all" in explicit_targets:
                for m in members:
                    _add_t(m, explicit=True)
            else:
                for tok in explicit_targets:
                    clean_tok = str(tok or "").lstrip("@").strip()
                    m = by_name.get(clean_tok) or next((x for x in members if x["id"] == clean_tok), None)
                    _add_t(m, explicit=True)

        if "@all" in text:
            for m in members:
                _add_t(m, explicit=True)
        else:
            by_name_lower = {m["name"].lower(): m for m in members}
            text_lower = text.lower()
            for m_tok in re.findall(r"@([A-Za-z0-9_\-\/\+\.\u4e00-\u9fa5]+)", text):
                if m_tok in by_name:
                    _add_t(by_name[m_tok], explicit=True)
                elif m_tok.lower() in by_name_lower:
                    _add_t(by_name_lower[m_tok.lower()], explicit=True)
            for m_name in sorted(by_name.keys(), key=len, reverse=True):
                if f"@{m_name}" in text or f"@{m_name.lower()}" in text_lower:
                    _add_t(by_name[m_name], explicit=True)

        unmentioned = len(explicitly_mentioned_ids) == 0

        if not targets and quote and quote.get("author"):
            q_author = by_name.get(str(quote["author"]).lstrip("@").strip())
            if q_author:
                if q_author.get("is_owner") or (
                    not self._is_member_busy_now(group_id, q_author)
                    and q_author.get("state") not in ("paused", "disconnected")
                ):
                    _add_t(q_author, explicit=False)
                else:
                    _add_t(owner, explicit=False)

        if not targets:
            dr = grp.get("default_reply_to", "owner")
            if dr == "all":
                for m in members:
                    _add_t(m, explicit=False)
            elif dr != "owner":
                pref_m = next((x for x in members if x["id"] == dr or x["name"] == dr), None)
                if pref_m and (
                    pref_m.get("is_owner")
                    or (
                        not self._is_member_busy_now(group_id, pref_m)
                        and pref_m.get("state") not in ("paused", "disconnected")
                    )
                ):
                    _add_t(pref_m, explicit=False)
                else:
                    _add_t(owner, explicit=False)
            else:
                _add_t(owner, explicit=False)

        return {
            "targets": targets,
            "seen_ids": seen_ids,
            "explicitly_mentioned_ids": explicitly_mentioned_ids,
            "unmentioned": unmentioned,
            "owner": owner,
        }

    async def send_user_message(
        self,
        *,
        group_id: str,
        text: str,
        quote: dict[str, Any] | None = None,
        annotations: list[dict[str, Any]] | None = None,
        forwarded_msg_nos: list[int] | None = None,
        explicit_targets: list[str] | None = None,
        interrupt: bool = False,
        queue_mode: bool = False,
        files: list[Any] | None = None,
    ) -> dict[str, Any]:
        ann_list = [a for a in (annotations or []) if isinstance(a, dict)]
        if not quote and ann_list:
            first_chat_ann = next((a for a in ann_list if (a.get("target_kind") or "chat") == "chat" and (a.get("msg_no") or a.get("msgNo"))), None)
            if first_chat_ann:
                quote = {
                    "msgNo": int(first_chat_ann.get("msg_no") or first_chat_ann.get("msgNo") or 0),
                    "author": first_chat_ann.get("author") or "",
                    "snippet": first_chat_ann.get("snippet") or "",
                    "note": first_chat_ann.get("note") or "",
                }
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        if grp.get("archived"):
            return {"ok": False, "error": "已归档协作组为只读状态，请先点顶部「恢复到活动列表」再发消息"}

        members = grp.get("members") or []
        by_name = {m["name"]: m for m in members}
        if ann_list:
            seen_ann_m: set[str] = set()
            for ann in ann_list:
                a_author = str(ann.get("author") or "").strip()
                am = by_name.get(a_author)
                if am and am["id"] not in seen_ann_m:
                    seen_ann_m.add(am["id"])
                    self.record_subtle_model_feedback(
                        sw_id=am.get("sw_id", ""),
                        model_id=am.get("model", ""),
                        effort=am.get("effort", ""),
                        role_kind=am.get("role_kind", "worker"),
                        role_title=am.get("role_title", ""),
                        text=f"{ann.get('file_path', '')} {ann.get('note', '')} {ann.get('snippet', '')}"[:180],
                        signal_type="annotation_fix",
                        group_id=group_id,
                        msg_no=int(ann.get("msg_no") or ann.get("msgNo") or 0),
                        note=str(ann.get("note") or "划词批注纠正")[:120],
                    )

        resolved = self.resolve_user_message_targets(grp, text, explicit_targets=explicit_targets, quote=quote)
        targets: list[dict[str, Any]] = resolved["targets"]
        seen_ids: set[str] = resolved["seen_ids"]
        explicitly_mentioned_ids: set[str] = resolved["explicitly_mentioned_ids"]
        unmentioned: bool = resolved["unmentioned"]

        # Reset pingpong counter on user message
        self._pingpong_counter[group_id] = 0
        self._stall_woken_groups.discard(group_id)

        # S03-v1.3 Ch 3 #2/#3: Unmentioned interjection while auto-dispatch is active and another member is running ->
        # NEVER interrupt running non-Owner members; pause subsequent auto-step dispatch until Owner finishes answering!
        other_running = [
            m
            for m in (self.db.get_member(x["id"]) or x for x in members)
            if m.get("state") in ("running", "waiting_write", "waiting_approval") and m["id"] not in seen_ids
        ]
        if unmentioned and other_running and grp.get("dispatch_mode") != "manual" and not queue_mode:
            already_paused_for_user = bool(grp.get("auto_paused_for_user"))
            self.db.update_group(group_id, {"auto_paused_for_user": True})
            grp["auto_paused_for_user"] = True
            if not already_paused_for_user:
                pause_notice = self.db.add_message(
                    {
                        "group_id": group_id,
                        "sender_id": "system",
                        "sender_name": "群通知",
                        "kind": "notice",
                        "text": "已暂停后续自动步骤，群主先实时回应你这句话，正在干活的成员不会被打断。",
                        "card": {
                            "card_kind": "notice",
                            "level": "info",
                            "summary": "群主正在实时回应你，其他成员继续当前工作不打断",
                            "detail": f"当前正在运行的成员（{', '.join(x['name'] for x in other_running)}）继续完成手头任务；待群主处理完后自动恢复衔接。",
                        },
                    }
                )
                self._append_and_emit_message(grp, pause_notice)

        def _can_interrupt_target_now(mem_obj: dict[str, Any]) -> bool:
            if grp.get("all_paused") or mem_obj.get("state") == "paused":
                return False
            if mem_obj.get("is_owner"):
                if queue_mode and not interrupt:
                    return False
                if interrupt:
                    return True
                if group_id in self._onboarding_groups:
                    return False
                return not self._is_owner_holding_write_lock(grp, mem_obj)
            # Non-Owner member: strictly NEVER interrupted unless explicitly `@`-mentioned AND `interrupt=True`!
            return bool(interrupt and mem_obj["id"] in explicitly_mentioned_ids)

        refreshed_targets = [self.db.get_member(tm["id"]) or tm for tm in targets]
        should_stage_only = bool(refreshed_targets) and (
            queue_mode
            or all(
                self._is_member_busy_now(group_id, tm) and not _can_interrupt_target_now(tm)
                for tm in refreshed_targets
            )
        )

        if should_stage_only:
            staged_items: list[dict[str, Any]] = []
            for tm in refreshed_targets:
                tm_busy = self._is_member_busy_now(group_id, tm)
                q_list = list(tm.get("queue") or [])
                q_item = {
                    "id": f"q-{uuid.uuid4().hex[:8]}",
                    "staged": True,
                    "user_msg_id": "",
                    "text": text,
                    "quote": quote,
                    "annotations": ann_list,
                    "forwarded_msg_nos": forwarded_msg_nos or [],
                    "files": files or [],
                    "queued_at": time.time(),
                    "time_str": now_hm(),
                    "wait_group_busy": False,
                }
                q_list.append(q_item)
                self.db.update_member(tm["id"], {"queue": q_list})
                staged_items.append(q_item)
                if not tm_busy and not grp.get("all_paused") and tm.get("state") not in ("paused", "disconnected"):
                    asyncio.create_task(self._drain_member_queue(group_id, tm["id"]))

            upd_grp = self.recompute_group_status(group_id)
            return {
                "ok": True,
                "queued": True,
                "staged_items": staged_items,
                "group": self._enrich_group_for_client(upd_grp or self.db.get_group(group_id) or grp),
            }

        # Prepare initial delivery map per target
        delivery_map: dict[str, dict[str, Any]] = {}
        to_launch_now: list[dict[str, Any]] = []
        sw_map = {s["id"]: s for s in self.db.list_softwares()}

        user_msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": "user",
                "sender_name": "我",
                "kind": "chat",
                "text": text,
                "quote": quote,
                "annotations": ann_list,
                "files": files or [],
                "delivery": {},
                "actual_payloads": {},
            }
        )

        for tm in targets:
            fresh_m = self.db.get_member(tm["id"]) or tm
            sw = sw_map.get(fresh_m["sw_id"])
            is_busy = self._is_member_busy_now(group_id, fresh_m)
            was_auto_interrupted = False

            if is_busy and _can_interrupt_target_now(fresh_m):
                await self.interrupt_member(group_id, fresh_m["id"])
                fresh_m = self.db.get_member(tm["id"]) or fresh_m
                is_busy = False
                was_auto_interrupted = True

            if not sw or sw["status"] != "connected":
                q_list = list(fresh_m.get("queue") or [])
                q_item = {
                    "id": f"q-{uuid.uuid4().hex[:8]}",
                    "user_msg_id": user_msg["id"],
                    "msg_no": user_msg["msg_no"],
                    "text": text,
                    "quote": quote,
                    "annotations": ann_list,
                    "files": files or [],
                    "forwarded_msg_nos": forwarded_msg_nos or [],
                    "queued_at": time.time(),
                    "time_str": now_hm(),
                }
                q_list.append(q_item)
                self.db.update_member(fresh_m["id"], {"queue": q_list, "state": "disconnected", "action_text": "未连接"})
                delivery_map[fresh_m["name"]] = {
                    "member_id": fresh_m["id"],
                    "status": "disconnected_queued",
                    "label": f"{fresh_m['name']} 未连接，连上后送达",
                    "queue_id": q_item["id"],
                }
            elif fresh_m.get("state") == "paused" or grp.get("all_paused"):
                q_list = list(fresh_m.get("queue") or [])
                q_item = {
                    "id": f"q-{uuid.uuid4().hex[:8]}",
                    "user_msg_id": user_msg["id"],
                    "msg_no": user_msg["msg_no"],
                    "text": text,
                    "quote": quote,
                    "annotations": ann_list,
                    "files": files or [],
                    "forwarded_msg_nos": forwarded_msg_nos or [],
                    "queued_at": time.time(),
                    "time_str": now_hm(),
                }
                q_list.append(q_item)
                self.db.update_member(fresh_m["id"], {"queue": q_list})
                delivery_map[fresh_m["name"]] = {
                    "member_id": fresh_m["id"],
                    "status": "paused_queued",
                    "label": f"{fresh_m['name']} 已暂停，恢复后送达",
                    "queue_id": q_item["id"],
                }
            elif is_busy:
                q_list = list(fresh_m.get("queue") or [])
                prev_cnt = len(q_list)
                q_item = {
                    "id": f"q-{uuid.uuid4().hex[:8]}",
                    "user_msg_id": user_msg["id"],
                    "msg_no": user_msg["msg_no"],
                    "text": text,
                    "quote": quote,
                    "annotations": ann_list,
                    "files": files or [],
                    "forwarded_msg_nos": forwarded_msg_nos or [],
                    "queued_at": time.time(),
                    "time_str": now_hm(),
                }
                q_list.append(q_item)
                self.db.update_member(fresh_m["id"], {"queue": q_list})
                label = (
                    f"将和前面 {prev_cnt} 条一起合并送达 {fresh_m['name']}"
                    if prev_cnt > 0
                    else f"等 {fresh_m['name']} 本轮结束后送达"
                )
                delivery_map[fresh_m["name"]] = {
                    "member_id": fresh_m["id"],
                    "status": "queued",
                    "label": label,
                    "queue_id": q_item["id"],
                    "queued_at": q_item["queued_at"],
                }
            else:
                dlv_label = (
                    f"已打断旧回复并实时送达 {fresh_m['name']}"
                    if was_auto_interrupted and fresh_m.get("is_owner") and not interrupt
                    else (f"已立刻打断并送达 {fresh_m['name']}" if was_auto_interrupted else f"{fresh_m['name']} 已送达")
                )
                delivery_map[fresh_m["name"]] = {
                    "member_id": fresh_m["id"],
                    "status": "delivered",
                    "label": dlv_label,
                }
                self.db.update_member(fresh_m["id"], {"state": "running", "action_text": "正在读取最新消息"})
                to_launch_now.append(fresh_m)

        user_msg = self.db.update_message(user_msg["id"], {"delivery": delivery_map}) or user_msg
        self._append_and_emit_message(grp, user_msg)
        self.recompute_group_status(group_id)

        for ready_m in to_launch_now:
            t = asyncio.create_task(
                self._run_member_turn_pipeline(
                    group_id=group_id,
                    member_id=ready_m["id"],
                    user_msg_ids=[user_msg["id"]],
                    direct_texts=[text],
                    quote_obj=quote,
                    annotations=ann_list,
                    attached_files=files or [],
                    forwarded_msg_nos=forwarded_msg_nos or [],
                    brief=None,
                    direct_from_user=True,
                )
            )
            self._member_tasks[ready_m["id"]] = t

        return {"ok": True, "message": user_msg, "group": self._enrich_group_for_client(self.db.get_group(group_id) or grp)}

    def withdraw_queued_message(self, group_id: str, msg_id: str, member_id: str) -> dict[str, Any]:
        """Withdraw a queued (not-yet-delivered) message (`S03` Ch 3 #8)."""
        msg = self.db.get_message(msg_id)
        m = self.db.get_member(member_id)
        if not msg or not m:
            return {"ok": False, "error": "未找到对应消息或成员"}
        q_list = list(m.get("queue") or [])
        before_len = len(q_list)
        q_list = [q for q in q_list if q.get("user_msg_id") != msg_id]
        if len(q_list) == before_len:
            return {"ok": False, "error": "该消息已送达，无法撤回"}
        self.db.update_member(member_id, {"queue": q_list})
        delivery = dict(msg.get("delivery") or {})
        if m["name"] in delivery:
            delivery[m["name"]]["status"] = "withdrawn"
            delivery[m["name"]]["label"] = f"发给 {m['name']} 的排队消息已撤回"
        updated = self.db.update_message(msg_id, {"delivery": delivery})
        self.emit("message_updated", {"group_id": group_id, "message": updated})
        upd_g = self.recompute_group_status(group_id)
        return {"ok": True, "message": updated, "group": self._enrich_group_for_client(upd_g or self.db.get_group(group_id) or {})}

    def remove_composer_queue_item(self, group_id: str, member_id: str, queue_id: str) -> dict[str, Any]:
        """Remove a staged or queued item from the composer top tray (`[移除]` / `[取回修改]`, `D-43`)."""
        m = self.db.get_member(member_id)
        if not m or m.get("group_id") != group_id:
            return {"ok": False, "error": "未找到对应成员"}
        q_list = list(m.get("queue") or [])
        removed: dict[str, Any] | None = None
        kept: list[dict[str, Any]] = []
        for q in q_list:
            if removed is None and (q.get("id") == queue_id or q.get("user_msg_id") == queue_id):
                removed = q
            else:
                kept.append(q)
        if removed is None:
            return {"ok": False, "error": "该排队指令已发出或已移除"}
        self.db.update_member(member_id, {"queue": kept})
        if removed.get("user_msg_id"):
            um = self.db.get_message(removed["user_msg_id"])
            if um:
                dlv = dict(um.get("delivery") or {})
                if m["name"] in dlv:
                    dlv[m["name"]]["status"] = "withdrawn"
                    dlv[m["name"]]["label"] = f"发给 {m['name']} 的排队消息已撤回"
                upd_m = self.db.update_message(um["id"], {"delivery": dlv})
                self.emit("message_updated", {"group_id": group_id, "message": upd_m})
        upd_grp = self.recompute_group_status(group_id)
        return {
            "ok": True,
            "removed_item": removed,
            "group": self._enrich_group_for_client(upd_grp or self.db.get_group(group_id) or {}),
        }

    def update_composer_queue_item(self, group_id: str, member_id: str, queue_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Edit a queued message in-place without losing its queue position (`D-44`)."""
        m = self.db.get_member(member_id)
        if not m or m.get("group_id") != group_id:
            return {"ok": False, "error": "未找到对应成员"}
        q_list = list(m.get("queue") or [])
        updated_q: dict[str, Any] | None = None
        for q in q_list:
            if q.get("id") == queue_id or q.get("user_msg_id") == queue_id:
                if "text" in patch:
                    q["text"] = str(patch.get("text") or "").strip()
                if "files" in patch and isinstance(patch["files"], list):
                    q["files"] = patch["files"]
                if "annotations" in patch and isinstance(patch["annotations"], list):
                    q["annotations"] = patch["annotations"]
                updated_q = q
                break
        if updated_q is None:
            return {"ok": False, "error": "该排队指令已发出或已移除"}
        self.db.update_member(member_id, {"queue": q_list})
        upd_grp = self.recompute_group_status(group_id)
        return {
            "ok": True,
            "item": updated_q,
            "group": self._enrich_group_for_client(upd_grp or self.db.get_group(group_id) or {}),
        }

    def reorder_composer_queue(self, group_id: str, ordered_queue_ids: list[str]) -> dict[str, Any]:
        """Persist drag-and-drop or keyboard reordering across the composer's queued messages (`D-44`)."""
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到对应协作组"}
        order_map = {str(qid): idx for idx, qid in enumerate(ordered_queue_ids or [])}
        base_ts = time.time() - max(len(order_map), 1)
        for m in grp.get("members") or []:
            q_list = list(m.get("queue") or [])
            if not q_list:
                continue
            q_list.sort(
                key=lambda q: (
                    0 if str(q.get("id") or q.get("user_msg_id") or "") in order_map else 1,
                    order_map.get(str(q.get("id") or q.get("user_msg_id") or ""), 9999),
                    float(q.get("queued_at") or 0),
                )
            )
            for idx_local, q in enumerate(q_list):
                qid_str = str(q.get("id") or q.get("user_msg_id") or "")
                rank = order_map.get(qid_str, len(order_map) + idx_local)
                q["queued_at"] = round(base_ts + rank * 0.01, 4)
            self.db.update_member(m["id"], {"queue": q_list})
        upd_grp = self.recompute_group_status(group_id)
        return {
            "ok": True,
            "group": self._enrich_group_for_client(upd_grp or self.db.get_group(group_id) or grp),
        }

    async def send_composer_queue_item_now(self, group_id: str, member_id: str, queue_id: str) -> dict[str, Any]:
        """Promote a single staged/queued item to immediate interrupt & dispatch (`[立刻打断发送]`, `D-43`)."""
        grp = self.db.get_group(group_id)
        m = self.db.get_member(member_id)
        if not grp or not m or m.get("group_id") != group_id:
            return {"ok": False, "error": "未找到对应协作组或成员"}
        q_list = list(m.get("queue") or [])
        target_q: dict[str, Any] | None = None
        kept: list[dict[str, Any]] = []
        for q in q_list:
            if target_q is None and (q.get("id") == queue_id or q.get("user_msg_id") == queue_id):
                target_q = q
            else:
                kept.append(q)
        if target_q is None:
            return {"ok": False, "error": "该排队指令已发出"}

        self.db.update_member(member_id, {"queue": kept})
        if self._is_member_busy_now(group_id, m) or (
            member_id in self._member_tasks and not self._member_tasks[member_id].done()
        ):
            await self.interrupt_member(group_id, member_id)
            await asyncio.sleep(0.05)

        m_fresh = self.db.get_member(member_id) or m
        if target_q.get("staged") or not target_q.get("user_msg_id"):
            user_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": "user",
                    "sender_name": "我",
                    "kind": "chat",
                    "text": target_q.get("text") or "",
                    "quote": target_q.get("quote"),
                    "annotations": target_q.get("annotations") or [],
                    "files": target_q.get("files") or [],
                    "delivery": {
                        m_fresh["name"]: {
                            "member_id": m_fresh["id"],
                            "status": "delivered",
                            "label": f"已立刻打断并送达 {m_fresh['name']}",
                        }
                    },
                    "actual_payloads": {},
                }
            )
            self._append_and_emit_message(grp, user_msg)
            msg_ids = [user_msg["id"]]
        else:
            uid = target_q["user_msg_id"]
            um = self.db.get_message(uid)
            if um:
                dlv = dict(um.get("delivery") or {})
                if m_fresh["name"] in dlv:
                    dlv[m_fresh["name"]]["status"] = "delivered"
                    dlv[m_fresh["name"]]["label"] = f"已立刻打断并送达 {m_fresh['name']}"
                upd_m = self.db.update_message(uid, {"delivery": dlv})
                self.emit("message_updated", {"group_id": group_id, "message": upd_m})
            msg_ids = [uid]

        upd_grp = self.recompute_group_status(group_id)
        t = asyncio.create_task(
            self._run_member_turn_pipeline(
                group_id=group_id,
                member_id=member_id,
                user_msg_ids=msg_ids,
                direct_texts=[target_q.get("text") or ""],
                quote_obj=target_q.get("quote"),
                annotations=target_q.get("annotations") or [],
                attached_files=target_q.get("files") or [],
                forwarded_msg_nos=sorted(set(target_q.get("forwarded_msg_nos") or [])),
                brief=target_q.get("brief"),
                direct_from_user=not bool(target_q.get("from_owner")),
            )
        )
        self._member_tasks[member_id] = t
        return {
            "ok": True,
            "group": self._enrich_group_for_client(upd_grp or self.db.get_group(group_id) or grp),
        }

    async def promote_queued_to_interrupt(self, group_id: str, msg_id: str, member_id: str) -> dict[str, Any]:
        """Convert a specific queued message (user or Owner-delegated) into an immediate single-member interrupt (`[立刻打断并发送]`)."""
        return await self.send_composer_queue_item_now(group_id, member_id, msg_id)

    async def reroute_queued_message(self, group_id: str, msg_id: str, from_member_id: str, to_member_id: str) -> dict[str, Any]:
        """Re-send a queued/disconnected/paused message to another member (`[改发给别人]`, `S03` Ch 3 #9~#11)."""
        msg = self.db.get_message(msg_id)
        from_m = self.db.get_member(from_member_id)
        to_m = self.db.get_member(to_member_id)
        if not msg or not from_m or not to_m:
            return {"ok": False, "error": "未找到对应消息或目标成员"}
        if from_m.get("group_id") != group_id or to_m.get("group_id") != group_id or msg.get("group_id") != group_id:
            return {"ok": False, "error": "只能改发给本协作组内的成员"}
        orig_q = list(from_m.get("queue") or [])
        popped_q = next((q for q in orig_q if q.get("user_msg_id") == msg_id or q.get("id") == msg_id), None)
        q_list = [q for q in orig_q if q.get("user_msg_id") != msg_id and q.get("id") != msg_id]
        self.db.update_member(from_member_id, {"queue": q_list})
        delivery = dict(msg.get("delivery") or {})
        if from_m["name"] in delivery:
            delivery[from_m["name"]]["status"] = "rerouted"
            delivery[from_m["name"]]["label"] = f"已改发给 {to_m['name']}"
        delivery[to_m["name"]] = {"member_id": to_m["id"], "status": "delivered", "label": f"已改发给 {to_m['name']}"}
        updated = self.db.update_message(msg_id, {"delivery": delivery})
        self.emit("message_updated", {"group_id": group_id, "message": updated})
        re_brief = dict(popped_q["brief"]) if (popped_q and isinstance(popped_q.get("brief"), dict)) else None
        if re_brief:
            re_brief["assignee"] = to_m["name"]
        t = asyncio.create_task(
            self._run_member_turn_pipeline(
                group_id=group_id,
                member_id=to_m["id"],
                user_msg_ids=[msg_id],
                direct_texts=[(popped_q or {}).get("text") or msg["text"]],
                quote_obj=msg.get("quote"),
                forwarded_msg_nos=[],
                brief=re_brief,
                direct_from_user=not bool((popped_q or {}).get("from_owner")),
            )
        )
        self._member_tasks[to_m["id"]] = t
        return {"ok": True, "message": updated}

    async def interrupt_member(self, group_id: str, member_id: str) -> bool:
        """Stop ONLY `member_id` without affecting any other running member in the group (`S02` Ch 5, `S03-v1.3` Ch 3)."""
        m_obj = self.db.get_member(member_id)
        if m_obj and m_obj.get("is_owner"):
            self._onboarding_groups.discard(group_id)

        # Resolve and clean up any pending command approvals belonging ONLY to `member_id` before awaiting `prev_task`
        grp_pre = self.db.get_group(group_id)
        if grp_pre:
            q_aps = list(grp_pre.get("pending_approvals") or [])
            if grp_pre.get("pending_approval") and all(a.get("id") != grp_pre["pending_approval"].get("id") for a in q_aps):
                q_aps.insert(0, grp_pre["pending_approval"])
            member_aps = [a for a in q_aps if a.get("member_id") == member_id]
            if member_aps:
                rem_aps = [a for a in q_aps if a.get("member_id") != member_id]
                for ap_item in member_aps:
                    af = self._approval_futures.pop(str(ap_item.get("id") or ""), None)
                    if af and not af.done():
                        af.set_result({"allow": False, "note": "当前成员已被停止或打断"})
                self.db.update_group(
                    group_id,
                    {
                        "pending_approvals": rem_aps,
                        "pending_approval": rem_aps[0] if rem_aps else None,
                    },
                )

        active_msg_id = self._active_msg_by_member.get(member_id)
        if active_msg_id:
            self._interrupted_msg_ids.add(active_msg_id)
        ok = self.registry.interrupt_runner(f"member:{member_id}")
        prev_task = self._member_tasks.get(member_id)
        if prev_task and not prev_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(prev_task), timeout=0.65)
            except asyncio.TimeoutError:
                prev_task.cancel()
                self.registry.close_runner(f"member:{member_id}")
                try:
                    await prev_task
                except (asyncio.CancelledError, Exception):
                    pass
            except Exception:
                pass
        if active_msg_id:
            cur_msg = self.db.get_message(active_msg_id)
            if cur_msg:
                i_meta = dict(cur_msg.get("exec_meta") or {})
                i_meta["active"] = False
                if i_meta.get("started_at"):
                    i_meta["elapsed_secs"] = round(max(0.1, time.time() - float(i_meta["started_at"])), 1)
                partial = cur_msg.get("text") or "（已停止当前输出）"
                updated = self.db.update_message(active_msg_id, {"text": partial, "interrupted": True, "exec_meta": i_meta})
                self.emit("message_updated", {"group_id": group_id, "message": updated})
        self._active_disk_write_members.discard(member_id)
        self.db.update_member(member_id, {"state": "idle", "action_text": "已打断"})
        grp = self.db.get_group(group_id)
        if grp:
            self.workspace.release_write_lock(grp["folder_path"], member_id)
        self.recompute_group_status(group_id)
        return ok

    async def pause_or_resume_all(self, group_id: str, pause: bool) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        if pause:
            for m in grp.get("members", []):
                if m.get("state") in ("running", "waiting_write"):
                    await self.interrupt_member(group_id, m["id"])
            self.db.update_group(group_id, {"all_paused": True})
        else:
            self.db.update_group(group_id, {"all_paused": False, "auto_paused_for_user": False})
            for m in grp.get("members", []):
                if m.get("queue"):
                    asyncio.create_task(self._drain_member_queue(group_id, m["id"]))
        updated = self.recompute_group_status(group_id)
        return {"ok": True, "group": self._enrich_group_for_client(updated) if updated else None}

    def _prepare_attachments_for_turn(self, root_dir: str, files: list[Any] | None) -> tuple[str, list[dict[str, str]]]:
        """Resolve attached files into human/LLM-readable workspace paths & excerpts + native multimodal image payloads (`D-44`)."""
        import base64
        import mimetypes

        if not files:
            return "", []
        root_p = pathlib.Path(root_dir).expanduser().resolve()
        summary_lines: list[str] = []
        image_payloads: list[dict[str, str]] = []
        text_exts = {".md", ".markdown", ".txt", ".py", ".js", ".ts", ".tsx", ".jsx", ".css", ".html", ".json", ".yaml", ".yml", ".toml", ".csv", ".sh", ".sql"}

        for f_entry in files:
            rel_str = str(f_entry.get("rel_path") or f_entry.get("name") or "") if isinstance(f_entry, dict) else str(f_entry or "")
            rel_str = rel_str.strip()
            if not rel_str:
                continue
            cand = (root_p / rel_str).resolve()
            if not cand.exists() and not os.path.isabs(rel_str):
                alt = (root_p / "attachments" / os.path.basename(rel_str)).resolve()
                if alt.exists():
                    cand = alt
            if not cand.exists() or not cand.is_file() or not cand.is_relative_to(root_p):
                summary_lines.append(f"- 附件：`{rel_str}`")
                continue
            size_b = cand.stat().st_size
            size_kb = max(0.1, round(size_b / 1024.0, 1))
            guessed_mime, _ = mimetypes.guess_type(cand.name)
            mime_type = str((f_entry.get("mime_type") if isinstance(f_entry, dict) else "") or guessed_mime or "application/octet-stream")
            is_img = mime_type.startswith("image/") or cand.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp"}
            if is_img and 0 < size_b <= 8 * 1024 * 1024:
                b64_data = base64.b64encode(cand.read_bytes()).decode("ascii")
                if mime_type == "application/octet-stream":
                    mime_type = "image/png"
                image_payloads.append({"abs_path": str(cand), "mime_type": mime_type, "b64": b64_data})
                summary_lines.append(f"- 图片 `{rel_str}`（{size_kb} KB，已通过识图通道附带真实画面，本地路径：`{cand}`）")
            elif cand.suffix.lower() in text_exts and size_b > 0:
                excerpt = cand.read_text("utf-8", errors="ignore")[:3600].strip()
                summary_lines.append(f"- 文件 `{rel_str}`（{size_kb} KB，完整路径：`{cand}`）：\n```\n{excerpt}\n```")
            else:
                summary_lines.append(f"- 文件 `{rel_str}`（{size_kb} KB，完整路径：`{cand}`，可直接读取）")
        return "\n".join(summary_lines), image_payloads

    # -------------------- Core Member Turn Pipeline & Queue Drain --------------------
    async def _run_member_turn_pipeline(
        self,
        *,
        group_id: str,
        member_id: str,
        user_msg_ids: list[str],
        direct_texts: list[str],
        quote_obj: dict[str, Any] | None,
        annotations: list[dict[str, Any]] | None = None,
        attached_files: list[Any] | None = None,
        forwarded_msg_nos: list[int],
        brief: dict[str, Any] | None,
        direct_from_user: bool = False,
        followup_id: str = "",
        effective_perm_override: str = "",
    ) -> None:
        grp = self.db.get_group(group_id)
        member = self.db.get_member(member_id)
        if not grp or not member:
            return
        sw = self.db.get_software(member["sw_id"])
        if not sw or sw["status"] != "connected":
            self.db.update_member(member_id, {"state": "disconnected", "action_text": "未连接"})
            self.recompute_group_status(group_id)
            return

        prefs = self.db.get_current_preferences()
        all_msgs = self.db.list_messages(group_id)
        stale_rems = self.workspace.get_stale_file_reminders(grp["folder_path"], member)
        pub_rel = self.workspace.public_log_rel_path(grp["name"])

        role_kind = "owner" if member.get("is_owner") else (member.get("role_kind") or "worker")
        active_temp_perm = self._pending_temp_perm_grants.pop(member_id, None)
        active_temp_dc = self._pending_temp_direct_contact_grants.pop(member_id, None)
        active_temp_ext = self._pending_temp_ext_grants.pop(group_id, None)
        if active_temp_perm and not effective_perm_override:
            effective_perm_override = str(active_temp_perm.get("to_value") or "")
        eff_perm_early = effective_perm_override or member.get("perm", "read")
        member_for_turn = {**member, "perm": eff_perm_early} if eff_perm_early != member.get("perm") else member
        if (
            eff_perm_early in ("write", "exec")
            and grp.get("folder_path")
            and not bool(grp.get("is_default_folder", True))
            and not pathlib.Path(str(grp["folder_path"])).expanduser().exists()
        ):
            self.db.update_member(member_id, {"state": "paused", "action_text": "目录不存在"})
            miss_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": "system",
                    "sender_name": "目录安全保护",
                    "kind": "notice",
                    "needs_me": True,
                    "text": f"协作组绑定的项目文件夹 `{grp['folder_path']}` 在磁盘上已不存在（可能被移动或重命名），平台已暂停写文件操作，不会自动新建空目录覆盖。",
                    "card": {
                        "card_kind": "notice",
                        "level": "warn",
                        "summary": "项目文件夹不存在，已暂停写入以防误建空目录",
                        "detail": f"缺失路径：{grp['folder_path']}。请在右侧「本组设置」更新为新文件夹路径后再恢复运行。",
                    },
                }
            )
            self._append_and_emit_message(grp, miss_msg)
            if active_temp_dc and self.user_comm:
                self.user_comm.revoke_temp_direct_contact(member_id)
            if active_temp_ext and self.external_tools:
                self.external_tools.revoke_temp_scope_authorization(group_id)
            self.recompute_group_status(group_id)
            return

        pending_copies_txt = ""
        if role_kind in ("owner", "pm"):
            copies = self.workspace.inspect_isolated_copies(group_id, _group_obj=grp)
            cp_lines = [
                f"- `{c['member_name']}` 独立副本：待合并 {c['clean_count']} 个文件"
                + (f"，冲突 {c['conflict_count']} 个文件" if c["conflict_count"] else "")
                for c in copies
                if c.get("files")
            ]
            pending_copies_txt = "\n".join(cp_lines)

        settings_cur = self.db.get_settings()
        disabled_skills_cur = list(settings_cur.get("disabled_skills") or [])
        custom_chks = self.db.list_custom_assets("checklist")
        effective_folder_pre = self.workspace.ensure_member_workspace(grp, member_for_turn)
        pre_denied_paths = self._compute_denied_blind_subpaths(grp, member)
        try:
            sync_workspace_toolkit(
                effective_folder_pre,
                prefs=prefs,
                custom_checklists=custom_chks,
                models_summary_md=self._build_models_summary_md(),
                disabled_skills=disabled_skills_cur,
                data_dir=self.db.data_dir,
                **self._toolkit_ext_kwargs(
                    group_id,
                    scope_kind="group_isolated",
                    group_id=group_id,
                    actor_role=str(member.get("role_kind") or ("owner" if member.get("is_owner") else "worker")),
                    actor_name=str(member.get("name") or ""),
                    workspace_root=effective_folder_pre,
                    member_id=str(member.get("id") or ""),
                    denied_subpaths=pre_denied_paths,
                ),
            )
        except Exception:
            pass
        # Clear any stale `.read_skills.jsonl` from previous turn before starting
        try:
            (pathlib.Path(effective_folder_pre) / ".unitable" / "toolkit" / ".read_skills.jsonl").unlink(missing_ok=True)
        except Exception:
            pass
        att_summary_txt, turn_img_payloads = self._prepare_attachments_for_turn(effective_folder_pre, attached_files)
        from .skills_engine import discover_all_skills

        discovered_skills = discover_all_skills(
            workspace_root=effective_folder_pre,
            data_dir=self.db.data_dir,
            custom_checklists=custom_chks,
            disabled_skills=disabled_skills_cur,
            usage_counts=self.db.get_skill_usage_counts(),
        )
        member_ma = self.resolve_member_model_adaptation(
            sw=sw,
            model_id=member.get("model") or (sw.get("default_model", "") if sw else ""),
            effort=member.get("effort") or "",
            workspace_root=effective_folder_pre,
            member_enabled=bool(member.get("model_adaptation_enabled", True)),
        )

        pkg = build_delivery_package(
            group=grp,
            member=member_for_turn,
            all_messages=all_msgs,
            direct_user_texts=direct_texts,
            quote_obj=quote_obj,
            annotations=annotations,
            attachments_summary=att_summary_txt,
            forwarded_msg_nos=forwarded_msg_nos,
            stale_reminders=stale_rems,
            brief=brief,
            public_log_rel_path=pub_rel,
            need_reply=True,
            pref_summary=build_compact_user_profile_baseline(prefs),
            pending_copies_summary=pending_copies_txt,
            connected_softwares=self.db.list_softwares() if role_kind == "owner" else None,
            role_templates=self.db.list_templates("role") if role_kind == "owner" else None,
            custom_checklists=custom_chks,
            available_skills=discovered_skills,
            disabled_skills=disabled_skills_cur,
            member_software=sw,
            model_adaptation=member_ma,
        )

        # Save actual incremental payload & slot sync manifest on triggering user message(s) (`D-30`)
        for u_id in user_msg_ids:
            um = self.db.get_message(u_id)
            if um:
                ap = dict(um.get("actual_payloads") or {})
                ap[member["name"]] = pkg["parts"]
                updated_um = self.db.update_message(u_id, {"actual_payloads": ap})
                self.emit("message_updated", {"group_id": group_id, "message": updated_um})

        # Phase-2 (`D-34`): Isolated copy writers & read-only turns execute WITHOUT competing for the shared folder lock!
        effective_folder = self.workspace.ensure_member_workspace(grp, member_for_turn)
        eff_perm = effective_perm_override or member.get("perm", "read")
        if grp.get("pre_edit_readonly") and not direct_from_user and eff_perm in ("write", "exec") and not brief:
            eff_perm = "read"
        is_isolated_writer = member.get("workspace_mode") == "isolated" and eff_perm in ("write", "exec")
        needs_write_lock = eff_perm in ("write", "exec") and not is_isolated_writer
        before_files: dict[str, tuple[float, str]] = {}

        if needs_write_lock:
            async def _on_waiting(holder: dict[str, str] | None) -> None:
                h_name = (holder or {}).get("member_name", "其他成员")
                self.db.update_member(member_id, {"state": "waiting_write", "action_text": f"等 {h_name} 写完"})
                self.recompute_group_status(group_id)

            await self.workspace.acquire_write_lock(grp["folder_path"], member_id, member["name"], on_waiting_cb=_on_waiting)

        try:
            grp = self.db.get_group(group_id) or grp
            member = self.db.get_member(member_id) or member
            before_files = self.workspace.capture_workspace_state(effective_folder)
            act_short = "副本改文件…" if is_isolated_writer else ("正在改文件…" if needs_write_lock else "正在思考…")
            self.db.update_member(member_id, {"state": "running", "action_text": act_short[:12]})
            self.recompute_group_status(group_id)

            t_start = time.time()
            reply_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": member["id"],
                    "sender_name": member["name"],
                    "sender_role": member.get("role_title") or ("群主" if role_kind == "owner" else ("项目经理" if role_kind == "pm" else "")),
                    "sw_id": member["sw_id"],
                    "model_label": member["model"],
                    "kind": "chat",
                    "text": "",
                    "actual_payloads": {member["name"]: pkg["parts"]},
                    "exec_meta": {
                        "active": True,
                        "started_at": t_start,
                        "last_signal_at": t_start,
                        "phase": "正在连接本机软件并发送上下文…",
                        "model_effort": member.get("effort") or "",
                        "steps": [],
                    },
                }
            )
            self._active_msg_by_member[member_id] = reply_msg["id"]
            self.emit("message_added", {"group_id": group_id, "message": reply_msg})

            def _rebuild_full_prompt_on_recreate() -> str:
                nonlocal pkg
                fresh_m = dict(member_for_turn)
                fresh_m["ext_session_id"] = ""
                fresh_m["synced_context"] = {}
                rebuilt_pkg = build_delivery_package(
                    group=grp,
                    member=fresh_m,
                    all_messages=all_msgs,
                    direct_user_texts=direct_texts,
                    quote_obj=quote_obj,
                    annotations=annotations,
                    attachments_summary=att_summary_txt,
                    forwarded_msg_nos=forwarded_msg_nos,
                    stale_reminders=stale_rems,
                    brief=brief,
                    public_log_rel_path=pub_rel,
                    need_reply=True,
                    pref_summary=build_compact_user_profile_baseline(prefs),
                    pending_copies_summary=pending_copies_txt,
                    connected_softwares=self.db.list_softwares() if role_kind == "owner" else None,
                    role_templates=self.db.list_templates("role") if role_kind == "owner" else None,
                    custom_checklists=custom_chks,
                    available_skills=discovered_skills,
                    disabled_skills=disabled_skills_cur,
                    member_software=sw,
                    model_adaptation=member_ma,
                )
                pkg = rebuilt_pkg
                self.db.log_diagnostic(
                    f"{member['name']} 下游会话重建已自动补发完整建群上下文",
                    "原下游会话不可恢复，已清空增量缓存并随本轮补发完整建群目标、职责与规则上下文。",
                    level="info",
                    sw_id=member["sw_id"],
                    group_id=group_id,
                    member_id=member_id,
                )
                return rebuilt_pkg["full_prompt"]

            denied_paths = self._compute_denied_blind_subpaths(grp, member)
            eff_perm = effective_perm_override or member.get("perm", "read")
            if grp.get("pre_edit_readonly") and not direct_from_user and eff_perm in ("write", "exec") and not brief:
                eff_perm = "read"

            if not hasattr(self, "_fallback_retry_ctx"):
                self._fallback_retry_ctx: dict[str, dict[str, Any]] = {}
            prev_fb_ctx = self._fallback_retry_ctx.get(member_id)
            if not (prev_fb_ctx and prev_fb_ctx.get("in_retry")):
                self._fallback_retry_ctx[member_id] = {
                    "in_retry": False,
                    "group_id": group_id,
                    "member_id": member_id,
                    "user_msg_ids": list(user_msg_ids or []),
                    "direct_texts": list(direct_texts or []),
                    "quote_obj": quote_obj,
                    "annotations": annotations,
                    "attached_files": attached_files,
                    "forwarded_msg_nos": list(forwarded_msg_nos or []),
                    "brief": brief,
                    "direct_from_user": direct_from_user,
                    "followup_id": followup_id,
                    "effective_perm_override": effective_perm_override,
                }

            res = await self._execute_member_llm_call(
                group=grp,
                member=member,
                sw=sw,
                prompt_text=pkg["full_prompt"],
                turn_type="owner_turn" if role_kind == "owner" else ("pm_turn" if role_kind == "pm" else "member_turn"),
                msg_no_ref=reply_msg["msg_no"],
                stream_msg_id=reply_msg["id"],
                effective_cwd=effective_folder,
                sync_manifest=pkg["sync_manifest"],
                image_attachments=turn_img_payloads,
                on_session_recreated=_rebuild_full_prompt_on_recreate,
                denied_subpaths=denied_paths,
                effective_perm_override=eff_perm,
            )

            raw_out = res.get("text", "")
            clean_out, parsed_member_acts, action_parse_errors = extract_unitable_actions_detailed(raw_out)
            outbox_items = drain_toolkit_outbox(effective_folder, member_id=str(member.get("id") or ""))
            api_emitted_member_acts = list(res.get("emitted_actions") or [])
            actions: list[dict[str, Any]] = []
            seen_m_sigs: set[str] = set()
            for cand_m in api_emitted_member_acts + outbox_items + parsed_member_acts:
                msig = json.dumps(cand_m, ensure_ascii=False, sort_keys=True)
                if msig not in seen_m_sigs:
                    seen_m_sigs.add(msig)
                    actions.append(cand_m)
            was_interrupted = bool(res.get("interrupted")) or (reply_msg["id"] in self._interrupted_msg_ids)

            # 1-shot inline repair if model wrote an explicit `unitable-action / unitable-ui` block with invalid JSON (`R09` Appendix A #6)
            if action_parse_errors and not actions and not was_interrupted and sw["kind"] in NATIVE_RUNNER_KINDS:
                try:
                    repair_prompt = render_prompt(
                        "action_json_repair",
                        {"parse_error": action_parse_errors[0]},
                        db=self.db,
                    )
                    rep_res = await self._execute_member_llm_call(
                        group=grp,
                        member=member,
                        sw=sw,
                        prompt_text=repair_prompt,
                        turn_type="action_repair",
                        msg_no_ref=reply_msg["msg_no"],
                        effective_cwd=effective_folder,
                        denied_subpaths=denied_paths,
                        effective_perm_override="read",
                    )
                    _, rep_acts, _ = extract_unitable_actions_detailed(rep_res.get("text", ""))
                    if rep_acts:
                        actions = rep_acts
                        action_parse_errors = []
                except Exception:
                    pass

            # Followup wakeup closing check (`R09-v2.3` Topic E & `S09-v0.3`, #14): ensure `resolve_followup` is called!
            if followup_id and not was_interrupted:
                closing = check_followup_closing_action(actions, followup_id)
                if not closing and sw["kind"] in NATIVE_RUNNER_KINDS:
                    try:
                        close_prompt = render_prompt(
                            "followup_resolve_nudge",
                            {"followup_id": followup_id},
                            db=self.db,
                        )
                        cl_res = await self._execute_member_llm_call(
                            group=grp,
                            member=member,
                            sw=sw,
                            prompt_text=close_prompt,
                            turn_type="followup_closing",
                            msg_no_ref=reply_msg["msg_no"],
                            effective_cwd=effective_folder,
                            effective_perm_override="read",
                        )
                        _, cl_acts, _ = extract_unitable_actions_detailed(cl_res.get("text", ""))
                        actions.extend(cl_acts)
                        closing = check_followup_closing_action(actions, followup_id)
                    except Exception:
                        closing = None
                if not closing:
                    actions.append(
                        {
                            "type": "resolve_followup",
                            "followupId": followup_id,
                            "action": "alert_user",
                            "summary": (clean_out or "持续跟进回查已触发，请查看本条检查说明")[:120],
                        }
                    )

            if is_isolated_writer:
                after_iso = self.workspace.capture_workspace_state(effective_folder)
                changed_rel_paths = [
                    f"{rp}（独立副本待合并）"
                    for rp in sorted(set(before_files.keys()) | set(after_iso.keys()))
                    if (before_files.get(rp) or (0, None))[1] != (after_iso.get(rp) or (0, None))[1]
                ]
                if changed_rel_paths:
                    self.db.log_privacy_access(effective_folder, sw["id"], sw["name"], "write")
            else:
                changed_snaps = self.workspace.record_turn_changes(
                    group_id=group_id,
                    folder_path=grp["folder_path"],
                    before_state=before_files,
                    member_id=member["id"],
                    member_name=member["name"],
                    msg_no=reply_msg["msg_no"],
                )
                changed_rel_paths = [s["rel_path"] for s in changed_snaps]
                output_files = [str(p).strip() for p in (res.get("output_files") or []) if str(p).strip()]
                for out_p in output_files:
                    if out_p not in changed_rel_paths:
                        changed_rel_paths.append(out_p)
                if changed_rel_paths:
                    self.db.log_privacy_access(grp["folder_path"], sw["id"], sw["name"], "write")
                    self.workspace.mark_member_read_files(member_id, changed_rel_paths)

            if clean_out and ("connection reset by peer" in clean_out or "read tcp " in clean_out or "⚠ API error" in clean_out):
                self.db.log_diagnostic(f"{member['name']} 上游网络波动", clean_out[:300], level="warn", sw_id=member["sw_id"], group_id=group_id, member_id=member_id)
                clean_out = re.sub(r"⚠\s*API error[^\n]*\n?", "", clean_out).strip() or "（本轮上游模型网络连接短暂波动中断，可再发一次重试，详细原因已记入设置-连接诊断）"

            was_timed_out = bool(res.get("timed_out"))
            if was_timed_out:
                _m_diag = res.get("diag_info") or {}
                _m_stderr = " | ".join(str(x) for x in (_m_diag.get("stderr_tail") or [])[-4:])
                self.db.log_diagnostic(
                    f"{member['name']}（{sw['name']}）本轮超时停止",
                    f"模型={member.get('model', '')}；最后动作={_m_diag.get('last_activity_label') or '无'}；"
                    f"读文件={_m_diag.get('read_files_count', 0)}次({_m_diag.get('read_bytes_total', 0)}B)；"
                    f"思考字数={_m_diag.get('thought_chars', 0)}；stderr={_m_stderr or '无'}",
                    level="warn",
                    sw_id=member["sw_id"],
                    group_id=group_id,
                    member_id=member_id,
                )
            body_text = clean_out or raw_out
            auto_reset_dead_session = False
            if was_timed_out and not clean_out.strip() and not changed_rel_paths:
                streak = self._empty_timeout_streak.get(member_id, 0) + 1
                self._empty_timeout_streak[member_id] = streak
                if streak >= 2:
                    auto_reset_dead_session = True
                    self._empty_timeout_streak[member_id] = 0
            elif clean_out.strip() or changed_rel_paths or actions:
                self._empty_timeout_streak[member_id] = 0

            if was_timed_out and body_text:
                body_text += "\n\n（提示：本轮超过空闲等待上限，以上为已输出内容，可继续点名让它接着做）"
            elif not body_text:
                if actions and any((a.get("type") or a.get("card_kind")) in UI_WIDGET_TYPES for a in actions):
                    body_text = "请确认下方交互卡片："
                elif was_interrupted:
                    body_text = "（已停止输出）"
                elif was_timed_out:
                    body_text = "（本轮长时间未收到新响应已超时停止，尚未生成正文；可把任务拆细后让它继续）"
                elif changed_rel_paths:
                    body_text = f"（已完成文件修改：{', '.join(changed_rel_paths[:5])}）"
                else:
                    body_text = "（本轮未输出文字说明）"

            done_exec_meta = dict(res.get("exec_meta") or {})
            done_exec_meta["active"] = False
            done_exec_meta["model_effort"] = member.get("effort") or ""

            # Collect any Skills read on demand during this turn (`S19-v0.1` Ch 2 — lightweight trace in process fold bar)
            loaded_skill_refs: list[str] = list(res.get("loaded_skills") or [])
            read_skills_file = pathlib.Path(effective_folder) / ".unitable" / "toolkit" / ".read_skills.jsonl"
            if read_skills_file.exists():
                try:
                    for rln in read_skills_file.read_text(encoding="utf-8", errors="replace").splitlines():
                        if rln.strip():
                            robj = json.loads(rln)
                            if robj.get("skill"):
                                loaded_skill_refs.append(str(robj["skill"]))
                    read_skills_file.unlink(missing_ok=True)
                except Exception:
                    pass
            if loaded_skill_refs:
                skill_by_key = {}
                for dsk in discovered_skills:
                    skill_by_key[str(dsk.get("id") or "").lower()] = dsk
                    skill_by_key[str(dsk.get("name") or "").lower()] = dsk
                resolved_loaded: list[dict[str, str]] = []
                usage_keys: list[str] = []
                seen_sk_names: set[str] = set()
                for sref in loaded_skill_refs:
                    k_low = str(sref).strip().lower()
                    matched_sk = skill_by_key.get(k_low)
                    sname = str(matched_sk["name"]) if matched_sk else str(sref).strip()
                    stitle = str(matched_sk.get("title") or sname) if matched_sk else sname
                    if sname and sname not in seen_sk_names:
                        seen_sk_names.add(sname)
                        resolved_loaded.append({"name": sname, "title": stitle})
                        usage_keys.append(sname)
                        if matched_sk and matched_sk.get("id"):
                            usage_keys.append(str(matched_sk["id"]))
                if resolved_loaded:
                    done_exec_meta["loaded_skills"] = resolved_loaded
                    self.db.increment_skill_usage(usage_keys)
            final_msg = self.db.update_message(
                reply_msg["id"],
                {
                    "text": body_text,
                    "thought_text": res.get("thought", ""),
                    "files": changed_rel_paths,
                    "exec_meta": done_exec_meta,
                    "interrupted": was_interrupted or was_timed_out,
                },
            )
            fresh_sid = res.get("ext_session_id") or (self.db.get_member(member_id) or member).get("ext_session_id", "")
            # Stateless runners (`openai_api` / `custom_cli`) have no persistent downstream session ID (`fresh_sid == ""`).
            # Do NOT persist `synced_context` when `fresh_sid` is empty, otherwise Turn 2+ drops role/goal/rules/consensus!
            if fresh_sid:
                saved_sync = dict(pkg["new_synced_context"])
                saved_sync["_ext_sid"] = fresh_sid
            else:
                saved_sync = {}
            if auto_reset_dead_session:
                self.registry.close_runner(f"member:{member_id}")
                fresh_sid = ""
                saved_sync = {}
            self.db.update_member(
                member_id,
                {
                    "state": "idle",
                    "action_text": "会话已重置" if auto_reset_dead_session else "空闲",
                    "ext_session_id": fresh_sid,
                    "last_seen_msg_no": max(pkg["new_last_seen_msg_no"], reply_msg["msg_no"]),
                    "last_sent_consensus_hash": pkg["consensus_hash"],
                    "synced_context": saved_sync,
                },
            )
            if auto_reset_dead_session:
                reset_notice = self.db.add_message(
                    {
                        "group_id": group_id,
                        "sender_id": "system",
                        "sender_name": "连接自愈",
                        "kind": "notice",
                        "text": f"检测到 {member['name']} 连续两轮无响应超时（旧会话可能被外部窗口占用或卡住），已自动重置其底层会话；下次点名将开启干净新会话并自动补齐上下文。",
                        "card": {
                            "card_kind": "notice",
                            "level": "warn",
                            "summary": f"已自动重置 {member['name']} 卡住的旧会话（下次发消息自动启用新会话）",
                            "detail": "如曾在原软件终端手动打开过该会话，请先在终端按两次 Ctrl+D 退出以免抢占连接锁。",
                        },
                    }
                )
                self._append_and_emit_message(grp, reset_notice)
            if final_msg and not was_interrupted:
                self.workspace.append_public_log(
                    grp["folder_path"],
                    grp["name"],
                    final_msg["msg_no"],
                    final_msg["sender_name"],
                    final_msg["sender_role"],
                    final_msg["time_str"],
                    final_msg["text"],
                )
                # Archive turn to `.unitable/sessions/<member>-<sid>.md` (`R09-v2.3` Topic A)
                try:
                    archive_member_turn_to_workspace(
                        folder_path=grp["folder_path"],
                        member_name=member["name"],
                        ext_session_id=fresh_sid or "local",
                        msg_no=final_msg["msg_no"],
                        prompt_text=pkg["full_prompt"],
                        response_text=final_msg["text"],
                        model_used=member.get("model", ""),
                    )
                except Exception:
                    pass
                # Auto-register modified files as deliverables (`self_checked`) if not yet tracked
                if changed_rel_paths:
                    cur_g = self.db.get_group(group_id) or grp
                    dlvs = list(cur_g.get("deliverables") or [])
                    by_rel = {d.get("rel_path"): d for d in dlvs if d.get("rel_path")}
                    for rp_raw in changed_rel_paths[:6]:
                        rp_clean = rp_raw.split("（")[0].strip()
                        if rp_clean in by_rel:
                            by_rel[rp_clean]["author"] = member["name"]
                            by_rel[rp_clean]["msg_no"] = final_msg["msg_no"]
                            if by_rel[rp_clean].get("trust_status") not in ("verified", "accepted"):
                                by_rel[rp_clean]["trust_status"] = "self_checked"
                            by_rel[rp_clean]["updated_at"] = now_hm()
                        else:
                            dlvs.append(
                                {
                                    "id": f"dlv-{uuid.uuid4().hex[:6]}",
                                    "title": pathlib.Path(rp_clean).name,
                                    "rel_path": rp_clean,
                                    "author": member["name"],
                                    "msg_no": final_msg["msg_no"],
                                    "trust_status": "self_checked",
                                    "verifier": "",
                                    "note": f"由 {member['name']} 在 #{final_msg['msg_no']} 修改生成",
                                    "updated_at": now_hm(),
                                }
                            )
                    grp = self.db.update_group(group_id, {"deliverables": dlvs}) or grp

                # Platform no longer forces rollover by a fixed char threshold (`should_auto_relay_session`):
                # each downstream model decides when to emit `handoff_fresh_session` based on its own window,
                # or the user triggers a manual rollover from the member menu.

            self.emit("message_updated", {"group_id": group_id, "message": final_msg})
            if changed_rel_paths:
                self.emit("files_updated", {"group_id": group_id, "files": self.workspace.list_workspace_files_and_tree(group_id)})

            if not was_interrupted and final_msg:
                if role_kind in ("owner", "pm"):
                    await self._handle_owner_actions(group_id, member, final_msg, actions, direct_from_user=direct_from_user)
                elif role_kind == "worker":
                    worker_allowed_types = {
                        "propose_plan_step",
                        "plan_upsert_items",
                        "plan_adjust",
                        "plan_backlog_add",
                        "schedule_followup",
                        "resolve_followup",
                        "declare_deliverables",
                        "handoff_fresh_session",
                        "wechat_send_message",
                        "create_snapshot",
                        "record_memory",
                        "contact_user",
                        "request_permission_change",
                    }
                    worker_allowed_acts = [
                        a
                        for a in actions
                        if (a.get("type") in worker_allowed_types or (a.get("type") or a.get("card_kind")) in UI_WIDGET_TYPES)
                    ]
                    blocked_add_acts = [a for a in actions if a.get("type") == "propose_add_member"]
                    if blocked_add_acts:
                        self.db.log_diagnostic(
                            f"已拦截非群主成员 {member['name']} 的加人动作",
                            "按平台规则，只有群主角色可以往协作组内拉新成员。",
                            level="warn",
                            group_id=group_id,
                            member_id=member["id"],
                        )
                    if worker_allowed_acts:
                        await self._handle_owner_actions(group_id, member, final_msg, worker_allowed_acts, direct_from_user=direct_from_user)
                    if not auto_reset_dead_session:
                        await self._after_worker_finished(group_id, member, final_msg)

                perm_denials = list(res.get("permission_denials") or [])
                if perm_denials and not any(a.get("type") == "request_permission_change" for a in actions):
                    await self._handle_permission_denial_escalation(
                        group=grp,
                        member=member,
                        denials=perm_denials,
                        user_msg_ids=user_msg_ids,
                        direct_texts=direct_texts,
                    )

        except asyncio.CancelledError:
            self.db.update_member(member_id, {"state": "idle", "action_text": "已停止"})
            active_id = self._active_msg_by_member.get(member_id)
            if active_id:
                cur_m = self.db.get_message(active_id)
                if cur_m:
                    c_meta = dict(cur_m.get("exec_meta") or {})
                    c_meta["active"] = False
                    if c_meta.get("started_at"):
                        c_meta["elapsed_secs"] = round(max(0.1, time.time() - float(c_meta["started_at"])), 1)
                    upd_c = self.db.update_message(
                        active_id,
                        {
                            "text": cur_m.get("text") or "（已停止本轮执行；可点下方「重新执行本轮」继续）",
                            "interrupted": True,
                            "exec_meta": c_meta,
                        },
                    )
                    self.emit("message_updated", {"group_id": group_id, "message": upd_c})
        except Exception as exc:
            err_str = str(exc)
            self._record_software_quota_error(member["sw_id"], err_str, group_id=group_id, member_id=member_id)
            self.db.log_diagnostic(f"{member['name']} 调用出错", err_str, level="error", sw_id=member["sw_id"], group_id=group_id, member_id=member_id)
            await self._handle_member_turn_error(group_id, member, err_str, self._active_msg_by_member.get(member_id))
        finally:
            self._active_disk_write_members.discard(member_id)
            if self._active_msg_by_member.get(member_id) == locals().get("reply_msg", {}).get("id"):
                self._active_msg_by_member.pop(member_id, None)
            if needs_write_lock:
                self.workspace.release_write_lock(grp["folder_path"], member_id)
            # Automatically revert any single-turn temporary permissions granted for this turn
            reverted_notes: list[str] = []
            if active_temp_perm:
                from_lbl = str(active_temp_perm.get("from_label") or active_temp_perm.get("from_value") or "原权限")
                reverted_notes.append(f"成员「{member['name']}」的本次临时权限已自动收回，恢复为「{from_lbl}」")
            if active_temp_dc and self.user_comm:
                self.user_comm.revoke_temp_direct_contact(member_id)
                reverted_notes.append(f"成员「{member['name']}」的本次临时直联权限已自动收回")
            if active_temp_ext and self.external_tools:
                ext_cid = str(active_temp_ext.get("connector_id") or "wechat_openclaw")
                if ext_cid == "wechat_openclaw":
                    self.external_tools.revoke_temp_scope_authorization(group_id)
                    reverted_notes.append("本协作组的本次临时微信通道授权已自动收回")
                else:
                    self.external_tools.web_tools.revoke_temp_web_tool_authorization(group_id, ext_cid)
                    reverted_notes.append(f"本协作组的本次临时外部网页工具（{ext_cid}）授权已自动收回")
            if reverted_notes:
                rev_txt = "；".join(reverted_notes) + "。"
                grp_rev = self.db.get_group(group_id) or grp
                rev_msg = self.db.add_message(
                    {
                        "group_id": group_id,
                        "sender_id": "system",
                        "sender_name": "临时权限收回",
                        "kind": "notice",
                        "text": rev_txt,
                        "card": {"card_kind": "notice", "level": "info", "summary": rev_txt, "detail": ""},
                    }
                )
                self._append_and_emit_message(grp_rev, rev_msg)
            self.recompute_group_status(group_id)
            # Drain next queued item for this member + any group-waiting staged items (`D-43` sequential FIFO!)
            asyncio.create_task(self._drain_after_turn_finished(group_id, member_id))

    async def _drain_after_turn_finished(self, group_id: str, finished_member_id: str) -> None:
        await self._drain_member_queue(group_id, finished_member_id)
        grp = self.db.get_group(group_id)
        if not grp or grp.get("all_paused"):
            return

        # Replay any deferred worker completions that finished while Owner/PM was handling user interjection (`S03-v1.3` Ch 3 #2/#3)
        fin_m = self.db.get_member(finished_member_id)
        if (
            fin_m
            and (fin_m.get("is_owner") or fin_m.get("role_kind") == "pm")
            and not self._is_member_busy_now(group_id, fin_m)
            and not (finished_member_id in self._member_tasks and not self._member_tasks[finished_member_id].done())
            and not grp.get("auto_paused_for_user")
            and self._deferred_worker_completions.get(group_id)
        ):
            recent_msgs = self.db.list_messages(group_id)[-3:]
            if not any(rm.get("needs_me") for rm in recent_msgs):
                deferred = self._deferred_worker_completions.pop(group_id, [])
                valid_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
                seen_mids: set[str] = set()
                for w_id, w_msg_id in deferred:
                    if w_msg_id in seen_mids:
                        continue
                    seen_mids.add(w_msg_id)
                    w_obj = self.db.get_member(w_id)
                    w_msg = self.db.get_message(w_msg_id)
                    if w_obj and w_msg and not w_msg.get("interrupted") and not w_msg.get("needs_me"):
                        valid_pairs.append((w_obj, w_msg))
                if len(valid_pairs) == 1:
                    await self._after_worker_finished(group_id, valid_pairs[0][0], valid_pairs[0][1])
                elif len(valid_pairs) > 1 and grp.get("dispatch_mode") in ("plan", "decide", "full"):
                    summary_refs = ", ".join(f"`{w['name']}` (#{wm['msg_no']})" for w, wm in valid_pairs)
                    wakeup_txt = (
                        f"Members {summary_refs} finished their turns while you were responding to the user. "
                        "Audit each completed turn against the active plan steps and concrete evidence before updating plan status (`update_plan` with `evidenceMsgNo`) or advancing the next step."
                    )
                    pm_m = next((m for m in (grp.get("members") or []) if m.get("role_kind") == "pm" and not m.get("is_owner")), None)
                    if pm_m and pm_m.get("state") == "idle":
                        t_pm = asyncio.create_task(self._trigger_coordinator_followup(group_id, pm_m["id"], wakeup_txt))
                        self._member_tasks[pm_m["id"]] = t_pm
                    else:
                        owner_m = next((m for m in (grp.get("members") or []) if m.get("is_owner")), None)
                        if owner_m and owner_m.get("state") == "idle":
                            t_ow = asyncio.create_task(self._trigger_owner_followup(group_id, wakeup_txt))
                            self._member_tasks[owner_m["id"]] = t_ow

        grp = self.db.get_group(group_id)
        if not grp or grp.get("all_paused"):
            return
        any_busy = any(self._is_member_busy_now(group_id, m) for m in grp.get("members") or [])
        if any_busy:
            return
        for m in grp.get("members") or []:
            if m["id"] != finished_member_id and m.get("queue"):
                asyncio.create_task(self._drain_member_queue(group_id, m["id"]))

    async def _drain_member_queue(self, group_id: str, member_id: str) -> None:
        await asyncio.sleep(0.08)
        grp = self.db.get_group(group_id)
        m = self.db.get_member(member_id)
        if not grp or not m or grp.get("all_paused"):
            return
        if m.get("state") in ("running", "waiting_write", "waiting_approval", "paused", "disconnected") or (
            member_id in self._member_tasks and not self._member_tasks[member_id].done()
        ):
            return
        q_list = list(m.get("queue") or [])
        if not q_list:
            return
        sw = self.db.get_software(m["sw_id"])
        if not sw or sw["status"] != "connected":
            return

        head_q = q_list[0]
        if head_q.get("wait_group_busy"):
            still_other_busy = any(
                om["id"] != member_id and om.get("state") in ("running", "waiting_write", "waiting_approval")
                for om in (grp.get("members") or [])
            )
            if still_other_busy:
                return

        # Pop ONLY the first queued instruction so items execute sequentially one-by-one (`D-43`)!
        next_q = q_list.pop(0)
        self.db.update_member(member_id, {"queue": q_list})

        if next_q.get("staged") or not next_q.get("user_msg_id"):
            user_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": "user",
                    "sender_name": "我",
                    "kind": "chat",
                    "text": next_q.get("text") or "",
                    "quote": next_q.get("quote"),
                    "annotations": next_q.get("annotations") or [],
                    "files": next_q.get("files") or [],
                    "delivery": {
                        m["name"]: {
                            "member_id": m["id"],
                            "status": "delivered",
                            "label": f"{m['name']} 已按排队顺序送达",
                        }
                    },
                    "actual_payloads": {},
                }
            )
            self._append_and_emit_message(grp, user_msg)
            msg_ids = [user_msg["id"]]
        else:
            uid = next_q["user_msg_id"]
            um = self.db.get_message(uid)
            if um:
                dlv = dict(um.get("delivery") or {})
                if m["name"] in dlv:
                    dlv[m["name"]]["status"] = "delivered"
                    dlv[m["name"]]["label"] = f"{m['name']} 已送达"
                upd = self.db.update_message(uid, {"delivery": dlv})
                self.emit("message_updated", {"group_id": group_id, "message": upd})
            msg_ids = [uid]

        self.recompute_group_status(group_id)
        t = asyncio.create_task(
            self._run_member_turn_pipeline(
                group_id=group_id,
                member_id=member_id,
                user_msg_ids=msg_ids,
                direct_texts=[next_q.get("text") or ""],
                quote_obj=next_q.get("quote"),
                annotations=next_q.get("annotations") or [],
                attached_files=next_q.get("files") or [],
                forwarded_msg_nos=sorted(set(next_q.get("forwarded_msg_nos") or [])),
                brief=next_q.get("brief"),
                direct_from_user=not bool(next_q.get("from_owner")),
            )
        )
        self._member_tasks[member_id] = t

    async def _execute_tracked_turn(
        self,
        *,
        runner_key: str,
        sw: dict[str, Any],
        target_cwd: str,
        prompt_text: str,
        model: str,
        effort: str,
        effective_perm: str,
        danger_patterns: list[str],
        get_ext_session_id: Callable[[], str],
        on_session_id: Callable[[str], None] | None = None,
        on_progress_meta: Callable[[dict[str, Any], bool], None] | None = None,
        on_short_action: Callable[[str, bool], None] | None = None,
        on_delta_emit: Callable[[str], None] | None = None,
        on_thought_emit: Callable[[str], None] | None = None,
        on_read_file: Callable[[str], None] | None = None,
        on_approval: Callable[[dict[str, Any]], asyncio.Future[dict[str, Any]]] | None = None,
        on_disk_files_changed: Callable[[], None] | None = None,
        is_waiting_approval: Callable[[], bool] | None = None,
        is_user_interrupted: Callable[[], bool] | None = None,
        image_attachments: list[dict[str, str]] | None = None,
        on_session_recreated: Callable[[], str] | None = None,
        denied_subpaths: list[str] | None = None,
        api_system_prompt: str = "",
        api_history: list[dict[str, Any]] | None = None,
        api_scope: PlatformScope | None = None,
        timeout: float = 150.0,
        max_auto_reconnects: int = 2,
        enable_health_watcher: bool = True,
    ) -> dict[str, Any]:
        """
        Shared live-tracked runner turn executor (`S03-v1.2` Ch 6):
        Reused by BOTH collaboration group members and Global Butler for unified progress steps,
        thought streaming, 10s dual-layer liveness probing, and up to 2x clean auto-reconnect.
        """
        acc_text: list[str] = []
        started_at = time.time()
        last_signal_at = started_at
        disk_signal_at = 0.0
        thought_chars = 0
        steps: list[dict[str, str]] = [{"time": time.strftime("%H:%M:%S"), "label": "已整理上下文并送达本机软件"}]
        cur_phase = "已送达本机软件，等待响应…"
        health_info: dict[str, Any] = {}
        auto_reconnect_requested = False
        auto_reconnect_count = 0
        last_db_write_ts = 0.0
        sent_delta_step = False

        def _build_meta(*, active: bool = True) -> dict[str, Any]:
            meta_obj: dict[str, Any] = {
                "active": active,
                "started_at": round(started_at, 2),
                "last_signal_at": round(last_signal_at, 2),
                "elapsed_secs": round(max(0.1, time.time() - started_at), 1),
                "thought_chars": thought_chars,
                "phase": cur_phase,
                "steps": list(steps[-12:]),
            }
            if health_info:
                meta_obj["health"] = dict(health_info)
            return meta_obj

        def _push_progress(label: str, short_txt: str = "", *, add_step: bool = True, force: bool = False) -> None:
            nonlocal last_signal_at, cur_phase, last_db_write_ts
            now_ts = time.time()
            last_signal_at = now_ts
            if label:
                cur_phase = label
            if add_step and label:
                if not steps or steps[-1].get("label") != label:
                    steps.append({"time": time.strftime("%H:%M:%S"), "label": label})
                    if len(steps) > 12:
                        del steps[:-12]
            if short_txt and on_short_action:
                on_short_action(short_txt, force)
            if on_progress_meta:
                meta = _build_meta(active=True)
                should_write = force or (now_ts - last_db_write_ts >= 0.8)
                if should_write:
                    last_db_write_ts = now_ts
                on_progress_meta(meta, should_write)

        def _on_activity(info: dict[str, Any]) -> None:
            lbl = (info.get("label") or "").strip()
            short_t = (info.get("short") or "").strip()
            if lbl:
                _push_progress(lbl, short_t, add_step=True, force=True)

        def _on_delta(d: str) -> None:
            nonlocal sent_delta_step, last_signal_at
            acc_text.append(d)
            last_signal_at = time.time()
            if on_delta_emit:
                on_delta_emit(d)
            if not sent_delta_step:
                sent_delta_step = True
                _push_progress("正在输出回复正文…", "正在输出正文", add_step=True, force=True)

        def _on_thought(td: str) -> None:
            nonlocal thought_chars, last_signal_at
            first_th = thought_chars == 0
            thought_chars += len(td or "")
            last_signal_at = time.time()
            if on_thought_emit:
                on_thought_emit(td)
            _push_progress(
                f"正在思考推演实现细节（已生成 {thought_chars} 字）",
                "思考推演…",
                add_step=first_th,
                force=first_th,
            )

        watcher_task: asyncio.Task[None] | None = None
        if on_disk_files_changed and target_cwd:
            async def _disk_watcher() -> None:
                nonlocal disk_signal_at
                loop = asyncio.get_running_loop()
                try:
                    prev_state = await loop.run_in_executor(None, self.workspace.capture_workspace_state, target_cwd)
                except Exception:
                    prev_state = {}
                while True:
                    await asyncio.sleep(2.5)
                    try:
                        cur_state = await loop.run_in_executor(None, self.workspace.capture_workspace_state, target_cwd)
                    except Exception:
                        continue
                    diff_files: list[tuple[str, int, str]] = []
                    for rel_p, (mt, content) in cur_state.items():
                        if rel_p.startswith(".unitable/"):
                            continue
                        old_item = prev_state.get(rel_p)
                        if old_item is None:
                            diff_files.append((rel_p, len(content.splitlines()) or 1, "新建"))
                        elif old_item[1] != content:
                            diff_files.append((rel_p, len(content.splitlines()) or 1, "写入"))
                    prev_state = cur_state
                    if diff_files:
                        disk_signal_at = time.time()
                        first_rel, line_cnt, verb = diff_files[0]
                        extra = f" 等 {len(diff_files)} 个文件" if len(diff_files) > 1 else ""
                        _push_progress(
                            f"刚刚{verb}文件：{first_rel}{extra}（当前 {line_cnt} 行）",
                            f"{verb} {pathlib.Path(first_rel).name[:10]}",
                            add_step=True,
                            force=True,
                        )
                        try:
                            on_disk_files_changed()
                        except Exception:
                            pass

            watcher_task = asyncio.create_task(_disk_watcher())

        health_task: asyncio.Task[None] | None = None
        if enable_health_watcher and on_progress_meta and sw["kind"] in MANAGED_RUNNER_KINDS:
            async def _health_watcher() -> None:
                nonlocal health_info, auto_reconnect_requested, last_db_write_ts
                loop = asyncio.get_running_loop()
                last_probe_ts = 0.0
                while True:
                    await asyncio.sleep(4.0)
                    now_h = time.time()
                    silent_for = now_h - max(last_signal_at, disk_signal_at)
                    if silent_for < 14.0 or (now_h - last_probe_ts) < 10.0:
                        continue
                    if is_waiting_approval and is_waiting_approval():
                        continue
                    if is_user_interrupted and is_user_interrupted():
                        continue
                    last_probe_ts = now_h
                    cur_sid = get_ext_session_id()
                    try:
                        probe = await loop.run_in_executor(
                            None, self.registry.inspect_runner_liveness, runner_key, cur_sid
                        )
                    except Exception:
                        probe = None
                    if not probe:
                        continue
                    health_info = {
                        **probe,
                        "checked_at": round(now_h, 2),
                        "checked_hm": time.strftime("%H:%M:%S"),
                    }
                    meta_h = _build_meta(active=True)
                    last_db_write_ts = now_h
                    on_progress_meta(meta_h, True)

                    p_status = str(probe.get("status") or "").strip().lower()
                    fast_fail_statuses = {"upstream_error", "upstream_retry_stalled", "dead_socket", "process_exited"}
                    # Normalize liveness across core runners (`healthy`) and CDP/PTY/Web runners (`runner_alive`).
                    # On Windows or systems without `lsof`, `no_lsof` / `unsupported_platform` / `unknown` MUST NOT trigger false kills!
                    if "healthy" in probe:
                        probe_healthy = bool(probe.get("healthy"))
                    elif "runner_alive" in probe:
                        probe_healthy = bool(probe.get("runner_alive"))
                    else:
                        probe_healthy = True
                    non_fatal_probe_statuses = {"no_lsof", "unsupported_platform", "unknown", "healthy", "ok", "running"}
                    confirmed_unhealthy = (
                        (not probe_healthy)
                        and (p_status in fast_fail_statuses or p_status not in non_fatal_probe_statuses)
                        and bool(probe.get("recoverable"))
                    )
                    min_silent_reconnect = 16.0 if p_status in fast_fail_statuses else 28.0
                    has_meaningful_text = bool("".join(acc_text).strip())
                    if (
                        confirmed_unhealthy
                        and silent_for >= min_silent_reconnect
                        and disk_signal_at == 0.0
                        and not has_meaningful_text
                        and auto_reconnect_count < max_auto_reconnects
                        and not auto_reconnect_requested
                        and not (is_user_interrupted and is_user_interrupted())
                    ):
                        auto_reconnect_requested = True
                        self.registry.interrupt_runner(runner_key)
                        self.registry.close_runner(runner_key)

            health_task = asyncio.create_task(_health_watcher())

        res: dict[str, Any] = {}
        import sys as _sys

        max_rl_retries = int(getattr(self, "max_rate_limit_retries", 3))
        default_rl_delay = 0.05 if "unittest" in _sys.modules else 30.0
        rl_delay_sec = float(getattr(self, "rate_limit_retry_delay_sec", default_rl_delay))
        rl_attempt = 0

        def _is_transient_rate_limit(err_obj: Exception) -> bool:
            low_e = str(err_obj).lower()
            if any(p in low_e for p in ("insufficient_quota", "quota exceeded", "billing", "余额不足", "额度不足", "额度已用尽")):
                return False
            return any(t in low_e for t in ("429", "rate limit", "rate_limit", "too many requests"))

        def _maybe_mark_software_disconnected(err_obj: Exception) -> None:
            if is_user_interrupted and is_user_interrupted():
                return
            raw_msg = str(err_obj or "").strip()
            low_e = raw_msg.lower()
            if not raw_msg:
                return
            auth_hits = (
                "401", "403", "unauthorized", "unauthenticated", "authentication",
                "invalid_api_key", "invalid api key", "not logged in", "login required",
                "session expired", "token expired", "re-authenticate", "reauthenticate",
                "auth_required", "needs_login", "需要登录", "未登录", "登录已失效",
                "登录失效", "密钥无效", "鉴权失败", "认证失败",
            )
            shutdown_hits = ("no longer supported", "个人账号通道已停服")
            local_down_hits = (
                "no such file or directory", "cannot find the file", "未找到可执行",
                "调试端口", "connection refused", "econnrefused",
            )
            sw_kind = str(sw.get("kind") or "")
            is_shutdown = any(tok in low_e for tok in shutdown_hits)
            is_auth = any(tok in low_e for tok in auth_hits)
            is_local_down = (
                sw_kind in ("desktop_cdp", "web_browser")
                or str((sw.get("extra") or {}).get("base_url") or "").startswith(("http://127.0.0.1", "http://localhost"))
            ) and any(tok in low_e for tok in local_down_hits)
            if not (is_shutdown or is_auth or is_local_down):
                return
            next_status = "unavailable" if is_shutdown else "needs_login"
            if is_shutdown:
                reason = "账号通道已停服，请更换其他软件或在设置中填入开发者密钥"
            elif is_local_down:
                reason = f"本地软件或调试端口未响应（{raw_msg[:56]}）"
            else:
                reason = f"登录或密钥已失效，请重新登录（{raw_msg[:56]}）"
            updated_sw = self.registry.mark_software_disconnected(sw["id"], reason, status=next_status)
            if updated_sw:
                self._emit_software_with_members(sw["id"])
                self.emit(
                    "software_disconnected",
                    {
                        "disconnected": [
                            {
                                "id": sw["id"],
                                "name": updated_sw.get("name") or sw.get("name") or sw["id"],
                                "status": next_status,
                                "reason": reason,
                            }
                        ],
                        "summary": f"{updated_sw.get('name') or sw['id']} 已掉线：{reason}",
                    },
                )

        try:
            if sw["kind"] in MANAGED_RUNNER_KINDS:
                while True:
                    auto_reconnect_requested = False
                    try:
                        runner = self.registry.get_or_create_runner(runner_key, sw, target_cwd)
                        res = await runner.run_turn(
                            prompt_text=prompt_text,
                            ext_session_id=get_ext_session_id(),
                            model=model,
                            effort=effort,
                            effective_perm=effective_perm,
                            danger_patterns=danger_patterns,
                            on_delta=_on_delta,
                            on_thought=_on_thought,
                            on_read_file=on_read_file if sw["kind"] in ("acp", "claude_code") else None,
                            on_approval=on_approval,
                            on_activity=_on_activity,
                            external_activity_ts=lambda: disk_signal_at,
                            image_attachments=image_attachments,
                            on_session_id=on_session_id,
                            on_session_recreated=on_session_recreated,
                            denied_subpaths=denied_subpaths,
                            timeout=timeout,
                        )
                    except Exception as run_exc:
                        if auto_reconnect_requested and auto_reconnect_count < max_auto_reconnects and not (is_user_interrupted and is_user_interrupted()):
                            res = {"interrupted": True, "text": ""}
                        elif _is_transient_rate_limit(run_exc) and rl_attempt < max_rl_retries and not (is_user_interrupted and is_user_interrupted()):
                            rl_attempt += 1
                            _push_progress(
                                f"遇到接口请求频率限制（429），等待 {rl_delay_sec:g} 秒后自动重试（{rl_attempt}/{max_rl_retries}）…",
                                f"限流重试 {rl_attempt}/{max_rl_retries}",
                                add_step=True,
                                force=True,
                            )
                            await asyncio.sleep(rl_delay_sec)
                            continue
                        else:
                            _maybe_mark_software_disconnected(run_exc)
                            raise

                    if (
                        auto_reconnect_requested
                        and auto_reconnect_count < max_auto_reconnects
                        and not (is_user_interrupted and is_user_interrupted())
                    ):
                        auto_reconnect_count += 1
                        auto_reconnect_requested = False
                        health_info = {}
                        last_signal_at = time.time()
                        _push_progress(
                            f"检测到连接无响应，已自动建立干净连接重试（{auto_reconnect_count}/{max_auto_reconnects}）…",
                            "自动重连中…",
                            add_step=True,
                            force=True,
                        )
                        continue
                    break
            else:
                api_tools: list[dict[str, Any]] | None = None
                api_tool_exec: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None
                if sw.get("kind") == "openai_api" and api_scope is not None and self.tool_gateway is not None:
                    api_tools = self.tool_gateway.list_tools_for_scope(api_scope)
                    _scope_ref = api_scope
                    api_tool_exec = lambda t_name, t_args: self.tool_gateway.call_tool(_scope_ref, t_name, t_args)  # type: ignore[union-attr]
                while True:
                    try:
                        res = await self.registry.run_custom_software_turn(
                            sw=sw,
                            prompt_text=prompt_text,
                            model=model,
                            cwd=target_cwd,
                            runner_key=runner_key,
                            effort=effort,
                            system_prompt=api_system_prompt,
                            history_messages=api_history,
                            image_attachments=image_attachments,
                            tools=api_tools,
                            tool_executor=api_tool_exec,
                            on_delta=_on_delta,
                            on_thought=_on_thought,
                            on_tool_step=lambda lbl: _push_progress(lbl, lbl, add_step=True, force=True),
                            is_interrupted=is_user_interrupted,
                            timeout=timeout,
                        )
                        break
                    except Exception as api_exc:
                        if _is_transient_rate_limit(api_exc) and rl_attempt < max_rl_retries and not (is_user_interrupted and is_user_interrupted()):
                            rl_attempt += 1
                            _push_progress(
                                f"遇到接口请求频率限制（429），等待 {rl_delay_sec:g} 秒后自动重试（{rl_attempt}/{max_rl_retries}）…",
                                f"限流重试 {rl_attempt}/{max_rl_retries}",
                                add_step=True,
                                force=True,
                            )
                            await asyncio.sleep(rl_delay_sec)
                            continue
                        _maybe_mark_software_disconnected(api_exc)
                        raise
        finally:
            for bg_t in (watcher_task, health_task):
                if bg_t and not bg_t.done():
                    bg_t.cancel()
                    try:
                        await bg_t
                    except (asyncio.CancelledError, Exception):
                        pass

        cur_phase = "已完成本轮执行"
        res["exec_meta"] = _build_meta(active=False)
        return res

    async def _execute_member_llm_call(
        self,
        *,
        group: dict[str, Any],
        member: dict[str, Any],
        sw: dict[str, Any],
        prompt_text: str,
        turn_type: str,
        msg_no_ref: int,
        stream_msg_id: str | None = None,
        effective_cwd: str | None = None,
        sync_manifest: list[dict[str, Any]] | None = None,
        image_attachments: list[dict[str, str]] | None = None,
        on_session_recreated: Callable[[], str] | None = None,
        denied_subpaths: list[str] | None = None,
        effective_perm_override: str = "",
    ) -> dict[str, Any]:
        settings = self.db.get_settings()
        danger_patterns = settings.get("danger_commands", [])
        last_member_act_ts = 0.0
        last_short_txt = ""

        def _on_short_action(short_txt: str, force: bool) -> None:
            nonlocal last_member_act_ts, last_short_txt
            now_ts = time.time()
            if short_txt and (force or short_txt != last_short_txt) and (force or now_ts - last_member_act_ts >= 1.2):
                last_short_txt = short_txt
                last_member_act_ts = now_ts
                self.db.update_member(member["id"], {"action_text": short_txt[:22]})
                self.recompute_group_status(group["id"])

        def _on_progress_meta(meta: dict[str, Any], should_write_db: bool) -> None:
            if not stream_msg_id:
                return
            if should_write_db:
                self.db.update_message(stream_msg_id, {"exec_meta": meta})
            self.emit(
                "message_progress",
                {
                    "group_id": group["id"],
                    "msg_id": stream_msg_id,
                    "member_id": member["id"],
                    "exec_meta": meta,
                },
            )

        def _on_delta_emit(d: str) -> None:
            if stream_msg_id:
                self.emit("message_stream", {"group_id": group["id"], "msg_id": stream_msg_id, "delta": d})

        def _on_thought_emit(td: str) -> None:
            if stream_msg_id:
                self.emit("message_thought", {"group_id": group["id"], "msg_id": stream_msg_id, "delta": td})

        local_skill_reads: list[str] = []

        def _on_read(rel_path: str) -> None:
            rp_norm = str(rel_path or "").replace("\\", "/")
            if "/SKILL.md" in rp_norm or rp_norm.endswith("SKILL.md"):
                parts = [p for p in rp_norm.split("/") if p]
                if len(parts) >= 2:
                    local_skill_reads.append(parts[-2])
            elif ".unitable/toolkit/checklists/" in rp_norm and rp_norm.endswith(".md") and not rp_norm.endswith("CHECKLISTS_INDEX.md"):
                local_skill_reads.append(pathlib.Path(rp_norm).stem)
            self.workspace.mark_member_read_files(member["id"], [rel_path])

        def _on_approval(req_info: dict[str, Any]) -> asyncio.Future[dict[str, Any]]:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            ap_id = f"ap-{uuid.uuid4().hex[:8]}"
            ap_obj = {
                "id": ap_id,
                "group_id": group["id"],
                "member_id": member["id"],
                "member_name": member["name"],
                "command": req_info.get("command", ""),
                "cwd": req_info.get("cwd") or group["folder_path"],
                "reason": req_info.get("reason") or "请求运行命令",
                "created_at": now_hm(),
            }
            self._approval_futures[ap_id] = fut
            cur_g = self.db.get_group(group["id"]) or group
            q_aps = [a for a in (cur_g.get("pending_approvals") or []) if a.get("id") != ap_id]
            if cur_g.get("pending_approval") and all(a.get("id") != cur_g["pending_approval"].get("id") for a in q_aps):
                q_aps.insert(0, cur_g["pending_approval"])
            q_aps.append(ap_obj)
            self.db.update_group(
                group["id"],
                {
                    "pending_approvals": q_aps,
                    "pending_approval": q_aps[0],
                },
            )
            self.db.append_group_event(group["id"], "approval_requested", ap_obj)
            _on_short_action("等待批准命令", True)
            self.recompute_group_status(group["id"])
            if self.user_comm:
                asyncio.create_task(
                    self.user_comm.dispatch_notification(
                        caller_role="owner",
                        caller_id=member["id"],
                        caller_name=member["name"],
                        group_id=group["id"],
                        group_name=group.get("name", ""),
                        tier="L1",
                        l1_subtype="high_risk_approval",
                        title=f"{member['name']} 请求运行命令",
                        body=f"命令：{ap_obj['command'][:160]}\n原因：{ap_obj.get('reason') or '需要批准执行'}",
                        action_type="approval",
                        ref_kind="command_approval",
                        ref_id=ap_id,
                        category="approvals",
                    )
                )
            else:
                self.notify_system("approvals", f"{member['name']} 请求运行命令", ap_obj["command"][:80], group["id"])
            return fut

        def _on_disk_changed() -> None:
            self._active_disk_write_members.add(member["id"])
            files_payload = self.workspace.list_workspace_files_and_tree(group["id"])
            self.emit("files_updated", {"group_id": group["id"], "files": files_payload})

        def _is_waiting_approval() -> bool:
            cur_g_h = self.db.get_group(group["id"]) or group
            return bool(cur_g_h.get("pending_approvals") or cur_g_h.get("pending_approval"))

        def _get_member_sid() -> str:
            cur_mem = self.db.get_member(member["id"]) or member
            return str(cur_mem.get("ext_session_id") or "")

        def _on_member_sid(new_sid: str) -> None:
            clean_sid = str(new_sid or "").strip()
            if not clean_sid:
                return
            cur_mem = self.db.get_member(member["id"]) or member
            if str(cur_mem.get("ext_session_id") or "").strip() != clean_sid:
                self.db.update_member(member["id"], {"ext_session_id": clean_sid})

        target_cwd = effective_cwd or group["folder_path"]
        self.db.log_privacy_access(target_cwd, sw["id"], sw["name"], "read")
        use_perm = effective_perm_override or member.get("perm", "read")
        member_api_scope: PlatformScope | None = None
        member_api_system = ""
        member_api_history: list[dict[str, Any]] = []
        if sw.get("kind") == "openai_api":
            auth_ext_m = (
                self.external_tools.get_authorized_external_tools_for_scope(group["id"])
                if self.external_tools
                else []
            )
            member_api_scope = PlatformScope(
                scope_kind="group_isolated",
                scope_id=group["id"],
                group_id=group["id"],
                actor_role=str(member.get("role_kind") or ("owner" if member.get("is_owner") else "worker")),
                actor_name=str(member.get("name") or ""),
                workspace_root=str(target_cwd or ""),
                authorized_external_tools=tuple(auth_ext_m),
                member_id=str(member.get("id") or ""),
                denied_subpaths=tuple(str(x) for x in (denied_subpaths or []) if str(x).strip()),
            )
            member_api_system = get_effective_prompt("api_member_tools_note", db=self.db)
            # Reconstruct recent multi-turn conversation history for stateless pure-API members
            past_dialogs = self.db.list_member_dialogs(member["id"])
            for dlg in past_dialogs[-8:]:
                u_turn = str(dlg.get("prompt_payload") or "").strip()
                a_turn = str(dlg.get("response_text") or "").strip()
                if u_turn:
                    member_api_history.append({"role": "user", "content": u_turn[:3200]})
                if a_turn:
                    member_api_history.append({"role": "assistant", "content": a_turn[:3200]})

        res = await self._execute_tracked_turn(
            runner_key=f"member:{member['id']}",
            sw=sw,
            target_cwd=target_cwd,
            prompt_text=prompt_text,
            model=member.get("model") or sw["default_model"],
            effort=member.get("effort", "low"),
            effective_perm=use_perm,
            danger_patterns=danger_patterns,
            get_ext_session_id=_get_member_sid,
            on_session_id=_on_member_sid,
            on_progress_meta=_on_progress_meta if stream_msg_id else None,
            on_short_action=_on_short_action,
            on_delta_emit=_on_delta_emit,
            on_thought_emit=_on_thought_emit,
            on_read_file=_on_read,
            on_approval=_on_approval,
            on_disk_files_changed=_on_disk_changed if stream_msg_id else None,
            is_waiting_approval=_is_waiting_approval,
            is_user_interrupted=lambda: bool(stream_msg_id and stream_msg_id in self._interrupted_msg_ids),
            image_attachments=image_attachments,
            on_session_recreated=on_session_recreated,
            denied_subpaths=denied_subpaths,
            api_system_prompt=member_api_system,
            api_history=member_api_history,
            api_scope=member_api_scope,
            timeout=150.0,
            enable_health_watcher=bool(stream_msg_id),
        )

        if member_api_scope is not None and self.tool_gateway is not None:
            gw_loaded = self.tool_gateway.drain_loaded_skills(member_api_scope)
            for gl in gw_loaded:
                if gl.get("name"):
                    local_skill_reads.append(gl["name"])
            gw_emitted = self.tool_gateway.drain_emitted_actions(member_api_scope)
            if gw_emitted:
                cur_emitted = list(res.get("emitted_actions") or [])
                seen_e = {json.dumps(x, ensure_ascii=False, sort_keys=True) for x in cur_emitted}
                for ge in gw_emitted:
                    sig_e = json.dumps(ge, ensure_ascii=False, sort_keys=True)
                    if sig_e not in seen_e:
                        seen_e.add(sig_e)
                        cur_emitted.append(ge)
                res["emitted_actions"] = cur_emitted
        if local_skill_reads:
            res["loaded_skills"] = list(dict.fromkeys([*(res.get("loaded_skills") or []), *local_skill_reads]))

        if sw["kind"] in MANAGED_RUNNER_KINDS:
            cur_mem_after = self.db.get_member(member["id"]) or member
            if res.get("ext_session_id") and res["ext_session_id"] != cur_mem_after.get("ext_session_id"):
                self.db.update_member(member["id"], {"ext_session_id": res["ext_session_id"]})
            if res.get("session_recreated") and res.get("session_recreate_reason"):
                self.db.log_diagnostic(
                    f"{member['name']} 下游原会话恢复失败，已新建会话",
                    str(res["session_recreate_reason"]),
                    level="warn",
                    sw_id=sw["id"],
                    group_id=group["id"],
                    member_id=member["id"],
                )

        if res.get("quota"):
            self._record_software_quota_update(sw["id"], res["quota"])

        tokens = int(res.get("tokens", 40))
        cached_tokens = int(res.get("cached_tokens", 0))
        self.db.add_member_usage(member["id"], tokens, cached_tokens=cached_tokens)
        # Always broadcast fresh software usage, quota & active members immediately after every turn (`D-31`, `P-11`)!
        self._emit_software_with_members(sw["id"])

        self.db.save_member_dialog(
            {
                "group_id": group["id"],
                "member_id": member["id"],
                "msg_no": msg_no_ref,
                "turn_type": turn_type,
                "prompt_payload": prompt_text,
                "response_text": res.get("text", ""),
                "model_used": member.get("model") or sw["default_model"],
                "effort_used": member.get("effort", "low"),
                "tokens_est": tokens,
                "cached_tokens": cached_tokens,
                "sync_manifest": sync_manifest or [],
            }
        )
        return res

    async def _handle_member_turn_error(self, group_id: str, member: dict[str, Any], err_str: str, msg_id: str | None) -> None:
        grp = self.db.get_group(group_id)
        if not grp:
            return
        low = err_str.lower()
        is_quota = any(k in low for k in ("quota", "rate limit", "429", "insufficient", "exhausted", "额度"))
        if is_quota and grp.get("dispatch_mode") == "full" and grp.get("fallback_model"):
            # Auto fallback model in full-auto mode (`U-17`, `S03` Ch 6.2): close failed bubble & rerun once on fallback!
            fb = grp["fallback_model"]
            fb_sw_id, fb_model = (fb.split(":", 1) if ":" in fb else (member["sw_id"], fb))
            self.db.update_member(member["id"], {"sw_id": fb_sw_id, "model": fb_model, "ext_session_id": "", "state": "idle", "action_text": "已切备用模型"})
            if msg_id:
                cur_err_m = self.db.get_message(msg_id)
                e_meta = dict((cur_err_m or {}).get("exec_meta") or {})
                e_meta["active"] = False
                upd_fb = self.db.update_message(
                    msg_id,
                    {"text": f"（原模型额度不足，已自动切换至备用模型 `{fb_model}` 继续执行本轮）", "interrupted": True, "exec_meta": e_meta},
                )
                self.emit("message_updated", {"group_id": group_id, "message": upd_fb})
            notice = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": "system",
                    "sender_name": "群通知",
                    "kind": "notice",
                    "text": f"{member['name']} 原模型额度不足，已按本组设置自动切换为备用模型 `{fb_model}`。",
                    "card": {
                        "card_kind": "notice",
                        "level": "warn",
                        "summary": f"{member['name']} 额度不足，已自动切换至备用模型 {fb_model}",
                        "detail": err_str[:240],
                    },
                }
            )
            self._append_and_emit_message(grp, notice)
            fb_ctx = getattr(self, "_fallback_retry_ctx", {}).get(member["id"])
            fb_sw = self.db.get_software(fb_sw_id)
            if fb_ctx and not fb_ctx.get("in_retry") and fb_sw and fb_sw.get("status") == "connected":
                fb_ctx["in_retry"] = True
                asyncio.create_task(
                    self._run_member_turn_pipeline(
                        group_id=fb_ctx["group_id"],
                        member_id=fb_ctx["member_id"],
                        user_msg_ids=fb_ctx["user_msg_ids"],
                        direct_texts=fb_ctx["direct_texts"],
                        quote_obj=fb_ctx["quote_obj"],
                        annotations=fb_ctx["annotations"],
                        attached_files=fb_ctx["attached_files"],
                        forwarded_msg_nos=fb_ctx["forwarded_msg_nos"],
                        brief=fb_ctx["brief"],
                        direct_from_user=fb_ctx["direct_from_user"],
                        followup_id=fb_ctx["followup_id"],
                        effective_perm_override=fb_ctx["effective_perm_override"],
                    )
                )
            return

        self.db.update_member(member["id"], {"state": "error", "action_text": "运行出错"})
        if any(k in low for k in ("connection reset", "read tcp", "eof", "broken pipe", "timeout", "timed out")):
            friendly = f"调用 {member['name']} 时与本机软件连接短暂中断或响应超时，可直接再发一次重试（详细原因已记入设置-连接诊断）。"
        else:
            friendly = f"调用 {member['name']} 遇到问题：{err_str[:180]}"
        if msg_id:
            cur_err_m = self.db.get_message(msg_id)
            e_meta = dict((cur_err_m or {}).get("exec_meta") or {})
            e_meta["active"] = False
            upd = self.db.update_message(msg_id, {"text": friendly, "interrupted": True, "exec_meta": e_meta})
            self.emit("message_updated", {"group_id": group_id, "message": upd})
        self.notify_system("errors", f"{member['name']} 运行出错", err_str[:80], group_id)

    # -------------------- Group Owner Action Gate & Worker Follow-up --------------------
    async def _handle_owner_actions(
        self,
        group_id: str,
        owner: dict[str, Any],
        owner_msg: dict[str, Any],
        actions: list[dict[str, Any]],
        *,
        direct_from_user: bool,
    ) -> None:
        grp = self.db.get_group(group_id)
        if not grp:
            return
        mode = grp.get("dispatch_mode", "plan")
        dispatched_member_ids: set[str] = set()
        stopped_member_ids: set[str] = set()

        for act in actions:
            atype = act.get("type")

            # 1. Plan status update (enforce mandatory `evidenceMsgNo` on `done` per `D-13`!)
            if atype == "update_plan":
                if mode == "manual" and not direct_from_user:
                    continue
                plan = list(grp.get("plan") or [])
                idx = int(act.get("stepIndex", -1))
                new_st = act.get("status", "")
                ev_no = act.get("evidenceMsgNo")
                if 0 <= idx < len(plan):
                    ev_msg_obj = None
                    if ev_no:
                        try:
                            ev_int = int(str(ev_no).lstrip("#"))
                            ev_msg_obj = next((m for m in self.db.list_messages(group_id) if int(m["msg_no"]) == ev_int), None)
                        except Exception:
                            ev_msg_obj = None
                    is_bad_ev = bool(
                        (ev_msg_obj is None)
                        or ev_msg_obj.get("kind") == "notice"
                        or ev_msg_obj.get("interrupted")
                        or "调用出错" in (ev_msg_obj.get("text") or "")
                        or "遇到问题" in (ev_msg_obj.get("text") or "")
                        or "短暂中断" in (ev_msg_obj.get("text") or "")
                    )
                    if new_st == "done" and (not ev_no or is_bad_ev):
                        warn = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": "system",
                                "sender_name": "系统提示",
                                "kind": "notice",
                                "text": f"尝试将第 {idx + 1} 步标为已完成但未附消息编号依据（或引用了不存在、无效通知或报错消息），平台已拦截。",
                                "card": {
                                    "card_kind": "notice",
                                    "level": "warn",
                                    "summary": f"已拦截：标记第 {idx + 1} 步完成必须附真实存在的交付消息编号（不能引用不存在、通知或报错消息）",
                                    "detail": "按协作规则，只有附上具体交付或测试结果所在的有效消息编号才能标记完成。",
                                },
                            }
                        )
                        self._append_and_emit_message(grp, warn)
                    else:
                        plan[idx]["status"] = new_st
                        if ev_no:
                            plan[idx]["evidence"] = f"#{str(ev_no).lstrip('#')}"
                        consensus = list(grp.get("consensus") or [])
                        if act.get("consensusAdd"):
                            consensus.append(str(act["consensusAdd"]))
                        next_rev = int(grp.get("plan_revision") or 1) + 1
                        grp = self.db.update_group(
                            group_id,
                            {"plan": plan, "plan_revision": next_rev, "consensus": consensus},
                        ) or grp
                        self.db.append_group_event(
                            group_id,
                            "plan_updated",
                            {"step_index": idx, "status": new_st, "evidence": plan[idx].get("evidence", ""), "revision": next_rev},
                        )
                        if new_st == "done" and grp.get("summary_freq") == "per_step":
                            done_cnt = sum(1 for s in plan if s.get("status") == "done")
                            s_notice = self.db.add_message(
                                {
                                    "group_id": group_id,
                                    "sender_id": owner["id"],
                                    "sender_name": owner["name"],
                                    "sender_role": "群主",
                                    "kind": "notice",
                                    "text": f"阶段小结：第 {idx + 1} 步「{plan[idx]['title']}」已完成（依据 #{str(ev_no).lstrip('#')}），整体进度 {done_cnt}/{len(plan)}。",
                                    "card": {
                                        "card_kind": "notice",
                                        "level": "info",
                                        "summary": f"阶段小结：已完成 {done_cnt}/{len(plan)} 步（第 {idx + 1} 步依据 #{str(ev_no).lstrip('#')}）",
                                        "detail": f"已完成步骤：{plan[idx]['title']}。后续按规划继续。",
                                    },
                                }
                            )
                            self._append_and_emit_message(grp, s_notice)

            # 2. Dispatch step with structured `任务简报` (`S02-v0.6` Ch 4.6, `U-05`)
            elif atype == "dispatch_step":
                if mode == "manual":
                    blocked = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "自动调度拦截",
                            "kind": "notice",
                            "text": "当前自动调度为「手动」档，平台已拦下群主自动派活，由你点名安排。",
                            "card": {
                                "card_kind": "notice",
                                "level": "info",
                                "summary": "当前为「手动」档，群主不自动派活，等你点名安排",
                                "detail": "",
                            },
                        }
                    )
                    self._append_and_emit_message(grp, blocked)
                    continue
                target_name = str(act.get("targetMember", "")).lstrip("@")
                target_m = next((m for m in grp["members"] if m["name"] == target_name), None)
                if target_m and not target_m.get("is_owner"):
                    dispatched_member_ids.add(target_m["id"])
                    step_idx = int(act.get("stepIndex", 0))
                    raw_brief = dict(act.get("brief") or {})
                    raw_brief["assignee"] = target_m["name"]
                    await self._queue_or_dispatch_owner_delegation(
                        grp=grp,
                        owner=owner,
                        owner_msg=owner_msg,
                        target_member=target_m,
                        step_index=step_idx,
                        raw_brief=raw_brief,
                        interrupt_running=bool(act.get("interruptRunning") and owner.get("is_owner")),
                    )
                    grp = self.db.get_group(group_id) or grp

            # 2b. Controlled single-member stop on user request (`stop_member` · Owner only, `S03-v1.4` Ch 3)
            elif atype == "stop_member" and owner.get("is_owner"):
                t_name = str(act.get("targetMember") or "").lstrip("@").strip()
                stop_reason = str(act.get("reason") or "按你的要求停止当前执行").strip()
                target_m = next((m for m in (grp.get("members") or []) if m["name"] == t_name and not m.get("is_owner")), None)
                if target_m:
                    stopped_member_ids.add(target_m["id"])
                    await self.interrupt_member(group_id, target_m["id"])
                    stop_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": owner["id"],
                            "sender_name": owner["name"],
                            "sender_role": "群主",
                            "kind": "notice",
                            "text": f"群主已按你的要求停止成员 {target_m['name']} 当前执行：{stop_reason}",
                            "card": {
                                "card_kind": "notice",
                                "level": "info",
                                "summary": f"已按要求停止 {target_m['name']} 当前执行（不影响其他成员）",
                                "detail": stop_reason,
                            },
                        }
                    )
                    self._append_and_emit_message(grp, stop_notice)

            elif atype == "propose_auto_continue":
                self.propose_auto_continue_card(
                    group_id,
                    initiated_by_name=owner["name"],
                    reason=str(act.get("reason") or "当前还有待推进任务，建议开启无人值守自动续跑，额度恢复后自动唤醒继续。"),
                    default_reserve_pct=act.get("reserve_floor_pct", 15),
                )

            # 3. Disagreement comparison card (`S02-v0.6` Ch 4.4, `S03` Ch 8)
            elif atype == "disagree_card":
                rec_id = act.get("recommendedId") or ((act.get("options") or [{}])[0].get("id") or "A")
                auto_decide = mode in ("decide", "full")
                card_obj = {
                    "card_kind": "disagree_card",
                    "status": "auto_decided" if auto_decide else "pending",
                    "title": act.get("title") or "成员方案意见不一致",
                    "options": act.get("options") or [],
                    "recommended_id": rec_id,
                    "selected_id": rec_id if auto_decide else "",
                    "reason": act.get("reason") or "",
                }
                upd_owner = self.db.update_message(owner_msg["id"], {"card": card_obj, "needs_me": not auto_decide})
                self.emit("message_updated", {"group_id": group_id, "message": upd_owner})
                if auto_decide:
                    chosen_opt = next((o for o in card_obj["options"] if o.get("id") == rec_id), {"label": f"方案 {rec_id}"})
                    consensus = list(grp.get("consensus") or [])
                    consensus_entry = f"【群主代做决定 #{owner_msg['msg_no']}】选用 {chosen_opt.get('label', rec_id)}（{card_obj['reason'][:40]}）"
                    consensus.append(consensus_entry)
                    self.db.update_group(group_id, {"consensus": consensus})
                    undo_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": owner["id"],
                            "sender_name": owner["name"],
                            "sender_role": "群主",
                            "kind": "notice",
                            "text": f"群主已按推荐代你选择「{chosen_opt.get('label', rec_id)}」，随时可撤回。",
                            "card": {
                                "card_kind": "notice",
                                "level": "important",
                                "summary": f"群主已代你选择：{chosen_opt.get('label', rec_id)}",
                                "detail": f"推荐理由：{card_obj['reason']}",
                                "undo_decision": {
                                    "disagree_msg_id": owner_msg["id"],
                                    "decision_msg_no": owner_msg["msg_no"],
                                    "consensus_entry": consensus_entry,
                                    "undone": False,
                                },
                            },
                        }
                    )
                    self._append_and_emit_message(grp, undo_notice)
                else:
                    self.notify_system("cards", f"{grp['name']} 有方案分歧待你确认", card_obj["title"], group_id)

            # 4. Summary / Risk notice
            elif atype == "summary_notice":
                s_msg = self.db.add_message(
                    {
                        "group_id": group_id,
                        "sender_id": owner["id"],
                        "sender_name": owner["name"],
                        "sender_role": "群主",
                        "kind": "notice",
                        "text": act.get("summary", "阶段总结"),
                        "card": {
                            "card_kind": "notice",
                            "level": act.get("level", "info"),
                            "summary": act.get("summary", "阶段总结"),
                            "detail": act.get("detail", ""),
                        },
                    }
                )
                self._append_and_emit_message(grp, s_msg)

            # 5. Lightweight preference observation (`[对] [不对]` on message bubble, `D-11`, `U-04`)
            elif atype == "pref_observation" and act.get("text"):
                obs_txt = str(act["text"]).strip()
                pref_tag = {"id": f"pobs-{uuid.uuid4().hex[:6]}", "text": obs_txt, "vote": None}
                upd_m = self.db.update_message(owner_msg["id"], {"pref_tag": pref_tag})
                self.emit("message_updated", {"group_id": group_id, "message": upd_m})
                cur_p = self.db.get_current_preferences()
                notes = list(cur_p.get("pending_notes") or [])
                notes.append({"id": pref_tag["id"], "text": obs_txt, "source": f"{grp['name']} #{owner_msg['msg_no']}"})
                self.db.update_pending_preference_notes(notes)

            # 6. Owner natural-language member software/model/effort adjustment (`D-36`, `P-05`, forbids escalating `perm`!)
            elif atype == "update_member":
                if not owner.get("is_owner"):
                    continue
                t_name = str(act.get("targetMember", "")).lstrip("@")
                target_m = next((m for m in grp.get("members", []) if m["name"] == t_name), None)
                if target_m:
                    patch: dict[str, Any] = {}
                    ch_desc: list[str] = []
                    new_sw_id = str(act.get("swId") or act.get("sw_id") or "").strip()
                    if new_sw_id and new_sw_id != target_m["sw_id"]:
                        sw_cand = self.db.get_software(new_sw_id)
                        if sw_cand and sw_cand.get("status") == "connected":
                            patch["sw_id"] = new_sw_id
                            patch["ext_session_id"] = ""
                            patch["synced_context"] = {}
                            self.registry.close_runner(f"member:{target_m['id']}")
                            patch["model"] = str(act.get("model") or sw_cand["default_model"]).split("\t")[0].strip()
                            ch_desc.append(f"软件切换为 {sw_cand['name']}（{patch['model']}）")
                    if "model" not in patch and act.get("model") and act["model"] != target_m["model"]:
                        patch["model"] = str(act["model"]).split("\t")[0].strip()
                        ch_desc.append(f"模型改为 {patch['model']}")
                    if act.get("effort") in ("low", "medium", "high") and act["effort"] != target_m["effort"]:
                        patch["effort"] = act["effort"]
                        ch_desc.append(f"推理档位改为 {patch['effort']}")
                    if act.get("rolePrompt"):
                        patch["role_prompt"] = str(act["rolePrompt"]).strip()
                        ch_desc.append("职责说明已微调")
                    if patch:
                        self.db.update_member(target_m["id"], patch)
                        grp = self.db.get_group(group_id) or grp
                        m_notice = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": owner["id"],
                                "sender_name": owner["name"],
                                "sender_role": "群主",
                                "kind": "notice",
                                "text": f"已按你的要求更新 {target_m['name']}：{'，'.join(ch_desc)}（下一轮生效）。",
                                "card": {
                                    "card_kind": "notice",
                                    "level": "info",
                                    "summary": f"已调整 {target_m['name']}：{'，'.join(ch_desc)}",
                                    "detail": "群主可协助切换软件、模型与推理档位，不会擅自调高文件或命令权限。",
                                },
                            }
                        )
                        self._append_and_emit_message(grp, m_notice)
                        self.recompute_group_status(group_id)

            # 7. Owner-exclusive skill: Propose adding a new member to this group (`D-36` — strictly blocked for non-owner!)
            elif atype == "propose_add_member":
                if not owner.get("is_owner"):
                    self.db.log_diagnostic(
                        f"已拦截非群主 {owner['name']} 的加人动作",
                        "只有群主角色拥有拉新成员入群的权限。",
                        level="warn",
                        group_id=group_id,
                        member_id=owner["id"],
                    )
                    continue
                sw_all = self.db.list_softwares()
                conn_sw = [s for s in sw_all if s["status"] == "connected"] or sw_all
                req_sw = str(act.get("swId") or act.get("sw_id") or "").strip()
                picked_sw = next((s for s in sw_all if s["id"] == req_sw), None) or (conn_sw[0] if conn_sw else None)
                if picked_sw:
                    picked_model = str(act.get("model") or picked_sw["default_model"]).split("\t")[0].strip()
                    if picked_sw.get("models") and picked_model not in picked_sw["models"]:
                        picked_model = picked_sw["default_model"]
                    raw_chks = act.get("checklists") or act.get("checklistIds") or []
                    chk_ids = [str(x).strip() for x in raw_chks if str(x).strip()] if isinstance(raw_chks, list) else []
                    p_rkind = "pm" if act.get("roleKind") == "pm" else "worker"
                    p_rprompt = str(act.get("rolePrompt") or "").strip()
                    p_rtitle = clean_short_duty(
                        str(act.get("roleTitle") or ""),
                        is_owner=False,
                        role_kind=p_rkind,
                        role_prompt=p_rprompt,
                    ) or str(act.get("roleTitle") or ("跟进步骤进度与验收" if p_rkind == "pm" else "协助完成专项任务")).strip()
                    p_mname = sanitize_member_nickname(str(act.get("memberName") or act.get("name") or "")) or derive_role_nickname(
                        p_rtitle,
                        is_owner=False,
                        role_kind=p_rkind,
                        role_prompt=p_rprompt,
                    )
                    p_mname = self.db.next_member_default_name(
                        group_id,
                        picked_sw["id"],
                        is_owner=False,
                        role_kind=p_rkind,
                        role_title=p_rtitle,
                        role_prompt=p_rprompt,
                        preferred_name=p_mname,
                    )
                    p_card = {
                        "card_kind": "propose_member_card",
                        "status": "pending",
                        "member_name": p_mname,
                        "sw_id": picked_sw["id"],
                        "sw_name": picked_sw["name"],
                        "model": picked_model,
                        "effort": act.get("effort") if act.get("effort") in ("low", "medium", "high", "xhigh", "max") else "low",
                        "perm": act.get("perm") if act.get("perm") in ("read", "write", "exec") else "read",
                        "role_kind": p_rkind,
                        "workspace_mode": "isolated" if act.get("workspaceMode") == "isolated" else "shared",
                        "role_title": p_rtitle,
                        "role_prompt": p_rprompt,
                        "checklists": chk_ids,
                        "reason": str(act.get("reason") or "根据当前任务需求推荐补充该角色").strip(),
                    }
                    upd_m = self.db.update_message(owner_msg["id"], {"card": p_card, "needs_me": True})
                    self.emit("message_updated", {"group_id": group_id, "message": upd_m})
                    self.recompute_group_status(group_id)

            # 8. Propose adding/refining a plan step (`D-37` — available to Owner, PM, and user-addressed Worker!)
            elif atype == "propose_plan_step":
                title_val = str(act.get("title") or "").strip()
                if title_val:
                    members_list = grp.get("members") or []
                    default_assignee = next((m["name"] for m in members_list if not m.get("is_owner")), owner["name"])
                    raw_owner = str(act.get("owner") or act.get("ownerName") or "").lstrip("@").strip()
                    valid_owner = raw_owner if any(m["name"] == raw_owner for m in members_list) else default_assignee
                    s_card = {
                        "card_kind": "propose_step_card",
                        "status": "pending",
                        "title": title_val,
                        "after_step_index": int(act.get("afterStepIndex", -1)),
                        "owner": valid_owner,
                        "recommended_model": str(act.get("recommendedModel") or "").split("\t")[0].strip(),
                        "criteria": str(act.get("criteria") or "按要求完成并附依据消息编号").strip(),
                        "reason": str(act.get("reason") or f"由 {owner['name']} 协助构思拟定").strip(),
                        "proposer": owner["name"],
                    }
                    upd_s = self.db.update_message(owner_msg["id"], {"card": s_card, "needs_me": True})
                    self.emit("message_updated", {"group_id": group_id, "message": upd_s})
                    self.recompute_group_status(group_id)

            # 8.5 Unified 3-Level Shared Plan & Backlog Actions (`Phase 2`)
            elif atype == "plan_upsert_items":
                raw_items = act.get("items") if isinstance(act.get("items"), list) else []
                actor_role = "owner" if owner.get("is_owner") else str(owner.get("role_kind") or "worker")
                created_summary: list[dict[str, Any]] = []
                err_notes: list[str] = []
                members_by_name = {m["name"]: m for m in (grp.get("members") or [])}

                def _upsert_recursive(node: dict[str, Any], parent_id: str, depth_hint: int) -> None:
                    title_v = str(node.get("title") or "").strip()
                    if not title_v:
                        return
                    nid = str(node.get("id") or node.get("itemId") or "").strip()
                    raw_ass = str(node.get("assignee") or node.get("assigneeName") or node.get("owner") or "").lstrip("@").strip()
                    if not raw_ass and actor_role == "worker":
                        raw_ass = owner["name"]
                    ass_m = members_by_name.get(raw_ass)
                    # Enforce two-track permission: workers can only attach sub-items under their own assigned tasks (or L2 under normal/low assigned themes)
                    if actor_role == "worker":
                        if not parent_id:
                            err_notes.append(f"「{title_v}」：执行成员不能新建顶层主题（一级计划），请挂在已指派的任务项下")
                            return
                        p_obj = self.db.get_plan_item(parent_id)
                        if not p_obj or p_obj["group_id"] != group_id:
                            err_notes.append(f"「{title_v}」：未找到父级任务项 `{parent_id}`")
                            return
                        if p_obj["depth"] == 1 and str(p_obj.get("importance") or "normal") in ("critical", "high") and str(p_obj.get("assignee_name") or "") != owner["name"]:
                            err_notes.append(f"「{title_v}」：重要主题由群主拆分二级任务，执行成员可拆第三层细节")
                            return
                        if p_obj["depth"] >= 2 and str(p_obj.get("assignee_name") or "") != owner["name"]:
                            err_notes.append(f"「{title_v}」：只能为本人负责的任务拆分子计划")
                            return
                    try:
                        if nid and self.db.get_plan_item(nid):
                            upd_it = self.db.update_plan_item(
                                nid,
                                {
                                    "title": title_v,
                                    "description": str(node.get("description") or ""),
                                    "criteria": str(node.get("criteria") or ""),
                                    "importance": node.get("importance") or "normal",
                                    "status": node.get("status") or "todo",
                                    "sort_order": node.get("sortOrder", node.get("sort_order")),
                                    "assignee_id": ass_m["id"] if ass_m else "",
                                    "assignee_name": raw_ass,
                                },
                            )
                            saved = upd_it
                            ck = "update"
                        else:
                            saved = self.db.create_plan_item(
                                {
                                    "group_id": group_id,
                                    "bucket": "plan",
                                    "parent_id": parent_id,
                                    "sort_order": node.get("sortOrder", node.get("sort_order")),
                                    "title": title_v,
                                    "description": str(node.get("description") or ""),
                                    "criteria": str(node.get("criteria") or ""),
                                    "importance": node.get("importance") or ("high" if depth_hint == 1 else "normal"),
                                    "status": node.get("status") or "todo",
                                    "created_by_id": owner["id"],
                                    "created_by_name": owner["name"],
                                    "assignee_id": ass_m["id"] if ass_m else "",
                                    "assignee_name": raw_ass,
                                    "source_msg_no": int(owner_msg.get("msg_no") or 0),
                                }
                            )
                            ck = "create"
                        if saved:
                            self.db.add_plan_revision(
                                {
                                    "group_id": group_id,
                                    "item_id": saved["id"],
                                    "actor_id": owner["id"],
                                    "actor_name": owner["name"],
                                    "change_kind": ck,
                                    "after": {"title": saved["title"], "depth": saved["depth"], "importance": saved["importance"], "assignee_name": saved["assignee_name"]},
                                    "reason": str(act.get("summary") or f"由 {owner['name']} 制定计划"),
                                    "approval_status": "auto_applied",
                                    "notice_msg_no": int(owner_msg.get("msg_no") or 0),
                                }
                            )
                            created_summary.append(saved)
                            for ch in (node.get("children") or []):
                                if isinstance(ch, dict):
                                    _upsert_recursive(ch, saved["id"], saved["depth"] + 1)
                    except Exception as exc:
                        err_notes.append(f"「{title_v}」：{exc}")

                root_parent = str(act.get("parentId") or act.get("parent_id") or "").strip()
                for item_node in raw_items:
                    if isinstance(item_node, dict):
                        node_parent = str(item_node.get("parentId") or item_node.get("parent_id") or root_parent).strip()
                        _upsert_recursive(item_node, node_parent, int(item_node.get("depth") or (2 if node_parent else 1)))

                if created_summary:
                    from .plan_engine import build_plan_card_payload

                    top_lvl = min(int(x.get("depth") or 2) for x in created_summary)
                    p_card = build_plan_card_payload(
                        title=str(act.get("title") or act.get("summary") or f"{owner['name']} 更新了任务计划（{len(created_summary)} 项）"),
                        level=top_lvl,
                        mode="plan",
                        author=owner["name"],
                        assignee=created_summary[0].get("assignee_name") or "",
                        importance=created_summary[0].get("importance") or "normal",
                        summary=str(act.get("summary") or f"共更新 {len(created_summary)} 项计划，已同步至全组共享计划"),
                        items=[
                            {
                                "id": x["id"],
                                "title": x["title"],
                                "depth": x["depth"],
                                "status": x["status"],
                                "importance": x["importance"],
                                "assignee": x["assignee_name"],
                                "criteria": x["criteria"],
                            }
                            for x in created_summary
                        ],
                        item_id=created_summary[0]["id"],
                        approval_status="auto_applied",
                        collapsed=True,
                    )
                    upd_pm = self.db.update_message(owner_msg["id"], {"card": p_card})
                    self.emit("message_updated", {"group_id": group_id, "message": upd_pm})
                    self.recompute_group_status(group_id)
                if err_notes:
                    err_m = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "计划规则提醒",
                            "kind": "notice",
                            "text": "部分计划项未通过规则校验：" + "；".join(err_notes[:4]),
                            "card": {"card_kind": "notice", "level": "warn", "summary": "部分计划项未通过规则校验", "detail": "\n".join(err_notes[:6])},
                        }
                    )
                    self._append_and_emit_message(grp, err_m)

            elif atype == "plan_adjust":
                adj_iid = str(act.get("itemId") or act.get("item_id") or "").strip()
                adj_reason = str(act.get("reason") or "执行过程中发现需要调整计划").strip()
                raw_patch = act.get("patch") if isinstance(act.get("patch"), dict) else {}
                norm_patch: dict[str, Any] = {}
                key_map = {
                    "title": "title",
                    "description": "description",
                    "criteria": "criteria",
                    "importance": "importance",
                    "status": "status",
                    "sortOrder": "sort_order",
                    "sort_order": "sort_order",
                    "assignee": "assignee_name",
                    "assigneeName": "assignee_name",
                    "assignee_name": "assignee_name",
                    "blockerReason": "blocker_reason",
                    "blocker_reason": "blocker_reason",
                    "dependsOn": "depends_on",
                    "depends_on": "depends_on",
                    "parentId": "parent_id",
                    "parent_id": "parent_id",
                    "delete": "delete",
                }
                for rk, nk in key_map.items():
                    if rk in raw_patch:
                        norm_patch[nk] = raw_patch[rk]
                    elif rk in act and rk not in ("type", "itemId", "item_id", "reason", "patch"):
                        norm_patch[nk] = act[rk]
                actor_role = "owner" if owner.get("is_owner") else str(owner.get("role_kind") or "worker")
                adj_res = self.update_plan_item_api(
                    group_id,
                    adj_iid,
                    norm_patch,
                    actor_id=owner["id"],
                    actor_name=owner["name"],
                    actor_role=actor_role,
                    reason=adj_reason,
                    source_msg_no=int(owner_msg.get("msg_no") or 0),
                    attach_to_msg_id=owner_msg["id"],
                )
                if not adj_res.get("ok"):
                    w_n = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "计划调整提醒",
                            "kind": "notice",
                            "text": str(adj_res.get("error") or "计划调整失败"),
                            "card": {"card_kind": "notice", "level": "warn", "summary": str(adj_res.get("error") or "计划调整失败"), "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, w_n)

            elif atype == "plan_backlog_add":
                b_title = str(act.get("title") or "").strip()
                if b_title:
                    b_res = self.create_plan_item_api(
                        group_id,
                        {
                            "bucket": "backlog",
                            "title": b_title,
                            "description": str(act.get("description") or act.get("reason") or ""),
                            "importance": str(act.get("importance") or "normal"),
                        },
                        actor_id=owner["id"],
                        actor_name=owner["name"],
                        actor_role="owner" if owner.get("is_owner") else str(owner.get("role_kind") or "worker"),
                        source_msg_no=int(owner_msg.get("msg_no") or 0),
                    )
                    if b_res.get("ok") and b_res.get("item"):
                        from .plan_engine import build_plan_card_payload

                        bit = b_res["item"]
                        b_card = build_plan_card_payload(
                            title=f"已记入待分配需求池：{bit['title']}",
                            level=2,
                            mode="backlog",
                            author=owner["name"],
                            importance=bit.get("importance") or "normal",
                            summary=bit.get("description") or "暂未分配执行人，后续可在项目计划面板一键转入正式计划",
                            items=[{"id": bit["id"], "title": bit["title"], "depth": 1, "status": "backlog", "importance": bit["importance"]}],
                            item_id=bit["id"],
                            approval_status="auto_applied",
                            collapsed=True,
                        )
                        upd_bm = self.db.update_message(owner_msg["id"], {"card": b_card})
                        self.emit("message_updated", {"group_id": group_id, "message": upd_bm})

            elif atype == "plan_backlog_promote" and (owner.get("is_owner") or owner.get("role_kind") == "pm"):
                pr_iid = str(act.get("itemId") or act.get("item_id") or "").strip()
                if pr_iid:
                    self.promote_backlog_item_api(
                        group_id,
                        pr_iid,
                        {
                            "parent_id": str(act.get("parentId") or act.get("parent_id") or ""),
                            "assignee_name": str(act.get("assignee") or act.get("assigneeName") or "").lstrip("@").strip(),
                            "importance": act.get("importance"),
                            "criteria": act.get("criteria"),
                        },
                        actor_id=owner["id"],
                        actor_name=owner["name"],
                    )

            elif atype == "plan_reprioritize" and (owner.get("is_owner") or owner.get("role_kind") == "pm"):
                upds = act.get("updates") if isinstance(act.get("updates"), list) else []
                rep_reason = str(act.get("reason") or "群主整理任务重要度与优先级排序").strip()
                changed_rep: list[dict[str, Any]] = []
                for u in upds:
                    if not isinstance(u, dict):
                        continue
                    uid = str(u.get("itemId") or u.get("item_id") or "").strip()
                    if not uid:
                        continue
                    r_patch: dict[str, Any] = {}
                    if "importance" in u:
                        r_patch["importance"] = u["importance"]
                    if "sortOrder" in u or "sort_order" in u:
                        r_patch["sort_order"] = u.get("sortOrder", u.get("sort_order"))
                    if "assignee" in u or "assigneeName" in u:
                        r_patch["assignee_name"] = str(u.get("assignee") or u.get("assigneeName") or "").lstrip("@").strip()
                    if r_patch:
                        r_out = self.update_plan_item_api(
                            group_id,
                            uid,
                            r_patch,
                            actor_id=owner["id"],
                            actor_name=owner["name"],
                            actor_role="owner",
                            reason=rep_reason,
                            source_msg_no=int(owner_msg.get("msg_no") or 0),
                            emit_chat_card=False,
                        )
                        if r_out.get("ok") and r_out.get("item"):
                            changed_rep.append(r_out["item"])
                if changed_rep:
                    from .plan_engine import build_plan_card_payload

                    rep_card = build_plan_card_payload(
                        title=f"{owner['name']} 整理了任务重要度与优先级（{len(changed_rep)} 项）",
                        level=1,
                        mode="adjust",
                        author=owner["name"],
                        importance=changed_rep[0].get("importance") or "high",
                        summary=rep_reason,
                        items=[
                            {
                                "id": x["id"],
                                "title": x["title"],
                                "depth": x["depth"],
                                "status": x["status"],
                                "importance": x["importance"],
                                "assignee": x["assignee_name"],
                            }
                            for x in changed_rep
                        ],
                        item_id=changed_rep[0]["id"],
                        approval_status="auto_applied",
                        collapsed=True,
                    )
                    upd_rp = self.db.update_message(owner_msg["id"], {"card": rep_card})
                    self.emit("message_updated", {"group_id": group_id, "message": upd_rp})

            elif atype == "plan_review_change" and (owner.get("is_owner") or owner.get("role_kind") == "pm"):
                rv_iid = str(act.get("itemId") or act.get("item_id") or "").strip()
                rv_dec = str(act.get("decision") or "approve").strip().lower()
                if rv_iid:
                    self.review_plan_change_api(
                        group_id,
                        rv_iid,
                        decision=rv_dec,
                        actor_id=owner["id"],
                        actor_name=owner["name"],
                        note=str(act.get("reason") or act.get("note") or ""),
                    )

            # 9. Universal Declarative UI Widgets (`S08-v0.1` — available to Owner, PM, and Worker!)
            elif (atype or act.get("card_kind")) in UI_WIDGET_TYPES:
                w_card = build_normalized_widget_card(act, sender_name=owner["name"])
                if w_card:
                    if w_card["card_kind"] == "notice":
                        n_msg = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": owner["id"],
                                "sender_name": owner["name"],
                                "sender_role": owner.get("role_title") or "",
                                "kind": "notice",
                                "text": w_card["summary"],
                                "card": w_card,
                            }
                        )
                        self._append_and_emit_message(grp, n_msg)
                    else:
                        needs_u = w_card.get("status") == "pending"
                        upd_w = self.db.update_message(owner_msg["id"], {"card": w_card, "needs_me": needs_u})
                        self.emit("message_updated", {"group_id": group_id, "message": upd_w})
                        if needs_u:
                            c_title = w_card.get("title") or w_card.get("question") or "交互卡片"
                            c_opts = w_card.get("options") or w_card.get("columns") or []
                            if self.user_comm:
                                caller_role = "owner" if owner.get("is_owner") else (owner.get("role_kind") or "worker")
                                asyncio.create_task(
                                    self.user_comm.dispatch_notification(
                                        caller_role=caller_role,
                                        caller_id=owner["id"],
                                        caller_name=owner["name"],
                                        group_id=group_id,
                                        group_name=grp["name"],
                                        tier="L2",
                                        title=f"{grp['name']}：{c_title}",
                                        body=str(w_card.get("summary") or w_card.get("prompt") or c_title)[:220],
                                        action_type="choice" if c_opts else "confirm",
                                        options=c_opts,
                                        ref_kind="widget_card",
                                        ref_id=owner_msg["id"],
                                        category="cards",
                                    )
                                )
                            else:
                                self.notify_system("cards", f"{grp['name']} 有交互卡片等你确认", c_title, group_id)
                                if self.external_tools:
                                    asyncio.create_task(
                                        self.external_tools.maybe_push_owner_card_notice(
                                            scope_label=grp["name"],
                                            title=c_title,
                                            options=c_opts,
                                            kind="choice" if c_opts else "confirm",
                                        )
                                    )
                        self.recompute_group_status(group_id)

            # 9.4 Unified Platform Tool: Contact User (`contact_user`, `S17-v0.1` · Hard-Enforced 4-Tier Gate)
            elif atype == "contact_user":
                if not self.user_comm:
                    err_cu = "统一「联系用户」规则引擎尚未就绪。"
                    cu_res = {"ok": False, "status": "blocked", "error": err_cu}
                else:
                    caller_role = "owner" if owner.get("is_owner") else str(owner.get("role_kind") or "worker")
                    cu_res = await self.user_comm.dispatch_notification(
                        caller_role=caller_role,
                        caller_id=owner["id"],
                        caller_name=owner["name"],
                        group_id=group_id,
                        group_name=grp["name"],
                        tier=str(act.get("tier") or "L2"),
                        l1_subtype=str(act.get("l1Subtype") or ""),
                        title=str(act.get("title") or ""),
                        body=str(act.get("body") or act.get("text") or ""),
                        action_type=str(act.get("actionType") or "info"),
                        options=list(act.get("options") or []),
                        ref_kind="message_contact",
                        ref_id=owner_msg["id"],
                        category="approvals" if str(act.get("actionType") or "").lower() == "approval" else "cards",
                    )
                if not cu_res.get("ok"):
                    err_txt = str(cu_res.get("error") or "联系用户调用被拦截")
                    w_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "联系用户权限提醒",
                            "kind": "notice",
                            "text": err_txt,
                            "card": {"card_kind": "notice", "level": "warn", "summary": err_txt, "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, w_notice)
                else:
                    rcpt = str(cu_res.get("receipt") or "已处理联系用户请求")
                    r_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "联系用户回执",
                            "kind": "notice",
                            "text": rcpt,
                            "card": {"card_kind": "notice", "level": "info", "summary": rcpt, "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, r_notice)

            # 9.5 External Software Tool: WeChat (`wechat_send_message`, `S15-v0.1` · Risk-Gated)
            elif atype == "wechat_send_message":
                if not self.external_tools:
                    err_w = "外部软件 Tools 网关尚未启用。"
                    wx_res = {"mode": "blocked", "error": err_w}
                else:
                    wx_res = await self.external_tools.evaluate_agent_wechat_send(
                        scope_id=group_id,
                        actor_name=owner["name"],
                        target=str(act.get("target") or "owner"),
                        text=str(act.get("text") or ""),
                        reason=str(act.get("reason") or ""),
                        file_path=str(act.get("filePath") or act.get("file_path") or ""),
                        source_group=str(act.get("sourceGroup") or act.get("source_group") or ""),
                    )
                if wx_res.get("mode") == "sent":
                    n_msg = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": owner["id"],
                            "sender_name": owner["name"],
                            "sender_role": owner.get("role_title") or "",
                            "kind": "notice",
                            "text": wx_res.get("summary") or "已通过微信发送消息",
                            "card": {"card_kind": "notice", "level": "info", "summary": wx_res.get("summary") or "已通过微信发送消息", "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, n_msg)
                elif wx_res.get("mode") == "needs_confirm":
                    ext_card = wx_res["card"]
                    upd_wx = self.db.update_message(owner_msg["id"], {"card": ext_card, "needs_me": True})
                    self.emit("message_updated", {"group_id": group_id, "message": upd_wx})
                    self.notify_system("cards", f"{grp['name']} 有待确认微信发送", ext_card.get("title") or "", group_id)
                    self.recompute_group_status(group_id)
                else:
                    err_txt = wx_res.get("error") or "微信发送被拦截"
                    wx_card_built = None
                    if not self.external_tools.is_scope_authorized(group_id):
                        wx_resume_parts = []
                        if str(act.get("filePath") or act.get("file_path") or "").strip():
                            wx_resume_parts.append(f"文件 `{str(act.get('filePath') or act.get('file_path')).strip()}`")
                        if str(act.get("text") or "").strip():
                            wx_resume_parts.append(f"文字「{str(act.get('text')).strip()[:120]}」")
                        wx_resume = f"通过微信发送{'与'.join(wx_resume_parts)}" if wx_resume_parts else "通过微信发送刚才准备好的内容"
                        wx_card_built, _ = self._build_permission_change_confirm_card(
                            {
                                "targetGroup": group_id,
                                "permissionType": "external_tool",
                                "requestedValue": "authorize",
                                "connectorId": "wechat_openclaw",
                                "durationMode": "once",
                                "reason": "本协作组尚未开启微信通道授权，确认后可发送当前内容或文件",
                                "resumeInstruction": wx_resume,
                            },
                            default_group_id=group_id,
                            default_member_name=owner["name"],
                            proposer=owner["name"],
                        )
                    if wx_card_built:
                        p_msg = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": "system",
                                "sender_name": "权限调整申请",
                                "kind": "text",
                                "needs_me": True,
                                "text": "当前协作组尚未获得微信通道授权，已拦截本次外发。如需放行，请在下方选择「本次临时允许」或「后续持久生效」并确认：",
                                "card": wx_card_built,
                            }
                        )
                        self._append_and_emit_message(grp, p_msg)
                        self.notify_system("cards", f"{grp['name']} 申请开通微信通道授权", wx_card_built.get("title") or "", group_id)
                        self.recompute_group_status(group_id)
                    else:
                        w_notice = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": "system",
                                "sender_name": "外部软件权限提醒",
                                "kind": "notice",
                                "text": err_txt,
                                "card": {"card_kind": "notice", "level": "warn", "summary": err_txt, "detail": ""},
                            }
                        )
                        self._append_and_emit_message(grp, w_notice)

            # 9.5a External Web Tools (`external_web_tool_run` / `external_web_tool_cancel`)
            elif atype == "external_web_tool_run":
                if not self.external_tools:
                    err_wt = "外部网页工具引擎尚未启用。"
                    wt_res = {"mode": "blocked", "error": err_wt}
                else:
                    wt_res = self.external_tools.web_tools.evaluate_agent_web_tool_call(
                        group_id=group_id,
                        tool_id=str(act.get("toolId") or act.get("tool_id") or "google_flow"),
                        actor_member_id=owner["id"],
                        actor_name=owner["name"],
                        title=str(act.get("title") or ""),
                        prompt_text=str(act.get("prompt") or act.get("promptText") or ""),
                        reference_file=str(act.get("referenceFile") or act.get("reference_file") or ""),
                        extra_params=act.get("params") if isinstance(act.get("params"), dict) else None,
                        reason=str(act.get("reason") or ""),
                    )
                if wt_res.get("mode") == "execute_now":
                    jreq = wt_res["job_request"]
                    await self.external_tools.web_tools.start_web_tool_job(**jreq)
                elif wt_res.get("mode") == "needs_confirm":
                    ext_card = wt_res["card"]
                    cur_om = self.db.get_message(owner_msg["id"]) or owner_msg
                    if cur_om.get("card"):
                        c_msg = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": owner["id"],
                                "sender_name": owner["name"],
                                "sender_role": owner.get("role_title") or "",
                                "kind": "text",
                                "needs_me": True,
                                "text": f"准备调用外部网页工具「{ext_card.get('target_app','')}」，请核对并确认提示词后提交：",
                                "card": ext_card,
                            }
                        )
                        self._append_and_emit_message(grp, c_msg)
                    else:
                        upd_wt = self.db.update_message(owner_msg["id"], {"card": ext_card, "needs_me": True})
                        self.emit("message_updated", {"group_id": group_id, "message": upd_wt})
                    self.notify_system("cards", f"{grp['name']} 待确认外部网页任务", ext_card.get("title") or "", group_id)
                    self.recompute_group_status(group_id)
                elif wt_res.get("mode") == "unauthorized":
                    tool_obj = wt_res.get("tool") or {}
                    tid_req = str(tool_obj.get("id") or act.get("toolId") or "google_flow")
                    tname_req = str(tool_obj.get("name_zh") or tid_req)
                    resume_desc = f"调用外部网页工具「{tname_req}」执行任务「{str(act.get('title') or '').strip() or '创作任务'}」"
                    wt_perm_card, _ = self._build_permission_change_confirm_card(
                        {
                            "targetGroup": group_id,
                            "permissionType": "external_tool",
                            "requestedValue": "authorize",
                            "connectorId": tid_req,
                            "durationMode": "once",
                            "reason": f"本协作组尚未开启外部网页工具「{tname_req}」的调用授权，确认后可提交当前任务",
                            "resumeInstruction": resume_desc,
                        },
                        default_group_id=group_id,
                        default_member_name=owner["name"],
                        proposer=owner["name"],
                    )
                    if wt_perm_card:
                        p_msg = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": "system",
                                "sender_name": "权限调整申请",
                                "kind": "text",
                                "needs_me": True,
                                "text": f"当前协作组尚未获得外部网页工具「{tname_req}」授权，已拦截本次调用。如需放行，请在下方确认：",
                                "card": wt_perm_card,
                            }
                        )
                        self._append_and_emit_message(grp, p_msg)
                        self.notify_system("cards", f"{grp['name']} 申请开通 {tname_req} 授权", wt_perm_card.get("title") or "", group_id)
                        self.recompute_group_status(group_id)
                else:
                    err_wt_txt = wt_res.get("error") or "外部网页工具调用被拦截"
                    w_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "外部网页工具提醒",
                            "kind": "notice",
                            "text": err_wt_txt,
                            "card": {"card_kind": "notice", "level": "warn", "summary": err_wt_txt, "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, w_notice)

            elif atype == "external_web_tool_cancel":
                jid = str(act.get("jobId") or act.get("job_id") or "").strip()
                if jid and self.external_tools:
                    self.external_tools.web_tools.cancel_job(jid)

            # 9.5b Unified Platform Tool: Request Permission Change (mandatory user confirmation card)
            elif atype == "request_permission_change":
                p_card, p_err = self._build_permission_change_confirm_card(
                    act,
                    default_group_id=group_id,
                    default_member_name=owner["name"],
                    proposer=owner["name"],
                )
                if p_card:
                    cur_om = self.db.get_message(owner_msg["id"]) or owner_msg
                    if cur_om.get("card"):
                        p_msg = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": owner["id"],
                                "sender_name": owner["name"],
                                "sender_role": owner.get("role_title") or "",
                                "kind": "text",
                                "needs_me": True,
                                "text": "已发起权限调整申请，需经你明确确认后才会生效：",
                                "card": p_card,
                            }
                        )
                        self._append_and_emit_message(grp, p_msg)
                        ref_msg_id = p_msg["id"]
                    else:
                        upd_pm = self.db.update_message(owner_msg["id"], {"card": p_card, "needs_me": True})
                        self.emit("message_updated", {"group_id": group_id, "message": upd_pm})
                        ref_msg_id = owner_msg["id"]
                    self.recompute_group_status(group_id)
                    if self.user_comm:
                        await self.user_comm.dispatch_notification(
                            caller_role="system",
                            caller_id="system",
                            caller_name="权限调整申请",
                            group_id=group_id,
                            group_name=grp.get("name", ""),
                            tier="L2",
                            title=p_card["title"],
                            body=(
                                f"{p_card.get('action_summary', '')}。"
                                "回复「确认」可本次临时允许（任务后自动收回），回复「永久」可后续持久生效，回复「取消」则不调整。"
                            ),
                            action_type="confirm",
                            ref_kind="group_message",
                            ref_id=ref_msg_id,
                        )
                elif p_err:
                    e_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "权限调整提醒",
                            "kind": "notice",
                            "text": f"权限调整申请未生成确认卡：{p_err}",
                            "card": {"card_kind": "notice", "level": "warn", "summary": p_err, "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, e_notice)

            # 9.6 Platform Tool: Pre-Change Multi-File Safety Snapshot (`create_snapshot`, `S15-v0.2`)
            elif atype == "create_snapshot":
                folder = str(grp.get("folder_path") or "").strip()
                if not folder:
                    w_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "安全快照提醒",
                            "kind": "notice",
                            "text": "当前协作组未绑定本地项目文件夹，未能创建安全快照。",
                            "card": {"card_kind": "notice", "level": "warn", "summary": "当前协作组未绑定本地项目文件夹，未能创建安全快照。", "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, w_notice)
                else:
                    try:
                        raw_paths = act.get("paths") or act.get("rel_paths") or act.get("relPaths") or None
                        if isinstance(raw_paths, str):
                            raw_paths = [raw_paths]
                        snap = create_workspace_checkpoint(
                            folder,
                            label=str(act.get("label") or "改动前安全快照"),
                            rel_paths=raw_paths if isinstance(raw_paths, list) else None,
                            actor=owner["name"],
                        )
                        snap_card = {
                            "card_kind": "snapshot_card",
                            "status": "ready",
                            "title": f"已建立安全快照：{snap['label']}",
                            "checkpoint_id": snap["id"],
                            "label": snap["label"],
                            "file_count": snap["file_count"],
                            "total_bytes": snap["total_bytes"],
                            "files": [f.get("rel_path", "") for f in (snap.get("files") or [])[:40]],
                            "skipped": snap.get("skipped") or [],
                            "created_at": snap["created_at"],
                            "proposer": owner["name"],
                        }
                        s_msg = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": owner["id"],
                                "sender_name": owner["name"],
                                "sender_role": owner.get("role_title") or "",
                                "kind": "text",
                                "text": f"已为当前工作区建立改动前安全快照「{snap['label']}」（包含 {snap['file_count']} 个文件），如需回退可随时在下方卡片一键恢复。",
                                "card": snap_card,
                            }
                        )
                        self._append_and_emit_message(grp, s_msg)
                    except Exception as exc:
                        err_s = f"创建安全快照失败：{exc}"
                        w_notice = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": "system",
                                "sender_name": "安全快照提醒",
                                "kind": "notice",
                                "text": err_s,
                                "card": {"card_kind": "notice", "level": "warn", "summary": err_s, "detail": ""},
                            }
                        )
                        self._append_and_emit_message(grp, w_notice)

            # 9.7 Platform Tool: Cross-Layer Memory Note Recording (`record_memory`, `S15-v0.2` · S14-Aligned)
            elif atype == "record_memory":
                try:
                    sc = str(act.get("scope") or "project").strip().lower()
                    rec_res = record_memory_note(
                        db=self.db,
                        workspace_root=str(grp.get("folder_path") or ""),
                        group_id=group_id,
                        scope=sc,
                        category=str(act.get("category") or "note"),
                        text=str(act.get("text") or ""),
                        msg_no=int(owner_msg.get("msg_no") or 0),
                        actor=owner["name"],
                    )
                    lbl = "个人偏好" if sc == "global" else "项目百科"
                    n_txt = f"已记录 1 条{lbl}待整理笔记 → {rec_res.get('destination', '')}"
                    n_msg = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": owner["id"],
                            "sender_name": owner["name"],
                            "sender_role": owner.get("role_title") or "",
                            "kind": "notice",
                            "text": n_txt,
                            "card": {"card_kind": "notice", "level": "info", "summary": n_txt, "detail": str(act.get("text") or "")[:300]},
                        }
                    )
                    self._append_and_emit_message(grp, n_msg)
                except Exception as exc:
                    err_m = f"记忆笔记记录失败：{exc}"
                    w_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "记忆桥接提醒",
                            "kind": "notice",
                            "text": err_m,
                            "card": {"card_kind": "notice", "level": "warn", "summary": err_m, "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, w_notice)

            # 7. Phase-2 Project Manager live overview board (`D-35`, `S02-v0.7` Ch 5.2)
            elif atype == "pm_board":
                board = {
                    "goal_progress": str(act.get("goalProgress") or act.get("goal_progress") or ""),
                    "step_summary": str(act.get("stepSummary") or act.get("step_summary") or ""),
                    "risks": str(act.get("risks") or "无明显偏题风险"),
                    "needs_user": str(act.get("needsUser") or act.get("needs_user") or "暂无"),
                    "updated_by": owner["name"],
                    "ref_msg_no": owner_msg["msg_no"],
                    "updated_at": now_hm(),
                }
                grp = self.db.update_group(group_id, {"pm_board": board}) or grp
                self.recompute_group_status(group_id)

            # 10. Schedule continuous follow-up check (`schedule_followup` — available to Owner, PM, Worker)
            elif atype == "schedule_followup":
                ok_f, err_f, norm_f = validate_followup_spec(act, member_perm=owner.get("perm", "read"))
                if not ok_f:
                    f_warn = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "跟进回查参数拦截",
                            "kind": "notice",
                            "text": err_f,
                            "card": {"card_kind": "notice", "level": "warn", "summary": err_f, "detail": ""},
                        }
                    )
                    self._append_and_emit_message(grp, f_warn)
                else:
                    f_row = self.db.create_followup(
                        {
                            "group_id": group_id,
                            "member_id": owner["id"],
                            "member_name": owner["name"],
                            **norm_f,
                        }
                    )
                    self.db.append_group_event(group_id, "followup_scheduled", f_row)
                    f_notice = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": owner["id"],
                            "sender_name": owner["name"],
                            "kind": "notice",
                            "text": f"已登记持续跟进回查「{f_row['title']}」（每 {f_row['interval_sec']} 秒检查一次，最多 {f_row['max_attempts']} 次）。",
                            "card": {
                                "card_kind": "notice",
                                "level": "info",
                                "summary": f"已登记持续跟进：{f_row['title']}（每 {f_row['interval_sec']} 秒 · 上限 {f_row['max_attempts']} 次）",
                                "detail": f"预期处理：{f_row['expected_action']}",
                            },
                        }
                    )
                    self._append_and_emit_message(grp, f_notice)
                    self.recompute_group_status(group_id)

            # 11. Resolve/close a follow-up check (`resolve_followup`)
            elif atype == "resolve_followup":
                fid = str(act.get("followupId") or act.get("followup_id") or "").strip()
                target_f = self.db.get_followup(fid) if fid else None
                if not target_f:
                    active_fs = [x for x in self.db.list_followups(group_id, active_only=True) if x["member_id"] == owner["id"]]
                    target_f = active_fs[0] if active_fs else None
                if target_f:
                    res_act = str(act.get("action") or "complete").strip().lower()
                    res_sum = str(act.get("summary") or "已完成本次跟进核查").strip()
                    at_limit = int(target_f["attempts_used"]) >= int(target_f["max_attempts"])
                    if res_act == "defer" and at_limit:
                        res_act = "alert_user"
                        if "上限" not in res_sum:
                            res_sum = f"已达最大跟进次数上限（{target_f['max_attempts']} 次）仍未完成：{res_sum}"
                    if res_act == "defer":
                        self.db.update_followup(
                            target_f["id"],
                            {
                                "status": "active",
                                "last_probe_summary": res_sum,
                                "next_run_at": time.time() + int(target_f["interval_sec"]),
                            },
                        )
                    elif res_act == "alert_user":
                        self.db.update_followup(target_f["id"], {"status": "alerted", "last_probe_summary": res_sum})
                        al_card = {
                            "card_kind": "choice_card",
                            "status": "pending",
                            "title": f"跟进回查异常提醒：{target_f['title']}",
                            "prompt": res_sum,
                            "multi": False,
                            "allow_other": True,
                            "options": [
                                {"id": "investigate", "label": "让负责成员继续排查处理", "summary": "围绕本次异常日志定位并修复", "recommended": True},
                                {"id": "ack_stop", "label": "已知晓，结束该项跟进", "summary": "不再继续回查", "recommended": False},
                            ],
                            "proposer": owner["name"],
                        }
                        upd_al = self.db.update_message(owner_msg["id"], {"card": al_card, "needs_me": True})
                        self.emit("message_updated", {"group_id": group_id, "message": upd_al})
                        self.notify_system("errors", f"{grp['name']} 跟进回查异常", res_sum[:80], group_id)
                    else:
                        self.db.update_followup(target_f["id"], {"status": "completed", "last_probe_summary": res_sum})
                        self.notify_system("done", f"{grp['name']} 跟进事项已完成", res_sum[:80], group_id)
                    self.recompute_group_status(group_id)

            # 12. Attach method/verification checklists (`attach_checklists` · Owner)
            elif atype == "attach_checklists" and owner.get("is_owner"):
                t_name = str(act.get("targetMember") or "").lstrip("@").strip()
                target_m = next((m for m in grp.get("members", []) if m["name"] == t_name), None)
                c_ids = [str(x).strip() for x in (act.get("checklistIds") or []) if str(x).strip()]
                if target_m and c_ids:
                    t_sw = self.db.get_software(target_m["sw_id"])
                    all_chk_map = {
                        c["id"]: c
                        for c in (list(BUILTIN_CHECKLISTS) + self.db.list_custom_assets("checklist"))
                    }
                    valid_ids: list[str] = []
                    rejected_msgs: list[str] = []
                    for cid in c_ids:
                        cobj = all_chk_map.get(cid)
                        if not cobj:
                            continue
                        ok_c, err_c = validate_checklist_compatibility(t_sw, cobj.get("required_capabilities"))
                        if ok_c:
                            valid_ids.append(cid)
                        else:
                            rejected_msgs.append(f"《{cobj['title']}》：{err_c}")
                    if valid_ids:
                        merged_c = list(dict.fromkeys([*(target_m.get("checklists") or []), *valid_ids]))
                        self.db.update_member(target_m["id"], {"checklists": merged_c})
                    if rejected_msgs:
                        r_warn = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": "system",
                                "sender_name": "能力匹配提示",
                                "kind": "notice",
                                "text": "；".join(rejected_msgs),
                                "card": {"card_kind": "notice", "level": "warn", "summary": rejected_msgs[0], "detail": "\n".join(rejected_msgs)},
                            }
                        )
                        self._append_and_emit_message(grp, r_warn)
                    self.recompute_group_status(group_id)

            # 13. Create group-scoped temporary read-only member (`create_temp_member` · Owner, hard-locked `perm='read'`!)
            elif atype == "create_temp_member" and owner.get("is_owner"):
                sw_all = self.db.list_softwares()
                conn_sw = [s for s in sw_all if s["status"] == "connected"] or sw_all
                req_sw = str(act.get("swId") or act.get("sw_id") or "").strip()
                picked_sw = next((s for s in sw_all if s["id"] == req_sw), None) or (conn_sw[0] if conn_sw else None)
                if picked_sw:
                    ok_iso, iso_err = can_join_isolated_readonly(picked_sw)
                    if not ok_iso:
                        iso_w = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": "system",
                                "sender_name": "权限边界拦截",
                                "kind": "notice",
                                "text": iso_err,
                                "card": {"card_kind": "notice", "level": "warn", "summary": iso_err, "detail": ""},
                            }
                        )
                        self._append_and_emit_message(grp, iso_w)
                    else:
                        r_title = re.sub(r"(?:首席|资深|高阶|顶级|大师)", "", str(act.get("roleTitle") or "专项核查")).strip()
                        r_prompt = str(act.get("rolePrompt") or "").strip()[:400]
                        c_ids = [str(x).strip() for x in (act.get("checklistIds") or []) if str(x).strip()]
                        t_name = sanitize_member_nickname(str(act.get("memberName") or act.get("name") or ""))
                        temp_m = self.db.add_member(
                            {
                                "group_id": group_id,
                                "sw_id": picked_sw["id"],
                                "name": t_name,
                                "model": str(act.get("model") or picked_sw["default_model"]).split("\t")[0].strip(),
                                "effort": act.get("effort") if act.get("effort") in ("low", "medium", "high") else "medium",
                                "perm": "read",  # Layer-1 hard lock: always read-only until user upgrades!
                                "role_kind": "worker",
                                "workspace_mode": "shared",
                                "role_title": r_title,
                                "role_prompt": r_prompt,
                                "checklists": c_ids,
                                "is_temp": True,
                                "state": "idle" if picked_sw["status"] == "connected" else "disconnected",
                                "action_text": "空闲（本组临时只读）",
                            }
                        )
                        grp = self.db.get_group(group_id) or grp
                        t_notice = self.db.add_message(
                            {
                                "group_id": group_id,
                                "sender_id": owner["id"],
                                "sender_name": owner["name"],
                                "kind": "notice",
                                "text": f"已为本组生成临时成员 {temp_m['name']}（{r_title}，默认锁定「只能看」权限）。",
                                "card": {
                                    "card_kind": "notice",
                                    "level": "info",
                                    "summary": f"已添加本组临时成员：{temp_m['name']}（{r_title} · 默认只能看）",
                                    "detail": r_prompt,
                                },
                            }
                        )
                        self._append_and_emit_message(grp, t_notice)
                        self.recompute_group_status(group_id)

            # 14. Trigger clean session handoff (`handoff_fresh_session` · Any role for self; Owner for any member)
            elif atype == "handoff_fresh_session":
                raw_t = str(act.get("targetMember") or act.get("target_member") or "").lstrip("@").strip()
                is_self_req = (not raw_t) or (raw_t.lower() in ("self", "me")) or (raw_t == owner.get("name"))
                target_m: dict[str, Any] | None = None
                if is_self_req:
                    target_m = owner
                elif owner.get("is_owner"):
                    target_m = next((m for m in grp.get("members", []) if m["name"] == raw_t), None)
                if target_m:
                    prewritten_note = str(act.get("handoffNote") or act.get("handoff_note") or act.get("summary") or "").strip()
                    reason_txt = str(act.get("reason") or "当前对话上下文已较长或阶段完成，准备切换干净新会话").strip()
                    if prewritten_note:
                        await self.trigger_member_session_handoff(
                            group_id,
                            target_m["id"],
                            reason=reason_txt,
                            prewritten_handoff=prewritten_note,
                        )
                    else:
                        asyncio.create_task(
                            self.trigger_member_session_handoff(
                                group_id,
                                target_m["id"],
                                reason=reason_txt,
                            )
                        )

            # 15. Declare or update deliverables & 4-tier trust status (`declare_deliverables`)
            elif atype == "declare_deliverables":
                cur_g = self.db.get_group(group_id) or grp
                dlvs = list(cur_g.get("deliverables") or [])
                by_key = {(d.get("rel_path") or d.get("title")): d for d in dlvs}
                for it in act.get("items") or []:
                    if not isinstance(it, dict):
                        continue
                    title_d = str(it.get("title") or it.get("relPath") or "阶段成果").strip()
                    rel_d = str(it.get("relPath") or it.get("rel_path") or "").strip()
                    req_st = str(it.get("trustStatus") or it.get("trust_status") or "self_checked").strip()
                    if req_st not in ("draft", "self_checked", "verified"):
                        req_st = "self_checked"
                    k = rel_d or title_d
                    existing_d = by_key.get(k)
                    # Enforce anti-self-verification: author cannot mark their own deliverable `verified` (including newly declared items)!
                    if req_st == "verified" and (existing_d is None or existing_d.get("author") == owner["name"]):
                        req_st = "self_checked"
                    if existing_d:
                        existing_d["title"] = title_d
                        existing_d["trust_status"] = req_st
                        if req_st == "verified":
                            existing_d["verifier"] = owner["name"]
                        existing_d["note"] = str(it.get("note") or existing_d.get("note") or "")
                        existing_d["msg_no"] = owner_msg["msg_no"]
                        existing_d["updated_at"] = now_hm()
                    else:
                        dlvs.append(
                            {
                                "id": f"dlv-{uuid.uuid4().hex[:6]}",
                                "title": title_d,
                                "rel_path": rel_d,
                                "author": owner["name"],
                                "verifier": owner["name"] if req_st == "verified" else "",
                                "msg_no": owner_msg["msg_no"],
                                "trust_status": req_st,
                                "note": str(it.get("note") or ""),
                                "updated_at": now_hm(),
                            }
                        )
                grp = self.db.update_group(group_id, {"deliverables": dlvs}) or grp
                self.recompute_group_status(group_id)

            # 16. Propose saving a useful checklist/template at completion (`propose_save_asset` · Owner)
            elif atype == "propose_save_asset" and owner.get("is_owner"):
                cur_g = self.db.get_group(group_id) or grp
                has_verified = any(d.get("trust_status") in ("verified", "accepted") for d in (cur_g.get("deliverables") or []))
                low_rework = all(int(m.get("rework_count") or 0) <= 1 for m in (cur_g.get("members") or []))
                if has_verified and low_rework:
                    a_title = str(act.get("title") or "新总结 Skill").strip()
                    existing_titles = {c["title"] for c in (list(BUILTIN_CHECKLISTS) + self.db.list_custom_assets("checklist"))}
                    if a_title not in existing_titles:
                        save_card = {
                            "card_kind": "checklist_card",
                            "status": "pending",
                            "title": f"是否保存本次好用的 Skill：《{a_title}》？",
                            "summary": "本组成果已通过核对且返工不超过 1 次；确认勾选后将存入你的本地 Skills 库（默认只读）。",
                            "confirm_label": "保存到我的 Skills",
                            "items": [
                                {"id": f"step-{i+1}", "label": str(s), "detail": "", "checked": True}
                                for i, s in enumerate((act.get("steps") or [])[:6])
                            ],
                            "promote_asset_payload": {
                                "title": a_title,
                                "steps": list(act.get("steps") or []),
                                "anti_examples": list(act.get("antiExamples") or []),
                            },
                            "proposer": owner["name"],
                        }
                        upd_sv = self.db.update_message(owner_msg["id"], {"card": save_card, "needs_me": True})
                        self.emit("message_updated", {"group_id": group_id, "message": upd_sv})
                        self.recompute_group_status(group_id)

            # 17. Isolated multi-member comparison (`run_isolated_comparison` · Owner)
            elif atype == "run_isolated_comparison" and owner.get("is_owner"):
                p_brief = str(act.get("promptBrief") or act.get("prompt_brief") or "").strip()
                m_names = [str(x).lstrip("@").strip() for x in (act.get("memberNames") or []) if str(x).strip()]
                t_sec = int(act.get("timeoutSec") or 180)
                if p_brief:
                    asyncio.create_task(
                        self.run_quick_collab_action(
                            group_id,
                            action_kind="isolated_compare",
                            prompt_text=p_brief,
                            member_names=m_names,
                            timeout_sec=t_sec,
                        )
                    )

        # Fallback (`S03-v1.4` Ch 3.3): If Group Owner directly addressed `@member_name` at the start of a line
        # when answering a user request without emitting `dispatch_step`, route it by idle/running state too!
        if owner.get("is_owner") and mode != "manual" and direct_from_user:
            cur_om = self.db.get_message(owner_msg["id"]) or owner_msg
            if cur_om and not cur_om.get("needs_me"):
                om_txt = str(cur_om.get("text") or "")
                grp_now = self.db.get_group(group_id) or grp
                cand_members = [
                    m
                    for m in (grp_now.get("members") or [])
                    if not m.get("is_owner")
                    and m["id"] not in dispatched_member_ids
                    and m["id"] not in stopped_member_ids
                ]
                for cm in sorted(cand_members, key=lambda x: len(x.get("name") or ""), reverse=True):
                    pat = rf"(?:^|\n)\s*(?:[-*•]\s*)?@{re.escape(cm['name'])}(?=$|[\s：:，,。！!])"
                    if re.search(pat, om_txt):
                        dispatched_member_ids.add(cm["id"])
                        await self._queue_or_dispatch_owner_delegation(
                            grp=grp_now,
                            owner=owner,
                            owner_msg=cur_om,
                            target_member=cm,
                            step_index=-1,
                            raw_brief=None,
                            interrupt_running=False,
                        )
                        cur_om = self.db.get_message(owner_msg["id"]) or cur_om
                        grp = self.db.get_group(group_id) or grp

        # Clear auto_paused_for_user if owner just finished handling user's interjection
        if grp.get("auto_paused_for_user") and direct_from_user:
            self.db.update_group(group_id, {"auto_paused_for_user": False})

        # Check if all steps just finished -> system notification
        fresh_g = self.db.get_group(group_id)
        if fresh_g:
            plan = fresh_g.get("plan") or []
            if plan and all(s.get("status") == "done" for s in plan):
                self.notify_system("done", f"「{fresh_g['name']}」全部规划步骤已完成", fresh_g["goal"][:60], group_id)

    async def _queue_or_dispatch_owner_delegation(
        self,
        *,
        grp: dict[str, Any],
        owner: dict[str, Any],
        owner_msg: dict[str, Any],
        target_member: dict[str, Any],
        step_index: int = -1,
        raw_brief: dict[str, Any] | None = None,
        interrupt_running: bool = False,
    ) -> None:
        """
        Route Owner's delegation to `target_member` (`S03-v1.4` Ch 3.3):
        - Ensures `owner_msg` visibly points to `@target_member` (and attaches verified `brief` if present);
        - If `target_member` is `idle` -> wakes `target_member` immediately and marks `delivery` `"delivered"`;
        - If `target_member` is `running` -> does NOT disturb it (unless `interrupt_running` is True), queues the assignment
          on `target_member["queue"]` with `brief` preserved, and marks `owner_msg["delivery"]` `"queued"` so the user gets
          a one-click manual `[立刻打断并发送]` button right below `owner_msg` AND in the composer queue dock!
        """
        group_id = grp["id"]
        fresh_target = self.db.get_member(target_member["id"]) or target_member
        cur_msg = self.db.get_message(owner_msg["id"]) or owner_msg
        cur_txt = str(cur_msg.get("text") or "").strip()
        mention_tok = f"@{fresh_target['name']}"
        if mention_tok not in cur_txt:
            cur_txt = f"{mention_tok} {cur_txt}".strip()

        verified_brief = cur_msg.get("brief")
        if raw_brief and grp.get("owner_orchestrate", True):
            all_msgs = self.db.list_messages(group_id)
            msg_by_no = {int(m["msg_no"]): m for m in all_msgs}
            verified_brief, _ = verify_brief_quotes(raw_brief, msg_by_no)

        task_txt = ""
        if raw_brief:
            t_val = raw_brief.get("task")
            task_txt = t_val.get("summary", "") if isinstance(t_val, dict) else str(t_val or "")
        if not task_txt:
            task_txt = cur_txt

        sw_t = self.db.get_software(fresh_target["sw_id"])
        is_busy = self._is_member_busy_now(group_id, fresh_target)
        was_interrupted_now = False
        if is_busy and interrupt_running and owner.get("is_owner"):
            await self.interrupt_member(group_id, fresh_target["id"])
            fresh_target = self.db.get_member(target_member["id"]) or fresh_target
            is_busy = False
            was_interrupted_now = True

        dlv = dict(cur_msg.get("delivery") or {})
        use_brief = raw_brief if (raw_brief and grp.get("owner_orchestrate", True)) else None

        if not sw_t or sw_t.get("status") != "connected":
            q_list = list(fresh_target.get("queue") or [])
            q_item = {
                "id": f"q-{uuid.uuid4().hex[:8]}",
                "staged": False,
                "from_owner": True,
                "user_msg_id": cur_msg["id"],
                "msg_no": cur_msg["msg_no"],
                "text": f"群主 `{owner['name']}` 交办给 @{fresh_target['name']}：{task_txt}",
                "quote": None,
                "annotations": [],
                "forwarded_msg_nos": [],
                "files": [],
                "brief": use_brief,
                "queued_at": time.time(),
                "time_str": now_hm(),
                "wait_group_busy": False,
            }
            q_list.append(q_item)
            self.db.update_member(fresh_target["id"], {"queue": q_list, "state": "disconnected", "action_text": "未连接"})
            dlv[fresh_target["name"]] = {
                "member_id": fresh_target["id"],
                "status": "disconnected_queued",
                "label": f"@{fresh_target['name']} 未连接，连上后自动送达",
                "queue_id": q_item["id"],
            }
            upd_m = self.db.update_message(cur_msg["id"], {"text": cur_txt, "brief": verified_brief, "delivery": dlv})
            self.emit("message_updated", {"group_id": group_id, "message": upd_m})
            self.recompute_group_status(group_id)
            return

        if fresh_target.get("state") == "paused" or grp.get("all_paused"):
            q_list = list(fresh_target.get("queue") or [])
            q_item = {
                "id": f"q-{uuid.uuid4().hex[:8]}",
                "staged": False,
                "from_owner": True,
                "user_msg_id": cur_msg["id"],
                "msg_no": cur_msg["msg_no"],
                "text": f"群主 `{owner['name']}` 交办给 @{fresh_target['name']}：{task_txt}",
                "quote": None,
                "annotations": [],
                "forwarded_msg_nos": [],
                "files": [],
                "brief": use_brief,
                "queued_at": time.time(),
                "time_str": now_hm(),
                "wait_group_busy": False,
            }
            q_list.append(q_item)
            self.db.update_member(fresh_target["id"], {"queue": q_list})
            dlv[fresh_target["name"]] = {
                "member_id": fresh_target["id"],
                "status": "paused_queued",
                "label": f"@{fresh_target['name']} 已暂停，恢复后自动送达",
                "queue_id": q_item["id"],
            }
            upd_m = self.db.update_message(cur_msg["id"], {"text": cur_txt, "brief": verified_brief, "delivery": dlv})
            self.emit("message_updated", {"group_id": group_id, "message": upd_m})
            self.recompute_group_status(group_id)
            return

        if is_busy:
            q_list = list(fresh_target.get("queue") or [])
            q_item = {
                "id": f"q-{uuid.uuid4().hex[:8]}",
                "staged": False,
                "from_owner": True,
                "user_msg_id": cur_msg["id"],
                "msg_no": cur_msg["msg_no"],
                "text": f"群主 `{owner['name']}` 交办给 @{fresh_target['name']}：{task_txt}",
                "quote": None,
                "annotations": [],
                "forwarded_msg_nos": [],
                "files": [],
                "brief": use_brief,
                "queued_at": time.time(),
                "time_str": now_hm(),
                "wait_group_busy": False,
            }
            q_list.append(q_item)
            self.db.update_member(fresh_target["id"], {"queue": q_list})
            dlv[fresh_target["name"]] = {
                "member_id": fresh_target["id"],
                "status": "queued",
                "label": f"@{fresh_target['name']} 正在运行，已排入队列（本轮结束后自动送达）",
                "queue_id": q_item["id"],
                "queued_at": q_item["queued_at"],
            }
            upd_m = self.db.update_message(cur_msg["id"], {"text": cur_txt, "brief": verified_brief, "delivery": dlv})
            self.emit("message_updated", {"group_id": group_id, "message": upd_m})
            self.recompute_group_status(group_id)
            return

        # Target member is IDLE -> update plan step if applicable and wake immediately!
        plan = list(grp.get("plan") or [])
        if 0 <= step_index < len(plan) and plan[step_index].get("status") == "todo":
            plan[step_index]["status"] = "doing"
            grp = self.db.update_group(group_id, {"plan": plan}) or grp

        dlv[fresh_target["name"]] = {
            "member_id": fresh_target["id"],
            "status": "delivered",
            "label": (
                f"已立刻打断并唤起 @{fresh_target['name']}"
                if was_interrupted_now
                else f"已唤起 @{fresh_target['name']} 开始执行"
            ),
        }
        upd_m = self.db.update_message(cur_msg["id"], {"text": cur_txt, "brief": verified_brief, "delivery": dlv}) or cur_msg
        self.emit("message_updated", {"group_id": group_id, "message": upd_m})
        self.db.update_member(fresh_target["id"], {"state": "running", "action_text": "正在读取群主任务"})
        self.recompute_group_status(group_id)

        t = asyncio.create_task(
            self._run_member_turn_pipeline(
                group_id=group_id,
                member_id=fresh_target["id"],
                user_msg_ids=[upd_m["id"]],
                direct_texts=[f"群主 `{owner['name']}` 请你执行：{task_txt}"],
                quote_obj=None,
                forwarded_msg_nos=[],
                brief=use_brief,
                direct_from_user=False,
            )
        )
        self._member_tasks[fresh_target["id"]] = t

    async def _dispatch_owner_brief_to_member(
        self,
        group: dict[str, Any],
        owner: dict[str, Any],
        target_member: dict[str, Any],
        step_index: int,
        raw_brief: dict[str, Any],
        existing_owner_msg: dict[str, Any] | None = None,
    ) -> None:
        all_msgs = self.db.list_messages(group["id"])
        msg_by_no = {int(m["msg_no"]): m for m in all_msgs}
        verified_brief, _ = verify_brief_quotes(raw_brief, msg_by_no) if group.get("owner_orchestrate", True) else (None, [])

        if existing_owner_msg:
            if verified_brief:
                upd = self.db.update_message(existing_owner_msg["id"], {"brief": verified_brief})
                self.emit("message_updated", {"group_id": group["id"], "message": upd})
            dispatch_msg = existing_owner_msg
        else:
            dispatch_msg = self.db.add_message(
                {
                    "group_id": group["id"],
                    "sender_id": owner["id"],
                    "sender_name": owner["name"],
                    "sender_role": owner.get("role_title") or "群主",
                    "sw_id": owner["sw_id"],
                    "model_label": owner["model"],
                    "kind": "chat",
                    "text": f"@{target_member['name']} 请开始执行第 {step_index + 1} 步：{raw_brief.get('task', '')}",
                    "brief": verified_brief,
                }
            )
            self._append_and_emit_message(group, dispatch_msg)

        t = asyncio.create_task(
            self._run_member_turn_pipeline(
                group_id=group["id"],
                member_id=target_member["id"],
                user_msg_ids=[dispatch_msg["id"]],
                direct_texts=[f"群主 `{owner['name']}` 请你执行：{raw_brief.get('task', '')}"],
                quote_obj=None,
                forwarded_msg_nos=[],
                brief=raw_brief if group.get("owner_orchestrate", True) else None,
                direct_from_user=False,
            )
        )
        self._member_tasks[target_member["id"]] = t

    def _record_deferred_worker_completion(self, group_id: str, worker_id: str, msg_id: str) -> None:
        bucket = self._deferred_worker_completions.setdefault(group_id, [])
        if all(existing_mid != msg_id for _, existing_mid in bucket):
            bucket.append((worker_id, msg_id))

    async def _after_worker_finished(self, group_id: str, worker: dict[str, Any], worker_msg: dict[str, Any]) -> None:
        """Handle mutual `@` mentions (with >6 pingpong loop guard) or wake Group Owner in auto-dispatch modes."""
        grp = self.db.get_group(group_id)
        if not grp or grp.get("all_paused"):
            return
        fresh_msg = self.db.get_message(worker_msg["id"]) or worker_msg
        if fresh_msg.get("needs_me"):
            # Worker emitted a pending interactive card awaiting user action -> do NOT spin Owner (`S08` Ch 4)!
            self.recompute_group_status(group_id)
            return
        if grp.get("auto_paused_for_user"):
            self._record_deferred_worker_completion(group_id, worker["id"], fresh_msg["id"])
            return
        members = [self.db.get_member(m["id"]) or m for m in (grp.get("members") or [])]
        by_name = {m["name"]: m for m in members}

        # Check if worker explicitly `@` mentioned another member (including Chinese role nicknames per `D-51` / `S19`)
        mentioned = [by_name[tok] for tok in re.findall(r"@([A-Za-z0-9_\-\u4e00-\u9fa5]+)", worker_msg.get("text", "")) if tok in by_name and by_name[tok]["id"] != worker["id"]]
        if mentioned:
            cnt = self._pingpong_counter.get(group_id, 0) + 1
            self._pingpong_counter[group_id] = cnt
            if cnt > 6:
                loop_notice = self.db.add_message(
                    {
                        "group_id": group_id,
                        "sender_id": "system",
                        "sender_name": "死循环保护",
                        "kind": "notice",
                        "text": f"成员之间已连续互相点名 {cnt} 轮且规划状态未推进，已自动暂停来回讨论。",
                        "needs_me": True,
                        "card": {
                            "card_kind": "notice",
                            "level": "warn",
                            "summary": f"⚠️ 成员来回讨论已满 {cnt} 轮仍无定论，已自动暂停等你处理",
                            "detail": "你可以直接拍板决定，或点名让群主输出方案对比确认卡。",
                        },
                    }
                )
                self._append_and_emit_message(grp, loop_notice)
                return
            nxt = self.db.get_member(mentioned[0]["id"]) or mentioned[0]
            if self._is_member_busy_now(group_id, nxt):
                q_list = list(nxt.get("queue") or [])
                q_list.append(
                    {
                        "id": f"q-{uuid.uuid4().hex[:8]}",
                        "staged": True,
                        "user_msg_id": worker_msg["id"],
                        "text": f"成员 `{worker['name']}` 在 #{worker_msg['msg_no']} 点名了你：{worker_msg['text'][:400]}",
                        "quote": None,
                        "annotations": [],
                        "forwarded_msg_nos": [],
                        "files": [],
                        "queued_at": time.time(),
                        "time_str": now_hm(),
                        "wait_group_busy": False,
                    }
                )
                self.db.update_member(nxt["id"], {"queue": q_list})
                return
            t_nxt = asyncio.create_task(
                self._run_member_turn_pipeline(
                    group_id=group_id,
                    member_id=nxt["id"],
                    user_msg_ids=[worker_msg["id"]],
                    direct_texts=[f"成员 `{worker['name']}` 在 #{worker_msg['msg_no']} 点名了你：{worker_msg['text'][:400]}"],
                    quote_obj=None,
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=False,
                )
            )
            self._member_tasks[nxt["id"]] = t_nxt
            return

        # In `plan | decide | full`, wake dedicated Project Manager (`pm`) if present, else Group Owner (`D-35`, #07)!
        if grp.get("dispatch_mode") in ("plan", "decide", "full"):
            def _build_acceptance_wakeup(role_label: str, pm_board_clause: str) -> str:
                return render_prompt(
                    "acceptance_wakeup",
                    {
                        "worker_name": worker["name"],
                        "msg_no": worker_msg["msg_no"],
                        "role_label": role_label,
                        "pm_board_clause": pm_board_clause,
                    },
                    db=self.db,
                )

            pm_member = next((m for m in members if m.get("role_kind") == "pm" and not m.get("is_owner")), None)
            if pm_member:
                if not self._is_member_busy_now(group_id, pm_member) and pm_member.get("state") == "idle":
                    t_pm = asyncio.create_task(
                        self._trigger_coordinator_followup(
                            group_id,
                            pm_member["id"],
                            _build_acceptance_wakeup("Project Manager", ", emit `pm_board` to refresh the summary"),
                        )
                    )
                    self._member_tasks[pm_member["id"]] = t_pm
                else:
                    self._record_deferred_worker_completion(group_id, worker["id"], fresh_msg["id"])
                return
            owner = next((m for m in members if m.get("is_owner")), None)
            if owner:
                if not self._is_member_busy_now(group_id, owner) and owner.get("state") == "idle":
                    t_ow = asyncio.create_task(
                        self._trigger_owner_followup(
                            group_id,
                            _build_acceptance_wakeup("Group Owner", ""),
                        )
                    )
                    self._member_tasks[owner["id"]] = t_ow
                else:
                    self._record_deferred_worker_completion(group_id, worker["id"], fresh_msg["id"])

    async def _trigger_coordinator_followup(self, group_id: str, coord_member_id: str, reason: str) -> None:
        grp = self.db.get_group(group_id)
        m = self.db.get_member(coord_member_id)
        if not grp or not m or grp.get("all_paused") or self._is_member_busy_now(group_id, m):
            return
        cur_task = asyncio.current_task()
        if cur_task:
            self._member_tasks[coord_member_id] = cur_task
        await self._run_member_turn_pipeline(
            group_id=group_id,
            member_id=coord_member_id,
            user_msg_ids=[],
            direct_texts=[reason],
            quote_obj=None,
            forwarded_msg_nos=[],
            brief=None,
            direct_from_user=False,
            effective_perm_override="read",
        )

    async def request_pm_board_refresh(self, group_id: str) -> dict[str, Any]:
        """Trigger PM (or Owner if no dedicated PM) to refresh `pm_board`, with instant deterministic baseline."""
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        members = grp.get("members") or []
        pm = next((m for m in members if m.get("role_kind") == "pm" and not m.get("is_owner")), None) or next(
            (m for m in members if m.get("is_owner")), None
        )
        plan = grp.get("plan") or []
        done_cnt = sum(1 for s in plan if s.get("status") == "done")
        doing_s = next((s for s in plan if s.get("status") == "doing"), None)
        copies = self.workspace.inspect_isolated_copies(group_id, _group_obj=grp)
        pend_files = sum(len(c.get("files", [])) for c in copies)
        conflicts = sum(c.get("conflict_count", 0) for c in copies)
        msgs = self.db.list_messages(group_id)
        last_no = msgs[-1]["msg_no"] if msgs else 0
        needs_u = [f"#{m['msg_no']} 待拍板卡片" for m in msgs if m.get("needs_me")]
        if grp.get("pending_approval"):
            needs_u.append("顶栏待批准命令")

        instant_board = {
            "goal_progress": f"已完成 {done_cnt}/{len(plan)} 步" + (f"（最新消息 #{last_no}）" if last_no else ""),
            "step_summary": f"正在推进：{doing_s['title']}（负责：{doing_s.get('owner') or '待定'}）" if doing_s else ("全部步骤已完成" if (plan and done_cnt == len(plan)) else "等待规划推进"),
            "risks": f"有 {conflicts} 个独立副本文件存在同文件冲突待选择" if conflicts else (f"有 {pend_files} 个独立副本改动文件待合并" if pend_files else "各成员改动无冲突"),
            "needs_user": "；".join(needs_u) if needs_u else "当前无需你介入拍板",
            "updated_by": pm["name"] if pm else "平台汇总",
            "ref_msg_no": last_no,
            "updated_at": now_hm(),
        }
        grp = self.db.update_group(group_id, {"pm_board": instant_board}) or grp
        self.recompute_group_status(group_id)
        if pm and pm.get("state") == "idle":
            sw = self.db.get_software(pm["sw_id"])
            if sw and sw["status"] == "connected":
                asyncio.create_task(
                    self._trigger_coordinator_followup(
                        group_id,
                        pm["id"],
                        get_effective_prompt("pm_board_refresh", db=self.db),
                    )
                )
        return {"ok": True, "pm_board": instant_board, "group": self._enrich_group_for_client(grp)}

    async def _trigger_owner_followup(self, group_id: str, reason: str) -> None:
        grp = self.db.get_group(group_id)
        if not grp or grp.get("all_paused"):
            return
        owner = next((m for m in grp.get("members", []) if m.get("is_owner")), None)
        if not owner or self._is_member_busy_now(group_id, owner):
            return
        cur_task = asyncio.current_task()
        if cur_task:
            self._member_tasks[owner["id"]] = cur_task
        await self._run_member_turn_pipeline(
            group_id=group_id,
            member_id=owner["id"],
            user_msg_ids=[],
            direct_texts=[reason],
            quote_obj=None,
            forwarded_msg_nos=[],
            brief=None,
            direct_from_user=False,
            effective_perm_override="read",
        )

    # -------------------- Command Approval, Disagreement Selection & Undo Rollback --------------------
    def resolve_command_approval(
        self, group_id: str, allow: bool, note: str = "", approval_id: str = ""
    ) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        q_aps = list(grp.get("pending_approvals") or [])
        if grp.get("pending_approval") and all(a.get("id") != grp["pending_approval"].get("id") for a in q_aps):
            q_aps.insert(0, grp["pending_approval"])
        if not q_aps:
            return {"ok": False, "error": "当前没有待批准的命令"}

        target_ap = next((a for a in q_aps if approval_id and a.get("id") == approval_id), None) or q_aps[0]
        ap_id = str(target_ap.get("id") or "")
        rem_aps = [a for a in q_aps if a.get("id") != ap_id]

        fut = self._approval_futures.pop(ap_id, None) or self._approval_futures.pop(group_id, None)
        if fut and not fut.done():
            fut.set_result({"allow": allow, "note": note})
        self.db.update_group(
            group_id,
            {
                "pending_approvals": rem_aps,
                "pending_approval": rem_aps[0] if rem_aps else None,
            },
        )
        self.db.append_group_event(
            group_id,
            "approval_resolved",
            {"id": ap_id, "allow": allow, "note": note, "member_name": target_ap.get("member_name", "")},
        )
        ap = target_ap

        verdict = "已允许" if allow else f"已拒绝{('（原因：' + note + '）') if note else ''}"
        n_msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": "system",
                "sender_name": "命令审批记录",
                "kind": "notice",
                "text": f"你{verdict} {ap.get('member_name', '')} 执行命令：`{ap.get('command', '')}`",
                "card": {
                    "card_kind": "notice",
                    "level": "info" if allow else "warn",
                    "summary": f"{verdict} {ap.get('member_name', '')} 运行命令",
                    "detail": f"命令：{ap.get('command', '')}\n目录：{ap.get('cwd', '')}",
                },
            }
        )
        self._append_and_emit_message(grp, n_msg)
        if self.user_comm and ap_id:
            self.user_comm.mark_handled(ref_id=ap_id, handled_via="desktop")
        updated = self.recompute_group_status(group_id)
        return {"ok": True, "group": self._enrich_group_for_client(updated) if updated else None}

    async def resolve_disagree_card(self, group_id: str, msg_id: str, selected_id: str, note: str = "") -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        msg = self.db.get_message(msg_id)
        if not grp or not msg or not msg.get("card"):
            return {"ok": False, "error": "未找到方案对比卡"}
        card = dict(msg["card"])
        card["status"] = "confirmed"
        card["selected_id"] = selected_id
        card["user_note"] = note
        chosen = next((o for o in (card.get("options") or []) if o.get("id") == selected_id), {"label": f"方案 {selected_id}"})
        # Record subtle positive preference signal (`compare_win`) for winning option's member model (`S15-v0.2`)
        opt_label = str(chosen.get("label") or chosen.get("author") or "")
        for gm in grp.get("members") or []:
            if gm.get("name") and gm["name"] in opt_label:
                self.record_subtle_model_feedback(
                    sw_id=gm.get("sw_id", ""),
                    model_id=gm.get("model", ""),
                    effort=gm.get("effort", ""),
                    role_kind=gm.get("role_kind", "worker"),
                    role_title=gm.get("role_title", ""),
                    text=opt_label,
                    signal_type="compare_win",
                    group_id=group_id,
                    msg_no=int(msg.get("msg_no") or 0),
                    note=f"方案对比胜出：{opt_label[:80]}",
                )
                break
        consensus = list(grp.get("consensus") or [])
        is_custom = str(selected_id or "").strip() == "自定义方案"
        if is_custom and note:
            consensus.append(f"【用户拍板 #{msg['msg_no']}】按用户自选方向推进：{note}")
        else:
            consensus.append(f"【用户拍板 #{msg['msg_no']}】选用 {chosen.get('label', selected_id)}" + (f"（补充要求：{note}）" if note else ""))
        self.db.update_group(group_id, {"consensus": consensus})
        upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
        self.emit("message_updated", {"group_id": group_id, "message": upd})
        if self.user_comm:
            self.user_comm.mark_handled(ref_id=msg_id, handled_via="desktop")
        self.recompute_group_status(group_id)
        if grp.get("dispatch_mode") != "manual":
            if is_custom and note:
                followup_msg = f"用户没有选预设方案，而是要求按自己的方向推进：{note}。请直接围绕该自选方向继续推进。"
            else:
                followup_msg = f"用户已在对比卡中选择「{chosen.get('label', selected_id)}」{('，补充说明：' + note) if note else ''}，请继续推进。"
            asyncio.create_task(self._trigger_owner_followup(group_id, followup_msg))
        return {"ok": True, "message": upd}

    def preview_undo_decision(self, group_id: str, notice_msg_id: str) -> dict[str, Any]:
        msg = self.db.get_message(notice_msg_id)
        if not msg or not msg.get("card"):
            return {"ok": False, "error": "未找到对应的代做决定记录"}
        u_info = (msg["card"] or {}).get("undo_decision") or {}
        dec_no = int(u_info.get("decision_msg_no", 0))
        snaps = self.db.list_snapshots_after_msg(group_id, dec_no)
        by_path: dict[str, dict[str, Any]] = {}
        for s in snaps:
            rp = s["rel_path"]
            if rp not in by_path:
                by_path[rp] = {
                    "rel_path": rp,
                    "member_name": s["member_name"],
                    "msg_no": s["msg_no"],
                    "action_type": s["action_type"],
                    "time_str": s["time_str"],
                }
        return {"ok": True, "decision_msg_no": dec_no, "modified_files": list(by_path.values())}

    def execute_undo_decision(self, group_id: str, notice_msg_id: str, rollback_paths: list[str]) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        msg = self.db.get_message(notice_msg_id)
        if not grp or not msg or not msg.get("card"):
            return {"ok": False, "error": "未找到对应的代做决定记录"}
        card = dict(msg["card"])
        u_info = dict(card.get("undo_decision") or {})
        dec_no = int(u_info.get("decision_msg_no", 0))
        disagree_msg_id = u_info.get("disagree_msg_id", "")
        c_entry = u_info.get("consensus_entry", "")

        rolled = self.workspace.rollback_files_after_decision(group_id, dec_no, rollback_paths) if rollback_paths else []

        # Remove the auto-decision entry from group consensus
        consensus = [c for c in (grp.get("consensus") or []) if c != c_entry and f"#{dec_no}" not in c]
        self.db.update_group(group_id, {"consensus": consensus})

        # Re-open the original disagreement comparison card (`S03` Ch 8 Step 3)!
        if disagree_msg_id:
            d_msg = self.db.get_message(disagree_msg_id)
            if d_msg and d_msg.get("card"):
                d_card = dict(d_msg["card"])
                d_card["status"] = "pending"
                d_card["selected_id"] = ""
                upd_d = self.db.update_message(disagree_msg_id, {"card": d_card, "needs_me": True})
                self.emit("message_updated", {"group_id": group_id, "message": upd_d})

        u_info["undone"] = True
        card["undo_decision"] = u_info
        card["summary"] = card.get("summary", "") + "（已撤回）"
        upd_n = self.db.update_message(notice_msg_id, {"card": card})
        self.emit("message_updated", {"group_id": group_id, "message": upd_n})

        rb_detail = f"已回滚文件：{', '.join(rolled)}" if rolled else "本次未回滚任何文件（保留当前文件内容）"
        log_msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": "system",
                "sender_name": "群通知",
                "kind": "notice",
                "text": f"已撤回群主在 #{dec_no} 代做的决定，{rb_detail}；原对比确认卡已重新打开等你选择。",
                "card": {
                    "card_kind": "notice",
                    "level": "important",
                    "summary": f"已撤回群主代做的决定（{rb_detail}）",
                    "detail": "相关成员下一轮将收到文件已回滚需重新读取的提醒。",
                },
            }
        )
        self._append_and_emit_message(grp, log_msg)
        if rolled:
            self.emit("files_updated", {"group_id": group_id, "files": self.workspace.list_workspace_files_and_tree(group_id)})
        updated_g = self.recompute_group_status(group_id)
        return {"ok": True, "rolled_back": rolled, "group": self._enrich_group_for_client(updated_g) if updated_g else None}

    def vote_preference_observation(self, group_id: str, msg_id: str, accept: bool) -> dict[str, Any]:
        """Handle lightweight `[对] [不对]` click on a message's preference observation tag (`D-11`)."""
        msg = self.db.get_message(msg_id)
        if not msg or not msg.get("pref_tag"):
            return {"ok": False, "error": "未找到偏好记录标签"}
        tag = dict(msg["pref_tag"])
        tag["vote"] = "up" if accept else "down"
        upd = self.db.update_message(msg_id, {"pref_tag": tag})
        self.emit("message_updated", {"group_id": group_id, "message": upd})
        sender_mem = self.db.get_member(msg.get("sender_id") or "")
        if sender_mem or msg.get("model_label"):
            self.record_subtle_model_feedback(
                sw_id=(sender_mem or {}).get("sw_id") or msg.get("sw_id", ""),
                model_id=(sender_mem or {}).get("model") or msg.get("model_label", ""),
                effort=(sender_mem or {}).get("effort", ""),
                role_kind=(sender_mem or {}).get("role_kind", ""),
                role_title=(sender_mem or {}).get("role_title") or msg.get("sender_role", ""),
                text=msg.get("text", "")[:200],
                signal_type="thumbs_up" if accept else "thumbs_down",
                group_id=group_id,
                msg_no=int(msg.get("msg_no") or 0),
                note=str(tag.get("text") or "")[:120],
            )
        if not accept:
            cur_p = self.db.get_current_preferences()
            notes = [n for n in (cur_p.get("pending_notes") or []) if n.get("id") != tag.get("id") and n.get("text") != tag.get("text")]
            self.db.update_pending_preference_notes(notes)
        return {"ok": True, "message": upd}

    def record_message_dislike_memory(self, group_id: str, msg_id: str, reason: str = "") -> dict[str, Any]:
        """Record a negative preference / dislike candidate from an AI reply into `pending_notes` for Global Butler confirmation (`S14-v0.3`)."""
        grp = self.db.get_group(group_id)
        msg = self.db.get_message(msg_id)
        if not grp or not msg:
            return {"ok": False, "error": "未找到对应消息"}
        clean_reason = sanitize_objective_profile_text(str(reason or "").strip())
        snippet = sanitize_objective_profile_text(str(msg.get("text") or "").strip().replace("\n", " ")[:90])
        cand_text = (
            clean_reason[:200]
            if clean_reason
            else f"避免类似回复做法（参考「{grp['name']}」#{msg.get('msg_no', 0)} {msg.get('sender_name', 'AI')}：{snippet}）"[:220]
        )
        if is_ephemeral_task_constraint(cand_text):
            return {"ok": False, "error": "该内容属于仅限当次的临时限制，无需记入长期个人偏好"}

        meta = dict(msg.get("exec_meta") or {})
        meta["dislike_recorded"] = True
        if clean_reason:
            meta["dislike_reason"] = clean_reason[:120]
        upd = self.db.update_message(msg_id, {"exec_meta": meta})
        if upd:
            self.emit("message_updated", {"group_id": group_id, "message": upd})

        sender_mem = self.db.get_member(msg.get("sender_id") or "")
        if sender_mem or msg.get("model_label"):
            self.record_subtle_model_feedback(
                sw_id=(sender_mem or {}).get("sw_id") or msg.get("sw_id", ""),
                model_id=(sender_mem or {}).get("model") or msg.get("model_label", ""),
                effort=(sender_mem or {}).get("effort", ""),
                role_kind=(sender_mem or {}).get("role_kind", ""),
                role_title=(sender_mem or {}).get("role_title") or msg.get("sender_role", ""),
                text=msg.get("text", "")[:200],
                signal_type="thumbs_down",
                group_id=group_id,
                msg_no=int(msg.get("msg_no") or 0),
                note=cand_text[:120],
            )

        cur_pref = self.db.get_current_preferences() or {}
        pending = list(cur_pref.get("pending_notes") or [])
        existing_txts = {str(x.get("text") or "").strip() for x in pending}
        sec = normalize_global_profile_sections(cur_pref)
        formal_txts = set(sec.get("dislikes") or []) | {str(r.get("text") or "") for r in (sec.get("forbidden_rules") or [])}
        queued = False
        if cand_text not in existing_txts and cand_text not in formal_txts:
            pending.append(
                {
                    "id": f"mem-{uuid.uuid4().hex[:8]}",
                    "category": "forbidden" if ("禁止" in cand_text or "严禁" in cand_text) else "dislike",
                    "text": cand_text,
                    "source": f"{grp['name']} #{msg.get('msg_no', 0)}",
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
            self.db.update_pending_preference_notes(pending)
            self.emit("preferences_updated", {"preferences": self.db.get_current_preferences()})
            queued = True
        return {"ok": True, "queued": queued, "pending_count": len(pending), "message": upd}

    def has_any_running_activity(self) -> bool:
        """Return True if Butler or any member in any active group is currently running/writing."""
        if self.is_butler_running():
            return True
        if any(not t.done() for t in self._member_tasks.values()):
            return True
        for grp in self.db.list_groups(include_archived=False):
            for m in grp.get("members") or []:
                if m.get("state") in ("running", "waiting_write"):
                    return True
        return False

    async def run_project_wiki_consolidation(
        self,
        *,
        group_id: str = "",
        workspace_root: str = "",
        trigger: str = "manual",
        mode: str = "fast",
        force: bool = False,
        model_runner_override: Any = None,
    ) -> dict[str, Any]:
        """Run Project Wiki + Finding Aid consolidation (`S14-v0.2` Ch 5) with optional lightweight model or offline deterministic fallback."""
        grp = self.db.get_group(group_id) if group_id else None
        if grp and not workspace_root:
            if not should_enable_project_wiki(grp):
                return {"ok": False, "skipped": True, "error": "当前协作组使用默认临时文件夹，无需生成项目百科"}
            workspace_root = str(grp.get("folder_path") or "")
        if not workspace_root:
            return {"ok": False, "error": "缺少项目文件夹路径"}

        settings = self.db.get_settings()
        max_lines = int(settings.get("dream_max_index_lines") or 150)

        async def _live_runner(prompt_txt: str, delta_obj: dict[str, Any]) -> str:
            if callable(model_runner_override):
                r = model_runner_override(prompt_txt, delta_obj)
                return str(await r if asyncio.iscoroutine(r) else r)
            softwares = self.db.list_softwares()
            pref_sw_id = str(settings.get("dream_sw_id") or settings.get("butler_sw_id") or "").strip()
            sw = next((s for s in softwares if s["id"] == pref_sw_id and s.get("status") == "connected"), None)
            if not sw:
                sw = next((s for s in softwares if s.get("status") == "connected" and s.get("kind") in (*MANAGED_RUNNER_KINDS, "openai_api")), None)
            if not sw:
                return ""
            use_model = str(settings.get("dream_model") or sw.get("default_model") or "")
            use_effort = "high" if mode == "deep" else str(settings.get("dream_effort") or "low")
            dream_cwd = str(self.db.workspaces_dir / "_dream")
            pathlib.Path(dream_cwd).mkdir(parents=True, exist_ok=True)
            try:
                if sw.get("kind") in MANAGED_RUNNER_KINDS:
                    runner = self.registry.get_or_create_runner(f"dream:{sw['id']}", sw, dream_cwd)
                    res = await runner.run_turn(
                        prompt_text=prompt_txt,
                        ext_session_id=self._get_aux_session_id("dream", sw["id"]),
                        model=use_model,
                        effort=use_effort,
                        effective_perm="read",
                        danger_patterns=settings.get("danger_commands", []),
                        on_session_id=lambda sid: self._save_aux_session_id("dream", sw["id"], sid),
                    )
                    if res.get("ext_session_id"):
                        self._save_aux_session_id("dream", sw["id"], str(res["ext_session_id"]))
                    return str(res.get("text") or "")
                if sw.get("kind") == "openai_api":
                    res_api = await self.registry.run_custom_software_turn(
                        sw=sw,
                        prompt_text=prompt_txt,
                        model=use_model,
                        cwd=dream_cwd,
                        runner_key=f"dream:{sw['id']}",
                        effort=use_effort,
                    )
                    return str(res_api.get("text") or "")
                return ""
            except Exception as exc:
                self.db.log_diagnostic("项目百科后台整理模型调用回退本地归并", str(exc), level="warn")
                return ""

        use_runner = model_runner_override if callable(model_runner_override) else None
        if use_runner is None:
            candidate_sw_id = str(settings.get("dream_sw_id") or settings.get("butler_sw_id") or "").strip()
            if any(
                s.get("status") == "connected"
                and (not candidate_sw_id or s["id"] == candidate_sw_id or mode == "deep")
                and s.get("kind") in (*MANAGED_RUNNER_KINDS, "openai_api")
                for s in self.db.list_softwares()
            ):
                use_runner = _live_runner

        res = await run_project_dream_consolidation(
            db=self.db,
            workspace_root=workspace_root,
            trigger=trigger,
            mode=mode,
            force=force,
            max_index_lines=max_lines,
            model_runner_fn=use_runner,
        )
        if res.get("status") == "consolidated":
            ws_norm = str(pathlib.Path(workspace_root).expanduser().resolve())
            for g in self.db.list_groups(include_archived=False):
                if should_enable_project_wiki(g) and str(pathlib.Path(g["folder_path"]).expanduser().resolve()) == ws_norm:
                    self.emit("project_wiki_updated", {"group_id": g["id"], "overview": res.get("overview")})
        return res

    async def run_scheduled_dream_pass(
        self,
        *,
        manual_force: bool = False,
        model_runner_override: Any = None,
    ) -> dict[str, Any]:
        """Idle background & manual consolidation pass (`S14-v0.3` Ch 5.2): covers Project Wikis + cross-group Global Profile scan."""
        settings = self.db.get_settings()
        if not manual_force and not bool(settings.get("dream_auto_enabled", True)):
            return {"ok": True, "status": "disabled", "consolidated_projects": [], "consolidated_count": 0}
        if self._dream_running:
            return {"ok": True, "status": "already_running", "consolidated_projects": [], "consolidated_count": 0}
        if not manual_force and self.has_any_running_activity():
            return {"ok": True, "status": "deferred_busy", "consolidated_projects": [], "consolidated_count": 0}

        interval_sec = max(1.0, float(settings.get("dream_interval_hours", 12))) * 3600.0
        min_msgs = int(settings.get("dream_min_delta_messages", 20))
        min_notes = int(settings.get("dream_min_inbox_notes", 5))
        now = time.time()

        seen_folders: set[str] = set()
        consolidated: list[dict[str, Any]] = []
        self._dream_running = True
        try:
            global_scan = collect_global_profile_candidates_across_groups(self.db, self.db.data_dir)
            for grp in self.db.list_groups(include_archived=True):
                if not should_enable_project_wiki(grp):
                    continue
                ws_str = str(pathlib.Path(str(grp["folder_path"])).expanduser().resolve())
                if ws_str in seen_folders:
                    continue
                seen_folders.add(ws_str)

                delta = collect_project_incremental_delta(self.db, ws_str)
                if not delta["has_delta"]:
                    continue
                if not manual_force:
                    last_ts = float(delta.get("last_consolidated_ts") or 0.0)
                    has_unconsolidated_archived = any(bool(gs.get("archived")) for gs in (delta.get("group_slices") or []))
                    if last_ts > 0 and (now - last_ts) < interval_sec and not has_unconsolidated_archived:
                        continue
                    enough_signal = (
                        has_unconsolidated_archived
                        or len(delta.get("inbox_notes") or []) >= min_notes
                        or int(delta.get("total_new_messages") or 0) >= min_msgs
                    )
                    if not enough_signal:
                        continue
                    if self.has_any_running_activity():
                        return {
                            "ok": True,
                            "status": "deferred_busy",
                            "consolidated_projects": consolidated,
                            "consolidated_count": len(consolidated),
                        }

                r_one = await self.run_project_wiki_consolidation(
                    workspace_root=ws_str,
                    trigger="manual_check" if manual_force else "scheduled_idle",
                    mode="fast",
                    force=False,
                    model_runner_override=model_runner_override,
                )
                if r_one.get("status") == "consolidated":
                    consolidated.append(r_one)

            cur_pref = self.db.get_current_preferences() or {}
            pending_notes = list(cur_pref.get("pending_notes") or [])
            butler_triggered = False
            min_butler_notes = 1 if manual_force else 3
            if (
                len(pending_notes) >= min_butler_notes
                and model_runner_override is None
                and not self.is_butler_running()
                and any(s.get("status") == "connected" for s in self.db.list_softwares())
            ):
                has_pending_pref_card = any(
                    isinstance(bm.get("card"), dict)
                    and bm["card"].get("card_kind") == "pref_confirm_card"
                    and bm["card"].get("status") == "pending"
                    for bm in self.db.list_butler_messages()
                )
                if not has_pending_pref_card:
                    asyncio.create_task(
                        self.send_butler_message(
                            "后台记忆整理发现了新的个人偏好与排斥候选，请对照当前五区块去重并生成确认卡。",
                            mode="organize_prefs",
                        )
                    )
                    butler_triggered = True

            did_work = bool(consolidated or global_scan.get("queued_new", 0) > 0 or butler_triggered)
            return {
                "ok": True,
                "status": "completed" if did_work else "no_due_delta",
                "consolidated_projects": consolidated,
                "consolidated_count": len(consolidated),
                "global_scan": global_scan,
                "pending_notes_count": len(pending_notes),
                "butler_triggered": butler_triggered,
            }
        finally:
            self._dream_running = False

    # -------------------- Non-AI Stall, Long-Queue & Continuous Followup Monitor (`S03-v1.1` Ch 6 & Ch 12) --------------------
    async def _monitor_loop(self) -> None:
        tick = 0
        while True:
            await asyncio.sleep(5.0)
            tick += 1
            try:
                await self._process_due_followups()
            except Exception:
                pass
            if tick % 4 == 0 and self.user_comm:
                try:
                    await self.user_comm.process_periodic_maintenance()
                except Exception:
                    pass
            if tick % 24 == 0:
                # Batch 2 & 3 (`S15-v0.2`) + `S14-v0.2` Dream Consolidation + Daily Auto-Backup (`S02` Ch 9.5)
                try:
                    s_cur = self.db.get_settings()
                    if s_cur.get("auto_daily_backup", True) is not False:
                        last_bk_ts = float(s_cur.get("last_auto_backup_ts") or 0.0)
                        if (time.time() - last_bk_ts) >= 86400.0:
                            loop_bk = asyncio.get_running_loop()
                            await loop_bk.run_in_executor(None, self.db.create_backup, "每日自动备份")
                            self.db.set_setting("last_auto_backup_ts", round(time.time(), 2))
                    if is_eval_sync_due(s_cur) and not self._eval_sync_running:
                        asyncio.create_task(self.run_periodic_eval_sync(force=False))
                    if is_butler_model_review_due(s_cur) and not self._butler_review_running and not self.is_butler_running():
                        asyncio.create_task(self.run_butler_model_assessment(scheduled=True))
                    if bool(s_cur.get("dream_auto_enabled", True)) and not self._dream_running and not self.has_any_running_activity():
                        asyncio.create_task(self.run_scheduled_dream_pass())
                except Exception as exc:
                    self.db.log_diagnostic("后台定时维护任务异常", str(exc), level="warn")
            if tick % 3 != 0:
                continue
            try:
                now = time.time()
                for grp in self.db.list_groups(include_archived=False):
                    gid = grp["id"]
                    if grp.get("all_paused"):
                        continue
                    members = grp.get("members") or []
                    # 1. Check >10-minute queued message warning (`S03` Ch 3 #9)
                    for m in members:
                        for q in m.get("queue") or []:
                            if now - float(q.get("queued_at", now)) >= 600 and not q.get("warned_10m"):
                                q["warned_10m"] = True
                                self.db.update_member(m["id"], {"queue": m["queue"]})
                                self.emit("queue_long_wait", {"group_id": gid, "member_id": m["id"], "user_msg_id": q.get("user_msg_id")})

                    # 2. Check 2-minute idle stall (`S03` Ch 6.3): all idle + plan incomplete + no pending user item
                    plan = grp.get("plan") or []
                    if not plan or grp.get("dispatch_mode") == "manual":
                        continue
                    all_done = all(s.get("status") == "done" for s in plan)
                    any_running = any(m.get("state") in ("running", "waiting_write") for m in members)
                    msgs = self.db.list_messages(gid)
                    any_needs_me = bool(grp.get("pending_approval")) or any(x.get("needs_me") for x in msgs)
                    if not all_done and not any_running and not any_needs_me:
                        idle_secs = now - float(grp.get("last_active_at", now))
                        if idle_secs >= 120 and gid not in self._stall_woken_groups:
                            self._stall_woken_groups.add(gid)
                            asyncio.create_task(self._trigger_owner_followup(gid, "平台定时巡检发现本组已空闲超过 2 分钟但规划尚未全部完成，请检查当前卡点并继续推进或向用户说明。"))
            except Exception:
                pass

    def _append_and_emit_message(self, group: dict[str, Any], msg: dict[str, Any]) -> None:
        try:
            self.workspace.append_public_log(
                group["folder_path"],
                group["name"],
                msg["msg_no"],
                msg["sender_name"],
                msg.get("sender_role", ""),
                msg["time_str"],
                msg.get("text", ""),
                brief=msg.get("brief"),
            )
        except Exception:
            pass
        self.emit("message_added", {"group_id": group["id"], "message": msg})


    # -------------------- Owner Member-Adding Skill & Dual-Entry Step-Drafting Skill (`D-36, D-37`) --------------------
    async def confirm_propose_member_card(self, group_id: str, msg_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        msg = self.db.get_message(msg_id)
        if not grp or not msg or not msg.get("card"):
            return {"ok": False, "error": "未找到新增成员建议卡"}
        card = dict(msg["card"])
        if card.get("status") in ("confirmed", "cancelled"):
            return {"ok": True, "group": self._enrich_group_for_client(grp)}
        if payload.get("action") == "cancel":
            card["status"] = "cancelled"
            upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
            self.emit("message_updated", {"group_id": group_id, "message": upd})
            self.recompute_group_status(group_id)
            return {"ok": True, "group": self._enrich_group_for_client(self.db.get_group(group_id) or grp)}

        raw_chks = payload.get("checklists") if "checklists" in payload else (card.get("checklists") or [])
        chk_ids = [str(x).strip() for x in raw_chks if str(x).strip()] if isinstance(raw_chks, list) else []
        spec = {
            "name": sanitize_member_nickname(str(payload.get("name") or payload.get("member_name") or card.get("member_name") or "")),
            "sw_id": payload.get("sw_id") or card.get("sw_id") or "codex",
            "model": payload.get("model") or card.get("model") or "",
            "effort": payload.get("effort") or card.get("effort") or "low",
            "perm": payload.get("perm") or card.get("perm") or "read",
            "role_kind": payload.get("role_kind") or card.get("role_kind") or "worker",
            "workspace_mode": payload.get("workspace_mode") or card.get("workspace_mode") or "shared",
            "role_title": payload.get("role_title") or card.get("role_title") or "协助专项任务",
            "role_prompt": payload.get("role_prompt") or card.get("role_prompt") or "",
            "checklists": chk_ids,
        }
        sw = self.db.get_software(spec["sw_id"])
        is_conn = bool(sw and sw["status"] == "connected")
        new_m = self.db.add_member(
            {
                "group_id": group_id,
                **spec,
                "is_owner": False,
                "state": "idle" if is_conn else "disconnected",
                "action_text": "空闲" if is_conn else "未连接",
            }
        )
        if new_m.get("workspace_mode") == "isolated" and new_m.get("perm") in ("write", "exec"):
            self.workspace.ensure_member_workspace(grp, new_m)

        card["status"] = "confirmed"
        card["member_name"] = new_m["name"]
        card["added_member_name"] = new_m["name"]
        card["created_member_name"] = new_m["name"]
        upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
        self.emit("message_updated", {"group_id": group_id, "message": upd})

        notice = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": "system",
                "sender_name": "群通知",
                "kind": "notice",
                "text": f"新成员 {new_m['name']}（{new_m['model']} · {new_m['role_title']}）已确认加入本协作组。",
                "card": {
                    "card_kind": "notice",
                    "level": "info",
                    "summary": f"已加入新成员：{new_m['name']}（{new_m['role_title']} · {new_m['model']}）",
                    "detail": "",
                },
            }
        )
        fresh_g = self.db.get_group(group_id) or grp
        self._append_and_emit_message(fresh_g, notice)
        self._emit_software_with_members(new_m["sw_id"])
        recomp = self.recompute_group_status(group_id) or fresh_g
        return {"ok": True, "member": new_m, "group": self._enrich_group_for_client(recomp)}

    def confirm_propose_step_card(self, group_id: str, msg_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        msg = self.db.get_message(msg_id)
        if not grp or not msg or not msg.get("card"):
            return {"ok": False, "error": "未找到步骤建议卡"}
        card = dict(msg["card"])
        if card.get("status") in ("confirmed", "cancelled"):
            return {"ok": True, "group": self._enrich_group_for_client(grp)}
        if payload.get("action") == "cancel":
            card["status"] = "cancelled"
            upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
            self.emit("message_updated", {"group_id": group_id, "message": upd})
            self.recompute_group_status(group_id)
            return {"ok": True, "group": self._enrich_group_for_client(self.db.get_group(group_id) or grp)}

        title = (payload.get("title") or card.get("title") or "").strip()
        if not title:
            return {"ok": False, "error": "步骤名称不能为空"}
        owner_name = (payload.get("owner") or card.get("owner") or "").strip()
        criteria = (payload.get("criteria") or card.get("criteria") or "").strip()
        rec_model = (payload.get("recommended_model") or card.get("recommended_model") or "").strip()
        after_idx = int(payload.get("after_step_index", card.get("after_step_index", -1)))

        plan = list(grp.get("plan") or [])
        new_step = {
            "id": f"step-{uuid.uuid4().hex[:6]}",
            "title": title,
            "owner": owner_name,
            "criteria": criteria,
            "status": "todo",
            "evidence": "",
        }
        if 0 <= after_idx < len(plan):
            plan.insert(after_idx + 1, new_step)
        else:
            plan.append(new_step)

        if payload.get("apply_recommended_model") and rec_model and owner_name:
            assignee = next((m for m in grp.get("members", []) if m["name"] == owner_name), None)
            if assignee and assignee["model"] != rec_model:
                self.db.update_member(assignee["id"], {"model": rec_model})

        self.db.update_group(group_id, {"plan": plan})
        card["status"] = "confirmed"
        card["title"] = title
        card["owner"] = owner_name
        card["criteria"] = criteria
        upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
        self.emit("message_updated", {"group_id": group_id, "message": upd})

        notice = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": "system",
                "sender_name": "群通知",
                "kind": "notice",
                "text": f"已将步骤「{title}」（负责人：@{owner_name}）加入本组规划。",
                "card": {
                    "card_kind": "notice",
                    "level": "info",
                    "summary": f"已新增规划步骤：{title}（负责：@{owner_name}）",
                    "detail": f"核验标准：{criteria}",
                },
            }
        )
        fresh_g = self.db.get_group(group_id) or grp
        self._append_and_emit_message(fresh_g, notice)
        recomp = self.recompute_group_status(group_id) or fresh_g
        return {"ok": True, "group": self._enrich_group_for_client(recomp)}

    async def ai_draft_member(self, group_id: str, instruction: str) -> dict[str, Any]:
        """Strictly invoke the Group Owner's AI model to draft a new member setup for `#add-member-dialog` (`D-36`)."""
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        owner = next((m for m in grp.get("members", []) if m.get("is_owner")), None)
        if not owner:
            return {"ok": False, "error": "本组未找到群主角色"}
        sw_all = self.db.list_softwares()
        conn_sw = [s for s in sw_all if s.get("status") == "connected"]
        sw_owner = next((s for s in conn_sw if s["id"] == owner["sw_id"]), None) or (conn_sw[0] if conn_sw else None)
        if not sw_owner:
            return {"ok": False, "error": "当前没有已连接的 AI 软件可供群主调用"}

        role_tpls = self.db.list_templates("role")
        prompt = build_owner_draft_member_prompt(
            group=grp,
            instruction=instruction or "请根据本组主目标补充一名合适的协作帮手",
            connected_softwares=sw_all,
            role_templates=role_tpls,
        )
        draft: dict[str, Any] | None = None
        try:
            draft_cwd = str(self.db.workspaces_dir / "_drafter")
            pathlib.Path(draft_cwd).mkdir(parents=True, exist_ok=True)
            if sw_owner["kind"] in NATIVE_RUNNER_KINDS:
                runner = self.registry.get_or_create_runner(f"drafter:{sw_owner['id']}", sw_owner, draft_cwd)
                res = await runner.run_turn(
                    prompt_text=prompt,
                    ext_session_id=self._get_aux_session_id("drafter", sw_owner["id"]),
                    model=owner.get("model") or sw_owner["default_model"],
                    effort="low",
                    effective_perm="read",
                    danger_patterns=[],
                    on_session_id=lambda sid: self._save_aux_session_id("drafter", sw_owner["id"], sid),
                    timeout=60.0,
                )
                if res.get("ext_session_id"):
                    self._save_aux_session_id("drafter", sw_owner["id"], str(res["ext_session_id"]))
            else:
                res = await self.registry.run_custom_software_turn(
                    sw=sw_owner,
                    prompt_text=prompt,
                    model=owner.get("model") or sw_owner["default_model"],
                    cwd=draft_cwd,
                )
            self.db.add_member_usage(owner["id"], int(res.get("tokens", 40)), cached_tokens=int(res.get("cached_tokens", 0)))
            self._emit_software_with_members(sw_owner["id"])
            _, acts = extract_unitable_actions(res.get("text", ""))
            draft = next((a for a in acts if a.get("type") == "propose_add_member"), None)
        except Exception as exc:
            self.db.log_diagnostic("群主代拟新成员失败", str(exc), level="warn", sw_id=sw_owner["id"], group_id=group_id)

        if not draft:
            alt_sw = next((s for s in conn_sw if s["id"] != owner["sw_id"]), sw_owner)
            is_test = any(k in instruction for k in ("测试", "单测", "验证", "运行"))
            is_rev = any(k in instruction for k in ("检查", "挑刺", "审阅", "把关", "安全"))
            is_ui = any(k in instruction.lower() for k in ("ui", "ux", "交互", "界面", "页面", "体验"))
            is_prod = any(k in instruction for k in ("产品", "需求", "方案"))
            is_pm = "项目经理" in instruction or "跟进" in instruction
            fallback_nick = (
                "项目经理" if is_pm
                else ("UIUX分析" if is_ui
                else ("测试验证" if is_test
                else ("代码核查" if is_rev
                else ("产品分析" if is_prod else "开发实现"))))
            )
            fallback_duty = (
                "跟进步骤进度与交付验收" if is_pm
                else ("梳理页面流程与交互体验" if is_ui
                else ("编写测试用例与回归验证" if is_test
                else ("只读挑错与核对风险边界" if is_rev
                else ("梳理需求与评估方案取舍" if is_prod else "落实方案与代码修改自测"))))
            )
            draft = {
                "memberName": fallback_nick,
                "swId": alt_sw["id"],
                "model": alt_sw["default_model"],
                "effort": "low",
                "perm": "read" if (is_rev or is_pm or is_ui or is_prod) else ("exec" if is_test else "write"),
                "roleKind": "pm" if is_pm else "worker",
                "workspaceMode": "shared",
                "roleTitle": fallback_duty,
                "rolePrompt": f"围绕「{instruction or grp['goal']}」承担专门职责，完成后给出清晰结论与可检查依据。",
                "reason": f"由群主 {owner['name']} 结合本机可用软件自动匹配",
            }
        picked_sw = next((s for s in sw_all if s["id"] == (draft.get("swId") or draft.get("sw_id"))), conn_sw[0])
        picked_model = str(draft.get("model") or picked_sw["default_model"]).split("\t")[0].strip()
        if picked_sw.get("models") and picked_model not in picked_sw["models"]:
            picked_model = picked_sw["default_model"]
        raw_draft_chks = draft.get("checklists") or draft.get("checklistIds") or []
        draft_chk_ids = [str(x).strip() for x in raw_draft_chks if str(x).strip()] if isinstance(raw_draft_chks, list) else []
        d_rkind = "pm" if draft.get("roleKind") == "pm" else "worker"
        d_rprompt = str(draft.get("rolePrompt") or "").strip()
        d_rtitle = clean_short_duty(
            str(draft.get("roleTitle") or ""),
            is_owner=False,
            role_kind=d_rkind,
            role_prompt=d_rprompt,
        ) or str(draft.get("roleTitle") or "协助完成专项任务").strip()
        d_name = self.db.next_member_default_name(
            group_id,
            picked_sw["id"],
            is_owner=False,
            role_kind=d_rkind,
            role_title=d_rtitle,
            role_prompt=d_rprompt,
            preferred_name=sanitize_member_nickname(str(draft.get("memberName") or draft.get("name") or "")),
        )
        return {
            "ok": True,
            "draft": {
                "name": d_name,
                "sw_id": picked_sw["id"],
                "model": picked_model,
                "effort": draft.get("effort") if draft.get("effort") in ("low", "medium", "high", "xhigh", "max") else "low",
                "perm": draft.get("perm") if draft.get("perm") in ("read", "write", "exec") else "read",
                "role_kind": d_rkind,
                "workspace_mode": "isolated" if draft.get("workspaceMode") == "isolated" else "shared",
                "role_title": d_rtitle,
                "role_prompt": d_rprompt,
                "checklists": draft_chk_ids,
                "reason": str(draft.get("reason") or f"群主 {owner['name']} 已为你填好推荐配置").strip(),
            },
        }

    async def ai_draft_step(
        self,
        group_id: str,
        drafter_member_id: str,
        instruction: str,
        current_draft: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Invoke the user-selected group member (Owner or specific member like codex-1) to draft a plan step (`D-37`)."""
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        members = grp.get("members") or []
        drafter = next((m for m in members if m["id"] == drafter_member_id or m["name"] == drafter_member_id), None)
        if not drafter:
            drafter = next((m for m in members if m.get("is_owner")), members[0] if members else None)
        if not drafter:
            return {"ok": False, "error": "本组暂无可用成员"}

        sw_all = self.db.list_softwares()
        conn_sw = [s for s in sw_all if s.get("status") == "connected"]
        sw_drafter = next((s for s in conn_sw if s["id"] == drafter["sw_id"]), None) or (conn_sw[0] if conn_sw else None)
        if not sw_drafter:
            return {"ok": False, "error": "所选成员对应的 AI 软件尚未连接"}

        prompt = build_ai_draft_step_prompt(
            group=grp,
            drafter_member=drafter,
            instruction=instruction or "请结合本组目标补充下一步严谨的实施或核验步骤",
            connected_softwares=sw_all,
            current_draft=current_draft,
        )
        draft: dict[str, Any] | None = None
        try:
            draft_cwd = str(self.db.workspaces_dir / "_drafter")
            pathlib.Path(draft_cwd).mkdir(parents=True, exist_ok=True)
            if sw_drafter["kind"] in NATIVE_RUNNER_KINDS:
                runner = self.registry.get_or_create_runner(f"drafter:{sw_drafter['id']}", sw_drafter, draft_cwd)
                res = await runner.run_turn(
                    prompt_text=prompt,
                    ext_session_id=self._get_aux_session_id("drafter", sw_drafter["id"]),
                    model=drafter.get("model") or sw_drafter["default_model"],
                    effort="low",
                    effective_perm="read",
                    danger_patterns=[],
                    on_session_id=lambda sid: self._save_aux_session_id("drafter", sw_drafter["id"], sid),
                    timeout=60.0,
                )
                if res.get("ext_session_id"):
                    self._save_aux_session_id("drafter", sw_drafter["id"], str(res["ext_session_id"]))
            else:
                res = await self.registry.run_custom_software_turn(
                    sw=sw_drafter,
                    prompt_text=prompt,
                    model=drafter.get("model") or sw_drafter["default_model"],
                    cwd=draft_cwd,
                )
            self.db.add_member_usage(drafter["id"], int(res.get("tokens", 40)), cached_tokens=int(res.get("cached_tokens", 0)))
            self._emit_software_with_members(sw_drafter["id"])
            _, acts = extract_unitable_actions(res.get("text", ""))
            draft = next((a for a in acts if a.get("type") == "propose_plan_step"), None)
        except Exception as exc:
            self.db.log_diagnostic(f"{drafter['name']} 代拟规划步骤失败", str(exc), level="warn", sw_id=sw_drafter["id"], group_id=group_id)

        default_assignee = next((m["name"] for m in members if not m.get("is_owner")), drafter["name"])
        if not draft:
            draft = {
                "title": (instruction or "补充核验步骤")[:36],
                "afterStepIndex": -1,
                "owner": drafter["name"] if not drafter.get("is_owner") else default_assignee,
                "recommendedModel": "",
                "criteria": "按要求完成全部检查项，并在群里附上具体输出或测试结果消息编号。",
                "reason": f"由 {drafter['name']} 结合当前任务自动拟定",
            }
        raw_owner = str(draft.get("owner") or draft.get("ownerName") or "").lstrip("@").strip()
        valid_owner = raw_owner if any(m["name"] == raw_owner for m in members) else default_assignee
        return {
            "ok": True,
            "draft": {
                "title": str(draft.get("title") or "").strip(),
                "after_step_index": int(draft.get("afterStepIndex", -1)),
                "owner": valid_owner,
                "recommended_model": str(draft.get("recommendedModel") or "").split("\t")[0].strip(),
                "criteria": str(draft.get("criteria") or "").strip(),
                "reason": str(draft.get("reason") or f"由 {drafter['name']} 拟定").strip(),
                "drafter_name": drafter["name"],
            },
        }

    # -------------------- Universal Widget Submission & Cascade Group Deletion (`S08-v0.1`, `D-40`) --------------------
    @staticmethod
    def _summarize_widget_submission(card: dict[str, Any], payload: dict[str, Any]) -> str:
        kind = card.get("card_kind")
        note = str(payload.get("note") or payload.get("comment") or "").strip()
        note_suf = f"（补充说明：{note}）" if note else ""

        if kind == "choice_card":
            sel_ids = payload.get("selected_ids") or ([payload["selected_id"]] if payload.get("selected_id") else [])
            if len(sel_ids) == 1 and str(sel_ids[0]) == "自定义方案" and note:
                return f"已按用户自选方向推进：{note}"
            opt_map = {str(o.get("id")): str(o.get("label") or o.get("id")) for o in (card.get("options") or [])}
            labels = [opt_map.get(str(sid), str(sid)) for sid in sel_ids]
            return f"已选定：{'、'.join(labels) or '默认项'}{note_suf}"

        if kind == "form_card":
            vals = payload.get("values") or {}
            field_labels = {str(f.get("key")): str(f.get("label") or f.get("key")) for f in (card.get("fields") or [])}
            pairs = []
            for k, v in vals.items():
                v_str = ("是" if v else "否") if isinstance(v, bool) else str(v)
                pairs.append(f"{field_labels.get(k, k)}={v_str[:28]}")
            return f"已确认参数：{'，'.join(pairs[:5])}{note_suf}"

        if kind == "checklist_card":
            checked_ids = set(str(x) for x in (payload.get("checked_ids") or []))
            items = card.get("items") or []
            picked = [str(it.get("label") or it.get("id")) for it in items if str(it.get("id")) in checked_ids]
            return f"已勾选 {len(picked)}/{len(items)} 项：{'、'.join(picked[:4]) or '无'}{('…' if len(picked) > 4 else '')}{note_suf}"

        if kind == "matrix_card":
            sid = str(payload.get("selected_id") or "")
            if sid == "自定义方案" and note:
                return f"已按用户自选方向推进：{note}"
            col_map = {str(c.get("id")): str(c.get("label") or c.get("id")) for c in (card.get("columns") or [])}
            return f"已选用方案：{col_map.get(sid, sid)}{note_suf}"

        if kind == "rating_card":
            sc = payload.get("score", card.get("max_score", 5))
            mx = card.get("max_score", 5)
            return f"打分：{sc} / {mx} 分{note_suf}"

        if kind == "action_confirm_card":
            act_v = str(payload.get("action") or "confirm").strip()
            prefix = "仅保存草稿" if act_v == "draft" else "已确认执行"
            tgt = " · ".join(str(x).strip() for x in (card.get("target_app"), card.get("recipient")) if str(x or "").strip())
            vals = payload.get("values") or {}
            ef_labels = {str(f.get("key")): str(f.get("label") or f.get("key")) for f in (card.get("editable_fields") or [])}
            parts = []
            if tgt:
                parts.append(f"对象：{tgt}")
            if isinstance(vals, dict) and vals:
                f_pairs = [f"{ef_labels.get(str(k), str(k))}={str(v)[:32]}" for k, v in vals.items() if str(v or "").strip()]
                if f_pairs:
                    parts.append("；".join(f_pairs[:4]))
            body = str(payload.get("body_text") if "body_text" in payload else card.get("body_text") or "").strip()
            if body:
                one_line = re.sub(r"\s+", " ", body)
                parts.append(f"正文：{one_line[:70]}{('…' if len(one_line) > 70 else '')}")
            detail = "｜".join(parts)
            return f"{prefix}{('（' + detail + '）') if detail else ''}{note_suf}"

        if kind == "diff_review_card":
            hunk_map = {str(h.get("id")): str(h.get("heading") or h.get("id")) for h in (card.get("hunks") or [])}
            raw_dec = payload.get("decisions") or []
            dec_list: list[dict[str, Any]] = []
            if isinstance(raw_dec, dict):
                for hk_id, obj in raw_dec.items():
                    if isinstance(obj, dict):
                        dec_list.append({"id": str(hk_id), **obj})
                    else:
                        dec_list.append({"id": str(hk_id), "decision": str(obj)})
            elif isinstance(raw_dec, list):
                dec_list = [d for d in raw_dec if isinstance(d, dict)]
            accepted = sum(1 for d in dec_list if str(d.get("decision") or "accept") == "accept")
            kept = sum(1 for d in dec_list if str(d.get("decision") or "") == "keep")
            comments = []
            for d in dec_list:
                cm = str(d.get("comment") or "").strip()
                if cm:
                    lbl = hunk_map.get(str(d.get("id") or ""), str(d.get("id") or "改动块"))
                    comments.append(f"「{lbl}」{cm[:48]}")
            total = len(dec_list) or len(hunk_map)
            cm_part = f"；逐块批注：{'；'.join(comments[:4])}" if comments else ""
            return f"逐块审阅完成（共 {total} 处：接受 {accepted} 处、保留原样 {kept} 处{cm_part}）{note_suf}"

        if kind == "resource_picker_card":
            picked: list[str] = []
            for p in (payload.get("selected_paths") or []):
                s = str(p or "").strip()
                if s and s not in picked:
                    picked.append(s)
            for it in (payload.get("selected_items") or []):
                if isinstance(it, dict):
                    s = str(it.get("path") or it.get("label") or it.get("id") or "").strip()
                else:
                    s = str(it or "").strip()
                if s and s not in picked:
                    picked.append(s)
            for up in (payload.get("uploaded_files") or []):
                if isinstance(up, dict):
                    s = str(up.get("name") or up.get("rel_path") or "").strip()
                else:
                    s = str(up or "").strip()
                if s and s not in picked:
                    picked.append(s)
            if not picked:
                return f"未选择特定资料（沿用默认范围）{note_suf}"
            return f"已选定 {len(picked)} 项资料：{'、'.join(picked[:6])}{('…' if len(picked) > 6 else '')}{note_suf}"

        if kind == "data_view_card":
            sel_rows = payload.get("selected_rows") or []
            if not sel_rows and isinstance(payload.get("selected_indices"), list):
                all_rows = card.get("rows") or []
                sel_rows = [all_rows[int(i)] for i in payload["selected_indices"] if isinstance(i, int) and 0 <= i < len(all_rows)]
            cols = [str(c.get("key")) for c in (card.get("columns") or [])[:2] if isinstance(c, dict)]
            previews = []
            for r in sel_rows[:4]:
                if isinstance(r, dict):
                    vals = [str(r.get(k, "")).strip() for k in cols if str(r.get(k, "")).strip()]
                    previews.append(" / ".join(vals) if vals else str(r)[:36])
            if not sel_rows:
                return f"已查看数据表（未勾选特定行）{note_suf}"
            return f"已选定 {len(sel_rows)} 行数据：{'；'.join(previews)}{('…' if len(sel_rows) > 4 else '')}{note_suf}"

        return f"已确认{note_suf}"

    async def submit_widget_card(self, group_id: str, msg_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Handle user confirmation/cancellation on any universal interactive widget and route result back (< 2s SLA)."""
        grp = self.db.get_group(group_id)
        msg = self.db.get_message(msg_id)
        if not grp or not msg or not msg.get("card"):
            return {"ok": False, "error": "未找到对应的交互卡片"}
        if grp.get("archived"):
            return {"ok": False, "error": "已归档协作组当前为只读状态"}

        card = dict(msg["card"])
        if card.get("status") in ("confirmed", "cancelled", "draft_saved"):
            return {"ok": True, "message": msg}

        if payload.get("action") == "cancel":
            card["status"] = "cancelled"
            card["user_summary"] = "已暂不处理"
            upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
            self.emit("message_updated", {"group_id": group_id, "message": upd})
            self.recompute_group_status(group_id)
            return {"ok": True, "message": upd}

        if card.get("card_kind") == "plan_card":
            item_id = str(card.get("item_id") or "").strip()
            act_choice = str(payload.get("action") or "confirm").strip().lower()
            decision = "reject" if act_choice in ("cancel", "reject") else "approve"
            if item_id and card.get("approval_status") == "pending_owner":
                rev_res = self.review_plan_change_api(
                    group_id,
                    item_id,
                    decision=decision,
                    actor_id="user",
                    actor_name="我",
                    note=str(payload.get("note") or ""),
                )
                if not rev_res.get("ok"):
                    return rev_res
            card["status"] = "confirmed" if decision == "approve" else "cancelled"
            card["approval_status"] = "approved" if decision == "approve" else "rejected"
            card["user_summary"] = "已同意计划变更并更新共享计划" if decision == "approve" else "已退回该计划变更提议"
            upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
            self.emit("message_updated", {"group_id": group_id, "message": upd})
            self.recompute_group_status(group_id)
            return {"ok": True, "message": upd, "plan": self.get_group_plan_payload(group_id)}

        if card.get("card_kind") == "external_send_card":
            edited_text = str(payload.get("text") if "text" in payload else (card.get("text") or "")).strip()
            if self.external_tools:
                sent = await self.external_tools.execute_confirmed_wechat_send(
                    card, edited_text=edited_text, actor="user_confirmed"
                )
                if not sent.get("ok"):
                    return {"ok": False, "error": sent.get("error") or "微信发送失败"}
            card["status"] = "confirmed"
            card["text"] = edited_text
            card["submission"] = payload
            fname_note = f"文件「{card['file_name']}」" if card.get("file_name") else ""
            text_note = f"：{edited_text[:60]}" if edited_text else ""
            card["user_summary"] = f"已确认通过微信发送给「{card.get('target_label','对象')}」{fname_note}{text_note}"
            upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
            self.emit("message_updated", {"group_id": group_id, "message": upd})
            self.recompute_group_status(group_id)
            return {"ok": True, "message": upd}

        if card.get("card_kind") == "action_confirm_card":
            if "body_text" in payload:
                card["body_text"] = str(payload.get("body_text") or "")
            if isinstance(payload.get("values"), dict):
                vals = payload["values"]
                for ef in card.get("editable_fields") or []:
                    if ef.get("key") in vals:
                        ef["value"] = str(vals[ef["key"]])
            if payload.get("action") == "draft":
                summary_txt = self._summarize_widget_submission(card, payload)
                card["status"] = "draft_saved"
                card["submission"] = payload
                card["user_summary"] = summary_txt
                upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
                self.emit("message_updated", {"group_id": group_id, "message": upd})
                self.recompute_group_status(group_id)
                members = grp.get("members") or []
                target_m = next((m for m in members if m["id"] == msg.get("sender_id")), None) or next((m for m in members if m.get("is_owner")), None)
                if target_m:
                    card_title = card.get("title") or "操作确认卡"
                    await self.send_user_message(
                        group_id=group_id,
                        text=f"@{target_m['name']} 我已在 #{msg['msg_no']}「{card_title}」选择仅保存草稿：{summary_txt}。请暂不执行对外发送，按草稿继续。",
                        explicit_targets=[target_m["name"]],
                    )
                return {"ok": True, "message": upd}
            if card.get("connector_id") == "wechat_openclaw" and self.external_tools:
                sent = await self.external_tools.execute_confirmed_wechat_send(
                    card, edited_text=str(card.get("body_text") or ""), actor="user_confirmed"
                )
                if not sent.get("ok"):
                    return {"ok": False, "error": sent.get("error") or "微信发送失败"}
            if card.get("connector_id") == "web_tool" and self.external_tools:
                wt_exec = await self.external_tools.web_tools.execute_confirmed_web_tool_call(
                    card,
                    values=payload.get("values") if isinstance(payload.get("values"), dict) else None,
                    edited_body=str(card.get("body_text") or ""),
                )
                if not wt_exec.get("ok"):
                    return {"ok": False, "error": wt_exec.get("error") or "外部网页任务提交失败"}
                card["status"] = "confirmed"
                card["submission"] = payload
                card["user_summary"] = f"已确认并提交给「{card.get('target_app') or '外部网页工具'}」，群聊内已生成外部任务卡持续监视进展"
                upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
                self.emit("message_updated", {"group_id": group_id, "message": upd})
                if self.user_comm:
                    self.user_comm.mark_handled(ref_id=msg_id, handled_via="desktop")
                self.recompute_group_status(group_id)
                return {"ok": True, "message": upd, "job": wt_exec.get("job")}
            if isinstance(card.get("permission_change_meta"), dict):
                perm_res = await self._execute_confirmed_permission_change(
                    card["permission_change_meta"],
                    values=payload.get("values") if isinstance(payload.get("values"), dict) else None,
                    edited_body=str(card.get("body_text") or ""),
                    actor="group_confirmed",
                )
                if not perm_res.get("ok"):
                    return {"ok": False, "error": perm_res.get("error") or "权限调整执行失败"}
                card["status"] = "confirmed"
                card["submission"] = payload
                card["user_summary"] = perm_res.get("summary") or "已按确认调整权限"
                upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
                self.emit("message_updated", {"group_id": group_id, "message": upd})
                if self.user_comm:
                    self.user_comm.mark_handled(ref_id=msg_id, handled_via="desktop")
                self.recompute_group_status(group_id)
                return {
                    "ok": True,
                    "message": upd,
                    "duration_mode": perm_res.get("duration_mode", "once"),
                    "resumed": bool(perm_res.get("resumed")),
                }

        if isinstance(card.get("auto_continue_meta"), dict):
            ac_res = await self._activate_auto_continue_from_card(group_id, card, payload)
            if not ac_res.get("ok"):
                return {"ok": False, "error": ac_res.get("error") or "开启无人值守续跑失败"}
            card["status"] = "confirmed"
            card["submission"] = payload
            card["user_summary"] = ac_res.get("summary") or "已开启无人值守自动续跑"
            upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
            self.emit("message_updated", {"group_id": group_id, "message": upd})
            if self.user_comm:
                self.user_comm.mark_handled(ref_id=msg_id, handled_via="desktop")
            self.recompute_group_status(group_id)
            return {"ok": True, "message": upd, "auto_continue": ac_res.get("auto_continue")}

        summary_txt = self._summarize_widget_submission(card, payload)
        card["status"] = "confirmed"
        card["submission"] = payload
        card["user_summary"] = summary_txt
        if card.get("promote_asset_payload"):
            pa = card["promote_asset_payload"]
            checked_ids = set(str(x) for x in (payload.get("checked_ids") or []))
            picked_steps = [
                str(it.get("label") or "")
                for it in (card.get("items") or [])
                if (not checked_ids) or (str(it.get("id")) in checked_ids)
            ]
            if picked_steps:
                self.db.save_custom_asset(
                    {
                        "kind": "checklist",
                        "title": pa.get("title") or "协作组经验检查清单",
                        "category": "结项留存",
                        "summary": picked_steps[0][:72],
                        "required_capabilities": ["text_only"],
                        "default_perm": "read",
                        "license": "本地私有",
                        "source_note": f"来自协作组「{grp.get('name', '')}」结项留存",
                        "steps": picked_steps,
                        "anti_examples": pa.get("anti_examples") or ["禁止脱离已核实事实凭空推断。"],
                        "verification_items": ["逐条对照本清单完成自查与核对。"],
                    }
                )
        upd = self.db.update_message(msg_id, {"card": card, "needs_me": False})
        self.emit("message_updated", {"group_id": group_id, "message": upd})
        if self.user_comm:
            self.user_comm.mark_handled(ref_id=msg_id, handled_via="desktop")
        self.recompute_group_status(group_id)

        # Route structured confirmation back to the issuing member (or Group Owner) automatically!
        members = grp.get("members") or []
        target_m = next((m for m in members if m["id"] == msg.get("sender_id")), None)
        if not target_m:
            target_m = next((m for m in members if m.get("is_owner")), None)
        if target_m:
            card_title = card.get("title") or card.get("question") or "交互卡片"
            reply_line = f"@{target_m['name']} 我已在 #{msg['msg_no']}「{card_title}」完成确认：{summary_txt}。请按此继续推进。"
            await self.send_user_message(
                group_id=group_id,
                text=reply_line,
                explicit_targets=[target_m["name"]],
            )

        return {"ok": True, "message": upd}

    async def retry_member_message(
        self, group_id: str, msg_id: str, *, reset_session: bool = False
    ) -> dict[str, Any]:
        """
        One-click retry for an interrupted/stalled/orphaned member message (`D-41`, `S03-v0.8` Ch 6.5):
        - Stops the member if still running;
        - Optionally closes & resets its underlying CLI session (`reset_session=True`);
        - Finds the exact upstream brief or user prompt before `msg_no` and launches a fresh turn.
        """
        grp = self.db.get_group(group_id)
        msg = self.db.get_message(msg_id)
        if not grp or not msg or msg.get("group_id") != group_id:
            return {"ok": False, "error": "未找到对应协作组或消息"}
        member = self.db.get_member(msg.get("sender_id") or "")
        if not member:
            return {"ok": False, "error": "未找到该消息对应的成员"}
        self.record_subtle_model_feedback(
            sw_id=member.get("sw_id", ""),
            model_id=member.get("model", ""),
            effort=member.get("effort", ""),
            role_kind=member.get("role_kind", "worker"),
            role_title=member.get("role_title", ""),
            text=msg.get("text", "")[:160],
            signal_type="interrupt_retry",
            group_id=group_id,
            msg_no=int(msg.get("msg_no") or 0),
            note="手动打断或重跑本轮",
        )

        if member.get("state") in ("running", "waiting_write", "waiting_approval") or (
            member["id"] in self._member_tasks and not self._member_tasks[member["id"]].done()
        ):
            await self.interrupt_member(group_id, member["id"])

        if reset_session:
            self.registry.close_runner(f"member:{member['id']}")
            self.db.update_member(member["id"], {"ext_session_id": "", "synced_context": {}, "state": "idle", "action_text": "已重置连接"})
            self._empty_timeout_streak[member["id"]] = 0

        all_msgs = self.db.list_messages(group_id)
        target_no = int(msg.get("msg_no") or 999999)
        preceding = [m for m in all_msgs if int(m.get("msg_no") or 0) < target_no]

        matched_brief: dict[str, Any] | None = None
        matched_brief_no = 0
        for pm in reversed(preceding):
            b = pm.get("brief")
            if isinstance(b, dict) and b.get("assignee") == member["name"]:
                matched_brief = b
                matched_brief_no = int(pm.get("msg_no") or 0)
                break

        user_msg_ids: list[str] = []
        direct_texts: list[str] = []
        quote_obj: dict[str, Any] | None = None
        forwarded_nos: list[int] = []
        direct_from_user = False

        if matched_brief:
            direct_texts = [
                f"请继续完成 #{matched_brief_no} 任务简报（若项目文件夹内已有部分改动，请先读取核对后补齐剩余工作并给出清晰总结）"
            ]
        else:
            last_user = next((pm for pm in reversed(preceding) if pm.get("sender_id") == "user" and (pm.get("text") or "").strip()), None)
            if last_user:
                user_msg_ids = [last_user["id"]]
                direct_texts = [last_user["text"]]
                quote_obj = last_user.get("quote")
                forwarded_nos = list(last_user.get("forwarded_msg_nos") or [])
                direct_from_user = True
            else:
                direct_texts = ["请继续完成上一轮未完成的任务，若文件夹中已有部分结果请先读取核对再补齐。"]

        old_meta = dict(msg.get("exec_meta") or {})
        old_meta["active"] = False
        old_meta["retried"] = True
        cur_txt = (msg.get("text") or "").strip()
        if not cur_txt or cur_txt.startswith("（上次执行") or cur_txt.startswith("（已停止"):
            cur_txt = "（本条执行未完成，已在下方发起重新执行）"
        upd_old = self.db.update_message(msg_id, {"text": cur_txt, "interrupted": True, "exec_meta": old_meta})
        self.emit("message_updated", {"group_id": group_id, "message": upd_old})

        t = asyncio.create_task(
            self._run_member_turn_pipeline(
                group_id=group_id,
                member_id=member["id"],
                user_msg_ids=user_msg_ids,
                direct_texts=direct_texts,
                quote_obj=quote_obj,
                forwarded_msg_nos=forwarded_nos,
                brief=matched_brief,
                direct_from_user=direct_from_user,
            )
        )
        self._member_tasks[member["id"]] = t
        return {
            "ok": True,
            "retried_msg_id": msg_id,
            "member_id": member["id"],
            "reset_session": reset_session,
            "group": self._enrich_group_for_client(self.db.get_group(group_id) or grp),
        }

    async def delete_group_completely(self, group_id: str, *, delete_folder: bool = False) -> dict[str, Any]:
        """
        4-Step Complete Group Deletion (`S08-v0.1` Ch 4, `S03-v0.7` Ch 9):
        1. Stop all running member tasks & close runners + clear pending command approvals;
        2. Clean up all isolated workspaces; ONLY delete `folder_path` when `delete_folder=True`,
           the folder is NOT shared with any other group, AND it is a platform-owned default workspace
           (or temp workspace during tests) — never wipe a user-bound external project directory;
        3. Cascade-delete all DB rows (`groups`, `members`, `messages`, `member_dialogs`, `file_snapshots`, `diagnostic_logs`);
        4. Refresh software member badges and broadcast `group_deleted`.
        """
        import tempfile

        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到该协作组"}

        self._onboarding_groups.discard(group_id)
        self._pingpong_counter.pop(group_id, None)
        self._stall_woken_groups.discard(group_id)
        self._deferred_worker_completions.pop(group_id, None)

        for ap_item in (grp.get("pending_approvals") or []):
            af = self._approval_futures.pop(str(ap_item.get("id") or ""), None)
            if af and not af.done():
                af.set_result({"allow": False, "note": "协作组已删除"})
        ap_fut = self._approval_futures.pop(group_id, None)
        if ap_fut and not ap_fut.done():
            ap_fut.set_result({"allow": False, "note": "协作组已删除"})

        affected_sw_ids: set[str] = set()
        for m in grp.get("members") or []:
            mid = m["id"]
            affected_sw_ids.add(m["sw_id"])
            self._empty_timeout_streak.pop(mid, None)
            self._active_msg_by_member.pop(mid, None)
            self.registry.interrupt_runner(f"member:{mid}")
            t = self._member_tasks.pop(mid, None)
            if t and not t.done():
                t.cancel()
                try:
                    await asyncio.wait_for(t, timeout=0.3)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
            self.registry.close_runner(f"member:{mid}")
            self.registry.close_runner(f"drafter:owner:{mid}")
            self.registry.close_runner(f"drafter:step:{mid}")

        folder_raw = str(grp.get("folder_path") or "").strip()
        shared_with_others = False
        safe_to_delete_main = False
        if folder_raw:
            norm_target = pathlib.Path(folder_raw).expanduser().resolve()
            for other in self.db.list_groups(include_archived=True):
                if other["id"] == group_id:
                    continue
                other_fp = str(other.get("folder_path") or "").strip()
                if not other_fp:
                    continue
                try:
                    other_p = pathlib.Path(other_fp).expanduser().resolve()
                    if other_p == norm_target or other_p.is_relative_to(norm_target) or norm_target.is_relative_to(other_p):
                        shared_with_others = True
                        break
                except Exception:
                    continue

            if delete_folder and not shared_with_others:
                home = pathlib.Path.home().resolve()
                sys_tmp = pathlib.Path(tempfile.gettempdir()).resolve()
                managed_roots = [
                    self.db.workspaces_dir.resolve(),
                    (home / "Documents" / "UniTable-Workspaces").resolve(),
                    (home / "Documents" / "UniTable-Workspaces").resolve(),
                ]
                in_managed_ws = any(
                    norm_target != mr and norm_target.is_relative_to(mr) for mr in managed_roots
                )
                in_temp_test = (
                    self.db.data_dir.resolve().is_relative_to(sys_tmp)
                    and norm_target != sys_tmp
                    and norm_target.is_relative_to(sys_tmp)
                )
                safe_to_delete_main = bool(grp.get("is_default_folder")) or in_managed_ws or in_temp_test

        ws_res = self.workspace.cleanup_group_workspaces(
            grp,
            delete_main_folder=safe_to_delete_main,
            shared_with_other_groups=shared_with_others,
        )
        if delete_folder and not safe_to_delete_main and not shared_with_others:
            ws_res["non_default_folder_skipped"] = True
        self.db.delete_group(group_id)

        for sw_id in affected_sw_ids:
            self._emit_software_with_members(sw_id)

        self.emit(
            "group_deleted",
            {
                "group_id": group_id,
                "group_name": grp.get("name", ""),
                "workspace_cleanup": ws_res,
                "butler_messages": self.db.list_butler_messages(),
            },
        )
        return {
            "ok": True,
            "deleted_group_id": group_id,
            "deleted_group_name": grp.get("name", ""),
            "workspace_cleanup": ws_res,
            "groups": [self._enrich_group_for_client(g) for g in self.db.list_groups(include_archived=True)],
            "butler_messages": self.db.list_butler_messages(),
        }

    # -------------------- v4.0 (`v5.0-c0.6`) Session Relay, Quick Collab, Ledger & Followups --------------------
    def detect_folder_conflicts(self) -> list[dict[str, Any]]:
        """Detect active non-archived groups sharing the exact same `folder_path` (`R09-v2.3` Butler duty)."""
        by_folder: dict[str, list[dict[str, str]]] = {}
        for g in self.db.list_groups(include_archived=False):
            fp = str(g.get("folder_path") or "").strip()
            if not fp:
                continue
            norm = str(pathlib.Path(fp).expanduser().resolve())
            by_folder.setdefault(norm, []).append({"id": g["id"], "name": g["name"]})
        return [
            {"folder_path": fp, "groups": gs}
            for fp, gs in by_folder.items()
            if len(gs) >= 2
        ]

    async def trigger_member_session_handoff(
        self,
        group_id: str,
        member_id: str,
        reason: str = "",
        *,
        prewritten_handoff: str = "",
    ) -> dict[str, Any]:
        """Ask the member to write its own free-form handoff (or reuse its provided handoffNote), archive it, and roll over to a clean session."""
        grp = self.db.get_group(group_id)
        member = self.db.get_member(member_id)
        if not grp or not member:
            return {"ok": False, "error": "未找到对应协作组或成员"}
        if member.get("state") in ("running", "waiting_write", "waiting_approval"):
            return {"ok": False, "error": f"{member['name']} 当前正在执行中，请等本轮完成后再切换新会话"}

        sw = self.db.get_software(member["sw_id"])
        old_sid = str(member.get("ext_session_id") or "").strip()
        handoff_text = str(prewritten_handoff or "").strip()

        if handoff_text:
            self.db.save_member_dialog(
                {
                    "group_id": group_id,
                    "member_id": member_id,
                    "msg_no": 0,
                    "turn_type": "session_handoff",
                    "prompt_payload": f"[成员主动触发切换新会话] {reason}",
                    "response_text": handoff_text,
                    "model_used": member.get("model", ""),
                    "effort_used": member.get("effort", "low"),
                    "tokens_est": 0,
                    "cached_tokens": 0,
                    "sync_manifest": [],
                }
            )
        elif sw and sw.get("status") == "connected" and old_sid:
            try:
                self.db.update_member(member_id, {"state": "running", "action_text": "编写转交说明…"})
                self.recompute_group_status(group_id)
                h_prompt = build_self_handoff_prompt(member["name"], grp.get("goal", ""), reason=reason)
                res = await self._execute_member_llm_call(
                    group=grp,
                    member=member,
                    sw=sw,
                    prompt_text=h_prompt,
                    turn_type="session_handoff",
                    msg_no_ref=0,
                    effective_cwd=grp["folder_path"],
                    effective_perm_override="read",
                )
                handoff_text = (res.get("text") or "").strip()
            except Exception:
                handoff_text = ""
            finally:
                self.db.update_member(member_id, {"state": "idle", "action_text": "空闲"})

        ui_handoff_summary = ""
        if not handoff_text:
            recent_d = self.db.list_member_active_session_dialogs(member_id)
            why_en = reason.strip() or "manual fresh session requested"
            why_cn = reason.strip() or "手动开启新会话"
            if recent_d:
                last_resp = (recent_d[-1].get("response_text") or "").strip()[:420]
                handoff_text = (
                    f"Prior session completed {len(recent_d)} turns before rolling over (reason: {why_en}). "
                    f"Latest output excerpt:\n{last_resp}\n"
                    "Check the current group goal, confirmed consensus, and latest workspace files before proceeding."
                )
                ui_handoff_summary = f"前序会话已完成 {len(recent_d)} 轮交互（原因：{why_cn}），已带入最近结论摘要并切换干净新会话。"
            else:
                handoff_text = (
                    f"Started a fresh clean session as requested (reason: {why_en}). "
                    f'Align with the group goal ("{grp.get("goal", "")}"), confirmed consensus, and current workspace files before acting.'
                )
                ui_handoff_summary = f"已按要求开启干净新会话（原因：{why_cn}），将对齐本组主目标与已定共识继续推进。"
            self.db.save_member_dialog(
                {
                    "group_id": group_id,
                    "member_id": member_id,
                    "msg_no": 0,
                    "turn_type": "session_handoff",
                    "prompt_payload": f"[会话转交标记] {reason}",
                    "response_text": handoff_text,
                    "model_used": member.get("model", ""),
                    "effort_used": member.get("effort", "low"),
                    "tokens_est": 0,
                    "cached_tokens": 0,
                    "sync_manifest": [],
                }
            )

        past = list(member.get("past_sessions") or [])
        seq = len(past) + 1
        rel_handoff = save_self_handoff_file(
            folder_path=grp["folder_path"],
            member_name=member["name"],
            old_session_id=old_sid or "local",
            handoff_text=handoff_text,
            seq=seq,
        )
        safe_m = re.sub(r'[\\/:*?"<>|\s]+', "-", member["name"]).strip("-")[:48] or "member"
        safe_sid = re.sub(r'[\\/:*?"<>|\s]+', "-", (old_sid or "local")).strip("-")[:28] or "local"
        arc_rel = f".unitable/sessions/{safe_m}-{safe_sid}.md"
        past.append(
            {
                "session_id": old_sid or f"local-{seq}",
                "archive_rel_path": arc_rel,
                "handoff_rel_path": rel_handoff,
                "ended_at": now_hm(),
            }
        )
        handoff_obj = {
            "seq": seq,
            "old_session_id": old_sid or f"local-{seq}",
            "handoff_text": handoff_text,
            "handoff_rel_path": rel_handoff,
            "created_at": now_iso(),
        }

        self.registry.close_runner(f"member:{member_id}")
        upd_m = self.db.update_member(
            member_id,
            {
                "ext_session_id": "",
                "synced_context": {},
                "past_sessions": past,
                "last_handoff": handoff_obj,
                "state": "idle",
                "action_text": "已换新会话",
            },
        )
        conn_kind = classify_software_connection_kind(sw)
        detail_note = (
            f"转交说明已存至 `{rel_handoff}`；下一轮将在同一工作区开启新会话并自动带入历任老会话编号与本地会话记录路径。"
            if conn_kind == "native_app"
            else "已生成自写转交说明；下一轮将为该纯推理接口重建干净请求上下文。"
        )
        notice = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": member["id"],
                "sender_name": member["name"],
                "kind": "notice",
                "text": f"{member['name']} 已写好会话转交说明并切换至干净新会话。",
                "card": {
                    "card_kind": "notice",
                    "level": "info",
                    "summary": f"{member['name']} 已完成自写转交并切换干净新会话（第 {seq} 次接力）",
                    "detail": f"{detail_note}\n\n转交摘要：{(ui_handoff_summary or handoff_text)[:280]}",
                },
            }
        )
        self._append_and_emit_message(grp, notice)
        self.db.append_group_event(group_id, "session_handoff", {"member_id": member_id, "seq": seq})
        updated_g = self.recompute_group_status(group_id) or grp
        return {"ok": True, "member": upd_m, "handoff": handoff_obj, "group": self._enrich_group_for_client(updated_g)}

    async def run_quick_collab_action(
        self,
        group_id: str,
        *,
        action_kind: str,
        prompt_text: str = "",
        member_names: list[str] | None = None,
        target_rel_path: str = "",
        pre_edit_readonly: bool | None = None,
        timeout_sec: int = 180,
    ) -> dict[str, Any]:
        """
        Execute one of the 3 plain-Chinese collaboration quick buttons (`R09-v2.3` & `S02-v1.6` Ch 10.2):
        - `isolated_compare`: `[分别出方案，再帮我比]` (blind draft isolation + timeout degradation + comparison card)
        - `execute_direction`: `[按这个方向做出来]` (1-person direct or staged execution)
        - `independent_verify`: `[找另一位帮我核对一遍]` (picks non-author controlled read-only member to verify!)
        """
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        if pre_edit_readonly is not None:
            grp = self.db.update_group(group_id, {"pre_edit_readonly": bool(pre_edit_readonly)}) or grp

        members = grp.get("members") or []
        sw_map = {s["id"]: s for s in self.db.list_softwares()}

        if action_kind == "isolated_compare":
            topic = (prompt_text or grp.get("goal") or "").strip()
            if not topic:
                return {"ok": False, "error": "请先输入或确认要对比的问题方向"}
            cands = []
            for m in members:
                sw = sw_map.get(m["sw_id"])
                if not sw or sw.get("status") != "connected":
                    continue
                if member_names and m["name"] not in member_names:
                    continue
                ok_iso, _ = can_join_isolated_readonly(sw)
                if ok_iso:
                    cands.append(m)
            if not member_names and len(cands) > 3:
                non_owners = [m for m in cands if not m.get("is_owner")]
                cands = non_owners[:3] if len(non_owners) >= 2 else cands[:3]
            if len(cands) < 2:
                return {
                    "ok": False,
                    "error": "发起多方独立对比至少需要本组内有 2 位已连接的受控成员（自定义命令行不可作为受保护隔离成员）；可先点右上角「成员」添加一位成员。",
                }

            round_id = f"cmp-{uuid.uuid4().hex[:6]}"
            ws_root = pathlib.Path(grp["folder_path"]).expanduser().resolve()
            for cm in cands:
                (ws_root / ".unitable" / "blind_drafts" / round_id / cm["name"]).mkdir(parents=True, exist_ok=True)

            b_rounds = list(grp.get("blind_rounds") or [])
            round_entry = {
                "id": round_id,
                "topic": topic,
                "member_names": [m["name"] for m in cands],
                "status": "collecting",
                "created_at": now_hm(),
            }
            b_rounds.append(round_entry)
            grp = self.db.update_group(group_id, {"blind_rounds": b_rounds}) or grp

            u_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": "user",
                    "sender_name": "我",
                    "kind": "chat",
                    "text": f"【发起多方独立对比】请 {', '.join('@' + m['name'] for m in cands)} 各自独立给出方案（未收齐前草稿互相隔离）：\n{topic}",
                }
            )
            self._append_and_emit_message(grp, u_msg)

            async def _orchestrate_blind_round() -> None:
                tasks_map: dict[str, asyncio.Task[None]] = {}
                for cm in cands:
                    indiv_prompt = render_prompt(
                        "quick_collab_blind_compare",
                        {"topic": topic},
                        db=self.db,
                    )
                    t_c = asyncio.create_task(
                        self._run_member_turn_pipeline(
                            group_id=group_id,
                            member_id=cm["id"],
                            user_msg_ids=[u_msg["id"]],
                            direct_texts=[indiv_prompt],
                            quote_obj=None,
                            forwarded_msg_nos=[],
                            brief=None,
                            direct_from_user=False,
                            effective_perm_override="read",
                        )
                    )
                    self._member_tasks[cm["id"]] = t_c
                    tasks_map[cm["name"]] = t_c

                done_set, pending_set = await asyncio.wait(
                    list(tasks_map.values()),
                    timeout=max(20.0, float(timeout_sec)),
                )
                timed_out_names = [name for name, t_obj in tasks_map.items() if t_obj in pending_set]
                for t_p in pending_set:
                    t_p.cancel()

                cur_g2 = self.db.get_group(group_id)
                if not cur_g2:
                    return
                rounds2 = list(cur_g2.get("blind_rounds") or [])
                for r_it in rounds2:
                    if r_it.get("id") == round_id:
                        r_it["status"] = "partial_ready" if timed_out_names else "completed"
                        r_it["timed_out_members"] = timed_out_names
                cur_g2 = self.db.update_group(group_id, {"blind_rounds": rounds2}) or cur_g2

                # Build comparison card immediately from collected replies (degrades gracefully if 1 timed out!)
                all_m_after = [m for m in self.db.list_messages(group_id) if int(m["msg_no"]) > int(u_msg["msg_no"])]
                cols = []
                summary_map: dict[str, str] = {}
                for idx_c, cm in enumerate(cands):
                    rep = next((x for x in reversed(all_m_after) if x.get("sender_id") == cm["id"] and x.get("kind") == "chat"), None)
                    if cm["name"] in timed_out_names or not rep or rep.get("interrupted"):
                        summary_map[cm["name"]] = "（超时或连接中断未交卷，未卡住其余成员）"
                    else:
                        clean_s = re.sub(r"\s+", " ", (rep.get("text") or "").strip())[:140]
                        summary_map[cm["name"]] = f"#{rep['msg_no']}：{clean_s}"
                        cols.append(
                            {
                                "id": cm["name"],
                                "label": f"{cm['name']} 方案",
                                "author": cm["name"],
                                "recommended": len(cols) == 0,
                            }
                        )
                if cols:
                    deg_note = f"（注：{', '.join(timed_out_names)} 超时未完成，已先基于交卷方案生成对比，不阻塞推进）" if timed_out_names else "各方独立方案已收齐并解除草稿隔离，请选择后续采用方向："
                    m_card = {
                        "card_kind": "matrix_card",
                        "status": "pending",
                        "title": f"多方独立方案对比：{topic[:28]}",
                        "columns": cols,
                        "rows": [
                            {"dimension": "核心方案摘要与楼层", "values": {c["id"]: summary_map.get(c["id"], "") for c in cols}},
                        ],
                        "recommended_id": cols[0]["id"],
                        "reason": deg_note,
                        "proposer": "独立对比汇总",
                    }
                    c_msg = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": "system",
                            "sender_name": "独立对比汇总",
                            "kind": "chat",
                            "text": f"多方独立对比已完成。{deg_note}",
                            "card": m_card,
                            "needs_me": True,
                        }
                    )
                    self._append_and_emit_message(cur_g2, c_msg)
                    self.recompute_group_status(group_id)

            asyncio.create_task(_orchestrate_blind_round())
            return {"ok": True, "round_id": round_id, "participants": [m["name"] for m in cands]}

        if action_kind == "independent_verify":
            dlvs = list(grp.get("deliverables") or [])
            target_d = next((d for d in reversed(dlvs) if target_rel_path and d.get("rel_path") == target_rel_path), None)
            if not target_d and dlvs:
                target_d = dlvs[-1]
            msgs = self.db.list_messages(group_id)
            last_work_msg = next(
                (m for m in reversed(msgs) if m.get("sender_id") not in ("user", "system") and m.get("kind") == "chat"),
                None,
            )
            author_name = (target_d or {}).get("author") or (last_work_msg or {}).get("sender_name") or ""
            verifier = None
            for m in members:
                if m["name"] == author_name:
                    continue
                sw = sw_map.get(m["sw_id"])
                if sw and sw.get("status") == "connected" and can_join_isolated_readonly(sw)[0]:
                    verifier = m
                    break
            if not verifier:
                return {
                    "ok": False,
                    "error": f"独立核对需要除原作者（{author_name or '当前执行人'}）之外的另一位已连接受控成员；请先点顶栏「成员 ▾ → + 添加成员」新增一位只读核对成员。",
                }

            target_desc = (
                f"文件 `{target_d['rel_path']}`（由 {author_name} 提交）"
                if target_d and target_d.get("rel_path")
                else (f"消息 #{last_work_msg['msg_no']}（由 {author_name} 提交）" if last_work_msg else "最新阶段成果")
            )
            u_msg = self.db.add_message(
                {
                    "group_id": group_id,
                    "sender_id": "user",
                    "sender_name": "我",
                    "kind": "chat",
                    "text": f"@{verifier['name']} 请在「只能看」权限下独立核对 {target_desc}：对照本组主目标「{grp.get('goal','')}」逐项检查事实出处、边界遗漏与表达规范，如果核对通过请在末尾附 `declare_deliverables` 将状态更新为 `verified`。",
                }
            )
            self._append_and_emit_message(grp, u_msg)
            target_desc_en = (
                f"file `{target_d['rel_path']}`"
                if target_d and target_d.get("rel_path")
                else (f"message #{last_work_msg['msg_no']}" if last_work_msg else "the latest deliverable")
            )
            if target_d:
                dlv_title = target_d.get("title") or target_d.get("rel_path") or "阶段成果"
                dlv_rel = target_d.get("rel_path") or ""
                dlv_json = json.dumps(
                    {
                        "type": "declare_deliverables",
                        "items": [
                            {
                                "title": dlv_title,
                                "relPath": dlv_rel,
                                "trustStatus": "verified",
                                "note": f"经 {verifier['name']} 独立核对通过",
                            }
                        ],
                    },
                    ensure_ascii=False,
                )
                verdict_tail = (
                    "Reply in plain daily Chinese.\n"
                    "- Clean pass (no `[P0]`/`[P1]` defect): state pass and append:\n"
                    "```unitable-action\n"
                    f"{dlv_json}\n"
                    "```\n"
                    "- Any `[P0]`/`[P1]` defect or unverified critical claim: do not emit `verified`; list proven findings for rework."
                )
            else:
                verdict_tail = (
                    "If no `[P0]`/`[P1]` defect is found, state an explicit pass verdict in plain daily Chinese; "
                    "otherwise list proven findings for rework."
                )
            v_prompt = render_prompt(
                "quick_collab_independent_verify",
                {
                    "target_desc": target_desc_en,
                    "author_name": author_name or "the previous member",
                    "group_goal": grp.get("goal", ""),
                    "verdict_tail": verdict_tail,
                },
                db=self.db,
            )
            t_v = asyncio.create_task(
                self._run_member_turn_pipeline(
                    group_id=group_id,
                    member_id=verifier["id"],
                    user_msg_ids=[u_msg["id"]],
                    direct_texts=[v_prompt],
                    quote_obj=None,
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=True,
                    effective_perm_override="read",
                )
            )
            self._member_tasks[verifier["id"]] = t_v
            return {"ok": True, "verifier": verifier["name"], "author": author_name}

        # `execute_direction`: `[按这个方向做出来]` (#04 & #05)
        default_direction, ro_prefix_tpl = parse_execute_direction_prompt(
            get_effective_prompt("quick_collab_execute_direction", db=self.db)
        )
        direction = (prompt_text or default_direction).strip()
        workers = [
            m
            for m in members
            if not m.get("is_owner") and sw_map.get(m["sw_id"], {}).get("status") == "connected"
        ]
        target_exec = workers[0] if len(workers) == 1 else next((m for m in members if m.get("is_owner")), members[0] if members else None)
        if not target_exec:
            return {"ok": False, "error": "本组当前没有可用成员"}
        ro_prefix = ro_prefix_tpl if grp.get("pre_edit_readonly") else ""
        await self.send_user_message(
            group_id=group_id,
            text=f"@{target_exec['name']} {ro_prefix}{direction}",
        )
        return {"ok": True, "assignee": target_exec["name"]}

    def update_matter_ledger(self, group_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        ledger = dict(grp.get("matter_ledger") or {})
        if "boundaries" in patch and isinstance(patch["boundaries"], list):
            ledger["boundaries"] = [str(x).strip() for x in patch["boundaries"] if str(x).strip()]
        if "materials_and_questions" in patch and isinstance(patch["materials_and_questions"], list):
            ledger["materials_and_questions"] = [str(x).strip() for x in patch["materials_and_questions"] if str(x).strip()]
        upd_fields: dict[str, Any] = {"matter_ledger": ledger}
        if "goal" in patch and patch["goal"] is not None:
            upd_fields["goal"] = str(patch["goal"]).strip()
        if "pre_edit_readonly" in patch:
            upd_fields["pre_edit_readonly"] = bool(patch["pre_edit_readonly"])
        updated = self.db.update_group(group_id, upd_fields) or grp
        self.db.append_group_event(group_id, "ledger_updated", upd_fields)
        recomp = self.recompute_group_status(group_id) or updated
        return {"ok": True, "group": self._enrich_group_for_client(recomp)}

    def update_deliverable_status(
        self, group_id: str, deliverable_id: str, trust_status: str, note: str = ""
    ) -> dict[str, Any]:
        if trust_status not in ("draft", "self_checked", "verified", "accepted"):
            return {"ok": False, "error": "无效的成果可信状态"}
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        dlvs = list(grp.get("deliverables") or [])
        found = False
        for d in dlvs:
            if d.get("id") == deliverable_id or d.get("rel_path") == deliverable_id:
                old_ts = d.get("trust_status")
                d["trust_status"] = trust_status
                if note:
                    d["note"] = note
                d["updated_at"] = now_hm()
                found = True
                # Record subtle acceptance/rework preference signal for the deliverable author (`S15-v0.2`)
                if trust_status != old_ts and d.get("author"):
                    author_mem = next((m for m in (grp.get("members") or []) if m.get("name") == d.get("author")), None)
                    if author_mem:
                        sig = "accept" if trust_status == "accepted" else ("rework" if trust_status == "draft" and old_ts in ("self_checked", "verified", "accepted") else "")
                        if sig:
                            self.record_subtle_model_feedback(
                                sw_id=author_mem.get("sw_id", ""),
                                model_id=author_mem.get("model", ""),
                                effort=author_mem.get("effort", ""),
                                role_kind=author_mem.get("role_kind", "worker"),
                                role_title=author_mem.get("role_title", ""),
                                text=f"{d.get('title', '')} {d.get('rel_path', '')}",
                                signal_type=sig,
                                group_id=group_id,
                                msg_no=int(d.get("msg_no") or 0),
                                note=f"交付成果状态变为 {trust_status}",
                            )
                break
        if not found and deliverable_id:
            dlvs.append(
                {
                    "id": f"dlv-{uuid.uuid4().hex[:6]}",
                    "title": pathlib.Path(deliverable_id).name or deliverable_id,
                    "rel_path": deliverable_id,
                    "author": "我",
                    "verifier": "",
                    "msg_no": 0,
                    "trust_status": trust_status,
                    "note": note,
                    "updated_at": now_hm(),
                }
            )
        updated = self.db.update_group(group_id, {"deliverables": dlvs}) or grp
        recomp = self.recompute_group_status(group_id) or updated
        return {"ok": True, "group": self._enrich_group_for_client(recomp)}

    # -------------------- Shared 3-Level Plan & Unassigned Backlog API Helpers (`Phase 2`) --------------------

    def get_group_plan_payload(self, group_id: str) -> dict[str, Any]:
        from .plan_engine import build_plan_tree

        items = self.db.list_plan_items(group_id)
        revs = self.db.list_plan_revisions(group_id, limit=60)
        tree = build_plan_tree(items)
        grp = self.db.get_group(group_id)
        return {
            "ok": True,
            "group_id": group_id,
            "themes": tree["themes"],
            "backlog": tree["backlog"],
            "dependency_graph": tree["dependency_graph"],
            "summary": tree["summary"],
            "items": items,
            "revisions": revs,
            "group": self._enrich_group_for_client(grp) if grp else None,
        }

    def create_plan_item_api(
        self,
        group_id: str,
        body: dict[str, Any],
        *,
        actor_id: str = "user",
        actor_name: str = "我",
        actor_role: str = "user",
        source_msg_no: int = 0,
    ) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到对应协作组"}
        members_by_name = {m["name"]: m for m in (grp.get("members") or [])}
        ass_name = str(body.get("assignee_name") or body.get("assignee") or body.get("owner") or "").lstrip("@").strip()
        ass_m = members_by_name.get(ass_name)
        try:
            item = self.db.create_plan_item(
                {
                    "group_id": group_id,
                    "bucket": str(body.get("bucket") or "plan"),
                    "parent_id": str(body.get("parent_id") or ""),
                    "insert_after_item_id": str(body.get("insert_after_item_id") or ""),
                    "sort_order": body.get("sort_order"),
                    "depends_on": body.get("depends_on") if isinstance(body.get("depends_on"), list) else [],
                    "title": str(body.get("title") or "").strip(),
                    "description": str(body.get("description") or ""),
                    "criteria": str(body.get("criteria") or ""),
                    "importance": str(body.get("importance") or "normal"),
                    "status": body.get("status"),
                    "created_by_id": actor_id,
                    "created_by_name": actor_name,
                    "assignee_id": ass_m["id"] if ass_m else "",
                    "assignee_name": ass_name,
                    "source_msg_no": source_msg_no,
                }
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self.db.add_plan_revision(
            {
                "group_id": group_id,
                "item_id": item["id"],
                "actor_id": actor_id,
                "actor_name": actor_name,
                "change_kind": "create",
                "after": {"title": item["title"], "bucket": item["bucket"], "depth": item["depth"], "importance": item["importance"], "assignee_name": item["assignee_name"]},
                "reason": str(body.get("reason") or f"{actor_name} 新增{'待分配需求池条目' if item['bucket'] == 'backlog' else '计划项'}"),
                "approval_status": "auto_applied",
                "notice_msg_no": source_msg_no,
            }
        )
        self.recompute_group_status(group_id)
        return {"ok": True, "item": item, **self.get_group_plan_payload(group_id)}

    def update_plan_item_api(
        self,
        group_id: str,
        item_id: str,
        patch: dict[str, Any],
        *,
        actor_id: str = "user",
        actor_name: str = "我",
        actor_role: str = "user",
        reason: str = "",
        source_msg_no: int = 0,
        attach_to_msg_id: str = "",
        emit_chat_card: bool = True,
    ) -> dict[str, Any]:
        from .plan_engine import build_plan_card_payload, classify_worker_adjustment

        grp = self.db.get_group(group_id)
        item = self.db.get_plan_item(item_id)
        if not grp or not item or item["group_id"] != group_id:
            return {"ok": False, "error": "未找到对应的计划项"}

        clean_patch = dict(patch or {})
        if "assignee" in clean_patch and "assignee_name" not in clean_patch:
            clean_patch["assignee_name"] = str(clean_patch.pop("assignee") or "").lstrip("@").strip()
        if "assignee_name" in clean_patch:
            ass_name = str(clean_patch["assignee_name"] or "").lstrip("@").strip()
            clean_patch["assignee_name"] = ass_name
            m_match = next((m for m in (grp.get("members") or []) if m["name"] == ass_name), None)
            clean_patch["assignee_id"] = m_match["id"] if m_match else ""

        scope, scope_reason = classify_worker_adjustment(
            actor_role=actor_role,
            actor_name=actor_name,
            item=item,
            patch=clean_patch,
        )
        before_snap = {
            "title": item["title"],
            "criteria": item["criteria"],
            "importance": item["importance"],
            "status": item["status"],
            "sort_order": item["sort_order"],
            "assignee_name": item["assignee_name"],
            "blocker_reason": item["blocker_reason"],
            "parent_id": item["parent_id"],
        }

        if scope == "major":
            pending_obj = {
                "actor_id": actor_id,
                "actor_name": actor_name,
                "patch": clean_patch,
                "reason": reason or scope_reason,
                "scope_reason": scope_reason,
                "source_msg_no": source_msg_no,
                "requested_at": now_iso(),
            }
            updated = self.db.update_plan_item(item_id, {"pending_change": pending_obj})
            rev = self.db.add_plan_revision(
                {
                    "group_id": group_id,
                    "item_id": item_id,
                    "actor_id": actor_id,
                    "actor_name": actor_name,
                    "change_kind": "propose_major",
                    "before": before_snap,
                    "after": clean_patch,
                    "reason": reason or scope_reason,
                    "approval_status": "pending_owner",
                    "notice_msg_no": source_msg_no,
                }
            )
            if emit_chat_card:
                p_card = build_plan_card_payload(
                    title=f"计划变更待确认：{item['title']}",
                    level=item["depth"],
                    mode="adjust",
                    author=actor_name,
                    assignee=item.get("assignee_name") or "",
                    importance=str(clean_patch.get("importance") or item["importance"]),
                    summary=f"{actor_name} 申请调整该计划（{scope_reason}）：{reason or '请群主核对后决定是否采纳'}",
                    delta={"before": before_snap, "after": clean_patch, "reason": reason or scope_reason},
                    item_id=item_id,
                    revision_id=rev.get("id", ""),
                    approval_status="pending_owner",
                    collapsed=False,
                )
                if attach_to_msg_id:
                    upd_m = self.db.update_message(attach_to_msg_id, {"card": p_card, "needs_me": True})
                    self.emit("message_updated", {"group_id": group_id, "message": upd_m})
                else:
                    n_msg = self.db.add_message(
                        {
                            "group_id": group_id,
                            "sender_id": actor_id,
                            "sender_name": actor_name,
                            "kind": "chat",
                            "text": f"我建议调整计划「{item['title']}」（原因：{reason or scope_reason}），请群主确认。",
                            "card": p_card,
                            "needs_me": True,
                        }
                    )
                    self._append_and_emit_message(grp, n_msg)
            self.recompute_group_status(group_id)
            return {"ok": True, "approval_status": "pending_owner", "item": updated, "revision": rev, **self.get_group_plan_payload(group_id)}

        if clean_patch.get("delete"):
            self.db.delete_plan_item(item_id)
            updated = None
            ck = "delete"
        else:
            try:
                updated = self.db.update_plan_item(item_id, clean_patch)
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
            ck = "status" if set(clean_patch.keys()) <= {"status", "evidence_msg_no", "blocker_reason"} else "update"

        after_snap = (
            {
                "title": updated["title"],
                "criteria": updated["criteria"],
                "importance": updated["importance"],
                "status": updated["status"],
                "sort_order": updated["sort_order"],
                "assignee_name": updated["assignee_name"],
                "blocker_reason": updated["blocker_reason"],
                "parent_id": updated["parent_id"],
            }
            if updated
            else {"deleted": True}
        )
        rev = self.db.add_plan_revision(
            {
                "group_id": group_id,
                "item_id": item_id,
                "actor_id": actor_id,
                "actor_name": actor_name,
                "change_kind": ck,
                "before": before_snap,
                "after": after_snap,
                "reason": reason or f"{actor_name} 调整了计划项",
                "approval_status": "auto_applied",
                "notice_msg_no": source_msg_no,
            }
        )
        if scope == "minor" and emit_chat_card:
            p_card = build_plan_card_payload(
                title=f"计划已微调（通知群主）：{item['title']}",
                level=item["depth"],
                mode="adjust",
                author=actor_name,
                assignee=(updated or item).get("assignee_name") or "",
                importance=(updated or item).get("importance") or "normal",
                summary=reason or "执行层细节已同步更新，群主可在计划面板随时查看或回退",
                delta={"before": before_snap, "after": after_snap, "reason": reason},
                item_id=item_id,
                revision_id=rev.get("id", ""),
                approval_status="auto_applied",
                collapsed=True,
            )
            if attach_to_msg_id:
                upd_m = self.db.update_message(attach_to_msg_id, {"card": p_card})
                self.emit("message_updated", {"group_id": group_id, "message": upd_m})
            else:
                n_msg = self.db.add_message(
                    {
                        "group_id": group_id,
                        "sender_id": actor_id,
                        "sender_name": actor_name,
                        "kind": "notice",
                        "text": f"已微调计划「{item['title']}」并同步给群主：{reason or '执行层细化更新'}",
                        "card": p_card,
                    }
                )
                self._append_and_emit_message(grp, n_msg)

        self.recompute_group_status(group_id)
        return {"ok": True, "approval_status": "auto_applied", "item": updated, "revision": rev, **self.get_group_plan_payload(group_id)}

    def delete_plan_item_api(
        self,
        group_id: str,
        item_id: str,
        *,
        actor_id: str = "user",
        actor_name: str = "我",
        actor_role: str = "user",
        reason: str = "",
    ) -> dict[str, Any]:
        return self.update_plan_item_api(
            group_id,
            item_id,
            {"delete": True},
            actor_id=actor_id,
            actor_name=actor_name,
            actor_role=actor_role,
            reason=reason or f"{actor_name} 移除了计划项",
            emit_chat_card=False,
        )

    def promote_backlog_item_api(
        self,
        group_id: str,
        item_id: str,
        body: dict[str, Any],
        *,
        actor_id: str = "user",
        actor_name: str = "我",
    ) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        item = self.db.get_plan_item(item_id)
        if not grp or not item or item["group_id"] != group_id:
            return {"ok": False, "error": "未找到对应的需求池条目"}
        if item["bucket"] != "backlog":
            return {"ok": False, "error": "该条目已在正式计划中"}

        parent_id = str(body.get("parent_id") or "").strip()
        if not parent_id:
            # Ensure a default Level-1 theme exists so promoted tasks cleanly enter Level-2
            existing = self.db.list_plan_items(group_id)
            first_theme = next((x for x in existing if x["bucket"] == "plan" and x["depth"] == 1), None)
            if first_theme:
                parent_id = first_theme["id"]
            else:
                new_th = self.db.create_plan_item(
                    {
                        "group_id": group_id,
                        "bucket": "plan",
                        "parent_id": "",
                        "title": "主线推进计划",
                        "importance": "high",
                        "status": "todo",
                        "created_by_id": actor_id,
                        "created_by_name": actor_name,
                    }
                )
                parent_id = new_th["id"]

        ass_name = str(body.get("assignee_name") or body.get("assignee") or "").lstrip("@").strip()
        ass_m = next((m for m in (grp.get("members") or []) if m["name"] == ass_name), None)
        patch = {
            "bucket": "plan",
            "parent_id": parent_id,
            "status": "todo",
            "assignee_id": ass_m["id"] if ass_m else "",
            "assignee_name": ass_name,
        }
        if body.get("importance"):
            patch["importance"] = body["importance"]
        if body.get("criteria") is not None:
            patch["criteria"] = str(body["criteria"])
        try:
            updated = self.db.update_plan_item(item_id, patch)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self.db.add_plan_revision(
            {
                "group_id": group_id,
                "item_id": item_id,
                "actor_id": actor_id,
                "actor_name": actor_name,
                "change_kind": "promote_backlog",
                "before": {"bucket": "backlog", "status": item["status"]},
                "after": {"bucket": "plan", "parent_id": parent_id, "assignee_name": ass_name, "status": "todo"},
                "reason": str(body.get("reason") or f"{actor_name} 将需求池条目转入正式计划"),
                "approval_status": "auto_applied",
            }
        )
        self.recompute_group_status(group_id)
        return {"ok": True, "item": updated, **self.get_group_plan_payload(group_id)}

    def review_plan_change_api(
        self,
        group_id: str,
        item_id: str,
        decision: str,
        *,
        actor_id: str = "user",
        actor_name: str = "我",
        note: str = "",
    ) -> dict[str, Any]:
        grp = self.db.get_group(group_id)
        item = self.db.get_plan_item(item_id)
        if not grp or not item or item["group_id"] != group_id:
            return {"ok": False, "error": "未找到对应的计划项"}
        pending = item.get("pending_change")
        if not isinstance(pending, dict):
            return {"ok": True, "item": item, **self.get_group_plan_payload(group_id)}

        dec = "reject" if str(decision or "").strip().lower() in ("reject", "cancel", "deny") else "approve"
        before_snap = {"title": item["title"], "criteria": item["criteria"], "importance": item["importance"], "assignee_name": item["assignee_name"]}
        if dec == "approve":
            p_patch = dict(pending.get("patch") or {})
            if p_patch.get("delete"):
                self.db.delete_plan_item(item_id)
                updated = None
            else:
                p_patch["pending_change"] = None
                updated = self.db.update_plan_item(item_id, p_patch)
            self.db.add_plan_revision(
                {
                    "group_id": group_id,
                    "item_id": item_id,
                    "actor_id": actor_id,
                    "actor_name": actor_name,
                    "change_kind": "approve_major",
                    "before": before_snap,
                    "after": p_patch,
                    "reason": note or f"{actor_name} 同意了 {pending.get('actor_name', '成员')} 的计划调整",
                    "approval_status": "approved",
                }
            )
        else:
            updated = self.db.update_plan_item(item_id, {"pending_change": None})
            self.db.add_plan_revision(
                {
                    "group_id": group_id,
                    "item_id": item_id,
                    "actor_id": actor_id,
                    "actor_name": actor_name,
                    "change_kind": "reject_major",
                    "before": pending.get("patch"),
                    "after": before_snap,
                    "reason": note or f"{actor_name} 退回了 {pending.get('actor_name', '成员')} 的计划调整",
                    "approval_status": "rejected",
                }
            )
        self.recompute_group_status(group_id)
        return {"ok": True, "decision": dec, "item": updated, **self.get_group_plan_payload(group_id)}

    def rollback_plan_revision_api(
        self,
        group_id: str,
        rev_id: str,
        *,
        actor_id: str = "user",
        actor_name: str = "我",
    ) -> dict[str, Any]:
        revs = self.db.list_plan_revisions(group_id, limit=200)
        target = next((r for r in revs if r["id"] == rev_id), None)
        if not target:
            return {"ok": False, "error": "未找到对应的计划修改记录"}
        item_id = target.get("item_id") or ""
        before_obj = target.get("before")
        if not item_id or not isinstance(before_obj, dict):
            return {"ok": False, "error": "该条记录没有可恢复的改前快照"}
        cur = self.db.get_plan_item(item_id)
        if not cur or cur["group_id"] != group_id:
            return {"ok": False, "error": "对应计划项已不存在，无法回退"}
        allowed_fields = ("title", "criteria", "importance", "status", "sort_order", "assignee_name", "blocker_reason", "parent_id")
        restore_patch = {k: before_obj[k] for k in allowed_fields if k in before_obj}
        updated = self.db.update_plan_item(item_id, restore_patch)
        self.db.add_plan_revision(
            {
                "group_id": group_id,
                "item_id": item_id,
                "actor_id": actor_id,
                "actor_name": actor_name,
                "change_kind": "rollback",
                "before": {"title": cur["title"], "status": cur["status"], "importance": cur["importance"]},
                "after": restore_patch,
                "reason": f"{actor_name} 回退了记录 {rev_id}",
                "approval_status": "auto_applied",
            }
        )
        self.recompute_group_status(group_id)
        return {"ok": True, "item": updated, **self.get_group_plan_payload(group_id)}

    # ==================== Phase 3: Quota-Aware Unattended Auto-Continue & Persistent Wakeups ====================
    def propose_auto_continue_card(
        self,
        group_id: str,
        *,
        initiated_by_name: str = "系统",
        reason: str = "",
        default_reserve_pct: Any = 15,
    ) -> dict[str, Any]:
        """Emit a unified `form_card` (with native reserve-floor range slider) so the user explicitly opts in."""
        from .quota_tracker import clamp_reserve_floor_pct, evaluate_auto_resume_readiness

        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        if grp.get("archived"):
            return {"ok": False, "error": "已归档协作组无法开启无人值守续跑"}

        cur_ac = grp.get("auto_continue") if isinstance(grp.get("auto_continue"), dict) else {}
        init_floor = clamp_reserve_floor_pct(
            cur_ac.get("reserve_floor_pct") if cur_ac.get("reserve_floor_pct") is not None else default_reserve_pct
        )
        init_steps = int(cur_ac.get("max_steps_per_wake") or 3)
        step_opt_map = {1: "1 步（最稳妥）", 3: "3 步（推荐默认）", 5: "5 步（连续多步）"}
        default_step_lbl = step_opt_map.get(init_steps, "3 步（推荐默认）")

        members = grp.get("members") or []
        prev_selected = set(str(x) for x in (cur_ac.get("member_ids") or []))
        fields: list[dict[str, Any]] = [
            {
                "key": "reserve_floor_pct",
                "label": "保底预留余量（剩余额度触及该比例即自动暂停，等待官方刷新后再继续）",
                "kind": "range",
                "value": init_floor,
                "min": 0,
                "max": 50,
                "step": 1,
                "unit": "%",
            },
            {
                "key": "max_steps_per_wake",
                "label": "每次自动唤醒最多推进步数（防无限循环）",
                "kind": "select",
                "value": default_step_lbl,
                "options": ["1 步（最稳妥）", "3 步（推荐默认）", "5 步（连续多步）"],
            },
        ]
        member_map: dict[str, dict[str, str]] = {}
        for m in members:
            sw = self.db.get_software(m.get("sw_id") or "")
            is_conn = bool(sw and sw.get("status") == "connected")
            rd = evaluate_auto_resume_readiness(
                sw.get("quota") if sw else None,
                model_name=str(m.get("model") or ""),
                reserve_floor_pct=init_floor,
            )
            if not is_conn:
                q_tag = "未连接"
            elif not rd.get("supported"):
                q_tag = "暂不支持额度监测"
            elif rd.get("remaining_pct") is not None:
                q_tag = f"当前余 {rd['remaining_pct']}%"
            else:
                q_tag = "可用"
            fkey = f"mem_{m['id']}"
            member_map[fkey] = {"member_id": m["id"], "name": m["name"], "sw_id": m.get("sw_id") or ""}
            checked_def = (m["id"] in prev_selected) if prev_selected else (is_conn and m.get("state") != "paused")
            role_tag = "群主" if m.get("is_owner") else (m.get("role_title") or "成员")
            fields.append(
                {
                    "key": fkey,
                    "label": f"允许自动唤醒 @{m['name']}（{role_tag} · {(sw.get('name') if sw else m.get('sw_id'))} · {q_tag}）",
                    "kind": "checkbox",
                    "value": bool(checked_def),
                }
            )

        owner = next((m for m in members if m.get("is_owner")), None)
        card_obj = {
            "card_kind": "form_card",
            "status": "pending",
            "title": "开启无人值守自动续跑确认",
            "summary": (
                (reason.strip() + " ") if reason.strip() else ""
            )
            + "确认后，当账号额度触及保底线或暂时限流时，系统会自动记录等待并在官方额度恢复后定时唤醒继续推进；危险命令和重大改计划仍会停下等你亲自确认。",
            "fields": fields,
            "confirm_label": "确认开启无人值守续跑",
            "auto_continue_meta": {
                "kind": "auto_continue_setup",
                "group_id": group_id,
                "member_map": member_map,
            },
        }
        msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": owner["id"] if owner else "system",
                "sender_name": owner["name"] if owner else initiated_by_name,
                "sender_role": "群主" if owner else "系统",
                "kind": "agent",
                "text": "请确认是否在本协作组开启「无人值守自动续跑」，可拖动滑块调整保底预留余量并勾选参与自动唤醒的成员：",
                "card": card_obj,
                "needs_me": True,
            }
        )
        self._append_and_emit_message(grp, msg)
        self.recompute_group_status(group_id)
        return {"ok": True, "message": msg}

    def stop_auto_continue(self, group_id: str, *, reason: str = "已由你手动停止无人值守续跑") -> dict[str, Any]:
        """Immediately disable unattended continuation and pause its persistent quota/plan wakeups."""
        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        cur_ac = dict(grp.get("auto_continue") or {})
        cur_ac["enabled"] = False
        cur_ac["stopped_at"] = now_iso()
        cur_ac["status_text"] = reason
        self.db.update_group(group_id, {"auto_continue": cur_ac})
        for f in self.db.list_followups(group_id, active_only=False):
            if f.get("trigger_kind") in ("quota_resume", "scheduled_plan") and f.get("status") in ("active", "waking"):
                self.db.update_followup(f["id"], {"status": "paused", "last_probe_summary": reason})
        notice = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": "system",
                "sender_name": "无人值守控制",
                "kind": "notice",
                "text": reason,
                "card": {"card_kind": "notice", "level": "info", "summary": reason, "detail": "可随时在群聊输入 /持续完成 重新开启。"},
            }
        )
        self._append_and_emit_message(grp, notice)
        updated = self.recompute_group_status(group_id) or self.db.get_group(group_id)
        return {"ok": True, "auto_continue": cur_ac, "group": self._enrich_group_for_client(updated) if updated else None}

    async def _activate_auto_continue_from_card(
        self,
        group_id: str,
        card: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        from .quota_tracker import clamp_reserve_floor_pct

        grp = self.db.get_group(group_id)
        if not grp:
            return {"ok": False, "error": "未找到协作组"}
        vals = payload.get("values") if isinstance(payload.get("values"), dict) else {}
        reserve_pct = clamp_reserve_floor_pct(vals.get("reserve_floor_pct", 15))
        raw_steps = str(vals.get("max_steps_per_wake") or "3")
        m_num = re.search(r"\d+", raw_steps)
        max_steps = max(1, min(10, int(m_num.group(0)) if m_num else 3))

        meta = card.get("auto_continue_meta") or {}
        member_map = meta.get("member_map") if isinstance(meta.get("member_map"), dict) else {}
        selected_ids: list[str] = []
        selected_sw_ids: set[str] = set()
        for fkey, minfo in member_map.items():
            if vals.get(fkey, True):
                mid = str(minfo.get("member_id") or "")
                if mid:
                    selected_ids.append(mid)
                sid = str(minfo.get("sw_id") or "")
                if sid:
                    selected_sw_ids.add(sid)
        if not selected_ids:
            return {"ok": False, "error": "请至少勾选一位允许自动唤醒的成员"}

        # Keep selected softwares' reserve_floor_pct aligned with user's slider choice
        for sid in selected_sw_ids:
            sw = self.db.get_software(sid)
            if sw:
                q_obj = dict(sw.get("quota") or {})
                q_obj["reserve_floor_pct"] = reserve_pct
                self.db.update_software_config(sid, {"quota": q_obj})
                self._emit_software_with_members(sid)

        ac_cfg = {
            "enabled": True,
            "reserve_floor_pct": reserve_pct,
            "max_steps_per_wake": max_steps,
            "member_ids": selected_ids,
            "enabled_at": now_iso(),
            "status_text": f"已开启（保底预留 {reserve_pct}% · 单次最多 {max_steps} 步）",
        }
        self.db.update_group(group_id, {"auto_continue": ac_cfg})
        sched = await self._schedule_or_run_unattended_step(
            group_id,
            trigger_reason="用户已确认开启无人值守自动续跑",
            refresh_quota=False,
        )
        summary = sched.get("summary") or f"已开启无人值守续跑（保底预留 {reserve_pct}% · 单次最多 {max_steps} 步）"
        return {"ok": True, "summary": summary, "auto_continue": self.db.get_group(group_id).get("auto_continue") if self.db.get_group(group_id) else ac_cfg}

    def _defer_group_for_quota_recovery(
        self,
        group_id: str,
        member_id: str,
        sw_id: str,
        parsed_quota: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Automatically mark active task waiting_quota and schedule a persistent quota_resume timer when unattended mode hits a rate limit."""
        from .quota_tracker import QUOTA_WAKE_BUFFER_SEC, format_reset_clock_short, parse_timestamp

        grp = self.db.get_group(group_id)
        if not grp or grp.get("archived") or grp.get("all_paused"):
            return None
        ac = grp.get("auto_continue") if isinstance(grp.get("auto_continue"), dict) else {}
        if not ac.get("enabled"):
            return None
        now = time.time()
        rst = parse_timestamp(parsed_quota.get("next_reset_at"), now_ts=now)
        wake_at = round((rst + QUOTA_WAKE_BUFFER_SEC) if (rst and rst > now) else (now + 900.0), 2)
        member = self.db.get_member(member_id) if member_id else None
        owner = next((m for m in (grp.get("members") or []) if m.get("is_owner")), None)
        wake_member = member or owner
        if not wake_member:
            return None

        # Mark member's active formal task as `waiting_quota`
        target_task_id = ""
        for it in self.db.list_plan_items(group_id):
            if it.get("bucket") == "plan" and it.get("status") in ("doing", "todo"):
                if not member or it.get("assignee_name") == member.get("name"):
                    target_task_id = it["id"]
                    self.update_plan_item_api(
                        group_id,
                        it["id"],
                        {
                            "status": "waiting_quota",
                            "blocker_reason": f"等待账号额度恢复（预计 {format_reset_clock_short(rst or wake_at, now_ts=now)}）",
                            "reason": "账号触发限流，已挂起等待额度恢复",
                        },
                        actor_name="系统",
                    )
                    break

        clk_str = format_reset_clock_short(rst or wake_at, now_ts=now)
        fup = self.db.upsert_persistent_wakeup(
            {
                "group_id": group_id,
                "member_id": wake_member["id"],
                "member_name": wake_member["name"],
                "title": f"额度恢复自动唤醒（@{wake_member['name']}）",
                "interval_sec": max(60, int(wake_at - now)),
                "max_attempts": 16,
                "expected_action": "账号官方额度恢复后自动核对并继续推进计划任务",
                "last_probe_summary": f"已触发限流，预计 {clk_str} 后自动唤醒继续",
                "next_run_at": wake_at,
                "trigger_kind": "quota_resume",
                "target_sw_id": sw_id,
                "target_plan_item_id": target_task_id,
                "meta": {
                    "reserve_floor_pct": int(ac.get("reserve_floor_pct") or 15),
                    "max_steps_per_wake": int(ac.get("max_steps_per_wake") or 3),
                },
            }
        )
        ac_next = dict(ac)
        ac_next["next_wake_at"] = wake_at
        ac_next["status_text"] = f"等待额度恢复，预计 {clk_str} 自动唤醒"
        self.db.update_group(group_id, {"auto_continue": ac_next})
        notice = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": "system",
                "sender_name": "额度恢复定时唤醒",
                "kind": "notice",
                "text": f"@{wake_member['name']} 当前账号已触及额度限制，已自动登记持久化定时唤醒（预计 {clk_str} 恢复后继续推进）。",
                "card": {
                    "card_kind": "notice",
                    "level": "info",
                    "summary": f"已暂挂等待额度恢复 · 预计 {clk_str} 自动唤醒",
                    "detail": "重启本地服务或电脑休眠醒来后定时器依然有效，恢复后自动按前置依赖继续。",
                },
            }
        )
        self._append_and_emit_message(grp, notice)
        self.recompute_group_status(group_id)
        return fup

    async def _schedule_or_run_unattended_step(
        self,
        group_id: str,
        *,
        trigger_reason: str = "",
        refresh_quota: bool = False,
        trigger_dispatch: bool = True,
    ) -> dict[str, Any]:
        """Evaluate ready tasks + quota reserve floor for an unattended group; either wake now or schedule quota_resume."""
        from .plan_engine import pick_next_ready_plan_items
        from .quota_tracker import evaluate_auto_resume_readiness, format_reset_clock_short

        grp = self.db.get_group(group_id)
        if not grp or grp.get("archived") or grp.get("all_paused"):
            return {"ok": False, "state": "inactive", "summary": "协作组已归档或已暂停"}
        ac = grp.get("auto_continue") if isinstance(grp.get("auto_continue"), dict) else {}
        if not ac.get("enabled"):
            return {"ok": False, "state": "disabled", "summary": "未开启无人值守续跑"}

        now = time.time()
        reserve_pct = int(ac.get("reserve_floor_pct") if ac.get("reserve_floor_pct") is not None else 15)
        max_steps = int(ac.get("max_steps_per_wake") or 3)
        allowed_ids = set(str(x) for x in (ac.get("member_ids") or []))
        members = grp.get("members") or []
        owner = next((m for m in members if m.get("is_owner")), None)
        allowed_members = [m for m in members if (not allowed_ids) or m["id"] in allowed_ids]
        allowed_names = {m["name"] for m in allowed_members}

        plan_items = self.db.list_plan_items(group_id)
        ready_tasks = pick_next_ready_plan_items(plan_items, allowed_member_names=None, include_waiting_quota=True)
        if not ready_tasks:
            # Check if all formal tasks are completed!
            formal_leaf = [
                x for x in plan_items if x.get("bucket") == "plan" and x.get("status") not in ("done", "deferred")
            ]
            if plan_items and not formal_leaf:
                self.stop_auto_continue(group_id, reason="全部正式计划任务均已完成，已自动结束无人值守续跑")
                return {"ok": True, "state": "completed", "summary": "全部任务已完成，无人值守续跑已自动结束"}
            # No formal plan yet -> wake owner if owner has quota
            target_member = owner or (allowed_members[0] if allowed_members else None)
            target_task = None
        else:
            target_task = ready_tasks[0]
            ass_name = str(target_task.get("assignee_name") or "").strip()
            target_member = next((m for m in allowed_members if m["name"] == ass_name), None) or owner or (allowed_members[0] if allowed_members else None)

        if not target_member:
            return {"ok": False, "state": "no_member", "summary": "暂无可唤醒成员"}

        sw_id = str(target_member.get("sw_id") or "")
        if refresh_quota and sw_id and self.registry:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, lambda: self.registry.refresh_quotas(sw_id=sw_id))
        sw = self.db.get_software(sw_id) if sw_id else None
        rd = evaluate_auto_resume_readiness(
            sw.get("quota") if sw else None,
            model_name=str(target_member.get("model") or ""),
            reserve_floor_pct=reserve_pct,
            now_ts=now,
        )

        if not rd.get("can_run"):
            if not rd.get("recoverable") or rd.get("next_wake_at") is None:
                msg_stop = f"已暂停无人值守续跑：{rd.get('reason') or '账号额度不可自动恢复'}"
                self.stop_auto_continue(group_id, reason=msg_stop)
                return {"ok": True, "state": "stopped_unrecoverable", "summary": msg_stop}
            wake_at = float(rd["next_wake_at"])
            clk_str = format_reset_clock_short(rd.get("reset_at") or wake_at, now_ts=now)
            if target_task:
                self.update_plan_item_api(
                    group_id,
                    target_task["id"],
                    {
                        "status": "waiting_quota",
                        "blocker_reason": rd.get("reason") or f"等待额度恢复（{clk_str}）",
                        "reason": "触及保底预留余量，暂挂等待官方额度恢复",
                    },
                    actor_name="系统",
                )
            fup = self.db.upsert_persistent_wakeup(
                {
                    "group_id": group_id,
                    "member_id": target_member["id"],
                    "member_name": target_member["name"],
                    "title": f"额度恢复自动唤醒（@{target_member['name']}）",
                    "interval_sec": max(60, int(wake_at - now)),
                    "max_attempts": 16,
                    "expected_action": "官方额度刷新高于保底线后自动唤醒继续推进任务",
                    "last_probe_summary": f"{rd.get('reason')} · 预计 {clk_str} 自动唤醒",
                    "next_run_at": wake_at,
                    "trigger_kind": "quota_resume",
                    "target_sw_id": sw_id,
                    "target_plan_item_id": target_task["id"] if target_task else "",
                    "meta": {"reserve_floor_pct": reserve_pct, "max_steps_per_wake": max_steps},
                }
            )
            ac_next = dict(ac)
            ac_next["next_wake_at"] = wake_at
            ac_next["status_text"] = f"保底守护中（余 {rd.get('remaining_pct', '--')}% ≤ {reserve_pct}%），预计 {clk_str} 自动唤醒"
            self.db.update_group(group_id, {"auto_continue": ac_next})
            self.recompute_group_status(group_id)
            return {"ok": True, "state": "waiting_quota", "followup": fup, "summary": ac_next["status_text"]}

        # Quota is above reserve floor! Register/refresh persistent safety monitor & wake owner/target!
        if target_task and target_task.get("status") == "waiting_quota":
            self.update_plan_item_api(
                group_id,
                target_task["id"],
                {"status": "todo", "blocker_reason": "", "reason": "账号额度已恢复，重新就绪"},
                actor_name="系统",
            )
        fup = self.db.upsert_persistent_wakeup(
            {
                "group_id": group_id,
                "member_id": (owner or target_member)["id"],
                "member_name": (owner or target_member)["name"],
                "title": "无人值守持续推进巡检",
                "interval_sec": 300,
                "max_attempts": 24,
                "expected_action": "检查前置就绪任务与剩余额度，未达保底线则继续推进",
                "last_probe_summary": f"额度充足（{rd.get('reason')}），持续推进中",
                "next_run_at": now + 300.0,
                "trigger_kind": "scheduled_plan",
                "target_sw_id": sw_id,
                "target_plan_item_id": target_task["id"] if target_task else "",
                "meta": {
                    "reserve_floor_pct": reserve_pct,
                    "max_steps_per_wake": max_steps,
                    "last_fired_at": now,
                },
            }
        )
        ac_next = dict(ac)
        ac_next["next_wake_at"] = now + 300.0
        ac_next["last_wake_at"] = now
        ac_next["status_text"] = f"运行中（保底 {reserve_pct}% · 单次最多 {max_steps} 步）"
        self.db.update_group(group_id, {"auto_continue": ac_next})
        self.recompute_group_status(group_id)

        if trigger_dispatch:
            wake_target = owner or target_member
            if wake_target and wake_target.get("state") not in ("running", "waiting_write", "waiting_approval"):
                wake_prompt = build_quota_resume_wakeup_prompt(
                    fup,
                    ready_tasks=ready_tasks,
                    quota_note=rd.get("reason") or trigger_reason,
                    max_steps_per_wake=max_steps,
                    reserve_floor_pct=reserve_pct,
                )
                t_w = asyncio.create_task(
                    self._run_member_turn_pipeline(
                        group_id=group_id,
                        member_id=wake_target["id"],
                        user_msg_ids=[],
                        direct_texts=[wake_prompt],
                        quote_obj=None,
                        forwarded_msg_nos=[],
                        brief=None,
                        direct_from_user=False,
                        followup_id=fup["id"],
                    )
                )
                self._member_tasks[wake_target["id"]] = t_w
        return {"ok": True, "state": "running", "followup": fup, "summary": f"已开启无人值守续跑（保底预留 {reserve_pct}% · {rd.get('reason')}）"}

    def manage_followup_item(self, group_id: str, fid: str, action: str) -> dict[str, Any]:
        f = self.db.get_followup(fid)
        if not f or f["group_id"] != group_id:
            return {"ok": False, "error": "未找到该跟进回查项"}
        if action == "pause":
            self.db.update_followup(fid, {"status": "paused", "last_probe_summary": "已由你手动暂停"})
        elif action == "resume":
            self.db.update_followup(
                fid,
                {
                    "status": "active",
                    "next_run_at": time.time() + int(f["interval_sec"]),
                    "last_probe_summary": "已恢复跟进，等待下次检查",
                },
            )
        elif action in ("cancel", "delete"):
            self.db.delete_followup(fid)
        updated = self.recompute_group_status(group_id)
        return {"ok": True, "group": self._enrich_group_for_client(updated) if updated else None}

    async def _process_due_followups(self) -> None:
        """Run zero-token probes on due follow-up items and quota-aware persistent auto-resume wakeups."""
        now = time.time()
        for f in self.db.due_followups(now):
            gid = f["group_id"]
            grp = self.db.get_group(gid)
            if not grp or grp.get("archived") or grp.get("all_paused"):
                continue

            tkind = str(f.get("trigger_kind") or "probe_followup")
            if tkind in ("quota_resume", "scheduled_plan"):
                # Safety Guardrail 1: Explicit Opt-In required
                ac = grp.get("auto_continue") if isinstance(grp.get("auto_continue"), dict) else {}
                if not ac.get("enabled"):
                    self.db.update_followup(f["id"], {"status": "paused", "last_probe_summary": "无人值守续跑已关闭"})
                    continue
                # Safety Guardrail 4: Deduplicate sleep/restart bursts & never override pending user approvals/cards
                fmeta = dict(f.get("meta") or {})
                if now - float(fmeta.get("last_fired_at") or 0) < 25.0:
                    continue
                if grp.get("pending_approval") or any(m.get("needs_me") for m in self.db.list_messages(gid)[-5:]):
                    self.db.update_followup(
                        f["id"],
                        {
                            "last_probe_summary": "检测到有待你亲自审批或确认的事项，已暂缓自动唤醒等待你处理",
                            "next_run_at": now + 180.0,
                        },
                    )
                    continue
                if any(m.get("state") in ("running", "waiting_write", "waiting_approval") for m in (grp.get("members") or [])):
                    self.db.update_followup(f["id"], {"next_run_at": now + 120.0})
                    continue
                # Safety Guardrail 3: Cap total wakeup attempts
                used = int(f.get("attempts_used") or 0) + 1
                max_a = int(f.get("max_attempts") or 16)
                if used > max_a:
                    self.stop_auto_continue(gid, reason=f"已达到无人值守最大唤醒次数上限（{max_a} 次），自动停止以保护额度")
                    continue
                self.db.update_followup(f["id"], {"attempts_used": used, "meta": {**fmeta, "last_fired_at": now}})
                # Safety Guardrails 2 & 5: Refresh official quota, enforce reserve floor, wake with unchanged permissions
                await self._schedule_or_run_unattended_step(
                    gid,
                    trigger_reason=f"第 {used}/{max_a} 次额度联动定时唤醒",
                    refresh_quota=True,
                    trigger_dispatch=True,
                )
                continue
            loop = asyncio.get_running_loop()
            probe_res = await loop.run_in_executor(
                None, run_followup_probe, f.get("probe_spec"), grp.get("folder_path", "")
            )
            used = int(f.get("attempts_used") or 0) + 1
            max_a = int(f.get("max_attempts") or 1)
            reached_cap = used >= max_a

            # Zero-token silent defer if probe says no wake needed yet and cap not reached!
            if not probe_res.get("should_wake") and not reached_cap:
                self.db.update_followup(
                    f["id"],
                    {
                        "attempts_used": used,
                        "last_probe_summary": f"第 {used}/{max_a} 次检查正常：{probe_res.get('summary', '')}",
                        "next_run_at": now + int(f["interval_sec"]),
                    },
                )
                self.recompute_group_status(gid)
                continue

            # Otherwise wake the responsible member (or fallback to owner if target software disconnected!)
            target_m = self.db.get_member(f["member_id"])
            owner_m = next((m for m in (grp.get("members") or []) if m.get("is_owner")), None)
            fallback_owner = False
            t_sw = self.db.get_software(target_m["sw_id"]) if target_m else None
            if not target_m or not t_sw or t_sw.get("status") != "connected":
                target_m = owner_m
                fallback_owner = True

            self.db.update_followup(
                f["id"],
                {
                    "attempts_used": used,
                    "status": "completed" if reached_cap else "waking",
                    "last_probe_summary": f"第 {used}/{max_a} 次触发唤醒：{probe_res.get('summary', '')}",
                    "next_run_at": now + int(f["interval_sec"]),
                },
            )
            if not target_m:
                continue

            wake_prompt = build_followup_wakeup_prompt(
                {**f, "attempts_used": used - 1},
                probe_res,
                fallback_to_owner=fallback_owner,
            )
            if target_m.get("state") in ("running", "waiting_write", "waiting_approval"):
                q = list(target_m.get("queue") or [])
                q.insert(
                    0,
                    {
                        "id": f"q-{uuid.uuid4().hex[:6]}",
                        "staged": True,
                        "text": wake_prompt,
                        "queued_at": now,
                    },
                )
                self.db.update_member(target_m["id"], {"queue": q})
                self.recompute_group_status(gid)
            else:
                t_w = asyncio.create_task(
                    self._run_member_turn_pipeline(
                        group_id=gid,
                        member_id=target_m["id"],
                        user_msg_ids=[],
                        direct_texts=[wake_prompt],
                        quote_obj=None,
                        forwarded_msg_nos=[],
                        brief=None,
                        direct_from_user=False,
                        followup_id=f["id"],
                    )
                )
                self._member_tasks[target_m["id"]] = t_w
