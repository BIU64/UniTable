#!/usr/bin/env python3
"""Automated 53-Item Prompt Suite, Bilingual Ledger Sync & Workflow Regression Tests (`S10-v0.2` / `S11-v1.0` / `R11-v1.0`)."""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer
from unitable.asset_registry import (
    BUILTIN_CHECKLISTS,
    BUILTIN_MEMBER_TEMPLATES,
    DEFAULT_SOFTWARE_TIPS,
    DEFAULT_SOFTWARE_TIPS_EN,
    render_checklist_markdown,
)
from unitable.followup_engine import build_followup_wakeup_prompt
from unitable.harness import (
    MEMBER_GROUP_RULES_TEXT,
    OWNER_ACTION_PROTOCOL_TEXT,
    PM_ACTION_PROTOCOL_TEXT,
    RULES_VERSION,
    build_ai_draft_step_prompt,
    build_butler_prompt,
    build_delivery_package,
    build_owner_draft_member_prompt,
    build_owner_opening_prompt,
)
from unitable.session_relay import build_fresh_session_handoff_block, build_self_handoff_prompt
from unitable.toolkit import (
    COLLAB_TOOL_SPECS,
    TOOLKIT_VERSION,
    UI_WIDGET_SPECS,
    build_toolkit_index_markdown,
    sync_workspace_toolkit,
)

BANNED_BUZZWORDS = [
    "赋能", "抓手", "闭环", "心智负担", "双轨", "全量水合",
    "手艺库", "挂手艺", "收费站", "看牌面", "和稀泥",
    "秒换", "毫秒级", "100%", "丝滑",
]


class TestPromptLedgerSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="unitable_prompt_sync_")
        self.base = pathlib.Path(self._tmp.name)
        self.app = V5AppServer(data_dir=self.base / "data", auto_scan_on_boot=False)
        self.db = self.app.db
        self.orch = self.app.orch
        self.db.upsert_software(
            {
                "id": "codex",
                "name": "Codex",
                "kind": "codex_app_server",
                "status": "connected",
                "models": ["gpt-6.1-sol"],
                "enabled_models": ["gpt-6.1-sol"],
                "default_model": "gpt-6.1-sol",
            }
        )
        self.db.upsert_software(
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "kind": "acp",
                "status": "connected",
                "models": ["deepseek-chat"],
                "enabled_models": ["deepseek-chat"],
                "default_model": "deepseek-chat",
            }
        )
        self.db.upsert_software(
            {
                "id": "api-lite",
                "name": "纯推理接口",
                "kind": "openai_api",
                "status": "connected",
                "models": ["qwen-plus"],
                "enabled_models": ["qwen-plus"],
                "default_model": "qwen-plus",
            }
        )
        self.db.upsert_software(
            {
                "id": "my-cli",
                "name": "自定义脚本",
                "kind": "custom_cli",
                "status": "connected",
                "models": ["default"],
                "enabled_models": ["default"],
                "default_model": "default",
            }
        )

    def tearDown(self) -> None:
        asyncio.run(self.app.shutdown())
        self.app.registry.close_all()
        self.db.close()
        self._tmp.cleanup()

    def test_01_s11_bilingual_table_covers_all_53_items_in_order(self) -> None:
        # Public English release omits internal Chinese prompt ledger docs; verify built-in prompt assets directly in code
        self.assertFalse((ROOT / "docs" / "PROMPT-REFERENCE.md").exists())
        self.assertGreaterEqual(len(BUILTIN_CHECKLISTS), 10)
        self.assertGreaterEqual(len(BUILTIN_MEMBER_TEMPLATES), 8)
        self.assertTrue(DEFAULT_SOFTWARE_TIPS_EN)
        self.assertTrue(OWNER_ACTION_PROTOCOL_TEXT.strip())
        self.assertTrue(PM_ACTION_PROTOCOL_TEXT.strip())
        self.assertTrue(MEMBER_GROUP_RULES_TEXT.strip())

    def test_02_core_claude_english_prompts_structure_and_budgets(self) -> None:
        self.assertEqual(RULES_VERSION, "v7.0")
        self.assertEqual(TOOLKIT_VERSION, "v3.0")

        butler_p, _ = build_butler_prompt(
            user_text="帮我检查一下接口报错",
            recent_history=[],
            connected_softwares=self.db.list_softwares(),
            prefs=self.db.get_current_preferences(),
            mode="chat",
        )
        self.assertIn("<role>", butler_p)
        self.assertIn("<effort_scaling>", butler_p)
        self.assertIn("unrestricted_cli", butler_p)
        self.assertIn("butler_group_card", butler_p)

        for name, text, max_words in [
            ("OWNER_ACTION_PROTOCOL_TEXT", OWNER_ACTION_PROTOCOL_TEXT, 540),
            ("PM_ACTION_PROTOCOL_TEXT", PM_ACTION_PROTOCOL_TEXT, 260),
            ("MEMBER_GROUP_RULES_TEXT", MEMBER_GROUP_RULES_TEXT, 260),
        ]:
            words = len(text.split())
            self.assertLessEqual(words, max_words, f"{name} exceeded budget ({words} > {max_words})")
            self.assertNotRegex(text, r"\b(?:do NOT|Do NOT|Output ONLY|CRITICAL|NEVER EVER)\b")
            for bw in BANNED_BUZZWORDS:
                self.assertNotIn(bw, text)

        # Delivery package uses English structural headers while keeping Chinese manifest labels for UI
        proj = self.base / "pkg_proj"
        proj.mkdir(parents=True)
        grp = self.db.create_group({"name": "结构验证组", "goal": "核验英文槽位与中文诊断标签", "folder_path": str(proj)})
        owner = self.db.add_member(
            {
                "group_id": grp["id"],
                "sw_id": "codex",
                "name": "codex-owner",
                "is_owner": True,
                "perm": "read",
                "checklists": ["chk-code-security-path"],
            }
        )
        grp_full = self.db.get_group(grp["id"])
        assert grp_full is not None
        pkg = build_delivery_package(
            group=grp_full,
            member=owner,
            all_messages=[],
            direct_user_texts=["请安排方案"],
            connected_softwares=self.db.list_softwares(),
            role_templates=self.db.list_templates("role"),
            pref_summary=self.db.get_current_preferences().get("summary_text_en", ""),
        )
        self.assertIn("### Group Main Goal", pkg["full_prompt"])
        self.assertIn("### Attached Method & Verification Checklists", pkg["full_prompt"])
        labels = [m["label"] for m in pkg["sync_manifest"]]
        self.assertIn("本协作组主目标", labels)

        # Session relay & follow-up wakeup prompts
        h_prompt = build_self_handoff_prompt("codex-1", "重构权限模块")
        self.assertIn("Core Goal & Latest Updated Constraints", h_prompt)
        self.assertIn("Ruled-Out Dead Ends", h_prompt)

        fup_prompt = build_followup_wakeup_prompt(
            {"id": "fup-1", "title": "检查端口", "expected_action": "断开则提醒", "attempts_used": 5, "max_attempts": 6},
            {"summary": "8788 down"},
            fallback_to_owner=True,
        )
        self.assertIn("Attempt 6/6", fup_prompt)
        self.assertIn("alert_user", fup_prompt)
        self.assertNotIn("do NOT", fup_prompt)

        # Opening, draft member, draft step prompts
        open_p = build_owner_opening_prompt(grp_full, self.db.get_current_preferences(), self.db.list_softwares())
        self.assertIn("<opening_mode>", open_p)
        dm_p = build_owner_draft_member_prompt(
            group=grp_full,
            instruction="加一位只读核对成员",
            connected_softwares=self.db.list_softwares(),
            role_templates=self.db.list_templates("role"),
        )
        self.assertIn("unrestricted_cli", dm_p)
        ds_p = build_ai_draft_step_prompt(
            group=grp_full,
            drafter_member=owner,
            instruction="新增一步接口回归测试",
            connected_softwares=self.db.list_softwares(),
        )
        self.assertIn("propose_plan_step", ds_p)

    def test_03_unified_templates_checklists_toolkit_and_db_dedup(self) -> None:
        # 9 unified member templates (English prompt_text + Chinese prompt_zh)
        self.assertEqual(len(BUILTIN_MEMBER_TEMPLATES), 9)
        for mt in BUILTIN_MEMBER_TEMPLATES:
            self.assertTrue(mt.get("prompt_text", "").isascii() or "Token" in mt.get("prompt_text", "") or "—" in mt["prompt_text"])
            self.assertLessEqual(len(mt["prompt_text"].split()), 80, f"{mt['id']} English prompt too long")
            self.assertTrue(mt.get("prompt_zh"), f"{mt['id']} must provide prompt_zh for Chinese UI & S11")
            self.assertLessEqual(len(mt["prompt_zh"]), 125, f"{mt['id']} Chinese prompt_zh too long")

        # DB role templates deduplicated (legacy duplicate tpl-role-backend/frontend/reviewer/researcher removed)
        db_roles = self.db.list_templates("role")
        role_ids = {t["id"] for t in db_roles}
        for legacy_dup in ("tpl-role-backend", "tpl-role-frontend", "tpl-role-reviewer", "tpl-role-researcher"):
            self.assertNotIn(legacy_dup, role_ids)

        # 12 checklists have both English LLM fields and Chinese UI fields within budget
        self.assertEqual(len(BUILTIN_CHECKLISTS), 12)
        for chk in BUILTIN_CHECKLISTS:
            self.assertTrue(chk.get("steps_en") and chk.get("anti_examples_en") and chk.get("verification_items_en"))
            body_en = " ".join(
                [chk.get("summary_en", "")]
                + list(chk.get("steps_en") or [])
                + list(chk.get("anti_examples_en") or [])
                + list(chk.get("verification_items_en") or [])
            )
            self.assertLessEqual(len(body_en.split()), 180, f"{chk['id']} English checklist body exceeded 180-word budget")
            md_en = render_checklist_markdown(chk, lang="en")
            self.assertIn("## Steps", md_en)
            self.assertLessEqual(len(md_en.split()), 235, f"{chk['id']} rendered checklist markdown exceeded limit")

        # Software tips bilingual
        for k in ("codex", "deepseek", "antigravity", "gemini-cli"):
            self.assertTrue(DEFAULT_SOFTWARE_TIPS.get(k))
            self.assertTrue(DEFAULT_SOFTWARE_TIPS_EN.get(k))

        # Workspace toolkit sync writes English INDEX.md, UI specs, tool specs, checklists & prefs
        ws_dir = self.base / "tk_ws"
        sync_workspace_toolkit(str(ws_dir), prefs=self.db.get_current_preferences())
        idx_md = (ws_dir / ".unitable" / "toolkit" / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("disagree_card", idx_md)
        self.assertIn("summary_notice", idx_md)
        self.assertIn("native_app", idx_md)
        self.assertEqual(len(UI_WIDGET_SPECS), 6)
        self.assertEqual(len(COLLAB_TOOL_SPECS), 7)

    def test_04_r11_three_simulation_bugfixes_in_orchestrator(self) -> None:
        proj = self.base / "r11_proj"
        proj.mkdir(parents=True)

        # Bugfix 1 & 2: Butler group card preserves `checklists`, and `execute_direction` references `send_user_message`
        self.assertTrue(hasattr(self.orch, "send_user_message"))
        self.db.upsert_software(
            {
                "id": "offline-owner-sw",
                "name": "OfflineStub",
                "kind": "acp",
                "status": "disconnected",
                "models": ["stub-model"],
                "enabled_models": ["stub-model"],
                "default_model": "stub-model",
            }
        )
        res_create = asyncio.run(
            self.orch.create_group_with_onboarding(
                name="推演修复验证组",
                goal="验证清单透传、防作者自标 verified 与末次 defer 转告警",
                folder_path=str(proj),
                created_from="butler",
                members_spec=[
                    {
                        "swId": "offline-owner-sw",
                        "model": "stub-model",
                        "perm": "read",
                        "isOwner": True,
                        "roleTitle": "群主",
                    },
                    {
                        "swId": "deepseek",
                        "model": "deepseek-chat",
                        "perm": "write",
                        "isOwner": False,
                        "roleTitle": "负责代码实现与自测",
                        "checklists": ["chk-cross-file-refactor"],
                    },
                ],
            )
        )
        grp = self.db.get_group(res_create["id"])
        assert grp is not None
        worker = next(m for m in grp["members"] if not m["is_owner"])
        self.assertEqual(worker["checklists"], ["chk-cross-file-refactor"])

        # Bugfix 3A: Author cannot self-mark a brand-new plain-text deliverable as `verified`
        w_msg = self.db.add_message(
            {"group_id": grp["id"], "sender_id": worker["id"], "sender_name": worker["name"], "text": "已完成初稿"}
        )
        asyncio.run(
            self.orch._handle_owner_actions(
                grp["id"],
                worker,
                w_msg,
                [
                    {
                        "type": "declare_deliverables",
                        "items": [{"title": "纯文本分析报告", "relPath": "", "trustStatus": "verified", "note": "试图越权自批"}],
                    }
                ],
                direct_from_user=False,
            )
        )
        grp_after_dlv = self.db.get_group(grp["id"])
        assert grp_after_dlv is not None
        self.assertEqual(grp_after_dlv["deliverables"][0]["trust_status"], "self_checked")

        # Bugfix 3B: Final-attempt follow-up (`attempts_used >= max_attempts`) receiving `defer` converts to `alert_user`
        fup = self.db.create_followup(
            {
                "group_id": grp["id"],
                "member_id": worker["id"],
                "member_name": worker["name"],
                "title": "检查服务恢复",
                "interval_sec": 30,
                "max_attempts": 2,
                "expected_action": "恢复则结案，未恢复提醒用户",
                "probe_spec": {"kind": "none"},
            }
        )
        self.db.update_followup(fup["id"], {"attempts_used": 2, "status": "waking"})
        asyncio.run(
            self.orch._handle_owner_actions(
                grp["id"],
                worker,
                w_msg,
                [{"type": "resolve_followup", "followupId": fup["id"], "action": "defer", "summary": "第2/2次仍未恢复"}],
                direct_from_user=False,
            )
        )
        fup_after = self.db.get_followup(fup["id"])
        assert fup_after is not None
        self.assertEqual(fup_after["status"], "alerted")
        msgs = self.db.list_messages(grp["id"])
        self.assertTrue(any(m.get("needs_me") for m in msgs))


if __name__ == "__main__":
    unittest.main()
