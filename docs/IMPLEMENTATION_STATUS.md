# Fex Translator — Implementation Status

_Last updated: 2026-12-24 (handover; continuation team active)_

## State of the repository

This is a **mid-development continuation**, not a greenfield build. The actual
files and tests are the source of truth.

| Area | State | Owner |
|---|---|---|
| Core contracts, paths, errors, settings schema | Done | Lead |
| Translation pipeline (11 stages), segmentation, cache, resource governor | Implemented; integration testing pending | Lead |
| `FexService` facade | Implemented; adapting to completed storage/language modules | Lead |
| LocalTranslate engine adapter + manager + optional Argos adapter | Implemented; verification/tests/benchmarks in progress | Agent 2 (engine2) |
| SQLite `database.py` + `SettingsManager` | Implemented | Agent 5 (data subagent) |
| History / glossary / style examples / stats / corrections / backup | In progress | Agent 5 |
| CLI `fex` + FastAPI loopback API | In progress | Agent 5 |
| Persian normalization / terminology / style / rewriter / quality | In progress (critical path) | Agent 3 (persian2) |
| PySide6 GUI: theme/fonts/motion foundations | Implemented | Agent 4 (gui subagent) |
| PySide6 app, main window, 8 pages, widgets, icons, screenshots | In progress | Agent 4 |
| Document import/export + long-book checkpoints | In progress | Agent 7 (docs subagent) |
| TelegramService integration + security/offline tests | In progress | Agent 6 (qa subagent) |
| Engine research/tests/benchmarks | In progress | Agent 2 |
| README, architecture, performance, security, API, documents docs | Partial; Lead finalizing | Lead |
| Linux bundle, desktop launcher, icon, install/build scripts | Pending | Lead |
| Full integration tests, offline verification, benchmark, GUI launch | Pending | Lead + team |

## Telegram reporting (updated system)

- **Automatic command/file reporting is retired.** `~/.local/bin/bash` is a
  plain symlink to `/usr/bin/bash`; `scripts/fex_bash_wrapper.sh` is a
  pass-through tombstone. No shell command, test command, git operation, file
  edit or workspace digest is sent to Telegram.
- Agents author their own progress messages and send them explicitly:
  `.venv/bin/python scripts/report_to_owner.py --agent "Agent 3 — Persian Language" "..."`
- `scripts/reporting_common.py` = durable SQLite queue + redaction + dedupe;
  `scripts/fex_report_daemon.py` = transport only (event=`report` rows);
  `tgbridge/` = PBridge transport with SOCKS5-only routing.
- Current working endpoint: `socks5h://127.0.0.1:10808` (the older `20170`
  endpoint is closed; preserved current config instead of reverting it).
- Owner `0`; group `0`; token in
  `~/.config/fex-translator/telegram_token` mode `0600` (never printed).
- Handover report #258 delivered as Telegram message **293** via SOCKS5.
- Legacy queue rows: only `event='report'` is delivered; `purge-legacy` is
  available. `tests/test_reporting.py` is still to be added/verified.

## Handover summary

Working: engine adapter for the installed LocalTranslate Flatpak CLI
(`dev.ters.LocalTranslate` 0.6.0, en→fa model ≈21.6 MB), pipeline scaffolding,
storage DB/settings, theme/font/motion foundations, and the new reporting
transport.

Needed: Persian language subsystem, storage repositories, CLI/API, complete
GUI, documents, engine tests/benchmarks, TelegramService/security/offline tests,
README/LICENSE/CHANGELOG, build/bundle/desktop launcher, full integration and
offline verification, benchmark, GUI launch verification.

## Next milestones

1. Persian subsystem lands; pipeline integration tests pass with real engine.
2. Storage + CLI + API complete; `fex translate` and local API work end-to-end.
3. GUI launches, all pages work, dark/light themes and screenshots verified.
4. Documents round-trip every format; long-book resume/pause verified.
5. Telegram/security/offline tests pass; reporting remains human-authored only.
6. Bundle built, README/docs complete, benchmarks measured, final delivery report.
