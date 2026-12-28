# Changelog

All notable changes to **UniTable** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.4.0] - 2026-12-28

### Added
- **Official account quota & reset-window tracking (`unitable/quota_tracker.py`)**: Added automatic read-only quota and 5h/7d reset-window inspection for supported connected software (Codex local telemetry, Antigravity `agy usage --json`, Claude Code OAuth usage / rate-limit headers, OpenRouter / DeepSeek balance APIs, and standard HTTP rate-limit headers) with Models UI progress indicators and manual refresh, without requiring manual reset inputs.
- **3-level shared task plan, backlog pool & dependency wave view (`plan_items`, `plan_revisions`)**: Added a unified shared project plan supporting L1 themes, L2 tasks, L3 key details, unassigned backlog items, inline Notion-style row creation/editing, collapsible in-chat `plan_card` widgets, SVG wave dependency graphs, revision history with one-click rollback, and KV-cache-friendly static workspace pointers (`.unitable/plan/PLAN.md` and `BACKLOG.md`).
- **Slash command palette & unattended quota-aware auto-continue**: Added composer `/` quick commands (unattended auto-continue, stop auto-continue, quick backlog capture, quota refresh, and plan viewer), a unified confirmation `form_card` with a native quota reserve-floor slider (default `15%`), persistent `quota_resume` / `scheduled_plan` wakeups that survive restarts, automatic 429 rate-limit deferral, and 5 built-in unattended safety guardrails.
- **External Web Tools category & Shared Chrome Browser Bridge (`unitable/external_web_tools.py`)**: Separated browser-based creative/processing web tools (starting with `Google Flow` and extensible custom web tools) from conversational AI members. Added shared Chrome CDP bridge (`chrome_daily_cdp` via Chrome 144+ `DevToolsActivePort` and shared `local_chrome_cdp` fallback) with strict host/path tab matching, per-group authorization, editable pre-submit confirmation cards, live in-chat `external_job_card` monitoring, non-blocking background polling (`needs_user_action` pause/resume, retry, cancel), automatic deliverable retrieval, Group Owner completion wakeup, and `ext_jobs` / `ext-jobs` gateway & CLI tools.

### Changed
- **Full-site UI/UX overhaul (`Soft Silver Minimal` visual system)**: Unified design tokens, 5-state interactive controls, top-layer toast notifications, WebSocket heartbeat & reconnect handling, redesigned auto-save plan inspector with expand-on-demand fields, reordered 3-tab right sidebar (`Plan & Progress` first, `Files` second, grouped `Group Settings` third), lazy-loaded Settings Center with local-only Skills/Tools/Models updates, unified empty/loading/retry state boxes, choice-card custom direction auto-selection, and double-click HTML preview in the default browser.
- **License updated to MIT + No Capture License (`MITNC-1.1`, `LicenseRef-MITNC-1.1`)**: Updated `LICENSE`, `NOTICE`, `README.md`, `pyproject.toml` (PEP 639 metadata), and standalone release bundles (`scripts/build_standalone.py`, `.github/workflows/release.yml`) to the source-available `MITNC-1.1` license. Earlier releases (`v1.0.0` through `v1.3.0`) remain under Apache License 2.0.

## [1.3.0] - 2026-12-25

### Added
- **Agent-driven clean session handoff**: Opened `handoff_fresh_session` (with optional `handoffNote` for zero-extra-turn rollover) to all group roles and Global Butler so each downstream model decides when to roll over based on its own context window, instead of cutting sessions on a fixed character threshold.
- **Unified Prompt Library (`unitable/prompt_library.py`)**: Centralized built-in system prompts with inspection, live override, placeholder validation, diff comparison, rollback, and reset APIs.
- **Smart Chat Scroll Controller**: Added a dedicated `CHAT_SCROLL` state machine for Global Butler and collaboration group streams that pauses auto-follow when scrolling up and positions the jump-to-bottom pill cleanly.
- **Local file path & `file://` attachment import**: Added safe import of local paths and percent-encoded `file://` URIs into group/butler attachments with workspace reuse and privacy audit logging.

### Changed
- **Immediate downstream session ID persistence & ACP `session/load` fallback**: Persisted newly created session IDs immediately via `on_session_id` across Codex, ACP, Claude Code, and delegated web runners so retries/reconnects reuse the active session instead of spawning duplicate conversations; added standard ACP `session/load` fallback when `session/resume` is unavailable.
- **Delta-only skills catalog sync & reusable auxiliary sessions**: Switched `<available_skills>` updates inside an active session to compact deltas (eliminating repeated full-catalog re-sends on permission/checklist tweaks) and unified background helper calls (`butler_bg`, `dream`, `drafter`) to reuse persistent auxiliary sessions.

## [1.2.0] - 2026-12-12

### Added
- **Standalone no-Python packages via GitHub Actions**: Added `scripts/build_standalone.py`, `unitable/runtime_paths.py`, and `.github/workflows/release.yml` to build and smoke-test standalone macOS (Apple Silicon), Windows (x64), and Linux (x64) zip packages automatically on version tags, complete with SHA-256 checksums and unsigned first-launch notices.
- **Unified permission visibility & confirmation requests**: Added structured confirmation requests, temporary grants with automatic revert, and denial escalation across members and external tools.
- **Double-click browser focus & `--no-open` option**: Re-launching a standalone package while UniTable is already running now opens the live workbench URL in the browser instead of failing on the data-dir lock.

### Changed
- **Unified `unitable` naming**: Renamed the core Python package, local storage defaults, workspace hidden folder, helper CLI (`unitable-tool`), protocol blocks (`unitable-action` / `unitable-ui`), frontend globals/CSS, and docs cleanly to `UniTable` / `unitable`, with CI regression checks.
- **Cross-platform & startup resilience**: Hardened startup and subprocess environments against stale local proxies and dangling CA bundle paths, separated probe timeouts from sign-in errors, escaped Windows paths in generated CLI wrappers, and verified all offline tests across Ubuntu, macOS, and Windows.

## [1.1.0] - 2026-12-11

### Added
- **One-step launch scripts & single-instance data lock**: Added cross-platform `start.command` / `start.sh` / `start.bat`, `--open` browser launch flag, and exclusive `.server.lock` (`unitable/data_lock.py`) to prevent concurrent database writes or duplicate WeChat polling.
- **Global Butler read-only cross-group file inspection**: Added `group-files` and `read-group-file` via the scoped local gateway so Global Butler can inspect group deliverables and read long files in paginated chunks without 200-char truncation while keeping single-group members isolated.
- **WeChat (OpenClaw iLink) file & image attachment sending**: Added pure-Python stdlib AES-128-ECB + PKCS#7 CDN upload and `file_item` / `image_item` sending with workspace path boundaries, CDN host allowlisting, and bilingual attachment details on confirmation cards.
- **Workflow skills, inline WeChat/setup cards, and 3-step first-launch guidance** in `README.md` and `docs/QUICKSTART.md`.

### Changed
- Hardened read-only `unitable-tool` allowlisting (accepting benign `cd <workspace> && ... 2>&1`), bypassed system proxies for local loopback gateway calls, and added automatic stale Butler session recovery when the Butler workspace path changes.

## [1.0.0] - 2026-12-03

### Added
- Official open-source launch under the **UniTable** brand and **Apache License 2.0** (`LICENSE`, `NOTICE`, `SECURITY.md`, `CONTRIBUTING.md`, `pyproject.toml`, and GitHub CI/templates).
- Public English documentation (`README.md`, `docs/QUICKSTART.md`, `docs/ARCHITECTURE.md`, and `docs/TROUBLESHOOTING.md`).
- Full English UI localization coverage across `web/i18n.js`, `web/index.html`, `web/app.js`, and `web/v4_workbench.js`, plus responsive narrow-screen layout improvements.
- Cross-platform support across **macOS, Linux, and Windows** for local CLI discovery, process lifecycle handling, desktop notifications, and file path boundaries.
- Access-token authentication flow (`--auth-token` / `UNITABLE_AUTH_TOKEN`, `X-Unitable-Token`, and browser login overlay) alongside localhost `Host`/`Origin` CSRF protection and sandboxed attachment serving.

### Changed
- Consolidated the V5 workbench to the repository root and removed legacy V3 modules and internal development drafts from the public repository.
- Replaced non-public model codenames with standard public model identifiers across catalogs, profiles, and default presets.
- Unified Agent role presets, open `SKILL.md` directory discovery, three-layer memory (global profile, project wiki, group consensus), global butler cross-group orchestration, and dual-protocol (OpenAI & Anthropic) direct API connectors.

### Security
- Hardened `server.py`, `unitable/policy.py`, `unitable/toolkit.py`, `unitable/followup_engine.py`, `unitable/external_tools.py`, `unitable/memory_engine.py`, and `unitable/workspace.py` against CSRF/DNS rebinding, command injection, path traversal, attachment XSS, non-owner remote approval, secret leakage, and accidental workspace deletion.
- Removed personal local filesystem paths from tracked documentation and unit tests.
