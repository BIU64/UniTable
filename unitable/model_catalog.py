"""Canonical Model & Reasoning-Effort Capability Table for Local AI Softwares (`D-43`)."""

from __future__ import annotations

import re
from typing import Any

EFFORT_ORDER = ["off", "low", "medium", "high", "xhigh", "max"]

EFFORT_META: dict[str, dict[str, str]] = {
    "off": {"id": "off", "short": "关", "label": "关 · 直出"},
    "low": {"id": "low", "short": "低", "label": "低 · 快"},
    "medium": {"id": "medium", "short": "中", "label": "中 · 均衡"},
    "high": {"id": "high", "short": "高", "label": "高 · 深度"},
    "xhigh": {"id": "xhigh", "short": "超高", "label": "超高 · 精思"},
    "max": {"id": "max", "short": "最高", "label": "最高 · 深思"},
}

ALLOWED_EFFORT_VALUES = {"", "off", "low", "medium", "high", "xhigh", "max"}

_SUFFIX_RE = re.compile(r"^(.+)-(low|medium|high|xhigh)$", re.IGNORECASE)


def _effort_objs(keys: list[str]) -> list[dict[str, str]]:
    ordered = [k for k in EFFORT_ORDER if k in keys]
    return [dict(EFFORT_META[k]) for k in ordered if k in EFFORT_META]


def _infer_static_efforts(sw_id: str, sw_kind: str, model_id: str) -> tuple[list[str], str]:
    """Return `(configurable_effort_ids, default_effort)` for a single model when no multi-variant suffix group applies."""
    m_low = (model_id or "").strip().lower()
    sid = (sw_id or "").strip().lower()
    kind = (sw_kind or "").strip().lower()

    # 1. Gemini CLI (`gemini --acp`) & generic custom CLI / OpenAI endpoints have no effort tiers unless known
    if sid == "gemini-cli":
        return [], ""

    # 1b. Claude Code (`claude` CLI supports `--effort low|medium|high|xhigh|max` on sonnet/opus)
    if sid == "claude-code" or kind == "claude_code":
        if "haiku" in m_low:
            return [], ""
        return ["low", "medium", "high", "xhigh"], "medium"

    # 1c. Grok Build (`grok` / xAI reasoning models)
    if sid == "grok" or m_low.startswith(("grok-4", "grok-3-mini")):
        return ["low", "medium", "high"], "medium"

    # 1d. Hermes Agent (`hermes` supports `--reasoning low|medium|high`)
    if sid == "hermes":
        return ["low", "medium", "high"], "medium"

    # 2. Codex App-Server (`gpt-5*`, `o1/o3/o4`)
    if sid == "codex" or kind == "codex_app_server" or m_low.startswith(("gpt-5", "o3", "o4")):
        def_eff = "medium" if ("codex" in m_low or m_low in ("gpt-5", "gpt-5.4", "o3")) else "low"
        return ["low", "medium", "high", "xhigh"], def_eff

    # 3. DeepSeek Harness (`dsh` exposes off / low / high / max; standalone `deepseek-chat` has none)
    if sid == "deepseek" or "deepseek" in m_low:
        if m_low == "deepseek-chat":
            return [], ""
        return ["off", "low", "high", "max"], "high"

    # 4. Antigravity (`agy`) / Gemini / Claude bare model IDs (when not suffixed)
    if "orchestrator" in m_low:
        return [], ""
    if m_low.startswith("gpt-oss"):
        return [], "medium"
    if m_low in ("gemini-2.5-flash", "gemini-2.5-flash-lite"):
        return ["low", "medium", "high"], "medium"
    if m_low in ("gemini-2.5-pro", "claude-sonnet-4", "claude-sonnet-4-6", "claude-opus-4-1", "claude-opus-4-6"):
        return ["low", "medium", "high"], "medium"

    return [], ""


def build_software_model_specs(sw: dict[str, Any] | None) -> list[dict[str, Any]]:
    """
    Build normalized model capability entries for a software:
    - Collapses multi-variant suffixed models (e.g. `gemini-2.5-flash-medium` + `gemini-2.5-flash-high`)
      into a single clean model item with exact `efforts` (`['medium', 'high']`) and `variant_map`;
    - Leaves single-variant or zero-effort models with `efforts: []` so the UI never displays fake effort switches!
    """
    if not sw:
        return []
    sw_id = str(sw.get("id") or "")
    sw_kind = str(sw.get("kind") or "")
    raw_enabled = sw.get("enabled_models") or []
    raw_all = sw.get("models") or []
    source_models = [str(m).strip() for m in (raw_enabled if raw_enabled else raw_all) if str(m).strip()]
    if not source_models and sw.get("default_model"):
        source_models = [str(sw["default_model"]).strip()]

    extra_efforts = ((sw.get("extra") or {}).get("model_efforts")) or {}

    # Pass 1: Detect suffixed families across ALL known models of this software
    all_for_family = [str(m).strip() for m in (raw_all or source_models) if str(m).strip()]
    family_variants: dict[str, dict[str, str]] = {}
    for mid in all_for_family:
        m = _SUFFIX_RE.match(mid)
        if m:
            base, eff = m.group(1), m.group(2).lower()
            family_variants.setdefault(base, {})[eff] = mid

    specs: list[dict[str, Any]] = []
    emitted_bases: set[str] = set()

    for mid in source_models:
        m = _SUFFIX_RE.match(mid)
        if m:
            base, eff_s = m.group(1), m.group(2).lower()
            vmap = family_variants.get(base, {})
            # Filter vmap to variants enabled in source_models (unless only 1 enabled)
            enabled_vmap = {k: v for k, v in vmap.items() if v in source_models} or vmap
            if len(enabled_vmap) >= 2:
                if base in emitted_bases:
                    continue
                emitted_bases.add(base)
                eff_keys = [k for k in EFFORT_ORDER if k in enabled_vmap]
                def_eff = "medium" if "medium" in eff_keys else eff_keys[0]
                specs.append(
                    {
                        "id": base,
                        "label": base,
                        "efforts": _effort_objs(eff_keys),
                        "default_effort": def_eff,
                        "variant_map": enabled_vmap,
                        "is_default": any(v == sw.get("default_model") for v in enabled_vmap.values())
                        or base == sw.get("default_model"),
                    }
                )
                continue
            else:
                # Only 1 fixed variant exists (e.g. `gemini-2.5-pro-medium`) -> fixed tier!
                specs.append(
                    {
                        "id": mid,
                        "label": mid,
                        "efforts": [],
                        "default_effort": eff_s,
                        "variant_map": {},
                        "is_default": mid == sw.get("default_model"),
                    }
                )
                continue

        # Non-suffixed model ID: check probed `extra_efforts` first, then static capability table
        probed = extra_efforts.get(mid)
        if isinstance(probed, dict) and isinstance(probed.get("efforts"), list):
            p_effs = [str(x).lower() for x in probed["efforts"] if str(x).lower() in ("off", "low", "medium", "high", "xhigh", "max")]
            # Keep UI concise (at most 4 clean tiers for Codex if ultra/max both exist)
            if len(p_effs) > 4 and "xhigh" in p_effs:
                p_effs = [x for x in p_effs if x in ("low", "medium", "high", "xhigh")]
            eff_keys = p_effs if len(p_effs) >= 2 else []
            def_eff = str(probed.get("default") or "").lower()
            if eff_keys and def_eff not in eff_keys:
                def_eff = "medium" if "medium" in eff_keys else eff_keys[0]
        else:
            eff_keys, def_eff = _infer_static_efforts(sw_id, sw_kind, mid)

        specs.append(
            {
                "id": mid,
                "label": mid,
                "efforts": _effort_objs(eff_keys) if len(eff_keys) >= 2 else [],
                "default_effort": def_eff,
                "variant_map": {},
                "is_default": mid == sw.get("default_model"),
            }
        )

    return specs


def enrich_software_with_model_specs(sw: dict[str, Any]) -> dict[str, Any]:
    out = dict(sw)
    out["model_specs"] = build_software_model_specs(sw)
    return out


def resolve_member_model_and_effort(
    sw: dict[str, Any] | None, requested_model: str, requested_effort: str
) -> tuple[str, str]:
    """Normalize `(model, effort)` against the software's real model capability table."""
    req_m = (requested_model or "").strip()
    req_e = (requested_effort or "").strip().lower()
    if not sw:
        return req_m, (req_e if req_e in ALLOWED_EFFORT_VALUES else "medium")

    specs = build_software_model_specs(sw)
    if not specs:
        def_m = str(sw.get("default_model") or req_m)
        return req_m or def_m, (req_e if req_e in ALLOWED_EFFORT_VALUES else "")

    matched_spec: dict[str, Any] | None = None
    inferred_variant_eff = ""
    for sp in specs:
        if sp["id"] == req_m:
            matched_spec = sp
            break
        vmap = sp.get("variant_map") or {}
        for ek, full_vid in vmap.items():
            if full_vid == req_m:
                matched_spec = sp
                inferred_variant_eff = ek
                break
        if matched_spec:
            break

    if not matched_spec:
        matched_spec = next((sp for sp in specs if sp.get("is_default")), specs[0])

    eff_ids = [e["id"] for e in (matched_spec.get("efforts") or [])]
    if not eff_ids:
        final_eff = matched_spec.get("default_effort") or ""
        final_m = req_m if (req_m and req_m in (sw.get("models") or [matched_spec["id"]])) else matched_spec["id"]
        return final_m, final_eff

    chosen_eff = req_e if req_e in eff_ids else (inferred_variant_eff if inferred_variant_eff in eff_ids else matched_spec.get("default_effort") or eff_ids[0])
    vmap = matched_spec.get("variant_map") or {}
    final_model = vmap.get(chosen_eff) or matched_spec["id"]
    return final_model, chosen_eff
