"""Long-Conversation Self-Written Handoff & Local Session Archive Engine (`R09-v2.3` Topic A & `S09-v0.3`)."""

from __future__ import annotations

import pathlib
import re
import sys
import time
from typing import Any

from .policy import classify_software_connection_kind

_PY_CMD = "python" if sys.platform == "win32" else "python3"
DEFAULT_WATERMARK_CHARS = 48000


def _safe_seg(val: str, fallback: str = "session") -> str:
    s = re.sub(r'[\\/:*?"<>|\s]+', "-", (val or "").strip()).strip("-")
    return s[:48] or fallback


def archive_member_turn_to_workspace(
    *,
    folder_path: str,
    member_name: str,
    ext_session_id: str,
    msg_no: int,
    prompt_text: str,
    response_text: str,
    model_used: str = "",
) -> str:
    """
    Append the completed turn into `<folder_path>/.unitable/sessions/<member>-<sid>.md`
    so any future session in the same workspace can look up exact historical details by session ID.
    Returns workspace-relative archive path (e.g. `.unitable/sessions/codex-1-thr_abc.md`).
    """
    if not folder_path:
        return ""
    root = pathlib.Path(folder_path).expanduser().resolve()
    sess_dir = root / ".unitable" / "sessions"
    sess_dir.mkdir(parents=True, exist_ok=True)
    sid_tag = _safe_seg(ext_session_id or "local", "local")[:28]
    m_tag = _safe_seg(member_name, "member")
    fname = f"{m_tag}-{sid_tag}.md"
    fpath = sess_dir / fname

    if not fpath.exists():
        header = (
            f"# 成员本地会话记录档案：{member_name}（会话编号：`{ext_session_id or 'local'}`）\n\n"
            "> 本文件由 UniTable 平台在每轮结束后自动归档；换开新会话后可按会话编号或消息编号随时检索查阅。\n\n---\n\n"
        )
        fpath.write_text(header, encoding="utf-8")

    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    entry = (
        f"## 关联群消息 #{msg_no} · {stamp}{f' · 模型 {model_used}' if model_used else ''}\n\n"
        f"### 本轮输入摘要（共 {len(prompt_text or '')} 字）\n"
        f"{(prompt_text or '')[:800]}{'…（已省略中间重复上下文）' if len(prompt_text or '') > 800 else ''}\n\n"
        f"### 成员回复正文\n"
        f"{(response_text or '').strip()}\n\n---\n\n"
    )
    with fpath.open("a", encoding="utf-8") as f:
        f.write(entry)
    return f".unitable/sessions/{fname}"


def should_auto_relay_session(
    session_dialogs: list[dict[str, Any]],
    *,
    watermark_chars: int = DEFAULT_WATERMARK_CHARS,
) -> tuple[bool, int]:
    """Return `(exceeded, total_chars)` for the member's current active session."""
    total_chars = sum(
        len(d.get("prompt_payload") or "") + len(d.get("response_text") or "")
        for d in session_dialogs
    )
    return total_chars >= watermark_chars and len(session_dialogs) >= 4, total_chars


def build_self_handoff_prompt(member_name: str, group_goal: str, reason: str = "") -> str:
    """Prompt sent as the final step in the old session so the member writes its own free-form handoff (#10)."""
    why = reason.strip() or "This conversation has accumulated substantial history; preparing to switch to a fresh clean session."
    return (
        f"[Session Relay Preparation] {why}\n"
        f"Group main goal: {group_goal or 'Continue the active group task'}\n\n"
        "Before closing this session, write a self-handoff note for yourself in the next clean session. "
        "Write in plain daily Chinese, keep it under 600 Chinese characters, and output the note directly with no preamble or sign-off. "
        "Cover five essentials:\n"
        "1. Core Goal & Latest Updated Constraints: the main objective plus every mid-session requirement change, scope cut, or user override so the fresh session never reverts to superseded rules;\n"
        "2. Completed & Verified Work: what is genuinely done (with verification evidence) and needs no redo;\n"
        "3. Key Files & Locations: exact relative paths, functions, and line numbers created, edited, or inspected;\n"
        "4. Ruled-Out Dead Ends & Open Blockers: failed approaches and exact error causes so you do not repeat them;\n"
        "5. Immediate Next Action: the exact first file and step to resume upon waking."
    )


def save_self_handoff_file(
    *,
    folder_path: str,
    member_name: str,
    old_session_id: str,
    handoff_text: str,
    seq: int = 1,
) -> str:
    """Persist the member's self-written handoff note into `.unitable/handoffs/` and return relative path."""
    if not folder_path:
        return ""
    root = pathlib.Path(folder_path).expanduser().resolve()
    h_dir = root / ".unitable" / "handoffs"
    h_dir.mkdir(parents=True, exist_ok=True)
    m_tag = _safe_seg(member_name, "member")
    fname = f"{m_tag}-handoff-{seq:02d}.md"
    fpath = h_dir / fname
    body = (
        f"# {member_name} 自写会话转交说明（第 {seq} 次接力 · 原会话 `{old_session_id or 'local'}`）\n\n"
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"{(handoff_text or '').strip()}\n"
    )
    fpath.write_text(body, encoding="utf-8")
    return f".unitable/handoffs/{fname}"


def build_fresh_session_handoff_block(
    *,
    sw: dict[str, Any] | None,
    handoff_record: dict[str, Any] | None,
    past_sessions: list[dict[str, Any]] | None,
) -> str:
    """
    Build the context continuity block injected into the first turn of a newly rolled-over session (#11):
    - For `native_app`: injects self-written handoff + all historical `ext_session_id`s + `.unitable/sessions/` archive paths;
    - For `api_only`: injects ONLY the self-written handoff text (never passes unreadable local file paths!).
    """
    if not handoff_record and not past_sessions:
        return ""
    conn_kind = classify_software_connection_kind(sw)
    h_text = str((handoff_record or {}).get("handoff_text") or "").strip()
    lines = [
        "### Prior Session Handoff (Fresh Clean Session)",
        "You have been switched to a clean session. Treat the handoff note below—especially updated user constraints and ruled-out dead ends—as active ground truth, and resume directly from its next step without redoing completed work.",
    ]
    if h_text:
        lines.append("")
        lines.append(h_text)

    if conn_kind == "native_app":
        p_list = list(past_sessions or [])
        if p_list:
            lines.append("\n#### Past Session Archives (On-Demand Lookup Only)")
            lines.append("Open these only if a specific detail is missing above:")
            for item in p_list[-6:]:
                sid = item.get("session_id") or "local"
                arc = item.get("archive_rel_path") or ""
                ended = item.get("ended_at") or ""
                if arc:
                    lines.append(f"- Session `{sid}` ({ended}) -> `{arc}`")
                else:
                    lines.append(f"- Session `{sid}` ({ended})")
            lines.append(f"- Or search by keyword: `{_PY_CMD} .unitable/toolkit/bin/unitable-tool search-history <keyword>`")
    elif conn_kind == "api_only":
        lines.append("\n*(API-only session without local file tools; rely on this handoff note and excerpts supplied in this turn.)*")
    return "\n".join(lines)
