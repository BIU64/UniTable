# Contributing to UniTable

Thank you for your interest in contributing to **UniTable**!

## Core Principles

1. **Zero External Runtime Dependencies**:
   - The backend (`server.py` and `unitable/`) uses only the **Python 3.10+ standard library**.
   - The frontend (`web/`) uses vanilla **HTML, CSS, and JavaScript** with no build step or CDN dependency.
   - Please avoid introducing third-party runtime dependencies unless thoroughly discussed in an issue first.

2. **Cross-Platform Support (macOS, Linux, Windows)**:
   - Avoid hardcoding macOS-only paths or shell commands without Linux/Windows fallbacks.
   - Use `pathlib.Path`, `shutil.which`, and list-form `subprocess` calls (avoid `shell=True`).

3. **Plain Language & Bilingual UI**:
   - Follow [`AGENTS.md`](./AGENTS.md): write UI labels, documentation, and user-facing prompts in clear, everyday language without jargon or exaggerated claims.
   - Keep English and Chinese UI strings in sync inside `web/i18n.js`.

4. **Privacy Hygiene**:
   - Never commit personal home paths (such as `/Users/<name>` or `C:\Users\<name>`), real API keys, tokens, databases (`.db`), or `.unitable_data/` / `versions/` contents.

---

## Development Setup

```bash
git clone https://github.com/BIU64/UniTable.git
cd UniTable

# Start the local workbench (default: http://127.0.0.1:8768)
python3 server.py --skip-boot-scan

# Optional: start with an access token
python3 server.py --auth-token dev-secret --data-dir /tmp/unitable-dev
```

---

## Running Checks Before Opening a PR

Run all offline verification checks locally (these do **not** call paid AI accounts):

```bash
# 1. Python syntax check
python3 -m py_compile server.py unitable/*.py unitable/integrations/*.py

# 2. Frontend JS syntax check (requires Node.js)
node --check web/app.js web/i18n.js web/qr_local.js web/v4_workbench.js

# 3. Full offline unit test suite
python3 -m unittest discover -s tests -p "test_*.py" -v
```

---

## Submitting a Pull Request

1. Fork the repository and create a descriptive branch (`feat/...`, `fix/...`, `docs/...`).
2. Keep changes focused and include unit tests for behavioral changes or bug fixes.
3. Update `README.md` or `docs/` if user-facing behavior or CLI flags change.
4. Fill out the pull request checklist and make sure CI passes.
