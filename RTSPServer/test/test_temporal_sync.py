"""
Temporal-consistency test: read several streams at once and measure, frame by frame, how late
each stream delivers the same frame compared with a reference stream.

Every mirror carries byte-identical packets of the same source, so each video packet is hashed
and matched across streams. For every stream (vs the reference, default cam0):

  * offset   : arrival delay of the same frame (mean / p50 / p95 / max / min), i.e. network latency
  * jitter   : std-dev of that offset (how much the delay wobbles frame to frame)
  * 1s range : min..max of the per-second mean offset (slow drift and spikes over the window)
  * missing  : reference frames never received intact (loss / corruption)
  * freeze   : longest gap between two consecutive frames (stalls)
  * fps      : received frames per second

and across all streams:
  * skew     : for frames received by every stream, the spread (latest minus earliest arrival)

Requires PyAV (reads packets, no decoding). Example:
  python test/test_temporal_sync.py                          # cam0 vs every impaired stream (from config)
  python test/test_temporal_sync.py --streams 0 3 7 11 15 -d 30
  python test/test_temporal_sync.py --urls rtsp://h:8554/cam0 rtsp://h:8554/cam5 --json sync.json
"""

import argparse
import bisect
import hashlib
import json
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import av
except ImportError:
    sys.exit("[error] PyAV is required: pip install av   (or run with the csa_pt conda env)")


def pct(vals, p):
    if not vals:
        return float("nan")
    s = sorted(vals)
    k = (len(s) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def reader(url, out, stop_at, errors, idx, transport):
    try:
        c = av.open(url, options={"rtsp_transport": transport, "timeout": "5000000",
                                  "fflags": "nobuffer", "flags": "low_delay"})
        v = c.streams.video[0]
        for pkt in c.demux(v):
            now = time.perf_counter()
            if pkt.size:
                out.append((now, hashlib.blake2b(bytes(pkt), digest_size=8).digest()))
            if now > stop_at[0]:
                break
        c.close()
    except Exception as e:  # noqa: BLE001
        errors[idx] = f"{type(e).__name__}: {e}"


def analyse(names, data, t0, t1):
    ref_name, ref = names[0], data[0]
    index = {}
    for i, (t, h) in enumerate(ref):
        index.setdefault(h, []).append((t, i))

    results, matched_per_stream = [], []
    for name, frames in zip(names, data):
        win = [(t, h) for t, h in frames if t0 <= t <= t1]
        offsets, matched, unmatched, secs = [], {}, 0, {}
        for t, h in win:
            cands = index.get(h)
            if not cands:
                unmatched += 1
                continue
            times = [c[0] for c in cands]
            j = bisect.bisect_left(times, t)
            best = min((cands[k] for k in (j - 1, j) if 0 <= k < len(cands)), key=lambda c: abs(c[0] - t))
            offsets.append((t - best[0]) * 1000)
            secs.setdefault(int(t - t0), []).append((t - best[0]) * 1000)
            matched[best[1]] = t
        matched_per_stream.append(matched)

        gaps = [(b[0] - a[0]) * 1000 for a, b in zip(win, win[1:])]
        if matched:
            lo, hi = min(matched), max(matched)
            expected = sum(1 for i in range(lo, hi + 1) if t0 <= ref[i][0] <= t1)
            missing = max(0, expected - len(matched))
        else:
            expected, missing = 0, 0
        span = (win[-1][0] - win[0][0]) if len(win) > 1 else 0
        results.append({
            "stream": name,
            "frames": len(win),
            "fps": (len(win) - 1) / span if span else 0.0,
            "offset_ms": {
                "mean": statistics.fmean(offsets) if offsets else float("nan"),
                "p50": pct(offsets, 50), "p95": pct(offsets, 95),
                "max": max(offsets, default=float("nan")), "min": min(offsets, default=float("nan")),
            },
            "jitter_ms": statistics.pstdev(offsets) if len(offsets) > 1 else 0.0,
            "offset_1s_mean_ms": [round(statistics.fmean(secs[k]), 1) for k in sorted(secs)],
            "missing_frames": missing,
            "missing_pct": 100 * missing / expected if expected else 0.0,
            "corrupt_frames": unmatched,
            "max_freeze_ms": max(gaps, default=0.0),
        })

    common = set(matched_per_stream[0])
    for m in matched_per_stream[1:]:
        common &= set(m)
    spreads = [(max(m[i] for m in matched_per_stream) - min(m[i] for m in matched_per_stream)) * 1000
               for i in common]
    skew = {"frames_in_all_streams": len(common), "mean": statistics.fmean(spreads) if spreads else float("nan"),
            "p95": pct(spreads, 95), "max": max(spreads, default=float("nan"))}
    return {"reference": ref_name, "streams": results, "skew_ms": skew}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--streams", type=int, nargs="+",
                    help="indices from streamconfig (first = reference). Default: 0 + impaired streams")
    ap.add_argument("--urls", nargs="+", help="explicit URLs (first = reference)")
    ap.add_argument("--config", default=str(ROOT / "streamconfig.json"))
    ap.add_argument("-d", "--duration", type=float, default=20.0)
    ap.add_argument("-w", "--warmup", type=float, default=3.0)
    ap.add_argument("--transport", choices=["tcp", "udp"], default="tcp")
    ap.add_argument("--json", help="write results to this JSON file")
    args = ap.parse_args()

    profiles = {}
    if args.urls:
        urls = args.urls
    else:
        from rtsp_server import load_config, stream_urls
        cfg = load_config(args.config)
        all_urls = stream_urls(cfg)
        ns = cfg.get("network_sim", {})
        profiles = ns.get("streams", {}) if ns.get("enabled") else {}
        if args.streams:
            idx = args.streams
        else:
            names = [u.rsplit("/", 1)[1] for u in all_urls]
            idx = [0] + [names.index(n) for n in profiles] or [0, 1]
            if len(idx) == 1:
                idx.append(1)
        urls = [all_urls[i] for i in idx]
    names = [u.rsplit("/", 1)[1] for u in urls]

    print(f"[sync] reading {len(urls)} streams for {args.warmup:g}+{args.duration:g} s, reference = {names[0]}")
    data = [[] for _ in urls]
    errors = [None] * len(urls)
    start = time.perf_counter()
    stop_at = [start + 3600]
    threads = [threading.Thread(target=reader, args=(u, data[i], stop_at, errors, i, args.transport), daemon=True)
               for i, u in enumerate(urls)]
    for t in threads:
        t.start()

    # wait until every stream delivers, then measure for the fixed window
    deadline = start + 20
    while time.perf_counter() < deadline and not all(data[i] or errors[i] for i in range(len(urls))):
        time.sleep(0.05)
    t0 = time.perf_counter() + args.warmup
    t1 = t0 + args.duration
    stop_at[0] = t1 + 1.0
    for t in threads:
        t.join(timeout=args.warmup + args.duration + 15)
    for n, e in zip(names, errors):
        if e:
            print(f"[warn] {n}: {e}")
    if not data[0]:
        sys.exit("[error] reference stream delivered nothing")

    res = analyse(names, data, t0, t1)

    print(f"\n======== Temporal consistency vs {res['reference']} ({args.duration:g} s window) ========")
    hdr = f"{'stream':<8}{'profile':<15}{'fps':>6}{'offset ms (mean / p95 / max)':>31}{'jitter':>8}" \
          f"{'1s range ms':>15}{'missing':>14}{'corrupt':>9}{'freeze ms':>11}"
    print(hdr)
    print("-" * len(hdr))
    for r in res["streams"]:
        o = r["offset_ms"]
        m1 = r["offset_1s_mean_ms"]
        rng = f"{min(m1):.0f}..{max(m1):.0f}" if m1 else "-"
        print(f"{r['stream']:<8}{profiles.get(r['stream'], 'direct' if r['stream'] != names[0] else 'reference'):<15}"
              f"{r['fps']:>6.1f}{o['mean']:>13.1f} /{o['p95']:>7.1f} /{o['max']:>7.1f}{r['jitter_ms']:>8.1f}"
              f"{rng:>15}{r['missing_frames']:>7} ({r['missing_pct']:4.1f}%){r['corrupt_frames']:>9}"
              f"{r['max_freeze_ms']:>11.0f}")
    s = res["skew_ms"]
    print(f"\nCross-stream skew (frames seen by all {len(names)} streams: {s['frames_in_all_streams']}): "
          f"mean {s['mean']:.1f} ms, p95 {s['p95']:.1f} ms, max {s['max']:.1f} ms")
    print("=" * len(hdr) + "\n")
    if args.json:
        Path(args.json).write_text(json.dumps(res, indent=2))
        print(f"[sync] saved {args.json}")


if __name__ == "__main__":
    main()
