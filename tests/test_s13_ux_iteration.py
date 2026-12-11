import asyncio
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BRANCH_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BRANCH_ROOT.parent
sys.path.insert(0, str(BRANCH_ROOT))

from unitable.connectors import SoftwareRegistry
from unitable.db import UniTableDB
from unitable.orchestrator import V5Orchestrator
from unitable.workspace import WorkspaceManager


class TestS13UxIteration(unittest.TestCase):
    def test_01_docs_physical_isolation_and_plain_chinese_rules(self):
        docs_dir = BRANCH_ROOT / "docs"
        # Public release docs exist and internal working drafts (`docs/v5.0/`) are archived out of the public repo
        public_docs = (
            docs_dir / "QUICKSTART.md",
            docs_dir / "ARCHITECTURE.md",
            docs_dir / "TROUBLESHOOTING.md",
        )
        for p in public_docs:
            self.assertTrue(p.exists(), f"Missing public doc: {p}")
        for excluded in (docs_dir / "v5.0", docs_dir / "QUICKSTART_zh.md", docs_dir / "PROMPT-REFERENCE.md", BRANCH_ROOT / "README_zh.md"):
            self.assertFalse(excluded.exists(), f"Excluded internal/Chinese doc must not remain: {excluded}")

        banned = [
            "连接契约", "双轨", "双档", "专家四态", "全量水合", "状态水合",
            "净水融入", "知识沉淀", "赋能", "抓手", "闭环", "心智负担",
            "秒换", "毫秒级", "100%", "绝不", "完美", "丝滑",
        ]
        for p in (
            BRANCH_ROOT / "README.md",
            docs_dir / "QUICKSTART.md",
            docs_dir / "ARCHITECTURE.md",
            docs_dir / "TROUBLESHOOTING.md",
        ):
            txt = p.read_text(encoding="utf-8")
            for w in banned:
                self.assertNotIn(w, txt, f"Banned buzzword/hype '{w}' found in {p.name}")

    def test_02_js_syntax_and_pending_card_classification_in_node(self):
        web_dir = BRANCH_ROOT / "web"
        for js_name in ("app.js", "v4_workbench.js", "i18n.js"):
            proc = subprocess.run(["node", "--check", str(web_dir / js_name)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"Syntax error in {js_name}: {proc.stderr}")

        # Verify runtime classifyPendingCard & i18n translation in Node
        node_script = f"""
const fs = require("fs");
global.window = {{ addEventListener: () => {{}}, matchMedia: () => ({{ matches: false }}) }};
global.document = {{
  documentElement: {{ lang: "zh-CN" }},
  body: {{ nodeType: 1, hasAttribute: () => false, firstChild: null }},
  addEventListener: () => {{}},
  getElementById: () => null,
}};
global.localStorage = {{ getItem: () => "en", setItem: () => {{}} }};
global.MutationObserver = class {{ observe() {{}} }};
global.requestAnimationFrame = (cb) => cb();

eval(fs.readFileSync({str(web_dir / "v4_workbench.js")!r}, "utf8"));
eval(fs.readFileSync({str(web_dir / "i18n.js")!r}, "utf8"));

const cls = window.UniTableWorkbench.classifyPendingCard;
const assert = (cond, msg) => {{ if (!cond) {{ console.error("ASSERT_FAIL:", msg); process.exit(1); }} }};

// Multi-option cards -> "choice" (待选择)
assert(cls({{ status: "pending", card_kind: "choice_card", options: [{{id:"1"}}, {{id:"2"}}] }}) === "choice", "2-option choice_card -> choice");
assert(cls({{ status: "pending", card_kind: "disagree_card", options: [{{id:"A"}}, {{id:"B"}}] }}) === "choice", "2-option disagree_card -> choice");
assert(cls({{ status: "pending", card_kind: "matrix_card", columns: [{{id:"c1"}}, {{id:"c2"}}] }}) === "choice", "2-col matrix_card -> choice");

// Single-option choice card -> "confirm" (待确认: single option jumps to original card!)
assert(cls({{ status: "pending", card_kind: "choice_card", options: [{{id:"only"}}] }}) === "confirm", "1-option choice_card -> confirm");

// Detail-inspection cards -> "confirm" (待确认)
for (const ck of ["opening_card", "form_card", "checklist_card", "rating_card", "add_member_card", "propose_member_card", "propose_step_card", "butler_group_card", "pref_confirm_card"]) {{
  assert(cls({{ status: "pending", card_kind: ck }}) === "confirm", ck + " -> confirm");
}}

// Non-pending or preview -> null
assert(cls({{ status: "confirmed", card_kind: "choice_card", options: [{{id:"1"}}, {{id:"2"}}] }}) === null, "confirmed -> null");
assert(cls({{ status: "pending", card_kind: "sandbox_preview" }}) === null, "sandbox_preview -> null");

// i18n check
const textNode = {{ nodeType: 3, nodeValue: "待确认", __origZh: null }};
const el = {{ nodeType: 1, tagName: "SPAN", hasAttribute: () => false, firstChild: textNode, closest: () => null }};
textNode.nextSibling = null;
global.document.body = el;
window.UniTableI18n.applyDom();
assert(textNode.nodeValue === "Needs Review", "i18n translates 待确认 -> Needs Review, got " + textNode.nodeValue);
console.log("NODE_VERIFY_OK");
"""
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"Node runtime check failed: {proc.stderr}\n{proc.stdout}")
        self.assertIn("NODE_VERIFY_OK", proc.stdout)

    def test_03_html_css_folder_tree_and_pending_bars_invariants(self):
        html = (BRANCH_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        css = (BRANCH_ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        app_js = (BRANCH_ROOT / "web" / "app.js").read_text(encoding="utf-8")
        wb_js = (BRANCH_ROOT / "web" / "v4_workbench.js").read_text(encoding="utf-8")

        # HTML docks & path bar controls
        for req_id in (
            'id="pinned-needs-me-bar"',
            'id="butler-needs-me-bar"',
            'id="composer-choice-dock"',
            'id="butler-choice-dock"',
            'id="lbl-folder-name"',
            'id="btn-copy-folder-path"',
            'id="btn-collapse-all-dirs"',
            'id="right-resizer-handle"',
            'id="resizer-live"',
        ):
            self.assertIn(req_id, html)
        self.assertNotIn('title="左右拖动调整右侧栏宽度', html)

        # Top 待确认 bar must NOT have jarring --warn-bg yellow band; must have red icon
        pinned_idx = css.index(".pinned-needs-me-bar {")
        pinned_block = css[pinned_idx : css.index("}", pinned_idx) + 1]
        self.assertNotIn("var(--warn-bg)", pinned_block)
        self.assertIn("var(--bg-surface)", pinned_block)
        self.assertIn(".pinned-red-icon", css)
        self.assertIn(".composer-choice-dock", css)

        # Folder tree dynamic states & modern web motion rules
        self.assertNotIn("det.open = true;\n              det.innerHTML = `<summary class=\"icon-start ico-folder-row\">", app_js)
        for token in (
            "expandedDirsByGroup",
            "revealFileInTree",
            "sortTreeNodesForDisplay",
            "tree-dir-empty",
            "guardUnsavedFormBeforeLeave",
            "flashInlineButtonSuccess",
            "cardSubfoldOpenMap",
            "pendingCardDrafts",
            "oc-members-fold",
            "pSum.replaceWith(inlineTa)",
            "lostpointercapture",
            "applySafeRightWidth(startWidth - dx)",
            "canScrollVertically",
        ):
            self.assertIn(token, app_js)
        self.assertNotIn('<details ${c.created_from === "butler" ? "" : "open"}>', app_js)

        for css_token in (
            "--icon-folder-open",
            "--icon-chevron-right",
            "interpolate-size: allow-keywords",
            "::details-content",
            "transition-behavior: allow-discrete",
            "@starting-style",
            "@media (prefers-reduced-motion: reduce)",
            ".pinned-confirm-dropdown",
            ".pinned-nm-stepper",
            ".cdock-title-jump",
            "touch-action: pan-y",
            "inset-inline-start: 0",
            "inset-inline-end: -9px",
            "margin-inline-end: 6px",
            ".right-resizer-handle",
        ):
            self.assertIn(css_token, css)

        # Redundant instructional text must NEVER appear in the UI buttons
        for redundant_phrase in ("查看原卡并确认", "点选或按数字键选择", "· 点击展开"):
            self.assertNotIn(redundant_phrase, wb_js)

        self.assertIn("CONFIRM_BAR_STATE", wb_js)
        self.assertIn("pinned-confirm-dropdown", wb_js)
        self.assertIn("确认选择", wb_js)

    def test_04_backend_choice_and_disagree_card_submission_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db = UniTableDB(tmp_path / "data")
            ws = WorkspaceManager(db)
            reg = SoftwareRegistry(db)
            orch = V5Orchestrator(db, reg, ws)

            async def run_flow():
                try:
                    grp = db.create_group(
                        {
                            "name": "UX测试组",
                            "goal": "验证待选择面板提交回传",
                            "folder_path": str(tmp_path / "proj"),
                            "dispatch_mode": "manual",
                        }
                    )
                    gid = grp["id"]
                    db.add_member({"group_id": gid, "name": "antig-1", "sw_id": "antigravity", "model": "gemini-2.5-pro", "is_owner": True, "perm": "read"})
                    worker = db.add_member({"group_id": gid, "name": "codex-1", "sw_id": "codex", "model": "gpt-5", "is_owner": False, "perm": "write"})

                    # 1. Multi-option choice_card submitted from composer choice dock
                    c_msg = db.add_message(
                        {
                            "group_id": gid,
                            "sender_id": worker["id"],
                            "sender_name": worker["name"],
                            "kind": "chat",
                            "text": "请选择推进节奏：",
                            "needs_me": True,
                            "card": {
                                "card_kind": "choice_card",
                                "status": "pending",
                                "title": "接下来按哪种节奏推进？",
                                "options": [
                                    {"id": "opt1", "label": "直接全量落地并跑通自测", "recommended": True},
                                    {"id": "opt2", "label": "先看文档再改代码"},
                                ],
                            },
                        }
                    )
                    sub = await orch.submit_widget_card(
                        gid,
                        c_msg["id"],
                        {
                            "card_kind": "choice_card",
                            "action": "confirm",
                            "selected_id": "opt1",
                            "selected_ids": ["opt1"],
                            "note": "顺便补齐双语词表",
                        },
                    )
                    self.assertTrue(sub.get("ok"))
                    updated_msg = db.get_message(c_msg["id"])
                    self.assertEqual(updated_msg["card"]["status"], "confirmed")

                    # 2. Disagreement card submitted from composer choice dock
                    d_msg = db.add_message(
                        {
                            "group_id": gid,
                            "sender_id": worker["id"],
                            "sender_name": worker["name"],
                            "kind": "chat",
                            "text": "存在两种摆放方案：",
                            "needs_me": True,
                            "card": {
                                "card_kind": "disagree_card",
                                "status": "pending",
                                "title": "待选择面板放哪里？",
                                "recommended_id": "B",
                                "options": [
                                    {"id": "A", "label": "放顶栏下方"},
                                    {"id": "B", "label": "停靠在输入框上方"},
                                ],
                            },
                        }
                    )
                    d_sub = await orch.resolve_disagree_card(gid, d_msg["id"], "B", "收起时回落顶栏胶囊")
                    self.assertTrue(d_sub.get("ok"))
                    updated_d = db.get_message(d_msg["id"])
                    self.assertEqual(updated_d["card"]["status"], "confirmed")
                    self.assertEqual(updated_d["card"]["selected_id"], "B")
                finally:
                    reg.close_all()
                    db.close()

            asyncio.run(run_flow())

    def test_05_full_site_display_and_layout_walkthrough_guards(self):
        import re

        css = (BRANCH_ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        app_js = (BRANCH_ROOT / "web" / "app.js").read_text(encoding="utf-8")
        wb_js = (BRANCH_ROOT / "web" / "v4_workbench.js").read_text(encoding="utf-8")

        # Y-01: Settings software manager split must not inherit modal 64vh cap or inline 210px model clip
        sw_idx = css.index(".settings-swmgr-split {")
        sw_block = css[sw_idx : css.index("}", sw_idx) + 1]
        self.assertIn("max-block-size: none", sw_block)
        self.assertNotIn("max-height:210px", app_js)
        self.assertIn("sw-members-more-fold", app_js)

        # Y-02: Zero undefined CSS custom properties without fallback; danger solid buttons use adaptive contrast token
        defined = set(re.findall(r"(--[a-zA-Z0-9_-]+)\s*:", css))
        missing = [
            m.group(1)
            for m in re.finditer(r"var\(\s*(--[a-zA-Z0-9_-]+)(?:\s*,([^)]*))?\)", css)
            if m.group(1) not in defined and m.group(2) is None
        ]
        self.assertEqual(missing, [], f"Undefined CSS variables without fallback: {missing}")
        self.assertIn("--brand-soft:", css)
        self.assertIn("--brand-fg:", css)
        self.assertIn("--danger-on-solid:", css)

        # Y-03, Y-04, Y-05: Wrapped disclosure alignment, anti-wrap pills/buttons, right width spec cap & container queries
        self.assertIn("align-items: flex-start", css[css.index(".uninstalled-sw-fold > summary {") :])
        self.assertIn("container: center-stage / inline-size", css)
        self.assertIn("container: member-row / inline-size", css)
        self.assertIn("Math.min(960, window.innerWidth - 256 - 420)", app_js)

        # Y-06 & Y-07: Formatted model display labels and privacy access_kind mapping
        self.assertIn("formatModelShortLabel(md)", app_js)
        self.assertIn("formatModelShortLabel(am.model)", app_js)
        self.assertIn("formatModelShortLabel(d.model_used || d.model", app_js)
        self.assertIn("h.formatModelShortLabel", wb_js)
        self.assertIn("r.access_kind || r.access_level", app_js)

        # Y-10: Site-wide container overflow clipping, modal scrolling, subpanel gap, and flex-column scroll child shrink guards
        base_sw_idx = css.index(".swmgr-split {")
        base_sw_block = css[base_sw_idx : css.index("}", base_sw_idx) + 1]
        self.assertIn("grid-template-rows: minmax(0, 1fr)", base_sw_block)
        self.assertIn("overflow: clip", base_sw_block)
        self.assertIn("grid-template-rows: auto", sw_block)
        self.assertIn("#models-subpanel-sw {", css)
        self.assertIn(".modal-inner > .form-stack {", css)
        self.assertIn(".modal-inner > .form-stack > * {", css)
        self.assertIn("overflow: clip", css[css.index(".modal-dialog {") : css.index("}", css.index(".modal-dialog {")) + 1])
        self.assertIn("overflow: clip", css[css.index(".files-top-pane {") : css.index("}", css.index(".files-top-pane {")) + 1])
        self.assertIn("grid-template-rows: minmax(0, 1fr)", css[css.index(".wide-reader-grid {") : css.index("}", css.index(".wide-reader-grid {")) + 1])
        self.assertIn(".mp-left-list > *", css)
        self.assertIn(".rpc-list-box > *", css)
        self.assertIn("flex-shrink: 0;", css[css.index(".mp-left-list > *") :])

        # Y-11: Software lists sort connected items on top and group unconnected items below
        self.assertIn("function softwareStatusRank(", app_js)
        self.assertIn("function sortSoftwaresByConnection(", app_js)
        self.assertIn("已接入（${connectedList.length}）", app_js)
        self.assertIn("尚未接入（${pendingList.length}）", app_js)
        self.assertIn(".swmgr-group-label", css)

        # Y-14 & Y-15: Hover tooltips use hover-intent delay, Antigravity-style group hovercard (name + folder + Agents + updated time) & right-aligned relative time on sidebar rows
        self.assertIn("const DEFAULT_DELAY_MS = 450", app_js)
        self.assertIn('btn.setAttribute("data-tip-delay", "550")', app_js)
        self.assertIn('btn.setAttribute("data-tip-side", "right")', app_js)
        self.assertIn('btn.setAttribute("data-tip-group-id", g.id)', app_js)
        self.assertIn('t.matches(":focus-visible")', app_js)
        self.assertIn("function formatGroupRelTime(", app_js)
        self.assertNotIn("return isEn ? `${d}d` : `${d}天`", app_js)
        self.assertIn('if (diffSec < 60) return "now";', app_js)
        self.assertIn("function formatGroupUpdatedLabel(", app_js)
        self.assertIn("function buildGroupHovercardHtml(", app_js)
        self.assertIn("function refreshSidebarGroupTimes(", app_js)
        self.assertIn("group-nav-trailing", app_js)
        self.assertIn("group-nav-time", app_js)
        self.assertIn(".unitable-hover-tooltip.is-group-card", css)
        self.assertIn(".ghcard-meta-row", css)
        self.assertIn(".group-nav-time", css)
        self.assertIn("font-variant-numeric: tabular-nums", css)

        # Y-16: Chat area vertical scrollbar hides when pointer leaves left conversation/input region or while dragging divider
        self.assertIn("@media (hover: hover)", css)
        self.assertIn("scrollbar-color: transparent transparent", css)
        self.assertIn(".center-stage:hover .chat-scroll", css)
        self.assertIn(".chat-scroll:is(:hover, :active, .is-scrollbar-dragging)", css)
        self.assertIn("#app-shell:has(#right-resizer.is-dragging) .chat-scroll", css)
        self.assertIn(".chat-scroll::-webkit-scrollbar-thumb", css)
        self.assertIn("is-scrollbar-dragging", app_js)
        self.assertNotRegex(css, r"transition(?:-property)?\s*:[^;]*scrollbar-color")
        contrast_idx = css.index("@media (prefers-contrast: more)")
        self.assertIn("--scrollbar-thumb:", css[contrast_idx : contrast_idx + 300])

    def test_06_hermes_acp_model_filtering_and_current_default(self):
        from unitable.integrations.core_runners import _extract_acp_current_model
        from unitable.integrations.registry import filter_hermes_acp_models

        self.assertEqual(
            _extract_acp_current_model(
                {"configOptions": [{"id": "model", "currentValue": "deepseek:deepseek-v4-flash", "options": []}]}
            ),
            "deepseek:deepseek-v4-flash",
        )
        self.assertEqual(
            _extract_acp_current_model({"models": {"currentModelId": "xiaomi:mimo-v2.5-pro"}}),
            "xiaomi:mimo-v2.5-pro",
        )

        with tempfile.TemporaryDirectory() as tmp:
            h_home = Path(tmp)
            (h_home / ".env").write_text(
                "OPENAI_API_BASE=https://api.siliconflow.cn/v1\n"
                "OPENAI_MODEL=deepseek-ai/DeepSeek-V3\n"
                "GLM_BASE_URL=https://open.bigmodel.cn/api/coding/paas/v4\n",
                encoding="utf-8",
            )
            (h_home / "config.yaml").write_text(
                "model:\n"
                "  default: deepseek-v4-flash\n"
                "  provider: deepseek\n"
                "providers:\n"
                "  deepseek:\n"
                "    base_url: https://api.deepseek.com/v1\n"
                "    models:\n"
                "      default: deepseek-v4-flash\n"
                "      supported:\n"
                "        - deepseek-v4-flash\n"
                "        - deepseek-v4-pro\n"
                "  glm-official:\n"
                "    base_url: https://open.bigmodel.cn/api/coding/paas/v4\n"
                "    models:\n"
                "      default: glm-5.2\n"
                "      supported:\n"
                "        - glm-5.2\n"
                "        - glm-5.1\n"
                "  xiaomi:\n"
                "    base_url: https://api.xiaomimimo.com/v1\n"
                "    models:\n"
                "      default: mimo-v2.5-pro\n"
                "      supported:\n"
                "        - mimo-v2.5-pro\n"
                "        - mimo-v2-flash\n",
                encoding="utf-8",
            )

            raw_acp = [
                "openai-api:gpt-6.1-sol",
                "openai-api:gpt-5.6-sol",
                "xiaomi:default",
                "xiaomi:supported",
                "xiaomi:mimo-v2.6-pro",
                "xiaomi:mimo-v2.5-pro",
                "xiaomi:mimo-v2-flash",
                "xiaomi:mimo-v2.5-tts",
                "xiaomi:mimo-v2.5-asr",
                "deepseek:deepseek-v4-flash",
                "deepseek:default",
                "deepseek:supported",
                "deepseek:deepseek-v4-pro",
                "zai:glm-5.3",
                "zai:glm-5.2",
                "zai:glm-4.5",
                "kimi-coding:kimi-k3",
                "minimax:MiniMax-M3",
                "custom:deepseek:default",
                "custom:deepseek:deepseek-v4-pro",
                "custom:glm-official:default",
                "custom:glm-official:glm-5.2",
                "custom:glm-official:glm-5.1",
                "custom:glm-official:glm-5.4",
                "custom:xiaomi:mimo-v2.5-pro",
            ]
            filtered, def_m = filter_hermes_acp_models(
                raw_acp,
                current_model="deepseek:deepseek-v4-flash",
                hermes_home=h_home,
            )
            self.assertEqual(def_m, "deepseek:deepseek-v4-flash")
            self.assertEqual(filtered[0], "deepseek:deepseek-v4-flash")
            self.assertEqual(
                filtered,
                [
                    "deepseek:deepseek-v4-flash",
                    "deepseek:deepseek-v4-pro",
                    "custom:glm-official:glm-5.2",
                    "custom:glm-official:glm-5.1",
                    "xiaomi:mimo-v2.5-pro",
                    "xiaomi:mimo-v2-flash",
                    "kimi-coding:kimi-k3",
                    "minimax:MiniMax-M3",
                ],
            )

    def test_07_bilingual_i18n_coverage_and_roundtrip(self):
        import json
        import re
        from html.parser import HTMLParser

        web_dir = BRANCH_ROOT / "web"
        html = (web_dir / "index.html").read_text(encoding="utf-8")

        class HtmlZhExtractor(HTMLParser):
            def __init__(self):
                super().__init__()
                self.in_skip = False
                self.items = set()

            def handle_starttag(self, tag, attrs):
                if tag in ("script", "style"):
                    self.in_skip = True
                for k, v in attrs:
                    if k in ("placeholder", "title", "data-tip", "aria-label") and v and re.search(r"[\u4e00-\u9fff]", v):
                        self.items.add(v.strip())

            def handle_endtag(self, tag):
                if tag in ("script", "style"):
                    self.in_skip = False

            def handle_data(self, data):
                if self.in_skip:
                    return
                t = data.strip()
                if t and re.search(r"[\u4e00-\u9fff]", t):
                    self.items.add(t)

        ext = HtmlZhExtractor()
        ext.feed(html)
        html_items = sorted(ext.items)

        node_script = f"""
const fs = require("fs");
let curLang = "en";
global.window = {{ addEventListener: () => {{}}, matchMedia: () => ({{ matches: false }}) }};
global.document = {{
  title: "UniTable",
  documentElement: {{ lang: "zh-CN" }},
  body: {{ nodeType: 1, tagName: "BODY", hasAttribute: () => false, firstChild: null, closest: () => null }},
  addEventListener: () => {{}},
  getElementById: () => null,
}};
global.localStorage = {{ getItem: () => curLang, setItem: (_k, v) => {{ curLang = v; }} }};
global.MutationObserver = class {{ observe() {{}} }};
global.requestAnimationFrame = (cb) => cb();

eval(fs.readFileSync({str(web_dir / "i18n.js")!r}, "utf8"));
const tr = window.UniTableI18n.translate;
const assert = (c, msg) => {{ if (!c) {{ console.error("ASSERT_FAIL:", msg); process.exit(1); }} }};

// 1. Every static Chinese string & UI attribute in index.html must translate to English
const htmlItems = {json.dumps(html_items, ensure_ascii=False)};
const allowKeepZh = new Set(["简体中文", "切换界面语言 (简体中文 / English)"]);
const missed = [];
for (const s of htmlItems) {{
  if (allowKeepZh.has(s)) continue;
  const out = tr(s);
  if (/[\\u4e00-\\u9fff]/.test(out)) missed.push([s, out]);
}}
assert(missed.length === 0, "Untranslated index.html strings: " + JSON.stringify(missed));

// 2. Regression checks for double-plus, sidebar statuses, settings nav, built-in presets, and dynamic patterns
assert(tr("新建协作组") === "New Group", "Must not duplicate '+' icon: got " + tr("新建协作组"));
assert(tr("⚙ 设置") === "⚙ Settings", "Settings button translation");
assert(tr("1. 模型与用量") === "1. Models & Usage", "Settings nav 1");
assert(tr("6. 通知与远程沟通") === "6. Notifications & Remote Channels", "Settings nav 6");
assert(tr("7. 通用、备份与诊断") === "7. General, Backup & Diagnostics", "Settings nav 7");
assert(tr("等你拍板 · 0/4") === "Action needed · 0/4", "Group subtitle need_me");
assert(tr("已完成 4/4") === "Done 4/4", "Group subtitle done");
assert(tr("内置") === "Built-in", "Built-in badge");
assert(tr("保存修改") === "Save Changes", "Save changes button");
assert(tr("负责改动前挑错与找反例") === "Pre-Edit Risk & Edge-Case Critic", "Built-in preset name");
assert(
  tr("连接类型：受平台权限管控的本机软件 · 状态：已连接，可用模型 27 个，窗口余 83%") ===
    "Connection: Platform-Controlled Local App · Status: Connected · 27 models · 83% window left",
  "Composite software status"
);
assert(tr("低推理") === "Low" && tr("中推理") === "Med" && tr("高推理") === "High", "Effort short labels");
assert(tr("跟随系统（当前系统为深色）") === "Follow System (Currently Dark)", "Follow system theme option");
assert(
  tr("包含预设成员 4 名：群主 + 项目经理 + 后端副本开发 + 前端/文档副本开发") ===
    "Includes 4 preset Agents: Lead + Project Manager + Backend Dev (Copy) + Frontend/Docs Dev (Copy)",
  "Team preset member breakdown"
);
assert(
  tr("· Antigravity（读写 · 最近访问 2026-11-24 12:10:35）") ===
    "· Antigravity (Read/Write · Last accessed 2026-11-24 12:10:35)",
  "Privacy access log entry"
);
assert(tr("耗时 53.4 秒 · 5 步操作") === "Took 53.4s · 5 actions", "Execution elapsed + steps");
assert(tr("v1.1 管家确认更新") === "v1.1 Butler-confirmed update", "Preference version label");
assert(tr("当前版本：v1.1 管家确认更新") === "Current version: v1.1 Butler-confirmed update", "Butler current preference version");
assert(tr("包含预设成员 1 名：群主") === "Includes 1 preset Agent: Lead", "Singular Agent grammar");

// 3. Protected prose vs interactive card inside .msg-bubble + TEXTAREA placeholder + .file-viewer-scroll > .empty-hint + lossless EN -> ZH roundtrip
const proseNode = {{ nodeType: 3, nodeValue: "这是用户原文不要翻译", nextSibling: null }};
const proseEl = {{
  nodeType: 1, tagName: "DIV", hasAttribute: () => false, firstChild: proseNode, nextSibling: null,
  closest: (sel) => (sel.includes("[data-msg-text]") ? proseEl : null),
}};
const cardBtnTxt = {{ nodeType: 3, nodeValue: "确认分工并开始执行", nextSibling: null }};
const emptyHintTxt = {{ nodeType: 3, nodeValue: "点击上方任意文件或群聊中的文件标签即可在这里阅读或对比修改前后内容。", nextSibling: null }};
const emptyHintEl = {{
  nodeType: 1, tagName: "DIV", hasAttribute: () => false, firstChild: emptyHintTxt, nextSibling: null,
  closest: (sel) => (sel.includes(".empty-hint") ? emptyHintEl : sel.includes(".file-viewer-scroll") ? viewerEl : null),
}};
const viewerEl = {{
  nodeType: 1, tagName: "DIV", hasAttribute: () => false, firstChild: emptyHintEl, nextSibling: null,
  classList: {{ contains: (c) => c === "file-viewer-scroll" }},
  querySelector: (s) => (s === ":scope > .empty-hint" ? emptyHintEl : null),
  closest: (sel) => (sel.includes(".file-viewer-scroll") ? viewerEl : null),
}};
const taAttrs = {{ placeholder: "输入消息… 可直接粘贴截图、拖入文件，敲 @ 实时选人" }};
const taInnerTxt = {{ nodeType: 3, nodeValue: "用户手写的中文草稿", nextSibling: null }};
const taEl = {{
  nodeType: 1, tagName: "TEXTAREA", firstChild: taInnerTxt, nextSibling: viewerEl,
  hasAttribute: (k) => k in taAttrs,
  getAttribute: (k) => taAttrs[k] || "",
  setAttribute: (k, v) => {{ taAttrs[k] = v; }},
  closest: () => null,
}};
const cardBtn = {{
  nodeType: 1, tagName: "BUTTON", hasAttribute: () => false, firstChild: cardBtnTxt, nextSibling: taEl,
  closest: () => null,
}};
proseEl.nextSibling = cardBtn;
global.document.body = {{
  nodeType: 1, tagName: "DIV", hasAttribute: () => false, firstChild: proseEl, closest: () => null,
}};

window.UniTableI18n.setLang("en", {{ silent: true }});
assert(global.document.title === "UniTable", "Document title switched to EN");
assert(proseNode.nodeValue === "这是用户原文不要翻译", "Protected prose must remain untouched");
assert(cardBtnTxt.nodeValue === "Confirm Roles & Start", "Card button inside bubble must translate");
assert(
  emptyHintTxt.nodeValue === "Click any file above or a file chip in chat to read or inspect diffs here.",
  "Empty hint inside .file-viewer-scroll must translate, got " + emptyHintTxt.nodeValue
);
assert(
  taAttrs.placeholder === "Type a message… Paste screenshots, drop files, or type @ to mention an Agent",
  "TEXTAREA placeholder must translate, got " + taAttrs.placeholder
);
assert(taInnerTxt.nodeValue === "用户手写的中文草稿", "TEXTAREA user text content must remain untouched");

// Dynamic fresh Chinese update while in EN mode must refresh __origZh and re-translate
cardBtnTxt.nodeValue = "保存中…";
window.UniTableI18n.applyDom();
assert(cardBtnTxt.nodeValue === "Saving…", "Dynamic Chinese text update in EN mode must translate, got " + cardBtnTxt.nodeValue);

// Lossless roundtrip back to zh-CN
window.UniTableI18n.setLang("zh-CN", {{ silent: true }});
assert(global.document.title === "UniTable", "Document title remains unified UniTable brand in ZH");
assert(cardBtnTxt.nodeValue === "保存中…", "Roundtrip back to ZH restores latest original Chinese");
assert(
  taAttrs.placeholder === "输入消息… 可直接粘贴截图、拖入文件，敲 @ 实时选人",
  "Roundtrip back to ZH restores TEXTAREA placeholder"
);
console.log("I18N_VERIFY_OK");
"""
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"i18n check failed:\n{proc.stderr}\n{proc.stdout}")
        self.assertIn("I18N_VERIFY_OK", proc.stdout)

    def test_08_butler_superseded_cards_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = UniTableDB(Path(tmp) / "data")
            try:
                # 1. Iterative proposals: v1 pending -> v2 pending -> v3 confirmed
                b1 = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "初版方案",
                        "card": {"card_kind": "butler_group_card", "status": "pending", "group_name": "调研组v1"},
                    }
                )
                b2 = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "修改版方案",
                        "card": {"card_kind": "butler_group_card", "status": "pending", "group_name": "调研组v2"},
                    }
                )
                b3 = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "最终版方案",
                        "card": {"card_kind": "butler_group_card", "status": "confirmed", "group_name": "调研组v3", "created_group_id": "grp-1"},
                    }
                )
                # Preference cards: p1 pending -> p2 confirmed
                p1 = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "旧偏好整理",
                        "card": {"card_kind": "pref_confirm_card", "status": "pending", "title": "旧偏好"},
                    }
                )
                p2 = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "新偏好整理",
                        "card": {"card_kind": "pref_confirm_card", "status": "confirmed", "title": "新偏好"},
                    }
                )
                # Existing group + duplicate pending card followed by user chat -> should supersede
                existing = db.create_group({"name": "已有同名协作组", "goal": "测试", "folder_path": str(Path(tmp) / "proj")})
                dup = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "重复建议",
                        "card": {"card_kind": "butler_group_card", "status": "pending", "group_name": "已有同名协作组"},
                    }
                )
                db.add_butler_message({"sender": "user", "text": "继续聊别的"})
                # Unrelated score_card should stay pending
                sc = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "请打分",
                        "card": {"card_kind": "score_card", "status": "pending", "question": "满意吗？"},
                    }
                )

                reconciled = db.reconcile_superseded_butler_cards()
                rec_ids = {m["id"] for m in reconciled}
                self.assertEqual(rec_ids, {b1["id"], b2["id"], p1["id"], dup["id"]})

                self.assertEqual(db.get_butler_message(b1["id"])["card"]["status"], "superseded")
                self.assertEqual(db.get_butler_message(b2["id"])["card"]["status"], "superseded")
                self.assertEqual(db.get_butler_message(b3["id"])["card"]["status"], "confirmed")
                self.assertEqual(db.get_butler_message(p1["id"])["card"]["status"], "superseded")
                self.assertEqual(db.get_butler_message(p2["id"])["card"]["status"], "confirmed")
                dup_after = db.get_butler_message(dup["id"])["card"]
                self.assertEqual(dup_after["status"], "superseded")
                self.assertEqual(dup_after["matched_group_id"], existing["id"])
                self.assertEqual(db.get_butler_message(sc["id"])["card"]["status"], "pending")

                # 2. A brand-new latest pending butler_group_card must stay pending!
                fresh = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "全新建群建议",
                        "card": {"card_kind": "butler_group_card", "status": "pending", "group_name": "全新待确认组"},
                    }
                )
                self.assertEqual(db.reconcile_superseded_butler_cards(), [])
                self.assertEqual(db.get_butler_message(fresh["id"])["card"]["status"], "pending")

                # 3. Direct supersede helper marks fresh when a newer one arrives
                newer = db.add_butler_message(
                    {
                        "sender": "butler",
                        "text": "改版建群建议",
                        "card": {"card_kind": "butler_group_card", "status": "pending", "group_name": "全新待确认组v2"},
                    }
                )
                sup = db.supersede_pending_butler_cards("butler_group_card", exclude_bmsg_id=newer["id"])
                self.assertEqual([m["id"] for m in sup], [fresh["id"]])
                self.assertEqual(db.get_butler_message(fresh["id"])["card"]["status"], "superseded")
                self.assertEqual(db.get_butler_message(newer["id"])["card"]["status"], "pending")
            finally:
                db.close()

    def test_14_markdown_inline_and_wide_editor_backend_and_ui(self):
        """S13 Y-11 (D-52): Markdown inline & wide-reader edit, pre-write snapshot, conflict check & readonly guards."""
        with tempfile.TemporaryDirectory() as td:
            db = UniTableDB(str(Path(td) / "test.db"))
            try:
                ws = WorkspaceManager(db)
                proj = Path(td) / "proj"
                proj.mkdir()
                md_file = proj / "notes.md"
                md_file.write_text("# 初始标题\n\n第一段内容\n", encoding="utf-8")
                py_file = proj / "app.py"
                py_file.write_text("print('hi')\n", encoding="utf-8")

                g = db.create_group({"name": "文档编辑测试组", "goal": "测试 MD 编辑", "folder_path": str(proj)})
                ws.ensure_public_log(str(proj), g["name"], g["goal"])
                pub_rel = ws.public_log_rel_path(g["name"])

                # 1. Read returns content_sha256 and readonly flag correctly
                r_md = ws.read_workspace_file(g["id"], "notes.md")
                self.assertTrue(r_md["ok"])
                self.assertFalse(r_md["is_readonly"])
                self.assertTrue(bool(r_md["content_sha256"]))

                r_pub = ws.read_workspace_file(g["id"], pub_rel)
                self.assertTrue(r_pub["ok"])
                self.assertTrue(r_pub["is_readonly"])

                # 2. Save normal markdown creates snapshot + diff & updates disk
                v2_text = "# 修改后标题\n\n- 新增要点\n"
                save_res = ws.write_workspace_markdown_file(
                    g["id"],
                    "notes.md",
                    v2_text,
                    expected_sha256=r_md["content_sha256"],
                )
                self.assertTrue(save_res["ok"])
                self.assertFalse(save_res["unchanged"])
                self.assertEqual(md_file.read_text(encoding="utf-8"), v2_text)
                self.assertIn("-# 初始标题", save_res["snapshot"]["diff_text"])
                self.assertIn("+# 修改后标题", save_res["snapshot"]["diff_text"])
                self.assertEqual(save_res["file"]["content"], v2_text)

                # 3. Conflict detection when disk changed externally after opening
                stale_sha = r_md["content_sha256"]
                conflict_res = ws.write_workspace_markdown_file(
                    g["id"],
                    "notes.md",
                    "# 冲突内容\n",
                    expected_sha256=stale_sha,
                    force=False,
                )
                self.assertFalse(conflict_res["ok"])
                self.assertTrue(conflict_res["needs_confirm"])
                self.assertTrue(conflict_res["conflict"])
                self.assertEqual(md_file.read_text(encoding="utf-8"), v2_text)

                # 4. Force save overrides conflict and records new snapshot
                force_res = ws.write_workspace_markdown_file(
                    g["id"],
                    "notes.md",
                    "# 强制覆盖内容\n",
                    expected_sha256=stale_sha,
                    force=True,
                )
                self.assertTrue(force_res["ok"])
                self.assertEqual(md_file.read_text(encoding="utf-8"), "# 强制覆盖内容\n")

                # 5. Restore snapshot rolls back cleanly
                restore_res = ws.restore_snapshot(g["id"], force_res["snapshot"]["id"], force=True)
                self.assertTrue(restore_res["ok"])
                self.assertEqual(md_file.read_text(encoding="utf-8"), v2_text)

                # 6. Guard rails: .unitable public log, non-.md, traversal, archived group
                res_pub = ws.write_workspace_markdown_file(g["id"], pub_rel, "# hijack\n")
                self.assertFalse(res_pub["ok"])
                res_py = ws.write_workspace_markdown_file(g["id"], "app.py", "x = 1\n")
                self.assertFalse(res_py["ok"])
                res_trav = ws.write_workspace_markdown_file(g["id"], "../outside.md", "# bad\n")
                self.assertFalse(res_trav["ok"])

                db.update_group(g["id"], {"archived": True})
                res_arch = ws.write_workspace_markdown_file(g["id"], "notes.md", "# archived\n")
                self.assertFalse(res_arch["ok"])
            finally:
                db.close()

        # 7. UI & server route contract check
        html = (BRANCH_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        js = (BRANCH_ROOT / "web" / "app.js").read_text(encoding="utf-8")
        css = (BRANCH_ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        srv = (BRANCH_ROOT / "server.py").read_text(encoding="utf-8")

        for tok in ("btn-edit-md-file", "viewer-dirty-badge", "btn-wdoc-edit", "wide-doc-dirty-badge"):
            self.assertIn(tok, html)
        for tok in (
            "mountMarkdownEditor",
            "markdownToEditableHtml",
            "editableDomToMarkdown",
            "applyWysiwygToolbarAction",
            "saveActiveMarkdownFile",
            "confirmLeaveMdEditorIfDirty",
            "applyMdToolbarAction",
        ):
            self.assertIn(tok, js)
        for tok in (".md-editor-shell", ".md-wysiwyg-surface", ".md-dirty-badge"):
            self.assertIn(tok, css)
        self.assertIn('segs[3] == "file-content" and method == "PUT"', srv)

    def test_live_edit_autosave_snapshot_merge_and_toggle_blocks(self):
        """S13 v0.8 (Y-12 / Y-13): auto-save coalesces recent user snapshots & toggle/fold UI contracts exist."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "proj_live"
            proj.mkdir()
            md_file = proj / "plan.md"
            md_file.write_text("# 初始方案\n\n- 一级\n  - 二级\n", encoding="utf-8")

            db = UniTableDB(str(root / "test_live.db"))
            try:
                g = db.create_group({"name": "即时编辑验证组", "folder_path": str(proj)})
                ws = WorkspaceManager(db)
                r0 = ws.read_workspace_file(g["id"], "plan.md")
                sha0 = r0["content_sha256"]

                # First auto-save creates 1 user snapshot
                s1 = ws.write_workspace_markdown_file(
                    g["id"],
                    "plan.md",
                    "# 初始方案\n\n- 一级\n  - 二级改动1\n",
                    expected_sha256=sha0,
                    merge_recent_user_snapshot=True,
                )
                self.assertTrue(s1["ok"])
                sha1 = s1["file"]["content_sha256"]
                snaps_after_1 = db.list_file_snapshots(g["id"], "plan.md")
                self.assertEqual(len(snaps_after_1), 1)

                # Second auto-save within 5 min merges into the same snapshot preserving original before_content
                v2 = "# 初始方案\n\n<details>\n<summary>折叠详情</summary>\n\n- 子项A\n\n</details>\n"
                s2 = ws.write_workspace_markdown_file(
                    g["id"],
                    "plan.md",
                    v2,
                    expected_sha256=sha1,
                    merge_recent_user_snapshot=True,
                )
                self.assertTrue(s2["ok"])
                snaps_after_2 = db.list_file_snapshots(g["id"], "plan.md")
                self.assertEqual(len(snaps_after_2), 1)
                self.assertEqual(snaps_after_2[0]["before_content"], "# 初始方案\n\n- 一级\n  - 二级\n")
                self.assertEqual(snaps_after_2[0]["after_content"], v2)

                # Restore snapshot rolls back cleanly to before the entire live editing session
                rest = ws.restore_snapshot(g["id"], snaps_after_2[0]["id"], force=True)
                self.assertTrue(rest["ok"])
                self.assertEqual(md_file.read_text(encoding="utf-8"), "# 初始方案\n\n- 一级\n  - 二级\n")
            finally:
                db.close()

        js = (BRANCH_ROOT / "web" / "app.js").read_text(encoding="utf-8")
        css = (BRANCH_ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        for tok in (
            "parseNestedListGroups",
            "parseDetailsBlock",
            "flushLiveMdAutoSave",
            "applyHeadingFoldVisibility",
            "wireToggleBlockBehavior",
            "ensureMdInlineFloatBar",
        ):
            self.assertIn(tok, js)
        for tok in (
            ".md-doc-rendered.is-live-editable",
            ".md-live-conflict-bar",
            ".md-inline-float-bar",
            "details.md-toggle-block",
            ".md-heading-fold-btn",
            ".is-heading-folded-hidden",
        ):
            self.assertIn(tok, css)

    def test_live_edit_detached_overlay_list_controls_and_smart_paste(self):
        """S13 v0.9 (Y-14): detached overlay chrome, deterministic list indent/outdent/exit, and smart Markdown paste."""
        js = (BRANCH_ROOT / "web" / "app.js").read_text(encoding="utf-8")
        css = (BRANCH_ROOT / "web" / "styles.css").read_text(encoding="utf-8")
        for tok in (
            "mountLiveDocOverlay",
            "syncLiveDocOverlaysOrRerender",
            "ensureEmptyListItemsClickable",
            "indentListItem",
            "outdentListItem",
            "handleLiveListKeydown",
            "handleSmartMarkdownPaste",
            "htmlFragmentToCleanMarkdown",
            "looksLikeMarkdownSyntax",
            "resolveLiveBlockLineRange",
        ):
            self.assertIn(tok, js)
        for tok in (
            ".md-doc-stage",
            ".md-doc-overlay-layer",
            ".md-overlay-plus",
            ".md-overlay-badge-row",
            ".md-overlay-fold-btn",
            ".is-annot-hovered",
        ):
            self.assertIn(tok, css)

    def test_y15_owner_exec_default_and_large_file_read_guard(self):
        """S13 v1.0 (Y-15 / D-57): Group Owner defaults to exec; recent messages retain up to 6000 chars + line anchors; fs/read_text_file paginates and guards large files."""
        from unitable.harness import build_delivery_package
        from unitable.integrations.core_runners import read_text_file_with_guard

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "proj_y15"
            (proj / ".unitable").mkdir(parents=True)
            db = UniTableDB(str(root / "test_y15.db"))
            try:
                g = db.create_group({"name": "大文件保护测试组", "folder_path": str(proj)})
                owner = db.add_member({"group_id": g["id"], "sw_id": "antigravity", "is_owner": True})
                worker = db.add_member({"group_id": g["id"], "sw_id": "codex", "is_owner": False})
                self.assertEqual(owner["perm"], "exec")
                self.assertEqual(worker["perm"], "read")

                # Build a large >30KB public group log with multiple ## #<no> headings
                log_rel = ".unitable/群聊记录-大文件保护测试组.md"
                log_path = proj / log_rel
                chunks = ["# 协作组群聊公共记录：大文件保护测试组\n"]
                for k in range(1, 26):
                    chunks.append(f"## #{k} 成员A · 10:{k:02d}\n\n" + (f"第 {k} 条消息正文内容，包含详细讨论与分析。" * 28) + "\n\n---\n")
                log_path.write_text("\n".join(chunks), encoding="utf-8")
                self.assertGreater(log_path.stat().st_size, 24_000)

                # 1. Unpaginated read of large public log returns index + recent tail, guarded
                g_res = read_text_file_with_guard(log_path, log_rel)
                self.assertTrue(g_res["truncated"])
                self.assertIn("Large Group Log Guard", g_res["content"])
                self.assertIn("## #1 ", g_res["content"])
                self.assertIn("## #25 ", g_res["content"])
                self.assertIn("Recent Tail", g_res["content"])
                self.assertLessEqual(g_res["bytes_returned"], 25_000)

                # 2. Explicit line/limit pagination returns exact slice
                p_res = read_text_file_with_guard(log_path, log_rel, line=1, limit=5)
                self.assertTrue(p_res["truncated"])
                self.assertIn("# 协作组群聊公共记录", p_res["content"])
                self.assertIn("Showing L1-L5", p_res["content"])

                # 3. Regular large file returns head + truncation notice
                big_doc = proj / "big.md"
                big_doc.write_text("\n".join(f"line-{idx}: " + ("x" * 90) for idx in range(1, 501)), encoding="utf-8")
                b_res = read_text_file_with_guard(big_doc, "big.md")
                self.assertTrue(b_res["truncated"])
                self.assertIn("Output truncated", b_res["content"])
                self.assertIn("line-1:", b_res["content"])
                self.assertNotIn("line-499:", b_res["content"])

                # 4. Harness keeps 3000-char recent message intact for owner; >6000 chars includes exact line range
                msg_3k = {"id": "m24", "msg_no": 24, "sender_id": worker["id"], "sender_name": worker["name"], "time_str": "10:24", "text": "要点分析：" + ("内容" * 1400)}
                msg_7k = {"id": "m25", "msg_no": 25, "sender_id": worker["id"], "sender_name": worker["name"], "time_str": "10:25", "text": "超长汇报：" + ("细节" * 3400)}
                pkg = build_delivery_package(
                    group=g,
                    member=owner,
                    all_messages=[msg_3k, msg_7k],
                    direct_user_texts=["请总结"],
                    public_log_rel_path=log_rel,
                )
                full_p = pkg.get("full_prompt", "")
                self.assertNotIn("## #24`", full_p)  # 3k message NOT truncated!
                self.assertIn("## #25` (L", full_p)  # 7k message truncated WITH line range!
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
