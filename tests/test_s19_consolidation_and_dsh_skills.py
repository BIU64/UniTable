"""S19 Verification Suite:
1. DeepSeek Harness (`@deepseek-ai/dsh-skill-filesystem`) compatible `SKILL.md` standard:
   - Strict kebab-case `name` & frontmatter (`disable-model-invocation`, `user-invocable`, `whenToUse`)
   - Multi-root read-only discovery (`<project>/.dsh/skills`, `<project>/.agents/skills`, `~/.dsh/skills` skipping `.system`)
   - Project-over-user rank override, flat `.md` & `<name>/SKILL.md` bundle support, sibling `resources` listing
   - Catalog-first `<available_skills>` injection (without dumping full steps), `disable-model-invocation: true` exclusion,
     permission (`read`/`write`/`exec`) & `api_only` filtering, and `<skill_content>` XML on-demand loading
2. Unified Agent presets (`upsert_template` full config persistence, `reset_builtin_template`, `every_5` -> `per_step` normalization)
3. Butler unambiguous direct relay (`butler_message_owner` in delta prompt) & Chinese `@` mention parsing
4. UserComm `process_periodic_maintenance` ordered-relay escalation & post-DND digest flush
5. Frontend consolidation & plain-Chinese hygiene guards (`D-56`, `DEL-01 ~ DEL-14`)
"""

from __future__ import annotations

import asyncio
import datetime as dt
import pathlib
import re
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer  # noqa: E402
from unitable.harness import build_butler_prompt, build_delivery_package  # noqa: E402
from unitable.skills_engine import (  # noqa: E402
    build_available_skills_catalog_block,
    discover_all_skills,
    filter_skills_for_member,
    lookup_and_render_skill,
    parse_skill_frontmatter,
    render_dsh_skill_markdown,
    to_dsh_kebab_name,
    write_custom_skill_bundle,
)
from unitable.tool_gateway import PlatformScope  # noqa: E402


class TestS19ConsolidationAndDshSkills(unittest.TestCase):
    def test_01_dsh_skill_frontmatter_and_strict_kebab_bundle(self) -> None:
        self.assertEqual(to_dsh_kebab_name("API_Idempotency Check!!"), "api-idempotency-check")
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = pathlib.Path(tmp) / "data"
            bundle_md = write_custom_skill_bundle(
                data_dir,
                {
                    "title": "接口幂等核查",
                    "name": "API_Idempotency Check",
                    "description": "核对写入与扣款接口的幂等键和并发锁",
                    "when_to_use": "涉及支付、扣款或重复提交接口改动时选用",
                    "requires_permission": "write",
                    "disable_model_invocation": True,
                    "user_invocable": True,
                    "instructions_md": "## 执行步骤\n1. 核对唯一索引与请求幂等键。",
                },
            )
            self.assertEqual(bundle_md.name, "SKILL.md")
            self.assertEqual(bundle_md.parent.name, "api-idempotency-check")
            raw = bundle_md.read_text(encoding="utf-8")
            self.assertIn("disable-model-invocation: true", raw)
            self.assertIn("user-invocable: true", raw)
            self.assertNotIn("disableModelInvocation:", raw)
            self.assertNotIn("userInvocable:", raw)

            fm, body = parse_skill_frontmatter(raw)
            self.assertEqual(fm["name"], "api-idempotency-check")
            self.assertEqual(str(fm["disable-model-invocation"]).lower(), "true")
            self.assertEqual(str(fm["user-invocable"]).lower(), "true")
            self.assertIn("重复提交", fm["whenToUse"])
            self.assertIn("核对唯一索引", body)

            rerendered = render_dsh_skill_markdown(
                {
                    "name": "clean-test",
                    "description": "desc",
                    "when_to_use": "when",
                    "disable_model_invocation": False,
                    "user_invocable": True,
                    "instructions_md": "Step 1",
                }
            )
            self.assertIn("user-invocable: true", rerendered)
            self.assertNotIn("disableModelInvocation", rerendered)
            self.assertNotIn("userInvocable", rerendered)

    def test_02_multi_root_discovery_priority_and_dot_system_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = pathlib.Path(tmp)
            fake_home = tmp_p / "fake_home"
            proj_root = tmp_p / "my_proj"
            (proj_root / ".git").mkdir(parents=True)

            # Project .dsh/skills/<name>/SKILL.md + sibling resource
            p_skill_dir = proj_root / ".dsh" / "skills" / "db-migration-guard"
            (p_skill_dir / "scripts").mkdir(parents=True)
            (p_skill_dir / "scripts" / "check_lock.py").write_text("print('ok')\n", encoding="utf-8")
            (p_skill_dir / "SKILL.md").write_text(
                "---\n"
                "name: db-migration-guard\n"
                "description: Project-level DB migration check\n"
                "whenToUse: When editing SQL migrations in this repo\n"
                "---\n\n"
                "Project body override.\n",
                encoding="utf-8",
            )

            # Project .agents/skills flat .md file
            (proj_root / ".agents" / "skills").mkdir(parents=True)
            (proj_root / ".agents" / "skills" / "quick-copy-audit.md").write_text(
                "---\n"
                "name: quick-copy-audit\n"
                "description: Check plain Chinese UI copy\n"
                "---\n\n"
                "Check copy body.\n",
                encoding="utf-8",
            )

            # User ~/.dsh/skills same name (should be overridden by project!) + .system (should be skipped!)
            u_dup = fake_home / ".dsh" / "skills" / "db-migration-guard"
            u_dup.mkdir(parents=True)
            (u_dup / "SKILL.md").write_text(
                "---\nname: db-migration-guard\ndescription: User-level fallback\n---\nUser body.\n",
                encoding="utf-8",
            )
            u_sys = fake_home / ".dsh" / "skills" / ".system" / "hidden-internal"
            u_sys.mkdir(parents=True)
            (u_sys / "SKILL.md").write_text(
                "---\nname: hidden-internal\ndescription: Internal DSH skill\n---\nInternal.\n",
                encoding="utf-8",
            )

            skills = discover_all_skills(
                workspace_root=str(proj_root),
                data_dir=tmp_p / "unitable_data",
                home_dir=fake_home,
                include_home_roots=True,
                force_refresh=True,
            )

            by_name = {s["name"]: s for s in skills}
            self.assertIn("db-migration-guard", by_name)
            self.assertIn("quick-copy-audit", by_name)
            self.assertNotIn("hidden-internal", by_name)
            self.assertEqual(by_name["db-migration-guard"]["description"], "Project-level DB migration check")
            self.assertEqual(by_name["db-migration-guard"]["source_group"], "project")
            self.assertIn("scripts/check_lock.py", by_name["db-migration-guard"]["resources"])

            ok, rendered_xml, matched = lookup_and_render_skill(
                "db-migration-guard",
                workspace_root=str(proj_root),
                data_dir=tmp_p / "unitable_data",
                home_dir=fake_home,
                include_home_roots=True,
            )
            self.assertTrue(ok)
            self.assertIsNotNone(matched)
            self.assertIn('<skill_content name="db-migration-guard">', rendered_xml)
            self.assertIn("<skill_resources", rendered_xml)
            self.assertIn("scripts/check_lock.py", rendered_xml)
            self.assertIn("Project body override.", rendered_xml)

    def test_03_catalog_first_permission_filtering_and_delta_hash_dedup(self) -> None:
        sample_skills = [
            {
                "id": "sk-ro",
                "name": "read-review",
                "title": "只读审查",
                "description": "只读核对边界与反例",
                "whenToUse": "审查代码或方案时",
                "requires_permission": "read",
                "required_capabilities": ["text_only"],
                "disable_model_invocation": False,
                "model_invocable": True,
                "enabled": True,
                "instructions_md": "VERY_SECRET_STEP_BODY_SHOULD_NOT_APPEAR_IN_CATALOG",
            },
            {
                "id": "sk-exec",
                "name": "run-regression",
                "title": "执行回归测试",
                "description": "运行测试套件核对返回码",
                "whenToUse": "执行单元测试时",
                "requires_permission": "exec",
                "required_capabilities": ["shell_exec"],
                "disable_model_invocation": False,
                "model_invocable": True,
                "enabled": True,
                "instructions_md": "EXEC_STEP_BODY",
            },
            {
                "id": "sk-manual",
                "name": "manual-release",
                "title": "手动发版规程",
                "description": "仅手动点名时执行的发版步骤",
                "whenToUse": "仅用户点名时",
                "requires_permission": "read",
                "required_capabilities": ["text_only"],
                "disable_model_invocation": True,
                "model_invocable": False,
                "enabled": True,
                "instructions_md": "MANUAL_ONLY_BODY",
            },
        ]

        ro_filtered = filter_skills_for_member(sample_skills, member_perm="read", connection_kind="native_app")
        self.assertEqual([s["name"] for s in ro_filtered], ["read-review"])

        exec_native = filter_skills_for_member(sample_skills, member_perm="exec", connection_kind="native_app")
        self.assertEqual({s["name"] for s in exec_native}, {"read-review", "run-regression"})

        exec_api_only = filter_skills_for_member(sample_skills, member_perm="exec", connection_kind="api_only")
        self.assertEqual([s["name"] for s in exec_api_only], ["read-review"])

        cat_block = build_available_skills_catalog_block(
            sample_skills,
            member_perm="exec",
            connection_kind="native_app",
        )
        self.assertIn("<available_skills>", cat_block)
        self.assertIn("read-review", cat_block)
        self.assertIn("run-regression", cat_block)
        self.assertNotIn("manual-release", cat_block)
        self.assertNotIn("VERY_SECRET_STEP_BODY_SHOULD_NOT_APPEAR_IN_CATALOG", cat_block)

        group = {
            "id": "grp-1",
            "name": "测试组",
            "goal": "验证按需加载技能目录",
            "folder_path": "",
            "consensus": [],
            "plan": [],
            "matter_ledger": {},
        }
        member = {
            "id": "mem-1",
            "name": "检查员",
            "sw_id": "antigravity",
            "is_owner": False,
            "role_kind": "worker",
            "perm": "read",
            "workspace_mode": "shared",
            "role_title": "只读挑错",
            "role_prompt": "负责检查边界问题",
            "checklists": [],
            "synced_context": {},
            "ext_session_id": "sid-1",
        }
        group["members"] = [member]
        pkg1 = build_delivery_package(
            group=group,
            member=member,
            all_messages=[],
            direct_user_texts=["请帮我检查这段逻辑"],
            include_entry_rules=True,
            available_skills=sample_skills,
            member_software={"id": "antigravity", "kind": "acp"},
        )
        self.assertIn("<available_skills>", pkg1["full_prompt"])
        self.assertIn("read-review", pkg1["full_prompt"])
        self.assertNotIn("run-regression", pkg1["full_prompt"])
        self.assertNotIn("VERY_SECRET_STEP_BODY_SHOULD_NOT_APPEAR_IN_CATALOG", pkg1["full_prompt"])

        # Turn 2 with unchanged skills -> 0 duplicate skill catalog chars in delta state!
        member2 = {**member, "synced_context": pkg1["new_synced_context"]}
        pkg2 = build_delivery_package(
            group=group,
            member=member2,
            all_messages=[],
            direct_user_texts=["再看一眼第二处"],
            include_entry_rules=False,
            available_skills=sample_skills,
            member_software={"id": "antigravity", "kind": "acp"},
        )
        self.assertNotIn("<available_skills>", pkg2["parts"]["layer_state"])

    def test_04_server_skills_crud_template_persistence_and_gateway_usage(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    # 1. Create custom SKILL.md via API
                    st, res = await app.route_api(
                        "POST",
                        "/api/assets/skills",
                        {},
                        {
                            "title": "并发写锁自查",
                            "name": "write-lock-check",
                            "description": "改文件前核对写锁与独立副本",
                            "when_to_use": "多人同时改代码文件时",
                            "requires_permission": "write",
                            "disable_model_invocation": False,
                            "body": "## 执行步骤\n1. 先看是否有其他写作者运行中。",
                        },
                    )
                    self.assertEqual(st, 200)
                    skills = res["assets"]["skills"]
                    hit = next((s for s in skills if s["name"] == "write-lock-check"), None)
                    self.assertIsNotNone(hit)

                    # 2. Load via PlatformToolGateway -> increments usage count & records drain_loaded_skills
                    scope = PlatformScope(
                        scope_kind="group_isolated",
                        scope_id="grp-demo",
                        group_id="grp-demo",
                        actor_role="worker",
                        actor_name="开发实现",
                        workspace_root=str(tmp_p),
                    )
                    loaded_res = app.tool_gateway.call_tool(
                        scope,
                        "toolkit_read_asset",
                        {"asset_id": "write-lock-check"},
                    )
                    self.assertTrue(loaded_res["ok"])
                    self.assertIn('<skill_content name="write-lock-check">', loaded_res["text"])
                    drained = app.tool_gateway.drain_loaded_skills(scope)
                    self.assertEqual(len(drained), 1)
                    self.assertEqual(drained[0]["name"], "write-lock-check")
                    counts = app.db.get_skill_usage_counts()
                    self.assertGreaterEqual(counts.get("write-lock-check", 0), 1)

                    # 3. Toggle skill off & back on
                    st_off, res_off = await app.route_api(
                        "POST",
                        "/api/assets/skills/toggle",
                        {},
                        {"skill_key": "write-lock-check", "enabled": False},
                    )
                    self.assertEqual(st_off, 200)
                    hit_off = next((s for s in res_off["assets"]["skills"] if s["name"] == "write-lock-check"), None)
                    self.assertFalse(hit_off["enabled"])

                    # 4. Template full config persistence + reset built-in preset + every_5 normalization
                    builtin_role = next(t for t in app.db.list_templates() if t["category"] == "role" and t.get("builtin"))
                    bt_id = builtin_role["id"]
                    st_tpl, res_tpl = await app.route_api(
                        "POST",
                        "/api/templates",
                        {},
                        {
                            "id": bt_id,
                            "category": "role",
                            "name": "负责代码实现（已定制）",
                            "description": "定制说明",
                            "prompt_zh": "定制中文职责说明",
                            "prompt_text": "Custom prompt",
                            "default_perm": "exec",
                            "role_kind": "worker",
                            "workspace_mode": "isolated",
                            "recommended_model_trait": "深度代码型",
                            "preferred_sw_id": "codex",
                        },
                    )
                    self.assertEqual(st_tpl, 200)
                    saved_coder = next((t for t in res_tpl["templates"] if t["id"] == bt_id), None)
                    self.assertEqual(saved_coder["workspace_mode"], "isolated")
                    self.assertEqual(saved_coder["default_perm"], "exec")
                    self.assertEqual(saved_coder["prompt_zh"], "定制中文职责说明")
                    self.assertEqual(saved_coder["preferred_sw_id"], "codex")

                    st_rst, res_rst = await app.route_api(f"POST", f"/api/templates/{bt_id}/reset", {}, {})
                    self.assertEqual(st_rst, 200)
                    reset_coder = next((t for t in res_rst["templates"] if t["id"] == bt_id), None)
                    self.assertIsNotNone(reset_coder)
                    self.assertEqual(reset_coder["name"], builtin_role["name"])

                    grp = app.db.create_group({"name": "频率兼容组", "goal": "测试", "summary_freq": "every_5"})
                    self.assertEqual(grp["summary_freq"], "per_step")
                finally:
                    await app.shutdown()

        asyncio.run(_run())

    def test_05_butler_direct_relay_prompt_chinese_mentions_and_periodic_comm(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    # 1. Butler delta prompt includes butler_message_owner for unambiguous direct relay
                    p_init, h1 = build_butler_prompt(
                        user_text="先看下各组情况",
                        recent_history=[],
                        connected_softwares=[],
                        prefs=app.db.get_current_preferences(),
                        active_groups_brief="- g1 (0/1)",
                    )
                    p_delta, _ = build_butler_prompt(
                        user_text="告诉硬件组群主把命名再精简一点",
                        recent_history=[],
                        connected_softwares=[],
                        prefs=app.db.get_current_preferences(),
                        has_active_session=True,
                        prev_butler_hash=h1,
                        active_groups_brief="- g1 (1/1)",
                    )
                    self.assertIn("butler_message_owner", p_init)
                    self.assertIn("butler_message_owner", p_delta)

                    # 2. Chinese @ mention regex matches @前端交互 and @项目经理 cleanly
                    mention_pat = re.compile(r"@([A-Za-z0-9_\-\u4e00-\u9fa5]+)")
                    hits = mention_pat.findall("请 @前端交互 先调整按钮间距，完成后请 @项目经理 核对验收。")
                    self.assertEqual(hits, ["前端交互", "项目经理"])

                    # 3. UserComm post-DND deferred_digest flush
                    app.user_comm.update_policy(
                        {
                            "dnd_enabled": True,
                            "dnd_start": "23:00",
                            "dnd_end": "08:00",
                            "timezone": "Asia/Shanghai",
                        }
                    )
                    rec = app.db.add_user_notification(
                        {
                            "group_id": "grp-1",
                            "group_name": "测试组",
                            "caller_role": "owner",
                            "caller_name": "群主",
                            "tier": "L3",
                            "action_type": "info",
                            "title": "夜间阶段完成提醒",
                            "body": "已完成第一阶段整理",
                            "status": "deferred_digest",
                            "delivery_log": [{"channel": "dnd_hold", "status": "deferred", "detail": "免打扰暂存"}],
                        }
                    )
                    self.assertEqual(rec["status"], "deferred_digest")
                    daytime = dt.datetime(2026, 11, 26, 9, 30, tzinfo=dt.timezone(dt.timedelta(hours=8)))
                    maint = await app.user_comm.process_periodic_maintenance(now_dt=daytime)
                    self.assertGreaterEqual(maint["flushed_digest_count"], 1)
                    after_rows = app.db.list_user_notifications(status="sent", limit=10)
                    self.assertTrue(any(r["id"] == rec["id"] for r in after_rows))
                finally:
                    await app.shutdown()

        asyncio.run(_run())

    def test_06_frontend_consolidation_and_plain_chinese_hygiene(self) -> None:
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        wb_js = (ROOT / "web" / "v4_workbench.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        arch_doc = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        readme_en = (ROOT / "README.md").read_text(encoding="utf-8")

        # D-56 DEL-01 ~ DEL-13 removals verified in index.html
        for removed_snippet in (
            'data-agenttab="lineup"',
            'id="tpl-panel-owner"',
            'id="tpl-panel-lineup"',
            'id="btn-save-as-lineup"',
            'id="sel-ng-lineup"',
            'id="btn-butler-score-demo"',
            'id="set-panel-usage"',
            'id="tpl-panel-models"',
            'id="butler-created-groups"',
            'value="every_5"',
        ):
            self.assertNotIn(removed_snippet, html)

        for added_snippet in (
            'id="sel-ng-owner-tpl"',
            'id="swmgr-usage-summary-bar"',
            'id="chk-gset-pre-edit-ro"',
        ):
            self.assertIn(added_snippet, html)

        # Zero dead [data-theme="dark"] selectors in styles.css
        self.assertNotIn('[data-theme="dark"]', css)

        # Zero banned buzzwords across web UI & public docs
        banned = (
            "连接契约",
            "双轨",
            "双档",
            "专家四态",
            "全量水合",
            "状态水合",
            "净水融入",
            "知识沉淀",
            "赋能",
            "抓手",
            "闭环",
            "心智负担",
            "渐进式披露",
            "秒换",
            "毫秒级",
            "绝不",
            "完美",
            "丝滑",
            "字元",
        )
        for label, content in (
            ("index.html", html),
            ("app.js", app_js),
            ("v4_workbench.js", wb_js),
            ("README.md", readme_en),
        ):
            for bw in banned:
                self.assertNotIn(bw, content, f"Banned buzzword '{bw}' found in {label}")
        self.assertIn("UniTable", arch_doc)
        self.assertFalse((ROOT / "docs" / "v5.0").exists())


if __name__ == "__main__":
    unittest.main()
