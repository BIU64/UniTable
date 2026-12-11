# UniTable Architecture & Security Boundaries

This document describes UniTable's high-level system structure, core modules, data storage layout, and security boundaries for developers and security reviewers.

---

## 1. High-Level Architecture

UniTable runs as a single local Python process serving both the REST/WebSocket API and the static browser workbench:

```mermaid
flowchart LR
    UI["Browser Workbench (web/)<br/>Vanilla HTML / CSS / JS / i18n"] <-- "HTTP REST + WebSocket (/ws)" --> SRV["server.py<br/>Async HTTP/WS Server & Auth Guard"]
    SRV --> ORCH["unitable/orchestrator.py<br/>Group Scheduling, Queues & Turn Control"]
    SRV --> BUTLER["unitable/butler_hub.py + user_comm.py<br/>Global Butler & Notification Router"]
    ORCH --> POLICY["unitable/policy.py + workspace.py<br/>3-Tier Permissions, Snapshots & Diffs"]
    ORCH --> GW["unitable/tool_gateway.py + toolkit.py<br/>Scoped Local Tool Gateway"]
    ORCH --> MEM["unitable/memory_engine.py + skills_engine.py<br/>3-Layer Memory & Open SKILL.md Scanner"]
    ORCH --> INT["unitable/integrations/*<br/>ACP / App-Server / CLI / CDP / Dual-Protocol API"]
    ORCH --> DB["unitable/db.py<br/>SQLite WAL Persistence"]
    SRV --> EXT["unitable/external_tools.py<br/>WeChat OpenClaw Channel (Optional)"]
```

---

## 2. Core Modules

| Path | Responsibility |
| :--- | :--- |
| `server.py` | Pure stdlib `asyncio` HTTP/1.1 + WebSocket server, CLI entry point (`main`), static file serving, loopback Host/Origin checks, access-token authentication, and REST routing. |
| `unitable/orchestrator.py` | Group lifecycle, turn execution, busy-member queueing, interrupt control, blind-draft isolation, handoff packaging, and card submission handling. |
| `unitable/db.py` | SQLite WAL persistence for groups, members, messages, deliverables, consensus, settings, model profiles, notifications, and backup/restore with integrity checks. |
| `unitable/policy.py` | Workspace path boundary enforcement (`Path.is_relative_to`), dangerous shell command detection, read-only command whitelist, and connection-type classification. |
| `unitable/workspace.py` | File locking, pre-write snapshot backups, unified diff generation, rollback, isolated working copy management, and public `.unitable/` log handling. |
| `unitable/harness.py` | Structured delivery package assembly, protocol rules, context truncation guards, and role prompt composition. |
| `unitable/tool_gateway.py` & `unitable/toolkit.py` | Scoped local HTTP gateway (`unitable-tool`) exposing structured cards, file extraction, Global Butler read-only cross-group file inspection (`group-files` / `read-group-file`), followups, and read-only lookups with per-member/per-turn isolation tokens. |
| `unitable/integrations/` | Modular connectors: `core_runners.py` (ACP, Codex App-Server, Claude Code, CLI), `api_runner.py` (OpenAI + Anthropic streaming & tool calls), `desktop_cdp.py`, `web_browser.py`, `pty_runner.py`, `providers.py`, and `registry.py`. |
| `unitable/memory_engine.py` | Global five-section user profile, project folder wiki index, group consensus sync, and periodic idle consolidation. |
| `unitable/skills_engine.py` | Read-only scanner for local `SKILL.md` directories (`.dsh/skills`, `.agents/skills`, `.claude/skills`, custom DB, and built-ins) with permission filtering. |
| `unitable/butler_hub.py` & `unitable/user_comm.py` | Global Butler cross-group read/dispatch engine, DND schedule, desktop presence heartbeat, ordered multi-channel relay, and short-code reply routing. |
| `unitable/external_tools.py` | Optional WeChat (OpenClaw official iLink Bot protocol) QR pairing, text and AES-128-ECB CDN file/image sending, owner-only command/approval authorization, and audit logging. |
| `unitable/model_profiles.py`, `model_catalog.py`, `model_eval_sync.py` | Canonical model normalization, per-task preference tracking, prompt-hint layer, and optional metadata sync. |
| `web/` | Single-page vanilla web client (`index.html`, `app.js`, `v4_workbench.js`, `styles.css`, `i18n.js`, `qr_local.js`). |

---

## 3. Local Data Layout

All runtime state lives under `--data-dir` (default `./.unitable_data/`, git-ignored):

- `unitable.db` (+ `-wal` / `-shm`): Primary SQLite database.
- `external_secrets.json`: Sensitive external tokens (created with owner-only permissions where supported by OS).
- `backups/`: Automatic and manual database backups.
- `memory/global/`: Structured five-section user profile files.
- `butler_attachments/`: Uploaded attachments for Global Butler turns.
- `runtime_scopes/`: Scoped runtime state for active local tool tokens.

Project-level collaboration artifacts stored inside a bound project folder live under `<project>/.unitable/` (and UniTable ensures `.unitable/` is added to the project's `.gitignore` when appropriate).

---

## 4. Security Boundaries

1. **Loopback & Cross-Origin Defense**:
   - Default binding is `127.0.0.1:8768`.
   - When bound to loopback, non-loopback `Host` headers and cross-site `Origin` headers are rejected to defend against DNS rebinding and browser-based CSRF.
   - Standard security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`) are attached to responses.
   - Raw HTML/SVG attachments are served with `Content-Security-Policy: sandbox` and `Content-Disposition: attachment`.

2. **Access-Token Authentication**:
   - Enabled via `--auth-token` or `UNITABLE_AUTH_TOKEN`.
   - Static frontend assets (`/` and JS/CSS) load so the browser can render the login modal; all `/api/*` and `/ws` requests require a valid token (`X-Unitable-Token`, `X-Unitable-Token`, `Authorization: Bearer`, or `?token=` for WebSocket/download URLs).

3. **Member Permission Tiers & Workspace Isolation**:
   - `read`: Read-only inside workspace boundaries; blind-draft subdirectories of other members are denied during blind comparison phases.
   - `write`: File edits allowed inside the workspace or an isolated working copy, with pre-write snapshots.
   - `exec`: Command execution allowed with dangerous-command pattern matching and explicit human approval prompts.
   - Follow-up command probes reject `read`/`write` members and avoid `shell=True`.

4. **Safe Deletion & Secret Masking**:
   - Deleting a group defaults to `delete_folder=False` and refuses to delete non-default user project folders or folders shared across multiple groups.
   - Settings endpoints return masked secrets (`_safe_settings()`), preventing plaintext API keys from leaking into frontend payloads or diagnostics logs.
   - Remote WeChat approval and cross-group management commands require authenticated owner verification (`is_owner`).
   - Outbound WeChat file/image uploads enforce workspace path boundaries (`Path.is_relative_to`), block internal `.unitable/` / secret / `.db` files, restrict CDN uploads to `*.weixin.qq.com` (or loopback in tests), and require confirmation cards for non-owner contacts or when direct owner send is disabled.
