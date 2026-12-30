# Fex Translator — Local API

Fex Translator ships a loopback-only FastAPI server that exposes the same
`FexService` used by the desktop GUI and the `fex` CLI. It is for local
automation, editor integrations and batch scripts on the same machine.

- **Bind address:** `127.0.0.1` only (default port **8765**)
- **Base URL:** `http://127.0.0.1:8765`
- **Content type:** `application/json; charset=utf-8` (CSV exports use `text/csv`)
- **OpenAPI:** `GET /openapi.json`; a committed copy is at
  [`docs/openapi.json`](openapi.json) and is checked against the live app by
  `tests/test_openapi_export.py`
- **Interactive docs:** `GET /docs` (Swagger UI; see the offline note below)
- **No cloud AI:** every translation runs through the local engine
- **No wildcard CORS:** no CORS middleware/origins are installed. Do not expose
  the port through a reverse proxy or a public interface.

Real response captures from this implementation are in
[`docs/examples/`](examples/): `health-response.json`,
`translate-response.json`, and `batch-response.json`.

## Start the server

```bash
./fex serve --port 8765              # source checkout
# or, after pip install:
fex serve --port 8765
fex-api --port 8765
```

`--host` accepts only `127.0.0.1` (or `localhost`, normalised to `127.0.0.1`);
anything else is rejected with exit code 2. The CLI prints the URL to stderr
and hands the process to Uvicorn.

> **Offline note:** the API itself, `/openapi.json`, and all translation
> endpoints are fully local. FastAPI's default `/docs` page loads Swagger UI
> assets from jsDelivr, so the interactive page needs network access for its
> assets. The raw OpenAPI specification remains usable offline.

## Conventions

### JSON and errors

Application errors return:

```json
{"error": {"type": "validation_error", "message": "Paste some Persian text to analyse."}}
```

| HTTP | `error.type` / detail | When |
|---|---|---|
| 400 | `validation_error` | Empty/invalid text rejected by the service |
| 400 | `fex_error` | Other expected Fex errors |
| 404 | `not_found` | Unknown glossary/history/style-example id |
| 409 | `duplicate` | Duplicate glossary source term |
| 413 | `request_too_large` | JSON body exceeds 256 KiB (262,144 bytes) |
| 422 | Pydantic `detail` / FastAPI validation | Schema, limit, language, style or unknown-option errors |
| 500 | `storage_error` | Local SQLite failure |
| 503 | `engine_unavailable` / `detail` | Translation engine missing/unavailable or explicitly requested engine unavailable |
| 504 | `engine_timeout` | Engine deadline exceeded |
| 502 | `engine_error` | Other engine failure |

Requests that require inference return **503** when the engine is unavailable.
`/health` still returns 200 with `engine_available: false`, so a supervisor can
distinguish "API process up" from "engine ready".

Responses are UTF-8 JSON without escaping Persian characters. Dataclass results
are serialised with their `to_dict()` shape (see `src/fex/core/contracts.py`).
Collection endpoints return JSON arrays unless noted otherwise.

### Request-size and batch limits

| Limit | Value |
|---|---|
| Single text (`/translate`, analysis, rewrite, quality, style examples) | 20,000 characters |
| Batch items (`/translate/batch`) | 1–20 |
| Batch total characters | 50,000 |
| Per-request glossary override | 500 entries; source ≤ 200 chars; target ≤ 500 |
| Raw JSON body | 256 KiB (262,144 bytes) |
| `threads` | 1–256 |
| Glossary import text | 200,000 characters |
| History list `limit` | 0–500 |
| Glossary/style-example list `limit` | 0–5,000 |

The 256 KiB guard is a `Content-Length` check middleware; Pydantic additionally
enforces the field and batch limits. A request that exceeds the body limit gets
`413` with the stable `request_too_large` envelope.

### Translation concurrency and timeouts

- Translation and batch requests are serialized by a per-app semaphore
  (`MAX_CONCURRENT_TRANSLATIONS = 1`). A batch holds the gate for its whole
  duration. Other translation requests wait; non-translation endpoints
  (`/health`, `/glossary`, `/history`, …) remain responsive.
- FastAPI runs these synchronous endpoints in its worker threadpool, so the
  event loop is not blocked. The API process is separate from the GUI.
- There is no HTTP-layer wall-clock timeout; each engine call has the engine's
  own deadline: `20 s + 0.1 s × lines + characters / 500`, capped at 600 s
  (LocalTranslate). A timeout maps to `504 engine_timeout`.
- Engine calls run one at a time (the engine itself is serialized too). No
  background queue or persistent job store exists; a client that disconnects
  does not cancel an already running engine call.

### Languages and engines

The installed **LocalTranslate** engine supports **English → Persian**
(`en → fa`) only. `source_language` and `target_language` are accepted as
`"en"` and `"fa"`; any other pair returns **422** with an explicit message and
no engine substitution. The result's `source_language`/`target_language` are
always `en`/`fa`.

- `engine: null` / `"auto"` chooses an available engine in the configured order
  (`localtranslate`, then the optional `argos` adapter) and reports the engine
  that actually ran.
- An explicit `engine` name must be available. If it is missing or unknown the
  request returns **503** and no fallback engine is used. This prevents a
  request for, say, `argos` from being silently served by LocalTranslate.
- `threads` maps to `cpu_threads`; `engine`/`threads` override `options`.
- `context` is passed to the pipeline as `TranslationOptions.context`. The
  bundled LocalTranslate adapter reports `supports_context=false`; there is no
  cross-segment context effect on output today. `custom_instruction` is
  likewise accepted for forward compatibility and is currently not consumed by
  the local engine. Do not rely on either for translation changes.

### History and retention

- Default history retention is exactly **10** records.
- Supported values: `0`, `10`, `25`, `50`, `100`, `-1` (unlimited).
- `0` disables history: new translations set `history_id` to `null` and nothing
  is stored. Stats are still recorded.
- Retention is applied immediately on insert and when `history.retention` is
  changed through `/settings`.
- Batch entries are independent; with `save_history: true` each item is saved
  (and retention is applied per write). If a later item fails mid-batch, earlier
  items may already be saved. Set `save_history: false` for stateless scripts.

### Offline behaviour

No translation, language-analysis, glossary, history, style or settings
endpoint makes a network request. Deterministic offline operation is covered by
`tests/test_offline.py`. The optional Telegram status endpoint only reports
local transport metadata; it does not send translation content.

---

## System endpoints

### `GET /health`

Liveness/readiness summary. Always 200 while the process is alive. Real capture:
[`examples/health-response.json`](examples/health-response.json).

```json
{
  "status": "ok",
  "app": "Fex Translator",
  "version": "1.0.0",
  "engine_available": true,
  "engine_state": "idle",
  "offline": true
}
```

`engine_available` can be `null` while the service/engine status is not known.

### `GET /status`

Full `ServiceStatus` snapshot: engine details, engine list, model info,
history/glossary counts, cache, database path/schema/size, Telegram status and
`offline: true`. Credential-like keys (token, token_path, secrets, passwords,
API keys) are stripped from nested reports.

### `GET /metrics`

Local usage/resource metrics: process/system metrics, cache stats, engine
status, cumulative `stats`, history/glossary counts and recent activity. Token
usage is reported as `{"supported": false, "value": null, "label": "N/A"}`
because the local engine has no token accounting. Recent activity contains
aggregate counters only — never source or translated text.

---

## Translation endpoints

### `POST /translate`

Request body (`TranslateRequest`):

| Field | Type | Default | Notes |
|---|---|---|---|
| `text` | string | required | English source; 1–20,000 chars |
| `style` | string \| null | settings default | `natural`, `conversational`, `strongly_colloquial`, `neutral`, `formal`, `literary` |
| `source_language` | `"en"` \| null | `"en"` | Only English is supported |
| `target_language` | `"fa"` \| null | `"fa"` | Only Persian is supported |
| `engine` | string \| null | settings default | `auto`, `localtranslate`, `argos` (optional); explicit engine must be available |
| `threads` | int \| null | settings default | 1–256; maps to `cpu_threads` |
| `options` | object \| null | `null` | Extra `TranslationOptions` fields; unknown keys are rejected |
| `glossary` | array \| null | saved glossary | Per-request override; `[]` disables glossary for this call; not persisted |
| `context` | bool \| null | settings default | Passed through; no effect with the bundled engine |
| `save_history` | bool | `true` | Respects retention and `0` = disabled |
| `use_cache` | bool | `true` | In-memory translation cache |

Allowed `options` keys: `style`, `engine`, `cpu_threads`, `batch_size`,
`max_input_length`, `segment_max_chars`, `use_glossary`, `protect_names`,
`protect_numbers`, `normalize_persian`, `rewrite`, `quality_check`,
`preserve_formatting`, `context`, `custom_instruction`, `accept_threshold`,
`review_threshold`, `history`, `cache`.
`options.style` is validated (aliases such as `colloquial` are accepted); an
explicit top-level `style` wins over `options.style`.

A glossary entry in a request:

```json
{
  "source": "Quest",
  "target": "مأموریت",
  "preserve": false,
  "case_sensitive": false,
  "category": "game",
  "notes": "per-request override",
  "enabled": true
}
```

`preserve: true` keeps `source` unchanged instead of substituting `target`.
An omitted `glossary` uses the saved glossary; an explicit empty list disables
glossary use for that request only.

cURL:

```bash
curl -s http://127.0.0.1:8765/translate \
  -H 'Content-Type: application/json' \
  -d '{"text":"Hello, how are you?","style":"natural","save_history":false}'
```

Real response (full capture: [`examples/translate-response.json`](examples/translate-response.json); abridged here):

```json
{
  "source": "Hello, how are you?",
  "translation": "سلام، حالتون چطوره؟",
  "source_language": "en",
  "target_language": "fa",
  "style": "natural",
  "engine": "localtranslate",
  "engine_display_name": "LocalTranslate (Firefox models)",
  "duration_ms": 1735.99,
  "counts": {"source_words": 4, "source_chars": 19, "target_words": 3, "target_chars": 19, "segments": 1, "protected": 0},
  "quality": {"score": 100.0, "status": "acceptable", "issues": []},
  "warnings": [],
  "history_id": null
}
```

`TranslationResult` fields: `source`, `translation`, `source_language`,
`target_language`, `style`, `engine`, `engine_display_name`, `duration_ms`,
`timings_ms`, `counts`, `style_analysis`, `quality`, `protection`, `segments`,
`cache_hit`, `rewritten`, `rewrite_changes`, `warnings`, `options`,
`history_id`.

Returns 503 if the engine is unavailable or an explicit engine is unavailable,
400 for service validation, 422 for schema/limits/language/option errors.

### `POST /translate/batch`

Translate independent texts in order. Each item goes through the full pipeline
on its own; there is no shared context or glossary state between items.
Request body (`BatchTranslateRequest`) is the same as `TranslateRequest`,
except it has `texts` instead of `text`:

| Field | Type | Notes |
|---|---|---|
| `texts` | array of strings | 1–20 items; each 1–20,000 chars; total ≤ 50,000 chars |

A batch holds the translation gate for its duration and runs items
sequentially. Validation (size/limits/language/style/options/engine availability)
happens before the first item. If an item raises an engine error, the request
returns the corresponding 5xx/4xx error; earlier items may already have been
saved when `save_history` is true.

cURL:

```bash
curl -s http://127.0.0.1:8765/translate/batch \
  -H 'Content-Type: application/json' \
  -d '{
    "texts": [
      "Welcome to the guild, traveler.",
      "The guards are coming!",
      "The ancient sword of Eldoria lies beneath the mountain."
    ],
    "style": "natural",
    "save_history": false
  }'
```

Real response (full capture: [`examples/batch-response.json`](examples/batch-response.json); abridged):

```json
{
  "results": [
    {"source": "Welcome to the guild, traveler.", "translation": "به گیلد، مسافر خوش آمدید.", "engine": "localtranslate", "quality": {"score": 100.0, "status": "acceptable"}},
    {"source": "The guards are coming!", "translation": "نگهبان‌ها دارن میان!", "engine": "localtranslate"},
    {"source": "The ancient sword of Eldoria lies beneath the mountain.", "translation": "شمشیر باستانی Eldoria در زیر کوه قرار دارد.", "engine": "localtranslate"}
  ],
  "count": 3,
  "source_language": "en",
  "target_language": "fa",
  "style": "natural",
  "duration_ms": 8254.34
}
```

Response model (`BatchTranslateResponse`): `results` (one serialized
`TranslationResult` per input, in order), `count`, `source_language`,
`target_language`, `style` (actual resolved style), `duration_ms` (total wall
time including gate wait).

Batch errors: 422 for list/limit/language/style/option validation; 413 for an
oversized body; 503/502/504 for engine availability/errors/timeouts. Each result
keeps its own `quality`, `protection`, `warnings`, and `history_id` when
`save_history` is true.

---

## Language endpoints

### `POST /analyze-style`

```json
{"text": "من نمی‌دونم این کار رو انجام بدم."}
```

Returns `StyleResult`: `percentages` (for `conversational`, `neutral`, `formal`,
summing to exactly 100.0), `dominant`, `confidence`, `uncertain`, `mixed`,
`detected_expressions`, per-sentence `sentences`, `method`, `sample_size`,
`notes`. Text limit 20,000 chars.

### `POST /rewrite`

```json
{"text": "من قادر به انجام این کار نیستم.", "style": "natural"}
```

Returns `RewriteResult`: `text`, `style`, `changed`, `changes`, `warnings`.
Preset names are the same as `/translate`; `style` defaults to `natural`.
Text limit 20,000 chars.

### `POST /check-quality`

```json
{"source": "I can't do this.", "translation": "من نمی‌تونم این کار رو انجام بدم.", "style": "natural"}
```

Returns `QualityResult`: `score` (0–100), `status`
(`acceptable`/`needs_review`/`not_acceptable`), `issues`, `checks`,
`thresholds`, `summary`, `metrics`, `method`. The checker is a transparent
heuristic (`local-heuristics-v1`), not a grammar oracle, and is independent of
style percentages. Source and translation limits 20,000 chars.

---

## Glossary endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/glossary` | Query: `search`, `category`, `enabled_only`, `limit` (0–5,000) |
| POST | `/glossary` | Create; 201; JSON body is `GlossaryCreateRequest` |
| GET | `/glossary/export` | Query: `format=json\|csv`, `category`, `enabled_only` |
| POST | `/glossary/import` | JSON/CSV text (not a path); `replace`; ≤ 200,000 chars |
| GET | `/glossary/{entry_id}` | Fetch one; 404 if missing |
| PUT | `/glossary/{entry_id}` | Partial update; empty body = 400 |
| DELETE | `/glossary/{entry_id}` | Delete; 404 if missing |

`GlossaryCreateRequest` fields: `source` (required, ≤200), `target` (≤500),
`preserve`, `case_sensitive`, `category` (≤80), `notes` (≤500), `enabled`.

```bash
curl -s -X POST http://127.0.0.1:8765/glossary \
  -H 'Content-Type: application/json' \
  -d '{"source":"Quest","target":"مأموریت","category":"game"}'
```

Saved glossary entries are seeded once on a fresh database (36 defaults).
Per-request overrides via `/translate` are not persisted and do not modify the
glossary table.

---

## History endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/history` | Newest first. Query: `limit` (0–500, default 50), `offset`, `search` (source/translation/engine) |
| DELETE | `/history` | Delete all; returns `{"deleted": N}` |
| GET | `/history/count` | `{"count": N}` |
| POST | `/history/apply-retention` | Enforce retention now |
| GET | `/history/{id}` | Fetch one; 404 if missing |
| DELETE | `/history/{id}` | Delete one; 404 if missing |

Retention is default 10, values `0/10/25/50/100/-1`, applied immediately.

---

## Style examples and training

| Method | Path | Notes |
|---|---|---|
| GET | `/style/examples` | Query: `label` (`colloquial`/`neutral`/`formal`), `limit` 0–5,000 |
| POST | `/style/examples` | Create; 201; `{"text": "...", "label": "colloquial"}` |
| DELETE | `/style/examples` | Query: `label` optional; clears/deletes |
| DELETE | `/style/examples/{id}` | Delete one; 404 if missing |
| POST | `/style/train` | Retrain style model with saved examples; returns evaluation |
| GET | `/style/evaluate` | Evaluate current style model |

Label names use `colloquial`/`neutral`/`formal`; `conversational` is accepted as
an alias by the style subsystem and normalised to `colloquial`.

---

## Settings endpoints

| Method | Path | Notes |
|---|---|---|
| GET | `/settings` | Current settings (credential-like keys stripped) |
| PUT | `/settings` | Update; accepts either `{"settings": {...}}` or dotted keys directly |
| POST | `/settings/reset` | Reset all settings or one section (`?section=telegram`) |

Settings include history retention, API port, translation style/engine/batch
size, quality thresholds, privacy flags and Telegram enablement. Telegram owner
and group IDs are local configuration; public defaults are `0`.

---

## Telegram endpoint

### `GET /telegram/status`

Returns local Telegram/reporter metadata: configured/token-valid flags, masked
token, token file mode, bridge link status, proxy scheme (never credentials),
owner/group IDs from local config, reporter state, queue stats and settings.
The full token and token path are never returned. The endpoint performs no
network I/O.

---

## OpenAPI, versioning and compatibility

- `GET /openapi.json` is generated from the real app; the committed
  [`docs/openapi.json`](openapi.json) is checked for drift by
  `tests/test_openapi_export.py`. Regenerate with
  `.venv/bin/python scripts/export_openapi.py` (or `--check` in CI).
- The API is **unversioned in the path** (no `/v1` prefix). The application
  version (`1.0.0`) is reported by `/health`, `/status` and `/openapi.json`.
  Additive fields/endpoints may be introduced in
  1.x releases; breaking changes will bump the app/API version and be recorded
  in [`CHANGELOG.md`](../CHANGELOG.md). Clients should ignore unknown response
  fields and send only documented request fields.
- Current paths (23): `/health`, `/status`, `/metrics`, `/translate`,
  `/translate/batch`, `/analyze-style`, `/rewrite`, `/check-quality`,
  `/glossary`, `/glossary/export`, `/glossary/import`, `/glossary/{id}`,
  `/history`, `/history/count`, `/history/apply-retention`, `/history/{id}`,
  `/style/examples`, `/style/examples/{id}`, `/style/train`, `/style/evaluate`,
  `/settings`, `/settings/reset`, `/telegram/status`.
- `/docs` is FastAPI's Swagger UI; `/openapi.json` and the docs in this file are
  the offline references.

## Python example

```python
import requests

BASE = "http://127.0.0.1:8765"

health = requests.get(f"{BASE}/health", timeout=10).json()
print(health["engine_available"])

single = requests.post(
    f"{BASE}/translate",
    json={"text": "Hello, how are you?", "style": "natural", "save_history": False},
    timeout=120,
)
single.raise_for_status()
print(single.json()["translation"])

batch = requests.post(
    f"{BASE}/translate/batch",
    json={
        "texts": ["Welcome to the guild, traveler.", "The guards are coming!"],
        "style": "natural",
        "save_history": False,
    },
    timeout=180,
)
batch.raise_for_status()
for item in batch.json()["results"]:
    print(item["source"], "→", item["translation"], item["quality"]["status"])

# Per-request glossary override (not saved):
response = requests.post(
    f"{BASE}/translate",
    json={
        "text": "The Quest begins in Eldoria.",
        "glossary": [
            {"source": "Quest", "target": "مأموریت"},
            {"source": "Eldoria", "target": "الدوریا"},
        ],
        "save_history": False,
    },
    timeout=120,
)
response.raise_for_status()
print(response.json()["translation"])

# Error handling: explicit unavailable engine -> 503, no fallback.
bad = requests.post(
    f"{BASE}/translate",
    json={"text": "Hello", "engine": "argos", "save_history": False},
    timeout=30,
)
if bad.status_code == 503:
    print(bad.json()["detail"])
```

Use a generous client timeout for batch/real-engine calls (the server does not
impose an HTTP wall-clock timeout beyond the engine deadline). `requests`
timeouts are client-side only.

## Security considerations

- The server binds to `127.0.0.1`; `--host` rejects anything else. There is no
  authentication or TLS because it is a single-user loopback service. Any local
  process/user that can reach the port can use it; do not expose it publicly.
- No CORS middleware is installed; cross-origin browser calls are not allowed.
  A reverse proxy that rewrites Origin or exposes the port changes this model.
- Request limits (above) bound CPU/memory for input; the translation gate
  prevents concurrent engine jobs; history retention bounds stored records.
- Credential-like keys are stripped from `/status`, `/metrics`, `/settings` and
  `/telegram/status`. Never put secrets in `text`/`glossary` fields; translation
  content is not logged by the API.
- The optional Telegram transport is forced through SOCKS5 with no direct
  fallback. Telegram is not part of translation; see
  [`SECURITY.md`](SECURITY.md) and [`REPORTING.md`](REPORTING.md).
- Bind to loopback, keep the process under your user account, and do not run
  the API as root.

## Limitations

- English → Persian only; no other language pairs are implemented.
- Context (`context`) and `custom_instruction` have no effect with the bundled
  LocalTranslate adapter.
- No streaming, chunked job queue, cancellation, or WebSocket progress in the
  HTTP API; `/translate/batch` is synchronous per request. For long documents
  use the document API/CLI (`fex translate --input`) with checkpoints.
- `POST /settings` can change local app/Telegram configuration; it is intended
  for the local owner.
- `/docs` requires network for Swagger UI assets (see offline note).
