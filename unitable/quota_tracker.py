"""Unified Official Account Quota & Reset Window Tracker (`Phase 1`).

Normalizes quota/rate-limit/balance data across supported AI softwares and APIs
using official documented channels only (no OS keychain scraping, no browser
cookie extraction, no manual user-typed recovery times):
- Codex (`codex app-server`): `account/rateLimits/read` & `account/rateLimits/updated`
- Antigravity (`agy`): `agy usage --json` (multi-pool 5h & weekly limits)
- Claude Code (`claude`): stream-json `rate_limit_event` / `rate_limits` & error reset hints
- DeepSeek API / OpenRouter: official balance/key endpoints
- OpenAI / Anthropic / compatible APIs: standard HTTP rate-limit & retry-after headers
- Unsupported softwares: cleanly reported as `supported: False` (`quota_kind: "unsupported"`)
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_RESERVE_FLOOR_PCT = 15
MIN_RESERVE_FLOOR_PCT = 0
MAX_RESERVE_FLOOR_PCT = 50
LOW_QUOTA_THRESHOLD_PCT = 25

_ISO_TS_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)\b"
)
_REL_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(days?|d|hours?|hrs?|hr|h|minutes?|mins?|min|m|seconds?|secs?|sec|s|天|小时|分钟|分|秒)\b",
    re.IGNORECASE,
)
_CLOCK_RESET_RE = re.compile(
    r"(?:resets?\s*(?:at|@)?|恢复时间[：:]?\s*|于\s*)(\d{1,2}):(\d{2})(?:\s*(am|pm))?",
    re.IGNORECASE,
)
_LIMIT_ERR_HINTS = (
    "429",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "usage limit",
    "quota",
    "resource_exhausted",
    "resource exhausted",
    "limit reached",
    "too many requests",
    "weekly limit",
    "5-hour",
    "five hour",
    "额度",
    "限流",
    "上限",
)


def clamp_reserve_floor_pct(val: Any) -> int:
    try:
        n = int(round(float(val)))
    except Exception:
        n = DEFAULT_RESERVE_FLOOR_PCT
    return max(MIN_RESERVE_FLOOR_PCT, min(MAX_RESERVE_FLOOR_PCT, n))


def parse_timestamp(raw: Any, *, now_ts: float | None = None) -> float | None:
    """Parse Unix seconds/ms, ISO-8601 string, or relative duration into a Unix timestamp (seconds)."""
    now = float(now_ts if now_ts is not None else time.time())
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
        if v <= 0:
            return None
        if v > 1e12:
            v = v / 1000.0
        # Small positive numeric values (e.g. Retry-After seconds)
        if v < 1e8:
            return round(now + v, 2)
        return round(v, 2)

    s = str(raw).strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return parse_timestamp(float(s), now_ts=now)

    # ISO-8601
    iso_cand = s
    m_iso = _ISO_TS_RE.search(s)
    if m_iso:
        iso_cand = m_iso.group(1)
    try:
        norm = iso_cand.replace(" ", "T")
        if norm.endswith("Z") or norm.endswith("z"):
            norm = norm[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.datetime.now().astimezone().tzinfo)
        return round(dt.timestamp(), 2)
    except Exception:
        pass

    # Relative duration like "4h 6m", "1 day, 9 hours", "2m30s"
    total_sec = 0.0
    matched_any = False
    for num_s, unit_s in _REL_UNIT_RE.findall(s):
        matched_any = True
        amt = float(num_s)
        u = unit_s.lower()
        if u in ("d", "day", "days", "天"):
            total_sec += amt * 86400.0
        elif u in ("h", "hr", "hrs", "hour", "hours", "小时"):
            total_sec += amt * 3600.0
        elif u in ("m", "min", "mins", "minute", "minutes", "分钟", "分"):
            total_sec += amt * 60.0
        elif u in ("s", "sec", "secs", "second", "seconds", "秒"):
            total_sec += amt
    if matched_any and total_sec > 0:
        return round(now + total_sec, 2)

    # Local clock time like "resets at 16:30" or "resets at 4:30pm"
    m_clk = _CLOCK_RESET_RE.search(s)
    if m_clk:
        hh = int(m_clk.group(1))
        mm = int(m_clk.group(2))
        ampm = (m_clk.group(3) or "").lower()
        if ampm == "pm" and hh < 12:
            hh += 12
        elif ampm == "am" and hh == 12:
            hh = 0
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            local_now = datetime.datetime.fromtimestamp(now).astimezone()
            cand = local_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if cand.timestamp() <= now - 60:
                cand = cand + datetime.timedelta(days=1)
            return round(cand.timestamp(), 2)

    return None


def _pct_from_remaining_fraction(frac: Any) -> int | None:
    if frac is None or isinstance(frac, bool):
        return None
    try:
        v = float(frac)
    except Exception:
        return None
    if v <= 1.0:
        v = v * 100.0
    return max(0, min(100, int(round(v))))


def _pct_from_used(used_val: Any) -> int | None:
    if used_val is None or isinstance(used_val, bool):
        return None
    try:
        v = float(used_val)
    except Exception:
        return None
    # Handle 0..1 ratio vs 0..100 percentage
    if 0.0 < v <= 1.0:
        # Caller might pass 0.65 (65% used) or 1.0 (100% used) from OAuth/header utilization
        v = v * 100.0
    return max(0, min(100, int(round(100.0 - v))))


def _pct_from_used_percent(used_pct: Any) -> int | None:
    if used_pct is None or isinstance(used_pct, bool):
        return None
    try:
        v = float(used_pct)
    except Exception:
        return None
    return max(0, min(100, int(round(100.0 - v))))


def _classify_5h_window_status(
    *,
    rem_5h: int | None,
    resets_5h_at: float | None,
    disabled_5h: bool = False,
    rem_7d: int | None = None,
    resets_7d_at: float | None = None,
    now_ts: float,
) -> tuple[str, bool | None]:
    """Return `(window_5h_status, five_hour_recovered)`."""
    weekly_exhausted = rem_7d is not None and rem_7d <= 0 and (resets_7d_at is None or resets_7d_at > now_ts)
    if disabled_5h and weekly_exhausted:
        return "blocked_by_weekly", False
    if rem_5h is None:
        if resets_5h_at is not None:
            if now_ts >= resets_5h_at:
                return "recovered", True
            return "exhausted", False
        return "unknown", None
    if resets_5h_at is not None and now_ts >= resets_5h_at:
        if weekly_exhausted:
            return "blocked_by_weekly", False
        return "recovered", True
    if rem_5h <= 0:
        return "exhausted", False
    if rem_5h >= 100:
        return "recovered", True
    return "active", False


def evaluate_quota_view(raw_quota: dict[str, Any] | None, *, now_ts: float | None = None) -> dict[str, Any]:
    """Return a clean, time-evaluated normalized quota view safe for API responses and scheduling."""
    now = float(now_ts if now_ts is not None else time.time())
    q = dict(raw_quota) if isinstance(raw_quota, dict) else {}
    reserve_floor = clamp_reserve_floor_pct(q.get("reserve_floor_pct", DEFAULT_RESERVE_FLOOR_PCT))

    supported = bool(q.get("supported"))
    if not supported:
        return {
            "supported": False,
            "quota_kind": str(q.get("quota_kind") or "unsupported"),
            "source": str(q.get("source") or "unsupported"),
            "state": "unknown",
            "checked_at": q.get("checked_at"),
            "reserve_floor_pct": reserve_floor,
            "last_limit_error": str(q.get("last_limit_error") or ""),
        }

    quota_kind = str(q.get("quota_kind") or "").strip()
    if not quota_kind:
        if q.get("balance") or q.get("balance_text"):
            quota_kind = "wallet_balance"
        elif q.get("rate_limit") and q.get("remaining_5h_pct") is None and q.get("remaining_7d_pct") is None:
            quota_kind = "rpm_header"
        else:
            quota_kind = "window_pct"

    source = str(q.get("source") or ("official_rpc" if quota_kind == "window_pct" else "header_observed"))
    checked_at = q.get("checked_at")

    if quota_kind == "wallet_balance":
        bal = dict(q.get("balance") or {})
        amt_txt = str(bal.get("amount_text") or q.get("balance_text") or "").strip()
        is_avail = bal.get("is_available")
        state = "exhausted" if is_avail is False else "available"
        return {
            "supported": True,
            "quota_kind": "wallet_balance",
            "source": source,
            "state": state,
            "checked_at": checked_at,
            "balance": bal,
            "balance_text": amt_txt,
            "reserve_floor_pct": reserve_floor,
            "last_limit_error": str(q.get("last_limit_error") or ""),
        }

    if quota_kind == "rpm_header":
        rl = dict(q.get("rate_limit") or {})
        req_rem = rl.get("requests_remaining")
        tok_rem = rl.get("tokens_remaining")
        req_rst = parse_timestamp(rl.get("requests_reset_at"), now_ts=now)
        tok_rst = parse_timestamp(rl.get("tokens_reset_at"), now_ts=now)
        retry_rst = parse_timestamp(rl.get("retry_after_at") or q.get("next_reset_at"), now_ts=now)
        next_rst = None
        for cand in (retry_rst, req_rst, tok_rst):
            if cand is not None and cand > now:
                next_rst = cand if next_rst is None else min(next_rst, cand)
        exhausted = (
            (retry_rst is not None and retry_rst > now)
            or (req_rem is not None and int(req_rem) <= 0 and (req_rst is None or req_rst > now))
            or (tok_rem is not None and int(tok_rem) <= 0 and (tok_rst is None or tok_rst > now))
        )
        state = "exhausted" if exhausted else "available"
        return {
            "supported": True,
            "quota_kind": "rpm_header",
            "source": source,
            "state": state,
            "checked_at": checked_at,
            "rate_limit": rl,
            "next_reset_at": next_rst,
            "seconds_until_reset": max(0, int(round(next_rst - now))) if next_rst is not None else None,
            "reserve_floor_pct": reserve_floor,
            "last_limit_error": str(q.get("last_limit_error") or ""),
        }

    # `window_pct`: evaluate pools (if multi-pool like Antigravity) and top-level 5h/7d windows
    raw_pools = q.get("pools") if isinstance(q.get("pools"), list) else []
    eval_pools: list[dict[str, Any]] = []
    for p in raw_pools:
        if not isinstance(p, dict):
            continue
        p_r5 = p.get("remaining_5h_pct")
        p_r7 = p.get("remaining_7d_pct")
        p_t5 = parse_timestamp(p.get("resets_5h_at"), now_ts=now)
        p_t7 = parse_timestamp(p.get("resets_7d_at"), now_ts=now)
        p_dis5 = bool(p.get("five_hour_disabled"))
        eff_r5 = 100 if (p_t5 is not None and now >= p_t5 and not p_dis5) else (int(p_r5) if p_r5 is not None else None)
        eff_r7 = 100 if (p_t7 is not None and now >= p_t7) else (int(p_r7) if p_r7 is not None else None)
        if p_t7 is not None and now >= p_t7 and p_dis5:
            p_dis5 = False
            if eff_r5 is None:
                eff_r5 = 100
        w5_st, rec_5h = _classify_5h_window_status(
            rem_5h=eff_r5,
            resets_5h_at=p_t5,
            disabled_5h=p_dis5,
            rem_7d=eff_r7,
            resets_7d_at=p_t7,
            now_ts=now,
        )
        eff_vals = [x for x in (None if p_dis5 else eff_r5, eff_r7) if x is not None]
        p_min = min(eff_vals) if eff_vals else (eff_r5 if eff_r5 is not None else eff_r7)
        if p_min is not None and p_min <= 0:
            p_state = "exhausted"
        elif p_min is not None and p_min <= LOW_QUOTA_THRESHOLD_PCT:
            p_state = "low"
        elif p_min is not None:
            p_state = "available"
        else:
            p_state = "unknown"
        p_next_rst = None
        if w5_st == "blocked_by_weekly" and p_t7 is not None and p_t7 > now:
            p_next_rst = p_t7
        elif p_state == "exhausted":
            cands = [t for t in (p_t5 if (eff_r5 is not None and eff_r5 <= 0) else None, p_t7 if (eff_r7 is not None and eff_r7 <= 0) else None) if t is not None and t > now]
            p_next_rst = max(cands) if cands else None
        elif p_t5 is not None and p_t5 > now:
            p_next_rst = p_t5
        elif p_t7 is not None and p_t7 > now:
            p_next_rst = p_t7

        eval_pools.append(
            {
                "name": str(p.get("name") or ""),
                "models_desc": str(p.get("models_desc") or ""),
                "remaining_5h_pct": eff_r5,
                "remaining_7d_pct": eff_r7,
                "resets_5h_at": p_t5,
                "resets_7d_at": p_t7,
                "five_hour_disabled": p_dis5,
                "five_hour_recovered": rec_5h,
                "window_5h_status": w5_st,
                "min_remaining_pct": p_min,
                "state": p_state,
                "next_reset_at": p_next_rst,
                "seconds_until_reset": max(0, int(round(p_next_rst - now))) if p_next_rst is not None else None,
            }
        )

    if eval_pools:
        active_5h = [p for p in eval_pools if not p["five_hour_disabled"] and p["remaining_5h_pct"] is not None]
        if active_5h:
            rem_5h = min(p["remaining_5h_pct"] for p in active_5h)
            t5_cands = [p["resets_5h_at"] for p in active_5h if p["resets_5h_at"] is not None and p["resets_5h_at"] > now]
            resets_5h_at = min(t5_cands) if t5_cands else next((p["resets_5h_at"] for p in active_5h if p["resets_5h_at"] is not None), None)
            dis_5h = False
        else:
            rem_5h = 0 if any(p["five_hour_disabled"] for p in eval_pools) else None
            resets_5h_at = None
            dis_5h = all(p["five_hour_disabled"] for p in eval_pools)

        r7_vals = [p["remaining_7d_pct"] for p in eval_pools if p["remaining_7d_pct"] is not None]
        rem_7d = min(r7_vals) if r7_vals else None
        t7_cands = [p["resets_7d_at"] for p in eval_pools if p["resets_7d_at"] is not None and p["resets_7d_at"] > now]
        resets_7d_at = min(t7_cands) if t7_cands else next((p["resets_7d_at"] for p in eval_pools if p["resets_7d_at"] is not None), None)

        all_exhausted = all(p["state"] == "exhausted" for p in eval_pools)
        some_exhausted = any(p["state"] == "exhausted" for p in eval_pools)
        if all_exhausted:
            state = "exhausted"
        elif some_exhausted:
            state = "partial_exhausted"
        elif any(p["state"] == "low" for p in eval_pools):
            state = "low"
        else:
            state = "available"

        avail_mins = [p["min_remaining_pct"] for p in eval_pools if p["min_remaining_pct"] is not None and p["state"] != "exhausted"]
        all_mins = [p["min_remaining_pct"] for p in eval_pools if p["min_remaining_pct"] is not None]
        min_rem = min(all_mins) if all_exhausted else (min(avail_mins) if avail_mins else (min(all_mins) if all_mins else None))

        w5_status, rec_5h = _classify_5h_window_status(
            rem_5h=rem_5h,
            resets_5h_at=resets_5h_at,
            disabled_5h=dis_5h,
            rem_7d=rem_7d if all_exhausted else None,
            resets_7d_at=resets_7d_at,
            now_ts=now,
        )
        next_rst_cands = [p["next_reset_at"] for p in eval_pools if p["next_reset_at"] is not None and p["next_reset_at"] > now]
        next_reset_at = min(next_rst_cands) if next_rst_cands else None
    else:
        raw_r5 = q.get("remaining_5h_pct")
        raw_r7 = q.get("remaining_7d_pct")
        resets_5h_at = parse_timestamp(q.get("resets_5h_at"), now_ts=now)
        resets_7d_at = parse_timestamp(q.get("resets_7d_at"), now_ts=now)
        dis_5h = bool(q.get("five_hour_disabled"))

        rem_5h = int(raw_r5) if raw_r5 is not None else None
        rem_7d = int(raw_r7) if raw_r7 is not None else None

        # Time-based recovery check: if reset timestamp has passed, reflect recovered window!
        if resets_5h_at is not None and now >= resets_5h_at and not dis_5h:
            rem_5h = 100
        if resets_7d_at is not None and now >= resets_7d_at:
            rem_7d = 100
            if dis_5h:
                dis_5h = False
                if rem_5h is None:
                    rem_5h = 100

        w5_status, rec_5h = _classify_5h_window_status(
            rem_5h=rem_5h,
            resets_5h_at=resets_5h_at,
            disabled_5h=dis_5h,
            rem_7d=rem_7d,
            resets_7d_at=resets_7d_at,
            now_ts=now,
        )
        eff_vals = [x for x in (rem_5h, rem_7d) if x is not None]
        min_rem = min(eff_vals) if eff_vals else None
        if w5_status in ("exhausted", "blocked_by_weekly") or (min_rem is not None and min_rem <= 0):
            state = "exhausted"
        elif min_rem is not None and min_rem <= LOW_QUOTA_THRESHOLD_PCT:
            state = "low"
        elif min_rem is not None or w5_status == "recovered":
            state = "available"
        else:
            state = str(q.get("state") or "unknown")

        next_reset_at = None
        if state == "exhausted":
            cands = []
            if resets_5h_at is not None and resets_5h_at > now and (rem_5h is None or rem_5h <= 0):
                cands.append(resets_5h_at)
            if resets_7d_at is not None and resets_7d_at > now and (rem_7d is not None and rem_7d <= 0):
                cands.append(resets_7d_at)
            next_reset_at = max(cands) if cands else (resets_5h_at if (resets_5h_at and resets_5h_at > now) else None)
        elif resets_5h_at is not None and resets_5h_at > now:
            next_reset_at = resets_5h_at
        elif resets_7d_at is not None and resets_7d_at > now:
            next_reset_at = resets_7d_at

    return {
        "supported": True,
        "quota_kind": "window_pct",
        "source": source,
        "state": state,
        "checked_at": checked_at,
        "remaining_5h_pct": rem_5h,
        "remaining_7d_pct": rem_7d,
        "min_remaining_pct": min_rem,
        "resets_5h_at": resets_5h_at,
        "resets_7d_at": resets_7d_at,
        "five_hour_disabled": dis_5h,
        "five_hour_recovered": rec_5h,
        "window_5h_status": w5_status,
        "next_reset_at": next_reset_at,
        "seconds_until_5h_reset": max(0, int(round(resets_5h_at - now))) if (resets_5h_at is not None and resets_5h_at > now) else (0 if resets_5h_at is not None else None),
        "seconds_until_7d_reset": max(0, int(round(resets_7d_at - now))) if (resets_7d_at is not None and resets_7d_at > now) else (0 if resets_7d_at is not None else None),
        "seconds_until_reset": max(0, int(round(next_reset_at - now))) if (next_reset_at is not None and next_reset_at > now) else None,
        "pools": eval_pools,
        "reserve_floor_pct": reserve_floor,
        "last_limit_error": str(q.get("last_limit_error") or ""),
    }


def merge_quota_preserving_config(
    prev_quota: dict[str, Any] | None,
    new_quota: dict[str, Any] | None,
    *,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Merge a fresh quota update with existing config (preserving `reserve_floor_pct` and intact windows)."""
    prev = dict(prev_quota) if isinstance(prev_quota, dict) else {}
    cur = dict(new_quota) if isinstance(new_quota, dict) else {}
    reserve_floor = clamp_reserve_floor_pct(
        cur.get("reserve_floor_pct") if "reserve_floor_pct" in cur else prev.get("reserve_floor_pct", DEFAULT_RESERVE_FLOOR_PCT)
    )
    if not cur or not cur.get("supported"):
        if prev.get("supported"):
            # Keep previously observed official quota/error data (re-evaluated against current time)
            merged = dict(prev)
            merged["reserve_floor_pct"] = reserve_floor
            return evaluate_quota_view(merged, now_ts=now_ts)
        return evaluate_quota_view({"supported": False, "reserve_floor_pct": reserve_floor}, now_ts=now_ts)

    merged = dict(cur)
    merged["reserve_floor_pct"] = reserve_floor
    if merged.get("quota_kind", "window_pct") == "window_pct" and prev.get("supported") and prev.get("quota_kind", "window_pct") == "window_pct":
        # If an error-parsed update only knows 5h reset, don't erase a known 7d window
        if merged.get("remaining_7d_pct") is None and prev.get("remaining_7d_pct") is not None and not merged.get("pools"):
            merged["remaining_7d_pct"] = prev.get("remaining_7d_pct")
            if merged.get("resets_7d_at") is None:
                merged["resets_7d_at"] = prev.get("resets_7d_at")
    return evaluate_quota_view(merged, now_ts=now_ts)


def parse_codex_rate_limits(rl_obj: dict[str, Any] | None, *, now_ts: float | None = None) -> dict[str, Any] | None:
    """Parse Codex `account/rateLimits/read` or `account/rateLimits/updated` payload."""
    if not isinstance(rl_obj, dict):
        return None
    now = float(now_ts if now_ts is not None else time.time())
    rl = rl_obj.get("rateLimits") if isinstance(rl_obj.get("rateLimits"), dict) else rl_obj
    p_win = rl.get("primary") if isinstance(rl.get("primary"), dict) else {}
    s_win = rl.get("secondary") if isinstance(rl.get("secondary"), dict) else {}
    if not p_win and not s_win:
        return None

    win_5h: dict[str, Any] | None = None
    win_7d: dict[str, Any] | None = None
    for idx, w in enumerate((p_win, s_win)):
        if not w or ("usedPercent" not in w and "used_percent" not in w and "resetsAt" not in w and "resets_at" not in w):
            continue
        dur_sec = w.get("limitWindowSeconds") or w.get("limit_window_seconds")
        dur_mins = w.get("windowDurationMins") or w.get("window_duration_mins")
        secs = int(dur_sec) if dur_sec else (int(dur_mins) * 60 if dur_mins else 0)
        if secs and secs <= 36000:
            win_5h = w
        elif secs and secs >= 86400:
            win_7d = w
        elif idx == 0 and win_5h is None:
            win_5h = w
        elif win_7d is None:
            win_7d = w

    if not win_5h and not win_7d:
        return None

    rem_5h = _pct_from_used_percent(win_5h.get("usedPercent", win_5h.get("used_percent"))) if win_5h else None
    rem_7d = _pct_from_used_percent(win_7d.get("usedPercent", win_7d.get("used_percent"))) if win_7d else None
    resets_5h = parse_timestamp(win_5h.get("resetsAt", win_5h.get("resets_at")), now_ts=now) if win_5h else None
    resets_7d = parse_timestamp(win_7d.get("resetsAt", win_7d.get("resets_at")), now_ts=now) if win_7d else None
    if rem_5h is None and rem_7d is None:
        return None

    return evaluate_quota_view(
        {
            "supported": True,
            "quota_kind": "window_pct",
            "source": "official_rpc",
            "checked_at": round(now, 2),
            "remaining_5h_pct": rem_5h,
            "remaining_7d_pct": rem_7d,
            "resets_5h_at": resets_5h,
            "resets_7d_at": resets_7d,
        },
        now_ts=now,
    )


def parse_antigravity_usage_json(raw_stdout: str, *, now_ts: float | None = None) -> dict[str, Any] | None:
    """Parse official `agy usage --json` output into normalized multi-pool quota."""
    text = (raw_stdout or "").strip()
    if not text:
        return None
    now = float(now_ts if now_ts is not None else time.time())
    start_idx = text.find("{")
    if start_idx < 0:
        return None
    try:
        payload = json.loads(text[start_idx:])
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None

    cmd_data = ((payload.get("command") or {}).get("data")) or payload.get("data") or payload
    groups = cmd_data.get("groups") if isinstance(cmd_data, dict) else None
    if not isinstance(groups, list) or not groups:
        return None

    pools: list[dict[str, Any]] = []
    for grp in groups:
        if not isinstance(grp, dict):
            continue
        g_name = str(grp.get("name") or "").strip()
        g_desc = str(grp.get("description") or "").strip()
        buckets = grp.get("buckets") if isinstance(grp.get("buckets"), list) else []
        rem_5h: int | None = None
        resets_5h: float | None = None
        dis_5h = False
        rem_7d: int | None = None
        resets_7d: float | None = None

        for b in buckets:
            if not isinstance(b, dict):
                continue
            win = str(b.get("window") or b.get("id") or b.get("name") or "").lower()
            is_5h = "5h" in win or "five hour" in win or "5-hour" in win
            is_7d = "week" in win or "7d" in win
            frac = b.get("remaining_fraction")
            pct = _pct_from_remaining_fraction(frac)
            rst = parse_timestamp(b.get("reset_time") or b.get("resets_at") or b.get("resetsAt"), now_ts=now)
            disabled = bool(b.get("disabled"))
            if is_5h:
                dis_5h = disabled
                rem_5h = 0 if disabled else pct
                resets_5h = rst
            elif is_7d:
                rem_7d = pct
                resets_7d = rst

        if rem_5h is None and rem_7d is None:
            continue
        pools.append(
            {
                "name": g_name or "Default",
                "models_desc": g_desc,
                "remaining_5h_pct": rem_5h,
                "remaining_7d_pct": rem_7d,
                "resets_5h_at": resets_5h,
                "resets_7d_at": resets_7d,
                "five_hour_disabled": dis_5h,
            }
        )

    if not pools:
        return None

    return evaluate_quota_view(
        {
            "supported": True,
            "quota_kind": "window_pct",
            "source": "official_cli",
            "checked_at": round(now, 2),
            "pools": pools,
        },
        now_ts=now,
    )


def probe_antigravity_quota(
    binary_path: str,
    *,
    env: dict[str, str] | None = None,
    timeout: float = 12.0,
) -> dict[str, Any] | None:
    """Invoke official zero-token `agy usage --json` CLI subcommand."""
    bin_p = (binary_path or "").strip()
    if not bin_p:
        return None
    run_env = dict(os.environ if env is None else env)
    cur_gd = run_env.get("GODEBUG", "").strip()
    if "http2client=0" not in cur_gd:
        run_env["GODEBUG"] = f"{cur_gd},http2client=0" if cur_gd else "http2client=0"
    try:
        res = subprocess.run(
            [bin_p, "usage", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=run_env,
        )
        if res.returncode != 0:
            return None
        return parse_antigravity_usage_json(res.stdout)
    except Exception:
        return None


def parse_claude_rate_limit_event(ev_obj: dict[str, Any] | None, *, now_ts: float | None = None) -> dict[str, Any] | None:
    """Parse official Claude Code stream-json `rate_limit_event` or `rate_limits` object."""
    if not isinstance(ev_obj, dict):
        return None
    now = float(now_ts if now_ts is not None else time.time())

    # Format A: `rate_limits: { five_hour: { used_percentage, resets_at }, seven_day: { ... } }`
    rl_map = ev_obj.get("rate_limits") if isinstance(ev_obj.get("rate_limits"), dict) else None
    if rl_map:
        fh = rl_map.get("five_hour") if isinstance(rl_map.get("five_hour"), dict) else {}
        sd = rl_map.get("seven_day") if isinstance(rl_map.get("seven_day"), dict) else {}
        rem_5h = _pct_from_used_percent(fh.get("used_percentage")) if "used_percentage" in fh else _pct_from_used(fh.get("utilization"))
        rem_7d = _pct_from_used_percent(sd.get("used_percentage")) if "used_percentage" in sd else _pct_from_used(sd.get("utilization"))
        resets_5h = parse_timestamp(fh.get("resets_at") or fh.get("resetsAt"), now_ts=now)
        resets_7d = parse_timestamp(sd.get("resets_at") or sd.get("resetsAt"), now_ts=now)
        if rem_5h is not None or rem_7d is not None or resets_5h is not None or resets_7d is not None:
            return evaluate_quota_view(
                {
                    "supported": True,
                    "quota_kind": "window_pct",
                    "source": "official_rpc",
                    "checked_at": round(now, 2),
                    "remaining_5h_pct": rem_5h,
                    "remaining_7d_pct": rem_7d,
                    "resets_5h_at": resets_5h,
                    "resets_7d_at": resets_7d,
                },
                now_ts=now,
            )

    # Format B: `rate_limit_event` with `rate_limit_info: { status, resetsAt, rateLimitType, utilization }`
    info = ev_obj.get("rate_limit_info") if isinstance(ev_obj.get("rate_limit_info"), dict) else ev_obj
    status = str(info.get("status") or "").lower()
    rl_type = str(info.get("rateLimitType") or info.get("rate_limit_type") or "").lower()
    rst = parse_timestamp(info.get("resetsAt") or info.get("resets_at"), now_ts=now)
    util = info.get("utilization")
    used_pct = info.get("used_percentage")
    rem_pct = _pct_from_used_percent(used_pct) if used_pct is not None else _pct_from_used(util)
    if rem_pct is None and status in ("rejected", "exhausted", "rate_limited"):
        rem_pct = 0
    if rem_pct is None and rst is None:
        return None
    is_7d = "seven" in rl_type or "7d" in rl_type or "week" in rl_type
    return evaluate_quota_view(
        {
            "supported": True,
            "quota_kind": "window_pct",
            "source": "official_rpc",
            "checked_at": round(now, 2),
            "remaining_5h_pct": None if is_7d else rem_pct,
            "remaining_7d_pct": rem_pct if is_7d else None,
            "resets_5h_at": None if is_7d else rst,
            "resets_7d_at": rst if is_7d else None,
        },
        now_ts=now,
    )


def parse_api_response_headers(headers_map: dict[str, Any] | None, *, now_ts: float | None = None) -> dict[str, Any] | None:
    """Parse standard OpenAI/Anthropic HTTP rate-limit response headers (zero extra API calls)."""
    if not isinstance(headers_map, dict) or not headers_map:
        return None
    now = float(now_ts if now_ts is not None else time.time())
    hdrs = {str(k).strip().lower(): str(v).strip() for k, v in headers_map.items() if v is not None}

    # 1. Anthropic unified 5h/7d headers if returned by server
    u5_util = hdrs.get("anthropic-ratelimit-unified-5h-utilization")
    u7_util = hdrs.get("anthropic-ratelimit-unified-7d-utilization")
    if u5_util is not None or u7_util is not None:
        rem_5h = _pct_from_used(u5_util)
        rem_7d = _pct_from_used(u7_util)
        r5_at = parse_timestamp(hdrs.get("anthropic-ratelimit-unified-5h-reset"), now_ts=now)
        r7_at = parse_timestamp(hdrs.get("anthropic-ratelimit-unified-7d-reset"), now_ts=now)
        return evaluate_quota_view(
            {
                "supported": True,
                "quota_kind": "window_pct",
                "source": "header_observed",
                "checked_at": round(now, 2),
                "remaining_5h_pct": rem_5h,
                "remaining_7d_pct": rem_7d,
                "resets_5h_at": r5_at,
                "resets_7d_at": r7_at,
            },
            now_ts=now,
        )

    # 2. Standard OpenAI / Anthropic RPM & TPM headers
    def _int_or_none(k_list: tuple[str, ...]) -> int | None:
        for k in k_list:
            v = hdrs.get(k)
            if v is not None and re.fullmatch(r"\d+", v):
                return int(v)
        return None

    req_lim = _int_or_none(("x-ratelimit-limit-requests", "anthropic-ratelimit-requests-limit"))
    req_rem = _int_or_none(("x-ratelimit-remaining-requests", "anthropic-ratelimit-requests-remaining"))
    tok_lim = _int_or_none(("x-ratelimit-limit-tokens", "anthropic-ratelimit-tokens-limit"))
    tok_rem = _int_or_none(("x-ratelimit-remaining-tokens", "anthropic-ratelimit-tokens-remaining"))
    req_rst = parse_timestamp(
        hdrs.get("x-ratelimit-reset-requests") or hdrs.get("anthropic-ratelimit-requests-reset"),
        now_ts=now,
    )
    tok_rst = parse_timestamp(
        hdrs.get("x-ratelimit-reset-tokens") or hdrs.get("anthropic-ratelimit-tokens-reset"),
        now_ts=now,
    )
    retry_after = parse_timestamp(hdrs.get("retry-after"), now_ts=now)

    if all(x is None for x in (req_lim, req_rem, tok_lim, tok_rem, retry_after)):
        return None

    return evaluate_quota_view(
        {
            "supported": True,
            "quota_kind": "rpm_header",
            "source": "header_observed",
            "checked_at": round(now, 2),
            "rate_limit": {
                "requests_limit": req_lim,
                "requests_remaining": req_rem,
                "requests_reset_at": req_rst,
                "tokens_limit": tok_lim,
                "tokens_remaining": tok_rem,
                "tokens_reset_at": tok_rst,
                "retry_after_at": retry_after,
            },
        },
        now_ts=now,
    )


def parse_rate_limit_error(
    err_text: str,
    *,
    headers: dict[str, Any] | None = None,
    prev_quota: dict[str, Any] | None = None,
    now_ts: float | None = None,
) -> dict[str, Any] | None:
    """Capture official rate-limit/quota exhaustion state and reset time from an error or 429 response."""
    txt = str(err_text or "").strip()
    low = txt.lower()
    if not txt and not headers:
        return None
    if txt and not any(tok in low for tok in _LIMIT_ERR_HINTS):
        return None
    now = float(now_ts if now_ts is not None else time.time())

    hdr_q = parse_api_response_headers(headers, now_ts=now) if headers else None
    reset_at: float | None = None
    if hdr_q:
        reset_at = hdr_q.get("next_reset_at") or hdr_q.get("resets_5h_at") or hdr_q.get("resets_7d_at")
    if reset_at is None:
        # Look for explicit ISO timestamp, relative duration, or clock time in official error message
        m_iso = _ISO_TS_RE.search(txt)
        if m_iso:
            reset_at = parse_timestamp(m_iso.group(1), now_ts=now)
        elif re.search(r"(?:try again|retry|resets?|refresh|等待|恢复).{0,24}\d", low):
            reset_at = parse_timestamp(txt, now_ts=now)

    is_weekly = any(w in low for w in ("weekly", "7-day", "7 day", "7天", "周额度"))
    prev = dict(prev_quota) if isinstance(prev_quota, dict) else {}
    if hdr_q and hdr_q.get("quota_kind") == "rpm_header" and prev.get("quota_kind") != "window_pct":
        rl = dict(hdr_q.get("rate_limit") or {})
        if reset_at is not None and not rl.get("retry_after_at"):
            rl["retry_after_at"] = reset_at
        return merge_quota_preserving_config(
            prev,
            {
                "supported": True,
                "quota_kind": "rpm_header",
                "source": "error_parsed",
                "checked_at": round(now, 2),
                "rate_limit": rl,
                "next_reset_at": reset_at,
                "last_limit_error": txt[:200],
            },
            now_ts=now,
        )

    # Only mark supported window_pct if we actually parsed a reset time or already tracked windows
    if reset_at is None and not prev.get("supported"):
        return None

    patch: dict[str, Any] = {
        "supported": True,
        "quota_kind": "window_pct",
        "source": "error_parsed",
        "checked_at": round(now, 2),
        "remaining_5h_pct": prev.get("remaining_5h_pct") if is_weekly else 0,
        "remaining_7d_pct": 0 if is_weekly else prev.get("remaining_7d_pct"),
        "resets_5h_at": prev.get("resets_5h_at") if is_weekly else (reset_at or prev.get("resets_5h_at")),
        "resets_7d_at": (reset_at or prev.get("resets_7d_at")) if is_weekly else prev.get("resets_7d_at"),
        "last_limit_error": txt[:200],
    }
    return merge_quota_preserving_config(prev, patch, now_ts=now)


def probe_official_balance_api(
    base_url: str,
    api_key: str,
    *,
    timeout: float = 6.0,
) -> dict[str, Any] | None:
    """Query official public wallet/key balance endpoints (DeepSeek API, OpenRouter) using existing API key."""
    burl = (base_url or "").strip().rstrip("/")
    key = (api_key or "").strip()
    if not burl or not key:
        return None
    try:
        parsed = urllib.parse.urlparse(burl)
        host = (parsed.hostname or "").lower()
    except Exception:
        return None
    now = time.time()

    # 1. DeepSeek official balance endpoint: GET https://api.deepseek.com/user/balance
    if host == "api.deepseek.com" or host.endswith(".deepseek.com"):
        url = f"{parsed.scheme or 'https'}://{parsed.netloc}/user/balance"
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            infos = obj.get("balance_infos") or []
            parts: list[str] = []
            primary_cur = ""
            primary_amt = ""
            for item in infos:
                if not isinstance(item, dict):
                    continue
                cur = str(item.get("currency") or "").upper()
                tot = str(item.get("total_balance") or "").strip()
                if cur and tot:
                    sym = "¥" if cur == "CNY" else ("$" if cur == "USD" else f"{cur} ")
                    parts.append(f"{sym}{tot}")
                    if not primary_cur:
                        primary_cur = cur
                        primary_amt = tot
            amt_txt = " / ".join(parts) or ("可用" if obj.get("is_available") else "余额不足")
            return evaluate_quota_view(
                {
                    "supported": True,
                    "quota_kind": "wallet_balance",
                    "source": "official_balance_api",
                    "checked_at": round(now, 2),
                    "balance": {
                        "provider": "deepseek",
                        "is_available": bool(obj.get("is_available", True)),
                        "currency": primary_cur,
                        "amount": primary_amt,
                        "amount_text": amt_txt,
                    },
                    "balance_text": amt_txt,
                },
                now_ts=now,
            )
        except Exception:
            return None

    # 2. OpenRouter official key quota endpoint: GET https://openrouter.ai/api/v1/auth/key
    if host == "openrouter.ai" or host.endswith(".openrouter.ai"):
        url = f"{parsed.scheme or 'https'}://{parsed.netloc}/api/v1/auth/key"
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
            data = obj.get("data") if isinstance(obj.get("data"), dict) else obj
            rem = data.get("limit_remaining")
            lim = data.get("limit")
            usage = data.get("usage")
            is_avail = True
            if rem is not None:
                rem_f = float(rem)
                is_avail = rem_f > 0
                amt_txt = f"${rem_f:.2f}" + (f" / ${float(lim):.2f}" if lim is not None else "")
            elif usage is not None:
                amt_txt = f"已用 ${float(usage):.2f}（无限额上限）"
            else:
                return None
            return evaluate_quota_view(
                {
                    "supported": True,
                    "quota_kind": "wallet_balance",
                    "source": "official_balance_api",
                    "checked_at": round(now, 2),
                    "balance": {
                        "provider": "openrouter",
                        "is_available": is_avail,
                        "currency": "USD",
                        "remaining": rem,
                        "limit": lim,
                        "usage": usage,
                        "amount_text": amt_txt,
                    },
                    "balance_text": amt_txt,
                },
                now_ts=now,
            )
        except Exception:
            return None

    return None


def match_pool_for_model(quota: dict[str, Any] | None, model_name: str = "") -> dict[str, Any] | None:
    """For multi-pool accounts (e.g. Antigravity), return the pool matching `model_name`, if identifiable."""
    if not isinstance(quota, dict):
        return None
    pools = quota.get("pools")
    if not isinstance(pools, list) or not pools:
        return None
    m_low = (model_name or "").strip().lower()
    if not m_low:
        return pools[0]
    for p in pools:
        hay = f"{p.get('name', '')} {p.get('models_desc', '')}".lower()
        if m_low in hay:
            return p
    if any(k in m_low for k in ("claude", "sonnet", "opus", "haiku", "gpt", "o1", "o3", "o4")):
        for p in pools:
            hay = f"{p.get('name', '')} {p.get('models_desc', '')}".lower()
            if any(k in hay for k in ("claude", "gpt", "3p")):
                return p
    if any(k in m_low for k in ("gemini", "neon", "carbon", "helium", "hydrogen", "orchestrator", "flash", "pro")):
        for p in pools:
            hay = f"{p.get('name', '')} {p.get('models_desc', '')}".lower()
            if "gemini" in hay:
                return p
    return pools[0]


def format_reset_clock_short(ts: float | None, *, now_ts: float | None = None) -> str:
    """Format a Unix reset timestamp as concise local time + countdown (e.g. '16:30（约 4 小时 6 分后）')."""
    if ts is None:
        return ""
    now = float(now_ts if now_ts is not None else time.time())
    dt = datetime.datetime.fromtimestamp(ts).astimezone()
    local_now = datetime.datetime.fromtimestamp(now).astimezone()
    diff = int(round(ts - now))
    if diff <= 0:
        return "已到恢复时间"
    same_day = dt.date() == local_now.date()
    time_part = dt.strftime("%H:%M") if same_day else dt.strftime("%m-%d %H:%M")
    days, rem = divmod(diff, 86400)
    hours, rem = divmod(rem, 3600)
    mins = max(1, rem // 60)
    if days > 0:
        cd = f"约 {days} 天 {hours} 小时后" if hours else f"约 {days} 天后"
    elif hours > 0:
        cd = f"约 {hours} 小时 {mins} 分后" if mins else f"约 {hours} 小时后"
    else:
        cd = f"约 {mins} 分钟后"
    return f"{time_part}（{cd}）"


def summarize_softwares_quota_for_agent(
    softwares: list[dict[str, Any]],
    *,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Build a read-only, secret-free quota & reset summary for PlatformToolGateway (`account_quota_status`)."""
    now = float(now_ts if now_ts is not None else time.time())
    items: list[dict[str, Any]] = []
    lines: list[str] = []

    for sw in softwares or []:
        if sw.get("status") != "connected":
            continue
        q = evaluate_quota_view(sw.get("quota"), now_ts=now)
        sid = str(sw.get("id") or "")
        sname = str(sw.get("name") or sid)
        entry: dict[str, Any] = {
            "sw_id": sid,
            "name": sname,
            "supported": q.get("supported", False),
            "quota_kind": q.get("quota_kind", "unsupported"),
            "state": q.get("state", "unknown"),
            "reserve_floor_pct": q.get("reserve_floor_pct", DEFAULT_RESERVE_FLOOR_PCT),
        }
        if not q.get("supported"):
            lines.append(f"- {sname} (`{sid}`): 暂不支持额度读取")
        elif q["quota_kind"] == "wallet_balance":
            entry["balance_text"] = q.get("balance_text", "")
            lines.append(f"- {sname} (`{sid}`): 账户余额 {q.get('balance_text') or '可用'}")
        elif q["quota_kind"] == "rpm_header":
            rl = q.get("rate_limit") or {}
            rst_s = format_reset_clock_short(q.get("next_reset_at"), now_ts=now)
            entry["next_reset_at"] = q.get("next_reset_at")
            lines.append(
                f"- {sname} (`{sid}`): 接口限流状态 {q['state']}（剩余请求 {rl.get('requests_remaining', '--')} / 剩余 Token {rl.get('tokens_remaining', '--')}{('，恢复于 ' + rst_s) if rst_s else ''}）"
            )
        else:
            entry["remaining_5h_pct"] = q.get("remaining_5h_pct")
            entry["remaining_7d_pct"] = q.get("remaining_7d_pct")
            entry["five_hour_recovered"] = q.get("five_hour_recovered")
            entry["window_5h_status"] = q.get("window_5h_status")
            entry["resets_5h_at"] = q.get("resets_5h_at")
            entry["resets_7d_at"] = q.get("resets_7d_at")
            entry["pools"] = q.get("pools") or []
            if q.get("pools"):
                pool_parts = []
                for p in q["pools"]:
                    p5 = "受周限停用" if p.get("five_hour_disabled") else (f"5h余{p['remaining_5h_pct']}%" if p.get("remaining_5h_pct") is not None else "5h未知")
                    p7 = f"7d余{p['remaining_7d_pct']}%" if p.get("remaining_7d_pct") is not None else ""
                    rst_s = format_reset_clock_short(p.get("next_reset_at"), now_ts=now)
                    pool_parts.append(f"{p['name']}[{p5}{(' · ' + p7) if p7 else ''}{(' · 恢复 ' + rst_s) if rst_s else ''}]")
                lines.append(f"- {sname} (`{sid}`): {'; '.join(pool_parts)}（保底预留 {entry['reserve_floor_pct']}%）")
            else:
                st5 = "5小时已恢复" if q.get("five_hour_recovered") else (
                    "5小时已耗尽" if q.get("window_5h_status") == "exhausted" else "5小时使用中"
                )
                r5_s = f"余{q['remaining_5h_pct']}%" if q.get("remaining_5h_pct") is not None else ""
                r7_s = f"7天余{q['remaining_7d_pct']}%" if q.get("remaining_7d_pct") is not None else ""
                rst_s = format_reset_clock_short(q.get("resets_5h_at") or q.get("next_reset_at"), now_ts=now)
                lines.append(
                    f"- {sname} (`{sid}`): {st5} {r5_s}{(' · ' + r7_s) if r7_s else ''}{(' · 恢复 ' + rst_s) if rst_s else ''}（保底预留 {entry['reserve_floor_pct']}%）"
                )
        items.append(entry)

    return {
        "checked_at": round(now, 2),
        "items": items,
        "text": "\n".join(lines) if lines else "- 当前暂无已连接的 AI 软件。",
    }


QUOTA_WAKE_BUFFER_SEC = 45


def evaluate_auto_resume_readiness(
    raw_quota: dict[str, Any] | None,
    *,
    model_name: str = "",
    reserve_floor_pct: int | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Evaluate whether an account may run unattended right now or must wait for its official reset window."""
    now = float(now_ts if now_ts is not None else time.time())
    q = evaluate_quota_view(raw_quota, now_ts=now)
    floor = clamp_reserve_floor_pct(
        reserve_floor_pct if reserve_floor_pct is not None else q.get("reserve_floor_pct", DEFAULT_RESERVE_FLOOR_PCT)
    )
    q_kind = str(q.get("quota_kind") or "unsupported")

    # Unsupported softwares: still respect any recent parsed rate-limit cooldown timestamp if present
    if not q.get("supported"):
        raw_rst = parse_timestamp((raw_quota or {}).get("next_reset_at"), now_ts=now)
        if raw_rst is not None and raw_rst > now:
            return {
                "can_run": False,
                "supported": False,
                "quota_kind": q_kind,
                "reserve_floor_pct": floor,
                "remaining_pct": None,
                "pool_name": "",
                "next_wake_at": round(raw_rst + QUOTA_WAKE_BUFFER_SEC, 2),
                "reset_at": raw_rst,
                "recoverable": True,
                "reason": f"该账号近期触发限流，预计 {format_reset_clock_short(raw_rst, now_ts=now)} 后恢复",
            }
        return {
            "can_run": True,
            "supported": False,
            "quota_kind": q_kind,
            "reserve_floor_pct": floor,
            "remaining_pct": None,
            "pool_name": "",
            "next_wake_at": None,
            "reset_at": None,
            "recoverable": True,
            "reason": "该软件暂不支持官方额度监测，按正常调度执行",
        }

    if q_kind == "wallet_balance":
        if q.get("state") == "exhausted":
            return {
                "can_run": False,
                "supported": True,
                "quota_kind": q_kind,
                "reserve_floor_pct": floor,
                "remaining_pct": 0,
                "pool_name": "",
                "next_wake_at": None,
                "reset_at": None,
                "recoverable": False,
                "reason": "账户余额已耗尽，充值后才可恢复续跑",
            }
        return {
            "can_run": True,
            "supported": True,
            "quota_kind": q_kind,
            "reserve_floor_pct": floor,
            "remaining_pct": None,
            "pool_name": "",
            "next_wake_at": None,
            "reset_at": None,
            "recoverable": True,
            "reason": f"账户余额可用（{q.get('balance_text') or '正常'}）",
        }

    if q_kind == "rpm_header":
        if q.get("state") == "exhausted":
            rst = parse_timestamp(q.get("next_reset_at"), now_ts=now)
            wake_ts = round((rst if rst and rst > now else now + 60.0) + QUOTA_WAKE_BUFFER_SEC, 2)
            return {
                "can_run": False,
                "supported": True,
                "quota_kind": q_kind,
                "reserve_floor_pct": floor,
                "remaining_pct": 0,
                "pool_name": "",
                "next_wake_at": wake_ts,
                "reset_at": rst,
                "recoverable": True,
                "reason": f"接口速率限流中，预计 {format_reset_clock_short(rst or wake_ts, now_ts=now)} 恢复",
            }
        return {
            "can_run": True,
            "supported": True,
            "quota_kind": q_kind,
            "reserve_floor_pct": floor,
            "remaining_pct": None,
            "pool_name": "",
            "next_wake_at": None,
            "reset_at": None,
            "recoverable": True,
            "reason": "接口速率窗口可用",
        }

    # `window_pct`: pick matching model pool (e.g. Antigravity Gemini vs Claude/GPT) or top-level window
    pool = match_pool_for_model(q, model_name=model_name)
    src = pool if isinstance(pool, dict) else q
    pool_name = str(src.get("name") or "") if isinstance(pool, dict) else ""

    rem_5h = src.get("remaining_5h_pct")
    rem_7d = src.get("remaining_7d_pct")
    rst_5h = parse_timestamp(src.get("resets_5h_at"), now_ts=now)
    rst_7d = parse_timestamp(src.get("resets_7d_at"), now_ts=now)
    dis_5h = bool(src.get("five_hour_disabled"))

    # Check weekly bottleneck first (including 5h disabled by weekly exhaustion)
    if (rem_7d is not None and int(rem_7d) <= floor) or dis_5h:
        bottleneck_rem = int(rem_7d) if rem_7d is not None else 0
        rst = rst_7d if (rst_7d is not None and rst_7d > now) else parse_timestamp(src.get("next_reset_at") or q.get("next_reset_at"), now_ts=now)
        wake_ts = round(rst + QUOTA_WAKE_BUFFER_SEC, 2) if (rst is not None and rst > now) else round(now + 1800.0, 2)
        pool_pfx = f"「{pool_name}」" if pool_name else ""
        return {
            "can_run": False,
            "supported": True,
            "quota_kind": q_kind,
            "reserve_floor_pct": floor,
            "remaining_pct": bottleneck_rem,
            "pool_name": pool_name,
            "next_wake_at": wake_ts,
            "reset_at": rst,
            "recoverable": True,
            "reason": f"{pool_pfx}7 天额度剩余 {bottleneck_rem}%（已触及 {floor}% 保底预留线），预计 {format_reset_clock_short(rst or wake_ts, now_ts=now)} 后恢复",
        }

    if rem_5h is not None and int(rem_5h) <= floor:
        bottleneck_rem = int(rem_5h)
        rst = rst_5h if (rst_5h is not None and rst_5h > now) else parse_timestamp(src.get("next_reset_at") or q.get("next_reset_at"), now_ts=now)
        wake_ts = round(rst + QUOTA_WAKE_BUFFER_SEC, 2) if (rst is not None and rst > now) else round(now + 900.0, 2)
        pool_pfx = f"「{pool_name}」" if pool_name else ""
        return {
            "can_run": False,
            "supported": True,
            "quota_kind": q_kind,
            "reserve_floor_pct": floor,
            "remaining_pct": bottleneck_rem,
            "pool_name": pool_name,
            "next_wake_at": wake_ts,
            "reset_at": rst,
            "recoverable": True,
            "reason": f"{pool_pfx}5 小时额度剩余 {bottleneck_rem}%（已触及 {floor}% 保底预留线），预计 {format_reset_clock_short(rst or wake_ts, now_ts=now)} 后恢复",
        }

    vals = [int(x) for x in (rem_5h, rem_7d) if x is not None]
    eff_rem = min(vals) if vals else None
    return {
        "can_run": True,
        "supported": True,
        "quota_kind": q_kind,
        "reserve_floor_pct": floor,
        "remaining_pct": eff_rem,
        "pool_name": pool_name,
        "next_wake_at": None,
        "reset_at": None,
        "recoverable": True,
        "reason": f"剩余额度 {eff_rem}%（高于 {floor}% 保底线，可继续推进）" if eff_rem is not None else "额度窗口正常可用",
    }
