# Changelog

All notable changes to Fex Translator are documented here. The project follows
[Semantic Versioning](https://semver.org/).

## [1.0.0] — 2026-12-31

First complete offline English→Persian release for Linux Mint XFCE.

### Added

- PySide6/Qt Widgets desktop application with dark, light and follow-system
  themes, an aqua accent, reduced-motion support, vector icons, and lightweight
  Qt animations.
- Translator workspace with RTL Persian and LTR English editors, style presets,
  quality indicator, progress, counts and timing.
- Standalone Style Analyzer with percentages, confidence, detected expressions,
  influential sentences and a distribution graph.
- Independent Quality Checker with score, status and concrete warnings.
- Terminology Manager with a user-editable glossary (preserve/case/category/
  notes), search and JSON/CSV import/export.
- History with retention options 0 / 10 (default) / 25 / 50 / 100 / unlimited,
  immediate enforcement, individual delete and clear-all.
- Real-time Dashboard with measured local CPU/RAM, engine status, cache,
  history, activity and word/character/segment counters. Token usage is shown as
  N/A because the local MT engine has no token accounting.
- Settings for appearance, translation, performance, history, privacy and
  Telegram reporting.
- Eleven-stage translation pipeline: validation, segmentation, English
  pre-normalization, terminology/entity protection, local MT, placeholder
  restoration, Persian normalization, style rewriting, style analysis, quality
  assessment and final output.
- Terminology protection for names, glossary terms, placeholders, numbers,
  HTML/XML tags, game codes, URLs, emails, paths, markdown/code spans.
- Rule-based conversational rewriter with six presets and a protected-term
  mask.
- Complete offline SQLite persistence with backup/restore and privacy controls.
- CLI (`fex`) with translate, analyze-style, rewrite, check-quality, status,
  metrics, history, glossary, doctor, serve, style train/eval, telegram,
  export/import settings; stdin/stdout and JSON modes.
- Loopback-only FastAPI server (`127.0.0.1`) with OpenAPI docs.
- Document support: TXT, Markdown, EPUB, DOCX, PDF (text layer), SRT, VTT,
  ASS, JSON, CSV, PO, XML, YAML; long-book checkpoints with pause/resume and
  partial export.
- PBridge/TG Bridge integration for explicit agent-authored progress reports,
  with SOCKS5-only transport and a durable offline queue. Old automatic
  command/file reporting is retired.
- Linux run scripts, desktop launcher, icon, PyInstaller bundle build and
  install helpers.
- Local API batch translation (`POST /translate/batch`), per-request glossary
  overrides, source/target language validation, explicit-engine no-fallback
  checks, request/batch limits (20 items / 50,000 chars / 256 KiB body), 413
  envelope, and a serialized translation gate.
- Official F-Orbit application icon generated at 16–512 px plus SVG wrappers;
  desktop installer now installs all sizes and a trusted desktop shortcut.
- Installation, development, architecture and API documentation; generated
  OpenAPI document checked against the app; real captured API examples.
- Automated unit/integration/offline tests, real engine benchmarks and
  documentation.

### Security

- Bot token stored only in a 0600 local file; never printed or committed.
- Telegram traffic forced through SOCKS5; no direct fallback; HTTP proxies are
  refused.
- No translation documents or glossary contents are sent to Telegram.
- Logs never contain translation content or tokens.
- Loopback-only API by default, no CORS middleware, credential-like keys
  stripped from status/settings/metrics.
- No personal Telegram IDs or paths in code, docs or published history; owner
  and group IDs are local configuration with public defaults of `0`.
- `.env.example` placeholders; `.gitignore` covers env, databases, tokens,
  model weights, runtime/backup/build outputs.

### Known limitations

- English→Persian only.
- LocalTranslate Flatpak is required for the primary engine; Argos Translate is
  an optional fallback adapter that is not installed by default.
- PDF export reflows translated text rather than preserving the original layout.
- DOCX inline run formatting inside a paragraph is simplified.
- Style/quality percentages are transparent heuristics, not a grammatical
  oracle.
- Telegram reporting requires the local SOCKS5 proxy and network; the rest of
  the application is fully offline.
