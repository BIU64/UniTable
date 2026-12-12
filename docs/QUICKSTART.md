# UniTable Quick Start Guide

This guide walks you through installing, launching, connecting your first AI tool or API, and running your first collaboration group in **UniTable** on **macOS, Linux, or Windows**.

---

## 1. Prerequisites

- **Standalone Package (recommended for non-technical users)**: No Python installation required — just download the zip for your OS from [GitHub Releases](https://github.com/BIU64/UniTable/releases/latest).
- **Source Checkout (developers)**: **Python 3.10+** (verify with `python3 --version` on macOS/Linux or `py -3 --version` on Windows)
- A modern desktop browser (Chrome, Edge, Safari, or Firefox)
- At least one AI backend:
  - A local AI CLI/client you already use (`Antigravity`, `Codex`, `Claude Code`, `DeepSeek Harness`, `Gemini CLI`, `Hermes Agent`, `OpenClaw`, `OpenCode`, `Grok CLI`, `Qwen CLI`, `Kimi CLI`, `WorkBuddy`, `Doubao Work`), **or**
  - A local model server (`Ollama` on `127.0.0.1:11434/v1` or `LM Studio` on `127.0.0.1:1234/v1`), **or**
  - An API key for `OpenAI`, `Anthropic`, `DeepSeek`, `OpenRouter`, `xAI`, `Volcengine / Doubao`, `Tencent Hunyuan`, or any OpenAI/Anthropic-compatible endpoint.

UniTable has **zero third-party runtime dependencies**, so no `pip install -r requirements.txt` or `npm install` step is needed.

---

## 2. Start UniTable

### Option A: Standalone Package (No Python Required)

1. Download and unzip the latest package for your OS from [GitHub Releases](https://github.com/BIU64/UniTable/releases/latest).
2. Launch it directly:
   - **macOS (Apple Silicon)**: double-click `Start-UniTable.command`
   - **Windows (64-bit)**: double-click `UniTable.exe`
   - **Linux (64-bit)**: run `./start-unitable.sh`
3. Your browser opens `http://127.0.0.1:8768` automatically, and all data is saved under `~/UniTableData` (Windows: `%USERPROFILE%\UniTableData`).

> **First-Time Launch Notice (Unsigned Builds)**: Because these community builds are not yet signed with paid Apple or Windows certificates:
> - **macOS**: If macOS blocks the unzipped files, open Terminal in the unzipped `UniTable` folder, run `xattr -dr com.apple.quarantine .`, and double-click `Start-UniTable.command` again.
> - **Windows**: If SmartScreen shows *"Windows protected your PC"*, click **More info** -> **Run anyway**.

### Option B: Run from Source (Developers)

Clone the repository and use the one-step launcher (which stores your user data in `~/UniTableData` outside the code directory and opens your browser automatically):

```bash
git clone https://github.com/BIU64/UniTable.git
cd UniTable

# macOS (or double-click start.command in Finder)
./start.command

# Linux / macOS
./start.sh

# Windows (or double-click start.bat)
start.bat
```

You can also start the server manually:

```bash
# macOS / Linux
python3 server.py --open

# Windows (PowerShell / CMD)
py -3 server.py --open
```

By default, `python3 server.py` listens on **`http://127.0.0.1:8768`** and stores data in `./.unitable_data/` (or `UNITABLE_DATA_DIR` / `--data-dir`). An exclusive `.server.lock` prevents two server processes from racing on the same data directory.

### Optional: Install the `unitable` Command
```bash
pip install -e . --no-build-isolation
unitable
```

### Optional: Enable Access-Token Protection
If you share the machine or bind to a non-loopback address (`--host 0.0.0.0`), enable token protection:

```bash
python3 server.py --auth-token my-strong-token
```

Open `http://127.0.0.1:8768` in your browser. UniTable will prompt you for the access token (or you can open `http://127.0.0.1:8768/?token=my-strong-token`, which saves the token to `sessionStorage` and clears it from the address bar).

You can also pass the token via environment variable `UNITABLE_AUTH_TOKEN`.

---

## 3. Connect Your AI Tools or Model APIs (First-Time Onboarding & Workflow Skills)

1. On first launch, UniTable scans installed local AI tools automatically and opens the **Welcome** modal.
   - If a local tool is already signed in, click **Start** to enter the **Global Butler**, which launches the one-time **First-Time Onboarding Setup** Workflow Skill.
   - If zero local tools are signed in yet, enter any cloud/local API key right inside the Welcome modal (saved directly to your local machine, never sent through chat) and click **Test & Connect First AI**.
2. Anytime later, open **Settings -> 4. Tools -> Workflow Skills** (or ask the Global Butler directly) to run guided flows with inline interactive cards for scanning local tools, adding encrypted API keys, binding/rebinding WeChat, or jumping straight to backup/settings panels.
3. For manual model management, open **Settings -> 1. Models & Usage** to scan local tools, add compatible APIs, and toggle visible models.

---

## 4. Create Your First Collaboration Group

1. Click **New Group** in the left sidebar (or ask the **Global Butler** to help draft a team and goal).
2. Set a clear **Goal**, choose a local **Project Folder** (leave blank to auto-create a folder under `~/Documents/UniTable-Workspaces/`), and pick the group members:
   - **Group Owner**: Coordinates the plan, delegates tasks, and summarizes progress.
   - **Specialist Members**: Assign each member a software/model, role preset, and permission tier (`read`, `write`, or `exec`).
   - **Parallel Writers (Optional)**: Enable **Isolated Working Copy** for members editing code simultaneously so their edits do not collide; review diffs and merge in the right-hand panel.
3. Start chatting in the group:
   - Mention `@member_name` to address a specific member, or `@all` for everyone;
   - Use the quick collaboration buttons above the input box for blind independent drafts, pre-edit read-only review, or independent verification;
   - Watch the bottom **Pending Actions** tray for choice cards, dangerous-command approvals, and working-copy merge conflicts.

---

## 5. Review Documents & Inline Annotations

1. Open any file in the right-hand **Project Files** tree.
2. For standard Markdown (`.md`) files, click directly inside the rendered view to edit in place with automatic pre-edit snapshots.
3. Highlight any passage, code line, or chat message to attach one or more inline annotations, then send them together in a single reply.

---

## 6. Clean Startup for Testing or Demos

To start a temporary isolated instance without touching your main `.unitable_data/` directory or scanning local binaries:

```bash
python3 server.py --port 8799 --data-dir /tmp/unitable-demo --skip-boot-scan
```
