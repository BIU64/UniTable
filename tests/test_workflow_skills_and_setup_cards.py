"""Unit tests for Workflow Skills module, Butler inline setup cards, and DataDirLock."""

from __future__ import annotations

import asyncio
import json
import pathlib
import tempfile
import unittest
import urllib.request

from server import V5AppServer
from unitable.data_lock import DataDirLock, DataDirLockError
from unitable.db import UniTableDB
from unitable.harness import build_butler_prompt
from unitable.toolkit import lookup_toolkit_spec, validate_action_payload
from unitable.workflow_skills import (
    BUILTIN_WORKFLOW_SKILLS,
    build_butler_workflow_skills_prompt_block,
    list_workflow_skills,
    match_workflow_skill_for_text,
    set_workflow_skill_state,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestWorkflowSkillsAndSetupCards(unittest.TestCase):
    def test_01_data_dir_lock_prevents_concurrent_instances(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            lock1 = DataDirLock(d, host="127.0.0.1", port=8768)
            lock2 = DataDirLock(d, host="127.0.0.1", port=8788)
            lock1.acquire()
            try:
                with self.assertRaises(DataDirLockError):
                    lock2.acquire()
                lock1.update_port(8790)
                info = json.loads((d / ".server.lock").read_text(encoding="utf-8"))
                self.assertEqual(info["port"], 8790)
            finally:
                lock1.release()
            # Re-acquiring succeeds after release
            lock2.acquire()
            lock2.release()

    def test_02_butler_setup_cards_validation_and_scope_guard(self) -> None:
        for card_type, payload in (
            ("butler_scan_card", {"type": "butler_scan_card", "title": "本机扫描"}),
            ("butler_api_key_card", {"type": "butler_api_key_card", "preset": "deepseek_api"}),
            ("butler_wechat_card", {"type": "butler_wechat_card", "title": "微信绑定"}),
            ("butler_settings_jump_card", {"type": "butler_settings_jump_card", "section": "notifications"}),
        ):
            ok_butler, msg_b = validate_action_payload(payload, scope_kind="global_control", actor_role="butler")
            self.assertTrue(ok_butler, f"{card_type} should pass for butler: {msg_b}")

            ok_grp, _ = validate_action_payload(payload, scope_kind="group_isolated", actor_role="owner")
            self.assertFalse(ok_grp, f"{card_type} must be blocked outside global_control")

            ok_spec, doc = lookup_toolkit_spec(card_type, scope_kind="global_control")
            self.assertTrue(ok_spec)
            self.assertIn(card_type, doc)

    def test_03_workflow_skills_state_and_prompt_injection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = UniTableDB(pathlib.Path(td))
            try:
                sws = [{"id": "codex", "name": "Codex", "status": "connected", "default_model": "gpt-5.4", "enabled_models": ["gpt-5.4"], "kind": "codex_app_server"}]
                items = list_workflow_skills(db, softwares=sws, wechat_status={}, groups=[])
                self.assertEqual(len(items), len(BUILTIN_WORKFLOW_SKILLS))
                onb = next(x for x in items if x["id"] == "wf_first_time_onboarding")
                self.assertTrue(onb["auto_ready"])

                # Disabling hides it from prompt and auto_ready
                set_workflow_skill_state(db, "wf_first_time_onboarding", enabled=False)
                items2 = list_workflow_skills(db, softwares=sws, wechat_status={}, groups=[])
                onb2 = next(x for x in items2 if x["id"] == "wf_first_time_onboarding")
                self.assertFalse(onb2["enabled"])
                self.assertFalse(onb2["auto_ready"])

                # Intent matching loads full SOP for WeChat rebinding
                matched = match_workflow_skill_for_text("我想换绑微信账号", {"wf_wechat_channel_setup"})
                self.assertIsNotNone(matched)
                self.assertEqual(matched["id"], "wf_wechat_channel_setup")

                wf_block = build_butler_workflow_skills_prompt_block(
                    db, user_text="帮我换绑微信账号", softwares=sws, wechat_status={}, groups=[]
                )
                self.assertIn("wf_wechat_channel_setup", wf_block)
                self.assertIn("butler_wechat_card", wf_block)

                prompt, h1 = build_butler_prompt(
                    user_text="帮我换绑微信账号",
                    recent_history=[],
                    connected_softwares=sws,
                    prefs=db.get_current_preferences(),
                    workflow_skills_block=wf_block,
                )
                self.assertIn("Built-in Workflow Skills", prompt)
                self.assertIn("butler_wechat_card", prompt)

                # Regression guard: even with an active session and unchanged hash, matched Workflow SOP must NOT be dropped
                inc_prompt, _ = build_butler_prompt(
                    user_text="我想换绑微信",
                    recent_history=[],
                    connected_softwares=sws,
                    prefs=db.get_current_preferences(),
                    has_active_session=True,
                    prev_butler_hash=h1,
                    workflow_skills_block=wf_block,
                )
                self.assertIn("[Active Workflow Skill Procedure]", inc_prompt)
                self.assertIn("butler_wechat_card", inc_prompt)
            finally:
                db.close()

    def test_04_http_api_workflow_toggle_state_and_run(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as td:
                app = V5AppServer(data_dir=pathlib.Path(td), auto_scan_on_boot=False)
                srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                port = srv.sockets[0].getsockname()[1]
                loop = asyncio.get_running_loop()
                try:
                    def _req(method: str, path: str, body: dict | None = None) -> dict:
                        data = json.dumps(body).encode("utf-8") if body is not None else None
                        req = urllib.request.Request(
                            f"http://127.0.0.1:{port}{path}",
                            data=data,
                            headers={"Content-Type": "application/json"} if data else {},
                            method=method,
                        )
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            return json.loads(resp.read().decode("utf-8"))

                    cat = await loop.run_in_executor(None, lambda: _req("GET", "/api/tools/catalog"))
                    wfs = cat["tools_catalog"].get("workflow_skills") or []
                    self.assertGreaterEqual(len(wfs), 5)

                    toggled = await loop.run_in_executor(
                        None, lambda: _req("POST", "/api/tools/workflow-toggle", {"workflow_id": "wf_wechat_channel_setup", "enabled": False})
                    )
                    wx_wf = next(x for x in toggled["tools_catalog"]["workflow_skills"] if x["id"] == "wf_wechat_channel_setup")
                    self.assertFalse(wx_wf["enabled"])

                    await loop.run_in_executor(
                        None, lambda: _req("POST", "/api/tools/workflow-toggle", {"workflow_id": "wf_wechat_channel_setup", "enabled": True})
                    )
                    launched = await loop.run_in_executor(None, lambda: _req("POST", "/api/workflows/wf_wechat_channel_setup/run", {}))
                    self.assertTrue(launched["ok"])
                    self.assertEqual(launched["message"]["card"]["card_kind"], "butler_wechat_card")

                    done_res = await loop.run_in_executor(
                        None, lambda: _req("POST", "/api/tools/workflow-state", {"workflow_id": "wf_wechat_channel_setup", "status": "completed"})
                    )
                    wx_done = next(x for x in done_res["tools_catalog"]["workflow_skills"] if x["id"] == "wf_wechat_channel_setup")
                    self.assertEqual(wx_done["status"], "completed")
                finally:
                    srv.close()
                    await srv.wait_closed()
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())

    def test_05_frontend_workflow_tab_and_four_butler_cards_wired(self) -> None:
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        v4_js = (ROOT / "web" / "v4_workbench.js").read_text(encoding="utf-8")

        for tok in ("tooltab-btn-workflows", "tools-panel-workflows", "welcome-quick-api-box", "btn-welcome-quick-api-save"):
            self.assertIn(tok, html, f"Missing {tok} in web/index.html")
        for tok in ("butler_scan_card", "butler_api_key_card", "butler_wechat_card", "butler_settings_jump_card", "管理 / 换绑微信 →", "settings-spotlight-pulse"):
            self.assertIn(tok, app_js, f"Missing {tok} in web/app.js")
        for tok in ("#tools-panel-workflows", "/api/tools/workflow-toggle", "/api/workflows/"):
            self.assertIn(tok, v4_js, f"Missing {tok} in web/v4_workbench.js")


if __name__ == "__main__":
    unittest.main()
