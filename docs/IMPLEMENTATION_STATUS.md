# Fex Translator — Release Status

_Last verified: 2026-12-31_

## Summary

Fex Translator 1.0.0 is a working offline English→Persian desktop application,
CLI and local HTTP API for Linux/X11. Translation runs through the installed
LocalTranslate Flatpak CLI; the application never calls a cloud service.

## Verified functionality

| Area | Status | Evidence |
|---|---|---|
| PySide6 GUI (8 pages, dark/light/system, RTL/LTR, animations) | Working | Real-display launch verified; offscreen GUI tests; screenshots in `docs/screenshots/` |
| Official F-Orbit application icon | Working | Generated 16–512 px PNGs + SVG wrapper; Qt/GTK install checks; icon assets tests |
| Translation pipeline (protection, normalization, rewrite, style, quality) | Working | Real engine + CLI/API/GUI verified |
| Persian terminology/protector | Working | 43 tests; damaged tokens and extra closers detected/repaired |
| Normalization | Working | 52 tests; ZWNJ/Arabic letters/punctuation preserved tokens |
| Style analyzer | Working | 34 tests; percentages sum to 100 |
| Conversational rewriter | Working | 38 tests; six presets; formal/literary preserved |
| Quality checker | Working | 57 tests; transparent heuristic; critical cap |
| SQLite storage (history default 10, glossary, stats, backup) | Working | Storage suites; immediate retention |
| CLI (`fex`) | Working | Real `translate`, `analyze-style`, `rewrite`, `status`, `doctor`, `serve` verified |
| Local API | Working | `/translate`, `/translate/batch`, validation/limits/concurrency; OpenAPI committed |
| Documents | Working | 76 tests; 13 formats; checkpoints/pause/resume; 2,000-paragraph job |
| Engine adapters | Working | LocalTranslate real; Argos optional adapter (not installed) |
| Optional Telegram transport | Working | SOCKS5-only, local config, no fallback; token never committed |
| Offline | Verified | Real LocalTranslate + CLI under `bwrap --unshare-net`; no network for translation |
| Tests | **529 passed** | `XDG_RUNTIME_DIR="$PWD/.runtime" .venv/bin/python -m pytest -q` (98.6 s, 1 third-party warning) |
| Documentation | Complete | README, API, Architecture, Installation, Development, Documents, Performance, Security, Reporting, Engine Research, CHANGELOG, OpenAPI |

## Measured performance (summary)

- GUI idle (real display, 1300×662): **134.9 MB RSS**, 11 threads, ~0–1 % idle CPU.
- CLI service + engine peak: **233.9 MB combined** (27.9 MB Fex + 206.0 MB engine).
- GUI + engine offscreen peak: **297.1 MB combined**.
- Short CLI-service translation: median **2.50 s**; cache hit **25 ms**.
- 50-segment text with default batch 16: **9.87 s**; engine-only 50-in-one-call: **2.35 s**.
- Model: LocalTranslate en→fa Firefox Translations, **21.62 MB**; loaded per call.

Details and caveats: [`PERFORMANCE.md`](PERFORMANCE.md), `app_benchmark.json`,
`engine_benchmark*.json/md`.

## API

Implemented endpoints (23 paths): health/status/metrics; single and batch
translation; analyze-style/rewrite/check-quality; glossary CRUD/export/import;
history CRUD/count/retention; style examples/train/evaluate; settings
get/update/reset; Telegram status. See [`API.md`](API.md) and
[`openapi.json`](openapi.json).

Batch limits: 20 items, 50,000 total characters, 20,000 per text, 256 KiB body;
translation jobs serialized; unsupported language pairs and unavailable explicit
engines rejected; per-request glossary overrides supported. Full details and
error codes in [`API.md`](API.md).

## Launch

```bash
./run.sh                # GUI
./fex --help            # CLI
./fex serve             # API at http://127.0.0.1:8765
scripts/install_desktop.sh --source   # menu + desktop shortcut
```

## Privacy and configuration

- Data: `~/.local/share/fex-translator/`; config: `~/.config/fex-translator/`.
- Telegram owner/group IDs and proxy are local configuration; public defaults
  are `0` and a SOCKS5 URI. No personal IDs or tokens are in the repository or
  its published history.
- `.env`, `data/`, databases, tokens, model weights and builds are gitignored;
  `.env.example` contains placeholders only.
- Optional Telegram delivery is SOCKS5-only with no direct fallback and an
  offline queue. Revoke any development bot token with BotFather if it was ever
  shared (see [`SECURITY.md`](SECURITY.md)).

## Known limitations

- English → Persian only; LocalTranslate Flatpak required for the primary engine.
- Argos is optional and not installed/benchmarked here.
- PDF export reflows RTL text; DOCX inline run formatting is simplified.
- Style/quality are heuristics, not a grammar oracle.
- `context`/`custom_instruction` have no effect with the bundled adapter; the
  HTTP API is synchronous without streaming/cancellation.
- `/docs` Swagger UI assets come from a CDN; `/openapi.json` is local.
- GUI verified on X11/XFCE; Wayland not specifically tested.
- Self-contained PyInstaller bundle is optional and not part of this release.
