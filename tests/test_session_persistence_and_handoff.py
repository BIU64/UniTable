"""Regression tests for downstream session persistence, ACP load fallback,
agent-initiated session handoff, delta skills sync, and reusable aux sessions.
"""

from __future__ import annotations

import asyncio
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from unitable.db import UniTableDB
from unitable.harness import build_delivery_package
from unitable.integrations.core_runners import AcpSessionRunner
from unitable.integrations.registry import SoftwareRegistry
from unitable.orchestrator import V5Orchestrator
from unitable.toolkit import validate_action_payload
from unitable.workspace import WorkspaceManager


class TestSessionPersistenceAndHandoff(unittest.TestCase):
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
                "models": ["gemini-2.5-pro"],
                "default_model": "gemini-2.5-pro",
                "quota": {"supported": False},
            }
        )
        self.db.set_setting("butler_sw_id", "antigravity")
        self.db.set_setting("butler_model", "gemini-2.5-pro")
        self.ws_dir = self.tmp_dir / "proj"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        self.group = self.db.create_group(
            {
                "name": "会话持久测试组",
                "goal": "验证下游会话编号复用与主动切换",
                "folder_path": str(self.ws_dir),
                "dispatch_mode": "manual",
            }
        )
        self.owner = self.db.add_member(
            {
                "group_id": self.group["id"],
                "name": "群主",
                "sw_id": "antigravity",
                "model": "gemini-2.5-pro",
                "effort": "low",
                "perm": "exec",
                "is_owner": True,
                "role_kind": "owner",
                "role_title": "统筹与验收",
                "role_prompt": "负责分工",
            }
        )
        self.worker = self.db.add_member(
            {
                "group_id": self.group["id"],
                "name": "开发实现",
                "sw_id": "antigravity",
                "model": "gemini-2.5-pro",
                "effort": "low",
                "perm": "write",
                "is_owner": False,
                "role_kind": "worker",
                "role_title": "编写代码",
                "role_prompt": "负责实现",
            }
        )
        self.group = self.db.get_group(self.group["id"]) or self.group

    def tearDown(self) -> None:
        self.reg.close_all()
        self.db.close()
        self._tmp.cleanup()

    def test_01_immediate_session_id_persistence_prevents_duplicate_on_retry(self) -> None:
        """If turn 1 crashes/reconnects after creating a session, on_session_id persists it so retry reuses it."""
        seen_sids: list[str] = []
        created_count = 0

        class _FlakyRunner:
            cwd = ""

            async def run_turn(self, **kw):
                nonlocal created_count
                ext_sid = kw.get("ext_session_id") or ""
                seen_sids.append(ext_sid)
                if not ext_sid:
                    created_count += 1
                    ext_sid = f"sid-created-{created_count}"
                    if kw.get("on_session_id"):
                        kw["on_session_id"](ext_sid)
                if len(seen_sids) == 1:
                    raise RuntimeError("429 rate limit")
                return {
                    "ext_session_id": ext_sid,
                    "text": "重试成功并复用了同一个会话。",
                    "thought": "",
                    "tokens": 50,
                    "cached_tokens": 0,
                    "interrupted": False,
                    "timed_out": False,
                    "quota": None,
                }

            def inspect_liveness(self, _sid=""):
                return {"status": "healthy_waiting", "healthy": True, "recoverable": False, "summary": "ok"}

            def interrupt(self):
                return True

            def close(self):
                pass

        sw = self.db.get_software("antigravity")
        assert sw is not None
        self.orch.rate_limit_retry_delay_sec = 0.01
        with mock.patch.object(self.reg, "get_or_create_runner", return_value=_FlakyRunner()):
            res = asyncio.run(
                self.orch._execute_member_llm_call(
                    group=self.group,
                    member=self.worker,
                    sw=sw,
                    prompt_text="请开始第一轮任务",
                    turn_type="member_turn",
                    msg_no_ref=1,
                    effective_cwd=str(self.ws_dir),
                )
            )
        self.assertEqual(created_count, 1)
        self.assertEqual(seen_sids, ["", "sid-created-1"])
        self.assertEqual(res["ext_session_id"], "sid-created-1")
        fresh_w = self.db.get_member(self.worker["id"])
        assert fresh_w is not None
        self.assertEqual(fresh_w["ext_session_id"], "sid-created-1")

    def test_02_acp_runner_falls_back_from_session_resume_to_session_load(self) -> None:
        """When an ACP server rejects `session/resume` (Method not found) but advertises loadSession, fall back to `session/load`."""
        runner = AcpSessionRunner("custom-acp", ["/usr/bin/true"], str(self.ws_dir))
        runner._initialized = True
        runner._supports_load_session = True
        calls: list[tuple[str, dict]] = []
        persisted_sids: list[str] = []

        def _fake_ensure() -> None:
            runner._initialized = True

        def _fake_send(method: str, params=None) -> int:
            calls.append((method, dict(params or {})))
            rid = len(calls)
            if method == "session/prompt":
                runner._responses[rid] = {"result": {"stopReason": "end_turn"}}
            return rid

        def _fake_wait(rid: int, timeout: float = 20.0) -> dict:
            method, params = calls[rid - 1]
            if method == "session/resume":
                return {"error": {"code": -32601, "message": "Method not found: session/resume"}}
            if method == "session/load":
                return {"result": {"configOptions": []}}
            if method == "session/new":
                return {"result": {"sessionId": "should-not-be-created"}}
            return {"result": {}}

        runner.ensure_started = _fake_ensure  # type: ignore
        runner._send_req = _fake_send  # type: ignore
        runner._wait_resp = _fake_wait  # type: ignore
        runner._apply_session_configs = lambda *a, **kw: None  # type: ignore

        res = asyncio.run(
            runner._run_turn_locked(
                prompt_text="继续刚才的任务",
                ext_session_id="existing-sid-123",
                model="m1",
                effort="low",
                effective_perm="read",
                danger_patterns=[],
                on_session_id=persisted_sids.append,
                timeout=5.0,
            )
        )
        methods_called = [m for m, _ in calls]
        self.assertIn("session/resume", methods_called)
        self.assertIn("session/load", methods_called)
        self.assertNotIn("session/new", methods_called)
        self.assertEqual(res["ext_session_id"], "existing-sid-123")
        self.assertFalse(res["session_recreated"])
        self.assertEqual(persisted_sids, ["existing-sid-123"])

    def test_03_no_fixed_48k_forced_rollover_and_worker_self_initiated_handoff(self) -> None:
        """Platform must NOT auto-rollover after 48k chars; worker itself can emit `handoff_fresh_session` with `handoffNote`."""
        ok_v, err_v = validate_action_payload({"type": "handoff_fresh_session", "reason": "上下文较长", "handoffNote": "已完成第一步"})
        self.assertTrue(ok_v, err_v)

        # Pre-seed >60k chars of prior dialogs for worker in the same session
        for i in range(5):
            self.db.save_member_dialog(
                {
                    "group_id": self.group["id"],
                    "member_id": self.worker["id"],
                    "msg_no": i + 1,
                    "turn_type": "member_turn",
                    "prompt_payload": "A" * 7000,
                    "response_text": "B" * 7000,
                    "model_used": "gemini-2.5-pro",
                    "effort_used": "low",
                    "tokens_est": 2000,
                    "cached_tokens": 0,
                    "sync_manifest": [],
                }
            )
        self.db.update_member(self.worker["id"], {"ext_session_id": "sid-worker-long"})

        turn_replies = [
            "普通回复，不触发自动换会话。",
            (
                "本阶段已经做完，上下文也较长了，我主动切换一个干净新会话。\n"
                "```unitable-action\n"
                '{"type":"handoff_fresh_session","reason":"上下文接近上限，准备进入下一阶段","handoffNote":"已完成核心模块实现，下一步做回归测试。"}\n'
                "```"
            ),
        ]

        class _StaticRunner:
            cwd = ""

            async def run_turn(self, **kw):
                txt = turn_replies.pop(0)
                return {
                    "ext_session_id": kw.get("ext_session_id") or "sid-worker-long",
                    "text": txt,
                    "thought": "",
                    "tokens": 100,
                    "cached_tokens": 0,
                    "interrupted": False,
                    "timed_out": False,
                    "quota": None,
                }

            def inspect_liveness(self, _sid=""):
                return {"status": "healthy_waiting", "healthy": True, "recoverable": False, "summary": "ok"}

            def interrupt(self):
                return True

            def close(self):
                pass

        async def _run() -> None:
            with mock.patch.object(self.reg, "get_or_create_runner", return_value=_StaticRunner()):
                # Turn 1: exceeds 48k chars, but model did NOT request handoff -> session MUST remain intact!
                await self.orch._run_member_turn_pipeline(
                    group_id=self.group["id"],
                    member_id=self.worker["id"],
                    user_msg_ids=[],
                    direct_texts=["继续分析一下边界情况"],
                    quote_obj=None,
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=True,
                )
                await asyncio.sleep(0.05)
                w1 = self.db.get_member(self.worker["id"])
                assert w1 is not None
                self.assertEqual(w1["ext_session_id"], "sid-worker-long")
                self.assertEqual(len(w1.get("past_sessions") or []), 0)

                # Turn 2: worker itself emits `handoff_fresh_session` with `handoffNote` -> switches cleanly in 0 extra turns!
                await self.orch._run_member_turn_pipeline(
                    group_id=self.group["id"],
                    member_id=self.worker["id"],
                    user_msg_ids=[],
                    direct_texts=["收尾并准备下一阶段"],
                    quote_obj=None,
                    forwarded_msg_nos=[],
                    brief=None,
                    direct_from_user=True,
                )
                await asyncio.sleep(0.05)
                w2 = self.db.get_member(self.worker["id"])
                assert w2 is not None
                self.assertEqual(w2["ext_session_id"], "")
                self.assertEqual(len(w2.get("past_sessions") or []), 1)
                self.assertEqual(w2["past_sessions"][0]["session_id"], "sid-worker-long")
                self.assertIn("已完成核心模块实现", (w2.get("last_handoff") or {}).get("handoff_text", ""))

        asyncio.run(_run())

    def test_04_skills_catalog_uses_compact_delta_instead_of_full_redump(self) -> None:
        """When member permission changes slightly within the same session, only added/removed skills are sent."""
        skills = [
            {
                "id": f"sk-{i}",
                "name": f"skill-read-{i}",
                "title": f"只读技能 {i}",
                "description": f"用于日常只读检查与核对的第 {i} 号技能说明文本" * 2,
                "whenToUse": "需要核查时",
                "requires_permission": "read",
                "required_capabilities": ["text_only"],
                "disable_model_invocation": False,
                "model_invocable": True,
                "enabled": True,
            }
            for i in range(18)
        ] + [
            {
                "id": "sk-exec-new",
                "name": "skill-exec-only",
                "title": "命令验证技能",
                "description": "仅在拥有命令执行权限时可用的测试技能",
                "whenToUse": "运行命令检查时",
                "requires_permission": "exec",
                "required_capabilities": ["shell_exec"],
                "disable_model_invocation": False,
                "model_invocable": True,
                "enabled": True,
            }
        ]
        m = {**self.worker, "perm": "read", "ext_session_id": "sid-delta-1", "synced_context": {}}
        grp = {**self.group, "members": [self.owner, m]}

        pkg1 = build_delivery_package(
            group=grp,
            member=m,
            all_messages=[],
            direct_user_texts=["第一轮"],
            available_skills=skills,
            member_software={"id": "antigravity", "kind": "acp"},
        )
        first_chk_chars = next(x["chars"] for x in pkg1["sync_manifest"] if x["key"] == "member_checklists")
        self.assertGreater(first_chk_chars, 800)

        # Turn 2: unchanged -> 0 chars
        m2 = {**m, "synced_context": pkg1["new_synced_context"]}
        pkg2 = build_delivery_package(
            group=grp,
            member=m2,
            all_messages=[],
            direct_user_texts=["第二轮"],
            available_skills=skills,
            member_software={"id": "antigravity", "kind": "acp"},
        )
        second_chk = next(x for x in pkg2["sync_manifest"] if x["key"] == "member_checklists")
        self.assertEqual(second_chk["status"], "unchanged")
        self.assertEqual(second_chk["chars"], 0)

        # Turn 3: upgrade perm to exec -> adds 1 skill, MUST emit compact delta (much smaller than full dump!)
        m3 = {**m2, "perm": "exec"}
        pkg3 = build_delivery_package(
            group=grp,
            member=m3,
            all_messages=[],
            direct_user_texts=["第三轮"],
            available_skills=skills,
            member_software={"id": "antigravity", "kind": "acp"},
        )
        third_chk = next(x for x in pkg3["sync_manifest"] if x["key"] == "member_checklists")
        self.assertEqual(third_chk["status"], "updated")
        self.assertIn("skill-exec-only", pkg3["parts"]["layer_state"])
        self.assertNotIn("skill-read-0", pkg3["parts"]["layer_state"])
        self.assertLess(third_chk["chars"], first_chk_chars // 3)

    def test_05_aux_background_calls_and_butler_self_handoff_reuse_sessions(self) -> None:
        """Background butler prompts reuse one persistent aux session ID instead of spawning a new session every time."""
        seen_bg_sids: list[str] = []

        class _AuxRunner:
            cwd = ""

            async def run_turn(self, **kw):
                sid = kw.get("ext_session_id") or ""
                seen_bg_sids.append(sid)
                out_sid = sid or "aux-sid-1"
                if kw.get("on_session_id"):
                    kw["on_session_id"](out_sid)
                return {
                    "ext_session_id": out_sid,
                    "text": '{"decision":"skip"}',
                    "thought": "",
                    "tokens": 20,
                    "cached_tokens": 0,
                    "interrupted": False,
                    "timed_out": False,
                    "quota": None,
                }

            def inspect_liveness(self, _sid=""):
                return {"status": "healthy_waiting", "healthy": True, "recoverable": False, "summary": "ok"}

            def interrupt(self):
                return True

            def close(self):
                pass

        with mock.patch.object(self.reg, "get_or_create_runner", return_value=_AuxRunner()):
            r1 = asyncio.run(self.orch.run_butler_background_prompt(event_type="scheduled_digest", prompt="第一次检查"))
            r2 = asyncio.run(self.orch.run_butler_background_prompt(event_type="memory_dream", prompt="第二次检查"))
        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])
        self.assertEqual(seen_bg_sids, ["", "aux-sid-1"])

    def test_06_butler_self_handoff_carries_note_into_next_clean_session(self) -> None:
        """Global Butler can emit `handoff_fresh_session` to reset its own session and pass handoffNote to the next turn."""
        seen_prompts: list[str] = []
        seen_sids: list[str] = []
        replies = [
            (
                "当前管家上下文较长，我切一个干净新会话。\n"
                "```unitable-action\n"
                '{"type":"handoff_fresh_session","reason":"上下文偏长","handoffNote":"重点跟进抖音小站规划组的二期验收。"}\n'
                "```"
            ),
            "已在新会话中接续跟进。",
        ]

        class _ButlerRunner:
            cwd = ""

            async def run_turn(self, **kw):
                sid = kw.get("ext_session_id") or ""
                seen_sids.append(sid)
                seen_prompts.append(kw.get("prompt_text", ""))
                new_sid = sid or f"butler-sid-{len(seen_sids)}"
                if kw.get("on_session_id"):
                    kw["on_session_id"](new_sid)
                return {
                    "ext_session_id": new_sid,
                    "text": replies.pop(0),
                    "thought": "",
                    "tokens": 30,
                    "cached_tokens": 0,
                    "interrupted": False,
                    "timed_out": False,
                    "quota": None,
                }

            def inspect_liveness(self, _sid=""):
                return {"status": "healthy_waiting", "healthy": True, "recoverable": False, "summary": "ok"}

            def interrupt(self):
                return True

            def close(self):
                pass

        with mock.patch.object(self.reg, "get_or_create_runner", return_value=_ButlerRunner()):
            asyncio.run(self.orch.send_butler_message("帮我整理一下近期状态"))
            self.assertEqual(self.db.get_settings().get("butler_sid_antigravity"), "")
            asyncio.run(self.orch.send_butler_message("继续刚才的话题"))

        self.assertEqual(seen_sids, ["", ""])
        self.assertIn("重点跟进抖音小站规划组的二期验收", seen_prompts[1])
        self.assertEqual(self.db.get_settings().get("butler_handoff_antigravity"), "")


if __name__ == "__main__":
    unittest.main()
