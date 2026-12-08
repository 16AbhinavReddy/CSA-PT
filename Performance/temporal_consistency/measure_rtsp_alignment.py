"""
Cross-camera temporal alignment on LIVE RTSP inputs, per sync policy and per network / frame-rate
scenario. Answers the reviewer's request to define and measure capture-time alignment.

What it does, for every (scenario x policy):
  1. Serves a 3x3 grid of live RTSP streams in real time (MediaMTX, wall-clock paced) from the
     project's recorded feeds, optionally through the per-camera network simulator (latency,
     jitter, drift, spikes, stalls, loss) and with per-camera frame rates.
  2. Runs the real client reader (readers/rtsp_reader.py + sync/policies.py) exactly as the
     producer does: begin_cycle() once per pass, then read_frame() for every tile.
  3. Logs, for every pass and tile, the capture time of the frame on screen, whether it is new,
     and a content hash; then computes the metrics below.

Ground truth: tiles i, i+3 and i+6 are MIRRORS of the same source (identical RTP stream, so the
same frame has the same true capture time) but reach the client over DIFFERENT network profiles.
If two mirrors show identical pixels in the same pass, they are aligned - independently of any
timestamp. This validates the capture-timestamp definition itself.

Definitions (also written to the report):
  capture time  t_cap: wall-clock capture time of a frame, from the RTCP Sender Report mapping
                (NTP, RTP) of its stream: t_cap = NTP_SR + (RTP - RTP_SR) / clock_rate.
                Falls back to arrival time if a stream sends no SR (fraction reported).
  capture spread (per pass): max(t_cap) - min(t_cap) over the visible tiles = temporal
                discrepancy of what the operator / tracker sees at that instant.
  tolerance     tau = one frame interval of the slowest camera (1 / min fps). Unsynchronised
                cameras sample at different phases, so ~tau is the floor even when aligned.
  late tile     a tile whose t_cap is more than tau older than the pass median.
  age           display time - t_cap (end-to-end delay of the frame on screen).

Usage (from D:/CSA-PT, client env):
  python Performance/temporal_consistency/measure_rtsp_alignment.py                 # full run
  python Performance/temporal_consistency/measure_rtsp_alignment.py --quick         # 20 s each
  python Performance/temporal_consistency/measure_rtsp_alignment.py --scenarios ideal_30 delay_ladder_30 --policies latest playout -d 90
  python Performance/temporal_consistency/measure_rtsp_alignment.py --list
Output: Performance/temporal_consistency/runs/rtsp_<timestamp>/ (report.md, summary.csv,
per_camera.csv, raw/<scenario>__<policy>.csv, setup.json)
"""

import argparse
import csv
import json
import platform
import socket
import statistics
import subprocess
import sys
import time
import zlib
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                      # D:/CSA-PT
SERVER = ROOT / "RTSPServer"
sys.path[:0] = [str(ROOT), str(SERVER)]

from rtsp_server import load_config, stream_urls, require_tool   # noqa: E402
from readers.rtsp_reader import RTSPReader                        # noqa: E402

GRID_ROWS, GRID_COLS = 3, 3
N = GRID_ROWS * GRID_COLS
GROUPS = 3                                   # tiles i, i+3, i+6 mirror source group i % 3
TILE_W, TILE_H = 640, 336                    # producer tile size for 3x3 on 1920x1080

# --------------------------------------------------------------------------------------------
# Scenarios: network profile per tile (None = direct, no simulator) and fps per source group
# --------------------------------------------------------------------------------------------
BASE_PROFILES = json.loads((SERVER / "streamconfig_feeds.json").read_text(encoding="utf-8"))["network_sim"]["profiles"]
MIXED = ["lan", "wifi", "4g", "wifi_busy", "congested", "far_site", "cellular_weak", "flaky", "satellite"]


def _jitter(j):
    return {f"j{j}": {"latency_ms": 100, "jitter_ms": j, "wander_ms": j / 2, "wander_period_s": 8}}


SCENARIOS = {
    "ideal_30":            dict(net=[None] * N, fps=[30, 30, 30],
                                desc="no network impairment, all cameras 30 fps"),
    "ideal_mixedfps":      dict(net=[None] * N, fps=[15, 25, 30],
                                desc="no network impairment, heterogeneous 15/25/30 fps"),
    "delay_ladder_30":     dict(net=[None] + [f"d{k * 50}" for k in range(1, N)], fps=[30, 30, 30],
                                profiles={f"d{k * 50}": {"latency_ms": k * 50} for k in range(1, N)},
                                desc="static per-camera delay 0,50,...,400 ms, no jitter, 30 fps"),
    **{f"jitter{j}_30": dict(net=[f"j{j}"] * N, fps=[30, 30, 30], profiles=_jitter(j),
                              desc=f"all cameras 100 ms delay with {j} ms jitter (+{j // 2} ms drift), 30 fps")
       for j in (10, 30, 60, 120)},
    "mixed_profiles_30":   dict(net=MIXED, fps=[30, 30, 30],
                                desc="per-camera profiles lan..satellite (delay, jitter, spikes, stalls, loss), 30 fps"),
    "mixed_profiles_mixedfps": dict(net=MIXED, fps=[15, 25, 30],
                                desc="per-camera profiles lan..satellite and heterogeneous 15/25/30 fps"),
}
POLICIES = ["latest", "smooth", "playout"]


# --------------------------------------------------------------------------------------------
# Inputs: short fixed-GOP clips per frame rate (cached), served as-is by MediaMTX
# --------------------------------------------------------------------------------------------
def make_clip(src, fps, seconds, cache):
    dst = cache / f"{src.stem}_{fps}fps_{seconds}s.mp4"
    if dst.exists() and dst.stat().st_size > 0:
        return dst
    print(f"[prep] {dst.name}")
    subprocess.run([require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(src), "-t", str(seconds), "-map", "0:v:0", "-vf", f"fps={fps}",
                    "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high", "-pix_fmt", "yuv420p",
                    "-bf", "0", "-g", str(fps), "-keyint_min", str(fps), "-sc_threshold", "0",
                    "-x264-params", "repeat-headers=1", "-an", str(dst)], check=True)
    return dst


def scenario_config(name, sc, clips, path):
    base = json.loads((SERVER / "streamconfig_feeds.json").read_text(encoding="utf-8"))
    group_src = [clips[(g, sc["fps"][g])] for g in range(GROUPS)]
    base["video"].update({"sources": [str(group_src[i % GROUPS]) for i in range(N)], "prepare": False})
    base["streams"]["sources_start_index"] = 0
    ns = base["network_sim"]
    ns["profiles"] = {**BASE_PROFILES, **sc.get("profiles", {})}
    ns["streams"] = {f"cam{i}": p for i, p in enumerate(sc["net"]) if p}
    ns["enabled"] = False                    # switched on with --netsim when any tile is impaired
    ns["seed"] = 42
    path.write_text(json.dumps(base, indent=2), encoding="utf-8")
    return path


# --------------------------------------------------------------------------------------------
# Server control (the project's own launcher)
# --------------------------------------------------------------------------------------------
def port_open(port=8554):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def server_stop():
    subprocess.run([sys.executable, "rtsp_server.py", "--stop"], cwd=SERVER, capture_output=True, text=True)


def server_start(cfg_path, netsim):
    server_stop()
    if port_open():
        sys.exit("[error] port 8554 is used by another RTSP server; stop it first")
    args = [sys.executable, "rtsp_server.py", "--config", str(cfg_path), "--detach"] + (["--netsim"] if netsim else [])
    r = subprocess.run(args, cwd=SERVER, capture_output=True, text=True)
    t0 = time.time()
    while not port_open():
        if time.time() - t0 > 30:
            sys.exit(f"[error] RTSP server did not start:\n{r.stdout}\n{r.stderr}")
        time.sleep(0.2)


# --------------------------------------------------------------------------------------------
# One measurement
# --------------------------------------------------------------------------------------------
def pct(a, p):
    if not a:
        return float("nan")
    a = sorted(a)
    return a[min(len(a) - 1, max(0, int(round(p / 100 * (len(a) - 1)))))]


def mean(a):
    return statistics.fmean(a) if a else float("nan")


def run_one(name, sc, policy, urls, duration, warmup, rtsp_opts, raw_path):
    opts = {"sync_policy": policy, **rtsp_opts}
    r = RTSPReader({"rtsp_urls": urls[:N], "grid_rows": GRID_ROWS, "grid_cols": GRID_COLS, "rtsp": opts}, TILE_W, TILE_H)
    fps_tile = [sc["fps"][i % GROUPS] for i in range(N)]
    last_shown = [0] * N
    last_hash = [None] * N
    states_seen = [set() for _ in range(N)]
    reconnects = [0] * N
    prev_state = [None] * N
    rows = []
    delays = []                               # playout shared delay / smooth per-camera delay samples
    t_start = time.time()
    t_meas = t_start + warmup
    passes = 0
    try:
        while time.time() < t_meas + duration:
            r.begin_cycle()
            new = [False] * N
            for i in range(N):
                arr = r.read_frame(i)
                t = r.tiles[i]
                if t.shown > last_shown[i]:
                    last_shown[i] = t.shown
                    new[i] = True
                    last_hash[i] = zlib.crc32(np.ascontiguousarray(arr[::4, ::4]).data)
            t_disp = time.time()
            if t_disp < t_meas:
                continue
            passes += 1
            if policy == "playout":
                delays.append(r.policy.delay)
            elif policy == "smooth":
                delays.append(mean([t.session.jb_delay for t in r.tiles]))
            for i in range(N):
                t = r.tiles[i]
                st = t.session.state
                if prev_state[i] == "playing" and st != "playing":
                    reconnects[i] += 1
                prev_state[i] = st
                states_seen[i].add(st)
                inf = r.frame_info(i)
                cap = arr_ = None
                fallback = 0
                if inf:
                    cap = inf["capture"]
                    if cap is None:
                        cap, fallback = inf["arrival"], 1
                    arr_ = inf["arrival"]
                rows.append((passes, round(t_disp, 6), i, int(new[i]), cap, arr_, fallback,
                             last_hash[i] if inf else None, st))
        stats = r.stats()
        sess = [(t.session.lat_mean, t.session.lat_dev, t.session.frame_interval) for t in r.tiles]
    finally:
        r.close()

    with raw_path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pass", "t_display", "tile", "new", "t_capture", "t_arrival", "capture_is_arrival", "hash", "state"])
        w.writerows(rows)
    return analyse(name, sc, policy, rows, passes, duration, fps_tile, stats, sess, delays, reconnects)


# --------------------------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------------------------
def analyse(name, sc, policy, rows, passes, duration, fps_tile, stats, sess, delays, reconnects):
    tau = 1.0 / min(sc["fps"])
    by_pass = {}
    for row in rows:
        by_pass.setdefault(row[0], []).append(row)

    spreads, late_tiles, mirror_match, mirror_frames = [], [0] * N, [], []
    ages = [[] for _ in range(N)]
    per_new = [[] for _ in range(N)]          # (t_display, t_capture) of new frames
    fallback_new = [0, 0]
    complete = 0
    for p, rs in by_pass.items():
        caps = {row[2]: row[4] for row in rs if row[4] is not None}
        for row in rs:
            if row[4] is not None:
                ages[row[2]].append(row[1] - row[4])
            if row[3] and row[4] is not None:
                per_new[row[2]].append((row[1], row[4]))
                fallback_new[0] += row[6]
                fallback_new[1] += 1
        if len(caps) < N:
            continue
        complete += 1
        vals = list(caps.values())
        spreads.append(max(vals) - min(vals))
        med = statistics.median(vals)
        for i, c in caps.items():
            if c < med - tau - 1e-3:
                late_tiles[i] += 1
        hashes = {row[2]: row[7] for row in rs}
        for g in range(GROUPS):
            tiles = [i for i in range(g, N, GROUPS)]
            for a in range(len(tiles)):
                for b in range(a + 1, len(tiles)):
                    ta, tb = tiles[a], tiles[b]
                    mirror_match.append(hashes[ta] is not None and hashes[ta] == hashes[tb])
                    mirror_frames.append(abs(caps[ta] - caps[tb]) * sc["fps"][g])

    fresh, jumps, stutter, freezes = [], 0, [], []
    for i in range(N):
        pts = per_new[i]
        fresh.append(len(pts) / duration)
        iv = 1.0 / fps_tile[i]
        for (d0, c0), (d1, c1) in zip(pts, pts[1:]):
            if c1 - c0 > 2.5 * iv:
                jumps += 1
            stutter.append(abs((d1 - c1) - (d0 - c0)))
            freezes.append(d1 - d0)
    all_ages = [a for x in ages for a in x]
    delivered = [fresh[i] * (1.0 / fps_tile[i]) for i in range(N)]
    received = sum(s["received"] for s in stats)
    shown = sum(s["shown"] for s in stats)
    summary = {
        "scenario": name, "policy": policy, "description": sc["desc"],
        "fps_per_group": "/".join(map(str, sc["fps"])), "tolerance_ms": round(tau * 1000, 1),
        "duration_s": duration, "passes": passes, "passes_per_s": round(passes / duration, 2),
        "complete_passes": complete,
        "spread_mean_ms": round(mean(spreads) * 1000, 1), "spread_p50_ms": round(pct(spreads, 50) * 1000, 1),
        "spread_p95_ms": round(pct(spreads, 95) * 1000, 1), "spread_p99_ms": round(pct(spreads, 99) * 1000, 1),
        "spread_max_ms": round(max(spreads) * 1000, 1) if spreads else float("nan"),
        "within_tol_pct": round(100 * mean([s <= tau + 1e-3 for s in spreads]), 1),
        "within_2tol_pct": round(100 * mean([s <= 2 * tau + 1e-3 for s in spreads]), 1),
        "late_tile_pct": round(100 * sum(late_tiles) / max(1, complete * N), 2),
        "mirror_content_match_pct": round(100 * mean(mirror_match), 1),
        "mirror_offset_frames_mean": round(mean(mirror_frames), 2),
        "mirror_offset_frames_p95": round(pct(mirror_frames, 95), 2),
        "age_mean_ms": round(mean(all_ages) * 1000, 1), "age_p95_ms": round(pct(all_ages, 95) * 1000, 1),
        "age_max_ms": round(max(all_ages) * 1000, 1) if all_ages else float("nan"),
        "fresh_fps_per_tile": round(mean(fresh), 2), "delivery_pct": round(100 * mean(delivered), 1),
        "jumps_per_tile_min": round(jumps / N / (duration / 60), 2),
        "stutter_p95_ms": round(pct(stutter, 95) * 1000, 1),
        "max_freeze_ms": round(max(freezes) * 1000, 1) if freezes else float("nan"),
        "superseded_pct": round(100 * (received - shown) / max(1, received), 1),
        "reconnects": sum(reconnects),
        "capture_from_arrival_pct": round(100 * fallback_new[0] / max(1, fallback_new[1]), 2),
        "buffer_delay_mean_ms": round(mean(delays) * 1000, 1) if delays else "",
        "buffer_delay_max_ms": round(max(delays) * 1000, 1) if delays else "",
    }
    per_cam = []
    for i in range(N):
        prof = sc["net"][i]
        cfg_lat = (({**BASE_PROFILES, **sc.get("profiles", {})}[prof].get("latency_ms", 0)) if prof else 0)
        lm, ld, fi = sess[i]
        per_cam.append({
            "scenario": name, "policy": policy, "tile": i, "group": i % GROUPS, "fps": fps_tile[i],
            "network_profile": prof or "direct", "configured_latency_ms": cfg_lat,
            "est_transit_mean_ms": round(lm * 1000, 1) if lm is not None else "",
            "est_transit_dev_ms": round(ld * 1000, 1) if lm is not None else "",
            "est_offset_vs_config_ms": round(lm * 1000 - cfg_lat, 1) if lm is not None else "",
            "est_frame_interval_ms": round(fi * 1000, 2) if fi else "",
            "fresh_fps": round(fresh[i], 2), "age_mean_ms": round(mean(ages[i]) * 1000, 1),
            "age_p95_ms": round(pct(ages[i], 95) * 1000, 1),
            "late_pct": round(100 * late_tiles[i] / max(1, complete), 2),
            "received": stats[i]["received"], "decoded": stats[i]["decoded"],
            "shown": stats[i]["shown"], "skipped": stats[i]["skipped"], "reconnects": reconnects[i],
        })
    return summary, per_cam


# --------------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------------
def write_report(out, summaries, per_cams, setup):
    def table(rows, cols, heads):
        lines = ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
        lines += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
        return "\n".join(lines)

    ro = setup["reader_options"]
    md = [f"# Cross-camera temporal alignment: live RTSP inputs\n",
          f"Run: {setup['started']}  |  host: {setup['host']}  |  {setup['duration_s']} s measured per run "
          f"after {setup['warmup_s']} s warm-up  |  grid {GRID_ROWS}x{GRID_COLS}\n",
          "## Inputs",
          "Live RTSP streams served in real time (MediaMTX, wall-clock paced, looping) from the project's "
          "recorded camera feeds, re-encoded per frame rate with a 1 s GOP and no B-frames. Optional "
          "per-camera network emulation (netsim proxy). Tiles i, i+3, i+6 carry the same source "
          "(mirrors) over different network paths: same frame = same true capture time.\n",
          "## Definitions",
          "- **Capture timestamp** t_cap: RTCP Sender Report mapping, t_cap = NTP_SR + (RTP - RTP_SR)/clock_rate "
          "(arrival time only if a stream sends no SR; share reported as `capture_from_arrival_pct`).",
          "- **Clock offset**: the emulated cameras share the server clock (offset 0 by construction). "
          "Transit d_c = arrival - t_cap is estimated online per camera (EWMA mean/dev); `est_offset_vs_config_ms` "
          "compares it with the configured network delay (residual = timestamping/processing error).",
          "- **Capture spread** (per pass): max t_cap - min t_cap over the 9 visible tiles.",
          "- **Tolerance** tau = one frame interval of the slowest camera (1/min fps).",
          "- **Late tile**: t_cap more than tau older than the pass median.",
          "- **Mirror content match**: mirrored tiles show bit-identical pixels in the same pass (timestamp-independent check).",
          "- **Age**: display time - t_cap.  **Jump**: consecutive shown frames more than 2.5 frame intervals apart.  "
          "**Superseded**: received frames never shown (replaced by newer ones).\n",
          "## Policies and late-frame handling",
          "- `latest`: per pass one arrival-time cut-off; each tile shows its newest frame that arrived before it. "
          "Late frames are simply superseded.",
          "- `smooth`: per-camera jitter buffer on the camera's own timeline (no cross-camera alignment).",
          f"- `playout`: shared playout clock T_k = now - D, D = clamp(max_c(mu_c + 2 sigma_c) + margin, "
          f"{ro.get('min_delay_ms', 50)} ms, {ro.get('max_delay_ms', 1500)} ms); each tile shows its newest frame with "
          "t_cap <= T_k. A frame later than its due time is shown at once (older ones are dropped, never out of order); "
          "a camera beyond D_max falls behind instead of delaying all.",
          "- All: damaged frames are not shown (tile holds its last clean frame until the next clean keyframe); "
          f"a stream silent for {ro.get('stall_timeout_s', 5)} s is reconnected and is not waited for meanwhile.\n",
          f"Reader options: `{json.dumps(ro)}`\n",
          "## Results: alignment",
          table(summaries, ["scenario", "policy", "fps_per_group", "tolerance_ms", "spread_mean_ms", "spread_p95_ms",
                            "spread_max_ms", "within_tol_pct", "within_2tol_pct", "late_tile_pct",
                            "mirror_content_match_pct", "mirror_offset_frames_p95"],
                ["scenario", "policy", "fps", "tau ms", "spread mean", "p95", "max", "% <= tau", "% <= 2tau",
                 "late tiles %", "mirror match %", "mirror |dframes| p95"]),
          "\n## Results: delay, throughput, smoothness",
          table(summaries, ["scenario", "policy", "age_mean_ms", "age_p95_ms", "buffer_delay_mean_ms", "fresh_fps_per_tile",
                            "delivery_pct", "jumps_per_tile_min", "stutter_p95_ms", "max_freeze_ms", "superseded_pct",
                            "reconnects", "passes_per_s", "capture_from_arrival_pct"],
                ["scenario", "policy", "age mean ms", "age p95", "buffer D ms", "new fps/tile", "delivered %",
                 "jumps/tile/min", "stutter p95 ms", "max freeze ms", "superseded %", "reconnects", "passes/s",
                 "t_cap from arrival %"]),
          "\n## Per camera: transit estimate vs configured delay (policy = playout)",
          table([c for c in per_cams if c["policy"] == "playout"],
                ["scenario", "tile", "fps", "network_profile", "configured_latency_ms", "est_transit_mean_ms",
                 "est_transit_dev_ms", "est_offset_vs_config_ms", "fresh_fps", "age_mean_ms", "late_pct"],
                ["scenario", "tile", "fps", "profile", "configured ms", "est transit ms", "dev ms",
                 "est - config ms", "new fps", "age ms", "late %"]),
          "\nRaw per-pass logs: `raw/`. Scenario definitions and versions: `setup.json`."]
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", nargs="+", default=list(SCENARIOS))
    ap.add_argument("--policies", nargs="+", default=POLICIES)
    ap.add_argument("-d", "--duration", type=float, default=60, help="measured seconds per run")
    ap.add_argument("--warmup", type=float, default=10, help="seconds before measuring (connect, delay estimate)")
    ap.add_argument("--quick", action="store_true", help="20 s per run, 8 s warm-up")
    ap.add_argument("--clip-seconds", type=int, default=180, help="length of the served clips (they loop)")
    ap.add_argument("--background-decoders", type=int, default=1)
    ap.add_argument("--gather-ms", type=float, default=40)
    ap.add_argument("--max-delay-ms", type=float, default=1500, help="playout D_max")
    ap.add_argument("--out", default=str(HERE / "runs"))
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list:
        for k, v in SCENARIOS.items():
            print(f"{k:<26} {v['desc']}")
        return
    if args.quick:
        args.duration, args.warmup = 20, 8
    bad = [s for s in args.scenarios if s not in SCENARIOS] + [p for p in args.policies if p not in POLICIES]
    if bad:
        sys.exit(f"unknown: {bad}  (see --list; policies: {POLICIES})")

    out = Path(args.out) / f"rtsp_{datetime.now():%Y%m%d_%H%M%S}"
    (out / "raw").mkdir(parents=True)
    cache = HERE / "clips"
    cache.mkdir(exist_ok=True)
    sources = sorted((SERVER / "videos" / "prepared").glob("*.mp4"))[:GROUPS]
    if len(sources) < GROUPS:
        sys.exit("[error] need prepared feeds in RTSPServer/videos/prepared (run rtsp_server.py --prepare-only "
                 "--config streamconfig_feeds.json)")
    fps_needed = sorted({f for s in args.scenarios for f in SCENARIOS[s]["fps"]})
    clips = {(g, f): make_clip(sources[g], f, args.clip_seconds, cache) for g in range(GROUPS) for f in fps_needed}

    rtsp_opts = {"background_decoders": args.background_decoders, "gather_ms": args.gather_ms,
                 "max_delay_ms": args.max_delay_ms, "min_delay_ms": 50, "decoder_threads": 1,
                 "max_wait_ms": 1000, "buffer_seconds": 3, "connect_timeout_s": 5, "stall_timeout_s": 5,
                 "reconnect_max_s": 5}
    setup = {"started": datetime.now().isoformat(timespec="seconds"), "host": platform.node(),
             "platform": platform.platform(), "python": sys.version.split()[0],
             "duration_s": args.duration, "warmup_s": args.warmup, "reader_options": rtsp_opts,
             "sources": [str(s) for s in sources], "scenarios": {k: SCENARIOS[k] for k in args.scenarios},
             "profiles": BASE_PROFILES}
    (out / "setup.json").write_text(json.dumps(setup, indent=2, default=str), encoding="utf-8")

    summaries, per_cams = [], []
    total = len(args.scenarios) * len(args.policies)
    k = 0
    try:
        for name in args.scenarios:
            sc = SCENARIOS[name]
            cfg_path = scenario_config(name, sc, clips, out / f"streamconfig_{name}.json")
            netsim = any(sc["net"])
            server_start(cfg_path, netsim)
            urls = stream_urls(load_config(str(cfg_path)))
            for policy in args.policies:
                k += 1
                print(f"[{k}/{total}] {name} / {policy}: {args.warmup:g}+{args.duration:g} s ...", flush=True)
                s, pc = run_one(name, sc, policy, urls, args.duration, args.warmup, rtsp_opts,
                                out / "raw" / f"{name}__{policy}.csv")
                summaries.append(s)
                per_cams.extend(pc)
                print(f"      spread mean {s['spread_mean_ms']} ms, p95 {s['spread_p95_ms']} ms, "
                      f"<=tau {s['within_tol_pct']}%, mirror match {s['mirror_content_match_pct']}%, "
                      f"age {s['age_mean_ms']} ms, new fps/tile {s['fresh_fps_per_tile']}", flush=True)
                for path, rows in (("summary.csv", summaries), ("per_camera.csv", per_cams)):
                    with (out / path).open("w", newline="") as f:
                        w = csv.DictWriter(f, fieldnames=list(rows[0]))
                        w.writeheader()
                        w.writerows(rows)
                write_report(out, summaries, per_cams, setup)
    finally:
        server_stop()
    print(f"\nreport: {out / 'report.md'}")


if __name__ == "__main__":
    main()
