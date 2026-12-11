"""DeepSeek Harness Compatible `SKILL.md` Discovery, Parser, Renderer & Capability Filter (`S19-v0.1`).

Implements industry-standard & `@deepseek-ai/dsh-skill-filesystem` compatible Skills:
- Supports both directory bundles (`<root>/<name>/SKILL.md` with sibling `scripts/`, `references/`, `assets/`)
  and flat single-file skills (`<root>/<name>.md`).
- Strictly emits `dsh`-valid YAML frontmatter (`name` in kebab-case, `description`, `whenToUse`,
  `disable-model-invocation`, `user-invocable`, `metadata`) and never emits camelCase invocation keys.
- Scans project and user skill roots read-only in deterministic rank order (project overrides user global).
- Filters model-visible `<available_skills>` catalog by `model_invocable`, user enable/disable state,
  member OS permission (`read` / `write` / `exec`), and software connection kind (`native_app` / `api_only`).
"""

from __future__ import annotations

import glob
import os
import pathlib
import re
import sys
from typing import Any

_PY_CMD = "python" if sys.platform == "win32" else "python3"

from .asset_registry import BUILTIN_CHECKLISTS, render_checklist_markdown
from .policy import CAPABILITY_LABELS_CN

DSH_KEBAB_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_FRONTMATTER_RE = re.compile(r"\A---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)\Z")
_BOOL_TRUE = {"true", "yes", "on", "1"}
_BOOL_FALSE = {"false", "no", "off", "0"}

_SCAN_CACHE: dict[tuple[str, ...], tuple[float, list[dict[str, Any]]]] = {}
_SCAN_CACHE_TTL_SEC = 4.0


def to_dsh_kebab_name(raw: str, fallback: str = "custom-skill") -> str:
    """Normalize an arbitrary slug/id into strict DeepSeek Harness kebab-case (`^[a-z0-9]+(-[a-z0-9]+)*$`)."""
    s = str(raw or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    if not s or not DSH_KEBAB_NAME_RE.match(s):
        return fallback
    return s[:64].rstrip("-") or fallback


def _unquote_yaml_scalar(val: str) -> str:
    v = val.strip()
    if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
        inner = v[1:-1]
        if v[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
        else:
            inner = inner.replace("''", "'")
        return inner.strip()
    return v


def _parse_bool(val: Any, default: bool) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val or "").strip().lower()
    if s in _BOOL_TRUE:
        return True
    if s in _BOOL_FALSE:
        return False
    return default


def _quote_yaml_str(val: str) -> str:
    clean = " ".join(str(val or "").splitlines()).strip()
    escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def parse_skill_frontmatter(raw_markdown: str) -> tuple[dict[str, Any], str]:
    """Zero-dependency parser for `SKILL.md` YAML frontmatter + Markdown body."""
    text = str(raw_markdown or "")
    if text.startswith("\ufeff"):
        text = text[1:]
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text.strip()

    fm_lines = m.group(1).splitlines()
    body = m.group(2).strip()
    data: dict[str, Any] = {}
    i = 0
    n = len(fm_lines)

    while i < n:
        line = fm_lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        # Top-level key
        if line[0].isspace() or ":" not in line:
            i += 1
            continue
        key, rest = line.split(":", 1)
        key = key.strip()
        val_raw = rest.strip()
        i += 1

        # Block scalar (`|` or `>`)
        if val_raw in ("|", ">", "|-", ">-", "|+", ">+"):
            fold = val_raw.startswith(">")
            block_parts: list[str] = []
            while i < n:
                nxt = fm_lines[i]
                if nxt.strip() == "":
                    block_parts.append("")
                    i += 1
                    continue
                if nxt[0].isspace():
                    block_parts.append(nxt.strip())
                    i += 1
                    continue
                break
            joiner = " " if fold else "\n"
            data[key] = joiner.join(block_parts).strip()
            continue

        # Nested mapping or list (e.g. `metadata:`)
        if val_raw == "":
            nested_map: dict[str, Any] = {}
            nested_list: list[str] = []
            while i < n:
                nxt = fm_lines[i]
                nxt_s = nxt.strip()
                if not nxt_s or nxt_s.startswith("#"):
                    i += 1
                    continue
                if not nxt[0].isspace():
                    break
                if nxt_s.startswith("- "):
                    nested_list.append(_unquote_yaml_scalar(nxt_s[2:]))
                elif ":" in nxt_s:
                    nk, nv = nxt_s.split(":", 1)
                    nv_s = nv.strip()
                    if nv_s.startswith("[") and nv_s.endswith("]"):
                        items = [_unquote_yaml_scalar(x) for x in nv_s[1:-1].split(",") if x.strip()]
                        nested_map[nk.strip()] = items
                    else:
                        nested_map[nk.strip()] = _unquote_yaml_scalar(nv_s)
                i += 1
            if nested_map:
                data[key] = nested_map
            elif nested_list:
                data[key] = nested_list
            else:
                data[key] = ""
            continue

        if val_raw.startswith("[") and val_raw.endswith("]"):
            data[key] = [_unquote_yaml_scalar(x) for x in val_raw[1:-1].split(",") if x.strip()]
        else:
            data[key] = _unquote_yaml_scalar(val_raw)

    return data, body


def render_dsh_skill_markdown(item: dict[str, Any]) -> str:
    """Render a UniTable built-in or custom skill into strict DeepSeek Harness compatible `SKILL.md` format."""
    raw_slug = str(item.get("name") or item.get("slug") or item.get("id") or "custom-skill")
    dsh_name = to_dsh_kebab_name(raw_slug, fallback="custom-skill")
    desc = str(
        item.get("description")
        or item.get("summary_en")
        or item.get("summary")
        or item.get("title_en")
        or item.get("title")
        or dsh_name
    ).strip()
    when_to_use = str(
        item.get("whenToUse")
        or item.get("when_to_use")
        or item.get("summary")
        or ""
    ).strip()
    disable_model = bool(item.get("disable_model_invocation", False))
    if "model_invocable" in item and item.get("model_invocable") is False:
        disable_model = True
    user_invocable = _parse_bool(item.get("user_invocable", True), True)

    caps = [str(c).strip() for c in (item.get("required_capabilities") or ["text_only"]) if str(c).strip()]
    req_perm = str(item.get("requires_permission") or "").strip()
    if not req_perm:
        if "shell_exec" in caps:
            req_perm = "exec"
        elif "fs_write" in caps:
            req_perm = "write"
        else:
            req_perm = "read"

    fm_lines = [
        "---",
        f"name: {dsh_name}",
        f"description: {_quote_yaml_str(desc)}",
    ]
    if when_to_use:
        fm_lines.append(f"whenToUse: {_quote_yaml_str(when_to_use)}")
    if disable_model:
        fm_lines.append("disable-model-invocation: true")
    fm_lines.append(f"user-invocable: {'true' if user_invocable else 'false'}")
    fm_lines.extend(
        [
            "metadata:",
            f"  unitable_id: {_quote_yaml_str(str(item.get('id') or dsh_name))}",
            f"  title_zh: {_quote_yaml_str(str(item.get('title') or dsh_name))}",
            f"  category: {_quote_yaml_str(str(item.get('category') or '通用'))}",
            f"  requires_permission: {_quote_yaml_str(req_perm)}",
            f"  required_capabilities: [{', '.join(_quote_yaml_str(c) for c in caps)}]",
            f"  recommended_model_trait: {_quote_yaml_str(str(item.get('recommended_model_trait') or '均衡推理型'))}",
            f"  license: {_quote_yaml_str(str(item.get('license') or 'MIT'))}",
            "---",
            "",
        ]
    )

    explicit_body = str(item.get("instructions_md") or item.get("body") or "").strip()
    if explicit_body:
        # Strip accidental duplicate frontmatter if user pasted full SKILL.md into instructions
        _, stripped_body = parse_skill_frontmatter(explicit_body)
        body_md = stripped_body or explicit_body
    else:
        body_md = render_checklist_markdown(item, lang="en").strip()

    return "\n".join(fm_lines) + body_md + "\n"


def list_skill_resources(resource_base: pathlib.Path, exclude_file: pathlib.Path | None = None, limit: int = 30) -> list[str]:
    """List relative resource files (`scripts/`, `references/`, `assets/`, etc.) inside a bundle skill directory."""
    if not resource_base.exists() or not resource_base.is_dir():
        return []
    out: list[str] = []
    skip_dirs = {".git", "__pycache__", "node_modules", ".venv", ".DS_Store"}
    excl_resolved = exclude_file.resolve() if exclude_file else None
    try:
        for root, dirs, files in os.walk(resource_base):
            rel_dir = pathlib.Path(root).relative_to(resource_base)
            if len(rel_dir.parts) > 3:
                dirs[:] = []
                continue
            dirs[:] = sorted(d for d in dirs if d not in skip_dirs and not d.startswith("."))
            for fn in sorted(files):
                if fn.startswith("."):
                    continue
                fp = pathlib.Path(root) / fn
                if excl_resolved and fp.resolve() == excl_resolved:
                    continue
                out.append(fp.relative_to(resource_base).as_posix())
                if len(out) >= limit:
                    return out
    except OSError:
        return out
    return out


def render_loaded_skill_content(skill: dict[str, Any]) -> str:
    """Render full loaded skill body in DeepSeek Harness `<skill_content>` canonical XML wrapper."""
    name = str(skill.get("name") or skill.get("slug") or skill.get("id") or "skill")
    body = str(skill.get("instructions_md") or "").strip()
    if not body:
        body = render_checklist_markdown(skill, lang="en").strip()
    resources = list(skill.get("resources") or [])
    res_base = str(skill.get("resource_base") or "")
    parts = [f'<skill_content name="{name}">']
    if resources:
        base_attr = f' base="{res_base}"' if res_base else ""
        res_lines = "\n".join(f"- {r}" for r in resources[:30])
        parts.append(f"<skill_resources{base_attr}>\n{res_lines}\n</skill_resources>\n")
    parts.append(f"<skill_instructions>\n{body}\n</skill_instructions>")
    parts.append("</skill_content>")
    return "\n".join(parts)


def _infer_capabilities_from_skill(fm: dict[str, Any], body: str) -> tuple[list[str], str]:
    meta = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
    raw_caps = meta.get("required_capabilities") or fm.get("required_capabilities")
    if isinstance(raw_caps, list) and raw_caps:
        caps = [str(c).strip() for c in raw_caps if str(c).strip()]
    elif isinstance(raw_caps, str) and raw_caps.strip():
        caps = [c.strip() for c in raw_caps.split(",") if c.strip()]
    else:
        caps = []

    req_perm = str(meta.get("requires_permission") or fm.get("requires_permission") or "").strip().lower()
    if req_perm == "exec" and "shell_exec" not in caps:
        caps = ["fs_write", "shell_exec"]
    elif req_perm == "write" and "fs_write" not in caps:
        caps = ["fs_write"]
    elif not caps:
        # Conservative capability inference for external SKILL.md files when metadata is absent:
        # Check if skill bundles executable scripts or explicitly requires running commands/writing files
        low = f"{fm.get('description', '')} {fm.get('whenToUse', '')}".lower()
        if any(k in low for k in ("run command", "shell", "cli", "execute script", "docker", "终端命令", "执行命令")):
            caps = ["fs_search_read", "shell_exec"]
            req_perm = "exec"
        elif any(k in low for k in ("create file", "edit file", "modify code", "scaffold", "修改文件", "生成代码")):
            caps = ["fs_write"]
            req_perm = "write"
        elif any(k in low for k in ("codebase", "read file", "inspect", "directory", "源码", "目录")):
            caps = ["fs_search_read"]
            req_perm = "read"
        else:
            caps = ["text_only"]
            req_perm = "read"

    if not req_perm:
        if "shell_exec" in caps:
            req_perm = "exec"
        elif "fs_write" in caps:
            req_perm = "write"
        else:
            req_perm = "read"
    return caps, req_perm


def find_project_root(workspace_root: str) -> pathlib.Path | None:
    """Walk upward from `workspace_root` to find nearest `.git` directory, falling back to `workspace_root`."""
    raw = (workspace_root or "").strip()
    if not raw:
        return None
    try:
        start = pathlib.Path(raw).expanduser().resolve()
    except Exception:
        return None
    if not start.exists():
        return None
    cur = start if start.is_dir() else start.parent
    for _ in range(12):
        if (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return start if start.is_dir() else None


def _load_skill_entry_from_file(
    skill_file: pathlib.Path,
    *,
    entry_name: str,
    is_bundle_dir: bool,
    source_group: str,
    source_label: str,
    rank: int,
    editable: bool = False,
) -> dict[str, Any] | None:
    try:
        raw_text = skill_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fm, body = parse_skill_frontmatter(raw_text)
    meta = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}

    raw_name = str(fm.get("name") or entry_name).strip()
    if not raw_name:
        return None
    dsh_valid_name = bool(DSH_KEBAB_NAME_RE.match(raw_name))
    norm_name = raw_name if dsh_valid_name else to_dsh_kebab_name(raw_name, fallback=to_dsh_kebab_name(entry_name))

    desc = str(fm.get("description") or "").strip()
    if not desc:
        for ln in body.splitlines():
            s = ln.strip()
            if s and not s.startswith("#") and not s.startswith("```"):
                desc = s[:180]
                break
    if not desc:
        desc = norm_name

    when_to_use = str(fm.get("whenToUse") or fm.get("when_to_use") or meta.get("whenToUse") or "").strip()
    disable_model = _parse_bool(fm.get("disable-model-invocation", False), False)
    user_invocable = _parse_bool(fm.get("user-invocable", True), True)
    caps, req_perm = _infer_capabilities_from_skill(fm, body)

    resource_base = skill_file.parent
    resources = list_skill_resources(resource_base, exclude_file=skill_file) if is_bundle_dir else []
    unitable_id = str(meta.get("unitable_id") or f"skill:{norm_name}")
    title_zh = str(meta.get("title_zh") or fm.get("title") or norm_name)
    category = str(meta.get("category") or ("项目技能" if source_group == "project" else ("自建技能" if editable else "本机外部技能")))

    return {
        "id": unitable_id,
        "name": norm_name,
        "raw_name": raw_name,
        "dsh_compatible": dsh_valid_name and bool(fm.get("description")),
        "slug": norm_name,
        "title": title_zh,
        "title_en": norm_name,
        "category": category,
        "description": desc,
        "summary": desc,
        "summary_en": desc,
        "whenToUse": when_to_use,
        "when_to_use": when_to_use,
        "disable_model_invocation": disable_model,
        "model_invocable": not disable_model,
        "user_invocable": user_invocable,
        "required_capabilities": caps,
        "required_capabilities_label": "、".join(CAPABILITY_LABELS_CN.get(c, c) for c in caps),
        "requires_permission": req_perm,
        "default_perm": req_perm,
        "recommended_model_trait": str(meta.get("recommended_model_trait") or "均衡推理型"),
        "license": str(meta.get("license") or fm.get("license") or "本地"),
        "source_group": source_group,
        "source_label": source_label,
        "source_note": f"{source_label}（{skill_file.parent.name if is_bundle_dir else skill_file.name}）",
        "file_path": str(skill_file),
        "resource_base": str(resource_base),
        "resources": resources,
        "entry_shape": "bundle" if is_bundle_dir else "flat_md",
        "rank": rank,
        "is_builtin": False,
        "is_external": not editable,
        "editable": editable,
        "instructions_md": body,
    }


def _scan_single_skill_root(
    root_dir: pathlib.Path,
    *,
    source_group: str,
    source_label: str,
    rank: int,
    skip_System: bool = False,
    editable: bool = False,
) -> list[dict[str, Any]]:
    if not root_dir.exists() or not root_dir.is_dir():
        return []
    found: list[dict[str, Any]] = []
    try:
        entries = sorted(root_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []

    for entry in entries:
        ename = entry.name
        if ename.startswith("."):
            if skip_System and ename == ".system":
                continue
            continue
        try:
            is_dir = entry.is_dir()
            is_file = entry.is_file()
        except OSError:
            continue

        if is_dir:
            skill_md = entry / "SKILL.md"
            if skill_md.exists() and skill_md.is_file():
                parsed = _load_skill_entry_from_file(
                    skill_md,
                    entry_name=ename,
                    is_bundle_dir=True,
                    source_group=source_group,
                    source_label=source_label,
                    rank=rank,
                    editable=editable,
                )
                if parsed:
                    found.append(parsed)
        elif is_file and ename.lower().endswith(".md") and ename.upper() not in ("README.MD", "INDEX.MD", "CHECKLISTS_INDEX.MD"):
            stem = entry.stem
            parsed = _load_skill_entry_from_file(
                entry,
                entry_name=stem,
                is_bundle_dir=False,
                source_group=source_group,
                source_label=source_label,
                rank=rank,
                editable=editable,
            )
            if parsed:
                found.append(parsed)
    return found


def _builtin_or_custom_to_skill_dict(item: dict[str, Any], *, is_builtin: bool) -> dict[str, Any]:
    raw_slug = str(item.get("slug") or item.get("name") or item.get("id") or "skill")
    dsh_name = to_dsh_kebab_name(raw_slug, fallback="unitable-skill")
    caps = list(item.get("required_capabilities") or ["text_only"])
    req_perm = str(item.get("requires_permission") or item.get("default_perm") or "").strip()
    if req_perm not in ("read", "write", "exec"):
        req_perm = "exec" if "shell_exec" in caps else ("write" if "fs_write" in caps else "read")
    desc_en = str(item.get("description") or item.get("summary_en") or item.get("summary") or item.get("title") or dsh_name).strip()
    desc_zh = str(item.get("summary") or item.get("description") or item.get("title") or dsh_name).strip()
    when_to_use = str(item.get("whenToUse") or item.get("when_to_use") or desc_zh).strip()
    disable_model = _parse_bool(item.get("disable_model_invocation", False), False)
    user_invocable = _parse_bool(item.get("user_invocable", True), True)
    body_md = str(item.get("instructions_md") or "").strip() or render_checklist_markdown(item, lang="en").strip()

    return {
        **item,
        "id": str(item.get("id") or f"cust-{dsh_name}"),
        "name": dsh_name,
        "slug": dsh_name,
        "dsh_compatible": True,
        "title": str(item.get("title") or dsh_name),
        "title_en": str(item.get("title_en") or dsh_name),
        "category": str(item.get("category") or ("官方内置" if is_builtin else "自建技能")),
        "description": desc_en,
        "summary": desc_zh,
        "summary_en": desc_en,
        "whenToUse": when_to_use,
        "when_to_use": when_to_use,
        "disable_model_invocation": disable_model,
        "model_invocable": not disable_model,
        "user_invocable": user_invocable,
        "required_capabilities": caps,
        "required_capabilities_label": "、".join(CAPABILITY_LABELS_CN.get(c, c) for c in caps),
        "requires_permission": req_perm,
        "default_perm": req_perm,
        "source_group": "builtin" if is_builtin else "custom",
        "source_label": "UniTable 官方内置" if is_builtin else "UniTable 自建 / 导入",
        "source_note": str(item.get("source_note") or ("UniTable 官方内置" if is_builtin else "UniTable 自建 Skill")),
        "resources": list(item.get("resources") or []),
        "entry_shape": "bundle",
        "rank": 600 if is_builtin else 310,
        "is_builtin": is_builtin,
        "is_external": False,
        "editable": not is_builtin,
        "instructions_md": body_md,
    }


def discover_all_skills(
    *,
    workspace_root: str = "",
    data_dir: str | pathlib.Path | None = None,
    custom_checklists: list[dict[str, Any]] | None = None,
    home_dir: str | pathlib.Path | None = None,
    include_home_roots: bool = True,
    include_antigravity_roots: bool = True,
    disabled_skills: list[str] | None = None,
    usage_counts: dict[str, int] | None = None,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """Discover and deduplicate Skills across project roots, user roots (`~/.dsh/skills`, etc.), custom DB, and built-ins."""
    import time as _time

    proj_root = find_project_root(workspace_root) if workspace_root else None
    home = pathlib.Path(home_dir).expanduser().resolve() if home_dir else pathlib.Path.home()
    ddir = pathlib.Path(data_dir).expanduser().resolve() if data_dir else None

    cache_sig = (
        str(proj_root or ""),
        str(ddir or ""),
        str(home) if include_home_roots else "no_home",
        "agy" if include_antigravity_roots else "no_agy",
        str(len(custom_checklists or [])),
    )
    now_ts = _time.time()
    cached = _SCAN_CACHE.get(cache_sig)
    if cached and not force_refresh and (now_ts - cached[0]) < _SCAN_CACHE_TTL_SEC:
        raw_merged = [dict(x) for x in cached[1]]
    else:
        candidates: list[dict[str, Any]] = []
        # 1. Project-level roots (rank 100..240)
        if proj_root and (ddir is None or not str(proj_root).startswith(str(ddir))):
            candidates.extend(_scan_single_skill_root(proj_root / ".dsh" / "skills", source_group="project", source_label="当前项目 (.dsh/skills)", rank=100))
            candidates.extend(_scan_single_skill_root(proj_root / ".agents" / "skills", source_group="project", source_label="当前项目 (.agents/skills)", rank=200))
            candidates.extend(_scan_single_skill_root(proj_root / ".claude" / "skills", source_group="project", source_label="当前项目 (.claude/skills)", rank=220))
            candidates.extend(_scan_single_skill_root(proj_root / ".unitable" / "skills", source_group="project", source_label="当前项目 (.unitable/skills)", rank=240))

        # 2. UniTable data_dir custom `SKILL.md` folder + DB custom_assets (rank 300..310)
        if ddir:
            candidates.extend(_scan_single_skill_root(ddir / "skills", source_group="custom", source_label="UniTable 自建 Skills", rank=300, editable=True))
        for cust in custom_checklists or []:
            if cust.get("kind", "checklist") == "checklist":
                candidates.append(_builtin_or_custom_to_skill_dict(cust, is_builtin=False))

        # 3. User-level roots (`~/.dsh/skills` rank 400 skipping `.system`, `~/.agents/skills` rank 500, etc.)
        if include_home_roots and home.exists():
            candidates.extend(
                _scan_single_skill_root(
                    home / ".dsh" / "skills",
                    source_group="user_dsh",
                    source_label="DeepSeek Harness (~/.dsh/skills)",
                    rank=400,
                    skip_System=True,
                )
            )
            candidates.extend(
                _scan_single_skill_root(
                    home / ".agents" / "skills",
                    source_group="user_agents",
                    source_label="通用技能目录 (~/.agents/skills)",
                    rank=500,
                )
            )
            candidates.extend(
                _scan_single_skill_root(
                    home / ".claude" / "skills",
                    source_group="user_other",
                    source_label="Claude 技能目录 (~/.claude/skills)",
                    rank=520,
                )
            )
            if include_antigravity_roots:
                candidates.extend(
                    _scan_single_skill_root(
                        home / ".gemini" / "antigravity" / "builtin" / "skills",
                        source_group="user_other",
                        source_label="Antigravity 内置技能",
                        rank=550,
                    )
                )
                for plug_skill_dir in sorted(glob.glob(str(home / ".gemini" / "config" / "plugins" / "*" / "skills"))):
                    p_dir = pathlib.Path(plug_skill_dir)
                    plug_name = p_dir.parent.name
                    # Check both `<plugin>/skills/SKILL.md` and `<plugin>/skills/<subskill>/SKILL.md`
                    if (p_dir / "SKILL.md").is_file():
                        one = _load_skill_entry_from_file(
                            p_dir / "SKILL.md",
                            entry_name=plug_name,
                            is_bundle_dir=True,
                            source_group="user_other",
                            source_label=f"本机插件 ({plug_name})",
                            rank=560,
                        )
                        if one:
                            candidates.append(one)
                    candidates.extend(
                        _scan_single_skill_root(
                            p_dir,
                            source_group="user_other",
                            source_label=f"本机插件 ({plug_name})",
                            rank=560,
                        )
                    )

        # 4. Built-in 12 practical Skills (rank 600)
        for b_chk in BUILTIN_CHECKLISTS:
            candidates.append(_builtin_or_custom_to_skill_dict(b_chk, is_builtin=True))

        # Deduplicate by normalized `name` in strict rank order (first/lowest rank wins!)
        candidates.sort(key=lambda s: (int(s.get("rank", 999)), str(s.get("name", ""))))
        seen_names: set[str] = set()
        seen_ids: set[str] = set()
        raw_merged = []
        for item in candidates:
            nm = str(item.get("name") or "").lower()
            iid = str(item.get("id") or "").lower()
            if nm in seen_names or (iid and iid in seen_ids):
                continue
            seen_names.add(nm)
            if iid:
                seen_ids.add(iid)
            raw_merged.append(item)

        _SCAN_CACHE[cache_sig] = (now_ts, [dict(x) for x in raw_merged])

    disabled_set = {str(x).strip().lower() for x in (disabled_skills or []) if str(x).strip()}
    u_counts = usage_counts or {}
    out: list[dict[str, Any]] = []
    for sk in raw_merged:
        s_copy = dict(sk)
        sid_l = str(s_copy.get("id") or "").lower()
        snm_l = str(s_copy.get("name") or "").lower()
        s_copy["enabled"] = (sid_l not in disabled_set) and (snm_l not in disabled_set)
        s_copy["usage_count"] = int(u_counts.get(s_copy["id"]) or u_counts.get(s_copy["name"]) or 0)
        out.append(s_copy)
    return out


def is_skill_permitted_for_member(
    skill: dict[str, Any],
    *,
    member_perm: str = "read",
    connection_kind: str = "native_app",
    for_auto_catalog: bool = True,
) -> bool:
    """Enforce enable state, `disable-model-invocation`, member OS permission, and software connection capability."""
    if not skill.get("enabled", True):
        return False
    if for_auto_catalog and not skill.get("model_invocable", True):
        return False

    req_perm = str(skill.get("requires_permission") or skill.get("default_perm") or "read").lower()
    caps = set(skill.get("required_capabilities") or ["text_only"])

    # Unrestricted CLI is never allowed to receive high-privilege or blind-protected orchestration skills unexpectedly,
    # while read/write/exec gates apply strictly to member_perm:
    if "shell_exec" in caps or req_perm == "exec":
        if member_perm != "exec":
            return False
        if connection_kind == "api_only":
            return False
    elif "fs_write" in caps or req_perm == "write":
        if member_perm not in ("write", "exec"):
            return False
        if connection_kind == "api_only":
            return False
    elif connection_kind == "api_only":
        # Direct inference API members have no local filesystem search unless mediated via PlatformToolGateway;
        # hide external host-CLI-specific plugin skills while keeping built-in/project/custom/dsh general skills readable via toolkit_read_asset.
        if skill.get("source_group") == "user_other" and "fs_search_read" in caps:
            return False

    return True


def filter_skills_for_member(
    skills: list[dict[str, Any]],
    *,
    member_perm: str = "read",
    connection_kind: str = "native_app",
    priority_ids: list[str] | None = None,
    max_catalog_items: int = 32,
) -> list[dict[str, Any]]:
    """Filter and prioritize model-invocable skills for a member's `<available_skills>` catalog."""
    prio_set = {str(x).strip().lower() for x in (priority_ids or []) if str(x).strip()}
    permitted = [
        s
        for s in skills
        if is_skill_permitted_for_member(s, member_perm=member_perm, connection_kind=connection_kind, for_auto_catalog=True)
    ]

    def _sort_key(s: dict[str, Any]) -> tuple[int, int, str]:
        is_prio = 0 if (str(s.get("id", "")).lower() in prio_set or str(s.get("name", "")).lower() in prio_set) else 1
        # Order: priority -> project/custom/user_dsh/user_agents/builtin -> user_other plugins
        rank = int(s.get("rank", 600))
        # Keep UniTable built-in & user `.dsh`/`.agents` skills ahead of 70+ generic IDE plugins in compact prompt catalog!
        effective_rank = rank if s.get("source_group") != "user_other" else 750
        return (is_prio, effective_rank, str(s.get("name") or ""))

    permitted.sort(key=_sort_key)
    return permitted[:max_catalog_items]


def build_available_skills_catalog_block(
    skills: list[dict[str, Any]],
    *,
    member_perm: str = "read",
    connection_kind: str = "native_app",
    priority_ids: list[str] | None = None,
    total_discovered_count: int = 0,
) -> str:
    """Build compact `<available_skills>` summary catalog (`name` + `description` + `whenToUse`), never stuffing full steps."""
    selected = filter_skills_for_member(
        skills,
        member_perm=member_perm,
        connection_kind=connection_kind,
        priority_ids=priority_ids,
    )
    if not selected:
        return ""

    prio_set = {str(x).strip().lower() for x in (priority_ids or []) if str(x).strip()}
    if connection_kind == "api_only":
        how_to_load = "Call `toolkit_read_asset(asset_id=\"<skill-name>\")` on demand when a skill matches your current task; never guess its full steps from the summary."
    else:
        how_to_load = (
            "Selectively load a skill ONLY when it directly matches your current task by reading `.unitable/toolkit/skills/<name>/SKILL.md` "
            f"(or running `{_PY_CMD} .unitable/toolkit/bin/unitable-tool read-asset <name>`); never guess full rules from the 1-line summary."
        )

    lines = [
        "<available_skills>",
        how_to_load,
    ]
    for sk in selected:
        nm = sk["name"]
        sid = sk["id"]
        is_prio = (sid.lower() in prio_set) or (nm.lower() in prio_set)
        prio_tag = "[Priority] " if is_prio else ""
        desc = str(sk.get("description") or sk.get("summary_en") or sk.get("summary") or "").replace("\n", " ").strip()[:130]
        wtu = str(sk.get("whenToUse") or "").replace("\n", " ").strip()[:90]
        wtu_part = f" | When: {wtu}" if wtu and wtu.lower() != desc.lower() else ""
        ext_path = sk.get("file_path") if sk.get("is_external") else ""
        path_hint = f" (path: `{ext_path}`)" if ext_path and connection_kind != "api_only" else ""
        lines.append(f"- {prio_tag}`{nm}`: {desc}{wtu_part}{path_hint}")

    if total_discovered_count > len(selected):
        more_n = total_discovered_count - len(selected)
        search_cmd = "`toolkit_assets(keyword=...)`" if connection_kind == "api_only" else f"`{_PY_CMD} .unitable/toolkit/bin/unitable-tool assets <keyword>`"
        lines.append(f"({more_n} additional local skills omitted from compact header; search via {search_cmd} if needed.)")
    lines.append("</available_skills>")
    return "\n".join(lines)


def lookup_and_render_skill(
    query_id_or_name: str,
    *,
    workspace_root: str = "",
    data_dir: str | pathlib.Path | None = None,
    custom_checklists: list[dict[str, Any]] | None = None,
    home_dir: str | pathlib.Path | None = None,
    include_home_roots: bool = True,
    disabled_skills: list[str] | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Find a skill by ID, `SKILL.md` `name`, slug, or title, and return `(ok, rendered_xml_or_err, skill_dict)`."""
    q = str(query_id_or_name or "").strip().lower()
    if not q:
        return False, "请提供要读取的 Skill 名称或编号（先用 toolkit_assets / unitable-tool assets 查看）。", None

    all_skills = discover_all_skills(
        workspace_root=workspace_root,
        data_dir=data_dir,
        custom_checklists=custom_checklists,
        home_dir=home_dir,
        include_home_roots=include_home_roots,
        disabled_skills=disabled_skills,
    )
    # 1. Exact ID or `name` match
    for sk in all_skills:
        if q in (str(sk.get("id") or "").lower(), str(sk.get("name") or "").lower(), str(sk.get("raw_name") or "").lower()):
            if not sk.get("enabled", True):
                return False, f"Skill「{sk['name']}」已在设置中停用。", None
            return True, render_loaded_skill_content(sk), sk

    # 2. Substring fallback on name/id/title
    for sk in all_skills:
        if (
            q in str(sk.get("name") or "").lower()
            or q in str(sk.get("id") or "").lower()
            or q in str(sk.get("title") or "").lower()
        ):
            if not sk.get("enabled", True):
                continue
            return True, render_loaded_skill_content(sk), sk

    return False, f"未找到名为「{query_id_or_name}」的 Skill，请先调用 assets 查看可用目录。", None


def write_custom_skill_bundle(data_dir: str | pathlib.Path, skill_item: dict[str, Any]) -> pathlib.Path:
    """Persist a user-created/edited Skill as `<data_dir>/skills/<kebab-name>/SKILL.md` for full `dsh` compatibility."""
    ddir = pathlib.Path(data_dir).expanduser().resolve()
    dsh_name = to_dsh_kebab_name(str(skill_item.get("name") or skill_item.get("slug") or skill_item.get("title") or skill_item.get("id") or "custom-skill"))
    bundle_dir = ddir / "skills" / dsh_name
    bundle_dir.mkdir(parents=True, exist_ok=True)
    skill_md_path = bundle_dir / "SKILL.md"
    content = render_dsh_skill_markdown({**skill_item, "name": dsh_name, "slug": dsh_name})
    skill_md_path.write_text(content, encoding="utf-8")
    _SCAN_CACHE.clear()
    return skill_md_path
