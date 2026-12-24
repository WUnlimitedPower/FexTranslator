# Engine Research — LocalTranslate (primary) and Argos (optional)

_Research and measurements completed: 2026-12-24 (UTC)._
_Owner: Agent 2 — Translation Engine._
_Scope: `src/fex/engines/**`, `tests/test_engines.py`, `scripts/bench_engine.py`,
`docs/ENGINE_RESEARCH.md`, plus the generated benchmark artifacts
[`docs/engine_benchmark.json`](engine_benchmark.json) and
[`docs/engine_benchmark_table.md`](engine_benchmark_table.md)._

Everything in the **measured** sections below was observed on this machine with
the installed Flatpak app; nothing is estimated or invented. External facts
(upstream repositories, package indexes) are linked and dated. The benchmark
numbers were recorded in one sequential run while the desktop was busy; the load
average is reported with them and the raw per-sample values are in the JSON.

## 1. Outcome

- **Primary engine: `localtranslate`** — the official CLI mode of the installed
  Flatpak `dev.ters.LocalTranslate` **0.6.0**:
  `flatpak run --command=localtranslate dev.ters.LocalTranslate --from en --to fa`,
  reading text from stdin and writing Persian to stdout. No GUI automation and
  no private/Flatpak-internal APIs are used.
- **en→fa model**: the Firefox Translations **tiny** intgemm model bundle,
  **21,615,516 bytes (21.62 MB / 20.61 MiB)** under the Flatpak install.
  Its SHA-256 matches the Mozilla model registry entry for `en-fa` exactly.
- **Licenses**: LocalTranslate app **GPL-3.0-only**; bundled Firefox translation
  models **MPL-2.0**, verified from the `LICENSE` file shipped inside the model
  directory (first line: `Mozilla Public License Version 2.0`), not guessed.
  See §5.
- **Optional fallback: `argos`** — adapter implemented and unit-tested with a
  fake `argostranslate` module, but not installed on this machine and **not
  selected** as the primary engine (heavy Python/ML dependency stack, larger
  model package, no measured quality advantage). See §8.
- **Manager API** (`EngineManager`) is unchanged from the contract in
  `docs/ARCHITECTURE.md` §5 and is consumed by the pipeline as
  `translate` / `translate_batch` / `status` / `name`.
- **Real translations work** (dialogue, fantasy, technical, numbers,
  placeholders) and **66 tests pass** (60 mocked unit tests + 6 real integration
  tests). Two real bugs in the pre-existing adapter were found and fixed, and
  the model probe was hardened; see §11.
- **Important integration findings for the Lead**:
  1. The current pipeline default `TranslationOptions.batch_size = 4` makes a
     50-segment document spawn **13** LocalTranslate processes. Measured:
     **21.72 s** vs **2.21 s** for a single 50-segment engine batch (**9.84×
     slower**). The engine supports up to 500 lines / 60,000 characters per CLI
     call.
  2. Pipeline placeholder-protection retries call `engine.translate` per
     segment; a placeholder-heavy 50-segment spot check triggered **20 extra
     CLI calls (29.46 s)** on top of one 50-segment batch (1.95 s). A
     no-placeholder 35-segment document finished in 3.61 s end-to-end.
  Both are pipeline settings (outside this task's write scope); see §9.5 and
  §9.7.
- **No token metric exists** at the engine layer; only characters/segments and
  sampled CPU/RSS. The GUI/dashboard must show `N/A` for token usage.

## 2. Machine and software under test

| Item | Value (measured) |
|---|---|
| CPU | Intel Core i5-6500 @ 3.20 GHz — 4 logical CPUs, CPU-only |
| RAM | 7.4 GiB total; 2.1 GiB available at benchmark start |
| OS / kernel | Linux Mint 22.3 / `7.0.0-56-generic` |
| Python | 3.12.3 (project `.venv`) |
| psutil | 7.2.2 |
| Flatpak | 1.14.6 |
| `taskset` | `/usr/bin/taskset` |
| Repository state at run | commit `984762b`, dirty (this task's uncommitted changes) |
| Load average at benchmark start / end | `[3.80, 5.00, 5.12]` → `[5.34, 5.19, 5.18]` |

The desktop is shared with other running applications and teammates (the load
average was roughly 4–9 during the work), so wall-clock timings carry noise.
The benchmark interleaves batch sizes per round and reports medians; raw samples
are in `docs/engine_benchmark.json`. For final release numbers, rerun
`scripts/bench_engine.py` on an idle machine.

## 3. Investigation steps

1. **Installed app identity** via `flatpak info dev.ters.LocalTranslate`,
   `flatpak info --show-location ...`, and the app's `metadata` file; read the
   bundled license files under `files/share/licenses/`.
2. **Model discovery**: located the model directory under the Flatpak install,
   read `registry.json`, listed file sizes, computed SHA-256, and read the
   model bundle's `LICENSE`.
3. **CLI probing** (all against the real installed binary):
   - `--help`, `--version`, `--list-languages`;
   - stdin/stdout round trips for single lines, multiple lines, trailing
     newlines, blank lines, indentation, CRLF, long sentences, numbers/dates,
     quotes, emoji, placeholder-like tokens;
   - error cases: empty/whitespace stdin, unknown language pair, unknown option;
   - `--json` availability; `--env` support; headless operation without
     `DISPLAY`/`WAYLAND_DISPLAY`;
   - `taskset` affinity and `--env` propagation inside the sandbox.
4. **Source review** of the upstream CLI (`main.cpp`, `translation_bridge.cpp`,
   the man page) and the Flathub manifest to understand model lookup, exit
   codes, error text, and how the models are bundled.
5. **Upstream model registry cross-check**: fetched Mozilla's
   `models.json`, matched the installed `en-fa` model by SHA-256 and recorded
   architecture/parameters/upstream evaluation metrics.
6. **Argos research** (PyPI metadata, `argospm-index`, model package size via an
   HTTP HEAD request). Argos was **not installed** (optional extra; would pull a
   large ML stack); its adapter is exercised with a fake module in tests.
7. **Adapter verification and tests** with mocked `subprocess` plus real
   integration tests, including intentionally reproducing the timeout-orphan
   and old-Flatpak `--env` bugs before fixing them.
8. **Benchmarking** with process-tree sampling (see §9.1), producing JSON and a
   readable Markdown table, and recording the model/app metadata with them.

## 4. Installed application identity

From `flatpak info dev.ters.LocalTranslate` and the app's `metadata`:

| Field | Value |
|---|---|
| ID | `dev.ters.LocalTranslate` |
| Ref / arch / branch | `app/dev.ters.LocalTranslate/x86_64/stable` |
| Version | **0.6.0** (installed; `--version` prints `LocalTranslate 0.6.0`) |
| License | **GPL-3.0-only** |
| Origin / collection | `flathub` / `org.flathub.Stable` |
| Installation | system (`/var/lib/flatpak/app/...`) |
| Installed size | 2.7 GB (all 51 languages / 92 language pairs ship in one bundle) |
| Runtime / SDK | `org.kde.Platform/x86_64/6.10` / `org.kde.Sdk/x86_64/6.10` |
| Commit | `ff8ef5874f01677308f41ff804bb83107c1b180ccfe5c46ef56c7816872d7966` |
| Build date | 2026-06-07 09:34:32 UTC (`Merge flathub/0.6.0`) |
| Flatpak command | `localtranslate` |
| Sandbox context | shared ipc; x11/wayland/fallback-x11 sockets; dri device; `xdg-config/kdeglobals:ro`; **no network permission** |
| Upstream | [terslang/LocalTranslate](https://github.com/terslang/LocalTranslate) — not affiliated with Mozilla |

Notes:

- The installed Flatpak is 0.6.0. At research time the upstream Flathub manifest
  on `master` referenced LocalTranslate **v0.7.0** and runtime 6.11, and the
  upstream `main.cpp` has a `--json` option that 0.6.0 does **not** have
  (`--json` → `LocalTranslate: Unknown option 'json'.`, exit 1). The adapter
  therefore uses only plain-text stdin/stdout, which works on 0.6.0 and should
  remain valid on 0.7.0; re-verify when 0.7.0 reaches the installed system.
- `flatpak remote-info flathub dev.ters.LocalTranslate` on this machine still
  reports 0.6.0 as the remote version (the remote metadata is cached).
- No `network` permission is in the app metadata; the CLI translation path is
  fully offline.
- The CLI works **headless**: with `DISPLAY`, `WAYLAND_DISPLAY`, and
  `XDG_SESSION_TYPE` unset, `printf 'Hello, world!' | flatpak run
  --command=localtranslate ... --from en --to fa` returned `سلام، دنیا!` and
  exit 0. Entering CLI mode only requires an argument (`argc > 1`); the GUI
  (`QGuiApplication`) is never started by the adapter.

## 5. Models and licenses

### 5.1 Installed en→fa model

Location (from the probe, on the host):

```
/var/lib/flatpak/app/dev.ters.LocalTranslate/x86_64/stable/ff8ef587.../files/share/localtranslate/models/firefox/
```

| Artifact | Size (bytes) | Size | SHA-256 |
|---|---:|---:|---|
| `model.enfa.intgemm.alphas.bin` | 17,141,051 | 17.14 MB | `456ad3952bcc59d208c76baba4dcef340ee4239416bd760d6fec27f9a16228f8` |
| `lex.50.50.enfa.s2t.bin` | 3,631,332 | 3.63 MB | `8542e7fb2bfa3a11b89f8392b8adb0dbbf863cd34569488b7c4535a91c3ae6b4` |
| `vocab.enfa.spm` | 843,133 | 0.84 MB | `6435d3d9d766159fe192ab90892540b438ad7adb7ab4ea4049f68d0b4cdea3bd` |
| **Total (3 model files)** | **21,615,516** | **21.62 MB / 20.61 MiB** | — |
| `registry.json` (metadata for all pairs) | 30,602 | 0.03 MB | `af45bce4c6840fd6ce1b94e7d2a8d79fbe47c08a7f597c361c29a33410f1b6c3` |
| `LICENSE` (model bundle) | 16,725 | 0.02 MB | `1f256ecad192880510e84ad60474eab7589218784b9a50bc7ceee34c2b91f1d5` |

The whole `models/firefox/` directory contains **281 files / 2,235,905,298 bytes
(2.24 GB)** covering **92 language pairs**; Fex only uses the 21.6 MB en→fa
slice but does not copy or trim the installed app.

`registry.json` for the pair:

```json
"enfa": {
  "model": {"name": "model.enfa.intgemm.alphas.bin", "size": 17141051},
  "lex":   {"name": "lex.50.50.enfa.s2t.bin",       "size": 3631332},
  "vocab": {"name": "vocab.enfa.spm",                "size": 843133}
}
```

### 5.2 Which Firefox model is it?

The LocalTranslate build script flattens the Firefox model variants in the order
`tiny` → `base-memory` → `base`, keeping the first files found per language, so
the bundled models are the smallest variants. Mozilla's model registry
(`models.json`, generated 2026-12-23T00:51:24Z at research time) lists exactly
one `en-fa` entry:

| Field | Value |
|---|---|
| Architecture | `tiny` (release status `Release`) |
| Source → target | `en` → `fa` |
| Export path | `models/en-fa/h1-2025_c_TYU1BOTByxOnnkAunO7g/exported/` |
| Model uncompressed size / hash | 17,141,051 bytes / `456ad395…28f8` — **matches the installed file** |
| Parameters | 16,907,062 (encoder 6,314,532; decoder 2,400,528) |
| Upstream FLORES-200+ metrics | BLEU 23.6923; chrF 53.3109; chrF++ 51.2887; COMET-22 0.8462; spBLEU 36.1426; MetricX-24 2.8699; MetricX-24-QE 2.5245 |

The metrics above are **upstream Mozilla evaluation numbers** for the model on
FLORES-200+, not a local evaluation by Fex; they give context for the expected
quality ceiling. No local BLEU/COMET was computed.

### 5.3 Licenses — verified, not guessed

| Component | License | How verified |
|---|---|---|
| LocalTranslate app 0.6.0 | **GPL-3.0-only** | `flatpak info` field `License`, app metadata `<project_license>GPL-3.0-only</project_license>`, app `LICENSE` file begins `GNU GENERAL PUBLIC LICENSE Version 3`, and source headers carry `SPDX-License-Identifier: GPL-3.0-only` |
| Firefox translation models (en→fa bundle) | **MPL-2.0** | Bundled `models/firefox/LICENSE` first line is `Mozilla Public License Version 2.0`; model bundle's license file is copied from the Firefox model distribution; [mozilla/firefox-translations-models](https://github.com/mozilla/firefox-translations-models) GitHub metadata reports `MPL-2.0` (repo archived; successor [mozilla/translations](https://github.com/mozilla/translations) is also `MPL-2.0`) |
| LocalTranslate bundled 3rd-party libs | files shipped under `files/share/licenses/dev.ters.LocalTranslate/` | e.g. `kotki` MPL-2.0; `marian-lite`, `intgemm`, `sqlite-cpp` MIT; `sentencepiece-browsermt` Apache-2.0; `mecab` tri-license (GPL/LGPL/BSD); `openblas`, `protobuf`, `rapidjson`, `yaml-cpp`, `pathie-cpp`, `cli-11` license files present |
| Argos Translate (optional) | **MIT or CC0-1.0** (dual) | PyPI `argostranslate` README: “dual licensed under either the MIT License or Creative Commons CC0”; classifier MIT |
| Argos en→fa model package | **Not verified** | `argospm-index` JSON has no license field; the `.argosmodel` package was not downloaded/installed |

Practical implications:

- Fex Translator (MIT) does **not** link GPL code or bundle the LocalTranslate
  binary/models; it invokes the separately installed Flatpak app through its
  documented CLI. The GPL/MPL/third-party obligations for the app and models
  remain with that Flatpak distribution. This is an engineering assessment, not
  legal advice; review before bundling or redistributing anything.
- If Fex's installer downloads/installs LocalTranslate, keep the Flatpak
  install as the delivery mechanism and do not strip its license files.
- Model training-data licenses were **not** audited; the MPL-2.0 file covers the
  model distribution as shipped in the bundle.

## 6. CLI behavior observed on the installed build

| Case | Observed behavior |
|---|---|
| Input via stdin | `printf 'Hello, world!' \| flatpak run --command=localtranslate dev.ters.LocalTranslate --from en --to fa` → `سلام، دنیا!`, exit 0 |
| Multiple lines | One output line per input line, in order; a trailing newline in the input produces an extra blank output line |
| Blank line in input | Preserved as a blank output line |
| Leading spaces | Preserved (e.g. `  indented` → `  خط فرورفتگی.`) |
| Empty / whitespace-only stdin | Prints `Language pair "enfa" not available.` on **stdout** with **exit 0** |
| Unknown pair (e.g. en→xx) | Prints `Language pair "enxx" not available.` on **stdout**, exit 0 |
| Unknown option (`--bogus`, `--json` in 0.6.0) | `LocalTranslate: Unknown option '...'` on **stderr**, exit 1 |
| `--version` | `LocalTranslate 0.6.0`, exit 0 (still constructs the translation bridge first) |
| `--list-languages` | 51 languages (`ar … zh`), including `en` and `fa` |
| Headless | Works with `DISPLAY`/`WAYLAND_DISPLAY` unset |
| `--env=VAR=VAL` | Supported by Flatpak 1.14.6 and forwarded into the sandbox (verified with `--command=sh`: `OMP=2 OPENBLAS=2 MKL=2`) |
| `taskset -c 0,1 flatpak run …` | Affinity visible inside the app (`Cpus_allowed_list: 0-1`) |
| `--json` | Not present in 0.6.0 (present in upstream `main.cpp` for later versions) |

Upstream source (`main.cpp`, `translation_bridge.cpp`) confirms the mechanism:
CLI mode is entered when `argc > 1`; text is read from stdin when no positional
argument is given; `TranslationBridge` scans
`<XDG_DATA_DIRS>/localtranslate/models/firefox/registry.json` with `kotki`, and
`translate()` returns `Language pair "<pair>" not available.` (non-empty string,
hence exit 0) when the model returns an empty result. The model is loaded inside
the CLI process and released when that process exits.

**Placeholder / markup behavior (raw engine):** short sentences preserved
`[[FEX_0]]`, `{{FEX_0}}`, `⟦FEX_0⟧`, `{player_name}`, `%s`, `$var`,
`https://…`, and `` `print(1)` `` (8/8 markers, §9.6). In longer sentences the
tiny model can **drop or corrupt** bracket tokens: e.g.
`Click [[FEX_0]] to save version 2.4.1 on 2026-06-07.` → the `[[FEX_0]]` token was
dropped while numbers/dates survived; `Open [[FEX_0]] and [[FEX_1]].` produced
`[[FEX_1]]]` (extra bracket) in an exploratory run. This is model behavior, not
a CLI error; exact token preservation is the pipeline's protection/retry/fallback
job (`docs/ARCHITECTURE.md` §4).

## 7. Adapter design and CLI integration rationale

Implemented in `src/fex/engines/localtranslate.py`; manager in
`src/fex/engines/manager.py`. Why the official CLI:

- It is a **documented, supported entry point** (man page and README show
  `echo "Good Morning" | localtranslate --from=en --to=de`), not a private API or
  GUI automation; it does not require X11/Wayland (QCoreApplication in CLI mode).
- It uses the **installed Flatpak app and its bundled models** as-is: no model
  downloads, no Python ML stack, no network, and no redistribution of the app or
  models by Fex.
- It keeps the sandbox boundaries intact and works offline (the app has no
  network permission).
- The trade-off is a **short-lived process per call** (no resident model) — see
  §9 and §10.

How the adapter behaves (verified by tests):

- **Availability probe** (`is_available`, cached with a 30 s TTL): locates
  `flatpak`, runs `flatpak info <app>` for version/install info and
  `flatpak info --show-location`, then checks the three model files and
  `registry.json` under `files/share/localtranslate/models/firefox`. If the app
  is installed and the model directory is readable but the en→fa files or
  registry are missing/incomplete, the engine reports **unavailable** with a
  clear error (so the manager can fall back to another engine). If the install
  layout cannot be inspected, it stays available and lets the CLI be the source
  of truth (no guess-based unavailability). Probe cost: **median 55.4 ms** on
  this machine.
- **CPU thread limiting**: `taskset -c <allowed cpus>` when `taskset` exists and
  `use_taskset` is on; `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`,
  `MKL_NUM_THREADS`, `NUMEXPR_NUM_THREADS` in the host env; and
  `--env=OMP_NUM_THREADS=…`, `--env=OPENBLAS_NUM_THREADS=…`,
  `--env=MKL_NUM_THREADS=…` passed to `flatpak run` because Flatpak does not
  forward arbitrary host variables (propagation verified, §6). Default
  `TranslationOptions.cpu_threads = 2`; all calls are serialised by a re-entrant
  lock (golden rule 3).
- **Old Flatpak compatibility**: if a Flatpak release rejects `--env`
  (`Unknown option`), the adapter disables env flags for the rest of that engine
  instance and retries once. See §11 bug 1.
- **Invocation input**: non-blank lines are joined with `\n` (no trailing
  newline) and sent to stdin; the adapter expects one output line per input
  line. Blank / whitespace-only lines and segments are preserved without being
  sent. Max chunk: 500 lines or 60,000 characters per CLI call; larger inputs
  are split into chunks (each a new process).
- **Output validation**: because the CLI prints some errors on **stdout with
  exit 0**, stdout lines are matched against known error patterns (`Language
  pair … not available`, `language << … not found`, `usage:`, `unknown option`,
  `localtranslate: … error`) before being trusted. Non-zero exit codes include
  truncated `stderr` diagnostics. Diagnostics are whitespace-collapsed and
  truncated; **user source text is never included** in error messages.
- **Line mapping**: if the CLI returns a different number of lines than
  requested, the adapter retries the chunk **line by line** and, if a single
  line still wraps, joins the wrapped lines (never shifts translations onto the
  wrong segment). A batch always returns exactly `len(segments)` strings; empty
  segments are returned untouched with their original whitespace. CRLF line
  endings in a multi-line segment are preserved as CRLF in the output.
- **Timeout**: `base 20 s + 0.1 s/line + chars/500 s`, clamped to `[1, 600] s`
  (override via `timeout_seconds`). On timeout (or `KeyboardInterrupt`), the
  adapter kills the **whole process group** (`start_new_session=True` +
  `killpg(SIGKILL)`) and reaps the pipes; partial output is discarded. See §11
  bug 2.
- **Memory reporting**: the model is not resident between calls.
  `get_memory_usage()` reports the current Python RSS, the on-disk model size,
  and the peak RSS of the CLI process tree sampled during calls
  (`PeakRssSampler`, default 40 ms) — not a fake resident model. `child_rss_bytes`
  is 0 between calls. `get_status().model_loaded` is only true while a call is
  in flight; `state` is `unavailable | idle | ready | busy`.
- **Safety**: `shell=False`; app id, command name and language codes are
  validated with strict regexes before becoming arguments; errors are wrapped
  in `EngineError` / `EngineUnavailableError` / `EngineTimeoutError`.

`EngineManager` (unchanged):

- Order `localtranslate` → `argos`; `"auto"` picks the first available engine.
- An explicit engine that is unavailable or unknown falls back to `"auto"` unless
  `strict=True`; `last_requested` / `last_resolved` / `last_fallback` expose what
  happened. Options `engine` override settings; `"auto"` in options falls back to
  `translation.engine` from settings.
- Serialises all engine calls with a manager-level lock; `list_engines()`
  tolerates a broken engine status; `status(name)` selects by name or uses the
  resolved/configured active engine; `unload_all()` unloads every engine.

## 8. Argos evaluation and why it is optional

Argos Translate is **not installed** in the project venv (`import argostranslate`
→ `ModuleNotFoundError`). The adapter in `src/fex/engines/argos.py` imports
`argostranslate` lazily and is only active when both the package and an en→fa
Argos package exist. It is unit-tested with a fake module; no real Argos
translation or benchmark was run on this machine.

Facts gathered at research time (2026-12-24, from PyPI / GitHub / argospm-index):

| Item | Value |
|---|---|
| `argostranslate` latest on PyPI | **1.11.0** (MIT or CC0-1.0, dual) |
| Requires | `ctranslate2>=4.0,<5`, `minisbd`, `packaging`, `sacremoses`, `sentencepiece`, `spacy`, `stanza==1.10.1` |
| Transitive weight | `stanza` requires `torch>=1.3.0`; PyPI `torch` 2.16.0 Linux x86_64 wheel is **547.2 MB** and declares CUDA/nvidia packages on Linux; `ctranslate2` 4.9.4 wheel ≈ 28.8 MB; `spacy` wheel ≈ 7–8 MB. Installing the extra pulls a multi-GB ML stack. |
| en→fa Argos model | `translate-en_fa-1_5.argosmodel` (package version 1.5, argos version 1.5), **124,013,736 bytes (124.01 MB / 118.27 MiB)**; package index lists no license field |
| Model size vs LocalTranslate | ≈ **5.7× larger** (124.0 MB vs 21.6 MB) |
| Runtime model residency | In-process Python model (no per-call process spawn); loads on first use |

Options considered:

| Option | Decision |
|---|---|
| **A. Make Argos the primary engine** | Rejected: requires installing a multi-GB Python ML stack, model is ~5.7× larger, not installed here, and LocalTranslate is already installed and works offline with its official CLI. No local evidence of better en→fa quality (Argos not benchmarked). |
| **B. Keep Argos as optional fallback (chosen)** | Adapter exists; manager prefers `localtranslate` and can fall back to `argos` on auto or when an unavailable explicit engine is requested. Only active if the user opts in (`pip install 'fex-translator[argos]'` + an en→fa package). Unit-tested with a fake `argostranslate`. |
| **C. Bundle Argos (or LocalTranslate) into Fex** | Rejected for now: adds hundreds of MB to multi-GB with licenses to manage; LocalTranslate's Flatpak handles its own installation/updates; the optional Argos extra covers a fallback if a user wants one. |
| **D. Remote/cloud MT** (Argos API/LibreTranslate or similar) | Rejected: violates the offline/no-cloud-AI rule. |

No Argos quality or latency claim is made in this document. Upstream Firefox
model evaluations mention Argos as one of the baseline systems, but those
numbers were not collected for this report.

## 9. Benchmarks (measured)

### 9.1 Methodology

- Script: `scripts/bench_engine.py` (real engine calls; no simulation). Full
  machine-readable results: [`docs/engine_benchmark.json`](engine_benchmark.json);
  generated table: [`docs/engine_benchmark_table.md`](engine_benchmark_table.md).
- **Data**: 50 representative single-line segments — dialogue (1–10),
  fantasy/narrative (11–20), technical/UI (21–30), numbers/dates (31–35), inline
  placeholders/markup (36–45), long sentences (46–50); 2,871 characters total,
  mean 57.4 chars/segment. Batches use the first 1 / 10 / 50 segments. Short
  text is `Hello, world!`.
- **Each measurement uses a fresh `LocalTranslateEngine`** (probe/initialize
  outside the timed region) so per-call peak RSS is attributable to that call.
  One unrecorded warm-up call precedes the short-text and batch measurements so
  the model is in the page cache; each measured call still spawns a new CLI
  process and reloads the model.
- **Wall time** is `time.perf_counter()` around the engine call only.
- **CPU seconds** and **process-tree peak RSS** are sampled every 20 ms with
  `psutil` over the CLI descendants of the benchmark process (or root + tree for
  the standalone `--version` startup measurement). CPU is approximate for
  sub-20 ms helper processes; long-lived `bwrap`/`localtranslate` processes are
  captured. Why not `time`/`RUSAGE_CHILDREN`? Measured: `/usr/bin/time -v` on the
  same command reports the **direct flatpak launcher only**: 0.05 s CPU and
  ~20 MB max RSS while the real work (≈0.5 s CPU, ≈200 MB RSS) happens in
  descendants. The adapter's own `PeakRssSampler` (40 ms, root + descendants) is
  recorded alongside the 20 ms benchmark sampler as a cross-check.
- Batch sizes are measured in **interleaved rounds** (1, 10, 50, 1, 10, 50, …)
  to reduce bias from drifting system load. Startup/probe/short runs are
  sequential.
- **Loaded machine**: load average 3.80 → 5.34 during the reported run; other
  desktop apps and teammate builds were active. Treat differences under ~10–15%
  as noise and compare medians.
- Thread limits for all runs except the sweep: `cpu_threads=2` via taskset
  `0,1` and `--env` OMP/OPENBLAS/MKL=2.

### 9.2 Startup and latency

| Measurement | Runs | Min ms | Median ms | Mean ms | Max ms | Median CPU s | Median CPU % | Peak RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Probe (`is_available`: flatpak info + show-location + model stat) | 3 | 53.1 | **55.4** | 55.6 | 58.3 | – | – | – |
| CLI startup (`flatpak run … --version`, no translation) | 3 | 1,213.6 | **1,217.8** | 1,230.0 | 1,258.6 | 0.060 | 4.9 | 20.0 |
| Short text (`Hello, world!`, one call) | 5 | 1,701.0 | **1,752.2** | 1,743.1 | 1,798.0 | 0.530 | 30.0 | 204.5 |

- **Derived model-load + inference overhead per short call: ≈534.4 ms**
  (short-text median − CLI-startup median). Interpretation: every call pays
  roughly 1.2 s of Flatpak/bubblewrap/Qt/registry startup on this machine, plus
  ~0.5 s to load the model and translate a short sentence. There is no warm
  resident model to amortize it.
- The startup `--version` path still constructs the translation bridge (and
  reads the registry) before parsing `--version`; its ~20 MB RSS shows the
  ~200 MB model footprint is not loaded on that path.
- Short-text output: `سلام، دنیا!`.

### 9.3 Batch throughput (one CLI call per batch)

| Segments in one call | Runs | Median wall ms | Median per-segment ms | Median segments/s | Median chars/s | Median CPU s | Median CPU % | Peak RSS (MB) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 5 | 1,645.7 | 1,645.7 | 0.61 | 25.5 | 0.500 | 30.5 | 209.1 |
| 10 | 5 | 1,725.9 | 172.6 | 5.79 | 260.7 | 0.560 | 31.7 | 206.2 |
| 50 | 5 | 2,206.4 | 44.1 | 22.66 | 1,301.2 | 1.000 | 44.7 | 208.2 |

- Batch lengths validated on every run: 1→1, 10→10, 50→50 (and the separate
  mapping check, §9.6, matched 10/10 numbers to their own lines).
- Fixed startup dominates small batches: 10 segments cost only ~80 ms more than
  1 segment in the median; 50 segments cost ~560 ms more than 1 segment. Per
  segment cost drops from 1,645.7 ms (batch of 1) to 44.1 ms (batch of 50).
- CPU is roughly 0.5–1.0 s per call (31–45% of wall); the rest is waiting on
  Flatpak/bubblewrap/disk startup, not multi-threaded inference.
- Peak RSS ≈ 206–209 MB for every batch size: the tiny model + marian-lite
  runtime, not proportional to the number of segments.

### 9.4 CPU thread sweep (10-segment batch)

| CPU threads | Runs | Median wall ms | Median per-segment ms | Median CPU s | Median CPU % | Peak RSS (MB) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 2 | 1,646.0 | 164.6 | 0.575 | 35.0 | 202.4 |
| 2 | 2 | 1,677.2 | 167.7 | 0.550 | 32.8 | 209.2 |
| 4 | 2 | 1,665.7 | 166.6 | 0.575 | 34.5 | 194.7 |

- Differences are within run noise (±30 ms); the tiny model on a 10-segment
  batch does not benefit measurably from more than 1 thread. The default 2
  threads honours the product's CPU-limit rule without a measurable penalty, and
  CPU usage stays around 0.55 s per call. `taskset` affinity and the
  `--env=OMP_NUM_THREADS/OPENBLAS_NUM_THREADS/MKL_NUM_THREADS` propagation were
  verified independently (§6).
- Longer/bigger batches or `base`-size models could scale differently; not
  measured here (only the installed `tiny` model is evaluated).

### 9.5 Pipeline-default batching (`TranslationOptions.batch_size = 4`)

The pipeline calls `engine.translate_batch()` per batch of up to `batch_size`
(default 4; `effective_batch_size` may reduce it to 1 when free RAM is below the
warning threshold — it did not on this run). Emulating that for 50 segments:

| Mode | Segments | CLI calls | Wall ms | Per-segment ms | CPU s | CPU % | Peak RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| One engine batch | 50 | 1 | 2,206.4 | 44.1 | 1.000 | 44.7 | 208.2 |
| Pipeline chunks of 4 | 50 | **13** | **21,721.7** | **434.4** | 6.900 | 31.8 | 210.0 |

**9.84× slower wall time (9.85× per segment)** for the same 50 segments, because
each of the 13 CLI calls pays ~1.2 s Flatpak startup plus model load. The engine
itself accepts up to 500 lines / 60,000 characters per call (one process per
chunk). **Recommendation to the Lead (not changed here; `pipeline/` is outside
this task's write scope):** raise the effective batch size for LocalTranslate
(e.g. use `options.batch_size` defaults around 32–64, or pass the whole document
batch when it fits 500 lines / 60k chars), keeping the low-memory fallback for
small RAM. A default of 16 would turn the 50-segment case into 4 CLI calls; only
the 1-call (2.21 s) and 13-call (21.72 s) cases were measured, but each avoided
call saves ~1.2 s of startup plus model load.

### 9.6 Correctness checks (real translations)

- **Batch mapping: PASS — 10/10.** Ten lines `The reference number is 100.` …
  `… 109.` were translated in one batch; each output position contained its own
  number (e.g. `شماره مرجع 100 است.` … `شماره مرجع 109 است.`), so no lines were
  shifted or dropped.
- **Engine-level placeholder survival: 8/8 markers** on the short samples:

| Source | Output | Missing |
|---|---|---|
| `Click [[FEX_0]] now.` | `اکنون کلیک کنید [[FEX_0]].` | — |
| `Press {{FEX_0}} to continue.` | `فشار {{FEX_0}} برای ادامه.` | — |
| `Press ⟦FEX_0⟧ to continue.` | `برای ادامه فشار ⟦FEX_0⟧ فشار دهید.` | — |
| `Use {player_name} to enter the castle.` | `برای ورود به قلعه از {player_name} استفاده کنید.` | — |
| `Set %s to 5 and $var to 7.` | `تنظیم %s به 5 و $var به 7.` | — |
| `Visit https://example.com/docs now.` | `در حال حاضر به https://example.com/docs مراجعه کنید.` | — |
| Run `print(1)` in the terminal. | اجرا `print(1)` در ترمینال. | — |

  This is the raw model on short sentences; see §6 for the observed token drop
  in a longer sentence. The pipeline's alternate-style retry and
  split-around-placeholder fallback exist for exactly that case.
- **Representative outputs** (one real batch call):

| Category | Source | Output |
|---|---|---|
| dialogue | `"Good morning," she said. "Are you ready?"` | `"صبح بخیر،" او گفت. "آماده ای؟"` |
| fantasy | `The ancient dragon guarded the golden sword beneath the mountain.` | `اژدهای باستانی شمشیر طلایی را در زیر کوه محافظت می کرد.` |
| technical | `Enable the cache to reduce repeated model startup cost.` | `به کش ها رو قادر می سازد تا هزینه های مکرر مدل راه اندازی را کاهش دهد.` |
| placeholders | `Click [[FEX_0]] to save version 2.4.1 on 2026-06-07.` | `برای ذخیره نسخه 2.4.1 در سال 2026-06-07 کلیک کنید.` |

  The technical sentence shows the quality limit of the `tiny` model (awkward
  phrasing, colloquial “رو”); the placeholder was dropped in that longer
  sentence while the numbers/date survived. Dialogue and simple narrative read
  naturally. This is raw engine output — Persian normalization, rewriting and
  quality scoring are separate pipeline stages.

### 9.7 Pipeline-level spot check (not part of `scripts/bench_engine.py`)

To check how the engine behaves under the real `TranslationPipeline`, the 50
segments were joined with newlines and translated through
`TranslationPipeline(EngineManager())` with `rewrite=False`, `quality_check=False`,
`cache=False` (the rewrite module was still landing in `fex.language.style` at
research time; this isolated segmentation/protection/engine calls). Engine calls
were counted by wrapping `EngineManager.translate` / `translate_batch`:

| Case | `batch_size` | Batch calls | Extra single `translate` calls | Wall s | Warnings |
|---|---:|---:|---:|---:|---:|
| 50 segments incl. 10 placeholder/markup segments | 4 | 13 | (included in the 54.44 s wall) | 54.44 | ≥2 (listing truncated) |
| 50 segments incl. 10 placeholder/markup segments | 50 | 1 (1.95 s) | **20** (29.46 s total, ~1.45–1.56 s each) | **31.82** | 5 |
| 35 segments without placeholders | 50 | 1 (1.79 s) | 1 (1.54 s) | 3.61 | 0 |

- The 50-segment batch itself took **1.95 s**; the extra ~29.5 s in the
  `batch_size=50` run came from the pipeline's **placeholder protection retries**
  (alternate token styles + split-around fallback each call `engine.translate`
  per segment, and every such call is a fresh CLI process at ~1.5 s). Warnings
  named segments 36, 37, 39, 43 (plus one placeholder-damage warning) — the
  placeholder-heavy part of the dataset, which is intentionally stressed (10 of
  50 segments contain `[[FEX_n]]`, `{{FEX_n}}`, `⟦FEX_n⟧`, `{player_name}`, `%s`,
  `$var`, backticks or URLs).
- A realistic document with fewer inline tokens pays far less; the 35-segment
  no-placeholder case was **3.61 s** end-to-end. Still, game strings/UI text
  with many tokens will multiply CLI startups through the fallback path.
- With `batch_size=4` the 50-segment placeholder-heavy case took **54.44 s**
  (13 batch calls plus the same per-segment fallbacks).

**Recommendation to the Lead:** in addition to raising the batch size (§9.5),
review the placeholder-retry strategy for a per-call-process engine — e.g. batch
alternate-token-style retries, reduce retry rounds, or prefer token styles that
survive the model (`[[...]]` survived short sentences; `{{...}}` and `⟦...⟧`
also survived in the short tests). No pipeline files were changed here
(`pipeline/` is Lead-owned).

Separately, `tests/test_pipeline_integration.py` currently fails five tests
because `from fex.language.style import PersianRewriter` raises `ImportError`
(the rewriter is not yet exported by the language subsystem at research time).
That is unrelated to the engine: with rewrite/quality disabled,
`TranslationPipeline(EngineManager()).translate("Hello, how are you?")` returned
`سلام، حالتون چطوره؟` with `engine=localtranslate` in 2,091 ms — the manager API
works with the pipeline.

## 10. Limitations and caveats

1. **No resident model.** Every `translate()` / `translate_batch()` call spawns
   `flatpak → bwrap → localtranslate`, loads the model, translates, and exits.
   Measured cost per call on this machine: ~1.2 s CLI startup + ~0.5 s model
   load/inference for short text (≈1.75 s total). Batching in the pipeline is
   therefore critical (§9.5); per-segment retries are expensive (§9.7).
2. **No token metric.** The engine layer has no tokenizer/token accounting; it
   exposes characters, segments and sampled CPU/RSS only. Dashboard token usage
   must show `N/A` (as the architecture requires).
3. **Model quality is `tiny`-tier.** Upstream FLORES-200+ BLEU 23.69 / COMET-22
   0.8462; local samples show acceptable dialogue/simple narrative but awkward
   technical/domain phrasing. Post-processing and the quality checker matter.
4. **Raw placeholder handling is not guaranteed.** Short sentences preserved all
   8/8 tested markers, but a bracket token was dropped in a longer sentence and
   an extra bracket appeared in one exploratory case. The engine reports what the
   CLI returned; the pipeline must protect/retry/fallback (it does).
5. **CLI stdout errors with exit 0.** Empty input, missing pair and some model
   failures are reported as text on stdout with exit code 0. The adapter matches
   known patterns and validates line counts, but a future LocalTranslate version
   changing the wording could evade the patterns (the line-count/empty-output
   checks and non-zero exit paths still apply). `--json` is not available in
   0.6.0, so plain text is parsed.
6. **LocalTranslate dependency.** Fex needs Flatpak and the
   `dev.ters.LocalTranslate` app installed (2.7 GB installed, all languages). If
   it is absent, the engine is unavailable and Argos (if installed) or a clear
   `EngineUnavailableError` is the result. Fex does not bundle the app/models.
7. **Model probe assumptions.** The probe checks the known layout
   `files/share/localtranslate/models/firefox/{model,lex,vocab}.enfa.*` plus
   `registry.json`. A future app layout change could make the probe report
   unavailable (the “cannot inspect” branch stays permissive, but a readable
   directory with renamed files would not). Re-verify when upgrading Flatpak.
8. **Timeout is generous and fatal to the call.** `20 s + 0.1 s/line +
   chars/500 s` up to 600 s; on timeout the process group is SIGKILLed and partial
   output is discarded. No retry is attempted at engine level (the pipeline can
   retry or surface the error).
9. **Batch mapping fallback can be expensive.** If the CLI ever returns the wrong
   number of lines for a chunk, the adapter retries line by line (one CLI call
   per line). This was never triggered in real runs (50/50 lines mapped, 10/10
   numbers aligned), but a pathological input would be slow rather than wrong.
10. **Sampled CPU/RSS are approximate.** 20 ms polling can miss sub-20 ms helper
    processes; CPU seconds are the sum of per-process max observed CPU across the
    tree. Peak RSS is the max summed RSS of alive processes (not RSS at the same
    instant as CPU). Cross-check on the same calls: the adapter's 40 ms sampler
    and the 20 ms benchmark sampler agreed on average within ~4% (individual
    calls up to ~13%). `GNU time` / `RUSAGE_CHILDREN` under-report because they
    see only the flatpak launcher.
11. **Thread scaling was measured only for the tiny model on 10 segments.**
    1/2/4 threads were indistinguishable within noise; do not generalize to
    `base`/`base-memory` models or much larger batches.
12. **Argos was not exercised against a real installation.** The adapter is
    validated with a fake module; its real latency/RSS/quality and the Argos
    model package's license are unverified. The optional extra pulls a multi-GB
    ML stack (torch/stanza/spacy/ctranslate2) in addition to the 124 MB model.
13. **Upstream 0.7.0 not installed/tested.** Installed app is 0.6.0; upstream
    master adds `--json` and targets 0.7.0/runtime 6.11. The adapter stays on
    plain text for compatibility; re-run the integration tests after an app
    upgrade.
14. **No local BLEU/COMET, no long-book/throughput-at-scale benchmark.** The
    engine benchmark covers 1/10/50-segment calls and the pipeline-style
    4-segment chunking; document-scale throughput and end-to-end pipeline timings
    belong to the Lead's performance benchmark (which can reuse the engine JSON).
15. **Machine load / noise.** The reported run had load average 3.8–5.3 and
    earlier runs had ~5–9; wall-clock values vary by ~±10–20% across repeats.
    Medians are reported; raw samples are in the JSON. Rerun on an idle machine
    for final release numbers.
16. **Licensing caveats.** Model bundle license is MPL-2.0 per the bundled
    `LICENSE` and upstream repo metadata; training-data licenses were not
    audited. This document is not legal advice.
17. **The Flatpak app's own embedded dependencies** (kotki/marian-lite/intgemm/
    sentencepiece/etc.) are licensed separately under the app's bundle; Fex
    invokes the CLI as a separate program. If Fex packaging ever copies or
    links any of these, re-evaluate.

## 11. Tests and bugs fixed

`tests/test_engines.py` — **66 tests**: 60 unit tests (mocked `subprocess`, fake
`argostranslate`) + 6 real integration tests marked `@pytest.mark.integration`.
On the development machine: `.venv/bin/python -m pytest tests/test_engines.py -q`
→ **66 passed in 13.4 s** (the integration tests skip automatically when
LocalTranslate is not installed; the engine probe is checked before each
integration fixture). Verified without Flatpak on `PATH`:
`PATH=/nonexistent .venv/bin/python -m pytest tests/test_engines.py -q` →
**60 passed, 6 skipped in 1.7 s**, so the suite stays green on a machine where
LocalTranslate is absent.

Coverage summary:

- **Probe/availability**: complete install, missing Flatpak, app not installed,
  missing model files, incomplete model files, missing registry, uninspectable
  layout stays permissive, TTL/force caching, Flatpak timeout, invalid
  app-id/command/language values.
- **Command/CPU**: taskset CPU list and thread counts, `OMP/OPENBLAS/MKL/NUMEXPR`
  env, `--env` flags, affinity fallback, taskset absent/disabled, missing
  Flatpak error.
- **CLI invocation**: success/call accounting, blank/whitespace/non-string
  inputs, stdout error pattern with exit 0, `usage:` pattern, non-zero exit
  diagnostics truncated and source text never leaked, multi-line/blank/CRLF
  preservation, dict options, batch lengths with blank/multi-line/non-string
  segments, wrong-line-count fallback per line, wrapped single-line salvage,
  empty-output failure, old-Flatpak `--env` retry remembered across calls,
  unrelated error no retry, timeout kill + reaped process, `start_new_session`,
  **timeout kills grandchildren** (real subprocess regression test).
- **Status/memory**: busy state and memory during a call, peak/RSS/model fields,
  `unload()` → idle, translation after unload.
- **Argos**: not installed, missing en→fa package, listing error, translate +
  batch + memory + unload with a fake module, error wrapping, initialize
  unavailable.
- **Manager**: default registration/order, auto preference, skip unavailable,
  explicit fallback + `last_fallback`, strict errors, no-engine message,
  options/settings routing (mapping, dotted getter, nested attribute), batch
  length mismatch, empty batch, status selection, `unload_all`, concurrent-call
  serialisation, `list_engines` with a broken status.
- **Integration (real CLI)**: representative samples (dialogue, fantasy,
  technical, numbers/dates/placeholders), batch mapping with blanks/multi-line
  segments and CRLF, real status/version/model/memory figures, real unknown-pair
  CLI error, missing-model pair reported unavailable, manager auto-resolution to
  LocalTranslate.

Real bugs found in the pre-existing engine code and fixed:

1. **Old-Flatpak `--env` retry was only effective once.** `_execute` set a
   `_retried_without_env` flag but still rebuilt later commands **with**
   `--env`, and the guard prevented a second retry — so on a Flatpak version
   that rejects `--env`, the second and later translations would fail. Fixed by
   disabling env flags for the lifetime of the engine instance
   (`_env_flags_supported`) after the first `Unknown option` detection.
   Regression tests: `test_old_flatpak_env_flag_retry_is_remembered`,
   `test_unrelated_error_does_not_trigger_env_retry`.
2. **Timeout/interrupt left descendants running.** Only the direct child was
   killed. With `flatpak → bwrap → localtranslate`, a grandchild model process
   could keep running after a timeout (reproduced deterministically with a
   parent/grandchild script: the grandchild was alive after `_spawn` raised
   `EngineTimeoutError`). Fixed with `start_new_session=True` +
   `os.killpg(..., SIGKILL)` plus abort/reap on timeout and `BaseException`
   (KeyboardInterrupt/SystemExit). Regression test:
   `test_timeout_kills_grandchildren`.
3. **Probe claimed availability when the model was missing/incomplete.** If the
   app was installed and the model directory existed but en→fa files or
   `registry.json` were absent, the probe returned `available=True` with an
   empty error, so the manager would pick a broken engine instead of falling
   back. Now that case is `available=False` with an explanatory error; a layout
   that cannot be inspected stays permissive (CLI remains the source of truth).
   Tests: missing/incomplete/registry cases above.
4. **Small accuracy/UX fixes**: the model-size detail now uses decimal MB
   (21.6 MB) to match the reported model size and docs; the Argos license string
   now says “MIT or CC0-1.0 (dual)” and notes that the model package's terms are
   not declared in the Argos index; `src/fex/engines/__init__.py` was added
   (exports `TranslationEngine`, `LocalTranslateEngine`, `ArgosEngine`,
   `EngineManager`, `DEFAULT_ENGINE_ORDER`, `PeakRssSampler`,
   `resolve_options`, `clean_error_text`, `current_rss_bytes`).

`base.py` and `manager.py` were reviewed and left unchanged; the manager API
consumed by the pipeline is stable.

## 12. Reproduction

```bash
cd /path/to/FexTranslator

# Engine tests (unit + real integration; integration skips if app absent)
.venv/bin/python -m pytest tests/test_engines.py -q
.venv/bin/python -m pytest tests/test_engines.py -m integration -q
.venv/bin/python -m pytest tests/test_engines.py -m "not integration" -q

# Real CLI smoke test
flatpak info dev.ters.LocalTranslate
flatpak run --command=localtranslate dev.ters.LocalTranslate --version
printf 'Hello, world!' | flatpak run --command=localtranslate dev.ters.LocalTranslate --from en --to fa

# Benchmark (defaults: 5 short runs, 5 interleaved batch rounds, thread sweep 1/2/4,
# pipeline batch_size=4 run; ~82 s on the development machine)
.venv/bin/python scripts/bench_engine.py
# optional: faster / no files
.venv/bin/python scripts/bench_engine.py --runs-batch 3 --runs-short 3 --skip-pipeline-batching --json "" --table ""

# Model identity / license evidence
LOC="$(flatpak info --show-location dev.ters.LocalTranslate)"
sha256sum "$LOC/files/share/localtranslate/models/firefox/model.enfa.intgemm.alphas.bin"
head -1  "$LOC/files/share/localtranslate/models/firefox/LICENSE"
```

Generated artifacts:

- [`docs/engine_benchmark.json`](engine_benchmark.json) — full measurements,
  raw samples, environment, engine/model metadata, notes.
- [`docs/engine_benchmark_table.md`](engine_benchmark_table.md) — the readable
  Markdown table rendered by the script.

## 13. Open items / recommendations for the Lead

1. **Tune the pipeline batch size for LocalTranslate** (§9.5): current
   `batch_size=4` → 13 CLI calls / 21.72 s for 50 segments vs 1 call / 2.21 s.
   Raise the effective default (e.g. 32–64) or pass larger batches when the
   segment count fits the engine's 500-line/60k-char limit; keep the low-memory
   fallback. This is the single biggest end-to-end speed win available without
   changing the engine.
2. **Review placeholder-retry cost** (§9.7): in the placeholder-heavy 50-segment
   spot check the pipeline issued 20 extra per-segment `translate` calls
   (29.46 s). Batch the alternate-style retries / reduce retry rounds / prefer
   surviving token styles where possible; game strings and UI text will feel
   this cost most.
3. **Rerun `scripts/bench_engine.py` on an idle machine** for final release
   numbers and copy them into `docs/PERFORMANCE.md` (Lead-owned). The current
   JSON is real but was taken at load average ~4–5 with concurrent work.
4. **Re-run integration tests after LocalTranslate 0.7.0 is installed**
   (upstream master targets 0.7.0; the CLI flags used here are expected to
   remain, `--json` is new).
5. **Optional Argos real-install validation** if the fallback is to be advertised
   as "tested": install `fex-translator[argos]` + `translate-en_fa`, measure
   latency/RSS and check the model package's license. Until then, document it as
   optional/untested-on-this-machine.
6. **End-to-end quality evaluation** on representative user text (dialogue,
   game strings with placeholders, technical docs) with the full pipeline; the
   raw engine's tiny model drops bracket tokens in longer sentences and produces
   awkward technical phrasing, so pipeline post-processing/quality checks deserve
   attention. Also unblock `PersianRewriter` (current
   `tests/test_pipeline_integration.py` ImportError is in the language subsystem,
   not the engine).
7. **Keep the engine's model-probe layout assumptions in mind** when updating
   the Flatpak app; the probe and tests encode the 0.6.0 layout.
8. **Legal review before bundling** anything from the Flatpak app/models; Fex
   currently only invokes the separately installed GPL app and does not
   redistribute the MPL-2.0 models.

## 14. Sources

External sources fetched during research (2026-12-24 UTC); they may change:

- [terslang/LocalTranslate](https://github.com/terslang/LocalTranslate) — source,
  README, license; files reviewed:
  [main.cpp](https://github.com/terslang/LocalTranslate/blob/main/main.cpp),
  [translation_bridge.cpp](https://github.com/terslang/LocalTranslate/blob/main/translation_bridge.cpp),
  [localtranslate.1](https://github.com/terslang/LocalTranslate/blob/main/localtranslate.1),
  [process-firefox-translations-models.py](https://github.com/terslang/LocalTranslate/blob/main/scripts/process-firefox-translations-models.py).
- [Flathub manifest `dev.ters.LocalTranslate`](https://github.com/flathub/dev.ters.LocalTranslate/blob/master/dev.ters.LocalTranslate.yml)
  — runtime, build modules, model bundle source
  (`terslang/LocalTranslate` release `firefox-models.tar.xz`).
- [mozilla/firefox-translations-models](https://github.com/mozilla/firefox-translations-models)
  — README (archived; models on GCS), repo license metadata `MPL-2.0`
  ([GitHub API](https://api.github.com/repos/mozilla/firefox-translations-models)).
- [Mozilla model registry `models.json`](https://storage.googleapis.com/moz-fx-translations-data--303e-prod-translations-data/db/models.json)
  — `en-fa` tiny model entry, hash, sizes, FLORES-200+ metrics (generated
  2026-12-23T00:51:24Z at fetch time).
- [mozilla/translations](https://github.com/mozilla/translations) — successor
  project, license metadata `MPL-2.0`
  ([GitHub API](https://api.github.com/repos/mozilla/translations)).
- [argostranslate on PyPI](https://pypi.org/project/argostranslate/) —
  version, dependencies, dual MIT/CC0 license.
- [argospm-index](https://github.com/argosopentech/argospm-index) /
  [index.json](https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json)
  — `translate-en_fa` package metadata (version 1.5, link, no license field).
- [`translate-en_fa-1_5.argosmodel`](https://argos-net.com/v1/translate-en_fa-1_5.argosmodel)
  — HTTP HEAD reported `content-length: 124013736`.
- [argosopentech/argos-translate](https://github.com/argosopentech/argos-translate)
  — project README/license.

Installed-machine evidence (reproducible on this host):

- `/var/lib/flatpak/app/dev.ters.LocalTranslate/x86_64/stable/ff8ef587…/metadata`
- `files/share/licenses/dev.ters.LocalTranslate/LocalTranslate/LICENSE` (GPL-3.0)
- `files/share/localtranslate/models/firefox/LICENSE` (MPL-2.0), `registry.json`,
  and the three `enfa` model files (sizes/SHA-256 in §5.1)
- `flatpak info dev.ters.LocalTranslate`, `flatpak info --show-location …`
