# Changelog

All notable changes to **UniTable** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
- Hardened `server.py`, `siliu/policy.py`, `siliu/toolkit.py`, `siliu/followup_engine.py`, `siliu/external_tools.py`, `siliu/memory_engine.py`, and `siliu/workspace.py` against CSRF/DNS rebinding, command injection, path traversal, attachment XSS, non-owner remote approval, secret leakage, and accidental workspace deletion.
- Removed personal local filesystem paths from tracked documentation and unit tests.
