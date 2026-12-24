# Fex Translator — Engine Benchmark (measured)

- Generated: `2026-12-24T00:48:26Z` (UTC)
- Benchmark duration: 82.2 s
- CPU: Intel(R) Core(TM) i5-6500 CPU @ 3.20GHz — 4 logical CPUs, CPU-only
- OS / kernel: Linux Mint 22.3 / 7.0.0-56-generic
- RAM: 7.4 GiB total, 2.1 GiB available at start
- Load average at start / end: [3.8, 5.0, 5.12] / [5.34, 5.19, 5.18]
- Python 3.12.3, psutil 7.2.2, Flatpak Flatpak 1.14.6
- Git: `984762b` (dirty=True)

## Engine and model

- Engine: `localtranslate` — LocalTranslate (Firefox models) v0.6.0
- License: GPL-3.0-only (LocalTranslate app); MPL-2.0 (Firefox translation models)
- Backend: `flatpak:dev.ters.LocalTranslate — localtranslate CLI`
- Model: Firefox Translations en→fa (intgemm alphas), 21.62 MB on disk
- Model directory: `/var/lib/flatpak/app/dev.ters.LocalTranslate/x86_64/stable/ff8ef5874f01677308f41ff804bb83107c1b180ccfe5c46ef56c7816872d7966/files/share/localtranslate/models/firefox`
- Installed app: version=0.6.0, license=GPL-3.0-only, ref=app/dev.ters.LocalTranslate/x86_64/stable, origin=flathub, installation=system, commit=ff8ef5874f01677308f41ff804bb83107c1b180ccfe5c46ef56c7816872d7966

| Model artifact | Size (bytes) | Size (MB) | SHA-256 |
|---|---:|---:|---|
| `LICENSE` | 16,725 | 0.02 | `1f256ecad192880510e84ad60474eab7589218784b9a50bc7ceee34c2b91f1d5` |
| `lex.50.50.enfa.s2t.bin` | 3,631,332 | 3.63 | `8542e7fb2bfa3a11b89f8392b8adb0dbbf863cd34569488b7c4535a91c3ae6b4` |
| `model.enfa.intgemm.alphas.bin` | 17,141,051 | 17.14 | `456ad3952bcc59d208c76baba4dcef340ee4239416bd760d6fec27f9a16228f8` |
| `registry.json` | 30,602 | 0.03 | `af45bce4c6840fd6ce1b94e7d2a8d79fbe47c08a7f597c361c29a33410f1b6c3` |
| `vocab.enfa.spm` | 843,133 | 0.84 | `6435d3d9d766159fe192ab90892540b438ad7adb7ab4ea4049f68d0b4cdea3bd` |

Model bundle license file: `/var/lib/flatpak/app/dev.ters.LocalTranslate/x86_64/stable/ff8ef5874f01677308f41ff804bb83107c1b180ccfe5c46ef56c7816872d7966/files/share/localtranslate/models/firefox/LICENSE` — first line: `Mozilla Public License Version 2.0`

## Startup and latency

| Measurement | Runs | Min ms | Median ms | Mean ms | Max ms | Median CPU s | Median CPU % | Peak RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Probe (availability check) | 3 | 53.1 | 55.4 | 55.6 | 58.3 | – | – | – |
| CLI startup (`--version`, no translation) | 3 | 1,213.6 | 1,217.8 | 1,230.0 | 1,258.6 | 0.060 | 4.9 | 20.0 |
| Short text (`Hello, world!`) | 5 | 1,701.0 | 1,752.2 | 1,743.1 | 1,798.0 | 0.530 | 30.0 | 204.5 |

Derived model-load + inference overhead per short call: **534.4 ms** (short-text median − CLI-startup median). Each call spawns a fresh process, so every call pays this cost.

Short-text output: `سلام، دنیا!`

## Batch throughput

| Segments in one call | Runs | Median wall ms | Median per-segment ms | Median segments/s | Median chars/s | Median CPU s | Median CPU % | Peak RSS (MB) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 5 | 1,645.7 | 1,645.7 | 0.61 | 25.5 | 0.500 | 30.5 | 209.1 |
| 10 | 5 | 1,725.9 | 172.6 | 5.79 | 260.7 | 0.560 | 31.7 | 206.2 |
| 50 | 5 | 2,206.4 | 44.1 | 22.66 | 1,301.2 | 1.000 | 44.7 | 208.2 |

Batch lengths validated: 1→True, 10→True, 50→True.

## Pipeline-default batching (`batch_size=4`)

| Mode | Segments | CLI calls | Wall ms | Per-segment ms | CPU s | CPU % | Peak RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| One batch call | 50 | 1 | 2,206.4 | 44.1 | 1.000 | 44.7 | 208.2 |
| Pipeline chunks of 4 | 50 | 13 | 21,721.7 | 434.4 | 6.900 | 31.8 | 210.0 |

50 segments sent as 13 calls of 4 segments (the current pipeline default batch_size=4). Each CLI call pays full startup and model-load cost.

## CPU thread sweep (10-segment batch)

| CPU threads | Runs | Median wall ms | Median per-segment ms | Median CPU s | Median CPU % | Peak RSS (MB) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 2 | 1,646.0 | 164.6 | 0.575 | 35.0 | 202.4 |
| 2 | 2 | 1,677.2 | 167.7 | 0.550 | 32.8 | 209.2 |
| 4 | 2 | 1,665.7 | 166.6 | 0.575 | 34.5 | 194.7 |

## Batch mapping check

**PASS** — 10/10 positions carried their own number.

| # | Source | Output | Matched |
|---:|---|---|---|
| 0 | The reference number is 100. | شماره مرجع 100 است. | yes |
| 1 | The reference number is 101. | شماره مرجع 101 است. | yes |
| 2 | The reference number is 102. | شماره مرجع 102 است. | yes |
| 3 | The reference number is 103. | شماره مرجع 103 است. | yes |
| 4 | The reference number is 104. | شماره مرجع 104 است. | yes |
| 5 | The reference number is 105. | شماره مرجع 105 است. | yes |
| 6 | The reference number is 106. | شماره مرجع 106 است. | yes |
| 7 | The reference number is 107. | شماره مرجع 107 است. | yes |
| 8 | The reference number is 108. | شماره مرجع 108 است. | yes |
| 9 | The reference number is 109. | شماره مرجع 109 است. | yes |

## Engine-level placeholder survival

**8/8** expected markers survived on short sentences (raw engine; pipeline protection is separate).

| Source | Output | Missing markers |
|---|---|---|
| Click [[FEX_0]] now. | اکنون کلیک کنید [[FEX_0]]. | — |
| Press {{FEX_0}} to continue. | فشار {{FEX_0}} برای ادامه. | — |
| Press ⟦FEX_0⟧ to continue. | برای ادامه فشار ⟦FEX_0⟧ فشار دهید. | — |
| Use {player_name} to enter the castle. | برای ورود به قلعه از {player_name} استفاده کنید. | — |
| Set %s to 5 and $var to 7. | تنظیم %s به 5 و $var به 7. | — |
| Visit https://example.com/docs now. | در حال حاضر به https://example.com/docs مراجعه کنید. | — |
| Run `print(1)` in the terminal. | اجرا `print(1)` در ترمینال. | — |

## Representative translations

| Category | Source | Output |
|---|---|---|
| dialogue | "Good morning," she said. "Are you ready?" | "صبح بخیر،" او گفت. "آماده ای؟" |
| fantasy | The ancient dragon guarded the golden sword beneath the mountain. | اژدهای باستانی شمشیر طلایی را در زیر کوه محافظت می کرد. |
| technical | Enable the cache to reduce repeated model startup cost. | به کش ها رو قادر می سازد تا هزینه های مکرر مدل راه اندازی را کاهش دهد. |
| placeholders | Click [[FEX_0]] to save version 2.4.1 on 2026-06-07. | برای ذخیره نسخه 2.4.1 در سال 2026-06-07 کلیک کنید. |

## Notes

- All numbers are measured on this machine in one sequential run; nothing is estimated or invented.
- LocalTranslate loads the model inside each short-lived CLI process, so every call pays CLI startup + model load; there is no warm resident model.
- CPU seconds and process-tree peak RSS come from a 20 ms psutil poller over the CLI descendants; CPU is approximate for very short-lived helper processes.
- GNU time / RUSAGE_CHILDREN only see the direct flatpak launcher (~20 MB RSS, ~0.1 s CPU) and are not used for the headline numbers.
- The short-text latency includes a preceding unrecorded warm-up call; batches were measured after that warm-up without per-batch warm-up.
- Batch sizes 1/10/50 are measured in interleaved rounds (1, 10, 50, 1, 10, 50, …) so drift in system load affects all sizes similarly.
- Thread limits are applied with taskset (selected CPUs) plus OMP_NUM_THREADS / OPENBLAS_NUM_THREADS / MKL_NUM_THREADS (host and Flatpak --env).
- Load average before/after is recorded because other work on the desktop can add noise; compare medians rather than single runs.
- The batch_mapping_check and placeholder_survival results are single runs used as correctness/quality evidence, not timing benchmarks.

