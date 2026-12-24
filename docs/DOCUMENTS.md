# Fex Translator — Documents

`fex.documents` translates whole documents while preserving their structure.
It is a library layer: the GUI/CLI/API all call the same stable public API, and
long books are processed unit by unit with atomic checkpoints for pause/resume.
Everything is local; no document content leaves the machine.

* Owner: Agent 7 — Documents
* Package: `src/fex/documents/`
* Demo wrapper: `scripts/document_demo.py`
* Tests: `tests/test_documents_*.py`
* Shared contracts: [`src/fex/core/contracts.py`](../src/fex/core/contracts.py), [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) §8

## Supported formats

`SUPPORTED_EXTENSIONS` contains these 13 dotted extensions (aliases such as
`.yml`, `.markdown` and `.ssa` are also accepted):

| Format | Extensions | What is preserved | What becomes translation units |
|---|---|---|---|
| Plain text | `.txt` | exact spaces, indentation, blank lines, newlines, BOM/encoding | each non-empty line |
| Markdown | `.md` (`.markdown`, `.mdown`, `.mkd`) | front matter, fences, indented code, inline code, links/images/autolinks, headings, lists, quotes, tables, reference definitions, HTML comments/tags | human text runs |
| EPUB | `.epub` | spine order, TOC, OPF metadata, CSS, images, fonts, inline XHTML tags, scripts/styles | visible text in spine HTML documents |
| DOCX | `.docx` | paragraph/heading styles, tables, images, numbering; paragraph-level formatting | paragraphs in body, tables, headers/footers |
| PDF | `.pdf` | source page order; extracted text layer | text-layer paragraphs (reflowed on export) |
| SRT | `.srt` | cue numbers, timecodes, `<i>`/`<font>`-style tags, line breaks | cue text lines |
| WebVTT | `.vtt` | `WEBVTT` header, NOTE/STYLE/REGION blocks, cue ids, settings, tags | cue text lines |
| ASS/SSA | `.ass` (`.ssa`) | `[Script Info]`, `[V4+ Styles]`, style/font fields, event fields, `{\i1}` override tags, `\N`/`\n`/`\h` | `Dialogue:` text fields only |
| JSON | `.json` | keys, key order, indentation style, `ensure_ascii` style, trailing newline | human string values only |
| YAML | `.yaml` (`.yml`) | keys, mapping order, multi-document structure | human string values only |
| XML | `.xml` | element order, tags, namespaces, attributes, comments/PIs, declaration | element text/tail and whitelisted human attributes |
| CSV | `.csv` | header row, row/column order, delimiter, quoting, embedded newlines | body cells (headers are never translated) |
| Gettext PO | `.po` (`.pot`) | header metadata, comments, flags, references, `msgctxt`, plural forms, existing/fuzzy/obsolete translations | msgids whose `msgstr` is empty |

Structured formats never translate object keys, IDs, URLs, e-mail addresses or
code-like values. Such string values are still reported as **skipped units** so
callers can see exactly what was intentionally left alone.

## Public API

```python
from fex.documents import (
    SUPPORTED_EXTENSIONS,
    Document,
    DocumentUnit,
    DocumentJobResult,
    load_document,
    translate_document,
)

document = load_document("book.epub")       # parse only, no translation
result = translate_document(
    "book.epub", "book.fa.epub", service,
    style="natural",
    options=None,             # TranslationOptions or mapping
    progress=callback,        # ProgressEvent -> None (or object with .emit)
    should_pause=None,        # threading.Event / callable returning bool
    resume=True,
    checkpoint_dir=None,      # default: <data>/jobs
    allow_partial=False,
)
print(result.job_id, result.status, result.translated_units, "/", result.total_units)
```

`service` is normally a `fex.app.service.FexService`. Any object exposing
`translate(text, options=..., save_history=False)` works, and a plain callable
can be passed instead (or via the keyword-only `translate_fn=...`). Unit
translations are requested with `save_history=False`, so a book does not flood
the text history; aggregate usage stats are still recorded by `FexService`.

### Models

* `Document` — `path`, `format`, ordered `units`, `metadata`, `warnings`,
  `source_hash`; `template` holds the format-specific structure and is not
  serialised by `to_dict()`.
* `DocumentUnit` — `index`, `unit_id`, `source`, `translated`, `kind`,
  `translatable`, `status` (`pending` / `translated` / `skipped` / `failed`),
  `error`. `unit.text` returns the translation when present, else the source.
* `DocumentJobResult` — `job_id`, `output_path`, `status` (`completed`,
  `partial`, `paused`), `total_units`, `translatable_units`,
  `translated_units`, `skipped_units`, `failed_units`, `pending_units`,
  `partial_exported`, `output_written`, `paused`, `resumed`, `resumed_from`,
  `checkpoint_path`, `failed_details`, `warnings`, `duration_ms`,
  `resume_state`, `metadata`. Convenience aliases: `total`, `translated`,
  `skipped`, `failed`, `completed`.

`result.status == "completed"` means the output was written and no checkpoint
remains. A valid document whose units are all skipped exports unchanged with
`completed` and `translated_units == 0`; a document with no units at all raises
`DocumentError`.

### Progress

`progress` receives `fex.core.contracts.ProgressEvent` objects. Stages are
`load`, `translate`, `checkpoint`, `export`, `done`, plus terminal/control stages
`paused`, `error`, `interrupted`. `current` is the number of translated
translatable units, `total` the translatable unit count, and `fraction` is
derived by `ProgressEvent`. `payload` contains the job id, format, counts and
flags — **never translated text**. Callback exceptions are ignored.

### Pause, resume and partial output

* `should_pause` may be a `threading.Event`, any object with `.is_set()`, a
  callable returning truthy, or a bool. It is checked before every unit.
* On pause the checkpoint is saved with `status="paused"` and the function
  returns a result with `paused=True`; no output is written unless
  `allow_partial=True`.
* `allow_partial=True` also exports a best-effort document after pause or after
  per-unit failures. Untranslated/failed units stay in the original language
  (DOCX leaves those paragraphs untouched; PO keeps an existing/original
  `msgstr`; other formats fall back to the source text).
* Per-unit engine errors are recorded in `failed_details` and the checkpoint.
  With `allow_partial=False` the job saves the checkpoint and raises
  `DocumentError`; retry with `resume=True` after fixing the engine.
* `KeyboardInterrupt`/`SystemExit` save an `interrupted` checkpoint and are
  re-raised. `resume=False` ignores and overwrites any previous checkpoint.
* Resume is validated against the input file SHA-256, format, style and unit
  counts. If the input changed, the old checkpoint is discarded (and
  `resume_state["input_changed"]` is true); if style changed it is discarded too.
  A corrupt or unreadable checkpoint is ignored with a warning.
* Units are processed in order in batches of 64 by default (`options` mapping
  key `document_batch_size` or env `FEX_DOCUMENT_BATCH_UNITS` overrides this).

## Checkpoint format and storage

* Default directory: `~/.local/share/fex-translator/jobs/` (respects
  `FEX_DATA_DIR` and `service.paths.jobs_dir`); override with `checkpoint_dir`.
* File name: `<job_id>.json`. `job_id` is `doc-` + the first 16 hex characters
  of SHA-256 of the resolved input path, so the same input always produces the
  same id across runs (independent of output path, style or engine).
* Directory mode `0700`, file mode `0600`; writes are atomic
  (`temp file in same directory + fsync + os.replace`).
* Only **translations** are stored — not a second copy of the source and not
  the rendered output. Completed jobs delete their checkpoint.
* Fields:

```json
{
  "schema": 1,
  "version": 1,
  "job_id": "doc-0123456789abcdef",
  "format": "txt",
  "input_path": "/abs/path/book.txt",
  "input_sha256": "…",
  "input_size": 12345,
  "input_mtime_ns": 1700000000000000000,
  "output_path": "/abs/path/book.fa.txt",
  "style": "natural",
  "options": {"style": "natural", "engine": "auto", "quality_check": true},
  "total_units": 2000,
  "translatable_units": 1900,
  "status": "running",
  "created_at": "2026-12-24T00:00:00Z",
  "updated_at": "2026-12-24T00:00:05Z",
  "translations": {"0": "…", "1": "…"},
  "failed": {"7": "RuntimeError: engine exploded"},
  "warnings": [],
  "counts": {"translated": 2, "skipped": 100, "failed": 1, "pending": 1897}
}
```

`status` while stored is one of `running`, `paused`, `interrupted`, `incomplete`
(per-unit failures; the checkpoint is kept whether or not `allow_partial`
produced output), or `failed` (output write failed).
On resume, translations are applied by unit index only when the fingerprint and
counts match. If the source file, style or job id changes, the checkpoint is
discarded.

## Format notes and limitations

### Plain text

Lines are units; leading/trailing spaces and every newline are literal template
text. UTF-8/UTF-16/UTF-32 BOMs and UTF-8 are detected; a legacy single-byte
source encoding is preserved only if it can encode the Persian result,
otherwise output is UTF-8. TXT has no inline markup awareness.

### Markdown

* YAML/TOML front matter (leading `---` / `+++` block) is never translated.
* Fenced and indented code blocks, inline code spans, HTML comments, autolinks,
  bare URLs/e-mails, entities and link/image destinations are raw.
* Inline emphasis markers are kept raw, so `This is **bold** text` becomes
  separate small units (`This is`, `bold`, `text`) — structure is guaranteed,
  but translation context is reduced for heavily marked-up sentences.
* Reference-link definitions (`[id]: url "title"`) are preserved verbatim; the
  visible label of `[label][id]` links is translated.
* Translation is line-based; soft-wrapped paragraphs are split by line (same as
  the core segmenter). Complex/extension Markdown beyond headings, lists,
  blockquotes, task lists, footnotes, tables and fenced/indented code is not
  fully parsed.
* `<pre>`, `<script>`, `<style>`, `<textarea>` blocks are raw. Other inline HTML
  tags are preserved while their text is translated.

### Subtitles

* Cue numbers, timestamps, WebVTT settings/ids and ASS style/timing fields are
  never translated. Tags such as `<i>`, `<c.class>`, `<v Speaker>` and ASS
  `{\i1}` / `\N` are preserved.
* ASS only `Dialogue:` text is translated; `Comment:` and other event lines are
  kept verbatim. ASS drawing-mode segments are not specially detected.
* Cue lines are translated independently; a multi-line subtitle is multiple
  units. Files with no cues (or no `WEBVTT` header) raise `DocumentError`.

### JSON / YAML / XML

* Keys/tags/attributes and order are preserved; values under identifier-like
  keys (`id`, `url`, `href`, `slug`, `code`, `email`, `color`, …) are skipped.
  Skipping is heuristic and conservative (see `textutil.py`); review results if
  a domain-specific key such as `name` holds an identifier.
* JSON preserves indentation width, compact style and `ensure_ascii` style where
  detectable; inline objects may be expanded over multiple lines. Key order is
  preserved.
* YAML uses PyYAML `safe_load`/`safe_dump`: comments, anchors/aliases, exact
  quote style and flow style are **not** preserved. Structure, keys, order,
  multi-document streams and scalar values are preserved.
* XML disables entity resolution, DTD loading and network access. Comments and
  processing instructions are preserved, but CDATA boundaries and declaration
  quoting are normalised. Only a whitelist of human-facing attributes
  (`title`, `alt`, `summary`, `description`, `label`, `tooltip`,
  `placeholder`, `caption`, `subtitle`, `heading`, `text`, `message`,
  `aria-label`, `aria-description`, `prompt`, `hint`, `help`) is translated.
  `code`, `pre`, `script`, `style`, `svg`, `math`, `url`, `uri`, `id`, `guid`,
  `uuid`, `sku` and `isbn` subtrees are untouched.
* XML whitespace text nodes are not translation units; text/tail strings with
  Latin letters are translated with their surrounding whitespace preserved.
* Invalid JSON/YAML/XML raises `DocumentFormatError`; empty files raise
  `DocumentError`.

### CSV

* The first row is always treated as a header and is never translated. This is
  a documented assumption: header-less CSVs need their header row added or
  must be edited manually.
* Delimiter (`,`, `;`, tab, `|`), quote character, doubled quotes and embedded
  newlines are detected and preserved. Output quoting is normalised to minimal
  quoting, or all-quoted when every input line was fully quoted.
* A column whose header is identifier-like (`id`, `url`, `email`, …) is skipped
  entirely; other cells are translated unless a value is code-like.
* Output preserves row/column order, row lengths and the source trailing
  newline. Empty or header-only files have no translatable units.

### PO

* Only entries with an empty `msgstr` (singular) or empty plural forms are
  translated; existing translations, fuzzy entries and obsolete entries are
  preserved. Header metadata is untouched.
* Comments, references, flags, `msgctxt`, `msgid_plural` and plural form keys
  are preserved. For plural forms, form `0` is translated from `msgid`; other
  forms use `msgid_plural`. Existing plural keys are kept; if none exist, `0`
  and `1` are created.
* URLs/identifiers in msgids are skipped (reported as skipped units) and their
  empty `msgstr` stays empty.
* Formatting is re-emitted by `polib` using the file's wrap width; line wrapping
  and header comment layout may be normalised. Fuzzy entries produce a warning.

### EPUB

* Only HTML/XHTML items of type document are processed; nav/NCX/TOC documents,
  OPF metadata, CSS, images, fonts, scripts and styles are untouched. Visible
  text and whitelisted attributes (`alt`, `title`, …) in spine documents are
  translated; inline markup is preserved (sentinels are resolved before XML
  serialisation).
* Package bytes are rewritten by `ebooklib`; spine order, TOC entries, metadata
  and media items are preserved semantically, while zip timestamps/order and
  XML declaration quoting may change.
* DRM/encrypted or unreadable EPUBs raise `DocumentFormatError`. EPUB packages
  with no readable HTML document are rejected.

### DOCX

* Translation is paragraph-level. The translated text is placed in the first
  text-bearing run and other **text** runs are emptied, so paragraph/heading
  styles, numbering, tables and images survive but bold/italic/colour mixes
  inside a translated paragraph do not. Paragraphs containing hyperlinks are
  preserved untranslated (and counted in a warning) so links are never broken.
* Body, table (including nested tables), and header/footer paragraphs are
  processed. Text boxes, charts, equations, fields, comments and tracked
  changes are not translated. Image-only paragraphs are left untouched.
* Invalid/non-zip files raise `DocumentFormatError`.

### PDF

* Import reads the **extractable text layer** with `pypdf`. Scanned or
  image-only PDFs raise `DocumentError`; encrypted PDFs that cannot be opened
  with an empty password raise `DocumentFormatError`.
* Export is a **reflowed RTL document**, not a layout-preserving overlay: each
  translated source-page block becomes right-aligned Vazirmatn paragraphs
  shaped with `arabic-reshaper` + `python-bidi`; page breaks separate non-empty
  source pages, so source page order is preserved, but columns, fonts, images,
  links, annotations and exact pagination are not. Page count can change.
* The bundled `resources/fonts/Vazirmatn-Regular.ttf` must be present for PDF
  export.

## CLI example

The library is format-agnostic; the GUI/CLI can call `translate_document`
directly. A runnable CLI demo lives in `scripts/document_demo.py`:

```bash
# Translate in place-adjacent output: book.fa.epub next to book.epub
.venv/bin/python scripts/document_demo.py book.epub

.venv/bin/python scripts/document_demo.py book.epub book.fa.epub \
    --style conversational

# Subtitles with partial export if the engine fails midway
.venv/bin/python scripts/document_demo.py episode.srt episode.fa.srt \
    --allow-partial

# Ignore an old checkpoint and start over; custom job directory
.venv/bin/python scripts/document_demo.py book.docx book.fa.docx \
    --no-resume --checkpoint-dir /tmp/fex-jobs

.venv/bin/python scripts/document_demo.py --list-formats
```

The demo exits `0` on completion, `4` when paused (resume by rerunning the same
command), `5` on a partial export, `130` on Ctrl-C (checkpoint kept) and `1` on
other document errors.

## Python example with a fake/test service

```python
from types import SimpleNamespace
from fex.documents import translate_document
from fex.app.service import FexService

# Real application service (engine, glossary, quality, stats):
service = FexService()
result = translate_document("notes.md", "notes.fa.md", service, style="natural")

# Deterministic test double: any object with .translate(...) works.
class Fake:
    def translate(self, text, options=None, save_history=False):
        return SimpleNamespace(translation="ترجمه " + text)

translate_document(
    "notes.md", "notes.fa.md", Fake(), checkpoint_dir="/tmp/fex-jobs"
)
service.shutdown()
```

`load_document` only parses. `Document.to_dict()` and
`DocumentJobResult.to_dict()` are JSON-serialisable for API responses; the
format template is deliberately excluded.

## Privacy and security

* All parsing, translation and export happens locally. Document content is
  never sent to Telegram, logs, telemetry or debug output by this package.
  `ProgressEvent.payload` carries counts/ids only.
* Checkpoints contain translated text (user content). They live in
  `~/.local/share/fex-translator/jobs/` (or the caller's `checkpoint_dir`) with
  directory `0700` and files `0600`, are written atomically, and are deleted on
  successful completion. Paused/failed/partial/interrupted checkpoints remain
  so the job can be resumed — delete the jobs directory to remove them.
* The checkpoint does not duplicate the source document or the rendered output;
  it stores only unit-index → translated-string entries (plus failed error
  strings, which may include an engine exception message).
* Comments such as PO translator notes and XML comments are preserved in output
  but are not stored separately in checkpoints. Nothing is written to history
  per unit (`save_history=False`); aggregate stats may be recorded by the
  service.
* XML parsing disables external entities, DTD loading and network access to
  avoid XXE-style file/network access. YAML uses `safe_load`; JSON uses the
  standard parser. PDF export embeds only the bundled Vazirmatn font.
* Output permissions follow the process umask. For sensitive documents, choose
  an output path with appropriate permissions and delete the jobs directory if
  you do not intend to resume.
* Never pass secret-bearing documents to a service you do not control; the
  package itself performs no network calls.

## Tests

```bash
PYTHONPATH=src .venv/bin/python -m pytest tests/test_documents_*.py
# Real LocalTranslate engine test (marked integration; skips if unavailable)
PYTHONPATH=src .venv/bin/python -m pytest -m integration tests/test_documents_integration.py
# Or exclude integration tests from a full run
PYTHONPATH=src .venv/bin/python -m pytest -m "not integration"
```

Coverage includes: every format round-trip (identity), invalid/empty inputs,
timestamps/numbering/tags, valid JSON/YAML/XML/PO, PO comments/flags/references/
plurals, Markdown fences/inline code/links/tables/frontmatter, EPUB/DOCX
readability and media preservation, PDF import/reflowed export, checkpoint
resume/pause/partial/interruption, corrupt/changed-input checkpoints, and a
2,000-paragraph synthetic TXT memory check.
