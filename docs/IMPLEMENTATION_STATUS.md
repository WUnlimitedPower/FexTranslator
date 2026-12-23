# Fex Translator — Implementation Status

_Last updated: 2026-12-23 (live reporting enabled; team starting)_

## Current state

| Area | Status | Owner |
|---|---|---|
| Workspace inspection, hardware check | Done | Lead |
| LocalTranslate investigation (Flatpak `dev.ters.LocalTranslate` 0.6.0) | Done: official CLI mode works; en→fa model ≈ 21.6 MB | Lead → Agent 2 |
| PBridge inspection | Done: source is `tgbridge/`; compatibility symlink `PBridge/` | Lead |
| Telegram token storage (0600) | Done | Lead |
| PBridge SOCKS5-only routing | Done: `tgbridge/proxy.py`, config + client integration | Lead → Agent 6 review |
| Telegram connection test via SOCKS5 | Done: bot authenticated, test message delivered (message_id 37) | Lead |
| Automatic command reporting | Done: bash wrapper + SQLite queue + reporter daemon + file watcher | Lead |
| Architecture & contracts | Done: `docs/ARCHITECTURE.md`, `src/fex/core/contracts.py` | Lead |
| Project skeleton, pyproject, venv | Done | Lead |
| Vazirmatn font + OFL license | Done | Lead |
| Core pipeline / service | In progress | Lead |
| Engine adapters + benchmarks | Assigned | Agent 2 |
| Persian normalization/terminology/style/rewrite/quality | Assigned | Agent 3 |
| PySide6 GUI | Assigned | Agent 4 |
| Storage, CLI, API | Assigned | Agent 5 |
| Telegram integration (Fex module), security tests, offline tests | Assigned | Agent 6 |
| Documents (all formats + checkpoints) | Assigned | Agent 7 |
| Tests, benchmarks, build, docs | Pending | Lead + team |

## Live Telegram reporting

- Reporter daemon: `scripts/fex_report_daemon.py` (detached; status in
  `~/.local/share/fex-translator/reporter_status.json`).
- Command wrapper: `~/.local/bin/bash` installed from `scripts/fex_bash_wrapper.sh`.
- Queue: `~/.local/share/fex-translator/telegram_outbox.db` (SQLite, mode 0600).
- Proxy: `socks5h://127.0.0.1:20170`; PySocks; no direct fallback.
- Token: `~/.config/fex-translator/telegram_token` mode 0600; never printed.
- Confirmed delivery: Telegram message_id 37 (connection test), 38 (activation
  notice), 39–41 (command reporting smoke tests).
- Commands executed by teammates go through the same wrapper and are reported.

## Next milestones

1. Lead: `FexService`, pipeline, monitoring, cache, resource governor.
2. Agent modules land; Lead reviews and runs integration tests.
3. GUI smoke test + screenshots; document dialog integration.
4. Offline verification, benchmark, Linux bundle, desktop launcher.
5. Final docs, PBridge final report, token-revocation reminder.
