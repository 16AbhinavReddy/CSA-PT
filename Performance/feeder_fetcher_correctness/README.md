# Feeder–Fetcher concurrent correctness (protocol as published)

Both scripts test the Feeder–Fetcher hand-off **exactly as described in the paper (Algorithm 3)
and implemented** (`producer/producer.py`, `renderer/renderer.py`): one shared-memory buffer per
tile (G = R×C buffers), a 1-bit toggle f = pass mod 2 written after all tiles of a pass, and a
Fetcher that polls f every 5 ms and paints by reading the buffers in place. Nothing in the
protocol is changed. Run from `D:/CSA-PT`; results go to `runs/`.

| Script | Kind of evidence | Output |
|---|---|---|
| `ff_model_check.py` | **Proof** (within the model): explores every interleaving of Feeder and Fetcher steps for G = 1–3 tiles | guarantees P1–P5 with 0 violations; which inconsistencies are reachable and their bound; shortest example traces |
| `ff_concurrency_stress.py` | **Measurement** on real processes and shared memory: byte-level verification of every painted tile, race probability predicted vs observed, sweep over grid × streams × rate | correctness counters (must be 0), overlap / inconsistent-paint / torn-tile / missed-toggle rates, timing distributions, buffers and memory per grid |

```bash
cd /d/CSA-PT
python Performance/feeder_fetcher_correctness/ff_model_check.py                      # seconds
python Performance/feeder_fetcher_correctness/ff_concurrency_stress.py --suite quick  # ~1 min
python Performance/feeder_fetcher_correctness/ff_concurrency_stress.py --suite stress # 40 runs x 30 s
python Performance/feeder_fetcher_correctness/ff_concurrency_stress.py --suite sweep  # grid x streams x rate, 20 s each
```
Run the stress suites with nothing else heavy on the machine (they measure timing).

## What is proven (model check), for the protocol as published
- **P1 publication order**: when the Fetcher sees the toggle change, all tiles already hold the
  published pass (x86-TSO: the Feeder only stores, the Fetcher only loads, so TSO = SC here).
- **P2 no regression**: a tile is never shown older than in an earlier paint.
- **P3 no cross-tile / cross-camera mixing**: one buffer per tile.
- **P4 bounded inconsistency**: within one paint, max pass − min pass ≤ k, where k is the number
  of Feeder passes whose write phase overlaps the paint. So k = 0 ⇒ the painted grid is exactly
  one published pass; k = 1 ⇒ at worst two adjacent passes.
- **P5 toggle semantics**: a publication is missed only after an even number (≥ 2) of passes
  since the last observation (ABA) and is fixed at the next flip; displayed state lags by at most
  about two Feeder periods plus poll and paint time.

Reachable by design (no mutual exclusion, 1-bit toggle): torn tiles and mixed grids, **only when a
write phase overlaps a paint**, and missed intermediate publications. The model check's counts of
these are numbers of reachable interleavings, not frequencies; frequencies come from the stress test.

## Probability model (measured by the stress test)
A Feeder pass = pre-write work A (frame reads, backend wait), write phase W, publish. The Fetcher
detects the publish after D (poll ≤ 5 ms + event-loop latency) and paints for R. A race needs the
paint to still be running when the next write phase starts:

  P(race per paint) = P(D + R > A)

`race_pred_pct` computes this from the measured distributions of D, R and A; `overlap_obs_pct` is
the measured share of paints overlapped by a write phase; `inconsistent_paint_pct` and
`torn_tile_pct` are what actually happened. In the producer, A includes reading and converting all
visible tiles (≈ 1 ms per tile) and, while tracking, the backend round trip (tens to hundreds of
ms), so A is normally much larger than D + R. `--phase early` is an adversarial ordering (writes
right after the previous publish) to show the bound still holds when races do occur.

## Buffers vs grid vs streams
Buffers = G = R×C, one per visible tile, independent of the number of streams N (the swapper only
changes which camera writes into a tile). Bytes per buffer = 3·(H/R)·(W/C) (the paper's S), total
≈ 3·H·W for every grid. The sweep varies R (1–8) and N (G, 2G, 44, 64, with window swaps every
2 s and placeholders when N mod G ≠ 0) and reports buffers, memory and the correctness counters.

## Limits
The harness Feeder writes a byte pattern instead of video and the Fetcher reads the tiles instead
of drawing them with Qt; per-tile write overhead, pre-write work, poll period and event-loop
latency are parameters (defaults in `--help`) chosen from the producer's structure. The real Qt
paint time can be measured separately and passed as `--paint-extra-ms`.
