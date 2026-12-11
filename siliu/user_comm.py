"""Unified 'Contact User' Platform Tool, Permission Enforcement & Multi-Channel Router (`S17-v0.1`)."""

from __future__ import annotations

import asyncio
import copy
import datetime as _dt
import os
import pathlib
import re
import time
from typing import Any, Callable

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

from .db import SiLiuV5DB, now_iso

VALID_TIERS = ("L1", "L2", "L3")
VALID_ACTION_TYPES = ("info", "choice", "confirm", "approval")
VALID_L1_SUBTYPES = (
    "high_risk_approval",
    "unrecoverable_stall",
    "cross_group_write_conflict",
)

L1_SUBTYPE_LABELS_ZH = {
    "high_risk_approval": "高风险命令或大范围删改审批",
    "unrecoverable_stall": "任务持续卡死且自动重连失败",
    "cross_group_write_conflict": "跨群同时写入同一目录冲突",
}

TIER_LABELS_ZH = {
    "L1": "紧急阻断",
    "L2": "需要拍板",
    "L3": "阶段进展",
}

CHANNEL_META: dict[str, dict[str, str]] = {
    "desktop": {
        "id": "desktop",
        "name": "本机桌面通知",
        "kind": "local",
        "desc": "在当前 UniTable 工作台弹窗、顶栏红标提醒与浏览器通知",
    },
    "wechat_openclaw": {
        "id": "wechat_openclaw",
        "name": "微信（OpenClaw 官方通道）",
        "kind": "remote",
        "desc": "通过已绑定的微信双向通道远程收发提醒、简报与短编号审批",
    },
}

_GROUP_PREFIX_ALPHABET = [
    "A", "B", "C", "D", "E", "F", "H", "J", "K", "L", "M",
    "N", "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z",
]

SHORT_CODE_PREFIX_RE = re.compile(r"^\s*([A-Za-z]{1,2}\d{1,4})(?:[\s:：,，\-]+([\s\S]*))?$")


def detect_local_timezone() -> str:
    """Best-effort local IANA timezone detection with safe fallback."""
    tz_env = (os.environ.get("TZ") or "").strip()
    if tz_env and "/" in tz_env:
        return tz_env
    try:
        localtime = pathlib.Path("/etc/localtime")
        if localtime.is_symlink():
            resolved = str(localtime.resolve())
            marker = "/zoneinfo/"
            if marker in resolved:
                cand = resolved.split(marker, 1)[1].strip()
                if cand:
                    return cand
    except Exception:
        pass
    return "Asia/Shanghai"


def _index_to_group_prefix(idx: int) -> str:
    n = len(_GROUP_PREFIX_ALPHABET)
    if idx < n:
        return _GROUP_PREFIX_ALPHABET[idx]
    first = (idx // n) - 1
    second = idx % n
    return f"{_GROUP_PREFIX_ALPHABET[first % n]}{_GROUP_PREFIX_ALPHABET[second]}"


def _default_user_comm_policy() -> dict[str, Any]:
    return {
        "channels": [
            {"id": "desktop", "enabled": True},
            {"id": "wechat_openclaw", "enabled": True},
        ],
        "delivery_mode": "ordered_relay",  # "ordered_relay" | "broadcast_all"
        "relay_wait_seconds": 180,
        "urgent_broadcast_all": True,
        "timezone": detect_local_timezone(),
        "dnd_enabled": False,
        "dnd_start": "23:00",
        "dnd_end": "08:00",
        "dnd_allow_l1": True,
        "allow_owner_direct_contact": True,
        "owner_blocked_allow_l1_types": list(VALID_L1_SUBTYPES),
        "digest_times": ["12:30", "19:00"],
        "reminder_once_after_seconds": 1800,
        "per_group_l2_window_seconds": 600,
        "per_group_l2_max_count": 2,
    }


def _valid_hhmm(val: Any, fallback: str) -> str:
    s = str(val or "").strip()
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", s)
    if not m:
        return fallback
    return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"


def _parse_hhmm_minutes(hhmm: str) -> int:
    h, m = hhmm.split(":", 1)
    return int(h) * 60 + int(m)


class UserCommManager:
    """Centralized permission gate, timezone/DND evaluator, short-code allocator & multi-channel dispatcher."""

    def __init__(self, db: SiLiuV5DB):
        self.db = db
        self._orch: Any = None
        self._external_tools: Any = None
        self._butler_hub: Any = None
        self._broadcaster: Callable[[dict[str, Any]], None] | None = None
        self._desktop_online_fn: Callable[[], bool] | None = None
        self._last_desktop_presence_at: float = 0.0
        self._temp_direct_contact_scopes: dict[str, str] = {}

    def grant_temp_direct_contact(self, member_id: str, scope: str) -> None:
        mid = str(member_id or "").strip()
        sc = str(scope or "").strip().lower()
        if mid and sc in ("desktop", "all"):
            self._temp_direct_contact_scopes[mid] = sc

    def revoke_temp_direct_contact(self, member_id: str) -> bool:
        mid = str(member_id or "").strip()
        return self._temp_direct_contact_scopes.pop(mid, None) is not None

    def attach_runtime(
        self,
        *,
        orch: Any = None,
        external_tools: Any = None,
        butler_hub: Any = None,
        broadcaster: Callable[[dict[str, Any]], None] | None = None,
        desktop_online_fn: Callable[[], bool] | None = None,
    ) -> None:
        if orch is not None:
            self._orch = orch
        if external_tools is not None:
            self._external_tools = external_tools
        if butler_hub is not None:
            self._butler_hub = butler_hub
        if broadcaster is not None:
            self._broadcaster = broadcaster
        if desktop_online_fn is not None:
            self._desktop_online_fn = desktop_online_fn

    def record_desktop_presence(self) -> float:
        self._last_desktop_presence_at = time.time()
        return self._last_desktop_presence_at

    def _emit_updated(self) -> None:
        if self._broadcaster:
            try:
                self._broadcaster({"type": "user_comm_updated", "user_comm": self.get_full_state(notif_limit=50)})
            except Exception:
                pass

    # -------------------- Policy Persistence & Normalization --------------------
    def _normalize_policy(self, raw: dict[str, Any] | None) -> dict[str, Any]:
        base = _default_user_comm_policy()
        src = raw if isinstance(raw, dict) else {}

        # Normalize ordered channel list, preserving known channels and appending any missing defaults
        seen: set[str] = set()
        norm_channels: list[dict[str, Any]] = []
        raw_chs = src.get("channels")
        if isinstance(raw_chs, list):
            for ch in raw_chs:
                if not isinstance(ch, dict):
                    continue
                cid = str(ch.get("id") or "").strip()
                if cid in CHANNEL_META and cid not in seen:
                    seen.add(cid)
                    norm_channels.append({"id": cid, "enabled": bool(ch.get("enabled", True))})
        for def_ch in base["channels"]:
            if def_ch["id"] not in seen:
                seen.add(def_ch["id"])
                norm_channels.append(dict(def_ch))
        base["channels"] = norm_channels

        dmode = str(src.get("delivery_mode") or base["delivery_mode"]).strip()
        base["delivery_mode"] = dmode if dmode in ("ordered_relay", "broadcast_all") else "ordered_relay"

        try:
            rw = int(src.get("relay_wait_seconds", base["relay_wait_seconds"]))
            base["relay_wait_seconds"] = max(60, min(900, rw))
        except Exception:
            pass

        if "urgent_broadcast_all" in src:
            base["urgent_broadcast_all"] = bool(src["urgent_broadcast_all"])

        tz_raw = str(src.get("timezone") or "").strip()
        if tz_raw:
            base["timezone"] = tz_raw

        if "dnd_enabled" in src:
            base["dnd_enabled"] = bool(src["dnd_enabled"])
        base["dnd_start"] = _valid_hhmm(src.get("dnd_start"), base["dnd_start"])
        base["dnd_end"] = _valid_hhmm(src.get("dnd_end"), base["dnd_end"])
        if "dnd_allow_l1" in src:
            base["dnd_allow_l1"] = bool(src["dnd_allow_l1"])

        if "allow_owner_direct_contact" in src:
            base["allow_owner_direct_contact"] = bool(src["allow_owner_direct_contact"])

        if "owner_blocked_allow_l1_types" in src and isinstance(src["owner_blocked_allow_l1_types"], list):
            base["owner_blocked_allow_l1_types"] = [
                str(x) for x in src["owner_blocked_allow_l1_types"] if str(x) in VALID_L1_SUBTYPES
            ]

        if "digest_times" in src and isinstance(src["digest_times"], list):
            clean_dt = [_valid_hhmm(x, "") for x in src["digest_times"]]
            clean_dt = [x for x in clean_dt if x]
            if clean_dt:
                base["digest_times"] = clean_dt[:4]

        return base

    def get_policy(self) -> dict[str, Any]:
        settings = self.db.get_settings()
        raw = settings.get("user_comm_policy")
        policy = self._normalize_policy(raw if isinstance(raw, dict) else None)
        # First-time compatibility sync with legacy WeChat `push_pending_cards` toggle if unset
        if raw is None and self._external_tools:
            try:
                wx_st = self._external_tools.get_wechat_status()
                if wx_st and wx_st.get("push_pending_cards") is False:
                    for ch in policy["channels"]:
                        if ch["id"] == "wechat_openclaw":
                            ch["enabled"] = False
            except Exception:
                pass
        return policy

    def update_policy(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_policy()
        merged = copy.deepcopy(cur)
        if isinstance(patch, dict):
            for k in (
                "channels",
                "delivery_mode",
                "relay_wait_seconds",
                "urgent_broadcast_all",
                "timezone",
                "dnd_enabled",
                "dnd_start",
                "dnd_end",
                "dnd_allow_l1",
                "allow_owner_direct_contact",
                "owner_blocked_allow_l1_types",
                "digest_times",
            ):
                if k in patch:
                    merged[k] = patch[k]
        normalized = self._normalize_policy(merged)
        self.db.set_setting("user_comm_policy", normalized)

        # Keep legacy desktop notification category toggles synced if supplied in same patch
        for legacy_k in ("notif_cards", "notif_approvals", "notif_done", "notif_errors"):
            if legacy_k in (patch or {}):
                self.db.set_setting(legacy_k, bool(patch[legacy_k]))

        # Keep WeChat connector `push_pending_cards` roughly aligned when user toggles wechat channel
        if self._external_tools:
            try:
                wx_ch = next((c for c in normalized["channels"] if c["id"] == "wechat_openclaw"), None)
                if wx_ch is not None:
                    wx_st = self._external_tools.get_wechat_status()
                    if wx_st.get("push_pending_cards") != bool(wx_ch["enabled"]):
                        self._external_tools.update_wechat_config({"push_pending_cards": bool(wx_ch["enabled"])})
            except Exception:
                pass

        self._emit_updated()
        return normalized

    # -------------------- Runtime Channel Status & Full UI Payload --------------------
    def _is_desktop_online(self) -> bool:
        if self._desktop_online_fn:
            try:
                return bool(self._desktop_online_fn())
            except Exception:
                pass
        return True

    def _get_wechat_runtime_info(self) -> dict[str, Any]:
        if not self._external_tools:
            return {"online": False, "status": "disconnected", "status_label": "未绑定", "can_push": False}
        try:
            wx = self._external_tools.get_wechat_status()
        except Exception:
            return {"online": False, "status": "disconnected", "status_label": "未绑定", "can_push": False}
        connected = bool(wx.get("status") == "connected" and wx.get("has_token"))
        if not connected:
            return {"online": False, "status": "disconnected", "status_label": "未绑定", "can_push": False}
        has_owner_ctx = False
        try:
            conn = self._external_tools._ensure_defaults()
            cfg = conn.get("config") or {}
            creds = self._external_tools._get_wechat_credentials()
            owner_uid = str(creds.get("ilink_user_id") or "")
            has_owner_ctx = bool(owner_uid and (cfg.get("context_tokens") or {}).get(owner_uid))
        except Exception:
            has_owner_ctx = False
        if not wx.get("enabled"):
            return {"online": False, "status": "paused", "status_label": "已停用", "can_push": False}
        if not has_owner_ctx:
            return {
                "online": True,
                "status": "await_first_msg",
                "status_label": "已绑定（请在微信先发一条消息激活推送）",
                "can_push": False,
            }
        return {"online": True, "status": "connected", "status_label": "已连上", "can_push": True}

    def get_channels_runtime(self, policy: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        pol = policy or self.get_policy()
        wx_info = self._get_wechat_runtime_info()
        desk_online = self._is_desktop_online()
        out: list[dict[str, Any]] = []
        for idx, ch in enumerate(pol["channels"]):
            cid = ch["id"]
            meta = CHANNEL_META.get(cid, {"id": cid, "name": cid, "kind": "remote", "desc": ""})
            if cid == "desktop":
                out.append(
                    {
                        **meta,
                        "priority": idx + 1,
                        "enabled": bool(ch.get("enabled", True)),
                        "online": desk_online,
                        "can_push": True,
                        "status": "connected" if desk_online else "offline",
                        "status_label": "已连上" if desk_online else "当前无打开页面",
                    }
                )
            elif cid == "wechat_openclaw":
                out.append(
                    {
                        **meta,
                        "priority": idx + 1,
                        "enabled": bool(ch.get("enabled", True)),
                        **wx_info,
                    }
                )
        return out

    def get_full_state(self, *, status_filter: str = "", notif_limit: int = 50) -> dict[str, Any]:
        policy = self.get_policy()
        in_dnd, local_time_str, tz_name = self.is_in_dnd(policy)
        settings = self.db.get_settings()
        active_groups = self.db.list_groups(include_archived=False)
        group_overrides = [
            {
                "group_id": g["id"],
                "group_name": g["name"],
                "override": str(g.get("owner_direct_contact_override") or "inherit"),
            }
            for g in active_groups
        ]
        whitelisted = [
            {
                "member_id": m["id"],
                "member_name": m["name"],
                "role_title": m.get("role_title") or "",
                "group_id": m["group_id"],
                "group_name": m.get("group_name") or "",
                "scope": m.get("direct_user_contact_scope") or "none",
            }
            for m in self.db.list_direct_contact_members()
        ]
        return {
            "policy": policy,
            "legacy_toggles": {
                "notif_cards": settings.get("notif_cards", True) is not False,
                "notif_approvals": settings.get("notif_approvals", True) is not False,
                "notif_done": settings.get("notif_done", True) is not False,
                "notif_errors": settings.get("notif_errors", True) is not False,
            },
            "runtime_clock": {
                "timezone": tz_name,
                "local_time": local_time_str,
                "in_dnd": in_dnd,
            },
            "channels_runtime": self.get_channels_runtime(policy),
            "group_overrides": group_overrides,
            "whitelisted_members": whitelisted,
            "recent_notifications": self.db.list_user_notifications(status=status_filter, limit=notif_limit),
            "l1_subtype_labels": dict(L1_SUBTYPE_LABELS_ZH),
            "tier_labels": dict(TIER_LABELS_ZH),
        }

    # -------------------- Timezone & DND Clock --------------------
    def is_in_dnd(
        self,
        policy: dict[str, Any] | None = None,
        *,
        now_dt: _dt.datetime | None = None,
    ) -> tuple[bool, str, str]:
        """Return `(in_dnd, local_hhmm, tz_name)`."""
        pol = policy or self.get_policy()
        tz_name = str(pol.get("timezone") or detect_local_timezone()).strip()
        dt_local = now_dt
        if dt_local is None:
            if ZoneInfo is not None:
                try:
                    dt_local = _dt.datetime.now(ZoneInfo(tz_name))
                except Exception:
                    dt_local = _dt.datetime.now()
            else:
                dt_local = _dt.datetime.now()
        elif dt_local.tzinfo is not None and ZoneInfo is not None:
            try:
                dt_local = dt_local.astimezone(ZoneInfo(tz_name))
            except Exception:
                pass
        local_hm = f"{dt_local.hour:02d}:{dt_local.minute:02d}"
        if not pol.get("dnd_enabled"):
            return False, local_hm, tz_name
        cur_m = dt_local.hour * 60 + dt_local.minute
        start_m = _parse_hhmm_minutes(str(pol.get("dnd_start") or "23:00"))
        end_m = _parse_hhmm_minutes(str(pol.get("dnd_end") or "08:00"))
        if start_m == end_m:
            return False, local_hm, tz_name
        if start_m < end_m:
            in_dnd = start_m <= cur_m < end_m
        else:
            # Overnight wrap, e.g. 23:00 -> 08:00
            in_dnd = cur_m >= start_m or cur_m < end_m
        return in_dnd, local_hm, tz_name

    # -------------------- Global Short-Code Allocator & Parser --------------------
    def get_group_short_prefix(self, group_id: str) -> str:
        gid = str(group_id or "").strip()
        if not gid or gid == "butler":
            return "G"
        state = self.db.get_settings().get("user_comm_codes")
        if not isinstance(state, dict):
            state = {}
        prefixes = dict(state.get("group_prefixes") or {})
        counters = dict(state.get("group_counters") or {})
        if gid not in prefixes:
            used = set(prefixes.values())
            idx = 0
            cand = _index_to_group_prefix(idx)
            while cand in used:
                idx += 1
                cand = _index_to_group_prefix(idx)
            prefixes[gid] = cand
            self.db.set_setting("user_comm_codes", {"group_prefixes": prefixes, "group_counters": counters})
        return str(prefixes[gid])

    def allocate_short_code(self, group_id: str) -> str:
        gid = str(group_id or "").strip() or "butler"
        prefix = self.get_group_short_prefix(gid)
        state = self.db.get_settings().get("user_comm_codes")
        if not isinstance(state, dict):
            state = {}
        prefixes = dict(state.get("group_prefixes") or {})
        counters = dict(state.get("group_counters") or {})
        if gid != "butler" and gid not in prefixes:
            prefixes[gid] = prefix
        nxt = int(counters.get(gid) or 0) + 1
        counters[gid] = nxt
        self.db.set_setting("user_comm_codes", {"group_prefixes": prefixes, "group_counters": counters})
        return f"{prefix}{nxt}"

    def parse_short_code_reply(self, text: str) -> tuple[str, str]:
        """Extract leading global short code (`A1 选 1` -> `('A1', '选 1')`). Returns `('', text)` if absent."""
        raw = (text or "").strip()
        if not raw:
            return "", ""
        m = SHORT_CODE_PREFIX_RE.match(raw)
        if not m:
            return "", raw
        code = m.group(1).upper()
        rest = (m.group(2) or "").strip()
        return code, rest

    # -------------------- 4-Tier Permission Gate (Hard Code Enforcement) --------------------
    def authorize_caller(
        self,
        *,
        caller_role: str,
        caller_id: str = "",
        group_id: str = "",
        tier: str = "L2",
        l1_subtype: str = "",
        policy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pol = policy or self.get_policy()
        role = str(caller_role or "worker").strip().lower()
        tier_u = str(tier or "L2").strip().upper()

        if role in ("butler", "system"):
            return {
                "decision": "allow_direct",
                "allowed_channel_scope": "all",
                "audit_in_group": False,
                "bypassed_l1": False,
                "reason": "全局管家或系统默认拥有联系用户权限",
            }

        if role == "owner":
            temp_sc = self._temp_direct_contact_scopes.get(str(caller_id or "").strip(), "")
            if temp_sc in ("desktop", "all"):
                return {
                    "decision": "allow_direct",
                    "allowed_channel_scope": temp_sc,
                    "audit_in_group": False,
                    "bypassed_l1": False,
                    "reason": "本次任务已获用户临时放行群主直联权限（任务结束后自动收回）",
                }
            grp = self.db.get_group(group_id) if group_id else None
            override = str((grp or {}).get("owner_direct_contact_override") or "inherit")
            if override == "allow":
                owner_allowed = True
            elif override == "butler":
                owner_allowed = False
            else:
                owner_allowed = bool(pol.get("allow_owner_direct_contact", True))

            if owner_allowed:
                return {
                    "decision": "allow_direct",
                    "allowed_channel_scope": "all",
                    "audit_in_group": False,
                    "bypassed_l1": False,
                    "reason": "已开启协作群主直接联系权限",
                }

            allowed_l1 = list(pol.get("owner_blocked_allow_l1_types") or [])
            if tier_u == "L1" and l1_subtype and l1_subtype in allowed_l1:
                sub_lbl = L1_SUBTYPE_LABELS_ZH.get(l1_subtype, l1_subtype)
                return {
                    "decision": "allow_direct",
                    "allowed_channel_scope": "all",
                    "audit_in_group": False,
                    "bypassed_l1": True,
                    "reason": f"触发紧急阻断例外放行（{sub_lbl}），直接提醒用户",
                }

            return {
                "decision": "reroute_to_butler",
                "allowed_channel_scope": "none",
                "audit_in_group": False,
                "bypassed_l1": False,
                "reason": "当前设置不允许该协作群主直接联系用户，已转交全局管家结合时区、免打扰与偏好判断",
            }

        # Ordinary / PM / temporary member: hard-blocked unless explicitly whitelisted in member settings
        member = self.db.get_member(caller_id) if caller_id else None
        temp_sc = self._temp_direct_contact_scopes.get(str(caller_id or "").strip(), "")
        scope = temp_sc if temp_sc in ("desktop", "all") else str((member or {}).get("direct_user_contact_scope") or "none").strip().lower()
        if scope in ("desktop", "all"):
            return {
                "decision": "allow_direct",
                "allowed_channel_scope": scope,
                "audit_in_group": True,
                "bypassed_l1": False,
                "reason": f"该成员已由用户单独放行直联（范围：{'仅桌面' if scope == 'desktop' else '桌面与远程'}，往来将留痕群聊）",
            }
        return {
            "decision": "blocked",
            "allowed_channel_scope": "none",
            "audit_in_group": False,
            "bypassed_l1": False,
            "reason": "普通成员默认不能直接调用「联系用户」。请把进度、问题与建议汇报给本群群主，由群主汇总后再联系用户；如需单独放行，请用户在成员设置中开启直联白名单。",
        }

    # -------------------- Payload Validation & Channel Formatting --------------------
    def validate_contact_payload(
        self,
        *,
        tier: str,
        title: str,
        body: str,
        action_type: str,
        options: list[dict[str, Any]] | None = None,
    ) -> tuple[bool, str]:
        t = str(tier or "").strip().upper()
        if t not in VALID_TIERS:
            return False, "缺少有效的重要级别（必须为 L1 紧急阻断 / L2 需要拍板 / L3 阶段进展）"
        if not str(title or "").strip():
            return False, "缺少简明标题（title）"
        if not str(body or "").strip():
            return False, "缺少一句话事实说明（body）"
        act = str(action_type or "").strip().lower()
        if act not in VALID_ACTION_TYPES:
            return False, "缺少需要用户做什么的动作类型（必须为 info / choice / confirm / approval）"
        if act == "choice":
            valid_opts = [o for o in (options or []) if isinstance(o, dict) and (o.get("label") or o.get("title") or o.get("id"))]
            if len(valid_opts) < 2:
                return False, "当需要用户做选择（choice）时，至少要提供 2 个清晰选项"
        return True, ""

    def _select_target_channels(
        self,
        *,
        policy: dict[str, Any],
        tier: str,
        allowed_scope: str,
    ) -> list[str]:
        runtimes = self.get_channels_runtime(policy)
        eligible: list[dict[str, Any]] = []
        for ch in runtimes:
            if not ch.get("enabled"):
                continue
            cid = ch["id"]
            if allowed_scope == "desktop" and cid != "desktop":
                continue
            if cid == "wechat_openclaw" and not ch.get("can_push"):
                continue
            eligible.append(ch)
        if not eligible:
            return []

        delivery_mode = str(policy.get("delivery_mode") or "ordered_relay")
        if delivery_mode == "broadcast_all":
            return [c["id"] for c in eligible]
        if tier == "L1" and bool(policy.get("urgent_broadcast_all", True)):
            return [c["id"] for c in eligible]

        # Ordered relay: prefer first channel that is currently online; if all enabled channels are offline, fall back to first eligible
        for ch in eligible:
            if ch.get("online"):
                return [ch["id"]]
        return [eligible[0]["id"]]

    def format_wechat_message(
        self,
        *,
        group_name: str,
        caller_name: str,
        tier: str,
        short_code: str,
        title: str,
        body: str,
        action_type: str,
        options: list[dict[str, Any]] | None = None,
    ) -> str:
        tier_lbl = TIER_LABELS_ZH.get(tier, tier)
        scope_tag = group_name or caller_name or "全局管家"
        code_tag = f" [{short_code}]" if short_code else ""
        lines = [f"【UniTable · {tier_lbl} · {scope_tag}】{code_tag}", f"{title}"]
        clean_body = (body or "").strip()
        if clean_body and clean_body != title.strip():
            lines.append(clean_body[:360])
        if options and action_type == "choice":
            for idx, opt in enumerate(options[:6], 1):
                lbl = str(opt.get("label") or opt.get("title") or opt.get("id") or f"选项 {idx}")
                rec = "（推荐）" if opt.get("recommended") else ""
                lines.append(f"{idx}. {rec}{lbl}")
            hint = f"回复「{short_code} 选 1」或「{short_code} 取消」即可远程处理。" if short_code else "回复「选 1」或「取消」即可远程处理。"
            lines.append(hint)
        elif action_type == "approval":
            hint = f"回复「{short_code} 允许」或「{short_code} 拒绝」即可远程审批。" if short_code else "回复「允许」或「拒绝」即可远程审批。"
            lines.append(hint)
        elif action_type == "confirm":
            hint = f"回复「{short_code} 确认」或「{short_code} 取消」即可远程处理。" if short_code else "回复「确认」或「取消」即可远程处理。"
            lines.append(hint)
        return "\n".join(lines)

    # -------------------- Core Unified Dispatch Entry --------------------
    async def dispatch_notification(
        self,
        *,
        caller_role: str,
        caller_id: str = "",
        caller_name: str = "",
        group_id: str = "",
        group_name: str = "",
        tier: str = "L2",
        l1_subtype: str = "",
        title: str = "",
        body: str = "",
        action_type: str = "info",
        options: list[dict[str, Any]] | None = None,
        ref_kind: str = "",
        ref_id: str = "",
        category: str = "cards",
        force_send_l3: bool = False,
        existing_notif_id: str = "",
        butler_reason: str = "",
        now_dt: _dt.datetime | None = None,
    ) -> dict[str, Any]:
        """Validate, authorize, route, deliver & audit any proactive user notification."""
        tier_u = str(tier or "L2").strip().upper()
        act_l = str(action_type or "info").strip().lower()
        clean_title = str(title or "").strip()
        clean_body = str(body or "").strip() or clean_title
        opts = [dict(o) for o in (options or []) if isinstance(o, dict)]
        if group_id and not group_name:
            g = self.db.get_group(group_id)
            if g:
                group_name = str(g.get("name") or "")

        # 1. Validate required 4 elements
        ok_v, err_v = self.validate_contact_payload(
            tier=tier_u, title=clean_title, body=clean_body, action_type=act_l, options=opts
        )
        if not ok_v:
            return {"ok": False, "status": "invalid", "error": err_v}

        policy = self.get_policy()
        # 2. Hard permission check
        auth = self.authorize_caller(
            caller_role=caller_role,
            caller_id=caller_id,
            group_id=group_id,
            tier=tier_u,
            l1_subtype=l1_subtype,
            policy=policy,
        )

        # Allocate short code for actionable cards/approvals early so even rerouted/deferred records keep stable ID
        short_code = ""
        if existing_notif_id:
            prev = self.db.get_user_notification(existing_notif_id)
            if prev and prev.get("short_code"):
                short_code = prev["short_code"]
        if not short_code and act_l in ("choice", "confirm", "approval"):
            if ref_id:
                existing_ref = self.db.get_notification_by_ref(ref_id, active_only=True)
                if existing_ref and existing_ref.get("short_code"):
                    short_code = existing_ref["short_code"]
            if not short_code:
                short_code = self.allocate_short_code(group_id or "butler")

        if auth["decision"] == "blocked":
            rec = self.db.add_user_notification(
                {
                    "short_code": "",
                    "group_id": group_id,
                    "group_name": group_name,
                    "caller_role": caller_role,
                    "caller_id": caller_id,
                    "caller_name": caller_name,
                    "tier": tier_u,
                    "l1_subtype": l1_subtype,
                    "title": clean_title,
                    "body": clean_body,
                    "action_type": act_l,
                    "options": opts,
                    "ref_kind": ref_kind,
                    "ref_id": ref_id,
                    "status": "blocked",
                    "delivery_log": [{"channel": "gate", "status": "blocked", "detail": auth["reason"], "at": now_iso()}],
                    "butler_reason": auth["reason"],
                }
            )
            self._emit_updated()
            return {"ok": False, "status": "blocked", "error": auth["reason"], "notification": rec}

        if auth["decision"] == "reroute_to_butler":
            rec = self.db.add_user_notification(
                {
                    "short_code": short_code,
                    "group_id": group_id,
                    "group_name": group_name,
                    "caller_role": caller_role,
                    "caller_id": caller_id,
                    "caller_name": caller_name,
                    "tier": tier_u,
                    "l1_subtype": l1_subtype,
                    "title": clean_title,
                    "body": clean_body,
                    "action_type": act_l,
                    "options": opts,
                    "ref_kind": ref_kind,
                    "ref_id": ref_id,
                    "status": "rerouted_butler",
                    "delivery_log": [{"channel": "butler_escalation", "status": "rerouted", "detail": auth["reason"], "at": now_iso()}],
                    "butler_reason": auth["reason"],
                }
            )
            self._emit_updated()
            # Trigger Scheme C background event asynchronously (never block owner receipt!)
            event_run_id = ""
            if self._butler_hub:
                in_dnd, local_hm, tz_name = self.is_in_dnd(policy, now_dt=now_dt)
                snap = {
                    "notification_id": rec["id"],
                    "short_code": short_code,
                    "group_id": group_id,
                    "group_name": group_name,
                    "caller_name": caller_name,
                    "tier": tier_u,
                    "l1_subtype": l1_subtype,
                    "title": clean_title,
                    "body": clean_body,
                    "action_type": act_l,
                    "options": opts,
                    "ref_kind": ref_kind,
                    "ref_id": ref_id,
                    "user_timezone": tz_name,
                    "local_time": local_hm,
                    "in_dnd": in_dnd,
                    "dnd_window": f"{policy.get('dnd_start')}–{policy.get('dnd_end')}" if policy.get("dnd_enabled") else "未开启",
                    "recent_1h_sent_count": self.db.count_recent_user_notifications(minutes=60),
                }
                event_run_id = self._butler_hub.schedule_background_event("owner_contact_escalation", snap, group_id=group_id)
            receipt = f"已转交全局管家处理（编号 {short_code or rec['id']}），管家将结合你的时区、免打扰设置与个人偏好决定立即提醒还是收入下次简报。"
            return {
                "ok": True,
                "status": "rerouted_butler",
                "short_code": short_code,
                "receipt": receipt,
                "event_run_id": event_run_id,
                "notification": rec,
            }

        # 3. Tier L3 default non-intrusive batching (unless explicitly sent as a digest / forced)
        if tier_u == "L3" and not force_send_l3:
            rec = self._upsert_notification_record(
                existing_notif_id=existing_notif_id,
                payload={
                    "short_code": short_code,
                    "group_id": group_id,
                    "group_name": group_name,
                    "caller_role": caller_role,
                    "caller_id": caller_id,
                    "caller_name": caller_name,
                    "tier": tier_u,
                    "l1_subtype": l1_subtype,
                    "title": clean_title,
                    "body": clean_body,
                    "action_type": act_l,
                    "options": opts,
                    "ref_kind": ref_kind,
                    "ref_id": ref_id,
                    "status": "deferred_digest",
                    "delivery_log": [{"channel": "digest_queue", "status": "deferred", "detail": "阶段进展默认不逐条打扰，已收入全局管家简报", "at": now_iso()}],
                    "butler_reason": butler_reason or "第三档阶段进展，默认收入定时简报或远程问询答复",
                },
            )
            self._emit_updated()
            return {
                "ok": True,
                "status": "deferred_digest",
                "short_code": short_code,
                "receipt": "阶段进展已记录，将纳入全局管家简报（不单独弹窗打扰）。",
                "notification": rec,
            }

        # 4. Timezone & Do-Not-Disturb clock check
        in_dnd, local_hm, tz_name = self.is_in_dnd(policy, now_dt=now_dt)
        if in_dnd and not (tier_u == "L1" and bool(policy.get("dnd_allow_l1", True))):
            dnd_note = f"当前处于免打扰时段（{tz_name} {local_hm}），已静默暂存待免打扰结束后汇总通知"
            rec = self._upsert_notification_record(
                existing_notif_id=existing_notif_id,
                payload={
                    "short_code": short_code,
                    "group_id": group_id,
                    "group_name": group_name,
                    "caller_role": caller_role,
                    "caller_id": caller_id,
                    "caller_name": caller_name,
                    "tier": tier_u,
                    "l1_subtype": l1_subtype,
                    "title": clean_title,
                    "body": clean_body,
                    "action_type": act_l,
                    "options": opts,
                    "ref_kind": ref_kind,
                    "ref_id": ref_id,
                    "status": "deferred_digest",
                    "delivery_log": [{"channel": "dnd_hold", "status": "deferred", "detail": dnd_note, "at": now_iso()}],
                    "butler_reason": butler_reason or dnd_note,
                },
            )
            self._emit_updated()
            return {
                "ok": True,
                "status": "deferred_digest",
                "short_code": short_code,
                "receipt": dnd_note,
                "notification": rec,
            }

        # 5. Select channels & deliver
        target_channels = self._select_target_channels(
            policy=policy,
            tier=tier_u,
            allowed_scope=auth["allowed_channel_scope"],
        )
        delivery_log: list[dict[str, Any]] = []
        sent_channels: list[str] = []

        # Respect legacy desktop category toggle if desktop is selected
        settings = self.db.get_settings()
        legacy_key_map = {"cards": "notif_cards", "approvals": "notif_approvals", "done": "notif_done", "errors": "notif_errors"}
        desktop_cat_ok = settings.get(legacy_key_map.get(category, "notif_cards"), True) is not False

        for ch_id in target_channels:
            if ch_id == "desktop":
                if not desktop_cat_ok and tier_u != "L1":
                    delivery_log.append({"channel": "desktop", "status": "skipped", "detail": "该类桌面提醒开关已关闭", "at": now_iso()})
                    continue
                if self._broadcaster:
                    self._broadcaster(
                        {
                            "type": "system_notif",
                            "category": category,
                            "title": f"[{short_code}] {clean_title}" if short_code else clean_title,
                            "body": clean_body[:240],
                            "group_id": group_id,
                            "short_code": short_code,
                            "tier": tier_u,
                        }
                    )
                self._maybe_trigger_macos_notification(
                    title=f"[{short_code}] {clean_title}" if short_code else clean_title,
                    body=clean_body[:160],
                )
                sent_channels.append("desktop")
                delivery_log.append({"channel": "desktop", "status": "sent", "detail": "已发送至本机桌面端", "at": now_iso()})
            elif ch_id == "wechat_openclaw" and self._external_tools:
                wx_text = self.format_wechat_message(
                    group_name=group_name,
                    caller_name=caller_name,
                    tier=tier_u,
                    short_code=short_code,
                    title=clean_title,
                    body=clean_body,
                    action_type=act_l,
                    options=opts,
                )
                creds = self._external_tools._get_wechat_credentials()
                owner_uid = str(creds.get("ilink_user_id") or "")
                if owner_uid:
                    res_wx = await self._external_tools.send_wechat_text(
                        to_user_id=owner_uid,
                        text=wx_text,
                        actor=caller_name or "思流提醒",
                    )
                    if res_wx.get("ok"):
                        sent_channels.append("wechat_openclaw")
                        delivery_log.append({"channel": "wechat_openclaw", "status": "sent", "detail": "已通过微信送达", "at": now_iso()})
                    else:
                        delivery_log.append({"channel": "wechat_openclaw", "status": "failed", "detail": str(res_wx.get("error") or "发送失败"), "at": now_iso()})

        final_status = "sent" if sent_channels else "deferred_digest"
        if not sent_channels and not delivery_log:
            delivery_log.append({"channel": "none", "status": "deferred", "detail": "当前没有已启用且可用的通知渠道", "at": now_iso()})

        rec = self._upsert_notification_record(
            existing_notif_id=existing_notif_id,
            payload={
                "short_code": short_code,
                "group_id": group_id,
                "group_name": group_name,
                "caller_role": caller_role,
                "caller_id": caller_id,
                "caller_name": caller_name,
                "tier": tier_u,
                "l1_subtype": l1_subtype,
                "title": clean_title,
                "body": clean_body,
                "action_type": act_l,
                "options": opts,
                "ref_kind": ref_kind,
                "ref_id": ref_id,
                "status": final_status,
                "delivery_log": delivery_log,
                "butler_reason": butler_reason or auth["reason"],
            },
        )

        # 6. Mandatory parent-group audit trail for whitelisted ordinary members (`S17-v0.1` Ch 3.1 / User 5.3)
        if auth.get("audit_in_group") and group_id and sent_channels:
            self._record_direct_member_audit_in_group(
                group_id=group_id,
                member_id=caller_id,
                member_name=caller_name or "直联成员",
                direction="outbound",
                channels=sent_channels,
                short_code=short_code,
                title=clean_title,
                body=clean_body,
            )

        self._emit_updated()
        ch_names = "、".join(CHANNEL_META.get(c, {}).get("name", c) for c in sent_channels) or "暂存队列"
        return {
            "ok": True,
            "status": final_status,
            "short_code": short_code,
            "delivered_channels": sent_channels,
            "receipt": f"已通过 {ch_names} 送达用户" + (f"（全局编号 {short_code}）" if short_code else ""),
            "notification": rec,
        }

    def _upsert_notification_record(self, *, existing_notif_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if existing_notif_id:
            prev = self.db.get_user_notification(existing_notif_id)
            if prev:
                merged_log = list(prev.get("delivery_log") or []) + list(payload.get("delivery_log") or [])
                upd = self.db.update_user_notification(
                    existing_notif_id,
                    {
                        "short_code": payload.get("short_code") or prev.get("short_code") or "",
                        "status": payload.get("status") or "sent",
                        "delivery_log": merged_log,
                        "butler_reason": payload.get("butler_reason") or prev.get("butler_reason") or "",
                        "title": payload.get("title") or prev.get("title") or "",
                        "body": payload.get("body") or prev.get("body") or "",
                    },
                )
                if upd:
                    return upd
        return self.db.add_user_notification(payload)

    def _record_direct_member_audit_in_group(
        self,
        *,
        group_id: str,
        member_id: str,
        member_name: str,
        direction: str,
        channels: list[str],
        short_code: str,
        title: str,
        body: str,
    ) -> dict[str, Any] | None:
        grp = self.db.get_group(group_id)
        if not grp:
            return None
        ch_label = "微信" if "wechat_openclaw" in channels else "桌面"
        if direction == "outbound":
            txt = f"【直联提醒用户{f' · {short_code}' if short_code else ''}】{title}\n{body}"
            sender_id = member_id or "system"
            sender_name = member_name
            sender_role = f"成员直联留痕 · 发往{ch_label}"
        else:
            txt = f"【用户通过{ch_label}直接回复 @{member_name}{f' · {short_code}' if short_code else ''}】\n{body}"
            sender_id = "user"
            sender_name = "我"
            sender_role = f"成员直联留痕 · 来自{ch_label}"

        msg = self.db.add_message(
            {
                "group_id": group_id,
                "sender_id": sender_id,
                "sender_name": sender_name,
                "sender_role": sender_role,
                "kind": "chat",
                "text": txt,
                "exec_meta": {
                    "direct_user_audit": True,
                    "direction": direction,
                    "channels": list(channels),
                    "short_code": short_code,
                    "member_id": member_id,
                    "member_name": member_name,
                },
            }
        )
        if self._orch:
            try:
                self._orch._append_and_emit_message(grp, msg)
            except Exception:
                pass
        return msg

    def record_remote_reply_audit_if_needed(
        self,
        *,
        notif: dict[str, Any] | None,
        user_reply_text: str,
        via_channel: str = "wechat_openclaw",
    ) -> dict[str, Any] | None:
        """If user replied remotely to a whitelisted ordinary member's notification, record full reply back to its group (`S17-v0.1` Ch 3.1)."""
        if not notif:
            return None
        role = str(notif.get("caller_role") or "").lower()
        gid = str(notif.get("group_id") or "")
        if role not in ("worker", "pm") or not gid:
            return None
        return self._record_direct_member_audit_in_group(
            group_id=gid,
            member_id=str(notif.get("caller_id") or ""),
            member_name=str(notif.get("caller_name") or "直联成员"),
            direction="inbound",
            channels=[via_channel],
            short_code=str(notif.get("short_code") or ""),
            title=str(notif.get("title") or ""),
            body=str(user_reply_text or "").strip(),
        )

    def mark_handled(
        self,
        *,
        ref_id: str = "",
        short_code: str = "",
        handled_via: str = "desktop",
    ) -> dict[str, Any] | None:
        target: dict[str, Any] | None = None
        if short_code:
            target = self.db.get_notification_by_short_code(short_code, active_only=True)
        if not target and ref_id:
            target = self.db.get_notification_by_ref(ref_id, active_only=True)
        if not target:
            return None
        log = list(target.get("delivery_log") or [])
        log.append({"channel": handled_via, "status": "handled", "detail": f"已在 {handled_via} 处理完成", "at": now_iso()})
        upd = self.db.update_user_notification(target["id"], {"status": "handled", "delivery_log": log})
        self._emit_updated()
        return upd

    def _maybe_trigger_macos_notification(self, *, title: str, body: str) -> None:
        """Fire non-blocking OS desktop notification on macOS / Linux / Windows when user is away from desktop."""
        import shutil
        import sys

        if (
            os.environ.get("SILIU_DISABLE_OSASCRIPT")
            or os.environ.get("UNITABLE_DISABLE_OS_NOTIF")
            or "unittest" in sys.modules
        ):
            return
        # Only pop native OS banner if browser tab hasn't sent a recent active presence ping within 45s
        if self._last_desktop_presence_at and (time.time() - self._last_desktop_presence_at) < 45.0:
            return
        clean_t = " ".join((title or "UniTable Reminder").splitlines()).strip()[:80]
        clean_b = " ".join((body or "").splitlines()).strip()[:140]

        try:
            if sys.platform == "darwin":
                safe_t = clean_t.replace("\\", "\\\\").replace('"', '\\"')
                safe_b = clean_b.replace("\\", "\\\\").replace('"', '\\"')
                script = f'display notification "{safe_b}" with title "{safe_t}"'
                asyncio.create_task(self._run_os_notif_quiet(["osascript", "-e", script]))
            elif sys.platform.startswith("linux"):
                if shutil.which("notify-send"):
                    asyncio.create_task(self._run_os_notif_quiet(["notify-send", "--app-name=UniTable", clean_t, clean_b]))
            elif sys.platform == "win32":
                ps_bin = shutil.which("powershell") or shutil.which("pwsh")
                if ps_bin:
                    ps_t = clean_t.replace("'", "''")
                    ps_b = clean_b.replace("'", "''")
                    ps_script = (
                        "Add-Type -AssemblyName System.Windows.Forms; "
                        "$n = New-Object System.Windows.Forms.NotifyIcon; "
                        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                        "$n.Visible = $true; "
                        f"$n.ShowBalloonTip(3000, '{ps_t}', '{ps_b}', [System.Windows.Forms.ToolTipIcon]::Info); "
                        "Start-Sleep -Milliseconds 1500; $n.Dispose()"
                    )
                    asyncio.create_task(
                        self._run_os_notif_quiet([ps_bin, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script])
                    )
        except Exception:
            pass

    _maybe_trigger_desktop_notification = _maybe_trigger_macos_notification

    async def _run_os_notif_quiet(self, argv: list[str]) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=3.5)
        except Exception:
            pass

    async def _run_osascript_quiet(self, script: str) -> None:
        await self._run_os_notif_quiet(["osascript", "-e", script])

    async def process_periodic_maintenance(
        self,
        *,
        now_ts: float | None = None,
        now_dt: _dt.datetime | None = None,
    ) -> dict[str, Any]:
        """S17 Phase-2: Escalate unhandled ordered-relay notifications after `relay_wait_seconds` & flush post-DND digests."""
        policy = self.get_policy()
        in_dnd, local_hm, _ = self.is_in_dnd(policy, now_dt=now_dt)
        relayed_count = 0
        flushed_digest_count = 0

        # 1. Ordered-relay escalation: if sent to first channel and unhandled past `relay_wait_seconds`, relay to next channel
        if not in_dnd and policy.get("delivery_mode") == "ordered_relay":
            wait_sec = max(60, int(policy.get("relay_wait_seconds") or 180))
            cur_ts = now_ts if now_ts is not None else time.time()
            runtimes = self.get_channels_runtime(policy)
            enabled_Map = {c["id"]: c for c in runtimes if c.get("enabled")}
            ordered_ids = [c["id"] for c in runtimes if c.get("enabled")]

            if len(ordered_ids) >= 2:
                sent_rows = self.db.list_user_notifications(status="sent", limit=40)
                for row in sent_rows:
                    if row.get("action_type") not in ("choice", "confirm", "approval"):
                        continue
                    dlog = list(row.get("delivery_log") or [])
                    tried = {str(x.get("channel") or "") for x in dlog if x.get("status") in ("sent", "relayed")}
                    next_ch = next((cid for cid in ordered_ids if cid not in tried), None)
                    if not next_ch:
                        continue
                    # Parse row created_at / updated_at age
                    created_str = str(row.get("updated_at") or row.get("created_at") or "")
                    try:
                        row_ts = _dt.datetime.strptime(created_str[:19], "%Y-%m-%d %H:%M:%S").timestamp()
                    except Exception:
                        row_ts = cur_ts
                    if (cur_ts - row_ts) < wait_sec:
                        continue

                    if next_ch == "wechat_openclaw" and self._external_tools and enabled_Map.get("wechat_openclaw", {}).get("can_push"):
                        creds = self._external_tools._get_wechat_credentials()
                        owner_uid = str(creds.get("ilink_user_id") or "")
                        if owner_uid:
                            wx_txt = self.format_wechat_message(
                                group_name=str(row.get("group_name") or ""),
                                caller_name=str(row.get("caller_name") or "全局管家"),
                                tier=str(row.get("tier") or "L2"),
                                short_code=str(row.get("short_code") or ""),
                                title=str(row.get("title") or ""),
                                body=str(row.get("body") or ""),
                                action_type=str(row.get("action_type") or "confirm"),
                                options=list(row.get("options") or []),
                            )
                            res_wx = await self._external_tools.send_wechat_text(
                                to_user_id=owner_uid,
                                text=wx_txt,
                                actor="按序接力提醒",
                            )
                            if res_wx.get("ok"):
                                dlog.append({"channel": "wechat_openclaw", "status": "relayed", "detail": "桌面超时未处理，已按序接力至微信", "at": now_iso()})
                                self.db.update_user_notification(row["id"], {"delivery_log": dlog})
                                relayed_count += 1
                    elif next_ch == "desktop" and self._broadcaster:
                        sc = str(row.get("short_code") or "")
                        t_str = f"[{sc}] {row.get('title', '')}" if sc else str(row.get("title") or "")
                        self._broadcaster(
                            {
                                "type": "system_notif",
                                "category": "cards",
                                "title": t_str,
                                "body": str(row.get("body") or "")[:240],
                                "group_id": str(row.get("group_id") or ""),
                                "short_code": sc,
                                "tier": str(row.get("tier") or "L2"),
                            }
                        )
                        dlog.append({"channel": "desktop", "status": "relayed", "detail": "前序渠道未处理，已按序接力至桌面", "at": now_iso()})
                        self.db.update_user_notification(row["id"], {"delivery_log": dlog})
                        relayed_count += 1

        # 2. Flush DND-held notifications once Do-Not-Disturb ends (or at scheduled `digest_times`)
        if not in_dnd:
            deferred = self.db.list_user_notifications(status="deferred_digest", limit=40)
            dnd_held = [
                n
                for n in deferred
                if any(x.get("channel") == "dnd_hold" for x in (n.get("delivery_log") or []))
                or local_hm in set(policy.get("digest_times") or [])
            ]
            if dnd_held:
                summary_lines = [
                    f"• {('[' + n['short_code'] + '] ') if n.get('short_code') else ''}{n.get('group_name') or '全局'}：{n.get('title','')}"
                    for n in dnd_held[:8]
                ]
                if self._broadcaster:
                    self._broadcaster(
                        {
                            "type": "system_notif",
                            "category": "done",
                            "title": f"免打扰结束 / 阶段简报（共 {len(dnd_held)} 条）",
                            "body": "\n".join(summary_lines)[:240],
                            "group_id": "",
                            "tier": "L2",
                        }
                    )
                for n in dnd_held:
                    dlog = list(n.get("delivery_log") or [])
                    dlog.append({"channel": "digest_flush", "status": "sent", "detail": "已随免打扰结束/定时简报汇总发送", "at": now_iso()})
                    self.db.update_user_notification(n["id"], {"status": "sent", "delivery_log": dlog})
                    flushed_digest_count += 1

        if relayed_count or flushed_digest_count:
            self._emit_updated()
        return {"relayed_count": relayed_count, "flushed_digest_count": flushed_digest_count}

    async def test_channel(self, channel_id: str) -> dict[str, Any]:
        cid = str(channel_id or "").strip()
        if cid == "desktop":
            if self._broadcaster:
                self._broadcaster(
                    {
                        "type": "system_notif",
                        "category": "cards",
                        "title": "UniTable 桌面通道测试",
                        "body": "本机桌面通知连通正常。",
                        "group_id": "",
                        "tier": "L2",
                    }
                )
            return {"ok": True, "channel_id": "desktop", "message": "已向本机桌面发送测试提醒"}
        if cid == "wechat_openclaw":
            if not self._external_tools:
                return {"ok": False, "channel_id": cid, "error": "微信通道模块未初始化"}
            res = await self._external_tools.send_wechat_test("【UniTable · 通道测试】微信远程联系通道连通正常。")
            return {"ok": bool(res.get("ok")), "channel_id": cid, "message": res.get("summary") or "已发送微信测试消息", "error": res.get("error") or ""}
        return {"ok": False, "channel_id": cid, "error": f"不支持的通道：{cid}"}
