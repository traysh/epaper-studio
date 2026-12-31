# v0.1.9 memory and quality checks

## Reproduction

```sh
old=$(mktemp -d)
git archive v0.1.8 | tar -x -C "$old"
python tools/benchmark_memory.py --against "$old"
rm -rf "$old"
```

Synthetic RGB input, Pillow 12.3.0, Linux isolated workers. VmHWM read after exec, avoiding the image-generator parent's inherited RSS high-water mark. No Home Assistant, real dithering wheel, Bluetooth, DBS or physical panel. Values are process peak RSS MiB (not additional RSS over HA). These are decoder+thumbnail measurements, not end-to-end HA RAM consumption.

| Input | v0.1.8 peak | v0.1.9 peak | v0.1.9 decoded | v0.1.9 additional over initial |
|---|---:|---:|---|---:|
| PNG 5000×5000 | 381.0 | 258.3 | 2400×2400 | 164.0 |
| JPEG 5000×5000 | 381.4 | 164.0 | 2400×2400 | 69.4 |
| JPEG 4032×3024 | 234.5 | 118.3 | 2016×1512 | 23.9 |
| JPEG 1200×900, 100 repeats | 107.4 | 111.5 | 1200×900 | 17.2 |

Last case: first new peak 110.9, last peak 111.5 (0.6 MiB high-water increase, not a leak measurement). Small JPEG thumbnail uses alpha compositing/encoding and may have a few MiB more transient overhead than the previous PNG path. Actual repeat resident-memory measurement and physical photo comparison are pending. Full 25 MP PNG/WebP decode and 1:1 crop can exceed the 50 MiB additional target. No guarantee of 10 MiB idle or 50 MiB full pipeline RSS without measurement on HA. Disk assets are content-addressed and not resident in metadata; migration initially loads the old inline Store. Disk staging and rollback backup take additional space. Unit tests cover dedup, corruption, atomic commit/rollback, bounded history, cancellation and repeated access.

## Quality

The known-good native Floyd–Steinberg result remains the reference. Baseline controls preserved; early downsampling can alter large inputs. Small source pixels are tested unchanged. Compare scores are approximate ΔE76 on aligned 2 px blurred RGB previews (plus separate linear-luminance MAE); no claim of ΔE00 instrument accuracy, no automatic physical quality ranking. The pinned real-wheel test suite is mandatory in CI; the offline development sandbox lacks that wheel. Physical quality improvements and Colour24 chart/relative/custom paths require actual hardware acceptance. Do not replace native baseline based on simulation alone.

## v0.2.1 browser-engine surrogate benchmark
Linux Node v22.16.0, isolated `node --test --test-name-pattern=... tests/test_epd_engine.mjs` using original compiled distribution and CanvasLike test double, synthetic 800×480 image, `/usr/bin/time -f 'RSS KiB %M elapsed %e seconds'`. Includes test runner, module initialization and PNG encoding; not incremental HA or actual Chromium RSS. One run each; different matching options for refinement so no causal attribution to local search alone.

| Pattern | Peak RSS KiB | elapsed s |
|---|---:|---:|
| `full 800x480 output` | 61296 | 1.04 |
| `Colour24 compiled engine: floydSteinberg` | 57636 | 0.96 |
| `Colour24 full resolution vector` (Lab + local search) | 102012 | 2.00 |

Measured render logs: six-colour 807 ms, 24 + refinement 1836 ms. Full browser/HA/physical latency and memory pending. Four-path metrics are sequential and exact-sized PNGs limited to 2 MiB each; PNG payload size displayed separately from RAM. Mixture chart is diagnostic only.

### v0.3.5 recipe layout (offline)
Synthetic 15 ingredient lines and 20 steps, repeated Portuguese text, DejaVu, 800×480, same process environment, cold process per run. Previous renderer: 8 pages; 0.320/0.454/0.304 s. New renderer: 6 pages; 0.362/0.252/0.450 s. Fewer pages, not evidence of faster per-page physical refresh. No real Atkinson assets or hardware available here. Timings added to managed session and experiment records; total includes recording the experiment but excludes final collection-session persistence and UI thumbnails. Callback boundary is approximate; upload+refresh includes BLE transport and firmware acknowledgment. Run actual HA measurements before further transport changes.

### Physical page change baseline (user report, v0.3.5)

Full ~39 s. Fast requested: 28.358 s total, connect 4.06 s, prepare 0.21 s, upload + refresh 24.023 s, callback transfer 1.764 s, after callback 22.259 s. The callback is not an optical sensor; the last phase also includes protocol completion. Fast improved total by ~27%, but was still impractical. v0.3.6 benchmark compares identical page transitions and records confirmed mode when available; named trials intentionally use uncompressed transport for header-only mode confirmation. No physical time improvement is established yet.

### Measured on user's device, v0.3.6 (2026-12-31)
| Mode | Total s | Transfer s | After transfer callback s |
|---|---:|---:|---:|
| full | 39 (approx.) | — | — |
| fast | 28.358 | 1.764 | 22.259 |
| faster_warm at 27 °C | 165.690 | 143.072 | 16.486 |
| full_quick at 27 °C | 180.046 | 143.145 | 28.002 |
The uncompressed named transport is a regression. v0.3.7 restores guarded compressed transport; no hardware measurement yet. Flash slots contain inflated frames and DISPLAY queues full refresh, so preload is not a proven speed improvement. User must measure separately.

## v0.3.8 — real v0.3.7 baseline (user, 2026-12-31)

| Mode | Total s | Connect s | Prepare s | Transfer callback s | After callback s |
|---|---:|---:|---:|---:|---:|
| full | 40.480 | 2.169 | 0.216 | 1.729 | 36.283 |
| faster_warm (27 °C, accepted) | 26.277 | 1.344 | 0.199 | 8.152 | 16.523 |

Prior fast: 28.358 s total, 1.764 s transfer callback, 22.259 s after callback.
The legacy callback boundaries do not isolate protocol negotiation, ACKs or physical refresh exactly. No hardware speed claim for v0.3.8. The direct named path waits for ACKs per chunk; the conventional library can use a PIPE window when available. Named-mode PIPE compatibility is not established, so do not simply swap protocols. New timing separates compression CPU, START ACK, data including ACKs, END ACK and refresh notification, plus payload bytes and estimated chunk count. END itself may include physical refresh. The optimizer tries a bounded set of zlib encodings with wbits=9 and retains the original when no smaller, with exact decompression verification. It cannot alter physical refresh duration. Old benchmark approvals are invalidated for Auto, but historical rows retained.

Synthetic benchmark (local Pillow/DejaVu fallback available in test environment, 20 ingredients and 40 steps, 800×480 native indices packed two per byte, no hardware): standard layout 9 pages, zlib wbits=9 baseline 65,040 bytes total, optimized 60,317 bytes (7.3% smaller), 0.398s total optimizer CPU/wall time; compact 7 pages, baseline 72,141 bytes, optimized 68,238 bytes (5.4% smaller), 0.301s total. Denser pages can increase total payload despite fewer refreshes. Neither test represents measured BLE or panel timings.
