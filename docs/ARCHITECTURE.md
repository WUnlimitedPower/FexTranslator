# Fex Translator — Architecture

**Product:** Fex Translator  
**Creator:** Unlimited Power (UP)  
**Direction:** English → Persian  
**Runtime:** offline, CPU-only, Python 3.11+ / PySide6 (Qt Widgets)

This document is the integration contract for the whole team. Shared dataclasses
live in [`src/fex/core/contracts.py`](../src/fex/core/contracts.py) and settings
defaults live in [`src/fex/core/settings_schema.py`](../src/fex/core/settings_schema.py).

## 1. Product shape

```
src/fex/
├── core/          contracts, paths, errors, settings schema       (Lead)
├── engines/       LocalTranslate CLI adapter, optional Argos, manager (Agent 2)
├── language/      normalization, terminology, style, rewriting, quality (Agent 3)
├── pipeline/      stage orchestrator, segmenter, cache             (Lead)
├── app/           FexService — the single facade for GUI/CLI/API    (Lead)
├── storage/       SQLite repos: settings, history, glossary, stats (Agent 5)
├── cli/           `fex` command-line interface                     (Agent 5)
├── api/           FastAPI loopback server                          (Agent 5)
├── documents/     TXT/MD/EPUB/DOCX/PDF/SRT/VTT/ASS/JSON/CSV/PO/XML/YAML (Agent 7)
├── gui/           PySide6 main window, pages, widgets, themes      (Agent 4)
├── integrations/
│   └── pbridge/   Telegram reporting through existing PBridge      (Agent 6)
├── monitoring/    process/system metrics, resource governor        (Lead)
└── ...
```

PBridge is the existing Telegram bridge in this checkout: the source directory is
`tgbridge/` and `PBridge/` is a compatibility symlink to it. It was extended with
SOCKS5-only routing (`tgbridge/proxy.py`, `tgbridge/config.py`, `tgbridge/api.py`)
without rewriting its routing/store/daemon.

## 2. Golden rules

1. **No cloud AI in the application.** The only network feature is optional
   Telegram project reporting through PBridge, and it is forced through
   `socks5h://127.0.0.1:10808`.
2. **No QtWebEngine** in the GUI. Use Qt Widgets and lightweight custom painting.
3. **One engine copy at a time.** Engine calls are serialized; the LocalTranslate
   CLI process exits after each batch, releasing its model memory.
4. **Protected identifiers are never silently changed.** The pipeline retries with
   alternate token styles, then falls back to translating around placeholders.
5. **The pipeline is staged and testable.** No giant `translate()` function.
6. **User data stays local.** SQLite in `~/.local/share/fex-translator/`; secrets
   in `~/.config/fex-translator/` with mode 0600. Translation content is never
   sent to Telegram or written to debug logs.

## 3. Shared data contracts

`fex.core.contracts` defines JSON-serialisable dataclasses used everywhere:

- `TranslationOptions`, `TranslationResult`, `SegmentResult`, `ProgressEvent`
- `EngineStatus`, `EngineMemory`, `EngineInfo`
- `GlossaryEntry`, `ProtectedItem`, `ProtectionReport`
- `StyleResult`, `DetectedExpression`, `SentenceStyle`
- `RewriteResult`, `RewriteChange`
- `QualityResult`, `QualityIssue`
- `ServiceStatus`
- `STYLE_PRESETS`, `STYLE_LABELS`, `STYLE_CLASSES`, `QUALITY_STATUS_LABELS`

`TranslationResult.translation` is the final Persian text; `.text` is an alias.
Every result has `.to_dict()` for JSON output.

## 4. Translation pipeline (Lead)

`fex.pipeline.TranslationPipeline` implements eleven explicit stages:

1. **Input validation** — empty/too long/NUL checks, max input length.
2. **Segmentation** — preserve blank lines, line breaks and structural prefixes;
   split long lines into sentences; produce `SegmentResult` records.
3. **Pre-translation normalization** — safe English whitespace/quote cleanup only.
4. **Terminology & entity protection** — `TermProtector` from Agent 3.
5. **Local machine translation** — `EngineManager` (LocalTranslate by default).
6. **Placeholder restoration** — validate missing/duplicated/corrupted tokens;
   retry alternate token styles; split-around-placeholder fallback.
7. **Persian normalization** — `normalize_persian`.
8. **Conversational style rewriting** — `PersianRewriter`.
9. **Style classification** — `StyleAnalyzer` (independent of rewriting).
10. **Quality assessment** — `QualityChecker` (independent of style).
11. **Final output** — assemble segments, counts, timings, warnings.

Public facade: `fex.app.service.FexService` (see §9).

### Placeholder policy

- Tokens: `[[FEX_0]]` by default; alternate styles `{{FEX_0}}`, `⟦FEX_0⟧`.
- Protected: `{player_name}`, `{0}`, `{{var}}`, `%s`, `%d`, `$var`, `<color=red>`,
  `§a`, `&a`, HTML/XML tags, URLs, emails, file paths, commands, numbers,
  markdown/code spans, game formatting codes, glossary terms, and conservative
  proper-name candidates.
- Do **not** treat every capitalised word as a name. Single capitalised words at
  sentence start are skipped unless they are glossary terms.
- The final quality checker flags any residual token damage; the fallback path
  translates text chunks around placeholders so identifiers survive.

## 5. Engine contract (Agent 2)

`fex.engines.base.TranslationEngine` (ABC) implements:

```python
initialize() -> None
is_available() -> bool
translate(text: str, options: TranslationOptions | None = None) -> str
translate_batch(segments: Sequence[str], options: TranslationOptions | None = None) -> list[str]
get_status() -> EngineStatus
get_memory_usage() -> EngineMemory
unload() -> None
```

`fex.engines.manager.EngineManager`:

```python
list_engines() -> list[EngineInfo]
get_engine(name: str = "auto") -> TranslationEngine
translate(text, options) -> str
translate_batch(segments, options) -> list[str]
status(name: str | None = None) -> EngineStatus
unload_all() -> None
```

- Primary engine: `localtranslate` — official CLI mode of the installed Flatpak
  `dev.ters.LocalTranslate` 0.6.0 (`flatpak run --command=localtranslate ... --from en --to fa`).
  It reads stdin and writes stdout; no GUI automation and no internal APIs.
- Optional fallback adapter: `argos` — only active if `argostranslate` and the
  English→Persian package are installed. The primary engine is available, so
  Argos is not required for normal operation.
- CPU limit: `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, and (when available)
  `taskset` pinning to `cpu_threads`; default 2.
- Calls are serialized with a lock; no duplicate model copies.
- `translate_batch` must return exactly `len(segments)` strings. Segments are
  single-line; if line mapping fails, fall back to per-segment calls.
- Model details: en→fa Firefox model files (17.1 MB model, 3.6 MB lex, 0.84 MB
  vocab ≈ 21.6 MB) under the Flatpak install; see `docs/ENGINE_RESEARCH.md`.

## 6. Language subsystem contract (Agent 3)

### Terminology

```python
from fex.language.terminology import TermProtector

protector = TermProtector(glossary=entries, protect_names=True, protect_numbers=True,
                          token_style="brackets")
protected = protector.protect(source)            # .text, .items, .token_style
restored, report = protector.restore(protected, translated)
report = protector.validate(protected, translated)
```

`restore` returns best-effort Persian text plus a `ProtectionReport`; it must
record `missing`, `duplicated`, `corrupted`, `unexpected`, `repaired` and
`warnings` rather than silently dropping identifiers. `token_style` supports
`brackets`, `braces`, `angle`.

### Normalization

```python
from fex.language.normalization import normalize_persian, NormalizationOptions

clean = normalize_persian(text, NormalizationOptions(...))
```

Fixes Arabic ي/ك, tatweel, Persian punctuation, repeated spaces, spacing around
parentheses/quotes, and common ZWNJ mistakes. Never touches URLs, code, numbers,
or Latin identifiers. Configurable toggles.

### Style analyzer

```python
from fex.language.style import StyleAnalyzer

analyzer = StyleAnalyzer(extra_examples=[(text, "colloquial"), ...])
result: StyleResult = analyzer.analyze(persian_text)
```

- Pure CPU, no LLM. Logistic-regression/feature-scoring hybrid trained on a
  built-in seed corpus plus user-labelled examples.
- `result.percentages` has keys `conversational`, `neutral`, `formal`, adds up to
  exactly 100.0.
- `confidence` 0..1; `uncertain`/`mixed` flags; detected expressions; per-sentence
  influences.
- `retrain(extra_examples)` and `evaluate(examples=None)` for reproducibility.
- User examples are stored by Agent 5; service passes them in.

### Rewriter

```python
from fex.language.style import PersianRewriter

rewriter = PersianRewriter(custom_phrases=...)
result: RewriteResult = rewriter.rewrite(text, style="natural",
                                         protected_terms=[...])
```

- Rule/phrase-based, fast, offline, deterministic, context-aware.
- Presets: `natural`, `conversational`, `strongly_colloquial`, `neutral`,
  `formal`, `literary`.
- Must handle `من قادر به انجام این کار نیستم.` → natural
  `من نمی‌تونم این کار رو انجام بدم.` at the conversational/natural preset.
- Preserve names/terms/numbers/formatting; no deletions/additions of meaning;
  preserve intentional formality for `formal`/`literary`.
- Expose formal-expression markers for the quality checker.
- The optional future generative model is an interface only; never required.

### Quality checker

```python
from fex.language.quality import QualityChecker

checker = QualityChecker()
result: QualityResult = checker.check(
    source, translation, style="natural", protection=report,
    threshold_accept=80.0, threshold_review=60.0, glossary=entries,
)
```

Checks: missing sentences, untranslated English, punctuation damage, broken
placeholders, missing protected names, inconsistent terminology, repeated words,
suspicious structure, overly formal phrases for colloquial style, awkward
normalization, empty segments, source/output coverage. Returns score 0–100,
status (`acceptable` / `needs_review` / `not_acceptable`), concrete warnings and
suggestions. Critical issues cap the score below the accept threshold. It is not
a grammar oracle; `method` states that explicitly.

## 7. Storage contract (Agent 5)

SQLite DB: `~/.local/share/fex-translator/fex.db` (XDG overrides in
`fex.core.paths.AppPaths`). Tables: settings, history, glossary, style_examples,
corrections, usage_stats, events/activity, schema_version.

- `SettingsManager` merges/validates via `settings_schema`; dotted get/set;
  export/import; reset.
- History default retention exactly **10**; options 0/10/25/50/100/unlimited
  (-1). `0` disables history. Retention is enforced immediately on insert and
  whenever settings change. Individual delete + clear all.
- Glossary CRUD/search/import/export (JSON/CSV), fields match `GlossaryEntry`;
  seeded defaults on first run only.
- Style examples add/list/delete/clear; labels `colloquial`, `neutral`, `formal`.
- Stats counters independent of history (so disabling history does not break the
  dashboard): translations, words, chars, segments, duration, recent activity.
- Corrections table stores `source`, `machine`, `corrected`, `style`.
- Backup/restore: JSON export/import of settings + glossary; optional full
  history export.

`fex.cli.main` and `fex.api.server` consume `FexService`; see §9.

## 8. Documents contract (Agent 7)

`fex.documents.api`:

```python
SUPPORTED_EXTENSIONS  # txt, md, epub, docx, pdf, srt, vtt, ass, json, csv, po, xml, yaml
load_document(path) -> Document
translate_document(input_path, output_path, service, *, style="natural",
                   options=None, progress=None, should_pause=None,
                   resume=True, checkpoint_dir=None, allow_partial=False) -> DocumentJobResult
```

- Preserve structure: subtitles timestamps/numbering; JSON/YAML/XML keys/tags/
  attributes; PO comments/flags; EPUB/DOCX organization; code fences untouched.
- Long books: ordered units, checkpoint after batches (atomic JSON under
  `~/.local/share/fex-translator/jobs/`), pause/resume, interrupted recovery,
  partial export. Never keep multiple full copies.
- PDF: extract text layer with pypdf; export translated PDF with reportlab +
  Vazirmatn (RTL shaping); page order preserved; layout is reflowed (documented).
- `DocumentJobResult` exposes job id, output path, translated/total units,
  skipped/failed, resume state.

## 9. Service facade (Lead)

`fex.app.service.FexService` is the single object consumed by GUI, CLI and API.

```python
service = FexService(paths=None)
service.settings          # SettingsManager
service.history           # HistoryRepository
service.glossary          # GlossaryRepository
service.style_examples    # StyleExampleRepository
service.stats             # StatsRepository
service.engine_manager    # EngineManager
service.telegram          # TelegramService (Agent 6)
service.translate(text, *, style=None, options=None, progress=None,
                  save_history=True, use_cache=True) -> TranslationResult
service.analyze_style(text) -> StyleResult
service.rewrite(text, style="natural") -> RewriteResult
service.check_quality(source, translation, *, style="natural",
                      protection=None, options=None) -> QualityResult
service.status() -> ServiceStatus
service.metrics() -> dict
service.shutdown() -> None
```

Service owns translation cache (in-memory LRU; hits/misses exposed in metrics),
adaptive batch sizing when available RAM is low, history retention enforcement,
stats recording, and Telegram milestone notifications (never content).

## 10. GUI contract (Agent 4)

`fex.gui.app.main()` launches the PySide6 application. `MainWindow(service)` has
pages: Translator, Style Analyzer, Quality Checker, Terminology, History,
Dashboard, Settings, About. All pages must work in dark/light/system themes with
configurable accent and reduced motion. Persian editors are RTL; English LTR.
Animations use `QPropertyAnimation` / `QParallelAnimationGroup` /
`QVariantAnimation`; no WebEngine, no heavy blur/GPU effects. Translation runs in
a worker thread so the UI stays responsive. Dashboard polls metrics at ~1 Hz and
must show `N/A` for token usage (the engine has no token metric) while showing
words/characters/segments. Settings and history persist through `FexService`.

Document UI: at minimum, Translator exposes Open/Export for text and (if
`fex.documents` is available) document import/export with progress/pause/resume.
Lead will integrate the document dialog if Agent 4's scope is already full.

## 11. Telegram / PBridge contract (Agent 6)

- PBridge source: `tgbridge/` (compat symlink `PBridge/`). Existing owner/group
  defaults preserved: owner `0`, group `0`.
- Proxy: **SOCKS5 only**, `socks5h://127.0.0.1:10808`, applied in
  `TelegramClient.__init__` via `tgbridge.proxy.configure_socks_proxy`. PySocks
  monkey-patches sockets for that process; no direct fallback. HTTP proxies are
  refused. `TG_BRIDGE_PROXY` and `data/bridge/config.json` can set the SOCKS URI;
  default is the above.
- Token: `~/.config/fex-translator/telegram_token`, mode 0600 (also symlinked
  from `data/bridge/token.txt` for PBridge's own CLI). Never print/log/commit.
  `scripts/secure_telegram_setup.py` uses hidden `getpass` input.
- Fex integration (`fex.integrations.pbridge.service.TelegramService`):
  - `status()`, `configure_token(token)`, `test_connection()`,
    `queue_notification(message, category)`, `start_reporter()`,
    `stop_reporter()`, `reporter_running()`.
  - All network sends happen in the reporter daemon or a short-lived subprocess
    (never monkey-patch sockets in the GUI process).
  - Offline: queue in `~/.local/share/fex-translator/telegram_outbox.db`; retry.
  - Never send translation text, books, glossary contents, credentials.
- Automatic command/file reporting is **retired**. `~/.local/bin/bash` is a
  plain symlink to `/usr/bin/bash`; `scripts/fex_bash_wrapper.sh` is only a
  pass-through tombstone. No shell command, test run, file edit or workspace
  change is ever sent to Telegram.
- Agents write their own first-person progress reports and send them explicitly
  with `scripts/report_to_owner.py --agent "<Agent Name>" "..."` (or via stdin).
  `scripts/reporting_common.py` is the durable queue + redaction layer, and
  `scripts/fex_report_daemon.py` is transport only (delivers `event='report'`
  rows through PBridge + SOCKS5, rate-limited, with retries/offline queueing).
  Legacy `command_*` rows are ignored and can be removed with
  `reporting_common.py purge-legacy`. See `docs/REPORTING.md` and `AGENTS.md`.
- `docs/SECURITY.md` (Agent 6) covers threat model, token handling, redaction,
  proxy guarantees, revocation.

## 12. Non-functional targets

| Target | Goal |
|---|---|
| GUI idle RAM | ≤ 250–300 MB |
| Translation extra RAM | ~1 GB or less |
| CPU threads | default 2, configurable |
| Model loading | on demand, one process at a time |
| Offline | all features except optional Telegram |
| History | default exactly 10 records |
| Style percentages | exactly 100.0 |
| API bind | `127.0.0.1` only |

Measured values go in `docs/PERFORMANCE.md`; never invent benchmarks.

## 13. Development workflow

- File ownership is disjoint by directory; coordinate via the Lead.
- Agents: run `.venv/bin/python -m pytest` for your tests; report meaningful
  milestones only with `scripts/report_to_owner.py --agent "<role>"`.
- Lead reviews diffs, runs integration tests, benchmarks, and builds.
- No agent may print, log, commit, or send the Telegram token or user content.
