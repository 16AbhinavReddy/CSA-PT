"""
Headless test of the client RTSP reader (readers/rtsp_reader.py) against this RTSPServer.

Drives the reader exactly like producer.py does (begin_cycle, then read_frame for every tile),
optionally sleeping per pass to imitate waiting for the backend, and performs window swaps.

Reports:
  * pass rate, new frames per tile per second
  * frame age at display (now - capture time from RTCP)  -> must stay flat ("latest frame")
  * spread of capture times across tiles in the same pass (temporal consistency)
  * decoder work: frames decoded / skipped via keyframe jumps
  * swap: time until every new tile shows its first frame; open TCP connections and threads
    after each swap (old connections must be gone)
  * process CPU

  python test/test_rtsp_client.py                       # 3x3 grid, 30 s, swap every 10 s
  python test/test_rtsp_client.py --work-ms 120         # imitate a 120 ms backend wait per pass
  python test/test_rtsp_client.py --policy playout -d 40
"""

import argparse
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER_ROOT = HERE.parent
CLIENT_ROOT = SERVER_ROOT.parent
sys.path.insert(0, str(CLIENT_ROOT))
sys.path.insert(1, str(SERVER_ROOT))


def os_threads():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"(Get-Process -Id {os.getpid()}).Threads.Count"],
                         capture_output=True, text=True).stdout.strip()
    return int(out) if out.isdigit() else -1


def tcp_connections(port):
    out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True).stdout
    pid = str(os.getpid())
    return sum(1 for line in out.splitlines()
               if line.split()[-1:] == [pid] and f":{port} " in line and "ESTABLISHED" in line)


def pct(v, p):
    if not v:
        return float("nan")
    s = sorted(v)
    return s[min(len(s) - 1, int(round((len(s) - 1) * p / 100)))]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(SERVER_ROOT / "streamconfig.json"))
    ap.add_argument("--rows", type=int, default=3)
    ap.add_argument("--cols", type=int, default=3)
    ap.add_argument("-d", "--duration", type=float, default=30)
    ap.add_argument("--swap-every", type=float, default=10)
    ap.add_argument("--work-ms", type=float, default=0, help="sleep per pass (imitates backend wait)")
    ap.add_argument("--policy", default="latest")
    ap.add_argument("--decoder-threads", type=int, default=1)
    ap.add_argument("--workers", type=int, default=1, help="parallel tile reads (producer worker_threads)")
    ap.add_argument("--bg", type=int, default=1, help="background decoder threads (0 = lazy decode)")
    ap.add_argument("--tile", default="640x360")
    ap.add_argument("--gather-ms", type=float, default=40, help="wait for the other tiles after the first new frame")
    args = ap.parse_args()

    from rtsp_server import load_config, stream_urls
    from readers.rtsp_reader import RTSPReader
    from concurrent.futures import ThreadPoolExecutor

    scfg = load_config(args.config)
    urls = stream_urls(scfg)
    port = scfg["_port"]
    w, h = map(int, args.tile.split("x"))
    cfg = {"rtsp_urls": urls, "grid_rows": args.rows, "grid_cols": args.cols,
           "rtsp": {"sync_policy": args.policy, "decoder_threads": args.decoder_threads, "background_decoders": args.bg,
                    "gather_ms": args.gather_ms}}

    base_threads = os_threads()
    cpu0, t_start = sum(os.times()[:2]), time.time()
    reader = RTSPReader(cfg, w, h)
    active, dmap = reader.swap_window(0)
    executor = ThreadPoolExecutor(args.workers) if args.workers > 1 else None

    passes = 0
    ages, spreads, new_per_tile = [], [], [0] * active
    swaps = [{"to": dmap, "swap_call_ms": 0.0, "closed_states": [], "initial": True}]
    window = 0
    swap_t = time.time()
    pending_first = {i: swap_t for i in range(active)}
    swap_first = []
    t_end = time.time() + args.duration
    next_swap = time.time() + args.swap_every if args.swap_every > 0 else float("inf")

    while time.time() < t_end:
        if time.time() >= next_swap:
            reader_tiles_before = [t.session for t in reader.tiles]
            window = (window + active) % len(urls)
            t0 = time.perf_counter()
            active, dmap = reader.swap_window(window)
            swap_call_ms = (time.perf_counter() - t0) * 1000
            if swap_first:
                swaps[-1]["first_frame_ms"] = max(swap_first)
            swaps.append({"to": dmap, "swap_call_ms": swap_call_ms, "closed_states":
                          sorted({s.state for s in reader_tiles_before if s not in
                                  [t.session for t in reader.tiles]})})
            swap_t = time.time()
            pending_first = {i: swap_t for i in range(active)}
            swap_first = []
            new_per_tile = new_per_tile + [0] * (active - len(new_per_tile))
            next_swap = time.time() + args.swap_every

        reader.begin_cycle()
        if executor:
            frames = list(executor.map(reader.read_frame, range(active)))
        else:
            frames = [reader.read_frame(i) for i in range(active)]
        now = time.time()
        caps = []
        for i, f in enumerate(frames):
            info = reader.frame_info(i)
            if f is None or info is None:
                continue
            if i in pending_first and reader.tiles[i].shown > 0:
                swap_first.append((now - pending_first.pop(i)) * 1000)
            if reader.tiles[i].shown == 0:
                continue
            new_per_tile[i] += 1
            if info["capture"] is not None:
                ages.append((now - info["capture"]) * 1000)
                caps.append(info["capture"])
        if len(caps) > 1:
            spreads.append((max(caps) - min(caps)) * 1000)
        passes += 1
        if args.work_ms:
            time.sleep(args.work_ms / 1000)

    if swap_first and swaps:
        swaps[-1]["first_frame_ms"] = max(swap_first)
    elapsed = time.time() - t_start
    cpu = sum(os.times()[:2]) - cpu0
    threads_running = os_threads()
    conns_running = tcp_connections(port)
    st = reader.stats()
    reader.close()
    time.sleep(0.5)
    conns_after = tcp_connections(port)
    threads_after = os_threads()

    print("\n================ RTSP client reader test ================")
    print(f" grid {args.rows}x{args.cols}, policy={args.policy}, decoder_threads={args.decoder_threads}, "
          f"bg_decoders={args.bg}, workers={args.workers}, work/pass={args.work_ms:g} ms, tile {w}x{h}")
    print(f" passes/s           : {passes / args.duration:.1f}")
    print(f" new frames/tile/s  : {statistics.fmean(new_per_tile) / args.duration:.1f} (mean over tiles)")
    print(f" frame age at show  : mean {statistics.fmean(ages):.1f} ms, p95 {pct(ages, 95):.1f}, "
          f"max {max(ages):.1f}  (first half {statistics.fmean(ages[:len(ages)//2]):.1f} / "
          f"second half {statistics.fmean(ages[len(ages)//2:]):.1f})")
    print(f" tile capture spread: mean {statistics.fmean(spreads):.1f} ms, p95 {pct(spreads, 95):.1f}, "
          f"max {max(spreads):.1f}")
    dec = sum(s["decoded"] for s in st)
    skp = sum(s["skipped"] for s in st)
    rcv = sum(s["received"] for s in st)
    print(f" last window decoder: received {rcv}, decoded {dec}, skipped (keyframe jump) {skp}")
    for i, s in enumerate(swaps):
        ff = s.get("first_frame_ms")
        print(f" {'open  ' if s.get('initial') else f'swap {i}:'} call {s['swap_call_ms']:.2f} ms, all new tiles showing after "
              f"{'n/a' if ff is None else f'{ff:.0f} ms'}, old sessions -> {s['closed_states']}")
    print(f" CPU                : {cpu / elapsed * 100:.1f}% of one core ({cpu:.1f} s in {elapsed:.1f} s)")
    print(f" OS threads         : before {base_threads}, running {threads_running}, after close {threads_after}"
          f"  (python threads now: {threading.active_count()})")
    print(f" TCP conns to :{port}: running {conns_running} (grid {active}), after close {conns_after}")
    print("=========================================================\n")


if __name__ == "__main__":
    main()
