from __future__ import annotations

import datetime as _dt
import hashlib
import json
import pathlib
import re
import shutil
import time
import uuid
from typing import Any


def _now_iso() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today_ymd() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d")


# Subjective personality/psychological label words forbidden in user profile (`S14-v0.2` Ch 4)
_SUBJECTIVE_LABEL_RE = re.compile(
    r"(性格急躁|性格暴躁|完美主义者|强迫症|焦虑型|控制狂|情绪化|脾气不好|多疑|吹毛求疵|讨好型人格)",
    re.IGNORECASE,
)

# One-off task-only constraint patterns that should NOT be promoted to durable project/global rules
_EPHEMERAL_TASK_CONSTRAINT_RE = re.compile(
    r"(本轮只|这一轮先|本次仅|这次先别|暂时先不改代码|只出调研报告先别动代码|仅限本群本次|临时端口|今天下班前)",
    re.IGNORECASE,
)

# Relative temporal expressions to standardize into explicit YYYY-MM-DD dates during consolidation
_RELATIVE_TIME_PATTERNS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"前天"), -2),
    (re.compile(r"昨天|昨日"), -1),
    (re.compile(r"今天|今日|刚才|刚刚"), 0),
    (re.compile(r"上周|上星期"), -7),
    (re.compile(r"本周|这周"), 0),
]

VALID_VALIDITY_STATUSES = ("现行有效", "有适用前提", "已被新决定替代", "待确认争议")

DEFAULT_DREAM_SETTINGS: dict[str, Any] = {
    "dream_auto_enabled": True,
    "dream_interval_hours": 12,
    "dream_min_delta_messages": 20,
    "dream_min_inbox_notes": 5,
    "dream_sw_id": "",
    "dream_model": "",
    "dream_effort": "low",
    "dream_max_index_lines": 150,
}


def sanitize_objective_profile_text(text: str) -> str:
    """Strip subjective personality labels so user profile only keeps concrete behavioral rules and facts."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    cleaned = _SUBJECTIVE_LABEL_RE.sub("对质量与规范要求明确", cleaned)
    return cleaned


def is_ephemeral_task_constraint(text: str) -> bool:
    """Return True if a statement is clearly a one-off current-turn/current-group temporary restriction."""
    return bool(_EPHEMERAL_TASK_CONSTRAINT_RE.search(str(text or "")))


def normalize_relative_dates(text: str, ref_date: _dt.date | None = None) -> tuple[str, list[str]]:
    """Replace relative temporal words ('昨天', '今天', '上周', etc.) with explicit YYYY-MM-DD dates."""
    base = ref_date or _dt.date.today()
    out = str(text or "")
    replaced: list[str] = []
    for pat, delta_days in _RELATIVE_TIME_PATTERNS:
        target_ymd = (base + _dt.timedelta(days=delta_days)).strftime("%Y-%m-%d")
        if pat.search(out):
            replaced.append(f"{pat.pattern} -> {target_ymd}")
            out = pat.sub(target_ymd, out)
    return out, replaced


def ensure_unitable_gitignore(workspace_root: pathlib.Path) -> None:
    """Ensure `.unitable/` is listed in `<workspace_root>/.gitignore` so local memory logs stay out of Git commits."""
    if not workspace_root.exists() or not workspace_root.is_dir():
        return
    gi = workspace_root / ".gitignore"
    try:
        if gi.exists():
            raw = gi.read_text(encoding="utf-8", errors="replace")
            lines = [ln.strip() for ln in raw.splitlines()]
            if ".unitable/" in lines or ".unitable" in lines:
                return
            suffix = "" if raw.endswith("\n") or not raw else "\n"
            gi.write_text(f"{raw}{suffix}.unitable/\n", encoding="utf-8")
        else:
            gi.write_text(".unitable/\n", encoding="utf-8")
    except Exception:
        pass


def should_enable_project_wiki(group: dict[str, Any] | None, *, explicit_override: bool = False) -> bool:
    """Enable Project Wiki when a group binds a folder OR has substantive project artifacts/plans/consensus (`S14-v0.3`)."""
    if explicit_override:
        return True
    if not group:
        return False
    folder = str(group.get("folder_path") or "").strip()
    if not folder:
        return False
    if not bool(group.get("is_default_folder", True)):
        return True
    if (group.get("plan") or []) or (group.get("consensus") or []) or (group.get("deliverables") or []):
        return True
    try:
        ws = pathlib.Path(folder).expanduser()
        if (ws / ".unitable" / "wiki" / "INDEX.md").exists():
            return True
        if ws.exists() and ws.is_dir():
            ignored = {".unitable", ".gitignore", ".DS_Store"}
            for child in ws.iterdir():
                if child.name not in ignored:
                    return True
    except Exception:
        pass
    return False


def _safe_wiki_rel_path(wiki_root: pathlib.Path, rel_path: str) -> pathlib.Path:
    """Hard path guard: ensure any write stays strictly inside `<project>/.unitable/wiki/`."""
    clean_rel = str(rel_path or "").strip().lstrip("/")
    if not clean_rel or ".." in pathlib.Path(clean_rel).parts:
        raise PermissionError(f"非法百科文件路径：{rel_path}")
    resolved_root = wiki_root.resolve()
    target = (resolved_root / clean_rel).resolve()
    if target != resolved_root and resolved_root not in target.parents:
        raise PermissionError(f"禁止越界写入项目百科目录之外：{rel_path}")
    return target


def normalize_global_profile_sections(pref: dict[str, Any]) -> dict[str, Any]:
    """Normalize 5-block global user profile structure while staying two-way compatible with legacy `preferences`."""
    raw_sec = pref.get("profile_sections")
    sec = dict(raw_sec) if isinstance(raw_sec, dict) else {}

    fixed_list = [str(x).strip() for x in (pref.get("fixed_rules") or []) if str(x).strip()]
    raw_forbidden = sec.get("forbidden_rules")
    forbidden_items: list[dict[str, Any]] = []
    seen_txt: set[str] = set()
    if isinstance(raw_forbidden, list):
        for idx, item in enumerate(raw_forbidden, 1):
            if isinstance(item, dict):
                txt = sanitize_objective_profile_text(str(item.get("text") or ""))
                if txt and txt not in seen_txt:
                    seen_txt.add(txt)
                    forbidden_items.append(
                        {
                            "id": str(item.get("id") or f"forbid-{idx}"),
                            "text": txt,
                            "locked": bool(item.get("locked", True)),
                        }
                    )
            else:
                txt = sanitize_objective_profile_text(str(item or ""))
                if txt and txt not in seen_txt:
                    seen_txt.add(txt)
                    forbidden_items.append({"id": f"forbid-{idx}", "text": txt, "locked": True})

    for idx, r_txt in enumerate(fixed_list, 1):
        clean_r = sanitize_objective_profile_text(r_txt)
        if clean_r and clean_r not in seen_txt:
            seen_txt.add(clean_r)
            forbidden_items.append({"id": f"fixed-{idx}", "text": clean_r, "locked": True})

    def _norm_str_list(val: Any) -> list[str]:
        out_l: list[str] = []
        for x in (val if isinstance(val, list) else []):
            s = sanitize_objective_profile_text(str(x.get("text") if isinstance(x, dict) else x or ""))
            if s and s not in out_l:
                out_l.append(s)
        return out_l

    dislikes = _norm_str_list(sec.get("dislikes"))
    if not dislikes:
        dislikes = [
            "反感浮夸宣传腔、夸张承诺词与连续感叹号",
            "反感自造四字概念词、生僻套话与互联网黑话",
            "反感未经独立分析顺着话全盘附和，或满屏加粗淹没重点",
        ]

    work_habits = _norm_str_list(sec.get("work_habits"))
    if not work_habits and pref.get("summary_text"):
        work_habits = [
            s.strip()
            for s in re.split(r"[；;\n]+", sanitize_objective_profile_text(str(pref.get("summary_text") or "")))
            if s.strip()
        ]

    bg_raw = sec.get("user_background")
    if isinstance(bg_raw, dict):
        user_bg = {
            "role_and_domain": sanitize_objective_profile_text(str(bg_raw.get("role_and_domain") or "")),
            "familiar_tech": sanitize_objective_profile_text(str(bg_raw.get("familiar_tech") or "")),
            "shorthand_notes": sanitize_objective_profile_text(str(bg_raw.get("shorthand_notes") or "")),
        }
    else:
        user_bg = {
            "role_and_domain": sanitize_objective_profile_text(str(bg_raw or "")),
            "familiar_tech": "",
            "shorthand_notes": "",
        }

    raw_topics_src = sec.get("specialty_topics") if isinstance(sec.get("specialty_topics"), list) else (pref.get("topics") or [])
    topics = [
        {
            "id": str(tp.get("id") or f"topic-{i}"),
            "title": sanitize_objective_profile_text(str(tp.get("title") or f"场景细则 {i}")),
            "content": sanitize_objective_profile_text(str(tp.get("content") or "")),
        }
        for i, tp in enumerate(raw_topics_src, 1)
        if isinstance(tp, dict) and str(tp.get("title") or tp.get("content") or "").strip()
    ]

    return {
        "forbidden_rules": forbidden_items,
        "dislikes": dislikes,
        "work_habits": work_habits,
        "user_background": user_bg,
        "specialty_topics": topics,
    }


def enforce_locked_forbidden_rules(
    existing_sections: dict[str, Any],
    candidate_sections: dict[str, Any],
    *,
    allow_user_unlock: bool = False,
) -> dict[str, Any]:
    """Hard guard (`S14-v0.2` Ch 2.2): background tasks cannot delete or weaken user-locked forbidden rules."""
    if allow_user_unlock:
        return candidate_sections
    merged = dict(candidate_sections)
    cand_list = list(merged.get("forbidden_rules") or [])
    cand_texts = {str(x.get("text") if isinstance(x, dict) else x).strip() for x in cand_list}
    locked_preserved: list[dict[str, Any]] = []
    for item in existing_sections.get("forbidden_rules") or []:
        if isinstance(item, dict) and item.get("locked", True):
            txt = str(item.get("text") or "").strip()
            if txt and txt not in cand_texts:
                locked_preserved.append(dict(item))
    merged["forbidden_rules"] = locked_preserved + cand_list
    return merged


def build_compact_user_profile_baseline(pref: dict[str, Any]) -> str:
    """Build compact Slot-4 baseline combining locked redlines, dislikes, and summary (`S14-v0.2` Ch 4)."""
    base_sum = str(pref.get("summary_text_en") or pref.get("summary_text") or "").strip()
    if pref.get("id") == "pref-v1" and pref.get("summary_text_en"):
        return base_sum
    sec = normalize_global_profile_sections(pref)
    parts: list[str] = []
    if sec.get("forbidden_rules"):
        parts.append("Forbidden Redlines: " + "; ".join(r["text"] for r in sec["forbidden_rules"][:10]))
    if sec.get("dislikes"):
        parts.append("Dislikes / Avoid: " + "; ".join(sec["dislikes"][:10]))
    if base_sum:
        parts.append("Core Habits & Summary: " + base_sum)
    bg = sec.get("user_background") or {}
    if bg.get("role_and_domain"):
        parts.append("User Context: " + str(bg["role_and_domain"]))
    return "\n".join(parts)


def render_global_profile_index_md(
    pref: dict[str, Any],
    *,
    projects: list[dict[str, Any]] | None = None,
    max_lines: int = 150,
) -> str:
    """Render handoff-ordered `PROFILE_INDEX.md` (Redlines & Dislikes -> Habits & Background -> Projects & Topics)."""
    sec = normalize_global_profile_sections(pref)
    lines: list[str] = [
        "# 全局用户画像与合作准则总览（PROFILE_INDEX）",
        f"> 版本：{pref.get('version_label', 'v1.0')} · 更新于：{pref.get('created_at', _now_iso())}",
        "",
        "## 一、必守红线与排斥雷区（每轮强制生效）",
        "### 1. 禁止 AI 做的事（必守红线）",
    ]
    for r in sec["forbidden_rules"] or []:
        lock_tag = "[已加锁]" if r.get("locked", True) else "[准则]"
        lines.append(f"- {lock_tag} {r['text']}")
    if not sec["forbidden_rules"]:
        lines.append("- （暂无额外禁止项）")

    lines.append("")
    lines.append("### 2. 排斥与厌恶清单（反感雷区）")
    for d in (sec["dislikes"] or [])[:15]:
        lines.append(f"- [排斥] {d}")

    lines.append("")
    lines.append("## 二、做事习惯与客观背景画像")
    for h in (sec["work_habits"] or [])[:15]:
        lines.append(f"- {h}")
    bg = sec["user_background"]
    if bg.get("role_and_domain"):
        lines.append(f"- 视角与关注领域：{bg['role_and_domain']}")
    if bg.get("familiar_tech"):
        lines.append(f"- 熟悉常识范围：{bg['familiar_tech']}")
    if bg.get("shorthand_notes"):
        lines.append(f"- 常用指代说明：{bg['shorthand_notes']}")

    if projects:
        lines.append("")
        lines.append("## 三、当前维护的项目总表")
        for p in projects[:15]:
            lines.append(f"- `{p.get('name', '')}`（`{p.get('folder_path', '')}`）· {p.get('summary', '活跃项目')}")

    lines.append("")
    lines.append("## 四、分场景细则目录（按需查阅）")
    for idx, tp in enumerate(sec["specialty_topics"] or [], 1):
        slug = re.sub(r'[\\/:*?"<>|\s]+', "-", tp["title"])[:28] or f"topic-{idx}"
        lines.append(f"- `{tp['title']}` -> `sections/{idx:02d}-{slug}.md`")
    if not sec["specialty_topics"]:
        lines.append("- （暂无额外分场景细则）")

    if len(lines) > max_lines:
        lines = lines[: max_lines - 1] + [f"<!-- 已按 {max_lines} 行导读上限精简，完整内容见 sections/ 分册 -->"]
    return "\n".join(lines) + "\n"


def sync_global_memory_files(
    data_dir: pathlib.Path,
    pref: dict[str, Any],
    *,
    groups: list[dict[str, Any]] | None = None,
    max_lines: int = 150,
) -> pathlib.Path:
    """Mirror global user profile into `<data_dir>/memory/global/PROFILE_INDEX.md` and `sections/*.md`."""
    mem_root = data_dir / "memory" / "global"
    sec_dir = mem_root / "sections"
    sec_dir.mkdir(parents=True, exist_ok=True)
    (mem_root / "inbox").mkdir(parents=True, exist_ok=True)

    projects_map: dict[str, dict[str, Any]] = {}
    for g in groups or []:
        if not should_enable_project_wiki(g):
            continue
        fp = str(g.get("folder_path") or "").strip()
        if fp and fp not in projects_map:
            projects_map[fp] = {
                "name": pathlib.Path(fp).name or g.get("name", "项目"),
                "folder_path": fp,
                "summary": str(g.get("goal") or g.get("name") or "维护中")[:60],
            }

    sec = normalize_global_profile_sections(pref)
    idx_md = render_global_profile_index_md(pref, projects=list(projects_map.values()), max_lines=max_lines)
    idx_path = mem_root / "PROFILE_INDEX.md"
    idx_path.write_text(idx_md, encoding="utf-8")

    (sec_dir / "00-forbidden_and_dislikes.md").write_text(
        "# 禁止 AI 做的事与排斥雷区\n\n## 禁止事项（必守红线）\n"
        + "\n".join(f"- {'[已加锁] ' if r.get('locked', True) else ''}{r['text']}" for r in sec["forbidden_rules"])
        + "\n\n## 排斥与厌恶清单\n"
        + "\n".join(f"- {d}" for d in sec["dislikes"])
        + "\n",
        encoding="utf-8",
    )
    (sec_dir / "00-work_habits_and_background.md").write_text(
        "# 做事习惯与客观个人背景\n\n## 做事习惯与决策方式\n"
        + "\n".join(f"- {h}" for h in sec["work_habits"])
        + "\n\n## 个人背景与关注方向\n"
        + f"- 视角与领域：{sec['user_background'].get('role_and_domain', '')}\n"
        + f"- 熟悉范围：{sec['user_background'].get('familiar_tech', '')}\n"
        + f"- 常用指代：{sec['user_background'].get('shorthand_notes', '')}\n",
        encoding="utf-8",
    )
    for idx, tp in enumerate(sec["specialty_topics"], 1):
        slug = re.sub(r'[\\/:*?"<>|\s]+', "-", tp["title"])[:28] or f"topic-{idx}"
        (sec_dir / f"{idx:02d}-{slug}.md").write_text(
            f"# {tp['title']}\n\n{tp['content']}\n",
            encoding="utf-8",
        )
    return idx_path


def export_agents_md_content(
    pref: dict[str, Any],
    *,
    project_wiki_index_md: str = "",
    project_name: str = "",
) -> str:
    """Export standard `AGENTS.md` combining global redlines/dislikes/habits and optional core project rules."""
    sec = normalize_global_profile_sections(pref)
    out = [
        f"# AGENTS.md{(' · ' + project_name) if project_name else ''}",
        "",
        "## 1. 必守红线（禁止事项）",
    ]
    for r in sec["forbidden_rules"]:
        out.append(f"- {r['text']}")
    out.append("")
    out.append("## 2. 排斥与避免的做法")
    for d in sec["dislikes"]:
        out.append(f"- {d}")
    out.append("")
    out.append("## 3. 协作与推进习惯")
    for h in sec["work_habits"]:
        out.append(f"- {h}")
    if sec["specialty_topics"]:
        out.append("")
        out.append("## 4. 分场景规范")
        for tp in sec["specialty_topics"]:
            out.append(f"### {tp['title']}\n{tp['content']}")
    if project_wiki_index_md.strip():
        out.append("")
        out.append("## 5. 本项目核心约束与导读摘要")
        for ln in project_wiki_index_md.strip().splitlines()[:60]:
            if not ln.startswith("# "):
                out.append(ln)
    return "\n".join(out).strip() + "\n"


_ALLOWED_EXTERNAL_RULE_FILENAMES = {
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
    "instructions.md",
    "copilot-instructions.md",
}


def scan_local_external_rule_files(
    extra_roots: list[str | pathlib.Path] | None = None,
) -> list[dict[str, Any]]:
    """Zero-Token scan of standard external AI rule files (`AGENTS.md`, `CLAUDE.md`, `.cursorrules`) for user import confirmation."""
    home = pathlib.Path.home().resolve()
    blocked_dirs = {
        pathlib.Path("/etc").resolve(),
        home / ".ssh",
        home / ".gnupg",
        home / ".aws",
    }
    candidates: list[tuple[str, pathlib.Path]] = [
        ("全局 AGENTS.md", home / "AGENTS.md"),
        ("Claude Code 全局规则", home / ".claude" / "CLAUDE.md"),
        ("Codex 全局规则", home / ".codex" / "AGENTS.md"),
        ("Codex 指令文件", home / ".codex" / "instructions.md"),
        ("Gemini 全局规则", home / ".gemini" / "GEMINI.md"),
    ]
    for root in extra_roots or []:
        try:
            p = pathlib.Path(root).expanduser().resolve()
        except Exception:
            continue
        if any(p == bd or p.is_relative_to(bd) for bd in blocked_dirs):
            continue
        if p.is_dir():
            for fn in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".cursorrules"):
                candidates.append((f"项目规则 ({p.name}/{fn})", p / fn))
        elif p.is_file() and p.name in _ALLOWED_EXTERNAL_RULE_FILENAMES:
            candidates.append((f"规则文件 ({p.name})", p))

    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for label, fp in candidates:
        try:
            rp = str(fp.resolve())
            if rp in seen or not fp.exists() or not fp.is_file():
                continue
            seen.add(rp)
            raw = fp.read_text(encoding="utf-8", errors="replace").strip()
            if not raw:
                continue
            bullets = [
                re.sub(r"^[-*•\d.)\s]+", "", ln).strip()
                for ln in raw.splitlines()
                if re.match(r"^\s*[-*•]|\s*\d+[.)]\s+", ln) and len(ln.strip()) >= 6
            ]
            found.append(
                {
                    "label": label,
                    "path": rp,
                    "size_bytes": len(raw.encode("utf-8")),
                    "preview": raw[:500],
                    "extracted_rules": bullets[:25],
                }
            )
        except Exception:
            continue
    return found


class DeterministicWikiLinter:
    """Zero-Token local linter (`S14-v0.2` Ch 2.1): checks file path existence, broken links, relative dates, line limits, and conflicts."""

    _CODE_PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+(?:\.[A-Za-z0-9]{1,8}))`")
    _MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)")
    _WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:\|[^\]]+)?\]\]")
    _REL_WORD_RE = re.compile(r"(前天|昨天|昨日|今天|今日|刚才|刚刚|上周|本周)")

    @classmethod
    def inspect(
        cls,
        workspace_root: pathlib.Path,
        *,
        max_index_lines: int = 150,
    ) -> dict[str, Any]:
        ws = workspace_root.expanduser().resolve()
        wiki_dir = ws / ".unitable" / "wiki"
        if not wiki_dir.exists():
            return {
                "exists": False,
                "index_lines": 0,
                "over_line_limit": False,
                "missing_paths": [],
                "broken_links": [],
                "orphan_pages": [],
                "relative_time_hits": [],
                "conflict_markers": [],
            }

        index_path = wiki_dir / "INDEX.md"
        pages_dir = wiki_dir / "pages"
        md_files: list[pathlib.Path] = []
        if index_path.exists():
            md_files.append(index_path)
        if pages_dir.exists():
            md_files.extend(sorted(pages_dir.rglob("*.md")))

        missing_paths: list[dict[str, str]] = []
        broken_links: list[dict[str, str]] = []
        relative_hits: list[dict[str, Any]] = []
        conflict_markers: list[dict[str, Any]] = []
        referenced_pages: set[str] = set()

        ignore_exts = {".md", ".jsonl", ".json"}
        for fp in md_files:
            rel_doc = fp.relative_to(wiki_dir).as_posix()
            text = fp.read_text(encoding="utf-8", errors="replace")
            for lno, line in enumerate(text.splitlines(), 1):
                # 1. Check referenced project file paths (with `/` or known source extensions)
                for m in cls._CODE_PATH_RE.finditer(line):
                    cand = m.group(1).strip()
                    if cand.startswith(("http://", "https://", "pages/", "sections/", ".unitable/wiki/")):
                        if cand.startswith("pages/"):
                            referenced_pages.add(cand)
                        continue
                    # Only treat as repo path if it contains a slash or a code file extension
                    ext = pathlib.Path(cand).suffix.lower()
                    if "/" not in cand and ext in ignore_exts:
                        continue
                    if "/" in cand or ext in {".py", ".js", ".ts", ".tsx", ".css", ".html", ".sh", ".go", ".rs", ".sql"}:
                        target_fp = (ws / cand).resolve()
                        if not target_fp.exists():
                            missing_paths.append({"doc": rel_doc, "line": str(lno), "path": cand})

                # 2. Check markdown relative links inside wiki
                for m in cls._MD_LINK_RE.finditer(line):
                    href = m.group(1).strip()
                    if href.startswith(("http://", "https://", "mailto:", "file://")):
                        continue
                    target_link = (fp.parent / href).resolve()
                    try:
                        rel_to_wiki = target_link.relative_to(wiki_dir.resolve()).as_posix()
                        if rel_to_wiki.startswith("pages/"):
                            referenced_pages.add(rel_to_wiki)
                    except ValueError:
                        pass
                    if not target_link.exists():
                        broken_links.append({"doc": rel_doc, "line": str(lno), "target": href})

                # 3. Check [[wikilinks]]
                for m in cls._WIKILINK_RE.finditer(line):
                    wname = m.group(1).strip()
                    cand_page = pages_dir / (wname if wname.endswith(".md") else f"{wname}.md")
                    if cand_page.exists():
                        referenced_pages.add(cand_page.relative_to(wiki_dir).as_posix())
                    else:
                        broken_links.append({"doc": rel_doc, "line": str(lno), "target": f"[[{wname}]]"})

                # 4. Relative temporal words
                rm = cls._REL_WORD_RE.search(line)
                if rm and not line.strip().startswith(">"):
                    relative_hits.append({"doc": rel_doc, "line": lno, "word": rm.group(1), "snippet": line.strip()[:100]})

                # 5. Contested / conflict markers
                if "待确认争议" in line or "CONFLICTS_PENDING" in line:
                    conflict_markers.append({"doc": rel_doc, "line": lno, "snippet": line.strip()[:140]})

        orphan_pages: list[str] = []
        if pages_dir.exists():
            for pfp in sorted(pages_dir.rglob("*.md")):
                rel_p = pfp.relative_to(wiki_dir).as_posix()
                if rel_p not in referenced_pages:
                    orphan_pages.append(rel_p)

        idx_lines = len(index_path.read_text(encoding="utf-8", errors="replace").splitlines()) if index_path.exists() else 0
        return {
            "exists": index_path.exists(),
            "index_lines": idx_lines,
            "max_index_lines": max_index_lines,
            "over_line_limit": idx_lines > max_index_lines,
            "missing_paths": missing_paths,
            "broken_links": broken_links,
            "orphan_pages": orphan_pages,
            "relative_time_hits": relative_hits,
            "conflict_markers": conflict_markers,
        }


class ProjectWikiStore:
    """Manages `<project_folder>/.unitable/wiki/` files, snapshots (up to 10), cursors, conflicts, and rollback."""

    MAX_SNAPSHOTS = 10

    def __init__(self, workspace_root: str | pathlib.Path) -> None:
        self.workspace_root = pathlib.Path(workspace_root).expanduser().resolve()
        self.wiki_dir = self.workspace_root / ".unitable" / "wiki"
        self.pages_dir = self.wiki_dir / "pages"
        self.snapshots_dir = self.wiki_dir / ".snapshots"
        self.inbox_path = self.wiki_dir / "inbox" / "project_notes.jsonl"
        self.cursor_path = self.wiki_dir / "cursor_state.json"
        self.conflicts_path = self.wiki_dir / "conflicts.json"
        self.changelog_path = self.wiki_dir / "CHANGELOG.md"
        self.index_path = self.wiki_dir / "INDEX.md"

    def exists(self) -> bool:
        return self.index_path.exists()

    def ensure_dirs(self) -> None:
        ensure_unitable_gitignore(self.workspace_root)
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.inbox_path.parent.mkdir(parents=True, exist_ok=True)

    def load_cursor_state(self) -> dict[str, Any]:
        if not self.cursor_path.exists():
            return {"group_cursors": {}, "last_consolidated_at": "", "last_consolidated_ts": 0.0, "hit_stats": {}}
        try:
            data = json.loads(self.cursor_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("group_cursors", {})
                data.setdefault("hit_stats", {})
                return data
        except Exception:
            pass
        return {"group_cursors": {}, "last_consolidated_at": "", "last_consolidated_ts": 0.0, "hit_stats": {}}

    def save_cursor_state(self, state: dict[str, Any]) -> None:
        self.ensure_dirs()
        self.cursor_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def list_conflicts(self) -> list[dict[str, Any]]:
        if not self.conflicts_path.exists():
            return []
        try:
            items = json.loads(self.conflicts_path.read_text(encoding="utf-8"))
            return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []
        except Exception:
            return []

    def save_conflicts(self, conflicts: list[dict[str, Any]]) -> None:
        self.ensure_dirs()
        self.conflicts_path.write_text(json.dumps(conflicts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def read_pending_inbox_notes(self) -> list[dict[str, Any]]:
        if not self.inbox_path.exists():
            return []
        out: list[dict[str, Any]] = []
        for ln in self.inbox_path.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict) and obj.get("status", "pending") == "pending":
                    out.append(obj)
            except Exception:
                continue
        return out

    def mark_inbox_notes_processed(self, processed_ids: set[str]) -> None:
        if not processed_ids or not self.inbox_path.exists():
            return
        updated_lines: list[str] = []
        for ln in self.inbox_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = ln.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict) and obj.get("id") in processed_ids:
                    obj["status"] = "processed"
                    obj["processed_at"] = _now_iso()
                updated_lines.append(json.dumps(obj, ensure_ascii=False))
            except Exception:
                updated_lines.append(s)
        self.inbox_path.write_text("\n".join(updated_lines) + ("\n" if updated_lines else ""), encoding="utf-8")

    def create_snapshot(self, summary: str) -> str | None:
        """Backup current `INDEX.md`, `pages/`, and `conflicts.json` before modifying wiki."""
        if not self.exists() and not (self.pages_dir.exists() and any(self.pages_dir.rglob("*.md"))):
            return None
        self.ensure_dirs()
        snap_id = _dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        snap_dir = self.snapshots_dir / snap_id
        snap_dir.mkdir(parents=True, exist_ok=True)
        if self.index_path.exists():
            shutil.copy2(self.index_path, snap_dir / "INDEX.md")
        if self.conflicts_path.exists():
            shutil.copy2(self.conflicts_path, snap_dir / "conflicts.json")
        if self.pages_dir.exists():
            shutil.copytree(self.pages_dir, snap_dir / "pages", dirs_exist_ok=True)
        meta = {"id": snap_id, "created_at": _now_iso(), "summary": summary}
        (snap_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # Prune older snapshots beyond MAX_SNAPSHOTS
        snaps = sorted([d for d in self.snapshots_dir.iterdir() if d.is_dir()], key=lambda p: p.name, reverse=True)
        for old_d in snaps[self.MAX_SNAPSHOTS :]:
            shutil.rmtree(old_d, ignore_errors=True)
        return snap_id

    def list_snapshots(self) -> list[dict[str, Any]]:
        if not self.snapshots_dir.exists():
            return []
        out: list[dict[str, Any]] = []
        for d in sorted([p for p in self.snapshots_dir.iterdir() if p.is_dir()], key=lambda p: p.name, reverse=True):
            meta_fp = d / "meta.json"
            if meta_fp.exists():
                try:
                    out.append(json.loads(meta_fp.read_text(encoding="utf-8")))
                    continue
                except Exception:
                    pass
            out.append({"id": d.name, "created_at": "", "summary": "历史快照"})
        return out

    def restore_snapshot(self, snap_id: str) -> dict[str, Any]:
        """Atomically restore Project Wiki to the state captured in `snap_id`."""
        clean_id = str(snap_id or "").strip()
        if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
            raise ValueError("无效的快照编号")
        snap_dir = (self.snapshots_dir / clean_id).resolve()
        if not snap_dir.is_relative_to(self.snapshots_dir.resolve()):
            raise ValueError("快照路径越界")
        if not snap_dir.exists() or not snap_dir.is_dir():
            raise FileNotFoundError(f"未找到快照：{clean_id}")

        # Save current state before rollback so rollback itself is reversible
        self.create_snapshot(f"回退至快照 {clean_id} 前自动备份")
        if self.pages_dir.exists():
            shutil.rmtree(self.pages_dir, ignore_errors=True)
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        if (snap_dir / "pages").exists():
            shutil.copytree(snap_dir / "pages", self.pages_dir, dirs_exist_ok=True)
        if (snap_dir / "INDEX.md").exists():
            shutil.copy2(snap_dir / "INDEX.md", self.index_path)
        if (snap_dir / "conflicts.json").exists():
            shutil.copy2(snap_dir / "conflicts.json", self.conflicts_path)
        elif self.conflicts_path.exists():
            self.conflicts_path.unlink(missing_ok=True)

        self.append_changelog(f"手动回退至快照 `{clean_id}`")
        return self.get_overview()

    def append_changelog(self, summary: str, snap_id: str | None = None) -> None:
        self.ensure_dirs()
        now = _now_iso()
        snap_note = f"（整理前快照：`{snap_id}`）" if snap_id else ""
        entry_line = f"- `{now}` {summary}{snap_note}"
        if self.changelog_path.exists():
            old = self.changelog_path.read_text(encoding="utf-8", errors="replace").strip()
            self.changelog_path.write_text(f"{old}\n{entry_line}\n", encoding="utf-8")
        else:
            self.changelog_path.write_text(f"# 项目百科整理记录（CHANGELOG）\n\n{entry_line}\n", encoding="utf-8")

    def write_page(self, rel_path: str, content: str, *, summary: str = "更新百科页面", create_snap: bool = True) -> dict[str, Any]:
        self.ensure_dirs()
        target = _safe_wiki_rel_path(self.wiki_dir, rel_path)
        if target.suffix.lower() != ".md":
            raise ValueError("项目百科页面必须为 .md 文件")
        snap_id = self.create_snapshot(summary) if create_snap else None
        norm_text, _ = normalize_relative_dates(content)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(norm_text.rstrip() + "\n", encoding="utf-8")
        if create_snap:
            self.append_changelog(f"{summary}（`{rel_path}`）", snap_id=snap_id)
        return self.get_overview()

    def resolve_conflict(self, conflict_id: str, chosen_option: str, *, custom_resolution: str = "") -> dict[str, Any]:
        conflicts = [c for c in self.list_conflicts() if isinstance(c, dict)]
        target = next((c for c in conflicts if c.get("id") == conflict_id), None)
        if not target:
            raise KeyError(f"未找到待确认分歧：{conflict_id}")
        chosen_text = (
            custom_resolution.strip()
            or (target.get("option_a") if chosen_option == "a" else target.get("option_b"))
            or chosen_option
        )
        snap_id = self.create_snapshot(f"确认分歧：{target.get('topic', conflict_id)}")
        remaining = [c for c in conflicts if c.get("id") != conflict_id]
        self.save_conflicts(remaining)

        if self.index_path.exists():
            idx_txt = self.index_path.read_text(encoding="utf-8", errors="replace")
            if not remaining:
                idx_txt = re.sub(r"<!-- CONFLICTS_PENDING_START -->.*?<!-- CONFLICTS_PENDING_END -->\n*", "", idx_txt, flags=re.DOTALL)
                idx_txt = idx_txt.replace("[状态: 待确认争议]", "[状态: 现行有效]")
            else:
                topic_str = str(target.get("topic") or "").strip()
                if topic_str:
                    updated_lines = []
                    for ln in idx_txt.splitlines():
                        if "[状态: 待确认争议]" in ln and topic_str in ln:
                            ln = ln.replace("[状态: 待确认争议]", "[状态: 现行有效]")
                        updated_lines.append(ln)
                    idx_txt = "\n".join(updated_lines) + ("\n" if idx_txt.endswith("\n") else "")
            addition = f"- [状态: 现行有效] {target.get('topic', '分歧裁定')}：{chosen_text} [来源: 用户确认 · {_today_ymd()}]"
            if addition not in idx_txt:
                if "## 二、" in idx_txt:
                    idx_txt = idx_txt.replace("## 二、", f"{addition}\n\n## 二、", 1)
                else:
                    idx_txt = idx_txt.rstrip() + f"\n{addition}\n"
            self.index_path.write_text(idx_txt, encoding="utf-8")
        self.append_changelog(f"确认消解百科矛盾「{target.get('topic', conflict_id)}」", snap_id=snap_id)
        return self.get_overview()

    def get_overview(self, *, max_index_lines: int = 150) -> dict[str, Any]:
        if not self.exists():
            return {
                "enabled": True,
                "initialized": False,
                "workspace_root": str(self.workspace_root),
                "index_markdown": "",
                "pages": [],
                "conflicts": self.list_conflicts(),
                "snapshots": self.list_snapshots(),
                "changelog": "",
                "cursor_state": self.load_cursor_state(),
                "lint": DeterministicWikiLinter.inspect(self.workspace_root, max_index_lines=max_index_lines),
            }
        pages: list[dict[str, Any]] = []
        if self.pages_dir.exists():
            for fp in sorted(self.pages_dir.rglob("*.md")):
                rel = fp.relative_to(self.wiki_dir).as_posix()
                raw = fp.read_text(encoding="utf-8", errors="replace")
                first_h = next((ln.lstrip("# ").strip() for ln in raw.splitlines() if ln.strip().startswith("#")), fp.stem)
                pages.append(
                    {
                        "rel_path": rel,
                        "title": first_h,
                        "updated_at": _dt.datetime.fromtimestamp(fp.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        "line_count": len(raw.splitlines()),
                    }
                )
        return {
            "enabled": True,
            "initialized": True,
            "workspace_root": str(self.workspace_root),
            "index_markdown": self.index_path.read_text(encoding="utf-8", errors="replace"),
            "pages": pages,
            "conflicts": self.list_conflicts(),
            "snapshots": self.list_snapshots(),
            "changelog": self.changelog_path.read_text(encoding="utf-8", errors="replace") if self.changelog_path.exists() else "",
            "cursor_state": self.load_cursor_state(),
            "lint": DeterministicWikiLinter.inspect(self.workspace_root, max_index_lines=max_index_lines),
        }

    def read_page(self, rel_path: str) -> dict[str, Any]:
        target = _safe_wiki_rel_path(self.wiki_dir, rel_path)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"未找到百科页面：{rel_path}")
        state = self.load_cursor_state()
        stats = dict(state.get("hit_stats") or {})
        rec = dict(stats.get(rel_path) or {"hit_count": 0})
        rec["hit_count"] = int(rec.get("hit_count") or 0) + 1
        rec["last_hit_at"] = _now_iso()
        stats[rel_path] = rec
        state["hit_stats"] = stats
        self.save_cursor_state(state)
        return {
            "rel_path": rel_path,
            "content": target.read_text(encoding="utf-8", errors="replace"),
            "hit_count": rec["hit_count"],
            "last_hit_at": rec["last_hit_at"],
        }


def collect_project_incremental_delta(
    db: Any,
    workspace_root: str | pathlib.Path,
) -> dict[str, Any]:
    """Zero-Token cursor delta collector (`S14-v0.2` Ch 2.1): gathers new messages and inbox notes since last cursor."""
    ws = pathlib.Path(workspace_root).expanduser().resolve()
    store = ProjectWikiStore(ws)
    cursor_state = store.load_cursor_state()
    group_cursors: dict[str, int] = {str(k): int(v or 0) for k, v in (cursor_state.get("group_cursors") or {}).items()}

    bound_groups = [
        g
        for g in db.list_groups(include_archived=True)
        if should_enable_project_wiki(g) and pathlib.Path(str(g.get("folder_path") or "")).expanduser().resolve() == ws
    ]
    new_group_slices: list[dict[str, Any]] = []
    total_new_msgs = 0
    next_cursors = dict(group_cursors)

    for g in bound_groups:
        gid = g["id"]
        prev_no = int(group_cursors.get(gid) or 0)
        msgs = [m for m in db.list_messages(gid) if int(m.get("msg_no") or 0) > prev_no and m.get("kind") != "notice"]
        max_no = max([prev_no] + [int(m.get("msg_no") or 0) for m in msgs])
        next_cursors[gid] = max_no
        durable_consensus = [
            str(c).strip()
            for c in (g.get("consensus") or [])
            if str(c).strip() and not is_ephemeral_task_constraint(str(c))
        ]
        if msgs or (g.get("archived") and prev_no == 0 and durable_consensus):
            total_new_msgs += len(msgs)
            new_group_slices.append(
                {
                    "group_id": gid,
                    "group_name": g.get("name", gid),
                    "goal": g.get("goal", ""),
                    "archived": bool(g.get("archived")),
                    "msg_start": int(msgs[0].get("msg_no") or 1) if msgs else 1,
                    "msg_end": max_no,
                    "durable_consensus": durable_consensus,
                    "done_steps": [s for s in (g.get("plan") or []) if s.get("status") == "done"],
                    "messages": [
                        {
                            "msg_no": int(m.get("msg_no") or 0),
                            "sender_name": m.get("sender_name", ""),
                            "sender_id": m.get("sender_id", ""),
                            "text": str(m.get("text") or "")[:600],
                            "pref_vote": (m.get("pref_tag") or {}).get("vote") if isinstance(m.get("pref_tag"), dict) else None,
                        }
                        for m in msgs[-60:]
                    ],
                }
            )

    inbox_notes = [n for n in store.read_pending_inbox_notes() if not is_ephemeral_task_constraint(str(n.get("text") or ""))]
    has_delta = bool(total_new_msgs > 0 or inbox_notes)
    return {
        "workspace_root": str(ws),
        "project_name": ws.name or "项目",
        "bound_group_count": len(bound_groups),
        "has_delta": has_delta,
        "total_new_messages": total_new_msgs,
        "inbox_notes": inbox_notes,
        "group_slices": new_group_slices,
        "next_cursors": next_cursors,
        "last_consolidated_ts": float(cursor_state.get("last_consolidated_ts") or 0.0),
    }


def build_dream_consolidation_prompt(
    *,
    project_name: str,
    existing_index_md: str,
    lint_report: dict[str, Any],
    delta: dict[str, Any],
    mode: str = "fast",
    max_index_lines: int = 150,
) -> str:
    """Build clean instruction prompt for model-driven Wiki + Finding-Aid consolidation (`S14-v0.2` Ch 2 & Ch 5)."""
    depth_hint = (
        "Perform a thorough cross-session synthesis, merging overlapping topic pages and surfacing cross-module patterns."
        if mode == "deep"
        else "Perform a concise incremental update, keeping edits minimal and accurate."
    )
    payload_preview = {
        "project_name": project_name,
        "today": _today_ymd(),
        "lint_findings": {
            "missing_paths": lint_report.get("missing_paths", []),
            "broken_links": lint_report.get("broken_links", []),
            "relative_time_hits": lint_report.get("relative_time_hits", []),
            "over_line_limit": lint_report.get("over_line_limit", False),
        },
        "inbox_notes": delta.get("inbox_notes", []),
        "new_group_slices": delta.get("group_slices", []),
    }
    return (
        f"You are consolidating the Project Wiki and Archival Finding Aid for project `{project_name}` (today is {_today_ymd()}).\n"
        f"{depth_hint}\n\n"
        "Core Rules:\n"
        "1. 20/80 Split: Put only reusable architecture facts, confirmed decisions, and recurring gotchas (top 20%) into concise Wiki pages (`pages/<slug>.md`). "
        "Keep transient experiments, benchmarks, and process discussions (80%) as one-line pointers in the Archival Finding Aid table (`YYYY-MM-DD | Group #start-#end | Summary`).\n"
        "2. Validity Status: Tag every decision/rule with `[状态: 现行有效]`, `[状态: 有适用前提 · <condition>]`, `[状态: 已被新决定替代 -> <new>]`, or `[状态: 待确认争议]`, plus `[来源: <group>#<msg_no> · YYYY-MM-DD]`. Never promote one-off turn constraints into project rules.\n"
        "3. Explicit Dates & Path Health: Convert all relative dates (昨天/今天/上周) to `YYYY-MM-DD`. Clean up or flag `missing_paths` reported by the deterministic linter. If two groups state conflicting facts, do NOT guess—emit an item in `conflicts`.\n"
        f"4. Keep `index_markdown` under {max_index_lines} lines in plain everyday Chinese (no buzzwords, no DB/JSON field tables in prose).\n\n"
        f"[Existing INDEX.md]\n{existing_index_md or '(Empty — initialize clean 3-part INDEX.md)'}\n\n"
        f"[Incremental Delta & Deterministic Lint JSON]\n{json.dumps(payload_preview, ensure_ascii=False, indent=2)}\n\n"
        "Return one JSON block inside ```unitable-wiki-update ... ``` with keys:\n"
        '{"summary": "一句话中文整理摘要", "index_markdown": "# ...", "pages": {"pages/xxx.md": "# ..."}, '
        '"conflicts": [{"id": "conf-1", "topic": "...", "option_a": "...", "option_b": "..."}], '
        '"global_profile_candidates": [{"category": "forbidden|dislike|habit", "text": "...", "source": "..."}]}\n'
    )


def _deterministic_consolidate_wiki(
    store: ProjectWikiStore,
    delta: dict[str, Any],
    lint_report: dict[str, Any],
    *,
    max_index_lines: int = 150,
) -> dict[str, Any]:
    """Deterministic fallback consolidator when offline or when model output is absent: enforces 20/80 split, validity tags, path cleanup, and <=150 lines."""
    today = _today_ymd()
    project_name = delta.get("project_name") or store.workspace_root.name

    existing_decisions: list[str] = []
    existing_finding_rows: list[str] = []
    existing_pages: dict[str, str] = {}
    if store.pages_dir.exists():
        for pfp in sorted(store.pages_dir.rglob("*.md")):
            rel_p = pfp.relative_to(store.wiki_dir).as_posix()
            txt, _ = normalize_relative_dates(pfp.read_text(encoding="utf-8", errors="replace"))
            existing_pages[rel_p] = txt

    if store.exists():
        old_idx, _ = normalize_relative_dates(store.index_path.read_text(encoding="utf-8", errors="replace"))
        sec_mode = ""
        for ln in old_idx.splitlines():
            s = ln.strip()
            if s.startswith("## 一、"):
                sec_mode = "s1"
                continue
            if s.startswith("## 二、"):
                sec_mode = "s2"
                continue
            if s.startswith("## 三、"):
                sec_mode = "s3"
                continue
            if sec_mode == "s1" and s.startswith("- "):
                existing_decisions.append(s)
            elif sec_mode == "s3" and s.startswith("- "):
                existing_finding_rows.append(s)

    # Flag missing file paths detected by deterministic linter
    missing_set = {m["path"] for m in (lint_report.get("missing_paths") or [])}
    cleaned_decisions: list[str] = []
    for d_ln in existing_decisions:
        for mp in missing_set:
            if f"`{mp}`" in d_ln and "路径已移除或改名" not in d_ln:
                d_ln = f"{d_ln}（注：`{mp}` 路径已移除或改名，待核对）"
        cleaned_decisions.append(d_ln)

    conflicts = list(store.list_conflicts())
    decisions_map: dict[str, str] = {}
    superseded_history: list[str] = []
    new_decisions: list[str] = []
    new_gotchas: list[str] = []
    global_candidates: list[dict[str, str]] = []

    # Process inbox notes
    for note in delta.get("inbox_notes") or []:
        raw_txt = str(note.get("text") or "").strip()
        if not raw_txt or is_ephemeral_task_constraint(raw_txt):
            continue
        norm_txt, _ = normalize_relative_dates(raw_txt)
        cat = str(note.get("category") or "note").lower()
        gid = note.get("group_id") or "project"
        mno = note.get("msg_no") or 0
        src_tag = f"[来源: {gid}#{mno} · {today}]" if mno else f"[来源: {gid} · {today}]"

        if cat in ("forbidden", "dislike", "habit", "preference"):
            global_candidates.append({"category": cat, "text": norm_txt, "source": src_tag})
            continue

        # Detect simple contradiction on same key topic (`A：xxx` vs `A：yyy`)
        if "：" in norm_txt or ":" in norm_txt:
            sep = "：" if "：" in norm_txt else ":"
            topic_k, val_v = [x.strip() for x in norm_txt.split(sep, 1)]
            if topic_k and val_v:
                if cat == "superseded" or "改为" in val_v or "替代" in val_v:
                    for idx_old, old_line in enumerate(list(cleaned_decisions)):
                        if topic_k in old_line and val_v not in old_line:
                            superseded_history.append(f"- [状态: 已被新决定替代 -> {topic_k}] {old_line.lstrip('- ')}")
                            cleaned_decisions[idx_old] = ""
                elif topic_k in decisions_map and decisions_map[topic_k] != val_v:
                    cid = f"conf-{hashlib.sha1(topic_k.encode('utf-8')).hexdigest()[:6]}"
                    if not any(c.get("id") == cid for c in conflicts):
                        conflicts.append(
                            {
                                "id": cid,
                                "topic": topic_k,
                                "option_a": decisions_map[topic_k],
                                "option_b": val_v,
                                "created_at": today,
                            }
                        )
                    new_decisions.append(f"- [状态: 待确认争议] {norm_txt} {src_tag}")
                    continue
                decisions_map[topic_k] = val_v

        status_lbl = "有适用前提" if ("前提" in norm_txt or "仅在" in norm_txt or "当" in norm_txt[:6]) else "现行有效"
        formatted = f"- [状态: {status_lbl}] {norm_txt} {src_tag}"
        if cat in ("gotcha", "pitfall", "bug"):
            new_gotchas.append(formatted)
        else:
            new_decisions.append(formatted)

    # Process incremental group slices (20% durable consensus -> decisions page; 80% discussion -> 1-line finding aid pointer!)
    for gs in delta.get("group_slices") or []:
        gname = gs["group_name"]
        gid = gs["group_id"]
        m_start = gs["msg_start"]
        m_end = gs["msg_end"]
        for cons in gs.get("durable_consensus") or []:
            norm_c, _ = normalize_relative_dates(cons)
            entry_c = f"- [状态: 现行有效] {norm_c} [来源: {gname}#{m_end} · {today}]"
            if entry_c not in cleaned_decisions and entry_c not in new_decisions:
                new_decisions.append(entry_c)

        # Scan user messages for explicit dislikes / redlines ("禁止...", "不要...", "讨厌...")
        for m in gs.get("messages") or []:
            if m.get("sender_id") == "user" or m.get("pref_vote") == "down":
                m_txt = str(m.get("text") or "").strip()
                if any(kw in m_txt for kw in ("禁止", "严禁", "反感", "讨厌", "别用")) and not is_ephemeral_task_constraint(m_txt):
                    cat_g = "forbidden" if ("禁止" in m_txt or "严禁" in m_txt) else "dislike"
                    global_candidates.append(
                        {
                            "category": cat_g,
                            "text": m_txt[:140],
                            "source": f"{gname} #{m.get('msg_no', 0)}",
                        }
                    )

        # 80% process history -> one-line Archival Finding Aid pointer (never rewrite full chat into bloated prose!)
        goal_brief = (gs.get("goal") or gname).replace("\n", " ")[:70]
        done_cnt = len(gs.get("done_steps") or [])
        arch_tag = "已归档结项" if gs.get("archived") else "阶段推进"
        pointer_row = (
            f"- `{today}` | `{gname}`（`{gid}` `#{m_start}-#{m_end}`，{arch_tag}"
            + (f"，完成 {done_cnt} 步" if done_cnt else "")
            + f"）：{goal_brief}"
        )
        if not any(f"`{gid}` `#{m_start}-#{m_end}`" in r for r in existing_finding_rows):
            existing_finding_rows.insert(0, pointer_row)

    merged_decisions = [x for x in (new_decisions + cleaned_decisions) if x.strip()]
    # Deduplicate while preserving order
    dedup_decisions: list[str] = []
    seen_d: set[str] = set()
    for dl in merged_decisions:
        core_key = re.sub(r"\[来源:.*?\]", "", dl).strip()
        if core_key not in seen_d:
            seen_d.add(core_key)
            dedup_decisions.append(dl)

    pages_out = dict(existing_pages)
    if dedup_decisions or superseded_history:
        dec_lines = ["# 本项目已拍板决定与约束清单", ""] + dedup_decisions
        if superseded_history:
            dec_lines += [
                "",
                "<details><summary>查看历史变更原因（已替代旧决定）</summary>",
                "",
                *superseded_history,
                "",
                "</details>",
            ]
        pages_out["pages/decisions.md"] = "\n".join(dec_lines) + "\n"

    if new_gotchas or "pages/gotchas.md" in pages_out:
        prev_g = pages_out.get("pages/gotchas.md", "# 本项目避坑指南与运行注意事项\n").rstrip()
        add_g = [g for g in new_gotchas if g not in prev_g]
        if add_g:
            pages_out["pages/gotchas.md"] = prev_g + "\n" + "\n".join(add_g) + "\n"

    # Build concise 3-part handoff-ordered INDEX.md (<= max_index_lines)
    idx_out: list[str] = [
        f"# 项目百科总目录 · {project_name}",
        f"> 最近整理：{today} · 高频定论见专题页，过程细节按门牌号查原始记录",
        "",
    ]
    if conflicts:
        idx_out.extend(
            [
                "<!-- CONFLICTS_PENDING_START -->",
                f"> ⚠️ **发现 {len(conflicts)} 处说法不一致，待你确认以哪个为准**："
                + "；".join(f"「{c.get('topic', '')}」（A: {c.get('option_a', '')} / B: {c.get('option_b', '')}）" for c in conflicts[:3]),
                "<!-- CONFLICTS_PENDING_END -->",
                "",
            ]
        )

    idx_out.append("## 一、必守约束与近期现行决定")
    for dl in dedup_decisions[:18]:
        idx_out.append(dl)
    if not dedup_decisions:
        idx_out.append("- （暂无跨协作组长期决定，推进产生定论后自动提炼至此）")

    idx_out.append("")
    idx_out.append("## 二、专题说明页目录（按需翻阅）")
    for rel_p in sorted(pages_out.keys()):
        first_h = next((ln.lstrip("# ").strip() for ln in pages_out[rel_p].splitlines() if ln.strip().startswith("#")), rel_p)
        idx_out.append(f"- [{first_h}]({rel_p})")
    if not pages_out:
        idx_out.append("- （当前体量精简，核心结论已直接列于上方，无需拆分额外子页）")

    idx_out.append("")
    idx_out.append("## 三、历史记录导引表（按 #消息号 查一手原文）")
    for row in existing_finding_rows[:35]:
        idx_out.append(row)
    if not existing_finding_rows:
        idx_out.append("- （暂无历史归档导引记录）")

    if len(idx_out) > max_index_lines:
        idx_out = idx_out[: max_index_lines - 1] + [f"<!-- 已按 {max_index_lines} 行上限精简，更多记录见专题页与原始群聊档案 -->"]

    return {
        "summary": f"整理更新完成：提炼现行结论 {len(new_decisions)} 条、避坑经验 {len(new_gotchas)} 条、原文导引 {len(delta.get('group_slices') or [])} 组",
        "index_markdown": "\n".join(idx_out) + "\n",
        "pages": pages_out,
        "conflicts": conflicts,
        "global_profile_candidates": global_candidates,
    }


def _extract_wiki_update_json(raw_text: str) -> dict[str, Any] | None:
    m = re.search(r"```(?:unitable-wiki-update|json)\s*(\{.*?\})\s*```", raw_text or "", flags=re.DOTALL)
    cand = m.group(1) if m else (raw_text or "").strip()
    if not cand.startswith("{"):
        return None
    try:
        obj = json.loads(cand)
        if isinstance(obj, dict) and isinstance(obj.get("index_markdown"), str):
            return obj
    except Exception:
        return None
    return None


async def run_project_dream_consolidation(
    *,
    db: Any,
    workspace_root: str | pathlib.Path,
    trigger: str = "scheduled",
    mode: str = "fast",
    force: bool = False,
    max_index_lines: int = 150,
    model_runner_fn: Any = None,
) -> dict[str, Any]:
    """Execute one complete Dream Consolidation pass on `<workspace_root>/.unitable/wiki/` (`S14-v0.2` Ch 5).

    1. Zero-Token cursor delta check -> strictly 0 model calls when `not has_delta` (unless `force=True` for manual lint).
    2. Zero-Token deterministic path/link/date lint.
    3. Model-assisted synthesis (or clean deterministic synthesis when offline), guarded by SnapshotGuard & <=150 line cap.
    """
    ws = pathlib.Path(workspace_root).expanduser().resolve()
    delta = collect_project_incremental_delta(db, ws)
    store = ProjectWikiStore(ws)

    if not delta["has_delta"] and not force:
        return {
            "ok": True,
            "status": "no_delta_zero_cost",
            "model_called": False,
            "workspace_root": str(ws),
            "summary": "无新增对话或待整理记录，跳过模型调用（0 Token）",
        }

    lint_before = DeterministicWikiLinter.inspect(ws, max_index_lines=max_index_lines)
    existing_idx = store.index_path.read_text(encoding="utf-8", errors="replace") if store.exists() else ""

    plan_result: dict[str, Any] | None = None
    model_called = False
    if callable(model_runner_fn) and (delta["has_delta"] or mode == "deep"):
        prompt = build_dream_consolidation_prompt(
            project_name=delta["project_name"],
            existing_index_md=existing_idx,
            lint_report=lint_before,
            delta=delta,
            mode=mode,
            max_index_lines=max_index_lines,
        )
        raw_out = await model_runner_fn(prompt, delta)
        model_called = True
        parsed = _extract_wiki_update_json(str(raw_out or ""))
        if parsed:
            plan_result = parsed

    if plan_result is None:
        plan_result = _deterministic_consolidate_wiki(store, delta, lint_before, max_index_lines=max_index_lines)

    store.ensure_dirs()
    summary_str = str(plan_result.get("summary") or f"{trigger} 整理更新项目百科").strip()
    snap_id = store.create_snapshot(summary_str)

    # Enforce explicit dates & line cap on index_markdown
    idx_norm, _ = normalize_relative_dates(str(plan_result.get("index_markdown") or ""))
    idx_lines = idx_norm.splitlines()
    if len(idx_lines) > max_index_lines:
        idx_lines = idx_lines[: max_index_lines - 1] + [f"<!-- 已按 {max_index_lines} 行导读上限自动精简 -->"]
    store.index_path.write_text("\n".join(idx_lines).rstrip() + "\n", encoding="utf-8")

    # Safely write pages strictly inside `.unitable/wiki/pages/`
    pages_dict = plan_result.get("pages") or {}
    if isinstance(pages_dict, dict):
        for rel_p, body_txt in pages_dict.items():
            clean_rel = rel_p if str(rel_p).startswith("pages/") else f"pages/{pathlib.Path(str(rel_p)).name}"
            target_fp = _safe_wiki_rel_path(store.wiki_dir, clean_rel)
            if target_fp.suffix.lower() != ".md":
                target_fp = target_fp.with_suffix(".md")
            target_fp.parent.mkdir(parents=True, exist_ok=True)
            p_norm, _ = normalize_relative_dates(str(body_txt or ""))
            target_fp.write_text(p_norm.rstrip() + "\n", encoding="utf-8")

    if isinstance(plan_result.get("conflicts"), list):
        store.save_conflicts(plan_result["conflicts"])

    # Mark inbox notes processed & advance incremental cursors
    processed_ids = {str(n.get("id")) for n in (delta.get("inbox_notes") or []) if n.get("id")}
    store.mark_inbox_notes_processed(processed_ids)

    cur_state = store.load_cursor_state()
    cur_state["group_cursors"] = delta["next_cursors"]
    cur_state["last_consolidated_at"] = _now_iso()
    cur_state["last_consolidated_ts"] = time.time()
    cur_state["last_trigger"] = trigger
    store.save_cursor_state(cur_state)
    store.append_changelog(f"[{trigger}] {summary_str}", snap_id=snap_id)

    # Queue global user-profile candidates into pending notes for Butler confirmation card (NEVER auto-overwrite preferences!)
    queued_global = 0
    cand_global = plan_result.get("global_profile_candidates") or []
    if cand_global and db is not None:
        cur_pref = db.get_current_preferences() or {}
        pending = list(cur_pref.get("pending_notes") or [])
        existing_txts = {str(x.get("text") or "").strip() for x in pending}
        for gc in cand_global:
            if not isinstance(gc, dict):
                continue
            g_txt = sanitize_objective_profile_text(str(gc.get("text") or ""))
            if g_txt and g_txt not in existing_txts and not is_ephemeral_task_constraint(g_txt):
                existing_txts.add(g_txt)
                pending.append(
                    {
                        "id": f"mem-{uuid.uuid4().hex[:8]}",
                        "category": str(gc.get("category") or "dislike"),
                        "text": g_txt[:260],
                        "source": str(gc.get("source") or f"项目整理（{delta['project_name']}）"),
                        "created_at": _now_iso(),
                    }
                )
                queued_global += 1
        if queued_global > 0:
            db.update_pending_preference_notes(pending)

    lint_after = DeterministicWikiLinter.inspect(ws, max_index_lines=max_index_lines)
    return {
        "ok": True,
        "status": "consolidated",
        "model_called": model_called,
        "snapshot_id": snap_id,
        "summary": summary_str,
        "queued_global_candidates": queued_global,
        "overview": store.get_overview(max_index_lines=max_index_lines),
        "lint_after": lint_after,
    }


def collect_global_profile_candidates_across_groups(
    db: Any,
    data_dir: str | pathlib.Path,
) -> dict[str, Any]:
    """Zero-Token incremental scan across ALL groups (including non-wiki discussion groups) for explicit user redlines/dislikes (`S14-v0.3`)."""
    root = pathlib.Path(data_dir).expanduser().resolve() / "memory" / "global"
    root.mkdir(parents=True, exist_ok=True)
    cursor_fp = root / "cursor_state.json"
    state: dict[str, Any] = {"group_cursors": {}, "last_scanned_at": ""}
    if cursor_fp.exists():
        try:
            loaded = json.loads(cursor_fp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state.update(loaded)
        except Exception:
            pass
    group_cursors: dict[str, int] = {str(k): int(v or 0) for k, v in (state.get("group_cursors") or {}).items()}
    next_cursors = dict(group_cursors)

    cur_pref = db.get_current_preferences() or {}
    sec = normalize_global_profile_sections(cur_pref)
    existing_formal: set[str] = set()
    for r in sec.get("forbidden_rules") or []:
        existing_formal.add(str(r.get("text") or "").strip())
    for d in sec.get("dislikes") or []:
        existing_formal.add(str(d).strip())
    for h in sec.get("work_habits") or []:
        existing_formal.add(str(h).strip())

    pending = list(cur_pref.get("pending_notes") or [])
    existing_pending = {str(x.get("text") or "").strip() for x in pending}
    queued_new = 0
    scanned_msgs = 0

    for g in db.list_groups(include_archived=True):
        gid = g["id"]
        gname = g.get("name") or gid
        prev_no = int(group_cursors.get(gid) or 0)
        msgs = [m for m in db.list_messages(gid) if int(m.get("msg_no") or 0) > prev_no and m.get("kind") != "notice"]
        if not msgs:
            continue
        next_cursors[gid] = max([prev_no] + [int(m.get("msg_no") or 0) for m in msgs])
        for m in msgs:
            scanned_msgs += 1
            is_user = m.get("sender_id") == "user"
            ptag = m.get("pref_tag") if isinstance(m.get("pref_tag"), dict) else {}
            is_down = ptag.get("vote") == "down"
            if not is_user and not is_down:
                continue
            raw_txt = str(m.get("text") or "").strip()
            if not raw_txt or is_ephemeral_task_constraint(raw_txt):
                continue
            for seg in re.split(r"[。\n！？!?；;]+", raw_txt):
                seg_clean = sanitize_objective_profile_text(seg.strip())
                if len(seg_clean) < 6 or is_ephemeral_task_constraint(seg_clean):
                    continue
                if any(kw in seg_clean for kw in ("禁止", "严禁", "反感", "讨厌", "以后不要", "以后别", "不要再用", "别生造")):
                    cat = "forbidden" if ("禁止" in seg_clean or "严禁" in seg_clean) else "dislike"
                    cand_txt = seg_clean[:200]
                    if cand_txt not in existing_formal and cand_txt not in existing_pending:
                        existing_pending.add(cand_txt)
                        pending.append(
                            {
                                "id": f"mem-{uuid.uuid4().hex[:8]}",
                                "category": cat,
                                "text": cand_txt,
                                "source": f"{gname} #{m.get('msg_no', 0)}",
                                "created_at": _now_iso(),
                            }
                        )
                        queued_new += 1

    if next_cursors != group_cursors or queued_new > 0:
        state["group_cursors"] = next_cursors
        state["last_scanned_at"] = _now_iso()
        cursor_fp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if queued_new > 0:
        db.update_pending_preference_notes(pending)

    return {
        "scanned_messages": scanned_msgs,
        "queued_new": queued_new,
        "pending_total": len(pending),
    }
