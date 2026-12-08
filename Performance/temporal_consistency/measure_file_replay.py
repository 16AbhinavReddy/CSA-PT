"""
Recorded-video (file) mode: is replay real time, and how are cameras aligned?

The paper's experiments read MP4 files through the PyAV reader. This script runs that reader
exactly as the producer does (read_frame() for every tile, once per pass, no backend) and
measures, per configuration:

  * replay speed     media seconds advanced per wall-clock second (1.0 = real time). File mode
                     has no wall-clock pacing: it runs as fast as the pipeline allows.
  * passes/s, frames shown per tile per second, and the "visual FPS" the UI would report
                     (passes/s x (1 + FRAME_DROP_N), producer.py).
  * alignment        file mode aligns cameras by FRAME INDEX (one frame per tile per pass, lock-
                     step). Media-time spread = max - min of the shown frames' presentation times
                     across tiles in a pass. With equal frame rates and simultaneous starts it
                     stays ~0; with different frame rates it grows linearly with time
                     (drift_ms_per_s), which is why capture-time alignment is needed.

Configurations: frame-drop alpha (FRAME_DROP_N) x input set:
  paper_inputs   the first 9 files of clientconfig.json video_files (the paper's inputs)
  clips_30       3 sources x 3 tiles, all 30 fps (same clips as the RTSP experiment)
  clips_mixedfps 3 sources x 3 tiles at 15 / 25 / 30 fps

Usage (from D:/CSA-PT, client env):
  python Performance/temporal_consistency/measure_file_replay.py            # 30 s per config
  python Performance/temporal_consistency/measure_file_replay.py -d 60 --alphas 0 2 5
Clips are created by measure_rtsp_alignment.py (Performance/temporal_consistency/clips/); run it
once first, or use --inputs paper_inputs only.
Output: Performance/temporal_consistency/runs/file_<timestamp>/ (report.md, summary.csv, raw/)
"""

import argparse
import csv
import json
import platform
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

import av

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from readers.pyav_reader import PyAVReader    # noqa: E402

N = 9
TILE_W, TILE_H = 640, 336


def inputs(name):
    if name == "paper_inputs":
        cfg = json.loads((ROOT / "clientconfig.json").read_text(encoding="utf-8"))
        return cfg["video_files"][:N]
    fps = [30, 30, 30] if name == "clips_30" else [15, 25, 30]
    clips = sorted((HERE / "clips").glob("*_30fps_*.mp4"))
    stems = sorted({c.name.split("_30fps_")[0] for c in clips})[:3]
    files = []
    for i in range(N):
        g = i % 3
        hits = sorted((HERE / "clips").glob(f"{stems[g]}_{fps[g]}fps_*.mp4")) if g < len(stems) else []
        if not hits:
            sys.exit(f"[error] clip for {name} missing: run measure_rtsp_alignment.py once first")
        files.append(str(hits[0]))
    return files


def file_fps(path):
    with av.open(path) as c:
        s = c.streams.video[0]
        return float(s.average_rate or s.guessed_rate or 30)


def pct(a, p):
    a = sorted(a)
    return a[min(len(a) - 1, max(0, int(round(p / 100 * (len(a) - 1)))))] if a else float("nan")


def run_one(files, alpha, duration, warmup, raw_path):
    cfg = {"video_files": files, "grid_rows": 3, "grid_cols": 3, "FRAME_DROP_N": alpha}
    r = PyAVReader(cfg, TILE_W, TILE_H)
    fps = [file_fps(f) for f in files]
    offset, prev = [0.0] * N, [None] * N
    shown = [0] * N
    rows, passes = [], 0
    t0 = time.time()
    t_meas = t0 + warmup
    media0 = None
    try:
        while time.time() < t_meas + duration:
            got = [r.read_frame(i) is not None for i in range(N)]
            now = time.time()
            media = []
            for i in range(N):
                pts = float(r.resume_pts[i])
                if prev[i] is not None and pts + 1.0 < prev[i]:      # file looped
                    offset[i] += prev[i] + 1.0 / fps[i]
                prev[i] = pts
                media.append(offset[i] + pts)
            if now < t_meas:
                continue
            if media0 is None:
                media0, w0 = list(media), now
            passes += 1
            for i in range(N):
                shown[i] += got[i]
            rows.append([passes, round(now, 6)] + [round(m, 6) for m in media])
    finally:
        r.close()
    with raw_path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pass", "t_wall"] + [f"media_t_tile{i}" for i in range(N)])
        w.writerows(rows)

    wall = rows[-1][1] - w0
    speed = [(rows[-1][2 + i] - media0[i]) / wall for i in range(N)]
    spreads = [max(rw[2:]) - min(rw[2:]) for rw in rows]
    k = max(1, len(rows) // 10)
    early, late = statistics.fmean(spreads[:k]), statistics.fmean(spreads[-k:])
    t_early = statistics.fmean([rw[1] for rw in rows[:k]])
    t_late = statistics.fmean([rw[1] for rw in rows[-k:]])
    return {
        "frame_drop_alpha": alpha, "fps_per_tile": "/".join(f"{f:g}" for f in fps[:3]),
        "duration_s": round(wall, 1), "passes_per_s": round(passes / wall, 2),
        "frames_shown_per_tile_s": round(statistics.fmean(shown) / wall, 2),
        "ui_visual_fps": round(passes / wall * (1 + alpha), 2),
        "replay_speed_mean": round(statistics.fmean(speed), 2),
        "replay_speed_min": round(min(speed), 2), "replay_speed_max": round(max(speed), 2),
        "media_spread_mean_ms": round(statistics.fmean(spreads) * 1000, 1),
        "media_spread_p95_ms": round(pct(spreads, 95) * 1000, 1),
        "media_spread_max_ms": round(max(spreads) * 1000, 1),
        "drift_ms_per_wall_s": round((late - early) / max(1e-6, t_late - t_early) * 1000, 1),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inputs", nargs="+", default=["paper_inputs", "clips_30", "clips_mixedfps"])
    ap.add_argument("--alphas", nargs="+", type=int, default=[0, 2])
    ap.add_argument("-d", "--duration", type=float, default=30)
    ap.add_argument("--warmup", type=float, default=3)
    ap.add_argument("--out", default=str(HERE / "runs"))
    args = ap.parse_args()

    out = Path(args.out) / f"file_{datetime.now():%Y%m%d_%H%M%S}"
    (out / "raw").mkdir(parents=True)
    summaries = []
    for name in args.inputs:
        files = inputs(name)
        missing = [f for f in files if not Path(f).exists()]
        if missing:
            print(f"[skip] {name}: missing {missing[:2]}")
            continue
        for alpha in args.alphas:
            print(f"[{name} alpha={alpha}] {args.warmup:g}+{args.duration:g} s ...", flush=True)
            s = {"inputs": name, **run_one(files, alpha, args.duration, args.warmup,
                                           out / "raw" / f"{name}__alpha{alpha}.csv")}
            summaries.append(s)
            print(f"      replay speed x{s['replay_speed_mean']}, passes/s {s['passes_per_s']}, "
                  f"UI FPS {s['ui_visual_fps']}, media spread mean {s['media_spread_mean_ms']} ms, "
                  f"drift {s['drift_ms_per_wall_s']} ms/s", flush=True)
            with (out / "summary.csv").open("w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(summaries[0]))
                w.writeheader()
                w.writerows(summaries)

    cols = list(summaries[0]) if summaries else []
    md = ["# Recorded-video (file) mode: replay speed and frame-index alignment\n",
          f"Run: {datetime.now():%Y-%m-%d %H:%M}  |  host: {platform.node()}  |  PyAV reader, 3x3 grid, no backend\n",
          "File mode is **not wall-clock paced**: `replay_speed` = media seconds per wall second "
          "(1.0 = real time). Cameras are aligned by **frame index** (one frame per tile per pass); "
          "`media_spread` is the spread of the shown frames' presentation times across tiles and "
          "`drift` its growth per wall second (non-zero when frame rates differ). `ui_visual_fps` = "
          "passes/s x (1 + alpha), the value the UI shows.\n",
          "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    md += ["| " + " | ".join(str(s[c]) for c in cols) + " |" for s in summaries]
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\nreport: {out / 'report.md'}")


if __name__ == "__main__":
    main()
