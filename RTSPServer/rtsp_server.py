"""
Low-cost RTSP server: one video -> one stream -> N mirrored RTSP URLs, at up to 60 fps.

Architecture (mode "B1"):

    one-time:  source video --ffmpeg--> videos/prepared.mp4  (H.264, target_fps, fixed GOP)

    runtime:   MediaMTX plays prepared.mp4 on loop as /cam0   (no FFmpeg, no encode/decode)
                    |
                    +--> /cam1 .. /camN mirrors

  * Only one process runs: MediaMTX (a single Go binary). It reads the MP4 and paces the
    packets with Go's high-resolution timers. That gives sub-millisecond frame spacing at
    60 fps, which `ffmpeg -re` cannot do on Windows (its sleeps snap to the ~15.6 ms timer).
  * The prepare step converts the video to `target_fps` once (default 60: frames are
    duplicated if the source is slower, dropped if it is faster). Duplicate frames encode
    as near-empty P-frames, so 60 fps costs almost the same bitrate as 30 fps.
  * Mirrors ("mirror_mode" in streamconfig.json):
      - "relay"    : each /camK pulls /cam0 over loopback only while it has readers
                     (sourceOnDemand), so idle mirrors cost nothing. Works with every client.
      - "redirect" : /camK answers with an RTSP 302 redirect to /cam0, so the server keeps
                     a single stream regardless of N. Cheapest; client must follow redirects
                     (FFmpeg / PyAV / OpenCV / VLC do).

Several videos ("video.sources" in streamconfig.json, e.g. streamconfig_feeds.json):
    stream i plays sources[i]. Each distinct file is prepared once and played by the first
    stream that lists it; later streams listing the same file mirror that stream. So 44 URLs
    over 11 files cost 11 playing paths.

Usage:
    python rtsp_server.py                 # prepare video if needed, start server, supervise
    python rtsp_server.py --prepare-only  # only build videos/prepared.mp4
    python rtsp_server.py --print-urls    # print stream URLs (clientconfig.json snippet)
    python rtsp_server.py --detach        # start in background, Python exits (1 process, 7 threads)
    python rtsp_server.py --stop          # stop the detached server
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
BIN_DIR = ROOT / "bin"
GENERATED_YML = ROOT / "mediamtx.generated.yml"
IS_WINDOWS = os.name == "nt"


# ----------------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------------
def load_config(path):
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    u = urlparse(cfg["server"]["public_url"])
    if u.scheme != "rtsp" or not u.hostname:
        raise ValueError(f"server.public_url must look like rtsp://host:port, got {u.geturl()!r}")
    cfg["_host"] = u.hostname
    cfg["_port"] = u.port or 8554
    cfg["_path"] = str(Path(path).resolve())
    cfg.setdefault("network_sim", {"enabled": False})
    return cfg


def netsim_map(cfg):
    """{stream_name: (port, profile_name)} for impaired streams, empty when network_sim is off."""
    if not cfg["network_sim"].get("enabled"):
        return {}
    from netsim import impaired_streams
    return {name: (port, prof) for name, _, port, prof, _ in impaired_streams(cfg)}


def source_file(path):
    p = Path(path)
    return (p if p.is_absolute() else ROOT / p).resolve()


def stream_layout(cfg):
    """[(name, origin, source_file)]: `origin` is the path that plays the file (name == origin)
    or that this stream mirrors. source_file is set for origins only."""
    s, v = cfg["streams"], cfg["video"]
    sources = v.get("sources") or []
    if sources:
        start = s.get("sources_start_index", 0)
        first, out = {}, []
        for i, f in enumerate(sources):
            name = f"{s['mirror_prefix']}{start + i}"
            src = source_file(f)
            origin = first.setdefault(src, name)
            out.append((name, origin, src if origin == name else None))
        return out
    mirrors = [
        f"{s['mirror_prefix']}{i}"
        for i in range(s["mirror_start_index"], s["mirror_start_index"] + s["num_mirrors"])
    ]
    if s["source_path"] in mirrors:
        raise ValueError(f"source_path {s['source_path']!r} collides with a mirror name")
    src = s["source_path"]
    return [(src, src, source_file(v["source"]))] + [(m, src, None) for m in mirrors]


def stream_names(cfg):
    names = [name for name, _, _ in stream_layout(cfg)]
    return names[0], names[1:]


def stream_urls(cfg):
    base = f"rtsp://{cfg['_host']}:{cfg['_port']}"
    return [f"{base}/{name}" for name, _, _ in stream_layout(cfg)]


def local_host(cfg):
    bind = cfg["server"]["bind_address"]
    return "127.0.0.1" if bind in ("", "0.0.0.0", "::") else bind


# ----------------------------------------------------------------------------
# Tools
# ----------------------------------------------------------------------------
def require_tool(name):
    path = shutil.which(name)
    if not path:
        sys.exit(f"[error] '{name}' not found on PATH")
    return path


def mediamtx_path(cfg):
    exe = BIN_DIR / ("mediamtx.exe" if IS_WINDOWS else "mediamtx")
    if exe.exists():
        return exe

    version = cfg["server"]["mediamtx_version"]
    machine = platform.machine().lower()
    arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64v8"}.get(machine)
    osname = {"Windows": "windows", "Linux": "linux", "Darwin": "darwin"}.get(platform.system())
    if not arch or not osname:
        sys.exit(f"[error] no MediaMTX build known for {platform.system()}/{machine}; put it in {BIN_DIR}")
    ext = "zip" if osname == "windows" else "tar.gz"
    asset = f"mediamtx_{version}_{osname}_{arch}.{ext}"
    url = f"https://github.com/bluenviron/mediamtx/releases/download/{version}/{asset}"

    BIN_DIR.mkdir(parents=True, exist_ok=True)
    archive = BIN_DIR / asset
    print(f"[setup] downloading {url}")
    urllib.request.urlretrieve(url, archive)
    if ext == "zip":
        with zipfile.ZipFile(archive) as z:
            z.extract(exe.name, BIN_DIR)
    else:
        import tarfile
        with tarfile.open(archive) as t:
            t.extract(exe.name, BIN_DIR, filter="data")
    archive.unlink()
    if not exe.exists():
        sys.exit(f"[error] {exe.name} missing after extracting {asset}")
    return exe


def ffprobe_video(path):
    out = subprocess.run(
        [require_tool("ffprobe"), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name,width,height,avg_frame_rate",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    streams = json.loads(out).get("streams", [])
    if not streams:
        sys.exit(f"[error] no video stream in {path}")
    st = streams[0]
    num, _, den = st.get("avg_frame_rate", "0/1").partition("/")
    st["fps"] = float(num) / float(den) if float(den or 0) else 0.0
    return st


# ----------------------------------------------------------------------------
# Video preparation (one-time encode, cached)
# ----------------------------------------------------------------------------
def ensure_videos(cfg):
    """Prepare every source file once (cached). Returns {source_file: file to play}."""
    v = cfg["video"]
    out = {}
    multi = bool(v.get("sources"))
    for _, _, src in stream_layout(cfg):
        if src is None or src in out:
            continue
        if multi:
            tag = hashlib.sha1(str(src).lower().encode()).hexdigest()[:6]
            dst = (ROOT / v.get("prepared_dir", "videos/prepared") / f"{src.stem}_{tag}.mp4").resolve()
        else:
            dst = (ROOT / v["prepared"]).resolve()
        out[src] = ensure_video(v, src, dst, allow_generate=not multi)
    return out


def ensure_video(v, src, dst, allow_generate=False):
    if not src.exists():
        if not (allow_generate and v.get("generate_test_video_if_missing")):
            sys.exit(f"[error] video not found: {src}")
        src.parent.mkdir(parents=True, exist_ok=True)
        print(f"[video] {src.name} missing -> generating 60 s 1280x720@30 test pattern")
        subprocess.run(
            [require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=60",
             "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(src)],
            check=True,
        )

    if not v.get("prepare", True):
        if src.suffix.lower() not in (".mp4", ".m4v", ".mov"):
            sys.exit("[error] with video.prepare=false the source must be an MP4 (MediaMTX plays it directly)")
        print("[video] prepare=false: streaming source as-is (target_fps not applied)")
        return src

    stamp = dst.with_suffix(dst.suffix + ".json")
    preset = v.get("preset", "medium")
    params = {
        "source": str(src), "source_mtime": src.stat().st_mtime, "preset": preset,
        "target_fps": v["target_fps"], "upsample_mode": v["upsample_mode"], "gop_seconds": v["gop_seconds"],
        "width": v["width"], "height": v["height"], "keep_audio": v["keep_audio"],
    }
    if dst.exists() and stamp.exists():
        try:
            if json.loads(stamp.read_text()) == params:
                return dst
        except json.JSONDecodeError:
            pass

    info = ffprobe_video(src)
    src_fps = info["fps"] or 30.0
    out_fps = v["target_fps"] or src_fps
    gop = max(1, round(out_fps * v["gop_seconds"]))

    filters = []
    if v["width"] or v["height"]:
        filters.append(f"scale={v['width'] or -2}:{v['height'] or -2}")
    if abs(out_fps - src_fps) > 0.01:
        if out_fps > src_fps and v["upsample_mode"] == "interpolate":
            filters.append(f"minterpolate=fps={out_fps}:mi_mode=mci:mc_mode=aobmc:vsbmc=1")
        elif v["upsample_mode"] in ("duplicate", "interpolate"):
            filters.append(f"fps={out_fps}")   # duplicates frames up / drops frames down
        else:
            sys.exit("[error] video.upsample_mode must be 'duplicate' or 'interpolate'")

    cmd = [require_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-stats", "-y", "-i", str(src)]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += [
        "-map", "0:v:0",
        "-c:v", "libx264", "-preset", preset, "-profile:v", "high", "-pix_fmt", "yuv420p",
        "-bf", "0",                                   # no B-frames: decode order == display order
        "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0",  # fixed GOP: fast join
        "-x264-params", "repeat-headers=1",           # SPS/PPS before every IDR
    ]
    if v["keep_audio"]:
        cmd += ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "96k"]
    else:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", str(dst)]

    how = "" if not filters or abs(out_fps - src_fps) <= 0.01 else \
        f", {src_fps:g} -> {out_fps:g} fps ({v['upsample_mode'] if out_fps > src_fps else 'drop'})"
    print(f"[video] preparing {dst.name} from {src.name}: H.264 @ {out_fps:g} fps, no B-frames, keyframe every {gop} frames{how}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(cmd, check=True)
    stamp.write_text(json.dumps(params, indent=2))
    return dst


# ----------------------------------------------------------------------------
# MediaMTX config (generated from streamconfig.json; everything unused disabled)
# ----------------------------------------------------------------------------
def write_mediamtx_config(cfg, videos):
    srv, s = cfg["server"], cfg["streams"]
    bind = srv["bind_address"] if srv["bind_address"] not in ("0.0.0.0", "::") else ""

    lines = [
        "# AUTO-GENERATED by rtsp_server.py from streamconfig.json - do not edit",
        f"logLevel: {srv['log_level']}",
        "logDestinations: [stdout]",
        "readTimeout: 10s",
        "writeTimeout: 10s",
        f"writeQueueSize: {srv['write_queue_size']}",
        "api: false", "metrics: false", "pprof: false", "playback: false",
        "rtmp: false", "hls: false", "webrtc: false", "srt: false", "moq: false",
        "rtsp: true",
        f"rtspTransports: [{', '.join(srv['rtsp_transports'])}]",
        'rtspEncryption: "no"',
        f"rtspAddress: {bind}:{cfg['_port']}",
        "paths:",
    ]
    impaired = netsim_map(cfg)
    layout = stream_layout(cfg)
    # With the network simulator on, every file plays on an internal path (src_<name>) and every
    # public camN is a redirect: through the simulator if impaired, else straight to the file.
    # So any stream (also one that plays a file) can be impaired, with unchanged client URLs.
    internal = {}
    if impaired:
        names = {name for name, _, _ in layout}
        for name, origin, _ in layout:
            if name == origin:
                internal[name] = f"src_{name}"
                if internal[name] in names:
                    sys.exit(f"[error] internal path {internal[name]!r} collides with a stream name")
    for name, origin, src in layout:
        if name == origin:
            # Plays the file on loop by itself. A publisher may still connect (e.g. a live
            # camera); the file resumes automatically when the publisher leaves.
            lines += [f"  {internal.get(name, name)}:",
                      "    source: publisher",
                      "    alwaysAvailable: true",
                      f"    alwaysAvailableFile: {json.dumps(videos[src].as_posix())}"]
            if name not in internal:
                continue
        target = internal.get(origin, origin)
        lines.append(f"  {name}:")
        if name in impaired:   # through the network simulator (always via redirect)
            lines += ["    source: redirect",
                      f"    sourceRedirect: rtsp://{cfg['_host']}:{impaired[name][0]}/{target}"]
        elif internal or s["mirror_mode"] == "redirect":
            lines += ["    source: redirect",
                      f"    sourceRedirect: rtsp://{cfg['_host']}:{cfg['_port']}/{target}"]
        elif s["mirror_mode"] == "relay":
            lines += [
                f"    source: rtsp://{local_host(cfg)}:{cfg['_port']}/{target}",
                "    rtspTransport: tcp",
                "    sourceOnDemand: true",
                "    sourceOnDemandStartTimeout: 10s",
                f"    sourceOnDemandCloseAfter: {s['mirror_close_after']}",
            ]
        else:
            sys.exit(f"[error] streams.mirror_mode must be 'relay' or 'redirect', got {s['mirror_mode']!r}")
    GENERATED_YML.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return GENERATED_YML


# ----------------------------------------------------------------------------
# Process management
# ----------------------------------------------------------------------------
class KillOnExitJob:
    """Windows Job Object: children die with this process, even on a hard kill."""

    def __init__(self):
        self.handle = None
        if not IS_WINDOWS:
            return
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        self._k32 = k32
        self.handle = k32.CreateJobObjectW(None, None)
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info))

    def add(self, proc):
        if not self.handle:
            return
        h = self._k32.OpenProcess(0x0001 | 0x0100, False, proc.pid)  # TERMINATE | SET_QUOTA
        if h:
            self._k32.AssignProcessToJobObject(self.handle, h)
            self._k32.CloseHandle(h)


def spawn(cmd, job, env=None):
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, creationflags=flags,
                            start_new_session=not IS_WINDOWS)
    job.add(proc)
    return proc


def stop(proc, name, timeout=5):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout)
    except subprocess.TimeoutExpired:
        print(f"[stop] {name} did not exit, killing")
        proc.kill()
        proc.wait()


def wait_port(host, port, proc, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def netsim_cmd(cfg):
    return [sys.executable, "-u", str(ROOT / "netsim.py"), "--config", cfg["_path"]]


def run(cfg):
    videos = ensure_videos(cfg)
    mtx = mediamtx_path(cfg)
    yml = write_mediamtx_config(cfg, videos)
    job = KillOnExitJob()
    env = dict(os.environ, GOMAXPROCS=str(cfg["server"]["go_max_procs"]))

    running = {"flag": True}

    def on_signal(*_):
        running["flag"] = False

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    if IS_WINDOWS and hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, on_signal)

    server = sim = None
    use_sim = bool(netsim_map(cfg))
    backoff = 1.0
    started = 0.0
    try:
        while running["flag"]:
            if use_sim and (sim is None or sim.poll() is not None):
                if sim is not None:
                    print(f"[netsim] exited with {sim.returncode}, restarting")
                    time.sleep(1)
                sim = spawn(netsim_cmd(cfg), job)
            if server is None or server.poll() is not None:
                if server is not None:
                    print(f"[mediamtx] exited with {server.returncode}, restarting in {backoff:.0f}s")
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 30)
                server = spawn([str(mtx), str(yml)], job, env)
                started = time.monotonic()
                if not wait_port(local_host(cfg), cfg["_port"], server):
                    stop(server, "mediamtx")
                    sys.exit(f"[error] MediaMTX did not open port {cfg['_port']} (port in use or bad config?)")
                print(f"[mediamtx] pid {server.pid}, GOMAXPROCS={env['GOMAXPROCS']}, "
                      f"playing {len(videos)} video(s) on loop")
                print_urls(cfg)
            elif backoff > 1.0 and time.monotonic() - started > 30:
                backoff = 1.0
            time.sleep(0.5)
    finally:
        print("\n[stop] shutting down")
        stop(sim, "netsim")
        stop(server, "mediamtx")


PID_FILE = ROOT / "mediamtx.pid"


def pid_alive(pid, image):
    if IS_WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True).stdout
        return image in out.lower()
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def run_detached(cfg):
    """Start MediaMTX in the background and exit: one process (no Python left resident)."""
    if PID_FILE.exists():
        pids = read_pids()
        if pids.get("mediamtx") and pid_alive(pids["mediamtx"], "mediamtx"):
            sys.exit(f"[error] already running (pid {pids['mediamtx']}); use --stop first")
        PID_FILE.unlink()
    videos = ensure_videos(cfg)
    mtx = mediamtx_path(cfg)
    yml = write_mediamtx_config(cfg, videos)
    env = dict(os.environ, GOMAXPROCS=str(cfg["server"]["go_max_procs"]))
    log = open(ROOT / "mediamtx.log", "ab")
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if IS_WINDOWS else 0
    proc = subprocess.Popen([str(mtx), str(yml)], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                            stdout=log, stderr=log, creationflags=flags, start_new_session=not IS_WINDOWS)
    if not wait_port(local_host(cfg), cfg["_port"], proc):
        stop(proc, "mediamtx")
        sys.exit(f"[error] MediaMTX did not open port {cfg['_port']}; see mediamtx.log")
    pids = {"mediamtx": proc.pid}
    if netsim_map(cfg):
        sim = subprocess.Popen(netsim_cmd(cfg), cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                               creationflags=flags, start_new_session=not IS_WINDOWS)
        pids["netsim"] = sim.pid
        print(f"[netsim] running detached (pid {sim.pid})")
    PID_FILE.write_text(json.dumps(pids))
    print(f"[mediamtx] running detached (pid {proc.pid}, GOMAXPROCS={env['GOMAXPROCS']}), "
          f"log: mediamtx.log - stop with: python rtsp_server.py --stop")
    print_urls(cfg)


def read_pids():
    text = PID_FILE.read_text().strip()
    try:
        return json.loads(text) if text.startswith("{") else {"mediamtx": int(text or 0)}
    except ValueError:
        return {}


def stop_detached():
    if not PID_FILE.exists():
        sys.exit("[stop] not running (no mediamtx.pid)")
    for name, pid in read_pids().items():
        image = "mediamtx" if name == "mediamtx" else "python"
        if pid and pid_alive(pid, image):
            if IS_WINDOWS:
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
            else:
                os.kill(pid, signal.SIGTERM)
            print(f"[stop] stopped {name} (pid {pid})")
        else:
            print(f"[stop] {name} already gone")
    PID_FILE.unlink()


def print_urls(cfg):
    urls = stream_urls(cfg)
    layout = stream_layout(cfg)
    n_src = sum(1 for name, origin, _ in layout if name == origin)
    mode = cfg["streams"]["mirror_mode"]
    impaired = netsim_map(cfg)
    print(f"\n{len(urls)} streams ({n_src} playing + {len(urls) - n_src} mirrors, mode={mode}"
          f"{f', {len(impaired)} with simulated network' if impaired else ''}):")
    for u, (name, origin, src) in zip(urls, layout):
        note = f"   <- {src.name}" if src else f"   -> mirrors /{origin}"
        if name in impaired:
            note += f"   netsim '{impaired[name][1]}' (port {impaired[name][0]})"
        print(f"  {u}{note}")
    print('\nclientconfig.json snippet:\n"rtsp_urls": ' + json.dumps(urls, indent=4) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "streamconfig.json"))
    ap.add_argument("--prepare-only", action="store_true", help="only build the prepared video")
    ap.add_argument("--print-urls", action="store_true", help="print stream URLs and exit")
    ap.add_argument("--detach", action="store_true",
                    help="start MediaMTX in the background and exit (lowest footprint: 1 process)")
    ap.add_argument("--stop", action="store_true", help="stop a server started with --detach")
    ap.add_argument("--netsim", action="store_true", help="enable network_sim regardless of the config")
    args = ap.parse_args()

    if args.stop:
        stop_detached()
        return
    cfg = load_config(args.config)
    if args.netsim:
        cfg["network_sim"]["enabled"] = True
    if args.detach:
        run_detached(cfg)
    elif args.print_urls:
        print_urls(cfg)
    elif args.prepare_only:
        for src, dst in ensure_videos(cfg).items():
            print(f"[video] ready: {dst}  <- {src}")
    else:
        run(cfg)


if __name__ == "__main__":
    main()
