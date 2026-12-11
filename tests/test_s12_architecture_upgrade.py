from __future__ import annotations

import asyncio
import http.server
import json
import pathlib
import socketserver
import tempfile
import threading
import unittest
import urllib.request

from server import V5AppServer
from unitable.connectors import COMPATIBLE_API_PRESETS, SoftwareRegistry, probe_openai_compatible_models
from unitable.db import UniTableDB
from unitable.model_catalog import enrich_software_with_model_specs
from unitable.policy import classify_software_connection_kind, get_software_capabilities

BRANCH_ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = BRANCH_ROOT / "web"


class TestS12ArchitectureUpgrade(unittest.TestCase):
    def test_01_upstream_new_model_auto_discovery_and_disabled_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                # 1. Initial discovery of Codex with two models
                first_new = db.upsert_software(
                    {
                        "id": "codex",
                        "name": "Codex",
                        "kind": "codex_app_server",
                        "status": "connected",
                        "models": ["gpt-6-astra", "gpt-6.1-sol"],
                        "default_model": "gpt-6.1-sol",
                    }
                )
                self.assertEqual(first_new, [])

                # 2. User manually unchecks `gpt-6-astra` in Settings -> Models & Usage
                db.update_software_config("codex", {"enabled_models": ["gpt-6.1-sol"]})
                sw_after_disable = db.get_software("codex")
                assert sw_after_disable is not None
                self.assertEqual(sw_after_disable["enabled_models"], ["gpt-6.1-sol"])

                # 3. Upstream releases brand-new `gpt-6.5-nova` during background scan (`enabled_models` omitted)
                arrivals = db.upsert_software(
                    {
                        "id": "codex",
                        "name": "Codex",
                        "kind": "codex_app_server",
                        "status": "connected",
                        "models": ["gpt-6-astra", "gpt-6.1-sol", "gpt-6.5-nova"],
                        "default_model": "gpt-6.1-sol",
                    }
                )
                self.assertEqual(arrivals, ["gpt-6.5-nova"])

                sw_after_scan = db.get_software("codex")
                assert sw_after_scan is not None
                # Brand-new model MUST be auto-enabled, while user-unchecked `gpt-6-astra` stays disabled!
                self.assertIn("gpt-6.5-nova", sw_after_scan["enabled_models"])
                self.assertIn("gpt-6.1-sol", sw_after_scan["enabled_models"])
                self.assertNotIn("gpt-6-astra", sw_after_scan["enabled_models"])
                self.assertIn("gpt-6.5-nova", sw_after_scan["extra"].get("newly_discovered_models", []))

                enriched = enrich_software_with_model_specs(sw_after_scan)
                spec_ids = [sp["id"] for sp in enriched["model_specs"]]
                self.assertIn("gpt-6.5-nova", spec_ids)
                self.assertNotIn("gpt-6-astra", spec_ids)
            finally:
                db.close()

    def test_02_expanded_local_softwares_no_goose_and_compatible_models_probe(self) -> None:
        # Spin up an ephemeral OpenAI-compatible `/v1/models` HTTP server
        class _MockModelsHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/v1/models":
                    body = json.dumps({"data": [{"id": "grok-4"}, {"id": "grok-4-fast"}, {"id": "grok-3-mini"}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        with socketserver.TCPServer(("127.0.0.1", 0), _MockModelsHandler) as httpd:
            port = httpd.server_address[1]
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            try:
                probed = probe_openai_compatible_models(f"http://127.0.0.1:{port}/v1", api_key="xai-test")
                self.assertEqual(probed, ["grok-4", "grok-4-fast", "grok-3-mini"])
            finally:
                httpd.shutdown()

        preset_ids = {p["preset_id"] for p in COMPATIBLE_API_PRESETS}
        self.assertTrue({"xai", "openrouter", "lmstudio", "ollama", "volcengine", "hunyuan"}.issubset(preset_ids))

        # Verify classification of Claude Code vs API-only endpoints
        self.assertEqual(classify_software_connection_kind({"kind": "claude_code"}), "native_app")
        self.assertIn("fs_write", get_software_capabilities({"kind": "claude_code"}))
        self.assertEqual(classify_software_connection_kind({"kind": "openai_api"}), "api_only")
        self.assertEqual(get_software_capabilities({"kind": "openai_api"}), {"text_only"})

        # Real parallel scan on local machine: verify Claude Code, Hermes, OpenClaw, Grok registered and zero Goose
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                reg = SoftwareRegistry(db)
                all_sw = reg.scan_local_softwares()
                sw_ids = {s["id"] for s in all_sw}
                for expected_id in ("antigravity", "codex", "claude-code", "deepseek", "gemini-cli", "hermes", "grok", "openclaw", "opencode", "qwen-code", "kimi-cli"):
                    self.assertIn(expected_id, sw_ids)
                self.assertNotIn("goose", sw_ids)
            finally:
                db.close()

    def test_03_dedicated_settings_stage_bilingual_i18n_and_no_legacy_modals(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        i18n_js = (WEB_DIR / "i18n.js").read_text(encoding="utf-8")

        # Dedicated Settings Stage + 5 prioritized sections exist
        self.assertIn('id="settings-stage"', html)
        for sec in ("setsec-models", "setsec-agents", "setsec-skills", "setsec-memory", "setsec-system"):
            self.assertIn(f'id="{sec}"', html)

        # Legacy fragmented modals & cluttered left software section removed
        for removed_id in ("sw-manager-dialog", "prefs-dialog", "templates-dialog", "settings-dialog", "sidebar-sw-list"):
            self.assertNotIn(f'id="{removed_id}"', html)

        # Bilingual zh-CN / en support wired in index.html, app.js, and i18n.js
        self.assertIn('src="/i18n.js', html)
        self.assertIn('id="btn-lang-toggle"', html)
        self.assertIn("window.UniTableI18n", i18n_js)
        self.assertIn('"Models & Usage"', i18n_js)
        self.assertIn('"Progress & Plan"', i18n_js)

    def test_04_streaming_viewport_stillness_jump_pill_and_cross_group_reset(self) -> None:
        css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")

        # 1. Scroll anchoring disabled on `.chat-scroll` + jump pills present
        self.assertIn("overflow-anchor: none;", css)
        self.assertIn('id="butler-jump-latest-btn"', html)
        self.assertIn('id="group-jump-latest-btn"', html)
        self.assertIn("function scheduleStreamBubbleRender(", app_js)
        self.assertIn("function notifyNewContentBelow(", app_js)

        # Extract `butler_stream` and `message_stream` blocks and ensure neither forces `scrollTop = scrollHeight`
        bs_part = app_js.split('case "butler_stream":')[1].split("break;")[0]
        ms_part = app_js.split('case "message_stream":')[1].split("break;")[0]
        self.assertNotIn("scrollTop", bs_part)
        self.assertNotIn("scrollTop", ms_part)

        # 2. Cross-group right sidebar reset called in both `switchToGroup` and `switchToButler`
        self.assertIn("function resetCrossGroupTransientUi()", app_js)
        sw_grp_part = app_js.split("async function switchToGroup(")[1].split("function currentGroup(")[0]
        sw_but_part = app_js.split("async function switchToButler(")[1].split("async function switchToGroup(")[0]
        self.assertIn("resetCrossGroupTransientUi();", sw_grp_part)
        self.assertIn("resetCrossGroupTransientUi();", sw_but_part)

    def test_05_zero_banned_self_coined_terms_and_live_http_bootstrap(self) -> None:
        banned_terms = ["方法库", "能力库", "做事方法与检查清单", "能力目录", "事项账本", "群规则拦截", "goose"]
        check_files = [
            WEB_DIR / "index.html",
            WEB_DIR / "i18n.js",
            WEB_DIR / "app.js",
            WEB_DIR / "v4_workbench.js",
            BRANCH_ROOT / "server.py",
            *sorted((BRANCH_ROOT / "unitable").glob("*.py")),
        ]
        for fp in check_files:
            txt = fp.read_text(encoding="utf-8")
            for term in banned_terms:
                self.assertNotIn(term.lower(), txt.lower(), f"Banned term '{term}' still found in {fp.name}")

        # Live HTTP server smoke test on ephemeral localhost port
        async def _smoke() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                app = V5AppServer(data_dir=pathlib.Path(tmp), auto_scan_on_boot=False)
                srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                port = srv.sockets[0].getsockname()[1]
                try:
                    loop = asyncio.get_running_loop()
                    boot = await loop.run_in_executor(
                        None,
                        lambda: json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/bootstrap", timeout=5).read().decode("utf-8")),
                    )
                    self.assertTrue(boot["ok"])
                    self.assertIn("api_presets", boot)

                    i18n_code = await loop.run_in_executor(
                        None,
                        lambda: urllib.request.urlopen(f"http://127.0.0.1:{port}/i18n.js", timeout=5).read().decode("utf-8"),
                    )
                    self.assertIn("UniTableI18n", i18n_code)

                    req_set = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/settings",
                        data=json.dumps({"ui_lang": "en"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    set_res = await loop.run_in_executor(
                        None,
                        lambda: json.loads(urllib.request.urlopen(req_set, timeout=5).read().decode("utf-8")),
                    )
                    self.assertEqual(set_res["settings"].get("ui_lang"), "en")
                finally:
                    srv.close()
                    await srv.wait_closed()
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_smoke())

    def test_06_debug_tools_hidden_by_default_and_gated_by_debug_mode(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")

        # 1. Demo & verification panel starts hidden in HTML and is strictly server-flag gated (no URL/header bypass)
        self.assertIn('id="debug-settings-fold" class="thought-fold debug-settings-fold" style="margin-top:14px" hidden', html)
        self.assertIn('id="setsec-system-title"', html)
        self.assertIn('id="btn-exit-debug-mode"', html)
        self.assertNotIn("function initDebugModeFromUrl()", app_js)
        self.assertNotIn('"X-Unitable-Debug"', app_js)
        self.assertIn("function applyDebugModeUi(", app_js)
        self.assertIn("function exitDebugMode()", app_js)

        # 2. Backend gates `/demo-event` strictly to server `--debug` mode and advertises `debug_mode` in `/api/bootstrap`
        async def _verify_backend_gate() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                app_normal = V5AppServer(data_dir=tmp_path / "normal", auto_scan_on_boot=False, debug_mode=False)
                try:
                    status_b, boot = await app_normal.route_api("GET", "/api/bootstrap", {}, {})
                    self.assertEqual(status_b, 200)
                    self.assertFalse(boot["debug_mode"])

                    grp = app_normal.db.create_group({"name": "调试测试组", "folder_path": str(tmp_path / "ws1"), "main_goal": "验证调试权限"})
                    app_normal.db.add_member({"group_id": grp["id"], "sw_id": "codex", "model": "gpt-5.4", "name": "codex-1", "is_owner": True})

                    # Without server debug_mode and without X-Unitable-Debug header -> 403
                    st_denied, res_denied = await app_normal.route_api(
                        "POST", f"/api/groups/{grp['id']}/demo-event", {}, {"scenario": "widgets_demo"}
                    )
                    self.assertEqual(st_denied, 403)
                    self.assertFalse(res_denied["ok"])

                    # Forged client X-Unitable-Debug header MUST also be rejected with 403!
                    st_hdr, res_hdr = await app_normal.route_api(
                        "POST",
                        f"/api/groups/{grp['id']}/demo-event",
                        {},
                        {"scenario": "widgets_demo"},
                        headers={"X-Unitable-Debug": "1"},
                    )
                    self.assertEqual(st_hdr, 403)
                    self.assertFalse(res_hdr["ok"])
                finally:
                    await app_normal.shutdown()
                    app_normal.db.close()

                app_debug = V5AppServer(data_dir=tmp_path / "debug", auto_scan_on_boot=False, debug_mode=True)
                try:
                    status_bd, boot_d = await app_debug.route_api("GET", "/api/bootstrap", {}, {})
                    self.assertEqual(status_bd, 200)
                    self.assertTrue(boot_d["debug_mode"])

                    grp2 = app_debug.db.create_group({"name": "服务调试组", "folder_path": str(tmp_path / "ws2"), "main_goal": "验证启动调试"})
                    app_debug.db.add_member({"group_id": grp2["id"], "sw_id": "codex", "model": "gpt-5.4", "name": "codex-1", "is_owner": True})

                    st_srv, res_srv = await app_debug.route_api(
                        "POST", f"/api/groups/{grp2['id']}/demo-event", {}, {"scenario": "widgets_demo"}
                    )
                    self.assertEqual(st_srv, 200)
                    self.assertTrue(res_srv["ok"])
                finally:
                    await app_debug.shutdown()
                    app_debug.db.close()

        asyncio.run(_verify_backend_gate())


if __name__ == "__main__":
    unittest.main()
