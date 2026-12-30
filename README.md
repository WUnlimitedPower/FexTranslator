# Fex Translator

**Private, offline English → Persian translation for games, books and technical text.**

Fex Translator is a Linux desktop application, CLI and local API built around the
installed **LocalTranslate** engine (Firefox Translations en→fa models). It
combines neural machine translation with terminology protection, Persian
normalization, conversational rewriting, style analysis and an independent
quality check — all on the local CPU, with no cloud APIs and no internet
connection required for translation.

![Fex Translator translator workspace](docs/screenshots/translator-dark.png)

More UI screenshots: [docs/screenshots/](docs/screenshots/).

## Highlights

- **Offline and CPU-first** — no GPU, no cloud AI and no API keys. The
  LocalTranslate model is loaded per call and released; no model stays resident.
- **Protected meaning** — names, glossary terms, placeholders such as
  `[[FEX_0]]` / `{player_name}`, numbers, URLs, emails, code spans and
  HTML/XML tags are masked before translation and verified/restored afterwards.
  Damaged placeholders are detected and repaired with a split-translation
  fallback instead of silently losing content.
- **Persian-aware output** — ZWNJ and spacing fixes, Arabic yeh/kaf
  normalization, Persian punctuation, RTL editors and six style presets.
- **Conversational rewriter** — deterministic formal→natural rewriting; for
  example `من قادر به انجام این کار نیستم.` becomes
  `من نمی‌تونم این کار رو انجام بدم.` at `natural`.
- **Independent style analysis and quality checks** — percentage distribution,
  confidence, detected expressions, per-sentence ranking; a 0–100 quality score
  with concrete warnings and issues. Neither one is a grammar oracle, and
  quality never auto-approves from a high colloquial percentage.
- **Eight desktop pages** — Translator, Style Analyzer, Quality Checker,
  Terminology, History, Dashboard, Settings, About; dark, light and follow-system
  themes; RTL/LTR editors; reduced-motion support.
- **Documents and long books** — TXT, Markdown, EPUB, DOCX, PDF text layer, SRT,
  VTT, ASS, JSON, CSV, PO, XML and YAML; checkpointed jobs with pause, resume and
  partial export.
- **History and glossary** — SQLite persistence, default history retention of
  exactly **10** records, editable glossary with JSON/CSV import/export.
- **Local API** — loopback-only FastAPI server with single and batch
  translation, OpenAPI docs, request limits and serialized engine jobs.
- **Optional Telegram notifications** — explicit owner-authored reports over a
  SOCKS5 proxy with no direct fallback and an offline queue. Disabled by
  default; not part of translation.

## Technology and architecture

| Layer | Implementation |
|---|---|
| GUI | PySide6 / Qt Widgets (no QtWebEngine) |
| Translation engine | LocalTranslate Flatpak `dev.ters.LocalTranslate` official CLI; optional Argos adapter |
| Pipeline | validate → segment → pre-normalize → protect → local MT → restore/verify/retry → Persian normalize → rewrite → style analysis → quality → assemble |
| Language | terminology/protector, normalization, style analyzer, rewriter, quality checker |
| Storage | SQLite (WAL) with settings, history, glossary, style examples, stats, corrections, backup/restore |
| Documents | TXT/MD/EPUB/DOCX/PDF/SRT/VTT/ASS/JSON/CSV/PO/XML/YAML, checkpoints |
| Interfaces | PySide6 GUI, `fex` CLI, loopback FastAPI, Python service facade |
| Optional transport | PBridge/TG Bridge over SOCKS5 for explicit owner reports |

The engine is used only through its official CLI. Calls are serialized and the
model is loaded per short-lived CLI process, so choosing a small batch is a
memory/latency trade-off. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Requirements

- Linux (developed and verified on Linux Mint 22.3 / XFCE, X11)
- Python **3.11+** (3.12 tested)
- **LocalTranslate Flatpak**:
  `flatpak install flathub dev.ters.LocalTranslate`
- Python dependencies in `pyproject.toml` (PySide6-Essentials, FastAPI,
  Uvicorn, SQLite via stdlib, PySocks, document libraries)
- ~8 GB RAM recommended; a dedicated GPU is not required
- No internet connection for translation; only the optional Telegram transport
  uses the network (through the configured SOCKS5 proxy)

The en→fa Firefox Translations model is **21.62 MB** (17.14 MB model + 3.63 MB
lexicon + 0.84 MB vocab) and is managed by the LocalTranslate Flatpak; Fex does
not redistribute it. Argos Translate is an optional, uninstalled extra.

## Quick start

```bash
git clone https://github.com/WUnlimitedPower/FexTranslator.git
cd FexTranslator

# One-time environment + LocalTranslate installation:
scripts/install_deps.sh
flatpak install flathub dev.ters.LocalTranslate   # if not installed yet

# Launch the GUI:
./run.sh
```

`scripts/install_deps.sh` creates `.venv` and installs `.[dev]`. To add a
clickable application-menu entry and desktop shortcut:

```bash
scripts/install_desktop.sh --source
```

Then search **Fex** in the XFCE menu or click **Fex Translator** on the Desktop.
`./fex --help` shows the CLI; `scripts/install_cli.sh` adds `~/.local/bin/fex`.

Optional self-contained Linux bundle (PyInstaller one-dir + tar.gz):

```bash
scripts/build_app.sh
```

The bundle still requires the external LocalTranslate Flatpak.

## CLI quick start

```bash
./fex doctor                       # environment/engine/database checks
./fex translate "Hello, how are you?"
./fex translate --style conversational "The guards are coming!"
./fex analyze-style "سلام! حالت چطوره؟"
./fex rewrite --style natural "من قادر به انجام این کار نیستم."
./fex check-quality "I can't do this." "من نمی‌تونم این کار رو انجام بدم."
./fex serve --port 8765            # local API
```

Translation results are structured; `--json` prints stable machine-readable
JSON. Use `./fex translate --input book.epub --output book.fa.epub` for documents.
See [`docs/DOCUMENTS.md`](docs/DOCUMENTS.md).

## Local API quick start

```bash
./fex serve --port 8765
curl -s http://127.0.0.1:8765/health
```

Single translation:

```bash
curl -s http://127.0.0.1:8765/translate \
  -H 'Content-Type: application/json' \
  -d '{"text":"Hello, how are you?","style":"natural"}'
```

Batch translation:

```bash
curl -s http://127.0.0.1:8765/translate/batch \
  -H 'Content-Type: application/json' \
  -d '{"texts":["Welcome to the guild, traveler.","The guards are coming!"],"style":"natural"}'
```

The server binds to `127.0.0.1` only, has no CORS middleware, serializes engine
jobs and rejects oversized/invalid requests with explicit errors. Full request
and response schemas, real examples, limits, error codes, timeouts, Python
examples and security notes: [`docs/API.md`](docs/API.md). The generated
OpenAPI document is [`docs/openapi.json`](docs/openapi.json).

## Documents

```bash
./fex translate --input chapter.epub --output chapter.fa.epub
./fex translate --input subs.srt --output subs.fa.srt
```

Long jobs write atomic checkpoints, can be paused/resumed, and support partial
export. Format notes and limitations: [`docs/DOCUMENTS.md`](docs/DOCUMENTS.md).

## Data, privacy and security

- Data: `~/.local/share/fex-translator/` (SQLite database, caches, jobs).
- Settings/secret config: `~/.config/fex-translator/` (`0700`); optional
  Telegram token file `0600`.
- Override locations with `FEX_DATA_DIR`, `FEX_CONFIG_DIR`, `FEX_CACHE_DIR`.
- Translation text and document content are never sent to any cloud service and
  are not logged by the API. History and stats stay local; history retention is
  configurable and defaults to 10 records.
- The API is local-only and unauthenticated by design; do not expose it.
- The optional Telegram transport is forced through SOCKS5 with no direct
  fallback, and its token is never printed, logged or committed. See
  [`docs/SECURITY.md`](docs/SECURITY.md) and [`docs/REPORTING.md`](docs/REPORTING.md).
- `.env.example` lists supported environment variables with placeholders only;
  `.env`, databases, model weights, tokens and build outputs are gitignored.

## Testing

```bash
.venv/bin/python -m pytest -q
```

Integration tests automatically skip when LocalTranslate is unavailable. For
isolated/sandboxed runs where the default runtime directory is read-only, set a
writable `XDG_RUNTIME_DIR` (for example `XDG_RUNTIME_DIR="$PWD/.runtime"`).
The suite covers the pipeline, Persian language modules, engine adapters,
storage, CLI, API (batch, limits, language/option validation, concurrency),
documents, GUI (offscreen Qt), offline operation (`bwrap --unshare-net`), the
OpenAPI export and the official icon assets. Real-engine/CLI tests are marked
`integration`.

Useful checks:

```bash
.venv/bin/python -m pytest -q -m "not integration"   # no Flatpak required
.venv/bin/python scripts/export_openapi.py --check
.venv/bin/python scripts/bench_app.py
```

## Measured performance

Measured on the target-class machine (Intel Core i5-6500, 8 GB RAM, Linux Mint
22.3, shared desktop, high background load); treat medians as indicative, not a
clean-room benchmark. Full methodology and tables:
[`docs/PERFORMANCE.md`](docs/PERFORMANCE.md).

| Metric | Measured |
|---|---:|
| GUI idle RSS (real display, 1300×662) | **134.9 MB**, 11 threads, ~0–1 % idle CPU |
| CLI service + engine peak combined RSS | **233.9 MB** (27.9 MB Fex + 206.0 MB engine) |
| GUI + engine peak combined (offscreen) | **297.1 MB** |
| Short translation (CLI service path) | median **2.50 s** |
| 50-segment text, default batch 16 | **9.87 s** (5.06 seg/s); cache hit **25 ms** |
| Engine, 50 segments in one call | **2.35 s** (21.3 seg/s) |

## Known limitations

- **English → Persian only.** Other language pairs are not implemented; an
  explicit unsupported pair is rejected.
- **LocalTranslate Flatpak is required** for the primary engine. Argos is an
  optional adapter, not installed by default.
- PDF export reflows translated text instead of reproducing the original page
  layout; DOCX inline run formatting is simplified.
- Style percentages and the quality score are transparent heuristics, not a
  grammatical oracle.
- Context/custom-instruction options are accepted for compatibility but have no
  effect with the bundled LocalTranslate adapter; the HTTP API is synchronous
  (no streaming/cancellation) and has no persistent queue.
- Telegram reporting is optional and requires a local SOCKS5 proxy; when the
  proxy is down, reports remain queued.
- The GUI has been exercised on Linux/X11; Wayland is not specifically tested.

## Documentation

- [`docs/INSTALLATION.md`](docs/INSTALLATION.md) — requirements, setup, launcher, bundle, troubleshooting
- [`docs/API.md`](docs/API.md) — local HTTP API, schemas, real examples, limits, security
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — components, pipeline, data flow, design decisions
- [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) — repository layout, tests, docs/OpenAPI/icon tooling
- [`docs/DOCUMENTS.md`](docs/DOCUMENTS.md) — document formats, checkpoints, resume
- [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md) — benchmarks and memory/CPU methodology
- [`docs/ENGINE_RESEARCH.md`](docs/ENGINE_RESEARCH.md) — engine/model selection, licenses, benchmarks
- [`docs/SECURITY.md`](docs/SECURITY.md) — threat model, token handling, SOCKS5 guarantees
- [`docs/REPORTING.md`](docs/REPORTING.md) — optional explicit owner reporting
- [`docs/openapi.json`](docs/openapi.json) — generated OpenAPI 3.1 document
- [`CHANGELOG.md`](CHANGELOG.md) — release history

## License and credits

Fex Translator is released under the **MIT License** — see [`LICENSE`](LICENSE).
Created by **Unlimited Power (UP)**.

The external LocalTranslate application is **GPL-3.0-only**; the bundled Firefox
Translations en→fa model is **MPL-2.0**. Fex Translator uses LocalTranslate only
through its official CLI and does not bundle its code or model weights. License
details and upstream attribution are in
[`docs/ENGINE_RESEARCH.md`](docs/ENGINE_RESEARCH.md). The interface uses the
Vazirmatn font (SIL Open Font License; license file in `resources/fonts/`) and
the project's official F-Orbit artwork.
