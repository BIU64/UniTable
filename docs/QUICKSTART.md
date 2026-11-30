# Unitable Quick Start Guide

This guide walks you through installing, launching, connecting your first AI tool or API, and running your first collaboration group in **Unitable** on **macOS, Linux, or Windows**.

---

## 1. Prerequisites

- **Python 3.10+** (verify with `python3 --version` on macOS/Linux or `py -3 --version` on Windows)
- A modern desktop browser (Chrome, Edge, Safari, or Firefox)
- At least one AI backend:
  - A local AI CLI/client you already use (`Antigravity`, `Codex`, `Claude Code`, `DeepSeek Harness`, `Gemini CLI`, `Hermes Agent`, `OpenClaw`, `OpenCode`, `Grok CLI`, `Qwen CLI`, `Kimi CLI`, `WorkBuddy`, `Doubao Work`), **or**
  - A local model server (`Ollama` on `127.0.0.1:11434/v1` or `LM Studio` on `127.0.0.1:1234/v1`), **or**
  - An API key for `OpenAI`, `Anthropic`, `DeepSeek`, `OpenRouter`, `xAI`, `Volcengine / Doubao`, `Tencent Hunyuan`, or any OpenAI/Anthropic-compatible endpoint.

Unitable has **zero third-party runtime dependencies**, so no `pip install -r requirements.txt` or `npm install` step is needed.

---

## 2. Start Unitable

Clone the repository and run the server:

```bash
git clone https://github.com/BIU64/Unitable.git
cd Unitable

# macOS / Linux
python3 server.py

# Windows (PowerShell / CMD)
py -3 server.py
```

By default, Unitable listens on **`http://127.0.0.1:8768`** and stores local data in `./.siliu_data/`.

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

Open `http://127.0.0.1:8768` in your browser. Unitable will prompt you for the access token (or you can open `http://127.0.0.1:8768/?token=my-strong-token`, which saves the token to `sessionStorage` and clears it from the address bar).

You can also pass the token via environment variable `UNITABLE_AUTH_TOKEN` (or `SILIU_AUTH_TOKEN`).

---

## 3. Connect Your AI Tools or Model APIs

1. Open **Settings** (gear icon at the bottom-left) -> **1. Models & Usage**.
2. Click **Scan Local Software** to auto-detect installed CLI tools, local `Ollama` / `LM Studio` servers, and supported desktop apps.
3. To add a cloud or custom API:
   - Click **Add Compatible API**;
   - Choose a preset (such as `OpenAI API`, `Anthropic Claude API`, `DeepSeek API`, `OpenRouter`, `Ollama`, or `LM Studio`) or enter a custom Base URL;
   - Select the protocol (`OpenAI-compatible` or `Anthropic-compatible`), enter your API key if needed, and click **Test & Save**.
4. Toggle which models you want visible when creating or configuring group members.

---

## 4. Create Your First Collaboration Group

1. Click **New Group** in the left sidebar (or ask the **Global Butler** to help draft a team and goal).
2. Set a clear **Goal**, choose a local **Project Folder** (leave blank to auto-create a folder under `~/Documents/SiLiu-Workspaces/`), and pick the group members:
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

To start a temporary isolated instance without touching your main `.siliu_data/` directory or scanning local binaries:

```bash
python3 server.py --port 8799 --data-dir /tmp/unitable-demo --skip-boot-scan
```
