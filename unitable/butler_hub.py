"""Global Butler Cross-Group Inspection, Group-Owner Communication & Scheme C Background Event Dispatcher (`S17-v0.1`)."""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import time
import uuid
from typing import Any

from .db import UniTableDB, now_hm, now_iso

MAX_CROSS_GROUP_TURNS = 2

SOURCE_CHANNEL_LABELS_ZH = {
    "wechat": "来自微信",
    "wechat_openclaw": "来自微信",
    "desktop": "来自全局管家",
    "butler": "来自全局管家",
    "system": "系统触发",
}

INTENT_LABELS_ZH = {
    "relay": "全局管家转达",
    "query": "全局管家询问",
    "confirm": "全局管家确认",
    "sync": "全局管家跨群同步",
}

# Scheme C: Thin deterministic background event -> concise task brief registry (`S17-v0.1` Ch 2.4)
BUTLER_EVENT_BRIEFS: dict[str, dict[str, str]] = {
    "owner_contact_escalation": {
        "title": "协作群主联系请求把关",
        "brief": (
            "有一条协作群主发起的「联系用户」请求，因用户关闭了群主直联权限被系统转交给你把关。\n"
            "请根据下面提供的客观信息（用户所在时区与当前时间、是否处于免打扰时段、近 1 小时已发送通知数、用户个人偏好摘要，以及该群发来的具体内容），"
            "判断是否需要现在联系用户，还是先收入下一次汇总简报。\n"
            "判断原则：\n"
            "1. 若事项会卡住重要推进、且未在免打扰时段或明显值得用户及时拍板，选 `notify_now` 并把发给用户的中文摘要整理成不超过 3 句的平实话。\n"
            "2. 若只是常规进展、非紧急确认、处于用户休息/免打扰时段或近期提醒已较多，选 `defer_to_digest`。\n"
            "只输出一个 JSON 对象，不要输出多余铺垫："
        ),
        "output_schema": '{"decision":"notify_now"|"defer_to_digest","summary_text":"给用户看的简短平实中文摘要","reason":"一句话判断依据"}',
    },
    "scheduled_progress_digest": {
        "title": "定时跨群进展简报",
        "brief": (
            "请根据各协作组自上次简报以来的里程碑进展与免打扰期间暂存的事项，整理一份一屏能看完的平实中文简报。"
            "按协作组分条写清：当前进度、已产出的核心成果、以及是否有需要用户拍板的事项（附全局短编号）。"
            "如果没有任何新进展或积压事项，返回 `{\"decision\":\"skip\"}`。"
        ),
        "output_schema": '{"decision":"send_digest"|"skip","title":"简报标题","summary_text":"简报正文","reason":"依据"}',
    },
    "memory_dream_consolidation": {
        "title": "定期空闲整理全局记忆与项目百科（S14 预留）",
        "brief": (
            "请检查待整理收件箱中的新观察记录与现有全局用户画像，仅保留跨项目长期有效的习惯与边界，跳过一次性任务细节。"
            "若有需要写入全局画像的条目，生成统一确认卡建议；无新内容则静默结束。"
        ),
        "output_schema": '{"decision":"propose_confirm"|"skip","items":[],"reason":"依据"}',
    },
    "model_profile_eval_review": {
        "title": "模型评测档案与分任务偏好定时评估（S15 预留）",
        "brief": (
            "请结合近期各模型在真实任务中的细微反馈与外部评测变动，评估是否需要建议用户调整常用模型偏好或专属优化提示词。"
            "仅在信号明确时提出统一记忆类确认请求；无明显变化则静默跳过。"
        ),
        "output_schema": '{"decision":"propose_confirm"|"skip","summary_text":"","reason":"依据"}',
    },
    "cross_group_write_conflict": {
        "title": "跨群同目录写入冲突协调",
        "brief": (
            "系统检测到两个及以上活跃协作组指向同一个项目文件夹且存在并行改写风险。"
            "请用两句平实中文说明涉及哪几个协作组、可能冲突的文件或目录，以及建议暂停哪一组等待合并。"
        ),
        "output_schema": '{"decision":"notify_now","summary_text":"冲突说明与建议","reason":"跨群同目录写入冲突"}',
    },
    "permission_blocked_escalation": {
        "title": "协作组成员权限受阻上报",
        "brief": (
            "某协作组成员在执行任务时因权限不足被平台底层拦截。系统已准备权限调整确认卡交由用户决定是否临时放开或长期生效。"
            "请用两句平实中文说明哪一组哪位成员、缺什么权限、为什么要调整。"
        ),
        "output_schema": '{"decision":"notify_now","summary_text":"简明权限申请说明","reason":"权限不足被平台拦截"}',
    },
}


def register_butler_event_brief(event_type: str, *, title: str, brief: str, output_schema: str) -> None:
    """Register a new deterministic background event brief without modifying Global Butler's foreground prompt."""
    key = str(event_type or "").strip()
    if not key:
        raise ValueError("event_type 不能为空")
    BUTLER_EVENT_BRIEFS[key] = {
        "title": str(title or key),
        "brief": str(brief or ""),
        "output_schema": str(output_schema or "{}"),
    }


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    txt = (raw_text or "").strip()
    if not txt:
        return None
    # Strip markdown code fence if present
    m_fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, flags=re.IGNORECASE)
    if m_fence:
        txt = m_fence.group(1).strip()
    try:
        parsed = json.loads(txt)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    # Fallback: locate outermost {...}
    start = txt.find("{")
    end = txt.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(txt[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return None


class ButlerHub:
    """Cross-group read-only inspector, transparent group-owner messenger & Scheme C background event engine."""

    def __init__(self, db: UniTableDB, orch: Any = None, user_comm: Any = None):
        self.db = db
        self._orch = orch
        self._user_comm = user_comm
        self._exchange_turn_counts: dict[str, int] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def attach_runtime(self, *, orch: Any = None, user_comm: Any = None) -> None:
        if orch is not None:
            self._orch = orch
        if user_comm is not None:
            self._user_comm = user_comm

    # -------------------- Layer 1: Thin Cross-Group Overview (Read-Only) --------------------
    def get_groups_overview(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        groups = self.db.list_groups(include_archived=include_archived)
        active_codes = self.db.list_active_short_code_notifications()
        codes_by_gid: dict[str, list[str]] = {}
        for n in active_codes:
            gid_n = str(n.get("group_id") or "")
            if gid_n and n.get("short_code"):
                codes_by_gid.setdefault(gid_n, []).append(str(n["short_code"]))

        rows: list[dict[str, Any]] = []
        for g in groups:
            gid = g["id"]
            plan = g.get("plan") or []
            total_steps = len(plan)
            done_steps = sum(1 for st in plan if isinstance(st, dict) and st.get("status") == "done")
            members = g.get("members") or []
            owner = next((m for m in members if m.get("is_owner")), members[0] if members else None)
            running_cnt = sum(1 for m in members if m.get("state") in ("running", "waiting_write", "waiting_approval"))
            msgs = self.db.list_messages(gid)
            pending_cards = sum(
                1 for m in msgs if isinstance(m.get("card"), dict) and m["card"].get("status") == "pending"
            )
            pa_list = list(g.get("pending_approvals") or [])
            if not pa_list and g.get("pending_approval"):
                pa_list = [g["pending_approval"]]
            pending_total = pending_cards + len(pa_list)
            short_prefix = self._user_comm.get_group_short_prefix(gid) if self._user_comm else ""
            rows.append(
                {
                    "group_id": gid,
                    "name": g.get("name") or "",
                    "goal": (g.get("goal") or "")[:120],
                    "short_prefix": short_prefix,
                    "folder_path": g.get("folder_path") or "",
                    "progress": f"{done_steps}/{total_steps}" if total_steps else "0/0",
                    "done_steps": done_steps,
                    "total_steps": total_steps,
                    "status_text": g.get("status_text") or "空闲",
                    "dot_state": g.get("dot_state") or "idle",
                    "all_paused": bool(g.get("all_paused")),
                    "owner_name": (owner or {}).get("name") or "",
                    "owner_state": (owner or {}).get("state") or "idle",
                    "member_count": len(members),
                    "running_count": running_cnt,
                    "pending_count": pending_total,
                    "active_short_codes": codes_by_gid.get(gid, [])[:6],
                    "last_msg_no": int(msgs[-1]["msg_no"]) if msgs else 0,
                    "updated_at": g.get("last_active_at") or 0,
                }
            )
        return rows

    def format_groups_overview_markdown(self) -> str:
        """Ultra-compact Layer-1 summary table for Global Butler prompt (keeps core prompt thin)."""
        rows = self.get_groups_overview(include_archived=False)
        if not rows:
            return "- (当前暂无活跃协作组)"
        lines = ["| 协作组 | ID | 进度 | 当前状态 | 运行中成员 | 待你处理(短编号) | 项目目录 |", "| :--- | :--- | :---: | :--- | :---: | :--- | :--- |"]
        for r in rows[:20]:
            codes_s = ",".join(r["active_short_codes"]) if r["active_short_codes"] else "-"
            pend_s = f"{r['pending_count']} ({codes_s})" if r["pending_count"] else "0"
            folder_short = pathlib.Path(r["folder_path"]).name if r["folder_path"] else "-"
            lines.append(
                f"| {r['name']} | `{r['group_id']}` | {r['progress']} | {r['status_text']} | {r['running_count']} | {pend_s} | `{folder_short}` |"
            )
        return "\n".join(lines)

    def resolve_group(self, query: str) -> dict[str, Any]:
        """Resolve a group by ID, exact name, or unambiguous fuzzy substring (flags ambiguity clearly)."""
        q = str(query or "").strip()
        if not q:
            return {"status": "not_found", "group": None, "candidates": []}
        groups = self.db.list_groups(include_archived=False)
        # 1. Exact ID match
        for g in groups:
            if g["id"] == q:
                return {"status": "ok", "group": g, "candidates": [g]}
        # 2. Exact name match (case-insensitive)
        ql = q.lower()
        exact = [g for g in groups if str(g.get("name") or "").strip().lower() == ql]
        if len(exact) == 1:
            return {"status": "ok", "group": exact[0], "candidates": exact}
        # 3. Substring match
        hits = [g for g in groups if ql in str(g.get("name") or "").lower() or ql in str(g.get("goal") or "").lower()]
        if len(hits) == 1:
            return {"status": "ok", "group": hits[0], "candidates": hits}
        if len(hits) > 1:
            return {"status": "ambiguous", "group": None, "candidates": hits}
        return {"status": "not_found", "group": None, "candidates": []}

    # -------------------- Layer 2: On-Demand Group Detail (Read-Only, Zero Waking) --------------------
    def inspect_group_detail(self, group_id_or_name: str) -> dict[str, Any]:
        res = self.resolve_group(group_id_or_name)
        if res["status"] == "not_found":
            return {"ok": False, "status": "not_found", "error": f"未找到匹配的活跃协作组：{group_id_or_name}"}
        if res["status"] == "ambiguous":
            cands = [{"group_id": g["id"], "name": g["name"]} for g in res["candidates"]]
            return {"ok": False, "status": "ambiguous", "candidates": cands, "error": "匹配到多个相近协作组，请先向用户确认具体是哪一个。"}

        grp = res["group"]
        gid = grp["id"]
        msgs = self.db.list_messages(gid)
        active_notifs = self.db.list_user_notifications(group_id=gid, limit=30)
        code_by_ref = {
            str(n.get("ref_id") or ""): str(n.get("short_code") or "")
            for n in active_notifs
            if n.get("status") in ("sent", "pending_relay", "rerouted_butler", "deferred_digest") and n.get("ref_id")
        }

        pending_cards: list[dict[str, Any]] = []
        for m in msgs:
            c = m.get("card")
            if isinstance(c, dict) and c.get("status") == "pending":
                pending_cards.append(
                    {
                        "message_id": m["id"],
                        "msg_no": m["msg_no"],
                        "short_code": code_by_ref.get(m["id"], ""),
                        "card_kind": c.get("card_kind") or "",
                        "title": c.get("title") or c.get("question") or "待确认卡片",
                        "sender_name": m.get("sender_name") or "",
                        "options": [
                            str(o.get("label") or o.get("title") or o.get("id") or "")
                            for o in (c.get("options") or c.get("columns") or [])[:6]
                        ],
                    }
                )

        pa_list = list(grp.get("pending_approvals") or [])
        if not pa_list and grp.get("pending_approval"):
            pa_list = [grp["pending_approval"]]
        pending_approvals = [
            {
                "approval_id": str(pa.get("id") or ""),
                "short_code": code_by_ref.get(str(pa.get("id") or ""), ""),
                "member_name": str(pa.get("member_name") or ""),
                "command": str(pa.get("command") or pa.get("summary") or "")[:180],
            }
            for pa in pa_list
            if isinstance(pa, dict)
        ]

        plan_steps = [
            {
                "index": idx + 1,
                "title": str(st.get("title") or ""),
                "owner": str(st.get("owner") or ""),
                "status": str(st.get("status") or "pending"),
                "evidence": str(st.get("evidence") or "")[:180],
            }
            for idx, st in enumerate(grp.get("plan") or [])
            if isinstance(st, dict)
        ]

        members_summary = [
            {
                "member_id": m["id"],
                "name": m["name"],
                "role_title": m.get("role_title") or "",
                "is_owner": bool(m.get("is_owner")),
                "state": m.get("state") or "idle",
                "action_text": m.get("action_text") or "空闲",
                "perm": m.get("perm") or "read",
                "direct_user_contact_scope": m.get("direct_user_contact_scope") or "none",
            }
            for m in (grp.get("members") or [])
        ]

        deliverables = [
            {
                "path": str(d.get("path") or d.get("rel_path") or ""),
                "title": str(d.get("title") or d.get("summary") or ""),
                "trust": str(d.get("trust") or d.get("status") or ""),
            }
            for d in (grp.get("deliverables") or [])[:20]
            if isinstance(d, dict)
        ]

        # Read S14 project wiki index if present (read-only, strictly inside group folder_path; case-safe on Linux)
        wiki_index_excerpt = ""
        folder = str(grp.get("folder_path") or "").strip()
        if folder:
            wiki_base = pathlib.Path(folder).expanduser() / ".unitable" / "wiki"
            for idx_name in ("INDEX.md", "index.md"):
                wiki_idx = wiki_base / idx_name
                if wiki_idx.exists() and wiki_idx.is_file():
                    try:
                        wiki_index_excerpt = wiki_idx.read_text(encoding="utf-8", errors="replace").strip()[:2400]
                    except Exception:
                        wiki_index_excerpt = ""
                    break

        recent_tail = [
            {
                "msg_no": m["msg_no"],
                "sender_name": m.get("sender_name") or "",
                "kind": m.get("kind") or "chat",
                "snippet": (m.get("text") or "").strip()[:180],
                "time_str": m.get("time_str") or "",
            }
            for m in msgs[-6:]
        ]

        ext_mgr = getattr(self._orch, "external_tools", None) if self._orch else None
        wechat_authorized = bool(ext_mgr and ext_mgr.is_scope_authorized(gid))

        return {
            "ok": True,
            "status": "ok",
            "group_id": gid,
            "name": grp.get("name") or "",
            "goal": grp.get("goal") or "",
            "folder_path": folder,
            "status_text": grp.get("status_text") or "",
            "all_paused": bool(grp.get("all_paused")),
            "owner_direct_contact_override": grp.get("owner_direct_contact_override") or "inherit",
            "wechat_authorized": wechat_authorized,
            "plan": plan_steps,
            "members": members_summary,
            "pending_cards": pending_cards,
            "pending_approvals": pending_approvals,
            "deliverables": deliverables,
            "wiki_index_excerpt": wiki_index_excerpt,
            "recent_messages_tail": recent_tail,
            "total_messages": len(msgs),
        }

    # -------------------- Layer 3: On-Demand Targeted Message Excerpts (Read-Only) --------------------
    def read_group_messages(
        self,
        group_id_or_name: str,
        *,
        msg_start: int | None = None,
        msg_end: int | None = None,
        keyword: str = "",
        limit: int = 20,
    ) -> dict[str, Any]:
        res = self.resolve_group(group_id_or_name)
        if res["status"] != "ok":
            return {"ok": False, "status": res["status"], "error": f"无法定位协作组：{group_id_or_name}"}
        grp = res["group"]
        msgs = self.db.list_messages(grp["id"])
        lim = max(1, min(40, int(limit or 20)))
        kw = (keyword or "").strip().lower()

        filtered: list[dict[str, Any]] = []
        for m in msgs:
            mno = int(m.get("msg_no") or 0)
            if msg_start is not None and mno < int(msg_start):
                continue
            if msg_end is not None and mno > int(msg_end):
                continue
            txt = str(m.get("text") or "")
            if kw and kw not in txt.lower() and kw not in str(m.get("sender_name") or "").lower():
                continue
            filtered.append(
                {
                    "msg_no": mno,
                    "sender_name": m.get("sender_name") or "",
                    "sender_role": m.get("sender_role") or "",
                    "kind": m.get("kind") or "chat",
                    "time_str": m.get("time_str") or "",
                    "text": txt[:600],
                }
            )
        if msg_start is None and msg_end is None and not kw:
            filtered = filtered[-lim:]
        else:
            filtered = filtered[:lim]
        return {
            "ok": True,
            "group_id": grp["id"],
            "group_name": grp["name"],
            "count": len(filtered),
            "messages": filtered,
        }

    def build_butler_readonly_snapshot(self) -> dict[str, Any]:
        """Build offline read-only snapshot written into `_butler/.unitable/toolkit/butler_snapshot.json` for `unitable-tool`."""
        overview = self.get_groups_overview(include_archived=False)
        details: dict[str, Any] = {}
        messages_by_gid: dict[str, list[dict[str, Any]]] = {}
        for row in overview[:25]:
            gid = row["group_id"]
            det = self.inspect_group_detail(gid)
            if det.get("ok"):
                details[gid] = det
            m_res = self.read_group_messages(gid, limit=40)
            if m_res.get("ok"):
                messages_by_gid[gid] = m_res.get("messages") or []
        return {
            "generated_at": now_iso(),
            "overview": overview,
            "details": details,
            "messages_by_gid": messages_by_gid,
        }

    # -------------------- Transparent Cross-Group Communication with Group Owners --------------------
    async def send_message_to_group_owner(
        self,
        *,
        group_id_or_name: str,
        text: str,
        intent: str = "relay",
        source_channel: str = "butler",
        exchange_id: str = "",
        turn_index: int | None = None,
        wait_for_reply: bool = False,
        wait_timeout_sec: float = 30.0,
    ) -> dict[str, Any]:
        """Send a query, confirmation, or relayed user instruction to a Group Owner with mandatory group-visible audit trail."""
        clean_txt = str(text or "").strip()
        if not clean_txt:
            return {"ok": False, "status": "invalid", "error": "发给群主的消息内容不能为空"}

        res = self.resolve_group(group_id_or_name)
        if res["status"] == "not_found":
            return {"ok": False, "status": "not_found", "error": f"未找到名为「{group_id_or_name}」的活跃协作组"}
        if res["status"] == "ambiguous":
            cands = [g["name"] for g in res["candidates"]]
            return {
                "ok": False,
                "status": "ambiguous",
                "candidates": [{"group_id": g["id"], "name": g["name"]} for g in res["candidates"]],
                "error": f"找到多个相近协作组（{'、'.join(cands)}），请先向用户确认具体发给哪一个。",
            }

        grp = res["group"]
        gid = grp["id"]
        members = grp.get("members") or []
        owner = next((m for m in members if m.get("is_owner")), members[0] if members else None)
        if not owner:
            return {"ok": False, "status": "no_owner", "error": f"协作组「{grp['name']}」没有可用群主"}

        ex_id = (exchange_id or "").strip() or f"bx-{uuid.uuid4().hex[:8]}"
        prev_turns = self._exchange_turn_counts.get(ex_id, 0)
        eff_turn = max(prev_turns + 1, int(turn_index or 1))
        if eff_turn > MAX_CROSS_GROUP_TURNS:
            return {
                "ok": False,
                "status": "max_turns_reached",
                "exchange_id": ex_id,
                "turn_index": eff_turn,
                "error": f"本次跨群沟通已达到最多 {MAX_CROSS_GROUP_TURNS} 轮来回上限，已自动停止继续追问；请直接把目前情况与选项整理回报给用户。",
            }
        self._exchange_turn_counts[ex_id] = eff_turn

        intent_l = str(intent or "relay").strip().lower()
        intent_lbl = INTENT_LABELS_ZH.get(intent_l, "全局管家转达")
        src_lbl = SOURCE_CHANNEL_LABELS_ZH.get(str(source_channel or "butler").lower(), "来自全局管家")
        badge_role = f"{intent_lbl} · {src_lbl}"

        # 1. Always leave a visible transparent record in target group chat (`S17-v0.1` Ch 2.2)
        fresh_owner = self.db.get_member(owner["id"]) or owner
        sw = self.db.get_software(fresh_owner["sw_id"])
        existing_owner_task = (
            getattr(self._orch, "_member_tasks", {}).get(fresh_owner["id"]) if self._orch else None
        )
        is_busy = (
            fresh_owner.get("state") in ("running", "waiting_write", "waiting_approval")
            or (existing_owner_task is not None and not existing_owner_task.done())
            or (bool(self._orch) and gid in getattr(self._orch, "_onboarding_groups", set()))
        )
        is_paused = fresh_owner.get("state") == "paused" or bool(grp.get("all_paused"))
        is_offline = not sw or sw.get("status") != "connected"

        if is_offline:
            deliv_status, deliv_label = "disconnected_queued", f"{fresh_owner['name']} 未连接，连上后送达"
        elif is_paused:
            deliv_status, deliv_label = "paused_queued", f"{fresh_owner['name']} 已暂停，恢复后送达"
        elif is_busy:
            deliv_status, deliv_label = "queued", f"等群主 {fresh_owner['name']} 本轮结束后送达"
        else:
            deliv_status, deliv_label = "delivered", f"已送达群主 {fresh_owner['name']}"

        relay_msg = self.db.add_message(
            {
                "group_id": gid,
                "sender_id": "butler",
                "sender_name": "全局管家",
                "sender_role": badge_role,
                "kind": "chat",
                "text": clean_txt,
                "delivery": {
                    fresh_owner["name"]: {
                        "member_id": fresh_owner["id"],
                        "status": deliv_status,
                        "label": deliv_label,
                    }
                },
                "exec_meta": {
                    "butler_relay": True,
                    "source_channel": source_channel,
                    "source_label": src_lbl,
                    "intent": intent_l,
                    "intent_label": intent_lbl,
                    "exchange_id": ex_id,
                    "turn_index": eff_turn,
                },
            }
        )
        if self._orch:
            self._orch._append_and_emit_message(grp, relay_msg)

        # 2. If owner is busy / paused / offline, queue cleanly without forcibly interrupting!
        if is_busy or is_paused or is_offline:
            q_list = list(fresh_owner.get("queue") or [])
            q_item = {
                "id": f"q-{uuid.uuid4().hex[:8]}",
                "user_msg_id": relay_msg["id"],
                "msg_no": relay_msg["msg_no"],
                "text": f"[{badge_role}] {clean_txt}",
                "quote": None,
                "forwarded_msg_nos": [],
                "queued_at": time.time(),
                "time_str": now_hm(),
                "from_butler": True,
                "exchange_id": ex_id,
            }
            q_list.append(q_item)
            self.db.update_member(fresh_owner["id"], {"queue": q_list})
            if self._orch:
                self._orch.recompute_group_status(gid)
            receipt = f"消息已在「{grp['name']}」#{relay_msg['msg_no']} 留痕；{deliv_label}。"
            return {
                "ok": True,
                "status": "queued",
                "group_id": gid,
                "group_name": grp["name"],
                "owner_name": fresh_owner["name"],
                "msg_no": relay_msg["msg_no"],
                "exchange_id": ex_id,
                "turn_index": eff_turn,
                "receipt": receipt,
            }

        # 3. Owner is idle & connected -> dispatch turn directly via orchestrator
        before_nos = {int(m.get("msg_no") or 0) for m in self.db.list_messages(gid)}
        if self._orch:
            self._orch.recompute_group_status(gid)
            owner_prompt_text = f"[{badge_role} · 第 {eff_turn}/{MAX_CROSS_GROUP_TURNS} 轮]\n{clean_txt}"
            task = asyncio.create_task(
                self._orch._run_member_turn_pipeline(
                    group_id=gid,
                    member_id=fresh_owner["id"],
                    user_msg_ids=[relay_msg["id"]],
                    direct_texts=[owner_prompt_text],
                    quote_obj=None,
                    annotations=[],
                    attached_files=[],
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=True,
                )
            )
            self._orch._member_tasks[fresh_owner["id"]] = task
            owner_reply_text = ""
            if wait_for_reply:
                deadline = time.time() + max(2.0, float(wait_timeout_sec))
                while time.time() < deadline:
                    if task.done():
                        break
                    await asyncio.sleep(0.25)
                cur_msgs = self.db.list_messages(gid)
                replies = [
                    m
                    for m in cur_msgs
                    if int(m.get("msg_no") or 0) not in before_nos
                    and m.get("sender_id") == fresh_owner["id"]
                    and (m.get("text") or "").strip()
                ]
                if replies:
                    owner_reply_text = str(replies[-1].get("text") or "").strip()
            return {
                "ok": True,
                "status": "dispatched",
                "group_id": gid,
                "group_name": grp["name"],
                "owner_name": fresh_owner["name"],
                "msg_no": relay_msg["msg_no"],
                "exchange_id": ex_id,
                "turn_index": eff_turn,
                "owner_reply": owner_reply_text,
                "receipt": (
                    f"已转达「{grp['name']}」群主 {fresh_owner['name']}（#{relay_msg['msg_no']}），群主回复：{owner_reply_text[:200]}"
                    if owner_reply_text
                    else f"已在「{grp['name']}」#{relay_msg['msg_no']} 留痕并转达给群主 {fresh_owner['name']} 处理。"
                ),
            }

        return {
            "ok": True,
            "status": "recorded_only",
            "group_id": gid,
            "group_name": grp["name"],
            "owner_name": fresh_owner["name"],
            "msg_no": relay_msg["msg_no"],
            "exchange_id": ex_id,
            "turn_index": eff_turn,
            "receipt": f"已在「{grp['name']}」#{relay_msg['msg_no']} 记录转达消息。",
        }

    # -------------------- Scheme C: Isolated Background Event Dispatcher --------------------
    def schedule_background_event(
        self,
        event_type: str,
        snapshot: dict[str, Any],
        *,
        group_id: str = "",
    ) -> str:
        """Enqueue a Scheme C background event without blocking the caller or polluting foreground chat."""
        run_rec = self.db.add_butler_event_run(
            {
                "event_type": event_type,
                "group_id": group_id,
                "input_snapshot": snapshot,
                "status": "queued",
            }
        )
        run_id = run_rec["id"]
        try:
            loop = asyncio.get_running_loop()
            t = loop.create_task(self.execute_background_event(run_id))
            self._bg_tasks.add(t)
            t.add_done_callback(self._bg_tasks.discard)
        except RuntimeError:
            pass
        return run_id

    def _deterministic_escalation_fallback(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        """Safe deterministic fallback when no LLM is connected or model output cannot be parsed."""
        in_dnd = bool(snapshot.get("in_dnd"))
        tier = str(snapshot.get("tier") or "L2").upper()
        title = str(snapshot.get("title") or "待处理事项")
        body = str(snapshot.get("body") or "")
        if in_dnd and tier != "L1":
            return {
                "decision": "defer_to_digest",
                "summary_text": f"{title}：{body[:120]}",
                "reason": "当前处于免打扰时段，管家已暂存待免打扰结束后汇总通知",
            }
        if tier == "L3":
            return {
                "decision": "defer_to_digest",
                "summary_text": f"{title}：{body[:120]}",
                "reason": "属于阶段进展，已收入下一次汇总简报",
            }
        return {
            "decision": "notify_now",
            "summary_text": f"{title}：{body[:160]}" if body and body != title else title,
            "reason": "当前非免打扰时段且事项需要用户确认，已放行通知",
        }

    async def execute_background_event(self, run_id: str) -> dict[str, Any]:
        """Run one Scheme C background event in an isolated session (never touches foreground `butler_messages`)."""
        run_rec = self.db.get_butler_event_run(run_id)
        if not run_rec:
            return {"ok": False, "error": "未找到后台事件记录"}
        event_type = str(run_rec.get("event_type") or "")
        spec = BUTLER_EVENT_BRIEFS.get(event_type)
        if not spec:
            self.db.update_butler_event_run(
                run_id,
                {"status": "failed", "error_text": f"未注册的后台事件类型：{event_type}", "finished_at": now_iso()},
            )
            return {"ok": False, "error": f"未注册的后台事件类型：{event_type}"}

        self.db.update_butler_event_run(run_id, {"status": "running"})
        snapshot = dict(run_rec.get("input_snapshot") or {})
        prefs = self.db.get_current_preferences()
        pref_sum = str(prefs.get("summary_text") or "").strip()[:800]

        prompt = (
            f"[后台独立事件 · {spec['title']}]\n"
            f"{spec['brief']}\n"
            f"输出格式要求：{spec['output_schema']}\n\n"
            f"[用户个人偏好摘要]\n{pref_sum or '（暂无）'}\n\n"
            f"[客观运行快照]\n{json.dumps(snapshot, ensure_ascii=False, indent=2)}"
        )

        decision_obj: dict[str, Any] | None = None
        err_note = ""
        if self._orch and hasattr(self._orch, "run_butler_background_prompt"):
            try:
                bg_res = await self._orch.run_butler_background_prompt(
                    event_type=event_type,
                    prompt=prompt,
                )
                if bg_res and bg_res.get("ok") and bg_res.get("text"):
                    decision_obj = _extract_json_object(str(bg_res["text"]))
                elif bg_res and bg_res.get("error"):
                    err_note = str(bg_res.get("error") or "")
            except Exception as exc:
                err_note = str(exc)

        if not decision_obj:
            if event_type == "owner_contact_escalation":
                decision_obj = self._deterministic_escalation_fallback(snapshot)
            else:
                decision_obj = {"decision": "skip", "reason": err_note or "无可用模型响应，已安全跳过"}

        # Apply action for `owner_contact_escalation`
        action_result: dict[str, Any] = {}
        if event_type == "owner_contact_escalation" and self._user_comm:
            dec = str(decision_obj.get("decision") or "defer_to_digest").strip().lower()
            reason = str(decision_obj.get("reason") or "全局管家已评估").strip()
            summary_text = str(decision_obj.get("summary_text") or snapshot.get("body") or "").strip()
            notif_id = str(snapshot.get("notification_id") or "")
            if dec == "notify_now":
                action_result = await self._user_comm.dispatch_notification(
                    caller_role="butler",
                    caller_id="butler",
                    caller_name="全局管家",
                    group_id=str(snapshot.get("group_id") or ""),
                    group_name=str(snapshot.get("group_name") or ""),
                    tier=str(snapshot.get("tier") or "L2"),
                    l1_subtype=str(snapshot.get("l1_subtype") or ""),
                    title=str(snapshot.get("title") or "协作组事项提醒"),
                    body=summary_text or str(snapshot.get("body") or ""),
                    action_type=str(snapshot.get("action_type") or "confirm"),
                    options=list(snapshot.get("options") or []),
                    ref_kind=str(snapshot.get("ref_kind") or ""),
                    ref_id=str(snapshot.get("ref_id") or ""),
                    existing_notif_id=notif_id,
                    butler_reason=f"管家判断立即通知：{reason}",
                )
            else:
                if notif_id:
                    prev = self.db.get_user_notification(notif_id) or {}
                    log = list(prev.get("delivery_log") or [])
                    log.append({"channel": "butler_decision", "status": "deferred", "detail": f"管家决定收入下次简报：{reason}", "at": now_iso()})
                    self.db.update_user_notification(
                        notif_id,
                        {"status": "deferred_digest", "butler_reason": f"管家判断暂存简报：{reason}", "delivery_log": log},
                    )
                    self._user_comm._emit_updated()
                action_result = {"ok": True, "status": "deferred_digest", "reason": reason}

        self.db.update_butler_event_run(
            run_id,
            {
                "decision": decision_obj,
                "status": "done",
                "error_text": err_note,
                "finished_at": now_iso(),
            },
        )
        return {"ok": True, "run_id": run_id, "decision": decision_obj, "action_result": action_result}
