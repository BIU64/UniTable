#!/usr/bin/env python3
"""Automated Verification Suite for Three-Tier Memory, 5-Block User Profile, Project Wiki & Dream Consolidation (`S14-v0.3`)."""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer
from unitable.harness import (
    build_butler_prompt,
    build_delivery_package,
    build_owner_opening_prompt,
)
from unitable.memory_engine import (
    DeterministicWikiLinter,
    ProjectWikiStore,
)
from unitable.platform_tools_p2 import record_memory_note, search_layered_memory


class TestS14MemoryWikiAndDream(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="unitable_s14_test_")
        self.base = pathlib.Path(self._tmp.name)
        self.app = V5AppServer(data_dir=self.base / "data", auto_scan_on_boot=False)
        self.db = self.app.db
        self.orch = self.app.orch

    def tearDown(self) -> None:
        asyncio.run(self.app.shutdown())
        self.app.registry.close_all()
        self.db.close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, query: dict | None = None):
        return asyncio.run(self.app.route_api(method, path, query or {}, body or {}))

    def test_01_three_tier_isolation_and_archive_cross_group_handoff(self) -> None:
        # 1. Scratch group using default folder does NOT initialize or expose Project Wiki
        scratch_grp = self.db.create_group({"name": "随口一问组", "goal": "对比两款显示器参数"})
        code, wiki_scratch = self._req("GET", f"/api/groups/{scratch_grp['id']}/wiki")
        self.assertEqual(code, 200)
        self.assertFalse(wiki_scratch["enabled"])

        # 2. Dedicated project folder shared across Group A and Group B
        proj_dir = self.base / "my_product_repo"
        proj_dir.mkdir(parents=True)
        (proj_dir / "src").mkdir()
        (proj_dir / "src" / "auth.py").write_text("def verify(): pass\n", encoding="utf-8")

        code_a, res_a = self._req(
            "POST",
            "/api/groups",
            {
                "name": "登录改造组",
                "goal": "统一鉴权令牌校验规则",
                "folder_path": str(proj_dir),
                "consensus": [
                    "鉴权接口统一使用 `src/auth.py` 中的 `verify()` 校验",
                    "本轮只出调研报告先别动代码",  # Ephemeral turn constraint: must NOT pollute durable Project Wiki!
                ],
            },
        )
        self.assertIn(code_a, (200, 201))
        grp_a = res_a["group"]
        gid_a = grp_a["id"]
        self.db.update_group(
            gid_a,
            {
                "consensus": [
                    "鉴权接口统一使用 `src/auth.py` 中的 `verify()` 校验",
                    "本轮只出调研报告先别动代码",
                ]
            },
        )

        self.db.add_message(
            {
                "group_id": gid_a,
                "sender_id": "user",
                "sender_name": "我",
                "kind": "chat",
                "text": "昨天测试过会话过期时间定为 24 小时，另外严禁在普通日志打印明文密钥。",
            }
        )
        self.db.add_message(
            {
                "group_id": gid_a,
                "sender_id": "m1",
                "sender_name": "codex-1",
                "kind": "chat",
                "text": "已核对 `src/auth.py` 完成方案确认。",
            }
        )

        # Archiving Group A automatically consolidates durable project knowledge & finding aid
        code_arch, _ = self._req("PATCH", f"/api/groups/{gid_a}", {"archived": True})
        self.assertEqual(code_arch, 200)
        self.assertTrue((proj_dir / ".gitignore").exists())
        self.assertIn(".unitable/", (proj_dir / ".gitignore").read_text(encoding="utf-8"))

        code_w, wiki_ov = self._req("GET", f"/api/groups/{gid_a}/wiki")
        self.assertEqual(code_w, 200)
        self.assertTrue(wiki_ov["enabled"])
        self.assertTrue(wiki_ov["initialized"])
        idx_md = wiki_ov["index_markdown"]
        self.assertIn("src/auth.py", idx_md)
        self.assertIn("[状态: 现行有效]", idx_md)
        self.assertIn("登录改造组", idx_md)
        self.assertIn("#1-#2", idx_md)  # 80% Archival Finding Aid message pointer!
        self.assertNotIn("本轮只出调研报告先别动代码", idx_md)  # Ephemeral constraint excluded!
        self.assertNotIn("昨天", idx_md)  # Relative date normalized!

        # 3. Group B on the same project folder automatically receives Project Wiki index on first turn, 0 chars on unchanged 2nd turn
        grp_b = self.db.create_group({"name": "权限二期组", "goal": "新增角色细分检查", "folder_path": str(proj_dir), "is_default_folder": False})
        mem_b = self.db.add_member({"group_id": grp_b["id"], "sw_id": "codex", "name": "codex-1", "is_owner": True, "perm": "read"})
        grp_b_full = self.db.get_group(grp_b["id"])
        assert grp_b_full is not None

        pkg_1 = build_delivery_package(
            group=grp_b_full,
            member=mem_b,
            all_messages=[],
            direct_user_texts=["开始评估"],
            pref_summary="Plain Chinese",
        )
        self.assertIn("### Project Wiki & Finding Aid (`.unitable/wiki/INDEX.md`)", pkg_1["full_prompt"])
        self.assertIn("src/auth.py", pkg_1["full_prompt"])

        mem_b_turn2 = dict(mem_b)
        mem_b_turn2["ext_session_id"] = "sess-1"
        mem_b_turn2["synced_context"] = {**pkg_1["new_synced_context"], "_ext_sid": "sess-1"}
        pkg_2 = build_delivery_package(
            group=grp_b_full,
            member=mem_b_turn2,
            all_messages=[],
            direct_user_texts=["继续"],
            pref_summary="Plain Chinese",
        )
        wiki_slot = next(s for s in pkg_2["sync_manifest"] if s["key"] == "project_wiki")
        self.assertEqual(wiki_slot["status"], "unchanged")
        self.assertEqual(wiki_slot["chars"], 0)

    def test_02_five_block_global_profile_redline_lock_and_butler_confirm_card(self) -> None:
        # 1. Check 5-block GET/PUT and subjective personality label sanitization
        code_g, data_g = self._req("GET", "/api/preferences")
        self.assertEqual(code_g, 200)
        self.assertTrue(data_g["dream_settings"]["dream_auto_enabled"])
        sec = data_g["preferences"]["profile_sections"]
        for k in ("forbidden_rules", "dislikes", "work_habits", "user_background", "specialty_topics"):
            self.assertIn(k, sec)

        new_sec = {
            "forbidden_rules": [
                {"id": "f-lock-1", "text": "未经确认禁止修改已定稿的设计文档", "locked": True},
            ],
            "dislikes": ["反感回复开头写客套恭维废话"],
            "work_habits": ["先确认方案和规则再开始改代码"],
            "user_background": {"role_and_domain": "完美主义者，负责跨软件协同架构", "familiar_tech": "Python, JS", "shorthand_notes": ""},
            "specialty_topics": [{"id": "tp-ui", "title": "界面排版", "content": "少用加粗，一段最多一处"}],
        }
        code_put, saved_res = self._req("PUT", "/api/preferences", {"profile_sections": new_sec, "version_label": "v1.1 五区块测试"})
        self.assertEqual(code_put, 200)
        saved_sec = saved_res["preferences"]["profile_sections"]
        # Subjective label "完美主义者" must be scrubbed!
        self.assertNotIn("完美主义者", saved_sec["user_background"]["role_and_domain"])
        self.assertTrue((self.base / "data" / "memory" / "global" / "PROFILE_INDEX.md").exists())

        # 2. Hard lock guard: background save (`allow_user_unlock=False`) cannot erase locked redlines!
        tampered = dict(saved_sec)
        tampered["forbidden_rules"] = []
        after_bg = self.db.save_new_preference_version(
            version_label="后台测试",
            profile_sections=tampered,
            allow_user_unlock=False,
        )
        locked_texts = [r["text"] for r in after_bg["profile_sections"]["forbidden_rules"]]
        self.assertIn("未经确认禁止修改已定稿的设计文档", locked_texts)

        # 3. Butler `pref_confirm_card` routes `forbidden`, `dislike`, `habit` into their dedicated blocks ONLY upon confirmation
        bmsg = self.db.add_butler_message(
            {
                "sender": "butler",
                "text": "整理了两条新准则请确认",
                "card": {
                    "card_kind": "pref_confirm_card",
                    "status": "pending",
                    "title": "个人画像更新确认",
                    "summary_after": "保持平实中文，先文档后代码",
                    "items": [
                        {"category": "forbidden", "topic": "禁止事项", "before": "", "after": "禁止擅自删除历史归档文件", "checked": True},
                        {"category": "dislike", "topic": "排斥项", "before": "", "after": "反感满屏感叹号", "checked": True},
                    ],
                },
            }
        )
        # Before user confirms, formal profile must NOT contain the proposed items
        before_confirm = self.db.get_current_preferences()["profile_sections"]
        self.assertNotIn("反感满屏感叹号", before_confirm["dislikes"])

        res_conf = asyncio.run(self.orch.submit_butler_card_action(bmsg["id"], {"action": "confirm"}))
        self.assertTrue(res_conf["ok"])
        after_confirm = res_conf["preferences"]["profile_sections"]
        self.assertIn("禁止擅自删除历史归档文件", [r["text"] for r in after_confirm["forbidden_rules"]])
        self.assertIn("反感满屏感叹号", after_confirm["dislikes"])

        # 4. Export standard AGENTS.md
        code_exp, exp_res = self._req("POST", "/api/preferences/export-agents-md", {"target_path": str(self.base / "exported")})
        self.assertEqual(code_exp, 200)
        self.assertIn("禁止擅自删除历史归档文件", exp_res["markdown"])
        self.assertTrue((self.base / "exported" / "AGENTS.md").exists())

    def test_03_deterministic_linter_snapshots_conflicts_and_zero_cost_idle_dream(self) -> None:
        proj = self.base / "engine_repo"
        proj.mkdir(parents=True)
        old_file = proj / "unitable" / "legacy_mod.py"
        old_file.parent.mkdir(parents=True)
        old_file.write_text("x = 1\n", encoding="utf-8")

        grp = self.db.create_group({"name": "内核改造组", "goal": "升级存储模块", "folder_path": str(proj), "is_default_folder": False})
        gid = grp["id"]

        # Record two conflicting project notes + one valid file reference
        record_memory_note(db=self.db, workspace_root=proj, group_id=gid, scope="project", category="decision", text="默认端口：8765", msg_no=3)
        record_memory_note(db=self.db, workspace_root=proj, group_id=gid, scope="project", category="decision", text="默认端口：9090", msg_no=5)
        record_memory_note(db=self.db, workspace_root=proj, group_id=gid, scope="project", category="fact", text="旧逻辑位于 `unitable/legacy_mod.py`（昨天核对）", msg_no=6)

        # Manual consolidate #1
        code_c1, res_c1 = self._req("POST", f"/api/groups/{gid}/wiki/consolidate", {"mode": "fast", "force": False})
        self.assertEqual(code_c1, 200)
        ov1 = res_c1["overview"]
        self.assertEqual(len(ov1["conflicts"]), 1)
        self.assertIn("发现 1 处说法不一致", ov1["index_markdown"])
        self.assertNotIn("昨天", ov1["index_markdown"])
        self.assertLessEqual(ov1["lint"]["index_lines"], 150)

        # Delete `unitable/legacy_mod.py` -> DeterministicWikiLinter detects missing path with 0 Tokens!
        old_file.unlink()
        lint_check = DeterministicWikiLinter.inspect(proj)
        self.assertTrue(any(m["path"] == "unitable/legacy_mod.py" for m in lint_check["missing_paths"]))

        # Resolve conflict via API -> creates snapshot of previous state & updates INDEX.md
        conf_id = ov1["conflicts"][0]["id"]
        code_rc, res_rc = self._req("POST", f"/api/groups/{gid}/wiki/resolve-conflict", {"conflict_id": conf_id, "chosen_option": "b"})
        self.assertEqual(code_rc, 200)
        self.assertEqual(len(res_rc["overview"]["conflicts"]), 0)
        self.assertIn("9090", res_rc["overview"]["index_markdown"])
        snaps = res_rc["overview"]["snapshots"]
        self.assertGreaterEqual(len(snaps), 1)

        # Search layered memory returns validity status & hit_count
        s_res = search_layered_memory(db=self.db, workspace_root=proj, group_id=gid, query="9090", scope="project")
        self.assertTrue(s_res["hits"])
        self.assertEqual(s_res["hits"][0]["status"], "现行有效")

        # Snapshot 1-click rollback restores pre-resolution state!
        code_rb, res_rb = self._req("POST", f"/api/groups/{gid}/wiki/restore", {"snapshot_id": snaps[0]["id"]})
        self.assertEqual(code_rb, 200)
        self.assertEqual(len(res_rb["overview"]["conflicts"]), 1)

        # Path traversal write outside `.unitable/wiki/` is hard-blocked
        store = ProjectWikiStore(proj)
        with self.assertRaises(PermissionError):
            store.write_page("../../hacked.md", "# bad")

        # Zero-cost guard: when no new messages/notes exist, model_runner is NEVER invoked
        calls = []

        async def _spy_runner(p: str, d: dict) -> str:
            calls.append(p)
            return ""

        res_zero = asyncio.run(
            self.orch.run_project_wiki_consolidation(
                group_id=gid,
                trigger="scheduled",
                force=False,
                model_runner_override=_spy_runner,
            )
        )
        self.assertEqual(res_zero["status"], "no_delta_zero_cost")
        self.assertEqual(len(calls), 0)

        # Busy deferral guard: when any member is running, scheduled dream pass defers immediately
        m_busy = self.db.add_member({"group_id": gid, "sw_id": "codex", "name": "codex-busy", "state": "running"})
        self.db.update_member(m_busy["id"], {"state": "running"})
        res_busy = asyncio.run(self.orch.run_scheduled_dream_pass(model_runner_override=_spy_runner))
        self.assertEqual(res_busy["status"], "deferred_busy")
        self.assertEqual(len(calls), 0)

    def test_04_frontend_memory_wiki_ux_i18n_and_guidance_compliance(self) -> None:
        import re as _re
        import subprocess

        web_dir = ROOT / "web"
        index_html = (web_dir / "index.html").read_text(encoding="utf-8")
        app_js = (web_dir / "app.js").read_text(encoding="utf-8")
        styles_css = (web_dir / "styles.css").read_text(encoding="utf-8")
        i18n_js = (web_dir / "i18n.js").read_text(encoding="utf-8")

        # 1. JS syntax check on modified web scripts
        for script_name in ("app.js", "i18n.js"):
            chk = subprocess.run(["node", "--check", str(web_dir / script_name)], capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, f"Syntax error in {script_name}: {chk.stderr}")

        # 2. Index HTML & App JS wire up Project Wiki tab, inline wiki editor, and 5-block profile form
        self.assertIn('id="btn-fsrc-wiki"', index_html)
        self.assertIn('id="btn-edit-md-file"', index_html)
        self.assertIn("renderProjectWikiList", app_js)
        self.assertIn("loadAndShowWikiPage", app_js)
        self.assertIn("prefs-form-root", app_js)
        self.assertIn('name="dream_interval_hours"', app_js)
        self.assertIn("project_wiki_updated", app_js)

        # 3. Accordion & CSS motion compliance: no headings inside <summary>, interpolate-size + reduced-motion guard
        for summary_match in _re.findall(r"<summary[^>]*>(.*?)</summary>", app_js, flags=_re.DOTALL):
            self.assertIsNone(_re.search(r"<h[1-6]\b", summary_match), "Must not nest heading elements inside <summary>")
        self.assertIn(".prefs-fold-details::details-content", styles_css)
        self.assertIn("interpolate-size: allow-keywords", styles_css)

        # 4. Bilingual dictionary coverage for newly added UI labels
        for zh_key in (
            "项目百科",
            "编辑百科",
            "保存百科",
            "立即整理",
            "1. 禁止 AI 做的事（必守红线）",
            "2. 排斥与厌恶清单（反感雷区）",
            "3. 做事习惯与客观个人背景",
            "5. 后台定期整理设置",
            "记入避雷",
            "为本组开启项目百科",
            "原文直达：",
        ):
            self.assertIn(zh_key, i18n_js)
        self.assertIn("wiki-msg-jump-bar", app_js)
        self.assertIn("head-dislike-mem-btn", app_js)

    def test_05_s14_v03_end_to_end_live_links_fix_regression(self) -> None:
        # 1. Auto-created workspace (`is_default_folder=True`) with real project file or plan enables Project Wiki automatically
        auto_grp = self.db.create_group({"name": "儿童单词卡应用", "goal": "开发互动背单词页面"})
        code_empty, w_empty = self._req("GET", f"/api/groups/{auto_grp['id']}/wiki")
        self.assertEqual(code_empty, 200)
        self.assertFalse(w_empty["enabled"])

        # Once a real project file is generated inside its workspace, Project Wiki turns on automatically
        ws_auto = pathlib.Path(auto_grp["folder_path"])
        (ws_auto / "index.html").write_text("<h1>Word App</h1>\n", encoding="utf-8")
        self.db.add_message({"group_id": auto_grp["id"], "sender_id": "user", "sender_name": "我", "kind": "chat", "text": "确定采用卡片翻转交互。"})
        enriched = self.orch._enrich_group_for_client(self.db.get_group(auto_grp["id"]))
        self.assertTrue(enriched["wiki_enabled"])

        # Manual `dream-run` bypasses 12h cooldown & 20-msg threshold and consolidates immediately
        self.db.set_setting("dream_auto_enabled", False)
        code_dr, res_dr = self._req("POST", "/api/memory/dream-run", {"manual_force": True})
        self.assertEqual(code_dr, 200)
        self.assertGreaterEqual(res_dr["consolidated_count"], 1)
        self.assertTrue((ws_auto / ".unitable" / "wiki" / "INDEX.md").exists())

        # 2. All-role 5-block profile baseline: Butler & Group Owner opening turn see redlines/dislikes/background
        self._req(
            "PUT",
            "/api/preferences",
            {
                "summary_text": "先确认方案再写代码",
                "profile_sections": {
                    "forbidden_rules": [{"id": "r1", "text": "严禁擅自修改线上端口配置", "locked": True}],
                    "dislikes": ["反感回复里堆砌四字黑话"],
                    "work_habits": ["先确认方案再写代码"],
                    "user_background": {"role_and_domain": "负责多端协同产品设计", "familiar_tech": "Python", "shorthand_notes": ""},
                    "specialty_topics": [{"id": "t1", "title": "前端规范", "content": "少用花哨动画"}],
                },
            },
        )
        cur_prefs = self.db.get_current_preferences()
        b_prompt, _ = build_butler_prompt(
            user_text="帮我规划新任务",
            prefs=cur_prefs,
            connected_softwares=[],
            recent_history=[],
        )
        self.assertIn("严禁擅自修改线上端口配置", b_prompt)
        self.assertIn("反感回复里堆砌四字黑话", b_prompt)
        self.assertIn("负责多端协同产品设计", b_prompt)

        b_org_prompt, _ = build_butler_prompt(
            user_text="整理偏好",
            prefs=cur_prefs,
            connected_softwares=[],
            recent_history=[],
            mode="organize_prefs",
        )
        self.assertIn("严禁擅自修改线上端口配置", b_org_prompt)
        self.assertIn("前端规范", b_org_prompt)

        o_prompt = build_owner_opening_prompt(group=self.db.get_group(auto_grp["id"]), prefs=cur_prefs, connected_softwares=[])
        self.assertIn("严禁擅自修改线上端口配置", o_prompt)
        self.assertIn("反感回复里堆砌四字黑话", o_prompt)

        # 3. Cross-group non-wiki preference scan + AI message `dislike-memory` button API
        chat_only_grp = self.db.create_group({"name": "日常随手聊", "goal": "简短讨论"})
        self.db.add_message(
            {
                "group_id": chat_only_grp["id"],
                "sender_id": "user",
                "sender_name": "我",
                "kind": "chat",
                "text": "以后严禁在说明正文里混写数据库字段名。",
            }
        )
        ai_msg = self.db.add_message(
            {
                "group_id": chat_only_grp["id"],
                "sender_id": "m-ai",
                "sender_name": "产品分析",
                "kind": "chat",
                "text": "这是一段带有浮夸口吻的示例回复。",
            }
        )
        code_dm, res_dm = self._req("POST", f"/api/groups/{chat_only_grp['id']}/messages/{ai_msg['id']}/dislike-memory", {})
        self.assertEqual(code_dm, 200)
        self.assertTrue(res_dm["queued"])

        code_dr2, res_dr2 = self._req("POST", "/api/memory/dream-run", {"manual_force": True})
        self.assertEqual(code_dr2, 200)
        pend_texts = [n["text"] for n in self.db.get_current_preferences()["pending_notes"]]
        self.assertTrue(any("严禁在说明正文里混写数据库字段名" in t for t in pend_texts))
        self.assertTrue(any("避免类似回复做法" in t for t in pend_texts))

        # 4. Explicit one-click `wiki/enable` on a pure discussion group
        code_en, res_en = self._req("POST", f"/api/groups/{chat_only_grp['id']}/wiki/enable", {})
        self.assertEqual(code_en, 200)
        self.assertTrue(res_en["enabled"])
        self.assertTrue(res_en["initialized"])


if __name__ == "__main__":
    unittest.main()
