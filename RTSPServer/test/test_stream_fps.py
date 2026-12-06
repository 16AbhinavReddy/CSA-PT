"""
Measure the real streaming FPS of one RTSP stream from the RTSPServer.

What it reports:
  * connect time, time to first frame
  * nominal FPS (as advertised by the stream)
  * measured FPS (frames received per wall-clock second, after a warm-up period)
  * per-second FPS timeline
  * frame inter-arrival time: mean / p50 / p95 / p99 / max / jitter (ms)
  * PyAV backend only: bitrate, keyframes, and dropped frames detected from timestamp gaps

Backends:
  pyav   - reads packets without decoding (default), so the number is the network streaming
           rate with no decoder cost. Use --decode to decode as well.
  opencv - cv2.VideoCapture + grab() (decodes; this matches what a typical OpenCV consumer sees).
  auto   - pyav if installed, otherwise opencv.

Examples:
  python test/test_stream_fps.py                       # stream 0 from streamconfig.json, 15 s
  python test/test_stream_fps.py --stream 3 -d 30
  python test/test_stream_fps.py --url rtsp://127.0.0.1:8554/cam7 --backend opencv
  python test/test_stream_fps.py --json result.json
"""

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def url_from_config(index, config):
    from rtsp_server import load_config, stream_urls
    urls = stream_urls(load_config(config))
    if not 0 <= index < len(urls):
        sys.exit(f"[error] --stream must be 0..{len(urls) - 1}")
    return urls[index]


def percentile(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


# ----------------------------------------------------------------------------
# Readers: each yields (arrival_time, pts_seconds_or_None, size_bytes, is_keyframe)
# ----------------------------------------------------------------------------
def open_pyav(url, transport, decode):
    import av
    t0 = time.perf_counter()
    container = av.open(url, options={
        "rtsp_transport": transport, "timeout": "5000000",
        "fflags": "nobuffer", "flags": "low_delay",
    })
    connect = time.perf_counter() - t0
    stream = container.streams.video[0]
    stream.thread_type = "AUTO" if decode else "SLICE"
    rate = stream.average_rate or stream.guessed_rate or stream.base_rate
    info = {
        "backend": "pyav" + (" (decode)" if decode else " (packets, no decode)"),
        "codec": stream.codec_context.name,
        "resolution": f"{stream.codec_context.width}x{stream.codec_context.height}",
        "nominal_fps": float(rate) if rate else 0.0,
        "connect_s": connect,
    }
    tb = float(stream.time_base) if stream.time_base else None

    def frames():
        try:
            for pkt in container.demux(stream):
                if pkt.size == 0:
                    continue
                if decode:
                    for frame in pkt.decode():
                        yield (time.perf_counter(),
                               frame.pts * tb if frame.pts is not None and tb else None,
                               pkt.size, frame.key_frame)
                else:
                    yield (time.perf_counter(),
                           pkt.pts * tb if pkt.pts is not None and tb else None,
                           pkt.size, pkt.is_keyframe)
        finally:
            container.close()

    return info, frames()


def open_opencv(url, transport):
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = f"rtsp_transport;{transport}"
    import cv2
    t0 = time.perf_counter()
    cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
    connect = time.perf_counter() - t0
    if not cap.isOpened():
        sys.exit(f"[error] OpenCV could not open {url}")
    info = {
        "backend": "opencv (grab, decodes)",
        "codec": "",
        "resolution": f"{int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))}x{int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}",
        "nominal_fps": float(cap.get(cv2.CAP_PROP_FPS) or 0.0),
        "connect_s": connect,
    }

    def frames():
        try:
            while cap.grab():
                pos_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
                yield time.perf_counter(), (pos_ms / 1000.0 if pos_ms > 0 else None), 0, None
        finally:
            cap.release()

    return info, frames()


# ----------------------------------------------------------------------------
def measure(url, backend, transport, duration, warmup, decode):
    if backend == "auto":
        try:
            import av  # noqa: F401
            backend = "pyav"
        except ImportError:
            backend = "opencv"

    t_start = time.perf_counter()
    if backend == "pyav":
        info, frames = open_pyav(url, transport, decode)
    else:
        info, frames = open_opencv(url, transport)

    arrivals, pts_list, sizes, keyframes = [], [], 0, 0
    first_frame_s = None
    t_measure = None
    t_end = None
    total_frames = 0

    for arrival, pts, size, key in frames:
        total_frames += 1
        if first_frame_s is None:
            first_frame_s = arrival - t_start
            t_measure = arrival + warmup
            t_end = t_measure + duration
        if arrival < t_measure:
            continue
        if arrival > t_end:
            break
        arrivals.append(arrival)
        pts_list.append(pts)
        sizes += size
        keyframes += 1 if key else 0
    frames.close()

    if len(arrivals) < 2:
        sys.exit(f"[error] received only {total_frames} frames; is the server running and publishing?")

    span = arrivals[-1] - arrivals[0]
    measured_fps = (len(arrivals) - 1) / span
    gaps_ms = sorted((b - a) * 1000 for a, b in zip(arrivals, arrivals[1:]))

    # per-second timeline
    timeline = [0] * int(duration)
    for a in arrivals:
        i = int(a - t_measure)
        if 0 <= i < len(timeline):
            timeline[i] += 1

    # timestamp-based drop detection
    nominal = info["nominal_fps"]
    dropped = None
    valid_pts = [p for p in pts_list if p is not None]
    if backend == "pyav" and nominal > 0 and len(valid_pts) > 1:
        frame_dur = 1.0 / nominal
        dropped = 0
        for a, b in zip(valid_pts, valid_pts[1:]):
            d = b - a
            if d > 1.5 * frame_dur:          # forward gap; (negative jump = file loop, ignored)
                dropped += round(d / frame_dur) - 1

    result = dict(info)
    result.update({
        "url": url,
        "transport": transport,
        "time_to_first_frame_s": first_frame_s,
        "warmup_s": warmup,
        "measured_seconds": span,
        "frames": len(arrivals),
        "measured_fps": measured_fps,
        "fps_ratio_vs_nominal": measured_fps / nominal if nominal else None,
        "fps_per_second": timeline,
        "interarrival_ms": {
            "mean": statistics.fmean(gaps_ms),
            "p50": percentile(gaps_ms, 50),
            "p95": percentile(gaps_ms, 95),
            "p99": percentile(gaps_ms, 99),
            "max": gaps_ms[-1],
            "jitter_std": statistics.pstdev(gaps_ms),
        },
    })
    if backend == "pyav":
        result["bitrate_kbps"] = sizes * 8 / span / 1000
        result["keyframes"] = keyframes
        result["dropped_frames_from_pts"] = dropped
    return result


def print_report(r):
    ia = r["interarrival_ms"]
    print("\n================ RTSP stream FPS test ================")
    print(f" URL               : {r['url']}  ({r['transport'].upper()})")
    print(f" Backend           : {r['backend']}")
    print(f" Video             : {r['codec']} {r['resolution']}".rstrip())
    print(f" Connect           : {r['connect_s'] * 1000:.0f} ms   first frame: {r['time_to_first_frame_s'] * 1000:.0f} ms")
    print(f" Nominal FPS       : {r['nominal_fps']:.2f}")
    ratio = f"  ({r['fps_ratio_vs_nominal'] * 100:.1f}% of nominal)" if r["fps_ratio_vs_nominal"] else ""
    print(f" Measured FPS      : {r['measured_fps']:.2f}{ratio}")
    print(f" Frames / window   : {r['frames']} in {r['measured_seconds']:.2f} s (after {r['warmup_s']:g} s warm-up)")
    print(f" Per-second FPS    : {r['fps_per_second']}")
    print(f" Inter-arrival ms  : mean {ia['mean']:.2f}  p50 {ia['p50']:.2f}  p95 {ia['p95']:.2f}  "
          f"p99 {ia['p99']:.2f}  max {ia['max']:.2f}  jitter {ia['jitter_std']:.2f}")
    if "bitrate_kbps" in r:
        print(f" Bitrate           : {r['bitrate_kbps']:.0f} kbps   keyframes: {r['keyframes']}")
        if r["dropped_frames_from_pts"] is not None:
            print(f" Dropped (pts gaps): {r['dropped_frames_from_pts']}")
    print("======================================================\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", help="RTSP URL (overrides --stream)")
    ap.add_argument("--stream", type=int, default=0, help="index into streamconfig URLs (0 = source)")
    ap.add_argument("--config", default=str(ROOT / "streamconfig.json"))
    ap.add_argument("-d", "--duration", type=float, default=15.0, help="measurement window, seconds")
    ap.add_argument("-w", "--warmup", type=float, default=2.0, help="seconds ignored after first frame")
    ap.add_argument("--backend", choices=["auto", "pyav", "opencv"], default="auto")
    ap.add_argument("--transport", choices=["tcp", "udp"], default="tcp")
    ap.add_argument("--decode", action="store_true", help="pyav: also decode frames")
    ap.add_argument("--json", help="write the result to this JSON file")
    args = ap.parse_args()

    url = args.url or url_from_config(args.stream, args.config)
    print(f"[test] reading {url} for {args.warmup:g}+{args.duration:g} s ...")
    result = measure(url, args.backend, args.transport, args.duration, args.warmup, args.decode)
    print_report(result)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2))
        print(f"[test] saved {args.json}")


if __name__ == "__main__":
    main()
