"""Zero-Token Periodic External Model Evaluation & Specs Syncer (`S15-v0.2` Batch 2).

Fetches objective specs and benchmark snapshots strictly from open structured feeds:
- `models.dev` (`https://models.dev/api.json`) — open context window, pricing, modalities, reasoning capabilities;
- `OpenRouter` (`https://openrouter.ai/api/v1/models`) — live model catalog, context length, pricing, modalities;
- `LiteLLM` (`model_prices_and_context_window.json`) — open-source MIT backup spec catalog;
- `Artificial Analysis` (`/api/v2/data/llms/models`) — optional, invoked only if user saved a personal API key;
- Local bundled baseline (`unitable/data/model_eval_baseline.json`) — offline fallback ensuring zero crashes.

Never touches user prompt files, custom overrides, or per-task user preferences.
"""

from __future__ import annotations

import json
import pathlib
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from .db import UniTableDB, now_iso
from .model_profiles import BUILTIN_MODEL_PROFILES, canonicalize_model_id, classify_model_family
from .runtime_paths import get_package_data_dir

BASELINE_PATH = get_package_data_dir() / "model_eval_baseline.json"

DEFAULT_SOURCE_URLS: dict[str, str] = {
    "models_dev": "https://models.dev/api.json",
    "openrouter": "https://openrouter.ai/api/v1/models",
    "litellm": "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json",
    "artificial_analysis": "https://artificialanalysis.ai/api/v2/data/llms/models",
}


def _format_context_window(n: Any) -> str:
    try:
        val = int(float(n))
    except Exception:
        return ""
    if val <= 0:
        return ""
    if val >= 1_000_000:
        m = val / 1_000_000
        return f"{int(m)}M" if abs(m - int(m)) < 0.05 else f"{m:.1f}M"
    if val >= 1_000:
        return f"{round(val / 1000)}K"
    return str(val)


def _format_price_pair(in_per_m: float | None, out_per_m: float | None, speed_tps: float | None = None) -> tuple[str, str]:
    parts_zh: list[str] = []
    parts_en: list[str] = []
    if speed_tps is not None and speed_tps > 0:
        parts_zh.append(f"约 {round(speed_tps)} Token/秒")
        parts_en.append(f"~{round(speed_tps)} tok/s")
    if in_per_m is not None and out_per_m is not None and (in_per_m > 0 or out_per_m > 0):
        parts_zh.append(f"输入 ${in_per_m:.2f} / 输出 ${out_per_m:.2f} 每百万 Token")
        parts_en.append(f"${in_per_m:.2f} in / ${out_per_m:.2f} out per 1M")
    elif in_per_m == 0 and out_per_m == 0:
        parts_zh.append("免费或开源自托管")
        parts_en.append("Free / open-weight")
    return " · ".join(parts_zh), " · ".join(parts_en)


def _score_from_pct(pct: Any) -> int | None:
    """Map a 0..100 benchmark score onto our clean 1..5 tier scale."""
    try:
        v = float(pct)
    except Exception:
        return None
    if v <= 1.0 and v > 0:
        v *= 100.0
    if v >= 72:
        return 5
    if v >= 56:
        return 4
    if v >= 40:
        return 3
    if v >= 24:
        return 2
    return 1


def _http_fetch_json(url: str, *, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "UniTable/5.0 (model-eval-sync)", "Accept": "application/json", **(headers or {})},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw)


def _parse_models_dev(payload: Any) -> dict[str, dict[str, Any]]:
    """Parse `models.dev/api.json` (`{provider_id: {models: {model_id: {...}}}}`)."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(payload, dict):
        return out
    for _prov_id, prov_obj in payload.items():
        if not isinstance(prov_obj, dict):
            continue
        models_dict = prov_obj.get("models")
        if not isinstance(models_dict, dict):
            continue
        for raw_mid, m in models_dict.items():
            if not isinstance(m, dict):
                continue
            cid = canonicalize_model_id(str(m.get("id") or raw_mid))
            if not cid:
                continue
            limit = m.get("limit") if isinstance(m.get("limit"), dict) else {}
            cost = m.get("cost") if isinstance(m.get("cost"), dict) else {}
            mods = m.get("modalities") if isinstance(m.get("modalities"), dict) else {}
            in_mods = [str(x).lower() for x in (mods.get("input") or [])] if isinstance(mods.get("input"), list) else []
            ctx = _format_context_window(limit.get("context"))
            in_p = float(cost["input"]) if isinstance(cost.get("input"), (int, float)) else None
            out_p = float(cost["output"]) if isinstance(cost.get("output"), (int, float)) else None
            sc_zh, sc_en = _format_price_pair(in_p, out_p)
            specs: dict[str, Any] = {}
            if ctx:
                specs["context_window"] = ctx
            if in_mods:
                specs["multimodal"] = ("image" in in_mods or "video" in in_mods)
            if sc_zh:
                specs["speed_cost_zh"] = sc_zh
                specs["speed_cost_en"] = sc_en
            out[cid] = {
                "display_name": str(m.get("name") or cid),
                "specs": specs,
                "scores": {},
                "source_label": "models.dev",
            }
    return out


def _parse_openrouter(payload: Any) -> dict[str, dict[str, Any]]:
    """Parse OpenRouter `/api/v1/models` (`{data: [{id, name, context_length, pricing, architecture}]}`)."""
    out: dict[str, dict[str, Any]] = {}
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return out
    for m in items:
        if not isinstance(m, dict):
            continue
        cid = canonicalize_model_id(str(m.get("id") or ""))
        if not cid:
            continue
        ctx = _format_context_window(m.get("context_length"))
        pricing = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
        in_p: float | None = None
        out_p: float | None = None
        try:
            if pricing.get("prompt") is not None:
                in_p = float(pricing["prompt"]) * 1_000_000
            if pricing.get("completion") is not None:
                out_p = float(pricing["completion"]) * 1_000_000
        except Exception:
            pass
        arch = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
        in_mods = [str(x).lower() for x in (arch.get("input_modalities") or [])] if isinstance(arch.get("input_modalities"), list) else []
        mod_str = str(arch.get("modality") or "").lower()
        is_mm = ("image" in in_mods) or ("image" in mod_str)
        sc_zh, sc_en = _format_price_pair(in_p, out_p)
        specs: dict[str, Any] = {}
        if ctx:
            specs["context_window"] = ctx
        if in_mods or mod_str:
            specs["multimodal"] = is_mm
        if sc_zh:
            specs["speed_cost_zh"] = sc_zh
            specs["speed_cost_en"] = sc_en
        out[cid] = {
            "display_name": str(m.get("name") or cid).split(": ", 1)[-1],
            "specs": specs,
            "scores": {},
            "source_label": "OpenRouter",
        }
    return out


def _parse_litellm(payload: Any) -> dict[str, dict[str, Any]]:
    """Parse LiteLLM `model_prices_and_context_window.json`."""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(payload, dict):
        return out
    for raw_mid, m in payload.items():
        if raw_mid == "sample_spec" or not isinstance(m, dict):
            continue
        cid = canonicalize_model_id(str(raw_mid))
        if not cid:
            continue
        ctx = _format_context_window(m.get("max_input_tokens") or m.get("max_tokens"))
        in_p: float | None = None
        out_p: float | None = None
        try:
            if m.get("input_cost_per_token") is not None:
                in_p = float(m["input_cost_per_token"]) * 1_000_000
            if m.get("output_cost_per_token") is not None:
                out_p = float(m["output_cost_per_token"]) * 1_000_000
        except Exception:
            pass
        sc_zh, sc_en = _format_price_pair(in_p, out_p)
        specs: dict[str, Any] = {}
        if ctx:
            specs["context_window"] = ctx
        if "supports_vision" in m:
            specs["multimodal"] = bool(m.get("supports_vision"))
        if sc_zh:
            specs["speed_cost_zh"] = sc_zh
            specs["speed_cost_en"] = sc_en
        out[cid] = {
            "display_name": cid,
            "specs": specs,
            "scores": {},
            "source_label": "LiteLLM",
        }
    return out


def _parse_artificial_analysis(payload: Any) -> dict[str, dict[str, Any]]:
    """Parse Artificial Analysis `/api/v2/data/llms/models` response."""
    out: dict[str, dict[str, Any]] = {}
    items = payload.get("data") if isinstance(payload, dict) else (payload if isinstance(payload, list) else None)
    if not isinstance(items, list):
        return out
    for m in items:
        if not isinstance(m, dict):
            continue
        cid = canonicalize_model_id(str(m.get("slug") or m.get("id") or m.get("name") or ""))
        if not cid:
            continue
        ev = m.get("evaluations") if isinstance(m.get("evaluations"), dict) else {}
        pr = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
        tps = m.get("median_output_tokens_per_second")
        in_p = pr.get("price_1m_input_tokens")
        out_p = pr.get("price_1m_output_tokens")
        sc_zh, sc_en = _format_price_pair(
            float(in_p) if isinstance(in_p, (int, float)) else None,
            float(out_p) if isinstance(out_p, (int, float)) else None,
            float(tps) if isinstance(tps, (int, float)) else None,
        )
        scores: dict[str, int] = {}
        raw_metrics: dict[str, Any] = {}
        coding_v = ev.get("artificial_analysis_coding_index") or ev.get("livecodebench")
        if coding_v is not None:
            raw_metrics["aa_coding"] = coding_v
            s_c = _score_from_pct(coding_v)
            if s_c:
                scores["coding_exec"] = s_c
        intel_v = ev.get("artificial_analysis_intelligence_index") or ev.get("gpqa")
        if intel_v is not None:
            raw_metrics["aa_intelligence"] = intel_v
            s_r = _score_from_pct(intel_v)
            if s_r:
                scores["reasoning_plan"] = s_r
        if_v = ev.get("ifbench") or ev.get("ifeval")
        if if_v is not None:
            raw_metrics["ifbench"] = if_v
            s_if = _score_from_pct(if_v)
            if s_if:
                scores["instruction_stability"] = s_if
        specs: dict[str, Any] = {}
        if sc_zh:
            specs["speed_cost_zh"] = sc_zh
            specs["speed_cost_en"] = sc_en
        omni = ev.get("omniscience_index") or ev.get("aa_omniscience")
        if isinstance(omni, (int, float)):
            raw_metrics["aa_omniscience"] = omni
            if omni >= 55:
                specs["hallucination_zh"] = f"低编造风险（AA-Omniscience {omni:.1f}）"
                specs["hallucination_en"] = f"Low hallucination risk (AA-Omniscience {omni:.1f})"
            elif omni >= 35:
                specs["hallucination_zh"] = f"中等编造风险（AA-Omniscience {omni:.1f}）"
                specs["hallucination_en"] = f"Medium hallucination risk (AA-Omniscience {omni:.1f})"
            else:
                specs["hallucination_zh"] = f"偏高编造风险（AA-Omniscience {omni:.1f}，务必核对原文）"
                specs["hallucination_en"] = f"Higher hallucination risk (AA-Omniscience {omni:.1f})"
        out[cid] = {
            "display_name": str(m.get("name") or cid),
            "specs": specs,
            "scores": scores,
            "raw_metrics": raw_metrics,
            "source_label": "Artificial Analysis",
        }
    return out


def load_offline_eval_baseline() -> dict[str, dict[str, Any]]:
    """Load bundled offline baseline snapshot from `unitable/data/model_eval_baseline.json`."""
    if not BASELINE_PATH.exists():
        return {}
    try:
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        out: dict[str, dict[str, Any]] = {}
        for item in data.get("models") or []:
            cid = canonicalize_model_id(str(item.get("canonical_model_id") or ""))
            if cid:
                out[cid] = item
        return out
    except Exception:
        return {}


def is_eval_sync_due(settings: dict[str, Any], now_ts: float | None = None) -> bool:
    """Return True if periodic zero-Token objective sync is enabled and elapsed >= configured days."""
    if not bool(settings.get("model_eval_auto_sync", True)):
        return False
    days = max(1, int(settings.get("model_eval_sync_days") or 7))
    last_ts = float(settings.get("model_eval_last_sync_ts") or 0)
    cur = now_ts if now_ts is not None else time.time()
    if last_ts <= 0:
        return True
    return (cur - last_ts) >= (days * 86400.0)


def sync_model_eval_snapshots(
    db: UniTableDB,
    *,
    fetcher: Callable[[str, dict[str, str] | None, float], Any] | None = None,
    urls: dict[str, str] | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Run zero-Token multi-source objective spec & benchmark sync into `model_eval_snapshots`.

    Only updates models relevant to the user's local softwares + built-in catalog so DB stays lean.
    Never modifies user custom prompts, section toggles, or per-task user preferences.
    """
    fetch_fn = fetcher or (lambda u, hdrs, to: _http_fetch_json(u, headers=hdrs, timeout=to))
    src_urls = dict(DEFAULT_SOURCE_URLS)
    if urls:
        src_urls.update(urls)
    settings = db.get_settings()
    aa_key = str(settings.get("artificial_analysis_api_key") or "").strip()

    # Determine target model set: local discovered models + built-in catalog models
    target_ids: set[str] = set(BUILTIN_MODEL_PROFILES.keys())
    for sw in db.list_softwares():
        for raw_m in list(sw.get("enabled_models") or []) + list(sw.get("models") or []):
            cid = canonicalize_model_id(str(raw_m))
            if cid:
                target_ids.add(cid)

    source_results: list[dict[str, Any]] = []
    merged_by_model: dict[str, dict[str, Any]] = {}

    def _merge_source(parsed: dict[str, dict[str, Any]], source_name: str) -> int:
        matched = 0
        for cid, entry in parsed.items():
            if cid not in target_ids:
                continue
            matched += 1
            cur = merged_by_model.setdefault(
                cid,
                {
                    "canonical_model_id": cid,
                    "display_name": entry.get("display_name") or cid,
                    "family_id": classify_model_family(cid),
                    "specs": {},
                    "scores": {},
                    "sources": [],
                    "raw_metrics": {},
                },
            )
            if entry.get("display_name") and (cur["display_name"] == cid):
                cur["display_name"] = entry["display_name"]
            for k, v in (entry.get("specs") or {}).items():
                if v not in (None, ""):
                    cur["specs"][k] = v
            for k, v in (entry.get("scores") or {}).items():
                if isinstance(v, (int, float)) and 1 <= int(v) <= 5:
                    cur["scores"][k] = int(v)
            for k, v in (entry.get("raw_metrics") or {}).items():
                cur["raw_metrics"][k] = v
            lbl = str(entry.get("source_label") or source_name)
            if lbl not in cur["sources"]:
                cur["sources"].append(lbl)
        return matched

    remote_plan: list[tuple[str, str, Callable[[Any], dict[str, dict[str, Any]]], dict[str, str] | None]] = [
        ("models.dev", src_urls["models_dev"], _parse_models_dev, None),
        ("OpenRouter", src_urls["openrouter"], _parse_openrouter, None),
        ("LiteLLM", src_urls["litellm"], _parse_litellm, None),
    ]
    if aa_key:
        remote_plan.append(
            ("Artificial Analysis", src_urls["artificial_analysis"], _parse_artificial_analysis, {"x-api-key": aa_key})
        )
    else:
        source_results.append({"source": "Artificial Analysis", "status": "skipped", "matched": 0, "detail": "未填写个人密钥（可选）"})

    remote_ok_count = 0
    for s_name, s_url, parser, hdrs in remote_plan:
        try:
            payload = fetch_fn(s_url, hdrs, timeout)
            cnt = _merge_source(parser(payload), s_name)
            remote_ok_count += 1
            source_results.append({"source": s_name, "status": "ok", "matched": cnt, "detail": f"匹配 {cnt} 个模型"})
        except Exception as exc:
            source_results.append({"source": s_name, "status": "error", "matched": 0, "detail": str(exc)[:120]})

    # Apply offline bundled baseline to fill missing scores/specs cleanly without clobbering fresh remote data
    offline_base = load_offline_eval_baseline()
    baseline_used = 0
    existing_snaps = db.list_model_eval_snapshots()
    for cid, b_item in offline_base.items():
        if cid not in target_ids:
            continue
        if cid not in merged_by_model and cid not in existing_snaps:
            merged_by_model[cid] = {
                "canonical_model_id": cid,
                "display_name": b_item.get("display_name") or cid,
                "family_id": b_item.get("family_id") or classify_model_family(cid),
                "specs": dict(b_item.get("specs") or {}),
                "scores": dict(b_item.get("scores") or {}),
                "sources": list((b_item.get("sources_meta") or {}).get("sources") or ["离线基线快照"]),
                "raw_metrics": {},
            }
            baseline_used += 1
        elif cid in merged_by_model:
            # Fill only missing dimensions from bundled baseline
            cur = merged_by_model[cid]
            for k, v in (b_item.get("specs") or {}).items():
                cur["specs"].setdefault(k, v)
            for k, v in (b_item.get("scores") or {}).items():
                cur["scores"].setdefault(k, v)
            for src_lbl in (b_item.get("sources_meta") or {}).get("sources") or []:
                if src_lbl not in cur["sources"]:
                    cur["sources"].append(src_lbl)

    synced_at = now_iso()
    updated_models: list[str] = []
    for cid, rec in merged_by_model.items():
        # Preserve prior snapshot scores if remote source only returned specs (e.g. models.dev / OpenRouter)
        prev = existing_snaps.get(cid) or {}
        final_scores = dict(prev.get("scores") or {})
        final_scores.update(rec.get("scores") or {})
        final_specs = dict(prev.get("specs") or {})
        final_specs.update(rec.get("specs") or {})
        db.upsert_model_eval_snapshot(
            {
                "canonical_model_id": cid,
                "display_name": rec["display_name"],
                "family_id": rec["family_id"],
                "specs": final_specs,
                "scores": final_scores,
                "sources_meta": {"sources": rec["sources"], "raw_metrics": rec.get("raw_metrics") or {}},
                "synced_at": synced_at,
            }
        )
        updated_models.append(cid)

    summary = {
        "ok": True,
        "synced_at": synced_at,
        "remote_ok_sources": remote_ok_count,
        "updated_count": len(updated_models),
        "updated_models": sorted(updated_models),
        "baseline_fallback_used": baseline_used,
        "sources": source_results,
    }
    db.set_setting("model_eval_last_sync_at", synced_at)
    db.set_setting("model_eval_last_sync_ts", time.time())
    db.set_setting("model_eval_last_sync_summary", summary)
    return summary
