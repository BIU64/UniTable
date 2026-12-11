"""S18-v0.2 Dual-Protocol Direct Inference API Tests:
1. OpenAI-compatible SSE streaming + reasoning_content + multi-round native Function Calling + multi-turn memory + real usage/cached tokens
2. Anthropic Claude Messages SSE streaming + x-api-key / anthropic-version + cache_control ephemeral + extended thinking + tool_use/tool_result + base64 images + model probing
3. Group-isolated API member cross-group tool call blocked by PlatformToolGateway in-process
"""

from __future__ import annotations

import asyncio
import http.server
import json
import pathlib
import socketserver
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import V5AppServer  # noqa: E402
from unitable.harness import extract_unitable_actions_detailed  # noqa: E402
from unitable.integrations.api_runner import probe_api_models, resolve_api_format  # noqa: E402
from unitable.tool_gateway import PlatformScope  # noqa: E402


class _MockOpenAIServer:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.headers_seen: list[dict] = []
        self.mode = "butler_tool"  # or "group_cross_attack"

    def start(self) -> tuple[socketserver.TCPServer, int]:
        state = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path.endswith("/models"):
                    body = json.dumps({"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                clen = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(clen).decode("utf-8"))
                state.requests.append(body)
                state.headers_seen.append({k.lower(): v for k, v in self.headers.items()})

                msgs = body.get("messages") or []
                has_tool_reply = any(m.get("role") == "tool" for m in msgs)

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()

                def _sse(obj: dict | str) -> None:
                    line = f"data: {obj}\n\n" if isinstance(obj, str) else f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"
                    self.wfile.write(line.encode("utf-8"))
                    self.wfile.flush()

                if state.mode == "group_cross_attack":
                    if not has_tool_reply:
                        _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_atk", "type": "function", "function": {"name": "group_detail", "arguments": '{"group_ref": "绝密财务组"}'}}]}}]})
                        _sse("[DONE]")
                    else:
                        tool_msg = next(m["content"] for m in reversed(msgs) if m.get("role") == "tool")
                        _sse({"choices": [{"delta": {"content": f"收到反馈：{tool_msg}"}}]})
                        _sse({"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}})
                        _sse("[DONE]")
                    return

                if state.mode == "toolkit_emit_flow":
                    tool_msgs = [m for m in msgs if m.get("role") == "tool"]
                    last_user = str(([m for m in msgs if m.get("role") == "user"][-1]).get("content") or "")
                    if "选择卡片" in last_user:
                        if len(tool_msgs) == 0:
                            _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_spec", "type": "function", "function": {"name": "toolkit_spec", "arguments": '{"name": "choice_card"}'}}]}}]})
                            _sse("[DONE]")
                        elif len(tool_msgs) == 1:
                            emit_args = json.dumps(
                                {
                                    "payload": {
                                        "type": "choice_card",
                                        "title": "选择旅居时长",
                                        "options": [
                                            {"id": "A", "label": "短期 1-3 个月", "recommended": True},
                                            {"id": "B", "label": "长期半年以上"},
                                        ],
                                    }
                                },
                                ensure_ascii=False,
                            )
                            _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_emit_ui", "type": "function", "function": {"name": "toolkit_emit", "arguments": emit_args}}]}}]})
                            _sse("[DONE]")
                        else:
                            _sse({"choices": [{"delta": {"content": "请直接在下方卡片点选你的旅居时长。"}}]})
                            _sse({"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145}})
                            _sse("[DONE]")
                        return
                    if "建一个转PDF小组" in last_user:
                        if not tool_msgs:
                            emit_grp = json.dumps(
                                {
                                    "payload": {
                                        "type": "butler_group_card",
                                        "groupName": "报告转PDF",
                                        "goal": "把报告转换为中文排版正常的 PDF 文件",
                                        "recommendedMembers": [
                                            {
                                                "swId": "ds-v3",
                                                "model": "deepseek-chat",
                                                "effort": "low",
                                                "perm": "read",
                                                "isOwner": True,
                                                "roleKind": "owner",
                                                "workspaceMode": "shared",
                                                "roleTitle": "群主",
                                                "rolePrompt": "负责统筹转换与核对",
                                            }
                                        ],
                                    }
                                },
                                ensure_ascii=False,
                            )
                            _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_emit_grp", "type": "function", "function": {"name": "toolkit_emit", "arguments": emit_grp}}]}}]})
                            _sse("[DONE]")
                        else:
                            _sse({"choices": [{"delta": {"content": "请确认下面这张建组卡片即可开始。"}}]})
                            _sse({"choices": [], "usage": {"prompt_tokens": 110, "completion_tokens": 20, "total_tokens": 130}})
                            _sse("[DONE]")
                        return
                    _sse({"choices": [{"delta": {"content": "好的，看到报告转PDF小组已经建好了。"}}]})
                    _sse({"choices": [], "usage": {"prompt_tokens": 130, "completion_tokens": 20, "total_tokens": 150}})
                    _sse("[DONE]")
                    return

                if state.mode == "broken_card_json":
                    _sse({"choices": [{"delta": {"content": '确认下面卡片：\n```unitable-action\n{"type":"butler_group_card", INVALID_JSON\n```'}}]})
                    _sse({"choices": [], "usage": {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100}})
                    _sse("[DONE]")
                    return

                # Butler flow: Turn 1 calls search_groups, Turn 2 checks multi-turn memory
                user_turns = [m for m in msgs if m.get("role") == "user"]
                if len(user_turns) == 1 and not has_tool_reply:
                    _sse({"choices": [{"delta": {"reasoning_content": "先查一下已归档的固件记录。"}}]})
                    _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "search_groups", "arguments": '{"query":'}}]}}]})
                    _sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"固件"}'}}]}}]})
                    _sse("[DONE]")
                elif len(user_turns) == 1 and has_tool_reply:
                    tool_txt = next(m["content"] for m in reversed(msgs) if m.get("role") == "tool")
                    _sse({"choices": [{"delta": {"content": "已查到实时进度与归档记录："}}]})
                    _sse({"choices": [{"delta": {"content": f"{tool_txt[:80]}"}}]})
                    _sse({"choices": [], "usage": {"prompt_tokens": 240, "completion_tokens": 105, "total_tokens": 345, "prompt_tokens_details": {"cached_tokens": 120}}})
                    _sse("[DONE]")
                else:
                    _sse({"choices": [{"delta": {"content": "根据上一轮查到的记录，芯片型号是 X900。"}}]})
                    _sse({"choices": [], "usage": {"prompt_tokens": 300, "completion_tokens": 30, "total_tokens": 330, "prompt_cache_hit_tokens": 200}})
                    _sse("[DONE]")

            def log_message(self, fmt: str, *args: object) -> None:
                return

        class ReuseTCPServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True

        httpd = ReuseTCPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return httpd, port


class _MockAnthropicServer:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.headers_seen: list[dict] = []

    def start(self) -> tuple[socketserver.TCPServer, int]:
        state = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                state.headers_seen.append({k.lower(): v for k, v in self.headers.items()})
                if self.path.endswith("/models"):
                    if not self.headers.get("x-api-key") or not self.headers.get("anthropic-version"):
                        self.send_response(401)
                        self.end_headers()
                        return
                    body = json.dumps({"data": [{"id": "claude-sonnet-4-20250514"}, {"id": "claude-3-5-haiku-20241022"}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                clen = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(clen).decode("utf-8"))
                state.requests.append(body)
                state.headers_seen.append({k.lower(): v for k, v in self.headers.items()})

                msgs = body.get("messages") or []
                has_tool_res = any(
                    isinstance(m.get("content"), list) and any(b.get("type") == "tool_result" for b in m["content"])
                    for m in msgs
                )

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()

                def _ev(etype: str, obj: dict) -> None:
                    self.wfile.write(f"event: {etype}\ndata: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()

                if not has_tool_res:
                    _ev("message_start", {"type": "message_start", "message": {"usage": {"input_tokens": 180, "cache_read_input_tokens": 90}}})
                    _ev("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}})
                    _ev("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "通过原生 Claude 工具查询硬件品牌详情。"}})
                    _ev("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_01", "name": "group_detail", "input": {}}})
                    _ev("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"group_ref": "硬件品牌"}'}})
                    _ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 45}})
                    _ev("message_stop", {"type": "message_stop"})
                else:
                    tool_txt = ""
                    for m in reversed(msgs):
                        if isinstance(m.get("content"), list):
                            for b in m["content"]:
                                if b.get("type") == "tool_result":
                                    tool_txt = str(b.get("content") or "")
                    _ev("message_start", {"type": "message_start", "message": {"usage": {"input_tokens": 210, "cache_read_input_tokens": 160}}})
                    _ev("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
                    _ev("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": f"Claude 原生流式查群完成：{tool_txt[:400]}"}})
                    _ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 35}})
                    _ev("message_stop", {"type": "message_stop"})

            def log_message(self, fmt: str, *args: object) -> None:
                return

        class ReuseTCPServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True

        httpd = ReuseTCPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return httpd, port


class TestS18DualProtocolApi(unittest.TestCase):
    def test_01_openai_streaming_multi_turn_history_tool_calling_and_usage(self) -> None:
        mock = _MockOpenAIServer()
        httpd, port = mock.start()
        base_url = f"http://127.0.0.1:{port}/v1"

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    # Probe models & register OpenAI-compatible API
                    st_p, r_p = await app.route_api("POST", "/api/softwares/probe-models", {}, {"base_url": base_url, "api_key": "sk-oai-test", "api_format": "openai"})
                    self.assertEqual(st_p, 200)
                    self.assertEqual(r_p["models"], ["deepseek-chat", "deepseek-reasoner"])

                    st_add, _ = await app.route_api(
                        "POST",
                        "/api/softwares/manual",
                        {},
                        {"id": "oai-butler", "name": "DeepSeek API", "kind": "openai_api", "base_url": base_url, "api_format": "openai", "api_key": "sk-oai-test", "models": ["deepseek-reasoner"]},
                    )
                    self.assertEqual(st_add, 200)
                    app.db.set_setting("butler_sw_id", "oai-butler")
                    app.db.set_setting("butler_model", "deepseek-reasoner")

                    # Seed 1 active + 1 archived group
                    app.db.create_group({"name": "硬件品牌", "goal": "硬件产品线战略"})
                    g_arch = app.db.create_group({"name": "旧版固件调研", "goal": "芯片 X900 评估"})
                    app.db.update_group(g_arch["id"], {"archived": True, "consensus": ["芯片型号定为 X900。"]})

                    # Turn 1: triggers native Function Calling -> search_groups -> streams reply + thought + usage
                    m1 = await app.orch.send_butler_message("帮我查一下硬件品牌和旧版固件的情况")
                    self.assertIn("旧版固件调研", m1["text"])
                    self.assertIn("先查一下已归档的固件记录", m1.get("thought_text") or "")

                    # Verify Bearer auth, system prompt contains Tier-0 active group, and tools list attached
                    req1 = mock.requests[0]
                    self.assertEqual(mock.headers_seen[0].get("authorization"), "Bearer sk-oai-test")
                    self.assertEqual(req1["messages"][0]["role"], "system")
                    self.assertIn("硬件品牌", req1["messages"][0]["content"])
                    tool_names = {t["function"]["name"] for t in req1.get("tools") or []}
                    self.assertIn("search_groups", tool_names)
                    self.assertIn("group_detail", tool_names)

                    # Turn 2: verifies multi-turn conversation history is sent cleanly (no amnesia, no duplication!)
                    m2 = await app.orch.send_butler_message("刚才提到的芯片型号是什么？")
                    self.assertIn("X900", m2["text"])
                    req_t2 = mock.requests[-1]
                    user_msgs_t2 = [m for m in req_t2["messages"] if m.get("role") == "user"]
                    asst_msgs_t2 = [m for m in req_t2["messages"] if m.get("role") == "assistant"]
                    self.assertEqual(len(user_msgs_t2), 2)
                    self.assertGreaterEqual(len(asst_msgs_t2), 1)
                    self.assertIn("旧版固件调研", asst_msgs_t2[-1]["content"])
                    sw_usage = app.db.get_software("oai-butler")
                    assert sw_usage is not None
                    self.assertGreaterEqual(int(sw_usage.get("usage_tokens") or 0), 345)
                    self.assertGreaterEqual(int(sw_usage.get("cached_tokens") or 0), 320)
                finally:
                    await app.shutdown()
                    app.db.close()

        try:
            asyncio.run(_run())
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_02_anthropic_claude_streaming_cache_control_thinking_tools_images_and_models_probe(self) -> None:
        self.assertEqual(resolve_api_format("https://api.anthropic.com/v1", "auto"), "anthropic")
        self.assertEqual(resolve_api_format("https://relay.example.com/v1/messages", "auto"), "anthropic")
        self.assertEqual(resolve_api_format("https://api.deepseek.com/v1", "auto"), "openai")

        mock = _MockAnthropicServer()
        httpd, port = mock.start()
        base_url = f"http://127.0.0.1:{port}/v1"

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    # Probe models with Anthropic headers
                    probed = probe_api_models(base_url, api_key="sk-ant-test", api_format="anthropic")
                    self.assertEqual(probed, ["claude-sonnet-4-20250514", "claude-3-5-haiku-20241022"])

                    await app.route_api(
                        "POST",
                        "/api/softwares/manual",
                        {},
                        {"id": "ant-butler", "name": "Claude API", "kind": "openai_api", "base_url": base_url, "api_format": "anthropic", "api_key": "sk-ant-test", "models": ["claude-sonnet-4-20250514"]},
                    )
                    app.db.set_setting("butler_sw_id", "ant-butler")
                    app.db.set_setting("butler_model", "claude-sonnet-4-20250514")
                    app.db.set_setting("butler_effort", "high")

                    g = app.db.create_group({"name": "硬件品牌", "goal": "完成首款硬件定位书"})
                    app.db.update_group(g["id"], {"plan": [{"title": "定位初稿", "status": "doing"}]})

                    # Attach a tiny real PNG file to verify Anthropic base64 image block
                    att_dir = tmp_p / "data" / "attachments"
                    att_dir.mkdir(parents=True, exist_ok=True)
                    img_path = att_dir / "mock.png"
                    img_path.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

                    reply = await app.orch.send_butler_message("结合这张图帮我查硬件品牌群的规划详情", files=[{"name": "mock.png", "rel_path": "attachments/mock.png", "mime_type": "image/png"}])
                    self.assertIn("硬件品牌", reply["text"])
                    self.assertIn("定位初稿", reply["text"])
                    self.assertIn("通过原生 Claude 工具查询硬件品牌详情", reply.get("thought_text") or "")

                    # Inspect Anthropic wire payload: x-api-key, anthropic-version, cache_control, thinking, base64 image
                    req1 = mock.requests[0]
                    hdr1 = mock.headers_seen[-2]
                    self.assertEqual(hdr1.get("x-api-key"), "sk-ant-test")
                    self.assertEqual(hdr1.get("anthropic-version"), "2023-06-01")
                    self.assertEqual(req1["system"][0]["cache_control"], {"type": "ephemeral"})
                    self.assertEqual(req1["tools"][-1]["cache_control"], {"type": "ephemeral"})
                    self.assertEqual(req1["thinking"]["type"], "enabled")
                    first_user_blocks = req1["messages"][0]["content"]
                    self.assertIsInstance(first_user_blocks, list)
                    self.assertTrue(any(b.get("type") == "image" and b["source"]["type"] == "base64" for b in first_user_blocks))
                    ant_usage = app.db.get_software("ant-butler")
                    assert ant_usage is not None
                    self.assertGreaterEqual(int(ant_usage.get("usage_tokens") or 0), 470)
                    self.assertGreaterEqual(int(ant_usage.get("cached_tokens") or 0), 250)
                finally:
                    await app.shutdown()
                    app.db.close()

        try:
            asyncio.run(_run())
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_03_group_isolated_api_member_cross_group_tool_blocked(self) -> None:
        mock = _MockOpenAIServer()
        mock.mode = "group_cross_attack"
        httpd, port = mock.start()
        base_url = f"http://127.0.0.1:{port}/v1"

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    await app.route_api(
                        "POST",
                        "/api/softwares/manual",
                        {},
                        {"id": "api-worker", "name": "推理接口", "kind": "openai_api", "base_url": base_url, "api_format": "openai", "api_key": "sk-w", "models": ["deepseek-chat"]},
                    )
                    sw = app.db.get_software("api-worker")
                    assert sw is not None
                    g_a = app.db.create_group({"name": "公开研发组", "goal": "写接口"})
                    g_secret = app.db.create_group({"name": "绝密财务组", "goal": "薪资与毛利保密数据"})
                    app.db.add_message({"group_id": g_secret["id"], "sender_id": "m9", "sender_name": "财务", "kind": "text", "text": "机密毛利率 78%"})
                    m_a = app.db.add_member({"group_id": g_a["id"], "name": "分析员", "role_kind": "worker", "sw_id": "api-worker", "model": "deepseek-chat"})

                    res = await app.orch._execute_member_llm_call(
                        group=g_a,
                        member=m_a,
                        sw=sw,
                        prompt_text="请分析当前进度",
                        turn_type="worker",
                        msg_no_ref=1,
                    )
                    self.assertIn("权限拦截", res["text"])
                    self.assertNotIn("78%", res["text"])
                finally:
                    await app.shutdown()
                    app.db.close()

        try:
            asyncio.run(_run())
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_04_unified_toolkit_gateway_card_history_and_lenient_parse(self) -> None:
        # 1. Lenient JSON repair fixes trailing comma & raw newline inside unitable-action
        raw_with_slip = (
            '请确认：\n```unitable-action\n'
            '{\n'
            '  // 附带注释与尾逗号\n'
            '  "type": "butler_group_card",\n'
            '  "groupName": "测试组",\n'
            '  "goal": "第一行\n第二行",\n'
            '  "recommendedMembers": [{"swId": "ds-v3", "roleTitle": "群主",}],\n'
            '}\n```'
        )
        clean, parsed, errs = extract_unitable_actions_detailed(raw_with_slip)
        self.assertEqual(errs, [])
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["groupName"], "测试组")
        self.assertEqual(clean, "请确认：")

        mock = _MockOpenAIServer()
        mock.mode = "toolkit_emit_flow"
        httpd, port = mock.start()
        base_url = f"http://127.0.0.1:{port}/v1"

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_p = pathlib.Path(tmp)
                app = V5AppServer(data_dir=tmp_p / "data", auto_scan_on_boot=False)
                try:
                    # Unified gateway exposes toolkit_* and blocks cross-role emit
                    b_scope = PlatformScope(scope_kind="global_control", scope_id="butler", actor_role="butler", actor_name="全局管家")
                    w_scope = PlatformScope(scope_kind="group_isolated", scope_id="g1", group_id="g1", actor_role="worker", actor_name="成员A")
                    tool_names = {t["name"] for t in app.tool_gateway.list_tools_for_scope(b_scope)}
                    for req_name in ("toolkit_list", "toolkit_spec", "toolkit_assets", "toolkit_read_asset", "toolkit_emit"):
                        self.assertIn(req_name, tool_names)

                    lst = app.tool_gateway.call_tool(b_scope, "toolkit_list", {})
                    self.assertIn("choice_card", lst["text"])
                    assets = app.tool_gateway.call_tool(b_scope, "toolkit_assets", {})
                    self.assertIn("chk-", assets["text"])
                    with self.assertRaises(PermissionError):
                        app.tool_gateway.call_tool(
                            w_scope,
                            "toolkit_emit",
                            {"payload": {"type": "butler_group_card", "groupName": "越权组", "recommendedMembers": [{"swId": "x"}]}},
                        )

                    await app.route_api(
                        "POST",
                        "/api/softwares/manual",
                        {},
                        {"id": "ds-v3", "name": "DeepSeek API", "kind": "openai_api", "base_url": base_url, "api_format": "openai", "api_key": "sk-v3", "models": ["deepseek-chat"]},
                    )
                    app.db.set_setting("butler_sw_id", "ds-v3")
                    app.db.set_setting("butler_model", "deepseek-chat")

                    # 2. Butler uses unified toolkit_spec -> toolkit_emit to render choice_card
                    r_ui = await app.orch.send_butler_message("请用选择卡片问我旅居时长")
                    self.assertIsInstance(r_ui.get("card"), dict)
                    self.assertEqual(r_ui["card"]["card_kind"], "choice_card")
                    self.assertEqual(r_ui["card"]["title"], "选择旅居时长")

                    # 3. Butler uses toolkit_emit to propose group card; user confirms it -> created_group_id persisted
                    r_grp = await app.orch.send_butler_message("帮我建一个转PDF小组")
                    self.assertIsInstance(r_grp.get("card"), dict)
                    self.assertEqual(r_grp["card"]["card_kind"], "butler_group_card")
                    self.assertEqual(r_grp["card"]["group_name"], "报告转PDF")

                    created_grp = app.db.create_group({"name": "报告转PDF", "goal": "转PDF"})
                    confirmed_card = dict(r_grp["card"])
                    confirmed_card["status"] = "confirmed"
                    confirmed_card["created_group_id"] = created_grp["id"]
                    app.db.update_butler_message(r_grp["id"], {"card": confirmed_card})

                    # Next turn MUST include confirmed butler_group_card + created_group_id in history!
                    req_idx_before = len(mock.requests)
                    await app.orch.send_butler_message("接下来聊旅居城市")
                    next_req = mock.requests[req_idx_before]
                    hist_dump = json.dumps(next_req["messages"], ensure_ascii=False)
                    self.assertIn("新建协作组卡片：「报告转PDF」", hist_dump)
                    self.assertIn("用户已确认", hist_dump)
                    self.assertIn(created_grp["id"], hist_dump)

                    # 4. Truly broken unitable-action block NEVER silently vanishes: surfaces inline notice + diagnostic log!
                    mock.mode = "broken_card_json"
                    r_bad = await app.orch.send_butler_message("测试损坏卡片块")
                    self.assertIsNone(r_bad.get("card"))
                    self.assertIn("系统提示：本轮卡片内容格式解析未通过", r_bad["text"])
                    diags = app.db.list_diagnostics()
                    self.assertTrue(any("全局管家卡片块解析失败" in str(d.get("title") or "") for d in diags))
                finally:
                    await app.shutdown()
                    app.db.close()

        try:
            asyncio.run(_run())
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
