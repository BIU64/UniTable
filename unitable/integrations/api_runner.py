"""Dual-Protocol Streaming Inference API Runner (OpenAI Chat Completions + Claude Anthropic Messages) (`S18-v0.2`).

Pure Python standard-library implementation supporting:
- Both OpenAI-compatible (`/chat/completions`) and Anthropic Claude (`/messages`) wire formats
- True SSE line-by-line streaming with immediate socket abort on user stop
- Reasoning / thinking stream separation (`reasoning_content` / `reasoning` / Anthropic `thinking` blocks)
- Multi-turn conversation history with cache-friendly system prompts (Anthropic `cache_control: ephemeral`)
- Native multi-round tool calling directly backed by `PlatformToolGateway` in-process (zero subprocesses)
- Multimodal base64 image attachments and real input/output/cached Token usage accounting
"""

from __future__ import annotations

import asyncio
import http.client
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable


ANTHROPIC_VERSION = "2023-06-01"
_TRANSIENT_HTTP_CODES = {500, 502, 503, 504, 529}


def _is_transient_network_exc(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in _TRANSIENT_HTTP_CODES
    return isinstance(
        exc,
        (
            urllib.error.URLError,
            TimeoutError,
            ConnectionResetError,
            ConnectionAbortedError,
            BrokenPipeError,
            http.client.RemoteDisconnected,
            http.client.IncompleteRead,
        ),
    )


def _retry_backoff_seconds(attempt: int) -> float:
    if "unittest" in sys.modules:
        return 0.02
    return min(4.0, float(2 ** max(0, attempt - 1)))


def resolve_api_format(base_url: str, explicit_format: str = "auto") -> str:
    """Resolve wire protocol (`openai` or `anthropic`) from explicit setting or URL pattern."""
    exp = (explicit_format or "").strip().lower()
    if exp in ("anthropic", "claude"):
        return "anthropic"
    if exp in ("openai", "openai_compat"):
        return "openai"
    raw = (base_url or "").strip().lower()
    parsed = urllib.parse.urlsplit(raw)
    if "anthropic.com" in parsed.netloc or parsed.path.rstrip("/").endswith("/messages"):
        return "anthropic"
    return "openai"


def _normalize_endpoint_url(base_url: str, api_format: str) -> str:
    clean = (base_url or "").strip().rstrip("/")
    if not clean:
        raise ValueError("接口 Base URL 不能为空。")
    if api_format == "anthropic":
        if clean.endswith("/messages"):
            return clean
        if clean.endswith("/v1"):
            return f"{clean}/messages"
        parsed = urllib.parse.urlsplit(clean)
        if not parsed.path or parsed.path == "/":
            return f"{clean}/v1/messages"
        return f"{clean}/messages"
    if clean.endswith("/chat/completions"):
        return clean
    return f"{clean}/chat/completions"


def _normalize_models_url(base_url: str, api_format: str) -> str:
    clean = (base_url or "").strip().rstrip("/")
    if not clean:
        return ""
    for suffix in ("/chat/completions", "/messages"):
        if clean.endswith(suffix):
            clean = clean[: -len(suffix)]
    if clean.endswith("/models"):
        return clean
    if api_format == "anthropic":
        parsed = urllib.parse.urlsplit(clean)
        if not parsed.path or parsed.path == "/":
            return f"{clean}/v1/models"
    return f"{clean}/models"


def probe_api_models(
    base_url: str,
    api_key: str = "",
    api_format: str = "auto",
    timeout: float = 4.5,
) -> list[str]:
    """Query `GET {base_url}/models` for either OpenAI-compatible or Anthropic Claude APIs."""
    fmt = resolve_api_format(base_url, api_format)
    models_url = _normalize_models_url(base_url, fmt)
    if not models_url:
        return []
    headers = {"Accept": "application/json", "User-Agent": "UniTable/5.0"}
    key_clean = (api_key or "").strip()
    if fmt == "anthropic":
        headers["anthropic-version"] = ANTHROPIC_VERSION
        if key_clean:
            headers["x-api-key"] = key_clean
    elif key_clean:
        headers["Authorization"] = f"Bearer {key_clean}"
    req = urllib.request.Request(models_url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    items = payload.get("data") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
    if not isinstance(items, list) and isinstance(payload, dict):
        items = payload.get("models") or []
    out: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            mid = str(item.get("id") or item.get("name") or "").strip()
            if mid and mid not in out:
                out.append(mid)
        elif isinstance(item, str) and item.strip() and item.strip() not in out:
            out.append(item.strip())
    return out


def _build_openai_user_content(text: str, image_attachments: list[dict[str, str]] | None) -> Any:
    imgs = [im for im in (image_attachments or []) if isinstance(im, dict) and (im.get("b64") or im.get("data_b64"))]
    if not imgs:
        return text
    parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for im in imgs[:6]:
        b64 = str(im.get("b64") or im.get("data_b64") or "").strip()
        mime = str(im.get("mime_type") or "image/png").strip()
        parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    return parts


def _build_anthropic_user_content(text: str, image_attachments: list[dict[str, str]] | None) -> Any:
    imgs = [im for im in (image_attachments or []) if isinstance(im, dict) and (im.get("b64") or im.get("data_b64"))]
    if not imgs:
        return text
    blocks: list[dict[str, Any]] = []
    for im in imgs[:6]:
        b64 = str(im.get("b64") or im.get("data_b64") or "").strip()
        mime = str(im.get("mime_type") or "image/png").strip()
        if mime not in ("image/jpeg", "image/png", "image/gif", "image/webp"):
            mime = "image/png"
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
    blocks.append({"type": "text", "text": text})
    return blocks


def _normalize_history_for_anthropic(history: list[dict[str, Any]], current_content: Any) -> list[dict[str, Any]]:
    """Ensure strictly alternating user/assistant messages starting with user (Anthropic requirement)."""
    out: list[dict[str, Any]] = []
    for msg in history or []:
        role = "assistant" if msg.get("role") == "assistant" else "user"
        txt = str(msg.get("content") or "").strip()
        if not txt:
            continue
        if not out and role != "user":
            continue
        if out and out[-1]["role"] == role:
            prev = out[-1]["content"]
            if isinstance(prev, str):
                out[-1]["content"] = f"{prev}\n\n{txt}"
            elif isinstance(prev, list):
                prev.append({"type": "text", "text": txt})
        else:
            out.append({"role": role, "content": txt})

    if out and out[-1]["role"] == "user":
        prev = out[-1]["content"]
        if isinstance(prev, str) and isinstance(current_content, str):
            out[-1]["content"] = f"{prev}\n\n{current_content}"
        else:
            blocks = [{"type": "text", "text": prev}] if isinstance(prev, str) else list(prev)
            if isinstance(current_content, str):
                blocks.append({"type": "text", "text": current_content})
            else:
                blocks.extend(current_content)
            out[-1]["content"] = blocks
    else:
        out.append({"role": "user", "content": current_content})
    return out


def _supports_anthropic_thinking(model_id: str) -> bool:
    low = (model_id or "").lower()
    return any(k in low for k in ("claude-3-7", "claude-3.7", "claude-4", "sonnet-4", "opus-4", "haiku-4"))


def _read_http_error(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        raw = ""
    if raw:
        try:
            obj = json.loads(raw)
            err = obj.get("error")
            if isinstance(err, dict) and err.get("message"):
                return f"HTTP {exc.code}: {err['message']}"
            if isinstance(err, str):
                return f"HTTP {exc.code}: {err}"
        except Exception:
            pass
        return f"HTTP {exc.code}: {raw[:260]}"
    return f"HTTP {exc.code}: {exc.reason}"


class InferenceApiRunner:
    """Thread-safe streaming runner with active-socket abort and native multi-round tool calling."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active_resps: dict[str, Any] = {}
        self._aborted_keys: set[str] = set()

    def _register_resp(self, key: str, resp: Any) -> None:
        with self._lock:
            self._active_resps[key] = resp

    def _clear_resp(self, key: str) -> None:
        with self._lock:
            self._active_resps.pop(key, None)

    def interrupt(self, runner_key: str) -> bool:
        with self._lock:
            self._aborted_keys.add(runner_key)
            resp = self._active_resps.pop(runner_key, None)
        if resp is None:
            return False
        try:
            fp = getattr(resp, "fp", None)
            raw = getattr(fp, "raw", None)
            sock = getattr(raw, "_sock", None)
            if sock is not None:
                try:
                    sock.shutdown(2)
                except Exception:
                    pass
                try:
                    sock.close()
                except Exception:
                    pass
            resp.close()
        except Exception:
            pass
        return True

    def _is_aborted(self, runner_key: str, is_interrupted: Callable[[], bool] | None) -> bool:
        with self._lock:
            if runner_key in self._aborted_keys:
                return True
        return bool(is_interrupted and is_interrupted())

    async def run_turn(
        self,
        *,
        runner_key: str,
        sw: dict[str, Any],
        prompt_text: str,
        model: str,
        effort: str = "low",
        system_prompt: str = "",
        history_messages: list[dict[str, Any]] | None = None,
        image_attachments: list[dict[str, str]] | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_thought: Callable[[str], None] | None = None,
        on_tool_step: Callable[[str], None] | None = None,
        is_interrupted: Callable[[], bool] | None = None,
        timeout: float = 120.0,
        max_tool_rounds: int = 6,
    ) -> dict[str, Any]:
        with self._lock:
            self._aborted_keys.discard(runner_key)

        extra = sw.get("extra") or {}
        base_url = str(extra.get("base_url") or "").strip()
        api_key = str(extra.get("api_key") or "").strip()
        api_format = resolve_api_format(base_url, str(extra.get("api_format") or "auto"))
        use_model = (model or sw.get("default_model") or "gpt-4o-mini").strip()

        loop = asyncio.get_running_loop()

        def _emit_delta(chunk: str) -> None:
            if on_delta and chunk:
                loop.call_soon_threadsafe(on_delta, chunk)

        def _emit_thought(chunk: str) -> None:
            if on_thought and chunk:
                loop.call_soon_threadsafe(on_thought, chunk)

        def _emit_tool(label: str) -> None:
            if on_tool_step and label:
                loop.call_soon_threadsafe(on_tool_step, label)

        def _run_sync() -> dict[str, Any]:
            if api_format == "anthropic":
                return self._run_anthropic_loop(
                    runner_key=runner_key,
                    base_url=base_url,
                    api_key=api_key,
                    model=use_model,
                    effort=effort,
                    system_prompt=system_prompt,
                    history_messages=history_messages or [],
                    prompt_text=prompt_text,
                    image_attachments=image_attachments,
                    tools=tools or [],
                    tool_executor=tool_executor,
                    emit_delta=_emit_delta,
                    emit_thought=_emit_thought,
                    emit_tool=_emit_tool,
                    is_interrupted=is_interrupted,
                    timeout=timeout,
                    max_tool_rounds=max_tool_rounds,
                )
            return self._run_openai_loop(
                runner_key=runner_key,
                base_url=base_url,
                api_key=api_key,
                model=use_model,
                system_prompt=system_prompt,
                history_messages=history_messages or [],
                prompt_text=prompt_text,
                image_attachments=image_attachments,
                tools=tools or [],
                tool_executor=tool_executor,
                emit_delta=_emit_delta,
                emit_thought=_emit_thought,
                emit_tool=_emit_tool,
                is_interrupted=is_interrupted,
                timeout=timeout,
                max_tool_rounds=max_tool_rounds,
            )

        return await loop.run_in_executor(None, _run_sync)

    # -------------------- OpenAI Chat Completions Streaming + Tool Loop --------------------
    def _run_openai_loop(
        self,
        *,
        runner_key: str,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        history_messages: list[dict[str, Any]],
        prompt_text: str,
        image_attachments: list[dict[str, str]] | None,
        tools: list[dict[str, Any]],
        tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None,
        emit_delta: Callable[[str], None],
        emit_thought: Callable[[str], None],
        emit_tool: Callable[[str], None],
        is_interrupted: Callable[[], bool] | None,
        timeout: float,
        max_tool_rounds: int,
    ) -> dict[str, Any]:
        url = _normalize_endpoint_url(base_url, "openai")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json",
            "User-Agent": "UniTable/5.0",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        messages: list[dict[str, Any]] = []
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        for hm in history_messages:
            role = "assistant" if hm.get("role") == "assistant" else "user"
            txt = str(hm.get("content") or "").strip()
            if txt:
                messages.append({"role": role, "content": txt})
        messages.append({"role": "user", "content": _build_openai_user_content(prompt_text, image_attachments)})

        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
                },
            }
            for t in tools
            if isinstance(t, dict) and t.get("name")
        ]

        all_text_parts: list[str] = []
        all_thought_parts: list[str] = []
        emitted_actions: list[dict[str, Any]] = []
        total_tokens = 0
        cached_tokens = 0
        latest_quota: dict[str, Any] | None = None
        interrupted = False
        include_stream_usage = True
        allow_tools = True

        for _round in range(max(1, max_tool_rounds)):
            if self._is_aborted(runner_key, is_interrupted):
                interrupted = True
                break

            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
            }
            if include_stream_usage:
                payload["stream_options"] = {"include_usage": True}
            if allow_tools and oai_tools and tool_executor:
                payload["tools"] = oai_tools

            round_res: dict[str, Any] | None = None
            max_attempts = 3
            attempt = 0
            while True:
                attempt += 1
                emitted_in_attempt = False

                def _tracked_delta(ch: str) -> None:
                    nonlocal emitted_in_attempt
                    emitted_in_attempt = True
                    emit_delta(ch)

                def _tracked_thought(ch: str) -> None:
                    nonlocal emitted_in_attempt
                    emitted_in_attempt = True
                    emit_thought(ch)

                try:
                    round_res = self._stream_openai_once(
                        runner_key=runner_key,
                        url=url,
                        headers=headers,
                        payload=payload,
                        emit_delta=_tracked_delta,
                        emit_thought=_tracked_thought,
                        is_interrupted=is_interrupted,
                        timeout=timeout,
                    )
                    break
                except urllib.error.HTTPError as exc:
                    err_msg = _read_http_error(exc)
                    err_low = err_msg.lower()
                    if exc.code == 400 and include_stream_usage and "stream_options" in err_low:
                        include_stream_usage = False
                        payload.pop("stream_options", None)
                        attempt -= 1
                        continue
                    if (
                        exc.code == 400
                        and allow_tools
                        and "tools" in payload
                        and any(k in err_low for k in ("tool", "function", "not support", "unsupported", "unrecognized"))
                    ):
                        allow_tools = False
                        payload.pop("tools", None)
                        attempt -= 1
                        continue
                    if (
                        exc.code in _TRANSIENT_HTTP_CODES
                        and not emitted_in_attempt
                        and attempt < max_attempts
                        and not self._is_aborted(runner_key, is_interrupted)
                    ):
                        time.sleep(_retry_backoff_seconds(attempt))
                        continue
                    raise RuntimeError(err_msg) from exc
                except Exception as exc:
                    if self._is_aborted(runner_key, is_interrupted):
                        interrupted = True
                        round_res = {"text": "", "thought": "", "tool_calls": [], "tokens": 0, "cached_tokens": 0, "interrupted": True}
                        break
                    if _is_transient_network_exc(exc) and not emitted_in_attempt and attempt < max_attempts:
                        time.sleep(_retry_backoff_seconds(attempt))
                        continue
                    raise
            assert round_res is not None

            if round_res["text"]:
                all_text_parts.append(round_res["text"])
            if round_res["thought"]:
                all_thought_parts.append(round_res["thought"])
            total_tokens += round_res["tokens"]
            cached_tokens += round_res["cached_tokens"]
            if round_res.get("quota"):
                latest_quota = round_res["quota"]
            if round_res["interrupted"]:
                interrupted = True
                break

            tcalls = round_res["tool_calls"]
            if not tcalls or not tool_executor:
                break

            asst_msg: dict[str, Any] = {"role": "assistant", "content": round_res["text"] or None, "tool_calls": tcalls}
            messages.append(asst_msg)

            for tc in tcalls:
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "").strip()
                raw_args = str(fn.get("arguments") or "{}")
                emit_tool(f"调用平台工具：{fn_name}")
                args_parse_err = ""
                try:
                    parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                    if not isinstance(parsed_args, dict):
                        args_parse_err = "工具参数必须是 JSON 对象 {...}"
                        parsed_args = {}
                except Exception as exc:
                    args_parse_err = f"工具参数 JSON 解析失败（{exc}），请修正参数后重试"
                    parsed_args = {}
                if args_parse_err:
                    res_text = args_parse_err
                else:
                    try:
                        out = tool_executor(fn_name, parsed_args)
                        if isinstance(out, dict) and isinstance(out.get("emitted_action"), dict):
                            emitted_actions.append(out["emitted_action"])
                        res_text = str(out.get("text") if isinstance(out, dict) else out)
                    except PermissionError as exc:
                        res_text = f"权限拦截：{exc}"
                    except Exception as exc:
                        res_text = f"工具调用出错：{exc}"
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(tc.get("id") or f"call_{fn_name}"),
                        "content": res_text[:12000],
                    }
                )

        final_text = "".join(all_text_parts).strip()
        final_thought = "".join(all_thought_parts).strip()
        if total_tokens <= 0:
            total_tokens = max(20, (len(prompt_text) + len(final_text)) // 3)
        return {
            "ext_session_id": "",
            "text": final_text,
            "thought": final_thought,
            "tokens": total_tokens,
            "cached_tokens": cached_tokens,
            "interrupted": interrupted,
            "quota": latest_quota,
            "output_files": [],
            "emitted_actions": emitted_actions,
        }

    def _stream_openai_once(
        self,
        *,
        runner_key: str,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        emit_delta: Callable[[str], None],
        emit_thought: Callable[[str], None],
        is_interrupted: Callable[[], bool] | None,
        timeout: float,
    ) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        text_parts: list[str] = []
        thought_parts: list[str] = []
        tool_acc: dict[int, dict[str, Any]] = {}
        tokens = 0
        cached = 0
        interrupted = False

        resp = urllib.request.urlopen(req, timeout=timeout)
        self._register_resp(runner_key, resp)
        quota_from_headers: dict[str, Any] | None = None
        try:
            from ..quota_tracker import parse_api_response_headers

            quota_from_headers = parse_api_response_headers(dict(resp.headers.items()))
        except Exception:
            quota_from_headers = None
        try:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" not in ctype and "application/json" in ctype:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
                choice = (obj.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                txt = str(msg.get("content") or "")
                th = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
                if th:
                    thought_parts.append(th)
                    emit_thought(th)
                if txt:
                    text_parts.append(txt)
                    emit_delta(txt)
                tcalls = list(msg.get("tool_calls") or [])
                usage = obj.get("usage") or {}
                tokens = int(usage.get("total_tokens") or (int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0)))
                cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0)
                return {
                    "text": "".join(text_parts),
                    "thought": "".join(thought_parts),
                    "tool_calls": tcalls,
                    "tokens": tokens,
                    "cached_tokens": cached,
                    "interrupted": False,
                    "quota": quota_from_headers,
                }

            while True:
                if self._is_aborted(runner_key, is_interrupted):
                    interrupted = True
                    break
                try:
                    raw_line = resp.readline()
                except OSError:
                    interrupted = self._is_aborted(runner_key, is_interrupted)
                    if not interrupted:
                        raise
                    break
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                data_s = line[5:].strip()
                if data_s == "[DONE]":
                    break
                try:
                    ev = json.loads(data_s)
                except Exception:
                    continue
                if isinstance(ev.get("usage"), dict):
                    u = ev["usage"]
                    tot = int(u.get("total_tokens") or (int(u.get("prompt_tokens") or 0) + int(u.get("completion_tokens") or 0)))
                    if tot > 0:
                        tokens = tot
                    c_hit = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or u.get("prompt_cache_hit_tokens") or 0)
                    if c_hit > 0:
                        cached = c_hit
                choices = ev.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                th_d = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(th_d, str) and th_d:
                    thought_parts.append(th_d)
                    emit_thought(th_d)
                txt_d = delta.get("content")
                if isinstance(txt_d, str) and txt_d:
                    text_parts.append(txt_d)
                    emit_delta(txt_d)
                for tc_d in delta.get("tool_calls") or []:
                    idx = int(tc_d.get("index", 0))
                    slot = tool_acc.setdefault(
                        idx,
                        {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                    )
                    if tc_d.get("id"):
                        slot["id"] = str(tc_d["id"])
                    fn_d = tc_d.get("function") or {}
                    if fn_d.get("name"):
                        slot["function"]["name"] += str(fn_d["name"])
                    if fn_d.get("arguments"):
                        slot["function"]["arguments"] += str(fn_d["arguments"])
        finally:
            self._clear_resp(runner_key)
            try:
                resp.close()
            except Exception:
                pass

        ordered_tcalls = [tool_acc[i] for i in sorted(tool_acc.keys()) if tool_acc[i]["function"]["name"]]
        return {
            "text": "".join(text_parts),
            "thought": "".join(thought_parts),
            "tool_calls": ordered_tcalls,
            "tokens": tokens,
            "cached_tokens": cached,
            "interrupted": interrupted,
            "quota": quota_from_headers,
        }

    # -------------------- Anthropic Claude Messages Streaming + Tool Loop --------------------
    def _run_anthropic_loop(
        self,
        *,
        runner_key: str,
        base_url: str,
        api_key: str,
        model: str,
        effort: str,
        system_prompt: str,
        history_messages: list[dict[str, Any]],
        prompt_text: str,
        image_attachments: list[dict[str, str]] | None,
        tools: list[dict[str, Any]],
        tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None,
        emit_delta: Callable[[str], None],
        emit_thought: Callable[[str], None],
        emit_tool: Callable[[str], None],
        is_interrupted: Callable[[], bool] | None,
        timeout: float,
        max_tool_rounds: int,
    ) -> dict[str, Any]:
        url = _normalize_endpoint_url(base_url, "anthropic")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json",
            "anthropic-version": ANTHROPIC_VERSION,
            "User-Agent": "UniTable/5.0",
        }
        if api_key:
            headers["x-api-key"] = api_key

        user_content = _build_anthropic_user_content(prompt_text, image_attachments)
        messages = _normalize_history_for_anthropic(history_messages, user_content)

        ant_tools: list[dict[str, Any]] = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "input_schema": t.get("inputSchema") or {"type": "object", "properties": {}},
            }
            for t in tools
            if isinstance(t, dict) and t.get("name")
        ]
        if ant_tools:
            ant_tools[-1]["cache_control"] = {"type": "ephemeral"}

        all_text_parts: list[str] = []
        all_thought_parts: list[str] = []
        emitted_actions: list[dict[str, Any]] = []
        total_tokens = 0
        cached_tokens = 0
        latest_quota: dict[str, Any] | None = None
        interrupted = False

        thinking_budget = 0
        eff_low = (effort or "low").strip().lower()
        if _supports_anthropic_thinking(model) and eff_low in ("medium", "high", "xhigh"):
            thinking_budget = {"medium": 2048, "high": 4096, "xhigh": 8192}[eff_low]
        max_tokens = max(4096, thinking_budget + 4096)

        for _round in range(max(1, max_tool_rounds)):
            if self._is_aborted(runner_key, is_interrupted):
                interrupted = True
                break

            payload: dict[str, Any] = {
                "model": model,
                "max_tokens": max_tokens,
                "messages": messages,
                "stream": True,
            }
            if system_prompt.strip():
                payload["system"] = [
                    {"type": "text", "text": system_prompt.strip(), "cache_control": {"type": "ephemeral"}}
                ]
            if ant_tools and tool_executor:
                payload["tools"] = ant_tools
            if thinking_budget > 0:
                payload["thinking"] = {"type": "enabled", "budget_tokens": thinking_budget}

            round_res: dict[str, Any] | None = None
            max_attempts = 3
            attempt = 0
            while True:
                attempt += 1
                emitted_in_attempt = False

                def _tracked_ant_delta(ch: str) -> None:
                    nonlocal emitted_in_attempt
                    emitted_in_attempt = True
                    emit_delta(ch)

                def _tracked_ant_thought(ch: str) -> None:
                    nonlocal emitted_in_attempt
                    emitted_in_attempt = True
                    emit_thought(ch)

                try:
                    round_res = self._stream_anthropic_once(
                        runner_key=runner_key,
                        url=url,
                        headers=headers,
                        payload=payload,
                        emit_delta=_tracked_ant_delta,
                        emit_thought=_tracked_ant_thought,
                        is_interrupted=is_interrupted,
                        timeout=timeout,
                    )
                    break
                except urllib.error.HTTPError as exc:
                    err_msg = _read_http_error(exc)
                    if exc.code == 400 and "thinking" in err_msg.lower() and "thinking" in payload:
                        thinking_budget = 0
                        payload.pop("thinking", None)
                        attempt -= 1
                        continue
                    if (
                        exc.code in _TRANSIENT_HTTP_CODES
                        and not emitted_in_attempt
                        and attempt < max_attempts
                        and not self._is_aborted(runner_key, is_interrupted)
                    ):
                        time.sleep(_retry_backoff_seconds(attempt))
                        continue
                    raise RuntimeError(err_msg) from exc
                except Exception as exc:
                    if self._is_aborted(runner_key, is_interrupted):
                        interrupted = True
                        round_res = {
                            "text": "",
                            "thought": "",
                            "content_blocks": [],
                            "tool_uses": [],
                            "tokens": 0,
                            "cached_tokens": 0,
                            "interrupted": True,
                        }
                        break
                    if _is_transient_network_exc(exc) and not emitted_in_attempt and attempt < max_attempts:
                        time.sleep(_retry_backoff_seconds(attempt))
                        continue
                    raise
            assert round_res is not None

            if round_res["text"]:
                all_text_parts.append(round_res["text"])
            if round_res["thought"]:
                all_thought_parts.append(round_res["thought"])
            total_tokens += round_res["tokens"]
            cached_tokens += round_res["cached_tokens"]
            if round_res.get("quota"):
                latest_quota = round_res["quota"]
            if round_res["interrupted"]:
                interrupted = True
                break

            tool_uses = round_res["tool_uses"]
            if not tool_uses or not tool_executor:
                break

            clean_blocks = [
                {k: v for k, v in blk.items() if not str(k).startswith("_")}
                for blk in round_res["content_blocks"]
            ]
            messages.append({"role": "assistant", "content": clean_blocks})
            tool_results: list[dict[str, Any]] = []
            for tu in tool_uses:
                fn_name = str(tu.get("name") or "").strip()
                json_err = str(tu.get("_json_error") or "").strip()
                fn_args = tu.get("input") if isinstance(tu.get("input"), dict) else {}
                emit_tool(f"调用平台工具：{fn_name}")
                is_err = False
                if json_err:
                    is_err = True
                    res_text = f"工具参数 JSON 解析失败（{json_err}），请修正参数后重试"
                else:
                    try:
                        out = tool_executor(fn_name, fn_args)
                        if isinstance(out, dict) and isinstance(out.get("emitted_action"), dict):
                            emitted_actions.append(out["emitted_action"])
                        res_text = str(out.get("text") if isinstance(out, dict) else out)
                    except PermissionError as exc:
                        is_err = True
                        res_text = f"权限拦截：{exc}"
                    except Exception as exc:
                        is_err = True
                        res_text = f"工具调用出错：{exc}"
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": str(tu.get("id") or f"toolu_{fn_name}"),
                        "content": res_text[:12000],
                        "is_error": is_err,
                    }
                )
            messages.append({"role": "user", "content": tool_results})

        final_text = "".join(all_text_parts).strip()
        final_thought = "".join(all_thought_parts).strip()
        if total_tokens <= 0:
            total_tokens = max(20, (len(prompt_text) + len(final_text)) // 3)
        return {
            "ext_session_id": "",
            "text": final_text,
            "thought": final_thought,
            "tokens": total_tokens,
            "cached_tokens": cached_tokens,
            "interrupted": interrupted,
            "quota": latest_quota,
            "output_files": [],
            "emitted_actions": emitted_actions,
        }

    def _stream_anthropic_once(
        self,
        *,
        runner_key: str,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        emit_delta: Callable[[str], None],
        emit_thought: Callable[[str], None],
        is_interrupted: Callable[[], bool] | None,
        timeout: float,
    ) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        text_parts: list[str] = []
        thought_parts: list[str] = []
        blocks_by_idx: dict[int, dict[str, Any]] = {}
        input_tokens = 0
        output_tokens = 0
        cached_tokens = 0
        interrupted = False

        resp = urllib.request.urlopen(req, timeout=timeout)
        self._register_resp(runner_key, resp)
        quota_from_headers: dict[str, Any] | None = None
        try:
            from ..quota_tracker import parse_api_response_headers

            quota_from_headers = parse_api_response_headers(dict(resp.headers.items()))
        except Exception:
            quota_from_headers = None
        try:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" not in ctype and "application/json" in ctype:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
                c_blocks = list(obj.get("content") or [])
                tool_uses: list[dict[str, Any]] = []
                for b in c_blocks:
                    bt = b.get("type")
                    if bt == "text" and b.get("text"):
                        text_parts.append(str(b["text"]))
                        emit_delta(str(b["text"]))
                    elif bt == "thinking" and b.get("thinking"):
                        thought_parts.append(str(b["thinking"]))
                        emit_thought(str(b["thinking"]))
                    elif bt == "tool_use":
                        tool_uses.append(b)
                usage = obj.get("usage") or {}
                in_t = int(usage.get("input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0) + int(usage.get("cache_read_input_tokens") or 0)
                out_t = int(usage.get("output_tokens") or 0)
                return {
                    "text": "".join(text_parts),
                    "thought": "".join(thought_parts),
                    "content_blocks": c_blocks,
                    "tool_uses": tool_uses,
                    "tokens": in_t + out_t,
                    "cached_tokens": int(usage.get("cache_read_input_tokens") or 0),
                    "interrupted": False,
                    "quota": quota_from_headers,
                }

            while True:
                if self._is_aborted(runner_key, is_interrupted):
                    interrupted = True
                    break
                try:
                    raw_line = resp.readline()
                except OSError:
                    interrupted = self._is_aborted(runner_key, is_interrupted)
                    if not interrupted:
                        raise
                    break
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":") or not line.startswith("data:"):
                    continue
                data_s = line[5:].strip()
                if not data_s or data_s == "[DONE]":
                    continue
                try:
                    ev = json.loads(data_s)
                except Exception:
                    continue
                etype = ev.get("type")
                if etype == "message_start":
                    u = (ev.get("message") or {}).get("usage") or {}
                    input_tokens = int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
                    cached_tokens = int(u.get("cache_read_input_tokens") or 0)
                elif etype == "content_block_start":
                    idx = int(ev.get("index", 0))
                    cb = dict(ev.get("content_block") or {})
                    if cb.get("type") == "tool_use":
                        cb["_raw_json"] = ""
                    blocks_by_idx[idx] = cb
                elif etype == "content_block_delta":
                    idx = int(ev.get("index", 0))
                    delta = ev.get("delta") or {}
                    dt = delta.get("type")
                    cb = blocks_by_idx.setdefault(idx, {"type": "text", "text": ""})
                    if dt == "text_delta":
                        chunk = str(delta.get("text") or "")
                        if chunk:
                            cb["text"] = str(cb.get("text") or "") + chunk
                            text_parts.append(chunk)
                            emit_delta(chunk)
                    elif dt == "thinking_delta":
                        chunk = str(delta.get("thinking") or "")
                        if chunk:
                            cb["thinking"] = str(cb.get("thinking") or "") + chunk
                            thought_parts.append(chunk)
                            emit_thought(chunk)
                    elif dt == "signature_delta":
                        cb["signature"] = str(cb.get("signature") or "") + str(delta.get("signature") or "")
                    elif dt == "input_json_delta":
                        cb["_raw_json"] = str(cb.get("_raw_json") or "") + str(delta.get("partial_json") or "")
                elif etype == "message_delta":
                    u = ev.get("usage") or {}
                    if u.get("output_tokens"):
                        output_tokens = int(u["output_tokens"])
                elif etype == "error":
                    err_obj = ev.get("error") or {}
                    raise RuntimeError(str(err_obj.get("message") or ev))
        finally:
            self._clear_resp(runner_key)
            try:
                resp.close()
            except Exception:
                pass

        content_blocks: list[dict[str, Any]] = []
        tool_uses_out: list[dict[str, Any]] = []
        for idx in sorted(blocks_by_idx.keys()):
            cb = dict(blocks_by_idx[idx])
            if cb.get("type") == "tool_use":
                raw_j = str(cb.pop("_raw_json", "") or "").strip()
                if raw_j:
                    try:
                        parsed = json.loads(raw_j)
                        if isinstance(parsed, dict):
                            cb["input"] = parsed
                        else:
                            cb["input"] = {}
                            cb["_json_error"] = "工具参数必须是 JSON 对象 {...}"
                    except Exception as exc:
                        cb["input"] = {}
                        cb["_json_error"] = str(exc)
                elif not isinstance(cb.get("input"), dict):
                    cb["input"] = {}
                tool_uses_out.append(cb)
            content_blocks.append(cb)

        return {
            "text": "".join(text_parts),
            "thought": "".join(thought_parts),
            "content_blocks": content_blocks,
            "tool_uses": tool_uses_out,
            "tokens": input_tokens + output_tokens,
            "cached_tokens": cached_tokens,
            "interrupted": interrupted,
            "quota": quota_from_headers,
        }
