"""
Network-impairment proxy for selected RTSP streams (latency, jitter, loss, stalls, bandwidth cap).

How it plugs in:
    client -> rtsp://host:8554/cam7 --302 redirect--> rtsp://host:<port_for_cam7>/cam0
           -> netsim (this file) --TCP--> MediaMTX :8554/cam0

  * One listening port per impaired stream (server.port of the stream = network_sim.base_port +
    stream index), each with its own profile. Streams not listed are untouched (direct).
  * The proxy understands RTSP-over-TCP framing: every interleaved RTP/RTCP packet coming from the
    server is scheduled individually, like on a real network:
        release = max(previous_release, arrival + latency + N(0, jitter)) (order preserved, as in TCP)
        + optional loss of RTP packets (with bursts), periodic stalls, and a bandwidth cap.
  * Clients asking for UDP get "461 Unsupported Transport", so they fall back to TCP through the
    proxy (otherwise media would bypass it).
  * Single thread (asyncio). On Windows the timer resolution of this process is raised to 1 ms so
    delays are accurate to about a millisecond instead of 15.6 ms.

Run standalone:  python netsim.py [--config streamconfig.json]
(rtsp_server.py starts it automatically when network_sim.enabled is true.)
"""

import argparse
import asyncio
import json
import math
import os
import random
import re
import socket
import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

DEFAULT_PROFILE = {
    # base delay
    "latency_ms": 0.0,       # mean one-way delay
    "jitter_ms": 0.0,        # std-dev of fast per-packet random delay (normal, clipped at 0)
    # time-varying delay
    "wander_ms": 0.0,        # std-dev of slow latency drift (random walk around latency_ms)
    "wander_period_s": 10.0, # how slowly it drifts (correlation time)
    "spikes_per_min": 0.0,   # random latency spikes (Poisson), each ramps up and back down
    "spike_ms": 0.0,         # peak extra delay of a spike (each spike is randomly 0.5x-1.5x)
    "spike_len_s": 1.5,      # spike duration (randomly 0.5x-1.5x)
    # outages
    "stall_every_s": 0.0,    # mean time between link freezes (randomized 0.5x-1.5x) ...
    "stall_ms": 0.0,         # ... mean freeze length (randomized 0.5x-1.5x); queued frames then burst out
    # loss / capacity
    "loss_pct": 0.0,         # % of RTP packets dropped
    "loss_burst": 1,         # packets dropped per loss event (bursty loss)
    "loss_mode": "retransmit",  # RTSP over TCP never loses data: a lost packet arrives late (TCP
                                # resend: +1 RTT, or >= 200 ms RTO for a burst) and holds the
                                # packets behind it. "drop" removes packets, like RTP over UDP.
    "bandwidth_kbps": 0.0,   # link rate cap (0 = unlimited); excess becomes queueing delay
}


def impaired_streams(cfg):
    """[(name, index, port, profile_name, profile_dict)] for every impaired stream."""
    from rtsp_server import stream_layout
    ns = cfg.get("network_sim", {})
    layout = stream_layout(cfg)
    names = [name for name, _, _ in layout]
    out = []
    for name, prof_name in ns.get("streams", {}).items():
        if name not in names:
            raise ValueError(f"network_sim.streams: unknown stream {name!r}")
        if prof_name not in ns.get("profiles", {}):
            raise ValueError(f"network_sim.streams.{name}: unknown profile {prof_name!r}")
        prof = dict(DEFAULT_PROFILE, **ns["profiles"][prof_name])
        idx = names.index(name)
        out.append((name, idx, ns["base_port"] + idx, prof_name, prof))
    return out


class Link:
    """Schedules server->client packets for one connection according to a profile."""

    def __init__(self, prof, rng, loop):
        self.p = prof
        self.rng = rng
        self.loop = loop
        self.last_release = 0.0
        self.bw_free = 0.0
        self.burst_left = 0
        now = loop.time()
        # slow drift (Ornstein-Uhlenbeck random walk), started at a random point
        self.wander = rng.gauss(0, prof["wander_ms"] / 1000) if prof["wander_ms"] > 0 else 0.0
        self.wander_t = now
        # spikes
        self.spike_start = self.spike_end = 0.0
        self.spike_peak = 0.0
        self.next_spike = now + self._exp(60 / prof["spikes_per_min"]) if prof["spikes_per_min"] > 0 else None
        # stalls
        self.next_stall = now + prof["stall_every_s"] * rng.uniform(0.5, 1.5) if prof["stall_every_s"] > 0 else None
        self.stall_until = 0.0

    def _exp(self, mean):
        return self.rng.expovariate(1 / mean)

    def current_latency(self, now):
        """Base latency + slow wander + spike contribution, in seconds."""
        p = self.p
        lat = p["latency_ms"] / 1000
        if p["wander_ms"] > 0:
            dt = now - self.wander_t
            self.wander_t = now
            a = math.exp(-dt / max(p["wander_period_s"], 0.1))
            self.wander = self.wander * a + (p["wander_ms"] / 1000) * math.sqrt(1 - a * a) * self.rng.gauss(0, 1)
            lat += self.wander
        if self.next_spike is not None:
            if now >= self.next_spike:
                length = p["spike_len_s"] * self.rng.uniform(0.5, 1.5)
                self.spike_start, self.spike_end = now, now + length
                self.spike_peak = p["spike_ms"] / 1000 * self.rng.uniform(0.5, 1.5)
                self.next_spike = self.spike_end + self._exp(60 / p["spikes_per_min"])
            if now < self.spike_end:            # triangular: ramp up then back down
                x = (now - self.spike_start) / (self.spike_end - self.spike_start)
                lat += self.spike_peak * (1 - abs(2 * x - 1))
        return max(0.0, lat)

    def schedule(self, size, is_rtp):
        """Return release time, or None to drop the packet."""
        p, now = self.p, self.loop.time()
        resend = 0.0
        if is_rtp and p["loss_pct"] > 0 and p.get("loss_mode", "retransmit") == "retransmit":
            if self.rng.random() * 100 < p["loss_pct"]:
                rtt = 2 * self.current_latency(now)
                resend = max(0.2, 2 * rtt) if p["loss_burst"] > 1 else rtt + 0.01
        elif is_rtp and p["loss_pct"] > 0:
            if self.burst_left > 0:
                self.burst_left -= 1
                return None
            if self.rng.random() * 100 < p["loss_pct"]:
                self.burst_left = max(0, int(p["loss_burst"]) - 1)
                return None

        delay = self.current_latency(now)
        if p["jitter_ms"] > 0:
            delay += max(0.0, self.rng.gauss(0, p["jitter_ms"] / 1000))
        release = max(self.last_release, now + delay + resend)   # in order: later packets wait

        if self.next_stall is not None:
            if now >= self.next_stall:
                self.stall_until = now + p["stall_ms"] / 1000 * self.rng.uniform(0.5, 1.5)
                self.next_stall = self.stall_until + p["stall_every_s"] * self.rng.uniform(0.5, 1.5)
            if now < self.stall_until:          # link frozen: hold until it recovers
                release = max(release, self.stall_until + delay)

        if p["bandwidth_kbps"] > 0:
            release = max(release, self.bw_free)
            self.bw_free = release + size * 8 / (p["bandwidth_kbps"] * 1000)

        self.last_release = release
        return release


async def read_message(reader):
    """Read one RTSP-over-TCP unit: ('$', channel, bytes) or ('rtsp', head_text, bytes)."""
    first = await reader.readexactly(1)
    if first == b"$":
        hdr = await reader.readexactly(3)
        length = int.from_bytes(hdr[1:3], "big")
        payload = await reader.readexactly(length)
        return "$", hdr[0], first + hdr + payload
    head = first + await reader.readuntil(b"\r\n\r\n")
    text = head.decode("latin-1")
    m = re.search(r"^content-length:\s*(\d+)", text, re.I | re.M)
    body = await reader.readexactly(int(m.group(1))) if m else b""
    return "rtsp", text, head + body


def tcp_nodelay(writer):
    sock = writer.get_extra_info("socket")
    if sock is not None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)


async def client_to_server(c_reader, c_writer, s_writer):
    while True:
        kind, info, data = await read_message(c_reader)
        if kind == "rtsp" and info.startswith("SETUP "):
            tr = re.search(r"^transport:\s*(.+)$", info, re.I | re.M)
            if tr and "TCP" not in tr.group(1).upper():
                cseq = re.search(r"^cseq:\s*(\S+)", info, re.I | re.M)
                c_writer.write(f"RTSP/1.0 461 Unsupported Transport\r\nCSeq: {cseq.group(1) if cseq else 0}"
                               f"\r\nServer: netsim\r\n\r\n".encode())
                await c_writer.drain()
                continue
        s_writer.write(data)
        await s_writer.drain()


async def server_to_client(s_reader, c_writer, link, loop):
    queue = deque()
    wake = asyncio.Event()
    done = False

    async def pump():
        nonlocal done
        try:
            while True:
                kind, info, data = await read_message(s_reader)
                is_rtp = kind == "$" and info % 2 == 0
                release = link.schedule(len(data), is_rtp) if kind == "$" else \
                    max(link.last_release, loop.time() + link.current_latency(loop.time()))
                if release is None:
                    continue
                if kind != "$":
                    link.last_release = release
                queue.append((release, data))
                wake.set()
        finally:
            done = True
            wake.set()

    pump_task = asyncio.create_task(pump())
    try:
        while True:
            if not queue:
                if done:
                    break
                wake.clear()
                await wake.wait()
                continue
            release, _ = queue[0]
            wait = release - loop.time()
            if wait > 0.0005:
                await asyncio.sleep(wait)
            now = loop.time()
            chunks = []
            while queue and queue[0][0] <= now + 0.0005:   # coalesce everything that is due
                chunks.append(queue.popleft()[1])
            if chunks:
                c_writer.write(b"".join(chunks))
                await c_writer.drain()
    finally:
        pump_task.cancel()


async def handle(c_reader, c_writer, prof, upstream, seed_base, name):
    loop = asyncio.get_running_loop()
    peer = c_writer.get_extra_info("peername")
    try:
        s_reader, s_writer = await asyncio.open_connection(*upstream)
    except OSError as e:
        print(f"[netsim] {name}: upstream connect failed: {e}")
        c_writer.close()
        return
    tcp_nodelay(c_writer)
    tcp_nodelay(s_writer)
    rng = random.Random(None if seed_base is None else f"{seed_base}-{name}-{peer}")
    link = Link(prof, rng, loop)
    tasks = [asyncio.create_task(client_to_server(c_reader, c_writer, s_writer)),
             asyncio.create_task(server_to_client(s_reader, c_writer, link, loop))]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for w in (c_writer, s_writer):
            w.close()


def raise_timer_resolution():
    if os.name == "nt":
        import ctypes
        ctypes.WinDLL("winmm").timeBeginPeriod(1)


async def serve(cfg):
    from rtsp_server import local_host
    ns = cfg["network_sim"]
    upstream = (local_host(cfg), cfg["_port"])
    bind = cfg["server"]["bind_address"] or "0.0.0.0"
    servers = []
    for name, _, port, prof_name, prof in impaired_streams(cfg):
        srv = await asyncio.start_server(
            lambda r, w, p=prof, n=name: handle(r, w, p, upstream, ns.get("seed"), n), bind, port)
        servers.append(srv)
        shown = {k: v for k, v in prof.items() if v and v != DEFAULT_PROFILE[k]}
        desc = ", ".join(f"{k}={v:g}" for k, v in shown.items())
        print(f"[netsim] {name}: port {port}, profile '{prof_name}' ({desc or 'no impairment'})")
    if not servers:
        print("[netsim] no impaired streams configured")
        return
    await asyncio.gather(*(s.serve_forever() for s in servers))


def main():
    from rtsp_server import load_config
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "streamconfig.json"))
    args = ap.parse_args()
    raise_timer_resolution()
    try:
        asyncio.run(serve(load_config(args.config)))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
