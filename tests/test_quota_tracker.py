"""Offline tests for Phase 1: Unified Official Account Quota & Reset Window Tracker."""

from __future__ import annotations

import asyncio
import json
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

import server as server_mod
from unitable.db import UniTableDB
from unitable.quota_tracker import (
    DEFAULT_RESERVE_FLOOR_PCT,
    evaluate_quota_view,
    match_pool_for_model,
    merge_quota_preserving_config,
    parse_antigravity_usage_json,
    parse_api_response_headers,
    parse_claude_rate_limit_event,
    parse_codex_rate_limits,
    parse_rate_limit_error,
    summarize_softwares_quota_for_agent,
)
from unitable.tool_gateway import PlatformScope, PlatformToolGateway


class QuotaTrackerUnitTests(unittest.TestCase):
    def test_parse_codex_rate_limits_and_5h_recovery(self) -> None:
        now = 1766800000.0
        payload = {
            "rateLimits": {
                "primary": {"usedPercent": 40, "resetsAt": now + 3600, "limitWindowSeconds": 18000},
                "secondary": {"usedPercent": 20, "resetsAt": now + 86400 * 3, "limitWindowSeconds": 604800},
            }
        }
        q = parse_codex_rate_limits(payload, now_ts=now)
        self.assertIsNotNone(q)
        assert q is not None
        self.assertTrue(q["supported"])
        self.assertEqual(q["quota_kind"], "window_pct")
        self.assertEqual(q["remaining_5h_pct"], 60)
        self.assertEqual(q["remaining_7d_pct"], 80)
        self.assertEqual(q["resets_5h_at"], now + 3600)
        self.assertEqual(q["resets_7d_at"], now + 86400 * 3)
        self.assertFalse(q["five_hour_recovered"])
        self.assertEqual(q["window_5h_status"], "active")
        self.assertEqual(q["reserve_floor_pct"], DEFAULT_RESERVE_FLOOR_PCT)

        # Once current time passes resets_5h_at, evaluate_quota_view marks 5h recovered!
        later = evaluate_quota_view(q, now_ts=now + 3700)
        self.assertTrue(later["five_hour_recovered"])
        self.assertEqual(later["window_5h_status"], "recovered")
        self.assertEqual(later["remaining_5h_pct"], 100)

    def test_parse_antigravity_multi_pool_usage_json(self) -> None:
        now = 1766800000.0
        sample = json.dumps(
            {
                "status": "SUCCESS",
                "command": {
                    "name": "usage",
                    "data": {
                        "groups": [
                            {
                                "name": "Gemini Models",
                                "description": "Models within this group: Gemini Neon, Gemini Flash",
                                "buckets": [
                                    {
                                        "id": "gemini-weekly",
                                        "window": "weekly",
                                        "remaining_fraction": 0.713,
                                        "reset_time": "2026-12-28T12:24:48Z",
                                    },
                                    {
                                        "id": "gemini-5h",
                                        "window": "5h",
                                        "remaining_fraction": 0.868,
                                        "reset_time": "2026-12-27T07:03:44Z",
                                    },
                                ],
                            },
                            {
                                "name": "Claude and GPT models",
                                "description": "Models within this group: Claude Sonnet, Claude Opus",
                                "buckets": [
                                    {
                                        "id": "3p-weekly",
                                        "window": "weekly",
                                        "remaining_fraction": 0,
                                        "reset_time": "2026-12-28T12:23:10Z",
                                    },
                                    {
                                        "id": "3p-5h",
                                        "window": "5h",
                                        "disabled": True,
                                        "remaining_fraction": 1,
                                    },
                                ],
                            },
                        ]
                    },
                },
            }
        )
        q = parse_antigravity_usage_json(sample, now_ts=now)
        self.assertIsNotNone(q)
        assert q is not None
        self.assertTrue(q["supported"])
        self.assertEqual(q["source"], "official_cli")
        self.assertEqual(len(q["pools"]), 2)
        self.assertEqual(q["state"], "partial_exhausted")

        p_gem = match_pool_for_model(q, "gemini-2.5-flash")
        p_cl = match_pool_for_model(q, "claude-sonnet-4")
        self.assertIsNotNone(p_gem)
        self.assertIsNotNone(p_cl)
        assert p_gem is not None and p_cl is not None
        self.assertEqual(p_gem["name"], "Gemini Models")
        self.assertEqual(p_gem["remaining_5h_pct"], 87)
        self.assertEqual(p_gem["state"], "available")
        self.assertEqual(p_cl["name"], "Claude and GPT models")
        self.assertTrue(p_cl["five_hour_disabled"])
        self.assertEqual(p_cl["window_5h_status"], "blocked_by_weekly")
        self.assertEqual(p_cl["state"], "exhausted")

    def test_parse_claude_rate_limit_event_both_formats(self) -> None:
        now = 1766800000.0
        ev_a = {
            "type": "result",
            "rate_limits": {
                "five_hour": {"used_percentage": 85.0, "resets_at": now + 1800},
                "seven_day": {"used_percentage": 30.0, "resets_at": now + 86400 * 5},
            },
        }
        qa = parse_claude_rate_limit_event(ev_a, now_ts=now)
        self.assertIsNotNone(qa)
        assert qa is not None
        self.assertEqual(qa["remaining_5h_pct"], 15)
        self.assertEqual(qa["remaining_7d_pct"], 70)
        self.assertEqual(qa["state"], "low")

        ev_b = {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "status": "rejected",
                "rateLimitType": "five_hour",
                "resetsAt": now + 2400,
            },
        }
        qb = parse_claude_rate_limit_event(ev_b, now_ts=now)
        self.assertIsNotNone(qb)
        assert qb is not None
        self.assertEqual(qb["remaining_5h_pct"], 0)
        self.assertEqual(qb["state"], "exhausted")

    def test_parse_api_response_headers_and_rate_limit_error(self) -> None:
        now = 1766800000.0
        q_rpm = parse_api_response_headers(
            {
                "x-ratelimit-limit-requests": "60",
                "x-ratelimit-remaining-requests": "42",
                "x-ratelimit-reset-requests": "30s",
                "x-ratelimit-remaining-tokens": "90000",
            },
            now_ts=now,
        )
        self.assertIsNotNone(q_rpm)
        assert q_rpm is not None
        self.assertEqual(q_rpm["quota_kind"], "rpm_header")
        self.assertEqual(q_rpm["state"], "available")
        self.assertEqual(q_rpm["rate_limit"]["requests_remaining"], 42)

        q_err = parse_rate_limit_error(
            "429 Usage limit reached. Try again in 2 hours 15 minutes.",
            now_ts=now,
        )
        self.assertIsNotNone(q_err)
        assert q_err is not None
        self.assertEqual(q_err["state"], "exhausted")
        self.assertEqual(q_err["remaining_5h_pct"], 0)
        self.assertAlmostEqual(q_err["resets_5h_at"], now + 8100.0, delta=2.0)

        # Unrelated error must not fabricate quota
        self.assertIsNone(parse_rate_limit_error("Connection refused by host", now_ts=now))
        # Rate-limit error with no timestamp and no prior tracked window must not invent a fake timer
        self.assertIsNone(parse_rate_limit_error("429 Too Many Requests", now_ts=now))

    def test_merge_preserves_reserve_floor_and_db_upsert(self) -> None:
        now = 1766800000.0
        prev = {
            "supported": True,
            "quota_kind": "window_pct",
            "remaining_5h_pct": 80,
            "remaining_7d_pct": 70,
            "resets_5h_at": now + 3600,
            "reserve_floor_pct": 25,
        }
        merged = merge_quota_preserving_config(
            prev,
            {
                "supported": True,
                "quota_kind": "window_pct",
                "remaining_5h_pct": 50,
                "resets_5h_at": now + 3000,
            },
            now_ts=now,
        )
        self.assertEqual(merged["reserve_floor_pct"], 25)
        self.assertEqual(merged["remaining_5h_pct"], 50)
        self.assertEqual(merged["remaining_7d_pct"], 70)

        # Unsupported probe does not erase reserve_floor_pct or previously observed quota
        kept = merge_quota_preserving_config(prev, {"supported": False}, now_ts=now)
        self.assertTrue(kept["supported"])
        self.assertEqual(kept["reserve_floor_pct"], 25)

    def test_gateway_account_quota_status_and_server_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = pathlib.Path(td)
            srv = server_mod.V5AppServer(data_dir, auto_scan_on_boot=False)
            try:
                now = time.time()
                srv.db.upsert_software(
                    {
                        "id": "codex",
                        "name": "Codex",
                        "kind": "codex_app_server",
                        "status": "connected",
                        "models": ["gpt-5.4"],
                        "default_model": "gpt-5.4",
                        "quota": parse_codex_rate_limits(
                            {
                                "primary": {"usedPercent": 25, "resetsAt": now + 5400, "limitWindowSeconds": 18000},
                                "secondary": {"usedPercent": 10, "resetsAt": now + 86400 * 4, "limitWindowSeconds": 604800},
                            },
                            now_ts=now,
                        ),
                    }
                )
                srv.db.upsert_software(
                    {
                        "id": "custom-cli",
                        "name": "Custom CLI",
                        "kind": "custom_cli",
                        "status": "connected",
                        "models": ["local-1"],
                        "default_model": "local-1",
                        "quota": {"supported": False},
                    }
                )

                # Tool gateway check (read-only, secret-free)
                gw = PlatformToolGateway(srv.db, data_dir)
                scope = PlatformScope(scope_kind="global_control", scope_id="butler", actor_role="butler")
                tool_names = [t["name"] for t in gw.list_tools_for_scope(scope)]
                self.assertIn("account_quota_status", tool_names)
                res_tool = gw.call_tool(scope, "account_quota_status", {})
                self.assertTrue(res_tool["ok"])
                self.assertIn("Codex", res_tool["text"])
                self.assertIn("暂不支持额度读取", res_tool["text"])

                # PATCH quota-config updates reserve_floor_pct (clamped 0..50)
                st_ok, body_ok = asyncio.run(
                    srv.route_api("PATCH", "/api/softwares/codex/quota-config", {}, {"reserve_floor_pct": 22})
                )
                self.assertEqual(st_ok, 200)
                self.assertEqual(body_ok["software"]["quota"]["reserve_floor_pct"], 22)

                # PATCH quota-config rejects unsupported software
                st_bad, body_bad = asyncio.run(
                    srv.route_api("PATCH", "/api/softwares/custom-cli/quota-config", {}, {"reserve_floor_pct": 20})
                )
                self.assertEqual(st_bad, 400)
                self.assertFalse(body_bad["ok"])

                # POST quota/refresh calls registry.refresh_quotas and preserves reserve_floor_pct
                with patch.object(srv.registry, "refresh_quotas", return_value=srv.db.list_softwares()) as mock_ref:
                    st_ref, body_ref = asyncio.run(
                        srv.route_api("POST", "/api/softwares/quota/refresh", {}, {"sw_id": "codex"})
                    )
                self.assertEqual(st_ref, 200)
                mock_ref.assert_called_once_with(sw_id="codex")
                codex_after = next(s for s in body_ref["softwares"] if s["id"] == "codex")
                self.assertEqual(codex_after["quota"]["reserve_floor_pct"], 22)
            finally:
                srv.db.close()

    def test_frontend_quota_ui_hooks_present(self) -> None:
        root = pathlib.Path(__file__).resolve().parent.parent
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="btn-swmgr-refresh-quota"', html)
        self.assertIn("/api/softwares/quota/refresh", app_js)
        self.assertIn("/quota-config", app_js)
        self.assertIn("sw-reserve-slider", app_js)
        self.assertIn("member-quota-pill", app_js)
        # Ensure we did NOT add manual recovery time input controls
        self.assertNotIn("手动补充恢复时间", app_js)


if __name__ == "__main__":
    unittest.main()
