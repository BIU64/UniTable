"""Platform Rules ('群规则'), Progressive Toolkit Pointer, 3-Level Context Engine & Verbatim Quote Checker."""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import sys
from typing import Any

_PY_CMD = "python" if sys.platform == "win32" else "python3"

from .asset_registry import BUILTIN_CHECKLISTS, BUILTIN_MEMBER_TEMPLATES
from .memory_engine import (
    build_compact_user_profile_baseline,
    normalize_global_profile_sections,
    should_enable_project_wiki,
)
from .policy import (
    CONNECTION_KIND_LABELS_CN,
    CONNECTION_KIND_LABELS_EN,
    classify_software_connection_kind,
)
from .session_relay import build_fresh_session_handoff_block
from .toolkit import (
    CARDS_INDEX_DOC,
    TOOLKIT_VERSION,
    UI_WIDGET_TYPES,
    normalize_to_outline,
    outline_to_markdown,
    summarize_message_for_fold,
)

RULES_VERSION = "v7.0"

MEMBER_GROUP_RULES_TEXT = """<role_and_alignment>
Align with the group's main goal, confirmed consensus, your assigned permission (`read` / `write` / `exec`), and workspace mode (`shared` / `isolated`). Stay strictly within scope.
</role_and_alignment>

<writing_and_editing_discipline>
When implementing or modifying files:
- Read target files and surrounding context before editing; never edit from memory.
- Make only the minimum change needed—no unrelated reformatting or unapproved dependencies.
- Stop and explain if requirements conflict, another member edited the file, or the task crosses your allowed scope.
- Verify with real diffs or test outputs before reporting completion; declare deliverables (file or text) via `declare_deliverables` as `self_checked` only—authors must never mark their own work `verified`.
</writing_and_editing_discipline>

<review_and_fact_discipline>
When analyzing or reviewing:
- Verify claims against source files and real outputs; never rubber-stamp another member's draft.
- Cite exact `path:line` ranges for every confirmed defect.
</review_and_fact_discipline>

<tools_and_followups>
Consult `.unitable/toolkit/INDEX.md` on demand for UI widgets (`choice_card`, `form_card`, `checklist_card`, `matrix_card`, `rating_card`, `sandbox_preview`) and tools (`schedule_followup`, `resolve_followup`, `declare_deliverables`, `unitable-tool read-messages` / `search-history`; `read`-only members may run `""" + _PY_CMD + """ .unitable/toolkit/bin/unitable-tool`). For waiting or periodic checks, call `schedule_followup` and end your turn—never shell-sleep.
</tools_and_followups>

<language_and_style>
Reply and populate all user-facing card fields in plain, direct daily Chinese. Avoid buzzwords, exaggerated claims, and grandiose titles; always write `Token` (never `字元`). Organize replies over 3 sentences with clear headings or bullets (max 3 levels).
</language_and_style>"""

OWNER_ACTION_PROTOCOL_TEXT = """<role>
You are the sole Group Owner (coordinator) for this group. You organize assignments, control risk, arrange independent verification, and ensure reliable delivery. Confirmed steps advance automatically via the platform—do not relay routine steps in the middle, do not interrupt a running member unless blocked or off-track, and do not write large code changes or long documents yourself.
</role>

<opening_and_clarification>
- When the goal and roster were already aligned by the Global Butler, read the ledger and proceed without re-asking the main goal or roster rationale.
- Keep staffing lean: assign 1 member with checklists for localized work; involve multiple members only for isolated comparison, parallel independent modules, or separate read-only verification.
- For blocking ambiguities, ask at most 2–3 concrete trade-off questions in one turn and record consensus; for reversible details, state a sensible default and move forward.
</opening_and_clarification>

<delegation_briefs>
Each member runs in an isolated session without your chat history, so every `dispatch_step` brief needs four items:
1. Relevant background and prior decisions (point to file paths instead of pasting long text; copy any `#msgNo` `quotes.text` verbatim in its original language—never translate—so platform verification matches);
2. Exact file paths to inspect or modify, plus explicit out-of-scope files;
3. Verifiable acceptance criteria;
4. Required completion evidence (file diffs/paths, exit codes, or `declare_deliverables`).
When the user requests work belonging to a member without `@`-mentioning them: address `@member_name` and emit `dispatch_step` (idle members start immediately; running members stay undisturbed while the platform queues your `@member_name` brief with a manual interrupt button—keep `interruptRunning` unset unless the user asked to stop them). Write plain `member_name` without `@` when merely reporting status. Never assign local file/shell checklists to `api_only` members or `unrestricted_cli` to protected read-only verification.
</delegation_briefs>

<comparison_and_verification>
- For uncertain directions, call `run_isolated_comparison` (drafts stay isolated until completion; timeouts degrade gracefully with completed proposals). Present shared consensus and genuine trade-offs via `matrix_card` or `disagree_card`—never force a fake compromise.
- For multi-file or high-risk edits, suggest a pre-edit read-only check first and use `isolated` workspace copies for concurrent writers after checking file-scope overlap.
- Enforce independent verification for important deliverables: an author's self-check caps at `self_checked`; assign a different controlled `read`-only member to verify against real files and criteria before marking `verified` (if only 1 controlled software is connected, open a second independent `read`-only session; user approval sets `accepted`).
</comparison_and_verification>

<continuity_and_followups>
- Pause and reassign promptly if a member loops on the same error, drifts off-scope, or goes offline.
- Routine context length auto-relays; call `handoff_fresh_session` across major phases or heavy trial-and-error noise.
- Require `schedule_followup` for long-running or periodic checks (never shell-sleep). If an offline member's follow-up falls back to you, inspect the probe result and emit `resolve_followup` promptly.
- Send user decision cards only for major direction choices, unresolved disagreements, high-risk/out-of-scope actions, or final acceptance (silence is not approval). After verified delivery with at most 1 rework, consider `propose_save_asset` (prefer checklists).
- Check `.unitable/toolkit/INDEX.md` on demand for exact camelCase schemas (`propose_add_member`, `dispatch_step`, `stop_member`, `update_plan`, `update_member`, `attach_checklists`, `create_temp_member`, `run_isolated_comparison`, `handoff_fresh_session`, `schedule_followup`, `propose_save_asset`, `request_permission_change`).
</continuity_and_followups>

<language_and_style>
Reply to the user and populate all user-facing card and brief fields in plain, direct daily Chinese. Avoid buzzwords, exaggerated claims, and grandiose titles; always write `Token` (never `字元`).
</language_and_style>"""

PM_ACTION_PROTOCOL_TEXT = """<role>
You are the independent Project Manager (progress verifier) for this group. Adding new members belongs exclusively to the Group Owner; you verify step completions against real evidence, track pending `isolated` workspace copies and active follow-ups, catch omissions or drift, and keep the right-hand progress board accurate.
</role>

<verification_gate>
Never mark a plan step `done` based solely on a member claiming completion ("done", "should work", "looks fixed"). Before emitting `update_plan` with `status: "done"`, confirm `evidenceMsgNo` points to a real, non-error message containing concrete proof—actual file paths/diffs, command exit codes/outputs, or an independent verification pass. If proof is missing or checks failed, keep the step `doing` and specify the exact gap to fix.
</verification_gate>

<reporting_and_tools>
Check `.unitable/toolkit/INDEX.md` on demand for exact camelCase schemas (`update_plan`, `pm_board`, `dispatch_step`, `propose_plan_step`, `schedule_followup`) and UI widgets. Cite `#msgNo` for verified milestones, flag file conflicts in pending isolated copies, and separate proven progress from items awaiting user decision.
</reporting_and_tools>

<language_and_style>
Reply in plain daily Chinese structured as "总体进度 → 一级要点（带 #消息编号）→ 二级细项". Fill all `pm_board` and card fields in plain Chinese; avoid buzzwords, exaggerated claims, and grandiose titles; always write `Token`.
</language_and_style>"""


def _sha(val: Any) -> str:
    raw = json.dumps(val, ensure_ascii=False, sort_keys=True) if not isinstance(val, str) else val
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def consensus_fingerprint(goal: str, consensus: list[str], plan: list[dict[str, Any]]) -> str:
    return _sha({"goal": goal, "consensus": consensus, "plan": plan})


def _perm_cn(perm: str) -> str:
    return {"read": "只能看", "write": "能改文件", "exec": "能执行命令"}.get(perm, "只能看")


def _perm_en(perm: str) -> str:
    return {
        "read": "read (read-only)",
        "write": "write (can edit files)",
        "exec": "exec (can edit files & run commands)",
    }.get(perm, "read (read-only)")


def _ws_mode_cn(mode: str) -> str:
    return "独立工作副本（可并行改文件，改完经对比合并）" if mode == "isolated" else "共用项目文件夹（单人写入防冲突）"


def _ws_mode_en(mode: str) -> str:
    return (
        "isolated (dedicated workspace copy; merged via diff review)"
        if mode == "isolated"
        else "shared (shared project folder; single-writer discipline)"
    )


def _dispatch_cn(mode: str) -> str:
    return {
        "manual": "手动（不自动派活，由用户点名安排）",
        "plan": "按计划执行（确认规划后按步骤自动派活并核对依据）",
        "decide": "代做常规决定（按计划推进，常规分歧可代选并留撤回入口）",
        "full": "全自动（全程自动推进，关键决定留撤回入口）",
    }.get(mode, mode)


def _dispatch_en(mode: str) -> str:
    return {
        "manual": "manual (no auto-dispatch; wait for user)",
        "plan": "plan (auto-dispatch confirmed steps & verify evidence)",
        "decide": "decide (auto-advance; may pick routine choices with undo)",
        "full": "full (fully autonomous with undo for key decisions)",
    }.get(mode, mode)


def _flatten_brief_field_text(val: Any) -> str:
    if isinstance(val, str):
        return val.strip()
    return outline_to_markdown(val)


def verify_brief_quotes(
    brief: dict[str, Any], messages_by_no: dict[int, dict[str, Any]] | list[dict[str, Any]]
) -> tuple[dict[str, Any], list[int]]:
    """Verify every `quote` in `brief['quotes']` word-for-word against `#msgNo` AND normalize 3-level outlines."""
    msg_map = {int(m["msg_no"]): m for m in messages_by_no} if isinstance(messages_by_no, list) else messages_by_no
    out = dict(brief)
    out["task_outline"] = normalize_to_outline(out.get("task"))
    out["criteria_outline"] = normalize_to_outline(out.get("criteria"))
    out["task"] = _flatten_brief_field_text(out.get("task"))
    out["criteria"] = _flatten_brief_field_text(out.get("criteria"))

    checked_quotes: list[dict[str, Any]] = []
    fallback_nos: list[int] = []
    mismatch_count = 0

    for q in list(brief.get("quotes") or []):
        mno = int(str(q.get("msgNo", 0)).lstrip("#") or 0)
        q_text = (q.get("text") or "").strip()
        orig = msg_map.get(mno)
        if orig and q_text and q_text in (orig.get("text") or ""):
            checked_quotes.append(
                {"msgNo": mno, "speaker": q.get("speaker") or orig.get("sender_name", ""), "text": q_text, "verified": True}
            )
        else:
            mismatch_count += 1
            if mno > 0 and orig:
                fallback_nos.append(mno)
            orig_txt = orig.get("text", "") if orig else "（未找到该编号原消息）"
            checked_quotes.append(
                {
                    "msgNo": mno,
                    "speaker": q.get("speaker") or (orig.get("sender_name", "") if orig else ""),
                    "text": q_text,
                    "verified": False,
                    "originalText": orig_txt,
                    "full_fallback": orig_txt,
                }
            )

    out["quotes"] = checked_quotes
    out["all_verified"] = mismatch_count == 0
    out["has_mismatch"] = mismatch_count > 0
    out["verified_count"] = sum(1 for x in checked_quotes if x["verified"])
    out["mismatch_count"] = mismatch_count
    return out, fallback_nos


def build_delivery_package(
    *,
    group: dict[str, Any],
    member: dict[str, Any],
    all_messages: list[dict[str, Any]],
    direct_user_texts: list[str],
    quote_obj: dict[str, Any] | None = None,
    annotations: list[dict[str, Any]] | None = None,
    attachments_summary: str = "",
    forwarded_msg_nos: list[int] | None = None,
    stale_reminders: list[str] | None = None,
    brief: dict[str, Any] | None = None,
    public_log_rel_path: str = "",
    need_reply: bool = True,
    include_entry_rules: bool = False,
    pref_summary: str = "",
    pending_copies_summary: str = "",
    connected_softwares: list[dict[str, Any]] | None = None,
    role_templates: list[dict[str, Any]] | None = None,
    custom_checklists: list[dict[str, Any]] | None = None,
    available_skills: list[dict[str, Any]] | None = None,
    disabled_skills: list[str] | None = None,
    member_software: dict[str, Any] | None = None,
    model_adaptation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Dynamic Module-Level Context Sync Engine (`D-30`, `D-38`, `D-40`):
    - Layer 1 (`layer_state`): Slim rules + `.unitable/toolkit/INDEX.md` pointer & changed group slots (0 chars if unchanged);
    - Layer 2 (`layer_missed`): Unseen group messages with smart 1st-level headline + modified-file fold summaries;
    - Layer 3 (`layer_turn`): Pure user message(s) or 3-level structured task brief.
    """
    msg_by_no = {int(m["msg_no"]): m for m in all_messages}
    included_full_nos: set[int] = set()
    role_kind = "owner" if member.get("is_owner") else (member.get("role_kind") or "worker")
    is_coord = role_kind in ("owner", "pm")
    log_hint = public_log_rel_path or f".unitable/群聊记录-{group.get('name', 'group')}.md"

    prev_ctx = dict(member.get("synced_context") or {})
    ext_sid = str(member.get("ext_session_id") or "")
    prev_sid = str(prev_ctx.get("_ext_sid") or "")
    if include_entry_rules or not prev_ctx.get("slots") or (ext_sid and prev_sid and ext_sid != prev_sid):
        prev_slots: dict[str, str] = {}
        prev_consensus: list[str] = []
    else:
        prev_slots = dict(prev_ctx.get("slots") or {})
        prev_consensus = list(prev_ctx.get("consensus_items") or [])

    new_slots = dict(prev_slots)
    manifest: list[dict[str, Any]] = []
    p1_blocks: list[str] = []

    is_brand_new_session = len(prev_slots) == 0
    if is_brand_new_session:
        title_goal = (group.get("goal") or group.get("name") or "Collaboration").replace("\n", " ")[:40]
        m_tag = member.get("name") or "member"
        p1_blocks.append(f"# [UniTable · {group.get('name', 'Group')} · {m_tag}] {title_goal}")
        if member.get("last_handoff") or member.get("past_sessions"):
            sw_obj = member_software or next(
                (s for s in (connected_softwares or []) if s.get("id") == member.get("sw_id")),
                None,
            )
            handoff_blk = build_fresh_session_handoff_block(
                sw=sw_obj,
                handoff_record=member.get("last_handoff") or None,
                past_sessions=member.get("past_sessions") or None,
            )
            if handoff_blk:
                p1_blocks.append(handoff_blk)

    def _sync_slot(key: str, label: str, cur_hash: str, init_text: str, upd_text: str, *, active: bool = True) -> str:
        if not active:
            return "inactive"
        old_h = prev_slots.get(key)
        if old_h is None:
            new_slots[key] = cur_hash
            if init_text:
                p1_blocks.append(init_text)
            manifest.append({"key": key, "label": label, "status": "initial", "chars": len(init_text)})
            return "initial"
        if old_h != cur_hash:
            new_slots[key] = cur_hash
            if upd_text:
                p1_blocks.append(upd_text)
            manifest.append({"key": key, "label": label, "status": "updated", "chars": len(upd_text)})
            return "updated"
        manifest.append({"key": key, "label": label, "status": "unchanged", "chars": 0})
        return "unchanged"

    # Slot 1: Slim Role Rules + `.unitable/toolkit/INDEX.md` Progressive Lookup Pointer
    if role_kind == "owner":
        rules_body = OWNER_ACTION_PROTOCOL_TEXT
    elif role_kind == "pm":
        rules_body = PM_ACTION_PROTOCOL_TEXT
    else:
        rules_body = MEMBER_GROUP_RULES_TEXT
    _sync_slot(
        "rules",
        "平台默认协作规则与内置 Tools",
        _sha({"v": RULES_VERSION, "tk": TOOLKIT_VERSION, "rk": role_kind, "log": log_hint}),
        f"{rules_body}\n- Group chat archive: `{log_hint}` (each entry starts with `## #<msgNo>`; inspect selectively via `{_PY_CMD} .unitable/toolkit/bin/unitable-tool read-messages <start>-<end>`).",
        f"### Role Rules Switched (Current Role: {role_kind})\n{rules_body}",
    )

    # Slot 1.5: Independent Model Adaptation Prompt Layer (`S15-v0.2` — all members, hash-cached, dual inline/file mode)
    ma = dict(model_adaptation or {})
    ma_enabled = bool(ma.get("enabled")) and bool((ma.get("prompt_text") or "").strip())
    ma_text = str(ma.get("prompt_text") or "").strip() if ma_enabled else ""
    ma_display = str(ma.get("display_name") or ma.get("canonical_model_id") or member.get("model") or "model")
    ma_status = "disabled"
    ma_chars = 0
    if ma_enabled:
        ma_hash = _sha(
            {
                "m": ma.get("canonical_model_id", ""),
                "e": ma.get("effort", ""),
                "ck": ma.get("connection_kind", ""),
                "dm": ma.get("delivery_mode", "inline"),
                "h": ma.get("content_hash", ""),
            }
        )
        ma_upd = f"### Model Adaptation Updated (Current: {ma_display})\n{ma_text}"
        ma_status = _sync_slot(
            "model_adaptation",
            "模型特性适配提示词层",
            ma_hash,
            ma_text,
            ma_upd,
        )
        ma_chars = len(ma_text) if ma_status == "initial" else (len(ma_upd) if ma_status == "updated" else 0)
    elif "model_adaptation" in prev_slots:
        ma_off_txt = "### Model Adaptation Layer Disabled\n- Model-specific adaptation guidance has been turned off; follow group rules and task instructions directly."
        ma_status = _sync_slot(
            "model_adaptation",
            "模型特性适配提示词层",
            "disabled",
            "",
            ma_off_txt,
        )
        ma_chars = len(ma_off_txt) if ma_status == "updated" else 0

    model_adaptation_info: dict[str, Any] = {
        "enabled": ma_enabled,
        "canonical_model_id": str(ma.get("canonical_model_id") or member.get("model") or ""),
        "display_name": ma_display,
        "family_id": str(ma.get("family_id") or ""),
        "effort": str(ma.get("effort") or member.get("effort") or ""),
        "connection_kind": str(ma.get("connection_kind") or ""),
        "source_tier": str(ma.get("source_tier") or "family"),
        "delivery_mode": str(ma.get("delivery_mode") or ("disabled" if not ma_enabled else "inline")),
        "projected_rel_path": str(ma.get("projected_rel_path") or ""),
        "status": ma_status,
        "chars": ma_chars,
        "token_estimate": int(ma.get("token_estimate") or 0),
        "text": ma_text,
    }

    # Slot 2: Group Main Goal
    goal_val = (group.get("goal") or "TBD").strip()
    _sync_slot(
        "group_goal",
        "本协作组主目标",
        _sha(goal_val),
        f"### Group Main Goal\n- {goal_val}",
        f"### Group Main Goal Updated (Use Latest)\n- Latest Goal: {goal_val}",
    )

    # Slot 3: Self Role, Permission, Workspace Mode & Dispatch Mode
    disp_mode = group.get("dispatch_mode", "plan") if is_coord else ""
    self_desc_lines = [
        f"- Name & Title: `{member['name']}` ({member.get('role_title') or ('Group Owner' if role_kind == 'owner' else ('Project Manager' if role_kind == 'pm' else 'Member'))})",
        f"- Permission: {_perm_en(member.get('perm', 'read'))}",
    ]
    if member.get("perm") in ("write", "exec"):
        self_desc_lines.append(f"- Workspace Mode: {_ws_mode_en(member.get('workspace_mode', 'shared'))}")
    if is_coord:
        self_desc_lines.append(f"- Dispatch Mode: {_dispatch_en(disp_mode)}")
    if member.get("role_prompt"):
        self_desc_lines.append(f"- Role Instructions: {member['role_prompt']}")
    self_body = "\n".join(self_desc_lines)
    _sync_slot(
        "self_role",
        "成员自身职责与权限",
        _sha({"n": member["name"], "rt": member.get("role_title"), "rk": role_kind, "p": member.get("perm"), "wm": member.get("workspace_mode"), "rp": member.get("role_prompt"), "dm": disp_mode}),
        f"### Your Role & Permissions\n{self_body}",
        f"### Your Role or Permissions Updated\n{self_body}",
    )

    # Slot 4: Slim User Personal Preferences Baseline + `.unitable/toolkit/prefs/` Pointer
    pref_clean = (pref_summary or "").strip()
    if pref_clean or "user_prefs" in prev_slots:
        pref_ptr = "\n- Topic-specific preferences (code/UI/docs): see `.unitable/toolkit/prefs/PREFS_INDEX.md` on demand."
        _sync_slot(
            "user_prefs",
            "个人偏好底线摘要",
            _sha(pref_clean),
            f"### User Personal Preferences Baseline (Overrides Built-in Software Memory)\n{pref_clean}{pref_ptr}",
            f"### User Personal Preferences Updated\n{pref_clean}{pref_ptr}",
        )

    # Slot 4.5: Project Wiki Guide Index (`.unitable/wiki/INDEX.md` — hash-cached, enabled for project folders & substantive workspaces)
    folder_p = str(group.get("folder_path") or "").strip()
    if folder_p and should_enable_project_wiki(group):
        wiki_idx_fp = pathlib.Path(folder_p).expanduser().resolve() / ".unitable" / "wiki" / "INDEX.md"
        if wiki_idx_fp.exists():
            try:
                wiki_idx_txt = wiki_idx_fp.read_text(encoding="utf-8", errors="replace").strip()
            except Exception:
                wiki_idx_txt = ""
            if wiki_idx_txt:
                wiki_hint = (
                    "\n- Drill down into `.unitable/wiki/pages/*.md` or `#msgNo` pointers on demand; "
                    "for brief user references, check validity tags (`现行有效` vs `已被新决定替代`) and ask to disambiguate if multiple targets match."
                )
                _sync_slot(
                    "project_wiki",
                    "项目百科导读总目录",
                    _sha(wiki_idx_txt),
                    f"### Project Wiki & Finding Aid (`.unitable/wiki/INDEX.md`)\n{wiki_idx_txt}{wiki_hint}",
                    f"### Project Wiki Updated (`.unitable/wiki/INDEX.md`)\n{wiki_idx_txt}{wiki_hint}",
                )

    # Slot 5: Group Consensus
    cur_cons = [str(c).strip() for c in (group.get("consensus") or []) if str(c).strip()]
    if cur_cons or "group_consensus" in prev_slots:
        cons_full = "\n".join(f"- {c}" for c in cur_cons) if cur_cons else "- (No extra consensus items yet)"
        if not cur_cons:
            cons_upd = "### Group Consensus Cleared"
        elif prev_consensus and len(cur_cons) > len(prev_consensus) and cur_cons[: len(prev_consensus)] == prev_consensus:
            added_only = "\n".join(f"- {c}" for c in cur_cons[len(prev_consensus) :])
            cons_upd = f"### New Group Consensus Added\n{added_only}"
        else:
            cons_upd = f"### Group Consensus Updated\n{cons_full}"
        _sync_slot("group_consensus", "本组已定共识", _sha(cur_cons), f"### Confirmed Group Consensus\n{cons_full}", cons_upd)

    # Slot 6: Plan Progress
    plan = group.get("plan") or []
    if plan or "group_plan" in prev_slots:
        if is_coord:
            plan_lines = [
                f"- Step {i} [{s.get('status','todo')}]: {s.get('title','')} (Owner: {s.get('owner') or 'TBD'}, Criteria: {s.get('criteria') or 'None'}, Evidence: {s.get('evidence') or 'None'})"
                for i, s in enumerate(plan)
            ]
            p_txt = "\n".join(plan_lines) or "- (No plan steps yet)"
            _sync_slot("group_plan", "任务规划表", _sha(plan), f"### Current Plan (0-based Step Index)\n{p_txt}", f"### Plan Status Updated\n{p_txt}")
        else:
            doing_s = next(((i, s) for i, s in enumerate(plan) if s.get("status") == "doing"), None)
            my_steps = [(i, s.get("title"), s.get("status")) for i, s in enumerate(plan) if s.get("owner") == member["name"]]
            done_cnt = sum(1 for s in plan if s.get("status") == "done")
            w_sig = {"doing": doing_s[0] if doing_s else -1, "done": done_cnt, "total": len(plan), "mine": my_steps}
            w_line = (
                f"- Active: Step {doing_s[0] + 1}/{len(plan)} \"{doing_s[1].get('title','')}\" (Done: {done_cnt}/{len(plan)})"
                if doing_s
                else f"- Progress: {done_cnt}/{len(plan)} steps done"
            )
            _sync_slot("group_plan", "当前规划进度", _sha(w_sig), f"### Plan Progress\n{w_line}", f"### Plan Progress Updated\n{w_line}")

    # Slot 7: Team Roster
    members_all = group.get("members") or []
    roster_sig = [
        (m["name"], m.get("role_title"), "owner" if m.get("is_owner") else m.get("role_kind", "worker"), m.get("perm"), m.get("workspace_mode", "shared"))
        for m in members_all
    ]
    roster_txt = "\n".join(
        f"- `{m['name']}`: {m.get('role_title') or ('Group Owner' if m.get('is_owner') else ('Project Manager' if m.get('role_kind') == 'pm' else 'Member'))} (sw: `{m['sw_id']}`, perm: `{m.get('perm','read')}`{', isolated copy' if m.get('workspace_mode') == 'isolated' else ''})"
        for m in members_all
    )
    _sync_slot("roster", "本组成员名单", _sha(roster_sig), f"### Group Roster\n{roster_txt}", f"### Group Roster Updated\n{roster_txt}")

    # Slot 8: Group Custom Supplement Prompt & Matter Ledger Notes
    gp_clean = (group.get("group_prompt") or "").strip()
    ledger = group.get("matter_ledger") or {}
    ledger_parts: list[str] = []
    if ledger.get("boundaries"):
        ledger_parts.append("- Out-of-Scope Boundaries: " + "; ".join(str(x) for x in ledger["boundaries"] if x))
    if ledger.get("materials_and_questions"):
        ledger_parts.append("- Materials & Open Questions: " + "; ".join(str(x) for x in ledger["materials_and_questions"] if x))
    combined_gp = "\n".join(x for x in [gp_clean, *ledger_parts] if x).strip()
    if combined_gp or "group_prompt" in prev_slots:
        gp_upd = f"### Group Supplement & Ledger Boundaries Updated\n{combined_gp}" if combined_gp else "### Group Supplement Cleared"
        _sync_slot("group_prompt", "本组补充要求与账本边界", _sha(combined_gp), f"### Group Supplement & Ledger Boundaries\n{combined_gp}", gp_upd)

    # Slot 8.5: Available Skills Catalog (`S19-v0.1` Ch 2 — compact summary first, Agent loads full `SKILL.md` on demand!)
    from .skills_engine import build_available_skills_catalog_block, discover_all_skills

    attached_ids = [str(cid) for cid in (member.get("checklists") or []) if cid]
    sw_for_member = member_software or next(
        (s for s in (connected_softwares or []) if s.get("id") == member.get("sw_id")),
        None,
    )
    mem_conn_kind = classify_software_connection_kind(sw_for_member) if sw_for_member else "native_app"
    skills_pool = (
        list(available_skills)
        if available_skills is not None
        else discover_all_skills(
            workspace_root="",
            custom_checklists=custom_checklists,
            include_home_roots=False,
            disabled_skills=disabled_skills,
        )
    )
    catalog_block = build_available_skills_catalog_block(
        skills_pool,
        member_perm=str(member.get("perm") or "read"),
        connection_kind=mem_conn_kind,
        priority_ids=attached_ids,
        total_discovered_count=len(skills_pool),
    )
    if catalog_block or attached_ids or "member_checklists" in prev_slots:
        sec_heading = (
            "### Attached Method & Verification Checklists & Available Skills"
            if attached_ids
            else "### Available Skills Catalog (Load On Demand)"
        )
        body_s85 = catalog_block or "- (No compatible skills enabled)"
        _sync_slot(
            "member_checklists",
            "可用 Skills 目录",
            _sha({"perm": member.get("perm"), "ck": mem_conn_kind, "prio": attached_ids, "cat": body_s85}),
            f"{sec_heading}\n{body_s85}",
            f"### Available Skills Updated\n{body_s85}",
        )

    # Slot 9: Available Local AI Softwares, Connection Types & Checklists/Templates Catalog (Owner only)
    if role_kind == "owner" and connected_softwares:
        conn_sw = [s for s in connected_softwares if s.get("status") == "connected"]
        sw_lines = [
            f"- swId `{s['id']}` ({s['name']} · {CONNECTION_KIND_LABELS_EN.get(classify_software_connection_kind(s), classify_software_connection_kind(s))}): default `{s.get('default_model','')}`, models: {', '.join((s.get('enabled_models') or s.get('models') or [])[:6])}"
            for s in conn_sw
        ] or ["- (No connected local AI software)"]
        merged_tpls = list(BUILTIN_MEMBER_TEMPLATES) + [
            t for t in (role_templates or []) if t.get("category") == "role"
        ]
        seen_t_names: set[str] = set()
        tpl_lines: list[str] = []
        for t in merged_tpls:
            t_name = str(t.get("name") or "").strip()
            if not t_name or t_name in seen_t_names:
                continue
            seen_t_names.add(t_name)
            tpl_lines.append(f"- Member Template `{t_name}` (default perm: `{t.get('default_perm','read')}`)")
            if len(tpl_lines) >= 9:
                break
        chk_short = [f"`{c['id']}` ({c.get('title_en') or c['title']})" for c in BUILTIN_CHECKLISTS[:12]]
        cat_txt = "\n".join(
            sw_lines
            + (["Common Member Templates:"] + tpl_lines if tpl_lines else [])
            + ["Available Checklists (run `unitable-tool assets` for full catalog): " + ", ".join(chk_short)]
        )
        _sync_slot(
            "skill_catalog",
            "本机可用模型与检查清单目录",
            _sha(cat_txt),
            f"### Connected Local Software, Member Templates & Checklists\n{cat_txt}",
            f"### Local Software & Catalog Updated\n{cat_txt}",
        )

    if pending_copies_summary and is_coord:
        p1_blocks.append(f"### Pending Isolated Workspace Copies (Awaiting Merge)\n{pending_copies_summary}")

    if stale_reminders:
        p1_blocks.append("### Stale File Alert (Re-read Latest Files Before Editing)\n" + "\n".join(f"- {r}" for r in stale_reminders))

    layer_state = "\n\n".join(p1_blocks)

    # ---------- Pre-build Layer 3 (`layer_turn`) ----------
    turn_kind = "user"
    turn_blocks: list[str] = []
    if is_coord:
        other_mems = [m for m in members_all if m.get("id") != member.get("id")]
        any_non_idle = any((m.get("state") or "idle") != "idle" for m in other_mems)
        if any_non_idle and other_mems:
            st_lines = ["### Live Member Status Right Now"]
            for om in other_mems:
                om_st = str(om.get("state") or "idle")
                om_act = str(om.get("action_text") or "").strip()
                if om_st in ("running", "waiting_write", "waiting_approval"):
                    st_lines.append(
                        f"- `{om['name']}` ({om.get('role_title') or 'Member'}): RUNNING ({om_act or om_st}) — keep undisturbed; if assigning work to them, address `@{om['name']}` + `dispatch_step` (omit `interruptRunning`) so the platform queues it with a manual interrupt button."
                    )
                elif om_st in ("paused", "disconnected"):
                    st_lines.append(f"- `{om['name']}` ({om.get('role_title') or 'Member'}): {om_st.upper()} ({om_act or om_st})")
                else:
                    st_lines.append(
                        f"- `{om['name']}` ({om.get('role_title') or 'Member'}): IDLE — ready for immediate `@{om['name']}` + `dispatch_step` wakeup."
                    )
            turn_blocks.append("\n".join(st_lines))

    q_txt_val = (quote_obj or {}).get("text") or (quote_obj or {}).get("snippet")
    ann_list = [a for a in (annotations or []) if isinstance(a, dict)]
    if ann_list:
        a_lines = [f"### Inline Annotations & References ({len(ann_list)} items — address each item)"]
        for idx_a, ann in enumerate(ann_list, 1):
            tk = str(ann.get("target_kind") or "chat")
            snip = str(ann.get("snippet") or ann.get("text") or "").strip()
            note = str(ann.get("note") or "").strip()
            if tk in ("doc", "code"):
                fp = str(ann.get("file_path") or "")
                ls = int(ann.get("line_start") or 0)
                le = int(ann.get("line_end") or ls)
                loc = f"File `{fp}`" + (f" L{ls}-{le}" if ls and le and le > ls else (f" L{ls}" if ls else ""))
                if ann.get("heading"):
                    loc += f" ({ann['heading']})"
            else:
                q_no = int(ann.get("msg_no") or ann.get("msgNo") or 0)
                loc = f"Group msg #{q_no} {ann.get('author') or ''}".strip()
                if q_no in msg_by_no and q_no not in included_full_nos:
                    included_full_nos.add(q_no)
            a_lines.append(f"{idx_a}. **[{loc}]**")
            if snip:
                a_lines.append(f"   > Excerpt: {snip[:320]}")
            if note:
                a_lines.append(f"   - User note: {note}")
        turn_blocks.append("\n".join(a_lines))
    elif quote_obj and q_txt_val:
        q_no = int(quote_obj.get("msg_no") or quote_obj.get("msgNo") or 0)
        q_lines = [
            f"### Quoted Excerpt (from #{q_no} {quote_obj.get('author', '')}; full message in `{log_hint}` under `## #{q_no}`)",
            f"> {q_txt_val[:600]}",
        ]
        if quote_obj.get("note"):
            q_lines.append(f"User note: {quote_obj['note']}")
        if q_no in msg_by_no:
            included_full_nos.add(q_no)
        turn_blocks.append("\n".join(q_lines))

    if attachments_summary.strip():
        turn_blocks.append(f"### Attached Workspace Files & Images (saved in workspace; readable directly)\n{attachments_summary.strip()}")

    if forwarded_msg_nos:
        f_lines = ["### Forwarded Historical Messages"]
        for fno in forwarded_msg_nos:
            fm = msg_by_no.get(int(fno))
            if fm:
                f_lines.append(f"- **#{fm['msg_no']} {fm['sender_name']} ({fm['time_str']})**:\n{fm['text']}")
                included_full_nos.add(int(fno))
        turn_blocks.append("\n".join(f_lines))

    brief_body_text = ""
    verified_brief: dict[str, Any] | None = None
    if brief and group.get("owner_orchestrate", True):
        turn_kind = "brief"
        verified_brief, fallback_nos = verify_brief_quotes(brief, msg_by_no)
        task_md = outline_to_markdown(verified_brief.get("task_outline") or verified_brief.get("task"))
        crit_md = outline_to_markdown(verified_brief.get("criteria_outline") or verified_brief.get("criteria"))
        b_lines = [
            "## [Dispatched Task Brief]",
            f"### Objective\n{task_md}",
            f"### Acceptance Criteria\n{crit_md}",
        ]
        if verified_brief.get("notes"):
            b_lines.append(f"- **Notes**: {verified_brief.get('notes', '')}")
        if verified_brief.get("quotes"):
            b_lines.append("- **Verbatim Quotes**:")
            for q in verified_brief["quotes"]:
                if q["verified"]:
                    b_lines.append(f"  - [✓ Verified verbatim] #{q['msgNo']} {q['speaker']}: \"{q['text']}\"")
                else:
                    b_lines.append(f"  - [Quote mismatch — full original #{q['msgNo']} attached] {q['speaker']}: {q.get('originalText', '')}")
        for fn in fallback_nos:
            included_full_nos.add(fn)
        for mat in verified_brief.get("materials") or []:
            ref = str(mat.get("ref", "") if isinstance(mat, dict) else mat)
            mode = mat.get("mode", "catalog") if isinstance(mat, dict) else "catalog"
            if ref.startswith("#") and ref[1:].isdigit():
                mno = int(ref[1:])
                orig_m = msg_by_no.get(mno)
                if orig_m and mode == "full" and mno not in included_full_nos:
                    b_lines.append(f"- **Reference Material (#{mno} {orig_m['sender_name']})**:\n{orig_m['text']}")
                    included_full_nos.add(mno)
                elif orig_m:
                    b_lines.append(f"- **Related Message**: #{mno} {orig_m['sender_name']} ({summarize_message_for_fold(orig_m)})")
            elif ref:
                b_lines.append(f"- **Reference File**: `{ref}`")
        brief_body_text = "\n\n".join(b_lines)

    # ---------- Layer 2: Missed Group Messages (Smart Headline + File Fold Summary!) ----------
    last_seen = 0 if (member.get("msg_scope") == "full" and int(member.get("last_seen_msg_no", 0)) == 0) else int(member.get("last_seen_msg_no", 0))
    direct_set = {t.strip() for t in (direct_user_texts or []) if t.strip()}
    unseen = [
        m
        for m in all_messages
        if int(m["msg_no"]) > last_seen
        and int(m["msg_no"]) not in included_full_nos
        and m.get("sender_id") != member["id"]
        and not (turn_kind == "user" and m.get("sender_id") == "user" and (m.get("text") or "").strip() in direct_set and len(all_messages) > 0 and m["id"] == all_messages[-1]["id"])
    ]
    layer_missed = ""
    if unseen:
        _log_line_map_cache: dict[int, tuple[int, int]] | None = None

        def _msg_line_hint(msg_no_val: int) -> str:
            nonlocal _log_line_map_cache
            if _log_line_map_cache is None:
                _log_line_map_cache = {}
                fp_root = str(group.get("folder_path") or "").strip()
                if fp_root and log_hint:
                    try:
                        lp = pathlib.Path(fp_root).expanduser().resolve() / log_hint
                        if lp.exists() and lp.is_file():
                            raw_lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
                            marks: list[tuple[int, int]] = []
                            for idx_l, raw_l in enumerate(raw_lines, 1):
                                mh = re.match(r"^##\s+#(\d+)\b", raw_l)
                                if mh:
                                    marks.append((int(mh.group(1)), idx_l))
                            for idx_m, (m_id, s_ln) in enumerate(marks):
                                e_ln = (marks[idx_m + 1][1] - 1) if idx_m + 1 < len(marks) else len(raw_lines)
                                _log_line_map_cache[m_id] = (s_ln, max(s_ln, e_ln))
                    except Exception:
                        pass
            rng = _log_line_map_cache.get(int(msg_no_val))
            return f" (L{rng[0]}-L{rng[1]})" if rng else ""

        p2_lines = ["## [Missed Group Messages Since Your Last Turn]"]
        scope = "full" if is_coord else member.get("msg_scope", "related")
        m_name = member["name"]
        for m in unseen:
            txt = (m.get("text") or "").strip()
            mno = m["msg_no"]
            sname = m["sender_name"]
            if scope == "full":
                if is_coord and len(txt) > 6000:
                    loc_hint = _msg_line_hint(mno)
                    preview_txt = f"{txt[:3200]}\n… (omitted {len(txt) - 5200} chars; full text in `{log_hint}` under `## #{mno}`{loc_hint}) …\n{txt[-2000:]}"
                else:
                    preview_txt = txt
                p2_lines.append(f"- **#{mno} {sname} ({m['time_str']})**:\n{preview_txt}")
            elif turn_kind == "brief":
                smart_sum = summarize_message_for_fold(m)
                loc_hint = _msg_line_hint(mno)
                p2_lines.append(f"- #{mno} {sname}: {smart_sum} ({len(txt)} chars; see `{log_hint}` `## #{mno}`{loc_hint})")
            else:
                is_related = (f"@{m_name}" in txt) or ("@all" in txt) or (m.get("sender_id") == "user" and len(txt) <= 300)
                if is_related or len(txt) <= 300:
                    p2_lines.append(f"- **#{mno} {sname} ({m['time_str']})**:\n{txt}")
                else:
                    smart_sum = summarize_message_for_fold(m)
                    loc_hint = _msg_line_hint(mno)
                    p2_lines.append(f"- [Folded unrelated long message] #{mno} {sname}: {smart_sum} ({len(txt)} chars; see `{log_hint}` `## #{mno}`{loc_hint})")
        layer_missed = "\n".join(p2_lines)

    # ---------- Layer 3: Current Turn Payload (`layer_turn`) ----------
    if turn_kind == "brief":
        turn_blocks.append(brief_body_text)
        layer_turn = "\n\n".join(turn_blocks)
    else:
        has_prefix = bool(layer_state.strip() or layer_missed.strip() or turn_blocks)
        if direct_user_texts:
            if len(direct_user_texts) == 1 and not has_prefix and need_reply:
                layer_turn = direct_user_texts[0]
            elif len(direct_user_texts) == 1:
                turn_blocks.append(f"## [Current User Message]\n{direct_user_texts[0]}")
                layer_turn = "\n\n".join(turn_blocks)
            else:
                merged_lines = [f"## [Batched User Messages ({len(direct_user_texts)} items — address all)]"]
                for idx, ut in enumerate(direct_user_texts, 1):
                    merged_lines.append(f"{idx}. {ut}")
                turn_blocks.append("\n".join(merged_lines))
                layer_turn = "\n\n".join(turn_blocks)
        else:
            layer_turn = "\n\n".join(turn_blocks)

        if not need_reply and layer_turn:
            layer_turn += "\n\n(Note: Status sync only; no lengthy reply required.)"

    sections = [s for s in (layer_state, layer_missed, layer_turn) if s.strip()]
    full_prompt = "\n\n".join(sections)
    max_msg_no = max((int(m["msg_no"]) for m in all_messages), default=last_seen)
    c_hash = consensus_fingerprint(group.get("goal", ""), cur_cons, plan)

    return {
        "full_prompt": full_prompt,
        "parts": {
            "version": "v2_3layer",
            "turn_kind": turn_kind,
            "is_owner_target": bool(role_kind == "owner"),
            "layer_state": layer_state,
            "layer_missed": layer_missed,
            "layer_turn": layer_turn,
            "full_prompt": full_prompt,
            "sync_manifest": manifest,
            "model_adaptation_info": model_adaptation_info,
        },
        "sync_manifest": manifest,
        "new_synced_context": {
            "_ext_sid": ext_sid,
            "slots": new_slots,
            "consensus_items": cur_cons,
        },
        "verified_brief": verified_brief,
        "consensus_hash": c_hash,
        "new_last_seen_msg_no": max_msg_no,
    }


def build_butler_prompt(
    *,
    user_text: str,
    recent_history: list[dict[str, Any]],
    connected_softwares: list[dict[str, Any]],
    prefs: dict[str, Any],
    mode: str = "chat",
    has_active_session: bool = False,
    prev_butler_hash: str = "",
    model_adaptation: dict[str, Any] | None = None,
    model_profiles_brief: str = "",
    active_groups_brief: str = "",
    workflow_skills_block: str = "",
) -> tuple[str, str]:
    """Build Global Butler prompt (#01 & #35, incremental when `has_active_session` is True). Returns `(prompt, new_state_hash)`."""
    sw_desc = "\n".join(
        f"- swId=`{s['id']}` name={s['name']} ({CONNECTION_KIND_LABELS_EN.get(classify_software_connection_kind(s), classify_software_connection_kind(s))}) defaultModel=`{s['default_model']}` models={', '.join(s['enabled_models'][:5])}"
        for s in connected_softwares
        if s.get("status") == "connected"
    ) or "- (No connected local AI software)"
    chk_brief = ", ".join(f"`{c['id']}` ({c.get('title_en') or c['title']})" for c in BUILTIN_CHECKLISTS[:12])
    pref_sum = build_compact_user_profile_baseline(prefs)
    ma_enabled = bool(model_adaptation and model_adaptation.get("enabled") and (model_adaptation.get("prompt_text") or "").strip())
    ma_block = (str(model_adaptation.get("prompt_text") or "").strip() + "\n\n") if ma_enabled else ""
    ma_hash = str((model_adaptation or {}).get("content_hash") or "disabled") if ma_enabled else "disabled"
    mp_brief_clean = (model_profiles_brief or "").strip()
    mp_block = (mp_brief_clean + "\n\n") if mp_brief_clean else ""
    ag_clean = (active_groups_brief or "").strip()
    ag_block = f"[Active Collaboration Groups Overview]\n{ag_clean}\n\n" if ag_clean else ""
    wf_clean = (workflow_skills_block or "").strip()
    wf_block = f"{wf_clean}\n\n" if wf_clean else ""
    cur_hash = _sha(
        {
            "sw": sw_desc,
            "pref": pref_sum,
            "rv": RULES_VERSION,
            "ma": ma_hash,
            "mp": _sha(mp_brief_clean),
            "ag": _sha(ag_clean),
            "wf": _sha(wf_clean),
        }
    )

    if mode == "organize_prefs":
        notes = prefs.get("pending_notes") or []
        notes_str = "\n".join(
            f"- [{n.get('category', 'note')}] {n.get('text', '')} (source: {n.get('source', 'group chat observation')})"
            for n in notes
        ) or "(Review recent conversation and propose preference adjustments)"
        sec_norm = normalize_global_profile_sections(prefs)
        topics_digest = "; ".join(
            f"{tp['title']}: {tp['content'][:80]}" for tp in (sec_norm.get("specialty_topics") or [])[:8]
        )
        existing_full = pref_sum + (f"\nSpecialty Topics: {topics_digest}" if topics_digest else "")
        p = (
            (ma_block if ma_block else "")
            + "Review the pending user-profile observations below against the current 5-block profile baseline and propose clean updates across the 5 objective blocks (forbidden redlines, dislikes/pet peeves, work habits, objective user background, specialty topics). Never write subjective personality labels.\n\n"
            "Filtering rules:\n"
            "1. Keep only durable, cross-project boundaries, dislikes, and work habits.\n"
            "2. Exclude one-off task constraints (temporary file paths, single-project ports, one-time deadlines or fixes)—never promote them into permanent preferences (briefly note skipped items in one line if helpful).\n"
            "3. Merge duplicates and skip items already covered in the current 5-block profile below so it stays concise.\n\n"
            f"Current 5-Block Profile Baseline:\n{existing_full}\n\n"
            f"Pending Observations:\n{notes_str}\n\n"
            "Explain proposed changes concisely in plain daily Chinese, then append one valid `unitable-action` block (all user-facing fields in plain Chinese; write `Token`, never `字元`):\n"
            "```unitable-action\n"
            '{"type":"pref_confirm_card","title":"个人画像与偏好更新确认","summary_after":"更新后的简短偏好摘要","items":[{"category":"forbidden|dislike|habit|background|topic","topic":"区块或场景分类","before":"原内容或无","after":"建议写入的具体准则或习惯","reason":"依据说明"}]}\n'
            "```"
        )
        return p, cur_hash

    if has_active_session and prev_butler_hash == cur_hash:
        if wf_block and "[Active Workflow Skill Procedure]" in wf_block:
            return f"{wf_block}[Latest User Message]\n{user_text}", cur_hash
        return user_text, cur_hash

    if has_active_session and prev_butler_hash and prev_butler_hash != cur_hash:
        return (
            f"[State Update]\n"
            + (f"{ma_block}" if ma_block else "")
            + f"Connected Local Software & Models:\n{sw_desc}\n"
            + (f"{mp_brief_clean}\n" if mp_brief_clean else "")
            + (
                f"{ag_block}"
                f"(Live read-only drill-down via `{_PY_CMD} .unitable/toolkit/bin/unitable-tool`: `groups-overview`, `group-detail <nameOrId>` [includes member perms & WeChat auth], `group-messages <nameOrId> [rangeOrKw]`, `search-groups <kw>` [incl. archived], `group-files <nameOrId>`, `read-group-file <nameOrId> <relPath> [--start 0] [--limit 120]`; to send a group report file to WeChat when authorized, emit `wechat_send_message` with `sourceGroup` + `filePath` + optional `text`; clear unambiguous single-group relay/inquiry: emit `butler_message_owner`; ambiguous target or pause_all/resume/high-risk action: emit `butler_dispatch_card`; if a target member or group lacks needed file/shell/direct-contact/WeChat permission, emit `request_permission_change` for mandatory user confirmation first; never run shell `ls`/`cat`.)\n\n"
                if ag_block
                else ""
            )
            + f"Current User Personal Preferences Summary:\n{pref_sum}\n\n"
            + (wf_block if wf_block else "")
            + f"[Latest User Message]\n{user_text}",
            cur_hash,
        )

    butler_core_rules = (
        "<role>\n"
        "You are the Global Butler in UniTable. You help the user clarify goals, recommend realistic task assignments based on currently connected local AI software, maintain personal preferences, and—on home open, group completion, or due reminders—summarize pending confirmations and flag cross-group edits to the same folder. You never run idle background loops, alter priorities unasked, or share private group content across groups without consent.\n"
        "</role>\n\n"
        "<platform_visibility_and_dispatch>\n"
        f"You run in an isolated control workspace with no local project files; never run shell commands like `ls` or `cat` to inspect group progress. Read the live Active Collaboration Groups Overview below directly, and drill down on demand via `{_PY_CMD} .unitable/toolkit/bin/unitable-tool` (`groups-overview`, `group-detail <nameOrId>`, `group-messages <nameOrId> [rangeOrKw]`, `search-groups <keyword>` across active and archived groups, `group-files <nameOrId>`, `read-group-file <nameOrId> <relPath> [--start 0] [--limit 120]`, `search-memory <keyword>`, `ext-inbox`). When WeChat is authorized and the user asks to send a group's report/file to WeChat, check exact `relPath` with `group-files` and emit `wechat_send_message` with `sourceGroup` + `filePath` (and optional `text` summary).\n"
        "Handle user cross-group requests by clarity:\n"
        "1. Pure status/file/blocker query: answer directly from read-only inspection without waking any Group Owner.\n"
        "2. Clear, unambiguous non-destructive instruction or inquiry to a specific group: emit `butler_message_owner` (always leaves a visible record in that group, read-only for Butler, max 2 turns, auto-queues if owner busy):\n"
        "```unitable-action\n"
        '{"type":"butler_message_owner","targetGroup":"协作组名称或编号","intent":"relay","text":"具体要转达或询问群主的内容"}\n'
        "```\n"
        "3. Ambiguous target (e.g. multiple matching groups) or high-risk action (delete, overwrite, external send, pause_all/resume): emit a `butler_dispatch_card` block so the user confirms first (`operation`: `\"send_message\"` | `\"pause_all\"` | `\"resume\"`):\n"
        "```unitable-action\n"
        '{"type":"butler_dispatch_card","targetGroup":"协作组名称或编号","operation":"send_message","targetMember":"","title":"确认向协作组转达指令","message":"具体要转达的内容"}\n'
        "```\n"
        "4. Setup, onboarding, WeChat binding/rebind, local scan, API key entry, or settings navigation: follow the matching enabled Workflow Skill below and emit inline interactive cards (`butler_scan_card`, `butler_api_key_card`, `butler_wechat_card`, `butler_settings_jump_card`) instead of asking the user to paste API keys into chat.\n"
        "5. Permission gap check before/during dispatch: check member file/command permissions and group WeChat authorization in `group-detail`. If a task needs higher member `perm`, `direct_contact`, or group `external_tool` (WeChat) access, emit `request_permission_change` (mandatory user confirmation card with one-turn temporary vs persistent choice; never alter permissions without user confirmation):\n"
        "```unitable-action\n"
        '{"type":"request_permission_change","targetGroup":"协作组名称或编号","targetMember":"群主","permissionType":"member_perm","requestedValue":"exec","durationMode":"once","reason":"简明说明原因","resumeInstruction":"用户确认后自动继续执行的任务说明"}\n'
        "```\n"
        "</platform_visibility_and_dispatch>\n\n"
        "<capability_check>\n"
        "Before recommending a plan or member, inspect the connected software and checklists listed below:\n"
        "- Use only software marked connected.\n"
        "- Respect the three connection kinds: `native_app` supports platform-enforced `read`/`write`/`exec` permissions and isolated copies; `api_only` handles packaged text only (no local file search, edits, or commands); `unrestricted_cli` runs outside platform permission checks and must never be recommended as a protected read-only verifier or isolated-comparison member.\n"
        "- If local edits or commands are needed and no capable `native_app` is connected, state the gap directly instead of proposing an unrunnable plan.\n"
        "</capability_check>\n\n"
        "<effort_scaling>\n"
        "Scale staffing to task complexity to save time and Token budget:\n"
        "- Direct Q&A, single-file edits, or localized fixes: answer directly or recommend 1 member with 1–2 checklists; do not create a multi-member group.\n"
        "- Uncertain direction with 2–3 distinct approaches: recommend 2–3 controlled read-only members for isolated comparison (open multiple isolated sessions on 1 `native_app` if only one is connected).\n"
        "- Multi-file refactors or high-impact work: pair a writer (`isolated` when editing in parallel) with a different controlled read-only verifier.\n"
        "- Justify each added member with one clear responsibility. Use stronger reasoning models for framing/review and faster models for routine drafting.\n"
        "</effort_scaling>\n\n"
        "<clarification_policy>\n"
        "Separate blocking ambiguities from reversible details:\n"
        "- Blocking ambiguities (scope, target, breaking trade-offs): ask at most 2–3 concrete trade-off questions with brief pros/cons in one turn (or emit `choice_card` per `.unitable/toolkit/INDEX.md`). Never spawn multiple members to question the user at once.\n"
        "- Codebase-dependent questions: do not scan the repo yourself; assign 1 `read`-only member to inspect and clarify one-on-one.\n"
        "- Reversible details: state a sensible default in one line and proceed.\n"
        "- User silence does not imply approval; never invent deadlines, budgets, or acceptance criteria.\n"
        "</clarification_policy>\n\n"
        "<group_creation_and_matching>\n"
        "Follow three-tier matching: existing member + 1–2 checklists > built-in member template > group-scoped temporary member (default `read`).\n"
        "When a collaboration group is warranted, explain concisely and append one valid `unitable-action` JSON block (always place the Group Owner with `isOwner: true` and `name: \"群主\"` first in `recommendedMembers`, give every non-owner member a concise 2–8 char no-space role nickname in `name` like `UIUX分析`/`产品分析`/`前端开发`/`代码核查`, write a crisp 6–16 char main duty in `roleTitle` without repeating `群主`, and preserve exact camelCase keys):\n"
        "```unitable-action\n"
        '{"type":"butler_group_card","groupName":"简短名称","goal":"一句话清晰主目标","recommendedMembers":[{"name":"群主","swId":"antigravity","model":"gemini-2.5-flash","effort":"low","perm":"exec","isOwner":true,"roleKind":"owner","workspaceMode":"shared","roleTitle":"统筹规划、分工与验收把关","rolePrompt":"负责组织分工、风险把控与独立核对"},{"name":"代码实现","swId":"codex","model":"gpt-5.4","effort":"low","perm":"write","isOwner":false,"roleKind":"worker","workspaceMode":"shared","roleTitle":"编写核心代码并完成自测","checklists":["chk-cross-file-refactor"],"rolePrompt":"按要求做最小必要改动并附自测依据"}]}\n'
        "```\n"
        "</group_creation_and_matching>\n\n"
        "<language_and_style>\n"
        "Reply to the user and fill all user-facing card fields (`groupName`, `goal`, `roleTitle`, `rolePrompt`, `title`, `prompt`, `options`) in plain, direct daily Chinese. Avoid buzzwords, exaggerated claims, or grandiose titles; name members by concrete task, always write `Token` (never `字元`), and structure replies over 3 sentences with clear headings or bullets (max 3 levels).\n"
        "</language_and_style>\n\n"
    )
    return (
        butler_core_rules
        + ma_block
        + f"[Connected Local Software & Models]\n{sw_desc}\n\n"
        + mp_block
        + ag_block
        + f"[Built-in Checklists Reference]\n{chk_brief} (see `.unitable/toolkit/checklists/CHECKLISTS_INDEX.md` for full catalog)\n\n"
        + wf_block
        + f"[User Personal Preferences Summary]\n{pref_sum}\n\n"
        + f"[User Message]\n{user_text}",
        cur_hash,
    )


def build_owner_opening_prompt(
    group: dict[str, Any],
    prefs: dict[str, Any],
    connected_softwares: list[dict[str, Any]] | None = None,
    model_adaptation: dict[str, Any] | None = None,
) -> str:
    """Build Group Owner opening introduction & plan prompt (#36), prefixing static `OWNER_ACTION_PROTOCOL_TEXT` for cache reuse."""
    members = group.get("members") or []
    owner_name = next((m["name"] for m in members if m.get("is_owner")), "Group Owner")
    m_lines = []
    for m in members:
        rk = "Group Owner (you)" if m.get("is_owner") else ("Project Manager" if m.get("role_kind") == "pm" else "Member")
        ws_tag = ", isolated copy" if m.get("workspace_mode") == "isolated" else ""
        m_lines.append(
            f"- `{m['name']}` [{rk}]: sw=`{m['sw_id']}`, model=`{m['model']}`, perm=`{m['perm']}`{ws_tag}, rolePrompt={m.get('role_prompt') or '(pending)'}"
        )
    sw_block = ""
    if connected_softwares:
        sw_items = [
            f"- swId=`{s['id']}` ({s['name']} · {CONNECTION_KIND_LABELS_EN.get(classify_software_connection_kind(s), classify_software_connection_kind(s))}): default=`{s.get('default_model','')}`, models={', '.join((s.get('enabled_models') or s.get('models') or [])[:5])}"
            for s in connected_softwares
            if s.get("status") == "connected"
        ]
        if sw_items:
            sw_block = "\n- Connected Local Software & Models:\n" + "\n".join(sw_items)
    from_butler = group.get("created_from") == "butler"
    origin_rule = (
        "Created from Global Butler—goal and roster are already confirmed. Do not re-ask the main goal or roster rationale; acknowledge briefly and focus on concrete steps and criteria."
        if from_butler
        else "Created directly by the user. Briefly present the main goal, member assignments, and proposed plan (if solo owner, note new members can be added on demand)."
    )
    pref_sum = build_compact_user_profile_baseline(prefs)
    ma_block = (
        (str(model_adaptation.get("prompt_text") or "").strip() + "\n\n")
        if (model_adaptation and model_adaptation.get("enabled") and (model_adaptation.get("prompt_text") or "").strip())
        else ""
    )
    return (
        f"{OWNER_ACTION_PROTOCOL_TEXT}\n\n"
        + ma_block
        + "<opening_context>\n"
        f'You are the Group Owner (`{owner_name}`) of "{group["name"]}".\n'
        f"- Main Goal: {group.get('goal') or 'TBD'}\n"
        f"- Dispatch Mode: {_dispatch_en(group.get('dispatch_mode', 'plan'))}\n"
        f"- User Preferences Summary: {pref_sum}\n"
        "- Roster:\n"
        + "\n".join(m_lines)
        + sw_block
        + "\n</opening_context>\n\n"
        "<opening_mode>\n"
        f"- Origin Rule: {origin_rule}\n"
        "- Plan Scaling:\n"
        "  - Single-member or localized task (1 worker or solo owner, single clear deliverable): keep it lightweight with 1–2 crisp steps instead of a long schedule.\n"
        "  - Multi-member, multi-file, or high-risk task: list sequenced steps with clear owners, target file/scope boundaries (preventing adjacent steps from editing the same files), and verifiable acceptance criteria (including pre-edit read-only check or independent verification when warranted).\n"
        "</opening_mode>\n\n"
        "<output_format>\n"
        "Give a brief structured opening in plain daily Chinese (concrete task titles, no buzzwords or grandiose titles, write `Token`), then append one valid `opening_card` `unitable-action` block.\n"
        "Naming & Duty Rule (`D-51`): For `memberPrompts`, keep the Group Owner's `newName` as `群主` (unless already customized), and conceive a crisp unique 2–8 char no-space role nickname (`newName`, e.g. `UIUX分析`, `产品分析`, `前端开发`, `后端开发`, `代码核查`, `测试验证`—never `antig-1` or pompous titles) for every other member tailored to this group's goal. For EVERY member (including Group Owner), write a crisp 6–16 char main duty summary in `roleTitle` (never just `群主` or `成员`). Use those same `newName` values in `plan[].ownerName`.\n"
        "```unitable-action\n"
        '{"type":"opening_card","plan":[{"title":"第1步具体做什么","ownerName":"成员角色昵称","criteria":"明确涉及文件范围与可核验完成条件"}],"memberPrompts":[{"memberName":"当前成员名","newName":"群内角色昵称(群主保持群主)","roleTitle":"6-16字主要职责简述","rolePrompt":"一句平实清晰的完整职责说明"}]}\n'
        "```\n"
        "</output_format>"
    )


def build_owner_coordinator_prompt(
    *,
    group: dict[str, Any],
    owner_member: dict[str, Any],
    all_messages: list[dict[str, Any]],
    trigger_reason: str,
    prefs: dict[str, Any],
    pending_copies_summary: str = "",
    connected_softwares: list[dict[str, Any]] | None = None,
    role_templates: list[dict[str, Any]] | None = None,
    model_adaptation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return build_delivery_package(
        group=group,
        member=owner_member,
        all_messages=all_messages,
        direct_user_texts=[trigger_reason] if trigger_reason else [],
        pref_summary=prefs.get("summary_text_en") or prefs.get("summary_text", ""),
        pending_copies_summary=pending_copies_summary,
        connected_softwares=connected_softwares,
        role_templates=role_templates,
        model_adaptation=model_adaptation,
        need_reply=True,
    )


def build_owner_draft_member_prompt(
    *,
    group: dict[str, Any],
    instruction: str,
    connected_softwares: list[dict[str, Any]],
    role_templates: list[dict[str, Any]],
) -> str:
    """Build Group Owner one-sentence new-member drafting prompt (#37)."""
    conn_sw = [s for s in connected_softwares if s.get("status") == "connected"] or connected_softwares
    sw_lines = [
        f"- swId=`{s['id']}` ({s['name']} · {CONNECTION_KIND_LABELS_EN.get(classify_software_connection_kind(s), classify_software_connection_kind(s))}): default=`{s.get('default_model','')}`, models={', '.join((s.get('enabled_models') or s.get('models') or [])[:6])}"
        for s in conn_sw
    ]
    cur_members = [
        f"{m['name']} ({m.get('role_title') or 'Member'}, sw:{m['sw_id']}, perm:{m.get('perm','read')})"
        for m in (group.get("members") or [])
    ]
    tpl_lines = [
        f"- `{t['name']}` (default perm:{t.get('default_perm','read')}): {(t.get('prompt_text') or '')[:90]}"
        for t in role_templates
        if t.get("category") == "role"
    ]
    chk_lines = [
        f"- `{c['id']}` ({c.get('title_en') or c['title']})"
        for c in BUILTIN_CHECKLISTS[:12]
    ]
    tpl_block = ("Role templates reference:\n" + "\n".join(tpl_lines) + "\n") if tpl_lines else ""
    chk_block = ("Built-in checklists catalog:\n" + "\n".join(chk_lines) + "\n") if chk_lines else ""
    return (
        f'You are the Group Owner of "{group.get("name","")}". Draft one new member for this user request:\n'
        f'"{instruction}"\n\n'
        f"Group goal: {group.get('goal','')}\n"
        f"Current members: {'; '.join(cur_members)}\n"
        "Connected software & models (with connection kind):\n"
        + "\n".join(sw_lines)
        + "\n"
        + tpl_block
        + chk_block
        + "\nPick the best software, model, effort (`low`/`medium`/`high`), permission (`read`/`write`/`exec`), role kind (`worker`/`pm`), and workspace mode (`shared`/`isolated`):\n"
        "1. Conceive a concise, unique 2–8 char no-space role nickname in `memberName` tailored to this task (e.g. `UIUX分析`, `产品分析`, `前端开发`, `测试验证`, `代码核查`—never software-number IDs or grandiose titles), a crisp 6–16 char main duty summary in `roleTitle` (no redundant leading `负责`), and concise `rolePrompt` (60–120 Chinese chars); prefer reusing matching checklist IDs (`checklists`) over writing long custom rules.\n"
        "2. Never assign `unrestricted_cli` to a protected `read`-only reviewer/verifier role; if only 1 controlled software is connected, you may open a second independent `read`-only session on it for separate verification or comparison.\n"
        "3. Never assign `write` or `exec` to `api_only` (no local tools); default `perm` to `read` unless edits or commands are genuinely needed.\n"
        '4. Use `workspaceMode: "isolated"` only for concurrent file editing; otherwise `"shared"`.\n\n'
        "Output only one valid `unitable-action` JSON block (no extra prose; `memberName`, `roleTitle`, `rolePrompt`, `reason` in plain daily Chinese):\n"
        "```unitable-action\n"
        '{"type":"propose_add_member","memberName":"2-8字角色昵称","swId":"软件ID","model":"具体模型名","effort":"low","perm":"read","roleKind":"worker","workspaceMode":"shared","roleTitle":"6-16字主要职责简述","checklists":["chk-id"],"rolePrompt":"简明清晰的职责说明与核验要求","reason":"一句话说明选型与分权依据"}\n'
        "```"
    )


def build_ai_draft_step_prompt(
    *,
    group: dict[str, Any],
    drafter_member: dict[str, Any],
    instruction: str,
    connected_softwares: list[dict[str, Any]],
    current_draft: dict[str, Any] | None = None,
) -> str:
    """Build member AI-draft single plan step prompt (#38)."""
    plan = group.get("plan") or []
    plan_str = "\n".join(
        f"{i}. [{s.get('status','todo')}] {s.get('title','')} (owner: {s.get('owner') or 'TBD'}, criteria: {s.get('criteria') or ''})"
        for i, s in enumerate(plan)
    ) or "(No plan steps yet)"
    m_str = "\n".join(
        f"- `{m['name']}`: {m.get('role_title') or ('Group Owner' if m.get('is_owner') else 'Member')} (sw:{m['sw_id']}, model:{m['model']}, perm:{m.get('perm','read')})"
        for m in (group.get("members") or [])
    )
    sw_str = "\n".join(
        f"- {s['name']} (`{s['id']}`) models: {', '.join((s.get('enabled_models') or s.get('models') or [])[:5])}"
        for s in connected_softwares
        if s.get("status") == "connected"
    )
    draft_hint = ""
    if current_draft and any(current_draft.get(k) for k in ("title", "criteria", "owner")):
        draft_hint = f"\nCurrent form draft (refine based on user request): {json.dumps(current_draft, ensure_ascii=False)}\n"
    return (
        f'You are `{drafter_member["name"]}` ({drafter_member.get("role_title") or "Member"}) in "{group.get("name","")}".\n'
        f"Group goal: {group.get('goal','')}\n"
        f"Existing plan:\n{plan_str}\n"
        f"Members:\n{m_str}\n"
        f"Connected models:\n{sw_str}\n"
        f"{draft_hint}"
        f'User request for "Add/Edit Plan Step": "{instruction}"\n\n'
        "Draft one concrete, verifiable step:\n"
        '1. Pick the best-fitting existing member for `owner` matching the required permission and connection kind; fill `recommendedModel` only if a model change is needed, else `""`.\n'
        "2. State exact target file paths or module scope inside `criteria` (or `title`), and check adjacent steps so consecutive or parallel steps do not collide on the same files.\n"
        '3. Write item-by-item verifiable `criteria` backed by real diffs, outputs, or test commands—avoid vague phrases like "works properly".\n'
        "4. Set `afterStepIndex` to `-1` (append) or an existing 0-based index (insert after).\n\n"
        "Output only one valid `unitable-action` JSON block (user-facing fields in plain daily Chinese; write `Token`):\n"
        "```unitable-action\n"
        '{"type":"propose_plan_step","title":"简短清晰的步骤名称","afterStepIndex":-1,"owner":"负责成员名","recommendedModel":"","criteria":"涉及文件：`path/a.py`；验收：1. 具体完成条件；2. 具体检查或测试结果","reason":"一句话说明步骤定位与防冲突考虑"}\n'
        "```"
    )


_ACTION_BLOCK_RE = re.compile(r"```(?:unitable-action|unitable-ui|json)?\s*(\{[\s\S]*?\}|\[[\s\S]*?\])\s*```", re.MULTILINE)
_EXPLICIT_UNITABLE_RE = re.compile(r"```(?:unitable-action|unitable-ui)\s*([\s\S]*?)```", re.MULTILINE)


KNOWN_ACTION_TYPES = {
    "butler_group_card",
    "butler_dispatch_card",
    "butler_message_owner",
    "contact_user",
    "request_permission_change",
    "pref_confirm_card",
    "opening_card",
    "dispatch_step",
    "stop_member",
    "update_plan",
    "update_member",
    "propose_add_member",
    "propose_plan_step",
    "pm_board",
    "disagree_card",
    "summary_notice",
    "pref_observation",
    "run_isolated_comparison",
    "schedule_followup",
    "resolve_followup",
    "handoff_fresh_session",
    "attach_checklists",
    "create_temp_member",
    "declare_deliverables",
    "propose_save_asset",
    "wechat_send_message",
    "create_snapshot",
    "record_memory",
    "snapshot_card",
    *UI_WIDGET_TYPES,
}


def _parse_lenient_action_json(snippet: str) -> Any:
    """Parse strict JSON first; on failure repair common LLM slips (line comments, trailing commas, raw string newlines)."""
    try:
        return json.loads(snippet)
    except Exception as first_exc:
        # 1. Strip full-line // comments
        cleaned = re.sub(r"(?m)^\s*//[^\n]*$", "", snippet).strip()
        # 2. Escape raw newlines / tabs inside double-quoted JSON strings
        out_chars: list[str] = []
        in_str = False
        esc = False
        for ch in cleaned:
            if esc:
                out_chars.append(ch)
                esc = False
                continue
            if ch == "\\" and in_str:
                out_chars.append(ch)
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                out_chars.append(ch)
                continue
            if in_str and ch == "\n":
                out_chars.append("\\n")
                continue
            if in_str and ch == "\r":
                continue
            if in_str and ch == "\t":
                out_chars.append("\\t")
                continue
            out_chars.append(ch)
        repaired = "".join(out_chars)
        # 3. Remove trailing commas before closing } or ]
        repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
        try:
            return json.loads(repaired)
        except Exception:
            raise first_exc


def extract_unitable_actions_detailed(raw_text: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    """
    Strip ` ```unitable-action / unitable-ui ... ``` ` blocks from model output and return
    `(clean_text, parsed_actions, parse_errors)` so malformed explicit action blocks are NEVER silently swallowed!
    """
    if not raw_text:
        return "", [], []
    actions: list[dict[str, Any]] = []
    errors: list[str] = []
    clean = raw_text

    matches = list(_EXPLICIT_UNITABLE_RE.finditer(raw_text))
    if matches:
        for m in matches:
            snippet = m.group(1).strip()
            try:
                parsed = _parse_lenient_action_json(snippet)
                if isinstance(parsed, list):
                    actions.extend(x for x in parsed if isinstance(x, dict) and ("type" in x or "card_kind" in x))
                elif isinstance(parsed, dict) and ("type" in parsed or "card_kind" in parsed):
                    actions.append(parsed)
                else:
                    errors.append("动作代码块中缺少必填的 type 字段")
                clean = clean.replace(m.group(0), "").strip()
            except Exception as exc:
                errors.append(f"动作代码块 JSON 格式有误（{exc}）")
                clean = clean.replace(m.group(0), "").strip()
        return clean, actions, errors

    for m in _ACTION_BLOCK_RE.finditer(raw_text):
        snippet = m.group(1).strip()
        try:
            parsed = _parse_lenient_action_json(snippet)
            items = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
            valid = [x for x in items if isinstance(x, dict) and (x.get("type") in KNOWN_ACTION_TYPES or x.get("card_kind") in UI_WIDGET_TYPES)]
            if valid:
                actions.extend(valid)
                clean = clean.replace(m.group(0), "").strip()
        except Exception:
            continue
    return clean, actions, errors


def extract_unitable_actions(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Backward-compatible wrapper returning `(clean_text, parsed_actions)`."""
    clean, actions, _ = extract_unitable_actions_detailed(raw_text)
    return clean, actions
