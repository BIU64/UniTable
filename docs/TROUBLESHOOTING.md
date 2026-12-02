# Troubleshooting Guide

This guide covers common setup, connectivity, security, and cross-platform issues in **UniTable**.

---

## 1. Startup & Connection Issues

### Port `8768` is already in use
- Start on another port:
  ```bash
  python3 server.py --port 8788
  ```
- Or check which local process is holding the port (`lsof -i :8768` on macOS/Linux, `netstat -ano | findstr 8768` on Windows).

### `401 Authentication required` when opening the page
- The server was started with `--auth-token` or `UNITABLE_AUTH_TOKEN` / `SILIU_AUTH_TOKEN`.
- Enter the token in the browser login prompt, or open `http://127.0.0.1:8768/?token=<your-token>` (the UI saves it in `sessionStorage` and removes it from the URL).

### `403 Forbidden` (Host / Origin rejected)
- By default, UniTable binds to `127.0.0.1` and only accepts loopback `Host` (`127.0.0.1`, `localhost`, `[::1]`) and same-origin browser requests.
- If you intend to access UniTable over a LAN IP or custom hostname, start with an explicit `--host` **and** `--auth-token`:
  ```bash
  python3 server.py --host 0.0.0.0 --auth-token your-strong-token
  ```

---

## 2. Local AI Tools & API Issues

### Zero local AI tools detected after clicking "Scan"
- Verify the tool CLI is installed and reachable on your `PATH` (for example `which codex`, `which claude`, `which dsh`, or `where codex` on Windows).
- Run the tool once in a normal terminal to make sure its login session is active (for example `claude auth status` or `codex login`).
- If you do not use local CLI clients, you can run UniTable purely with **Ollama**, **LM Studio**, or any **OpenAI / Anthropic-compatible API** under **Settings -> 1. Models & Usage -> Add Compatible API**.

### Local Ollama / LM Studio not showing models
- Confirm the local server is running (`http://127.0.0.1:11434/v1/models` for Ollama, `http://127.0.0.1:1234/v1/models` for LM Studio).
- Make sure at least one model is pulled/loaded in Ollama (`ollama list`) or LM Studio before rescanning.

### Direct API member returns `400` on tool calls
- Some lightweight or local models do not support OpenAI/Anthropic function-calling `tools`. UniTable automatically retries without `tools` when a provider rejects tool definitions, or you can switch the member to a tool-capable model.

### A member appears stuck during a long turn
- Check the member's progress strip and **Settings -> Diagnostics** for stderr output and timeout records.
- Use the single-member **Stop** button to interrupt only that member without affecting others in the group.

---

## 3. Platform-Specific Notes

### Windows
- Use `py -3 server.py` (or `python server.py`) if `python3` is not mapped.
- Desktop notifications fall back to Windows PowerShell Toast notifications; if PowerShell execution policy restricts scripts, in-browser notifications still work normally.
- macOS-only `.app` bundles (such as macOS Desktop CDP launchers) are skipped automatically on Windows; use CLI clients, local servers (`Ollama` / `LM Studio`), or dual-protocol APIs.

### Linux
- Desktop notifications use `notify-send` when installed (`libnotify-bin` on Debian/Ubuntu); otherwise in-browser notifications remain active.

### macOS
- Desktop notifications use `osascript`. If notifications do not appear, check **System Settings -> Notifications -> Script Editor / Terminal**.

---

## 4. Database, Backups & Reset

### Backing up or migrating your data
- Stop the server and copy your `--data-dir` (default `./.siliu_data/`).
- You can also create and restore backups directly inside **Settings -> General & Backup**. Before restoring a backup, UniTable creates a safety copy of the current database and verifies SQLite integrity.

### Testing with a clean state
- Launch with a temporary directory instead of deleting `.siliu_data/`:
  ```bash
  python3 server.py --port 8799 --data-dir /tmp/unitable-clean --skip-boot-scan
  ```

---

## 5. Running Offline Automated Tests

- Run `python3 -m unittest discover -s tests -p "test_*.py" -v` to execute the full offline test suite without calling external paid models.
