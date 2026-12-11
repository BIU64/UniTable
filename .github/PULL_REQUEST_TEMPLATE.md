## Summary
Briefly describe what this PR changes and why.

## Type of change
- [ ] Bug fix
- [ ] New feature / integration
- [ ] Documentation update
- [ ] Security hardening
- [ ] Refactor / cleanup

## Verification checklist
- [ ] `python3 -m py_compile server.py unitable/*.py unitable/integrations/*.py` passes
- [ ] `node --check web/app.js web/i18n.js web/qr_local.js web/v4_workbench.js` passes
- [ ] `python3 -m unittest discover -s tests -p "test_*.py"` passes
- [ ] No personal paths (`/Users/...`, `C:\Users\...`), secrets, or `.unitable_data/` files included
- [ ] Bilingual UI labels (`web/i18n.js`) and documentation updated where applicable
