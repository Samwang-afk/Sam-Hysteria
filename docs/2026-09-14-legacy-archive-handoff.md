# Legacy source archive handoff — 2026-09-14

This working tree is preserved on branch `codex/admin-dashboard` as an archive of the early Portal, download-site, status-site and Windows client implementation. It is not the production deployment source.

The canonical repository is `C:\Users\wangm\Documents\ChatGPT\sam-unified-mainline-20260827`. Use its current release report and build handoff for all new builds, releases and server changes.

## Contents retained here

- `backend/portal.py`, `backend/static/portal/`, `backend/PORTAL.md`, and the matching Nginx example retain the United Portal implementation and its local validation script.
- `sites/sams-download/` contains the download-page source and browser check.
- `sites/sams-system-status/` contains the public status site source and its independent build files.
- `windows-client/` retains the older Gen3 UI iteration, browser checks, fonts and native wrapper changes.
- `backend/install*.sh` retain the corresponding early installation logic.

## Excluded intentionally

Build output, installable binaries, browser traces, browser profiles, temporary files, remote attachments, local secrets, database files and credentials are not committed. Those files are not source and may contain private data.

## Safe use

Port a specific reviewed change into the canonical tree, then build and verify it there. Do not deploy this archive as a whole or use it to overwrite the reconciled production backend.
