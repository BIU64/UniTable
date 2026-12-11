"""Model Evaluation Profiles, Per-Task User Preferences & Independent Adaptation Prompt Layer (`S15-v0.2`).

Provides:
- Canonical model ID normalization and family classification (`classify_model_family`);
- Built-in authoritative multi-dimensional capability baselines (6 capability dims + 3 engineering dims);
- Dedicated per-model / per-family Markdown prompt files with no artificial token ceiling,
  supporting export/download, external import (with optional 4-step safety cleaning),
  and workspace projection (`.unitable/model_profiles/<slug>.md`) for native CLI software loading;
- Dual delivery rendering: `file_reference` (downstream native software reads the projected `.md` file)
  vs `inline` (concise prompt or `api_only` pure-inference endpoints);
- Per-task subtle user preference aggregation across 6 everyday collaboration task categories.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .asset_registry import _PERSONA_FLUFF_PATTERNS, _PRIVATE_TOOL_REPLACEMENTS, _SECURITY_RISK_RULES
from .policy import classify_software_connection_kind

PROFILE_SCHEMA_VERSION = "s15-v0.2"
AUTO_FILE_MODE_WORD_THRESHOLD = 600

# ==============================================================================
# 1. Task Categories & Evaluation Dimensions
# ==============================================================================

MODEL_TASK_CATEGORIES: list[dict[str, str]] = [
    {"id": "coding", "label_zh": "代码实现与修改", "label_en": "Coding & Implementation"},
    {"id": "review", "label_zh": "代码审查与挑错", "label_en": "Code Review & Auditing"},
    {"id": "planning", "label_zh": "方案规划与复杂推理", "label_en": "Planning & Reasoning"},
    {"id": "writing", "label_zh": "调研分析与文档写作", "label_en": "Research & Writing"},
    {"id": "vision_ui", "label_zh": "界面交互与看图审校", "label_en": "UI/UX & Vision"},
    {"id": "orchestration", "label_zh": "组织协调（群主 / 管家）", "label_en": "Orchestration & Butler"},
]

VALID_TASK_CATEGORY_IDS = {c["id"] for c in MODEL_TASK_CATEGORIES}

EVAL_DIMENSIONS: list[dict[str, str]] = [
    {"id": "coding_exec", "label_zh": "代码与工程改动", "label_en": "Coding & Execution", "basis": "SWE-bench / Terminal-Bench / LiveCodeBench"},
    {"id": "reasoning_plan", "label_zh": "复杂推理与方案规划", "label_en": "Reasoning & Planning", "basis": "GPQA / HLE / LiveBench / Epoch ECI"},
    {"id": "long_context", "label_zh": "长文档理解与检索", "label_en": "Long-Context Retrieval", "basis": "RULER / MRCR + Context Window"},
    {"id": "instruction_stability", "label_zh": "指令遵守与多步稳定", "label_en": "Instruction & Stability", "basis": "IFBench / IFEval / tau-bench pass^k"},
    {"id": "writing_zh", "label_zh": "表达写作与审校", "label_en": "Writing & Editorial", "basis": "LMArena Style-Controlled Writing / Hard"},
    {"id": "vision_ui", "label_zh": "看图与界面理解", "label_en": "Vision & UI", "basis": "Vision Arena / WebDev / Multimodal"},
]

SUBTLE_SIGNAL_DEFAULTS: dict[str, tuple[int, float]] = {
    "accept": (1, 1.5),
    "thumbs_up": (1, 1.2),
    "first_pass": (1, 0.8),
    "compare_win": (1, 1.5),
    "keep_edit": (1, 0.6),
    "thumbs_down": (-1, 1.5),
    "interrupt_retry": (-1, 0.8),
    "rework": (-1, 1.2),
    "file_rollback": (-1, 1.6),
    "mid_switch_away": (-1, 1.4),
    "annotation_fix": (-1, 0.7),
}

_EFFORT_SUFFIX_RE = re.compile(r"-(off|low|medium|high|xhigh|max)$", re.IGNORECASE)
_VENDOR_PREFIX_RE = re.compile(r"^[a-z0-9._-]+/", re.IGNORECASE)
_SLUG_BAD_RE = re.compile(r"[^a-z0-9._-]+")
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


def _unpack_raw_model_id(model_id: Any) -> str:
    """Unpack JSON-array or tuple-encoded provider/model IDs like `["deepseek-account","deepseek-flash"]`."""
    if isinstance(model_id, (list, tuple)):
        items = [str(x or "").strip() for x in model_id if str(x or "").strip()]
    else:
        raw = str(model_id or "").strip()
        if not raw:
            return ""
        items = []
        if raw.startswith("[") and raw.endswith("]"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    items = [str(x or "").strip() for x in parsed if str(x or "").strip()]
            except Exception:
                # Fallback for single-quoted array strings like `['deepseek-account', 'deepseek-flash']`
                items = [m.strip() for m in re.findall(r"['\"]([^'\"]+)['\"]", raw) if m.strip()]
        if not items:
            return raw.strip("\"' ")
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    non_account = [
        x for x in items
        if not re.search(r"(?:^|[-_])(account|auth|profile|provider|default)$", x.lower())
    ]
    return (non_account[-1] if non_account else items[-1]).strip("\"' ")


def canonicalize_model_id(model_id: str) -> str:
    """Normalize JSON-array IDs, provider prefixes, and effort suffixes to a stable lowercase canonical ID."""
    raw = _unpack_raw_model_id(model_id)
    if not raw:
        return ""
    low = raw.lower()
    if "/" in low and not low.startswith(("http://", "https://")):
        low = _VENDOR_PREFIX_RE.sub("", low)
    low = _EFFORT_SUFFIX_RE.sub("", low)
    return low.strip()


_DISPLAY_BRAND_MAP = {
    "gpt": "GPT",
    "o1": "o1",
    "o3": "o3",
    "o4": "o4",
    "codex": "Codex",
    "claude": "Claude",
    "opus": "Opus",
    "sonnet": "Sonnet",
    "haiku": "Haiku",
    "gemini": "Gemini",
    "pro": "Pro",
    "flash": "Flash",
    "lite": "Lite",
    "deepseek": "DeepSeek",
    "reasoner": "Reasoner",
    "chat": "Chat",
    "coder": "Coder",
    "grok": "Grok",
    "qwen": "Qwen",
    "qwen3": "Qwen3",
    "kimi": "Kimi",
    "glm": "GLM",
    "llama": "Llama",
    "mistral": "Mistral",
    "phi": "Phi",
    "gemma": "Gemma",
    "doubao": "Doubao",
    "mini": "Mini",
    "nano": "Nano",
    "max": "Max",
    "preview": "Preview",
    "thinking": "Thinking",
}


def humanize_model_display_name(raw_or_canon: str) -> str:
    """Turn a cleaned model ID like `deepseek-flash` or `gpt-5.3-codex` into a neat display label."""
    canon = canonicalize_model_id(raw_or_canon)
    if not canon:
        return ""
    # Rejoin split version pairs like `4-6` or `5-5` into `4.6` / `5.5`
    pretty = re.sub(r"(?<=\b[0-9])-(?=[0-9]\b)", ".", canon)
    tokens = [t for t in re.split(r"[-_\s]+", pretty) if t]
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        low = tok.lower()
        if low == "gpt" and i + 1 < len(tokens) and re.match(r"^[0-9]+(\.[0-9]+)?$", tokens[i + 1]):
            out.append(f"GPT-{tokens[i + 1]}")
            i += 2
            continue
        if low in _DISPLAY_BRAND_MAP:
            out.append(_DISPLAY_BRAND_MAP[low])
        elif re.match(r"^[0-9]+(\.[0-9]+)?[a-z]?$", low):
            out.append(tok.upper() if low.endswith(("b", "k", "m")) else tok)
        elif re.match(r"^r[0-9]+$", low) or re.match(r"^v[0-9]+(\.[0-9]+)?$", low):
            out.append(tok.upper())
        else:
            out.append(tok.capitalize())
        i += 1
    return " ".join(out) or canon


def model_slug(profile_key: str) -> str:
    clean = (profile_key or "default").strip().lower()
    if clean.startswith("family:"):
        clean = "family-" + clean[7:]
    s = _SLUG_BAD_RE.sub("-", clean).strip("-")
    return s[:64] or "model-default"


def classify_model_family(model_id: str, sw_id: str = "") -> str:
    """Map any canonical or raw model ID into one of the built-in adaptation families."""
    m = canonicalize_model_id(model_id)
    sid = (sw_id or "").strip().lower()

    if any(k in m for k in ("claude", "sonnet", "opus", "haiku")):
        return "claude"
    if m.startswith(("gpt-5", "gpt-4", "o1", "o3", "o4", "codex")) or "codex" in m:
        return "openai_gpt_codex"
    if "gemini" in m:
        return "gemini"
    if "deepseek" in m:
        if any(k in m for k in ("r1", "reasoner", "think", "harness")):
            return "deepseek_reasoning"
        if any(k in m for k in ("chat", "flash", "v3", "coder")):
            return "deepseek_chat"
        return "deepseek_reasoning"
    if "grok" in m:
        return "grok"
    if any(k in m for k in ("qwen", "kimi", "moonshot", "glm", "doubao", "hunyuan", "seed")):
        if any(sz in m for sz in (":7b", ":8b", ":9b", ":14b", "-7b", "-8b", "-14b")):
            return "local_compact"
        return "qwen_kimi_glm"
    if any(k in m for k in ("llama", "mistral", "phi", "gemma", "gpt-oss", ":7b", ":8b", ":14b", ":32b")):
        return "local_compact"

    # Fallback by software ID when model ID is generic
    if sid == "claude-code":
        return "claude"
    if sid == "codex":
        return "openai_gpt_codex"
    if sid in ("gemini-cli", "antigravity"):
        return "gemini"
    if sid == "deepseek":
        return "deepseek_reasoning"
    if sid == "grok":
        return "grok"
    if sid in ("ollama", "lmstudio"):
        return "local_compact"
    return "openai_gpt_codex"


def infer_task_category(role_kind: str = "", role_title: str = "", text: str = "") -> str:
    """Infer one of the 6 standard task categories from member role and turn text."""
    rk = (role_kind or "").strip().lower()
    if rk in ("owner", "pm", "butler"):
        return "orchestration"
    blob = f"{role_title or ''} {text or ''}".lower()
    if any(k in blob for k in ("看图", "截图", "视觉", "界面", "ui", "ux", "布局", "样式", "前端", "css", "design", "screenshot")):
        return "vision_ui"
    if any(k in blob for k in ("审查", "挑错", "核对", "验收", "反例", "审计", "review", "audit", "verify", "check")):
        return "review"
    if any(k in blob for k in ("规划", "架构", "方案", "设计", "对比", "推演", "plan", "architect", "design", "trade-off")):
        return "planning"
    if any(k in blob for k in ("调研", "文档", "报告", "写作", "文案", "总结", "翻译", "research", "doc", "write", "report")):
        return "writing"
    if any(k in blob for k in ("代码", "开发", "实现", "修复", "重构", "测试", "bug", "code", "fix", "test", "implement", "refactor")):
        return "coding"
    return "coding"


def estimate_tokens(text: str) -> int:
    """Fast heuristic token estimator for mixed Chinese/English text."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk * 1.45 + other / 3.8))


def count_words(text: str) -> int:
    if not text:
        return 0
    ascii_words = len(re.findall(r"[A-Za-z0-9_./-]+", text))
    cjk_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return ascii_words + int(cjk_chars / 2)


# ==============================================================================
# 2. Built-in Model Family Baselines (`R14-v0.1` + `S15-v0.2`)
# ==============================================================================

BUILTIN_MODEL_FAMILIES: dict[str, dict[str, Any]] = {
    "claude": {
        "family_id": "claude",
        "name_zh": "Claude 系列",
        "name_en": "Claude Family",
        "vendor": "Anthropic",
        "strengths_zh": [
            "多文件代码改动稳健，长指令跟随与结构化分段理解准确",
            "长对话中能保持较强上下文连贯度，前缀缓存友好",
            "审校挑错与写作条理清晰，适合复杂改造主笔或严谨核对",
        ],
        "strengths_en": [
            "Reliable multi-file code edits with strong long-instruction adherence and XML structure tracking",
            "Low instruction drift across long sessions; native prompt-caching friendly",
            "Clear synthesis and careful auditing for complex refactors or reviews",
        ],
        "weaknesses_zh": [
            "改小问题时容易顺手抽象工具类或顺带重构无关代码（过度设计倾向）",
            "对生硬禁令或全大写警告词容易过度字面执行，反而引发多余保守停顿",
            "新版本自带内部核查，过多“反复检查”提示只会拖慢响应速度",
        ],
        "weaknesses_en": [
            "Prone to over-engineering small fixes by adding unrequested abstractions or touching nearby code",
            "Hyper-literal response to aggressive negative rules or ALL-CAPS shouting",
            "Redundant 'double-check everything' reminders slow turns without adding accuracy",
        ],
        "effort_guidance_zh": "日常文档与常规改动用中档（medium）响应快；跨模块架构改造或严谨核对开高档（high / xhigh）。",
        "effort_guidance_en": "Use medium effort for routine edits and writing; step up to high/xhigh for cross-module refactors or audits.",
        "harness_vs_api_note_zh": "在 Claude Code / Antigravity 中已有官方工具提示词，仅追加行为纠偏；纯推理接口下额外补充无本地工具边界说明。",
        "harness_vs_api_note_en": "Native apps (Claude Code / Antigravity) already bundle tool prompts—only behavioral calibration is added; API-only adds explicit local-tool boundary rules.",
        "default_scores": {
            "coding_exec": 5,
            "reasoning_plan": 5,
            "long_context": 4,
            "instruction_stability": 5,
            "writing_zh": 5,
            "vision_ui": 4,
        },
        "engineering": {
            "hallucination_zh": "低编造风险（较愿意如实说明缺失信息）",
            "hallucination_en": "Low hallucination risk (calibrates uncertainty well)",
            "speed_cost_zh": "中等速度 · 中高成本（中档性价比均衡）",
            "speed_cost_en": "Medium speed · Medium-high cost",
            "context_window": "200K–1M",
            "multimodal": True,
        },
        "prompt_sections": [
            {
                "id": "claude-minimal-diff",
                "title_zh": "控改动范围，防止过度设计与顺手重构",
                "title_en": "Minimal Necessary Change (Anti-Overengineering)",
                "target_weakness_zh": "改小问题时容易顺手抽象多余封装或改乱相邻代码",
                "target_weakness_en": "Over-engineering abstractions or refactoring unrelated code",
                "why_zh": "用正向说明加简短理由替代情绪化禁令，Claude 更容易把握分寸。",
                "why_en": "Positive framing with brief justification steers Claude more cleanly than shouting rules.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Keep changes strictly proportional to the request: modify only the target logic and avoid introducing speculative helpers, extra abstraction layers, or unrelated reformatting so diffs stay easy to review and low-risk.",
            },
            {
                "id": "claude-calibrated-agency",
                "title_zh": "把握自主分寸，避免过度字面解读或冗余自我复述",
                "title_en": "Calibrated Agency & Concise Verification",
                "target_weakness_zh": "对边界条件过度保守追问，或重复复查拖慢节奏",
                "target_weakness_en": "Over-literal pauses on trivial details or redundant self-checks",
                "why_zh": "明确可逆小决定直接推进、不可逆风险才停下询问，减少卡顿。",
                "why_en": "Separates reversible details from genuine blocking decisions.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Interpret constraints pragmatically in light of the user's goal: proceed directly on low-risk reversible details with a brief note, pause only for genuine breaking trade-offs or missing requirements, and report verified facts directly without repeating boilerplate checks.",
            },
            {
                "id": "claude-api-boundary",
                "title_zh": "纯接口无本地工具边界说明",
                "title_en": "Inference-Only Boundary (No Local Tools)",
                "target_weakness_zh": "纯接口模式下误假设自己能直接读盘或运行测试",
                "target_weakness_en": "Assuming file/shell access when running via pure inference API",
                "why_zh": "仅在纯推理接口模式生效，防止输出伪造的本地执行结果。",
                "why_en": "Active only for api_only endpoints without local tools.",
                "scope": "api_only",
                "efforts": "all",
                "prompt_en": "You are running through a text-only inference API with no local filesystem or shell tools. Reason strictly over the excerpts provided in context, never claim to have edited files or run commands, and explicitly flag any missing file context you need.",
            },
        ],
    },
    "openai_gpt_codex": {
        "family_id": "openai_gpt_codex",
        "name_zh": "GPT / Codex 系列",
        "name_en": "GPT / Codex Family",
        "vendor": "OpenAI",
        "strengths_zh": [
            "工程改代码、跑测试、修 Bug 执行精准，工具调用规范稳定",
            "推理档位（low / medium / high / xhigh）梯度清晰，按难度控成本顺手",
            "多步自主排查能力强，适合代码实现与复杂排障",
        ],
        "strengths_en": [
            "High precision on repository code edits, test execution, and structured tool calling",
            "Well-calibrated reasoning effort tiers for balancing speed, cost, and depth",
            "Strong multi-step debugging and autonomous verification loops",
        ],
        "weaknesses_zh": [
            "对提示词里的轻微矛盾非常敏感，规则打架时容易陷入反复总结却不动手",
            "自主边界没写清时容易偏两极：要么问太多迟迟不开干，要么步子迈太大",
            "高推理档下写死思考步骤会与原生推理链冲突并拉长耗时",
        ],
        "weaknesses_en": [
            "Highly sensitive to subtle instruction conflicts, which can cause planning/summary loops without edits",
            "Agency can skew either overly hesitant or overly eager unless boundaries are explicit",
            "Prescribing rigid chain-of-thought templates conflicts with native reasoning effort",
        ],
        "effort_guidance_zh": "日常修改与跟进用 low / medium 响应快；疑难排障、并发与安全挑错切到 high / xhigh。",
        "effort_guidance_en": "Use low/medium for routine edits; switch to high/xhigh for deep debugging, concurrency, or risk audits.",
        "harness_vs_api_note_zh": "Codex App-Server 内置完整代码编辑与终端外壳，适配层只给行为边界与防空转规则；纯接口下补充文本边界。",
        "harness_vs_api_note_en": "Codex App-Server provides native edit/shell scaffolding; adaptation layer focuses on decisive action and anti-looping.",
        "default_scores": {
            "coding_exec": 5,
            "reasoning_plan": 5,
            "long_context": 4,
            "instruction_stability": 5,
            "writing_zh": 4,
            "vision_ui": 4,
        },
        "engineering": {
            "hallucination_zh": "中低编造风险（配合真实测试输出表现最稳）",
            "hallucination_en": "Low-medium hallucination risk (strongest when grounded in test runs)",
            "speed_cost_zh": "中快速度 · 档位跨度大（低档省且快，超高档耗时较长）",
            "speed_cost_en": "Fast at low/medium; slower and pricier at high/xhigh",
            "context_window": "256K–400K",
            "multimodal": True,
        },
        "prompt_sections": [
            {
                "id": "gpt-decisive-action",
                "title_zh": "防反复总结空转，先查实再果断推进",
                "title_en": "Avoid Summary Paralysis & Act Decisively",
                "target_weakness_zh": "遇到轻微不确定就反复规划总结、迟迟不动手执行",
                "target_weakness_en": "Endless meta-commentary or hesitation loops instead of concrete execution",
                "why_zh": "给出清晰的“何时直接做、何时停下问”边界，消除规则冲突导致的犹豫。",
                "why_en": "Clarifies action thresholds so reasoning models execute cleanly without looping.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Avoid looping on plans or restating intent: once target files are inspected and scope is clear, execute the required edits or checks directly, then report concise observed results. Pause to ask only when requirements conflict or actions cross explicit boundaries.",
            },
            {
                "id": "gpt-test-grounded",
                "title_zh": "改动必附真实运行验证，不凭推断报完成",
                "title_en": "Ground Completion in Observed Checks",
                "target_weakness_zh": "高自主模式下偶尔跳过最后一次回归核验直接报通过",
                "target_weakness_en": "Reporting completion before running targeted verification",
                "why_zh": "借力 Codex 擅长跑命令的优势，用真实退出码和 diff 封口。",
                "why_en": "Leverages Codex's CLI strength to verify every edit empirically.",
                "scope": "native_app",
                "efforts": "all",
                "prompt_en": "After code changes, run the narrowest relevant test or syntax check allowed by your permission level and cite concrete command outcomes or diffs in your report.",
            },
            {
                "id": "gpt-high-effort-trim",
                "title_zh": "高推理档不铺陈冗余过渡废话",
                "title_en": "Concise Output at High Reasoning Effort",
                "target_weakness_zh": "高推理档输出过长背景铺垫、淹没核心结论",
                "target_weakness_en": "Overly long preambles when reasoning effort is high or xhigh",
                "why_zh": "仅在 high / xhigh 档生效，让最终回复直奔结论与证据。",
                "why_en": "Applies at high/xhigh effort to keep final answers crisp.",
                "scope": "all",
                "efforts": ["high", "xhigh", "max"],
                "prompt_en": "Keep your final answer tightly structured—lead with the concrete verdict, trade-offs, or verified diff summary rather than narrating every intermediate thought.",
            },
            {
                "id": "gpt-api-boundary",
                "title_zh": "纯接口无本地工具边界说明",
                "title_en": "Inference-Only Boundary (No Local Tools)",
                "target_weakness_zh": "纯接口模式下假设具备终端或写盘能力",
                "target_weakness_en": "Assuming shell/file tools in pure API mode",
                "why_zh": "仅在纯推理接口模式下生效。",
                "why_en": "Active only for api_only endpoints.",
                "scope": "api_only",
                "efforts": "all",
                "prompt_en": "You are invoked via a text-only inference API with no local file or shell access. Analyze only the provided text, never claim executed commands, and state exact files needed if context is incomplete.",
            },
        ],
    },
    "gemini": {
        "family_id": "gemini",
        "name_zh": "Gemini 系列",
        "name_en": "Gemini Family",
        "vendor": "Google",
        "strengths_zh": [
            "超长上下文窗口与跨大文档检索优势明显，吞吐速度快",
            "原生多模态看图、理解前端截图与界面布局表现突出",
            "Flash / 均衡档响应极快，适合做全局管家、群主协调与快速整理",
        ],
        "strengths_en": [
            "Large native context window with fast retrieval across big documents and codebases",
            "Strong native multimodal vision for UI screenshots and interactive layout review",
            "Low latency on Flash/balanced tiers—well suited for Butler/Owner coordination",
        ],
        "weaknesses_zh": [
            "超长上下文中埋在开头的细碎约束多轮后容易衰减，需要直白锚定",
            "调用工具或输出卡片时偶发在正文里把相同说明重复写一遍",
            "面对长回复或模糊前提时偶发顺从附和或把猜测写成既定事实",
        ],
        "weaknesses_en": [
            "Subtle constraints buried early in long contexts can decay over multi-turn loops",
            "Occasional duplication of tool-call or card content in surrounding prose",
            "Tendency toward agreeable phrasing or stating unverified assumptions too confidently",
        ],
        "effort_guidance_zh": "群主协调、快速问答与常规检索用 Flash 或 medium；复杂界面交互改造、长文档深度核对切到 Pro / Neon 的 high 或 xhigh。",
        "effort_guidance_en": "Use Flash or medium for coordination and lookups; use Pro/Neon at high or xhigh for deep design or UI refactors.",
        "harness_vs_api_note_zh": "Antigravity / Gemini CLI 自带本地工具；纯接口模式补充无本地工具说明并强调长材料后置锚定。",
        "harness_vs_api_note_en": "Antigravity and Gemini CLI supply local tools; API-only enforces text-only grounding.",
        "default_scores": {
            "coding_exec": 4,
            "reasoning_plan": 5,
            "long_context": 5,
            "instruction_stability": 4,
            "writing_zh": 4,
            "vision_ui": 5,
        },
        "engineering": {
            "hallucination_zh": "中等编造风险（须要求严格核对读取到的原文行号）",
            "hallucination_en": "Medium hallucination risk (ground claims explicitly in read files)",
            "speed_cost_zh": "速度快 · 性价比高（Flash 档成本低）",
            "speed_cost_en": "Fast throughput · Cost-effective (especially Flash tiers)",
            "context_window": "1M–2M",
            "multimodal": True,
        },
        "prompt_sections": [
            {
                "id": "gemini-direct-grounding",
                "title_zh": "严守原文事实核查，不顺从附和、不猜路径",
                "title_en": "Strict Grounding & Independent Judgment",
                "target_weakness_zh": "偶发顺从附和或把未核查的文件路径/行为说成已确认事实",
                "target_weakness_en": "Agreeable drift or stating unverified file paths/facts confidently",
                "why_zh": "Gemini 对直白简洁的事实核查约束响应最好。",
                "why_en": "Direct, plain grounding constraints sharply reduce confident guessing on Gemini.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Ground every claim about files, APIs, or UI behavior in text or images you actually inspected this session. Separate verified facts from assumptions explicitly, and push back directly when an earlier proposal has a concrete flaw instead of agreeing politely.",
            },
            {
                "id": "gemini-no-tool-duplication",
                "title_zh": "工具与卡片载荷不与正文重复复述",
                "title_en": "No Tool/Card Prose Duplication",
                "target_weakness_zh": "输出工具调用或交互卡片时在正文外重复铺陈同一段说明",
                "target_weakness_en": "Duplicating structured card or tool payload prose outside the call",
                "why_zh": "直接沿用开源代理对 Gemini 系列的成熟避坑规则。",
                "why_en": "Addresses a documented Gemini multi-turn agent quirk (cf. Cline gemini-3 variant).",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "When emitting a structured card or tool call, keep the detailed payload inside the structured block instead of repeating the same text verbatim in surrounding prose.",
            },
            {
                "id": "gemini-api-boundary",
                "title_zh": "纯接口无本地工具边界说明",
                "title_en": "Inference-Only Boundary (No Local Tools)",
                "target_weakness_zh": "纯接口模式下误假设可自行检索目录",
                "target_weakness_en": "Assuming directory/shell access via pure API",
                "why_zh": "仅在纯推理接口模式下生效。",
                "why_en": "Active only for api_only endpoints.",
                "scope": "api_only",
                "efforts": "all",
                "prompt_en": "You are running via a text/vision inference API without local disk or terminal tools. Base conclusions strictly on attached text or images and list any missing source files you cannot see.",
            },
        ],
    },
    "deepseek_reasoning": {
        "family_id": "deepseek_reasoning",
        "name_zh": "DeepSeek 推理系列",
        "name_en": "DeepSeek Reasoning Family",
        "vendor": "DeepSeek",
        "strengths_zh": [
            "复杂逻辑推演、方案对比挑错与严谨中文论述能力突出",
            "性价比高，非常适合担任多方独立对比与换人只读核对成员",
            "DeepSeek Harness 配合UniTable只读锁与动态代批，权限边界清晰",
        ],
        "strengths_en": [
            "Strong deep logical reasoning, design trade-off auditing, and crisp Chinese prose",
            "High cost-efficiency; ideal for independent read-only verification and blind comparisons",
            "Clean permission mediation under DeepSeek Harness read-only launch",
        ],
        "weaknesses_zh": [
            "过多参考示例（Few-shot）或写死思考步骤会干扰原生推理链，导致质量下降",
            "部分版本在多步工具调用时会在回合末尾集中输出正文，中间等待感略强",
            "脱离真实文件读取时偶发依据常规经验外推细节，需盯紧行号依据",
        ],
        "weaknesses_en": [
            "Excessive few-shot examples or rigid step-by-step CoT prescriptions degrade native reasoning",
            "Multi-step tool use often flushes final prose at turn end",
            "Can extrapolate plausible details unless anchored to exact inspected paths/lines",
        ],
        "effort_guidance_zh": "方案对比、挑错审计开 high；极复杂数学/架构推演开 max；简单摘要与格式整理切 off / low 或用 Chat 版本。",
        "effort_guidance_en": "Use high for audits/comparisons, max for hard architecture logic, and low/off for simple summaries.",
        "harness_vs_api_note_zh": "DeepSeek Harness 支持完整文件检索与权限代批；纯推理接口注意保持零样本直白目标并只回传干净对话正文。",
        "harness_vs_api_note_en": "DeepSeek Harness provides local workspace tools; pure API should stay zero-shot without feeding raw reasoning traces back.",
        "default_scores": {
            "coding_exec": 4,
            "reasoning_plan": 5,
            "long_context": 4,
            "instruction_stability": 4,
            "writing_zh": 5,
            "vision_ui": 2,
        },
        "engineering": {
            "hallucination_zh": "中低编造风险（逻辑严谨，但需强调只引用已读原文）",
            "hallucination_en": "Low-medium hallucination risk (anchor strictly to read sources)",
            "speed_cost_zh": "极高性价比 · 高推理档思考耗时偏长",
            "speed_cost_en": "Very cost-effective · Longer thinking time at high/max",
            "context_window": "128K",
            "multimodal": False,
        },
        "prompt_sections": [
            {
                "id": "ds-zero-shot-clean",
                "title_zh": "尊重原生思考链，只盯最终交付结构与依据",
                "title_en": "Respect Native Reasoning & Enforce Output Structure",
                "target_weakness_zh": "被过多外部思考模板束缚，或思考过长但最终输出结构松散",
                "target_weakness_en": "Over-constrained CoT or loosely structured final deliverables",
                "why_zh": "遵循 DeepSeek 官方使用建议：把约束放在最终交付结构与核查证据上，不干涉内部思考过程。",
                "why_en": "Follows DeepSeek official guidance: specify crisp final output criteria rather than internal reasoning steps.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Focus your final deliverable on clear conclusions, concrete trade-offs, and exact `path:line` or `#msgNo` evidence. Do not extrapolate unseen files or APIs—explicitly mark anything not directly verified.",
            },
            {
                "id": "ds-api-boundary",
                "title_zh": "纯接口无本地工具边界说明",
                "title_en": "Inference-Only Boundary (No Local Tools)",
                "target_weakness_zh": "纯接口模式下无法直接查项目文件",
                "target_weakness_en": "No local file/shell access in API-only mode",
                "why_zh": "仅在纯推理接口模式下生效。",
                "why_en": "Active only for api_only endpoints.",
                "scope": "api_only",
                "efforts": "all",
                "prompt_en": "You are running via an inference-only API with no local file or shell access. Reason strictly from the provided excerpts and list any missing files needed for full verification.",
            },
        ],
    },
    "deepseek_chat": {
        "family_id": "deepseek_chat",
        "name_zh": "DeepSeek 对话系列",
        "name_en": "DeepSeek Chat Family",
        "vendor": "DeepSeek",
        "strengths_zh": ["响应快、成本低，中文润色与常规结构化整理顺手"],
        "strengths_en": ["Fast and economical; strong Chinese writing and structured synthesis"],
        "weaknesses_zh": ["面对高难度多步逻辑或跨文件隐蔽 Bug 时深度不如推理版"],
        "weaknesses_en": ["Less depth than reasoning variants on subtle multi-file bugs or hard logic"],
        "effort_guidance_zh": "固定直出档，适合快问答、文档润色与轻量汇总；复杂挑错请切推理版。",
        "effort_guidance_en": "Fixed non-reasoning tier; best for fast summaries and editing.",
        "harness_vs_api_note_zh": "适合作为低成本整理员或辅助角色，高风险核对建议搭配推理模型。",
        "harness_vs_api_note_en": "Best for economical synthesis; pair with a reasoning model for high-risk audits.",
        "default_scores": {
            "coding_exec": 4,
            "reasoning_plan": 3,
            "long_context": 4,
            "instruction_stability": 4,
            "writing_zh": 5,
            "vision_ui": 2,
        },
        "engineering": {
            "hallucination_zh": "中等编造风险（不确定的技术细节须要求明确标注）",
            "hallucination_en": "Medium hallucination risk",
            "speed_cost_zh": "快 · 极低成本",
            "speed_cost_en": "Fast · Very low cost",
            "context_window": "128K",
            "multimodal": False,
        },
        "prompt_sections": [
            {
                "id": "dschat-concise-verify",
                "title_zh": "先核对再结论，不凭常规经验补全未知细节",
                "title_en": "Explicit Uncertainty & Concise Structure",
                "target_weakness_zh": "快节奏直出时容易顺滑补全未验证的技术细节",
                "target_weakness_en": "Smoothing over missing technical details when answering quickly",
                "why_zh": "提醒直出型模型在不确定时直接标明，避免看似通顺却有隐错。",
                "why_en": "Prevents fluent guesswork on unverified facts.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Prefer direct, structured answers grounded strictly in provided materials. If a key detail or edge case is absent from the input, flag it explicitly rather than guessing.",
            },
        ],
    },
    "grok": {
        "family_id": "grok",
        "name_zh": "Grok 系列",
        "name_en": "Grok Family",
        "vendor": "xAI",
        "strengths_zh": [
            "反应直接、归纳快，开放式脑暴与第二视角挑战既有假设很锐利",
            "支持推理档位切换，技术问答与资料综合敏捷",
        ],
        "strengths_en": [
            "Direct, fast synthesis; effective second-opinion challenger against groupthink",
            "Configurable reasoning depth for technical Q&A and open research",
        ],
        "weaknesses_zh": [
            "严谨工程交付中偶发语气随意、跳过边界校验或结论偏笼统",
            "多约束格式要求下偶尔忽略后置细项",
        ],
        "weaknesses_en": [
            "Can sound overly casual or gloss over edge-case checks in formal engineering specs",
            "Occasional drift on strict multi-constraint formatting rules",
        ],
        "effort_guidance_zh": "资料归纳与快速讨论用 low / medium；严谨架构对比或排错开 high。",
        "effort_guidance_en": "Use low/medium for fast exploration; high for structured technical critiques.",
        "harness_vs_api_note_zh": "Grok Build 支持本机命令行；通过 xAI API 接入时仅限纯文本分析。",
        "harness_vs_api_note_en": "Grok Build offers local CLI tools; xAI API runs in text-only mode.",
        "default_scores": {
            "coding_exec": 4,
            "reasoning_plan": 4,
            "long_context": 4,
            "instruction_stability": 4,
            "writing_zh": 4,
            "vision_ui": 4,
        },
        "engineering": {
            "hallucination_zh": "中等编造风险（要求严格区分已核实事实与推测）",
            "hallucination_en": "Medium hallucination risk",
            "speed_cost_zh": "快 · 中等成本",
            "speed_cost_en": "Fast · Medium cost",
            "context_window": "256K",
            "multimodal": True,
        },
        "prompt_sections": [
            {
                "id": "grok-evidence-discipline",
                "title_zh": "结论分清事实与推测，补全边界核查",
                "title_en": "Separate Verified Facts from Hypotheses",
                "target_weakness_zh": "回答直爽但偶发跳步下结论或省略边界校验",
                "target_weakness_en": "Skipping boundary checks or giving overly broad conclusions",
                "why_zh": "保留 Grok 直白锐利的优点，同时收紧工程证据纪律。",
                "why_en": "Preserves directness while enforcing engineering rigor.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Keep responses direct and plain, but separate directly verified facts (with file paths, line numbers, or message IDs) from unverified hypotheses, and explicitly check edge cases before recommending an action.",
            },
            {
                "id": "grok-api-boundary",
                "title_zh": "纯接口无本地工具边界说明",
                "title_en": "Inference-Only Boundary",
                "target_weakness_zh": "纯接口模式下无本地文件与命令权限",
                "target_weakness_en": "No local tools in API-only mode",
                "why_zh": "仅纯推理接口模式生效。",
                "why_en": "Active only in api_only mode.",
                "scope": "api_only",
                "efforts": "all",
                "prompt_en": "You are running via a text-only API without local disk or terminal tools. Reason strictly over the supplied text and never claim to have modified local files or executed commands.",
            },
        ],
    },
    "qwen_kimi_glm": {
        "family_id": "qwen_kimi_glm",
        "name_zh": "Qwen / Kimi / GLM / 豆包 / 混元系列",
        "name_en": "Qwen / Kimi / GLM / Chinese Frontier Family",
        "vendor": "Multi-Vendor",
        "strengths_zh": [
            "中文语境理解自然，本土业务文档、规范整理与长文归纳表现好",
            "新一代代码专线（如 Qwen Coder、Kimi）性价比高，支持长上下文",
        ],
        "strengths_en": [
            "Natural Chinese comprehension for business docs, policies, and long-text synthesis",
            "Cost-effective coding and long-context variants (e.g. Qwen Coder, Kimi)",
        ],
        "weaknesses_zh": [
            "部分版本在复杂嵌套 JSON 工具协议或严格英文结构约束下偶尔出现格式残缺",
            "长文档写作时容易带入模板化过渡语或偏宣传口吻，需强调平实表达",
        ],
        "weaknesses_en": [
            "Some variants occasionally emit malformed nested JSON under complex schemas",
            "Chinese drafting can drift toward formal boilerplate unless anchored to plain style",
        ],
        "effort_guidance_zh": "文档整理与常规代码用默认档即可；复杂架构核对建议配合独立只读互查。",
        "effort_guidance_en": "Default tier works well for docs and standard coding; pair with independent verification for critical edits.",
        "harness_vs_api_note_zh": "Qwen Code / Kimi CLI 具备本机工具；火山方舟、腾讯混元、OpenRouter 等兼容接口走纯推理模式。",
        "harness_vs_api_note_en": "Qwen Code / Kimi CLI provide local tools; compatible API presets run in text-only mode.",
        "default_scores": {
            "coding_exec": 4,
            "reasoning_plan": 4,
            "long_context": 4,
            "instruction_stability": 4,
            "writing_zh": 5,
            "vision_ui": 3,
        },
        "engineering": {
            "hallucination_zh": "中等编造风险（需强调原文依据与严禁编造路径）",
            "hallucination_en": "Medium hallucination risk",
            "speed_cost_zh": "快 · 低至中等成本",
            "speed_cost_en": "Fast · Low-to-medium cost",
            "context_window": "128K–256K",
            "multimodal": False,
        },
        "prompt_sections": [
            {
                "id": "cn-plain-strict-format",
                "title_zh": "保持平实无套话，严格核对结构化输出",
                "title_en": "Plain Style & Strict Output Schema",
                "target_weakness_zh": "中文文稿偶发模板套话，或复杂结构化块漏括号/字段名偏差",
                "target_weakness_en": "Formal boilerplate in Chinese prose or occasional schema drift",
                "why_zh": "确保输出贴合平实中文习惯，同时稳住结构化卡片/动作格式。",
                "why_en": "Keeps prose natural and ensures clean structured action payloads.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Use plain, concrete daily Chinese free of promotional slogans or empty transitions. When emitting JSON or structured action blocks, validate exact key names and closing delimiters carefully, and cite exact read files for technical claims.",
            },
            {
                "id": "cn-api-boundary",
                "title_zh": "纯接口无本地工具边界说明",
                "title_en": "Inference-Only Boundary",
                "target_weakness_zh": "兼容接口模式下不具备读写本机磁盘权限",
                "target_weakness_en": "No local disk/shell access in API-only mode",
                "why_zh": "仅纯推理接口模式生效。",
                "why_en": "Active only for api_only endpoints.",
                "scope": "api_only",
                "efforts": "all",
                "prompt_en": "You are running through a text-only API with no local filesystem or terminal tools. Work strictly from the text provided and state clearly if additional file excerpts are required.",
            },
        ],
    },
    "local_compact": {
        "family_id": "local_compact",
        "name_zh": "本地离线 / 小参数紧凑模型",
        "name_en": "Local / Compact Models",
        "vendor": "Local (Ollama / LM Studio)",
        "strengths_zh": [
            "完全本地运行、数据不出本机，零接口费用，适合私密草稿与离线任务",
            "短上下文单点任务响应直接，适合简单摘要、格式转换与轻量问答",
        ],
        "strengths_en": [
            "Fully local privacy with zero API fees; suited for sensitive drafts and offline work",
            "Direct, fast turnaround on short, well-scoped single-step tasks",
        ],
        "weaknesses_zh": [
            "上下文一长容易忽略中后段约束，多条复杂规则同时下发易漏项",
            "复杂多文件改造和严格嵌套工具协议的稳定度显著弱于云端旗舰模型",
        ],
        "weaknesses_en": [
            "Instruction adherence drops sharply when prompts are long or multi-layered",
            "Complex multi-file refactors and nested JSON schemas are brittle compared to frontier models",
        ],
        "effort_guidance_zh": "建议只交给目标单一、输入精简的子任务，不做大型多文件改造或群主总控。",
        "effort_guidance_en": "Best scoped to short, single-objective subtasks rather than multi-file refactors or group coordination.",
        "harness_vs_api_note_zh": "本地 Ollama / LM Studio 默认按纯推理紧凑模式运行，自动保持提示词极简短句。",
        "harness_vs_api_note_en": "Ollama / LM Studio run in compact API-only mode with short, top-anchored rules.",
        "default_scores": {
            "coding_exec": 3,
            "reasoning_plan": 3,
            "long_context": 2,
            "instruction_stability": 3,
            "writing_zh": 3,
            "vision_ui": 2,
        },
        "engineering": {
            "hallucination_zh": "中高编造风险（务必只基于当前提供的短文本作答）",
            "hallucination_en": "Medium-high hallucination risk",
            "speed_cost_zh": "取决于本机显卡/内存 · 零 API 费用",
            "speed_cost_en": "Depends on local hardware · Zero API cost",
            "context_window": "8K–64K",
            "multimodal": False,
        },
        "prompt_sections": [
            {
                "id": "compact-short-rules",
                "title_zh": "极简核心约束（防小模型丢指令）",
                "title_en": "Ultra-Compact Core Rules (Anti-Drift)",
                "target_weakness_zh": "长提示词下小模型容易漏掉关键约束或编造未见细节",
                "target_weakness_en": "Long-prompt drift and guessing unseen details on compact models",
                "why_zh": "借鉴 Cline xs 紧凑变体经验：不超过 60 词，只给最硬的 3 条底线。",
                "why_en": "Follows Cline xs compact variant principles: 3 short, direct rules.",
                "scope": "all",
                "efforts": "all",
                "prompt_en": "Keep replies brief, direct, and grounded only in the given text. Follow the requested output format strictly. If information is missing, say 'unknown' instead of guessing.",
            },
        ],
    },
}


# ==============================================================================
# 3. Built-in Specific Model Profiles (Public Baseline)
# ==============================================================================

BUILTIN_MODEL_PROFILES: dict[str, dict[str, Any]] = {
    "claude-opus-4-6": {
        "display_name": "Claude Opus 4.6",
        "family_id": "claude",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["Anthropic Official Guide", "SWE-bench Verified", "Terminal-Bench", "LiveBench"],
        "scores": {"coding_exec": 5, "reasoning_plan": 5, "long_context": 5, "instruction_stability": 5, "writing_zh": 5, "vision_ui": 5},
        "engineering": {
            "hallucination_zh": "低编造风险（前沿诚实度表现稳健）",
            "hallucination_en": "Low hallucination risk",
            "speed_cost_zh": "中偏慢 · 旗舰高成本（适合关键改造与终审）",
            "speed_cost_en": "Moderate speed · Flagship cost",
            "context_window": "200K–1M",
            "multimodal": True,
        },
        "strengths_zh": [
            "跨文件复杂架构重构、疑难排障与深度文档审校综合能力处于第一梯队",
            "中文长文逻辑严密且表达自然，适合做高风险交付的独立核对或主笔",
        ],
        "strengths_en": [
            "Top-tier multi-file architecture refactors, hard debugging, and deep editorial review",
            "Coherent, natural Chinese prose suited for critical deliverables and verification",
        ],
        "weaknesses_zh": [
            "单轮成本较高，用于简单格式化或日常小问答性价比不划算",
            "主动性强，改小问题时仍需提醒保持最小改动范围",
        ],
        "weaknesses_en": [
            "High per-turn cost; overkill for simple formatting or trivial lookups",
            "High agency—remind it to keep diffs strictly scoped on localized fixes",
        ],
    },
    "claude-sonnet-4-6": {
        "display_name": "Claude Sonnet 4.6",
        "family_id": "claude",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["Anthropic Official Guide", "SWE-bench Verified", "LiveBench", "LMArena Style-Controlled"],
        "scores": {"coding_exec": 5, "reasoning_plan": 5, "long_context": 5, "instruction_stability": 5, "writing_zh": 5, "vision_ui": 4},
        "engineering": {
            "hallucination_zh": "低编造风险",
            "hallucination_en": "Low hallucination risk",
            "speed_cost_zh": "中快 · 主力均衡成本（日常工程性价比高）",
            "speed_cost_en": "Fast-medium · Balanced daily driver cost",
            "context_window": "200K–1M",
            "multimodal": True,
        },
        "strengths_zh": [
            "日常代码实现、前后端联调、单测编写与中文文档的均衡主力",
            "指令遵循稳、响应比 Opus 更快，兼顾速度与准确率",
        ],
        "strengths_en": [
            "Balanced daily driver for coding, full-stack changes, tests, and Chinese writing",
            "High instruction adherence with faster turnaround than Opus",
        ],
        "weaknesses_zh": [
            "极度抽象或超长依赖链的根因推断略逊于 Opus / 超高推理档",
            "小改动时偶发顺手清理周边无关代码风格",
        ],
        "weaknesses_en": [
            "Slightly behind Opus/xhigh reasoning on ultra-deep root-cause chains",
            "May occasionally tidy unrelated nearby formatting unless reminded",
        ],
    },
    "claude-opus-4-1": {
        "display_name": "Claude Opus 4.1",
        "family_id": "claude",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["Anthropic Official Guide", "SWE-bench Verified", "LiveBench"],
        "scores": {"coding_exec": 5, "reasoning_plan": 5, "long_context": 4, "instruction_stability": 5, "writing_zh": 5, "vision_ui": 4},
        "engineering": {
            "hallucination_zh": "低编造风险",
            "hallucination_en": "Low hallucination risk",
            "speed_cost_zh": "中偏慢 · 旗舰成本",
            "speed_cost_en": "Moderate speed · Flagship cost",
            "context_window": "200K",
            "multimodal": True,
        },
    },
    "claude-sonnet-4-20250514": {
        "display_name": "Claude Sonnet 4",
        "family_id": "claude",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["Anthropic Official Guide", "SWE-bench Verified", "LiveBench"],
        "scores": {"coding_exec": 5, "reasoning_plan": 4, "long_context": 4, "instruction_stability": 5, "writing_zh": 5, "vision_ui": 4},
        "engineering": {
            "hallucination_zh": "低编造风险",
            "hallucination_en": "Low hallucination risk",
            "speed_cost_zh": "中快 · 均衡主力成本",
            "speed_cost_en": "Fast-medium · Balanced cost",
            "context_window": "200K",
            "multimodal": True,
        },
    },
    "gpt-5.4": {
        "display_name": "GPT-5.4",
        "family_id": "openai_gpt_codex",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["OpenAI Prompting Guide", "SWE-bench Verified", "LiveBench", "IFBench"],
        "scores": {"coding_exec": 5, "reasoning_plan": 5, "long_context": 4, "instruction_stability": 5, "writing_zh": 4, "vision_ui": 4},
        "engineering": {
            "hallucination_zh": "低编造风险（跑测试核实后极稳）",
            "hallucination_en": "Low hallucination risk",
            "speed_cost_zh": "low/medium 快且省 · high/xhigh 深度但耗时久",
            "speed_cost_en": "Fast at low/medium · Deeper & slower at high/xhigh",
            "context_window": "400K",
            "multimodal": True,
        },
        "strengths_zh": [
            "多文件精准改代码、写自动化回归测试与终端排障的主力",
            "同进程多会话并发互不干扰，low/medium 档日常开发节奏轻快",
        ],
        "strengths_en": [
            "Top performer for precise multi-file edits, automated tests, and terminal debugging",
            "Clean concurrent thread isolation with crisp low/medium daily speed",
        ],
        "weaknesses_zh": [
            "中文长篇散文或界面微调审美略偏工程直白，需要附明确文案风格要求",
            "指令前后有微小矛盾时容易先写一大段分析再停下来问",
        ],
        "weaknesses_en": [
            "Chinese editorial tone can feel utilitarian without explicit style guidance",
            "Minor rule contradictions can trigger cautious analysis pauses",
        ],
    },
    "gpt-5.3-codex": {
        "display_name": "GPT-5.3 Codex",
        "family_id": "openai_gpt_codex",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["OpenAI Prompting Guide", "SWE-bench Verified", "Terminal-Bench"],
        "scores": {"coding_exec": 5, "reasoning_plan": 5, "long_context": 4, "instruction_stability": 5, "writing_zh": 4, "vision_ui": 4},
    },
    "gpt-5": {
        "display_name": "GPT-5",
        "family_id": "openai_gpt_codex",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["OpenAI GPT-5 Prompting Guide", "SWE-bench Verified", "LiveBench"],
        "scores": {"coding_exec": 5, "reasoning_plan": 5, "long_context": 4, "instruction_stability": 5, "writing_zh": 4, "vision_ui": 4},
    },
    "gpt-4.1": {
        "display_name": "GPT-4.1",
        "family_id": "openai_gpt_codex",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["OpenAI Prompting Guide", "SWE-bench Verified", "IFEval/IFBench"],
        "scores": {"coding_exec": 4, "reasoning_plan": 4, "long_context": 5, "instruction_stability": 5, "writing_zh": 4, "vision_ui": 4},
        "engineering": {
            "hallucination_zh": "中低编造风险",
            "hallucination_en": "Low-medium hallucination risk",
            "speed_cost_zh": "快 · 均衡成本",
            "speed_cost_en": "Fast · Balanced cost",
            "context_window": "1M",
            "multimodal": True,
        },
    },
    "o3": {
        "display_name": "o3",
        "family_id": "openai_gpt_codex",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["OpenAI Prompting Guide", "LiveCodeBench", "GPQA"],
        "scores": {"coding_exec": 5, "reasoning_plan": 5, "long_context": 4, "instruction_stability": 4, "writing_zh": 4, "vision_ui": 4},
    },
    "gemini-2.5-pro": {
        "display_name": "Gemini 2.5 Pro",
        "family_id": "gemini",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["Google Gemini Prompting Guide", "LiveBench", "Vision Arena", "LMArena Style-Controlled"],
        "scores": {"coding_exec": 5, "reasoning_plan": 5, "long_context": 5, "instruction_stability": 4, "writing_zh": 5, "vision_ui": 5},
        "engineering": {
            "hallucination_zh": "中低编造风险（结合真实文件核对表现稳健）",
            "hallucination_en": "Low-medium hallucination risk",
            "speed_cost_zh": "中快 · 适合复杂设计、超长文档与视觉打磨",
            "speed_cost_en": "Fast-medium · Strong for complex design, long docs, and UI polish",
            "context_window": "1M",
            "multimodal": True,
        },
        "strengths_zh": [
            "看图理解界面布局、打磨前端交互细节与超长文档跨文件综合能力突出",
            "复杂方案设计与跨文件综合分析深度强，兼顾全局架构与界面审美",
        ],
        "strengths_en": [
            "Standout multimodal UI/screenshot comprehension and ultra-long document synthesis",
            "Strong end-to-end architecture and UX reasoning across large codebases",
        ],
        "weaknesses_zh": [
            "回复偶尔偏详尽，需明确要求直奔结论、工具载荷不与正文重复",
            "复杂推理耗时相对较长，日常群主调度宜用 Flash 档",
        ],
        "weaknesses_en": [
            "Responses can run verbose unless asked to stay concise and avoid repeating tool payloads",
            "Higher latency on deep turns; use Flash tiers for routine coordination",
        ],
    },
    "gemini-2.5-flash": {
        "display_name": "Gemini 2.5 Flash",
        "family_id": "gemini",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["Google Gemini Prompting Guide", "Artificial Analysis Speed", "LiveBench"],
        "scores": {"coding_exec": 4, "reasoning_plan": 4, "long_context": 5, "instruction_stability": 4, "writing_zh": 4, "vision_ui": 5},
        "engineering": {
            "hallucination_zh": "中等编造风险（高速直出时需核对路径和行号）",
            "hallucination_en": "Medium hallucination risk (verify paths on fast turns)",
            "speed_cost_zh": "响应快 · 低成本（全局管家与群主日常优选）",
            "speed_cost_en": "Very fast · Low cost (ideal for Global Butler & Group Owner)",
            "context_window": "1M",
            "multimodal": True,
        },
        "strengths_zh": [
            "响应快且成本低，适合担任全局管家、群主日常调度与长资料快筛",
            "原生识图快，快速看截图提初版建议顺手",
        ],
        "strengths_en": [
            "Low-latency, low-cost workhorse for Global Butler, Group Owner dispatch, and fast triage",
            "Quick multimodal screenshot reading for rapid first-pass feedback",
        ],
        "weaknesses_zh": [
            "极复杂并发逻辑或深层重构容易漏边界，重要代码建议交旗舰模型核对",
            "偶尔容易顺着上文假设往下说，需要求严格基于已读文件下结论",
        ],
        "weaknesses_en": [
            "Can miss subtle edge cases in complex refactors—pair with flagship verification",
            "Can carry forward unverified assumptions unless anchored to read files",
        ],
    },
    "deepseek-reasoner": {
        "display_name": "DeepSeek Reasoner (R1 / Harness)",
        "family_id": "deepseek_reasoning",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["DeepSeek Official Usage Guide", "LiveBench", "Epoch ECI", "LMArena Style-Controlled"],
        "scores": {"coding_exec": 4, "reasoning_plan": 5, "long_context": 4, "instruction_stability": 4, "writing_zh": 5, "vision_ui": 2},
    },
    "deepseek-chat": {
        "display_name": "DeepSeek Chat",
        "family_id": "deepseek_chat",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["DeepSeek Official Docs", "LiveBench"],
        "scores": {"coding_exec": 4, "reasoning_plan": 3, "long_context": 4, "instruction_stability": 4, "writing_zh": 5, "vision_ui": 2},
    },
    "deepseek-flash": {
        "display_name": "DeepSeek Flash",
        "family_id": "deepseek_chat",
        "eval_status": "inherited_baseline",
        "eval_updated_at": "",
        "sources": [],
        "strengths_zh": [
            "响应速度快、日常问答与中文文档整理流畅省额度",
            "适合日常轻量协作、总结纪要与快速初稿",
        ],
        "strengths_en": [
            "Fast response and strong Chinese fluency for daily drafting and summaries",
            "Cost-effective for lightweight collaboration and first-pass drafts",
        ],
        "weaknesses_zh": [
            "复杂跨文件架构修改或深度排障建议换推理或旗舰代码模型",
            "暂无外部公开榜单收录，当前参考 DeepSeek 通用系列基线",
        ],
        "weaknesses_en": [
            "Switch to a reasoning or flagship coding model for complex multi-file refactors",
            "No public external benchmark yet; currently referencing DeepSeek Chat family baseline",
        ],
    },
    "grok-4": {
        "display_name": "Grok 4",
        "family_id": "grok",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["xAI Docs", "LiveBench", "LMArena Style-Controlled"],
        "scores": {"coding_exec": 4, "reasoning_plan": 5, "long_context": 4, "instruction_stability": 4, "writing_zh": 4, "vision_ui": 4},
    },
    "qwen3-coder": {
        "display_name": "Qwen3 Coder",
        "family_id": "qwen_kimi_glm",
        "eval_status": "verified_snapshot",
        "eval_updated_at": "2026-03-01",
        "sources": ["Qwen Technical Report", "SWE-bench Verified", "LiveCodeBench"],
        "scores": {"coding_exec": 5, "reasoning_plan": 4, "long_context": 4, "instruction_stability": 4, "writing_zh": 5, "vision_ui": 2},
    },
}


# ==============================================================================
# 4. Three-Layer Profile Resolution, Markdown Document Export/Import & Projection
# ==============================================================================

def _sha12(val: str) -> str:
    return hashlib.sha1((val or "").encode("utf-8")).hexdigest()[:12]


def _filter_sections(
    sections: list[dict[str, Any]],
    *,
    disabled_ids: set[str],
    connection_kind: str,
    effort: str,
) -> list[dict[str, Any]]:
    """Filter prompt sections by user toggle, connection kind, and reasoning effort."""
    out: list[dict[str, Any]] = []
    ck = (connection_kind or "native_app").strip().lower()
    eff = (effort or "").strip().lower()
    for sec in sections:
        sid = str(sec.get("id") or "")
        if sid and sid in disabled_ids:
            continue
        scope = str(sec.get("scope") or "all").strip().lower()
        if scope == "api_only" and ck != "api_only":
            continue
        if scope == "native_app" and ck == "api_only":
            continue
        effs = sec.get("efforts", "all")
        if isinstance(effs, list) and effs:
            if not eff or eff not in [str(x).lower() for x in effs]:
                continue
        out.append(sec)
    return out


def build_default_markdown_from_sections(
    *,
    profile_key: str,
    display_name: str,
    family_id: str,
    sections: list[dict[str, Any]],
    strengths_zh: list[str],
    weaknesses_zh: list[str],
    sources: list[str],
    user_extra_note: str = "",
) -> str:
    """Render a clean, human-readable standalone Markdown model prompt file (no token ceiling)."""
    src_line = ", ".join(sources) if sources else f"UniTable Family Baseline ({family_id})"
    lines = [
        "---",
        f"profile_key: {profile_key}",
        f"display_name: {display_name}",
        f"family: {family_id}",
        f"schema: {PROFILE_SCHEMA_VERSION}",
        f"sources: {src_line}",
        "---",
        "",
        f"# Model Adaptation Guidance: {display_name}",
        "",
        "> Priority note: Platform permissions, user personal red lines, group goals, task instructions, and attached Skills always take precedence over this model adaptation file.",
        "",
    ]
    if strengths_zh or weaknesses_zh:
        lines.append("<!-- reference_only -->")
        if strengths_zh:
            lines.append("## Reference Strengths")
            for s in strengths_zh:
                lines.append(f"- {s}")
            lines.append("")
        if weaknesses_zh:
            lines.append("## Known Pitfalls Targeted Below")
            for w in weaknesses_zh:
                lines.append(f"- {w}")
            lines.append("")
    for sec in sections:
        sid = sec.get("id") or "rule"
        scope = sec.get("scope") or "all"
        effs = sec.get("efforts", "all")
        eff_s = ",".join(effs) if isinstance(effs, list) else str(effs or "all")
        lines.append(f"## [{sid}] {sec.get('title_en') or sec.get('title_zh') or sid}")
        lines.append(f"<!-- scope: {scope} | efforts: {eff_s} -->")
        if sec.get("target_weakness_zh"):
            lines.append(f"- Target pitfall (ZH): {sec['target_weakness_zh']}")
        lines.append(str(sec.get("prompt_en") or "").strip())
        lines.append("")
    extra = (user_extra_note or "").strip()
    if extra:
        lines.append("## [user-extra-note] User Additional Guidance")
        lines.append("<!-- scope: all | efforts: all -->")
        lines.append(extra)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _extract_effective_body_from_custom_md(
    custom_md: str,
    *,
    connection_kind: str,
    effort: str,
) -> str:
    """Strip YAML frontmatter and filter `<!-- scope: ... -->` / `<!-- reference_only -->` sections."""
    text = (custom_md or "").strip()
    if not text:
        return ""
    body = _FRONTMATTER_RE.sub("", text, count=1).strip()
    # Split by level-2 headings `## ` while keeping preamble
    parts = re.split(r"(?m)(?=^##\s+)", body)
    ck = (connection_kind or "native_app").strip().lower()
    eff = (effort or "").strip().lower()
    kept: list[str] = []
    for chunk in parts:
        c = chunk.strip()
        if not c:
            continue
        if "<!-- reference_only -->" in c:
            continue
        if re.match(r"^##\s+Reference Strengths\b", c, re.IGNORECASE) or re.match(
            r"^##\s+Known Pitfalls Targeted Below\b", c, re.IGNORECASE
        ):
            continue
        meta_m = re.search(r"<!--\s*scope:\s*([a-z_]+)(?:\s*\|\s*efforts:\s*([a-z0-9_,]+))?\s*-->", c, re.IGNORECASE)
        if meta_m:
            sc = meta_m.group(1).strip().lower()
            ef = (meta_m.group(2) or "all").strip().lower()
            if sc == "api_only" and ck != "api_only":
                continue
            if sc == "native_app" and ck == "api_only":
                continue
            if ef and ef != "all":
                allowed = [x.strip() for x in ef.split(",") if x.strip()]
                if allowed and (not eff or eff not in allowed):
                    continue
            c = re.sub(r"<!--\s*scope:[^>]+-->\s*", "", c).strip()
        kept.append(c)
    return "\n\n".join(kept).strip()


def resolve_model_profile(
    model_id: str,
    *,
    sw_id: str = "",
    connection_kind: str = "native_app",
    effort: str = "",
    custom_override: dict[str, Any] | None = None,
    family_override: dict[str, Any] | None = None,
    eval_snapshot: dict[str, Any] | None = None,
    task_prefs: dict[str, Any] | None = None,
    run_stats: list[dict[str, Any]] | None = None,
    global_enabled: bool = True,
) -> dict[str, Any]:
    """Resolve 3-layer merged profile: Family Baseline -> Specific Model Snapshot -> User Custom Override."""
    canon = canonicalize_model_id(model_id)
    family_id = classify_model_family(canon or model_id, sw_id=sw_id)
    fam = BUILTIN_MODEL_FAMILIES.get(family_id) or BUILTIN_MODEL_FAMILIES["openai_gpt_codex"]
    spec_builtin = BUILTIN_MODEL_PROFILES.get(canon) or {}
    snap = eval_snapshot or {}
    cust = custom_override or {}
    fam_cust = family_override or {}

    raw_snap_disp = str(snap.get("display_name") or "").strip()
    if raw_snap_disp.startswith("[") and raw_snap_disp.endswith("]"):
        raw_snap_disp = humanize_model_display_name(raw_snap_disp)
    display_name = (
        str((cust.get("custom_meta") or {}).get("display_name") or "").strip()
        or raw_snap_disp
        or str(spec_builtin.get("display_name") or "").strip()
        or humanize_model_display_name(canon or model_id)
        or fam["name_en"]
    )

    # Merge 6-dim scores (snapshot > specific builtin > family default)
    scores = dict(fam.get("default_scores") or {})
    if isinstance(spec_builtin.get("scores"), dict):
        scores.update(spec_builtin["scores"])
    if isinstance(snap.get("scores"), dict):
        scores.update(snap["scores"])

    engineering = dict(fam.get("engineering") or {})
    if isinstance(spec_builtin.get("engineering"), dict):
        engineering.update(spec_builtin["engineering"])
    if isinstance(snap.get("specs"), dict):
        for k in ("context_window", "multimodal", "speed_cost_zh", "speed_cost_en", "hallucination_zh", "hallucination_en"):
            if snap["specs"].get(k) not in (None, ""):
                engineering[k] = snap["specs"][k]

    if snap.get("synced_at"):
        eval_status = "synced_external"
        eval_updated_at = str(snap.get("synced_at") or "")[:10]
        sources = list((snap.get("sources_meta") or {}).get("sources") or spec_builtin.get("sources") or [])
    elif spec_builtin:
        eval_status = str(spec_builtin.get("eval_status") or "verified_snapshot")
        eval_updated_at = str(spec_builtin.get("eval_updated_at") or "2026-11-20")
        sources = list(spec_builtin.get("sources") or [])
    else:
        eval_status = "inherited_baseline"
        eval_updated_at = ""
        sources = []

    strengths_zh = list(
        (cust.get("custom_meta") or {}).get("strengths_zh")
        or spec_builtin.get("strengths_zh")
        or fam.get("strengths_zh")
        or []
    )
    strengths_en = list(
        (cust.get("custom_meta") or {}).get("strengths_en")
        or spec_builtin.get("strengths_en")
        or fam.get("strengths_en")
        or []
    )
    weaknesses_zh = list(
        (cust.get("custom_meta") or {}).get("weaknesses_zh")
        or spec_builtin.get("weaknesses_zh")
        or fam.get("weaknesses_zh")
        or []
    )
    weaknesses_en = list(
        (cust.get("custom_meta") or {}).get("weaknesses_en")
        or spec_builtin.get("weaknesses_en")
        or fam.get("weaknesses_en")
        or []
    )

    # Merge built-in prompt sections (family + model-specific overrides by id)
    sec_map: dict[str, dict[str, Any]] = {}
    sec_order: list[str] = []
    for s in list(fam.get("prompt_sections") or []):
        sid = str(s["id"])
        sec_map[sid] = dict(s, origin="family")
        sec_order.append(sid)
    for s in list(spec_builtin.get("prompt_sections") or []):
        sid = str(s["id"])
        if sid not in sec_map:
            sec_order.append(sid)
        sec_map[sid] = dict(s, origin="model")
    merged_sections = [sec_map[sid] for sid in sec_order]

    disabled_ids = set(str(x) for x in (fam_cust.get("disabled_sections") or [])) | set(
        str(x) for x in (cust.get("disabled_sections") or [])
    )

    # Enabled & Load Mode resolution (model custom > family custom > default True / auto)
    if "enabled" in cust and cust["enabled"] is not None:
        model_enabled = bool(cust["enabled"])
    elif "enabled" in fam_cust and fam_cust["enabled"] is not None:
        model_enabled = bool(fam_cust["enabled"])
    else:
        model_enabled = True

    load_mode = str(cust.get("load_mode") or fam_cust.get("load_mode") or "auto").strip().lower()
    if load_mode not in ("auto", "file", "inline"):
        load_mode = "auto"

    custom_md = str(cust.get("custom_md") or "").strip()
    fam_custom_md = str(fam_cust.get("custom_md") or "").strip()
    effective_custom_md = custom_md or fam_custom_md
    user_extra_note = str((cust.get("custom_meta") or {}).get("user_extra_note") or "").strip()

    default_md = build_default_markdown_from_sections(
        profile_key=canon or f"family:{family_id}",
        display_name=display_name,
        family_id=family_id,
        sections=merged_sections,
        strengths_zh=strengths_zh,
        weaknesses_zh=weaknesses_zh,
        sources=sources,
        user_extra_note=user_extra_note,
    )
    full_markdown = effective_custom_md if effective_custom_md else default_md
    if effective_custom_md and user_extra_note and user_extra_note not in full_markdown:
        full_markdown = full_markdown.rstrip() + f"\n\n## [user-extra-note] User Additional Guidance\n<!-- scope: all | efforts: all -->\n{user_extra_note}\n"
    has_custom_md = bool(custom_md)
    source_tier = "custom" if (has_custom_md or user_extra_note) else ("model" if spec_builtin else "family")

    # Compute active sections & effective text for the requested (connection_kind, effort)
    active_sections = _filter_sections(
        merged_sections,
        disabled_ids=disabled_ids,
        connection_kind=connection_kind,
        effort=effort,
    )
    if effective_custom_md:
        effective_prompt_body = _extract_effective_body_from_custom_md(
            effective_custom_md,
            connection_kind=connection_kind,
            effort=effort,
        )
        if user_extra_note and user_extra_note not in effective_prompt_body:
            effective_prompt_body = (
                f"{effective_prompt_body}\n\n- **User Additional Guidance**: {user_extra_note}"
                if effective_prompt_body
                else f"- **User Additional Guidance**: {user_extra_note}"
            )
    else:
        body_lines = [
            f"- **{s.get('title_en') or s.get('id')}**: {str(s.get('prompt_en') or '').strip()}"
            for s in active_sections
            if str(s.get("prompt_en") or "").strip()
        ]
        if user_extra_note:
            body_lines.append(f"- **User Additional Guidance**: {user_extra_note}")
        effective_prompt_body = "\n".join(body_lines).strip()

    s0_zh = (strengths_zh[0] if strengths_zh else "").strip().rstrip("。；;")
    w0_zh = (weaknesses_zh[0] if weaknesses_zh else "").strip().rstrip("。；;")
    if s0_zh and w0_zh:
        summary_zh = f"擅长：{s0_zh}；注意：{w0_zh}。"
    elif s0_zh:
        summary_zh = f"擅长：{s0_zh}。"
    else:
        summary_zh = f"{fam['name_zh']}通用模型。"

    s0_en = (strengths_en[0] if strengths_en else "").strip().rstrip(".;")
    w0_en = (weaknesses_en[0] if weaknesses_en else "").strip().rstrip(".;")
    if s0_en and w0_en:
        summary_en = f"Best for: {s0_en}. Watch out: {w0_en}."
    elif s0_en:
        summary_en = f"Best for: {s0_en}."
    else:
        summary_en = f"{fam['name_en']} general-purpose model."

    # Merge manual task preference overrides onto automated subtle feedback summary
    manual_prefs = dict((cust.get("custom_meta") or {}).get("manual_task_prefs") or {})
    merged_task_prefs: list[dict[str, Any]] = []
    raw_tp = task_prefs or {}
    for cat in MODEL_TASK_CATEGORIES:
        cid = cat["id"]
        st = dict(raw_tp.get(cid) or {})
        pos_c = int(st.get("pos_count") or 0)
        neg_c = int(st.get("neg_count") or 0)
        tot = pos_c + neg_c
        w_score = float(st.get("weighted_score") or 0.0)
        auto_level = str(st.get("level") or "insufficient")
        manual_lvl = str(manual_prefs.get(cid) or "").strip()
        merged_task_prefs.append(
            {
                "category": cid,
                "label_zh": cat["label_zh"],
                "label_en": cat["label_en"],
                "pos_count": pos_c,
                "neg_count": neg_c,
                "total": tot,
                "weighted_score": round(w_score, 2),
                "auto_level": auto_level,
                "manual_level": manual_lvl,
                "level": manual_lvl or auto_level,
            }
        )

    eff_enabled = bool(global_enabled) and bool(model_enabled)
    return {
        "profile_key": canon or f"family:{family_id}",
        "canonical_model_id": canon,
        "raw_model_id": model_id or canon,
        "display_name": display_name,
        "family_id": family_id,
        "family_name_zh": fam["name_zh"],
        "family_name_en": fam["name_en"],
        "vendor": fam["vendor"],
        "source_tier": source_tier,
        "eval_status": eval_status,
        "eval_updated_at": eval_updated_at,
        "sources": sources,
        "scores": scores,
        "engineering": engineering,
        "effort_guidance_zh": fam.get("effort_guidance_zh", ""),
        "effort_guidance_en": fam.get("effort_guidance_en", ""),
        "harness_vs_api_note_zh": fam.get("harness_vs_api_note_zh", ""),
        "harness_vs_api_note_en": fam.get("harness_vs_api_note_en", ""),
        "strengths_zh": strengths_zh,
        "strengths_en": strengths_en,
        "weaknesses_zh": weaknesses_zh,
        "weaknesses_en": weaknesses_en,
        "summary_zh": summary_zh,
        "summary_en": summary_en,
        "user_extra_note": user_extra_note,
        "sections": [
            dict(s, enabled=(str(s.get("id") or "") not in disabled_ids))
            for s in merged_sections
        ],
        "active_section_ids": [str(s["id"]) for s in active_sections],
        "disabled_sections": sorted(disabled_ids),
        "enabled": model_enabled,
        "effective_enabled": eff_enabled,
        "load_mode": load_mode,
        "has_custom_md": has_custom_md,
        "has_prev_version": bool(cust.get("prev_version_md")),
        "custom_md": custom_md,
        "default_md": default_md,
        "full_markdown": full_markdown,
        "effective_prompt_body": effective_prompt_body,
        "word_count": count_words(effective_prompt_body),
        "token_estimate": estimate_tokens(effective_prompt_body),
        "full_file_word_count": count_words(full_markdown),
        "full_file_token_estimate": estimate_tokens(full_markdown),
        "custom_notes": str((cust.get("custom_meta") or {}).get("notes") or "").strip(),
        "updated_at": str(cust.get("updated_at") or ""),
        "task_preferences": merged_task_prefs,
        "run_stats": list(run_stats or []),
    }


def project_model_prompt_file(workspace_root: str | Path, resolved_profile: dict[str, Any]) -> str:
    """Project the active model's dedicated `.md` guidance file into `<workspace>/.unitable/model_profiles/<slug>.md`."""
    ws = Path(str(workspace_root or "").strip())
    if not str(workspace_root or "").strip():
        return ""
    prof_dir = ws / ".unitable" / "model_profiles"
    prof_dir.mkdir(parents=True, exist_ok=True)

    slug = model_slug(resolved_profile.get("profile_key") or resolved_profile.get("canonical_model_id") or "model")
    rel_path = f".unitable/model_profiles/{slug}.md"
    target = prof_dir / f"{slug}.md"
    content = str(resolved_profile.get("full_markdown") or "").strip() + "\n"

    # Incremental write: avoid touching mtime if content hash matches
    if not target.exists() or _sha12(target.read_text(encoding="utf-8", errors="ignore")) != _sha12(content):
        target.write_text(content, encoding="utf-8")

    # Maintain lightweight INDEX.md inside `.unitable/model_profiles/`
    index_path = prof_dir / "INDEX.md"
    existing_files = sorted(p.name for p in prof_dir.glob("*.md") if p.name != "INDEX.md")
    idx_lines = [
        "# UniTable Model Adaptation Prompt Files",
        "",
        "Each file below contains dedicated model-specific guidance for a model active in this workspace.",
        "",
    ] + [f"- `{fn}`" for fn in existing_files]
    idx_content = "\n".join(idx_lines) + "\n"
    if not index_path.exists() or _sha12(index_path.read_text(encoding="utf-8", errors="ignore")) != _sha12(idx_content):
        index_path.write_text(idx_content, encoding="utf-8")

    return rel_path


def _extract_core_summary_lines(resolved_profile: dict[str, Any], max_lines: int = 4) -> list[str]:
    """Extract 3-4 crisp takeaway lines for `file_reference` mode."""
    out: list[str] = []
    for sec in resolved_profile.get("sections") or []:
        if not sec.get("enabled", True):
            continue
        title = str(sec.get("title_en") or sec.get("title_zh") or "").strip()
        if title:
            out.append(f"- {title}")
        if len(out) >= max_lines:
            break
    if not out:
        body = str(resolved_profile.get("effective_prompt_body") or "")
        for ln in body.splitlines():
            s = ln.strip()
            if s.startswith(("- ", "* ", "## ")):
                out.append(f"- {s.lstrip('#-* ').strip()[:120]}")
            if len(out) >= max_lines:
                break
    return out


def render_model_adaptation_layer(
    resolved_profile: dict[str, Any],
    *,
    connection_kind: str = "native_app",
    effort: str = "",
    workspace_root: str = "",
    member_enabled: bool = True,
) -> dict[str, Any]:
    """Render the independent Layer-2 model adaptation payload (dual mode: `inline` vs `file_reference`)."""
    enabled = bool(resolved_profile.get("effective_enabled", True)) and bool(member_enabled)
    ck = (connection_kind or "native_app").strip().lower()
    canon = str(resolved_profile.get("canonical_model_id") or resolved_profile.get("profile_key") or "")
    display = str(resolved_profile.get("display_name") or canon or "model")
    eff = (effort or "").strip().lower()
    body = str(resolved_profile.get("effective_prompt_body") or "").strip()

    if not enabled or not body:
        return {
            "enabled": False,
            "canonical_model_id": canon,
            "display_name": display,
            "family_id": resolved_profile.get("family_id", ""),
            "effort": eff,
            "connection_kind": ck,
            "source_tier": resolved_profile.get("source_tier", "family"),
            "delivery_mode": "disabled",
            "projected_rel_path": "",
            "active_section_ids": [],
            "prompt_text": "",
            "token_estimate": 0,
            "content_hash": "disabled",
        }

    load_mode = str(resolved_profile.get("load_mode") or "auto").strip().lower()
    can_read_local = ck in ("native_app", "unrestricted_cli") and bool(str(workspace_root or "").strip())
    body_words = count_words(body)

    use_file_ref = False
    if can_read_local:
        if load_mode == "file":
            use_file_ref = True
        elif load_mode == "auto" and body_words > AUTO_FILE_MODE_WORD_THRESHOLD:
            use_file_ref = True

    projected_rel_path = ""
    if can_read_local:
        try:
            projected_rel_path = project_model_prompt_file(workspace_root, resolved_profile)
        except Exception:
            projected_rel_path = ""
            use_file_ref = False

    priority_note = (
        "Priority: Platform permissions, user personal red lines, group goals, task instructions, "
        "and attached Skills always take precedence over this model adaptation guidance."
    )

    if use_file_ref and projected_rel_path:
        delivery_mode = "file_reference"
        summary_lines = _extract_core_summary_lines(resolved_profile, max_lines=4)
        sum_block = ("\nCore highlights:\n" + "\n".join(summary_lines)) if summary_lines else ""
        prompt_text = (
            f'<model_adaptation model="{canon}" effort="{eff or "default"}" mode="file_reference">\n'
            f"{priority_note}\n"
            f"A dedicated optimization guidance file for `{display}` has been synced to `{projected_rel_path}`.\n"
            f"Read and load `{projected_rel_path}` at the start of this session before executing complex edits, reviews, or synthesis.{sum_block}\n"
            "</model_adaptation>"
        )
        content_hash = _sha12(f"file|{projected_rel_path}|{_sha12(resolved_profile.get('full_markdown', ''))}|{eff}|{ck}")
    else:
        delivery_mode = "inline"
        # For local compact models in api_only mode, trim very long text safely if user hasn't forced full inline
        final_body = body
        if resolved_profile.get("family_id") == "local_compact" and ck == "api_only" and load_mode == "auto" and len(final_body) > 1200:
            final_body = final_body[:1200].rstrip() + "\n...(compact summary truncated for local window)"
        file_hint = f"\n(Full editable guidance file also available at `{projected_rel_path}`.)" if projected_rel_path else ""
        prompt_text = (
            f'<model_adaptation model="{canon}" effort="{eff or "default"}" mode="inline">\n'
            f"{priority_note}\n"
            f"{final_body}{file_hint}\n"
            "</model_adaptation>"
        )
        content_hash = _sha12(f"inline|{final_body}|{eff}|{ck}")

    return {
        "enabled": True,
        "canonical_model_id": canon,
        "display_name": display,
        "family_id": resolved_profile.get("family_id", ""),
        "effort": eff,
        "connection_kind": ck,
        "source_tier": resolved_profile.get("source_tier", "family"),
        "delivery_mode": delivery_mode,
        "projected_rel_path": projected_rel_path,
        "active_section_ids": list(resolved_profile.get("active_section_ids") or []),
        "prompt_text": prompt_text,
        "token_estimate": estimate_tokens(prompt_text),
        "content_hash": content_hash,
    }


def export_model_prompt_markdown(resolved_profile: dict[str, Any]) -> tuple[str, str]:
    """Return `(filename, markdown_text)` suitable for direct `.md` download."""
    slug = model_slug(resolved_profile.get("profile_key") or resolved_profile.get("canonical_model_id") or "model")
    filename = f"{slug}-model-prompt.md"
    content = str(resolved_profile.get("full_markdown") or resolved_profile.get("default_md") or "").strip() + "\n"
    return filename, content


def import_model_prompt_markdown(
    raw_text: str,
    *,
    existing_md: str = "",
    mode: str = "replace",
    run_cleaner: bool = True,
) -> dict[str, Any]:
    """Validate, optionally run 4-step safety cleaning, and merge imported external model prompt `.md`/`.txt`."""
    cleaned_input = (raw_text or "").strip()
    if not cleaned_input:
        raise ValueError("导入的提示词内容不能为空")

    security_risks: list[dict[str, str]] = []
    if run_cleaner:
        for label, rx in _SECURITY_RISK_RULES:
            m_risk = rx.search(cleaned_input)
            if m_risk:
                security_risks.append({"rule": label, "matched": m_risk.group(0)[:60]})
    security = {
        "passed": len(security_risks) == 0,
        "risk_findings": security_risks,
    }
    if run_cleaner and not security["passed"]:
        return {
            "ok": False,
            "blocked": True,
            "security": security,
            "merged_md": existing_md,
            "error": "检测到疑似越权路径、外传指令或危险命令片段，已拦截导入（请核查后清理再试，或关闭安全清洗）",
        }

    # Light persona-fluff & private-tool trim only when `run_cleaner` is True (preserves full guidance & examples!)
    stripped_fluff = 0
    replaced_private_tools = 0
    processed = cleaned_input
    if run_cleaner:
        for pat in _PERSONA_FLUFF_PATTERNS:
            processed, cnt = pat.subn("", processed)
            stripped_fluff += cnt
        for trx, repl in _PRIVATE_TOOL_REPLACEMENTS:
            processed, cnt = trx.subn(repl, processed)
            replaced_private_tools += cnt
        processed = processed.strip()

    if mode == "append" and existing_md.strip():
        merged = existing_md.strip() + "\n\n## [imported] Imported Model Guidance\n" + processed + "\n"
    else:
        merged = processed + "\n"

    return {
        "ok": True,
        "blocked": False,
        "security": security,
        "stripped_fluff_count": stripped_fluff,
        "replaced_private_tools": replaced_private_tools,
        "merged_md": merged,
        "word_count": count_words(merged),
        "token_estimate": estimate_tokens(merged),
    }


def build_models_profiles_brief_for_coordinator(profiles: list[dict[str, Any]], max_models: int = 12) -> str:
    """Build a concise structured capability + user-preference cheat sheet for Global Butler & Group Owner."""
    if not profiles:
        return ""
    lines = ["[Local Model Profiles & User Task Preferences]"]
    for p in profiles[:max_models]:
        sc = p.get("scores") or {}
        score_s = (
            f"code:{sc.get('coding_exec', '-')}/5, reason:{sc.get('reasoning_plan', '-')}/5, "
            f"long:{sc.get('long_context', '-')}/5, stable:{sc.get('instruction_stability', '-')}/5, "
            f"write:{sc.get('writing_zh', '-')}/5, vision:{sc.get('vision_ui', '-')}/5"
        )
        # Highlight any non-insufficient user task preferences
        tp_tags: list[str] = []
        for tp in p.get("task_preferences") or []:
            lvl = tp.get("level")
            if lvl in ("high", "low", "balanced") and (tp.get("total", 0) > 0 or tp.get("manual_level")):
                tp_tags.append(f"{tp['category']}={lvl}({tp['pos_count']}+/{tp['neg_count']}-)")
        pref_s = (" | UserPrefs: " + ", ".join(tp_tags[:4])) if tp_tags else ""
        pitfall = ((p.get("weaknesses_en") or p.get("weaknesses_zh") or [""])[0])[:95]
        sw_tag = f"sw:{','.join(p.get('connected_sw_ids') or [])}" if p.get("connected_sw_ids") else ""
        adapt_s = "adapt:on" if p.get("effective_enabled") else "adapt:off"
        lines.append(
            f"- `{p['canonical_model_id'] or p['profile_key']}` ({sw_tag}, {adapt_s}): [{score_s}]{pref_s}"
            + (f" | Watchout: {pitfall}" if pitfall else "")
        )
    return "\n".join(lines)


def build_all_model_profiles_catalog(
    *,
    softwares: list[dict[str, Any]],
    custom_overrides: dict[str, dict[str, Any]],
    eval_snapshots: dict[str, dict[str, Any]],
    task_prefs_by_model: dict[str, dict[str, Any]],
    run_stats_by_model: dict[str, list[dict[str, Any]]],
    global_enabled: bool = True,
) -> list[dict[str, Any]]:
    """Build unified list of local discovered models (first) + built-in reference models."""
    local_map: dict[str, dict[str, Any]] = {}
    for sw in softwares:
        sid = str(sw.get("id") or "")
        sname = str(sw.get("name") or sid)
        ck = classify_software_connection_kind(sw)
        is_conn = sw.get("status") == "connected"
        enabled_list = list(sw.get("enabled_models") or [])
        all_list = list(sw.get("models") or [])
        models_here = enabled_list or all_list or ([sw["default_model"]] if sw.get("default_model") else [])
        for raw_m in models_here:
            canon = canonicalize_model_id(str(raw_m))
            if not canon:
                continue
            entry = local_map.setdefault(
                canon,
                {
                    "raw_model": str(raw_m),
                    "sw_ids": [],
                    "sw_names": [],
                    "connected_sw_ids": [],
                    "connection_kind": ck,
                    "is_local_enabled": False,
                    "is_connected": False,
                },
            )
            if sid not in entry["sw_ids"]:
                entry["sw_ids"].append(sid)
                entry["sw_names"].append(sname)
            if is_conn and sid not in entry["connected_sw_ids"]:
                entry["connected_sw_ids"].append(sid)
                entry["is_connected"] = True
            if raw_m in enabled_list or not enabled_list:
                entry["is_local_enabled"] = True
            if ck == "native_app":
                entry["connection_kind"] = "native_app"

    ordered_keys: list[str] = []
    # Local connected models first, then local disconnected, then built-in catalog models
    for k, meta in sorted(local_map.items(), key=lambda kv: (0 if kv[1]["is_connected"] else 1, kv[0])):
        ordered_keys.append(k)
    for k in BUILTIN_MODEL_PROFILES:
        if k not in local_map:
            ordered_keys.append(k)

    out: list[dict[str, Any]] = []
    for canon in ordered_keys:
        lmeta = local_map.get(canon)
        first_sw = (lmeta["sw_ids"][0] if lmeta and lmeta["sw_ids"] else "")
        ck = lmeta["connection_kind"] if lmeta else "native_app"
        fam_id = classify_model_family(canon, sw_id=first_sw)
        raw_key_fallback = str(lmeta["raw_model"]).strip().lower() if lmeta else ""
        prof = resolve_model_profile(
            lmeta["raw_model"] if lmeta else canon,
            sw_id=first_sw,
            connection_kind=ck,
            effort="",
            custom_override=custom_overrides.get(canon) or (custom_overrides.get(raw_key_fallback) if raw_key_fallback else None),
            family_override=custom_overrides.get(f"family:{fam_id}"),
            eval_snapshot=eval_snapshots.get(canon),
            task_prefs=task_prefs_by_model.get(canon),
            run_stats=run_stats_by_model.get(canon),
            global_enabled=global_enabled,
        )
        prof["is_local"] = bool(lmeta)
        prof["is_connected"] = bool(lmeta and lmeta["is_connected"])
        prof["sw_ids"] = list(lmeta["sw_ids"]) if lmeta else []
        prof["sw_names"] = list(lmeta["sw_names"]) if lmeta else []
        prof["connected_sw_ids"] = list(lmeta["connected_sw_ids"]) if lmeta else []
        prof["connection_kind"] = ck
        out.append(prof)
    return out


# ==============================================================================
# 5. Scheduled Global Butler Model-Preference & Profile Assessment (`S15-v0.2` Batch 3)
# ==============================================================================

def is_butler_model_review_due(settings: dict[str, Any], now_ts: float | None = None) -> bool:
    """Return True if scheduled Global Butler model assessment is enabled and due."""
    if not bool(settings.get("butler_model_review_enabled", True)):
        return False
    days = max(1, int(settings.get("butler_model_review_days") or 7))
    last_ts = float(settings.get("butler_model_last_review_ts") or 0)
    cur = now_ts if now_ts is not None else __import__("time").time()
    if last_ts <= 0:
        return True
    return (cur - last_ts) >= (days * 86400.0)


def collect_butler_model_assessment_dossier(
    *,
    profiles: list[dict[str, Any]],
    recent_feedback: list[dict[str, Any]],
    last_review_at: str = "",
) -> dict[str, Any]:
    """Zero-Token local scan of new unprofiled models & per-task preference shifts since last assessment."""
    unprofiled_local: list[dict[str, Any]] = []
    significant_shifts: list[dict[str, Any]] = []

    new_fb = [
        fb
        for fb in (recent_feedback or [])
        if not last_review_at or str(fb.get("created_at") or "") > last_review_at
    ]
    fb_notes_by_key: dict[tuple[str, str], list[str]] = {}
    for fb in new_fb:
        cid = str(fb.get("canonical_model_id") or "")
        cat = str(fb.get("task_category") or "")
        if not cid or not cat:
            continue
        desc = f"{fb.get('signal_type', '')}" + (f"(#{fb.get('msg_no')} {fb.get('note')})" if fb.get("note") or fb.get("msg_no") else "")
        fb_notes_by_key.setdefault((cid, cat), []).append(desc)

    for p in profiles:
        cid = str(p.get("canonical_model_id") or p.get("profile_key") or "")
        if p.get("is_local") and p.get("eval_status") == "inherited_baseline" and not p.get("has_custom_md"):
            unprofiled_local.append(
                {
                    "canonical_model_id": cid,
                    "display_name": p.get("display_name") or cid,
                    "family_id": p.get("family_id") or "",
                    "sw_names": p.get("sw_names") or [],
                }
            )
        for tp in p.get("task_preferences") or []:
            auto_lvl = str(tp.get("auto_level") or "insufficient")
            manual_lvl = str(tp.get("manual_level") or "")
            tot = int(tp.get("total") or 0)
            cat = str(tp.get("category") or "")
            # Actionable if >= 3 signals yielded high/low and diverges from confirmed manual preference
            if tot >= 3 and auto_lvl in ("high", "low") and auto_lvl != manual_lvl:
                notes = fb_notes_by_key.get((cid, cat)) or []
                if not last_review_at or notes or int(tp.get("neg_count") or 0) >= 3:
                    significant_shifts.append(
                        {
                            "canonical_model_id": cid,
                            "display_name": p.get("display_name") or cid,
                            "task_category": cat,
                            "task_label_zh": tp.get("label_zh") or cat,
                            "pos_count": int(tp.get("pos_count") or 0),
                            "neg_count": int(tp.get("neg_count") or 0),
                            "current_manual_level": manual_lvl or "未固定",
                            "observed_level": auto_lvl,
                            "sample_signals": notes[:5],
                        }
                    )

    has_actionable = bool(unprofiled_local or significant_shifts or len(new_fb) >= 4)
    return {
        "last_review_at": last_review_at,
        "new_feedback_count": len(new_fb),
        "unprofiled_local_models": unprofiled_local,
        "significant_task_shifts": significant_shifts,
        "has_actionable_signals": has_actionable,
    }


def build_butler_model_assessment_prompt(dossier: dict[str, Any]) -> str:
    """Build a focused quiet evaluation prompt for the Global Butler Agent (`S15-v0.2` Ch 5.2)."""
    unprof = dossier.get("unprofiled_local_models") or []
    shifts = dossier.get("significant_task_shifts") or []
    unprof_txt = (
        "\n".join(f"- `{u['canonical_model_id']}` (family `{u['family_id']}`, sw: {', '.join(u.get('sw_names') or [])})" for u in unprof)
        or "- (None)"
    )
    shifts_txt = (
        "\n".join(
            f"- `{s['canonical_model_id']}` on `{s['task_category']}` ({s['task_label_zh']}): +{s['pos_count']}/-{s['neg_count']} -> observed `{s['observed_level']}` (current manual: {s['current_manual_level']}); signals: {', '.join(s.get('sample_signals') or ['accumulated'])}"
            for s in shifts
        )
        or "- (None)"
    )
    return (
        "<model_preference_assessment>\n"
        "You are running a quiet periodic model-profile & model-preference assessment for the user.\n"
        "Model preferences and per-model optimization prompts belong to the user's preference/memory category, "
        "so only disturb the user when an update is genuinely warranted.\n\n"
        f"New local models still inheriting generic family baseline:\n{unprof_txt}\n\n"
        f"Significant local per-task user acceptance/preference shifts (total new subtle signals: {dossier.get('new_feedback_count', 0)}):\n{shifts_txt}\n\n"
        "Decision rule:\n"
        "1. If there are no meaningful changes, too few samples, or current profiles/preferences are already appropriate, "
        "DO NOT ask the user for confirmation. Output ONLY one noop block:\n"
        "```unitable-action\n"
        '{"type":"model_assessment_noop","reason":"一句话平实说明当前无需改动"}\n'
        "```\n"
        "2. ONLY when a clear, durable update is warranted (new unprofiled model needing initial strengths/weaknesses/prompt rules, "
        "or repeated feedback showing a stable task preference or recurring pitfall), write a concise plain-Chinese explanation "
        "and append ONE `pref_confirm_card` block (all user-facing text in plain daily Chinese; write `Token`):\n"
        "```unitable-action\n"
        '{"type":"pref_confirm_card","card_scope":"model_preference","title":"模型偏好与优化提示词更新确认","summary_after":"","items":[{"topic":"模型偏好（模型名）","before":"原状态","after":"建议更新的偏好结论或纠偏要点","reason":"具体反馈或新模型依据","model_update":{"profile_key":"canonical-model-id","task_category":"coding","manual_level":"high","append_md":"## [butler-learned] Optional concise rule\\nConcrete guidance..."}}]}\n'
        "```\n"
        "</model_preference_assessment>"
    )


def build_deterministic_model_pref_card(dossier: dict[str, Any]) -> dict[str, Any] | None:
    """Build a conservative `pref_confirm_card` candidate from strong local evidence when no live Butler runner is connected."""
    items: list[dict[str, Any]] = []
    for s in (dossier.get("significant_task_shifts") or [])[:4]:
        cid = s["canonical_model_id"]
        lvl_cn = "高偏好" if s["observed_level"] == "high" else "偏低"
        sig_note = "；".join(s.get("sample_signals") or []) or f"+{s['pos_count']} / -{s['neg_count']}"
        append_md = ""
        if s["observed_level"] == "low":
            append_md = (
                f"## [butler-learned-{s['task_category']}] Extra Care for {s['task_category']}\n"
                f"Recent local feedback flagged recurring friction on {s['task_category']} tasks. "
                "Verify assumptions explicitly against workspace files, keep output concise and structured, and confirm scope before broad edits."
            )
        items.append(
            {
                "topic": f"模型偏好（{s['display_name']} · {s['task_label_zh']}）",
                "before": f"{s['task_label_zh']}：{s['current_manual_level']}",
                "after": f"将该模型在「{s['task_label_zh']}」的偏好度更新为「{lvl_cn}」" + ("，并向专属提示词文件补充一条针对性避坑规则" if append_md else ""),
                "reason": f"近期本机细微反馈累计 +{s['pos_count']} / -{s['neg_count']}（{sig_note[:80]}）",
                "checked": True,
                "model_update": {
                    "profile_key": cid,
                    "task_category": s["task_category"],
                    "manual_level": s["observed_level"],
                    "append_md": append_md,
                },
            }
        )
    for u in (dossier.get("unprofiled_local_models") or [])[:2]:
        cid = u["canonical_model_id"]
        items.append(
            {
                "topic": f"新模型建档（{u['display_name']}）",
                "before": "当前仅沿用同系列通用基线",
                "after": f"为本机新发现的 `{cid}` 建立独立可编辑的专属提示词文件（基于 `{u['family_id']}` 基线初始化）",
                "reason": f"已在 {', '.join(u.get('sw_names') or ['本机软件'])} 检测到该模型，建档后可单独微调其优化提示词与偏好",
                "checked": True,
                "model_update": {
                    "profile_key": cid,
                    "init_dedicated_file": True,
                },
            }
        )
    if not items:
        return None
    return {
        "card_kind": "pref_confirm_card",
        "card_scope": "model_preference",
        "status": "pending",
        "title": "模型偏好与优化提示词更新确认",
        "summary_after": "",
        "items": items,
    }

