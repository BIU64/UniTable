"""S15-v0.2 Phase-2 Verification Suite:
1. 4 new Frontend Interactive UI Tools (action_confirm_card, diff_review_card, resource_picker_card, data_view_card)
2. Multi-file Git-independent workspace safety checkpoints & one-click restore + pre-restore auto-backup
3. Offline read-only document extractor (.docx, .xlsx, .csv, .pdf) + strict path boundary guard
4. AST-whitelisted deterministic calculator & table column summarizer + injection refusal
5. Cross-layer memory search & lightweight pending note recording (S14-aligned)
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer  # noqa: E402
from unitable.policy import is_safe_unitable_tool_invocation  # noqa: E402
from unitable.toolkit import (  # noqa: E402
    build_normalized_widget_card,
    build_tools_catalog_payload,
    sync_workspace_toolkit,
)


def _write_sample_docx(path: pathlib.Path) -> None:
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>季度项目复盘摘要</w:t></w:r></w:p>"
        "<w:tbl>"
        "<w:tr><w:tc><w:p><w:r><w:t>模块</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>状态</w:t></w:r></w:p></w:tc></w:tr>"
        "<w:tr><w:tc><w:p><w:r><w:t>前端卡片</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>已完成</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))


def _write_sample_xlsx(path: pathlib.Path) -> None:
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        '<sheet name="预算明细" sheetId="1" r:id="rId1"/>'
        '<sheet name="备注说明" sheetId="2" r:id="rId2"/>'
        "</sheets></workbook>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        "</Relationships>"
    )
    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="5" uniqueCount="5">'
        "<si><t>项目</t></si>"
        "<si><t>金额</t></si>"
        "<si><t>服务器</t></si>"
        "<si><t>域名</t></si>"
        "<si><t>已复核</t></si>"
        "</sst>"
    )
    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>1200</v></c></row>'
        '<row r="3"><c r="A3" t="s"><v>3</v></c><c r="B3"><v>300</v></c></row>'
        "</sheetData></worksheet>"
    )
    sheet2_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>4</v></c></row>'
        "</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml", wb_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", rels_xml.encode("utf-8"))
        zf.writestr("xl/sharedStrings.xml", shared_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet1.xml", sheet1_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet2.xml", sheet2_xml.encode("utf-8"))


def _write_sample_pdf(path: pathlib.Path, text: str) -> None:
    stream = zlib.compress(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1"))
    pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Length "
        + str(len(stream)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n%%EOF\n"
    )
    path.write_bytes(pdf)


class TestS15Phase2Tools(unittest.TestCase):
    def test_01_phase2_ui_widgets_normalization_validate_and_submission(self) -> None:
        cat = build_tools_catalog_payload()
        ui_ids = {x["id"] for x in cat["frontend_ui"]}
        plat_ids = {x["id"] for x in cat["platform_collab"]}
        for wid in ("action_confirm_card", "diff_review_card", "resource_picker_card", "data_view_card"):
            self.assertIn(wid, ui_ids)
        for pid in ("workspace_snapshot", "doc_and_calc", "memory_bridge"):
            self.assertIn(pid, plat_ids)

        # Normalize all 4 new widgets
        c_acc = build_normalized_widget_card(
            {
                "type": "action_confirm_card",
                "title": "确认发送周报邮件",
                "targetApp": "公司邮箱",
                "recipient": "项目组全体",
                "riskLevel": "external_send",
                "allowDraftSave": True,
                "bodyText": "本周已完成第二期全部工具接入。",
                "editableFields": [{"key": "subject", "label": "主题", "kind": "text", "value": "第47周项目进度"}],
            },
            sender_name="文档整理",
        )
        self.assertIsNotNone(c_acc)
        self.assertEqual(c_acc["card_kind"], "action_confirm_card")
        self.assertTrue(c_acc["allow_draft_save"])

        c_diff = build_normalized_widget_card(
            {
                "type": "diff_review_card",
                "title": "合同第 3 条与第 5 条修改审阅",
                "sourceLabel": "docs/contract.md",
                "hunks": [
                    {"id": "h1", "heading": "交付期限", "before": "30 个工作日内", "after": "15 个工作日内"},
                    {"id": "h2", "heading": "违约条款", "before": "按日千分之一", "after": "按日万分之五"},
                ],
            },
            sender_name="法务核对",
        )
        self.assertIsNotNone(c_diff)
        self.assertEqual(len(c_diff["hunks"]), 2)

        c_rpc = build_normalized_widget_card(
            {
                "type": "resource_picker_card",
                "title": "请勾选需要纳入分析的目录文件",
                "mode": "workspace_files",
                "filterHint": ".md",
            },
            sender_name="架构分析",
        )
        self.assertIsNotNone(c_rpc)
        self.assertEqual(c_rpc["mode"], "workspace_files")

        c_dvc = build_normalized_widget_card(
            {
                "type": "data_view_card",
                "title": "竞品价格对比表",
                "columns": [
                    {"key": "name", "label": "产品", "type": "text"},
                    {"key": "price", "label": "月费", "type": "number"},
                ],
                "rows": [{"name": "方案A", "price": 99}, {"name": "方案B", "price": 199}],
                "selectable": True,
                "chart": {"kind": "bar", "label_key": "name", "value_key": "price", "unit": "元"},
            },
            sender_name="数据分析",
        )
        self.assertIsNotNone(c_dvc)
        self.assertEqual(c_dvc["status"], "pending")
        self.assertEqual(c_dvc["chart"]["kind"], "bar")

        # Validate CLI on all new schemas
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp) / "ws"
            sync_workspace_toolkit(str(ws))
            tool_bin = ws / ".unitable" / "toolkit" / "bin" / "unitable-tool"
            for sample in (
                {"type": "action_confirm_card", "title": "确认发布"},
                {"type": "diff_review_card", "title": "审阅", "hunks": [{"id": "1", "before": "a", "after": "b"}]},
                {"type": "resource_picker_card", "title": "选文件"},
                {"type": "data_view_card", "title": "表", "columns": ["a"], "rows": [{"a": 1}]},
                {"type": "create_snapshot", "label": "改动前"},
                {"type": "record_memory", "scope": "project", "text": "记住此结论"},
            ):
                p = subprocess.run(
                    [sys.executable, str(tool_bin), "validate", json.dumps(sample, ensure_ascii=False)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=True,
                )
                self.assertIn("校验通过", p.stdout)

        # End-to-end submission summaries & draft_saved status
        async def _run_submits() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                ws_dir = tmp_p / "ws"
                ws_dir.mkdir()
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    grp = app.db.create_group({"name": "卡片验证组", "goal": "测试第二期卡片", "folder_path": str(ws_dir)})
                    gid = grp["id"]

                    # 1. action_confirm_card -> save draft only
                    m_acc = app.db.add_message({"group_id": gid, "sender_id": "m1", "sender_name": "文案", "kind": "text", "text": "请确认", "card": c_acc})
                    st1, res1 = await app.route_api(
                        "POST",
                        f"/api/groups/{gid}/widgets/{m_acc['id']}",
                        {},
                        {"action": "draft", "values": {"subject": "第47周进度（草稿）"}, "body_text": "已微调正文"},
                    )
                    self.assertEqual(st1, 200)
                    self.assertEqual(res1["message"]["card"]["status"], "draft_saved")
                    self.assertIn("仅保存草稿", res1["message"]["card"]["user_summary"])

                    # 2. diff_review_card -> accept 1, keep 1 with comment
                    m_diff = app.db.add_message({"group_id": gid, "sender_id": "m1", "sender_name": "审阅", "kind": "text", "text": "请逐块看", "card": c_diff})
                    st2, res2 = await app.route_api(
                        "POST",
                        f"/api/groups/{gid}/widgets/{m_diff['id']}",
                        {},
                        {
                            "action": "confirm",
                            "decisions": [
                                {"id": "h1", "decision": "accept", "comment": ""},
                                {"id": "h2", "decision": "keep", "comment": "维持原条款"},
                            ],
                        },
                    )
                    self.assertEqual(st2, 200)
                    sum2 = res2["message"]["card"]["user_summary"]
                    self.assertIn("接受 1 处", sum2)
                    self.assertIn("保留原样 1 处", sum2)
                    self.assertIn("维持原条款", sum2)

                    # 3. resource_picker_card
                    m_rpc = app.db.add_message({"group_id": gid, "sender_id": "m1", "sender_name": "检索", "kind": "text", "text": "选资料", "card": c_rpc})
                    st3, res3 = await app.route_api(
                        "POST",
                        f"/api/groups/{gid}/widgets/{m_rpc['id']}",
                        {},
                        {"action": "confirm", "selected_paths": ["docs/a.md", "docs/b.md"]},
                    )
                    self.assertEqual(st3, 200)
                    self.assertIn("docs/a.md", res3["message"]["card"]["user_summary"])

                    # 4. data_view_card selectable
                    m_dvc = app.db.add_message({"group_id": gid, "sender_id": "m1", "sender_name": "分析", "kind": "text", "text": "选行", "card": c_dvc})
                    st4, res4 = await app.route_api(
                        "POST",
                        f"/api/groups/{gid}/widgets/{m_dvc['id']}",
                        {},
                        {"action": "confirm", "selected_indices": [0], "selected_rows": [{"name": "方案A", "price": 99}]},
                    )
                    self.assertEqual(st4, 200)
                    self.assertIn("方案A", res4["message"]["card"]["user_summary"])
                finally:
                    await app.shutdown()

        asyncio.run(_run_submits())

        # Frontend markup/accessibility checks
        app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
        for tok in ("action_confirm_card", "diff_review_card", "resource_picker_card", "data_view_card", "snapshot_card", 'command="--sort"', "Intl.Collator", "moveBefore", "aria-sort"):
            self.assertIn(tok, app_js)

    def test_02_workspace_snapshot_create_restore_and_safety_backup(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                ws = tmp_p / "non_git_project"
                (ws / "docs").mkdir(parents=True)
                (ws / "docs" / "plan.md").write_text("初始方案 v1\n", encoding="utf-8")
                (ws / "budget.csv").write_text("item,cost\nA,100\n", encoding="utf-8")

                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    grp = app.db.create_group({"name": "快照测试组", "goal": "安全快照", "folder_path": str(ws)})
                    gid = grp["id"]
                    owner = app.db.add_member({"group_id": gid, "name": "群主", "role_kind": "owner", "role_title": "协调人", "is_owner": True, "sw_id": "claude", "model": "sonnet"})
                    sync_workspace_toolkit(str(ws))

                    # Trigger create_snapshot via orchestrator action pipeline
                    seed_msg = app.db.add_message({"group_id": gid, "sender_id": owner["id"], "sender_name": owner["name"], "kind": "text", "text": "准备批量修改"})
                    await app.orch._handle_owner_actions(
                        gid,
                        owner,
                        seed_msg,
                        [{"type": "create_snapshot", "label": "批量改稿前"}],
                        direct_from_user=True,
                    )
                    msgs = app.db.list_messages(gid)
                    snap_msgs = [m for m in msgs if isinstance(m.get("card"), dict) and m["card"].get("card_kind") == "snapshot_card"]
                    self.assertEqual(len(snap_msgs), 1)
                    ckpt_id = snap_msgs[0]["card"]["checkpoint_id"]
                    self.assertEqual(snap_msgs[0]["card"]["file_count"], 2)

                    # Verify CLI allowlist & listing
                    self.assertTrue(is_safe_unitable_tool_invocation("python3 .unitable/toolkit/bin/unitable-tool snapshot-list", ws))
                    cli_out = subprocess.run(
                        [sys.executable, str(ws / ".unitable" / "toolkit" / "bin" / "unitable-tool"), "snapshot-list"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        check=True,
                    ).stdout
                    self.assertIn(ckpt_id, cli_out)

                    # Modify files after snapshot
                    (ws / "docs" / "plan.md").write_text("误改后的内容 v2\n", encoding="utf-8")
                    (ws / "budget.csv").write_text("item,cost\nA,9999\n", encoding="utf-8")

                    # Restore via REST API (passing snapshot card msg_id)
                    st_r, res_r = await app.route_api(
                        "POST",
                        f"/api/groups/{gid}/checkpoints/{ckpt_id}/restore",
                        {},
                        {"msg_id": snap_msgs[0]["id"]},
                    )
                    self.assertEqual(st_r, 200)
                    self.assertTrue(res_r["ok"])
                    self.assertEqual(res_r["restored_count"], 2)
                    self.assertTrue(res_r["backup_checkpoint_id"].startswith("ckpt-"))

                    # Original files restored
                    self.assertEqual((ws / "docs" / "plan.md").read_text(encoding="utf-8"), "初始方案 v1\n")
                    self.assertEqual((ws / "budget.csv").read_text(encoding="utf-8"), "item,cost\nA,100\n")

                    # Safety backup captured the pre-restore state
                    bk_file = ws / ".unitable" / "checkpoints" / res_r["backup_checkpoint_id"] / "files" / "docs" / "plan.md"
                    self.assertEqual(bk_file.read_text(encoding="utf-8"), "误改后的内容 v2\n")

                    # Snapshot card message updated with restored_at
                    upd_snap = app.db.get_message(snap_msgs[0]["id"])
                    self.assertTrue(upd_snap["card"].get("restored_at"))

                    # Path traversal rejected
                    st_bad, _ = await app.route_api(
                        "POST",
                        f"/api/groups/{gid}/checkpoints",
                        {},
                        {"label": "越界测试", "paths": ["../outside.txt"]},
                    )
                    self.assertEqual(st_bad, 400)
                finally:
                    await app.shutdown()

        asyncio.run(_run())

    def test_03_offline_doc_extractor_docx_xlsx_csv_pdf_and_path_guard(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                ws = tmp_p / "docs_ws"
                ws.mkdir()
                (tmp_p / "outside_secret.txt").write_text("TOP_SECRET", encoding="utf-8")

                _write_sample_docx(ws / "review.docx")
                _write_sample_xlsx(ws / "budget.xlsx")
                (ws / "metrics.csv").write_text("name,score\nAlpha,92\nBeta,85\n", encoding="utf-8")
                _write_sample_pdf(ws / "invoice.pdf", "Invoice Total 1280 USD")

                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    grp = app.db.create_group({"name": "文档解析组", "goal": "离线解析", "folder_path": str(ws)})
                    gid = grp["id"]
                    sync_workspace_toolkit(str(ws))

                    st1, r1 = await app.route_api("POST", f"/api/groups/{gid}/tools/extract-doc", {}, {"rel_path": "review.docx"})
                    self.assertEqual(st1, 200)
                    self.assertIn("季度项目复盘摘要", r1["text"])
                    self.assertIn("前端卡片", r1["text"])

                    st2, r2 = await app.route_api("POST", f"/api/groups/{gid}/tools/extract-doc", {}, {"rel_path": "budget.xlsx", "sheet": "预算明细"})
                    self.assertEqual(st2, 200)
                    self.assertEqual(r2["sheets"], ["预算明细", "备注说明"])
                    self.assertIn("服务器", r2["text"])
                    self.assertIn("1200", r2["text"])

                    st3, r3 = await app.route_api("POST", f"/api/groups/{gid}/tools/extract-doc", {}, {"rel_path": "metrics.csv"})
                    self.assertEqual(st3, 200)
                    self.assertIn("Alpha", r3["text"])

                    st4, r4 = await app.route_api("POST", f"/api/groups/{gid}/tools/extract-doc", {}, {"rel_path": "invoice.pdf"})
                    self.assertEqual(st4, 200)
                    self.assertIn("Invoice Total 1280 USD", r4["text"])

                    # Outside workspace blocked
                    st_out, r_out = await app.route_api("POST", f"/api/groups/{gid}/tools/extract-doc", {}, {"rel_path": "../outside_secret.txt"})
                    self.assertEqual(st_out, 400)
                    self.assertFalse(r_out["ok"])

                    # CLI allowlist & invocation
                    self.assertTrue(is_safe_unitable_tool_invocation("python3 .unitable/toolkit/bin/unitable-tool extract-doc review.docx", ws))
                    cli_out = subprocess.run(
                        [sys.executable, str(ws / ".unitable" / "toolkit" / "bin" / "unitable-tool"), "extract-doc", "review.docx"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        check=True,
                    ).stdout
                    self.assertIn("季度项目复盘摘要", cli_out)
                finally:
                    await app.shutdown()

        asyncio.run(_run())

    def test_04_deterministic_calc_and_table_column_summary_with_ast_sandbox(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                ws = tmp_p / "calc_ws"
                ws.mkdir()
                (ws / "sales.csv").write_text("month,revenue\nJan,1,200\nFeb,1800\nMar,2400\n", encoding="utf-8")
                (ws / "clean_sales.csv").write_text("month,revenue\nJan,1200\nFeb,1800\nMar,2400\n", encoding="utf-8")
                _write_sample_xlsx(ws / "budget.xlsx")

                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    grp = app.db.create_group({"name": "计算组", "goal": "精准核算", "folder_path": str(ws)})
                    gid = grp["id"]
                    sync_workspace_toolkit(str(ws))

                    st1, r1 = await app.route_api("POST", f"/api/groups/{gid}/tools/calc", {}, {"expr": "pct_change(120, 150)"})
                    self.assertEqual(st1, 200)
                    self.assertEqual(r1["formatted"], "25")

                    st2, r2 = await app.route_api("POST", f"/api/groups/{gid}/tools/calc", {}, {"expr": "median([10, 40, 20]) + days_between('2026-01-01', '2026-01-31')"})
                    self.assertEqual(st2, 200)
                    self.assertEqual(r2["formatted"], "50")

                    # CSV & XLSX column summary
                    st3, r3 = await app.route_api("POST", f"/api/groups/{gid}/tools/calc", {}, {"rel_path": "clean_sales.csv", "column": "revenue"})
                    self.assertEqual(st3, 200)
                    self.assertEqual(r3["sum"], 5400)
                    self.assertEqual(r3["avg"], 1800)

                    st4, r4 = await app.route_api("POST", f"/api/groups/{gid}/tools/calc", {}, {"rel_path": "budget.xlsx", "column": "金额", "sheet": "预算明细"})
                    self.assertEqual(st4, 200)
                    self.assertEqual(r4["sum"], 1500)

                    # Injection & DoS attempts MUST be blocked
                    for bad_expr in (
                        "__import__('os').system('echo pwned')",
                        "open('/etc/passwd').read()",
                        "10 ** 10000",
                        "().__class__.__bases__",
                        "[x for x in range(10)]",
                    ):
                        st_b, r_b = await app.route_api("POST", f"/api/groups/{gid}/tools/calc", {}, {"expr": bad_expr})
                        self.assertEqual(st_b, 400, f"Expected 400 for unsafe expr: {bad_expr}")
                        self.assertFalse(r_b["ok"])

                    # CLI allowlist & invocation
                    self.assertTrue(is_safe_unitable_tool_invocation("python3 .unitable/toolkit/bin/unitable-tool calc 'pct(30, 120)'", ws))
                    self.assertTrue(is_safe_unitable_tool_invocation("python3 .unitable/toolkit/bin/unitable-tool calc-col clean_sales.csv revenue", ws))
                    cli_calc = subprocess.run(
                        [sys.executable, str(ws / ".unitable" / "toolkit" / "bin" / "unitable-tool"), "calc", "pct(30, 120)"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        check=True,
                    ).stdout
                    self.assertIn("= 25", cli_calc)
                finally:
                    await app.shutdown()

        asyncio.run(_run())

    def test_05_cross_layer_memory_search_and_pending_note_recording(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                ws = tmp_p / "mem_ws"
                (ws / ".unitable" / "wiki").mkdir(parents=True)
                (ws / ".unitable" / "wiki" / "decisions.md").write_text("# 项目决策\n采用本地 SQLite 存储历史记录。\n", encoding="utf-8")

                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    app.db.save_new_preference_version(
                        version_label="vTest",
                        fixed_rules=["所有对外报价必须先经人工核对 SQLite 导出表。"],
                        summary_text="偏好简洁直接的表格输出。",
                        topics=[{"title": "写作风格", "content": "少用修饰词，直接给数字。"}],
                    )
                    grp = app.db.create_group({"name": "记忆桥接组", "goal": "跨层检索", "folder_path": str(ws)})
                    gid = grp["id"]
                    app.db.update_group(gid, {"consensus": ["数据库统一选用 SQLite 方案。"]})
                    owner = app.db.add_member({"group_id": gid, "name": "群主", "role_kind": "owner", "role_title": "协调人", "is_owner": True, "sw_id": "claude", "model": "sonnet"})
                    sync_workspace_toolkit(str(ws), prefs=app.db.get_current_preferences())

                    # Search across all 3 layers via REST API
                    st_s, res_s = await app.route_api("GET", f"/api/groups/{gid}/tools/search-memory", {"q": "SQLite", "scope": "all"}, {})
                    self.assertEqual(st_s, 200)
                    layers = {h["layer"] for h in res_s["hits"]}
                    self.assertIn("global_rule", layers)
                    self.assertIn("project_wiki", layers)
                    self.assertIn("group_consensus", layers)

                    # CLI search-memory allowlist & run
                    self.assertTrue(is_safe_unitable_tool_invocation("python3 .unitable/toolkit/bin/unitable-tool search-memory SQLite", ws))
                    cli_mem = subprocess.run(
                        [sys.executable, str(ws / ".unitable" / "toolkit" / "bin" / "unitable-tool"), "search-memory", "SQLite"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        check=True,
                    ).stdout
                    self.assertIn("decisions.md", cli_mem)

                    # Record memory via orchestrator action: global -> pending_notes (does NOT overwrite fixed_rules), project -> jsonl
                    rules_before = list(app.db.get_current_preferences()["fixed_rules"])
                    seed_msg = app.db.add_message({"group_id": gid, "sender_id": owner["id"], "sender_name": owner["name"], "kind": "text", "text": "记录两条经验"})
                    await app.orch._handle_owner_actions(
                        gid,
                        owner,
                        seed_msg,
                        [
                            {"type": "record_memory", "scope": "global", "category": "style", "text": "周报结论放在第一段"},
                            {"type": "record_memory", "scope": "project", "category": "decision", "text": "导出 CSV 统一加 UTF-8 BOM"},
                        ],
                        direct_from_user=True,
                    )
                    prefs_after = app.db.get_current_preferences()
                    self.assertEqual(prefs_after["fixed_rules"], rules_before)
                    self.assertTrue(any("周报结论放在第一段" in str(n.get("text", "")) for n in prefs_after["pending_notes"]))

                    inbox_file = ws / ".unitable" / "wiki" / "inbox" / "project_notes.jsonl"
                    self.assertTrue(inbox_file.exists())
                    lines = [json.loads(ln) for ln in inbox_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                    self.assertTrue(any("UTF-8 BOM" in ln["text"] for ln in lines))
                finally:
                    await app.shutdown()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
