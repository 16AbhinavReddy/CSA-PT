"""
Inter-process coordination (Feeder-Fetcher), measured separately from temporal alignment.

Reproduces the app's exact hand-off protocol between the producer (Feeder) and the renderer
(Fetcher) in two processes, and instruments it:
  * one shared-memory buffer per tile (tile_w x tile_h x 3 bytes, as video_shm_<i>);
  * after writing all tiles the Feeder sets the 1-bit toggle FRAME_IDX = pass & 1
    (struct.pack_into("I", control, FRAME_IDX, ...), producer.py);
  * the Fetcher polls every 5 ms (renderer startTimer(5)) and, when the toggle differs from the
    last value it saw, reads every tile buffer (as paintEvent does).

Instrumentation only (not part of the protocol): every tile carries the pass number in its first
and last 8 bytes, and a side channel holds the true pass counter and the time it was published.
It measures:
  handoff latency   publish time -> Fetcher notices the toggle and has read the grid
  delivered         passes the Fetcher displayed / passes the Feeder published
  aliased misses    passes never seen because the toggle flipped back between two polls
  torn tiles        tile read while being overwritten (first/last 8 bytes from different passes)
  incoherent grids  displayed grid mixing tiles from different passes

Uses its own shared-memory names, so it can run while the app is running.
Usage (from D:/CSA-PT):
  python Performance/temporal_consistency/measure_feeder_fetcher.py
  python Performance/temporal_consistency/measure_feeder_fetcher.py --rates 6 15 30 60 120 --grids 3 4 -d 20
  (rate 0 = unthrottled stress test: shows the tearing hazard under contention)
Output: Performance/temporal_consistency/runs/ipc_<timestamp>/ (report.md, summary.csv)
"""

import argparse
import csv
import multiprocessing as mp
import platform
import statistics
import struct
import time
import uuid
from datetime import datetime
from multiprocessing import shared_memory
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
FRAME_IDX = 12            # same offset as core.constants.FRAME_IDX
EXIT_FLAG = 0
GT_SEQ, GT_TIME = 64, 72  # instrumentation side channel (outside the app's used fields)
SCREEN_W, SCREEN_H, BOTTOM_BAR = 1920, 1080, 70


def feeder(tag, n, size, rate, duration, ready):
    ctrl = shared_memory.SharedMemory(name=f"{tag}_ctrl")
    shms = [shared_memory.SharedMemory(name=f"{tag}_{i}") for i in range(n)]
    bufs = [np.ndarray((size,), np.uint8, s.buf) for s in shms]
    payload = np.random.default_rng(0).integers(0, 255, size, dtype=np.uint8)   # stand-in frame
    ready.wait()
    period = 1.0 / rate if rate else 0.0
    t_next = time.perf_counter()
    seq = 0
    t_end = time.perf_counter() + duration
    while time.perf_counter() < t_end:
        seq += 1
        hdr = np.frombuffer(struct.pack("<Q", seq), np.uint8)
        for b in bufs:                          # write every tile (Algorithm 3, lines 4-7)
            b[:8] = hdr
            b[8:-8] = payload[8:-8]
            b[-8:] = hdr
        struct.pack_into("I", ctrl.buf, FRAME_IDX, seq & 1)          # the protocol's toggle
        struct.pack_into("<Qd", ctrl.buf, GT_SEQ, seq, time.perf_counter())   # instrumentation
        if period:
            t_next += period
            d = t_next - time.perf_counter()
            if d > 0:
                time.sleep(d)
            else:
                t_next = time.perf_counter()
    struct.pack_into("I", ctrl.buf, EXIT_FLAG, 1)
    del bufs
    for s in shms:
        s.close()
    ctrl.close()


def fetcher(tag, n, size, q, ready):
    ctrl = shared_memory.SharedMemory(name=f"{tag}_ctrl")
    shms = [shared_memory.SharedMemory(name=f"{tag}_{i}") for i in range(n)]
    views = [np.ndarray((size,), np.uint8, s.buf) for s in shms]
    last_idx = struct.unpack_from("I", ctrl.buf, FRAME_IDX)[0]
    last_gt = 0
    lat, renders, torn, incoherent, aliased, observed = [], 0, 0, 0, 0, set()
    ready.set()
    while not struct.unpack_from("I", ctrl.buf, EXIT_FLAG)[0]:
        time.sleep(0.005)                                            # renderer timer (5 ms)
        # read the counter before the toggle: the Feeder writes the toggle first, so a counter
        # increase seen with an unchanged toggle really means the toggle flipped back (alias)
        gt, t_pub = struct.unpack_from("<Qd", ctrl.buf, GT_SEQ)
        idx = struct.unpack_from("I", ctrl.buf, FRAME_IDX)[0]
        if idx == last_idx:
            if gt > last_gt:                     # passes published but the toggle looks unchanged
                aliased += gt - last_gt
                last_gt = gt
            continue
        last_idx = idx
        copies = [v.copy() for v in views]                           # paintEvent reads all tiles
        t_done = time.perf_counter()
        renders += 1
        seqs = []
        for c in copies:
            h, f = struct.unpack("<Q", c[:8].tobytes())[0], struct.unpack("<Q", c[-8:].tobytes())[0]
            torn += h != f
            seqs.append(h)
        incoherent += len(set(seqs)) > 1
        observed.add(gt)
        lat.append(t_done - t_pub)
        last_gt = gt
    gt = struct.unpack_from("<Q", ctrl.buf, GT_SEQ)[0]
    q.put({"lat": lat, "renders": renders, "torn": torn, "incoherent": incoherent,
           "aliased": aliased, "observed": len(observed), "published": gt, "tiles_read": renders * n})
    del views
    for s in shms:
        s.close()
    ctrl.close()


def run(grid, rate, duration):
    n = grid * grid
    tw, th = SCREEN_W // grid, (SCREEN_H - BOTTOM_BAR) // grid
    size = tw * th * 3
    tag = f"ffm_{uuid.uuid4().hex[:8]}"
    ctrl = shared_memory.SharedMemory(name=f"{tag}_ctrl", create=True, size=128)
    ctrl.buf[:128] = bytes(128)
    shms = [shared_memory.SharedMemory(name=f"{tag}_{i}", create=True, size=size) for i in range(n)]
    q, ready = mp.Queue(), mp.Event()
    pf = mp.Process(target=fetcher, args=(tag, n, size, q, ready))
    pp = mp.Process(target=feeder, args=(tag, n, size, rate, duration, ready))
    pf.start()
    pp.start()
    res = q.get(timeout=duration + 30)
    pp.join()
    pf.join()
    for s in shms:
        s.close()
        s.unlink()
    ctrl.close()
    ctrl.unlink()
    lat = sorted(res["lat"])

    def p(x):
        return round(lat[min(len(lat) - 1, int(x / 100 * (len(lat) - 1)))] * 1000, 2) if lat else float("nan")
    pub = max(1, res["published"])
    return {
        "grid": f"{grid}x{grid}", "tile_px": f"{tw}x{th}", "feeder_target_rate": rate or "max",
        "feeder_passes_per_s": round(res["published"] / duration, 1),
        "fetcher_renders_per_s": round(res["renders"] / duration, 1),
        "delivered_pct": round(100 * res["observed"] / pub, 1),
        "aliased_miss_pct": round(100 * res["aliased"] / pub, 1),
        "handoff_ms_mean": round(statistics.fmean(lat) * 1000, 2) if lat else float("nan"),
        "handoff_ms_p95": p(95), "handoff_ms_max": p(100),
        "torn_tile_pct": round(100 * res["torn"] / max(1, res["tiles_read"]), 3),
        "incoherent_grid_pct": round(100 * res["incoherent"] / max(1, res["renders"]), 2),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--grids", nargs="+", type=int, default=[3, 4])
    ap.add_argument("--rates", nargs="+", type=float, default=[6, 15, 30, 60, 120],
                    help="Feeder passes/s (6 ~ remote tracking, 15 ~ local tracking, 30 ~ camera rate; 0 = unthrottled stress test, unrealistic because the stand-in Feeder does no video work)")
    ap.add_argument("-d", "--duration", type=float, default=15)
    ap.add_argument("--out", default=str(HERE / "runs"))
    args = ap.parse_args()
    out = Path(args.out) / f"ipc_{datetime.now():%Y%m%d_%H%M%S}"
    out.mkdir(parents=True)
    rows = []
    for g in args.grids:
        for r in args.rates:
            print(f"[{g}x{g} feeder {r or 'max'}/s] {args.duration:g} s ...", flush=True)
            row = run(g, r, args.duration)
            rows.append(row)
            print("      " + ", ".join(f"{k}={v}" for k, v in row.items() if k not in ("grid", "tile_px")), flush=True)
            with (out / "summary.csv").open("w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
    cols = list(rows[0])
    md = ["# Inter-process coordination (Feeder-Fetcher): hand-off measurements\n",
          f"Run: {datetime.now():%Y-%m-%d %H:%M}  |  host: {platform.node()}  |  {args.duration:g} s per row\n",
          "Same protocol as the app (per-tile shared memory, 1-bit FRAME_IDX toggle, 5 ms renderer poll), "
          "with a stand-in payload instead of video. This measures **coordination between processes**, "
          "not cross-camera capture-time alignment (see the RTSP alignment report).\n",
          "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    md += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\nreport: {out / 'report.md'}")


if __name__ == "__main__":
    mp.freeze_support()
    main()
