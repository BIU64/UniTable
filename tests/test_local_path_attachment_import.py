import json
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unitable.db import UniTableDB
from unitable.workspace import WorkspaceManager


class TestLocalPathAttachmentImport(unittest.TestCase):
    def test_01_backend_import_group_butler_and_security_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp).resolve()
            data_dir = tmp_root / "data"
            ws_dir = tmp_root / "ws_group"
            ext_dir = tmp_root / "external_docs"
            ws_dir.mkdir(parents=True)
            ext_dir.mkdir(parents=True)

            db = UniTableDB(data_dir)
            try:
                ws = WorkspaceManager(db)
                grp = db.create_group(
                    {
                        "id": "grp-test-imp",
                        "name": "测试协作组",
                        "goal": "测试附件导入",
                        "folder_path": str(ws_dir),
                    }
                )
                gid = grp["id"]

                # 1. Percent-encoded file:/// URI with Chinese filename from outside workspace
                cn_name = "抖音小站容器权限与能力评估报告.md"
                ext_file = ext_dir / cn_name
                ext_file.write_text("# 能力评估\n支持 Canvas 与 Three.js\n", encoding="utf-8")
                encoded_uri = "file://" + urllib.parse.quote(str(ext_file))

                res = ws.import_local_file_paths([encoded_uri], group_id=gid)
                self.assertEqual(len(res["saved_items"]), 1)
                self.assertEqual(res["skipped"], [])
                item = res["saved_items"][0]
                self.assertEqual(item["name"], cn_name)
                self.assertEqual(item["rel_path"], f"attachments/{cn_name}")
                copied = ws_dir / "attachments" / cn_name
                self.assertTrue(copied.exists())
                self.assertEqual(copied.read_text(encoding="utf-8"), ext_file.read_text(encoding="utf-8"))

                # Privacy audit log recorded external folder read
                logs = db.list_privacy_access()
                self.assertTrue(any(l.get("sw_id") == "local-import" for l in logs))

                # 2. File already inside group's own workspace is reused directly without duplication
                in_ws_file = ws_dir / "已有草稿.md"
                in_ws_file.write_text("内部文档", encoding="utf-8")
                res_in = ws.import_local_file_paths([str(in_ws_file)], group_id=gid)
                self.assertEqual(len(res_in["saved_items"]), 1)
                self.assertEqual(res_in["saved_items"][0]["rel_path"], "已有草稿.md")
                self.assertTrue(res_in["saved_items"][0].get("reused_in_workspace"))
                self.assertFalse((ws_dir / "attachments" / "已有草稿.md").exists())

                # 3. Butler import saves under data_dir/butler_attachments/
                res_b = ws.import_local_file_paths([encoded_uri], group_id=None)
                self.assertEqual(len(res_b["saved_items"]), 1)
                self.assertTrue(res_b["saved_items"][0]["rel_path"].startswith("butler_attachments/"))
                self.assertTrue((data_dir / res_b["saved_items"][0]["rel_path"]).exists())

                # 4. Security guards: sensitive files, directory, and missing file are skipped cleanly
                env_file = ext_dir / ".env"
                env_file.write_text("SECRET=123\n", encoding="utf-8")
                pem_file = ext_dir / "server.pem"
                pem_file.write_text("PRIVATE KEY", encoding="utf-8")
                missing_file = ext_dir / "does-not-exist.md"

                res_guard = ws.import_local_file_paths(
                    [str(env_file), str(pem_file), str(ext_dir), str(missing_file)],
                    group_id=gid,
                )
                self.assertEqual(res_guard["saved_items"], [])
                codes = {s["code"] for s in res_guard["skipped"]}
                self.assertIn("sensitive_blocked", codes)
                self.assertIn("is_directory", codes)
                self.assertIn("not_found", codes)
            finally:
                db.close()

    def test_02_frontend_path_extractor_in_node(self):
        app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        start_marker = "  function isSingleLocalFilePathToken(rawLine) {"
        end_marker = "  function insertTextIntoTextarea("
        snippet = app_js[app_js.index(start_marker) : app_js.index(end_marker)]

        script = (
            r"""
const assert = require("node:assert/strict");
__SNIPPET__

// 1. Single percent-encoded file:// URI (from IDE drag or copy)
const uri = "file:///tmp/project/%E6%8A%96%E9%9F%B3%E5%B0%8F%E7%AB%99%E6%8A%A5%E5%91%8A.md";
const r1 = extractLocalFilePathsFromText(uri, { isUriList: false });
assert.equal(r1.allPaths, true);
assert.deepEqual(r1.paths, [uri]);
assert.equal(formatLocalPathShortName(uri), "抖音小站报告.md");

// 2. Multi-line text/uri-list with comment line
const r2 = extractLocalFilePathsFromText("# comment\nfile:///tmp/a.md\nfile:///tmp/b.png\n", { isUriList: true });
assert.equal(r2.allPaths, true);
assert.deepEqual(r2.paths, ["file:///tmp/a.md", "file:///tmp/b.png"]);

// 3. Standalone POSIX & home paths
const r3 = extractLocalFilePathsFromText("~/Desktop/demo.md");
assert.equal(r3.allPaths, true);
assert.deepEqual(r3.paths, ["~/Desktop/demo.md"]);

// 4. Mixed prose containing a local path -> allPaths: false, paths extracted for hint bar
const r4 = extractLocalFilePathsFromText("帮我读一下 /Users/demo/Desktop/demo.md 这份报告");
assert.equal(r4.allPaths, false);
assert.deepEqual(r4.paths, ["/Users/demo/Desktop/demo.md"]);

// 5. Web URLs, slash commands, and normal prose must NOT match
assert.deepEqual(extractLocalFilePathsFromText("https://example.com/a/b.md").paths, []);
assert.deepEqual(extractLocalFilePathsFromText("/help").paths, []);
assert.deepEqual(extractLocalFilePathsFromText("请帮我对比两个方案").paths, []);

console.log(JSON.stringify({ ok: true }));
"""
        ).replace("__SNIPPET__", snippet)

        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertTrue(json.loads(proc.stdout.strip().splitlines()[-1])["ok"])


if __name__ == "__main__":
    unittest.main()
