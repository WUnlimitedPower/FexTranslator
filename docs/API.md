# Fex Translator — Local API

The loopback HTTP API exposes the same `FexService` used by the GUI and the
`fex` CLI. It is intended for local automation and integrations on the same
machine.

- **Bind address:** `127.0.0.1` only (default port **8765**)
- **Base URL:** `http://127.0.0.1:8765`
- **Content type:** `application/json; charset=utf-8` (CSV exports use `text/csv`)
- **OpenAPI:** `GET /openapi.json` — interactive UI at `GET /docs`
- **No cloud AI:** every translation runs through the local engine
- **No wildcard CORS:** no CORS middleware/origins are installed; a browser on
  another origin cannot call the API. Do not expose the port through a reverse
  proxy or bind to a public interface.

Start the server with either:

```bash
fex serve                 # uses settings api.port (default 8765)
fex serve --port 8765
fex-api --port 8765
```

`--host` accepts only `127.0.0.1` (or `localhost`, normalised to
`127.0.0.1`); any other value is rejected with exit code 2. The CLI command
prints the URL to stderr and then hands the process to Uvicorn.

> Offline note: the API itself (and `/openapi.json`) is fully local. The default
> FastAPI `/docs` HTML references Swagger UI assets on jsDelivr, so the
> interactive page needs network access; `/openapi.json` remains usable offline.

---

## Conventions

### Errors

Application errors return a JSON object with an `error` object:

```json
{"error": {"type": "validation_error", "message": "Paste some Persian text to analyse."}}
```

| HTTP | `error.type` | When |
|---|---|---|
| 400 | `validation_error` | Empty/invalid text rejected by the service |
| 400 | `fex_error` | Other expected Fex errors |
| 404 | `not_found` | Unknown glossary/history/style-example id |
| 409 | `duplicate` | Duplicate glossary source term |
| 422 | — | Pydantic request validation (FastAPI's standard `detail` array) |
| 500 | `storage_error` | Local SQLite failure |
| 503 | `engine_unavailable` / `detail` | Translation engine is missing or unavailable |
| 504 | `engine_timeout` | Engine deadline exceeded |
| 502 | `engine_error` | Other engine failure |

Requests that trigger inference (`POST /translate`) return **503** when the
engine is unavailable. `/health` still returns 200 and reports
`engine_available: false`, so a supervisor can distinguish "API process up"
from "engine ready".

### JSON style

Responses use UTF-8 without escaping Persian characters. Dataclass results are
serialised with their `to_dict()` shape (see `src/fex/core/contracts.py`).
Endpoints returning collections return a JSON array directly, except where
listed otherwise.

### Retention and history

- Default history retention is exactly **10** records.
- Supported values: `0`, `10`, `25`, `50`, `100`, `-1` (unlimited).
- `0` disables history: new translations set `history_id` to `null` and nothing
  is stored. Stats are still recorded.
- Retention is applied immediately on insert and whenever
  `history.retention` changes through `/settings`.

---

## System endpoints

### `GET /health`

Liveness/readiness summary. Always 200 while the process is alive.

```json
{
  "status": "ok",
  "app": "Fex Translator",
  "version": "1.0.0",
  "engine_available": true,
  "engine_state": "ready",
  "offline": true
}
```

`engine_available` can be `null` while the service/engine status is not yet
known.

### `GET /status`

Full `ServiceStatus` snapshot: engine details, engine list, model info,
history/glossary counts, cache, database path/schema/size, Telegram status and
`offline: true`. Credential-like keys are stripped from nested reports.

### `GET /metrics`

Local usage/resource metrics: process/system metrics, cache stats, engine
status, cumulative `stats`, history/glossary counts and recent activity.
Token usage is reported as `{"supported": false, "value": null, "label": "N/A"}`
because the local engine has no token accounting. Recent activity contains
aggregate counters only — never source or translated text.

---

## Translation and language

### `POST /translate`

Request body (`TranslateRequest`):

| Field | Type | Default | Notes |
|---|---|---|---|
| `text` | string | required | English source; non-empty |
| `style` | string \| null | settings default | `natural`, `conversational`, `strongly_colloquial`, `neutral`, `formal`, `literary` |
| `engine` | string \| null | settings default | `auto`, `localtranslate`, `argos` (optional) |
| `threads` | int \| null | settings default | 1–256; maps to `cpu_threads` |
| `options` | object \| null | `null` | Extra `TranslationOptions` fields |
| `save_history` | bool | `true` | Respects retention and `0` = disabled |
| `use_cache` | bool | `true` | In-memory translation cache |

`engine`/`threads` override values in `options`. Example:

```bash
curl -s http://127.0.0.1:8765/translate \
  -H 'Content-Type: application/json' \
  -d '{"text":"Hello world.","style":"conversational"}'
```

Response is the serialised `TranslationResult`:

```json
{
  "source": "Hello world.",
  "translation": "سلام دنیا.",
  "style": "conversational",
  "engine": "localtranslate",
  "duration_ms": 412.7,
  "counts": {"source_words": 2, "source_chars": 12, "segments": 1},
  "quality": {"score": 91.0, "status": "acceptable", "issues": []},
  "warnings": [],
  "history_id": 42
}
```

Returns 503 if the engine is unavailable, 400 for service validation, 422 for
schema validation.

### `POST /analyze-style`

```json
{"text": "من نمی‌دونم این کار رو انجام بدم."}
```

Returns `StyleResult`: `percentages` (`conversational`, `neutral`, `formal`,
summing to exactly 100.0), `dominant`, `confidence`, `uncertain`, `mixed`,
`detected_expressions`, per-sentence `sentences`, `method`, `sample_size`,
`notes`.

### `POST /rewrite`

```json
{"text": "من قادر به انجام این کار نیستم.", "style": "natural"}
```

Returns `RewriteResult`: `text`, `style`, `changed`, `changes`, `warnings`.
Preset names are the same as `/translate`.

### `POST /check-quality`

```json
{"source": "I can't do this.", "translation": "من نمی‌تونم این کار رو انجام بدم.", "style": "conversational"}
```

`source` is optional but recommended. Returns `QualityResult`: `score` 0–100,
`status` (`acceptable` / `needs_review` / `not_acceptable`), `issues` (each
with `code`, `severity`, `message`, `suggestion`), `checks`, thresholds,
`summary`, `method`, `metrics`. It is a measurable-heuristics score, not a
grammar oracle.

---

## Glossary

Entries use the `GlossaryEntry` shape: `id`, `source`, `target`, `preserve`,
`case_sensitive`, `category`, `notes`, `enabled`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/glossary` | List/search. Query: `search`, `category`, `enabled_only`, `limit` |
| POST | `/glossary` | Create an entry. `201`; duplicate source → `409` |
| GET | `/glossary/{id}` | Fetch one entry; unknown → `404` |
| PUT | `/glossary/{id}` | Partial update; at least one field required |
| DELETE | `/glossary/{id}` | Delete; unknown → `404` |
| GET | `/glossary/export` | `format=json` (default) returns an array; `format=csv` returns CSV text. Optional `category`, `enabled_only` |
| POST | `/glossary/import` | Import inline JSON/CSV text; optional `replace` |

Create example:

```json
{
  "source": "API",
  "target": "ای‌پی‌آی",
  "preserve": true,
  "case_sensitive": true,
  "category": "tech",
  "notes": "Keep the acronym exact."
}
```

Import example (text, not a filesystem path):

```json
{
  "format": "json",
  "data": "[{\"source\":\"Hello\",\"target\":\"سلام\"}]",
  "replace": false
}
```

`replace: true` clears existing entries first. Duplicate source terms update
the existing row on import. The response reports
`imported`, `created`, `updated`, `skipped`, `removed`.

Default glossary entries are seeded **once** on a fresh database (marker in
`app_meta`). Clearing the glossary does not re-seed it; a full clear-data reset
removes the marker and defaults are re-created on the next first-run open.

---

## History

| Method | Path | Purpose |
|---|---|---|
| GET | `/history` | Newest first. Query: `limit` (default 50, 0–500), `offset`, `search` (source/translation/engine) |
| DELETE | `/history` | Clear all history; returns `{"deleted": n}` |
| GET | `/history/count` | `{"count": n}` |
| POST | `/history/apply-retention` | Apply configured retention now; returns `deleted`, `retention`, `count` |
| GET | `/history/{id}` | One record; unknown → `404` |
| DELETE | `/history/{id}` | Delete one record; unknown → `404` |

Record fields: `id`, `created_at`, `created_ts`, `source`, `translation`,
`style`, `engine`, `source_lang`, `target_lang`, `quality_score`,
`quality_status`, `duration_ms`, `word_count`, `char_count`, `segment_count`,
`rewritten`, `meta`.

Stats are stored independently of history: clearing or disabling history never
resets the dashboard counters.

---

## Style examples and training

| Method | Path | Purpose |
|---|---|---|
| GET | `/style/examples` | List. Query: `label` (`colloquial`/`neutral`/`formal`), `limit` |
| POST | `/style/examples` | Add `{ "text": "...", "label": "colloquial" }`; `201` |
| DELETE | `/style/examples` | Clear all, or only `?label=` |
| DELETE | `/style/examples/{id}` | Delete one; unknown → `404` |
| POST | `/style/train` | Retrain the analyzer from stored examples |
| GET | `/style/evaluate` | Evaluate the analyzer on its examples |

`POST /style/examples` returns the service result:
`{"example": {...}, "retrained": true, "evaluation": {...}}`. Labels are
stored as `colloquial`, `neutral`, `formal`; `conversational` is accepted as an
alias for `colloquial`. Exact duplicate `(text, label)` rows are idempotent.

---

## Settings

| Method | Path | Purpose |
|---|---|---|
| GET | `/settings` | Return the validated settings document |
| PUT | `/settings` | Merge dotted or section mappings; returns the full new document |
| POST | `/settings/reset?section=` | Reset everything (no `section`) or one section |

The shared schema (`fex.core.settings_schema`) clamps invalid values; for
example `history.retention` falls back to `10` for unsupported values and
`api.host` is always forced to `127.0.0.1`. Changing `history.retention`
immediately trims history.

```bash
curl -s -X PUT http://127.0.0.1:8765/settings \
  -H 'Content-Type: application/json' \
  -d '{"appearance":{"theme":"dark"},"history":{"retention":25}}'
```

The body may also be wrapped as `{"settings": {...}}`.

---

## Telegram

### `GET /telegram/status`

Returns the optional Telegram reporter status (from
`TelegramService.status()`) with credential-like keys such as `token` and
`token_path` removed. If the integration is unavailable the result is:

```json
{"available": false, "configured": false}
```

Token configuration, connection testing and reporter start/stop are deliberately
only available through the CLI (`fex telegram ...`, token input hidden) so the
token never travels through HTTP or appears in a response.

---

## OpenAPI routes

- `GET /docs` — interactive Swagger UI (see offline note above)
- `GET /openapi.json` — machine-readable OpenAPI schema
- `GET /redoc` is disabled

Only loopback interfaces are bound by `fex serve` / `fex-api`. There is no
authentication layer because the API is same-machine only; do not expose it to a
network.
