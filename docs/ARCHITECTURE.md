# Fex Translator — Architecture

Fex Translator is a local, offline English → Persian translation system for
Linux desktops. A single Python service facade powers three interfaces — a
PySide6/Qt Widgets desktop app, the `fex` CLI, and a loopback FastAPI server —
and all translation runs through the installed LocalTranslate CLI on the local
CPU. The optional Telegram bridge is transport for explicit owner reports only;
it is not part of translation.

## 1. Design principles

1. **Offline translation.** No cloud AI, no translation uploads, no model
   download by Fex. LocalTranslate Flatpak and its en→fa Firefox Translations
   model (21.62 MB) are the primary engine. Argos Translate is an optional
   adapter.
2. **CPU-first.** No GPU requirement. The engine calls are serialized; one
   model call runs at a time. Batch size is bounded and configurable.
3. **Never lose source meaning.** Names, glossary terms, placeholders, numbers,
   URLs, emails, paths, code spans and HTML/XML tags are masked before MT and
   verified/restored after. Missing or damaged placeholders trigger retries
   with an alternate token style and, if needed, a split-translation fallback.
4. **Honest quality signals.** Style percentages and the quality score are
   independent, transparent heuristics; the quality score never auto-approves a
   translation from a high colloquial percentage.
5. **Local privacy.** SQLite history/glossary/settings stay under the user's
   home. No translation content is logged by the API or sent to Telegram by
   default. The optional transport is SOCKS5-only with no direct fallback.
6. **No silent engine substitution.** `auto` may resolve to an available
   engine and reports which one ran; an explicitly requested engine that is
   unavailable is rejected (API: 503).

## 2. Component map

```
┌──────────────────────────── interfaces ────────────────────────────┐
│  PySide6 GUI (pages/, widgets/, themes/, workers/)                 │
│  CLI (cli/main.py: translate, analyze-style, rewrite, serve, ...)  │
│  Loopback API (api/server.py, api/schemas.py)                      │
└───────────────────────────────┬────────────────────────────────────┘
                                │ FexService (app/service.py)
┌───────────────────────────────▼────────────────────────────────────┐
│ TranslationPipeline (pipeline/translation.py)                      │
│   segmenter → protector → engine → restore/verify → normalize →    │
│   rewriter → style analyzer → quality checker → assemble           │
├───────────────────────┬───────────────────────┬────────────────────┤
│ engines/              │ language/             │ storage/           │
│ LocalTranslate CLI    │ terminology/          │ SQLite (WAL)       │
│ Argos (optional)      │ normalization/        │ settings/history/  │
│ EngineManager         │ style/ (analyzer,     │ glossary/stats/    │
│ (serialized calls)    │  rewriter, markers)   │ style_examples/    │
│                       │ quality/              │ corrections/backup │
├───────────────────────┴───────────────────────┴────────────────────┤
│ documents/ (formats, jobs, checkpoints)   integrations/pbridge/    │
│                                           optional Telegram facade │
└────────────────────────────────────────────────────────────────────┘
```

`FexService` is the single facade; GUI, CLI and API do not call the engine or
SQLite directly for translation workflows. `PBridge` is a compatibility symlink
to `tgbridge/`.

## 3. Translation pipeline

Implemented in `src/fex/pipeline/translation.py` with structure-preserving
segmentation in `pipeline/segmenter.py`.

1. **Validate** — non-empty input, NUL-byte rejection, configured maximum length.
2. **Segment** — paragraphs, Markdown prefixes/headings/code fences, subtitles,
   sentence units and protected raw blocks are separated while preserving
   blanks and structure.
3. **Pre-normalize English** — whitespace/entity-safe cleanup.
4. **Protect** — each segment is processed by `TermProtector`: glossary entries
   (target substitution or `preserve`), names, placeholders (common
   `{name}`/`{{name}}`/`%s` styles), numbers, URLs/emails, Markdown/code spans,
   HTML/XML tags and game codes become tokens. Default token style is
   `[[FEX_n]]`; alternates `{{FEX_n}}` and `⟦FEX_n⟧` are used on retry.
5. **Local MT** — `EngineManager.translate_batch` sends segments in bounded
   batches (default 16, max 32; lower under low-memory conditions). The
   LocalTranslate CLI process loads the model, translates and exits.
6. **Restore & verify** — tokens are restored; each protection report must be
   complete. On mismatch the pipeline retries with an alternate token style; if
   the engine cannot preserve the tokens, it translates around protected spans
   and reassembles the original identifiers. Extra closing delimiters such as
   `[[FEX_0]]]` are detected, repaired and flagged (`ok=False`), not silently
   accepted. Missing/corrupt identifiers are reported and quality-penalized.
7. **Persian normalization** — `language/normalization` fixes Arabic
   yeh/kaf, ZWNJ/spacing, Persian punctuation and digits while preserving
   protected spans.
8. **Style rewriting** — `PersianRewriter` applies deterministic register rules
   for six presets (`natural`, `conversational`, `strongly_colloquial`,
   `neutral`, `formal`, `literary`) and records `RewriteChange` entries. It
   masks protected terms and avoids over-rewriting formal/literary targets.
9. **Style analysis** — independent `StyleAnalyzer` classification with
   percentages summing to 100.0, confidence, detected expressions and
   per-sentence scores. It never controls the rewritten text.
10. **Quality assessment** — `QualityChecker` returns a 0–100 score, status
    (`acceptable` / `needs_review` / `not_acceptable`), checks, issues and
    metrics (empty output, missing sentences, untranslated English, punctuation,
    placeholders, protected items, terminology, repeated words, structure,
    suspicious content, style match, normalization, coverage). Critical issues
    cap the score; the result is stored with the translation.
11. **Assemble** — translate units are reassembled around raw/code/prefix
    structure. Blank lines, Markdown fences, subtitles and layout are preserved.

The pipeline also emits progress events, timings (`timings_ms`), counts,
segment records, warnings and optional cache hits.

### Caching

`TranslationCache` is an in-memory LRU (default 256 entries) keyed by source
segment + options + glossary/protection inputs. Cached results bypass the engine
but still pass through normalization/rewrite/style/quality as appropriate. The
cache never stores documents or files; it is process-local and cleared on exit.

## 4. Engine layer

- `engines/localtranslate.py` — official Flatpak CLI adapter:
  `flatpak run --command=localtranslate dev.ters.LocalTranslate --from en --to fa`.
  It reads model metadata, limits lines per call, serializes calls, enforces a
  timeout (`20 s + 0.1 s × lines + chars/500`, max 600 s), kills its process
  group on timeout and validates batch output counts. No Flatpak sandbox escape
  or GUI automation.
- `engines/argos.py` — optional Argos Translate adapter; not installed by
  default and not benchmarked. It implements the same contract when an
  argostranslate installation and en→fa package exist.
- `engines/manager.py` — registry/order (`localtranslate` → optional `argos`),
  resolution, last-requested/last-resolved tracking and a call lock. `auto`
  chooses the first available engine and reports it; explicit availability
  checks and strict resolution prevent silent fallback where callers require it.
- `engines/base.py` — contracts and option normalization.

The engine reports `supports_context=False`; LocalTranslate has no context
conditioning. `context`/`custom_instruction` are carried in options for
forward compatibility but do not alter current output.

## 5. Language subsystem

- `language/persian/` — shared Persian helpers/glossary: Arabic→Persian
  mapping, ZWNJ, digits, sentence/word splitting, normalization-for-matching.
- `language/terminology/` — `TermProtector` masking and verification. Handles
  overlapping/compound terms, case sensitivity, `preserve`, and damaged-token
  detection.
- `language/normalization/` — Persian normalizer that preserves tokens, URLs,
  code, numbers and Markdown; fixes ZWNJ/plural/ezafe spacing and punctuation.
- `language/style/` — marker lexicons, analyzer, corpus and rewriter. The
  analyzer is a compact perceptron/feature model; the rewriter is deterministic
  rules with protected-term masking.
- `language/quality/` — heuristic checker (`local-heuristics-v1`). It explicitly
  states its method and does not claim to be a grammar oracle.

## 6. Storage

`storage/database.py` opens SQLite in WAL mode with foreign keys and a versioned
schema. Repositories: settings, history, glossary, style examples, stats,
corrections and backup.

- Data dir default `~/.local/share/fex-translator/` (`0700`, DB `0600`).
- Config dir default `~/.config/fex-translator/` (`0700`).
- History retention default **10**; values `0`, `10`, `25`, `50`, `100`, `-1`
  (unlimited); enforced immediately on insert/settings change. `0` disables
  history; stats remain.
- Glossary defaults are seeded once (36 terms); CRUD/search/JSON+CSV
  import/export, `preserve`, `case_sensitive`, category, notes, enabled.
- Stats are independent of history (deleting history does not erase totals).
- Backup/restore covers settings/glossary (+optional history/style/corrections)
  and SQLite backup; clear-data can keep or remove settings.
- No translation content is put into logs or API metrics.

## 7. Documents and long books

`documents/api.py` selects a format adapter from `documents/formats/`. All
formats are converted to ordered units while preserving structure where the
format allows. `documents/jobs.py` provides checkpointed progress:

- checkpoints store only translated units (not a second source copy) and are
  written atomically (`0600`);
- pause/resume, partial output, retry and cancel;
- 2,000-paragraph synthetic job is covered by
  `tests/test_documents_jobs.py::test_large_synthetic_txt_is_memory_safe`;
- PDF output reflows RTL text (no layout-preserving PDF writer), and DOCX inline
  run formatting is simplified — see [`DOCUMENTS.md`](DOCUMENTS.md).

## 8. Service facade

`app/service.py` (`FexService`) lazily opens storage, settings, engine manager,
pipeline, language modules, cache and optional Telegram service. It exposes
`translate`, `analyze_style`, `rewrite`, `check_quality`, history/glossary/
style-example/settings operations, backup/restore/clear, `status`, `metrics` and
`shutdown`. Translation persists history (respecting retention) and stats;
persistence failures are surfaced as warnings and never destroy a completed
translation. `glossary=` is an optional per-call override (used by the API; not
persisted).

## 9. Desktop GUI

PySide6/Qt Widgets only; no QtWebEngine. `gui/app.py` builds the QApplication
(Fusion style, Vazirmatn fonts, icon) and injects a real `FexService`.
`gui/main_window.py` owns the sidebar, top bar and eight pages:

| Page | Module |
|---|---|
| Translator | `gui/pages/translator.py` |
| Style Analyzer | `gui/pages/style_analyzer.py` |
| Quality Checker | `gui/pages/quality_checker.py` |
| Terminology | `gui/pages/terminology.py` |
| History | `gui/pages/history.py` |
| Dashboard | `gui/pages/dashboard.py` |
| Settings | `gui/pages/settings.py` |
| About | `gui/pages/about.py` |

Translation runs in a `QThread` worker; the UI never blocks on the engine.
Editors set explicit LTR/RTL layout directions and Persian RTL base text
direction. Themes (dark/light/system) update token colours and QSS; motion
respects reduced-motion settings. The icon is the official F-Orbit artwork,
generated at 16–512 px plus an SVG wrapper and installed into hicolor.
`gui/demo.py` provides deterministic fixtures for tests and screenshots; it is
not used by the real launch path.

## 10. Local HTTP API

`api/server.py` (`create_app`) and `api/schemas.py`. It binds only to
`127.0.0.1` (CLI validates `--host`), installs no CORS middleware, and is
intended for local automation.

- **Health/status:** `GET /health`, `/status`, `/metrics`.
- **Translation:** `POST /translate`, `POST /translate/batch`. Both accept
  `source_language`/`target_language` (only `en`→`fa`), style, engine, threads,
  options (validated against `TranslationOptions`), per-request glossary,
  context, `save_history`, `use_cache`. Unsupported pairs, invalid styles/options
  return 422; unknown options are rejected rather than silently ignored.
- **Limits:** 20,000 chars/text; batch 20 items and 50,000 chars; glossary
  override 500; raw body 256 KiB (`413 request_too_large`); threads 1–256.
- **Concurrency:** a `threading.BoundedSemaphore(1)` serializes translation and
  batch requests inside the app; sync endpoints run in FastAPI's threadpool.
  `auto` may pick any available engine and reports it; explicit unavailable
  engine → 503 with no fallback.
- **Language endpoints:** `/analyze-style`, `/rewrite`, `/check-quality`.
- **Data endpoints:** glossary CRUD/import/export, history CRUD/count/retention,
  style examples/train/evaluate, settings get/put/reset, `/telegram/status`.
- **Errors:** `FexError` → `{"error": {"type", "message"}}` with 400/404/409/
  500/502/503/504; 413 uses the same envelope; schema errors use standard 422.
- **OpenAPI:** `/openapi.json` and `/docs`; the committed
  `docs/openapi.json` is generated by `scripts/export_openapi.py` and checked by
  tests. `/docs` needs network for Swagger UI assets; the API does not.
- **Privacy:** credential-like keys are stripped from status/settings/metrics;
  API responses are not logged; request content is not sent anywhere.

See [`API.md`](API.md) for schemas, real examples and limits.

## 11. Optional Telegram / PBridge transport

`integrations/pbridge/service.py` is a safe facade for token storage and status;
`tgbridge/` is the transport (PBridge-compatible CLI and client). When enabled:

- The token is validated, written atomically with `0600` to
  `~/.config/fex-translator/telegram_token`, and linked to
  `data/bridge/token.txt`; it is never printed, logged, returned or committed.
- Owner/group IDs and proxy are local configuration; public defaults are `0`
  and a SOCKS5 proxy URI. No personal IDs are compiled into the repository.
- All Telegram traffic is through SOCKS5 (`socks5h` default; PySocks, no HTTP
  proxy, no direct fallback). If the proxy is down, reports remain queued and
  retried; translation never depends on this transport.
- Reports are explicit, human/agent-authored messages. Automatic command/file
  reporting is retired; the reporter daemon only drains the report event queue.
- See [`SECURITY.md`](SECURITY.md) and [`REPORTING.md`](REPORTING.md).

## 12. Concurrency and resource model

| Area | Behaviour |
|---|---|
| Engine | One CLI process per call; engine manager lock; process group timeout cleanup |
| Translation pipeline | Per-request; batch and single API calls serialized by the gate |
| GUI | Worker thread for translation; timers for status; UI thread only for painting |
| API | Sync endpoints in threadpool; semaphore(1) for translation; event loop free for health/system |
| Cache | Per-process LRU; no disk cache by default |
| Storage | WAL SQLite; short transactions; immediate retention |
| Memory | No resident model between calls; GUI idle 134.9 MB; CLI service+engine peak 233.9 MB; GUI+engine offscreen 297.1 MB (see PERFORMANCE.md) |

## 13. Non-functional targets and verification

- **Offline:** real LocalTranslate and real CLI translation tested under
  `bwrap --unshare-net`; Telegram is the only network feature and queues on
  failure. `/docs` CDN is documented.
- **Reliability:** protection verification/retry/fallback; history persistence
  failures are warnings; document checkpoints are atomic; malformed files raise
  clear format errors.
- **Performance:** measured in [`PERFORMANCE.md`](PERFORMANCE.md) and raw JSON
  files; benchmarks are reproducible with `scripts/bench_engine.py` and
  `scripts/bench_app.py`.
- **Tests:** see [`DEVELOPMENT.md`](DEVELOPMENT.md) for the suite map and
  sandbox/`XDG_RUNTIME_DIR` notes.
- **Security:** see [`SECURITY.md`](SECURITY.md). `.env`, `data/`, databases,
  tokens, model weights and build outputs are gitignored.

## 14. Development workflow

1. Create a branch from `main`; install with `scripts/install_deps.sh`.
2. Keep changes scoped; preserve working interfaces/contracts.
3. Add/adjust regression tests for every fix.
4. For API changes update `docs/API.md` and regenerate
   `docs/openapi.json` (`scripts/export_openapi.py`).
5. Run `.venv/bin/python -m pytest -q`; real-engine tests need LocalTranslate
   (and a writable `XDG_RUNTIME_DIR` in restricted sandboxes).
6. Before publishing, scan worktree/history for secrets/personal data; never
   commit tokens, private config or user data.
