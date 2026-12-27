# UniTable

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/Runtime%20Dependencies-Zero-2ea44f.svg)](./pyproject.toml)

> A local-first multi-AI collaboration and human decision workbench built around one goal at a time.

---

## Why UniTable

Single-step AI coding and writing tools are already strong, yet complex work—cross-module engineering, deep research, architecture review, and long-form writing—still bottlenecks on human attention and judgment:

- **Single-model blind spots**: A strong model heading down a wrong assumption is expensive to catch late. Key decisions benefit from independent drafts and cross-review across different models.
- **Manual copy-pasting across windows**: Running multiple local AI tools side by side usually forces you to copy context, track diffs, and reconcile answers by hand.
- **Context loss across tools and sessions**: Boundaries, rejected options, and working preferences scatter across isolated tool chats whenever you switch models or resume days later.
- **Signal buried in tool logs**: Raw tool output, intermediate thoughts, and key decisions mix together, making it hard to see what is blocked and what needs your approval right now.

**UniTable** does not replace your editors or local AI clients. Instead, it sits above your installed AI tools and model APIs as a shared collaboration layer—keeping progress visible, evidence linked, permissions bounded, edits reversible, and tools interchangeable.

---

## Key Features

### 1. Cross-Tool Collaboration Using Your Existing Subscriptions & APIs
- Auto-discovers and connects **15+ local AI apps, local model servers, and standard APIs** (full table below), reusing your existing local accounts or API keys.
- Maintains multi-turn sessions per member with model/reasoning-effort controls, busy-member message queueing, and single-member interrupt without disturbing the rest of the group.

### 2. Project-Centered Groups with Persistent Handoffs
- Organizes long-running work around a **Collaboration Group** with a shared goal, constraints, group consensus, task plan, blockers, and deliverable versions.
- When a session gets long or you switch tools mid-task, the outgoing member writes a handoff brief linked to archived message IDs so the next session picks up cleanly.

### 3. Unified Agent Presets & Open Local `SKILL.md` Ecosystem
- **Unified Agent Presets**: Configure group owners and specialist roles in one place, including role instructions, default permission tier, workspace mode, and model preferences.
- **Open `SKILL.md` Discovery**: Read-only discovery of local skill directories (project `.dsh/skills`, `.agents/skills`, `.claude/skills`, and user directories), permission-filtered into a compact index that agents load on demand.
- **Separation of Execution and Verification**: Built-in workflows for blind parallel drafts, pre-edit read-only review, and independent project-manager verification.

### 4. Built for Human Decisions & Inline Review
- Dedicated bottom action tray collects pending choices, dangerous-command approvals, and working-copy merge conflicts in one place so they are never buried in chat history.
- Hover-to-annotate Markdown paragraphs, code lines, and chat messages, then send bundled review feedback in one turn; supports direct Markdown editing, nested collapsible lists, and wide-screen reading.

### 5. Safe Parallel Edits, Global Butler & Multi-Channel Notifications
- **Three-Tier Permissions**: Assign each member `read`, `write`, or `exec` permissions with workspace boundary checks, dangerous-command approval prompts, pre-write snapshots, and diff/rollback.
- **Isolated Working Copies**: Multiple writers can modify the same project in parallel isolated copies, then compare diffs and merge changes from the right-hand panel.
- **Global Butler & Notifications**: Track status across groups, inspect group deliverables/files read-only, forward clear cross-group instructions with audit trails, and receive desktop notifications or optional WeChat (OpenClaw official channel) text/file/image delivery with short-code reply routing.

### 6. Vendor-Neutral Three-Layer Memory
- Separates memory into a **Global User Profile** (five structured sections, confirmed before saving), **Project Folder Wiki**, and **Group Consensus**, with optional scheduled idle cleanup.

---

## Supported Local AI Tools, Local Servers & APIs

| Category | Supported Integrations | Connection Mode |
| :--- | :--- | :--- |
| **Local AI CLI & Agent Apps** | `Antigravity` (`agy`), `Codex` (`codex`), `Claude Code` (`claude`), `DeepSeek Harness` (`dsh`), `Gemini CLI` (`gemini`), `Hermes Agent` (`hermes`), `OpenClaw` (`openclaw`), `OpenCode` (`opencode`), `Grok CLI` (`grok`), `Qwen CLI` (`qwen`), `Kimi CLI` (`kimi`) | ACP / Codex App-Server / Managed CLI |
| **Desktop & Web AI Tools** | `WorkBuddy` (`codebuddy` / desktop), `Doubao Work` (`doubao` / desktop), `Google Flow` | Companion CLI / Local CDP / Browser Profile |
| **Local Model Servers** | `Ollama` (`127.0.0.1:11434/v1`), `LM Studio` (`127.0.0.1:1234/v1`) | Local OpenAI-Compatible API (no key required) |
| **Cloud & Custom APIs** | `OpenAI API`, `Anthropic Claude API`, `DeepSeek API`, `Volcengine / Doubao`, `Tencent Hunyuan`, `xAI Grok API`, `OpenRouter`, plus any custom **OpenAI-compatible** or **Anthropic-compatible** endpoint | Dual-Protocol Direct API (streaming + tools) |

---

## Quick Start

### Option A: Download Standalone Package (No Python Required)

For everyday users who do not want to install Python or use Git:

1. Download the archive for your system from [GitHub Releases](https://github.com/BIU64/UniTable/releases/latest):
   - **macOS (Apple Silicon)**: `UniTable-v*-macos-arm64.zip` -> unzip and double-click `Start-UniTable.command`
   - **Windows (64-bit)**: `UniTable-v*-windows-x64.zip` -> unzip and double-click `UniTable.exe`
   - **Linux (64-bit)**: `UniTable-v*-linux-x64.zip` -> unzip and run `./start-unitable.sh`
2. UniTable automatically opens `http://127.0.0.1:8768` in your default browser and stores your local data in `~/UniTableData` (Windows: `%USERPROFILE%\UniTableData`).

> **First-Time Launch Notice (Unsigned Builds)**: Standalone packages are built automatically via GitHub Actions and are not yet signed with paid Apple or Windows code-signing certificates. On first launch:
> - **macOS**: If Gatekeeper warns that the developer cannot be verified, open Terminal inside the unzipped `UniTable` folder, run `xattr -dr com.apple.quarantine .`, then double-click `Start-UniTable.command` again.
> - **Windows**: If SmartScreen displays *"Windows protected your PC"*, click **More info** -> **Run anyway**.

### Option B: Run from Source (Developers)

#### Requirements
- **Operating Systems**: macOS, Linux, and Windows
- **Runtime**: Python 3.10 or higher (**zero external Python packages**; vanilla HTML/CSS/JS frontend with no build toolchain)
- **Optional AI Tools**: Any one or more of the local AI tools above, a local `Ollama` / `LM Studio` server, or an OpenAI/Anthropic-compatible API key

#### Clone & Launch the Workbench

```bash
git clone https://github.com/BIU64/UniTable.git
cd UniTable

# One-step launch (stores user data in ~/UniTableData and opens your browser automatically)
# macOS: double-click start.command or run:
./start.command

# Linux / macOS shell:
./start.sh

# Windows: double-click start.bat or run:
start.bat
```

Or run the Python server directly:

```bash
# Default start on http://127.0.0.1:8768
python3 server.py --open
```

On Windows, use `py -3 server.py --open` (or `python server.py --open`).

> **Single-instance data lock**: UniTable creates an exclusive `.server.lock` inside the active `--data-dir` so two server processes cannot accidentally write to the same SQLite database or poll the same WeChat channel at the same time.

### First Launch (3 Steps)

1. **Open the workbench**: Run `./start.command` (macOS), `./start.sh` (Linux), `start.bat` (Windows), or `python3 server.py --open`. Your browser opens `http://127.0.0.1:8768` automatically and stores local data under `~/UniTableData` (no external packages or database setup needed).
2. **Verify or connect at least one AI**: Open **Settings → Connected Software** in the bottom-left corner. Installed local AI CLIs and `Ollama` / `LM Studio` are detected automatically; otherwise click **Add Endpoint** to add an OpenAI- or Anthropic-compatible API key.
3. **Start collaborating**: Ask **Global Butler** on the home screen to break down a goal and recommend a team, or click **New Group** to choose a project folder and members directly. *(Optional)* To chat or receive report files via WeChat, scan the QR code under **Settings → Tools → External Software Tools**, then send any first message to the bot in WeChat to activate delivery.

For full setup tips and troubleshooting, see [Quick Start Guide](./docs/QUICKSTART.md).

You can also install the CLI entry point locally:

```bash
pip install -e . --no-build-isolation
unitable
```

### Common Startup Options

| Option / Environment Variable | Default | Description |
| :--- | :--- | :--- |
| `--host` | `127.0.0.1` | Bind address (always pair non-loopback hosts with `--auth-token`) |
| `--port` | `8768` | HTTP & WebSocket listening port |
| `--data-dir` (`UNITABLE_DATA_DIR`) | `./.unitable_data` (`~/UniTableData` via `start.*`) | Local SQLite database, backups, memory, and secrets directory |
| `--open` | `false` | Automatically open the workbench in your default browser once listening |
| `--auth-token` (`UNITABLE_AUTH_TOKEN`) | *(empty)* | Enable token login for `/api/*` and `/ws` |
| `--skip-boot-scan` | `false` | Skip automatic local AI software discovery on startup |
| `--debug` (`UNITABLE_DEBUG=1`) | `false` | Enable debug/demo tools in Settings |

Example with access token and custom port:

```bash
python3 server.py --port 8788 --auth-token your-secret-token --data-dir /tmp/unitable-data
```

---

## Running Tests

All automated tests run completely offline without calling paid AI accounts:

```bash
# Python syntax check
python3 -m py_compile server.py unitable/*.py unitable/integrations/*.py

# Frontend JS syntax check (optional, requires Node.js)
node --check web/app.js web/i18n.js web/qr_local.js web/v4_workbench.js

# Run all offline unit tests
python3 -m unittest discover -s tests -p "test_*.py" -v
```

---

## Repository Structure

```text
.
├── server.py               # Zero-dependency async HTTP + WebSocket server & CLI entry
├── unitable/               # Orchestrator, connectors, permissions, memory, skills, tool gateway
│   ├── integrations/       # Local CLI/ACP/CDP/Web runners and dual-protocol API engine
│   └── data/               # Baseline model evaluation metadata
├── web/                    # Vanilla Web workbench UI (HTML / CSS / JS / i18n)
├── tests/                  # Offline automated unit test suite
├── docs/                   # Quickstart, Architecture, and Troubleshooting guides
├── pyproject.toml          # Packaging metadata & `unitable` console entry point
├── AGENTS.md               # Contributor collaboration & plain-language guidelines
├── SECURITY.md             # Security policy and permission boundaries
├── CONTRIBUTING.md         # Contribution workflow and local check commands
└── LICENSE                 # MIT + No Capture License (MITNC-1.1)
```

---

## Documentation

- [Quick Start Guide](./docs/QUICKSTART.md)
- [Architecture & Security Boundaries](./docs/ARCHITECTURE.md)
- [Troubleshooting Guide](./docs/TROUBLESHOOTING.md)
- [Security Policy](./SECURITY.md) | [Contributing](./CONTRIBUTING.md) | [Changelog](./CHANGELOG.md)

## License

Licensed under the [MIT + No Capture License (MITNC-1.1)](./LICENSE) (`LicenseRef-MITNC-1.1`, source-available — not OSI Open Source). Permissive MIT-style rights apply to all non-Excluded parties, including commercial use; all rights (including text and data mining under EU Directive 2019/790 Art. 4(3)) are reserved against Excluded Parties as defined in Section 2 of [LICENSE](./LICENSE). See [NOTICE](./NOTICE) for attribution and third-party notices.
