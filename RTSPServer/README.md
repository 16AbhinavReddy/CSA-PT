# RTSPServer

Streams one video file to **N RTSP URLs** at **60 fps** for the lowest possible cost: **one process**,
**one** stream, **no** encoding or decoding at runtime, and every URL mirroring the same frames.

```
one-time:  source video ──ffmpeg──► videos/prepared.mp4   (H.264 @ 60 fps, no B-frames, 1 s GOP)
runtime:   MediaMTX plays prepared.mp4 on loop ──► /cam0 ──► mirrors /cam1 … /camN
```

* **MediaMTX** (a single Go binary) reads the MP4 itself and paces packets with Go's high-resolution
  timers, so FFmpeg does not run while streaming. Frame spacing at 60 fps is 16.67 ms ± 0.6 ms.
  `ffmpeg -re` cannot do this on Windows: its sleeps snap to the ~15.6 ms system timer, which gave
  ±5.5 ms jitter at 30 fps and would bunch frames up at 60 fps.
* **FFmpeg** is used only once, to build `prepared.mp4` (cached; it is rebuilt only when the source or
  settings change).
* **`rtsp_server.py`** prepares the video, generates the MediaMTX config, starts MediaMTX, restarts
  it if it crashes, and kills it on exit (Windows Job Object).

## Measured (this machine, 720p, 60 fps, 2.7 Mbps, 16 URLs, `redirect`)

| Setup | Processes | Threads | CPU with 64 clients | Memory |
|---|---|---|---|---|
| **`--detach`, GOMAXPROCS=1 (recommended)** | **1** (mediamtx) | **7** | **0.89%** | 36–45 MB |
| foreground, GOMAXPROCS=1 | 2 (+ Python supervisor) | 7 + 5 | 0.89% | +25 MB |
| GOMAXPROCS=2 | 1 | 9 | 1.38% | 45 MB |
| old: FFmpeg `-re` + MediaMTX, 30 fps | 2 | 4 + 8 | — | 61 MB |

7 threads is the minimum the Go runtime keeps on Windows. `GOMAXPROCS=1` is the cheapest setting:
one thread handles this load, and a second only adds scheduling overhead. `relay` mode costs about
2× the CPU of `redirect` (0.98% vs 0.46% with 16 clients).

All reads measured 60.00 fps with 0 dropped frames, including a reader on a mirror while 64 other
clients were connected. The loop wrap-around is seamless.

## Quick start

```powershell
cd RTSPServer
python rtsp_server.py                # first run: downloads MediaMTX, prepares the video, starts streaming
python test/test_stream_fps.py       # in another terminal: measure FPS of cam0
```

Ctrl+C stops it. For the smallest footprint run it **detached**: Python exits and only MediaMTX
stays running (1 process, 7 threads):

```powershell
python rtsp_server.py --detach    # log in mediamtx.log
python rtsp_server.py --stop
```

The foreground mode keeps a small Python supervisor alive (5 threads, 25 MB) that restarts MediaMTX
if it crashes and stops it on Ctrl+C. Requires `ffmpeg`/`ffprobe` on PATH for the prepare step (MediaMTX is downloaded
into `bin/` automatically).

## Configuration: `streamconfig.json`

| Key | Meaning |
|---|---|
| `video.source` | input video. If missing and `generate_test_video_if_missing` is set, a 60 s test pattern is created |
| `video.target_fps` | output frame rate (default **60**). A slower source is raised to it, a faster one is reduced |
| `video.upsample_mode` | `duplicate` (default: repeats frames; near-zero bitrate cost) or `interpolate` (motion-interpolated real in-between frames; slow one-time prepare) |
| `video.gop_seconds` | keyframe interval; a new client starts playing at the next keyframe |
| `video.width/height` | optional resize during prepare (`0` = keep) |
| `video.prepare` | set `false` to stream an MP4 as-is (then `target_fps` is not applied) |
| `video.keep_audio` | include audio (AAC) |
| `server.public_url` | **the one base URL** clients use, e.g. `rtsp://192.168.1.10:8554` (host + port) |
| `server.bind_address` | interface to listen on (`0.0.0.0` = all) |
| `server.rtsp_transports` | `tcp`, `udp`, `multicast` |
| `server.go_max_procs` | max OS threads running Go code in MediaMTX (default **1**: fewest threads and lowest CPU) |
| `streams.source_path` | name of the real stream (`cam0`) |
| `streams.mirror_prefix` / `mirror_start_index` / `num_mirrors` | mirrors `cam1` … `cam15` |
| `streams.mirror_mode` | `redirect` (default) or `relay`, see below |
| `video.sources` | optional list of videos: stream *i* plays `sources[i]` (see below); replaces `source` / `source_path` / `num_mirrors` |
| `video.preset` | x264 preset for the one-time prepare (default `medium`; `veryfast` prepares ~2× faster) |

### Several videos: `video.sources` (`streamconfig_feeds.json`)

`streamconfig_feeds.json` serves the client's own feeds (`video_files` of `clientconfig.json`, in the
same order), so `rtsp_urls[i]` shows the same camera as `video_files[i]`:

```powershell
python rtsp_server.py --config streamconfig_feeds.json --prepare-only   # once (~8 min for 11 x 15 min)
python rtsp_server.py --config streamconfig_feeds.json --detach
python rtsp_server.py --stop
```

Each distinct file is prepared once (to `videos/prepared/`) and played by the first stream that lists
it. A later stream with the same file mirrors that stream, so 44 URLs over 11 files cost 11 playing paths.

### Mirror modes

* **`redirect`** (default, cheapest): a mirror answers with an RTSP 302 redirect to `/cam0`, so the
  server carries exactly one stream however many URLs and clients there are. The client must
  follow redirects; FFmpeg, PyAV, OpenCV and VLC do (tested).
* **`relay`**: each mirror pulls `/cam0` over loopback **only while it has viewers**, and stops
  `mirror_close_after` after the last one leaves. Each URL is an independent stream on the server
  and it works with every RTSP client. It uses about 2× the CPU of `redirect` (still about 1%).

All URLs show the same frame at the same time (they share one source).

A live camera can also publish to `/cam0`. It replaces the file while connected, and the file
resumes automatically when it disconnects (this is MediaMTX's `alwaysAvailable` behaviour; not tested here).

## Network simulation (testing temporal consistency)

Selected streams can be sent through a simulated network to test how your pipeline copes with
cameras that arrive late, jitter, lose packets or freeze. Streams that aren't listed stay direct.

```
client -> rtsp://host:8554/cam7 --302--> netsim :8607 (delay / jitter / loss / stalls / bw cap) -> MediaMTX /src_cam0
```

With the simulator on, each video plays on an internal path (`src_<name>`) and every public `camN`
is a redirect, so any stream can be impaired, also one that plays a file, and client URLs stay
the same. From the project root, `./run_rtsp_client_netsim.sh` starts the feeds with the
simulator and the client with a capture-time/age overlay on every tile; `./run_rtsp_client.sh`
is the same without the simulator.

Enable it in `streamconfig.json` (or start with `--netsim`) and map streams to profiles:

```jsonc
"network_sim": {
    "enabled": true,
    "base_port": 8600,              // the proxy port for camK is base_port + K
    "seed": 42,                     // repeatable randomness (null = different every run)
    "profiles": {
        "wifi":      {"latency_ms": 45,  "jitter_ms": 15, "wander_ms": 20, "wander_period_s": 8,
                      "spikes_per_min": 2, "spike_ms": 150, "spike_len_s": 1.0, "loss_pct": 0.2},
        "congested": {"latency_ms": 220, "jitter_ms": 60, "wander_ms": 90, "wander_period_s": 15,
                      "stall_every_s": 12, "stall_ms": 1200, "bandwidth_kbps": 3300,
                      "loss_pct": 1.0, "loss_burst": 8}
    },
    "streams": {"cam3": "wifi", "cam8": "congested"}
}
```

Profiles included: `lan` (~10 ms), `wifi` (~45 ms), `wifi_busy` (~120 ms), `4g` (~200 ms),
`flaky` (frequent spikes and freezes), `cellular_weak` (~450 ms, up to 1.7 s), `congested` (~550 ms,
bandwidth-limited with long freezes), `far_site` (~350 ms, steady), `satellite` (~700 ms). They're mapped to
11 of the 15 mirrors; `cam1`, `cam6`, `cam9` and `cam12` stay direct as clean references. Two streams
with the same profile (`cam5`/`cam14` = `4g`) still behave differently, because each stream gets its
own random sequence.

| Profile key | Effect |
|---|---|
| `latency_ms` | mean one-way delay |
| `jitter_ms` | fast random delay per packet (std-dev; order is preserved, so packets bunch up as on TCP) |
| `wander_ms`, `wander_period_s` | slow drift of the delay around `latency_ms` (random walk: std-dev, and how slowly it moves) |
| `spikes_per_min`, `spike_ms`, `spike_len_s` | random latency surges that ramp up and back down (peak and length vary 0.5x-1.5x) |
| `stall_every_s`, `stall_ms` | link freezes at random times (mean interval and mean length, varied 0.5x-1.5x); queued frames then burst out |
| `loss_pct`, `loss_burst` | % of RTP packets lost, and how many are lost together |
| `loss_mode` | `retransmit` (default): like TCP, a lost packet arrives late (+1 RTT, or >= 200 ms for a burst) and holds the packets behind it, so it shows as delay. `drop`: packets are removed, like RTP over UDP (decoder damage / frozen tiles) |
| `bandwidth_kbps` | link cap; video above it turns into growing queue delay (and slow catch-up after a freeze) |

* URLs don't change: an impaired `camK` redirects to its proxy port (the client must follow
  redirects; FFmpeg, PyAV and OpenCV do).
* Impaired streams are TCP only. Clients that try UDP first get `461 Unsupported Transport` and fall
  back to TCP automatically (FFmpeg logs that line; it is harmless). A client forced to UDP only
  cannot use an impaired stream.
* The proxy (`netsim.py`) is a single asyncio process (2–5 threads, ~35 MB, 0.86% CPU for 16
  impaired 60 fps clients). It runs only when enabled, and `--detach` / `--stop` handle it too.

### Temporal-consistency test: `test/test_temporal_sync.py`

Reads several streams at once, matches identical frames across them (every mirror carries
byte-identical packets), and measures each stream against the reference (`cam0`). Requires PyAV.

```powershell
python test/test_temporal_sync.py                           # cam0 + every impaired stream
python test/test_temporal_sync.py --streams 0 1 3 7 11 15 -d 30 --json sync.json
```

Example output (45 s, the included profiles):

```
stream  profile           fps   offset ms (mean / p95 / max)  jitter    1s range ms       missing  corrupt  freeze ms
cam0    reference        60.0          0.0 /    0.0 /    0.0     0.0           0..0      0 ( 0.0%)        0         21
cam1    direct           60.0         -0.0 /    0.2 /    3.3     0.3          -0..0      0 ( 0.0%)        0         21
cam2    lan              60.0         11.5 /   19.6 /   26.8     4.5          5..21      0 ( 0.0%)        0         27
cam3    wifi             60.0         45.5 /   75.8 /  281.8    27.9        22..140     25 ( 0.9%)       24         59
cam4    wifi_busy        58.5        119.1 /  184.2 /  254.3    38.7        61..182    135 ( 5.0%)       75        118
cam5    4g               58.9        177.6 /  263.7 /  681.9    78.0       134..481    104 ( 3.9%)       68        137
cam7    cellular_weak    57.4        451.2 /  938.3 / 1707.0   252.8      138..1530    209 ( 7.8%)      111       1059
cam8    congested        56.0        548.1 / 1207.0 / 1656.4   315.1      271..1576    248 ( 9.3%)       87       1235
cam10   flaky            60.0        144.1 /  542.7 / 1081.8   164.3        48..538      0 ( 0.0%)        0        993
cam11   far_site         60.0        346.2 /  389.3 /  431.2    21.0       316..399      0 ( 0.0%)        0         58
cam13   satellite        59.9        710.3 /  995.4 / 1252.4   119.7      584..1161      6 ( 0.2%)       36        132
cam14   4g               59.5        224.9 /  289.2 /  812.5    86.8       159..609     72 ( 2.7%)       58        135
cam15   wifi_busy        59.7        129.9 /  241.9 /  522.4    69.4        59..376     66 ( 2.4%)       58        125
Cross-stream skew (frames seen by all 13 streams: 1825): mean 838.1 ms, p95 1363.3 ms, max 1707.0 ms
```

* **offset**: how much later than `cam0` the same frame arrived. **jitter**: how much that delay varies.
* **1s range**: lowest..highest per-second average offset, which shows the slow drift and spikes.
* **missing**: frames never received intact. **corrupt**: frames received damaged by packet loss.
* **freeze**: longest gap between two frames. **skew**: the spread in arrival time of one frame
  across all cameras, which is what a multi-camera sync or fusion step has to absorb.

### Client reader test: `test/test_rtsp_client.py`

Drives the client's `readers/rtsp_reader.py` exactly like `producer.py` does (headless) and
reports passes/s, new frames per tile, frame age at display, spread between tiles in one pass,
decoder work, swap timing, CPU, threads, and open connections before and after close.

```powershell
python test/test_rtsp_client.py                     # 3x3, swap every 10 s
python test/test_rtsp_client.py --work-ms 120       # imitate a 120 ms backend wait per pass
python test/test_rtsp_client.py --bg 0              # lazy decoding instead of the background decoder
```

## Commands

```powershell
python rtsp_server.py --print-urls      # list URLs + a ready "rtsp_urls" snippet for clientconfig.json
python rtsp_server.py --prepare-only    # only build videos/prepared.mp4
python rtsp_server.py --config other.json
python rtsp_server.py --netsim          # enable network simulation for this run
```

## FPS test: `test/test_stream_fps.py`

```powershell
python test/test_stream_fps.py                         # cam0, 2 s warm-up + 15 s measurement
python test/test_stream_fps.py --stream 5 -d 30        # 6th URL from streamconfig (cam5)
python test/test_stream_fps.py --url rtsp://host:8554/cam3 --backend opencv
python test/test_stream_fps.py --backend pyav --decode # include decode cost
python test/test_stream_fps.py --json result.json
```

It reports connect time, time to first frame, nominal vs measured FPS, a per-second FPS timeline,
and inter-arrival p50/p95/p99/max/jitter. The PyAV backend also reports bitrate, keyframe count and
dropped frames detected from timestamp gaps. Backend `auto` uses PyAV if it is installed (it reads
packets only, so it shows the pure network rate) and otherwise falls back to OpenCV.
