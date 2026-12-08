"""
Concurrent-correctness stress test and race-probability measurement for the Feeder-Fetcher
protocol AS PUBLISHED (Algorithm 3) and implemented: one shared buffer per tile (G = R x C
buffers), a 1-bit toggle f = pass mod 2 written after all tiles of a pass, a Fetcher that polls f
every 5 ms and then paints by reading the tile buffers in place. The protocol is not changed.

Two real processes run the protocol on real shared memory; a third process can add CPU load.
Every tile write carries (pass, camera) in its first and last bytes and fills the whole tile
with a byte derived from (pass, camera), so the Fetcher's reads detect ANY tearing anywhere in a
tile. Window swaps follow Algorithm 1 (p <- (p + G) mod N, placeholders when N mod G != 0).

The Feeder pass has the producer's structure: work before writing (frame reads / backend wait,
A), then the write phase (per tile: annotate + copy), then publish f. The Fetcher detects the
change after D (poll delay + event-loop latency) and paints for R. A race needs the paint to
overlap a write phase, i.e. roughly D + R > A. The script logs every interval and reports:

  correctness (must be 0)  out-of-bound inconsistencies, time regressions, cross-camera mixing
  race statistics          overlap rate, mixed-grid rate, torn-tile rate, missed toggles (ABA)
  probability model        P(D + R > A) predicted from the measured distributions vs observed
  sizing                   buffers = G, bytes per buffer, total memory, vs grid and streams N

Bound checked on every paint (from the model check, P4): every tile shows a state that existed
during the paint, i.e. its last write at some published pass q in [q0, q0 + k], where q0 is the
pass whose toggle triggered the paint and k the number of passes whose writes overlap the paint.

Usage (from D:/CSA-PT, any env with numpy):
  python Performance/feeder_fetcher_correctness/ff_concurrency_stress.py --suite quick
  python Performance/feeder_fetcher_correctness/ff_concurrency_stress.py --suite stress   # rates x phase x paint x load
  python Performance/feeder_fetcher_correctness/ff_concurrency_stress.py --suite sweep    # grid x streams x rate
  python Performance/feeder_fetcher_correctness/ff_concurrency_stress.py --grid 3 --streams 44 --rate 30 -d 60
Output: Performance/feeder_fetcher_correctness/runs/stress_<timestamp>/ (report.md, summary.csv)
"""

import argparse
import bisect
import csv
import itertools
import multiprocessing as mp
import os
import platform
import random
import statistics
import struct
import time
import uuid
from datetime import datetime
from multiprocessing import shared_memory
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
EXIT_FLAG, FRAME_IDX = 0, 12              # same offsets as core.constants
SCREEN_W, SCREEN_H, BOTTOM_BAR = 1920, 1080, 70
HDR = 16                                  # header/footer bytes: pass (u64), camera (i64)


def pattern(pass_id, cam):
    return (pass_id * 37 + (cam + 2) * 11 + 7) % 251


def busy(ms):
    if ms > 0:
        t = time.perf_counter() + ms / 1000
        while time.perf_counter() < t:
            pass


def window_cams(win, G, N):
    """Algorithm 1: window start p = (win * G) mod N; tiles beyond the camera list: placeholder (-1)."""
    p = (win * G) % N
    return [p + i if p + i < N else -1 for i in range(G)]


# ------------------------------------------------------------------------------------------
def feeder(tag, cfg, ready, q):
    G, size = cfg["G"], cfg["size"]
    ctrl = shared_memory.SharedMemory(name=f"{tag}_ctrl")
    shms = [shared_memory.SharedMemory(name=f"{tag}_{i}") for i in range(G)]
    bufs = [np.ndarray((size,), np.uint8, s.buf) for s in shms]
    rng = random.Random(1)
    T = 1.0 / cfg["rate"]
    ready.wait()
    t0 = time.perf_counter()
    log, seq, w_est = [], 0, G * cfg["tile_write_ms"] / 1000
    while time.perf_counter() - t0 < cfg["duration"]:
        seq += 1
        t_k = t0 + (seq - 1) * T
        win = int((time.perf_counter() - t0) / cfg["swap_every"]) if cfg["swap_every"] else 0
        cams = window_cams(win, G, cfg["N"])
        if cfg["phase"] == "late":                        # producer: reads/backend first, writes last
            a = max(cfg["min_prework_ms"] / 1000, T - w_est)
            if cfg["prework_jitter_ms"]:
                a = max(0.0, a - rng.uniform(0, cfg["prework_jitter_ms"]) / 1000)
            d = t_k + a - time.perf_counter()
            if d > 0:
                time.sleep(d)
        mask = 0
        t_ws = time.perf_counter()
        for i in range(G):
            if rng.random() > cfg["new_frame_prob"]:
                continue                                  # no new frame for this tile this pass
            mask |= 1 << i
            hdr = np.frombuffer(struct.pack("<qq", seq, cams[i]), np.uint8)
            b = bufs[i]
            b[:HDR] = hdr
            b[HDR:-HDR].fill(pattern(seq, cams[i]))
            b[-HDR:] = hdr
            busy(cfg["tile_write_ms"])                    # annotate / putText / resize stand-in
        t_we = time.perf_counter()
        w_est += 0.2 * ((t_we - t_ws) - w_est)
        t_tb = time.perf_counter()
        struct.pack_into("I", ctrl.buf, FRAME_IDX, seq & 1)       # the protocol's toggle
        t_ta = time.perf_counter()                                # toggle visible from [t_tb, t_ta]
        log.append((seq, t_ws, t_we, t_tb, t_ta, mask, win))
        if cfg["phase"] == "early":
            d = t_k + T - time.perf_counter()
            if d > 0:
                time.sleep(d)
    struct.pack_into("I", ctrl.buf, EXIT_FLAG, 1)
    q.put(("feeder", log))
    del bufs
    for s in shms:
        s.close()
    ctrl.close()


def fetcher(tag, cfg, ready, q):
    G, size = cfg["G"], cfg["size"]
    ctrl = shared_memory.SharedMemory(name=f"{tag}_ctrl")
    shms = [shared_memory.SharedMemory(name=f"{tag}_{i}") for i in range(G)]
    views = [np.ndarray((size,), np.uint8, s.buf) for s in shms]
    rng = random.Random(2)
    last_idx = struct.unpack_from("I", ctrl.buf, FRAME_IDX)[0]
    polls, paints = [], []
    per_tile_extra = cfg["paint_extra_ms"] / max(1, G)
    ready.set()
    while not struct.unpack_from("I", ctrl.buf, EXIT_FLAG)[0]:
        time.sleep(cfg["poll_ms"] / 1000)                         # renderer timer
        idx = struct.unpack_from("I", ctrl.buf, FRAME_IDX)[0]
        t_det = time.perf_counter()
        if idx == last_idx:
            polls.append(t_det)                                   # unchanged poll (for ABA analysis)
            continue
        last_idx = idx
        busy(rng.uniform(0, cfg["event_latency_ms"]))             # update() -> paintEvent latency
        t_ps = time.perf_counter()
        tiles = []
        for v in views:                                           # paintEvent reads every tile in place
            ts = time.perf_counter()
            h = struct.unpack("<qq", v[:HDR].tobytes())
            body = v[HDR:-HDR]
            mn, mx = int(body.min()), int(body.max())
            f = struct.unpack("<qq", v[-HDR:].tobytes())
            busy(per_tile_extra)
            tiles.append((h[0], h[1], f[0], f[1], mn, mx, ts, time.perf_counter()))
        t_pe = time.perf_counter()
        paints.append((idx, t_det, t_ps, t_pe, tiles))
    q.put(("fetcher", {"paints": paints, "polls": polls}))
    del views
    for s in shms:
        s.close()
    ctrl.close()


def load_proc(tag):
    ctrl = shared_memory.SharedMemory(name=f"{tag}_ctrl")
    x = 0
    while not struct.unpack_from("I", ctrl.buf, EXIT_FLAG)[0]:
        for _ in range(20000):
            x += 1
    ctrl.close()


# ------------------------------------------------------------------------------------------
def pct(a, p):
    a = sorted(a)
    return a[min(len(a) - 1, max(0, int(round(p / 100 * (len(a) - 1)))))] if a else float("nan")


def analyse(cfg, flog, fres):
    G, N = cfg["G"], cfg["N"]
    # passes[s] = (write start, write end, toggle written after, toggle visible by, mask, window)
    passes = {s: (ws, we, tb, ta, mask, win) for s, ws, we, tb, ta, mask, win in flog}
    seqs = sorted(passes)
    written = [[] for _ in range(G)]                  # per tile: passes that wrote it
    for s in seqs:
        for i in range(G):
            if passes[s][4] >> i & 1:
                written[i].append(s)
    w_starts = [passes[s][0] for s in seqs]
    t_tb = [passes[s][2] for s in seqs]
    t_ta = [passes[s][3] for s in seqs]

    def observed_pass(idx, t_det):
        """Pass whose toggle the Fetcher saw: newest pass with toggle value idx written before t_det."""
        j = bisect.bisect_right(t_tb, t_det)
        for s in reversed(seqs[max(0, j - 4):j]):
            if s & 1 == idx:
                return s
        return None

    def last_written(i, qq):
        k = bisect.bisect_right(written[i], qq)
        return written[i][k - 1] if k else 0

    def cam_of(i, s):
        return -1 if s == 0 else window_cams(passes[s][5], G, N)[i]

    stats = dict(paints=0, overlap=0, mixed=0, torn_tiles=0, tile_reads=0, bound_viol=0, regress=0,
                 cross_cam=0, torn_nonadjacent=0)
    D, R, A_list, DR_list, k_hist = [], [], [], [], {}
    prev = [0] * G
    painted = []
    for idx, t_det, t_ps, t_pe, tiles in fres["paints"]:
        q0 = observed_pass(idx, t_det)
        if q0 is None:
            continue
        painted.append((t_det, q0))
        stats["paints"] += 1
        pub0 = passes[q0][3]
        D.append(t_ps - pub0)
        R.append(t_pe - t_ps)
        DR_list.append(t_pe - pub0)
        if q0 + 1 in passes:
            A_list.append(passes[q0 + 1][0] - pub0)
        # passes whose write phase [ws, we] overlaps the paint [t_ps, t_pe]
        j = bisect.bisect_right(w_starts, t_pe)
        over = [s for s in seqs[max(0, j - 50):j] if passes[s][1] >= t_ps and passes[s][0] <= t_pe]
        k = len(over)
        k_hist[k] = k_hist.get(k, 0) + 1
        stats["overlap"] += k > 0
        # states that existed between detection and the end of the paint: the buffer state after
        # pass q0 up to the newest pass that had started writing before the paint ended
        newest = seqs[j - 1] if j else q0
        allowed = range(q0, max(q0, newest) + 1)
        shown, inconsistent = [], False
        for i, (hp, hc, fp, fc, mn, mx, _, _) in enumerate(tiles):
            stats["tile_reads"] += 1
            torn = (hp, hc) != (fp, fc) or mn != mx or (hp > 0 and mn != pattern(hp, hc))
            if torn:
                stats["torn_tiles"] += 1
                inconsistent = True
                involved = {hp, fp}
                for s in range(min(hp, fp) - 3, max(hp, fp) + 4):          # passes matching the bytes
                    if s > 0 and s in passes and passes[s][4] >> i & 1 and pattern(s, cam_of(i, s)) in (mn, mx):
                        involved.add(s)
                if max(involved) - min(involved) > 1:
                    stats["torn_nonadjacent"] += 1
                okset = {last_written(i, qq) for qq in allowed} | set(over)
                if not involved <= (okset | {0}):
                    stats["bound_viol"] += 1
                shown.append(None)
                continue
            if hp > 0 and hc != cam_of(i, hp):
                stats["cross_cam"] += 1
            if hp < prev[i]:
                stats["regress"] += 1
            prev[i] = max(prev[i], hp)
            if hp not in {last_written(i, qq) for qq in allowed} | set(over):
                stats["bound_viol"] += 1
            shown.append(hp)
        if not inconsistent:
            # coherent iff the painted grid equals the buffer state at one published pass
            if not any(all(shown[i] == last_written(i, qq) for i in range(G)) for qq in allowed):
                inconsistent = True
        stats["mixed"] += inconsistent

    # passes never painted, and ABA: unchanged polls although >= 2 passes were published since
    # the last painted pass (the toggle flipped back)
    never = 0
    for (_, a), (_, b) in zip(painted, painted[1:]):
        never += max(0, b - a - 1)
    aba = 0
    events = sorted([(t, 1, None) for t in fres["polls"]] + [(t, 0, q) for t, q in painted])
    last_q = 0
    for t, kind, qq in events:
        if kind == 0:
            last_q = qq
        else:
            n_pub = bisect.bisect_right(t_ta, t) - (seqs.index(last_q) + 1 if last_q in passes else 0)
            aba += n_pub >= 2

    # probability model: race iff D + R > A (paint still running when the next write phase starts)
    pred = float("nan")
    if A_list and DR_list:
        rs = random.Random(3)
        hits = sum(rs.choice(DR_list) > rs.choice(A_list) for _ in range(200000))
        pred = hits / 200000
    P = max(1, stats["paints"])
    dur = flog[-1][4] - flog[0][1] if flog else 1
    tile_bytes = cfg["size"]
    return {
        "grid": f"{cfg['R']}x{cfg['R']}", "streams_N": N, "buffers": G, "buffer_bytes": tile_bytes,
        "total_MB": round(G * tile_bytes / 2**20, 2), "phase": cfg["phase"], "rate_target": cfg["rate"],
        "rate_actual": round(len(flog) / dur, 1), "paint_extra_ms": cfg["paint_extra_ms"],
        "cpu_load_procs": cfg["load"], "passes": len(flog), "paints": stats["paints"],
        "A_mean_ms": round(statistics.fmean(A_list) * 1000, 2) if A_list else "",
        "A_min_ms": round(min(A_list) * 1000, 2) if A_list else "",
        "D_mean_ms": round(statistics.fmean(D) * 1000, 2) if D else "", "D_p99_ms": round(pct(D, 99) * 1000, 2),
        "R_mean_ms": round(statistics.fmean(R) * 1000, 2) if R else "", "R_p99_ms": round(pct(R, 99) * 1000, 2),
        "race_pred_pct": round(100 * pred, 3), "overlap_obs_pct": round(100 * stats["overlap"] / P, 3),
        "inconsistent_paint_pct": round(100 * stats["mixed"] / P, 3),
        "torn_tile_pct": round(100 * stats["torn_tiles"] / max(1, stats["tile_reads"]), 4),
        "never_painted_pct": round(100 * never / max(1, len(flog)), 3),
        "aba_polls": aba,
        "paints_by_k": json_dict(k_hist),
        "bound_violations": stats["bound_viol"], "torn_non_adjacent": stats["torn_nonadjacent"],
        "regressions": stats["regress"], "cross_camera": stats["cross_cam"],
    }


def json_dict(d):
    return ";".join(f"k{k}:{v}" for k, v in sorted(d.items()))


def run(cfg):
    R = cfg["R"]
    G = R * R
    tw, th = SCREEN_W // R, (SCREEN_H - BOTTOM_BAR) // R
    cfg = {**cfg, "G": G, "size": tw * th * 3}
    tag = f"ffs_{uuid.uuid4().hex[:8]}"
    ctrl = shared_memory.SharedMemory(name=f"{tag}_ctrl", create=True, size=128)
    ctrl.buf[:128] = bytes(128)
    shms = [shared_memory.SharedMemory(name=f"{tag}_{i}", create=True, size=cfg["size"]) for i in range(G)]
    for s in shms:
        s.buf[:] = bytes(cfg["size"])
    q, ready = mp.Queue(), mp.Event()
    procs = [mp.Process(target=load_proc, args=(tag,)) for _ in range(cfg["load"])]
    procs += [mp.Process(target=fetcher, args=(tag, cfg, ready, q)),
              mp.Process(target=feeder, args=(tag, cfg, ready, q))]
    for p in procs:
        p.start()
    got = dict(q.get(timeout=cfg["duration"] + 120) for _ in range(2))
    for p in procs:
        p.join()
    for s in shms:
        s.close()
        s.unlink()
    ctrl.close()
    ctrl.unlink()
    return analyse(cfg, got["feeder"], got["fetcher"])


SUITES = {
    "quick":  dict(R=[3], N=[44], rate=[15, 30], phase=["late"], paint_extra_ms=[0], load=[0], duration=10),
    "stress": dict(R=[3], N=[44], rate=[6, 15, 30, 60, 120], phase=["late", "early"], paint_extra_ms=[0, 10],
                   load=[0, -1], duration=30),
    "sweep":  dict(R=[1, 2, 3, 4, 5, 8], N=["G", "2G", 44, 64], rate=[15, 30], phase=["late"],
                   paint_extra_ms=[0], load=[0], duration=20),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", choices=list(SUITES))
    ap.add_argument("--grid", type=int, nargs="+", help="grid side R (G = R x R)")
    ap.add_argument("--streams", nargs="+", help="number of streams N (or G / 2G)")
    ap.add_argument("--rate", type=float, nargs="+", help="Feeder passes per second")
    ap.add_argument("--phase", nargs="+", choices=["late", "early"],
                    help="late = producer order (work, then write, then publish); early = adversarial "
                         "(write right after the previous publish)")
    ap.add_argument("--paint-extra-ms", type=float, nargs="+", help="extra paint time per paint (slow renderer)")
    ap.add_argument("--load", type=int, nargs="+", help="CPU-load processes (-1 = half the logical CPUs)")
    ap.add_argument("-d", "--duration", type=float)
    ap.add_argument("--tile-write-ms", type=float, default=0.3, help="per-tile annotate/copy overhead")
    ap.add_argument("--min-prework-ms", type=float, default=1.0,
                    help="per tile: frame read + convert before the write phase (x G)")
    ap.add_argument("--prework-jitter-ms", type=float, default=5.0)
    ap.add_argument("--poll-ms", type=float, default=5.0)
    ap.add_argument("--event-latency-ms", type=float, default=2.0)
    ap.add_argument("--swap-every", type=float, default=2.0, help="window swap period in s (0 = off)")
    ap.add_argument("--new-frame-prob", type=float, default=1.0, help="probability a tile is rewritten per pass")
    ap.add_argument("--out", default=str(HERE / "runs"))
    a = ap.parse_args()
    s = dict(SUITES[a.suite or "quick"])
    for k, v in (("R", a.grid), ("N", a.streams), ("rate", a.rate), ("phase", a.phase),
                 ("paint_extra_ms", a.paint_extra_ms), ("load", a.load)):
        if v:
            s[k] = v
    if a.duration:
        s["duration"] = a.duration
    half = max(1, (os.cpu_count() or 2) // 2)

    out = Path(a.out) / f"stress_{datetime.now():%Y%m%d_%H%M%S}"
    out.mkdir(parents=True)
    rows = []
    combos = []
    for R, N, rate, phase, pe, load in itertools.product(s["R"], s["N"], s["rate"], s["phase"],
                                                         s["paint_extra_ms"], s["load"]):
        G = R * R
        n = {"G": G, "2G": 2 * G}.get(str(N), None) or int(N)
        key = (R, n, rate, phase, pe, load)
        if key not in combos:
            combos.append(key)
    for i, (R, n, rate, phase, pe, load) in enumerate(combos, 1):
        cfg = dict(R=R, N=n, rate=float(rate), phase=phase, paint_extra_ms=float(pe),
                   load=half if load == -1 else int(load), duration=s["duration"],
                   tile_write_ms=a.tile_write_ms, min_prework_ms=a.min_prework_ms * R * R,
                   prework_jitter_ms=a.prework_jitter_ms, poll_ms=a.poll_ms,
                   event_latency_ms=a.event_latency_ms, swap_every=a.swap_every, new_frame_prob=a.new_frame_prob)
        print(f"[{i}/{len(combos)}] grid {R}x{R} N={n} rate={rate} {phase} paint+{pe}ms load={cfg['load']} "
              f"({s['duration']:g} s) ...", flush=True)
        row = run(cfg)
        rows.append(row)
        print(f"      race pred {row['race_pred_pct']}% / overlap obs {row['overlap_obs_pct']}%, inconsistent "
              f"paints {row['inconsistent_paint_pct']}%, torn tiles {row['torn_tile_pct']}%, "
              f"never painted {row['never_painted_pct']}% (ABA polls {row['aba_polls']}), violations {row['bound_violations']}/{row['regressions']}/"
              f"{row['cross_camera']}", flush=True)
        with (out / "summary.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    write_report(out, rows, a, s)
    print(f"\nreport: {out / 'report.md'}")


def write_report(out, rows, a, s):
    def table(cols, heads):
        t = ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]
        return t + ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]

    md = ["# Feeder–Fetcher concurrent correctness: stress test and race probability\n",
          f"Run {datetime.now():%Y-%m-%d %H:%M} on {platform.node()} ({platform.processor() or platform.machine()}, "
          f"{os.cpu_count()} logical CPUs). Protocol exactly as published: one buffer per tile, 1-bit toggle, "
          f"{a.poll_ms:g} ms poll, paint reads the buffers in place. Per-tile write overhead {a.tile_write_ms} ms, "
          f"pre-write work >= {a.min_prework_ms} ms per tile (jitter {a.prework_jitter_ms} ms), event-loop latency "
          f"0–{a.event_latency_ms} ms, window swap every {a.swap_every} s, P(new frame) = {a.new_frame_prob}.\n",
          "## Correctness (must all be 0)",
          "- **bound_violations**: a tile shows a state that did not exist between detection and the end of the paint (buffer state after pass q0 .. newest pass started before the paint ended).",
          "- **torn_non_adjacent**: a torn tile mixing non-adjacent passes.",
          "- **regressions**: a tile shows an older pass than in an earlier paint.",
          "- **cross_camera**: a tile shows a camera not assigned to it at that pass.\n"]
    md += table(["grid", "streams_N", "rate_actual", "phase", "paint_extra_ms", "cpu_load_procs", "passes", "paints",
                 "bound_violations", "torn_non_adjacent", "regressions", "cross_camera"],
                ["grid", "N", "passes/s", "phase", "paint+ms", "load", "passes", "paints", "out-of-bound",
                 "torn non-adjacent", "regressions", "cross-camera"])
    md += ["\n## Race probability: predicted vs observed",
           "A race needs the paint to still be running when the next write phase starts: D + R > A, with "
           "A = publish -> next write start, D = publish -> paint start, R = paint duration. `race_pred` is "
           "P(D + R > A) computed from the measured distributions; `overlap_obs` is the measured share of paints "
           "overlapped by a write phase; an overlap is necessary but not sufficient for an inconsistency.\n"]
    md += table(["grid", "rate_actual", "phase", "paint_extra_ms", "cpu_load_procs", "A_mean_ms", "A_min_ms",
                 "D_mean_ms", "D_p99_ms", "R_mean_ms", "R_p99_ms", "race_pred_pct", "overlap_obs_pct",
                 "inconsistent_paint_pct", "torn_tile_pct", "never_painted_pct", "aba_polls", "paints_by_k"],
                ["grid", "passes/s", "phase", "paint+ms", "load", "A mean", "A min", "D mean", "D p99", "R mean",
                 "R p99", "P(race) pred %", "overlap obs %", "inconsistent paints %", "torn tiles %",
                 "passes never painted %", "ABA polls", "paints by k"])
    md += ["\n## Buffers vs grid vs streams",
           "Buffers = G = R×C (one per tile), independent of the number of streams N; bytes per buffer = "
           "3·(H/R)·(W/C); total ≈ 3·H·W for every grid.\n"]
    md += table(["grid", "streams_N", "buffers", "buffer_bytes", "total_MB", "inconsistent_paint_pct",
                 "bound_violations"], ["grid", "N", "buffers", "bytes/buffer", "total MB", "inconsistent paints %",
                                       "violations"])
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")


if __name__ == "__main__":
    mp.freeze_support()
    main()
