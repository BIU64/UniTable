#!/usr/bin/env python3
"""Automated regression tests for `D-51` (`S02-v2.3` / `S07-v0.6`):
- Low-saturation brand color vector logo avatars & click-to-settings
- Role-based default nicknames (Group Owner = `群主`, workers conceived by Owner/Butler across all 5 flows)
- Separation of management identity vs concise main duty (eliminating `群主 · 群主` & `负责xxxx` pill clutter)
- Front-placed compact model & untranslated reasoning effort pill (`Carbon`, `Opus 5.5`, `GPT-6.1 Sol · high`, `Neon · xhigh`)
- Avatar corner status dot, write/exec permission micro-icon, `@` case-insensitive mention & rename cascade
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

BRANCH_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(BRANCH_ROOT) not in sys.path:
    sys.path.insert(0, str(BRANCH_ROOT))

from server import V5AppServer
from unitable.db import clean_short_duty, derive_role_nickname, sanitize_member_nickname
from unitable.harness import (
    build_butler_prompt,
    build_owner_draft_member_prompt,
    build_owner_opening_prompt,
)


class TestD51MemberHeaderAndNaming(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="unitable_d51_")
        self.base = pathlib.Path(self._tmp.name)
        self.app = V5AppServer(data_dir=self.base / "data", auto_scan_on_boot=False)
        self.db = self.app.db
        self.orch = self.app.orch
        self.db.upsert_software(
            {
                "id": "antigravity",
                "name": "Antigravity",
                "icon_text": "Ag",
                "kind": "acp",
                "status": "connected",
                "models": ["gemini-4-carbon-medium", "gemini-4-neon", "claude-opus-5-5-medium"],
                "enabled_models": ["gemini-4-carbon-medium", "gemini-4-neon", "claude-opus-5-5-medium"],
                "default_model": "gemini-4-carbon-medium",
            }
        )
        self.db.upsert_software(
            {
                "id": "codex",
                "name": "Codex",
                "icon_text": "Cx",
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
                "name": "DeepSeek Harness",
                "icon_text": "DS",
                "kind": "acp",
                "status": "connected",
                "models": ["deepseek-reasoner", "deepseek-chat"],
                "enabled_models": ["deepseek-reasoner", "deepseek-chat"],
                "default_model": "deepseek-reasoner",
            }
        )

    def tearDown(self) -> None:
        asyncio.run(self.app.shutdown())
        self.app.registry.close_all()
        self.db.close()
        self._tmp.cleanup()

    def test_01_default_role_nicknames_dedup_and_clean_duties(self) -> None:
        self.assertEqual(derive_role_nickname("群主", is_owner=True), "群主")
        self.assertEqual(derive_role_nickname("负责页面结构与交互调整"), "前端交互")
        self.assertEqual(derive_role_nickname("负责代码实现与自测"), "代码实现")
        self.assertEqual(derive_role_nickname("负责UI/UX体验分析"), "UIUX体验分析")
        self.assertEqual(sanitize_member_nickname("首席资深 UI/UX 分析师"), "UIUX分析师")
        self.assertEqual(clean_short_duty("群主", is_owner=True), "统筹规划、分工与验收")
        self.assertEqual(clean_short_duty("负责梳理页面流程与交互体验"), "梳理页面流程与交互体验")

        proj = self.base / "proj_default"
        proj.mkdir(parents=True)
        grp = self.db.create_group({"name": "默认命名组", "goal": "优化页面体验", "folder_path": str(proj)})

        owner = self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "is_owner": True, "model": "gemini-4-carbon-medium"})
        w1 = self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "role_title": "负责页面结构与交互调整", "model": "claude-opus-5-5-medium"})
        w2 = self.db.add_member({"group_id": grp["id"], "sw_id": "codex", "role_title": "负责页面结构与交互调整", "model": "gpt-6.1-sol"})
        w3 = self.db.add_member({"group_id": grp["id"], "sw_id": "deepseek", "role_kind": "pm", "model": "deepseek-reasoner"})

        self.assertEqual(owner["name"], "群主")
        self.assertNotEqual(owner["role_title"], "群主")
        self.assertEqual(w1["name"], "前端交互")
        self.assertEqual(w2["name"], "前端交互-2")
        self.assertEqual(w3["name"], "项目经理")
        for m in (owner, w1, w2, w3):
            self.assertNotRegex(m["name"], r"^(antig|codex|deeps)-\d+$")

    def test_02_all_five_creation_flows_conceive_role_names_and_owner_stays_qunzhu(self) -> None:
        # 1) Butler recommended lineup normalization
        sws = self.db.list_softwares()
        normed = self.orch._normalize_recommended_members(
            [
                {"swId": "antigravity", "model": "gemini-4-carbon-medium", "isOwner": True, "roleTitle": "群主"},
                {"swId": "antigravity", "model": "claude-opus-5-5-medium", "isOwner": False, "roleTitle": "负责UIUX体验分析"},
                {"swId": "codex", "model": "gpt-6.1-sol", "effort": "high", "isOwner": False, "name": "前端开发", "roleTitle": "编写组件与样式"},
            ],
            sws,
        )
        self.assertEqual(normed[0]["name"], "群主")
        self.assertNotEqual(normed[0]["roleTitle"], "群主")
        self.assertEqual(normed[1]["name"], "UIUX体验分析")
        self.assertEqual(normed[2]["name"], "前端开发")

        # 2) Direct group onboarding -> Owner conceives newName + concise duty -> confirm applies rename & plan owner sync
        proj = self.base / "proj_onboard"
        proj.mkdir(parents=True)

        async def _fake_llm_call(**kwargs):
            return {
                "text": (
                    "大家好，我已结合目标梳理好分工与角色名：\n"
                    "```unitable-action\n"
                    '{"type":"opening_card","plan":['
                    '{"title":"分析页面交互体验","ownerName":"UIUX分析","criteria":"输出问题清单与优化方案"},'
                    '{"title":"落地前端样式改造","ownerName":"前端开发","criteria":"node --check 通过"}'
                    '],"memberPrompts":['
                    '{"memberName":"群主","newName":"群主","roleTitle":"统筹交互评审与方案验收","rolePrompt":"统筹分工并核对验收标准"},'
                    '{"memberName":"协作员","newName":"UIUX分析","roleTitle":"排查界面流程与体验短板","rolePrompt":"只读分析交互流程"},'
                    '{"memberName":"协作员-2","newName":"前端开发","roleTitle":"编写前端交互代码与样式","rolePrompt":"落地前端改造并自测"}'
                    "]}\n"
                    "```"
                ),
                "thought": "按目标给两位成员分配 UIUX分析 和 前端开发。",
                "exec_meta": {"active": False, "elapsed_secs": 3.2},
            }

        self.orch._execute_member_llm_call = _fake_llm_call  # type: ignore[method-assign]

        async def _run_flows():
            grp = await self.orch.create_group_with_onboarding(
                name="消息头升级组",
                goal="优化群聊成员展示与交互",
                folder_path=str(proj),
                dispatch_mode="manual",
                members_spec=[
                    {"swId": "antigravity", "model": "gemini-4-carbon-medium", "isOwner": True, "perm": "read"},
                    {"swId": "antigravity", "model": "claude-opus-5-5-medium", "isOwner": False, "perm": "read"},
                    {"swId": "codex", "model": "gpt-6.1-sol", "effort": "high", "isOwner": False, "perm": "write"},
                ],
            )
            # Wait for background onboarding task to finish writing opening_card
            for _ in range(40):
                await asyncio.sleep(0.05)
                msgs = self.db.list_messages(grp["id"])
                oc_msg = next((m for m in msgs if (m.get("card") or {}).get("card_kind") == "opening_card"), None)
                if oc_msg:
                    break
            assert oc_msg is not None
            oc = oc_msg["card"]
            row_names = [r["name"] for r in oc["members"]]
            self.assertEqual(row_names, ["群主", "UIUX分析", "前端开发"])
            self.assertEqual(oc["members"][0]["role_title"], "统筹交互评审与方案验收")
            self.assertEqual(oc["plan"][0]["owner"], "UIUX分析")
            self.assertEqual(oc_msg["exec_meta"].get("model_effort"), "medium")

            # Confirm opening card -> DB members & plan & intro message reflect new names
            await self.orch.apply_opening_confirmation(
                grp["id"],
                oc_msg["id"],
                {"goal": oc["goal"], "plan": oc["plan"], "members": oc["members"]},
            )
            g_after = self.db.get_group(grp["id"])
            assert g_after is not None
            self.assertEqual([m["name"] for m in g_after["members"]], ["群主", "UIUX分析", "前端开发"])
            self.assertEqual(g_after["plan"][0]["owner"], "UIUX分析")

            # 3) Owner propose_add_member -> confirm_propose_member_card
            owner_m = next(m for m in g_after["members"] if m["is_owner"])
            p_msg = self.db.add_message(
                {"group_id": grp["id"], "sender_id": owner_m["id"], "sender_name": owner_m["name"], "text": "建议补充测试成员"}
            )
            await self.orch._handle_owner_actions(
                grp["id"],
                owner_m,
                p_msg,
                [
                    {
                        "type": "propose_add_member",
                        "memberName": "测试验证",
                        "swId": "deepseek",
                        "model": "deepseek-reasoner",
                        "effort": "high",
                        "perm": "exec",
                        "roleTitle": "编写自动化回归测试",
                        "rolePrompt": "补齐全量回归单测",
                        "reason": "需要独立自动化验收",
                    }
                ],
                direct_from_user=True,
            )
            p_updated = self.db.get_message(p_msg["id"])
            assert p_updated is not None and p_updated.get("card")
            self.assertEqual(p_updated["card"]["member_name"], "测试验证")
            c_res = await self.orch.confirm_propose_member_card(grp["id"], p_msg["id"], {"action": "confirm"})
            self.assertTrue(c_res["ok"])
            self.assertEqual(c_res["member"]["name"], "测试验证")

            # 4) create_temp_member -> role nickname + is_temp
            await self.orch._handle_owner_actions(
                grp["id"],
                owner_m,
                p_msg,
                [
                    {
                        "type": "create_temp_member",
                        "memberName": "文案核查",
                        "swId": "deepseek",
                        "roleTitle": "只读核查平实中文表述",
                        "rolePrompt": "逐条核查文案是否含黑话",
                    }
                ],
                direct_from_user=True,
            )
            g_tmp = self.db.get_group(grp["id"])
            assert g_tmp is not None
            temp_m = next((m for m in g_tmp["members"] if m["name"] == "文案核查"), None)
            self.assertIsNotNone(temp_m)
            assert temp_m is not None
            self.assertTrue(temp_m["is_temp"])
            self.assertEqual(temp_m["perm"], "read")

            # 5) ai_draft_member fallback (when owner runner fails/omits block) still returns clean role name
            draft_res = await self.orch.ai_draft_member(grp["id"], "帮我加一个专门做产品方案分析的成员")
            self.assertTrue(draft_res["ok"])
            self.assertEqual(draft_res["draft"]["name"], "产品分析")
            self.assertTrue(draft_res["draft"]["role_title"])

            # 6) Case-insensitive @mention + rename cascade to plan, messages & followups
            resolved = self.orch.resolve_user_message_targets(g_tmp, "@uiux分析 请看下这条消息")
            self.assertEqual([t["name"] for t in resolved["targets"]], ["UIUX分析"])

            ui_m = next(m for m in g_tmp["members"] if m["name"] == "UIUX分析")
            hist_m = self.db.add_message(
                {"group_id": grp["id"], "sender_id": ui_m["id"], "sender_name": ui_m["name"], "text": "旧消息"}
            )
            fup = self.db.create_followup(
                {
                    "group_id": grp["id"],
                    "member_id": ui_m["id"],
                    "member_name": ui_m["name"],
                    "title": "检查体验修改",
                    "interval_sec": 60,
                    "max_attempts": 2,
                    "expected_action": "核对",
                }
            )
            self.db.update_member(ui_m["id"], {"name": "交互设计师"})
            g_ren = self.db.get_group(grp["id"])
            assert g_ren is not None
            self.assertEqual(g_ren["plan"][0]["owner"], "交互设计师")
            self.assertEqual(self.db.get_message(hist_m["id"])["sender_name"], "交互设计师")  # type: ignore[index]
            self.assertEqual(self.db.get_followup(fup["id"])["member_name"], "交互设计师")  # type: ignore[index]

        asyncio.run(_run_flows())

    def test_03_prompts_explicitly_require_owner_role_naming(self) -> None:
        proj = self.base / "proj_prompt"
        proj.mkdir(parents=True)
        grp = self.db.create_group({"name": "提示词检查组", "goal": "验证群主命名要求", "folder_path": str(proj)})
        self.db.add_member({"group_id": grp["id"], "sw_id": "antigravity", "is_owner": True, "model": "gemini-4-carbon-medium"})
        grp_full = self.db.get_group(grp["id"])
        assert grp_full is not None

        b_p, _ = build_butler_prompt(
            user_text="帮我组一个产品分析+前端开发小组",
            recent_history=[],
            connected_softwares=self.db.list_softwares(),
            prefs=self.db.get_current_preferences(),
            mode="chat",
        )
        self.assertIn('"name":"群主"', b_p)
        self.assertIn("UIUX分析", b_p)

        o_p = build_owner_opening_prompt(grp_full, self.db.get_current_preferences(), self.db.list_softwares())
        self.assertIn('"newName"', o_p)
        self.assertIn("UIUX分析", o_p)

        d_p = build_owner_draft_member_prompt(
            group=grp_full,
            instruction="加一个 UIUX 分析成员",
            connected_softwares=self.db.list_softwares(),
            role_templates=self.db.list_templates("role"),
        )
        self.assertIn('"memberName"', d_p)
        self.assertIn("UIUX分析", d_p)

    def test_04_frontend_brand_logo_compact_model_duty_and_css_runtime(self) -> None:
        web_dir = BRANCH_ROOT / "web"
        app_js = (web_dir / "app.js").read_text(encoding="utf-8")
        styles_css = (web_dir / "styles.css").read_text(encoding="utf-8")
        index_html = (web_dir / "index.html").read_text(encoding="utf-8")

        self.assertIn('id="inp-addm-name"', index_html)
        for cls in (
            ".brand-tone-antigravity",
            ".brand-tone-codex",
            ".brand-tone-deepseek",
            ".brand-tone-claude",
            ".brand-tone-gemini",
            ".brand-tone-workbuddy",
            ".brand-tone-doubao",
            ".avatar-status-dot.is-running",
            ".model-short-pill",
            ".perm-micro-ico.is-write",
            ".perm-micro-ico.is-exec",
            ".agent-name-btn",
            ".head-filter-only-btn",
        ):
            self.assertIn(cls, styles_css, f"Missing expected CSS rule {cls}")

        # Execute the real frontend helper functions inside Node with a tiny DOM stub
        node_code = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.argv[1], "utf8");
const sandbox = {
  window: {
    addEventListener: () => {},
    matchMedia: () => ({ matches: false }),
  },
  document: {
    addEventListener: () => {},
    querySelector: () => null,
    querySelectorAll: () => [],
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  navigator: {},
  console,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  Date,
  Math,
  JSON,
  Set,
  Map,
  RegExp,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Promise,
  Error,
  encodeURIComponent,
  decodeURIComponent,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(code, sandbox);
const H = sandbox.window.UniTableHost;
if (!H) throw new Error("UniTableHost not exported");

const swCodex = {
  id: "codex",
  name: "Codex",
  model_specs: [{ id: "gpt-6.1-sol", label: "gpt-6.1-sol", efforts: [{id:"low"},{id:"medium"},{id:"high"},{id:"xhigh"}], default_effort: "low", variant_map: {} }],
};
const swAgy = {
  id: "antigravity",
  name: "Antigravity",
  model_specs: [
    { id: "gemini-4-carbon-medium", label: "gemini-4-carbon-medium", efforts: [], default_effort: "medium", variant_map: {} },
    { id: "claude-opus-5-5-medium", label: "claude-opus-5-5-medium", efforts: [], default_effort: "medium", variant_map: {} },
    { id: "gemini-4-neon", label: "gemini-4-neon", efforts: [{id:"low"},{id:"medium"},{id:"high"},{id:"xhigh"}], default_effort: "medium", variant_map: {} },
  ],
};
const swDs = {
  id: "deepseek",
  name: "DeepSeek Harness",
  model_specs: [
    { id: "deepseek-reasoner", label: "deepseek-reasoner", efforts: [{id:"off"},{id:"low"},{id:"high"},{id:"max"}], default_effort: "high", variant_map: {} },
    { id: "deepseek-chat", label: "deepseek-chat", efforts: [], default_effort: "", variant_map: {} },
  ],
};

const out = {
  brands: {
    agy: H.resolveBrandKey("antigravity"),
    codex: H.resolveBrandKey("codex"),
    deepseek: H.resolveBrandKey("deepseek"),
    claude: H.resolveBrandKey("claude-code"),
    gemini: H.resolveBrandKey("gemini-cli"),
    doubao: H.resolveBrandKey("doubao-work"),
    workbuddy: H.resolveBrandKey("workbuddy"),
    openrouterClaude: H.resolveBrandKey("openrouter", null, "anthropic/claude-sonnet-4"),
    butler: H.resolveBrandKey("butler"),
  },
  models: {
    carbon: H.formatCompactModelAndEffort("gemini-4-carbon-medium", "medium", swAgy).label,
    opus: H.formatCompactModelAndEffort("claude-opus-5-5-medium", "medium", swAgy).label,
    neonXhigh: H.formatCompactModelAndEffort("gemini-4-neon", "xhigh", swAgy).label,
    gptHigh: H.formatCompactModelAndEffort("gpt-6.1-sol", "high", swCodex).label,
    dsMax: H.formatCompactModelAndEffort("deepseek-reasoner", "max", swDs).label,
    dsChat: H.formatCompactModelAndEffort("deepseek-chat", "", swDs).label,
  },
  duties: {
    ownerLegacy: H.formatDisplayDuty("群主", { is_owner: true, role_prompt: "" }),
    workerPrefix: H.formatDisplayDuty("负责梳理页面流程与交互体验", { is_owner: false }),
    pmLegacy: H.formatDisplayDuty("项目经理", { is_owner: false, role_kind: "pm" }),
  },
  avatars: {
    activeBusy: H.renderBrandAvatarHtml({ swId: "antigravity", swObj: swAgy, model: "gemini-4-carbon-medium", memberObj: { state: "running", action_text: "思考中" }, clickable: true }),
    activeIdle: H.renderBrandAvatarHtml({ swId: "codex", swObj: swCodex, model: "gpt-6.1-sol", memberObj: { state: "idle" }, clickable: true }),
  },
  perms: {
    read: H.renderPermMicroIconHtml("read"),
    write: H.renderPermMicroIconHtml("write"),
    exec: H.renderPermMicroIconHtml("exec"),
  },
};
console.log(JSON.stringify(out));
"""
        proc = subprocess.run(
            ["node", "-e", node_code, str(web_dir / "app.js")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res["brands"]["agy"], "antigravity")
        self.assertEqual(res["brands"]["codex"], "codex")
        self.assertEqual(res["brands"]["deepseek"], "deepseek")
        self.assertEqual(res["brands"]["claude"], "claude")
        self.assertEqual(res["brands"]["gemini"], "gemini")
        self.assertEqual(res["brands"]["doubao"], "doubao")
        self.assertEqual(res["brands"]["workbuddy"], "workbuddy")
        self.assertEqual(res["brands"]["openrouterClaude"], "claude")
        self.assertEqual(res["brands"]["butler"], "butler")

        # Model short labels + UNTRANSLATED English effort for multi-tier models
        self.assertEqual(res["models"]["carbon"], "Carbon")
        self.assertEqual(res["models"]["opus"], "Opus 5.5")
        self.assertEqual(res["models"]["neonXhigh"], "Neon · xhigh")
        self.assertEqual(res["models"]["gptHigh"], "GPT-6.1 Sol · high")
        self.assertEqual(res["models"]["dsMax"], "DeepSeek R1 · max")
        self.assertEqual(res["models"]["dsChat"], "DS Chat")

        # Duty normalization eliminates `群主 · 群主` and redundant leading `负责`
        self.assertEqual(res["duties"]["ownerLegacy"], "统筹规划、分工与验收")
        self.assertEqual(res["duties"]["workerPrefix"], "梳理页面流程与交互体验")
        self.assertEqual(res["duties"]["pmLegacy"], "跟进步骤进度与交付验收")

        # Avatars: button clickable, SVG brand logo, status dot ONLY when non-idle
        self.assertIn("<button", res["avatars"]["activeBusy"])
        self.assertIn("brand-tone-antigravity", res["avatars"]["activeBusy"])
        self.assertIn("<svg", res["avatars"]["activeBusy"])
        self.assertIn("avatar-status-dot is-running", res["avatars"]["activeBusy"])
        self.assertIn("brand-tone-codex", res["avatars"]["activeIdle"])
        self.assertNotIn("avatar-status-dot", res["avatars"]["activeIdle"])

        # Permission micro-icons: read -> empty, write -> is-write, exec -> is-exec
        self.assertEqual(res["perms"]["read"], "")
        self.assertIn("perm-micro-ico is-write", res["perms"]["write"])
        self.assertIn("perm-micro-ico is-exec", res["perms"]["exec"])


if __name__ == "__main__":
    unittest.main()
