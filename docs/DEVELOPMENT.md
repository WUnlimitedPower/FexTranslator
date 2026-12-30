# Fex Translator — Development

This repository is a Python 3.11+ project using a `src/` layout, PySide6/Qt
Widgets for the GUI, FastAPI for the loopback API, and SQLite for local storage.
The LocalTranslate Flatpak is an external runtime dependency; tests that need it
are marked `integration` and skip when it is unavailable.

## Repository layout

```
src/fex/
  core/          shared dataclasses/contracts, settings schema, paths, errors
  pipeline/      segmentation, translation pipeline, cache
  engines/       LocalTranslate + optional Argos adapters, manager
  language/      Persian normalizer, terminology/protector, style analyzer, rewriter, quality
  storage/       SQLite database, settings, history, glossary, stats, style examples, backup
  documents/     format readers/writers and checkpointed long-book jobs
  app/           FexService facade used by GUI/CLI/API
  api/           FastAPI schemas and server
  cli/           `fex` CLI
  gui/           PySide6 app, pages, widgets, themes, icons, workers, demo fixtures
  integrations/  PBridge/Telegram token storage and service facade
tgbridge/        PBridge/TG Bridge transport (SOCKS5-only when sending)
resources/       Vazirmatn fonts, official F-Orbit icon assets
packaging/       desktop template, bundle entry point, fallback icons
scripts/         setup, launcher, reporting, benchmarks, screenshot/OpenAPI/icon tooling
tests/           unit, integration, GUI/offscreen, offline, security and documentation checks
docs/            API, architecture, installation, development, formats, performance, security
```

`PBridge` is a compatibility symlink to `tgbridge/`.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
# primary engine (external):
flatpak install flathub dev.ters.LocalTranslate
```

`scripts/install_deps.sh` automates the venv/install step. Tests use
`.venv/bin/python -m pytest`; no global install is required.

## Running the app locally

```bash
./run.sh                 # GUI
./fex doctor             # engine/db/settings checks
./fex serve --port 8765  # local API
QT_QPA_PLATFORM=offscreen .venv/bin/python -m fex.gui.app   # headless smoke launch
```

The GUI is deliberately built with Qt Widgets only; no QtWebEngine or HTML UI.

## Tests

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -q -m "not integration"   # no Flatpak needed
.venv/bin/python -m pytest tests/test_api_server.py -q
```

Markers: `integration` (real engine/storage), `gui` (Qt; tests set offscreen via
`tests/conftest.py`), `slow` (benchmarks). Offscreen Qt is the default in
`tests/conftest.py`; override `QT_QPA_PLATFORM=xcb` to run on a real display.

Sandbox note: if the runtime directory is read-only, Flatpak may report
`Unable to allocate instance id`. Run real-engine tests with a writable
`XDG_RUNTIME_DIR`:

```bash
mkdir -p .runtime && chmod 700 .runtime
XDG_RUNTIME_DIR="$PWD/.runtime" .venv/bin/python -m pytest -q
```

Key suites:

- `tests/test_api_server.py` — API routes, batch, limits, languages, options,
  glossary override, serialization, explicit-engine failure, concurrency gate,
  plus a real-engine batch integration test.
- `tests/test_openapi_export.py` — committed `docs/openapi.json` equality and
  request-schema/limit checks.
- `tests/test_service.py`, `tests/test_pipeline_integration.py` — real
  `FexService`/pipeline behavior, per-request glossary override, history/stats.
- `tests/test_persian_*.py` — normalization, terminology, style, rewriter,
  quality.
- `tests/test_offline.py` — real translation/CLI under `bwrap --unshare-net`,
  no network path for translation/storage.
- `tests/test_documents_*.py` — every format, checkpoints/resume, large TXT.
- `tests/test_gui_smoke.py` — 8 pages, RTL/LTR, themes, worker translation,
  real-engine integration, official icon usage.
- `tests/test_icon_assets.py` — icon sizes, aspect/source fidelity, SVG wrapper.
- `tests/test_telegram_*`, `tests/test_security_telegram.py`,
  `tests/test_reporting.py` — token handling, SOCKS5/no-fallback, reporting.

## API development

The API is in `src/fex/api/server.py` with Pydantic models in
`src/fex/api/schemas.py`.

- Add/adjust request models and hard limits in `schemas.py`; unknown
  `TranslationOptions` keys are rejected in `_translation_arguments`.
- Translation endpoints call `svc.translate` through `_call_supported` (so
  duck-typed test services can accept a subset of kwargs) inside
  `app.state.translation_gate` (one job at a time).
- Explicit `engine` requests are checked with `_ensure_requested_engine`; never
  remove this without another no-silent-fallback mechanism.
- Error envelopes: `FexError` maps to `{"error": {"type", "message"}}`;
  Pydantic/FastAPI schema errors use the standard `detail`; 413 uses the same
  envelope. Preserve these shapes.
- Add tests in `tests/test_api_server.py` for success, validation, limits,
  errors, and side effects. Update `docs/API.md` and capture a real example if
  useful.

Regenerate and check the OpenAPI document after any route/schema change:

```bash
.venv/bin/python scripts/export_openapi.py
.venv/bin/python scripts/export_openapi.py --check
```

`tests/test_openapi_export.py` fails if `docs/openapi.json` drifts from the app.

## Documentation consistency

- `docs/API.md` is the human API reference; `docs/openapi.json` is generated.
- Docs examples live in `docs/examples/` (captured real responses). If you change
  response shapes, re-capture examples from the running server and update the
  docs. Example:

  ```bash
  ./fex serve --port 8765 &
  curl -sf -X POST http://127.0.0.1:8765/translate \
    -H 'Content-Type: application/json' \
    -d '{"text":"Hello, how are you?","style":"natural","save_history":false}' \
    > docs/examples/translate-response.json
  ```

- Keep `README.md` factual: no invented badges/statistics. Performance numbers
  must cite `docs/PERFORMANCE.md`; the screenshots in `docs/screenshots/` are
  generated UI previews (DemoService fixtures) from
  `scripts/make_screenshots.py`, not benchmark evidence.

## Icons and screenshots

The official icon source is `F-Orbit Global Translator Icon.png` at the repo
root. `scripts/generate_icons.py` preserves aspect ratio/alpha and writes:

- `resources/icons/fex-{16,24,32,48,64,128,256,512}.png` + `fex.png`
- `packaging/icons/fex-{16,...,512}.png`
- self-contained SVG wrappers (`resources/icons/fex.svg`,
  `packaging/fex-icon.svg`) embedding the 512 PNG

Run after replacing the source artwork:

```bash
.venv/bin/python scripts/generate_icons.py
scripts/install_desktop.sh --source    # refresh hicolor/menu/desktop
QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/make_screenshots.py
```

`src/fex/gui/icons.py` loads all PNG sizes for `QIcon`; `install_desktop.sh`
installs every size for launchers/taskbar/tab switchers.

## Benchmarks and measurements

```bash
.venv/bin/python scripts/bench_engine.py   # engine-only (~90 s), writes JSON/table
.venv/bin/python scripts/bench_app.py      # FexService + pipeline, disposable profile
```

Record machine/load context and use medians; write results to
`docs/PERFORMANCE.md` and the JSON/table files. Do not present demo screenshot
values as measurements.

## Persian/language modules

- `src/fex/language/normalization/` preserves protected spans and fixes ZWNJ,
  Arabic letters, punctuation and spacing.
- `src/fex/language/terminology/` masks glossary/names/placeholders/URLs/code and
  verifies restoration; extra closing delimiters are detected and repaired.
- `src/fex/language/style/` has the analyzer, markers, rewriter and corpus.
- `src/fex/language/quality/` has the heuristic checker (`local-heuristics-v1`).

When changing these, run `tests/test_persian_*.py`, the pipeline/service tests,
and real-engine tests (with `XDG_RUNTIME_DIR` if sandboxed).

## Storage, CLI and documents

- Storage uses SQLite WAL; history retention is exactly 10 by default and options
  are `0/10/25/50/100/-1`, enforced immediately. See `tests/test_storage_*`.
- The CLI is in `src/fex/cli/main.py` (`main(argv, service=None)` is injectable).
- Documents live in `src/fex/documents/`; checkpoints are atomic and contain
  translated units only. See `docs/DOCUMENTS.md` and `tests/test_documents_*`.

## Security and optional Telegram reporting

- Never print, log, commit or send the Telegram bot token or private config.
  Tokens live in `~/.config/fex-translator/telegram_token` (`0600`); owner/group
  IDs are local configuration (public defaults are `0`).
- Keep Telegram transport SOCKS5-only with no direct fallback; the reporter
  daemon is transport-only and queues when the proxy is down.
- Automatic command/file reporting is retired; reports are explicit,
  human/agent-authored messages (`scripts/report_to_owner.py`). See
  `docs/REPORTING.md` and `docs/SECURITY.md`.
- Before publishing a change, scan the worktree and history for token-shaped
  values and private identifiers; `.env`, `data/`, databases, model weights,
  tokens and build outputs are gitignored.

## Code style

- Python 3.11+ typing, `from __future__ import annotations`, 100-column target
  (ruff config in `pyproject.toml`).
- Keep changes scoped, preserve existing behavior and public contracts, and add
  regression tests for fixes. Run the full suite before release.
