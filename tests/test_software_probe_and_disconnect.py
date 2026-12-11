"""Tests for opt-in CLI probing, silent periodic refresh, dismissed software persistence, and disconnect alerts."""

from __future__ import annotations

import asyncio
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import server
from unitable.db import UniTableDB
from unitable.integrations import SoftwareRegistry


ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = ROOT_DIR / "web"


class TestSoftwareProbeAndDisconnect(unittest.TestCase):
    def test_01_unconfigured_gemini_cli_is_never_spawned_in_any_scan_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                reg = SoftwareRegistry(db)
                fake_gem = str(pathlib.Path(tmp) / "fake-gemini")
                pathlib.Path(fake_gem).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                os.chmod(fake_gem, 0o755)

                def _fake_find_exec(candidates, bin_name):
                    if bin_name == "gemini":
                        return fake_gem
                    return ""

                clean_env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
                with (
                    mock.patch.dict(os.environ, clean_env, clear=True),
                    mock.patch("unitable.integrations.registry._find_exec", side_effect=_fake_find_exec),
                    mock.patch("unitable.integrations.registry.subprocess.run") as m_sub,
                    mock.patch("unitable.integrations.registry.AcpSessionRunner") as m_acp,
                ):
                    for mode in ("bootstrap", "manual", "periodic"):
                        reg.scan_local_softwares(mode=mode)
                    reg.scan_single_software("gemini-cli")

                    self.assertEqual(m_sub.call_count, 0)
                    self.assertEqual(m_acp.call_count, 0)
                    gem = db.get_software("gemini-cli")
                    self.assertIsNotNone(gem)
                    self.assertEqual(gem["status"], "needs_login")
                    self.assertIn("开发者密钥", gem["status_detail"])
            finally:
                db.close()

    def test_02_periodic_scan_only_probes_connected_and_flags_disconnect_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                reg = SoftwareRegistry(db)
                db.upsert_software(
                    {
                        "id": "antigravity",
                        "name": "Antigravity",
                        "kind": "acp",
                        "binary_path": "/usr/local/bin/agy",
                        "status": "connected",
                        "status_detail": "已连接，可用模型 2 个",
                        "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
                        "default_model": "gemini-2.5-flash",
                        "sort_order": 1,
                    }
                )
                db.upsert_software(
                    {
                        "id": "hermes",
                        "name": "Hermes Agent",
                        "kind": "acp",
                        "binary_path": "/usr/local/bin/hermes",
                        "status": "needs_login",
                        "status_detail": "已安装，尚未接入",
                        "models": ["default"],
                        "default_model": "default",
                        "sort_order": 8,
                    }
                )

                def _fake_find_exec(candidates, bin_name):
                    if bin_name == "agy":
                        return "/usr/local/bin/agy"
                    if bin_name == "hermes":
                        return "/usr/local/bin/hermes"
                    return ""

                failed_proc = mock.Mock(returncode=1, stdout="", stderr="login expired")
                with (
                    mock.patch("unitable.integrations.registry._find_exec", side_effect=_fake_find_exec),
                    mock.patch("unitable.integrations.registry.subprocess.run", return_value=failed_proc) as m_sub,
                    mock.patch("unitable.integrations.registry.AcpSessionRunner") as m_acp,
                ):
                    reg.scan_local_softwares(mode="periodic")
                    # Hermes was never connected, so AcpSessionRunner must never be spawned.
                    self.assertEqual(m_acp.call_count, 0)
                    # Antigravity WAS connected, so it gets checked once with NO_BROWSER=true.
                    self.assertEqual(m_sub.call_count, 1)
                    called_env = m_sub.call_args.kwargs.get("env") or {}
                    self.assertEqual(called_env.get("NO_BROWSER"), "true")
                    self.assertEqual(called_env.get("BROWSER"), "false")

                    # Antigravity dropped offline -> flagged as disconnected_alert
                    agy = db.get_software("antigravity")
                    self.assertEqual(agy["status"], "needs_login")
                    self.assertTrue((agy.get("extra") or {}).get("disconnected_alert"))
                    self.assertEqual(len(reg.last_disconnected_softwares), 1)
                    self.assertEqual(reg.last_disconnected_softwares[0]["id"], "antigravity")

                    # Next periodic run must NOT re-spawn Antigravity now that it is offline!
                    m_sub.reset_mock()
                    reg.scan_local_softwares(mode="periodic")
                    self.assertEqual(m_sub.call_count, 0)
            finally:
                db.close()

    def test_03_dismiss_restore_and_dismiss_alert_routes(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                app = server.V5AppServer(pathlib.Path(tmp), auto_scan_on_boot=False)
                try:
                    app.db.upsert_software(
                        {
                            "id": "gemini-cli",
                            "name": "Gemini CLI",
                            "kind": "acp",
                            "binary_path": "/usr/local/bin/gemini",
                            "status": "needs_login",
                            "status_detail": "已安装，尚未接入",
                            "models": ["Auto"],
                            "default_model": "Auto",
                            "sort_order": 5,
                        }
                    )
                    app.db.upsert_software(
                        {
                            "id": "codex",
                            "name": "Codex",
                            "kind": "codex_app_server",
                            "binary_path": "/usr/local/bin/codex",
                            "status": "connected",
                            "status_detail": "已连接",
                            "models": ["gpt-5.4"],
                            "default_model": "gpt-5.4",
                            "sort_order": 2,
                        }
                    )

                    # 1. Remove built-in software -> added to dismissed list & excluded from future scans
                    st_del, res_del = await app.route_api("DELETE", "/api/softwares/gemini-cli", {}, {})
                    self.assertEqual(st_del, 200)
                    self.assertIn("gemini-cli", [d["id"] for d in res_del["dismissed_softwares"]])
                    self.assertIsNone(app.db.get_software("gemini-cli"))

                    with mock.patch("unitable.integrations.registry._find_exec", return_value=""):
                        st_scan, res_scan = await app.route_api("POST", "/api/softwares/scan", {}, {})
                    self.assertEqual(st_scan, 200)
                    self.assertNotIn("gemini-cli", [s["id"] for s in res_scan["softwares"]])
                    self.assertIn("gemini-cli", [d["id"] for d in res_scan["dismissed_softwares"]])

                    # 2. Restore built-in software -> reappears and leaves dismissed list
                    with mock.patch("unitable.integrations.registry._find_exec", return_value="/usr/local/bin/gemini"):
                        st_rest, res_rest = await app.route_api("POST", "/api/softwares/gemini-cli/restore", {}, {})
                    self.assertEqual(st_rest, 200)
                    self.assertIn("gemini-cli", [s["id"] for s in res_rest["softwares"]])
                    self.assertNotIn("gemini-cli", [d["id"] for d in res_rest["dismissed_softwares"]])

                    # 3. Codex went from connected -> not_found during step 1 scan, so disconnect alert is already active!
                    cx_after_scan = app.db.get_software("codex")
                    self.assertTrue((cx_after_scan.get("extra") or {}).get("disconnected_alert"))

                    st_dis, res_dis = await app.route_api("POST", "/api/softwares/codex/dismiss-alert", {}, {})
                    self.assertEqual(st_dis, 200)
                    cx = next(s for s in res_dis["softwares"] if s["id"] == "codex")
                    self.assertFalse((cx.get("extra") or {}).get("disconnected_alert"))

                    # Reconnect codex, then verify runtime mark_software_disconnected triggers alert again
                    app.db.upsert_software({**cx_after_scan, "status": "connected", "status_detail": "已重新连接"})
                    marked = app.registry.mark_software_disconnected("codex", "登录已过期")
                    self.assertIsNotNone(marked)
                    self.assertTrue((marked.get("extra") or {}).get("disconnected_alert"))

                    st_dis_all, res_dis_all = await app.route_api("POST", "/api/softwares/all/dismiss-alert", {}, {})
                    self.assertEqual(st_dis_all, 200)
                    cx2 = next(s for s in res_dis_all["softwares"] if s["id"] == "codex")
                    self.assertFalse((cx2.get("extra") or {}).get("disconnected_alert"))
                finally:
                    await app.shutdown()

        asyncio.run(_run())

    def test_04_orchestrator_runtime_auth_failure_downgrades_and_emits_disconnect(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                app = server.V5AppServer(pathlib.Path(tmp), auto_scan_on_boot=False)
                events: list[dict] = []
                app.orch.set_broadcaster(events.append)
                try:
                    app.db.upsert_software(
                        {
                            "id": "custom-api-1",
                            "name": "Test API",
                            "kind": "openai_api",
                            "binary_path": "",
                            "status": "connected",
                            "status_detail": "已连接",
                            "models": ["test-model"],
                            "default_model": "test-model",
                            "extra": {"base_url": "https://api.example.com/v1", "api_key": "sk-invalid"},
                        }
                    )
                    sw = app.db.get_software("custom-api-1")
                    with mock.patch.object(
                        app.registry,
                        "run_custom_software_turn",
                        side_effect=RuntimeError("HTTP 401 Unauthorized: invalid_api_key"),
                    ):
                        with self.assertRaises(RuntimeError):
                            await app.orch._execute_tracked_turn(
                                sw=sw,
                                runner_key="test:custom-api-1",
                                target_cwd=tmp,
                                prompt_text="hello",
                                model="test-model",
                                effort="",
                                effective_perm="read",
                                danger_patterns=[],
                                get_ext_session_id=lambda: "",
                                enable_health_watcher=False,
                                timeout=5.0,
                            )

                    updated = app.db.get_software("custom-api-1")
                    self.assertEqual(updated["status"], "needs_login")
                    self.assertTrue((updated.get("extra") or {}).get("disconnected_alert"))
                    self.assertTrue(any(e.get("type") == "software_disconnected" for e in events))
                finally:
                    await app.shutdown()

        asyncio.run(_run())

    def test_05_frontend_disconnect_alert_and_bilingual_wiring(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
        css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
        i18n_js = (WEB_DIR / "i18n.js").read_text(encoding="utf-8")

        self.assertIn('id="swmgr-disconnect-banner"', html)
        self.assertIn('id="settings-models-disconnect-badge"', html)
        self.assertIn('case "software_disconnected":', app_js)
        self.assertIn("/api/softwares/${sw.id}/check", app_js)
        self.assertIn("/api/softwares/${sw.id}/dismiss-alert", app_js)
        self.assertIn("/api/softwares/${ds.id}/restore", app_js)
        self.assertIn(".swmgr-disconnect-banner", css)
        self.assertIn(".sw-disconnect-badge", css)
        self.assertIn('"Test & Connect"', i18n_js)
        self.assertIn('"Recheck Connection"', i18n_js)
        self.assertIn('"Hidden Local Apps ($1)"', i18n_js)

    def test_06_boot_recovery_runner_reset_and_env_sanitization(self) -> None:
        from unitable.integrations.providers import sanitize_subprocess_env

        # 1. Nested host-agent control vars are stripped while preserving regular user env
        cleaned = sanitize_subprocess_env(
            base_env={
                "PATH": "/usr/bin",
                "HOME": "/tmp/demo",
                "ANTIGRAVITY_AGENT": "1",
                "ANTIGRAVITY_CSRF_TOKEN": "tok",
                "AGY_REQUIRE_AUTHENTICATED_UI_BOOTSTRAP": "1",
                "CLAUDECODE": "1",
                "CLAUDE_CODE_ENTRYPOINT": "cli",
            },
            extra={"NO_BROWSER": "true"},
        )
        self.assertEqual(cleaned.get("PATH"), "/usr/bin")
        self.assertEqual(cleaned.get("NO_BROWSER"), "true")
        self.assertNotIn("ANTIGRAVITY_AGENT", cleaned)
        self.assertNotIn("ANTIGRAVITY_CSRF_TOKEN", cleaned)
        self.assertNotIn("AGY_REQUIRE_AUTHENTICATED_UI_BOOTSTRAP", cleaned)
        self.assertNotIn("CLAUDECODE", cleaned)
        self.assertNotIn("CLAUDE_CODE_ENTRYPOINT", cleaned)

        # 2. Boot mode re-probes previously connected softwares carrying disconnect alert,
        #    never probes never-connected softwares, and clears stale runners on single recheck.
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                reg = SoftwareRegistry(db)
                db.upsert_software(
                    {
                        "id": "antigravity",
                        "name": "Antigravity",
                        "kind": "acp",
                        "binary_path": "/usr/local/bin/agy",
                        "status": "needs_login",
                        "status_detail": "已安装，需要登录",
                        "models": ["gemini-2.5-flash"],
                        "default_model": "gemini-2.5-flash",
                        "sort_order": 1,
                        "extra": {
                            "ever_connected": True,
                            "disconnected_alert": True,
                            "disconnected_reason": "临时断连",
                        },
                    }
                )
                db.upsert_software(
                    {
                        "id": "hermes",
                        "name": "Hermes Agent",
                        "kind": "acp",
                        "binary_path": "/usr/local/bin/hermes",
                        "status": "needs_login",
                        "status_detail": "已安装，尚未接入",
                        "models": ["default"],
                        "default_model": "default",
                        "sort_order": 8,
                    }
                )

                def _fake_find_exec(_cands, bin_name):
                    if bin_name == "agy":
                        return "/usr/local/bin/agy"
                    if bin_name == "hermes":
                        return "/usr/local/bin/hermes"
                    return ""

                ok_proc = mock.Mock(returncode=0, stdout="gemini-2.5-flash\tFlash\ngemini-2.5-pro\tPro\n", stderr="")
                with (
                    mock.patch("unitable.integrations.registry._find_exec", side_effect=_fake_find_exec),
                    mock.patch("unitable.integrations.registry.subprocess.run", return_value=ok_proc) as m_sub,
                    mock.patch("unitable.integrations.registry.AcpSessionRunner") as m_acp,
                ):
                    reg.scan_local_softwares(mode="boot")
                    # Never-connected Hermes must NOT be spawned on boot
                    self.assertEqual(m_acp.call_count, 0)
                    # Previously connected + alerted Antigravity IS re-probed and recovers
                    self.assertEqual(m_sub.call_count, 1)
                    agy = db.get_software("antigravity")
                    assert agy is not None
                    self.assertEqual(agy["status"], "connected")
                    self.assertFalse((agy.get("extra") or {}).get("disconnected_alert"))

                    # Manual single recheck closes cached runners for that software only
                    stale_agy = mock.Mock(sw_id="antigravity")
                    active_codex = mock.Mock(sw_id="codex")
                    reg._runners["butler:antigravity"] = stale_agy
                    reg._runners["mem-1:codex"] = active_codex
                    reg.scan_single_software("antigravity")
                    stale_agy.close.assert_called_once()
                    active_codex.close.assert_not_called()
                    self.assertNotIn("butler:antigravity", reg._runners)
                    self.assertIn("mem-1:codex", reg._runners)
            finally:
                db.close()

    def test_07_stale_local_proxy_cleanup_and_probe_timeout_honesty(self) -> None:
        import socket
        import subprocess
        from unitable.integrations.providers import sanitize_subprocess_env

        # 1. Dead loopback proxy + missing CA cert + ephemeral proxy_cert are stripped,
        #    while an actually listening local proxy and real CA file are preserved.
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            real_ca = tmp_path / "corp-ca.pem"
            real_ca.write_text("FAKE-CA", encoding="utf-8")
            ephemeral_ca = tmp_path / "proxy_cert_12345.pem"
            ephemeral_ca.write_text("EPHEMERAL-CA", encoding="utf-8")

            # Reserve a guaranteed closed port and an open listening port
            closed_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            closed_sock.bind(("127.0.0.1", 0))
            dead_port = closed_sock.getsockname()[1]
            closed_sock.close()

            live_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            live_srv.bind(("127.0.0.1", 0))
            live_srv.listen(1)
            live_port = live_srv.getsockname()[1]
            try:
                cleaned_dead = sanitize_subprocess_env(
                    base_env={
                        "PATH": "/usr/bin",
                        "http_proxy": f"http://127.0.0.1:{dead_port}",
                        "HTTPS_PROXY": f"http://127.0.0.1:{dead_port}",
                        "SSL_CERT_FILE": str(tmp_path / "missing.pem"),
                        "REQUESTS_CA_BUNDLE": str(ephemeral_ca),
                        "CURL_CA_BUNDLE": str(real_ca),
                    }
                )
                self.assertNotIn("http_proxy", cleaned_dead)
                self.assertNotIn("HTTPS_PROXY", cleaned_dead)
                self.assertNotIn("SSL_CERT_FILE", cleaned_dead)
                self.assertNotIn("REQUESTS_CA_BUNDLE", cleaned_dead)
                self.assertEqual(cleaned_dead.get("CURL_CA_BUNDLE"), str(real_ca))

                cleaned_live = sanitize_subprocess_env(
                    base_env={
                        "PATH": "/usr/bin",
                        "https_proxy": f"http://127.0.0.1:{live_port}",
                        "SSL_CERT_FILE": str(real_ca),
                    }
                )
                self.assertEqual(cleaned_live.get("https_proxy"), f"http://127.0.0.1:{live_port}")
                self.assertEqual(cleaned_live.get("SSL_CERT_FILE"), str(real_ca))
            finally:
                live_srv.close()

        # 2. Timeout during Antigravity probe reports timeout honestly and preserves previously discovered models
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                reg = SoftwareRegistry(db)
                db.upsert_software(
                    {
                        "id": "antigravity",
                        "name": "Antigravity",
                        "kind": "acp",
                        "binary_path": "/usr/local/bin/agy",
                        "status": "connected",
                        "status_detail": "已连接，可用模型 3 个",
                        "models": ["gemini-2.5-flash", "gemini-2.5-pro", "custom-model-x"],
                        "default_model": "custom-model-x",
                        "sort_order": 1,
                    }
                )
                with (
                    mock.patch("unitable.integrations.registry._find_exec", side_effect=lambda _c, b: "/usr/local/bin/agy" if b == "agy" else ""),
                    mock.patch("unitable.integrations.registry.subprocess.run", side_effect=subprocess.TimeoutExpired(["agy", "models"], 15)),
                ):
                    reg.scan_single_software("antigravity")
                    agy = db.get_software("antigravity")
                    assert agy is not None
                    self.assertIn("超时", agy["status_detail"])
                    self.assertNotEqual(agy["status_detail"], "已安装，需要登录")
                    self.assertIn("custom-model-x", agy["models"])
                    self.assertEqual(agy["default_model"], "custom-model-x")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
