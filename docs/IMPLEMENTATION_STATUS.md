# Fex Translator — Implementation Status

_Last updated: 2026-12-24 (delivery; source app + desktop launcher verified)_

## Delivered and verified

| Area | State | Evidence |
|---|---|---|
| Desktop GUI (PySide6/Qt Widgets, 8 pages, dark/light/system, animations, RTL) | **Done** | Launched on real `DISPLAY=:0.0`; offscreen GUI tests pass; 16 screenshots in `docs/screenshots/` |
| Application-menu launcher + Desktop shortcut | **Done** | `~/.local/share/applications/fex-translator.desktop`, `~/Desktop/Fex Translator.desktop`; validated; launched via `gtk-launch fex-translator` |
| English→Persian translation (offline, CPU) | **Done** | LocalTranslate official CLI (`dev.ters.LocalTranslate` 0.6.0); real CLI/API/GUI translations verified |
| Translation pipeline (11 stages) | **Done** | `src/fex/pipeline/`; integration tests with real engine pass |
| Persian normalization + ZWNJ | **Done** | 52 tests; real engine output fixed (`نمی‌تونم`, `نگهبان‌ها`, …) |
| Entity/placeholder/name/terminology protection | **Done** | 43 terminology tests; real engine round trips; extra-closer corruption detected/repaired; fallback split translation |
| Style analyzer (percentages sum 100, confidence, expressions, sentences, retrain/eval) | **Done** | 34 tests + real samples; independent of translation |
| Conversational rewriter (6 presets, rule-based) | **Done** | 38 tests; `من قادر به انجام این کار نیستم.` → `من نمی‌تونم این کار رو انجام بدم.`; formal/literary preserved |
| Quality checker (score 0–100, status, warnings, thresholds) | **Done** | 57 tests; real translations checked; critical cap; heuristic method stated |
| SQLite persistence: settings, history, glossary, style examples, stats, corrections, backup | **Done** | 30+ storage tests; default history retention exactly 10; 0/10/25/50/100/unlimited immediate enforcement |
| CLI `fex` | **Done** | `doctor`, `translate`, `analyze-style`, `rewrite`, `check-quality`, `status`, `metrics`, `history`, `glossary`, `style-*`, `telegram`, `serve`, backup/restore/clear; real engine runs verified |
| Local HTTP API | **Done** | Loopback-only FastAPI; live `/health`, `/translate`, `/analyze-style` verified; 31 CLI/API tests; OpenAPI docs; `docs/API.md` |
| Documents: TXT/MD/EPUB/DOCX/PDF/SRT/VTT/ASS/JSON/CSV/PO/XML/YAML, checkpoints/resume/pause/partial | **Done** | 76 document tests pass; 2,000-paragraph synthetic job; `docs/DOCUMENTS.md` |
| Engine layer + manager + optional Argos adapter | **Done** | 66 engine tests; measured benchmark; `docs/ENGINE_RESEARCH.md` |
| TelegramService + secure token setup + security/offline tests | **Done** | 47+ tests; `docs/SECURITY.md`; live reporting transport verified |
| Owner reporting (agent-authored only) | **Done** | `report_to_owner.py` → queue → reporter daemon → PBridge over SOCKS5; old automatic command/file reporting removed |
| GUI tests | **Done** | `tests/test_gui_smoke.py`: 6 passed (8 pages, RTL/LTR, themes, worker, real-engine integration) |
| Full test suite | **516 passed, 1 warning** | `.venv/bin/python -m pytest -q` (154 s) on 2026-12-24 |
| Offline verification | **Done** | Real LocalTranslate + real CLI under `bwrap --unshare-net`; offline history/CLI/API; only Telegram queues |
| Performance benchmarks | **Done** | `docs/PERFORMANCE.md`, `docs/engine_benchmark*.md/json`, `docs/app_benchmark.json` |
| Documentation | **Done** | `README.md`, `docs/{ARCHITECTURE,API,DOCUMENTS,ENGINE_RESEARCH,PERFORMANCE,REPORTING,SECURITY,IMPLEMENTATION_STATUS}.md`, `CHANGELOG.md`, `LICENSE` |
| Git | **Done** | Initialized `main`, baseline + handover commits; final delivery commit |
| Self-contained PyInstaller bundle | **Not built (per user request)** | Build script exists (`scripts/build_app.sh`); user asked for a clickable desktop/search entry instead of a build. Source checkout runs directly. |

## How to open the app

1. **Search/menu:** open the XFCE application menu / Whisker search and type
   **Fex** → click **Fex Translator**.
2. **Desktop:** double-click **Fex Translator** on the Desktop
   (`~/Desktop/Fex Translator.desktop`, marked trusted + executable).
3. **Terminal:** `./run.sh` or `~/Desktop/AI/FexTranslator/run.sh`.
4. **CLI:** `./fex --help` (optional `scripts/install_cli.sh` adds `~/.local/bin/fex`).

The launcher runs the source checkout in `/path/to/FexTranslator`
with its `.venv`. LocalTranslate Flatpak remains installed as the translation
engine; Fex does not modify it.

## Measured results (summary)

- GUI idle: **134.9 MB RSS**, 11 threads, 0–1% idle CPU at 1300×662 on the real display.
- CLI translation peak: **233.9 MB combined** (27.9 MB Fex process + 206.0 MB engine child tree).
- GUI + engine peak (offscreen): **297.1 MB combined**.
- Short translation: median **2.50 s** (CLI service path); 50-segment text with default batch 16: **9.87 s**.
- Cache hit: **25 ms** vs 2.58 s miss.
- Engine: 21.62 MB en→fa model; short call median 2.37 s; 50 segments in one call 2.35 s (21.3 seg/s) — see `docs/PERFORMANCE.md` for full tables and caveats.
- Full suite: **516 passed** in 154 s; offline real-engine/CLI test passed under `bwrap --unshare-net`.

## Reporting configuration (preserved)

- SOCKS5 only: `socks5h://127.0.0.1:10808`; no direct fallback; HTTP proxies refused.
- Owner `0`; group `0`; token `~/.config/fex-translator/telegram_token`
  (0600), never printed. Current reporter daemon is transport-only and running.
- Automatic command/file reporting is retired. `~/.local/bin/bash` → `/usr/bin/bash`.
  Agents/Lead explicitly send human-authored reports via `scripts/report_to_owner.py`.
- Final delivery report was queued as #264. At that moment the local SOCKS5
  proxy on `127.0.0.1:10808` had gone down, so the transport queued it for
  automatic retry (no direct fallback, by design). Earlier owner reports
  (#258/#261) were delivered as Telegram messages 293/296 through SOCKS5.
  When the proxy returns, #264 is delivered automatically. The temporary bot
  token should still be revoked in BotFather after delivery (see
  `docs/SECURITY.md`).

## Remaining limitations

See README "Known limitations": English→Persian only; LocalTranslate Flatpak is
required for the primary engine; Argos is optional/uninstalled; PDF export reflows
RTL text; DOCX inline runs simplified; style/quality are heuristics; Telegram is
optional and requires the SOCKS5 proxy; PyInstaller bundle was not built per user
request.
