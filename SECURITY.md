# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in **UniTable**, please do **not** open a public GitHub issue with exploit details.

Instead, report it privately via **GitHub Security Advisories** ("Security" -> "Advisories" -> "Report a vulnerability" on the repository page). Include:

- A clear description of the vulnerability and its impact;
- Minimal reproduction steps or proof-of-concept request/payload;
- Affected OS, Python version, and commit/release version.

We aim to acknowledge reports within 72 hours and coordinate a fix before public disclosure.

---

## Security Model & Boundaries

UniTable is designed as a **local-first multi-AI collaboration workbench** that binds to `127.0.0.1` (port `8768` by default).

### 1. Local Network & Authentication Protections
- **Loopback enforcement**: When listening on `127.0.0.1`, UniTable checks the `Host` header against loopback addresses and rejects cross-site `Origin` headers to mitigate DNS rebinding and cross-site request forgery from malicious browser tabs.
- **Optional Access Token**: Start with `--auth-token <secret>` (or set `UNITABLE_AUTH_TOKEN` / `SILIU_AUTH_TOKEN`) to require token authentication on all `/api/*` endpoints and `/ws` connections. **Always enable an access token** if you bind `--host` to a non-loopback address (such as a LAN IP).
- **Attachment Sandboxing**: Raw HTML and SVG attachments are served with restrictive sandbox and attachment download headers to prevent same-origin script execution.
- **Debug Endpoints**: Demonstration/debug endpoints are disabled by default and only active when the server process is explicitly launched with `--debug` or `SILIU_DEBUG=1`.

### 2. Three-Tier Member Permissions
Every collaboration group member is assigned an explicit local permission tier:
- `read`: Read-only access within the group workspace (plus explicitly permitted read roots).
- `write`: Can edit files inside the group workspace (or an isolated working copy) with automatic pre-write snapshots and diff/rollback support.
- `exec`: Can run shell commands subject to dangerous-command interception and explicit user approval.

Note that UniTable delegates execution to local AI tools you install and authorize. Always review dangerous command approval prompts before approving, and prefer `read` or isolated working copies for untrusted tasks.

### 3. Local Data & Credential Handling
- Runtime data (SQLite database, backups, memory files, and `external_secrets.json`) is stored locally under `--data-dir` (default `.siliu_data/`, excluded from Git via `.gitignore`).
- Sensitive credential files and SQLite data files are created with owner-only permissions where supported by the OS.
- API keys and external tokens are masked in settings API responses and excluded from diagnostics exports.
- Remote WeChat (OpenClaw official channel) approval and group management commands are restricted to the authenticated owner account.
