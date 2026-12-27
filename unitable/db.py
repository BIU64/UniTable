"""SQLite WAL Persistence Layer for UniTable V5.0 (Branch C)."""

from __future__ import annotations

import glob
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from datetime import datetime
from typing import Any

from .asset_registry import BUILTIN_MEMBER_TEMPLATES
from .memory_engine import (
    DEFAULT_DREAM_SETTINGS,
    enforce_locked_forbidden_rules,
    normalize_global_profile_sections,
    render_global_profile_index_md,
    sync_global_memory_files,
)

# ==============================================================================
# Default Personal Preferences (`S11-v1.0` #33) & Butler Welcome (`S11-v1.0` #34)
# ==============================================================================

DEFAULT_PREF_V1_ZH: dict[str, Any] = {
    "fixed_rules": [
        "全程使用平实直白的日常中文沟通，不自造四字概念词、行业黑话或夸大宣传词，统一写 Token。",
        "写代码和改文件前先说清楚验收标准，不随便引入多余的第三方重型依赖。",
        "涉及删除文件、推送远端代码或修改系统环境的操作，先征得我同意再动手。",
    ],
    "topics": [
        {
            "id": "topic-code",
            "title": "代码与工程习惯",
            "content": "偏好结构清晰、模块拆分干净、改动范围克制且兼容存量数据的实现；改完关键逻辑后主动补轻量可重复运行的自动化验证。",
        },
        {
            "id": "topic-doc",
            "title": "文档与方案表达",
            "content": "产品说明只讲用户点哪里、看到什么变化、得到什么结果；数据表字段、接口参数与命令行细节单独放进技术附录。",
        },
    ],
    "summary_text": (
        "1. 沟通与文档一律用平实中文，不用黑话、虚衔与夸大词（统一写 Token）；"
        "2. 动手改文件前先对齐验收标准，不随便加多余依赖；"
        "3. 删文件、推送远端或改系统环境先问再做。"
    ),
}

DEFAULT_PREF_V1_EN: dict[str, Any] = {
    "fixed_rules_en": [
        "Communicate and write all user-facing copy in plain everyday Chinese—no invented four-character buzzwords, pompous role titles, or exaggerated claims, and always write \"Token\" instead of \"字元\".",
        "State clear acceptance criteria before modifying code or files, and avoid adding unnecessary heavy third-party dependencies.",
        "Ask for explicit user approval before deleting files, pushing to remote repositories, or changing system environments.",
    ],
    "topics_en": [
        {
            "id": "topic-code",
            "title": "Code & Engineering Habits",
            "content": "Prefer clean, modular structure with minimal focused diffs and backwards-compatible schema changes; add lightweight repeatable automated checks after changing core logic.",
        },
        {
            "id": "topic-doc",
            "title": "Documentation & Product Writing",
            "content": "Product explanations describe only where the user clicks, what changes on screen, and what outcome they get; place database fields, API parameters, and CLI flags in a separate technical appendix.",
        },
    ],
    "summary_text_en": (
        "1. Reply and write user-facing docs/UI copy in plain everyday Chinese—no invented buzzwords, pompous titles, or exaggerated claims (always write \"Token\", never \"字元\").\n"
        "2. Align acceptance criteria before editing files and avoid unnecessary heavy third-party dependencies.\n"
        "3. Ask before deleting files, pushing remotes, or changing system environments."
    ),
}

_LEGACY_PREF_V1_SUMMARY = (
    "1. 沟通与文档一律用平实中文，不用黑话与夸大词；"
    "2. 动手改文件前先对齐验收标准，保持实现简洁无冗余依赖；"
    "3. 危险操作先问再做。"
)

DEFAULT_BUTLER_WELCOME_TEXT = (
    "你好！我是常驻在左上角的 UniTable **全局管家**。\n\n"
    "你可以直接用日常大白话告诉我接下来想做什么：如果是简单问答、查一处资料或单文件小改动，"
    "我会直接帮你解答，或安排 1 位合适的本机 AI 成员直接办完，不用专门建群折腾；"
    "如果是复杂多步任务或需要多角度对比方案，我会先帮你理清主目标，再推荐精简阵容，你点确认就能一键建群开工。\n\n"
    "你在协作中流露出的长期习惯，我也会整理成确认卡请你过目，**经你同意后**才会写进《我的个人偏好》。"
)

DEFAULT_BUTLER_WELCOME_TEXT_EN = (
    "Hello! I am the **Global Butler** in UniTable.\n\n"
    "Tell me in plain language what you want to get done: for quick questions, lookups, or single-file edits, "
    "I can answer directly or hand it off to one local AI member right away without spinning up a full group. "
    "For multi-step projects or side-by-side design comparisons, I will help clarify the goal and suggest a lean lineup you can start with one click.\n\n"
    "Any long-term preferences you mention will only be saved to **My Preferences** after you review and confirm a suggestion card."
)

_LEGACY_BUTLER_WELCOME_SNIPPET = "推荐合适的本机 AI 成员阵容，你点一下确认就能建群开工。"

_LEGACY_DUPLICATE_ROLE_PROMPTS: dict[str, str] = {
    "tpl-role-backend": "负责核心业务逻辑与接口代码编写，动手前说明修改文件范围与验收条件，保持代码干净可读。",
    "tpl-role-frontend": "负责前端界面结构、样式与交互细节实现，严格对齐产品设计稿，保证无报错与操作顺手。",
    "tpl-role-reviewer": "只读审阅其他成员产出的方案或代码，专门挑出边界遗漏、潜在冲突或与主目标不一致的地方，不直接改别人的文件。",
    "tpl-role-researcher": "负责查阅现有文件与背景资料，提炼事实依据与优缺点对比，用平实中文输出结构清楚的结论。",
}

_LEGACY_BUILTIN_PROMPTS: dict[str, str] = {
    "tpl-owner-dev": "负责拆解开发步骤、明确各成员负责修改的文件边界、核对测试结果与验收依据后再推进下一步。",
    "tpl-owner-doc": "负责组织多成员围绕主目标分头调研、汇总不同观点对比表并提炼清晰可执行的定稿方案。",
    "tpl-owner-lite": "用简短直接的方式派发任务与核对结果，只在用户要求时做长篇总结，节省额度消耗。",
    "tpl-role-pm": "负责对照验收标准核对成员交付的消息编号依据、更新规划步骤状态、追踪待合并独立工作副本并维护右侧本组进展摘要。",
}

_LEGACY_LINEUP_FIRST_PROMPTS: dict[str, str] = {
    "tpl-lineup-owner1": "负责先与我沟通理清任务方向，需要帮手时按本机可用软件与模型提议拉合适成员入群。",
    "tpl-lineup-fast2": "快速明确步骤与验收条件，核对交付质量。",
    "tpl-lineup-dev3": "负责拆解开发步骤、明确文件归属并核对每步验收依据。",
    "tpl-lineup-plan3": "负责梳理讨论焦点、对比各方建议并收敛定稿。",
    "tpl-lineup-parallel4": "负责定总体技术方向、向双开发成员派发并行任务简报，并在出现方案分歧时输出对比建议。",
}


def now_hm() -> str:
    return datetime.now().strftime("%H:%M")


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def jdump(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False)


def jload(raw: str | None, default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


_GRANDIOSE_PREFIX_RE = re.compile(r"(?:首席|资深|高阶|高级|顶级|大师级?|总架构师)")
_LEADING_DUTY_VERB_RE = re.compile(r"^(?:主要负责|专门负责|专责|负责|专门|协助完成|协助|承担)+")
_MEMBER_NICK_CLEAN_RE = re.compile(r"[\s()（）【】\[\]{}<>《》\"'‘’“”,，。；;：:！？!?|]+")
_GENERIC_ROLE_NAMES = {"成员", "新成员", "协作帮手", "协作员", "普通成员", "执行成员", "审查成员", "member", "worker"}
_BUILTIN_ROLE_NICK_MAP: dict[str, str] = {
    "代码实现与自测": "代码实现",
    "页面结构与交互调整": "前端交互",
    "改动前挑错与找反例": "风险核查",
    "独立核对交付成果": "成果核对",
    "需求梳理与方案对比": "方案分析",
    "资料查证与长文撰写": "资料撰写",
    "测试编写与回归验证": "测试验证",
    "跟进耗时任务与异常提醒": "任务跟进",
    "项目进度与验收": "项目经理",
    "项目经理": "项目经理",
    "前端/文档副本开发": "前端开发",
    "后端副本开发": "后端开发",
}


def sanitize_member_nickname(raw: str, *, max_len: int = 12) -> str:
    """Clean a candidate group member nickname so it is concise, plain, and safe for `@mention`."""
    s = str(raw or "").strip().lstrip("@")
    if not s:
        return ""
    s = _GRANDIOSE_PREFIX_RE.sub("", s)
    s = s.replace("/", "").replace("\\", "")
    s = _MEMBER_NICK_CLEAN_RE.sub("", s).strip("-_.")
    if not s or s.lower() in ("all", "我", "system"):
        return ""
    if len(s) > max_len:
        s = s[:max_len].rstrip("-_.")
    return s


def derive_role_nickname(
    role_title: str = "",
    *,
    is_owner: bool = False,
    role_kind: str = "worker",
    role_prompt: str = "",
) -> str:
    """Derive a clean role-based default nickname (`D-51`): Group Owner is always `群主`, others reflect their role."""
    if is_owner:
        return "群主"
    rt_raw = str(role_title or "").strip()
    rt_clean = re.sub(r"（[^）]*）|\([^)]*\)", "", rt_raw).strip()
    rt_clean = _LEADING_DUTY_VERB_RE.sub("", rt_clean).strip("、，,；;。：: ")
    rt_clean = _GRANDIOSE_PREFIX_RE.sub("", rt_clean).strip()

    if rt_clean in _BUILTIN_ROLE_NICK_MAP:
        return _BUILTIN_ROLE_NICK_MAP[rt_clean]
    if role_kind == "pm" and (not rt_clean or rt_clean in ("项目经理", "进度与验收")):
        return "项目经理"

    if rt_clean and rt_clean.lower() not in _GENERIC_ROLE_NAMES and rt_clean != "群主":
        first_part = re.split(r"[、，,；;。：:与和及]", rt_clean)[0].strip()
        cand = sanitize_member_nickname(first_part or rt_clean, max_len=10)
        if cand and cand.lower() not in _GENERIC_ROLE_NAMES and cand != "群主":
            return cand

    hay = f"{rt_raw} {role_prompt}".lower()
    keyword_rules = [
        (("ui/ux", "uiux", "交互", "体验", "界面设计", "原型"), "UIUX分析"),
        (("前端", "样式", "css", "页面", "组件"), "前端开发"),
        (("后端", "接口", "数据库", "服务端", "api"), "后端开发"),
        (("单测", "测试", "回归", "qa", "自动化验证"), "测试验证"),
        (("安全", "漏洞", "合规", "权限"), "安全核查"),
        (("挑错", "反例", "挑刺", "审阅", "审查", "复核", "核对", "核查"), "代码核查"),
        (("产品", "需求", "方案", "对比", "评估"), "产品分析"),
        (("调研", "资料", "文档", "撰写", "文案", "长文"), "资料调研"),
        (("跟进", "催办", "进度", "项目经理"), "项目经理"),
        (("代码", "实现", "开发", "重构", "修复"), "开发实现"),
    ]
    for keys, label in keyword_rules:
        if any(k in hay for k in keys):
            return label

    if role_kind == "pm":
        return "项目经理"
    return "协作员"


def clean_short_duty(
    raw: str,
    *,
    is_owner: bool = False,
    role_kind: str = "worker",
    role_prompt: str = "",
) -> str:
    """Normalize a member's concise main duty summary (distinct from identity labels like `群主`)."""
    s = str(raw or "").strip()
    if s in ("群主", "项目经理", "成员", "新成员", "协作帮手", "协作员"):
        s = ""
    if s:
        s = _LEADING_DUTY_VERB_RE.sub("", s).strip("、，,；;。：: ")
        return s[:28]
    if is_owner:
        return "统筹规划、分工与验收"
    if role_kind == "pm":
        return "跟进步骤进度与交付验收"
    rp = str(role_prompt or "").strip()
    if rp and any("\u4e00" <= ch <= "\u9fff" for ch in rp[:20]):
        first_clause = re.split(r"[。；;\n]", rp)[0].strip()
        first_clause = _LEADING_DUTY_VERB_RE.sub("", first_clause).strip("、，,；;。：: ")
        if first_clause:
            return first_clause[:22]
    return ""


def _chmod_0600_quiet(path: pathlib.Path) -> None:
    try:
        if path.exists():
            os.chmod(path, 0o600)
    except OSError:
        pass


class UniTableDB:
    """Thread-safe SQLite WAL store for UniTable softwares, groups, members, messages, snapshots, preferences, templates."""

    def __init__(self, data_dir: str | pathlib.Path):
        self.data_dir = pathlib.Path(data_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir = self.data_dir / "backups"
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self.workspaces_dir = self.data_dir / "workspaces"
        self.workspaces_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "unitable.db"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=15000;")
            self._init_schema()
            self._seed_defaults()
            self.recover_orphaned_runtime_state()
        _chmod_0600_quiet(self.db_path)
        from .prompt_library import set_prompt_override_store

        set_prompt_override_store(self)

    def close(self) -> None:
        from .prompt_library import get_prompt_override_store, set_prompt_override_store

        if get_prompt_override_store() is self:
            set_prompt_override_store(None)
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def recover_orphaned_runtime_state(self) -> int:
        """Heal stale `running` members and orphaned empty-text agent messages left behind by process restart/interruption (`D-41`)."""
        with self._lock:
            self._conn.execute(
                "UPDATE members SET state='idle', action_text='空闲' WHERE state IN ('running', 'waiting_write', 'waiting_approval', 'interrupted')"
            )
            self._conn.execute("UPDATE groups SET pending_approval_json='null', pending_approvals_json='[]' WHERE pending_approval_json != 'null' OR pending_approvals_json != '[]'")
            try:
                self._conn.execute(
                    "UPDATE followups SET status='paused', last_probe_summary='服务重启后自动暂停，点恢复即可继续跟进' WHERE status='active' AND COALESCE(persist_across_restart, 0)=0"
                )
                self._conn.execute(
                    "UPDATE followups SET status='active', last_probe_summary='服务重启后已恢复等待额度刷新' WHERE status='waking' AND COALESCE(persist_across_restart, 0)=1"
                )
            except Exception:
                pass
            b_stale_rows = self._conn.execute(
                "SELECT id, text, card_json, exec_meta_json FROM butler_messages WHERE sender='butler'"
            ).fetchall()
            for br in b_stale_rows:
                btxt = (br["text"] or "").strip()
                bcard = jload(br["card_json"], None)
                bmeta = jload(br["exec_meta_json"], {}) if "exec_meta_json" in br.keys() else {}
                bmeta = bmeta if isinstance(bmeta, dict) else {}
                needs_b_heal = (
                    btxt == "正在思考…"
                    or bool(bmeta.get("active"))
                    or (not btxt and not bcard)
                )
                if needs_b_heal:
                    bmeta["active"] = False
                    bmeta["recovered_on_boot"] = True
                    new_btxt = btxt
                    new_bint = 0
                    if btxt == "正在思考…" or (not btxt and not bcard):
                        new_btxt = "（该轮执行因服务重启中断，可点下方「重新执行本轮」继续）"
                        new_bint = 1
                    self._conn.execute(
                        "UPDATE butler_messages SET text=?, interrupted=?, exec_meta_json=? WHERE id=?",
                        (new_btxt, new_bint, jdump(bmeta), br["id"]),
                    )
            rows = self._conn.execute(
                "SELECT id, exec_meta_json FROM messages WHERE sender_id != 'user' AND kind = 'chat' AND (text IS NULL OR TRIM(text) = '') AND (card_json IS NULL OR card_json = 'null')"
            ).fetchall()
            healed = 0
            for r in rows:
                meta = jload(r["exec_meta_json"], {}) or {}
                meta["active"] = False
                meta["recovered_on_boot"] = True
                self._conn.execute(
                    "UPDATE messages SET text=?, interrupted=1, exec_meta_json=? WHERE id=?",
                    (
                        "（该轮执行在中途停止或因服务重启中断，尚未生成正文；可点下方「重新执行本轮」继续）",
                        jdump(meta),
                        r["id"],
                    ),
                )
                healed += 1
            # Also close any non-empty message whose `exec_meta.active` remained true (e.g. historical #1 opening turns, `D-44`)
            stale_active_rows = self._conn.execute(
                "SELECT id, exec_meta_json FROM messages WHERE exec_meta_json LIKE '%\"active\": true%' OR exec_meta_json LIKE '%\"active\":true%'"
            ).fetchall()
            for sr in stale_active_rows:
                smeta = jload(sr["exec_meta_json"], {}) or {}
                if smeta.get("active"):
                    smeta["active"] = False
                    if not smeta.get("elapsed_secs") and smeta.get("started_at") and smeta.get("last_signal_at"):
                        smeta["elapsed_secs"] = round(max(0.1, float(smeta["last_signal_at"]) - float(smeta["started_at"])), 1)
                    self._conn.execute("UPDATE messages SET exec_meta_json=? WHERE id=?", (jdump(smeta), sr["id"]))
                    healed += 1
            # Recover historical `DeepSeek` messages whose final burst was missed before `D-44`/`Q-29`
            ds_empty_rows = self._conn.execute(
                "SELECT id, exec_meta_json FROM messages WHERE sw_id='deepseek' AND text='（本轮未输出文字说明）'"
            ).fetchall()
            zstd_bin = shutil.which("zstd")
            if ds_empty_rows and zstd_bin:
                dsh_files = glob.glob(str(pathlib.Path("~/.dsh/sessions/**/session.v4.jsonl.zstd").expanduser()), recursive=True)
                dsh_mtimes = []
                for p_str in dsh_files:
                    try:
                        dsh_mtimes.append((pathlib.Path(p_str).stat().st_mtime, p_str))
                    except Exception:
                        pass
                for dr in ds_empty_rows:
                    dmeta = jload(dr["exec_meta_json"], {}) or {}
                    st_ts = float(dmeta.get("started_at") or 0)
                    ls_ts = float(dmeta.get("last_signal_at") or 0)
                    if st_ts <= 0 or ls_ts <= 0:
                        continue
                    cands = [
                        (abs(mt - ls_ts), p_str)
                        for mt, p_str in dsh_mtimes
                        if (st_ts - 3.0) <= mt <= (ls_ts + 15.0)
                    ]
                    if not cands:
                        continue
                    cands.sort(key=lambda x: x[0])
                    best_p = cands[0][1]
                    try:
                        raw_dec = subprocess.run(
                            [zstd_bin, "-dc", best_p],
                            capture_output=True,
                            text=True,
                            timeout=2.5,
                        ).stdout
                        text_parts: list[str] = []
                        for ln in raw_dec.splitlines():
                            if not ln.strip():
                                continue
                            ev = json.loads(ln)
                            if ev.get("type") == "assistant/message":
                                blocks = ((ev.get("data") or {}).get("message") or {}).get("content") or []
                                seg = "".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text").strip()
                                if seg:
                                    text_parts.append(seg)
                        if text_parts:
                            recovered_txt = "\n\n".join(text_parts).strip()
                            if recovered_txt:
                                self._conn.execute("UPDATE messages SET text=? WHERE id=?", (recovered_txt, dr["id"]))
                                healed += 1
                    except Exception:
                        pass
            self._conn.commit()
            try:
                healed += len(self.reconcile_superseded_butler_cards())
            except Exception:
                pass
            return healed

    def supersede_pending_butler_cards(
        self,
        card_kind: str,
        *,
        exclude_bmsg_id: str = "",
        before_created_at: float | None = None,
        reason: str = "superseded_by_newer",
        matched_group_id: str = "",
    ) -> list[dict[str, Any]]:
        """Mark older pending Butler cards of `card_kind` as `superseded` while preserving full history (`Y-13`)."""
        if card_kind not in ("butler_group_card", "pref_confirm_card"):
            return []
        updated_msgs: list[dict[str, Any]] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, card_json, created_at FROM butler_messages WHERE card_json IS NOT NULL AND card_json != 'null' ORDER BY created_at ASC"
            ).fetchall()
            changed_ids: list[str] = []
            for r in rows:
                bid = str(r["id"])
                if exclude_bmsg_id and bid == exclude_bmsg_id:
                    continue
                if before_created_at is not None and float(r["created_at"] or 0) > float(before_created_at):
                    continue
                card = jload(r["card_json"], None)
                if not isinstance(card, dict):
                    continue
                if card.get("card_kind") != card_kind or card.get("status") != "pending":
                    continue
                card["status"] = "superseded"
                card["superseded_reason"] = reason
                if matched_group_id and not card.get("matched_group_id"):
                    card["matched_group_id"] = matched_group_id
                self._conn.execute(
                    "UPDATE butler_messages SET card_json=? WHERE id=?",
                    (jdump(card), bid),
                )
                changed_ids.append(bid)
            if changed_ids:
                self._conn.commit()
                for bid in changed_ids:
                    msg = self.get_butler_message(bid)
                    if msg:
                        updated_msgs.append(msg)
        return updated_msgs

    def reconcile_superseded_butler_cards(self) -> list[dict[str, Any]]:
        """Idempotently mark historical stale pending Butler cards whose topic was revised or already created (`Y-13`)."""
        updated_msgs: list[dict[str, Any]] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, sender, card_json, created_at FROM butler_messages ORDER BY created_at ASC"
            ).fetchall()
            if not rows:
                return []
            grp_rows = self._conn.execute(
                "SELECT id, name FROM groups ORDER BY created_at DESC"
            ).fetchall()
            group_by_name: dict[str, str] = {}
            for gr in grp_rows:
                nm = str(gr["name"] or "").strip()
                if nm and nm not in group_by_name:
                    group_by_name[nm] = str(gr["id"])

            latest_idx_by_kind: dict[str, int] = {}
            parsed_cards: list[dict[str, Any] | None] = []
            for idx, r in enumerate(rows):
                c = jload(r["card_json"], None)
                c = c if isinstance(c, dict) else None
                parsed_cards.append(c)
                if c and c.get("card_kind") in ("butler_group_card", "pref_confirm_card"):
                    latest_idx_by_kind[str(c["card_kind"])] = idx

            changed_ids: list[str] = []
            last_row_idx = len(rows) - 1
            for idx, r in enumerate(rows):
                card = parsed_cards[idx]
                if not card or card.get("status") != "pending":
                    continue
                ck = str(card.get("card_kind") or "")
                if ck not in ("butler_group_card", "pref_confirm_card"):
                    continue

                should_supersede = False
                reason = ""
                matched_gid = ""
                gname = str(card.get("group_name") or "").strip()
                if ck == "butler_group_card" and gname and gname in group_by_name:
                    matched_gid = group_by_name[gname]

                if latest_idx_by_kind.get(ck, -1) > idx:
                    should_supersede = True
                    reason = "superseded_by_newer"
                elif ck == "butler_group_card" and matched_gid and idx < last_row_idx:
                    should_supersede = True
                    reason = "group_already_exists"

                if should_supersede:
                    card = dict(card)
                    card["status"] = "superseded"
                    card["superseded_reason"] = reason
                    if matched_gid:
                        card["matched_group_id"] = matched_gid
                    self._conn.execute(
                        "UPDATE butler_messages SET card_json=? WHERE id=?",
                        (jdump(card), str(r["id"])),
                    )
                    changed_ids.append(str(r["id"]))

            if changed_ids:
                self._conn.commit()
                for bid in changed_ids:
                    msg = self.get_butler_message(bid)
                    if msg:
                        updated_msgs.append(msg)
        return updated_msgs

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS softwares (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                icon_text TEXT NOT NULL DEFAULT 'AI',
                icon_bg TEXT NOT NULL DEFAULT '#eef2ff',
                icon_fg TEXT NOT NULL DEFAULT '#3730a3',
                kind TEXT NOT NULL,
                binary_path TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'disconnected',
                status_detail TEXT NOT NULL DEFAULT '',
                models_json TEXT NOT NULL DEFAULT '[]',
                enabled_models_json TEXT NOT NULL DEFAULT '[]',
                default_model TEXT NOT NULL DEFAULT '',
                quota_json TEXT NOT NULL DEFAULT '{}',
                usage_tokens INTEGER NOT NULL DEFAULT 0,
                owner_tokens INTEGER NOT NULL DEFAULT 0,
                alert_threshold INTEGER NOT NULL DEFAULT 500000,
                sort_order INTEGER NOT NULL DEFAULT 0,
                extra_json TEXT NOT NULL DEFAULT '{}',
                updated_at REAL NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS groups (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                goal TEXT NOT NULL DEFAULT '',
                status_text TEXT NOT NULL DEFAULT '等待开工',
                dot_state TEXT NOT NULL DEFAULT 'idle',
                dispatch_mode TEXT NOT NULL DEFAULT 'plan',
                pinned INTEGER NOT NULL DEFAULT 0,
                sort_order INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0,
                all_paused INTEGER NOT NULL DEFAULT 0,
                auto_paused_for_user INTEGER NOT NULL DEFAULT 0,
                folder_path TEXT NOT NULL DEFAULT '',
                is_default_folder INTEGER NOT NULL DEFAULT 1,
                created_from TEXT NOT NULL DEFAULT 'direct',
                default_reply_to TEXT NOT NULL DEFAULT 'owner',
                summary_freq TEXT NOT NULL DEFAULT 'per_step',
                owner_orchestrate INTEGER NOT NULL DEFAULT 1,
                show_actual_payload INTEGER NOT NULL DEFAULT 1,
                group_prompt TEXT NOT NULL DEFAULT '',
                fallback_model TEXT NOT NULL DEFAULT '',
                consensus_json TEXT NOT NULL DEFAULT '[]',
                plan_json TEXT NOT NULL DEFAULT '[]',
                pending_approval_json TEXT NOT NULL DEFAULT 'null',
                unread_count INTEGER NOT NULL DEFAULT 0,
                last_active_at REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS members (
                id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                sw_id TEXT NOT NULL,
                name TEXT NOT NULL,
                role_title TEXT NOT NULL DEFAULT '',
                is_owner INTEGER NOT NULL DEFAULT 0,
                model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT 'medium',
                perm TEXT NOT NULL DEFAULT 'read',
                msg_scope TEXT NOT NULL DEFAULT 'related',
                state TEXT NOT NULL DEFAULT 'idle',
                action_text TEXT NOT NULL DEFAULT '空闲',
                role_prompt TEXT NOT NULL DEFAULT '',
                ext_session_id TEXT NOT NULL DEFAULT '',
                last_seen_msg_no INTEGER NOT NULL DEFAULT 0,
                last_sent_consensus_hash TEXT NOT NULL DEFAULT '',
                read_files_json TEXT NOT NULL DEFAULT '{}',
                queue_json TEXT NOT NULL DEFAULT '[]',
                usage_tokens INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                msg_no INTEGER NOT NULL,
                sender_id TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                sender_role TEXT NOT NULL DEFAULT '',
                sw_id TEXT NOT NULL DEFAULT '',
                model_label TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'chat',
                text TEXT NOT NULL DEFAULT '',
                thought_text TEXT NOT NULL DEFAULT '',
                quote_json TEXT NOT NULL DEFAULT 'null',
                files_json TEXT NOT NULL DEFAULT '[]',
                card_json TEXT NOT NULL DEFAULT 'null',
                brief_json TEXT NOT NULL DEFAULT 'null',
                delivery_json TEXT NOT NULL DEFAULT '{}',
                actual_payloads_json TEXT NOT NULL DEFAULT '{}',
                pref_tag_json TEXT NOT NULL DEFAULT 'null',
                interrupted INTEGER NOT NULL DEFAULT 0,
                needs_me INTEGER NOT NULL DEFAULT 0,
                time_str TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_group_no ON messages(group_id, msg_no);

            CREATE TABLE IF NOT EXISTS member_dialogs (
                id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                member_id TEXT NOT NULL,
                msg_no INTEGER NOT NULL DEFAULT 0,
                turn_type TEXT NOT NULL DEFAULT 'turn',
                prompt_payload TEXT NOT NULL,
                response_text TEXT NOT NULL DEFAULT '',
                model_used TEXT NOT NULL DEFAULT '',
                effort_used TEXT NOT NULL DEFAULT '',
                tokens_est INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_dialogs_member ON member_dialogs(member_id, created_at);

            CREATE TABLE IF NOT EXISTS file_snapshots (
                id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                rel_path TEXT NOT NULL,
                member_id TEXT NOT NULL DEFAULT '',
                member_name TEXT NOT NULL DEFAULT '',
                msg_no INTEGER NOT NULL DEFAULT 0,
                action_type TEXT NOT NULL DEFAULT 'modified',
                before_content TEXT,
                after_content TEXT,
                diff_text TEXT NOT NULL DEFAULT '',
                conflict_content TEXT,
                created_at REAL NOT NULL,
                time_str TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_snapshots_group ON file_snapshots(group_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS butler_messages (
                id TEXT PRIMARY KEY,
                sender TEXT NOT NULL,
                sw_id TEXT NOT NULL DEFAULT '',
                model_label TEXT NOT NULL DEFAULT '',
                text TEXT NOT NULL DEFAULT '',
                thought_text TEXT NOT NULL DEFAULT '',
                card_json TEXT NOT NULL DEFAULT 'null',
                time_str TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS preferences (
                id TEXT PRIMARY KEY,
                version_label TEXT NOT NULL,
                fixed_rules_json TEXT NOT NULL DEFAULT '[]',
                summary_text TEXT NOT NULL DEFAULT '',
                topics_json TEXT NOT NULL DEFAULT '[]',
                pending_notes_json TEXT NOT NULL DEFAULT '[]',
                profile_sections_json TEXT NOT NULL DEFAULT '{}',
                is_current INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS templates (
                id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                name TEXT NOT NULL,
                config_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS diagnostics_log (
                id TEXT PRIMARY KEY,
                sw_id TEXT NOT NULL DEFAULT '',
                group_id TEXT NOT NULL DEFAULT '',
                member_id TEXT NOT NULL DEFAULT '',
                level TEXT NOT NULL DEFAULT 'info',
                title TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS privacy_access_log (
                id TEXT PRIMARY KEY,
                folder_path TEXT NOT NULL,
                sw_id TEXT NOT NULL,
                sw_name TEXT NOT NULL,
                access_kind TEXT NOT NULL DEFAULT 'read',
                last_access_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS group_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_group_events_gid ON group_events(group_id, seq);

            CREATE TABLE IF NOT EXISTS followups (
                id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                member_id TEXT NOT NULL,
                member_name TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                interval_sec INTEGER NOT NULL DEFAULT 60,
                max_attempts INTEGER NOT NULL DEFAULT 6,
                attempts_used INTEGER NOT NULL DEFAULT 0,
                expected_action TEXT NOT NULL DEFAULT '',
                probe_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'active',
                last_probe_summary TEXT NOT NULL DEFAULT '',
                next_run_at REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_followups_group ON followups(group_id, status);

            CREATE TABLE IF NOT EXISTS custom_assets (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL DEFAULT 'checklist',
                slug TEXT NOT NULL,
                title TEXT NOT NULL,
                asset_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS model_tips (
                id TEXT PRIMARY KEY,
                sw_id TEXT NOT NULL DEFAULT 'all',
                text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS model_profiles_custom (
                profile_key TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1,
                load_mode TEXT NOT NULL DEFAULT 'auto',
                custom_md TEXT NOT NULL DEFAULT '',
                disabled_sections_json TEXT NOT NULL DEFAULT '[]',
                custom_meta_json TEXT NOT NULL DEFAULT '{}',
                prev_version_md TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS model_eval_snapshots (
                canonical_model_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL DEFAULT '',
                family_id TEXT NOT NULL DEFAULT '',
                specs_json TEXT NOT NULL DEFAULT '{}',
                scores_json TEXT NOT NULL DEFAULT '{}',
                sources_meta_json TEXT NOT NULL DEFAULT '{}',
                synced_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS model_task_feedback (
                id TEXT PRIMARY KEY,
                sw_id TEXT NOT NULL DEFAULT '',
                canonical_model_id TEXT NOT NULL,
                effort TEXT NOT NULL DEFAULT '',
                task_category TEXT NOT NULL,
                signal_type TEXT NOT NULL,
                polarity INTEGER NOT NULL DEFAULT 1,
                weight REAL NOT NULL DEFAULT 1.0,
                group_id TEXT NOT NULL DEFAULT '',
                msg_no INTEGER NOT NULL DEFAULT 0,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_mtf_model_cat ON model_task_feedback(canonical_model_id, task_category, created_at DESC);

            CREATE TABLE IF NOT EXISTS external_connectors (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'disconnected',
                config_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS external_inbox (
                id TEXT PRIMARY KEY,
                connector_id TEXT NOT NULL,
                external_msg_id TEXT NOT NULL DEFAULT '',
                sender_id TEXT NOT NULL,
                sender_label TEXT NOT NULL DEFAULT '',
                context_token TEXT NOT NULL DEFAULT '',
                text TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'received',
                routed_target TEXT NOT NULL DEFAULT '',
                reply_text TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_ext_inbox_conn ON external_inbox(connector_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS external_audit_logs (
                id TEXT PRIMARY KEY,
                connector_id TEXT NOT NULL,
                direction TEXT NOT NULL DEFAULT 'tool_call',
                actor TEXT NOT NULL DEFAULT '',
                target TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ok',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_ext_audit_conn ON external_audit_logs(connector_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS external_tool_jobs (
                id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL,
                tool_id TEXT NOT NULL,
                tool_name TEXT NOT NULL DEFAULT '',
                actor_member_id TEXT NOT NULL DEFAULT '',
                actor_name TEXT NOT NULL DEFAULT '',
                msg_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                prompt_text TEXT NOT NULL DEFAULT '',
                params_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'queued',
                progress_text TEXT NOT NULL DEFAULT '',
                tab_target_id TEXT NOT NULL DEFAULT '',
                tab_url TEXT NOT NULL DEFAULT '',
                output_dir TEXT NOT NULL DEFAULT '',
                output_files_json TEXT NOT NULL DEFAULT '[]',
                before_files_json TEXT NOT NULL DEFAULT '[]',
                started_ts REAL NOT NULL DEFAULT 0,
                submitted_at TEXT NOT NULL DEFAULT '',
                needs_user_action INTEGER NOT NULL DEFAULT 0,
                user_action_reason TEXT NOT NULL DEFAULT '',
                error_text TEXT NOT NULL DEFAULT '',
                owner_notified INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                finished_at TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_ext_jobs_grp ON external_tool_jobs(group_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_ext_jobs_status ON external_tool_jobs(status, updated_at DESC);

            CREATE TABLE IF NOT EXISTS user_notifications (
                id TEXT PRIMARY KEY,
                short_code TEXT NOT NULL DEFAULT '',
                group_id TEXT NOT NULL DEFAULT '',
                group_name TEXT NOT NULL DEFAULT '',
                caller_role TEXT NOT NULL DEFAULT 'system',
                caller_id TEXT NOT NULL DEFAULT '',
                caller_name TEXT NOT NULL DEFAULT '',
                tier TEXT NOT NULL DEFAULT 'L2',
                l1_subtype TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                action_type TEXT NOT NULL DEFAULT 'info',
                options_json TEXT NOT NULL DEFAULT '[]',
                ref_kind TEXT NOT NULL DEFAULT '',
                ref_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'sent',
                delivery_log_json TEXT NOT NULL DEFAULT '[]',
                butler_reason TEXT NOT NULL DEFAULT '',
                reminded_once INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_user_notif_created ON user_notifications(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_user_notif_code ON user_notifications(short_code, status);
            CREATE INDEX IF NOT EXISTS idx_user_notif_ref ON user_notifications(ref_id, status);

            CREATE TABLE IF NOT EXISTS butler_event_runs (
                id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                group_id TEXT NOT NULL DEFAULT '',
                input_snapshot_json TEXT NOT NULL DEFAULT '{}',
                decision_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'running',
                error_text TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                finished_at TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_butler_ev_created ON butler_event_runs(created_at DESC);

            CREATE TABLE IF NOT EXISTS prompt_overrides (
                prompt_id TEXT PRIMARY KEY,
                custom_text TEXT NOT NULL,
                base_hash TEXT NOT NULL DEFAULT '',
                prev_text TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS plan_items (
                id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                bucket TEXT NOT NULL DEFAULT 'plan',
                parent_id TEXT NOT NULL DEFAULT '',
                depth INTEGER NOT NULL DEFAULT 2,
                sort_order INTEGER NOT NULL DEFAULT 0,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                criteria TEXT NOT NULL DEFAULT '',
                importance TEXT NOT NULL DEFAULT 'normal',
                status TEXT NOT NULL DEFAULT 'todo',
                created_by_id TEXT NOT NULL DEFAULT '',
                created_by_name TEXT NOT NULL DEFAULT '',
                assignee_id TEXT NOT NULL DEFAULT '',
                assignee_name TEXT NOT NULL DEFAULT '',
                evidence_msg_no INTEGER NOT NULL DEFAULT 0,
                source_msg_no INTEGER NOT NULL DEFAULT 0,
                blocker_reason TEXT NOT NULL DEFAULT '',
                pending_change_json TEXT NOT NULL DEFAULT 'null',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_plan_items_group ON plan_items(group_id, bucket, parent_id, sort_order);

            CREATE TABLE IF NOT EXISTS plan_revisions (
                id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
                item_id TEXT NOT NULL DEFAULT '',
                actor_id TEXT NOT NULL DEFAULT '',
                actor_name TEXT NOT NULL DEFAULT '',
                change_kind TEXT NOT NULL DEFAULT 'update',
                before_json TEXT NOT NULL DEFAULT 'null',
                after_json TEXT NOT NULL DEFAULT 'null',
                reason TEXT NOT NULL DEFAULT '',
                approval_status TEXT NOT NULL DEFAULT 'auto_applied',
                notice_msg_no INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_plan_revisions_group ON plan_revisions(group_id, created_at DESC);
            """
        )
        self._conn.commit()
        self._migrate_columns()

    def _migrate_columns(self) -> None:
        def _add_col(table: str, col: str, ddl: str) -> None:
            cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in cols:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

        _add_col("softwares", "cached_tokens", "INTEGER NOT NULL DEFAULT 0")
        _add_col("groups", "pm_board_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_col("groups", "matter_ledger_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_col("groups", "deliverables_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("groups", "blind_rounds_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("groups", "pending_approvals_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("groups", "plan_revision", "INTEGER NOT NULL DEFAULT 1")
        _add_col("groups", "pre_edit_readonly", "INTEGER NOT NULL DEFAULT 0")
        _add_col("groups", "owner_direct_contact_override", "TEXT NOT NULL DEFAULT 'inherit'")
        _add_col("groups", "auto_continue_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_col("followups", "trigger_kind", "TEXT NOT NULL DEFAULT 'probe_followup'")
        _add_col("followups", "target_sw_id", "TEXT NOT NULL DEFAULT ''")
        _add_col("followups", "target_plan_item_id", "TEXT NOT NULL DEFAULT ''")
        _add_col("followups", "persist_across_restart", "INTEGER NOT NULL DEFAULT 0")
        _add_col("followups", "meta_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_col("members", "role_kind", "TEXT NOT NULL DEFAULT 'worker'")
        _add_col("members", "workspace_mode", "TEXT NOT NULL DEFAULT 'shared'")
        _add_col("members", "isolated_path", "TEXT NOT NULL DEFAULT ''")
        _add_col("members", "synced_context_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_col("members", "cached_tokens", "INTEGER NOT NULL DEFAULT 0")
        _add_col("members", "checklists_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("members", "past_sessions_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("plan_items", "depends_on_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("members", "last_handoff_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_col("members", "is_temp", "INTEGER NOT NULL DEFAULT 0")
        _add_col("members", "rework_count", "INTEGER NOT NULL DEFAULT 0")
        _add_col("members", "model_adaptation_enabled", "INTEGER NOT NULL DEFAULT 1")
        _add_col("members", "direct_user_contact_scope", "TEXT NOT NULL DEFAULT 'none'")
        _add_col("member_dialogs", "cached_tokens", "INTEGER NOT NULL DEFAULT 0")
        _add_col("member_dialogs", "sync_manifest_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("messages", "exec_meta_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_col("messages", "annotations_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("butler_messages", "files_json", "TEXT NOT NULL DEFAULT '[]'")
        _add_col("butler_messages", "exec_meta_json", "TEXT NOT NULL DEFAULT '{}'")
        _add_col("butler_messages", "interrupted", "INTEGER NOT NULL DEFAULT 0")
        _add_col("preferences", "profile_sections_json", "TEXT NOT NULL DEFAULT '{}'")
        self._conn.execute("UPDATE members SET role_kind='owner' WHERE is_owner=1 AND role_kind='worker'")
        # Clean tab-delimited model strings if previously stored from agy models
        for r in self._conn.execute("SELECT id, models_json, enabled_models_json, default_model FROM softwares").fetchall():
            ms = [str(x).split("\t")[0].strip() for x in jload(r["models_json"], []) if str(x).strip()]
            es = [str(x).split("\t")[0].strip() for x in jload(r["enabled_models_json"], []) if str(x).strip()]
            dm = str(r["default_model"] or "").split("\t")[0].strip()
            if jdump(ms) != r["models_json"] or dm != r["default_model"]:
                self._conn.execute(
                    "UPDATE softwares SET models_json=?, enabled_models_json=?, default_model=? WHERE id=?",
                    (jdump(ms), jdump(es), dm, r["id"]),
                )
        for r in self._conn.execute("SELECT id, model FROM members WHERE model LIKE '%\t%'").fetchall():
            self._conn.execute("UPDATE members SET model=? WHERE id=?", (r["model"].split("\t")[0].strip(), r["id"]))
        self._conn.commit()

    def _seed_defaults(self) -> None:
        default_settings = {
            "welcome_done": False,
            "butler_sw_id": "",
            "butler_model": "",
            "butler_effort": "low",
            "enable_score_card": False,
            "new_activity_top": True,
            "sidebar_sw_collapsed": False,
            "right_panel_width": 356,
            "notif_cards": True,
            "notif_approvals": True,
            "notif_done": True,
            "notif_errors": True,
            "model_adaptation_enabled": True,
            "model_eval_auto_sync": True,
            "model_eval_sync_days": 7,
            "butler_model_review_enabled": True,
            "butler_model_review_days": 7,
            **DEFAULT_DREAM_SETTINGS,
            "danger_commands": [
                "rm -rf",
                "sudo ",
                "git push",
                "git reset --hard",
                "brew install",
                "brew uninstall",
                "npm publish",
                "pip uninstall",
            ],
        }
        for k, v in default_settings.items():
            cur = self._conn.execute("SELECT 1 FROM app_settings WHERE key=?", (k,)).fetchone()
            if not cur:
                self._conn.execute("INSERT INTO app_settings(key, value_json) VALUES (?, ?)", (k, jdump(v)))

        # Seed / idempotently refresh Personal Preferences v1.0 (`S11-v1.0` #33)
        pref_v1_row = self._conn.execute("SELECT id, summary_text FROM preferences WHERE id='pref-v1'").fetchone()
        has_pref = self._conn.execute("SELECT 1 FROM preferences LIMIT 1").fetchone()
        if not has_pref:
            self._conn.execute(
                """
                INSERT INTO preferences(id, version_label, fixed_rules_json, summary_text, topics_json, pending_notes_json, is_current, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    "pref-v1",
                    "v1.0 初始版本",
                    jdump(DEFAULT_PREF_V1_ZH["fixed_rules"]),
                    DEFAULT_PREF_V1_ZH["summary_text"],
                    jdump(DEFAULT_PREF_V1_ZH["topics"]),
                    jdump([]),
                    now_iso(),
                ),
            )
        elif pref_v1_row and pref_v1_row["summary_text"] == _LEGACY_PREF_V1_SUMMARY:
            self._conn.execute(
                "UPDATE preferences SET fixed_rules_json=?, summary_text=?, topics_json=? WHERE id='pref-v1'",
                (
                    jdump(DEFAULT_PREF_V1_ZH["fixed_rules"]),
                    DEFAULT_PREF_V1_ZH["summary_text"],
                    jdump(DEFAULT_PREF_V1_ZH["topics"]),
                ),
            )

        # Built-in Owner (#16~#18), Unified 9 Role (#19~#27), and 5 Lineup (#28~#32) Templates (`S11-v1.0`)
        now = now_iso()
        builtin_owner_templates: list[tuple[str, str, str, dict[str, Any]]] = [
            (
                "tpl-owner-dev",
                "owner",
                "软件开发群主",
                {
                    "sw_id": "",
                    "model": "",
                    "effort": "medium",
                    "summary_freq": "per_step",
                    "fallback_model": "",
                    "role_prompt": "Coordinate engineering work by decomposing tasks into clear steps with explicit file-edit and do-not-touch boundaries so parallel or sequential edits never collide. Recommend a read-only risk check before wide refactors. Advance a step to done only after inspecting concrete file diffs or test exit codes, and assign a separate read-only reviewer for high-impact changes. Write all user-facing replies and cards in plain everyday Chinese.",
                    "prompt_zh": "负责拆解开发步骤，写清每步要改和不能碰的文件范围，避免多人前后修改互相冲突；涉及大范围重构前先建议只读排查风险；只在核对真实文件改动或测试返回码后再标记步骤完成，关键改动指派另一位只读成员复核；面向用户的回复与卡片一律用平实中文。",
                },
            ),
            (
                "tpl-owner-doc",
                "owner",
                "方案与研究群主",
                {
                    "sw_id": "",
                    "model": "",
                    "effort": "medium",
                    "summary_freq": "per_step",
                    "fallback_model": "",
                    "role_prompt": "Coordinate research and design reviews by framing clear questions, non-goals, and shared comparison criteria up front. When 2-3 approaches genuinely compete, use isolated comparisons so members do not anchor on each other's drafts. Synthesize verified facts separately from opinions, surface real trade-offs without forcing fake consensus, and present clear options for the user to decide. Write all user-facing replies and cards in plain everyday Chinese.",
                    "prompt_zh": "负责先框定研究问题、不做边界与统一评价维度；遇到 2～3 种思路竞争时用草稿隔离对比防止互相影响；汇总时把核实过的事实和主观建议分开写，如实呈现核心利弊分歧、不强行折中敷衍，并列出直白选项请用户拍板；对外回复与卡片一律用平实中文。",
                },
            ),
            (
                "tpl-owner-lite",
                "owner",
                "轻量省额度群主",
                {
                    "sw_id": "",
                    "model": "",
                    "effort": "low",
                    "summary_freq": "manual",
                    "fallback_model": "",
                    "role_prompt": "Coordinate tasks with minimal Token overhead. Handle single-target lookups or localized edits with one member directly instead of expanding the team. Keep task briefs concise—point to existing file paths rather than pasting long excerpts—and verify outputs against concrete evidence without repeating what members already wrote. Produce long summaries only when the user asks. Write all user-facing replies and cards in plain everyday Chinese.",
                    "prompt_zh": "以节省 Token 为原则轻装协调：单点查改直接派 1 人办完不额外凑人；任务简报尽量用文件路径指路而非大段抄录；核对真实依据后直接推进，不重复复述成员已写内容；仅在用户明确要求时才写长篇总结；对外回复与卡片一律用平实中文。",
                },
            ),
        ]

        builtin_role_templates: list[tuple[str, str, str, dict[str, Any]]] = []
        for mt in BUILTIN_MEMBER_TEMPLATES:
            tid = "tpl-role-pm" if mt["id"] == "mtpl-pm" else mt["id"]
            builtin_role_templates.append(
                (
                    tid,
                    "role",
                    mt["name"],
                    {
                        "perm": mt.get("default_perm", "read"),
                        "role_kind": mt.get("role_kind", "worker"),
                        "role_title": "项目经理" if mt.get("role_kind") == "pm" else mt["name"],
                        "role_prompt": mt["prompt_text"],
                        "prompt_text": mt["prompt_text"],
                        "prompt_zh": mt.get("prompt_zh", ""),
                        "default_checklists": list(mt.get("default_checklists") or []),
                        "recommended_model_trait": mt.get("recommended_model_trait", "均衡型"),
                    },
                )
            )

        builtin_lineup_templates: list[tuple[str, str, str, dict[str, Any]]] = [
            (
                "tpl-lineup-owner1",
                "lineup",
                "仅创建群主（进群后按需让群主拉人）",
                {
                    "owner_template_id": "tpl-owner-dev",
                    "members": [
                        {
                            "sw_id": "antigravity",
                            "model": "gemini-2.5-flash",
                            "effort": "low",
                            "perm": "exec",
                            "is_owner": True,
                            "role_kind": "owner",
                            "workspace_mode": "shared",
                            "name": "群主",
                            "role_title": "统筹目标方向与按需组队",
                            "role_prompt": "Align on the user's goal and non-goals first, asking at most 2-3 concrete trade-off questions if key premises are unclear. Handle lightweight single-target tasks directly when possible; when specialized editing, testing, or independent review is needed, propose adding only the minimum necessary members based on connected local tools. Reply in plain everyday Chinese.",
                        }
                    ],
                },
            ),
            (
                "tpl-lineup-fast2",
                "lineup",
                "双人快速搭档（群主 + 实干）",
                {
                    "owner_template_id": "tpl-owner-dev",
                    "members": [
                        {
                            "sw_id": "antigravity",
                            "model": "gemini-2.5-flash",
                            "effort": "low",
                            "perm": "exec",
                            "is_owner": True,
                            "role_kind": "owner",
                            "workspace_mode": "shared",
                            "name": "群主",
                            "role_title": "拆解步骤与核对验收",
                            "role_prompt": "Keep coordination lean: convert the goal into clear steps with exact file paths, scope limits, and verifiable acceptance criteria. Check actual diffs or command outputs before marking steps done, avoid unnecessary back-and-forth, and escalate to the user only for real trade-offs, risks, or final sign-off. Reply in plain everyday Chinese.",
                        },
                        {
                            "sw_id": "codex",
                            "model": "gpt-5.4",
                            "effort": "low",
                            "perm": "write",
                            "is_owner": False,
                            "role_kind": "worker",
                            "workspace_mode": "shared",
                            "name": "主力开发",
                            "role_title": "落实代码修改与快速自测",
                            "role_prompt": "Read relevant files first, then implement minimal, clean changes strictly within the assigned scope. Run quick syntax or unit checks after editing, stop immediately if requirements conflict or require out-of-scope changes, mark outputs at most self_checked, and report changed files plus check results in plain everyday Chinese.",
                        },
                    ],
                },
            ),
            (
                "tpl-lineup-dev3",
                "lineup",
                "标准研发三人组（群主 + 开发 + 挑错）",
                {
                    "owner_template_id": "tpl-owner-dev",
                    "members": [
                        {
                            "sw_id": "antigravity",
                            "model": "gemini-2.5-flash",
                            "effort": "medium",
                            "perm": "exec",
                            "is_owner": True,
                            "role_kind": "owner",
                            "workspace_mode": "shared",
                            "name": "群主",
                            "role_title": "统筹开发分工与验收把关",
                            "role_prompt": "Break work into scoped steps with explicit file boundaries and acceptance criteria, sequence pre-edit risk checks when changes span multiple files, and route completed work to the read-only reviewer before final sign-off. Advance steps only on real diff or test evidence, and write all user-facing updates in plain everyday Chinese.",
                        },
                        {
                            "sw_id": "codex",
                            "model": "gpt-5.4",
                            "effort": "low",
                            "perm": "write",
                            "is_owner": False,
                            "role_kind": "worker",
                            "workspace_mode": "shared",
                            "name": "代码实现",
                            "role_title": "在指定范围编写代码并自测",
                            "role_prompt": "Follow the step brief to inspect context and implement minimal, backwards-compatible edits inside your assigned files without adding unapproved dependencies. Run relevant checks after editing, fix verified review defects precisely without unrelated churn, mark outputs at most self_checked, and report exact changed files and command output in plain everyday Chinese.",
                        },
                        {
                            "sw_id": "deepseek",
                            "model": "deepseek-chat",
                            "effort": "low",
                            "perm": "read",
                            "is_owner": False,
                            "role_kind": "worker",
                            "workspace_mode": "shared",
                            "name": "代码核查",
                            "role_title": "只读挑错与核对边界风险",
                            "role_prompt": "Stay strictly read-only to audit plans before edits and verify actual code diffs after edits against acceptance criteria. Cite exact file paths and 5-10 line ranges proving each real defect or edge-case failure; never speculate vaguely or rubber-stamp \"looks good.\" Pass cleanly without filler nitpicks when no real bug exists. Reply in plain everyday Chinese.",
                        },
                    ],
                },
            ),
            (
                "tpl-lineup-plan3",
                "lineup",
                "方案打磨三人组（全部只读讨论）",
                {
                    "owner_template_id": "tpl-owner-doc",
                    "members": [
                        {
                            "sw_id": "antigravity",
                            "model": "gemini-2.5-flash",
                            "effort": "medium",
                            "perm": "exec",
                            "is_owner": True,
                            "role_kind": "owner",
                            "workspace_mode": "shared",
                            "name": "群主",
                            "role_title": "梳理讨论焦点与对比定稿",
                            "role_prompt": "Frame the decision problem, non-goals, and shared evaluation dimensions, then run isolated comparisons (`run_isolated_comparison`) when approaches diverge so members think independently. Synthesize verified facts separately from opinions, present genuine trade-offs via comparison cards without forcing fake compromise, and let the user pick the winning direction. Reply in plain everyday Chinese.",
                        },
                        {
                            "sw_id": "codex",
                            "model": "gpt-5.4",
                            "effort": "low",
                            "perm": "read",
                            "is_owner": False,
                            "role_kind": "worker",
                            "workspace_mode": "shared",
                            "name": "工程评估",
                            "role_title": "核查技术可行性与改造成本",
                            "role_prompt": "Stay read-only and inspect real project files before proposing solutions—never design in a vacuum. Evaluate feasibility, implementation scope, migration/compatibility risks, and rollback cost with concrete file path references, stating clear prerequisites and failure cases for each option. Keep all explanations direct and free of jargon in plain everyday Chinese.",
                        },
                        {
                            "sw_id": "deepseek",
                            "model": "deepseek-chat",
                            "effort": "low",
                            "perm": "read",
                            "is_owner": False,
                            "role_kind": "worker",
                            "workspace_mode": "shared",
                            "name": "体验挑刺",
                            "role_title": "从用户视角找流程短板与反例",
                            "role_prompt": "Stay read-only and challenge proposals from the end user's everyday perspective. Hunt for hidden complexity, awkward workflows, unstated assumptions, and concrete failure counterexamples rather than praising drafts. Point out what breaks or confuses ordinary users, suggest simpler alternatives when possible, and skip empty nitpicks if a design holds up. Reply in plain everyday Chinese.",
                        },
                    ],
                },
            ),
            (
                "tpl-lineup-parallel4",
                "lineup",
                "并行研发四人组（群主 + 项目经理 + 双独立副本开发）",
                {
                    "owner_template_id": "tpl-owner-dev",
                    "members": [
                        {
                            "sw_id": "antigravity",
                            "model": "gemini-2.5-flash",
                            "effort": "medium",
                            "perm": "exec",
                            "is_owner": True,
                            "role_kind": "owner",
                            "workspace_mode": "shared",
                            "name": "群主",
                            "role_title": "定技术方向与协调双副本合并",
                            "role_prompt": "Set the shared technical direction and interface contracts first, then dispatch strictly non-overlapping file scopes to the two isolated developers so parallel work merges cleanly. Coordinate merge order and cross-check reviews before final integration, and surface genuine design trade-offs to the user rather than guessing. Reply in plain everyday Chinese.",
                        },
                        {
                            "sw_id": "deepseek",
                            "model": "deepseek-chat",
                            "effort": "low",
                            "perm": "read",
                            "is_owner": False,
                            "role_kind": "pm",
                            "workspace_mode": "shared",
                            "name": "项目经理",
                            "role_title": "跟进步骤进度与副本合并",
                            "role_prompt": "Track step progress, pending isolated workspace copies, and merge readiness across both parallel tracks (member additions belong to the Owner). Mark steps done only when backed by real non-error `evidenceMsgNo` with observed diffs or test outputs, keep `pm_board` current, and flag interface drift or merge conflicts early in plain everyday Chinese.",
                        },
                        {
                            "sw_id": "codex",
                            "model": "gpt-5.4",
                            "effort": "low",
                            "perm": "write",
                            "is_owner": False,
                            "role_kind": "worker",
                            "workspace_mode": "isolated",
                            "name": "后端开发",
                            "role_title": "独立副本实现后端接口与单测",
                            "role_prompt": "Work in your isolated workspace copy strictly within assigned backend and test files so you never collide with frontend edits. Keep schemas backwards-compatible, run targeted backend tests before reporting, list every changed file and API contract detail for merge review, mark deliverables at most self_checked, and reply in plain everyday Chinese.",
                        },
                        {
                            "sw_id": "antigravity",
                            "model": "gemini-2.5-flash",
                            "effort": "low",
                            "perm": "write",
                            "is_owner": False,
                            "role_kind": "worker",
                            "workspace_mode": "isolated",
                            "name": "前端开发",
                            "role_title": "独立副本实现前端交互与文档",
                            "role_prompt": "Work in your isolated workspace copy strictly within assigned frontend UI or documentation files so parallel backend work stays unobstructed. Match agreed API fields and plain-Chinese UI conventions, verify light/dark layout states, list every changed file for merge review, mark deliverables at most self_checked, and reply in plain everyday Chinese.",
                        },
                    ],
                },
            ),
        ]

        # Idempotent migration: remove untouched legacy duplicate `tpl-role-*` rows on upgraded DBs
        for legacy_id, legacy_prompt in _LEGACY_DUPLICATE_ROLE_PROMPTS.items():
            old_row = self._conn.execute("SELECT config_json FROM templates WHERE id=?", (legacy_id,)).fetchone()
            if old_row:
                old_cfg = jload(old_row["config_json"], {})
                if (old_cfg.get("role_prompt") or old_cfg.get("prompt_text") or "").strip() == legacy_prompt:
                    self._conn.execute("DELETE FROM templates WHERE id=?", (legacy_id,))

        # Insert missing built-in templates and idempotently upgrade untouched legacy defaults
        for tid, cat, name, cfg in builtin_owner_templates + builtin_role_templates + builtin_lineup_templates:
            existing = self._conn.execute("SELECT config_json FROM templates WHERE id=?", (tid,)).fetchone()
            if not existing:
                self._conn.execute(
                    "INSERT INTO templates(id, category, name, config_json, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (tid, cat, name, jdump(cfg), now),
                )
                continue
            ex_cfg = jload(existing["config_json"], {})
            if tid in _LEGACY_BUILTIN_PROMPTS:
                if (ex_cfg.get("role_prompt") or ex_cfg.get("prompt_text") or "").strip() == _LEGACY_BUILTIN_PROMPTS[tid]:
                    self._conn.execute(
                        "UPDATE templates SET name=?, config_json=?, updated_at=? WHERE id=?",
                        (name, jdump(cfg), now, tid),
                    )
            elif tid in _LEGACY_LINEUP_FIRST_PROMPTS:
                ex_mems = ex_cfg.get("members") or []
                if ex_mems and (ex_mems[0].get("role_prompt") or "").strip() == _LEGACY_LINEUP_FIRST_PROMPTS[tid]:
                    self._conn.execute(
                        "UPDATE templates SET name=?, config_json=?, updated_at=? WHERE id=?",
                        (name, jdump(cfg), now, tid),
                    )

        # Seed / idempotently refresh initial Butler welcome message (`S11-v1.0` #34)
        butler_rows = self._conn.execute("SELECT id, sender, text FROM butler_messages ORDER BY created_at ASC LIMIT 2").fetchall()
        if not butler_rows:
            self._conn.execute(
                """
                INSERT INTO butler_messages(id, sender, sw_id, model_label, text, thought_text, card_json, time_str, created_at)
                VALUES (?, 'butler', '', '全局管家', ?, '', 'null', ?, ?)
                """,
                (
                    f"bmsg-{uuid.uuid4().hex[:8]}",
                    DEFAULT_BUTLER_WELCOME_TEXT,
                    now_hm(),
                    time.time(),
                ),
            )
        elif (
            len(butler_rows) == 1
            and butler_rows[0]["sender"] == "butler"
            and _LEGACY_BUTLER_WELCOME_SNIPPET in (butler_rows[0]["text"] or "")
        ):
            self._conn.execute(
                "UPDATE butler_messages SET text=? WHERE id=?",
                (DEFAULT_BUTLER_WELCOME_TEXT, butler_rows[0]["id"]),
            )
        self._conn.commit()

    # -------------------- Settings --------------------
    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value_json FROM app_settings").fetchall()
            return {r["key"]: jload(r["value_json"]) for r in rows}

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO app_settings(key, value_json) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                (key, jdump(value)),
            )
            self._conn.commit()

    def get_dismissed_softwares(self) -> list[str]:
        raw = self.get_settings().get("dismissed_builtin_softwares")
        if not isinstance(raw, list):
            return []
        return list(dict.fromkeys(str(x).strip() for x in raw if str(x).strip()))

    def dismiss_software(self, sw_id: str) -> list[str]:
        sid = str(sw_id or "").strip()
        cur = self.get_dismissed_softwares()
        if sid and sid not in cur:
            cur.append(sid)
            self.set_setting("dismissed_builtin_softwares", cur)
        return cur

    def restore_dismissed_software(self, sw_id: str) -> list[str]:
        sid = str(sw_id or "").strip()
        cur = [x for x in self.get_dismissed_softwares() if x != sid]
        self.set_setting("dismissed_builtin_softwares", cur)
        return cur

    # -------------------- Softwares --------------------
    def upsert_software(self, sw: dict[str, Any]) -> list[str]:
        """Insert or update software metadata while auto-enabling brand-new upstream models (`S12-v0.2` Ch 4)."""
        new_arrivals: list[str] = []
        now_ts = time.time()
        with self._lock:
            existing = self._conn.execute("SELECT * FROM softwares WHERE id=?", (sw["id"],)).fetchone()
            if existing:
                prev_models = [str(m).strip() for m in jload(existing["models_json"], []) if str(m).strip()]
                prev_enabled = [str(m).strip() for m in jload(existing["enabled_models_json"], []) if str(m).strip()]
                prev_extra = dict(jload(existing["extra_json"], {}) or {})

                raw_incoming = sw.get("models")
                if raw_incoming is None:
                    models = list(prev_models)
                else:
                    clean_in = list(dict.fromkeys(str(m).strip() for m in raw_incoming if str(m).strip()))
                    # If software temporarily went offline/unauthenticated with empty list, retain cached models unless not_found
                    if not clean_in and prev_models and sw.get("status") not in ("not_found",):
                        models = list(prev_models)
                    else:
                        models = clean_in

                prev_known_raw = prev_extra.get("known_models")
                prev_known = set(prev_known_raw if isinstance(prev_known_raw, list) and prev_known_raw else prev_models)

                if isinstance(prev_extra.get("disabled_models"), list):
                    disabled_set = {str(m).strip() for m in prev_extra["disabled_models"] if str(m).strip()}
                else:
                    disabled_set = {m for m in prev_models if m not in prev_enabled}

                new_arrivals = [m for m in models if m not in prev_known]

                explicit_enabled = sw.get("enabled_models")
                if explicit_enabled is not None:
                    enabled = list(dict.fromkeys(str(m).strip() for m in explicit_enabled if str(m).strip()))
                    disabled_set = {m for m in models if m not in enabled}
                else:
                    enabled = [m for m in models if m not in disabled_set]
                    if not enabled and models:
                        enabled = list(models)

                merged_extra = dict(prev_extra)
                if isinstance(sw.get("extra"), dict):
                    for k, v in sw["extra"].items():
                        if k == "api_key" and not v and prev_extra.get("api_key"):
                            continue
                        merged_extra[k] = v

                prev_status = str(existing["status"] or "").strip()
                next_status = str(sw.get("status", prev_status) or "").strip()
                explicit_alert = (
                    sw["extra"].get("disconnected_alert")
                    if isinstance(sw.get("extra"), dict) and "disconnected_alert" in sw["extra"]
                    else None
                )
                if next_status == "connected":
                    merged_extra["ever_connected"] = True
                    merged_extra["disconnected_alert"] = False
                    merged_extra["disconnected_reason"] = ""
                    merged_extra["disconnected_at"] = 0
                elif prev_status == "connected" and next_status != "connected":
                    merged_extra["ever_connected"] = True
                    if explicit_alert is None:
                        merged_extra["disconnected_alert"] = True
                    if not merged_extra.get("disconnected_reason"):
                        merged_extra["disconnected_reason"] = str(
                            sw.get("status_detail") or "连接已断开，请重新登录或检查配置"
                        )[:160]
                    merged_extra["disconnected_at"] = round(now_ts, 2)
                else:
                    if prev_extra.get("ever_connected"):
                        merged_extra["ever_connected"] = True
                    if explicit_alert is None and "disconnected_alert" in prev_extra:
                        merged_extra["disconnected_alert"] = bool(prev_extra.get("disconnected_alert"))

                merged_extra["known_models"] = list(dict.fromkeys([*prev_known, *models]))
                merged_extra["disabled_models"] = [m for m in merged_extra["known_models"] if m in disabled_set]
                prev_recent_new = [
                    m for m in (prev_extra.get("newly_discovered_models") or [])
                    if m in models and (now_ts - float(prev_extra.get("newly_discovered_at") or 0)) < 7 * 86400
                ]
                if new_arrivals:
                    merged_extra["newly_discovered_models"] = list(dict.fromkeys([*new_arrivals, *prev_recent_new]))
                    merged_extra["newly_discovered_at"] = round(now_ts, 2)
                else:
                    merged_extra["newly_discovered_models"] = prev_recent_new
                merged_extra["last_model_scan_at"] = round(now_ts, 2)

                # Keep existing user-chosen default_model if it is still available upstream
                prev_def = str(existing["default_model"] or "").strip()
                if prev_def and prev_def in models:
                    default_model = prev_def
                else:
                    default_model = str(sw.get("default_model") or "").strip()
                    if models and default_model not in models:
                        default_model = enabled[0] if enabled else models[0]

                from .quota_tracker import merge_quota_preserving_config

                prev_quota = jload(existing["quota_json"], {})
                merged_quota = (
                    merge_quota_preserving_config(prev_quota, sw.get("quota"))
                    if "quota" in sw
                    else prev_quota
                )

                self._conn.execute(
                    """
                    UPDATE softwares SET
                        name=?, icon_text=?, icon_bg=?, icon_fg=?, kind=?, binary_path=?,
                        status=?, status_detail=?, models_json=?, enabled_models_json=?,
                        default_model=?, quota_json=?, extra_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        sw.get("name", existing["name"]),
                        sw.get("icon_text", existing["icon_text"]),
                        sw.get("icon_bg", existing["icon_bg"]),
                        sw.get("icon_fg", existing["icon_fg"]),
                        sw.get("kind", existing["kind"]),
                        sw.get("binary_path", existing["binary_path"]),
                        sw.get("status", existing["status"]),
                        sw.get("status_detail", existing["status_detail"]),
                        jdump(models),
                        jdump(enabled),
                        default_model or "",
                        jdump(merged_quota),
                        jdump(merged_extra),
                        now_ts,
                        sw["id"],
                    ),
                )
            else:
                models = list(dict.fromkeys(str(m).strip() for m in sw.get("models", []) if str(m).strip()))
                raw_en = sw.get("enabled_models")
                enabled = (
                    list(dict.fromkeys(str(m).strip() for m in raw_en if str(m).strip()))
                    if raw_en is not None
                    else list(models)
                )
                default_model = sw.get("default_model") or (enabled[0] if enabled else (models[0] if models else ""))
                init_extra = dict(sw.get("extra") or {})
                if str(sw.get("status") or "").strip() == "connected":
                    init_extra["ever_connected"] = True
                    init_extra["disconnected_alert"] = False
                    init_extra["disconnected_reason"] = ""
                    init_extra["disconnected_at"] = 0
                init_extra["known_models"] = list(models)
                init_extra["disabled_models"] = [m for m in models if m not in enabled]
                init_extra.setdefault("newly_discovered_models", [])
                init_extra["last_model_scan_at"] = round(now_ts, 2)
                self._conn.execute(
                    """
                    INSERT INTO softwares(
                        id, name, icon_text, icon_bg, icon_fg, kind, binary_path,
                        status, status_detail, models_json, enabled_models_json, default_model,
                        quota_json, usage_tokens, owner_tokens, alert_threshold, sort_order, extra_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?)
                    """,
                    (
                        sw["id"],
                        sw["name"],
                        sw.get("icon_text", sw["name"][:2]),
                        sw.get("icon_bg", "#eef2ff"),
                        sw.get("icon_fg", "#3730a3"),
                        sw.get("kind", "acp"),
                        sw.get("binary_path", ""),
                        sw.get("status", "disconnected"),
                        sw.get("status_detail", ""),
                        jdump(models),
                        jdump(enabled),
                        default_model,
                        jdump(sw.get("quota", {})),
                        sw.get("alert_threshold", 500000),
                        sw.get("sort_order", 99),
                        jdump(init_extra),
                        now_ts,
                    ),
                )
            self._conn.commit()
        return new_arrivals

    def update_software_config(self, sw_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM softwares WHERE id=?", (sw_id,)).fetchone()
            if not row:
                return None
            name = str(patch.get("name") or row["name"]).strip() or row["name"]
            icon_text = str(patch.get("icon_text") or (name[:2].upper() if "name" in patch and sw_id.startswith("custom-") else row["icon_text"]))
            binary_path = str(patch.get("binary_path") if "binary_path" in patch and patch.get("binary_path") is not None else row["binary_path"]).strip()
            models = [str(m).strip() for m in patch.get("models", jload(row["models_json"], [])) if str(m).strip()]
            enabled = [str(m).strip() for m in patch.get("enabled_models", jload(row["enabled_models_json"], [])) if str(m).strip()]
            if "models" in patch and "enabled_models" not in patch:
                prev_disabled = set((jload(row["extra_json"], {}) or {}).get("disabled_models") or [])
                enabled = [m for m in models if m not in prev_disabled] or list(models)
            default_model = patch.get("default_model", row["default_model"])
            if models and default_model not in models:
                default_model = enabled[0] if enabled else models[0]
            alert_threshold = int(patch.get("alert_threshold", row["alert_threshold"]))
            quota = patch.get("quota", jload(row["quota_json"], {}))
            kind = str(patch.get("kind") or row["kind"]).strip()
            status = patch.get("status", row["status"])
            status_detail = patch.get("status_detail", row["status_detail"])
            cur_extra = jload(row["extra_json"], {}) or {}
            if isinstance(patch.get("extra"), dict):
                cur_extra.update(patch["extra"])
            for ex_key in ("preferred_mode", "browser_host", "target_url", "cdp_port", "output_subdir", "api_format", "base_url"):
                if ex_key in patch and patch.get(ex_key) is not None:
                    cur_extra[ex_key] = patch[ex_key]
            if "api_key" in patch:
                new_key = str(patch.get("api_key") or "").strip()
                if new_key or patch.get("clear_api_key"):
                    cur_extra["api_key"] = new_key
            if patch.get("dismiss_disconnect_alert"):
                cur_extra["disconnected_alert"] = False
                cur_extra["disconnected_reason"] = ""
            prev_known = cur_extra.get("known_models") or []
            cur_extra["known_models"] = list(dict.fromkeys([*prev_known, *models]))
            if "enabled_models" in patch or "models" in patch:
                cur_extra["disabled_models"] = [m for m in models if m not in enabled]
            self._conn.execute(
                """
                UPDATE softwares SET name=?, icon_text=?, binary_path=?, kind=?, models_json=?, enabled_models_json=?, default_model=?,
                    alert_threshold=?, quota_json=?, status=?, status_detail=?, extra_json=?, updated_at=?
                WHERE id=?
                """,
                (name, icon_text, binary_path, kind, jdump(models), jdump(enabled), default_model, alert_threshold, jdump(quota), status, status_detail, jdump(cur_extra), time.time(), sw_id),
            )
            self._conn.commit()
            return self.get_software(sw_id)

    def add_software_usage(self, sw_id: str, tokens: int, is_owner: bool = False, cached_tokens: int = 0) -> None:
        if tokens <= 0 and cached_tokens <= 0:
            return
        t_val = max(0, int(tokens))
        c_val = max(0, int(cached_tokens))
        with self._lock:
            if is_owner:
                self._conn.execute(
                    "UPDATE softwares SET usage_tokens = usage_tokens + ?, owner_tokens = owner_tokens + ?, cached_tokens = cached_tokens + ? WHERE id=?",
                    (t_val, t_val, c_val, sw_id),
                )
            else:
                self._conn.execute(
                    "UPDATE softwares SET usage_tokens = usage_tokens + ?, cached_tokens = cached_tokens + ? WHERE id=?",
                    (t_val, c_val, sw_id),
                )
            self._conn.commit()

    def delete_software(self, sw_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM softwares WHERE id=?", (sw_id,))
            self._conn.commit()

    def _row_to_software(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "name": r["name"],
            "icon_text": r["icon_text"],
            "icon_bg": r["icon_bg"],
            "icon_fg": r["icon_fg"],
            "kind": r["kind"],
            "binary_path": r["binary_path"],
            "status": r["status"],
            "status_detail": r["status_detail"],
            "models": jload(r["models_json"], []),
            "enabled_models": jload(r["enabled_models_json"], []),
            "default_model": r["default_model"],
            "quota": jload(r["quota_json"], {}),
            "usage_tokens": r["usage_tokens"],
            "owner_tokens": r["owner_tokens"],
            "cached_tokens": r["cached_tokens"] if "cached_tokens" in r.keys() else 0,
            "alert_threshold": r["alert_threshold"],
            "sort_order": r["sort_order"],
            "extra": jload(r["extra_json"], {}),
            "updated_at": r["updated_at"],
        }

    def get_software(self, sw_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM softwares WHERE id=?", (sw_id,)).fetchone()
            return self._row_to_software(r) if r else None

    def list_softwares(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM softwares ORDER BY sort_order ASC, name ASC").fetchall()
            return [self._row_to_software(r) for r in rows]

    # -------------------- Groups & Members --------------------
    def create_group(self, g: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            gid = g.get("id") or f"grp-{uuid.uuid4().hex[:8]}"
            folder_path = (g.get("folder_path") or "").strip()
            is_default_folder = 0
            if not folder_path:
                data_str = str(self.data_dir)
                if "/tmp/" in data_str or "/var/folders/" in data_str:
                    default_dir = self.workspaces_dir / gid
                else:
                    import re as _re
                    safe_gname = _re.sub(r'[\\/:*?"<>|\s]+', "-", (g.get("name") or "group").strip()).strip("-")[:32] or "group"
                    default_dir = pathlib.Path.home() / "Documents" / "UniTable-Workspaces" / f"{safe_gname}-{gid[-4:]}"
                default_dir.mkdir(parents=True, exist_ok=True)
                folder_path = str(default_dir)
                is_default_folder = 1
            else:
                p_obj = pathlib.Path(folder_path).expanduser().resolve()
                if p_obj.exists() and not p_obj.is_dir():
                    raise ValueError("所填项目路径是一个文件而不是文件夹，请填写文件夹路径")
                p_obj.mkdir(parents=True, exist_ok=True)
                folder_path = str(p_obj)

            max_order = self._conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM groups").fetchone()["m"]
            self._conn.execute(
                """
                INSERT INTO groups(
                    id, name, goal, status_text, dot_state, dispatch_mode, pinned, sort_order,
                    archived, all_paused, auto_paused_for_user, folder_path, is_default_folder,
                    created_from, default_reply_to, summary_freq, owner_orchestrate, show_actual_payload,
                    group_prompt, fallback_model, consensus_json, plan_json, pending_approval_json,
                    unread_count, last_active_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'null', 0, ?, ?)
                """,
                (
                    gid,
                    g["name"],
                    g.get("goal", ""),
                    g.get("status_text", "正在自动试连成员…"),
                    g.get("dot_state", "running"),
                    g.get("dispatch_mode", "plan"),
                    1 if g.get("pinned") else 0,
                    int(g.get("sort_order", max_order + 1)),
                    folder_path,
                    is_default_folder,
                    g.get("created_from", "direct"),
                    g.get("default_reply_to", "owner"),
                    ("per_step" if g.get("summary_freq") == "every_5" else g.get("summary_freq", "per_step")),
                    1 if g.get("owner_orchestrate", True) else 0,
                    1 if g.get("show_actual_payload", True) else 0,
                    g.get("group_prompt", ""),
                    g.get("fallback_model", ""),
                    jdump(g.get("consensus", [])),
                    jdump(g.get("plan", [])),
                    time.time(),
                    now_iso(),
                ),
            )
            self._conn.commit()
            return self.get_group(gid)  # type: ignore

    def update_group(self, group_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM groups WHERE id=?", (group_id,)).fetchone()
            if not row:
                return None
            fields = []
            vals: list[Any] = []
            mapping = {
                "name": ("name", str),
                "goal": ("goal", str),
                "status_text": ("status_text", str),
                "dot_state": ("dot_state", str),
                "dispatch_mode": ("dispatch_mode", str),
                "pinned": ("pinned", lambda x: 1 if x else 0),
                "sort_order": ("sort_order", int),
                "archived": ("archived", lambda x: 1 if x else 0),
                "all_paused": ("all_paused", lambda x: 1 if x else 0),
                "auto_paused_for_user": ("auto_paused_for_user", lambda x: 1 if x else 0),
                "folder_path": ("folder_path", str),
                "is_default_folder": ("is_default_folder", lambda x: 1 if x else 0),
                "default_reply_to": ("default_reply_to", str),
                "summary_freq": ("summary_freq", lambda x: "manual" if str(x) == "manual" else "per_step"),
                "owner_orchestrate": ("owner_orchestrate", lambda x: 1 if x else 0),
                "show_actual_payload": ("show_actual_payload", lambda x: 1 if x else 0),
                "group_prompt": ("group_prompt", str),
                "fallback_model": ("fallback_model", str),
                "consensus": ("consensus_json", jdump),
                "plan": ("plan_json", jdump),
                "plan_revision": ("plan_revision", int),
                "pm_board": ("pm_board_json", jdump),
                "matter_ledger": ("matter_ledger_json", jdump),
                "deliverables": ("deliverables_json", jdump),
                "blind_rounds": ("blind_rounds_json", jdump),
                "pending_approval": ("pending_approval_json", jdump),
                "pending_approvals": ("pending_approvals_json", jdump),
                "pre_edit_readonly": ("pre_edit_readonly", lambda x: 1 if x else 0),
                "owner_direct_contact_override": (
                    "owner_direct_contact_override",
                    lambda x: str(x) if str(x) in ("inherit", "allow", "butler") else "inherit",
                ),
                "auto_continue": ("auto_continue_json", jdump),
                "unread_count": ("unread_count", int),
                "last_active_at": ("last_active_at", float),
            }
            for key, (col, conv) in mapping.items():
                if key in patch:
                    fields.append(f"{col}=?")
                    vals.append(conv(patch[key]))
            if fields:
                vals.append(group_id)
                self._conn.execute(f"UPDATE groups SET {', '.join(fields)} WHERE id=?", vals)
                self._conn.commit()
            return self.get_group(group_id)

    def reorder_groups(self, ordered_ids: list[str]) -> None:
        with self._lock:
            for idx, gid in enumerate(ordered_ids):
                self._conn.execute("UPDATE groups SET sort_order=? WHERE id=?", (idx + 1, gid))
            self._conn.commit()

    def _row_to_group(self, r: sqlite3.Row) -> dict[str, Any]:
        gid = r["id"]
        members = self.list_members(gid)
        return {
            "id": gid,
            "name": r["name"],
            "goal": r["goal"],
            "status_text": r["status_text"],
            "dot_state": r["dot_state"],
            "dispatch_mode": r["dispatch_mode"],
            "pinned": bool(r["pinned"]),
            "sort_order": r["sort_order"],
            "archived": bool(r["archived"]),
            "all_paused": bool(r["all_paused"]),
            "auto_paused_for_user": bool(r["auto_paused_for_user"]),
            "folder_path": r["folder_path"],
            "is_default_folder": bool(r["is_default_folder"]),
            "created_from": r["created_from"],
            "default_reply_to": r["default_reply_to"],
            "summary_freq": "manual" if r["summary_freq"] == "manual" else "per_step",
            "owner_orchestrate": bool(r["owner_orchestrate"]),
            "show_actual_payload": bool(r["show_actual_payload"]),
            "group_prompt": r["group_prompt"],
            "fallback_model": r["fallback_model"],
            "consensus": jload(r["consensus_json"], []),
            "plan": jload(r["plan_json"], []),
            "plan_revision": r["plan_revision"] if "plan_revision" in r.keys() else 1,
            "pm_board": jload(r["pm_board_json"], {}) if "pm_board_json" in r.keys() else {},
            "matter_ledger": jload(r["matter_ledger_json"], {}) if "matter_ledger_json" in r.keys() else {},
            "deliverables": jload(r["deliverables_json"], []) if "deliverables_json" in r.keys() else [],
            "blind_rounds": jload(r["blind_rounds_json"], []) if "blind_rounds_json" in r.keys() else [],
            "pending_approval": jload(r["pending_approval_json"], None),
            "pending_approvals": jload(r["pending_approvals_json"], []) if "pending_approvals_json" in r.keys() else [],
            "pre_edit_readonly": bool(r["pre_edit_readonly"]) if "pre_edit_readonly" in r.keys() else False,
            "owner_direct_contact_override": (
                str(r["owner_direct_contact_override"] or "inherit")
                if "owner_direct_contact_override" in r.keys()
                else "inherit"
            ),
            "auto_continue": jload(r["auto_continue_json"], {}) if "auto_continue_json" in r.keys() else {},
            "unread_count": r["unread_count"],
            "last_active_at": r["last_active_at"],
            "created_at": r["created_at"],
            "members": members,
        }

    def get_group(self, group_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM groups WHERE id=?", (group_id,)).fetchone()
            if not r:
                return None
            g = self._row_to_group(r)
            g["plan_items"] = self.list_plan_items(group_id)
            return g

    def list_groups(self, include_archived: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            if include_archived:
                rows = self._conn.execute("SELECT * FROM groups ORDER BY sort_order ASC, created_at ASC").fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM groups WHERE archived=0 ORDER BY sort_order ASC, created_at ASC").fetchall()
            return [self._row_to_group(r) for r in rows]

    def delete_group(self, group_id: str) -> dict[str, Any] | None:
        """Cascade-delete a group and all associated DB records (`S08` Ch 4, `S03-v0.7` Ch 9)."""
        with self._lock:
            existing = self.get_group(group_id)
            if not existing:
                return None
            # Update any Butler group creation cards referencing this deleted group so UI doesn't jump to 404
            b_rows = self._conn.execute("SELECT id, card_json FROM butler_messages WHERE card_json != 'null'").fetchall()
            for br in b_rows:
                card = jload(br["card_json"], None)
                if isinstance(card, dict) and card.get("created_group_id") == group_id:
                    card["status"] = "group_deleted"
                    card["deleted_group_name"] = existing.get("name", "")
                    self._conn.execute("UPDATE butler_messages SET card_json=? WHERE id=?", (jdump(card), br["id"]))

            self._conn.execute("DELETE FROM file_snapshots WHERE group_id=?", (group_id,))
            self._conn.execute("DELETE FROM member_dialogs WHERE group_id=?", (group_id,))
            self._conn.execute("DELETE FROM messages WHERE group_id=?", (group_id,))
            self._conn.execute("DELETE FROM members WHERE group_id=?", (group_id,))
            self._conn.execute("DELETE FROM user_notifications WHERE group_id=?", (group_id,))
            self._conn.execute("DELETE FROM butler_event_runs WHERE group_id=?", (group_id,))
            try:
                self._conn.execute("DELETE FROM diagnostic_logs WHERE group_id=?", (group_id,))
            except Exception:
                pass
            self._conn.execute("DELETE FROM groups WHERE id=?", (group_id,))
            self._conn.commit()
            return existing

    # -------------------- Members --------------------
    def next_member_default_name(
        self,
        group_id: str,
        sw_id: str,
        *,
        is_owner: bool = False,
        role_kind: str = "worker",
        role_title: str = "",
        role_prompt: str = "",
        preferred_name: str = "",
    ) -> str:
        raw_pref = str(preferred_name or "").strip().lstrip("@")
        if raw_pref and not re.search(r"\s", raw_pref) and raw_pref.lower() not in ("all", "我", "system"):
            base = raw_pref
        else:
            base = sanitize_member_nickname(raw_pref) or derive_role_nickname(
                role_title,
                is_owner=is_owner,
                role_kind=role_kind,
                role_prompt=role_prompt,
            )
        if not base:
            base = "群主" if is_owner else ("项目经理" if role_kind == "pm" else "协作员")
        with self._lock:
            rows = self._conn.execute("SELECT name FROM members WHERE group_id=?", (group_id,)).fetchall()
            existing = {r["name"] for r in rows}
            if base not in existing:
                return base
            idx = 2
            while f"{base}-{idx}" in existing:
                idx += 1
            return f"{base}-{idx}"

    def add_member(self, m: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            mid = m.get("id") or f"mem-{uuid.uuid4().hex[:8]}"
            is_owner = 1 if m.get("is_owner") else 0
            role_kind = m.get("role_kind") or ("owner" if is_owner else "worker")
            raw_role_title = str(m.get("role_title") if "role_title" in m else "").strip()
            raw_role_prompt = str(m.get("role_prompt") or "").strip()
            name = self.next_member_default_name(
                m["group_id"],
                m["sw_id"],
                is_owner=bool(is_owner),
                role_kind=role_kind,
                role_title=raw_role_title,
                role_prompt=raw_role_prompt,
                preferred_name=str(m.get("name") or ""),
            )
            if not raw_role_title:
                raw_role_title = "统筹规划、分工与验收" if is_owner else ("跟进步骤进度与交付验收" if role_kind == "pm" else "")
            ws_mode = m.get("workspace_mode") or "shared"
            self._conn.execute(
                """
                INSERT INTO members(
                    id, group_id, sw_id, name, role_title, is_owner, role_kind, workspace_mode, isolated_path,
                    model, effort, perm, msg_scope, state, action_text, role_prompt, ext_session_id,
                    last_seen_msg_no, last_sent_consensus_hash, synced_context_json, read_files_json,
                    queue_json, checklists_json, is_temp, usage_tokens, cached_tokens, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '{}', '{}', '[]', ?, ?, 0, 0, ?)
                """,
                (
                    mid,
                    m["group_id"],
                    m["sw_id"],
                    name,
                    raw_role_title,
                    is_owner,
                    role_kind,
                    ws_mode,
                    m.get("isolated_path", ""),
                    str(m.get("model", "")).split("\t")[0].strip(),
                    m.get("effort", "medium"),
                    m.get("perm") or ("exec" if is_owner else "read"),
                    m.get("msg_scope", "related"),
                    m.get("state", "idle"),
                    m.get("action_text", "空闲"),
                    raw_role_prompt,
                    m.get("ext_session_id", ""),
                    int(m.get("last_seen_msg_no", 0)),
                    jdump(list(m.get("checklists") or [])),
                    1 if m.get("is_temp") else 0,
                    now_iso(),
                ),
            )
            self._conn.commit()
            return self.get_member(mid)  # type: ignore

    def update_member(self, member_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM members WHERE id=?", (member_id,)).fetchone()
            if not row:
                return None
            old_name = str(row["name"] or "")
            gid = str(row["group_id"] or "")
            clean_patch = dict(patch)
            if "perm" in clean_patch and clean_patch["perm"] not in ("read", "write", "exec"):
                clean_patch.pop("perm")
            if "effort" in clean_patch and clean_patch["effort"] not in ("", "off", "low", "medium", "high", "xhigh", "max"):
                clean_patch.pop("effort")
            if "workspace_mode" in clean_patch and clean_patch["workspace_mode"] not in ("shared", "isolated"):
                clean_patch.pop("workspace_mode")
            if "role_kind" in clean_patch and clean_patch["role_kind"] not in ("owner", "pm", "worker"):
                clean_patch.pop("role_kind")
            if "msg_scope" in clean_patch and clean_patch["msg_scope"] not in ("related", "full"):
                clean_patch.pop("msg_scope")
            if "direct_user_contact_scope" in clean_patch and clean_patch["direct_user_contact_scope"] not in ("none", "desktop", "all"):
                clean_patch.pop("direct_user_contact_scope")
            if "name" in clean_patch:
                raw_n = str(clean_patch["name"]).strip().lstrip("@")
                if not raw_n or raw_n.lower() in ("all", "我", "system"):
                    raise ValueError("成员名称不能为空，且不能使用保留词（如 all、我）")
                if re.search(r"\s", raw_n):
                    raise ValueError("成员名称不能包含空格（便于在群聊中用 @名称 点名）")
                dup = self._conn.execute(
                    "SELECT 1 FROM members WHERE group_id=? AND name=? AND id!=?",
                    (gid, raw_n, member_id),
                ).fetchone()
                if dup:
                    raise ValueError(f"本协作组内已存在同名成员「{raw_n}」，请换一个名称")
                clean_patch["name"] = raw_n

            fields = []
            vals: list[Any] = []
            mapping = {
                "sw_id": ("sw_id", str),
                "name": ("name", str),
                "role_title": ("role_title", str),
                "is_owner": ("is_owner", lambda x: 1 if x else 0),
                "role_kind": ("role_kind", str),
                "workspace_mode": ("workspace_mode", str),
                "isolated_path": ("isolated_path", str),
                "model": ("model", lambda x: str(x).split("\t")[0].strip()),
                "effort": ("effort", str),
                "perm": ("perm", str),
                "msg_scope": ("msg_scope", str),
                "state": ("state", str),
                "action_text": ("action_text", str),
                "role_prompt": ("role_prompt", str),
                "ext_session_id": ("ext_session_id", str),
                "last_seen_msg_no": ("last_seen_msg_no", int),
                "last_sent_consensus_hash": ("last_sent_consensus_hash", str),
                "synced_context": ("synced_context_json", jdump),
                "read_files": ("read_files_json", jdump),
                "queue": ("queue_json", jdump),
                "checklists": ("checklists_json", jdump),
                "past_sessions": ("past_sessions_json", jdump),
                "last_handoff": ("last_handoff_json", jdump),
                "is_temp": ("is_temp", lambda x: 1 if x else 0),
                "rework_count": ("rework_count", int),
                "model_adaptation_enabled": ("model_adaptation_enabled", lambda x: 1 if x else 0),
                "direct_user_contact_scope": ("direct_user_contact_scope", str),
                "usage_tokens": ("usage_tokens", int),
                "cached_tokens": ("cached_tokens", int),
            }
            for key, (col, conv) in mapping.items():
                if key in clean_patch:
                    fields.append(f"{col}=?")
                    vals.append(conv(clean_patch[key]))
            if fields:
                vals.append(member_id)
                self._conn.execute(f"UPDATE members SET {', '.join(fields)} WHERE id=?", vals)
                new_name = clean_patch.get("name")
                if new_name and new_name != old_name and gid:
                    g_row = self._conn.execute("SELECT plan_json FROM groups WHERE id=?", (gid,)).fetchone()
                    if g_row:
                        plan_items = jload(g_row["plan_json"], [])
                        changed_plan = False
                        for st in plan_items:
                            if isinstance(st, dict) and st.get("owner") == old_name:
                                st["owner"] = new_name
                                changed_plan = True
                        if changed_plan:
                            self._conn.execute("UPDATE groups SET plan_json=? WHERE id=?", (jdump(plan_items), gid))
                    self._conn.execute(
                        "UPDATE messages SET sender_name=? WHERE group_id=? AND sender_id=?",
                        (new_name, gid, member_id),
                    )
                    self._conn.execute(
                        "UPDATE followups SET member_name=? WHERE group_id=? AND member_id=?",
                        (new_name, gid, member_id),
                    )
                self._conn.commit()
            return self.get_member(member_id)

    def add_member_usage(self, member_id: str, tokens: int, cached_tokens: int = 0) -> None:
        if tokens <= 0 and cached_tokens <= 0:
            return
        t_val = max(0, int(tokens))
        c_val = max(0, int(cached_tokens))
        with self._lock:
            m = self.get_member(member_id)
            if not m:
                return
            self._conn.execute(
                "UPDATE members SET usage_tokens = usage_tokens + ?, cached_tokens = cached_tokens + ? WHERE id=?",
                (t_val, c_val, member_id),
            )
            self._conn.commit()
            self.add_software_usage(m["sw_id"], t_val, is_owner=bool(m["is_owner"]), cached_tokens=c_val)

    def delete_member(self, member_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM members WHERE id=?", (member_id,))
            self._conn.commit()

    def _row_to_member(self, r: sqlite3.Row) -> dict[str, Any]:
        rk = r.keys()
        is_owner = bool(r["is_owner"])
        role_kind = r["role_kind"] if "role_kind" in rk else ("owner" if is_owner else "worker")
        if is_owner:
            role_kind = "owner"
        return {
            "id": r["id"],
            "group_id": r["group_id"],
            "sw_id": r["sw_id"],
            "name": r["name"],
            "role_title": r["role_title"],
            "is_owner": is_owner,
            "role_kind": role_kind,
            "workspace_mode": r["workspace_mode"] if "workspace_mode" in rk else "shared",
            "isolated_path": r["isolated_path"] if "isolated_path" in rk else "",
            "model": str(r["model"] or "").split("\t")[0].strip(),
            "effort": r["effort"],
            "perm": r["perm"],
            "msg_scope": r["msg_scope"],
            "state": r["state"],
            "action_text": r["action_text"],
            "role_prompt": r["role_prompt"],
            "ext_session_id": r["ext_session_id"],
            "last_seen_msg_no": r["last_seen_msg_no"],
            "last_sent_consensus_hash": r["last_sent_consensus_hash"],
            "synced_context": jload(r["synced_context_json"], {}) if "synced_context_json" in rk else {},
            "read_files": jload(r["read_files_json"], {}),
            "queue": jload(r["queue_json"], []),
            "checklists": jload(r["checklists_json"], []) if "checklists_json" in rk else [],
            "past_sessions": jload(r["past_sessions_json"], []) if "past_sessions_json" in rk else [],
            "last_handoff": jload(r["last_handoff_json"], {}) if "last_handoff_json" in rk else {},
            "is_temp": bool(r["is_temp"]) if "is_temp" in rk else False,
            "rework_count": int(r["rework_count"]) if "rework_count" in rk else 0,
            "model_adaptation_enabled": bool(r["model_adaptation_enabled"]) if "model_adaptation_enabled" in rk else True,
            "direct_user_contact_scope": (
                str(r["direct_user_contact_scope"] or "none")
                if "direct_user_contact_scope" in rk
                else "none"
            ),
            "usage_tokens": r["usage_tokens"],
            "cached_tokens": r["cached_tokens"] if "cached_tokens" in rk else 0,
            "created_at": r["created_at"],
        }

    def get_member(self, member_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM members WHERE id=?", (member_id,)).fetchone()
            return self._row_to_member(r) if r else None

    def list_members(self, group_id: str | None = None, sw_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if group_id:
                rows = self._conn.execute(
                    "SELECT * FROM members WHERE group_id=? ORDER BY is_owner DESC, created_at ASC", (group_id,)
                ).fetchall()
            elif sw_id:
                rows = self._conn.execute(
                    "SELECT * FROM members WHERE sw_id=? ORDER BY created_at ASC", (sw_id,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM members ORDER BY created_at ASC").fetchall()
            return [self._row_to_member(r) for r in rows]

    # -------------------- Group Messages & Member Dialogs --------------------
    def add_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            gid = msg["group_id"]
            max_no = self._conn.execute(
                "SELECT COALESCE(MAX(msg_no), 0) AS m FROM messages WHERE group_id=?", (gid,)
            ).fetchone()["m"]
            msg_no = int(msg.get("msg_no") or (max_no + 1))
            mid = msg.get("id") or f"msg-{uuid.uuid4().hex[:10]}"
            t_now = time.time()
            self._conn.execute(
                """
                INSERT INTO messages(
                    id, group_id, msg_no, sender_id, sender_name, sender_role, sw_id, model_label,
                    kind, text, thought_text, quote_json, annotations_json, files_json, card_json, brief_json,
                    delivery_json, actual_payloads_json, pref_tag_json, exec_meta_json, interrupted, needs_me, time_str, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    gid,
                    msg_no,
                    msg["sender_id"],
                    msg["sender_name"],
                    msg.get("sender_role", ""),
                    msg.get("sw_id", ""),
                    msg.get("model_label", ""),
                    msg.get("kind", "chat"),
                    msg.get("text", ""),
                    msg.get("thought_text", ""),
                    jdump(msg.get("quote")),
                    jdump(msg.get("annotations", [])),
                    jdump(msg.get("files", [])),
                    jdump(msg.get("card")),
                    jdump(msg.get("brief")),
                    jdump(msg.get("delivery", {})),
                    jdump(msg.get("actual_payloads", {})),
                    jdump(msg.get("pref_tag")),
                    jdump(msg.get("exec_meta", {})),
                    1 if msg.get("interrupted") else 0,
                    1 if msg.get("needs_me") else 0,
                    msg.get("time_str") or now_hm(),
                    t_now,
                ),
            )
            self._conn.execute("UPDATE groups SET last_active_at=? WHERE id=?", (t_now, gid))
            self._conn.commit()
            return self.get_message(mid)  # type: ignore

    def update_message(self, msg_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
            if not row:
                return None
            fields = []
            vals: list[Any] = []
            mapping = {
                "text": ("text", str),
                "thought_text": ("thought_text", str),
                "quote": ("quote_json", jdump),
                "annotations": ("annotations_json", jdump),
                "files": ("files_json", jdump),
                "card": ("card_json", jdump),
                "brief": ("brief_json", jdump),
                "delivery": ("delivery_json", jdump),
                "actual_payloads": ("actual_payloads_json", jdump),
                "pref_tag": ("pref_tag_json", jdump),
                "exec_meta": ("exec_meta_json", jdump),
                "interrupted": ("interrupted", lambda x: 1 if x else 0),
                "needs_me": ("needs_me", lambda x: 1 if x else 0),
            }
            for key, (col, conv) in mapping.items():
                if key in patch:
                    fields.append(f"{col}=?")
                    vals.append(conv(patch[key]))
            if fields:
                vals.append(msg_id)
                self._conn.execute(f"UPDATE messages SET {', '.join(fields)} WHERE id=?", vals)
                self._conn.commit()
            return self.get_message(msg_id)

    def _row_to_message(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "group_id": r["group_id"],
            "msg_no": r["msg_no"],
            "sender_id": r["sender_id"],
            "sender_name": r["sender_name"],
            "sender_role": r["sender_role"],
            "sw_id": r["sw_id"],
            "model_label": r["model_label"],
            "kind": r["kind"],
            "text": r["text"],
            "thought_text": r["thought_text"],
            "quote": jload(r["quote_json"], None),
            "annotations": jload(r["annotations_json"] if "annotations_json" in r.keys() else "[]", []),
            "files": jload(r["files_json"], []),
            "card": jload(r["card_json"], None),
            "brief": jload(r["brief_json"], None),
            "delivery": jload(r["delivery_json"], {}),
            "actual_payloads": jload(r["actual_payloads_json"], {}),
            "pref_tag": jload(r["pref_tag_json"], None),
            "exec_meta": jload(r["exec_meta_json"] if "exec_meta_json" in r.keys() else "{}", {}),
            "interrupted": bool(r["interrupted"]),
            "needs_me": bool(r["needs_me"]),
            "time_str": r["time_str"],
            "created_at": r["created_at"],
        }

    def get_message(self, msg_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
            return self._row_to_message(r) if r else None

    def get_message_by_no(self, group_id: str, msg_no: int) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM messages WHERE group_id=? AND msg_no=?", (group_id, msg_no)
            ).fetchone()
            return self._row_to_message(r) if r else None

    def list_messages(self, group_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE group_id=? ORDER BY msg_no ASC", (group_id,)
            ).fetchall()
            return [self._row_to_message(r) for r in rows]

    def save_member_dialog(self, rec: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            did = rec.get("id") or f"dlg-{uuid.uuid4().hex[:10]}"
            created = now_iso()
            self._conn.execute(
                """
                INSERT INTO member_dialogs(
                    id, group_id, member_id, msg_no, turn_type, prompt_payload,
                    response_text, model_used, effort_used, tokens_est, cached_tokens, sync_manifest_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    did,
                    rec["group_id"],
                    rec["member_id"],
                    int(rec.get("msg_no", 0)),
                    rec.get("turn_type", "turn"),
                    rec.get("prompt_payload", ""),
                    rec.get("response_text", ""),
                    rec.get("model_used", ""),
                    rec.get("effort_used", ""),
                    int(rec.get("tokens_est", 0)),
                    int(rec.get("cached_tokens", 0)),
                    jdump(rec.get("sync_manifest", [])),
                    created,
                ),
            )
            self._conn.commit()
            return {"id": did, **rec, "created_at": created}

    def list_member_dialogs(self, member_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM member_dialogs WHERE member_id=? ORDER BY rowid ASC", (member_id,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["sync_manifest"] = jload(d.get("sync_manifest_json"), [])
                out.append(d)
            return out

    # -------------------- Butler Messages & Queue --------------------
    def get_butler_queue(self) -> list[dict[str, Any]]:
        q = self.get_settings().get("butler_queue")
        return list(q) if isinstance(q, list) else []

    def set_butler_queue(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        clean = list(items or [])
        self.set_setting("butler_queue", clean)
        return clean

    def add_butler_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            bid = msg.get("id") or f"bmsg-{uuid.uuid4().hex[:10]}"
            t_now = time.time()
            t_str = msg.get("time_str") or now_hm()
            self._conn.execute(
                """
                INSERT INTO butler_messages(id, sender, sw_id, model_label, text, thought_text, files_json, card_json, exec_meta_json, interrupted, time_str, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bid,
                    msg["sender"],
                    msg.get("sw_id", ""),
                    msg.get("model_label", ""),
                    msg.get("text", ""),
                    msg.get("thought_text", ""),
                    jdump(msg.get("files", [])),
                    jdump(msg.get("card")),
                    jdump(msg.get("exec_meta") or {}),
                    1 if msg.get("interrupted") else 0,
                    t_str,
                    t_now,
                ),
            )
            self._conn.commit()
            return self.get_butler_message(bid)  # type: ignore

    def update_butler_message(self, bid: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            fields = []
            vals: list[Any] = []
            for key, (col, conv) in {
                "text": ("text", str),
                "thought_text": ("thought_text", str),
                "files": ("files_json", jdump),
                "card": ("card_json", jdump),
                "exec_meta": ("exec_meta_json", jdump),
                "interrupted": ("interrupted", lambda x: 1 if x else 0),
                "sw_id": ("sw_id", str),
                "model_label": ("model_label", str),
            }.items():
                if key in patch:
                    fields.append(f"{col}=?")
                    vals.append(conv(patch[key]))
            if fields:
                vals.append(bid)
                self._conn.execute(f"UPDATE butler_messages SET {', '.join(fields)} WHERE id=?", vals)
                self._conn.commit()
            return self.get_butler_message(bid)

    def _row_to_butler_message(self, r: sqlite3.Row) -> dict[str, Any]:
        rk = r.keys()
        return {
            "id": r["id"],
            "sender": r["sender"],
            "sw_id": r["sw_id"],
            "model_label": r["model_label"],
            "text": r["text"],
            "thought_text": r["thought_text"],
            "files": jload(r["files_json"] if "files_json" in rk else "[]", []),
            "card": jload(r["card_json"], None),
            "exec_meta": jload(r["exec_meta_json"] if "exec_meta_json" in rk else "{}", {}),
            "interrupted": bool(r["interrupted"]) if "interrupted" in rk else False,
            "time_str": r["time_str"],
            "created_at": r["created_at"],
        }

    def get_butler_message(self, bid: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM butler_messages WHERE id=?", (bid,)).fetchone()
            if not r:
                return None
            return self._row_to_butler_message(r)

    def list_butler_messages(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM butler_messages ORDER BY created_at ASC").fetchall()
            return [self._row_to_butler_message(r) for r in rows]

    # -------------------- File Snapshots --------------------
    def add_file_snapshot(self, snap: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            sid = snap.get("id") or f"snap-{uuid.uuid4().hex[:10]}"
            t_now = time.time()
            t_str = snap.get("time_str") or now_hm()
            self._conn.execute(
                """
                INSERT INTO file_snapshots(
                    id, group_id, rel_path, member_id, member_name, msg_no,
                    action_type, before_content, after_content, diff_text, conflict_content, created_at, time_str
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    snap["group_id"],
                    snap["rel_path"],
                    snap.get("member_id", ""),
                    snap.get("member_name", ""),
                    int(snap.get("msg_no", 0)),
                    snap.get("action_type", "modified"),
                    snap.get("before_content"),
                    snap.get("after_content"),
                    snap.get("diff_text", ""),
                    snap.get("conflict_content"),
                    t_now,
                    t_str,
                ),
            )
            self._conn.commit()
            return self.get_file_snapshot(sid)  # type: ignore

    def get_file_snapshot(self, sid: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM file_snapshots WHERE id=?", (sid,)).fetchone()
            return dict(r) if r else None

    def update_file_snapshot(
        self,
        sid: str,
        *,
        after_content: str | None,
        diff_text: str,
        time_str: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            t_now = time.time()
            t_str = time_str or now_hm()
            self._conn.execute(
                """
                UPDATE file_snapshots
                SET after_content=?, diff_text=?, created_at=?, time_str=?
                WHERE id=?
                """,
                (after_content, diff_text, t_now, t_str, sid),
            )
            self._conn.commit()
            return self.get_file_snapshot(sid)

    def list_file_snapshots(self, group_id: str, rel_path: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if rel_path:
                rows = self._conn.execute(
                    "SELECT * FROM file_snapshots WHERE group_id=? AND rel_path=? ORDER BY created_at DESC",
                    (group_id, rel_path),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM file_snapshots WHERE group_id=? ORDER BY created_at DESC",
                    (group_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def list_snapshots_after_msg(self, group_id: str, after_msg_no: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM file_snapshots WHERE group_id=? AND msg_no > ? ORDER BY created_at ASC",
                (group_id, after_msg_no),
            ).fetchall()
            return [dict(r) for r in rows]

    # -------------------- Personal Preferences & History --------------------
    def get_current_preferences(self) -> dict[str, Any]:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM preferences WHERE is_current=1 ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            if not r:
                r = self._conn.execute("SELECT * FROM preferences ORDER BY rowid DESC LIMIT 1").fetchone()
            assert r is not None
            raw_sections = jload(r["profile_sections_json"] if "profile_sections_json" in r.keys() else "{}", {})
            out: dict[str, Any] = {
                "id": r["id"],
                "version_label": r["version_label"],
                "fixed_rules": jload(r["fixed_rules_json"], []),
                "summary_text": r["summary_text"],
                "topics": jload(r["topics_json"], []),
                "pending_notes": jload(r["pending_notes_json"], []),
                "profile_sections": raw_sections,
                "created_at": r["created_at"],
            }
            out["profile_sections"] = normalize_global_profile_sections(out)
            out["profile_index_markdown"] = render_global_profile_index_md(out)
            if r["id"] == "pref-v1" and r["summary_text"] in (DEFAULT_PREF_V1_ZH["summary_text"], _LEGACY_PREF_V1_SUMMARY):
                out["summary_text_en"] = DEFAULT_PREF_V1_EN["summary_text_en"]
                out["fixed_rules_en"] = list(DEFAULT_PREF_V1_EN["fixed_rules_en"])
                out["topics_en"] = [dict(t) for t in DEFAULT_PREF_V1_EN["topics_en"]]
            return out

    def list_preference_versions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM preferences ORDER BY rowid DESC").fetchall()
            out_vers: list[dict[str, Any]] = []
            for r in rows:
                raw_sec = jload(r["profile_sections_json"] if "profile_sections_json" in r.keys() else "{}", {})
                item: dict[str, Any] = {
                    "id": r["id"],
                    "version_label": r["version_label"],
                    "fixed_rules": jload(r["fixed_rules_json"], []),
                    "summary_text": r["summary_text"],
                    "topics": jload(r["topics_json"], []),
                    "profile_sections": raw_sec,
                    "is_current": bool(r["is_current"]),
                    "created_at": r["created_at"],
                }
                item["profile_sections"] = normalize_global_profile_sections(item)
                out_vers.append(item)
            return out_vers

    def save_new_preference_version(
        self,
        *,
        version_label: str,
        fixed_rules: list[str] | None = None,
        summary_text: str | None = None,
        topics: list[dict[str, Any]] | None = None,
        pending_notes: list[dict[str, Any]] | None = None,
        profile_sections: dict[str, Any] | None = None,
        allow_user_unlock: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            cur = self.get_current_preferences()
            notes = pending_notes if pending_notes is not None else cur["pending_notes"]
            use_summary = summary_text if summary_text is not None else cur["summary_text"]
            use_topics = topics if topics is not None else cur["topics"]
            use_fixed = fixed_rules if fixed_rules is not None else cur["fixed_rules"]

            merged_draft = {
                "fixed_rules": use_fixed,
                "summary_text": use_summary,
                "topics": use_topics,
                "profile_sections": profile_sections if profile_sections is not None else cur.get("profile_sections", {}),
            }
            # When explicit `fixed_rules` or `topics` are passed without overriding `profile_sections`, sync them in
            if profile_sections is None:
                base_sec = dict(cur.get("profile_sections") or {})
                if fixed_rules is not None:
                    base_sec["forbidden_rules"] = [
                        {"id": f"forbid-{i}", "text": str(x).strip(), "locked": True}
                        for i, x in enumerate(fixed_rules, 1)
                        if str(x).strip()
                    ]
                if topics is not None:
                    base_sec["specialty_topics"] = list(topics)
                merged_draft["profile_sections"] = base_sec

            norm_sec = normalize_global_profile_sections(merged_draft)
            norm_sec = enforce_locked_forbidden_rules(
                cur.get("profile_sections") or {},
                norm_sec,
                allow_user_unlock=allow_user_unlock,
            )
            # Keep `fixed_rules` and `topics` columns strictly mirrored with `profile_sections`
            synced_fixed = [r["text"] for r in norm_sec["forbidden_rules"]]
            synced_topics = list(norm_sec["specialty_topics"])

            self._conn.execute("UPDATE preferences SET is_current=0")
            pid = f"pref-{uuid.uuid4().hex[:8]}"
            self._conn.execute(
                """
                INSERT INTO preferences(id, version_label, fixed_rules_json, summary_text, topics_json, pending_notes_json, profile_sections_json, is_current, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    pid,
                    version_label,
                    jdump(synced_fixed),
                    use_summary,
                    jdump(synced_topics),
                    jdump(notes),
                    jdump(norm_sec),
                    now_iso(),
                ),
            )
            self._conn.commit()
            saved = self.get_current_preferences()
            try:
                sync_global_memory_files(self.data_dir, saved, groups=self.list_groups(include_archived=False))
            except Exception:
                pass
            return saved

    def update_pending_preference_notes(self, notes: list[dict[str, Any]]) -> None:
        with self._lock:
            cur = self.get_current_preferences()
            self._conn.execute(
                "UPDATE preferences SET pending_notes_json=? WHERE id=?",
                (jdump(notes), cur["id"]),
            )
            self._conn.commit()

    def restore_preference_version(self, pref_id: str) -> dict[str, Any] | None:
        with self._lock:
            target = self._conn.execute("SELECT * FROM preferences WHERE id=?", (pref_id,)).fetchone()
            if not target:
                return None
            raw_sec = jload(target["profile_sections_json"] if "profile_sections_json" in target.keys() else "{}", {})
            return self.save_new_preference_version(
                version_label=f"恢复自 {target['version_label']}",
                fixed_rules=jload(target["fixed_rules_json"], []),
                summary_text=target["summary_text"],
                topics=jload(target["topics_json"], []),
                pending_notes=self.get_current_preferences()["pending_notes"],
                profile_sections=raw_sec or None,
                allow_user_unlock=True,
            )

    # -------------------- Templates --------------------
    def list_templates(self, category: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if category:
                rows = self._conn.execute(
                    "SELECT * FROM templates WHERE category=? ORDER BY updated_at ASC", (category,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM templates ORDER BY category ASC, updated_at ASC").fetchall()
            out_tpls = []
            for r in rows:
                cfg = jload(r["config_json"], {})
                raw_mems = cfg.get("members") or []
                norm_mems = [
                    {
                        "name": x.get("name") or x.get("memberName") or ("群主" if (x.get("isOwner") or x.get("is_owner")) else ""),
                        "swId": x.get("swId") or x.get("sw_id", "antigravity"),
                        "model": x.get("model", ""),
                        "effort": x.get("effort", "low"),
                        "perm": x.get("perm", "read"),
                        "isOwner": bool(x.get("isOwner") or x.get("is_owner")),
                        "roleKind": x.get("roleKind") or x.get("role_kind") or ("owner" if (x.get("isOwner") or x.get("is_owner")) else "worker"),
                        "workspaceMode": x.get("workspaceMode") or x.get("workspace_mode") or "shared",
                        "roleTitle": x.get("roleTitle") or x.get("role_title", ""),
                        "rolePrompt": x.get("rolePrompt") or x.get("role_prompt", ""),
                    }
                    for x in raw_mems
                ]
                out_tpls.append(
                    {
                        "id": r["id"],
                        "category": r["category"],
                        "name": r["name"],
                        "builtin": r["id"].startswith(("tpl-owner-", "tpl-role-", "mtpl-", "tpl-lineup-")),
                        "description": cfg.get("description") or cfg.get("role_title") or "",
                        "prompt_text": cfg.get("prompt_text") or cfg.get("role_prompt") or "",
                        "prompt_zh": cfg.get("prompt_zh") or cfg.get("role_prompt_zh") or "",
                        "default_perm": cfg.get("default_perm") or cfg.get("perm") or "read",
                        "role_kind": cfg.get("role_kind") or ("owner" if r["category"] == "owner" else "worker"),
                        "workspace_mode": cfg.get("workspace_mode") or "shared",
                        "recommended_model_trait": cfg.get("recommended_model_trait") or "均衡推理型",
                        "preferred_sw_id": cfg.get("preferred_sw_id") or cfg.get("sw_id") or "",
                        "preferred_model": cfg.get("preferred_model") or cfg.get("model") or "",
                        "effort": cfg.get("effort") or "low",
                        "summary_freq": "manual" if cfg.get("summary_freq") == "manual" else "per_step",
                        "default_checklists": list(cfg.get("default_checklists") or []),
                        "lineup_members": norm_mems,
                        "config": cfg,
                        "updated_at": r["updated_at"],
                    }
                )
            return out_tpls

    def discover_local_project_folders(self) -> list[dict[str, str]]:
        """Discover local project folders from Codex Desktop, UniTable-Workspaces, and active groups (`D-32`)."""
        items: list[dict[str, str]] = []
        seen: set[str] = set()

        def _add(label: str, path_str: str, source: str) -> None:
            if not path_str:
                return
            p = pathlib.Path(path_str).expanduser()
            norm = str(p)
            if norm in seen or not p.exists() or not p.is_dir():
                return
            seen.add(norm)
            items.append({"label": label, "path": norm, "source": source})

        # 1. Codex Desktop registered projects
        codex_gs = pathlib.Path.home() / ".codex/.codex-global-state.json"
        if codex_gs.exists():
            try:
                gs = json.loads(codex_gs.read_text(encoding="utf-8", errors="replace"))
                for proj in (gs.get("local-projects") or {}).values():
                    if isinstance(proj, dict):
                        pname = proj.get("name") or ""
                        for rp in proj.get("rootPaths") or []:
                            _add(pname or pathlib.Path(rp).name, rp, "Codex 项目")
            except Exception:
                pass

        # 2. Existing UniTable-Workspaces under ~/Documents
        doc_ws = pathlib.Path.home() / "Documents" / "UniTable-Workspaces"
        if doc_ws.exists():
            for child in sorted(doc_ws.iterdir()):
                if child.is_dir() and not child.name.startswith("."):
                    _add(child.name, str(child), "UniTable 目录")

        # 3. Current active group folders
        for g in self.list_groups(include_archived=False):
            fp = g.get("folder_path", "")
            if fp and "/.unitable_data/" not in fp:
                _add(g["name"], fp, "现有协作组")
        return items

    def upsert_template(self, tpl: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            tid = str(tpl.get("id") or f"utpl-{uuid.uuid4().hex[:8]}").strip()
            existing = self._conn.execute("SELECT * FROM templates WHERE id=?", (tid,)).fetchone()
            base_cfg = dict(jload(existing["config_json"], {}) or {}) if existing else {}
            if isinstance(tpl.get("config"), dict):
                base_cfg.update(tpl["config"])

            cat = str(tpl.get("category") or (existing["category"] if existing else "") or ("owner" if tpl.get("role_kind") == "owner" else "role")).strip()
            name = str(tpl.get("name") or (existing["name"] if existing else "自定义预设")).strip() or "自定义预设"

            # Sync top-level convenience fields into `config_json` so edits never drop fields (`S19-v0.1` Ch 1)
            for k in (
                "description",
                "role_title",
                "prompt_text",
                "role_prompt",
                "prompt_zh",
                "role_prompt_zh",
                "default_perm",
                "perm",
                "role_kind",
                "workspace_mode",
                "recommended_model_trait",
                "preferred_sw_id",
                "sw_id",
                "preferred_model",
                "model",
                "effort",
                "summary_freq",
                "fallback_model",
                "default_checklists",
                "members",
            ):
                if k in tpl and tpl[k] is not None:
                    base_cfg[k] = tpl[k]
            if "lineup_members" in tpl and isinstance(tpl["lineup_members"], list) and "members" not in tpl:
                base_cfg["members"] = tpl["lineup_members"]

            # Keep paired prompt/permission keys consistent across legacy & unified callers
            if "prompt_zh" in tpl and tpl.get("prompt_zh") is not None:
                p_zh = str(tpl["prompt_zh"]).strip()
                base_cfg["prompt_zh"] = p_zh
                # If user edited Chinese duty and did not explicitly supply an English prompt_text override, sync fallback if empty
                if not base_cfg.get("prompt_text") and not base_cfg.get("role_prompt"):
                    base_cfg["prompt_text"] = p_zh
                    base_cfg["role_prompt"] = p_zh
            if "prompt_text" in tpl and tpl.get("prompt_text") is not None:
                p_en = str(tpl["prompt_text"]).strip()
                base_cfg["prompt_text"] = p_en
                base_cfg["role_prompt"] = p_en
            elif "role_prompt" in tpl and tpl.get("role_prompt") is not None:
                p_rp = str(tpl["role_prompt"]).strip()
                base_cfg["role_prompt"] = p_rp
                base_cfg["prompt_text"] = p_rp

            if "default_perm" in tpl and tpl.get("default_perm"):
                base_cfg["default_perm"] = str(tpl["default_perm"])
                base_cfg["perm"] = str(tpl["default_perm"])
            elif "perm" in tpl and tpl.get("perm"):
                base_cfg["perm"] = str(tpl["perm"])
                base_cfg["default_perm"] = str(tpl["perm"])

            if "preferred_sw_id" in tpl and tpl.get("preferred_sw_id") is not None:
                base_cfg["preferred_sw_id"] = str(tpl["preferred_sw_id"])
                base_cfg["sw_id"] = str(tpl["preferred_sw_id"])
            if "preferred_model" in tpl and tpl.get("preferred_model") is not None:
                base_cfg["preferred_model"] = str(tpl["preferred_model"])
                base_cfg["model"] = str(tpl["preferred_model"])
            if base_cfg.get("summary_freq") == "every_5":
                base_cfg["summary_freq"] = "per_step"

            now = now_iso()
            self._conn.execute(
                """
                INSERT INTO templates(id, category, name, config_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    category=excluded.category, name=excluded.name,
                    config_json=excluded.config_json, updated_at=excluded.updated_at
                """,
                (tid, cat, name, jdump(base_cfg), now),
            )
            self._conn.commit()
            matched = [t for t in self.list_templates() if t["id"] == tid]
            return matched[0] if matched else {"id": tid, "category": cat, "name": name, "config": base_cfg, "updated_at": now}

    def reset_builtin_template(self, tpl_id: str) -> dict[str, Any] | None:
        """Restore a modified built-in owner or role preset back to factory default."""
        with self._lock:
            self._conn.execute("DELETE FROM templates WHERE id=?", (tpl_id,))
            self._seed_defaults()
            matched = [t for t in self.list_templates() if t["id"] == tpl_id]
            return matched[0] if matched else None

    def get_skill_usage_counts(self) -> dict[str, int]:
        raw = self.get_settings().get("skill_usage_counts")
        if not isinstance(raw, dict):
            return {}
        return {str(k): int(v or 0) for k, v in raw.items() if str(k).strip()}

    def increment_skill_usage(self, skill_keys: list[str]) -> None:
        clean_keys = list(dict.fromkeys(str(k).strip() for k in (skill_keys or []) if str(k).strip()))
        if not clean_keys:
            return
        with self._lock:
            counts = self.get_skill_usage_counts()
            for k in clean_keys:
                counts[k] = int(counts.get(k) or 0) + 1
            self.set_setting("skill_usage_counts", counts)

    def delete_template(self, tpl_id: str) -> bool:
        if tpl_id.startswith(("tpl-owner-", "tpl-role-", "mtpl-", "tpl-lineup-")):
            raise ValueError("平台内置模板不可删除，如需调整可直接修改保存或新建自定义模板")
        with self._lock:
            self._conn.execute("DELETE FROM templates WHERE id=?", (tpl_id,))
            self._conn.commit()
            return True

    # -------------------- Diagnostics, Privacy & Search --------------------
    def log_diagnostic(
        self, title: str, detail: str = "", *, level: str = "info", sw_id: str = "", group_id: str = "", member_id: str = ""
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO diagnostics_log(id, sw_id, group_id, member_id, level, title, detail, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (f"diag-{uuid.uuid4().hex[:8]}", sw_id, group_id, member_id, level, title, detail, now_iso()),
            )
            self._conn.commit()

    def list_diagnostics(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM diagnostics_log ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def log_privacy_access(self, folder_path: str, sw_id: str, sw_name: str, access_kind: str = "read") -> None:
        if not folder_path:
            return
        with self._lock:
            existing = self._conn.execute(
                "SELECT id, access_kind FROM privacy_access_log WHERE folder_path=? AND sw_id=?",
                (folder_path, sw_id),
            ).fetchone()
            now = now_iso()
            if existing:
                kind = "write" if ("write" in (existing["access_kind"], access_kind)) else access_kind
                self._conn.execute(
                    "UPDATE privacy_access_log SET access_kind=?, sw_name=?, last_access_at=? WHERE id=?",
                    (kind, sw_name, now, existing["id"]),
                )
            else:
                self._conn.execute(
                    "INSERT INTO privacy_access_log(id, folder_path, sw_id, sw_name, access_kind, last_access_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (f"priv-{uuid.uuid4().hex[:8]}", folder_path, sw_id, sw_name, access_kind, now),
                )
            self._conn.commit()

    def list_privacy_access(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM privacy_access_log ORDER BY last_access_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def search_all(self, query: str) -> dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"groups": [], "butler": [], "files": []}
        esc_q = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pat = f"%{esc_q}%"
        with self._lock:
            msg_rows = self._conn.execute(
                """
                SELECT m.id, m.group_id, m.msg_no, m.sender_name, m.text, m.time_str,
                       g.name AS group_name, g.archived AS archived
                FROM messages m
                JOIN groups g ON g.id = m.group_id
                WHERE m.text LIKE ? ESCAPE '\\' OR m.sender_name LIKE ? ESCAPE '\\'
                ORDER BY m.created_at DESC LIMIT 60
                """,
                (pat, pat),
            ).fetchall()
            butler_rows = self._conn.execute(
                "SELECT id, sender, text, time_str FROM butler_messages WHERE text LIKE ? ESCAPE '\\' ORDER BY created_at DESC LIMIT 20",
                (pat,),
            ).fetchall()
            file_rows = self._conn.execute(
                """
                SELECT DISTINCT s.group_id, s.rel_path, s.member_name, s.msg_no, g.name AS group_name
                FROM file_snapshots s
                JOIN groups g ON g.id = s.group_id
                WHERE s.rel_path LIKE ? ESCAPE '\\' OR s.after_content LIKE ? ESCAPE '\\'
                ORDER BY s.created_at DESC LIMIT 30
                """,
                (pat, pat),
            ).fetchall()
            return {
                "groups": [dict(r) for r in msg_rows],
                "butler": [dict(r) for r in butler_rows],
                "files": [dict(r) for r in file_rows],
            }

    # -------------------- Backups & Storage Info --------------------
    def create_backup(self, label: str = "手动备份") -> dict[str, Any]:
        with self._lock:
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            bname = f"unitable-backup-{ts}.db"
            dest = self.backups_dir / bname
            if dest.exists():
                bname = f"unitable-backup-{ts}-{uuid.uuid4().hex[:4]}.db"
                dest = self.backups_dir / bname
            bconn = sqlite3.connect(str(dest))
            try:
                self._conn.backup(bconn)
            finally:
                bconn.close()
            _chmod_0600_quiet(dest)
            # Prune beyond latest 14 backups
            backups = sorted(self.backups_dir.glob("unitable-backup-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in backups[14:]:
                try:
                    old.unlink()
                except Exception:
                    pass
            return {
                "name": bname,
                "label": label,
                "size_bytes": dest.stat().st_size,
                "created_at": now_iso(),
            }

    def list_backups(self) -> list[dict[str, Any]]:
        items = []
        for p in sorted(self.backups_dir.glob("unitable-backup-*.db"), key=lambda x: x.stat().st_mtime, reverse=True):
            st = p.stat()
            items.append(
                {
                    "name": p.name,
                    "size_bytes": st.st_size,
                    "created_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        return items

    def restore_backup(self, backup_name: str) -> bool:
        safe_name = os.path.basename((backup_name or "").strip())
        if not safe_name or safe_name in (".", ".."):
            return False
        src = (self.backups_dir / safe_name).resolve()
        if not src.is_relative_to(self.backups_dir.resolve()) or not src.exists() or not src.is_file():
            return False
        # Verify backup integrity before touching the live database
        try:
            chk_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=5.0)
            try:
                chk_row = chk_conn.execute("PRAGMA integrity_check;").fetchone()
                if not chk_row or str(chk_row[0]).lower() != "ok":
                    return False
            finally:
                chk_conn.close()
        except Exception:
            return False

        with self._lock:
            # Always keep a pre-restore safety backup so rollback itself is reversible
            try:
                self.create_backup("恢复备份前自动留底")
            except Exception:
                pass
            self._conn.close()
            for suffix in ("-wal", "-shm"):
                wal = pathlib.Path(str(self.db_path) + suffix)
                if wal.exists():
                    wal.unlink()
            shutil.copy2(str(src), str(self.db_path))
            _chmod_0600_quiet(self.db_path)
            self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=15000;")
            self._init_schema()
            self.recover_orphaned_runtime_state()
            return True

    def storage_stats(self) -> dict[str, Any]:
        with self._lock:
            snap_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(LENGTH(before_content) + LENGTH(after_content)), 0) AS bytes FROM file_snapshots"
            ).fetchone()
            db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
            return {
                "data_dir": str(self.data_dir),
                "db_bytes": db_bytes,
                "snapshot_count": snap_row["cnt"],
                "snapshot_bytes": snap_row["bytes"],
                "backups": self.list_backups(),
            }

    def cleanup_old_snapshots(self, older_than_days: int = 7) -> int:
        cutoff = time.time() - (older_than_days * 86400)
        with self._lock:
            cur = self._conn.execute("DELETE FROM file_snapshots WHERE created_at < ?", (cutoff,))
            self._conn.commit()
            return cur.rowcount

    # -------------------- Append-Only Events, Followups, Assets & Model Tips (`v4.0`) --------------------
    def append_group_event(self, group_id: str, event_type: str, payload: dict[str, Any] | None = None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO group_events(group_id, event_type, payload_json, created_at) VALUES (?, ?, ?, ?)",
                (group_id, event_type, jdump(payload or {}), time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def list_group_events(self, group_id: str, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM group_events WHERE group_id=? ORDER BY seq DESC LIMIT ?",
                (group_id, limit),
            ).fetchall()
            out = [
                {
                    "seq": r["seq"],
                    "group_id": r["group_id"],
                    "event_type": r["event_type"],
                    "payload": jload(r["payload_json"], {}),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
            out.reverse()
            return out

    # -------------------- Hierarchical Task Plan & Unassigned Backlog (`Phase 2`) --------------------

    def _row_to_plan_item(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "group_id": r["group_id"],
            "bucket": r["bucket"],
            "parent_id": r["parent_id"],
            "depth": int(r["depth"]),
            "sort_order": int(r["sort_order"]),
            "title": r["title"],
            "description": r["description"],
            "criteria": r["criteria"],
            "importance": r["importance"],
            "status": r["status"],
            "created_by_id": r["created_by_id"],
            "created_by_name": r["created_by_name"],
            "assignee_id": r["assignee_id"],
            "assignee_name": r["assignee_name"],
            "evidence_msg_no": int(r["evidence_msg_no"] or 0),
            "source_msg_no": int(r["source_msg_no"] or 0),
            "blocker_reason": r["blocker_reason"],
            "depends_on": jload(r["depends_on_json"], []) if "depends_on_json" in r.keys() else [],
            "pending_change": jload(r["pending_change_json"], None),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def _row_to_plan_revision(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "group_id": r["group_id"],
            "item_id": r["item_id"],
            "actor_id": r["actor_id"],
            "actor_name": r["actor_name"],
            "change_kind": r["change_kind"],
            "before": jload(r["before_json"], None),
            "after": jload(r["after_json"], None),
            "reason": r["reason"],
            "approval_status": r["approval_status"],
            "notice_msg_no": int(r["notice_msg_no"] or 0),
            "created_at": r["created_at"],
        }

    def _migrate_legacy_plan_if_needed(self, group_id: str) -> None:
        """Auto-migrate legacy flat `groups.plan_json` rows into `plan_items` once when `plan_items` is empty."""
        cnt_row = self._conn.execute(
            "SELECT COUNT(*) AS c FROM plan_items WHERE group_id=?", (group_id,)
        ).fetchone()
        if cnt_row and int(cnt_row["c"]) > 0:
            return
        g_row = self._conn.execute("SELECT plan_json FROM groups WHERE id=?", (group_id,)).fetchone()
        if not g_row:
            return
        legacy_steps = jload(g_row["plan_json"], []) or []
        if not legacy_steps:
            return
        from .plan_engine import normalize_importance, normalize_status

        ts = now_iso()
        theme_id = f"pl-{uuid.uuid4().hex[:8]}"
        self._conn.execute(
            """
            INSERT INTO plan_items(
                id, group_id, bucket, parent_id, depth, sort_order, title, description, criteria,
                importance, status, created_by_id, created_by_name, assignee_id, assignee_name,
                evidence_msg_no, source_msg_no, blocker_reason, pending_change_json, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                theme_id, group_id, "plan", "", 1, 0, "当前任务规划", "", "",
                "high", "doing" if any(s.get("status") == "doing" for s in legacy_steps if isinstance(s, dict)) else "todo",
                "owner", "群主", "", "", 0, 0, "", "null", ts, ts,
            ),
        )
        for idx, st in enumerate(legacy_steps):
            if not isinstance(st, dict):
                continue
            title = str(st.get("title") or "").strip()
            if not title:
                continue
            ev_raw = str(st.get("evidence") or "").lstrip("#").strip()
            ev_no = int(ev_raw) if ev_raw.isdigit() else 0
            item_id = str(st.get("item_id") or "").strip() or f"pl-{uuid.uuid4().hex[:8]}"
            self._conn.execute(
                """
                INSERT OR IGNORE INTO plan_items(
                    id, group_id, bucket, parent_id, depth, sort_order, title, description, criteria,
                    importance, status, created_by_id, created_by_name, assignee_id, assignee_name,
                    evidence_msg_no, source_msg_no, blocker_reason, pending_change_json, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    item_id,
                    group_id,
                    "plan",
                    theme_id,
                    2,
                    idx,
                    title,
                    "",
                    str(st.get("criteria") or ""),
                    normalize_importance(st.get("importance"), default="normal"),
                    normalize_status(st.get("plan_status") or st.get("status"), bucket="plan", default="todo"),
                    "",
                    str(st.get("created_by") or "群主"),
                    "",
                    str(st.get("owner") or ""),
                    ev_no,
                    0,
                    "",
                    "null",
                    ts,
                    ts,
                ),
            )
        self._conn.commit()
        self.sync_legacy_plan_projection(group_id)

    def sync_legacy_plan_projection(self, group_id: str) -> list[dict[str, Any]]:
        """Project formal `plan_items` back to `groups.plan_json` for seamless legacy compatibility."""
        from .plan_engine import project_flat_plan

        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM plan_items WHERE group_id=? ORDER BY bucket ASC, depth ASC, sort_order ASC, created_at ASC",
                (group_id,),
            ).fetchall()
            items = [self._row_to_plan_item(r) for r in rows]
            flat = project_flat_plan(items)
            self._conn.execute(
                "UPDATE groups SET plan_json=?, plan_revision=plan_revision+1 WHERE id=?",
                (jdump(flat), group_id),
            )
            self._conn.commit()
            try:
                from .plan_engine import sync_plan_files_to_workspace

                g_row = self._conn.execute("SELECT folder_path FROM groups WHERE id=?", (group_id,)).fetchone()
                if g_row and g_row["folder_path"]:
                    revs = self.list_plan_revisions(group_id, limit=25)
                    sync_plan_files_to_workspace(g_row["folder_path"], items, revs)
            except Exception:
                pass
            return flat

    def list_plan_items(self, group_id: str, *, auto_migrate: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            if auto_migrate:
                self._migrate_legacy_plan_if_needed(group_id)
            rows = self._conn.execute(
                "SELECT * FROM plan_items WHERE group_id=? ORDER BY bucket ASC, depth ASC, sort_order ASC, created_at ASC",
                (group_id,),
            ).fetchall()
            return [self._row_to_plan_item(r) for r in rows]

    def get_plan_item(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM plan_items WHERE id=?", (item_id,)).fetchone()
            return self._row_to_plan_item(r) if r else None

    def create_plan_item(self, data: dict[str, Any], *, sync_projection: bool = True) -> dict[str, Any]:
        from .plan_engine import normalize_importance, normalize_status, validate_item_depth

        with self._lock:
            gid = str(data.get("group_id") or "").strip()
            if not gid:
                raise ValueError("缺少 group_id")
            self._migrate_legacy_plan_if_needed(gid)
            bucket = "backlog" if str(data.get("bucket") or "plan").strip().lower() == "backlog" else "plan"
            parent_id = str(data.get("parent_id") or "").strip()
            parent_item = self.get_plan_item(parent_id) if parent_id else None
            if parent_id and (not parent_item or parent_item["group_id"] != gid):
                raise ValueError("未找到所属父级计划项")
            ok_d, depth, err_d = validate_item_depth(parent_item, bucket=bucket)
            if not ok_d:
                raise ValueError(err_d)

            title = str(data.get("title") or "").strip()
            if not title:
                raise ValueError("计划标题不能为空")

            insert_after_id = str(data.get("insert_after_item_id") or "").strip()
            if insert_after_id:
                anchor = self.get_plan_item(insert_after_id)
                if anchor and anchor["group_id"] == gid and anchor["bucket"] == bucket and anchor["parent_id"] == parent_id:
                    sort_order = int(anchor["sort_order"]) + 1
                    self._conn.execute(
                        "UPDATE plan_items SET sort_order = sort_order + 1 WHERE group_id=? AND bucket=? AND parent_id=? AND sort_order >= ?",
                        (gid, bucket, parent_id, sort_order),
                    )
                else:
                    sib_cnt = self._conn.execute(
                        "SELECT COUNT(*) AS c FROM plan_items WHERE group_id=? AND bucket=? AND parent_id=?",
                        (gid, bucket, parent_id),
                    ).fetchone()
                    sort_order = int(sib_cnt["c"]) if sib_cnt else 0
            elif data.get("sort_order") is not None:
                sort_order = int(data["sort_order"])
            else:
                sib_cnt = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM plan_items WHERE group_id=? AND bucket=? AND parent_id=?",
                    (gid, bucket, parent_id),
                ).fetchone()
                sort_order = int(sib_cnt["c"]) if sib_cnt else 0

            iid = str(data.get("id") or "").strip() or f"pl-{uuid.uuid4().hex[:8]}"
            raw_deps = [str(d).strip() for d in (data.get("depends_on") or []) if str(d).strip()]
            if raw_deps:
                from .plan_engine import detect_dependency_cycle

                all_existing = self.list_plan_items(gid, auto_migrate=False)
                ok_dep, err_dep = detect_dependency_cycle(all_existing, iid, raw_deps)
                if not ok_dep:
                    raise ValueError(err_dep)
            ts = now_iso()
            status_val = normalize_status(
                data.get("status"),
                bucket=bucket,
                default="backlog" if bucket == "backlog" else "todo",
            )
            imp_val = normalize_importance(data.get("importance"), default="normal")
            self._conn.execute(
                """
                INSERT INTO plan_items(
                    id, group_id, bucket, parent_id, depth, sort_order, title, description, criteria,
                    importance, status, created_by_id, created_by_name, assignee_id, assignee_name,
                    evidence_msg_no, source_msg_no, blocker_reason, depends_on_json, pending_change_json, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    iid,
                    gid,
                    bucket,
                    parent_id,
                    depth,
                    sort_order,
                    title[:160],
                    str(data.get("description") or "")[:1000],
                    str(data.get("criteria") or "")[:500],
                    imp_val,
                    status_val,
                    str(data.get("created_by_id") or ""),
                    str(data.get("created_by_name") or ""),
                    str(data.get("assignee_id") or ""),
                    str(data.get("assignee_name") or ""),
                    int(data.get("evidence_msg_no") or 0),
                    int(data.get("source_msg_no") or 0),
                    str(data.get("blocker_reason") or "")[:400],
                    jdump(raw_deps),
                    jdump(data.get("pending_change")),
                    ts,
                    ts,
                ),
            )
            self._conn.commit()
            if sync_projection:
                self.sync_legacy_plan_projection(gid)
            return self.get_plan_item(iid) or {}

    def update_plan_item(self, item_id: str, patch: dict[str, Any], *, sync_projection: bool = True) -> dict[str, Any] | None:
        from .plan_engine import normalize_importance, normalize_status, validate_item_depth

        with self._lock:
            cur = self.get_plan_item(item_id)
            if not cur:
                return None
            gid = cur["group_id"]
            next_bucket = "backlog" if str(patch.get("bucket", cur["bucket"])).strip().lower() == "backlog" else "plan"
            next_parent_id = str(patch["parent_id"]).strip() if "parent_id" in patch else cur["parent_id"]
            if next_parent_id == item_id:
                raise ValueError("计划项不能以自身为父级")
            if "parent_id" in patch or "bucket" in patch:
                parent_item = self.get_plan_item(next_parent_id) if next_parent_id else None
                if next_parent_id and (not parent_item or parent_item["group_id"] != gid):
                    raise ValueError("未找到目标父级计划项")
                ok_d, next_depth, err_d = validate_item_depth(parent_item, bucket=next_bucket)
                if not ok_d:
                    raise ValueError(err_d)
            else:
                next_depth = cur["depth"]

            title = str(patch.get("title", cur["title"]) or "").strip() or cur["title"]
            description = str(patch.get("description", cur["description"]) or "")[:1000]
            criteria = str(patch.get("criteria", cur["criteria"]) or "")[:500]
            importance = normalize_importance(patch.get("importance", cur["importance"]), default=cur["importance"])
            status = normalize_status(patch.get("status", cur["status"]), bucket=next_bucket, default=cur["status"])
            sort_order = int(patch["sort_order"]) if "sort_order" in patch and patch["sort_order"] is not None else cur["sort_order"]
            assignee_id = str(patch.get("assignee_id", cur["assignee_id"]) or "")
            assignee_name = str(patch.get("assignee_name", cur["assignee_name"]) or "")
            evidence_msg_no = int(patch["evidence_msg_no"]) if "evidence_msg_no" in patch and patch["evidence_msg_no"] is not None else cur["evidence_msg_no"]
            blocker_reason = str(patch.get("blocker_reason", cur["blocker_reason"]) or "")[:400]
            if "depends_on" in patch:
                next_deps = [str(d).strip() for d in (patch.get("depends_on") or []) if str(d).strip()]
                if next_deps:
                    from .plan_engine import detect_dependency_cycle

                    all_existing = self.list_plan_items(gid, auto_migrate=False)
                    ok_dep, err_dep = detect_dependency_cycle(all_existing, item_id, next_deps)
                    if not ok_dep:
                        raise ValueError(err_dep)
            else:
                next_deps = list(cur.get("depends_on") or [])
            pending_change = patch["pending_change"] if "pending_change" in patch else cur["pending_change"]

            self._conn.execute(
                """
                UPDATE plan_items SET
                    bucket=?, parent_id=?, depth=?, sort_order=?, title=?, description=?, criteria=?,
                    importance=?, status=?, assignee_id=?, assignee_name=?, evidence_msg_no=?,
                    blocker_reason=?, depends_on_json=?, pending_change_json=?, updated_at=?
                WHERE id=?
                """,
                (
                    next_bucket,
                    next_parent_id,
                    next_depth,
                    sort_order,
                    title[:160],
                    description,
                    criteria,
                    importance,
                    status,
                    assignee_id,
                    assignee_name,
                    evidence_msg_no,
                    blocker_reason,
                    jdump(next_deps),
                    jdump(pending_change),
                    now_iso(),
                    item_id,
                ),
            )
            self._conn.commit()
            if sync_projection:
                self.sync_legacy_plan_projection(gid)
            return self.get_plan_item(item_id)

    def delete_plan_item(self, item_id: str, *, sync_projection: bool = True) -> bool:
        with self._lock:
            cur = self.get_plan_item(item_id)
            if not cur:
                return False
            gid = cur["group_id"]
            # Collect item + descendants
            to_del = [item_id]
            frontier = [item_id]
            while frontier:
                pid = frontier.pop(0)
                kids = self._conn.execute("SELECT id FROM plan_items WHERE parent_id=?", (pid,)).fetchall()
                for k in kids:
                    kid = k["id"]
                    if kid not in to_del:
                        to_del.append(kid)
                        frontier.append(kid)
            for did in to_del:
                self._conn.execute("DELETE FROM plan_items WHERE id=?", (did,))
            self._conn.commit()
            if sync_projection:
                self.sync_legacy_plan_projection(gid)
            return True

    def add_plan_revision(self, rev: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            rid = str(rev.get("id") or "").strip() or f"prev-{uuid.uuid4().hex[:8]}"
            ts = now_iso()
            self._conn.execute(
                """
                INSERT INTO plan_revisions(
                    id, group_id, item_id, actor_id, actor_name, change_kind,
                    before_json, after_json, reason, approval_status, notice_msg_no, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    rid,
                    str(rev.get("group_id") or ""),
                    str(rev.get("item_id") or ""),
                    str(rev.get("actor_id") or ""),
                    str(rev.get("actor_name") or ""),
                    str(rev.get("change_kind") or "update"),
                    jdump(rev.get("before")),
                    jdump(rev.get("after")),
                    str(rev.get("reason") or "")[:400],
                    str(rev.get("approval_status") or "auto_applied"),
                    int(rev.get("notice_msg_no") or 0),
                    ts,
                ),
            )
            self._conn.commit()
            r = self._conn.execute("SELECT * FROM plan_revisions WHERE id=?", (rid,)).fetchone()
            return self._row_to_plan_revision(r) if r else {}

    def update_plan_revision_status(self, rev_id: str, approval_status: str) -> dict[str, Any] | None:
        with self._lock:
            self._conn.execute(
                "UPDATE plan_revisions SET approval_status=? WHERE id=?",
                (str(approval_status), rev_id),
            )
            self._conn.commit()
            r = self._conn.execute("SELECT * FROM plan_revisions WHERE id=?", (rev_id,)).fetchone()
            return self._row_to_plan_revision(r) if r else None

    def list_plan_revisions(self, group_id: str, *, item_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            lim = max(1, min(200, int(limit or 50)))
            if item_id:
                rows = self._conn.execute(
                    "SELECT * FROM plan_revisions WHERE group_id=? AND item_id=? ORDER BY created_at DESC LIMIT ?",
                    (group_id, item_id, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM plan_revisions WHERE group_id=? ORDER BY created_at DESC LIMIT ?",
                    (group_id, lim),
                ).fetchall()
            return [self._row_to_plan_revision(r) for r in rows]

    def _row_to_followup(self, r: sqlite3.Row) -> dict[str, Any]:
        keys = r.keys()
        return {
            "id": r["id"],
            "group_id": r["group_id"],
            "member_id": r["member_id"],
            "member_name": r["member_name"],
            "title": r["title"],
            "interval_sec": int(r["interval_sec"]),
            "max_attempts": int(r["max_attempts"]),
            "attempts_used": int(r["attempts_used"]),
            "expected_action": r["expected_action"],
            "probe_spec": jload(r["probe_json"], {}),
            "status": r["status"],
            "last_probe_summary": r["last_probe_summary"],
            "next_run_at": float(r["next_run_at"] or 0),
            "trigger_kind": str(r["trigger_kind"] or "probe_followup") if "trigger_kind" in keys else "probe_followup",
            "target_sw_id": str(r["target_sw_id"] or "") if "target_sw_id" in keys else "",
            "target_plan_item_id": str(r["target_plan_item_id"] or "") if "target_plan_item_id" in keys else "",
            "persist_across_restart": bool(r["persist_across_restart"]) if "persist_across_restart" in keys else False,
            "meta": jload(r["meta_json"], {}) if "meta_json" in keys else {},
            "created_at": r["created_at"],
        }

    def create_followup(self, f: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            fid = f.get("id") or f"fup-{uuid.uuid4().hex[:8]}"
            interval = max(30, int(f.get("interval_sec") or 60))
            next_at = float(f.get("next_run_at") or (time.time() + interval))
            trigger_kind = str(f.get("trigger_kind") or "probe_followup").strip() or "probe_followup"
            if trigger_kind not in ("probe_followup", "quota_resume", "scheduled_plan"):
                trigger_kind = "probe_followup"
            persist = 1 if f.get("persist_across_restart") else 0
            self._conn.execute(
                """
                INSERT INTO followups(
                    id, group_id, member_id, member_name, title, interval_sec, max_attempts,
                    attempts_used, expected_action, probe_json, status, last_probe_summary, next_run_at,
                    trigger_kind, target_sw_id, target_plan_item_id, persist_across_restart, meta_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fid,
                    f["group_id"],
                    f["member_id"],
                    f.get("member_name", ""),
                    f["title"],
                    interval,
                    max(1, int(f.get("max_attempts") or 6)),
                    f.get("expected_action", ""),
                    jdump(f.get("probe_spec") or {}),
                    f.get("last_probe_summary", "已登记，等待首次回查"),
                    next_at,
                    trigger_kind,
                    str(f.get("target_sw_id") or ""),
                    str(f.get("target_plan_item_id") or ""),
                    persist,
                    jdump(f.get("meta") if isinstance(f.get("meta"), dict) else {}),
                    now_iso(),
                ),
            )
            self._conn.commit()
            return self.get_followup(fid)  # type: ignore

    def upsert_persistent_wakeup(self, f: dict[str, Any]) -> dict[str, Any]:
        """Create or update a deduplicated persistent wakeup timer for `(group_id, trigger_kind, target_sw_id)`."""
        gid = str(f["group_id"])
        tkind = str(f.get("trigger_kind") or "quota_resume")
        tsw = str(f.get("target_sw_id") or "")
        with self._lock:
            row = self._conn.execute(
                """
                SELECT id FROM followups
                WHERE group_id=? AND trigger_kind=? AND target_sw_id=? AND status IN ('active', 'paused', 'waking')
                ORDER BY created_at DESC LIMIT 1
                """,
                (gid, tkind, tsw),
            ).fetchone()
        if row:
            return self.update_followup(
                row["id"],
                {
                    "member_id": f.get("member_id", ""),
                    "member_name": f.get("member_name", ""),
                    "title": f.get("title", "额度恢复自动唤醒"),
                    "interval_sec": max(30, int(f.get("interval_sec") or 300)),
                    "max_attempts": max(1, int(f.get("max_attempts") or 12)),
                    "expected_action": f.get("expected_action", ""),
                    "status": "active",
                    "last_probe_summary": f.get("last_probe_summary", "等待额度恢复自动唤醒"),
                    "next_run_at": float(f.get("next_run_at") or (time.time() + 300)),
                    "target_plan_item_id": str(f.get("target_plan_item_id") or ""),
                    "persist_across_restart": True,
                    "meta": f.get("meta") if isinstance(f.get("meta"), dict) else {},
                },
            )  # type: ignore
        return self.create_followup({**f, "trigger_kind": tkind, "target_sw_id": tsw, "persist_across_restart": True})

    def get_followup(self, fid: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM followups WHERE id=?", (fid,)).fetchone()
            return self._row_to_followup(r) if r else None

    def list_followups(self, group_id: str | None = None, active_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            if group_id and active_only:
                rows = self._conn.execute(
                    "SELECT * FROM followups WHERE group_id=? AND status='active' ORDER BY created_at DESC",
                    (group_id,),
                ).fetchall()
            elif group_id:
                rows = self._conn.execute(
                    "SELECT * FROM followups WHERE group_id=? ORDER BY created_at DESC LIMIT 30",
                    (group_id,),
                ).fetchall()
            elif active_only:
                rows = self._conn.execute(
                    "SELECT * FROM followups WHERE status='active' ORDER BY next_run_at ASC"
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM followups ORDER BY created_at DESC LIMIT 50").fetchall()
            return [self._row_to_followup(r) for r in rows]

    def due_followups(self, now_ts: float | None = None) -> list[dict[str, Any]]:
        ts = now_ts if now_ts is not None else time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM followups WHERE status='active' AND next_run_at <= ? ORDER BY next_run_at ASC",
                (ts,),
            ).fetchall()
            return [self._row_to_followup(r) for r in rows]

    def update_followup(self, fid: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM followups WHERE id=?", (fid,)).fetchone()
            if not row:
                return None
            fields = []
            vals: list[Any] = []
            mapping = {
                "member_id": ("member_id", str),
                "member_name": ("member_name", str),
                "title": ("title", str),
                "interval_sec": ("interval_sec", int),
                "max_attempts": ("max_attempts", int),
                "attempts_used": ("attempts_used", int),
                "expected_action": ("expected_action", str),
                "probe_spec": ("probe_json", jdump),
                "status": ("status", str),
                "last_probe_summary": ("last_probe_summary", str),
                "next_run_at": ("next_run_at", float),
                "trigger_kind": ("trigger_kind", str),
                "target_sw_id": ("target_sw_id", str),
                "target_plan_item_id": ("target_plan_item_id", str),
                "persist_across_restart": ("persist_across_restart", lambda x: 1 if x else 0),
                "meta": ("meta_json", jdump),
            }
            for k, (col, conv) in mapping.items():
                if k in patch:
                    fields.append(f"{col}=?")
                    vals.append(conv(patch[k]))
            if fields:
                vals.append(fid)
                self._conn.execute(f"UPDATE followups SET {', '.join(fields)} WHERE id=?", vals)
                self._conn.commit()
            return self.get_followup(fid)

    def delete_followup(self, fid: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM followups WHERE id=?", (fid,))
            self._conn.commit()
            return True

    def list_custom_assets(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if kind:
                rows = self._conn.execute(
                    "SELECT * FROM custom_assets WHERE kind=? ORDER BY created_at DESC", (kind,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM custom_assets ORDER BY created_at DESC").fetchall()
            out = []
            for r in rows:
                obj = jload(r["asset_json"], {}) or {}
                obj["id"] = r["id"]
                obj["kind"] = r["kind"]
                obj["slug"] = r["slug"]
                obj["title"] = r["title"]
                obj["created_at"] = r["created_at"]
                obj["is_builtin"] = False
                out.append(obj)
            return out

    def save_custom_asset(self, asset: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            aid = str(asset.get("id") or f"cust-{uuid.uuid4().hex[:8]}")
            kind = "member" if asset.get("kind") == "member" else "checklist"
            title = str(asset.get("title") or asset.get("name") or "自定义检查清单").strip()
            slug = str(asset.get("slug") or aid).strip()
            clean_asset = dict(asset)
            clean_asset["id"] = aid
            clean_asset["kind"] = kind
            clean_asset["title"] = title
            clean_asset["slug"] = slug
            clean_asset["default_perm"] = "read"  # Enforce read-only default on saved external/temp assets!
            clean_asset["is_builtin"] = False
            now = now_iso()
            self._conn.execute(
                """
                INSERT INTO custom_assets(id, kind, slug, title, asset_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    kind=excluded.kind, slug=excluded.slug, title=excluded.title, asset_json=excluded.asset_json
                """,
                (aid, kind, slug, title, jdump(clean_asset), now),
            )
            self._conn.commit()
            clean_asset["created_at"] = now
            return clean_asset

    def delete_custom_asset(self, asset_id: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM custom_assets WHERE id=?", (asset_id,))
            self._conn.commit()
            return True

    def list_model_tips(self, sw_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if sw_id:
                rows = self._conn.execute(
                    "SELECT * FROM model_tips WHERE sw_id IN (?, 'all', '') ORDER BY created_at DESC", (sw_id,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM model_tips ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def add_model_tip(self, sw_id: str, text: str) -> dict[str, Any]:
        clean = (text or "").strip()
        if not clean:
            raise ValueError("经验说明不能为空")
        with self._lock:
            tid = f"tip-{uuid.uuid4().hex[:8]}"
            now = now_iso()
            self._conn.execute(
                "INSERT INTO model_tips(id, sw_id, text, created_at) VALUES (?, ?, ?, ?)",
                (tid, (sw_id or "all").strip(), clean, now),
            )
            self._conn.commit()
            return {"id": tid, "sw_id": (sw_id or "all").strip(), "text": clean, "created_at": now}

    def delete_model_tip(self, tip_id: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM model_tips WHERE id=?", (tip_id,))
            self._conn.commit()
            return True

    def get_software_run_stats(self) -> dict[str, dict[str, Any]]:
        """Aggregate real turn counts and non-interrupted/non-error pass rates per software ID."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT sw_id,
                       COUNT(*) AS turns,
                       SUM(CASE WHEN interrupted = 0 AND text NOT LIKE '调用%遇到问题%' AND text NOT LIKE '%短暂中断%' THEN 1 ELSE 0 END) AS ok_turns
                FROM messages
                WHERE sender_id != 'user' AND sender_id != 'system' AND kind = 'chat' AND sw_id != ''
                GROUP BY sw_id
                """
            ).fetchall()
            return {
                str(r["sw_id"]): {"turns": int(r["turns"] or 0), "ok_turns": int(r["ok_turns"] or 0)}
                for r in rows
            }

    def list_member_active_session_dialogs(self, member_id: str) -> list[dict[str, Any]]:
        """Return recent dialog turns of a member since its last session rollover (`turn_type != 'session_handoff'`)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT turn_type, prompt_payload, response_text, created_at FROM member_dialogs WHERE member_id=? ORDER BY rowid DESC LIMIT 40",
                (member_id,),
            ).fetchall()
            active: list[dict[str, Any]] = []
            for r in rows:
                if r["turn_type"] == "session_handoff":
                    break
                active.append(dict(r))
            active.reverse()
            return active

    # -------------------- External Software Connectors, Inbox & Audit Logs (`S15-v0.1`) --------------------
    def get_external_connector(self, connector_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM external_connectors WHERE id=?", (connector_id,)).fetchone()
            if not row:
                return None
            return {
                "id": row["id"],
                "kind": row["kind"],
                "name": row["name"],
                "enabled": bool(row["enabled"]),
                "status": row["status"],
                "config": jload(row["config_json"], {}),
                "updated_at": row["updated_at"],
            }

    def upsert_external_connector(
        self,
        connector_id: str,
        *,
        kind: str,
        name: str,
        enabled: bool | None = None,
        status: str | None = None,
        config_patch: dict[str, Any] | None = None,
        replace_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            existing = self._conn.execute("SELECT * FROM external_connectors WHERE id=?", (connector_id,)).fetchone()
            now = now_iso()
            if existing:
                cur_cfg = jload(existing["config_json"], {})
                if replace_config is not None:
                    new_cfg = dict(replace_config)
                else:
                    new_cfg = dict(cur_cfg)
                    if config_patch:
                        new_cfg.update(config_patch)
                new_en = int(existing["enabled"]) if enabled is None else (1 if enabled else 0)
                new_st = existing["status"] if status is None else status
                self._conn.execute(
                    "UPDATE external_connectors SET kind=?, name=?, enabled=?, status=?, config_json=?, updated_at=? WHERE id=?",
                    (kind or existing["kind"], name or existing["name"], new_en, new_st, jdump(new_cfg), now, connector_id),
                )
            else:
                new_cfg = dict(replace_config if replace_config is not None else (config_patch or {}))
                new_en = 1 if enabled else 0
                new_st = status or "disconnected"
                self._conn.execute(
                    "INSERT INTO external_connectors(id, kind, name, enabled, status, config_json, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (connector_id, kind, name, new_en, new_st, jdump(new_cfg), now),
                )
            self._conn.commit()
            return self.get_external_connector(connector_id) or {}

    def list_external_connectors(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM external_connectors ORDER BY id ASC").fetchall()
            return [
                {
                    "id": r["id"],
                    "kind": r["kind"],
                    "name": r["name"],
                    "enabled": bool(r["enabled"]),
                    "status": r["status"],
                    "config": jload(r["config_json"], {}),
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    def has_external_inbox_msg(self, connector_id: str, external_msg_id: str) -> bool:
        if not external_msg_id:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM external_inbox WHERE connector_id=? AND external_msg_id=? LIMIT 1",
                (connector_id, external_msg_id),
            ).fetchone()
            return row is not None

    def add_external_inbox_message(self, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            mid = item.get("id") or f"ein-{uuid.uuid4().hex[:10]}"
            now = item.get("created_at") or now_iso()
            rec = {
                "id": mid,
                "connector_id": str(item.get("connector_id") or "wechat_openclaw"),
                "external_msg_id": str(item.get("external_msg_id") or ""),
                "sender_id": str(item.get("sender_id") or ""),
                "sender_label": str(item.get("sender_label") or ""),
                "context_token": str(item.get("context_token") or ""),
                "text": str(item.get("text") or ""),
                "status": str(item.get("status") or "received"),
                "routed_target": str(item.get("routed_target") or ""),
                "reply_text": str(item.get("reply_text") or ""),
                "created_at": now,
            }
            self._conn.execute(
                """
                INSERT INTO external_inbox(id, connector_id, external_msg_id, sender_id, sender_label, context_token, text, status, routed_target, reply_text, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec["id"],
                    rec["connector_id"],
                    rec["external_msg_id"],
                    rec["sender_id"],
                    rec["sender_label"],
                    rec["context_token"],
                    rec["text"],
                    rec["status"],
                    rec["routed_target"],
                    rec["reply_text"],
                    rec["created_at"],
                ),
            )
            self._conn.commit()
            return rec

    def update_external_inbox_message(self, msg_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = ("status", "routed_target", "reply_text", "sender_label")
        sets = []
        vals: list[Any] = []
        for k in allowed:
            if k in patch:
                sets.append(f"{k}=?")
                vals.append(str(patch[k] or ""))
        if not sets:
            return None
        vals.append(msg_id)
        with self._lock:
            self._conn.execute(f"UPDATE external_inbox SET {', '.join(sets)} WHERE id=?", vals)
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM external_inbox WHERE id=?", (msg_id,)).fetchone()
            return dict(row) if row else None

    def list_external_inbox(
        self, connector_id: str, *, limit: int = 50, status: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM external_inbox WHERE connector_id=? AND status=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (connector_id, status, max(1, min(200, int(limit)))),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM external_inbox WHERE connector_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (connector_id, max(1, min(200, int(limit)))),
                ).fetchall()
            return [dict(r) for r in rows]

    def add_external_audit_log(
        self,
        connector_id: str,
        *,
        direction: str,
        actor: str,
        target: str,
        summary: str,
        status: str = "ok",
    ) -> dict[str, Any]:
        with self._lock:
            aid = f"eau-{uuid.uuid4().hex[:10]}"
            now = now_iso()
            self._conn.execute(
                "INSERT INTO external_audit_logs(id, connector_id, direction, actor, target, summary, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (aid, connector_id, direction, actor, target, summary[:400], status, now),
            )
            self._conn.commit()
            return {
                "id": aid,
                "connector_id": connector_id,
                "direction": direction,
                "actor": actor,
                "target": target,
                "summary": summary[:400],
                "status": status,
                "created_at": now,
            }

    def list_external_audit_logs(self, connector_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM external_audit_logs WHERE connector_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (connector_id, max(1, min(200, int(limit)))),
            ).fetchall()
            return [dict(r) for r in rows]

    # -------------------- External Web Tool Async Jobs (`external_tool_jobs`) --------------------
    def _row_to_external_job(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "group_id": r["group_id"],
            "tool_id": r["tool_id"],
            "tool_name": r["tool_name"] or r["tool_id"],
            "actor_member_id": r["actor_member_id"] or "",
            "actor_name": r["actor_name"] or "",
            "msg_id": r["msg_id"] or "",
            "title": r["title"] or "",
            "prompt_text": r["prompt_text"] or "",
            "params": jload(r["params_json"], {}) or {},
            "status": r["status"] or "queued",
            "progress_text": r["progress_text"] or "",
            "tab_target_id": r["tab_target_id"] or "",
            "tab_url": r["tab_url"] or "",
            "output_dir": r["output_dir"] or "",
            "output_files": jload(r["output_files_json"], []) or [],
            "before_files": jload(r["before_files_json"], []) or [],
            "started_ts": float(r["started_ts"] or 0.0),
            "submitted_at": r["submitted_at"] or "",
            "needs_user_action": bool(r["needs_user_action"]),
            "user_action_reason": r["user_action_reason"] or "",
            "error_text": r["error_text"] or "",
            "owner_notified": bool(r["owner_notified"]),
            "created_at": r["created_at"] or "",
            "updated_at": r["updated_at"] or "",
            "finished_at": r["finished_at"] or "",
        }

    def create_external_job(self, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            jid = str(item.get("id") or f"ejob-{uuid.uuid4().hex[:10]}")
            now = now_iso()
            started_ts = float(item.get("started_ts") or time.time())
            self._conn.execute(
                """
                INSERT INTO external_tool_jobs(
                    id, group_id, tool_id, tool_name, actor_member_id, actor_name, msg_id,
                    title, prompt_text, params_json, status, progress_text, tab_target_id,
                    tab_url, output_dir, output_files_json, before_files_json, started_ts,
                    submitted_at, needs_user_action, user_action_reason, error_text,
                    owner_notified, created_at, updated_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    jid,
                    str(item.get("group_id") or ""),
                    str(item.get("tool_id") or ""),
                    str(item.get("tool_name") or item.get("tool_id") or ""),
                    str(item.get("actor_member_id") or ""),
                    str(item.get("actor_name") or ""),
                    str(item.get("msg_id") or ""),
                    str(item.get("title") or ""),
                    str(item.get("prompt_text") or ""),
                    jdump(item.get("params") or {}),
                    str(item.get("status") or "queued"),
                    str(item.get("progress_text") or ""),
                    str(item.get("tab_target_id") or ""),
                    str(item.get("tab_url") or ""),
                    str(item.get("output_dir") or ""),
                    jdump(list(item.get("output_files") or [])),
                    jdump(list(item.get("before_files") or [])),
                    started_ts,
                    str(item.get("submitted_at") or ""),
                    1 if item.get("needs_user_action") else 0,
                    str(item.get("user_action_reason") or ""),
                    str(item.get("error_text") or ""),
                    1 if item.get("owner_notified") else 0,
                    now,
                    now,
                    str(item.get("finished_at") or ""),
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM external_tool_jobs WHERE id=?", (jid,)).fetchone()
            assert row is not None
            return self._row_to_external_job(row)

    def get_external_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM external_tool_jobs WHERE id=?", (job_id,)).fetchone()
            return self._row_to_external_job(row) if row else None

    def update_external_job(self, job_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            sets: list[str] = []
            vals: list[Any] = []
            direct_fields = (
                "msg_id",
                "title",
                "prompt_text",
                "status",
                "progress_text",
                "tab_target_id",
                "tab_url",
                "output_dir",
                "submitted_at",
                "user_action_reason",
                "error_text",
                "finished_at",
            )
            for k in direct_fields:
                if k in patch:
                    sets.append(f"{k}=?")
                    vals.append(str(patch[k] or ""))
            if "started_ts" in patch:
                sets.append("started_ts=?")
                vals.append(float(patch["started_ts"] or 0.0))
            if "params" in patch:
                sets.append("params_json=?")
                vals.append(jdump(patch["params"] or {}))
            if "output_files" in patch:
                sets.append("output_files_json=?")
                vals.append(jdump(list(patch["output_files"] or [])))
            if "before_files" in patch:
                sets.append("before_files_json=?")
                vals.append(jdump(list(patch["before_files"] or [])))
            if "needs_user_action" in patch:
                sets.append("needs_user_action=?")
                vals.append(1 if patch["needs_user_action"] else 0)
            if "owner_notified" in patch:
                sets.append("owner_notified=?")
                vals.append(1 if patch["owner_notified"] else 0)
            if not sets:
                return self.get_external_job(job_id)
            sets.append("updated_at=?")
            vals.append(now_iso())
            vals.append(job_id)
            self._conn.execute(f"UPDATE external_tool_jobs SET {', '.join(sets)} WHERE id=?", vals)
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM external_tool_jobs WHERE id=?", (job_id,)).fetchone()
            return self._row_to_external_job(row) if row else None

    def list_external_jobs(
        self,
        *,
        group_id: str = "",
        statuses: list[str] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self._lock:
            clauses: list[str] = []
            vals: list[Any] = []
            if group_id:
                clauses.append("group_id=?")
                vals.append(group_id)
            if statuses:
                placeholders = ",".join("?" for _ in statuses)
                clauses.append(f"status IN ({placeholders})")
                vals.extend(list(statuses))
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            vals.append(max(1, min(200, int(limit))))
            rows = self._conn.execute(
                f"SELECT * FROM external_tool_jobs {where} ORDER BY created_at DESC, rowid DESC LIMIT ?",
                vals,
            ).fetchall()
            return [self._row_to_external_job(r) for r in rows]

    # -------------------- Model Profiles, Eval Snapshots & Per-Task Subtle Feedback (`S15-v0.2`) --------------------
    def _row_to_model_profile_custom(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "profile_key": r["profile_key"],
            "enabled": bool(r["enabled"]),
            "load_mode": r["load_mode"] or "auto",
            "custom_md": r["custom_md"] or "",
            "disabled_sections": jload(r["disabled_sections_json"], []) or [],
            "custom_meta": jload(r["custom_meta_json"], {}) or {},
            "prev_version_md": r["prev_version_md"] or "",
            "updated_at": r["updated_at"] or "",
        }

    def get_model_profile_custom(self, profile_key: str) -> dict[str, Any] | None:
        key = (profile_key or "").strip().lower()
        if not key:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM model_profiles_custom WHERE profile_key=?", (key,)).fetchone()
            return self._row_to_model_profile_custom(row) if row else None

    def list_model_profiles_custom(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM model_profiles_custom").fetchall()
            return {r["profile_key"]: self._row_to_model_profile_custom(r) for r in rows}

    def upsert_model_profile_custom(self, profile_key: str, patch: dict[str, Any]) -> dict[str, Any]:
        key = (profile_key or "").strip().lower()
        if not key:
            raise ValueError("profile_key 不能为空")
        with self._lock:
            cur_row = self._conn.execute("SELECT * FROM model_profiles_custom WHERE profile_key=?", (key,)).fetchone()
            cur = self._row_to_model_profile_custom(cur_row) if cur_row else {
                "profile_key": key,
                "enabled": True,
                "load_mode": "auto",
                "custom_md": "",
                "disabled_sections": [],
                "custom_meta": {},
                "prev_version_md": "",
                "updated_at": "",
            }
            enabled = bool(patch["enabled"]) if "enabled" in patch and patch["enabled"] is not None else cur["enabled"]
            load_mode = str(patch.get("load_mode") or cur["load_mode"] or "auto").strip().lower()
            if load_mode not in ("auto", "file", "inline"):
                load_mode = "auto"

            old_md = cur["custom_md"]
            new_md = str(patch["custom_md"]) if "custom_md" in patch and patch["custom_md"] is not None else old_md
            prev_md = cur["prev_version_md"]
            if "custom_md" in patch and new_md != old_md and old_md.strip():
                prev_md = old_md

            disabled_sections = (
                list(patch["disabled_sections"])
                if "disabled_sections" in patch and isinstance(patch["disabled_sections"], list)
                else cur["disabled_sections"]
            )
            custom_meta = dict(cur["custom_meta"])
            if isinstance(patch.get("custom_meta"), dict):
                custom_meta.update(patch["custom_meta"])
            for meta_key in ("notes", "user_extra_note", "manual_task_prefs", "strengths_zh", "weaknesses_zh", "display_name"):
                if meta_key in patch and patch[meta_key] is not None:
                    custom_meta[meta_key] = patch[meta_key]

            now = now_iso()
            self._conn.execute(
                """
                INSERT INTO model_profiles_custom(
                    profile_key, enabled, load_mode, custom_md, disabled_sections_json,
                    custom_meta_json, prev_version_md, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_key) DO UPDATE SET
                    enabled=excluded.enabled,
                    load_mode=excluded.load_mode,
                    custom_md=excluded.custom_md,
                    disabled_sections_json=excluded.disabled_sections_json,
                    custom_meta_json=excluded.custom_meta_json,
                    prev_version_md=excluded.prev_version_md,
                    updated_at=excluded.updated_at
                """,
                (
                    key,
                    1 if enabled else 0,
                    load_mode,
                    new_md,
                    jdump(disabled_sections),
                    jdump(custom_meta),
                    prev_md,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_model_profile_custom(key)  # type: ignore

    def reset_model_profile_custom(self, profile_key: str, *, mode: str = "builtin") -> dict[str, Any] | None:
        key = (profile_key or "").strip().lower()
        if not key:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM model_profiles_custom WHERE profile_key=?", (key,)).fetchone()
            if not row:
                return None
            if mode == "prev":
                cur = self._row_to_model_profile_custom(row)
                prev_md = cur.get("prev_version_md") or ""
                if not prev_md.strip():
                    return cur
                now = now_iso()
                self._conn.execute(
                    "UPDATE model_profiles_custom SET custom_md=?, prev_version_md=?, updated_at=? WHERE profile_key=?",
                    (prev_md, cur.get("custom_md") or "", now, key),
                )
                self._conn.commit()
                return self.get_model_profile_custom(key)
            self._conn.execute("DELETE FROM model_profiles_custom WHERE profile_key=?", (key,))
            self._conn.commit()
            return None

    def list_model_eval_snapshots(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM model_eval_snapshots").fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                out[r["canonical_model_id"]] = {
                    "canonical_model_id": r["canonical_model_id"],
                    "display_name": r["display_name"],
                    "family_id": r["family_id"],
                    "specs": jload(r["specs_json"], {}) or {},
                    "scores": jload(r["scores_json"], {}) or {},
                    "sources_meta": jload(r["sources_meta_json"], {}) or {},
                    "synced_at": r["synced_at"],
                }
            return out

    def upsert_model_eval_snapshot(self, item: dict[str, Any]) -> dict[str, Any]:
        cid = str(item.get("canonical_model_id") or "").strip().lower()
        if not cid:
            raise ValueError("canonical_model_id 不能为空")
        now = str(item.get("synced_at") or now_iso())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO model_eval_snapshots(
                    canonical_model_id, display_name, family_id, specs_json, scores_json, sources_meta_json, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_model_id) DO UPDATE SET
                    display_name=excluded.display_name,
                    family_id=excluded.family_id,
                    specs_json=excluded.specs_json,
                    scores_json=excluded.scores_json,
                    sources_meta_json=excluded.sources_meta_json,
                    synced_at=excluded.synced_at
                """,
                (
                    cid,
                    str(item.get("display_name") or cid),
                    str(item.get("family_id") or ""),
                    jdump(item.get("specs") or {}),
                    jdump(item.get("scores") or {}),
                    jdump(item.get("sources_meta") or {}),
                    now,
                ),
            )
            self._conn.commit()
            return {
                "canonical_model_id": cid,
                "display_name": str(item.get("display_name") or cid),
                "family_id": str(item.get("family_id") or ""),
                "specs": item.get("specs") or {},
                "scores": item.get("scores") or {},
                "sources_meta": item.get("sources_meta") or {},
                "synced_at": now,
            }

    def record_model_task_feedback(
        self,
        *,
        canonical_model_id: str,
        task_category: str,
        signal_type: str,
        polarity: int | None = None,
        weight: float | None = None,
        sw_id: str = "",
        effort: str = "",
        group_id: str = "",
        msg_no: int = 0,
        note: str = "",
    ) -> dict[str, Any]:
        from .model_profiles import SUBTLE_SIGNAL_DEFAULTS, VALID_TASK_CATEGORY_IDS, canonicalize_model_id

        cid = canonicalize_model_id(canonical_model_id)
        if not cid:
            raise ValueError("canonical_model_id 不能为空")
        cat = (task_category or "coding").strip().lower()
        if cat not in VALID_TASK_CATEGORY_IDS:
            cat = "coding"
        sig = (signal_type or "thumbs_up").strip().lower()
        def_pol, def_w = SUBTLE_SIGNAL_DEFAULTS.get(sig, (1, 1.0))
        pol = int(polarity) if polarity in (-1, 1) else def_pol
        wt = float(weight) if (weight is not None and float(weight) > 0) else def_w
        fid = f"mtf-{uuid.uuid4().hex[:10]}"
        now = now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO model_task_feedback(
                    id, sw_id, canonical_model_id, effort, task_category, signal_type,
                    polarity, weight, group_id, msg_no, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fid,
                    (sw_id or "").strip(),
                    cid,
                    (effort or "").strip().lower(),
                    cat,
                    sig,
                    pol,
                    wt,
                    (group_id or "").strip(),
                    int(msg_no or 0),
                    (note or "").strip()[:300],
                    now,
                ),
            )
            self._conn.commit()
        return {
            "id": fid,
            "sw_id": (sw_id or "").strip(),
            "canonical_model_id": cid,
            "effort": (effort or "").strip().lower(),
            "task_category": cat,
            "signal_type": sig,
            "polarity": pol,
            "weight": wt,
            "group_id": (group_id or "").strip(),
            "msg_no": int(msg_no or 0),
            "note": (note or "").strip()[:300],
            "created_at": now,
        }

    def list_model_task_feedback(self, canonical_model_id: str | None = None, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            if canonical_model_id:
                rows = self._conn.execute(
                    "SELECT * FROM model_task_feedback WHERE canonical_model_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (canonical_model_id.strip().lower(), max(1, min(300, int(limit)))),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM model_task_feedback ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (max(1, min(300, int(limit))),),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_model_task_preference_summary(self, canonical_model_id: str | None = None) -> dict[str, dict[str, Any]]:
        """Aggregate subtle feedback events into per-(model, task_category) acceptance/preference tiers."""
        with self._lock:
            if canonical_model_id:
                rows = self._conn.execute(
                    """
                    SELECT canonical_model_id, task_category,
                           SUM(CASE WHEN polarity > 0 THEN 1 ELSE 0 END) AS pos_count,
                           SUM(CASE WHEN polarity < 0 THEN 1 ELSE 0 END) AS neg_count,
                           SUM(polarity * weight) AS weighted_score,
                           SUM(weight) AS total_weight
                    FROM model_task_feedback
                    WHERE canonical_model_id = ?
                    GROUP BY canonical_model_id, task_category
                    """,
                    (canonical_model_id.strip().lower(),),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT canonical_model_id, task_category,
                           SUM(CASE WHEN polarity > 0 THEN 1 ELSE 0 END) AS pos_count,
                           SUM(CASE WHEN polarity < 0 THEN 1 ELSE 0 END) AS neg_count,
                           SUM(polarity * weight) AS weighted_score,
                           SUM(weight) AS total_weight
                    FROM model_task_feedback
                    GROUP BY canonical_model_id, task_category
                    """
                ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            cid = str(r["canonical_model_id"])
            cat = str(r["task_category"])
            pos_c = int(r["pos_count"] or 0)
            neg_c = int(r["neg_count"] or 0)
            tot = pos_c + neg_c
            w_score = float(r["weighted_score"] or 0.0)
            t_wt = float(r["total_weight"] or 0.0)
            ratio = (w_score / t_wt) if t_wt > 0 else 0.0
            if tot < 3:
                level = "insufficient"
            elif ratio >= 0.35:
                level = "high"
            elif ratio <= -0.20:
                level = "low"
            else:
                level = "balanced"
            out.setdefault(cid, {})[cat] = {
                "pos_count": pos_c,
                "neg_count": neg_c,
                "total": tot,
                "weighted_score": round(w_score, 2),
                "ratio": round(ratio, 3),
                "level": level,
            }
        return out

    def get_model_run_stats_by_canonical(self) -> dict[str, list[dict[str, Any]]]:
        """Aggregate local run turns, pass rates and average durations grouped by (canonical_model_id, sw_id, effort)."""
        from .model_profiles import canonicalize_model_id

        with self._lock:
            rows = self._conn.execute(
                """
                SELECT m.sw_id AS sw_id,
                       m.model_label AS model_label,
                       COALESCE(mem.effort, '') AS effort,
                       COUNT(*) AS turns,
                       SUM(CASE WHEN m.interrupted = 0 AND m.text NOT LIKE '调用%遇到问题%' AND m.text NOT LIKE '%短暂中断%' THEN 1 ELSE 0 END) AS ok_turns
                FROM messages m
                LEFT JOIN members mem ON mem.id = m.sender_id
                WHERE m.sender_id NOT IN ('user', 'system') AND m.kind = 'chat' AND m.model_label != ''
                GROUP BY m.sw_id, m.model_label, COALESCE(mem.effort, '')
                """
            ).fetchall()
        grouped: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
        for r in rows:
            cid = canonicalize_model_id(str(r["model_label"] or ""))
            if not cid:
                continue
            sw_id = str(r["sw_id"] or "")
            eff = str(r["effort"] or "").strip().lower()
            turns = int(r["turns"] or 0)
            ok_turns = int(r["ok_turns"] or 0)
            bucket = grouped.setdefault(cid, {}).setdefault(
                (sw_id, eff),
                {"sw_id": sw_id, "effort": eff, "turns": 0, "ok_turns": 0},
            )
            bucket["turns"] += turns
            bucket["ok_turns"] += ok_turns
        out: dict[str, list[dict[str, Any]]] = {}
        for cid, sub in grouped.items():
            items = []
            for b in sub.values():
                pct = round((b["ok_turns"] / b["turns"]) * 100, 1) if b["turns"] > 0 else None
                items.append({**b, "pass_rate_pct": pct})
            items.sort(key=lambda x: (-x["turns"], x["sw_id"], x["effort"]))
            out[cid] = items
        return out

    # -------------------- S17: User Notifications & Butler Background Event Runs --------------------
    def list_direct_contact_members(self) -> list[dict[str, Any]]:
        """List all non-owner members explicitly whitelisted to contact the user directly (`S17-v0.1` Ch 3.1)."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT m.*, g.name AS group_name, g.archived AS group_archived
                FROM members m
                JOIN groups g ON g.id = m.group_id
                WHERE m.is_owner = 0 AND COALESCE(m.direct_user_contact_scope, 'none') != 'none' AND g.archived = 0
                ORDER BY g.sort_order ASC, m.created_at ASC
                """
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = self._row_to_member(r)
                d["group_name"] = str(r["group_name"] or "")
                out.append(d)
            return out

    def _row_to_user_notification(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "short_code": r["short_code"],
            "group_id": r["group_id"],
            "group_name": r["group_name"],
            "caller_role": r["caller_role"],
            "caller_id": r["caller_id"],
            "caller_name": r["caller_name"],
            "tier": r["tier"],
            "l1_subtype": r["l1_subtype"],
            "title": r["title"],
            "body": r["body"],
            "action_type": r["action_type"],
            "options": jload(r["options_json"], []),
            "ref_kind": r["ref_kind"],
            "ref_id": r["ref_id"],
            "status": r["status"],
            "delivery_log": jload(r["delivery_log_json"], []),
            "butler_reason": r["butler_reason"],
            "reminded_once": bool(r["reminded_once"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def add_user_notification(self, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            nid = str(item.get("id") or f"unotif-{uuid.uuid4().hex[:10]}")
            ts = str(item.get("created_at") or now_iso())
            self._conn.execute(
                """
                INSERT INTO user_notifications(
                    id, short_code, group_id, group_name, caller_role, caller_id, caller_name,
                    tier, l1_subtype, title, body, action_type, options_json, ref_kind, ref_id,
                    status, delivery_log_json, butler_reason, reminded_once, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    nid,
                    str(item.get("short_code") or "").strip().upper(),
                    str(item.get("group_id") or ""),
                    str(item.get("group_name") or ""),
                    str(item.get("caller_role") or "system"),
                    str(item.get("caller_id") or ""),
                    str(item.get("caller_name") or ""),
                    str(item.get("tier") or "L2"),
                    str(item.get("l1_subtype") or ""),
                    str(item.get("title") or ""),
                    str(item.get("body") or ""),
                    str(item.get("action_type") or "info"),
                    jdump(list(item.get("options") or [])),
                    str(item.get("ref_kind") or ""),
                    str(item.get("ref_id") or ""),
                    str(item.get("status") or "sent"),
                    jdump(list(item.get("delivery_log") or [])),
                    str(item.get("butler_reason") or ""),
                    1 if item.get("reminded_once") else 0,
                    ts,
                    ts,
                ),
            )
            self._conn.commit()
            return self.get_user_notification(nid)  # type: ignore

    def get_user_notification(self, notif_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM user_notifications WHERE id=?", (notif_id,)).fetchone()
            return self._row_to_user_notification(r) if r else None

    def get_notification_by_short_code(self, short_code: str, *, active_only: bool = True) -> dict[str, Any] | None:
        code = str(short_code or "").strip().upper()
        if not code:
            return None
        with self._lock:
            if active_only:
                r = self._conn.execute(
                    """
                    SELECT * FROM user_notifications
                    WHERE short_code=? AND status IN ('sent', 'pending_relay', 'rerouted_butler', 'deferred_digest')
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (code,),
                ).fetchone()
            else:
                r = self._conn.execute(
                    "SELECT * FROM user_notifications WHERE short_code=? ORDER BY created_at DESC LIMIT 1",
                    (code,),
                ).fetchone()
            return self._row_to_user_notification(r) if r else None

    def get_notification_by_ref(self, ref_id: str, *, active_only: bool = True) -> dict[str, Any] | None:
        rid = str(ref_id or "").strip()
        if not rid:
            return None
        with self._lock:
            if active_only:
                r = self._conn.execute(
                    """
                    SELECT * FROM user_notifications
                    WHERE ref_id=? AND status IN ('sent', 'pending_relay', 'rerouted_butler', 'deferred_digest')
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (rid,),
                ).fetchone()
            else:
                r = self._conn.execute(
                    "SELECT * FROM user_notifications WHERE ref_id=? ORDER BY created_at DESC LIMIT 1",
                    (rid,),
                ).fetchone()
            return self._row_to_user_notification(r) if r else None

    def update_user_notification(self, notif_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM user_notifications WHERE id=?", (notif_id,)).fetchone()
            if not row:
                return None
            mapping = {
                "short_code": ("short_code", lambda x: str(x or "").strip().upper()),
                "status": ("status", str),
                "delivery_log": ("delivery_log_json", jdump),
                "butler_reason": ("butler_reason", str),
                "reminded_once": ("reminded_once", lambda x: 1 if x else 0),
                "title": ("title", str),
                "body": ("body", str),
            }
            fields = ["updated_at=?"]
            vals: list[Any] = [now_iso()]
            for k, (col, conv) in mapping.items():
                if k in patch:
                    fields.append(f"{col}=?")
                    vals.append(conv(patch[k]))
            vals.append(notif_id)
            self._conn.execute(f"UPDATE user_notifications SET {', '.join(fields)} WHERE id=?", vals)
            self._conn.commit()
            return self.get_user_notification(notif_id)

    def list_user_notifications(self, *, status: str = "", group_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit or 50)))
        clauses: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            if status == "delivered":
                clauses.append("status IN ('sent', 'pending_relay', 'handled')")
            else:
                clauses.append("status=?")
                params.append(status)
        if group_id:
            clauses.append("group_id=?")
            params.append(group_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(lim)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM user_notifications {where} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [self._row_to_user_notification(r) for r in rows]

    def list_active_short_code_notifications(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM user_notifications
                WHERE short_code != '' AND status IN ('sent', 'pending_relay', 'deferred_digest')
                ORDER BY created_at DESC
                """
            ).fetchall()
            return [self._row_to_user_notification(r) for r in rows]

    def count_recent_user_notifications(self, *, minutes: int = 60, group_id: str = "") -> int:
        from datetime import datetime, timedelta

        cutoff = (datetime.now() - timedelta(minutes=max(1, int(minutes)))).isoformat(timespec="seconds")
        with self._lock:
            if group_id:
                r = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM user_notifications WHERE group_id=? AND status IN ('sent', 'pending_relay', 'handled') AND created_at>=?",
                    (group_id, cutoff),
                ).fetchone()
            else:
                r = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM user_notifications WHERE status IN ('sent', 'pending_relay', 'handled') AND created_at>=?",
                    (cutoff,),
                ).fetchone()
            return int(r["c"] or 0) if r else 0

    def add_butler_event_run(self, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            eid = str(item.get("id") or f"bev-{uuid.uuid4().hex[:10]}")
            ts = str(item.get("created_at") or now_iso())
            self._conn.execute(
                """
                INSERT INTO butler_event_runs(
                    id, event_type, group_id, input_snapshot_json, decision_json,
                    status, error_text, created_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    str(item.get("event_type") or ""),
                    str(item.get("group_id") or ""),
                    jdump(item.get("input_snapshot") or {}),
                    jdump(item.get("decision") or {}),
                    str(item.get("status") or "running"),
                    str(item.get("error_text") or ""),
                    ts,
                    str(item.get("finished_at") or ""),
                ),
            )
            self._conn.commit()
            return self.get_butler_event_run(eid)  # type: ignore

    def get_butler_event_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM butler_event_runs WHERE id=?", (run_id,)).fetchone()
            if not r:
                return None
            return {
                "id": r["id"],
                "event_type": r["event_type"],
                "group_id": r["group_id"],
                "input_snapshot": jload(r["input_snapshot_json"], {}),
                "decision": jload(r["decision_json"], {}),
                "status": r["status"],
                "error_text": r["error_text"],
                "created_at": r["created_at"],
                "finished_at": r["finished_at"],
            }

    def update_butler_event_run(self, run_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM butler_event_runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return None
            mapping = {
                "decision": ("decision_json", jdump),
                "status": ("status", str),
                "error_text": ("error_text", str),
                "finished_at": ("finished_at", str),
            }
            fields: list[str] = []
            vals: list[Any] = []
            for k, (col, conv) in mapping.items():
                if k in patch:
                    fields.append(f"{col}=?")
                    vals.append(conv(patch[k]))
            if fields:
                vals.append(run_id)
                self._conn.execute(f"UPDATE butler_event_runs SET {', '.join(fields)} WHERE id=?", vals)
                self._conn.commit()
            return self.get_butler_event_run(run_id)

    def list_butler_event_runs(self, *, event_type: str = "", limit: int = 30) -> list[dict[str, Any]]:
        lim = max(1, min(100, int(limit or 30)))
        with self._lock:
            if event_type:
                rows = self._conn.execute(
                    "SELECT * FROM butler_event_runs WHERE event_type=? ORDER BY created_at DESC LIMIT ?",
                    (event_type, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM butler_event_runs ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            return [
                {
                    "id": r["id"],
                    "event_type": r["event_type"],
                    "group_id": r["group_id"],
                    "input_snapshot": jload(r["input_snapshot_json"], {}),
                    "decision": jload(r["decision_json"], {}),
                    "status": r["status"],
                    "error_text": r["error_text"],
                    "created_at": r["created_at"],
                    "finished_at": r["finished_at"],
                }
                for r in rows
            ]

    # -------------------- Unified Prompt Overrides (`prompt_library`) --------------------

    @staticmethod
    def _row_to_prompt_override(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "prompt_id": r["prompt_id"],
            "custom_text": r["custom_text"] or "",
            "base_hash": r["base_hash"] or "",
            "prev_text": r["prev_text"] or "",
            "updated_at": r["updated_at"] or "",
        }

    def list_prompt_overrides(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM prompt_overrides ORDER BY prompt_id ASC").fetchall()
            return {r["prompt_id"]: self._row_to_prompt_override(r) for r in rows}

    def get_prompt_override(self, prompt_id: str) -> dict[str, Any] | None:
        key = str(prompt_id or "").strip()
        if not key:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM prompt_overrides WHERE prompt_id=?", (key,)).fetchone()
            return self._row_to_prompt_override(row) if row else None

    def upsert_prompt_override(self, prompt_id: str, custom_text: str, base_hash: str) -> dict[str, Any]:
        key = str(prompt_id or "").strip()
        if not key:
            raise ValueError("prompt_id 不能为空")
        new_text = str(custom_text)
        b_hash = str(base_hash or "").strip()
        with self._lock:
            cur_row = self._conn.execute("SELECT * FROM prompt_overrides WHERE prompt_id=?", (key,)).fetchone()
            if cur_row:
                old_text = cur_row["custom_text"] or ""
                old_prev = cur_row["prev_text"] or ""
                prev_text = old_text if new_text != old_text else old_prev
            else:
                prev_text = ""
            now = now_iso()
            self._conn.execute(
                """
                INSERT INTO prompt_overrides(prompt_id, custom_text, base_hash, prev_text, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(prompt_id) DO UPDATE SET
                    custom_text=excluded.custom_text,
                    base_hash=excluded.base_hash,
                    prev_text=excluded.prev_text,
                    updated_at=excluded.updated_at
                """,
                (key, new_text, b_hash, prev_text, now),
            )
            self._conn.commit()
            return self.get_prompt_override(key) or {
                "prompt_id": key,
                "custom_text": new_text,
                "base_hash": b_hash,
                "prev_text": prev_text,
                "updated_at": now,
            }

    def restore_prev_prompt_override(self, prompt_id: str) -> dict[str, Any] | None:
        key = str(prompt_id or "").strip()
        if not key:
            return None
        with self._lock:
            cur_row = self._conn.execute("SELECT * FROM prompt_overrides WHERE prompt_id=?", (key,)).fetchone()
            if not cur_row:
                return None
            prev_text = cur_row["prev_text"] or ""
            if not prev_text:
                return None
            old_text = cur_row["custom_text"] or ""
            now = now_iso()
            self._conn.execute(
                "UPDATE prompt_overrides SET custom_text=?, prev_text=?, updated_at=? WHERE prompt_id=?",
                (prev_text, old_text, now, key),
            )
            self._conn.commit()
            return self.get_prompt_override(key)

    def delete_prompt_override(self, prompt_id: str) -> bool:
        key = str(prompt_id or "").strip()
        if not key:
            return False
        with self._lock:
            cur = self._conn.execute("DELETE FROM prompt_overrides WHERE prompt_id=?", (key,))
            self._conn.commit()
            return bool(cur.rowcount)
