# Fex Translator — Performance and Resource Use

All numbers below are **measured on the target-class development machine** on
2026-12-24. Nothing is estimated or invented. Raw data:

- [`docs/engine_benchmark_table.md`](engine_benchmark_table.md) and
  [`docs/engine_benchmark.json`](engine_benchmark.json) — engine-level benchmark
  (`scripts/bench_engine.py`).
- [`docs/app_benchmark.json`](app_benchmark.json) — full `FexService` pipeline
  benchmark (`scripts/bench_app.py`).

## Test machine

| Component | Value |
|---|---|
| CPU | Intel Core i5-6500 @ 3.20 GHz — 4 cores / 4 threads |
| RAM | 7.4 GiB total; 2.2 GiB available at start of the engine benchmark; swap 2 GiB |
| GPU | Intel HD Graphics 530 (not used for inference) |
| OS | Linux Mint 22.3, kernel 7.0.0-56-generic, X11 |
| Python | 3.12.3 |
| Engine | LocalTranslate Flatpak `dev.ters.LocalTranslate` 0.6.0 |
| Model | Firefox Translations en→fa (intgemm alphas), **21.62 MB** on disk |
| Load | High and variable (other desktop apps and build/test processes were active); treat medians as indicative, not a clean-room benchmark |

## Design targets vs measured

| Target | Target value | Measured | Status |
|---|---|---|---|
| GUI idle memory (real display, first minutes) | ≤ 250–300 MB | **134.9 MB RSS**, 11 threads; CPU samples 1.0/0.0/1.0/1.0 % | Meets |
| Translation extra memory (CLI service + engine) | ≤ ~1 GB | **233.9 MB combined peak** (27.9 MB Fex process + 206.0 MB engine child tree) | Meets |
| GUI + engine combined peak (offscreen, real engine) | ≤ ~1 GB | **297.1 MB combined peak** (99.7 MB GUI/offscreen + 197.4 MB engine child tree) | Meets |
| CPU threads | default 2, configurable | Default `cpu_threads=2`; taskset + OMP/OpenBLAS/MKL env; 1/2/4 sweep measured | Meets |
| Model copies | one at a time | Engine calls serialized; CLI process exits per call; no resident model | Meets |
| Background activity | no significant idle use | GUI idle CPU ~0–1 %; no model resident; optional Telegram transport only | Meets |

Notes:

- The CLI/GUI does **not** hold the model between calls. LocalTranslate's CLI
  process loads the model, translates a batch and exits, releasing its memory.
  That is why the "model loaded" indicator is honest about on-demand loading.
- The GUI idle figure was measured on the real `DISPLAY=:0.0` session at
  1300×662 (the available screen area) with the real FexService and history DB.
- The GUI+engine peak was measured offscreen with a background psutil sampler;
  the real-display window adds a compositor/GPU surface, so treat it as a
  lower-bound estimate for the combined footprint.
- Peak RSS sampling interval: 20 ms for engine descendants and GUI benchmark.

## Engine benchmark (LocalTranslate)

### Startup and latency

| Measurement | Runs | Min ms | Median ms | Mean ms | Max ms | Median CPU % | Peak RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Probe (availability) | 3 | 49.0 | 55.6 | 55.9 | 63.2 | – | – |
| CLI startup (`--version`) | 3 | 1,291.5 | 1,315.1 | 1,324.9 | 1,368.2 | 5.1 | 29.5 |
| Short text (`Hello, world!`) | 5 | 2,132.6 | 2,372.3 | 2,492.5 | 3,115.9 | 20.6 | 198.9 |

Derived model-load + inference overhead per short call: **~1,057 ms** (short
text median − CLI startup median). Every CLI call pays this startup cost, so
batching matters.

### Batch throughput (one call)

| Segments in one call | Runs | Median wall ms | Per-segment ms | Segments/s | Chars/s | CPU % | Peak RSS (MB) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 3 | 1,847.7 | 1,847.7 | 0.54 | 22.7 | 27.3 | 208.8 |
| 10 | 3 | 2,600.2 | 260.0 | 3.85 | 173.1 | 25.5 | 209.8 |
| 50 | 3 | 2,351.7 | 47.0 | 21.26 | 1,220.8 | 45.5 | 211.1 |

Batch mapping was validated 10/10; raw engine placeholder survival was 8/8
across token styles. These are correctness checks, not timing samples.

### CPU thread sweep (10 segments, one call)

| Threads | Median wall ms | Per-segment ms | Median CPU s | CPU % | Peak RSS (MB) |
|---:|---:|---:|---:|---:|---:|
| 1 | 1,731.3 | 173.2 | 0.575 | 33.2 | 206.4 |
| 2 | 1,681.7 | 168.2 | 0.560 | 33.3 | 191.8 |
| 4 | 1,655.0 | 165.6 | 0.570 | 34.5 | 207.4 |

The engine is dominated by per-call startup; thread count has only a small
effect on a 10-segment batch. The default of 2 threads keeps the machine
responsive while browsers/IDEs are open.

### Batch size decision

The original prototype default was 4 segments per engine call. The benchmark
showed that 50 segments as 13 calls of 4 took **27.3 s**, while 50 segments in
one call took **2.35 s** (≈11× faster; peak RSS about the same). The default
was therefore raised to **16 segments per call** (still a small batch; max
configurable 32). Low-memory conditions automatically reduce the effective
batch to `performance.low_memory_batch_size` (default 1).

### Application-path benchmark (`FexService` + pipeline, real engine)

| Metric | Measured |
|---|---:|
| CLI process idle before service init | 22.0 MB |
| CLI process after service init | 26.4 MB |
| Peak Fex process RSS | 27.9 MB |
| Peak engine child-tree RSS | 206.0 MB |
| Peak combined RSS | **233.9 MB** |
| Short translation wall (3 texts) | 2,598 / 2,316 / 2,497 ms; median **2,497 ms** |
| 50-segment text, default batch 16, 4 CLI calls | **9,872 ms** (5.06 seg/s, 302.9 chars/s) |
| Cache miss (single sentence) | 2,579 ms |
| Cache hit (same sentence) | **25 ms** (cache hit true) |

The 50-segment app-path result includes full pipeline work (protection,
normalization, rewriting, style analysis, quality assessment, persistence
overhead disabled in the benchmark) and 4 engine calls of 16/16/16/2 segments.
With one giant call the engine alone did 50 segments in 2.35 s, but the app keeps
bounded batches for memory safety and responsiveness.

### Model loading time

LocalTranslate's model loads inside the short-lived CLI process. The measured
CLI startup is ~1.3 s and a short translation is ~2.4 s, so the model-load +
inference overhead is ~1.0 s per call. The UI reports the engine as idle between
calls; there is no hidden resident process.

## GUI measurements

| Metric | Measured |
|---|---:|
| Window geometry on the real 1366×768 display | 1300×662 (fits screen) |
| Idle RSS after startup (real display) | **134.9 MB** |
| Idle CPU (4 one-second samples) | 1.0 / 0.0 / 1.0 / 1.0 % |
| Threads | 11 |
| Offscreen translation peak combined with engine | **297.1 MB** |
| Offscreen translation elapsed (single 26-word paragraph, under load) | 8.16 s |
| Pages | 8 (Translator, Style Analyzer, Quality Checker, Terminology, History, Dashboard, Settings, About) |

The GUI launches on `DISPLAY=:0.0` and also offscreen for automated tests. No
QtWebEngine is imported or bundled. Screenshots under `docs/screenshots/` use
`DemoService` fixtures for a populated layout; they are not performance data.

## Large-document behavior

- `tests/test_documents_jobs.py::test_large_synthetic_txt_is_memory_safe`
  exercises a 2,000-paragraph TXT job through the checkpoint/resume path with a
  deterministic fake translator.
- Documents are processed in ordered units in batches; each unit's translated
  string is held once and checkpoints store only translated units (not a second
  source copy). Checkpoints are written atomically (mode 0600) after batches.
- `docs/DOCUMENTS.md` documents pause/resume, partial export and checkpoint
  storage. Real-engine document throughput is governed by the batch size and
  LocalTranslate startup cost described above.

## Offline verification

- `tests/test_offline.py` includes a real LocalTranslate translation and real
  CLI translation inside `bwrap --unshare-net` (network namespace with no
  network), plus offline history/CLI/API checks. It passed in the full suite.
- Translation, normalization, terminology, style analysis, rewriting, quality
  checking, history, glossary, CLI, API and documents never use the network.
- Optional Telegram reporting is the only online feature; it is forced through
  the configured SOCKS5 proxy and queues locally when offline. No direct
  fallback exists (tested).

## How to reproduce

```bash
# Engine-level benchmark (~90 s, writes docs/engine_benchmark.json/table)
.venv/bin/python scripts/bench_engine.py

# Application-path benchmark (service + pipeline, disposable profile)
.venv/bin/python scripts/bench_app.py

# GUI idle memory (real display)
./run.sh &                 # then inspect with ps / System Monitor
# or measure programmatically with psutil (see docs/app_benchmark notes)

# Full verification
.venv/bin/python -m pytest -q
```

Because the machine is a shared desktop, load average and background apps can
shift individual timings. Medians and repeated runs are preferred over single
samples; the raw JSON records the load average and all samples.
