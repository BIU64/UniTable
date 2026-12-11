"""Backward-compatible re-export facade for the standalone `unitable.integrations` module (`S16-v0.2`).

All software discovery, protocol runners, desktop chatbox CDP connectors, web-tool browser runners,
and generated artifact collectors now live in `unitable/integrations/`.
"""

from __future__ import annotations

from .integrations import *  # noqa: F401,F403
from .integrations import (
    _find_exec,
    _is_dangerous_command,
    _parse_acp_models_and_efforts,
    _probe_runner_liveness,
    _rel_or_basename,
    _summarize_acp_tool_event,
    _summarize_codex_item_event,
)
