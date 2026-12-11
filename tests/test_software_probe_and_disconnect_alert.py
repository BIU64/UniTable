"""Offline regression tests for on-demand CLI probing, non-interactive guards, and disconnect alerts."""

from __future__ import annotations

import asyncio
import pathlib
import tempfile
import unittest
from unittest import mock

import server
from unitable.db import UniTableDB
from unitable.integrations import registry as reg_mod
from unitable.integrations.registry import SoftwareRegistry


ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"


class TestSoftwareProbeAndDisconnectAlerts(unittest.TestCase):
    def test_01_gemini_cli_without_key_never_spawns_process_in_any_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                reg = SoftwareRegistry(db)
                spawned: list[list[str]] = []

                def _fake_find_exec(_cands, name):
                    return f"/fake/bin/{name}" if name == "gemini" else ""

                def _spy_run(cmd, *args, **kwargs):
                    spawned.append(list(cmd))
                    raise AssertionError(f"Should not spawn subprocess for unconfigured Gemini CLI: {cmd}")

                class _FailAcp:
                    def __init__(self, sw_id, cmd, *args, **kwargs):
                        spawned.append(list(cmd))
                        raise AssertionError(f"Should not spawn ACP runner for unconfigured Gemini CLI: {sw_id} {cmd}")

                with (
                    mock.patch.object(reg_mod, "_find_exec", side_effect=_fake_find_exec),
                    mock.patch.object(reg_mod, "find_existing_app_bundle", return_value=None),
                    mock.patch.object(reg_mod, "is_cdp_port_open", return_value=False),
                    mock.patch.object(reg_mod, "probe_openai_compatible_models", return_value=[]),
                    mock.patch.object(reg_mod.subprocess, "run", side_effect=_spy_run),
                    mock.patch.object(reg_mod, "AcpSessionRunner", side_effect=_FailAcp),
                    mock.patch.dict("os.environ", {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}, clear=False),
                ):
                    for mode in ("bootstrap", "auto", "manual", "periodic"):
                        reg.scan_local_softwares(mode=mode)
                    reg.scan_single_software("gemini-cli")

                self.assertEqual(spawned, [])
                gem = db.get_software("gemini-cli")
                self.assertIsNotNone(gem)
                assert gem is not None
                self.assertEqual(gem["status"], "needs_login")
                self.assertIn("开发者密钥", gem["status_detail"])
            finally:
                db.close()

    def test_02_periodic_scan_only_probes_connected_and_flags_disconnect_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                reg = SoftwareRegistry(db)
                # Seed one connected software (codex) and two unconnected softwares (hermes, gemini-cli)
                db.upsert_software(
                    {
                        "id": "codex",
                        "name": "Codex",
                        "kind": "codex_app_server",
                        "binary_path": "/fake/bin/codex",
                        "status": "connected",
                        "status_detail": "已连接，可用模型 2 个",
                        "models": ["gpt-5.4"],
                        "default_model": "gpt-5.4",
                        "sort_order": 2,
                    }
                )
                db.upsert_software(
                    {
                        "id": "hermes",
                        "name": "Hermes Agent",
                        "kind": "acp",
                        "binary_path": "/fake/bin/hermes",
                        "status": "needs_login",
                        "status_detail": "已安装，尚未接入",
                        "models": ["default"],
                        "default_model": "default",
                        "sort_order": 8,
                    }
                )
                db.upsert_software(
                    {
                        "id": "gemini-cli",
                        "name": "Gemini CLI",
                        "kind": "acp",
                        "binary_path": "/fake/bin/gemini",
                        "status": "needs_login",
                        "status_detail": "已安装，需要配置密钥",
                        "models": ["gemini-2.5-flash"],
                        "default_model": "gemini-2.5-flash",
                        "sort_order": 5,
                    }
                )

                called_cmds: list[list[str]] = []
                seen_envs: list[dict[str, str]] = []

                def _fake_find_exec(_cands, name):
                    return f"/fake/bin/{name}" if name in ("codex", "hermes", "gemini") else ""

                def _fake_run(cmd, *args, **kwargs):
                    called_cmds.append(list(cmd))
                    seen_envs.append(dict(kwargs.get("env") or {}))
                    # Simulate codex login expired
                    return mock.Mock(returncode=1, stdout="", stderr="Not logged in")

                class _FailAcp:
                    def __init__(self, sw_id, cmd, *args, **kwargs):
                        raise AssertionError(f"Periodic scan must not launch ACP for unconnected {sw_id}")

                with (
                    mock.patch.object(reg_mod, "_find_exec", side_effect=_fake_find_exec),
                    mock.patch.object(reg_mod, "find_existing_app_bundle", return_value=None),
                    mock.patch.object(reg_mod, "is_cdp_port_open", return_value=False),
                    mock.patch.object(reg_mod.subprocess, "run", side_effect=_fake_run),
                    mock.patch.object(reg_mod, "AcpSessionRunner", side_effect=_FailAcp),
                ):
                    reg.scan_local_softwares(mode="periodic")

                # Only connected codex was probed, and with non-interactive env flags
                self.assertEqual(len(called_cmds), 1)
                self.assertEqual(called_cmds[0][:3], ["/fake/bin/codex", "login", "status"])
                self.assertEqual(seen_envs[0].get("NO_BROWSER"), "true")
                self.assertEqual(seen_envs[0].get("BROWSER"), "false")

                # Codex is now marked disconnected with alert
                cx = db.get_software("codex")
                assert cx is not None
                self.assertEqual(cx["status"], "needs_login")
                self.assertTrue(cx["extra"].get("ever_connected"))
                self.assertTrue(cx["extra"].get("disconnected_alert"))
                self.assertEqual(len(reg.last_disconnected_softwares), 1)
                self.assertEqual(reg.last_disconnected_softwares[0]["id"], "codex")

                # Next periodic scan MUST NOT probe codex again now that it is no longer connected
                called_cmds.clear()
                with (
                    mock.patch.object(reg_mod, "_find_exec", side_effect=_fake_find_exec),
                    mock.patch.object(reg_mod, "find_existing_app_bundle", return_value=None),
                    mock.patch.object(reg_mod, "is_cdp_port_open", return_value=False),
                    mock.patch.object(reg_mod.subprocess, "run", side_effect=_fake_run),
                    mock.patch.object(reg_mod, "AcpSessionRunner", side_effect=_FailAcp),
                ):
                    reg.scan_local_softwares(mode="periodic")
                self.assertEqual(called_cmds, [])
            finally:
                db.close()

    def test_03_dismiss_restore_single_check_and_alert_api_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = server.V5AppServer(pathlib.Path(tmp), auto_scan_on_boot=False)
            try:
                app.db.upsert_software(
                    {
                        "id": "codex",
                        "name": "Codex",
                        "kind": "codex_app_server",
                        "binary_path": "/fake/bin/codex",
                        "status": "connected",
                        "status_detail": "已连接",
                        "models": ["gpt-5.4"],
                        "default_model": "gpt-5.4",
                        "sort_order": 2,
                    }
                )
                app.db.upsert_software(
                    {
                        "id": "gemini-cli",
                        "name": "Gemini CLI",
                        "kind": "acp",
                        "binary_path": "/fake/bin/gemini",
                        "status": "needs_login",
                        "status_detail": "未连接",
                        "models": ["gemini-2.5-flash"],
                        "default_model": "gemini-2.5-flash",
                        "sort_order": 5,
                    }
                )

                # Runtime disconnect triggers alert
                updated = app.registry.mark_software_disconnected("codex", "登录已失效（401）")
                self.assertIsNotNone(updated)
                assert updated is not None
                self.assertEqual(updated["status"], "needs_login")
                self.assertTrue(updated["extra"].get("disconnected_alert"))

                # Dismiss alert via API
                st_da, res_da = asyncio.run(app.route_api("POST", "/api/softwares/codex/dismiss-alert", {}, {}))
                self.assertEqual(st_da, 200)
                cx_after = next(s for s in res_da["softwares"] if s["id"] == "codex")
                self.assertFalse(cx_after["extra"].get("disconnected_alert"))

                # Deleting built-in gemini-cli remembers it as dismissed so scans do not revive it
                st_del, res_del = asyncio.run(app.route_api("DELETE", "/api/softwares/gemini-cli", {"member_action": "pause"}, {}))
                self.assertEqual(st_del, 200)
                self.assertIn("gemini-cli", [d["id"] for d in res_del["dismissed_softwares"]])
                self.assertIsNone(app.db.get_software("gemini-cli"))

                with (
                    mock.patch.object(reg_mod, "_find_exec", side_effect=lambda _c, n: f"/fake/bin/{n}" if n == "gemini" else ""),
                    mock.patch.object(reg_mod, "find_existing_app_bundle", return_value=None),
                    mock.patch.object(reg_mod, "is_cdp_port_open", return_value=False),
                    mock.patch.object(reg_mod, "probe_openai_compatible_models", return_value=[]),
                ):
                    st_scan, res_scan = asyncio.run(app.route_api("POST", "/api/softwares/scan", {}, {}))
                    self.assertEqual(st_scan, 200)
                    self.assertNotIn("gemini-cli", [s["id"] for s in res_scan["softwares"]])
                    self.assertIn("gemini-cli", [d["id"] for d in res_scan["dismissed_softwares"]])

                    # Restoring brings it back via single-software check
                    st_res, res_res = asyncio.run(app.route_api("POST", "/api/softwares/gemini-cli/restore", {}, {}))
                    self.assertEqual(st_res, 200)
                    self.assertIn("gemini-cli", [s["id"] for s in res_res["softwares"]])
                    self.assertNotIn("gemini-cli", [d["id"] for d in res_res["dismissed_softwares"]])

                    # Single check endpoint works cleanly
                    st_chk, res_chk = asyncio.run(app.route_api("POST", "/api/softwares/gemini-cli/check", {}, {}))
                    self.assertEqual(st_chk, 200)
                    self.assertEqual(res_chk["software"]["id"], "gemini-cli")
            finally:
                app.db.close()

    def test_04_ui_disconnect_alerts_and_bilingual_i18n_wiring(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
        css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
        i18n_js = (WEB_DIR / "i18n.js").read_text(encoding="utf-8")

        self.assertIn('id="settings-models-disconnect-badge"', html)
        self.assertIn('id="swmgr-disconnect-banner"', html)
        self.assertIn('case "software_disconnected":', app_js)
        self.assertIn("/api/softwares/${sw.id}/check", app_js)
        self.assertIn("/api/softwares/${ds.id}/restore", app_js)
        self.assertIn("/api/softwares/all/dismiss-alert", app_js)
        self.assertIn(".swmgr-disconnect-banner", css)
        self.assertIn(".sw-disconnect-badge", css)
        self.assertIn('"Test & Connect"', i18n_js)
        self.assertIn('"Inspect & Reconnect"', i18n_js)


if __name__ == "__main__":
    unittest.main()
