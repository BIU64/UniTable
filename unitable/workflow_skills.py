"""Workflow Skills registry, state tracker, and Global Butler SOP loader.

Workflow Skills are condition-triggered or on-demand guided procedures listed under
Settings -> 4. Tools -> Workflow Skills. Unlike static text checklists, they pair
concise step-by-step instructions with interactive inline Butler setup cards
(`butler_scan_card`, `butler_api_key_card`, `butler_wechat_card`,
`butler_settings_jump_card`) so the user can finish setup, rebinding, or recovery
directly inside the Global Butler conversation without exposing secrets to any LLM.
"""

from __future__ import annotations

import re
from typing import Any

from .db import UniTableDB, now_iso

WORKFLOW_STATE_SETTING_KEY = "workflow_skills_state"

VALID_WORKFLOW_STATUSES = ("pending", "in_progress", "completed", "skipped")


BUILTIN_WORKFLOW_SKILLS: list[dict[str, Any]] = [
    {
        "id": "wf_first_time_onboarding",
        "title_zh": "新用户首次上手配置",
        "title_en": "First-Time Onboarding Setup",
        "trigger_mode": "once_auto",
        "trigger_label_zh": "首次使用自动触发一次",
        "trigger_label_en": "Auto-runs once on first setup",
        "trigger_condition_zh": "连上首个 AI 后自动开启一次（可随时跳过或日后重新运行）；老用户已有协作组时不会自动打扰。",
        "trigger_condition_en": "Triggers once automatically after connecting your first AI (skippable and re-runnable); stays silent if groups already exist.",
        "summary_zh": "由全局管家按顺序带新用户核对已连 AI 软件、按需补接 API 或微信通道、记录首批个人习惯，并创建第一个协作组。",
        "summary_en": "Guides new users through verifying connected AIs, optionally adding APIs or WeChat, setting initial preferences, and creating their first group.",
        "cards": [
            "butler_scan_card",
            "butler_api_key_card",
            "butler_wechat_card",
            "butler_group_card",
        ],
        "steps_zh": [
            "展示当前本机已扫描到的 AI 软件与可用模型，确认主力软件并按需补接 API 接口",
            "询问是否需要手机远程提醒与审批，若需要则直接弹出微信扫码绑定卡",
            "用 2~3 个简短问题了解常用语言与回复风格，建立初始《我的个人偏好》",
            "邀请用户说一件手头正在做的事，现场生成第一个协作组建组卡",
        ],
        "steps_en": [
            "Show detected local AI tools and optionally open the encrypted API quick-add card",
            "Ask if mobile alerts/approvals are needed and render the inline WeChat QR card on demand",
            "Confirm 2–3 baseline preferences (language, style, edit caution)",
            "Invite the user to share a real task and propose their first collaboration group",
        ],
        "intent_keywords": (
            "新手引导",
            "首次配置",
            "初始化配置",
            "重新引导",
            "怎么上手",
            "onboarding",
            "first time setup",
        ),
        "default_opening_card": "butler_scan_card",
        "prompt_doc": (
            "# Workflow Skill: 新用户首次上手配置 (`wf_first_time_onboarding`)\n\n"
            "- **Goal**: Help a brand-new user finish initial UniTable setup smoothly inside Global Butler chat in 3–4 short turns.\n"
            "- **Rules**:\n"
            "  1. Keep each turn short, plain Chinese (or match user language), and never dump a wall of text.\n"
            "  2. Step 1 (AI Connection): Emit `butler_scan_card` so the user sees connected local tools and can rescan or jump to adding an API key (`butler_api_key_card`). Never ask the user to paste an API key into chat text—always use `butler_api_key_card`.\n"
            "  3. Step 2 (Remote WeChat Channel, optional): Ask if they want WeChat alerts & remote approvals. Only if interested, emit `butler_wechat_card` so they can scan the QR right inside chat.\n"
            "  4. Step 3 (Initial Preferences & First Group): Ask 1–2 practical preference questions (e.g., concise vs detailed replies, conservative code edits) and invite them to name one real task to create their first group via `butler_group_card`.\n"
            "  5. If the user says skip/later, acknowledge politely and stop the guide immediately.\n"
        ),
    },
    {
        "id": "wf_wechat_channel_setup",
        "title_zh": "微信通道绑定、换绑与排查",
        "title_en": "WeChat Channel Bind, Rebind & Troubleshoot",
        "trigger_mode": "on_demand",
        "trigger_label_zh": "按需触发（对话提及或点此运行）",
        "trigger_label_en": "On demand (chat mention or manual run)",
        "trigger_condition_zh": "当用户提到绑定微信、换绑微信号、断开重连、或收不到微信提醒时触发。",
        "trigger_condition_en": "Triggers when the user asks to bind, rebind, disconnect, or troubleshoot WeChat notifications.",
        "summary_zh": "直接在全局管家对话内展示微信连接状态、生成扫码绑定/换绑二维码、发测试消息，并支持一键直达「6. 通知与远程沟通」。",
        "summary_en": "Renders an inline WeChat QR bind/rebind & test-send card inside Global Butler and links directly to notification channel ordering.",
        "cards": ["butler_wechat_card", "butler_settings_jump_card"],
        "steps_zh": [
            "在对话内弹出微信连接卡片，清晰展示当前绑定状态与回复令牌是否就绪",
            "支持一键生成本地扫码二维码、重新扫码换绑或先断开并清除旧凭证",
            "绑定后提示用微信给机器人发一条消息建立回复通道，并可点卡内按钮发测试消息",
            "按需提供跳转按钮直达「6. 通知与远程沟通」调整通知顺序与免打扰时段",
        ],
        "steps_en": [
            "Render the inline WeChat card showing live status and reply-channel readiness",
            "Let the user scan a local QR code, rebind to a new account, or disconnect credentials",
            "Remind them to send one message from WeChat to activate outbound replies and run a test send",
            "Offer a one-click jump to Notifications & Remote Channels for priority and quiet hours",
        ],
        "intent_keywords": (
            "绑定微信",
            "换绑微信",
            "微信换绑",
            "微信通道",
            "微信二维码",
            "微信收不到",
            "断开微信",
            "wechat bind",
            "rebind wechat",
        ),
        "default_opening_card": "butler_wechat_card",
        "prompt_doc": (
            "# Workflow Skill: 微信通道绑定、换绑与排查 (`wf_wechat_channel_setup`)\n\n"
            "- **Goal**: Let the user bind, rebind, disconnect, or test WeChat (OpenClaw official channel) right inside Global Butler chat.\n"
            "- **Rules**:\n"
            "  1. **Never tell the user you cannot help rebind WeChat.** Immediately emit `butler_wechat_card` using the exact fenced JSON block below so the user can inspect status, generate/refresh a local QR code, disconnect old credentials, or send a test notice right inside chat:\n"
            "```unitable-action\n"
            '{"type":"butler_wechat_card","title":"微信（OpenClaw 官方通道）绑定与换绑","subtitle":"可直接点「重新扫码换绑」或先「断开并清除凭证」再绑定新微信号。","showNotificationsJump":true}\n'
            "```\n"
            "  2. Remind the user clearly: after binding a new WeChat account, send any one message from mobile WeChat to the bot so the outbound reply token is activated.\n"
            "  3. If they only want to adjust notification priority or quiet hours, you can emit `butler_settings_jump_card` targeting `notifications`.\n"
        ),
    },
    {
        "id": "wf_software_connect_repair",
        "title_zh": "新增 AI 接入与掉线排查",
        "title_en": "Add AI Provider & Repair Disconnections",
        "trigger_mode": "condition_auto",
        "trigger_label_zh": "掉线或 0 连接时自动建议",
        "trigger_label_en": "Auto-suggested on 0 connected or disconnect",
        "trigger_condition_zh": "当本机可用 AI 数量为 0、检测到常用软件掉线，或用户想新增模型接口/API Key 时触发。",
        "trigger_condition_en": "Triggers when 0 AIs are connected, a connected tool goes offline, or the user wants to add a new API provider.",
        "summary_zh": "在对话中直接展示本机扫描结果与安全 API 密钥填写卡（密钥直连本机保存，绝不进入 AI 对话），帮用户快速接入或恢复软件连接。",
        "summary_en": "Provides an inline local software scan card and a local-only encrypted API key form so users can add or repair providers without exposing secrets to chat.",
        "cards": ["butler_scan_card", "butler_api_key_card", "butler_settings_jump_card"],
        "steps_zh": [
            "弹出本机软件扫描结果卡，标出已连接、待登录与掉线原因",
            "如要接入云端模型或本地服务（DeepSeek / Claude / Ollama 等），弹出安全 API 填写卡",
            "所有密钥仅由页面提交给本机服务保存，绝不写入聊天消息或发送给模型",
            "连接完成后可一键跳转到「1. 模型与用量」勾选开放给协作组的模型",
        ],
        "steps_en": [
            "Display the inline local scan card highlighting connected, needs-login, and disconnected tools",
            "Open the local-only API quick-add card when adding cloud or local HTTP endpoints",
            "Keep API keys strictly outside chat text and LLM prompts",
            "Offer a direct jump to 1. Models & Usage to pick enabled models",
        ],
        "intent_keywords": (
            "接入新",
            "添加模型",
            "填api",
            "填 api",
            "api key",
            "apikey",
            "扫描本机",
            "软件掉线",
            "连不上",
            "重新连接",
            "add provider",
            "connect ai",
        ),
        "default_opening_card": "butler_scan_card",
        "prompt_doc": (
            "# Workflow Skill: 新增 AI 接入与掉线排查 (`wf_software_connect_repair`)\n\n"
            "- **Goal**: Help the user discover local AI tools, repair a disconnected tool, or add a compatible API provider safely.\n"
            "- **Rules**:\n"
            "  1. Never ask the user to paste an API key or secret token in chat text.\n"
            "  2. If checking local tools or fixing a disconnect, emit `butler_scan_card`:\n"
            "```unitable-action\n"
            '{"type":"butler_scan_card","title":"本机 AI 软件扫描与连接状态","showApiShortcut":true}\n'
            "```\n"
            "  3. If the user wants to add DeepSeek, Anthropic Claude, Volcengine, Hunyuan, xAI, OpenRouter, Ollama, LM Studio, or any custom API endpoint, emit `butler_api_key_card` (with optional `preset`):\n"
            "```unitable-action\n"
            '{"type":"butler_api_key_card","title":"安全接入兼容 API 接口","preset":"deepseek_api"}\n'
            "```\n"
            "  4. If they need fine-grained model selection or usage stats, emit `butler_settings_jump_card` targeting `models`.\n"
        ),
    },
    {
        "id": "wf_team_setup_guide",
        "title_zh": "按场景快速组建协作组",
        "title_en": "Scenario-Based Team Setup Guide",
        "trigger_mode": "on_demand",
        "trigger_label_zh": "按需触发（点此运行或描述复杂任务）",
        "trigger_label_en": "On demand (manual run or complex task)",
        "trigger_condition_zh": "当用户想按“多方案对比 / 写代码加独立核查 / 深度调研”等常见场景快速拉起合适阵容时触发。",
        "trigger_condition_en": "Triggers when the user wants guided member selection for code review, multi-option research, or long-form drafting.",
        "summary_zh": "结合当前已连接的本机软件特点，引导用户确认任务边界与成员分工，一键产出可编辑的协作组建组卡片。",
        "summary_en": "Matches currently connected models to a realistic 1–3 member roster and emits an editable group-creation card.",
        "cards": ["butler_group_card", "choice_card"],
        "steps_zh": [
            "确认任务属于单人快速处理、双人写+查配合，还是多视角独立对比",
            "只从当前已连接的软件里匹配合适模型，控制人数与 Token 成本",
            "生成可微调的建组确认卡，用户点一下即可开组",
        ],
        "steps_en": [
            "Classify the task scale (solo, writer+verifier pair, or multi-perspective comparison)",
            "Assign only currently connected providers with sensible permission tiers",
            "Emit an editable `butler_group_card` for one-click creation",
        ],
        "intent_keywords": (
            "搭建协作组",
            "配队",
            "组建团队",
            "推荐阵容",
            "建组向导",
            "team setup",
        ),
        "default_opening_card": "",
        "prompt_doc": (
            "# Workflow Skill: 按场景快速组建协作组 (`wf_team_setup_guide`)\n\n"
            "- **Goal**: Guide the user to pick the right lightweight roster for their task using only connected providers.\n"
            "- **Rules**:\n"
            "  1. Ask at most 2 concise clarifying questions (using `choice_card` when helpful) if scope or deliverable is unclear.\n"
            "  2. Once clear, emit `butler_group_card` with 1–3 well-justified members and realistic `read`/`write`/`exec` permissions.\n"
        ),
    },
    {
        "id": "wf_backup_and_migration",
        "title_zh": "本地数据备份与迁移向导",
        "title_en": "Local Backup & Migration Guide",
        "trigger_mode": "on_demand",
        "trigger_label_zh": "按需触发（换电脑、升级或备份前）",
        "trigger_label_en": "On demand (before upgrades or machine moves)",
        "trigger_condition_zh": "当用户准备升级版本、更换电脑、或需要手动备份与核对本地数据目录时触发。",
        "trigger_condition_en": "Triggers when the user wants to back up data, move to a new machine, or verify storage paths.",
        "summary_zh": "引导用户在升级或换机前检查独立数据目录、执行一次手动备份，并直达「7. 通用、备份与诊断」完成核对。",
        "summary_en": "Guides safe backup and storage verification before upgrading or moving machines, with a direct jump to Backup & Diagnostics.",
        "cards": ["butler_settings_jump_card"],
        "steps_zh": [
            "说明代码目录与独立用户数据目录分家原则，避免升级覆盖协作组和微信凭证",
            "弹出直达卡片跳到「7. 通用、备份与诊断 → 数据存储与备份」执行即时备份",
            "提醒换机或新目录启动前先停止旧进程，防止多实例争抢同一数据目录",
        ],
        "steps_en": [
            "Explain keeping user data directory separate from code folders before upgrading",
            "Emit a jump card directly to 7. General, Backup & Diagnostics -> Storage & Backup",
            "Remind the user to stop old server instances before starting a new copy",
        ],
        "intent_keywords": (
            "备份数据",
            "数据迁移",
            "换电脑",
            "升级版本",
            "导出备份",
            "backup",
            "migrate data",
        ),
        "default_opening_card": "butler_settings_jump_card",
        "prompt_doc": (
            "# Workflow Skill: 本地数据备份与迁移向导 (`wf_backup_and_migration`)\n\n"
            "- **Goal**: Walk the user through safe backup and clean migration without losing groups, preferences, or WeChat credentials.\n"
            "- **Rules**:\n"
            "  1. Emit `butler_settings_jump_card` targeting `system` / `backup` so the user can trigger an immediate backup or inspect storage paths.\n"
            "  2. Remind them to keep code and user data in separate folders (`--data-dir`) and stop older server processes before starting a new version.\n"
        ),
    },
]


def _builtin_map() -> dict[str, dict[str, Any]]:
    return {w["id"]: w for w in BUILTIN_WORKFLOW_SKILLS}


def get_workflow_skill_definition(wf_id: str) -> dict[str, Any] | None:
    return _builtin_map().get(str(wf_id or "").strip())


def get_workflow_skills_state_map(db: UniTableDB) -> dict[str, dict[str, Any]]:
    raw = (db.get_settings() or {}).get(WORKFLOW_STATE_SETTING_KEY, {})
    return dict(raw) if isinstance(raw, dict) else {}


def set_workflow_skill_state(
    db: UniTableDB,
    wf_id: str,
    *,
    enabled: bool | None = None,
    status: str | None = None,
    increment_runs: bool = False,
) -> dict[str, Any]:
    clean_id = str(wf_id or "").strip()
    if clean_id not in _builtin_map():
        raise ValueError(f"未知的 Workflow Skill：{clean_id}")
    state_map = get_workflow_skills_state_map(db)
    cur = dict(state_map.get(clean_id) or {})
    if "enabled" not in cur:
        cur["enabled"] = True
    if "status" not in cur:
        cur["status"] = "pending"
    if "run_count" not in cur:
        cur["run_count"] = 0

    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if status is not None:
        st = str(status).strip().lower()
        if st not in VALID_WORKFLOW_STATUSES:
            raise ValueError(f"不支持的流程状态：{st}")
        cur["status"] = st
        if st == "completed":
            cur["completed_at"] = now_iso()
    if increment_runs:
        cur["run_count"] = int(cur.get("run_count") or 0) + 1
        cur["last_run_at"] = now_iso()
    cur["updated_at"] = now_iso()

    state_map[clean_id] = cur
    db.set_setting(WORKFLOW_STATE_SETTING_KEY, state_map)
    return cur


def list_workflow_skills(
    db: UniTableDB,
    *,
    softwares: list[dict[str, Any]] | None = None,
    wechat_status: dict[str, Any] | None = None,
    groups: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return full Workflow Skills catalog enriched with live state and auto-trigger readiness."""
    state_map = get_workflow_skills_state_map(db)
    sws = softwares if softwares is not None else db.list_softwares()
    grps = groups if groups is not None else db.list_groups()
    wx = wechat_status or {}
    connected_count = sum(1 for s in sws if s.get("status") == "connected")
    has_disconnect_alert = any(bool((s.get("extra") or {}).get("disconnected_alert")) for s in sws)
    active_group_count = sum(1 for g in grps if not g.get("archived"))

    out: list[dict[str, Any]] = []
    for item in BUILTIN_WORKFLOW_SKILLS:
        wid = item["id"]
        st = dict(state_map.get(wid) or {})
        enabled = bool(st.get("enabled", True))
        status = str(st.get("status") or "pending")
        if status not in VALID_WORKFLOW_STATUSES:
            status = "pending"

        auto_ready = False
        auto_reason_zh = ""
        auto_reason_en = ""
        if enabled:
            if wid == "wf_first_time_onboarding":
                if status == "pending" and connected_count > 0 and active_group_count == 0:
                    auto_ready = True
                    auto_reason_zh = "已连上首个 AI 且尚未创建协作组，可立即开始首次上手配置"
                    auto_reason_en = "First AI connected and no groups yet; ready for onboarding"
            elif wid == "wf_software_connect_repair":
                if connected_count == 0:
                    auto_ready = True
                    auto_reason_zh = "当前暂无已连接的 AI 软件"
                    auto_reason_en = "No AI software connected yet"
                elif has_disconnect_alert:
                    auto_ready = True
                    auto_reason_zh = "检测到有常用 AI 软件掉线，建议排查重连"
                    auto_reason_en = "A connected AI tool went offline"
            elif wid == "wf_wechat_channel_setup":
                if not (wx.get("status") == "connected" and wx.get("has_token")):
                    auto_reason_zh = "当前尚未绑定微信通道"
                    auto_reason_en = "WeChat channel is not bound yet"

        out.append(
            {
                "id": wid,
                "category": "workflow_skills",
                "title_zh": item["title_zh"],
                "title_en": item["title_en"],
                "trigger_mode": item["trigger_mode"],
                "trigger_label_zh": item["trigger_label_zh"],
                "trigger_label_en": item["trigger_label_en"],
                "trigger_condition_zh": item["trigger_condition_zh"],
                "trigger_condition_en": item["trigger_condition_en"],
                "summary_zh": item["summary_zh"],
                "summary_en": item["summary_en"],
                "cards": list(item["cards"]),
                "steps_zh": list(item["steps_zh"]),
                "steps_en": list(item["steps_en"]),
                "enabled": enabled,
                "status": status,
                "run_count": int(st.get("run_count") or 0),
                "last_run_at": str(st.get("last_run_at") or ""),
                "completed_at": str(st.get("completed_at") or ""),
                "auto_ready": auto_ready,
                "auto_reason_zh": auto_reason_zh,
                "auto_reason_en": auto_reason_en,
            }
        )
    return out


def match_workflow_skill_for_text(user_text: str, enabled_ids: set[str]) -> dict[str, Any] | None:
    """Detect whether a user message clearly asks for one of the enabled Workflow Skills."""
    low = re.sub(r"\s+", " ", (user_text or "").strip().lower())
    if not low:
        return None
    for item in BUILTIN_WORKFLOW_SKILLS:
        if item["id"] not in enabled_ids:
            continue
        for kw in item.get("intent_keywords") or ():
            if kw.lower() in low:
                return item
    return None


def get_matched_enabled_workflow(
    db: UniTableDB,
    user_text: str,
    *,
    softwares: list[dict[str, Any]] | None = None,
    wechat_status: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Return the matched enabled Workflow Skill definition for `user_text`, if any."""
    items = list_workflow_skills(db, softwares=softwares, wechat_status=wechat_status)
    enabled_ids = {it["id"] for it in items if it.get("enabled")}
    return match_workflow_skill_for_text(user_text, enabled_ids)


def build_butler_workflow_skills_prompt_block(
    db: UniTableDB,
    *,
    user_text: str = "",
    softwares: list[dict[str, Any]] | None = None,
    wechat_status: dict[str, Any] | None = None,
    groups: list[dict[str, Any]] | None = None,
    active_workflow_id: str = "",
) -> str:
    """Build compact Workflow Skills catalog + full SOP for any matched or active workflow."""
    items = list_workflow_skills(db, softwares=softwares, wechat_status=wechat_status, groups=groups)
    enabled_items = [it for it in items if it["enabled"]]
    if not enabled_items:
        return ""
    enabled_ids = {it["id"] for it in enabled_items}

    lines = [
        "[Built-in Workflow Skills (Settings -> 4. Tools -> Workflow Skills)]",
        "When a user request or system state matches an enabled Workflow Skill below, follow its steps and use the interactive inline Butler setup cards (`butler_scan_card`, `butler_api_key_card`, `butler_wechat_card`, `butler_settings_jump_card`) instead of asking the user to hunt through menus or paste secrets into chat:",
    ]
    for it in enabled_items:
        tag = " [AUTO-READY]" if it["auto_ready"] else ""
        lines.append(
            f"- `{it['id']}` ({it['title_zh']} · {it['trigger_mode']} · status={it['status']}{tag}): "
            f"{it['summary_zh']} Cards: {', '.join(it['cards'])}"
        )

    matched: dict[str, Any] | None = None
    if active_workflow_id and active_workflow_id in enabled_ids:
        matched = get_workflow_skill_definition(active_workflow_id)
    if matched is None:
        matched = match_workflow_skill_for_text(user_text, enabled_ids)

    if matched:
        lines.append("")
        lines.append("[Active Workflow Skill Procedure]")
        lines.append(matched["prompt_doc"].strip())

    return "\n".join(lines) + "\n\n"


def build_instant_workflow_card(
    wf_id: str,
    *,
    softwares: list[dict[str, Any]] | None = None,
    wechat_status: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Return a clean immediate message & interactive inline Butler card when launching a workflow."""
    wf = get_workflow_skill_definition(wf_id)
    if not wf:
        raise ValueError(f"未知的 Workflow Skill：{wf_id}")

    sws = softwares or []
    conn_names = [str(s.get("name") or s.get("id")) for s in sws if s.get("status") == "connected"]
    wx = wechat_status or {}
    wx_conn = bool(wx.get("status") == "connected" and wx.get("has_token"))

    if wf_id == "wf_first_time_onboarding":
        if conn_names:
            text = (
                f"欢迎来到 UniTable！已为你开启「新用户首次上手配置」引导。\n\n"
                f"当前已连上 **{len(conn_names)}** 款 AI（{'、'.join(conn_names[:4])}）。"
                f"你可以先在下方核对或补接更多 AI 软件 / API 接口；准备好后告诉我你是否需要接入微信远程提醒，或者直接说一件你想做的事，我帮你建第一个协作组。"
            )
        else:
            text = (
                "欢迎来到 UniTable！目前还没有连上任何 AI 软件。\n\n"
                "你可以直接在下方卡片里重新扫描本机已安装的软件，或者点「接入云端 API 接口」填一个常用密钥，连上第 1 个 AI 后我就能带你继续后续配置。"
            )
        card = {
            "card_kind": "butler_scan_card",
            "status": "active",
            "workflow_id": wf_id,
            "title": "第 1 步：核对本机 AI 软件与模型接口",
            "subtitle": "可以直接在卡片内重新扫描、登录本机软件，或切换填写云端 API 密钥（本地加密保存，不经过 AI 对话）。",
            "show_api_shortcut": True,
            "show_wechat_shortcut": True,
        }
        return text, card

    if wf_id == "wf_wechat_channel_setup":
        text = (
            "已为你打开「微信通道绑定 / 换绑与排查」卡片。\n\n"
            + (
                "当前微信通道已连接：你可以直接点下方**「发测试消息」**验证，或点**「重新扫码换绑」/「断开并清除凭证」**更换绑定的微信号。"
                if wx_conn
                else "当前还未绑定微信：点击下方**「生成微信绑定二维码」**用手机微信扫一扫即可完成绑定；绑好后记得用手机微信给机器人发一条消息以激活主动提醒。"
            )
        )
        card = {
            "card_kind": "butler_wechat_card",
            "status": "active",
            "workflow_id": wf_id,
            "title": "微信（OpenClaw 官方通道）绑定与管理",
            "subtitle": "二维码完全在本地浏览器生成，凭据单独加密保存在本机受保护文件中。",
            "show_notifications_jump": True,
        }
        return text, card

    if wf_id == "wf_software_connect_repair":
        text = (
            "已为你打开「新增 AI 接入与掉线排查」引导。\n\n"
            "下方可直接查看本机软件状态并触发扫描；如果你要接入 DeepSeek、Anthropic Claude、豆包火山方舟、OpenRouter 或本地 Ollama 等接口，点卡片内的快捷按钮即可安全填写密钥。"
        )
        card = {
            "card_kind": "butler_scan_card",
            "status": "active",
            "workflow_id": wf_id,
            "title": "本机 AI 软件状态检查与快捷接入",
            "subtitle": "所有 API 密钥由页面直连本机保存，绝不写入聊天正文或传给任何大模型。",
            "show_api_shortcut": True,
            "show_wechat_shortcut": False,
        }
        return text, card

    if wf_id == "wf_backup_and_migration":
        text = (
            "已为你打开「本地数据备份与迁移向导」。\n\n"
            "建议在升级版本或换电脑前先执行一次手动备份，并确保平时启动时使用独立的数据目录（与代码文件夹分开），升级代码就不会覆盖你的协作组和微信绑定。"
        )
        card = {
            "card_kind": "butler_settings_jump_card",
            "status": "active",
            "workflow_id": wf_id,
            "title": "数据存储、备份与版本隔离检查",
            "subtitle": "点击下方按钮可直接跳转到设置中心的对应区域并高亮定位。",
            "targets": [
                {
                    "label": "前往「数据存储与备份」执行备份 →",
                    "section": "system",
                    "subtab": "backup",
                    "highlightSelector": "#set-panel-backup",
                },
                {
                    "label": "查看「连接诊断与运行记录」 →",
                    "section": "system",
                    "subtab": "diag",
                    "highlightSelector": "#set-panel-diag",
                },
            ],
        }
        return text, card

    # wf_team_setup_guide
    text = (
        "已启动「按场景快速组建协作组」向导。请直接告诉我你接下来要推进什么任务（比如做调研、改代码、写长方案），以及是否需要第二位 AI 交叉核查，我会结合你当前已连上的软件给出最省 Token 的阵容建议。"
    )
    return text, None
