# Temporal-consistency measurements (reviewer response)

Three scripts, one per part of the reviewer's comment. None of them changes the application;
they run the project's own RTSP server, reader and sync policies, or reproduce the exact
Feeder–Fetcher protocol. Run from `D:/CSA-PT` with the client environment
(`/c/conda_envs/csa_pt/python.exe`). Results go to `runs/<kind>_<timestamp>/` with `report.md`
(tables ready for the paper), CSV summaries and raw logs.

| Reviewer point | Script | Key outputs |
|---|---|---|
| Cross-camera alignment: capture timestamps, clock offsets, tolerance, late frames, measured discrepancies; network delay and jitter; different frame rates; live RTSP inputs | `measure_rtsp_alignment.py` | capture spread (mean/p50/p95/p99/max), % passes within tolerance, late-tile %, mirror content match (timestamp-independent ground truth), age, delivered frames, jumps, stutter, freezes, transit estimate vs configured delay, buffer delay D, reconnects |
| "Recorded videos replayed in real time?" | `measure_file_replay.py` | replay speed (media s per wall s), UI FPS vs passes/s, frame-index alignment spread and drift with equal / mixed frame rates |
| Inter-process coordination, distinguished from alignment | `measure_feeder_fetcher.py` | hand-off latency, delivered %, aliased misses of the 1-bit toggle, torn tiles, incoherent grids, per Feeder rate and grid size |

## Run

```bash
cd /d/CSA-PT
PY=/c/conda_envs/csa_pt/python.exe
$PY Performance/temporal_consistency/measure_rtsp_alignment.py            # 9 scenarios x 3 policies, 60 s each (~40 min)
$PY Performance/temporal_consistency/measure_rtsp_alignment.py --quick    # 20 s each (~15 min)
$PY Performance/temporal_consistency/measure_rtsp_alignment.py --list     # scenario definitions
$PY Performance/temporal_consistency/measure_file_replay.py               # needs the clips made by the script above
$PY Performance/temporal_consistency/measure_feeder_fetcher.py
```

Close the CSA-PT client and any RTSP server you started first: the alignment script starts and
stops the project's RTSP server (port 8554) itself. For paper numbers, run each configuration
several times (e.g. `--out runs/trial1`, `trial2`, …) and report mean ± std across runs.

## Scenarios (`measure_rtsp_alignment.py`)
3×3 grid; tiles i, i+3, i+6 are mirrors of one source (same frames, same true capture times)
reaching the client over different network paths.

| Scenario | Network | Frame rates (source groups) |
|---|---|---|
| `ideal_30` | none | 30/30/30 |
| `ideal_mixedfps` | none | 15/25/30 |
| `delay_ladder_30` | static delay 0, 50, …, 400 ms per tile | 30/30/30 |
| `jitter10_30` … `jitter120_30` | 100 ms delay with 10/30/60/120 ms jitter (+ drift) on every tile | 30/30/30 |
| `mixed_profiles_30` | lan, wifi, 4g, wifi_busy, congested, far_site, cellular_weak, flaky, satellite | 30/30/30 |
| `mixed_profiles_mixedfps` | same | 15/25/30 |

Policies: `latest` (arrival-time cut-off), `smooth` (per-camera jitter buffer), `playout`
(shared capture-time clock).

## Definitions used in the reports
- **Capture timestamp**: t_cap = NTP_SR + (RTP − RTP_SR)/clock_rate from each stream's RTCP Sender
  Reports. Arrival time is used only when a stream sends no SR (`capture_from_arrival_pct`).
- **Clock offset**: emulated cameras share the server clock (offset 0). Transit = arrival − t_cap is
  estimated per camera; `est_offset_vs_config_ms` is its difference from the configured delay.
- **Capture spread**: per pass, max t_cap − min t_cap over the visible tiles.
- **Tolerance τ**: one frame interval of the slowest camera, 1/min(fps).
- **Late tile**: t_cap more than τ older than the pass median.
- **Mirror content match**: mirrored tiles bit-identical in the same pass.

## Notes
- The served clips are 180 s cuts of the first three prepared feeds, re-encoded per frame rate
  (1 s GOP, no B-frames) and cached in `clips/` on first use (a few minutes).
- The Feeder–Fetcher harness uses a stand-in payload instead of video; its `0` (unthrottled)
  rate is a stress test, not a realistic producer rate.
