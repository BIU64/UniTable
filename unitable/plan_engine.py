"""Hierarchical Shared Task Plan & Unassigned Backlog Engine (`Phase 2`).

Provides a unified 3-level task planning system shared across all group members:
- Depth hard limit: 1 (Theme/Stage) -> 2 (Deliverable Task, default main layer) -> 3 (Critical Detail Sub-task, optional)
- First-class Unassigned Backlog (`bucket="backlog"`) for user/agent ideas deferred for later assignment
- Two-track planning: Owner/PM frames critical/high tasks; Workers can self-plan normal/low assigned tasks and add Level-3 details with priority ordering
- Controlled execution-time adjustment: minor execution tweaks apply immediately with structured group notification to Owner; major structural changes require Owner/user confirmation via unified card flow
- Full revision audit log (`plan_revisions`) and compact per-member context projection to keep token usage lean
"""

from __future__ import annotations

from typing import Any

MAX_PLAN_DEPTH = 3

IMPORTANCE_LEVELS = ("critical", "high", "normal", "low")
IMPORTANCE_LABELS_ZH = {
    "critical": "核心必做",
    "high": "重要",
    "normal": "常规",
    "low": "可缓做",
}
IMPORTANCE_LABELS_EN = {
    "critical": "Critical",
    "high": "High",
    "normal": "Normal",
    "low": "Low",
}
IMPORTANCE_RANK = {"critical": 0, "high": 1, "normal": 2, "low": 3}

PLAN_STATUSES = (
    "backlog",
    "todo",
    "doing",
    "waiting_quota",
    "blocked",
    "review",
    "done",
    "deferred",
)
STATUS_LABELS_ZH = {
    "backlog": "待分配",
    "todo": "待开始",
    "doing": "进行中",
    "waiting_quota": "等待额度恢复",
    "blocked": "阻塞中",
    "review": "待核对",
    "done": "已完成",
    "deferred": "已暂缓",
}
STATUS_LABELS_EN = {
    "backlog": "Backlog",
    "todo": "To Do",
    "doing": "In Progress",
    "waiting_quota": "Waiting Quota",
    "blocked": "Blocked",
    "review": "In Review",
    "done": "Done",
    "deferred": "Deferred",
}

PLAN_ENTRY_POLICY_ZH = (
    "入计划门槛：单轮问答、随手查资料或 5 分钟内一人一步可直接做完的小修改无需建计划；"
    "跨多步推进、需多人分工/核对、改动核心逻辑或需跨时段跟进的事项应登记入正式计划（最多三层，常态两层）；"
    "暂不立刻开工的新想法或衍生改进项放入「待分配需求池（backlog）」。"
)
PLAN_ENTRY_POLICY_EN = (
    "Plan entry gate: skip planning for quick Q&A or single-step minor edits; "
    "track multi-step, multi-agent, core-logic, or long-running work in the shared plan (max 3 levels, normally 2); "
    "put deferred ideas or newly discovered non-blocking improvements into the unassigned backlog pool (`backlog`)."
)


def normalize_importance(raw: Any, default: str = "normal") -> str:
    s = str(raw or "").strip().lower()
    alias = {
        "p0": "critical",
        "核心": "critical",
        "核心必做": "critical",
        "must": "critical",
        "urgent": "critical",
        "p1": "high",
        "重要": "high",
        "高": "high",
        "p2": "normal",
        "常规": "normal",
        "普通": "normal",
        "中": "normal",
        "medium": "normal",
        "p3": "low",
        "可缓做": "low",
        "低": "low",
        "延后": "low",
    }
    val = alias.get(s, s)
    return val if val in IMPORTANCE_LEVELS else default


def normalize_status(raw: Any, *, bucket: str = "plan", default: str = "todo") -> str:
    s = str(raw or "").strip().lower()
    alias = {
        "待分配": "backlog",
        "待开始": "todo",
        "pending": "todo",
        "进行中": "doing",
        "in_progress": "doing",
        "running": "doing",
        "等待额度恢复": "waiting_quota",
        "等待额度": "waiting_quota",
        "阻塞": "blocked",
        "阻塞中": "blocked",
        "待核对": "review",
        "待验收": "review",
        "已完成": "done",
        "completed": "done",
        "已暂缓": "deferred",
        "暂缓": "deferred",
    }
    val = alias.get(s, s)
    if bucket == "backlog":
        return val if val in ("backlog", "deferred") else "backlog"
    return val if val in PLAN_STATUSES and val != "backlog" else default


def validate_item_depth(parent_item: dict[str, Any] | None, *, bucket: str = "plan") -> tuple[bool, int, str]:
    """Validate and compute item depth. Hard-enforces max 3 levels for `plan` and depth 1 for `backlog`."""
    if bucket == "backlog":
        if parent_item is not None:
            return False, 1, "待分配需求池条目为扁平列表，不支持嵌套子层级。"
        return True, 1, ""
    if parent_item is None:
        return True, 1, ""
    if str(parent_item.get("bucket") or "plan") != "plan":
        return False, 1, "不能在待分配需求池条目下直接挂接正式计划子项，请先转入正式计划。"
    p_depth = int(parent_item.get("depth") or 1)
    next_depth = p_depth + 1
    if next_depth > MAX_PLAN_DEPTH:
        return False, MAX_PLAN_DEPTH, f"任务计划最多分为 {MAX_PLAN_DEPTH} 层（主题 → 任务 → 关键细节），不能继续拆分第 4 层。"
    return True, next_depth, ""


def classify_worker_adjustment(
    *,
    actor_role: str,
    actor_name: str,
    item: dict[str, Any],
    patch: dict[str, Any],
) -> tuple[str, str]:
    """Classify a plan modification as `minor` (auto-apply + notify Owner) or `major` (needs Owner/User confirmation).

    Returns `(scope, reason)` where `scope` is `"direct"` (Owner/PM), `"minor"`, or `"major"`.
    """
    if actor_role in ("owner", "pm", "user"):
        return "direct", "群主/项目经理/用户直接调整"

    depth = int(item.get("depth") or 2)
    assignee = str(item.get("assignee_name") or "").strip()
    is_own_item = bool(actor_name and assignee == actor_name)
    item_imp = normalize_importance(item.get("importance"))

    # Deleting a confirmed Level 1/2 item or changing cross-member assignee / importance / core title / criteria is major
    if patch.get("delete"):
        if depth <= 2:
            return "major", "删除一级或二级正式计划项需要群主确认"
        if not is_own_item:
            return "major", "删除其他成员负责的子任务需要群主确认"
        return "minor", "删除本人名下第三层细节子任务"

    changed_keys = {k for k, v in patch.items() if k not in ("reason", "delete") and v is not None}
    major_fields: list[str] = []
    if "assignee_name" in changed_keys and str(patch.get("assignee_name") or "").strip() != assignee:
        major_fields.append("调整执行人")
    if "importance" in changed_keys and normalize_importance(patch.get("importance")) != item_imp:
        major_fields.append("变更重要度标记")
    if "parent_id" in changed_keys and str(patch.get("parent_id") or "") != str(item.get("parent_id") or ""):
        major_fields.append("移动所属主题/层级")
    if depth <= 2:
        if "title" in changed_keys and str(patch.get("title") or "").strip() != str(item.get("title") or "").strip():
            major_fields.append("修改任务核心标题")
        if "criteria" in changed_keys and str(patch.get("criteria") or "").strip() != str(item.get("criteria") or "").strip():
            major_fields.append("修改验收标准")

    if major_fields:
        return "major", "涉及结构性变更（" + "、".join(major_fields) + "），需群主确认"

    if not is_own_item and depth <= 2:
        return "major", "调整非本人负责的任务需要群主确认"

    return "minor", "执行层细节或状态/风险备注微调（直接生效并同步群主）"


def detect_dependency_cycle(
    items: list[dict[str, Any]],
    item_id: str,
    new_depends_on: list[str],
) -> tuple[bool, str]:
    """Ensure setting `depends_on` on `item_id` introduces neither self-dependency nor a cycle."""
    clean_deps = [str(d).strip() for d in (new_depends_on or []) if str(d).strip()]
    if item_id in clean_deps:
        return False, "任务不能依赖自身。"
    valid_ids = {str(it.get("id") or "") for it in (items or [])}
    unknown = [d for d in clean_deps if d not in valid_ids]
    if unknown:
        return False, f"未找到前置依赖任务：{', '.join(unknown[:3])}"

    adj: dict[str, list[str]] = {}
    for it in items or []:
        iid = str(it.get("id") or "")
        adj[iid] = list(clean_deps) if iid == item_id else [str(d) for d in (it.get("depends_on") or []) if d]

    # DFS from each dependency to see if we can reach `item_id`
    visited: set[str] = set()
    stack = list(clean_deps)
    while stack:
        cur = stack.pop()
        if cur == item_id:
            return False, "前置依赖存在循环（例如 A 依赖 B 且 B 又依赖 A），已拦截保存。"
        if cur in visited:
            continue
        visited.add(cur)
        for nxt in adj.get(cur, []):
            if nxt not in visited:
                stack.append(nxt)
    return True, ""


def build_plan_tree(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Assemble flat `plan_items` rows into a 3-level nested tree, backlog list, dependency DAG, and stats."""
    plan_rows = [dict(it) for it in (items or []) if str(it.get("bucket") or "plan") == "plan"]
    backlog_rows = [dict(it) for it in (items or []) if str(it.get("bucket") or "plan") == "backlog"]

    def _sort_key(x: dict[str, Any]) -> tuple[int, int, str]:
        return (
            int(x.get("sort_order") or 0),
            IMPORTANCE_RANK.get(normalize_importance(x.get("importance")), 2),
            str(x.get("created_at") or ""),
        )

    plan_rows.sort(key=_sort_key)
    backlog_rows.sort(key=lambda x: (IMPORTANCE_RANK.get(normalize_importance(x.get("importance")), 2), int(x.get("sort_order") or 0), str(x.get("created_at") or "")))

    by_id: dict[str, dict[str, Any]] = {}
    for row in plan_rows:
        row["children"] = []
        row["depends_on"] = [str(d) for d in (row.get("depends_on") or []) if str(d).strip()]
        by_id[row["id"]] = row

    roots: list[dict[str, Any]] = []
    for row in plan_rows:
        pid = str(row.get("parent_id") or "").strip()
        if pid and pid in by_id:
            by_id[pid]["children"].append(row)
        else:
            roots.append(row)

    # Enrich dependency readiness on every plan item
    for row in plan_rows:
        deps_detail: list[dict[str, Any]] = []
        unmet: list[dict[str, Any]] = []
        for did in row["depends_on"]:
            dep_obj = by_id.get(did)
            if not dep_obj:
                continue
            d_st = normalize_status(dep_obj.get("status"))
            info = {"id": did, "title": str(dep_obj.get("title") or ""), "status": d_st}
            deps_detail.append(info)
            if d_st != "done":
                unmet.append(info)
        row["dependencies"] = deps_detail
        row["unmet_dependencies"] = unmet
        row["is_ready"] = len(unmet) == 0

    # Compute theme-level rollups and global counters (count deliverable Level-2 tasks; fallback to Level-1 if childless)
    leaf_tasks: list[dict[str, Any]] = []
    for theme in roots:
        l2_list = theme.get("children") or []
        if l2_list:
            t_total = len(l2_list)
            t_done = sum(1 for x in l2_list if x.get("status") == "done")
            theme["progress_done"] = t_done
            theme["progress_total"] = t_total
            leaf_tasks.extend(l2_list)
        else:
            theme["progress_done"] = 1 if theme.get("status") == "done" else 0
            theme["progress_total"] = 1
            leaf_tasks.append(theme)

    # Build topological dependency waves (columns) & edges across deliverable tasks (no calendar timeline required!)
    task_map = {t["id"]: t for t in leaf_tasks}
    memo_layer: dict[str, int] = {}

    def _compute_wave(tid: str, seen: set[str]) -> int:
        if tid in memo_layer:
            return memo_layer[tid]
        if tid in seen:
            return 0
        t_obj = task_map.get(tid)
        if not t_obj:
            return 0
        seen2 = seen | {tid}
        parent_waves = [
            _compute_wave(did, seen2)
            for did in (t_obj.get("depends_on") or [])
            if did in task_map
        ]
        wave = (max(parent_waves) + 1) if parent_waves else 0
        memo_layer[tid] = wave
        return wave

    max_wave = 0
    for t in leaf_tasks:
        w = _compute_wave(t["id"], set())
        t["dep_wave"] = w
        if w > max_wave:
            max_wave = w

    dep_layers: list[list[dict[str, Any]]] = [[] for _ in range(max_wave + 1)] if leaf_tasks else []
    dep_edges: list[dict[str, Any]] = []
    for t in leaf_tasks:
        parent_theme = by_id.get(str(t.get("parent_id") or ""))
        node_brief = {
            "id": t["id"],
            "title": t.get("title", ""),
            "theme_title": parent_theme.get("title", "") if parent_theme else "",
            "status": normalize_status(t.get("status")),
            "importance": normalize_importance(t.get("importance")),
            "assignee_name": str(t.get("assignee_name") or ""),
            "is_ready": bool(t.get("is_ready", True)),
            "depends_on": list(t.get("depends_on") or []),
            "unmet_count": len(t.get("unmet_dependencies") or []),
        }
        dep_layers[t["dep_wave"]].append(node_brief)
        for did in t.get("depends_on") or []:
            if did in task_map:
                dep_edges.append(
                    {
                        "from_id": did,
                        "to_id": t["id"],
                        "satisfied": normalize_status(task_map[did].get("status")) == "done",
                    }
                )

    status_counts = {st: 0 for st in PLAN_STATUSES}
    by_assignee: dict[str, list[dict[str, Any]]] = {}
    pending_changes_count = 0
    for r in plan_rows:
        if r.get("pending_change"):
            pending_changes_count += 1
    for t in leaf_tasks:
        st = normalize_status(t.get("status"))
        status_counts[st] = status_counts.get(st, 0) + 1
        who = str(t.get("assignee_name") or "").strip() or "未指派"
        parent_theme = by_id.get(str(t.get("parent_id") or ""))
        by_assignee.setdefault(who, []).append(
            {
                "id": t["id"],
                "title": t.get("title", ""),
                "theme_title": parent_theme.get("title", "") if parent_theme else "",
                "status": st,
                "importance": normalize_importance(t.get("importance")),
                "sort_order": int(t.get("sort_order") or 0),
                "depth": int(t.get("depth") or 2),
                "is_ready": bool(t.get("is_ready", True)),
                "unmet_dependencies": list(t.get("unmet_dependencies") or []),
                "has_pending_change": bool(t.get("pending_change")),
            }
        )

    total_tasks = len(leaf_tasks)
    done_tasks = status_counts.get("done", 0)
    return {
        "themes": roots,
        "backlog": backlog_rows,
        "dependency_graph": {
            "layers": dep_layers,
            "edges": dep_edges,
        },
        "summary": {
            "total": total_tasks,
            "done": done_tasks,
            "doing": status_counts.get("doing", 0),
            "todo": status_counts.get("todo", 0),
            "waiting_quota": status_counts.get("waiting_quota", 0),
            "blocked": status_counts.get("blocked", 0),
            "review": status_counts.get("review", 0),
            "deferred": status_counts.get("deferred", 0),
            "backlog_count": len([b for b in backlog_rows if b.get("status") != "deferred"]),
            "backlog_total": len(backlog_rows),
            "pending_changes_count": pending_changes_count,
            "ready_todo_count": sum(1 for t in leaf_tasks if normalize_status(t.get("status")) == "todo" and t.get("is_ready", True)),
            "by_assignee": by_assignee,
        },
    }


def pick_next_ready_plan_items(
    items: list[dict[str, Any]],
    *,
    allowed_member_names: set[str] | None = None,
    include_waiting_quota: bool = True,
) -> list[dict[str, Any]]:
    """Return unfinished deliverable plan tasks whose prerequisites are all done, ordered by wave & priority."""
    tree = build_plan_tree(items)
    runnable_states = {"todo", "doing", "review"}
    if include_waiting_quota:
        runnable_states.add("waiting_quota")
    candidates: list[dict[str, Any]] = []
    for th in tree.get("themes") or []:
        l2_list = th.get("children") or [th]
        for task in l2_list:
            st = normalize_status(task.get("status"))
            if st not in runnable_states:
                continue
            if not task.get("is_ready", True):
                continue
            ass = str(task.get("assignee_name") or "").strip()
            if allowed_member_names is not None and ass and ass not in allowed_member_names:
                continue
            candidates.append(task)
    candidates.sort(
        key=lambda x: (
            int(x.get("dep_wave") or 0),
            0 if normalize_status(x.get("status")) in ("doing", "waiting_quota") else 1,
            IMPORTANCE_RANK.get(normalize_importance(x.get("importance")), 2),
            int(x.get("sort_order") or 0),
        )
    )
    return candidates


def project_flat_plan(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project formal plan items into legacy flat `groups.plan_json` steps for seamless backwards compatibility."""
    tree = build_plan_tree(items)
    flat: list[dict[str, Any]] = []
    for theme in tree["themes"]:
        l2_list = theme.get("children") or []
        targets = l2_list if l2_list else [theme]
        for t in targets:
            st = normalize_status(t.get("status"))
            # Map extended statuses cleanly to legacy `todo | doing | done`
            legacy_st = "done" if st == "done" else ("doing" if st in ("doing", "review", "waiting_quota", "blocked") else "todo")
            ev_no = int(t.get("evidence_msg_no") or 0)
            flat.append(
                {
                    "item_id": t["id"],
                    "title": str(t.get("title") or ""),
                    "owner": str(t.get("assignee_name") or ""),
                    "criteria": str(t.get("criteria") or ""),
                    "status": legacy_st,
                    "plan_status": st,
                    "importance": normalize_importance(t.get("importance")),
                    "theme_title": str(theme.get("title") or "") if l2_list else "",
                    "evidence": f"#{ev_no}" if ev_no > 0 else "",
                    "created_by": str(t.get("created_by_name") or ""),
                }
            )
    return flat


def build_static_plan_pointer(*, has_workspace_files: bool = True) -> str:
    """Return a completely static, KV-cache-friendly pointer to shared plan files & tools (zero per-turn churn)."""
    if has_workspace_files:
        return (
            "- Shared 3-Level Task Plan & Dependencies (live-synced): read `.unitable/plan/PLAN.md` or call `plan_get` (`view`: `tree|mine|backlog|revisions`).\n"
            "- Unassigned Backlog Pool (deferred ideas): read `.unitable/plan/BACKLOG.md` or call `plan_get` (`view`: `backlog`).\n"
            "- Planning, adjustment & entry-gate rules: read `.unitable/toolkit/tools/plan-and-board.md` on demand."
        )
    return (
        "- Shared 3-Level Task Plan, Dependencies & Unassigned Backlog Pool: call `plan_get` (`view`: `tree|mine|backlog|revisions`) on demand.\n"
        "- Planning, adjustment & entry-gate rules: query `plan_and_board` toolkit reference on demand."
    )


def sync_plan_files_to_workspace(
    workspace_root: str,
    items: list[dict[str, Any]],
    revisions: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Write live `.unitable/plan/PLAN.md` and `.unitable/plan/BACKLOG.md` into workspace (zero LLM tokens)."""
    import pathlib

    ws_s = str(workspace_root or "").strip()
    if not ws_s:
        return {}
    ws = pathlib.Path(ws_s).expanduser().resolve()
    if not ws.exists() or not ws.is_dir():
        return {}
    plan_dir = ws / ".unitable" / "plan"
    plan_dir.mkdir(parents=True, exist_ok=True)

    plan_md = format_plan_markdown(items, revisions, view="tree")
    backlog_md = format_plan_markdown(items, revisions, view="backlog")

    plan_fp = plan_dir / "PLAN.md"
    backlog_fp = plan_dir / "BACKLOG.md"
    plan_fp.write_text(plan_md + "\n", encoding="utf-8")
    backlog_fp.write_text(backlog_md + "\n", encoding="utf-8")
    return {
        "plan_path": ".unitable/plan/PLAN.md",
        "backlog_path": ".unitable/plan/BACKLOG.md",
    }


def build_compact_plan_context_for_member(
    items: list[dict[str, Any]],
    member_name: str,
    *,
    is_coord: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Build a token-lean shared plan snapshot for `harness.py` Slot 6 so every agent sees team division & backlog."""
    tree = build_plan_tree(items)
    themes = tree["themes"]
    backlog = tree["backlog"]
    summ = tree["summary"]

    sig = {
        "total": summ["total"],
        "done": summ["done"],
        "backlog": summ["backlog_count"],
        "pending": summ["pending_changes_count"],
        "items": [
            (
                it["id"],
                it.get("bucket"),
                it.get("depth"),
                it.get("status"),
                it.get("importance"),
                it.get("assignee_name"),
                it.get("title"),
                bool(it.get("pending_change")),
            )
            for it in (items or [])
        ],
    }

    if not themes and not backlog:
        return "- (No shared plan items yet; use `plan_upsert_items` for multi-step work or `plan_backlog_add` for deferred ideas.)", sig

    lines: list[str] = []
    lines.append(
        f"- Overall: {summ['done']}/{summ['total']} done"
        + (f", {summ['doing']} doing" if summ["doing"] else "")
        + (f", {summ['waiting_quota']} waiting quota" if summ["waiting_quota"] else "")
        + (f", {summ['blocked']} blocked" if summ["blocked"] else "")
        + (f", {summ['pending_changes_count']} pending plan change(s)" if summ["pending_changes_count"] else "")
        + f" | Unassigned Backlog Pool: {summ['backlog_count']} item(s)"
    )

    if is_coord:
        for th_idx, th in enumerate(themes, 1):
            lines.append(
                f"- [L1 Theme {th_idx}] `{th['id']}` {th['title']} ({th['progress_done']}/{th['progress_total']}, {IMPORTANCE_LABELS_ZH.get(normalize_importance(th.get('importance')), '常规')})"
            )
            for t_idx, t in enumerate(th.get("children") or [], 1):
                st_lbl = STATUS_LABELS_ZH.get(normalize_status(t.get("status")), t.get("status"))
                imp_lbl = IMPORTANCE_LABELS_ZH.get(normalize_importance(t.get("importance")), "常规")
                who = t.get("assignee_name") or "未指派"
                by = t.get("created_by_name") or ""
                pend = " [PENDING CHANGE]" if t.get("pending_change") else ""
                l3_cnt = len(t.get("children") or [])
                l3_note = f" · {l3_cnt} sub-detail(s)" if l3_cnt else ""
                lines.append(
                    f"  - [L2 #{t_idx}] `{t['id']}` [{st_lbl}|{imp_lbl}] {t['title']} (By: {by or '-'} -> Assignee: {who}{l3_note}){pend}"
                )
        if backlog:
            top_bl = "; ".join(f"`{b['id']}` {b['title']}" for b in backlog[:4])
            more_bl = f" (+{len(backlog) - 4} more)" if len(backlog) > 4 else ""
            lines.append(f"- Backlog Pool Preview: {top_bl}{more_bl}")
    else:
        # Worker view: show MY full tasks + Level-3 details, PLUS teammates' Level-2 overview so everyone stays aligned!
        my_lines: list[str] = []
        peer_lines: list[str] = []
        for th in themes:
            l2_list = th.get("children") or []
            for t in l2_list:
                st_lbl = STATUS_LABELS_ZH.get(normalize_status(t.get("status")), t.get("status"))
                imp_lbl = IMPORTANCE_LABELS_ZH.get(normalize_importance(t.get("importance")), "常规")
                who = str(t.get("assignee_name") or "").strip()
                if member_name and who == member_name:
                    my_lines.append(
                        f"  - `{t['id']}` [{st_lbl}|{imp_lbl}] {th['title']} / {t['title']} (Criteria: {t.get('criteria') or 'None'})"
                    )
                    for sub in (t.get("children") or [])[:6]:
                        sst = STATUS_LABELS_ZH.get(normalize_status(sub.get("status")), sub.get("status"))
                        my_lines.append(f"    - [L3] `{sub['id']}` [{sst}] {sub['title']}")
                elif t.get("status") != "done":
                    peer_lines.append(f"  - {who or '未指派'}: [{st_lbl}|{imp_lbl}] {t['title']} (`{t['id']}`)")
        if my_lines:
            lines.append("- Your Assigned Plan Tasks:")
            lines.extend(my_lines[:14])
        if peer_lines:
            lines.append("- Teammates' Active Tasks:")
            lines.extend(peer_lines[:10])

    lines.append("- Tip: Call `plan_get` (`view`: `tree|mine|backlog|revisions`) anytime for full details, history, or unassigned backlog items.")
    return "\n".join(lines), sig


def format_plan_markdown(
    items: list[dict[str, Any]],
    revisions: list[dict[str, Any]] | None = None,
    *,
    view: str = "tree",
    item_id: str = "",
    assignee: str = "",
) -> str:
    """Format full or filtered plan markdown for `PlatformToolGateway` (`plan_get`)."""
    tree = build_plan_tree(items)
    themes = tree["themes"]
    backlog = tree["backlog"]
    summ = tree["summary"]
    v = (view or "tree").strip().lower()

    if item_id:
        target = next((x for x in (items or []) if x.get("id") == item_id), None)
        if not target:
            return f"未找到编号为 `{item_id}` 的计划项。"
        st_lbl = STATUS_LABELS_ZH.get(normalize_status(target.get("status"), bucket=str(target.get("bucket") or "plan")), target.get("status"))
        imp_lbl = IMPORTANCE_LABELS_ZH.get(normalize_importance(target.get("importance")), "常规")
        depth_val = target.get("depth", 2)
        bucket_lbl = "待分配需求池" if target.get("bucket") == "backlog" else f"正式计划第 {depth_val} 层"
        out = [
            f"### 计划项详情：`{target['id']}`",
            f"- 标题：{target.get('title', '')}",
            f"- 所属：{bucket_lbl}",
            f"- 状态：{st_lbl} · 重要度：{imp_lbl} · 顺序：#{int(target.get('sort_order') or 0) + 1}",
            f"- 制定人：{target.get('created_by_name') or '未记录'} · 执行人：{target.get('assignee_name') or '未指派'}",
            f"- 验收标准：{target.get('criteria') or '暂无'}",
        ]
        if target.get("description"):
            out.append(f"- 补充说明：{target['description']}")
        if target.get("blocker_reason"):
            out.append(f"- 阻塞/风险备注：{target['blocker_reason']}")
        if target.get("pending_change"):
            out.append(f"- 待确认变更：{target['pending_change']}")
        item_revs = [r for r in (revisions or []) if r.get("item_id") == item_id]
        if item_revs:
            out.append("- 最近修改记录：")
            for rv in item_revs[:6]:
                out.append(f"  - [{rv.get('created_at', '')}] {rv.get('actor_name', '')} ({rv.get('change_kind', '')} / {rv.get('approval_status', '')}): {rv.get('reason') or '无备注'}")
        return "\n".join(out)

    if v == "revisions":
        revs = revisions or []
        if not revs:
            return "当前暂无计划修改记录。"
        out = ["### 近期计划变更留痕"]
        for rv in revs[:20]:
            out.append(
                f"- [{rv.get('created_at', '')}] `{rv.get('item_id', '')}` · {rv.get('actor_name', '')} · {rv.get('change_kind', '')} ({rv.get('approval_status', '')})：{rv.get('reason') or '无说明'}"
            )
        return "\n".join(out)

    if v == "backlog":
        if not backlog:
            return "待分配需求池当前为空。"
        out = [f"### 待分配需求池（共 {len(backlog)} 项）"]
        for idx, b in enumerate(backlog, 1):
            imp_lbl = IMPORTANCE_LABELS_ZH.get(normalize_importance(b.get("importance")), "常规")
            st_lbl = STATUS_LABELS_ZH.get(normalize_status(b.get("status"), bucket="backlog"), "待分配")
            out.append(
                f"- {idx}. `{b['id']}` [{st_lbl}|{imp_lbl}] {b.get('title', '')}（提出人：{b.get('created_by_name') or '用户'}）"
                + (f" — {b['description']}" if b.get("description") else "")
            )
        return "\n".join(out)

    out = [
        f"### 项目共享任务计划（已完成 {summ['done']}/{summ['total']} · 进行中 {summ['doing']} · 待分配需求池 {summ['backlog_count']} 项）"
    ]
    filter_who = (assignee or "").strip()
    for t_i, th in enumerate(themes, 1):
        l2_list = th.get("children") or []
        if filter_who:
            l2_list = [x for x in l2_list if str(x.get("assignee_name") or "").strip() == filter_who]
            if not l2_list and str(th.get("assignee_name") or "").strip() != filter_who:
                continue
        th_imp = IMPORTANCE_LABELS_ZH.get(normalize_importance(th.get("importance")), "常规")
        out.append(f"\n#### {t_i}. {th.get('title', '')} (`{th['id']}` · {th_imp} · {th['progress_done']}/{th['progress_total']})")
        for s_i, t in enumerate(l2_list, 1):
            st_lbl = STATUS_LABELS_ZH.get(normalize_status(t.get("status")), "待开始")
            imp_lbl = IMPORTANCE_LABELS_ZH.get(normalize_importance(t.get("importance")), "常规")
            pend = " [待群主确认变更]" if t.get("pending_change") else ""
            out.append(
                f"- **{t_i}.{s_i}** `{t['id']}` [{st_lbl}|{imp_lbl}] {t.get('title', '')}（制定：{t.get('created_by_name') or '-'} → 执行：{t.get('assignee_name') or '未指派'}）{pend}"
            )
            if t.get("criteria"):
                out.append(f"  - 验收：{t['criteria']}")
            deps_list = t.get("dependencies") or []
            if deps_list:
                dep_txt = "、".join(
                    f"`{d['id']}` {d['title']}({'已完成' if d['status'] == 'done' else '未完成'})"
                    for d in deps_list
                )
                out.append(f"  - 前置依赖：{dep_txt}（{'前置已就绪' if t.get('is_ready', True) else '等待前置完成'}）")
            if v != "summary":
                for sub_i, sub in enumerate(t.get("children") or [], 1):
                    sst = STATUS_LABELS_ZH.get(normalize_status(sub.get("status")), "待开始")
                    out.append(f"  - {t_i}.{s_i}.{sub_i} `{sub['id']}` [{sst}] {sub.get('title', '')}")

    if v in ("tree", "summary") and backlog:
        out.append(f"\n#### 待分配需求池（{len(backlog)} 项）")
        for b in backlog[:8]:
            imp_lbl = IMPORTANCE_LABELS_ZH.get(normalize_importance(b.get("importance")), "常规")
            out.append(f"- `{b['id']}` [{imp_lbl}] {b.get('title', '')}（提出：{b.get('created_by_name') or '用户'}）")
    return "\n".join(out)


def build_plan_card_payload(
    *,
    title: str,
    level: int = 2,
    mode: str = "plan",
    author: str = "",
    assignee: str = "",
    importance: str = "normal",
    summary: str = "",
    items: list[dict[str, Any]] | None = None,
    delta: dict[str, Any] | None = None,
    item_id: str = "",
    revision_id: str = "",
    approval_status: str = "auto_applied",
    collapsed: bool = True,
) -> dict[str, Any]:
    """Build a canonical `plan_card` frontend widget payload (default collapsed with L1/L2/L3 visual tiers)."""
    lvl = max(1, min(MAX_PLAN_DEPTH, int(level or 2)))
    imp = normalize_importance(importance)
    norm_mode = mode if mode in ("plan", "adjust", "backlog") else "plan"
    is_pending = approval_status == "pending_owner"
    clean_items: list[dict[str, Any]] = []
    for raw_it in (items or [])[:24]:
        if not isinstance(raw_it, dict):
            continue
        clean_items.append(
            {
                "id": str(raw_it.get("id") or ""),
                "title": str(raw_it.get("title") or "").strip(),
                "depth": max(1, min(MAX_PLAN_DEPTH, int(raw_it.get("depth") or lvl))),
                "status": normalize_status(raw_it.get("status"), bucket="backlog" if norm_mode == "backlog" else "plan"),
                "importance": normalize_importance(raw_it.get("importance"), default=imp),
                "assignee": str(raw_it.get("assignee") or raw_it.get("assignee_name") or "").strip(),
                "criteria": str(raw_it.get("criteria") or "").strip(),
            }
        )
    return {
        "card_kind": "plan_card",
        "status": "pending" if is_pending else "active",
        "collapsed": bool(collapsed),
        "level": lvl,
        "mode": norm_mode,
        "title": str(title or "任务计划").strip()[:120],
        "author": str(author or "").strip(),
        "assignee": str(assignee or "").strip(),
        "importance": imp,
        "summary": str(summary or "").strip()[:280],
        "items": clean_items,
        "delta": delta if isinstance(delta, dict) else None,
        "item_id": str(item_id or "").strip(),
        "revision_id": str(revision_id or "").strip(),
        "approval_status": approval_status,
    }
