"""Automated Regression Tests for Unified Prompt Library (`unitable/prompt_library.py`) & REST API."""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from server import V5AppServer
from unitable.butler_hub import BUTLER_EVENT_BRIEFS, ButlerHub, get_effective_butler_event_brief
from unitable.db import UniTableDB
from unitable.followup_engine import build_followup_wakeup_prompt
from unitable.harness import (
    MEMBER_GROUP_RULES_TEXT,
    OWNER_ACTION_PROTOCOL_TEXT,
    PM_ACTION_PROTOCOL_TEXT,
    build_ai_draft_step_prompt,
    build_butler_prompt,
    build_delivery_package,
    build_owner_draft_member_prompt,
    build_owner_opening_prompt,
)
from unitable.memory_engine import build_dream_consolidation_prompt
from unitable.model_profiles import build_butler_model_assessment_prompt
from unitable.prompt_library import (
    PROMPT_REGISTRY,
    PromptValidationError,
    compute_prompt_hash,
    get_default_prompt,
    get_effective_prompt,
    get_prompt_detail,
    list_prompts_summary,
    parse_execute_direction_prompt,
    render_prompt,
    reset_prompt_override,
    restore_prev_prompt_override,
    save_prompt_override,
    validate_prompt_placeholders,
)
from unitable.session_relay import build_fresh_session_handoff_block, build_self_handoff_prompt
from unitable.toolkit import CARDS_INDEX_DOC, get_effective_cards_index
from unitable.workflow_skills import (
    BUILTIN_WORKFLOW_SKILLS,
    build_butler_workflow_skills_prompt_block,
)


class TestPromptLibrary(unittest.TestCase):
    def test_01_registry_completeness_placeholders_and_managed_items(self) -> None:
        editable_ids = [pid for pid, meta in PROMPT_REGISTRY.items() if meta.get("editable")]
        managed_ids = [pid for pid, meta in PROMPT_REGISTRY.items() if not meta.get("editable")]

        self.assertEqual(len(editable_ids), 34)
        self.assertEqual(len(managed_ids), 7)
        self.assertEqual(len(PROMPT_REGISTRY), 41)

        batch1 = [pid for pid in editable_ids if PROMPT_REGISTRY[pid]["batch"] == 1]
        batch2 = [pid for pid in editable_ids if PROMPT_REGISTRY[pid]["batch"] == 2]
        self.assertEqual(len(batch1), 18)
        self.assertEqual(len(batch2), 16)

        for pid in editable_ids:
            meta = PROMPT_REGISTRY[pid]
            self.assertTrue(meta["title_zh"].strip(), pid)
            self.assertTrue(meta["description_zh"].strip(), pid)
            self.assertTrue(meta["category"].strip(), pid)
            self.assertTrue(meta["module_id"].startswith("M"), pid)
            self.assertTrue(meta["source_file"].endswith(".py"), pid)
            default_txt = get_default_prompt(pid)
            self.assertTrue(default_txt.strip(), f"Empty default text for {pid}")

            declared = set(meta.get("placeholders") or [])
            found = set(re.findall(r"\{\{([a-zA-Z0-9_]+)\}\}", default_txt))
            self.assertEqual(declared, found, f"Placeholder mismatch for {pid}")
            self.assertEqual(validate_prompt_placeholders(pid, default_txt), [])

        for pid in managed_ids:
            meta = PROMPT_REGISTRY[pid]
            self.assertFalse(meta["editable"])
            self.assertTrue(meta["managed_by"].strip(), f"Missing managed_by for {pid}")
            detail = get_prompt_detail(pid, db=None)
            assert detail is not None
            self.assertEqual(detail["status"], "managed")

    def test_02_default_prompt_generators_work_cleanly_without_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                ws = pathlib.Path(tmp) / "proj"
                ws.mkdir()
                grp = {
                    "id": "g-default",
                    "name": "默认核验组",
                    "goal": "核验全部默认提示词生成结果",
                    "folder_path": str(ws),
                    "dispatch_mode": "plan",
                    "created_from": "butler",
                    "consensus": [],
                    "plan": [{"title": "第一步", "status": "todo", "owner": "成员甲", "criteria": "通过单测"}],
                    "members": [
                        {
                            "id": "m-owner",
                            "name": "群主",
                            "sw_id": "codex",
                            "model": "gpt-5.4",
                            "perm": "exec",
                            "is_owner": True,
                            "role_kind": "owner",
                            "role_title": "统筹分工与验收",
                            "role_prompt": "负责组织分工",
                            "synced_context": {},
                        },
                        {
                            "id": "m-worker",
                            "name": "成员甲",
                            "sw_id": "codex",
                            "model": "gpt-5.4",
                            "perm": "write",
                            "is_owner": False,
                            "role_kind": "worker",
                            "role_title": "核心实现",
                            "role_prompt": "按最小改动实现",
                            "synced_context": {},
                        },
                    ],
                }
                sws = [
                    {
                        "id": "codex",
                        "name": "Codex",
                        "kind": "codex_app_server",
                        "status": "connected",
                        "default_model": "gpt-5.4",
                        "enabled_models": ["gpt-5.4"],
                    }
                ]
                prefs = db.get_current_preferences()

                # 1. Delivery packages for worker, owner, pm
                pkg_w = build_delivery_package(group=grp, member=grp["members"][1], all_messages=[], direct_user_texts=["请开始"])
                self.assertIn(MEMBER_GROUP_RULES_TEXT, pkg_w["full_prompt"])
                pkg_o = build_delivery_package(group=grp, member=grp["members"][0], all_messages=[], direct_user_texts=["请统筹"])
                self.assertIn(OWNER_ACTION_PROTOCOL_TEXT, pkg_o["full_prompt"])
                pm_m = {**grp["members"][1], "id": "m-pm", "name": "项目经理", "role_kind": "pm"}
                pkg_pm = build_delivery_package(group=grp, member=pm_m, all_messages=[], direct_user_texts=["请核查"])
                self.assertIn(PM_ACTION_PROTOCOL_TEXT, pkg_pm["full_prompt"])

                # 2. Butler chat & organize_prefs
                b_chat, _ = build_butler_prompt(
                    user_text="帮我梳理任务",
                    recent_history=[],
                    connected_softwares=sws,
                    prefs=prefs,
                    mode="chat",
                )
                self.assertIn("<platform_visibility_and_dispatch>", b_chat)
                self.assertIn("butler_group_card", b_chat)
                b_org, _ = build_butler_prompt(
                    user_text="",
                    recent_history=[],
                    connected_softwares=sws,
                    prefs=prefs,
                    mode="organize_prefs",
                )
                self.assertIn("pref_confirm_card", b_org)

                # 3. Owner opening, draft member, draft step
                op_txt = build_owner_opening_prompt(grp, prefs, sws)
                self.assertIn(OWNER_ACTION_PROTOCOL_TEXT, op_txt)
                self.assertIn("<opening_context>", op_txt)
                self.assertIn("opening_card", op_txt)

                dm_txt = build_owner_draft_member_prompt(
                    group=grp,
                    instruction="新增一位测试验证成员",
                    connected_softwares=sws,
                    role_templates=[],
                )
                self.assertIn("propose_add_member", dm_txt)

                ds_txt = build_ai_draft_step_prompt(
                    group=grp,
                    drafter_member=grp["members"][0],
                    instruction="补齐接口单测",
                    connected_softwares=sws,
                )
                self.assertIn("propose_plan_step", ds_txt)

                # 4. Memory dream & Model butler assessment
                dream_txt = build_dream_consolidation_prompt(
                    project_name="DemoProj",
                    existing_index_md="",
                    lint_report={},
                    delta={"inbox_notes": [], "group_slices": []},
                )
                self.assertIn("unitable-wiki-update", dream_txt)
                self.assertIn("DemoProj", dream_txt)

                assess_txt = build_butler_model_assessment_prompt(
                    {"unprofiled_local_models": [], "significant_task_shifts": [], "new_feedback_count": 3}
                )
                self.assertIn("<model_preference_assessment>", assess_txt)
                self.assertIn("total new subtle signals: 3", assess_txt)

                # 5. Session handoff & followup wakeup
                sh_txt = build_self_handoff_prompt("成员甲", "完成提示词库接入")
                self.assertIn("[Session Relay Preparation]", sh_txt)
                fh_txt = build_fresh_session_handoff_block(
                    sw=sws[0],
                    handoff_record={"handoff_text": "上一轮已完成数据库迁移"},
                    past_sessions=[{"session_id": "s1", "ended_at": "2026-01-01", "archive_rel_path": ".unitable/sessions/s1.md"}],
                )
                self.assertIn("### Prior Session Handoff (Fresh Clean Session)", fh_txt)
                self.assertIn("上一轮已完成数据库迁移", fh_txt)
                self.assertIn("Past Session Archives", fh_txt)

                fup_txt = build_followup_wakeup_prompt(
                    {"id": "f-1", "title": "检查编译", "expected_action": "完成则汇报", "attempts_used": 1, "max_attempts": 3},
                    {"summary": "running"},
                )
                self.assertIn("Attempt 2/3", fup_txt)
                self.assertIn("resolve_followup", fup_txt)

                # 6. Butler event briefs & Workflow skills & Cards index & Execute direction parser
                for ev_key in BUTLER_EVENT_BRIEFS:
                    self.assertEqual(get_effective_butler_event_brief(ev_key, db=db), BUTLER_EVENT_BRIEFS[ev_key]["brief"])
                wf_blk = build_butler_workflow_skills_prompt_block(
                    db, user_text="帮我换绑微信", softwares=sws, wechat_status={}, groups=[]
                )
                self.assertIn("wf_wechat_channel_setup", wf_blk)
                self.assertIn("butler_wechat_card", wf_blk)
                self.assertEqual(get_effective_cards_index(db), CARDS_INDEX_DOC)

                def_dir, ro_pref = parse_execute_direction_prompt(get_default_prompt("quick_collab_execute_direction"))
                self.assertIn("Proceed with the confirmed direction", def_dir)
                self.assertTrue(ro_pref.startswith("[Pre-Edit Read-Only Risk Check Enabled]"))
                self.assertTrue(ro_pref.endswith("\n\n"))
            finally:
                db.close()

    def test_03_override_live_effect_hash_refresh_validation_rollback_reset_and_default_updated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(pathlib.Path(tmp))
            try:
                ws = pathlib.Path(tmp) / "ws"
                ws.mkdir()
                grp = {
                    "id": "g-live",
                    "name": "即时生效验证组",
                    "goal": "验证提示词覆盖即时生效与哈希刷新",
                    "folder_path": str(ws),
                    "dispatch_mode": "plan",
                    "consensus": [],
                    "plan": [],
                    "members": [],
                }
                worker = {
                    "id": "m-1",
                    "name": "执行成员",
                    "sw_id": "codex",
                    "model": "gpt-5.4",
                    "perm": "write",
                    "role_kind": "worker",
                    "is_owner": False,
                    "synced_context": {},
                    "ext_session_id": "sid-live",
                }

                # Turn 1: default rules injected initially
                pkg1 = build_delivery_package(group=grp, member=worker, all_messages=[], direct_user_texts=["第一轮"])
                self.assertEqual(pkg1["sync_manifest"][0]["key"], "rules")
                self.assertEqual(pkg1["sync_manifest"][0]["status"], "initial")
                worker["synced_context"] = pkg1["new_synced_context"]

                # Turn 2: unchanged -> 0 chars
                pkg2 = build_delivery_package(group=grp, member=worker, all_messages=[], direct_user_texts=["第二轮"])
                self.assertEqual(pkg2["sync_manifest"][0]["status"], "unchanged")
                self.assertEqual(pkg2["sync_manifest"][0]["chars"], 0)
                worker["synced_context"] = pkg2["new_synced_context"]

                # Missing required placeholder `{{py_cmd}}` must be rejected!
                with self.assertRaises(PromptValidationError) as ctx:
                    save_prompt_override("role_member_rules", "<role>自定义规则但漏掉占位符</role>", db=db)
                self.assertEqual(ctx.exception.missing_placeholders, ["py_cmd"])

                # Save v1 override with required placeholder -> immediately triggers hash refresh on Turn 3!
                v1_text = "<role_v1>自定义成员总规 V1（工具命令：`{{py_cmd}} .unitable/toolkit/bin/unitable-tool`）</role_v1>"
                d1 = save_prompt_override("role_member_rules", v1_text, db=db)
                self.assertEqual(d1["status"], "customized")
                self.assertTrue(d1["has_override"])
                self.assertFalse(d1["has_prev"])

                pkg3 = build_delivery_package(group=grp, member=worker, all_messages=[], direct_user_texts=["第三轮"])
                self.assertEqual(pkg3["sync_manifest"][0]["status"], "updated")
                self.assertIn("自定义成员总规 V1", pkg3["full_prompt"])
                self.assertNotEqual(pkg2["new_synced_context"]["slots"]["rules"], pkg3["new_synced_context"]["slots"]["rules"])

                # Save v2 override -> prev_text stores v1; restore_prev rolls back to v1; reset returns default
                v2_text = "<role_v2>自定义成员总规 V2（命令：`{{py_cmd}}`）</role_v2>"
                d2 = save_prompt_override("role_member_rules", v2_text, db=db)
                self.assertTrue(d2["has_prev"])
                self.assertEqual(d2["prev_text"], v1_text)
                self.assertIn("自定义成员总规 V2", render_prompt("role_member_rules", {"py_cmd": "python3"}, db=db))

                d_prev = restore_prev_prompt_override("role_member_rules", db=db)
                self.assertEqual(d_prev["custom_text"], v1_text)
                self.assertEqual(d_prev["effective_text"], v1_text)
                self.assertEqual(d_prev["prev_text"], v2_text)

                # Simulate built-in default text update -> status must flip to `default_updated`
                orig_default = PROMPT_REGISTRY["role_member_rules"]["default_text"]
                with patch.dict(
                    PROMPT_REGISTRY["role_member_rules"],
                    {"default_text": orig_default + "\n<!-- simulated v7.1 upgrade -->"},
                ):
                    det_upd = get_prompt_detail("role_member_rules", db=db)
                    assert det_upd is not None
                    self.assertEqual(det_upd["status"], "default_updated")
                    self.assertNotEqual(det_upd["default_hash"], det_upd["base_hash"])

                # Reset back to built-in default
                d_rst = reset_prompt_override("role_member_rules", db=db)
                self.assertEqual(d_rst["status"], "default")
                self.assertFalse(d_rst["has_override"])
                self.assertEqual(d_rst["effective_text"], orig_default)

                # Override workflow skill & butler event brief -> immediately takes effect
                save_prompt_override("workflow_wf_wechat_channel_setup", "# 自定义微信换绑指引\n立即弹出微信扫码卡。", db=db)
                wf_blk = build_butler_workflow_skills_prompt_block(
                    db, user_text="我想换绑微信", softwares=[], wechat_status={}, groups=[]
                )
                self.assertIn("自定义微信换绑指引", wf_blk)

                save_prompt_override("butler_event_owner_contact_escalation", "自定义群主联系把关准则：优先立即提醒。", db=db)
                self.assertEqual(
                    get_effective_butler_event_brief("owner_contact_escalation", db=db),
                    "自定义群主联系把关准则：优先立即提醒。",
                )
            finally:
                db.close()

    def test_04_http_api_end_to_end_and_preview_targets(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                app = V5AppServer(data_dir=pathlib.Path(tmp), auto_scan_on_boot=False)
                srv = await asyncio.start_server(app.handle_connection, "127.0.0.1", 0)
                port = srv.sockets[0].getsockname()[1]
                loop = asyncio.get_running_loop()

                def _http_json(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
                    data = json.dumps(payload).encode("utf-8") if payload is not None else None
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}{path}",
                        data=data,
                        headers={"Content-Type": "application/json"} if data is not None else {},
                        method=method,
                    )
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    try:
                        with opener.open(req, timeout=5) as resp:
                            return resp.status, json.loads(resp.read().decode("utf-8"))
                    except urllib.error.HTTPError as he:
                        return he.code, json.loads(he.read().decode("utf-8"))

                try:
                    # Seed one group & two members for preview-targets test
                    proj = pathlib.Path(tmp) / "p1"
                    proj.mkdir()
                    g = app.db.create_group({"name": "提示词预览组", "goal": "测试预览目标", "folder_path": str(proj)})
                    m_owner = app.db.add_member(
                        {"group_id": g["id"], "sw_id": "codex", "name": "群主", "is_owner": True, "role_kind": "owner"}
                    )
                    m_dev = app.db.add_member(
                        {"group_id": g["id"], "sw_id": "codex", "name": "代码实现", "is_owner": False, "role_kind": "worker"}
                    )

                    # 1. GET /api/prompts
                    st, res_list = await loop.run_in_executor(None, lambda: _http_json("GET", "/api/prompts"))
                    self.assertEqual(st, 200)
                    self.assertTrue(res_list["ok"])
                    self.assertEqual(len(res_list["prompts"]), 41)

                    # 2. GET /api/prompts/preview-targets
                    st_t, res_t = await loop.run_in_executor(None, lambda: _http_json("GET", "/api/prompts/preview-targets"))
                    self.assertEqual(st_t, 200)
                    self.assertEqual(len(res_t["targets"]), 2)
                    roles_by_id = {t["member_id"]: t["role"] for t in res_t["targets"]}
                    self.assertEqual(roles_by_id[m_owner["id"]], "owner")
                    self.assertEqual(roles_by_id[m_dev["id"]], "worker")

                    # 3. GET /api/prompts/{id} (200 & 404)
                    st_d, res_d = await loop.run_in_executor(None, lambda: _http_json("GET", "/api/prompts/role_member_rules"))
                    self.assertEqual(st_d, 200)
                    self.assertEqual(res_d["prompt_id"], "role_member_rules")
                    self.assertEqual(res_d["status"], "default")
                    self.assertEqual(res_d["placeholders"], ["py_cmd"])

                    st_404, _ = await loop.run_in_executor(None, lambda: _http_json("GET", "/api/prompts/does_not_exist"))
                    self.assertEqual(st_404, 404)

                    # 4. PUT /api/prompts/{id} missing placeholder -> 400 with missing_placeholders
                    st_bad, res_bad = await loop.run_in_executor(
                        None,
                        lambda: _http_json("PUT", "/api/prompts/role_member_rules", {"custom_text": "缺少占位符的规则"}),
                    )
                    self.assertEqual(st_bad, 400)
                    self.assertEqual(res_bad["missing_placeholders"], ["py_cmd"])

                    # 5. PUT /api/prompts/{id} managed prompt -> 400
                    st_mng, _ = await loop.run_in_executor(
                        None,
                        lambda: _http_json("PUT", "/api/prompts/managed_preferences", {"custom_text": "尝试修改托管项"}),
                    )
                    self.assertEqual(st_mng, 400)

                    # 6. PUT v1 & v2 -> /api/bootstrap reflects live group_rules_text
                    st_p1, res_p1 = await loop.run_in_executor(
                        None,
                        lambda: _http_json("PUT", "/api/prompts/role_member_rules", {"custom_text": "规则版本1 {{py_cmd}}"}),
                    )
                    self.assertEqual(st_p1, 200)
                    self.assertEqual(res_p1["status"], "customized")

                    st_boot, res_boot = await loop.run_in_executor(None, lambda: _http_json("GET", "/api/bootstrap"))
                    self.assertEqual(st_boot, 200)
                    self.assertIn("规则版本1", res_boot["group_rules_text"])

                    st_p2, res_p2 = await loop.run_in_executor(
                        None,
                        lambda: _http_json("PUT", "/api/prompts/role_member_rules", {"custom_text": "规则版本2 {{py_cmd}}"}),
                    )
                    self.assertEqual(st_p2, 200)
                    self.assertTrue(res_p2["has_prev"])

                    # 7. POST restore-prev -> rolls back to v1
                    st_rp, res_rp = await loop.run_in_executor(
                        None,
                        lambda: _http_json("POST", "/api/prompts/role_member_rules/restore-prev", {}),
                    )
                    self.assertEqual(st_rp, 200)
                    self.assertEqual(res_rp["custom_text"], "规则版本1 {{py_cmd}}")

                    # 8. POST reset -> back to default
                    st_rs, res_rs = await loop.run_in_executor(
                        None,
                        lambda: _http_json("POST", "/api/prompts/role_member_rules/reset", {}),
                    )
                    self.assertEqual(st_rs, 200)
                    self.assertEqual(res_rs["status"], "default")
                    self.assertFalse(res_rs["has_override"])

                    # 9. POST restore-prev when no override/prev -> 400; unknown id -> 404
                    st_rp_err, _ = await loop.run_in_executor(
                        None,
                        lambda: _http_json("POST", "/api/prompts/role_member_rules/restore-prev", {}),
                    )
                    self.assertEqual(st_rp_err, 400)
                    st_rs_404, _ = await loop.run_in_executor(
                        None,
                        lambda: _http_json("POST", "/api/prompts/nonexistent/reset", {}),
                    )
                    self.assertEqual(st_rs_404, 404)
                finally:
                    srv.close()
                    await srv.wait_closed()
                    await app.shutdown()
                    app.db.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
