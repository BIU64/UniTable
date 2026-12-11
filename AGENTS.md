# UniTable Contributor & Agent Collaboration Guidelines

This repository follows clear, plain-language engineering and writing rules for both human contributors and coding agents.

## 1. Plain Language Over Jargon
- Write documentation, UI copy, error messages, and agent prompts in clear, everyday English or Chinese.
- Avoid invented buzzwords, pompous role titles (e.g., "Chief Architect", "Senior Expert"), or exaggerated marketing claims ("100%", "instant", "zero latency", "perfect"). State concrete conditions and verifiable behavior instead.
- Keep user-facing explanations separate from low-level database schemas, internal API payloads, and CLI flags—put developer details in dedicated technical sections or `docs/ARCHITECTURE.md`.

## 2. Engineering Boundaries
- **Zero external runtime dependencies**: Keep `server.py` and `unitable/` on the Python 3.10+ standard library, and keep `web/` on vanilla HTML/CSS/JavaScript with no build step or external CDN links.
- **Unified architecture over single-case patches**: Do not solve systemic gaps by hardcoding per-feature state lines into prompts or adding one-off special cases for a single flow. Design shared, extensible mechanisms (such as event buses, registries, and generic dispatchers) so new channels, tools, and Workflow Skills plug in cleanly without patching core prompt builders.
- **Cross-platform by default (macOS, Linux, Windows)**: Use `pathlib.Path`, `shutil.which`, and list-form subprocess arguments (never `shell=True` for untrusted input). Provide safe fallbacks for OS-specific features such as desktop notifications or app launchers.
- **Security first**: Enforce workspace path boundaries via `Path.is_relative_to`, keep loopback `Host`/`Origin` and auth-token guards intact, never return unmasked API keys or tokens in API responses, and never bypass permission tiers (`read` / `write` / `exec`).
- **Bilingual UI parity**: Whenever adding or changing UI copy in `web/index.html`, `web/app.js`, or `web/v4_workbench.js`, keep English and Chinese translations aligned in `web/i18n.js`.

## 3. UI Design Order
Before modifying any page or modal:
1. Define the page's primary purpose and move low-frequency or diagnostic controls out of the primary view (into collapsible sections or `--debug` mode).
2. Walk through the real user flow (entry point -> first glance -> action -> feedback -> next step).
3. Keep only controls that directly serve that flow, avoiding duplicate settings across panels.
4. Test empty states (zero connected tools), normal daily usage, and narrow screens (`< 960px`).

## 4. Privacy & Documentation Hygiene
- **Never commit personal data or internal drafts**: Do not leave personal home directories (such as `/Users/<name>` or `C:\Users\<name>`), real API keys, tokens, `.unitable_data/`, `.dev_data/`, `versions/`, `docs/v5.0/`, or `.db` files in tracked code, docs, or tests.
- **Keep docs and tests in sync**: If you change CLI flags, supported providers, security behavior, Workflow Skills, or built-in prompts, update `README.md`, `docs/`, and the corresponding unit tests in the same PR.

## 5. Required Local Verification Before Merging
Run these offline checks before opening a pull request (none of them call paid AI accounts):

```bash
python3 -m py_compile server.py unitable/*.py unitable/integrations/*.py
node --check web/app.js web/i18n.js web/qr_local.js web/v4_workbench.js
python3 -m unittest discover -s tests -p "test_*.py" -v
```
