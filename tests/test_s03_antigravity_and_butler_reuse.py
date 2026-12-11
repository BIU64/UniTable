from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from unitable.db import UniTableDB
from unitable.integrations.core_runners import AcpSessionRunner, _probe_runner_liveness
from unitable.integrations.registry import SoftwareRegistry
from unitable.orchestrator import V5Orchestrator
from unitable.workspace import WorkspaceManager


class _DummyProc:
    def __init__(self, pid: int = 424242, rc: int | None = None):
        self.pid = pid
        self.returncode = rc

    def poll(self):
        return self.returncode


class TestS03AntigravityAndButlerReuse(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = pathlib.Path(self._tmp.name)
        self.db = UniTableDB(self.tmp_dir / "data")
        self.ws = WorkspaceManager(self.db)
        self.reg = SoftwareRegistry(self.db)
        self.orch = V5Orchestrator(self.db, self.reg, self.ws)
        self.events: list[dict] = []
        self.orch.set_broadcaster(lambda ev: self.events.append(ev))
        self.db.upsert_software(
            {
                "id": "antigravity",
                "name": "Antigravity",
                "kind": "acp",
                "binary_path": "/usr/bin/true",
                "status": "connected",
                "status_detail": "已连接",
                "models": ["gemini-4-carbon-medium", "gemini-3.8-flash"],
                "default_model": "gemini-4-carbon-medium",
                "quota": {"supported": False},
            }
        )
        self.db.set_setting("butler_sw_id", "antigravity")
        self.db.set_setting("butler_model", "gemini-4-carbon-medium")

    def tearDown(self) -> None:
        self.reg.close_all()
        self.db.close()
        self._tmp.cleanup()

    def test_01_docs_physical_isolation_s03_v12(self) -> None:
        docs_dir = ROOT / "docs"
        # Public UniTable release keeps only pure-English public docs
        for name in ("QUICKSTART.md", "ARCHITECTURE.md", "TROUBLESHOOTING.md"):
            self.assertTrue((docs_dir / name).exists(), f"Missing public doc: docs/{name}")
        for excluded in ("v5.0", "QUICKSTART_zh.md", "PROMPT-REFERENCE.md"):
            self.assertFalse((docs_dir / excluded).exists(), f"Excluded internal/Chinese doc must not exist: docs/{excluded}")

    def test_02_antigravity_runner_uses_http11_and_disable_telemetry(self) -> None:
        sw = self.db.get_software("antigravity")
        assert sw is not None
        runner = self.reg.get_or_create_runner("butler:antigravity", sw, str(self.tmp_dir / "ws"))
        self.assertIsInstance(runner, AcpSessionRunner)
        self.assertIn("--disable-telemetry", runner.cmd)
        self.assertIn("http2client=0", runner.extra_env.get("GODEBUG", ""))

    def test_03_acp_config_cache_avoids_redundant_rpc_spam(self) -> None:
        r = AcpSessionRunner("antigravity", ["/usr/bin/true"], str(self.tmp_dir))
        r._config_options = [
            {"id": "model", "options": [{"value": "gemini-4-carbon", "name": "Gemini 4 Carbon"}]},
            {"id": "thought_level", "options": [{"value": "medium", "name": "Medium"}]},
            {"id": "mode", "options": [{"value": "plan", "name": "Plan"}]},
        ]
        sent: list[tuple[str, dict]] = []
        r._send_req = lambda method, params=None: (sent.append((method, params or {})), len(sent))[1]  # type: ignore
        r._wait_resp = lambda rid, timeout=10.0: {"result": {}}  # type: ignore

        r._apply_session_configs("sid-1", "gemini-4-carbon-medium", "medium", "read")
        first_count = len(sent)
        self.assertEqual(first_count, 3)

        # Second call with identical config should skip all 3 RPCs
        r._apply_session_configs("sid-1", "gemini-4-carbon-medium", "medium", "read")
        self.assertEqual(len(sent), first_count)

        # Changing effort/model triggers re-apply
        r._apply_session_configs("sid-1", "gemini-4-carbon-high", "high", "read")
        self.assertGreater(len(sent), first_count)

    def test_04_liveness_probe_fixes_helper_false_positive_and_tun_blackhole(self) -> None:
        fake_home = self.tmp_dir / "home"
        sid = "test-sid-blackhole"
        tr_dir = fake_home / ".gemini" / "antigravity-cli" / "brain" / sid / ".system_generated" / "logs"
        tr_dir.mkdir(parents=True, exist_ok=True)
        tr_file = tr_dir / "transcript.jsonl"

        # Case A: Antigravity Helper sleeping + ESTABLISHED TUN socket + SYSTEM_MESSAGE stalled 45s -> MUST detect unhealthy!
        tr_file.write_text(
            json.dumps({"type": "USER_INPUT", "status": "DONE"}) + "\n"
            + json.dumps({"type": "SYSTEM_MESSAGE", "status": "DONE"}) + "\n",
            encoding="utf-8",
        )
        old_ts = time.time() - 48.0
        os.utime(tr_file, (old_ts, old_ts))

        fake_ps = mock.Mock(
            stdout=(
                "424242 1 0.0 Ss /Users/demo/.gemini/bin/agy\n"
                "424243 424242 0.0 S /Applications/Antigravity.app/Contents/Frameworks/Antigravity Helper.app/Contents/MacOS/Antigravity Helper\n"
            )
        )
        fake_lsof = mock.Mock(stdout="agy 424242 demo 14u IPv4 0x1 0t0 TCP 198.18.0.0:63804->198.18.0.67:443 (ESTABLISHED)\n")

        def _fake_run(cmd, **_kw):
            if cmd[0] == "ps":
                return fake_ps
            return fake_lsof

        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}), \
             mock.patch("unitable.integrations.core_runners.subprocess.run", side_effect=_fake_run), \
             mock.patch("unitable.integrations.core_runners.os.path.exists", return_value=True):
            res = _probe_runner_liveness(_DummyProc(424242), "antigravity", sid, [])
        self.assertFalse(res["healthy"])
        self.assertTrue(res["recoverable"])
        self.assertEqual(res["status"], "stalled_waiting_upstream")

        # Case B: acp-server log stuck at `Run: attempt 1 failed ... retrying in 4s` for 20s -> MUST detect upstream_retry_stalled!
        log_dir = fake_home / ".gemini" / "antigravity-cli" / "log"
        log_dir.mkdir(parents=True, exist_ok=True)
        acp_log = log_dir / "acp-server-20261124_215100-424242.log"
        acp_log.write_text(
            'I1124 21:51:40.387293 5845 run.go:308] Run: attempt 1 failed (request failed: Post "https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse": EOF), retrying in 4s\n',
            encoding="utf-8",
        )
        old_log_ts = time.time() - 22.0
        os.utime(acp_log, (old_log_ts, old_log_ts))

        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}), \
             mock.patch("unitable.integrations.core_runners.subprocess.run", side_effect=_fake_run), \
             mock.patch("unitable.integrations.core_runners.os.path.exists", return_value=True):
            res2 = _probe_runner_liveness(_DummyProc(424242), "antigravity", sid, [])
        self.assertFalse(res2["healthy"])
        self.assertTrue(res2["recoverable"])
        self.assertEqual(res2["status"], "upstream_retry_stalled")

    def test_05_butler_streams_progress_thought_and_handles_timeout_honestly(self) -> None:
        class _FakeRunner:
            cwd = ""
            def __init__(self, reply_text: str = "", thought_text: str = "", timed_out: bool = False):
                self._reply = reply_text
                self._thought = thought_text
                self._timed_out = timed_out
            async def run_turn(self, **kw):
                if kw.get("on_activity"):
                    kw["on_activity"]({"kind": "start", "label": "已连通模型，正在读取上下文并分析任务…", "short": "分析任务…"})
                if self._thought and kw.get("on_thought"):
                    kw["on_thought"](self._thought)
                if self._reply and kw.get("on_delta"):
                    kw["on_delta"](self._reply)
                return {
                    "ext_session_id": "sid-butler-1",
                    "text": self._reply,
                    "thought": self._thought,
                    "tokens": 88,
                    "cached_tokens": 0,
                    "interrupted": False,
                    "timed_out": self._timed_out,
                    "quota": None,
                }
            def inspect_liveness(self, _sid=""):
                return {"status": "healthy_waiting", "healthy": True, "recoverable": False, "summary": "运行中"}
            def interrupt(self): return True
            def close(self): pass

        # 5a. Normal turn emits butler_progress, butler_thought, butler_stream and persists thought_text + closed exec_meta
        r_ok = _FakeRunner(reply_text="这是管家的正常答复。", thought_text="先确认本机连接状态。")
        with mock.patch.object(self.reg, "get_or_create_runner", return_value=r_ok):
            msg = asyncio.run(self.orch.send_butler_message("你好"))
        self.assertEqual(msg["text"], "这是管家的正常答复。")
        self.assertEqual(msg["thought_text"], "先确认本机连接状态。")
        self.assertFalse(msg["interrupted"])
        self.assertFalse(msg["exec_meta"].get("active"))
        self.assertGreaterEqual(len(msg["exec_meta"].get("steps") or []), 2)
        ev_types = {e["type"] for e in self.events}
        self.assertIn("butler_progress", ev_types)
        self.assertIn("butler_thought", ev_types)
        self.assertIn("butler_stream", ev_types)

        # 5b. Timed-out empty turn MUST NOT show fake card text ("已为你整理好建议，请确认下方卡片：")
        r_to = _FakeRunner(reply_text="", thought_text="", timed_out=True)
        with mock.patch.object(self.reg, "get_or_create_runner", return_value=r_to):
            msg_to = asyncio.run(self.orch.send_butler_message("超时测试"))
        self.assertTrue(msg_to["interrupted"])
        self.assertNotIn("请确认下方卡片", msg_to["text"])
        self.assertIn("超时", msg_to["text"])

    def test_06_butler_queue_reorder_edit_remove_and_fifo_drain(self) -> None:
        gate = asyncio.Event()
        seen_prompts: list[str] = []

        class _SlowRunner:
            cwd = ""
            async def run_turn(self, **kw):
                pt = kw.get("prompt_text", "")
                seen_prompts.append(pt)
                if len(seen_prompts) == 1:
                    await gate.wait()
                return {
                    "ext_session_id": "sid-q",
                    "text": f"收到第 {len(seen_prompts)} 条",
                    "thought": "",
                    "tokens": 30,
                    "cached_tokens": 0,
                    "interrupted": False,
                    "timed_out": False,
                    "quota": None,
                }
            def inspect_liveness(self, _sid=""):
                return {"status": "healthy_waiting", "healthy": True, "recoverable": False, "summary": "运行中"}
            def interrupt(self): return True
            def close(self): pass

        async def _scenario():
            with mock.patch.object(self.reg, "get_or_create_runner", return_value=_SlowRunner()):
                r1 = await self.orch.submit_butler_message("第一条消息", wait_completion=False)
                self.assertFalse(r1["queued"])
                self.assertTrue(r1["running"])

                # While busy, messages 2 & 3 enter butler_queue (NOT extra "正在思考…" bubbles!)
                r2 = await self.orch.submit_butler_message("第二条排队", wait_completion=False)
                r3 = await self.orch.submit_butler_message("第三条排队", wait_completion=False)
                self.assertTrue(r2["queued"])
                self.assertTrue(r3["queued"])
                q = self.db.get_butler_queue()
                self.assertEqual(len(q), 2)
                id2, id3 = q[0]["id"], q[1]["id"]

                # Reorder (#3 before #2) and edit #3
                self.orch.reorder_butler_queue([id3, id2])
                self.orch.edit_butler_queue_item(id3, "第三条已改字")
                q_after = self.db.get_butler_queue()
                self.assertEqual([x["id"] for x in q_after], [id3, id2])
                self.assertEqual(q_after[0]["text"], "第三条已改字")

                # Release turn 1 -> FIFO drains #3 then #2 automatically
                gate.set()
                for _ in range(80):
                    await asyncio.sleep(0.03)
                    if not self.orch.is_butler_running() and len(self.db.get_butler_queue()) == 0:
                        break
                self.assertEqual(len(seen_prompts), 3)
                self.assertIn("第三条已改字", seen_prompts[1])
                self.assertIn("第二条排队", seen_prompts[2])

        asyncio.run(_scenario())

    def test_07_butler_orphan_boot_recovery_and_frontend_reuse(self) -> None:
        stuck = self.db.add_butler_message(
            {
                "sender": "butler",
                "sw_id": "antigravity",
                "model_label": "Antigravity · gemini-4-carbon-medium",
                "text": "正在思考…",
                "exec_meta": {"active": True, "phase": "等待响应…"},
            }
        )
        self.db.recover_orphaned_runtime_state()
        healed = self.db.get_butler_message(stuck["id"])
        assert healed is not None
        self.assertFalse(healed["exec_meta"].get("active"))
        self.assertTrue(healed["interrupted"])
        self.assertIn("重启中断", healed["text"])

        html = (ROOT / "web" / "index.html").read_text("utf-8")
        app_js = (ROOT / "web" / "app.js").read_text("utf-8")
        self.assertIn('id="butler-queue-dock"', html)
        self.assertIn('id="btn-butler-queue-send"', html)
        self.assertIn('id="btn-butler-interrupt-send"', html)
        for token in (
            "function buildLiveExecBoxNode(",
            "function buildProcessStripNode(",
            "function buildInterruptedRetryBarNode(",
            "function patchThoughtFoldInDom(",
            "function renderQueueDockShared(",
            'case "butler_thought":',
            'case "butler_progress":',
            'case "butler_queue_updated":',
        ):
            self.assertIn(token, app_js)


if __name__ == "__main__":
    unittest.main()
